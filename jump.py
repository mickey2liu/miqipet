"""Bring the window (and tab, and pane) a session runs in to the front: the pet's click-to-jump,
the Command Deck's cards, the menu's "去看看", a notification's click.

What a session is told apart by comes from hook.py's desktop fields ("x" in every line):
term the app the hook ran under (a bundle id, else TERM_PROGRAM: a
hint only, it is inherited and can be any app's), pid the CLI, cwd its folder, and what each
terminal or multiplexer names the session's place by (iterm, tty, hc, tmux + tsock, wez,
kitty + ksock, vsc). In layers, macOS:

1. An IDE (the VS Code family, JetBrains, Zed...), running: `open -b <bundle> <cwd>` focuses the
   window that has the folder open.
2. Inside a multiplexer, pick the pane there first. Herdr (hc): `herdr-app do pane.focus`, done.
   tmux (tmux, tsock): select its window and pane, switch the most recently used client to it;
   from then on the terminal to bring forward is that client's (its pid and tty), since the CLI's
   own process tree ends at the tmux server.
3. The terminal's own way to select a tab: iTerm2 (session id, or the tty under tmux) and
   Terminal.app (tty) by AppleScript; WezTerm (`wezterm cli activate-pane`); kitty (`kitty @
   focus-window`, when remote control listens).
4. Any other terminal: the app the CLI (or the tmux client) really runs in, the first regular app
   up its parent chain (else the app of the bundle id, if running), activated; then, with the
   辅助功能 permission, the window or native tab whose title has the session's title or folder is
   raised (mac_windows.py). Without the permission and with several windows, the app comes
   forward and the user is told how to allow it (macOS's own dialog the first time).

Windows has no jump; Linux is desktop_linux.jump(). Nothing here runs anything from the line but
fixed commands with the values as arguments (never a shell). The values come from any local
process that can write to the daemon, so they are checked first: ids by pattern, a folder must be
an existing absolute path (so `open` never reads it as an option), a socket an existing absolute
path, and what goes into AppleScript is escaped as a string literal.
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from i18n import tr

# TERM_PROGRAM → bundle id, for hooks that ran without __CFBundleIdentifier (a tmux pane has the
# server's environment, a login shell started by launchd has none)
TERM_BUNDLES = {
    "Apple_Terminal": "com.apple.Terminal",
    "iTerm.app": "com.googlecode.iterm2",
    "vscode": "com.microsoft.VSCode",   # Cursor and Windsurf also say vscode, but they set the bundle id too
    "WezTerm": "com.github.wez.wezterm",
    "ghostty": "com.mitchellh.ghostty",
    "WarpTerminal": "dev.warp.Warp-Stable",
    "Hyper": "co.zeit.hyper",
    "kitty": "net.kovidgoyal.kitty",
    "Alacritty": "org.alacritty",
    "Tabby": "org.tabby",
    "rio": "com.raphaelamorim.rio",
}
# Apps that take a folder: focusing the window that has it open. Besides these, any app whose
# integrated terminal says TERM_PROGRAM=vscode (x.vsc: a VS Code fork) and JetBrains' IDEs.
IDE_BUNDLES = {"com.microsoft.VSCode", "com.microsoft.VSCodeInsiders", "com.todesktop.230313mzl4w4u92",   # Cursor
               "com.exafunction.windsurf", "dev.zed.Zed", "dev.zed.Zed-Preview", "com.vscodium",
               "com.google.android.studio", "com.google.antigravity", "com.qoder.app", "com.trae.app",
               "dev.kiro.desktop"}
TERMINAL = "com.apple.Terminal"
ITERM = "com.googlecode.iterm2"
HERDR = "dev.herdr.app"
WEZTERM = "com.github.wez.wezterm"
KITTY = "net.kovidgoyal.kitty"
TIMEOUT_S = 5
BUNDLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,254}$")   # reverse-DNS: letters, digits, dots, hyphens
HC_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")    # a herdr-core terminal address: t3m, t1b
TTY_RE = re.compile(r"^/dev/ttys?[0-9]{1,4}$")
# tmux is not on a .app's PATH (/usr/bin:/bin:/usr/sbin:/sbin)
TMUX_PATHS = ("/opt/homebrew/bin/tmux", "/usr/local/bin/tmux", "/opt/local/bin/tmux", "/usr/bin/tmux")


class Note(str):
    """Not a failure: the app came forward, but not the exact window; said on the pet / deck."""


_hinted = False   # the 「精确跳到窗口」 hint on the pet / deck: once per run


def _bundle(value: str | None) -> str | None:
    return value if value and BUNDLE_RE.fullmatch(value) else None


def _folder(value: str) -> str | None:
    """An existing absolute folder, else None."""
    try:
        return value if value.startswith("/") and Path(value).is_dir() else None
    except (OSError, ValueError):
        return None


def _socket(value) -> str | None:
    """An existing absolute path (a Unix socket), else None."""
    try:
        value = str(value or "")
        return value if value.startswith("/") and Path(value).exists() else None
    except (OSError, ValueError):
        return None


def _as_string(text: str) -> str:
    """text as the inside of an AppleScript string literal."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _run(argv: list, input_text: str | None = None) -> str | None:
    """None when the command succeeded, else what went wrong."""
    try:
        r = subprocess.run(argv, input=input_text, capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)
    if r.returncode != 0:
        return (r.stderr or r.stdout or f"exit {r.returncode}").strip()[:200]
    return None


