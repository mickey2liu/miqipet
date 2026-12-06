"""The board (the physical MiqiPet screen), for the settings window's Buddy page, the styles page's
board mode and the menu.

Everything goes through the daemon (hook/plugin/scripts/daemon.py), which owns the serial port:

- status: a {"ctl":"status"} line; the daemon answers with the link (usb / ble / none /
  released), the port and the board's last {"dev":...} report (firmware version, chip id, theme,
  rotation, brightness, the theme ids the firmware has). A daemon from before control lines
  answers nothing: `supported` is False and the page says to restart MiqiPet.
- settings: an ordinary {"cfg":{...}} line. The values are remembered in config.json's last_sent,
  and re-sent after flashing, which erases the board's saved settings.
- the serial port: config.json's serial_port, then {"ctl":"reopen"}.
- flashing: a local .bin (a build of one's own, or the merged image from the repository's firmware
  releases), {"ctl":"release"} so the daemon lets go of the port, esptool writes the merged image at 0x0,
  {"ctl":"resume"}, then last_sent again. USB only; Bluetooth cannot flash.

The pet never sees any of this: it ignores cfg lines and control lines are not forwarded.
Standard library apart from pyserial (port list) and esptool (flashing), both in pyproject.toml.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import core
from i18n import tr

CFG_KEYS = ("theme", "rotation", "brightness")
CFG_DEFAULTS = {"theme": 1, "rotation": 1, "brightness": 100}
MAX_LINE_BYTES = 319          # the firmware's LINE_MAX minus the newline
ESPRESSIF_VID = 0x303A
FIRMWARE_MAX_BYTES = 4 * 1024 * 1024   # the whole flash
FLASH_BAUD = "460800"
TEST_DONE_AFTER_S = 2.0
TEST_END_AFTER_S = 3.0
RESUME_WAIT_S = 12.0           # after flashing: the board reboots, the daemon reopens the port


# The app points this at its log(), which also writes desktop.log; until
# then, and if it fails, lines go to stderr
log_sink = None


def log(message: str) -> None:
    text = f"[hardware] {message}"
    if log_sink is not None:
        try:
            log_sink(text)
            return
        except Exception:   # noqa: BLE001  - logging must never break flashing
            pass
    if sys.stderr is not None:   # None in a windowed build
        with contextlib.suppress(OSError, ValueError):
            print(text, file=sys.stderr, flush=True)


# ── The daemon ───────────────────────────────────────────────────

_old_daemon = {"port": None, "until": 0.0}


def endpoint() -> tuple[int, str | None] | None:
    """(port, token) of the daemon, the same rules as hook.py's read_endpoint(): <config dir>/daemon.port
    (line 1 the port, line 2 the token control lines must carry), else the legacy <tempdir>/miqipet.port
    (the port alone) of a daemon from before the token."""
    return core.daemon_endpoint()


def _answers(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def control(ctl: str, timeout: float = 3.0) -> dict | None:
    """The daemon's answer to {"ctl": ctl}; None without a daemon, {} from one that predates
    control lines (it forwards the line to the board and says nothing; such a daemon is not
    asked again for a minute, so the board does not get a stream of lines it does not know),
    and {} when the daemon refuses the line (its token is not the one in daemon.port)."""
    found = endpoint()
    if found is None:
        return None
    port, token = found
    if _old_daemon["port"] == port and time.monotonic() < _old_daemon["until"]:
        return {}
    request = {"ctl": ctl, **({"token": token} if token else {})}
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
    if not isinstance(reply, dict) or not reply:
        _old_daemon.update(port=port, until=time.monotonic() + 60)
        return {}
    return reply


def send_line(obj: dict) -> bool:
    """An ordinary line (cfg, a test creature). Carries the token when there is one: the daemon
    drops a line whose token is wrong, and takes the token off before forwarding."""
    found = endpoint()
    if found is None:
        return False
    port, token = found
    if token:
        obj = {**obj, "token": token}
    line = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1.0) as conn:
            conn.sendall((line + "\n").encode("utf-8"))
        return True
    except OSError:
        return False


# ── config.json (shared with hook.py and daemon.py) ────

_config_lock = threading.Lock()


def valid_cfg_value(key: str, value) -> bool:
    if not isinstance(value, int) or isinstance(value, bool):
        return False
    if key == "theme":
        return 1 <= value <= 255
    if key == "rotation":
        return 0 <= value <= 3
    return 10 <= value <= 100


def read_config() -> dict:
    try:
        raw = json.loads(core.config_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        raw = {}
    except (OSError, ValueError) as e:
        log(f"config unreadable: {e}")
        raw = {}
    return raw if isinstance(raw, dict) else {}


def write_config(config: dict) -> None:
    path = core.config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(config, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def last_sent(config: dict | None = None) -> dict:
    config = read_config() if config is None else config
    last = config.get("last_sent") if isinstance(config.get("last_sent"), dict) else {}
    return {k: last[k] if valid_cfg_value(k, last.get(k)) else CFG_DEFAULTS[k] for k in CFG_KEYS}


# ── Ports ────────────────────────────────────────────────────────

def serial_ports() -> list:
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    out = []
    for p in list_ports.comports():
        if sys.platform == "darwin" and not p.device.startswith("/dev/cu."):
            continue
        if p.device in ("/dev/cu.Bluetooth-Incoming-Port", "/dev/cu.debug-console"):
            continue
        out.append({"device": p.device, "description": p.description or "", "espressif": p.vid == ESPRESSIF_VID})
    out.sort(key=lambda p: (not p["espressif"], p["device"]))
    return out


# ── Firmware ─────────────────────────────────────────────────────

def board_manifest() -> dict:
    """The board's themes as this app knows them: {id: {name, tagline, squad}} from web/board/
    (tools/build.py copies firmware/previews/ there). Every theme the firmware source has."""
    try:
        manifest = json.loads((core.BASE / "web" / "board" / "manifest.json").read_text(encoding="utf-8"))
        return {int(t["id"]): t for t in manifest["themes"]}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def enabled() -> bool:
    """The Buddy page, the styles page's board mode and the menu's board lines: off unless
    MIQIPET_BUDDY=1 (there is no board for sale; a checkout testing one turns it on)."""
    return os.environ.get("MIQIPET_BUDDY") == "1"


class Flasher:
    """One flash at a time, on its own thread; the page polls state()."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        self.stage = "idle"     # idle / writing / restarting / done / error
        self.pct = 0
        self.message = ""
        self.version = None

    def state(self) -> dict:
        return {"stage": self.stage, "pct": self.pct, "message": self.message, "version": self.version}

    def busy(self) -> bool:
        return self.stage in ("writing", "restarting")

    def start(self, port: str, source: str) -> dict:
        """source: the path of a local .bin."""
        with self.lock:
            if self.busy():
                return {"ok": False, "explain": tr("正在烧录")}
            self.reset()
            self.stage = "writing"
        threading.Thread(target=self._run, args=(port, source), name="flash", daemon=True).start()
        return {"ok": True}

    def _fail(self, message: str) -> None:
        log(f"flash failed: {message}")
        self.stage, self.message = "error", message

    def _run(self, port: str, source: str) -> None:
        try:
            if not 0 < Path(source).stat().st_size <= FIRMWARE_MAX_BYTES:   # before reading it all
                return self._fail(tr("固件文件大小不对"))
            image = Path(source).read_bytes()
            self.version = Path(source).name
            if not 0 < len(image) <= FIRMWARE_MAX_BYTES:
                return self._fail(tr("固件文件大小不对"))
            with tempfile.TemporaryDirectory(prefix="miqipet-fw-") as tmp:
                path = Path(tmp) / "miqipet-esp32c3.bin"
                path.write_bytes(image)
                self._write(port, path)
        except Exception as e:   # never leave the port released
            self._fail(tr("烧录出错：{0}", e))
            control("resume")

    def _write(self, port: str, path: Path) -> None:
        import esptool   # imported here: only flashing needs it

        self.stage, self.pct = "writing", 0
        released = control("release")
        if released is None:
            return self._fail(tr("后台没有运行"))
        if not released.get("ok"):
            # A daemon too old for control lines (or refusing them) still holds the port: esptool
            # would fail on it, or both would write at once
            return self._fail(tr("后台没能让出串口（版本太旧），退出 MiqiPet 再打开后重试"))
        time.sleep(0.5)
        try:
            with _esptool_output(self) as out:
                esptool.main(["--chip", "esp32c3", "--port", port, "--baud", FLASH_BAUD,
                              "write-flash", "0x0", str(path)])
        except (Exception, SystemExit) as e:
            tail = " ".join(out.text.strip().splitlines()[-2:])
            log(f"esptool: {e!r}; {tail}")
            control("resume")
            return self._fail(tr("写入失败：{0}", e or tail) + (tr("（板子插好了吗？换一根能传数据的线再试）") if "connect" in str(e).lower() else ""))
        self.stage, self.pct = "restarting", 100
        control("resume")
        deadline = time.monotonic() + RESUME_WAIT_S
        while time.monotonic() < deadline:
            time.sleep(1.0)
            status = control("status") or {}
            if status.get("link") == "usb" and status.get("dev"):
                break
            control("hello")
        resend_settings()
        time.sleep(0.5)
        control("hello")   # so the next status shows the settings just sent, not the erased defaults
        self.stage, self.message = "done", tr("烧录完成")
        log(f"flashed {self.version} on {port}")


