"""One unattended run of hook -> daemon -> app -> approval on a Mac, next to an installed MiqiPet.

    python3 tools/smoke_mac.py [scratch folder]

Starts the checkout's app with its own config folder, temp folder and daemon port (all under the
scratch folder, a new temporary one by default), the pet window hidden; feeds Claude Code hook
payloads through hook.sh; answers a permission request through the debug control port; asks the app
to quit the way the system does (Cmd-Q, logout) while another request waits; stops what it started.
Prints one PASS / FAIL line per check and exits 1 when any failed."""
import json
import os
import pathlib
import signal
import socket
import subprocess
import sys
import tempfile
import time

scratch = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="miqipet-e2e-")).resolve()
repo = pathlib.Path(__file__).resolve().parents[1]
with socket.socket() as probe:   # a free port for this run's daemon: the installed app's daemon keeps the default one
    probe.bind(("127.0.0.1", 0))
    PORT = str(probe.getsockname()[1])
cfg, tmp = scratch / "cfg", scratch / "tmp"
for d in (cfg, tmp):
    d.mkdir(parents=True, exist_ok=True)
(cfg / "desktop.json").write_text(json.dumps({"pet": {
    "onboarded": True, "show": False, "notify": False, "deck_show": False, "deck_auto": False}}))
env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "CODEBUDDY"))}
env.update(TMPDIR=str(tmp), MIQIPET_CONFIG=str(cfg / "config.json"), MIQIPET_PORT_TCP=PORT,
           MIQIPET_DEBUG_JS="1", MIQIPET_LANG="zh")
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""), flush=True)
    return ok


def wait_for(fn, seconds, step=0.25):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        try:
            got = fn()
            if got:
                return got
        except Exception:
            pass
        time.sleep(step)
    return None


def portfile(path):
    lines = path.read_text().split()
    return int(lines[0]), (lines[1] if len(lines) > 1 else "")


def ctl(command, timeout=5):
    port, token = portfile(cfg / "miqipet-app.port")
    with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
        s.sendall(f"{token} {command}\n".encode())
        s.settimeout(timeout)
        data = b""
        while b"\n" not in data:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
    return data.decode(errors="replace").strip()


def daemon_line(obj, read=1.0, keep=False):
    port, token = portfile(cfg / "daemon.port")
    s = socket.create_connection(("127.0.0.1", port), timeout=3)
    s.sendall((json.dumps({**obj, "token": token}) + "\n").encode())
    s.settimeout(0.3)
    data, end = b"", time.monotonic() + read
    while time.monotonic() < end:
        try:
            chunk = s.recv(65536)
        except socket.timeout:
            continue
        if not chunk:
            break
        data += chunk
        if not keep and b"\n" in data:
            break
    s.close()
    return [json.loads(x) for x in data.decode(errors="replace").splitlines() if x.strip()]


def hook(payload, *args, wait=True):
    cmd = ["sh", str(repo / "hook/plugin/scripts/hook.sh"), *args]
    if wait:
        t0 = time.monotonic()
        done = subprocess.run(cmd, input=json.dumps(payload), env=env, capture_output=True, text=True, timeout=40)
        return done.returncode, done.stdout, done.stderr, time.monotonic() - t0
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True)
    p.stdin.write(json.dumps(payload))
    p.stdin.close()
    p.stdin = None   # communicate() later only reads
    return p


def descendants(pid):
    out = []
    for child in subprocess.run(["pgrep", "-P", str(pid)], capture_output=True, text=True).stdout.split():
        out += [int(child)] + descendants(int(child))
    return out


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


app = subprocess.Popen(["uv", "run", "app.py", "--background"], cwd=repo, env=env,
                       stdout=open(scratch / "app.out", "w"), stderr=subprocess.STDOUT, start_new_session=True)
