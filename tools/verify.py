#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Runs the checks that fit what changed, one after another, and says which failed.

    verify.py            what the working tree changed against HEAD (plus untracked files)
    verify.py --all      every check this machine can run
    verify.py --since X  what changed since the commit X

Always: tools/check.py, the pages' scripts through `node --check`, and tools/build.py --check (the
committed web/clawd.js is the one the sources build). On top of that:

  the screen's sources, the previews, the two hosts   tools/build.py --verify and tools/preview/render.py --check
  the plugin, the daemon, the app's Python, pet.js    tools/smoke_mac.py (macOS only)

The Windows and Linux smoke tests run in CI (.github/workflows/) and in Docker (tools/linux/run.sh smoke).
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCREEN = ("firmware/", "tools/wasm_main.cpp", "tools/preview/", "tools/build.py")
SMOKE = ("hook/", "app", "alerts.py", "approvals.py", "control.py", "daemon_link.py", "core.py", "webapi.py",
         "web/pet.js", "tools/smoke_mac.py")


def changed(since: str) -> list:
    def git(*argv) -> list:
        return subprocess.run(["git", *argv], cwd=ROOT, capture_output=True, text=True).stdout.splitlines()
    return sorted(set(git("diff", "--name-only", since) + git("ls-files", "--others", "--exclude-standard")))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--all", action="store_true", help="every check this machine can run")
    ap.add_argument("--since", metavar="X", default="HEAD", help="compare with this commit (default HEAD)")
    args = ap.parse_args()
    files = changed(args.since)
    touched = lambda prefixes: args.all or any(f.startswith(prefixes) for f in files)   # noqa: E731

    uv = shutil.which("uv") or "uv"
    steps = [("check.py", [uv, "run", "tools/check.py"])]
    node = shutil.which("node")
    if node:
        steps += [(f"node --check web/{p.name}", [node, "--check", str(p)]) for p in sorted((ROOT / "web").glob("*.js"))
                  if p.name != "clawd.js"]
    if touched(SCREEN):
        steps += [("build.py --verify", [uv, "run", "tools/build.py", "--verify"]),
                  ("render.py --check", [uv, "run", "tools/preview/render.py", "--check"])]
    else:
        steps.append(("build.py --check", [uv, "run", "tools/build.py", "--check"]))
    if sys.platform == "darwin" and touched(SMOKE):
        steps.append(("smoke_mac.py", [sys.executable, "tools/smoke_mac.py"]))

    failed = []
    for name, argv in steps:
        print(f"── {name}", flush=True)
        if subprocess.run(argv, cwd=ROOT).returncode != 0:
            failed.append(name)
    print(f"\n{len(steps) - len(failed)}/{len(steps)} passed" + (f"; failed: {', '.join(failed)}" if failed else ""))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
