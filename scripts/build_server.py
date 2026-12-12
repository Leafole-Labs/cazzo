import argparse
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def run(cmd, cwd, env=None):
    print("+", " ".join(cmd))
    r = subprocess.run(cmd, cwd=str(cwd), env=env)
    if r.returncode != 0:
        raise SystemExit(r.returncode)


def host_target() -> str:
    system = platform.system().lower()
    machine = platform.machine().lower()
    if system == "windows":
        return "windows-x86_64" if machine in ("amd64", "x86_64") else f"windows-{machine}"
    if system == "linux":
        if machine in ("x86_64", "amd64"):
            return "linux-x86_64"
        if machine in ("aarch64", "arm64"):
            return "linux-arm64"
        return f"linux-{machine}"
    if system == "darwin":
        if machine in ("x86_64", "amd64"):
            return "macos-intel"
        if machine in ("arm64", "aarch64"):
            return "macos-apple-silicon"
        return f"macos-{machine}"
    return f"{system}-{machine}"


def exe_name(base: str) -> str:
    return base + (".exe" if os.name == "nt" else "")


def main():
    parser = argparse.ArgumentParser(description="Build Cazzo Server for current host")
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--output", help="Output directory (default: dist/server/<host-target>)")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    server_dir = root / "server"
    target = host_target()
    out = Path(args.output) if args.output else (root / "dist" / "server" / target)
    if not out.is_absolute():
        out = (root / out).resolve()
    build = root / "build" / "server" / target
    venv = root / ".build-venv-server"
    spec = root / "cazzo_server.spec"

    py = sys.executable
    print(f"Project root: {root}")
    print(f"Python: {py}")
    print(f"Host target: {target}")
    print(f"Output dir: {out}")
    if sys.version_info < (3, 11):
        print("ERROR: Python 3.11+ is required.")
        raise SystemExit(1)
    if not spec.exists():
        print(f"ERROR: spec not found: {spec}")
        raise SystemExit(1)

    if args.clean:
        print("Cleaning build artifacts...")
        for p in [out, build, venv]:
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)

    vpy = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    needs_venv = not vpy.exists()
    if not needs_venv:
        # Recreate if the venv points to a missing/broken base Python (common in CI or moved workspaces).
        probe = subprocess.run([str(vpy), "--version"], capture_output=True, text=True)
        if probe.returncode != 0:
            print(f"Existing build venv is broken, recreating: {venv}")
            needs_venv = True
    if needs_venv:
        if venv.exists():
            shutil.rmtree(venv, ignore_errors=True)
        run([py, "-m", "venv", str(venv)], cwd=root)

    env = os.environ.copy()
    env["PYTHONPATH"] = str(server_dir / "src")

    run([str(vpy), "-m", "pip", "install", "--upgrade", "pip"], cwd=root, env=env)
    run([str(vpy), "-m", "pip", "install", "-e", str(server_dir)], cwd=root, env=env)
    run([str(vpy), "-m", "pip", "install", "pyinstaller>=6.0", "pytest>=7.0"], cwd=root, env=env)

    if not args.skip_tests:
        print("Running server tests...")
        run([str(vpy), "-m", "pytest", "-q"], cwd=server_dir, env=env)
    else:
        print("Skipping tests (--skip-tests).")

    out.mkdir(parents=True, exist_ok=True)
    build.mkdir(parents=True, exist_ok=True)
    cmd = [str(vpy), "-m", "PyInstaller", "--noconfirm", "--distpath", str(out), "--workpath", str(build)]
    if args.clean:
        cmd.append("--clean")
    if args.debug:
        cmd.extend(["--log-level", "DEBUG"])
    cmd.append(str(spec))
    run(cmd, cwd=root, env=env)

    exe = out / exe_name("cazzo-server")
    if not exe.exists():
        print(f"ERROR: expected executable not found: {exe}")
        raise SystemExit(1)

    print("Smoke test: version")
    run([str(exe), "version"], cwd=root)
    print("Smoke test: check")
    run([str(exe), "check"], cwd=root)
    # temp data dir config check
    tmp = Path(tempfile.mkdtemp())
    data = tmp / "data"
    cfg = tmp / "server.toml"
    cfg.write_text(f"[server]\nhost='127.0.0.1'\nport=8765\ndata_dir='{data.as_posix()}'\n", encoding="utf-8")
    print("Smoke test: check with config")
    run([str(exe), "check", "--config", str(cfg)], cwd=tmp)

    print(f"Build OK: {exe}")
    print(f"Target: {target} (host-built)")


if __name__ == "__main__":
    main()
