"""Host-side KI2 release inventory verification. Uses only pinned public data."""
import base64
import concurrent.futures
import datetime as dt
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request

BASE = "https://repo.kikios.kr/ki2/v1.3/stable/"
INDEX = "repo/index.x86_64.json"
META = "repo/metadata.x86_64.json"
FLOOR = "3dd08ca0b440790b0b2c4a87380e0d6409aa6acb993b738d45bfa93e81596209"
MEDIA = {
    "minimal": "702d60800c046b806d85c30531aa7ec810f952c2f02804bc534f04b468dc4f77",
    "gnome": "6ac7f75c3cc26b6023ef3bc562fd5018857f106cf0ded5a0ce0574150943cb2a",
    "update": "ce38b8ffdd93d9e4bcde80f3dcc7bdead6956cd1dbf4cce2384727efb12f16b7",
}


def require(test, message):
    if not test:
        raise ValueError(message)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def fetch(path):
    url = BASE + path
    response = urllib.request.urlopen(urllib.request.Request(url, headers={"Cache-Control": "no-cache"}), timeout=60)
    if response.geturl() != url:
        response.close()
        raise ValueError("redirect refused")
    return response


def read(path):
    with fetch(path) as response:
        raw = response.read(8388609)
    require(len(raw) <= 8388608, "metadata too large")
    return raw


