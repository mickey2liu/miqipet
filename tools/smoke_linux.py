"""Smoke test of MiqiPet on Linux, on an X display with a window manager (tools/linux/session.sh
starts one: Xvfb, xfwm4 with its compositor, a tray). Run by .github/workflows/linux.yml against the
PyInstaller build, and from a Mac through tools/linux/run.sh (a container):

    uv run python tools/smoke_linux.py build/dist/MiqiPet --out build/linux/smoke    the packaged folder
    uv run python tools/smoke_linux.py --checkout --out build/linux/smoke            this checkout (python app.py)

Needs xdotool, xprop (x11-utils), import (ImageMagick) and xterm. Nothing touches the real ~/.miqipet
or /tmp: MIQIPET_CONFIG and TMPDIR point into --out. What it checks, each a line in the summary:

  1. --daemon (with MIQIPET_KEEP_RUNNING=1, as the app starts it) writes <config>/daemon.port, refuses
     a subscriber without the token and keeps one with it
  2. --hook cursor: its line reaches the daemon (seen by a subscriber), it exits 0 and prints nothing
     (the packaged folder: with an empty PATH)
  3. --background starts, logs "starting MiqiPet" with no Traceback, writes its
     single-instance portfile (the packaged folder: hook-exe too) and stays alive; desktop.png
  4. the pet window: the classic idle screen (mostly cream, pet.png), kept above, on every workspace,
     out of the taskbar; a session fed through the daemon reaches it (pet-session.png, for a person)
  5. a drag with the real mouse moves the window; a right click opens the menu (pet-menu.png)
  6. "settings" on the single-instance port opens the settings window (settings.png)
  7. desktop_linux.jump() brings an xterm forward from a pid inside it, and terminal_in_front() agrees
  8. restarted with click_through on: the pet is still drawn, a click on it lands in the window
     underneath and a drag moves nothing
  9. the app run once more with no compositing manager: the flat frame, no black margin (pet-flat.png)
 10. updater.py: a zip made by tools/release_linux.py's zip_folder comes back the same (modes, links,
     empty folders); links that leave the folder and a broken archive are refused; with --zip the
     real zip unpacks to exactly the build's folder; the apply script swaps fake folders and starts
     the new one, without the staged folder writes apply.failed and leaves the old one alone, and
     rolls back an incomplete new folder

 11. the hook commands, as on Windows (tools/smoke_win.py 8 to 10): hook.sh run by /bin/sh with nothing
     but sh on PATH (→ hook-exe, the packaged folder only), with only a Python, with the system's own
     /usr/bin/python3 (what most Linux users have: 3.10 on Ubuntu 22.04), with only uv; hook.py fed
     Chinese under LC_ALL=C; Cursor's, Antigravity's and Qoder's entries as tools/*_hooks.py write
     them, run the way those tools would
 12. the packaged folder once more from a folder with Chinese and a space in its name (hard links, no
     copy), its config folder named likewise: the app starts, writes hook-exe, the hooks reach its daemon
 13. with --agents (the workflow passes it when the hook-up code changed, or when asked): the real
     claude / codex / pi command lines, installed by the workflow with npm, hooked up, detected and
     taken out again through agents.run_action, in a HOME of their own. [info] lines, not failures
     (what they do without an account is theirs); opencode's, a link we make ourselves, must work

Exit code 1 when any check fails; logs and screenshots stay in --out.
"""

from __future__ import annotations

import argparse
import json
import os
import runpy
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("MIQIPET_LANG", "zh")   # the checks look for the Chinese window titles, whatever the system's language
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

RESULTS: list = []
CREAM = (0xF5, 0xEF, 0xE0)   # roughly: the classic theme's paper; judged by distance


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((bool(ok), name, detail))
    print(f"[{'ok' if ok else 'FAIL'}] {name}" + (f": {detail}" if detail and not ok else ""), flush=True)
    return bool(ok)


def note(name: str, detail: str = "") -> None:
    RESULTS.append((None, name, detail))
    print(f"[info] {name}" + (f": {detail}" if detail else ""), flush=True)


