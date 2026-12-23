"""Which agent tools are installed here, whether MiqiPet is hooked into each, and the fixed
commands that hook it in, update it or take it out. Used by the desktop app's 工具接入 page.

Everything is best effort from each tool's own files, which change between versions: when a file
cannot tell, the answer is "unknown", never a guess. Actions run fixed command sequences; the only
values in them are the hook folder's path (core.HOOK) and the newest packed
DeepSeek plugin, never anything a page sent. Standard library only.
"""

from __future__ import annotations

import io
import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import core
from i18n import N_, tr

# The hook folder (core.HOOK): hook/ in a checkout, the snapshot tools/bundle_repo.py put in the bundle when
# frozen. Without it, detect_all() is empty.
ROOT = core.HOOK or (core.BASE / "miqipet-plugin" if core.FROZEN else core.HERE / "hook")
PLUGIN = ROOT / "plugin"
HOME = Path.home()
COMMAND_TIMEOUT_S = 120
PLUGIN_NAME = "miqipet"        # the plugin, marketplace and DeepSeek package name since plugin 0.5.0
OLD_PLUGIN_NAME = "clawd-mood"   # before that; an install or update takes such an installation out first
OLD_NOTE = N_("接的是旧版本的插件，点「更新」换成新的")
OLD_DSH = "old"   # in place of a version: the DeepSeek package of the clawd-mood era
OUTPUT_TAIL = 4096
# The address of the packed DeepSeek plugin, for its desktop profile, which installs only from a pasted
# address: the same file as hook/dist/ in the public repository. The app never downloads it; the command
# line installs the local copy (_dsh_local).
DOWNLOAD_BASE = f"{core.SOURCE_URL}/raw/main/hook/dist"


def _app_folder(mac: str, names: list, linux: list) -> Path | None:
    """Where a desktop tool is installed, or None. macOS: /Applications/<mac>.app. Windows: a folder
    called one of `names` under %LOCALAPPDATA%/Programs (an installer for one user, the default of
    the Electron installers these tools use), %LOCALAPPDATA%, %ProgramFiles% or %ProgramFiles(x86)%.
    Linux: one of `linux` (where a .deb puts it). The Windows and Linux places are from the tools'
    documentation and their installers' defaults, not from a machine: an installation
    somewhere else is simply not found here, and the callers have other signs to go by."""
    if sys.platform == "darwin":
        places = [Path("/Applications") / f"{mac}.app", HOME / "Applications" / f"{mac}.app"]
    elif sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        roots = ([Path(local) / "Programs", Path(local)] if local else []) + [
            Path(os.environ[v]) for v in ("ProgramFiles", "ProgramFiles(x86)") if os.environ.get(v)]
        places = [root / name for root in roots for name in names]
    else:
        places = [Path(x) for x in linux]
    for place in places:
        try:
            if place.exists():
                return place
        except OSError:
            continue
    return None


def _workbuddy_app() -> Path | None:
    return _app_folder("WorkBuddy", ["WorkBuddy"], ["/opt/WorkBuddy", "/usr/lib/workbuddy", "/usr/share/workbuddy"])


def _qoder_app() -> Path | None:
    # Windows: the folder was renamed to "Qoder IDE" at some version; Linux: the .deb's /usr/share/qoder-ide
    return _app_folder("Qoder", ["Qoder", "Qoder IDE", "Qoder CN"], ["/usr/share/qoder-ide", "/usr/share/qoder", "/opt/Qoder", "/opt/Qoder IDE"])


def _antigravity_app() -> Path | None:
    return _app_folder("Antigravity", ["Antigravity"], ["/usr/share/antigravity", "/opt/Antigravity", "/usr/bin/antigravity"])


_action_lock = threading.Lock()
_path_lock = threading.Lock()
_path_ready = False
PATH_MARK = "__MIQIPET_PATH__"
# How the tools' command lines are run. Their output is UTF-8 (claude, codex, pi are Node programs
# and print ✔ and …), whatever the Windows code page: read with the default (GBK on a Chinese
# Windows) subprocess.run raised UnicodeDecodeError after the install itself had worked. The app has
# no console on Windows, so each child would open its own black window without CREATE_NO_WINDOW.
RUN = {"capture_output": True, "text": True, "encoding": "utf-8", "errors": "replace", "timeout": COMMAND_TIMEOUT_S,
       "stdin": subprocess.DEVNULL, "creationflags": 0x08000000 if sys.platform == "win32" else 0}


