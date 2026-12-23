"""Smoke test of the Windows build (build/dist/MiqiPet/), run by .github/workflows/windows.yml on the
windows-latest runner (which has a desktop session and WebView2), or on any Windows machine:

    uv run python tools/smoke_win.py build/dist/MiqiPet --out build/smoke

Nothing touches the real ~/.miqipet or %TEMP%: MIQIPET_CONFIG and TEMP/TMP point into --out, so
the run never mixes with a real installation. What it checks, each a line in the summary:

  1. MiqiPet.exe --daemon (with MIQIPET_KEEP_RUNNING=1, as the app starts it) writes <config>/daemon.port
     and accepts a {"sub":"viewer"} subscriber
  2. MiqiPet.exe --background starts, logs "starting MiqiPet" with no Traceback, writes
     its single-instance portfile, stays alive, and the tray / pet are on screen (screenshot
     pet.png, for a person to look at: the runner cannot judge pixels)
  3. "settings" sent to the single-instance port opens the settings window (screenshot settings.png)
  4. the pet under a real mouse (synthetic input, pet_checks()): it shows the classic idle screen (mostly
     cream, pet-idle.png), a drag moves the window and logs no error, a right click opens a menu
     (pet-menu.png); then the app is restarted with click_through on: the pet is still drawn (not a
     black block, pet-through.png) and the window under the mouse is no longer the pet. Each guards
     against a failure seen on Windows: could not drag, no menu, black with click-through on
  5. the daemon's log has no Traceback
  6. updater.py's PowerShell apply script, against fake MiqiPet folders in --out: a good run swaps
     the folders; a run without the staged folder writes apply.failed and leaves the old one alone

  7. desktop_win.set_clipboard: what the settings page copies reads back the same (Get-Clipboard)

  8. the hook commands as the packaged app writes them into each tool's config: Cursor's and Antigravity's
     line run by PowerShell (and by cmd, reported only), Qoder's exec form; hook.sh with only Python,
     only uv, and a Microsoft Store python placeholder on PATH; hook.py fed Chinese
  9. the same from a folder with Chinese and a space in its name (a junction to the build), the
     config folder likewise: the app starts there, hook-exe and the hook commands still work
 10. with --agents (the workflow passes it when the hook-up code changed, or when asked): the real
     claude / codex / pi command lines, installed by the workflow with npm, hooked up, detected and
     taken out again through agents.run_action. Reported as [info] lines, not failures, until a few
     runs have shown what these tools do without an account on the runner
 11. Mark of the Web (motw_checks): a copy of the build with :Zone.Identifier (ZoneId=3) attached
     to every bundled DLL and MiqiPet.exe (what Windows File Explorer produces when extracting a
     browser-downloaded zip) starts cleanly and strips Zone.Identifier; a second run with read-only
     Zone.Identifier-tagged DLLs also starts cleanly via MiqiPet.exe.config (<loadFromRemoteSources>)

Exit code 1 when any check fails; the logs and screenshots are left in --out either way (the
workflow uploads them as an artifact).
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import runpy
import shutil
import socket
import stat
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("MIQIPET_LANG", "zh")   # the checks look for the Chinese window titles, whatever the system's language
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

RESULTS: list = []
for stream in (sys.stdout, sys.stderr):   # the runner's console is cp1252: the messages have Chinese in them
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, bool(ok), detail))
    print(f"[{'ok' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail else ""), flush=True)
    return bool(ok)


def note(name: str, detail: str = "") -> None:
    """Something to read in the summary that is not a pass or a fail: how a tool behaved."""
    RESULTS.append((name, None, detail))
    print(f"[info] {name}" + (f": {detail}" if detail else ""), flush=True)


def wait_for(cond, timeout: float, every: float = 0.5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = cond()
        if value:
            return value
        time.sleep(every)
    return cond()


TOKENS = {}   # port -> the token read from its portfile: the daemon drops a line without it


def read_endpoint(path: Path):
    """(port, token) from a portfile in the config folder: the daemon's daemon.port and the app's
    miqipet-app.port both hold the port on line 1 and a random token on line 2."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        port, token = int(lines[0].strip()), lines[1].strip()
    except (OSError, ValueError, IndexError):
        return None
    if not (0 < port < 65536 and token):
        return None
    TOKENS[port] = token
    return port, token


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def screenshot(path: Path) -> bool:
    script = (
        "Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
        "$b = [System.Windows.Forms.SystemInformation]::VirtualScreen; "
        "$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height; "
        "$g = [System.Drawing.Graphics]::FromImage($bmp); "
        "$g.CopyFromScreen($b.Left, $b.Top, 0, 0, $bmp.Size); "
        f"$bmp.Save('{str(path).replace(chr(39), chr(39) * 2)}', [System.Drawing.Imaging.ImageFormat]::Png); "
        "Write-Output ('{0}x{1}' -f $b.Width, $b.Height)")
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                              capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"screenshot: {e}")
        return False
    if done.returncode != 0:
        print(f"screenshot: {done.stderr.strip()[:400]}")
    return path.is_file() and path.stat().st_size > 0


def kill(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.kill()
        proc.wait(timeout=10)
    except Exception:   # noqa: BLE001
        pass


def send_control(endpoint, command: str) -> bool:
    """The app's single-instance port takes `<token> <command>`."""
    port, token = endpoint
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2) as s:
            s.sendall((f"{token} {command}" + "\n").encode())
            return s.recv(16).startswith(b"ok")
    except OSError:
        return False


# ── the pet under a real mouse ──
# Our own handle on user32 (see desktop_win.py for why not ctypes.windll.user32)

GWL_EXSTYLE, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_LAYERED, WS_EX_NOACTIVATE, GA_ROOT = (
    -20, 0x20, 0x80, 0x40000, 0x80000, 0x08000000, 2)
LEFTDOWN, LEFTUP, RIGHTDOWN, RIGHTUP, VK_ESCAPE, KEYUP = 0x0002, 0x0004, 0x0008, 0x0010, 0x1B, 0x0002


def _user32():
    from ctypes import wintypes
    u = ctypes.WinDLL("user32")
    u.SetProcessDPIAware()   # physical pixels everywhere below
    u.EnumWindows.argtypes = (ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM), wintypes.LPARAM)
    u.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    u.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    u.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    u.IsWindowVisible.argtypes = (wintypes.HWND,)
    u.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    u.WindowFromPoint.argtypes = (wintypes.POINT,)
    u.WindowFromPoint.restype = wintypes.HWND
    u.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
    u.GetAncestor.restype = wintypes.HWND
    u.GetForegroundWindow.restype = wintypes.HWND
    u.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)
    u.GetWindowLongPtrW.restype = ctypes.c_longlong
    u.mouse_event.argtypes = (wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p)
    u.keybd_event.argtypes = (wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_void_p)
    return u


