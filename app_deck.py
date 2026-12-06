"""The Command Deck's part of DesktopApp: which display hosts it, its window on each platform, and what its page is fed.

A mixin of app.DesktopApp: the methods use the state its __init__ sets up."""

import json
import sys
import threading
import time

import webview

from appdefs import PET_QUEUE_MAX
from applog import log
import desktop
from i18n import page_query, tr
from screens import display_signature, list_displays, on_main_thread, resolve_deck_display


class DeckMixin:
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
            return {"ok": False, "explain": tr("当前只有一块屏幕")}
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
                    self.deck_restore_fg = desktop.foreground_window()   # Windows: given the foreground back once the deck is up
                    self.deck_visible = True
                    self.deck = webview.create_window(
                        tr("MiqiPet 副屏看板"), f"{self.base}/web/deck.html{page_query()}", js_api=self.deck_api,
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
        desktop.apply_deck(deck, self._effective_deck_level(), target, rect, use_work,
                           bool(self.prefs["deck_immersive"]), restore_fg, self.tray)

    def _show_deck_window(self, deck, show: bool) -> None:
        if self.deck_is_ready:
            try:
                deck.run_js(f"window.clawdDeck && clawdDeck.setPaused({json.dumps(not show)})")
            except Exception as e:   # noqa: BLE001
                log(f"deck pause: {e}")
        desktop.show_deck(deck, show, self._effective_deck_level())

    def _style_payload(self, flash_key: str = "flash") -> dict:
        """The style mode payload for the pet (flash) or the Command Deck (deck_flash): a built-in theme id."""
        return {"flash": self.prefs[flash_key], "theme": self.prefs["theme"],
                "theme_name": self._theme_display_name(self.prefs["theme"])}

    def _theme_display_name(self, theme) -> str:
        for t in self.themes:
            if t["id"] == theme:
                return t["name"]
        return tr("经典")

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
