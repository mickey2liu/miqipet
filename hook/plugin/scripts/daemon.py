#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = ["pyserial>=3.5", "bleak>=1.0"]
# ///
"""MiqiPet daemon — TCP server forwarding state to ESP32 via USB CDC.

Replaces the POSIX FIFO (/tmp/clawd-mood.fifo) used in 0.1.x with a TCP
localhost socket. Cross-platform: macOS / Linux / Windows.

One daemon per user: ~/.miqipet/daemon.lock (next to config.json) is held with an OS lock for the
daemon's lifetime. The listening port and a random token are written to ~/.miqipet/daemon.port
(mode 0600, replaced whole, never through a symlink): line 1 the port, line 2 the token. A
subscription ({"sub":...}) and a control line ({"ctl":...}) must carry the token as "token" in that
first line, or they are refused. Event lines may carry it too ("token" in each line, removed before
anything is forwarded); a line with a wrong token is dropped, one without is still taken, for hooks
from before the token. <tempdir>/miqipet.port, the port alone, is still written for those older
hooks and apps (until the next plugin version).

Survives the board being unplugged: messages are dropped while it is gone, and
later messages re-detect and reopen the port. Exits only if there is no device
at startup. Stays compatible with Python 3.9 (DeepSeek Harness runs python3).

With no board on USB it falls back to Bluetooth LE (bleak), so the board can sit
on any charger.

A client whose first line is {"sub":...} stays connected and gets a copy of every
line (with "x", the desktop fields the board never sees), after the latest line of every session and subagent heard from in the last
30 minutes: anything that wants to see what the board sees can subscribe. With
MIQIPET_KEEP_RUNNING=1 the daemon runs without any board, for subscribers.

A client whose first line is {"ctl":...} talks to the daemon itself (the desktop app's device
page); nothing is forwarded. "status" answers with one line: the link (usb / ble / none), the
port, whether it is released, and the board's last {"dev":...} report. "release" closes the
serial port and keeps it closed (to flash the board), "resume" opens it again, "reopen" closes
and re-detects it (after the configured serial_port changed), "hello" asks the board to report.
After opening the port the daemon sends {"hello":1}; the board answers with its {"dev":...}
line (firmware version, chip, settings, theme ids), which a reader thread keeps.
"""

import asyncio
import atexit
import collections
import contextlib
import errno
import hmac
import json
import os
import secrets
import signal
import socket
import stat
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

import serial
from serial.tools import list_ports

try:
    import pwd
except ImportError:
    pwd = None  # Windows

PROTOCOL = 1   # the line protocol this daemon speaks (hook/protocol.json); control replies carry it as "proto"
BAUD_RATE = 115200
DEFAULT_TCP_PORT = 48756
# The port alone, in the shared temp folder: only for hooks and apps from before daemon.port
LEGACY_PORTFILE = Path(tempfile.gettempdir()) / "miqipet.port"
# Where hook.py and the desktop app send our stdout and stderr
LOGFILE = Path(tempfile.gettempdir()) / "miqipet-daemon.log"
LOG_MAX_BYTES = 1024 * 1024    # over this the log is cut back to its last LOG_KEEP_BYTES
LOG_KEEP_BYTES = 128 * 1024
LOG_CHECK_S = 60.0
TOKEN = secrets.token_hex(16)  # per run; only in daemon.port, which only this user can read
ESPRESSIF_VID = 0x303A
CLIENT_TIMEOUT_S = 0.3  # hooks send right after connecting
MAX_MESSAGE_BYTES = 64 * 1024  # one client's lines; whole lines past this are dropped
RECONNECT_INTERVAL_S = 3.0
# Hooks connect while a reopen blocks the loop; a full backlog fails their probe and makes
# SessionStart start a second daemon.
LISTEN_BACKLOG = 64
NO_DEVICE_MESSAGE = (
    "No ESP32-like USB CDC device found and no MiqiPet board over Bluetooth. Plug it in or set "
    "MIQIPET_PORT (mac: /dev/cu.xxx, linux: /dev/ttyACM0, windows: COM3)."
)

