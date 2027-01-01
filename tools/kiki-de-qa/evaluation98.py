"""Build private boot and upgrade media from the pinned DE and OS evaluation inputs."""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile


COMMIT = "95ebbc4b7a9821d18b3b637e748671e2f2ecdf82"
DE_SHA = "851111d06a4930636dc1f4a78ec919f63f77367feee96a46d926875c37d53f01"
SNAPSHOT = "build-c50785e6677b78c7a66429d9"
SNAPSHOT_SHA = "09cd32c3c5f02f1b1deb8a6f3429881b638817f74db917ce2ab7adc4b177b250"
VERSION = "1.3.1-eval.20270101.de98.r4"
INPUTS = Path("/inputs/kiki-de-evaluation98")
KI2_RUNTIME_SHA = "838653dd50a8ba61992a0371da0b3e576b3fea00c3a522204e308b3afafb01df"
KI2_RUNTIME_MODES = {
    "usr/bin/ki2ctl": 0o755,
    "usr/libexec/ki2-offline-update": 0o755,
    "usr/libexec/ki2-kernel-recovery": 0o755,
    "usr/lib/systemd/system/ki2-offline-update.service": 0o644,
    "usr/lib/systemd/system/ki2-boot-check.service": 0o644,
}
UPGRADE_FLOOR = {
    "acl-2.3.2-7.x86_64.ki2": "6e9c3c857536cff004be5e7017041a40328099c9c127b9d6f70ca72ee727897e",
    "busybox-1.36.1-5.x86_64.ki2": "7cce42c6d56f7b3280dda343e2295d11abe91bdf71965e879066dada383b09dd",
    "libxcrypt-4.4.36-6.x86_64.ki2": "ac0494f63c5f2314bad6a465bcc409a2d3eba9f9ef87f12cc36ffcd028dba9b3",
    "linux-pam-1.7.2-4.x86_64.ki2": "76057750e3aee602bf0a0c74ccc269be01b01ac468bf4785f44651253c38130d",
    "openssh-10.6p2-2.x86_64.ki2": "eaafd2c7035a32273afd8cf1a863bebe9af40ba38ef15356f185c600cd9e3460",
    "openssl-3.5.9-2.x86_64.ki2": "748da7452933826a78dbc3be88b8b15da79b2bda2fa75f290aef5a3ab94043f4",
    "util-linux-2.40.2-4.x86_64.ki2": "420fff7493f73dd2a3c050be24c86afbe1f22cc6c29d908f372058a311d516dd",
}
INSTALL_SUPPORT = {
    "kiki-admin-0.1.0-8.x86_64.ki2": "194faafbc72e5f404502d0c5a56b7341ebea0a7f13e517a6c7ec6a8ca1611134",
    "kiki-minimal-security-1.0.0-4.x86_64.ki2": "fb7796b1c0542c3f1c396f779b17ef4b2df1cf0ff8a03498d15dac263dea82be",
    "kiki-operations-0.1.0-10.x86_64.ki2": "0016723a1728ab170afaa5b6fa124b8d4efa3dab99b8705629666946e1833439",
    "kiki-operations-login-0.1.0-3.x86_64.ki2": "2bbf7de28cc991976a1c8de1808452ede18882b8d32ee46d659833b7e009625e",
}
DE_RUNTIME_OVERRIDES = {
    # The older OS snapshot readline fails to resolve UP when nft loads it.
    "readline": "5bf5d4a51c2565071db6635a7d0a37877621f6de4109be44827a126fd3f1b8d7",
}
EVALUATION_KERNEL = "linux-6.12.118-5.x86_64.ki2"
EVALUATION_KERNEL_SHA = "741d2991b305a65337f7cc21df8e2f6adef893e02071426cf53713b765b1a0e6"
LEGACY_OS_RELEASE_SHA = "b55e06efe5391a889fe79d58330007dff8a3f01c9c42edd4039a67e0f12c73ac"


