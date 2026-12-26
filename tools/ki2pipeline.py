"""Isolated candidate builds and direct public-to-candidate package transactions."""
from html import escape
import http.client
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import urllib.request
from urllib.parse import urlencode

import ki2storage
import ki2ci_stable as stable
from ki2ci_stable import check
from ki2buildops import sha

ROUTES = {'network':'네트워크·HTTPS', 'offline':'오프라인 적용', 'boot':'게스트 부팅',
          'ssh':'SSH 접속', 'firewalld':'firewalld', 'reboot':'재부팅', 'upgrade':'공개본 직접 업그레이드'}
MODES = {'build':'KI2 빌드', 'kernel':'기본 커널 빌드', 'full':'KI2 + 기본 커널 → ISO',
         'iso':'고정 후보 → ISO', 'upgrade':'공개 KI2 → 고정 후보', 'kubernetes':'Kubernetes 커널 단독 후보'}
NAME = r'[a-zA-Z0-9][a-zA-Z0-9._+-]{0,95}'


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def plan(lib, form):
    mode = form.get('mode')
    check(mode in MODES, '파이프라인을 선택하세요.')
    profile = form.get('profile', 'minimal-systemd')
    check(profile in ('minimal-systemd','gnome50'), 'ISO 프로필 오류')
    packages = list(dict.fromkeys(form.get('packages','').replace(',', ' ').split()))
    if mode in ('kernel','kubernetes','iso'):
        packages = {'kernel':['linux'], 'kubernetes':['linux-kubernetes'], 'iso':[]}[mode]
    else:
        check(1 <= len(packages) <= 16 and all(re.fullmatch(NAME, n) for n in packages),
              '대상 패키지 1~16개를 입력하세요.')
        check('linux-kubernetes' not in packages and (mode == 'upgrade' or 'linux' not in packages),
              '커널 전용 경로를 선택하세요.')
        if mode == 'full':
            packages.append('linux')
    values = dict(mode=mode, packages=packages, profile=profile)
    if mode not in ('iso','upgrade'):
        commit = form.get('commit','').strip()
        check(re.fullmatch('[a-f0-9]{40}',commit), '빌드할 Git 커밋 SHA 40자를 입력하세요.')
        values['commit'] = commit
    if mode != 'kubernetes':
        base = form.get('base','')
        check(re.fullmatch('[A-Za-z0-9][A-Za-z0-9._-]{0,63}',base), '고정 스냅샷을 선택하세요.')
        folder = lib.root/'snapshots'/base
        check((folder/'manifest.json').is_file(), '스냅샷이 없습니다.')
        manifest = read(folder/'manifest.json')
        check(manifest['id'] == base and 'linux-kubernetes' not in manifest['packages'],
              '별도 커널 또는 잘못된 스냅샷입니다.')
        values.update(base=base, manifest_sha256=sha(folder/'manifest.json'),
                      public_key_sha256=sha(folder/'candidate.pub'))
    return values


def pinned(lib, values):
    folder = lib.root/'snapshots'/values['base']
    check(sha(folder/'manifest.json') == values['manifest_sha256'] and
          sha(folder/'candidate.pub') == values['public_key_sha256'], '고정 명세 또는 후보 키 변경')
    m = read(folder/'manifest.json')
    idx, meta = folder/'repo'/stable.INDEX, folder/'repo'/stable.META
    check(sha(idx) == m['index_sha256'] == read(meta)['index']['sha256'] and
          sha(meta) == m['metadata_sha256'] and lib.repo.verify_metadata_file(meta, folder/'candidate.pub'),
          '후보 인덱스·서명 불일치')
    rows = stable.packages(stable.read(idx))
    check({n:r['sha256'] for n,r in rows.items()} == m['packages'], '스냅샷 패키지 명세 불일치')
    return folder, rows


def enqueue(package, commit, port=8091):
    conn = http.client.HTTPConnection('127.0.0.1',port,timeout=90)
    try:
        conn.request('POST','/candidate-build',urlencode(dict(package=package,commit=commit)),
                     {'Content-Type':'application/x-www-form-urlencoded','Host':'127.0.0.1:18090',
                      'Origin':'http://127.0.0.1:18090'})
        response = conn.getresponse()
        match = re.fullmatch(r'/jobs/(\d{8}-\d{6}-\d{4})',response.getheader('Location',''))
        check(response.status == 303 and match, '빌드 워커가 요청을 거절했습니다. Git 동기화와 레시피를 확인하세요. HTTP '+str(response.status))
        return match[1]
    finally:
        conn.close()


