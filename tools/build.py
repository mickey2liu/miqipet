#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Builds the firmware (firmware/miqipet/) as WebAssembly: web/clawd.js for the desktop app and site/clawd.js
for the website, plus the style thumbnails (firmware/previews/).

    build.py            build both, copy the thumbnails, write the clawd.stamp files
                        (needs Emscripten: brew install emscripten)
    build.py --verify   also run the same objects as a node harness over every scene and compare with
                        tools/preview/baseline.txt: 0 frames may differ
    build.py --check    only say whether the stamps and thumbnails match the sources (no Emscripten needed)

The app carries every theme of the firmware: web/clawd.js links them all and web/previews/ has all
their thumbnails. The website shows the eight of THEME_TABLE_SITE, so site/ has a
main module with those and their thumbnails.

The sources are firmware/miqipet/ and the preview tool tools/preview/. The output is committed, so users
never need Emscripten. clawd.stamp records what it was built from: after the firmware's drawing
changes, run this again.

web/clawd.js is a main module (-sMAIN_MODULE=2): a page can load a style package's theme.wasm,
a side module, at run time (tools/package.py builds those; the app itself loads none). MAIN_MODULE=2
exports only what it is told to, so besides EXPORTS it exports the style interface,
tools/style-api.txt: every symbol the built-in themes and the packages under styles/ use. That file
only grows. Its first line, "api N", is the interface's version; a package carries it, and a loader
should refuse packages newer than its main module.
"""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent
sys.path.insert(0, str(APP))
import core  # noqa: E402

ROOT = APP
PREVIEW = ROOT / "tools" / "preview"
FIRMWARE = ROOT / "firmware" / "miqipet"
THUMBS = ROOT / "firmware" / "previews"
OUT = APP / "web" / "clawd.js"
STAMP = OUT.with_name("clawd.stamp")
THUMBS_OUT = APP / "web" / "previews"
SITE_OUT = APP / "site" / "clawd.js"           # the website's themes (THEME_TABLE_SITE)
SITE_STAMP = SITE_OUT.with_name("clawd.stamp")
SITE_THUMBS = APP / "site" / "previews"
BOARD_THUMBS = APP / "web" / "board"          # every theme's squad.png: the board's themes on the 设备 / styles pages
EXPORTS = ["_clawd_begin", "_clawd_feed", "_clawd_step", "_clawd_frame", "_clawd_alert", "_clawd_theme", "_clawd_use",
           "_clawd_gaze", "_clawd_hit"]
RUNTIME = ["ccall", "HEAPU16", "loadDynamicLibrary", "stackSave", "stackRestore"]
STYLES = APP / "styles"                       # style packages: styles/<key>/theme.cpp, see tools/package.py
STYLE_API = HERE / "style-api.txt"
PACKAGE_HEADER = HERE / "style_package.h"     # CLAWD_PACKAGE_THEME(); force-included into every package
# The dynamic loader gives these to every side module itself: never exports of the main module
LOADER_SYMBOLS = {"__memory_base", "__table_base", "__stack_pointer", "__indirect_function_table", "memory"}
FONT_PREFIX = "u8g2_font_"   # a U8g2 font is a data symbol in u8g2_fonts.c


def load_render():
    spec = importlib.util.spec_from_file_location("render", PREVIEW / "render.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def thumbnails() -> list:
    """The style list and its thumbnails: the manifest and each theme's squad sheet."""
    return [THUMBS / "manifest.json", *sorted(THUMBS.glob("theme-*/squad.png"))]


def site_theme_names() -> list:
    """The THEME_X names in theme.h's THEME_TABLE_SITE: the themes the website shows."""
    text = (FIRMWARE / "theme.h").read_text(encoding="utf-8")
    match = re.search(r"#define THEME_TABLE_SITE\(X\)((?:[^\n]*\\\n)*[^\n]*)", text)
    if not match:
        sys.exit("firmware/miqipet/theme.h has no THEME_TABLE_SITE")
    return re.findall(r"X\((THEME_[A-Z0-9_]+)\)", match.group(1))


def site_keys() -> set:
    """Their keys: theme_<key>.cpp defines THEME_<KEY>."""
    return {name[len("THEME_"):].lower() for name in site_theme_names()}