# Must match firmware/miqipet/ble_link.h.
BLE_SERVICE_UUID = "ee97aa6d-6973-4f5a-9148-c26f84eb0f84"
BLE_RX_UUID = "f91d93a9-1bf8-4ae7-b4ac-31fcaa05cebc"
# What the board advertises: BLE_NAME_PREFIX + two MAC bytes. Boards still on firmware from before
# the rename advertise the old prefix; ble_name_variants() lets both name the same board.
BLE_NAME_PREFIX = "MiqiPet-"
BLE_NAME_PREFIX_OLD = "clawd-mood-"
BLE_SCAN_S = 10.0
BLE_RETRY_S = 5.0
# Lines kept while the board is out of range, flushed in order on reconnect: replaying a
# session's last states (and its SessionEnd) beats leaving it stuck until it expires.
BLE_BACKLOG = 100
KNOWN_BOARDS_MAX = 8

# A new subscriber first gets the latest line of every session (and subagent) it missed, as far
# back as the firmware keeps a quiet session. Per session, not the last N lines: busy agents push
# hundreds of tool lines a minute, and a quiet session's only line would scroll out.
SUB_REPLAY_S = 30 * 60
SUB_REPLAY_MAX = 300   # entries; the firmware shows 12 sessions

_warned: set[str] = set()


def warn_once(message: str) -> None:
    # Detection repeats every few seconds while the board is unplugged.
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


def configured(key: str) -> Optional[str]:
    """A string setting from the config file. A config problem must never stop the daemon."""
    try:
        path = config_path()
        config = json.loads(path.read_text(encoding="utf-8"))
        value = config.get(key)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"{key} is not a string: {value!r}")
        return value or None
    except FileNotFoundError:
        return None
    except Exception as e:
        warn_once(f"ignoring config: {e}")
        return None


def configured_port() -> Optional[str]:
    return configured("serial_port")


def is_candidate(p) -> bool:
    if sys.platform == "darwin":
        return p.device.startswith("/dev/cu.usbmodem")
    if sys.platform == "linux":
        return p.device.startswith("/dev/ttyACM") or p.device.startswith("/dev/ttyUSB")
    if sys.platform == "win32":
        return p.device.upper().startswith("COM") and p.vid is not None
    return False


def scan_ports(ports: list, espressif_only: bool = False) -> Optional[str]:
    candidates = [p for p in ports if is_candidate(p)]
    # Prefer a native-USB ESP32, so JSON doesn't land on some other board.
    remaining = [p.device for p in candidates if p.vid == ESPRESSIF_VID]
    if not remaining and not espressif_only:
        remaining = [p.device for p in candidates]
    remaining.sort()
    if not remaining:
        return None
    if len(remaining) > 1:
        warn_once(f"multiple devices found {remaining}, using {remaining[0]}")
    return remaining[0]


def detect_port(espressif_only: bool = False) -> Optional[str]:
    """MIQIPET_PORT, then the config's serial_port if plugged in, then a scan."""
    override = os.environ.get("MIQIPET_PORT")
    if override:
        return override
    ports = list_ports.comports()
    configured = configured_port()
    if configured:
        wanted = os.path.normcase(configured)
        if any(os.path.normcase(p.device) == wanted for p in ports):
            return configured
        warn_once(f"configured serial_port {configured} not found, scanning instead")
    return scan_ports(ports, espressif_only)


def is_espressif(port: str) -> bool:
    try:
        return any(p.device == port and p.vid == ESPRESSIF_VID for p in list_ports.comports())
    except Exception:
        return False


def boards_path() -> Path:
    """Boards this daemon has seen on USB. Its own file: the config file belongs to the page."""
    return config_path().with_name("boards.json")


def ble_name_for(serial_number: Optional[str]) -> Optional[str]:
    """The name an ESP32-C3 advertises, from the MAC its USB port reports as serial number.

    The firmware names itself after the Bluetooth MAC, which is the base MAC plus 2.
    """
    try:
        mac = int((serial_number or "").replace(":", ""), 16)
    except ValueError:
        return None
    if not serial_number or serial_number.count(":") != 5:
        return None
    bt = (mac + 2) & 0xFFFFFFFFFFFF
    return f"{BLE_NAME_PREFIX}{(bt >> 8) & 0xFF:02X}{bt & 0xFF:02X}"


