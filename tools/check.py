#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = ["pyflakes>=3.2"]
# ///
"""Checks the things this repository keeps in step by hand. Reads files only: no build, no network.

    check.py                       run every check; exit 1 when one fails
    check.py --plugin-version X    write X as the plugin's version into every manifest that carries it

What is checked:

  protocol   hook/protocol.json against its implementations: the version (daemon.py, core.py), the line
             limit (the firmware), the states (the firmware, hook.py, the adapters, appdefs.py), the sources
             (every theme of the firmware, hook.py and the adapters, agents.py), the portfile names
             (daemon.py, hook.py, core.py, the adapters), and the adapters' copies of the code that finds
             the daemon, which must be the same code.
  versions   the plugin's version is the same in every manifest; hook/dist/ holds exactly one packed
             DeepSeek plugin, of the version in its package.json, with its files as they are now.
  deps       pyproject.toml lists everything hook/plugin/scripts/daemon.py's script header lists (the
             packaged app runs the daemon in its own process).
  i18n       the interface's text is Chinese in the code and translated by tables (web/locales/*.js):
             every Chinese string of the app's Python and of the pages' scripts is the text of a tr() or
             N_() call, and every table translates every text (those, the pages' markup, the styles'
             names, the update scripts' failure reasons) with the same {0} {1}… and nothing else.

  source     hook.py and daemon.py parse as Python 3.9 (the hooks run on the python3 the system ships),
             and pyflakes finds nothing in the app, the plugin's scripts and the tools.

    check.py --texts               print every text to translate, one JSON string per line
"""
import argparse
import ast
import html.parser
import io
import json
import re
import sys
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hook"
PLUGIN = HOOK / "plugin"
FIRMWARE = ROOT / "firmware" / "miqipet"
ADAPTERS = [PLUGIN / "adapters" / "opencode" / "miqipet.js", PLUGIN / "adapters" / "pi" / "miqipet.ts",
            PLUGIN / "adapters" / "dsh" / "index.js"]
# Every file that states the plugin's version, and where in its JSON
PLUGIN_VERSIONS = [(PLUGIN / ".claude-plugin" / "plugin.json", ("version",)),
                   (PLUGIN / ".codebuddy-plugin" / "plugin.json", ("version",)),
                   (PLUGIN / ".codex-plugin" / "plugin.json", ("version",)),
                   (HOOK / ".claude-plugin" / "marketplace.json", ("plugins", 0, "version")),
                   (HOOK / ".codebuddy-plugin" / "marketplace.json", ("plugins", 0, "version"))]
DSH = PLUGIN / "adapters" / "dsh"

problems: list = []


def fail(check: str, message: str) -> None:
    problems.append(f"{check}: {message}")


def text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def same(check: str, what: str, where: Path, found, wanted) -> None:
    if found != wanted:
        show = lambda v: sorted(v) if isinstance(v, set) else v   # noqa: E731
        fail(check, f"{what} in {rel(where)} is {show(found)!r}, hook/protocol.json says {show(wanted)!r}")


def subset(check: str, what: str, where: Path, found: set, allowed: set) -> None:
    extra = sorted(found - allowed)
    if extra:
        fail(check, f"{rel(where)} uses {what} {extra} that hook/protocol.json does not list")


# ── protocol ─────────────────────────────────────────────────────

def constant(path: Path, pattern: str):
    match = re.search(pattern, text(path), re.M)
    return int(match.group(1)) if match else None


# Words an adapter may write as a state: the protocol's own, and near misses worth catching
STATE_WORDS = {"idle", "thinking", "working", "waiting", "done", "error", "sleeping",
               "sleep", "busy", "paused", "running", "complete", "completed", "failed", "ready"}


def adapter_states(source: str) -> set:
    """The states an adapter can send: the quoted words of protocol.json's kind it mentions. An adapter
    names states in tables, calls and comparisons, so every quoted lower-case word is looked at."""
    return set(re.findall(r'"([a-z]+)"', source))


