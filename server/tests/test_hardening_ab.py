import json, tempfile, threading
from pathlib import Path
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from cazzo_server.config import ServerConfig
from cazzo_server.database import init_db, connect
from cazzo_server.users.manager import create_user
from cazzo_server.users.permissions import get_repo_role
from cazzo_server.repositories.manager import (
    create_repository, grant_or_update_permission, list_permissions, transfer_ownership,
    delete_repository, purge_deleted_repository, RepoError, get_repo_by_id
)
from cazzo_server.app import Handler


def _setup():
    tmp = Path(tempfile.mkdtemp())
    cfg = ServerConfig(host='127.0.0.1', port=0, data_dir=str(tmp))
    cfg.ensure_data_dir(); init_db(cfg.db_path())
    admin = create_user(cfg.db_path(), 'admin', 'senha12345', is_admin=True)
    alice = create_user(cfg.db_path(), 'alice', 'senha12345', is_admin=False)
    bob = create_user(cfg.db_path(), 'bob', 'senha12345', is_admin=False)
    carol = create_user(cfg.db_path(), 'carol', 'senha12345', is_admin=False)
    return cfg, admin, alice, bob, carol


def test_transfer_ownership_by_owner_and_global_admin():
    cfg, admin, alice, bob, carol = _setup()
    repos_root = cfg.ensure_data_dir() / 'repositories'
    repo = create_repository(cfg.db_path(), repos_root, owner=alice, name='r1', visibility='private')
    # owner transfers to bob
    r = transfer_ownership(cfg.db_path(), repo['id'], alice, bob['id'])
    assert r['owner_user_id'] == bob['id']
    # new owner implicit admin
    assert get_repo_role(cfg.db_path(), repo['id'], bob) == 'admin'
    # old owner lost implicit admin (no explicit row)
    assert get_repo_role(cfg.db_path(), repo['id'], alice) is None

    # global admin transfers back to alice
    r2 = transfer_ownership(cfg.db_path(), repo['id'], admin, alice['id'])
    assert r2['owner_user_id'] == alice['id']
    assert get_repo_role(cfg.db_path(), repo['id'], alice) == 'admin'
    assert get_repo_role(cfg.db_path(), repo['id'], bob) is None


def test_transfer_ownership_denied_and_invalid_cases():
    cfg, admin, alice, bob, carol = _setup()
    repos_root = cfg.ensure_data_dir() / 'repositories'
    repo = create_repository(cfg.db_path(), repos_root, owner=alice, name='r2', visibility='private')
    # common user denied
    try:
        transfer_ownership(cfg.db_path(), repo['id'], bob, carol['id'])
        assert False
    except RepoError as e:
        assert e.code in ('not_found','forbidden')
    # collaborator admin also denied (only owner/global admin)
    grant_or_update_permission(cfg.db_path(), repo['id'], alice, bob['id'], 'admin')
    try:
        transfer_ownership(cfg.db_path(), repo['id'], bob, carol['id'])
        assert False
    except RepoError as e:
        assert e.code == 'forbidden'
    # nonexistent target
    try:
        transfer_ownership(cfg.db_path(), repo['id'], alice, 'nope')
        assert False
    except RepoError as e:
        assert e.code == 'not_found'
    # self transfer
    try:
        transfer_ownership(cfg.db_path(), repo['id'], alice, alice['id'])
        assert False
    except RepoError as e:
        assert e.code == 'bad_request'


def test_transfer_preserves_explicit_permissions():
    cfg, admin, alice, bob, carol = _setup()
    repos_root = cfg.ensure_data_dir() / 'repositories'
    repo = create_repository(cfg.db_path(), repos_root, owner=alice, name='r3', visibility='private')
    # carol has explicit read; bob has explicit write
    grant_or_update_permission(cfg.db_path(), repo['id'], alice, carol['id'], 'read')
    grant_or_update_permission(cfg.db_path(), repo['id'], alice, bob['id'], 'write')
    transfer_ownership(cfg.db_path(), repo['id'], alice, bob['id'])
    # bob is now owner (implicit admin), explicit row removed
    perms = list_permissions(cfg.db_path(), repo['id'], bob)
    assert perms['owner']['user_id'] == bob['id']
    assert not any(c['user_id'] == bob['id'] for c in perms['collaborators'])
    # carol explicit permission preserved
    assert any(c['user_id'] == carol['id'] and c['role'] == 'read' for c in perms['collaborators'])


