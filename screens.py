"""The screens as the pet window sees them (window.x / window.y coordinates), with their work areas.
Split out of app.py."""

from __future__ import annotations

import sys
import threading

import webview

from applog import log
from i18n import tr

dpi_window = None   # Windows: the pet window, whose DPI pywebview scales window.x / y / move() by


def on_main_thread(fn, timeout: float = 1.0, default=None):
    """macOS: fn() on the main thread (AppKit objects such as NSWorkspace and NSSound belong there),
    waiting at most `timeout` for its result, else `default`. Runs fn() directly on the main thread
    itself, and anywhere but macOS."""
    if sys.platform != "darwin" or threading.current_thread() is threading.main_thread():
        return fn()
    from PyObjCTools import AppHelper
    done = threading.Event()
    box = {}

    def run():
        try:
            box["value"] = fn()
        except Exception as e:   # noqa: BLE001
            box["error"] = e
        finally:
            done.set()

    AppHelper.callAfter(run)
    if not done.wait(timeout):
        return default
    if "error" in box:
        raise box["error"]
    return box.get("value", default)


def screen_areas(mac_work: bool = False) -> list:
    """Every screen as ((left, top, width, height), work area) in the coordinates of window.x / window.y;
    the work area leaves out the taskbar (Windows), and with mac_work=True the menu bar and the Dock
    (macOS, NSScreen.visibleFrame: the 「贴边更多」 preference, snap_more); otherwise it is the whole screen.
    Linux: always without the desktop's panels and docks (desktop_linux.screen_areas).

    pywebview measures windows from the top-left of the main screen, downwards. On macOS the screen
    list is in Cocoa's coordinates instead (bottom-left origin, y up), so flip them; the first screen
    is the main one. Elsewhere screens already count from the top-left. Windows: pywebview's move(),
    x and y are logical pixels (it multiplies by the window's DPI scale), but once webview.start() has
    made the process DPI aware the screens are physical pixels, so a 150 % laptop's 1920 × 1080 sent
    the pet home at 1.5 times the place and offered a settings window larger than the screen.
    desktop_win.monitors() gives them in logical pixels, with the work area; webview.screens only if
    that fails."""
    if sys.platform == "win32":
        try:
            import desktop_win
            found = desktop_win.monitors(dpi_window)
        except Exception as e:   # noqa: BLE001  never worse than before
            log(f"screens: {e!r}")
            found = []
        if found:
            return found
    if sys.platform.startswith("linux"):
        import desktop_linux
        try:
            return desktop_linux.screen_areas()   # work areas without the panels, read on the GUI thread
        except Exception:   # noqa: BLE001
            return []
    try:
        screens = list(webview.screens)
    except Exception:
        return []
    if not screens:
        return []
    if sys.platform != "darwin":
        return [((s.x, s.y, s.width, s.height),) * 2 for s in screens]
    main_h = screens[0].height
    areas = [((s.x, main_h - (s.y + s.height), s.width, s.height),) * 2 for s in screens]
    visible = _mac_visible_frames() if mac_work else None
    if visible and len(visible) == len(areas):   # NSScreen.screens(), the list pywebview's screens come from
        areas = [(bounds, (vx, main_h - (vy + vh), vw, vh)) for (bounds, _), (vx, vy, vw, vh) in zip(areas, visible)]
    return areas


def _mac_visible_frames() -> list | None:
    """Each screen's visibleFrame (Cocoa coordinates), asked on the main thread; None when that fails."""
    def frames():
        from AppKit import NSScreen
        return [(round(f.origin.x), round(f.origin.y), round(f.size.width), round(f.size.height))   # whole points, like webview.screens
                for f in (s.visibleFrame() for s in NSScreen.screens())]
    try:
        return on_main_thread(frames, timeout=1.0)
    except Exception as e:   # noqa: BLE001  the whole screens then, as with the preference off
        log(f"screens: visibleFrame: {e!r}")
        return None


def screen_rects(work: bool = False, mac_work: bool = False) -> list:
    """Every screen as (left, top, width, height): the whole screen, or with work=True its work area."""
    return [area[1 if work else 0] for area in screen_areas(mac_work)]


def screen_at(x: float, y: float, work: bool = False, mac_work: bool = False):
    """The screen holding a point (its work area with work=True), else None."""
    for bounds, area in screen_areas(mac_work):
        left, top, w, h = bounds
        if left <= x < left + w and top <= y < top + h:
            return area if work else bounds
    return None


def _orientation(w: float, h: float) -> str:
    if h > w:
        return "portrait"
    if h > 0 and (w / h) >= 2.15:
        return "ultrawide"
    return "landscape"


