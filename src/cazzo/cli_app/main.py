from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from cazzo import __version__
from cazzo.core.engine import (
    compute_status,
    create_snapshot,
    diff_working_vs_head,
    fsck,
    list_snapshots,
    recover,
    restore_snapshot,
    show_diff,
    switch_branch,
)
from cazzo.core.phase2 import (
    create_branch,
    create_tag,
    delete_branch,
    delete_tag,
    find_common_ancestor,
    list_branches,
    list_tags,
    log_graph,
    merge_abort,
    merge_continue,
    merge_resolve,
    merge_status,
    rename_branch,
    shelf_apply,
    shelf_delete,
    shelf_save,
    show_branch,
    show_shelf,
    show_tag,
    start_merge,
    list_shelves,
)
from cazzo.storage.repository import (
    debug_log,
    CazzoError,
    find_repository,
    get_head_state,
    init_repository,
    load_config,
    save_config,
)

from cazzo.remote.config import add_remote as _add_remote, remove_remote as _remove_remote, rename_remote as _rename_remote, list_remotes as _list_remotes, get_remote as _get_remote, set_remote_url as _set_remote_url
from cazzo.remote.sync import login as _remote_login, logout as _remote_logout, whoami as _remote_whoami, clone as _remote_clone, fetch as _remote_fetch, push as _remote_push, pull as _remote_pull, SyncError



def _print(text: str = "") -> None:
    sys.stdout.write(text + ("\n" if not text.endswith("\n") else ""))


def _err(text: str) -> None:
    sys.stderr.write(text + ("\n" if not text.endswith("\n") else ""))


def cmd_init(args: argparse.Namespace) -> int:
    root = Path(args.path).resolve() if args.path else Path.cwd()
    repo = init_repository(root, default_branch=args.branch)
    if args.json:
        _print(json.dumps({"ok": True, "path": str(repo.root), "cazzo_dir": str(repo.cazzo_dir)}, ensure_ascii=False))
    else:
        _print(f"Repositório Leafole Cazzo inicializado em {repo.root}")
        _print(f"Branch padrão: {args.branch}")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    repo = find_repository()
    status = compute_status(repo)
    state = get_head_state(repo)
    snap = state.get("snapshot")
    branch = state.get("branch")
    detached = bool(state.get("detached"))
    if getattr(args, 'short', False):
        stg = status.get('staged', {}); unst = status.get('unstaged', {}); untracked = status.get('untracked', [])
        lines = []
        for r in stg.get('renamed', []): lines.append(f"R  {r['from']} -> {r['to']}")
        for pth in stg.get('added', []): lines.append(f"A  {pth}")
        for pth in stg.get('modified', []): lines.append(f"M  {pth}")
        for pth in stg.get('removed', []): lines.append(f"D  {pth}")
        for r in unst.get('renamed', []): lines.append(f" R {r['from']} -> {r['to']}")
        for pth in unst.get('modified', []): lines.append(f" M {pth}")
        for pth in unst.get('removed', []): lines.append(f" D {pth}")
        for pth in untracked: lines.append(f"?? {pth}")
        if args.json:
            _print(json.dumps({"short": lines, **status}, ensure_ascii=False))
        else:
            _print("\n".join(lines) if lines else "")
        return 0
    if args.json:
        _print(json.dumps({
            "branch": branch,
            "head_snapshot": snap,
            "detached": detached,
            "head_state": state,
            "added": status.get("added", []),
            "modified": status.get("modified", []),
            "removed": status.get("removed", []),
            "staged": status.get("staged", {}),
            "unstaged": status.get("unstaged", {}),
            "untracked": status.get("untracked", []),
            "has_staged": status.get("has_staged", False),
        }, ensure_ascii=False))
        return 0
    _print(f"Repositório: {repo.root}")
    _print(f"Workspace: {state.get('workspace', 'default')}")
    _print(f"HEAD: {'detached' if detached else 'attached'}")
    _print(f"Branch: {branch or '(detached)'}")
    _print(f"Snapshot: {snap or '(nenhum)'}")
    if detached and state.get('preserved_branch'):
        _print(f"Branch preservada: {state.get('preserved_branch')}")
    _print("")
    stg = status.get('staged', {})
    unst = status.get('unstaged', {})
    untracked = status.get('untracked', [])
    has = any(stg.get(k) for k in ('added','modified','removed')) or any(unst.get(k) for k in ('added','modified','removed')) or untracked
    if not has:
        _print("Working tree limpa.")
        return 0
    if any(stg.get(k) for k in ('added','modified','removed','renamed')):
        _print("Changes to be committed:")
        for r in stg.get('renamed', []):
            _print(f"  renamed: {r['from']} -> {r['to']}")
        for p in stg.get('added', []):
            _print(f"  added: {p}")
        for p in stg.get('modified', []):
            _print(f"  modified: {p}")
        for p in stg.get('removed', []):
            _print(f"  deleted: {p}")
        _print("")
    if any(unst.get(k) for k in ('added','modified','removed','renamed')):
        _print("Changes not staged for commit:")
        for r in unst.get('renamed', []):
            _print(f"  renamed: {r['from']} -> {r['to']}")
        for p in unst.get('modified', []):
            _print(f"  modified: {p}")
        for p in unst.get('removed', []):
            _print(f"  deleted: {p}")
        for p in unst.get('added', []):
            if p not in untracked:
                _print(f"  added: {p}")
        _print("")
    if untracked:
        _print("Untracked files:")
        for p in untracked:
            _print(f"  {p}")
    return 0


