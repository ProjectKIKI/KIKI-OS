"""Daily failed ISO scratch retention. Run only from the host timer."""
import fcntl
import json
import os
import pathlib
import re
import shutil
import subprocess
import time
import urllib.request


def check(base, backup):
    jobs = base / 'release-store/jobs'
    state = base / 'web-deploy-fa68348/cleanup-state'
    with (state / 'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        now = time.time()
        file = state / 'report.json'
        old = json.loads(file.read_text()) if file.exists() else {}
        seen = old.get('pending', {})
        pending = {}
        removed = []
        blocked = []

        def idle():
            r = json.load(urllib.request.urlopen('http://127.0.0.1:8091/api/jobs', timeout=10))
            r += [json.loads(p.read_text()) for p in jobs.glob('*/job.json')]
            return not any((j.get('status') in ('running', 'queued', 'pending', 'preparing', 'building', 'stopping') for j in r))
        if shutil.disk_usage(base).free < 20 * 1024 ** 3 and idle():
            for p in jobs.glob('*/rootfs'):
                ident = p.parent.name
                if not re.fullmatch('[0-9a-f]{32}', ident) or not p.is_dir() or p.is_symlink() or (p.resolve().parent != jobs.resolve() / ident):
                    continue
                j = json.loads((p.parent / 'job.json').read_text())
                mirror = backup / ident / 'rootfs'
                if j.get('kind') != 'iso' or j.get('status') != 'failed' or now - p.stat().st_mtime < 7 * 86400:
                    continue
                if not mirror.is_dir() or mirror.is_symlink():
                    blocked.append(ident)
                    continue
                first = seen.get(ident, now)
                pending[ident] = first
                if now - first < 7 * 86400:
                    continue
                cmp = subprocess.run(['rsync', '-aHnci', '--delete', str(p) + '/', str(mirror) + '/'], capture_output=True, text=True)
                if cmp.returncode or cmp.stdout.strip() or (not idle()):
                    blocked.append(ident)
                    continue
                # Only the failed job scratch tree can be removed after dry-run comparison.
                shutil.rmtree(p)
                removed.append(ident)
                pending.pop(ident, None)
        report = dict(checked_at=now, free_bytes=shutil.disk_usage(base).free, pending=pending, blocked=blocked, removed=removed, policy='failed ISO rootfs only; 7 days old + 7 days notice; exact backup; idle workers; below 20 GiB')
        temp = state / 'report.next'
        temp.write_text(json.dumps(report, indent=2) + '\n')
        os.replace(temp, file)
        print(json.dumps(report))


if __name__ == "__main__":
    check(pathlib.Path("/build-kikios/kiki-build/candidates/mesa-native-20261023"),
          pathlib.Path("/kiki-backups/archives/web-transition-fa68348/data/release-store/jobs"))
