"""Windows: the pet window behaviour pywebview has no switch for, through user32 / dwmapi (ctypes).
The counterpart of the PyObjC code in app.py's style_pet_window / _apply_pet_window / show_pet /
gaze_loop. Built and smoke-tested in GitHub Actions (.github/workflows/windows.yml).

pywebview's Windows backend (winforms.py) is a WinForms Form per window: `window.native` is the Form,
its Handle the HWND. pywebview already: calls SetProcessDPIAware() (so our x / y / width / height stay
logical pixels and it scales them), sets WS_EX_NOACTIVATE for focus=False, makes the WebView2 background
transparent for transparent=True, and draws a dark title bar when the system theme is dark.

What is added here, per preference (app.py's prefs):
  level        "top": HWND_TOPMOST (above every ordinary window). "normal": not topmost.
               "desktop": not topmost and pushed to the bottom of the z-order (above the wallpaper,
               below the other windows: Windows has no "below the desktop icons" layer for a plain window).
  click_through  WS_EX_TRANSPARENT | WS_EX_LAYERED on the form alone, opaque through
               SetLayeredWindowAttributes: a layered top-level window with WS_EX_TRANSPARENT is skipped by
               hit-testing as a whole, children included. Not on the children: with WS_EX_LAYERED on
               WebView2's child HWNDs too they paint black.
  fullscreen   nothing: Windows has no Spaces; a topmost window already shows over full-screen apps.
Always: WS_EX_TOOLWINDOW without WS_EX_APPWINDOW (no taskbar button, not in Alt-Tab), WS_EX_NOACTIVATE.
show() uses SW_SHOWNOACTIVATE, because pywebview's show() calls Form.Activate() and takes the keyboard
from whatever the user is typing in. mouse_vector() is the gaze's measure: GetCursorPos against
GetWindowRect, both physical pixels, y down (no flipping, unlike Cocoa).
"""

from __future__ import annotations

import ctypes
import os
import platform
from ctypes import wintypes
from pathlib import Path
from i18n import N_, tr

# Our own handles on the DLLs, NOT ctypes.windll.user32: that object is shared by the whole process, and
# the argtypes set below would apply to pywebview's calls too. Its Form.move() passes None for the
# width and height of SetWindowPos, which a c_int argtype refuses ("argument 5: TypeError"): every move
# would fail, and the pet could not be dragged, snapped or sent home.
user32 = ctypes.WinDLL("user32")
dwmapi = ctypes.WinDLL("dwmapi")

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
HWND_BOTTOM = 1
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
DWMWA_USE_IMMERSIVE_DARK_MODE = 20          # Windows 10 20H1+; 19 on 1809
LWA_ALPHA = 0x2
WM_RBUTTONUP = 0x0205
LEVELS = ("top", "normal", "desktop")

user32.GetWindowLongPtrW.restype = ctypes.c_longlong
user32.GetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int)
user32.SetWindowLongPtrW.restype = ctypes.c_longlong
user32.SetWindowLongPtrW.argtypes = (wintypes.HWND, ctypes.c_int, ctypes.c_longlong)
user32.SetWindowPos.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
user32.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user32.IsWindow.argtypes = (wintypes.HWND,)
user32.IsWindowVisible.argtypes = (wintypes.HWND,)
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.SetLayeredWindowAttributes.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_ubyte, wintypes.DWORD)
user32.PostMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
dwmapi.DwmSetWindowAttribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD), ("szDevice", wintypes.WCHAR * 32)]


MONITORINFOF_PRIMARY = 1
MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT),
                                     wintypes.LPARAM)
user32.EnumDisplayMonitors.restype = wintypes.BOOL
user32.EnumDisplayMonitors.argtypes = (wintypes.HDC, ctypes.POINTER(wintypes.RECT), MONITORENUMPROC, wintypes.LPARAM)
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.GetMonitorInfoW.argtypes = (wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEXW))
try:   # Windows 10 1607+
    user32.GetDpiForWindow.restype = wintypes.UINT
    user32.GetDpiForWindow.argtypes = (wintypes.HWND,)
    user32.GetDpiForSystem.restype = wintypes.UINT
    user32.GetDpiForSystem.argtypes = ()
except AttributeError:
    pass