class _EsptoolOutput:
    """What esptool says while flashing: the last lines, kept for the error message (and its
    warnings and errors logged); its progress bar sets the page's percentage."""

    def __init__(self, flasher: Flasher) -> None:
        self.flasher = flasher
        self.text = ""

    def keep(self, line: str) -> None:
        self.text = (self.text + line + "\n")[-4000:]


@contextlib.contextmanager
def _esptool_output(flasher: Flasher):
    """esptool 5 writes everything through its logger singleton (esptool.logger.log): for the
    flash, a logger of ours is installed there, so nothing swaps the process's stdout or stderr
    under the app's other threads. Flasher runs one flash at a time."""
    from esp_pylib.logger import EspLog
    from esptool.logger import TemplateLogger, log as esptool_log

    out = _EsptoolOutput(flasher)

    class Logger(TemplateLogger):
        def print(self, *args, **kwargs):
            out.keep(kwargs.get("sep", " ").join(str(a) for a in args))

        def note(self, message):
            out.keep(f"Note: {message}")

        def warning(self, message):
            out.keep(f"Warning: {message}")
            log(f"esptool warning: {message}")

        def error(self, message):
            out.keep(f"Error: {message}")
            log(f"esptool error: {message}")

        def stage(self, finish=False):
            pass

        def progress_bar(self, cur_iter, total_iters, prefix="", suffix="", bar_length=30):
            if total_iters:
                flasher.pct = max(0, min(100, int(cur_iter * 100 / total_iters)))

        def set_verbosity(self, verbosity):
            pass

    saved = EspLog.instance
    esptool_log.set_logger(Logger())
    try:
        yield out
    finally:
        EspLog.instance = saved