def install_release_migration(root, release):
    script = root / "usr/libexec/kiki-eval-os-release"
    script.parent.mkdir(parents=True, exist_ok=True)
    script.write_text(f'''#!/usr/bin/python3
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile


def completed_update(state):
    for record in state.glob("offline-completed-*"):
        try:
            result = json.loads((record / "result.json").read_bytes())
            request = json.loads((record / "request.json").read_bytes())
            if (result.get("passed") is True
                    and result["index_sha256"] == request["index_sha256"]
                    and any(p["file"] == "base-files-0.1.0-45.x86_64.ki2"
                            for p in request["packages"])):
                return True
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return False


def migrate(target):
    metadata = target.lstat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != 0 or metadata.st_mode & 0o022:
        return
    if hashlib.sha256(target.read_bytes()).hexdigest() != {LEGACY_OS_RELEASE_SHA!r}:
        return
    expected = {release!r}.encode("utf-8")
    if not any(p.is_file() and not p.is_symlink() and p.read_bytes() == expected
               for p in target.parent.glob(target.name + ".ki2new-*")):
        return
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".os-release-", delete=False) as temp:
        name = temp.name
        try:
            os.fchown(temp.fileno(), metadata.st_uid, metadata.st_gid)
            os.fchmod(temp.fileno(), stat.S_IMODE(metadata.st_mode))
            temp.write(expected)
            temp.flush()
            os.fsync(temp.fileno())
            current = target.lstat()
            if (current.st_ino == metadata.st_ino and current.st_dev == metadata.st_dev
                    and current.st_ctime_ns == metadata.st_ctime_ns
                    and hashlib.sha256(target.read_bytes()).hexdigest() == {LEGACY_OS_RELEASE_SHA!r}):
                os.replace(name, target)
        finally:
            Path(name).unlink(missing_ok=True)


if __name__ == "__main__" and completed_update(Path("/var/lib/ki2")):
    migrate(Path("/etc/os-release"))
''', encoding="utf-8")
    script.chmod(0o755)
    system = root / "usr/lib/systemd/system"
    dropin = system / "multi-user.target.d"
    dropin.mkdir(parents=True, exist_ok=True)
    (dropin / "50-kiki-eval-release.conf").write_text(
        "[Unit]\nWants=kiki-eval-os-release.service\n", encoding="utf-8")
    (system / "kiki-eval-os-release.service").write_text(
        "[Unit]\nDescription=Migrate stock KIKI OS release identity after offline update\n"
        "After=local-fs.target\nBefore=multi-user.target\n"
        "ConditionPathExists=/etc/os-release\nConditionPathExists=!/system-update\n"
        "[Service]\nType=oneshot\nExecStart=/usr/libexec/kiki-eval-os-release\n",
        encoding="utf-8")


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def require(path, digest):
    if not path.is_file() or sha(path) != digest:
        raise ValueError(f"Pinned input mismatch: {path}")


def write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def run(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, **kwargs)


def unpack_source(archive, destination):
    with tarfile.open(archive) as source:
        for member in source:
            name = Path(member.name)
            if name.is_absolute() or ".." in name.parts or not member.isfile():
                raise ValueError(f"Unsafe installer input: {member.name}")
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.extractfile(member) as payload, target.open("xb") as output:
                shutil.copyfileobj(payload, output)


def update_catalog_package(boot, build, package, catalog, directory):
    from types import SimpleNamespace

    root = directory / "ki2ctl-root"
    root.mkdir()
    boot.extract_package_members(package, root, set(), prefixes=("",))
    shutil.copyfile(catalog, root / "usr/share/ki2/package-groups.json")
    runtime = INPUTS / "ki2-runtime-r3.tar"
    require(runtime, KI2_RUNTIME_SHA)
    with tarfile.open(runtime) as archive:
        members = archive.getmembers()
        if len(members) != len(KI2_RUNTIME_MODES) or {m.name for m in members if m.isfile()} != set(KI2_RUNTIME_MODES):
            raise ValueError("Unexpected KI2 runtime files")
        for member in members:
            target = root / member.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.extractfile(member).read())
            target.chmod(KI2_RUNTIME_MODES[member.name])
    manifest = build.read_package_manifest(package)
    fields = ("name", "version", "tier", "summary", "license", "dependencies")
    recipe = SimpleNamespace(**{field: manifest[field] for field in fields}, release=99,
                             digest=sha(Path(__file__)))
    result = directory / build.package_filename(recipe, "x86_64")
    build.create_package(SimpleNamespace(arch="x86_64"), recipe, root, result,
                         hashlib.sha256((sha(package) + sha(catalog) + KI2_RUNTIME_SHA).encode()).hexdigest(), {})
    return result


