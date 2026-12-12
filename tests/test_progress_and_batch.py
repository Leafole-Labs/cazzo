import base64, io, json, os, subprocess, sys, threading, time
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'server' / 'src'))
sys.path.insert(0, str(ROOT / 'src'))

pytest.importorskip('argon2')
from cazzo_server.config import ServerConfig
from cazzo_server.app import Handler
from cazzo_server.database import init_db
from cazzo_server.users.manager import create_initial_admin, create_user
from cazzo_server.repositories.manager import create_repository

from cazzo.cli_app.progress import ProgressReporter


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


def setup_repo_server(tmp_path: Path, name='demo'):
    httpd, cfg, base = start_server(tmp_path)
    admin = create_initial_admin(cfg.db_path(), 'admin', 'password123')
    alice = create_user(cfg.db_path(), 'alice', 'password123')
    repo_meta = create_repository(cfg.db_path(), cfg.ensure_data_dir() / 'repositories', owner=alice, name=name, visibility='private', default_branch='main')
    return httpd, cfg, base, repo_meta


def test_progress_reporter_non_interactive_percent_and_eta():
    buf = io.StringIO()
    p = ProgressReporter(enabled=False, stream=buf, min_interval=0)
    p.start('Sending objects', total_objects=10, total_bytes=1000)
    p.update(objects_delta=5, bytes_delta=500)
    p.update(objects_delta=5, bytes_delta=500)
    p.done()
    out = buf.getvalue()
    assert '50.0%' in out
    assert '(5/10)' in out
    assert '100.0%' in out
    assert '(10/10)' in out


def test_progress_reporter_interactive_uses_cr():
    class TTY(io.StringIO):
        def isatty(self):
            return True
    buf = TTY()
    p = ProgressReporter(stream=buf, min_interval=0)
    p.start('Receiving objects', total_objects=2, total_bytes=10)
    p.update(objects_delta=1, bytes_delta=5)
    p.done()
    out = buf.getvalue()
    assert '\r' in out
    assert 'Receiving objects' in out
    assert '50.0%' in out


def test_progress_reporter_empty_transfer_no_division():
    buf = io.StringIO()
    p = ProgressReporter(enabled=False, stream=buf, min_interval=0)
    p.start('Sending objects', total_objects=0, total_bytes=0)
    p.done()
    out = buf.getvalue()
    assert '100.0%' in out


def test_progress_reporter_does_not_exceed_100_percent():
    buf = io.StringIO()
    p = ProgressReporter(enabled=False, stream=buf, min_interval=0)
    p.start('Sending objects', total_objects=2, total_bytes=100)
    p.update(objects_delta=1, bytes_delta=60)
    p.update(objects_delta=1, bytes_delta=60)  # would exceed
    p.done()
    out = buf.getvalue()
    # should be clamped
    assert '120.0%' not in out
    assert '100.0%' in out


def test_push_pull_small_and_empty_transfer(tmp_path: Path):
    httpd, cfg, base, repo_meta = setup_repo_server(tmp_path)
    env = {'CAZZO_HOME': str(tmp_path / 'cazzo-home')}
    try:
        a = tmp_path / 'repo-a'
        a.mkdir()
        run_cazzo(a, 'init', env_extra=env)
        (a / 'hello.txt').write_text('hello\n', encoding='utf-8')
        run_cazzo(a, 'add', '.', env_extra=env)
        run_cazzo(a, 'commit', '-m', 'first', env_extra=env)
        run_cazzo(a, 'login', base, '--username', 'alice', '--password', 'password123', env_extra=env)
        run_cazzo(a, 'remote', 'add', 'origin', f"{base}/alice/demo", env_extra=env)

        r1 = run_cazzo(a, 'push', 'origin', env_extra=env)
        assert 'Push concluído' in r1.stdout
        # empty push (nothing new)
        r2 = run_cazzo(a, 'push', 'origin', env_extra=env)
        assert 'Push concluído' in r2.stdout

        b = tmp_path / 'repo-b'
        run_cazzo(tmp_path, 'clone', f"{base}/alice/demo", str(b), env_extra=env)
        # empty pull
        rp = run_cazzo(b, 'pull', 'origin', env_extra=env)
        assert 'Sem atualização' in rp.stdout or 'Pull concluído' in rp.stdout
    finally:
        httpd.shutdown(); httpd.server_close()


