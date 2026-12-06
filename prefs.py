"""The files the desktop app keeps in the config folder: desktop.json (the pet's preferences), and the
two shared contracts with the plugin, config.json's daemon_argv (hook.py) and hook-exe (hook.sh).
Split out of app.py."""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
from pathlib import Path

import core
import i18n
from applog import log

PREFS_PATH = core.config_path().with_name("desktop.json")
DEFAULT_PREFS = {"show": True, "level": "top", "click_through": False, "fullscreen": False, "gaze": True,
                 "scale": 1, "theme": 1, "flash": True, "onboarded": False,
                 "notify": True, "sound": False,   # a session waiting for the user or failing: system notification, sound
                 "approve": True,   # a CLI's permission request can be answered from the menu (approvals.py)
                 # 「自动检查更新」: ask the server for a newer version after launch and every 6 h (updater.py).
                 # Off: the server is only asked when 检查更新 is clicked
                 "update_auto": True,
                 # 「精确跳到窗口」(macOS): clicking a session also picks its window among the terminal's by
                 # title, through the Accessibility API (mac_windows.py). Off: no permission asked, the
                 # terminal only comes forward when it has no interface of its own (jump.py, layer 4)
                 "precise_jump": False,
                 "snap_more": False,   # 「贴边更多」: also the top edge, and around the menu bar and the Dock (macOS)
                 "deck_show": False,   # 副屏看板: full-screen session command deck on a chosen display
                 "deck_auto": False,   # show automatically when a secondary display is attached, hide when removed
                 "deck_screen": "secondary",   # "secondary" | "primary" | platform display id
                 "deck_level": "normal",       # "normal" | "desktop" | "top"
                 "deck_immersive": False,      # macOS secondary + top: cover menu bar & Dock too
                 "deck_flash": True,           # flash edges / header when any session waits or fails
                 "lang": "auto",               # the interface's language: "auto" (the system's) or one of i18n.LANGS
                 "x": None, "y": None}   # onboarded: the first-run guide in the settings window was finished or skipped
LEVELS = ("top", "normal", "desktop")   # above every window (below the menu bar) / an ordinary window / on the wallpaper
PKG_THEME = re.compile(r"^pkg:[a-z0-9][a-z0-9_-]{0,47}$")   # an old "pkg:<key>" preference: app.valid_theme maps it to the built-in theme


def write_atomic(path: Path, text: str) -> None:
    """Through a temporary file of its own next to path (a random name: two threads, or the daemon
    writing config.json too, never share one), then os.replace. Raises OSError."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        if os.name == "posix":
            os.chmod(tmp, 0o644)   # mkstemp makes it 600; these files were 644
        os.replace(tmp, path)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise


def load_prefs() -> dict:
    prefs = dict(DEFAULT_PREFS)
    try:
        saved = json.loads(PREFS_PATH.read_text(encoding="utf-8")).get("pet", {})
    except FileNotFoundError:
        return prefs
    except (OSError, ValueError, AttributeError) as e:
        log(f"ignoring {PREFS_PATH}: {e}")
        return prefs
    for key, default in DEFAULT_PREFS.items():
        value = saved.get(key, default)
        if key in ("x", "y"):
            prefs[key] = value if isinstance(value, int) else None
        elif isinstance(default, bool):
            prefs[key] = value if isinstance(value, bool) else default
        elif key == "scale":
            prefs[key] = value if value in (1, 2) else default
        elif key in ("level", "deck_level"):
            prefs[key] = value if value in LEVELS else default
        elif key == "lang":
            prefs[key] = value if value in i18n.LANGS else default
        elif key == "deck_screen":
            prefs[key] = value.strip() if isinstance(value, str) and 1 <= len(value.strip()) <= 80 else default
        elif key == "theme" and isinstance(value, str):
            prefs[key] = value if PKG_THEME.match(value) else default
        else:
            prefs[key] = value if isinstance(value, int) and not isinstance(value, bool) else default
    return prefs


_prefs_lock = threading.Lock()


def save_prefs(prefs: dict) -> None:
    """Menu, settings page, drag and style checks save from different threads: one at a time, each
    a complete snapshot of the dict at that moment."""
    with _prefs_lock:
        try:
            write_atomic(PREFS_PATH, json.dumps({"pet": dict(prefs)}, indent=2) + "\n")
        except (OSError, RuntimeError) as e:   # RuntimeError: the dict changed while it was copied
            log(f"cannot save {PREFS_PATH}: {e}")


def write_daemon_argv() -> None:
    """config.json's `daemon_argv` is a shared contract with the repository's hook.py: an argv that
    starts the daemon when there is no uv. Only the frozen app writes it, as [this executable,
    "--daemon"]; a checkout removes a stale one so hook.py goes back to running daemon.py itself.
    The other keys (serial_port, last_sent, ...) are kept; an unreadable file is left alone."""
    path = core.config_path()
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        config = {}
    except (OSError, ValueError) as e:
        log(f"not touching {path}: {e}")
        return
    if not isinstance(config, dict):
        log(f"not touching {path}: not a JSON object")
        return
    wanted = [sys.executable, "--daemon"] if core.FROZEN else None
    if wanted is None:
        if "daemon_argv" not in config:
            return
        del config["daemon_argv"]
    else:
        if config.get("daemon_argv") == wanted:
            return
        config["daemon_argv"] = wanted
    try:
        write_atomic(path, json.dumps(config, ensure_ascii=False, indent=2) + "\n")
    except OSError as e:
        log(f"cannot write {path}: {e}")


def write_hook_exe() -> None:
    """<config dir>/hook-exe is a shared contract with the repository's hook.sh: one line, the path of
    an executable that runs a hook call as `<it> --hook <args...>`. hook.sh uses it last, when there is
    no uv and no Python (Windows without Python, a Mac without the Command Line Tools). Same rules as
    daemon_argv: only the frozen app writes it (sys.executable), every start; a checkout removes it.
    Windows gets forward slashes (C:/Users/.../MiqiPet.exe): Git Bash, which runs hook.sh there, takes
    that form as a path; with backslashes it would look the name up on PATH."""
    path = core.config_path().with_name("hook-exe")
    if not core.FROZEN:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        except OSError as e:
            log(f"cannot remove {path}: {e}")
        return
    wanted = (Path(sys.executable).as_posix() if sys.platform == "win32" else sys.executable) + "\n"
    try:
        if path.read_text(encoding="utf-8") == wanted:
            return
    except (OSError, ValueError):
        pass
    try:
        write_atomic(path, wanted)
    except OSError as e:
        log(f"cannot write {path}: {e}")