def output(lib, job_id, name, commit):
    from ki2integrity import audit_payload
    check(re.fullmatch(r'\d{8}-\d{6}-\d{4}',job_id), '빌드 작업 ID 오류')
    dirs = {root/'build/ki2ci/jobs'/job_id for root in (lib.backend, lib.legacy_backend)}
    matches = [d for d in dirs if (d/'metadata.json').is_file()]
    check(len(matches)==1, '공유 작업 경로에서 빌드 기록을 식별하지 못했습니다.')
    folder = matches[0]
    job = read(folder/'metadata.json')
    check(job['id']==job_id and job['pipeline']=='candidate' and job['package']==name and
          job['source']['kind']=='git' and job['source']['commit']==commit, '빌드 입력 불일치')
    if job['status'] in ('pending','running'):
        return None
    check(job['status']=='succeeded', name+' 빌드 실패 · '+job.get('error',job['status']))
    inputs = folder/'build-inputs.json'
    check(sha(inputs)==job['input_manifest_sha256'], '빌드 입력 명세 변경')
    facts = read(inputs)
    check(facts['source']['commit']==commit and facts['arch']=='x86_64', '커밋 또는 아키텍처 불일치')
    files = [p for p in (folder/'packages').rglob('*.ki2') if lib.repo.read_package_manifest(p)['name']==name]
    check(len(files)==1, name+' 산출물 누락 또는 중복')
    path = files[0]
    m = lib.repo.read_package_manifest(path)
    check(not path.is_symlink() and path.resolve().is_relative_to(folder.resolve()) and
          m['arch']=='x86_64' and m.get('recipe_digest')==facts['recipe_digests'][name] and
          not audit_payload(path)['errors'], '패키지 파일 명세 또는 레시피 불일치')
    return path, m, dict(job_id=job_id,commit=commit,input_sha256=sha(inputs),sha256=sha(path))


def closure(rows, names):
    seen, visiting = set(), set()
    def visit(name):
        if name in seen:
            return
        check(name in rows and name not in visiting, '의존성 누락 또는 순환 · '+name)
        visiting.add(name)
        for dep in rows[name].get('dependencies',{}).get('runtime',[]):
            visit(dep)
        visiting.remove(name)
        seen.add(name)
    for name in names:
        visit(name)
    return seen


def fetch_public(row, dest):
    url = stable.URL+'packages/x86_64/'+row['file']
    with urllib.request.build_opener(stable.NoRedirect()).open(url, timeout=45) as src, dest.open('xb') as out:
        check(src.status == 200, '공개 패키지 조회 실패')
        left = row['size']
        while left:
            block = src.read(min(left,1024*1024))
            check(block, '공개 파일 잘림')
            out.write(block)
            left -= len(block)
        check(not src.read(1), '공개 파일 크기 초과')


