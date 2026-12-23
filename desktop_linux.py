"""Linux: the tray icon, the pet window behaviour and "bring that terminal forward", through Qt and X11.
The counterpart of desktop_mac.py (menu) + the PyObjC code in app.py, and of desktop_win.py.

pywebview runs on its Qt backend here (PySide6 + QtWebEngine, forced in app.py with PYWEBVIEW_GUI=qt):
unlike GTK + WebKitGTK it is all in pip wheels, so PyInstaller can ship it in the app's own folder, as
on macOS and Windows. `window.native` is pywebview's BrowserView, a QMainWindow.

Everything Qt happens on the GUI (main) thread: on_gui(fn) queues fn there from any thread, through a
signal of an object that lives on it. init() makes that object, so it must be called on the main thread
before webview.start().

X11 only (in a Wayland session through XWayland: prepare_environment() asks Qt for its xcb platform).
A Wayland client cannot place its own windows, keep one above the others, or ask where the pointer is,
which is all a desktop pet does. Under XWayland it is an X client among Wayland ones, with limits:
the pointer's position stops updating while it is over a native Wayland window (the eyes freeze), and
only X11 windows can be found, so jump() and terminal_in_front() miss a native Wayland terminal. What Qt has no switch for goes through libX11 (ctypes) on a
connection of our own: the pet on every workspace and out of the taskbar (EWMH _NET_WM_STATE /
_NET_WM_DESKTOP), which window belongs to a session's terminal (_NET_WM_PID up the CLI's process
tree) and bringing it forward (_NET_ACTIVE_WINDOW).

What is here, per preference (app.py's prefs):
  level          "top": Qt.WindowStaysOnTopHint. "normal": neither. "desktop": Qt.WindowStaysOnBottomHint
                 (under every window, above the wallpaper and the desktop icons' window).
  click_through  an empty input shape on the X window (clicks reach what is underneath), plus
                 Qt.WindowTransparentForInput, which by itself did nothing on xcb.
  fullscreen     nothing: a keep-above window already shows over full-screen windows on most window managers.
Always: Qt.Tool (a utility window: no taskbar button), never takes the focus (pywebview sets
WindowDoesNotAcceptFocus for focus=False), on every workspace.
"""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import core
from applog import log
from i18n import tr

ASSETS = core.BASE / "assets"
# The same colours as desktop_tray.py: Pet Coral, Amber Alert, Error Red
COLOURS = {None: (0xFF, 0x5E, 0x62), "waiting": (0xFF, 0xB8, 0x00), "error": (0xEF, 0x44, 0x44)}
LEVELS = ("top", "normal", "desktop")
# After show(): the window manager has to have mapped the window first, and it drops the request
# for a window it does not manage yet (xfwm4 under Xvfb needed more than 200 ms): asked a few times
STICK_AFTER_MS = (200, 1000, 3000)

_bridge = None                # the GUI thread's object, made by init()
_main_thread = None


# ── before Qt starts ─────────────────────────────────────────────

def _userns_restricted() -> bool:
    """Chromium's sandbox needs unprivileged user namespaces. Ubuntu 23.10+ only gives them to
    programs with an AppArmor profile, and a few distributions turn them off altogether."""
    for path, bad in (("/proc/sys/kernel/apparmor_restrict_unprivileged_userns", "1"),
                      ("/proc/sys/kernel/unprivileged_userns_clone", "0"),
                      ("/proc/sys/user/max_user_namespaces", "0")):
        try:
            if Path(path).read_text().strip() == bad:
                return True
        except OSError:
            pass
    return False


def prepare_environment() -> None:
    """Environment variables Qt and pywebview read when they start; call before anything touches
    webview.screens or creates a window.

    - PYWEBVIEW_GUI=qt: pywebview would otherwise try GTK first (see the module text).
    - QT_QPA_PLATFORM=xcb when there is an X display (XWayland included) and the user did not choose.
    - QTWEBENGINE_DISABLE_SANDBOX=1 where Chromium's sandbox cannot start (no unprivileged user
      namespaces, or running as root): without it QtWebEngine aborts the whole app. The pages are the
      app's own, from 127.0.0.1.
    - software rendering where OpenGL does not work (_gl_works; MIQIPET_SOFTWARE_GL=1 forces it)."""
    os.environ.setdefault("PYWEBVIEW_GUI", "qt")
    os.environ.setdefault("QT_API", "pyside6")
    if os.environ.get("DISPLAY"):
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    if "QTWEBENGINE_DISABLE_SANDBOX" not in os.environ and (os.geteuid() == 0 or _userns_restricted()):
        os.environ["QTWEBENGINE_DISABLE_SANDBOX"] = "1"
    if os.environ.get("MIQIPET_SOFTWARE_GL") == "1" or ("QT_XCB_GL_INTEGRATION" not in os.environ and not _gl_works()):
        software_rendering()


