from __future__ import annotations

import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cazzo.core.errors import CazzoError
from cazzo.core.index import load_index, save_index, clear_staged
from cazzo.core.ignore import is_ignored, load_ignore_patterns, load_ignore_rules, explain_ignore
from cazzo.core.objects import canonical_json, hash_bytes, read_blob, read_json_object, verify_object_bytes, write_blob, write_json_object
from cazzo.storage.repository import (
    Repository,
    atomic_write_json,
    atomic_write_text,
    current_branch_name,
    debug_log,
    ensure_head_model,
    get_branch_snapshot,
    get_head_state,
    now_iso,
    read_head,
    read_snapshot,
    repo_lock,
    resolve_snapshot_ref,
    set_branch_snapshot,
    set_head_state,
    write_head,
    write_snapshot,
)


@dataclass
class FileEntry:
    path: str  # relative, forward slashes
    oid: str
    size: int
    kind: str = "file"  # file | symlink
    mode: int | None = None
    target: str | None = None  # symlink target


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _safe_rel_path(rel: str) -> str:
    rel = rel.replace("\\", "/").lstrip("/")
    if not rel:
        raise CazzoError("Caminho vazio inválido.")
    parts = rel.split("/")
    if any(p in ("", ".", "..") for p in parts):
        raise CazzoError(f"Caminho inseguro: {rel}")
    # Windows drive/unc guard
    if ":" in rel:
        raise CazzoError(f"Caminho inseguro: {rel}")
    return "/".join(parts)


def _ensure_within_root(root: Path, target: Path) -> None:
    root_r = root.resolve()
    # resolve non-strictly by walking existing prefix
    try:
        target_r = target.resolve()
    except Exception:
        target_r = (root_r / target.name).resolve()
    if target_r == root_r:
        return
    if not str(target_r).startswith(str(root_r) + os.sep):
        raise CazzoError(f"Caminho de restauração fora do repositório: {target}")


def _mode_for_file(path: Path) -> int:
    try:
        m = stat.S_IMODE(path.lstat().st_mode)
    except Exception:
        m = 0o644
    # preserve only rwx bits
    return m & 0o777


def _is_executable(mode: int) -> bool:
    return bool(mode & 0o111)


def scan_working_files(repo: Repository, *, write_objects: bool = True, respect_tracked: bool = True) -> dict[str, FileEntry]:
    rules = load_ignore_rules(repo.root)
    files: dict[str, FileEntry] = {}
    root = repo.root
    debug_log(f'scan:start root={root} write_objects={write_objects}')
    tracked_keep: set[str] = set()
    if respect_tracked:
        try:
            for pth in get_head_files(repo).keys():
                tracked_keep.add(pth)
            idx = load_index(repo)
            for pth in (idx.get('tracked', {}) or {}).keys():
                tracked_keep.add(pth)
            for pth in (idx.get('staged', {}) or {}).keys():
                tracked_keep.add(pth)
            for pth in (idx.get('staged_deletes', []) or []):
                tracked_keep.add(pth)
        except Exception:
            tracked_keep = set()

    def walk(dir_path: Path) -> None:
        try:
            children = sorted(dir_path.iterdir(), key=lambda p: p.name.lower())
        except PermissionError:
            return
        for child in children:
            try:
                rel = _rel(root, child)
            except Exception:
                continue
            if rel == ".cazzo" or rel.startswith(".cazzo/"):
                continue
            # do not follow symlinked dirs
            is_dir = child.is_dir() and not child.is_symlink()
            if is_ignored(rel, rules, is_dir=is_dir) and rel not in tracked_keep:
                continue
            rel = _safe_rel_path(rel)
            if child.is_symlink():
                try:
                    target = os.readlink(child)
                except OSError:
                    continue
                data = target.encode("utf-8")
                oid = write_blob(repo.objects_dir, data) if write_objects else hash_bytes(data)
                files[rel] = FileEntry(path=rel, oid=oid, size=len(data), kind="symlink", mode=None, target=target)
                continue
            if is_dir:
                walk(child)
            elif child.is_file():
                data = child.read_bytes()
                oid = write_blob(repo.objects_dir, data) if write_objects else hash_bytes(data)
                mode = _mode_for_file(child)
                files[rel] = FileEntry(path=rel, oid=oid, size=len(data), kind="file", mode=mode)
            # other special files ignored
    walk(root)
    debug_log(f'scan:end files={len(files)}')
    return files


def build_tree_from_files(repo: Repository, files: dict[str, FileEntry]) -> str:
    root: dict[str, Any] = {"dirs": {}, "files": {}}
    for rel, entry in files.items():
        parts = rel.split("/")
        node = root
        for part in parts[:-1]:
            node = node["dirs"].setdefault(part, {"dirs": {}, "files": {}})
        node["files"][parts[-1]] = entry

    def write_tree(node: dict[str, Any]) -> str:
        entries: list[dict[str, Any]] = []
        for name in sorted(node["dirs"].keys()):
            child_oid = write_tree(node["dirs"][name])
            entries.append({"name": name, "kind": "dir", "oid": child_oid})
        for name in sorted(node["files"].keys()):
            fe: FileEntry = node["files"][name]
            e: dict[str, Any] = {"name": name, "kind": fe.kind, "oid": fe.oid, "size": fe.size}
            if fe.mode is not None:
                e["mode"] = fe.mode
            if fe.kind == "symlink" and fe.target is not None:
                e["target"] = fe.target
            entries.append(e)
        tree_obj = {"type": "tree", "version": 1, "entries": entries}
        return write_json_object(repo.objects_dir, "trees", tree_obj)

    return write_tree(root)


def flatten_tree(repo: Repository, tree_id: str | None, prefix: str = "") -> dict[str, FileEntry]:
    result: dict[str, FileEntry] = {}
    if not tree_id:
        return result
    tree = read_json_object(repo.objects_dir, "trees", tree_id)
    for entry in tree.get("entries", []):
        name = str(entry.get("name", ""))
        kind = str(entry.get("kind", ""))
        path = f"{prefix}/{name}" if prefix else name
        path = _safe_rel_path(path)
        if kind == "dir":
            result.update(flatten_tree(repo, str(entry["oid"]), path))
        elif kind in ("file", "symlink"):
            mode = entry.get("mode")
            result[path] = FileEntry(
                path=path,
                oid=str(entry["oid"]),
                size=int(entry.get("size", 0)),
                kind=kind,
                mode=int(mode) if isinstance(mode, int) else None,
                target=str(entry.get("target")) if entry.get("target") is not None else None,
            )
    return result


def get_head_snapshot_id(repo: Repository) -> str | None:
    state = get_head_state(repo)
    snap = state.get("snapshot")
    if snap:
        return str(snap)
    # fallback for old attached without snapshot field
    branch = state.get("branch")
    if branch:
        path = repo.branches_dir / str(branch)
        if path.exists():
            val = path.read_text(encoding="utf-8").strip()
            return val or None
    return None


