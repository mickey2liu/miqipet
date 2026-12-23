#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Builds the firmware (firmware/miqipet/) as WebAssembly for the desktop app: web/clawd.js, plus the
style thumbnails (firmware/previews/).

    build.py            build, copy the thumbnails, write web/clawd.stamp
                        (needs Emscripten: brew install emscripten)
    build.py --verify   also run the same objects as a node harness over every scene and compare with
                        tools/preview/baseline.txt: 0 frames may differ
    build.py --check    only say whether the stamp and thumbnails match the sources (no Emscripten needed)
    build.py --site     also build site/ (with --check: also check it), see below

The app carries every theme of the firmware: web/clawd.js links them all and web/previews/ has all
their thumbnails.

The sources are firmware/miqipet/ and the preview tool tools/preview/. The output under web/ is
committed, so users never need Emscripten. clawd.stamp records what it was built from: after the
firmware's drawing changes, run this again.

--site writes a second module with the themes of theme.h's THEME_TABLE_SITE only, and their
thumbnails, to site/: a smaller build for pages that show those themes. site/ is not committed.
"""
import argparse
import hashlib
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent
ROOT = APP
PREVIEW = ROOT / "tools" / "preview"
FIRMWARE = ROOT / "firmware" / "miqipet"
THUMBS = ROOT / "firmware" / "previews"
OUT = APP / "web" / "clawd.js"
STAMP = OUT.with_name("clawd.stamp")
THUMBS_OUT = APP / "web" / "previews"
SITE_OUT = APP / "site" / "clawd.js"           # --site: the themes of THEME_TABLE_SITE
SITE_STAMP = SITE_OUT.with_name("clawd.stamp")
SITE_THUMBS = APP / "site" / "previews"
EXPORTS = ["_clawd_begin", "_clawd_feed", "_clawd_step", "_clawd_frame", "_clawd_alert", "_clawd_theme",
           "_clawd_gaze", "_clawd_hit"]
RUNTIME = ["ccall", "HEAPU16"]


def load_render():
    spec = importlib.util.spec_from_file_location("render", PREVIEW / "render.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def thumbnails() -> list:
    """The style list and its thumbnails: the manifest and each theme's squad sheet."""
    return [THUMBS / "manifest.json", *sorted(THUMBS.glob("theme-*/squad.png"))]


def site_theme_names() -> list:
    """The THEME_X names in theme.h's THEME_TABLE_SITE."""
    text = (FIRMWARE / "theme.h").read_text(encoding="utf-8")
    match = re.search(r"#define THEME_TABLE_SITE\(X\)((?:[^\n]*\\\n)*[^\n]*)", text)
    if not match:
        sys.exit("firmware/miqipet/theme.h has no THEME_TABLE_SITE")
    return re.findall(r"X\((THEME_[A-Z0-9_]+)\)", match.group(1))


def site_keys() -> set:
    """Their keys: theme_<key>.cpp defines THEME_<KEY>."""
    return {name[len("THEME_"):].lower() for name in site_theme_names()}