def update_base_files(boot, build, package, directory):
    from types import SimpleNamespace

    root = directory / "base-files-root"
    root.mkdir()
    boot.extract_package_members(package, root, set(), prefixes=("",))
    path = root / "etc/os-release"
    original = path.read_text(encoding="utf-8")
    replacements = {
        "PRETTY_NAME": '"KIKI OS 1.3.1 LTS (DE 98 evaluation)"',
        "VERSION": '"1.3.1 LTS (DE 98 evaluation)"',
        "VERSION_ID": '"1.3.1"',
        "VARIANT_ID": "evaluation",
        "BUILD_ID": f'"{VERSION}"',
    }
    present = {line.partition("=")[0] for line in original.splitlines()}
    if not replacements.keys() <= present:
        raise ValueError("base-files is missing expected os-release fields")
    lines = []
    for line in original.splitlines():
        key = line.partition("=")[0]
        lines.append(f"{key}={replacements[key]}" if key in replacements else line)
    release = "\n".join(lines) + "\n"
    path.write_text(release, encoding="utf-8")
    install_release_migration(root, release)
    manifest = build.read_package_manifest(package)
    if manifest["name"] != "base-files" or int(manifest["release"]) != 42:
        raise ValueError("Unexpected base-files baseline")
    fields = ("name", "version", "tier", "summary", "license", "dependencies")
    manifest["dependencies"]["runtime"].append("kiki-minimal-security")
    recipe = SimpleNamespace(**{field: manifest[field] for field in fields},
                             release=45, digest=sha(Path(__file__)))
    result = directory / build.package_filename(recipe, "x86_64")
    fingerprint = hashlib.sha256((sha(package) + sha(path)).encode()).hexdigest()
    build.create_package(SimpleNamespace(arch="x86_64"), recipe, root, result, fingerprint, {})
    return result


