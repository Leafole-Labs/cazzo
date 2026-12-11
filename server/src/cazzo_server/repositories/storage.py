from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from cazzo_server.users.authentication import now_iso


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _canonical_json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{os.urandom(4).hex()}")
    try:
        with tmp.open("wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(str(tmp), str(path))
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        raise


def init_repo_storage(storage_dir: Path, *, repo_name: str, default_branch: str = "main", repo_id: str = "") -> None:
    cazzo = storage_dir / ".cazzo"
    if cazzo.exists():
        return
    (cazzo / "objects" / "blobs").mkdir(parents=True, exist_ok=False)
    (cazzo / "objects" / "trees").mkdir(parents=True, exist_ok=False)
    (cazzo / "objects" / "snapshots").mkdir(parents=True, exist_ok=False)
    (cazzo / "objects" / "metadata").mkdir(parents=True, exist_ok=False)
    (cazzo / "refs" / "branches").mkdir(parents=True, exist_ok=False)
    (cazzo / "refs" / "tags").mkdir(parents=True, exist_ok=False)
    (cazzo / "logs").mkdir(parents=True, exist_ok=False)
    (cazzo / "locks").mkdir(parents=True, exist_ok=False)
    (cazzo / "temporary").mkdir(parents=True, exist_ok=False)
    config = {
        "format_version": 2,
        "repository_id": repo_id,
        "repository_name": repo_name,
        "default_branch": default_branch,
        "hash_algorithm": "sha256",
        "compression": "none",
    }
    _atomic_write_bytes(cazzo / "config.json", (json.dumps(config, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    _atomic_write_bytes(cazzo / "format", b"2\n")
    head = {"workspace": "default", "ref": f"refs/branches/{default_branch}", "snapshot": None, "detached": False}
    _atomic_write_bytes(cazzo / "HEAD", (json.dumps(head, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    _atomic_write_bytes(cazzo / "refs" / "branches" / default_branch, b"")


def _cazzo_dir(storage_dir: Path) -> Path:
    return storage_dir / ".cazzo"


def list_branches(storage_dir: Path) -> list[dict[str, Any]]:
    bdir = _cazzo_dir(storage_dir) / "refs" / "branches"
    out = []
    if bdir.exists():
        for p in sorted(bdir.iterdir()):
            if p.is_file():
                out.append({"name": p.name, "snapshot": p.read_text(encoding="utf-8").strip() or None})
    return out


def list_tags(storage_dir: Path) -> list[dict[str, Any]]:
    tdir = _cazzo_dir(storage_dir) / "refs" / "tags"
    out = []
    if tdir.exists():
        for p in sorted(tdir.iterdir()):
            if p.is_file():
                raw = p.read_text(encoding="utf-8").strip()
                snap = raw
                tag_type = "lightweight"
                try:
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        snap = data.get("snapshot")
                        tag_type = data.get("type", "annotated")
                except Exception:
                    pass
                out.append({"name": p.name, "snapshot": snap or None, "type": tag_type})
    return out


def get_refs(storage_dir: Path) -> dict[str, Any]:
    cazzo = _cazzo_dir(storage_dir)
    head = None
    head_path = cazzo / "HEAD"
    if head_path.exists():
        try:
            head = json.loads(head_path.read_text(encoding="utf-8"))
        except Exception:
            head = None
    return {"head": head, "branches": list_branches(storage_dir), "tags": list_tags(storage_dir)}
