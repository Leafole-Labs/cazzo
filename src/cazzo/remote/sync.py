from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from cazzo.core.engine import build_tree_from_files, flatten_tree, get_head_snapshot_id
from cazzo.core.objects import read_json_object, write_blob, write_json_object, hash_bytes
from cazzo.storage.repository import (
    CazzoError,
    Repository,
    atomic_write_json,
    atomic_write_text,
    find_repository,
    get_branch_snapshot,
    get_head_state,
    init_repository,
    load_config,
    read_snapshot,
    repo_lock,
    resolve_snapshot_ref,
    save_config,
    set_branch_snapshot,
    set_head_state,
    write_snapshot,
)
from cazzo.remote.http_client import request_bytes, request_json, RemoteHTTPError
from cazzo.remote.config import get_server_token, set_server_token, remove_server_token, get_remote, list_remotes


class SyncError(CazzoError):
    pass


def _parse_remote_url(url: str) -> dict[str, str]:
    url = (url or '').strip().rstrip('/')
    p = urlparse(url)
    if p.scheme not in ('http', 'https') or not p.netloc:
        raise SyncError('URL inválida. Use http(s)://host/owner/repo')
    parts = [x for x in p.path.split('/') if x]
    if len(parts) < 2:
        raise SyncError('URL inválida. Formato esperado: http(s)://host/owner/repo')
    owner = parts[-2]
    name = parts[-1]
    base = f"{p.scheme}://{p.netloc}"
    # allow prefix path before owner/repo
    if len(parts) > 2:
        base = base + '/' + '/'.join(parts[:-2])
    return {'base': base.rstrip('/'), 'owner': owner, 'name': name, 'url': url}


def _server_from_remote(repo: Repository, remote_name: str) -> dict[str, Any]:
    r = get_remote(repo, remote_name)
    info = _parse_remote_url(r['url'])
    info['remote'] = r['name']
    tok = get_server_token(info['base'])
    info['token'] = (tok or {}).get('token')
    return info


def login(server: str, username: str, password: str) -> dict[str, Any]:
    server = server.rstrip('/')
    data = request_json('POST', server + '/api/v1/auth/login', body={'username': username, 'password': password})
    token = data.get('token')
    if not token:
        raise SyncError('Login falhou: token ausente')
    set_server_token(server, token=token, username=(data.get('user') or {}).get('username'), user=data.get('user'))
    return data


def logout(server: str) -> dict[str, Any]:
    server = server.rstrip('/')
    tok = get_server_token(server)
    token = (tok or {}).get('token')
    if token:
        try:
            request_json('POST', server + '/api/v1/auth/logout', token=token, body={})
        except Exception:
            pass
    removed = remove_server_token(server)
    return {'ok': True, 'removed': removed}


def whoami(server: str) -> dict[str, Any]:
    server = server.rstrip('/')
    tok = get_server_token(server)
    token = (tok or {}).get('token')
    if not token:
        return {'ok': False, 'authenticated': False, 'server': server}
    data = request_json('GET', server + '/api/v1/auth/me', token=token)
    return {'ok': True, 'authenticated': True, 'server': server, 'user': data.get('user')}


def _ensure_layout(repo: Repository) -> None:
    # ensure remotes dir exists
    (repo.cazzo_dir / 'remotes').mkdir(parents=True, exist_ok=True)


def _local_object_ids(repo: Repository) -> dict[str, list[str]]:
    out = {'blobs': [], 'trees': [], 'snapshots': []}
    for kind in out.keys():
        base = repo.objects_dir / kind
        if not base.exists():
            continue
        for p in base.rglob('*'):
            if p.is_file():
                rel = p.relative_to(base)
                parts = rel.parts
                oid = (parts[0] + parts[1]) if len(parts) == 2 else p.name
                out[kind].append(oid)
    for k in out: out[k].sort()
    return out


def _object_path(repo: Repository, kind: str, oid: str) -> Path:
    p = repo.objects_dir / kind / oid[:2] / oid[2:]
    if p.exists():
        return p
    p2 = repo.objects_dir / kind / oid
    if p2.exists():
        return p2
    # default to canonical sharded path for new objects
    return p


def _write_raw_object(repo: Repository, kind: str, oid: str, data: bytes) -> bool:
    # verify hash
    actual = hash_bytes(data)
    if actual != oid:
        raise SyncError(f'Hash mismatch para objeto {oid}')
    p = _object_path(repo, kind, oid)
    if p.exists():
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.tmp')
    tmp.write_bytes(data)
    tmp.replace(p)
    return True


