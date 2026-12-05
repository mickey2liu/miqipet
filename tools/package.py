#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = ["cryptography>=42"]
# ///
"""Builds a style package for the desktop pet: dist/styles/clawd-style-<key>-<version>.zip, its .sig and
its .key (the content key).

    package.py styles/<key>                  build, check, render the preview, encrypt, zip and sign
    package.py styles/<key> --compare N      also run every scene of the preview tool (tools/preview/) with the
                                             package and with built-in theme N: 0 frames may differ
                                             (for a package that copies a built-in theme)
    package.py ... --signing-key PATH        sign with another key (default key path:
                                             ~/.miqipet/keys/style-signing.pem)

A package's source is the folder styles/<key>/ with style.json: {"version": "1.0.0", "author": "..."}
and either
  - theme.cpp: an ordinary firmware theme_*.cpp whose last line is CLAWD_PACKAGE_THEME(THEME_X)
    (tools/style_package.h), or
  - "builtin": <id> in style.json and no theme.cpp: firmware/miqipet/'s own theme_*.cpp for built-in theme
    <id>, wrapped here, and always compared with that theme (--compare <id>). Refused today: the app
    carries every built-in theme (tools/build.py).

The app of this repository does not load style packages: this tool is for style packages made and
distributed outside it.
key, name and tagline come from the Theme itself, as render.py takes the built-in themes' from the
compiled firmware; Theme.key must equal <key>.

Steps: compile the side module (-sSIDE_MODULE=1, -fPIC); check it needs nothing the main module
does not export (tools/style-api.txt) and no font the main module lacks; run main module + side
module under node to render previews/squad.png (the same vertical sprite sheet as
firmware/previews/theme-*/squad.png); encrypt theme.wasm with a fresh content key; write manifest.json;
zip; sign the zip (format 2, see encrypt_theme() and signed_message() below). Needs Emscripten and node,
and web/clawd.js up to date (uv run tools/build.py) so the main module exports what packages use.

The .key is a secret: it goes with the zip to whatever serves the package and nowhere else, and is
never printed. Every run draws a new key and nonce, so the same source never gives the same zip twice.
"""
import argparse
import base64
import hashlib
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent
FORMAT = 2
SIG_HEADER = "clawd-style-v1"      # the signature's text did not change with format 2
THEME_AAD = "clawd-style-v2\n{key}\n{version}"   # AES-GCM associated data of theme.wasm.enc
PACKAGE_FILES = ("manifest.json", "theme.wasm.enc", "previews/squad.png")
DIST = APP / "dist" / "styles"
PUBLIC_KEY = APP / "assets" / "styles.pub"
# Same rules as the server's package parser, which refuses anything else
KEY_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,31}")
VERSION_RE = re.compile(r"\d+\.\d+\.\d+([-.+][0-9A-Za-z.-]+)?")
NAME_MAX = 8   # Theme.name: at most 8 Chinese characters


