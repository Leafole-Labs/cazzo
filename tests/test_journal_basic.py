
import os, subprocess, sys, json
from pathlib import Path

def run(cwd, *args, check=True):
    env=os.environ.copy(); src=str(Path(__file__).resolve().parents[1]/'src')
    env['PYTHONPATH']=src + (os.pathsep+env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    r=subprocess.run([sys.executable,'-m','cazzo',*args], cwd=str(cwd), env=env, capture_output=True, text=True)
    if check and r.returncode!=0:
        raise AssertionError(f"cmd failed {args}\n{r.stdout}\n{r.stderr}")
    return r

def test_fsck_detects_incomplete_journal(tmp_path: Path):
    run(tmp_path,'init')
    jdir = tmp_path/'.cazzo'/'journals'
    jdir.mkdir(parents=True, exist_ok=True)
    (jdir/'tx1.json').write_text(json.dumps({
        'version':1,'txid':'tx1','operation':'commit','state':'prepared','details':{}
    }), encoding='utf-8')
    r = run(tmp_path,'fsck','--json', check=False)
    data = json.loads(r.stdout)
    assert data['ok'] is False
    assert any('Transação incompleta' in e for e in data['errors'])