def _ensure_repo_layout_compat(repo: Repository) -> None:
    # lightweight compat migration for HEAD format (no object format changes)
    if not repo.head_path.exists():
        return
    head = read_head(repo)
    # ensure normalized head written back only if missing keys
    if "detached" not in _read_json_raw(repo.head_path):
        # backup HEAD before first migration write
        backup = repo.cazzo_dir / "logs" / "head.migration-backup.json"
        if not backup.exists():
            atomic_write_json(backup, _read_json_raw(repo.head_path))
        write_head(repo, head)
        cfg_path = repo.config_path
        if cfg_path.exists():
            try:
                cfg = _read_json_raw(cfg_path)
                if int(cfg.get("format_version", 1)) < 2:
                    cfg["format_version"] = 2
                    cfg["migrated_to_2_at"] = now_iso()
                    atomic_write_json(cfg_path, cfg)
                    atomic_write_text(repo.cazzo_dir / "format", "2\n")
            except Exception:
                pass


def _read_json_raw(path: Path) -> dict[str, Any]:
    import json
    return json.loads(path.read_text(encoding="utf-8"))


def create_snapshot(repo: Repository, message: str, author: str | None = None) -> str:
    with repo_lock(repo):
        _ensure_repo_layout_compat(repo)
        message = (message or "").strip()
        if not message:
            raise CazzoError("A mensagem do snapshot não pode ser vazia.")

        files = scan_working_files(repo, write_objects=True)
        tree_id = build_tree_from_files(repo, files)
        parent = get_head_snapshot_id(repo)

        snapshot = {
            "type": "snapshot",
            "version": 1,
            "tree": tree_id,
            "parents": [parent] if parent else [],
            "author": author or os.environ.get("CAZZO_AUTHOR") or os.environ.get("USERNAME") or os.environ.get("USER") or "unknown",
            "created_at": now_iso(),
            "message": message,
        }
        snapshot_id = write_snapshot(repo, snapshot)

        state = get_head_state(repo)
        if not state.get("detached") and state.get("branch"):
            set_branch_snapshot(repo, str(state["branch"]), snapshot_id)
            set_head_state(repo, branch=str(state["branch"]), snapshot=snapshot_id, detached=False)
        else:
            # detached: keep detached, only move HEAD snapshot
            set_head_state(repo, snapshot=snapshot_id, detached=True)

        _write_index_state(repo, files, snapshot_id)
        clear_staged(repo, snapshot_id)
        _append_op(repo, {"action": "snapshot", "snapshot": snapshot_id, "message": message, "detached": bool(state.get("detached"))})
        return snapshot_id


def _write_index_state(repo: Repository, files: dict[str, FileEntry], snapshot_id: str | None) -> None:
    tracked = {}
    for p, e in sorted(files.items()):
        tracked[p] = {"oid": e.oid, "size": e.size, "kind": e.kind}
        if e.mode is not None:
            tracked[p]["mode"] = e.mode
        if e.target is not None:
            tracked[p]["target"] = e.target
    state = {"tracked": tracked, "last_snapshot": snapshot_id}
    atomic_write_json(repo.index_path, state)


def _append_op(repo: Repository, entry: dict[str, Any]) -> None:
    from cazzo.storage.repository import _append_log
    e = {"time": now_iso(), **entry}
    _append_log(repo.logs_dir / "operations.log", e)


def get_head_files(repo: Repository) -> dict[str, FileEntry]:
    head_snapshot = get_head_snapshot_id(repo)
    if not head_snapshot:
        return {}
    snap = read_snapshot(repo, head_snapshot)
    return flatten_tree(repo, snap.get("tree"))


def _entry_from_index_item(path: str, item: dict[str, Any]) -> FileEntry:
    return FileEntry(path=path, oid=str(item["oid"]), size=int(item.get("size", 0)), kind=str(item.get("kind", "file")), mode=item.get("mode"), target=item.get("target"))


def get_index_state(repo: Repository) -> dict[str, Any]:
    return load_index(repo)


def get_staged_effective_files(repo: Repository) -> dict[str, FileEntry]:
    head = get_head_files(repo)
    idx = load_index(repo)
    staged = idx.get("staged", {}) or {}
    deletes = set(idx.get("staged_deletes", []) or [])
    out = dict(head)
    for p in deletes:
        out.pop(p, None)
    for path, item in staged.items():
        out[_safe_rel_path(path)] = _entry_from_index_item(_safe_rel_path(path), item)
    return out


def has_staged_changes(repo: Repository) -> bool:
    idx = load_index(repo)
    return bool(idx.get("staged")) or bool(idx.get("staged_deletes"))


def _detect_renames(added: list[str], removed: list[str], added_map: dict[str, FileEntry], removed_map: dict[str, FileEntry]) -> list[dict[str, str]]:
    by_oid_r = {}
    for p in removed:
        e = removed_map.get(p)
        if e: by_oid_r.setdefault(e.oid, []).append(p)
    by_oid_a = {}
    for p in added:
        e = added_map.get(p)
        if e: by_oid_a.setdefault(e.oid, []).append(p)
    out = []
    for oid, rs in by_oid_r.items():
        ad = by_oid_a.get(oid, [])
        if len(rs) == 1 and len(ad) == 1:
            out.append({"from": rs[0], "to": ad[0], "oid": oid})
    return out


