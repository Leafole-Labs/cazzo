from __future__ import annotations

import json
import os
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from cazzo.core.objects import read_json_object, write_json_object


DEFAULT_BRANCH = "main"
FORMAT_VERSION = "1"


from cazzo.core.errors import CazzoError, CazzoLockError


@dataclass
class Repository:
    root: Path

    @property
    def cazzo_dir(self) -> Path:
        return self.root / ".cazzo"

    @property
    def objects_dir(self) -> Path:
        return self.cazzo_dir / "objects"

    @property
    def refs_dir(self) -> Path:
        return self.cazzo_dir / "refs"

    @property
    def branches_dir(self) -> Path:
        return self.refs_dir / "branches"

    @property
    def tags_dir(self) -> Path:
        return self.refs_dir / "tags"

    @property
    def config_path(self) -> Path:
        return self.cazzo_dir / "config.json"

    @property
    def head_path(self) -> Path:
        return self.cazzo_dir / "HEAD"

    @property
    def index_path(self) -> Path:
        return self.cazzo_dir / "index" / "state.json"

    @property
    def logs_dir(self) -> Path:
        return self.cazzo_dir / "logs"

    @property
    def shelves_dir(self) -> Path:
        return self.cazzo_dir / "shelves"

    @property
    def merge_state_path(self) -> Path:
        return self.cazzo_dir / "merge" / "state.json"

    @property
    def checkpoints_refs_dir(self) -> Path:
        return self.refs_dir / "checkpoints"


def find_repository(start: Path | None = None) -> Repository:
    current = (start or Path.cwd()).resolve()
    for candidate in [current, *current.parents]:
        if (candidate / ".cazzo").is_dir():
            return Repository(candidate)
    raise CazzoError("Nenhum repositório Leafole Cazzo encontrado. Execute 'cazzo init'.")


def init_repository(path: Path, default_branch: str = DEFAULT_BRANCH) -> Repository:
    root = path.resolve()
    cazzo_dir = root / ".cazzo"
    if cazzo_dir.exists():
        raise CazzoError(f"Já existe um repositório em '{root}'.")

    (cazzo_dir / "objects" / "blobs").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "objects" / "trees").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "objects" / "snapshots").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "objects" / "metadata").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "refs" / "branches").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "refs" / "tags").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "refs" / "checkpoints").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "index").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "workspaces").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "logs").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "remotes").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "locks").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "temporary").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "shelves").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "merge").mkdir(parents=True, exist_ok=False)
    (cazzo_dir / "journals").mkdir(parents=True, exist_ok=False)

    config = {
        "format_version": 2,
        "repository_id": str(uuid.uuid4()),
        "repository_name": root.name,
        "default_branch": default_branch,
        "hash_algorithm": "sha256",
        "compression": "none",
    }
    _write_json(cazzo_dir / "config.json", config)
    (cazzo_dir / "format").write_text("2\n", encoding="utf-8")

    head = {
        "workspace": "default",
        "ref": f"refs/branches/{default_branch}",
        "snapshot": None,
        "detached": False,
    }
    _write_json(cazzo_dir / "HEAD", head)
    _write_json(cazzo_dir / "index" / "state.json", {"tracked": {}, "last_snapshot": None})

    # create empty branch ref
    _write_text(cazzo_dir / "refs" / "branches" / default_branch, "")

    # workspace metadata
    workspace = {
        "name": "default",
        "branch": default_branch,
        "path": str(root),
        "snapshot": None,
        "created_at": _now_iso(),
    }
    _write_json(cazzo_dir / "workspaces" / "default.json", workspace)

    _append_log(cazzo_dir / "logs" / "operations.log", {
        "time": _now_iso(),
        "action": "init",
        "repository_id": config["repository_id"],
        "root": str(root),
    })

    cazzoignore = root / ".cazzoignore"
    if not cazzoignore.exists():
        cazzoignore.write_text(
            "# Cazzo ignore rules\n"
            "# Syntax similar to .gitignore (subset).\n"
            ".cazzo/\n"
            ".git/\n"
            "__pycache__/\n"
            "*.pyc\n"
            ".venv/\n"
            "dist/\n"
            "build/\n"
            ".DS_Store\n"
            "Thumbs.db\n",
            encoding="utf-8",
        )

    return Repository(root)


