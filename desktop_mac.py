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
