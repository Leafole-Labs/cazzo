from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from cazzo.storage.repository import Repository, atomic_write_json


def _index_path(repo: Repository) -> Path:
    return repo.index_path


def load_index(repo: Repository) -> dict[str, Any]:
    p = _index_path(repo)
    if not p.exists():
        return {"version": 1, "head_snapshot": None, "staged": {}, "staged_deletes": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"version": 1, "head_snapshot": None, "staged": {}, "staged_deletes": []}
    # migrate old format {tracked:..., last_snapshot:...}
    if "staged" not in data:
        return {
            "version": 1,
            "head_snapshot": data.get("last_snapshot"),
            "staged": {},
            "staged_deletes": [],
            "legacy_tracked": data.get("tracked", {}),
        }
    data.setdefault("version", 1)
    data.setdefault("head_snapshot", None)
    data.setdefault("staged", {})
    data.setdefault("staged_deletes", [])
    return data


def save_index(repo: Repository, data: dict[str, Any]) -> None:
    data.setdefault("version", 1)
    data.setdefault("staged", {})
    data.setdefault("staged_deletes", [])
    atomic_write_json(_index_path(repo), data)


def clear_staged(repo: Repository, head_snapshot: str | None) -> None:
    save_index(repo, {"version": 1, "head_snapshot": head_snapshot, "staged": {}, "staged_deletes": []})
