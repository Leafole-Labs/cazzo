from __future__ import annotations

import argparse
from cazzo_server import __version__
from cazzo_server.config import ServerConfig
from cazzo_server.app import serve


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="cazzo-server", description="Cazzo server")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_start = sub.add_parser("start")
    p_start.add_argument("--host")
    p_start.add_argument("--port", type=int)
    p_start.add_argument("--data-dir")
    p_start.add_argument("--config")

    p_check = sub.add_parser("check")
    p_check.add_argument("--config")

    sub.add_parser("version")

    p_repo = sub.add_parser("repo")
    repo_sub = p_repo.add_subparsers(dest="repo_cmd", required=True)
    p_purge = repo_sub.add_parser("purge-deleted")
    p_purge.add_argument("--id", required=True)
    p_purge.add_argument("--confirm-name", required=True)
    p_purge.add_argument("--config")
    p_purge.add_argument("--data-dir")

    p_user = sub.add_parser("user")
    user_sub = p_user.add_subparsers(dest="user_cmd", required=True)
    p_ca = user_sub.add_parser("create-admin")
    p_ca.add_argument("--config")
    p_ca.add_argument("--data-dir")
    p_ca.add_argument("--username")
    p_cu = user_sub.add_parser("create")
    p_cu.add_argument("--config")
    p_cu.add_argument("--data-dir")
    p_cu.add_argument("--username")
    p_cu.add_argument("--admin", action="store_true")
    p_ul = user_sub.add_parser("list")
    p_ul.add_argument("--config")
    p_ul.add_argument("--data-dir")
    p_dis = user_sub.add_parser("disable")
    p_dis.add_argument("username")
    p_dis.add_argument("--config")
    p_dis.add_argument("--data-dir")
    p_en = user_sub.add_parser("enable")
    p_en.add_argument("username")
    p_en.add_argument("--config")
    p_en.add_argument("--data-dir")

    args = parser.parse_args(argv)
    if args.cmd == "version":
        print(f"cazzo-server {__version__}")
        return 0
    if args.cmd == "check":
        cfg = ServerConfig.load(args.config)
        p = cfg.ensure_data_dir()
        print(f"OK config host={cfg.host} port={cfg.port} data_dir={p}")
        return 0
    if args.cmd == "start":
        cfg = ServerConfig.load(args.config)
        if args.host:
            cfg.host = args.host
        if args.port:
            cfg.port = args.port
        if args.data_dir:
            cfg.data_dir = args.data_dir
        cfg.ensure_data_dir()
        serve(cfg)
        return 0
    if args.cmd == "repo":
        from cazzo_server.repositories.manager import purge_deleted_repository, RepoError
        cfg = ServerConfig.load(getattr(args, 'config', None))
        if getattr(args, 'data_dir', None):
            cfg.data_dir = args.data_dir
        db = cfg.db_path()
        repos_root = cfg.ensure_data_dir() / 'repositories'
        try:
            if args.repo_cmd == 'purge-deleted':
                # local server CLI runs as trusted local admin context
                actor = {'id': 'local-admin', 'is_admin': 1}
                r = purge_deleted_repository(db, repos_root, actor=actor, repo_id=args.id, confirm_name=args.confirm_name)
                print(f"Repo purgado: {r['id']} (filesystem_removed={r['filesystem_removed']})")
                return 0
        except RepoError as e:
            print(f'Erro: {e}')
            return 2
    if args.cmd == "user":
        from cazzo_server.users.manager import create_user, list_users, set_user_active, AuthError
        import getpass
        cfg = ServerConfig.load(getattr(args, 'config', None))
        if getattr(args, 'data_dir', None):
            cfg.data_dir = args.data_dir
        db = cfg.db_path()
        try:
            if args.user_cmd in ('create-admin','create'):
                if args.user_cmd == 'create-admin':
                    existing_admins = [u for u in list_users(db) if u.get('is_admin')]
                    if existing_admins:
                        print('Erro: já existe administrador. Criação de admin inicial bloqueada para evitar duplicidade acidental.')
                        return 2
                username = args.username or input('Username: ').strip()
                pw = getpass.getpass('Senha: ')
                pw2 = getpass.getpass('Confirmar senha: ')
                if pw != pw2:
                    print('Erro: senhas não conferem.')
                    return 2
                user = create_user(db, username, pw, is_admin=(args.user_cmd == 'create-admin' or bool(getattr(args,'admin',False))))
                print(f"Usuário criado: {user['username']} (admin={bool(user['is_admin'])})")
                return 0
            if args.user_cmd == 'list':
                for u in list_users(db):
                    print(f"{u['username']}\tadmin={bool(u['is_admin'])}\tactive={bool(u['is_active'])}")
                return 0
            if args.user_cmd == 'disable':
                u = set_user_active(db, args.username, False)
                print(f"Usuário desativado: {u['username']}")
                return 0
            if args.user_cmd == 'enable':
                u = set_user_active(db, args.username, True)
                print(f"Usuário ativado: {u['username']}")
                return 0
        except AuthError as e:
            print(f'Erro: {e}')
            return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
