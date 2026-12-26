"""Offline agent tests with temporary encrypted Ed25519 keys only."""
import base64
from contextlib import redirect_stdout
import io
import json
import secrets
import unittest

import ki2sign_agent as agent
import ki2ci_stable as stable
from ki2ci_signing import openssl, render
import test_ki2ci_stable as fixtures


class AgentTests(unittest.TestCase):
    def setUp(self):
        t = self.t = fixtures.StableTests()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.der = t.store.channel.der
        self.path = t.root/'agent.json'
        self.path.write_bytes(t.store.signing_files(t.rid, 'agent.json'))
        self.key = t.root/'encrypted.pem'
        self.secret = secrets.token_urlsafe(24)
        openssl('pkey', '-in', str(t.private), '-aes-256-cbc', '-passout', 'stdin',
                '-out', str(self.key), payload=self.secret.encode()+b'\n')

    def sign(self, key=None, confirm=None, prompt=None):
        with redirect_stdout(io.StringIO()):
            return agent.sign_bundle(self.path, key or self.key, confirm or (lambda _: self.t.rid[-8:]),
                                     prompt or (lambda _: self.secret), self.der)

    def result(self):
        raw = self.sign().read_bytes()
        self.assertNotIn(self.secret.encode(), raw)
        self.assertNotIn(b'PRIVATE KEY', raw)
        result = json.loads(raw)
        self.assertEqual(result.pop('schema'), 'kiki-signing-result-v1')
        self.assertEqual(set(result), {'request', 'manifest_sha256', 'signature', 'metadata_signature'})
        return result

    def test_accept_once_and_separate_verification(self):
        t = self.t
        data = self.result()
        self.assertIn('PowerShell', render(t.store, ''))
        t.store.change('agent-submit', data, 'admin')
        self.assertEqual(t.row()['signed_by'], 'admin')
        self.assertIsNone(t.row()['verified_by'])
        self.assertTrue(t.row()['via_agent'])
        for action in ['agent-submit', 'submit-signatures']:
            with self.assertRaises(ValueError):
                t.store.change(action, data, 'admin')
        t.change('verify')
        self.assertTrue(t.row()['verified_by'])
        self.assertIsNone(t.row()['approved_by'])
        with self.assertRaises(ValueError):
            t.store.signing_files(t.rid, 'agent.json')

    def test_cancel_before_password(self):
        with self.assertRaises(ValueError):
            self.sign(confirm=lambda _: '', prompt=lambda _: self.fail('prompted'))
        self.assertFalse(list(self.t.root.glob('*.result.json')))

    def test_key_policy(self):
        with self.assertRaises(ValueError):
            self.sign(key=self.t.private)
        with self.assertRaises(ValueError):
            self.sign(prompt=lambda _: 'wrong')
        openssl('genpkey', '-algorithm', 'ED25519', '-aes-256-cbc', '-pass', 'stdin',
                '-out', str(self.key), payload=self.secret.encode()+b'\n')
        with self.assertRaises(ValueError):
            self.sign()
        self.assertFalse(list(self.t.root.glob('*.result.json')))

    def test_corrupt_bundle(self):
        original = self.path.read_bytes()
        with self.assertRaises(ValueError):
            agent.inspect_bundle(self.path)
        for field in json.loads(original)['files']:
            data = json.loads(original)
            data['files'][field] = base64.b64encode(b'{}').decode()
            self.path.write_bytes(stable.canonical(data))
            with self.assertRaises(ValueError):
                self.sign(prompt=lambda _: self.fail('prompted'))
        data = json.loads(original)
        forged = dict(self.t.value, changes=[], changes_sha256=stable.sha(b'[]'))
        data['files']['manifest'] = base64.b64encode(stable.canonical(forged)).decode()
        self.path.write_bytes(stable.canonical(data))
        with self.assertRaises(ValueError):
            self.sign()

    def test_wrong_result_and_stale(self):
        t = self.t
        data = self.result()
        for extra in [dict(manifest_sha256='0'*64), dict(signature=data['metadata_signature']),
                      dict(metadata_signature=data['signature']), dict(extra='forbidden')]:
            with self.assertRaises(ValueError):
                t.store.change('agent-submit', {**data, **extra}, 'admin')
        self.assertIsNone(t.row()['signed_by'])
        t.remote = t.old
        with self.assertRaises(stable.Stale):
            t.store.change('agent-submit', data, 'admin')
        self.assertTrue(t.row()['blocked'])
        self.assertIsNone(t.row()['signed_by'])

    def test_manual_fallback(self):
        t = self.t
        for name in [stable.INDEX, 'metadata.payload']:
            self.assertEqual(t.store.signing_files(t.rid, name), (t.candidate/name).read_bytes())
        t.verified()
        self.assertFalse(t.row()['via_agent'])
        self.assertIsNotNone(t.row()['verified_by'])


if __name__ == '__main__':
    unittest.main()
