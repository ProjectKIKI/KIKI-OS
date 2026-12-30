"""End-to-end HTTP checks against isolated build, release and auth stores."""
import datetime as dt
import http.client
import json
import secrets
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlencode

import ki2ci as ci
import ki2ci_auth as auth
import ki2ci_theme as theme
import ki2release as release


class ConsoleTests(unittest.TestCase):
    def listen(self, handler, impl=ThreadingHTTPServer):
        handler.log_message = lambda *args: None
        server = impl(('127.0.0.1', 0), handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return 'http://127.0.0.1:' + str(server.server_port)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        repo = Path(ci.__file__).resolve().parents[1]
        config = ci.CiConfig(repo, root/'build', 'x86_64', 1, 'fixture', root/'publish')
        self.builder = ci.BuildServer(config)
        self.addCleanup(self.builder.close)
        lib = release.Library(root/'release', repo, root/'base', root/'sources', root/'native')
        build_url = self.listen(ci.make_handler(self.builder))
        release_url = self.listen(release.make_handler(lib))
        self.store = auth.AuthStore(root/'auth')
        self.store.bootstrap()
        self.password = secrets.token_urlsafe(30)
        self.store.setup((root/'auth/setup-code').read_text().strip(), 'admin', self.password)
        self.origin = 'http://localhost:18090'
        handler = auth.make_handler(self.store, build_url, [self.origin], release_upstream=release_url)
        self.url = self.listen(handler, auth.AuthHTTPServer)

    def request(self, path, fields=None):
        connection = http.client.HTTPConnection(self.url.split('//')[1], timeout=30)
        headers = {'Host': 'localhost:18090', 'Cookie': auth.COOKIE + '=' + self.token}
        body = None
        if fields is not None:
            headers.update({'Origin': self.origin, 'Content-Type': 'application/x-www-form-urlencoded'})
            body = urlencode(fields)
        try:
            connection.request('POST' if fields is not None else 'GET', path, body, headers)
            response = connection.getresponse()
            return response.status, response.read().decode()
        finally:
            connection.close()

    def test_console(self):
        self.assertEqual(len(theme.LABELS), 21)
        for role in ('admin', 'operator', 'viewer'):
            if role != 'admin':
                initial = self.store.create_user('admin', role, role)
                self.store.change_password(role, initial, secrets.token_urlsafe(30))
            self.token, session = self.store.new_session(role)
            for endpoint in ("/api/clock", "/api/clock-watch.js"):
                status, payload = self.request(endpoint)
                self.assertEqual(status, 200 if role == "admin" else 403)
            for route in theme.LABELS:
                with self.subTest(role=role, route=route):
                    status, html = self.request(route)
                    if role != 'admin' and route in ('/users', '/release-signing'):
                        self.assertEqual(status, 403)
                        continue
                    self.assertEqual(status, 200)
                    self.assertIn(f'href="{route}" aria-current="page"', html)
                    self.assertEqual(html.count('aria-current="page"'), 1)
                    self.assertIn('id="tl-menu-search"', html)
                    self.assertEqual('href="/release-signing"' in html, role == 'admin')
                    self.assertEqual('href="/users"' in html, role == 'admin')
                    if route == '/':
                        self.assertEqual('id="ki-clock"' in html, role == 'admin')
                        self.assertEqual('src="/api/clock-watch.js"' in html, role == 'admin')
                    if route == '/jobs':
                        self.assertIn(session['csrf'], html)
                        self.assertEqual('조회 전용 · 운영자 권한 필요' in html, role == 'viewer')
            self.assertEqual(self.request('/jobs', {'pipeline': 'smoke'})[0], 403)
            fields = {'_csrf': session['csrf'], 'pipeline': 'smoke'}
            # Queue real jobs but never start a build in the developer's checkout.
            with patch.object(self.builder, '_start_worker'):
                self.assertEqual(self.request('/jobs', fields)[0], 403 if role == 'viewer' else 303)
            if role != 'viewer':
                pending = [j for j in self.builder.store.list() if j['status'] == 'pending']
                self.assertEqual(len(pending), 1)
                path = '/jobs/' + pending[0]['id']
                self.assertIn('id=\'live-log\'', self.request(path)[1])
                self.assertEqual(self.request(path + '/cancel', {'_csrf': session['csrf']})[0], 303)
                self.assertEqual(json.loads(self.request('/api' + path)[1])['status'], 'cancelled')
        self.assertEqual(len(self.builder.store.list()), 2)
        for path in ('/api/overview', '/api/jobs', '/api/releases/summary', '/api/build-health'):
            with self.subTest(api=path):
                status, body = self.request(path)
                self.assertEqual(status, 200)
                self.assertTrue(json.loads(body))


class HistoryTests(unittest.TestCase):
    def test_history_uses_completion_day_in_korea(self):
        rows = [{'status': status, 'finished_at': '2026-12-19T15:01:00+00:00'}
                for status in ('succeeded', 'failed', 'cancelled', 'pending')]
        chart = ci.build_history(rows, dt.date(2026, 12, 20))
        self.assertIn('2026-12-20 성공 1건, 실패 1건', chart)
        self.assertNotIn('2026-12-20', ci.build_history(rows, dt.date(2026, 12, 19)))