def cmd_snapshot(args: argparse.Namespace) -> int:
    repo = find_repository()
    snap_id = create_snapshot(repo, args.message, author=args.author)
    state = get_head_state(repo)
    if args.json:
        _print(json.dumps({"ok": True, "snapshot": snap_id, "message": args.message, "detached": state.get("detached"), "branch": state.get("branch")}, ensure_ascii=False))
    else:
        _print(f"Snapshot criado: {snap_id}")
        if state.get("detached"):
            _print("Aviso: HEAD está detached; nenhuma referência de branch foi atualizada.")
    return 0


def cmd_log(args: argparse.Namespace) -> int:
    repo = find_repository()
    if args.graph:
        out = log_graph(repo, limit=args.limit, ascii_mode=args.ascii)
        _print(out)
        return 0
    snaps = list_snapshots(repo, limit=max(args.limit * 5, args.limit))
    # cursor: skip until after cursor
    if getattr(args, 'cursor', None):
        cur = args.cursor
        idx = next((i for i,s in enumerate(snaps) if s.get('id') == cur or str(s.get('id','')).startswith(cur)), None)
        if idx is not None:
            snaps = snaps[idx+1:]
    def _file_touched(s):
        if not getattr(args, 'file', None):
            return True
        path = args.file.replace('\\','/')
        from cazzo.core.engine import flatten_tree
        from cazzo.storage.repository import read_snapshot
        tree = s.get('tree')
        parents = s.get('parents') or []
        cur = flatten_tree(repo, tree).get(path)
        if not parents:
            return cur is not None
        # touched if different from any parent? simple: different from first parent
        try:
            pt = read_snapshot(repo, parents[0]).get('tree')
            prev = flatten_tree(repo, pt).get(path)
        except Exception:
            prev = None
        return (cur is None) != (prev is None) or (cur and prev and cur.oid != prev.oid)
    def _match(s):
        if args.search and args.search.lower() not in (s.get('message','') or '').lower():
            return False
        if args.author and args.author.lower() not in (s.get('author','') or '').lower():
            return False
        if args.since and str(s.get('created_at','')) < args.since:
            return False
        if args.until and str(s.get('created_at','')) > args.until:
            return False
        if not _file_touched(s):
            return False
        return True
    snaps = [s for s in snaps if _match(s)]
    page = snaps[:args.limit]
    next_cursor = page[-1]['id'] if len(snaps) > len(page) else None
    if args.json:
        if getattr(args, 'cursor', None) or getattr(args, 'file', None):
            _print(json.dumps({"snapshots": page, "next_cursor": next_cursor}, ensure_ascii=False))
        else:
            _print(json.dumps(page, ensure_ascii=False))
        return 0
    if not snaps:
        _print("Nenhum snapshot encontrado.")
        return 0
    for s in snaps:
        sid = s.get("id", "")
        msg = s.get("message", "")
        author = s.get("author", "")
        created = s.get("created_at", "")
        parents = s.get("parents") or []
        kind = s.get("kind")
        _print(f"snapshot {sid}")
        if kind:
            _print(f"Tipo: {kind}")
        if parents:
            _print(f"Pais: {', '.join(parents)}")
        _print(f"Autor: {author}")
        _print(f"Data: {created}")
        _print(f"Mensagem: {msg}")
        _print("")
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    repo = find_repository()
    from cazzo.core.engine import diff_staged, diff_unstaged, render_diff, files_for_ref, diff_maps, scan_working_files
    from cazzo.storage.repository import resolve_named_ref

    refs = list(getattr(args, 'refs', None) or [])
    # backward compat: old positional path
    if not refs and getattr(args, 'path', None):
        refs = [args.path]

    staged = bool(getattr(args, 'staged', False) or getattr(args, 'cached', False))
    target = args.file
    changes = None
    label = None

    if staged:
        changes = diff_staged(repo)
        label = 'index..HEAD'
    elif len(refs) == 2:
        a, b = refs
        changes = diff_maps(files_for_ref(repo, a), files_for_ref(repo, b))
        label = f'{a}..{b}'
    elif len(refs) == 1:
        r = refs[0]
        # if resolves as ref, diff ref -> working tree; else treat as path filter
        info = None
        try:
            info = resolve_named_ref(repo, r)
        except Exception:
            info = None
        if info is not None:
            changes = diff_maps(files_for_ref(repo, r), scan_working_files(repo, write_objects=False))
            label = f'{r}..working'
        else:
            # path filter on unstaged diff
            target = target or r
            changes = diff_unstaged(repo)
            label = 'index..working'
    else:
        changes = diff_unstaged(repo)
        label = 'index..working'

    if target:
        pf = target.replace('\\','/')
        changes = [c for c in changes if c['path'] == pf or c.get('old_path') == pf]
    total = len(changes)
    shown = changes[:args.limit] if args.limit and args.limit > 0 else changes
    if args.name_only:
        if args.json:
            _print(json.dumps({"total": total, "shown": len(shown), "changes": shown, "range": label}, ensure_ascii=False))
        else:
            if not shown:
                _print("Sem diferenças.")
            for c in shown:
                _print(f"{c['status']}\t{c['path']}")
            if len(shown) < total:
                _print(f"... ({total-len(shown)} restantes; use --limit 0 para ver tudo)")
        return 0
    if args.summary or args.stat:
        summary = {
            "added": sum(1 for c in changes if c['status']=='added'),
            "modified": sum(1 for c in changes if c['status']=='modified'),
            "removed": sum(1 for c in changes if c['status']=='removed'),
            "renamed": sum(1 for c in changes if c['status']=='renamed'),
            "total": total,
        }
        if args.json:
            _print(json.dumps({"summary": summary, "total": total, "shown": len(shown), "changes": shown, "range": label}, ensure_ascii=False))
        else:
            if not shown:
                _print("Sem diferenças.")
            for c in shown:
                prefix = c['status']
                if c.get('old_path'):
                    _print(f"{prefix}\t{c['old_path']} -> {c['path']}")
                else:
                    _print(f"{prefix}\t{c['path']}")
            _print(f"Resumo: {summary['added']} adicionados, {summary['modified']} modificados, {summary['removed']} removidos, {summary['renamed']} renomeados (total {total})")
            if len(shown) < total:
                _print(f"... ({total-len(shown)} restantes; use --limit 0 para ver tudo)")
        return 0
    if args.json:
        _print(json.dumps({"total": total, "shown": len(shown), "changes": shown, "range": label}, ensure_ascii=False))
        return 0
    out = render_diff(repo, shown, unified=getattr(args,'unified',3))
    if len(shown) < total:
        out += f"\n... ({total-len(shown)} arquivos restantes; use --limit 0 para ver tudo)"
    _print(out)
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    repo = find_repository()
    result = restore_snapshot(repo, args.snapshot, force=args.force)
    if args.json:
        _print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    else:
        _print(f"Estado restaurado para snapshot: {result['restored']}")
        if result.get("checkpoint"):
            _print(f"Checkpoint automático criado: {result['checkpoint']}")
        state = get_head_state(repo)
        if state.get("detached"):
            _print("HEAD agora está detached no snapshot restaurado (a referência da branch foi preservada).")
    return 0


