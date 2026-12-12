from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Iterator
from contextlib import contextmanager

SCHEMA_VERSION = 4

SCHEMA_V1 = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS schema_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  display_name TEXT,
  password_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  is_active INTEGER NOT NULL DEFAULT 1,
  is_admin INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_users_username ON users(username);
CREATE TABLE IF NOT EXISTS tokens (
  id TEXT PRIMARY KEY,
  user_id TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  revoked_at TEXT,
  last_used_at TEXT,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_tokens_user_id ON tokens(user_id);
CREATE INDEX IF NOT EXISTS idx_tokens_hash ON tokens(token_hash);
"""

SCHEMA_V2 = """
CREATE TABLE IF NOT EXISTS repositories (
  id TEXT PRIMARY KEY,
  owner_user_id TEXT NOT NULL,
  name TEXT NOT NULL,
  description TEXT,
  visibility TEXT NOT NULL CHECK(visibility IN ('public','private')),
  default_branch TEXT NOT NULL DEFAULT 'main',
  storage_path TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  deleted_at TEXT,
  FOREIGN KEY(owner_user_id) REFERENCES users(id) ON DELETE RESTRICT,
  UNIQUE(owner_user_id, name)
);
CREATE INDEX IF NOT EXISTS idx_repositories_owner ON repositories(owner_user_id);
CREATE INDEX IF NOT EXISTS idx_repositories_visibility ON repositories(visibility);
CREATE INDEX IF NOT EXISTS idx_repositories_deleted ON repositories(deleted_at);

CREATE TABLE IF NOT EXISTS repository_permissions (
  repo_id TEXT NOT NULL,
  user_id TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('read','write','admin')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY(repo_id, user_id),
  FOREIGN KEY(repo_id) REFERENCES repositories(id) ON DELETE CASCADE,
  FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_repo_permissions_user ON repository_permissions(user_id);
CREATE INDEX IF NOT EXISTS idx_repo_permissions_repo ON repository_permissions(repo_id);
"""

SCHEMA_V3 = """
CREATE TABLE IF NOT EXISTS activity_log (
  id TEXT PRIMARY KEY,
  created_at TEXT NOT NULL,
  actor_user_id TEXT,
  actor_username TEXT,
  action TEXT NOT NULL,
  target_type TEXT,
  target_id TEXT,
  repository_id TEXT,
  ok INTEGER NOT NULL DEFAULT 1,
  detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_activity_created_at ON activity_log(created_at);
CREATE INDEX IF NOT EXISTS idx_activity_repo ON activity_log(repository_id);
"""

SCHEMA_V4 = """
CREATE TABLE IF NOT EXISTS server_settings (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _get_version(conn: sqlite3.Connection) -> int:
    try:
        row = conn.execute("SELECT value FROM schema_meta WHERE key='version'").fetchone()
        if not row:
            return 0
        return int(row[0])
    except Exception:
        return 0


def init_db(db_path: Path) -> None:
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA_V1)
        conn.commit()
        v = _get_version(conn)
        if v < 1:
            conn.execute("INSERT OR REPLACE INTO schema_meta(key,value) VALUES('version','1')")
            conn.commit()
            v = 1
        if v < 2:
            conn.executescript(SCHEMA_V2)
            conn.execute("INSERT OR REPLACE INTO schema_meta(key,value) VALUES('version','2')")
            conn.commit()
            v = 2
        if v < 3:
            conn.executescript(SCHEMA_V3)
            conn.execute("INSERT OR REPLACE INTO schema_meta(key,value) VALUES('version','3')")
            conn.commit()
            v = 3
        if v < 4:
            conn.executescript(SCHEMA_V4)
            conn.execute("INSERT OR REPLACE INTO schema_meta(key,value) VALUES('version','4')")
            conn.commit()
            v = 4
        if v != SCHEMA_VERSION:
            conn.execute("INSERT OR REPLACE INTO schema_meta(key,value) VALUES('version',?)", (str(SCHEMA_VERSION),))
            conn.commit()
    finally:
        conn.close()


@contextmanager
def db_conn(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = connect(db_path)
    try:
        yield conn
    finally:
        conn.close()