def strip_types(source: str) -> str:
    """The TypeScript adapter's shared code as the JavaScript ones write it: without annotations."""
    source = re.sub(r"\((\w+)\s*:\s*[^)]+\)", r"(\1)", source)                              # one parameter's type
    source = re.sub(r"^(function \w+\([^)]*\))\s*:.*\{$", r"\1 {", source, flags=re.M)        # a function's return type
    source = re.sub(r"\b(let|const)\s+(\w+)\s*:\s*[^=;]+?(\s*[=;])", r"\1 \2\3", source)     # a variable's type
    return source


def shared_code(path: Path) -> str:
    """From the portfile comment to the end of endpoint(): the code every adapter carries a copy of."""
    source = text(path)
    start = source.find("// The daemon's portfile")
    end = source.find("\n}\n", source.find("function endpoint("))
    if start < 0 or end < 0:
        fail("protocol", f"{rel(path)}: cannot find the code that locates the daemon (portfile comment .. endpoint)")
        return ""
    return strip_types(source[start:end])


def check_protocol() -> None:
    check = "protocol"
    spec = json.loads(text(HOOK / "protocol.json"))
    states, sources = set(spec["states"]), set(spec["sources"])
    daemon, hook, core = PLUGIN / "scripts" / "daemon.py", PLUGIN / "scripts" / "hook.py", ROOT / "core.py"
    ino = FIRMWARE / "miqipet.ino"

    for path in (daemon, core):
        same(check, "PROTOCOL", path, constant(path, r"^PROTOCOL = (\d+)"), spec["version"])
    same(check, "LINE_MAX", ino, constant(ino, r"^#define LINE_MAX (\d+)"), spec["framing"]["line_max_bytes"])
    same(check, "MAX_DEPTH", daemon, constant(daemon, r"^MAX_DEPTH = (\d+)"), spec["framing"]["nesting_max"])

    # states: the firmware reads exactly these; writers send a subset; the app names every one
    same(check, "the states", ino, set(re.findall(r'strcmp\(s, "(\w+)"\)\)\s+return MOOD_', text(ino))), states)
    table = re.search(r"^EVENT_TO_STATE = \{(.*?)^\}", text(hook), re.M | re.S)
    subset(check, "states", hook, set(re.findall(r':\s+"(\w+)"', table.group(1))) if table else {"?"}, states)
    app_text = re.search(r"^STATE_TEXT = \{(.*?)\}", text(ROOT / "appdefs.py"), re.M | re.S)
    same(check, "the states of STATE_TEXT", ROOT / "appdefs.py", set(re.findall(r'"(\w+)":', app_text.group(1))) if app_text else set(), states)
    for path in ADAPTERS:
        subset(check, "states", path, adapter_states(text(path)) & STATE_WORDS, states)

    # sources: every theme draws one creature per source; the writers together cover them all
    for theme in sorted(FIRMWARE.glob("theme_*.cpp")):
        skins = re.findall(r'^\s*\{"([A-Z]{2})", \{', text(theme), re.M)
        if skins:
            same(check, "the sources of SKINS", theme, set(skins), sources)
    writers = set(re.findall(r'"([A-Z]{2})"', text(hook)))
    for path in ADAPTERS:
        writers |= set(re.findall(r'src: "([A-Z]{2})"', text(path)))
    if writers & sources != sources or (writers - sources) - {"ID"}:
        fail(check, f"hook.py and the adapters send the sources {sorted(writers)}, hook/protocol.json lists {sorted(sources)}")
    same(check, "the sources", ROOT / "agents.py", set(re.findall(r'"src": "([A-Z]{2})"', text(ROOT / "agents.py"))), sources)

    # the portfile: the same name everywhere
    for path in (daemon, hook, core, *ADAPTERS):
        name = spec["portfiles"]["current"]
        if f'"{name}"' not in text(path):
            fail(check, f"{rel(path)} does not name the portfile {name!r}")

    codes = {path: shared_code(path) for path in ADAPTERS}
    first = ADAPTERS[0]
    for path in ADAPTERS[1:]:
        if codes[path] != codes[first]:
            fail(check, f"{rel(path)} and {rel(first)} locate the daemon with different code: keep the copies the same")


