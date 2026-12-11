
import os, subprocess, sys
from pathlib import Path

def run_cazzo(cwd: Path, *args: str, timeout=15):
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    env["CAZZO_DEBUG"] = "1"
    return subprocess.run([sys.executable, "-m", "cazzo", *args], cwd=str(cwd), env=env, capture_output=True, text=True, timeout=timeout)


def test_commands_do_not_hang(tmp_path: Path):
    r = run_cazzo(tmp_path, 'init')
    assert r.returncode == 0
    (tmp_path/'a.txt').write_text('hello', encoding='utf-8')
    r = run_cazzo(tmp_path, 'status')
    assert r.returncode == 0
    r = run_cazzo(tmp_path, 'add', 'a.txt')
    assert r.returncode == 0
    r = run_cazzo(tmp_path, 'diff', '--staged')
    assert r.returncode == 0
    r = run_cazzo(tmp_path, 'commit', '-m', 'msg')
    assert r.returncode == 0
    r = run_cazzo(tmp_path, 'status')
    assert r.returncode == 0


def test_add_dot_does_not_hang(tmp_path: Path):
    run_cazzo(tmp_path, 'init')
    (tmp_path/'a.txt').write_text('a', encoding='utf-8')
    (tmp_path/'b.txt').write_text('b', encoding='utf-8')
    r = run_cazzo(tmp_path, 'add', '.')
    assert r.returncode == 0
    assert 'staged:' in r.stdout


def test_add_all_does_not_hang(tmp_path: Path):
    run_cazzo(tmp_path, 'init')
    (tmp_path/'a.txt').write_text('a', encoding='utf-8')
    r = run_cazzo(tmp_path, 'add', '-A')
    assert r.returncode == 0
