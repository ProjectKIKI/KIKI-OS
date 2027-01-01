"""현재 후보와 서명된 검증 증적을 다시 대조하는 읽기 전용 통합 화면."""
import json
import re
from html import escape
from ki2buildops import sha
import ki2pipeline


def iso_checks(lib,job):
    import ki2clouddeploy
    result = job.get('result') or {}
    if not result.get('fresh_install_tested'):
        return {},''
    folder=lib.root/'jobs'/job['id']
    try:
        path=folder/'openstack-install-report.json'
        manifest=ki2pipeline.read(folder/'cloud-manifest.json')
        report=ki2pipeline.read(path)
        if (job['status']!='succeeded' or report['status']!='passed' or
                manifest['job_id']!=job['id'] or manifest['iso_sha256']!=result['sha256'] or
                sha(path)!=result['openstack_install_report_sha256'] or
                sha(lib.root/'snapshots'/result['snapshot']/'manifest.json')!=result['snapshot_manifest_sha256']):
            raise ValueError('ISO 또는 설치 보고서 변경')
        policy=ki2clouddeploy.pinned_policy_digest(lib,job,manifest['expected'])
        ki2clouddeploy.validate_result(report,manifest,policy)
        if result.get('osp_pipeline') or manifest.get('verification'):
            if (result.get('osp_pipeline')!=ki2clouddeploy.PIPELINE or
                    not manifest.get('verification') or
                    result.get('osp_manifest_sha256')!=sha(folder/'cloud-manifest.json') or
                    manifest['expected']['profile']!=ki2clouddeploy.PROFILES[job['values']['profile']]):
                raise ValueError('검증 입력 변경')
        ids=[r['boot_id'] for r in report['reports']]
        if not all(ids) or ids!=result['fresh_boot_ids']:
            raise ValueError('부팅 식별자 불일치')
        checks=dict(guest_boot=True,rebooted=True)
        if manifest.get('verification'):
            checks.update(ssh_connected=True,offline_apply_succeeded=True,direct_upgrade=True,
                          default_tls_trust=all(r['checks'].get('tls') is True and r['checks'].get('python_https') is True for r in report['reports']))
        return checks,''
    except (KeyError,TypeError,OSError,ValueError,AttributeError):
        return {},'설치 증거가 누락되었거나 현재 ISO와 일치하지 않습니다.'


