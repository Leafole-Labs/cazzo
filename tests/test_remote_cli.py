from pathlib import Path
import os, subprocess, sys


def run_cazzo(cwd: Path, *args: str, check=True):
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / 'src')
    env['PYTHONPATH'] = src + (os.pathsep + env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    cmd = [sys.executable, '-m', 'cazzo', *args]
    r = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"cmd failed: {cmd}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}")
    return r


def test_remote_set_url(tmp_path: Path):
    run_cazzo(tmp_path, 'init')
    run_cazzo(tmp_path, 'remote', 'add', 'origin', 'https://example.com/a/b')
    r = run_cazzo(tmp_path, 'remote', 'show', 'origin')
    assert 'https://example.com/a/b' in r.stdout
    run_cazzo(tmp_path, 'remote', 'set-url', 'origin', 'https://example.com/a/c')
    r = run_cazzo(tmp_path, 'remote', 'show', 'origin')
    assert 'https://example.com/a/c' in r.stdout
    # invalid
    r = run_cazzo(tmp_path, 'remote', 'set-url', 'origin', 'ftp://bad', check=False)
    assert r.returncode != 0
    # missing remote
    r = run_cazzo(tmp_path, 'remote', 'set-url', 'nope', 'https://example.com/x/y', check=False)
    assert r.returncode != 0
