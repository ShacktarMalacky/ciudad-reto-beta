"""Handler-level tests. Run: python3 -m unittest discover -s tests -v"""
import base64
import concurrent.futures
import hashlib
import io
import importlib.util
import io
import json
import os
import tempfile
import unittest
from PIL import Image
from contextlib import contextmanager
from email.message import Message
from pathlib import Path
from unittest.mock import patch

TMP = tempfile.TemporaryDirectory()
os.environ['DATABASE_PATH'] = str(Path(TMP.name) / 'test.db')
os.environ['MEDIA_DIR'] = str(Path(TMP.name) / 'media')
os.environ['SESSION_SECRET'] = 'test-key-only-not-production'
os.environ.pop('ADMIN_TOKEN', None)
SPEC = importlib.util.spec_from_file_location('city_server', Path(__file__).resolve().parents[1] / 'server.py')
server = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(server)
server.init()
ADMIN = 'test-admin-token-that-is-not-production'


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
    status, _, headers = request('GET', '/api/dares')
    assert status == 401
    return headers['Set-Cookie'].split(';')[0]


def issue_invite(expires_in_seconds=7 * 86400):
    server.ADMIN_TOKEN = ADMIN
    status, data, _ = request('POST', '/api/admin/invites', {'expires_in_seconds': expires_in_seconds}, token=ADMIN)
    assert status == 201, (status, data)
    return data


def grant_beta(cookie, code=None):
    invite = issue_invite() if code is None else None
    raw_code = code if code is not None else invite['code']
    status, data, _ = request('POST', '/api/invite/redeem', {'code': raw_code}, cookie=cookie)
    return status, data, invite


def make_dare(cookie, capacity=2):
    status, _, _ = grant_beta(cookie)
    assert status == 200
    status, data, _ = request('POST', '/api/dares', {
        'title': 'Ajedrez', 'description': 'Jugar en la plaza', 'location': 'Plaza central',
        'latitude': 31.61234, 'longitude': -106.42456, 'capacity': capacity, 'rules_accepted': True,
    }, cookie)
    assert status == 201, (status, data)
    return data['id']


def image_payload(color=(220, 40, 30), format='PNG', size=(32, 24), exif=None):
    image = Image.new('RGB', size, color)
    output = io.BytesIO()
    image.save(output, format=format, exif=exif or b'')
    return base64.b64encode(output.getvalue()).decode()


def approve_dare(dare_id):
    with server.connect() as c:
        c.execute("UPDATE dares SET status='approved' WHERE id=?", (dare_id,))