def _collect_snapshot_closure(repo: Repository, snapshot_id: str) -> dict[str, set[str]]:
    # return needed object ids (snapshots, trees, blobs) reachable from snapshot
    need = {'snapshots': set(), 'trees': set(), 'blobs': set()}
    stack_snaps = [snapshot_id]
    seen_snaps = set()
    seen_trees = set()
    while stack_snaps:
        sid = stack_snaps.pop()
        if sid in seen_snaps: continue
        seen_snaps.add(sid)
        snap = read_snapshot(repo, sid)
        need['snapshots'].add(sid)
        for p in (snap.get('parents') or []):
            if p not in seen_snaps:
                stack_snaps.append(p)
        tree_id = snap.get('tree')
        if tree_id:
            _collect_tree(repo, tree_id, need, seen_trees)
    return need


def _collect_tree(repo: Repository, tree_id: str, need: dict[str, set[str]], seen_trees: set[str]) -> None:
    if tree_id in seen_trees: return
    seen_trees.add(tree_id)
    need['trees'].add(tree_id)
    tree = read_json_object(repo.objects_dir, 'trees', tree_id)
    for e in (tree.get('entries') or []):
        if e.get('kind') == 'dir':
            _collect_tree(repo, e['oid'], need, seen_trees)
        elif e.get('kind') in ('file','symlink'):
            need['blobs'].add(e['oid'])


def _remote_tracking_ref_path(repo: Repository, remote: str, branch: str) -> Path:
    return repo.cazzo_dir / 'remotes' / remote / 'refs' / 'branches' / branch


def _write_remote_tracking_ref(repo: Repository, remote: str, branch: str, snapshot_id: str | None) -> None:
    p = _remote_tracking_ref_path(repo, remote, branch)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(p, ((snapshot_id or '') + ('\n' if snapshot_id else '')))


def _read_remote_tracking_ref(repo: Repository, remote: str, branch: str) -> str | None:
    p = _remote_tracking_ref_path(repo, remote, branch)
    if not p.exists():
        return None
    v = p.read_text(encoding='utf-8').strip()
    return v or None


def resolve_remote_repo(repo: Repository, remote_name: str) -> dict[str, Any]:
    info = _server_from_remote(repo, remote_name)
    data = request_json('POST', info['base'] + '/api/v1/crp/repos/resolve', token=info.get('token'), body={'owner': info['owner'], 'name': info['name']})
    return {**info, 'repository': data.get('repository')}


# ---- batching helpers ----

def _batch_post_objects(base: str, token: str | None, repo_id: str, items: list[dict], *, progress=None) -> int:
    """Send objects in batches. Returns number of objects sent (including already-existing)."""
    if not items:
        return 0
    max_batch_bytes = 4 * 1024 * 1024
    max_batch_count = 64
    sent = 0
    i = 0
    use_batch = True
    while i < len(items):
        batch = []
        batch_bytes = 0
        while i < len(items) and len(batch) < max_batch_count:
            it = items[i]
            raw_len = len(it['raw'])
            # always allow at least one item
            if batch and (batch_bytes + raw_len) > max_batch_bytes:
                break
            batch.append(it)
            batch_bytes += raw_len
            i += 1
        if use_batch:
            body = {'objects': [{'kind': it['kind'], 'id': it['id'], 'data_base64': base64.b64encode(it['raw']).decode('ascii')} for it in batch]}
            try:
                request_json('POST', base + f'/api/v1/crp/repos/{repo_id}/push/objects/batch', token=token, body=body, timeout=120)
            except RemoteHTTPError as e:
                if e.status in (404, 405, 501):
                    use_batch = False
                    # fall through to per-object for this batch
                else:
                    raise
            else:
                sent += len(batch)
                if progress:
                    progress.update(phase='Sending objects', objects_delta=len(batch), bytes_delta=batch_bytes)
                continue
        # per-object fallback
        for it in batch:
            b64 = base64.b64encode(it['raw']).decode('ascii')
            request_json('POST', base + f"/api/v1/crp/repos/{repo_id}/push/objects", token=token, body={'kind': it['kind'], 'id': it['id'], 'data_base64': b64}, timeout=120)
            sent += 1
            if progress:
                progress.update(phase='Sending objects', objects_delta=1, bytes_delta=len(it['raw']))
    return sent