def thumbnail_outputs(site: bool) -> dict:
    """{output file: bytes}. web/previews/ (the settings window's and the menu's style list) is
    firmware/previews/'s manifest and squad sheets, every theme; with site, site/previews/ is the
    same for the themes of THEME_TABLE_SITE only."""
    out = {THUMBS_OUT / src.relative_to(THUMBS): src.read_bytes() for src in thumbnails()}
    if site:
        manifest = json.loads((THUMBS / "manifest.json").read_text(encoding="utf-8"))
        chosen = dict(manifest, themes=[t for t in manifest["themes"] if t["key"] in site_keys()])
        out[SITE_THUMBS / "manifest.json"] = (json.dumps(chosen, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        for t in chosen["themes"]:
            sheet = THUMBS / f"theme-{t['id']}" / "squad.png"
            out[SITE_THUMBS / sheet.relative_to(THUMBS)] = sheet.read_bytes()
    return out


def thumbnail_folders(site: bool) -> tuple:
    return (THUMBS_OUT, SITE_THUMBS) if site else (THUMBS_OUT,)


def copy_thumbnails(site: bool) -> None:
    for folder in thumbnail_folders(site):
        if folder.exists():
            shutil.rmtree(folder)
    for dst, data in thumbnail_outputs(site).items():
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)


def sources(render):
    """Everything the output depends on, in a stable order."""
    lib = render.find_libraries()
    libs = [lib / render.LIB_NAMES[0] / "Adafruit_GFX.cpp", lib / render.LIB_NAMES[1] / "src" / "U8g2_for_Adafruit_GFX.cpp",
            lib / render.LIB_NAMES[1] / "src" / "u8g2_fonts.c"]
    own = [HERE / "wasm_main.cpp", Path(__file__), PREVIEW / "render.py", *sorted((PREVIEW / "shim").rglob("*.h")),
           *sorted(FIRMWARE.glob("*.ino")), *sorted(FIRMWARE.glob("*.h")), *sorted(FIRMWARE.glob("*.cpp")),
           *thumbnails()]
    return lib, libs, own


def stamp_text(render) -> str:
    """The sketch and our own files by content (render.py for its compiler flags); the libraries
    by their path, which carries no version: Arduino's library folder is the same for every
    version, so name the files' hashes, and one hash per library over all its headers."""
    lib, libs, own = sources(render)
    lines = []
    for path in [*own, *libs]:
        if path.is_relative_to(APP):
            rel = path.relative_to(APP).as_posix()
        else:
            rel = path.name
        lines.append(f"{hashlib.sha1(path.read_bytes()).hexdigest()}  {rel}")
    for name in render.LIB_NAMES:
        digest = hashlib.sha1()
        for header in sorted(p for p in (lib / name).rglob("*") if p.suffix in (".h", ".hpp") and p.is_file()):
            digest.update(header.relative_to(lib / name).as_posix().encode() + b"\0" + header.read_bytes())
        lines.append(f"{digest.hexdigest()}  {name}/**/*.h")
    return "\n".join(lines) + "\n"


def check(render, site: bool) -> bool:
    expected = stamp_text(render).splitlines()
    outputs = [(OUT, STAMP), (SITE_OUT, SITE_STAMP)] if site else [(OUT, STAMP)]
    for out, stamp in outputs:
        rel = out.relative_to(APP).as_posix()
        if not out.exists() or not stamp.exists():
            print(f"missing: {rel}; run uv run tools/build.py" + (" --site" if out == SITE_OUT else ""))
            return False
        if [l for l in stamp.read_text().splitlines() if not l.startswith("#")] != expected:
            print(f"{rel} is out of date with {ROOT}: run uv run tools/build.py" + (" --site" if out == SITE_OUT else ""))
            return False
    wanted = thumbnail_outputs(site)
    present = {p for folder in thumbnail_folders(site) if folder.exists() for p in folder.rglob("*") if p.is_file()}
    stale = sorted(p.relative_to(APP).as_posix() for p in set(wanted) | present
                   if p not in wanted or not p.is_file() or p.read_bytes() != wanted[p])
    if stale:
        print("the copied thumbnails differ from firmware/previews/: run uv run tools/build.py (" + ", ".join(stale) + ")")
        return False
    print("ok: " + " and ".join(out.relative_to(APP).as_posix() for out, _ in outputs) + f" and the thumbnails match {ROOT}")
    return True


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        sys.exit(f"{name} not found: brew install emscripten (macOS) or see emscripten.org")
    return found


def compile_setup(render):
    """(flags, include dirs) of every unit."""
    lib = render.find_libraries()
    gfx, u8g2, ajson = lib / render.LIB_NAMES[0], lib / render.LIB_NAMES[1] / "src", lib / render.LIB_NAMES[2] / "src"
    includes = [PREVIEW / "shim", gfx, u8g2, ajson, FIRMWARE]
    flags = [f for f in render.HOST_FLAGS if f != "-O1"] + ["-Os", "-fdata-sections", "-ffunction-sections"]
    return flags, includes


def compile_unit(compiler, std, src: Path, obj: Path, flags, includes, extra=()) -> Path:
    cmd = [compiler, *std, *flags, *extra, *[f"-I{i}" for i in includes], "-c", str(src), "-o", str(obj)]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"compile failed: {src}\n{done.stderr}")
    return obj


