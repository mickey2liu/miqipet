"""The single-instance port: a second launch asks the running app to open its settings window, and
hand tests can run JavaScript in the pet page through it. Split out of app.py."""

from __future__ import annotations

import json
import os
import secrets
import socket
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import core
from applog import log

if TYPE_CHECKING:
    from app import DesktopApp


# The single-instance port: "<port>\n<token>\n", mode 600, in the config folder (not the shared temp
# folder, where another account could plant it first). Every command starts with the token
APP_PORTFILE = core.config_path().with_name("miqipet-app.port")
LEGACY_APP_PORTFILE = Path(tempfile.gettempdir()) / "miqipet-app.port"   # older versions: just the port, no token
DEBUG_JS_ENV = "MIQIPET_DEBUG_JS"   # =1: the control port also runs `js <code>` in the pet page (hand tests)


def read_app_portfile(path: Path = APP_PORTFILE) -> tuple | None:
    """(port, token) of the running app, else None."""
    try:
        lines = path.read_text(encoding="utf-8").split()
        port = int(lines[0])
    except (OSError, ValueError, IndexError):
        return None
    if not 0 < port < 65536:
        return None
    return port, (lines[1] if len(lines) > 1 else "")


def _send_control(port: int, text: str) -> bytes:
    with socket.create_connection(("127.0.0.1", port), timeout=0.5) as s:
        s.sendall((text + "\n").encode())
        return s.recv(16)


def ask_running_instance(command: str) -> bool:
    """True when another app answered: it does the command, we exit. An older app from before the token
    still writes the old portfile in the temp folder and takes the bare command."""
    found = read_app_portfile()
    try:
        if found is not None and _send_control(found[0], f"{found[1]} {command}").startswith(b"ok"):
            return True
    except OSError:
        pass
    legacy = read_app_portfile(LEGACY_APP_PORTFILE)
    try:
        return legacy is not None and _send_control(legacy[0], command).startswith(b"ok")
    except OSError:
        return False


def write_app_portfile(port: int, token: str) -> None:
    APP_PORTFILE.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".miqipet-app.", suffix=".tmp", dir=APP_PORTFILE.parent)   # mode 600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"{port}\n{token}\n")
        os.replace(tmp, APP_PORTFILE)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise


def serve_control(app: DesktopApp) -> None:
    """The single-instance port: `<token> settings` opens the settings window, `<token> ping` only
    answers. `<token> ask {json}` is a CLI's permission request (hook.py's ask_desktop): the connection
    stays open until the user answers in the menu, or is closed with no answer (approvals.py).
    With MIQIPET_DEBUG_JS=1 (hand tests), `<token> js <code>` runs JavaScript in the pet page
    and answers with its result, and `<token> approve <id> allow|always|deny` answers a request as the
    menu would (`<token> approvals` lists them):
        f=~/.miqipet/miqipet-app.port
        echo "$(sed -n 2p $f) js "document.title"" | nc 127.0.0.1 "$(sed -n 1p $f)"
    """
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    port = server.getsockname()[1]
    token = secrets.token_urlsafe(24)
    try:
        write_app_portfile(port, token)
    except OSError as e:
        log(f"cannot write {APP_PORTFILE}: {e}")
    app.control_port = port
    debug_js = os.environ.get(DEBUG_JS_ENV) == "1"
    while True:
        conn, _ = server.accept()
        command = ""
        with conn:
            try:
                conn.settimeout(1)
                given, _, command = conn.recv(4096).decode(errors="replace").strip().partition(" ")
                if not secrets.compare_digest(given.encode(), token.encode()):
                    conn.sendall(b"denied\n")
                    continue
                if command.startswith("ask "):
                    app.approvals.ask(conn.dup(), command[4:])   # its own descriptor: this one closes below
                    command = ""
                    continue
                if command == "approvals" and debug_js:
                    conn.sendall(("ok " + json.dumps(app.approvals.listing(), ensure_ascii=False) + "\n").encode())
                    command = ""
                    continue
                if command.startswith("approve ") and debug_js:
                    parts = command.split()
                    if len(parts) == 3 and parts[2] in ("allow", "always", "deny"):
                        threading.Thread(target=app.approvals.decide, args=(parts[1], parts[2]), name="control-approve", daemon=True).start()
                    conn.sendall(b"ok\n")
                    command = ""
                    continue
                if command.startswith("js ") and debug_js:
                    try:
                        result = app.pet.evaluate_js(command[3:]) if app.pet is not None else None
                        conn.sendall(("ok " + json.dumps(result, ensure_ascii=False) + "\n").encode())
                    except Exception as e:   # noqa: BLE001
                        conn.sendall(f"error {e}\n".encode())
                    continue
                conn.sendall(b"ok\n")
            except OSError:
                continue
        if command == "settings" or command.startswith("settings "):
            page = command.split(None, 1)[1].strip() if " " in command else "styles"
            if page not in ("styles", "agents", "pet", "deck", "device", "account"):
                page = "styles"
            # its own thread: making the window waits for the GUI loop, and the next caller must not
            threading.Thread(target=app.open_settings, args=(page,), name="control-settings", daemon=True).start()
        elif command in ("deck-preview on", "deck-preview off"):
            on = command.endswith(" on")
            threading.Thread(target=app.set_deck_preview, args=(on,), name="control-deck-preview", daemon=True).start()