def _batch_fetch_objects(base: str, token: str | None, repo_id: str, items: list[dict], *, progress=None) -> list[tuple[str,str,bytes]]:
    """Fetch objects in batches. items: [{kind,id,size?}] Returns list of (kind,id,raw)."""
    if not items:
        return []
    max_batch_count = 64
    max_batch_bytes = 4 * 1024 * 1024
    out: list[tuple[str,str,bytes]] = []
    i = 0
    use_batch = True
    while i < len(items):
        batch = []
        batch_bytes = 0
        while i < len(items) and len(batch) < max_batch_count:
            it = items[i]
            sz = int(it.get('size') or 0)
            if batch and sz and (batch_bytes + sz) > max_batch_bytes:
                break
            batch.append(it)
            batch_bytes += sz
            i += 1
            if sz == 0 and len(batch) >= 16:
                break
        if use_batch:
            body = {'objects': [{'kind': it['kind'], 'id': it['id']} for it in batch]}
            try:
                data = request_json('POST', base + f'/api/v1/crp/repos/{repo_id}/fetch/objects', token=token, body=body, timeout=120)
                objs = data.get('objects') or []
                # map by (kind,id) for safety
                got = {(str(o.get('kind')), str(o.get('id')).lower()): base64.b64decode(o.get('data_base64').encode('ascii')) for o in objs}
                for it in batch:
                    raw = got.get((it['kind'], it['id'].lower()))
                    if raw is None:
                        raise SyncError(f"Objeto ausente na resposta batch: {it['kind']}:{it['id']}")
                    out.append((it['kind'], it['id'], raw))
                    if progress:
                        progress.update(phase='Receiving objects', objects_delta=1, bytes_delta=len(raw))
                continue
            except RemoteHTTPError as e:
                if e.status in (404, 405, 501):
                    use_batch = False
                else:
                    raise
        # per-object fallback
        for it in batch:
            raw, headers = request_bytes('GET', base + f"/api/v1/crp/repos/{repo_id}/objects/{it['id']}?kind={it['kind']}", token=token, timeout=120)
            got_kind = headers.get('x-cazzo-object-kind', it['kind'])
            got_id = headers.get('x-cazzo-object-id', it['id']).lower()
            out.append((got_kind, got_id, raw))
            if progress:
                progress.update(phase='Receiving objects', objects_delta=1, bytes_delta=len(raw))
    return out


def _list_local_tags(repo: Repository) -> dict[str, str]:
    out: dict[str, str] = {}
    tdir = repo.tags_dir
    if not tdir.exists():
        return out
    for p in sorted(tdir.iterdir()):
        if not p.is_file():
            continue
        raw = p.read_text(encoding='utf-8').strip()
        if not raw:
            continue
        snap = None
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                snap = data.get('snapshot')
        except Exception:
            snap = raw
        if snap:
            out[p.name] = str(snap)
    return out


def _write_local_tag_if_safe(repo: Repository, name: str, snapshot_id: str) -> str:
    repo.tags_dir.mkdir(parents=True, exist_ok=True)
    p = repo.tags_dir / name
    if p.exists():
        raw = p.read_text(encoding='utf-8').strip()
        cur = None
        try:
            data = json.loads(raw)
            if isinstance(data, dict):
                cur = data.get('snapshot')
        except Exception:
            cur = raw or None
        if cur == snapshot_id:
            return 'exists'
        # do not silently move tag
        return 'conflict'
    atomic_write_text(p, snapshot_id + '\n')
    return 'created'


def _sync_tags_from_remote(repo: Repository, refs: dict[str, Any], *, progress=None) -> dict[str, int]:
    stats = {'created': 0, 'exists': 0, 'conflict': 0}
    for t in (refs.get('tags') or []):
        name = t.get('name')
        snap = t.get('snapshot')
        if not name or not snap:
            continue
        r = _write_local_tag_if_safe(repo, name, snap)
        stats[r] = stats.get(r, 0) + 1
        if r == 'conflict' and progress:
            progress.log(f"Tag '{name}' local difere do remoto; mantida local (sem sobrescrever).")
    return stats