def test_purge_deleted_repo_safe():
    cfg, admin, alice, bob, carol = _setup()
    repos_root = cfg.ensure_data_dir() / 'repositories'
    repo = create_repository(cfg.db_path(), repos_root, owner=alice, name='gone', visibility='private')
    conn = connect(cfg.db_path())
    storage = Path(conn.execute('SELECT storage_path FROM repositories WHERE id=?',(repo['id'],)).fetchone()['storage_path'])
    conn.close()
    assert storage.exists()
    # cannot purge active
    try:
        purge_deleted_repository(cfg.db_path(), repos_root, actor=admin, repo_id=repo['id'], confirm_name='gone')
        assert False
    except RepoError as e:
        assert e.code == 'conflict'
    # delete (soft)
    delete_repository(cfg.db_path(), repo['id'], alice, confirm_name='gone')
    # non-admin cannot purge
    try:
        purge_deleted_repository(cfg.db_path(), repos_root, actor=bob, repo_id=repo['id'], confirm_name='gone')
        assert False
    except RepoError as e:
        assert e.code == 'forbidden'
    # wrong confirm
    try:
        purge_deleted_repository(cfg.db_path(), repos_root, actor=admin, repo_id=repo['id'], confirm_name='nope')
        assert False
    except RepoError as e:
        assert e.code == 'confirmation_required'
    # purge ok
    res = purge_deleted_repository(cfg.db_path(), repos_root, actor=admin, repo_id=repo['id'], confirm_name='gone')
    assert res['purged'] is True
    assert not storage.exists()
    conn = connect(cfg.db_path())
    assert conn.execute('SELECT * FROM repositories WHERE id=?',(repo['id'],)).fetchone() is None
    conn.close()


def test_http_error_shapes_and_authz():
    cfg, admin, alice, bob, carol = _setup()
    Handler.config = cfg
    httpd = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    def req(method, path, body=None, token=None):
        conn = HTTPConnection('127.0.0.1', port)
        headers = {'Content-Type':'application/json'}
        if token:
            headers['Authorization'] = f'Bearer {token}'
        b = json.dumps(body) if body is not None else None
        conn.request(method, path, body=b, headers=headers)
        res = conn.getresponse(); data = json.loads(res.read().decode('utf-8')); conn.close(); return res.status, data
    try:
        # login
        st, d = req('POST','/api/v1/auth/login', {'username':'alice','password':'senha12345'})
        assert st == 200 and d['ok'] is True; alice_tok=d['token']
        st, d = req('POST','/api/v1/auth/login', {'username':'bob','password':'senha12345'})
        bob_tok=d['token']
        # 401 missing auth for create
        st, d = req('POST','/api/v1/repositories', {'name':'x','visibility':'private'})
        assert st == 401 and d['error'] == 'unauthorized'
        # invalid json
        conn = HTTPConnection('127.0.0.1', port)
        conn.request('POST','/api/v1/auth/login', body='{bad', headers={'Content-Type':'application/json'})
        res = conn.getresponse(); data = json.loads(res.read().decode('utf-8')); conn.close()
        assert res.status == 400 and data['error'] == 'invalid_json'
        # create ok 201
        st, d = req('POST','/api/v1/repositories', {'name':'priv','visibility':'private'}, alice_tok)
        assert st == 201 and d['ok'] is True; repo_id = d['repository']['id']
        # invalid visibility 400
        st, d = req('POST','/api/v1/repositories', {'name':'bad','visibility':'nope'}, alice_tok)
        assert st == 400 and d['ok'] is False
        # private hidden 404
        st, d = req('GET', f'/api/v1/repositories/{repo_id}', None, bob_tok)
        assert st == 404 and d['error'] == 'not_found'
        # nonexistent 404
        st, d = req('GET', '/api/v1/repositories/nope', None, alice_tok)
        assert st == 404
        # update forbidden (bob no access -> hidden 404)
        st, d = req('PATCH', f'/api/v1/repositories/{repo_id}', {'description':'x'}, bob_tok)
        assert st == 404
        # delete confirmation required
        st, d = req('DELETE', f'/api/v1/repositories/{repo_id}', {}, alice_tok)
        assert st == 400 and d['error'] == 'confirmation_required'
        # transfer denied (bob not authorized)
        st, d = req('POST', f'/api/v1/repositories/{repo_id}/transfer', {'new_owner_user_id':'x'}, bob_tok)
        assert st == 404
        # conflict duplicate
        st, d = req('POST','/api/v1/repositories', {'name':'priv','visibility':'private'}, alice_tok)
        assert st == 409 and d['error'] == 'conflict'
    finally:
        httpd.shutdown(); httpd.server_close()
