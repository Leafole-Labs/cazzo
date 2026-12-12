from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from cazzo_server.database import db_conn, init_db
from cazzo_server.users.authentication import hash_password, verify_password, generate_token, hash_token, token_expiry, now_iso, is_expired


class AuthError(Exception):
    pass


def _normalize_username(username: str) -> str:
    u = (username or '').strip()
    if not u or len(u) < 3 or len(u) > 64:
        raise AuthError('Username inválido.')
    allowed = 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-'
    if any(c not in allowed for c in u):
        raise AuthError('Username inválido.')
    return u


def ensure_db(db_path: Path) -> None:
    init_db(db_path)


def create_user(db_path: Path, username: str, password: str, *, display_name: str | None = None, is_admin: bool = False) -> dict[str, Any]:
    username = _normalize_username(username)
    if not password or len(password) < 8:
        raise AuthError('Senha inválida (mínimo 8 caracteres).')
    ensure_db(db_path)
    uid = str(uuid.uuid4())
    ts = now_iso()
    ph = hash_password(password)
    with db_conn(db_path) as conn:
        try:
            conn.execute(
                'INSERT INTO users(id,username,display_name,password_hash,created_at,updated_at,is_active,is_admin) VALUES(?,?,?,?,?,?,?,?)',
                (uid, username, display_name, ph, ts, ts, 1, 1 if is_admin else 0)
            )
            conn.commit()
        except Exception as e:
            conn.rollback()
            if 'UNIQUE' in str(e).upper():
                raise AuthError('Username já existe.')
            raise
    user = get_user_by_username(db_path, username)
    if not user:
        raise AuthError('Falha ao criar usuário.')
    return user


def get_user_by_username(db_path: Path, username: str) -> dict[str, Any] | None:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute('SELECT id,username,display_name,created_at,updated_at,is_active,is_admin FROM users WHERE username=?', (username,)).fetchone()
        return dict(row) if row else None


def get_user_by_id(db_path: Path, user_id: str) -> dict[str, Any] | None:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute('SELECT id,username,display_name,created_at,updated_at,is_active,is_admin FROM users WHERE id=?', (user_id,)).fetchone()
        return dict(row) if row else None


def list_users(db_path: Path) -> list[dict[str, Any]]:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        rows = conn.execute('SELECT id,username,display_name,created_at,updated_at,is_active,is_admin FROM users ORDER BY username').fetchall()
        return [dict(r) for r in rows]


def set_user_active(db_path: Path, username: str, active: bool) -> dict[str, Any]:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute('SELECT id,username,is_admin,is_active FROM users WHERE username=?', (username,)).fetchone()
        if not row:
            raise AuthError('Usuário não encontrado.')
        row = dict(row)
        if (not active) and row.get('is_admin'):
            admins = conn.execute('SELECT COUNT(*) as c FROM users WHERE is_admin=1 AND is_active=1').fetchone()['c']
            if int(admins) <= 1:
                raise AuthError('Não é possível desativar o último administrador ativo.')
        cur = conn.execute('UPDATE users SET is_active=?, updated_at=? WHERE username=?', (1 if active else 0, now_iso(), username))
        if cur.rowcount == 0:
            conn.rollback()
            raise AuthError('Usuário não encontrado.')
        if not active:
            conn.execute('UPDATE tokens SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL', (now_iso(), row['id']))
        conn.commit()
    user = get_user_by_username(db_path, username)
    if not user:
        raise AuthError('Usuário não encontrado.')
    return user


def authenticate(db_path: Path, username: str, password: str, *, token_hours: int = 24) -> dict[str, Any]:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
        if not row:
            raise AuthError('Credenciais inválidas.')
        row = dict(row)
        ok, needs_rehash = verify_password(row['password_hash'], password)
        if not ok or not row['is_active']:
            raise AuthError('Credenciais inválidas.')
        if needs_rehash:
            conn.execute('UPDATE users SET password_hash=?, updated_at=? WHERE id=?', (hash_password(password), now_iso(), row['id']))
            conn.commit()
        token = generate_token()
        tid = str(uuid.uuid4())
        expires = token_expiry(token_hours)
        conn.execute('INSERT INTO tokens(id,user_id,token_hash,created_at,expires_at,revoked_at,last_used_at) VALUES(?,?,?,?,?,?,?)',
                     (tid, row['id'], hash_token(token), now_iso(), expires, None, None))
        conn.commit()
        user = {k: row[k] for k in ['id','username','display_name','created_at','updated_at','is_active','is_admin']}
        return {'token': token, 'expires_at': expires, 'user': user}


