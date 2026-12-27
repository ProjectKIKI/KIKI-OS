import json
import os
from pathlib import Path
import tempfile
import unittest

from ki2sso_oidc import OIDC


class ConfigTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.origin = "https://admin.example.test"
        self.secret = root / "client"
        self.secret.write_text("test-only")
        self.secret.chmod(0o600)
        self.config = root / "build.json"
        self.config.write_text(json.dumps(dict(
            client_id="build", client_secret_file=str(self.secret),
            links_db=str(root / "links.sqlite"), origin=self.origin,
            issuer="https://auth.example.test/realms/test", required_acr="urn:kiki:mfa")))

    def test_disabled_rejects_login_without_network(self):
        oidc = OIDC.from_file(self.config, "build", {self.origin})
        with self.assertRaises(PermissionError):
            oidc.start()

    def test_origin_must_match(self):
        with self.assertRaises(ValueError):
            OIDC.from_file(self.config, "build", {"https://portal.example.test"})

    @unittest.skipUnless(os.name == "posix", "POSIX permissions")
    def test_secret_must_be_private(self):
        self.secret.chmod(0o644)
        with self.assertRaises(ValueError):
            OIDC.from_file(self.config, "build", {self.origin})

class LogoutTest(unittest.TestCase):
    def setUp(self):
        from ki2sso_links import AccountLinks
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = [root/'a', root/'b']
        for path in paths:
            path.mkdir()
        self.apps = []
        for service in ('build','community'):
            links = AccountLinks(root/(service+'.db'))
            links.set_enabled(True)
            app = OIDC(service=service, links=links, issuer='https://auth.example.test/realms/kiki',
                       origin='https://'+service+'.example.test', client_id=service,
                       client_secret='fixture', required_acr='urn:kiki:mfa')
            app.enable_logout(paths)
            paths.reverse()
            self.apps.append(app)
            for token,sid in [('one','same'),('two','other')]:
                key = app.digest(token)
                links.track(service,key,links.generation())
                app.register_logout(key,sid,'test-refresh')

    def test_both_directions(self):
        from unittest.mock import patch, Mock
        import sys
        for app,token in zip(self.apps,('one','two')):
            requests = Mock()
            requests.post.return_value.status_code = 204
            with patch.dict(sys.modules,requests=requests):
                self.assertIsNone(app.logout(token))
            requests.post.assert_called_once()
            self.assertFalse(requests.post.call_args.kwargs['allow_redirects'])
            for other in self.apps:
                self.assertFalse(other.session_allowed(token))
                self.assertTrue(other.session_allowed('local'))
                self.assertIsNone(other.logout('local'))
                if token=='one':
                    self.assertTrue(other.session_allowed('two'))
                    with self.assertRaises(PermissionError):
                        other.register_logout('late','same',None)

    def test_restart(self):
        a,b=self.apps
        a.logout_tokens.clear()
        self.assertEqual(a.logout('one'),'https://auth.example.test/realms/kiki/protocol/openid-connect/logout?client_id=build')
        self.assertFalse(b.session_allowed('one'))

    def test_old_and_missing_sid(self):
        a,b=self.apps
        a.links.track('build',a.digest('old'),a.links.generation())
        self.assertFalse(a.session_allowed('old'))
        with self.assertRaises(PermissionError):
            a.register_logout('bad',None,'fixture')
