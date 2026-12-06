"""The app's subscription to the daemon ({"sub":"viewer","token":...}), starting one when there is
none. Split out of app.py."""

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
import hardware
from applog import log
from i18n import tr

if TYPE_CHECKING:
    from app import DesktopApp


DAEMON_RETRY_S = 2.0
_noted_protocol = [None]   # the daemon's protocol as last logged


def note_protocol() -> None:
    """Logs the line protocol the daemon speaks (the "proto" of its control replies, hook/protocol.json)
    when it is not the one logged last. A daemon from before versions has no "proto": 0."""
    reply = hardware.control("status", timeout=1.0)
    if not reply:
        return   # no daemon, or one that predates control lines
    proto = reply.get("proto", 0)
    if proto != _noted_protocol[0]:
        _noted_protocol[0] = proto
        log(f"daemon protocol {proto} (this app: {core.PROTOCOL})")


def spawn_viewer_daemon() -> None:
    """Like hook.py's start, plus MIQIPET_KEEP_RUNNING=1: the pet is a screen, no board needed."""
    daemon = core.daemon_script()
    if daemon is None:
        raise OSError(tr(core.HOOK_HINT))
    env = {**os.environ, "MIQIPET_KEEP_RUNNING": "1"}
    # The frozen app is its own daemon launcher (run_daemon_mode); a checkout needs uv for pyserial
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
        hello = {"sub": "viewer", **({"token": token} if token else {})}   # an older daemon ignores the token
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2) as s:
                s.sendall(json.dumps(hello).encode() + b"\n")
                s.settimeout(None)
                app.daemon_socket = s
                app.daemon_connected = True
                app.refresh_menu()
                app.push_deck_daemon()
                bad = 0
                for raw in s.makefile("rb"):
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    try:
                        app.alerts.add(line)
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
