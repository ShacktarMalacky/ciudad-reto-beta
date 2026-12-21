"""Handler-level tests, run with: python3 -m unittest discover -s tests -v"""
import concurrent.futures
import importlib.util
import io
import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from email.message import Message
from pathlib import Path
from unittest.mock import patch

TMP = tempfile.TemporaryDirectory()
os.environ['DATABASE_PATH'] = str(Path(TMP.name) / 'test.db')
os.environ['SESSION_SECRET'] = 'test-key-only-not-production'
os.environ.pop('ADMIN_TOKEN', None)
SPEC = importlib.util.spec_from_file_location('city_server', Path(__file__).resolve().parents[1] / 'server.py')
server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(server)
server.init()


def request(method, path, data=None, cookie=None, origin='http://localhost', token=None):
    handler = server.Handler.__new__(server.Handler)
    handler.request_version = 'HTTP/1.1'
    handler.command = method
    handler.path = path
    handler.requestline = f'{method} {path} HTTP/1.1'
    handler.headers = Message()
    handler.headers['Host'] = 'localhost'
    handler.headers['Content-Type'] = 'application/json'
    if cookie:
        handler.headers['Cookie'] = cookie
    if origin:
        handler.headers['Origin'] = origin
    if token:
        handler.headers['Authorization'] = 'Bearer ' + token
    payload = json.dumps(data).encode() if data is not None else b''
    if payload:
        handler.headers['Content-Length'] = str(len(payload))
    handler.rfile, handler.wfile = io.BytesIO(payload), io.BytesIO()
    handler.client_address = ('127.0.0.1', 0)
    getattr(handler, 'do_' + method)()
    head, body = handler.wfile.getvalue().split(b'\r\n\r\n', 1)
    lines = head.decode().split('\r\n')
    try:
        result = json.loads(body)
    except (UnicodeDecodeError, json.JSONDecodeError):
        result = body
    return int(lines[0].split()[1]), result, dict(line.split(': ', 1) for line in lines[1:])


def fresh_cookie():
    return request('GET', '/api/dares')[2]['Set-Cookie'].split(';')[0]


def make_dare(cookie, capacity=2):
    status, data, _ = request('POST', '/api/dares', {
        'title': 'Ajedrez', 'description': 'Jugar en la plaza', 'location': 'Plaza central',
        'latitude': 31.61234, 'longitude': -106.42456, 'capacity': capacity, 'rules_accepted': True,
    }, cookie)
    assert status == 201, (status, data)
    return data['id']


def approve_dare(dare_id):
    with server.connect() as c:
        c.execute("UPDATE dares SET status='approved' WHERE id=?", (dare_id,))


