from __future__ import annotations

from pathlib import Path
from typing import Any

from cazzo_server.database import db_conn, init_db


ROLE_RANK = {"read": 1, "write": 2, "admin": 3}


def ensure_db(db_path: Path) -> None:
    init_db(db_path)


def is_global_admin(user: dict[str, Any] | None) -> bool:
    return bool(user and user.get("is_admin"))


def get_repo_by_id(db_path: Path, repo_id: str) -> dict[str, Any] | None:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM repositories WHERE id=? AND deleted_at IS NULL", (repo_id,)).fetchone()
        return dict(row) if row else None


def get_repo_role(db_path: Path, repo_id: str, user: dict[str, Any] | None) -> str | None:
    if not user:
        return None
    repo = get_repo_by_id(db_path, repo_id)
    if not repo:
        return None
    if str(repo.get("owner_user_id")) == str(user.get("id")):
        return "admin"
    if is_global_admin(user):
        return "admin"
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute(
            "SELECT role FROM repository_permissions WHERE repo_id=? AND user_id=?",
            (repo_id, user.get("id")),
        ).fetchone()
        return str(row["role"]) if row else None


def has_role(role: str | None, needed: str) -> bool:
    if role is None:
        return False
    return ROLE_RANK.get(role, 0) >= ROLE_RANK.get(needed, 99)


def can_read_repo(repo: dict[str, Any], user: dict[str, Any] | None, role: str | None) -> bool:
    if repo.get("visibility") == "public":
        return True
    return has_role(role, "read")


def can_write_repo(role: str | None) -> bool:
    return has_role(role, "write")


def can_admin_repo(role: str | None) -> bool:
    return has_role(role, "admin")


def authorize_repo(db_path: Path, repo_id: str, user: dict[str, Any] | None, needed: str) -> tuple[dict[str, Any] | None, str | None, str | None]:
    """Return (repo, role, error_code). error_code is None on success.
    For private repos, unauthorized users get not_found to hide existence.
    """
    repo = get_repo_by_id(db_path, repo_id)
    if not repo:
        return None, None, "not_found"
    role = get_repo_role(db_path, repo_id, user)
    allowed = False
    if needed == "read":
        allowed = can_read_repo(repo, user, role)
    elif needed == "write":
        allowed = can_write_repo(role)
    elif needed == "admin":
        allowed = can_admin_repo(role)
    if allowed:
        return repo, role, None
    # hide private repos
    if repo.get("visibility") == "private":
        return None, role, "not_found"
    # public repo but insufficient privilege
    if user is None:
        return None, role, "unauthorized"
    return None, role, "forbidden"
