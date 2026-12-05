#!/usr/bin/env -S uv run
# Dependencies are in pyproject.toml (uv.lock pins them): pyserial and bleak are the daemon's
# (plugin/scripts/daemon.py), run in this process by --daemon, so the list there must stay a superset of
# its header and a PyInstaller build of app.py has them.
"""MiqiPet (the desktop app): a desktop pet, its menu bar icon and its settings window.

    uv run app.py                 menu bar icon + pet (+ settings window on first run)
    uv run app.py --background    menu bar icon, pet as last time (what the login item runs)
    uv run app.py --settings      also open the settings window
    uv run app.py --daemon        be the daemon: runs the repository's daemon.py in this process
    uv run app.py --hook <args>   be one hook call: runs hook/plugin/scripts/hook.py <args> in this process

The pet runs the real firmware as WebAssembly (web/clawd.js) and is fed by the daemon:
this app subscribes to it ({"sub":"viewer"}) and gets a copy of every line the board gets. With
no daemon it starts one with MIQIPET_KEEP_RUNNING=1, which runs without a board.

The pet has its own style and ignores the board's cfg lines; the physical board (Buddy) is managed
from the settings window's device page (hardware.py), behind the server's "buddy" feature switch. The daemon and
the hooks are in hook/ (core.HOOK; in a frozen PyInstaller build, the snapshot bundled at
core.BASE/miqipet-plugin by tools/bundle_repo.py).

Frozen build (core.FROZEN): there is no uv and maybe no Python on the machine, so the daemon is
started as `<this executable> --daemon` (by spawn_viewer_daemon, and by hook.py through the
daemon_argv key this app writes into ~/.miqipet/config.json), the login item runs
`<this executable> --background`, and log() also appends to <config dir>/desktop.log.

Every style is built in: web/clawd.js carries all of the firmware's themes and the pet's style is
one of their ids. A frozen app offers the server's newer versions (updater.py): checked on a schedule, downloaded only when the user asks,
verified, then swapped in and relaunched.
"""

import argparse
import json
import os
import platform
import re
import runpy
import socket
import subprocess
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import core  # noqa: E402


def run_daemon_mode() -> None:
    """`--daemon`: this process becomes the daemon. The repository's plugin/scripts/daemon.py runs
    here as __main__ (its exit code is ours), so a frozen app, with no uv and no Python on PATH, can
    still start it; a checkout can too (uv run app.py --daemon). Nothing GUI is imported for this."""
    daemon = core.daemon_script()
    if daemon is None:
        sys.exit(core.HOOK_HINT)
    sys.argv = [str(daemon)]
    runpy.run_path(str(daemon), run_name="__main__")


def run_hook_mode(args: list) -> None:
    """`--hook <args...>`: one agent hook call, hook.py <args...> run here as __main__, so a frozen app
    with no uv and no Python on the machine (Windows) can be the command in the agents' hook configs.
    The agent waits on it: whatever happens (no hook folder, a crash, sys.exit), it ends with code 0
    and writes nothing to stdout but hook.py's own answer to a permission request (--ask)."""
    try:
        hook = core.HOOK / "plugin" / "scripts" / "hook.py" if core.HOOK else None
        if hook is None or not hook.is_file():
            return
        # A windowed build (console=False) may start with no sys.stdin / sys.stdout even when the agent
        # handed it pipes: open the descriptors themselves, or empty stand-ins
        if sys.stdin is None:
            try:
                sys.stdin = open(0, "r", encoding="utf-8", errors="replace", closefd=False)
            except OSError:
                sys.stdin = open(os.devnull, "r", encoding="utf-8")
        else:
            try:   # the agents send UTF-8; a pipe on Windows would otherwise be read as the ANSI code page
                sys.stdin.reconfigure(encoding="utf-8", errors="replace")
            except (AttributeError, ValueError, OSError):
                pass
        if sys.stdout is None:
            try:   # the pipe the agent reads the --ask answer from, when there is one
                sys.stdout = open(1, "w", encoding="utf-8", closefd=False)
            except OSError:
                sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
        sys.argv = [str(hook), *args]
        runpy.run_path(str(hook), run_name="__main__")
    except SystemExit:
        pass
    except BaseException:   # noqa: BLE001  the agent must never see a failure
        try:   # but leave the last one where desktop debugging and the smoke test can read it
            import traceback
            (core.config_path().parent / "hook-error.log").write_text(
                f"{' '.join(args)}\n{traceback.format_exc()}", encoding="utf-8")
        except Exception:   # noqa: BLE001
            pass
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except Exception:   # noqa: BLE001
            pass


if sys.argv[1:2] == ["--hook"]:
    run_hook_mode(sys.argv[2:])
    os._exit(0)   # not sys.exit: no atexit or thread joins left over from hook.py can change the code

if "--daemon" in sys.argv[1:]:
    run_daemon_mode()
    sys.exit(0)

LINUX = sys.platform.startswith("linux")
if LINUX:
    import desktop_linux  # noqa: E402  (no Qt at import)
    if sys.argv[1:2] == ["--probe-gl"]:   # asked by prepare_environment() of the real start: can Qt make an OpenGL context here
        try:
            code = desktop_linux.probe_gl()
        except BaseException:   # noqa: BLE001
            code = 5
        os._exit(code)
    desktop_linux.prepare_environment()   # pywebview's Qt backend, X11; before anything asks for the screens

import webview  # noqa: E402

import hardware  # noqa: E402
import server  # noqa: E402
import updater  # noqa: E402

import screens  # noqa: E402
from alerts import Alerts  # noqa: E402
from approvals import Approvals  # noqa: E402
from applog import DESKTOP_LOG, hook_exceptions, log  # noqa: E402
from control import APP_PORTFILE, ask_running_instance, serve_control  # noqa: E402
from daemon_link import follow_daemon  # noqa: E402
from login_item import ensure_launcher, login_enabled, migrate_login_item, set_login  # noqa: E402
from prefs import (DEFAULT_PREFS, LEVELS, PKG_THEME, PREFS_PATH, load_prefs, save_prefs,  # noqa: E402
                   write_daemon_argv, write_hook_exe)
from screens import (display_signature, list_displays, mac_screen_frame, on_main_thread,
                     resolve_deck_display, screen_at, screen_rects)  # noqa: E402
from webapi import DeckApi, PetApi, SettingsApi  # noqa: E402
from webserve import PREVIEWS, StaticHandler, build_allowlist  # noqa: E402

# app.py is the main program: the DesktopApp (windows, snapping, the pet's style, notifications, menu
# content, startup). The rest lives in its own module: applog (desktop.log), prefs (desktop.json and the
# plugin's config files), screens, control (single instance), webserve (the local HTTP server), alerts
# (sessions for the menu), daemon_link (the subscription), login_item, webapi (the two js_api).


# Transparent room around the pet's frame for its shadow: pet.css body padding. None on Windows: the
# "transparent" window is not see-through there (the Form's light grey shows around the frame), so the window is exactly the frame and pet.js drops the padding (html.win).
# Linux: only a compositing window manager makes the window see-through; without one (a bare X
# session) the pet gets the same flat frame (pet.html?flat)
FLAT = sys.platform == "win32" or (LINUX and not desktop_linux.compositing())
MARGIN = 0 if FLAT else 12
BORDER = 4             # pet.css .card border
SNAP_PX = 16           # a pet dropped this close to a screen edge sits flush against it
CLICK_SLOP_PX = 2      # a mouse-up with the pet moved at most this much is a click, not a drag
REFRESH_EVERY_S = 15     # sessions quiet for 30 minutes drop out of the icon's count
PET_QUEUE_MAX = 500
MAX_MENU_SESSIONS = 12   # the firmware shows 12
NOTIFY_AGAIN_S = 20    # the same session, the same state: one notification per this many seconds
STATE_TEXT = {"idle": "待命", "thinking": "思考中", "working": "干活中", "waiting": "等你批准", "done": "完成",
              "error": "出错了", "sleeping": "睡着了"}
GAZE_EVERY_S = 1 / 15      # how often the pet looks where the mouse is
GAZE_SECTOR = 0.414        # tan 22.5°: the mouse's direction in eight sectors, plus "on the pet" for straight ahead


def load_themes() -> list:
    try:
        manifest = json.loads((PREVIEWS / "manifest.json").read_text(encoding="utf-8"))
        return [{"id": t["id"], "key": t.get("key"), "name": t["name"], "tagline": t.get("tagline", ""), "min_fw": t.get("min_fw", 1),
                 "glow": t.get("glow"), "squad": t["scenes"]["squad"]} for t in manifest["themes"]]
    except (OSError, ValueError, KeyError) as e:
        log(f"cannot read the theme list: {e}")
        return [{"id": 1, "name": "经典", "tagline": "", "min_fw": 1, "glow": None, "squad": None}]


def gaze_direction(dx: float, dy: float, dead: float) -> tuple:
    """(-1|0|1, -1|0|1) for a mouse at (dx, dy) from the pet's centre (y down): eight sectors of
    45°, and (0, 0) within `dead` pixels, i.e. on the pet itself."""
    ax, ay = abs(dx), abs(dy)
    if ax * ax + ay * ay < dead * dead:
        return 0, 0
    gx = (1 if dx > 0 else -1) if ax >= ay * GAZE_SECTOR else 0
    gy = (1 if dy > 0 else -1) if ay >= ax * GAZE_SECTOR else 0
    return gx, gy



# ── The app ──────────────────────────────────────────────────────

