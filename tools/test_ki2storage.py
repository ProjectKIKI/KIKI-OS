"""Only disposable job directories and archives. No network outside loopback."""
import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import ki2ci as ci
import ki2storage as storage
import test_ki2ci_console as console


def populate(store, now):
    for i in range(11):
        key=f'20261201-010101-{1000+i}'
        folder=store.jobs_dir/key
        folder.mkdir()
        storage.save(folder/'metadata.json',dict(id=key,status='succeeded',pipeline='package',
                     created_at='2026-01-01T00:00:00+00:00',
                     finished_at=storage.datetime.fromtimestamp(now-10*storage.DAY+i,storage.timezone.utc).isoformat()))
        (folder/'work').mkdir()
        (folder/'work/cache').write_bytes(b'temp')
    return store.jobs_dir/'20261201-010101-1000'


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.now=time.time()
        self.store=ci.JobStore(self.root)
        self.manager=storage.Retention(self.store,lambda:self.now)
        self.addCleanup(self.manager.stop.set)
        self.old=populate(self.store,self.now)
        self.work=self.old/'work'

    def change(self,action,plan=None):
        plan=plan or self.manager.preview()
        self.manager.change(action,dict(token=plan['token'],job=self.old.name,confirm='yes'),'admin')

    def test_same_disk_aggregate_and_separate_volume(self):
        rows=[('a',self.root,60),('b',self.old,50)]
        with patch.object(shutil,'disk_usage',return_value=SimpleNamespace(free=120,total=500)):
            report=storage.evaluate(('demo',rows,20))
            self.assertEqual(report['disks'][0]['shortfall'],10)
            with self.assertRaisesRegex(ValueError,'부족'):
                storage.preflight(('demo',rows,20))
            with patch.object(storage,'existing',side_effect=[
                    SimpleNamespace(drive=str(k),stat=lambda k=k:SimpleNamespace(st_dev=k)) for k in (1,2)]):
                self.assertEqual(len(storage.preflight(('demo',rows,20))['disks']),2)

    @unittest.skipUnless(os.name=='posix','POSIX workers')
    def test_concurrent_ledger_and_release(self):
        request=('test',[('builder',self.root,70)],10)
        with patch.dict(os.environ,KIKI_SPACE_LEDGER=str(self.root)),patch.object(
                shutil,'disk_usage',return_value=SimpleNamespace(free=100,total=500)):
            with storage.capacity(request):
                with self.assertRaisesRegex(ValueError,'부족'):
                    storage.preflight(request)
            self.assertTrue(storage.preflight(request)['ok'])

    def test_preview_is_read_only_and_stale_cannot_execute(self):
        before=self.manager.preview()
        self.assertEqual(len(before['protected']),10)
        self.assertEqual(len(before['items']),1)
        self.assertFalse(self.manager.state.exists())
        (self.work/'cache').write_bytes(b'other')
        with self.assertRaises(ValueError):
            self.change('isolate',before)
        self.assertTrue(self.work.exists())

    def test_protected_and_active(self):
        self.change('pin')
        self.assertFalse(self.manager.preview()['items'])
        self.change('unpin')
        for status in ['pending','running']:
            j=self.store.create('smoke')
            j.update(status=status)
            self.store.write(j)
            with self.assertRaises(ValueError):
                self.change('isolate')
            j.update(status='failed',finished_at=ci.now())
            self.store.write(j)
        (self.root/'maintenance.json').write_text('{}')
        with self.assertRaises(ValueError):
            self.change('isolate')
        self.assertTrue(self.work.exists())

    def test_link_and_protected_payload(self):
        for name in ('image.iso','package.ki2','recovery','stable','.keep','backup.xfsdump'):
            p=self.work/name
            p.write_text('preserve')
            self.assertFalse(self.manager.preview()['items'])
            p.unlink()
        if os.name=='posix':
            (self.work/'link').symlink_to(self.root)
            self.assertFalse(self.manager.preview()['items'])

    def test_quarantine_restore(self):
        self.change('isolate')
        self.assertFalse(self.work.exists())
        self.assertEqual(self.manager.preview()['items'][0]['action'],'held')
        with self.assertRaises(ValueError):
            self.change('purge')
        self.change('restore')
        self.assertEqual((self.work/'cache').read_bytes(),b'temp')
        self.assertFalse(self.manager.preview()['items'])

    @unittest.skipUnless(shutil.rmtree.avoids_symlink_attacks,'safe deletion required')
    def test_automatic_expiry_does_not_touch_artifacts(self):
        for name in ['stable.iso','recovery.ki2','log.txt']:
            (self.old/name).write_bytes(b'keep')
        self.manager.tick()
        self.assertTrue(self.work.exists())
        self.change('enable')
        self.manager.tick()
        self.assertTrue(self.manager.preview()['pending'])
        self.now+=storage.DAY+1
        self.manager.tick()
        self.assertFalse(self.work.exists())
        self.now+=7*storage.DAY+1
        self.manager.tick()
        self.assertTrue((self.old/'.ki2-retired/work').is_dir())
        self.now+=storage.DAY+1
        self.manager.tick()
        self.assertFalse((self.old/'.ki2-retired').exists())
        for name in ['stable.iso','recovery.ki2','log.txt']:
            self.assertEqual((self.old/name).read_bytes(),b'keep')
        self.change('disable')

    def test_policy_and_iso_size_budget(self):
        storage.save(self.root/'storage-policy.json',{'reserve_gib':2,'peak_gib':{'kernel':20}})
        self.assertEqual(storage.budget(self.root,'kernel'),(20*storage.GIB,2*storage.GIB))
        storage.save(self.root/'snapshots/base/manifest.json',dict(packages={'demo':'h'}))
        lib=SimpleNamespace(root=self.root,catalog={'binaries':{'h':{'size':2*storage.GIB}}})
        for kind,fields in [('pipeline',dict(base='base',mode='full')),('iso',dict(snapshot='base'))]:
            request=storage.release_request(lib,kind,fields)
            self.assertEqual(request[1][0][2],12*storage.GIB)
            with patch.object(shutil,'disk_usage',return_value=SimpleNamespace(free=13*storage.GIB,total=80*storage.GIB)):
                with self.assertRaisesRegex(ValueError,'부족'):
                    storage.preflight(request)

    def test_stable_and_expiry_recheck(self):
        metadata=storage.read(self.old/'metadata.json')
        self.store.write(dict(metadata,stable=True))
        self.assertFalse(self.manager.preview()['items'])
        self.store.write(metadata)
        self.change('isolate')
        self.now+=8*storage.DAY
        before=self.manager.preview()
        self.assertEqual(before['items'][0]['action'],'purge')
        artifact=self.old/'.ki2-retired/work/recovery.iso'
        artifact.write_bytes(b'preserve')
        with self.assertRaises(ValueError):
            self.change('purge',before)
        self.assertEqual(artifact.read_bytes(),b'preserve')

    def test_recheck_at_worker_start(self):
        cfg=ci.CiConfig(ci.default_repo_root(),self.root,'x86_64',1,'fixture',self.root/'out')
        job=self.store.create('smoke')
        with patch.object(shutil,'disk_usage',return_value=SimpleNamespace(free=10,total=500)),patch.object(ci,'run_step') as step:
            ci.run_job(cfg,self.store,job['id'])
            step.assert_not_called()
        self.assertEqual(self.store.read(job['id'])['status'],'failed')
        self.assertIn('부족',self.store.log_path(job['id']).read_text(encoding='utf-8'))


