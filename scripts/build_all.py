import argparse
import subprocess
import sys
from pathlib import Path


def run(cmd, cwd):
    print('+', ' '.join(cmd))
    r = subprocess.run(cmd, cwd=str(cwd))
    if r.returncode != 0:
        raise SystemExit(r.returncode)


def main():
    parser = argparse.ArgumentParser(description='Build Cazzo client and server for current host')
    parser.add_argument('--clean', action='store_true')
    parser.add_argument('--skip-tests', action='store_true')
    parser.add_argument('--debug', action='store_true')
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    py = sys.executable
    for script in ['scripts/build_client.py', 'scripts/build_server.py']:
        cmd = [py, str(root / script)]
        if args.clean:
            cmd.append('--clean')
        if args.skip_tests:
            cmd.append('--skip-tests')
        if args.debug:
            cmd.append('--debug')
        run(cmd, cwd=root)
    print('Build ALL OK (host target).')


if __name__ == '__main__':
    main()