flasher = Flasher()


# ── What the page calls ──────────────────────────────────────────

def status() -> dict:
    reply = control("status")
    config = read_config()
    dev = (reply or {}).get("dev") if isinstance((reply or {}).get("dev"), dict) else None
    known = board_manifest()
    has = set(dev.get("themes") or []) if dev else set()
    themes = [{"id": i, "name": tr(t.get("name", str(i))), "tagline": tr(t.get("tagline", "")),
               "squad": f"/web/board/{t['scenes']['squad']['file']}" if isinstance(t.get("scenes"), dict) and "squad" in t["scenes"] else None,
               "fps": (t["scenes"]["squad"].get("fps") or 10) if isinstance(t.get("scenes"), dict) and "squad" in t["scenes"] else None,
               "on_board": i in has if dev else None}
              for i, t in sorted(known.items())]
    return {
        "daemon": reply is not None,
        "supported": bool(reply),          # {} = a daemon from before control lines
        "link": (reply or {}).get("link", "none"),
        "port": (reply or {}).get("port"),
        "dev": dev,
        "ports": serial_ports(),
        "serial_port": config.get("serial_port") if isinstance(config.get("serial_port"), str) else None,
        "settings": last_sent(config),
        "themes": themes,
        "flash": flasher.state(),
    }