def test_push_pull_large_batching(tmp_path: Path):
    httpd, cfg, base, repo_meta = setup_repo_server(tmp_path, name='big')
    env = {'CAZZO_HOME': str(tmp_path / 'cazzo-home')}
    try:
        a = tmp_path / 'repo-a'
        a.mkdir()
        run_cazzo(a, 'init', env_extra=env)
        # create many files to force batching (count > 64)
        for i in range(80):
            (a / f'file_{i:03d}.txt').write_text(f'content {i}\n' * 200, encoding='utf-8')
        run_cazzo(a, 'add', '.', env_extra=env)
        run_cazzo(a, 'commit', '-m', 'many files', env_extra=env)
        run_cazzo(a, 'login', base, '--username', 'alice', '--password', 'password123', env_extra=env)
        run_cazzo(a, 'remote', 'add', 'origin', f"{base}/alice/big", env_extra=env)
        r = run_cazzo(a, 'push', 'origin', env_extra=env)
        assert 'Push concluído' in r.stdout
        # progress goes to stderr
        assert 'Cazzo Push' in r.stderr
        assert 'Sending objects' in r.stderr

        b = tmp_path / 'repo-b'
        rclone = run_cazzo(tmp_path, 'clone', f"{base}/alice/big", str(b), env_extra=env)
        assert (b / 'file_079.txt').exists()
        assert 'Receiving objects' in rclone.stderr

        # modify in B and pull in A
        (b / 'file_000.txt').write_text('changed\n', encoding='utf-8')
        run_cazzo(b, 'add', '.', env_extra=env)
        run_cazzo(b, 'commit', '-m', 'change', env_extra=env)
        run_cazzo(b, 'push', 'origin', env_extra=env)
        rp = run_cazzo(a, 'pull', 'origin', env_extra=env)
        assert 'Pull concluído' in rp.stdout
        assert (a / 'file_000.txt').read_text(encoding='utf-8') == 'changed\n'
    finally:
        httpd.shutdown(); httpd.server_close()


def test_push_fails_on_connection_interrupted(tmp_path: Path):
    httpd, cfg, base, repo_meta = setup_repo_server(tmp_path, name='net')
    env = {'CAZZO_HOME': str(tmp_path / 'cazzo-home')}
    try:
        a = tmp_path / 'repo-a'
        a.mkdir()
        run_cazzo(a, 'init', env_extra=env)
        for i in range(10):
            (a / f'f{i}.txt').write_text('x' * 1000, encoding='utf-8')
        run_cazzo(a, 'add', '.', env_extra=env)
        run_cazzo(a, 'commit', '-m', 'first', env_extra=env)
        run_cazzo(a, 'login', base, '--username', 'alice', '--password', 'password123', env_extra=env)
        run_cazzo(a, 'remote', 'add', 'origin', f"{base}/alice/net", env_extra=env)
        # shut down server before push
        httpd.shutdown(); httpd.server_close()
        r = run_cazzo(a, 'push', 'origin', env_extra=env, check=False)
        assert r.returncode != 0
        # must not claim success
        assert 'Push completed successfully' not in r.stderr
        assert 'Push concluído' not in r.stdout
    finally:
        try:
            httpd.shutdown(); httpd.server_close()
        except Exception:
            pass