# ── versions ─────────────────────────────────────────────────────

def dig(data, keys):
    for key in keys:
        data = data[key]
    return data


def plugin_versions() -> dict:
    return {path: dig(json.loads(text(path)), keys) for path, keys in PLUGIN_VERSIONS}


def set_plugin_version(version: str) -> None:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        sys.exit(f"{version!r} is not a version like 1.2.3")
    for path, keys in PLUGIN_VERSIONS:
        old = dig(json.loads(text(path)), keys)
        # The value is replaced where it stands, so the file keeps its formatting. Each of these files
        # states the plugin's version once.
        source, count = re.subn(r'("version"\s*:\s*)"' + re.escape(old) + '"', rf'\g<1>"{version}"', text(path))
        if count != 1:
            sys.exit(f"{rel(path)}: expected one \"version\": \"{old}\", found {count}")
        path.write_text(source, encoding="utf-8")
        print(f"{rel(path)}: {old} -> {version}")


def check_versions() -> None:
    check = "versions"
    found = plugin_versions()
    if len(set(found.values())) != 1:
        fail(check, "the plugin's version differs: " + ", ".join(f"{rel(p)} {v}" for p, v in found.items())
             + " (tools/check.py --plugin-version X writes them all)")

    package = json.loads(text(DSH / "package.json"))
    wanted = f"{package['name']}-{package['version']}.tgz"
    packed = sorted(p.name for p in (HOOK / "dist").glob("*.tgz"))
    if packed != [wanted]:
        fail(check, f"hook/dist/ holds {packed}, expected only {wanted} (cd hook/plugin/adapters/dsh && node pack.mjs)")
        return
    current = {"package/index.js": DSH / "index.js", "package/package.json": DSH / "package.json",
               "package/cordis.patch.yml": DSH / "cordis.patch.yml"}
    with tarfile.open(fileobj=io.BytesIO((HOOK / "dist" / wanted).read_bytes())) as tar:
        inside = {m.name: tar.extractfile(m).read() for m in tar.getmembers() if m.isfile()}
    for name, path in current.items():
        if name not in inside:
            fail(check, f"hook/dist/{wanted} has no {name}")
        elif inside[name] != path.read_bytes():
            fail(check, f"hook/dist/{wanted} carries an older {rel(path)}: raise \"version\" in "
                 f"{rel(DSH / 'package.json')} and pack again (a published version is never overwritten)")


# ── deps ─────────────────────────────────────────────────────────

def requirement_name(requirement: str) -> str:
    return re.split(r"[<>=!~;\s\[]", requirement.strip(), maxsplit=1)[0].lower().replace("_", "-")


def check_deps() -> None:
    daemon = PLUGIN / "scripts" / "daemon.py"
    header = re.search(r"^# dependencies = \[(.*?)\]", text(daemon), re.M | re.S)
    needs = {requirement_name(r) for r in re.findall(r'"([^"]+)"', header.group(1))} if header else set()
    project = re.search(r"^dependencies = \[(.*?)^\]", text(ROOT / "pyproject.toml"), re.M | re.S)
    has = {requirement_name(r) for r in re.findall(r'^\s*"([^"]+)"', project.group(1), re.M)} if project else set()
    missing = sorted(needs - has)
    if missing:
        fail("deps", f"pyproject.toml lacks {missing}, which {rel(daemon)} needs")


# ── source ───────────────────────────────────────────────────────

def check_source() -> None:
    check = "source"
    for path in (PLUGIN / "scripts" / "hook.py", PLUGIN / "scripts" / "daemon.py"):
        try:
            ast.parse(text(path), filename=str(path), feature_version=(3, 9))
        except SyntaxError as e:
            fail(check, f"{rel(path)}:{e.lineno} is not Python 3.9: {e.msg}")
    from pyflakes import api, reporter
    out = io.StringIO()
    files = sorted([*ROOT.glob("*.py"), *(PLUGIN / "scripts").glob("*.py"), *(HOOK / "tools").glob("*.py"),
                    *(ROOT / "tools").rglob("*.py")])
    for path in files:
        api.check(text(path), rel(path), reporter.Reporter(out, out))
    for line in out.getvalue().splitlines():
        fail(check, f"pyflakes: {line}")