def compute_status(repo: Repository) -> dict[str, Any]:
    head_snapshot = get_head_snapshot_id(repo)
    head_files = get_head_files(repo)
    current_files = scan_working_files(repo, write_objects=False)
    staged_effective = get_staged_effective_files(repo)

    # staged vs head
    staged_added = sorted([p for p in staged_effective.keys() if p not in head_files])
    staged_removed = sorted([p for p in head_files.keys() if p not in staged_effective])
    staged_modified = sorted([p for p in staged_effective.keys() & head_files.keys() if not _entries_equal(staged_effective[p], head_files[p])])

    # unstaged vs staged effective
    unstaged_added = sorted([p for p in current_files.keys() if p not in staged_effective])
    unstaged_removed = sorted([p for p in staged_effective.keys() if p not in current_files])
    unstaged_modified = sorted([p for p in current_files.keys() & staged_effective.keys() if not _entries_equal(current_files[p], staged_effective[p])])

    # backward compat (working vs head)
    added = sorted([p for p in current_files.keys() if p not in head_files])
    removed = sorted([p for p in head_files.keys() if p not in current_files])
    modified = sorted([p for p in current_files.keys() & head_files.keys() if not _entries_equal(current_files[p], head_files[p])])

    untracked = sorted([p for p in current_files.keys() if p not in head_files and p not in staged_effective])
    # Better untracked: not in head and not staged as add
    idx = load_index(repo)
    staged_map = idx.get('staged', {}) or {}
    staged_deletes = set(idx.get('staged_deletes', []) or [])
    untracked = sorted([p for p in current_files.keys() if p not in head_files and p not in staged_map])

    renames = _detect_renames(added, removed, current_files, head_files)
    ren_from = {r['from'] for r in renames}
    ren_to = {r['to'] for r in renames}
    added = [p for p in added if p not in ren_to]
    removed = [p for p in removed if p not in ren_from]
    untracked = [p for p in untracked if p not in ren_to]

    staged_renames = _detect_renames(staged_added, staged_removed, staged_effective, head_files)
    sr_from = {r['from'] for r in staged_renames}; sr_to = {r['to'] for r in staged_renames}
    staged_added = [p for p in staged_added if p not in sr_to]
    staged_removed = [p for p in staged_removed if p not in sr_from]

    unstaged_renames = _detect_renames([p for p in unstaged_added if p in head_files or p in staged_map], [p for p in unstaged_removed if p in head_files or p in staged_map], current_files, staged_effective)
    ur_from = {r['from'] for r in unstaged_renames}; ur_to = {r['to'] for r in unstaged_renames}

    state = get_head_state(repo)
    return {
        "added": added,
        "modified": modified,
        "removed": removed,
        "renamed": renames,
        "head_snapshot": [head_snapshot] if head_snapshot else [],
        "head_state": state,
        "staged": {"added": staged_added, "modified": staged_modified, "removed": staged_removed, "renamed": staged_renames},
        "unstaged": {"added": [p for p in unstaged_added if p not in ren_to and (p in head_files or p in staged_map)], "modified": unstaged_modified, "removed": [p for p in unstaged_removed if p not in ren_from and (p in head_files or p in staged_map)], "renamed": unstaged_renames},
        "untracked": untracked,
        "has_staged": bool(staged_added or staged_modified or staged_removed or staged_renames),
    }


def _entries_equal(a: FileEntry, b: FileEntry) -> bool:
    return (a.oid == b.oid and a.kind == b.kind and (a.mode or 0) == (b.mode or 0) and (a.target or None) == (b.target or None))


def list_snapshots(repo: Repository, limit: int = 50) -> list[dict[str, Any]]:
    start = get_head_snapshot_id(repo)
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    stack = [start] if start else []
    while stack and len(result) < limit:
        sid = stack.pop(0)
        if not sid or sid in seen:
            continue
        seen.add(sid)
        try:
            snap = read_snapshot(repo, sid)
        except Exception:
            break
        item = {"id": sid, **snap}
        result.append(item)
        parents = snap.get("parents") or []
        for p in parents:
            if isinstance(p, str) and p and p not in seen:
                stack.append(p)
    return result


def diff_maps(a: dict[str, FileEntry], b: dict[str, FileEntry]) -> list[dict[str, Any]]:
    # changes from a -> b
    raw = []
    for p in sorted(set(a) | set(b)):
        ae = a.get(p)
        be = b.get(p)
        if ae is None and be is not None:
            raw.append({"path": p, "status": "added", "before": None, "after": be.oid, "before_size": None, "after_size": be.size, "kind": be.kind, "_entry": be})
        elif ae is not None and be is None:
            raw.append({"path": p, "status": "removed", "before": ae.oid, "after": None, "before_size": ae.size, "after_size": None, "kind": ae.kind, "_entry": ae})
        elif ae is not None and be is not None and not _entries_equal(ae, be):
            raw.append({"path": p, "status": "modified", "before": ae.oid, "after": be.oid, "before_size": ae.size, "after_size": be.size, "kind": be.kind})

    # rename detection (exact content hash, unambiguous)
    removed = [c for c in raw if c['status'] == 'removed']
    added = [c for c in raw if c['status'] == 'added']
    by_oid_removed: dict[str, list[dict[str, Any]]] = {}
    by_oid_added: dict[str, list[dict[str, Any]]] = {}
    for c in removed:
        by_oid_removed.setdefault(c['before'], []).append(c)
    for c in added:
        by_oid_added.setdefault(c['after'], []).append(c)
    paired_removed = set()
    paired_added = set()
    renames = []
    for oid, rems in by_oid_removed.items():
        adds = by_oid_added.get(oid, [])
        if len(rems) == 1 and len(adds) == 1:
            r = rems[0]; a = adds[0]
            # only when kind matches
            if r.get('kind') == a.get('kind'):
                paired_removed.add(r['path'])
                paired_added.add(a['path'])
                renames.append({
                    "path": a['path'],
                    "old_path": r['path'],
                    "status": "renamed",
                    "before": r['before'],
                    "after": a['after'],
                    "before_size": r.get('before_size'),
                    "after_size": a.get('after_size'),
                    "kind": a.get('kind'),
                })

    changes = [c for c in raw if not (c['status']=='removed' and c['path'] in paired_removed) and not (c['status']=='added' and c['path'] in paired_added)]
    # strip internal
    for c in changes:
        c.pop('_entry', None)
    changes.extend(renames)
    changes.sort(key=lambda x: (x.get('path',''), x.get('status','')))
    return changes


def files_for_ref(repo: Repository, ref: str | None) -> dict[str, FileEntry]:
    # None/'HEAD' => head snapshot
    snap_id = resolve_snapshot_ref(repo, ref)
    if not snap_id:
        # empty ref/unknown
        if ref is None:
            return get_head_files(repo)
        raise CazzoError(f"Ref/snapshot não encontrado: {ref}")
    snap = read_snapshot(repo, snap_id)
    tree_id = snap.get('tree')
    if not isinstance(tree_id, str):
        raise CazzoError(f"Snapshot inválido: {snap_id}")
    return flatten_tree(repo, tree_id)


def diff_working_vs_head(repo: Repository) -> list[dict[str, Any]]:
    return diff_maps(get_head_files(repo), scan_working_files(repo, write_objects=False))


def diff_staged(repo: Repository) -> list[dict[str, Any]]:
    return diff_maps(get_head_files(repo), get_staged_effective_files(repo))


def diff_unstaged(repo: Repository) -> list[dict[str, Any]]:
    return diff_maps(get_staged_effective_files(repo), scan_working_files(repo, write_objects=False))


def _is_probably_text(data: bytes) -> bool:
    if b"\x00" in data[:8192]:
        return False
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        return False


def unified_text_diff(old: str, new: str, path: str, context: int = 3) -> str:
    import difflib
    old_lines = old.splitlines(keepends=True)
    new_lines = new.splitlines(keepends=True)
    diff = difflib.unified_diff(old_lines, new_lines, fromfile=f"a/{path}", tofile=f"b/{path}", n=context)
    return "".join(diff)