def dpi_scale(window=None) -> float:
    """pywebview's logical-to-physical factor, the one its Form.move() / resize() / x / y use
    (winforms.py `_scale`: GetDpiForWindow / 96); before the window exists, the system's DPI. Both are
    96 (factor 1) while the process is not DPI aware yet (pywebview calls SetProcessDPIAware() in
    webview.start()), and so are the monitor rectangles: they stay in step either way."""
    try:
        hwnd = hwnd_of(window) if window is not None else None
        dpi = user32.GetDpiForWindow(hwnd) if hwnd else user32.GetDpiForSystem()
    except (AttributeError, OSError):
        return 1.0
    return dpi / 96 if dpi else 1.0


def monitors_info(window=None) -> list:
    """Every monitor with stable device id, readable name, primary flag, logical bounds/work (in
    pywebview's coordinates) and raw physical bounds/work (for exact SetWindowPos placement on
    mixed-DPI secondary displays). Primary monitor is first."""
    k = dpi_scale(window)
    found = []

    def each(hmonitor, hdc, rect, data):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            m, w = info.rcMonitor, info.rcWork
            dev = (info.szDevice or "").strip()
            found.append((bool(info.dwFlags & MONITORINFOF_PRIMARY), dev,
                          (m.left, m.top, m.right - m.left, m.bottom - m.top),
                          (w.left, w.top, w.right - w.left, w.bottom - w.top)))
        return True

    try:
        if not user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(each), 0):
            return []
    except OSError:
        return []

    def logical(r):
        return tuple(int(round(v / k)) for v in r)

    found.sort(key=lambda f: not f[0])   # the primary first, like webview.screens
    result = []
    for idx, (primary, dev, phys_b, phys_w) in enumerate(found):
        short = dev.replace("\\\\.\\", "") if dev else f"DISPLAY{idx + 1}"
        label = tr("主显示器") if primary else tr("显示器 {0}", idx + 1)
        if short:
            label = f"{label} ({short})"
        result.append({
            "id": f"win:{dev or idx}",
            "name": label,
            "primary": primary,
            "bounds": logical(phys_b),
            "work": logical(phys_w),
            "phys_bounds": phys_b,
            "phys_work": phys_w,
        })
    return result


def monitors(window=None) -> list:
    """Every monitor as ((left, top, width, height), (its work area: without the taskbar)) in the
    logical pixels of pywebview's window.x / y / move(), the primary one first; [] when the call fails."""
    return [(m["bounds"], m["work"]) for m in monitors_info(window)]


def hwnd_of(window) -> int | None:
    """The HWND of a pywebview window, None before its Form exists."""
    native = getattr(window, "native", None)
    if native is None:
        return None
    try:
        return int(native.Handle.ToInt64())
    except Exception:   # noqa: BLE001  a Form being torn down
        return None


def _set_ex_style(hwnd: int, add: int = 0, remove: int = 0) -> None:
    style = user32.GetWindowLongPtrW(hwnd, GWL_EXSTYLE)
    wanted = (style | add) & ~remove
    if wanted != style:
        user32.SetWindowLongPtrW(hwnd, GWL_EXSTYLE, wanted)
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED)


def apply_pet(window, prefs: dict) -> None:
    """level, click_through, and the fixed bits (tool window, no activation). Any thread: these user32
    calls marshal to the window's thread themselves."""
    hwnd = hwnd_of(window)
    if not hwnd or not user32.IsWindow(hwnd):
        return
    _set_ex_style(hwnd, add=WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, remove=WS_EX_APPWINDOW)
    if prefs.get("click_through"):
        _set_ex_style(hwnd, add=WS_EX_TRANSPARENT | WS_EX_LAYERED)
        user32.SetLayeredWindowAttributes(hwnd, 0, 255, LWA_ALPHA)   # a layered window shows nothing until told how
    else:
        _set_ex_style(hwnd, remove=WS_EX_TRANSPARENT | WS_EX_LAYERED)
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE
    level = prefs.get("level") if prefs.get("level") in LEVELS else "top"
    if level == "top":
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
    else:
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
        if level == "desktop":
            user32.SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0, flags)


def show_pet(window, show: bool) -> bool:
    """Shows without activating, or hides. False when the window has no HWND yet (caller falls back)."""
    hwnd = hwnd_of(window)
    if not hwnd or not user32.IsWindow(hwnd):
        return False
    user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE if show else SW_HIDE)
    return True


