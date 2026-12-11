from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from cazzo.core.errors import CazzoError


HASH_ALGORITHM = "sha256"


def hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def hash_json(data: Any) -> str:
    return hash_bytes(canonical_json(data))


def _object_path(objects_dir: Path, kind: str, oid: str) -> Path:
    _validate_oid(oid)
    return objects_dir / kind / oid[:2] / oid[2:]


def _validate_oid(oid: str) -> None:
    if not isinstance(oid, str) or len(oid) < 4 or len(oid) > 128:
        raise CazzoError(f"ID de objeto inválido: {oid!r}")
    allowed = set("0123456789abcdef")
    if any(c not in allowed for c in oid.lower()):
        # allow hex only; normalize expectation
        if any(c not in "0123456789abcdefABCDEF" for c in oid):
            raise CazzoError(f"ID de objeto inválido: {oid!r}")


def object_exists(objects_dir: Path, kind: str, oid: str) -> bool:
    return _object_path(objects_dir, kind, oid).exists()


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}-{os.urandom(4).hex()}")
    try:
        with tmp.open("wb") as f:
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


def _fsync_dir(path: Path) -> None:
    try:
        fd = os.open(str(path), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except Exception:
        # Not supported on some platforms/filesystems (e.g. Windows) - best effort.
        pass


def verify_object_bytes(data: bytes, expected_oid: str) -> None:
    actual = hash_bytes(data)
    if actual != expected_oid.lower():
        raise CazzoError(f"Objeto corrompido: hash esperado {expected_oid}, obtido {actual}")


def write_blob(objects_dir: Path, data: bytes) -> str:
    oid = hash_bytes(data)
    path = _object_path(objects_dir, "blobs", oid)
    if path.exists():
        # verify existing? cheap enough not to; fsck handles deep verify
        return oid
    _atomic_write_bytes(path, data)
    # post-write verification
    written = path.read_bytes()
    verify_object_bytes(written, oid)
    return oid


def read_blob(objects_dir: Path, oid: str, verify: bool = False) -> bytes:
    path = _object_path(objects_dir, "blobs", oid)
    try:
        data = path.read_bytes()
    except FileNotFoundError as e:
        raise CazzoError(f"Blob não encontrado: {oid}") from e
    if verify:
        verify_object_bytes(data, oid)
    return data


def write_json_object(objects_dir: Path, kind: str, data: Any) -> str:
    payload = canonical_json(data)
    oid = hash_bytes(payload)
    path = _object_path(objects_dir, kind, oid)
    if path.exists():
        return oid
    _atomic_write_bytes(path, payload)
    written = path.read_bytes()
    verify_object_bytes(written, oid)
    return oid


def read_json_object(objects_dir: Path, kind: str, oid: str, verify: bool = False) -> Any:
    path = _object_path(objects_dir, kind, oid)
    try:
        payload = path.read_bytes()
    except FileNotFoundError as e:
        raise CazzoError(f"Objeto não encontrado ({kind}): {oid}") from e
    if verify:
        verify_object_bytes(payload, oid)
    try:
        return json.loads(payload.decode("utf-8"))
    except Exception as e:
        raise CazzoError(f"Objeto JSON inválido ({kind} {oid}): {e}") from e
