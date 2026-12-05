"""The tray icon on Windows, with pystray: built and smoke-tested in GitHub Actions
(.github/workflows/windows.yml). Linux has its own (desktop_linux.QtTray).

Same menu as the macOS one (DesktopApp.menu_items). pystray has no "show at the cursor"; a right click
on the pet posts the tray window the message a right click on its icon would (popup()), and pystray
shows its menu at the mouse.
"""

import sys
import threading

import pystray
from PIL import Image

import core

ASSETS = core.BASE / "assets"
# The template icon is black, invisible on a dark taskbar: the normal state is Pet Coral from the
# brand palette; waiting / error are the same Amber Alert / Error Red as tools/icons.py
COLOURS = {None: (0xFF, 0x5E, 0x62), "waiting": (0xFF, 0xB8, 0x00), "error": (0xEF, 0x44, 0x44)}


def icon_image(level) -> Image.Image:
    mask = Image.open(ASSETS / "menubar@2x.png").convert("RGBA").getchannel("A")
    image = Image.new("RGBA", mask.size, (*COLOURS.get(level, COLOURS[None]), 255))
    image.putalpha(mask)
    return image


class TrayMenu:
    def __init__(self, app) -> None:
        self.app = app
        self.icon = None

    def _items(self, specs):
        items = []
        for spec in specs:
            if spec is None:
                items.append(pystray.Menu.SEPARATOR)
            elif "submenu" in spec:
                items.append(pystray.MenuItem(spec["label"], pystray.Menu(*self._items(spec["submenu"]))))
            else:
                action = spec.get("action")
                items.append(pystray.MenuItem(
                    spec["label"],
                    (lambda a: lambda icon, item: threading.Thread(target=self.app.do, args=(a,), daemon=True).start())(action),
                    checked=(lambda c: (lambda item: c))(spec.get("checked")) if "checked" in spec else None,
                    default=action == ("settings",),   # a left click / double click on the icon opens the settings
                    enabled=not spec.get("disabled", False)))
        return items

    def start(self) -> None:
        menu = pystray.Menu(lambda: self._items(self.app.menu_items()))
        self.icon = pystray.Icon("miqipet", icon_image(None), "MiqiPet", menu)
        self.icon.run_detached()

    def set_level(self, level) -> None:
        if self.icon is not None:
            self.icon.icon = icon_image(level)

    def refresh(self) -> None:
        if self.icon is not None:
            self.icon.update_menu()

    def popup(self) -> None:
        """Windows: the tray menu at the mouse. Reaches into pystray's win32 backend (its hidden
        window and its callback message): any surprise there and the right click just does nothing."""
        if sys.platform != "win32" or self.icon is None:
            return
        try:
            import desktop_win
            from pystray._util import win32
            self.icon.update_menu()
            desktop_win.popup_tray_menu(self.icon._hwnd, win32.WM_NOTIFY)
        except Exception as e:   # noqa: BLE001
            print(f"tray menu at the pet: {e}", file=sys.stderr)

    def stop(self) -> None:
        if self.icon is not None:
            self.icon.stop()
