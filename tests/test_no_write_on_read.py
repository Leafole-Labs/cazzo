
import os, subprocess, sys
from pathlib import Path

def run(cwd, *args, check=True):
    env=os.environ.copy(); src=str(Path(__file__).resolve().parents[1]/'src')
    env['PYTHONPATH']=src + (os.pathsep+env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    r=subprocess.run([sys.executable,'-m','cazzo',*args], cwd=str(cwd), env=env, capture_output=True, text=True)
    if check and r.returncode!=0:
        raise AssertionError(f"cmd failed {args}\n{r.stdout}\n{r.stderr}")
    return r


def count_blobs(repo_dir: Path) -> int:
    b = repo_dir/'.cazzo'/'objects'/'blobs'
    if not b.exists():
        return 0
    return sum(1 for p in b.rglob('*') if p.is_file())


def test_diff_and_status_do_not_write_blobs(tmp_path: Path):
    run(tmp_path,'init')
    (tmp_path/'a.txt').write_text('v1', encoding='utf-8')
    run(tmp_path,'add','.')
    run(tmp_path,'commit','-m','c1')
    before = count_blobs(tmp_path)
    # modify file but do not add
    (tmp_path/'a.txt').write_text('v2', encoding='utf-8')
    run(tmp_path,'status')
    run(tmp_path,'diff')
    after = count_blobs(tmp_path)
    assert after == before
