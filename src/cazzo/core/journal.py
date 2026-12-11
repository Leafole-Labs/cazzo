from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cazzo.storage.repository import Repository, atomic_write_json


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def journals_dir(repo: Repository) -> Path:
    return repo.cazzo_dir / "journals"


def journal_path(repo: Repository, txid: str) -> Path:
    safe = "".join(c for c in txid if c.isalnum() or c in "-_")
    return journals_dir(repo) / f"{safe}.json"


def begin_journal(repo: Repository, operation: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    journals_dir(repo).mkdir(parents=True, exist_ok=True)
    txid = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    data = {
        "version": 1,
        "txid": txid,
        "operation": operation,
        "state": "prepared",
        "created_at": _now(),
        "updated_at": _now(),
        "pid": os.getpid(),
        "details": details or {},
        "steps": [],
    }
    atomic_write_json(journal_path(repo, txid), data)
    return data


def update_journal(repo: Repository, journal: dict[str, Any], *, state: str | None = None, step: str | None = None, details: dict[str, Any] | None = None) -> dict[str, Any]:
    if state:
        journal["state"] = state
    if step:
        journal.setdefault("steps", []).append({"time": _now(), "step": step})
    if details:
        journal.setdefault("details", {}).update(details)
    journal["updated_at"] = _now()
    atomic_write_json(journal_path(repo, journal["txid"]), journal)
    return journal


def commit_journal(repo: Repository, journal: dict[str, Any]) -> dict[str, Any]:
    return update_journal(repo, journal, state="committed", step="committed")


def mark_recovery_required(repo: Repository, journal: dict[str, Any], reason: str) -> dict[str, Any]:
    journal.setdefault("details", {})["recovery_reason"] = reason
    return update_journal(repo, journal, state="recovery_required", step="recovery_required")


def list_journals(repo: Repository) -> list[dict[str, Any]]:
    d = journals_dir(repo)
    if not d.exists():
        return []
    out = []
    for p in sorted(d.glob("*.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            out.append({"txid": p.stem, "state": "invalid", "path": str(p), "error": "invalid json"})
    return out
