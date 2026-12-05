"""System notifications and the alert sound for a session that waits for the user or failed.

macOS, frozen app: UserNotifications (UNUserNotificationCenter, needs a bundle). A click on the
notification calls back with the session id, and the app jumps to it (jump.py). In a checkout
(no bundle) the fallback is `osascript -e 'display notification'`: shown, not clickable.
Windows: the tray icon's notify() (pystray), not clickable either.
Linux: the Qt tray icon's message (desktop_linux.QtTray.notify; a click jumps to the session), or
notify-send on a desktop with no tray.
Sound: macOS NSSound (a system sound by name), Windows winsound, Linux the desktop's "message" sound
(desktop_linux.beep).
"""

import subprocess
import sys
import threading

CATEGORY = "miqipet.session"
SOUND_NAME = "Glass"   # /System/Library/Sounds


class Notifier:
    def __init__(self, on_click, log, tray=None) -> None:
        self.on_click = on_click   # (session id) -> None, on a thread
        self.log = log
        self.tray = tray
        self.center = None
        self.delegate = None
        self.ok = False
        self.status = "unknown"    # what the system says about our notifications: granted / denied / unknown
        if sys.platform == "darwin":
            self._setup_mac()

    # ── macOS ──

    def _setup_mac(self) -> None:
        import core
        if not core.FROZEN:
            return   # UNUserNotificationCenter aborts without a bundle; the checkout shows via osascript
        try:
            import objc
            from Foundation import NSObject
            from UserNotifications import (UNAuthorizationOptionAlert, UNAuthorizationOptionSound,
                                           UNUserNotificationCenter)
        except Exception as e:   # noqa: BLE001  framework missing in this build
            self.log(f"notify: no UserNotifications: {e}")
            return
        owner = self

        class _Delegate(NSObject):
            def userNotificationCenter_didReceiveNotificationResponse_withCompletionHandler_(self, center, response, handler):
                try:
                    sid = response.notification().request().content().userInfo().get("session")
                    if sid:
                        threading.Thread(target=owner.on_click, args=(str(sid),), name="notify-click", daemon=True).start()
                finally:
                    handler()

            def userNotificationCenter_willPresentNotification_withCompletionHandler_(self, center, notification, handler):
                handler(1 << 2 | 1 << 3)   # UNNotificationPresentationOptionBanner | List: show even while in front

        try:
            self.center = UNUserNotificationCenter.currentNotificationCenter()
            self.delegate = _Delegate.alloc().init()
            self.center.setDelegate_(self.delegate)

            def granted(ok, error) -> None:   # same rule as added() below: None, and never raise
                try:
                    self.ok = bool(ok)
                    if error is not None:
                        self.log(f"notify: permission: {error}")
                    self.refresh()
                except Exception:   # noqa: BLE001
                    pass

            self._granted = granted
            self._options = UNAuthorizationOptionAlert | UNAuthorizationOptionSound
            self.center.requestAuthorizationWithOptions_completionHandler_(self._options, granted)
        except Exception as e:   # noqa: BLE001
            self.log(f"notify: {e}")
            self.center = None

    def refresh(self) -> None:
        """Asks the system again whether we may notify (the user changes it in System Settings while
        the app runs); the answer lands in self.status a moment later."""
        if self.center is None:
            return

        def settings(s) -> None:   # None, and never raise: see added() below
            try:
                code = int(s.authorizationStatus())   # 0 not asked yet, 1 denied, 2 authorized, 3 provisional, 4 ephemeral
                self.status = "denied" if code == 1 else "granted" if code >= 2 else "unknown"
            except Exception:   # noqa: BLE001
                pass

        try:
            self.center.getNotificationSettingsWithCompletionHandler_(settings)
        except Exception as e:   # noqa: BLE001
            self.log(f"notify: settings: {e}")

    def request(self) -> None:
        """Asks for permission again: the system only shows its dialog while it has not been answered."""
        if self.center is None:
            return
        try:
            self.center.requestAuthorizationWithOptions_completionHandler_(self._options, self._granted)
        except Exception as e:   # noqa: BLE001
            self.log(f"notify: {e}")

    def _mac(self, title: str, body: str, session: str) -> None:
        if self.center is not None:
            try:
                from UserNotifications import UNMutableNotificationContent, UNNotificationRequest
                content = UNMutableNotificationContent.alloc().init()
                content.setTitle_(title)
                content.setBody_(body)
                content.setUserInfo_({"session": session})
                content.setCategoryIdentifier_(CATEGORY)
                request = UNNotificationRequest.requestWithIdentifier_content_trigger_(f"{CATEGORY}.{session}", content, None)
                # The handler must return None and must not raise: PyObjC turns anything else into an
                # Objective-C exception on a dispatch queue, which aborts the whole app (a lambda
                # that returned False would crash on the first notification)
                def added(error) -> None:
                    try:
                        if error is not None:
                            self.log(f"notify: {error}")
                    except Exception:   # noqa: BLE001
                        pass

                self.center.addNotificationRequest_withCompletionHandler_(request, added)
                return
            except Exception as e:   # noqa: BLE001
                self.log(f"notify: {e}")
        script = f'display notification {_as(body)} with title {_as(title)}'
        try:
            subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as e:
            self.log(f"notify: osascript: {e}")

    # ── public ──

    def show(self, title: str, body: str, session: str) -> None:
        if sys.platform == "darwin":
            self._mac(title, body, session)
        elif sys.platform.startswith("linux"):
            try:
                import desktop_linux
                shown = self.tray is not None and self.tray.notify(title, body, session, self.on_click)
                if not shown and not desktop_linux.notify_send(title, body):
                    self.log("notify: no tray and no notify-send to show it with")
            except Exception as e:   # noqa: BLE001
                self.log(f"notify: {e}")
        elif self.tray is not None and getattr(self.tray, "icon", None) is not None:
            try:
                self.tray.icon.notify(body, title)
            except Exception as e:   # noqa: BLE001
                self.log(f"notify: {e}")

    def sound(self) -> None:
        try:
            if sys.platform == "darwin":
                from PyObjCTools import AppHelper

                def play():   # AppKit's: on the main thread (this is called from the daemon thread)
                    try:
                        from AppKit import NSSound
                        s = NSSound.soundNamed_(SOUND_NAME)
                        if s is not None:
                            s.play()
                    except Exception as e:   # noqa: BLE001
                        self.log(f"notify: sound: {e}")

                AppHelper.callAfter(play)
            elif sys.platform == "win32":
                import winsound
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            elif sys.platform.startswith("linux"):
                import desktop_linux
                desktop_linux.beep()
        except Exception as e:   # noqa: BLE001
            self.log(f"notify: sound: {e}")


def _as(text: str) -> str:
    """An AppleScript string literal."""
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
