from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from cazzo_server.database import db_conn, init_db
from cazzo_server.users.authentication import now_iso
from cazzo_server.users.manager import get_user_by_id
from cazzo_server.users.permissions import authorize_repo, get_repo_by_id, is_global_admin
from cazzo_server.repositories.storage import init_repo_storage, get_refs, list_branches, list_tags, list_snapshots, get_snapshot, list_objects, get_object_meta, storage_stats


class RepoError(Exception):
    def __init__(self, message: str, code: str = "bad_request"):
        super().__init__(message)
        self.code = code


def ensure_db(db_path: Path) -> None:
    init_db(db_path)


def _norm_name(name: str) -> str:
    name = (name or "").strip()
    if not name or len(name) > 100:
        raise RepoError("Nome de repositório inválido.")
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise RepoError("Nome de repositório inválido.")
    return name


def _norm_visibility(v: str) -> str:
    v = (v or "").strip().lower()
    if v not in ("public", "private"):
        raise RepoError("Visibilidade inválida.")
    return v


def _repo_row_to_dict(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "owner_user_id": row["owner_user_id"],
        "name": row["name"],
        "description": row.get("description"),
        "visibility": row["visibility"],
        "default_branch": row.get("default_branch") or "main",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def create_repository(db_path: Path, repos_root: Path, *, owner: dict[str, Any], name: str, description: str | None = None, visibility: str = "private", default_branch: str = "main") -> dict[str, Any]:
    ensure_db(db_path)
    name = _norm_name(name)
    visibility = _norm_visibility(visibility)
    default_branch = (default_branch or "main").strip() or "main"
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", default_branch):
        raise RepoError("Branch padrão inválida.")
    rid = str(uuid.uuid4())
    ts = now_iso()
    storage_dir = repos_root / rid
    storage_path = str(storage_dir.resolve())
    with db_conn(db_path) as conn:
        try:
            conn.execute(
                "INSERT INTO repositories(id,owner_user_id,name,description,visibility,default_branch,storage_path,created_at,updated_at,deleted_at) VALUES(?,?,?,?,?,?,?,?,?,NULL)",
                (rid, owner["id"], name, description, visibility, default_branch, storage_path, ts, ts),
            )
            conn.commit()
        except Exception as e:
            conn.rollback()
            if "UNIQUE" in str(e).upper():
                raise RepoError("Repositório já existe para este proprietário.", "conflict")
            raise
    init_repo_storage(storage_dir, repo_name=name, default_branch=default_branch, repo_id=rid)
    repo = get_repo_by_id(db_path, rid)
    if not repo:
        raise RepoError("Falha ao criar repositório.", "internal")
    return _repo_row_to_dict(repo)


def get_repository(db_path: Path, repo_id: str, user: dict[str, Any] | None, needed: str = "read") -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, needed)
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    return _repo_row_to_dict(repo)


def list_repositories(db_path: Path, user: dict[str, Any] | None) -> list[dict[str, Any]]:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM repositories WHERE deleted_at IS NULL ORDER BY created_at DESC").fetchall()
    out = []
    for row in rows:
        repo = dict(row)
        # visibility filter
        if repo.get("visibility") == "public":
            out.append(_repo_row_to_dict(repo))
            continue
        if not user:
            continue
        if str(repo.get("owner_user_id")) == str(user.get("id")) or is_global_admin(user):
            out.append(_repo_row_to_dict(repo))
            continue
        with db_conn(db_path) as conn:
            perm = conn.execute("SELECT role FROM repository_permissions WHERE repo_id=? AND user_id=?", (repo["id"], user["id"])).fetchone()
        if perm:
            out.append(_repo_row_to_dict(repo))
    return out


def list_public_repositories(db_path: Path, *, owner_user_id: str | None = None) -> list[dict[str, Any]]:
    ensure_db(db_path)
    q = "SELECT * FROM repositories WHERE deleted_at IS NULL AND visibility='public'"
    args: list[Any] = []
    if owner_user_id:
        q += " AND owner_user_id=?"
        args.append(owner_user_id)
    q += " ORDER BY created_at DESC"
    with db_conn(db_path) as conn:
        rows = conn.execute(q, args).fetchall()
    return [_repo_row_to_dict(dict(r)) for r in rows]


def count_repositories(db_path: Path) -> dict[str, int]:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        total = int(conn.execute("SELECT COUNT(*) FROM repositories WHERE deleted_at IS NULL").fetchone()[0])
        public = int(conn.execute("SELECT COUNT(*) FROM repositories WHERE deleted_at IS NULL AND visibility='public'").fetchone()[0])
        private = int(conn.execute("SELECT COUNT(*) FROM repositories WHERE deleted_at IS NULL AND visibility='private'").fetchone()[0])
    return {"total": total, "public": public, "private": private}


