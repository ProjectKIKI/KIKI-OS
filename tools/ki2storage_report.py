"""Read host retention reports and export a bounded, path-free admin view."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from datetime import datetime, timezone

DAY = 86400
JOB = re.compile(r'[a-f0-9]{32}|[0-9]{8}-[0-9]{6}-[0-9]{4}')
UNITS = {'failed': 'kiki-failed-artifacts', 'scratch': 'kiki-release-scratch-cleanup'}


def read(path):
    if (not path.is_absolute() or path.resolve(strict=True) != path or not path.is_file()
            or path.stat().st_size > 8*1024**2):
        raise ValueError('invalid source')
    return json.loads(path.read_bytes())


def timer(unit):
    def props(suffix, keys):
        output = subprocess.check_output(
            ['/usr/bin/systemctl', '--user', 'show', unit+suffix, '-p', ','.join(keys)],
            timeout=6, text=True, env=dict(os.environ, LC_ALL='C', TZ='UTC'))
        return dict(s.split('=', 1) for s in output.splitlines() if '=' in s)
    state = props('.timer', ['ActiveState', 'NextElapseUSecRealtime','UnitFileState'])
    result = props('.service', ['Result','ActiveState'])
    next_at = state.get('NextElapseUSecRealtime','')
    if not next_at or next_at=='n/a':
        # OnUnitActiveSec timers use a monotonic deadline. systemd translates
        # that deadline to a wall-clock timestamp in the list-timers view.
        listing=subprocess.check_output(
            ['/usr/bin/systemctl','--user','list-timers','--no-pager','--no-legend',unit+'.timer'],
            timeout=6,text=True,env=dict(os.environ,LC_ALL='C',TZ='UTC'))
        fields=listing.split()
        if len(fields)>=4 and fields[3]=='UTC' and unit+'.timer' in fields:
            next_at=' '.join(fields[:4])
    if next_at in ('', 'n/a'):
        next_at = None
    else:
        next_at = datetime.strptime(next_at, '%a %Y-%m-%d %H:%M:%S UTC').replace(tzinfo=timezone.utc).timestamp()
    return dict(active=state['ActiveState']=='active', enabled=state['UnitFileState']=='enabled',
                next_at=next_at, ok=result['Result']=='success' and result['ActiveState']!='failed')


def event(job,kind,at,size=None):
    if not JOB.fullmatch(job) or not (0 < at <= time.time()+60):
        raise ValueError('invalid event')
    if size is not None and (type(size)!=int or size<0):
        raise ValueError('invalid byte count')
    return dict(job=job, kind=kind, at=at, size=size)


def artifact(path, at, record):
    parts=Path(path).parts
    if len(parts)==4 and parts[:2]==('release-store','jobs') and parts[-1].endswith('.iso'):
        return event(parts[2],'iso',at,record['bytes'])
    if (len(parts)==8 and parts[:4]==('repo','build','ki2ci','jobs')
            and parts[5:7]==('packages','x86_64') and parts[-1].endswith('.ki2')):
        return event(parts[4],'package',at,record['bytes'])
    raise ValueError('unknown artifact')


def inspect_policy(key, folder):
    status=timer(UNITS[key])
    if key=='failed':
        raw=read(folder/'failed-artifacts.json')
        if raw.get('intent'):
            raise ValueError('incomplete operation')
        pending=[artifact(k,v['since'],v['record']) for k,v in raw['pending'].items()]
        removed=[artifact(v['path'],v['at'],v) for v in raw['history']]
        blocked=[]
    else:
        raw=read(folder/'report.json')
        pending=[event(k,'scratch',v) for k,v in raw['pending'].items()]
        removed=[event(k,'scratch',raw['checked_at']) for k in raw['removed']]
        blocked=[j for j in raw['blocked'] if JOB.fullmatch(j)]
    if len(pending)>2000 or len(blocked)>2000:
        raise ValueError('report too large')
    return dict(status, checked=raw['checked_at'], pending=pending, blocked=blocked,
                removed=removed[-100:], count=len(raw['removed']))


def manual(audit):
    """Import the completed, verified one-off work exactly once."""
    events=[]
    data=read(audit/'partial.json')
    events.append(artifact(data['file'],(audit/'partial.json').stat().st_mtime,{'bytes':data['size']}))
    for line in (audit/'pass1').read_text().splitlines():
        if line.startswith('CLEAN '):
            job=line.split()[1]
            if not JOB.fullmatch(job):
                raise ValueError('invalid job')
            verified=audit/(job+'.verified')
            if verified.is_symlink() or verified.read_text().split()[0]!=job:
                raise ValueError('missing verification')
            events.append(event(job,'rootfs',verified.stat().st_mtime))
    return events


def publish(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent,mode='w',delete=False) as f:
        json.dump(data,f,allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name,path)


def collect(base, audit=None):
    state=base/'web-deploy-fa68348/cleanup-state'
    ledger=base/'p01-1228/ledger'
    for path in (state,ledger):
        if path.resolve(strict=True)!=path or path.stat().st_uid!=os.geteuid() or path.stat().st_mode & 0o022:
            raise ValueError('unexpected directory')
    cache=state/'display-history.json'
    history=read(cache) if cache.exists() else []
    if audit:
        history.extend(dict(e,source='manual') for e in manual(audit))
    report=dict(version=1,created=time.time(),policies={})
    for key in UNITS:
        try:
            policy=inspect_policy(key,state)
            history.extend(dict(e,source=key) for e in policy.pop('removed'))
            report['policies'][key]=policy
        except (ValueError,KeyError,TypeError,AttributeError,OSError,subprocess.SubprocessError):
            report['policies'][key]=None
    unique={(e['source'],e['at'],e['job'],e['kind']):e for e in history}
    report['history']=sorted(unique.values(),key=lambda e:e['at'],reverse=True)[:200]
    if report['history'] or cache.exists():
        publish(cache,report['history'])
    publish(ledger/'storage-view.json',report)


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('base',type=Path)
    parser.add_argument('--import-audit',type=Path)
    args=parser.parse_args()
    collect(args.base,args.import_audit)