def _output(argv: list) -> str | None:
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=TIMEOUT_S)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


def _osascript(script: str) -> str | None:
    return _run(["osascript", "-"], script)


def _app_executable(bundle: str, name: str | None = None) -> str | None:
    """The installed app's main executable, or its sibling `name` in Contents/MacOS."""
    try:
        from AppKit import NSBundle, NSWorkspace
        url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(bundle)
        path = NSBundle.bundleWithURL_(url).executablePath() if url is not None else None
    except Exception:   # noqa: BLE001
        return None
    if not path:
        return None
    if name:
        sibling = Path(str(path)).with_name(name)
        return str(sibling) if sibling.exists() else None
    return str(path)


# ---- Layer 3: a terminal's own way to select a tab -------------------------------------------------

def _iterm(session_id: str = "", tty: str = "") -> str | None:
    """iTerm2: select the session (by its id from ITERM_SESSION_ID, or by tty), its tab and window.
    An error when there is no such session."""
    if session_id:   # ITERM_SESSION_ID is "w0t0p0:UUID"; the UUID is what the sessions' `id` holds
        test = f'id of s is "{_as_string(session_id.split(":")[-1])}"'
    else:
        test = f'tty of s is "{_as_string(tty)}"'
    return _osascript(f'''
tell application "iTerm2"
  repeat with w in windows
    repeat with t in tabs of w
      repeat with s in sessions of t
        if {test} then
          select s
          select t
          select w
          activate
          return
        end if
      end repeat
    end repeat
  end repeat
end tell
error "no such session"''')


def _terminal_app(tty: str) -> str | None:
    """Terminal.app: select the tab whose tty it is, its window first. An error when none."""
    tty = _as_string(tty)
    return _osascript(f'''
tell application "Terminal"
  repeat with w in windows
    repeat with t in tabs of w
      if tty of t is "{tty}" then
        set selected tab of w to t
        set index of w to 1
        activate
        return
      end if
    end repeat
  end repeat
end tell
error "no such tab"''')


def _wezterm(pane) -> bool:
    """WezTerm: activate the pane (and with it its tab and window) through its own CLI."""
    pane = str(pane or "")
    exe = _app_executable(WEZTERM, "wezterm") if pane.isdigit() and _running(WEZTERM) else None
    return exe is not None and _run([exe, "cli", "activate-pane", "--pane-id", pane]) is None


def _kitty(window, sock) -> bool:
    """kitty: focus the window (kitty's name for a pane) over remote control, which only works
    when kitty listens (listen_on, so KITTY_LISTEN_ON reached the CLI)."""
    window, sock = str(window or ""), str(sock or "")
    if not window.isdigit() or not sock.startswith("unix:") or not _running(KITTY):
        return False
    path = sock[5:]
    if not path.startswith("@") and _socket(path) is None:   # @name: an abstract socket (Linux)
        return False
    exe = _app_executable(KITTY, "kitty")
    return exe is not None and _run([exe, "@", "--to", sock, "focus-window", "--match", f"id:{window}"]) is None