class ServerTest(unittest.TestCase):
    def setUp(self):
        with server.connect() as c:
            c.execute('DELETE FROM comments')
            c.execute('DELETE FROM participants')
            c.execute('DELETE FROM reports')
            c.execute('DELETE FROM media')
            c.execute('DELETE FROM moderation_audit')
            c.execute('DELETE FROM beta_grants')
            c.execute('DELETE FROM beta_invites')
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
        status, js, headers = request('GET', '/app.js')
        self.assertEqual(status, 200)
        self.assertIn(b'/api/invite/redeem', js)
        self.assertEqual(headers['Content-Type'], 'application/javascript; charset=utf-8')
        self.assertEqual(request('GET', '/missing.js')[0], 404)

    def test_closed_beta_blocks_api_until_invited(self):
        cookie = fresh_cookie()
        self.assertEqual(request('GET', '/api/dares', cookie=cookie)[0], 401)
        payload = {'title':'Reto','description':'Texto','location':'Plaza','latitude':1,'longitude':2,'capacity':2,'rules_accepted':True}
        self.assertEqual(request('POST', '/api/dares', payload, cookie)[0], 403)
        self.assertEqual(request('POST', '/api/dares/1/report', {'reason':'other'}, cookie)[0], 403)
        self.assertEqual(request('GET', '/api/dares/1/comments', cookie=cookie)[0], 401)

    def test_single_use_invite_grants_access_and_stores_only_hash(self):
        first, second = fresh_cookie(), fresh_cookie()
        invite = issue_invite()
        with server.connect() as c:
            stored = c.execute('SELECT code_hash FROM beta_invites WHERE id=?', (invite['id'],)).fetchone()['code_hash']
        self.assertEqual(stored, hashlib.sha256(invite['code'].encode()).hexdigest())
        self.assertNotEqual(stored, invite['code'])
        self.assertEqual(request('GET', '/api/dares', cookie=first)[0], 401)
        status, _, _ = grant_beta(first, invite['code'])
        self.assertEqual(status, 200)
        self.assertEqual(request('GET', '/api/dares', cookie=first)[0], 200)
        self.assertEqual(grant_beta(second, invite['code'])[0], 403)
        self.assertEqual(request('GET', '/api/dares', cookie=second)[0], 401)

    def test_invite_code_is_atomic_under_concurrent_redemption(self):
        invite = issue_invite()
        cookies = [fresh_cookie() for _ in range(6)]
        def redeem(cookie):
            return grant_beta(cookie, invite['code'])[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(redeem, cookies))
        self.assertEqual(results.count(200), 1)
        self.assertEqual(results.count(403), 5)
        with server.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM beta_grants').fetchone()[0], 1)

    def test_beta_grant_expires_and_can_be_reissued(self):
        cookie=fresh_cookie(); invite=issue_invite()
        self.assertEqual(grant_beta(cookie,invite['code'])[0],200)
        with server.connect() as c:c.execute('UPDATE beta_grants SET expires=?', (1,))
        self.assertEqual(request('GET','/api/dares',cookie=cookie)[0],401)
        replacement=issue_invite()
        self.assertEqual(grant_beta(cookie,replacement['code'])[0],200)
        self.assertEqual(request('GET','/api/dares',cookie=cookie)[0],200)

    def test_expired_and_revoked_invites_are_rejected(self):
        expired = issue_invite()
        with server.connect() as c:
            c.execute('UPDATE beta_invites SET expires=? WHERE id=?', (1, expired['id']))
        self.assertEqual(grant_beta(fresh_cookie(), expired['code'])[0], 403)
        revoked = issue_invite()
        self.assertEqual(request('POST', f"/api/admin/invites/{revoked['id']}/revoke", {}, token=ADMIN)[0], 200)
        self.assertEqual(grant_beta(fresh_cookie(), revoked['code'])[0], 403)
        self.assertEqual(request('POST', f"/api/admin/invites/{revoked['id']}/revoke", {}, token=ADMIN)[0], 404)

    def test_invite_admin_auth_expiry_bounds_and_bruteforce_limit(self):
        self.assertEqual(request('POST', '/api/admin/invites', {})[0], 503)
        server.ADMIN_TOKEN = ADMIN
        self.assertEqual(request('POST', '/api/admin/invites', {}, token='wrong')[0], 401)
        self.assertEqual(request('POST', '/api/admin/invites', {'expires_in_seconds':1}, token=ADMIN)[0], 400)
        cookie = fresh_cookie()
        for _ in range(5):
            self.assertEqual(request('POST','/api/invite/redeem',{'code':'x'*32},cookie)[0],403)
        self.assertEqual(request('POST','/api/invite/redeem',{'code':'x'*32},cookie)[0],429)

    def test_moderation_auth_transitions_and_audit(self):
        cookie = fresh_cookie(); dare = make_dare(cookie)
        server.ADMIN_TOKEN = ''
        self.assertEqual(request('GET', '/api/admin/queue')[0], 503)
        server.ADMIN_TOKEN = ADMIN
        self.assertEqual(request('GET', '/api/admin/queue', token='wrong')[0], 401)
        self.assertEqual(request('GET', '/api/admin/queue', token=ADMIN)[1]['dares'][0]['id'], dare)
        self.assertEqual(request('POST', f'/api/admin/dare/{dare}/approve', {}, token=ADMIN)[0], 200)
        self.assertEqual(request('POST', f'/api/admin/dare/{dare}/approve', {}, token=ADMIN)[0], 409)
        self.assertEqual(len(request('GET', '/api/dares', cookie=cookie)[1]), 1)
        self.assertEqual(request('POST', f'/api/admin/dare/{dare}/hide', {}, token=ADMIN)[0], 200)
        self.assertEqual(request('GET', '/api/dares', cookie=cookie)[1], [])
        audit = request('GET', '/api/admin/audit', token=ADMIN)[1]
        self.assertEqual([(x['action'], x['from_status'], x['to_status']) for x in audit], [('hide','approved','hidden'),('approve','pending','approved')])

    def test_create_and_comments_still_need_moderation(self):
        cookie = fresh_cookie(); dare = make_dare(cookie)
        self.assertEqual(request('GET', '/api/dares', cookie=cookie)[1], [])
        self.assertEqual(request('POST', f'/api/dares/{dare}/join', {}, cookie)[0], 404)
        approve_dare(dare)
        status, response, _ = request('POST', f'/api/dares/{dare}/comment', {'text':'Nos vemos'}, cookie)
        self.assertEqual(status, 200); self.assertEqual(response['status'], 'pending_review')
        self.assertEqual(request('GET', f'/api/dares/{dare}/comments', cookie=cookie)[1], [])
        with server.connect() as c:c.execute("UPDATE comments SET status='approved' WHERE dare_id=?", (dare,))
        self.assertEqual(request('GET', f'/api/dares/{dare}/comments', cookie=cookie)[1][0]['text'], 'Nos vemos')
        with server.connect() as c:c.execute("UPDATE dares SET status='hidden' WHERE id=?", (dare,))
        self.assertEqual(request('GET', f'/api/dares/{dare}/comments', cookie=cookie)[1], [])

    def test_invited_users_join_limits_and_public_location_precision(self):
        cookies = [fresh_cookie() for _ in range(8)]
        dare = make_dare(cookies[0], capacity=2)
        for cookie in cookies[1:]:self.assertEqual(grant_beta(cookie)[0], 200)
        approve_dare(dare)
        def join(cookie):return request('POST', f'/api/dares/{dare}/join', {}, cookie)[0]
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool: results=list(pool.map(join,cookies))
        self.assertEqual(results.count(200), 2); self.assertEqual(results.count(409), 6)
        public = request('GET','/api/dares',cookie=cookies[0])[1][0]
        self.assertEqual(public['latitude'],31.612); self.assertEqual(public['longitude'],-106.425)

    def test_image_upload_is_private_sanitized_and_manual_reviewed(self):
        cookie = fresh_cookie(); dare = make_dare(cookie)
        exif = Image.Exif(); exif[270] = 'private camera location note'
        payload = {'image': image_payload(format='JPEG', exif=exif), 'alt_text': 'Una pelota roja en el parque', 'photo_rules_accepted': True}
        missing_consent = {'image': image_payload(), 'alt_text':'Una imagen'}
        self.assertEqual(request('POST', f'/api/dares/{dare}/media', missing_consent, cookie)[0], 400)
        too_large = {'image':base64.b64encode(b'x'*(server.MAX_IMAGE_BYTES+1)).decode(),'alt_text':'Archivo grande','photo_rules_accepted':True}
        self.assertEqual(request('POST', f'/api/dares/{dare}/media', too_large, cookie)[0], 400)
        status, result, _ = request('POST', f'/api/dares/{dare}/media', payload, cookie)
        self.assertEqual(status, 201, result)
        self.assertEqual(result['status'], 'pending_review')
        self.assertEqual(request('GET', f"/media/{result['id']}")[0], 404)
        server.ADMIN_TOKEN = ADMIN
        queue = request('GET', '/api/admin/queue', token=ADMIN)[1]
        self.assertEqual(queue['images'][0]['alt_text'], payload['alt_text'])
        self.assertEqual(request('GET', f"/api/admin/media/{result['id']}")[0], 401)
        status, private_bytes, headers = request('GET', f"/api/admin/media/{result['id']}", token=ADMIN)
        self.assertEqual(status, 200); self.assertEqual(headers['Content-Type'], 'image/webp')
        decoded = Image.open(io.BytesIO(private_bytes))
        self.assertEqual(decoded.format, 'WEBP'); self.assertEqual(decoded.size, (32, 24))
        self.assertEqual(len(decoded.getexif()), 0)
        self.assertEqual(request('POST', f'/api/admin/media/{result["id"]}/approve', {}, token=ADMIN)[0], 200)
        self.assertEqual(request('GET', f"/media/{result['id']}")[0], 404)  # parent challenge is still pending
        approve_dare(dare)
        status, public_bytes, _ = request('GET', f"/media/{result['id']}")
        self.assertEqual(status, 200); self.assertEqual(public_bytes, private_bytes)
        listing = request('GET', '/api/dares', cookie=cookie)[1]
        self.assertEqual(listing[0]['images'][0]['id'], result['id'])
        self.assertEqual(listing[0]['images'][0]['alt_text'], payload['alt_text'])
        with server.connect() as c:file_key=c.execute('SELECT file_key FROM media WHERE id=?',(result['id'],)).fetchone()['file_key']
        self.assertEqual(request('POST', f'/api/admin/media/{result["id"]}/hide', {}, token=ADMIN)[0], 200)
        self.assertFalse(server.media_path(file_key).exists())
        self.assertEqual(request('GET', f"/media/{result['id']}")[0], 404)

    def test_image_storage_quotas_are_enforced_atomically(self):
        cookie=fresh_cookie(); dare=make_dare(cookie)
        payload={'image':image_payload(),'alt_text':'Foto de prueba','photo_rules_accepted':True}
        with patch.object(server,'MAX_MEDIA_PER_VISITOR_BYTES',1):
            self.assertEqual(request('POST',f'/api/dares/{dare}/media',payload,cookie)[0],413)
        with patch.object(server,'MAX_MEDIA_STORAGE_BYTES',1):
            self.assertEqual(request('POST',f'/api/dares/{dare}/media',payload,cookie)[0],507)
        with server.connect() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM media').fetchone()[0],0)

    def test_hiding_or_rejecting_challenge_removes_all_attached_media(self):
        cookie=fresh_cookie(); dare=make_dare(cookie)
        payload={'image':image_payload(),'alt_text':'Foto del reto','photo_rules_accepted':True}
        status,image,_=request('POST',f'/api/dares/{dare}/media',payload,cookie)
        self.assertEqual(status,201)
        server.ADMIN_TOKEN=ADMIN
        self.assertEqual(request('POST',f'/api/admin/dare/{dare}/approve',{},token=ADMIN)[0],200)
        with server.connect() as c:
            row=c.execute('SELECT file_key FROM media WHERE id=?',(image['id'],)).fetchone()
            file_path=server.media_path(row['file_key'])
        self.assertTrue(file_path.exists())
        self.assertEqual(request('POST',f'/api/admin/dare/{dare}/hide',{},token=ADMIN)[0],200)
        self.assertFalse(file_path.exists())
        with server.connect() as c:
            status=c.execute('SELECT status FROM media WHERE id=?',(image['id'],)).fetchone()['status']
            action=c.execute("SELECT action FROM moderation_audit WHERE object_type='media' AND object_id=? ORDER BY id DESC",(image['id'],)).fetchone()['action']
        self.assertEqual(status,'hidden'); self.assertEqual(action,'parent_hidden')

    def test_image_upload_owner_type_limits_and_rejection_cleanup(self):
        owner, other = fresh_cookie(), fresh_cookie()
        dare = make_dare(owner)
        self.assertEqual(grant_beta(other)[0], 200)
        payload = {'image': image_payload(), 'alt_text': 'Foto del parque', 'photo_rules_accepted': True}
        self.assertEqual(request('POST', f'/api/dares/{dare}/media', payload, other)[0], 404)
        self.assertEqual(request('POST', f'/api/dares/{dare}/media', {'image':base64.b64encode(b'<svg/>').decode(),'alt_text':'SVG'}, owner)[0], 400)
        ids=[]
        for _ in range(3):
            status, result, _ = request('POST', f'/api/dares/{dare}/media', payload, owner)
            self.assertEqual(status, 201, result); ids.append(result['id'])
        self.assertEqual(request('POST', f'/api/dares/{dare}/media', payload, owner)[0], 409)
        server.ADMIN_TOKEN=ADMIN
        with server.connect() as c:file_key=c.execute('SELECT file_key FROM media WHERE id=?',(ids[0],)).fetchone()['file_key']
        self.assertEqual(request('POST', f'/api/admin/media/{ids[0]}/reject', {}, token=ADMIN)[0], 200)
        self.assertFalse(server.media_path(file_key).exists())
        self.assertEqual(request('GET', f'/api/admin/media/{ids[0]}', token=ADMIN)[0], 404)

    def test_production_requires_persistent_media_directory_setting(self):
        with patch.object(server, 'PRODUCTION', True), patch.object(server, 'SECRET', 's'*48), patch.object(server, 'ADMIN_TOKEN', 'a'*48), patch.dict(os.environ, {'COOKIE_SECURE':'1'}, clear=False):
            os.environ.pop('MEDIA_DIR', None)
            with self.assertRaises(SystemExit): server.validate_config()
            with patch.dict(os.environ, {'MEDIA_DIR':str(Path(TMP.name)/'persist-media')}):
                server.validate_config()
            with patch.dict(os.environ, {'MEDIA_DIR':str(server.ROOT/'static')}), patch.object(server,'MEDIA_DIR',server.ROOT/'static'):
                with self.assertRaises(SystemExit): server.validate_config()

    def test_reports_visible_to_moderator(self):
        cookie = fresh_cookie(); dare=make_dare(cookie); approve_dare(dare)
        self.assertEqual(request('POST',f'/api/dares/{dare}/report',{'reason':'unsafe'},cookie)[0],200)
        server.ADMIN_TOKEN=ADMIN
        self.assertEqual(request('GET','/api/admin/queue',token=ADMIN)[1]['reports'][0]['reason'],'unsafe')

    def test_cross_origin_is_rejected_and_production_needs_secrets(self):
        cookie=fresh_cookie(); grant_beta(cookie)
        payload={'title':'Reto','description':'Texto','location':'Plaza','latitude':1,'longitude':2,'capacity':2,'rules_accepted':True}
        self.assertEqual(request('POST','/api/dares',payload,cookie,origin='https://evil.example')[0],403)
        with patch.dict(os.environ, {'APP_ENV':'production','SESSION_SECRET':'short','ADMIN_TOKEN':'short','COOKIE_SECURE':'1'}):
            with patch.object(server, 'PRODUCTION', True), patch.object(server, 'SECRET', 'short'), patch.object(server, 'ADMIN_TOKEN', 'short'):
                with self.assertRaises(SystemExit):server.validate_config()

    def test_does_not_report_success_when_commit_fails(self):
        cookie=fresh_cookie(); grant_beta(cookie)
        original_connect=server.connect
        class BrokenCommit:
            def __init__(self, connection): self.connection = connection
            @property
            def in_transaction(self): return self.connection.in_transaction
            def commit(self): raise server.sqlite3.OperationalError('simulated commit failure')
            def rollback(self): return self.connection.rollback()
            def __getattr__(self, key): return getattr(self.connection, key)
        @contextmanager
        def failing_connect():
            with original_connect() as connection:
                yield BrokenCommit(connection)
        payload={'title':'Reto','description':'Texto','location':'Plaza','latitude':1,'longitude':2,'capacity':2,'rules_accepted':True}
        with patch.object(server,'connect',failing_connect):self.assertEqual(request('POST','/api/dares',payload,cookie)[0],500)
        self.assertEqual(request('GET','/api/dares',cookie=cookie)[1],[])


if __name__ == '__main__':
    unittest.main(verbosity=2)