def load_build():
    spec = importlib.util.spec_from_file_location("build", HERE / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = load_build()   # firmware/, tools/preview/ and the emcc build steps
import core  # noqa: E402  (build.py put the app folder on sys.path)

DEFAULT_KEY = core.real_home() / ".miqipet" / "keys" / "style-signing.pem"


def fail(message: str):
    sys.exit(f"package.py: {message}")


# ── Sources ──────────────────────────────────────────────────────

def builtin_table() -> list:
    """The THEME_X names of firmware/miqipet/theme.h's THEME_TABLE (THEME_TABLE_SITE and the ones
    after it), in order. theme_<key>.cpp defines THEME_<KEY>."""
    text = (build.FIRMWARE / "theme.h").read_text(encoding="utf-8")
    names = []
    for macro in ("THEME_TABLE_SITE", "THEME_TABLE"):
        match = re.search(rf"#define {macro}\(X\)((?:[^\n]*\\\n)*[^\n]*)", text)
        if not match:
            fail(f"firmware/miqipet/theme.h 里找不到 {macro}")
        names += [n for n in re.findall(r"X\((THEME_[A-Z0-9_]+)\)", match.group(1)) if n not in names]
    return names


def builtin_name(key: str) -> str:
    return "THEME_" + key.upper().replace("-", "_")


def builtin_keys() -> dict:
    """{id: key} of the built-in themes, from firmware/previews/manifest.json."""
    themes = json.loads((build.THUMBS / "manifest.json").read_text(encoding="utf-8"))["themes"]
    return {t["id"]: t["key"] for t in themes}


def read_source(arg: str) -> tuple:
    """(folder, key, style.json as a dict) of styles/<key> (or a file in it)."""
    folder = Path(arg).resolve()
    if folder.is_file():
        folder = folder.parent
    if folder.parent != build.STYLES.resolve():
        fail(f"{arg}: 包的源码要放在 styles/<key>/")
    key = folder.name
    if not KEY_RE.fullmatch(key):
        fail(f"key {key!r}: 只能是小写字母、数字和 -，2–32 个字符，开头不能是 -")
    meta_path = folder / "style.json"
    rel = meta_path.relative_to(APP)
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        fail(f"缺 {rel}：{{\"version\": \"1.0.0\", \"author\": \"…\"}}")
    except json.JSONDecodeError as e:
        fail(f"{rel} 不是合法的 JSON：{e}")
    unknown = set(meta) - {"version", "author", "builtin"}
    if unknown:
        fail(f"{rel}: 不认识的字段 {', '.join(sorted(unknown))}（key、name、tagline 写在 Theme 里）")
    if not isinstance(meta.get("version"), str) or not VERSION_RE.fullmatch(meta["version"]):
        fail(f"{rel}: version 要像 1.0.0")
    if not isinstance(meta.get("author", ""), str):
        fail(f"{rel}: author 要是字符串")
    keys = builtin_keys()
    builtin = meta.get("builtin")
    if builtin is None:
        if not (folder / "theme.cpp").is_file():
            fail(f"缺 {folder.relative_to(APP)}/theme.cpp（或者在 style.json 里写 \"builtin\": <内置样式编号>）")
        if key in keys.values():
            fail(f"key {key!r} 和内置样式重名")
    else:
        if (folder / "theme.cpp").exists():
            fail(f"{rel} 写了 builtin，就不要再有 theme.cpp")
        if not isinstance(builtin, int) or builtin not in keys or builtin_name(keys[builtin]) not in builtin_table():
            fail(f"{rel}: builtin 要是内置样式的编号（{', '.join(map(str, sorted(keys)))}）")
        fail(f"内置样式 {builtin} 编在 app 里（app 带着固件的全部样式），不用打成包")
        if keys[builtin] != key:
            fail(f"内置样式 {builtin} 的 key 是 {keys[builtin]!r}，文件夹要叫 styles/{keys[builtin]}")
    return folder, key, {"version": meta["version"], "author": meta.get("author", ""), "builtin": builtin}


def builtin_wrapper(theme_id: int, key: str, workdir: Path) -> Path:
    """A package source for built-in theme theme_id: the firmware's own theme file plus the entry point.
    It sits in <workdir>/<key>/theme.cpp so its object is named like any package's."""
    name = builtin_name(key)
    theme_file = build.FIRMWARE / f"theme_{name[len('THEME_'):].lower()}.cpp"
    if not theme_file.is_file():
        fail(f"找不到内置样式 {theme_id} 的源码 {theme_file}")
    # theme.h declares every built-in Theme extern, so in a side module THEME_X would be preemptible and
    # reached through a GOT import the main module cannot satisfy. Renamed, the definition has no
    # extern declaration: a const with internal linkage, like a package's own Theme.
    src = workdir / key / "theme.cpp"
    src.parent.mkdir(parents=True)
    src.write_text(f"// tools/package.py: built-in theme {theme_id} as a style package\n"
                   f"#define {name} clawd_package_{name}\n"
                   f'#include "{theme_file.name}"\n'
                   f"CLAWD_PACKAGE_THEME({name})\n", encoding="utf-8")
    return src


# ── Checks ───────────────────────────────────────────────────────

def leb128(data: bytes, pos: int) -> tuple:
    value = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        shift += 7
        if byte < 0x80:
            return value, pos


def wasm_imports(path: Path) -> set:
    """Field names of a wasm module's imports (env.*, GOT.mem.*, GOT.func.*): what the loader must
    find in the main module. emnm lists nothing for a linked side module, so read the import section."""
    data = path.read_bytes()
    if data[:4] != b"\0asm":
        fail(f"{path.name} 不是 wasm")
    pos, names = 8, set()
    while pos < len(data):
        section, pos = data[pos], pos + 1
        size, pos = leb128(data, pos)
        end = pos + size
        if section == 2:
            count, pos = leb128(data, pos)
            for _ in range(count):
                fields = []
                for _ in range(2):
                    n, pos = leb128(data, pos)
                    fields.append(data[pos:pos + n].decode("utf-8"))
                    pos += n
                kind, pos = data[pos], pos + 1
                if kind == 0:                       # function: type index
                    _, pos = leb128(data, pos)
                elif kind in (1, 2):                # table (ref type first) or memory: limits
                    pos += kind == 1
                    flags, pos = data[pos], pos + 1
                    _, pos = leb128(data, pos)
                    if flags & 1:
                        _, pos = leb128(data, pos)
                elif kind == 3:                     # global: value type, mutability
                    pos += 2
                elif kind == 4:                     # tag: attribute, type index
                    _, pos = leb128(data, pos + 1)
                else:
                    fail(f"{path.name}: 不认识的 import 类型 {kind}")
                names.add(fields[1])
        pos = end
    return names


def check_symbols(obj: Path, wasm: Path, api: int, api_symbols: list, allowed_fonts: set) -> None:
    """Entry point there, fonts allowed, and every symbol it needs in the style interface. Both the
    object and the linked side module are read: linking may add needs of its own."""
    rel = obj.name
    if "clawd_package_theme" not in build.symbols(obj, False):
        fail(f"{rel}: 没有入口，theme.cpp 结尾要写 CLAWD_PACKAGE_THEME(THEME_X)")
    problems = build.font_problems(obj, allowed_fonts)
    if problems:
        fail("\n  ".join(["用了主模块没有的字体："] + problems))
    needed = build.used_symbols(obj) | (wasm_imports(wasm) - build.LOADER_SYMBOLS)
    missing = sorted(needed - set(api_symbols))
    if missing:
        fail(f"用了样式接口（tools/style-api.txt，api {api}）里没有的符号：{', '.join(missing)}\n"
             "  先跑 uv run tools/build.py 把它们加进去，并把 api 加一；这个包要等带新主模块的 app 才能用")


def theme_info(runner: Path) -> dict:
    done = subprocess.run([str(runner), "--theme-info"], capture_output=True, text=True)
    if done.returncode:
        fail(f"node 加载侧模块失败：\n{done.stderr}")
    return json.loads(done.stdout)


def check_theme(info: dict, key: str, builtin) -> None:
    if info["key"] != key:
        fail(f"Theme.key 是 {info['key']!r}，要和文件夹名 {key!r} 一样")
    if builtin is not None and info["id"] != builtin:
        fail(f"Theme.id 是 {info['id']}，不是 style.json 写的内置样式 {builtin}")
    if not info["name"].strip() or len(info["name"]) > NAME_MAX:
        fail(f"Theme.name {info['name']!r}: 不能为空，最多 {NAME_MAX} 个字")


# ── Running it ───────────────────────────────────────────────────

def runner_with(harness_js: Path, args: list, out: Path) -> Path:
    """One executable for render.py's helpers, with the theme chosen up front."""
    out.write_text(f'#!/bin/sh\nexec node "{harness_js}" {" ".join(args)} "$@"\n')
    out.chmod(0o755)
    return out


def render_squad(render, runner: Path, info: dict, workdir: Path) -> tuple:
    """(PNG bytes, frames, fps) of the squad preview, on render.py's own timeline. render.py picks the
    theme with a cfg line at 0 ms; the harness has switched to the package before the first frame
    instead, so that line is left out. The frames are recorded after the cfg line's toast would have
    gone, so they are the ones a built-in copy shows in firmware/previews/."""
    pick = render.select_theme
    render.select_theme = lambda _id: [{"t": 0, "record": False}]
    try:
        raw, frames, fps = render.render_preview(runner, info, "squad", workdir)
    finally:
        render.select_theme = pick
    return render.encode_indexed_png(raw, frames), frames, fps


def compare_builtin(render, package: Path, builtin: Path, theme_id: int, png: bytes) -> int:
    """Every scene with the package and with built-in theme theme_id, both switched the same way;
    then the preview against firmware/previews/theme-<id>/squad.png, pixel by pixel."""
    print(f"逐帧比较：包 vs 内置样式 {theme_id}，tools/preview 的全部 {len(render.scene_names())} 个场景")
    changed = render.compare(render.record_all(builtin), render.record_all(package))
    ref = build.THUMBS / f"theme-{theme_id}" / "squad.png"
    if not ref.exists():
        print(f"  没有 {ref}，跳过预览图比较")
    elif render.decode_png_pixels(ref.read_bytes()) != render.decode_png_pixels(png):
        print(f"  previews/squad.png 和 firmware/previews/theme-{theme_id}/squad.png 不一样")
        changed += 1
    else:
        print(f"  previews/squad.png 和 firmware/previews/theme-{theme_id}/squad.png 逐像素一样")
    return changed


# ── Package ──────────────────────────────────────────────────────

def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def zip_bytes(files: dict) -> bytes:
    """Fixed times and order (the encrypted theme still differs on every run)."""
    out = Path(tempfile.mkstemp(suffix=".zip")[1])
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
            for name, data in files.items():
                info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o644 << 16
                z.writestr(info, data)
        return out.read_bytes()
    finally:
        out.unlink()


def signed_message(key: str, version: str, api: int, digest: str, size: int) -> bytes:
    """What the signature covers: UTF-8, lines joined by \\n, no newline at the end."""
    return "\n".join([SIG_HEADER, key, version, str(api), digest, str(size)]).encode("utf-8")


def encrypt_theme(theme_wasm: bytes, key: str, version: str) -> tuple:
    """(content key, theme.wasm.enc): a fresh 32-byte key; 12-byte nonce + AES-256-GCM ciphertext + tag."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    content_key, nonce = os.urandom(32), os.urandom(12)
    aad = THEME_AAD.format(key=key, version=version).encode("utf-8")
    return content_key, nonce + AESGCM(content_key).encrypt(nonce, theme_wasm, aad)


def check_written(zip_path: Path, key_path: Path, key: str, version: str, theme_wasm: bytes) -> None:
    """Read back what was written: the zip's files, and the .key opens theme.wasm.enc to theme.wasm."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    with zipfile.ZipFile(io.BytesIO(zip_path.read_bytes())) as z:
        if tuple(z.namelist()) != PACKAGE_FILES:
            fail(f"写出的 zip 里的文件不对：{z.namelist()}")
        enc = z.read("theme.wasm.enc")
    content_key = base64.b64decode(key_path.read_text().strip())
    aad = THEME_AAD.format(key=key, version=version).encode("utf-8")
    if AESGCM(content_key).decrypt(enc[:12], enc[12:], aad) != theme_wasm:
        fail("写出的包用 .key 解不回原来的 theme.wasm")


def write_secret(path: Path, text: str) -> None:
    """Only the owner may read it (600), also when it replaces an older file."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    path.chmod(0o600)


def sign(message: bytes, key_path: Path) -> str:
    """Standard base64 of the Ed25519 signature. The private key is read here and nowhere else."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    if not key_path.exists():
        fail(f"没有签名私钥 {key_path}（PKCS8 PEM，Ed25519）")
    private = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    if not isinstance(private, Ed25519PrivateKey):
        fail(f"{key_path} 不是 Ed25519 私钥")
    signature = private.sign(message)
    public = serialization.load_pem_public_key(PUBLIC_KEY.read_bytes())
    try:
        public.verify(signature, message)
    except InvalidSignature:
        if key_path == DEFAULT_KEY:
            fail(f"{key_path} 和 assets/styles.pub 不是一对")
        print(f"注意：{key_path} 不是 assets/styles.pub 的私钥，app 和服务器都不认这个签名")
    return base64.b64encode(signature).decode("ascii")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", help="styles/<key>")
    ap.add_argument("--compare", type=int, metavar="ID", help="must draw exactly what built-in theme ID draws")
    ap.add_argument("--signing-key", type=Path, default=DEFAULT_KEY, help="Ed25519 private key, PKCS8 PEM")
    args = ap.parse_args()
    folder, key, meta = read_source(args.source)
    builtin = meta["builtin"]
    if builtin is not None:
        if args.compare is not None and args.compare != builtin:
            fail(f"内置样式 {builtin} 的包只能和内置样式 {builtin} 比")
        args.compare = builtin
    render = build.load_render()
    if not build.check(render):
        fail("web/clawd.js 不是最新的：先跑 uv run tools/build.py --verify，包要和 app 的主模块对得上")
    api, api_symbols = build.read_api()

    with tempfile.TemporaryDirectory(prefix="clawd-style-") as tmp:
        work = Path(tmp)
        src = builtin_wrapper(builtin, key, work) if builtin is not None else folder / "theme.cpp"
        objs, entries, packages = build.compile_all(render, work, [("package_harness", HERE / "package_harness.cpp")],
                                                    [src] if builtin is not None else [])
        obj = packages[src]
        wasm = work / "theme.wasm"
        done = subprocess.run([build.tool("em++"), "-Os", "-sSIDE_MODULE=1", str(obj), "-o", str(wasm)],
                              capture_output=True, text=True)
        if done.returncode:
            fail(f"侧模块链接失败：\n{done.stderr}")
        check_symbols(obj, wasm, api, api_symbols, build.main_fonts(objs, entries))

        harness_js = work / "package_harness.js"
        build.link_node(objs, entries["package_harness"], harness_js, api_symbols)
        package_run = runner_with(harness_js, ["--package", f'"{wasm}"'], work / "package.sh")
        info = theme_info(package_run)
        check_theme(info, key, builtin)
        png, frames, fps = render_squad(render, package_run, info, work)
        if len(png) > render.MAX_SHEET_BYTES:
            fail(f"previews/squad.png {len(png) / 1024:.1f} KB，超过 {render.MAX_SHEET_BYTES // 1024} KB："
                 "缩短循环、降低 fps 或少用颜色")
        if args.compare is not None:
            builtin_run = runner_with(harness_js, ["--use", str(args.compare)], work / "builtin.sh")
            if compare_builtin(render, package_run, builtin_run, args.compare, png):
                fail(f"和内置样式 {args.compare} 画得不一样")
        theme_wasm = wasm.read_bytes()

    version = meta["version"]
    content_key, theme_enc = encrypt_theme(theme_wasm, key, version)
    manifest = {"format": FORMAT, "key": key, "name": info["name"], "tagline": info["tagline"],
                "version": version, "api": api, "author": meta["author"],
                "files": {"theme.wasm.enc": sha256(theme_enc), "previews/squad.png": sha256(png)},
                "theme": {"sha256": sha256(theme_wasm), "size": len(theme_wasm)}}
    blob = zip_bytes({"manifest.json": (json.dumps(manifest, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
                      "theme.wasm.enc": theme_enc, "previews/squad.png": png})
    stem = f"clawd-style-{key}-{version}"
    DIST.mkdir(parents=True, exist_ok=True)
    zip_path, sig_path, key_path = DIST / f"{stem}.zip", DIST / f"{stem}.sig", DIST / f"{stem}.key"
    signature = sign(signed_message(key, version, api, sha256(blob), len(blob)), args.signing_key)
    zip_path.write_bytes(blob)
    sig_path.write_text(signature + "\n")
    write_secret(key_path, base64.b64encode(content_key).decode("ascii") + "\n")
    check_written(zip_path, key_path, key, version, theme_wasm)
    print(f"{key} {version}（{info['name']}）：api {api}，theme.wasm {len(theme_wasm) / 1024:.1f} KB（已加密），"
          f"previews/squad.png {len(png) / 1024:.1f} KB（{frames} 帧，{fps} fps）")
    print(f"  {zip_path.relative_to(APP)}: {len(blob)} 字节，sha256 {sha256(blob)}")
    print(f"  {sig_path.relative_to(APP)}")
    print(f"  {key_path.relative_to(APP)}（内容密钥，机密：只传给服务器，不进 git）")


if __name__ == "__main__":
    main()
