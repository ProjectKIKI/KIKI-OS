import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import ki2storage as st
import test_ki2ci_console as console
from test_ki2storage import populate


@unittest.skipUnless(os.name=='posix' and Path('/dev/shm').is_dir(),'Linux only')
class StorageIntegration(unittest.TestCase):
    listen=console.ConsoleTests.listen
    request=console.ConsoleTests.request

    def setUp(self):
        console.ConsoleTests.setUp(self)
        self.manager=self.builder.retention
        self.root=self.manager.root
        target=tempfile.TemporaryDirectory(dir='/dev/shm')
        self.addCleanup(target.cleanup)
        self.dest=Path(target.name)
        self.cfg=self.root/'scope.json'
        self.ledger=self.root/'locks'
        self.ledger.mkdir(mode=0o700)
        (self.dest/'.ki2-volume').write_text('fixture')
        self.config=dict(volume_id='fixture',components={'jobs':str(self.builder.store.jobs_dir)})
        st.save(self.cfg,self.config)
        self.cfg.chmod(0o600)
        env=patch.dict(os.environ,KIKI_SPACE_LEDGER=str(self.ledger),KIKI_BACKUP_ROOT=str(self.dest),
                       KIKI_WEB_BACKUP_CONFIG=str(self.cfg),KIKI_REQUIRE_LEDGER='1')
        env.start()
        self.addCleanup(env.stop)
        self.job=populate(self.builder.store,time.time())
        self.token,self.session=self.store.new_session('admin')

    def submit(self,action='backup',token=None):
        page=self.request('/operations/storage')[1]
        if token is None:
            token=re.search('name="action" value="'+action+'".*?name="token" value="([^"]+)"',page).group(1)
        return self.request('/operations/storage',dict(action=action,token=token,confirm='yes',
                            _csrf=self.session['csrf']))[0]

    def wait(self):
        self.manager.drill_thread.join(10)
        self.assertFalse(self.manager.drilling)

    def test_web(self):
        for role in ('viewer','operator'):
            pw=self.store.create_user('admin',role,role)
            self.store.change_password(role,pw,'t'*20+'123456')
            self.token,self.session=self.store.new_session(role)
            self.assertEqual(self.submit(token=st.backup_plan(self.root)[1]),403)
        self.token,self.session=self.store.new_session('admin')
        self.assertEqual(self.submit(token='invalid'),400)
        self.assertEqual(self.submit(),303)
        self.wait()
        path,expected=st.archive_info(self.root)
        self.assertEqual(st.ops.sha(path),expected)
        self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertFalse(st.read(self.manager.state/'verified.json')['full_restore_verified'])
        self.assertEqual(self.submit('drill'),303)
        self.wait()
        self.assertIn('통과',st.read(self.manager.state/'history.json')[0]['action'])
        self.assertIn('세션 폐기 0건',st.read(self.manager.state/'history.json')[0]['action'])
        path.write_bytes(b'invalid test archive')
        self.assertEqual(self.submit('drill'),303)
        self.wait()
        self.assertIn('실패',st.read(self.manager.state/'history.json')[0]['action'])
        self.assertTrue((self.job/'work/cache').exists())

    def test_policy_permissions(self):
        self.cfg.chmod(0o666)
        with self.assertRaises(ValueError):
            st.backup_plan(self.root)

    def test_limits(self):
        self.config['max_total_bytes']=1
        st.save(self.cfg,self.config)
        self.cfg.chmod(0o600)
        self.assertEqual(self.submit(),303)
        self.wait()
        self.assertFalse(list(self.dest.glob('*.tar.gz')))
        self.assertEqual(st.read(self.manager.state/'web-backup.json')['status'],'failed')
        self.assertFalse((self.manager.state/'verified.json').exists())

    def test_paths(self):
        with patch.dict(os.environ,KIKI_BACKUP_ROOT=str(self.root)):
            self.assertIn('같은',st.destination(self.root)[1])
        with patch.dict(os.environ,KIKI_BACKUP_ROOT=''):
            self.assertIn('미설정',st.destination(self.root)[1])
        (self.dest/'.ki2-volume').write_text('other')
        with self.assertRaises(ValueError):
            st.backup_plan(self.root)
        with patch.dict(os.environ,KIKI_SPACE_LEDGER=''):
            with self.assertRaises(ValueError):
                st.preflight(('test',[('a',self.root,1)],0))

    def test_worker(self):
        code="""import ki2storage as s
from pathlib import Path
with s.capacity(('test',[('release',Path('/tmp'),1024)],0)):
 print('ready',flush=True)
 input()
"""
        with subprocess.Popen([sys.executable,'-c',code],stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True) as proc:
            try:
                self.assertEqual(proc.stdout.readline().strip(),'ready')
                request=('test',[('build',self.root,1)],0)
                self.assertEqual(st.preflight(request)['disks'][0]['other'],1024)
                with self.assertRaises(ValueError):
                    with st.worker_gate(True): pass
                self.assertEqual(self.submit(),303)
                self.wait()
                self.assertFalse(list(self.dest.glob('*.tar.gz')))
            finally:
                proc.communicate('\n',timeout=5)
        self.assertEqual(st.preflight(request)['disks'][0]['other'],0)
        with st.worker_gate(True):
            with self.assertRaises(ValueError):
                st.preflight(request)