def ble_name_variants(name: str) -> set:
    """Every name the same board may advertise: the one given plus its old/new counterpart.

    MiqiPet-AB0A and clawd-mood-AB0A are one board on two firmware versions. boards.json written
    before the rename, MIQIPET_BLE_NAME and the config's ble_name may hold either form.
    """
    variants = {name}
    for prefix, other in ((BLE_NAME_PREFIX, BLE_NAME_PREFIX_OLD), (BLE_NAME_PREFIX_OLD, BLE_NAME_PREFIX)):
        if name.startswith(prefix):
            variants.add(other + name[len(prefix):])
    return variants


def known_boards() -> list:
    try:
        names = json.loads(boards_path().read_text(encoding="utf-8")).get("ble_names", [])
        return [n for n in names if isinstance(n, str)]
    except FileNotFoundError:
        return []
    except Exception as e:
        warn_once(f"ignoring {boards_path()}: {e}")
        return []


def remember_board(port: str) -> None:
    """Pin Bluetooth to the boards plugged in here, so it never picks a neighbour's."""
    try:
        info = next((p for p in list_ports.comports() if p.device == port), None)
        if info is None or info.vid != ESPRESSIF_VID:
            return
        name = ble_name_for(info.serial_number)
        names = known_boards()
        if name is None or (names and names[0] == name):
            return
        # Also drops the same board under its old name, so the file migrates to the new form.
        names = [name] + [n for n in names if n not in ble_name_variants(name)][: KNOWN_BOARDS_MAX - 1]
        path = boards_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"ble_names": names}) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except Exception as e:
        warn_once(f"cannot remember board: {e}")


def ble_wanted() -> list:
    """Names Bluetooth may connect to, most recent first.

    Never any board in range: that could be a neighbour's, and scanning for nothing would
    ask macOS users for Bluetooth access they never wanted.
    """
    pinned = os.environ.get("MIQIPET_BLE_NAME") or configured("ble_name")
    return [pinned] if pinned else known_boards()


def ble_enabled() -> bool:
    if os.environ.get("MIQIPET_BLE", "1") == "0" or not ble_wanted():
        return False
    try:
        import bleak  # noqa: F401  only loaded when there is no board on USB
    except Exception as e:
        warn_once(f"Bluetooth unavailable: {e}")
        return False
    return True


