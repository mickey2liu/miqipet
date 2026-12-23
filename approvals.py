"""Permission requests a CLI put to the app (hook.py's ask_desktop: Claude Code's PermissionRequest
hook, run with --ask), answered from the menu, the pet or the Command Deck.

The hook connects to the control port (control.py), sends `<token> ask {json}` and waits on that
connection: one line `{"behavior": "allow" | "deny", "always": bool}` is the user's choice, the
connection closed without a line is "no decision" and the CLI's own prompt decides. That prompt is on
screen the whole time (the CLI does not wait for the hook to show it), so a request here is only ever
a second place to answer from: it goes away, unanswered, as soon as the session moves on.

Nothing is decided for the user: off in the preferences, too many at once, the app quitting, a
request older than the hook waits for, are all "no decision".
"""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import TYPE_CHECKING

from applog import log
from i18n import tr

if TYPE_CHECKING:
    from app import DesktopApp


MAX_PENDING = 8
ASK_MAX_S = 600          # hook.py gives up after ASK_WAIT_S (580); the hook entry's timeout is 600
LATE_PRETOOLUSE_S = 2.0  # the request's own PreToolUse is an async hook and may land after the request
# A main agent's line with one of these means its subagents' requests are over too
SESSION_MOVED_ON = ("Stop", "StopFailure", "UserPromptSubmit", "SessionEnd", "Interrupt")


class Approvals:
    def __init__(self, app: DesktopApp) -> None:
        self.app = app
        self.lock = threading.Lock()
        self.pending: dict = {}   # id -> {"id", "conn", "session", "src", "tool", "detail", "agent", "always", "at"}
        self.seq = 0

    # ── from the control port ──

    def ask(self, conn: socket.socket, text: str) -> None:
        """A request from hook.py; conn is ours to answer and close."""
        try:
            req = json.loads(text)
        except ValueError:
            req = None
        fields = ("session", "src", "tool", "detail", "agent", "always")
        if not isinstance(req, dict) or not all(isinstance(req.get(k, ""), str) for k in fields) or not req.get("session") or not req.get("tool"):
            self._close(conn)
            return
        if not self.app.prefs["approve"] or self.app.quitting:
            self._close(conn)
            return
        with self.lock:
            if len(self.pending) >= MAX_PENDING:
                entry = None
            else:
                self.seq += 1
                entry = {"id": str(self.seq), "conn": conn, "at": time.monotonic(),
                         "session": req["session"][:16], "src": req.get("src", "")[:4], "tool": req["tool"][:32],
                         "detail": req.get("detail", "")[:200], "agent": req.get("agent", "")[:16],
                         "always": req.get("always", "")[:80]}
                self.pending[entry["id"]] = entry
        if entry is None:
            self._close(conn)
            return
        log(f"approval {entry['id']} asked: {entry['tool']} by {entry['src']} {entry['session']}")   # never the command
        self.app.approvals_changed()

    # ── from the menu ──

    def decide(self, ask_id: str, choice: str) -> None:
        """choice: "allow", "always" (allow, and keep the rule the CLI suggested) or "deny". Anything
        else leaves the request waiting: an answer is only ever what the user picked."""
        if choice not in ("allow", "always", "deny"):
            log(f"approval {ask_id}: unknown choice {choice!r} ignored")
            return
        with self.lock:
            entry = self.pending.pop(str(ask_id), None)
        if entry is None:
            self.app.approvals_changed()
            return   # answered in the terminal meanwhile
        answer = {"behavior": "deny" if choice == "deny" else "allow", "always": choice == "always" and bool(entry["always"])}
        sent = True
        try:
            entry["conn"].settimeout(1.0)
            entry["conn"].sendall((json.dumps(answer) + "\n").encode("utf-8"))
        except OSError:
            sent = False   # the hook is gone: the terminal answered, or the CLI ended
        self._close(entry["conn"])
        log(f"approval {entry['id']} {choice}{'' if sent else ' (too late, the hook is gone)'}")
        word = {"allow": tr("已允许"), "always": tr("已始终允许"), "deny": tr("已拒绝")}[choice]
        text = f"{word} {entry['tool']}" if sent else tr("终端里已经处理过了")
        self.app.pet_toast(text)
        self.app.deck_toast(text)
        self.app.approvals_changed()

    def listing(self) -> list:
        """What waits for an answer, oldest first; without the connections."""
        self.sweep()
        with self.lock:
            return [{k: v for k, v in e.items() if k != "conn"} for e in self.pending.values()]

    # ── going away unanswered ──

    def seen(self, line: str) -> None:
        """Every line of the daemon's stream (daemon_link): a request is over once its session, or its
        subagent, does anything but wait. The CLI does not end the hook when the user answers in the
        terminal, so this is what tells."""
        if not self.pending:
            return
        try:
            obj = json.loads(line)
        except ValueError:
            return
        if not isinstance(obj, dict):
            return
        sid = str(obj.get("session") or "default")
        agent = obj.get("agent") or ""
        event = str(obj.get("event") or "")
        state = obj.get("state")
        now = time.monotonic()
        gone = []
        with self.lock:
            for e in self.pending.values():
                if e["session"] != sid:
                    continue
                late = event == "PreToolUse" and now - e["at"] < LATE_PRETOOLUSE_S
                if obj.get("end"):
                    gone.append(e)
                elif agent:   # a subagent's line: only its own requests
                    if e["agent"] == agent and (obj.get("gone") or (state != "waiting" and not late)):
                        gone.append(e)
                elif e["agent"]:
                    if event in SESSION_MOVED_ON:
                        gone.append(e)
                elif state != "waiting" and not late:
                    gone.append(e)
            for e in gone:
                self.pending.pop(e["id"], None)
        self._dropped(gone, "the session moved on")

    def sweep(self) -> None:
        """Requests whose hook is gone (the CLI ended, or its hook timed out), and the ones older
        than a hook waits."""
        now = time.monotonic()
        gone = []
        with self.lock:
            for e in list(self.pending.values()):
                if now - e["at"] > ASK_MAX_S or not self._open(e["conn"]):
                    gone.append(self.pending.pop(e["id"]))
        self._dropped(gone, "the hook is gone")

    def drop_all(self) -> None:
        """The app is quitting, or the preference was turned off: the terminal decides."""
        with self.lock:
            gone, self.pending = list(self.pending.values()), {}
        self._dropped(gone, "closed")

    def _dropped(self, gone: list, why: str) -> None:
        if not gone:
            return
        for e in gone:
            self._close(e["conn"])
            log(f"approval {e['id']} dropped: {why}")
        self.app.approvals_changed()

    @staticmethod
    def _open(conn: socket.socket) -> bool:
        """Whether the hook still holds its end. It sends nothing after the request: a readable
        connection is a closed one."""
        try:
            conn.setblocking(False)
            return conn.recv(1, socket.MSG_PEEK) != b""
        except BlockingIOError:
            return True
        except OSError:
            return False

    @staticmethod
    def _close(conn: socket.socket) -> None:
        try:
            conn.close()
        except OSError:
            pass