def inventory(lib):
    rows=[]
    for proposal in lib.updates.list():
        gates=dict(build='미완료',signature='미검증',vm='미검증',reboot='미검증',gui='미검증',scap='미검증')
        error=str(proposal.get('error') or '')
        checks={}
        if proposal.get('snapshot'):gates['build']='후보 생성됨'
        if proposal.get('validation'):
            try:
                manifest=lib.root/'snapshots'/proposal['snapshot']/'manifest.json'
                if sha(manifest)!=proposal['candidate_manifest_sha256']:raise ValueError('현재 후보 명세 해시가 검증 입력과 다릅니다.')
                current,report,digest=lib.updates.validate_report(proposal['id'])
                if digest!=proposal['validation']['sha256']:raise ValueError('검증 보고서가 승인 후 변경되었습니다.')
                if current.get('candidate_manifest_sha256')!=proposal.get('candidate_manifest_sha256'):raise ValueError('후보 입력 변경')
                checks=report['checks']
                gates.update(signature='통과',vm='통과',reboot='통과' if checks.get('rebooted') is True else '미검증',
                             gui='통과' if checks.get('gnome_session') is True else '미검증')
                rules=report.get('security',{}).get('after',{}).get('rules',[])
                if not proposal.get('security_policy') or checks.get('security_scan_executed') is not True or not rules:
                    gates['scap']='정책·검사 미확인'
                elif any(rule.get('result')=='fail' for rule in rules):gates['scap']='설정 불일치'
                elif any(rule.get('result') not in {'pass','notapplicable'} for rule in rules) or not any(rule.get('result')=='pass' for rule in rules):gates['scap']='관측 오류·미검사'
                else:gates['scap']='통과'
            except (ValueError,OSError,KeyError) as exc:
                error=str(exc)
                checks={}
        elif proposal.get('validation_nonce'):
            try:
                _,report,_=lib.updates.bound_report(proposal['id'])
                error=report.get('error') or report.get('cleanup_error') or ''
                checks={k:False for k,v in report['checks'].items() if v is False}
            except (ValueError,OSError,KeyError) as exc:error=str(exc)
        index_digest=''
        if checks and proposal.get('snapshot') and proposal.get('index_sha256'):
            index=lib.root/'snapshots'/proposal['snapshot']/'repo/index.x86_64.json'
            if index.is_file() and sha(index)==proposal['index_sha256']:index_digest=proposal['index_sha256']
        if checks.get('rebooted') is True:checks=dict(checks,guest_boot=True)
        rows.append(dict(kind='업데이트',routes=ki2pipeline.route_status(checks),id=proposal['id'],package=proposal['package'],
                         snapshot=proposal.get('snapshot',''),index_sha256=index_digest,plan_sha256=proposal.get('plan_sha256','미기록'),
                         manifest_sha256=proposal.get('candidate_manifest_sha256','미기록'),gates=gates,error=error,
                         all_checks_verified=all(value in {'통과','후보 생성됨'} for value in gates.values()),
                         href='/updates/'+proposal['id']))
    jobs=lib.jobs()
    for job in jobs:
        if job.get('kind')!='iso':continue
        result=job.get('result') or {}
        cloud_path=lib.root/'jobs'/job['id']/'cloud-deploy.json'
        checks,error=iso_checks(lib,job)
        try:cloud=json.loads(cloud_path.read_text(encoding="utf-8")) if cloud_path.is_file() else {}
        except (OSError,ValueError):
            cloud={}
            error='클라우드 검증 상태를 읽을 수 없습니다.'
        verified=checks.get('guest_boot') and checks.get('rebooted')
        index_digest=''
        if verified and result.get('snapshot'):
            snapshot=lib.root/'snapshots'/result['snapshot']
            try:
                info=json.loads((snapshot/'manifest.json').read_text(encoding='utf-8'))
                if sha(snapshot/'repo/index.x86_64.json')==info['index_sha256']:index_digest=info['index_sha256']
            except (OSError,ValueError,KeyError):pass
        state=cloud.get('status') or ('요청 대기' if (cloud_path.parent/'cloud-request.json').exists() else '미요청')
        if state=='passed' and not verified:state='증거 재검증 필요'
        rows.append(dict(kind='ISO',routes=ki2pipeline.route_status(checks),status=job['status'],id=job['id'],snapshot=result.get('snapshot',job.get('values',{}).get('snapshot','')),
                         iso_sha256=result.get('sha256','미기록'),index_sha256=index_digest,
                         report_sha256=result.get('openstack_install_report_sha256') if verified else None,
                         profile=job.get('values',{}).get('profile',''),
                         manifest_sha256=result.get('snapshot_manifest_sha256','미기록'),
                         gates=dict(build='생성 완료' if job['status']=='succeeded' else job['status'],
                                    vm='OpenStack · '+('설치 및 첫 부팅 통과' if verified else str(state)),
                                    reboot='서로 다른 부팅 ID 확인' if verified else '미검증',
                                    scap='세 부팅 모두 9/9' if checks.get('direct_upgrade') else '두 부팅 모두 9/9' if verified else '미검증',
                                    update='firewalld 12 → 13 · 재부팅 적용 확인' if checks.get('direct_upgrade') else '미검증',
                                    cleanup='시험 VM·볼륨 삭제 확인' if checks.get('direct_upgrade') else '미확인',
                                    gui='사용자 세션 증적 미연결'),
                         all_checks_verified=False,error=str(error or job.get('error','') or cloud.get('error') or ''),href='/iso-build/jobs/'+job['id']))
    return dict(schema='kiki-validation-overview-v1',rows=rows,pipelines=ki2pipeline.overview(lib,jobs),automatic_promotion=False)


def index_filter(query):
    if 'index' not in query:
        return None
    values = query['index']
    if len(values) != 1 or not re.fullmatch('[a-f0-9]{64}', values[0]):
        raise ValueError('검증 기준 SHA-256은 소문자 16진수 64자리여야 합니다.')
    return values[0]