def regression(lib, job, current=stable.live, download=fetch_public):
    """Exercise the real package manager on a disposable root, never the running OS."""
    v = job['values']
    names = v['packages']
    folder, candidate = pinned(lib,v)
    base = current()
    lib.update(job, public=base.identity, phase='공개 패키지 및 의존성 대조')
    initial, final = closure(base.rows,names), closure(candidate,names)
    version = lambda r: lib.repo.latest_sort_key(r)[:2]
    for n in initial & final:
        a,b = base.rows[n],candidate[n]
        if n in names or a['sha256']!=b['sha256']:
            check(version(a)<version(b), n+' 버전 역행 또는 동일 버전 교체 · 직접 업그레이드 불가')
    ctl = lib.backend/'distro/sources/ki2ctl/usr/bin/ki2ctl'
    check(ctl.is_file(), '검증용 ki2ctl 소스 누락')
    runner_sha = sha(ctl)
    needed = sum(base.rows[n]['size'] for n in initial)+sum(candidate[n]['size'] for n in final)
    # Only reserve the additional working set once dependency sizes are known.
    peak,reserve=ki2storage.budget(lib.root,'upgrade',needed*6+512*1024**2)
    held=job.get('capacity',{})
    extra=peak-(ki2storage.budget(lib.root,'upgrade')[0] if held.get('shared') else 0)
    request=('upgrade',[('공개본과 후보 회귀 검사',lib.root/'tmp',max(0,extra))],reserve)
    with ki2storage.capacity(request) as peak_report, tempfile.TemporaryDirectory(dir=lib.root/'tmp') as tmp:
        lib.update(job,regression_peak_bytes=peak,regression_capacity=peak_report)
        work = Path(tmp).resolve()
        root = work/'target'
        root.mkdir()
        def run(repo,*args):
            check(sha(ctl)==runner_sha,'검증 도중 ki2ctl 변경')
            lib.run([sys.executable,'-I','-B',ctl,'--root',root,'--repo',repo.as_uri(),*args],job)
        def inventory():
            db = read(root/'var/lib/ki2/installed.json')['packages']
            return {n:r['sha256'] for n,r in db.items()}
        for label, rows, selected, raw in [('public',base.rows,initial,base.raw),
                                             ('candidate',candidate,final,stable.read(folder/'repo'/stable.INDEX))]:
            repo = work/label
            (repo/'repo').mkdir(parents=True)
            (repo/'packages').mkdir()
            (repo/'repo'/stable.INDEX).write_bytes(raw)
            for name in sorted(selected):
                row = rows[name]
                target = repo/'packages'/row['file']
                if label=='public':
                    download(row,target)
                else:
                    shutil.copyfile(folder/'packages'/row['file'],target)
                check(target.stat().st_size==row['size'] and sha(target)==row['sha256'],
                      label+' 패키지 SHA·크기 오류 · '+name)
        lib.update(job,phase='공개본 신규 설치')
        run(work/'public','install',*names)
        before = inventory()
        check(before=={n:base.rows[n]['sha256'] for n in initial}, '실제 설치된 공개본 불일치')
        lib.update(job,phase='중간 후보 없이 직접 업그레이드')
        run(work/'candidate','upgrade',*names)
        after = inventory()
        check(after=={**before,**{n:candidate[n]['sha256'] for n in final}}, '업그레이드 후 설치 명세 불일치')
        pinned(lib,v)
        check(current().identity==base.identity, '검사 중 공개 기준선 변경 · 재실행 필요')
        return dict(snapshot=v['base'],public=base.identity,ki2ctl_sha256=runner_sha,
                    before=before,after=after,scope='임시 루트에서 실제 KI2 설치·직접 업그레이드',
                    transitions={n:[base.rows[n]['version']+'-'+base.rows[n]['release'],
                                    candidate[n]['version']+'-'+candidate[n]['release']] for n in names})


