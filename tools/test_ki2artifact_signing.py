import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest

import ki2artifact_signing as artifacts
import ki2ci_stable as stable
from ki2ci_signing import SigningStore
from test_ki2ci_stable import StableTests


class ArtifactRequests(unittest.TestCase):
    def setUp(self):
        self.fixture = StableTests('test_cumulative_scope_and_state')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.store = self.fixture.store
        self.index = (self.fixture.candidate/stable.INDEX).read_bytes()
        self.meta = (self.fixture.candidate/'metadata.payload').read_bytes()
        self.iso = self.fixture.root/'test.iso'
        self.iso.write_bytes(b'example ISO')
        self.sums = (stable.sha(self.iso.read_bytes())+'  test.iso\n').encode()
        self.sbom = stable.canonical(dict(spdxVersion='SPDX-2.3', SPDXID='SPDXRef-DOCUMENT',
            documentNamespace='https://example.invalid/'+stable.sha(self.index),
            packages=[dict(name=n, versionInfo=r['version']+'-'+r['release'],
                checksums=[dict(algorithm='SHA256', checksumValue=r['sha256'])])
                for n,r in stable.packages(self.index).items()]))
        self.targets = [
            ('ki2-metadata','metadata.payload',self.meta,{stable.INDEX:self.index}),
            ('iso-checksums','SHA256SUMS',self.sums,{'test.iso':self.iso}),
            ('spdx-sbom','test.spdx.json',self.sbom,{stable.INDEX:self.index})]

    def create(self, targets=None):
        return self.store.create_artifact_request(release='v1.3-test',commit='a'*40,
            key_id=self.fixture.key,purpose='release',targets=self.targets if targets is None else targets,
            actor='test')

    def test_combined_and_idempotent(self):
        old_manifest = self.store.export(self.fixture.rid)
        rid = self.create()
        self.assertEqual(rid,self.create(list(reversed(self.targets))))
        manifest, files = self.store.artifact_request(rid)
        self.assertEqual(len(stable.parse(manifest)['targets']),3)
        self.assertEqual(files['SHA256SUMS'],self.sums)
        self.assertEqual(self.store.export(self.fixture.rid),old_manifest)

    def test_reject_changed_iso(self):
        self.iso.write_bytes(b'wrong')
        with self.assertRaises(ValueError):
            self.create()

    def test_duplicate_and_mismatched_index(self):
        with self.assertRaises(ValueError):
            self.create(self.targets+[self.targets[0]])
        with self.assertRaises(ValueError):
            self.create([('ki2-metadata','metadata.payload',self.meta,{stable.INDEX:b'{}'})])

    def test_tamper_and_retire(self):
        rid=self.create()
        with sqlite3.connect(self.store.path) as db:
            db.execute('UPDATE artifact_signing_targets SET payload=? WHERE request_id=? AND name=?',
                       (b'changed',rid,'SHA256SUMS'))
        with self.assertRaises(ValueError):
            self.store.artifact_request(rid)
        self.store.change('retire',{'key':self.fixture.key},'admin')
        with self.assertRaises(ValueError):
            self.create()

    def test_wrong_sbom(self):
        changed=stable.parse(self.sbom)
        changed['packages'][0]['versionInfo']='wrong'
        with self.assertRaises(ValueError):
            self.create([('spdx-sbom','test.spdx.json',stable.canonical(changed),{stable.INDEX:self.index})])


    def test_agent_http_round_trip(self):
        import http.client
        import secrets
        import threading
        from urllib.parse import urlencode
        import ki2ci_auth as auth
        from ki2ci_signing import openssl
        from ki2sign_agent import artifact_agent

        rid = self.create()
        root = self.fixture.root
        manifest, _ = self.store.artifact_request(rid)
        expected = stable.sha(manifest)
        encrypted = root/'encrypted.pem'
        openssl('pkcs8','-topk8','-in',str(self.fixture.private),'-out',str(encrypted),'-passout','pass:fixture')
        accounts = auth.AuthStore(root)
        accounts.bootstrap()
        accounts.setup((root/'setup-code').read_text().strip(),'admin',secrets.token_urlsafe(30))
        origin = 'http://localhost:18090'
        handler = auth.make_handler(accounts,'http://127.0.0.1:1',[origin],stable_channel=self.store.channel)
        handler.log_message = lambda *args: None
        with auth.AuthHTTPServer(('127.0.0.1',0),handler) as server:
            origin = f'http://localhost:{server.server_port}'
            handler = auth.make_handler(accounts,'http://127.0.0.1:1',[origin],stable_channel=self.store.channel)
            handler.log_message = lambda *args: None
            server.RequestHandlerClass = handler
            threading.Thread(target=server.serve_forever,daemon=True).start()
            try:
                def send(path, **form):
                    with_headers = {'Origin':origin,'Host':origin.removeprefix('http://'),'Cookie':auth.COOKIE+'='+token,
                                    'Content-Type':'application/x-www-form-urlencoded'}
                    conn = http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
                    try:
                        conn.request('POST' if form else 'GET',path,urlencode(form) if form else None,with_headers)
                        response = conn.getresponse()
                        return response.status,response.read()
                    finally:
                        conn.close()
                route = '/release-signing/artifacts/'+rid+'/agent.json'
                password = accounts.create_user('admin','ops','operator')
                accounts.change_password('ops',password,secrets.token_urlsafe(30))
                token, session = accounts.new_session('ops')
                self.assertEqual(send(route)[0],403)
                token, session = accounts.new_session('admin')
                status, blob = send(route)
                self.assertEqual(status,200)
                path = root/'agent.json'
                path.write_bytes(blob)
                der = self.store.channel.der
                with self.assertRaises(ValueError):
                    artifact_agent(path,der,'0'*64)
                artifact_agent(path,der,expected)
                approval = '/release-signing/artifact-approve'
                fields = dict(_csrf=session['csrf'],request=rid,manifest_sha256=expected,confirm='yes')
                self.assertEqual(send(approval,**fields)[0],400)
                result = artifact_agent(path,der,expected,encrypted,lambda _:rid[-8:],lambda _:'fixture')
                result_text = result.read_text()
                if os.environ.get('KIKI_SIGN_BROWSER_EVIDENCE'):
                    import subprocess
                    browser_data = dict(root=str(root),url=f'http://localhost:{server.server_port}',
                        cookie=auth.COOKIE,token=token,rid=rid,result=result_text,
                        edge=r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
                        evidence=os.environ['KIKI_SIGN_BROWSER_EVIDENCE'])
                    subprocess.run(['node',str(Path(__file__).with_name('test_ki2sign_browser.cjs'))],
                                   input=json.dumps(browser_data),text=True,check=True,timeout=40)
                    return
                endpoint = '/release-signing/artifact-verify'
                self.assertEqual(send(endpoint,request=rid,result=result_text)[0],403)
                tampered = json.loads(result_text)
                tampered['targets']['SHA256SUMS'] = tampered['signature']
                self.assertEqual(send(endpoint,_csrf=session['csrf'],request=rid,result=json.dumps(tampered))[0],400)
                self.assertEqual(send(endpoint,_csrf=session['csrf'],request=rid,result=result_text)[0],303)
                self.assertEqual(send(endpoint,_csrf=session['csrf'],request=rid,result=result_text)[0],400)
                status, page = send('/release-signing')
                self.assertEqual(status,200)
                self.assertIn('검증 완료'.encode(),page)
                self.assertIn(rid.encode(),page)
                self.assertEqual(send(approval,**dict(fields,manifest_sha256='0'*64))[0],400)
                self.assertEqual(send(approval,**fields)[0],303)
                self.assertEqual(send(approval,**fields)[0],400)
                self.assertIn('승인 완료'.encode(),send('/release-signing')[1])
            finally:
                server.shutdown()


    def test_separate_signer_tls_and_retry(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import ssl
        import threading
        import ki2sign_service
        from ki2ci_signing import openssl

        rid = self.create()
        manifest, _ = self.store.artifact_request(rid)
        expected = stable.sha(manifest)
        root = self.fixture.root
        cert, tls_key = root/'tls.crt', root/'tls.key'
        openssl('req','-x509','-newkey','ed25519','-nodes','-days','1','-subj','/CN=localhost',
                '-addext','subjectAltName=DNS:localhost','-keyout',str(tls_key),'-out',str(cert))
        fixture = self.fixture
        seen = []

        class Signer(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_POST(self):
                seen.append(self.headers['Idempotency-Key'])
                data = self.rfile.read(int(self.headers['Content-Length']))
                _, signed_manifest, targets = artifacts.inspect_bundle(data,fixture.store.channel.der,expected)
                if len(seen) == 1:
                    self.send_error(503)
                    return
                payload = stable.canonical(dict(schema='kiki-artifact-signing-result-v1',
                    request=rid,manifest_sha256=expected,signature=fixture.sign(signed_manifest),
                    targets={n:fixture.sign(b) for n,b in targets.items()}))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(payload)

        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(cert,tls_key)
        context.load_verify_locations(cafile=str(cert))
        context.verify_mode=ssl.CERT_REQUIRED
        with HTTPServer(('127.0.0.1',0),Signer) as server:
            server.socket = context.wrap_socket(server.socket,server_side=True)
            threading.Thread(target=server.serve_forever,daemon=True).start()
            configuration = dict(url=f'https://localhost:{server.server_port}/sign',
                                 ca=str(cert),certificate=str(cert),key=str(tls_key))
            try:
                with self.assertRaises(ValueError):
                    ki2sign_service.dispatch(self.store,rid,'0'*64,'test',configuration)
                self.assertEqual(seen,[])
                with self.assertRaises(ValueError):
                    ki2sign_service.dispatch(self.store,rid,expected,'test',configuration)
                ki2sign_service.dispatch(self.store,rid,expected,'test',configuration)
                self.assertEqual(seen,[rid,rid])
                with sqlite3.connect(self.store.path) as db:
                    self.assertEqual(db.execute('SELECT action FROM signing_history WHERE subject=? ORDER BY rowid DESC',(rid,)).fetchone()[0],
                                     'artifact-service-verify')
            finally:
                server.shutdown()

