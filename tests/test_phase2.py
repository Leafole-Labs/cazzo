
import json, os, shutil, subprocess, sys
from pathlib import Path
import pytest
from cazzo.core.engine import create_snapshot, compute_status
from cazzo.core.phase2 import create_branch, delete_branch, rename_branch, list_branches, create_tag, list_tags, show_tag, delete_tag, shelf_save, shelf_apply, shelf_delete, list_shelves, start_merge, merge_resolve, merge_continue, merge_abort, merge_status
from cazzo.storage.repository import init_repository, find_repository, get_head_state


def run_cazzo(cwd: Path, *args: str, check=True):
    env = os.environ.copy()
    src = str(Path(__file__).resolve().parents[1] / "src")
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    r = subprocess.run([sys.executable, "-m", "cazzo", *args], cwd=str(cwd), env=env, capture_output=True, text=True)
    if check and r.returncode != 0:
        raise AssertionError(f"cmd failed: {args}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}")
    return r


def test_branches_create_switch_rename_delete(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path/'a.txt').write_text('base','utf-8')
    create_snapshot(repo,'base')
    r = create_branch(repo,'dev')
    assert r['name']=='dev'
    run_cazzo(tmp_path,'branch','switch','dev')
    assert get_head_state(find_repository(tmp_path))['branch']=='dev'
    rename_branch(find_repository(tmp_path),'dev','feature')
    st = get_head_state(find_repository(tmp_path))
    assert st['branch']=='feature'
    run_cazzo(tmp_path,'branch','switch','main')
    delete_branch(find_repository(tmp_path),'feature')
    names = [b['name'] for b in list_branches(find_repository(tmp_path))['branches']]
    assert 'feature' not in names


def test_branch_delete_protections(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path/'a.txt').write_text('base','utf-8')
    create_snapshot(repo,'base')
    with pytest.raises(Exception):
        delete_branch(repo,'main') # default
    with pytest.raises(Exception):
        delete_branch(repo,'main', force=False)
    # current branch protection
    create_branch(repo,'dev')
    run_cazzo(tmp_path,'branch','switch','dev')
    with pytest.raises(Exception):
        delete_branch(find_repository(tmp_path),'dev')
    # force allows default when not current
    run_cazzo(tmp_path,'branch','switch','main')
    # can't delete default without force, but with force allowed (and not current?) main is current now; create other default scenario
    repo2 = find_repository(tmp_path)
    create_branch(repo2,'x')
    # delete non-default ok
    delete_branch(repo2,'x')


def test_tags_create_list_show_delete(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path/'a.txt').write_text('v1','utf-8')
    s1 = create_snapshot(repo,'s1')
    create_tag(repo,'v1',s1, annotated=False)
    create_tag(repo,'v1-ann',s1, annotated=True, message='release')
    tags = list_tags(repo)
    names = {t['name'] for t in tags}
    assert {'v1','v1-ann'} <= names
    t = show_tag(repo,'v1-ann')
    assert t['type']=='annotated'
    assert t['message']=='release'
    delete_tag(repo,'v1')
    names2 = {t['name'] for t in list_tags(repo)}
    assert 'v1' not in names2 and 'v1-ann' in names2


def test_shelf_save_apply_pop(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path/'a.txt').write_text('base','utf-8')
    create_snapshot(repo,'base')
    (tmp_path/'a.txt').write_text('changed','utf-8')
    (tmp_path/'b.txt').write_text('new','utf-8')
    s = shelf_save(repo,'wip')
    # working dir should be clean/base
    assert (tmp_path/'a.txt').read_text('utf-8')=='base'
    assert not (tmp_path/'b.txt').exists()
    shelf_apply(repo,s['id'], pop=False)
    assert (tmp_path/'a.txt').read_text('utf-8')=='changed'
    assert (tmp_path/'b.txt').read_text('utf-8')=='new'
    # apply again should conflict or be no-op? it may conflict because current differs from base but equals target; our code treats equal target as ok
    # reset
    (tmp_path/'a.txt').write_text('base','utf-8')
    if (tmp_path/'b.txt').exists(): (tmp_path/'b.txt').unlink()
    shelf_apply(repo,s['id'], pop=True)
    assert (tmp_path/'b.txt').exists()
    assert list_shelves(find_repository(tmp_path)) == []


def test_shelf_conflict(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path/'a.txt').write_text('base','utf-8')
    create_snapshot(repo,'base')
    (tmp_path/'a.txt').write_text('shelf','utf-8')
    s = shelf_save(repo,'wip')
    (tmp_path/'a.txt').write_text('other','utf-8')
    with pytest.raises(Exception):
        shelf_apply(repo,s['id'])


def test_merge_no_conflict(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path/'a.txt').write_text('base\n','utf-8')
    create_snapshot(repo,'base')
    run_cazzo(tmp_path,'branch','create','dev')
    run_cazzo(tmp_path,'branch','switch','dev')
    (tmp_path/'dev.txt').write_text('dev','utf-8')
    create_snapshot(find_repository(tmp_path),'dev')
    run_cazzo(tmp_path,'branch','switch','main')
    (tmp_path/'main.txt').write_text('main','utf-8')
    create_snapshot(find_repository(tmp_path),'main')
    r = run_cazzo(tmp_path,'merge','dev')
    # merged
    assert (tmp_path/'dev.txt').exists()
    assert (tmp_path/'main.txt').exists()
    # merge snapshot has 2 parents
    log = json.loads(run_cazzo(tmp_path,'log','--json').stdout)
    assert len(log[0]['parents']) == 2


def test_merge_conflict_resolve_ours(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path/'a.txt').write_text('base\n','utf-8')
    create_snapshot(repo,'base')
    run_cazzo(tmp_path,'branch','create','dev')
    run_cazzo(tmp_path,'branch','switch','dev')
    (tmp_path/'a.txt').write_text('dev\n','utf-8')
    create_snapshot(find_repository(tmp_path),'dev')
    run_cazzo(tmp_path,'branch','switch','main')
    (tmp_path/'a.txt').write_text('main\n','utf-8')
    create_snapshot(find_repository(tmp_path),'main')
    r = run_cazzo(tmp_path,'merge','dev', check=False)
    assert r.returncode != 0
    st = json.loads(run_cazzo(tmp_path,'merge','status','--json').stdout)
    assert st['in_progress'] is True
    run_cazzo(tmp_path,'merge','resolve','a.txt','--ours')
    run_cazzo(tmp_path,'merge','continue')
    assert (tmp_path/'a.txt').read_text('utf-8') == 'main\n'


def test_merge_abort(tmp_path: Path):
    repo = init_repository(tmp_path)
    (tmp_path/'a.txt').write_text('base\n','utf-8')
    create_snapshot(repo,'base')
    run_cazzo(tmp_path,'branch','create','dev')
    run_cazzo(tmp_path,'branch','switch','dev')
    (tmp_path/'a.txt').write_text('dev\n','utf-8')
    create_snapshot(find_repository(tmp_path),'dev')
    run_cazzo(tmp_path,'branch','switch','main')
    (tmp_path/'a.txt').write_text('main\n','utf-8')
    create_snapshot(find_repository(tmp_path),'main')
    run_cazzo(tmp_path,'merge','dev', check=False)
    run_cazzo(tmp_path,'merge','abort')
    assert (tmp_path/'a.txt').read_text('utf-8') == 'main\n'
    st = json.loads(run_cazzo(tmp_path,'merge','status','--json').stdout)
    assert st['in_progress'] is False