def test_batch_fallback_with_old_server_style(tmp_path: Path):
    """Client should fall back to per-object endpoints when batch endpoints are missing."""
    # Simulate by using a server and then monkeypatching handler? Easier: call sync functions directly
    # against our server but break batch routes by subclassing handler.
    from cazzo_server.app import Handler as BaseHandler
    from cazzo_server.config import ServerConfig
    from cazzo_server.database import init_db
    from cazzo_server.users.manager import create_initial_admin, create_user
    from cazzo_server.repositories.manager import create_repository
    from cazzo.remote.sync import push as sync_push, clone as sync_clone
    from cazzo.remote.config import add_remote, set_server_token
    from cazzo.storage.repository import init_repository, set_branch_snapshot, get_head_state
    from cazzo.core.engine import add_paths, create_commit

    class OldHandler(BaseHandler):
        def handle_crp_post(self, path: str, parts: list[str], body: dict):
            # hide batch endpoints
            if len(parts) == 8 and parts[-1] == 'batch':
                return self._json(404, {'ok': False, 'error': 'not_found', 'message': 'no batch'})
            if len(parts) == 7 and parts[:4] == ["api","v1","crp","repos"] and parts[5] == "fetch" and parts[6] == "objects":
                return self._json(404, {'ok': False, 'error': 'not_found', 'message': 'no batch'})
            return super().handle_crp_post(path, parts, body)

    cfg = ServerConfig()
    cfg.data_dir = str(tmp_path / 'server-data')
    cfg.host = '127.0.0.1'
    cfg.port = 0
    cfg.ensure_data_dir()
    init_db(cfg.db_path())
    OldHandler.config = cfg
    httpd = ThreadingHTTPServer((cfg.host, 0), OldHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    time.sleep(0.05)
    host, port = httpd.server_address
    base = f'http://{host}:{port}'
    try:
        admin = create_initial_admin(cfg.db_path(), 'admin', 'password123')
        alice = create_user(cfg.db_path(), 'alice', 'password123')
        create_repository(cfg.db_path(), cfg.ensure_data_dir() / 'repositories', owner=alice, name='compat', visibility='private', default_branch='main')
        # login token
        from cazzo_server.users.manager import authenticate
        tok = authenticate(cfg.db_path(), 'alice', 'password123')
        # set token in client home
        env_home = tmp_path / 'cazzo-home'
        os.environ['CAZZO_HOME'] = str(env_home)
        set_server_token(base, token=tok['token'], username='alice', user=tok['user'])

        a = tmp_path / 'repo-a'
        a.mkdir()
        repo = init_repository(a, default_branch='main')
        (a / 'hello.txt').write_text('hello\n', encoding='utf-8')
        add_paths(repo, ['hello.txt'])
        create_commit(repo, 'first', author='t')
        add_remote(repo, 'origin', f'{base}/alice/compat')
        res = sync_push(repo, 'origin')
        assert res['ok']
        b = tmp_path / 'repo-b'
        res2 = sync_clone(f'{base}/alice/compat', str(b))
        assert (b / 'hello.txt').exists()
    finally:
        httpd.shutdown(); httpd.server_close()
        os.environ.pop('CAZZO_HOME', None)

def test_partial_transfer_then_retry_succeeds(tmp_path: Path):
    """If transfer is interrupted mid-way, retry should succeed (idempotent objects)."""
    from cazzo_server.app import Handler as BaseHandler
    from cazzo_server.config import ServerConfig
    from cazzo_server.database import init_db
    from cazzo_server.users.manager import create_initial_admin, create_user, authenticate
    from cazzo_server.repositories.manager import create_repository
    from cazzo.remote.sync import push as sync_push
    from cazzo.remote.config import add_remote, set_server_token
    from cazzo.storage.repository import init_repository
    from cazzo.core.engine import add_paths, create_commit

    cfg = ServerConfig()
    cfg.data_dir = str(tmp_path / 'server-data')
    cfg.host = '127.0.0.1'
    cfg.port = 0
    cfg.ensure_data_dir()
    init_db(cfg.db_path())
    admin = create_initial_admin(cfg.db_path(), 'admin', 'password123')
    alice = create_user(cfg.db_path(), 'alice', 'password123')
    create_repository(cfg.db_path(), cfg.ensure_data_dir() / 'repositories', owner=alice, name='retry', visibility='private', default_branch='main')
    tok = authenticate(cfg.db_path(), 'alice', 'password123')

    class FlakyHandler(BaseHandler):
        calls = 0
        def handle_crp_post(self, path: str, parts: list[str], body: dict):
            # fail on first batch push
            if len(parts) == 8 and parts[-1] == 'batch':
                FlakyHandler.calls += 1
                if FlakyHandler.calls == 1:
                    return self._json(500, {'ok': False, 'error': 'boom', 'message': 'simulated failure'})
            return super().handle_crp_post(path, parts, body)

    FlakyHandler.config = cfg
    httpd = ThreadingHTTPServer((cfg.host, 0), FlakyHandler)
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    time.sleep(0.05)
    host, port = httpd.server_address
    base = f'http://{host}:{port}'
    env_home = tmp_path / 'cazzo-home'
    os.environ['CAZZO_HOME'] = str(env_home)
    try:
        set_server_token(base, token=tok['token'], username='alice', user=tok['user'])
        a = tmp_path / 'repo-a'
        a.mkdir()
        repo = init_repository(a, default_branch='main')
        for i in range(80):
            (a / f'f{i}.txt').write_text(f'content {i}\n' * 100, encoding='utf-8')
        add_paths(repo, ['.'])
        create_commit(repo, 'big', author='t')
        add_remote(repo, 'origin', f'{base}/alice/retry')
        with pytest.raises(Exception):
            sync_push(repo, 'origin')

        # now run a good server on same data dir/port? port is taken by httpd; just swap handler behavior
        FlakyHandler.calls = 999  # stop failing
        res = sync_push(repo, 'origin')
        assert res['ok']
        assert res['total_objects'] >= 0
    finally:
        httpd.shutdown(); httpd.server_close()
        os.environ.pop('CAZZO_HOME', None)
