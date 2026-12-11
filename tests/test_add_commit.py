
import json, os, subprocess, sys
from pathlib import Path

from cazzo.storage.repository import init_repository, find_repository
from cazzo.core.engine import create_snapshot, compute_status


def run_cazzo(cwd: Path, *args: str, check=True):
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    r = subprocess.run([sys.executable, "-m", "cazzo", *args], cwd=str(cwd), env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"cmd failed: {args}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}")
    return r


def test_add_single_file_and_commit(tmp_path: Path):
    run_cazzo(tmp_path, 'init')
    (tmp_path/'a.txt').write_text('hello', encoding='utf-8')
    # .cazzoignore is created by init; commit it or ignore it from expectation
    if (tmp_path/'.cazzoignore').exists():
        run_cazzo(tmp_path, 'add', '.cazzoignore')
        run_cazzo(tmp_path, 'commit', '-m', 'init ignore')
    r = run_cazzo(tmp_path, 'add', 'a.txt')
    assert 'staged' in r.stdout.lower()
    r2 = run_cazzo(tmp_path, 'commit', '-m', 'msg')
    assert 'Commit criado' in r2.stdout
    st = json.loads(run_cazzo(tmp_path, 'status', '--json').stdout)
    assert st['added'] == [] and st['modified'] == [] and st['removed'] == []


def test_add_dot(tmp_path: Path):
    run_cazzo(tmp_path, 'init')
    (tmp_path/'a.txt').write_text('a', encoding='utf-8')
    (tmp_path/'b.txt').write_text('b', encoding='utf-8')
    r = run_cazzo(tmp_path, 'add', '.')
    assert r.returncode == 0
    st = json.loads(run_cazzo(tmp_path, 'status', '--json').stdout)
    assert 'a.txt' in st['staged']['added']
    assert 'b.txt' in st['staged']['added']


def test_add_all_flags(tmp_path: Path):
    run_cazzo(tmp_path, 'init')
    (tmp_path/'a.txt').write_text('a', encoding='utf-8')
    r = run_cazzo(tmp_path, 'add', '-A')
    assert r.returncode == 0
    run_cazzo(tmp_path, 'commit', '-m', 'c1')
    (tmp_path/'b.txt').write_text('b', encoding='utf-8')
    r2 = run_cazzo(tmp_path, 'add', '--all')
    assert r2.returncode == 0
    st = json.loads(run_cazzo(tmp_path, 'status', '--json').stdout)
    assert 'b.txt' in st['staged']['added']