# ── i18n ─────────────────────────────────────────────────────────

CJK = re.compile("[\u3000-\u303f\u3400-\u9fff\uff00-\uffef]")   # Chinese characters and full-width punctuation
PAGES = ["settings.html", "deck.html", "pet.html"]
SCRIPTS = ["settings.js", "onboarding.js", "deck.js", "pet.js"]
# Chinese that is not interface text of its own: (file, the name it is assigned to)
NOT_TEXT = {("i18n.py", "LANGS"),                      # each language under its own name
            ("updater.py", "APPLY_SCRIPT"), ("updater.py", "APPLY_SCRIPT_LINUX"), ("updater.py", "APPLY_SCRIPT_WIN")}   # their fail "…" reasons are texts, see below
SILENT_CALLS = {"log", "print"}                        # the log is not translated
TEXT_CALLS = {"tr", "N_"}


def python_texts() -> dict:
    """{text: where} of the app's Python, reporting Chinese strings that no tr() / N_() holds."""
    found = {}
    for path in sorted(ROOT.glob("*.py")):
        tree = ast.parse(text(path))
        parent = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Constant) and isinstance(node.value, str) and CJK.search(node.value)):
                continue
            up, held = node, None
            while up in parent and held is None:
                below, up = up, parent[up]
                if isinstance(up, ast.Call):
                    name = getattr(up.func, "id", getattr(up.func, "attr", ""))
                    if name in TEXT_CALLS and up.args and up.args[0] is below:
                        held = "text" if below is node else "inside"
                    elif name in SILENT_CALLS or name in TEXT_CALLS:
                        held = "silent"
                elif isinstance(up, ast.Expr) and below is node:
                    held = "silent"                    # a docstring
                elif isinstance(up, ast.Assign) and (path.name, getattr(up.targets[0], "id", "")) in NOT_TEXT:
                    held = "silent"
            if held == "text":
                found.setdefault(node.value, f"{path.name}:{node.lineno}")
            elif held != "silent":
                fail("i18n", f"{path.name}:{node.lineno}: {node.value[:30]!r} is shown as it is: make it tr(\"…\"), "
                             f"with the values as {{0}} {{1}}…, not an f-string")
    for reason in re.findall(r'(?:fail|Fail) "([^"\n]*)"', text(ROOT / "updater.py")):
        if CJK.search(reason):
            found.setdefault(reason, "updater.py: an apply script")
    return found


def without_comments(source: str) -> str:
    """A script with its comments blanked (lines kept), so Chinese in a comment is not taken for text."""
    out, i, n, last = [], 0, len(source), ""
    while i < n:
        c, two = source[i], source[i:i + 2]
        if two == "//" or two == "/*":
            end = source.find("\n", i) if two == "//" else source.find("*/", i) + 2
            end = n if end < 0 or (two == "/*" and end < 2) else end
            out.append(re.sub(r"[^\n]", " ", source[i:end]))
            i = end
        elif c in "'\"`":
            j = i + 1
            while j < n and source[j] != c:
                j += 2 if source[j] == "\\" else 1
            out.append(source[i:j + 1])
            i, last = j + 1, c
        elif c == "/" and last in "(,=:[!&|?{};\n":   # a regular expression, not a division
            j = i + 1
            while j < n and source[j] not in "/\n":
                j += 2 if source[j] == "\\" else (source.find("]", j) - j + 1 if source[j] == "[" and "]" in source[j:] else 1)
            out.append(source[i:j + 1])
            i, last = j + 1, "/"
        else:
            out.append(c)
            if not c.isspace() or c == "\n":
                last = c
            i += 1
    return "".join(out)


