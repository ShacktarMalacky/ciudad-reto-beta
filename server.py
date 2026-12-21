"""Ciudad Reto prototype: moderated, anonymous closed-beta foundation."""
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
DB = os.getenv('DATABASE_PATH', str(ROOT / 'retos.db'))
SECRET = os.getenv('SESSION_SECRET', 'development-only-do-not-expose')
ADMIN_TOKEN = os.getenv('ADMIN_TOKEN', '')
PRODUCTION = os.getenv('APP_ENV', '').lower() == 'production'
SESSION_TTL = 30 * 24 * 60 * 60
MAX_BODY = 8192
RATE_LIMITS = {'create': (3, 3600), 'join': (10, 3600), 'comment': (10, 3600), 'report': (5, 3600), 'invite_redeem': (5, 3600)}
os.makedirs(os.path.dirname(os.path.abspath(DB)), exist_ok=True)


@contextmanager
def connect():
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def init():
    with connect() as c:
        c.executescript('''
        CREATE TABLE IF NOT EXISTS dares(
          id INTEGER PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL,
          location TEXT NOT NULL, latitude REAL NOT NULL, longitude REAL NOT NULL,
          capacity INTEGER NOT NULL, created INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
        );
        CREATE TABLE IF NOT EXISTS participants(
          dare_id INTEGER NOT NULL REFERENCES dares(id), uid TEXT NOT NULL,
          PRIMARY KEY(dare_id,uid)
        );
        CREATE TABLE IF NOT EXISTS comments(
          id INTEGER PRIMARY KEY,dare_id INTEGER NOT NULL REFERENCES dares(id),
          text TEXT NOT NULL, created INTEGER NOT NULL, status TEXT NOT NULL DEFAULT 'pending'
        );
        CREATE TABLE IF NOT EXISTS reports(
          id INTEGER PRIMARY KEY, dare_id INTEGER NOT NULL REFERENCES dares(id),
          uid TEXT NOT NULL, reason TEXT NOT NULL, created INTEGER NOT NULL,
          status TEXT NOT NULL DEFAULT 'open', UNIQUE(dare_id,uid)
        );
        CREATE TABLE IF NOT EXISTS rate_events(
          id INTEGER PRIMARY KEY, uid TEXT NOT NULL, action TEXT NOT NULL, created INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS rate_events_lookup ON rate_events(uid,action,created);
        CREATE TABLE IF NOT EXISTS moderation_audit(
          id INTEGER PRIMARY KEY, object_type TEXT NOT NULL, object_id INTEGER NOT NULL,
          action TEXT NOT NULL, from_status TEXT NOT NULL, to_status TEXT NOT NULL,
          actor TEXT NOT NULL DEFAULT 'admin', created INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS beta_invites(
          id INTEGER PRIMARY KEY, code_hash TEXT NOT NULL UNIQUE, created INTEGER NOT NULL,
          expires INTEGER NOT NULL, redeemed_uid TEXT, redeemed_at INTEGER, revoked INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS beta_grants(
          uid TEXT PRIMARY KEY, invite_id INTEGER NOT NULL REFERENCES beta_invites(id),
          created INTEGER NOT NULL, expires INTEGER NOT NULL
        );
        ''')
        # Upgrade the earlier prototype without losing its local test data.
        for table in ('dares', 'comments'):
            cols = {row['name'] for row in c.execute(f'PRAGMA table_info({table})')}
            if 'status' not in cols:
                c.execute(f"ALTER TABLE {table} ADD COLUMN status TEXT NOT NULL DEFAULT 'approved'")


def parse_text(obj, key, limit):
    value = obj.get(key)
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= limit:
        raise ValueError('Invalid field: ' + key)
    return value.strip()


def new_session():
    uid = secrets.token_hex(16)
    expires = str(int(time.time()) + SESSION_TTL)
    signed = uid + '.' + expires
    sig = hmac.new(SECRET.encode(), signed.encode(), hashlib.sha256).hexdigest()
    return uid, signed + '.' + sig


def valid_session(raw):
    try:
        uid, expires, sig = raw.split('.', 2)
        signed = uid + '.' + expires
        expected = hmac.new(SECRET.encode(), signed.encode(), hashlib.sha256).hexdigest()
        if (not re.fullmatch(r'[0-9a-f]{32}', uid) or not re.fullmatch(r'\d{10}', expires)
                or int(expires) < int(time.time()) or not hmac.compare_digest(sig, expected)):
            return None
        return uid
    except (AttributeError, ValueError):
        return None