class StorageHTTPTests(unittest.TestCase):
    listen=console.ConsoleTests.listen
    setUp=console.ConsoleTests.setUp
    request=console.ConsoleTests.request

    def test_gateway_permissions_and_restore(self):
        folder=populate(self.builder.store,time.time())
        self.token,session=self.store.new_session('admin')
        for path in ['/operations','/api/storage','/api/releases/storage','/operations/storage']:
            status,body=self.request(path)
            self.assertEqual(status,200,body[:300])
        url='/operations/storage'
        preview=lambda:json.loads(self.request('/api/storage/preview')[1])
        fields=dict(action='isolate',confirm='yes',job=folder.name,token=preview()['token'])
        self.assertEqual(self.request(url,fields)[0],403)
        for role in ('viewer','operator'):
            pw=self.store.create_user('admin',role,role)
            self.store.change_password(role,pw,secrets.token_urlsafe(30))
            self.token,session=self.store.new_session(role)
            self.assertEqual(self.request(url,dict(fields,_csrf=session['csrf']))[0],403)
            self.assertNotIn('name="action" value="isolate"',self.request(url)[1])
        self.token,session=self.store.new_session('admin')
        fields['_csrf']=session['csrf']
        self.assertEqual(self.request(url,fields)[0],303)
        self.assertEqual(self.request(url,fields)[0],400)
        fields.update(action='restore',token=preview()['token'])
        self.assertEqual(self.request(url,fields)[0],303)
        self.assertTrue((folder/'work/cache').exists())
        with patch.object(shutil,'disk_usage',return_value=SimpleNamespace(free=10,total=500)):
            self.assertEqual(self.request('/jobs',dict(_csrf=session['csrf'],pipeline='smoke'))[0],400)
        self.assertEqual(len(self.builder.store.list()),11)
