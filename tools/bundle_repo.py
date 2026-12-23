#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Copies the part of hook/ the frozen app needs into build/miqipet-plugin/, the snapshot
PyInstaller bundles (core.HOOK is core.BASE/miqipet-plugin when frozen).

    uv run tools/bundle_repo.py

What goes in, exactly what agents.py and the marketplaces reference:

    plugin/                       the whole plugin (hooks, scripts, adapters, the three plugin.json)
    .claude-plugin/marketplace.json     `claude plugin marketplace add <root>`
    .codebuddy-plugin/marketplace.json  `codebuddy plugin marketplace add <root>` (WorkBuddy)
    .agents/plugins/marketplace.json    `codex plugin marketplace add .`
    tools/cursor_hooks.py         Cursor's hooks.json, Qoder's settings.json and Antigravity's hooks.json; they
    tools/qoder_hooks.py          find hook.sh / hook.py at ../plugin/scripts, so the tools/ + plugin/ layout
    tools/antigravity_hooks.py    is kept
    dist/*.tgz                    the packed DeepSeek plugin (agents.latest_dsh)
    .stamp                        this repository's commit and the plugin version, for the build log

Skipped: __pycache__, *.pyc, .DS_Store (and node_modules and plugin/adapters/dsh/dist, never checked in). The executable bit is kept
(hook.sh, hook.py, daemon.py, cursor_hooks.py, qoder_hooks.py, antigravity_hooks.py). Build-time only: build/ is gitignored. Standard library.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent
OUT = APP / "build" / "miqipet-plugin"

TREES = ["plugin"]
FILES = [".claude-plugin/marketplace.json", ".codebuddy-plugin/marketplace.json", ".agents/plugins/marketplace.json",
         "tools/cursor_hooks.py", "tools/qoder_hooks.py", "tools/antigravity_hooks.py"]
GLOBS = ["dist/*.tgz"]
SKIP_DIRS = {"__pycache__", "node_modules"}
# gitignored leftovers of `npm run pack:tarball` in the dsh adapter: its old dist/ output and the hook.py /
# daemon.py copies prepack drops into scripts/. dist/*.tgz at the repo root is the real artefact.
SKIP_RELATIVE = {Path("plugin/adapters/dsh/dist"), Path("plugin/adapters/dsh/scripts")}
SKIP_FILES = {".DS_Store", ".gitignore"}
SKIP_SUFFIXES = {".pyc"}


def find_hook() -> Path:
    hook = APP / "hook"
    if not (hook / "plugin" / "scripts" / "daemon.py").is_file():
        sys.exit(f"{hook} has no plugin/scripts/daemon.py")
    return hook


def wanted(path: Path) -> bool:
    return (path.name not in SKIP_FILES and path.suffix not in SKIP_SUFFIXES
            and not any(part in SKIP_DIRS for part in path.parts))


def copy_file(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)   # copy2 keeps the mode, so the executable bit


def copy_tree(src: Path, dst: Path) -> int:
    count = 0
    for root, dirs, files in os.walk(src):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS
                         and (Path(root) / d).relative_to(src.parent) not in SKIP_RELATIVE)
        for name in sorted(files):
            path = Path(root) / name
            if path.is_symlink() or not wanted(path):
                continue
            copy_file(path, dst / path.relative_to(src))
            count += 1
    return count


def git_commit(repo: Path) -> str:
    try:
        done = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10)
        commit = done.stdout.strip()
        if done.returncode or not commit:
            return "unknown"
        dirty = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=10).stdout.strip()
        return commit + ("-dirty" if dirty else "")
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def plugin_version(repo: Path) -> str:
    try:
        return str(json.loads((repo / "plugin" / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=OUT, help=f"where to write the snapshot (default {OUT})")
    args = parser.parse_args()
    repo = find_hook()
    out: Path = args.out.resolve()
    if out.exists():
        shutil.rmtree(out)   # a fresh snapshot: nothing stale from the last build
    out.mkdir(parents=True)

    count = 0
    for tree in TREES:
        count += copy_tree(repo / tree, out / tree)
    for rel in FILES:
        src = repo / rel
        if not src.is_file():
            sys.exit(f"missing in the repository: {rel}")
        copy_file(src, out / rel)
        count += 1
    for pattern in GLOBS:
        matches = sorted(p for p in repo.glob(pattern) if p.is_file() and wanted(p))
        if not matches:
            sys.exit(f"nothing matches {pattern} in {repo}")
        for src in matches:
            copy_file(src, out / src.relative_to(repo))
            count += 1

    hook_sh = out / "plugin" / "scripts" / "hook.sh"
    if hook_sh.exists() and not os.access(hook_sh, os.X_OK):
        hook_sh.chmod(hook_sh.stat().st_mode | 0o111)
    stamp = {"commit": git_commit(APP), "plugin_version": plugin_version(repo), "files": count}   # no paths: it ships in the app
    (out / ".stamp").write_text(json.dumps(stamp, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{count} files -> {out}")
    print(f"  commit {stamp['commit']}, plugin {stamp['plugin_version']}")


if __name__ == "__main__":
    main()
