#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Add or remove MiqiPet's hooks in Antigravity's global hooks.json.

    uv run tools/antigravity_hooks.py install      # or: uninstall
    uv run tools/antigravity_hooks.py install --file <project>/.agents/hooks.json

Antigravity (the agy CLI, the desktop app and the IDE) reads ~/.gemini/config/hooks.json: an object
of named hook groups, each mapping an event to handlers. Handlers are `{"type": "command", "command":
"<shell line>"}` only (no exec form, no async), so the line is quoted here. The payload has no event
name, so each entry passes its event as the second argument: `hook.sh antigravity PreToolUse`.
hook.py writes nothing to stdout, and Antigravity reads an empty reply as "go on".

Events: SessionStart, PreInvocation (the model is about to be called: thinking), PreToolUse and
PostToolUse (working), Stop (done; error on failure, Interrupt on USER_CANCELED, or working when
fullyIdle is false because a background task/script is still running). PostInvocation is left out:
it only ever sits between the model's answer and the tool or Stop that follows. There is no event
for a pending approval or the end of a conversation, so there is no waiting state and a session
only goes away when the daemon times it out.

The group is named miqipet; other groups in the file are left alone. Entries point at this checkout,
so edits take effect without reinstalling; run install again after moving the repo.
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path

NAME = "miqipet"
SCRIPTS = Path(__file__).resolve().parent.parent / "plugin" / "scripts"
DEFAULT_FILE = Path.home() / ".gemini" / "config" / "hooks.json"
FLAT_EVENTS = ["SessionStart", "PreInvocation", "Stop"]       # the matcher is ignored: handlers sit under the event
TOOL_EVENTS = ["PreToolUse", "PostToolUse"]                   # matched by tool name; "*" is all of them
TIMEOUT_S = 10


def packaged_windows() -> bool:
    """This file running inside the packaged MiqiPet on Windows (the app runs it in its own process,
    agents.py _run_hooks_script). There is no uv or Python there: entries run `MiqiPet.exe --hook
    <args>`, which runs the bundled hook.py with those arguments and always exits 0."""
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def ps_quote(text: str) -> str:
    """A PowerShell literal: single quotes, none of $ ` " expanded; a ' inside is doubled."""
    return "'" + text.replace("'", "''") + "'"


def command(event: str) -> str:
    if packaged_windows():
        # PowerShell, like Cursor's: & runs a quoted path; piping the output makes it wait
        return f"& {ps_quote(sys.executable)} --hook antigravity {event} | Out-Null"
    if sys.platform == "win32":
        return f'uv run "{SCRIPTS / "hook.py"}" antigravity {event}'
    # hook.sh picks uv or python3 (an app started from the Dock often has no uv on PATH) and always exits 0
    return f"/bin/sh {shlex.quote(str(SCRIPTS / 'hook.sh'))} antigravity {event}"


def handler(event: str) -> dict:
    return {"type": "command", "command": command(event), "timeout": TIMEOUT_S}


def is_ours(h: object) -> bool:
    """Any MiqiPet handler, wherever the repo was: running scripts/hook.* (or MiqiPet --hook) with
    antigravity."""
    if not isinstance(h, dict):
        return False
    text = str(h.get("command") or "").replace("\\", "/")
    return ("scripts/hook." in text or "--hook" in text and "miqipet" in text.lower()) and "antigravity" in text


def load(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        config = json.loads(path.read_text(encoding="utf-8") or "{}")
    except ValueError as e:
        sys.exit(f"{path} is not plain JSON ({e}); fix it by hand, then run this again")
    if not isinstance(config, dict):
        sys.exit(f"{path} is not a JSON object; fix it by hand, then run this again")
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


def strip_ours(config: dict) -> None:
    """Take every MiqiPet handler out of every group; drop what that leaves empty."""
    for name in list(config):
        group = config[name]
        if not isinstance(group, dict):
            continue
        for event in list(group):
            entries = group[event]
            if not isinstance(entries, list):
                continue
            kept = []
            for entry in entries:
                if isinstance(entry, dict) and isinstance(entry.get("hooks"), list):   # matcher form
                    entry["hooks"] = [h for h in entry["hooks"] if not is_ours(h)]
                    if not entry["hooks"]:
                        continue
                elif is_ours(entry):
                    continue
                kept.append(entry)
            if kept:
                group[event] = kept
            else:
                del group[event]
        if not [k for k in group if k != "enabled"]:   # only our own (or an emptied) group goes
            if name == NAME or not group:
                del config[name]


def update(path: Path, install: bool) -> None:
    config = load(path)
    strip_ours(config)
    if install:
        group: dict = {e: [handler(e)] for e in FLAT_EVENTS}
        group.update({e: [{"matcher": "*", "hooks": [handler(e)]}] for e in TOOL_EVENTS})
        config[NAME] = group
    if path.exists() or install:
        save(path, config)


def main(argv: list | None = None, out=None) -> None:
    """argv and out: for the desktop app, which calls this in its own process (no global stdout)."""
    out = out or sys.stdout
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("action", choices=["install", "uninstall"])
    parser.add_argument("--file", type=Path, action="append",
                        help=f"hooks.json to change (default: {DEFAULT_FILE})")
    args = parser.parse_args(argv)

    install = args.action == "install"
    for path in args.file or [DEFAULT_FILE]:
        update(path, install)
        print(f"MiqiPet hooks {'added' if install else 'removed'}: {path}", file=out)
    if install:
        print(f"  -> {command('<event>')}", file=out)


if __name__ == "__main__":
    main()