def fetch(repo: Repository, remote_name: str, branch: str | None = None, *, progress=None) -> dict[str, Any]:
    info = resolve_remote_repo(repo, remote_name)
    repo_id = (info.get('repository') or {}).get('id')
    if not repo_id:
        raise SyncError('Repositório remoto não resolvido')
    if progress: progress.log(f"Connected to {info['base']} ({remote_name})")
    have = _local_object_ids(repo)
    plan = request_json('POST', info['base'] + f'/api/v1/crp/repos/{repo_id}/fetch/plan', token=info.get('token'), body={'have': have})
    refs = plan.get('refs') or {}
    want = plan.get('want') or {}
    want_sizes = plan.get('want_sizes') or {}
    total_objects = sum(len(v or []) for v in want.values())
    total_bytes = int(plan.get('total_bytes') or sum(sum((want_sizes.get(k) or {}).values()) for k in want.keys()))
    downloaded = {'blobs':0,'trees':0,'snapshots':0}
    if progress:
        progress.log(f"Enumerating objects: {total_objects}")
        progress.start('Receiving objects', total_objects=total_objects, total_bytes=(total_bytes or None))
    items: list[dict] = []
    for kind in ('snapshots','trees','blobs'):
        for oid in (want.get(kind) or []):
            sz = ((want_sizes.get(kind) or {}).get(oid))
            items.append({'kind': kind, 'id': oid, 'size': int(sz) if sz is not None else 0})
    fetched = _batch_fetch_objects(info['base'], info.get('token'), repo_id, items, progress=progress)
    with repo_lock(repo):
        for kind, oid, raw in fetched:
            _write_raw_object(repo, kind, oid.lower(), raw)
            downloaded[kind] = downloaded.get(kind,0) + 1
        # update remote tracking refs
        for b in (refs.get('branches') or []):
            if not branch or b.get('name') == branch:
                _write_remote_tracking_ref(repo, remote_name, b.get('name'), b.get('snapshot'))
        tag_stats = _sync_tags_from_remote(repo, refs, progress=progress)
    if progress:
        progress.done()
    return {'ok': True, 'remote': remote_name, 'downloaded': downloaded, 'refs': refs, 'total_objects': total_objects, 'total_bytes': total_bytes, 'tags': tag_stats}


