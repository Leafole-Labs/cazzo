
import os, subprocess, sys, json
from pathlib import Path

def run(cwd, *args, check=True):
    env=os.environ.copy(); src=str(Path(__file__).resolve().parents[1]/'src')
    env['PYTHONPATH']=src + (os.pathsep+env['PYTHONPATH'] if env.get('PYTHONPATH') else '')
    r=subprocess.run([sys.executable,'-m','cazzo',*args], cwd=str(cwd), env=env, capture_output=True, text=True)
    if check and r.returncode!=0:
        raise AssertionError(f"cmd failed {args}\n{r.stdout}\n{r.stderr}")
    return r

def setup_base(tmp_path):
    run(tmp_path,'init')
    (tmp_path/'a.txt').write_text('1\n2\n3\n4\n', encoding='utf-8')
    run(tmp_path,'add','.'); run(tmp_path,'commit','-m','base')
    run(tmp_path,'branch','create','dev')

def test_independent_line_changes_merge(tmp_path):
    setup_base(tmp_path)
    run(tmp_path,'branch','switch','dev')
    (tmp_path/'a.txt').write_text('1 changed\n2\n3\n4\n', encoding='utf-8')
    run(tmp_path,'add','.'); run(tmp_path,'commit','-m','dev')
    run(tmp_path,'branch','switch','main')
    (tmp_path/'a.txt').write_text('1\n2\n3\n4 changed\n', encoding='utf-8')
    run(tmp_path,'add','.'); run(tmp_path,'commit','-m','main')
    r=run(tmp_path,'merge','dev')
    assert 'Merge concluído' in r.stdout
    assert (tmp_path/'a.txt').read_text(encoding='utf-8') == '1 changed\n2\n3\n4 changed\n'

def test_same_line_conflict(tmp_path):
    setup_base(tmp_path)
    run(tmp_path,'branch','switch','dev')
    (tmp_path/'a.txt').write_text('1 dev\n2\n3\n4\n', encoding='utf-8')
    run(tmp_path,'add','.'); run(tmp_path,'commit','-m','dev')
    run(tmp_path,'branch','switch','main')
    (tmp_path/'a.txt').write_text('1 main\n2\n3\n4\n', encoding='utf-8')
    run(tmp_path,'add','.'); run(tmp_path,'commit','-m','main')
    r=run(tmp_path,'merge','dev', check=False)
    assert r.returncode != 0
    txt=(tmp_path/'a.txt').read_text(encoding='utf-8')
    assert '<<<<<<< OURS' in txt