def software_rendering() -> None:
    """No OpenGL at all: Qt without its GLX / EGL integration, Chromium drawing in software. Slower, and
    all the pet needs (a 240 × 240 canvas)."""
    os.environ["QT_XCB_GL_INTEGRATION"] = "none"
    os.environ["QT_QUICK_BACKEND"] = "software"
    os.environ["QT_OPENGL"] = "software"
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if "--disable-gpu" not in flags:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " --disable-gpu").strip()
    os.environ["MIQIPET_SOFTWARE_GL"] = "1"   # for the log line at start, and for a daemon / relaunch started from here


def _gl_works() -> bool:
    """Whether Qt can make an OpenGL context here, asked of a child process (`--probe-gl`, probe_gl()
    below): where it cannot (a virtual machine or remote X display without GLX, broken drivers; the
    ubuntu-24.04 CI runner), QtWebEngine does not fail, it aborts the whole process with "Could not
    initialize GLX". A probe that dies or hangs counts as no."""
    if not os.environ.get("DISPLAY"):
        return True   # nothing to ask; Qt will say what it thinks of that itself
    argv = [sys.executable, "--probe-gl"] if core.FROZEN else [sys.executable, str(core.HERE / "app.py"), "--probe-gl"]
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def probe_gl() -> int:
    """`app.py --probe-gl`: 0 when an OpenGL context can be made on this display. Its own process,
    because the failure it looks for is an abort."""
    os.environ.setdefault("QT_API", "pyside6")
    if os.environ.get("DISPLAY"):
        os.environ.setdefault("QT_QPA_PLATFORM", "xcb")
    from qtpy.QtGui import QGuiApplication, QOffscreenSurface, QOpenGLContext
    app = QGuiApplication(sys.argv[:1])
    context = QOpenGLContext()
    if not context.create():
        return 3
    surface = QOffscreenSurface()
    surface.create()
    ok = context.makeCurrent(surface)
    context.doneCurrent()
    del app
    return 0 if ok else 4


# ── the GUI thread ───────────────────────────────────────────────

def init() -> None:
    """Main thread, after pywebview made its QApplication (webview.screens does) and before
    webview.start(): the object on_gui() posts to, and the app's name and icon."""
    global _bridge, _main_thread
    from qtpy import QtCore
    from qtpy.QtGui import QIcon
    from qtpy.QtWidgets import QApplication

    class Bridge(QtCore.QObject):
        call = QtCore.Signal(object)

        def __init__(self):
            super().__init__()
            self.call.connect(self.run)   # the receiver lives on this thread: queued when emitted from another

        @QtCore.Slot(object)
        def run(self, fn):
            try:
                fn()
            except Exception as e:   # noqa: BLE001  never into Qt's event loop
                log(f"gui call: {e!r}")

    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("MiqiPet")
    app.setDesktopFileName("miqipet")           # the launcher entry login_item.py writes: the dock's icon follows it
    app.setQuitOnLastWindowClosed(False)        # a hidden pet and a closed settings window is not the end
    icon = ASSETS / "app-icon-1024.png"
    if icon.is_file():
        app.setWindowIcon(QIcon(str(icon)))
    _main_thread = threading.current_thread()
    _bridge = Bridge()


def on_gui(fn) -> None:
    """fn() on the GUI thread: now when called from it, else queued. Dropped (and logged) before init()."""
    if _bridge is None:
        log("gui call before init, dropped")
        return
    if threading.current_thread() is _main_thread:
        try:
            fn()
        except Exception as e:   # noqa: BLE001
            log(f"gui call: {e!r}")
        return
    _bridge.call.emit(fn)


