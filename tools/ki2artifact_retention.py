"""Host-side retention for failed web jobs. Preview unless explicitly scheduled."""
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time
import urllib.request

DAY = 86400
TERMINAL = {'succeeded', 'failed', 'cancelled', 'interrupted'}
PROTECTED = ('stable', 'protected', 'pinned', 'recovery', 'retain', 'references',
             'published', 'approved', 'signed', 'result', 'artifacts')


def read(path):
    if path.resolve(strict=True) != path or not path.is_file():
        raise ValueError('unexpected metadata path')
    return json.loads(path.read_bytes())


def api(port, route):
    req = urllib.request.Request(f'http://127.0.0.1:{port}/api/{route}',
                                 headers={'Host': '127.0.0.1:18090'})
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=15) as r:
        return json.load(r)


def sha(file):
    h = hashlib.sha256()
    with file.open('rb') as stream:
        for block in iter(lambda: stream.read(1024**2), b''):
            h.update(block)
    return h.hexdigest()


def identity(st):
    # Reading a candidate may change atime on relatime volumes.
    return (st.st_dev, st.st_ino, st.st_nlink, st.st_size, st.st_mtime_ns,
            st.st_ctime_ns, st.st_mode, st.st_uid, st.st_gid)


def verified(file, mirror, job, references, now):
    for path in (file, mirror):
        if path.resolve(strict=True) != path or not path.is_file():
            return None
    st = file.stat()
    other = mirror.stat()
    if (st.st_dev == other.st_dev or st.st_nlink != 1 or st.st_size != other.st_size
            or now - st.st_mtime < 30 * DAY or st.st_uid != os.geteuid()
            or st.st_mode & 0o022 or other.st_mode & 0o022):
        return None
    digest = sha(file)
    if any(value.encode() in references for value in (job, file.name, digest)):
        return None
    if (digest != sha(mirror) or identity(file.lstat()) != identity(st)
            or identity(mirror.lstat()) != identity(other)):
        return None
    return dict(bytes=st.st_size, sha256=digest, inode=st.st_ino,
                device=st.st_dev, changed=st.st_ctime_ns, mirror=other.st_ino)


def preview(base, backup, now):
    release = base/'release-store'
    ci = base/'repo/build/ki2ci'
    plan = api(8091, 'storage/preview')
    index = api(8094, 'artifacts')
    if plan['enabled'] is not True:
        return {}
    if (plan['active'] or os.path.lexists(ci/'maintenance.json') or
            os.path.lexists(release/'maintenance.json')):
        raise ValueError('workers busy')
    if index['schema'] != 'kiki-artifact-index-v1' or not index['items']:
        raise ValueError('missing artifact inventory')
    manifests = [snap/'manifest.json' for snap in (release/'snapshots').iterdir()
                 if snap.is_dir() or snap.is_symlink()]
    if not manifests:
        raise ValueError('missing release snapshots')
    files = [release/'catalog.json', release/'catalog.last-good.json',
             base/'auth/state/release-signing.sqlite3', *manifests,
             *(base/'auth/state').glob('release-signing.sqlite3-*')]
    refs = bytearray(json.dumps(index).encode())
    for path in files:
        if not path.is_file() or path.resolve(strict=True) != path:
            raise ValueError('missing reference data')
        raw = path.read_bytes()
        if path.suffix == '.json':
            obj = json.loads(raw)
            if not isinstance(obj, dict) or not obj:
                raise ValueError('empty reference data')
            if path.name.startswith('catalog.') and not all(
                    isinstance(obj.get(k), dict) and obj[k] for k in ('binaries', 'sources')):
                raise ValueError('incomplete catalog')
        elif path.name == 'release-signing.sqlite3' and not raw.startswith(b'SQLite format 3\x00'):
            raise ValueError('missing signing database')
        refs.extend(raw)
    jobs = []
    for root, name, pattern in [(release, 'job.json', r'[a-f0-9]{32}'),
                                (ci, 'metadata.json', r'\d{8}-\d{6}-\d{4}')]:
        for folder in (root/'jobs').iterdir():
            if not re.fullmatch(pattern, folder.name):
                if os.path.lexists(folder/name):
                    raise ValueError('unknown job identifier')
                continue
            if folder.resolve(strict=True) != folder or folder.is_mount():
                raise ValueError('unexpected job path')
            for doc in ('cloud-manifest.json', 'cloud-deploy.json'):
                if os.path.lexists(folder/doc):
                    refs.extend(json.dumps(read(folder/doc), ensure_ascii=False).encode())
            # Legacy deployment-only records may contain an external ISO mount.
            # Never walk into it or treat its contents as worker output.
            if name == 'job.json' and not os.path.lexists(folder/name):
                cloud = folder/'cloud-artifact'
                if (cloud.is_dir() and not cloud.is_symlink()
                        and (cloud.is_mount() or (folder/'cloud-manifest.json').is_file())
                        and {p.name for p in folder.iterdir()} <= {'cloud-artifact', 'cloud-manifest.json'}):
                    continue
                raise ValueError('missing job metadata')
            row = read(folder/name)
            if row['id'] != folder.name or row['status'] not in TERMINAL:
                raise ValueError('unknown or active job')
            jobs.append((folder, name, row))
    result = {}
    all_meta = [(folder, json.dumps(row)) for folder, _, row in jobs]
    for folder, name, row in jobs:
        if (row['status'] != 'failed' or any(row.get(k) for k in PROTECTED)
                or row['id'] in plan['pins'] or not row.get('finished_at')
                or now - (folder/name).stat().st_mtime < 30*DAY
                or any(os.path.lexists(folder/p) for p in
                       ('.keep','result.json','cloud-deploy.json','cloud-artifact','.ki2-retired'))):
            continue
        finished = datetime.fromisoformat(row['finished_at'].replace('Z', '+00:00'))
        if not finished.tzinfo or now - finished.timestamp() < 30*DAY:
            continue
        if name == 'job.json' and row.get('kind') == 'iso':
            candidates = folder.glob('kiki-*.iso')
        elif name == 'metadata.json' and row.get('pipeline') == 'package':
            candidates = folder.glob('packages/x86_64/*.ki2')
        else:
            continue
        for path in candidates:
            if not re.fullmatch(r'[A-Za-z0-9_.+-]+', path.name):
                continue
            relative = path.relative_to(base)
            mirror = backup/relative
            if not mirror.is_file() or any(os.path.lexists(str(path)+ext)
                                           for ext in ('.sha256','.sig','.keep')):
                continue
            if any(row['id'] in entry or path.name in entry
                   for parent, entry in all_meta if parent != folder):
                continue
            record = verified(path, mirror, row['id'], refs, now)
            if record and not any(record['sha256'] in entry
                                  for parent, entry in all_meta if parent != folder):
                result[str(relative)] = dict(record, metadata=sha(folder/name))
    return result