def send_to_back(window) -> None:
    """Behind every other window (the deck at level "desktop"), without activating it."""
    hwnd = hwnd_of(window)
    if hwnd and user32.IsWindow(hwnd):
        user32.SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def foreground_hwnd() -> int | None:
    """Current top-level foreground HWND, or None."""
    try:
        h = int(user32.GetForegroundWindow() or 0)
        return h or None
    except Exception:   # noqa: BLE001
        return None


def _restore_foreground(deck_hwnd: int, target_hwnd: int | None) -> None:
    """If the newly created deck window grabbed foreground focus (pywebview WinForms calls
    Form.Show() + webview.Focus() right after shown.set()), return foreground to target_hwnd."""
    if not target_hwnd or target_hwnd == deck_hwnd:
        return
    try:
        if (user32.IsWindow(deck_hwnd) and user32.GetForegroundWindow() == deck_hwnd
                and user32.IsWindow(target_hwnd) and user32.IsWindowVisible(target_hwnd)):
            user32.SetForegroundWindow(target_hwnd)
    except Exception:   # noqa: BLE001
        pass


def apply_deck(window, level: str, display_id: str | None = None, use_work: bool = True,
               restore_fg: int | None = None) -> None:
    """Configure the secondary-display Command Deck window: no taskbar button, no focus steal,
    requested z-order, and exact physical placement on the target monitor."""
    hwnd = hwnd_of(window)
    if not hwnd or not user32.IsWindow(hwnd):
        return
    _set_ex_style(hwnd, add=WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
                  remove=WS_EX_APPWINDOW | WS_EX_TRANSPARENT | WS_EX_LAYERED)
    phys = None
    if display_id:
        for m in monitors_info(window):
            if m["id"] == display_id or (display_id == "primary" and m["primary"]):
                phys = m["phys_work"] if use_work else m["phys_bounds"]
                break
    z = HWND_TOPMOST if level == "top" else HWND_BOTTOM if level == "desktop" else HWND_NOTOPMOST
    if level != "top":
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    if phys is not None:
        x, y, w, h = phys
        user32.SetWindowPos(hwnd, z, int(x), int(y), int(w), int(h), SWP_NOACTIVATE)
    else:
        user32.SetWindowPos(hwnd, z, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
    if restore_fg and restore_fg != hwnd:
        import threading
        _restore_foreground(hwnd, restore_fg)
        # pywebview's WinForms on_shown calls self.browser.webview.Focus() right after shown.set()
        for delay in (0.15, 0.5, 1.2):
            threading.Timer(delay, _restore_foreground, args=(hwnd, restore_fg)).start()


def mouse_vector(window):
    """(dx, dy, half width) of the mouse from the window's centre, physical pixels, y down; None
    without a window."""
    hwnd = hwnd_of(window)
    if not hwnd or not user32.IsWindow(hwnd):
        return None
    pt, rc = wintypes.POINT(), wintypes.RECT()
    if not user32.GetCursorPos(ctypes.byref(pt)) or not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
        return None
    cx, cy = (rc.left + rc.right) / 2, (rc.top + rc.bottom) / 2
    return pt.x - cx, pt.y - cy, (rc.right - rc.left) / 2


def dark_title_bar(window) -> None:
    """The settings window: a dark title bar whatever the system theme (the page is dark). Cosmetic."""
    hwnd = hwnd_of(window)
    if not hwnd:
        return
    value = ctypes.c_int(1)
    for attribute in (DWMWA_USE_IMMERSIVE_DARK_MODE, 19):
        if dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value)) == 0:
            return


def message_box(title: str, text: str) -> None:
    """A plain MessageBox (for a fatal start-up problem, before any window exists)."""
    user32.MessageBoxW(None, text, title, 0x10)   # MB_ICONERROR


def popup_tray_menu(tray_hwnd: int, notify_message: int) -> bool:
    """The tray icon's menu at the mouse, for a right click on the pet: the tray window is told what
    the shell tells it when its icon is right-clicked (its callback message with WM_RBUTTONUP), so the
    menu, its items and their actions are the tray's own. Posted, not sent: the menu runs on the tray's
    thread. False without a tray window."""
    if not tray_hwnd or not user32.IsWindow(tray_hwnd):
        return False
    return bool(user32.PostMessageW(tray_hwnd, notify_message, 0, WM_RBUTTONUP))


