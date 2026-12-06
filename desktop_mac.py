"""The macOS menu bar item: NSStatusItem + NSMenu on pywebview's own Cocoa main thread.

Not pystray or rumps: both want to run the main thread's event loop, which pywebview already runs.
Everything AppKit happens on the main thread through AppHelper.callAfter; menu clicks hand the
work to a thread, because pywebview's window calls wait for the main thread themselves.
"""

import threading

import objc
from AppKit import (NSApp, NSApplicationActivationPolicyAccessory, NSBitmapImageRep, NSControlStateValueOff,
                    NSControlStateValueOn, NSEvent, NSImage, NSMenu, NSMenuItem, NSStatusBar,
                    NSTerminateNow, NSVariableStatusItemLength)
from Foundation import NSObject
from PyObjCTools import AppHelper

import core
from applog import log

ASSETS = core.BASE / "assets"
ICONS = {None: "menubar", "waiting": "menubar-waiting", "error": "menubar-error"}


class _Target(NSObject):
    def initWithOwner_(self, owner):
        self = objc.super(_Target, self).init()
        if self is None:
            return None
        self.owner = owner
        return self

    def menuNeedsUpdate_(self, menu):   # NSMenuDelegate: rebuilt each time it opens
        self.owner.fill(menu)

    def clicked_(self, item):
        self.owner.clicked(item.tag())


class _AppDelegate(NSObject):
    """Replaces pywebview's default AppDelegate, whose applicationShouldTerminate_ runs every
    window's closing handler: for the pet window that flipped prefs['show'] to False and returned
    False, cancelling ⌘Q, AppleScript quit and macOS restart/logout."""

    def initWithOwner_(self, owner):
        self = objc.super(_AppDelegate, self).init()
        if self is None:
            return None
        self.owner = owner
        return self

    def applicationShouldTerminate_(self, app):
        try:
            self.owner.app.prepare_terminate()
        except Exception as e:   # noqa: BLE001  never block macOS from terminating the app
            log(f"terminate: {e}")
        return NSTerminateNow

    def applicationSupportsSecureRestorableState_(self, app):
        return True

    def applicationDidChangeScreenParameters_(self, notification):
        try:
            if hasattr(self.owner.app, "on_screens_changed"):
                self.owner.app.on_screens_changed()
        except Exception as e:   # noqa: BLE001
            log(f"screens change: {e}")


def load_icon(level):
    name = ICONS.get(level, "menubar")
    small = NSBitmapImageRep.imageRepWithContentsOfFile_(str(ASSETS / f"{name}.png"))
    large = NSBitmapImageRep.imageRepWithContentsOfFile_(str(ASSETS / f"{name}@2x.png"))
    large.setSize_(small.size())
    image = NSImage.alloc().initWithSize_(small.size())
    image.addRepresentation_(small)
    image.addRepresentation_(large)
    image.setTemplate_(level is None)   # black follows the light / dark menu bar; colours stay
    return image


class MacMenu:
    def __init__(self, app) -> None:
        self.app = app
        self.actions: dict = {}
        self.item = None
        self.menu = None
        self.app_delegate = None

    def start(self) -> None:
        AppHelper.callAfter(self._setup)

    def _setup(self) -> None:
        NSApp.setActivationPolicy_(NSApplicationActivationPolicyAccessory)   # no Dock icon
        self.target = _Target.alloc().initWithOwner_(self)
        self.menu = NSMenu.alloc().init()
        self.menu.setAutoenablesItems_(False)
        self.menu.setDelegate_(self.target)
        self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        self.item.button().setImage_(load_icon(None))
        self.item.button().setToolTip_("MiqiPet")
        self.item.setMenu_(self.menu)
        self.app_delegate = _AppDelegate.alloc().initWithOwner_(self)
        self.ensure_delegate()

    def ensure_delegate(self) -> None:
        """Main thread. pywebview's BrowserView.__init__ resets NSApp's delegate to its cached
        _shared_app_delegate on every new window (e.g. settings); keeping both in sync preserves ours."""
        if self.app_delegate is None:
            return
        NSApp.setDelegate_(self.app_delegate)
        try:
            from webview.platforms.cocoa import BrowserView
            BrowserView._shared_app_delegate = self.app_delegate
        except Exception:
            pass

    def fill(self, menu) -> None:
        menu.removeAllItems()
        self.actions = {}
        self._add(menu, self.app.menu_items())

    def _add(self, menu, specs) -> None:
        for spec in specs:
            if spec is None:
                menu.addItem_(NSMenuItem.separatorItem())
                continue
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(spec["label"], "clicked:", "")
            item.setTarget_(self.target)
            if "submenu" in spec:
                sub = NSMenu.alloc().init()
                sub.setAutoenablesItems_(False)
                self._add(sub, spec["submenu"])
                item.setSubmenu_(sub)
            if "action" in spec:
                tag = len(self.actions) + 1
                self.actions[tag] = spec["action"]
                item.setTag_(tag)
            item.setEnabled_(not spec.get("disabled", False))
            if spec.get("checked"):
                item.setState_(NSControlStateValueOn)
            else:
                item.setState_(NSControlStateValueOff)
            menu.addItem_(item)

    def clicked(self, tag) -> None:
        action = self.actions.get(tag)
        if action:
            threading.Thread(target=self.app.do, args=(action,), daemon=True).start()

    def set_level(self, level) -> None:
        AppHelper.callAfter(self._set_icon, level)

    def _set_icon(self, level) -> None:
        if self.item is not None:
            self.item.button().setImage_(load_icon(level))

    def refresh(self) -> None:
        pass   # the menu is rebuilt from the app's state every time it opens

    def popup(self) -> None:
        def show():
            if self.menu is not None:
                self.fill(self.menu)
                self.menu.popUpMenuPositioningItem_atLocation_inView_(None, NSEvent.mouseLocation(), None)
        AppHelper.callAfter(show)

    def stop(self) -> None:
        # Only on the main thread: off it, macOS 26 traps (SIGTRAP in -[NSStatusBar _removeStatusItem:]),
        # which turned every quit from the menu into a crash report. quit() exits right after, and
        # the item goes with the process anyway.
        if self.item is not None and threading.current_thread() is threading.main_thread():
            NSStatusBar.systemStatusBar().removeStatusItem_(self.item)