def write_report(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def tick(base, backup, report, now, apply=False):
    items = preview(base, backup, now)
    if not apply:
        return {'items': items, 'bytes': sum(x['bytes'] for x in items.values())}
    prior = read(report) if report.exists() else {}
    if prior.get('intent'):
        raise ValueError('incomplete prior cleanup requires review')
    history = prior.get('history', [])
    # A persistent timer can catch up after downtime and fire again the same day.
    # A manual restart must not bypass the daily cap either.
    limited = any(now - event['at'] < DAY for event in history)
    pending = {}
    removed = []
    for key, row in sorted(items.items()):
        old = prior.get('pending', {}).get(key, {})
        since = old.get('since', now) if old.get('record') == row else now
        pending[key] = {'since': since, 'record': row}
        if not 0 < since <= now - 7*DAY or removed or limited:
            continue
        if preview(base, backup, now).get(key) != row:
            raise ValueError('reference or backup changed')
        path = base/key
        st = path.lstat()
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or
                (st.st_dev, st.st_ino, st.st_ctime_ns) !=
                (row['device'], row['inode'], row['changed'])):
            raise ValueError('candidate changed')
        write_report(report, dict(prior, intent=key, record=row))
        path.unlink()
        removed.append(dict(path=key, at=now, **row))
        del pending[key]
    data = dict(checked_at=now, pending=pending, removed=removed,
                history=(history + removed)[-100:])
    write_report(report, data)
    return data


def main():
    import fcntl
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--backup', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    base, backup = args.base, args.backup
    state = base/'web-deploy-fa68348/cleanup-state'
    for p in (base, backup, state):
        if p.resolve(strict=True) != p or not p.is_dir():
            raise ValueError('invalid root')
    if (base.stat().st_dev == backup.stat().st_dev or os.geteuid() == 0
            or state.stat().st_uid != os.geteuid() or state.stat().st_mode & 0o022):
        raise ValueError('dedicated backup volume and unprivileged worker required')
    with (state/'lock').open('rb') as lock, (base/'p01-1228/ledger/maintenance.lock').open('rb') as gate:
        for handle in (lock, gate):
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        data = tick(base, backup, state/'failed-artifacts.json', time.time(), args.apply)
        if args.apply:
            # Only counts are visible in the release worker's mounted volume.
            summary = dict(checked_at=data['checked_at'], removed_count=len(data['removed']),
                           pending_count=len(data['pending']),
                           first_eligible_at=min((x['since'] + 7*DAY for x in data['pending'].values()),
                                                 default=None),
                           pending_bytes=sum(x['record']['bytes'] for x in data['pending'].values()))
            write_report(base/'release-store'/'failed-artifact-summary.json', summary)
            print(json.dumps(summary))
        else:
            print(json.dumps(data))


if __name__ == '__main__':
    main()