def thumbnail_outputs() -> dict:
    """{output file: bytes}. web/board/ is firmware/previews/'s manifest and squad sheets (every
    theme the board has); site/previews/ the same for the website's themes only; web/previews/,
    the settings window's and the menu's style list, every theme too."""
    out = {BOARD_THUMBS / src.relative_to(THUMBS): src.read_bytes() for src in thumbnails()}
    manifest = json.loads((THUMBS / "manifest.json").read_text(encoding="utf-8"))
    site = dict(manifest, themes=[t for t in manifest["themes"] if t["key"] in site_keys()])
    out[SITE_THUMBS / "manifest.json"] = (json.dumps(site, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    for t in site["themes"]:
        sheet = THUMBS / f"theme-{t['id']}" / "squad.png"
        out[SITE_THUMBS / sheet.relative_to(THUMBS)] = sheet.read_bytes()
    out.update({THUMBS_OUT / src.relative_to(THUMBS): src.read_bytes() for src in thumbnails()})
    return out


def copy_thumbnails() -> None:
    for folder in (THUMBS_OUT, SITE_THUMBS, BOARD_THUMBS):
        if folder.exists():
            shutil.rmtree(folder)
    for dst, data in thumbnail_outputs().items():
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)


def sources(render):
    """Everything the output depends on, in a stable order."""
    lib = render.find_libraries()
    libs = [lib / render.LIB_NAMES[0] / "Adafruit_GFX.cpp", lib / render.LIB_NAMES[1] / "src" / "U8g2_for_Adafruit_GFX.cpp",
            lib / render.LIB_NAMES[1] / "src" / "u8g2_fonts.c"]
    own = [HERE / "wasm_main.cpp", Path(__file__), STYLE_API, *sorted((PREVIEW / "shim").rglob("*.h")),
           *sorted(FIRMWARE.glob("*.ino")), *sorted(FIRMWARE.glob("*.h")), *sorted(FIRMWARE.glob("*.cpp")),
           *thumbnails()]
    return lib, libs, own


def stamp_text(render) -> str:
    """The sketch and our own files by content; the libraries by their path, which carries no
    version: Arduino's library folder is the same for every version, so name the files' hashes."""
    _, libs, own = sources(render)
    lines = []
    for path in [*own, *libs]:
        if path.is_relative_to(APP):
            rel = path.relative_to(APP).as_posix()
        else:
            rel = path.name
        lines.append(f"{hashlib.sha1(path.read_bytes()).hexdigest()}  {rel}")
    return "\n".join(lines) + "\n"


def check(render) -> bool:
    expected = stamp_text(render).splitlines()
    for out, stamp in ((OUT, STAMP), (SITE_OUT, SITE_STAMP)):
        rel = out.relative_to(APP).as_posix()
        if not out.exists() or not stamp.exists():
            print(f"missing: {rel}; run uv run tools/build.py")
            return False
        if [l for l in stamp.read_text().splitlines() if not l.startswith("#")] != expected:
            print(f"{rel} is out of date with {ROOT}: run uv run tools/build.py")
            return False
    wanted = thumbnail_outputs()
    present = {p for folder in (THUMBS_OUT, SITE_THUMBS, BOARD_THUMBS) if folder.exists() for p in folder.rglob("*") if p.is_file()}
    stale = sorted(p.relative_to(APP).as_posix() for p in set(wanted) | present
                   if p not in wanted or not p.is_file() or p.read_bytes() != wanted[p])
    if stale:
        print("web/previews/, web/board/ or site/previews/ differs from firmware/previews/: run uv run tools/build.py ("
              + ", ".join(stale) + ")")
        return False
    print(f"ok: web/clawd.js, site/clawd.js and their previews match {ROOT}")
    return True


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        sys.exit(f"{name} not found: brew install emscripten (macOS) or see emscripten.org")
    return found


def compile_setup(render):
    """(flags, include dirs) of every unit. -fPIC everywhere: the main module and the side modules
    (style packages) are linked dynamically."""
    lib = render.find_libraries()
    gfx, u8g2, ajson = lib / render.LIB_NAMES[0], lib / render.LIB_NAMES[1] / "src", lib / render.LIB_NAMES[2] / "src"
    includes = [PREVIEW / "shim", gfx, u8g2, ajson, FIRMWARE]
    flags = [f for f in render.HOST_FLAGS if f != "-O1"] + ["-Os", "-fdata-sections", "-ffunction-sections", "-fPIC"]
    return flags, includes


def compile_unit(compiler, std, src: Path, obj: Path, flags, includes, extra=()) -> Path:
    cmd = [compiler, *std, *flags, *extra, *[f"-I{i}" for i in includes], "-c", str(src), "-o", str(obj)]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"compile failed: {src}\n{done.stderr}")
    return obj


def package_sources() -> list:
    return sorted(STYLES.glob("*/theme.cpp"))


def compile_package(render, src: Path, obj: Path) -> Path:
    """A package's theme.cpp, as a side module object. style_package.h is force-included, so the file
    is an ordinary theme_*.cpp whose last line is CLAWD_PACKAGE_THEME(THEME_X). The .d file next to
    the object lists every header it read (font_problems() looks at it)."""
    flags, includes = compile_setup(render)
    return compile_unit(tool("em++"), ["-std=gnu++17"], src, obj, flags, includes,
                        ["-include", str(PACKAGE_HEADER), "-MD", "-MF", str(obj.with_suffix(".d"))])


