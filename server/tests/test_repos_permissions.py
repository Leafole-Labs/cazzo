import json, tempfile, threading
from pathlib import Path
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from cazzo_server.config import ServerConfig
from cazzo_server.database import init_db, connect
from cazzo_server.users.manager import create_user, authenticate
from cazzo_server.users.permissions import get_repo_role
from cazzo_server.repositories.manager import (
    create_repository, list_repositories, get_repository, update_repository, delete_repository,
    grant_or_update_permission, revoke_permission, list_permissions, RepoError
)
from cazzo_server.app import Handler


def _setup():
    tmp = Path(tempfile.mkdtemp())
    cfg = ServerConfig(host='127.0.0.1', port=0, data_dir=str(tmp))
    cfg.ensure_data_dir(); init_db(cfg.db_path())
    admin = create_user(cfg.db_path(), 'admin', 'senha12345', is_admin=True)
    alice = create_user(cfg.db_path(), 'alice', 'senha12345', is_admin=False)
    bob = create_user(cfg.db_path(), 'bob', 'senha12345', is_admin=False)
    return cfg, admin, alice, bob


def test_migration_preserves_users_and_tokens():
    tmp = Path(tempfile.mkdtemp()) / 'cazzo.db'
    # simulate v1 by initializing then checking users/tokens survive re-init
    init_db(tmp)
    from cazzo_server.users.manager import create_user, authenticate
    create_user(tmp, 'user1', 'senha12345', is_admin=False)
    tok = authenticate(tmp, 'user1', 'senha12345')['token']
    # re-run init_db (migration/idempotent)
    init_db(tmp)
    conn = connect(tmp)
    try:
        ver = conn.execute("SELECT value FROM schema_meta WHERE key='version'").fetchone()[0]
        assert ver == '4'
        user = conn.execute("SELECT username FROM users WHERE username='user1'").fetchone()[0]
        assert user == 'user1'
        token_count = conn.execute("SELECT COUNT(*) FROM tokens").fetchone()[0]
        assert token_count >= 1
    finally:
        conn.close()


def test_repo_create_list_permissions_and_visibility():
    cfg, admin, alice, bob = _setup()
    repos_root = cfg.ensure_data_dir() / 'repositories'
    private = create_repository(cfg.db_path(), repos_root, owner=alice, name='priv', visibility='private')
    public = create_repository(cfg.db_path(), repos_root, owner=alice, name='pub', visibility='public')

    # owner sees both
    names = {r['name'] for r in list_repositories(cfg.db_path(), alice)}
    assert names == {'priv', 'pub'}
    # bob sees only public
    names_bob = {r['name'] for r in list_repositories(cfg.db_path(), bob)}
    assert names_bob == {'pub'}
    # anonymous sees only public
    names_anon = {r['name'] for r in list_repositories(cfg.db_path(), None)}
    assert names_anon == {'pub'}

    # private repo hidden (not found) to bob
    try:
        get_repository(cfg.db_path(), private['id'], bob, 'read')
        assert False, 'expected not_found'
    except RepoError as e:
        assert e.code == 'not_found'

    # grant read to bob
    grant_or_update_permission(cfg.db_path(), private['id'], alice, bob['id'], 'read')
    assert get_repository(cfg.db_path(), private['id'], bob, 'read')['name'] == 'priv'
    # bob cannot write
    try:
        update_repository(cfg.db_path(), private['id'], bob, description='x')
        assert False, 'expected forbidden/not_found'
    except RepoError as e:
        assert e.code in ('forbidden','not_found')

    # upgrade to write
    grant_or_update_permission(cfg.db_path(), private['id'], alice, bob['id'], 'write')
    # still cannot admin (change visibility)
    try:
        update_repository(cfg.db_path(), private['id'], bob, visibility='public')
        assert False
    except RepoError as e:
        assert e.code in ('forbidden','not_found')

    # admin role can admin
    grant_or_update_permission(cfg.db_path(), private['id'], alice, bob['id'], 'admin')
    updated = update_repository(cfg.db_path(), private['id'], bob, description='ok')
    assert updated['description'] == 'ok'

    perms = list_permissions(cfg.db_path(), private['id'], alice)
    assert perms['owner']['user_id'] == alice['id']
    assert any(c['user_id'] == bob['id'] and c['role'] == 'admin' for c in perms['collaborators'])

    # revoke
    revoke_permission(cfg.db_path(), private['id'], alice, bob['id'])
    try:
        get_repository(cfg.db_path(), private['id'], bob, 'read')
        assert False
    except RepoError as e:
        assert e.code == 'not_found'


