"""The windows as the system has them: one interface, each platform's way behind it.

DesktopApp's parts call these and do not ask which system they run on. What differs lives in
desktop_mac (AppKit), desktop_win (user32) and desktop_linux (Qt, X11); each is imported only on its
own system, inside the function that needs it. A window here is pywebview's.
"""

from __future__ import annotations

import subprocess
import sys

from applog import log
from screens import mac_screen_frame

MAC = sys.platform == "darwin"
WIN = sys.platform == "win32"
LINUX = sys.platform.startswith("linux")


def style_settings(window, tray) -> None:
    """The settings window, once shown: macOS a dark title bar in the page's colour, Windows a dark
    title bar (pywebview only follows the system theme), Linux in front (a second launch's window
    would open behind the others)."""
    if WIN:
        import desktop_win
        desktop_win.dark_title_bar(window)
    elif LINUX:
        import desktop_linux
        desktop_linux.activate(window)
    elif MAC:
        import desktop_mac
        desktop_mac.style_settings(window.native, tray)


def style_pet(pet, prefs: dict, size: int) -> None:
    """The pet's window, once it exists: on every desktop, out of the window switcher, never taking
    the keyboard, and the preferences apply_pet() applies. Windows: pywebview's transparent-window
    workaround shows the form on the page's first navigation whatever `hidden` said, so a pet meant
    to be hidden is hidden again here."""
    if WIN:
        import desktop_win
        # pywebview sizes the Form while it still has a title bar and borders, then makes it
        # frameless: Windows keeps the client area, so the window ends up smaller than asked
        # (256 × 233 for 264 × 264 on the CI runner) and the page is cut off on the right and at
        # the bottom (only a cream block shows: the idle creature, cut at the eyes)
        try:
            pet.resize(size, size)
        except Exception as e:   # noqa: BLE001
            log(f"pet window size: {e}")
        desktop_win.apply_pet(pet, prefs)
        if not prefs["show"]:
            desktop_win.show_pet(pet, False)
    elif LINUX:
        import desktop_linux
        desktop_linux.apply_pet(pet, prefs)
    elif MAC:
        import desktop_mac
        desktop_mac.style_pet(pet.native, prefs)


def apply_pet(pet, prefs: dict) -> None:
    """The window preferences on the live pet: level, click_through, fullscreen."""
    if WIN:
        import desktop_win
        desktop_win.apply_pet(pet, prefs)
    elif LINUX:
        import desktop_linux
        desktop_linux.apply_pet(pet, prefs)
    elif MAC:
        import desktop_mac
        desktop_mac.apply_pet(pet.native, prefs)


def show_pet(pet, show: bool, prefs: dict) -> None:
    """Shows or hides the pet without activating the app: pywebview's show() activates it and takes
    the keyboard from the app in use."""
    if pet.native is None:
        (pet.show if show else pet.hide)()
    elif MAC:
        import desktop_mac
        desktop_mac.show(pet.native, show)
    elif WIN:
        import desktop_win
        if desktop_win.show_pet(pet, show):   # SW_SHOWNOACTIVATE
            if show:
                desktop_win.apply_pet(pet, prefs)   # z-order again, it may have been reset
        else:
            (pet.show if show else pet.hide)()
    elif LINUX:
        import desktop_linux
        desktop_linux.show_pet(pet, show)   # every workspace again: a shown window is a new one to the window manager
    else:
        (pet.show if show else pet.hide)()


def resize_pet(pet, size: int) -> None:
    if LINUX:
        import desktop_linux
        desktop_linux.resize_pet(pet, size)   # Qt: the window's size is fixed, resize() alone is refused
    else:
        pet.resize(size, size)


def activate(settings) -> None:
    """Brings the app (macOS) or its settings window (Linux) to the front."""
    if MAC:
        import desktop_mac
        desktop_mac.activate()
    elif LINUX and settings is not None:
        import desktop_linux
        desktop_linux.activate(settings)


