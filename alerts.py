"""What the menu bar icon, the menu and the notifications know about each session (Alerts).
Split out of app.py."""

from __future__ import annotations

import json
import threading
import time
from i18n import tr

SESSION_EXPIRE_S = 30 * 60   # the firmware's SESSION_EXPIRE_MS


class Alerts:
    """The firmware's syncMood / isAlerting, simplified: a session is waiting when its main agent or
    one of its subagents waits, failing when its main agent errored. Colours the icon, and keeps
    what the menu and the notifications say about each session (label, agent, where it runs: the
    "x" fields hook.py adds for the desktop); the firmware's own hold and expiry details may make
    the two disagree for a moment. on_urgent(sid, level) fires when a session becomes waiting or
    failing (not while it stays so)."""

    def __init__(self, on_change, on_urgent=None) -> None:
        self.sessions: dict = {}
        self.feed: list = []             # recent global live events for the Command Deck feed
        self.pulse_events: list = []     # (at_ms, state) over the last 15 minutes for activity pulse bars
        self.tool_counts: dict = {}      # tool name -> call count in this app run
        self.total_calls: int = 0
        self.completed_turns: int = 0
        self.lock = threading.Lock()
        self.on_change = on_change
        self.on_urgent = on_urgent
        self.last = (None, 0, 0)

    @staticmethod
    def level_of(s: dict):
        if s["quiet"]:
            return None
        if s["own"] == "error":
            return "error"
        if s["own"] == "waiting" or "waiting" in s["followers"].values():
            return "waiting"
        return None

    def add(self, line: str, replay: bool = False) -> bool:
        """Applies one line. With replay (the burst the daemon sends a new subscriber), a line equal to
        the one this session or follower already stands on is the same event again: it changes
        nothing and returns False, so the caller does not pass it on to be counted twice."""
        try:
            obj = json.loads(line)
        except ValueError:
            return True
        if not isinstance(obj, dict):
            return True
        # Anything can arrive on the daemon's port: a field of the wrong type drops the line, never the thread
        session = obj.get("session")
        if session is not None and not isinstance(session, (str, int)):
            return True
        for key in ("agent", "state", "name", "title", "src", "tool"):
            if obj.get(key) is not None and not isinstance(obj[key], str):
                return True
        sid = str(session or "default")
        if replay:
            with self.lock:
                known = self.sessions.get(sid)
                agent = obj.get("agent")
                if known is not None and line == (known["raw_followers"].get(agent) if agent else known["raw_main"]):
                    return False
        became = None
        now_ms = int(time.time() * 1000)
        event = str(obj.get("event") or "")
        with self.lock:
            if obj.get("end"):
                old = self.sessions.pop(sid, None)
                if old:
                    self.feed = (self.feed + [{
                        "at_ms": now_ms, "sid": sid, "src": old.get("src") or "",
                        "title": self.label(old), "state": "idle", "event": "SessionEnd",
                        "tool": "", "detail": tr("会话已结束"),
                    }])[-60:]
            else:
                s = self.sessions.setdefault(sid, {"id": sid, "own": "idle", "followers": {}, "quiet": False, "name": "",
                                                   "title": "", "src": "", "tool": "", "detail": "", "x": None,
                                                   "since": time.monotonic(), "since_ms": now_ms, "at_ms": now_ms,
                                                   "ctx": None, "tps": None, "raw_main": None, "raw_followers": {},
                                                   "history": [], "timeline": [], "tps_hist": []})
                before = self.level_of(s)
                s["at"] = time.monotonic()
                s["at_ms"] = now_ms
                for key in ("name", "title", "src"):
                    if obj.get(key):
                        s[key] = str(obj[key])
                agent = obj.get("agent")
                if agent:
                    if obj.get("gone"):
                        s["followers"].pop(agent, None)
                        s["raw_followers"].pop(agent, None)
                    else:
                        s["followers"][agent] = obj.get("state")
                        s["raw_followers"][agent] = line
                    self.feed = (self.feed + [{
                        "at_ms": now_ms, "sid": sid, "src": s.get("src") or "",
                        "title": self.label(s), "state": obj.get("state") or "working",
                        "event": "SubagentStop" if obj.get("gone") else (event or "SubagentStart"),
                        "tool": "", "detail": tr("子代理 #{0}", agent) + (tr(" 已完成") if obj.get("gone") else tr(" 启动")),
                        "agent": agent, "gone": bool(obj.get("gone")),
                    }])[-60:]
                else:
                    state = obj.get("state") or s["own"]
                    tool = str(obj.get("tool") or "")
                    prev_state, prev_tool, prev_detail = s["own"], s["tool"], s["detail"]
                    if state != s["own"]:
                        s["since"] = time.monotonic()
                        s["since_ms"] = now_ms
                    s["own"] = state
                    s["quiet"] = bool(obj.get("quiet"))
                    s["tool"] = tool
                    s["raw_main"] = line
                    detail = ""
                    if isinstance(obj.get("x"), dict):
                        x = obj["x"]
                        s["x"] = x
                        ctx = x.get("ctx")
                        if isinstance(ctx, (int, float)) and not isinstance(ctx, bool) and ctx > 0:
                            s["ctx"] = int(ctx)
                        tps = x.get("tps")
                        if isinstance(tps, (int, float)) and not isinstance(tps, bool) and tps > 0:
                            s["tps"] = float(tps)
                            if not s["tps_hist"] or s["tps_hist"][-1] != float(tps):
                                s["tps_hist"] = (s["tps_hist"] + [float(tps)])[-12:]
                        if isinstance(x.get("detail"), str) and x["detail"].strip():
                            detail = x["detail"].strip()[:64]
                    if event == "BackgroundTask" and not detail:
                        detail = tr("后台任务运行中")
                    s["detail"] = detail if (tool or detail) else ("" if state in ("idle", "done", "sleeping") else prev_detail)

                    # Timeline points for the 15-minute color ribbon
                    if not s["timeline"] or s["timeline"][-1]["state"] != state or (now_ms - s["timeline"][-1]["at_ms"] > 25_000):
                        s["timeline"] = (s["timeline"] + [{"at_ms": now_ms, "state": state}])[-60:]

                    # Activity counters & pulse bucket
                    if event == "PreToolUse" or (tool and (tool != prev_tool or detail != prev_detail)):
                        self.total_calls += 1
                        if tool:
                            self.tool_counts[tool] = self.tool_counts.get(tool, 0) + 1
                    if state == "done" and prev_state != "done":
                        self.completed_turns += 1
                    cutoff = now_ms - 15 * 60 * 1000
                    self.pulse_events = [p for p in self.pulse_events if p[0] >= cutoff] + [[now_ms, state]]
                    if len(self.pulse_events) > 400:
                        self.pulse_events = self.pulse_events[-400:]

                    # History & global live feed (skip quiet ack repeats)
                    changed = (state != prev_state or (tool and tool != prev_tool) or (detail and detail != prev_detail)
                               or not s["history"])
                    if changed:
                        entry = {"at_ms": now_ms, "state": state, "tool": tool, "detail": s["detail"], "event": event}
                        s["history"] = (s["history"] + [entry])[-12:]
                        if not obj.get("quiet"):
                            self.feed = (self.feed + [{
                                "at_ms": now_ms, "sid": sid, "src": s.get("src") or "",
                                "title": self.label(s), "state": state, "event": event,
                                "tool": tool, "detail": s["detail"], "tps": s.get("tps"),
                            }])[-60:]
                after = self.level_of(s)
                if after and after != before:
                    became = after
        self.refresh()
        if became and self.on_urgent is not None:
            self.on_urgent(sid, became)
        return True

    def get(self, sid: str) -> dict | None:
        with self.lock:
            s = self.sessions.get(sid)
            return dict(s) if s else None

    def listing(self) -> list:
        """Sessions in arrival order with their level, for the menu."""
        now = time.monotonic()
        with self.lock:
            return [{**s, "level": self.level_of(s)} for s in self.sessions.values() if now - s["at"] <= SESSION_EXPIRE_S]

    def snapshot(self) -> dict:
        """Current active sessions, recent live event feed, pulse events and counters for a newly
        opened Command Deck window (without reconnecting the daemon socket and disturbing the pet)."""
        now = time.monotonic()
        now_ms = int(time.time() * 1000)
        cutoff = now_ms - 15 * 60 * 1000
        replay = []
        meta = {}
        with self.lock:
            for sid, s in self.sessions.items():
                if now - s["at"] > SESSION_EXPIRE_S:
                    continue
                if s.get("raw_main"):
                    replay.append(s["raw_main"])
                for fline in (s.get("raw_followers") or {}).values():
                    replay.append(fline)
                meta[sid] = {
                    "since_ms": s.get("since_ms"),
                    "at_ms": s.get("at_ms"),
                    "ctx": s.get("ctx"),
                    "tps": s.get("tps"),
                    "detail": s.get("detail") or "",
                    "history": list(s.get("history") or ()),
                    "timeline": [pt for pt in (s.get("timeline") or ()) if pt.get("at_ms", 0) >= cutoff],
                    "tps_hist": list(s.get("tps_hist") or ()),
                }
            feed = list(self.feed[-40:])
            pulse = [p for p in self.pulse_events if p[0] >= cutoff]
            stats_out = {
                "total_calls": self.total_calls,
                "completed_turns": self.completed_turns,
                "tool_counts": dict(self.tool_counts),
                "pulse": pulse,
            }
        return {"replay": replay, "meta": meta, "feed": feed, "stats": stats_out}

    @staticmethod
    def label(s: dict) -> str:
        return s.get("title") or s.get("name") or s.get("id") or "?"

    def summary(self) -> tuple:
        """(level, sessions, waiting): level is None, "waiting" or "error"."""
        now = time.monotonic()
        level, count, waiting = None, 0, 0
        with self.lock:
            for sid, s in list(self.sessions.items()):
                if now - s["at"] > SESSION_EXPIRE_S:
                    del self.sessions[sid]
                    continue
                count += 1
                mine = self.level_of(s)
                if mine == "error":
                    level = "error"
                elif mine == "waiting":
                    waiting += 1
                    level = level or "waiting"
        return level, count, waiting

    def refresh(self) -> None:
        current = self.summary()
        if current != self.last:
            self.last = current
            self.on_change(current)