def send_settings(changes: dict) -> dict:
    """{"theme": N, "rotation": R, "brightness": B}, any subset. Sent even when unchanged (the
    board may have been reflashed or replaced); remembered in last_sent."""
    requested = {k: changes[k] for k in CFG_KEYS if k in changes}
    if not requested or any(not valid_cfg_value(k, v) for k, v in requested.items()):
        return {"ok": False, "explain": tr("设置的值不对")}
    line = {"cfg": requested}
    if len(json.dumps(line, separators=(",", ":")).encode("utf-8")) > MAX_LINE_BYTES:
        return {"ok": False, "explain": tr("设置太长")}
    with _config_lock:
        config = read_config()
        sent = send_line(line)
        config["last_sent"] = {**last_sent(config), **requested}
        config["unsent"] = [] if sent else [k for k in CFG_KEYS if k in requested]
        try:
            write_config(config)
        except OSError as e:
            return {"ok": False, "explain": tr("配置文件写不进去：{0}", e)}
    if sent:
        threading.Thread(target=lambda: (time.sleep(0.3), control("hello")), daemon=True).start()
    return {"ok": sent, "explain": None if sent else tr("后台没有运行，设置会在下次连上时补发")}


def resend_settings() -> bool:
    return send_line({"cfg": last_sent()})


def set_port(port: str | None) -> dict:
    """None: automatic (the daemon picks an ESP32). Otherwise a port the system lists."""
    if port is not None and port not in {p["device"] for p in serial_ports()}:
        return {"ok": False, "explain": tr("没有这个串口")}
    with _config_lock:
        config = read_config()
        if port is None:
            config.pop("serial_port", None)
        else:
            config["serial_port"] = port
        try:
            write_config(config)
        except OSError as e:
            return {"ok": False, "explain": tr("配置文件写不进去：{0}", e)}
    reply = control("reopen")
    if not reply:
        return {"ok": False, "explain": tr("已保存。后台太旧不能切换串口，重启 MiqiPet 后生效")}
    return {"ok": True}


_test_lock = threading.Lock()


def test_creature() -> dict:
    """A creature that works for 2 s, finishes and leaves: ordinary state lines, so it shows on
    any firmware. The pet sees it too (the daemon copies every line to subscribers)."""
    if not _test_lock.acquire(blocking=False):
        return {"ok": True}
    fields = {"session": "~test", "name": tr("测试小人"), "src": "CC", "quiet": True}
    if not send_line({"state": "working", **fields}):
        _test_lock.release()
        return {"ok": False, "explain": tr("后台没有运行")}

    def finish() -> None:
        try:
            time.sleep(TEST_DONE_AFTER_S)
            send_line({"state": "done", **fields})
            time.sleep(TEST_END_AFTER_S)
            send_line({"state": "idle", **fields, "end": True})
        finally:
            _test_lock.release()
    threading.Thread(target=finish, name="test-creature", daemon=True).start()
    return {"ok": True}


def flash(source: str) -> dict:
    s = control("status")
    if not s:
        return {"ok": False, "explain": tr("后台没有运行或太旧，重启 MiqiPet 再试")}
    port = s.get("port") or read_config().get("serial_port")
    if not port:
        espressif = [p["device"] for p in serial_ports() if p["espressif"]]
        port = espressif[0] if espressif else None
    if not port:
        return {"ok": False, "explain": tr("没有找到 USB 连着的板子。烧录要用 USB 线，蓝牙不行")}
    return flasher.start(port, source)


def menu_line() -> str | None:
    """The menu's one line about the board, from a cached status (refreshed by the app's tick)."""
    s = _menu_status
    if not s.get("supported"):
        return None
    link = s.get("link")
    if link == "usb":
        return tr("Buddy：已连接（USB）")
    if link == "ble":
        return tr("Buddy：已连接（蓝牙）")
    if link == "released":
        return tr("Buddy：正在烧录")
    return None


_menu_status: dict = {}


def refresh_menu_status() -> bool:
    """For the app's tick: True when the menu line changed."""
    global _menu_status
    before = menu_line()
    reply = control("status", timeout=1.0) or {}
    _menu_status = {"supported": bool(reply), "link": reply.get("link")}
    return menu_line() != before