def top_windows(u) -> list:
    """(hwnd, pid, title, class, visible) of every top-level window."""
    from ctypes import wintypes
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        title, cls = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
        u.GetWindowTextW(hwnd, title, 256)
        u.GetClassNameW(hwnd, cls, 256)
        found.append((hwnd, pid.value, title.value, cls.value, bool(u.IsWindowVisible(hwnd))))
        return True

    u.EnumWindows(each, 0)
    return found


def pet_window(u, pid: int):
    for hwnd, owner, title, _, visible in top_windows(u):
        if owner == pid and title == "MiqiPet" and visible:
            return hwnd
    return None


def deck_window(u, pid: int):
    for hwnd, owner, title, _, visible in top_windows(u):
        if owner == pid and title == "MiqiPet 副屏看板" and visible:
            return hwnd
    return None


def feed_daemon(port: int, line: dict) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall((json.dumps({**line, "token": TOKENS.get(port, "")}) + "\n").encode())
        return True
    except OSError:
        return False


def rect_of(u, hwnd) -> tuple:
    from ctypes import wintypes
    rc = wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(rc))
    return rc.left, rc.top, rc.right, rc.bottom


def menu_open(u) -> bool:
    return any(cls == "#32768" and visible for _, _, _, cls, visible in top_windows(u))


def pet_pixels(u, hwnd, path: Path) -> tuple:
    """(share of light pixels, share of near-black ones) inside the pet's screen, saved to `path`.
    The classic idle screen is cream almost everywhere."""
    from PIL import ImageGrab
    left, top, right, bottom = rect_of(u, hwnd)
    inset = 20   # the page's 12 px margin and 4 px frame, and a little more
    image = ImageGrab.grab(bbox=(left + inset, top + inset, right - inset, bottom - inset), include_layered_windows=True).convert("RGB")
    image.save(path)
    pixels = list(image.getdata())
    light = sum(1 for r, g, b in pixels if r > 170 and g > 150 and b > 110)
    black = sum(1 for r, g, b in pixels if r < 24 and g < 24 and b < 24)
    return light / len(pixels), black / len(pixels)


def pet_checks(app: subprocess.Popen, out: Path, config_dir: Path) -> None:
    u = _user32()
    hwnd = wait_for(lambda: pet_window(u, app.pid), 20)
    if not check("the pet window is on screen", hwnd is not None,
                 "" if hwnd else "; ".join(f"{t!r}/{c}" for _, p, t, c, v in top_windows(u) if p == app.pid and v)):
        return
    time.sleep(1)
    left, top, right, bottom = rect_of(u, hwnd)
    # 240 px of screen + the 4 px frame, no margin on Windows; a frameless Form sized before it lost its
    # frame came out smaller and not square
    check("the pet window is square and holds the page", right - left == bottom - top and right - left >= 248,
          f"{right - left} x {bottom - top}")
    from PIL import ImageGrab
    corners = [ImageGrab.grab(bbox=(x, y, x + 1, y + 1), include_layered_windows=True).convert("RGB").getpixel((0, 0))
               for x, y in ((left + 1, top + 1), (right - 2, bottom - 2))]
    check("the pet window's corners are its dark frame (no light margin)", all(max(c) < 90 for c in corners), str(corners))
    light, black = pet_pixels(u, hwnd, out / "pet-idle.png")
    check("the pet shows the idle screen (pet-idle.png)", light > 0.4, f"{light:.0%} light, {black:.0%} black")
    # a drag: press on the pet, move in steps (the page moves the window on each mousemove), release
    before = rect_of(u, hwnd)
    x, y = (before[0] + before[2]) // 2, (before[1] + before[3]) // 2
    u.SetCursorPos(x, y)
    time.sleep(0.3)
    u.mouse_event(LEFTDOWN, 0, 0, 0, None)
    for i in range(1, 13):
        time.sleep(0.06)
        u.SetCursorPos(x - 20 * i, y - 12 * i)
    time.sleep(0.3)
    u.mouse_event(LEFTUP, 0, 0, 0, None)
    time.sleep(2)
    after = rect_of(u, hwnd)
    check("dragging the pet moves its window", abs(after[0] - before[0]) > 100 and abs(after[1] - before[1]) > 60,
          f"{before[:2]} -> {after[:2]}")
    log = read_text(config_dir / "desktop.log")
    check("the drag logged no error", "ArgumentError" not in log and "Traceback" not in log, "see desktop.log")
    check("the drag was saved (pet moved to … in desktop.log)", "pet moved to" in log)
    # a right click: the tray's menu at the mouse
    x, y = (after[0] + after[2]) // 2, (after[1] + after[3]) // 2
    u.SetCursorPos(x, y)
    time.sleep(0.3)
    u.mouse_event(RIGHTDOWN, 0, 0, 0, None)
    time.sleep(0.05)
    u.mouse_event(RIGHTUP, 0, 0, 0, None)
    opened = wait_for(lambda: menu_open(u), 5, 0.25)
    screenshot(out / "pet-menu.png")
    check("a right click on the pet opens a menu (pet-menu.png)", bool(opened))
    if opened:
        u.keybd_event(VK_ESCAPE, 0, 0, None)
        u.keybd_event(VK_ESCAPE, 0, KEYUP, None)
        if not wait_for(lambda: not menu_open(u), 3, 0.25):   # Escape went elsewhere: click off the menu
            u.SetCursorPos(8, 8)
            u.mouse_event(LEFTDOWN, 0, 0, 0, None)
            u.mouse_event(LEFTUP, 0, 0, 0, None)
            time.sleep(1)
        check("the menu closes again", not menu_open(u))