def compile_all(render, workdir: Path, extra_entries=(), extra_packages=()):
    """The main module's objects (libraries and firmware), the entry points (wasm_main for the app,
    wasm_main for the website's themes, harness and extra_entries: (name, source) pairs that include the
    sketch), one object per package under styles/ and per extra_packages source. Returns
    (objs, {entry name: obj}, {package source: obj})."""
    _, libs, _ = sources(render)
    flags, includes = compile_setup(render)
    emcc, empp = tool("emcc"), tool("em++")
    units = [(empp, ["-std=gnu++17"], libs[0], workdir / "Adafruit_GFX.o"),
             (empp, ["-std=gnu++17"], libs[1], workdir / "U8g2_for_Adafruit_GFX.o"),
             (emcc, [], libs[2], workdir / "u8g2_fonts.o"),
             *[(empp, ["-std=gnu++17"], p, workdir / (p.stem + ".o")) for p in sorted(FIRMWARE.glob("*.cpp"))]]
    # The entry points include the sketch (FIRMWARE is in includes); package_harness.cpp includes harness.cpp
    entry_units = [("wasm_main", HERE / "wasm_main.cpp", ()),
                   ("wasm_main_site", HERE / "wasm_main.cpp", ("-DCLAWD_SITE",)),
                   ("harness", PREVIEW / "harness.cpp", ()), *[(name, src, ()) for name, src in extra_entries]]
    packages = [*package_sources(), *extra_packages]
    with ThreadPoolExecutor() as pool:
        objs = [pool.submit(compile_unit, c, std, src, obj, flags, includes) for c, std, src, obj in units]
        entries = {name: pool.submit(compile_unit, empp, ["-std=gnu++17"], src, workdir / f"{name}.o", flags,
                                     [*includes, PREVIEW], extra) for name, src, extra in entry_units}
        pkgs = {src: pool.submit(compile_package, render, src, workdir / f"style-{src.parent.name}.o") for src in packages}
        return ([o.result() for o in objs], {k: v.result() for k, v in entries.items()},
                {k: v.result() for k, v in pkgs.items()})


# ── The style interface ─────────────────────────────────────────

def symbols(obj: Path, undefined: bool) -> set:
    flag = "--undefined-only" if undefined else "--defined-only"
    done = subprocess.run([tool("emnm"), flag, "--format=just-symbols", str(obj)], capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"emnm failed: {obj}\n{done.stderr}")
    return {line.strip() for line in done.stdout.splitlines() if line.strip()}


def theme_objects(objs) -> list:
    """The built-in themes among the main module's objects."""
    return [o for o in objs if o.name.startswith("theme_")]


def used_symbols(obj: Path) -> set:
    """What a theme object needs from the main module."""
    return symbols(obj, True) - LOADER_SYMBOLS


def main_fonts(objs, entries) -> set:
    """The fonts the main module itself draws with: the only ones a package may use (labelFont's
    wqy12 gb2312b today). The font library defines every font, so look at who refers to one."""
    users = [*theme_objects(objs), entries["wasm_main"]]
    return {s for o in users for s in symbols(o, True) if s.startswith(FONT_PREFIX)}


def font_problems(obj: Path, allowed: set) -> list:
    """Fonts a package object uses that the main module lacks: another U8g2 font, or an Adafruit GFX
    font (those headers define the font in whoever includes them)."""
    problems = [f"字体 {s} 主模块里没有（只能用 {', '.join(sorted(allowed)) or '无'}）"
                for s in sorted(symbols(obj, True)) if s.startswith(FONT_PREFIX) and s not in allowed]
    deps = obj.with_suffix(".d")
    if deps.exists():
        for header in sorted(set(re.findall(r"\S*/Fonts/\S+\.h", deps.read_text()))):
            problems.append(f"Adafruit GFX 字体 {Path(header).name} 主模块里没有：第一版只能用主模块已有的字体")
    return problems


def read_api() -> tuple:
    """(api version, symbols) of tools/style-api.txt; (None, []) when there is none yet."""
    if not STYLE_API.exists():
        return None, []
    lines = STYLE_API.read_text().splitlines()
    match = re.fullmatch(r"api ([1-9][0-9]*)", lines[0] if lines else "")
    if not match:
        sys.exit(f"{STYLE_API}: 第一行必须是 api <N>")
    return int(match.group(1)), [l.strip() for l in lines[1:] if l.strip()]


