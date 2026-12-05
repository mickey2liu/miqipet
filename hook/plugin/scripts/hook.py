#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
# The 3.12 above is only what `uv run` picks (same as daemon.py); the code itself
# must stay runnable on Python 3.9: hook.sh falls back to the system python3 and
# hooks-dsh.json runs `python3 hook.py` directly. No 3.10+ syntax or stdlib here.
"""MiqiPet hook — maps CLI hook events to ESP32 states via TCP.

Receives hook JSON on stdin (from Claude Code / Codex CLI / WorkBuddy /
DeepSeek Harness / Cursor / Qoder / Antigravity), looks up the event in EVENT_TO_STATE, then opens a
short TCP connection to the daemon and sends a single NDJSON line tagged with
the session it came from. On SessionStart, spawns the daemon detached if it is
not already running. Pure stdlib (no third-party deps) so uv run is fast
(~80-200ms cached), and it runs on the python3 macOS ships (3.9): hook.sh next
to this file falls back to that when uv is not on PATH, and DeepSeek Harness
uses it directly (uv cannot init its cache in that sandbox).

Pass "codex", "dsh", "cursor", "qoder" or "antigravity" as argv[1] from those hook
configs (Cursor's, Qoder's and Antigravity's entries are written by tools/cursor_hooks.py,
tools/qoder_hooks.py and tools/antigravity_hooks.py; Qoder's payload is Claude Code's;
Antigravity's has no event name, so its entries add it as argv[2]); otherwise the source is
WorkBuddy or Claude Code, told apart by environment. Cursor hooks are
synchronous, so this must never write to stdout: an empty reply lets the
action through, anything else is parsed as the hook's decision.

The one thing ever written to stdout is Claude Code's answer to a permission request, and only
when hooks.json runs this with --ask (its PermissionRequest entry, the only one that is not
async): the desktop app is asked, and what the user chose there is printed as the hook's decision
(see ask_desktop). No app, no answer, any error: nothing is printed and the CLI's own prompt,
which is on screen the whole time, decides.
"""

from __future__ import annotations  # `int | None` on the python3 macOS ships

import hashlib
import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

# The port alone, written by daemons from before daemon.port (see read_endpoint)
LEGACY_PORTFILE = Path(tempfile.gettempdir()) / "miqipet.port"
LOGFILE = Path(tempfile.gettempdir()) / "miqipet-daemon.log"
LOG_MAX_BYTES = 1024 * 1024   # moved to miqipet-daemon.log.1 when a daemon is started over it
DAEMON = Path(__file__).parent / "daemon.py"

EVENT_TO_STATE = {
    "SessionStart":       "idle",
    "UserPromptSubmit":   "thinking",
    "PreInvocation":      "thinking",    # Antigravity: the model is about to be called
    "PreToolUse":         "working",
    "PostToolUse":        "working",
    "PostToolUseFailure": "working",     # Claude Code, Cursor; e.g. `diff` exiting 1, the agent carries on
    "Notification":       "waiting",     # Claude Code only
    "Stop":               "done",
    "StopFailure":        "error",       # Claude Code, Cursor, Antigravity
    "BackgroundTask":     "working",     # Antigravity: Stop while background script/task still runs (fullyIdle=false)
    "PermissionRequest":  "waiting",
    "PreCompact":         "thinking",
    "PostCompact":        "working",
    "Interrupt":          "idle",        # Codex, Cursor, Antigravity
    "SessionEnd":         "idle",
    "SubagentStart":      "thinking",    # only ever drives a follower, see main()
    "SubagentStop":       "done",
}

# Cursor's own event names, renamed to the ones above. Cursor has no event for
# a pending approval or for the end of a compaction, and its subagentStop
# doesn't say which subagent ended, so it gets no followers.
CURSOR_EVENTS = {
    "sessionStart":       "SessionStart",
    "beforeSubmitPrompt": "UserPromptSubmit",
    "preToolUse":         "PreToolUse",
    "postToolUse":        "PostToolUse",
    "postToolUseFailure": "PostToolUseFailure",
    "preCompact":         "PreCompact",
    "stop":               "Stop",
    "sessionEnd":         "SessionEnd",
}
CURSOR_STOPS = {"aborted": "Interrupt", "error": "StopFailure"}