def cmd_fsck(args: argparse.Namespace) -> int:
    repo = find_repository()
    result = fsck(repo)
    if isinstance(result, list):
        issues = result
        result = {"ok": len(issues) == 0, "errors": issues, "warnings": [], "unreferenced": [], "recoverable": [], "manual": [], "issues": issues}
    else:
        result = {**result, "issues": result.get("errors", []) + result.get("warnings", [])}
    if args.json:
        _print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1
    if result.get("ok") and not result.get("warnings") and not result.get("unreferenced"):
        _print("Integridade OK. Nenhum problema encontrado.")
        return 0
    if result.get("errors"):
        _print(f"Erros ({len(result['errors'])}):")
        for issue in result["errors"]:
            _print(f"- {issue}")
    if result.get("warnings"):
        _print(f"Avisos ({len(result['warnings'])}):")
        for issue in result["warnings"]:
            _print(f"- {issue}")
    if result.get("unreferenced"):
        _print(f"Objetos não referenciados ({len(result['unreferenced'])}):")
        for issue in result["unreferenced"][:50]:
            _print(f"- {issue}")
    if result.get("recoverable"):
        _print("Recuperáveis automaticamente (ou limpeza):")
        for issue in result["recoverable"]:
            _print(f"- {issue}")
    if result.get("manual"):
        _print("Exigem intervenção manual:")
        for issue in result["manual"]:
            _print(f"- {issue}")
    return 0 if result.get("ok") else 1


def cmd_recover(args: argparse.Namespace) -> int:
    repo = find_repository()
    result = recover(repo)
    if args.json:
        _print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1
    _print("Recuperação concluída." if result.get("ok") else "Recuperação concluída com pendências.")
    for a in result.get("actions", []):
        _print(f"- ação: {a}")
    for w in result.get("warnings", []):
        _print(f"- aviso: {w}")
    for e in result.get("errors", []):
        _print(f"- erro: {e}")
    if not (result.get("actions") or result.get("warnings") or result.get("errors")):
        _print("Nenhuma ação necessária.")
    return 0 if result.get("ok") else 1


def cmd_config(args: argparse.Namespace) -> int:
    repo = find_repository()
    cfg = load_config(repo)
    if args.list:
        if args.json:
            _print(json.dumps(cfg, ensure_ascii=False))
        else:
            for k, v in cfg.items():
                _print(f"{k}={v}")
        return 0
    if args.get:
        if args.get not in cfg:
            raise CazzoError(f"Chave de configuração não encontrada: {args.get}")
        val = cfg[args.get]
        if args.json:
            _print(json.dumps({args.get: val}, ensure_ascii=False))
        else:
            _print(str(val))
        return 0
    if args.set:
        key, value = args.set
        try:
            parsed = json.loads(value)
        except Exception:
            parsed = value
        cfg[key] = parsed
        save_config(repo, cfg)
        if args.json:
            _print(json.dumps({"ok": True, key: parsed}, ensure_ascii=False))
        else:
            _print(f"Configuração atualizada: {key}")
        return 0
    raise CazzoError("Use --list, --get CHAVE ou --set CHAVE VALOR.")


def cmd_checkout(args: argparse.Namespace) -> int:
    repo = find_repository()
    from cazzo.core.engine import checkout_ref
    r = checkout_ref(repo, args.ref, force=args.force)
    if args.json:
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False))
    else:
        if r.get('detached'):
            _print(f"HEAD detached em {str(r.get('snapshot',''))[:12]} ({r.get('kind')}:{r.get('ref')})")
        else:
            _print(f"Branch atual: {r.get('branch')}")
    return 0


