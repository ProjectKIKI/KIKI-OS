import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch, Mock
import datetime as dt
import threading
import time

import ki2audit_view as view
import ki2inventory as inv


class InventoryTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "security-tools/releases"
        self.root.mkdir(parents=True)
        self.row = dict(file="linux.ki2",name="linux",version="6.1",sha256="a"*64)
        self.sample = ([self.row], 100, inv.FLOOR)
        for name, options in (("verify_all", {}), ("iso_rows", {"return_value": [self.row]}),
                              ("stable", {"return_value": self.sample})):
            p = patch.object(inv, name, **options)
            setattr(self,name,p.start())
            self.addCleanup(p.stop)
        self.env = patch.dict(os.environ, KIKI_AUDIT_PIN="f"*40)
        self.env.start()
        self.addCleanup(self.env.stop)

    def generate(self):
        return inv.run(self.root, self.base, self.base)

    def test_unchanged(self):
        self.generate()
        self.generate()
        self.verify_all.assert_called_once()
        self.assertEqual(3, self.iso_rows.call_count)

    def test_reverify(self):
        self.generate()
        previous = (self.root/"current").resolve()
        inv.run(self.root,self.base,self.base,True)
        self.assertEqual(self.verify_all.call_count,2)
        self.assertNotEqual(previous,(self.root/"current").resolve())

    def test_change(self):
        self.generate()
        old = (self.root/"current").resolve()
        self.stable.return_value = ([self.row], 101, "c"*64)
        self.generate()
        self.assertTrue(old.exists())
        self.assertNotEqual(old,(self.root/"current").resolve())

    def test_drift(self):
        self.generate()
        old = (self.root/"current").resolve()
        self.stable.side_effect = [([self.row], 101, "b"*64), self.sample]
        with self.assertRaises(ValueError):
            self.generate()
        self.assertEqual(old,(self.root/"current").resolve())
        self.assertEqual("blocked",self.summary([])["state"])

    def test_rollback(self):
        self.generate()
        self.stable.return_value = ([self.row], 99, "b"*64)
        with self.assertRaises(ValueError):
            self.generate()

    def test_bad_iso(self):
        self.iso_rows.side_effect = ValueError()
        with self.assertRaises(ValueError):
            self.generate()
        self.assertFalse((self.root/"current").exists())

    def test_tamper(self):
        self.generate()
        (self.root/"current/update.cdx.json").write_bytes(b"x")
        with self.assertRaises(ValueError):
            self.generate()

    def test_bad_package(self):
        with self.assertRaises(ValueError):
            inv.check_stream(inv.io.BytesIO(b"bad"),dict(self.row,size=3))

    def test_lock(self):
        import fcntl
        with (self.root.parent/".scan.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaises(BlockingIOError):
                self.generate()
        self.assertFalse((self.root/"current").exists())

    def summary(self,jobs):
        return view.summary(self.base,jobs,time.time())

    def test_reports(self):
        self.generate()
        j = dict(id="20261231-000000-0000",pipeline="security",status="failed",
                 source=dict(kind="git",commit="f"*40),
                 created_at=dt.datetime.now(dt.timezone.utc).isoformat(),
                 finished_at=dt.datetime.now(dt.timezone.utc).isoformat())
        log = self.base/"jobs"/j["id"]/"log.txt"
        log.parent.mkdir(parents=True)
        log.write_text("failed")
        self.assertEqual(self.summary([j])["state"],"failed")
        doc = inv.validate(self.root/"current")
        raw = "\n".join(f"[inventory] {k} verified=1 source={doc[k]['source']} CPE candidates (review backports): {{'Critical': 1}}" for k in view.NAMES)
        log.write_text(raw)
        self.assertEqual(self.summary([j])["state"],"review")
        log.write_text(raw.replace("1}", "0}"))
        j.update(status="succeeded")
        self.assertEqual(self.summary([j])["state"],"ok")
        log.write_text(raw.replace(inv.FLOOR, "0"*64))
        self.assertEqual(self.summary([j])["state"],"failed")

    def test_queue(self):
        self.generate()
        server=Mock(closed=False)
        server.config.artifact_root=self.base
        server.store.lock=threading.RLock()
        server.store.list.return_value=[]
        server.git.status.return_value={"current":{"commit":"f"*40}}
        server.submit.return_value={"id":"20261231-000000-0000"}
        view.tick(server,"f"*40)
        server.store.list.return_value=[dict(status="running",pipeline="package")]
        view.tick(server,"f"*40)
        server.submit.assert_called_once_with("security",source="git",commit="f"*40)
        self.assertIn("배포물 보안 검사",view.panel(self.base))
        server.store.list.return_value=[]
        view.tick(server,"a"*40)
        self.assertEqual(server.submit.call_count,1)
        self.assertIn("승인 커밋",view.panel(self.base))

    def test_stale(self):
        self.generate()
        self.assertEqual("stale",view.summary(self.base,[],time.time()+990)["state"])

    def test_escaped(self):
        self.generate()
        inv.atomic(self.root/"health.json",dict(at=time.time(),state="blocked",reason="<script>"))
        inv.atomic(self.base/"audit-status.json",self.summary([]))
        self.assertIn("&lt;script&gt;",view.panel(self.base))