class BleLink:
    """The board over Bluetooth LE. bleak is asyncio, so it runs on its own thread and loop."""

    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.pending: collections.deque = collections.deque(maxlen=BLE_BACKLOG)
        self.wake: Optional[asyncio.Event] = None
        self.connected = threading.Event()
        self.first_scan = threading.Event()  # set once the first scan finished, found or not
        self.found = False
        self.task: Optional[asyncio.Future] = None
        threading.Thread(target=self._thread, name="ble", daemon=True).start()

    def _thread(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.wake = asyncio.Event()
        self.task = self.loop.create_task(self._run())
        try:
            self.loop.run_until_complete(self.task)
        except asyncio.CancelledError:
            pass

    def send(self, line: str, note: str) -> None:
        self.loop.call_soon_threadsafe(self._push, line, note)

    def _push(self, line: str, note: str) -> None:
        self.pending.append((line, note))
        self.wake.set()

    def stop(self) -> None:
        if self.task is not None:
            self.loop.call_soon_threadsafe(self.task.cancel)

    async def _find(self):
        from bleak import BleakScanner

        # Either firmware's name for every wanted board, see ble_name_variants().
        wanted = {v for n in ble_wanted() for v in ble_name_variants(n)}

        def match(device, adv) -> bool:
            if BLE_SERVICE_UUID not in [u.lower() for u in adv.service_uuids]:
                return False
            # The name comes in the scan response, so a wanted board may match a moment later.
            return (adv.local_name or device.name) in wanted

        return await BleakScanner.find_device_by_filter(match, timeout=BLE_SCAN_S)

    async def _run(self) -> None:
        from bleak import BleakClient

        while True:
            try:
                device = await self._find()
            except Exception as e:  # Bluetooth off, or no permission to use it
                warn_once(f"Bluetooth scan failed: {e}")
                device = None
            self.found = self.found or device is not None
            self.first_scan.set()
            if device is None:
                await asyncio.sleep(BLE_RETRY_S)
                continue
            try:
                async with BleakClient(device, disconnected_callback=lambda _: self.wake.set()) as client:
                    self.connected.set()
                    print(f"  Bluetooth: connected to {device.name or device.address}"
                          f"{f', sending {len(self.pending)} queued' if self.pending else ''}")
                    _warned.clear()  # the next drop should be logged again
                    await self._pump(client)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                warn_once(f"Bluetooth: {e}")
            if self.connected.is_set():
                self.connected.clear()
                print("  !! Bluetooth: disconnected; queueing until it is back", file=sys.stderr)
            await asyncio.sleep(1.0)

    async def _pump(self, client) -> None:
        chunk = max(20, client.mtu_size - 3)  # one ATT write carries MTU - 3 bytes
        while client.is_connected:
            if not self.pending:
                self.wake.clear()
                await self.wake.wait()
                continue
            line, note = self.pending[0]
            data = (line + "\n").encode()
            for i in range(0, len(data), chunk):
                # Acknowledged writes: without a response, a line written as the link dies is
                # lost silently. A failed write keeps the line queued; the board drops a torn one.
                await client.write_gatt_char(BLE_RX_UUID, data[i:i + chunk], response=True)
            self.pending.popleft()
            print(f"  -> {note} (bt)")


def open_serial(port: str) -> serial.Serial:
    # POSIX lets two processes open one port and steal each other's bytes; exclusive=True (flock)
    # makes the second open fail. Windows ports are exclusive anyway and pyserial rejects the flag.
    extra = {} if sys.platform == "win32" else {"exclusive": True}
    ser = serial.Serial(
        port, BAUD_RATE, timeout=1, dsrdtr=False, rtscts=False, **extra,
    )
    try:
        # Suppress reset on open
        try:
            ser.dtr = False
            ser.rts = False
        except OSError as e:
            # Virtual ports have no modem lines; pyserial's own open() ignores these too.
            if e.errno not in (errno.EINVAL, errno.ENOTTY):
                raise
        time.sleep(0.5)
        ser.read(1000)  # drain boot output
        time.sleep(1.0)
        ser.read(1000)
    except Exception:
        ser.close()
        raise
    return ser


class SerialLink:
    """The serial port, which can vanish and come back while the daemon runs."""

    def __init__(self, port: Optional[str], ble: Optional[BleLink] = None) -> None:
        self.ser: Optional[serial.Serial] = open_serial(port) if port else None
        if port:
            remember_board(port)
        # Once on an ESP32, wait for one to come back. Falling back to the other board
        # left plugged in would succeed and then keep us there for good.
        self.espressif_only = is_espressif(port) if port else True
        self.retry_at = 0.0
        self.dropped = 0
        self.ble = ble  # takes over while there is no board on USB
        self.port = port
        self.released = False   # {"ctl":"release"}: closed on purpose (flashing), stays closed
        self.dev: Optional[dict] = None   # the board's last {"dev":...} report
        if self.ser is not None:
            self._hello()
        threading.Thread(target=self._read_loop, name="serial-read", daemon=True).start()

    def forward(self, line: str, note: str) -> None:
        """note: what the log says about the line (summary()), never the line itself."""
        if self.released:
            self.dropped += 1
            return
        if self.ser is None and not self._reopen():
            self._fallback(line, note)
            return
        if not self._write(line):
            # An unplug nobody wrote through leaves a dead handle while the board may already
            # be back, so try once now instead of after the reconnect interval.
            self.retry_at = 0.0
            if not (self._reopen() and self._write(line)):
                self._fallback(line, note)
                return
        print(f"  -> {note}")

    def _fallback(self, line: str, note: str) -> None:
        if self.ble is None and ble_enabled():
            print("  Bluetooth: no board on USB, looking for one nearby")
            self.ble = BleLink()
        if self.ble is not None:
            self.ble.send(line, note)  # logged when it is actually written
        else:
            self.dropped += 1

    def _write(self, line: str) -> bool:
        try:
            self.ser.write((line + "\n").encode())
            self.ser.flush()
        except Exception as e:  # flush() can raise termios.error, which isn't an OSError
            self._disconnect(e)
            return False
        return True

    def _disconnect(self, reason: Exception) -> None:
        print(f"  !! serial error: {reason}; dropping messages until it reconnects", file=sys.stderr)
        try:
            self.ser.close()
        except Exception:
            pass  # already gone
        self.ser = None
        self.dev = None
        self.retry_at = time.monotonic() + RECONNECT_INTERVAL_S

    def _hello(self) -> None:
        """Ask the board for its {"dev":...} line. Firmware before it ignores the line."""
        try:
            self.ser.write(b'{"hello":1}\n')
            self.ser.flush()
        except Exception:
            pass   # the next forward() notices a dead port

    def _read_loop(self) -> None:
        """What the board prints: only the {"dev":...} line matters, the rest is its log."""
        while True:
            ser = self.ser
            if ser is None:
                time.sleep(0.2)
                continue
            try:
                raw = ser.readline()   # timeout=1
            except Exception:
                time.sleep(0.5)        # unplugged or closed under us; the writer handles it
                continue
            if not raw.startswith(b'{"dev"'):
                continue
            try:
                obj = json.loads(raw.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if isinstance(obj, dict) and isinstance(obj.get("dev"), dict):
                self.dev = obj["dev"]

    def release(self) -> None:
        self.released = True
        ser, self.ser = self.ser, None
        self.dev = None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        print("  Serial: released (flashing?)")

    def resume(self) -> None:
        if self.released:
            self.released = False
            self.retry_at = 0.0
            print("  Serial: resumed")
        if self.ser is None:
            self._reopen()

    def reopen(self) -> None:
        ser, self.ser = self.ser, None
        if ser is not None:
            try:
                ser.close()
            except Exception:
                pass
        self.dev = None
        self.retry_at = 0.0
        self.espressif_only = False   # the configured port may be any board
        if not self.released:
            self._reopen()

    def status(self) -> dict:
        if self.released:
            link = "released"
        elif self.ser is not None:
            link = "usb"
        elif self.ble is not None and self.ble.connected.is_set():
            link = "ble"
        else:
            link = "none"
        return {"link": link, "port": self.port if self.ser is not None else None, "dev": self.dev,
                "dropped": self.dropped}

    def _reopen(self) -> bool:
        # Opening takes about 3.5 s, but only a port that exists gets that far. Clients don't
        # wait on us and their messages sit in the TCP backlog (see LISTEN_BACKLOG), so doing
        # it inline is fine.
        if time.monotonic() < self.retry_at:
            return False
        try:
            port = detect_port(self.espressif_only)
            if port is None:
                self.retry_at = time.monotonic() + RECONNECT_INTERVAL_S
                return False
            self.ser = open_serial(port)
            self.port = port
            self.espressif_only = is_espressif(port)
            self._hello()
        except Exception as e:
            warn_once(f"reopen failed: {e}")
            self.retry_at = time.monotonic() + RECONNECT_INTERVAL_S
            return False
        print(f"  Serial: {port} is back, {self.dropped} message(s) were dropped")
        remember_board(port)
        if self.ble is not None:  # the board is on USB again: the cable wins
            self.ble.stop()
            self.ble = None
            print("  Bluetooth: stopped, using USB")
        self.dropped = 0
        _warned.clear()  # the next unplug should be logged again
        return True


class Subscribers:
    """Connections that asked for a copy of every line.

    Sends never block: the accept loop is serial, so a subscriber that stops reading is dropped
    rather than waited for. It reconnects and catches up from the replay buffer.
    """

    def __init__(self) -> None:
        self.conns: list = []
        # (session, agent or None) -> (monotonic time, line), oldest first. Only to replay: the
        # lines themselves are still forwarded untouched.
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
        if not isinstance(obj, dict) or "cfg" in obj:
            return   # settings are the board's, not a session's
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


def for_board(line: str, obj) -> str:
    """The line as the board gets it: without "x", the desktop pet's fields (hook.py's
    desktop_fields: working directory, terminal), which would push a line over the firmware's
    320-byte LINE_MAX. Lines without it are forwarded byte for byte."""
    if not isinstance(obj, dict) or "x" not in obj:
        return line
    return json.dumps({k: v for k, v in obj.items() if k != "x"}, ensure_ascii=False, separators=(",", ":"))


def summary(line: str, obj) -> str:
    """What the log says about a line: what happened to which session, never its name, title or
    folder. A settings line is only settings, so it is logged as is."""
    if not isinstance(obj, dict):
        return "?"
    if "cfg" in obj:
        return line
    words = [str(obj[k])[:32] for k in ("state", "event", "src") if obj.get(k)]
    who = str(obj.get("session") or "default")[:16]
    if obj.get("agent"):
        who += "/" + str(obj["agent"])[:16]
    return " ".join(words + [who] + [k for k in ("end", "gone", "quiet") if obj.get(k)])


def authorized(obj) -> bool:
    """The line carries this run's token (see daemon.port)."""
    token = obj.get("token") if isinstance(obj, dict) else None
    return isinstance(token, str) and hmac.compare_digest(token.encode(), TOKEN.encode())


def first_object(line: str):
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def control_of(line: str) -> Optional[str]:
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return None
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


def handle_control(conn: socket.socket, link: "SerialLink", ctl: str) -> None:
    """Answer first: resume and reopen open the port (about 1.5 s), so the client asks for
    "status" again rather than waiting on this connection."""
    if ctl == "release":
        link.release()
    elif ctl == "hello" and link.ser is not None:
        link._hello()
    reply = {"ok": ctl in ("status", "release", "resume", "reopen", "hello"), "proto": PROTOCOL, **link.status()}
    try:
        conn.settimeout(1.0)
        conn.sendall((json.dumps(reply, ensure_ascii=False) + "\n").encode("utf-8"))
    except OSError:
        pass
    if ctl == "resume":
        link.resume()
    elif ctl == "reopen":
        link.reopen()


def is_subscription(line: str) -> bool:
    try:
        obj = json.loads(line)
    except json.JSONDecodeError:
        return False
    return isinstance(obj, dict) and "sub" in obj


def daemon_answers(port: int) -> bool:
    """Something at port answers {"ctl":"status"} like a daemon (with a status, or refusing it
    for want of a token). A daemon from before control lines forwards the line to its board and
    answers nothing: not recognised, but it wrote the legacy portfile, which check_singleton reads."""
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
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind(("127.0.0.1", preferred))
    except OSError:
        if env_forced:
            raise
        # A daemon that does not take the lock (an older one, whose portfile was removed) holds
        # the usual port: a second one would split the hooks between them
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
    lock file to be had (an unwritable folder): then only check_singleton() guards."""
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


def portfile_port(path: Path) -> Optional[int]:
    return portfile_endpoint(path)[0]


def check_singleton() -> None:
    """A daemon that predates the lock, still running: it answers at the port the legacy portfile
    names. (daemon.port is only written by daemons that take the lock, and we hold it: stale.)"""
    port = portfile_port(LEGACY_PORTFILE)
    if port is None:
        return
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.1):
            sys.exit("Another MiqiPet daemon is already running.")
    except OSError:
        pass  # stale portfile — take over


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


def write_portfiles(port: int) -> None:
    write_private(portfile_path(), f"{port}\n{TOKEN}\n")
    try:
        write_private(LEGACY_PORTFILE, str(port))
    except OSError as e:
        warn_once(f"cannot write {LEGACY_PORTFILE}: {e}")


def ensure_portfiles(port: int) -> None:
    """Self-heal while we hold daemon.lock: if daemon.port was removed or overwritten by an exiting
    older daemon, restore it so the app and hooks never get wedged offline."""
    cur_port, cur_token = portfile_endpoint(portfile_path())
    if cur_port == port and cur_token and hmac.compare_digest(cur_token.encode(), TOKEN.encode()):
        return
    try:
        write_portfiles(port)
    except OSError as e:
        warn_once(f"cannot restore {portfile_path()}: {e}")


def remove_own_portfile(port: int) -> None:
    """Only while daemon.port still names THIS daemon (both port and token): two consecutive daemons
    share DEFAULT_TCP_PORT (48756), so checking the port alone lets an exiting daemon delete its
    replacement's fresh portfiles."""
    pf = portfile_path()
    cur_port, cur_token = portfile_endpoint(pf)
    if cur_port != port or not cur_token or not hmac.compare_digest(cur_token.encode(), TOKEN.encode()):
        return
    for path in (pf, LEGACY_PORTFILE):
        try:
            if path == pf or portfile_port(path) == port:
                path.unlink()
        except OSError:
            pass


def trim_log() -> None:
    """stdout is a file opened by whoever started us (hook.py, the app), appended to for as long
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
    install_signal_handlers()
    trim_log()
    if not take_lock():
        sys.exit("Another MiqiPet daemon is already running.")
    check_singleton()

    forced = os.environ.get("MIQIPET_PORT_TCP")
    preferred = int(forced) if forced else DEFAULT_TCP_PORT
    server, actual_port = bind_listen(preferred, forced is not None)
    write_portfiles(actual_port)
    atexit.register(remove_own_portfile, actual_port)

    # Started for a subscriber: no board is fine
    keep_running = os.environ.get("MIQIPET_KEEP_RUNNING") == "1"
    serial_port = detect_port()
    ble = None
    if serial_port is None and ble_enabled():
        ble = BleLink()
        if not keep_running:
            # Same rule as USB: no board at startup, no daemon. The first scan decides.
            ble.first_scan.wait(BLE_SCAN_S + 5)
            if not ble.found:
                sys.exit(NO_DEVICE_MESSAGE)
    if serial_port is None and ble is None and not keep_running:
        sys.exit(NO_DEVICE_MESSAGE)
    try:
        link = SerialLink(serial_port, ble)
    except Exception as e:
        sys.exit(f"Cannot open {serial_port}: {e}")
    print(f"MiqiPet daemon started (protocol {PROTOCOL})")
    print(f"  TCP:    127.0.0.1:{actual_port}")
    print(f"  Portfile: {portfile_path()} (and {LEGACY_PORTFILE})")
    print(f"  Serial: {serial_port or ('none, using Bluetooth' if ble else 'none, subscribers only')}")
    print("  Ready!")

    subscribers = Subscribers()
    trim_at = time.monotonic() + LOG_CHECK_S
    server.settimeout(10.0)
    while True:
        try:
            conn, _ = server.accept()
        except socket.timeout:
            ensure_portfiles(actual_port)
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
        lines = [line.strip() for line in read_lines(conn)]
        lines = [line for line in lines if line]
        if lines and is_subscription(lines[0]):
            if authorized(first_object(lines[0])):
                subscribers.add(conn)  # stays open; anything after the request is ignored
            else:
                refuse(conn, "subscriber")
                ensure_portfiles(actual_port)
            continue
        ctl = control_of(lines[0]) if lines else None
        if ctl is not None:
            if authorized(first_object(lines[0])):
                with conn:
                    handle_control(conn, link, ctl)
            else:
                refuse(conn, "control line")
                ensure_portfiles(actual_port)
            continue
        with conn:
            for line in lines:
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    print(f"  !! bad JSON ({len(line)} bytes)", file=sys.stderr)
                    continue
                if isinstance(obj, dict) and "token" in obj:
                    if not authorized(obj):
                        print("  !! dropped a line with a wrong token", file=sys.stderr)
                        continue
                    del obj["token"]   # never forwarded: not to the board, not to subscribers
                    line = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
                subscribers.broadcast(line, obj)
                board_line = for_board(line, obj)
                link.forward(board_line, summary(board_line, obj))


if __name__ == "__main__":
    main()