def on_gui_wait(fn, timeout: float = 1.0, default=None):
    """fn()'s result from the GUI thread, waiting at most `timeout`; `default` when it does not come."""
    if _bridge is None:
        return default
    if threading.current_thread() is _main_thread:
        try:
            return fn()
        except Exception as e:   # noqa: BLE001
            log(f"gui call: {e!r}")
            return default
    done = threading.Event()
    box = {}

    def run():
        try:
            box["value"] = fn()
        finally:
            done.set()

    _bridge.call.emit(run)
    return box.get("value", default) if done.wait(timeout) else default


# ── screens ──────────────────────────────────────────────────────

def _on_gui_read(fn, default):
    """QScreen objects belong to the GUI thread and go away when a screen is unplugged: read them
    there. Before init() there is no GUI loop yet, and reading here is the only way."""
    if _bridge is None:
        return fn()
    return on_gui_wait(fn, 1.0, default)


def screen_areas() -> list:
    """pywebview's screens (their .frame is the QScreen) as ((left, top, width, height), work area):
    the work area leaves out panels and docks (QScreen.availableGeometry). Qt's device-independent
    pixels, the unit of window.x / y / move()."""
    return _on_gui_read(_screen_areas, [])


def _screen_areas() -> list:
    import webview
    screens = list(webview.screens)
    areas = []
    for s in screens:
        bounds = (s.x, s.y, s.width, s.height)
        work = bounds
        try:
            g = s.frame.availableGeometry()
            if g.width() > 0 and g.height() > 0:
                work = (g.x(), g.y(), g.width(), g.height())
        except Exception:   # noqa: BLE001  the whole screen then
            pass
        areas.append((bounds, work))
    return areas


def display_list() -> list[dict]:
    """Linux/Qt screens with stable QScreen.name(), primary first, bounds and work areas."""
    return _on_gui_read(_display_list, [])


def _display_list() -> list[dict]:
    import webview
    screens = list(webview.screens)
    out = []
    for idx, s in enumerate(screens):
        bounds = [s.x, s.y, s.width, s.height]
        work = list(bounds)
        name = ""
        try:
            g = s.frame.availableGeometry()
            if g.width() > 0 and g.height() > 0:
                work = [g.x(), g.y(), g.width(), g.height()]
            name = str(s.frame.name() or "")
        except Exception:   # noqa: BLE001
            pass
        did = f"qt:{name}" if name else f"idx:{idx}"
        out.append({
            "id": did,
            "index": idx,
            "name": name or (tr("主屏幕") if idx == 0 else tr("显示器 {0}", idx + 1)),
            "primary": idx == 0,
            "bounds": bounds,
            "work": work,
        })
    return out


# ── the pet window ───────────────────────────────────────────────

def _native(window):
    return getattr(window, "native", None)


def apply_pet(window, prefs: dict) -> None:
    """level, click_through and the fixed bits (utility window, every workspace). Any thread."""
    native = _native(window)
    if native is None:
        return

    def apply():
        from qtpy import QtCore
        Qt = QtCore.Qt
        flags = native.windowFlags()
        wanted = flags & ~(Qt.WindowStaysOnTopHint | Qt.WindowStaysOnBottomHint | Qt.WindowTransparentForInput)
        wanted |= Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus
        level = prefs.get("level") if prefs.get("level") in LEVELS else "top"
        if level == "top":
            wanted |= Qt.WindowStaysOnTopHint
        elif level == "desktop":
            wanted |= Qt.WindowStaysOnBottomHint
        if prefs.get("click_through"):
            wanted |= Qt.WindowTransparentForInput
        if wanted != flags:
            visible, pos = native.isVisible(), native.pos()
            native.setWindowFlags(wanted)   # Qt makes a new native window for new flags, hidden
            native.move(pos)
            if visible:
                native.show()
        if native.isVisible():
            _stick_later(native, bool(prefs.get("click_through")))
        _drag_later(native)

    on_gui(apply)


_drag_filters: dict = {}   # id(native) -> its filter (kept alive here)