class DesktopApp:
    def __init__(self, args) -> None:
        self.args = args
        self.prefs = load_prefs()
        log(f"starting MiqiPet {server.APP_VERSION} ({'app' if core.FROZEN else 'checkout'}), {sys.platform} {platform.release()}")
        if os.environ.get("MIQIPET_SOFTWARE_GL") == "1":
            log("no working OpenGL here: software rendering")
        hook_exceptions()   # uncaught exceptions into desktop.log
        self.themes = load_themes()
        self.pet_api = PetApi(self)
        self.deck_api = DeckApi(self)
        self.settings_api = SettingsApi(self)
        self.updater = updater.Updater(on_change=self.refresh_menu, log=log, quit=self.quit,
                                       auto=lambda: self.prefs["update_auto"])
        hardware.log_sink = log   # flashing lines into desktop.log
        theme = self.valid_theme(self.prefs["theme"]) or 1   # an old "pkg:<key>" becomes its built-in id
        if theme != self.prefs["theme"]:
            self.prefs["theme"] = theme
            save_prefs(self.prefs)
        self.alerts = Alerts(self.on_alert_change, self.on_urgent)
        self.approvals = Approvals(self)   # permission requests answered from the menu
        self.notifier = None           # notify.Notifier, after the tray exists (started)
        self.notified: dict = {}       # (session, level) -> monotonic time of the last notification
        self.daemon_connected = False
        self.daemon_socket = None
        self.control_port = 0
        self.pet = None
        self.deck = None               # secondary-display Command Deck window (created lazily on demand)
        self.deck_lock = threading.Lock()
        self.deck_is_ready = False
        self.deck_visible = False
        self.deck_preview = False      # temporary preview on primary display (never persisted)
        self.deck_display = None       # currently hosted display dict
        self.deck_rect = None          # (x, y, w, h) logical rect currently applied
        self.deck_use_work = True      # whether current placement uses work area vs full bounds
        self.deck_inset_top = 0        # top safe inset (px) when desktop-layer covers menu bar area
        self.deck_insets = {"top": 0, "right": 0, "bottom": 0, "left": 0}  # 4-sided safe insets (menu bar + Dock)
        self.deck_dismissed_sig = None   # non-primary display ids dismissed during deck_auto until replug
        self.deck_restore_fg = None      # Windows: foreground HWND to restore after initial deck show
        self._pet_hidden_for_preview = False   # hide overlapping primary floating pet while primary preview is on
        self.deck_queue: list = []
        self.deck_queue_lock = threading.Lock()
        self.last_displays: list = []
        self.last_display_sig = None
        self.screen_change_timer = None
        self.screen_change_lock = threading.Lock()
        self.settings = None
        self.settings_lock = threading.Lock()
        self.pet_is_ready = False
        self.gaze_sent = None      # the last direction sent to the page; None makes gaze_loop send again
        self.pet_queue: list = []
        self.queue_lock = threading.Lock()
        self.tray = None   # MacMenu or TrayMenu

    # ── windows ──

    def pet_size(self) -> int:
        return 240 * self.prefs["scale"] + 2 * (BORDER + MARGIN)

    def home_position(self) -> tuple:
        size = self.pet_size()
        rects = screen_rects(work=True, mac_work=self.prefs["snap_more"])   # above the Windows taskbar (and the Dock)
        if not rects:
            return 100, 100
        left, top, w, h = rects[0]
        return left + w - size - 12, top + h - size - 96

    def create_windows(self) -> None:
        size = self.pet_size()
        x, y = self.prefs["x"], self.prefs["y"]
        half = size // 2
        # A position on a monitor that is gone would open the pet off screen
        if x is None or y is None or screen_at(x + half, y + half) is None:
            x, y = self.home_position()
        # Where it is now, in memory (saved after the first drag): snap_pet tells a click from a drag by
        # comparing with this, and with None the first click on a fresh install counted as a drag
        self.prefs["x"], self.prefs["y"] = int(x), int(y)
        self.pet = webview.create_window(
            "MiqiPet", f"{self.base}/web/pet.html{'?flat' if FLAT else ''}", js_api=self.pet_api, width=size, height=size, x=x, y=y,
            # Linux: pywebview's easy_drag installs an application-wide event filter that segfaults under
            # PySide6 as soon as the loop starts; desktop_linux.apply_pet installs its own on the pet alone
            resizable=False, frameless=True, easy_drag=not LINUX, transparent=True, shadow=False,
            on_top=False, hidden=not self.prefs["show"], focus=False, background_color="#000000")
        screens.dpi_window = self.pet   # Windows: the screens in this window's logical pixels
        self.pet.events.closing += self.on_pet_closing
        self.pet.events.shown += self.style_pet_window

    def on_pet_closing(self):
        """The pet window only goes away with the app: closing it hides it."""
        if not self.quitting:
            self.set_pref("show", False)
            return False
        return True

    quitting = False

    def open_settings(self, page: str = "styles") -> None:
        """Shows the settings window, or makes it. Called from the menu's, the control port's and
        js_api threads at once sometimes (a second launch while the menu item is clicked): settings_lock
        makes sure only one window is made. The lock is not held while waiting on the GUI (show,
        evaluate_js), only around deciding and creating."""
        for _ in range(2):
            with self.settings_lock:
                window = self.settings
                if window is None:
                    width, height, min_w, min_h, sx, sy = self.settings_size()
                    window = self.settings = webview.create_window(
                        "MiqiPet 设置", f"{self.base}/web/settings.html#{page}", js_api=self.settings_api,
                        width=width, height=height, x=sx, y=sy, min_size=(min_w, min_h), background_color="#151121")
                    window.events.closed += lambda: self.on_settings_closed(window)
                    window.events.shown += self.style_settings_window
                    self.activate()
                    return
            try:
                window.show()
                window.evaluate_js(f"window.showPage && showPage({json.dumps(page)})")
                self.activate()
                return
            except Exception:   # noqa: BLE001  closed meanwhile: make a new one
                self.on_settings_closed(window)

    def on_settings_closed(self, window=None):
        with self.settings_lock:
            if window is None or self.settings is window:
                self.settings = None

    @staticmethod
    def settings_size() -> tuple:
        """1200×900 (minimum 1100×820), shrunk and centered inside the primary work area so small
        screens (1024×768, 1366×768) never clip the title bar close button or bottom controls."""
        width, height, min_w, min_h = 1200, 900, 1100, 820
        sx, sy = None, None
        rects = screen_rects(work=True)
        if rects:
            left, top, sw, sh = rects[0]
            width, height = min(width, max(600, sw - 40)), min(height, max(480, sh - 60))
            min_w, min_h = min(min_w, width), min(min_h, height)
            sx = int(left + max(0, (sw - width) // 2))
            sy = int(top + max(0, (sh - height) // 2))
        return width, height, min_w, min_h, sx, sy

    def style_settings_window(self) -> None:
        """macOS: a dark, transparent title bar in the page's own colour, so the arcade-style page
        is not topped by a light system bar. pywebview already painted the NSWindow with
        background_color; here the title bar is told to show it."""
        if self.settings is None:
            return
        if sys.platform == "win32":
            import desktop_win
            desktop_win.dark_title_bar(self.settings)   # pywebview only follows the system theme
            return
        if LINUX:
            desktop_linux.activate(self.settings)   # a second launch's window would open behind the others
            return
        if sys.platform != "darwin":
            return
        window = self.settings.native

        def style():
            from AppKit import NSAppearance
            try:
                window.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua"))
                window.setTitlebarAppearsTransparent_(True)
            except Exception as e:   # cosmetic only
                log(f"settings window style: {e}")
            if self.tray is not None and hasattr(self.tray, "ensure_delegate"):
                self.tray.ensure_delegate()

        from PyObjCTools import AppHelper
        AppHelper.callAfter(style)

    def style_pet_window(self) -> None:
        """macOS, once the pet's NSWindow exists: the window behaviour pywebview has no switch for.
        Fixed: on every Space (the default window belongs to the Space it opened on and vanishes when
        the user swipes to another), stays put in Mission Control, skipped by ⌘`, and clicking it does
        not activate MiqiPet (the app the user is typing in keeps the keyboard; _setPreventsActivation_
        is private, hence the try). Preferences: level, click_through, fullscreen (apply_pet_window).
        Windows: the same through desktop_win (user32); pywebview's transparent-window workaround shows
        the form on the page's first navigation whatever `hidden` said, so a pet meant to be hidden is
        hidden again here."""
        if self.pet is None:
            return
        if sys.platform == "win32":
            import desktop_win
            # pywebview sizes the Form while it still has a title bar and borders, then makes it
            # frameless: Windows keeps the client area, so the window ends up smaller than asked
            # (256 × 233 for 264 × 264 on the CI runner) and the page is cut off on the right and at
            # the bottom (only a cream block shows: the idle creature, cut at the eyes)
            size = self.pet_size()
            try:
                self.pet.resize(size, size)
            except Exception as e:   # noqa: BLE001
                log(f"pet window size: {e}")
            desktop_win.apply_pet(self.pet, self.prefs)
            if not self.prefs["show"]:
                desktop_win.show_pet(self.pet, False)
            return
        if LINUX:
            desktop_linux.apply_pet(self.pet, self.prefs)
            return
        if sys.platform != "darwin":
            return
        window = self.pet.native

        def style():
            try:
                window._setPreventsActivation_(True)
            except Exception as e:
                log(f"pet window: no _setPreventsActivation_: {e}")
            self._apply_pet_window(window)

        from PyObjCTools import AppHelper
        AppHelper.callAfter(style)

    def apply_pet_window(self) -> None:
        """Re-apply the window preferences to the live pet (level, click_through, fullscreen)."""
        if self.pet is None or self.pet.native is None:
            return
        if sys.platform == "win32":
            import desktop_win
            desktop_win.apply_pet(self.pet, self.prefs)
            return
        if LINUX:
            desktop_linux.apply_pet(self.pet, self.prefs)
            return
        if sys.platform != "darwin":
            return
        from PyObjCTools import AppHelper
        AppHelper.callAfter(self._apply_pet_window, self.pet.native)

    def _apply_pet_window(self, window) -> None:
        """Main thread. level "top": NSFloatingWindowLevel, above every ordinary window but under the
        menu bar and system panels (pywebview's on_top uses NSStatusWindowLevel, the menu bar's own
        level, which also covers the menu bar). "normal": an ordinary window. "desktop": one above the
        wallpaper, under the desktop icons and every window. click_through: clicks fall through to
        whatever is under the pet (no dragging or right-click then; the menu bar menu has it all).
        fullscreen: the pet also shows over another app's full-screen Space."""
        from AppKit import (NSFloatingWindowLevel, NSNormalWindowLevel, NSWindowCollectionBehaviorCanJoinAllSpaces,
                            NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowCollectionBehaviorIgnoresCycle,
                            NSWindowCollectionBehaviorStationary)
        try:
            level = self.prefs["level"]
            if level == "desktop":
                from Quartz import CGWindowLevelForKey, kCGDesktopWindowLevelKey
                window.setLevel_(CGWindowLevelForKey(kCGDesktopWindowLevelKey) + 1)
            else:
                window.setLevel_(NSFloatingWindowLevel if level == "top" else NSNormalWindowLevel)
            behaviour = (NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary
                         | NSWindowCollectionBehaviorIgnoresCycle)
            if self.prefs["fullscreen"]:
                behaviour |= NSWindowCollectionBehaviorFullScreenAuxiliary
            window.setCollectionBehavior_(behaviour)
            window.setIgnoresMouseEvents_(self.prefs["click_through"])
            # The pet is never the key window (it must not take the keyboard), and AppKit only
            # delivers mouse-moved events to non-key windows that ask: the hover banner needs them
            window.setAcceptsMouseMovedEvents_(True)
            f = window.frame()
            log(f"pet window: level {window.level()} visible {window.isVisible()} key {window.isKeyWindow()} "
                f"frame ({f.origin.x:.0f}, {f.origin.y:.0f}, {f.size.width:.0f}x{f.size.height:.0f}) "
                f"screen {window.screen() is not None} mouseMoved {window.acceptsMouseMovedEvents()}")
        except Exception as e:
            log(f"pet window: {e}")

    def show_pet(self, show: bool) -> None:
        """pywebview's show() activates the app (and takes the keyboard from the one in use); on macOS
        the pet is just ordered in front, with no activation."""
        if self.pet is None:
            return
        if sys.platform == "darwin" and self.pet.native is not None:
            from PyObjCTools import AppHelper
            window = self.pet.native
            if show:
                AppHelper.callAfter(window.orderFrontRegardless)
            else:
                AppHelper.callAfter(window.orderOut_, None)
        elif sys.platform == "win32" and self.pet.native is not None:
            import desktop_win
            if desktop_win.show_pet(self.pet, show):   # SW_SHOWNOACTIVATE: pywebview's show() activates
                if show:
                    desktop_win.apply_pet(self.pet, self.prefs)   # z-order again, it may have been reset
            else:
                (self.pet.show if show else self.pet.hide)()
        elif LINUX and self.pet.native is not None:
            desktop_linux.show_pet(self.pet, show)   # every workspace again: a shown window is a new one to the window manager
        else:
            (self.pet.show if show else self.pet.hide)()

    def activate(self) -> None:
        if sys.platform == "darwin":
            try:
                from AppKit import NSApp
                from PyObjCTools import AppHelper
                AppHelper.callAfter(NSApp.activateIgnoringOtherApps_, True)
            except Exception:
                pass
        elif LINUX and self.settings is not None:
            desktop_linux.activate(self.settings)

    # ── secondary-display Command Deck ──

    @staticmethod
    def _secondary_sig(displays: list) -> tuple:
        return tuple(d["id"] for d in displays if not d.get("primary"))

    def _effective_deck_level(self) -> str:
        return "top" if self.deck_preview else self.prefs["deck_level"]

    def _deck_placement(self, display: dict) -> tuple[list, bool, dict]:
        """(rect [x, y, w, h], use_work, insets {top,right,bottom,left}) for hosting the deck on `display`.
        Safety rule: the primary display never covers the system menu bar or Dock (even in immersive
        top mode), so the user can always reach them. Only secondary + top + immersive fills full
        physical bounds edge-to-edge (above menu bar & Dock via NSMainMenuWindowLevel + 1); every
        other mode (normal, top, desktop, preview) uses the OS work area (`visibleFrame` on macOS)
        directly: macOS WindowServer clamps desktop-layer windows below the menu bar anyway, so
        passing full bounds + CSS inset_top caused a double top gap and bottom clipping."""
        level = self._effective_deck_level()
        immersive = bool(self.prefs["deck_immersive"])
        is_primary = bool(display.get("primary"))
        zero = {"top": 0, "right": 0, "bottom": 0, "left": 0}
        if level == "top" and immersive and not is_primary:
            return display["bounds"], False, zero
        return display["work"], True, zero

    def desired_deck_display(self, displays: list) -> tuple[dict | None, str]:
        """Resolve which display (if any) should show the Command Deck right now, and why:
        ('preview' | 'show' | 'waiting_screen' | 'auto' | 'auto_dismissed' | 'auto_idle' | 'off')."""
        if self.deck_preview:
            primary = resolve_deck_display(displays, "primary")
            return (primary, "preview") if primary else (None, "off")
        target_pref = self.prefs["deck_screen"]
        if self.prefs["deck_show"]:
            found = resolve_deck_display(displays, target_pref, allow_primary_fallback=False)
            return (found, "show") if found else (None, "waiting_screen")
        if self.prefs["deck_auto"]:
            sec_sig = self._secondary_sig(displays)
            if not sec_sig:
                return None, "auto_idle"
            if self.deck_dismissed_sig == sec_sig:
                return None, "auto_dismissed"
            auto_target = "secondary" if target_pref == "primary" else target_pref
            found = resolve_deck_display(displays, auto_target, allow_primary_fallback=False)
            if found is None and auto_target != "secondary":
                found = resolve_deck_display(displays, "secondary", allow_primary_fallback=False)
            return (found, "auto") if found else (None, "auto_idle")
        return None, "off"

    def displays_state(self) -> dict:
        """Current displays and deck status, for the settings window."""
        displays = list_displays()
        self.last_displays = displays
        self.last_display_sig = display_signature(displays)
        target, reason = self.desired_deck_display(displays)
        return {
            "displays": displays,
            "active": self.deck_visible,
            "preview": self.deck_preview,
            "reason": reason,
            "target_id": target["id"] if target else None,
            "target_name": target["name"] if target else None,
            "has_secondary": any(not d.get("primary") for d in displays),
        }

    def set_deck_preview(self, on: bool) -> dict:
        self.deck_preview = bool(on)
        if not self.deck_preview:
            self.deck_dismissed_sig = None
        self.sync_deck()
        return {"ok": True, "deck": self.displays_state()}

    def dismiss_deck(self) -> None:
        """User clicked hide / pressed Esc on the Command Deck: cleanly hide without fighting deck_auto."""
        if self.deck_preview:
            self.deck_preview = False
            self.sync_deck()
            return
        if self.prefs["deck_show"]:
            self.set_pref("deck_show", False)
            return
        if self.prefs["deck_auto"]:
            displays = list_displays()
            self.deck_dismissed_sig = self._secondary_sig(displays)
            self.sync_deck()

    def cycle_deck_screen(self) -> dict:
        """Quick button on the deck: switch target display to the next connected screen."""
        displays = list_displays()
        if len(displays) < 2:
            return {"ok": False, "explain": "当前只有一块屏幕"}
        cur_id = self.deck_display["id"] if self.deck_display else None
        idx = next((i for i, d in enumerate(displays) if d["id"] == cur_id), -1)
        nxt = displays[(idx + 1) % len(displays)]
        self.deck_preview = False
        self.set_pref("deck_screen", nxt["id"])
        if not self.prefs["deck_show"]:
            self.set_pref("deck_show", True)
        return {"ok": True, "name": nxt["name"]}

    def cycle_deck_level(self) -> dict:
        order = ("normal", "desktop", "top")
        cur = self.prefs["deck_level"]
        nxt = order[(order.index(cur) + 1) % len(order)] if cur in order else "normal"
        self.set_pref("deck_level", nxt)
        return {"ok": True, "level": nxt}

    def on_screens_changed(self) -> None:
        """Debounced entry point for OS display hotplug / arrangement / resolution changes."""
        with self.screen_change_lock:
            if self.screen_change_timer is not None:
                self.screen_change_timer.cancel()
            t = threading.Timer(0.35, self._handle_screens_changed)
            t.daemon = True
            self.screen_change_timer = t
            t.start()

    def _deck_off_active_space(self) -> bool:
        """macOS: True when the deck window is visible on a Space other than the currently active
        Space (e.g. while the user is in a native full-screen app Space, where NSScreen.visibleFrame()
        temporarily expands because the menu bar and Dock are hidden)."""
        if sys.platform != "darwin" or not self.deck_visible:
            return False
        with self.deck_lock:
            window = getattr(self.deck, "native", None) if self.deck is not None else None
        if window is None:
            return False
        try:
            return not bool(on_main_thread(window.isOnActiveSpace, timeout=0.5, default=True))
        except Exception:   # noqa: BLE001
            return False

    def _handle_screens_changed(self) -> None:
        displays = list_displays()
        sig = display_signature(displays)
        if sig == self.last_display_sig:
            return
        if sys.platform == "darwin" and self.last_displays:
            prev_topo = tuple((d["id"], tuple(d["bounds"])) for d in self.last_displays)
            new_topo = tuple((d["id"], tuple(d["bounds"])) for d in displays)
            if new_topo == prev_topo and self._deck_off_active_space():
                return
        prev_sec = self._secondary_sig(self.last_displays)
        new_sec = self._secondary_sig(displays)
        log(f"displays changed: {len(displays)} screen(s) {[d['name'] for d in displays]}")
        self.last_displays = displays
        self.last_display_sig = sig
        if new_sec != prev_sec:
            # A secondary display was attached or detached: allow deck_auto to react fresh
            self.deck_dismissed_sig = None
        self.sync_deck(displays)

    def sync_deck(self, displays: list | None = None) -> None:
        """Single source of truth for creating, placing, showing, or hiding the Command Deck."""
        if self.quitting:
            return
        if displays is None:
            displays = list_displays()
            self.last_displays = displays
            self.last_display_sig = display_signature(displays)
        target, reason = self.desired_deck_display(displays)
        restore_pet = False
        hide_pet = False
        with self.deck_lock:
            if target is None:
                was_visible = self.deck_visible
                self.deck_visible = False
                self.deck_display = None
                self.deck_rect = None
                deck = self.deck
                if deck is not None and was_visible:
                    self._show_deck_window(deck, False)
                if self._pet_hidden_for_preview:
                    self._pet_hidden_for_preview = False
                    restore_pet = bool(self.prefs.get("show"))
                self.refresh_menu()
            else:
                if self.deck_preview:
                    if self.prefs.get("show") and not self._pet_hidden_for_preview:
                        self._pet_hidden_for_preview = True
                        hide_pet = True
                elif self._pet_hidden_for_preview:
                    self._pet_hidden_for_preview = False
                    restore_pet = bool(self.prefs.get("show"))
                rect, use_work, insets = self._deck_placement(target)
                self.deck_display = target
                self.deck_rect = list(rect)
                self.deck_use_work = use_work
                self.deck_insets = dict(insets)
                self.deck_inset_top = insets["top"]
                if self.deck is None:
                    x, y, w, h = rect
                    log(f"creating deck window on {target['name']} ({target['id']}) rect={rect} reason={reason}")
                    if sys.platform == "win32":
                        import desktop_win
                        self.deck_restore_fg = desktop_win.foreground_hwnd()
                    self.deck_visible = True
                    self.deck = webview.create_window(
                        "MiqiPet 副屏看板", f"{self.base}/web/deck.html", js_api=self.deck_api,
                        width=max(320, int(w)), height=max(240, int(h)), x=int(x), y=int(y),
                        resizable=False, frameless=True, easy_drag=False, transparent=False, shadow=False,
                        on_top=False, hidden=False, focus=False, background_color="#151121")
                    self.deck.events.closing += self.on_deck_closing
                    self.deck.events.shown += self.style_deck_window
                    self.refresh_menu()
                    target = None   # meta pushes when deck_ready fires
                else:
                    deck = self.deck
                    was_visible = self.deck_visible
                    self.deck_visible = True
                    self._apply_deck_window(deck, target, rect, use_work)
                    if not was_visible:
                        self._show_deck_window(deck, True)
        if hide_pet:
            self.show_pet(False)
        elif restore_pet:
            self.show_pet(True)
        if target is not None:
            self.push_deck_meta()
            self.refresh_menu()

    def on_deck_closing(self):
        if not self.quitting:
            threading.Thread(target=self.dismiss_deck, daemon=True).start()
            return False
        return True

    def style_deck_window(self) -> None:
        with self.deck_lock:
            deck = self.deck
            target = self.deck_display
            rect = self.deck_rect
            use_work = self.deck_use_work
            visible = self.deck_visible
            restore_fg = self.deck_restore_fg
            self.deck_restore_fg = None
        if deck is None or target is None or rect is None:
            return
        self._apply_deck_window(deck, target, rect, use_work, restore_fg=restore_fg)
        if not visible:
            self._show_deck_window(deck, False)

    def _apply_deck_window(self, deck, target: dict, rect: list, use_work: bool,
                           restore_fg: int | None = None) -> None:
        # Temporary primary preview floats above the settings window (never covers menu bar/taskbar
        # because use_work=True and is_primary=True), while real secondary displays honor deck_level.
        level = self._effective_deck_level()
        immersive = bool(self.prefs["deck_immersive"])
        is_primary = bool(target.get("primary"))
        if sys.platform == "win32":
            import desktop_win
            desktop_win.apply_deck(deck, level, target["id"], use_work=use_work, restore_fg=restore_fg)
            return
        if LINUX:
            desktop_linux.apply_deck(deck, level, rect)
            return
        if sys.platform != "darwin":
            x, y, w, h = rect
            try:
                deck.move(int(x), int(y))
                deck.resize(int(w), int(h))
            except Exception as e:   # noqa: BLE001
                log(f"deck geometry: {e}")
            return
        window = getattr(deck, "native", None)
        if window is None:
            return
        cocoa_frame = mac_screen_frame(target["id"], use_work=use_work)

        def style():
            from AppKit import (NSFloatingWindowLevel, NSMainMenuWindowLevel, NSNormalWindowLevel, NSScreen,
                                NSWindowCollectionBehaviorCanJoinAllSpaces,
                                NSWindowCollectionBehaviorFullScreenAuxiliary,
                                NSWindowCollectionBehaviorIgnoresCycle,
                                NSWindowCollectionBehaviorStationary)
            from Foundation import NSMakeRect
            try:
                window._setPreventsActivation_(True)
            except Exception as e:   # noqa: BLE001
                log(f"deck window: no _setPreventsActivation_: {e}")
            try:
                if window.hasShadow():
                    window.setHasShadow_(False)
                if window.isMovable():
                    window.setMovable_(False)
                if level == "desktop":
                    from Quartz import CGWindowLevelForKey, kCGDesktopWindowLevelKey
                    target_level = CGWindowLevelForKey(kCGDesktopWindowLevelKey) + 1
                elif level == "top":
                    if immersive and not is_primary:
                        target_level = NSMainMenuWindowLevel + 1
                    else:
                        target_level = NSFloatingWindowLevel
                else:
                    target_level = NSNormalWindowLevel
                changed = False
                if window.level() != target_level:
                    window.setLevel_(target_level)
                    changed = True
                # Keep the deck bound to its own desktop Space on the primary display (and on secondary
                # displays when macOS gives each display separate Spaces, unless pinned top over
                # full-screen apps). With CanJoinAllSpaces alone (no FullScreenAuxiliary), WindowServer
                # detaches the window while in a full-screen Space and only re-attaches it AFTER the
                # swipe-back animation finishes, exposing the bare desktop first.
                separate_spaces = True
                try:
                    separate_spaces = bool(NSScreen.screensHaveSeparateSpaces())
                except Exception:   # noqa: BLE001
                    pass
                behaviour = NSWindowCollectionBehaviorStationary | NSWindowCollectionBehaviorIgnoresCycle
                if not is_primary and (level == "top" or not separate_spaces):
                    behaviour |= NSWindowCollectionBehaviorCanJoinAllSpaces
                if level == "top" and not is_primary:
                    behaviour |= NSWindowCollectionBehaviorFullScreenAuxiliary
                if int(window.collectionBehavior()) != int(behaviour):
                    window.setCollectionBehavior_(behaviour)
                    changed = True
                if cocoa_frame is not None:
                    cx, cy, cw, ch = cocoa_frame
                    cur = window.frame()
                    if (abs(cur.origin.x - cx) >= 0.5 or abs(cur.origin.y - cy) >= 0.5
                            or abs(cur.size.width - cw) >= 0.5 or abs(cur.size.height - ch) >= 0.5):
                        window.setFrame_display_(NSMakeRect(cx, cy, cw, ch), True)
                        changed = True
                if changed:
                    f = window.frame()
                    log(f"deck window: level {window.level()} behaviour {int(window.collectionBehavior())} "
                        f"primary {is_primary} sepSpaces {separate_spaces} "
                        f"frame ({f.origin.x:.0f}, {f.origin.y:.0f}, {f.size.width:.0f}x{f.size.height:.0f})")
            except Exception as e:   # noqa: BLE001
                log(f"deck window: {e}")
            if self.tray is not None and hasattr(self.tray, "ensure_delegate"):
                self.tray.ensure_delegate()

        from PyObjCTools import AppHelper
        AppHelper.callAfter(style)

    def _show_deck_window(self, deck, show: bool) -> None:
        if self.deck_is_ready:
            try:
                deck.run_js(f"window.clawdDeck && clawdDeck.setPaused({json.dumps(not show)})")
            except Exception as e:   # noqa: BLE001
                log(f"deck pause: {e}")
        if sys.platform == "darwin" and getattr(deck, "native", None) is not None:
            from PyObjCTools import AppHelper
            window = deck.native
            if show:
                if self._effective_deck_level() == "desktop":
                    AppHelper.callAfter(window.orderBack_, None)
                else:
                    AppHelper.callAfter(window.orderFrontRegardless)
            else:
                AppHelper.callAfter(window.orderOut_, None)
        elif sys.platform == "win32" and getattr(deck, "native", None) is not None:
            import desktop_win
            if not desktop_win.show_pet(deck, show):
                (deck.show if show else deck.hide)()
        elif LINUX and getattr(deck, "native", None) is not None:
            desktop_linux.show_pet(deck, show)
        else:
            (deck.show if show else deck.hide)()

    def _style_payload(self, flash_key: str = "flash") -> dict:
        """The style mode payload for the pet (flash) or the Command Deck (deck_flash): a built-in theme id."""
        return {"flash": self.prefs[flash_key], "theme": self.prefs["theme"],
                "theme_name": self._theme_display_name(self.prefs["theme"])}

    def _theme_display_name(self, theme) -> str:
        for t in self.themes:
            if t["id"] == theme:
                return t["name"]
        return "经典"

    def deck_mode(self) -> str:
        return f"window.clawdDeck && clawdDeck.setMode({json.dumps(self._style_payload('deck_flash'), ensure_ascii=False)})"

    def push_deck_mode(self) -> None:
        if self.deck is not None and self.deck_is_ready:
            try:
                self.deck.run_js(self.deck_mode())
            except Exception as e:   # noqa: BLE001
                log(f"deck mode: {e}")

    def push_deck_meta(self) -> None:
        if self.deck is None or not self.deck_is_ready:
            return
        d = self.deck_display
        payload = {
            "daemon": self.daemon_connected,
            "preview": self.deck_preview,
            "level": self.prefs["deck_level"],
            "inset_top": self.deck_inset_top,
            "insets": dict(self.deck_insets),
            "multi_screen": len(self.last_displays) > 1,
            "display": {"id": d["id"], "name": d["name"], "primary": d["primary"],
                        "bounds": d["bounds"], "orientation": d["orientation"]} if d else None,
        }
        try:
            self.deck.run_js(f"window.clawdDeck && clawdDeck.setMeta({json.dumps(payload, ensure_ascii=False)})")
        except Exception as e:   # noqa: BLE001
            log(f"deck meta: {e}")

    def push_deck_daemon(self) -> None:
        self.push_deck_meta()

    def deck_ready(self) -> None:
        deck = self.deck
        if deck is None:
            return
        with self.deck_queue_lock:
            self.deck_is_ready = True
            queued, self.deck_queue = self.deck_queue, []
        self.push_deck_mode()
        self.push_deck_meta()
        self.push_approvals()
        snap = self.alerts.snapshot()
        try:
            deck.run_js(f"window.clawdDeck && clawdDeck.hydrate({json.dumps(snap, ensure_ascii=False)})")
            for line in queued:
                deck.run_js(f"window.clawdDeck && clawdDeck.feed({json.dumps(line, ensure_ascii=False)})")
            if not self.deck_visible:
                deck.run_js("window.clawdDeck && clawdDeck.setPaused(true)")
        except Exception as e:   # noqa: BLE001
            log(f"deck ready: {e}")
        self.style_deck_window()

    def to_deck(self, line: str) -> None:
        if self.deck is None:
            return
        with self.deck_queue_lock:
            if not self.deck_is_ready:
                self.deck_queue = (self.deck_queue + [line])[-PET_QUEUE_MAX:]
                return
        try:
            self.deck.run_js(f"window.clawdDeck && clawdDeck.feed({json.dumps(line, ensure_ascii=False)})")
        except Exception as e:   # noqa: BLE001
            log(f"deck: {e}")

    def deck_toast(self, text: str) -> None:
        if self.deck is not None and self.deck_is_ready:
            try:
                self.deck.run_js(f"window.clawdDeck && clawdDeck.toast({json.dumps(text, ensure_ascii=False)})")
            except Exception as e:   # noqa: BLE001
                log(f"deck toast: {e}")

    # ── pet ──

    def pet_mode(self) -> str:
        """clawd.setMode({flash, theme, theme_name})."""
        return f"clawd.setMode({json.dumps(self._style_payload('flash'))})"

    def pet_ready(self) -> None:
        self.pet.run_js(f"clawd.setScale({self.prefs['scale']});" + self.pet_mode())
        self.gaze_sent = None   # a (re)loaded page looks straight ahead until told otherwise
        with self.queue_lock:
            reloaded = self.pet_is_ready
            self.pet_is_ready = True
            queued, self.pet_queue = self.pet_queue, []
        if reloaded:
            # The page started over with no sessions: subscribe again, the daemon replays them
            sock = self.daemon_socket
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
        for line in queued:
            self.pet.run_js(f"clawd.feed({json.dumps(line, ensure_ascii=False)})")
        self.push_approvals()

    def to_pet(self, line: str) -> None:
        with self.queue_lock:
            if not self.pet_is_ready:
                self.pet_queue = (self.pet_queue + [line])[-PET_QUEUE_MAX:]
                return
        try:
            self.pet.run_js(f"clawd.feed({json.dumps(line, ensure_ascii=False)})")
        except Exception as e:
            log(f"pet: {e}")

    def snap_pet(self) -> None:
        """After a drag: flush against an edge of the screen it was dropped on, when close to one.
        Any screen, not only the main one: snapping to the main screen's edges pulled a pet dropped
        on a second monitor back. A mouse-up that moved nothing is a click: the page says which
        session's creature it was on (clawd.takeClick(), asked here so PetApi stays as it is), and
        the app brings that session's terminal forward."""
        if self.pet is None:
            return
        try:
            x, y = self.pet.x, self.pet.y
        except AttributeError:
            return
        if x is None or y is None:
            return
        px, py = self.prefs["x"], self.prefs["y"]
        # A pixel or two either way is still a click: pywebview rounds logical ↔ physical on Windows
        if px is not None and py is not None and abs(x - px) <= CLICK_SLOP_PX and abs(y - py) <= CLICK_SLOP_PX:
            self.pet_clicked()
            return
        log(f"pet moved to ({x}, {y}) from ({self.prefs['x']}, {self.prefs['y']})")
        size = self.pet_size()
        more = self.prefs["snap_more"]   # off (the default): left, right and bottom of the whole screen, as before
        # Windows: the taskbar's edge, not the screen's; macOS with snap_more: the Dock's and the menu bar's
        screen = screen_at(x + size / 2, y + size / 2, work=True, mac_work=more)
        nx, ny = x, y
        if screen is not None:
            left, top, w, h = screen
            card_left, card_right = x + MARGIN, x + size - MARGIN
            card_top, card_bottom = y + MARGIN, y + size - MARGIN
            if card_left - left < SNAP_PX:
                nx = left - MARGIN
            elif left + w - card_right < SNAP_PX:
                nx = left + w - size + MARGIN
            if top + h - card_bottom < SNAP_PX:
                ny = top + h - size + MARGIN
            elif more and card_top - top < SNAP_PX:
                ny = top - MARGIN
            if (nx, ny) != (x, y):
                self.pet.move(nx, ny)
        self.prefs["x"], self.prefs["y"] = int(nx), int(ny)
        save_prefs(self.prefs)

    def pet_clicked(self) -> None:
        try:
            click = self.pet.evaluate_js("window.clawd && clawd.takeClick ? clawd.takeClick() : null")
        except Exception as e:   # noqa: BLE001
            log(f"pet click: {e}")
            return
        if isinstance(click, dict) and isinstance(click.get("approve"), dict):
            ask = click["approve"]   # a button of the pet's approval bar
            log(f"pet click: approval {ask.get('id')} {ask.get('choice')}")
            if ask.get("choice") in ("allow", "deny"):
                self.approvals.decide(str(ask.get("id") or ""), ask["choice"])
            return
        log(f"pet click: {click}")
        if isinstance(click, dict) and click.get("id"):
            self.jump_to(str(click["id"]), click.get("x"), source="pet")

    # ── jumping to a session's terminal, notifications ──

    def jump_to(self, sid: str, x: dict | None = None, source: str = "menu") -> str | None:
        """Bring the terminal / IDE of session sid forward (jump.py). Returns None, or why not."""
        s = self.alerts.get(sid)
        x = x if isinstance(x, dict) else (s or {}).get("x")
        self.acknowledge(s)
        import jump
        already = self.terminal_in_front(x)   # nothing will visibly change: say so on the pet
        hints = [str(s.get(k)) for k in ("title", "name") if s and s.get(k)]   # what its window title may show
        why = jump.jump(x, hints, precise=self.prefs["precise_jump"])
        note = isinstance(why, jump.Note)   # the app came forward, not the exact window (no 辅助功能 permission)
        if note:
            log(f"jump to {sid}: {why}")
            if source == "pet":
                self.pet_toast(why)
            elif source == "deck":
                self.deck_toast(why)
        elif why:
            log(f"jump to {sid}: {why}")
            if source == "pet":
                self.pet_toast(why)
            elif source == "deck":
                self.deck_toast(why)
            elif self.notifier is not None and self.prefs["notify"]:
                self.notifier.show("MiqiPet", why, sid)
        elif already and source == "pet":
            self.pet_toast(f"{jump.describe(x) or '它'} 已经在最前面了")
        elif already and source == "deck":
            self.deck_toast(f"{jump.describe(x) or '它'} 已经在最前面了")
        return why

    def acknowledge(self, s: dict | None) -> None:
        """The user clicked a session that failed: they have seen it. An agent that stops on an error
        sends nothing after it, so the alert would otherwise blink until the session expires (30
        minutes). The same state again, marked quiet: the creature keeps its error look, the frame,
        the pager and the menu bar icon stop alerting. Through the daemon, so a board hears it too,
        and with the session's labels, since this becomes the line a new subscriber is replayed."""
        if not s or s.get("own") != "error" or s.get("quiet"):
            return
        line = {"session": s["id"], "state": "error", "quiet": True}
        for key in ("name", "title", "src", "x"):
            if s.get(key):
                line[key] = s[key]
        import hardware
        if not hardware.send_line(line):
            log(f"acknowledge {s['id']}: no daemon")

    def pet_toast(self, text: str) -> None:
        """A line on the pet's banner for a moment (clawd.toast), for what a click did or could not do."""
        if self.pet is not None:
            try:
                self.pet.run_js(f"clawd.toast({json.dumps(text, ensure_ascii=False)})")
            except Exception as e:   # noqa: BLE001
                log(f"pet toast: {e}")

    def on_urgent(self, sid: str, level: str) -> None:
        """A session just started waiting for the user, or failed: notify (and sound), unless its own
        terminal is the frontmost app (the user is looking at it) or the same thing was said a moment
        ago. Runs on the daemon thread."""
        p = self.prefs
        if not (p["notify"] or p["sound"]):
            return
        s = self.alerts.get(sid)
        if s is None:
            return
        now = time.monotonic()
        if now - self.notified.get((sid, level), -1e9) < NOTIFY_AGAIN_S:
            return
        self.notified[(sid, level)] = now
        if self.terminal_in_front(s.get("x")):
            return
        if p["sound"] and self.notifier is not None:
            self.notifier.sound()
        if p["notify"] and self.notifier is not None:
            who = {"CC": "Claude Code", "CX": "Codex", "OC": "OpenCode", "PI": "Pi", "DS": "DeepSeek", "WB": "WorkBuddy",
                   "CU": "Cursor", "QD": "Qoder", "AG": "Antigravity"}.get(s.get("src") or "", s.get("src") or "")
            title = f"{who} 等你批准" if level == "waiting" else f"{who} 出错了"
            if s["own"] != "waiting" and level == "waiting":
                title = f"{who} 的子代理等你批准"
            body = self.alerts.label(s)
            folder = re.split(r"[\\/]", str((s.get("x") or {}).get("cwd") or "").rstrip("/\\"))[-1]   # Windows paths too
            if folder and not folder.startswith(body):   # name is the folder cut to 16 characters
                body += f" · {folder}"
            self.notifier.show(title.strip(), body + "（点一下回到它）" if sys.platform == "darwin" and core.FROZEN else body, sid)
            log(f"notified: {title.strip()} / {body}")

    @staticmethod
    def terminal_in_front(x) -> bool:
        """Whether the session's terminal / IDE is the frontmost app. Called from the daemon thread and
        js_api threads; NSWorkspace is asked on the main thread (on_main_thread)."""
        if LINUX and isinstance(x, dict):
            return desktop_linux.terminal_in_front(x)
        if sys.platform != "darwin" or not isinstance(x, dict) or "." not in str(x.get("term") or ""):
            return False

        def front_id():
            from AppKit import NSWorkspace
            front = NSWorkspace.sharedWorkspace().frontmostApplication()
            return front.bundleIdentifier() if front is not None else None

        try:
            if on_main_thread(front_id) != x["term"]:
                return False
        except Exception:   # noqa: BLE001
            return False
        if x.get("hc"):   # Herdr in front: is it showing this session's pane, or another tab's?
            import jump
            return jump.herdr_focused(str(x["hc"])) is not False
        return True

    def move_pet_home(self) -> None:
        x, y = self.home_position()
        self.prefs["x"], self.prefs["y"] = x, y
        save_prefs(self.prefs)
        if self.pet is not None:
            self.pet.move(x, y)

    def set_pref(self, key: str, value):
        if key not in DEFAULT_PREFS or key in ("x", "y"):
            return {"ok": False}
        default = DEFAULT_PREFS[key]
        if isinstance(default, bool):
            value = bool(value)
        elif key == "scale":
            value = 2 if value == 2 else 1
        elif key in ("level", "deck_level"):
            if value not in LEVELS:
                return {"ok": False, "explain": "没有这个层级"}
        elif key == "deck_screen":
            if not isinstance(value, str) or not (1 <= len(value.strip()) <= 80):
                return {"ok": False, "explain": "无效的屏幕标识"}
            value = value.strip()
        elif key == "theme":
            value = self.valid_theme(value)
            if value is None:
                return {"ok": False, "explain": "没有这个样式"}
        else:
            value = int(value)
        self.prefs[key] = value
        save_prefs(self.prefs)
        if key == "notify" and value and self.notifier is not None:
            self.notifier.request()   # the system asks once; after a refusal only System Settings can change it
        if key == "approve" and not value:
            self.approvals.drop_all()
        if key == "precise_jump" and value and sys.platform == "darwin":
            import mac_windows
            mac_windows.trusted(prompt=True)   # the system's dialog, once; the settings page explains it too
        pet = self.pet
        if pet is not None:
            if key == "show":
                self.show_pet(value)
            elif key in ("level", "click_through", "fullscreen"):
                self.apply_pet_window()
                if key == "click_through":
                    self.push_approvals()
            elif key == "scale":
                size = self.pet_size()
                if LINUX:
                    desktop_linux.resize_pet(pet, size)   # Qt: the window's size is fixed, resize() alone is refused
                else:
                    pet.resize(size, size)
                pet.run_js(f"clawd.setScale({value})")
            elif key in ("theme", "flash"):
                pet.run_js(self.pet_mode())
        if key == "theme":
            self.push_deck_mode()
        elif key == "deck_flash":
            self.push_deck_mode()
        elif key in ("deck_show", "deck_auto", "deck_screen", "deck_level", "deck_immersive"):
            if key == "deck_show" and not value:
                self.deck_preview = False
            if key in ("deck_show", "deck_auto"):
                self.deck_dismissed_sig = None
            self.sync_deck()
        self.refresh_menu()
        return {"ok": True, "prefs": self.prefs}

    def valid_theme(self, value):
        """A built-in theme id; "pkg:<key>" (a preference left by older versions)
        maps to the built-in theme with that key. Else None."""
        if isinstance(value, str) and PKG_THEME.match(value):
            return next((t["id"] for t in self.themes if t.get("key") == value[4:]), None)
        try:
            value = int(value)
        except (TypeError, ValueError):
            return None
        return value if any(t["id"] == value for t in self.themes) else None

    # ── the release page and the source in the browser ──

    def open_source_page(self) -> dict:
        try:
            core.open_browser(core.SOURCE_URL)
        except Exception as e:   # noqa: BLE001
            return {"ok": False, "explain": f"打不开浏览器：{e}", "url": core.SOURCE_URL}
        return {"ok": True, "url": core.SOURCE_URL}

    def open_update_page(self) -> dict:
        """The release's own page / dmg (updater status url) in the browser: it came from the server
        over https, but lives on the download host, so only the scheme is checked."""
        url = self.updater.status().get("url") or ""
        if not url.startswith("https://") and not (url.startswith("http://") and server.base_url().startswith("http://")):
            return {"ok": False, "explain": "这个版本没有下载页"}
        try:
            core.open_browser(url)
        except Exception as e:   # noqa: BLE001
            return {"ok": False, "explain": f"打不开浏览器：{e}", "url": url}
        return {"ok": True, "url": url}

    # ── state for the settings page and the menu ──

    def settings_state(self) -> dict:
        level, count, waiting = self.alerts.summary()
        return {"themes": self.themes,
                "version": server.APP_VERSION, "update": self.updater.status(),
                "pet": self.prefs, "deck": self.displays_state(), "login": login_enabled(), "daemon": self.daemon_connected,
                "sessions": count, "waiting": waiting, "alert": level, "platform": sys.platform,
                "repo": str(core.HOOK) if core.HOOK else None, "buddy": hardware.enabled(),
                "notify_permission": self.notify_permission(), "ax_trusted": self.ax_trusted()}

    @staticmethod
    def ax_trusted() -> bool | None:
        """Whether macOS lets this app use the Accessibility API (「精确跳到窗口」); None off macOS."""
        if sys.platform != "darwin":
            return None
        import mac_windows
        return mac_windows.trusted()

    def open_accessibility_settings(self) -> dict:
        """System Settings › 隐私与安全性 › 辅助功能, where MiqiPet's switch is."""
        if sys.platform != "darwin":
            return {"ok": False}
        url = "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"
        try:
            subprocess.run(["open", url], capture_output=True, timeout=10, env=core.system_env())
        except (OSError, subprocess.SubprocessError) as e:
            return {"ok": False, "explain": f"打不开系统设置：{e}"}
        return {"ok": True}

    def notify_permission(self) -> str:
        """granted / denied / unknown: whether the system lets us notify (macOS, the installed app).
        Asked again in the background on every call, so the page catches up one refresh after the
        user changed it in System Settings."""
        n = self.notifier
        if n is None:
            return "unknown"
        n.refresh()
        return n.status

    def open_notification_settings(self) -> dict:
        """The system's notification settings, on our own row where the system has one."""
        if sys.platform == "darwin":
            url = "x-apple.systempreferences:com.apple.Notifications-Settings.extension?id=dev.miqi.pet"
            cmd = ["open", url]
        elif sys.platform == "win32":
            url = "ms-settings:notifications"
            cmd = ["cmd", "/c", "start", "", url]
        else:
            return {"ok": False, "explain": "请在系统设置里打开 MiqiPet 的通知"}
        try:
            subprocess.run(cmd, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as e:
            return {"ok": False, "explain": f"打不开系统设置：{e}"}
        return {"ok": True}

    def gaze_loop(self) -> None:
        """Background thread: the pet's eyes follow the mouse. Every GAZE_EVERY_S the main thread
        measures the mouse against the pet window (NSWindow and NSEvent are main-thread things; the
        page can't see the mouse outside its window, nor at all when clicks pass through), the
        direction is cut into eight sectors (straight ahead when the mouse is on the pet), and only a
        change is sent (run_js waits for the main thread, so never from it). macOS and Windows (there
        GetCursorPos / GetWindowRect work from any thread, desktop_win.mouse_vector)."""
        if sys.platform == "darwin":
            from AppKit import NSEvent
            from PyObjCTools import AppHelper
            sample: dict = {}

            def measure():
                pet = self.pet
                window = pet.native if pet is not None else None
                if window is None:
                    return
                f = window.frame()
                m = NSEvent.mouseLocation()
                # Cocoa's y grows upwards; the gaze's grows downwards, like the screen
                sample["v"] = (m.x - (f.origin.x + f.size.width / 2), (f.origin.y + f.size.height / 2) - m.y,
                               f.size.width / 2)
                # The mouse in the window's own coordinates (top-left origin, points), None outside: the
                # hover banner. WKWebView only tracks the mouse in the key window, which the pet never is
                lx, ly = m.x - f.origin.x, (f.origin.y + f.size.height) - m.y
                sample["local"] = (round(lx), round(ly)) if 0 <= lx < f.size.width and 0 <= ly < f.size.height else None

            def vector():
                AppHelper.callAfter(measure)
                return sample.get("v")   # last tick's, one frame behind: fine

            def local():
                return sample.get("local")
        elif sys.platform == "win32":
            import desktop_win

            def vector():
                return desktop_win.mouse_vector(self.pet)

            def local():
                return None   # the page sees its own mouse moves on Windows
        elif LINUX:
            def vector():
                return desktop_linux.mouse_vector(self.pet)

            def local():
                return None   # as on Windows
        else:
            return

        hover_sent = None
        while True:
            time.sleep(GAZE_EVERY_S)
            pet = self.pet
            if pet is None or not self.pet_is_ready:
                continue
            want = (0, 0)
            v = None
            if self.prefs["show"]:
                v = vector()
                if v is not None and self.prefs["gaze"]:
                    want = gaze_direction(*v)
            # The hover banner: where the mouse is over the pet, None when it left (also under click-through)
            at = local() if self.prefs["show"] else None
            if at != hover_sent:
                try:
                    pet.run_js(f"clawd.hover({json.dumps(at)})")
                    hover_sent = at
                except Exception as e:
                    log(f"hover: {e}")
            if want == self.gaze_sent:
                continue
            try:
                pet.run_js(f"clawd.gaze({want[0]}, {want[1]})")
            except Exception as e:
                log(f"gaze: {e}")
                continue
            self.gaze_sent = want

    def screen_watch_loop(self) -> None:
        """Cross-platform display hotplug / geometry watcher: macOS also fires
        applicationDidChangeScreenParameters_ immediately; this 3 s poll covers Windows, Linux and
        any missed resolution / work-area change while deck features are active."""
        while not self.quitting:
            time.sleep(3)
            if not (self.prefs["deck_show"] or self.prefs["deck_auto"] or self.deck_preview or self.deck_visible):
                continue
            try:
                self._handle_screens_changed()
            except Exception as e:   # noqa: BLE001
                log(f"screen watch: {e}")

    def tick(self) -> None:
        while True:
            time.sleep(REFRESH_EVERY_S)
            self.alerts.refresh()
            self.end_dead_sessions()
            self.approvals.sweep()
            if hardware.enabled() and hardware.refresh_menu_status():   # the board's line in the menu
                self.refresh_menu()

    def end_dead_sessions(self) -> None:
        """A session whose CLI process is gone without a SessionEnd (the terminal was closed, the CLI
        was killed) is ended here, instead of sitting there until it expires (30 minutes). Only the
        sessions hook.py marked "live": their pid is the CLI's own and the session ends with it (not
        an app that hosts many conversations). The goodbye goes through the daemon, like SessionEnd:
        the pet, the Command Deck and a board all drop it. POSIX only: on Windows os.kill(pid, 0)
        would end the process."""
        if os.name != "posix":
            return
        for s in self.alerts.listing():
            x = s.get("x")
            pid = x.get("pid") if isinstance(x, dict) and x.get("live") else None
            if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
                continue
            try:
                os.kill(pid, 0)
                continue
            except ProcessLookupError:
                pass
            except OSError:
                continue   # not ours to signal: it is there
            log(f"session {s['id']}: its process ({pid}) is gone, ending it")
            if not hardware.send_line({"state": "idle", "event": "ProcessGone", "session": s["id"], "end": True}):
                log(f"session {s['id']}: no daemon to tell")

    def on_alert_change(self, summary) -> None:
        if self.tray is not None:
            self.tray.set_level(summary[0])

    def refresh_menu(self) -> None:
        if self.tray is not None:
            self.tray.refresh()

    def popup_menu(self) -> None:
        if self.tray is not None:
            self.tray.popup()

    # ── menu content, shared by the macOS menu and the tray ──

    def menu_items(self) -> list:
        _, count, waiting = self.alerts.summary()
        sessions = (f"{count} 个会话" + (f"，{waiting} 个在等你" if waiting else "")) if self.daemon_connected else "后台没有运行"
        p = self.prefs
        return [
            {"label": sessions, "disabled": True},
            *self.session_menu(),
            None,
            {"label": "显示桌面宠物", "checked": p["show"], "action": ("pref", "show", not p["show"])},
            {"label": "显示副屏看板", "checked": p["deck_show"] or self.deck_visible,
             "action": ("deck_toggle",)},
            {"label": "副屏看板", "submenu": self.deck_menu()},
            {"label": "等你或出错时通知", "checked": p["notify"], "action": ("pref", "notify", not p["notify"])},
            {"label": "提示音", "checked": p["sound"], "action": ("pref", "sound", not p["sound"])},
            {"label": "在这里直接批准（Claude Code）", "checked": p["approve"], "action": ("pref", "approve", not p["approve"])},
            {"label": "宠物大小", "submenu": [
                {"label": f"{n}×", "checked": p["scale"] == n, "action": ("pref", "scale", n)} for n in (1, 2)]},
            {"label": "宠物层级", "submenu": [
                {"label": name, "checked": p["level"] == level, "action": ("pref", "level", level)}
                for level, name in (("top", "置顶"), ("normal", "普通窗口"), ("desktop", "贴在桌面上"))]},
            {"label": "鼠标穿透", "checked": p["click_through"], "action": ("pref", "click_through", not p["click_through"])},
            *([{"label": "全屏应用上也显示", "checked": p["fullscreen"], "action": ("pref", "fullscreen", not p["fullscreen"])}]
              if sys.platform == "darwin" else []),   # Windows, Linux: a topmost window already shows over full-screen apps
            {"label": "眼睛跟着鼠标", "checked": p["gaze"], "action": ("pref", "gaze", not p["gaze"])},
            None,
            {"label": "样式", "submenu": self.style_menu()},
            {"label": "设置…", "action": ("settings",)},
            *(([{"label": line, "disabled": True}] if (line := hardware.menu_line()) else [])
              + [{"label": "Buddy…", "action": ("settings", "device")}] if hardware.enabled() else []),
            None,
            *self.update_menu(),
            {"label": "登录时启动", "checked": login_enabled(), "action": ("login", not login_enabled())},
            {"label": "退出 MiqiPet", "action": ("quit",)},
        ]

    def session_menu(self) -> list:
        """The sessions waiting for the user (or failed) as top-level lines, every session in a
        submenu; a click brings its terminal forward (jump.py). Nothing while no daemon."""
        if not self.daemon_connected:
            return []
        import jump
        listing = self.alerts.listing()
        if not listing:
            return []

        def line(s, prefix=""):
            where = jump.describe(s["x"]) if isinstance(s.get("x"), dict) else ""
            state = STATE_TEXT.get(s["own"], s["own"])
            if s["level"] == "waiting" and s["own"] != "waiting":
                state = "子代理等你批准"
            text = f"{prefix}{self.alerts.label(s)} · {state}" + (f" · {where}" if where else "")
            return {"label": text[:60], "action": ("jump", s["id"])}

        urgent = [s for s in listing if s["level"]]
        items = self.approval_menu({s["id"]: s for s in listing})
        items += [line(s, "⚠ 去看看：" if s["level"] == "error" else "⏳ 去看看：") for s in urgent[:5]]
        items.append({"label": "跳到会话", "submenu": [line(s) for s in listing[:MAX_MENU_SESSIONS]]})
        return items

    def approvals_changed(self) -> None:
        """The permission requests waiting for an answer changed (approvals.py): the menu, the pet
        and the Command Deck all show them."""
        self.refresh_menu()
        self.push_approvals()

    def push_approvals(self) -> None:
        """What waits for an answer, to the pet (clawd.approvals: a bar along its bottom, 允许 / 拒绝)
        and to the Command Deck (clawdDeck.approvals: buttons on the session's card and on the alert
        strip). The pet's buttons need its window to take clicks: with 鼠标穿透 on it only shows what
        is asked. Each page answers its own way: the pet through clawd.takeClick() (PetApi stays as
        it is), the deck through DeckApi.approve."""
        sessions = {s["id"]: s for s in self.alerts.listing()}
        cards = [{**a, "title": self.alerts.label(sessions[a["session"]]) if a["session"] in sessions else a["session"]}
                 for a in self.approvals.listing()]
        for a in cards:
            a.pop("at", None)
        data = json.dumps(cards, ensure_ascii=False)
        if self.pet is not None and self.pet_is_ready:
            try:
                buttons = json.dumps(not self.prefs["click_through"])
                self.pet.run_js(f"window.clawd && clawd.approvals && clawd.approvals({data}, {buttons})")
            except Exception as e:   # noqa: BLE001
                log(f"pet approvals: {e}")
        if self.deck is not None and self.deck_is_ready:
            try:
                self.deck.run_js(f"window.clawdDeck && clawdDeck.approvals && clawdDeck.approvals({data})")
            except Exception as e:   # noqa: BLE001
                log(f"deck approvals: {e}")

    def approval_menu(self, sessions: dict) -> list:
        """The permission requests waiting for an answer (approvals.py), each as 允许 / 始终允许 / 拒绝
        lines under what is being asked. The terminal's own prompt stays open: these are a second
        place to answer from."""
        items = []
        for a in self.approvals.listing()[:3]:
            s = sessions.get(a["session"])
            who = self.alerts.label(s) if s else a["session"]
            what = a["tool"] + (f" · {a['detail']}" if a["detail"] else "")
            items.append({"label": f"{who} 请求批准：{what}"[:90], "disabled": True})
            items.append({"label": "    ✓ 允许", "action": ("approve", a["id"], "allow")})
            if a["always"]:
                items.append({"label": f"    ✓ 始终允许 {a['always']}"[:70], "action": ("approve", a["id"], "always")})
            items.append({"label": "    ✗ 拒绝", "action": ("approve", a["id"], "deny")})
        if items:
            items.append(None)
        return items

    def update_menu(self) -> list:
        """The updater's state as menu lines (updater.py's state machine). One click on the "available"
        line downloads, verifies, installs and relaunches; nothing is downloaded before that."""
        u = self.updater.status()
        state, v = u["state"], u["version"]
        if state == "checking":
            return [{"label": "正在检查更新…", "disabled": True}]
        if state == "available":
            if u["has_zip"]:
                return [{"label": f"有新版本 v{v}，下载并安装", "action": ("update", "install")}]
            return [{"label": f"有新版本 v{v}，打开下载页", "action": ("update", "page")}]
        if state == "downloading":
            return [{"label": f"正在下载 v{v}… {u['pct']}%", "disabled": True}]
        if state == "ready":
            items = [{"label": f"安装 v{v} 并重启", "action": ("update", "install")}]
            if u["error"]:
                items.insert(0, {"label": f"更新失败：{u['error']}", "disabled": True})
            return items
        if state == "error":
            items = [{"label": f"更新失败：{u['error']}", "disabled": True}]
            if v and u["has_zip"]:
                items.append({"label": f"重试：下载并安装 v{v}", "action": ("update", "install")})
            else:
                items.append({"label": "再检查一次更新", "action": ("update", "check")})
            return items
        if u["checked_at"]:
            return [{"label": f"MiqiPet v{u['current']}，已是最新", "disabled": True},
                    {"label": "检查更新", "action": ("update", "check")}]
        return [{"label": "检查更新", "action": ("update", "check")}]

    def style_menu(self) -> list:
        theme = self.prefs["theme"]
        return [{"label": t["name"], "checked": t["id"] == theme, "action": ("pref", "theme", t["id"])} for t in self.themes]

    def deck_menu(self) -> list:
        p = self.prefs
        displays = list_displays()
        self.last_displays = displays
        has_sec = any(not d.get("primary") for d in displays)
        items = []
        if not has_sec:
            items.append({"label": "当前未连接副屏", "disabled": True})
        elif self.deck_visible and self.deck_display:
            items.append({"label": f"正在显示：{self.deck_display['name']}", "disabled": True})
        items.append({"label": "在主屏预览" if not self.deck_preview else "关闭主屏预览",
                      "checked": self.deck_preview, "action": ("deck_preview", not self.deck_preview)})
        items.append({"label": "接入副屏时自动显示", "checked": p["deck_auto"],
                      "action": ("pref", "deck_auto", not p["deck_auto"])})
        items.append(None)
        screen_sub = [
            {"label": "自动选择副屏" + ("" if has_sec else "（待连接）"),
             "checked": p["deck_screen"] == "secondary", "action": ("pref", "deck_screen", "secondary")},
        ]
        for d in displays:
            bw, bh = d["bounds"][2], d["bounds"][3]
            tag = "主屏" if d["primary"] else "副屏"
            screen_sub.append({
                "label": f"{d['name']}（{tag} · {bw}×{bh}）",
                "checked": p["deck_screen"] == d["id"] or (p["deck_screen"] == "primary" and d["primary"]),
                "action": ("pref", "deck_screen", d["id"]),
            })
        items.append({"label": "目标屏幕", "submenu": screen_sub})
        items.append({"label": "看板层级", "submenu": [
            {"label": name, "checked": p["deck_level"] == lv, "action": ("pref", "deck_level", lv)}
            for lv, name in (("normal", "普通窗口"), ("desktop", "贴在桌面上"), ("top", "置顶"))]})
        items.append({"label": "副屏看板设置…", "action": ("settings", "deck")})
        return items

    def do(self, action: tuple) -> None:
        kind = action[0]
        if kind == "pref":
            self.set_pref(action[1], action[2])
        elif kind == "deck_toggle":
            if self.deck_preview or self.deck_visible or self.prefs["deck_show"]:
                self.dismiss_deck()
            else:
                self.set_pref("deck_show", True)
        elif kind == "deck_preview":
            self.set_deck_preview(action[1])
        elif kind == "settings":
            self.open_settings(*action[1:])
        elif kind == "login":
            error = set_login(action[1])
            if error:
                log(error)
            self.refresh_menu()
        elif kind == "update":
            if action[1] == "check":
                self.updater.check(manual=True)
            elif action[1] == "install":
                self.updater.install()
            elif action[1] == "page":
                self.open_update_page()
        elif kind == "jump":
            self.jump_to(action[1], source="menu")
        elif kind == "approve":
            self.approvals.decide(action[1], action[2])
        elif kind == "quit":
            self.quit()

    def prepare_terminate(self) -> None:
        """OS-initiated termination on macOS (⌘Q, restart/logout, AppleScript quit): runs on the
        Cocoa main thread, so it must not call window.destroy() (which waits for the main thread).
        Sets quitting before anything can fire on_pet_closing, and drops the crash marker / portfile."""
        if self.quitting:
            return
        self.quitting = True
        self.approvals.drop_all()
        if self.tray is not None:
            self.tray.stop()
        APP_PORTFILE.unlink(missing_ok=True)

    def quit(self) -> None:
        self.quitting = True
        self.approvals.drop_all()
        for window in list(webview.windows):
            try:
                window.destroy()
            except Exception:
                pass
        if self.tray is not None:
            self.tray.stop()
        APP_PORTFILE.unlink(missing_ok=True)
        os._exit(0)

    def copy(self, text: str) -> None:
        """The settings page's 「复制」 buttons. Windows: the clipboard API (desktop_win.set_clipboard); clip.exe
        only when that fails, with no console window and the BOM clip needs to read UTF-16."""
        if sys.platform == "win32":
            import desktop_win
            try:
                desktop_win.set_clipboard(text, self.settings or self.pet)
                return
            except OSError as e:
                log(f"copy: {e}, trying clip.exe")
            try:
                subprocess.run(["clip"], input=text.encode("utf-16"), timeout=5, creationflags=0x08000000)   # CREATE_NO_WINDOW
            except (OSError, subprocess.SubprocessError) as e:
                log(f"copy: {e}")
            return
        if LINUX:
            desktop_linux.set_clipboard(text)   # Qt's clipboard: xclip is rarely installed
            return
        try:
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=5)
        except (OSError, subprocess.SubprocessError) as e:
            log(f"copy: {e}")

    # ── startup ──

    def started(self) -> None:
        """Runs on pywebview's worker thread once the GUI loop is up."""
        if sys.platform == "win32" and getattr(webview, "renderer", None) == "mshtml":
            import desktop_win
            log("webview: fell back to mshtml (WebView2 or .NET Framework 4.6.2+ unavailable)")
            msg = desktop_win.NETFX_MISSING_MSG if not desktop_win.has_netfx_462() else desktop_win.WEBVIEW2_MISSING_MSG
            desktop_win.message_box("MiqiPet", msg)
            self.quit()
            return
        first_run = not PREFS_PATH.exists()
        if sys.platform == "darwin":
            from desktop_mac import MacMenu   # noqa: E402  (only importable on macOS)
            self.tray = MacMenu(self)
        elif LINUX:
            self.tray = desktop_linux.QtTray(self)
        else:
            from desktop_tray import TrayMenu   # noqa: E402
            self.tray = TrayMenu(self)
        self.tray.start()
        import notify
        self.notifier = notify.Notifier(on_click=lambda sid: self.jump_to(sid, source="notification"), log=log, tray=self.tray)
        threading.Thread(target=serve_control, args=(self,), name="control", daemon=True).start()
        threading.Thread(target=follow_daemon, args=(self,), name="daemon", daemon=True).start()
        threading.Thread(target=self.tick, name="tick", daemon=True).start()
        threading.Thread(target=self.gaze_loop, name="gaze", daemon=True).start()
        threading.Thread(target=self.screen_watch_loop, name="screens", daemon=True).start()
        migrate_login_item()   # Windows: an old Startup .vbs becomes the registry value
        ensure_launcher()      # Linux, packaged: an entry in the application menu
        self.updater.start_schedule()   # frozen app only (or MIQIPET_UPDATE_CHECK=1): ~20 s, then every 6 h
        if first_run:
            save_prefs(self.prefs)   # only the first run opens the settings by itself
        self.sync_deck()   # open Command Deck if enabled or auto-triggered on a secondary display
        if self.args.settings or first_run:
            self.open_settings()   # first run: show where things are

    def run(self) -> None:
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), StaticHandler)
        self.http.allowlist = build_allowlist()
        self.base = f"http://127.0.0.1:{self.http.server_address[1]}"
        threading.Thread(target=self.http.serve_forever, name="http", daemon=True).start()
        if sys.platform == "win32":
            import desktop_win
            if core.FROZEN:
                desktop_win.unblock_runtime_files(core.BASE, Path(sys.executable), log=log)
            if not desktop_win.has_webview2(core.BASE):
                log("webview: Microsoft Edge WebView2 runtime not found")
                desktop_win.message_box("MiqiPet", desktop_win.WEBVIEW2_MISSING_MSG)
                self.prepare_terminate()
                os._exit(1)
        self.create_windows()
        if sys.platform == "win32":
            # Only WebView2 (Edge) runs the pet's wasm and transparent window; pywebview 6.2 would
            # otherwise fall back to the old IE control (mshtml) without raising.
            try:
                webview.start(self.started, private_mode=True, gui="edgechromium")
            except Exception as e:   # noqa: BLE001
                log(f"webview: {e!r}")
                desktop_win.message_box("MiqiPet", desktop_win.startup_error_message(e, DESKTOP_LOG, core.BASE))
                raise
        elif LINUX:
            desktop_linux.init()   # the GUI thread's dispatcher, before the loop starts
            webview.start(self.started, private_mode=True, gui="qt")
        else:
            webview.start(self.started, private_mode=True)
        self.quit()


def main() -> None:
    parser = argparse.ArgumentParser(description="MiqiPet desktop app")
    parser.add_argument("--background", action="store_true", help="start without opening the settings window")
    parser.add_argument("--settings", action="store_true", help="open the settings window")
    parser.add_argument("--daemon", action="store_true", help="run the daemon in this process (handled above)")
    args = parser.parse_args()
    if ask_running_instance("settings" if args.settings or not args.background else "ping"):
        return   # already running: it opened its settings window
    write_daemon_argv()
    write_hook_exe()
    DesktopApp(args).run()


if __name__ == "__main__":
    main()