# The clipboard, through user32 / kernel32 instead of clip.exe: clip is a console program (a
# windowless app starting it can flash a console window), and it reads its input as the ANSI code
# page unless a UTF-16 BOM leads it, which some versions then keep in the text
kernel32 = ctypes.WinDLL("kernel32")
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
user32.OpenClipboard.restype = wintypes.BOOL
user32.OpenClipboard.argtypes = (wintypes.HWND,)
user32.EmptyClipboard.restype = wintypes.BOOL
user32.EmptyClipboard.argtypes = ()
user32.SetClipboardData.restype = wintypes.HANDLE
user32.SetClipboardData.argtypes = (wintypes.UINT, wintypes.HANDLE)
user32.CloseClipboard.restype = wintypes.BOOL
user32.CloseClipboard.argtypes = ()
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalAlloc.argtypes = (wintypes.UINT, ctypes.c_size_t)
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalLock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalUnlock.argtypes = (wintypes.HGLOBAL,)
kernel32.GlobalFree.restype = wintypes.HGLOBAL
kernel32.GlobalFree.argtypes = (wintypes.HGLOBAL,)
kernel32.DeleteFileW.restype = wintypes.BOOL
kernel32.DeleteFileW.argtypes = (wintypes.LPCWSTR,)


WEBVIEW2_MISSING_MSG = (
    N_("MiqiPet 需要 Microsoft Edge WebView2 运行时。\n"
    "请安装它（https://developer.microsoft.com/microsoft-edge/webview2/）后再打开。")
)
NETFX_MISSING_MSG = (
    N_("MiqiPet 需要 .NET Framework 4.6.2 或更高版本。\n"
    "请先更新 Windows 或安装 .NET Framework 4.8 后再打开。")
)
_WEBVIEW2_GUIDS = (
    "{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}",   # Evergreen Runtime
    "{2CD8A007-E189-409D-A2C8-9AF4EF3C72AA}",   # Beta
    "{0D50BFEC-CD6A-4F9A-964C-C7416E3ACB10}",   # Dev
    "{65C35B14-6C1D-4122-AC46-7148CC9D6497}",   # Canary
)
_UNBLOCK_SKIP_DIRS = frozenset({"web", "assets", "miqipet-plugin", "tools"})


def _delete_motw(path: Path) -> bool:
    """Remove the NTFS Zone.Identifier Alternate Data Stream (Mark of the Web) from path.
    Returns True only when the stream existed and was deleted."""
    full = os.path.abspath(str(path))
    stream = f"{full}:Zone.Identifier"
    if len(stream) >= 248 and not stream.startswith("\\\\?\\"):
        stream = ("\\\\?\\UNC\\" + stream[2:]) if stream.startswith("\\\\") else ("\\\\?\\" + stream)
    try:
        return bool(kernel32.DeleteFileW(stream))
    except OSError:
        return False


def unblock_runtime_files(base: Path, exe: Path | None = None, log=None) -> int:
    """Strip Windows Mark of the Web (:Zone.Identifier) from bundled DLLs before .NET / pythonnet
    loads them. Extracting a browser-downloaded zip with Windows File Explorer propagates
    Zone.Identifier to every extracted file, causing .NET Framework (clr_loader) to reject
    Python.Runtime.dll and Microsoft.Web.WebView2.*.dll (0x80131515). Paired with
    MiqiPet.exe.config (<loadFromRemoteSources enabled="true"/>) for read-only install folders."""
    removed = 0
    base_path = Path(base)
    if base_path.is_dir():
        base_abs = os.path.normcase(os.path.abspath(str(base_path)))
        for dirpath, dirnames, filenames in os.walk(base_path):
            if os.path.normcase(os.path.abspath(dirpath)) == base_abs:
                dirnames[:] = [d for d in dirnames if d not in _UNBLOCK_SKIP_DIRS]
            for name in filenames:
                if name.lower().endswith(".dll") and _delete_motw(Path(dirpath) / name):
                    removed += 1
    if exe is not None:
        exe_path = Path(exe)
        for p in (exe_path, exe_path.with_name(exe_path.name + ".config")):
            if p.is_file() and _delete_motw(p):
                removed += 1
    if removed and log is not None:
        log(f"unblocked {removed} runtime file(s) (Zone.Identifier)")
    return removed