def _drag_later(native) -> None:
    """GUI thread: dragging the pet by any point of it (pywebview's easy_drag, done here: its own is an
    application-wide Python event filter, which segfaults under PySide6). QtWebEngine draws in a child
    widget that only exists once a page is loading, and may replace it: installed now and again a
    little later, on every child there is."""
    from qtpy import QtCore
    from qtpy.QtWidgets import QWidget

    class Drag(QtCore.QObject):
        def __init__(self):
            super().__init__(native)
            self.offset = None

        def eventFilter(self, obj, event):   # noqa: N802
            kind = event.type()
            if kind == QtCore.QEvent.MouseButtonPress and event.button() == QtCore.Qt.LeftButton:
                self.offset = event.globalPosition().toPoint() - native.frameGeometry().topLeft()
            elif kind == QtCore.QEvent.MouseMove and self.offset is not None and event.buttons() & QtCore.Qt.LeftButton:
                native.move(event.globalPosition().toPoint() - self.offset)
            elif kind == QtCore.QEvent.MouseButtonRelease:
                self.offset = None
            return False   # the page still gets the event: its mouseup is what reports the drop

    drag = _drag_filters.get(id(native))
    if drag is None:
        drag = _drag_filters[id(native)] = Drag()

    def install():
        try:
            for child in native.findChildren(QWidget):
                child.installEventFilter(drag)   # again is fine: Qt keeps one copy of a filter per object
        except Exception as e:   # noqa: BLE001
            log(f"pet window: drag: {e}")

    install()
    for delay in (500, 2000, 5000):
        QtCore.QTimer.singleShot(delay, install)


def show_pet(window, show: bool) -> None:
    """Shows (never activating: WA_ShowWithoutActivating is on) or hides the pet."""
    native = _native(window)
    if native is None:
        return

    def run():
        from qtpy import QtCore
        if show:
            native.show()
            _stick_later(native, bool(native.windowFlags() & QtCore.Qt.WindowTransparentForInput))
        else:
            native.hide()

    on_gui(run)


def _stick_later(native, click_through: bool = False) -> None:
    """GUI thread: the pet on every workspace, out of the taskbar and the pager, once the window
    manager has the window (it ignores these requests for a window it does not manage yet); and its
    input shape, empty for click_through. Qt.WindowTransparentForInput alone did nothing here (Qt
    6.12, xcb: a right click still opened the menu and a drag still moved the pet), so the shape is
    set on the X window itself."""
    from qtpy import QtCore

    def stick():
        try:
            # windowHandle(), not QWidget.winId(): after setWindowFlags() remade the native window,
            # PySide's winId() still gave the old one
            handle = native.windowHandle()
            if native.isVisible() and handle is not None:
                x11().stick(int(handle.winId()))
                x11().input_through(int(handle.winId()), click_through)
        except Exception as e:   # noqa: BLE001  cosmetic: the pet then lives on one workspace
            log(f"pet window: sticky: {e}")

    for delay in STICK_AFTER_MS:
        QtCore.QTimer.singleShot(delay, stick)


def resize_pet(window, size: int) -> None:
    """The pet at another scale: pywebview fixed the window's size (resizable=False), so its own
    resize() cannot change it."""
    native = _native(window)
    if native is not None:
        on_gui(lambda: native.setFixedSize(size, size))


def apply_deck(window, level: str, rect: tuple | list | None = None) -> None:
    """Configure the secondary-display Command Deck window on Linux/Qt: frameless utility window,
    never steals focus, placed cleanly across the target display."""
    native = _native(window)
    if native is None:
        return

    def apply():
        from qtpy import QtCore
        Qt = QtCore.Qt
        native.setAttribute(Qt.WA_ShowWithoutActivating, True)
        flags = native.windowFlags()
        wanted = flags & ~(Qt.WindowStaysOnTopHint | Qt.WindowStaysOnBottomHint | Qt.WindowTransparentForInput)
        wanted |= Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus
        if level == "top":
            wanted |= Qt.WindowStaysOnTopHint
        elif level == "desktop":
            wanted |= Qt.WindowStaysOnBottomHint
        if wanted != flags:
            visible = native.isVisible()
            native.setWindowFlags(wanted)
            if rect is not None:
                x, y, w, h = (int(v) for v in rect)
                native.setMinimumSize(0, 0)
                native.setMaximumSize(16777215, 16777215)
                native.setGeometry(x, y, w, h)
            if visible:
                native.show()
        elif rect is not None:
            x, y, w, h = (int(v) for v in rect)
            native.setMinimumSize(0, 0)
            native.setMaximumSize(16777215, 16777215)
            native.setGeometry(x, y, w, h)
        if native.isVisible():
            if level != "desktop":
                native.raise_()
            _stick_later(native, False)

    on_gui(apply)


_mouse: dict = {}


