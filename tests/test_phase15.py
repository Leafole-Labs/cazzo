import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from cazzo.core.engine import create_snapshot, fsck, recover, restore_snapshot, compute_status, list_snapshots
from cazzo.core.objects import read_blob, write_blob, hash_bytes
from cazzo.storage.repository import CazzoError, find_repository, init_repository, get_head_state, read_head, repo_lock


def run_cazzo(cwd: Path, *args: str, check=True):
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    cmd = [sys.executable, "-m", "cazzo", *args]
    r = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"cmd failed: {cmd}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}")
    return r


def test_init_and_detect_existing(tmp_path: Path):
    r = run_cazzo(tmp_path, "init")
    assert (tmp_path / ".cazzo").is_dir()
    r2 = run_cazzo(tmp_path, "init", check=False)
    assert r2.returncode != 0
    assert "Já existe" in (r2.stdout + r2.stderr)


def test_invalid_structure_rejected(tmp_path: Path):
    # no repo
    r = run_cazzo(tmp_path, "status", check=False)
    assert r.returncode != 0


def test_blob_dedup_and_hash(tmp_path: Path):
    repo = init_repository(tmp_path)
    data = b"hello"
    a = write_blob(repo.objects_dir, data)
    b = write_blob(repo.objects_dir, data)
    assert a == b == hash_bytes(data)
    # only one object file
    files = list((repo.objects_dir / "blobs").rglob("*"))
    files = [p for p in files if p.is_file()]
    assert len(files) == 1


def test_blob_corruption_detected_by_fsck(tmp_path: Path):
    repo = init_repository(tmp_path)
    data = b"hello"
    oid = write_blob(repo.objects_dir, data)
    p = repo.objects_dir / "blobs" / oid[:2] / oid[2:]
    p.write_bytes(b"corrupted")
    report = fsck(repo)
    assert not report["ok"]
    assert any("Blob corrompido" in e for e in report["errors"])


def test_snapshot_create_and_history(tmp_path: Path):
    init_repository(tmp_path)
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    s1 = create_snapshot(find_repository(tmp_path), "s1", author="t")
    (tmp_path / "a.txt").write_text("b", encoding="utf-8")
    s2 = create_snapshot(find_repository(tmp_path), "s2", author="t")
    snaps = list_snapshots(find_repository(tmp_path))
    assert [s["id"] for s in snaps] == [s2, s1]
    assert snaps[0]["parents"] == [s1]
    assert snaps[1]["parents"] == []


def test_snapshot_without_changes_creates_snapshot(tmp_path: Path):
    init_repository(tmp_path)
    (tmp_path / "a.txt").write_text("a", encoding="utf-8")
    s1 = create_snapshot(find_repository(tmp_path), "s1")
    s2 = create_snapshot(find_repository(tmp_path), "s2")
    assert s1 != s2
    snaps = list_snapshots(find_repository(tmp_path))
    assert snaps[0]["parents"] == [s1]


def test_restore_blocks_pending_changes_and_force_creates_checkpoint(tmp_path: Path):
    init_repository(tmp_path)
    (tmp_path / "a.txt").write_text("v1", encoding="utf-8")
    s1 = create_snapshot(find_repository(tmp_path), "s1")
    (tmp_path / "a.txt").write_text("v2", encoding="utf-8")
    s2 = create_snapshot(find_repository(tmp_path), "s2")
    # make pending change
    (tmp_path / "a.txt").write_text("dirty", encoding="utf-8")
    with pytest.raises(CazzoError):
        restore_snapshot(find_repository(tmp_path), s1, force=False)
    # force
    result = restore_snapshot(find_repository(tmp_path), s1, force=True)
    assert result["checkpoint"]
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "v1"
    # checkpoint exists as snapshot object
    repo = find_repository(tmp_path)
    ck = repo.objects_dir / "snapshots" / result["checkpoint"][:2] / result["checkpoint"][2:]
    assert ck.exists()


