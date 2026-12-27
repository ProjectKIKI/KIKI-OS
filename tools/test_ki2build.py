import json
import os
import importlib.util
import io
import re
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
from types import SimpleNamespace


SCRIPT = Path(__file__).resolve().parent / "ki2build.py"
SPEC = importlib.util.spec_from_file_location("ki2build", SCRIPT)
ki2build = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules[SPEC.name] = ki2build
SPEC.loader.exec_module(ki2build)


class Ki2BuildTests(unittest.TestCase):
    def test_recipe_keeps_environment_as_data(self):
        recipe = SimpleNamespace(build={"commands": ['echo "${KI2_VERSION}"']})
        value = 'version with "quotes" and $literal'
        self.assertEqual(ki2build.recipe_commands(recipe, {"KI2_VERSION": value}),
                         recipe.build["commands"])

    def test_archive_rejects_special_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "source.tar"
            with tarfile.open(archive, "w") as stream:
                info = tarfile.TarInfo("special")
                info.type = tarfile.FIFOTYPE
                stream.addfile(info)
            with self.assertRaises(tarfile.FilterError):
                ki2build.extract_archive(archive, root / "output")

    def test_package_creation_rejects_crlf_account_database_before_writing(self):
        for name in ("passwd", "group", "shadow", "gshadow"):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)/"payload"; (root/"etc").mkdir(parents=True)
                (root/"etc"/name).write_bytes(b"fixture:x:0:\r\n")
                output=Path(tmp)/"bad.ki2"
                with self.assertRaisesRegex(ki2build.Ki2Error,"Unix LF"):
                    ki2build.create_package(None,None,root,output,"",{})
                self.assertFalse(output.exists())

    def test_lf_account_databases_are_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); (root/"etc").mkdir()
            for name in ("passwd", "group", "shadow", "gshadow"):
                (root/"etc"/name).write_bytes(b"fixture:x:0:\n")
            ki2build.validate_account_database_line_endings(root)

    def test_unsupported_rootfs_storage_keeps_existing_files_before_clean(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "rootfs"
            root.mkdir()
            marker = root / "existing-file"
            marker.write_text("preserve me")
            ctx = SimpleNamespace(rootfs_dir=root, dry_run=False, clean_rootfs=True)
            with patch.object(ki2build, "validate_rootfs_storage", side_effect=ki2build.Ki2Error("unsupported storage")):
                with self.assertRaisesRegex(ki2build.Ki2Error, "unsupported storage"):
                    ki2build.assemble_rootfs(ctx, {}, [])
            self.assertEqual(marker.read_text(), "preserve me")

    @unittest.skipUnless(sys.platform == "linux", "requires POSIX mode bits")
    def test_private_kmscon_and_cni_plugins_keep_executable_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "kmscon"
            binary.write_bytes(b"fixture")
            for original, expected in ((0o755, 0o755), (0o644, 0o644)):
                binary.chmod(original)
                for name in ("usr/lib/kiki-kmscon/kmscon", "opt/cni/bin/bridge", "opt/cni/bin/loopback"):
                    self.assertEqual(ki2build.package_entry_mode(name, binary), expected)

    @unittest.skipUnless(sys.platform == "linux", "requires POSIX mode bits")
    def test_polkit_modes_do_not_grant_implicit_privileges(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("polkitd", "polkit-agent-helper-1"):
                item = root / name
                item.write_text("fixture only\n")
                for original, expected in ((0o644, 0o644), (0o755, 0o755), (0o4755, 0o4755)):
                    item.chmod(original)
                    self.assertEqual(ki2build.package_entry_mode("usr/lib/polkit-1/" + name, item), expected)
            item = root / "unrelated"
            item.write_text("data")
            item.chmod(0o755)
            self.assertEqual(ki2build.package_entry_mode("usr/lib/polkit-1/data.txt", item), 0o644)

    def test_explicit_build_inputs_invalidate_url_recipe_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            helper = root / 'target-run'
            helper.write_text('version one')
            recipe = ki2build.normalize_recipe({
                'name': 'library', 'version': '1', 'summary': 'test', 'license': 'MIT',
                'source': {'type': 'url', 'url': 'https://example.invalid/source.tar.xz'},
                'build': {'system': 'gnu', 'inputs': ['target-run']},
            }, root / 'recipe.toml')
            ctx = SimpleNamespace(repo_root=root, arch='x86_64', toolchain_id='test')
            first = ki2build.build_key(recipe, ctx, {})
            (root / 'unrelated').write_text('not a build input')
            self.assertEqual(first, ki2build.build_key(recipe, ctx, {}))
            helper.write_text('version two')
            self.assertNotEqual(first, ki2build.build_key(recipe, ctx, {}))
            helper.unlink()
            with self.assertRaisesRegex(ki2build.Ki2Error, 'build.inputs file not found'):
                ki2build.build_key(recipe, ctx, {})

    def test_rootfs_schema_cache_checks_and_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ki2build.refresh_rootfs_gsettings_cache(root, "x86_64")
            schemas = root / "usr/share/glib-2.0/schemas"
            schemas.mkdir(parents=True)
            cache = schemas / "gschemas.compiled"
            cache.write_bytes(b"preserve-me")
            with self.assertRaisesRegex(ki2build.Ki2Error, "no schema sources"):
                ki2build.refresh_rootfs_gsettings_cache(root, "x86_64")
            self.assertEqual(cache.read_bytes(), b"preserve-me")
            (schemas / "test.gschema.xml").write_text("<schemalist/>")
            with patch.object(ki2build.sys, "platform", "linux"):
                with self.assertRaisesRegex(ki2build.Ki2Error, "missing"):
                    ki2build.refresh_rootfs_gsettings_cache(root, "x86_64")
                with self.assertRaisesRegex(ki2build.Ki2Error, "x86_64 builder"):
                    ki2build.refresh_rootfs_gsettings_cache(root, "aarch64")
                compiler = root / "usr/bin/glib-compile-schemas"
                compiler.parent.mkdir(parents=True)
                compiler.write_bytes(b"test")
                loader = root / "usr/lib/ld-linux-x86-64.so.2"
                loader.parent.mkdir(parents=True)
                loader.write_bytes(b"test")
                with patch.object(ki2build.subprocess, "run") as run:
                    ki2build.refresh_rootfs_gsettings_cache(root, "x86_64")
                    args, kwargs = run.call_args
                    self.assertEqual(args[0][-2:], ["--strict", str(schemas)])
                    self.assertNotIn("LD_PRELOAD", kwargs["env"])
                    run.side_effect = subprocess.CalledProcessError(1, "schema-test")
                    with self.assertRaisesRegex(ki2build.Ki2Error, "generation failed"):
                        ki2build.refresh_rootfs_gsettings_cache(root, "x86_64")

    def run_ki2(self, root, *args):
        command = [sys.executable, str(SCRIPT), "--repo-root", str(root), *args]
        return subprocess.run(command, text=True, capture_output=True, check=True)

    def test_hyperv_drm_is_the_only_synthetic_video_owner(self):
        config = (SCRIPT.parents[1] / "distro/kernel/x86_64-vm-stage1.config").read_text(encoding="utf-8")
        self.assertIn("CONFIG_DRM_HYPERV=y", config)
        self.assertIn("CONFIG_DRM_FBDEV_EMULATION=y", config)
        self.assertIn("# CONFIG_FB_HYPERV is not set", config)
        self.assertNotRegex(config, r"(?m)^CONFIG_FB_HYPERV=(?:y|m)$")

    def test_installer_graphics_runtime_includes_libinput_data(self):
        source = (SCRIPT.parents[1] / "tools/ki2graphics.py").read_text(encoding="utf-8")
        self.assertIn('Path("/usr/share/libinput")', source)
        self.assertIn('Path("/etc/libinput")', source)

    def test_local_build_repo_and_rootfs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            (root / "distro/sources/base/etc").mkdir(parents=True)
            (root / "distro/sources/base/etc/sudoers.d").mkdir(parents=True)
            (root / "distro/sources/base/lib64").mkdir(parents=True)
            (root / "distro/sources/base/root").mkdir(parents=True)
            (root / "distro/sources/base/tmp").mkdir(parents=True)
            (root / "distro/sources/base/var/tmp").mkdir(parents=True)
            (root / "distro/sources/base/usr/bin").mkdir(parents=True)
            (root / "distro/sources/base/usr/lib/systemd/system").mkdir(parents=True)
            polkit_dir = root / "distro/sources/base/usr/lib/polkit-1"
            polkit_dir.mkdir(parents=True)
            for name in ("polkitd", "polkit-agent-helper-1", "data.txt"):
                item = polkit_dir / name
                item.write_text("fixture only\n", encoding="utf-8")
                item.chmod(0o755 if name != "data.txt" else 0o644)
            (root / "distro/sources/base/etc/polkit-1/rules.d").mkdir(parents=True)
            (root / "distro/sources/middle").mkdir(parents=True)
            (root / "distro/sources/app/usr/bin").mkdir(parents=True)
            (root / "distro/sources/app-tools/usr/bin").mkdir(parents=True)

            (root / "distro/sources/base/etc/os-release").write_text("ID=kiki-test\n", encoding="utf-8")
            (root / "distro/sources/base/etc/shadow").write_text("root:*:1:0:99999:7:::\n", encoding="utf-8")
            (root / "distro/sources/base/etc/sudoers").write_text("%sudo ALL=(ALL:ALL) ALL\n", encoding="utf-8")
            (root / "distro/sources/base/etc/sudoers.d/kiki-admin").write_text("%sudo ALL=(ALL:ALL) ALL\n", encoding="utf-8")
            (root / "distro/sources/base/usr/bin/sudo").write_text("#!/bin/sh\n", encoding="utf-8")
            loader_source = root / "distro/sources/base/lib64/ld-linux-x86-64.so.2"
            loader_source.write_bytes(b"fake-loader")
            loader_source.chmod(0o644)
            unit_source = root / "distro/sources/base/usr/lib/systemd/system/test.service"
            unit_source.write_text(
                "[Service]\nExecStart=/usr/bin/true\n\n[Install]\nWantedBy=multi-user.target\nAlias=test-alias.service\nAlso=helper.service\n",
                encoding="utf-8",
            )
            unit_source.chmod(0o777)
            (root / "distro/sources/base/usr/lib/systemd/system/helper.service").write_text(
                "[Service]\nExecStart=/usr/bin/true\n\n[Install]\nWantedBy=sysinit.target\n",
                encoding="utf-8",
            )
            hello_source = root / "distro/sources/app/usr/bin/hello"
            hello_source.write_text("#!/bin/sh\necho hello\n", encoding="utf-8")
            (root / "distro/sources/app-tools/usr/bin/tool").write_text("#!/bin/sh\necho tool\n", encoding="utf-8")

            (root / "distro/recipes/local.toml").write_text(
                """
[[recipe]]
name = "base"
version = "1"
release = 1
summary = "base files"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "local"
path = "distro/sources/base"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "copy"

[[recipe]]
name = "middle"
version = "1"
release = 1
summary = "middle dependency"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "local"
path = "distro/sources/middle"
[recipe.dependencies]
build = []
runtime = ["base"]
[recipe.build]
system = "copy"

[[recipe]]
name = "app-tools"
version = "1"
release = 1
summary = "prefix collision package"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "local"
path = "distro/sources/app-tools"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "copy"

[[recipe]]
name = "app"
version = "1"
release = 1
summary = "test app"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "local"
path = "distro/sources/app"
[recipe.dependencies]
build = []
runtime = ["middle"]
[recipe.build]
system = "copy"
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/test.toml").write_text(
                """
[profile]
name = "test"
packages = ["app-tools", "app"]

[profile.services]
enable = ["test.service"]
""",
                encoding="utf-8",
            )

            self.run_ki2(root, "validate", "--profile", "distro/profiles/test.toml", "--max-packages", "4")
            plan = self.run_ki2(root, "plan", "--profile", "distro/profiles/test.toml").stdout
            self.assertIn("01. app-tools", plan)
            self.assertIn("02. base", plan)
            self.assertIn("03. middle", plan)
            self.assertIn("04. app", plan)

            self.run_ki2(root, "build", "--profile", "distro/profiles/test.toml")
            package = root / "dist/ki2/packages/x86_64/app-1-1.x86_64.ki2"
            self.assertTrue(package.exists())
            self.assertEqual(
                (root / "build/ki2/x86_64/sysroot/etc/os-release").read_text(encoding="utf-8"),
                "ID=kiki-test\n",
            )
            with tarfile.open(package, "r:gz") as tar:
                info = tar.getmember("rootfs/usr/bin/hello")
                self.assertEqual(info.mode, 0o755)
                self.assertEqual(info.uid, 0)
                self.assertEqual(info.gid, 0)
                self.assertEqual(info.uname, "root")
                self.assertEqual(info.gname, "root")
                manifest_file = tar.extractfile("manifest.json")
                self.assertIsNotNone(manifest_file)
                manifest = json.loads(manifest_file.read().decode("utf-8"))
                self.assertEqual(manifest["dependencies"]["runtime"], ["middle"])
                self.assertEqual(manifest["dependencies"]["build"], [])
                self.assertEqual(manifest["payload"]["rootfs_prefix"], "rootfs/")
                self.assertTrue(manifest["payload"]["contains_os_tree"])
                self.assertEqual(manifest["payload"]["file_count"], 1)
                hello_file = next(item for item in manifest["files"] if item["path"] == "/usr/bin/hello")
                self.assertEqual(hello_file["type"], "file")
                self.assertEqual(hello_file["mode"], "0o755")
                self.assertEqual(hello_file["size"], hello_source.stat().st_size)

            with tarfile.open(root / "dist/ki2/packages/x86_64/base-1-1.x86_64.ki2", "r:gz") as tar:
                self.assertEqual(tar.getmember("rootfs/etc/shadow").mode, 0o600)
                self.assertEqual(tar.getmember("rootfs/etc/sudoers").mode, 0o440)
                self.assertEqual(tar.getmember("rootfs/etc/sudoers.d").mode, 0o750)
                for name in ("polkitd", "polkit-agent-helper-1"):
                    entry = tar.getmember("rootfs/usr/lib/polkit-1/" + name)
                    self.assertEqual(entry.mode, 0o755)
                    self.assertEqual((entry.uid, entry.gid), (0, 0))
                self.assertEqual(tar.getmember("rootfs/usr/lib/polkit-1/data.txt").mode, 0o644)
                self.assertEqual(tar.getmember("rootfs/etc/polkit-1/rules.d").mode, 0o750)
                self.assertEqual(tar.getmember("rootfs/etc/sudoers.d/kiki-admin").mode, 0o440)
                self.assertEqual(tar.getmember("rootfs/usr/bin/sudo").mode, 0o4755)
                self.assertEqual(tar.getmember("rootfs/root").mode, 0o700)
                self.assertEqual(tar.getmember("rootfs/tmp").mode, 0o1777)
                self.assertEqual(tar.getmember("rootfs/var/tmp").mode, 0o1777)
                self.assertEqual(tar.getmember("rootfs/lib64/ld-linux-x86-64.so.2").mode, 0o755)
                self.assertEqual(tar.getmember("rootfs/usr/lib/systemd/system/test.service").mode, 0o644)

            state_path = root / "build/ki2/x86_64/build-state.json"
            state_path.unlink()
            rebuild = self.run_ki2(root, "build", "--profile", "distro/profiles/test.toml").stdout
            self.assertIn("[skip] app: artifact cache hit", rebuild)
            restored_state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertEqual(set(restored_state), {"app", "app-tools", "base", "middle"})

            self.run_ki2(root, "repo-index")
            index = json.loads((root / "dist/ki2/repo/index.x86_64.json").read_text(encoding="utf-8"))
            self.assertEqual([item["name"] for item in index["packages"]], ["app", "app-tools", "base", "middle"])
            app_index = next(item for item in index["packages"] if item["name"] == "app")
            self.assertEqual(app_index["dependencies"]["runtime"], ["middle"])
            self.assertEqual(app_index["file_count"], 1)

            self.run_ki2(
                root,
                "rootfs",
                "--profile",
                "distro/profiles/test.toml",
                "--rootfs-dir",
                "dist/rootfs",
            )
            self.assertEqual((root / "dist/rootfs/usr/bin/hello").read_text(encoding="utf-8"), "#!/bin/sh\necho hello\n")
            self.assertEqual((root / "dist/rootfs/usr/bin/tool").read_text(encoding="utf-8"), "#!/bin/sh\necho tool\n")
            self.assertTrue((root / "dist/rootfs/etc/systemd/system/multi-user.target.wants/test.service").exists())
            self.assertTrue((root / "dist/rootfs/etc/systemd/system/sysinit.target.wants/helper.service").exists())
            self.assertTrue((root / "dist/rootfs/etc/systemd/system/test-alias.service").exists())
            installed = json.loads((root / "dist/rootfs/var/lib/ki2/installed.json").read_text(encoding="utf-8"))
            self.assertEqual(installed["schema"], "ki2-installed-v1")
            self.assertEqual(set(installed["packages"]), {"app", "app-tools", "base", "middle"})
            self.assertEqual(installed["packages"]["app"]["dependencies"]["runtime"], ["middle"])
            self.assertIn("/usr/bin/hello", installed["packages"]["app"]["files"])
            self.assertEqual(
                (root / "dist/rootfs/var/lib/ki2/installed.list").read_text(encoding="utf-8").splitlines(),
                ["app", "app-tools", "base", "middle"],
            )

    def test_host_files_build_copies_payload_and_support_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            host_tool = root / "host/bin/host-tool"
            host_tool.parent.mkdir(parents=True)
            host_tool.write_bytes(b"#!/bin/sh\necho host-tool\n")
            host_tool.chmod(0o700)

            (root / "distro/recipes/host.toml").write_text(
                f"""
[[recipe]]
name = "host-tool"
version = "1"
release = 1
summary = "host file package"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "virtual"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "host-files"
host_files = [
  {{ source = "{host_tool.as_posix()}", destination = "/usr/bin/host-tool", mode = "0755" }},
]

[[recipe.build.stub.files]]
path = "/usr/sbin/compat-tool"
mode = "0755"
content = "#!/bin/sh\\nexec /usr/bin/host-tool \\"$@\\"\\n"
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/test.toml").write_text(
                """
[profile]
name = "test"
packages = ["host-tool"]
""",
                encoding="utf-8",
            )

            self.run_ki2(root, "build", "--profile", "distro/profiles/test.toml")
            package = root / "dist/ki2/packages/x86_64/host-tool-1-1.x86_64.ki2"
            with tarfile.open(package, "r:gz") as tar:
                self.assertEqual(tar.getmember("rootfs/usr/bin/host-tool").mode, 0o755)
                self.assertEqual(tar.extractfile("rootfs/usr/bin/host-tool").read().decode("utf-8"), "#!/bin/sh\necho host-tool\n")
                self.assertEqual(tar.getmember("rootfs/usr/sbin/compat-tool").mode, 0o755)
                names = set(tar.getnames())
                self.assertNotIn("rootfs/usr/share/kiki/stage2/host-tool.json", names)
                self.assertNotIn("rootfs/usr/share/doc/kiki-stage2/host-tool.txt", names)

    def test_source_build_installs_declared_support_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            source = root / "distro/sources/tool/tool"
            source.parent.mkdir(parents=True)
            source.write_text("#!/bin/sh\necho source-built\n", encoding="utf-8")
            source.chmod(0o755)
            (root / "distro/recipes/source.toml").write_text(
                """
[[recipe]]
name = "tool"
version = "1"
release = 1
summary = "source tool"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "local"
path = "distro/sources/tool"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "make"
skip_sysroot = true
install = ["install -Dm755 ${KI2_SOURCE_DIR}/tool ${KI2_DESTDIR}/usr/bin/tool"]
[[recipe.build.stub.services]]
name = "tool.service"
description = "source tool service"
exec_start = "/usr/bin/tool"
[[recipe.build.stub.files]]
path = "/etc/tool.conf"
lines = ["enabled=true"]
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/source.toml").write_text(
                """
[profile]
name = "source"
packages = ["tool"]
""",
                encoding="utf-8",
            )

            self.run_ki2(root, "build", "--profile", "distro/profiles/source.toml")
            package = root / "dist/ki2/packages/x86_64/tool-1-1.x86_64.ki2"
            with tarfile.open(package, "r:gz") as archive:
                names = set(archive.getnames())
            self.assertIn("rootfs/usr/bin/tool", names)
            self.assertIn("rootfs/usr/lib/systemd/system/tool.service", names)
            self.assertIn("rootfs/etc/tool.conf", names)

    def test_sysroot_exclude_keeps_other_packaged_dependencies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            for name in ("host-base", "library", "application"):
                source = root / f"distro/sources/{name}/usr/share/{name}"
                source.parent.mkdir(parents=True)
                source.write_text(name + "\n", encoding="utf-8")
            (root / "distro/recipes/sysroot.toml").write_text(
                """
[[recipe]]
name = "host-base"
version = "1"
summary = "host bootstrap base"
license = "MIT"
[recipe.source]
type = "local"
path = "distro/sources/host-base"
[recipe.dependencies]
build = ["host-headers"]
runtime = []
[recipe.build]
system = "copy"

[[recipe]]
name = "host-headers"
version = "1"
summary = "host bootstrap headers"
license = "MIT"
[recipe.source]
type = "virtual"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "stage2-stub"

[[recipe]]
name = "library"
version = "1"
summary = "packaged library"
license = "MIT"
[recipe.source]
type = "local"
path = "distro/sources/library"
[recipe.dependencies]
build = []
runtime = ["host-base"]
[recipe.build]
system = "copy"

[[recipe]]
name = "application"
version = "1"
summary = "hybrid sysroot application"
license = "MIT"
[recipe.source]
type = "local"
path = "distro/sources/application"
[recipe.dependencies]
build = ["library"]
runtime = ["host-base"]
[recipe.build]
system = "make"
sysroot_exclude = ["host-base"]
install = ["test -f ${KI2_SYSROOT}/usr/share/library && test ! -e ${KI2_SYSROOT}/usr/share/host-base && install -Dm644 ${KI2_SOURCE_DIR}/usr/share/application ${KI2_DESTDIR}/usr/share/application"]
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/sysroot.toml").write_text(
                """
[profile]
name = "sysroot"
packages = ["application"]
""",
                encoding="utf-8",
            )

            self.run_ki2(root, "build", "--profile", "distro/profiles/sysroot.toml")
            sysroot = root / "build/ki2/x86_64/sysroot/usr/share"
            self.assertTrue((sysroot / "library").is_file())
            self.assertFalse((sysroot / "host-base").exists())
            self.assertFalse((sysroot.parent / "bin/host-headers").exists())

    def test_host_ldd_filter_keeps_core_runtime_owned_by_kiki_packages(self):
        self.assertFalse(ki2build.should_copy_host_ldd_dependency(Path("/lib64/libc.so.6")))
        self.assertFalse(ki2build.should_copy_host_ldd_dependency(Path("/lib64/ld-linux-x86-64.so.2")))
        self.assertFalse(ki2build.should_copy_host_ldd_dependency(Path("/lib64/libcrypt.so.2")))
        self.assertTrue(ki2build.should_copy_host_ldd_dependency(Path("/lib64/libnftnl.so.11")))

    def test_build_only_limits_profile_closure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            for name in ("one", "two"):
                source = root / "distro/sources" / name / "usr/bin" / name
                source.parent.mkdir(parents=True, exist_ok=True)
                source.write_text(f"#!/bin/sh\necho {name}\n", encoding="utf-8")

            (root / "distro/recipes/local.toml").write_text(
                """
[[recipe]]
name = "one"
version = "1"
release = 1
summary = "one"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "local"
path = "distro/sources/one"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "copy"

[[recipe]]
name = "two"
version = "1"
release = 1
summary = "two"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "local"
path = "distro/sources/two"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "copy"
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/test.toml").write_text(
                """
[profile]
name = "test"
packages = ["one", "two"]
""",
                encoding="utf-8",
            )

            self.run_ki2(root, "build", "--profile", "distro/profiles/test.toml", "--only", "one")

            self.assertTrue((root / "dist/ki2/packages/x86_64/one-1-1.x86_64.ki2").exists())
            self.assertFalse((root / "dist/ki2/packages/x86_64/two-1-1.x86_64.ki2").exists())

    def test_kernel_config_fragments_are_merged_and_keyed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            (root / "distro/sources/kernel").mkdir(parents=True)
            (root / "distro/kernel").mkdir(parents=True)
            fragment = root / "distro/kernel/vm.config"
            fragment.write_text("CONFIG_BLK_DEV_INITRD=y\n", encoding="utf-8")

            (root / "distro/recipes/kernel.toml").write_text(
                """
[[recipe]]
name = "linux"
version = "1"
release = 1
summary = "test kernel"
license = "GPL-2.0-only"
architectures = ["x86_64"]
[recipe.source]
type = "local"
path = "distro/sources/kernel"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "kernel"
config_fragments = ["distro/kernel/vm.config"]
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/kernel.toml").write_text(
                """
[profile]
name = "kernel"
packages = ["linux"]
""",
                encoding="utf-8",
            )

            first = self.run_ki2(root, "build", "--dry-run", "--profile", "distro/profiles/kernel.toml").stdout
            self.assertIn("merge_config.sh", first)
            self.assertIn("olddefconfig", first)
            self.assertIn("distro/kernel/vm.config", first.replace("\\", "/"))
            first_key = re.search(r"key=([0-9a-f]+)", first)
            self.assertIsNotNone(first_key)

            fragment.write_text("CONFIG_BLK_DEV_INITRD=y\nCONFIG_DEVTMPFS=y\n", encoding="utf-8")
            second = self.run_ki2(root, "build", "--dry-run", "--profile", "distro/profiles/kernel.toml").stdout
            second_key = re.search(r"key=([0-9a-f]+)", second)
            self.assertIsNotNone(second_key)
            self.assertNotEqual(first_key.group(1), second_key.group(1))

    def test_patches_are_printed_and_keyed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            (root / "distro/sources/app").mkdir(parents=True)
            (root / "distro/patches").mkdir(parents=True)
            patch = root / "distro/patches/app.patch"
            patch.write_text("first patch\n", encoding="utf-8")

            (root / "distro/recipes/local.toml").write_text(
                """
[[recipe]]
name = "app"
version = "1"
release = 1
summary = "patched app"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "local"
path = "distro/sources/app"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "copy"
patches = ["distro/patches/app.patch"]
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/test.toml").write_text(
                """
[profile]
name = "test"
packages = ["app"]
""",
                encoding="utf-8",
            )

            first = self.run_ki2(root, "build", "--dry-run", "--profile", "distro/profiles/test.toml").stdout
            self.assertIn("patch -d", first)
            self.assertIn("distro/patches/app.patch", first.replace("\\", "/"))
            first_key = re.search(r"key=([0-9a-f]+)", first)
            self.assertIsNotNone(first_key)

            patch.write_text("second patch\n", encoding="utf-8")
            second = self.run_ki2(root, "build", "--dry-run", "--profile", "distro/profiles/test.toml").stdout
            second_key = re.search(r"key=([0-9a-f]+)", second)
            self.assertIsNotNone(second_key)
            self.assertNotEqual(first_key.group(1), second_key.group(1))

    def test_local_source_changes_are_keyed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            source = root / "distro/sources/app/usr/bin/app"
            source.parent.mkdir(parents=True)
            source.write_text("first\n", encoding="utf-8")

            (root / "distro/recipes/local.toml").write_text(
                """
[[recipe]]
name = "app"
version = "1"
release = 1
summary = "local source app"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "local"
path = "distro/sources/app"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "copy"
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/test.toml").write_text(
                """
[profile]
name = "test"
packages = ["app"]
""",
                encoding="utf-8",
            )

            first = self.run_ki2(root, "build", "--dry-run", "--profile", "distro/profiles/test.toml").stdout
            first_key = re.search(r"key=([0-9a-f]+)", first)
            self.assertIsNotNone(first_key)

            source.write_text("second\n", encoding="utf-8")
            second = self.run_ki2(root, "build", "--dry-run", "--profile", "distro/profiles/test.toml").stdout
            second_key = re.search(r"key=([0-9a-f]+)", second)
            self.assertIsNotNone(second_key)
            self.assertNotEqual(first_key.group(1), second_key.group(1))

    def test_additional_local_source_inputs_are_keyed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            source = root / "distro/sources/app/usr/bin/app"
            source.parent.mkdir(parents=True)
            source.write_text("app\n", encoding="utf-8")
            extra = root / "internal/app/main.go"
            extra.parent.mkdir(parents=True)
            extra.write_text("package app\n", encoding="utf-8")

            (root / "distro/recipes/local.toml").write_text(
                """
[[recipe]]
name = "app"
version = "1"
release = 1
summary = "local source app"
license = "MIT"
architectures = ["all"]
[recipe.source]
type = "local"
path = "distro/sources/app"
inputs = ["internal/app"]
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "copy"
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/test.toml").write_text(
                """
[profile]
name = "test"
packages = ["app"]
""",
                encoding="utf-8",
            )

            first = self.run_ki2(root, "build", "--dry-run", "--profile", "distro/profiles/test.toml").stdout
            first_key = re.search(r"key=([0-9a-f]+)", first)
            self.assertIsNotNone(first_key)

            extra.write_text("package app\n// changed\n", encoding="utf-8")
            second = self.run_ki2(root, "build", "--dry-run", "--profile", "distro/profiles/test.toml").stdout
            second_key = re.search(r"key=([0-9a-f]+)", second)
            self.assertIsNotNone(second_key)
            self.assertNotEqual(first_key.group(1), second_key.group(1))

    def test_yaml_recipes_profiles_and_dependency_alias(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            (root / "distro/sources/base/etc").mkdir(parents=True)
            (root / "distro/sources/app/usr/bin").mkdir(parents=True)
            (root / "distro/sources/extra").mkdir(parents=True)

            (root / "distro/sources/base/etc/os-release").write_text("ID=kiki-yaml\n", encoding="utf-8")
            (root / "distro/sources/app/usr/bin/yaml-app").write_text("#!/bin/sh\necho yaml\n", encoding="utf-8")

            (root / "distro/recipes/local.yaml").write_text(
                """
recipes:
  - name: base
    version: "1"
    release: 1
    summary: base files
    license: MIT
    arch: all
    source:
      type: local
      path: distro/sources/base
    depends:
      build: []
      runtime: []
    build:
      system: copy
  - name: app
    version: "1"
    release: 1
    summary: app files
    license: MIT
    architectures:
      - all
    source:
      type: local
      path: distro/sources/app
    depends:
      runtime:
        - base
      build: []
    build:
      system: copy
  - name: extra
    version: "1"
    release: 1
    summary: package outside the selected profile
    license: MIT
    arch: all
    source:
      type: local
      path: distro/sources/extra
    depends:
      runtime: []
      build: []
    build:
      system: copy
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/test.yaml").write_text(
                """
profile:
  name: yaml-test
  description: YAML profile smoke
  packages:
    - app
""",
                encoding="utf-8",
            )

            self.run_ki2(root, "validate", "--profile", "distro/profiles/test.yaml", "--max-packages", "2")
            plan = self.run_ki2(root, "plan", "--profile", "distro/profiles/test.yaml").stdout
            self.assertIn("01. base", plan)
            self.assertIn("02. app", plan)

            self.run_ki2(root, "build", "--profile", "distro/profiles/test.yaml")
            package = root / "dist/ki2/packages/x86_64/app-1-1.x86_64.ki2"
            self.assertTrue(package.exists())
            with tarfile.open(package, "r:gz") as tar:
                manifest_file = tar.extractfile("manifest.json")
                self.assertIsNotNone(manifest_file)
                manifest = json.loads(manifest_file.read().decode("utf-8"))
                self.assertEqual(manifest["dependencies"]["runtime"], ["base"])

    def test_rootfs_extract_replaces_existing_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            rootfs = root / "rootfs"
            (rootfs / "bin").mkdir(parents=True)
            (rootfs / "bin/busybox").write_text("busybox\n", encoding="utf-8")
            try:
                os.symlink("busybox", rootfs / "bin/login")
            except (AttributeError, NotImplementedError, OSError) as exc:
                self.skipTest(f"symlinks are not available in this test environment: {exc}")

            package = root / "shadow.ki2"
            with tarfile.open(package, "w:gz") as tar:
                payload = b"real-login\n"
                info = tarfile.TarInfo("rootfs/bin/login")
                info.mode = 0o755
                info.size = len(payload)
                tar.addfile(info, io.BytesIO(payload))

            ki2build.extract_package_rootfs(package, rootfs)
            login = rootfs / "bin/login"
            self.assertFalse(login.is_symlink())
            self.assertEqual(login.read_text(encoding="utf-8"), "real-login\n")
            self.assertEqual((rootfs / "bin/busybox").read_text(encoding="utf-8"), "busybox\n")

    def test_package_artifact_by_name_prefers_numeric_latest_release(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            packages = root / "dist/ki2/packages/x86_64"
            packages.mkdir(parents=True)

            def write_package(filename, release):
                package = packages / filename
                manifest = {
                    "schema": "ki2-package-v1",
                    "name": "base-files",
                    "version": "0.1.0",
                    "release": str(release),
                    "arch": "x86_64",
                }
                payload = json.dumps(manifest).encode("utf-8")
                with tarfile.open(package, "w:gz") as tar:
                    info = tarfile.TarInfo("manifest.json")
                    info.mode = 0o644
                    info.size = len(payload)
                    tar.addfile(info, io.BytesIO(payload))

            write_package("base-files-0.1.0-9.x86_64.ki2", 9)
            write_package("base-files-0.1.0-10.x86_64.ki2", 10)
            ctx = ki2build.BuildContext(
                repo_root=root,
                recipe_dir=root / "distro/recipes",
                build_dir=root / "build/ki2",
                packages_dir=root / "dist/ki2/packages",
                repo_dir=root / "dist/ki2/repo",
                source_cache=root / "dist/sources",
                rootfs_dir=None,
                arch="x86_64",
                jobs=1,
                toolchain_id="test",
                dry_run=False,
                clean_rootfs=False,
                allow_unpinned=False,
                verbose=False,
            )

            latest = ki2build.package_artifact_by_name(ctx, "base-files")
            self.assertIsNotNone(latest)
            self.assertEqual(latest.name, "base-files-0.1.0-10.x86_64.ki2")

    def test_stage2_stub_package_installs_paths_and_services(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "distro/recipes").mkdir(parents=True)
            (root / "distro/profiles").mkdir(parents=True)
            (root / "distro/recipes/stage2.toml").write_text(
                """
[[recipe]]
name = "runtime-demo"
version = "1"
release = 1
summary = "stage2 runtime demo"
license = "MIT"
architectures = ["x86_64"]
[recipe.source]
type = "virtual"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "stage2-stub"
[recipe.build.stub]
directories = ["/etc/runtime-demo"]
[[recipe.build.stub.binaries]]
name = "runtime-demo"
path = "/usr/sbin/runtime-demo"
[[recipe.build.stub.services]]
name = "runtime-demo.service"
description = "Runtime demo"
condition_path = "/usr/sbin/runtime-demo-real"
exec_start = "/usr/sbin/runtime-demo-real"
[[recipe.build.stub.files]]
path = "/etc/runtime-demo/demo.conf"
lines = ["enabled = false"]
""",
                encoding="utf-8",
            )
            (root / "distro/profiles/test.toml").write_text(
                """
[profile]
name = "stage2"
packages = ["runtime-demo"]
""",
                encoding="utf-8",
            )

            self.run_ki2(root, "build", "--profile", "distro/profiles/test.toml")
            package = root / "dist/ki2/packages/x86_64/runtime-demo-1-1.x86_64.ki2"
            self.assertTrue(package.exists())
            with tarfile.open(package, "r:gz") as tar:
                self.assertEqual(tar.getmember("rootfs/usr/sbin/runtime-demo").mode, 0o755)
                service = tar.extractfile("rootfs/usr/lib/systemd/system/runtime-demo.service")
                self.assertIsNotNone(service)
                service_text = service.read().decode("utf-8")
                self.assertIn("ConditionPathExists=/usr/sbin/runtime-demo-real", service_text)
                note = tar.extractfile("rootfs/usr/share/doc/kiki-stage2/runtime-demo.txt")
                self.assertIsNotNone(note)
                self.assertIn("Stage 2 packaging placeholder", note.read().decode("utf-8"))
                manifest_file = tar.extractfile("manifest.json")
                self.assertIsNotNone(manifest_file)
                manifest = json.loads(manifest_file.read().decode("utf-8"))
                self.assertEqual(manifest["payload"]["file_count"], 5)

    def test_kiki_console_defaults_enable_ansi_and_disable_systemd_hyperlinks(self):
        repo_root = SCRIPT.parents[1]
        profile = (repo_root / "distro/sources/base-files/etc/profile").read_text(encoding="utf-8")
        self.assertIn("SYSTEMD_COLORS=1", profile)
        self.assertIn("SYSTEMD_URLIFY=0", profile)
        self.assertIn("SYSTEMD_LESS=FRSXMK", profile)
        self.assertIn("LESS=-R", profile)
        self.assertIn("ls --color=auto", profile)

        stage1_check = (repo_root / "distro/sources/kiki-agent/usr/bin/kiki-stage1-check").read_text(encoding="utf-8")
        self.assertIn('"OK": "\\033[32m"', stage1_check)
        self.assertIn('"WARN": "\\033[33m"', stage1_check)
        self.assertIn('"FAIL": "\\033[31m"', stage1_check)

    def test_profile_expands_package_groups_and_service_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            profile_path = root / "distro/profiles/test.toml"
            group_path = root / "distro/sources/ki2ctl/usr/share/ki2/package-groups.json"
            profile_path.parent.mkdir(parents=True)
            group_path.parent.mkdir(parents=True)
            profile_path.write_text(
                '[profile]\nname = "test"\ngroups = ["base", "console"]\n',
                encoding="utf-8",
            )
            group_path.write_text(
                json.dumps(
                    {
                        "schema": "ki2-package-groups-v1",
                        "groups": [
                            {
                                "id": "base",
                                "requires": [],
                                "packages": {"mandatory": ["base"], "default": [], "optional": []},
                                "services": {"enable": ["getty@tty1.service"]},
                            },
                            {
                                "id": "console",
                                "requires": ["base"],
                                "packages": {"mandatory": ["console"], "default": ["model"], "optional": ["large-model"]},
                                "services": {
                                    "enable": ["console@tty1.service"],
                                    "disable": ["getty@tty1.service"],
                                },
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            profile = ki2build.load_profile(profile_path)
            self.assertEqual(profile["packages"], ["base", "console", "model"])
            self.assertEqual(profile["resolved_groups"], ["base", "console"])
            self.assertEqual(profile["services"]["enable"], ["console@tty1.service"])
            self.assertEqual(profile["services"]["disable"], ["getty@tty1.service"])

    def test_copy_source_to_dest_ignores_python_cache_artifacts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            dest = root / "dest"
            (source / "usr/bin").mkdir(parents=True)
            (source / "usr/bin/tool").write_text("tool\n", encoding="utf-8")
            (source / "__pycache__").mkdir()
            (source / "__pycache__/top.pyc").write_bytes(b"cache")
            (source / "usr/__pycache__").mkdir()
            (source / "usr/__pycache__/nested.pyc").write_bytes(b"cache")

            ki2build.copy_source_to_dest(source, dest)

            self.assertTrue((dest / "usr/bin/tool").exists())
            self.assertFalse((dest / "__pycache__").exists())
            self.assertFalse((dest / "usr/__pycache__").exists())


if __name__ == "__main__":
    unittest.main()
