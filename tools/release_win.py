#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""Builds the Windows x86_64 MiqiPet folder and zips it: the Windows counterpart of tools/release.sh.
Runs on Windows only (PyInstaller cannot cross-build), normally in GitHub Actions
(.github/workflows/windows.yml); on a Windows machine with uv and git it works the same way.

    uv run tools/release_win.py                 build/dist/MiqiPet/, build/out/MiqiPet-<ver>-win-x86_64.zip
    uv run tools/release_win.py --skip-check    do not insist that web/clawd.js is current


Steps: uv sync --group build -> tools/bundle_repo.py -> tools/win_icon.py -> PyInstaller (MiqiPet.spec)
-> zip (one top-level folder MiqiPet/, what updater.py expects) -> build/out/SHA256SUMS.windows
(the release tooling reads it next to the macOS SHA256SUMS). Not signed: SmartScreen warns on first launch.
"""

import argparse
import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "build"
DIST = BUILD / "dist" / "MiqiPet"
OUT = BUILD / "out"


def step(title: str) -> None:
    print(f"\n==> {title}", flush=True)


def run(argv: list, **kw) -> None:
    print("$", " ".join(str(a) for a in argv), flush=True)
    subprocess.run(argv, check=True, cwd=ROOT, **kw)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--skip-check", action="store_true", help="do not run tools/build.py --check")
    args = ap.parse_args()
    if sys.platform != "win32":
        sys.exit("release_win.py builds on Windows only (PyInstaller does not cross-build); see .github/workflows/windows.yml")
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    if not version:
        sys.exit("VERSION is empty")
    uv = shutil.which("uv")
    if not uv:
        sys.exit("uv is not on PATH")
    stem = f"MiqiPet-{version}-win-x86_64"

    step(f"MiqiPet {version} (Windows x86_64)")
    if args.skip_check:
        print("web/clawd.js check skipped (--skip-check)")
    else:
        # --check compares web/clawd.js with firmware/ and tools/preview/; if it fails here the
        # committed web/ is packaged as is
        done = subprocess.run([uv, "run", "tools/build.py", "--check"], cwd=ROOT)
        if done.returncode != 0:
            print("notice: tools/build.py --check did not pass here; packaging the committed web/clawd.js as is")

    step("snapshot of hook/ -> build/miqipet-plugin")
    run([uv, "run", "tools/bundle_repo.py"])

    step("app icon -> build/AppIcon.ico")
    run([uv, "run", "tools/win_icon.py"])

    step("PyInstaller -> build/dist/MiqiPet")
    shutil.rmtree(BUILD / "dist", ignore_errors=True)
    run([uv, "sync", "--group", "build", "--quiet"])
    run([uv, "run", "--group", "build", "pyinstaller", "--noconfirm", "--clean", "--distpath", str(BUILD / "dist"),
         "--workpath", str(BUILD / "pyinstaller"), "MiqiPet.spec"])
    exe = DIST / "MiqiPet.exe"
    if not exe.is_file() or not (DIST / "_internal" / "VERSION").is_file():
        sys.exit(f"PyInstaller produced no {exe} with _internal/VERSION")
    if not (DIST / "MiqiPet.exe.config").is_file():
        sys.exit(f"PyInstaller produced no {DIST / 'MiqiPet.exe.config'}")
    if (DIST / "_internal" / "VERSION").read_text(encoding="utf-8").strip() != version:
        sys.exit("the VERSION inside the build is not the VERSION file")

    step(f"zip -> {OUT / (stem + '.zip')}")
    OUT.mkdir(parents=True, exist_ok=True)
    zip_path = OUT / f"{stem}.zip"
    zip_path.unlink(missing_ok=True)
    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in sorted(DIST.rglob("*")):
            if path.is_file():
                zf.write(path, Path("MiqiPet") / path.relative_to(DIST))   # updater.py unzips and expects MiqiPet/
                count += 1
    digest = hashlib.sha256(zip_path.read_bytes()).hexdigest()
    (OUT / "SHA256SUMS.windows").write_text(f"{digest}  {zip_path.name}\n", encoding="utf-8")

    step("done")
    print(f"{zip_path.name}: {count} files, {zip_path.stat().st_size:,} bytes, sha256 {digest}")
    print("notice: not code-signed (SmartScreen will warn on the first launch)")


if __name__ == "__main__":
    main()
