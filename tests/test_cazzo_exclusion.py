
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


def test_cazzo_folder_never_versioned(tmp_path: Path):
    run_cazzo(tmp_path,'init')
    (tmp_path/'a.txt').write_text('ok', encoding='utf-8')
    run_cazzo(tmp_path,'add','.')
    run_cazzo(tmp_path,'commit','-m','c1')
    # inspect tree
    r = run_cazzo(tmp_path,'log','--json')
    snaps = json.loads(r.stdout)
    snap = snaps[0]
    # use python api to flatten
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src
    code = "from pathlib import Path; from cazzo.storage.repository import find_repository, read_snapshot; from cazzo.core.engine import flatten_tree; repo=find_repository(Path('.')); snap=read_snapshot(repo, '%s'); print('\\n'.join(sorted(flatten_tree(repo,snap['tree']).keys())))" % snap['id']
    p = subprocess.run([sys.executable,'-c',code], cwd=str(tmp_path), env=env, capture_output=True, text=True)
    assert p.returncode == 0
    files = [l for l in p.stdout.splitlines() if l.strip()]
    # .cazzoignore may exist (created by init) and is a normal file; .cazzo/ directory must never be versioned
    assert 'a.txt' in files
    assert all(not (f == '.cazzo' or f.startswith('.cazzo/')) for f in files)

    # explicit add should be refused
    r2 = run_cazzo(tmp_path,'add','.cazzo', check=False)
    assert r2.returncode != 0
    assert '.cazzo' in (r2.stdout + r2.stderr)

    # status/diff must not show .cazzo
    st = json.loads(run_cazzo(tmp_path,'status','--json').stdout)
    assert all('.cazzo' not in x for x in st.get('untracked',[]))
