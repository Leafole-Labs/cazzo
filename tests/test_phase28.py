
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


def test_rename_detection(tmp_path: Path):
    run_cazzo(tmp_path,'init')
    (tmp_path/'a.txt').write_text('same', encoding='utf-8')
    run_cazzo(tmp_path,'add','.')
    run_cazzo(tmp_path,'commit','-m','c1')
    (tmp_path/'a.txt').unlink()
    (tmp_path/'b.txt').write_text('same', encoding='utf-8')
    run_cazzo(tmp_path,'add','-A')
    st = json.loads(run_cazzo(tmp_path,'status','--json').stdout)
    ren = st['staged'].get('renamed', [])
    assert any(r['from']=='a.txt' and r['to']=='b.txt' for r in ren)


def test_log_file_filter(tmp_path: Path):
    run_cazzo(tmp_path,'init')
    (tmp_path/'a.txt').write_text('a1', encoding='utf-8')
    run_cazzo(tmp_path,'add','.')
    run_cazzo(tmp_path,'commit','-m','c1')
    (tmp_path/'b.txt').write_text('b1', encoding='utf-8')
    run_cazzo(tmp_path,'add','.')
    run_cazzo(tmp_path,'commit','-m','c2')
    r = run_cazzo(tmp_path,'log','--file','a.txt','--json')
    data = json.loads(r.stdout)
    snaps = data['snapshots'] if isinstance(data, dict) else data
    msgs = [s['message'] for s in snaps]
    assert 'c1' in msgs
    assert 'c2' not in msgs


def test_patch_create_verify_apply(tmp_path: Path):
    run_cazzo(tmp_path,'init')
    (tmp_path/'a.txt').write_text('v1', encoding='utf-8')
    run_cazzo(tmp_path,'add','.')
    run_cazzo(tmp_path,'commit','-m','c1')
    (tmp_path/'a.txt').write_text('v2', encoding='utf-8')
    p = tmp_path/'x.cpatch'
    run_cazzo(tmp_path,'patch','create','--output',str(p))
    r = run_cazzo(tmp_path,'patch','verify',str(p))
    assert 'Patch OK' in r.stdout
    # apply in another repo
    other = tmp_path/'other'
    other.mkdir()
    run_cazzo(other,'init')
    (other/'a.txt').write_text('v1', encoding='utf-8')
    run_cazzo(other,'add','.')
    run_cazzo(other,'commit','-m','c1')
    run_cazzo(other,'patch','apply',str(p))
    assert (other/'a.txt').read_text(encoding='utf-8') == 'v2'
