"""The app's side of the daemon: its subscription ({"sub":"viewer","token":...}), starting a daemon when
there is none, and the two ways to talk to it (a control line, an ordinary line)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import time
from typing import TYPE_CHECKING

import core
from applog import log
from i18n import tr

if TYPE_CHECKING:
    from app import DesktopApp


DAEMON_RETRY_S = 2.0
REPLAY_WINDOW_S = 1.0   # the daemon sends its replay as soon as it accepts the subscription
_noted_protocol = [None]   # the daemon's protocol as last logged


def _answers(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def control(ctl: str, timeout: float = 3.0) -> dict | None:
    """The daemon's answer to {"ctl": ctl}; None without a daemon, {} when what is there says
    nothing usable or refuses the line (its token is not the one in daemon.port)."""
    found = core.daemon_endpoint()
    if found is None:
        return None
    port, token = found
    request = {"ctl": ctl, "token": token}
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as conn:
            conn.sendall((json.dumps(request) + "\n").encode("utf-8"))
            data = b""
            while not data.endswith(b"\n"):
                chunk = conn.recv(4096)
                if not chunk:
                    break
                data += chunk
    except OSError:
        return {} if _answers(port) else None
    try:
        reply = json.loads(data.decode("utf-8", errors="replace") or "{}")
    except ValueError:
        reply = {}
    if isinstance(reply, dict) and reply.get("error") == "token":
        log(f"the daemon refused {ctl!r}: wrong or missing token")
        return {}
    return reply if isinstance(reply, dict) else {}


def send_line(obj: dict) -> bool:
    """An ordinary line, as a hook sends one, with the token: the daemon drops a line without the
    right one, and takes the token off before forwarding."""
    found = core.daemon_endpoint()
    if found is None:
        return False
    port, token = found
    line = json.dumps({**obj, "token": token}, ensure_ascii=False, separators=(",", ":"))
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0) as conn:
            conn.sendall((line + "\n").encode("utf-8"))
        return True
    except OSError:
        return False


def note_protocol() -> None:
    """Logs the line protocol the daemon speaks (the "proto" of its control replies, hook/protocol.json)
    when it is not the one logged last."""
    reply = control("status", timeout=1.0)
    if not reply:
        return   # no daemon, or no answer from it
    proto = reply.get("proto", 0)
    if proto != _noted_protocol[0]:
        _noted_protocol[0] = proto
        log(f"daemon protocol {proto} (this app: {core.PROTOCOL})")


def spawn_viewer_daemon() -> None:
    """Starts the daemon, detached, with MIQIPET_KEEP_RUNNING=1 (without it the daemon exits at once)."""
    daemon = core.daemon_script()
    if daemon is None:
        raise OSError(tr(core.HOOK_HINT))
    env = {**os.environ, "MIQIPET_KEEP_RUNNING": "1"}
    # The frozen app is its own daemon launcher (run_daemon_mode); a checkout runs the script with uv
    argv = [sys.executable, "--daemon"] if core.FROZEN else [shutil.which("uv") or "uv", "run", str(daemon)]
    with open(core.LOGFILE, "a") as log_fh:
        if sys.platform == "win32":
            subprocess.Popen(argv, stdout=log_fh, stderr=log_fh, stdin=subprocess.DEVNULL,
                             env=env, creationflags=0x00000008 | 0x08000000, close_fds=True)
        else:
            subprocess.Popen(argv, stdout=log_fh, stderr=log_fh, stdin=subprocess.DEVNULL, env=env,
                             start_new_session=True, close_fds=True)


def follow_daemon(app: DesktopApp) -> None:
    """The daemon thread: subscribes, feeds every line to the menu's Alerts and to the pet, and
    reconnects (starting a daemon when there is none) whenever the connection ends. Nothing ends the
    thread: a bad line is logged and skipped, and an unexpected error starts the loop over."""
    started = [0.0]
    while True:
        try:
            _follow_daemon_once(app, started)
        except Exception as e:   # noqa: BLE001  a bug here must not leave the pet without sessions until a restart
            log(f"daemon thread: {e!r}, reconnecting")
            app.daemon_connected = False
            app.daemon_socket = None
            time.sleep(DAEMON_RETRY_S)


def _follow_daemon_once(app: DesktopApp, started: list) -> None:
    started_at = started[0]
    while True:
        found = core.probe_daemon()
        if found is None:
            if time.monotonic() - started_at > 10:   # it needs a few seconds the first time (uv installs)
                log("no daemon, starting one")
                started_at = started[0] = time.monotonic()
                try:
                    spawn_viewer_daemon()
                except OSError as e:
                    log(f"cannot start the daemon: {e}")
            time.sleep(DAEMON_RETRY_S)
            continue
        port, token = found
        note_protocol()
        hello = {"sub": "viewer", "token": token}
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2) as s:
                s.sendall(json.dumps(hello).encode() + b"\n")
                s.settimeout(None)
                app.daemon_socket = s
                app.daemon_connected = True
                app.refresh_menu()
                app.push_deck_daemon()
                bad = 0
                connected_at = time.monotonic()
                for raw in s.makefile("rb"):
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        # The daemon replays right after the subscription; after a reconnect most of
                        # that burst is what this app has already seen
                        if not app.alerts.add(line, replay=time.monotonic() - connected_at < REPLAY_WINDOW_S):
                            continue
                        app.approvals.seen(line)
                        app.to_pet(line)
                        app.to_deck(line)
                    except Exception as e:   # noqa: BLE001  one line, not the subscription
                        bad += 1
                        if bad <= 20:   # a stream of them would fill desktop.log
                            log(f"daemon line skipped ({e!r}): {line[:200]}")
        except OSError as e:
            log(f"daemon connection: {e}")
        app.daemon_connected = False
        app.daemon_socket = None
        app.push_deck_daemon()
        time.sleep(1)