def script_texts() -> dict:
    found = {}
    call = re.compile(r"\btr\(\s*'((?:[^'\\\n]|\\.)*)'")
    for name in SCRIPTS:
        path = ROOT / "web" / name
        source = without_comments(text(path))
        for match in call.finditer(source):
            words = re.sub(r"\\(.)", lambda m: {"n": "\n"}.get(m.group(1), m.group(1)), match.group(1))
            if CJK.search(words):
                found.setdefault(words, f"web/{name}:{source.count(chr(10), 0, match.start()) + 1}")
        rest = call.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), source)
        for number, line in enumerate(rest.split("\n"), 1):
            if CJK.search(line):
                fail("i18n", f"web/{name}:{number}: Chinese outside tr('…'): {line.strip()[:50]!r} (in markup built in "
                             f"the script, translate the words only: `<b>${{tr('…')}}</b>`)")
    return found


class PageTexts(html.parser.HTMLParser):
    """The words web/i18n.js translates in a page's own markup: text, and four attributes."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.found, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        self.skip += tag in ("script", "style")
        self.found += [value for key, value in attrs if key in ("title", "placeholder", "aria-label", "alt") and value]

    def handle_endtag(self, tag):
        self.skip -= tag in ("script", "style")

    def handle_data(self, data):
        if not self.skip:
            self.found.append(data)


def page_texts() -> dict:
    found = {}
    for name in PAGES:
        parser = PageTexts()
        parser.feed(text(ROOT / "web" / name))
        for words in parser.found:
            words = re.sub(r"\s+", " ", words).strip()
            if CJK.search(words):
                found.setdefault(words, f"web/{name}")
    return found


def all_texts() -> dict:
    found = {**python_texts(), **script_texts(), **page_texts()}
    manifest = json.loads(text(ROOT / "firmware" / "previews" / "manifest.json"))
    for theme in manifest["themes"]:
        for words in (theme["name"], theme.get("tagline", "")):
            if words:
                found.setdefault(words, "firmware/previews/manifest.json")
    return found


def holes(words: str) -> list:
    return sorted(set(re.findall(r"\{(\d+)[^{}]*\}", words)))


def check_i18n() -> None:
    check = "i18n"
    texts = all_texts()
    tables = sorted((ROOT / "web" / "locales").glob("*.js"))
    if not tables:
        fail(check, "web/locales/ has no table")
    for path in tables:
        source = text(path)
        try:
            table = json.loads(source[source.index("= {") + 2:source.rindex("}") + 1])
        except ValueError as e:
            fail(check, f"{rel(path)}: after the assignment it must be JSON ({e})")
            continue
        if f"MIQIPET_LOCALES.{path.stem} = " not in source:
            fail(check, f"{rel(path)} must assign to window.MIQIPET_LOCALES.{path.stem}")
        for words, where in texts.items():
            if words not in table:
                fail(check, f"{rel(path)} has no translation of {words[:40]!r} ({where})")
            elif holes(table[words]) != holes(words):
                fail(check, f"{rel(path)}: the translation of {words[:40]!r} must carry the same {{0}} {{1}}… ({where})")
        for words in table:
            if words not in texts:
                fail(check, f"{rel(path)} translates {words[:40]!r}, which is no longer a text")
        for name in PAGES:
            if f'<script src="locales/{path.name}"></script>' not in text(ROOT / "web" / name):
                fail(check, f"web/{name} does not load locales/{path.name} (before i18n.js)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--texts", action="store_true", help="print every text to translate, one JSON string per line")
    ap.add_argument("--plugin-version", metavar="X", help="write X into every manifest that states the plugin's version")
    args = ap.parse_args()
    if args.plugin_version:
        set_plugin_version(args.plugin_version)
    if args.texts:
        print("\n".join(json.dumps(words, ensure_ascii=False) for words in all_texts()))
        return
    for check in (check_protocol, check_versions, check_deps, check_source, check_i18n):
        check()
    if problems:
        print("\n".join(problems))
        sys.exit(1)
    print(f"ok: protocol {json.loads(text(HOOK / 'protocol.json'))['version']}, plugin {next(iter(plugin_versions().values()))}, "
          f"hook/dist, the daemon's dependencies, the sources and the translations are in step")


if __name__ == "__main__":
    main()
