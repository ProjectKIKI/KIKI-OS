"""Build-host clock probe. No SSH keys or system commands in the web container."""
import json
import http.client
import math
import os
from pathlib import Path
import select
import subprocess
import tempfile
import time

ROOT = Path.home()/".local/state/kiki-clock"
# Pinned, restricted command. Measure RTT after SSH negotiation, before chronyc.
TRACK = ("LC_ALL=C /usr/bin/chronyc -c tracking | /usr/bin/cut -d, -f3,5,14; "
         "/usr/bin/timedatectl show -p NTPSynchronized --value")
PROBE = "echo ready; read -r -t 4 _ || exit 1; /usr/bin/date +%s.%N; " + TRACK


def parse(lines):
    if not lines or lines[-1] != "yes":
        return dict(sync=False)
    stratum, correction, leap = lines[0].split(",")
    if not math.isfinite(float(correction)):
        raise ValueError()
    return dict(sync=leap == "Normal" and 1 <= int(stratum) <= 15,
                stratum=int(stratum), correction=float(correction))


def local():
    lines = subprocess.check_output(["/bin/sh", "-c", TRACK],
                                    timeout=4, text=True).splitlines()
    return parse(lines)


def remote():
    cmd = ["ssh", "-F", "/dev/null", "-oBatchMode=yes", "-oConnectTimeout=4",
           "-oIdentitiesOnly=yes", "-oStrictHostKeyChecking=yes",
           "-oUserKnownHostsFile="+str(ROOT/"known_hosts"), "-i", str(ROOT/"probe"),
           "-T", "lab@" + os.environ.get("KIKI_CLOCK_KEYCLOAK_HOST", "kiki-keycloak"), "clock"]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, bufsize=0) as proc:
        def line():
            if not select.select([proc.stdout], [], [], 5)[0]:
                raise TimeoutError()
            return proc.stdout.readline(128).decode().strip()
        try:
            if line() != "ready":
                raise ValueError()
            start = time.time()
            proc.stdin.write(b"clock\n")
            stamp = float(line())
            end = time.time()
            result = parse([line(), line()])
            if proc.wait(timeout=3) or not math.isfinite(stamp):
                raise ValueError()
            return result, (round(stamp-(start+end)/2, 4) if 0 <= end-start <= 0.3 else None)
        finally:
            if proc.poll() is None:
                proc.kill()


def collect(https=False):
    row = dict(build=None, keycloak=None, delta=None)
    errors = (OSError, ValueError, subprocess.SubprocessError)
    try:
        row["build"] = local()
    except errors:
        pass
    if https:
        from ki2clock_watch import measure, ENDPOINTS
        row["estimate"] = True
        try:
            row["delta"] = measure(*ENDPOINTS[1])
        except (OSError, ValueError, TypeError, OverflowError, http.client.HTTPException):
            pass
    else:
        try:
            row["keycloak"], row["delta"] = remote()
        except errors:
            pass
    row["time"] = time.time()
    return row


def main():
    dest = ROOT/"status"
    dest.mkdir(mode=0o700, exist_ok=True)
    row = collect(os.environ.get("CLOCK_METHOD") == "https")
    with tempfile.NamedTemporaryFile("w", dir=dest, delete=False) as tmp:
        json.dump(row, tmp, allow_nan=False)
    os.replace(tmp.name, dest/"latest.json")
    if row["delta"] is None or not (row["build"] or {}).get("sync") or (
            not row.get("estimate") and not (row["keycloak"] or {}).get("sync")):
        print("clock check incomplete")


if __name__ == "__main__":
    main()