def mouse_vector(window):
    """(dx, dy, half width) of the mouse from the pet's centre, y down; the previous tick's measure
    (asked on the GUI thread, answered a moment later), None before the first."""
    native = _native(window)
    if native is None:
        return None

    def measure():
        from qtpy.QtGui import QCursor
        g, p = native.frameGeometry(), QCursor.pos()
        _mouse["v"] = (p.x() - (g.x() + g.width() / 2), p.y() - (g.y() + g.height() / 2), g.width() / 2)

    on_gui(measure)
    return _mouse.get("v")


def activate(window) -> None:
    """The settings window in front, with the keyboard."""
    native = _native(window)
    if native is None:
        return

    def run():
        native.raise_()
        native.activateWindow()

    on_gui(run)


def set_clipboard(text: str) -> None:
    def run():
        from qtpy.QtWidgets import QApplication
        QApplication.clipboard().setText(text)

    on_gui(run)


# ── the tray icon ────────────────────────────────────────────────

def tray_icon(level):
    """assets/menubar@2x.png (a black template) painted in the level's colour."""
    from qtpy.QtGui import QColor, QIcon, QPainter, QPixmap
    pixmap = QPixmap(str(ASSETS / "menubar@2x.png"))
    painter = QPainter(pixmap)
    painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
    painter.fillRect(pixmap.rect(), QColor(*COLOURS.get(level, COLOURS[None])))
    painter.end()
    return QIcon(pixmap)


class QtTray:
    """QSystemTrayIcon with the same menu as the macOS one (DesktopApp.menu_items), the interface of
    desktop_mac.MacMenu / desktop_tray.TrayMenu. A desktop with no tray (GNOME without the
    AppIndicator extension) shows no icon: the pet's right click opens the same menu (popup())."""

    def __init__(self, app) -> None:
        self.app = app
        self.icon = None
        self.menu = None
        self.submenus: list = []
        self.session = None        # the session of the last notification, for a click on it
        self.on_message = None
        self.open = False          # between aboutToShow and aboutToHide (a tray host that draws the menu itself never makes the QMenu visible)
        self.stale = False         # a refresh asked for while open

    def start(self) -> None:
        on_gui(self._setup)

    def _setup(self) -> None:
        from qtpy.QtWidgets import QMenu, QSystemTrayIcon
        self.menu = QMenu()
        self.menu.aboutToShow.connect(self._opening)   # rebuilt each time it opens, like the macOS menu
        self.menu.aboutToHide.connect(self._closing)
        self.icon = QSystemTrayIcon(tray_icon(None))
        self.icon.setToolTip("MiqiPet")
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._activated)
        self.icon.messageClicked.connect(self._message_clicked)
        self._fill()
        self.icon.show()
        if not QSystemTrayIcon.isSystemTrayAvailable():
            log("tray: this desktop has no system tray now; the pet's right click has the menu")

    def _opening(self) -> None:
        self._fill()
        self.open = True

    def _closing(self) -> None:
        from qtpy import QtCore
        self.open = False
        if self.stale:   # after the clicked item's action has been delivered
            QtCore.QTimer.singleShot(0, lambda: None if self.open else self._fill())

    def _fill(self) -> None:
        if self.menu is None:
            return
        self.stale = False
        self.menu.clear()
        for sub in self.submenus:
            sub.deleteLater()
        self.submenus = []
        self._add(self.menu, self.app.menu_items())

    def _add(self, menu, specs) -> None:
        for spec in specs:
            if spec is None:
                menu.addSeparator()
                continue
            if "submenu" in spec:
                sub = menu.addMenu(spec["label"])
                self.submenus.append(sub)
                self._add(sub, spec["submenu"])
                continue
            item = menu.addAction(spec["label"])
            item.setEnabled(not spec.get("disabled", False))
            if "checked" in spec:
                item.setCheckable(True)
                item.setChecked(bool(spec["checked"]))
            action = spec.get("action")
            if action:
                item.triggered.connect(lambda _checked=False, a=action: self._do(a))

    def _do(self, action) -> None:
        threading.Thread(target=self.app.do, args=(action,), daemon=True).start()

    def _activated(self, reason) -> None:
        from qtpy.QtWidgets import QSystemTrayIcon
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):   # a left click opens the settings
            self._do(("settings",))

    def _message_clicked(self) -> None:
        if self.session and self.on_message:
            threading.Thread(target=self.on_message, args=(self.session,), name="notify-click", daemon=True).start()

    def set_level(self, level) -> None:
        on_gui(lambda: self.icon is not None and self.icon.setIcon(tray_icon(level)))

    def refresh(self) -> None:
        # A tray host that shows the menu over D-Bus (StatusNotifierItem) may not ask before it opens:
        # keep it current. Not while it is open: the items would vanish under the mouse
        def run():
            if self.menu is None:
                return
            if self.open or self.menu.isVisible():
                self.stale = True
            else:
                self._fill()
        on_gui(run)

    def popup(self) -> None:
        def show():
            from qtpy.QtGui import QCursor
            if self.menu is not None:
                self.menu.popup(QCursor.pos())   # aboutToShow fills it
        on_gui(show)

    def notify(self, title: str, body: str, session: str, on_click) -> bool:
        """A notification through the tray icon (the desktop's notification service when the tray is
        a StatusNotifierItem, a balloon at the icon otherwise); a click calls on_click(session).
        False when there is no tray to show it at."""
        def show() -> bool:   # the GUI thread: asking Qt whether there is a tray is a Qt call too
            from qtpy.QtGui import QIcon
            from qtpy.QtWidgets import QSystemTrayIcon
            if self.icon is None or not QSystemTrayIcon.isSystemTrayAvailable() or not QSystemTrayIcon.supportsMessages():
                return False
            self.session, self.on_message = session, on_click
            self.icon.showMessage(title, body, QIcon(str(ASSETS / "app-icon-1024.png")), 8000)
            return True

        return bool(on_gui_wait(show, timeout=2.0, default=False))

    def stop(self) -> None:
        # quit() exits the process right after: wait a moment for the GUI thread, or an XEmbed tray
        # keeps a ghost of the icon until the mouse passes over it
        if self.icon is not None:
            on_gui_wait(self.icon.hide, timeout=0.5)