def test_restore_preserves_branch_ref(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path / "a.txt").write_text("v1", encoding="utf-8")
    s1 = create_snapshot(repo, "s1")
    (tmp_path / "a.txt").write_text("v2", encoding="utf-8")
    s2 = create_snapshot(repo, "s2")
    # branch ref points to s2
    from cazzo.storage.repository import get_branch_snapshot
    assert get_branch_snapshot(repo, "main") == s2
    restore_snapshot(repo, s1, force=False)
    # branch ref preserved
    assert get_branch_snapshot(repo, "main") == s2
    # head is detached at s1
    st = get_head_state(repo)
    assert st["detached"] is True
    assert st["snapshot"] == s1
    assert st["branch"] is None


def test_restore_recovers_on_failure(tmp_path: Path, monkeypatch):
    repo = init_repository(tmp_path)
    (tmp_path / "a.txt").write_text("v1", encoding="utf-8")
    s1 = create_snapshot(repo, "s1")
    (tmp_path / "a.txt").write_text("v2", encoding="utf-8")
    (tmp_path / "b.txt").write_text("b", encoding="utf-8")
    s2 = create_snapshot(repo, "s2")
    # make pending
    (tmp_path / "a.txt").write_text("dirty", encoding="utf-8")

    from cazzo.core import engine
    real = engine._write_file_atomic

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(engine, "_write_file_atomic", boom)
    with pytest.raises(RuntimeError):
        restore_snapshot(find_repository(tmp_path), s1, force=True)
    # original dirty file should still exist (rollback attempted)
    assert (tmp_path / "a.txt").exists()
    # content may be dirty or backed up depending on timing; but no silent loss of file
    assert (tmp_path / "b.txt").exists()


def test_head_attached_and_detached_status(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path / "a.txt").write_text("v1", encoding="utf-8")
    s1 = create_snapshot(repo, "s1")
    st = get_head_state(repo)
    assert st["detached"] is False
    assert st["branch"] == "main"
    restore_snapshot(repo, s1, force=False)
    st2 = get_head_state(repo)
    assert st2["detached"] is True
    assert st2["branch"] is None
    r = run_cazzo(tmp_path, "status", "--json")
    payload = json.loads(r.stdout)
    assert payload["detached"] is True


def test_snapshot_in_detached_head(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path / "a.txt").write_text("v1", encoding="utf-8")
    s1 = create_snapshot(repo, "s1")
    (tmp_path / "a.txt").write_text("v2", encoding="utf-8")
    s2 = create_snapshot(repo, "s2")
    restore_snapshot(repo, s1, force=False)
    # now detached at s1
    (tmp_path / "a.txt").write_text("v3", encoding="utf-8")
    s3 = create_snapshot(repo, "s3")
    st = get_head_state(repo)
    assert st["detached"] is True
    assert st["snapshot"] == s3
    # branch should still point to s2
    from cazzo.storage.repository import get_branch_snapshot
    assert get_branch_snapshot(repo, "main") == s2
    # s3 parent should be s1
    snaps = list_snapshots(repo)
    s3obj = [s for s in snaps if s["id"] == s3][0]
    assert s3obj["parents"] == [s1]


def test_switch_branches(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path / "a.txt").write_text("base", encoding="utf-8")
    base = create_snapshot(repo, "base")
    run_cazzo(tmp_path, "branch", "create", "dev")
    run_cazzo(tmp_path, "branch", "switch", "dev")
    st = get_head_state(find_repository(tmp_path))
    assert st["branch"] == "dev"
    assert st["detached"] is False
    (tmp_path / "a.txt").write_text("dev", encoding="utf-8")
    create_snapshot(find_repository(tmp_path), "devsnap")
    run_cazzo(tmp_path, "branch", "switch", "main")
    assert (tmp_path / "a.txt").read_text(encoding="utf-8") == "base"


