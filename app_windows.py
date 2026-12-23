"""The pet's and the settings window's part of DesktopApp: creating, styling, showing and placing them, what the pet page is fed, and where the pet looks.

A mixin of app.DesktopApp: the methods use the state its __init__ sets up."""

import json
import socket
import time

import webview

from appdefs import BORDER, CLICK_SLOP_PX, FLAT, GAZE_EVERY_S, LINUX, MARGIN, PET_QUEUE_MAX, SNAP_PX, gaze_direction
from applog import log
import desktop
from i18n import page_query, tr
from prefs import save_prefs
from screens import screen_at, screen_rects
import screens


class WindowsMixin:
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
            "MiqiPet", f"{self.base}/web/pet.html{page_query(*(['flat'] if FLAT else []))}", js_api=self.pet_api, width=size, height=size, x=x, y=y,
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
                        tr("MiqiPet 设置"), f"{self.base}/web/settings.html{page_query()}#{page}", js_api=self.settings_api,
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
        if self.settings is not None:
            desktop.style_settings(self.settings, self.tray)

    def style_pet_window(self) -> None:
        if self.pet is not None:
            desktop.style_pet(self.pet, self.prefs, self.pet_size())

    def apply_pet_window(self) -> None:
        """Re-apply the window preferences to the live pet (level, click_through, fullscreen)."""
        if self.pet is not None and self.pet.native is not None:
            desktop.apply_pet(self.pet, self.prefs)



    def show_pet(self, show: bool) -> None:
        if self.pet is not None:
            desktop.show_pet(self.pet, show, self.prefs)

    def activate(self) -> None:
        desktop.activate(self.settings)

    # ── pet ──

    def pet_mode(self) -> str:
        """clawd.setMode({flash, theme, theme_name})."""
        return f"clawd.setMode({json.dumps(self._style_payload('flash'))})"

    def pet_ready(self) -> None:
        self.page_js(self.pet, f"clawd.setScale({self.prefs['scale']});" + self.pet_mode())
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
            self.page_js(self.pet, f"clawd.feed({json.dumps(line, ensure_ascii=False)})")
        self.push_approvals()

    def to_pet(self, line: str) -> None:
        with self.queue_lock:
            if not self.pet_is_ready:
                self.pet_queue = (self.pet_queue + [line])[-PET_QUEUE_MAX:]
                return
        try:
            self.page_js(self.pet, f"clawd.feed({json.dumps(line, ensure_ascii=False)})")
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

    def pet_toast(self, text: str) -> None:
        """A line on the pet's banner for a moment (clawd.toast), for what a click did or could not do."""
        if self.pet is not None:
            try:
                self.page_js(self.pet, f"clawd.toast({json.dumps(text, ensure_ascii=False)})")
            except Exception as e:   # noqa: BLE001
                log(f"pet toast: {e}")

    def move_pet_home(self) -> None:
        x, y = self.home_position()
        self.prefs["x"], self.prefs["y"] = x, y
        save_prefs(self.prefs)
        if self.pet is not None:
            self.pet.move(x, y)

    def gaze_loop(self) -> None:
        """Background thread: the pet's eyes follow the mouse. Every GAZE_EVERY_S the mouse is measured
        against the pet window (desktop.pointer; the page can't see the mouse outside its window, nor
        at all when clicks pass through), the direction is cut into eight sectors (straight ahead when
        the mouse is on the pet), and only a change is sent (run_js waits for the main thread, so never
        from it)."""
        found = desktop.pointer(lambda: self.pet)
        if found is None:
            return
        vector, local = found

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
                    self.page_js(pet, f"clawd.hover({json.dumps(at)})")
                    hover_sent = at
                except Exception as e:
                    log(f"hover: {e}")
            if want == self.gaze_sent:
                continue
            try:
                self.page_js(pet, f"clawd.gaze({want[0]}, {want[1]})")
            except Exception as e:
                log(f"gaze: {e}")
                continue
            self.gaze_sent = want