def through_checks(app: subprocess.Popen, out: Path) -> None:
    """The app was started with click_through on."""
    from ctypes import wintypes
    u = _user32()
    hwnd = wait_for(lambda: pet_window(u, app.pid), 30)
    if not check("click-through: the pet window is on screen", hwnd is not None):
        return
    time.sleep(8)   # the page and the wasm
    style = u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    check("click-through: the window has WS_EX_TRANSPARENT | WS_EX_LAYERED",
          style & WS_EX_TRANSPARENT and style & WS_EX_LAYERED, hex(style & 0xFFFFFFFF))
    light, black = pet_pixels(u, hwnd, out / "pet-through.png")
    check("click-through: the pet is still drawn, not a black block (pet-through.png)", light > 0.4 and black < 0.5,
          f"{light:.0%} light, {black:.0%} black")
    left, top, right, bottom = rect_of(u, hwnd)
    under = u.WindowFromPoint(wintypes.POINT((left + right) // 2, (top + bottom) // 2))
    root = u.GetAncestor(under, GA_ROOT) if under else None
    check("click-through: the window under the mouse is not the pet", root != hwnd, f"pet {hwnd}, under {root}")


def deck_checks(app: subprocess.Popen, app_port, daemon_port: int | None, out: Path, config_dir: Path) -> None:
    """Secondary-display Command Deck: settings deck page + primary preview window style, geometry,
    non-activation, live session rendering, and clean hide."""
    u = _user32()
    # 1. Open settings window directly on 04 副屏看板 (onboarded=True: unobstructed display map + custom dropdown)
    if check("deck: settings opens directly on 04 副屏看板", send_control(app_port, "settings deck")):
        time.sleep(8)
        check("deck: screenshot of settings deck page (settings-deck.png)", screenshot(out / "settings-deck.png"))
    # 2. Feed two live sessions (including x.detail / x.ctx / x.tps) before opening primary preview
    if daemon_port is not None:
        s1 = feed_daemon(daemon_port, {
            "state": "working", "event": "PreToolUse", "tool": "Edit", "session": "deck0001",
            "name": "miqipet", "title": "副屏看板适配", "src": "CC",
            "x": {"cwd": str(out), "pid": os.getpid(), "ctx": 148200, "tps": 64.5, "detail": "web/deck.js"},
        })
        s2 = feed_daemon(daemon_port, {
            "state": "waiting", "event": "PermissionRequest", "tool": "Bash", "session": "deck0002",
            "name": "backend", "title": "发布检查", "src": "CX",
            "x": {"cwd": str(out), "pid": os.getpid(), "detail": "pytest -q"},
        })
        check("deck: fed two live sessions with x.detail to daemon", s1 and s2)
        time.sleep(1.5)
    # 3. Open primary preview
    if not check("deck: app answered deck-preview on", send_control(app_port, "deck-preview on")):
        return
    hwnd = wait_for(lambda: deck_window(u, app.pid), 25, 0.5)
    if not check("deck: preview window appeared on screen", hwnd is not None,
                 "" if hwnd else "; ".join(f"{t!r}/{c}" for _, p, t, c, v in top_windows(u) if p == app.pid and v)):
        return
    time.sleep(8)   # WebView2 load deck.html + wasm + snapshot hydration
    left, top, right, bottom = rect_of(u, hwnd)
    w, h = right - left, bottom - top
    check("deck: window spans monitor work area", w >= 640 and h >= 400, f"{w} x {h} at ({left}, {top})")
    style = u.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    check("deck: has WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE (no taskbar, no focus steal, not click-through)",
          bool(style & WS_EX_TOOLWINDOW) and bool(style & WS_EX_NOACTIVATE)
          and not (style & WS_EX_APPWINDOW) and not (style & WS_EX_TRANSPARENT),
          hex(style & 0xFFFFFFFF))
    fg = u.GetForegroundWindow()
    check("deck: did not steal foreground focus", fg != hwnd, f"fg={fg:#x} deck={hwnd:#x}")
    check("deck: screenshot of preview window (deck.png)", screenshot(out / "deck.png"))
    from PIL import ImageGrab
    img = ImageGrab.grab(bbox=(left, top, right, bottom), include_layered_windows=True).convert("RGB")
    sample = list(img.resize((40, 24)).getdata())
    arcade_bg = sum(1 for r, g, b in sample if r < 60 and g < 55 and b < 85) / len(sample)
    bright_ui = sum(1 for r, g, b in sample if max(r, g, b) > 95) / len(sample)
    check("deck: rendered dark arcade UI with live content", arcade_bg > 0.25 and bright_ui > 0.05,
          f"dark={arcade_bg:.0%} ui={bright_ui:.0%}")
    # 4. Turn preview off and confirm it hides cleanly
    check("deck: app answered deck-preview off", send_control(app_port, "deck-preview off"))
    closed = wait_for(lambda: deck_window(u, app.pid) is None, 15, 0.5)
    check("deck: preview window hidden after deck-preview off", bool(closed))
    log = read_text(config_dir / "desktop.log")
    check("deck: logged creation with no traceback or ArgumentError",
          "creating deck window" in log and "Traceback" not in log and "ArgumentError" not in log, "see desktop.log")


def git_usr_bin() -> Path | None:
    """Git for Windows' usr\\bin (sh.exe and the POSIX tools): C:\\Program Files\\Git on windows-latest."""
    git = shutil.which("git")
    candidates = [Path(git).resolve().parents[1] / "usr" / "bin"] if git else []
    candidates.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git" / "usr" / "bin")
    return next((c for c in candidates if (c / "sh.exe").is_file()), None)


def viewer_lines(port: int, token: str, run, marker: str, timeout: float = 15) -> tuple[bool, object]:
    """Subscribe, call run(), and wait for a forwarded line containing marker. (seen, run's result)"""
    with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
        s.sendall((json.dumps({"sub": "viewer", "token": token}) + "\n").encode())
        result = run()
        buf, deadline = b"", time.monotonic() + timeout
        s.settimeout(1)
        while marker.encode() not in buf and time.monotonic() < deadline:
            try:
                data = s.recv(4096)
            except socket.timeout:
                continue
            if not data:
                break
            buf += data
        return marker.encode() in buf, result


def hook_sh_checks(exe: Path, out: Path, env: dict, config_dir: Path, home: Path, port: int, token: str) -> None:
    """sh <snapshot>/plugin/scripts/hook.sh with only Git Bash's usr\\bin on PATH (no uv, no Python),
    fed a Claude Code SessionStart: hook.sh must hand it to `MiqiPet.exe --hook` (named by hook-exe)
    and the daemon must forward the line. Once with MIQIPET_CONFIG, once found through USERPROFILE."""
    usr_bin = git_usr_bin()
    if not check("Git Bash found", usr_bin is not None, str(usr_bin)):
        return
    sh = usr_bin / "sh.exe"
    hook_sh = exe.parent / "_internal" / "miqipet-plugin" / "plugin" / "scripts" / "hook.sh"
    if not check("snapshot has hook.sh", hook_sh.is_file(), str(hook_sh)):
        return
    bare = {k: v for k, v in env.items() if k.upper() not in ("PATH", "HOME")}
    bare["PATH"] = str(usr_bin)
    found = subprocess.run([str(sh), "-c", "command -v uv python3 python py; true"], env=bare,
                           capture_output=True, text=True, timeout=60)
    check("Git Bash with a bare PATH has no uv and no Python", found.stdout.strip() == "", found.stdout.strip())

    def run_hook(run_env: dict, name: str):
        payload = json.dumps({"hook_event_name": "SessionStart", "session_id": f"smoke-{name}", "source": "startup",
                              "cwd": str(out / name), "transcript_path": ""})
        start = time.monotonic()
        done = subprocess.run([str(sh), str(hook_sh)], input=payload.encode(), env=run_env, capture_output=True,
                              timeout=120, creationflags=0x08000000)
        return done, time.monotonic() - start

    # a: the config folder from MIQIPET_CONFIG, hook-exe written the way the app writes it
    (config_dir / "hook-exe").write_text(exe.as_posix() + "\n", encoding="utf-8")   # CRLF: hook.sh strips the \r
    seen, (done, took) = viewer_lines(port, token, lambda: run_hook(bare, "hook-sh-config"), "hook-sh-config")
    check("hook.sh exits 0 (no Python: MiqiPet.exe --hook)", done.returncode == 0, f"exit {done.returncode}, {took:.2f} s")
    check("hook.sh writes nothing to stdout", done.stdout == b"", done.stdout[:200].decode(errors="replace"))
    check("daemon got the SessionStart sent through hook.sh", seen, done.stderr[:300].decode(errors="replace"))
    # b: no MIQIPET_CONFIG, no HOME: <USERPROFILE>/.miqipet/hook-exe, and hook.py looks for the daemon's
    # portfile in the same folder (a copy of this run's is put there)
    profile = home / "profile"
    (profile / ".miqipet").mkdir(parents=True, exist_ok=True)
    (profile / ".miqipet" / "daemon.port").write_text(f"{port}\n{token}\n", encoding="utf-8")
    (profile / ".miqipet" / "hook-exe").write_text(exe.as_posix() + "\n", encoding="utf-8")
    by_profile = {k: v for k, v in bare.items() if k != "MIQIPET_CONFIG"}
    by_profile["USERPROFILE"] = str(profile)
    seen, (done, took) = viewer_lines(port, token, lambda: run_hook(by_profile, "hook-sh-profile"), "hook-sh-profile")
    check("hook.sh finds hook-exe under USERPROFILE", seen and done.returncode == 0, f"exit {done.returncode}, {took:.2f} s")
    # the cost of one hook call: Git Bash + a cold MiqiPet.exe start, a few times
    times = []
    for i in range(3):
        _, took = run_hook(bare, f"hook-sh-time-{i}")
        times.append(took)
    check("hook.sh → MiqiPet.exe --hook timing", True, ", ".join(f"{t:.2f} s" for t in times))
    # hook.py under a plain Python (what hook.sh picks when the user has uv or Python), fed Chinese:
    # stdin must be read as UTF-8, not with the system code page (來's bytes are invalid in cp1252 and GBK alike)
    plain = {k: v for k, v in env.items() if k.upper() not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    payload = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "smoke-hook-py-utf8", "prompt": "來看看这个",
                          "cwd": str(out / "smoke-utf8-來"), "transcript_path": ""}, ensure_ascii=False).encode("utf-8")
    seen, done = viewer_lines(port, token, lambda: subprocess.run(
        [sys.executable, "-I", str(hook_sh.with_name("hook.py"))], input=payload, env=plain, capture_output=True,
        timeout=60, creationflags=0x08000000), "smoke-utf8-")   # the folder's name is the session's
    check("hook.py under plain Python takes Chinese on stdin (UTF-8, not the code page)", seen and done.returncode == 0,
          f"exit {done.returncode}, {done.stderr[-300:].decode(errors='replace')}")
    # hook.sh's other branches. Without hook-exe, so that a line arriving proves the interpreter ran it
    hook_exe = config_dir / "hook-exe"
    hook_exe.unlink(missing_ok=True)
    try:
        with_python = {**bare, "PATH": f"{usr_bin}{os.pathsep}{Path(sys.executable).parent}"}
        seen, (done, took) = viewer_lines(port, token, lambda: run_hook(with_python, "hook-sh-python"), "hook-sh-python")
        check("hook.sh with only Python on PATH runs hook.py with it", seen and done.returncode == 0,
              f"exit {done.returncode}, {took:.2f} s, {done.stderr[-200:].decode(errors='replace')}")
        uv = shutil.which("uv")
        if check("uv found (for the hook.sh → uv run branch)", uv is not None):
            with_uv = {**bare, "PATH": f"{usr_bin}{os.pathsep}{Path(uv).parent}"}
            seen, (done, took) = viewer_lines(port, token, lambda: run_hook(with_uv, "hook-sh-uv"), "hook-sh-uv")
            check("hook.sh with only uv on PATH runs `uv run hook.py`", seen and done.returncode == 0,
                  f"exit {done.returncode}, {took:.2f} s, {done.stderr[-200:].decode(errors='replace')}")
    finally:
        hook_exe.write_text(exe.as_posix() + "\n", encoding="utf-8")
    # the Microsoft Store placeholders (…\Microsoft\WindowsApps\python3.exe): must be passed over for hook-exe
    store = home / "fake" / "Microsoft" / "WindowsApps"
    store.mkdir(parents=True, exist_ok=True)
    whoami = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "whoami.exe"
    for name in ("python3.exe", "python.exe"):
        shutil.copyfile(whoami, store / name)
    with_store = {**bare, "PATH": f"{store}{os.pathsep}{usr_bin}"}
    seen, (done, took) = viewer_lines(port, token, lambda: run_hook(with_store, "hook-sh-store"), "hook-sh-store")
    check("hook.sh passes over the Store's python placeholders (→ MiqiPet.exe --hook)", seen and done.returncode == 0,
          f"exit {done.returncode}, {took:.2f} s, stdout {done.stdout[:80]!r}")


def as_packaged(exe: Path, fn):
    """fn() with this process looking like the packaged app at exe: tools/*_hooks.py then build the
    `MiqiPet.exe --hook` entries they write on a user's machine (packaged_windows())."""
    saved, had = sys.executable, hasattr(sys, "frozen")
    sys.executable, sys.frozen = str(exe), True
    try:
        return fn()
    finally:
        sys.executable = saved
        if not had:
            del sys.frozen


def agent_command_checks(exe: Path, out: Path, env: dict, port: int, token: str, tag: str) -> None:
    """The hook entries as the packaged app writes them into Cursor's, Antigravity's and Qoder's
    config, run the way those tools would, with an event on stdin: the daemon must get the line.
    Cursor's and Antigravity's are one command line, written for PowerShell (what Cursor documents);
    cmd.exe is tried too and only reported, to know what happens with a tool that uses it."""
    tools = exe.parent / "_internal" / "miqipet-plugin" / "tools"

    def run(argv: list, payload: dict):
        return subprocess.run(argv, input=json.dumps(payload, ensure_ascii=False).encode("utf-8"), env=env,
                              capture_output=True, timeout=90, creationflags=0x08000000)

    def tried(label: str, argv: list, payload_for, required: bool) -> None:
        marker = f"cmd-{tag}-{label}"
        try:
            seen, done = viewer_lines(port, token, lambda: run(argv, payload_for(marker)), marker, timeout=10 if required else 5)
            detail = f"exit {done.returncode}" + (f", {done.stderr[-200:].decode(errors='replace').strip()}" if not seen else "")
        except (OSError, subprocess.SubprocessError) as e:
            seen, detail = False, repr(e)
        name = f"[{tag}] {label}: the daemon gets the event"
        if required:
            check(name, seen, detail)
        else:
            note(name, f"{'yes' if seen else 'no'}, {detail}")

    shells = [("powershell", ["powershell", "-NoProfile", "-NonInteractive", "-Command"], True)]
    if shutil.which("pwsh"):
        shells.append(("pwsh", ["pwsh", "-NoProfile", "-NonInteractive", "-Command"], False))
    shells.append(("cmd", ["cmd", "/d", "/s", "/c"], False))
    try:
        cursor = as_packaged(exe, runpy.run_path(str(tools / "cursor_hooks.py"), run_name="miqipet_hooks")["command"])
        note(f"[{tag}] Cursor's hook command", cursor)
        for shell, argv, required in shells:
            tried(f"cursor-{shell}", argv + [cursor], lambda m: {"hook_event_name": "sessionStart", "conversation_id": m,
                                                                 "workspace_roots": [str(out / m)]}, required)
    except Exception as e:   # noqa: BLE001
        check(f"[{tag}] Cursor's hook command checks ran", False, repr(e))
    try:
        ag = runpy.run_path(str(tools / "antigravity_hooks.py"), run_name="miqipet_hooks")["command"]
        antigravity = as_packaged(exe, lambda: ag("PreToolUse"))
        for shell, argv, required in shells:
            tried(f"antigravity-{shell}", argv + [antigravity], lambda m: {"conversationId": m, "workspacePaths": [str(out / m)],
                                                                           "toolCall": {"name": "read_file"}}, required)
    except Exception as e:   # noqa: BLE001
        check(f"[{tag}] Antigravity's hook command checks ran", False, repr(e))
    try:
        handler = as_packaged(exe, runpy.run_path(str(tools / "qoder_hooks.py"), run_name="miqipet_hooks")["handler"])
        tried("qoder-exec", [handler["command"], *handler["args"]],
              lambda m: {"hook_event_name": "SessionStart", "session_id": m, "source": "startup", "cwd": str(out / m)}, True)
    except Exception as e:   # noqa: BLE001
        check(f"[{tag}] Qoder's hook entry checks ran", False, repr(e))


def app_checks(exe: Path, out: Path) -> None:
    home = out / "home"
    shutil.rmtree(home, ignore_errors=True)
    config_dir, tmp = home / "config", home / "tmp"
    config_dir.mkdir(parents=True)
    tmp.mkdir(parents=True)
    # MIQIPET_KEEP_RUNNING: what the app gives the daemon it starts; without it the daemon has no
    # subscriber to stay for and exits at once
    env = {**os.environ, "MIQIPET_CONFIG": str(config_dir / "config.json"), "TEMP": str(tmp), "TMP": str(tmp),
           "MIQIPET_KEEP_RUNNING": "1"}
    daemon = app = None
    try:
        # 1. the daemon
        with open(out / "daemon-stdout.log", "wb") as fh:
            daemon = subprocess.Popen([str(exe), "--daemon"], env=env, stdin=subprocess.DEVNULL, stdout=fh,
                                      stderr=subprocess.STDOUT, creationflags=0x08000000)
        found = wait_for(lambda: read_endpoint(config_dir / "daemon.port"), 90)
        port, token = found if found else (None, None)
        if check("daemon wrote its portfile", port is not None, f"port {port}" if port else "no daemon.port after 90 s"):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                    s.sendall(b'{"sub":"viewer"}\n')
                    s.settimeout(5)
                    check("daemon refuses a subscription without the token", b'"error":"token"' in s.recv(256))
            except OSError as e:
                check("daemon refuses a subscription without the token", False, str(e))
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                    s.sendall((json.dumps({"sub": "viewer", "token": token}) + "\n").encode())
                    s.settimeout(2)
                    try:
                        data = s.recv(1)
                        alive = data != b""   # a replayed line, or anything but a close
                    except socket.timeout:
                        alive = True          # nothing to replay, connection kept: good
                check("daemon keeps a viewer subscription open", alive)
            except OSError as e:
                check("daemon keeps a viewer subscription open", False, str(e))
        # 1b. a hook run through the executable, with no uv and no Python on PATH (as on a user's machine)
        try:
            payload = json.dumps({"hook_event_name": "sessionStart", "conversation_id": "smoke", "workspace_roots": [str(out)]})
            done = subprocess.run([str(exe), "--hook", "cursor"], input=payload.encode(), capture_output=True, timeout=60,
                                  env={**env, "PATH": ""}, creationflags=0x08000000)
            check("MiqiPet.exe --hook cursor exits 0 with an empty PATH", done.returncode == 0, f"exit code {done.returncode}")
            check("--hook writes nothing to stdout (Cursor reads it as the decision)", done.stdout == b"", done.stdout[:200].decode(errors="replace"))
        except (OSError, subprocess.SubprocessError) as e:
            check("MiqiPet.exe --hook cursor exits 0 with an empty PATH", False, repr(e))
        # 1c. the Claude Code / Codex / WorkBuddy path: Git Bash runs the snapshot's hook.sh, which finds
        # no uv and no Python and falls back to <config dir>/hook-exe (what the app writes, see 2)
        if port is not None:
            try:
                hook_sh_checks(exe, out, env, config_dir, home, port, token)
            except Exception as e:   # noqa: BLE001
                check("hook.sh checks ran", False, repr(e))
            # 1d. the entries written into Cursor's, Antigravity's and Qoder's config, run as those tools would
            agent_command_checks(exe, out, env, port, token, "plain")
        # 2. the app
        with open(out / "app-stdout.log", "wb") as fh:
            app = subprocess.Popen([str(exe), "--background"], env=env, stdin=subprocess.DEVNULL, stdout=fh,
                                   stderr=subprocess.STDOUT)
        app_port = wait_for(lambda: read_endpoint(config_dir / "miqipet-app.port"), 90)
        check("app wrote its single-instance portfile", app_port is not None)
        time.sleep(15)   # WebView2 start-up, the pet page, the wasm
        log = read_text(config_dir / "desktop.log")
        check("app logged its start", "starting MiqiPet" in log)
        check("no Python traceback in desktop.log", "Traceback" not in log, "see desktop.log")
        check("no webview error in desktop.log", "webview:" not in log, "see desktop.log")
        hook_exe = read_text(config_dir / "hook-exe").strip()
        check("app wrote hook-exe (its own path, forward slashes)", hook_exe == exe.as_posix(), repr(hook_exe))
        check("app still running after 15 s", app.poll() is None, f"exit code {app.poll()}" if app.poll() is not None else "")
        check("screenshot with the pet (pet.png)", screenshot(out / "pet.png"))
        # 3. the settings window
        if app_port:
            check("app answered the settings command", send_control(app_port, "settings"))
            time.sleep(10)
            check("screenshot with the settings window (settings.png)", screenshot(out / "settings.png"))
            log = read_text(config_dir / "desktop.log")
            check("no traceback after opening the settings", "Traceback" not in log)
        # 4. the pet under a real mouse, then click_through + Command Deck preview (onboarded=True)
        try:
            pet_checks(app, out, config_dir)
        except Exception as e:   # noqa: BLE001
            check("pet checks ran", False, repr(e))
        try:
            kill(app)
            time.sleep(2)
            prefs_path = config_dir / "desktop.json"
            prefs = json.loads(read_text(prefs_path) or "{}")
            prefs.setdefault("pet", {}).update(click_through=True, show=True, onboarded=True)   # app.py keeps its prefs under "pet"
            prefs_path.write_text(json.dumps(prefs), encoding="utf-8")
            for stale in (config_dir / "miqipet-app.port",):
                stale.unlink(missing_ok=True)
            with open(out / "app-stdout-2.log", "wb") as fh:
                app = subprocess.Popen([str(exe), "--background"], env=env, stdin=subprocess.DEVNULL, stdout=fh,
                                       stderr=subprocess.STDOUT)
            through_checks(app, out)
            check("click-through: no traceback in desktop.log", "Traceback" not in read_text(config_dir / "desktop.log"))
            app_port2 = wait_for(lambda: read_endpoint(config_dir / "miqipet-app.port"), 30)
            if check("deck: second instance wrote its control portfile", app_port2 is not None):
                deck_checks(app, app_port2, port, out, config_dir)
        except Exception as e:   # noqa: BLE001
            check("click-through / deck checks ran", False, repr(e))
        # 5. the daemon's log
        dlog = read_text(tmp / "miqipet-daemon.log") + read_text(out / "daemon-stdout.log")
        check("no Python traceback in the daemon log", "Traceback" not in dlog)
        check("daemon still running", daemon.poll() is None)
    finally:
        kill(app)
        kill(daemon)
        for src, name in ((config_dir / "desktop.log", "desktop.log"), (tmp / "miqipet-daemon.log", "daemon.log")):
            if src.is_file():
                shutil.copy2(src, out / name)


def chinese_path_checks(exe: Path, out: Path) -> None:
    """The build reached through a folder named in Chinese with a space (a junction: no copy), its
    config folder named likewise: what a user called 张三 gets who unpacks the zip onto the desktop.
    The app must start there, write hook-exe, and the hook commands must still reach its daemon."""
    base = out / "中文 路径"
    link = base / "安装 目录" / "MiqiPet"
    config_dir, tmp = base / "配置 目录", base / "tmp"
    for d in (link.parent, config_dir, tmp):
        d.mkdir(parents=True, exist_ok=True)
    if not link.exists():
        made = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(exe.parent)], capture_output=True, timeout=30)
        if not check("junction to the build under a Chinese folder name", link.is_dir(), made.stderr.decode(errors="replace")[:200]):
            return
    there = link / "MiqiPet.exe"
    env = {**os.environ, "MIQIPET_CONFIG": str(config_dir / "config.json"), "TEMP": str(tmp), "TMP": str(tmp),
           "MIQIPET_KEEP_RUNNING": "1"}
    app = None
    try:
        with open(out / "app-stdout-cn.log", "wb") as fh:
            app = subprocess.Popen([str(there), "--background"], env=env, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT)
        check("[cn] app wrote its single-instance portfile", wait_for(lambda: read_endpoint(config_dir / "miqipet-app.port"), 90) is not None)
        found = wait_for(lambda: read_endpoint(config_dir / "daemon.port"), 60)
        time.sleep(10)
        log = read_text(config_dir / "desktop.log")
        check("[cn] app logged its start, no traceback", "starting MiqiPet" in log and "Traceback" not in log, "see desktop-cn.log")
        check("[cn] app still running", app.poll() is None)
        hook_exe = read_text(config_dir / "hook-exe").strip()
        check("[cn] app wrote hook-exe with the Chinese path", hook_exe == there.as_posix(), repr(hook_exe))
        if not check("[cn] the app's daemon wrote its portfile", found is not None):
            return
        check("[cn] no traceback in the daemon's log (it prints its paths)", "Traceback" not in read_text(tmp / "miqipet-daemon.log"),
              read_text(tmp / "miqipet-daemon.log").strip()[-300:])
        port, token = found
        usr_bin = git_usr_bin()
        if usr_bin is not None:
            bare = {k: v for k, v in env.items() if k.upper() not in ("PATH", "HOME")}
            bare["PATH"] = str(usr_bin)
            hook_sh = link / "_internal" / "miqipet-plugin" / "plugin" / "scripts" / "hook.sh"
            payload = json.dumps({"hook_event_name": "SessionStart", "session_id": "smoke-cn", "source": "startup",
                                  "cwd": str(out / "hook-sh-cn"), "transcript_path": ""}).encode()
            seen, done = viewer_lines(port, token, lambda: subprocess.run(
                [str(usr_bin / "sh.exe"), str(hook_sh)], input=payload, env=bare, capture_output=True, timeout=120,
                creationflags=0x08000000), "hook-sh-cn")
            check("[cn] hook.sh → hook-exe with a Chinese path", seen and done.returncode == 0,
                  f"exit {done.returncode}, {done.stderr[-200:].decode(errors='replace')}")
        agent_command_checks(there, out, env, port, token, "cn")
        # When the above fail: is it the daemon and this subscription, hook.py, or the executable?
        def raw_line():
            with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                s.sendall((json.dumps({"state": "idle", "event": "SessionStart", "tool": "", "session": "rawcn001", "name": "raw-line-cn",
                                       "src": "CC", "token": token}) + "\n").encode())
        seen, _ = viewer_lines(port, token, raw_line, "raw-line-cn", timeout=8)
        note("[cn] a line sent straight to the app's daemon comes back to a subscriber", "yes" if seen else "no")
        hook_py = link / "_internal" / "miqipet-plugin" / "plugin" / "scripts" / "hook.py"
        payload = json.dumps({"hook_event_name": "SessionStart", "session_id": "smoke-cn-py", "source": "startup",
                              "cwd": str(out / "hook-py-cn"), "transcript_path": ""}).encode()
        seen, done = viewer_lines(port, token, lambda: subprocess.run(
            [sys.executable, "-I", str(hook_py)], input=payload, env=env, capture_output=True, timeout=60,
            creationflags=0x08000000), "hook-py-cn", timeout=8)
        note("[cn] hook.py under plain Python, same config folder", f"{'yes' if seen else 'no'}, exit {done.returncode}, "
             f"{done.stderr[-600:].decode(errors='replace').strip()}")
        note("[cn] hook-error.log", read_text(config_dir / "hook-error.log").strip()[-900:] or "none")
        note("[cn] the daemon's log", read_text(tmp / "miqipet-daemon.log").strip()[-600:] or "empty")
    finally:
        kill(app)
        subprocess.run(["taskkill", "/F", "/IM", "MiqiPet.exe"], capture_output=True, timeout=30)   # the daemon the app started
        if (config_dir / "desktop.log").is_file():
            shutil.copy2(config_dir / "desktop.log", out / "desktop-cn.log")