def show_diff(repo: Repository, path_filter: str | None = None) -> str:
    changes = diff_working_vs_head(repo)
    if path_filter:
        pf = _safe_rel_path(path_filter)
        changes = [c for c in changes if c["path"] == pf]
    if not changes:
        return "Sem diferenças."

    out: list[str] = []
    for c in changes:
        p = c["path"]
        kind = c.get("kind", "file")
        before_bytes = read_blob(repo.objects_dir, c["before"]) if c.get("before") else b""
        after_bytes = read_blob(repo.objects_dir, c["after"]) if c.get("after") else b""
        if kind == "symlink":
            out.append(f"Link simbólico: {p} ({c['status']})")
            if c.get("before") is not None:
                out.append(f"  antes: {before_bytes.decode('utf-8', errors='replace')} ({c['before']})")
            if c.get("after") is not None:
                out.append(f"  depois: {after_bytes.decode('utf-8', errors='replace')} ({c['after']})")
            continue
        if _is_probably_text(before_bytes) and _is_probably_text(after_bytes):
            before_text = before_bytes.decode("utf-8", errors="replace") if before_bytes else ""
            after_text = after_bytes.decode("utf-8", errors="replace") if after_bytes else ""
            d = unified_text_diff(before_text, after_text, p)
            if d:
                out.append(d.rstrip("\n"))
            else:
                out.append(f"--- a/{p}\n+++ b/{p}\n(sem diff textual)")
        else:
            out.append(f"Binário: {p} ({c['status']})")
            out.append(f"  hash antes: {c.get('before')}")
            out.append(f"  hash depois: {c.get('after')}")
            out.append(f"  tamanho antes: {c.get('before_size')}")
            out.append(f"  tamanho depois: {c.get('after_size')}")
    return "\n".join(out)


def _snapshot_checkpoint(repo: Repository, reason: str) -> str | None:
    # checkpoint current working state if there is anything to capture
    files = scan_working_files(repo, write_objects=True)
    tree_id = build_tree_from_files(repo, files)
    parent = get_head_snapshot_id(repo)
    snapshot = {
        "type": "snapshot",
        "version": 1,
        "kind": "checkpoint",
        "tree": tree_id,
        "parents": [parent] if parent else [],
        "author": os.environ.get("CAZZO_AUTHOR") or os.environ.get("USERNAME") or os.environ.get("USER") or "unknown",
        "created_at": now_iso(),
        "message": f"[checkpoint] {reason}",
    }
    snap_id = write_snapshot(repo, snapshot)
    ck_dir = repo.cazzo_dir / "refs" / "checkpoints"
    ck_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_text(ck_dir / snap_id, snap_id + "\n")
    _append_op(repo, {"action": "checkpoint", "snapshot": snap_id, "reason": reason})
    return snap_id


def restore_snapshot(repo: Repository, snapshot_id: str, force: bool = False) -> dict[str, Any]:
    with repo_lock(repo):
        _ensure_repo_layout_compat(repo)
        resolved = resolve_snapshot_ref(repo, snapshot_id)
        if not resolved:
            raise CazzoError(f"Snapshot não encontrado: '{snapshot_id}'")
        snap = read_snapshot(repo, resolved)
        tree_id = snap.get("tree")
        if not isinstance(tree_id, str) or not tree_id:
            raise CazzoError(f"Snapshot inválido (sem tree): {resolved}")
        # validate tree can be read
        target_files = flatten_tree(repo, tree_id)

        status = compute_status(repo)
        has_pending = bool(status["added"] or status["modified"] or status["removed"])
        if has_pending and not force:
            raise CazzoError(
                "Existem alterações pendentes. Crie um snapshot ou use --force. "
                "Com --force, o Cazzo cria um checkpoint automático antes da restauração."
            )

        checkpoint_id = None
        if has_pending:
            checkpoint_id = _snapshot_checkpoint(repo, f"antes de restore {resolved}")

        # transactional-ish restore: materialize to temp dir then swap
        tmp_root = repo.cazzo_dir / "temporary" / f"restore-{os.getpid()}-{os.urandom(4).hex()}"
        backup_root = repo.cazzo_dir / "temporary" / f"backup-{os.getpid()}-{os.urandom(4).hex()}"
        tmp_root.mkdir(parents=True, exist_ok=False)
        backup_root.mkdir(parents=True, exist_ok=False)
        try:
            # materialize target
            for rel, entry in target_files.items():
                rel = _safe_rel_path(rel)
                abs_path = tmp_root / Path(*rel.split("/"))
                _ensure_within_root(tmp_root, abs_path)
                abs_path.parent.mkdir(parents=True, exist_ok=True)
                data = read_blob(repo.objects_dir, entry.oid)
                if entry.kind == "symlink":
                    target = (entry.target if entry.target is not None else data.decode("utf-8", errors="replace"))
                    _create_symlink(abs_path, target)
                else:
                    _write_file_atomic(abs_path, data, mode=entry.mode)

            # backup current non-ignored files that will be removed/overwritten
            current_files = scan_working_files(repo, write_objects=False)
            for rel in current_files:
                if rel not in target_files or not _entries_equal(current_files[rel], target_files.get(rel, current_files[rel])):
                    src = repo.root / Path(*rel.split("/"))
                    if src.exists() or src.is_symlink():
                        dst = backup_root / Path(*rel.split("/"))
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        if src.is_symlink() or src.is_file():
                            _copy_file_or_symlink(src, dst)
                        elif src.is_dir():
                            shutil.copytree(src, dst, dirs_exist_ok=True)

            # apply removals
            for rel in current_files:
                if rel not in target_files:
                    abs_path = repo.root / Path(*rel.split("/"))
                    _ensure_within_root(repo.root, abs_path)
                    if abs_path.is_symlink() or abs_path.is_file():
                        abs_path.unlink()
                    elif abs_path.is_dir():
                        shutil.rmtree(abs_path)
                    _cleanup_empty_dirs(repo.root, abs_path.parent)

            # apply target files
            for rel, entry in target_files.items():
                src = tmp_root / Path(*rel.split("/"))
                dst = repo.root / Path(*rel.split("/"))
                _ensure_within_root(repo.root, dst)
                dst.parent.mkdir(parents=True, exist_ok=True)
                if dst.exists() or dst.is_symlink():
                    if dst.is_dir() and not dst.is_symlink():
                        shutil.rmtree(dst)
                    else:
                        dst.unlink()
                if entry.kind == "symlink":
                    target = entry.target if entry.target is not None else read_blob(repo.objects_dir, entry.oid).decode("utf-8", errors="replace")
                    _create_symlink(dst, target)
                else:
                    data = read_blob(repo.objects_dir, entry.oid)
                    _write_file_atomic(dst, data, mode=entry.mode)

            # HEAD: preserve branch ref, but detach to restored snapshot to reflect working state.
            head = read_head(repo)
            state = get_head_state(repo)
            if state.get("detached") or not state.get("branch"):
                set_head_state(repo, snapshot=resolved, detached=True)
            else:
                # keep branch ref unchanged but mark detached? The spec says preserve branch ref.
                # We preserve branch ref by NOT updating branch pointer; we detach HEAD to target snapshot.
                # Store preserved branch for user awareness in head.
                new_head = ensure_head_model(read_head(repo))
                new_head["detached"] = True
                new_head["snapshot"] = resolved
                new_head["preserved_branch"] = f"refs/branches/{state['branch']}"
                new_head["ref"] = None
                write_head(repo, new_head)

            _write_index_state(repo, target_files, resolved)
            clear_staged(repo, resolved)
            _append_op(repo, {"action": "restore", "snapshot": resolved, "force": force, "checkpoint": checkpoint_id})
            return {"restored": resolved, "checkpoint": checkpoint_id, "forced": force}
        except Exception:
            # best-effort rollback from backup
            try:
                _rollback_restore(repo, backup_root, current_files)
            except Exception:
                pass
            raise
        finally:
            shutil.rmtree(tmp_root, ignore_errors=True)
            shutil.rmtree(backup_root, ignore_errors=True)


