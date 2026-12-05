#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Builds the Linux MiqiPet folder and zips it: the Linux counterpart of tools/release.sh and
tools/release_win.py. Runs on Linux only (PyInstaller cannot cross-build): in GitHub Actions
(.github/workflows/linux.yml, x86_64), or from a Mac in the container of tools/linux/run.sh (the
Mac's own architecture, arm64 on Apple silicon).

    uv run tools/release_linux.py                 build/dist/MiqiPet/, build/out/MiqiPet-<ver>-linux-<arch>.zip
    uv run tools/release_linux.py --skip-check    do not insist that web/clawd.js is current

Steps: uv sync --group build -> tools/bundle_repo.py -> PyInstaller (MiqiPet.spec) -> zip (one
top-level folder MiqiPet/, what updater.py expects; permission bits and symbolic links stored the way
Info-ZIP does, so `unzip` and updater.unzip_unix both restore them) -> build/out/SHA256SUMS.linux
(the release tooling reads it next to the macOS SHA256SUMS). The glibc of the build machine is the
oldest the build runs on.
"""

import argparse
import hashlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = Path(os.environ.get("MIQIPET_BUILD_DIR") or ROOT / "build")   # the container builds outside the mounted checkout
DIST = BUILD / "dist" / "MiqiPet"
OUT = BUILD / "out"
ARCH = {"aarch64": "arm64", "arm64": "arm64"}.get(platform.machine(), "x86_64")   # updater.ARCH


def step(title: str) -> None:
    print(f"\n==> {title}", flush=True)


def run(argv: list, **kw) -> None:
    print("$", " ".join(str(a) for a in argv), flush=True)
    subprocess.run(argv, check=True, cwd=ROOT, **kw)


def zip_folder(folder: Path, zip_path: Path, top: str) -> int:
    """folder as <top>/... in a zip that keeps what a Linux install needs: each file's mode, and
    symbolic links as links (PyInstaller links the shared libraries it would otherwise copy twice).
    Returns the number of entries."""
    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(folder.rglob("*")):
            name = (Path(top) / path.relative_to(folder)).as_posix()
            if path.is_symlink():
                info = zipfile.ZipInfo(name)
                info.create_system = 3   # Unix
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(info, os.readlink(path))
            elif path.is_file():
                zf.write(path, name)     # stores st_mode
            elif path.is_dir() and not any(path.iterdir()):
                zf.write(path, name)     # an empty folder, kept as an entry of its own
            else:
                continue
            count += 1
    return count


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--skip-check", action="store_true", help="do not run tools/build.py --check")
    args = ap.parse_args()
    if not sys.platform.startswith("linux"):
        sys.exit("release_linux.py builds on Linux only (PyInstaller does not cross-build); "
                 "see .github/workflows/linux.yml, or tools/linux/run.sh build from a Mac")
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if not version:
        sys.exit("VERSION is empty")
    uv = shutil.which("uv")
    if not uv:
        sys.exit("uv is not on PATH")
    stem = f"MiqiPet-{version}-linux-{ARCH}"

    step(f"MiqiPet {version} (Linux {ARCH}, glibc {platform.libc_ver()[1]})")
    if args.skip_check:
        print("web/clawd.js check skipped (--skip-check)")
    else:
        # as tools/release.sh: a build with a web/clawd.js older than firmware/ is not made
        done = subprocess.run([uv, "run", "tools/build.py", "--check"], cwd=ROOT)
        if done.returncode != 0:
            sys.exit("tools/build.py --check did not pass: rebuild with --verify and commit, or pass --skip-check "
                     "(a container without the Arduino libraries cannot check)")

    step("snapshot of hook/ -> build/miqipet-plugin")
    run([uv, "run", "tools/bundle_repo.py"])
    snapshot = ROOT / "build" / "miqipet-plugin"   # where bundle_repo.py puts it and MiqiPet.spec looks
    if not (snapshot / "plugin" / "scripts" / "daemon.py").is_file():
        sys.exit(f"no snapshot at {snapshot}")

    step(f"PyInstaller -> {DIST}")
    shutil.rmtree(BUILD / "dist", ignore_errors=True)
    run([uv, "sync", "--group", "build", "--quiet"])
    run([uv, "run", "--group", "build", "pyinstaller", "--noconfirm", "--clean", "--distpath", str(BUILD / "dist"),
         "--workpath", str(BUILD / "pyinstaller"), "MiqiPet.spec"])
    exe = DIST / "MiqiPet"
    if not exe.is_file() or not (DIST / "_internal" / "VERSION").is_file():
        sys.exit(f"PyInstaller produced no {exe} with _internal/VERSION")
    if (DIST / "_internal" / "VERSION").read_text(encoding="utf-8").strip() != version:
        sys.exit("the VERSION inside the build is not the VERSION file")
    if not os.access(DIST / "_internal" / "miqipet-plugin" / "plugin" / "scripts" / "hook.sh", os.X_OK):
        sys.exit("hook.sh in the build is not executable")

    step("every library in the folder finds the ones it links")
    # MiqiPet.spec drops parts of Qt: nothing left may need them. Only names Qt and PySide own are
    # judged; the rest (libGL, libX11 ...) comes from the user's system
    env = {**os.environ, "LD_LIBRARY_PATH": f"{DIST / '_internal'}:{DIST / '_internal' / 'PySide6' / 'Qt' / 'lib'}"}
    missing, system, absent = set(), set(), set()
    for lib in [*DIST.rglob("*.so"), *DIST.rglob("*.so.*"), DIST / "_internal" / "PySide6" / "Qt" / "libexec" / "QtWebEngineProcess"]:
        if lib.is_symlink() or not lib.is_file():
            continue
        out = subprocess.run(["ldd", str(lib)], capture_output=True, text=True, env=env).stdout
        for line in out.splitlines():
            name = line.split("=>")[0].strip()
            if "not found" in line and name.startswith(("libQt6", "libpyside6", "libshiboken6", "libicu")):
                missing.add(f"{lib.relative_to(DIST)} needs {name}")
            elif "not found" in line:
                absent.add(name)
            elif "=>" in line and name.startswith("lib") and str(DIST) not in line:
                system.add(name)
    if missing:
        sys.exit("libraries dropped from the build are still needed:\n  " + "\n  ".join(sorted(missing)))
    print("ok")
    # What the build takes from the user's system (found here outside the folder): the list to read
    # when it will not start somewhere. smoke-2404 in linux.yml runs it on a machine with fewer of them
    print(f"from the system ({len(system)}): " + " ".join(sorted(system)))
    if absent:   # neither in the folder nor on this machine: fine only if nothing loads the library that wants it
        print(f"not in the folder and not on this machine ({len(absent)}): " + " ".join(sorted(absent)))

    step(f"zip -> {OUT / (stem + '.zip')}")
    OUT.mkdir(parents=True, exist_ok=True)
    zip_path = OUT / f"{stem}.zip"
    zip_path.unlink(missing_ok=True)
    count = zip_folder(DIST, zip_path, "MiqiPet")
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    sums = OUT / "SHA256SUMS.linux"   # one line per architecture: the other one's stays
    lines = [line for line in (sums.read_text(encoding="utf-8").splitlines() if sums.is_file() else [])
             if line.strip() and not line.endswith(f"  {zip_path.name}")]
    sums.write_text("\n".join([*lines, f"{digest}  {zip_path.name}"]) + "\n", encoding="utf-8")

    step("done")
    print(f"{zip_path.name}: {count} files, {zip_path.stat().st_size:,} bytes, sha256 {digest}")


if __name__ == "__main__":
    main()