def push(repo: Repository, remote_name: str, branch: str | None = None, *, progress=None) -> dict[str, Any]:
    info = resolve_remote_repo(repo, remote_name)
    repo_id = (info.get('repository') or {}).get('id')
    if not repo_id:
        raise SyncError('Repositório remoto não resolvido')
    if progress: progress.log(f"Connected to {info['base']} ({remote_name})")
    state = get_head_state(repo)
    local_branch = branch or state.get('branch')
    if not local_branch:
        raise SyncError('HEAD detached; informe a branch para push')
    local_snap = get_branch_snapshot(repo, local_branch)
    if not local_snap:
        raise SyncError(f'Branch local {local_branch} não possui snapshot')

    remote_refs = request_json('GET', info['base'] + f'/api/v1/crp/repos/{repo_id}/refs', token=info.get('token'))
    remote_branches = {b['name']: b.get('snapshot') for b in ((remote_refs.get('refs') or {}).get('branches') or [])}
    remote_head = remote_branches.get(local_branch)

    # collect closure for local snapshot
    if progress: progress.log("Enumerating objects...")
    need = _collect_snapshot_closure(repo, local_snap)
    # ask server what it has (plan with have empty gives want=all; easier: send have none and skip existing by trying? better use plan)
    plan = request_json('POST', info['base'] + f'/api/v1/crp/repos/{repo_id}/fetch/plan', token=info.get('token'), body={'have': {}})
    server_has = {k:set(v) for k,v in ((plan.get('want') or {}).items())} # want when have empty == all server has
    # actually want when have empty means server objects not in empty set => all server objects.
    missing = {'blobs':0,'trees':0,'snapshots':0}
    to_send: list[dict] = []
    total_bytes = 0
    for kind in ('snapshots','trees','blobs'):
        for oid in sorted(need[kind]):
            if oid in server_has.get(kind, set()):
                continue
            p = _object_path(repo, kind, oid)
            raw = p.read_bytes()
            to_send.append({'kind': kind, 'id': oid, 'raw': raw})
            total_bytes += len(raw)
            missing[kind] += 1
    total_objects = len(to_send)
    if progress:
        progress.log(f"Objects to send: {total_objects} ({total_bytes} bytes total)")
        progress.start('Sending objects', total_objects=total_objects, total_bytes=(total_bytes or None))
    _batch_post_objects(info['base'], info.get('token'), repo_id, to_send, progress=progress)
    if progress:
        progress.done()

    # update ref (fast-forward or create only in v1)
    # fast-forward check: remote_head must be ancestor of local_snap or None
    if progress: progress.log('Receiving confirmation...')
    if remote_head and remote_head != local_snap:
        if not _is_ancestor(repo, remote_head, local_snap):
            raise SyncError(f'Push rejeitado: atualização non-fast-forward em {local_branch} (remoto tem {remote_head[:12]})')
    if remote_head != local_snap:
        res = request_json('POST', info['base'] + f'/api/v1/crp/repos/{repo_id}/push/refs', token=info.get('token'), body={'updates':[{'branch': local_branch, 'old': remote_head, 'new': local_snap}]})
    else:
        res = {'ok': True, 'noop': True}

    _write_remote_tracking_ref(repo, remote_name, local_branch, local_snap)

    # push tags (safe: do not overwrite remote tags pointing elsewhere)
    tag_results = []
    local_tags = _list_local_tags(repo)
    remote_tags = {t.get('name'): t.get('snapshot') for t in ((remote_refs.get('refs') or {}).get('tags') or []) if t.get('name')}
    for tname, tsnap in local_tags.items():
        remote_snap = remote_tags.get(tname)
        if remote_snap == tsnap:
            continue
        if remote_snap and remote_snap != tsnap:
            tag_results.append({'tag': tname, 'ok': False, 'skipped': 'conflict', 'remote': remote_snap, 'local': tsnap})
            continue
        # ensure tag target snapshot exists on server (it should, as part of history) then create tag ref
        tr = request_json('POST', info['base'] + f'/api/v1/crp/repos/{repo_id}/push/refs', token=info.get('token'), body={'updates':[{'kind':'tag','tag': tname, 'old': remote_snap, 'new': tsnap}]})
        tag_results.append({'tag': tname, 'ok': tr.get('ok', True)})
    return {'ok': True, 'remote': remote_name, 'branch': local_branch, 'uploaded': missing, 'result': res, 'remote_head_before': remote_head, 'local_snapshot': local_snap, 'total_objects': total_objects, 'total_bytes': total_bytes, 'tags': tag_results}


def _is_ancestor(repo: Repository, ancestor: str, descendant: str) -> bool:
    # walk parents from descendant
    stack = [descendant]
    seen = set()
    while stack:
        cur = stack.pop()
        if cur in seen: continue
        seen.add(cur)
        if cur == ancestor:
            return True
        try:
            snap = read_snapshot(repo, cur)
        except Exception:
            continue
        for p in (snap.get('parents') or []):
            if p not in seen:
                stack.append(p)
    return False