# ── windows ──
# What desktop.py asks of macOS. Everything AppKit runs on the main thread (AppHelper.callAfter).

def style_settings(window, tray) -> None:
    """A dark, transparent title bar in the page's own colour, so the arcade-style page is not topped
    by a light system bar. pywebview already painted the NSWindow with background_color; here the
    title bar is told to show it."""
    def style():
        from AppKit import NSAppearance
        try:
            window.setAppearance_(NSAppearance.appearanceNamed_("NSAppearanceNameDarkAqua"))
            window.setTitlebarAppearsTransparent_(True)
        except Exception as e:   # cosmetic only
            log(f"settings window style: {e}")
        if tray is not None and hasattr(tray, "ensure_delegate"):
            tray.ensure_delegate()

    AppHelper.callAfter(style)


def style_pet(window, prefs) -> None:
    """Once the pet's NSWindow exists: the window behaviour pywebview has no switch for. Fixed: on
    every Space (the default window belongs to the Space it opened on and vanishes when the user
    swipes to another), stays put in Mission Control, skipped by ⌘`, and clicking it does not
    activate MiqiPet (the app the user is typing in keeps the keyboard; _setPreventsActivation_ is
    private, hence the try). Preferences: level, click_through, fullscreen (apply_pet)."""
    def style():
        try:
            window._setPreventsActivation_(True)
        except Exception as e:
            log(f"pet window: no _setPreventsActivation_: {e}")
        _apply_pet(window, prefs)

    AppHelper.callAfter(style)


def apply_pet(window, prefs) -> None:
    AppHelper.callAfter(_apply_pet, window, prefs)


def _apply_pet(window, prefs) -> None:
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
        level = prefs["level"]
        if level == "desktop":
            from Quartz import CGWindowLevelForKey, kCGDesktopWindowLevelKey
            window.setLevel_(CGWindowLevelForKey(kCGDesktopWindowLevelKey) + 1)
        else:
            window.setLevel_(NSFloatingWindowLevel if level == "top" else NSNormalWindowLevel)
        behaviour = (NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorStationary
                     | NSWindowCollectionBehaviorIgnoresCycle)
        if prefs["fullscreen"]:
            behaviour |= NSWindowCollectionBehaviorFullScreenAuxiliary
        window.setCollectionBehavior_(behaviour)
        window.setIgnoresMouseEvents_(prefs["click_through"])
        # The pet is never the key window (it must not take the keyboard), and AppKit only
        # delivers mouse-moved events to non-key windows that ask: the hover banner needs them
        window.setAcceptsMouseMovedEvents_(True)
        f = window.frame()
        log(f"pet window: level {window.level()} visible {window.isVisible()} key {window.isKeyWindow()} "
            f"frame ({f.origin.x:.0f}, {f.origin.y:.0f}, {f.size.width:.0f}x{f.size.height:.0f}) "
            f"screen {window.screen() is not None} mouseMoved {window.acceptsMouseMovedEvents()}")
    except Exception as e:
        log(f"pet window: {e}")


def show(window, show: bool, back: bool = False) -> None:
    """Orders the window in or out with no activation (pywebview's show() activates the app and takes
    the keyboard from the one in use). back: behind the other windows of its level."""
    if not show:
        AppHelper.callAfter(window.orderOut_, None)
    elif back:
        AppHelper.callAfter(window.orderBack_, None)
    else:
        AppHelper.callAfter(window.orderFrontRegardless)


def activate() -> None:
    try:
        AppHelper.callAfter(NSApp.activateIgnoringOtherApps_, True)
    except Exception:
        pass


def pointer(get_window):
    """(vector, local): two functions for the pet's gaze, measuring the mouse against the window
    get_window() returns. NSWindow and NSEvent are main-thread things, so a call asks the main thread
    to measure and answers with the last measurement, one tick behind."""
    sample: dict = {}

    def measure():
        window = get_window()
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

    return vector, local


def apply_deck(window, level: str, immersive: bool, is_primary: bool, cocoa_frame, tray) -> None:
    """The Command Deck's NSWindow: its level, the Spaces it is on, its frame (cocoa_frame, or None to
    leave it), with no shadow, not movable and never activating the app."""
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
        if tray is not None and hasattr(tray, "ensure_delegate"):
            tray.ensure_delegate()

    AppHelper.callAfter(style)