def update_repository(db_path: Path, repo_id: str, user: dict[str, Any] | None, *, name: str | None = None, description: str | None = None, visibility: str | None = None) -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, "admin")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    updates = {}
    if name is not None:
        updates["name"] = _norm_name(name)
    if description is not None:
        updates["description"] = description
    if visibility is not None:
        updates["visibility"] = _norm_visibility(visibility)
    if not updates:
        return _repo_row_to_dict(repo)
    updates["updated_at"] = now_iso()
    sets = ", ".join([f"{k}=?" for k in updates.keys()])
    vals = list(updates.values()) + [repo_id]
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        try:
            conn.execute(f"UPDATE repositories SET {sets} WHERE id=?", vals)
            conn.commit()
        except Exception as e:
            conn.rollback()
            if "UNIQUE" in str(e).upper():
                raise RepoError("Nome de repositório já existe para este proprietário.", "conflict")
            raise
    repo2 = get_repo_by_id(db_path, repo_id)
    return _repo_row_to_dict(repo2)


def delete_repository(db_path: Path, repo_id: str, user: dict[str, Any] | None, *, confirm_name: str | None = None) -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, "admin")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    if not confirm_name or confirm_name != repo.get("name"):
        raise RepoError("Confirmação de exclusão inválida. Informe confirm_name com o nome do repositório.", "confirmation_required")
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        conn.execute("UPDATE repositories SET deleted_at=?, updated_at=? WHERE id=?", (now_iso(), now_iso(), repo_id))
        conn.commit()
    # physical cleanup can be done later by admin task; keep safe soft-delete now
    return {"deleted": True, "id": repo_id}


def list_repo_refs(db_path: Path, repo_id: str, user: dict[str, Any] | None) -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, "read")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    storage_dir = Path(repo["storage_path"])
    return get_refs(storage_dir)


def list_repo_branches(db_path: Path, repo_id: str, user: dict[str, Any] | None) -> list[dict[str, Any]]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, "read")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    return list_branches(Path(repo["storage_path"]))


def list_repo_tags(db_path: Path, repo_id: str, user: dict[str, Any] | None) -> list[dict[str, Any]]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, "read")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    return list_tags(Path(repo["storage_path"]))

def list_repo_snapshots(db_path: Path, repo_id: str, user: dict[str, Any] | None, limit: int = 100) -> list[dict[str, Any]]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, "read")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    return list_snapshots(Path(repo["storage_path"]), limit=limit)


def get_repo_snapshot(db_path: Path, repo_id: str, user: dict[str, Any] | None, snapshot_id: str) -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, "read")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    obj = get_snapshot(Path(repo["storage_path"]), snapshot_id)
    if obj is None:
        raise RepoError("Snapshot não encontrado.", "not_found")
    return obj


def list_repo_objects(db_path: Path, repo_id: str, user: dict[str, Any] | None, limit: int = 200) -> list[dict[str, Any]]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, "read")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    return list_objects(Path(repo["storage_path"]), limit=limit)


def get_repo_object(db_path: Path, repo_id: str, user: dict[str, Any] | None, oid: str) -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, "read")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    try:
        obj = get_object_meta(Path(repo["storage_path"]), oid)
    except ValueError:
        raise RepoError("ID de objeto inválido.", "bad_request")
    if obj is None:
        raise RepoError("Objeto não encontrado.", "not_found")
    return obj


def get_repo_storage_stats(db_path: Path, repo_id: str, user: dict[str, Any] | None) -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, user, "read")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    return storage_stats(Path(repo["storage_path"]))


# permissions management

def grant_or_update_permission(db_path: Path, repo_id: str, actor: dict[str, Any] | None, target_user_id: str, role: str) -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, actor, "admin")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    role = (role or "").strip().lower()
    if role not in ("read", "write", "admin"):
        raise RepoError("Papel inválido.")
    if str(target_user_id) == str(repo["owner_user_id"]):
        raise RepoError("Proprietário já possui acesso administrativo.")
    target = get_user_by_id(db_path, target_user_id)
    if not target:
        raise RepoError("Usuário alvo não encontrado.", "not_found")
    ensure_db(db_path)
    ts = now_iso()
    with db_conn(db_path) as conn:
        conn.execute(
            "INSERT INTO repository_permissions(repo_id,user_id,role,created_at,updated_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(repo_id,user_id) DO UPDATE SET role=excluded.role, updated_at=excluded.updated_at",
            (repo_id, target_user_id, role, ts, ts),
        )
        conn.commit()
    return {"repo_id": repo_id, "user_id": target_user_id, "role": role}