def get_user_by_token(db_path: Path, token: str) -> dict[str, Any] | None:
    ensure_db(db_path)
    th = hash_token(token)
    with db_conn(db_path) as conn:
        row = conn.execute('SELECT t.*, u.username,u.display_name,u.is_active,u.is_admin,u.created_at as u_created_at,u.updated_at as u_updated_at FROM tokens t JOIN users u ON u.id=t.user_id WHERE t.token_hash=?', (th,)).fetchone()
        if not row:
            return None
        row = dict(row)
        if row['revoked_at'] or is_expired(row['expires_at']) or not row['is_active']:
            return None
        conn.execute('UPDATE tokens SET last_used_at=? WHERE id=?', (now_iso(), row['id']))
        conn.commit()
        return {
            'id': row['user_id'],
            'username': row['username'],
            'display_name': row['display_name'],
            'is_active': row['is_active'],
            'is_admin': row['is_admin'],
            'created_at': row['u_created_at'],
            'updated_at': row['u_updated_at'],
        }


def revoke_token(db_path: Path, token: str) -> bool:
    ensure_db(db_path)
    th = hash_token(token)
    with db_conn(db_path) as conn:
        cur = conn.execute('UPDATE tokens SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL', (now_iso(), th))
        conn.commit()
        return cur.rowcount > 0

def update_user(db_path: Path, username: str, *, display_name: str | None = None, is_admin: bool | None = None) -> dict[str, Any]:
    ensure_db(db_path)
    user = get_user_by_username(db_path, username)
    if not user:
        raise AuthError('Usuário não encontrado.')
    with db_conn(db_path) as conn:
        if is_admin is False and user.get('is_admin'):
            admins = conn.execute('SELECT COUNT(*) as c FROM users WHERE is_admin=1 AND is_active=1').fetchone()['c']
            if int(admins) <= 1:
                raise AuthError('Não é possível remover privilégios do último administrador ativo.')
        if display_name is not None:
            conn.execute('UPDATE users SET display_name=?, updated_at=? WHERE username=?', (display_name, now_iso(), username))
        if is_admin is not None:
            conn.execute('UPDATE users SET is_admin=?, updated_at=? WHERE username=?', (1 if is_admin else 0, now_iso(), username))
        conn.commit()
    out = get_user_by_username(db_path, username)
    if not out:
        raise AuthError('Usuário não encontrado.')
    return out


