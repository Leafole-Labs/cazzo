import argparse
import os
import platform
import shutil
import subprocess
import sys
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
    parser = argparse.ArgumentParser(description="Build Cazzo client for current host")
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--skip-tests", action="store_true")
    parser.add_argument("--output", help="Output directory (default: dist/client/<host-target>)")
    parser.add_argument("--legacy-dist", action="store_true", help="Also copy executable to dist/ for legacy Windows scripts")
    args = parser.parse_args()

    root = Path(__file__).resolve().parents[1]
    target = host_target()
    out = Path(args.output) if args.output else (root / "dist" / "client" / target)
    if not out.is_absolute():
        out = (root / out).resolve()
    build = root / "build" / "client" / target
    venv = root / ".build-venv"
    spec = root / "cazzo.spec"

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
    env["PYTHONPATH"] = str(root / "src")

    run([str(vpy), "-m", "pip", "install", "--upgrade", "pip"], cwd=root, env=env)
    run([str(vpy), "-m", "pip", "install", "-e", ".[build]"], cwd=root, env=env)

    if not args.skip_tests:
        print("Running client tests...")
        run([str(vpy), "-m", "pytest", "-q", "tests"], cwd=root, env=env)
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

    exe = out / exe_name("cazzo")
    if not exe.exists():
        print(f"ERROR: expected executable not found: {exe}")
        raise SystemExit(1)

    # smoke tests
    print("Smoke test: --version")
    run([str(exe), "--version"], cwd=root)
    print("Smoke test: --help")
    run([str(exe), "--help"], cwd=root)

    # temp repo init smoke
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    print(f"Smoke test: init temp repo at {tmp}")
    run([str(exe), "init"], cwd=tmp)

    if args.legacy_dist:
        legacy = root / "dist" / exe_name("cazzo")
        legacy.parent.mkdir(parents=True, exist_ok=True)
        if exe.resolve() != legacy.resolve():
            shutil.copy2(exe, legacy)
            print(f"Legacy copy: {legacy}")
        else:
            print(f"Legacy copy skipped (same path): {legacy}")

    print(f"Build OK: {exe}")
    print(f"Target: {target} (host-built)")


if __name__ == "__main__":
    main()
