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

The pet's screen is the code in firmware/miqipet/ compiled to WebAssembly (web/clawd.js), fed by the
daemon: this app subscribes to it ({"sub":"viewer"}) and gets a copy of every line the hooks send.
With no daemon it starts one (MIQIPET_KEEP_RUNNING=1).

The daemon and the hooks are in hook/ (core.HOOK; in a frozen PyInstaller build, the snapshot bundled at
core.BASE/miqipet-plugin by tools/bundle_repo.py).

Frozen build (core.FROZEN): there is no uv and maybe no Python on the machine, so the daemon is
started as `<this executable> --daemon` (by spawn_viewer_daemon), the login item runs
`<this executable> --background`, and log() also appends to <config dir>/desktop.log.

Every style is built in: web/clawd.js carries all of the firmware's themes and the pet's style is
one of their ids. A frozen app offers the server's newer versions (updater.py): checked on a schedule, downloaded only when the user asks,
verified, then swapped in and relaunched.
"""

import argparse
import json
import os
import platform
import runpy
import subprocess
import sys
import queue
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

import server  # noqa: E402
import updater  # noqa: E402

from alerts import Alerts  # noqa: E402
from approvals import Approvals  # noqa: E402
from applog import DESKTOP_LOG, hook_exceptions, log  # noqa: E402
from control import APP_PORTFILE, ask_running_instance, hold_instance_lock, serve_control  # noqa: E402
from daemon_link import follow_daemon  # noqa: E402
from login_item import ensure_launcher, login_enabled, migrate_login_item  # noqa: E402
from prefs import (DEFAULT_PREFS, LEVELS, PKG_THEME, PREFS_PATH, load_prefs, save_prefs,  # noqa: E402
                   drop_daemon_argv, write_hook_exe)
from webapi import DeckApi, PetApi, SettingsApi  # noqa: E402
from webserve import StaticHandler, build_allowlist  # noqa: E402
from appdefs import REFRESH_EVERY_S, load_themes  # noqa: E402
import desktop  # noqa: E402
import i18n  # noqa: E402
from i18n import tr  # noqa: E402
from app_deck import DeckMixin  # noqa: E402
from app_menu import MenuMixin  # noqa: E402
from app_sessions import SessionsMixin  # noqa: E402
from app_windows import WindowsMixin  # noqa: E402

# app.py is the main program: DesktopApp's state, preferences, timers and startup. The class is put together
# from mixins, one per part: app_windows (the pet and the settings window), app_deck (the Command Deck),
# app_menu (the menu's content and actions), app_sessions (jumping to a session, notifications); what they
# share is in appdefs. What differs between the systems' windows is behind desktop; the interface's language
# is i18n. The rest lives in its own module: applog (desktop.log), prefs (desktop.json and the
# plugin's config files), screens, control (single instance), webserve (the local HTTP server), alerts
# (sessions for the menu), daemon_link (the subscription), login_item, webapi (the three js_api).





# ── The app ──────────────────────────────────────────────────────

class DesktopApp(WindowsMixin, DeckMixin, MenuMixin, SessionsMixin):
    def __init__(self, args) -> None:
        self.args = args
        self.prefs = load_prefs()
        i18n.set_language(self.prefs["lang"])   # before any text is made: the theme list, the menu, the windows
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
        self.pet = None
        self.page_pushes: queue.Queue = queue.Queue()   # (window, script) from the GUI thread, see page_js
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

    quitting = False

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
                return {"ok": False, "explain": tr("没有这个层级")}
        elif key == "lang":
            if value != "auto" and value not in i18n.LANGS:
                return {"ok": False}
        elif key == "deck_screen":
            if not isinstance(value, str) or not (1 <= len(value.strip()) <= 80):
                return {"ok": False, "explain": tr("无效的屏幕标识")}
            value = value.strip()
        elif key == "theme":
            value = self.valid_theme(value)
            if value is None:
                return {"ok": False, "explain": tr("没有这个样式")}
        else:
            value = int(value)
        self.prefs[key] = value
        save_prefs(self.prefs)
        if key == "notify" and value and self.notifier is not None:
            self.notifier.request()   # the system asks once; after a refusal only System Settings can change it
        if key == "approve" and not value:
            self.approvals.drop_all()
        if key == "lang":
            self.language_changed()
            return {"ok": True, "prefs": self.prefs}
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
                desktop.resize_pet(pet, size)
                self.page_js(pet, f"clawd.setScale({value})")
            elif key in ("theme", "flash"):
                self.page_js(pet, self.pet_mode())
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

    def language_changed(self) -> None:
        """The 「语言」 setting: the text made from now on is in the new language, and what is already on
        screen is made again: the theme names, the menu, and the three pages, which load again with the
        language in their address (web/i18n.js; pet_ready and deck_ready give them their content back)."""
        lang = i18n.set_language(self.prefs["lang"])
        self.themes = load_themes()
        self.refresh_menu()
        for window, title in ((self.settings, tr("MiqiPet 设置")), (self.deck, tr("MiqiPet 副屏看板")), (self.pet, None)):
            if window is None:
                continue
            try:
                if title:
                    window.set_title(title)
                self.page_js(window, f"window.i18n && i18n.reload({json.dumps(lang)})")
            except Exception as e:   # noqa: BLE001  a window being closed
                log(f"language: {e}")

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
            return {"ok": False, "explain": tr("打不开浏览器：{0}", e), "url": core.SOURCE_URL}
        return {"ok": True, "url": core.SOURCE_URL}

    def open_update_page(self) -> dict:
        """The release's own page / dmg (updater status url) in the browser: it came from the server
        over https, but lives on the download host, so only the scheme is checked."""
        url = self.updater.status().get("url") or ""
        if not url.startswith("https://") and not (url.startswith("http://") and server.base_url().startswith("http://")):
            return {"ok": False, "explain": tr("这个版本没有下载页")}
        try:
            core.open_browser(url)
        except Exception as e:   # noqa: BLE001
            return {"ok": False, "explain": tr("打不开浏览器：{0}", e), "url": url}
        return {"ok": True, "url": url}

    # ── scripts for the pages ──

    def page_js(self, window, script: str) -> None:
        """Runs a script in a page: the one way the app pushes anything to the pet, the Command Deck
        or the settings window. run_js waits for the GUI thread to run the script, so called on that
        thread (a menu action, a window delegate, the system's quit request) it would wait for
        itself: from there the script goes to one worker, which runs them in the order they came.
        From any other thread it runs before this returns, and its errors are the caller's."""
        if window is None:
            return
        if threading.current_thread() is threading.main_thread():
            self.page_pushes.put((window, script))
        else:
            window.run_js(script)

    def page_push_loop(self) -> None:
        while True:
            window, script = self.page_pushes.get()
            if self.quitting:
                continue   # the windows are closing
            try:
                window.run_js(script)
            except Exception as e:   # noqa: BLE001  one script, not the worker
                log(f"page script: {e!r}")

    # ── state for the settings page and the menu ──

    def settings_state(self) -> dict:
        return {"themes": self.themes,
                "version": server.APP_VERSION, "update": self.updater.status(),
                "pet": self.prefs, "deck": self.displays_state(), "login": login_enabled(), "daemon": self.daemon_connected,
                "platform": sys.platform,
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
            return {"ok": False, "explain": tr("打不开系统设置：{0}", e)}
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
            return {"ok": False, "explain": tr("请在系统设置里打开 MiqiPet 的通知")}
        try:
            subprocess.run(cmd, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError) as e:
            return {"ok": False, "explain": tr("打不开系统设置：{0}", e)}
        return {"ok": True}

    def tick(self) -> None:
        while True:
            time.sleep(REFRESH_EVERY_S)
            try:
                self.alerts.refresh()
                self.end_dead_sessions()
                self.approvals.sweep()
            except Exception as e:   # noqa: BLE001  one bad round must not stop the refresh for good
                log(f"tick: {e!r}")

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
        """The settings page's 「复制」 buttons."""
        desktop.set_clipboard(text, self.settings or self.pet)

    # ── startup ──

    def started(self) -> None:
        """Runs on pywebview's worker thread once the GUI loop is up."""
        if sys.platform == "win32" and getattr(webview, "renderer", None) == "mshtml":
            import desktop_win
            log("webview: fell back to mshtml (WebView2 or .NET Framework 4.6.2+ unavailable)")
            msg = tr(desktop_win.NETFX_MISSING_MSG if not desktop_win.has_netfx_462() else desktop_win.WEBVIEW2_MISSING_MSG)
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
        threading.Thread(target=self.page_push_loop, name="page-push", daemon=True).start()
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
                desktop_win.message_box("MiqiPet", tr(desktop_win.WEBVIEW2_MISSING_MSG))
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


INSTANCE_WAIT_S = 15   # an app that holds the lock opens its control port within this (first start: uv installs)


def main() -> None:
    parser = argparse.ArgumentParser(description="MiqiPet desktop app")
    parser.add_argument("--background", action="store_true", help="start without opening the settings window")
    parser.add_argument("--settings", action="store_true", help="open the settings window")
    parser.add_argument("--daemon", action="store_true", help="run the daemon in this process (handled above)")
    args = parser.parse_args()
    command = "settings" if args.settings or not args.background else "ping"
    if ask_running_instance(command):
        return   # already running: it opened its settings window
    if not hold_instance_lock():
        # Another one is starting up: once its control port is open it takes the command
        for _ in range(INSTANCE_WAIT_S * 2):
            time.sleep(0.5)
            if ask_running_instance(command):
                break
        return
    drop_daemon_argv()
    write_hook_exe()
    DesktopApp(args).run()


if __name__ == "__main__":
    main()
