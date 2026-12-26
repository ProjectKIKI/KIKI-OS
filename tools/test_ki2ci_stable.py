"""Isolated stable-channel and authenticated HTTP tests. No public requests."""
import base64
import http.client
import json
import os
from pathlib import Path
import secrets
import shutil
import tempfile
import threading
import unittest
from urllib.parse import urlencode

import ki2ci_auth as auth
import ki2ci_stable as stable
from ki2ci_signing import SigningStore, openssl, public_key, render


class StableTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.private = self.root/'test.pem'
        openssl('genpkey', '-algorithm', 'ED25519', '-out', str(self.private))
        self.pem = openssl('pkey', '-in', str(self.private), '-pubout').decode()
        self.key, der = public_key(self.pem)
        self.store = SigningStore(self.root, stable.Channel(self.root, self.root, get=self.fetch, der=der))
        self.store.change('register', dict(label='test', pem=self.pem), 'admin')
        self.base, self.old, self.new = [self.tree(i) for i in (0, 3, 4)]
        self.remote = self.base
        self.candidate = self.root/'candidate'
        self.candidate.mkdir()
        idx = stable.read(self.new/'repo'/stable.INDEX)
        (self.candidate/stable.INDEX).write_bytes(idx)
        meta = stable.parse(stable.read(self.new/'repo'/stable.META))
        self.metadata_sig = meta['security']['signature']
        meta['security']['signature'] = None
        raw = stable.canonical(meta)
        (self.candidate/'metadata.payload').write_bytes(raw)
        self.request = dict(key=self.key, purpose='release', release='test-v1.3', commit='f'*40,
                            candidate='candidate', checksums=stable.sha(idx)+'  '+stable.INDEX+'\n'+
                            stable.sha(raw)+'  metadata.payload')
        self.rid = self.store.change('request', self.request, 'author')
        manifest = self.store.export(self.rid)
        self.value = json.loads(manifest)
        self.fields = dict(request=self.rid, signature=self.sign(manifest.encode()),
                           metadata_signature=self.metadata_sig, confirm='yes',
                           changes_sha256=self.value['changes_sha256'])

    def fetch(self, name):
        if self.remote is None:
            raise TimeoutError
        return stable.read(self.remote/'repo'/name)

    def sign(self, blob):
        source = self.root/'test-payload'
        source.write_bytes(blob)
        return base64.b64encode(openssl('pkeyutl', '-sign', '-rawin', '-inkey',
                                        str(self.private), '-in', str(source))).decode()

    def tree(self, changed):
        data = {}
        rows = []
        for i in range(5):
            name = 'pkg'+str(i)
            release = '2' if i < changed else '1'
            file = name+'-'+release+'.ki2'
            data[file] = file.encode()
            rows.append(dict(name=name, release=release, version='1', file=file, size=len(data[file]),
                             sha256=stable.sha(data[file]), arch=stable.ARCH))
        raw = stable.canonical(dict(schema='ki2-repository-v1', arch=stable.ARCH, packages=rows))
        folder = self.root/'versions'/stable.sha(raw)
        repo = folder/'repo'
        repo.mkdir(parents=True)
        pkg = folder/'packages'/stable.ARCH
        pkg.mkdir(parents=True)
        for file, blob in data.items():
            (pkg/file).write_bytes(blob)
        security = dict(signed=True, algorithm='ed25519', key_id=self.key[:16], signature=None)
        doc = dict(schema='ki2-repository-metadata-v1', channel=stable.CHANNEL, arch=stable.ARCH,
                   base_url=stable.URL, security=security,
                   index=dict(path='repo/'+stable.INDEX, size=len(raw), sha256=stable.sha(raw), package_count=5),
                   packages=dict(path='packages/', count=5, latest=rows))
        security['signature'] = self.sign(stable.canonical(doc))
        meta = stable.canonical(doc)
        entry = dict(arch=stable.ARCH, base_url=stable.URL, metadata='repo/'+stable.META,
                     index='repo/'+stable.INDEX, metadata_sha256=stable.sha(meta), index_sha256=stable.sha(raw))
        (repo/'channels.json').write_bytes(stable.canonical(dict(channels={stable.CHANNEL: entry})))
        (repo/stable.META).write_bytes(meta)
        (repo/stable.INDEX).write_bytes(raw)
        return folder

    def change(self, action, **fields):
        self.store.change(action, {**self.fields, **fields}, 'admin')

    def row(self):
        return self.store.list_records()[1][0]

    def verified(self):
        self.change('submit-signatures')
        self.change('verify')

    def test_cumulative_scope_and_state(self):
        self.assertEqual(len(self.value['changes']), 4)
        self.assertEqual(self.value['baseline']['index_sha256'], self.base.name)
        self.assertEqual(self.value['request_id'], self.rid)
        before = stable.packages(stable.read(self.old/'repo'/stable.INDEX))
        self.assertEqual(len(stable.changes(before, self.store.channel.candidate('candidate').rows)), 1)
        self.assertIn('누적 변경 4개', render(self.store, ''))
        self.change('submit-signatures')
        self.assertIsNone(self.row()['verified_by'])
        with self.assertRaises(ValueError):
            self.change('approve')
        self.change('verify')
        with self.assertRaises(ValueError):
            self.change('approve', changes_sha256='0'*64)
        self.change('approve')
        self.assertIsNone(self.row()['published_by'])
        with self.assertRaises(ValueError):
            self.change('external-check')
        self.store.channel.publication = None
        with self.assertRaises(ValueError):
            self.change('publish')

    def test_stale_before_approval(self):
        self.verified()
        self.remote = self.old
        with self.assertRaises(stable.Stale):
            self.change('approve')
        self.remote = self.base
        self.assertIsNone(self.row()['approved_by'])
        self.assertTrue(self.row()['blocked'])
        with self.assertRaises(ValueError):
            self.change('approve')

    def test_stale_after_approval(self):
        self.verified()
        self.change('approve')
        self.remote = self.old
        with self.assertRaises(stable.Stale):
            self.change('publish')
        self.assertTrue(self.row()['blocked'])
        self.assertIsNone(self.row()['published_by'])

        with self.assertRaises(ValueError):
            self.store.export(self.rid, approved=True)

    def test_added_removed_hash_only(self):
        rows = self.store.channel.current().rows
        a, b, c = list(rows)[:3]
        after = dict(rows)
        after['extra'] = dict(after.pop(a), name='extra')
        after[b] = dict(rows[b], sha256='a'*64)
        after[c] = dict(rows[c], description='changed')
        diff = {row['name']: row for row in stable.changes(rows, after)}
        self.assertEqual(len(diff), 4)
        self.assertIsNone(diff[a]['after'])
        self.assertIsNone(diff['extra']['before'])
        self.assertEqual(diff[b]['changed_fields'], ['sha256'])
        self.assertEqual(diff[c]['changed_fields'], ['description'])

    def test_metadata_only_drift(self):
        self.verified()
        meta = self.base/'repo'/stable.META
        meta.write_bytes(meta.read_bytes()+b'\n')
        channel = self.base/'repo/channels.json'
        value = stable.parse(channel.read_bytes())
        value['channels'][stable.CHANNEL]['metadata_sha256'] = stable.sha(meta.read_bytes())
        channel.write_bytes(stable.canonical(value))
        with self.assertRaises(stable.Stale):
            self.change('approve')

    def test_offline_and_modified_candidate(self):
        self.verified()
        self.remote = None
        with self.assertRaises(ValueError):
            self.change('approve')
        self.remote = self.base
        (self.candidate/stable.INDEX).write_bytes(b'{}')
        with self.assertRaises(ValueError):
            self.change('approve')
        self.assertIsNone(self.row()['approved_by'])

    def test_wrong_signature_and_replay(self):
        self.change('submit-signatures', metadata_signature=self.fields['signature'])
        with self.assertRaises(ValueError):
            self.change('verify')
        other = self.store.change('request', self.request, 'admin')
        self.change('submit-signatures', request=other)
        with self.assertRaises(ValueError):
            self.change('verify', request=other)

    def test_channel_mismatch(self):
        with self.assertRaises(ValueError):
            stable.live(lambda name: stable.read((self.old if name == stable.INDEX else self.base)/'repo'/name),
                        self.store.channel.der)
        with self.assertRaises(ValueError):
            stable.live(self.fetch)
        with self.assertRaises(ValueError):
            self.store.channel.candidate('../candidate')

    def test_evaluation_and_retired_key(self):
        other = self.store.change('request', dict(self.request, purpose='evaluation'), 'admin')
        with self.assertRaises(ValueError):
            self.change('publish', request=other)
        self.verified()
        self.store.change('retire', dict(key=self.key), 'admin')
        with self.assertRaises(ValueError):
            self.change('approve')

    @unittest.skipUnless(os.name == 'posix', 'POSIX atomic publication')
    def test_local_switch_and_external(self):
        # DrvFS cannot atomically rename directory symlinks. Use RAM for the
        # POSIX serving tree only, keeping signing material in the test directory.
        ram = tempfile.TemporaryDirectory(dir='/dev/shm' if Path('/dev/shm').is_dir() else None)
        self.addCleanup(ram.cleanup)
        serving = Path(ram.name)
        self.store.channel.publication = serving
        shutil.copytree(self.root/'versions', serving/'versions')
        current = serving/'stable'
        current.symlink_to(serving/'versions'/self.base.name)
        self.verified()
        self.change('approve')
        self.change('publish')
        self.assertEqual(current.resolve(), serving/"versions"/self.new.name)
        self.assertTrue((serving/"versions"/self.base.name).is_dir())
        self.assertIsNone(self.row()['checked_by'])
        with self.assertRaises(ValueError):
            self.change('external-check')
        self.remote = current
        self.change('external-check')
        self.assertTrue(self.row()['checked_by'])
        with self.assertRaises(ValueError):
            self.change('publish')

    @unittest.skipUnless(os.name == 'posix', 'POSIX atomic publication')
    def test_prepared_bytes_and_local_drift(self):
        current = self.root/'stable'
        current.symlink_to(self.old)
        self.verified()
        self.change('approve')
        pkg = next((self.new/'packages'/stable.ARCH).iterdir())
        original = pkg.read_bytes()
        pkg.write_bytes(b'x'*len(original))
        with self.assertRaises(ValueError):
            self.change('publish')
        pkg.write_bytes(original)
        with self.assertRaises(stable.Stale):
            self.change('publish')
        self.assertEqual(current.resolve(), self.old)

    def test_http_auth_and_stale(self):
        store = auth.AuthStore(self.root)
        store.bootstrap()
        store.setup((self.root/'setup-code').read_text().strip(), 'admin', secrets.token_urlsafe(30))
        origin = 'http://localhost:18090'
        handler = auth.make_handler(store, 'http://127.0.0.1:1', [origin], stable_channel=self.store.channel)
        handler.log_message = lambda *args: None
        with auth.AuthHTTPServer(('127.0.0.1', 0), handler) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                def send(path, **form):
                    conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
                    try:
                        headers = {'Origin':origin, 'Host':'localhost:18090', 'Cookie':auth.COOKIE+'='+token,
                                   'Content-Type':'application/x-www-form-urlencoded'}
                        conn.request('POST' if form else 'GET', '/release-signing/'+path,
                                     urlencode(form) if form else None, headers)
                        response = conn.getresponse()
                        return response.status, response.read()
                    finally:
                        conn.close()
                temp = store.create_user('admin', 'ops', 'operator')
                store.change_password('ops', temp, secrets.token_urlsafe(30))
                token, session = store.new_session('ops')
                self.assertEqual(send('baseline.json')[0], 403)
                self.assertEqual(send(self.rid+'/agent.json')[0], 403)
                self.assertEqual(send('agent-submit', _csrf=session['csrf'], **self.fields)[0], 403)
                self.assertEqual(send('publish', _csrf=session['csrf'], **self.fields)[0], 403)
                token, session = store.new_session('admin')
                self.assertEqual(send('baseline.json'), (200, self.fetch(stable.INDEX)))
                self.assertEqual(send('approve', **self.fields)[0], 403)
                self.assertEqual(send('agent-submit', **self.fields)[0], 403)
                self.assertEqual(send(self.rid+'/agent.json'), (200, self.store.signing_files(self.rid, 'agent.json')))
                for action in ['submit-signatures', 'verify']:
                    self.assertEqual(send(action, _csrf=session['csrf'], **self.fields)[0], 303)
                self.remote = self.old
                self.assertEqual(send('approve', _csrf=session['csrf'], **self.fields)[0], 400)
                self.assertTrue(self.row()['blocked'])
                self.remote = None
                self.assertEqual(send('baseline.json')[0], 503)
            finally:
                server.shutdown()
