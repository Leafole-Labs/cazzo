import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def run(cmd, cwd, env=None):
    print("+", " ".join(cmd))
    r = subprocess.run(cmd, cwd=str(cwd), env=env)
    if r.returncode != 0:
        raise SystemExit(r.returncode)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--clean', action='store_true')
    parser.add_argument('--debug', action='store_true')
    parser.add_argument('--skip-tests', action='store_true')
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    dist = root / 'dist'
    build = root / 'build'
    venv = root / '.build-venv'

    py = sys.executable
    print(f"Project root: {root}")
    print(f"Python: {py}")
    if sys.version_info < (3, 11):
        print('ERROR: Python 3.11+ is required.')
        raise SystemExit(1)

    if args.clean:
        print('Cleaning build artifacts...')
        for p in [dist, build, venv]:
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)
        # also remove spec-generated folders maybe not spec itself
        for p in root.glob('*.spec.bak'):
            p.unlink()

    # create venv
    if not venv.exists():
        run([py, '-m', 'venv', str(venv)], cwd=root)
    if os.name == 'nt':
        vpy = venv / 'Scripts' / 'python.exe'
    else:
        vpy = venv / 'bin' / 'python'

    env = os.environ.copy()
    env['PYTHONPATH'] = str(root / 'src')

    run([str(vpy), '-m', 'pip', 'install', '--upgrade', 'pip'], cwd=root, env=env)
    run([str(vpy), '-m', 'pip', 'install', '-e', '.[build]'], cwd=root, env=env)

    if not args.skip_tests:
        print('Running tests...')
        run([str(vpy), '-m', 'pytest', '-q'], cwd=root, env=env)
    else:
        print('Skipping tests (--skip-tests).')

    cmd = [str(vpy), '-m', 'PyInstaller', '--noconfirm']
    if args.clean:
        cmd.append('--clean')
    if args.debug:
        cmd.extend(['--log-level', 'DEBUG'])
    cmd.append(str(root / 'cazzo.spec'))
    run(cmd, cwd=root, env=env)

    exe = dist / ('cazzo.exe' if os.name == 'nt' else 'cazzo')
    if not exe.exists():
        print(f'ERROR: expected executable not found: {exe}')
        raise SystemExit(1)
    print(f'Build OK: {exe}')


if __name__ == '__main__':
    main()