def _login_path() -> None:
    """An app started from the Dock or at login has a short PATH without claude, codex and friends:
    take the login shell's once. Falls back to the usual install folders."""
    global _path_ready
    if sys.platform == "win32":
        return
    with _path_lock:   # the settings page detects from several threads: all wait for the one PATH
        if _path_ready:
            return
        extra = _shell_path()
        nvm = sorted((HOME / ".nvm" / "versions" / "node").glob("*/bin"), reverse=True)
        extra += [str(HOME / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", str(HOME / ".opencode/bin"),
                  str(HOME / ".bun/bin"), str(HOME / ".cargo/bin"), str(HOME / ".volta/bin"), *map(str, nvm[:1])]
        have = os.environ.get("PATH", "").split(os.pathsep)
        os.environ["PATH"] = os.pathsep.join(have + [p for p in dict.fromkeys(extra) if p not in have])
        _path_ready = True


def _shell_path() -> list:
    """The PATH an interactive login shell ends up with: node managers (nvm, fnm) add theirs in
    .zshrc / .bashrc, which only interactive shells read. Between marks, because such a shell may
    print a greeting first."""
    shell = os.environ.get("SHELL") or "/bin/zsh"
    for flags in ("-ilc", "-lc"):
        try:
            out = subprocess.run([shell, flags, f'printf "{PATH_MARK}%s{PATH_MARK}" "$PATH"'], capture_output=True,
                                 text=True, errors="replace", timeout=3, stdin=subprocess.DEVNULL,
                                 env=core.system_env()).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        parts = out.split(PATH_MARK)
        if len(parts) >= 3:
            return [p for p in parts[-2].split(":") if p]
    return []


def which(name: str) -> str | None:
    _login_path()
    return shutil.which(name)


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return "unreadable"


def _same(a, b) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except (OSError, ValueError):
        return False


def _same_bytes(a, b) -> bool:
    try:
        return Path(a).read_bytes() == Path(b).read_bytes()
    except OSError:
        return False


def _hooked(state: str, detail: str = "", note: str = "") -> dict:
    return {"state": state, "detail": detail, "note": note}


# ── Detection ────────────────────────────────────────────────────

def detect_claude_code() -> dict:
    tool = which("claude")
    listed = HOME / ".claude" / "plugins" / "installed_plugins.json"
    data = _read_json(listed)
    if data is None or data == "unreadable":
        hooked = _hooked("unknown", str(listed))
    elif PLUGIN_NAME in json.dumps(data):
        markets = _read_json(HOME / ".claude" / "plugins" / "known_marketplaces.json")
        source = (markets or {}).get(PLUGIN_NAME, {}) if isinstance(markets, dict) else {}
        path = (source.get("source") or {}).get("path") or source.get("installLocation")
        hooked = (_hooked("elsewhere", path, tr("接的是别处的一份插件，点「更新」换成这个 MiqiPet 的")) if path and not _same(path, ROOT)
                  else _hooked("found", str(listed)))
    elif OLD_PLUGIN_NAME in json.dumps(data):
        hooked = _hooked("elsewhere", str(listed), tr(OLD_NOTE))
    else:
        hooked = _hooked("absent", str(listed), tr("用 --plugin-dir 临时加载的看不到"))
    return {"id": "claude_code", "name": "Claude Code", "src": "CC", "tool": tool, "installed": tool is not None,
            "hooked": hooked, "steps": tr("装好或更新后重启 claude，在 /hooks 里能看到 14 个事件")}


def detect_codex() -> dict:
    tool = which("codex")
    cache = HOME / ".codex" / "plugins" / "cache" / PLUGIN_NAME
    root = HOME / ".codex"
    hooked = (_hooked("found", str(cache)) if cache.is_dir()
              else _hooked("elsewhere", str(cache), tr(OLD_NOTE)) if (root / "plugins" / "cache" / OLD_PLUGIN_NAME).is_dir()
              else _hooked("absent" if root.is_dir() else "unknown", str(cache)))
    return {"id": "codex", "name": "Codex CLI", "src": "CX", "tool": tool, "installed": tool is not None,
            "hooked": hooked, "steps": tr("需要在 codex 里运行 /hooks，信任 12 个事件；每次更新后都要重新信任"),
            "warn_steps": True}


def detect_opencode() -> dict:
    tool = which("opencode")
    link = HOME / ".config" / "opencode" / "plugins" / f"{PLUGIN_NAME}.js"
    target = PLUGIN / "adapters" / "opencode" / f"{PLUGIN_NAME}.js"
    if not link.exists() and not link.is_symlink() and (link.with_name(f"{OLD_PLUGIN_NAME}.js").is_symlink() or link.with_name(f"{OLD_PLUGIN_NAME}.js").exists()):
        hooked = _hooked("elsewhere", str(link), tr(OLD_NOTE))
    elif link.is_symlink():
        dest = os.readlink(link)
        hooked = (_hooked("found", str(link)) if _same(link, target)
                  else _hooked("elsewhere", dest, tr("接的是别处的一份插件，点「更新」换成这个 MiqiPet 的")))
    elif link.exists():
        if sys.platform == "win32":   # a copy there (make() below): hooked when it is this snapshot's file
            hooked = (_hooked("found", str(link)) if _same_bytes(link, target)
                      else _hooked("elsewhere", str(link), tr("是别的版本的插件文件，点「更新」换成这个 MiqiPet 的")))
        else:
            hooked = _hooked("unknown", str(link), tr("不是软链，可能是手动拷贝的"))
    else:
        hooked = _hooked("absent", str(link))
    return {"id": "opencode", "name": "OpenCode", "src": "OC", "tool": tool, "installed": tool is not None,
            "hooked": hooked, "steps": tr("重启 opencode 后生效；需要 OpenCode 2.0 以上")}


def detect_pi() -> dict:
    tool = which("pi")
    settings = HOME / ".pi" / "agent" / "settings.json"
    data = _read_json(settings)
    target = PLUGIN / "adapters" / "pi" / f"{PLUGIN_NAME}.ts"
    if not isinstance(data, dict):
        hooked = _hooked("unknown" if data else ("absent" if tool else "unknown"), str(settings))
    else:
        # pi on Windows writes the path with backslashes (otherwise installed, yet shown as not hooked up)
        entries = [p for p in data.get("packages", []) if isinstance(p, str) and p.replace("\\", "/").endswith(f"adapters/pi/{PLUGIN_NAME}.ts")]
        paths = [(settings.parent / p) for p in entries]
        if any(_same(p, target) for p in paths):
            hooked = _hooked("found", str(settings))
        elif paths:
            hooked = _hooked("elsewhere", str(paths[0]), tr("接的是别处的一份插件，点「更新」换成这个 MiqiPet 的"))
        elif _pi_old_entries(data):
            hooked = _hooked("elsewhere", str(settings), tr(OLD_NOTE))
        else:
            hooked = _hooked("absent", str(settings))
    return {"id": "pi", "name": "pi", "src": "PI", "tool": tool, "installed": tool is not None,
            "hooked": hooked, "steps": tr("重启 pi 后生效")}


def _pi_old_entries(data: dict) -> list:
    """The clawd-mood era extension's entries in pi's settings (whatever path they were installed from)."""
    return [p for p in data.get("packages", []) if isinstance(p, str) and p.replace("\\", "/").endswith(f"adapters/pi/{OLD_PLUGIN_NAME}.ts")]


def _workbuddy_cli() -> list | None:
    """The argv that runs WorkBuddy's command line: the copy inside the app (it is the one that
    knows the app's plugin folder), else a codebuddy on PATH. The copy in the app is a Node script
    with a #! line: run as it is on macOS and Linux, and through node on Windows, where a script
    is not a program (no node on PATH there: back to a codebuddy on PATH)."""
    app = _workbuddy_app()
    if app is not None:
        resources = app / "Contents" / "Resources" if sys.platform == "darwin" else app / "resources"
        script = resources / "app.asar.unpacked" / "cli" / "bin" / "codebuddy"
        if script.is_file():
            if sys.platform != "win32":
                return [str(script)]
            node = which("node")
            if node:
                return [node, str(script)]
    cli = which("codebuddy")
    return [cli] if cli else None


def detect_workbuddy() -> dict:
    app = _workbuddy_app()
    cli = _workbuddy_cli()
    root = HOME / ".workbuddy"
    cache = root / "plugins" / "cache" / PLUGIN_NAME
    markets = _read_json(root / "plugins" / "known_marketplaces.json")
    source = markets.get(PLUGIN_NAME) if isinstance(markets, dict) else None
    path = ((source or {}).get("source") or {}).get("path") or (source or {}).get("installLocation")
    if cache.is_dir() and path and not _same(path, ROOT):
        hooked = _hooked("elsewhere", path, tr("接的是别处的一份插件，点「更新」换成这个 MiqiPet 的"))
    elif cache.is_dir():
        hooked = _hooked("found", str(cache))
    elif (root / "plugins" / "cache" / OLD_PLUGIN_NAME).is_dir():
        hooked = _hooked("elsewhere", str(cache), tr(OLD_NOTE))
    else:
        hooked = _hooked("absent" if root.is_dir() else "unknown", str(cache))
    tool = str(app) if app else (cli[-1] if cli else None)
    return {"id": "workbuddy", "name": "WorkBuddy", "src": "WB", "tool": tool, "installed": cli is not None,
            "hooked": hooked, "steps": tr("装好或更新后重启 WorkBuddy")}


def latest_dsh() -> tuple:
    """(version, file name) of the newest packed DeepSeek plugin in dist/."""
    best = None
    for f in (ROOT / "dist").glob(f"{PLUGIN_NAME}-dsh-*.tgz"):
        m = re.fullmatch(rf"{PLUGIN_NAME}-dsh-(\d+)\.(\d+)\.(\d+)\.tgz", f.name)
        if m:
            key = tuple(int(x) for x in m.groups())
            if best is None or key > best[0]:
                best = (key, f.name)
    if best is None:
        return None, None
    return ".".join(map(str, best[0])), best[1]


def detect_deepseek() -> dict:
    tool = which("dsh")
    profiles = HOME / ".dsh" / "profiles"
    found = {}
    for pkg in sorted(profiles.glob("*/package.json")):
        data = _read_json(pkg)
        deps = ((data or {}).get("dependencies") or {}) if isinstance(data, dict) else {}
        spec = deps.get(f"{PLUGIN_NAME}-dsh")
        if spec:
            m = re.search(rf"{PLUGIN_NAME}-dsh-(\d+\.\d+\.\d+)\.tgz", spec)
            found[pkg.parent.name] = m.group(1) if m else "?"
        elif deps.get(f"{OLD_PLUGIN_NAME}-dsh"):
            found[pkg.parent.name] = OLD_DSH   # the clawd-mood era package: counts as outdated below
    version, name = latest_dsh()
    url = f"{DOWNLOAD_BASE}/{name}" if name else None
    if found:
        text = tr("，").join(tr("{0}（{1}）", tr("旧版") if v == OLD_DSH else v, tr("桌面版") if p == "desktop" else p) for p, v in found.items())
        hooked = _hooked("found", text)
    else:
        hooked = _hooked("absent" if profiles.is_dir() else "unknown", str(profiles))
    newest = [v for v in found.values() if v != "?"]
    outdated = bool(version and newest and any(v == OLD_DSH or _version(v) < _version(version) for v in newest))
    return {"id": "deepseek", "name": "DeepSeek Harness", "src": "DS", "tool": tool,
            "installed": tool is not None or (profiles / "desktop").is_dir(),
            "hooked": hooked, "versions": found, "latest": version, "outdated": outdated, "url": url,
            "steps": tr("桌面版要在插件管理里粘贴地址安装；装完重启。装过旧版的，装好新的后在插件管理里把旧的移除")}


def _version(v: str) -> tuple:
    return tuple(int(x) for x in v.split(".")) if re.fullmatch(r"\d+\.\d+\.\d+", v) else (0,)


# Same shape as tools/cursor_hooks.py OURS: any MiqiPet hook.sh / hook.py / MiqiPet.exe --hook run with the cursor argument
CURSOR_OURS = re.compile(r"""(?:scripts/hook\.(?:py|sh)['"]?|MiqiPet(?:\.exe)?['"]? --hook) cursor\b""", re.IGNORECASE)


def _packaged_windows() -> bool:
    """The packaged Windows app: tools/*_hooks.py write `MiqiPet.exe --hook ...` entries (no uv there)."""
    return core.FROZEN and sys.platform == "win32"


def _runs_this_hook(text: str) -> bool:
    """A hook entry's command line (backslashes already turned into /) runs this MiqiPet's hook:
    this snapshot's scripts/hook.*, or, in the packaged Windows app, this executable with --hook."""
    if f"{(PLUGIN / 'scripts').as_posix()}/hook." in text:
        return True
    exe = Path(sys.executable).as_posix()
    return _packaged_windows() and "--hook" in text and exe.lower() in text.lower()


def detect_cursor() -> dict:
    tool = which("cursor") or which("cursor-agent")
    hooks = HOME / ".cursor" / "hooks.json"
    try:
        config = json.loads(hooks.read_text(encoding="utf-8") or "{}")
        events = config.get("hooks", {}) if isinstance(config, dict) else {}
        entries = [e for v in events.values() if isinstance(v, list) for e in v] if isinstance(events, dict) else []
        commands = [e["command"] for e in entries if isinstance(e, dict) and isinstance(e.get("command"), str)]
        # Parsed, not matched on the raw text: Cursor may rewrite the file with \uXXXX escapes or \\ paths
        ours = [c.replace("\\", "/") for c in commands if CURSOR_OURS.search(c.replace("\\", "/"))]
        if not ours:
            hooked = _hooked("absent", str(hooks))
        elif any(_runs_this_hook(c) for c in ours):
            hooked = _hooked("found", str(hooks))
        else:
            hooked = _hooked("elsewhere", str(hooks), tr("条目指向别处的仓库"))
    except FileNotFoundError:
        hooked = _hooked("absent" if hooks.parent.is_dir() else "unknown", str(hooks))
    except (OSError, ValueError):   # unreadable or not plain JSON: cannot tell
        hooked = _hooked("unknown", str(hooks))
    return {"id": "cursor", "name": "Cursor", "src": "CU", "tool": tool,
            "installed": tool is not None or hooks.parent.is_dir(),
            "hooked": hooked, "steps": tr("新开对话后生效")}


QODER_DIRS = [HOME / ".qoder", HOME / ".qoder-cn"]   # the China build keeps its own


def _qoder_ours(handler) -> bool:
    """Same rule as tools/qoder_hooks.py is_ours: named miqipet, or hook.* (MiqiPet --hook) run with qoder."""
    if not isinstance(handler, dict):
        return False
    text = _qoder_text(handler)
    return handler.get("name") == PLUGIN_NAME or (
        ("scripts/hook." in text or "--hook" in text and "miqipet" in text.lower()) and "qoder" in text)


def _qoder_text(handler: dict) -> str:
    words = [handler.get("command")] + list(handler.get("args") or [])
    return " ".join(w for w in words if isinstance(w, str)).replace("\\", "/")


def detect_qoder() -> dict:
    app = _qoder_app()
    tool = which("qodercli") or (str(app) if app else None)
    dirs = [d for d in QODER_DIRS if d.is_dir()]
    states = []
    for d in dirs:
        data = _read_json(d / "settings.json")
        if data == "unreadable" or (data is not None and not isinstance(data, dict)):
            states.append("unknown")
            continue
        groups = [g for v in ((data or {}).get("hooks") or {}).values() if isinstance(v, list) for g in v]
        ours = [h for g in groups if isinstance(g, dict) for h in (g.get("hooks") or []) if _qoder_ours(h)]
        states.append("absent" if not ours else "found" if any(_runs_this_hook(_qoder_text(h)) for h in ours) else "elsewhere")
    where = tr("，").join(str(d / "settings.json") for d in dirs) or str(QODER_DIRS[0] / "settings.json")
    if not dirs:
        hooked = _hooked("unknown", where)
    elif "elsewhere" in states:
        hooked = _hooked("elsewhere", where, tr("条目指向别处的仓库，点「更新」换成这个 MiqiPet 的"))
    elif all(st == "found" for st in states):
        hooked = _hooked("found", where)
    elif "unknown" in states:
        hooked = _hooked("unknown", where)
    else:
        hooked = _hooked("absent", where)
    return {"id": "qoder", "name": "Qoder", "src": "QD", "tool": tool,
            "installed": tool is not None or bool(dirs),
            "hooked": hooked, "steps": tr("新开对话后生效")}


ANTIGRAVITY_HOOKS = HOME / ".gemini" / "config" / "hooks.json"   # shared by the agy CLI, the app and the IDE


def detect_antigravity() -> dict:
    """Same rule as tools/antigravity_hooks.py is_ours: a handler running scripts/hook.* with antigravity."""
    app = _antigravity_app()
    tool = which("agy") or (str(app) if app else None)
    data = _read_json(ANTIGRAVITY_HOOKS)
    where = str(ANTIGRAVITY_HOOKS)
    installed = tool is not None or ANTIGRAVITY_HOOKS.parent.is_dir() or (HOME / ".gemini" / "antigravity").is_dir()
    if data == "unreadable" or (data is not None and not isinstance(data, dict)):
        hooked = _hooked("unknown", where)
    else:
        texts = []
        for group in (data or {}).values():
            for entries in (group.values() if isinstance(group, dict) else []):
                for entry in entries if isinstance(entries, list) else []:
                    for h in ([entry] + list(entry.get("hooks") or [])) if isinstance(entry, dict) else []:
                        text = str(h.get("command") or "").replace("\\", "/") if isinstance(h, dict) else ""
                        if ("scripts/hook." in text or "--hook" in text and "miqipet" in text.lower()) and "antigravity" in text:
                            texts.append(text)
        if not texts:
            hooked = _hooked("absent", where)
        elif all(_runs_this_hook(t) for t in texts):
            hooked = _hooked("found", where)
        else:
            hooked = _hooked("elsewhere", where, tr("条目指向别处的仓库，点「更新」换成这个 MiqiPet 的"))
    return {"id": "antigravity", "name": "Antigravity", "src": "AG", "tool": tool, "installed": installed,
            "hooked": hooked, "steps": tr("新开对话后生效")}


DETECTORS = [detect_claude_code, detect_codex, detect_opencode, detect_pi, detect_workbuddy, detect_deepseek, detect_cursor,
             detect_qoder, detect_antigravity]


def actions_for(agent: dict) -> list:
    if not agent["installed"]:
        return []
    state = agent["hooked"]["state"]
    if agent["id"] == "deepseek":
        # The desktop profile only takes a pasted address; the command line works for the web profile
        return ["install"] if agent["tool"] and state != "found" else (["update"] if agent.get("outdated") and agent["tool"] else [])
    if state in ("absent", "unknown"):
        return ["install"]
    if state == "elsewhere":
        return ["update"]
    return ["remove"] if agent["id"] in ("opencode", "pi") else ["update", "remove"]


def detect_all() -> list:
    if core.HOOK is None:
        return []
    agents = []
    for detect in DETECTORS:
        try:
            agent = detect()
        except Exception as e:   # one tool's odd file must not hide the others
            agent = {"id": detect.__name__[7:], "name": detect.__name__[7:], "installed": False,
                     "hooked": _hooked("unknown", str(e))}
        agent["actions"] = actions_for(agent)
        agents.append(agent)
    return agents


# ── Actions ──────────────────────────────────────────────────────

def _uv() -> str:
    return which("uv") or "uv"


def _quiet(argv: list, env: dict | None = None, cwd: str | None = None):
    """A step that is allowed to fail: taking out an installation under the plugin's old name, which is
    usually not there. Its output is shown when it did something; a failure is silent."""
    def run():
        try:
            done = subprocess.run(argv, cwd=cwd, env=core.system_env(env), **RUN)
        except (OSError, subprocess.SubprocessError):
            return ""
        return (done.stdout + done.stderr).strip() if done.returncode == 0 else ""
    return run


def _commands(agent_id: str, action: str) -> list:
    """[(argv, env extras, cwd)] or Python callables, run in order; the first failure stops them.
    install and update first take out an installation under the old plugin name (0.4.0 and before)."""
    root = str(ROOT)
    spec, old_spec = f"{PLUGIN_NAME}@{PLUGIN_NAME}", f"{OLD_PLUGIN_NAME}@{OLD_PLUGIN_NAME}"
    if agent_id == "claude_code":
        c = which("claude") or "claude"
        old = [_quiet([c, "plugin", "uninstall", old_spec], cwd=root), _quiet([c, "plugin", "marketplace", "remove", OLD_PLUGIN_NAME], cwd=root)]
        add = [([c, "plugin", "marketplace", "add", root], {}, root), ([c, "plugin", "install", spec], {}, root)]
        drop = [([c, "plugin", "uninstall", spec], {}, root),
                ([c, "plugin", "marketplace", "remove", PLUGIN_NAME], {}, root)]
        # update: the plugin may be on record only under the old name or from elsewhere, so taking
        # this one out first is allowed to fail
        return {"install": old + add, "update": old + [_quiet(*step) for step in drop] + add, "remove": drop}[action]
    if agent_id == "codex":
        c = which("codex") or "codex"
        old = [_quiet([c, "plugin", "remove", old_spec], cwd=root), _quiet([c, "plugin", "marketplace", "remove", OLD_PLUGIN_NAME], cwd=root),
               lambda: shutil.rmtree(HOME / ".codex" / "plugins" / "cache" / OLD_PLUGIN_NAME, ignore_errors=True) or ""]   # remove keeps the copy
        add = [([c, "plugin", "marketplace", "add", "."], {}, root), ([c, "plugin", "add", spec], {}, root)]
        drop = [_quiet([c, "plugin", "remove", spec], cwd=root)]   # not there yet when coming from the old name
        # update registers the marketplace again: the one on record may be the old name's, just removed
        return {"install": old + add, "update": old + drop + add, "remove": [([c, "plugin", "remove", spec], {}, root), ([c, "plugin", "marketplace", "remove", PLUGIN_NAME], {}, root),
                           # codex keeps the cached copy, and that folder is what detect_codex() goes by: still 已接入 after a remove
                           lambda: shutil.rmtree(HOME / ".codex" / "plugins" / "cache" / PLUGIN_NAME, ignore_errors=True) or ""]}[action]
    if agent_id == "workbuddy":
        c = _workbuddy_cli() or ["codebuddy"]
        # WorkBuddy 5.9+ ships only the lite bundle (dist/codebuddy-lite-wb.mjs); without this the bin
        # looks for dist/codebuddy and fails. Older builds without it fall back to headless, then full.
        env = {"CODEBUDDY_CONFIG_DIR": str(HOME / ".workbuddy"), "CODEBUDDY_FORCE_LITE_WB_BUNDLE": "1"}
        old = [_quiet([*c, "plugin", "uninstall", old_spec], env, root), _quiet([*c, "plugin", "marketplace", "remove", OLD_PLUGIN_NAME], env, root),
               lambda: shutil.rmtree(HOME / ".workbuddy" / "plugins" / "cache" / OLD_PLUGIN_NAME, ignore_errors=True) or ""]
        add = [([*c, "plugin", "marketplace", "add", root], env, root), ([*c, "plugin", "install", spec], env, root)]
        drop = [([*c, "plugin", "uninstall", spec], env, root),
                ([*c, "plugin", "marketplace", "remove", PLUGIN_NAME], env, root)]
        # uninstall keeps the copied plugin; same version, and a reinstall would use the old files
        clear = [lambda: shutil.rmtree(HOME / ".workbuddy" / "plugins" / "cache" / PLUGIN_NAME, ignore_errors=True) or "cleared the plugin cache"]
        return {"install": old + add, "update": old + [_quiet(*step) for step in drop] + clear + add, "remove": drop}[action]
    if agent_id == "opencode":
        link = HOME / ".config" / "opencode" / "plugins" / f"{PLUGIN_NAME}.js"
        old_link = link.with_name(f"{OLD_PLUGIN_NAME}.js")
        target = PLUGIN / "adapters" / "opencode" / f"{PLUGIN_NAME}.js"

        def make():
            link.parent.mkdir(parents=True, exist_ok=True)
            for path in (link, old_link):
                if path.is_symlink() or (sys.platform == "win32" and path.is_file()):
                    path.unlink()
            if sys.platform == "win32":   # symlinks need developer mode or admin rights: copy the file
                shutil.copy2(target, link)
            else:
                os.symlink(target, link)
            return tr("已接入")

        def drop():
            removed = False
            for path in (link, old_link):
                if path.is_symlink() or (sys.platform == "win32" and path.is_file()):
                    path.unlink()
                    removed = True
            return tr("已移除") if removed else "nothing to remove"
        return {"install": [make], "update": [make], "remove": [drop]}[action]
    if agent_id == "pi":
        c = which("pi") or "pi"
        ts = str(PLUGIN / "adapters" / "pi" / f"{PLUGIN_NAME}.ts")
        settings = HOME / ".pi" / "agent" / "settings.json"
        data = _read_json(settings)
        # pi lists them relative to its settings file; remove wants the path it was installed with (absolute)
        old = [_quiet([c, "remove", str((settings.parent / p).resolve())], cwd=root) for p in (_pi_old_entries(data) if isinstance(data, dict) else [])]
        return {"install": old + [([c, "install", ts], {}, root)], "update": old + [([c, "install", ts], {}, root)],
                "remove": [([c, "remove", ts], {}, root)]}[action]
    if agent_id in ("cursor", "qoder", "antigravity"):
        verb = "uninstall" if action == "remove" else "install"
        script = f"{agent_id}_hooks.py"
        if core.FROZEN:
            return [lambda: _run_hooks_script(script, verb)]
        return [([_uv(), "run", str(ROOT / "tools" / script), verb], {}, root)]
    if agent_id == "deepseek":
        c = which("dsh") or "dsh"
        _, name = latest_dsh()
        if action == "remove":
            return [([c, "plugin", "--profile", "web", "remove", f"{PLUGIN_NAME}-dsh"], {}, root)]
        if name is None:
            raise KeyError(agent_id)
        # dsh hands the rest to pnpm, which takes a tarball's path (recorded as file:<path>)
        return [_quiet([c, "plugin", "--profile", "web", "remove", f"{OLD_PLUGIN_NAME}-dsh"], cwd=root),
                ([c, "plugin", "--profile", "web", "add", str(_dsh_local(name))], {}, root)]
    raise KeyError(agent_id)


def _dsh_local(name: str) -> Path:
    """The packed DeepSeek plugin at a path that outlives this app's location: pnpm keeps the path it
    was given in the profile's package.json, and the bundle moves with every update.
    <config dir>/plugins/<name>; a published version never changes (pack.mjs), so a copy that is
    there is kept."""
    src = ROOT / "dist" / name
    dest = core.config_path().parent / "plugins" / name
    if not _same_bytes(src, dest):
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    return dest


def _run_hooks_script(name: str, verb: str) -> str:
    """The frozen app has no uv: run the repository's tools/cursor_hooks.py, qoder_hooks.py or antigravity_hooks.py in this
    process instead (they are standard library only). The script is loaded without running it and its main(argv, out)
    called with its own output stream, so no global stdout is swapped under the app's other threads. Its output is
    returned; a failure is an OSError, which run_action reports like any other failed step. Serialized by
    _action_lock, which run_action holds."""
    script = ROOT / "tools" / name
    out = io.StringIO()
    try:
        main = runpy.run_path(str(script), run_name="miqipet_hooks")["main"]   # not __main__: defines, runs nothing
        main([verb], out)
    except SystemExit as e:   # a str code is sys.exit("message"): the error itself
        if isinstance(e.code, str):
            raise OSError(e.code) from None
        if e.code not in (None, 0):
            raise OSError(tr("没有成功（退出码 {0}）\n{1}", e.code, out.getvalue()).strip()) from None
    except Exception as e:  # noqa: BLE001  - a bug in the script must not take the app down
        raise OSError(tr("没有成功：{0!r}", e)) from None
    return out.getvalue().strip() or tr("完成")


def run_action(agent_id: str, action: str) -> dict:
    if core.HOOK is None:
        return {"ok": False, "output": tr("工具接入的组件没找到，请重新安装 MiqiPet")}
    if action not in ("install", "update", "remove"):
        return {"ok": False, "output": f"unknown action {action}"}
    if not _action_lock.acquire(blocking=False):
        return {"ok": False, "output": tr("另一个操作还在进行，请稍等")}
    output = []
    ok = True
    try:
        try:
            steps = _commands(agent_id, action)
        except KeyError:
            return {"ok": False, "output": f"unknown agent {agent_id}"}
        for step in steps:
            if callable(step):
                try:
                    output.append(str(step()))
                except OSError as e:
                    output.append(f"error: {e}")
                    ok = False
                    break
                continue
            argv, env, cwd = step
            try:
                done = subprocess.run(argv, cwd=cwd, env=core.system_env(env), **RUN)
                output.append((done.stdout + done.stderr).strip() or (tr("{0} 没有成功（退出码 {1}）", Path(argv[0]).name, done.returncode) if done.returncode else ""))
                # Taking out something that is not there is fine; a failed install or update is not
                if done.returncode and action != "remove":
                    ok = False
                    break
            except FileNotFoundError:
                output.append(tr("找不到 {0}", Path(argv[0]).name))
                ok = False
                break
            except subprocess.TimeoutExpired:
                output.append(tr("超过 {0} 秒没有结束", COMMAND_TIMEOUT_S))
                ok = False
                break
            except OSError as e:   # not runnable (permissions, a broken .cmd): say so, not an exception in the page
                output.append(tr("{0} 运行不了：{1}", Path(argv[0]).name, e))
                ok = False
                break
    finally:
        _action_lock.release()
    text = core.scrub("\n".join(o for o in output if o))
    agent = next((a for a in detect_all() if a["id"] == agent_id), None)
    return {"ok": ok, "output": text[-OUTPUT_TAIL:], "agent": agent}


if __name__ == "__main__":
    print(json.dumps(detect_all(), ensure_ascii=False, indent=2))