# Claude Code also notifies when a finished turn sits idle or auth succeeds;
# neither is something pending. Payloads without a type keep meaning waiting.
WAITING_NOTIFICATIONS = {"permission_prompt", "elicitation_dialog"}

SOURCES = {"codex": "CX", "dsh": "DS", "cursor": "CU", "qoder": "QD", "antigravity": "AG"}   # argv[1] -> src

MAX_DEVICE_FOLLOWERS = 12  # MAX_FOLLOWERS in the firmware; older goodbyes have nothing to remove

# What sits between this hook and the CLI that ran it: the shells of the hook command, uv, Python
WRAPPERS = ("sh", "bash", "zsh", "dash", "ksh", "fish", "env", "uv", "uvx")
# One process per session, gone when the session is: the desktop app drops a session whose process
# died ("x.live"). Not the tools a long-lived app hosts (its process outlives every conversation,
# or, WorkBuddy's, ends with each turn)
LIVE_SOURCES = ("CC", "CX")

ASK_WAIT_S = 580   # under the 600 s timeout of the PermissionRequest entry in hooks.json
# Answered with an updatedInput only the CLI's own dialog can build (the picked option, the plan)
TERMINAL_ONLY_TOOLS = ("AskUserQuestion", "ExitPlanMode")
FINISHED_TASKS = ("completed", "failed", "killed", "cancelled", "canceled", "stopped", "done")


def cursor_event(payload: dict) -> str | None:
    event = CURSOR_EVENTS.get(payload.get("hook_event_name", ""))
    if event == "Stop":
        return CURSOR_STOPS.get(payload.get("status"), "Stop")
    if event == "PostToolUseFailure" and payload.get("is_interrupt"):
        return None  # the user cancelled; stop follows with status aborted
    return event


def antigravity_event(payload: dict, name: str) -> str:
    """Antigravity's older payloads omitted the event name, so the hook entry passes it in argv[2].
    On Stop: error / terminationReason=ERROR is StopFailure; fullyIdle=False means a background
    task or script is still running so stay working instead of done; USER_CANCELED is Interrupt."""
    name = name or str(payload.get("hookEventName") or "")
    if name == "Stop":
        reason = str(payload.get("terminationReason") or "")
        if payload.get("error") or reason == "ERROR":
            return "StopFailure"
        if payload.get("fullyIdle") is False:
            return "BackgroundTask"
        if reason == "USER_CANCELED":
            return "Interrupt"
    return name


def payload_cwd(payload: dict, source: str) -> str:
    """The session's working directory. User-level hooks do not run in the project (Cursor's from
    ~/.cursor, Antigravity's from <project>/.agents), so those two name the workspace instead."""
    if source == "cursor":
        roots = payload.get("workspace_roots") or []
        return (roots[0] if roots else "") or os.environ.get("CURSOR_PROJECT_DIR") or os.getcwd()
    if source == "antigravity":
        roots = payload.get("workspacePaths") or []
        return (roots[0] if roots else "") or os.getcwd()
    return payload.get("cwd") or os.getcwd()


def tail_lines(path: str, limit: int = 256 * 1024) -> list[str]:
    """Last lines of a possibly huge JSONL file, newest first."""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, size - limit))
        lines = f.read().decode("utf-8", errors="replace").splitlines()
    return (lines[1:] if size > limit else lines)[::-1]


# The Qoder app's own database (macOS, Qoder 0.5.6): chat_sessions has the title it shows in its
# sidebar, keyed by the same session_id the hooks get. qodercli sessions are not in it: no title.
QODER_DBS = [Path.home() / "Library" / "Application Support" / "com.qoder.app.stable" / "main.sqlite"]


def qoder_title(session_id: str) -> str | None:
    import sqlite3
    for db in QODER_DBS:
        if not db.is_file():
            continue
        try:
            con = sqlite3.connect(f"{db.as_uri()}?mode=ro", uri=True, timeout=0.2)
            try:
                row = con.execute("select title from chat_sessions where session_id = ?", (session_id,)).fetchone()
            finally:
                con.close()
        except sqlite3.Error:
            continue
        if row and row[0]:
            return str(row[0])
    return None


