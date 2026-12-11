import json, os, subprocess, sys
from pathlib import Path

def run_cazzo(cwd: Path, *args: str, check=True):
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    r = subprocess.run([sys.executable, "-m", "cazzo", *args], cwd=str(cwd), env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"cmd failed: {args}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}")
    return r


def test_gitignore_and_cazzoignore_and_negation(tmp_path: Path):
    run_cazzo(tmp_path, 'init')
    (tmp_path/'.gitignore').write_text('*.log\n!important.log\nsecret/\n', encoding='utf-8')
    (tmp_path/'.cazzoignore').write_text('*.tmp\n', encoding='utf-8')
    (tmp_path/'a.log').write_text('x', encoding='utf-8')
    (tmp_path/'important.log').write_text('x', encoding='utf-8')
    (tmp_path/'b.tmp').write_text('x', encoding='utf-8')
    (tmp_path/'keep.txt').write_text('x', encoding='utf-8')
    (tmp_path/'secret').mkdir(); (tmp_path/'secret'/'k.txt').write_text('x', encoding='utf-8')
    st = json.loads(run_cazzo(tmp_path,'status','--json').stdout)
    untracked = set(st['untracked'])
    assert 'keep.txt' in untracked
    assert 'important.log' in untracked
    assert 'a.log' not in untracked
    assert 'b.tmp' not in untracked
    assert 'secret/k.txt' not in untracked


def test_cazzo_protected_and_check_ignore(tmp_path: Path):
    run_cazzo(tmp_path,'init')
    # try to negate .cazzo (should not be possible)
    (tmp_path/'.cazzoignore').write_text('!.cazzo/\n!.cazzo/**\n', encoding='utf-8')
    r = run_cazzo(tmp_path,'check-ignore','.cazzo/objects/x','--json')
    data = json.loads(r.stdout)
    assert data['ignored'] is True
    assert data['source'] == 'builtin'


def test_check_ignore_reports_source(tmp_path: Path):
    run_cazzo(tmp_path,'init')
    (tmp_path/'.gitignore').write_text('*.log\n!keep.log\n', encoding='utf-8')
    r = run_cazzo(tmp_path,'check-ignore','keep.log','--json')
    data = json.loads(r.stdout)
    assert data['ignored'] is False
    assert data['negated'] is True
    assert data['source'] == '.gitignore'


def test_tracked_file_not_lost_when_ignored(tmp_path: Path):
    run_cazzo(tmp_path,'init')
    (tmp_path/'a.txt').write_text('v1', encoding='utf-8')
    run_cazzo(tmp_path,'add','a.txt')
    run_cazzo(tmp_path,'commit','-m','c1')
    # now ignore it
    (tmp_path/'.cazzoignore').write_text('a.txt\n', encoding='utf-8')
    st = json.loads(run_cazzo(tmp_path,'status','--json').stdout)
    # file remains tracked/visible (not silently removed)
    assert 'a.txt' not in st['untracked']
    # and should not be reported as removed from working tree scan (tracked_keep)
    assert 'a.txt' not in st['removed']