def reset_password(db_path: Path, username: str, new_password: str) -> dict[str, Any]:
    if not new_password or len(new_password) < 8:
        raise AuthError('Senha inválida (mínimo 8 caracteres).')
    ensure_db(db_path)
    user = get_user_by_username(db_path, username)
    if not user:
        raise AuthError('Usuário não encontrado.')
    ph = hash_password(new_password)
    with db_conn(db_path) as conn:
        conn.execute('UPDATE users SET password_hash=?, updated_at=? WHERE username=?', (ph, now_iso(), username))
        # revoke existing tokens for safety
        conn.execute("UPDATE tokens SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (now_iso(), user['id']))
        conn.commit()
    return get_user_by_username(db_path, username)


def delete_user(db_path: Path, username: str) -> dict[str, Any]:
    ensure_db(db_path)
    user = get_user_by_username(db_path, username)
    if not user:
        raise AuthError('Usuário não encontrado.')
    with db_conn(db_path) as conn:
        # prevent deleting last admin
        admins = conn.execute('SELECT COUNT(*) as c FROM users WHERE is_admin=1 AND is_active=1').fetchone()['c']
        if user.get('is_admin') and admins <= 1:
            raise AuthError('Não é possível remover/desativar o último administrador.')
        conn.execute('DELETE FROM tokens WHERE user_id=?', (user['id'],))
        conn.execute('DELETE FROM repository_permissions WHERE user_id=?', (user['id'],))
        conn.execute('DELETE FROM users WHERE id=?', (user['id'],))
        conn.commit()
    return {'deleted': True, 'username': username}


def count_admins(db_path: Path) -> int:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute('SELECT COUNT(*) as c FROM users WHERE is_admin=1 AND is_active=1').fetchone()
        return int(row['c'] if row else 0)


def has_any_admin(db_path: Path) -> bool:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute('SELECT 1 FROM users WHERE is_admin=1 LIMIT 1').fetchone()
        return bool(row)


def count_users(db_path: Path) -> int:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute('SELECT COUNT(*) as c FROM users').fetchone()
        return int(row['c'] if row else 0)


def create_initial_admin(db_path: Path, username: str, password: str, *, display_name: str | None = None) -> dict[str, Any]:
    """Atomically create the first admin only when no admin exists."""
    username = _normalize_username(username)
    if not password or len(password) < 8:
        raise AuthError('Senha inválida (mínimo 8 caracteres).')
    ensure_db(db_path)
    uid = str(uuid.uuid4())
    ts = now_iso()
    ph = hash_password(password)
    with db_conn(db_path) as conn:
        try:
            conn.execute('BEGIN IMMEDIATE')
            exists = conn.execute('SELECT 1 FROM users WHERE is_admin=1 LIMIT 1').fetchone()
            if exists:
                conn.rollback()
                raise AuthError('Setup já concluído: já existe um administrador.')
            conn.execute(
                'INSERT INTO users(id,username,display_name,password_hash,created_at,updated_at,is_active,is_admin) VALUES(?,?,?,?,?,?,?,?)',
                (uid, username, display_name, ph, ts, ts, 1, 1)
            )
            conn.commit()
        except AuthError:
            raise
        except Exception as e:
            conn.rollback()
            if 'UNIQUE' in str(e).upper():
                raise AuthError('Username já existe.')
            raise
    user = get_user_by_username(db_path, username)
    if not user:
        raise AuthError('Falha ao criar administrador inicial.')
    return user


def change_own_password(db_path: Path, user_id: str, current_password: str, new_password: str) -> dict[str, Any]:
    if not new_password or len(new_password) < 8:
        raise AuthError('Senha inválida (mínimo 8 caracteres).')
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute('SELECT * FROM users WHERE id=?', (user_id,)).fetchone()
        if not row:
            raise AuthError('Usuário não encontrado.')
        row = dict(row)
        ok, _needs = verify_password(row['password_hash'], current_password)
        if not ok:
            raise AuthError('Senha atual inválida.')
        ph = hash_password(new_password)
        conn.execute('UPDATE users SET password_hash=?, updated_at=? WHERE id=?', (ph, now_iso(), user_id))
        # revoke other tokens is safer, but would log out current session too; keep simple: revoke all tokens then caller can re-login.
        conn.execute("UPDATE tokens SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL", (now_iso(), user_id))
        conn.commit()
    user = get_user_by_id(db_path, user_id)
    if not user:
        raise AuthError('Usuário não encontrado.')
    return user


def public_list_users(db_path: Path) -> list[dict[str, Any]]:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        rows = conn.execute(
            "SELECT username, display_name, created_at, is_admin FROM users WHERE is_active=1 ORDER BY username"
        ).fetchall()
        return [
            {
                "username": r["username"],
                "display_name": r["display_name"],
                "created_at": r["created_at"],
                "is_admin": bool(r["is_admin"]),
            }
            for r in rows
        ]


def public_get_user_profile(db_path: Path, username: str) -> dict[str, Any] | None:
    ensure_db(db_path)
    with db_conn(db_path) as conn:
        row = conn.execute(
            "SELECT id, username, display_name, created_at, is_admin, is_active FROM users WHERE username=?",
            (username,),
        ).fetchone()
        if not row:
            return None
        row = dict(row)
        if not row.get("is_active"):
            return None
        return {
            "id": row["id"],
            "username": row["username"],
            "display_name": row["display_name"],
            "created_at": row["created_at"],
            "is_admin": bool(row["is_admin"]),
        }

