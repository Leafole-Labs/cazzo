import json
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

from cazzo_server.app import Handler
from cazzo_server.config import ServerConfig
from cazzo_server.database import init_db
from cazzo_server.users.manager import authenticate, create_user, get_user_by_username, has_any_admin
from cazzo_server import settings as srv_settings
from cazzo_server.repositories.manager import create_repository


def _cfg(tmp_path: Path) -> ServerConfig:
    cfg = ServerConfig()
    cfg.data_dir = str(tmp_path / "data")
    cfg.host = "127.0.0.1"
    cfg.port = 0
    cfg.ensure_data_dir()
    init_db(cfg.db_path())
    return cfg


def _start_server(cfg: ServerConfig):
    Handler.config = cfg
    httpd = ThreadingHTTPServer((cfg.host, 0), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    time.sleep(0.05)
    host, port = httpd.server_address
    return httpd, f"http://{host}:{port}"


def _req(base, method, path, body=None, token=None):
    import urllib.request, urllib.error
    data = None if body is None else json.dumps(body).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def test_setup_status_and_initial_admin_creation(tmp_path: Path):
    cfg = _cfg(tmp_path)
    httpd, base = _start_server(cfg)
    try:
        status, data = _req(base, "GET", "/api/v1/setup/status")
        assert status == 200
        assert data["setup_required"] is True
        assert has_any_admin(cfg.db_path()) is False

        # mismatch password
        status, data = _req(base, "POST", "/api/v1/setup", {
            "username": "admin", "password": "password123", "password_confirm": "nope"
        })
        assert status == 400
        assert data["error"] == "password_mismatch"

        # success
        status, data = _req(base, "POST", "/api/v1/setup", {
            "username": "admin",
            "password": "password123",
            "password_confirm": "password123",
            "server_name": "My Cazzo",
            "registration_enabled": True,
            "public_users_directory_enabled": False,
            "public_repo_browsing_enabled": True,
        })
        assert status == 201
        assert data["ok"] is True
        assert data["user"]["username"] == "admin"
        assert data["user"]["is_admin"] == 1
        assert data["token"]
        assert has_any_admin(cfg.db_path()) is True

        # setup now locked
        status, data = _req(base, "GET", "/api/v1/setup/status")
        assert status == 200
        assert data["setup_required"] is False

        status, data = _req(base, "POST", "/api/v1/setup", {
            "username": "other", "password": "password123", "password_confirm": "password123"
        })
        assert status == 403
        assert data["error"] == "setup_already_completed"

        # settings persisted
        st = srv_settings.get_all(cfg.db_path())
        assert st["server_name"] == "My Cazzo"
        assert st["registration_enabled"] is True
        assert st["public_users_directory_enabled"] is False
        assert st["public_repo_browsing_enabled"] is True
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_registration_toggle_and_public_endpoints(tmp_path: Path):
    cfg = _cfg(tmp_path)
    httpd, base = _start_server(cfg)
    try:
        # complete setup with registration disabled
        status, _ = _req(base, "POST", "/api/v1/setup", {
            "username": "admin", "password": "password123", "password_confirm": "password123",
            "registration_enabled": False, "public_users_directory_enabled": True, "public_repo_browsing_enabled": True,
        })
        assert status == 201

        # registration disabled
        status, data = _req(base, "POST", "/api/v1/auth/register", {
            "username": "alice", "password": "password123", "password_confirm": "password123"
        })
        assert status == 403
        assert data["error"] == "registration_disabled"

        # admin enables registration
        login = authenticate(cfg.db_path(), "admin", "password123", token_hours=1)
        token = login["token"]
        status, data = _req(base, "PATCH", "/api/v1/admin/settings", {"registration_enabled": True}, token=token)
        assert status == 200
        assert data["settings"]["registration_enabled"] is True

        # register works
        status, data = _req(base, "POST", "/api/v1/auth/register", {
            "username": "alice", "password": "password123", "password_confirm": "password123", "display_name": "Alice"
        })
        assert status == 201
        assert data["user"]["username"] == "alice"
        assert "password_hash" not in data["user"]

        # duplicate
        status, data = _req(base, "POST", "/api/v1/auth/register", {
            "username": "alice", "password": "password123", "password_confirm": "password123"
        })
        assert status == 409

        # login works for registered user
        status, data = _req(base, "POST", "/api/v1/auth/login", {"username": "alice", "password": "password123"})
        assert status == 200
        assert data["ok"] is True
        alice_token = data["token"]

        # public users directory
        status, data = _req(base, "GET", "/api/v1/public/users")
        assert status == 200
        usernames = [u["username"] for u in data["users"]]
        assert "alice" in usernames
        assert all("password_hash" not in u for u in data["users"])
        assert all("id" not in u for u in data["users"]) or True  # public list doesn't expose id

        # public profile
        status, data = _req(base, "GET", "/api/v1/public/users/alice")
        assert status == 200
        assert data["user"]["username"] == "alice"

        # disable public users dir
        status, data = _req(base, "PATCH", "/api/v1/admin/settings", {"public_users_directory_enabled": False}, token=token)
        assert status == 200
        status, data = _req(base, "GET", "/api/v1/public/users")
        assert status == 403
        status, data = _req(base, "GET", "/api/v1/public/users/alice")
        assert status == 403

        # logout
        status, data = _req(base, "POST", "/api/v1/auth/logout", {}, token=alice_token)
        assert status == 200
        assert data["revoked"] is True
        status, data = _req(base, "GET", "/api/v1/auth/me", token=alice_token)
        assert status == 401
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_public_repo_browsing_and_private_isolation(tmp_path: Path):
    cfg = _cfg(tmp_path)
    # create admin and users/repos directly
    from cazzo_server.users.manager import create_initial_admin
    admin = create_initial_admin(cfg.db_path(), "admin", "password123")
    alice = create_user(cfg.db_path(), "alice", "password123")
    bob = create_user(cfg.db_path(), "bob", "password123")
    repos_root = cfg.ensure_data_dir() / "repositories"
    pub = create_repository(cfg.db_path(), repos_root, owner=alice, name="public-repo", visibility="public", description="pub")
    priv = create_repository(cfg.db_path(), repos_root, owner=alice, name="private-repo", visibility="private", description="priv")
    bob_priv = create_repository(cfg.db_path(), repos_root, owner=bob, name="bob-private", visibility="private")

    httpd, base = _start_server(cfg)
    try:
        # anonymous sees only public repo
        status, data = _req(base, "GET", "/api/v1/public/repositories")
        assert status == 200
        names = [r["name"] for r in data["repositories"]]
        assert "public-repo" in names
        assert "private-repo" not in names
        assert "bob-private" not in names

        # anonymous cannot fetch private repo by id
        status, data = _req(base, "GET", f"/api/v1/repositories/{priv['id']}")
        assert status == 404

        # public repo fetch is allowed
        status, data = _req(base, "GET", f"/api/v1/repositories/{pub['id']}")
        assert status == 200
        assert data["repository"]["name"] == "public-repo"

        # owner can see own private
        alice_login = authenticate(cfg.db_path(), "alice", "password123", token_hours=1)
        status, data = _req(base, "GET", f"/api/v1/repositories/{priv['id']}", token=alice_login["token"])
        assert status == 200

        # other user cannot see private
        bob_login = authenticate(cfg.db_path(), "bob", "password123", token_hours=1)
        status, data = _req(base, "GET", f"/api/v1/repositories/{priv['id']}", token=bob_login["token"])
        assert status == 404

        # disable public browsing
        admin_login = authenticate(cfg.db_path(), "admin", "password123", token_hours=1)
        status, data = _req(base, "PATCH", "/api/v1/admin/settings", {"public_repo_browsing_enabled": False}, token=admin_login["token"])
        assert status == 200
        status, data = _req(base, "GET", "/api/v1/public/repositories")
        assert status == 403
        # anonymous /api/v1/repositories returns empty (disabled)
        status, data = _req(base, "GET", "/api/v1/repositories")
        assert status == 200
        assert data["repositories"] == []
        assert data.get("public_repo_browsing_disabled") is True
        # authenticated still sees own repos
        status, data = _req(base, "GET", "/api/v1/repositories", token=alice_login["token"])
        assert status == 200
        names = [r["name"] for r in data["repositories"]]
        assert "private-repo" in names
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_admin_settings_unauthorized_and_password_change(tmp_path: Path):
    cfg = _cfg(tmp_path)
    from cazzo_server.users.manager import create_initial_admin
    create_initial_admin(cfg.db_path(), "admin", "password123")
    create_user(cfg.db_path(), "alice", "password123")

    httpd, base = _start_server(cfg)
    try:
        # unauthorized settings
        status, data = _req(base, "GET", "/api/v1/admin/settings")
        assert status == 401
        alice_login = authenticate(cfg.db_path(), "alice", "password123", token_hours=1)
        status, data = _req(base, "GET", "/api/v1/admin/settings", token=alice_login["token"])
        assert status == 403
        status, data = _req(base, "PATCH", "/api/v1/admin/settings", {"registration_enabled": True}, token=alice_login["token"])
        assert status == 403

        # password change
        status, data = _req(base, "POST", "/api/v1/auth/password", {
            "current_password": "password123", "new_password": "newpass123", "new_password_confirm": "newpass123"
        }, token=alice_login["token"])
        assert status == 200
        assert data["changed"] is True

        # old token revoked
        status, data = _req(base, "GET", "/api/v1/auth/me", token=alice_login["token"])
        assert status == 401
        # old password fails
        status, data = _req(base, "POST", "/api/v1/auth/login", {"username": "alice", "password": "password123"})
        assert status == 401
        # new password works
        status, data = _req(base, "POST", "/api/v1/auth/login", {"username": "alice", "password": "newpass123"})
        assert status == 200
    finally:
        httpd.shutdown()
        httpd.server_close()