def _rollback_restore(repo: Repository, backup_root: Path, current_files: dict[str, FileEntry]) -> None:
    # restore backed up files
    for rel in current_files:
        src = backup_root / Path(*rel.split("/"))
        dst = repo.root / Path(*rel.split("/"))
        if not (src.exists() or src.is_symlink()):
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() or dst.is_symlink():
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        _copy_file_or_symlink(src, dst)


def _copy_file_or_symlink(src: Path, dst: Path) -> None:
    if src.is_symlink():
        target = os.readlink(src)
        _create_symlink(dst, target)
    else:
        shutil.copy2(src, dst)


def _write_file_atomic(path: Path, data: bytes, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{os.urandom(4).hex()}")
    try:
        with tmp.open('wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(str(tmp), str(path))
        if mode is not None:
            try:
                os.chmod(path, mode & 0o777)
            except Exception:
                pass
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        raise


def _create_symlink(path: Path, target: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # refuse absolute targets that escape? we store as-is but validate on creation
    # Don't allow creating symlink that points to outside through absolute path during restore? 
    # We still create the symlink object as recorded; safety is in not following symlinks during scan.
    try:
        os.symlink(target, str(path))
    except (OSError, NotImplementedError) as e:
        raise CazzoError(
            f"Não foi possível criar link simbólico '{path}': {e}. "
            "No Windows, habilite Developer Mode ou execute com permissão adequada."
        ) from e


def _cleanup_empty_dirs(root: Path, start: Path) -> None:
    cur = start
    while True:
        try:
            if cur == root:
                return
            if cur.exists() and cur.is_dir() and not cur.is_symlink() and not any(cur.iterdir()):
                cur.rmdir()
                cur = cur.parent
                continue
        except OSError:
            return
        return


def _obj_exists(objects_dir: Path, kind: str, oid: str) -> bool:
    p = objects_dir / kind / oid[:2] / oid[2:]
    if p.exists():
        return True
    return (objects_dir / kind / oid).exists()


def _iter_object_files(objects_dir: Path, kind: str):
    base = objects_dir / kind
    if not base.exists():
        return []
    for sub in base.rglob("*"):
        if sub.is_file() and not sub.name.endswith(".tmp") and ".tmp-" not in sub.name:
            yield sub


def _oid_from_path(base: Path, path: Path) -> str:
    rel = path.relative_to(base)
    parts = rel.parts
    if len(parts) == 2:
        return parts[0] + parts[1]
    return path.name


def fsck(repo: Repository) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    unreferenced: list[str] = []
    recoverable: list[str] = []
    manual: list[str] = []

    objects_dir = repo.objects_dir
    referenced_blobs: set[str] = set()
    referenced_trees: set[str] = set()
    referenced_snaps: set[str] = set()

    # validate snapshots
    snaps_dir = objects_dir / "snapshots"
    if snaps_dir.exists():
        for sub in _iter_object_files(objects_dir, "snapshots"):
            oid = _oid_from_path(snaps_dir, sub)
            try:
                payload = sub.read_bytes()
                actual = hash_bytes(payload)
                if actual != oid:
                    errors.append(f"Snapshot corrompido (hash): {oid} -> {actual}")
                    manual.append(f"snapshot:{oid}")
                    continue
                snap = json_loads_bytes(payload)
            except Exception as e:
                errors.append(f"Snapshot inválido: {oid}: {e}")
                manual.append(f"snapshot:{oid}")
                continue
            referenced_snaps.add(oid)
            tree_id = snap.get("tree")
            if isinstance(tree_id, str):
                referenced_trees.add(tree_id)
                if not _obj_exists(objects_dir, "trees", tree_id):
                    errors.append(f"Snapshot {oid} aponta para tree ausente: {tree_id}")
                    manual.append(f"tree:{tree_id}")
            else:
                errors.append(f"Snapshot {oid} sem tree válida")
            for p in snap.get("parents", []) or []:
                if isinstance(p, str) and p:
                    referenced_snaps.add(p)
                    if not _obj_exists(objects_dir, "snapshots", p):
                        errors.append(f"Snapshot {oid} aponta para pai ausente: {p}")

    # validate trees
    trees_dir = objects_dir / "trees"
    if trees_dir.exists():
        for sub in _iter_object_files(objects_dir, "trees"):
            oid = _oid_from_path(trees_dir, sub)
            try:
                payload = sub.read_bytes()
                actual = hash_bytes(payload)
                if actual != oid:
                    errors.append(f"Tree corrompida (hash): {oid} -> {actual}")
                    manual.append(f"tree:{oid}")
                    continue
                tree = json_loads_bytes(payload)
            except Exception as e:
                errors.append(f"Tree inválida: {oid}: {e}")
                manual.append(f"tree:{oid}")
                continue
            referenced_trees.add(oid)
            for entry in tree.get("entries", []):
                kind = entry.get("kind")
                eoid = entry.get("oid")
                name = entry.get("name")
                if not name or not isinstance(name, str):
                    errors.append(f"Tree {oid} contém entrada sem nome válido")
                if kind == "dir":
                    if not isinstance(eoid, str) or not _obj_exists(objects_dir, "trees", eoid):
                        errors.append(f"Tree {oid} referencia dir ausente: {eoid}")
                elif kind in ("file", "symlink"):
                    if not isinstance(eoid, str) or not _obj_exists(objects_dir, "blobs", eoid):
                        errors.append(f"Tree {oid} referencia blob ausente: {eoid}")
                    elif isinstance(eoid, str):
                        referenced_blobs.add(eoid)
                else:
                    errors.append(f"Tree {oid} contém kind inválido: {kind}")

    # validate blobs hashes
    blobs_dir = objects_dir / "blobs"
    if blobs_dir.exists():
        for sub in _iter_object_files(objects_dir, "blobs"):
            oid = _oid_from_path(blobs_dir, sub)
            try:
                data = sub.read_bytes()
                actual = hash_bytes(data)
                if actual != oid:
                    errors.append(f"Blob corrompido (hash): {oid} -> {actual}")
                    manual.append(f"blob:{oid}")
            except Exception as e:
                errors.append(f"Blob ilegível: {oid}: {e}")
                manual.append(f"blob:{oid}")

    # refs
    if repo.branches_dir.exists():
        for b in repo.branches_dir.iterdir():
            if b.is_file():
                val = b.read_text(encoding="utf-8").strip()
                if val and not _obj_exists(objects_dir, "snapshots", val):
                    errors.append(f"Branch '{b.name}' aponta para snapshot inexistente: {val}")
                    recoverable.append(f"branch:{b.name}")

    # HEAD
    try:
        head = read_head(repo)
        state = get_head_state(repo)
        snap = state.get("snapshot")
        if snap and not _obj_exists(objects_dir, "snapshots", str(snap)):
            errors.append(f"HEAD aponta para snapshot inexistente: {snap}")
            recoverable.append("HEAD")
        if not state.get("detached"):
            br = state.get("branch")
            if br and not (repo.branches_dir / str(br)).exists():
                errors.append(f"HEAD aponta para branch inexistente: {br}")
                recoverable.append("HEAD")
    except Exception as e:
        errors.append(f"HEAD inválido: {e}")
        manual.append("HEAD")

    # temp files
    for tmp in repo.cazzo_dir.rglob("*.tmp*"):
        warnings.append(f"Arquivo temporário abandonado: {tmp.relative_to(repo.cazzo_dir).as_posix()}")
        recoverable.append(str(tmp.relative_to(repo.cazzo_dir).as_posix()))

    # unreferenced objects (informational)
    if blobs_dir.exists():
        for sub in _iter_object_files(objects_dir, "blobs"):
            oid = _oid_from_path(blobs_dir, sub)
            if oid not in referenced_blobs:
                unreferenced.append(f"blob:{oid}")
    if trees_dir.exists():
        for sub in _iter_object_files(objects_dir, "trees"):
            oid = _oid_from_path(trees_dir, sub)
            if oid not in referenced_trees:
                unreferenced.append(f"tree:{oid}")
    if snaps_dir.exists():
        for sub in _iter_object_files(objects_dir, "snapshots"):
            oid = _oid_from_path(snaps_dir, sub)
            # snapshots may be referenced by refs/checkpoints; only report as warning-ish
            if oid not in referenced_snaps and not _is_snapshot_referenced_by_refs(repo, oid):
                unreferenced.append(f"snapshot:{oid}")

    # phase 2 checks
    try:
        from cazzo.core.phase2 import fsck_phase2
        extra = fsck_phase2(repo)
        errors.extend(extra.get('errors', []))
        warnings.extend(extra.get('warnings', []))
    except Exception as e:
        warnings.append(f"Falha ao verificar fase 2: {e}")

    # journals / transactions
    try:
        from cazzo.core.journal import list_journals
        for j in list_journals(repo):
            st = j.get('state')
            txid = j.get('txid')
            if st == 'invalid':
                errors.append(f"Journal inválido: {txid}")
                manual.append(f"journal:{txid}")
            elif st in ('prepared','applying'):
                errors.append(f"Transação incompleta: {txid} ({j.get('operation')}) state={st}")
                recoverable.append(f"journal:{txid}")
            elif st == 'recovery_required':
                warnings.append(f"Transação requer recuperação: {txid} ({j.get('operation')})")
                recoverable.append(f"journal:{txid}")
    except Exception as e:
        warnings.append(f"Falha ao verificar journals: {e}")

    return {
        "ok": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "unreferenced": unreferenced,
        "recoverable": recoverable,
        "manual": manual,
    }


def _is_snapshot_referenced_by_refs(repo: Repository, oid: str) -> bool:
    # branches
    if repo.branches_dir.exists():
        for b in repo.branches_dir.iterdir():
            if b.is_file() and b.read_text(encoding='utf-8').strip() == oid:
                return True
    # checkpoints
    ck = repo.cazzo_dir / 'refs' / 'checkpoints'
    if ck.exists() and (ck / oid).exists():
        return True
    # tags
    if repo.tags_dir.exists():
        for t in repo.tags_dir.iterdir():
            if t.is_file():
                try:
                    data = _read_json_raw(t)
                    if data.get('snapshot') == oid:
                        return True
                except Exception:
                    pass
    # HEAD
    try:
        st = get_head_state(repo)
        if st.get('snapshot') == oid:
            return True
    except Exception:
        pass
    return False


def json_loads_bytes(payload: bytes) -> Any:
    import json
    return json.loads(payload.decode('utf-8'))


def recover(repo: Repository) -> dict[str, Any]:
    actions: list[str] = []
    warnings: list[str] = []
    errors: list[str] = []
    with repo_lock(repo):
        # clean temp files
        for tmp in list(repo.cazzo_dir.rglob("*.tmp*")):
            try:
                if tmp.is_file():
                    tmp.unlink()
                    actions.append(f"Removido temporário: {tmp.relative_to(repo.cazzo_dir).as_posix()}")
            except Exception as e:
                warnings.append(f"Não foi possível remover temporário {tmp}: {e}")

        # recover stale lock markers are handled by lock acquisition; nothing else to do

        # HEAD recovery
        try:
            head = read_head(repo)
            state = get_head_state(repo)
        except Exception as e:
            errors.append(f"HEAD inválido e não recuperado automaticamente: {e}")
            head = None
            state = None

        if state is not None:
            snap = state.get('snapshot')
            if isinstance(snap, str) and snap and not _obj_exists(repo.objects_dir, 'snapshots', snap):
                # do not guess; detach to None but preserve info
                backup = repo.cazzo_dir / 'logs' / f'head-broken-{os.getpid()}-{os.urandom(2).hex()}.json'
                try:
                    atomic_write_json(backup, read_head(repo))
                    actions.append(f"Backup do HEAD salvo em {backup.relative_to(repo.cazzo_dir).as_posix()}")
                except Exception:
                    pass
                errors.append(f"HEAD aponta para snapshot inexistente ({snap}). Nenhum estado foi escolhido automaticamente.")
            # if attached branch missing
            if not state.get('detached') and state.get('branch'):
                br = str(state['branch'])
                bp = repo.branches_dir / br
                if not bp.exists():
                    errors.append(f"HEAD aponta para branch inexistente ({br}). Nenhum estado foi escolhido automaticamente.")

        # journals: report only (no guessing)
        try:
            from cazzo.core.journal import list_journals
            for j in list_journals(repo):
                st = j.get('state')
                txid = j.get('txid')
                if st in ('prepared','applying','recovery_required','invalid'):
                    errors.append(f"Transação/journal requer análise manual: {txid} state={st} op={j.get('operation')}")
        except Exception as e:
            warnings.append(f"Falha ao ler journals: {e}")

        # ensure layout dirs exist
        for d in ["objects/blobs","objects/trees","objects/snapshots","objects/metadata","refs/branches","refs/tags","index","workspaces","logs","remotes","locks","temporary","journals"]:
            p = repo.cazzo_dir / Path(*d.split('/'))
            if not p.exists():
                p.mkdir(parents=True, exist_ok=True)
                actions.append(f"Diretório recriado: {d}")

        report = {"ok": len(errors) == 0, "actions": actions, "warnings": warnings, "errors": errors}
        atomic_write_json(repo.cazzo_dir / 'logs' / 'last-recover.json', report)
        return report


def checkout_ref(repo: Repository, ref: str, force: bool = False) -> dict[str, Any]:
    # Checkout a branch (attached) or a tag/snapshot (detached HEAD).
    from cazzo.storage.repository import resolve_named_ref
    with repo_lock(repo):
        _ensure_repo_layout_compat(repo)
        info = resolve_named_ref(repo, ref)
        if info is None:
            raise CazzoError(f"Ref não encontrada: '{ref}'")
        kind = info.get('kind')
        snap = info.get('snapshot')
        name = info.get('name')
        status = compute_status(repo)
        if (status.get('added') or status.get('modified') or status.get('removed')) and not force:
            raise CazzoError("Existem alterações pendentes. Faça snapshot/commit ou use --force.")
        # branch checkout => attached
        if kind == 'branch':
            return _checkout_branch(repo, name, force=True)  # already checked
        # tag/snapshot/head-detached => detached
        if not snap:
            raise CazzoError(f"Ref '{ref}' não possui snapshot associado.")
        s = read_snapshot(repo, snap)
        tree_id = s.get('tree')
        if not isinstance(tree_id, str):
            raise CazzoError(f"Snapshot inválido: {snap}")
        target_files = flatten_tree(repo, tree_id)
        _materialize_files(repo, target_files)
        set_head_state(repo, branch=None, snapshot=snap, detached=True)
        _write_index_state(repo, target_files, snap)
        clear_staged(repo, snap)
        _append_op(repo, {"action": "checkout", "ref": ref, "kind": kind, "snapshot": snap, "force": force})
        return {"ref": ref, "kind": kind, "snapshot": snap, "detached": True}


def _checkout_branch(repo: Repository, name: str, force: bool = False) -> dict[str, Any]:
    branch_path = repo.branches_dir / name
    if not branch_path.exists():
        raise CazzoError(f"Branch '{name}' não existe.")
    snap = get_branch_snapshot(repo, name)
    if snap:
        s = read_snapshot(repo, snap)
        tree_id = s.get('tree')
        if not isinstance(tree_id, str):
            raise CazzoError(f"Snapshot da branch inválido: {snap}")
        target_files = flatten_tree(repo, tree_id)
        _materialize_files(repo, target_files)
        set_head_state(repo, branch=name, snapshot=snap, detached=False)
        _write_index_state(repo, target_files, snap)
        clear_staged(repo, snap)
    else:
        current = scan_working_files(repo, write_objects=True)
        if current:
            for rel in list(current.keys()):
                abs_path = repo.root / Path(*rel.split('/'))
                _ensure_within_root(repo.root, abs_path)
                if abs_path.exists() or abs_path.is_symlink():
                    if abs_path.is_dir() and not abs_path.is_symlink():
                        shutil.rmtree(abs_path)
                    else:
                        abs_path.unlink()
                _cleanup_empty_dirs(repo.root, abs_path.parent)
        set_head_state(repo, branch=name, snapshot=None, detached=False)
        _write_index_state(repo, {}, None)
        clear_staged(repo, None)
    _append_op(repo, {"action": "switch", "branch": name, "snapshot": snap, "force": force})
    return {"branch": name, "snapshot": snap, "detached": False}


def switch_branch(repo: Repository, name: str, force: bool = False) -> dict[str, Any]:
    with repo_lock(repo):
        _ensure_repo_layout_compat(repo)
        branch_path = repo.branches_dir / name
        if not branch_path.exists():
            raise CazzoError(f"Branch '{name}' não existe.")
        status = compute_status(repo)
        if (status["added"] or status["modified"] or status["removed"]) and not force:
            raise CazzoError("Existem alterações pendentes. Faça snapshot ou use --force.")
        snap = get_branch_snapshot(repo, name)
        if snap:
            # restore working tree to branch snapshot, but keep attached HEAD to that branch
            # validate
            s = read_snapshot(repo, snap)
            tree_id = s.get("tree")
            if not isinstance(tree_id, str):
                raise CazzoError(f"Snapshot da branch inválido: {snap}")
            target_files = flatten_tree(repo, tree_id)
            # apply files (reuse restore logic simplified)
            _materialize_files(repo, target_files)
            set_head_state(repo, branch=name, snapshot=snap, detached=False)
            _write_index_state(repo, target_files, snap)
            clear_staged(repo, snap)
        else:
            # empty branch
            # clear tracked files? only if force or clean; we checked pending
            current = scan_working_files(repo, write_objects=True)
            if current:
                # remove current tracked files
                for rel in list(current.keys()):
                    abs_path = repo.root / Path(*rel.split('/'))
                    _ensure_within_root(repo.root, abs_path)
                    if abs_path.exists() or abs_path.is_symlink():
                        if abs_path.is_dir() and not abs_path.is_symlink():
                            shutil.rmtree(abs_path)
                        else:
                            abs_path.unlink()
                    _cleanup_empty_dirs(repo.root, abs_path.parent)
            set_head_state(repo, branch=name, snapshot=None, detached=False)
            _write_index_state(repo, {}, None)
            clear_staged(repo, None)
        _append_op(repo, {"action": "switch", "branch": name, "snapshot": snap, "force": force})
        return {"branch": name, "snapshot": snap}


def _materialize_files(repo: Repository, target_files: dict[str, FileEntry]) -> None:
    # remove current non-ignored files not in target, then write target
    current_files = scan_working_files(repo, write_objects=False)
    for rel in current_files:
        if rel not in target_files:
            abs_path = repo.root / Path(*rel.split('/'))
            _ensure_within_root(repo.root, abs_path)
            if abs_path.is_symlink() or abs_path.is_file():
                abs_path.unlink()
            elif abs_path.exists() and abs_path.is_dir():
                shutil.rmtree(abs_path)
            _cleanup_empty_dirs(repo.root, abs_path.parent)
    for rel, entry in target_files.items():
        rel = _safe_rel_path(rel)
        dst = repo.root / Path(*rel.split('/'))
        _ensure_within_root(repo.root, dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists() or dst.is_symlink():
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        data = read_blob(repo.objects_dir, entry.oid)
        if entry.kind == 'symlink':
            target = entry.target if entry.target is not None else data.decode('utf-8', errors='replace')
            _create_symlink(dst, target)
        else:
            _write_file_atomic(dst, data, mode=entry.mode)


def _collect_paths_for_add(repo: Repository, inputs: list[str], all_mode: bool = False) -> list[str]:
    rules = load_ignore_rules(repo.root)
    if all_mode or (len(inputs) == 1 and inputs[0] == '.'):
        # all tracked+untracked in worktree, plus deletions
        files = scan_working_files(repo, write_objects=False)
        head = get_head_files(repo)
        return sorted(set(files.keys()) | set(head.keys()))
    out = set()
    for inp in inputs:
        raw = inp.replace('\\','/')
        p = (repo.root / raw).resolve()
        try:
            rel_check = p.relative_to(repo.root.resolve()).as_posix()
        except Exception:
            raise CazzoError(f"Caminho fora do repositório: {inp}")
        if rel_check == '.cazzo' or rel_check.startswith('.cazzo/'):
            raise CazzoError("A pasta interna '.cazzo/' não pode ser versionada.")
        if not p.exists():
            # maybe deletion
            rel = p.relative_to(repo.root).as_posix()
            out.add(_safe_rel_path(rel))
            continue
        if p.is_dir():
            for child in p.rglob('*'):
                if child.is_dir() and not child.is_symlink():
                    continue
                rel = child.relative_to(repo.root).as_posix()
                if rel == '.cazzo' or rel.startswith('.cazzo/'):
                    continue
                if child.is_symlink() or child.is_file():
                    is_dir = False
                    if is_ignored(rel, rules, is_dir=is_dir):
                        continue
                    out.add(_safe_rel_path(rel))
        else:
            rel = p.relative_to(repo.root).as_posix()
            if rel == '.cazzo' or rel.startswith('.cazzo/'):
                continue
            if is_ignored(rel, rules, is_dir=False):
                continue
            out.add(_safe_rel_path(rel))
    return sorted(out)


def add_paths(repo: Repository, paths: list[str], all_mode: bool = False, dry_run: bool = False) -> dict[str, Any]:
    with repo_lock(repo):
        _ensure_repo_layout_compat(repo)
        targets = _collect_paths_for_add(repo, paths, all_mode=all_mode)
        current = scan_working_files(repo, write_objects=True)
        head = get_head_files(repo)
        idx = load_index(repo)
        staged = dict(idx.get('staged', {}) or {})
        deletes = set(idx.get('staged_deletes', []) or [])
        added = []
        removed = []
        for rel in targets:
            if rel in current:
                e = current[rel]
                item = {"oid": e.oid, "size": e.size, "kind": e.kind}
                if e.mode is not None: item["mode"] = e.mode
                if e.target is not None: item["target"] = e.target
                # if same as head, no need to stage
                he = head.get(rel)
                if he and _entries_equal(he, e):
                    staged.pop(rel, None)
                    deletes.discard(rel)
                else:
                    staged[rel] = item
                    deletes.discard(rel)
                    added.append(rel)
            else:
                # deleted from worktree
                if rel in head or rel in staged:
                    staged.pop(rel, None)
                    if rel in head:
                        deletes.add(rel)
                        removed.append(rel)
                    else:
                        deletes.discard(rel)
                # if unknown path and not in head, ignore silently? better error only for explicit missing file
        if not dry_run:
            idx['version'] = 1
            idx['head_snapshot'] = get_head_snapshot_id(repo)
            idx['staged'] = staged
            idx['staged_deletes'] = sorted(deletes)
            save_index(repo, idx)
        return {"staged": added, "staged_deletes": sorted([r for r in removed]), "dry_run": dry_run}


def create_commit(repo: Repository, message: str, author: str | None = None) -> str:
    with repo_lock(repo):
        _ensure_repo_layout_compat(repo)
        message = (message or "").strip()
        if not message:
            raise CazzoError("A mensagem do commit não pode ser vazia.")
        idx = load_index(repo)
        if not (idx.get('staged') or idx.get('staged_deletes')):
            raise CazzoError("Nada para commitar. Não há alterações staged.")
        files = get_staged_effective_files(repo)
        tree_id = build_tree_from_files(repo, files)
        parent = get_head_snapshot_id(repo)
        snapshot = {
            "type": "snapshot",
            "version": 1,
            "tree": tree_id,
            "parents": [parent] if parent else [],
            "author": author or os.environ.get("CAZZO_AUTHOR") or os.environ.get("USERNAME") or os.environ.get("USER") or "unknown",
            "created_at": now_iso(),
            "message": message,
        }
        snapshot_id = write_snapshot(repo, snapshot)
        state = get_head_state(repo)
        if not state.get("detached") and state.get("branch"):
            set_branch_snapshot(repo, str(state["branch"]), snapshot_id)
            set_head_state(repo, branch=str(state["branch"]), snapshot=snapshot_id, detached=False)
        else:
            set_head_state(repo, snapshot=snapshot_id, detached=True)
        _write_index_state(repo, files, snapshot_id)
        clear_staged(repo, snapshot_id)
        _append_op(repo, {"action": "commit", "snapshot": snapshot_id, "message": message})
        return snapshot_id


def _read_blob_or_working(repo: Repository, oid: str | None, path: str | None = None) -> bytes:
    if not oid:
        return b""
    try:
        return read_blob(repo.objects_dir, oid)
    except Exception:
        # fallback for read-only diffs (no side effects): read current working file
        if path:
            try:
                rel = _safe_rel_path(path)
                abs_path = repo.root / Path(*rel.split('/'))
                _ensure_within_root(repo.root, abs_path)
                if abs_path.is_symlink():
                    return os.readlink(abs_path).encode('utf-8')
                if abs_path.is_file():
                    return abs_path.read_bytes()
            except Exception:
                pass
        raise


def render_diff(repo: Repository, changes: list[dict[str, Any]], unified: int = 3) -> str:
    if not changes:
        return "Sem diferenças."
    out = []
    for c in changes:
        pth = c["path"]
        kind = c.get("kind", "file")
        before_bytes = _read_blob_or_working(repo, c.get("before"), pth)
        after_bytes = _read_blob_or_working(repo, c.get("after"), pth)
        if kind == "symlink":
            out.append(f"Link simbólico: {pth} ({c['status']})")
            if c.get("before") is not None:
                out.append(f"  antes: {before_bytes.decode('utf-8', errors='replace')} ({c['before']})")
            if c.get("after") is not None:
                out.append(f"  depois: {after_bytes.decode('utf-8', errors='replace')} ({c['after']})")
            continue
        if _is_probably_text(before_bytes) and _is_probably_text(after_bytes):
            before_text = before_bytes.decode('utf-8', errors='replace') if before_bytes else ''
            after_text = after_bytes.decode('utf-8', errors='replace') if after_bytes else ''
            d = unified_text_diff(before_text, after_text, pth, context=unified)
            if d:
                out.append(d.rstrip('\n'))
            else:
                out.append(f"--- a/{pth}\n+++ b/{pth}\n(sem diff textual)")
        else:
            out.append(f"Binário: {pth} ({c['status']})")
            out.append(f"  hash antes: {c.get('before')}")
            out.append(f"  hash depois: {c.get('after')}")
            out.append(f"  tamanho antes: {c.get('before_size')}")
            out.append(f"  tamanho depois: {c.get('after_size')}")
    return "\n".join(out)
