from __future__ import annotations

from pathlib import Path
from typing import Any

from cazzo_server.database import db_conn, init_db
from cazzo_server.users.authentication import now_iso

DEFAULTS: dict[str, str] = {
    "server_name": "Cazzo Server",
    "server_description": "A self-hosted Cazzo repository server.",
    "registration_enabled": "0",
    "public_users_directory_enabled": "1",
    "public_repo_browsing_enabled": "1",
}

BOOL_KEYS = {
    "registration_enabled",
    "public_users_directory_enabled",
    "public_repo_browsing_enabled",
}


def ensure_db(db_path: Path) -> None:
    init_db(db_path)


def _get_raw(db_path: Path, key: str) -> str | None:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute("SELECT value FROM server_settings WHERE key=?", (key,)).fetchone()
        return str(row["value"]) if row else None


def get_setting(db_path: Path, key: str) -> str:
    val = _get_raw(db_path, key)
    if val is None:
        return DEFAULTS.get(key, "")
    return val


def get_bool(db_path: Path, key: str) -> bool:
    return get_setting(db_path, key) == "1"


def get_all(db_path: Path) -> dict[str, Any]:
    ensure_db(db_path)
    out: dict[str, Any] = {}
    for k, default in DEFAULTS.items():
        out[k] = default
    with db_conn(db_path) as conn:
        rows = conn.execute("SELECT key, value FROM server_settings").fetchall()
    for r in rows:
        k = str(r["key"])
        if k in DEFAULTS:
            out[k] = str(r["value"])
    # normalize bools for API convenience
    for k in BOOL_KEYS:
        out[k] = out.get(k, DEFAULTS.get(k, "0")) == "1"
    return out


def set_settings(db_path: Path, updates: dict[str, Any]) -> dict[str, Any]:
    ensure_db(db_path)
    clean: dict[str, str] = {}
    for k, v in updates.items():
        if k not in DEFAULTS:
            continue
        if k in BOOL_KEYS:
            clean[k] = "1" if bool(v) else "0"
        else:
            s = str(v or "").strip()
            if k == "server_name":
                if not s:
                    raise ValueError("Server name is required.")
                if len(s) > 80:
                    raise ValueError("Server name is too long.")
            if k == "server_description" and len(s) > 280:
                raise ValueError("Server description is too long.")
            clean[k] = s
    if not clean:
        return get_all(db_path)
    ts = now_iso()
    with db_conn(db_path) as conn:
        for k, v in clean.items():
            conn.execute(
                "INSERT INTO server_settings(key,value,updated_at) VALUES(?,?,?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (k, v, ts),
            )
        conn.commit()
    return get_all(db_path)


def public_settings(db_path: Path) -> dict[str, Any]:
    alls = get_all(db_path)
    return {
        "server_name": alls["server_name"],
        "server_description": alls["server_description"],
        "registration_enabled": bool(alls["registration_enabled"]),
        "public_users_directory_enabled": bool(alls["public_users_directory_enabled"]),
        "public_repo_browsing_enabled": bool(alls["public_repo_browsing_enabled"]),
    }
