"""Mobile browser smoke tests for the closed invitation flow.

Requires Playwright and its Chromium browser; CI installs both explicitly.
"""
import importlib.util
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(importlib.util.find_spec('playwright'), 'Playwright is not installed')
class MobileInviteFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        cls.temp_dir = tempfile.TemporaryDirectory(prefix='ciudad-reto-mobile-')
        data_dir = Path(cls.temp_dir.name)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            cls.port = sock.getsockname()[1]
        cls.base_url = f'http://127.0.0.1:{cls.port}'
        env = os.environ.copy()
        env.update({
            'PORT': str(cls.port),
            'DATABASE_PATH': str(data_dir / 'test.db'),
            'MEDIA_DIR': str(data_dir / 'media'),
            'SESSION_SECRET': 'browser-test-session-secret-not-production',
            'ADMIN_TOKEN': 'browser-test-admin-token-not-production',
        })
        cls.server = subprocess.Popen(
            [sys.executable, str(ROOT / 'server.py')],
            cwd=ROOT,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for _ in range(100):
            if cls.server.poll() is not None:
                if os.getenv('CI'):
                    raise RuntimeError('Ciudad Reto server exited before becoming ready')
                cls.temp_dir.cleanup()
                raise unittest.SkipTest('Loopback HTTP is unavailable in this environment')
            try:
                with urlopen(cls.base_url, timeout=0.2) as response:
                    if response.status == 200:
                        break
            except (OSError, URLError):
                time.sleep(0.1)
        else:
            cls.server.terminate()
            if os.getenv('CI'):
                raise RuntimeError('Ciudad Reto server did not become ready')
            cls.server.wait(timeout=5)
            cls.temp_dir.cleanup()
            raise unittest.SkipTest('Loopback HTTP is unavailable in this environment')

        cls.playwright = sync_playwright().start()
        try:
            cls.browser = cls.playwright.chromium.launch()
        except Exception as error:
            if os.getenv('CI'):
                raise
            cls.server.terminate()
            cls.server.wait(timeout=5)
            cls.playwright.stop()
            cls.temp_dir.cleanup()
            raise unittest.SkipTest(f'Chromium is not installed locally: {error}') from error

    @classmethod
    def tearDownClass(cls):
        browser = getattr(cls, 'browser', None)
        if browser:
            browser.close()
        playwright = getattr(cls, 'playwright', None)
        if playwright:
            playwright.stop()
        server = getattr(cls, 'server', None)
        if server and server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
        temp_dir = getattr(cls, 'temp_dir', None)
        if temp_dir:
            temp_dir.cleanup()

    def assert_invite_flow_fits_viewport(self, width, height):
        context = self.browser.new_context(viewport={'width': width, 'height': height}, is_mobile=True)
        page = context.new_page()
        page.route('https://unpkg.com/**', lambda route: route.fulfill(status=200, body=''))
        page.goto(self.base_url, wait_until='domcontentloaded')
        page.wait_for_selector('#invite-form', state='visible')
        self.assertTrue(page.locator('#invite-code').is_visible())
        self.assertTrue(page.get_by_role('button', name='Entrar a la beta').is_visible())
        page.locator('#invite-code').fill('codigo-de-prueba')
        page.get_by_role('button', name='Entrar a la beta').click()
        page.locator("#invite-error:not(:empty)").wait_for()
        dimensions = page.evaluate('''() => ({
            viewport: document.documentElement.clientWidth,
            page: document.documentElement.scrollWidth,
            panel: document.querySelector('#panel').getBoundingClientRect().width,
            panelRight: document.querySelector('#panel').getBoundingClientRect().right
        })''')
        self.assertLessEqual(dimensions['page'], dimensions['viewport'], dimensions)
        self.assertLessEqual(dimensions['panelRight'], dimensions['viewport'], dimensions)
        self.assertTrue(page.locator('#invite-error').is_visible())
        context.close()

    def test_invitation_screen_and_error_fit_small_phone(self):
        self.assert_invite_flow_fits_viewport(320, 640)

    def test_invitation_screen_and_error_fit_standard_phone(self):
        self.assert_invite_flow_fits_viewport(360, 800)

    def test_invitation_screen_and_error_fit_large_phone(self):
        self.assert_invite_flow_fits_viewport(390, 844)

    def test_invited_user_can_submit_challenge_but_it_stays_pending(self):
        from urllib.request import Request
        import json

        admin_token = 'browser-test-admin-token-not-production'

        def api_request(path, data=None, headers=None):
            request_headers = {'Content-Type': 'application/json'}
            request_headers.update(headers or {})
            request = Request(
                self.base_url + path,
                data=json.dumps(data).encode() if data is not None else None,
                headers=request_headers,
                method='POST' if data is not None else 'GET',
            )
            try:
                with urlopen(request, timeout=5) as response:
                    return response.status, json.loads(response.read())
            except HTTPError as error:
                return error.code, json.loads(error.read())
        from urllib.error import HTTPError

        def moderate(path):
            return api_request(
                path,
                {},
                {'Origin': self.base_url, 'Authorization': f'Bearer {admin_token}'},
            )

        def visitor_dares(cookie_header):
            return api_request('/api/dares', headers={'Cookie': cookie_header})

        status, invite = api_request(
            '/api/admin/invites',
            {},
            {'Origin': self.base_url, 'Authorization': f'Bearer {admin_token}'},
        )
        self.assertEqual(status, 201)

        context = self.browser.new_context(viewport={'width': 360, 'height': 800}, is_mobile=True)
        page = context.new_page()
        leaflet_stub = '''window.L = (() => {
          const layer = {addTo() { return this; }, clearLayers() {}, on() { return this; }};
          const map = {setView() { return this; }, on() {}, getCenter() { return {lat:31.6904,lng:-106.4245}; }};
          return {map:() => map, control:{zoom:() => layer}, tileLayer:() => layer,
            layerGroup:() => layer, divIcon:() => ({}), marker:() => layer};
        })();'''
        def serve_page_without_integrity(route):
            # The Leaflet requests below are deterministic test stubs, not the
            # upstream assets, so remove their production SRI hashes on this
            # isolated test page before Chromium validates the responses.
            response = route.fetch()
            html = response.text()
            html = re.sub(r' integrity="sha256-[^"]+"', '', html)
            route.fulfill(response=response, body=html)

        page.route(f'{self.base_url}/', serve_page_without_integrity)
        page.route('https://unpkg.com/leaflet@*/dist/leaflet.js',
                   lambda route: route.fulfill(status=200, content_type='application/javascript', body=leaflet_stub))
        page.route('https://unpkg.com/leaflet@*/dist/leaflet.css',
                   lambda route: route.fulfill(status=200, content_type='text/css', body=''))
        page.goto(self.base_url, wait_until='domcontentloaded')
        page.wait_for_selector('#invite-form', state='visible')
        page.locator('#invite-code').fill(invite['code'])
        page.get_by_role('button', name='Entrar a la beta').click()
        page.wait_for_selector('#create', state='visible')
        page.get_by_role('button', name='+ Crear reto').click()
        page.locator('#title').fill('Reto de prueba del flujo cerrado')
        page.locator('#description').fill('Prueba automatizada; no se muestra al público sin moderación.')
        page.locator('#location').fill('Parque de prueba')
        page.locator('#capacity').fill('4')
        page.locator('#safety-rules').check()
        page.locator('#form button.primary').click()
        page.get_by_text('El reto quedó pendiente', exact=False).wait_for()

        cookies = context.cookies(self.base_url)
        cookie_header = '; '.join(f"{cookie['name']}={cookie['value']}" for cookie in cookies)
        challenge_title = 'Reto de prueba del flujo cerrado'
        status, public_dares = visitor_dares(cookie_header)
        self.assertEqual(status, 200)
        self.assertFalse(any(dare['title'] == challenge_title for dare in public_dares))

        status, queue = api_request('/api/admin/queue', headers={'Authorization': f'Bearer {admin_token}'})
        self.assertEqual(status, 200)
        pending = next((dare for dare in queue['dares'] if dare['title'] == challenge_title), None)
        self.assertIsNotNone(pending, 'Submitted challenge must be available to moderation')

        # A visitor cannot approve moderation actions.
        status, _ = api_request(
            f"/api/admin/dare/{pending['id']}/approve",
            {},
            {'Origin': self.base_url},
        )
        self.assertEqual(status, 401)

        # Only the administrator can approve; afterward the public API exposes it.
        status, result = moderate(f"/api/admin/dare/{pending['id']}/approve")
        self.assertEqual(status, 200)
        self.assertEqual(result.get('status'), 'approved')
        status, public_dares = visitor_dares(cookie_header)
        self.assertEqual(status, 200)
        self.assertTrue(any(dare['title'] == challenge_title for dare in public_dares))
        context.close()


if __name__ == '__main__':
    unittest.main()
