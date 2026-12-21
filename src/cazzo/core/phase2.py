from __future__ import annotations

import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Any

from cazzo.core.engine import (
    FileEntry,
    _append_op,
    _cleanup_empty_dirs,
    _copy_file_or_symlink,
    _create_symlink,
    _ensure_within_root,
    _entries_equal,
    _is_probably_text,
    _materialize_files,
    _read_json_raw,
    _safe_rel_path,
    _write_file_atomic,
    build_tree_from_files,
    compute_status,
    create_snapshot,
    flatten_tree,
    get_head_snapshot_id,
    scan_working_files,
)
from cazzo.core.errors import CazzoError
from cazzo.core.objects import hash_bytes, read_blob, write_blob, write_json_object
from cazzo.storage.repository import (
    Repository,
    atomic_write_json,
    atomic_write_text,
    get_head_state,
    now_iso,
    read_snapshot,
    repo_lock,
    resolve_snapshot_ref,
    set_branch_snapshot,
    set_head_state,
    write_snapshot,
)


def _validate_name(kind: str, name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise CazzoError(f"Nome de {kind} inválido.")
    if "/" in name or "\\" in name or name in {".", ".."} or " " in name.strip() is False:
        raise CazzoError(f"Nome de {kind} inválido: {name}")
    if any(c in name for c in "<>:\"|?*") or name.startswith("-"):
        raise CazzoError(f"Nome de {kind} inválido: {name}")
    return name


# ---------------- Branches ----------------

def list_branches(repo: Repository) -> dict[str, Any]:
    branches = []
    if repo.branches_dir.exists():
        for p in sorted(repo.branches_dir.iterdir(), key=lambda x: x.name.lower()):
            if p.is_file():
                snap = p.read_text(encoding="utf-8").strip() or None
                branches.append({"name": p.name, "snapshot": snap})
    state = get_head_state(repo)
    return {"current": state.get("branch"), "detached": bool(state.get("detached")), "default": _default_branch(repo), "branches": branches}


def _default_branch(repo: Repository) -> str:
    cfg = json.loads(repo.config_path.read_text(encoding="utf-8"))
    return str(cfg.get("default_branch", "main"))


def create_branch(repo: Repository, name: str, snapshot: str | None = None) -> dict[str, Any]:
    with repo_lock(repo):
        name = _validate_name("branch", name)
        path = repo.branches_dir / name
        if path.exists():
            raise CazzoError(f"Branch '{name}' já existe.")
        if snapshot is None:
            snapshot = get_head_snapshot_id(repo)
        else:
            snapshot = resolve_snapshot_ref(repo, snapshot)
            if not snapshot:
                raise CazzoError("Snapshot não encontrado para a branch.")
        set_branch_snapshot(repo, name, snapshot)
        _append_op(repo, {"action": "branch_create", "branch": name, "snapshot": snapshot})
        return {"name": name, "snapshot": snapshot}


def delete_branch(repo: Repository, name: str, force: bool = False) -> dict[str, Any]:
    with repo_lock(repo):
        name = _validate_name("branch", name)
        path = repo.branches_dir / name
        if not path.exists():
            raise CazzoError(f"Branch '{name}' não existe.")
        state = get_head_state(repo)
        if not state.get("detached") and state.get("branch") == name:
            raise CazzoError("Não é possível excluir a branch atualmente selecionada.")
        default = _default_branch(repo)
        if name == default and not force:
            raise CazzoError("Não é possível excluir a branch padrão sem autorização explícita (--force).")
        # ensure ref is valid file (if points to missing snapshot, allow delete but it was already checked by user intent)
        path.unlink()
        _append_op(repo, {"action": "branch_delete", "branch": name})
        return {"deleted": name}


def rename_branch(repo: Repository, old: str, new: str) -> dict[str, Any]:
    with repo_lock(repo):
        old = _validate_name("branch", old)
        new = _validate_name("branch", new)
        old_path = repo.branches_dir / old
        new_path = repo.branches_dir / new
        if not old_path.exists():
            raise CazzoError(f"Branch '{old}' não existe.")
        if new_path.exists():
            raise CazzoError(f"Branch '{new}' já existe.")
        snap = old_path.read_text(encoding="utf-8")
        atomic_write_text(new_path, snap)
        old_path.unlink()
        state = get_head_state(repo)
        if not state.get("detached") and state.get("branch") == old:
            set_head_state(repo, branch=new, snapshot=snap.strip() or None, detached=False)
        cfg = json.loads(repo.config_path.read_text(encoding="utf-8"))
        if cfg.get("default_branch") == old:
            cfg["default_branch"] = new
            atomic_write_json(repo.config_path, cfg)
        _append_op(repo, {"action": "branch_rename", "old": old, "new": new})
        return {"old": old, "new": new}


def show_branch(repo: Repository, name: str) -> dict[str, Any]:
    name = _validate_name("branch", name)
    path = repo.branches_dir / name
    if not path.exists():
        raise CazzoError(f"Branch '{name}' não existe.")
    snap = path.read_text(encoding="utf-8").strip() or None
    state = get_head_state(repo)
    return {"name": name, "snapshot": snap, "current": (not state.get("detached") and state.get("branch") == name), "default": _default_branch(repo) == name}


# ---------------- Tags ----------------

def _tag_path(repo: Repository, name: str) -> Path:
    name = _validate_name("tag", name)
    return repo.tags_dir / name


def list_tags(repo: Repository) -> list[dict[str, Any]]:
    tags = []
    if repo.tags_dir.exists():
        for p in sorted(repo.tags_dir.iterdir(), key=lambda x: x.name.lower()):
            if p.is_file():
                tags.append(_read_tag_file(repo, p.name))
    return tags


def _read_tag_file(repo: Repository, name: str) -> dict[str, Any]:
    path = repo.tags_dir / name
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return {"name": name, "snapshot": None, "type": "invalid"}
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and data.get("type") == "annotated-tag":
            return {
                "name": name,
                "snapshot": data.get("snapshot"),
                "type": "annotated",
                "message": data.get("message"),
                "author": data.get("author"),
                "created_at": data.get("created_at"),
                "metadata": data.get("metadata", {}),
            }
        if isinstance(data, dict) and "snapshot" in data:
            return {"name": name, "snapshot": data.get("snapshot"), "type": "annotated", **{k:v for k,v in data.items() if k not in {"snapshot","type"}}}
    except Exception:
        pass
    return {"name": name, "snapshot": raw, "type": "lightweight"}


def create_tag(repo: Repository, name: str, snapshot: str, annotated: bool = False, message: str | None = None, author: str | None = None, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    with repo_lock(repo):
        path = _tag_path(repo, name)
        if path.exists():
            raise CazzoError(f"Tag '{name}' já existe.")
        resolved = resolve_snapshot_ref(repo, snapshot)
        if not resolved:
            raise CazzoError(f"Snapshot não encontrado: {snapshot}")
        # validate snapshot exists
        read_snapshot(repo, resolved)
        if annotated:
            obj = {
                "type": "annotated-tag",
                "name": name,
                "snapshot": resolved,
                "message": message or "",
                "author": author or os.environ.get("CAZZO_AUTHOR") or os.environ.get("USERNAME") or os.environ.get("USER") or "unknown",
                "created_at": now_iso(),
                "metadata": metadata or {},
            }
            atomic_write_json(path, obj)
        else:
            atomic_write_text(path, resolved + "\n")
        _append_op(repo, {"action": "tag_create", "tag": name, "snapshot": resolved, "annotated": annotated})
        return _read_tag_file(repo, name)


def show_tag(repo: Repository, name: str) -> dict[str, Any]:
    path = _tag_path(repo, name)
    if not path.exists():
        raise CazzoError(f"Tag '{name}' não existe.")
    return _read_tag_file(repo, name)


def delete_tag(repo: Repository, name: str) -> dict[str, Any]:
    with repo_lock(repo):
        path = _tag_path(repo, name)
        if not path.exists():
            raise CazzoError(f"Tag '{name}' não existe.")
        path.unlink()
        _append_op(repo, {"action": "tag_delete", "tag": name})
        return {"deleted": name}


# ---------------- Shelves ----------------

def _shelf_path(repo: Repository, shelf_id: str) -> Path:
    return repo.shelves_dir / f"{shelf_id}.json"


def _load_shelf(repo: Repository, shelf_id: str) -> dict[str, Any]:
    # allow prefix match
    matches = []
    if repo.shelves_dir.exists():
        for p in repo.shelves_dir.glob("*.json"):
            sid = p.stem
            if sid == shelf_id or sid.startswith(shelf_id):
                matches.append(p)
    matches = sorted(set(matches), key=lambda x: x.name)
    if not matches:
        raise CazzoError(f"Shelf não encontrada: {shelf_id}")
    if len(matches) > 1:
        raise CazzoError(f"ID de shelf ambíguo: {shelf_id}")
    return json.loads(matches[0].read_text(encoding="utf-8"))


def list_shelves(repo: Repository) -> list[dict[str, Any]]:
    items = []
    if repo.shelves_dir.exists():
        for p in sorted(repo.shelves_dir.glob("*.json")):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                items.append({"id": data.get("id", p.stem), "description": data.get("description"), "author": data.get("author"), "created_at": data.get("created_at"), "base_snapshot": data.get("base_snapshot"), "changes": len(data.get("changes", []))})
            except Exception:
                items.append({"id": p.stem, "invalid": True})
    return items


def show_shelf(repo: Repository, shelf_id: str) -> dict[str, Any]:
    return _load_shelf(repo, shelf_id)


def shelf_save(repo: Repository, description: str, author: str | None = None) -> dict[str, Any]:
    with repo_lock(repo):
        description = (description or "").strip()
        if not description:
            raise CazzoError("Descrição da shelf não pode ser vazia.")
        status = compute_status(repo)
        if not (status["added"] or status["modified"] or status["removed"]):
            raise CazzoError("Não há alterações pendentes para salvar na shelf.")
        base = get_head_snapshot_id(repo)
        base_files = {}
        if base:
            base_files = flatten_tree(repo, read_snapshot(repo, base).get("tree"))
        current_files = scan_working_files(repo, write_objects=True)

        changes = []
        for path in status["added"]:
            e = current_files[path]
            changes.append(_shelf_change_from_entry(path, "add", e))
        for path in status["modified"]:
            e = current_files[path]
            changes.append({**_shelf_change_from_entry(path, "modify", e), "base": _shelf_base(base_files.get(path))})
        for path in status["removed"]:
            b = base_files[path]
            changes.append({"action": "remove", "path": path, "base": _shelf_base(b)})

        shelf_id = uuid.uuid4().hex[:12]
        obj = {
            "id": shelf_id,
            "type": "shelf",
            "description": description,
            "author": author or os.environ.get("CAZZO_AUTHOR") or os.environ.get("USERNAME") or os.environ.get("USER") or "unknown",
            "created_at": now_iso(),
            "base_snapshot": base,
            "changes": changes,
        }
        repo.shelves_dir.mkdir(parents=True, exist_ok=True)
        atomic_write_json(_shelf_path(repo, shelf_id), obj)
        # clear pending changes by restoring base state
        _materialize_files(repo, base_files)
        from cazzo.core.engine import _write_index_state
        _write_index_state(repo, base_files, base)
        _append_op(repo, {"action": "shelf_save", "shelf": shelf_id, "description": description})
        return obj


def _shelf_change_from_entry(path: str, action: str, e: FileEntry) -> dict[str, Any]:
    d = {"action": action, "path": path, "oid": e.oid, "size": e.size, "kind": e.kind}
    if e.mode is not None:
        d["mode"] = e.mode
    if e.target is not None:
        d["target"] = e.target
    return d


def _shelf_base(e: FileEntry | None) -> dict[str, Any] | None:
    if e is None:
        return None
    d = {"oid": e.oid, "size": e.size, "kind": e.kind}
    if e.mode is not None:
        d["mode"] = e.mode
    if e.target is not None:
        d["target"] = e.target
    return d


def shelf_apply(repo: Repository, shelf_id: str, pop: bool = False) -> dict[str, Any]:
    with repo_lock(repo):
        shelf = _load_shelf(repo, shelf_id)
        base_snapshot = shelf.get("base_snapshot")
        base_files = {}
        if base_snapshot:
            try:
                base_files = flatten_tree(repo, read_snapshot(repo, base_snapshot).get("tree"))
            except Exception:
                base_files = {}
        current_files = scan_working_files(repo, write_objects=True)
        conflicts = []
        for ch in shelf.get("changes", []):
            path = ch["path"]
            action = ch["action"]
            cur = current_files.get(path)
            base = base_files.get(path)
            if action == "remove":
                # ok if current matches base, or already gone
                if cur is None:
                    continue
                if base and _entries_equal(cur, base):
                    continue
                # if current already removed-equivalent? no
                conflicts.append(path)
            else:
                target = FileEntry(path=path, oid=ch["oid"], size=int(ch.get("size",0)), kind=ch.get("kind","file"), mode=ch.get("mode"), target=ch.get("target"))
                if cur is None:
                    continue
                if base and _entries_equal(cur, base):
                    continue
                if _entries_equal(cur, target):
                    continue
                conflicts.append(path)
        if conflicts:
            raise CazzoError("Conflitos ao aplicar shelf: " + ", ".join(conflicts[:10]))

        # checkpoint before apply
        status_now = compute_status(repo)
        if status_now["added"] or status_now["modified"] or status_now["removed"]:
            from cazzo.core.engine import _snapshot_checkpoint
            _snapshot_checkpoint(repo, f"antes de shelf apply {shelf.get('id')}")

        # apply
        for ch in shelf.get("changes", []):
            path = _safe_rel_path(ch["path"])
            abs_path = repo.root / Path(*path.split("/"))
            _ensure_within_root(repo.root, abs_path)
            action = ch["action"]
            if action == "remove":
                if abs_path.exists() or abs_path.is_symlink():
                    if abs_path.is_dir() and not abs_path.is_symlink():
                        shutil.rmtree(abs_path)
                    else:
                        abs_path.unlink()
                    _cleanup_empty_dirs(repo.root, abs_path.parent)
            else:
                abs_path.parent.mkdir(parents=True, exist_ok=True)
                if abs_path.exists() or abs_path.is_symlink():
                    if abs_path.is_dir() and not abs_path.is_symlink():
                        shutil.rmtree(abs_path)
                    else:
                        abs_path.unlink()
                data = read_blob(repo.objects_dir, ch["oid"])
                if ch.get("kind") == "symlink":
                    target = ch.get("target") if ch.get("target") is not None else data.decode("utf-8", errors="replace")
                    _create_symlink(abs_path, target)
                else:
                    _write_file_atomic(abs_path, data, mode=ch.get("mode"))
        # update index not strictly necessary; status scans
        _append_op(repo, {"action": "shelf_apply", "shelf": shelf.get("id"), "pop": pop})
        if pop:
            sp = _shelf_path(repo, shelf["id"])
            if sp.exists():
                sp.unlink()
        return {"applied": shelf.get("id"), "popped": pop}


def shelf_delete(repo: Repository, shelf_id: str) -> dict[str, Any]:
    with repo_lock(repo):
        shelf = _load_shelf(repo, shelf_id)
        sp = _shelf_path(repo, shelf["id"])
        if sp.exists():
            sp.unlink()
        _append_op(repo, {"action": "shelf_delete", "shelf": shelf.get("id")})
        return {"deleted": shelf.get("id")}


# ---------------- Merge ----------------

def _load_snapshot_parents(repo: Repository, snap_id: str) -> list[str]:
    snap = read_snapshot(repo, snap_id)
    return [p for p in (snap.get("parents") or []) if isinstance(p, str)]


def _ancestors(repo: Repository, start: str) -> dict[str, int]:
    # distance map
    dist: dict[str, int] = {}
    q = [(start, 0)]
    while q:
        cur, d = q.pop(0)
        if cur in dist:
            continue
        dist[cur] = d
        for p in _load_snapshot_parents(repo, cur):
            if p not in dist:
                q.append((p, d + 1))
    return dist


def find_common_ancestor(repo: Repository, a: str, b: str) -> str | None:
    if a == b:
        return a
    anc_a = _ancestors(repo, a)
    # BFS from b to find first in anc_a with minimal distance sum
    best = None
    best_score = None
    q = [(b, 0)]
    seen = set()
    while q:
        cur, d = q.pop(0)
        if cur in seen:
            continue
        seen.add(cur)
        if cur in anc_a:
            score = d + anc_a[cur]
            if best_score is None or score < best_score:
                best = cur
                best_score = score
            # don't return immediately; but good enough to keep searching shallowly
        for p in _load_snapshot_parents(repo, cur):
            if p not in seen:
                q.append((p, d + 1))
    return best


def _merge_state(repo: Repository) -> dict[str, Any] | None:
    p = repo.merge_state_path
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def _save_merge_state(repo: Repository, state: dict[str, Any] | None) -> None:
    p = repo.merge_state_path
    p.parent.mkdir(parents=True, exist_ok=True)
    if state is None:
        if p.exists():
            p.unlink()
        return
    atomic_write_json(p, state)


def merge_status(repo: Repository) -> dict[str, Any]:
    st = _merge_state(repo)
    if not st:
        return {"in_progress": False}
    return {"in_progress": True, **st}


def merge_abort(repo: Repository) -> dict[str, Any]:
    with repo_lock(repo):
        st = _merge_state(repo)
        if not st:
            raise CazzoError("Não há merge em andamento.")
        # restore pre-merge snapshot
        pre = st.get("pre_merge_snapshot")
        if pre:
            from cazzo.core.engine import restore_snapshot
            restore_snapshot(repo, pre, force=True)
            # restore_snapshot detaches HEAD; we need to return to original attached branch
            target_branch = st.get("target_branch")
            if target_branch:
                # set head attached to target branch and its original snapshot
                set_head_state(repo, branch=target_branch, snapshot=st.get("target_snapshot"), detached=False)
        else:
            # no pre snapshot; just clear merge files best effort
            pass
        _save_merge_state(repo, None)
        _append_op(repo, {"action": "merge_abort"})
        return {"aborted": True}


def _file_content_for_merge(repo: Repository, entry: FileEntry | None) -> bytes | None:
    if entry is None:
        return None
    return read_blob(repo.objects_dir, entry.oid)


def _three_way_merge_text(base: str, ours: str, theirs: str) -> tuple[str | None, bool]:
    # returns (merged_text, had_conflict)
    base_lines = base.splitlines()
    ours_lines = ours.splitlines()
    theirs_lines = theirs.splitlines()
    if ours_lines == theirs_lines:
        return "\n".join(ours_lines) + ("\n" if ours.endswith("\n") or theirs.endswith("\n") else ""), False
    if base_lines == ours_lines:
        return theirs, False
    if base_lines == theirs_lines:
        return ours, False
    # simple line-based merge using difflib
    import difflib
    m_o = difflib.SequenceMatcher(None, base_lines, ours_lines)
    m_t = difflib.SequenceMatcher(None, base_lines, theirs_lines)
    # build op lists
    o_ops = m_o.get_opcodes()
    t_ops = m_t.get_opcodes()
    # fallback to conflict block if complex; do a safer region merge
    # apply non-overlapping changes by chunks
    result = []
    i = 0
    # Build change maps over base ranges
    def changes(ops):
        ch = []
        for tag, a1,a2,b1,b2 in ops:
            if tag != 'equal':
                ch.append((a1,a2,b1,b2,tag))
        return ch
    o_ch = changes(o_ops)
    t_ch = changes(t_ops)
    oi = ti = 0
    conflict = False
    while i < len(base_lines) or oi < len(o_ch) or ti < len(t_ch):
        o = o_ch[oi] if oi < len(o_ch) else None
        t = t_ch[ti] if ti < len(t_ch) else None
        # next change start
        next_o = o[0] if o else len(base_lines)+1
        next_t = t[0] if t else len(base_lines)+1
        next_i = min(next_o, next_t)
        if next_i > i:
            end = min(next_i, len(base_lines))
            result.extend(base_lines[i:end])
            i = end
            continue
        # handle changes starting at/around i
        # if only one side changes at this position
        if o and o[0] == i and (not t or t[0] > o[1]-1):
            # check overlap
            if t and t[0] < o[1]:
                # overlap
                conflict = True
                result.append('<<<<<<< OURS')
                result.extend(ours_lines[o[2]:o[3]])
                result.append('=======')
                result.extend(theirs_lines[t[2]:t[3]])
                result.append('>>>>>>> THEIRS')
                i = max(o[1], t[1])
                oi += 1; ti += 1
                continue
            # apply ours
            result.extend(ours_lines[o[2]:o[3]])
            i = o[1]; oi += 1
            continue
        if t and t[0] == i and (not o or o[0] > t[1]-1):
            if o and o[0] < t[1]:
                conflict = True
                result.append('<<<<<<< OURS')
                result.extend(ours_lines[o[2]:o[3]])
                result.append('=======')
                result.extend(theirs_lines[t[2]:t[3]])
                result.append('>>>>>>> THEIRS')
                i = max(o[1], t[1]); oi += 1; ti += 1
                continue
            result.extend(theirs_lines[t[2]:t[3]])
            i = t[1]; ti += 1
            continue
        if o and t and o[0] == i and t[0] == i:
            o_rep = ours_lines[o[2]:o[3]]
            t_rep = theirs_lines[t[2]:t[3]]
            if o_rep == t_rep:
                result.extend(o_rep)
            else:
                conflict = True
                result.append('<<<<<<< OURS')
                result.extend(o_rep)
                result.append('=======')
                result.extend(t_rep)
                result.append('>>>>>>> THEIRS')
            i = max(o[1], t[1]); oi += 1; ti += 1
            continue
        # safety
        if i < len(base_lines):
            result.append(base_lines[i]); i += 1
        else:
            break
    text = "\n".join(result)
    if base.endswith("\n") or ours.endswith("\n") or theirs.endswith("\n"):
        text += "\n"
    return text, conflict


def _write_merge_conflict_file(repo: Repository, path: str, ours: FileEntry | None, theirs: FileEntry | None, base: FileEntry | None, *, preserve_existing_markers: bool = False) -> None:
    abs_path = repo.root / Path(*path.split('/'))
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    ours_bytes = _file_content_for_merge(repo, ours) if ours else None
    theirs_bytes = _file_content_for_merge(repo, theirs) if theirs else None
    base_bytes = _file_content_for_merge(repo, base) if base else None

    # binary or symlink conflict: keep ours in working file if exists else theirs, and store versions
    is_text = True
    for b in (ours_bytes, theirs_bytes, base_bytes):
        if b is not None and not _is_probably_text(b):
            is_text = False
    if (ours and ours.kind == 'symlink') or (theirs and theirs.kind == 'symlink') or (base and base.kind == 'symlink'):
        is_text = False

    merge_dir = repo.cazzo_dir / 'merge' / 'conflicts' / path.replace('/', '__')
    merge_dir.mkdir(parents=True, exist_ok=True)
    if base_bytes is not None:
        (merge_dir / 'base').write_bytes(base_bytes)
    if ours_bytes is not None:
        (merge_dir / 'ours').write_bytes(ours_bytes)
    if theirs_bytes is not None:
        (merge_dir / 'theirs').write_bytes(theirs_bytes)
    meta = {"path": path, "base": _shelf_base(base), "ours": _shelf_base(ours), "theirs": _shelf_base(theirs), "binary": not is_text}
    atomic_write_json(merge_dir / 'meta.json', meta)

    # If a line-level merge already wrote markers, preserve them.
    if preserve_existing_markers and abs_path.exists() and abs_path.is_file():
        try:
            existing = abs_path.read_text(encoding='utf-8', errors='replace')
            if '<<<<<<< OURS' in existing and '>>>>>>> THEIRS' in existing:
                return
        except Exception:
            pass

    if not is_text:
        # place ours version if present, else theirs, else remove; but keep conflict state
        if abs_path.exists() or abs_path.is_symlink():
            if abs_path.is_dir() and not abs_path.is_symlink():
                shutil.rmtree(abs_path)
            else:
                abs_path.unlink()
        if ours_bytes is not None:
            if ours and ours.kind == 'symlink':
                _create_symlink(abs_path, ours.target or ours_bytes.decode('utf-8', errors='replace'))
            else:
                _write_file_atomic(abs_path, ours_bytes, mode=ours.mode if ours else None)
        elif theirs_bytes is not None:
            if theirs and theirs.kind == 'symlink':
                _create_symlink(abs_path, theirs.target or theirs_bytes.decode('utf-8', errors='replace'))
            else:
                _write_file_atomic(abs_path, theirs_bytes, mode=theirs.mode if theirs else None)
        return

    # text conflict markers (fallback)
    def txt(b):
        return (b or b'').decode('utf-8', errors='replace')
    ours_text = txt(ours_bytes).splitlines()
    theirs_text = txt(theirs_bytes).splitlines()
    content = []
    content.append('<<<<<<< OURS\n')
    content.extend([l + '\n' for l in ours_text])
    content.append('=======\n')
    content.extend([l + '\n' for l in theirs_text])
    content.append('>>>>>>> THEIRS\n')
    abs_path.write_text(''.join(content), encoding='utf-8')


def start_merge(repo: Repository, source: str, *, no_commit: bool = False, message: str | None = None) -> dict[str, Any]:
    with repo_lock(repo):
        if _merge_state(repo):
            raise CazzoError("Já existe um merge em andamento. Resolva, continue ou aborte.")
        state = get_head_state(repo)
        if state.get("detached") or not state.get("branch"):
            raise CazzoError("Merge requer HEAD attached a uma branch de destino.")
        target_branch = str(state["branch"])
        target_snapshot = get_head_snapshot_id(repo)
        if not target_snapshot:
            raise CazzoError("Branch de destino não possui snapshot.")
        source_snapshot = resolve_snapshot_ref(repo, source)
        if not source_snapshot:
            # maybe branch name
            bp = repo.branches_dir / source
            if bp.exists():
                source_snapshot = bp.read_text(encoding='utf-8').strip() or None
        if not source_snapshot:
            raise CazzoError(f"Origem de merge não encontrada: {source}")
        if source_snapshot == target_snapshot:
            return {"noop": True, "message": "Nada para mesclar."}

        status_now = compute_status(repo)
        if status_now["added"] or status_now["modified"] or status_now["removed"] or status_now.get("has_staged"):
            raise CazzoError("Existem alterações pendentes. Faça snapshot/commit ou restaure antes do merge.")

        # fast-forward / already up to date
        base_snapshot = find_common_ancestor(repo, target_snapshot, source_snapshot)
        if base_snapshot == target_snapshot:
            source_files = flatten_tree(repo, read_snapshot(repo, source_snapshot).get('tree'))
            _materialize_files(repo, source_files)
            set_branch_snapshot(repo, target_branch, source_snapshot)
            set_head_state(repo, branch=target_branch, snapshot=source_snapshot, detached=False)
            from cazzo.core.engine import _write_index_state, clear_staged
            _write_index_state(repo, source_files, source_snapshot)
            clear_staged(repo, source_snapshot)
            _append_op(repo, {"action": "merge_fast_forward", "source": source, "source_snapshot": source_snapshot, "target": target_branch, "target_snapshot": target_snapshot})
            return {"merged": True, "fast_forward": True, "snapshot": source_snapshot, "parents": [target_snapshot], "conflicts": []}
        if base_snapshot == source_snapshot:
            return {"noop": True, "message": "Já está atualizado (already up to date)."}
        base_snapshot = find_common_ancestor(repo, target_snapshot, source_snapshot)
        base_files = flatten_tree(repo, read_snapshot(repo, base_snapshot).get("tree")) if base_snapshot else {}
        ours_files = flatten_tree(repo, read_snapshot(repo, target_snapshot).get("tree"))
        theirs_files = flatten_tree(repo, read_snapshot(repo, source_snapshot).get("tree"))

        all_paths = sorted(set(base_files) | set(ours_files) | set(theirs_files))
        result: dict[str, FileEntry] = {}
        conflicts: list[str] = []
        merged_auto: list[str] = []

        for path in all_paths:
            b = base_files.get(path)
            o = ours_files.get(path)
            th = theirs_files.get(path)
            if _entry_eq_opt(o, th):
                if o is not None:
                    result[path] = o
                continue
            if _entry_eq_opt(b, o):
                # only theirs changed (including delete)
                if th is not None:
                    result[path] = th
                    merged_auto.append(path)
                else:
                    merged_auto.append(path)  # deleted by theirs
                continue
            if _entry_eq_opt(b, th):
                # only ours changed
                if o is not None:
                    result[path] = o
                    merged_auto.append(path)
                else:
                    merged_auto.append(path)
                continue
            # both changed differently: try line-level merge for text files
            if o and th and o.kind == 'file' and th.kind == 'file':
                o_bytes = read_blob(repo.objects_dir, o.oid)
                t_bytes = read_blob(repo.objects_dir, th.oid)
                b_bytes = read_blob(repo.objects_dir, b.oid) if b and b.kind == 'file' else b''
                if _is_probably_text(o_bytes) and _is_probably_text(t_bytes) and (b is None or b.kind != 'file' or _is_probably_text(b_bytes)):
                    o_text = o_bytes.decode('utf-8', errors='replace')
                    t_text = t_bytes.decode('utf-8', errors='replace')
                    b_text = b_bytes.decode('utf-8', errors='replace') if b else ''
                    merged_text, had_conflict = _three_way_merge_text(b_text, o_text, t_text)
                    if not had_conflict and merged_text is not None:
                        data = merged_text.encode('utf-8')
                        oid = write_blob(repo.objects_dir, data)
                        result[path] = FileEntry(path=path, oid=oid, size=len(data), kind='file', mode=o.mode or th.mode)
                        merged_auto.append(path)
                        continue
                    # conflict: write merged text with markers into working tree later
                    # store special conflict by writing merged content now
                    if merged_text is not None:
                        # write merged conflict markers directly
                        abs_path = repo.root / Path(*path.split('/'))
                        abs_path.parent.mkdir(parents=True, exist_ok=True)
                        abs_path.write_text(merged_text, encoding='utf-8')
                        conflicts.append(path)
                        # still save meta via _write_merge_conflict_file but avoid overwriting markers
                        # we'll handle below
                        continue
            # conflict (binary/symlink/delete-modify/etc)
            conflicts.append(path)

        # materialize merged non-conflict result
        _materialize_files(repo, result)
        # write conflict files / metadata
        for path in conflicts:
            _write_merge_conflict_file(repo, path, ours_files.get(path), theirs_files.get(path), base_files.get(path), preserve_existing_markers=True)

        merge_state = {
            "in_progress": True,
            "source": source,
            "source_snapshot": source_snapshot,
            "target_branch": target_branch,
            "target_snapshot": target_snapshot,
            "base_snapshot": base_snapshot,
            "conflicts": conflicts,
            "resolved": [],
            "pre_merge_snapshot": target_snapshot,
            "no_commit": bool(no_commit),
            "message": (message or None),
        }
        _save_merge_state(repo, merge_state)
        _append_op(repo, {"action": "merge_start", "source": source, "source_snapshot": source_snapshot, "target": target_branch, "conflicts": conflicts})

        if not conflicts:
            if no_commit:
                # leave merged result in working tree/index, no commit
                from cazzo.core.engine import _write_index_state
                files2 = scan_working_files(repo, write_objects=True)
                _write_index_state(repo, files2, target_snapshot)
                _save_merge_state(repo, None)
                _append_op(repo, {"action": "merge_no_commit", "source": source_snapshot, "target": target_snapshot})
                return {"merged": False, "no_commit": True, "conflicts": [], "staged": True, "base_snapshot": base_snapshot, "source_snapshot": source_snapshot, "target_snapshot": target_snapshot}
            # complete immediately (inline to avoid re-lock)
            files2 = scan_working_files(repo, write_objects=True)
            tree_id2 = build_tree_from_files(repo, files2)
            snap = {
                "type": "snapshot",
                "version": 1,
                "kind": "merge",
                "tree": tree_id2,
                "parents": [target_snapshot, source_snapshot],
                "author": os.environ.get("CAZZO_AUTHOR") or os.environ.get("USERNAME") or os.environ.get("USER") or "unknown",
                "created_at": now_iso(),
                "message": (message or f"Merge {source} into {target_branch}"),
                "merge": {"source": source, "source_snapshot": source_snapshot, "target_branch": target_branch, "target_snapshot": target_snapshot, "base_snapshot": base_snapshot},
            }
            snap_id = write_snapshot(repo, snap)
            set_branch_snapshot(repo, target_branch, snap_id)
            set_head_state(repo, branch=target_branch, snapshot=snap_id, detached=False)
            from cazzo.core.engine import _write_index_state, clear_staged
            _write_index_state(repo, files2, snap_id)
            clear_staged(repo, snap_id)
            _save_merge_state(repo, None)
            mdir = repo.cazzo_dir / 'merge' / 'conflicts'
            if mdir.exists():
                shutil.rmtree(mdir, ignore_errors=True)
            _append_op(repo, {"action": "merge_complete", "snapshot": snap_id, "source": source_snapshot, "target": target_snapshot})
            return {"merged": True, "snapshot": snap_id, "parents": [target_snapshot, source_snapshot], "conflicts": []}
        return {"merged": False, "conflicts": conflicts, "base_snapshot": base_snapshot, "source_snapshot": source_snapshot, "target_snapshot": target_snapshot}


def _entry_eq_opt(a: FileEntry | None, b: FileEntry | None) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return _entries_equal(a, b)


def merge_resolve(repo: Repository, path: str, ours: bool = False, theirs: bool = False, manual: bool = False) -> dict[str, Any]:
    with repo_lock(repo):
        st = _merge_state(repo)
        if not st:
            raise CazzoError("Não há merge em andamento.")
        path = _safe_rel_path(path)
        if path not in st.get("conflicts", []):
            raise CazzoError(f"Arquivo não está em conflito: {path}")
        flags = sum([1 if ours else 0, 1 if theirs else 0, 1 if manual else 0])
        if flags != 1:
            raise CazzoError("Escolha exatamente uma opção: --ours, --theirs ou --manual.")
        conflict_dir = repo.cazzo_dir / 'merge' / 'conflicts' / path.replace('/', '__')
        meta_path = conflict_dir / 'meta.json'
        if not meta_path.exists():
            raise CazzoError(f"Metadados de conflito não encontrados para: {path}")
        meta = json.loads(meta_path.read_text(encoding='utf-8'))
        abs_path = repo.root / Path(*path.split('/'))

        if ours or theirs:
            side = 'ours' if ours else 'theirs'
            info = meta.get(side)
            if abs_path.exists() or abs_path.is_symlink():
                if abs_path.is_dir() and not abs_path.is_symlink():
                    shutil.rmtree(abs_path)
                else:
                    abs_path.unlink()
            if info is not None:
                data = read_blob(repo.objects_dir, info['oid'])
                abs_path.parent.mkdir(parents=True, exist_ok=True)
                if info.get('kind') == 'symlink':
                    target = info.get('target') if info.get('target') is not None else data.decode('utf-8', errors='replace')
                    _create_symlink(abs_path, target)
                else:
                    _write_file_atomic(abs_path, data, mode=info.get('mode'))
            # if side missing, file stays removed
        else:
            # manual: user edited file; just accept current working file state
            if not (abs_path.exists() or abs_path.is_symlink()):
                # manual resolution may mean delete file; accept
                pass

        if path not in st.get("resolved", []):
            st.setdefault("resolved", []).append(path)
        _save_merge_state(repo, st)
        return {"resolved": path, "remaining": [c for c in st.get("conflicts", []) if c not in st.get("resolved", [])]}


def merge_continue(repo: Repository) -> dict[str, Any]:
    with repo_lock(repo):
        st = _merge_state(repo)
        if not st:
            raise CazzoError("Não há merge em andamento.")
        conflicts = st.get("conflicts", [])
        resolved = set(st.get("resolved", []))
        remaining = [c for c in conflicts if c not in resolved]
        if remaining:
            raise CazzoError("Ainda há conflitos não resolvidos: " + ", ".join(remaining[:10]))

        # validate resolved files exist/readable as needed by scanning
        # create merge snapshot with two parents
        files = scan_working_files(repo, write_objects=True)
        tree_id = build_tree_from_files(repo, files)
        target = st["target_snapshot"]
        source = st["source_snapshot"]
        msg = st.get('message') or f"Merge {st.get('source')} into {st.get('target_branch')}"
        snap = {
            "type": "snapshot",
            "version": 1,
            "kind": "merge",
            "tree": tree_id,
            "parents": [target, source],
            "author": os.environ.get("CAZZO_AUTHOR") or os.environ.get("USERNAME") or os.environ.get("USER") or "unknown",
            "created_at": now_iso(),
            "message": msg,
            "merge": {"source": st.get("source"), "source_snapshot": source, "target_branch": st.get("target_branch"), "target_snapshot": target, "base_snapshot": st.get("base_snapshot")},
        }
        snap_id = write_snapshot(repo, snap)
        target_branch = st["target_branch"]
        set_branch_snapshot(repo, target_branch, snap_id)
        set_head_state(repo, branch=target_branch, snapshot=snap_id, detached=False)
        from cazzo.core.engine import _write_index_state, clear_staged
        _write_index_state(repo, files, snap_id)
        clear_staged(repo, snap_id)
        _save_merge_state(repo, None)
        # cleanup merge conflict files
        mdir = repo.cazzo_dir / 'merge' / 'conflicts'
        if mdir.exists():
            shutil.rmtree(mdir, ignore_errors=True)
        _append_op(repo, {"action": "merge_complete", "snapshot": snap_id, "source": source, "target": target})
        return {"merged": True, "snapshot": snap_id, "parents": [target, source]}


# ---------------- Graph log ----------------

def log_graph(repo: Repository, limit: int = 50, ascii_mode: bool = False) -> str:
    # collect snapshots reachable from HEAD and all branch/tag refs
    starts = []
    head = get_head_snapshot_id(repo)
    if head:
        starts.append(head)
    if repo.branches_dir.exists():
        for b in repo.branches_dir.iterdir():
            if b.is_file():
                v = b.read_text(encoding='utf-8').strip()
                if v:
                    starts.append(v)
    # also tags
    tags_map = {}
    for tag in list_tags(repo):
        s = tag.get('snapshot')
        if s:
            tags_map.setdefault(s, []).append(f"tag:{tag['name']}")
    branches_map = {}
    if repo.branches_dir.exists():
        for b in repo.branches_dir.iterdir():
            if b.is_file():
                v = b.read_text(encoding='utf-8').strip()
                if v:
                    branches_map.setdefault(v, []).append(b.name)

    # topo-ish order by walking parents breadth-first from starts
    seen = set()
    order = []
    q = list(starts)
    while q and len(order) < limit:
        cur = q.pop(0)
        if not cur or cur in seen:
            continue
        seen.add(cur)
        try:
            snap = read_snapshot(repo, cur)
        except Exception:
            continue
        order.append((cur, snap))
        for p in (snap.get('parents') or []):
            if isinstance(p, str) and p not in seen:
                q.append(p)

    node = '*' 
    vline = '|' 
    merge_l = '|\\' if ascii_mode else '|\\'
    branch_r = '|/' if ascii_mode else '|/'
    lines = []
    for i, (sid, snap) in enumerate(order):
        labels = []
        labels.extend(branches_map.get(sid, []))
        labels.extend(tags_map.get(sid, []))
        lab = f" ({', '.join(labels)})" if labels else ""
        msg = snap.get('message','')
        short = sid[:7]
        parents = [p for p in (snap.get('parents') or []) if isinstance(p, str)]
        lines.append(f"{node} {short}{lab} {msg}".rstrip())
        if len(parents) > 1:
            lines.append(merge_l)
            # show parent refs briefly
            for pi, p in enumerate(parents):
                prefix = vline if pi == 0 else ' '
                lines.append(f"{prefix} {node} {p[:7]}")
            lines.append(branch_r)
        elif len(parents) == 1:
            # linear; show connector except maybe last
            if i < len(order) - 1:
                lines.append(vline)
    if not lines:
        return "(sem histórico)"
    return "\n".join(lines)


# ---------------- fsck integration for tags/shelves/merge ----------------

def fsck_phase2(repo: Repository) -> dict[str, list[str]]:
    errors = []
    warnings = []
    # tags
    if repo.tags_dir.exists():
        for p in repo.tags_dir.iterdir():
            if not p.is_file():
                continue
            try:
                info = _read_tag_file(repo, p.name)
                snap = info.get('snapshot')
                if not snap:
                    errors.append(f"Tag inválida: {p.name}")
                elif not (repo.objects_dir / 'snapshots' / snap[:2] / snap[2:]).exists():
                    errors.append(f"Tag '{p.name}' aponta para snapshot inexistente: {snap}")
            except Exception as e:
                errors.append(f"Tag inválida: {p.name}: {e}")
    # shelves
    if repo.shelves_dir.exists():
        for p in repo.shelves_dir.glob('*.json'):
            try:
                data = json.loads(p.read_text(encoding='utf-8'))
                for ch in data.get('changes', []):
                    oid = ch.get('oid')
                    if oid and not (repo.objects_dir / 'blobs' / oid[:2] / oid[2:]).exists():
                        errors.append(f"Shelf {data.get('id',p.stem)} referencia blob ausente: {oid}")
            except Exception as e:
                errors.append(f"Shelf inválida: {p.name}: {e}")
    # merge state
    if repo.merge_state_path.exists():
        try:
            st = json.loads(repo.merge_state_path.read_text(encoding='utf-8'))
            for k in ['source_snapshot','target_snapshot']:
                v = st.get(k)
                if v and not (repo.objects_dir / 'snapshots' / v[:2] / v[2:]).exists():
                    errors.append(f"Merge state referencia snapshot ausente: {v}")
            warnings.append("Merge em andamento detectado (.cazzo/merge/state.json)")
        except Exception as e:
            errors.append(f"Estado de merge inválido: {e}")
    return {"errors": errors, "warnings": warnings}


# ---------------- Notes ----------------

def add_note(repo: Repository, snapshot: str, text: str, author: str | None = None) -> dict[str, Any]:
    snap = resolve_snapshot_ref(repo, snapshot)
    if not snap:
        raise CazzoError(f"Snapshot não encontrado: {snapshot}")
    notes_dir = repo.cazzo_dir / 'notes'
    notes_dir.mkdir(parents=True, exist_ok=True)
    note = {"snapshot": snap, "text": text, "author": author or os.environ.get('CAZZO_AUTHOR') or os.environ.get('USERNAME') or 'unknown', "created_at": now_iso()}
    p = notes_dir / f"{snap}.json"
    items = []
    if p.exists():
        try:
            items = json.loads(p.read_text(encoding='utf-8'))
        except Exception:
            items = []
    items.append(note)
    atomic_write_json(p, items)
    return note


def list_notes(repo: Repository, snapshot: str) -> list[dict[str, Any]]:
    snap = resolve_snapshot_ref(repo, snapshot)
    if not snap:
        raise CazzoError(f"Snapshot não encontrado: {snapshot}")
    p = repo.cazzo_dir / 'notes' / f"{snap}.json"
    if not p.exists():
        return []
    return json.loads(p.read_text(encoding='utf-8'))


def delete_note(repo: Repository, snapshot: str, note_id: int) -> dict[str, Any]:
    snap = resolve_snapshot_ref(repo, snapshot)
    if not snap:
        raise CazzoError(f"Snapshot não encontrado: {snapshot}")
    p = repo.cazzo_dir / 'notes' / f"{snap}.json"
    if not p.exists():
        raise CazzoError("Nenhuma nota encontrada.")
    items = json.loads(p.read_text(encoding='utf-8'))
    if note_id < 0 or note_id >= len(items):
        raise CazzoError("ID de nota inválido.")
    removed = items.pop(note_id)
    atomic_write_json(p, items)
    return {"deleted": note_id, "snapshot": snap}