def compile_all(render, workdir: Path):
    """The module's objects (libraries and firmware) and the entry points, which include the sketch
    (FIRMWARE is in includes): wasm_main for the app, wasm_main_site for --site, harness for --verify.
    Returns (objs, {entry name: obj})."""
    _, libs, _ = sources(render)
    flags, includes = compile_setup(render)
    emcc, empp = tool("emcc"), tool("em++")
    units = [(empp, ["-std=gnu++17"], libs[0], workdir / "Adafruit_GFX.o"),
             (empp, ["-std=gnu++17"], libs[1], workdir / "U8g2_for_Adafruit_GFX.o"),
             (emcc, [], libs[2], workdir / "u8g2_fonts.o"),
             *[(empp, ["-std=gnu++17"], p, workdir / (p.stem + ".o")) for p in sorted(FIRMWARE.glob("*.cpp"))]]
    entry_units = [("wasm_main", HERE / "wasm_main.cpp", ()),
                   ("wasm_main_site", HERE / "wasm_main.cpp", ("-DCLAWD_SITE",)),
                   ("harness", PREVIEW / "harness.cpp", ())]
    with ThreadPoolExecutor() as pool:
        objs = [pool.submit(compile_unit, c, std, src, obj, flags, includes) for c, std, src, obj in units]
        entries = {name: pool.submit(compile_unit, empp, ["-std=gnu++17"], src, workdir / f"{name}.o", flags,
                                     [*includes, PREVIEW], extra) for name, src, extra in entry_units}
        return [o.result() for o in objs], {k: v.result() for k, v in entries.items()}


def site_objects(objs) -> list:
    """The module's objects with the themes of THEME_TABLE_SITE only."""
    keep = {f"theme_{key}.o" for key in site_keys()}
    return [o for o in objs if not o.name.startswith("theme_") or o.name in keep]


def link_web(objs, entry, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = [tool("em++"), "-Os", f"-sEXPORTED_FUNCTIONS={','.join(EXPORTS)}", *map(str, objs), str(entry), "-o", str(out),
           "-sSINGLE_FILE=1", "-sMODULARIZE=1", "-sEXPORT_ES6=1", "-sENVIRONMENT=web",
           "-sFILESYSTEM=0", "-sALLOW_MEMORY_GROWTH=1", "-sINITIAL_MEMORY=4mb", "-sSTACK_SIZE=256kb",
           f"-sEXPORTED_RUNTIME_METHODS={','.join(RUNTIME)}"]
    done = subprocess.run(cmd, capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"link failed ({out.relative_to(APP)}):\n{done.stderr}")


def link_node(objs, entry, out: Path) -> Path:
    """The same objects for node, with a harness as their entry: it runs scenes like
    tools/preview/harness.cpp."""
    cmd = [tool("em++"), "-Os", "-sEXPORTED_FUNCTIONS=_main", *map(str, objs), str(entry), "-o", str(out),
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
    ap.add_argument("--site", action="store_true", help="also build (or check) site/: the themes of THEME_TABLE_SITE")
    args = ap.parse_args()
    render = load_render()
    if args.check:
        sys.exit(0 if check(render, args.site) else 1)

    version = subprocess.run([tool("emcc"), "--version"], capture_output=True, text=True).stdout.splitlines()[0]
    with tempfile.TemporaryDirectory(prefix="clawd-wasm-") as tmp:
        work = Path(tmp)
        objs, entries = compile_all(render, work)
        link_web(objs, entries["wasm_main"], OUT)
        if args.site:
            link_web(site_objects(objs), entries["wasm_main_site"], SITE_OUT)
        copy_thumbnails(args.site)
        stamp = f"# {version}\n" + stamp_text(render)
        STAMP.write_text(stamp)
        print(f"wrote web/clawd.js: {OUT.stat().st_size / 1024:.1f} KB, every theme; web/previews/: every theme")
        if args.site:
            SITE_STAMP.write_text(stamp)
            print(f"wrote site/clawd.js: {SITE_OUT.stat().st_size / 1024:.1f} KB; site/previews/: {len(site_keys())} themes")
        if args.verify:
            runner = link_node(objs, entries["harness"], work / "harness.js")
            current = render.record_all(runner)
            changed = render.compare(render.read_baseline(render.BASELINE), current)
            sys.exit(1 if changed else 0)


if __name__ == "__main__":
    main()
