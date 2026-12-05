"""macOS: find one window (or one native tab of it) of a running app by its title, and bring it
forward, through the Accessibility API. jump.py's last step: whatever the terminal, the window
of a session shows its title (Claude Code and Codex set the terminal title to the conversation's)
or its folder. Needs the 辅助功能 (Accessibility) permission; without it nothing here moves a
window, and jump.py only activates the app.

An app's AXWindows are only its windows on the current Space (and minimized ones): a full-screen
window, or one on another desktop, is not there. So windows are also looked up the way window
switchers (AltTab) do: the private _AXUIElementCreateWithRemoteToken makes the element of window
number 0..999 of the app, which works whatever Space it is on (about 50 ms). Raising one and then
activating the app makes macOS switch to its Space. Native tabs (Terminal, Ghostty, any NSWindow
tabbing) are AXTabGroup children with a button per tab, pressed to select it.
"""

import struct
import time

MAX_NODES = 300     # an Electron window is a deep tree: only its top is looked at
MAX_DEPTH = 4
TIMEOUT_S = 1.0     # per Accessibility call to the app, so a hung app cannot hang a click
BUDGET_S = 2.0      # for the whole lookup


def _ax():
    import ApplicationServices
    return ApplicationServices


def trusted(prompt: bool = False) -> bool:
    """Whether this process may use the Accessibility API. prompt: macOS shows its dialog (once per
    app launch at most, and never again once the user answered) with a button to System Settings."""
    try:
        A = _ax()
        if not prompt:
            return bool(A.AXIsProcessTrusted())
        return bool(A.AXIsProcessTrustedWithOptions({A.kAXTrustedCheckOptionPrompt: True}))
    except Exception:   # noqa: BLE001
        return False


def window_count(pid: int) -> int:
    """How many ordinary windows pid owns on any Space (CoreGraphics: no permission needed for the
    count, only for the titles). Decides whether asking for Accessibility is worth it."""
    try:
        from Quartz import (CGWindowListCopyWindowInfo, kCGNullWindowID, kCGWindowListExcludeDesktopElements,
                            kCGWindowListOptionAll)
        infos = CGWindowListCopyWindowInfo(kCGWindowListOptionAll | kCGWindowListExcludeDesktopElements, kCGNullWindowID) or []
    except Exception:   # noqa: BLE001
        return 0
    n = 0
    for w in infos:
        if w.get("kCGWindowOwnerPID") != pid or w.get("kCGWindowLayer") != 0:
            continue
        b = w.get("kCGWindowBounds") or {}
        if b.get("Height", 0) >= 100 and b.get("Width", 0) >= 100:
            n += 1
    return n


MAX_WINDOW_ID = 1000
_remote = []   # [the private function, or None when it is not there]


def _remote_token_function():
    if not _remote:
        try:
            import objc
            from Foundation import NSBundle
            found = {}
            bundle = NSBundle.bundleWithPath_("/System/Library/Frameworks/ApplicationServices.framework/Frameworks/HIServices.framework")
            # a Create function: its result is already retained (else every element leaks)
            objc.loadBundleFunctions(bundle, found, [("_AXUIElementCreateWithRemoteToken", b"^{__AXUIElement=}@", "",
                                                      {"retval": {"already_cfretained": True}})])
            _remote.append(found.get("_AXUIElementCreateWithRemoteToken"))
        except Exception:   # noqa: BLE001
            _remote.append(None)
    return _remote[0]