def _webview2_loader_version(base: Path | None) -> str | None:
    if base is None:
        return None
    mach = platform.machine().lower()
    if mach in ("arm64", "aarch64") and ctypes.sizeof(ctypes.c_void_p) == 8:
        arch_dir = "win-arm64"
    elif ctypes.sizeof(ctypes.c_void_p) == 8:
        arch_dir = "win-x64"
    else:
        arch_dir = "win-x86"
    candidates = (
        Path(base) / "webview" / "lib" / "runtimes" / arch_dir / "native" / "WebView2Loader.dll",
        Path(base) / "WebView2Loader.dll",
    )
    for dll in candidates:
        if not dll.is_file():
            continue
        try:
            loader = ctypes.WinDLL(str(dll))
            fn = loader.GetAvailableCoreWebView2BrowserVersionString
            fn.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p))
            fn.restype = ctypes.c_long
            ptr = ctypes.c_void_p()
            hr = fn(None, ctypes.byref(ptr))
            if ptr.value:
                try:
                    ver = ctypes.wstring_at(ptr.value)
                finally:
                    ole32 = ctypes.WinDLL("ole32")
                    ole32.CoTaskMemFree.argtypes = (ctypes.c_void_p,)
                    ole32.CoTaskMemFree(ptr)
                if hr == 0 and ver:
                    return ver
        except (OSError, AttributeError):
            continue
    return None


def _webview2_registry_version() -> str | None:
    import winreg
    for guid in _WEBVIEW2_GUIDS:
        subkey = rf"SOFTWARE\Microsoft\EdgeUpdate\Clients\{guid}"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
                try:
                    with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | view) as key:
                        pv, _ = winreg.QueryValueEx(key, "pv")
                except OSError:
                    continue
                if isinstance(pv, str):
                    ver = pv.strip()
                    if ver and ver != "0.0.0.0":
                        try:
                            if int(ver.split(".")[0]) >= 86:
                                return ver
                        except ValueError:
                            pass
    return None


def has_webview2(base: Path | None = None) -> bool:
    """True when Microsoft Edge WebView2 Runtime (86+) is installed on this machine."""
    return bool(_webview2_loader_version(base) or _webview2_registry_version())


def has_netfx_462() -> bool:
    """True when .NET Framework 4.6.2+ (Release >= 394802) is installed, required by pywebview."""
    import winreg
    try:
        with winreg.OpenKey(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full",
        ) as key:
            release, _ = winreg.QueryValueEx(key, "Release")
            return isinstance(release, int) and release >= 394802
    except OSError:
        return False


def startup_error_message(exc: BaseException, log_path: Path, base: Path | None = None) -> str:
    """Accurate message for a fatal webview.start() failure on Windows (never blame WebView2
    when WebView2 is present and the actual failure is .NET / pythonnet / DLL blocking)."""
    if not has_webview2(base):
        return tr(WEBVIEW2_MISSING_MSG)
    if not has_netfx_462():
        return tr(NETFX_MISSING_MSG)
    detail = " ".join(f"{type(exc).__name__}: {exc}".split())[:240]
    lower = detail.lower()
    if ("python.runtime" in lower or "0x80131515" in lower or "clr" in lower
            or "netfx" in lower or "coreclr" in lower):
        return (
            tr("MiqiPet 无法加载界面组件（Windows 安全策略可能阻止了压缩包里的 DLL）。\n\n请右键下载的压缩包 →「属性」→ 勾选「解除锁定」后重新解压，或确认安全软件没有拦截 _internal 目录中的文件。\n\n错误详情：{0}\n日志：{1}", detail, log_path)
        )
    return (
        tr("MiqiPet 启动窗口失败。\n\n错误详情：{0}\n日志：{1}", detail, log_path)
    )


def set_clipboard(text: str, window=None) -> None:
    """text as the clipboard's Unicode text (line ends as CRLF). window: a pywebview window to own the
    clipboard (with no owner, EmptyClipboard leaves it ownerless and SetClipboardData may fail). Another
    app can hold the clipboard for a moment: a few tries. Raises OSError."""
    import time
    data = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0"
    owner = hwnd_of(window) if window is not None else None
    for _ in range(10):
        if user32.OpenClipboard(owner):
            break
        time.sleep(0.03)
    else:
        raise OSError(f"clipboard busy ({ctypes.GetLastError()})")
    try:
        if not user32.EmptyClipboard():
            raise OSError(f"EmptyClipboard failed ({ctypes.GetLastError()})")
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            raise OSError("GlobalAlloc failed")
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            kernel32.GlobalFree(handle)
            raise OSError("GlobalLock failed")
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):   # on success the system owns handle
            kernel32.GlobalFree(handle)
            raise OSError(f"SetClipboardData failed ({ctypes.GetLastError()})")
    finally:
        user32.CloseClipboard()
