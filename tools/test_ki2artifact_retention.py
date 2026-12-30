import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import ki2artifact_retention as gc


@unittest.skipUnless(os.name == 'posix' and Path('/dev/shm').is_dir(), 'Linux volumes')
class Retention(unittest.TestCase):
    def setUp(self):
        def temp(parent):
            tmp = tempfile.TemporaryDirectory(dir=parent)
            self.addCleanup(tmp.cleanup)
            return Path(tmp.name).resolve()
        self.base = temp(None)
        self.backup = temp('/dev/shm')
        self.now = int(time.time()) - 10*gc.DAY
        self.report = self.base/'report.json'
        self.release = self.base/'release-store'
        self.ci = self.base/'repo/build/ki2ci'
        self.plan = dict(active=[], pins=[], enabled=True)
        self.index = dict(schema='kiki-artifact-index-v1', items=[{'file': 'stable.iso'}])
        api = patch.object(gc, 'api', side_effect=lambda port, route:
                           self.plan if port == 8091 else self.index)
        api.start()
        self.addCleanup(api.stop)
        for file in ('release-store/catalog.json', 'release-store/catalog.last-good.json',
                     'release-store/snapshots/v1/manifest.json', 'auth/state/release-signing.sqlite3'):
            self.put(self.base/file, b'SQLite format 3\x00' if file.endswith('sqlite3')
                     else b'{"binaries":{"A":{}}, "sources":{"B":{}}}')
        self.iso = self.release/'jobs'/('a'*32)/'kiki-failed.iso'
        self.ki2 = self.ci/'jobs/20261029-000000-2222/packages/x86_64/old.ki2'
        self.meta = self.iso.parent/'job.json'
        self.mirror = self.backup/self.iso.relative_to(self.base)
        for file in (self.iso, self.ki2):
            self.put(file, file.name.encode())
            self.put(self.backup/file.relative_to(self.base), file.name.encode())
        for file in (self.meta,self.ki2.parents[2]/'metadata.json'):
            row = dict(id=file.parent.name,status='failed',kind='iso',pipeline='package',
                       finished_at='2020-01-01T00:00:00+00:00')
            self.put(file,json.dumps(row).encode())

    def put(self,path,data):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
        path.chmod(0o600)
        stamp = self.now-40*gc.DAY
        os.utime(path,(stamp,stamp))

    def tick(self,days=0,apply=True):
        return gc.tick(self.base,self.backup,self.report,self.now+days*gc.DAY,apply)

    def test_preview_grace_and_one_per_run(self):
        self.assertEqual(len(self.tick(apply=False)['items']),2)
        self.assertFalse(self.report.exists())
        self.assertEqual(len(self.tick()['pending']),2)
        self.assertFalse(self.tick(6)['removed'])
        self.assertEqual(len(self.tick(7)['removed']),1)
        self.assertFalse(self.tick(7.99)['removed'])
        self.assertEqual(len(self.tick(8)['history']),2)
        self.assertFalse(self.iso.exists())
        self.assertFalse(self.ki2.exists())
        self.assertEqual(self.mirror.read_bytes(),self.iso.name.encode())
        self.assertTrue(self.meta.exists())

    def test_success_and_pins(self):
        self.tick()
        self.put(self.meta,json.dumps(dict(gc.read(self.meta),status='succeeded')).encode())
        self.plan['pins']=[self.ki2.parents[2].name]
        self.assertFalse(self.tick(8)['pending'])
        self.assertTrue(self.iso.exists() and self.ki2.exists())

    def test_changed_backup_and_missing_backup(self):
        self.tick()
        self.put(self.mirror,b'bad')
        (self.backup/self.ki2.relative_to(self.base)).unlink()
        self.assertFalse(self.tick(8)['pending'])

    def test_active_and_incomplete(self):
        self.plan['active']=['job']
        with self.assertRaises(ValueError):
            self.tick()
        self.plan['active']=[]
        self.put(self.report,b'{"intent": "pending"}')
        with self.assertRaises(ValueError):
            self.tick()

    def test_register_after_preview(self):
        self.tick()
        self.index['items'].append(dict(file=self.iso.name))
        self.put(self.base/'auth/state/release-signing.sqlite3',b'SQLite format 3\x00'+gc.sha(self.ki2).encode())
        self.assertFalse(self.tick(9)['pending'])

    def test_disabled_resets_grace(self):
        self.tick()
        self.plan['enabled'] = False
        self.assertFalse(self.tick(8)['pending'])
        self.plan['enabled'] = True
        self.assertFalse(self.tick(9)['removed'])
        self.assertTrue(self.iso.exists() and self.ki2.exists())

    def test_incomplete_references_block_removal(self):
        self.tick()
        for path in ('release-store/catalog.last-good.json', 'release-store/catalog.json',
                     'auth/state/release-signing.sqlite3', 'release-store/snapshots/v1/manifest.json'):
            file = self.base/path
            saved = file.read_bytes()
            self.put(file, b'{}')
            with self.assertRaises(ValueError):
                self.tick(8)
            self.put(file, saved)
        self.assertTrue(self.iso.exists() and self.ki2.exists())

    def test_links(self):
        os.link(self.iso,self.iso.parent/'alias')
        self.ki2.unlink()
        self.ki2.symlink_to(self.iso)
        self.assertFalse(self.tick()['pending'])

    def test_legacy_cloud_mount_is_never_a_candidate(self):
        cloud = self.release/'jobs'/('c'*32)
        self.put(cloud/'cloud-manifest.json',json.dumps({'file':self.iso.name}).encode())
        self.put(cloud/'cloud-artifact/kiki-image.iso',b'protected')
        self.assertEqual(len(self.tick()['pending']),1)
        self.tick(8)
        self.assertTrue(self.iso.exists() and (cloud/'cloud-artifact/kiki-image.iso').exists())
        self.put(cloud/'unexpected', b'')
        with self.assertRaises(ValueError):
            self.tick(9)