def notify_send(title: str, body: str) -> bool:
    """notify-send (libnotify), for a desktop with no tray. False when it is not installed."""
    tool = shutil.which("notify-send")
    if not tool:
        return False
    try:
        done = subprocess.run([tool, "-a", "MiqiPet", "-i", str(ASSETS / "app-icon-1024.png"), "--", title, body],
                              capture_output=True, timeout=5, env=core.system_env())
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0   # non-zero: no notification service to take it


def beep() -> None:
    """The alert sound: the desktop's "message" sound when a player for it is installed, else Qt's beep."""
    sound = "/usr/share/sounds/freedesktop/stereo/message.oga"
    players = [["canberra-gtk-play", "-i", "message"]]
    if Path(sound).is_file():
        players += [["paplay", sound], ["pw-play", sound]]
    for argv in players:
        tool = shutil.which(argv[0])
        if tool:
            try:
                subprocess.Popen([tool, *argv[1:]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True, env=core.system_env())
                return
            except OSError:
                continue

    def run():
        from qtpy.QtWidgets import QApplication
        QApplication.beep()

    on_gui(run)


# ── X11 (libX11 through ctypes, a connection of our own) ─────────

class _ClientMessage(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("message_type", ctypes.c_ulong),
                ("format", ctypes.c_int), ("data", ctypes.c_long * 5)]


class _XEvent(ctypes.Union):
    _fields_ = [("client", _ClientMessage), ("pad", ctypes.c_long * 24)]   # sizeof(XEvent)


_ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_QUIET = _ERROR_HANDLER(lambda display, event: 0)


class X11:
    CLIENT_MESSAGE = 33
    SUBSTRUCTURE = (1 << 19) | (1 << 20)   # SubstructureNotifyMask | SubstructureRedirectMask
    ALL_DESKTOPS = 0xFFFFFFFF
    SHAPE_INPUT = 2

    def __init__(self) -> None:
        lib = ctypes.CDLL("libX11.so.6")
        lib.XOpenDisplay.restype = ctypes.c_void_p
        lib.XOpenDisplay.argtypes = (ctypes.c_char_p,)
        lib.XDefaultRootWindow.restype = ctypes.c_ulong
        lib.XDefaultRootWindow.argtypes = (ctypes.c_void_p,)
        lib.XDefaultScreen.argtypes = (ctypes.c_void_p,)
        lib.XInternAtom.restype = ctypes.c_ulong
        lib.XInternAtom.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int)
        lib.XGetSelectionOwner.restype = ctypes.c_ulong
        lib.XGetSelectionOwner.argtypes = (ctypes.c_void_p, ctypes.c_ulong)
        lib.XGetWindowProperty.argtypes = (
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_void_p))
        lib.XSendEvent.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_long, ctypes.POINTER(_XEvent))
        lib.XFree.argtypes = (ctypes.c_void_p,)
        lib.XFlush.argtypes = (ctypes.c_void_p,)
        lib.XSync.argtypes = (ctypes.c_void_p, ctypes.c_int)
        lib.XSetErrorHandler.argtypes = (_ERROR_HANDLER,)
        lib.XSetErrorHandler.restype = ctypes.c_void_p
        self.lib = lib
        try:
            ext = ctypes.CDLL("libXext.so.6")
            ext.XShapeCombineRectangles.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                                    ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int)
            ext.XShapeCombineMask.argtypes = (ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                              ctypes.c_ulong, ctypes.c_int)
            self.ext = ext
        except OSError:
            self.ext = None   # click_through then rests on Qt's flag alone
        self.dpy = lib.XOpenDisplay(None)
        if not self.dpy:
            raise OSError("no X display")
        # Xlib's default error handler ends the process (a window that closed meanwhile is a BadWindow).
        # Process-wide, and Xlib keeps the pointer: the callback object lives at module level
        lib.XSetErrorHandler(_QUIET)
        self.root = lib.XDefaultRootWindow(self.dpy)
        # One connection, used from the GUI thread, the daemon thread and action threads, with no
        # XInitThreads: every Xlib call is made holding this (re-entrant: atom() inside prop() / send())
        self.lock = threading.RLock()
        self.atoms: dict = {}

    def atom(self, name: str) -> int:
        with self.lock:
            if name not in self.atoms:
                self.atoms[name] = self.lib.XInternAtom(self.dpy, name.encode("ascii"), 0)
            return self.atoms[name]

    def prop(self, window: int, name: str):
        """A window property: a list of ints (format 32), or bytes (format 8); None when unset."""
        kind, fmt = ctypes.c_ulong(), ctypes.c_int()
        count, left = ctypes.c_ulong(), ctypes.c_ulong()
        data = ctypes.c_void_p()
        with self.lock:
            status = self.lib.XGetWindowProperty(self.dpy, window, self.atom(name), 0, 4096, 0, 0,   # AnyPropertyType
                                                 ctypes.byref(kind), ctypes.byref(fmt), ctypes.byref(count),
                                                 ctypes.byref(left), ctypes.byref(data))
            if status != 0 or not data.value:
                return None
            try:
                if fmt.value == 32:   # Xlib hands 32-bit items over as C longs
                    return list((ctypes.c_ulong * count.value).from_address(data.value))
                if fmt.value == 8:
                    return ctypes.string_at(data.value, count.value)
                return None
            finally:
                self.lib.XFree(data)

    def send(self, window: int, message: str, *values: int) -> None:
        """A client message to the root window: how EWMH asks the window manager for things."""
        event = _XEvent()
        event.client.type = self.CLIENT_MESSAGE
        event.client.send_event = 1
        event.client.window = window
        event.client.format = 32
        for i, value in enumerate(values[:5]):
            event.client.data[i] = value
        with self.lock:
            event.client.message_type = self.atom(message)
            self.lib.XSendEvent(self.dpy, self.root, 0, self.SUBSTRUCTURE, ctypes.byref(event))
            self.lib.XSync(self.dpy, 0)

    def compositing(self) -> bool:
        """Whether a compositing manager runs (the owner of _NET_WM_CM_S<screen>): only then is a
        translucent window see-through."""
        with self.lock:
            screen = self.lib.XDefaultScreen(self.dpy)
            return bool(self.lib.XGetSelectionOwner(self.dpy, self.atom(f"_NET_WM_CM_S{screen}")))

    def stick(self, window: int) -> None:
        add = 1   # _NET_WM_STATE_ADD
        self.send(window, "_NET_WM_STATE", add, self.atom("_NET_WM_STATE_STICKY"), 0, 1)
        self.send(window, "_NET_WM_STATE", add, self.atom("_NET_WM_STATE_SKIP_TASKBAR"),
                  self.atom("_NET_WM_STATE_SKIP_PAGER"), 1)
        self.send(window, "_NET_WM_DESKTOP", self.ALL_DESKTOPS, 1)

    def input_through(self, window: int, through: bool) -> None:
        """The window's input shape (the Shape extension, libXext): empty, so every click and move
        goes to whatever is underneath; or back to the whole window."""
        if self.ext is None:
            if through:
                raise OSError("no libXext")
            return   # nothing was ever set
        with self.lock:
            if through:
                self.ext.XShapeCombineRectangles(self.dpy, window, self.SHAPE_INPUT, 0, 0, None, 0, 0, 0)   # ShapeSet, no rectangles
            else:
                self.ext.XShapeCombineMask(self.dpy, window, self.SHAPE_INPUT, 0, 0, 0, 0)   # no mask: the default shape
            self.lib.XSync(self.dpy, 0)

    def windows_by_pid(self) -> dict:
        """pid -> the top-level windows it owns (_NET_CLIENT_LIST × _NET_WM_PID)."""
        found: dict = {}
        for window in self.prop(self.root, "_NET_CLIENT_LIST") or []:
            pid = self.prop(window, "_NET_WM_PID")
            if pid:
                found.setdefault(int(pid[0]), []).append(window)
        return found

    def title(self, window: int) -> str:
        raw = self.prop(window, "_NET_WM_NAME") or self.prop(window, "WM_NAME") or b""
        return raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else ""

    def active_pid(self) -> int | None:
        active = self.prop(self.root, "_NET_ACTIVE_WINDOW")
        if not active or not active[0]:
            return None
        pid = self.prop(active[0], "_NET_WM_PID")
        return int(pid[0]) if pid else None

    def activate(self, window: int) -> None:
        self.send(window, "_NET_ACTIVE_WINDOW", 2, 0, 0)   # 2: from a pager, which window managers let through