def transcript_tail(payload: dict, source: str) -> list[str]:
    """The end of the session's transcript (Claude Code's JSONL, and the tools that write the same),
    newest line first; read once per hook run, for the title and for the token numbers."""
    if source in ("cursor", "antigravity", "codex") or not payload.get("transcript_path"):
        return []
    try:
        return tail_lines(payload["transcript_path"])
    except (OSError, TypeError, ValueError):
        return []


def read_title(payload: dict, source: str, tail: list[str]) -> str | None:
    """Best-effort session title from CLI-internal files; None when unavailable."""
    if source in ("cursor", "antigravity"):
        return None  # Cursor keeps chat titles in its own database; Antigravity's hooks carry none
    try:
        if source == "qoder":
            return qoder_title(str(payload.get("session_id") or ""))
        if source == "codex":
            path = str(Path.home() / ".codex" / "session_index.jsonl")
            for line in tail_lines(path):
                entry = json.loads(line)
                if entry.get("id") == payload.get("session_id"):
                    return entry.get("thread_name")
        else:
            for line in tail:
                if '"ai-title"' in line:
                    entry = json.loads(line)
                    if entry.get("type") == "ai-title":
                        return entry.get("aiTitle")
    except (OSError, ValueError, AttributeError):
        pass
    return None