def execute(lib, job):
    v = job['values']
    mode = v['mode']
    if job.get('prepared'):
        result = job['prepared']
        child = lib.job(result['iso_job'])
        check(child['values']['pipeline_id']==job['id'] and child['values']['snapshot']==result['snapshot'], 'ISO 작업 연결 오류')
        if child['status'] in ('pending','running'):
            return None
        check(child['status']=='succeeded', 'ISO 실패 · '+child.get('error',child['status']))
        iso = child['result']
        check(iso['snapshot_manifest_sha256']==result['manifest_sha256']==
              sha(lib.root/'snapshots'/result['snapshot']/'manifest.json') and
              sha(lib.root/'jobs'/child['id']/iso['file'])==iso['sha256'], 'ISO 명세 또는 파일 변경')
        return dict(result,iso_sha256=iso['sha256'])
    if mode == 'upgrade':
        return regression(lib,job)
    if mode != 'kubernetes':
        _, rows = pinned(lib,v)
    builds = job.setdefault('builds',{})
    outputs = {}
    for name in v['packages']:
        if name not in builds:
            lib.update(job,phase=name+' 빌드 요청')
            builds[name] = enqueue(name,v['commit'])
            lib.update(job,phase=name+' 빌드 대기')
            return None
        # Poll only the active child. Audit prior artifacts again before import.
        if name != v['packages'][len(builds)-1]:
            continue
        item = output(lib,builds[name],name,v['commit'])
        if item is None:
            return None
        outputs[name] = item
    for name in v['packages']:
        if name not in outputs:
            outputs[name]=output(lib,builds[name],name,v['commit'])
            check(outputs[name],name+' 빌드 상태 변경')
    for name,(_,m,proof) in outputs.items():
        if mode!='kubernetes' and name in rows:
            check(proof['sha256']==rows[name]['sha256'] or
                  lib.repo.latest_sort_key(m)[:2]>lib.repo.latest_sort_key(rows[name])[:2],
                  name+' 버전 역행 또는 동일 버전의 다른 파일입니다.')
    evidence = {name:item[2] for name,item in outputs.items()}
    if mode=='kubernetes':
        return dict(isolated=True,artifacts=evidence,scope='전용 빌드 작업에 격리 · 일반 후보와 ISO에서 제외')
    snapshot = v['base']
    if outputs:
        lib.update(job,phase='KI2 명세 및 의존성 검사·후보 서명')
        snapshot = 'ci-'+job['id']
        selection = {n:r['sha256'] for n,r in rows.items()}
        with lib.lock:
            for name,(path,_,proof) in outputs.items():
                lib.add_binary(path, proof['sha256'],'고정 Git 후보 · 런타임 미검증',provenance=proof)
                selection[name]=proof['sha256']
            lib.snapshot(snapshot,selection,'고정 Git 후보 '+v['commit'])
    result = dict(snapshot=snapshot,artifacts=evidence,
                  manifest_sha256=sha(lib.root/'snapshots'/snapshot/'manifest.json'))
    if mode in ('full','iso'):
        check('linux' in read(lib.root/'snapshots'/snapshot/'manifest.json')['packages'],
              'ISO에 필요한 기본 커널이 없습니다.')
        lib.update(job,phase='ISO 작업 등록',snapshot=snapshot)
        child = lib.submit('iso',dict(snapshot=snapshot,profile=v['profile'],pipeline_id=job['id'],
                                      release_version='ci-'+job['id'],cpu_profile='x86_64'))
        result['iso_job']=child['id']
        lib.update(job,phase='ISO 생성 대기',prepared=result)
        return None
    return result


def route_status(checks):
    keys = {'network':'default_tls_trust','offline':'offline_apply_succeeded','boot':'guest_boot',
            'ssh':'ssh_connected','firewalld':'firewalld_active','reboot':'rebooted','upgrade':'direct_upgrade'}
    return {k:'통과' if checks.get(field) is True else '실패' if checks.get(field) is False else '미검증'
            for k,field in keys.items()}


def details(lib, job):
    result = job.get('result') or job.get('prepared') or {}
    links = ['<a href="/releases/validation">경로별 검증표</a>']
    for name, child in job.get('builds',{}).items():
        links.append(f'<a href="/jobs/{escape(child)}">{escape(name)} 빌드·실패 로그</a>')
    if result.get('iso_job'):
        links.append(f'<a href="/iso-build/jobs/{escape(result["iso_job"])}">ISO 생성 로그·산출물·OpenStack 시험</a>')
    if result.get('snapshot'):
        links.append(f'<a href="/library/snapshots/{escape(result["snapshot"])}/manifest">고정 명세</a>')
    request = job.get('signing_request')
    if request and request['status'] == 'created':
        links.append('평가 서명 요청 <code>'+escape(request['id'])+'</code>')
    elif request:
        links.append('서명 요청 자동 재시도 대기 ('+str(request['attempts'])+'회 시도) · '+
                     escape(request['error']))
    if job['values']['mode']=='upgrade' and job.get('public'):
        links.append('공개 인덱스 <code>'+escape(job['public']['index_sha256'])+'</code>')
    return ('<p>'+' · '.join(links)+'</p><details><summary>실행 입력</summary><pre>'+
            escape(json.dumps(job['values'],indent=2,ensure_ascii=False))+'</pre></details>')


