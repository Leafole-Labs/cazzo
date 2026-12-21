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


def _validate_oid(oid: str) -> str:
    oid = (oid or "").strip().lower()
    if len(oid) < 4 or len(oid) > 128 or any(c not in "0123456789abcdef" for c in oid):
        raise ValueError("invalid object id")
    return oid


def _object_path(objects_dir: Path, kind: str, oid: str) -> Path:
    oid = _validate_oid(oid)
    p = objects_dir / kind / oid[:2] / oid[2:]
    if p.exists():
        return p
    p2 = objects_dir / kind / oid
    return p2


def read_object_json(storage_dir: Path, kind: str, oid: str) -> dict[str, Any] | None:
    cazzo = _cazzo_dir(storage_dir)
    p = _object_path(cazzo / "objects", kind, oid)
    if not p.exists():
        return None
    data = json.loads(p.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        return data
    return {"value": data}


def list_snapshots(storage_dir: Path, limit: int = 100) -> list[dict[str, Any]]:
    base = _cazzo_dir(storage_dir) / "objects" / "snapshots"
    items = []
    if not base.exists():
        return items
    for p in base.rglob('*'):
        if p.is_file():
            name = p.name
            # reconstruct oid from sharded path
            rel = p.relative_to(base)
            parts = rel.parts
            oid = (parts[0] + parts[1]) if len(parts) == 2 else name
            try:
                obj = json.loads(p.read_text(encoding='utf-8'))
            except Exception:
                obj = {}
            items.append({
                'id': oid,
                'message': obj.get('message'),
                'author': obj.get('author'),
                'created_at': obj.get('created_at'),
                'parents': obj.get('parents', []),
                'tree': obj.get('tree'),
            })
    items.sort(key=lambda x: str(x.get('created_at') or ''), reverse=True)
    return items[:max(1,min(int(limit or 100),500))]


def get_snapshot(storage_dir: Path, snapshot_id: str) -> dict[str, Any] | None:
    return read_object_json(storage_dir, 'snapshots', snapshot_id)


def list_objects(storage_dir: Path, limit: int = 200) -> list[dict[str, Any]]:
    out = []
    for kind in ('blobs','trees','snapshots'):
        base = _cazzo_dir(storage_dir) / 'objects' / kind
        if not base.exists():
            continue
        for p in base.rglob('*'):
            if p.is_file():
                rel = p.relative_to(base)
                parts = rel.parts
                oid = (parts[0] + parts[1]) if len(parts) == 2 else p.name
                try:
                    size = p.stat().st_size
                except Exception:
                    size = None
                out.append({'id': oid, 'kind': kind, 'size': size})
                if len(out) >= limit:
                    return out
    return out


def get_object_meta(storage_dir: Path, oid: str) -> dict[str, Any] | None:
    oid = _validate_oid(oid)
    for kind in ('blobs','trees','snapshots'):
        base = _cazzo_dir(storage_dir) / 'objects' / kind
        p = _object_path(base.parent, kind, oid) if False else (_cazzo_dir(storage_dir) / 'objects')
        path = (_cazzo_dir(storage_dir) / 'objects' / kind / oid[:2] / oid[2:])
        if not path.exists():
            path = (_cazzo_dir(storage_dir) / 'objects' / kind / oid)
        if path.exists():
            data = path.read_bytes()
            import hashlib
            actual = hashlib.sha256(data).hexdigest()
            meta = {'id': oid, 'kind': kind, 'size': len(data), 'sha256': actual, 'integrity_ok': actual == oid.lower()}
            if kind in ('trees','snapshots'):
                try:
                    meta['content'] = json.loads(data.decode('utf-8'))
                except Exception:
                    meta['content'] = None
            return meta
    return None


def storage_stats(storage_dir: Path) -> dict[str, Any]:
    cazzo = _cazzo_dir(storage_dir)
    total = 0
    counts = {'blobs':0,'trees':0,'snapshots':0}
    for kind in counts.keys():
        base = cazzo / 'objects' / kind
        if not base.exists():
            continue
        for p in base.rglob('*'):
            if p.is_file():
                counts[kind] += 1
                try:
                    total += p.stat().st_size
                except Exception:
                    pass
    return {'total_bytes': total, 'object_counts': counts, 'total_objects': sum(counts.values())}


def _kind_dir(storage_dir: Path, kind: str) -> Path:
    if kind not in ('blobs', 'trees', 'snapshots', 'metadata'):
        raise ValueError('invalid object kind')
    return _cazzo_dir(storage_dir) / 'objects' / kind


def object_path_for(storage_dir: Path, kind: str, oid: str) -> Path:
    oid = _validate_oid(oid)
    base = _kind_dir(storage_dir, kind)
    p = base / oid[:2] / oid[2:]
    if p.exists():
        return p
    p2 = base / oid
    if p2.exists():
        return p2
    # default to canonical sharded path for new objects
    return p


def has_object(storage_dir: Path, kind: str, oid: str) -> bool:
    return object_path_for(storage_dir, kind, oid).exists()


def read_object_bytes(storage_dir: Path, kind: str, oid: str) -> bytes | None:
    p = object_path_for(storage_dir, kind, oid)
    if not p.exists():
        return None
    return p.read_bytes()


def write_object_bytes(storage_dir: Path, kind: str, oid: str, data: bytes) -> dict[str, Any]:
    oid = _validate_oid(oid)
    actual = _hash_bytes(data)
    if actual != oid:
        raise ValueError(f'object hash mismatch: expected {oid} got {actual}')
    p = object_path_for(storage_dir, kind, oid)
    if p.exists():
        return {'id': oid, 'kind': kind, 'written': False, 'size': len(data)}
    _atomic_write_bytes(p, data)
    return {'id': oid, 'kind': kind, 'written': True, 'size': len(data)}


def list_all_object_ids(storage_dir: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {'blobs': [], 'trees': [], 'snapshots': []}
    for kind in out.keys():
        base = _kind_dir(storage_dir, kind)
        if not base.exists():
            continue
        for p in base.rglob('*'):
            if p.is_file():
                rel = p.relative_to(base)
                parts = rel.parts
                oid = (parts[0] + parts[1]) if len(parts) == 2 else p.name
                out[kind].append(oid)
    for k in out:
        out[k].sort()
    return out


def list_all_object_sizes(storage_dir: Path) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {'blobs': {}, 'trees': {}, 'snapshots': {}}
    for kind in out.keys():
        base = _kind_dir(storage_dir, kind)
        if not base.exists():
            continue
        for p in base.rglob('*'):
            if p.is_file():
                rel = p.relative_to(base)
                parts = rel.parts
                oid = (parts[0] + parts[1]) if len(parts) == 2 else p.name
                try:
                    out[kind][oid] = p.stat().st_size
                except Exception:
                    pass
    return out


def set_branch_ref(storage_dir: Path, branch: str, snapshot_id: str | None) -> None:
    if not branch or '/' in branch.strip() or branch.strip() in ('.', '..'):
        # allow simple names only for CRP v1
        safe = branch.strip()
        if not safe or any(c in safe for c in '\\/:*?"<>|') or safe in ('.','..'):
            raise ValueError('invalid branch name')
        branch = safe
    else:
        branch = branch.strip()
    p = _cazzo_dir(storage_dir) / 'refs' / 'branches' / branch
    _atomic_write_bytes(p, ((snapshot_id or '').strip() + ('\n' if snapshot_id else '')).encode('utf-8'))


def get_branch_ref(storage_dir: Path, branch: str) -> str | None:
    p = _cazzo_dir(storage_dir) / 'refs' / 'branches' / branch
    if not p.exists():
        return None
    v = p.read_text(encoding='utf-8').strip()
    return v or None


def update_branch_ref_atomic(storage_dir: Path, branch: str, *, old: str | None, new: str | None) -> dict[str, Any]:
    current = get_branch_ref(storage_dir, branch)
    if (current or None) != (old or None):
        return {'ok': False, 'error': 'ref_conflict', 'current': current, 'expected': old}
    set_branch_ref(storage_dir, branch, new)
    # also update HEAD if it points to this branch
    head_path = _cazzo_dir(storage_dir) / 'HEAD'
    if head_path.exists():
        try:
            head = json.loads(head_path.read_text(encoding='utf-8'))
        except Exception:
            head = None
        if isinstance(head, dict) and head.get('ref') == f'refs/branches/{branch}':
            head['snapshot'] = new
            head['detached'] = False
            _atomic_write_bytes(head_path, (json.dumps(head, ensure_ascii=False, indent=2) + '\n').encode('utf-8'))
    return {'ok': True, 'branch': branch, 'old': old, 'new': new}


def update_tag_ref_atomic(storage_dir: Path, tag: str, *, old: str | None, new: str | None) -> dict[str, Any]:
    tag = (tag or '').strip()
    if not tag or any(c in tag for c in '\\/:*?"<>|') or tag in ('.', '..'):
        raise RepoError("bad_request", f"Invalid tag name: {tag}")
    ref = _cazzo_dir(storage_dir) / "refs" / "tags" / tag
    ref.parent.mkdir(parents=True, exist_ok=True)
    cur = ref.read_text(encoding='utf-8').strip() if ref.exists() else None
    cur = cur or None
    if (old or None) != (cur or None):
        return {"ok": False, "error": "ref_conflict", "message": "Tag ref conflict", "tag": tag, "current": cur, "expected_old": old}
    # never silently move an existing tag to a different snapshot
    if cur and new and cur != new:
        return {"ok": False, "error": "tag_conflict", "message": "Tag already exists and points to a different snapshot", "tag": tag, "current": cur, "requested": new}
    if new is None:
        if ref.exists():
            ref.unlink()
    else:
        _atomic_write_bytes(ref, (new + "\n").encode('utf-8'))
    return {"ok": True, "tag": tag, "old": old, "new": new}