class Handler(BaseHTTPRequestHandler):
    server_version = 'CityDare/0.2'

    def log_message(self, fmt, *args):
        # Avoid writing request paths, user text, or secrets to access logs.
        pass

    def send(self, status, data, ctype='application/json; charset=utf-8', cookie=None):
        active_conn = getattr(self, '_active_conn', None)
        if active_conn is not None:
            try:
                if active_conn.in_transaction:
                    active_conn.commit()
            except sqlite3.Error:
                try:
                    active_conn.rollback()
                except sqlite3.Error:
                    pass
                status, data = 500, {'error': 'Database error'}
            finally:
                self._active_conn = None
        if isinstance(data, (dict, list)):
            data = json.dumps(data, ensure_ascii=False).encode()
        elif isinstance(data, str):
            data = data.encode()
        self.send_response(status)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'strict-origin-when-cross-origin')
        self.send_header('Permissions-Policy', 'camera=(), microphone=(), geolocation=(self)')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' https://unpkg.com; style-src 'self' https://unpkg.com; style-src-attr 'unsafe-inline'; img-src 'self' data: https://tile.openstreetmap.org; connect-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'")
        self.send_header('Cache-Control', 'no-store')
        if os.getenv('COOKIE_SECURE') == '1':
            self.send_header('Strict-Transport-Security', 'max-age=31536000')
        if cookie:
            flags = '; HttpOnly; Path=/; SameSite=Strict; Max-Age=' + str(SESSION_TTL)
            if os.getenv('COOKIE_SECURE') == '1':
                flags += '; Secure'
            self.send_header('Set-Cookie', 'visitor=' + cookie + flags)
        self.end_headers()
        self.wfile.write(data)

    def visitor(self):
        parsed = SimpleCookie()
        try:
            parsed.load(self.headers.get('Cookie', ''))
            raw = parsed['visitor'].value if 'visitor' in parsed else ''
        except Exception:
            raw = ''
        uid = valid_session(raw)
        if uid:
            return uid, None
        return new_session()

    def admin_ok(self):
        if not ADMIN_TOKEN:
            return False, self.send(503, {'error': 'Moderation is not configured'})
        header = self.headers.get('Authorization', '')
        supplied = header[7:] if header.startswith('Bearer ') else ''
        if not hmac.compare_digest(supplied, ADMIN_TOKEN):
            return False, self.send(401, {'error': 'Unauthorized'})
        return True, None

    def has_beta_access(self, conn, uid):
        row = conn.execute('SELECT expires FROM beta_grants WHERE uid=?', (uid,)).fetchone()
        return bool(row and row['expires'] > int(time.time()))

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == '/':
            return self.send(200, (ROOT / 'static' / 'index.html').read_bytes(), 'text/html; charset=utf-8')
        static_files = {'/app.js': 'application/javascript; charset=utf-8', '/style.css': 'text/css; charset=utf-8'}
        if path in static_files:
            return self.send(200, (ROOT / 'static' / path[1:]).read_bytes(), static_files[path])
        if path == '/api/dares':
            uid, cookie = self.visitor()
            with connect() as c:
                if not self.has_beta_access(c, uid):
                    return self.send(401, {'error': 'Invite required'}, cookie=cookie)
                rows = c.execute('''SELECT d.id,d.title,d.description,d.location,ROUND(d.latitude,3) AS latitude,ROUND(d.longitude,3) AS longitude,d.capacity,d.created,d.status,
                  (SELECT count(*) FROM participants p WHERE p.dare_id=d.id) AS joined,
                  EXISTS(SELECT 1 FROM participants p WHERE p.dare_id=d.id AND p.uid=?) AS mine
                  FROM dares d WHERE d.status='approved' ORDER BY d.id DESC LIMIT 200''', (uid,)).fetchall()
            return self.send(200, [dict(r) for r in rows], cookie=cookie)
        match = re.fullmatch(r'/api/dares/(\d+)/comments', path)
        if match:
            uid, cookie = self.visitor()
            with connect() as c:
                if not self.has_beta_access(c, uid):
                    return self.send(401, {'error': 'Invite required'}, cookie=cookie)
                rows = c.execute('''SELECT c.text,c.created FROM comments c
                  WHERE c.dare_id=? AND c.status='approved'
                    AND EXISTS(SELECT 1 FROM dares d WHERE d.id=c.dare_id AND d.status='approved')
                  ORDER BY c.id DESC LIMIT 50''', (int(match[1]),)).fetchall()
            return self.send(200, [dict(r) for r in rows], cookie=cookie)
        if path in ('/api/admin/queue', '/api/admin/audit'):
            ok, result = self.admin_ok()
            if not ok:
                return result
            with connect() as c:
                if path == '/api/admin/audit':
                    rows = c.execute('''SELECT object_type,object_id,action,from_status,to_status,actor,created
                      FROM moderation_audit ORDER BY id DESC LIMIT 100''').fetchall()
                    return self.send(200, [dict(x) for x in rows])
                dares = c.execute("SELECT id,title,description,location,latitude,longitude,capacity,created FROM dares WHERE status='pending' ORDER BY id LIMIT 100").fetchall()
                comments = c.execute("SELECT id,dare_id,text,created FROM comments WHERE status='pending' ORDER BY id LIMIT 100").fetchall()
                reports = c.execute("SELECT id,dare_id,reason,created FROM reports WHERE status='open' ORDER BY id LIMIT 100").fetchall()
            return self.send(200, {'dares': [dict(x) for x in dares], 'comments': [dict(x) for x in comments], 'reports': [dict(x) for x in reports]})
        return self.send(404, {'error': 'Not found'})

    def origin_allowed(self):
        origin = self.headers.get('Origin', '')
        if not origin or urlsplit(origin).netloc != self.headers.get('Host', ''):
            return False
        if urlsplit(origin).scheme not in ('http', 'https'):
            return False
        if os.getenv('COOKIE_SECURE') == '1' and urlsplit(origin).scheme != 'https':
            return False
        return True

    def allowed_rate(self, conn, uid, action, now):
        maximum, window = RATE_LIMITS[action]
        conn.execute('DELETE FROM rate_events WHERE created < ?', (now - 86400,))
        count = conn.execute('SELECT count(*) FROM rate_events WHERE uid=? AND action=? AND created>?', (uid, action, now-window)).fetchone()[0]
        if count >= maximum:
            return False
        conn.execute('INSERT INTO rate_events(uid,action,created) VALUES(?,?,?)', (uid, action, now))
        return True

    def do_POST(self):
        if not self.origin_allowed():
            return self.send(403, {'error': 'Same-origin request required'})
        if self.headers.get_content_type() != 'application/json':
            return self.send(415, {'error': 'JSON required'})
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if length < 1 or length > MAX_BODY:
                raise ValueError('Invalid body size')
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict):
                raise ValueError('Invalid request')
        except (ValueError, json.JSONDecodeError):
            return self.send(400, {'error': 'Invalid JSON request'})

        path = urlsplit(self.path).path
        admin_match = re.fullmatch(r'/api/admin/(dare|comment|report)/(\d+)/(approve|reject|hide|resolve)', path)
        invite_revoke = re.fullmatch(r'/api/admin/invites/(\d+)/revoke', path)
        if path in ('/api/admin/queue', '/api/admin/audit'):
            ok, result = self.admin_ok()
            if not ok:
                return result
            return self.send(405, {'error': 'Use GET for this moderation endpoint'})
        if path == '/api/admin/invites':
            ok, result = self.admin_ok()
            if not ok:
                return result
            try:
                expires_in = int(payload.get('expires_in_seconds', 7 * 86400))
            except (ValueError, TypeError):
                return self.send(400, {'error': 'Invalid expiry'})
            if not 3600 <= expires_in <= 30 * 86400:
                return self.send(400, {'error': 'Invite expiry must be 1 to 30 days'})
            code = secrets.token_urlsafe(32)
            now = int(time.time())
            with connect() as c:
                cur = c.execute('INSERT INTO beta_invites(code_hash,created,expires) VALUES(?,?,?)',
                                (hashlib.sha256(code.encode()).hexdigest(), now, now + expires_in))
            # Raw token is returned once, only after authenticating the administrator.
            return self.send(201, {'id': cur.lastrowid, 'code': code, 'expires': now + expires_in, 'uses': 1})
        if invite_revoke:
            ok, result = self.admin_ok()
            if not ok:
                return result
            with connect() as c:
                cur = c.execute('UPDATE beta_invites SET revoked=1 WHERE id=? AND redeemed_uid IS NULL AND revoked=0',
                                (int(invite_revoke.group(1)),))
            if not cur.rowcount:
                return self.send(404, {'error': 'Active unused invite not found'})
            return self.send(200, {'ok': True})
        if admin_match:
            ok, result = self.admin_ok()
            if not ok:
                return result
            kind, object_id, action = admin_match.group(1), int(admin_match.group(2)), admin_match.group(3)
            transitions = {
                'dare': {'approve': ('pending', 'approved'), 'reject': ('pending', 'rejected'), 'hide': ('approved', 'hidden')},
                'comment': {'approve': ('pending', 'approved'), 'reject': ('pending', 'rejected')},
                'report': {'resolve': ('open', 'resolved')},
            }
            if action not in transitions[kind]:
                return self.send(404, {'error': 'Not found'})
            table = {'dare': 'dares', 'comment': 'comments', 'report': 'reports'}[kind]
            old_status, new_status = transitions[kind][action]
            with connect() as c:
                c.execute('BEGIN IMMEDIATE')
                current = c.execute(f'SELECT status FROM {table} WHERE id=?', (object_id,)).fetchone()
                if not current:
                    return self.send(404, {'error': 'Not found'})
                if current['status'] != old_status:
                    return self.send(409, {'error': 'Invalid moderation state transition'})
                c.execute(f'UPDATE {table} SET status=? WHERE id=?', (new_status, object_id))
                c.execute('''INSERT INTO moderation_audit(object_type,object_id,action,from_status,to_status,actor,created)
                  VALUES(?,?,?,?,?,'admin',?)''', (kind, object_id, action, old_status, new_status, int(time.time())))
            return self.send(200, {'ok': True, 'status': new_status})

        uid, cookie = self.visitor()
        now = int(time.time())
        try:
            with connect() as c:
                self._active_conn = c
                c.execute('BEGIN IMMEDIATE')
                if path == '/api/invite/redeem':
                    if not self.allowed_rate(c, uid, 'invite_redeem', now):
                        return self.send(429, {'error': 'Too many attempts; try later'}, cookie=cookie)
                    raw_code = payload.get('code')
                    if not isinstance(raw_code, str) or not 20 <= len(raw_code.strip()) <= 128:
                        return self.send(400, {'error': 'Invalid invite'}, cookie=cookie)
                    code_hash = hashlib.sha256(raw_code.strip().encode()).hexdigest()
                    invite = c.execute('SELECT id,expires,revoked,redeemed_uid FROM beta_invites WHERE code_hash=?',
                                       (code_hash,)).fetchone()
                    if not invite or invite['revoked'] or invite['redeemed_uid'] or invite['expires'] <= now:
                        return self.send(403, {'error': 'Invalid, expired, or already used invite'}, cookie=cookie)
                    cur = c.execute('''UPDATE beta_invites SET redeemed_uid=?,redeemed_at=?
                      WHERE id=? AND redeemed_uid IS NULL AND revoked=0 AND expires>?''',
                                    (uid, now, invite['id'], now))
                    if cur.rowcount != 1:
                        return self.send(403, {'error': 'Invalid, expired, or already used invite'}, cookie=cookie)
                    c.execute('''INSERT INTO beta_grants(uid,invite_id,created,expires) VALUES(?,?,?,?)
                      ON CONFLICT(uid) DO UPDATE SET invite_id=excluded.invite_id,
                      created=excluded.created,expires=excluded.expires''',
                              (uid, invite['id'], now, invite['expires']))
                    return self.send(200, {'ok': True, 'expires': invite['expires']}, cookie=cookie)

                if not self.has_beta_access(c, uid):
                    return self.send(403, {'error': 'Invite required'}, cookie=cookie)

                if path == '/api/dares':
                    if not self.allowed_rate(c, uid, 'create', now):
                        return self.send(429, {'error': 'Rate limit reached'}, cookie=cookie)
                    title = parse_text(payload, 'title', 100)
                    desc = parse_text(payload, 'description', 500)
                    loc = parse_text(payload, 'location', 150)
                    lat_value, lon_value, cap_value = payload.get('latitude'), payload.get('longitude'), payload.get('capacity')
                    if isinstance(lat_value, bool) or isinstance(lon_value, bool) or isinstance(cap_value, bool):
                        raise ValueError('Invalid numbers')
                    lat, lon, cap = float(lat_value), float(lon_value), int(cap_value)
                    if (not math.isfinite(lat) or not math.isfinite(lon) or not -90 <= lat <= 90
                            or not -180 <= lon <= 180 or cap != float(cap_value) or not 2 <= cap <= 100
                            or payload.get('rules_accepted') is not True):
                        raise ValueError('Invalid location, capacity, or missing safety attestation')
                    cur = c.execute('''INSERT INTO dares(title,description,location,latitude,longitude,capacity,created,status)
                      VALUES(?,?,?,?,?,?,?,'pending')''', (title, desc, loc, lat, lon, cap, now))
                    return self.send(201, {'id': cur.lastrowid, 'status': 'pending_review'}, cookie=cookie)

                match = re.fullmatch(r'/api/dares/(\d+)/(join|comment|report)', path)
                if not match:
                    return self.send(404, {'error': 'Not found'}, cookie=cookie)
                dare_id, action = int(match[1]), match[2]
                if not self.allowed_rate(c, uid, action, now):
                    return self.send(429, {'error': 'Rate limit reached'}, cookie=cookie)
                if action == 'report':
                    reason = payload.get('reason')
                    if reason not in ('unsafe', 'harassment', 'illegal', 'spam', 'other'):
                        raise ValueError('Invalid report reason')
                    dare = c.execute("SELECT id FROM dares WHERE id=? AND status='approved'", (dare_id,)).fetchone()
                    if not dare:
                        return self.send(404, {'error': 'Dare not found'}, cookie=cookie)
                    c.execute("INSERT OR IGNORE INTO reports(dare_id,uid,reason,created,status) VALUES(?,?,?,?,'open')",
                              (dare_id, uid, reason, now))
                    return self.send(200, {'ok': True}, cookie=cookie)
                if action == 'comment':
                    text = parse_text(payload, 'text', 300)
                    dare = c.execute("SELECT id FROM dares WHERE id=? AND status='approved'", (dare_id,)).fetchone()
                    if not dare:
                        return self.send(404, {'error': 'Dare not found'}, cookie=cookie)
                    cur = c.execute("INSERT INTO comments(dare_id,text,created,status) VALUES(?,?,?,'pending')",
                                    (dare_id, text, now))
                    return self.send(200, {'ok': True, 'id': cur.lastrowid, 'status': 'pending_review'}, cookie=cookie)
                dare = c.execute("SELECT capacity FROM dares WHERE id=? AND status='approved'", (dare_id,)).fetchone()
                if not dare:
                    return self.send(404, {'error': 'Dare not found'}, cookie=cookie)
                exists = c.execute('SELECT 1 FROM participants WHERE dare_id=? AND uid=?', (dare_id, uid)).fetchone()
                if exists:
                    c.execute('DELETE FROM participants WHERE dare_id=? AND uid=?', (dare_id, uid))
                else:
                    count = c.execute('SELECT count(*) FROM participants WHERE dare_id=?', (dare_id,)).fetchone()[0]
                    if count >= dare['capacity']:
                        return self.send(409, {'error': 'Dare is full'}, cookie=cookie)
                    c.execute('INSERT INTO participants(dare_id,uid) VALUES(?,?)', (dare_id, uid))
                return self.send(200, {'ok': True}, cookie=cookie)
        except (ValueError, TypeError, OverflowError, sqlite3.IntegrityError):
            self._active_conn = None
            return self.send(400, {'error': 'Invalid data'}, cookie=cookie)
        except sqlite3.Error:
            self._active_conn = None
            return self.send(500, {'error': 'Database error'}, cookie=cookie)

def validate_config():
    if PRODUCTION:
        if len(SECRET) < 32 or SECRET == 'development-only-do-not-expose':
            raise SystemExit('Production requires a random SESSION_SECRET of at least 32 characters')
        if len(ADMIN_TOKEN) < 32:
            raise SystemExit('Production requires an ADMIN_TOKEN of at least 32 characters')
        if os.getenv('COOKIE_SECURE') != '1':
            raise SystemExit('Production requires COOKIE_SECURE=1')


if __name__ == '__main__':
    validate_config()
    init()
    port = int(os.getenv('PORT', '8000'))
    print('Ciudad Reto listening on port', port, flush=True)
    ThreadingHTTPServer(('0.0.0.0', port), Handler).serve_forever()
