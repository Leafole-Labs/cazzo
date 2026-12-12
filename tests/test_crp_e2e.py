import json, os, subprocess, sys, threading, time, shutil
from http.server import ThreadingHTTPServer
from pathlib import Path

# This file is a pytest test but also keeps helpers local.
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'server' / 'src'))
sys.path.insert(0, str(ROOT / 'src'))

pytest.importorskip('argon2')
cazzo_server = pytest.importorskip('cazzo_server')
from cazzo_server.config import ServerConfig
from cazzo_server.app import Handler
from cazzo_server.database import init_db
from cazzo_server.users.manager import create_initial_admin, create_user, authenticate
from cazzo_server.repositories.manager import create_repository


def run_cazzo(cwd: Path, *args: str, env_extra=None, check=True):
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / 'src')
    env['PYTHONPATH'] = src + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    if env_extra:
        env.update(env_extra)
    cmd = [sys.executable, '-m', 'cazzo', *args]
    r = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"cmd failed: {cmd}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}")
    return r


def start_server(tmp_path: Path):
    cfg = ServerConfig()
    cfg.data_dir = str(tmp_path / 'server-data')
    cfg.host = '127.0.0.1'
    cfg.port = 0
    cfg.ensure_data_dir()
    init_db(cfg.db_path())
    Handler.config = cfg
    httpd = ThreadingHTTPServer((cfg.host, 0), Handler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    time.sleep(0.05)
    host, port = httpd.server_address
    return httpd, cfg, f'http://{host}:{port}'


def test_crp_e2e_push_clone_pull(tmp_path: Path):
    httpd, cfg, base = start_server(tmp_path)
    env = {'CAZZO_HOME': str(tmp_path / 'cazzo-home')}
    try:
        # 1-4 setup server
        admin = create_initial_admin(cfg.db_path(), 'admin', 'password123')
        alice = create_user(cfg.db_path(), 'alice', 'password123')
        # create hosted repo owned by alice
        repo_meta = create_repository(cfg.db_path(), cfg.ensure_data_dir() / 'repositories', owner=alice, name='demo', visibility='private', default_branch='main')
        repo_id = repo_meta['id']

        # 5 create local repo A
        a = tmp_path / 'repo-a'
        a.mkdir()
        run_cazzo(a, 'init', env_extra=env)
        (a / 'hello.txt').write_text('hello\n', encoding='utf-8')
        run_cazzo(a, 'add', '.', env_extra=env)
        run_cazzo(a, 'commit', '-m', 'first', env_extra=env)

        # 7 login
        run_cazzo(a, 'login', base, '--username', 'alice', '--password', 'password123', env_extra=env)

        # 8 add remote and push
        remote_url = f"{base}/alice/demo"
        run_cazzo(a, 'remote', 'add', 'origin', remote_url, env_extra=env)
        r = run_cazzo(a, 'push', 'origin', env_extra=env)
        assert 'Push' in r.stdout

        # 10-11 clone to B
        b = tmp_path / 'repo-b'
        r = run_cazzo(tmp_path, 'clone', remote_url, str(b), env_extra=env)
        assert b.exists()
        assert (b / 'hello.txt').read_text(encoding='utf-8') == 'hello\n'

        # 13 modify B, push
        (b / 'hello.txt').write_text('hello from b\n', encoding='utf-8')
        (b / 'more.txt').write_text('more\n', encoding='utf-8')
        run_cazzo(b, 'add', '.', env_extra=env)
        run_cazzo(b, 'commit', '-m', 'second', env_extra=env)
        # B was cloned so it has origin remote but credentials are in same CAZZO_HOME
        run_cazzo(b, 'push', 'origin', env_extra=env)

        # 15-16 fetch/pull in A
        run_cazzo(a, 'fetch', 'origin', env_extra=env)
        run_cazzo(a, 'pull', 'origin', env_extra=env)

        # 17 verify
        assert (a / 'hello.txt').read_text(encoding='utf-8') == 'hello from b\n'
        assert (a / 'more.txt').read_text(encoding='utf-8') == 'more\n'
        log_a = run_cazzo(a, 'log', '--limit', '10', env_extra=env)
        assert 'second' in log_a.stdout
        assert 'first' in log_a.stdout
    finally:
        httpd.shutdown()
        httpd.server_close()