def update_api(objs, entries, packages) -> list:
    """The union of what the built-in themes and the packages use, merged into style-api.txt.
    Symbols are only ever added: an installed package of an older api still needs the old ones."""
    allowed = main_fonts(objs, entries)
    problems = [f"{src.relative_to(APP)}: {p}" for src, obj in packages.items() for p in font_problems(obj, allowed)]
    if problems:
        sys.exit("\n".join(problems))
    used = set().union(*[used_symbols(o) for o in [*theme_objects(objs), *packages.values()]])
    api, old = read_api()
    added = sorted(used - set(old))
    if api is None:
        api = 1
    elif not added:
        return old
    merged = sorted(set(old) | used)
    STYLE_API.write_text(f"api {api}\n" + "".join(f"{s}\n" for s in merged))
    if old:
        print(f"注意：样式接口多了 {len(added)} 个符号，已加进 tools/style-api.txt：{', '.join(added)}\n"
              f"  旧版 app 的主模块没有它们。把 style-api.txt 第一行从 api {api} 改成 api {api + 1}，再跑一次 build.py")
    else:
        print(f"wrote tools/style-api.txt: api {api}, {len(merged)} symbols")
    return merged


def main_module_flags(api_symbols, exports) -> list:
    """-O2, not -Os: at -Os binaryen drops the __stack_pointer export (the JS doesn't use it), and a
    side module then fails with "imported mutable global must be a WebAssembly.Global object"."""
    return ["-O2", "-sMAIN_MODULE=2", f"-sEXPORTED_FUNCTIONS={','.join([*exports, *('_' + s for s in api_symbols)])}"]


def site_objects(objs) -> list:
    """The main module's objects with the website's themes only (THEME_TABLE_SITE)."""
    keep = {f"theme_{key}.o" for key in site_keys()}
    return [o for o in objs if not o.name.startswith("theme_") or o.name in keep]


def link_web(objs, entry, api_symbols, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [tool("em++"), *main_module_flags(api_symbols, EXPORTS), *map(str, objs), str(entry), "-o", str(out),
           "-sSINGLE_FILE=1", "-sMODULARIZE=1", "-sEXPORT_ES6=1", "-sENVIRONMENT=web",
           "-sFILESYSTEM=0", "-sALLOW_MEMORY_GROWTH=1", "-sINITIAL_MEMORY=4mb", "-sSTACK_SIZE=256kb",
           f"-sEXPORTED_RUNTIME_METHODS={','.join(RUNTIME)}"]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"link failed ({out.relative_to(APP)}):\n{done.stderr}")


def link_node(objs, entry, out: Path, api_symbols) -> Path:
    """The same main module for node, with a harness as its entry: it runs scenes like
    tools/preview/harness.cpp and, through dlopen, can load packages (tools/package.py)."""
    cmd = [tool("em++"), *main_module_flags(api_symbols, ["_main"]), *map(str, objs), str(entry), "-o", str(out),
           "-sNODERAWFS=1", "-sENVIRONMENT=node", "-sALLOW_MEMORY_GROWTH=1", "-sEXIT_RUNTIME=1",
           "-sSTACK_SIZE=256kb"]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"link failed (node harness):\n{done.stderr}")
    runner = out.with_suffix(".sh")   # render.py runs the harness as one executable
    runner.write_text(f'#!/bin/sh\nexec node "{out}" "$@"\n')
    runner.chmod(0o755)
    return runner


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--verify", action="store_true", help="compare a node build with baseline.txt")
    ap.add_argument("--check", action="store_true", help="only check clawd.stamp")
    args = ap.parse_args()
    render = load_render()
    if args.check:
        sys.exit(0 if check(render) else 1)

    version = subprocess.run([tool("emcc"), "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    with tempfile.TemporaryDirectory(prefix="clawd-wasm-") as tmp:
        work = Path(tmp)
        objs, entries, packages = compile_all(render, work)
        api_symbols = update_api(objs, entries, packages)
        link_web(objs, entries["wasm_main"], api_symbols, OUT)
        link_web(site_objects(objs), entries["wasm_main_site"], api_symbols, SITE_OUT)
        copy_thumbnails()
        stamp = f"# {version}\n" + stamp_text(render)
        STAMP.write_text(stamp)
        SITE_STAMP.write_text(stamp)
        api, _ = read_api()
        print(f"wrote web/clawd.js: {OUT.stat().st_size / 1024:.1f} KB, every theme (style api {api}, "
              f"{len(api_symbols)} symbols, {len(packages)} packages under styles/), web/previews/: every theme")
        print(f"wrote site/clawd.js: {SITE_OUT.stat().st_size / 1024:.1f} KB, the website's themes; "
              f"site/previews/: {len(site_keys())} themes")
        if args.verify:
            runner = link_node(objs, entries["harness"], work / "harness.js", api_symbols)
            current = render.record_all(runner)
            changed = render.compare(render.read_baseline(render.BASELINE), current)
            sys.exit(1 if changed else 0)


if __name__ == "__main__":
    main()