def clone(url: str, dest: str | None = None, *, token_server: str | None = None, progress=None) -> dict[str, Any]:
    info = _parse_remote_url(url)
    server = info['base']
    tok = get_server_token(server)
    token = (tok or {}).get('token')
    # resolve remote repo
    if progress: progress.log(f"Connecting to {server}...")
    data = request_json('POST', server + '/api/v1/crp/repos/resolve', token=token, body={'owner': info['owner'], 'name': info['name']})
    remote_repo = data.get('repository') or {}
    repo_id = remote_repo.get('id')
    if not repo_id:
        raise SyncError('Repositório remoto não encontrado')
    target = Path(dest).resolve() if dest else Path.cwd() / info['name']
    if target.exists() and any(target.iterdir()):
        raise SyncError(f'Diretório destino não está vazio: {target}')
    repo = init_repository(target, default_branch=remote_repo.get('default_branch') or 'main')
    # save remote
    from cazzo.remote.config import add_remote
    add_remote(repo, 'origin', url)

    # fetch all
    refs = request_json('GET', server + f'/api/v1/crp/repos/{repo_id}/refs', token=token).get('refs') or {}
    plan = request_json('POST', server + f'/api/v1/crp/repos/{repo_id}/fetch/plan', token=token, body={'have': {}})
    want = plan.get('want') or {}
    want_sizes = plan.get('want_sizes') or {}
    total_objects = sum(len(v or []) for v in want.values())
    total_bytes = int(plan.get('total_bytes') or sum(sum((want_sizes.get(k) or {}).values()) for k in want.keys()))
    if progress:
        progress.log(f"Enumerating objects: {total_objects}")
        progress.start('Receiving objects', total_objects=total_objects, total_bytes=(total_bytes or None))
    items: list[dict] = []
    for kind in ('snapshots','trees','blobs'):
        for oid in (want.get(kind) or []):
            sz = ((want_sizes.get(kind) or {}).get(oid))
            items.append({'kind': kind, 'id': oid, 'size': int(sz) if sz is not None else 0})
    fetched = _batch_fetch_objects(server, token, repo_id, items, progress=progress)
    for kind, oid, raw in fetched:
        _write_raw_object(repo, kind, oid.lower(), raw)
    if progress: progress.done()

    # set refs
    default_branch = remote_repo.get('default_branch') or 'main'
    for b in (refs.get('branches') or []):
        set_branch_snapshot(repo, b['name'], b.get('snapshot'))
        _write_remote_tracking_ref(repo, 'origin', b['name'], b.get('snapshot'))
    _sync_tags_from_remote(repo, refs, progress=progress)
    head = refs.get('head') or {}
    head_branch = (head.get('ref') or '').replace('refs/branches/','') or default_branch
    snap = get_branch_snapshot(repo, head_branch)
    set_head_state(repo, branch=head_branch, snapshot=snap, detached=False)

    # materialize working tree
    if snap:
        if progress: progress.log('Applying changes...')
        from cazzo.core.engine import _materialize_files, _write_index_state
        files = flatten_tree(repo, read_snapshot(repo, snap)['tree'])
        _materialize_files(repo, files)
        _write_index_state(repo, files, snap)

    return {'ok': True, 'path': str(target), 'repository': remote_repo, 'refs': refs}


def pull(repo: Repository, remote_name: str, branch: str | None = None, *, progress=None) -> dict[str, Any]:
    # fetch first
    f = fetch(repo, remote_name, branch=branch, progress=progress)
    state = get_head_state(repo)
    local_branch = branch or state.get('branch')
    if not local_branch:
        return {'ok': True, 'fetched': f, 'updated': False, 'reason': 'detached_head'}
    remote_snap = _read_remote_tracking_ref(repo, remote_name, local_branch)
    if not remote_snap:
        return {'ok': True, 'fetched': f, 'updated': False, 'reason': 'no_remote_branch'}
    local_snap = get_branch_snapshot(repo, local_branch)
    if local_snap == remote_snap:
        return {'ok': True, 'fetched': f, 'updated': False, 'reason': 'up_to_date'}
    # fast-forward only when safe
    from cazzo.core.engine import compute_status
    if progress: progress.log('Resolving objects...')
    status = compute_status(repo)
    dirty = bool(status.get('has_staged')) or any(status.get('unstaged',{}).get(k) for k in ('added','modified','removed','renamed')) or bool(status.get('untracked'))
    if dirty:
        raise SyncError('Working tree possui alterações locais; commit/stash antes de pull')
    if local_snap and not _is_ancestor(repo, local_snap, remote_snap):
        raise SyncError('Pull não-fast-forward não suportado automaticamente nesta versão (históricos divergiram)')
    # apply
    if progress: progress.log('Applying changes...')
    from cazzo.core.engine import _materialize_files, _write_index_state
    head_files = flatten_tree(repo, read_snapshot(repo, local_snap)['tree']) if local_snap else {}
    target_files = flatten_tree(repo, read_snapshot(repo, remote_snap)['tree'])
    # remove files that no longer exist in target
    for p in set(head_files.keys()) - set(target_files.keys()):
        abs_p = (repo.root / p)
        if abs_p.exists():
            abs_p.unlink()
            # clean empty parents
            parent = abs_p.parent
            while parent != repo.root:
                try:
                    parent.rmdir()
                except Exception:
                    break
                parent = parent.parent
    _materialize_files(repo, target_files)
    set_branch_snapshot(repo, local_branch, remote_snap)
    set_head_state(repo, branch=local_branch, snapshot=remote_snap, detached=False)
    _write_index_state(repo, target_files, remote_snap)
    _write_remote_tracking_ref(repo, remote_name, local_branch, remote_snap)
    return {'ok': True, 'fetched': f, 'updated': True, 'branch': local_branch, 'from': local_snap, 'to': remote_snap}
