#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""MiqiPet daemon: a TCP server on localhost that hands the hooks' lines to whoever subscribed.

One daemon per user: ~/.miqipet/daemon.lock (next to config.json) is held with an OS lock for the
daemon's lifetime. The listening port and a random token are written to ~/.miqipet/daemon.port
(mode 0600, replaced whole, never through a symlink): line 1 the port, line 2 the token. A
subscription ({"sub":...}) and a control line ({"ctl":...}) must carry the token as "token" in that
first line, or they are refused. Every event line carries it too ("token", removed before anything
is forwarded); a line without it or with a wrong one is dropped.

Whatever a client sends, the daemon keeps running: a line that is no JSON object, is nested too
deep, or carries NaN / Infinity is dropped, and every line forwarded is written again as one
compact line (wire(): a lone surrogate becomes "?"), so the subscribers never get one they cannot
decode or parse.

A client whose first line is {"sub":...} stays connected and gets a copy of every line, after the
latest line of every session and subagent heard from in the last 30 minutes: the desktop app
subscribes this way. The daemon runs for its subscribers: the app starts it with
MIQIPET_KEEP_RUNNING=1; started without it (by a hook, with no app running) it has nobody to
forward to and exits. It also exits after ALONE_EXIT_S without a subscriber. Stays compatible with Python 3.9 (DeepSeek Harness runs python3).