# ---- Layer 2: multiplexers --------------------------------------------------------------------------

def herdr_focused(terminal: str) -> bool | None:
    """Whether Herdr's focused pane (`herdr-app status`) is the one showing terminal (`herdr-app ls`);
    None when it cannot be told. (status's "agent" is the last agent focused, not the pane's.)"""
    exe = _app_executable(HERDR) if HC_RE.fullmatch(terminal or "") else None
    if exe is None:
        return None
    try:
        def ask(command: str):
            out = _output([exe, command])
            return json.loads(out) if out else None
        status, listing = ask("status"), ask("ls")
        if not status or not listing:
            return None
        for space in listing.get("spaces") or []:
            for tab in space.get("tabs") or []:
                for t in tab.get("terminals") or []:
                    if t.get("terminal") == terminal:
                        return bool(t.get("pane")) and t.get("pane") == status.get("focused_pane")
        return False
    except (ValueError, AttributeError, TypeError):
        return None


def _herdr(terminal: str) -> bool:
    """Herdr: show the space, tab and pane that hold herdr-core terminal `terminal` (herdr-app is
    Herdr.app's own executable), then bring the window forward. herdr-core runs under launchd, so
    the CLI's parent chain never reaches the window."""
    if not HC_RE.fullmatch(terminal) or not _running(HERDR):
        return False
    exe = _app_executable(HERDR)
    if exe is None:
        return False
    # a terminal with a pane; a sub-agent without one is shown by agent.focus
    if _run([exe, "do", "pane.focus", "--terminal", terminal]) is not None \
            and _run([exe, "do", "agent.focus", "--terminal", terminal]) is not None:
        return False
    return _activate_bundle(HERDR)


def _tmux(pane, sock) -> tuple | str:
    """tmux: select the pane's window and pane, and switch the client to it: the client already on
    that session, else the one used last. (pid, tty) of that client, whose terminal is the one to
    bring forward; else a Chinese explanation."""
    pane, sock = str(pane or ""), _socket(sock)
    exe = next((p for p in TMUX_PATHS if Path(p).exists()), None) or shutil.which("tmux")
    if not re.fullmatch(r"%[0-9]{1,6}", pane) or sock is None or exe is None:
        return tr("会话在 tmux 里，但找不到那个 tmux")
    base = [exe, "-S", sock]
    session = (_output(base + ["display-message", "-p", "-t", pane, "#{session_id}"]) or "").strip()
    if not session:
        return tr("会话所在的 tmux 窗格已经不在了")
    clients = []
    for row in (_output(base + ["list-clients", "-F", "#{client_activity}\t#{client_pid}\t#{client_tty}\t#{session_id}"]) or "").splitlines():
        parts = row.split("\t")
        if len(parts) == 4 and parts[0].isdigit() and parts[1].isdigit():
            clients.append((parts[3] == session, int(parts[0]), int(parts[1]), parts[2]))
    if not clients:
        return tr("会话所在的 tmux 没有连着的终端（tmux attach 后再试）")
    on_session, _, pid, tty = max(clients)
    if not on_session:
        _run(base + ["switch-client", "-c", tty, "-t", pane])
    _run(base + ["select-window", "-t", pane])
    _run(base + ["select-pane", "-t", pane])
    return pid, tty


# ---- Layer 4: the app, then its window ------------------------------------------------------------

def _ancestors(pid: int, limit: int = 12) -> list:
    """pid and its parents, up to launchd."""
    chain = []
    try:
        while pid > 1 and len(chain) < limit:
            chain.append(pid)
            out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, timeout=2).stdout.strip()
            if not out:
                break
            pid = int(out)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return chain


def _owner(pid):
    """The first process up pid's parent chain that is a regular app (owns windows), as an
    NSRunningApplication; None. Terminal-agnostic, whatever bundle id the line says."""
    try:
        pid = int(pid)
        from AppKit import NSRunningApplication
    except Exception:   # noqa: BLE001
        return None
    for p in _ancestors(pid):
        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(p)
        if app is not None and app.activationPolicy() == 0:   # 0: regular app, in the Dock, with windows
            return app
    return None


