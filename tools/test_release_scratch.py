import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


@unittest.skipUnless(os.name == "posix", "Linux host")
class ScratchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.backup = self.base / "archive"
        self.job = "a"*32
        self.state = self.base / "web-deploy-fa68348/cleanup-state"
        self.state.mkdir(parents=True)
        self.scratch = self.base / "release-store/jobs" / self.job / "rootfs"
        self.mirror = self.backup / self.job / "rootfs"
        for folder in (self.scratch, self.mirror):
            folder.mkdir(parents=True)
            (folder / "file").write_text("same")
            os.utime(folder, (1, 1))
        self.iso = self.scratch.parent / "stable.iso"
        self.iso.write_bytes(b"preserve")
        self.check = runpy.run_path(str(Path(__file__).with_name("release-scratch-cleanup.py")))["check"]

    def tick(self, day, status="failed", free=0, busy=False, mismatch=False):
        (self.scratch.parent / "job.json").write_text(json.dumps(dict(kind="iso", status=status)))
        rows = [{"status":"running"}] if busy else []
        compare = SimpleNamespace(returncode=0, stdout="difference" if mismatch else "")
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch("time.time", return_value=day*86400))
            stack.enter_context(patch("shutil.disk_usage", return_value=SimpleNamespace(free=free)))
            stack.enter_context(patch("urllib.request.urlopen", side_effect=lambda *a, **k: io.StringIO(json.dumps(rows))))
            run = stack.enter_context(patch("subprocess.run", return_value=compare))
            stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            self.check(self.base, self.backup)
            if run.called:
                self.assertIn("-aHnci", run.call_args.args[0])
        self.assertTrue((self.mirror / "file").exists())
        self.assertEqual(self.iso.read_bytes(), b"preserve")
        return json.loads((self.state / "report.json").read_text())

    def test_notice_and_mirror(self):
        self.assertIn(self.job, self.tick(8)["pending"])
        self.assertFalse(self.tick(14)["removed"])
        self.assertIn(self.job, self.tick(15, mismatch=True)["blocked"])
        self.assertTrue(self.scratch.exists())
        self.assertEqual(self.tick(16)["removed"], [self.job])
        self.assertFalse(self.scratch.exists())

    def test_protection(self):
        self.assertFalse(self.tick(6)["pending"])
        self.assertFalse(self.tick(10, free=20*1024**3)["pending"])
        self.assertFalse(self.tick(11, busy=True)["pending"])
        self.assertFalse(self.tick(12, status="succeeded")["pending"])
        self.assertTrue(self.scratch.exists())