def overview(lib, jobs):
    rows = []
    for job in jobs:
        if job['kind']!='pipeline':
            continue
        result = job.get('result') or {}
        mode = job['values']['mode']
        error = job.get('error','')
        checks = {}
        if mode=='upgrade' and job['status'] in ('failed','succeeded'):
            checks['direct_upgrade']=job['status']=='succeeded'
        if job['status']=='succeeded' and mode!='kubernetes':
            try:
                path=lib.root/'snapshots'/result['snapshot']/'manifest.json'
                if sha(path)!=result.get('manifest_sha256',job['values'].get('manifest_sha256')):
                    raise ValueError('완료 후 후보 명세 변경')
                if result.get('iso_job'):
                    import ki2validation
                    child=lib.job(result['iso_job'])
                    if (child['values'].get('pipeline_id')!=job['id'] or
                            child['result']['sha256']!=result['iso_sha256'] or
                            child['result']['snapshot']!=result['snapshot']):
                        raise ValueError('ISO 작업 연결 불일치')
                    checks,error=ki2validation.iso_checks(lib,child)
            except (OSError,KeyError,ValueError,TypeError):
                error='후보 명세 또는 ISO 연결 변경 · 재검증 필요'
                checks.clear()
        rows.append(dict(id=job['id'],kind=MODES[mode],snapshot=result.get('snapshot',job['values'].get('base','')),
                         status=job['status'],phase=job.get('failed_phase',job['phase']),error=error,
                         packages=job['values']['packages'],routes=route_status(checks),
                         public=job.get('public'),transitions=result.get('transitions',{}),
                         href='/iso-build/jobs/'+job['id']))
    return rows


def panel(lib,data):
    def options(items):
        return ''.join(f'<option value="{escape(k)}">{escape(v)}</option>' for k,v in items)
    choices = options((s['id'],s['id']) for s in reversed(lib.snapshots()) if 'linux-kubernetes' not in s['packages'])
    body = f'''<section class="panel"><h2>후보 빌드 파이프라인</h2>
    <p>고정 Git 커밋에서 선택한 패키지만 빌드합니다. 일반 커널은 linux, Kubernetes 전용 커널은
    별도 linux-kubernetes 레시피가 있는 커밋에서만 빌드합니다. 자동 공개와 클라우드 배포는 실행하지 않습니다.</p>
    <form method="post" action="/releases/pipeline" class="ki2-pipeline">
    <label>실행 경로<select name="mode">{options(MODES.items())}</select></label>
    <label>기준 또는 검사할 후보<select name="base"><option value="">스냅샷 선택</option>{choices}</select></label>
    <label>KI2 패키지 (공백 구분)<input name="packages" placeholder="base-files ki2ctl"></label>
    <label>빌드용 Git 커밋<input name="commit" placeholder="동기화된 SHA 40자" maxlength="40"></label>
    <label>ISO 구성<select name="profile"><option value="minimal-systemd">Minimal</option>
    <option value="gnome50">GNOME</option></select></label><button>작업 등록</button></form>
    <p>직접 업그레이드는 공개 채널에서 선택한 패키지와 의존성을 받아 임시 루트에 설치한 뒤
    후보로 한 번에 올립니다. 이 경로는 Git 커밋이 필요 없습니다.</p></section>'''
    body += '<section class="panel"><h2>경로별 검증표</h2><p>실제 게스트 증거가 없는 항목은 미검증으로 남습니다. 작업을 열면 단계별 로그와 입력을 볼 수 있습니다.</p>'
    body += '<table class="ki2-routes"><thead><tr><th>작업·후보</th><th>진행 상태</th>'+''.join('<th>'+v+'</th>' for v in ROUTES.values())+'</tr></thead><tbody>'
    states = dict(pending='대기',running='실행 중',succeeded='완료',failed='실패',interrupted='중단')
    rows = data['pipelines'] + data['rows']
    for r in rows:
        status = r.get('status','')
        title = escape(r['kind']+' · '+(r.get('snapshot') or r['id'][:10]))
        body+=f'<tr><th scope="row"><a href="{escape(r["href"])}">{title}</a>'
        for n,pair in r.get('transitions',{}).items():
            body+='<br>'+escape(n+' '+ ' → '.join(pair))
        if r.get('public'):
            body+='<br>공개 기준 <code>'+escape(r['public']['index_sha256'][:12])+'</code>'
        body+='</th><td>'+escape(states.get(status,status) or '상세 보기')
        if status in ('running','pending'):
            body+='<br>'+escape(r.get('phase',''))
        if r.get('error'):
            body+='<details><summary>실패 로그</summary><pre>'+escape((r.get('phase','')+' '+r['error'])[-3000:])+'</pre></details>'
        body+='</td>'
        for key in ROUTES:
            label=r['routes'][key]
            tone={'통과':'pass','실패':'fail'}.get(label,'open')
            body+=f'<td class="route-{tone}">{escape(label)}</td>'
        body+='</tr>'
    if not rows:
        body+='<tr><td colspan="9">등록된 검증 작업이 없습니다.</td></tr>'
    return body+'</tbody></table></section>'