def main(job, os_source):
    pinned = json.loads((os_source / ".kiki-de-web-source.json").read_bytes())
    if pinned["commit"] != COMMIT:
        raise ValueError("Unexpected DE Git revision")
    snapshot = Path("/update-snapshots") / SNAPSHOT
    require(snapshot / "manifest.json", SNAPSHOT_SHA)
    base = json.loads((snapshot / "manifest.json").read_bytes())
    require(snapshot / "repo/index.x86_64.json", base["index_sha256"])
    previous = job.parent / "20270101-072820-9606"
    previous_meta = json.loads((previous / "metadata.json").read_bytes())
    if previous_meta["status"] != "succeeded" or previous_meta["source"] != pinned:
        raise ValueError("Candidate 98 build provenance mismatch")
    addon_iso = previous / "packages/KIKI-DE-98.iso"
    require(addon_iso, "1774d5dbc9bee88e637a9d937bc2c7d19e2c18570be9e5dc9eb17452a3440a5b")
    archive = INPUTS / "source.tar.gz"
    require(archive, "7b48514284a503729f944f3b016288f743fd50c97b45fbdac8a41e8a864029e9")
    gtk = INPUTS / "kiki-installer-gtk-0.1.0-93.x86_64.ki2"
    require(gtk, "a4b58baad86966be8d43b718e69c097d567c08d1122dd9cd6145149a3b40b57c")
    tui = INPUTS / "kiki-installer-tui-0.1.0-93.x86_64.ki2"
    require(tui, "9ea985314696c9b1770a6a3ef1e6620a313a7d87432a8f32cb0af0eec5652299")

    with tempfile.TemporaryDirectory(prefix="de-evaluation-", dir=job) as scratch:
        root = Path(scratch)
        source = root / "source"
        unpack_source(archive, source)
        catalog_file = source / "package-groups.json"
        os.environ["KI2_PACKAGE_GROUPS_FILE"] = str(catalog_file)
        sys.path.insert(0, str(source / "tools"))
        import ki2bootiso as boot
        import ki2build as build
        import ki2installcatalog as catalog
        import ki2media as media
        import ki2repo as repo

        original = INPUTS / "build-inputs.json"
        require(original, "758ea61ab9d95ca583d67d2842c913384d5605af7349ab15b249543b3ee52d36")
        import ki2provenance
        ki2provenance.load_build_inputs(source, original)
        dependency_catalog = catalog.load(catalog_file)
        addon = root / "addon"
        run("xorriso", "-osirrox", "on", "-indev", addon_iso, "-extract", "/", addon)
        require(addon / "packages/kiki-de-preview-0.1.0-98.x86_64.ki2", DE_SHA)
        base_entries = json.loads((snapshot / "repo/index.x86_64.json").read_bytes())["packages"]
        addon_entries = json.loads((addon / "repo/index.x86_64.json").read_bytes())["packages"]
        selected = {entry["name"]: (entry, snapshot / "packages") for entry in base_entries}
        for entry in addon_entries:
            name = entry["name"]
            if name in DE_RUNTIME_OVERRIDES:
                require(addon / "packages" / entry["file"], DE_RUNTIME_OVERRIDES[name])
            if name == "kiki-de-preview" or name in DE_RUNTIME_OVERRIDES or name not in selected:
                selected[entry["name"]] = entry, addon / "packages"
        for filename, digest in INSTALL_SUPPORT.items():
            path = INPUTS / filename
            require(path, digest)
            entry = repo.package_entry(path, build.read_package_manifest(path))
            selected.setdefault(entry["name"], (entry, path.parent))
        # The base snapshot's 6.1 kernel lacks the inet nftables family.
        kernel_package = INPUTS / EVALUATION_KERNEL
        require(kernel_package, EVALUATION_KERNEL_SHA)
        kernel_entry = repo.package_entry(kernel_package, build.read_package_manifest(kernel_package))
        selected["linux"] = kernel_entry, kernel_package.parent
        for filename, digest in UPGRADE_FLOOR.items():
            path = INPUTS / filename
            require(path, digest)
            entry = repo.package_entry(path, build.read_package_manifest(path))
            selected[entry["name"]] = entry, path.parent

        ctl_entry, ctl_root = selected["ki2ctl"]
        ctl_base = ctl_root / ctl_entry["file"]
        require(ctl_base, ctl_entry["sha256"])
        ctl = update_catalog_package(boot, build, ctl_base, catalog_file, root)
        base_entry, base_root = selected["base-files"]
        base_files = base_root / base_entry["file"]
        require(base_files, base_entry["sha256"])
        for path in (ctl, tui, update_base_files(boot, build, base_files, root)):
            entry = repo.package_entry(path, build.read_package_manifest(path))
            selected[entry["name"]] = entry, path.parent

        medium = root / "medium"
        packages = medium / "kiki/packages/x86_64"
        index_dir = medium / "kiki/repo"
        packages.mkdir(parents=True)
        index_dir.mkdir(parents=True)
        entries = []
        for name, (entry, folder) in sorted(selected.items()):
            filename = entry["file"]
            if Path(filename).name != filename or not filename.endswith(".ki2"):
                raise ValueError(f"Invalid package filename: {name}")
            require(folder / filename, entry["sha256"])
            shutil.copyfile(folder / filename, packages / filename)
            entries.append(entry)
        stamp = dt.datetime.now(dt.timezone.utc).isoformat()
        index = repo.build_index(entries, "x86_64", stamp)
        profiles = catalog.media_catalog(index, dependency_catalog)["profiles"]
        checks = [profile for profile in profiles
                  if profile["id"] in {"desktop-kiki", "desktop-kiki-gnome"}]
        if len(checks) != 2 or not all(item["available"] for item in checks):
            raise ValueError(f"Missing evaluation install dependencies: {checks}")
        write_json(index_dir / "index.x86_64.json", index)
        metadata = repo.build_metadata(name="kiki-os-de-evaluation", title="KIKI OS evaluation",
            description=f"Private automatic evaluation. DE {COMMIT}; OS snapshot {SNAPSHOT}.",
            channel=VERSION, arch="x86_64", base_url="", created_at=stamp, repo_dir=index_dir,
            packages_dir=packages, iso_dir=job / "iso", packages=entries)
        # Only the throwaway offline repository key is used in this private build.
        key, public = root / "evaluation.pem", root / "evaluation.pub"
        run("openssl", "genpkey", "-algorithm", "ED25519", "-out", key)
        run("openssl", "pkey", "-in", key, "-pubout", "-out", public)
        write_json(index_dir / "metadata.x86_64.json", repo.sign_metadata_ed25519(metadata, key))
        key.unlink()
        media.verify_media(medium, public)
        kernel = boot.extract_kernel_from_package(packages / selected["linux"][0]["file"], root / "kernel")
        if not kernel:
            raise ValueError("Missing pinned evaluation kernel")
        output_dir = job / "iso"
        output_dir.mkdir(exist_ok=False)
        output = output_dir / f"KIKI-OS-{VERSION}-x86_64.iso"
        rootfs = root / "rootfs"
        rootfs.mkdir()
        run(sys.executable, "-B", source / "tools/ki2bootiso.py", "--repo-root", source,
            "--build-inputs", original, "--mode", "installer", "--profile", "desktop-kiki",
            "--release-name", VERSION, "--rootfs-dir", rootfs, "--packages-dir", packages,
            "--repo-dir", index_dir, "--kernel", kernel, "--installer-gtk-package", gtk,
            "--installer-gtk-sha256", sha(gtk), "--media-public-key", public,
            "--no-install-image", "--no-hyperv-vhdx", "--output", output)
        boot_report = subprocess.check_output(["xorriso", "-indev", str(output), "-report_el_torito", "plain"],
                                              stderr=subprocess.STDOUT, text=True)
        if "BIOS" not in boot_report or "UEFI" not in boot_report:
            raise ValueError("Missing BIOS or UEFI boot catalog")
        tree = root / "readback"
        run("xorriso", "-osirrox", "on", "-indev", output, "-extract", "/kiki", tree / "kiki")
        media.verify_media(tree, public)
        require(tree / "kiki/packages/x86_64/kiki-de-preview-0.1.0-98.x86_64.ki2", DE_SHA)
        for filename, digest in UPGRADE_FLOOR.items():
            require(tree / "kiki/packages/x86_64" / filename, digest)
        shutil.copyfile(addon_iso, output_dir / "KIKI-DE-98-upgrade.iso")
        write_json(output_dir / "evaluation-inputs.json", {
            "de_commit": COMMIT, "de_package_sha256": DE_SHA, "os_snapshot": SNAPSHOT,
            "os_snapshot_sha256": SNAPSHOT_SHA, "evaluation_version": VERSION,
            "os_snapshot_build_job": "20270101-043241-9027",
            "installer_archive_sha256": sha(archive), "iso_sha256": sha(output),
            "installer_support": INSTALL_SUPPORT,
            "de_runtime_overrides": DE_RUNTIME_OVERRIDES,
            "upgrade_floor": UPGRADE_FLOOR,
            "evaluation_kernel_sha256": EVALUATION_KERNEL_SHA,
            "upgrade_iso_sha256": sha(addon_iso), "packages": len(entries), "profiles": checks,
            "release_status": "private-evaluation",
        })
        print(f"Verified {len(entries)} ISO packages. SHA256 {sha(output)} {output.name}", flush=True)


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