def cmd_branch(args: argparse.Namespace) -> int:
    repo = find_repository()
    action = args.action
    if action == "list":
        data = list_branches(repo)
        if args.json:
            _print(json.dumps(data, ensure_ascii=False))
        else:
            for b in data["branches"]:
                cur = (b["name"] == data.get("current") and not data.get("detached"))
                mark = "*" if cur else " "
                extra = " (default)" if b["name"] == data.get("default") else ""
                _print(f"{mark} {b['name']}{extra}")
            if not data["branches"]:
                _print("(nenhuma branch)")
        return 0
    if action == "create":
        if not args.name:
            raise CazzoError("Informe o nome da branch.")
        r = create_branch(repo, args.name)
        _print(json.dumps(r, ensure_ascii=False) if args.json else f"Branch criada: {r['name']}")
        return 0
    if action == "switch":
        if not args.name:
            raise CazzoError("Informe o nome da branch.")
        r = switch_branch(repo, args.name, force=args.force)
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False) if args.json else f"Branch atual: {r['branch']}")
        return 0
    if action == "delete":
        if not args.name:
            raise CazzoError("Informe o nome da branch.")
        r = delete_branch(repo, args.name, force=args.force)
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False) if args.json else f"Branch removida: {r['deleted']}")
        return 0
    if action == "rename":
        if not args.name or not args.new_name:
            raise CazzoError("Informe o nome antigo e o novo nome.")
        r = rename_branch(repo, args.name, args.new_name)
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False) if args.json else f"Branch renomeada: {r['old']} -> {r['new']}")
        return 0
    if action == "show":
        if not args.name:
            raise CazzoError("Informe o nome da branch.")
        r = show_branch(repo, args.name)
        _print(json.dumps(r, ensure_ascii=False) if args.json else f"Branch: {r['name']}\nSnapshot: {r.get('snapshot') or '(nenhum)'}\nAtual: {'sim' if r.get('current') else 'não'}\nPadrão: {'sim' if r.get('default') else 'não'}")
        return 0
    raise CazzoError("Ação de branch inválida.")


def cmd_tag(args: argparse.Namespace) -> int:
    repo = find_repository()
    action = args.action
    if action == "list":
        tags = list_tags(repo)
        _print(json.dumps(tags, ensure_ascii=False) if args.json else ("\n".join([f"{t['name']}\t{t.get('type')}\t{(t.get('snapshot') or '')[:12]}" for t in tags]) or "(nenhuma tag)"))
        return 0
    if action == "create":
        if not args.name:
            raise CazzoError("Uso: cazzo tag create <nome> [snapshot|commit] [--annotated --message ...]")
        target = args.snapshot
        if not target:
            from cazzo.core.engine import get_head_snapshot_id
            target = get_head_snapshot_id(repo)
        if not target:
            raise CazzoError("Nenhum snapshot/commit para marcar (HEAD vazio). Informe um alvo.")
        r = create_tag(repo, args.name, target, annotated=args.annotated, message=args.message)
        _print(json.dumps(r, ensure_ascii=False) if args.json else f"Tag criada: {r['name']} -> {str(r.get('snapshot',''))[:12]}")
        return 0
    if action == "show":
        if not args.name:
            raise CazzoError("Informe o nome da tag.")
        r = show_tag(repo, args.name)
        _print(json.dumps(r, ensure_ascii=False) if args.json else json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    if action == "delete":
        if not args.name:
            raise CazzoError("Informe o nome da tag.")
        r = delete_tag(repo, args.name)
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False) if args.json else f"Tag removida: {r['deleted']}")
        return 0
    raise CazzoError("Ação de tag inválida.")


def cmd_shelf(args: argparse.Namespace) -> int:
    repo = find_repository()
    action = args.action
    if action == "save":
        r = shelf_save(repo, args.description or "", author=args.author)
        _print(json.dumps(r, ensure_ascii=False) if args.json else f"Shelf salva: {r['id']}")
        return 0
    if action == "list":
        items = list_shelves(repo)
        _print(json.dumps(items, ensure_ascii=False) if args.json else ("\n".join([f"{i['id']}\t{i.get('created_at','')}\t{i.get('description','')}" for i in items]) or "(nenhuma shelf)"))
        return 0
    if action == "show":
        if not args.id:
            raise CazzoError("Informe o id da shelf.")
        r = show_shelf(repo, args.id)
        _print(json.dumps(r, ensure_ascii=False) if args.json else json.dumps(r, ensure_ascii=False, indent=2))
        return 0
    if action == "apply":
        if not args.id:
            raise CazzoError("Informe o id da shelf.")
        r = shelf_apply(repo, args.id, pop=False)
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False) if args.json else f"Shelf aplicada: {r['applied']}")
        return 0
    if action == "pop":
        if not args.id:
            raise CazzoError("Informe o id da shelf.")
        r = shelf_apply(repo, args.id, pop=True)
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False) if args.json else f"Shelf aplicada e removida: {r['applied']}")
        return 0
    if action == "delete":
        if not args.id:
            raise CazzoError("Informe o id da shelf.")
        r = shelf_delete(repo, args.id)
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False) if args.json else f"Shelf removida: {r['deleted']}")
        return 0
    raise CazzoError("Ação de shelf inválida.")


def cmd_merge(args: argparse.Namespace) -> int:
    repo = find_repository()
    action = args.action
    if action == "run":
        if not args.source:
            raise CazzoError("Informe a branch/origem para merge.")
        r = start_merge(repo, args.source, no_commit=bool(getattr(args,'no_commit',False)), message=getattr(args,'message',None))
        if args.json:
            _print(json.dumps(r, ensure_ascii=False))
        else:
            if r.get("noop"):
                _print("Nada para mesclar.")
            elif r.get("merged"):
                _print(f"Merge concluído: {r.get('snapshot')}")
            else:
                conflicts = r.get("conflicts", [])
                _print("Merge iniciado.")
                _print(f"Conflitos encontrados: {len(conflicts)}")
                for c in conflicts:
                    _print(f"[CONFLICT] {c}")
                _print("")
                _print("Execute:")
                _print("  cazzo merge status")
                _print("  cazzo merge resolve <arquivo> --ours")
                _print("  cazzo merge resolve <arquivo> --theirs")
                _print("  cazzo merge resolve <arquivo> --manual")
                _print("  cazzo merge abort")
                _print("  cazzo merge continue")
        return 0 if not r.get("conflicts") else 1
    if action == "status":
        r = merge_status(repo)
        _print(json.dumps(r, ensure_ascii=False) if args.json else (("Merge em andamento\n" + json.dumps(r, ensure_ascii=False, indent=2)) if r.get("in_progress") else "Nenhum merge em andamento."))
        return 0
    if action == "resolve":
        if not args.path:
            raise CazzoError("Informe o arquivo.")
        r = merge_resolve(repo, args.path, ours=args.ours, theirs=args.theirs, manual=args.manual)
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False) if args.json else f"Conflito resolvido: {r['resolved']}")
        return 0
    if action == "abort":
        r = merge_abort(repo)
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False) if args.json else "Merge abortado.")
        return 0
    if action == "continue":
        r = merge_continue(repo)
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False) if args.json else f"Merge concluído: {r.get('snapshot')}")
        return 0
    raise CazzoError("Ação de merge inválida.")


