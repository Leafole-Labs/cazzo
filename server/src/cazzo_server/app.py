from __future__ import annotations

import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from cazzo_server import __version__
from cazzo_server.config import ServerConfig
from cazzo_server.database import db_conn, init_db
from cazzo_server.activity import log_activity, list_activity
from cazzo_server.repositories import storage as repo_storage
from cazzo_server import settings as srv_settings
from cazzo_server.users.manager import (
    authenticate,
    get_user_by_token,
    revoke_token,
    AuthError,
    list_users,
    create_user,
    set_user_active,
    update_user,
    reset_password,
    delete_user,
    get_user_by_username,
    has_any_admin,
    count_users,
    create_initial_admin,
    change_own_password,
    public_list_users,
    public_get_user_profile,
    get_user_by_id,
)
from cazzo_server.repositories.manager import (
    RepoError,
    create_repository,
    get_repository,
    list_repositories,
    list_public_repositories,
    count_repositories,
    update_repository,
    delete_repository,
    list_repo_refs,
    list_repo_branches,
    list_repo_tags,
    list_repo_snapshots,
    get_repo_snapshot,
    list_repo_objects,
    get_repo_object,
    get_repo_storage_stats,
    grant_or_update_permission,
    revoke_permission,
    list_permissions,
    transfer_ownership,
)


_RATE = {}
_START_TIME = time.time()

def _web_dir() -> Path:
    # support source and PyInstaller onefile
    base = getattr(sys, '_MEIPASS', None)
    if base:
        p = Path(base) / 'cazzo_server' / 'web'
        if p.exists():
            return p
    return Path(__file__).resolve().parent / 'web'

WEB_DIR = _web_dir()


def _rate_ok(key: str, limit: int = 10, window: int = 60) -> bool:
    now = time.time()
    bucket = _RATE.setdefault(key, [])
    while bucket and now - bucket[0] > window:
        bucket.pop(0)
    if len(bucket) >= limit:
        return False
    bucket.append(now)
    return True


