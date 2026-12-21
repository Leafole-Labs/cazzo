import os, subprocess, sys, threading, time
from pathlib import Path
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'server' / 'src'))
sys.path.insert(0, str(ROOT / 'src'))

pytest.importorskip('argon2')
from http.server import ThreadingHTTPServer
from cazzo_server.config import ServerConfig
from cazzo_server.app import Handler
from cazzo_server.database import init_db
from cazzo_server.users.manager import create_initial_admin, create_user
from cazzo_server.repositories.manager import create_repository


def run_cazzo(cwd: Path, *args: str, env_extra=None, check=True):
    env = os.environ.copy()
    src = str(ROOT / 'src')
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


def test_e2e_diff_merge_tags_sync(tmp_path: Path):
    httpd, cfg, base = start_server(tmp_path)
    env = {'CAZZO_HOME': str(tmp_path / 'cazzo-home')}
    try:
        create_initial_admin(cfg.db_path(), 'admin', 'password123')
        alice = create_user(cfg.db_path(), 'alice', 'password123')
        create_repository(cfg.db_path(), cfg.ensure_data_dir() / 'repositories', owner=alice, name='demo', visibility='private', default_branch='main')

        a = tmp_path / 'repo-a'
        a.mkdir()
        run_cazzo(a, 'init', env_extra=env)
        (a / 'hello.txt').write_text('hello\n', encoding='utf-8')
        (a / 'shared.txt').write_text('base\n', encoding='utf-8')
        run_cazzo(a, 'add', '.', env_extra=env)
        run_cazzo(a, 'commit', '-m', 'initial', env_extra=env)

        # diff (working vs index) and staged
        (a / 'hello.txt').write_text('hello world\n', encoding='utf-8')
        d = run_cazzo(a, 'diff', '--name-only', env_extra=env)
        assert 'hello.txt' in d.stdout
        run_cazzo(a, 'add', 'hello.txt', env_extra=env)
        ds = run_cazzo(a, 'diff', '--staged', '--name-only', env_extra=env)
        assert 'hello.txt' in ds.stdout
        run_cazzo(a, 'commit', '-m', 'update hello', env_extra=env)

        # two branches with conflicting change on same line
        run_cazzo(a, 'branch', 'create', 'feature', env_extra=env)
        run_cazzo(a, 'branch', 'switch', 'feature', env_extra=env)
        (a / 'feature.txt').write_text('feature\n', encoding='utf-8')
        (a / 'shared.txt').write_text('feature-change\n', encoding='utf-8')
        run_cazzo(a, 'add', '.', env_extra=env)
        run_cazzo(a, 'commit', '-m', 'feature work', env_extra=env)

        run_cazzo(a, 'branch', 'switch', 'main', env_extra=env)
        (a / 'main.txt').write_text('main\n', encoding='utf-8')
        (a / 'shared.txt').write_text('main-change\n', encoding='utf-8')
        run_cazzo(a, 'add', '.', env_extra=env)
        run_cazzo(a, 'commit', '-m', 'main work', env_extra=env)

        # diff between branches
        db = run_cazzo(a, 'diff', '--name-only', 'main', 'feature', env_extra=env)
        assert ('feature.txt' in db.stdout) or ('main.txt' in db.stdout)

        # merge with conflict
        m = run_cazzo(a, 'merge', 'feature', env_extra=env, check=False)
        out = (m.stdout + m.stderr).lower()
        assert ('conflict' in out) or (m.returncode != 0)

        # resolve conflict manually and continue
        (a / 'shared.txt').write_text('merged-change\n', encoding='utf-8')
        run_cazzo(a, 'merge', 'resolve', 'shared.txt', '--manual', env_extra=env)
        run_cazzo(a, 'merge', 'continue', env_extra=env)

        # create tag on HEAD (merge commit)
        run_cazzo(a, 'tag', 'create', 'v0.2.0', env_extra=env)
        tags = run_cazzo(a, 'tag', 'list', env_extra=env)
        assert 'v0.2.0' in tags.stdout

        # publish (push includes tags)
        run_cazzo(a, 'login', base, '--username', 'alice', '--password', 'password123', env_extra=env)
        run_cazzo(a, 'remote', 'add', 'origin', f"{base}/alice/demo", env_extra=env)
        run_cazzo(a, 'push', 'origin', env_extra=env)

        # clone and verify content/history/tags
        b = tmp_path / 'repo-b'
        run_cazzo(tmp_path, 'clone', f"{base}/alice/demo", str(b), env_extra=env)
        assert (b / 'hello.txt').read_text(encoding='utf-8') == 'hello world\n'
        assert (b / 'feature.txt').exists()
        assert (b / 'main.txt').exists()
        assert (b / 'shared.txt').read_text(encoding='utf-8') == 'merged-change\n'

        tags_b = run_cazzo(b, 'tag', 'list', env_extra=env)
        assert 'v0.2.0' in tags_b.stdout

        # checkout tag => detached
        run_cazzo(b, 'checkout', 'v0.2.0', env_extra=env)
        st = run_cazzo(b, 'status', env_extra=env)
        assert 'detached' in st.stdout.lower()

        log = run_cazzo(b, 'log', '--limit', '20', env_extra=env)
        assert 'merge' in log.stdout.lower()
    finally:
        httpd.shutdown(); httpd.server_close()