def cmd_add(args: argparse.Namespace) -> int:
    repo = find_repository()
    from cazzo.core.engine import add_paths
    paths = args.paths or []
    all_mode = bool(getattr(args, 'all', False))
    if not paths and not all_mode:
        raise CazzoError("Informe caminhos para adicionar, ou use -A/--all.")
    r = add_paths(repo, paths, all_mode=all_mode, dry_run=args.dry_run)
    if args.json:
        _print(json.dumps({"ok": True, **r}, ensure_ascii=False))
    else:
        if r.get('dry_run'):
            _print("Dry-run:")
        for p in r.get('staged', []):
            _print(f"staged: {p}")
        for p in r.get('staged_deletes', []):
            _print(f"staged (delete): {p}")
        if not r.get('staged') and not r.get('staged_deletes'):
            _print("Nada para adicionar.")
    return 0


def cmd_commit(args: argparse.Namespace) -> int:
    repo = find_repository()
    from cazzo.core.engine import create_commit
    if not args.message:
        raise CazzoError("Informe a mensagem do commit com -m/--message.")
    snap_id = create_commit(repo, args.message, author=args.author)
    if args.json:
        _print(json.dumps({"ok": True, "snapshot": snap_id, "message": args.message}, ensure_ascii=False))
    else:
        _print(f"Commit criado: {snap_id}")
    return 0


def cmd_note(args: argparse.Namespace) -> int:
    repo = find_repository()
    from cazzo.core.phase2 import add_note
    r = add_note(repo, args.snapshot, args.text)
    _print(json.dumps(r, ensure_ascii=False) if args.json else f"Nota adicionada ao snapshot {r['snapshot']}")
    return 0


def cmd_notes(args: argparse.Namespace) -> int:
    repo = find_repository()
    from cazzo.core.phase2 import list_notes
    items = list_notes(repo, args.snapshot)
    _print(json.dumps(items, ensure_ascii=False) if args.json else ("\n".join([f"- [{i.get('created_at')}] {i.get('author')}: {i.get('text')}" for i in items]) or "(sem notas)"))
    return 0


def cmd_patch(args: argparse.Namespace) -> int:
    repo = find_repository() if args.action in ('create','apply') else None
    from cazzo.core.patch import create_patch, inspect_patch, verify_patch, apply_patch
    if args.action == 'create':
        r = create_patch(repo, staged=bool(args.staged), output=args.output)
        if args.json:
            _print(json.dumps({"ok": True, "changes": len(r.get('changes',[])), "output": args.output}, ensure_ascii=False))
        else:
            _print(f"Patch criado: {args.output or '(stdout json omitido)'} ({len(r.get('changes',[]))} mudanças)")
            if not args.output:
                _print(json.dumps(r, ensure_ascii=False))
        return 0
    if args.action == 'inspect':
        r = inspect_patch(args.file)
        _print(json.dumps(r, ensure_ascii=False, indent=2) if not args.json else json.dumps(r, ensure_ascii=False))
        return 0
    if args.action == 'verify':
        r = verify_patch(args.file)
        _print(json.dumps(r, ensure_ascii=False) if args.json else ("Patch OK" if r['ok'] else "Patch inválido:\n- " + "\n- ".join(r['errors'])))
        return 0 if r['ok'] else 1
    if args.action == 'apply':
        r = apply_patch(repo, args.file)
        _print(json.dumps(r, ensure_ascii=False) if args.json else f"Patch aplicado ({r['changes']} mudanças)")
        return 0
    raise CazzoError("Ação de patch inválida.")



def cmd_check_ignore(args: argparse.Namespace) -> int:
    repo = find_repository()
    from cazzo.core.ignore import load_ignore_rules, explain_ignore
    rules = load_ignore_rules(repo.root)
    target = args.path.replace('\\', '/')
    if target.startswith('./'):
        target = target[2:]
    target = target.lstrip('/')
    abs_p = repo.root / target
    is_dir = abs_p.exists() and abs_p.is_dir()
    res = explain_ignore(target, rules, is_dir=is_dir)
    payload = {
        "path": target,
        "ignored": bool(res.ignored),
        "source": getattr(res.matched_rule, 'source', None) if res.matched_rule else None,
        "rule": getattr(res.matched_rule, 'raw', None) if res.matched_rule else None,
        "negated": bool(getattr(res, 'negated', False)),
        "line": getattr(res.matched_rule, 'lineno', None) if res.matched_rule else None,
    }
    if args.verbose:
        payload["matches"] = [
            {"source": r.source, "line": r.lineno, "rule": r.raw, "negated": r.negated, "dir_only": r.dir_only}
            for r in getattr(res, 'matches', [])
        ]
    if args.json:
        _print(json.dumps(payload, ensure_ascii=False))
        return 0
    if res.ignored:
        src = payload["source"] or "builtin"
        rule = payload["rule"] or ".cazzo/"
        line = payload["line"]
        where = f"{src}:{line}" if line else src
        _print(f"Ignorado: {target}")
        _print(f"Origem: {where}")
        _print(f"Regra: {rule}")
        if payload["negated"]:
            _print("Negacao: sim")
    else:
        _print(f"Nao ignorado: {target}")
        if res.matched_rule and payload["negated"]:
            src = payload["source"] or "?"
            line = payload["line"]
            where = f"{src}:{line}" if line else src
            _print(f"Ultima correspondencia: {where}")
            _print(f"Regra: {payload['rule']}")
            _print("Decisao: re-incluido por negacao")
    if args.verbose:
        matches = payload.get("matches", [])
        if matches:
            _print("Correspondencias (ordem):")
            for m in matches:
                neg = " (negacao)" if m["negated"] else ""
                _print(f"- {m['source']}:{m['line']}: {m['rule']}{neg}")
        else:
            _print("Correspondencias: nenhuma")
    return 0


