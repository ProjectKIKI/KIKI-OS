"""Storage overview rendered by the existing authenticated build console."""
from html import escape
import json
import os
from pathlib import Path
import time

KINDS={'rootfs':'ISO 제작 임시 폴더','scratch':'실패 ISO 임시 폴더','iso':'실패 ISO 조각','package':'실패 패키지'}
ACTIONS={'isolate':'격리','restore':'복구','purge':'만료 삭제','pin':'보존 고정','unpin':'고정 해제',
         'enable':'자동 정리 켜기','disable':'자동 정리 끄기'}
INVALID=(OSError,ValueError,TypeError,OverflowError,KeyError,AttributeError,IndexError)
CSS="""<style>
.kv-storage{color:#172b4b;line-height:1.65;overflow-wrap:anywhere}
.kv-storage .kv-row,.kv-storage .kv-line{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px}
.kv-storage .kv-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,295px),1fr));gap:14px;margin:14px 0}
.kv-storage .kv-card{border:1px solid #dce4f1;background:#f8faff;padding:16px;border-radius:14px;min-width:0}
.kv-storage .kv-card b{font-size:16px}.kv-storage .kv-card strong{font-size:23px;font-variant-numeric:tabular-nums;color:#1648ba}
.kv-storage .kv-card p{margin:7px 0;font-size:14px}.kv-storage .kv-chip{font-size:13px;font-weight:700;border-radius:8px;background:#def6ed;color:#09654e;padding:3px 9px}
.kv-storage .kv-warn,.kv-storage [role=alert]{background:#fff2db;color:#864800;padding:4px 8px;border-radius:7px}
.kv-storage progress{width:100%;display:block;height:14px;accent-color:#345fee;margin:10px 0}
.kv-storage .kv-muted{font-size:13px;color:#526582}.kv-storage .kv-line{font-size:14px;border-top:1px solid #e2e8f2;padding:10px 0;justify-content:start}
.kv-storage .kv-line time{font-variant-numeric:tabular-nums;color:#526582}.kv-storage .kv-line code{font-size:12px;color:#264a89;overflow-wrap:anywhere}
.kv-storage .kv-line span:last-child{margin-left:auto}.kv-storage details{padding:7px 0}.kv-storage summary{cursor:pointer;font-weight:700}
.kv-storage a{display:inline-block;padding:4px 6px}.kv-storage h2,.kv-storage h3{margin:0}
.kv-storage [id],#kv-queue,#kv-history{scroll-margin-top:90px}
</style>"""


def date(ts):
    if type(ts) not in (int,float) or not 0<ts<32503680000:
        raise ValueError('invalid time')
    return time.strftime('%Y-%m-%d %H:%M',time.gmtime(ts+32400))


def size(n):
    if type(n)!=int or n<0:
        raise ValueError('invalid size')
    if not n:
        return '0 B'
    for exp,name in ((30,'GiB'),(20,'MiB'),(10,'KiB')):
        if n>=1<<exp:
            return f'{n/(1<<exp):,.2f} {name}'
    return f'{n} B'


def load(path):
    if path.resolve(strict=True)!=path or not path.is_file() or path.stat().st_size>2**20:
        raise ValueError('invalid status source')
    return json.loads(path.read_bytes())


def snapshot():
    try:
        root=Path(os.environ['KIKI_SPACE_LEDGER'])
        result=load(root/'storage-view.json')
        if result['version']==1 and 0<=time.time()-result['created']<=900:
            return result
    except INVALID:
        pass
    return {}


def badge(label, warn=False):
    return '<span class="kv-chip'+(' kv-warn' if warn else '')+'">'+escape(label)+'</span>'


def card(row):
    name=escape(' · '.join(row['roles']))
    free,total=row['free'],row['total']
    used=total-free
    percent=100*used/total if total else 0
    available=max(0,free-row['required'])
    return (f'<div class="kv-card"><div class="kv-row"><b>{name}</b>'
            +badge(f'사용률 {percent:.1f}%',percent>=85)+f'</div><strong>{size(free)}</strong> 여유'
            f'<progress aria-label="{name} 사용률" max="100" value="{percent:.2f}"></progress>'
            f'<p>사용 {size(used)} / 전체 {size(total)}</p>'
            f'<div class="kv-muted">예약 {size(row["other"])} · 최소 여유 {size(row["reserve"])}'
            f'<br>예약 반영 후 가용 {size(available)}</div></div>')


