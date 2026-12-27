import sqlite3
import tempfile
import unittest
from pathlib import Path

from ki2ci_auth import AuthStore
from ki2community_extra import totp, valid_totp
from ki2sso_links import AccountLinks


class AccountLinkRehearsal(unittest.TestCase):
    def test_tang_ownership_permissions_and_rollback(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build = AuthStore(root / 'build')
            community = AuthStore(root / 'community')
            build_password = 'test-build-password-only'
            community_password = 'test-community-password-only'
            for store, password in ((build, build_password), (community, community_password)):
                store.bootstrap()
                code = (store.root / 'setup-code').read_text().strip()
                self.assertTrue(store.setup(code, 'tang', password))

            otp_secret = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
            otp = totp(otp_secret)
            links = AccountLinks(root / 'links.sqlite3')
            identity = ('https://sso.example.test', 'test-tang-provider-subject')
            other = (identity[0], 'community-only')

            with self.assertRaises(PermissionError):
                links.bind('build', identity, 'tang',
                           lambda name: build.verify_password(name, community_password))
            with self.assertRaises(PermissionError):
                links.bind('community', identity, 'tang', lambda name:
                           community.verify_password(name, community_password)
                           and valid_totp(otp_secret, 'invalid'))
            links.bind('community', identity, 'tang', lambda name:
                       community.verify_password(name, community_password)
                       and valid_totp(otp_secret, otp))
            link_community_only = ('https://second.example.test', other[1])
            with community.connect() as db:
                salt, hashed = community.password_material(community_password)
                db.execute("""
                    INSERT INTO users(name,salt,password,role,enabled,must_change,revision,created_at,updated_at)
                    VALUES ('member',?,?,'operator',1,0,1,0,0)
                """, (salt, hashed))
            links.bind('community', link_community_only, 'member',
                       lambda name: community.verify_password(name, community_password))
            local_state = tuple(store.database.read_bytes() for store in (build, community))
            links.set_enabled(True)
            self.assertIsNone(links.resolve('build', identity, build.user))
            self.assertEqual(links.resolve('community', identity, community.user)['role'], 'admin')
            self.assertEqual(links.resolve('community', link_community_only, community.user)['role'], 'operator')
            self.assertIsNone(links.resolve('build', link_community_only, build.user))
            self.assertIsNone(links.resolve('community', ('https://wrong.example.test', identity[1]), community.user))

            links.bind('build', identity, 'tang',
                       lambda name: build.verify_password(name, build_password))
            self.assertEqual(links.resolve('build', identity, build.user)['role'], 'admin')
            with self.assertRaises(sqlite3.IntegrityError):
                links.bind('build', other, 'tang',
                           lambda name: build.verify_password(name, build_password))
            generation = links.generation()
            self.assertTrue(links.track('build', 'test-token-hash', generation))
            self.assertTrue(links.session_allowed('build', 'test-token-hash'))
            links.set_enabled(False)
            self.assertIsNone(links.resolve('build', identity, build.user))
            self.assertIsNone(links.resolve('community', identity, community.user))
            self.assertEqual(tuple(store.database.read_bytes() for store in (build, community)), local_state)
            self.assertTrue(build.verify_password('tang', build_password))
            self.assertTrue(community.verify_password('tang', community_password))
            self.assertFalse(links.session_allowed('build', 'test-token-hash'))
            self.assertTrue(links.session_allowed('build', 'legacy-token-hash'))
            links.set_enabled(True)
            self.assertFalse(links.session_allowed('build', 'test-token-hash'))
            self.assertFalse(links.track('build', 'late-callback-token', generation))


if __name__ == '__main__':
    unittest.main()