def cmd_remote(args: argparse.Namespace) -> int:
    repo = find_repository()
    action = args.action
    # positional args are parsed as name,url,old_name,new_name in order
    p1 = args.name
    p2 = args.url
    p3 = args.old_name
    p4 = args.new_name
    if action in (None, 'list'):
        remotes = _list_remotes(repo)
        if args.json:
            _print(json.dumps({"remotes": remotes}, ensure_ascii=False))
        else:
            if not remotes:
                _print("Nenhum remote configurado.")
            for r in remotes:
                _print(f"{r.get('name')}\t{r.get('url')}")
        return 0
    if action == 'add':
        if not p1 or not p2:
            raise CazzoError("Uso: cazzo remote add <name> <url>")
        r = _add_remote(repo, p1, p2)
        _print(f"Remote adicionado: {r['name']} -> {r['url']}")
        return 0
    if action == 'remove':
        if not p1:
            raise CazzoError("Uso: cazzo remote remove <name>")
        r = _remove_remote(repo, p1)
        _print(f"Remote removido: {r['name']}")
        return 0
    if action == 'rename':
        old_name = p1
        new_name = p2
        if not old_name or not new_name:
            raise CazzoError("Uso: cazzo remote rename <old> <new>")
        r = _rename_remote(repo, old_name, new_name)
        _print(f"Remote renomeado: {old_name} -> {r['name']}")
        return 0
    if action == 'show':
        if not p1:
            raise CazzoError("Uso: cazzo remote show <name>")
        r = _get_remote(repo, p1)
        if args.json:
            _print(json.dumps(r, ensure_ascii=False))
        else:
            _print(f"Name: {r.get('name')}")
            _print(f"URL: {r.get('url')}")
        return 0
    if action == 'set-url':
        if not p1 or not p2:
            raise CazzoError("Uso: cazzo remote set-url <name> <url>")
        r = _set_remote_url(repo, p1, p2)
        _print(f"Remote atualizado: {r['name']} -> {r['url']}")
        return 0
    raise CazzoError(f"A??o de remote inv?lida: {action}")


def cmd_login(args: argparse.Namespace) -> int:
    import getpass
    server = args.server.rstrip('/')
    username = args.username or input('Username: ').strip()
    password = args.password or getpass.getpass('Password: ')
    data = _remote_login(server, username, password)
    user = data.get('user') or {}
    _print(f"Autenticado em {server} como {user.get('username', username)}.")
    return 0


def cmd_logout(args: argparse.Namespace) -> int:
    server = args.server.rstrip('/')
    _remote_logout(server)
    _print(f"Sess?o removida para {server}.")
    return 0


def cmd_whoami(args: argparse.Namespace) -> int:
    server = args.server.rstrip('/')
    data = _remote_whoami(server)
    if not data.get('authenticated'):
        _print(f"N?o autenticado em {server}.")
        return 1
    user = data.get('user') or {}
    _print(f"Servidor: {server}")
    _print(f"Usu?rio: {user.get('username')}")
    if user.get('display_name'):
        _print(f"Nome: {user.get('display_name')}")
    _print(f"Admin: {'sim' if user.get('is_admin') else 'n?o'}")
    return 0


def cmd_clone(args: argparse.Namespace) -> int:
    from cazzo.cli_app.progress import ProgressReporter
    progress = ProgressReporter()
    _err("Cazzo Clone")
    _err("")
    _err("Connecting to remote...")
    res = _remote_clone(args.url, args.path, progress=progress)
    _err("")
    _err("Clone completed successfully.")
    _print(f"Clone concluído em {res.get('path')}")
    return 0


def cmd_fetch(args: argparse.Namespace) -> int:
    from cazzo.cli_app.progress import ProgressReporter
    repo = find_repository()
    progress = ProgressReporter()
    _err("Cazzo Fetch")
    _err("")
    _err("Connecting to remote...")
    res = _remote_fetch(repo, args.remote, branch=args.branch, progress=progress)
    d = res.get('downloaded', {})
    _err("")
    _err("Fetch completed successfully.")
    _print(f"Fetch concluído de {args.remote}. objetos: snapshots={d.get('snapshots',0)} trees={d.get('trees',0)} blobs={d.get('blobs',0)}")
    return 0


def cmd_push(args: argparse.Namespace) -> int:
    from cazzo.cli_app.progress import ProgressReporter
    repo = find_repository()
    progress = ProgressReporter()
    _err("Cazzo Push")
    _err("")
    _err("Connecting to remote...")
    res = _remote_push(repo, args.remote, branch=args.branch, progress=progress)
    u = res.get('uploaded', {})
    _err("")
    _err("Push completed successfully.")
    _print(f"Push concluído para {args.remote} ({res.get('branch')}). novos objetos: snapshots={u.get('snapshots',0)} trees={u.get('trees',0)} blobs={u.get('blobs',0)}")
    return 0