def load_config(repo: Repository) -> dict[str, Any]:
    return _read_json(repo.config_path)


def save_config(repo: Repository, config: dict[str, Any]) -> None:
    _write_json(repo.config_path, config)


def read_head(repo: Repository) -> dict[str, Any]:
    return ensure_head_model(_read_json(repo.head_path))


def write_head(repo: Repository, head: dict[str, Any]) -> None:
    _write_json(repo.head_path, ensure_head_model(head))


def current_branch_name(repo: Repository) -> str | None:
    head = read_head(repo)
    return current_branch_name_from_head(head)


def get_branch_snapshot(repo: Repository, branch: str) -> str | None:
    path = repo.branches_dir / branch
    if not path.exists():
        raise CazzoError(f"Branch '{branch}' não existe.")
    value = path.read_text(encoding="utf-8").strip()
    return value or None


def set_branch_snapshot(repo: Repository, branch: str, snapshot_id: str | None) -> None:
    path = repo.branches_dir / branch
    path.parent.mkdir(parents=True, exist_ok=True)
    _write_text(path, (snapshot_id or "") + ("\n" if snapshot_id else ""))


def _read_tag_snapshot_id(repo: Repository, name: str) -> str | None:
    tag_path = repo.tags_dir / name
    if not tag_path.exists():
        return None
    raw = tag_path.read_text(encoding="utf-8").strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            val = data.get("snapshot")
            return str(val) if val else None
    except Exception:
        pass
    return _resolve_snapshot_id(repo, raw) or raw


def resolve_named_ref(repo: Repository, ref: str | None) -> dict[str, Any] | None:
    # Resolve a ref to {kind,name,snapshot}. Kind: head|branch|tag|snapshot.
    # Raises on ambiguity between branch/tag names unless ref is explicitly prefixed.
    if ref is None:
        branch = current_branch_name(repo)
        if branch:
            return {"kind": "head", "name": branch, "snapshot": get_branch_snapshot(repo, branch), "branch": branch}
        head = read_head(repo)
        snap = head.get("snapshot")
        return {"kind": "head", "name": None, "snapshot": (str(snap) if snap else None), "detached": True}
    ref = ref.strip()
    if not ref:
        return None
    # explicit disambiguation prefixes
    if ref.startswith('refs/heads/'):
        name = ref[len('refs/heads/'):]
        bp = repo.branches_dir / name
        if not bp.exists():
            return None
        return {"kind": "branch", "name": name, "snapshot": get_branch_snapshot(repo, name)}
    if ref.startswith('heads/') or ref.startswith('branch/'):
        name = ref.split('/',1)[1]
        bp = repo.branches_dir / name
        if not bp.exists():
            return None
        return {"kind": "branch", "name": name, "snapshot": get_branch_snapshot(repo, name)}
    if ref.startswith('refs/tags/'):
        name = ref[len('refs/tags/'):]
        tp = repo.tags_dir / name
        if not tp.exists():
            return None
        return {"kind": "tag", "name": name, "snapshot": _read_tag_snapshot_id(repo, name)}
    if ref.startswith('tags/') or ref.startswith('tag/'):
        name = ref.split('/',1)[1]
        tp = repo.tags_dir / name
        if not tp.exists():
            return None
        return {"kind": "tag", "name": name, "snapshot": _read_tag_snapshot_id(repo, name)}
    if ref.startswith('snapshot/'):
        sid = _resolve_snapshot_id(repo, ref[len('snapshot/'):])
        return {"kind": "snapshot", "name": sid, "snapshot": sid} if sid else None

    branch_path = repo.branches_dir / ref
    tag_path = repo.tags_dir / ref
    is_branch = branch_path.exists()
    is_tag = tag_path.exists()
    if is_branch and is_tag:
        raise CazzoError(f"Nome ambiguo '{ref}' existe como branch e tag. Use 'branch/{ref}' ou 'tag/{ref}'.")
    if is_branch:
        return {"kind": "branch", "name": ref, "snapshot": get_branch_snapshot(repo, ref)}
    if is_tag:
        return {"kind": "tag", "name": ref, "snapshot": _read_tag_snapshot_id(repo, ref)}
    sid = _resolve_snapshot_id(repo, ref)
    if sid:
        return {"kind": "snapshot", "name": sid, "snapshot": sid}
    return None


