"""End-to-end HTTP integration checks using only the Python standard library."""
import base64
import importlib.util
import io
import json
import os
import socket
import tempfile
import threading
import unittest
from PIL import Image
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

TEMP = tempfile.TemporaryDirectory()
SERVER_PATH = Path(__file__).resolve().parents[1] / 'server.py'
os.environ['DATABASE_PATH'] = str(Path(TEMP.name) / 'http-test.db')
os.environ['MEDIA_DIR'] = str(Path(TEMP.name) / 'http-media')
os.environ['SESSION_SECRET'] = 'integration-test-secret-not-for-production'
SPEC = importlib.util.spec_from_file_location('city_server_http_integration', SERVER_PATH)
server_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(server_module)
server_module.init()


class HttpIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server_module.ADMIN_TOKEN = 'http-admin-test-token'
        cls.httpd = ThreadingHTTPServer(('127.0.0.1', 0), server_module.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        host, port = cls.httpd.server_address
        cls.base = f'http://{host}:{port}'
        cls.origin = cls.base
        try:
            with socket.create_connection((host, port), timeout=2):
                pass
        except OSError as error:
            cls.httpd.shutdown()
            cls.httpd.server_close()
            cls.thread.join(timeout=5)
            raise unittest.SkipTest(f'Loopback HTTP is unavailable in this environment: {error}')

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=5)
        TEMP.cleanup()

    def setUp(self):
        with server_module.connect() as conn:
            conn.execute('DELETE FROM comments')
            conn.execute('DELETE FROM participants')
            conn.execute('DELETE FROM reports')
            conn.execute('DELETE FROM media')
            conn.execute('DELETE FROM moderation_audit')
            conn.execute('DELETE FROM beta_grants')
            conn.execute('DELETE FROM beta_invites')
            conn.execute('DELETE FROM rate_events')
            conn.execute('DELETE FROM dares')
        self.client = self.new_client()

    def new_client(self):
        jar = CookieJar()
        return build_opener(HTTPCookieProcessor(jar))

    def call(self, client, method, path, data=None, origin=None, token=None):
        headers = {}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        if origin is True:
            headers['Origin'] = self.origin
        elif origin:
            headers['Origin'] = origin
        if token:
            headers['Authorization'] = 'Bearer ' + token
        body = json.dumps(data).encode() if data is not None else None
        request = Request(self.base + path, data=body, headers=headers, method=method)
        try:
            with client.open(request, timeout=5) as response:
                raw = response.read()
                status, response_headers = response.status, response.headers
        except HTTPError as error:
            raw = error.read()
            status, response_headers = error.code, error.headers
        try:
            response_data = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError):
            response_data = raw
        return status, response_data, response_headers

    def test_invitation_flow_over_real_http(self):
        # The browser may download the shell, but the data API stays closed.
        status, html, _ = self.call(self.client, 'GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'Ciudad', html)
        status, _, headers = self.call(self.client, 'GET', '/api/dares')
        self.assertEqual(status, 401)
        self.assertIn('HttpOnly', headers['Set-Cookie'])
        self.assertIn('SameSite=Strict', headers['Set-Cookie'])

        status, invite, _ = self.call(
            self.client, 'POST', '/api/admin/invites', {'expires_in_seconds': 86400},
            origin=True, token=server_module.ADMIN_TOKEN)
        self.assertEqual(status, 201)
        self.assertEqual(invite['uses'], 1)

        status, granted, _ = self.call(
            self.client, 'POST', '/api/invite/redeem', {'code': invite['code']}, origin=True)
        self.assertEqual(status, 200, granted)
        status, data, _ = self.call(self.client, 'GET', '/api/dares')
        self.assertEqual(status, 200)
        self.assertEqual(data, [])

        payload = {
            'title': 'Reto HTTP', 'description': 'Prueba de extremo a extremo',
            'location': 'Parque público', 'latitude': 31.6, 'longitude': -106.4,
            'capacity': 2, 'rules_accepted': True,
        }
        status, submitted, _ = self.call(self.client, 'POST', '/api/dares', payload, origin=True)
        self.assertEqual(status, 201, submitted)
        self.assertEqual(submitted['status'], 'pending_review')
        self.assertEqual(self.call(self.client, 'GET', '/api/dares')[1], [])

        other_browser = self.new_client()
        self.assertEqual(self.call(other_browser, 'GET', '/api/dares')[0], 401)
        status, rejected, _ = self.call(
            other_browser, 'POST', '/api/invite/redeem', {'code': invite['code']}, origin=True)
        self.assertEqual(status, 403)
        self.assertEqual(self.call(other_browser, 'GET', '/api/dares')[0], 401)

    def test_image_upload_review_and_publication_over_http(self):
        status, invite, _ = self.call(self.client, 'POST', '/api/admin/invites', {}, origin=True, token=server_module.ADMIN_TOKEN)
        self.assertEqual(status, 201)
        self.assertEqual(self.call(self.client, 'POST', '/api/invite/redeem', {'code':invite['code']}, origin=True)[0], 200)
        challenge = {'title':'Reto con foto','description':'Prueba','location':'Parque','latitude':31.6,'longitude':-106.4,'capacity':3,'rules_accepted':True}
        status, created, _ = self.call(self.client, 'POST', '/api/dares', challenge, origin=True)
        self.assertEqual(status, 201)
        image = Image.new('RGB', (40, 24), (20, 140, 90)); output=io.BytesIO(); image.save(output, format='PNG')
        payload = {'image':base64.b64encode(output.getvalue()).decode(),'alt_text':'Vista del parque','photo_rules_accepted':True}
        status, media, _ = self.call(self.client, 'POST', f"/api/dares/{created['id']}/media", payload, origin=True)
        self.assertEqual(status, 201, media)
        self.assertEqual(self.call(self.client, 'GET', f"/media/{media['id']}")[0], 404)
        status, private_image, headers = self.call(self.client, 'GET', f"/api/admin/media/{media['id']}", token=server_module.ADMIN_TOKEN)
        self.assertEqual(status, 200); self.assertEqual(headers['Content-Type'], 'image/webp')
        self.assertEqual(self.call(self.client, 'POST', f"/api/admin/dare/{created['id']}/approve", {}, origin=True, token=server_module.ADMIN_TOKEN)[0], 200)
        self.assertEqual(self.call(self.client, 'POST', f"/api/admin/media/{media['id']}/approve", {}, origin=True, token=server_module.ADMIN_TOKEN)[0], 200)
        status, public_image, _ = self.call(self.client, 'GET', f"/media/{media['id']}")
        self.assertEqual(status, 200); self.assertEqual(public_image, private_image)

    def test_real_http_rejects_cross_origin_posts(self):
        status, payload, _ = self.call(
            self.client, 'POST', '/api/invite/redeem', {'code': 'a' * 40},
            origin='https://attacker.example')
        self.assertEqual(status, 403)
        self.assertEqual(payload['error'], 'Same-origin request required')


if __name__ == '__main__':
    unittest.main(verbosity=2)
