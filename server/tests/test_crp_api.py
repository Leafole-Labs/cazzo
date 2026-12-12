import base64, json, threading, time
from http.server import ThreadingHTTPServer
from pathlib import Path

from cazzo_server.app import Handler
from cazzo_server.config import ServerConfig
from cazzo_server.database import init_db
from cazzo_server.users.manager import create_initial_admin, create_user, authenticate
from cazzo_server.repositories.manager import create_repository
from cazzo_server.repositories.storage import write_object_bytes, list_all_object_ids


def _cfg(tmp_path: Path) -> ServerConfig:
    cfg = ServerConfig(); cfg.data_dir = str(tmp_path / 'data'); cfg.host='127.0.0.1'; cfg.port=0
    cfg.ensure_data_dir(); init_db(cfg.db_path()); return cfg

def _start(cfg):
    Handler.config = cfg
    httpd = ThreadingHTTPServer((cfg.host,0), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True); t.start(); time.sleep(0.05)
    host, port = httpd.server_address
    return httpd, f'http://{host}:{port}'

def _req(base, method, path, body=None, token=None):
    import urllib.request, urllib.error
    data = None if body is None else json.dumps(body).encode('utf-8')
    headers = {'Content-Type':'application/json'}
    if token: headers['Authorization']='Bearer '+token
    req = urllib.request.Request(base+path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode('utf-8'))


def _make_snapshot_bytes(tree_bytes: bytes):
    # build a minimal snapshot object bytes with known tree hash
    import hashlib
    tree_oid = hashlib.sha256(tree_bytes).hexdigest()
    snap = {"type":"snapshot","version":1,"tree":tree_oid,"parents":[],"author":"t","created_at":"2026-01-01T00:00:00+00:00","message":"m"}
    raw = json.dumps(snap, ensure_ascii=False, sort_keys=True, separators=(',',':')).encode('utf-8')
    oid = hashlib.sha256(raw).hexdigest()
    return oid, raw, tree_oid


def test_crp_push_ref_conflict_compare_and_swap(tmp_path: Path):
    cfg=_cfg(tmp_path); httpd,base=_start(cfg)
    try:
        admin=create_initial_admin(cfg.db_path(),'admin','password123')
        alice=create_user(cfg.db_path(),'alice','password123')
        repo=create_repository(cfg.db_path(), cfg.ensure_data_dir()/ 'repositories', owner=alice, name='demo', visibility='private', default_branch='main')
        token=authenticate(cfg.db_path(),'alice','password123')['token']
        repo_id=repo['id']
        # create a fake tree+snapshot object directly on server storage for test
        from cazzo_server.users.permissions import get_repo_by_id
        storage = Path(get_repo_by_id(cfg.db_path(), repo['id'])['storage_path'])
        # valid tree object
        tree_obj={"type":"tree","version":1,"entries":[]}
        tree_raw=json.dumps(tree_obj, ensure_ascii=False, sort_keys=True, separators=(',',':')).encode('utf-8')
        import hashlib
        tree_oid=hashlib.sha256(tree_raw).hexdigest()
        write_object_bytes(storage,'trees',tree_oid,tree_raw)
        snap_oid, snap_raw, _ = _make_snapshot_bytes(tree_raw)
        # upload snapshot via CRP
        st, data = _req(base,'POST',f'/api/v1/crp/repos/{repo_id}/push/objects',{'kind':'snapshots','id':snap_oid,'data_base64':base64.b64encode(snap_raw).decode()}, token=token)
        assert st==200 and data['ok'] is True
        # first ref update old=None -> new=snap
        st, data = _req(base,'POST',f'/api/v1/crp/repos/{repo_id}/push/refs',{'updates':[{'branch':'main','old':None,'new':snap_oid}]}, token=token)
        assert st==200 and data['ok'] is True
        # stale update should conflict
        st, data = _req(base,'POST',f'/api/v1/crp/repos/{repo_id}/push/refs',{'updates':[{'branch':'main','old':None,'new':snap_oid}]}, token=token)
        assert st==409
        assert data['error'] in ('ref_conflict','conflict')
    finally:
        httpd.shutdown(); httpd.server_close()


def test_crp_permissions_private_repo(tmp_path: Path):
    cfg=_cfg(tmp_path); httpd,base=_start(cfg)
    try:
        create_initial_admin(cfg.db_path(),'admin','password123')
        alice=create_user(cfg.db_path(),'alice','password123')
        bob=create_user(cfg.db_path(),'bob','password123')
        repo=create_repository(cfg.db_path(), cfg.ensure_data_dir()/ 'repositories', owner=alice, name='secret', visibility='private', default_branch='main')
        repo_id=repo['id']
        alice_t=authenticate(cfg.db_path(),'alice','password123')['token']
        bob_t=authenticate(cfg.db_path(),'bob','password123')['token']
        # anonymous resolve should not leak
        st,data=_req(base,'POST','/api/v1/crp/repos/resolve',{'owner':'alice','name':'secret'})
        assert st==404
        # bob cannot read refs/objects
        st,data=_req(base,'GET',f'/api/v1/crp/repos/{repo_id}/refs',token=bob_t)
        assert st==404
        st,data=_req(base,'POST',f'/api/v1/crp/repos/{repo_id}/fetch/plan',{'have':{}},token=bob_t)
        assert st==404
        # alice can
        st,data=_req(base,'GET',f'/api/v1/crp/repos/{repo_id}/refs',token=alice_t)
        assert st==200
        # bob cannot push
        st,data=_req(base,'POST',f'/api/v1/crp/repos/{repo_id}/push/refs',{'updates':[{'branch':'main','old':None,'new':'deadbeef'}]},token=bob_t)
        assert st in (403,404)
    finally:
        httpd.shutdown(); httpd.server_close()


def test_crp_rejects_invalid_hash(tmp_path: Path):
    cfg=_cfg(tmp_path); httpd,base=_start(cfg)
    try:
        create_initial_admin(cfg.db_path(),'admin','password123')
        alice=create_user(cfg.db_path(),'alice','password123')
        repo=create_repository(cfg.db_path(), cfg.ensure_data_dir()/ 'repositories', owner=alice, name='demo', visibility='private', default_branch='main')
        token=authenticate(cfg.db_path(),'alice','password123')['token']
        repo_id=repo['id']
        raw=b'hello'
        st,data=_req(base,'POST',f'/api/v1/crp/repos/{repo_id}/push/objects',{'kind':'blobs','id':'0'*64,'data_base64':base64.b64encode(raw).decode()}, token=token)
        assert st==400
        assert data['ok'] is False
    finally:
        httpd.shutdown(); httpd.server_close()