def signed(metadata, raw, key, online):
    m = json.loads(metadata)
    sec = m["security"]
    require(sec["signed"] is True and sec["algorithm"] == "ed25519", "unsigned metadata")
    signature = base64.b64decode(sec["signature"], validate=True)
    require(len(signature) == 64 and sec["key_id"] == "4878c129fce37c1a", "unexpected signer")
    require(digest(key.read_bytes()) == "beb6bda5da0ba168ac2c2c46bed09d0a959583a324c8a8b8f7412df3842e0e9d",
            "unexpected release key")
    sec["signature"] = None
    with tempfile.TemporaryDirectory() as td:
        msg = Path(td) / "message"
        sig = Path(td) / "sig"
        msg.write_text(json.dumps(m, sort_keys=True, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
        sig.write_bytes(signature)
        subprocess.run(["/usr/bin/openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(key),
                        "-rawin", "-in", str(msg), "-sigfile", str(sig)], check=True, timeout=10,
                       stdout=subprocess.DEVNULL)
    info = m["index"]
    require(m["arch"] == "x86_64" and info["path"] == INDEX and info["size"] == len(raw)
            and info["sha256"] == digest(raw), "index digest mismatch")
    if online:
        require(m["channel"] == "v13-lts-stable" and m["base_url"] == BASE, "wrong channel")
    index = json.loads(raw)
    rows = index["packages"]
    require(index["arch"] == "x86_64" and 0 < len(rows) == info["package_count"] == m["packages"]["count"]
            and len({r["file"] for r in rows}) == len(rows)
            and sum(r["size"] for r in rows) == info["total_package_size"], "invalid package set")
    for row in rows:
        require(re.fullmatch(r"[\w+.~-]+\.ki2", row["file"], re.ASCII)
                and re.fullmatch("[0-9a-f]{64}", row["sha256"]) and row["size"] > 0, "invalid entry")
    return rows, dt.datetime.fromisoformat(sec["signed_at"].replace("Z", "+00:00")).timestamp()


def check_stream(stream, row):
    h = hashlib.sha256()
    size = 0
    for part in iter(lambda: stream.read(1024 * 1024), b""):
        size += len(part)
        require(size <= row["size"], "oversized " + row["file"])
        h.update(part)
    require(size == row["size"] and h.hexdigest() == row["sha256"], "hash mismatch " + row["file"])


def download(row):
    for attempt in range(3):
        try:
            with fetch("packages/x86_64/" + urllib.parse.quote(row["file"])) as stream:
                check_stream(stream, row)
            return
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def stable(key):
    meta, raw = read(META), read(INDEX)
    rows, stamp = signed(meta, raw, key, True)
    require(stamp <= time.time() + 60, "future signature")
    return rows, stamp, digest(raw)


def verify_all(rows):
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        for n, _ in enumerate(pool.map(download, rows), 1):
            if n % 25 == 0 or n == len(rows):
                print("stable package hashes", n, "/", len(rows), flush=True)

def iso_rows(path, expected, key):
    import pycdlib
    with path.open("rb") as stream:
        h = hashlib.sha256()
        for part in iter(lambda: stream.read(1048576), b""):
            h.update(part)
        require(h.hexdigest() == expected, "unexpected ISO digest")
        stream.seek(0)
        iso = pycdlib.PyCdlib()
        iso.open_fp(stream)
        try:
            def data(name):
                buf = io.BytesIO()
                iso.get_file_from_iso_fp(buf, rr_path="/kiki/" + name)
                return buf.getvalue()
            rows, _ = signed(data(META), data(INDEX), key, False)
            for row in rows:
                with iso.open_file_from_iso(rr_path="/kiki/packages/x86_64/" + row["file"]) as src:
                    check_stream(src, row)
            return rows
        finally:
            iso.close()


def component(row):
    name = row["name"].lower()
    version = row["version"]
    vendor = {"bash": "gnu", "binutils": "gnu", "busybox": "busybox", "curl": "haxx",
              "gcc": "gnu", "glibc": "gnu", "openssh": "openbsd", "openssl": "openssl",
              "systemd": "systemd"}.get(name, "*")
    prefix = "o:linux:linux_kernel" if name == "linux" else f"a:{vendor}:{name}"
    require(re.fullmatch(r"[a-z0-9_+.~-]+", name) and
            re.fullmatch(r"[A-Za-z0-9_+.~-]+", version), "unsupported CPE field")
    return {"type": "library", "bom-ref": row["file"], "name": name, "version": version,
            "cpe": f"cpe:2.3:{prefix}:{version}:*:*:*:*:*:*:*",
            "hashes": [{"alg": "SHA-256", "content": row["sha256"]}]}


def build(directory, images, key, snapshot):
    rows, stamp, sha = snapshot
    manifest = {"signed_at": stamp}
    for name, source in {"stable": sha, **MEDIA}.items():
        if name != "stable":
            rows = iso_rows(images / f"kiki-os-1.3.0-{name}.iso", source, key)
        bom = {"bomFormat": "CycloneDX", "specVersion": "1.5", "version": 1,
               "components": [component(row) for row in rows]}
        output = directory / (name + ".cdx.json")
        raw = json.dumps(bom).encode()
        output.write_bytes(raw)
        manifest[name] = dict(verified=len(rows), source=source, sha256=digest(raw))
        print(name, "verified", len(rows), digest(raw), flush=True)
    manifest["checked"] = int(time.time())
    (directory / "verified.json").write_text(json.dumps(manifest))
    return manifest

def validate(folder):
    manifest = json.loads((folder / "verified.json").read_bytes())
    for name in ("stable", *MEDIA):
        item = manifest[name]
        raw = (folder / (name + ".cdx.json")).read_bytes()
        require(digest(raw) == item["sha256"] and
                0 < len(json.loads(raw)["components"]) == item["verified"], "SBOM integrity")
        if name in MEDIA:
            require(item["source"] == MEDIA[name], "unapproved image")
    return manifest


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        out.write(json.dumps(data).encode())
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def refresh(root, images, key, force=False):
    import fcntl
    import shutil
    require(root.resolve() == root, "unsafe inventory path")
    current = root / "current"
    snapshot = stable(key)
    rows, stamp, sha = snapshot
    previous = None
    if current.is_symlink():
        require(current.resolve().parent == root, "bad pointer")
        previous = validate(current)
        if sha == previous["stable"]["source"]:
            require(stamp == previous["signed_at"], "unexpected metadata revision")
            if not force:
                return previous
        else:
            require(stamp > previous["signed_at"], "signed rollback")
    else:
        require(not current.exists() and sha == FLOOR, "initial baseline mismatch")
    require(shutil.disk_usage(root).free > 2 * 1024**3, "insufficient space")
    verify_all(rows)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        manifest = build(stage, images, key, snapshot)
        require(validate(stage) == manifest, "staging changed")
        # The managed Git scanner holds this same lock across the four reads.
        with (root.parent / ".scan.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            require(stable(key) == snapshot, "index changed mid-refresh")
            version = "set-" + sha + "-" + stage.name
            os.rename(stage, root / version)
            link = root / ("next-" + stage.name)
            link.symlink_to(version)
            os.replace(link, current)
    return manifest


def run(root, images, key, force=False):
    import fcntl
    require(root.resolve() == root, "unexpected root")
    with (root / ".refresh.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        def record(state, **kwargs):
            atomic(root / "health.json", dict(at=int(time.time()), state=state, **kwargs))
        record("checking")
        try:
            manifest = refresh(root, images, key, force)
        except Exception as exc:
            reason = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            record("blocked", reason=reason[:96])
            raise
        record("verified", sha=manifest["stable"]["source"], checked=manifest["checked"])


if __name__ == "__main__":
    import sys
    run(Path(sys.argv[1]), Path(sys.argv[2]), Path(__file__).with_name("release.pub"), sys.argv[3:] == ["--reverify"])
