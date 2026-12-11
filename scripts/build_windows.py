import argparse
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--clean', action='store_true')
    parser.add_argument('--debug', action='store_true')
    parser.add_argument('--skip-tests', action='store_true')
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    script = root / 'scripts' / 'build_client.py'
    cmd = [sys.executable, str(script), '--output', 'dist', '--legacy-dist']
    if args.clean:
        cmd.append('--clean')
    if args.debug:
        cmd.append('--debug')
    if args.skip_tests:
        cmd.append('--skip-tests')
    print('+', ' '.join(cmd))
    r = subprocess.run(cmd, cwd=str(root))
    raise SystemExit(r.returncode)


if __name__ == '__main__':
    main()