def page(lib,render,*,index=None):
    data=inventory(lib)
    body='<div class="panel"><h2>릴리즈 검증 결과 통합</h2><p>후보·계획 해시와 현재 서명 증적을 다시 대조합니다. 미검증·누락·변경된 결과를 통과로 표시하지 않습니다. 이 화면은 자동 승격하지 않습니다.</p><p>업데이트 VM 검증과 ISO 새 설치 검증은 별개입니다. GUI 항목은 기존 검증 계약의 로그인 화면 검사이며, 로그인한 사용자 세션 인증은 아닙니다.</p></div>'
    rows = data['rows']
    if index is None:
        body += ki2pipeline.panel(lib, data)
    else:
        rows = [row for row in rows if row.get('index_sha256') == index]
        body += ('<section class="panel"><h3>후보 인덱스 기준 검증 증거</h3>'
                 f'<p><code>{escape(index)}</code></p>'
                 f'<p>인덱스가 일치하고 증거를 다시 확인한 기록 {len(rows)}건</p>'
                 '<p>이 조회는 승인이나 공개 상태를 변경하지 않습니다.</p>'
                 '<a href="/releases/validation">전체 검증 이력</a></section>')
        if not rows:
            body += '<p role="status">이 후보 인덱스와 일치하는 검증 증거가 없습니다.</p>'
    for row in rows:
        e=lambda value:escape(str(value),quote=True)
        body+='<section class="panel"><h3>'+e(row['kind'])+' · <a href="'+e(row['href'])+'">'+e(row['id'])+'</a></h3>'
        body+='<p>스냅샷 '+e(row['snapshot'])+'</p>'
        if row.get('profile'):
            body+='<p>설치 프로필 '+e(row['profile'])+'</p>'
        body+='<dl>'
        for key,label in [('plan_sha256','빌드 계획 SHA'),('manifest_sha256','후보 명세 SHA'),
                          ('iso_sha256','ISO SHA'),('index_sha256','검증 인덱스 SHA'),
                          ('report_sha256','OpenStack 보고서 SHA')]:
            if row.get(key):body+='<dt>'+label+'</dt><dd><code>'+e(row[key])+'</code></dd>'
        body+='</dl>'
        if row.get('report_sha256'):
            body+='<p><a href="'+e(row['href'])+'/cloud-report">OpenStack 상태 JSON</a></p>'
        body+='<table><tr><th>검사</th><th>현재 결과</th></tr>'
        labels=dict(build='패키지·ISO 생성',signature='증적 서명·후보 일치',vm='VM 적용',reboot='재부팅',gui='GUI 로그인 화면',scap='OpenSCAP 설정 검사',update='온라인 업데이트',cleanup='자원 정리')
        body+=''.join('<tr><td>'+labels.get(key,key)+'</td><td>'+e(value)+'</td></tr>' for key,value in row['gates'].items())+'</table>'
        if row['error']:body+='<p role="alert">'+e(row['error'])+'</p>'
        body+='<p>'+('표시한 필수 검사 통과 · 승격은 기존 승인 절차에서 수행' if row['all_checks_verified'] else '검증 미완료 · 상세 기록 확인 필요')+'</p></section>'
    if index is None and not rows and not data['pipelines']:body+='<p>등록된 후보와 ISO가 없습니다.</p>'
    return render('릴리즈 검증 결과',body)


def archived_openstack_inventory(root, package_index, signed_metadata=None):
    """Recheck preserved ISO reports and security policy from read-only evidence."""
    from pathlib import Path
    from types import SimpleNamespace
    root=Path(root)
    index=Path(package_index)
    packages=json.loads(index.read_text(encoding='utf-8'))['packages']
    public=None
    if signed_metadata:
        import ki2ci_stable as stable
        public=stable.snapshot(index.read_bytes(),Path(signed_metadata).read_bytes(),stable.OFFICIAL_DER,True).identity
    catalog={}
    for folder in (root/'snapshots').iterdir():
        path=folder/'manifest.json'
        if not path.is_file():continue
        snapshot=json.loads(path.read_text(encoding='utf-8'))
        key=snapshot['packages']['kiki-security-content']
        policy=next((p for p in packages if p['name']=='kiki-security-content'),None)
        if policy:
            catalog[key]=policy
    def jobs():
        return [json.loads(path.read_text(encoding='utf-8')) for path in sorted((root/'jobs').glob('*/job.json'))]
    lib=SimpleNamespace(root=root,catalog={'binaries':catalog},updates=SimpleNamespace(list=lambda:[]),jobs=jobs)
    result=inventory(lib)
    for row in result['rows']:
        if row['kind']!='ISO':continue
        snapshot=json.loads((root/'snapshots'/row['snapshot']/'manifest.json').read_text(encoding='utf-8'))
        row['candidate_index_sha256']=snapshot.get('index_sha256','')
        row['observed_index_sha256']=sha(index)
        row['observed_publication']=public
        if row['candidate_index_sha256']==row['observed_index_sha256'] and not row['error']:
            row['index_sha256']=row['candidate_index_sha256']
    return result