class ServerTest(unittest.TestCase):
    def setUp(self):
        with server.connect() as c:
            c.execute('DELETE FROM comments')
            c.execute('DELETE FROM participants')
            c.execute('DELETE FROM reports')
            c.execute('DELETE FROM moderation_audit')
            c.execute('DELETE FROM rate_events')
            c.execute('DELETE FROM dares')
        server.ADMIN_TOKEN = ''

    def test_static_assets_and_security_headers(self):
        status, html, headers = request('GET', '/')
        self.assertEqual(status, 200)
        self.assertIn(b'/app.js', html)
        self.assertIn(b'/style.css', html)
        self.assertIn('frame-ancestors \'none\'', headers['Content-Security-Policy'])
        self.assertIn("script-src 'self' https://unpkg.com", headers['Content-Security-Policy'])
        self.assertNotIn("style-src 'self' 'unsafe-inline'", headers['Content-Security-Policy'])
        self.assertIn("style-src-attr 'unsafe-inline'", headers['Content-Security-Policy'])
        status, js, headers = request('GET', '/app.js')
        self.assertEqual(status, 200)
        self.assertIn(b"/api/dares", js)
        self.assertEqual(headers['Content-Type'], 'application/javascript; charset=utf-8')
        self.assertEqual(request('GET', '/missing.js')[0], 404)

    def test_same_origin_and_json_are_required(self):
        cookie = fresh_cookie()
        data = {'title': 'Reto', 'description': 'Texto', 'location': 'Plaza', 'latitude': 1, 'longitude': 2, 'capacity': 2, 'rules_accepted': True}
        self.assertEqual(request('POST', '/api/dares', data, cookie, origin='https://evil.example')[0], 403)
        self.assertEqual(request('POST', '/api/dares', data, cookie, origin=None)[0], 403)
        status, _, _ = request('POST', '/api/dares', data, cookie)
        self.assertEqual(status, 201)

    def test_new_dares_and_comments_are_hidden_until_approved(self):
        cookie = fresh_cookie()
        dare = make_dare(cookie)
        self.assertEqual(request('GET', '/api/dares')[1], [])
        self.assertEqual(request('POST', f'/api/dares/{dare}/join', {}, cookie)[0], 404)
        with server.connect() as c:
            c.execute("UPDATE dares SET status='approved' WHERE id=?", (dare,))
        status, response, _ = request('POST', f'/api/dares/{dare}/comment', {'text': 'Nos vemos'}, cookie)
        self.assertEqual(status, 200)
        self.assertEqual(response['status'], 'pending_review')
        self.assertEqual(request('GET', f'/api/dares/{dare}/comments')[1], [])
        with server.connect() as c:
            c.execute("UPDATE comments SET status='approved' WHERE dare_id=?", (dare,))
        self.assertEqual(request('GET', f'/api/dares/{dare}/comments')[1][0]['text'], 'Nos vemos')

    def test_join_capacity_and_simultaneous_requests(self):
        cookies = [fresh_cookie() for _ in range(10)]
        dare = make_dare(cookies[0], capacity=2)
        approve_dare(dare)
        def join(cookie):
            return request('POST', f'/api/dares/{dare}/join', {}, cookie)[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            results = list(pool.map(join, cookies))
        self.assertEqual(results.count(200), 2)
        self.assertEqual(results.count(409), 8)
        self.assertEqual(request('GET', '/api/dares')[1][0]['joined'], 2)

    def test_moderation_auth_queue_and_hiding(self):
        cookie = fresh_cookie()
        dare = make_dare(cookie)
        self.assertEqual(request('GET', '/api/admin/queue')[0], 503)
        self.assertEqual(request('POST', '/api/admin/audit', {}, token='unused')[0], 503)
        token = 'test-admin-token-that-is-not-production'
        server.ADMIN_TOKEN = token
        self.assertEqual(request('GET', '/api/admin/queue', token='wrong')[0], 401)
        self.assertEqual(request('GET', '/api/admin/queue', token=token)[1]['dares'][0]['id'], dare)
        self.assertEqual(request('POST', f'/api/admin/dare/{dare}/approve', {}, token=token)[0], 200)
        self.assertEqual(request('POST', f'/api/admin/dare/{dare}/approve', {}, token=token)[0], 409)
        self.assertEqual(len(request('GET', '/api/dares')[1]), 1)
        self.assertEqual(request('POST', f'/api/admin/dare/{dare}/hide', {}, token=token)[0], 200)
        self.assertEqual(request('GET', '/api/dares')[1], [])
        audit = request('GET', '/api/admin/audit', token=token)[1]
        self.assertEqual([(x['action'], x['from_status'], x['to_status']) for x in audit], [
            ('hide', 'approved', 'hidden'), ('approve', 'pending', 'approved')])
        self.assertTrue(all(x['actor'] == 'admin' for x in audit))

    def test_reports_visible_to_moderator(self):
        cookie = fresh_cookie(); dare = make_dare(cookie); approve_dare(dare)
        self.assertEqual(request('POST', f'/api/dares/{dare}/report', {'reason': 'unsafe'}, cookie)[0], 200)
        server.ADMIN_TOKEN = 'test-admin-token-that-is-not-production'
        queue = request('GET', '/api/admin/queue', token=server.ADMIN_TOKEN)[1]
        self.assertEqual(queue['reports'][0]['reason'], 'unsafe')

    def test_validation_rate_limit_and_expired_cookie(self):
        cookie = fresh_cookie()
        invalid = {'title': 'x', 'description': 'x', 'location': 'x', 'latitude': float('nan'), 'longitude': 0, 'capacity': 2, 'rules_accepted': True}
        self.assertEqual(request('POST', '/api/dares', invalid, cookie)[0], 400)
        without_attestation = {'title': 'x', 'description': 'x', 'location': 'x', 'latitude': 0, 'longitude': 0, 'capacity': 2}
        self.assertEqual(request('POST', '/api/dares', without_attestation, cookie)[0], 400)
        for i in range(3):
            status, _, _ = request('POST', '/api/dares', {**without_attestation, 'title': f'Reto {i}', 'rules_accepted': True}, cookie)
            self.assertEqual(status, 201)
        self.assertEqual(request('POST', '/api/dares', {**without_attestation, 'rules_accepted': True}, cookie)[0], 429)
        self.assertEqual(request('GET', '/api/dares', cookie='visitor=bad.expired.sig')[2].get('Set-Cookie') is not None, True)

    def test_does_not_claim_success_when_commit_fails(self):
        cookie = fresh_cookie()
        original_connect = server.connect
        @contextmanager
        def failing_connect():
            with original_connect() as connection:
                yield connection
                raise server.sqlite3.OperationalError('simulated commit failure')
        payload = {'title': 'Reto', 'description': 'Texto', 'location': 'Plaza', 'latitude': 1, 'longitude': 2, 'capacity': 2, 'rules_accepted': True}
        with patch.object(server, 'connect', failing_connect):
            self.assertEqual(request('POST', '/api/dares', payload, cookie)[0], 500)
        self.assertEqual(request('GET', '/api/dares')[1], [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
