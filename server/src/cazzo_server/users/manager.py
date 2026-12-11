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
        cur = conn.execute('UPDATE users SET is_active=?, updated_at=? WHERE username=?', (1 if active else 0, now_iso(), username))
        if cur.rowcount == 0:
            conn.rollback()
            raise AuthError('Usuário não encontrado.')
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