def pointer(get_pet):
    """(vector, local) for the pet's gaze, or None where the mouse cannot be measured. vector(): the
    mouse from the pet's centre and the pet's half width, or None; local(): the mouse in the pet's own
    coordinates when the page cannot see it itself (macOS), else None. get_pet() is the pet's window."""
    if MAC:
        import desktop_mac

        def window():
            pet = get_pet()
            return pet.native if pet is not None else None
        return desktop_mac.pointer(window)
    if WIN:
        import desktop_win
        return (lambda: desktop_win.mouse_vector(get_pet())), (lambda: None)   # the page sees its own mouse moves
    if LINUX:
        import desktop_linux
        return (lambda: desktop_linux.mouse_vector(get_pet())), (lambda: None)   # as on Windows
    return None


def apply_deck(deck, level: str, target: dict, rect: list, use_work: bool, immersive: bool,
               restore_fg: int | None, tray) -> None:
    """The Command Deck's window on the display `target`: its place (rect; use_work: the display
    without the menu bar, Dock or taskbar), its level, and never the keyboard. immersive (macOS, a
    secondary display, level "top"): over the menu bar and the Dock too. restore_fg (Windows): the
    window to give the foreground back to."""
    if WIN:
        import desktop_win
        desktop_win.apply_deck(deck, level, target["id"], use_work=use_work, restore_fg=restore_fg)
    elif LINUX:
        import desktop_linux
        desktop_linux.apply_deck(deck, level, rect)
    elif MAC:
        import desktop_mac
        window = getattr(deck, "native", None)
        if window is not None:
            desktop_mac.apply_deck(window, level, immersive, bool(target.get("primary")),
                                   mac_screen_frame(target["id"], use_work=use_work), tray)
    else:
        x, y, w, h = rect
        try:
            deck.move(int(x), int(y))
            deck.resize(int(w), int(h))
        except Exception as e:   # noqa: BLE001
            log(f"deck geometry: {e}")


def show_deck(deck, show: bool, level: str) -> None:
    """Shows or hides the deck without activating the app; at level "desktop" it goes behind the
    other windows."""
    if getattr(deck, "native", None) is None:
        (deck.show if show else deck.hide)()
    elif MAC:
        import desktop_mac
        desktop_mac.show(deck.native, show, back=level == "desktop")
    elif WIN:
        import desktop_win
        if not desktop_win.show_pet(deck, show):
            (deck.show if show else deck.hide)()
        elif show and level == "desktop":
            desktop_win.send_to_back(deck)   # showing leaves it where it was in the z-order
    elif LINUX:
        import desktop_linux
        desktop_linux.show_pet(deck, show)
    else:
        (deck.show if show else deck.hide)()


def foreground_window():
    """Windows: the window that has the foreground now, for apply_deck's restore_fg. None elsewhere."""
    if WIN:
        import desktop_win
        return desktop_win.foreground_hwnd()
    return None


def set_clipboard(text: str, window) -> None:
    """Windows: the clipboard API (desktop_win.set_clipboard); clip.exe only when that fails, with no
    console window and the BOM clip needs to read UTF-16. Linux: Qt's clipboard (xclip is rarely
    installed). macOS: pbcopy."""
    if WIN:
        import desktop_win
        try:
            desktop_win.set_clipboard(text, window)
            return
        except OSError as e:
            log(f"copy: {e}, trying clip.exe")
        try:
            subprocess.run(["clip"], input=text.encode("utf-16"), timeout=5, creationflags=0x08000000)   # CREATE_NO_WINDOW
        except (OSError, subprocess.SubprocessError) as e:
            log(f"copy: {e}")
    elif LINUX:
        import desktop_linux
        desktop_linux.set_clipboard(text)
    else:
        try:
            subprocess.run(["pbcopy"], input=text.encode("utf-8"), timeout=5)
        except (OSError, subprocess.SubprocessError) as e:
            log(f"copy: {e}")