t_start = time.monotonic()
try:
    ok = wait_for(lambda: (cfg / "miqipet-app.port").exists() and (cfg / "daemon.port").exists(), 90)
    check("app started: control portfile and daemon portfile written", ok, f"{time.monotonic() - t_start:.1f}s")
    if not ok:
        raise SystemExit
    check("control port answers ping", ctl("ping") == "ok")
    status = daemon_line({"ctl": "status"})
    check("daemon control status reports protocol 1", status and status[0].get("ok") is True and status[0].get("proto") == 1, str(status))
    check("pet page is loaded (js through the control port)", wait_for(lambda: ctl("js typeof clawd.feed") == 'ok "function"', 30), ctl("js typeof clawd.feed"))

    sid = "e2e-smoke-session-0001"
    base = {"session_id": sid, "cwd": str(scratch)}
    code, out, err, took = hook({**base, "hook_event_name": "SessionStart"})
    check("hook.sh SessionStart: exit 0, empty stdout", code == 0 and out == "", f"{took:.2f}s stderr={err[-120:]!r}")
    code, out, err, took = hook({**base, "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": "npm view left-pad"}})
    check("hook.sh PreToolUse: exit 0, empty stdout", code == 0 and out == "", f"{took:.2f}s")

    replay = daemon_line({"sub": "viewer"}, read=1.5, keep=True)
    mine = [l for l in replay if l.get("src") == "CC" and l.get("state") == "working"]
    check("daemon replays the session to a new subscriber (state working, tool Bash, x stripped of nothing)", bool(mine) and mine[-1].get("tool") == "Bash" and isinstance(mine[-1].get("x"), dict),
          json.dumps({k: v for k, v in (mine[-1] if mine else {}).items() if k != "x"}, ensure_ascii=False))
    short = mine[-1]["session"] if mine else ""

    ask = hook({**base, "hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "npm view left-pad"},
                "permission_suggestions": [{"type": "addRules", "behavior": "allow", "destination": "localSettings",
                                            "rules": [{"toolName": "Bash", "ruleContent": "npm view *"}]}]}, "--ask", wait=False)
    pending = wait_for(lambda: json.loads(ctl("approvals")[3:]), 20)
    check("app lists the pending approval (control port `approvals`)", bool(pending), json.dumps(pending, ensure_ascii=False)[:300])
    shown = wait_for(lambda: ctl("js document.getElementById('ask').hidden") == "ok false", 10)
    check("pet page shows the approval bar", shown, ctl("js document.getElementById('ask-what').textContent"))
    if pending:
        ctl(f"approve {pending[0]['id']} allow")
    try:
        out, err = ask.communicate(timeout=20)
    except subprocess.TimeoutExpired:
        ask.kill()
        out, err = ask.communicate()
    decision = None
    try:
        decision = json.loads(out)["hookSpecificOutput"]["decision"]
    except Exception:
        pass
    check("hook --ask prints the allow decision, exit 0", ask.returncode == 0 and decision == {"behavior": "allow"}, out.strip()[:200])
    check("approval is gone afterwards", wait_for(lambda: json.loads(ctl("approvals")[3:]) == [], 10))

    # A line without this run's token is not forwarded
    port, _ = portfile(cfg / "daemon.port")
    with socket.create_connection(("127.0.0.1", port), timeout=3) as s:
        s.sendall(b'{"state":"working","session":"e2e-anon","src":"CC","name":"anon"}\n')
    time.sleep(0.5)
    replay = daemon_line({"sub": "viewer"}, read=1.0, keep=True)
    check("daemon drops a state line without the token", not [l for l in replay if l.get("session") == "e2e-anon"], str(len(replay)))

    code, out, err, took = hook({**base, "hook_event_name": "SessionEnd"})
    time.sleep(0.5)
    replay = daemon_line({"sub": "viewer"}, read=1.0, keep=True)
    check("SessionEnd removes the session from the daemon's replay", not [l for l in replay if l.get("session") == short and not l.get("end")], str(len(replay)))

    log = (cfg / "desktop.log").read_text(errors="replace")
    check("desktop.log: started, no Traceback", "starting MiqiPet" in log and "Traceback" not in log)
    dlog = tmp / "miqipet-daemon.log"
    check("daemon log: no Traceback", dlog.exists() and "Traceback" not in dlog.read_text(errors="replace"))

    # A line no reader can take must cost the daemon nothing: half an emoji, and one nested far too deep
    for bad in ('{"state":"working","session":"e2e-bad","src":"CC","name":"ab\\ud83d"}',
                '{"state":"working","session":"e2e-bad","src":"CC","x":' + "[" * 20000 + "]" * 20000 + "}"):
        port, token = portfile(cfg / "daemon.port")
        with socket.create_connection(("127.0.0.1", port), timeout=3) as s:
            s.sendall((bad[:-1] + ',"token":"%s"}\n' % token).encode())
    time.sleep(1.0)
    status = daemon_line({"ctl": "status"})
    check("daemon still answers after two lines it cannot forward as they are", bool(status) and status[0].get("ok") is True, str(status))

    # The system's quit request (what Cmd-Q and logout send) while a permission request waits
    ask2 = hook({**base, "hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": "npm view left-pad"}}, "--ask", wait=False)
    waiting = wait_for(lambda: json.loads(ctl("approvals")[3:]), 20)
    pids = [p for p in descendants(app.pid)
            if "app.py --background" in subprocess.run(["ps", "-o", "command=", "-p", str(p)], capture_output=True, text=True).stdout]
    sent = False
    if waiting and pids:
        code = ("from AppKit import NSRunningApplication; "
                f"a = NSRunningApplication.runningApplicationWithProcessIdentifier_({pids[-1]}); "
                "print(bool(a and a.terminate()))")
        sent = subprocess.run([str(repo / ".venv/bin/python"), "-c", code], capture_output=True, text=True).stdout.strip() == "True"
    t0 = time.monotonic()
    gone = sent and wait_for(lambda: not alive(pids[-1]), 8)
    check("app quits on the system's quit request while a permission request waits", gone,
          f"{time.monotonic() - t0:.1f}s" if gone else f"waiting={bool(waiting)} sent={sent}")
    if ask2.poll() is None:
        try:
            ask2.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            ask2.kill()
    check("the waiting hook ends without a decision", ask2.returncode == 0)
finally:
    try:
        os.killpg(app.pid, signal.SIGTERM)
    except OSError:
        pass
    time.sleep(1)
    for pid in subprocess.run(["lsof", "-tiTCP:" + PORT, "-sTCP:LISTEN"], capture_output=True, text=True).stdout.split():
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError:
            pass
    failed = [n for n, ok in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed" + (f"; failed: {failed}" if failed else ""))
    print(f"logs: {cfg / 'desktop.log'}, {tmp / 'miqipet-daemon.log'}, {scratch / 'app.out'}")
    if failed or not results:
        sys.exit(1)
