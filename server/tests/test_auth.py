import json, tempfile, threading
from pathlib import Path
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[1]
# tests run from server dir with PYTHONPATH=src
from cazzo_server.config import ServerConfig
from cazzo_server.database import init_db, connect
from cazzo_server.users.manager import create_user, authenticate, get_user_by_token, revoke_token, set_user_active, AuthError
from cazzo_server.app import Handler, _rate_ok, _RATE


def test_db_init_and_schema():
    tmp = Path(tempfile.mkdtemp()) / 'cazzo.db'
    init_db(tmp)
    conn = connect(tmp)
    try:
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert 'users' in tables and 'tokens' in tables and 'schema_meta' in tables
        ver = conn.execute("SELECT value FROM schema_meta WHERE key='version'").fetchone()[0]
        assert ver == '4'
    finally:
        conn.close()


def test_user_create_and_duplicate():
    tmp = Path(tempfile.mkdtemp()) / 'cazzo.db'
    init_db(tmp)
    u = create_user(tmp, 'admin', 'senha12345', is_admin=True)
    assert u['username'] == 'admin' and u['is_admin'] == 1
    try:
        create_user(tmp, 'admin', 'senha12345')
        assert False, 'expected duplicate'
    except AuthError:
        pass


def test_password_and_login_invalid():
    tmp = Path(tempfile.mkdtemp()) / 'cazzo.db'
    init_db(tmp)
    create_user(tmp, 'admin', 'senha12345', is_admin=True)
    try:
        authenticate(tmp, 'admin', 'errada')
        assert False, 'expected invalid'
    except AuthError:
        pass
    try:
        authenticate(tmp, 'nope', 'senha12345')
        assert False, 'expected invalid'
    except AuthError:
        pass


def test_token_revoke_and_disabled_account():
    tmp = Path(tempfile.mkdtemp()) / 'cazzo.db'
    init_db(tmp)
    create_user(tmp, 'admin', 'senha12345', is_admin=True)
    create_user(tmp, 'user1', 'senha12345', is_admin=False)
    login = authenticate(tmp, 'user1', 'senha12345')
    assert get_user_by_token(tmp, login['token'])['username'] == 'user1'
    assert revoke_token(tmp, login['token']) is True
    assert get_user_by_token(tmp, login['token']) is None
    # disabled account
    login2 = authenticate(tmp, 'user1', 'senha12345')
    set_user_active(tmp, 'user1', False)
    assert get_user_by_token(tmp, login2['token']) is None
    try:
        authenticate(tmp, 'user1', 'senha12345')
        assert False, 'expected disabled'
    except AuthError:
        pass


def test_expired_token():
    tmp = Path(tempfile.mkdtemp()) / 'cazzo.db'
    init_db(tmp)
    create_user(tmp, 'admin', 'senha12345', is_admin=True)
    login = authenticate(tmp, 'admin', 'senha12345')
    # force expire
    conn = connect(tmp)
    try:
        conn.execute("UPDATE tokens SET expires_at='2000-01-01T00:00:00+00:00'")
        conn.commit()
    finally:
        conn.close()
    assert get_user_by_token(tmp, login['token']) is None


def test_rate_limit_logic():
    _RATE.clear()
    key = 'test'
    for _ in range(3):
        assert _rate_ok(key, limit=3, window=60) is True
    assert _rate_ok(key, limit=3, window=60) is False


def test_http_login_me_logout_and_unauthorized():
    tmp = Path(tempfile.mkdtemp())
    cfg = ServerConfig(host='127.0.0.1', port=0, data_dir=str(tmp))
    cfg.ensure_data_dir(); init_db(cfg.db_path())
    create_user(cfg.db_path(), 'admin', 'senha12345', is_admin=True)
    Handler.config = cfg
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = httpd.server_address[1]
    t2 = threading.Thread(target=httpd.serve_forever, daemon=True)
    t2.start()
    try:
        conn = HTTPConnection('127.0.0.1', port)
        # unauthorized /me
        conn.request('GET', '/api/v1/auth/me')
        res = conn.getresponse(); _ = res.read()
        assert res.status == 401
        # login
        body = json.dumps({'username':'admin','password':'senha12345'})
        conn.request('POST', '/api/v1/auth/login', body=body, headers={'Content-Type':'application/json'})
        res = conn.getresponse(); data = json.loads(res.read())
        assert res.status == 200 and data['ok'] is True
        token = data['token']
        # me
        conn.request('GET', '/api/v1/auth/me', headers={'Authorization': f'Bearer {token}'})
        res2 = conn.getresponse(); data2 = json.loads(res2.read())
        assert res2.status == 200 and data2['user']['username'] == 'admin'
        # logout
        conn.request('POST', '/api/v1/auth/logout', headers={'Authorization': f'Bearer {token}'})
        res3 = conn.getresponse(); data3 = json.loads(res3.read())
        assert res3.status == 200 and data3['ok'] is True
        # me after logout
        conn.request('GET', '/api/v1/auth/me', headers={'Authorization': f'Bearer {token}'})
        res4 = conn.getresponse(); _ = res4.read()
        assert res4.status == 401
        conn.close()
    finally:
        httpd.shutdown(); httpd.server_close()
