
import json
import os
from pathlib import Path

from cazzo.core.engine import create_snapshot, fsck, recover, restore_snapshot
from cazzo.core.objects import hash_bytes
from cazzo.storage.repository import find_repository, init_repository, get_head_state


def test_large_file_roundtrip(tmp_path: Path):
    init_repository(tmp_path)
    data = os.urandom(1024 * 256)
    (tmp_path / 'big.bin').write_bytes(data)
    s = create_snapshot(find_repository(tmp_path), 'big')
    (tmp_path / 'big.bin').unlink()
    restore_snapshot(find_repository(tmp_path), s, force=True)
    assert (tmp_path / 'big.bin').read_bytes() == data


def test_permissions_preserved_unix(tmp_path: Path):
    import stat, sys
    if os.name == 'nt':
        return
    init_repository(tmp_path)
    f = tmp_path / 'run.sh'
    f.write_text('#!/bin/sh\necho hi\n', encoding='utf-8')
    f.chmod(0o755)
    s = create_snapshot(find_repository(tmp_path), 's')
    f.chmod(0o644)
    restore_snapshot(find_repository(tmp_path), s, force=True)
    assert stat.S_IMODE(f.stat().st_mode) & 0o111


def test_fsck_detects_tree_and_snapshot_corruption(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path / 'a.txt').write_text('v1', encoding='utf-8')
    s = create_snapshot(repo, 's1')
    # corrupt tree
    trees = list((repo.objects_dir / 'trees').rglob('*'))
    trees = [p for p in trees if p.is_file()]
    assert trees
    trees[0].write_bytes(b'{broken')
    report = fsck(find_repository(tmp_path))
    assert not report['ok']
    assert any('Tree' in e or 'inválida' in e for e in report['errors'])


def test_fsck_detects_invalid_head(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path / 'a.txt').write_text('v1', encoding='utf-8')
    create_snapshot(repo, 's1')
    (repo.cazzo_dir / 'HEAD').write_text('{bad', encoding='utf-8')
    report = fsck(repo)
    assert not report['ok']
    assert any('HEAD' in e for e in report['errors'])


def test_unreferenced_object_reported(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path / 'a.txt').write_text('v1', encoding='utf-8')
    create_snapshot(repo, 's1')
    # add orphan blob
    orphan = b'orphan'
    oid = hash_bytes(orphan)
    p = repo.objects_dir / 'blobs' / oid[:2] / oid[2:]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(orphan)
    report = fsck(repo)
    assert any('blob:' + oid in u for u in report['unreferenced'])
