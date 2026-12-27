"""Offline recovery regression tests. No root, VM or host ESP required."""
import argparse
import json
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch


USR = Path(__file__).resolve().parents[1] / "distro/sources/ki2ctl/usr"
ctl = runpy.run_path(str(USR / "bin/ki2ctl"))
efi = runpy.run_path(str(USR / "libexec/ki2-kernel-recovery"))


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.args = argparse.Namespace(root=self.root)
        self.state = ctl["state_dir"](self.root)
        ctl["save_installed"](self.root, ctl["load_installed"](self.root))

    def test_unfinished_transaction_invalidates_previous_pass(self):
        ctl["command_boot_check"](self.args)
        tx = ctl["begin_transaction"](self.root, "offline-apply", [])
        with self.assertRaisesRegex(ctl["Ki2CtlError"], "unfinished"):
            ctl["command_boot_check"](self.args)
        report = self.state / "boot-check.json"
        self.assertFalse(json.loads(report.read_text())["passed"])
        ctl["finish_transaction"](self.root, tx, "rolled-back")
        ctl["command_boot_check"](self.args)
        self.assertTrue(json.loads(report.read_text())["passed"])

    def test_unrelated_transaction_is_never_adopted(self):
        tx = ctl["begin_transaction"](self.root, "remove", [])
        stage = ctl["offline_directory"](self.root)
        ctl["write_json"](stage / "request.json", {})
        with self.assertRaisesRegex(ctl["Ki2CtlError"], "unfinished"):
            ctl["adopt_58"](self.root, stage)
        self.assertEqual(list(ctl["running_transactions"](self.root)), [tx])

    @patch("os.sync", return_value=None)
    def test_interrupted_58_upgrade_restores_previous_runner_and_database(self, _sync):
        stage = ctl["offline_directory"](self.root)
        legacy = "0f3d4317f17877032bc7ce3cba4a380dad4e433dfe4e9ad1454af1ffeb833335"
        pkg = dict(name="ki2ctl", release="60", file="new.ki2", sha256="a"*64)
        ctl["write_json"](stage / "request.json", dict(
            names=["ki2ctl"], packages=[pkg], arch="x86_64",
            runner_sha256=legacy, created_at="2026-01-01T00:00:00+00:00"))
        ctl["write_json"](self.state / "repo-index.x86_64.json",
                          dict(packages=[dict(name="ki2ctl", release="58")]))
        runner = self.root / "usr/bin/ki2ctl"
        runner.parent.mkdir(parents=True)
        runner.write_bytes(b"fixture-58")
        (stage / "ki2ctl").write_bytes(runner.read_bytes())
        tx = ctl["begin_transaction"](self.root, "offline-apply", [])
        tx["packages"] = [pkg]
        ctl["remember_backup"](self.root, tx, "/usr/bin/ki2ctl")
        ctl["update_transaction"](self.root, tx)
        runner.write_bytes(b"fixture-60")
        db = ctl["load_installed"](self.root)
        db["packages"]["ki2ctl"] = dict(pkg, files=["/usr/bin/ki2ctl"], reasons=[])
        ctl["save_installed"](self.root, db)
        # Only stand in for the historical executable, never the DB checkpoint.
        digest = ctl["file_sha256"]
        def fixture_digest(path):
            return legacy if path.read_bytes() == b"fixture-58" else digest(path)
        with patch.dict(ctl["adopt_58"].__globals__, file_sha256=fixture_digest):
            ctl["adopt_58"](self.root, stage)
            ctl["repair_attempt"](self.root, stage)
        self.assertEqual(runner.read_bytes(), b"fixture-58")
        self.assertEqual(ctl["load_installed"](self.root)["packages"]["ki2ctl"]["release"], "58")
        ctl["require_idle"](self.root)

    @patch("os.sync", return_value=None)
    def test_one_retry_then_quarantine(self, _sync):
        stage = ctl["offline_directory"](self.root)
        ctl["write_json"](stage / "attempt.json", {})
        self.assertTrue(ctl["quarantine_attempt"](self.root, stage))
        self.assertFalse((stage / "attempt.json").exists())
        ctl["write_json"](stage / "attempt.json", {})
        self.assertFalse(ctl["quarantine_attempt"](self.root, stage))
        self.assertFalse(stage.exists())
        self.assertEqual(len(list(self.state.glob("offline-failed-*"))), 2)

    @patch("os.sync", return_value=None)
    def test_restore_after_kernel_replace_before_initramfs(self, _sync):
        boot = self.root / "boot"
        cfg = boot / "grub/kiki-installed.cfg"
        loader = self.root / "EFI/BOOT/BOOTX64.EFI"
        for path in (cfg, loader):
            path.parent.mkdir(parents=True)
            path.write_text("set default=0\n")
        for name in ("vmlinuz-kiki", "initramfs-kiki.img"):
            (boot / name).write_bytes(b"old")
        efi["prepare"](self.root, "/dev/sda3")
        efi["select"](self.root, True)
        efi["atomic"](boot / "vmlinuz-kiki", b"new")
        self.assertIn("set default='kiki-recovery'", cfg.read_text())
        with patch("sys.argv", ["helper", "restore", "--esp-root", str(self.root)]), \
                patch("os.geteuid", return_value=0):
            efi["main"]()
        self.assertEqual((boot / "vmlinuz-kiki").read_bytes(), b"old")
        self.assertIn("set default=0", cfg.read_text())
        efi["check"](self.root)


if __name__ == "__main__":
    unittest.main()
