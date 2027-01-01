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

    def test_job_actor_queue_cancel_and_retry(self):
        admin_token, admin = self.store.new_session("admin")
        password = self.store.create_user("admin", "operator", "operator")
        self.store.change_password("operator", password, secrets.token_urlsafe(30))
        operator_token, operator = self.store.new_session("operator")
        password = self.store.create_user("admin", "viewer", "viewer")
        self.store.change_password("viewer", password, secrets.token_urlsafe(30))
        viewer_token, viewer = self.store.new_session("viewer")

        def submit(token, session):
            self.token = token
            return self.request("/jobs", {"pipeline": "smoke", "_csrf": session["csrf"],
                                          "requested_by": "forged-form-value"})[0]

        with patch.object(self.builder, "_start_worker"):
            self.assertEqual(submit(viewer_token, viewer), 403)
            self.assertEqual(submit(admin_token, admin), 303)
            first, = self.builder.store.list()
            self.assertEqual(first["requested_by"], "admin")
            self.assertEqual(self.builder.job(first["id"])["queue_position"], 1)
            path = f"/jobs/{first['id']}"
            status, page = self.request(path)
            self.assertEqual(status, 200)
            self.assertIn("대기 순서 1", page)
            self.assertIn("요청자 <b>admin</b>", page)

            with self.builder.store.lock:
                first["status"] = "running"
                self.builder.store.write(first)
            self.token = viewer_token
            self.assertEqual(self.request(path + "/cancel", {"_csrf": viewer["csrf"]})[0], 403)
            self.token = operator_token
            self.assertEqual(self.request(path + "/cancel", {"_csrf": operator["csrf"]})[0], 303)
            self.builder.store.write(first)  # stale worker snapshot
            saved = self.builder.store.read(first["id"])
            self.assertEqual(saved["cancel_requested_by"], "operator")
            self.assertTrue(saved["cancel_requested_at"])
            saved["status"] = "cancelled"
            self.builder.store.write(saved)
            self.assertEqual(self.request(path + "/retry", {"_csrf": operator["csrf"]})[0], 303)
            attempt = next(j for j in self.builder.store.list() if j.get("retry_of"))
            self.assertEqual(attempt["retry_of"], first["id"])
            self.assertEqual(attempt["requested_by"], "operator")
            self.assertNotIn("cancel_requested_by", attempt)
            status, page = self.request(f"/jobs/{attempt['id']}")
            self.assertEqual(status, 200)
            self.assertIn("요청자 <b>operator</b>", page)
            self.assertIn(f"재시도 원본 <a href='{path}'>", page)
            self.assertIn("취소 요청자 <b>operator</b>", self.request(path)[1])

    def test_build_form_uses_effective_catalog_revision(self):
        self.token, session = self.store.new_session("admin")
        state = self.builder.catalog.current()
        state["revision"] = 8
        with patch.object(self.builder.catalog, "current", return_value=state):
            recipe = self.builder.catalog.recipes(state=state)["kiki-installer-tui"]
            effective = f"{recipe.version}-{int(recipe.release) + 8}"
            status, page = self.request("/package-build")
            self.assertEqual(status, 200)
            self.assertIn(f"kiki-installer-tui — {effective}", page)
            self.assertIn("name='catalog_revision' value='8'", page)
            status, _ = self.request("/package-build", {"_csrf": session["csrf"],
                                      "package": recipe.name, "source": "preserved", "catalog_revision": "7"})
            self.assertEqual(status, 400)
            self.assertFalse(self.builder.store.list())




class HistoryTests(unittest.TestCase):
    def test_history_uses_completion_day_in_korea(self):
        rows = [{'status': status, 'finished_at': '2026-12-19T15:01:00+00:00'}
                for status in ('succeeded', 'failed', 'cancelled', 'pending')]
        chart = ci.build_history(rows, dt.date(2026, 12, 20))
        self.assertIn('2026-12-20 성공 1건, 실패 1건', chart)
        self.assertNotIn('2026-12-20', ci.build_history(rows, dt.date(2026, 12, 19)))
