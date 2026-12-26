"""Isolated HTTP and real package transaction tests; no remote build or deployment."""
import json
from pathlib import Path
import secrets
import shutil
import tempfile
import time
import unittest
from unittest.mock import patch

import ki2ci as ci
import ki2ci_auth as auth
import ki2pipeline as flow
import ki2ci_stable as stable
import ki2release as release
import ki2validation
import test_ki2ci_console as console
from test_ki2ctl import write_ki2_package


class LocalGit:
    def record(self, commit):
        assert commit == 'f'*40

    def export(self, commit, root):
        repo = ci.default_repo_root()
        (root/'tools').mkdir(parents=True)
        shutil.copyfile(repo/'tools/ki2build.py',root/'tools/ki2build.py')
        (root/'distro/recipes').mkdir(parents=True)
        (root/'distro/recipes/demo.toml').write_text('''[[recipe]]
name = "demo"
version = "2"
release = 1
summary = "Local fixture"
tier = "base"
license = "MIT"
architectures = ["x86_64"]
[recipe.source]
type = "local"
path = "distro/sources/demo"
[recipe.dependencies]
build = []
runtime = []
[recipe.build]
system = "copy"
''')
        p = root/'distro/sources/demo/usr/share/demo'
        p.parent.mkdir(parents=True)
        p.write_text('next')
        return dict(kind='git',commit=commit,branch='v1.x')


