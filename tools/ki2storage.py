"""Per-filesystem capacity budgets and reversible retention for CI scratch only."""
from contextlib import contextmanager
from datetime import datetime, timezone
from html import escape
import hashlib
import json
from contextlib import closing
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import threading
import time
import uuid

import ki2buildops as ops

GIB = 1024**3
DAY = 86400
JOB = re.compile(r'\d{8}-\d{6}-\d{4}')
TERMINAL = {'failed','cancelled','interrupted','succeeded'}
# Estimated additional peak GiB, not guarantees or quotas. Local overrides may raise these.
PEAK = {'smoke':.25,'security':.25,'package':2,'kernel':12,'update':6,'bootstrap':4,
        'minimal-systemd':6,'stage2':8,'release':12,'installer-iso':6,'bootiso':4,
        'iso':4,'publish':1,'snapshot':1,'source':4,'sync':1,'pipeline':.25,'upgrade':1}


def check(condition,message):
    if not condition:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def save(path, data):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    temp=path.with_name('.'+uuid.uuid4().hex+'.tmp')
    try:
        with temp.open('x',encoding='utf8') as stream:
            json.dump(data,stream,ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def digest(data):
    return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def gib(size):
    return f'{size:,} B' if 0<size<GIB/100 else f'{size/GIB:,.2f} GiB'


def volume_name(folder):
    if folder.drive:
        return folder.drive
    # Stop at the visible mount in the worker namespace.
    while folder.parent!=folder and not folder.is_mount():
        folder=folder.parent
    return str(folder)


def existing(path):
    path=Path(path).resolve()
    while not path.exists():
        check(path!=path.parent,'저장 경로 확인 실패')
        path=path.parent
    check(path.is_dir(),'저장 경로가 디렉터리가 아닙니다.')
    return path


def volumes(requests, reserve=GIB, busy=None):
    groups={}
    for role,path,size in requests:
        folder=existing(path)
        dev=str(folder.stat().st_dev)
        usage=shutil.disk_usage(folder)
        row=groups.setdefault(dev,dict(device=dev,volume=volume_name(folder),roles=[],total=usage.total,free=usage.free,
                                       peak=0,reserve=reserve,other=(busy or {}).get(dev,0)))
        row['roles'].append(role)
        row['free']=min(row['free'],usage.free)
        row['peak']+=size
    for row in groups.values():
        row['required']=row['peak']+row['reserve']+row['other']
        row['shortfall']=max(0,row['required']-row['free'])
    return list(groups.values())


def budget(root, kind, floor=0):
    path=root/'storage-policy.json'
    policy=read(path) if path.is_file() else {}
    base=PEAK.get(kind,1)
    check(isinstance(policy,dict) and isinstance(policy.get('peak_gib',{}),dict),'저장 공간 정책 형식 오류')
    peak=policy.get('peak_gib',{}).get(kind,base)
    reserve=policy.get('reserve_gib',1)
    check(all(type(x) in (int,float) and 0<x<10**6 for x in (peak,reserve)), '저장 공간 정책 오류')
    return max(floor,int(max(base,peak)*GIB)), int(max(1,reserve)*GIB)


def build_request(config,pipeline,package=None):
    kind='kernel' if package in ('linux','linux-kubernetes') else 'package' if package else pipeline
    peak,reserve=budget(config.artifact_root,kind)
    rows=[('빌드 작업',config.artifact_root/'jobs',peak)]
    if kind in ('bootstrap','minimal-systemd','stage2','release','iso','bootiso','installer-iso','publish'):
        rows.append(('저장소 산출물',config.repo_root/'dist',peak//2))
    if kind in ('stage2','release'):
        tmp=Path(os.environ.get('TMPDIR','/tmp')) if os.name=='posix' else config.artifact_root
        rows.append(('루트 파일시스템',tmp,4*GIB))
    if kind in ('publish','release'):
        rows.append(('게시 준비',config.publish_dir,peak))
    return kind,rows,reserve


def binary_size(lib,key):
    record=lib.catalog['binaries'].get(key)
    if record is None:
        raise ValueError('ISO 패키지가 카탈로그에 없습니다.')
    size=record.get('size')
    if size is None and re.fullmatch(r'[0-9a-f]{64}',key):
        try:
            info=(lib.root/'objects'/key).lstat()
        except OSError as exc:
            raise ValueError('ISO 패키지 크기를 확인할 수 없습니다.') from exc
        if stat.S_ISREG(info.st_mode):
            size=info.st_size
    if type(size) is not int or size<=0:
        raise ValueError('ISO 패키지 크기가 올바르지 않습니다.')
    return size


def release_request(lib,kind,values):
    if kind=='release':kind='snapshot'
    if kind=='pipeline' and values.get('mode')=='upgrade':
        kind='upgrade'
    floor=0
    if kind=='iso' or (kind=='pipeline' and values.get('mode') in ('iso','full')):
        snapshot=values['snapshot'] if kind=='iso' else values['base']
        manifest=read(lib.root/'snapshots'/snapshot/'manifest.json')
        floor=sum(binary_size(lib,key) for key in manifest['packages'].values())*5+2*GIB
        floor=max(floor,budget(lib.root,'iso')[0])
    peak,reserve=budget(lib.root,kind,floor)
    target='tmp' if kind=='upgrade' else 'snapshots' if kind=='snapshot' else 'jobs'
    rows=[('릴리즈 '+kind,lib.root/target,peak)]
    if kind in ('pipeline','sync','source','update-prepare'):
        rows.append(('보관 객체',lib.root/'objects',budget(lib.root,kind)[0]))
    return kind,rows,reserve


@contextmanager
def ledger(clean=False):
    """Optional shared directory for compiler and release workers on the same host."""
    value=os.getenv('KIKI_SPACE_LEDGER')
    if not value:
        check(os.getenv('KIKI_REQUIRE_LEDGER')!='1','공유 예약 필수 · 경로 미설정')
        yield None,{}
        return
    import fcntl
    root=Path(value)
    check(root.is_absolute() and root.is_dir() and not root.is_symlink(),'공유 공간 예약 경로 오류')
    with (root/'capacity.lock').open('a+b') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        busy={}
        for path in root.glob('space-*.json'):
            with path.open('rb') as file:
                try:
                    fcntl.flock(file,fcntl.LOCK_EX|fcntl.LOCK_NB)
                except BlockingIOError:
                    for dev,size in json.load(file).items():
                        check(type(size)==int and size>=0,'공유 예약 데이터 오류')
                        busy[dev]=busy.get(dev,0)+size
                else:
                    if clean:path.unlink()
        yield root,busy


def evaluate(request,busy=None):
    kind,rows,reserve=request
    disks=volumes(rows,reserve,busy)
    return dict(kind=kind,disks=disks,ok=all(not r['shortfall'] for r in disks),
                shared=bool(os.getenv('KIKI_SPACE_LEDGER')))


@contextmanager
def _capacity(request, *, hold=True):
    ticket=None
    try:
        with ledger(clean=hold) as (root,busy):
            report=evaluate(request,busy)
            for row in report['disks']:
                check(not row['shortfall'], '공간 부족 · '+', '.join(row['roles'])+
                      ' · 필요 '+gib(row['required'])+' / 여유 '+gib(row['free'])+' · 부족 '+gib(row['shortfall']))
            if root and hold:
                import fcntl
                ticket=(root/('space-'+uuid.uuid4().hex+'.json')).open('x')
                fcntl.flock(ticket,fcntl.LOCK_EX)
                json.dump({r['device']:r['peak'] for r in report['disks']},ticket)
                ticket.flush()
        yield report
    finally:
        if ticket:
            try:
                Path(ticket.name).unlink(missing_ok=True)
            finally:
                ticket.close()


def preflight(request):
    with capacity(request,hold=False) as report:
        return report


def linked(path):
    return path.is_symlink() or getattr(path,'is_junction',lambda:False)()


def guarded(path):
    check(not linked(path) and path.is_dir() and not path.is_mount(),'링크 또는 마운트 경로는 보호됩니다.')


def fingerprint(folder,deadline=None):
    """Reject foreign filesystems, links and preserved payloads even inside work."""
    guarded(folder)
    device=folder.stat().st_dev
    if sys.platform.startswith('linux'):
        base=folder.resolve()
        for line in Path('/proc/self/mountinfo').read_text(errors='surrogateescape').splitlines():
            point=Path(re.sub(r'\\([0-7]{3})',lambda m:chr(int(m[1],8)),line.split()[4]))
            check(not point.is_relative_to(base),'내부 마운트 보호')
    h=hashlib.sha256()
    size=count=0
    deadline=deadline or time.monotonic()+12
    stack=[folder]
    while stack:
        path=stack.pop()
        check(time.monotonic()<deadline,'검사 시간 초과 · 보호')
        info=path.lstat()
        check(not linked(path) and info.st_dev==device,'링크·다른 볼륨 보호')
        name=path.name.lower()
        check(name not in {'stable','recovery','backup','backups','snapshots','archives','private','restore-tests',
                           '.keep','keep','manifest.sha256'} and
              not name.endswith(('.iso','.ki2','.xfsdump','.vhdx','.qcow2','.pem','.key','.sig','.bak','.tar.gz','.tar.zst','.img','.vhd','.vmdk')),
              '보존 파일 포함')
        # ctime changes for the root on rename. Keep its identity and all child timestamps.
        h.update(repr((str(path.relative_to(folder)),info.st_ino,info.st_mode,info.st_size,
                       info.st_mtime_ns,info.st_ctime_ns if path!=folder else None)).encode())
        if stat.S_ISDIR(info.st_mode):
            check(not path.is_mount(),'마운트 보호')
            stack.extend(sorted(path.iterdir()))
        else:
            check(stat.S_ISREG(info.st_mode) and info.st_nlink==1,'특수 파일·하드링크 보호')
            size+=info.st_size
            count+=1
    return dict(bytes=size,files=count,stamp=h.hexdigest())


def timestamp(value):
    parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
    check(parsed.tzinfo is not None,'완료 시간대 없음')
    return parsed.timestamp()



class Retention:
    """Never touch packages, sources, indexes, logs or release/backup trees."""
    def __init__(self,store,clock=time.time):
        self.store=store
        self.root=store.root
        self.state=self.root/'storage-control'
        self.clock=clock
        self.lock=threading.RLock()
        self.stop=threading.Event()
        self.thread=None

    def settings(self):
        check(not linked(self.state),'정리 상태 경로 오류')
        path=self.state/'policy.json'
        if not path.exists():
            return dict(enabled=False,pins=[],pending={})
        policy=read(path)
        check(not linked(path) and isinstance(policy,dict) and type(policy.get('enabled'))==bool and
              isinstance(policy.get('pins'),list) and all(isinstance(k,str) and JOB.fullmatch(k) for k in policy['pins'])
              and isinstance(policy.get('pending'),dict),'정리 정책 오류')
        return policy

    def preview(self):
        with self.lock:
            settings=self.settings()
            jobs=self.store.jobs_dir
            guarded(jobs)
            now=self.clock()
            active=[]
            protected=[]
            completed=[]
            candidates=[]
            if getattr(self,'drilling',False):active.append('격리 복구 검사')
            if (self.root/'maintenance.json').exists():
                active.append('유지보수')
            for folder in jobs.iterdir():
                if not JOB.fullmatch(folder.name):
                    if (folder/'metadata.json').is_file():
                        active.append('알 수 없는 작업 ID')
                    continue
                key=folder.name
                try:
                    guarded(folder)
                    meta=folder/'metadata.json'
                    check(not linked(meta),'기록 링크')
                    row=read(meta)
                    check(row['id']==key,'작업 식별자 오류')
                    if row['status'] not in TERMINAL:
                        active.append(key)
                        continue
                    completed.append((timestamp(row['finished_at']),key,row))
                except (OSError,ValueError,KeyError,TypeError,AttributeError):
                    active.append(key+' · 기록 확인 필요')
            deadline=time.monotonic()+10
            for i,(finished,key,row) in enumerate(sorted(completed,reverse=True)):
                folder=jobs/key
                work=folder/'work'
                trash=folder/'.ki2-retired'
                try:
                    if linked(work) or linked(trash):
                        raise ValueError('링크 보호')
                    if not (work.exists() or trash.exists()):
                        continue
                    if key in settings['pins'] or (folder/'.keep').exists() or any(
                            row.get(k) for k in ('protected','pinned','stable','recovery','retain','references')):
                        raise ValueError('고정·참조 보호')
                    if trash.exists():
                        guarded(trash)
                        check(not work.exists() and not linked(trash/'receipt.json'),'복구 대상 충돌')
                        receipt=read(trash/'receipt.json')
                        info=fingerprint(trash/'work',deadline)
                        check(receipt['job']==key and receipt['stamp']==info['stamp'],'격리 이후 변경')
                        until=receipt['at']+7*DAY
                        action='purge' if now>=until else 'held'
                    else:
                        check(i>=10,'최근 완료 10건')
                        check(now-finished>=7*DAY,'완료 후 7일 보호')
                        info=fingerprint(work,deadline)
                        until=0
                        action='isolate'
                    candidates.append(dict(job=key,action=action,until=until,metadata=digest(row),**info))
                except (OSError,ValueError,TypeError,KeyError) as exc:
                    protected.append(dict(job=key,reason=str(exc) if isinstance(exc,ValueError) else '검사 불가'))
            return dict(items=candidates,active=active,protected=protected,enabled=settings['enabled'],
                        pins=settings['pins'],pending=settings['pending'],token=digest([candidates,active,settings]))

    def log(self,actor,action,job=''):
        path=self.state/'history.json'
        history=read(path) if path.exists() else []
        history.insert(0,dict(at=self.clock(),actor=actor,action=action,job=job))
        save(path,history[:200])

    def apply(self,item,action,actor):
        key=item['job']
        folder=self.store.jobs_dir/key
        work=folder/'work'
        trash=folder/'.ki2-retired'
        receipt=trash/'receipt.json'
        guarded(folder)
        check(not (self.root/'maintenance.json').exists() and not linked(work) and not linked(trash)
              and not (folder/'.keep').exists() and digest(read(folder/'metadata.json'))==item['metadata'],
              '보호 상태가 변경됐습니다.')
        target=work if action=='isolate' else trash/'work'
        if action!='isolate':
            guarded(trash)
        check(fingerprint(target)['stamp']==item['stamp'],'정리 대상 변경')
        self.log(actor,'시작 '+action,key)
        if action=='isolate':
            trash.mkdir(mode=0o700)
            try:
                save(receipt,dict(job=key,stamp=item['stamp'],at=self.clock()))
                work.rename(trash/'work')
            except Exception:
                receipt.unlink(missing_ok=True)
                trash.rmdir()
                raise
        else:
            check(not work.exists() and not linked(work),'기존 작업 디렉터리 보호')
            if action=='restore':
                target.rename(work)
                # Record a reversible pin in the same policy as explicit pins.
            else:
                check(action=='purge' and item['action']=='purge' and self.clock()>=item['until']
                      and shutil.rmtree.avoids_symlink_attacks,'안전한 만료 삭제 조건 미충족')
                shutil.rmtree(target)
            receipt.unlink()
            trash.rmdir()
        self.log(actor,'완료 '+action,key)

    def change(self,action,data,actor):
        with self.lock,self.store.lock,worker_gate(True):
            settings=self.settings()
            if action=='disable':
                settings.update(enabled=False,pending={})
            else:
                plan=self.preview()
                check(data.get('token')==plan['token'] and data.get('confirm')=='yes',
                      '미리보기가 변경되었거나 확인이 필요합니다. 다시 조회하세요.')
                key=data.get('job','')
                if action=='enable':
                    check(shutil.rmtree.avoids_symlink_attacks,'자동 삭제는 안전한 POSIX 환경에서만 지원합니다.')
                    settings.update(enabled=True,pending={})
                elif action in ('pin','unpin'):
                    check(JOB.fullmatch(key) and (self.store.jobs_dir/key/'metadata.json').is_file(),'작업 ID 오류')
                    pins=set(settings['pins'])
                    if action=='pin':
                        pins.add(key)
                    else:
                        pins.discard(key)
                    settings['pins']=sorted(pins)
                    settings['pending'].pop(key,None)
                else:
                    check(not plan['active'],'진행 중인 빌드 또는 유지보수 작업이 있습니다.')
                    item=next((r for r in plan['items'] if r['job']==key),None)
                    check(item and (action==item['action'] and action in ('isolate','purge')
                                    or action=='restore' and item['action'] in ('held','purge')),
                          '정리 또는 복구 대상이 아닙니다.')
                    self.apply(item,action,actor)
                    if action=='restore':
                        settings['pins']=sorted(set(settings['pins'])|{key})
                    settings['pending'].pop(key,None)
            save(self.state/'policy.json',settings)
            if action in ('pin','unpin','enable','disable'):self.log(actor,action,data.get('job',''))
        if action=='enable':
            self.start()

    def tick(self):
        with self.lock:
            settings=self.settings()
            if not settings['enabled']:
                return
            with self.store.lock,worker_gate(True):
                plan=self.preview()
                if plan['active']:
                    return
                pending={}
                applied=0
                for item in plan['items']:
                    if item['action']=='held':
                        continue
                    key=item['job']
                    previous=settings['pending'].get(key,{})
                    if (not isinstance(previous,dict) or previous.get('digest')!=digest(item)
                            or type(previous.get('due')) not in (float,int) or previous['due']<=0):
                        pending[key]=dict(digest=digest(item),due=self.clock()+DAY)
                    elif previous['due']<=self.clock() and applied<3:
                        applied+=1
                        self.apply(item,item['action'],'자동 정리')
                    else:
                        pending[key]=previous
                settings['pending']=pending
                save(self.state/'policy.json',settings)

    def start(self):
        with self.lock:
            try:
                enabled=self.settings()['enabled']
            except (ValueError,OSError):
                return  # A malformed retention policy must never enable cleanup or block the worker.
            if self.thread or not enabled:
                return
            def loop():
                while not self.stop.wait(3600):
                    try:
                        self.tick()
                    except Exception as exc:
                        self.log('자동 정리','중단 '+type(exc).__name__)
            self.thread=threading.Thread(target=loop,daemon=True,name='ki2-retention')
            self.thread.start()


    def drill(self,token,actor):
        with self.lock,self.store.lock:
            check(not self.preview()['active'],'빌드 또는 유지보수 종료 후 복구를 검사하세요.')
            path,expected=archive_info(self.root)
            check(expected==token,'백업이 변경되었습니다.')
            check(not getattr(self,'drilling',False),'복구 검사 진행 중')
            self.log(actor,'격리 복구 검사 시작')
            self.drilling=True
        def run():
            try:
                with worker_gate(True):
                    check(archive_info(self.root)==(path,expected),'백업 변경')
                    result=verify()
                message=f"격리 복구 검사 통과 · 파일 {result['files']}개 · 복구 사본의 세션 폐기 {result['restored_sessions_revoked']}건"
            except Exception as exc:
                message='격리 복구 검사 실패 · '+type(exc).__name__
            with self.lock:
                self.drilling=False
                self.log(actor,message,expected)
        def verify():
            import sqlite3,fcntl
            with (path.parent/'.backup.lock').open('a+b') as lock:
                fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                check(ops.sha(path)==expected,'백업 SHA 불일치')
                with tempfile.TemporaryDirectory(prefix='.ki2-drill-',dir=path.parent) as tmp:
                    dest=Path(tmp)/'restored'
                    result=ops.restore(path,dest)
                    for db in (dest/'components/auth').glob('*.sqlite3'):
                        with closing(sqlite3.connect(db)) as conn:
                            check(conn.execute('PRAGMA integrity_check').fetchone()[0]=='ok','인증 DB 손상')
                            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='sessions'").fetchone():
                                check(not conn.execute('SELECT 1 FROM sessions LIMIT 1').fetchone(),'세션 폐기 실패')
                    check(ops.sha(path)==expected,'검사 중 백업 변경')
                    return result
        self.drill_thread=threading.Thread(target=run,daemon=True,name='ki2-restore-test')
        try:
            self.drill_thread.start()
        except Exception:
            self.drilling=False
            raise


def archive_info(root):
    value=os.getenv('KIKI_BACKUP_ROOT')
    check(value and Path(value).is_absolute(),'백업 볼륨 경로 미설정')
    folder,reason=destination(root)
    check(folder,reason)
    latest=root/'storage-control/verified.json'
    if latest.is_file():
        backup_plan(root)
    status=read(latest if latest.is_file() else root/'backup-status.json')
    path=Path(status.get('archive',''))
    check(status.get('status')=='passed' and path.is_absolute() and path.parent==folder and
          re.fullmatch(r'kiki-[a-zA-Z0-9_-]+\.tar\.gz',path.name) and path.is_file() and not linked(path),
          '검증된 자동 백업 파일이 필요합니다.')
    expected=status.get('backup',{}).get('sha256','')
    check(re.fullmatch('[0-9a-f]{64}',expected),'백업 SHA 누락')
    return path,expected


def disk_table(rows):
    body='<table><thead><tr><th>볼륨·용도</th><th>전체</th><th>여유</th><th>예상 최대</th><th>기타 예약</th><th>안전 여유</th><th>판정</th></tr></thead><tbody>'
    for row in rows:
        state='부족 '+gib(row['shortfall']) if row['shortfall'] else '충족'
        body+='<tr><th>'+escape(row.get('volume',row['device']))+'<br>'+escape(' · '.join(row['roles']))+'</th>'
        body+=''.join('<td>'+gib(row[k])+'</td>' for k in ('total','free','peak','other','reserve'))
        body+='<td>'+state+'</td></tr>'
    return body+'</tbody></table>'


def job_report(job):
    return ''.join('<details><summary>'+label+'</summary>'+disk_table(job[key]['disks'])+'</details>'
                   for key,label in [('preflight','등록 시 공간 검사'),('capacity','실행 직전 공간 검사')]
                   if isinstance(job.get(key),dict) and job[key].get('disks'))


def dashboard(config):
    paths=[('작업',config.artifact_root/'jobs',0),('소스',config.repo_root,0),
           ('산출물',config.repo_root/'dist',0),('게시 준비',config.publish_dir,0),
           ('임시',Path(os.getenv('TMPDIR','/tmp')) if os.name=='posix' else config.artifact_root,0)]
    backup=os.getenv('KIKI_BACKUP_ROOT')
    target,reason=destination(config.artifact_root)
    if target:
        paths.append(('백업·복구',Path(backup),0))
    with ledger() as (_,busy):
        rows=volumes(paths,budget(config.artifact_root,'package')[1],busy)
        cases=[evaluate(build_request(config,k),busy) for k in ('package','kernel','stage2','installer-iso','release')]
    return dict(disks=rows,cases=cases,backup_state=reason,ledger_id=ledger_id(),backup_connected=any('백업·복구' in r['roles'] for r in rows))


def dashboard_html(config):
    data=dashboard(config)
    blocked=[label for label,case in zip(['KI2','커널','Stage 2','ISO','전체 릴리즈'],data['cases']) if not case['ok']]
    html='<section class="panel"><h2>저장 공간과 복구 상태</h2>'
    html+='<p><strong>'+('공간 부족 · '+', '.join(blocked) if blocked else '현재 공간 기준 충족')+'</strong></p>'
    html+='<p>'+escape(data['backup_state'])+' · <a href="/operations/storage">백업·검증 및 자동 정리 관리</a></p></section>'
    html+='<section class="panel"><h2>디스크별 여유 공간</h2><p>같은 파일시스템의 경로를 합산합니다. 아래 첫 표는 작업 추가 전 상태입니다.</p>'
    html+=disk_table(data['disks'])
    html+='<div id="storage-release" data-ledger="'+data['ledger_id']+'" aria-live="polite">릴리즈 워커 용량 확인 중</div></section>'
    html+='<section class="panel"><h2>작업별 최대 임시 공간 사전 검사</h2><p>설정된 예상치입니다. 등록 및 실행 직전에 다시 검사합니다. '
    html+=('이 워커의 예약 활성' if data['cases'][0]['shared'] else '워커 간 공유 예약 미설정')+'</p>'
    for case,label in zip(data['cases'],['KI2 패키지','커널','Stage 2','설치 ISO','전체 릴리즈']):
        html+='<details><summary>'+label+' · '+('충족' if case['ok'] else '공간 부족')+'</summary>'+disk_table(case['disks'])+'</details>'
    return html+('<details><summary>공간 정책 설정</summary><p>각 워커의 상태 폴더에 있는 '
        'storage-policy.json에서 reserve_gib와 peak_gib 항목으로 기본값을 높일 수 있습니다.</p>'
        '<pre>{"reserve_gib": 2, "peak_gib": {"package": 4, "kernel": 16, "iso": 8}}</pre>'
        '<p>같은 호스트의 Linux 워커는 KIKI_SPACE_LEDGER에 동일한 전용 잠금 폴더를 지정하면 '
        '다른 워커의 예약량을 반영합니다. KIKI_BACKUP_ROOT는 검증된 tar 백업을 보관하는 폴더입니다.</p></details></section>')


def preview_html(manager,admin):
    plan=manager.preview()
    def form(action,label,key='',extra='',token=None):
        if not admin:
            return ''
        return ('<form class="storage-action" method="post" action="/operations/storage">'
                f'<input type="hidden" name="action" value="{action}">'
                f'<input type="hidden" name="token" value="{token or plan["token"]}">'
                f'<input type="hidden" name="job" value="{escape(key)}">{extra}'
                '<label><input type="checkbox" name="confirm" value="yes" required> 확인</label>'
                f'<button>{label}</button></form>')
    def date(value):
        return time.strftime('%Y-%m-%d %H:%M',time.gmtime(value+9*3600))
    import ki2storage_view as view
    report=view.snapshot() if admin else {}
    html=view.overview(sys.modules[__name__],manager,plan,report,admin)
    if admin:
        html+=view.scheduled(report)
    html+='<section class="panel" id="kv-queue"><h2>빌드 임시 작업 · 보존·정리 미리보기</h2><p>임시 work 폴더만 관리합니다. 정상 패키지·ISO·로그·안정본·복구본은 유지합니다.</p>'
    if not admin:
        html+='<p>관리자만 정리 정책 변경과 복구를 실행할 수 있습니다.</p>'
    if plan['active']:
        html+='<p role="alert">정리 보류 · '+escape(', '.join(plan['active']))+'</p>'
    html+='<p>자동 정리 '+('켜짐' if plan['enabled'] else '꺼짐')+' · 매시간 최대 3건 · 공유 예약 시 다른 워커 작업 중 보류 · 자동 실행 24시간 전 예고 · 격리 후 7일간 삭제 금지 · 한국시간</p>'
    if plan['enabled']:
        html+=form('disable','자동 정리 끄기')
    elif shutil.rmtree.avoids_symlink_attacks:
        html+=form('enable','자동 격리 및 만료 삭제 켜기')
    else:
        html+='<p>이 워커에서는 수동 격리 및 복구만 지원합니다.</p>'
    for action,title in [('isolate','격리 후보'),('held','복구 보호 중'),('purge','삭제 가능')]:
        group=[r for r in plan['items'] if r['action']==action]
        html+='<strong>'+title+' '+str(len(group))+'건 · '+gib(sum(r['bytes'] for r in group))+'</strong>　'
    html+='<p>격리 시 공간은 그대로 유지됩니다. 삭제 가능 파일 합계 '+gib(sum(r['bytes'] for r in plan['items'] if r['action']=='purge'))+' · 실제 회수량은 디스크 구성에 따라 다릅니다.</p>'
    html+='<table><thead><tr><th>빌드 작업</th><th>상태</th><th>파일·크기</th><th>자동 실행 예정</th><th>관리</th></tr></thead><tbody>'
    for item in plan['items']:
        key=item['job']
        kind=item['action']
        state={'isolate':'격리 가능','held':'격리 중','purge':'영구 삭제 가능'}[kind]
        if kind=='held':
            state+=' · '+date(item['until'])+'까지 보호'
        actions=''
        if not plan['active']:
            if kind=='isolate':
                actions=form('isolate','격리',key)
            else:
                actions=form('restore','복구',key)
                if kind=='purge' and shutil.rmtree.avoids_symlink_attacks:
                    actions+=form('purge','영구 삭제',key)
        entry=plan['pending'].get(key,{})
        due=date(entry['due']) if entry.get('digest')==digest(item) else '미예약'
        html+=f'<tr><th><a href="/jobs/{key}">{key}</a></th><td>{state}</td><td>{item["files"]}개 · {item["bytes"]:,} B</td><td>{due}</td><td>'+actions+form('pin','보존 고정',key)+'</td></tr>'
    if not plan['items']:
        html+='<tr><td colspan="5">정리 대상이 없습니다.</td></tr>'
    html+='</tbody></table>'
    for key in plan['pins']:
        html+=escape(key)+form('unpin','고정 해제',key)
    html+='<details><summary>보호된 임시 작업 '+str(len(plan['protected']))+'건</summary>'
    for row in plan['protected']:
        html+='<p>'+escape(row['job']+' · '+row['reason'])+'</p>'
    html+='</details></section>'
    html+='<section class="panel"><h2>격리 복구 검사</h2>'
    try:
        archive,expected=archive_info(manager.root)
        html+='<p>'+escape(archive.name)+' · 복원한 임시 사본만 검사하고 종료 시 제거합니다. 운영 파일에는 적용하지 않습니다.</p>'
        html+=form('drill','복구 검사 시작',token=expected)
    except (ValueError,OSError,KeyError):
        html+='<p>검증된 tar 백업이 연결되지 않았습니다. XFS 전체 복구는 별도 백업 서비스에서 검사합니다.</p>'
    html+='</section>'
    html+=view.history(manager,report,admin)
    html+=backup_panel(manager,form)
    html+='<section class="panel">'
    return html+'<a href="/operations/storage">새로고침</a> · <a href="/operations">운영·복구</a></section>'

def ledger_id():
    name=os.getenv('KIKI_SPACE_LEDGER')
    if not name:
        return ''
    root=Path(name)
    check(root.is_absolute() and root.is_dir() and not root.is_symlink(),'공유 예약 경로 확인 필요')
    info=root.stat()
    return digest([info.st_dev,info.st_ino])[:20]


@contextmanager
def worker_gate(exclusive=False):
    """Only hold a lock during work. A process crash releases it automatically."""
    value=os.getenv('KIKI_SPACE_LEDGER')
    if not value:
        check(os.getenv('KIKI_REQUIRE_LEDGER')!='1','공유 예약 필수 · 경로 미설정')
        yield
        return
    import fcntl
    ledger_id()
    with (Path(value)/'maintenance.lock').open('a+b') as handle:
        mode=fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(handle,mode|fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('다른 워커 작업 또는 백업·복구 진행 중') from None
        yield


@contextmanager
def capacity(request, *, hold=True):
    with worker_gate():
        with _capacity(request,hold=hold) as report:
            yield report


def destination(root):
    raw=os.environ.get('KIKI_BACKUP_ROOT','')
    if os.name!='posix':
        return None,'Linux 백업 워커 필요'
    if not raw:
        return None,'백업 경로 미설정 · 호스트 연결 여부 미확인'
    p=Path(raw)
    try:
        if not p.is_absolute() or p.resolve()!=p or not p.is_dir():
            return None,'워커에서 백업 경로 접근 불가'
        if p.stat().st_dev==existing(root).stat().st_dev:
            return None,'작업과 같은 디스크 · 백업 차단'
        if p.stat().st_mode & 0o077 or p.stat().st_uid!=os.geteuid() or not os.access(p,os.R_OK|os.W_OK|os.X_OK):
            return None,'백업 디렉터리 권한 확인 필요 (0700)'
        return p,'별도 백업 디스크 접근 가능'
    except OSError:
        return None,'백업 볼륨 확인 실패'


def backup_plan(root):
    folder,reason=destination(root)
    check(folder,reason)
    check(ledger_id(),'공유 예약 경로 필요')
    config=os.environ.get('KIKI_WEB_BACKUP_CONFIG')
    check(config and Path(config).is_absolute(),'웹 백업 정책 미설정')
    policy=Path(config)
    check(policy.is_file() and not linked(policy) and not (policy.stat().st_mode & 0o022),'웹 백업 정책 권한 오류')
    spec=read(policy)
    check(isinstance(spec,dict) and isinstance(spec.get('components'),dict),'백업 정책 형식 오류')
    paths=spec['components']
    check(paths and all(isinstance(v,str) for v in paths.values()) and set(paths)<=ops.COMPONENTS,'백업 범위 오류')
    marker=folder/'.ki2-volume'
    check(not marker.is_symlink() and marker.is_file() and spec.get('volume_id')
          and marker.read_text().strip()==spec['volume_id'],'백업 볼륨 식별 불일치')
    for source in paths.values():
        p=Path(source)
        check(p.is_absolute() and p.resolve()==p and p.is_dir() and p.parent!=p and
              p.stat().st_dev!=folder.stat().st_dev and not (root/'storage-control').is_relative_to(p),
              '백업 입력 경로 또는 디스크 분리 확인 필요')
    limit=spec.get('max_total_bytes',2*GIB)
    check(type(limit)==int and limit>0,'백업 보관 한도 오류')
    data=dict(destination=str(folder),components=paths,scope='selected',max_total_bytes=limit,
              status_file=str(root/'storage-control/web-backup.json'))
    return data,digest([data,ledger_id(),spec['volume_id'],folder.stat().st_dev,folder.stat().st_ino])


def web_backup(manager,token,actor):
    import ki2autobackup
    with manager.lock,manager.store.lock:
        check(not linked(manager.state),'관리 경로 오류')
        config,expected=backup_plan(manager.root)
        check(expected==token,'백업 계획이 변경되었습니다.')
        check(not manager.preview()['active'],'진행 중인 작업이 있습니다.')
        manager.log(actor,'선택 백업·복구 검사 요청')
        manager.drilling=True
    def run():
        message='백업 보류'
        try:
            with worker_gate(True):
                check(backup_plan(manager.root)[1]==token,'백업 대상 변경')
                result=ki2autobackup.run(config)
                if result['status']=='passed':
                    save(manager.state/'verified.json',result)
                    message='선택 백업·격리 복구 통과 · '+str(result['backup']['files'])+'개'
                else:
                    message='백업·복구 검사 실패 또는 보류 · 기존 백업 유지'
        except Exception as exc:
            message='백업 보류 · '+(str(exc) if isinstance(exc,ValueError) else type(exc).__name__)
        finally:
            with manager.lock:
                manager.drilling=False
                manager.log(actor,message)
    manager.drill_thread=threading.Thread(target=run,daemon=True,name='ki2-web-backup')
    try:
        manager.drill_thread.start()
    except Exception:
        manager.drilling=False
        raise


def backup_panel(manager,form):
    html='<section class="panel"><h2>선택 백업과 복구 검증</h2><p>기존 백업과 운영 파일을 덮어쓰지 않습니다. 선택한 구성의 검증은 전체 서버 복구와 별개입니다.</p>'
    try:
        spec,key=backup_plan(manager.root)
        html+='<p>백업 대상 · '+escape(', '.join(sorted(spec['components'])))+' · 보관 한도 '+gib(spec['max_total_bytes'])+'</p>'
        html+=form('backup','백업 생성 및 격리 복구 검사',token=key)
    except (OSError,ValueError,TypeError):
        html+='<p>'+escape(destination(manager.root)[1])+' · 공유 예약과 볼륨 식별 정책 확인 후 실행 가능합니다.</p>'
    status=manager.state/'web-backup.json'
    if status.is_file():
        try:
            latest=read(status)
            state={'passed':'검증 통과','failed':'실패','deferred':'보류'}.get(latest['status'],'확인 필요')
            html+='<p>최근 백업 시도 · '+escape(latest['at'])+' · '+state+'</p>'
        except (KeyError,TypeError,OSError,ValueError):
            html+='<p>백업 시도 기록 확인 필요</p>'
    verified=manager.state/'verified.json'
    if verified.is_file():
        try:
            v=read(verified)
            html+='<p>최근 검증 성공 · '+escape(v['at'])+' · SHA-256 '+escape(v['backup']['sha256'])+'</p>'
        except (ValueError,KeyError,OSError,TypeError):
            html+='<p>검증 기록 확인 필요</p>'
    return html+'</section>'
