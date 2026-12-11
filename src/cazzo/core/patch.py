from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

from cazzo.core.engine import (
    _ensure_within_root, _safe_rel_path, _write_file_atomic, _create_symlink,
    diff_maps, get_head_files, get_staged_effective_files, scan_working_files,
    flatten_tree, read_snapshot, compute_status,
)
from cazzo.core.errors import CazzoError
from cazzo.core.objects import hash_bytes, read_blob, write_blob
from cazzo.storage.repository import Repository, now_iso, load_config, repo_lock


def create_patch(repo: Repository, staged: bool = False, output: str | None = None) -> dict[str, Any]:
    base = get_head_files(repo)
    target = get_staged_effective_files(repo) if staged else scan_working_files(repo, write_objects=False)
    changes = diff_maps(base, target)
    # For create, ensure blobs exist in store for payloads (read from working/index/source)
    # We need actual bytes for added/modified.
    blobs: dict[str, str] = {}
    out_changes = []
    for c in changes:
        item = {k: c.get(k) for k in ["path","status","kind","before","after","before_size","after_size"]}
        if c.get('after'):
            # get bytes: from working or from staged object
            try:
                data = read_blob(repo.objects_dir, c['after'])
            except Exception:
                # maybe not written (scan used write_objects False) - read from working file
                abs_path = repo.root / Path(*c['path'].split('/'))
                if abs_path.is_symlink():
                    import os
                    data = os.readlink(abs_path).encode('utf-8')
                else:
                    data = abs_path.read_bytes()
                # ensure stored? not necessary
            # verify hash
            if hash_bytes(data) != c['after']:
                # recompute from source
                pass
            blobs[c['after']] = base64.b64encode(data).decode('ascii')
        out_changes.append(item)
    patch = {
        "format": "cazzo-patch",
        "version": 1,
        "created_at": now_iso(),
        "repository_id": load_config(repo).get("repository_id"),
        "base_snapshot": repo_head_snapshot(repo),
        "staged": staged,
        "changes": out_changes,
        "blobs": blobs,
    }
    patch_bytes = json.dumps(patch, ensure_ascii=False, sort_keys=True, separators=(',',':')).encode('utf-8')
    patch["integrity"] = {"algorithm":"sha256","hash": hash_bytes(patch_bytes), "payload_bytes": len(patch_bytes)}
    if output:
        outp = Path(output)
        if not outp.is_absolute():
            outp = repo.root / outp
        outp.parent.mkdir(parents=True, exist_ok=True)
        outp.write_text(json.dumps(patch, ensure_ascii=False, indent=2) + "\n", encoding='utf-8')
    return patch


def repo_head_snapshot(repo: Repository):
    from cazzo.core.engine import get_head_snapshot_id
    return get_head_snapshot_id(repo)


def inspect_patch(path: str | Path) -> dict[str, Any]:
    patch = _load_patch(path)
    return {
        "format": patch.get("format"),
        "version": patch.get("version"),
        "created_at": patch.get("created_at"),
        "repository_id": patch.get("repository_id"),
        "base_snapshot": patch.get("base_snapshot"),
        "changes": patch.get("changes", []),
        "integrity": patch.get("integrity"),
    }


def verify_patch(path: str | Path) -> dict[str, Any]:
    patch = _load_patch(path)
    errors = []
    if patch.get("format") != "cazzo-patch":
        errors.append("Formato inválido")
    if patch.get("version") != 1:
        errors.append("Versão de patch não suportada")
    for c in patch.get("changes", []):
        p = c.get("path","")
        try:
            _safe_rel_path(p)
        except Exception as e:
            errors.append(str(e))
        if c.get("after"):
            b64 = patch.get("blobs", {}).get(c["after"])
            if b64 is None:
                errors.append(f"Blob ausente no patch: {c['after']}")
            else:
                data = base64.b64decode(b64.encode('ascii'))
                if hash_bytes(data) != c["after"]:
                    errors.append(f"Hash inválido para {p}")
    # integrity of payload (excluding integrity field itself)
    copy = dict(patch)
    integrity = copy.pop("integrity", None)
    if integrity and isinstance(integrity, dict):
        patch_bytes = json.dumps(copy, ensure_ascii=False, sort_keys=True, separators=(',',':')).encode('utf-8')
        if hash_bytes(patch_bytes) != integrity.get("hash"):
            errors.append("Hash de integridade do patch inválido")
    return {"ok": len(errors) == 0, "errors": errors, "changes": len(patch.get("changes", []))}


def apply_patch(repo: Repository, path: str | Path) -> dict[str, Any]:
    with repo_lock(repo):
        patch = _load_patch(path)
        v = verify_patch(path)
        if not v["ok"]:
            raise CazzoError("Patch inválido: " + "; ".join(v["errors"]))
        # conflict check: don't overwrite unrelated local changes
        status = compute_status(repo)
        pending = set(status.get('added',[])) | set(status.get('modified',[])) | set(status.get('removed',[]))
        touched = {c['path'] for c in patch.get('changes', [])}
        conflicts = sorted(pending & touched)
        if conflicts:
            raise CazzoError("Conflitos locais com patch: " + ", ".join(conflicts[:10]))
        for c in patch.get('changes', []):
            p = _safe_rel_path(c['path'])
            abs_path = repo.root / Path(*p.split('/'))
            _ensure_within_root(repo.root, abs_path)
            if c['status'] == 'removed':
                if abs_path.exists() or abs_path.is_symlink():
                    if abs_path.is_dir() and not abs_path.is_symlink():
                        import shutil
                        shutil.rmtree(abs_path)
                    else:
                        abs_path.unlink()
                continue
            abs_path.parent.mkdir(parents=True, exist_ok=True)
            if abs_path.exists() or abs_path.is_symlink():
                if abs_path.is_dir() and not abs_path.is_symlink():
                    import shutil
                    shutil.rmtree(abs_path)
                else:
                    abs_path.unlink()
            data = base64.b64decode(patch['blobs'][c['after']].encode('ascii'))
            if c.get('kind') == 'symlink':
                _create_symlink(abs_path, data.decode('utf-8', errors='replace'))
            else:
                _write_file_atomic(abs_path, data, mode=c.get('mode'))
        return {"applied": True, "changes": len(patch.get('changes', []))}


def _load_patch(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    data = json.loads(p.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise CazzoError("Patch inválido")
    return data