class PipelineTests(unittest.TestCase):
    listen = console.ConsoleTests.listen
    request = console.ConsoleTests.request

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)
        self.lib = release.Library(root/'store',root/'backend',root/'base',root/'sources',root/'native')
        self.lib.legacy_backend = self.lib.backend
        ctl = Path('distro/sources/ki2ctl/usr/bin/ki2ctl')
        (self.lib.backend/ctl.parent).mkdir(parents=True)
        shutil.copyfile(ci.default_repo_root()/ctl,self.lib.backend/ctl)
        self.package = root/'demo-1-1.x86_64.ki2'
        self.snapshot('base',self.package,'1')
        self.snapshot('candidate',root/'demo-2-1.x86_64.ki2','2')
        d = self.lib.root/'snapshots/base/repo'
        raw = (d/stable.INDEX).read_bytes()
        self.public = stable.Snapshot(raw,b'',stable.packages(raw),flow.sha(d/stable.META))

    def snapshot(self, name, path, version):
        write_ki2_package(path,name='demo',dependencies=[],version=version,files={'rootfs/usr/share/demo':version.encode()})
        digest = flow.sha(path)
        self.lib.add_binary(path,digest,'test')
        self.lib.snapshot(name,{'demo':digest},'fixture')

    def setup_http(self):
        config=ci.CiConfig(ci.default_repo_root(),self.lib.backend/'build/ki2ci','x86_64',1,'fixture',self.root/'pub')
        self.builder=ci.BuildServer(config)
        self.builder.git=LocalGit()
        self.addCleanup(self.builder.close)
        self.build_url=self.listen(ci.make_handler(self.builder))
        url=self.listen(release.make_handler(self.lib))
        self.store=auth.AuthStore(self.root/'auth')
        self.store.bootstrap()
        self.store.setup((self.store.root/'setup-code').read_text().strip(),'admin',secrets.token_urlsafe(30))
        self.token,self.session=self.store.new_session('admin')
        self.origin='http://localhost:18090'
        self.url=self.listen(auth.make_handler(self.store,self.build_url,[self.origin],release_upstream=url),auth.AuthHTTPServer)

    def test_web_queue_real_ki2(self):
        self.setup_http()
        path='/releases/pipeline'
        data=dict(mode='build',base='base',commit='f'*40,packages='demo')
        self.assertEqual(self.request(path,data)[0],403)
        self.assertEqual(self.request(path,dict(data,_csrf=self.session['csrf']))[0],303)
        job=self.lib.jobs()[0]
        enqueue=flow.enqueue
        with patch.object(flow,'enqueue',lambda n,c: enqueue(n,c,int(self.build_url.split(':')[-1]))):
            self.assertIsNone(flow.execute(self.lib,job))
        self.builder.queue.join()
        directory=self.builder.store.jobs_dir/job['builds']['demo']
        self.assertEqual(flow.read(directory/'metadata.json')['status'],'succeeded',(directory/'log.txt').read_text()[-1000:])
        self.lib.sync_completed_jobs()
        self.assertNotIn(job['builds']['demo'],self.lib.catalog['imported_jobs'])
        result=flow.execute(self.lib,job)
        self.lib.update(job,result=result,status='succeeded')
        self.assertEqual(result['artifacts']['demo']['commit'],data['commit'])
        self.assertNotEqual(result['snapshot'],'base')
        html=self.request('/releases/validation')
        self.assertEqual(html[0],200)
        self.assertIn('경로별 검증표',html[1])
        self.assertIn(self.session['csrf'],html[1])
        self.assertIn('빌드·실패 로그',self.request('/iso-build/jobs/'+job['id'])[1])
        self.assertEqual(json.loads(self.request('/api/releases/validation')[1])['pipelines'][0]['status'],'succeeded')
        pw=self.store.create_user('admin','guest','viewer')
        self.store.change_password('guest',pw,secrets.token_urlsafe(30))
        self.token,session=self.store.new_session('guest')
        self.assertEqual(self.request(path,dict(data,_csrf=session['csrf']))[0],403)
        (directory/'build-inputs.json').write_text('{}')
        with self.assertRaises(ValueError):
            flow.output(self.lib,job['builds']['demo'],'demo',data['commit'])

    def upgrade(self):
        return self.lib.submit('pipeline',dict(base='candidate',mode='upgrade',packages='demo'))

    def test_direct_upgrade_and_drift(self):
        job=self.upgrade()
        def download(row,target):
            shutil.copyfile(self.package,target)
        result=flow.regression(self.lib,job,lambda:self.public,download)
        self.assertNotEqual(result['before'],result['after'])
        self.assertEqual(result['transitions'],{'demo':['1-1','2-1']})
        changed=stable.Snapshot(self.public.raw,b'',self.public.rows,'a'*64)
        sequence=iter([self.public,changed])
        with self.assertRaisesRegex(ValueError,'기준선 변경'):
            flow.regression(self.lib,job,lambda:next(sequence),download)
        self.assertFalse(list((self.lib.root/'tmp').iterdir()))

    def test_fail_closed(self):
        job=self.upgrade()
        with self.assertRaisesRegex(ValueError,'SHA'):
            flow.regression(self.lib,job,lambda:self.public,lambda r,p:p.write_bytes(b'damaged'))
        job=self.lib.submit('pipeline',dict(base='base',mode='upgrade',packages='demo'))
        with self.assertRaisesRegex(ValueError,'직접 업그레이드 불가'):
            flow.regression(self.lib,job,lambda:self.public)
        (self.lib.root/'snapshots/base/manifest.json').write_text('{}')
        with self.assertRaisesRegex(ValueError,'명세'):
            flow.pinned(self.lib,job['values'])

    def test_isolation_and_failed_iso(self):
        with self.assertRaises(ValueError):
            flow.plan(self.lib,dict(mode='full',packages='linux-kubernetes',commit='a'*40,base='base'))
        v=flow.plan(self.lib,dict(mode='kubernetes',base='base',commit='a'*40))
        self.assertNotIn('base',v)
        self.assertEqual(v['packages'],['linux-kubernetes'])
        kernel=self.root/'linux.ki2'
        write_ki2_package(kernel,name='linux',dependencies=[],files={'rootfs/boot/vmlinuz':b'fixture'})
        self.lib.add_binary(kernel,flow.sha(kernel),'test')
        self.lib.snapshot('iso-base',{'linux':flow.sha(kernel)},'fixture')
        job=self.lib.submit('pipeline',dict(mode='iso',base='iso-base'))
        self.assertIsNone(flow.execute(self.lib,job))
        child=self.lib.job(job['prepared']['iso_job'])
        self.assertEqual(child['values']['pipeline_id'],job['id'])
        self.lib.update(child,status='failed',error='<iso error>')
        with self.assertRaisesRegex(ValueError,'ISO 실패'):
            flow.execute(self.lib,job)
        html=ki2validation.page(self.lib,release.render).decode()
        self.assertIn('&lt;iso error&gt;',html)
        self.assertNotIn('<iso error>',html)

    def test_no_inferred_pass(self):
        checks=flow.route_status(dict(offline_apply_succeeded=True,ssh_connected=False))
        self.assertEqual(checks['offline'],'통과')
        self.assertEqual(checks['ssh'],'실패')
        self.assertEqual(checks['upgrade'],'미검증')
        self.assertEqual(checks['boot'],'미검증')
        self.assertEqual(checks['firewalld'],'미검증')

    def test_live_worker_failure_log_and_recovery(self):
        from ki2ci_signing import SigningStore, openssl
        from ki2sign_agent import artifact_agent
        self.setup_http()
        signing = SigningStore(self.store.root)
        pem = (self.lib.root/'snapshots'/'base'/'candidate.pub').read_text()
        key = signing.change('register', dict(label='pipeline-test', pem=pem), 'test')
        self.lib.artifact_signing = (signing,key)
        enqueue = flow.enqueue
        with patch.object(self.lib,'synchronize'), patch('ki2clouddeploy.start'), patch.object(
                flow,'enqueue',lambda n,c:enqueue(n,c,int(self.build_url.split(':')[-1]))):
            self.lib.start()
            try:
                for name, expected in [('missing','failed'),('demo','succeeded')]:
                    fields=dict(mode='build',base='base',commit='f'*40,packages=name,_csrf=self.session['csrf'])
                    self.assertEqual(self.request('/releases/pipeline',fields)[0],303)
                    job=self.lib.jobs()[0]
                    end=time.monotonic()+35
                    while job['status'] in ('pending','running') and time.monotonic()<end:
                        time.sleep(.2)
                        job=self.lib.job(job['id'])
                    self.assertEqual(job['status'],expected,job)
                    if expected=='succeeded':
                        end=time.monotonic()+12
                        while not job.get('signing_request') and time.monotonic()<end:
                            time.sleep(.1)
                            job=self.lib.job(job['id'])
                        request=job['signing_request']
                        self.assertEqual(request['status'],'created',request)
                        _,targets=signing.artifact_request(request['id'])
                        self.assertEqual(set(targets),{'metadata.payload','packages.spdx.json'})
                        rid = request['id']
                        status, blob = self.request('/release-signing/artifacts/'+rid+'/agent.json')
                        self.assertEqual(status,200)
                        bundle = self.root/'worker-agent.json'
                        bundle.write_text(blob,encoding='utf-8')
                        manifest,_ = signing.artifact_request(rid)
                        digest = stable.sha(manifest)
                        encrypted = self.root/'worker-test-encrypted.pem'
                        openssl('pkcs8','-topk8','-in',
                                str(self.lib.root/'private'/'candidate.ed25519'),'-out',str(encrypted),
                                '-passout','pass:fixture')
                        result = artifact_agent(bundle, openssl('pkey','-pubin','-outform','DER',payload=pem.encode()),
                                                digest,encrypted,lambda _:rid[-8:],lambda _:'fixture')
                        fields = dict(request=rid,_csrf=self.session['csrf'])
                        self.assertEqual(self.request('/release-signing/artifact-verify',
                            dict(fields,result=result.read_text()))[0],303)
                        self.assertEqual(self.request('/release-signing/artifact-approve',
                            dict(fields,manifest_sha256=digest,confirm='yes'))[0],303)
                        self.assertIn('승인 완료',self.request('/release-signing')[1])
                    if expected=='failed':
                        self.assertNotIn('signing_request',job)
                        log=(self.lib.root/'jobs'/job['id']/'log.txt').read_text()
                        self.assertIn('[실패]',log)
                        self.assertIn('실패 로그',self.request('/releases/validation')[1])
            finally:
                self.lib.stop.set()

    def test_full_pipeline_pins_kernel_and_iso(self):
        job=self.lib.submit('pipeline',dict(mode='full',base='base',packages='demo',commit='f'*40))
        kernel=self.root/'linux.ki2'
        write_ki2_package(kernel,name='linux',dependencies=[],files={'rootfs/boot/vmlinuz':b'fixture'})
        packages={'linux':kernel,'demo':self.root/'demo-2-1.x86_64.ki2'}
        def built(lib,child,name,commit):
            path=packages[name]
            return path,lib.repo.read_package_manifest(path),dict(sha256=flow.sha(path),commit=commit)
        with patch.object(flow,'enqueue',side_effect=['ki2','kernel']),patch.object(flow,'output',built):
            for _ in range(3):
                self.assertIsNone(flow.execute(self.lib,job))
        child=self.lib.job(job['prepared']['iso_job'])
        snap=child['values']['snapshot']
        self.assertEqual(flow.read(self.lib.root/'snapshots'/snap/'manifest.json')['packages'],
                         {n:flow.sha(p) for n,p in packages.items()})
        path=self.lib.root/'jobs'/child['id']/'fixture.iso'
        xorriso = shutil.which('xorriso')
        if xorriso is None:
            self.skipTest('xorriso required for the ISO signing fixture')
        import subprocess
        media = self.root/'fixture-media'
        media.mkdir()
        (media/'README').write_text('Signing workflow test media')
        subprocess.run([xorriso,'-as','mkisofs','-quiet','-o',str(path),str(media)],
                       check=True,capture_output=True)
        self.lib.update(child,status='succeeded',result=dict(file=path.name,sha256=flow.sha(path),
                        snapshot_manifest_sha256=job['prepared']['manifest_sha256']))
        result=flow.execute(self.lib,job)
        self.assertEqual(result['iso_sha256'],flow.sha(path))
        from ki2ci_signing import SigningStore, openssl
        from ki2sign_agent import artifact_agent
        from ki2artifact_signing import bundle
        from ki2pipeline_signing import reconcile
        self.setup_http()
        signing=SigningStore(self.store.root)
        pem=(self.lib.root/'snapshots'/snap/'candidate.pub').read_text()
        key=signing.change('register',dict(label='full-fixture',pem=pem),'test')
        child_path=self.lib.root/'jobs'/child['id']/'job.json'
        self.assertTrue(child_path.is_file())
        self.lib.update(job,status='succeeded',result=dict(result,auto_signing=key))
        reconcile(self.lib,job,signing,key)
        request=job['signing_request']
        self.assertEqual(request['status'],'created',request)
        rid=request['id']
        manifest,targets=signing.artifact_request(rid)
        self.assertEqual(targets['SHA256SUMS'],(flow.sha(path)+'  '+path.name+'\n').encode())
        self.assertEqual(set(targets),{'metadata.payload','packages.spdx.json','SHA256SUMS'})
        status,raw=self.request('/release-signing/artifacts/'+rid+'/agent.json')
        self.assertEqual(status,200)
        self.assertEqual(raw.encode(),bundle(signing,rid))
        handoff=self.root/'full-agent.json'
        handoff.write_bytes(raw.encode())
        encrypted=self.root/'full-encrypted.pem'
        openssl('pkcs8','-topk8','-in',str(self.lib.root/'private'/'candidate.ed25519'),
                '-out',str(encrypted),'-passout','pass:fixture')
        digest=stable.sha(manifest)
        der=openssl('pkey','-pubin','-outform','DER',payload=pem.encode())
        signed=artifact_agent(handoff,der,digest,encrypted,lambda _:rid[-8:],lambda _:'fixture')
        fields=dict(request=rid,_csrf=self.session['csrf'])
        self.assertEqual(self.request('/release-signing/artifact-verify',dict(fields,result=signed.read_text()))[0],303)
        self.assertEqual(self.request('/release-signing/artifact-approve',
                         dict(fields,manifest_sha256=digest,confirm='yes'))[0],303)
        path.write_bytes(b'changed')
        with self.assertRaises(ValueError):
            flow.execute(self.lib,job)
        with self.assertRaises(ValueError):
            self.lib.snapshot('mixed',{'linux-kubernetes':flow.sha(kernel)},'invalid')