def test_delete_requires_confirmation_and_authz():
    cfg, admin, alice, bob = _setup()
    repos_root = cfg.ensure_data_dir() / 'repositories'
    repo = create_repository(cfg.db_path(), repos_root, owner=alice, name='todel', visibility='private')
    # bob cannot delete
    try:
        delete_repository(cfg.db_path(), repo['id'], bob, confirm_name='todel')
        assert False
    except RepoError as e:
        assert e.code == 'not_found'
    # wrong confirmation
    try:
        delete_repository(cfg.db_path(), repo['id'], alice, confirm_name='nope')
        assert False
    except RepoError as e:
        assert e.code == 'confirmation_required'
    # correct
    res = delete_repository(cfg.db_path(), repo['id'], alice, confirm_name='todel')
    assert res['deleted'] is True
    # gone
    try:
        get_repository(cfg.db_path(), repo['id'], alice, 'read')
        assert False
    except RepoError as e:
        assert e.code == 'not_found'


def test_storage_is_isolated_per_repo():
    cfg, admin, alice, bob = _setup()
    repos_root = cfg.ensure_data_dir() / 'repositories'
    r1 = create_repository(cfg.db_path(), repos_root, owner=alice, name='r1', visibility='private')
    r2 = create_repository(cfg.db_path(), repos_root, owner=alice, name='r2', visibility='private')
    # different storage paths
    conn = connect(cfg.db_path())
    try:
        rows = conn.execute('SELECT id,storage_path FROM repositories ORDER BY name').fetchall()
        paths = [r['storage_path'] for r in rows]
        assert len(paths) == 2
        assert paths[0] != paths[1]
        for p in paths:
            assert (Path(p) / '.cazzo' / 'objects').exists()
            assert (Path(p) / '.cazzo' / 'refs' / 'branches').exists()
    finally:
        conn.close()


def test_http_repo_api_authz_and_private_hiding():
    cfg, admin, alice, bob = _setup()
    Handler.config = cfg
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    try:
        # login alice
        conn = HTTPConnection('127.0.0.1', port)
        body = json.dumps({'username':'alice','password':'senha12345'})
        conn.request('POST', '/api/v1/auth/login', body=body, headers={'Content-Type':'application/json'})
        res = conn.getresponse(); alice_login = json.loads(res.read()); alice_tok = alice_login['token']
        # login bob
        conn = HTTPConnection('127.0.0.1', port)
        body = json.dumps({'username':'bob','password':'senha12345'})
        conn.request('POST', '/api/v1/auth/login', body=body, headers={'Content-Type':'application/json'})
        res = conn.getresponse(); bob_login = json.loads(res.read()); bob_tok = bob_login['token']

        # create private repo
        conn = HTTPConnection('127.0.0.1', port)
        body = json.dumps({'name':'secret','visibility':'private'})
        conn.request('POST', '/api/v1/repositories', body=body, headers={'Content-Type':'application/json','Authorization':f'Bearer {alice_tok}'})
        res = conn.getresponse(); created = json.loads(res.read())
        assert res.status == 201 and created['ok'] is True
        repo_id = created['repository']['id']

        # bob cannot see it (404 hidden)
        conn = HTTPConnection('127.0.0.1', port)
        conn.request('GET', f'/api/v1/repositories/{repo_id}', headers={'Authorization':f'Bearer {bob_tok}'})
        res = conn.getresponse(); _ = res.read()
        assert res.status == 404

        # anonymous cannot see it
        conn = HTTPConnection('127.0.0.1', port)
        conn.request('GET', f'/api/v1/repositories/{repo_id}')
        res = conn.getresponse(); _ = res.read()
        assert res.status == 404

        # owner can see
        conn = HTTPConnection('127.0.0.1', port)
        conn.request('GET', f'/api/v1/repositories/{repo_id}', headers={'Authorization':f'Bearer {alice_tok}'})
        res = conn.getresponse(); data = json.loads(res.read())
        assert res.status == 200 and data['repository']['name'] == 'secret'

        # list hides for bob
        conn = HTTPConnection('127.0.0.1', port)
        conn.request('GET', '/api/v1/repositories', headers={'Authorization':f'Bearer {bob_tok}'})
        res = conn.getresponse(); data = json.loads(res.read())
        assert all(r['name'] != 'secret' for r in data['repositories'])

        # delete without confirmation fails
        conn = HTTPConnection('127.0.0.1', port)
        conn.request('DELETE', f'/api/v1/repositories/{repo_id}', body=json.dumps({}), headers={'Content-Type':'application/json','Authorization':f'Bearer {alice_tok}'})
        res = conn.getresponse(); _ = res.read()
        assert res.status == 400

        # delete with confirmation
        conn = HTTPConnection('127.0.0.1', port)
        conn.request('DELETE', f'/api/v1/repositories/{repo_id}', body=json.dumps({'confirm_name':'secret'}), headers={'Content-Type':'application/json','Authorization':f'Bearer {alice_tok}'})
        res = conn.getresponse(); data = json.loads(res.read())
        assert res.status == 200 and data['deleted'] is True
    finally:
        httpd.shutdown(); httpd.server_close()