def motw_checks(exe: Path, out: Path) -> None:
    """Browser-downloaded zip extracted by Windows File Explorer attaches :Zone.Identifier (ZoneId=3)
    to every extracted file, causing .NET Framework (clr_loader / pythonnet) to reject Python.Runtime.dll
    and WebView2 interop DLLs (0x80131515). Verify both self-unblocking (writable folder) and
    MiqiPet.exe.config <loadFromRemoteSources enabled="true"/> (read-only DLLs keeping Zone.Identifier)."""
    def _motw(p: Path) -> str:
        return f"{os.path.abspath(str(p))}:Zone.Identifier"

    def _set_motw(p: Path) -> None:
        with open(_motw(p), "wb") as fh:
            fh.write(b"[ZoneTransfer]\r\nZoneId=3\r\n")

    def _has_motw(p: Path) -> bool:
        try:
            with open(_motw(p), "rb") as fh:
                return b"ZoneId=3" in fh.read()
        except OSError:
            return False

    def _clear_ro(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            func(path)
        except OSError:
            pass

    base = out / "motw"
    if base.exists():
        shutil.rmtree(base, onexc=_clear_ro)
    copy_dir = base / "MiqiPet"
    cfg1, tmp1 = base / "cfg1", base / "tmp1"
    cfg2, tmp2 = base / "cfg2", base / "tmp2"
    for d in (cfg1, tmp1, cfg2, tmp2):
        d.mkdir(parents=True, exist_ok=True)
    shutil.copytree(exe.parent, copy_dir)
    app = None
    ro_files: list[Path] = []
    try:
        copy_exe = copy_dir / "MiqiPet.exe"
        cfg_xml = copy_dir / "MiqiPet.exe.config"
        check("[motw] MiqiPet.exe.config exists with loadFromRemoteSources",
              cfg_xml.is_file() and 'loadFromRemoteSources enabled="true"' in read_text(cfg_xml))
        internal = copy_dir / "_internal"
        py_rt = next(internal.rglob("Python.Runtime.dll"), None)
        wv_core = next(internal.rglob("Microsoft.Web.WebView2.Core.dll"), None)
        wv_wf = next(internal.rglob("Microsoft.Web.WebView2.WinForms.dll"), None)
        clr_dll = next(internal.rglob("ClrLoader.dll"), None)
        if not check("[motw] found Python.Runtime.dll and WebView2 interop DLLs",
                     py_rt is not None and wv_core is not None and wv_wf is not None):
            return
        for dll in internal.rglob("*.dll"):
            _set_motw(dll)
        _set_motw(copy_exe)
        if cfg_xml.is_file():
            _set_motw(cfg_xml)
        check("[motw] attached Zone.Identifier to bundled DLLs", _has_motw(py_rt) and _has_motw(wv_core))

        # 1. Writable folder (normal Downloads / Desktop unzip): app strips Zone.Identifier and starts
        env1 = {**os.environ, "MIQIPET_CONFIG": str(cfg1 / "config.json"), "TEMP": str(tmp1), "TMP": str(tmp1),
                "MIQIPET_KEEP_RUNNING": "1"}
        with open(out / "app-stdout-motw.log", "wb") as fh:
            app = subprocess.Popen([str(copy_exe), "--background"], env=env1, stdin=subprocess.DEVNULL,
                                   stdout=fh, stderr=subprocess.STDOUT)
        port1 = wait_for(lambda: read_endpoint(cfg1 / "miqipet-app.port"), 90)
        check("[motw] app started from Zone.Identifier-tagged folder", port1 is not None)
        time.sleep(5)
        log1 = read_text(cfg1 / "desktop.log")
        check("[motw] desktop.log shows unblocked DLLs and no traceback",
              "starting MiqiPet" in log1 and "unblocked " in log1 and "Traceback" not in log1 and "webview:" not in log1,
              "see desktop-motw.log")
        check("[motw] Zone.Identifier stripped from Python.Runtime.dll and WebView2 DLL",
              not _has_motw(py_rt) and not _has_motw(wv_core))
        kill(app)
        app = None
        subprocess.run(["taskkill", "/F", "/IM", "MiqiPet.exe"], capture_output=True, timeout=30)
        time.sleep(1)

        # 2. Read-only DLLs keeping Zone.Identifier: proves MiqiPet.exe.config works even without write access
        ro_files = [p for p in (py_rt, wv_core, wv_wf, clr_dll) if p is not None]
        for p in ro_files:
            _set_motw(p)
            os.chmod(p, stat.S_IREAD)
        check("[motw-ro] re-attached Zone.Identifier and marked DLLs read-only",
              _has_motw(py_rt) and _has_motw(wv_core))
        env2 = {**os.environ, "MIQIPET_CONFIG": str(cfg2 / "config.json"), "TEMP": str(tmp2), "TMP": str(tmp2),
                "MIQIPET_KEEP_RUNNING": "1"}
        with open(out / "app-stdout-motw-ro.log", "wb") as fh:
            app = subprocess.Popen([str(copy_exe), "--background"], env=env2, stdin=subprocess.DEVNULL,
                                   stdout=fh, stderr=subprocess.STDOUT)
        port2 = wait_for(lambda: read_endpoint(cfg2 / "miqipet-app.port"), 90)
        check("[motw-ro] app started with read-only Zone.Identifier DLLs (via MiqiPet.exe.config)", port2 is not None)
        time.sleep(5)
        log2 = read_text(cfg2 / "desktop.log")
        check("[motw-ro] no traceback or webview error",
              "starting MiqiPet" in log2 and "Traceback" not in log2 and "webview:" not in log2,
              "see desktop-motw-ro.log")
        check("[motw-ro] Zone.Identifier stayed intact on read-only DLLs", _has_motw(py_rt) and _has_motw(wv_core))
    finally:
        kill(app)
        subprocess.run(["taskkill", "/F", "/IM", "MiqiPet.exe"], capture_output=True, timeout=30)
        for src, name in ((cfg1 / "desktop.log", "desktop-motw.log"), (cfg2 / "desktop.log", "desktop-motw-ro.log")):
            if src.is_file():
                shutil.copy2(src, out / name)
        for p in ro_files:
            try:
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
        if copy_dir.exists():
            shutil.rmtree(copy_dir, onexc=_clear_ro)


AGENTS_PROBE = r"""
import json, sys
import agents
out = {}
for agent_id in sys.argv[1:]:
    steps = {}
    before = next((a for a in agents.detect_all() if a["id"] == agent_id), None)
    steps["tool"] = before and before.get("tool")
    steps["before"] = before and before["hooked"]["state"]
    for action in ("install", "remove"):
        try:
            reply = agents.run_action(agent_id, action)
            steps[action] = {"ok": reply.get("ok"), "state": ((reply.get("agent") or {}).get("hooked") or {}).get("state"),
                             "output": (reply.get("output") or "")[-600:]}
        except Exception as e:
            steps[action] = {"ok": False, "state": None, "output": repr(e)}
    out[agent_id] = steps
sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
"""


def agents_checks(out: Path) -> None:
    """--agents: the real command lines (the workflow installs claude, codex and pi with npm; opencode
    needs no tool, its plugin is a file) hooked up and taken out through agents.run_action, from the
    checkout, in the runner's own profile. What it shows: a .cmd found and run, the tools' UTF-8
    output read, the plugin accepted on Windows, the detection agreeing afterwards (pi's paths).
    [info] lines for now: whether these tools manage plugins without an account is not known yet."""
    wanted = ["claude_code", "codex", "pi", "opencode"]
    for tool in ("claude", "codex", "pi", "node"):
        note(f"[agents] {tool} on PATH", shutil.which(tool) or "not found")
    try:
        done = subprocess.run([sys.executable, "-c", AGENTS_PROBE, *wanted], cwd=str(ROOT), capture_output=True, timeout=900)
        result = json.loads(done.stdout.decode("utf-8", errors="replace") or "{}")
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        check("[agents] the probe ran", False, repr(e))
        return
    if not check("[agents] the probe ran", bool(result), done.stderr[-400:].decode(errors="replace")):
        return
    (out / "agents.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    for agent_id, steps in result.items():
        install, remove = steps.get("install") or {}, steps.get("remove") or {}
        tail = " / ".join((install.get("output") or "").splitlines()[-2:])
        note(f"[agents] {agent_id}: install", f"ok={install.get('ok')}, then detected as {install.get('state')} (was {steps.get('before')}); {tail}")
        note(f"[agents] {agent_id}: remove", f"ok={remove.get('ok')}, then detected as {remove.get('state')}")
    # opencode's is ours alone (a copied file): no account, no tool. That one must work
    oc = result.get("opencode") or {}
    check("[agents] opencode: hooked up, detected, taken out", (oc.get("install") or {}).get("state") == "found"
          and (oc.get("remove") or {}).get("state") == "absent", json.dumps(oc, ensure_ascii=False)[:300])


def apply_checks(out: Path) -> None:
    """updater.py's PowerShell apply script against fake folders (the same shape as the real ones)."""
    import updater
    base = out / "apply"
    shutil.rmtree(base, ignore_errors=True)
    env = {**os.environ, "MIQIPET_UPDATE_NO_OPEN": "1"}

    def fake(folder: Path, version: str) -> None:
        (folder / "_internal").mkdir(parents=True)
        (folder / "MiqiPet.exe").write_bytes(b"MZ fake")
        (folder / "_internal" / "VERSION").write_text(version + "\n", encoding="utf-8")

    def exited_pid() -> int:
        proc = subprocess.Popen(["cmd", "/c", "exit", "0"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        proc.wait(timeout=30)
        return proc.pid

    def run_script(script: Path) -> subprocess.CompletedProcess:
        return subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                              env=env, capture_output=True, text=True, timeout=180)

    # a good run
    target, staged, log = base / "good" / "MiqiPet", base / "good" / "staged" / "MiqiPet", base / "good" / "apply.log"
    fake(target, "0.0.1")
    fake(staged, "9.9.9")
    script = updater.write_apply_script(exited_pid(), target, staged, log, folder=base / "good")
    done = run_script(script)
    installed = read_text(target / "_internal" / "VERSION").strip()
    check("apply script swapped the folders", installed == "9.9.9" and done.returncode == 0,
          f"VERSION {installed!r}, exit {done.returncode}, {done.stderr.strip()[:200]}")
    check("apply script left no .old folder", not (base / "good" / "MiqiPet.old").exists())
    check("apply script wrote no apply.failed", not (base / "good" / "apply.failed").exists())
    check("apply script removed the staged folder", not staged.exists())
    # the same from a folder named in Chinese with a space (the script file carries the paths)
    cn = base / "中文 路径"
    target, staged, log = cn / "MiqiPet", cn / "staged" / "MiqiPet", cn / "apply.log"
    fake(target, "0.0.1")
    fake(staged, "9.9.9")
    done = run_script(updater.write_apply_script(exited_pid(), target, staged, log, folder=cn))
    installed = read_text(target / "_internal" / "VERSION").strip()
    check("apply script swaps folders under a Chinese path", installed == "9.9.9" and done.returncode == 0,
          f"VERSION {installed!r}, exit {done.returncode}, {done.stderr.strip()[:200]}")
    # a failing run: nothing staged
    target, staged, log = base / "bad" / "MiqiPet", base / "bad" / "staged" / "MiqiPet", base / "bad" / "apply.log"
    fake(target, "0.0.1")
    script = updater.write_apply_script(exited_pid(), target, staged, log, folder=base / "bad")
    done = run_script(script)
    check("failing apply script exits 1 and keeps the old folder",
          done.returncode == 1 and read_text(target / "_internal" / "VERSION").strip() == "0.0.1")
    check("failing apply script writes apply.failed", (base / "bad" / "apply.failed").is_file(),
          read_text(base / "bad" / "apply.failed").strip())


def clipboard_checks() -> None:
    """desktop_win.set_clipboard (the settings page's 「复制」 on Windows, instead of clip.exe), read back
    with PowerShell's Get-Clipboard: Chinese and a line break come out as written, no BOM in front."""
    import desktop_win
    text = "复制测试 MiqiPet ✓\n第二行"
    desktop_win.set_clipboard(text)
    got = subprocess.run(["powershell", "-NoProfile", "-Command",
                          "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-Clipboard -Raw"],
                         capture_output=True, timeout=30).stdout.decode("utf-8", errors="replace")
    got = got.replace("\r\n", "\n").rstrip("\n")
    check("set_clipboard: the text comes back as written (no BOM, Chinese, line break)", got == text, repr(got))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dist", type=Path, help="the folder with MiqiPet.exe (build/dist/MiqiPet)")
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "smoke")
    ap.add_argument("--skip-app", action="store_true", help="only the apply-script checks")
    ap.add_argument("--agents", action="store_true", help="also hook up the real claude / codex / pi on PATH (see 10 above)")
    args = ap.parse_args()
    if sys.platform != "win32":
        sys.exit("smoke_win.py runs on Windows only")
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    exe = args.dist.resolve() / "MiqiPet.exe"
    if not args.skip_app:
        if check("MiqiPet.exe exists", exe.is_file(), str(exe)):
            app_checks(exe, out)
            try:
                chinese_path_checks(exe, out)
            except Exception as e:   # noqa: BLE001
                check("Chinese-path checks ran", False, repr(e))
            try:
                motw_checks(exe, out)
            except Exception as e:   # noqa: BLE001
                check("Mark-of-the-Web checks ran", False, repr(e))
    if args.agents:
        try:
            agents_checks(out)
        except Exception as e:   # noqa: BLE001
            check("[agents] checks ran", False, repr(e))
    try:
        apply_checks(out)
    except Exception as e:   # noqa: BLE001
        check("apply-script checks ran", False, repr(e))
    try:
        clipboard_checks()
    except Exception as e:   # noqa: BLE001
        check("clipboard checks ran", False, repr(e))
    failed = [name for name, ok, _ in RESULTS if ok is False]
    checks = [r for r in RESULTS if r[1] is not None]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} checks passed" + (f"; failed: {', '.join(failed)}" if failed else ""))
    mark = {True: "ok  ", False: "FAIL", None: "info"}
    (out / "summary.txt").write_text("\n".join(f"{mark[ok]} {name}{': ' + d if d else ''}" for name, ok, d in RESULTS) + "\n",
                                     encoding="utf-8")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