def overview(storage,manager,plan,report,admin):
    now=time.time()
    html=CSS+'<section class="panel kv-storage"><div class="kv-row"><h2>디스크 사용량</h2>'
    html+='<a href="/operations/storage">새로고침</a></div>'
    html+='<div class="kv-muted">'+date(now)+' 기준 · 한국시간 · 같은 디스크의 경로는 한 번만 계산합니다.</div>'
    try:
        paths=[('빌드 작업',manager.root,0)]
        backup=os.getenv('KIKI_BACKUP_ROOT')
        if hasattr(storage,'destination'):
            backup=storage.destination(manager.root)[0]
        if backup and Path(backup).is_dir() and Path(backup).stat().st_dev!=manager.root.stat().st_dev:
            paths.append(('백업·복구',Path(backup),0))
        with storage.ledger() as (_,busy):
            rows=storage.volumes(paths,storage.budget(manager.root,'package')[1],busy)
        html+='<div class="kv-grid">'+''.join(card(d) for d in rows)+'</div>'
        if len(rows)<2:
            html+='<p role="alert">별도 백업 디스크 연결을 확인할 수 없습니다.</p>'
    except INVALID:
        html+='<p role="alert">디스크 용량 조회 실패 · 운영·복구 메뉴에서 연결을 확인하세요.</p>'
    html+='<nav aria-label="저장 공간 바로가기"><a href="#kv-policy">자동 정리 정책</a> · <a href="#kv-queue">정리 대상 미리보기</a> · <a href="#kv-history">처리 이력</a> · <a href="/operations">운영·복구</a></nav></section>'
    html+='<section class="panel kv-storage" id="kv-policy"><h2>자동 정리 정책</h2><div class="kv-grid">'
    html+='<div class="kv-card"><div class="kv-row"><b>빌드 임시 작업</b>'+badge('켜짐' if plan['enabled'] else '꺼짐',not plan['enabled'])+'</div>'
    html+='<p>최근 완료 10건과 완료 후 7일 이내 작업을 보호합니다. 실행 24시간 전 예고하고 격리 후 7일 동안 복구할 수 있습니다.</p>'
    html+=f'<div class="kv-muted">진행 중 {len(plan["active"])}건 · 보호 {len(plan["protected"])}건 · 고정 {len(plan["pins"])}건</div></div>'
    if admin:
        for key,title,desc in (
            ('failed','실패 패키지·ISO 조각','매일 05:45~05:55 · 실패 후 30일, 예고 7일. 참조가 없고 다른 디스크의 보관본과 일치할 때 24시간당 최대 1개를 삭제합니다.'),
            ('scratch','실패 ISO 임시 폴더','작업 디스크 여유가 20 GiB 미만일 때만 검사합니다. 7일 이상 지난 폴더를 7일간 예고하고 보관본과 대조합니다.')):
            html+=f'<div class="kv-card"><div class="kv-row"><b>{title}</b>'
            try:
                d=report['policies'][key]
                if not all(type(d[k])==bool for k in ('active','ok','enabled')) or not 0<=now-d['checked']<=36*3600:
                    raise ValueError()
                status='켜짐' if d['active'] and d['enabled'] else '예약 중지'
                if not d['ok']:
                    status='최근 실행 실패'
                elif key=='failed' and not plan['enabled']:
                    status='정책으로 보류'
                next_at=date(d['next_at']) if d['active'] and d['next_at'] else '시각 미확인'
                last=date(d['checked'])
                count=int(d['count'])
                info=f'최근 검사 {last} · 삭제 {count}개<br>다음 검사 {next_at}'
            except INVALID:
                status='확인 필요'
                info='최신 검사 기록 또는 타이머 상태를 확인할 수 없습니다.'
            html+=badge(status,status!='켜짐')+f'</div><p>{desc}</p><div class="kv-muted">{info}</div></div>'
        html+='</div><p class="kv-muted">타이머 상태는 5분마다 수집합니다. 대기 목록은 각 정책의 마지막 검사 기준입니다. 빌드 임시 작업을 끄면 실패 산출물 정리도 보류되며 ISO 임시 폴더 정책은 별도로 동작합니다.</p>'
    else:
        html+='</div>'
    return html+'</section>'