def resolve_snapshot_ref(repo: Repository, ref: str | None) -> str | None:
    info = resolve_named_ref(repo, ref)
    if info is None:
        return None
    return info.get('snapshot')


def _resolve_snapshot_id(repo: Repository, prefix: str) -> str | None:
    snaps_dir = repo.objects_dir / "snapshots"
    if not snaps_dir.exists():
        return None
    matches: list[str] = []
    # objects stored as <2>/<rest>
    for sub in snaps_dir.iterdir():
        if not sub.is_dir() or len(sub.name) != 2:
            continue
        for f in sub.iterdir():
            if f.is_file():
                oid = sub.name + f.name
                if oid.startswith(prefix):
                    matches.append(oid)
    # also support flat layout just in case
    for f in snaps_dir.iterdir():
        if f.is_file() and f.name.startswith(prefix):
            matches.append(f.name)
    matches = sorted(set(matches))
    if not matches:
        # maybe exact path-style id not found; return as-is if looks like full hash
        candidate = _object_path_exists(repo, "snapshots", prefix)
        return prefix if candidate else None
    if len(matches) > 1:
        raise CazzoError(f"Identificador de snapshot ambíguo: '{prefix}'.")
    return matches[0]


def _object_path_exists(repo: Repository, kind: str, oid: str) -> bool:
    p = repo.objects_dir / kind / oid[:2] / oid[2:]
    if p.exists():
        return True
    p2 = repo.objects_dir / kind / oid
    return p2.exists()


def read_snapshot(repo: Repository, snapshot_id: str) -> dict[str, Any]:
    return read_json_object(repo.objects_dir, "snapshots", snapshot_id)


def write_snapshot(repo: Repository, snapshot: dict[str, Any]) -> str:
    return write_json_object(repo.objects_dir, "snapshots", snapshot)


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except Exception:
        pass


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{os.urandom(4).hex()}")
    try:
        with tmp.open('wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(str(tmp), str(path))
        _fsync_dir(path.parent)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    _atomic_write_bytes(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode('utf-8'))


def atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode('utf-8'))


def _read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: Any) -> None:
    atomic_write_json(path, data)


def _write_text(path: Path, text: str) -> None:
    atomic_write_text(path, text)


