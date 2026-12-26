"""Durable ISO completion outbox. Build success and VM validation stay separate."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import threading
import subprocess
import tempfile
import time
import urllib.request
import urllib.error
import uuid

import ki2installcatalog
from html import escape

PROFILES={'minimal-systemd':'minimal-systemd','gnome50':'desktop-gnome'}
TRIAL_PROJECT='custom-lab-user-7'
PIPELINE='ki2-osp-v1'


def verification(config):
    if 'verification' not in config:
        return {}
    v=config['verification']
    if ('trial_update' in config or config.get('auto_gnome') is not False or
            not isinstance(v,dict) or set(v)!={'projectId','index','baseline','archive'} or
            not isinstance(v.get('projectId'),str) or not re.fullmatch('[a-f0-9]{32}',v['projectId']) or
            not all(isinstance(v[k],str) and re.fullmatch('[a-f0-9]{64}',v[k])
                    for k in ('index','baseline','archive')) or v['index']==v['baseline'] or
            not re.fullmatch(r'(?:https://[\w.-]+(?::\d+)?|http://127\.0\.0\.1:\d+)',config.get('endpoint',''))):
        raise ValueError('OpenStack 검증 프로젝트·업데이트 기준·전용 주소를 확인하세요.')
    return dict(v,schema=PIPELINE,project=TRIAL_PROJECT)


def pin_automatic(lib,job):
    """Only newly submitted ISOs may incur automatic verification costs."""
    try:
        config=configuration(lib)
        profiles=config.get('auto_profiles',[])
        policy=verification(config)
        if (policy and config.get('enabled') is True and isinstance(profiles,list)
                and job['values']['profile'] in profiles):
            job['osp_auto']=policy
    except (OSError,ValueError,TypeError):
        # A broken verifier must not prevent an ISO build.
        return


def trial_config(config):
    if 'trial_update' not in config:
        return {}
    update=config['trial_update']
    if (config.get('auto_gnome') is not False or
            not re.fullmatch(r'http://127\.0\.0\.1:[0-9]{1,5}',config.get('endpoint','')) or
            not isinstance(update,dict) or set(update)!={'index','target'} or
            not all(re.fullmatch('[0-9a-f]{64}',v) for v in update.values())):
        raise ValueError('시험 배포에는 로컬 전용 주소와 고정된 업데이트 해시가 필요합니다.')
    return dict(trialProject=TRIAL_PROJECT,trialUpdate=update)


def configuration(lib):
    path=Path(os.environ.get('KI2_CLOUD_DEPLOY_CONFIG',str(lib.root/'cloud-deploy-config.json')))
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def eligible(job):
    v=job['values']
    return (job['kind']=='iso' and job['status']=='succeeded' and
            (job.get('result') or {}).get('cloud_install_supported') is True and
            v.get('profile') in PROFILES and v.get('vm_group','') in ('','vm-kvm'))


def automatic(job,config):
    if 'verification' in config:
        profiles=config.get('auto_profiles',[])
        return (eligible(job) and config.get('enabled') is True and isinstance(profiles,list)
                and job['values']['profile'] in profiles and job.get('osp_auto')==verification(config))
    return (eligible(job) and config.get('enabled') is True and config.get('auto_gnome',True) is True
            and not job.get('osp_auto') and job['values']['profile']=='gnome50' and not job['values'].get('pipeline_id'))


def manual(job,config):
    allowed=config.get('manual_profiles',[])
    return (eligible(job) and config.get('enabled') is True and isinstance(allowed,list)
            and job['values']['profile'] in allowed and not automatic(job,config))


def enqueue(lib,job_id,data,actor):
    from ki2release import save,now
    with lib.lock:
        job=lib.job(job_id)
        if not manual(job,configuration(lib)):
            raise ValueError('이 ISO의 OpenStack 시험 배포가 허용되지 않았습니다.')
        result=job['result']
        if data.get('confirm')!='yes' or data.get('sha256')!=result['sha256']:
            raise ValueError('ISO 해시와 시험 VM 생성 동의를 확인하세요.')
        folder=lib.root/'jobs'/job_id
        if any((folder/f).exists() for f in ['cloud-request.json','cloud-deploy.json','cloud-manifest.json']):
            raise ValueError('이미 요청한 ISO입니다. 기존 시험 결과를 확인하세요.')
        save(folder/'cloud-request.json',dict(actor=actor,at=now(),verification=verification(configuration(lib)),sha256=result['sha256'],
                                             profile=job['values']['profile'],snapshot=job['values']['snapshot']))


def panel(lib,job,admin):
    if job['kind']!='iso':return '',False
    folder=lib.root/'jobs'/job['id']
    title='<h2>OpenStack 시험 배포</h2>'
    if not eligible(job):
        return title+'<p>무인 설치를 지원하는 완료된 Minimal 또는 GNOME ISO가 필요합니다. Hyper-V 전용 구성은 제외됩니다.</p>',False
    try:
        config=configuration(lib)
        policy=verification(config)
    except (ValueError,OSError,TypeError):return title+'<p>배포 설정 확인 필요</p>',False
    note='<p>별도 시험 VM에서 설치 후 디스크 부팅과 재부팅, 패키지와 OpenSCAP 9개 규칙을 검사합니다. 자동 승격은 없습니다.</p>'
    if policy:
        note+=('<p>전용 프로젝트 custom-lab-user-7 · 서명 설치 → SSH 부팅·재부팅 → '
               'firewalld 12 → 13 업데이트 → OpenSCAP 재검사 → 시험 VM·볼륨 정리. '
               '오류가 발생하면 자원을 보존합니다.</p>')
    request=folder/'cloud-request.json'
    if request.exists():
        return title+note+'<p>'+('배포 요청 대기' if manual(job,config) else '배포 중지 · 설정 확인 필요')+'</p>',manual(job,config)
    if automatic(job,config):return title+note+'<p>자동 배포 대기</p>',True
    if not manual(job,config):
        help_text=('<details><summary>관리자 설정 안내</summary><p>릴리즈 워커의 KI2_CLOUD_DEPLOY_CONFIG에서 '
                   '시험 배포 서비스 endpoint와 요청 서명용 signing_key 경로를 지정하세요. '
                   '수동 시험 전용 설정은 enabled=true, auto_gnome=false, '
                   'manual_profiles=["minimal-systemd","gnome50"]입니다. '
                   '키 파일은 웹에 업로드하지 마세요. 시험 프로젝트와 VM·볼륨 정리 정책은 배포 서비스에서 확인하세요.</p></details>') if admin else ''
        return title+note+'<p>시험 배포 비활성 · 워커 설정 확인 필요</p>'+help_text,False
    if not admin:return title+note+'<p>관리자만 시험 VM을 요청할 수 있습니다.</p>',False
    digest=escape(job['result']['sha256'])
    return (title+note+f'<form method="post" action="/iso-build/jobs/{job["id"]}/openstack">'
            f'<code>{digest}</code><input type="hidden" name="sha256" value="{digest}">'
            '<label><input type="checkbox" name="confirm" value="yes" required> 설정된 시험 환경에 VM과 볼륨을 생성합니다. 비용이 발생할 수 있습니다.</label>'
            '<button>OpenStack 설치 시험 요청</button></form>'),False

PART_BYTES = 256 * 1024**2


def api(config, method, route, value=None):
    body = json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode() if value is not None else b''
    stamp = str(int(time.time())); nonce = uuid.uuid4().hex
    digest = hashlib.sha256(body).hexdigest()
    message = '\n'.join([method, route, stamp, nonce, digest]).encode()
    with tempfile.TemporaryDirectory(prefix='kiki-machine-sign-') as directory:
        path=Path(directory)/'message';path.write_bytes(message)
        signature=subprocess.run(['openssl','pkeyutl','-sign','-rawin','-inkey',config['signing_key'],'-in',str(path)],check=True,capture_output=True,timeout=10).stdout.hex()
    request = urllib.request.Request(config['endpoint'].rstrip('/')+route, body if value is not None else None,
        method=method, headers={'Content-Type': 'application/json', 'Accept':'application/json','User-Agent':'KIKI-Build-Deploy/1.0', 'X-Kiki-Time': stamp, 'X-Kiki-Nonce': nonce,
                               'X-Kiki-Signature': signature})
    with urllib.request.urlopen(request, timeout=45) as response:
        return json.load(response)


def publish_parts(iso, directory, sha):
    directory.mkdir(exist_ok=True)
    manifest = directory/'index.json'
    if manifest.exists():
        result = json.loads(manifest.read_text(encoding="utf-8"))
        if result['iso_sha256'] != sha(iso): raise ValueError('published ISO changed')
        for part in result['parts']:
            path = directory/(part['sha256']+'.part')
            if path.stat().st_size != part['bytes'] or sha(path) != part['sha256']:raise ValueError('published ISO part changed')
        return result['parts']
    parts = []
    with iso.open('rb') as source:
        while block := source.read(PART_BYTES):
            digest = hashlib.sha256(block).hexdigest(); target = directory/(digest+'.part')
            temporary = target.with_suffix('.pending')
            temporary.write_bytes(block);temporary.replace(target)
            parts.append({'sha256': digest, 'bytes': len(block)})
    from ki2release import save
    save(manifest, {'schema': 'kiki-cloud-artifact-v1', 'iso_sha256': sha(iso), 'parts': parts})
    return parts


POLICY_FILES = ['kiki-desktop-xccdf.xml','kiki-desktop-oval.xml','kiki-cpe.xml']


def package_policy_digest(package, package_sha256, critical):
    import hashlib, tarfile
    from ki2release import sha
    if sha(package)!=package_sha256:raise ValueError('security policy package changed')
    digest=hashlib.sha256()
    with tarfile.open(package) as archive:
        for name in POLICY_FILES:
            path='/usr/share/kiki-security/'+name
            member=archive.getmember('rootfs'+path)
            if not member.isfile():raise ValueError('security policy must be a regular file')
            payload=archive.extractfile(member).read()
            if hashlib.sha256(payload).hexdigest()!=critical.get(path):raise ValueError('security policy payload mismatch')
            digest.update(name.encode()+b'\0'+payload)
    return digest.hexdigest()


def pinned_policy_digest(lib, job, expected):
    snapshot=lib.root/'snapshots'/job['values']['snapshot']
    manifest=json.loads((snapshot/'manifest.json').read_text(encoding="utf-8"))
    record=lib.catalog['binaries'][manifest['packages']['kiki-security-content']]
    if record['sha256']!=expected['packages']['kiki-security-content']:raise ValueError('security policy input binding mismatch')
    return package_policy_digest(snapshot/'packages'/record['file'],record['sha256'],expected['critical_files'])


def expected_install(lib, job):
    from ki2release import closure, sha
    snapshot = lib.root/'snapshots'/job['values']['snapshot']
    manifest = json.loads((snapshot/'manifest.json').read_text(encoding="utf-8"))
    binaries = {n: lib.catalog['binaries'][s] for n,s in manifest['packages'].items()}
    catalog = ki2installcatalog.load(lib.root/'jobs'/job['id']/'package-groups.json')
    profile=PROFILES[job['values']['profile']]
    groups=['minimal' if profile=='minimal-systemd' else profile,'security-audit']
    if job['values'].get('vm_group'):groups.append(job['values']['vm_group'])
    selected = ki2installcatalog.expand(catalog, groups)
    order = closure(binaries, selected['packages'])
    critical = {}
    names = ['ki2ctl','openscap','kiki-security-content','linux','openssh']
    if profile=='desktop-gnome':
        names += ['kiki-installer-tui','kiki-admin','gnome-control-center','nautilus','gnome-console','readline','kiki-desktop-defaults']
    else:
        names += [n for n in ['systemd','nftables','kiki-minimal-security','readline'] if n in order]
    names += [n for n in ['qemu-guest-agent','hyperv-daemons','kiki-vm-tools'] if n in order]
    for name in names:
        package = lib.repo.read_package_manifest(snapshot/'packages'/binaries[name]['file'])
        for entry in package['files']:
            path = entry['path']
            vm_policy=name in {'qemu-guest-agent','hyperv-daemons','kiki-vm-tools'} and path.startswith(('/usr/sbin/','/usr/lib/systemd/system/','/usr/libexec/hypervkvpd/','/etc/qemu/'))
            if entry['type']=='file' and (vm_policy or path.startswith(('/usr/bin/','/usr/libexec/kiki-security','/usr/share/kiki-security/','/boot/')) or path in ['/usr/lib/libreadline.so.8.3','/usr/lib/libhistory.so.8.3','/usr/sbin/sshd','/etc/ssh/sshd_config','/etc/ssh/sshd_config.d/00-kiki-defaults.conf','/etc/kiki/desktop-firewall.nft','/usr/lib/systemd/system/kiki-desktop-firewall.service','/etc/ki2/repos.d/default.repo','/etc/ki2/trust/kiki-development.ed25519.pub']):
                critical[path] = entry['sha256']
    result = {'profile':profile,'groups':selected['groups'], 'packages':{n:binaries[n]['sha256'] for n in order},
            'catalog_sha256':sha(lib.root/'jobs'/job['id']/'package-groups.json'), 'critical_files':critical,
            'security_policy_sha256':critical['/usr/share/kiki-security/kiki-desktop-xccdf.xml']}
    result['security_policy_sha256']=pinned_policy_digest(lib,job,result)
    return result


def validate_result(response, manifest, expected_policy=None):
    policy_spec=manifest.get('verification')
    if policy_spec and (response.get('projectName')!=TRIAL_PROJECT or
                        response.get('projectId')!=policy_spec['projectId']):
        raise ValueError('verification project mismatch')
    if 'trialProject' in manifest:
        if response.get('projectName')!=TRIAL_PROJECT or manifest['trialProject']!=TRIAL_PROJECT:
            raise ValueError('unexpected trial project')
    if response.get('id')!=manifest['job_id'] or response.get('iso_sha256')!=manifest['iso_sha256']:
        raise ValueError('deployment report identity mismatch')
    if response.get('status')!='passed':return
    reports=response.get('reports',[]);expected=manifest['expected']
    if len(reports)!=2 or not all(r.get('boot_id') for r in reports) or reports[0].get('boot_id')==reports[1].get('boot_id') or not response.get('runtimeVmId'):
        raise ValueError('VM report does not prove two distinct disk boots')
    if policy_spec:
        validate_pipeline(response,manifest,expected_policy or expected['security_policy_sha256'])
    if 'trialProject' in manifest:
        before=expected['packages']['base-files']
        after=manifest['trialUpdate']['target']
        if (before==after or reports[0].get('baseFilesHash')!=before or
                reports[1].get('baseFilesHash')!=after or
                reports[1].get('checks',{}).get('offline_update') is not True or
                reports[1].get('updateIndex')!=manifest['trialUpdate']['index'] or
                any(r.get('install_plan_profile')!=expected['profile'] for r in reports)):
            raise ValueError('trial update evidence missing')
    for report in reports:
        if report.get('status')!='passed' or not isinstance(report.get('checks'),dict) or not report['checks'] or not all(v is True for v in report['checks'].values()):
            raise ValueError('VM checks have not all passed')
        if report.get('vm_id')!=response['runtimeVmId'] or report.get('iso_sha256')!=manifest['iso_sha256'] or report.get('catalog_sha256')!=expected['catalog_sha256']:
            raise ValueError('VM report input binding mismatch')
        if report.get('installed_count')!=len(expected['packages']) or report.get('critical_files_checked')!=len(expected['critical_files']):
            raise ValueError('VM report does not cover all package inputs')
        scap=report.get('scap',{})
        policy=expected_policy or expected['security_policy_sha256']
        if expected_policy:
            paths=['/usr/share/kiki-security/'+name for name in POLICY_FILES]
            if any(path not in expected['critical_files'] for path in paths):raise ValueError('OpenSCAP policy file coverage missing')
            if report.get('policy_content_files')!={p:expected['critical_files'][p] for p in paths}:raise ValueError('OpenSCAP policy file hashes differ')
            # Early v1 manifests accidentally anchored the XCCDF file alone.
            # Preserve those immutable inputs, but compare the scan against the
            # independent bundle digest recomputed from their signed package.
            if expected['security_policy_sha256'] not in [policy,expected['critical_files'][paths[0]]]:raise ValueError('OpenSCAP policy anchor mismatch')
        if scap.get('policy_sha256')!=policy or len(scap.get('rules',[]))!=9 or any(r.get('result')!='pass' for r in scap['rules']):
            raise ValueError('unchanged nine-rule OpenSCAP scan did not pass')


def validate_pipeline(response,manifest,policy):
    spec=manifest['verification']
    first,second=response['reports']
    result=response['update']
    profile=manifest['expected']['profile']
    ids=[response[k] for k in ('installerVmId','runtimeVmId','targetVolumeId')]
    if (spec['schema']!=PIPELINE or spec['project']!=TRIAL_PROJECT or
            len(set(ids))!=3 or not all(str(uuid.UUID(x))==x for x in ids) or
            response.get('cleanupStatus')!='confirmed' or response.get('removed')!=ids or
            response.get('installationVerified') is not True):
        raise ValueError('installation or cleanup evidence missing')
    required={'all_expected_package_hashes','exact_package_set','critical_payload_file_hashes',
              'services_active','ssh_root_login_denied','all_nine_security_rules_pass',
              'installed_virtual_disk','uefi_disk_boot','installed_plan_package_selection',
              'multi_user_target' if profile=='minimal-systemd' else 'graphical_target'}
    for row in (first,second):
        if row.get('install_plan_profile')!=profile or not required.issubset(row['checks']):
            raise ValueError('installation checks missing')
    if (result.get('package')!='firewalld' or result.get('from')!='12' or result.get('to')!='13'
            or result.get('baseline')!=spec['baseline'] or result.get('index')!=spec['index']
            or result.get('archive')!=spec['archive'] or result.get('passed') is not True
            or result.get('vm')!=ids[1] or result.get('before')!=second['boot_id']
            or not result.get('boot') or result['boot'] in (first['boot_id'],second['boot_id'])
            or result.get('ssh') is not True or result.get('services') is not True):
        raise ValueError('signed update or third boot not verified')
    for scan in (first['scap'],second['scap'],result['scap']):
        rules=scan['rules']
        if (scan['policy_sha256']!=policy or scan['status']!='completed' or len(rules)!=9
                or len({r['id'] for r in rules if r['result']=='pass' and r['id']})!=9
                or {r['id'] for r in rules}!={r['id'] for r in first['scap']['rules']}):
            raise ValueError('OpenSCAP evidence incomplete')


def tick(lib, config):
    from ki2release import read, save, sha, now
    if config.get('enabled') is not True:return
    trial=trial_config(config)
    policy=verification(config)
    jobs=list(reversed(lib.jobs()))
    # Always reconcile the active request before admitting another build.
    if policy:
        jobs.sort(key=lambda job:not (lib.root/'jobs'/job['id']/'cloud-deploy.json').exists())
    for job in jobs:
        result = job.get('result') or {}
        if not eligible(job):continue
        directory = lib.root/'jobs'/job['id']; statefile = directory/'cloud-deploy.json'
        state = read(statefile) if statefile.exists() else {}
        if state.get('status') in ['passed','failed','needs-review']:continue
        if not state.get('submitted'):
            request=directory/'cloud-request.json'
            if request.exists():
                if not manual(job,config):continue
                pinned=read(request)
                if pinned.get('verification',{})!=policy:
                    save(statefile,dict(status='needs-review',error='시험 정책이 변경되었습니다.',at=now()))
                    continue
                if (pinned['sha256'],pinned['profile'],pinned['snapshot'])!=(result['sha256'],job['values']['profile'],job['values']['snapshot']):
                    save(statefile,dict(status='needs-review',error='배포 요청 이후 입력 변경',at=now()))
                    continue
            elif not automatic(job,config):continue
            iso = directory/result['file']
            if (iso.stat().st_size!=result['bytes'] or sha(iso)!=result['sha256'] or
                    sha(directory/'package-groups.json')!=result['catalog_sha256'] or
                    sha(lib.root/'snapshots'/job['values']['snapshot']/'manifest.json')!=result['snapshot_manifest_sha256']):
                save(statefile,dict(status='needs-review',error='ISO·카탈로그·스냅샷 변경',at=now()))
                continue
            import ki2storage
            reserve=ki2storage.budget(lib.root,'iso')[1]
            if not (directory/'cloud-artifact/index.json').exists() and shutil.disk_usage(directory).free < result['bytes']+reserve:
                save(statefile,dict(status='waiting-space',error='OpenStack 전송 사본 생성 공간 부족',at=now()))
                break
            expected = expected_install(lib, job)
            parts = publish_parts(iso, directory/'cloud-artifact', sha)
            manifest = {'schema':'kiki-cloud-build-v1', 'job_id':job['id'], 'iso_sha256':result['sha256'],
                        'iso_bytes':result['bytes'], 'parts':parts, 'snapshot':job['values']['snapshot'], 'expected':expected}
            if trial and expected['packages']['base-files']==trial['trialUpdate']['target']:
                save(statefile,dict(status='needs-review',error='동일한 base-files로 업데이트를 검증할 수 없습니다.',at=now()))
                continue
            manifest.update(trial)
            if policy:
                manifest['verification']=policy
            if trial or policy:
                manifest['seedPublicKeySha256']=result['cloud_install_public_key_sha256']
            save(directory/'cloud-manifest.json',manifest)
            state=dict(submitted=True,status='queued',at=now(),manifest_sha256=sha(directory/'cloud-manifest.json'))
            save(statefile,state)
            try:api(config,'POST','/api/kiki-builds',manifest)
            except urllib.error.HTTPError as error:
                if error.code in (400,401,403,413,422):
                    save(statefile,{**state,'status':'needs-review','error':f'검증기 접수 거절 · HTTP {error.code}'})
                else:
                    save(statefile,{**state,'error':f'접수 상태 확인 필요 · HTTP {error.code}'})
                break
            except (OSError,ValueError,subprocess.SubprocessError):
                save(statefile,{**state,'error':'배포 접수 응답 없음 · 중복 생성 방지를 위해 상태만 조회합니다.'})
                break
        saved=read(directory/'cloud-manifest.json')
        if saved.get('verification',{})!=policy:
            save(statefile,{**state,'status':'needs-review','error':'검증 정책 변경 · 이전 작업 확인 필요'})
            continue
        if {k:saved[k] for k in ('trialProject','trialUpdate') if k in saved}!=trial:
            continue
        try:response = api(config,'GET','/api/kiki-builds/'+job['id'])
        except (OSError,ValueError,subprocess.SubprocessError):
            save(statefile,{**state,'error':'배포 서비스 상태 조회 실패 · 다음 주기에 다시 확인합니다.'})
            break
        manifest=read(directory/'cloud-manifest.json')
        try:
            digest=sha(directory/'cloud-manifest.json')
            if (state.get('manifest_sha256',digest)!=digest or manifest['job_id']!=job['id'] or manifest['iso_sha256']!=result['sha256']
                    or manifest['expected']['profile']!=PROFILES[job['values']['profile']]
                    or manifest['expected']['catalog_sha256']!=result['catalog_sha256']):
                raise ValueError('OpenStack 입력 불일치')
            pinned_policy=pinned_policy_digest(lib,job,manifest['expected']) if response.get('status')=='passed' else None
            validate_result(response,manifest,pinned_policy)
        except (ValueError,KeyError,TypeError,AttributeError):
            save(statefile,dict(submitted=True,status='needs-review',error='OpenStack 요청과 검증 증거가 일치하지 않습니다.',at=now()))
            continue
        if response.get('status') == 'passed':
            save(directory/'openstack-install-report.json',response)
            reports=response.get('reports',[])
            current=lib.job(job['id']);result={**current['result'],'fresh_install_tested':True,'fresh_install_status':'passed','fresh_vm_id':response['runtimeVmId'],
                'fresh_boot_ids':[r['boot_id'] for r in reports],'openstack_install_report_sha256':sha(directory/'openstack-install-report.json'),'gdm_login_tested':False}
            if policy:
                result.update(osp_pipeline=PIPELINE,osp_manifest_sha256=digest,
                              osp_update_boot=response['update']['boot'])
            save(directory/'result.json',result)
            lib.update(current,result=result)
        save(statefile, {**response,'submitted':True,'at':now(),'manifest_sha256':digest})
        # One active deployment at a time; the ISO builder itself remains free.
        if response.get('status') not in ['passed','failed','needs-review']:break


def start(lib):
    configfile = Path(os.environ.get('KI2_CLOUD_DEPLOY_CONFIG',str(lib.root/'cloud-deploy-config.json')))
    if not configfile.is_file():return
    def work():
        from ki2release import save, now
        while not lib.stop.is_set():
            try:tick(lib,json.loads(configfile.read_text(encoding="utf-8")))
            except Exception as error:save(lib.root/'cloud-deploy-error.json',{'at':now(),'error':type(error).__name__})
            lib.stop.wait(20)
    threading.Thread(target=work,daemon=True,name='cloud-deploy-outbox').start()