def _mac_displays() -> list[dict] | None:
    """macOS: NSScreen list with stable CGDirectDisplayID, localizedName, full frame and visibleFrame
    flipped into pywebview's top-left-origin coordinates (index 0 is always the primary display)."""
    def read():
        from AppKit import NSScreen
        ns_screens = list(NSScreen.screens() or [])
        if not ns_screens:
            return []
        main_h = ns_screens[0].frame().size.height
        out = []
        for idx, s in enumerate(ns_screens):
            f = s.frame()
            vf = s.visibleFrame()
            desc = s.deviceDescription() or {}
            num = desc.get("NSScreenNumber")
            did = f"mac:{int(num)}" if num is not None else f"idx:{idx}"
            try:
                name = str(s.localizedName() or "")
            except Exception:   # noqa: BLE001
                name = ""
            if not name:
                name = tr("主屏幕") if idx == 0 else tr("副屏 {0}", idx)
            bounds = [round(f.origin.x), round(main_h - (f.origin.y + f.size.height)),
                      round(f.size.width), round(f.size.height)]
            work = [round(vf.origin.x), round(main_h - (vf.origin.y + vf.size.height)),
                    round(vf.size.width), round(vf.size.height)]
            out.append({
                "id": did,
                "index": idx,
                "name": name,
                "primary": idx == 0,
                "bounds": bounds,
                "work": work,
                "orientation": _orientation(bounds[2], bounds[3]),
            })
        return out

    try:
        return on_main_thread(read, timeout=1.0)
    except Exception as e:   # noqa: BLE001
        log(f"screens: mac displays: {e!r}")
        return None


def mac_screen_frame(display_id: str, use_work: bool = True) -> tuple[float, float, float, float] | None:
    """macOS: exact native Cocoa (x, y, width, height) of the NSScreen matching display_id (either
    visibleFrame or full frame). Avoids any rounding drift when placing the full-screen deck window."""
    if sys.platform != "darwin":
        return None

    def read():
        from AppKit import NSScreen
        ns_screens = list(NSScreen.screens() or [])
        for idx, s in enumerate(ns_screens):
            desc = s.deviceDescription() or {}
            num = desc.get("NSScreenNumber")
            did = f"mac:{int(num)}" if num is not None else f"idx:{idx}"
            if did == display_id or (display_id == "primary" and idx == 0):
                rect = s.visibleFrame() if use_work else s.frame()
                return (float(rect.origin.x), float(rect.origin.y),
                        float(rect.size.width), float(rect.size.height))
        return None

    try:
        return on_main_thread(read, timeout=1.0)
    except Exception as e:   # noqa: BLE001
        log(f"screens: mac_screen_frame: {e!r}")
        return None


def list_displays() -> list[dict]:
    """All connected displays with stable id, human-readable name, primary flag, logical bounds/work
    and orientation. Primary display is always first."""
    if sys.platform == "darwin":
        found = _mac_displays()
        if found:
            return found
    elif sys.platform == "win32":
        try:
            import desktop_win
            found = desktop_win.monitors_info(dpi_window)
            if found:
                return [{
                    "id": m["id"],
                    "index": idx,
                    "name": m["name"],
                    "primary": m["primary"],
                    "bounds": list(m["bounds"]),
                    "work": list(m["work"]),
                    "orientation": _orientation(m["bounds"][2], m["bounds"][3]),
                } for idx, m in enumerate(found)]
        except Exception as e:   # noqa: BLE001
            log(f"screens: win displays: {e!r}")
    elif sys.platform.startswith("linux"):
        try:
            import desktop_linux
            found = desktop_linux.display_list()
            if found:
                for m in found:
                    m["orientation"] = _orientation(m["bounds"][2], m["bounds"][3])
                return found
        except Exception as e:   # noqa: BLE001
            log(f"screens: linux displays: {e!r}")

    # Fallback: build from screen_areas(mac_work=True)
    areas = screen_areas(mac_work=True)
    out = []
    for idx, (bounds, work) in enumerate(areas):
        out.append({
            "id": f"idx:{idx}",
            "index": idx,
            "name": tr("主屏幕") if idx == 0 else tr("显示器 {0}", idx + 1),
            "primary": idx == 0,
            "bounds": list(bounds),
            "work": list(work),
            "orientation": _orientation(bounds[2], bounds[3]),
        })
    return out


def resolve_deck_display(displays: list[dict], target: str, allow_primary_fallback: bool = False) -> dict | None:
    """Pick which display should host the Command Deck.
    - target == "secondary": first non-primary display (or primary only if allow_primary_fallback).
    - target == "primary": primary display (index 0).
    - otherwise: exact match by display id (returns None if that monitor is unplugged)."""
    if not displays:
        return None
    if target == "primary":
        return next((d for d in displays if d.get("primary")), displays[0])
    if target == "secondary":
        sec = next((d for d in displays if not d.get("primary")), None)
        if sec is not None:
            return sec
        return displays[0] if allow_primary_fallback else None
    return next((d for d in displays if d.get("id") == target), None)


def display_signature(displays: list[dict]) -> tuple:
    """Compact comparable tuple for detecting display attach/detach/resize/rearrange."""
    return tuple((d["id"], tuple(d["bounds"]), tuple(d["work"])) for d in displays)
