from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from cazzo.storage.repository import Repository, atomic_write_json, _read_json, now_iso, CazzoError


def remotes_dir(repo: Repository) -> Path:
    p = repo.cazzo_dir / "remotes"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _remote_path(repo: Repository, name: str) -> Path:
    name = validate_remote_name(name)
    return remotes_dir(repo) / f"{name}.json"


def validate_remote_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise CazzoError("Nome de remote inválido")
    allowed = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-"
    if any(c not in allowed for c in name):
        raise CazzoError("Nome de remote inválido")
    return name


def normalize_remote_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not (url.startswith("http://") or url.startswith("https://")):
        raise CazzoError("URL inválida (use http:// ou https://)")
    return url


def add_remote(repo: Repository, name: str, url: str) -> dict[str, Any]:
    name = validate_remote_name(name)
    url = normalize_remote_url(url)
    p = _remote_path(repo, name)
    if p.exists():
        raise CazzoError(f"Remote '{name}' já existe")
    data = {"name": name, "url": url, "created_at": now_iso(), "updated_at": now_iso()}
    atomic_write_json(p, data)
    return data


def remove_remote(repo: Repository, name: str) -> dict[str, Any]:
    p = _remote_path(repo, name)
    if not p.exists():
        raise CazzoError(f"Remote '{name}' não encontrado")
    p.unlink()
    return {"removed": True, "name": name}


def rename_remote(repo: Repository, old: str, new: str) -> dict[str, Any]:
    old_p = _remote_path(repo, old)
    new = validate_remote_name(new)
    new_p = _remote_path(repo, new)
    if not old_p.exists():
        raise CazzoError(f"Remote '{old}' não encontrado")
    if new_p.exists():
        raise CazzoError(f"Remote '{new}' já existe")
    data = _read_json(old_p)
    data["name"] = new
    data["updated_at"] = now_iso()
    atomic_write_json(new_p, data)
    old_p.unlink()
    return data


def get_remote(repo: Repository, name: str) -> dict[str, Any]:
    p = _remote_path(repo, name)
    if not p.exists():
        raise CazzoError(f"Remote '{name}' não encontrado")
    return _read_json(p)

def set_remote_url(repo: Repository, name: str, url: str) -> dict[str, Any]:
    name = validate_remote_name(name)
    url = normalize_remote_url(url)
    p = _remote_path(repo, name)
    if not p.exists():
        raise CazzoError(f"Remote '{name}' n?o encontrado")
    data = _read_json(p)
    data["url"] = url
    data["updated_at"] = now_iso()
    atomic_write_json(p, data)
    return data



def list_remotes(repo: Repository) -> list[dict[str, Any]]:
    out = []
    for p in sorted(remotes_dir(repo).glob("*.json")):
        try:
            out.append(read_json(p))
        except Exception:
            pass
    return out


# --- credentials (user-level) ---

def credentials_path() -> Path:
    base = Path(os.environ.get("CAZZO_HOME") or (Path.home() / ".cazzo"))
    base.mkdir(parents=True, exist_ok=True)
    return base / "credentials.json"


def load_credentials() -> dict[str, Any]:
    p = credentials_path()
    if not p.exists():
        return {"version": 1, "servers": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {"version": 1, "servers": {}}
        data.setdefault("version", 1)
        data.setdefault("servers", {})
        return data
    except Exception:
        return {"version": 1, "servers": {}}


def save_credentials(data: dict[str, Any]) -> None:
    p = credentials_path()
    atomic_write_json(p, data)
    try:
        os.chmod(p, 0o600)
    except Exception:
        pass


def server_key(server_url: str) -> str:
    return normalize_remote_url(server_url)


def set_server_token(server_url: str, *, token: str, username: str | None = None, user: dict[str, Any] | None = None) -> dict[str, Any]:
    data = load_credentials()
    servers = data.setdefault("servers", {})
    key = server_key(server_url)
    servers[key] = {
        "server": key,
        "token": token,
        "username": username or (user or {}).get("username"),
        "user": user,
        "updated_at": now_iso(),
    }
    save_credentials(data)
    return servers[key]


def get_server_token(server_url: str) -> dict[str, Any] | None:
    data = load_credentials()
    return (data.get("servers") or {}).get(server_key(server_url))


def remove_server_token(server_url: str) -> bool:
    data = load_credentials()
    servers = data.get("servers") or {}
    key = server_key(server_url)
    if key in servers:
        del servers[key]
        data["servers"] = servers
        save_credentials(data)
        return True
    return False