def scheduled(report):
    html='<section class="panel kv-storage"><h2>예약 정리 대상 미리보기</h2><p>예고 기간이 끝나도 검사 시점에 보호 조건을 다시 확인합니다. 아래 목록은 조회 전용입니다.</p>'
    for key,name in [('failed','실패 패키지·ISO 조각'),('scratch','실패 ISO 임시 폴더')]:
        try:
            d=report['policies'][key]
            if not 0<=time.time()-d['checked']<=36*3600 or not d['ok']:
                raise ValueError()
            rows=d['pending']
            blocked=set(d['blocked'])
            total=size(sum(v['size'] for v in rows)) if key=='failed' else '크기 미집계'
            summary=f'{name} · 대기 {len(rows)}개 · 보류 {len(blocked)}개'
            if rows:
                summary+=' · '+total
            body=''
            for item in sorted(rows,key=lambda r:r['at']):
                job=item['job']
                label='보류' if job in blocked else '예고 종료 '+date(item['at']+7*86400)
                length=' · '+size(item['size']) if item['size'] is not None else ''
                body+=f'<div class="kv-line"><b>{KINDS[item["kind"]]}{length}</b><code>{escape(job)}</code><span>{label}</span></div>'
            for job in sorted(blocked-{r['job'] for r in rows}):
                body+='<div class="kv-line"><code>'+escape(job)+'</code><span>보류 · 보관본 또는 작업 상태 확인</span></div>'
            html+='<details open><summary>'+summary+'</summary>'+(body or '<p class="kv-muted">정리 대상이 없습니다.</p>')+'</details>'
        except INVALID:
            html+='<p role="alert">'+name+' · 최근 대기 목록을 확인할 수 없습니다.</p>'
    return html+'</section>'


def history(manager,report,admin):
    lines=[]
    warnings=''
    try:
        log=manager.state/'history.json'
        for r in (load(log) if log.exists() else []):
            action=' '.join(ACTIONS.get(word,word) for word in r['action'].split())
            lines.append((r['at'],date(r['at']),str(r['actor']),action,str(r['job'])[:64]))
    except INVALID:
        warnings+='<p role="alert">빌드 처리 기록을 확인할 수 없습니다.</p>'
    if admin:
        try:
            for item in report['history']:
                src='수동 정리' if item['source']=='manual' else '자동 정리'
                action=KINDS[item['kind']]+' 정리 완료'
                if item['size'] is not None:
                    action+=' · '+size(item['size'])
                lines.append((item['at'],date(item['at']),src,action,str(item['job'])[:64]))
            for k,name in [('failed','실패 산출물'),('scratch','ISO 임시 폴더')]:
                policy=report['policies'][k]
                if policy:
                    lines.append((policy['checked'],date(policy['checked']),'예약 검사',name+' · 삭제 '+str(int(policy['count']))+'개',''))
        except INVALID:
            warnings+='<p role="alert">서버 정리 기록을 확인할 수 없습니다.</p>'
    html='<section class="panel kv-storage" id="kv-history"><h2>처리 이력</h2><p class="kv-muted">최근 200건 · 한국시간 · 수동 정리는 검증 기록 시각 기준</p>'+warnings
    for i,(_,stamp,actor,action,job) in enumerate(sorted(lines,reverse=True)[:200]):
        if i==10:
            html+='<details><summary>이전 기록 더 보기</summary>'
        html+=f'<div class="kv-line"><time>{stamp}</time><b>{escape(actor)}</b><span>{escape(action)}</span><code>{escape(job)}</code></div>'
    if len(lines)>10:
        html+='</details>'
    if not lines and not warnings:
        html+='<p>처리 이력이 없습니다.</p>'
    return html+'</section>'