def cmd_pull(args: argparse.Namespace) -> int:
    from cazzo.cli_app.progress import ProgressReporter
    repo = find_repository()
    progress = ProgressReporter()
    _err("Cazzo Pull")
    _err("")
    _err("Connecting to remote...")
    res = _remote_pull(repo, args.remote, branch=args.branch, progress=progress)
    _err("")
    if res.get('updated'):
        _err("Pull completed successfully.")
        _print(f"Pull concluído. {res.get('branch')} atualizado para {str(res.get('to',''))[:12]}")
    else:
        _err("Pull completed successfully (already up to date).")
        _print(f"Pull concluído. Sem atualização ({res.get('reason','up_to_date')}).")
    return 0
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cazzo", description="Leafole Cazzo - controle de versões distribuído")
    parser.add_argument("--version", action="version", version=f"cazzo {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Inicializa um repositório .cazzo")
    p_init.add_argument("path", nargs="?")
    p_init.add_argument("--branch", default="main")
    p_init.add_argument("--json", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_status = sub.add_parser("status", help="Mostra alterações pendentes")
    p_status.add_argument("--short", action="store_true")
    p_status.add_argument("--json", action="store_true")
    p_status.set_defaults(func=cmd_status)

    p_snap = sub.add_parser("snapshot", help="Cria um snapshot do estado atual")
    p_snap.add_argument("message")
    p_snap.add_argument("--author")
    p_snap.add_argument("--json", action="store_true")
    p_snap.set_defaults(func=cmd_snapshot)

    p_log = sub.add_parser("log", help="Mostra o histórico de snapshots")
    p_log.add_argument("--limit", type=int, default=50)
    p_log.add_argument("--graph", action="store_true")
    p_log.add_argument("--ascii", action="store_true", help="Usa saída ASCII para grafo")
    p_log.add_argument("--search")
    p_log.add_argument("--author")
    p_log.add_argument("--since")
    p_log.add_argument("--until")
    p_log.add_argument("--file")
    p_log.add_argument("--cursor")
    p_log.add_argument("--json", action="store_true")
    p_log.set_defaults(func=cmd_log)

    p_diff = sub.add_parser("diff", help="Mostra diferenças (working tree, índice, commits/branches/tags)")
    p_diff.add_argument("refs", nargs="*", help="Opcional: [ref] ou [ref_a ref_b] (ou caminho para filtro)")
    p_diff.add_argument("--file", dest='file')
    p_diff.add_argument("--staged", action="store_true", help="Compara índice vs HEAD")
    p_diff.add_argument("--cached", action="store_true", help="Alias de --staged")
    p_diff.add_argument("--name-only", action="store_true")
    p_diff.add_argument("--stat", action="store_true")
    p_diff.add_argument("--summary", action="store_true")
    p_diff.add_argument("--unified", type=int, default=3)
    p_diff.add_argument("--limit", type=int, default=0)
    p_diff.add_argument("--json", action="store_true")
    p_diff.set_defaults(func=cmd_diff)

    p_restore = sub.add_parser("restore", help="Restaura o diretório de trabalho para um snapshot (não move a branch)")
    p_restore.add_argument("snapshot")
    p_restore.add_argument("--force", action="store_true")
    p_restore.add_argument("--json", action="store_true")
    p_restore.set_defaults(func=cmd_restore)

    p_checkout = sub.add_parser("checkout", help="Alterna para branch, tag ou snapshot")
    p_checkout.add_argument("ref")
    p_checkout.add_argument("--force", action="store_true")
    p_checkout.add_argument("--json", action="store_true")
    p_checkout.set_defaults(func=cmd_checkout)

    p_fsck = sub.add_parser("fsck", help="Verifica integridade do repositório")
    p_fsck.add_argument("--json", action="store_true")
    p_fsck.set_defaults(func=cmd_fsck)

    p_recover = sub.add_parser("recover", help="Recupera operações interrompidas e limpa temporários seguros")
    p_recover.add_argument("--json", action="store_true")
    p_recover.set_defaults(func=cmd_recover)

    p_config = sub.add_parser("config", help="Lê ou altera configurações")
    p_config.add_argument("--list", action="store_true")
    p_config.add_argument("--get")
    p_config.add_argument("--set", nargs=2, metavar=("CHAVE", "VALOR"))
    p_config.add_argument("--json", action="store_true")
    p_config.set_defaults(func=cmd_config)

    p_branch = sub.add_parser("branch", help="Gerencia branches")
    p_branch.add_argument("action", choices=["list", "create", "switch", "delete", "rename", "show"])
    p_branch.add_argument("name", nargs="?")
    p_branch.add_argument("new_name", nargs="?")
    p_branch.add_argument("--force", action="store_true")
    p_branch.add_argument("--json", action="store_true")
    p_branch.set_defaults(func=cmd_branch)

    p_tag = sub.add_parser("tag", help="Gerencia tags")
    p_tag.add_argument("action", nargs="?", default="list", choices=["list", "create", "show", "delete"])
    p_tag.add_argument("name", nargs="?")
    p_tag.add_argument("snapshot", nargs="?")
    p_tag.add_argument("--annotated", action="store_true")
    p_tag.add_argument("--message")
    p_tag.add_argument("--json", action="store_true")
    p_tag.set_defaults(func=cmd_tag)

    p_shelf = sub.add_parser("shelf", help="Gerencia shelves")
    p_shelf.add_argument("action", choices=["save", "list", "show", "apply", "pop", "delete"])
    p_shelf.add_argument("description_or_id", nargs="?")
    p_shelf.add_argument("--author")
    p_shelf.add_argument("--json", action="store_true")
    p_shelf.set_defaults(func=cmd_shelf)

    p_merge = sub.add_parser("merge", help="Merge de branches/snapshots")
    p_merge.add_argument("action", help="run/status/resolve/abort/continue ou nome da branch de origem")
    p_merge.add_argument("source_or_path", nargs="?")
    p_merge.add_argument("--ours", action="store_true")
    p_merge.add_argument("--theirs", action="store_true")
    p_merge.add_argument("--manual", action="store_true")
    p_merge.add_argument("--no-commit", dest='no_commit', action="store_true")
    p_merge.add_argument("--message", "-m", dest='message')
    p_merge.add_argument("--json", action="store_true")
    p_merge.set_defaults(func=cmd_merge)

    p_add = sub.add_parser("add", help="Adiciona arquivos ao índice (staging)")
    p_add.add_argument("paths", nargs="*")
    p_add.add_argument("-A", "--all", dest="all", action="store_true")
    p_add.add_argument("--dry-run", action="store_true")
    p_add.add_argument("--json", action="store_true")
    p_add.set_defaults(func=cmd_add)

    p_commit = sub.add_parser("commit", help="Cria um commit a partir do índice")
    p_commit.add_argument("-m", "--message")
    p_commit.add_argument("--author")
    p_commit.add_argument("--json", action="store_true")
    p_commit.set_defaults(func=cmd_commit)

    p_note = sub.add_parser('note', help='Adiciona anotação a um snapshot')
    p_note.add_argument('snapshot')
    p_note.add_argument('text')
    p_note.add_argument('--json', action='store_true')
    p_note.set_defaults(func=cmd_note)

    p_notes = sub.add_parser('notes', help='Lista anotações de um snapshot')
    p_notes.add_argument('snapshot')
    p_notes.add_argument('--json', action='store_true')
    p_notes.set_defaults(func=cmd_notes)

    p_patch = sub.add_parser('patch', help='Patches nativos do Cazzo')
    p_patch.add_argument('action', choices=['create','inspect','apply','verify'])
    p_patch.add_argument('file', nargs='?')
    p_patch.add_argument('--staged', action='store_true')
    p_patch.add_argument('--output')
    p_patch.add_argument('--json', action='store_true')
    p_patch.set_defaults(func=cmd_patch)

    p_ci = sub.add_parser('check-ignore', help='Diagnostica regras de ignore para um caminho')
    p_ci.add_argument('path')
    p_ci.add_argument('--verbose', action='store_true')
    p_ci.add_argument('--json', action='store_true')
    p_ci.set_defaults(func=cmd_check_ignore)


    p_remote = sub.add_parser("remote", help="Gerenciar remotes")
    p_remote.add_argument("action", nargs="?", choices=["add", "remove", "rename", "list", "show", "set-url"])
    p_remote.add_argument("name", nargs="?")
    p_remote.add_argument("url", nargs="?")
    p_remote.add_argument("old_name", nargs="?")
    p_remote.add_argument("new_name", nargs="?")
    p_remote.add_argument("--json", action="store_true")
    p_remote.set_defaults(func=cmd_remote)

    p_login = sub.add_parser("login", help="Autenticar no servidor remoto")
    p_login.add_argument("server")
    p_login.add_argument("--username")
    p_login.add_argument("--password")
    p_login.set_defaults(func=cmd_login)

    p_logout = sub.add_parser("logout", help="Remover sess?o local do servidor")
    p_logout.add_argument("server")
    p_logout.set_defaults(func=cmd_logout)

    p_whoami = sub.add_parser("whoami", help="Mostrar usu?rio autenticado")
    p_whoami.add_argument("server")
    p_whoami.set_defaults(func=cmd_whoami)

    p_clone = sub.add_parser("clone", help="Clonar reposit?rio remoto")
    p_clone.add_argument("url")
    p_clone.add_argument("path", nargs="?")
    p_clone.set_defaults(func=cmd_clone)

    p_fetch = sub.add_parser("fetch", help="Buscar objetos/refs do remote")
    p_fetch.add_argument("remote", nargs="?", default="origin")
    p_fetch.add_argument("branch", nargs="?")
    p_fetch.set_defaults(func=cmd_fetch)

    p_push = sub.add_parser("push", help="Enviar objetos/refs para remote")
    p_push.add_argument("remote", nargs="?", default="origin")
    p_push.add_argument("branch", nargs="?")
    p_push.set_defaults(func=cmd_push)

    p_pull = sub.add_parser("pull", help="Fetch + atualiza??o fast-forward")
    p_pull.add_argument("remote", nargs="?", default="origin")
    p_pull.add_argument("branch", nargs="?")
    p_pull.set_defaults(func=cmd_pull)
    return parser


def main(argv: list[str] | None = None) -> int:
    debug_log(f'cli:start argv={argv if argv is not None else sys.argv[1:]}')
    parser = build_parser()
    args = parser.parse_args(argv)
    debug_log(f'cli:command={getattr(args, "command", None)}')
    # normalize shelf/merge positional
    if getattr(args, "command", None) == "shelf":
        if args.action == "save":
            args.description = args.description_or_id
            args.id = None
        else:
            args.id = args.description_or_id
            args.description = None
    if getattr(args, "command", None) == "merge":
        known = {"run", "status", "resolve", "abort", "continue"}
        if args.action not in known:
            # shorthand: cazzo merge <source>
            args.source = args.action
            args.action = "run"
            args.path = None
        elif args.action == "run":
            args.source = args.source_or_path
            args.path = None
        elif args.action == "resolve":
            args.path = args.source_or_path
            args.source = None
        else:
            args.source = None
            args.path = None
    try:
        return args.func(args)
    except CazzoError as e:
        _err(f"Erro: {e}")
        return 2
    except KeyboardInterrupt:
        _err("Interrompido.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