def _running_app(bundle: str | None):
    if not bundle:
        return None
    try:
        from AppKit import NSRunningApplication
        apps = NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)
        return apps[0] if len(apps) else None
    except Exception:   # noqa: BLE001
        return None


def _vscode_like(app) -> bool:
    """An app `open -b <bundle> <folder>` focuses a window of, never a terminal (that would open a
    new window): a known IDE, or an Electron app (the VS Code forks are)."""
    bundle = str(app.bundleIdentifier() or "")
    if bundle in IDE_BUNDLES or bundle.startswith("com.jetbrains."):
        return True
    try:
        return (Path(str(app.bundleURL().path())) / "Contents" / "Frameworks" / "Electron Framework.framework").exists()
    except Exception:   # noqa: BLE001
        return False


def _activate(app) -> bool:
    try:
        from AppKit import NSApplicationActivateIgnoringOtherApps
        return bool(app.activateWithOptions_(NSApplicationActivateIgnoringOtherApps))
    except Exception:   # noqa: BLE001
        return False


def _activate_bundle(bundle: str) -> bool:
    app = _running_app(bundle)
    return (app is not None and _activate(app)) or _run(["open", "-b", bundle]) is None


def _running(bundle: str) -> bool:
    try:
        from AppKit import NSRunningApplication
        return len(NSRunningApplication.runningApplicationsWithBundleIdentifier_(bundle)) > 0
    except Exception:   # noqa: BLE001
        return True   # can't tell: let open decide


def _window(app, hints: list, precise: bool) -> str | None:
    """precise (the 「精确跳到窗口」 setting): raise the app's window / tab whose title has a hint
    (mac_windows.py), then activate the app. Off, or without the permission: only activate it.
    None when done or nothing better can be done; a Note when the app has several windows and the
    setting (once per run) or the permission (every time: the user asked for it) is what is missing.
    The system's permission dialog is only ever asked for when the setting is turned on (app.py)."""
    global _hinted
    import mac_windows
    pid = int(app.processIdentifier())
    if precise and mac_windows.trusted():
        mac_windows.raise_matching(pid, hints)   # then activating switches to its Space
        _activate(app)
        return None
    _activate(app)
    if mac_windows.window_count(pid) < 2:
        return None   # one window: the app in front is the window
    name = str(app.localizedName() or tr("终端"))
    if precise:
        return Note(tr("已切到 {0}；「精确跳到窗口」还没有权限：系统设置 › 隐私与安全性 › 辅助功能 里打开 MiqiPet", name))
    if _hinted:
        return None
    _hinted = True
    return Note(tr("已切到 {0}；要直接跳到会话所在的窗口，在 设置 › 宠物 里打开「精确跳到窗口」", name))


def describe(x: dict) -> str:
    """Where the session is, for the menu: the app's name, or the terminal's."""
    term = str(x.get("term") or "")
    names = {TERMINAL: tr("终端"), ITERM: "iTerm2", "com.microsoft.VSCode": "VS Code",
             "com.todesktop.230313mzl4w4u92": "Cursor", "com.exafunction.windsurf": "Windsurf", "dev.zed.Zed": "Zed",
             "com.google.antigravity": "Antigravity", HERDR: "Herdr",
             WEZTERM: "WezTerm", "com.mitchellh.ghostty": "Ghostty", "dev.warp.Warp-Stable": "Warp",
             KITTY: "kitty", "org.alacritty": "Alacritty", "tmux": "tmux"}
    if term in names:
        return names[term]
    if term in TERM_BUNDLES:
        return names.get(TERM_BUNDLES[term], term)
    if "." in term and sys.platform == "darwin":
        try:   # the app's own name, when it is installed
            from AppKit import NSWorkspace
            from Foundation import NSFileManager
            url = NSWorkspace.sharedWorkspace().URLForApplicationWithBundleIdentifier_(term)
            if url is not None:
                return NSFileManager.defaultManager().displayNameAtPath_(url.path()).removesuffix(".app")
        except Exception:   # noqa: BLE001
            pass
    return term


