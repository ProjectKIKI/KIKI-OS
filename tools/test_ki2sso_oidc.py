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
