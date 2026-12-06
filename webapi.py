"""The APIs the two windows call (pywebview js_api): PetApi for the pet, SettingsApi for the settings
window. Split out of app.py."""

from __future__ import annotations

from typing import TYPE_CHECKING

import webview

import agents
import hardware
from applog import log
from login_item import login_enabled, set_login
from prefs import save_prefs
from i18n import tr

if TYPE_CHECKING:
    from app import DesktopApp


class PetApi:
    """The pet window's js_api: only what the pet needs. Anything that runs commands or installs
    is for the settings window alone (SettingsApi)."""

    def __init__(self, app: DesktopApp) -> None:
        self._app = app

    def pet_ready(self):
        self._app.pet_ready()

    def pet_dropped(self):
        self._app.snap_pet()

    def show_menu(self):
        self._app.popup_menu()


class DeckApi:
    """The secondary-display Command Deck window's js_api: narrow surface like PetApi (no shell
    commands, no installs)."""

    def __init__(self, app: DesktopApp) -> None:
        self._app = app

    def deck_ready(self):
        self._app.deck_ready()

    def jump_session(self, sid):
        self._app.jump_to(str(sid or ""), source="deck")

    def show_menu(self):
        self._app.popup_menu()

    def approve(self, ask_id, choice):
        """A permission request answered on the deck (approvals.py): allow, always or deny."""
        if choice in ("allow", "always", "deny"):
            self._app.approvals.decide(str(ask_id or ""), choice)

    def hide_deck(self):
        self._app.dismiss_deck()

    def open_settings(self):
        self._app.open_settings("deck")

    def cycle_screen(self):
        return self._app.cycle_deck_screen()

    def toggle_level(self):
        return self._app.cycle_deck_level()


class SettingsApi:
    """The settings window's js_api: window.pywebview.api.<name>(...). pywebview runs each call on
    its own thread, so a slow one (network, agents.py) does not block the page."""

    def __init__(self, app: DesktopApp) -> None:
        self._app = app

    def state(self):
        return self._app.settings_state()

    def set_pet(self, key, value):
        return self._app.set_pref(key, value)

    def displays(self):
        return self._app.displays_state()

    def deck_preview(self, on):
        return self._app.set_deck_preview(bool(on))

    def set_login(self, on):
        error = set_login(bool(on))
        return {"ok": error is None, "explain": error, "enabled": login_enabled()}

    def move_pet_home(self):
        self._app.move_pet_home()

    def agents(self):
        return agents.detect_all()

    def agent_do(self, agent_id, action):
        try:
            reply = agents.run_action(agent_id, action)
        except Exception as e:  # noqa: BLE001  - the page gets an answer, desktop.log the reason
            log(f"agent {agent_id} {action}: {e!r}")
            reply = {"ok": False, "output": tr("出错了：{0}", type(e).__name__), "agent": None}
        return reply

    def copy(self, text):
        self._app.copy(str(text))

    def onboarding(self, event, step=0):
        """The first-run guide (web/onboarding.js): "done" sets the onboarded preference so the guide
        stays away; replaying it never resets that. Other events ("start", "step") do nothing."""
        if event == "done" and not self._app.prefs.get("onboarded"):
            self._app.prefs["onboarded"] = True
            save_prefs(self._app.prefs)

    # Buddy（hardware.py）
    def device_status(self):
        return hardware.status()

    def device_settings(self, changes):
        reply = hardware.send_settings(dict(changes or {}))
        return reply

    def device_port(self, port):
        return hardware.set_port(str(port) if port else None)

    def device_test(self):
        return hardware.test_creature()

    def device_flash_file(self):
        """A local .bin (a build of one's own, or the merged image from the repository's releases)."""
        window = self._app.settings
        if window is None:
            return {"ok": False, "explain": tr("设置窗口没开")}
        picked = window.create_file_dialog(webview.FileDialog.OPEN, file_types=(tr("固件 (*.bin)"),))
        if not picked:
            return {"ok": False, "cancelled": True}
        return hardware.flash(str(picked[0]))

    def open_notification_settings(self):
        return self._app.open_notification_settings()

    def open_accessibility_settings(self):
        return self._app.open_accessibility_settings()

    # 更新（updater.py）：状态机在后台跑，页面轮询 update_status
    def update_status(self):
        return self._app.updater.status()

    def update_check(self):
        self._app.updater.check(manual=True)
        return self._app.updater.status()

    def update_install(self):
        self._app.updater.install()
        return self._app.updater.status()

    def open_update_page(self):
        return self._app.open_update_page()

    def open_source_page(self):
        return self._app.open_source_page()
