"""Where the hook plugin is, and the daemon's portfile, log and config folder (the same rules as
hook/plugin/scripts/hook.py).

HOOK is the folder with the agent plugin (plugin/, the marketplaces, tools/cursor_hooks.py and
qoder_hooks.py, dist/):
hook/ in a checkout, the snapshot tools/bundle_repo.py bundles at BASE/miqipet-plugin when frozen
(the name shows up in the agents' hook configs, so it stays). None if it is missing.

FROZEN is true inside a PyInstaller build; BASE is then the unpacked bundle (sys._MEIPASS), where
web/, assets/, VERSION and the hook snapshot live. In a checkout BASE is
this folder. Everything that used to derive a path from __file__ goes through BASE.
Standard library only; tools/build.py uses it too.
"""

from __future__ import annotations

import os
import re
import socket
import sys
import tempfile
from pathlib import Path
from i18n import N_

HERE = Path(__file__).resolve().parent
FROZEN = bool(getattr(sys, "frozen", False)) and hasattr(sys, "_MEIPASS")
BASE = Path(sys._MEIPASS) if FROZEN else HERE   # noqa: SLF001
# Where this program's source is published (GPL-3.0): the settings page links to it, and the packed
# DeepSeek plugin is fetched from it (agents.py). A modified version published elsewhere changes this.
SOURCE_URL = "https://github.com/mickey2liu/miqipet"

# The line protocol this app reads (hook/protocol.json). The daemon says which one it speaks in its
# control replies ("proto"); one from before versions says nothing, which counts as 0.
PROTOCOL = 1
PORTFILE = Path(tempfile.gettempdir()) / "miqipet.port"
LOGFILE = Path(tempfile.gettempdir()) / "miqipet-daemon.log"
HOOK_HINT = N_("MiqiPet 的工具接入组件缺失，请重新安装 MiqiPet")


def real_home() -> Path:
    """The account's home, not $HOME, which can be replaced (the plugin sandboxes do)."""
    if os.name == "posix":
        import pwd
        return Path(pwd.getpwuid(os.getuid()).pw_dir)
    return Path.home()


def system_env(extra: dict | None = None) -> dict:
    """The environment for a program that is not ours (a browser, pkill, an agent's command line).
    The packaged Linux app runs with LD_LIBRARY_PATH pointing into its own _internal/ (PyInstaller's
    bootloader sets it and keeps the user's value in LD_LIBRARY_PATH_ORIG): a system program started
    with that would load our copies of libstdc++, libz and friends, built on another distribution,
    and may not start at all. Everywhere else this is os.environ plus `extra`. Not for our own
    executable (--daemon, --background): its bootloader sets the variable again itself."""
    env = {**os.environ, **(extra or {})}
    if FROZEN and sys.platform.startswith("linux"):
        original = env.pop("LD_LIBRARY_PATH_ORIG", None)
        if original:
            env["LD_LIBRARY_PATH"] = original
        else:
            env.pop("LD_LIBRARY_PATH", None)
    return env


def open_browser(url: str) -> bool:
    """webbrowser.open, with the system's own libraries on Linux (system_env)."""
    import webbrowser
    if FROZEN and sys.platform.startswith("linux"):
        import shutil
        import subprocess
        opener = shutil.which("xdg-open")
        if opener:
            subprocess.Popen([opener, url], env=system_env(), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return True
    return webbrowser.open(url)


def find_hook() -> Path | None:
    path = BASE / "miqipet-plugin" if FROZEN else HERE / "hook"
    return path.resolve() if (path / "plugin" / "scripts" / "daemon.py").is_file() else None


HOOK = find_hook()


def scrub(text: str) -> str:
    """Text the user will see: the app's own locations never show up as paths (they are an
    implementation detail that only confuses), and the home directory shrinks to ~."""
    out = str(text)
    for marker, name in ((str(HOOK) if HOOK else "", "MiqiPet"), (str(BASE), "MiqiPet"), (str(HERE), "MiqiPet")):
        if marker and marker != "/":
            out = out.replace(marker, name)
    return scrub_home(out)


_home_patterns: list = []


def _home_res() -> list:
    """Regexes for the home folder as it shows up in logs and reports: the account's home and $HOME,
    with any mix of / and \\ between the parts (Windows paths, and JSON's escaped \\\\), the drive
    letter and the rest in any case on Windows. Not followed by more of a name: C:\\Users\\Al is not
    C:\\Users\\Alice's home."""
    if _home_patterns:
        return _home_patterns
    homes = {str(real_home()), str(Path.home()), os.environ.get("USERPROFILE") or ""}
    for home in sorted(homes, key=len, reverse=True):   # the longer first: one may contain the other
        parts = [p for p in re.split(r"[\\/]+", home) if p]
        if not parts or (len(parts) == 1 and parts[0].endswith(":")):
            continue   # "/", "C:\": everything would match
        lead = r"[\\/]+" if home[:1] in "/\\" else ""
        body = r"[\\/]+".join(re.escape(p) for p in parts)
        flags = re.IGNORECASE if os.name == "nt" else 0
        _home_patterns.append(re.compile(lead + body + r"(?![\w.-])", flags))
    return _home_patterns


def scrub_home(text: str) -> str:
    """The home folder → "~" (only that; scrub() also hides the app's own folders, for the UI)."""
    out = str(text)
    for pattern in _home_res():
        out = pattern.sub("~", out)
    return out


def scrub_tree(value):
    """scrub_home on every string inside dicts / lists / tuples (keys too), before anything is serialised."""
    if isinstance(value, str):
        return scrub_home(value)
    if isinstance(value, dict):
        return {scrub_tree(k) if isinstance(k, str) else k: scrub_tree(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub_tree(v) for v in value]
    return value


def daemon_script() -> Path | None:
    return HOOK / "plugin" / "scripts" / "daemon.py" if HOOK else None


def config_path() -> Path:
    override = os.environ.get("MIQIPET_CONFIG")
    return Path(override) if override else real_home() / ".miqipet" / "config.json"


def daemon_endpoint() -> tuple[int, str | None] | None:
    """(port, token) of the daemon, the same rules as hook.py's read_endpoint(): <config dir>/daemon.port
    (line 1 the port, line 2 the token that subscriptions and control lines must carry), else the legacy
    <tempdir>/miqipet.port (the port alone) of a daemon from before the token."""
    for path in (config_path().with_name("daemon.port"), PORTFILE):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
            port = int(lines[0].strip())
        except (OSError, ValueError, IndexError):
            continue
        if 0 < port < 65536:
            return port, (lines[1].strip() or None) if len(lines) > 1 else None
    return None


def probe_daemon() -> tuple[int, str | None] | None:
    """(port, token) of the daemon if something answers there, same as hook.py's probe."""
    found = daemon_endpoint()
    if found is None:
        return None
    try:
        with socket.create_connection(("127.0.0.1", found[0]), timeout=0.2):
            return found
    except OSError:
        return None