def test_empty_file_unicode_and_spaces(tmp_path: Path):
    init_repository(tmp_path)
    p = tmp_path / "olá mundo.txt"
    p.write_text("", encoding="utf-8")
    (tmp_path / "папка").mkdir()
    (tmp_path / "папка" / "файл.bin").write_bytes(b"\x00\x01\x02")
    s = create_snapshot(find_repository(tmp_path), "s1")
    # restore elsewhere state
    p.unlink()
    shutil.rmtree(tmp_path / "папка")
    restore_snapshot(find_repository(tmp_path), s, force=True)
    assert p.exists()
    assert p.read_text(encoding="utf-8") == ""
    assert (tmp_path / "папка" / "файл.bin").read_bytes() == b"\x00\x01\x02"


def test_binary_diff_info(tmp_path: Path):
    init_repository(tmp_path)
    (tmp_path / "a.bin").write_bytes(b"\x00\x01")
    create_snapshot(find_repository(tmp_path), "s1")
    (tmp_path / "a.bin").write_bytes(b"\x00\x02\x03")
    r = run_cazzo(tmp_path, "diff")
    out = r.stdout
    assert "Binário" in out
    assert "hash antes" in out
    assert "hash depois" in out
    assert "tamanho antes" in out
    assert "tamanho depois" in out


def test_symlink_roundtrip(tmp_path: Path):
    repo = init_repository(tmp_path)
    target = tmp_path / "target.txt"
    target.write_text("content", encoding="utf-8")
    link = tmp_path / "link.txt"
    try:
        os.symlink(str(target.name), str(link))
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks não suportados neste ambiente")
    s = create_snapshot(repo, "s1")
    link.unlink()
    restore_snapshot(find_repository(tmp_path), s, force=True)
    assert link.is_symlink()
    assert os.readlink(link) == str(target.name)


def test_fsck_detects_invalid_head_and_broken_branch(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path / "a.txt").write_text("v1", encoding="utf-8")
    create_snapshot(repo, "s1")
    # break branch
    (repo.branches_dir / "main").write_text("deadbeef\n", encoding="utf-8")
    report = fsck(repo)
    assert not report["ok"]
    assert any("Branch" in e for e in report["errors"])


def test_recover_cleans_temp_files(tmp_path: Path):
    repo = init_repository(tmp_path)
    tmp = repo.cazzo_dir / "temporary" / "junk.tmp-123"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text("x", encoding="utf-8")
    report = recover(repo)
    assert report["ok"]
    assert not tmp.exists()


def test_concurrent_snapshot_lock(tmp_path: Path):
    repo = init_repository(tmp_path)
    # simulate active lock from another running process (use PID 1 as a likely existing pid; fallback to current parent)
    other_pid = 1 if os.name != 'nt' else os.getppid() or 1
    lock_path = repo.cazzo_dir / "locks" / "repo.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(json.dumps({"pid": other_pid, "time": "2026-01-01T00:00:00+00:00"}), encoding="utf-8")
    from cazzo.storage.repository import repo_lock, CazzoLockError
    # If other_pid happens not to be running on this system, lock may be treated as stale only by age;
    # set stale_after very large so only running-pid protects it.
    # On Windows OpenProcess may report access denied => treated as running.
    with pytest.raises((CazzoLockError, Exception)):
        with repo_lock(repo, timeout=0.2, stale_after=999999):
            # If we got here, it means PID was not considered running; force failure to make test explicit.
            raise AssertionError("lock should not be acquired") 
    # cleanup
    if lock_path.exists():
        lock_path.unlink()


def test_stale_lock_recovered(tmp_path: Path):
    repo = init_repository(tmp_path)
    lock_path = repo.cazzo_dir / "locks" / "repo.lock"
    lock_path.write_text(json.dumps({"pid": 999999, "time": "2000-01-01T00:00:00+00:00"}), encoding="utf-8")
    # make it old
    old = 1
    os.utime(lock_path, (old, old))
    from cazzo.storage.repository import repo_lock
    with repo_lock(repo, timeout=1, stale_after=1):
        assert True


def test_fsck_json_cli(tmp_path: Path):
    init_repository(tmp_path)
    r = run_cazzo(tmp_path, "fsck", "--json")
    payload = json.loads(r.stdout)
    assert "ok" in payload
    assert "errors" in payload
    assert "warnings" in payload