def wait_for(cond, timeout: float, every: float = 0.5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = cond()
        if value:
            return value
        time.sleep(every)
    return cond()


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


TOKENS = {}   # port -> the token read from its portfile: the daemon drops a line without it


def read_endpoint(path: Path):
    lines = read_text(path).split()
    try:
        found = (int(lines[0]), lines[1] if len(lines) > 1 else "") if lines else None
    except ValueError:
        return None
    if found:
        TOKENS[found[0]] = found[1]
    return found


def sh(*argv, timeout: float = 20) -> str:
    try:
        return subprocess.run([str(a) for a in argv], capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def screenshot(path: Path) -> bool:
    subprocess.run(["import", "-window", "root", str(path)], capture_output=True, timeout=30)
    return path.is_file() and path.stat().st_size > 1000


def kill(proc) -> None:
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.kill()


def descendants(pid: int) -> set:
    """pid and every process under it (the checkout's app is python under uv, QtWebEngine has helpers)."""
    table: dict = {}
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            fields = stat.read_text().rsplit(")", 1)[1].split()
            table.setdefault(int(fields[1]), []).append(int(stat.parent.name))
        except (OSError, ValueError, IndexError):
            continue
    found, todo = {pid}, [pid]
    while todo:
        for child in table.get(todo.pop(), []):
            if child not in found:
                found.add(child)
                todo.append(child)
    return found


def windows_of(pids: set, name: str | None = None) -> list:
    """Visible windows of these processes: (id, x, y, width, height), by xdotool."""
    out = []
    args = ["xdotool", "search", "--onlyvisible"] + (["--name", name] if name else ["--name", ""])
    for wid in sh(*args).split():
        pid = sh("xdotool", "getwindowpid", wid).strip()
        if not pid.isdigit() or int(pid) not in pids:
            continue
        geo = dict(line.split("=", 1) for line in sh("xdotool", "getwindowgeometry", "--shell", wid).split() if "=" in line)
        try:
            out.append((int(wid), int(geo["X"]), int(geo["Y"]), int(geo["WIDTH"]), int(geo["HEIGHT"])))
        except (KeyError, ValueError):
            continue
    return out


def pet_window(app) -> tuple | None:
    """The pet: the app's visible square window titled MiqiPet, a few hundred pixels wide."""
    for w in windows_of(descendants(app.pid), "^MiqiPet$"):
        if abs(w[3] - w[4]) <= 2 and 200 <= w[3] <= 600:
            return w
    return None


def deck_window(app) -> tuple | None:
    """The Command Deck: the app's visible window titled MiqiPet 副屏看板."""
    found = windows_of(descendants(app.pid), "^MiqiPet 副屏看板$")
    return found[0] if found else None


def pixels(path: Path, box: tuple) -> list:
    """The colours of a 9 × 9 grid of points inside box (x, y, w, h) of a screenshot."""
    x, y, w, h = box
    text = sh("convert", str(path), "-crop", f"{w}x{h}+{x}+{y}", "+repage", "-resize", "9x9!", "-depth", "8", "txt:-")
    found = []
    for line in text.splitlines()[1:]:
        try:
            rgb = line.split("(", 1)[1].split(")", 1)[0].split(",")[:3]
            found.append(tuple(min(255, int(float(v))) for v in rgb))
        except (IndexError, ValueError):
            continue
    return found


def share(colours: list, colour: tuple, within: int = 40) -> float:
    if not colours:
        return 0.0
    return sum(1 for c in colours if all(abs(a - b) <= within for a, b in zip(c, colour))) / len(colours)


def differing(a: list, b: list, by: int = 24) -> int:
    """How many of two grids' points differ by more than `by` in some channel."""
    return sum(1 for p, q in zip(a, b) if any(abs(x - y) > by for x, y in zip(p, q))) + abs(len(a) - len(b))


def viewer_sees(port: int, token: str, marker: str, run=None, timeout: float = 15) -> bool:
    """Subscribes to the daemon as the app does, calls run(), and waits for a line containing marker
    (a new subscriber is first replayed every session's latest line, so run may be None)."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall((json.dumps({"sub": "viewer", "token": token}) + "\n").encode())
            if run is not None:
                time.sleep(0.5)
                run()
            deadline, seen = time.monotonic() + timeout, b""
            while time.monotonic() < deadline:
                s.settimeout(max(0.1, deadline - time.monotonic()))
                try:
                    chunk = s.recv(4096)
                except socket.timeout:
                    break
                if not chunk:
                    break
                seen += chunk
                if marker.encode() in seen:
                    return True
    except OSError:
        pass
    return False


def send_control(endpoint, command: str) -> bool:
    port, token = endpoint
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall(f"{token} {command}\n".encode())
            s.settimeout(10)
            return s.recv(64).strip() == b"ok"
    except OSError:
        return False


def feed(port: int, line: dict) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
            s.sendall((json.dumps({**line, "token": TOKENS.get(port, "")}) + "\n").encode())
        return True
    except OSError:
        return False


def seen_after(port: int, token: str, marker: str, run, timeout: float = 15) -> tuple:
    """(a subscriber saw a line with marker, what run() returned). run() is called either way."""
    box: dict = {}

    def call():
        box["result"] = run()

    seen = viewer_sees(port, token, marker, call, timeout)
    if "result" not in box:   # the daemon was not there to subscribe to
        call()
    return seen, box["result"]


def plugin_root(folder: Path | None) -> Path:
    """The plugin the app uses: the snapshot inside the build, or hook/ in a checkout."""
    return folder / "_internal" / "miqipet-plugin" if folder is not None else ROOT / "hook"


def bare_path(home: Path) -> str:
    """A PATH with sh and nothing else: no uv, no Python (hook.sh itself uses builtins only)."""
    bare = home / "bin-bare"
    bare.mkdir(parents=True, exist_ok=True)
    if not (bare / "sh").exists():
        os.symlink("/bin/sh", bare / "sh")
    return str(bare)


def session_start(name: str, out: Path) -> bytes:
    """Claude Code's SessionStart; the session is named after cwd's last part, which is the marker."""
    return json.dumps({"hook_event_name": "SessionStart", "session_id": f"smoke-{name}", "source": "startup",
                       "cwd": str(out / name), "transcript_path": ""}).encode()


def hook_sh_checks(exe: Path | None, scripts: Path, out: Path, env: dict, config_dir: Path, home: Path, port: int, token: str) -> None:
    """hook.sh (what Claude Code's, Codex's and WorkBuddy's hook entries run, and Cursor's, Qoder's
    and Antigravity's on Linux) with each interpreter it may find. exe: the packaged executable, None
    in a checkout (no hook-exe there)."""
    hook_sh = scripts / "hook.sh"
    if not check("hook.sh is there", hook_sh.is_file(), str(hook_sh)):
        return
    bare = {**env, "PATH": bare_path(home)}
    found = subprocess.run(["/bin/sh", "-c", "command -v uv python3 python py; true"], env=bare, capture_output=True, text=True, timeout=30)
    check("the bare PATH has no uv and no Python", found.stdout.strip() == "", found.stdout.strip())

    def run_hook(run_env: dict, name: str):
        start = time.monotonic()
        done = subprocess.run(["/bin/sh", str(hook_sh)], input=session_start(name, out), env=run_env, capture_output=True, timeout=180)
        return done, time.monotonic() - start

    def tried(label: str, run_env: dict, name: str, timeout: float = 15) -> None:
        seen, (done, took) = seen_after(port, token, name, lambda: run_hook(run_env, name), timeout)
        check(label, seen and done.returncode == 0 and done.stdout == b"",
              f"seen {seen}, exit {done.returncode}, {took:.2f} s, stdout {done.stdout[:80]!r}, {done.stderr[-300:].decode(errors='replace').strip()}")

    hook_exe = config_dir / "hook-exe"
    if exe is not None:
        # a: the config folder from MIQIPET_CONFIG, hook-exe as the app writes it
        hook_exe.write_text(f"{exe}\n", encoding="utf-8")
        tried("hook.sh with no uv and no Python hands over to the app (hook-exe → MiqiPet --hook)", bare, "hook-sh-config")
        # b: no MIQIPET_CONFIG: <HOME>/.miqipet/hook-exe. hook.py takes the config folder from the user
        # database, not from HOME, so it finds no daemon there and sends nothing: only the hand-over shows
        profile = home / "profile"
        (profile / ".miqipet").mkdir(parents=True, exist_ok=True)
        (profile / ".miqipet" / "hook-exe").write_text(f"{exe}\n", encoding="utf-8")
        by_home = {k: v for k, v in bare.items() if k != "MIQIPET_CONFIG"}
        by_home["HOME"] = str(profile)
        done, took = run_hook(by_home, "hook-sh-home")
        check("hook.sh finds hook-exe under HOME (exit 0, nothing on stdout)", done.returncode == 0 and done.stdout == b"",
              f"exit {done.returncode}, {took:.2f} s, stdout {done.stdout[:80]!r}, {done.stderr[-300:].decode(errors='replace').strip()}")
        times = [run_hook(bare, f"hook-sh-time-{i}")[1] for i in range(3)]
        note("hook.sh → MiqiPet --hook, the cost of one call", ", ".join(f"{t:.2f} s" for t in times))
        hook_exe.unlink()   # below: a line arriving proves the interpreter ran it
    try:
        # hook.py straight under a Python, Chinese on stdin and in the path, no UTF-8 locale
        payload = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "smoke-hook-py-utf8", "prompt": "來看看这个",
                              "cwd": str(out / "smoke-utf8-來"), "transcript_path": ""}, ensure_ascii=False).encode("utf-8")
        plain = {k: v for k, v in env.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING", "LANG", "LC_CTYPE")}
        plain["LC_ALL"] = "C"
        seen, done = seen_after(port, token, "smoke-utf8-", lambda: subprocess.run(
            [sys.executable, "-I", str(scripts / "hook.py")], input=payload, env=plain, capture_output=True, timeout=60))
        check("hook.py takes Chinese on stdin with LC_ALL=C", seen and done.returncode == 0,
              f"exit {done.returncode}, {done.stderr[-300:].decode(errors='replace')}")
        # only a Python on PATH (a wrapper: a link to a venv's python would lose the venv, harmless but not the point)
        only_py = home / "bin-python"
        only_py.mkdir(parents=True, exist_ok=True)
        (only_py / "python3").write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
        (only_py / "python3").chmod(0o755)
        tried("hook.sh with only a Python on PATH runs hook.py with it", {**bare, "PATH": f"{bare['PATH']}:{only_py}"}, "hook-sh-python")
        # the system's own Python, as on a user's machine without uv: 3.10 on Ubuntu 22.04 (hook.py must stay 3.9 code)
        system = "/usr/bin:/bin"
        if Path("/usr/bin/python3").exists() and not shutil.which("uv", path=system):
            version = sh("/usr/bin/python3", "-c", "import sys; print('%d.%d' % sys.version_info[:2])").strip()
            tried(f"hook.sh with the system's PATH runs hook.py with /usr/bin/python3 ({version})", {**bare, "PATH": system}, "hook-sh-system")
        else:
            note("hook.sh with the system's python3: skipped", "no /usr/bin/python3, or uv is in /usr/bin")
        uv = shutil.which("uv")
        if check("uv found (for the hook.sh → uv run branch)", uv is not None):
            only_uv = home / "bin-uv"
            only_uv.mkdir(parents=True, exist_ok=True)
            if not (only_uv / "uv").exists():
                os.symlink(uv, only_uv / "uv")
            tried("hook.sh with only uv on PATH runs `uv run hook.py`", {**bare, "PATH": f"{bare['PATH']}:{only_uv}"}, "hook-sh-uv", timeout=120)
    finally:
        if exe is not None:
            hook_exe.write_text(f"{exe}\n", encoding="utf-8")


def agent_command_checks(tools: Path, out: Path, envs: list, port: int, token: str, tag: str) -> None:
    """The hook entries as tools/cursor_hooks.py, antigravity_hooks.py and qoder_hooks.py write them
    into those tools' config (on Linux: hook.sh by sh, also from the packaged app), run the way the
    tools would, with an event on stdin: the daemon must get the line. envs: [(label, environment)]."""

    def tried(label: str, argv: list, payload_for, env: dict) -> None:
        marker = f"cmd-{tag}-{label}"
        try:
            seen, done = seen_after(port, token, marker, lambda: subprocess.run(
                argv, input=json.dumps(payload_for(marker), ensure_ascii=False).encode("utf-8"), env=env, capture_output=True, timeout=180), 20)
            detail = f"seen {seen}, exit {done.returncode}, stdout {done.stdout[:80]!r}, {done.stderr[-200:].decode(errors='replace').strip()}"
            ok = seen and done.returncode == 0 and done.stdout == b""   # Cursor reads stdout as the hook's decision
        except (OSError, subprocess.SubprocessError) as e:
            ok, detail = False, repr(e)
        check(f"[{tag}] {label}: the daemon gets the event", ok, detail)

    try:
        cursor = runpy.run_path(str(tools / "cursor_hooks.py"), run_name="miqipet_hooks")["command"]()
        antigravity = runpy.run_path(str(tools / "antigravity_hooks.py"), run_name="miqipet_hooks")["command"]("PreToolUse")
        qoder = runpy.run_path(str(tools / "qoder_hooks.py"), run_name="miqipet_hooks")["handler"]()
    except Exception as e:   # noqa: BLE001
        check(f"[{tag}] the hook entries could be built", False, repr(e))
        return
    note(f"[{tag}] Cursor's hook command", cursor)
    for name, env in envs:
        tried(f"cursor-{name}", ["/bin/sh", "-c", cursor],
              lambda m: {"hook_event_name": "sessionStart", "conversation_id": m, "workspace_roots": [str(out / m)]}, env)
        tried(f"antigravity-{name}", ["/bin/sh", "-c", antigravity],
              lambda m: {"conversationId": m, "workspacePaths": [str(out / m)], "toolCall": {"name": "read_file"}}, env)
        tried(f"qoder-{name}", [qoder["command"], *qoder["args"]],
              lambda m: {"hook_event_name": "SessionStart", "session_id": m, "source": "startup", "cwd": str(out / m)}, env)


def chinese_path_checks(folder: Path, out: Path) -> None:
    """The build under a folder named in Chinese with a space, its config folder named likewise: what
    a user gets who unpacks the zip into 下载 or 桌面. Hard links next to the build, not a link to it:
    the app finds its own folder through /proc/self/exe, which would give the real one."""
    base = folder.parent / "中文 路径"
    shutil.rmtree(base, ignore_errors=True)
    there = base / "安装 目录" / "MiqiPet"
    there.parent.mkdir(parents=True)
    made = subprocess.run(["cp", "-al", str(folder), str(there)], capture_output=True, text=True, timeout=300)
    if made.returncode != 0:   # no hard links on this file system: a real copy
        shutil.rmtree(there, ignore_errors=True)
        made = subprocess.run(["cp", "-a", str(folder), str(there)], capture_output=True, text=True, timeout=600)
    exe = there / "MiqiPet"
    if not check("[cn] the build under a Chinese folder name", made.returncode == 0 and exe.is_file(), made.stderr[-200:]):
        return
    home = out / "中文 路径"
    shutil.rmtree(home, ignore_errors=True)
    config_dir, tmp = home / "配置 目录", home / "tmp"
    config_dir.mkdir(parents=True)
    tmp.mkdir(parents=True)
    env = {**os.environ, "MIQIPET_CONFIG": str(config_dir / "config.json"), "TMPDIR": str(tmp), "MIQIPET_KEEP_RUNNING": "1",
           "MIQIPET_SERVER": os.environ.get("MIQIPET_SERVER") or "http://127.0.0.1:9"}
    app = None
    try:
        with open(out / "app-stdout-cn.log", "wb") as fh:
            app = subprocess.Popen([str(exe), "--background"], env=env, stdin=subprocess.DEVNULL, stdout=fh, stderr=subprocess.STDOUT)
        check("[cn] app wrote its single-instance portfile", wait_for(lambda: read_endpoint(config_dir / "miqipet-app.port"), 120) is not None)
        found = wait_for(lambda: read_endpoint(config_dir / "daemon.port"), 60)
        time.sleep(8)
        log = read_text(config_dir / "desktop.log")
        check("[cn] app logged its start, no traceback", "starting MiqiPet" in log and "Traceback" not in log, "see desktop-cn.log")
        check("[cn] app still running", app.poll() is None, f"exit code {app.poll()}")
        hook_exe = read_text(config_dir / "hook-exe").strip()
        check("[cn] app wrote hook-exe with the Chinese path", hook_exe == str(exe), repr(hook_exe))
        if not check("[cn] the app's daemon wrote its portfile", found is not None):
            return
        dlog = read_text(tmp / "miqipet-daemon.log")
        check("[cn] no traceback in the daemon's log (it prints its paths)", "Traceback" not in dlog, dlog.strip()[-300:])
        port, token = found
        bare = {**env, "PATH": bare_path(home)}
        hook_sh = plugin_root(there) / "plugin" / "scripts" / "hook.sh"
        seen, done = seen_after(port, token, "hook-sh-cn", lambda: subprocess.run(
            ["/bin/sh", str(hook_sh)], input=session_start("hook-sh-cn", out), env=bare, capture_output=True, timeout=120))
        check("[cn] hook.sh → hook-exe with a Chinese path", seen and done.returncode == 0,
              f"exit {done.returncode}, {done.stderr[-200:].decode(errors='replace')}")
        agent_command_checks(plugin_root(there) / "tools", out, [("bare", bare), ("path", env)], port, token, "cn")
        error = read_text(config_dir / "hook-error.log").strip()
        check("[cn] --hook left no hook-error.log", not error, error[-600:])
    finally:
        kill(app)
        subprocess.run(["pkill", "-f", str(there)], capture_output=True)   # the daemon the app started
        if (config_dir / "desktop.log").is_file():
            shutil.copy2(config_dir / "desktop.log", out / "desktop-cn.log")
        if (tmp / "miqipet-daemon.log").is_file():
            shutil.copy2(tmp / "miqipet-daemon.log", out / "daemon-cn.log")
        shutil.rmtree(base, ignore_errors=True)


AGENTS_PROBE = r"""
import json, sys
import agents
out = {}
for agent_id in sys.argv[1:]:
    steps = {}
    before = next((a for a in agents.detect_all() if a["id"] == agent_id), None)
    steps["tool"] = before and before.get("tool")
    steps["before"] = before and before["hooked"]["state"]
    for action in ("install", "remove"):
        try:
            reply = agents.run_action(agent_id, action)
            steps[action] = {"ok": reply.get("ok"), "state": ((reply.get("agent") or {}).get("hooked") or {}).get("state"),
                             "output": (reply.get("output") or "")[-600:]}
        except Exception as e:
            steps[action] = {"ok": False, "state": None, "output": repr(e)}
    out[agent_id] = steps
sys.stdout.buffer.write(json.dumps(out, ensure_ascii=False).encode("utf-8"))
"""


def agents_checks(out: Path) -> None:
    """--agents: the real command lines on PATH hooked up and taken out through agents.run_action,
    from the checkout. HOME (and so ~/.claude, ~/.codex, ~/.pi, ~/.config/opencode) is a folder made
    for this: nothing of the machine's own is touched, on the runner or on someone's desktop."""
    import atexit
    import tempfile
    wanted = ["claude_code", "codex", "pi", "opencode"]
    for tool in ("claude", "codex", "pi", "node"):
        note(f"[agents] {tool} on PATH", shutil.which(tool) or "not found")
    home = Path(tempfile.mkdtemp(prefix="miqipet-agents-"))
    atexit.register(shutil.rmtree, home, True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_") and k != "MIQIPET_CONFIG"}
    env.update(HOME=str(home), MIQIPET_CONFIG=str(home / ".miqipet" / "config.json"), SHELL="/bin/sh")
    try:
        done = subprocess.run([sys.executable, "-c", AGENTS_PROBE, *wanted], cwd=str(ROOT), env=env, capture_output=True, timeout=900)
        result = json.loads(done.stdout.decode("utf-8", errors="replace") or "{}")
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        check("[agents] the probe ran", False, repr(e))
        return
    if not check("[agents] the probe ran", bool(result), done.stderr[-400:].decode(errors="replace")):
        return
    (out / "agents.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    for agent_id, steps in result.items():
        install, remove = steps.get("install") or {}, steps.get("remove") or {}
        tail = " / ".join((install.get("output") or "").splitlines()[-2:])
        note(f"[agents] {agent_id}: install", f"ok={install.get('ok')}, then detected as {install.get('state')} (was {steps.get('before')}); {tail}")
        note(f"[agents] {agent_id}: remove", f"ok={remove.get('ok')}, then detected as {remove.get('state')}")
    oc = result.get("opencode") or {}
    check("[agents] opencode: hooked up, detected, taken out", (oc.get("install") or {}).get("state") == "found"
          and (oc.get("remove") or {}).get("state") == "absent", json.dumps(oc, ensure_ascii=False)[:300])


def app_checks(argv: list, out: Path, packaged: bool) -> None:
    home = out / "home"
    shutil.rmtree(home, ignore_errors=True)
    config_dir, tmp = home / "config", home / "tmp"
    config_dir.mkdir(parents=True)
    tmp.mkdir(parents=True)
    # MIQIPET_SERVER: nowhere, unless given (the runner is not a user)
    env = {**os.environ, "MIQIPET_CONFIG": str(config_dir / "config.json"), "TMPDIR": str(tmp),
           "MIQIPET_KEEP_RUNNING": "1",
           "MIQIPET_SERVER": os.environ.get("MIQIPET_SERVER") or "http://127.0.0.1:9"}
    daemon = app = term = None

    def start_app(log_name: str, extra_env: dict | None = None):
        for stale in (config_dir / "miqipet-app.port",):
            stale.unlink(missing_ok=True)
        fh = open(out / log_name, "wb")
        return subprocess.Popen([*argv, "--background"], env={**env, **(extra_env or {})}, stdin=subprocess.DEVNULL,
                                stdout=fh, stderr=subprocess.STDOUT, cwd=ROOT)

    try:
        # 1. the daemon
        with open(out / "daemon-stdout.log", "wb") as fh:
            daemon = subprocess.Popen([*argv, "--daemon"], env=env, stdin=subprocess.DEVNULL, stdout=fh,
                                      stderr=subprocess.STDOUT, cwd=ROOT)
        found = wait_for(lambda: read_endpoint(config_dir / "daemon.port"), 90)
        port, token = found if found else (None, None)
        if check("daemon wrote its portfile", port is not None, "no daemon.port after 90 s"):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                    s.sendall(b'{"sub":"viewer"}\n')
                    s.settimeout(5)
                    check("daemon refuses a subscription without the token", b'"error":"token"' in s.recv(256))
                with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                    s.sendall((json.dumps({"sub": "viewer", "token": token}) + "\n").encode())
                    s.settimeout(2)
                    try:
                        alive = s.recv(1) != b""
                    except socket.timeout:
                        alive = True
                check("daemon keeps a viewer subscription open", alive)
            except OSError as e:
                check("daemon subscription", False, str(e))
        # 2. one hook call through the app itself
        payload = json.dumps({"hook_event_name": "sessionStart", "conversation_id": "smoke", "workspace_roots": [str(out)]})
        hooked: dict = {}

        def run_hook():
            hooked["done"] = subprocess.run([*argv, "--hook", "cursor"], input=payload.encode(), capture_output=True, timeout=60,
                                            env={**env, "PATH": ""} if packaged else env, cwd=ROOT)

        try:
            # --hook always exits 0, whatever happened: what counts is the line arriving at the daemon
            arrived = port is not None and viewer_sees(port, token, '"src":"CU"', run_hook, timeout=30)
            if "done" not in hooked:
                run_hook()
            done = hooked["done"]
            check("--hook cursor: its line reaches the daemon" + (" (empty PATH)" if packaged else ""), arrived)
            check("--hook cursor exits 0", done.returncode == 0, f"exit {done.returncode}")
            check("--hook writes nothing to stdout", done.stdout == b"", done.stdout[:200].decode(errors="replace"))
        except (OSError, subprocess.SubprocessError) as e:
            check("--hook cursor ran", False, repr(e))
        # 3. the app
        app = start_app("app-stdout.log")
        app_port = wait_for(lambda: read_endpoint(config_dir / "miqipet-app.port"), 120)
        check("app wrote its single-instance portfile", app_port is not None)
        pet = wait_for(lambda: pet_window(app), 60, 1)
        time.sleep(6)   # the page, the wasm
        log = read_text(config_dir / "desktop.log")
        check("app logged its start", "starting MiqiPet" in log)
        check("no Python traceback in desktop.log", "Traceback" not in log, "see desktop.log")
        if packaged:
            hook_exe = read_text(config_dir / "hook-exe").strip()
            check("app wrote hook-exe (its own path)", hook_exe == argv[0], repr(hook_exe))
        check("app still running", app.poll() is None, f"exit code {app.poll()}")
        check("screenshot of the desktop (desktop.png)", screenshot(out / "desktop.png"))
        # 4. the pet window
        if check("the pet window is on screen", pet is not None, "no square MiqiPet window"):
            wid, x, y, w, h = pet
            cream = share(pixels(out / "desktop.png", (x + w // 4, y + h // 4, w // 2, h // 2)), CREAM)
            shutil.copy2(out / "desktop.png", out / "pet.png")
            check("the pet shows the classic idle screen (mostly cream)", cream > 0.5, f"{cream:.0%} cream in its middle")
            state = sh("xprop", "-id", wid, "_NET_WM_STATE", "_NET_WM_DESKTOP")
            check("pet: kept above the other windows", "_NET_WM_STATE_ABOVE" in state, state.strip())
            check("pet: on every workspace", "_NET_WM_STATE_STICKY" in state or "4294967295" in state, state.strip())
            check("pet: out of the taskbar", "_NET_WM_STATE_SKIP_TASKBAR" in state, state.strip())
            if port is not None:
                # how much the idle pet changes by itself between two screenshots, then with a session waiting
                before = pixels(out / "desktop.png", (x, y, w, h))
                time.sleep(3)
                screenshot(out / "pet-idle-2.png")
                idle = differing(before, pixels(out / "pet-idle-2.png", (x, y, w, h)))
                sent = feed(port, {"state": "waiting", "event": "Notification", "session": "smoke001", "name": "smoke", "src": "CC",
                                   "x": {"cwd": str(out), "pid": os.getpid()}})
                check("the daemon took a session line and replays it to a subscriber", sent and viewer_sees(port, token, "smoke001"))
                time.sleep(3)
                screenshot(out / "pet-session.png")
                changed = differing(before, pixels(out / "pet-session.png", (x, y, w, h)))
                check("a waiting session changes the pet (more than the idle animation does)", changed > idle + 5,
                      f"{changed} of 81 points changed, {idle} while idle")
            # 5. drag, right click
            cx, cy = x + w // 2, y + 24
            sh("xdotool", "mousemove", cx, cy, "mousedown", 1)
            for step in range(1, 9):
                sh("xdotool", "mousemove", cx - 40 * step, cy - 20 * step)
                time.sleep(0.05)
            sh("xdotool", "mouseup", 1)
            time.sleep(1.5)
            moved = pet_window(app)
            check("a drag moves the pet", moved is not None and abs(moved[1] - x) > 100, f"{pet[1:3]} -> {moved[1:3] if moved else None}")
            if moved:
                wid, x, y, w, h = moved
            # a window that was not there before (not a count: the notification's balloon goes away meanwhile)
            before = {win[0] for win in windows_of(descendants(app.pid))}
            sh("xdotool", "mousemove", x + w // 2, y + h // 2, "click", 3)
            time.sleep(1.5)
            screenshot(out / "pet-menu.png")
            opened = {win[0] for win in windows_of(descendants(app.pid))} - before
            check("a right click on the pet opens the menu", bool(opened), "no new window; see pet-menu.png")
            sh("xdotool", "key", "Escape")
            time.sleep(0.5)
        # 6. the settings window
        if app_port:
            check("app answered the settings command", send_control(app_port, "settings"))
            opened = wait_for(lambda: windows_of(descendants(app.pid), "MiqiPet 设置"), 30, 1)
            time.sleep(6)
            check("the settings window opened", bool(opened))
            check("screenshot with the settings window (settings.png)", screenshot(out / "settings.png"))
            check("no traceback after opening the settings", "Traceback" not in read_text(config_dir / "desktop.log"))
        # 7. bringing a session's terminal forward
        try:
            import desktop_linux
            pidfile = out / "xterm.pid"
            pidfile.unlink(missing_ok=True)
            term = subprocess.Popen(["xterm", "-T", "smoke-terminal", "-e", "sh", "-c", f"echo $$ > '{pidfile}'; sleep 300"],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            inner = wait_for(lambda: read_text(pidfile).strip(), 15)
            time.sleep(1)
            if app_port:
                send_control(app_port, "settings")   # something else in front
                time.sleep(2)
            x = {"pid": int(inner), "cwd": str(out)}
            why = desktop_linux.jump(x)
            time.sleep(1.5)
            check("jump: the terminal's window was found", why is None, str(why))
            check("jump: the terminal is the active window now", desktop_linux.terminal_in_front(x),
                  f"active pid {desktop_linux.x11().active_pid()}, xterm {term.pid}")
            screenshot(out / "jump.png")
        except Exception as e:   # noqa: BLE001
            check("jump checks ran", False, repr(e))
        finally:
            kill(term)
        # 8. click-through
        kill(app)
        time.sleep(2)
        prefs_path = config_dir / "desktop.json"
        prefs = json.loads(read_text(prefs_path) or "{}")
        prefs.setdefault("pet", {}).update(click_through=True, show=True, onboarded=True)
        prefs_path.write_text(json.dumps(prefs), encoding="utf-8")
        app = start_app("app-stdout-2.log")
        pet = wait_for(lambda: pet_window(app), 90, 1)
        time.sleep(6)
        if check("click-through: the pet window is on screen", pet is not None):
            wid, x, y, w, h = pet
            screenshot(out / "pet-through.png")
            colours = pixels(out / "pet-through.png", (x + w // 4, y + h // 4, w // 2, h // 2))
            check("click-through: the pet is still drawn", share(colours, (0, 0, 0), 12) < 0.5, "mostly black")
            # a drag on it moves nothing, and a click lands in the window underneath (an xterm put there)
            term = subprocess.Popen(["xterm", "-T", "under-the-pet", "-geometry", f"60x20+{max(0, x - 100)}+{max(0, y - 100)}"],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(2)
            sh("xdotool", "mousemove", 20, 20, "click", 1)   # the focus somewhere else first
            time.sleep(0.5)
            sh("xdotool", "mousemove", x + w // 2, y + h // 2, "click", 1)
            time.sleep(1)
            import desktop_linux
            check("click-through: a click on the pet reaches the window under it", desktop_linux.x11().active_pid() == term.pid,
                  f"active pid {desktop_linux.x11().active_pid()}, xterm {term.pid}")
            sh("xdotool", "mousemove", x + w // 2, y + 24, "mousedown", 1, "mousemove", x - 200, y - 100, "mouseup", 1)
            time.sleep(1)
            still = pet_window(app)
            check("click-through: a drag does not move the pet", still is not None and still[1:3] == (x, y), f"{(x, y)} -> {still[1:3] if still else None}")
            kill(term)
            term = None
        check("click-through: no traceback in desktop.log", "Traceback" not in read_text(config_dir / "desktop.log"))
        # 8b. Command Deck: settings 04 副屏看板 page (unobstructed: onboarded=True) + primary preview window
        app_port2 = wait_for(lambda: read_endpoint(config_dir / "miqipet-app.port"), 30)
        if check("deck: second instance wrote its control portfile", app_port2 is not None):
            try:
                check("deck: settings opens directly on 04 副屏看板", send_control(app_port2, "settings deck"))
                opened = wait_for(lambda: windows_of(descendants(app.pid), "MiqiPet 设置"), 30, 1)
                time.sleep(6)
                check("deck: settings window opened", bool(opened))
                check("deck: screenshot of settings deck page (settings-deck.png)", screenshot(out / "settings-deck.png"))
                if port is not None:
                    s1 = feed(port, {
                        "state": "working", "event": "PreToolUse", "tool": "Edit", "session": "deck0001",
                        "name": "miqipet", "title": "副屏看板适配", "src": "CC",
                        "x": {"cwd": str(out), "pid": os.getpid(), "ctx": 148200, "tps": 64.5, "detail": "web/deck.js"},
                    })
                    s2 = feed(port, {
                        "state": "waiting", "event": "PermissionRequest", "tool": "Bash", "session": "deck0002",
                        "name": "backend", "title": "发布检查", "src": "CX",
                        "x": {"cwd": str(out), "pid": os.getpid(), "detail": "pytest -q"},
                    })
                    check("deck: fed two live sessions with x.detail to daemon", s1 and s2)
                    time.sleep(1.5)
                check("deck: app answered deck-preview on", send_control(app_port2, "deck-preview on"))
                deck = wait_for(lambda: deck_window(app), 30, 0.5)
                if check("deck: preview window appeared on screen", deck is not None):
                    time.sleep(6)   # QtWebEngine load deck.html + wasm + snapshot hydration
                    deck = deck_window(app) or deck
                    dwid, dx, dy, dw, dh = deck
                    check("deck: window spans display work area", dw >= 1000 and dh >= 600, f"{dw}x{dh} at ({dx},{dy})")
                    dstate = sh("xprop", "-id", dwid, "_NET_WM_STATE", "_NET_WM_DESKTOP")
                    check("deck: out of the taskbar", "_NET_WM_STATE_SKIP_TASKBAR" in dstate, dstate.strip())
                    check("deck: screenshot of preview window (deck.png)", screenshot(out / "deck.png"))
                    dcols = pixels(out / "deck.png", (dx, dy, dw, dh))
                    dark = sum(1 for r, g, b in dcols if r < 60 and g < 55 and b < 85) / max(1, len(dcols))
                    bright = sum(1 for r, g, b in dcols if max(r, g, b) > 95) / max(1, len(dcols))
                    check("deck: rendered dark arcade UI with live content", dark > 0.25 and bright > 0.05,
                          f"dark={dark:.0%} ui={bright:.0%}")
                check("deck: app answered deck-preview off", send_control(app_port2, "deck-preview off"))
                hidden = wait_for(lambda: deck_window(app) is None, 15, 0.5)
                check("deck: preview window hidden after deck-preview off", bool(hidden))
                dlog_app = read_text(config_dir / "desktop.log")
                check("deck: logged creation with no traceback", "creating deck window" in dlog_app and "Traceback" not in dlog_app)
            except Exception as e:   # noqa: BLE001
                check("deck checks ran", False, repr(e))
        # 9. no compositing manager: the flat frame
        kill(app)
        time.sleep(2)
        prefs["pet"].update(click_through=False, x=None, y=None)
        prefs_path.write_text(json.dumps(prefs), encoding="utf-8")
        if shutil.which("xfwm4") and "xfwm4" in sh("pgrep", "-a", "xfwm4"):
            subprocess.run(["pkill", "xfwm4"])
            time.sleep(1)
            wm = subprocess.Popen(["xfwm4", "--compositor=off"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(2)
            app = start_app("app-stdout-3.log")
            pet = wait_for(lambda: pet_window(app), 90, 1)
            time.sleep(6)
            if check("no compositor: the pet window is on screen", pet is not None):
                wid, x, y, w, h = pet
                screenshot(out / "pet-flat.png")
                edge = pixels(out / "pet-flat.png", (x, y, w, 3))   # the top edge: the frame, not a black margin
                check("no compositor: no black margin around the frame", share(edge, (0, 0, 0), 12) < 0.3, "the top edge is black")
            kill(app)
            wm.terminate()
            subprocess.Popen(["xfwm4", "--compositor=on"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            note("no compositor: skipped (the window manager here is not xfwm4)")
        # 11. hook.sh with each interpreter, and the entries written into Cursor's, Antigravity's and Qoder's config.
        # After the pet's checks: the sessions these leave in the daemon would be on the pet's screen
        if port is not None:
            folder = Path(argv[0]).parent if packaged else None
            try:
                hook_sh_checks(Path(argv[0]) if packaged else None, plugin_root(folder) / "plugin" / "scripts", out, env,
                               config_dir, home, port, token)
            except Exception as e:   # noqa: BLE001
                check("hook.sh checks ran", False, repr(e))
            envs = ([("bare", {**env, "PATH": bare_path(home)})] if packaged else []) + [("path", env)]
            agent_command_checks(plugin_root(folder) / "tools", out, envs, port, token, "plain")
            error = read_text(config_dir / "hook-error.log").strip()
            check("--hook left no hook-error.log", not error, error[-600:])
        dlog = read_text(tmp / "miqipet-daemon.log") + read_text(out / "daemon-stdout.log")
        check("no Python traceback in the daemon log", "Traceback" not in dlog)
        check("daemon still running", daemon is not None and daemon.poll() is None)
    finally:
        kill(app)
        kill(daemon)
        for src, name in ((config_dir / "desktop.log", "desktop.log"), (tmp / "miqipet-daemon.log", "daemon.log")):
            if src.is_file():
                shutil.copy2(src, out / name)


def tree(folder: Path) -> dict:
    """Every file and link under folder: relative path -> ("link", target) or ("file", mode, size)."""
    found = {}
    for path in folder.rglob("*"):
        rel = path.relative_to(folder).as_posix()
        if path.is_symlink():
            found[rel] = ("link", os.readlink(path))
        elif path.is_file():
            found[rel] = ("file", path.stat().st_mode & 0o777, path.stat().st_size)
    return found


def updater_checks(out: Path, folder: Path | None, real_zip: Path | None) -> None:
    # In the machine's own temp folder, not under --out: in tools/linux/run.sh's container --out is the
    # Mac's folder mounted in, where removing the last run's 500 unpacked files and making the folder
    # again right away failed now and then (FileNotFoundError). The log is copied to --out at the end
    import atexit
    import stat
    import tempfile
    import zipfile
    base = Path(tempfile.mkdtemp(prefix="miqipet-apply-"))
    atexit.register(shutil.rmtree, base, True)
    shutil.rmtree(out / "apply", ignore_errors=True)
    os.environ["MIQIPET_CONFIG"] = str(base / "config" / "config.json")

    import release_linux
    import updater
    try:
        _updater_checks(base, folder, real_zip, updater, release_linux, stat, zipfile)
    finally:
        if (base / "apply.log").is_file():
            (out / "apply").mkdir(parents=True, exist_ok=True)
            shutil.copy2(base / "apply.log", out / "apply" / "apply.log")


def _updater_checks(base: Path, folder, real_zip, updater, release_linux, stat, zipfile) -> None:

    def fake(folder: Path, version: str, exe: bool = True) -> None:
        (folder / "_internal" / "lib").mkdir(parents=True)
        if exe:   # says it started (the apply script's start()), then stays up long enough to be seen alive
            (folder / "MiqiPet").write_text('#!/bin/sh\necho "$1" > "$0.started"\nsleep 4\n')
            (folder / "MiqiPet").chmod(0o755)
        (folder / "_internal" / "VERSION").write_text(version + "\n")
        (folder / "_internal" / "lib" / "libx.so.1").write_text("x")
        os.symlink("lib/libx.so.1", folder / "_internal" / "libx.so.1")
        os.symlink("lib", folder / "_internal" / "libdir")
        (folder / "_internal" / "empty").mkdir()

    # the zip round trip
    src = base / "src" / "MiqiPet"
    fake(src, "9.9.9")
    zip_path = base / "pkg.zip"
    release_linux.zip_folder(src, zip_path, "MiqiPet")
    try:
        staged = updater.unzip(zip_path, base / "staged")
        check("update zip: the executable bit comes back", os.access(staged / "MiqiPet", os.X_OK))
        link = staged / "_internal" / "libx.so.1"
        check("update zip: symbolic links come back as links", link.is_symlink() and link.read_text() == "x")
        check("update zip: files, modes, links and empty folders are all as in the source",
              tree(staged) == tree(src) and (staged / "_internal" / "empty").is_dir())
        updater.verify_app(staged, "9.9.9", None)
        check("update zip: verify_app accepts it", True)
    except Exception as e:   # noqa: BLE001
        import traceback
        check("update zip round trip", False, repr(e) + " | " + " / ".join(traceback.format_exc().strip().splitlines()[-6:]))
        return

    # links that leave the folder: alone, and through a link made after them
    def refused(name: str, entries: list) -> bool:
        bad = base / f"{name}.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("MiqiPet/MiqiPet", "x")
            zf.writestr("MiqiPet/_internal/VERSION", "1")
            for entry, target in entries:
                info = zipfile.ZipInfo(entry)
                info.create_system = 3
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                zf.writestr(info, target)
        try:
            updater.unzip(bad, base / name)
        except updater.UpdateError:
            return True
        return False

    check("update zip: a link out of the folder is refused", refused("escape", [("MiqiPet/out", "../../..")]))
    check("update zip: an absolute link is refused", refused("absolute", [("MiqiPet/etc", "/etc")]))
    check("update zip: a link that leaves through a later link is refused",
          refused("chain", [("MiqiPet/a/b/c/p", "q/../../../.."), ("MiqiPet/a/b/c/q", "../../..")]))
    garbage = base / "garbage.zip"
    garbage.write_bytes(b"PK\x03\x04 not a zip at all")
    try:
        updater.unzip(garbage, base / "garbage")
        check("update zip: a broken archive is an UpdateError", False, "accepted")
    except updater.UpdateError:
        check("update zip: a broken archive is an UpdateError", True)
    except Exception as e:   # noqa: BLE001
        check("update zip: a broken archive is an UpdateError", False, repr(e))

    # the real zip, as the updater unpacks it, against the folder it was made from
    if real_zip is not None and folder is not None:
        try:
            unpacked = updater.unzip(real_zip, base / "real")
            a, b = tree(unpacked), tree(folder)
            diff = sorted(set(a.items()) ^ set(b.items()))[:5]
            check(f"{real_zip.name}: unpacked by the updater it equals the build ({len(b)} files and links)", a == b, str(diff))
        except Exception as e:   # noqa: BLE001
            check(f"{real_zip.name}: the updater unpacks it", False, repr(e))
    else:
        note("the real zip was not unpacked (no --zip)")

    def exited_pid() -> int:
        p = subprocess.Popen(["true"])
        p.wait()
        return p.pid

    def run_script(target: Path, new: Path, relaunch: bool = False) -> subprocess.CompletedProcess:
        script = updater.write_apply_script(exited_pid(), target, new, base / "apply.log", folder=base / "run")
        env = {k: v for k, v in os.environ.items() if k != "MIQIPET_UPDATE_NO_OPEN"}
        if not relaunch:
            env["MIQIPET_UPDATE_NO_OPEN"] = "1"
        return subprocess.run(["/bin/sh", str(script)], env=env, capture_output=True, text=True, timeout=120)

    target = base / "install" / "MiqiPet"
    fake(target, "1.0.0")
    done = run_script(target, staged, relaunch=True)
    version = read_text(target / "_internal" / "VERSION").strip()
    check("apply script: swaps the folders", done.returncode == 0 and version == "9.9.9", f"exit {done.returncode}, VERSION {version!r}")
    check("apply script: nothing left over", not staged.exists() and not target.with_name("MiqiPet.old").exists())
    check("apply script: starts the new app with --background",
          read_text(target / "MiqiPet.started").strip() == "--background" and "started " in read_text(base / "apply.log"))
    done = run_script(target, base / "staged" / "gone")
    check("apply script: without the staged folder it fails and says why",
          done.returncode == 1 and (base / "apply.failed").is_file(), f"exit {done.returncode}")
    check("apply script: the old folder is still there", read_text(target / "_internal" / "VERSION").strip() == "9.9.9")
    # a new folder that turns out incomplete once moved in: the old one has to come back
    (base / "apply.failed").unlink(missing_ok=True)
    broken = base / "broken" / "MiqiPet"
    fake(broken, "10.0.0", exe=False)
    done = run_script(target, broken)
    check("apply script: an incomplete new folder is rolled back",
          done.returncode == 1 and read_text(target / "_internal" / "VERSION").strip() == "9.9.9"
          and os.access(target / "MiqiPet", os.X_OK) and (base / "apply.failed").is_file()
          and not target.with_name("MiqiPet.old").exists(), f"exit {done.returncode}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("folder", nargs="?", help="the PyInstaller folder (build/dist/MiqiPet)")
    ap.add_argument("--checkout", action="store_true", help="test this checkout (python app.py) instead of a build")
    ap.add_argument("--zip", help="the build's zip: unpacked with updater.unzip and compared with the folder")
    ap.add_argument("--out", default="build/linux/smoke")
    ap.add_argument("--agents", action="store_true", help="also hook up the real claude / codex / pi on PATH (see 13 above)")
    args = ap.parse_args()
    if not sys.platform.startswith("linux"):
        sys.exit("smoke_linux.py runs on Linux only: tools/linux/run.sh smoke runs it in a container")
    if not os.environ.get("DISPLAY"):
        sys.exit("no DISPLAY: start it through tools/linux/session.sh")
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.png"):
        old.unlink()
    folder = real_zip = None
    if args.checkout:
        argv, packaged = [sys.executable, str(ROOT / "app.py")], False
    else:
        if not args.folder:
            sys.exit("give the build's folder, or --checkout")
        folder = Path(args.folder).resolve()
        exe = folder / "MiqiPet"
        if not exe.is_file():
            sys.exit(f"no {exe}")
        if args.zip:
            real_zip = Path(args.zip).resolve()
            if not real_zip.is_file():
                sys.exit(f"no {real_zip}")
        argv, packaged = [str(exe)], True
    for tool in ("xdotool", "xprop", "import", "convert", "xterm"):
        if not shutil.which(tool):
            sys.exit(f"{tool} is not installed")
    try:
        app_checks(argv, out, packaged)
    except Exception as e:   # noqa: BLE001
        check("app checks ran", False, repr(e))
    if packaged:
        try:
            chinese_path_checks(folder, out)
        except Exception as e:   # noqa: BLE001
            check("Chinese-path checks ran", False, repr(e))
    if args.agents:
        try:
            agents_checks(out)
        except Exception as e:   # noqa: BLE001
            check("[agents] checks ran", False, repr(e))
    try:
        updater_checks(out, folder, real_zip)
    except Exception as e:   # noqa: BLE001
        check("updater checks ran", False, repr(e))
    failed = [r for r in RESULTS if r[0] is False]
    lines = [f"{'ok  ' if ok else 'info' if ok is None else 'FAIL'} {name}" + (f": {detail}" if detail and not ok else "")
             for ok, name, detail in RESULTS]
    checks = [r for r in RESULTS if r[0] is not None]   # [info] lines are not checks
    summary = f"{len(checks) - len(failed)} of {len(checks)} passed ({'packaged' if packaged else 'checkout'})\n" + "\n".join(lines) + "\n"
    (out / "summary.txt").write_text(summary, encoding="utf-8")
    print("\n" + summary)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