def revoke_permission(db_path: Path, repo_id: str, actor: dict[str, Any] | None, target_user_id: str) -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, actor, "admin")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        conn.execute("DELETE FROM repository_permissions WHERE repo_id=? AND user_id=?", (repo_id, target_user_id))
        conn.commit()
    return {"repo_id": repo_id, "user_id": target_user_id, "revoked": True}


def list_permissions(db_path: Path, repo_id: str, actor: dict[str, Any] | None) -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, actor, "admin")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT p.repo_id,p.user_id,p.role,p.created_at,p.updated_at,u.username FROM repository_permissions p JOIN users u ON u.id=p.user_id WHERE p.repo_id=? ORDER BY u.username",
            (repo_id,),
        ).fetchall()
    owner = get_user_by_id(db_path, repo["owner_user_id"])
    return {
        "repo_id": repo_id,
        "owner": {"user_id": repo["owner_user_id"], "username": owner.get("username") if owner else None, "role": "owner"},
        "collaborators": [dict(r) for r in rows],
    }


def transfer_ownership(db_path: Path, repo_id: str, actor: dict[str, Any] | None, new_owner_user_id: str) -> dict[str, Any]:
    repo, _role, err = authorize_repo(db_path, repo_id, actor, "admin")
    if err == "not_found":
        raise RepoError("Repositório não encontrado.", "not_found")
    if err == "unauthorized":
        raise RepoError("Autenticação necessária.", "unauthorized")
    if err == "forbidden":
        raise RepoError("Permissão negada.", "forbidden")
    # only current owner or global admin can transfer
    if not (is_global_admin(actor) or (actor and str(actor.get("id")) == str(repo["owner_user_id"]))):
        raise RepoError("Apenas o proprietário ou admin global pode transferir propriedade.", "forbidden")
    if str(new_owner_user_id) == str(repo["owner_user_id"]):
        raise RepoError("Novo proprietário é o mesmo proprietário atual.", "bad_request")
    target = get_user_by_id(db_path, new_owner_user_id)
    if not target:
        raise RepoError("Usuário alvo não encontrado.", "not_found")
    ensure_db(db_path)
    ts = now_iso()
    with db_conn(db_path) as conn:
        try:
            conn.execute("BEGIN")
            conn.execute("UPDATE repositories SET owner_user_id=?, updated_at=? WHERE id=?", (new_owner_user_id, ts, repo_id))
            # new owner gets implicit admin by ownership; remove explicit permission row
            conn.execute("DELETE FROM repository_permissions WHERE repo_id=? AND user_id=?", (repo_id, new_owner_user_id))
            # old owner loses implicit admin; keep explicit permission only if it existed before.
            # (no automatic admin grant)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    repo2 = get_repo_by_id(db_path, repo_id)
    return _repo_row_to_dict(repo2)

def purge_deleted_repository(db_path: Path, repos_root: Path, *, actor: dict[str, Any] | None, repo_id: str, confirm_name: str | None = None) -> dict[str, Any]:
    ensure_db(db_path)
    if not is_global_admin(actor):
        raise RepoError("Apenas admin global pode executar limpeza física.", "forbidden")
    with db_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM repositories WHERE id=?", (repo_id,)).fetchone()
    if not row:
        raise RepoError("Repositório não encontrado.", "not_found")
    repo = dict(row)
    if not repo.get("deleted_at"):
        raise RepoError("Repositório não está marcado como excluído.", "conflict")
    if not confirm_name or confirm_name != repo.get("name"):
        raise RepoError("Confirmação de limpeza inválida.", "confirmation_required")
    # resolve safe path from internal storage_path and validate containment
    storage_dir = Path(repo["storage_path"]).resolve()
    repos_root_resolved = repos_root.resolve()
    try:
        storage_dir.relative_to(repos_root_resolved)
    except Exception:
        raise RepoError("Caminho de armazenamento inválido para limpeza.", "bad_request")
    # never allow deleting repos root itself
    if storage_dir == repos_root_resolved:
        raise RepoError("Caminho de armazenamento inválido para limpeza.", "bad_request")
    # remove directory if exists
    import shutil
    fs_removed = False
    if storage_dir.exists():
        shutil.rmtree(storage_dir)
        fs_removed = True
    with db_conn(db_path) as conn:
        conn.execute("DELETE FROM repository_permissions WHERE repo_id=?", (repo_id,))
        conn.execute("DELETE FROM repositories WHERE id=?", (repo_id,))
        conn.commit()
    return {"purged": True, "id": repo_id, "filesystem_removed": fs_removed}