A client whose first line is {"ctl":...} talks to the daemon itself; nothing is forwarded.
"status" answers with one line: {"ok": true, "proto": <the protocol version>}.
"""

import atexit
import contextlib
import hmac
import json
import os
import secrets
import signal
import socket
import stat
import sys
import tempfile
import time
from pathlib import Path
from typing import Optional

try:
    import pwd
except ImportError:
    pwd = None  # Windows

PROTOCOL = 1   # the line protocol this daemon speaks (hook/protocol.json); control replies carry it as "proto"
DEFAULT_TCP_PORT = 48756
# Where the desktop app sends our stdout and stderr
LOGFILE = Path(tempfile.gettempdir()) / "miqipet-daemon.log"
LOG_MAX_BYTES = 1024 * 1024    # over this the log is cut back to its last LOG_KEEP_BYTES
LOG_KEEP_BYTES = 128 * 1024
LOG_CHECK_S = 60.0
TOKEN = secrets.token_hex(16)  # per run; only in daemon.port, which only this user can read
CLIENT_TIMEOUT_S = 0.3  # hooks send right after connecting
MAX_MESSAGE_BYTES = 64 * 1024  # one client's lines; whole lines past this are dropped
# Hooks connect in bursts (one per tool call of every session) while the loop serves one at a time.
LISTEN_BACKLOG = 64
NO_SUBSCRIBER_MESSAGE = "Nobody to forward to: the MiqiPet app starts the daemon it subscribes to (MIQIPET_KEEP_RUNNING=1)."

# A new subscriber first gets the latest line of every session (and subagent) it missed, as far
# back as a quiet session is kept on screen. Per session, not the last N lines: busy agents push
# hundreds of tool lines a minute, and a quiet session's only line would scroll out.
SUB_REPLAY_S = 30 * 60
SUB_REPLAY_MAX = 300   # entries; the screen shows 12 sessions
# With no subscriber this long the daemon exits: the app that started it has quit. Long enough
# that an app restarted meanwhile still finds the replay.
ALONE_EXIT_S = 10 * 60

_warned: set[str] = set()


def warn_once(message: str) -> None:
    # The same problem comes back every time the portfile is checked.
    if message not in _warned:
        _warned.add(message)
        print(f"  warning: {message}", file=sys.stderr)


def config_path() -> Path:
    override = os.environ.get("MIQIPET_CONFIG")
    if override:
        return Path(override)
    # $HOME can be replaced (DeepSeek Harness does), so ask the user database first.
    if pwd is not None:
        try:
            return Path(pwd.getpwuid(os.getuid()).pw_dir) / ".miqipet" / "config.json"
        except KeyError:
            pass
    return Path.home() / ".miqipet" / "config.json"


def state_dir() -> Path:
    """~/.miqipet (the config file's folder): the lock and the portfile live there."""
    return config_path().parent


def portfile_path() -> Path:
    return state_dir() / "daemon.port"


class Subscribers:
    """Connections that asked for a copy of every line.

    Sends never block: the accept loop is serial, so a subscriber that stops reading is dropped
    rather than waited for. It reconnects and catches up from the replay buffer.
    """

    def __init__(self) -> None:
        self.conns: list = []
        # (session, agent or None) -> (monotonic time, line), oldest first. Only to replay.
        self.latest: dict = {}

    def add(self, conn: socket.socket) -> None:
        conn.setblocking(False)
        horizon = time.monotonic() - SUB_REPLAY_S
        for at, line in list(self.latest.values()):
            if at >= horizon and not self._send(conn, line):
                return
        self.conns.append(conn)
        print(f"  subscriber connected ({len(self.conns)})")

    def remember(self, line: str, obj) -> None:
        if not isinstance(obj, dict):
            return
        session = str(obj.get("session") or "default")
        agent = obj.get("agent")
        if obj.get("end"):
            for key in [k for k in self.latest if k[0] == session]:
                del self.latest[key]
            return
        key = (session, str(agent) if agent else None)
        self.latest.pop(key, None)   # re-insert: the dict stays in order of the last line
        if agent and obj.get("gone"):
            return
        self.latest[key] = (time.monotonic(), line)
        while len(self.latest) > SUB_REPLAY_MAX:
            del self.latest[next(iter(self.latest))]

    def broadcast(self, line: str, obj=None) -> None:
        self.remember(line, obj)
        for conn in list(self.conns):
            if not self._send(conn, line):
                self.conns.remove(conn)
                print(f"  subscriber gone ({len(self.conns)})")

    def prune(self) -> int:
        """Drops subscribers whose app closed the connection (a send would find out only at the next
        line); returns how many are left. A subscriber sends nothing after its first line."""
        for conn in list(self.conns):
            try:
                gone = conn.recv(1, socket.MSG_PEEK) == b""
            except BlockingIOError:
                gone = False
            except OSError:
                gone = True
            if gone:
                self.conns.remove(conn)
                with contextlib.suppress(OSError):
                    conn.close()
                print(f"  subscriber gone ({len(self.conns)})")
        return len(self.conns)

    @staticmethod
    def _send(conn: socket.socket, line: str) -> bool:
        data = (line + "\n").encode()
        try:
            if conn.send(data) == len(data):
                return True
        except OSError:  # includes BlockingIOError: its buffer is full, it is not reading
            pass
        try:
            conn.close()
        except OSError:
            pass
        return False


def summary(line: str, obj) -> str:
    """What the log says about a line: what happened to which session, never its name, title or folder."""
    if not isinstance(obj, dict):
        return "?"
    words = [str(obj[k])[:32] for k in ("state", "event", "src") if obj.get(k)]
    who = str(obj.get("session") or "default")[:16]
    if obj.get("agent"):
        who += "/" + str(obj["agent"])[:16]
    return " ".join(words + [who] + [k for k in ("end", "gone", "quiet") if obj.get(k)])


BAD = object()   # parse() of a line that is no JSON
MAX_DEPTH = 16   # objects and arrays inside one another; the protocol's lines need 2 (the line, its "x")


def parse(line: str):
    """The line's JSON value, or BAD. A line nested too deep for the parser raises RecursionError
    rather than a JSON error: it is as bad as a broken one, and neither may stop the daemon."""
    try:
        return json.loads(line)
    except (ValueError, RecursionError):
        return BAD


def too_deep(value, left: int = MAX_DEPTH) -> bool:
    """More levels than any reader of the stream should be asked to parse."""
    if isinstance(value, dict):
        value = value.values()
    elif not isinstance(value, list):
        return False
    return left <= 0 or any(too_deep(v, left - 1) for v in value)


def wire(obj: dict) -> str:
    """The object as the line the subscribers get. A lone surrogate (a name cut in the middle of an
    emoji, by a sender that counts UTF-16 units) cannot be sent as UTF-8: it becomes "?". Raises
    ValueError for NaN and Infinity, which Python reads but the pages' JSON.parse does not."""
    text = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return text.encode("utf-8", errors="replace").decode("utf-8")


def authorized(obj) -> bool:
    """The line carries this run's token (see daemon.port)."""
    token = obj.get("token") if isinstance(obj, dict) else None
    try:
        return isinstance(token, str) and hmac.compare_digest(token.encode(), TOKEN.encode())
    except UnicodeEncodeError:   # a lone surrogate in it: not this run's token
        return False


def first_object(line: str):
    obj = parse(line)
    return obj if isinstance(obj, dict) else None


def control_of(line: str) -> Optional[str]:
    obj = parse(line)
    return str(obj["ctl"]) if isinstance(obj, dict) and "ctl" in obj else None


def refuse(conn: socket.socket, what: str) -> None:
    """A subscription or control line without this run's token: one line saying so, then closed."""
    print(f"  !! refused a {what} without the token", file=sys.stderr)
    try:
        conn.settimeout(1.0)
        conn.sendall(b'{"ok":false,"error":"token"}\n')
    except OSError:
        pass
    with contextlib.suppress(OSError):
        conn.close()


def handle_control(conn: socket.socket, ctl: str) -> None:
    reply = {"ok": ctl == "status", "proto": PROTOCOL}
    try:
        conn.settimeout(1.0)
        conn.sendall((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
    except OSError:
        pass


def is_subscription(line: str) -> bool:
    obj = parse(line)
    return isinstance(obj, dict) and "sub" in obj


def daemon_answers(port: int) -> bool:
    """Something at port answers {"ctl":"status"} like a daemon (with a status, or refusing it
    for want of a token)."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.3) as conn:
            conn.sendall(b'{"ctl":"status"}\n')
            conn.settimeout(0.5)
            reply = conn.recv(4096)
    except OSError:
        return False
    obj = first_object(reply.decode("utf-8", errors="replace").split("\n", 1)[0])
    return obj is not None and ("link" in obj or "ok" in obj)


def bind_listen(preferred: int, env_forced: bool) -> tuple[socket.socket, int]:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        # Windows' SO_REUSEADDR would let this bind a port another program listens on
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # rebind right after a restart (TIME_WAIT)
    try:
        s.bind(("127.0.0.1", preferred))
    except OSError:
        if env_forced:
            raise
        # A daemon under another config folder (its own lock) holds the usual port: say so
        # rather than quietly listening somewhere else
        if daemon_answers(preferred):
            s.close()
            sys.exit("Another MiqiPet daemon is already running.")
        s.bind(("127.0.0.1", 0))
    s.listen(LISTEN_BACKLOG)
    return s, s.getsockname()[1]


def install_signal_handlers() -> None:
    signal.signal(signal.SIGINT, lambda *_: sys.exit(0))
    try:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    except (AttributeError, ValueError):
        pass  # Windows lacks a real SIGTERM


_lock_fh = None   # held open (and locked) for as long as the daemon runs


def take_lock() -> bool:
    """The per-user daemon lock. False when another daemon holds it. True also when there is no
    lock file to be had (an unwritable folder)."""
    global _lock_fh
    try:
        state_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
        fh = open(state_dir() / "daemon.lock", "a+b")
    except OSError as e:
        warn_once(f"no daemon lock: {e}")
        return True
    try:
        if sys.platform == "win32":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return False
    _lock_fh = fh
    return True


def portfile_endpoint(path: Path) -> tuple[Optional[int], str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
        return int(lines[0].strip()), (lines[1].strip() if len(lines) > 1 else "")
    except (OSError, ValueError, IndexError):
        return None, ""


def write_private(path: Path, text: str) -> None:
    """The whole file at once, readable by this user only (mkstemp is 0600). os.replace swaps a
    symlink planted at path for the file instead of writing through it."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        try:
            os.replace(tmp, path)
        except PermissionError:   # Windows: a reader has it open this instant
            time.sleep(0.1)
            os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def write_portfile(port: int) -> None:
    write_private(portfile_path(), f"{port}\n{TOKEN}\n")


def ensure_portfile(port: int) -> None:
    """Self-heal while we hold daemon.lock: if daemon.port was removed or overwritten, restore it so
    the app and hooks never get wedged offline."""
    cur_port, cur_token = portfile_endpoint(portfile_path())
    if cur_port == port and cur_token and hmac.compare_digest(cur_token.encode(), TOKEN.encode()):
        return
    try:
        write_portfile(port)
    except OSError as e:
        warn_once(f"cannot restore {portfile_path()}: {e}")


def remove_own_portfile(port: int) -> None:
    """Only while daemon.port still names THIS daemon (both port and token): two consecutive daemons
    share DEFAULT_TCP_PORT, so checking the port alone lets an exiting daemon delete its
    replacement's fresh portfile."""
    pf = portfile_path()
    cur_port, cur_token = portfile_endpoint(pf)
    if cur_port != port or not cur_token or not hmac.compare_digest(cur_token.encode(), TOKEN.encode()):
        return
    with contextlib.suppress(OSError):
        pf.unlink()


def trim_log() -> None:
    """stdout is a file opened by whoever started us (the app), appended to for as long
    as we run: past LOG_MAX_BYTES it is cut back to its last LOG_KEEP_BYTES (whole lines; all of
    it when it is not LOGFILE, whose tail we can read). Appends land at the new end."""
    try:
        fd = sys.stdout.fileno()
        st = os.fstat(fd)
    except (AttributeError, OSError, ValueError):
        return
    if not stat.S_ISREG(st.st_mode) or st.st_size <= LOG_MAX_BYTES:
        return
    tail = b""
    try:
        if os.path.samestat(st, os.stat(LOGFILE)):
            with open(LOGFILE, "rb") as f:
                f.seek(-LOG_KEEP_BYTES, os.SEEK_END)
                tail = f.read()
            tail = tail[tail.find(b"\n") + 1:]
    except OSError:
        tail = b""
    try:
        sys.stdout.flush()
        sys.stderr.flush()
        os.ftruncate(fd, 0)
        if tail:
            os.write(fd, tail)
        print(f"  (log cut back to its last {len(tail)} bytes)")
    except OSError:
        pass


def read_lines(conn: socket.socket) -> list[str]:
    """One client's message: everything until it closes its side, up to MAX_MESSAGE_BYTES. The
    loop is serial, so the whole read gets CLIENT_TIMEOUT_S, and a client that keeps the
    connection open (a subscriber, a control line) is read only up to its first line."""
    deadline = time.monotonic() + CLIENT_TIMEOUT_S
    data = b""
    stream = None   # whether the first line opens a stream; None until it is complete
    try:
        while len(data) < MAX_MESSAGE_BYTES:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            conn.settimeout(left)
            try:
                chunk = conn.recv(min(65536, MAX_MESSAGE_BYTES - len(data)))
            except socket.timeout:
                break
            if not chunk:
                break
            data += chunk
            # Web pages can reach this port, and an HTTP body could carry valid lines.
            if data.lstrip()[:1] not in (b"", b"{"):
                print("  !! dropped a connection that isn't NDJSON", file=sys.stderr)
                return []
            if stream is None and b"\n" in data:
                first = data.split(b"\n", 1)[0].decode("utf-8", errors="replace").strip()
                stream = is_subscription(first) or control_of(first) is not None
            if stream:
                break
    except OSError:
        return []
    if len(data) >= MAX_MESSAGE_BYTES:
        print(f"  !! a message over {MAX_MESSAGE_BYTES} bytes; its last line is dropped", file=sys.stderr)
        data = data[:data.rfind(b"\n") + 1]
    return data.decode("utf-8", errors="replace").splitlines()


def main() -> None:
    # The log is a file when auto-started. UTF-8 whatever the system code page: on Windows print()
    # raised UnicodeEncodeError on a path the code page cannot write (a Chinese user name on an
    # English Windows) and the daemon died right after writing its portfile (seen in CI)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except (AttributeError, ValueError, OSError):
            pass
    if os.environ.get("MIQIPET_KEEP_RUNNING") != "1":
        sys.exit(NO_SUBSCRIBER_MESSAGE)   # before the lock and the portfiles: nothing to clean up
    install_signal_handlers()
    trim_log()
    if not take_lock():
        sys.exit("Another MiqiPet daemon is already running.")

    forced = os.environ.get("MIQIPET_PORT_TCP")
    preferred = int(forced) if forced else DEFAULT_TCP_PORT
    server, actual_port = bind_listen(preferred, forced is not None)
    write_portfile(actual_port)
    atexit.register(remove_own_portfile, actual_port)

    print(f"MiqiPet daemon started (protocol {PROTOCOL})")
    print(f"  TCP:    127.0.0.1:{actual_port}")
    print(f"  Portfile: {portfile_path()}")
    print("  Ready!")

    subscribers = Subscribers()
    trim_at = time.monotonic() + LOG_CHECK_S
    alone_since = time.monotonic()   # the app subscribes right after starting it
    server.settimeout(10.0)
    while True:
        try:
            conn, _ = server.accept()
        except socket.timeout:
            if subscribers.prune():
                alone_since = time.monotonic()
            elif time.monotonic() - alone_since > ALONE_EXIT_S:
                print(f"No subscriber for {ALONE_EXIT_S // 60} minutes, exiting")
                return
            ensure_portfile(actual_port)
            if time.monotonic() > trim_at:
                trim_at = time.monotonic() + LOG_CHECK_S
                trim_log()
            continue
        except OSError as e:
            print(f"  !! accept failed: {e}", file=sys.stderr)
            time.sleep(0.1)  # don't spin if it keeps failing, e.g. out of file descriptors
            continue
        if time.monotonic() > trim_at:
            trim_at = time.monotonic() + LOG_CHECK_S
            trim_log()
        try:
            serve(conn, subscribers, actual_port)
        except Exception as e:   # noqa: BLE001  whatever one client sent, the others keep their daemon
            print(f"  !! dropped a message: {e!r}"[:200], file=sys.stderr)
            with contextlib.suppress(OSError):
                conn.close()


def serve(conn: socket.socket, subscribers: Subscribers, port: int) -> None:
    """One client's message: a subscription, a control line, or event lines for the subscribers."""
    lines = [line.strip() for line in read_lines(conn)]
    lines = [line for line in lines if line]
    if lines and is_subscription(lines[0]):
        if authorized(first_object(lines[0])):
            subscribers.add(conn)  # stays open; anything after the request is ignored
        else:
            refuse(conn, "subscriber")
            ensure_portfile(port)
        return
    ctl = control_of(lines[0]) if lines else None
    if ctl is not None:
        if authorized(first_object(lines[0])):
            with conn:
                handle_control(conn, ctl)
        else:
            refuse(conn, "control line")
            ensure_portfile(port)
        return
    with conn:
        for line in lines:
            obj = parse(line)
            if obj is BAD:
                print(f"  !! bad JSON ({len(line)} bytes)", file=sys.stderr)
                continue
            if not isinstance(obj, dict):
                print("  !! dropped a line that is no object", file=sys.stderr)
                continue
            if not authorized(obj):
                print("  !! dropped a line without this run's token", file=sys.stderr)
                continue
            del obj["token"]   # never forwarded
            if too_deep(obj):
                print(f"  !! dropped a line nested over {MAX_DEPTH} levels", file=sys.stderr)
                continue
            try:
                line = wire(obj)   # every reader gets the same clean line, whatever the sender wrote
            except ValueError:
                print("  !! dropped a line with a number JSON has no word for", file=sys.stderr)
                continue
            subscribers.broadcast(line, obj)
            print(f"  -> {summary(line, obj)}")


if __name__ == "__main__":
    main()