def jump(x: dict, hints: list | None = None, precise: bool = False) -> str | None:
    """Bring the session's window forward. hints: what its window title may show (the session's
    title, its name), tried before its folder; precise: the 「精确跳到窗口」 setting, which lets the
    last step use them (Accessibility). None when done; a Note when the app came forward but not
    the exact window; else a Chinese explanation for the user."""
    if not isinstance(x, dict):
        return tr("这个会话的插件太旧，不知道它在哪个终端里（更新 MiqiPet 插件后重开会话）")
    if sys.platform.startswith("linux"):
        import desktop_linux
        return desktop_linux.jump(x)   # the window of the first process up the CLI's tree that has one (X11)
    if sys.platform != "darwin":
        return tr("跳到终端暂时只支持 macOS 和 Linux")
    term = str(x.get("term") or "")
    bundle = _bundle(term if "." in term else TERM_BUNDLES.get(term))
    raw_cwd = str(x.get("cwd") or "")
    cwd = _folder(raw_cwd)
    hints = [h for h in (hints or []) if isinstance(h, str)]
    folder = re.split(r"[\\/]", raw_cwd.rstrip("/\\"))[-1]
    if folder:
        hints.append(folder)

    tmux = bool(x.get("tmux"))
    # 1. an IDE: the window with the folder open. x.vsc (a VS Code fork's terminal) trusts the app
    # really up the CLI's parent chain, not the inherited bundle id, which `open` would launch
    if cwd and not tmux:
        ide = bundle if bundle in IDE_BUNDLES or (bundle or "").startswith("com.jetbrains.") else None
        if ide is None and x.get("vsc"):
            parent = _owner(x.get("pid"))
            ide = _bundle(str(parent.bundleIdentifier() or "")) if parent is not None and _vscode_like(parent) else None
        if ide and _running(ide):
            return _run(["open", "-b", ide, cwd])

    # 2. a multiplexer: its pane first. Under tmux the terminal is the client's, and the line's
    # term, hc and iterm are what the tmux server inherited when it started: not this pane's
    pid, tty = x.get("pid"), str(x.get("tty") or "")
    if tmux:
        client = _tmux(x["tmux"], x.get("tsock"))
        if isinstance(client, str):
            return client
        pid, tty = client
        bundle = None
    elif x.get("hc") and _herdr(str(x["hc"])):
        return None

    # 3. the terminal's own tab selection
    app = _owner(pid) or _running_app(bundle)
    if app is None and tmux and x.get("hc") and _herdr(str(x["hc"])):
        return None   # the tmux client runs in Herdr (herdr-core, under launchd): its pane, at best
    owner = str(app.bundleIdentifier() or "") if app is not None else (bundle or "")
    if owner == ITERM and x.get("iterm") and not tmux and _iterm(session_id=str(x["iterm"])) is None:
        return None
    if owner == ITERM and TTY_RE.fullmatch(tty) and _iterm(tty=tty) is None:
        return None
    if owner == TERMINAL and TTY_RE.fullmatch(tty) and _terminal_app(tty) is None:
        return None
    if (x.get("wez") and not tmux and _wezterm(x["wez"])) \
            or (x.get("kitty") and not tmux and _kitty(x["kitty"], x.get("ksock"))):
        if app is not None:
            _activate(app)
        return None

    # 4. the app it runs in, then the window with its title
    if app is not None:
        return _window(app, hints, precise)
    if tmux:
        return tr("会话在 tmux 里，找不到连着它的终端窗口")
    if term == "tmux":
        return tr("会话在 tmux 里，MiqiPet 不知道是哪个终端窗口（更新 MiqiPet 插件后重开会话）")
    if not bundle:
        return tr("不知道这个会话在哪个终端里") + (tr("（{0}）", term) if term else "")
    if not _running(bundle):
        return tr("会话所在的 {0} 已经不在运行了", describe(x) or bundle)
    error = _run(["open", "-b", bundle])
    return None if error is None else tr("打不开 {0}：{1}", describe(x) or bundle, error)
