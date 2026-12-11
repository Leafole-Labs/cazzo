from __future__ import annotations

import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from cazzo_server import __version__
from cazzo_server.config import ServerConfig
from cazzo_server.users.manager import authenticate, get_user_by_token, revoke_token, AuthError
from cazzo_server.repositories.manager import (
    RepoError,
    create_repository,
    get_repository,
    list_repositories,
    update_repository,
    delete_repository,
    list_repo_refs,
    list_repo_branches,
    list_repo_tags,
    grant_or_update_permission,
    revoke_permission,
    list_permissions,
    transfer_ownership,
)


_RATE = {}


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

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", "0") or "0")
        if length > 1024 * 64:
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

    def do_GET(self):  # noqa: N802
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        if path == "/health":
            return self._json(200, {"ok": True, "service": "cazzo-server", "version": __version__})
        if path == "/api/v1/auth/me":
            token = self._bearer()
            if not token:
                return self._json(401, {"ok": False, "error": "unauthorized"})
            user = get_user_by_token(self.config.db_path(), token)
            if not user:
                return self._json(401, {"ok": False, "error": "unauthorized"})
            return self._json(200, {"ok": True, "user": user})
        if path == "/api/v1/repositories":
            repos = list_repositories(self.config.db_path(), self._auth_user_optional())
            return self._json(200, {"ok": True, "repositories": repos})
        if len(parts) >= 4 and parts[0:3] == ["api", "v1", "repositories"]:
            return self._route_repo("GET", parts, {})
        return self._json(404, {"ok": False, "error": "not_found"})

    def do_POST(self):  # noqa: N802
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        ip = self.client_address[0] if self.client_address else 'unknown'
        try:
            body = self._read_json()
        except Exception:
            return self._json(400, {"ok": False, "error": "invalid_json"})
        if path == "/api/v1/auth/login":
            limit = int(getattr(self.config, 'login_rate_limit', 10))
            window = int(getattr(self.config, 'login_rate_window_seconds', 60))
            if not _rate_ok(f"login:{ip}", limit=limit, window=window):
                return self._json(429, {"ok": False, "error": "rate_limited"})
            username = str(body.get("username", ""))
            password = str(body.get("password", ""))
            try:
                result = authenticate(self.config.db_path(), username, password, token_hours=self.config.token_hours)
                return self._json(200, {"ok": True, **result})
            except AuthError:
                return self._json(401, {"ok": False, "error": "invalid_credentials"})
        if path == "/api/v1/auth/logout":
            token = self._bearer()
            if not token:
                return self._json(401, {"ok": False, "error": "unauthorized"})
            revoked = revoke_token(self.config.db_path(), token)
            return self._json(200, {"ok": True, "revoked": bool(revoked)})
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
                return self._json(201, {"ok": True, "repository": repo})
            except RepoError as e:
                return self._repo_error(e)
        if len(parts) >= 4 and parts[0:3] == ["api", "v1", "repositories"]:
            return self._route_repo("POST", parts, body)
        return self._json(404, {"ok": False, "error": "not_found"})

    def do_PATCH(self):  # noqa: N802
        path = urlparse(self.path).path
        parts = [p for p in path.split("/") if p]
        try:
            body = self._read_json()
        except Exception:
            return self._json(400, {"ok": False, "error": "invalid_json"})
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
        if len(parts) >= 4 and parts[0:3] == ["api", "v1", "repositories"]:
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