def _append_log(path: Path, entry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def now_iso() -> str:
    return _now_iso()


def debug_log(msg: str) -> None:
    if os.environ.get('CAZZO_DEBUG') == '1':
        import sys, time
        ts = time.strftime('%H:%M:%S')
        sys.stderr.write(f'[cazzo-debug {ts}] {msg}\n')
        sys.stderr.flush()


def ensure_head_model(head: dict[str, Any]) -> dict[str, Any]:
    # Compat: older repos had {workspace, ref, snapshot}
    h = dict(head)
    ref = h.get("ref")
    snap = h.get("snapshot")
    if "detached" in h:
        h["detached"] = bool(h.get("detached"))
    else:
        # If ref points to a branch, treat as attached even if snapshot is set.
        h["detached"] = not (isinstance(ref, str) and ref.startswith("refs/branches/"))
    if h["detached"]:
        # detached keeps ref as null-ish
        if ref is None:
            h["ref"] = None
    else:
        if not (isinstance(ref, str) and ref.startswith("refs/branches/")):
            # fallback
            h["ref"] = "refs/branches/main"
    if snap is not None:
        h["snapshot"] = str(snap)
    return h


def is_attached_head(head: dict[str, Any]) -> bool:
    return not ensure_head_model(head).get("detached", False)


def get_head_state(repo: Repository) -> dict[str, Any]:
    head = ensure_head_model(read_head(repo))
    branch = current_branch_name_from_head(head)
    snapshot = head.get("snapshot")
    return {
        "workspace": head.get("workspace", "default"),
        "branch": branch,
        "snapshot": snapshot,
        "detached": bool(head.get("detached")),
        "ref": head.get("ref"),
    }


def current_branch_name_from_head(head: dict[str, Any]) -> str | None:
    h = ensure_head_model(head)
    ref = h.get("ref")
    if not h.get("detached") and isinstance(ref, str) and ref.startswith("refs/branches/"):
        return ref.split("/", 2)[2]
    return None


def set_head_state(repo: Repository, *, branch: str | None = None, snapshot: str | None = None, detached: bool = False, workspace: str | None = None) -> dict[str, Any]:
    head = ensure_head_model(read_head(repo)) if repo.head_path.exists() else {}
    if workspace is not None:
        head["workspace"] = workspace
    head["detached"] = bool(detached)
    if detached:
        head["ref"] = None
        head["snapshot"] = snapshot
    else:
        if not branch:
            # keep existing branch if any
            branch = current_branch_name_from_head(head) or "main"
        head["ref"] = f"refs/branches/{branch}"
        head["snapshot"] = snapshot
    write_head(repo, head)
    return ensure_head_model(head)


@contextmanager
def repo_lock(repo: Repository, name: str = "repo", timeout: float = 10.0, stale_after: float = 300.0) -> Iterator[None]:
    locks_dir = repo.cazzo_dir / "locks"
    locks_dir.mkdir(parents=True, exist_ok=True)
    lock_path = locks_dir / f"{name}.lock"
    _debug(f'lock:acquire name={name}')
    # reentrant for same process
    if lock_path.exists():
        try:
            data = json.loads(lock_path.read_text(encoding="utf-8"))
            if data.get("pid") == os.getpid():
                _debug(f'lock:reentrant name={name}')
                yield
                return
        except Exception:
            pass
    start = time.time()
    while True:
        try:
            fd = os.open(str(lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                payload = {"pid": os.getpid(), "time": _now_iso(), "lock": name}
                os.write(fd, json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            finally:
                os.close(fd)
            _debug(f'lock:acquired name={name}')
            break
        except FileExistsError:
            # stale lock recovery
            try:
                stat = lock_path.stat()
                age = time.time() - stat.st_mtime
                pid = None
                try:
                    data = json.loads(lock_path.read_text(encoding="utf-8"))
                    pid = data.get("pid")
                except Exception:
                    data = None
                # reentrant same pid
                if pid == os.getpid():
                    yield
                    return
                stale = age > stale_after
                if pid and isinstance(pid, int) and _pid_is_running(pid):
                    stale = False
                if stale:
                    quarantine = locks_dir / f"{name}.stale-{int(time.time())}-{os.getpid()}.json"
                    try:
                        os.replace(str(lock_path), str(quarantine))
                    except Exception:
                        try:
                            lock_path.unlink()
                        except Exception:
                            pass
                    continue
            except FileNotFoundError:
                continue
            if time.time() - start >= timeout:
                raise CazzoLockError(f"Não foi possível obter lock '{name}'. Outro processo pode estar usando o repositório.")
            time.sleep(0.1)
    try:
        yield
    finally:
        _debug(f'lock:release name={name}')
        try:
            if lock_path.exists():
                # only remove if ours
                try:
                    data = json.loads(lock_path.read_text(encoding="utf-8"))
                    if data.get('pid') == os.getpid():
                        lock_path.unlink()
                except Exception:
                    try:
                        lock_path.unlink()
                    except Exception:
                        pass
        except Exception:
            pass


def _debug(msg: str) -> None:
    debug_log(msg)

def _pid_is_running(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == 'nt':
        # Use OpenProcess for reliable check on Windows.
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
            if handle:
                kernel32.CloseHandle(handle)
                return True
            # If access denied, process likely exists.
            err = kernel32.GetLastError()
            # ERROR_ACCESS_DENIED = 5
            if err == 5:
                return True
            return False
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True
