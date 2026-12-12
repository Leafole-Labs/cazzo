from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from cazzo_server.database import db_conn, init_db
from cazzo_server.users.authentication import now_iso


def log_activity(db_path: Path, *, actor: dict[str, Any] | None, action: str, ok: bool = True,
                 target_type: str | None = None, target_id: str | None = None,
                 repository_id: str | None = None, detail: str | None = None) -> None:
    try:
        init_db(db_path)
        with db_conn(db_path) as conn:
            conn.execute(
                "INSERT INTO activity_log(id,created_at,actor_user_id,actor_username,action,target_type,target_id,repository_id,ok,detail) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    str(uuid.uuid4()), now_iso(),
                    (actor or {}).get('id'), (actor or {}).get('username'),
                    action, target_type, target_id, repository_id, 1 if ok else 0, detail,
                )
            )
            conn.commit()
    except Exception:
        # never break main operation because of logging
        return


def list_activity(db_path: Path, limit: int = 100) -> list[dict[str, Any]]:
    init_db(db_path)
    limit = max(1, min(int(limit or 100), 500))
    with db_conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM activity_log ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]
