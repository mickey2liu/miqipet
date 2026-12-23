#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Add or remove MiqiPet's hooks in Cursor's user-level hooks.json.

    uv run tools/cursor_hooks.py install      # or: uninstall
    uv run tools/cursor_hooks.py install --file <project>/.cursor/hooks.json

User-level hooks rather than a Cursor plugin: cursor-agent only runs
beforeSubmitPrompt / stop when user or project hooks define them, so a plugin
alone never shows thinking or done there. Entries point at this checkout's
hook.sh (hook.py on Windows; MiqiPet.exe --hook in the packaged Windows app), so
edits take effect without reinstalling; run install again after moving the repo.
Other tools' entries in the file are left alone.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import sys
import tempfile
from pathlib import Path

EVENTS = [
    "sessionStart", "beforeSubmitPrompt", "preToolUse", "postToolUse",
    "postToolUseFailure", "preCompact", "stop", "sessionEnd",
]
SCRIPTS = Path(__file__).resolve().parent.parent / "plugin" / "scripts"
HOOK = SCRIPTS / ("hook.py" if sys.platform == "win32" else "hook.sh")
# Any MiqiPet hook.py / hook.sh / MiqiPet.exe --hook run with the cursor argument, wherever it was
OURS = re.compile(r"""(?:scripts/hook\.(?:py|sh)['"]?|MiqiPet(?:\.exe)?['"]? --hook) cursor\b""", re.IGNORECASE)


def packaged_windows() -> bool:
    """This file running inside the packaged MiqiPet on Windows (the app runs it in its own process,
    agents.py _run_hooks_script). There is no uv or Python there: entries run `MiqiPet.exe --hook
    <args>`, which runs the bundled hook.py with those arguments and always exits 0."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def ps_quote(text: str) -> str:
    """A PowerShell literal: single quotes, none of $ ` " expanded; a ' inside is doubled."""
    return "'" + text.replace("'", "''") + "'"


def command() -> str:
    if packaged_windows():
        # PowerShell: & runs a quoted path. Piping the output makes it wait for the (windowed)
        # executable, so the hooks of one session stay in order; the output is empty anyway.
        return f"& {ps_quote(sys.executable)} --hook cursor | Out-Null"
    if sys.platform == "win32":
        # Cursor runs hooks through PowerShell, where `|| true` is a syntax
        # error; uv's exit code 2 doesn't survive powershell -Command anyway.
        return f'uv run "{HOOK}" cursor'
    # hook.sh picks uv or python3 (Cursor started from the Dock often has no uv
    # on PATH) and always exits 0; the `|| true` is belt and braces, since a
    # non-zero exit is "block the action" to Cursor.
    return f"sh {shlex.quote(str(HOOK))} cursor || true"


def is_ours(entry: object) -> bool:
    cmd = entry.get("command", "") if isinstance(entry, dict) else ""
    return isinstance(cmd, str) and bool(OURS.search(cmd.replace("\\", "/")))


def load(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "hooks": {}}
    by_hand = (f"edit it by hand: under \"hooks\", add {{\"command\": {json.dumps(command(), ensure_ascii=False)}, "
               f"\"timeout\": 5}} to each of {', '.join(EVENTS)}")
    try:
        config = json.loads(path.read_text(encoding="utf-8") or "{}")
    except ValueError as e:
        sys.exit(f"{path} is not plain JSON ({e}); {by_hand}")
    if not isinstance(config, dict) or not isinstance(config.get("hooks", {}), dict):
        sys.exit(f"{path} has no hooks object; {by_hand}")
    config.setdefault("version", 1)
    config.setdefault("hooks", {})
    return config


def save(path: Path, config: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".hooks-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)
        f.write("\n")
    if path.exists():
        os.chmod(tmp, path.stat().st_mode & 0o777)
    os.replace(tmp, path)


def main(argv: list | None = None, out=None) -> None:
    """argv and out: for the desktop app, which calls this in its own process (no global stdout)."""
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["install", "uninstall"])
    parser.add_argument("--file", type=Path, default=Path.home() / ".cursor" / "hooks.json")
    args = parser.parse_args(argv)

    config = load(args.file)
    hooks = config["hooks"]
    for event in list(hooks):
        if isinstance(hooks[event], list):
            hooks[event] = [e for e in hooks[event] if not is_ours(e)]
            if not hooks[event]:
                del hooks[event]
    if args.action == "install":
        for event in EVENTS:
            hooks.setdefault(event, []).append({"command": command(), "timeout": 5})
    if args.file.exists() or args.action == "install":
        save(args.file, config)
    done = "added" if args.action == "install" else "removed"
    print(f"MiqiPet hooks {done}: {args.file}", file=out)
    if args.action == "install":
        print(f"  -> {command()}", file=out)


if __name__ == "__main__":
    main()
