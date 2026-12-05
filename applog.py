"""The desktop app's log: stderr (when there is one) and <config dir>/desktop.log. Split out of app.py;
every module of the app logs through applog.log."""

from __future__ import annotations

import logging
import os
import sys
import threading
import time
import traceback

import core

DESKTOP_LOG = core.config_path().with_name("desktop.log")   # the frozen app has no terminal to print to
LOG_ROTATE_BYTES = 2 * 1024 * 1024   # desktop.log over this size moves to desktop.log.1 (one older copy kept)
_log_lock = threading.Lock()


def log(message: str) -> None:
    """stderr (when there is one) and <config dir>/desktop.log. Every line has the time and the thread,
    so the log shows what ran where."""
    text = f"[MiqiPet] {message}"
    if sys.stderr is not None:   # None in a PyInstaller windowed build
        try:
            print(text, file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass
    thread = threading.current_thread().name
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{thread}] {text}\n"
    with _log_lock:
        try:
            DESKTOP_LOG.parent.mkdir(parents=True, exist_ok=True)
            try:
                if DESKTOP_LOG.stat().st_size > LOG_ROTATE_BYTES:
                    os.replace(DESKTOP_LOG, DESKTOP_LOG.with_name(DESKTOP_LOG.name + ".1"))
            except FileNotFoundError:
                pass
            with open(DESKTOP_LOG, "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass


# ── uncaught exceptions: their tracebacks go into desktop.log (nothing leaves the machine) ──

def _log_traceback(where: str, exc_type, exc, tb) -> None:
    try:
        text = "".join(traceback.format_exception(exc_type, exc, tb)).rstrip()
        log(f"uncaught exception ({where}):\n{text}")
    except Exception:   # noqa: BLE001
        pass


class _PywebviewErrors(logging.Handler):
    """pywebview catches exceptions raised inside js_api methods itself and only logs them."""

    def emit(self, record: logging.LogRecord) -> None:
        if record.exc_info and record.exc_info[1] is not None:
            _log_traceback("js_api", *record.exc_info)


def hook_exceptions() -> None:
    previous_sys = sys.excepthook
    previous_thread = threading.excepthook

    def on_sys(exc_type, exc, tb):
        _log_traceback("main", exc_type, exc, tb)
        previous_sys(exc_type, exc, tb)

    def on_thread(args):
        if args.exc_type is not SystemExit:
            _log_traceback(f"thread:{getattr(args.thread, 'name', '')}", args.exc_type, args.exc_value, args.exc_traceback)
        previous_thread(args)

    sys.excepthook = on_sys
    threading.excepthook = on_thread
    logging.getLogger("pywebview").addHandler(_PywebviewErrors())
