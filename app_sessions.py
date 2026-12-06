"""The sessions' part of DesktopApp: jumping to a session's terminal, notifications, and ending sessions whose CLI is gone.

A mixin of app.DesktopApp: the methods use the state its __init__ sets up."""

import os
import re
import sys
import time

from appdefs import LINUX, NOTIFY_AGAIN_S
from applog import log
import core
import hardware
from screens import on_main_thread
from i18n import tr

if LINUX:
    import desktop_linux   # no Qt at import


class SessionsMixin:
    # ── jumping to a session's terminal, notifications ──

    def jump_to(self, sid: str, x: dict | None = None, source: str = "menu") -> str | None:
        """Bring the terminal / IDE of session sid forward (jump.py). Returns None, or why not."""
        s = self.alerts.get(sid)
        x = x if isinstance(x, dict) else (s or {}).get("x")
        self.acknowledge(s)
        import jump
        already = self.terminal_in_front(x)   # nothing will visibly change: say so on the pet
        hints = [str(s.get(k)) for k in ("title", "name") if s and s.get(k)]   # what its window title may show
        why = jump.jump(x, hints, precise=self.prefs["precise_jump"])
        note = isinstance(why, jump.Note)   # the app came forward, not the exact window (no 辅助功能 permission)
        if note:
            log(f"jump to {sid}: {why}")
            if source == "pet":
                self.pet_toast(why)
            elif source == "deck":
                self.deck_toast(why)
        elif why:
            log(f"jump to {sid}: {why}")
            if source == "pet":
                self.pet_toast(why)
            elif source == "deck":
                self.deck_toast(why)
            elif self.notifier is not None and self.prefs["notify"]:
                self.notifier.show("MiqiPet", why, sid)
        elif already and source == "pet":
            self.pet_toast(tr("{0} 已经在最前面了", jump.describe(x) or tr("它")))
        elif already and source == "deck":
            self.deck_toast(tr("{0} 已经在最前面了", jump.describe(x) or tr("它")))
        return why

    def acknowledge(self, s: dict | None) -> None:
        """The user clicked a session that failed: they have seen it. An agent that stops on an error
        sends nothing after it, so the alert would otherwise blink until the session expires (30
        minutes). The same state again, marked quiet: the creature keeps its error look, the frame,
        the pager and the menu bar icon stop alerting. Through the daemon, so a board hears it too,
        and with the session's labels, since this becomes the line a new subscriber is replayed."""
        if not s or s.get("own") != "error" or s.get("quiet"):
            return
        line = {"session": s["id"], "state": "error", "quiet": True}
        for key in ("name", "title", "src", "x"):
            if s.get(key):
                line[key] = s[key]
        import hardware
        if not hardware.send_line(line):
            log(f"acknowledge {s['id']}: no daemon")

    def on_urgent(self, sid: str, level: str) -> None:
        """A session just started waiting for the user, or failed: notify (and sound), unless its own
        terminal is the frontmost app (the user is looking at it) or the same thing was said a moment
        ago. Runs on the daemon thread."""
        p = self.prefs
        if not (p["notify"] or p["sound"]):
            return
        s = self.alerts.get(sid)
        if s is None:
            return
        now = time.monotonic()
        if now - self.notified.get((sid, level), -1e9) < NOTIFY_AGAIN_S:
            return
        self.notified[(sid, level)] = now
        if self.terminal_in_front(s.get("x")):
            return
        if p["sound"] and self.notifier is not None:
            self.notifier.sound()
        if p["notify"] and self.notifier is not None:
            who = {"CC": "Claude Code", "CX": "Codex", "OC": "OpenCode", "PI": "Pi", "DS": "DeepSeek", "WB": "WorkBuddy",
                   "CU": "Cursor", "QD": "Qoder", "AG": "Antigravity"}.get(s.get("src") or "", s.get("src") or "")
            title = tr("{0} 等你批准", who) if level == "waiting" else tr("{0} 出错了", who)
            if s["own"] != "waiting" and level == "waiting":
                title = tr("{0} 的子代理等你批准", who)
            body = self.alerts.label(s)
            folder = re.split(r"[\\/]", str((s.get("x") or {}).get("cwd") or "").rstrip("/\\"))[-1]   # Windows paths too
            if folder and not folder.startswith(body):   # name is the folder cut to 16 characters
                body += f" · {folder}"
            self.notifier.show(title.strip(), body + tr("（点一下回到它）") if sys.platform == "darwin" and core.FROZEN else body, sid)
            log(f"notified: {title.strip()} / {body}")

    @staticmethod
    def terminal_in_front(x) -> bool:
        """Whether the session's terminal / IDE is the frontmost app. Called from the daemon thread and
        js_api threads; NSWorkspace is asked on the main thread (on_main_thread)."""
        if LINUX and isinstance(x, dict):
            return desktop_linux.terminal_in_front(x)
        if sys.platform != "darwin" or not isinstance(x, dict) or "." not in str(x.get("term") or ""):
            return False

        def front_id():
            from AppKit import NSWorkspace
            front = NSWorkspace.sharedWorkspace().frontmostApplication()
            return front.bundleIdentifier() if front is not None else None

        try:
            if on_main_thread(front_id) != x["term"]:
                return False
        except Exception:   # noqa: BLE001
            return False
        if x.get("hc"):   # Herdr in front: is it showing this session's pane, or another tab's?
            import jump
            return jump.herdr_focused(str(x["hc"])) is not False
        return True

    def end_dead_sessions(self) -> None:
        """A session whose CLI process is gone without a SessionEnd (the terminal was closed, the CLI
        was killed) is ended here, instead of sitting there until it expires (30 minutes). Only the
        sessions hook.py marked "live": their pid is the CLI's own and the session ends with it (not
        an app that hosts many conversations). The goodbye goes through the daemon, like SessionEnd:
        the pet, the Command Deck and a board all drop it. POSIX only: on Windows os.kill(pid, 0)
        would end the process."""
        if os.name != "posix":
            return
        for s in self.alerts.listing():
            x = s.get("x")
            pid = x.get("pid") if isinstance(x, dict) and x.get("live") else None
            if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 1:
                continue
            try:
                os.kill(pid, 0)
                continue
            except ProcessLookupError:
                pass
            except OSError:
                continue   # not ours to signal: it is there
            log(f"session {s['id']}: its process ({pid}) is gone, ending it")
            if not hardware.send_line({"state": "idle", "event": "ProcessGone", "session": s["id"], "end": True}):
                log(f"session {s['id']}: no daemon to tell")

    def on_alert_change(self, summary) -> None:
        if self.tray is not None:
            self.tray.set_level(summary[0])
