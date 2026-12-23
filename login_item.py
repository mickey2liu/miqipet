"""「登录时启动」: the LaunchAgent (macOS), the Run registry value (Windows), the autostart entry (Linux).
Split out of app.py."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import core
from applog import log
from i18n import tr

LAUNCH_AGENT = Path.home() / "Library" / "LaunchAgents" / "dev.miqi.pet.plist"
LINUX_AUTOSTART = Path.home() / ".config" / "autostart" / "miqipet.desktop"
LINUX_LAUNCHER = Path.home() / ".local" / "share" / "applications" / "miqipet.desktop"


# Windows: a value under HKCU\...\Run (MiqiPet.exe has no console window, so no wrapper is needed).
# Older versions used a .vbs in the Startup folder, which wscript.exe read as ANSI: a user name in
# Chinese broke it at every login. That file still counts as on, and goes when the item is rewritten
WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WIN_RUN_VALUE = "MiqiPet"


def windows_startup() -> Path:
    """The old login item (a .vbs in the Startup folder): only removed now."""
    return Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "miqipet.vbs"


def login_item_path() -> Path:
    if sys.platform == "darwin":
        return LAUNCH_AGENT
    if sys.platform == "win32":
        return windows_startup()
    return LINUX_AUTOSTART


def _win_run_value() -> str | None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, WIN_RUN_VALUE)
            return str(value)
    except OSError:
        return None


def login_enabled() -> bool:
    if sys.platform == "win32":
        return _win_run_value() is not None or windows_startup().exists()
    return login_item_path().exists()


def _set_win_login(argv: list | None) -> None:
    """Writes (argv) or removes (None) the Run value; the old Startup .vbs goes either way. Raises OSError."""
    import winreg
    if argv is None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, WIN_RUN_VALUE)
        except FileNotFoundError:
            pass
    else:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, WIN_RUN_VALUE, 0, winreg.REG_SZ, subprocess.list2cmdline(argv))
    windows_startup().unlink(missing_ok=True)


def migrate_login_item() -> None:
    """Windows: an old Startup .vbs becomes the Run value (same command, written again)."""
    if sys.platform == "win32" and windows_startup().exists():
        error = set_login(True)
        log(f"login item: moved from the Startup folder to the registry{f' ({error})' if error else ''}")


def _login_command() -> list | str:
    """What the login item runs: the frozen executable itself, or uv + this checkout's app.py.
    A str is the error to show instead."""
    if core.FROZEN:
        return [sys.executable, "--background"]
    uv = shutil.which("uv")
    if uv is None:
        return tr("找不到 uv，没法设置登录时启动")
    if sys.platform == "win32":
        uv = shutil.which("uvw") or uv   # the windowless launcher
    return [uv, "run", str(core.HERE / "app.py"), "--background"]


def _quoted(argv: list, quote: str) -> str:
    """argv as one command line for a .desktop file's Exec= (the Desktop Entry rules): an argument
    with anything but plain characters goes in double quotes, with " ` $ and \\ escaped inside; a
    literal % is doubled (single ones are field codes). `quote` is the quote character."""
    def one(arg: str) -> str:
        arg = arg.replace("%", "%%")
        if re.fullmatch(r"[A-Za-z0-9_@+=:,.-]+", arg):
            return arg
        return quote + re.sub(r'(["`$\\])', r"\\\1", arg) + quote
    return " ".join(one(a) for a in argv)


def _desktop_entry(argv: list) -> str:
    """A freedesktop .desktop file for argv, with the app's icon."""
    return ("[Desktop Entry]\nType=Application\nName=MiqiPet\nComment=Desktop pet for coding agents\n"
            f"Exec={_quoted(argv, chr(34))}\nTryExec={argv[0]}\nIcon={core.BASE / 'assets' / 'app-icon-1024.png'}\n"
            "Terminal=false\nCategories=Utility;\nStartupWMClass=MiqiPet\n")


def ensure_launcher() -> None:
    """Linux, the packaged app: an entry in the desktop's application menu
    (~/.local/share/applications/miqipet.desktop). The app is a folder unpacked from a zip, with no
    installer to make one; written again whenever the folder moved. TryExec hides the entry once
    the folder is deleted."""
    if not sys.platform.startswith("linux") or not core.FROZEN:
        return
    wanted = _desktop_entry([sys.executable])
    try:
        if LINUX_LAUNCHER.is_file() and LINUX_LAUNCHER.read_text(encoding="utf-8") == wanted:
            return
        LINUX_LAUNCHER.parent.mkdir(parents=True, exist_ok=True)
        LINUX_LAUNCHER.write_text(wanted, encoding="utf-8")
        log(f"launcher entry written: {LINUX_LAUNCHER}")
    except OSError as e:
        log(f"launcher entry: {e}")


def set_login(on: bool) -> str | None:
    """Writes or removes the login item. The app's own path is in it (uv and app.py in a checkout,
    the executable when frozen): after moving it, tick the box off and on again to rewrite it."""
    path = login_item_path()
    try:
        if sys.platform == "win32":
            if not on:
                _set_win_login(None)
                return None
            argv = _login_command()
            if isinstance(argv, str):
                return argv
            _set_win_login(argv)
            return None
        if not on:
            # Only the file: launchd reads it at the next login. Booting the job out would also
            # stop its process, and that is this app when the login item started it
            path.unlink(missing_ok=True)
            return None
        argv = _login_command()
        if isinstance(argv, str):
            return argv
        path.parent.mkdir(parents=True, exist_ok=True)
        if sys.platform == "darwin":
            import plistlib
            path.write_bytes(plistlib.dumps({
                "Label": "dev.miqi.pet",
                "ProgramArguments": argv,   # launchd's PATH is short: full paths
                "RunAtLoad": True,
                "ProcessType": "Interactive",
            }))
        else:
            path.write_text(_desktop_entry(argv) + "X-GNOME-Autostart-enabled=true\n", encoding="utf-8")
    except OSError as e:
        return tr("写不进登录项：{0}", e)
    return None
