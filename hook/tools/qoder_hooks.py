#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Add or remove MiqiPet's hooks in Qoder's user-level settings.json.

    uv run tools/qoder_hooks.py install      # or: uninstall
    uv run tools/qoder_hooks.py install --file <project>/.qoder/settings.json

Qoder (the app and qodercli) runs Claude Code style hooks from the "hooks"
object of ~/.qoder/settings.json (~/.qoder-cn/ for the China build), with the
same event names and stdin payload, so hook.py only needs to know the source:
the entries run hook.sh (hook.py on Windows; MiqiPet.exe --hook in the packaged Windows
app) with the qoder argument. Exec form
(command + args) so a repo path with spaces needs no quoting, and async so a
slow hook never holds up the agent. Entries point at this checkout, so edits
take effect without reinstalling; run install again after moving the repo.
Other entries and settings in the file are left alone.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

# Same events as plugin/hooks/hooks.json (Claude Code); Qoder fires all of them
EVENTS = [
    "SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "PostToolUseFailure",
    "PermissionRequest", "Notification", "PreCompact", "PostCompact", "Stop", "StopFailure",
    "SubagentStart", "SubagentStop", "SessionEnd",
]
NAME = "miqipet"
SCRIPTS = Path(__file__).resolve().parent.parent / "plugin" / "scripts"
CONFIG_DIRS = [Path.home() / ".qoder", Path.home() / ".qoder-cn"]


def packaged_windows() -> bool:
    """This file running inside the packaged MiqiPet on Windows (the app runs it in its own process,
    agents.py _run_hooks_script). There is no uv or Python there: entries run `MiqiPet.exe --hook
    <args>`, which runs the bundled hook.py with those arguments and always exits 0."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def handler() -> dict:
    if packaged_windows():   # exec form: no shell, so no quoting
        return {"type": "command", "command": sys.executable, "args": ["--hook", "qoder"],
                "name": NAME, "async": True, "timeout": 10}
    if sys.platform == "win32":
        # Exec form: no shell, so no `|| true`; Qoder treats any exit but 2 as non-blocking
        return {"type": "command", "command": "uv", "args": ["run", str(SCRIPTS / "hook.py"), "qoder"],
                "name": NAME, "async": True, "timeout": 10}
    # hook.sh picks uv or python3 (an app started from the Dock often has no uv on PATH) and always exits 0
    return {"type": "command", "command": "/bin/sh", "args": [str(SCRIPTS / "hook.sh"), "qoder"],
            "name": NAME, "async": True, "timeout": 10}


def is_ours(handler: object) -> bool:
    """Any MiqiPet entry, wherever the repo was: named miqipet, or running scripts/hook.* (or
    MiqiPet --hook) with qoder."""
    if not isinstance(handler, dict):
        return False
    if handler.get("name") == NAME:
        return True
    words = [handler.get("command")] + list(handler.get("args") or [])
    text = " ".join(w for w in words if isinstance(w, str)).replace("\\", "/")
    return ("scripts/hook." in text or "--hook" in text and "miqipet" in text.lower()) and "qoder" in text


def load(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        config = json.loads(path.read_text(encoding="utf-8") or "{}")
    except ValueError as e:
        sys.exit(f"{path} is not plain JSON ({e}); fix it by hand, then run this again")
    if not isinstance(config, dict) or not isinstance(config.get("hooks", {}), dict):
        sys.exit(f"{path} has an unexpected \"hooks\" value; fix it by hand, then run this again")
    return config


def save(path: Path, config: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".settings-", suffix=".json")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)
        f.write("\n")
    if path.exists():
        os.chmod(tmp, path.stat().st_mode & 0o777)   # Qoder keeps it 0600
    os.replace(tmp, path)


def update(path: Path, install: bool) -> None:
    config = load(path)
    hooks = config.setdefault("hooks", {})
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept = []
        for group in groups:
            if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                group["hooks"] = [h for h in group["hooks"] if not is_ours(h)]
                if not group["hooks"]:
                    continue
            kept.append(group)
        if kept:
            hooks[event] = kept
        else:
            del hooks[event]
    if install:
        for event in EVENTS:
            hooks.setdefault(event, []).append({"hooks": [handler()]})
    if not hooks:
        del config["hooks"]
    if path.exists() or install:
        save(path, config)


def main(argv: list | None = None, out=None) -> None:
    """argv and out: for the desktop app, which calls this in its own process (no global stdout)."""
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["install", "uninstall"])
    parser.add_argument("--file", type=Path, action="append",
                        help="settings.json to change (default: ~/.qoder and ~/.qoder-cn, whichever exist)")
    args = parser.parse_args(argv)

    files = args.file or [d / "settings.json" for d in CONFIG_DIRS if d.is_dir()]
    if not files:
        sys.exit("Qoder's settings folder (~/.qoder) is not there; open Qoder once, then run this again")
    install = args.action == "install"
    for path in files:
        update(path, install)
        print(f"MiqiPet hooks {'added' if install else 'removed'}: {path}", file=out)
    if install:
        h = handler()
        print(f"  -> {h['command']} {' '.join(h['args'])}", file=out)


if __name__ == "__main__":
    main()