def entry_time(entry: dict) -> float | None:
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(entry["timestamp"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError):
        return None


def token_stats(tail: list[str]) -> dict:
    """{"ctx", "tps"} from the transcript's latest model reply, either one only when it can be told.

    ctx: the tokens that reply was given (fresh + cache read + cache written): how full the context
    is. tps: its output tokens over the time it took, from the request (the user / tool-result entry
    before its first block; some builds also log an api-request entry) to its last block, so the
    wait for the first token counts. One reply is several entries with the same message id, one per
    content block, and tool results can sit between them. CLI-internal like the title: best-effort.
    """
    stats: dict = {}
    try:
        reply = None    # message id of the newest reply
        first = None    # index in `tail` of its oldest entry
        ended = None
        out = 0
        for i, line in enumerate(tail):
            if '"usage"' not in line or (reply and reply not in line):
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            message = entry.get("message")
            if entry.get("type") != "assistant" or entry.get("isSidechain") or not isinstance(message, dict):
                continue
            usage = message.get("usage")
            if not isinstance(usage, dict) or not message.get("id"):
                continue
            if reply is None:
                reply = str(message["id"])
                ctx = sum(int(usage.get(k) or 0) for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                if ctx > 0:
                    stats["ctx"] = ctx
                ended = entry_time(entry)
            elif message["id"] != reply:
                continue
            first = i
            out = max(out, int(usage.get("output_tokens") or 0))   # earlier blocks may carry a partial count
        if reply is None or ended is None or out < 20:
            return stats
        for line in tail[first + 1:]:
            if '"timestamp"' not in line:
                continue
            try:
                entry = json.loads(line)
            except ValueError:
                continue
            if entry.get("type") not in ("user", "api-request") or entry.get("isSidechain"):
                continue
            began = entry_time(entry)
            if began is not None and ended - began >= 0.5:
                stats["tps"] = round(out / (ended - began), 1)
            break
    except (TypeError, ValueError, AttributeError):
        pass
    return stats


def clean_label(text: str) -> str:
    return "".join(c for c in text if c.isprintable())[:16]


def detect_shared_source() -> str:
    """Claude Code and WorkBuddy share hooks.json; only WorkBuddy's engine sets this."""
    return "WB" if os.environ.get("CODEBUDDY_PLUGIN_ROOT") else "CC"


def session_fields(payload: dict, source: str, tail: list[str]) -> dict:
    """Short identity for the device (labels are cut to fit its 320-byte lines)."""
    cwd = payload_cwd(payload, source)
    if source == "cursor":
        raw_id = payload.get("conversation_id") or payload.get("session_id") or cwd
    elif source == "antigravity":
        raw_id = payload.get("conversationId") or cwd
    else:
        raw_id = payload.get("session_id") or cwd
    short_id = hashlib.sha1(raw_id.encode()).hexdigest()[:8]
    fields = {
        "session": short_id,
        "name": clean_label(os.path.basename(cwd.rstrip("/\\\\"))) or short_id,
        "src": SOURCES.get(source) or detect_shared_source(),
    }
    title = clean_label(read_title(payload, source, tail) or "")
    if title:
        fields["title"] = title
    return fields


def _short_path(raw: str) -> str:
    """Compact path for the desktop live feed: last 2 segments (never leaks full home paths)."""
    text = raw.strip().replace("\\", "/").rstrip("/")
    if not text:
        return ""
    parts = [p for p in text.split("/") if p]
    if len(parts) <= 2:
        return text[-48:]
    return "/".join(parts[-2:])[-48:]


def tool_detail(payload: dict) -> str:
    """Short human-readable summary of what a tool call is acting on (file path, command, query),
    for the desktop Command Deck's live event feed. Stored under `x.detail` (stripped before the
    board, so ESP32's 320-byte lines are untouched). Pure best-effort, Python 3.9 compatible."""
    raw = payload.get("tool_input")
    if raw is None and isinstance(payload.get("toolCall"), dict):
        tc = payload["toolCall"]
        for key in ("args", "input", "arguments"):
            if tc.get(key) is not None:
                raw = tc[key]
                break
    if isinstance(raw, str):
        s = raw.strip()
        if s.startswith("{"):
            try:
                raw = json.loads(s)
            except ValueError:
                raw = None
        else:
            raw = None
    if not isinstance(raw, dict):
        return ""

    home = str(Path.home())

    def clean(val, limit: int = 56) -> str:
        text = " ".join(str(val).split())
        if home and home in text:
            text = text.replace(home, "~")
        return text[:limit]

    for key in ("file_path", "path", "target_file", "notebook_path", "TargetFile", "AbsolutePath", "Path"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return _short_path(val)
    for key in ("command", "cmd", "CommandLine"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return clean(val, 52)
    for key in ("pattern", "query", "glob", "Query", "SearchPath"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return clean(val, 44)
    for key in ("url", "Url"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return clean(val.removeprefix("https://").removeprefix("http://"), 48)
    for key in ("description", "prompt", "task", "Prompt", "toolSummary"):
        val = raw.get(key)
        if isinstance(val, str) and val.strip():
            return clean(val, 44)
    return ""


def pid_stamp(session: str) -> Path:
    return Path(tempfile.gettempdir()) / f"miqipet-cli-{session}.pid"


def process_alive(pid: int) -> bool:
    """POSIX only: on Windows os.kill(pid, 0) would end the process."""
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def cli_pid(session: str, fresh: bool) -> int | None:
    """The CLI's own process: the first one up from this hook that is not a shell, uv or Python.
    The hook's parent is none of that (uv, or the sh of hook.sh) and is gone the moment the hook
    ends, so it could neither be walked up from on a click nor tell whether the session still runs.
    One ps per level, so the answer is kept per session and used again while that process lives;
    SessionStart (a resumed session is a new process) asks again. None on Windows, or when ps
    cannot tell."""
    if os.name != "posix":
        return None
    stamp = pid_stamp(session)
    if not fresh:
        try:
            known = int(stamp.read_text())
            if known > 1 and process_alive(known):
                return known
        except (OSError, ValueError):
            pass
    pid = os.getppid()
    try:
        for _ in range(8):
            if pid <= 1:
                return None
            out = subprocess.run(["ps", "-o", "ppid=,comm=", "-p", str(pid)], capture_output=True, text=True, timeout=1).stdout.strip()
            parent, _, comm = out.partition(" ")
            if not parent.isdigit():
                return None
            name = os.path.basename(comm.strip()).lstrip("-").lower()   # a login shell is "-zsh"
            if name not in WRAPPERS and not name.startswith(("python", "pypy")):
                try:
                    stamp.write_text(str(pid))
                except OSError:
                    pass
                return pid
            pid = int(parent)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return None


def place_fields(env) -> dict:
    """Where in a multiplexer or terminal the session's pane is, for jump.py to select it: hc the
    Herdr (herdr-core) terminal, tmux + tsock the tmux pane and its server's socket, wez the
    WezTerm pane, kitty + ksock the kitty window and its remote-control socket, vsc 1 in a VS Code
    family IDE's terminal (TERM_PROGRAM=vscode: the bundle id is then an IDE, open by folder)."""
    x = {}
    if env.get("HC_TERMINAL_ID"):
        x["hc"] = env["HC_TERMINAL_ID"][:32]
    if env.get("TMUX") and env.get("TMUX_PANE"):
        x["tmux"] = env["TMUX_PANE"][:16]
        x["tsock"] = env["TMUX"].split(",")[0][:200]
    if env.get("WEZTERM_PANE"):
        x["wez"] = env["WEZTERM_PANE"][:16]
    if env.get("KITTY_WINDOW_ID"):
        x["kitty"] = env["KITTY_WINDOW_ID"][:16]
        if env.get("KITTY_LISTEN_ON"):
            x["ksock"] = env["KITTY_LISTEN_ON"][:200]
    if env.get("TERM_PROGRAM") == "vscode":
        x["vsc"] = 1
    return x


# macOS puts the bundle id of the app a process tree was launched from in the environment; the
# desktop pet uses it to bring that terminal / IDE back when a creature is clicked. Without it,
# TERM_PROGRAM names the terminal (Apple_Terminal, iTerm.app, vscode, WezTerm, ghostty, tmux...).
def desktop_fields(payload: dict, source: str, tail: list[str], session: str, src: str, event: str) -> dict:
    """Where the session lives, for the desktop pet only ("x": the daemon strips it before the board,
    so the board's 320-byte lines stay as they were). cwd: the full working directory; pid: the
    CLI's process (cli_pid; this hook's parent when that cannot be told); live: 1 when pid is the
    CLI's and the session ends with it; term: the app the session runs in (a macOS bundle id, else TERM_PROGRAM);
    tty / iterm: the tab, for Terminal.app (its tty) and iTerm2 (ITERM_SESSION_ID); hc, tmux,
    tsock, wez, kitty, ksock, vsc: see place_fields (with hc, term is dev.herdr.app); ctx / tps: the
    context length in tokens and the output speed of the latest reply (token_stats), for the pet's
    hover banner; detail: short summary of the current tool target for the Command Deck feed."""
    env = os.environ
    cwd = payload_cwd(payload, source)
    cli = cli_pid(session, fresh=event == "SessionStart")
    x = {"cwd": cwd, "pid": cli or os.getppid(), **token_stats(tail)}
    if cli and src in LIVE_SOURCES:
        x["live"] = 1
    detail = tool_detail(payload)
    if detail:
        x["detail"] = detail
    term = env.get("__CFBundleIdentifier") or env.get("TERM_PROGRAM") or ("windows-terminal" if env.get("WT_SESSION") else "")
    x.update(place_fields(env))
    if x.get("hc"):
        term = "dev.herdr.app"   # herdr-core runs under launchd: the inherited bundle id can be any app's
    if term:
        x["term"] = term[:64]
    if env.get("ITERM_SESSION_ID"):
        x["iterm"] = env["ITERM_SESSION_ID"][:64]
    elif term in ("com.apple.Terminal", "Apple_Terminal"):
        # Terminal.app's tabs are told apart by tty; the hook's stdin is a pipe, so ask ps for the CLI's
        try:
            out = subprocess.run(["ps", "-o", "tty=", "-p", str(x["pid"])], capture_output=True, text=True, timeout=1).stdout.strip()
            if out and out not in ("?", "??"):
                x["tty"] = "/dev/" + out
        except (OSError, subprocess.SubprocessError):
            pass
    return x


def journal_stamp(session: str) -> Path:
    return Path(tempfile.gettempdir()) / f"miqipet-journal-{session}.json"


def finished_workflow_agents(payload: dict, session: str) -> list[str]:
    """Workflow subagents fire no SubagentStop; their journal is the only end signal.

    CLI-internal, so best-effort: the device times followers out anyway. Hook runs
    race on the stamp, which at worst repeats a goodbye the device ignores.
    """
    finished: list[str] = []
    try:
        transcript = payload.get("transcript_path")
        if not transcript:
            return finished
        journals = list(Path(transcript).with_suffix("").glob("subagents/workflows/*/journal.jsonl"))
        if not journals:
            return finished
        stamp = journal_stamp(session)
        try:
            read_upto = json.loads(stamp.read_text())
        except (OSError, ValueError):
            read_upto = {}
        before = dict(read_upto)
        for journal in journals:
            offset = read_upto.get(journal.parent.name, 0)
            with open(journal, "rb") as f:
                f.seek(offset)
                chunk = f.read()
            chunk = chunk[:chunk.rfind(b"\n") + 1]  # a line may still be mid-write
            read_upto[journal.parent.name] = offset + len(chunk)
            for line in chunk.splitlines():
                entry = json.loads(line)
                if entry.get("type") == "result" and entry.get("agentId"):
                    finished.append(entry["agentId"])
        if read_upto != before:
            scratch = stamp.with_name(f"{stamp.name}.{os.getpid()}")
            scratch.write_text(json.dumps(read_upto))
            os.replace(scratch, stamp)
    except (OSError, ValueError, AttributeError):
        pass
    return finished[-MAX_DEVICE_FOLLOWERS:]


def background_subagents(payload: dict) -> bool:
    """Claude Code's Stop lists what the session still has running in the background. A subagent
    there means the turn only paused: the CLI wakes the session when it finishes, and the real
    Stop follows. Background shells (a dev server runs for hours) and scheduled wake-ups do not
    hold the turn open."""
    tasks = payload.get("background_tasks")
    if not isinstance(tasks, list):
        return False
    return any(isinstance(t, dict) and t.get("type") == "subagent"
               and str(t.get("status") or "").lower() not in FINISHED_TASKS for t in tasks)


def app_endpoint() -> tuple[int, str] | None:
    """(port, token) of the running desktop app: its control port, <config dir>/miqipet-app.port."""
    try:
        lines = config_path().with_name("miqipet-app.port").read_text(encoding="utf-8").split()
        port = int(lines[0])
    except (OSError, ValueError, IndexError):
        return None
    if not 0 < port < 65536 or len(lines) < 2:
        return None
    return port, lines[1]


def ask_detail(payload: dict) -> str:
    """What is being asked for, for the app's menu, pet and Command Deck: the whole command (one line, up to 200
    characters), else what tool_detail says. Shown on this machine only."""
    raw = payload.get("tool_input")
    if isinstance(raw, dict) and isinstance(raw.get("command"), str) and raw["command"].strip():
        text = " ".join(raw["command"].split())
        home = str(Path.home())
        return (text.replace(home, "~") if home else text)[:200]
    return tool_detail(payload)


def always_rule(payload: dict) -> tuple[dict | None, str]:
    """(entry, label) of the first allow rule Claude Code itself suggests for this request ("don't
    ask again for …"). Allowing always hands that entry back as it came: no rule is made up here."""
    for entry in payload.get("permission_suggestions") or []:
        if not isinstance(entry, dict) or entry.get("type") != "addRules" or entry.get("behavior", "allow") != "allow":
            continue
        names = []
        for rule in entry.get("rules") or []:
            if isinstance(rule, dict) and isinstance(rule.get("toolName"), str) and rule["toolName"]:
                content = rule.get("ruleContent")
                names.append(f"{rule['toolName']}({content})" if isinstance(content, str) and content else rule["toolName"])
        if names:
            return entry, clean_text(", ".join(names[:3]), 80)
    return None, ""


def clean_text(text: str, limit: int) -> str:
    return "".join(c for c in text if c.isprintable())[:limit]


def ask_desktop(payload: dict, message: dict, tool: str) -> str | None:
    """Claude Code's PermissionRequest, put to the desktop app: the hook output that allows or denies
    the tool call, or None for "no decision" (the CLI's own prompt decides, as without this hook).
    The CLI shows that prompt while this waits, so nothing is held up: whichever side answers first
    wins. The app closes the connection when the session moved on (answered in the terminal), is
    not running, or has the feature off; all of that, a timeout and any error are None."""
    if message.get("src") != "CC" or not tool or tool in TERMINAL_ONLY_TOOLS:
        return None   # WorkBuddy shares this entry and must go through its own dialog
    found = app_endpoint()
    if found is None:
        return None
    entry, label = always_rule(payload)
    request = {"session": message["session"], "src": message["src"], "tool": tool,
               "detail": clean_text(ask_detail(payload), 200), "agent": message.get("agent", ""), "always": label}
    reply = b""
    try:
        with socket.create_connection(("127.0.0.1", found[0]), timeout=0.5) as s:
            s.sendall(f"{found[1]} ask {json.dumps(request, ensure_ascii=False)}\n".encode("utf-8"))
            s.settimeout(ASK_WAIT_S)
            while b"\n" not in reply and len(reply) < 4096:
                chunk = s.recv(4096)
                if not chunk:
                    break
                reply += chunk
        answer = json.loads(reply.decode("utf-8", errors="replace"))
    except (OSError, ValueError):
        return None
    behavior = answer.get("behavior") if isinstance(answer, dict) else None
    if behavior == "allow":
        decision = {"behavior": "allow"}
        if answer.get("always") and entry is not None:
            decision["updatedPermissions"] = [entry]
    elif behavior == "deny":
        decision = {"behavior": "deny", "message": "The user denied this in MiqiPet."}
    else:
        return None
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}})


def read_endpoint() -> tuple[int, str | None] | None:
    """(port, token) from the daemon's portfile, <config dir>/daemon.port: the port on line 1, the
    token on line 2. Without it, a daemon from before it: <tempdir>/miqipet.port, the port alone."""
    for path in (config_path().with_name("daemon.port"), LEGACY_PORTFILE):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
            port = int(lines[0].strip())
        except (OSError, ValueError, IndexError):
            continue
        if 0 < port < 65536:
            token = lines[1].strip() if len(lines) > 1 and lines[1].strip() else None
            return port, token
    return None


def probe_daemon() -> bool:
    endpoint = read_endpoint()
    if endpoint is None:
        return False
    try:
        with socket.create_connection(("127.0.0.1", endpoint[0]), timeout=0.1):
            return True
    except OSError:
        return False


def config_path() -> Path:
    """The shared config file, same rules as daemon.py (which owns the format)."""
    override = os.environ.get("MIQIPET_CONFIG")
    if override:
        return Path(override)
    try:
        import pwd  # $HOME can be replaced (DeepSeek Harness does), so ask the user database first
        return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".miqipet" / "config.json"
    except (ImportError, KeyError, AttributeError):
        return Path.home() / ".miqipet" / "config.json"


def configured_daemon_argv() -> list[str] | None:
    """`daemon_argv` from the config: how the packaged desktop app wants the daemon started.

    The desktop app writes it only when it runs as a bundle (it has no uv to
    offer); a dev checkout removes it. Ignored unless argv[0] is an existing
    file, so a stale path after an uninstall falls back to daemon.py.
    """
    try:
        argv = json.loads(config_path().read_text(encoding="utf-8")).get("daemon_argv")
        if isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv) and Path(argv[0]).is_file():
            return argv
    except (OSError, ValueError, AttributeError):
        pass
    return None


def spawn_detached(argv: list[str], log_fh) -> None:
    if sys.platform == "win32":
        CREATE_NO_WINDOW = 0x08000000
        DETACHED_PROCESS = 0x00000008
        subprocess.Popen(
            argv,
            stdout=log_fh,
            stderr=log_fh,
            stdin=subprocess.DEVNULL,
            creationflags=DETACHED_PROCESS | CREATE_NO_WINDOW,
            close_fds=True,
        )
    else:
        subprocess.Popen(
            argv,
            stdout=log_fh,
            stderr=log_fh,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )


def ensure_daemon_running() -> None:
    if probe_daemon():
        return
    # Fallback relies on uv: the shebang on POSIX, `uv run` on Windows.
    fallback = ["uv", "run", str(DAEMON)] if sys.platform == "win32" else [str(DAEMON)]
    configured = configured_daemon_argv()
    candidates = [configured, fallback] if configured else [fallback]
    try:
        if LOGFILE.stat().st_size > LOG_MAX_BYTES:   # the daemon trims it too, but only while it runs
            os.replace(LOGFILE, LOGFILE.with_name(LOGFILE.name + ".1"))
    except OSError:
        pass   # missing, or open elsewhere (Windows)
    try:
        log_fh = open(LOGFILE, "a", encoding="utf-8", errors="replace")
    except OSError:
        return
    with log_fh:
        for argv in candidates:
            try:
                spawn_detached(argv, log_fh)
                return
            except OSError as e:  # missing uv, unreadable executable...; never fail the hook
                try:
                    log_fh.write(f"hook: could not start daemon with {argv!r}: {e}\n")
                    log_fh.flush()
                except OSError:
                    pass


def read_stdin() -> str:
    """The agent's JSON, always UTF-8. sys.stdin.read() decodes a pipe with the system code page on
    Windows (GBK on a Chinese one): a prompt or a folder name in Chinese raised UnicodeDecodeError
    and the event was lost. The bytes, when stdin has them (not when the app swapped in its own)."""
    raw = getattr(sys.stdin, "buffer", None)
    if raw is None:
        return sys.stdin.read()
    return raw.read().decode("utf-8", errors="replace")


def main() -> None:
    try:
        payload = json.loads(read_stdin())
    except json.JSONDecodeError:
        return
    args = [a for a in sys.argv[1:] if a != "--ask"]
    ask = len(args) != len(sys.argv) - 1   # the one synchronous entry: Claude Code's PermissionRequest
    source = args[0] if args else ""
    if source == "cursor":
        event = cursor_event(payload) or ""
    elif source == "antigravity":
        event = antigravity_event(payload, args[1] if len(args) > 1 else "")
    elif "cursor_version" in payload:
        # Cursor also runs the hooks of installed Claude Code plugins; its
        # sessions are reported by the cursor entries, not twice.
        return
    else:
        event = payload.get("hook_event_name", "")
    if event == "Stop" and source in ("", "qoder") and background_subagents(payload):
        event = "BackgroundTask"   # paused, not finished: a background subagent will wake the session
    tool = (payload.get("tool_name") or (payload.get("toolCall") or {}).get("name") or "")[:32]
    state = EVENT_TO_STATE.get(event)
    if state is None:
        return
    if event == "Notification" and payload.get("notification_type", "permission_prompt") not in WAITING_NOTIFICATIONS:
        return

    # WorkBuddy can set agent_id from any session's store id, so outside the subagent
    # lifecycle events require a type too (its SubagentStart has an id but no type)
    agent_id = payload.get("agent_id") if payload.get("agent_type") or event.startswith("Subagent") else None
    if event.startswith("Subagent") and not agent_id:
        return  # can't tell which follower it means; must not touch the main state

    if event == "SessionStart":
        ensure_daemon_running()
        if payload.get("source") == "compact":
            return  # fires mid-turn after compaction; don't drop back to idle
        if args == ["dsh"]:
            return  # dsh fires this for every session it restores at startup and never ends them

    endpoint = read_endpoint()
    if endpoint is None and not ask:
        return  # daemon still warming up; next event will catch up
    tail = transcript_tail(payload, source)
    message = {"state": state, "event": event, "tool": tool, **session_fields(payload, source, tail)}
    if not agent_id:   # the desktop pet's; the daemon keeps it from the board
        message["x"] = desktop_fields(payload, source, tail, message["session"], message["src"], event)
    if event == "SessionEnd":
        message["end"] = True
    if agent_id:
        message["agent"] = agent_id[-6:]
        if event == "SubagentStop":
            message["gone"] = True
    lines = [message]
    session = message["session"]
    if event == "SessionEnd":
        journal_stamp(session).unlink(missing_ok=True)
        pid_stamp(session).unlink(missing_ok=True)
    elif source != "cursor":  # Claude Code's workflow journals; Cursor hooks are synchronous
        lines += [
            {"state": "done", "event": "WorkflowAgentDone", "session": session, "agent": agent[-6:], "gone": True}
            for agent in finished_workflow_agents(payload, session)
        ]
    if endpoint is not None:
        port, token = endpoint
        if token:   # the daemon checks it and takes it off before anything is forwarded
            lines = [{**m, "token": token} for m in lines]
        data = "".join(json.dumps(m, ensure_ascii=False) + "\n" for m in lines)
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.3) as s:
                s.sendall(data.encode("utf-8"))
        except OSError:
            pass  # daemon not responding; silently drop
    if ask and event == "PermissionRequest":
        answer = ask_desktop(payload, message, tool)
        if answer:
            sys.stdout.write(answer + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