class Handler(BaseHTTPRequestHandler):
    server_version = "CazzoServer/0.1"
    config: ServerConfig

    def _json(self, status: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return True

    def _read_json(self, max_bytes: int = 1024 * 64) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length > max_bytes:
            raise ValueError("payload too large")
        raw = self.rfile.read(length) if length else b"{}"
        data = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(data, dict):
            raise ValueError("invalid json")
        return data

    def _bearer(self) -> str | None:
        auth = self.headers.get("Authorization", "")
        if auth.lower().startswith("bearer "):
            return auth.split(" ", 1)[1].strip() or None
        return None

    def _auth_user_optional(self):
        token = self._bearer()
        if not token:
            return None
        return get_user_by_token(self.config.db_path(), token)

    def _auth_user_required(self):
        user = self._auth_user_optional()
        if not user:
            self._json(401, {"ok": False, "error": "unauthorized"})
            return None
        return user

    def _repo_error(self, e: RepoError):
        code = e.code
        status = 400
        if code == "not_found":
            status = 404
        elif code == "unauthorized":
            status = 401
        elif code == "forbidden":
            status = 403
        elif code == "conflict":
            status = 409
        elif code == "confirmation_required":
            status = 400
        return self._json(status, {"ok": False, "error": code, "message": str(e)})

    def _route_repo(self, method: str, parts: list[str], body: dict):
        # /api/v1/repositories/{id}...
        if len(parts) < 4:
            return None
        repo_id = parts[3]
        # /api/v1/repositories/{id}
        if len(parts) == 4:
            if method == "GET":
                try:
                    repo = get_repository(self.config.db_path(), repo_id, self._auth_user_optional(), "read")
                    return self._json(200, {"ok": True, "repository": repo})
                except RepoError as e:
                    return self._repo_error(e)
            if method == "PATCH":
                user = self._auth_user_optional()
                try:
                    repo = update_repository(self.config.db_path(), repo_id, user, name=body.get("name"), description=body.get("description"), visibility=body.get("visibility"))
                    return self._json(200, {"ok": True, "repository": repo})
                except RepoError as e:
                    return self._repo_error(e)
            if method == "DELETE":
                user = self._auth_user_optional()
                try:
                    result = delete_repository(self.config.db_path(), repo_id, user, confirm_name=body.get("confirm_name"))
                    log_activity(self.config.db_path(), actor=user, action='repo.delete', target_type='repository', target_id=repo_id, repository_id=repo_id)
                    return self._json(200, {"ok": True, **result})
                except RepoError as e:
                    return self._repo_error(e)
            return self._json(405, {"ok": False, "error": "method_not_allowed"})

        sub = parts[4]
        if method == "GET" and len(parts) == 5 and sub == "refs":
            try:
                return self._json(200, {"ok": True, "refs": list_repo_refs(self.config.db_path(), repo_id, self._auth_user_optional())})
            except RepoError as e:
                return self._repo_error(e)
        if method == "GET" and len(parts) == 5 and sub == "branches":
            try:
                return self._json(200, {"ok": True, "branches": list_repo_branches(self.config.db_path(), repo_id, self._auth_user_optional())})
            except RepoError as e:
                return self._repo_error(e)
        if method == "GET" and len(parts) == 5 and sub == "tags":
            try:
                return self._json(200, {"ok": True, "tags": list_repo_tags(self.config.db_path(), repo_id, self._auth_user_optional())})
            except RepoError as e:
                return self._repo_error(e)
        if method == "GET" and len(parts) == 5 and sub == "snapshots":
            try:
                snaps = list_repo_snapshots(self.config.db_path(), repo_id, self._auth_user_optional(), limit=200)
                return self._json(200, {"ok": True, "snapshots": snaps})
            except RepoError as e:
                return self._repo_error(e)
        if method == "GET" and len(parts) == 6 and sub == "snapshots":
            try:
                snap = get_repo_snapshot(self.config.db_path(), repo_id, self._auth_user_optional(), parts[5])
                return self._json(200, {"ok": True, "snapshot": snap})
            except RepoError as e:
                return self._repo_error(e)
        if method == "GET" and len(parts) == 5 and sub == "objects":
            try:
                objs = list_repo_objects(self.config.db_path(), repo_id, self._auth_user_optional(), limit=200)
                return self._json(200, {"ok": True, "objects": objs})
            except RepoError as e:
                return self._repo_error(e)
        if method == "GET" and len(parts) == 6 and sub == "objects":
            try:
                obj = get_repo_object(self.config.db_path(), repo_id, self._auth_user_optional(), parts[5])
                return self._json(200, {"ok": True, "object": obj})
            except RepoError as e:
                return self._repo_error(e)
        if method == "GET" and len(parts) == 5 and sub == "storage":
            try:
                stats = get_repo_storage_stats(self.config.db_path(), repo_id, self._auth_user_optional())
                return self._json(200, {"ok": True, "storage": stats})
            except RepoError as e:
                return self._repo_error(e)
        if len(parts) == 5 and sub == "permissions":
            if method == "GET":
                try:
                    return self._json(200, {"ok": True, "permissions": list_permissions(self.config.db_path(), repo_id, self._auth_user_optional())})
                except RepoError as e:
                    return self._repo_error(e)
            return self._json(405, {"ok": False, "error": "method_not_allowed"})
        if len(parts) == 6 and sub == "permissions":
            target_user_id = parts[5]
            if method == "PUT":
                role = str(body.get("role", ""))
                try:
                    result = grant_or_update_permission(self.config.db_path(), repo_id, self._auth_user_optional(), target_user_id, role)
                    return self._json(200, {"ok": True, "permission": result})
                except RepoError as e:
                    return self._repo_error(e)
            if method == "DELETE":
                try:
                    result = revoke_permission(self.config.db_path(), repo_id, self._auth_user_optional(), target_user_id)
                    return self._json(200, {"ok": True, **result})
                except RepoError as e:
                    return self._repo_error(e)
            return self._json(405, {"ok": False, "error": "method_not_allowed"})
        if method == "POST" and len(parts) == 5 and sub == "transfer":
            try:
                new_owner = str(body.get("new_owner_user_id", ""))
                repo = transfer_ownership(self.config.db_path(), repo_id, self._auth_user_optional(), new_owner)
                return self._json(200, {"ok": True, "repository": repo})
            except RepoError as e:
                return self._repo_error(e)
        return self._json(404, {"ok": False, "error": "not_found"})

    def _serve_file(self, fs_path: Path, content_type: str):
        try:
            body = fs_path.read_bytes()
        except Exception:
            return self._json(404, {"ok": False, "error": "not_found"})
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        return True

    def _server_info(self):
        db = self.config.db_path()
        users = 0
        repos = 0
        settings = srv_settings.public_settings(db)
        try:
            with db_conn(db) as conn:
                users = int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])
                repos = int(conn.execute("SELECT COUNT(*) FROM repositories WHERE deleted_at IS NULL").fetchone()[0])
        except Exception:
            pass
        return {
            "ok": True,
            "service": "cazzo-server",
            "version": __version__,
            "server_name": settings["server_name"],
            "server_description": settings["server_description"],
            "uptime_seconds": int(time.time() - _START_TIME),
            "started_at": int(_START_TIME),
            "stats": {"users": users, "repositories": repos},
            "capabilities": {
                "auth": True,
                "repositories": True,
                "permissions": True,
                "snapshots_api": "per-repo read-only",
                "objects_api": "per-repo read-only",
                "storage_stats_api": "per-repo read-only",
                "activity_api": True,
                "config_management_api": "read-write",
                "remote_sync_protocol": False,
            },
        }

    def _setup_status(self):
        db = self.config.db_path()
        return {"ok": True, "setup_required": (not has_any_admin(db))}

    def _public_server(self):
        db = self.config.db_path()
        st = srv_settings.public_settings(db)
        counts = count_repositories(db)
        payload = {
            "ok": True,
            "server": {
                "name": st["server_name"],
                "description": st["server_description"],
                "version": __version__,
            },
            "features": {
                "registration_enabled": st["registration_enabled"],
                "public_users_directory_enabled": st["public_users_directory_enabled"],
                "public_repo_browsing_enabled": st["public_repo_browsing_enabled"],
            },
            "stats": {
                "public_repositories": counts["public"],
            },
            "setup_required": (not has_any_admin(db)),
        }
        # expose user count only when public users directory is enabled (admin-controlled privacy)
        if st["public_users_directory_enabled"]:
            payload["stats"]["users"] = count_users(db)
        return payload

    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        if path == "/health":
            return self._json(200, {"ok": True, "service": "cazzo-server", "version": __version__})
        if path == "/api/v1/server/info":
            return self._json(200, self._server_info())
        if path == "/api/v1/setup/status":
            return self._json(200, self._setup_status())
        if path == "/api/v1/public/server":
            return self._json(200, self._public_server())
        if path == "/api/v1/public/repositories":
            st = srv_settings.public_settings(self.config.db_path())
            if not st["public_repo_browsing_enabled"]:
                return self._json(403, {"ok": False, "error": "public_repo_browsing_disabled", "message": "Public repository browsing is disabled."})
            repos = list_public_repositories(self.config.db_path())
            # attach owner username (public)
            users = {u["id"]: u["username"] for u in list_users(self.config.db_path())}
            for r in repos:
                r["owner_username"] = users.get(r.get("owner_user_id"))
            return self._json(200, {"ok": True, "repositories": repos})
        if path == "/api/v1/public/users":
            st = srv_settings.public_settings(self.config.db_path())
            if not st["public_users_directory_enabled"]:
                return self._json(403, {"ok": False, "error": "public_users_directory_disabled", "message": "Public users directory is disabled."})
            users = public_list_users(self.config.db_path())
            return self._json(200, {"ok": True, "users": users})
        if len(parts) == 5 and parts[:4] == ["api", "v1", "public", "users"]:
            st = srv_settings.public_settings(self.config.db_path())
            if not st["public_users_directory_enabled"]:
                return self._json(403, {"ok": False, "error": "public_users_directory_disabled", "message": "Public users directory is disabled."})
            uname = parts[4]
            prof = public_get_user_profile(self.config.db_path(), uname)
            if not prof:
                return self._json(404, {"ok": False, "error": "not_found"})
            return self._json(200, {"ok": True, "user": prof})
        if len(parts) == 6 and parts[:4] == ["api", "v1", "public", "users"] and parts[5] == "repositories":
            st = srv_settings.public_settings(self.config.db_path())
            if not st["public_users_directory_enabled"] and not st["public_repo_browsing_enabled"]:
                return self._json(403, {"ok": False, "error": "disabled", "message": "Public browsing is disabled."})
            uname = parts[4]
            prof = public_get_user_profile(self.config.db_path(), uname)
            if not prof:
                return self._json(404, {"ok": False, "error": "not_found"})
            if not st["public_repo_browsing_enabled"]:
                return self._json(200, {"ok": True, "repositories": [], "message": "Public repository browsing is disabled."})
            repos = list_public_repositories(self.config.db_path(), owner_user_id=prof["id"])
            for r in repos:
                r["owner_username"] = prof["username"]
            return self._json(200, {"ok": True, "repositories": repos})
        if path == "/api/v1/auth/me":
            token = self._bearer()
            if not token:
                return self._json(401, {"ok": False, "error": "unauthorized"})
            user = get_user_by_token(self.config.db_path(), token)
            if not user:
                return self._json(401, {"ok": False, "error": "unauthorized"})
            return self._json(200, {"ok": True, "user": user})
        if path == "/api/v1/repositories":
            user = self._auth_user_optional()
            st = srv_settings.public_settings(self.config.db_path())
            if user is None and not st["public_repo_browsing_enabled"]:
                return self._json(200, {"ok": True, "repositories": [], "public_repo_browsing_disabled": True})
            repos = list_repositories(self.config.db_path(), user)
            # if public browsing disabled and user is not admin, hide public repos they don't own/have explicit access to?
            # keep it simple: unauthenticated blocked above; authenticated users still see repos per normal permissions.
            return self._json(200, {"ok": True, "repositories": repos})
        if path == "/api/v1/admin/users":
            user = self._auth_user_optional()
            if not user or not user.get('is_admin'):
                return self._json(403 if user else 401, {"ok": False, "error": "forbidden" if user else "unauthorized"})
            return self._json(200, {"ok": True, "users": list_users(self.config.db_path())})
        if path == "/api/v1/activity":
            user = self._auth_user_optional()
            if not user or not user.get('is_admin'):
                return self._json(403 if user else 401, {"ok": False, "error": "forbidden" if user else "unauthorized"})
            return self._json(200, {"ok": True, "activity": list_activity(self.config.db_path(), limit=200)})
        if path == "/api/v1/admin/settings":
            user = self._auth_user_optional()
            if not user or not user.get('is_admin'):
                return self._json(403 if user else 401, {"ok": False, "error": "forbidden" if user else "unauthorized"})
            return self._json(200, {"ok": True, "settings": srv_settings.get_all(self.config.db_path())})
        if path == "/api/v1/admin/config":
            user = self._auth_user_optional()
            if not user or not user.get('is_admin'):
                return self._json(403 if user else 401, {"ok": False, "error": "forbidden" if user else "unauthorized"})
            cfg = self.config
            return self._json(200, {"ok": True, "config": {
                "host": cfg.host, "port": cfg.port, "data_dir": cfg.data_dir,
                "db_path": str(cfg.db_path()), "token_hours": cfg.token_hours,
                "login_rate_limit": cfg.login_rate_limit, "login_rate_window_seconds": cfg.login_rate_window_seconds
            }, "notes": ["Read-only in web UI. No secrets stored in config.", "Changes require file edit + restart."]})
        if len(parts) >= 4 and parts[0:3] == ["api", "v1", "repositories"]:
            return self._route_repo("GET", parts, {})
        if path.startswith('/api/v1/crp/'):
            res = self.handle_crp_get(path, parts)
            if res is not None:
                return res
            return self._json(404, {"ok": False, "error": "not_found"})
        # Web UI / static
        if path == "/" or path == "/index.html":
            return self._serve_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
        if path == "/app.js":
            return self._serve_file(WEB_DIR / "app.js", "application/javascript; charset=utf-8")
        if path == "/styles.css":
            return self._serve_file(WEB_DIR / "styles.css", "text/css; charset=utf-8")
        # SPA-style routes (frontend handles view)
        if not path.startswith("/api/"):
            # serve known static file if present
            safe = path.lstrip("/")
            if safe:
                candidate = (WEB_DIR / safe).resolve()
                if str(candidate).startswith(str(WEB_DIR.resolve())) and candidate.is_file():
                    ctype = "text/plain; charset=utf-8"
                    if candidate.suffix == ".css": ctype = "text/css; charset=utf-8"
                    elif candidate.suffix == ".js": ctype = "application/javascript; charset=utf-8"
                    elif candidate.suffix == ".html": ctype = "text/html; charset=utf-8"
                    elif candidate.suffix == ".svg": ctype = "image/svg+xml"
                    elif candidate.suffix == ".png": ctype = "image/png"
                    return self._serve_file(candidate, ctype)
            return self._serve_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
        return self._json(404, {"ok": False, "error": "not_found"})

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        ip = self.client_address[0] if self.client_address else 'unknown'
        try:
            max_bytes = 50 * 1024 * 1024 if path.startswith('/api/v1/crp/') else 1024 * 64
            body = self._read_json(max_bytes=max_bytes)
        except Exception:
            return self._json(400, {"ok": False, "error": "invalid_json"})
        if path == "/api/v1/setup":
            # first-run setup: only when no admin exists
            if has_any_admin(self.config.db_path()):
                return self._json(403, {"ok": False, "error": "setup_already_completed", "message": "Setup is already complete."})
            username = str(body.get("username", ""))
            password = str(body.get("password", ""))
            password_confirm = str(body.get("password_confirm", ""))
            display_name = body.get("display_name")
            if password != password_confirm:
                return self._json(400, {"ok": False, "error": "password_mismatch", "message": "Password confirmation does not match."})
            try:
                user = create_initial_admin(self.config.db_path(), username, password, display_name=display_name)
                # optional basic server settings
                settings_update = {}
                for k in ("server_name", "server_description", "registration_enabled", "public_users_directory_enabled", "public_repo_browsing_enabled"):
                    if k in body:
                        settings_update[k] = body.get(k)
                if settings_update:
                    try:
                        srv_settings.set_settings(self.config.db_path(), settings_update)
                    except ValueError as e:
                        return self._json(400, {"ok": False, "error": "invalid_settings", "message": str(e)})
                log_activity(self.config.db_path(), actor=user, action='setup.initial_admin_created', target_type='user', target_id=user.get('id'), detail=user.get('username'))
                # auto-login for convenience
                result = authenticate(self.config.db_path(), username, password, token_hours=self.config.token_hours)
                return self._json(201, {"ok": True, "user": user, "token": result["token"], "expires_at": result["expires_at"]})
            except AuthError as e:
                msg = str(e)
                if "Setup já concluído" in msg:
                    return self._json(403, {"ok": False, "error": "setup_already_completed", "message": "Setup is already complete."})
                return self._json(400, {"ok": False, "error": "bad_request", "message": msg})

        if path == "/api/v1/auth/register":
            st = srv_settings.public_settings(self.config.db_path())
            if not st["registration_enabled"]:
                return self._json(403, {"ok": False, "error": "registration_disabled", "message": "Registration is disabled by the server administrator."})
            username = str(body.get("username", ""))
            password = str(body.get("password", ""))
            password_confirm = str(body.get("password_confirm", ""))
            display_name = body.get("display_name")
            if password != password_confirm:
                return self._json(400, {"ok": False, "error": "password_mismatch", "message": "Password confirmation does not match."})
            try:
                user = create_user(self.config.db_path(), username, password, display_name=display_name, is_admin=False)
                log_activity(self.config.db_path(), actor=user, action='auth.register', target_type='user', target_id=user.get('id'), detail=user.get('username'))
                return self._json(201, {"ok": True, "user": user})
            except AuthError as e:
                msg = str(e)
                code = "conflict" if "já existe" in msg.lower() else "bad_request"
                status = 409 if code == "conflict" else 400
                return self._json(status, {"ok": False, "error": code, "message": msg})

        if path == "/api/v1/auth/password":
            user = self._auth_user_required()
            if not user:
                return
            current_password = str(body.get("current_password", ""))
            new_password = str(body.get("new_password", ""))
            new_password_confirm = str(body.get("new_password_confirm", ""))
            if new_password != new_password_confirm:
                return self._json(400, {"ok": False, "error": "password_mismatch", "message": "New password confirmation does not match."})
            try:
                change_own_password(self.config.db_path(), user["id"], current_password, new_password)
                log_activity(self.config.db_path(), actor=user, action='auth.password_change', target_type='user', target_id=user.get('id'), detail=user.get('username'))
                return self._json(200, {"ok": True, "changed": True, "message": "Password changed. Please sign in again."})
            except AuthError as e:
                return self._json(400, {"ok": False, "error": "bad_request", "message": str(e)})

        if path == "/api/v1/auth/login":
            limit = int(getattr(self.config, 'login_rate_limit', 10))
            window = int(getattr(self.config, 'login_rate_window_seconds', 60))
            if not _rate_ok(f"login:{ip}", limit=limit, window=window):
                return self._json(429, {"ok": False, "error": "rate_limited"})
            username = str(body.get("username", ""))
            password = str(body.get("password", ""))
            try:
                result = authenticate(self.config.db_path(), username, password, token_hours=self.config.token_hours)
                log_activity(self.config.db_path(), actor=result.get('user'), action='auth.login', target_type='user', target_id=(result.get('user') or {}).get('id'), detail=(result.get('user') or {}).get('username'))
                return self._json(200, {"ok": True, **result})
            except AuthError:
                log_activity(self.config.db_path(), actor={'username': username}, action='auth.login_failed', ok=False, target_type='user', detail=username)
                return self._json(401, {"ok": False, "error": "invalid_credentials"})
        if path == "/api/v1/auth/logout":
            token = self._bearer()
            if not token:
                return self._json(401, {"ok": False, "error": "unauthorized"})
            actor = get_user_by_token(self.config.db_path(), token)
            revoked = revoke_token(self.config.db_path(), token)
            if actor:
                log_activity(self.config.db_path(), actor=actor, action='auth.logout', target_type='user', target_id=actor.get('id'), detail=actor.get('username'))
            return self._json(200, {"ok": True, "revoked": bool(revoked)})
        if path == "/api/v1/admin/users":
            actor = self._auth_user_optional()
            if not actor or not actor.get('is_admin'):
                return self._json(403 if actor else 401, {"ok": False, "error": "forbidden" if actor else "unauthorized"})
            try:
                user = create_user(self.config.db_path(), str(body.get('username','')), str(body.get('password','')), display_name=body.get('display_name'), is_admin=bool(body.get('is_admin', False)))
                log_activity(self.config.db_path(), actor=actor, action='user.create', target_type='user', target_id=user.get('id'), detail=user.get('username'))
                return self._json(201, {"ok": True, "user": user})
            except AuthError as e:
                return self._json(400, {"ok": False, "error": "bad_request", "message": str(e)})
        if len(parts) == 6 and parts[:4] == ['api','v1','admin','users'] and parts[5] == 'password':
            actor = self._auth_user_optional()
            if not actor or not actor.get('is_admin'):
                return self._json(403 if actor else 401, {"ok": False, "error": "forbidden" if actor else "unauthorized"})
            try:
                user = reset_password(self.config.db_path(), parts[4], str(body.get('new_password','')))
                log_activity(self.config.db_path(), actor=actor, action='user.password_reset', target_type='user', target_id=user.get('id'), detail=user.get('username'))
                return self._json(200, {"ok": True, "user": user})
            except AuthError as e:
                return self._json(400, {"ok": False, "error": "bad_request", "message": str(e)})
        if path == "/api/v1/repositories":
            user = self._auth_user_required()
            if not user:
                return
            # any authenticated user can create repo they own (owner is actor); global admin also allowed.
            try:
                repo = create_repository(
                    self.config.db_path(),
                    self.config.ensure_data_dir() / "repositories",
                    owner=user,
                    name=str(body.get("name", "")),
                    description=body.get("description"),
                    visibility=str(body.get("visibility", "private")),
                    default_branch=str(body.get("default_branch", "main")),
                )
                log_activity(self.config.db_path(), actor=user, action='repo.create', target_type='repository', target_id=repo.get('id'), repository_id=repo.get('id'), detail=repo.get('name'))
                return self._json(201, {"ok": True, "repository": repo})
            except RepoError as e:
                return self._repo_error(e)
        if len(parts) >= 4 and parts[0:3] == ["api", "v1", "repositories"]:
            return self._route_repo("POST", parts, body)
        if path.startswith('/api/v1/crp/'):
            res = self.handle_crp_post(path, parts, body)
            if res is not None:
                return res
            return self._json(404, {"ok": False, "error": "not_found"})
        return self._json(404, {"ok": False, "error": "not_found"})

    def do_PATCH(self):  # noqa: N802
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        try:
            body = self._read_json()
        except Exception:
            return self._json(400, {"ok": False, "error": "invalid_json"})
        if path == "/api/v1/admin/settings":
            actor = self._auth_user_optional()
            if not actor or not actor.get('is_admin'):
                return self._json(403 if actor else 401, {"ok": False, "error": "forbidden" if actor else "unauthorized"})
            try:
                updated = srv_settings.set_settings(self.config.db_path(), body)
                log_activity(self.config.db_path(), actor=actor, action='settings.update', target_type='server', target_id='settings')
                return self._json(200, {"ok": True, "settings": updated})
            except ValueError as e:
                return self._json(400, {"ok": False, "error": "bad_request", "message": str(e)})
        if path == "/api/v1/auth/profile":
            user = self._auth_user_required()
            if not user:
                return
            # allow self to update display_name only
            display_name = body.get("display_name")
            try:
                updated = update_user(self.config.db_path(), user["username"], display_name=display_name)
                log_activity(self.config.db_path(), actor=user, action='user.profile_update', target_type='user', target_id=user.get('id'), detail=user.get('username'))
                return self._json(200, {"ok": True, "user": updated})
            except AuthError as e:
                return self._json(400, {"ok": False, "error": "bad_request", "message": str(e)})
        if len(parts) == 5 and parts[:4] == ['api','v1','admin','users']:
            actor = self._auth_user_optional()
            if not actor or not actor.get('is_admin'):
                return self._json(403 if actor else 401, {"ok": False, "error": "forbidden" if actor else "unauthorized"})
            username = parts[4]
            try:
                if 'is_active' in body:
                    user = set_user_active(self.config.db_path(), username, bool(body.get('is_active')))
                else:
                    user = get_user_by_username(self.config.db_path(), username)
                if 'display_name' in body or 'is_admin' in body:
                    user = update_user(self.config.db_path(), username, display_name=body.get('display_name'), is_admin=body.get('is_admin') if 'is_admin' in body else None)
                if user is None:
                    return self._json(404, {"ok": False, "error": "not_found"})
                log_activity(self.config.db_path(), actor=actor, action='user.update', target_type='user', target_id=user.get('id'), detail=username)
                return self._json(200, {"ok": True, "user": user})
            except AuthError as e:
                msg = str(e)
                code = 404 if 'não encontrado' in msg.lower() else 400
                return self._json(code, {"ok": False, "error": "bad_request" if code==400 else "not_found", "message": msg})
        if len(parts) >= 4 and parts[0:3] == ["api", "v1", "repositories"]:
            return self._route_repo("PATCH", parts, body)
        return self._json(404, {"ok": False, "error": "not_found"})

    def do_DELETE(self):  # noqa: N802
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        try:
            body = self._read_json()
        except Exception:
            # allow empty body
            body = {}
        if len(parts) == 5 and parts[:4] == ['api','v1','admin','users']:
            actor = self._auth_user_optional()
            if not actor or not actor.get('is_admin'):
                return self._json(403 if actor else 401, {"ok": False, "error": "forbidden" if actor else "unauthorized"})
            username = parts[4]
            try:
                res = delete_user(self.config.db_path(), username)
                log_activity(self.config.db_path(), actor=actor, action='user.delete', target_type='user', target_id=username, detail=username)
                return self._json(200, {"ok": True, **res})
            except AuthError as e:
                msg = str(e)
                code = 404 if 'não encontrado' in msg.lower() else 400
                return self._json(code, {"ok": False, "error": "bad_request" if code==400 else "not_found", "message": msg})
        if len(parts) >= 4 and parts[0:3] == ["api", "v1", "repositories"]:
            # log deletions on success inside handler by wrapping
            return self._route_repo("DELETE", parts, body)
        return self._json(404, {"ok": False, "error": "not_found"})

    def do_PUT(self):  # noqa: N802
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        try:
            body = self._read_json()
        except Exception:
            return self._json(400, {"ok": False, "error": "invalid_json"})
        if len(parts) >= 4 and parts[0:3] == ["api", "v1", "repositories"]:
            return self._route_repo("PUT", parts, body)
        return self._json(404, {"ok": False, "error": "not_found"})

    def log_message(self, format, *args):  # noqa: A003
        print(f"[cazzo-server] {self.address_string()} - {format % args}")



    # --- CRP/1 (Cazzo Remote Protocol) ---
    def _crp_caps(self):
        return {
            "ok": True,
            "protocol": "crp/1",
            "service": "cazzo-server",
            "version": __version__,
            "capabilities": {
                "auth_bearer": True,
                "object_transfer": ["raw-get", "json-base64-put"],
                "ref_updates": ["atomic-compare-swap"],
                "hash": "sha256",
                "repo_storage": "cazzo-native",
            },
        }

    def _crp_repo_or_error(self, repo_id: str, needed: str):
        try:
            repo = get_repository(self.config.db_path(), repo_id, self._auth_user_optional(), needed)
            return repo, None
        except RepoError as e:
            return None, e

    def _crp_storage_dir(self, repo_id: str):
        # get raw repo row for storage path (after auth)
        from cazzo_server.users.permissions import get_repo_by_id
        row = get_repo_by_id(self.config.db_path(), repo_id)
        if not row:
            return None
        return Path(row["storage_path"])

    def handle_crp_get(self, path: str, parts: list[str]):
        if path == "/api/v1/crp/capabilities":
            return self._json(200, self._crp_caps())
        # /api/v1/crp/repos/{id}/refs
        if len(parts) == 6 and parts[:4] == ["api","v1","crp","repos"] and parts[5] == "refs":
            repo_id = parts[4]
            try:
                refs = list_repo_refs(self.config.db_path(), repo_id, self._auth_user_optional())
                return self._json(200, {"ok": True, "protocol": "crp/1", "repo_id": repo_id, "refs": refs})
            except RepoError as e:
                return self._repo_error(e)
        # /api/v1/crp/repos/{id}/objects
        if len(parts) == 6 and parts[:4] == ["api","v1","crp","repos"] and parts[5] == "objects":
            repo_id = parts[4]
            try:
                _repo = get_repository(self.config.db_path(), repo_id, self._auth_user_optional(), "read")
                storage_dir = self._crp_storage_dir(repo_id)
                ids = repo_storage.list_all_object_ids(storage_dir)
                return self._json(200, {"ok": True, "protocol": "crp/1", "repo_id": repo_id, "objects": ids})
            except RepoError as e:
                return self._repo_error(e)
        # /api/v1/crp/repos/{id}/objects/{oid}
        if len(parts) == 7 and parts[:4] == ["api","v1","crp","repos"] and parts[5] == "objects":
            repo_id = parts[4]
            oid = parts[6]
            kind = None
            try:
                from urllib.parse import parse_qs
                qs = parse_qs(urlparse(self.path).query)
                kind = (qs.get('kind') or [None])[0]
            except Exception:
                kind = None
            try:
                _repo = get_repository(self.config.db_path(), repo_id, self._auth_user_optional(), "read")
                storage_dir = self._crp_storage_dir(repo_id)
                kinds = [kind] if kind in ('blobs','trees','snapshots') else ['snapshots','trees','blobs']
                for k in kinds:
                    data = repo_storage.read_object_bytes(storage_dir, k, oid)
                    if data is not None:
                        body = data
                        self.send_response(200)
                        self.send_header("Content-Type", "application/octet-stream")
                        self.send_header("Content-Length", str(len(body)))
                        self.send_header("X-Cazzo-Protocol", "crp/1")
                        self.send_header("X-Cazzo-Object-Id", oid.lower())
                        self.send_header("X-Cazzo-Object-Kind", k)
                        self.end_headers()
                        self.wfile.write(body)
                        return True
                return self._json(404, {"ok": False, "error": "not_found", "message": "Object not found"})
            except RepoError as e:
                return self._repo_error(e)
            except ValueError as e:
                return self._json(400, {"ok": False, "error": "bad_request", "message": str(e)})
        return None

    def handle_crp_post(self, path: str, parts: list[str], body: dict):
        # POST /api/v1/crp/repos/resolve
        if path == "/api/v1/crp/repos/resolve":
            name = str(body.get("name", "")).strip()
            owner = str(body.get("owner", "")).strip()
            repo_id = str(body.get("repo_id", "")).strip()
            user = self._auth_user_optional()
            try:
                if repo_id:
                    repo = get_repository(self.config.db_path(), repo_id, user, "read")
                    return self._json(200, {"ok": True, "protocol": "crp/1", "repository": repo})
                if not name:
                    return self._json(400, {"ok": False, "error": "bad_request", "message": "name or repo_id is required"})
                # find by owner/name among visible repos
                repos = list_repositories(self.config.db_path(), user)
                matches = []
                for r in repos:
                    if r.get("name") != name:
                        continue
                    if owner:
                        # need owner username
                        ou = get_user_by_id(self.config.db_path(), r.get("owner_user_id"))
                        if not ou or ou.get("username") != owner:
                            continue
                    matches.append(r)
                if not matches:
                    return self._json(404, {"ok": False, "error": "not_found", "message": "Repository not found"})
                if len(matches) > 1:
                    return self._json(409, {"ok": False, "error": "ambiguous", "message": "Multiple repositories match; specify owner or repo_id"})
                return self._json(200, {"ok": True, "protocol": "crp/1", "repository": matches[0]})
            except RepoError as e:
                return self._repo_error(e)

        # POST /api/v1/crp/repos/{id}/fetch/objects (batch download)
        if len(parts) == 7 and parts[:4] == ["api","v1","crp","repos"] and parts[5] == "fetch" and parts[6] == "objects":
            repo_id = parts[4]
            try:
                _repo = get_repository(self.config.db_path(), repo_id, self._auth_user_optional(), "read")
                storage_dir = self._crp_storage_dir(repo_id)
                req_objects = body.get("objects") or []
                if not isinstance(req_objects, list) or not req_objects:
                    return self._json(400, {"ok": False, "error": "bad_request", "message": "objects required"})
                import base64
                out = []
                total_bytes = 0
                for obj in req_objects:
                    if not isinstance(obj, dict):
                        return self._json(400, {"ok": False, "error": "bad_request", "message": "invalid object entry"})
                    kind = str(obj.get("kind", "")).strip()
                    oid = str(obj.get("id", "")).strip().lower()
                    if kind not in ("blobs","trees","snapshots"):
                        return self._json(400, {"ok": False, "error": "bad_request", "message": f"invalid kind: {kind}"})
                    raw = repo_storage.read_object_bytes(storage_dir, kind, oid)
                    if raw is None:
                        return self._json(404, {"ok": False, "error": "not_found", "message": f"object not found: {kind}:{oid}"})
                    total_bytes += len(raw)
                    out.append({"kind": kind, "id": oid, "data_base64": base64.b64encode(raw).decode('ascii')})
                return self._json(200, {"ok": True, "protocol": "crp/1", "objects": out, "count": len(out), "total_bytes": total_bytes})
            except RepoError as e:
                return self._repo_error(e)
            except Exception as e:
                return self._json(400, {"ok": False, "error": "bad_request", "message": str(e)})

        # POST /api/v1/crp/repos/{id}/fetch/plan
        if len(parts) == 7 and parts[:4] == ["api","v1","crp","repos"] and parts[5] == "fetch" and parts[6] == "plan":
            repo_id = parts[4]
            try:
                repo = get_repository(self.config.db_path(), repo_id, self._auth_user_optional(), "read")
                storage_dir = self._crp_storage_dir(repo_id)
                refs = list_repo_refs(self.config.db_path(), repo_id, self._auth_user_optional())
                all_ids = repo_storage.list_all_object_ids(storage_dir)
                sizes = repo_storage.list_all_object_sizes(storage_dir)
                have = body.get("have") or {}
                want = {"blobs": [], "trees": [], "snapshots": []}
                want_sizes = {"blobs": {}, "trees": {}, "snapshots": {}}
                for kind in want.keys():
                    have_set = set((have.get(kind) or []))
                    for oid in all_ids.get(kind, []):
                        if oid not in have_set:
                            want[kind].append(oid)
                            if oid in (sizes.get(kind) or {}):
                                want_sizes[kind][oid] = sizes[kind][oid]
                total_bytes = sum(sum(v.values()) for v in want_sizes.values())
                return self._json(200, {"ok": True, "protocol": "crp/1", "repo_id": repo_id, "repository": repo, "refs": refs, "want": want, "want_sizes": want_sizes, "total_bytes": total_bytes, "have_counts": {k: len(v) for k,v in (have or {}).items() if isinstance(v,list)}})
            except RepoError as e:
                return self._repo_error(e)

        # POST /api/v1/crp/repos/{id}/push/objects/batch
        if len(parts) == 8 and parts[:4] == ["api","v1","crp","repos"] and parts[5] == "push" and parts[6] == "objects" and parts[7] == "batch":
            repo_id = parts[4]
            try:
                _repo = get_repository(self.config.db_path(), repo_id, self._auth_user_optional(), "write")
                storage_dir = self._crp_storage_dir(repo_id)
                objects = body.get("objects") or []
                if not isinstance(objects, list) or not objects:
                    return self._json(400, {"ok": False, "error": "bad_request", "message": "objects required"})
                import base64
                results = []
                stored = 0
                skipped = 0
                for obj in objects:
                    if not isinstance(obj, dict):
                        return self._json(400, {"ok": False, "error": "bad_request", "message": "invalid object entry"})
                    kind = str(obj.get("kind", "")).strip()
                    oid = str(obj.get("id", "")).strip().lower()
                    data_b64 = obj.get("data_base64")
                    if kind not in ("blobs","trees","snapshots"):
                        return self._json(400, {"ok": False, "error": "bad_request", "message": f"invalid kind: {kind}"})
                    if not isinstance(data_b64, str):
                        return self._json(400, {"ok": False, "error": "bad_request", "message": "data_base64 required"})
                    raw = base64.b64decode(data_b64.encode('ascii'), validate=True)
                    res = repo_storage.write_object_bytes(storage_dir, kind, oid, raw)
                    results.append(res)
                    if res.get('stored'): stored += 1
                    else: skipped += 1
                return self._json(200, {"ok": True, "protocol": "crp/1", "stored": stored, "skipped": skipped, "results": results})
            except RepoError as e:
                return self._repo_error(e)
            except Exception as e:
                return self._json(400, {"ok": False, "error": "bad_request", "message": str(e)})

        # POST /api/v1/crp/repos/{id}/push/objects
        if len(parts) == 7 and parts[:4] == ["api","v1","crp","repos"] and parts[5] == "push" and parts[6] == "objects":
            repo_id = parts[4]
            try:
                _repo = get_repository(self.config.db_path(), repo_id, self._auth_user_optional(), "write")
                storage_dir = self._crp_storage_dir(repo_id)
                kind = str(body.get("kind", "")).strip()
                oid = str(body.get("id", "")).strip().lower()
                data_b64 = body.get("data_base64")
                if kind not in ("blobs","trees","snapshots"):
                    return self._json(400, {"ok": False, "error": "bad_request", "message": "invalid kind"})
                if not isinstance(data_b64, str):
                    return self._json(400, {"ok": False, "error": "bad_request", "message": "data_base64 required"})
                import base64
                raw = base64.b64decode(data_b64.encode('ascii'), validate=True)
                result = repo_storage.write_object_bytes(storage_dir, kind, oid, raw)
                return self._json(200, {"ok": True, "protocol": "crp/1", **result})
            except RepoError as e:
                return self._repo_error(e)
            except Exception as e:
                return self._json(400, {"ok": False, "error": "bad_request", "message": str(e)})

        # POST /api/v1/crp/repos/{id}/push/refs
        if len(parts) == 7 and parts[:4] == ["api","v1","crp","repos"] and parts[5] == "push" and parts[6] == "refs":
            repo_id = parts[4]
            try:
                _repo = get_repository(self.config.db_path(), repo_id, self._auth_user_optional(), "write")
                storage_dir = self._crp_storage_dir(repo_id)
                updates = body.get("updates") or []
                if not isinstance(updates, list) or not updates:
                    return self._json(400, {"ok": False, "error": "bad_request", "message": "updates required"})
                results = []
                for upd in updates:
                    if not isinstance(upd, dict):
                        return self._json(400, {"ok": False, "error": "bad_request", "message": "invalid update"})
                    kind = str(upd.get("kind", "branch")).strip() or "branch"
                    name = str(upd.get("branch") or upd.get("tag") or upd.get("name") or "").strip()
                    old = upd.get("old")
                    new = upd.get("new")
                    old = str(old).strip() if old else None
                    new = str(new).strip() if new else None
                    # verify referenced snapshot exists before publishing
                    if new and not repo_storage.has_object(storage_dir, 'snapshots', new):
                        return self._json(409, {"ok": False, "error": "missing_object", "message": f"snapshot {new} not found on server"})
                    if kind == 'tag':
                        res = repo_storage.update_tag_ref_atomic(storage_dir, name, old=old, new=new)
                    else:
                        res = repo_storage.update_branch_ref_atomic(storage_dir, name, old=old, new=new)
                    results.append(res)
                    if not res.get('ok'):
                        return self._json(409, {"ok": False, "protocol": "crp/1", "results": results, **res})
                log_activity(self.config.db_path(), actor=self._auth_user_optional(), action='crp.push', target_type='repository', target_id=repo_id, repository_id=repo_id)
                return self._json(200, {"ok": True, "protocol": "crp/1", "results": results})
            except RepoError as e:
                return self._repo_error(e)
            except Exception as e:
                return self._json(400, {"ok": False, "error": "bad_request", "message": str(e)})
        return None
def serve(config: ServerConfig):
    Handler.config = config
    config.ensure_data_dir()
    from cazzo_server.database import init_db
    init_db(config.db_path())
    httpd = ThreadingHTTPServer((config.host, config.port), Handler)
    print(f"[cazzo-server] listening on http://{config.host}:{config.port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        print("[cazzo-server] stopped")