_x11 = None
_x11_error = None
_x11_lock = threading.Lock()


def x11() -> X11:
    """The shared connection; raises OSError where there is no X display (or no libX11). Tried once:
    a session without X does not get one later."""
    global _x11, _x11_error
    with _x11_lock:
        if _x11 is None and _x11_error is None:
            try:
                _x11 = X11()
            except OSError as e:
                _x11_error = str(e) or "no X11"
        if _x11 is None:
            raise OSError(_x11_error)
        return _x11


def compositing() -> bool:
    """True when translucent windows are see-through; False with no compositor (or no X at all we can ask)."""
    try:
        return x11().compositing()
    except OSError:
        return False


# ── a session's terminal ─────────────────────────────────────────

def ancestors(pid) -> list:
    """pid and its parents up to init, from /proc/<pid>/stat."""
    chain = []
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return chain
    while pid > 1 and pid not in chain and len(chain) < 64:
        chain.append(pid)
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
            pid = int(stat.rsplit(")", 1)[1].split()[1])   # after "(comm)": state, ppid
        except (OSError, ValueError, IndexError):
            break
    return chain


def _owner_window(x: dict):
    """The window the session's CLI runs in: the first process up its tree that owns a top-level
    window. Several (an IDE with a window per folder, a terminal server with all its windows): the one
    whose title names the session's folder, else the first."""
    display = x11()
    by_pid = display.windows_by_pid()
    for pid in ancestors(x.get("pid")):
        windows = by_pid.get(pid)
        if not windows:
            continue
        folder = Path(str(x.get("cwd") or "")).name
        if folder and len(windows) > 1:
            for window in windows:
                if folder in display.title(window):
                    return window
        return windows[0]
    return None


def jump(x: dict) -> str | None:
    """Bring the session's terminal / IDE window forward. None when asked, else why not (Chinese)."""
    try:
        window = _owner_window(x)
        if window is None:
            if x.get("tmux") or str(x.get("term") or "") == "tmux":   # the session's tmux (hook.py), not the app's
                return tr("会话在 tmux 里，MiqiPet 不知道是哪个终端窗口")
            if os.environ.get("WAYLAND_DISPLAY"):
                return tr("找不到这个会话的窗口（Wayland 原生窗口暂时带不到前面）")
            return tr("找不到这个会话所在的窗口")
        x11().activate(window)
    except OSError as e:
        return tr("没法把窗口带到前面：{0}", e)
    return None


def terminal_in_front(x: dict) -> bool:
    """Whether the active window belongs to the session's terminal (a process up the CLI's tree)."""
    try:
        front = x11().active_pid()
    except OSError:
        return False
    return front is not None and front in ancestors(x.get("pid"))