def _windows(pid: int, deadline: float) -> list:
    """pid's standard windows on every Space; AXWindows (this Space only) when the private
    function is missing. Stops at the deadline (a hung app answers nothing), and once it has as
    many as CoreGraphics counts."""
    A = _ax()
    create = _remote_token_function()
    if create is not None:
        try:
            from Foundation import NSData
            found, expected = [], window_count(pid)
            for number in range(MAX_WINDOW_ID):
                if time.monotonic() > deadline or (expected and len(found) >= expected):
                    break
                token = struct.pack("<iiiQ", pid, 0, 0x636F636F, number)   # pid, 0, 'coco', element id
                el = create(NSData.dataWithBytes_length_(token, len(token)))
                if el is None:
                    continue
                A.AXUIElementSetMessagingTimeout(el, 0.2)
                if _attr(el, "AXRole") == "AXWindow" and _attr(el, "AXSubrole") in ("AXStandardWindow", "AXDialog"):
                    found.append(el)
            if found:
                return found
        except Exception:   # noqa: BLE001
            pass
    app = A.AXUIElementCreateApplication(pid)
    A.AXUIElementSetMessagingTimeout(app, TIMEOUT_S)
    return list(_attr(app, "AXWindows") or [])


def _attr(el, name):
    err, value = _ax().AXUIElementCopyAttributeValue(el, name, None)
    return value if err == 0 else None


def _tabs(window, deadline: float) -> list:
    """The native tab buttons inside window, (title, element), looking only near the top."""
    found, todo, seen = [], [(window, 0)], 0
    while todo and seen < MAX_NODES and time.monotonic() < deadline:
        el, depth = todo.pop(0)
        seen += 1
        if _attr(el, "AXRole") == "AXTabGroup":
            for tab in _attr(el, "AXTabs") or _attr(el, "AXChildren") or []:
                title = _attr(tab, "AXTitle")
                if title and _attr(tab, "AXRole") in ("AXRadioButton", "AXButton"):
                    found.append((str(title), tab))
            continue
        if depth < MAX_DEPTH:
            todo.extend((c, depth + 1) for c in (_attr(el, "AXChildren") or []))
    return found


def _usable(hint: str) -> bool:
    """A hint long enough not to match everything: 3 characters, or 2 with CJK."""
    hint = hint.strip()
    return len(hint) >= 3 or (len(hint) >= 2 and any(ord(c) >= 0x2E80 for c in hint))


def raise_matching(pid: int, hints: list) -> bool:
    """Bring forward the window (selecting its tab when it is a native tab) of app pid whose title
    contains the first hint that any of them contains; earlier hints win. Nothing when the best
    match is in more than one window. True when one was raised. The caller activates the app afterwards (that switches the Space)."""
    hints = list(dict.fromkeys(h.strip().lower() for h in hints if isinstance(h, str) and _usable(h)))
    if not hints or not trusted():
        return False
    try:
        A = _ax()
        deadline = time.monotonic() + BUDGET_S
        best, tied = None, set()   # best: (score, window index, window, tab); tied: window indexes at that score
        for index, window in enumerate(_windows(pid, deadline)):
            candidates = [(str(_attr(window, "AXTitle") or ""), None)] + _tabs(window, deadline)
            for title, tab in candidates:
                low = title.lower()
                for i, hint in enumerate(hints):
                    if hint in low:
                        # earlier hint first; a tab over its window (its title is the tab's anyway)
                        score = (len(hints) - i) * 2 + (1 if tab is not None else 0)
                        if best is None or score > best[0]:
                            best, tied = (score, index, window, tab), {index}
                        elif score == best[0]:
                            tied.add(index)
                        break
        # Two windows with the same best match (two shells in the session's folder, the folder in a
        # plain shell's title): raising either may be the wrong one, so none is
        if best is None or len(tied) > 1:
            return False
        _, _, window, tab = best
        if _attr(window, "AXMinimized"):
            A.AXUIElementSetAttributeValue(window, "AXMinimized", False)
        if tab is not None:
            A.AXUIElementPerformAction(tab, "AXPress")
            time.sleep(0.05)   # the tab switch settles before the raise
        A.AXUIElementPerformAction(window, "AXRaise")
        A.AXUIElementSetAttributeValue(window, "AXMain", True)
        return True
    except Exception:   # noqa: BLE001
        return False
