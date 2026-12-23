"""In-app update of the frozen MiqiPet.app: ask the server for the latest version, download
the zip tools/release.sh made, verify it, swap the bundle and relaunch. Standard library only, plus
server.py's HTTP helper. No credentials are sent, so the app is offered stable builds.

    GET <server>/api/v1/app/latest?os=mac&arch=arm64
      -> {version|null, channel, notes, url, assets:[{os, arch, kind, url, sha256, size}], asset, published_at}

Rules, in order (a failure at any step leaves the running app alone and shows up as state "error"):

  1. version: compare_versions() is the same semver order as the server's
     (numeric major.minor.patch, a prerelease sorts below the release, numeric identifiers compare
     numerically and below alphanumeric ones); only a strictly newer version counts.
  2. release signature, before anything big is downloaded: <asset url>.sig (base64 of a 64-byte
     Ed25519 signature, at most MAX_SIG_BYTES) must verify with assets/release.pub over
     release_message(): "miqipet-release-v1\n<version>\n<os>\n<arch>\n<kind>\n<file name>\n<sha256>\n<size>\n"
     with this app's OS / ARCH and the version / sha256 / size the server announced. Only the offline
     release key (the maintainer's release tooling signs) makes one, so a hacked
     server or bucket cannot push code, nor relabel an old signed build as a newer version. No .sig,
     a bad one, or one for other fields: state "error", nothing is downloaded. A checkout may swap the
     key with MIQIPET_RELEASE_PUBKEY (PEM text or a PEM file, for throwaway test keys); the frozen app
     ignores it.
  2b. download: streamed with urllib to <config dir>/updates/<version>/<file>.part, at most
     asset.size + SLACK bytes; then size and sha256 must match the asset (and so the signature) exactly.
  3. unzip: `ditto -x -k` into <config dir>/updates/<version>/staged/, which must then hold
     MiqiPet.app with CFBundleIdentifier dev.miqi.pet and CFBundleShortVersionString == version.
  4. signature: `codesign --verify --deep --strict` must pass. When the running app itself carries a
     Developer ID (codesign -dv says TeamIdentifier=...), the new app must carry the same TeamIdentifier
     and pass `spctl -a -t exec` (notarized). An ad-hoc running app (no team)
     only gets rule 2 + the integrity check: there is no identity to pin to.
  5. apply: a /bin/sh script in <config dir>/updates/run/ (mode 700, not the shared temp dir) waits for this PID to exit, stops the daemon the old
     bundle started (`<bundle>/Contents/MacOS/MiqiPet --daemon`, so the new app starts one from the
     new code), moves the running bundle to <bundle>.old, moves the staged one in (mv on the same
     volume, ditto otherwise), strips com.apple.quarantine, moves .old to the trash, `open -a <bundle>
     --args --background`. The app quits right after spawning it (detached, its own session). Every
     failure puts the old bundle back, writes the reason to <config dir>/updates/apply.failed and
     reopens the (old) app; the next Updater() picks the marker up and starts in state "error".

Only the *zip* asset for this OS / arch is installable (pick_asset); a release with only a dmg gets the
download page (`url`).

Windows (tools/release_win.py's MiqiPet-<ver>-win-x86_64.zip, the onedir folder MiqiPet/ with
MiqiPet.exe and _internal/): rules 1 and 2 are the same; 3 unzips with zipfile and wants
MiqiPet/MiqiPet.exe with _internal/VERSION == version; 4 is only that (no code signature yet: the
Windows build is unsigned, so rule 2's release signature is what stops a forged zip); 5 is a
PowerShell script (APPLY_SCRIPT_WIN) doing the same dance with Move-Item, retried while the old files
are still locked, and Start-Process MiqiPet.exe --background. A leftover <folder>.old is removed at
the next start (drop_old_install). Folders of versions already installed (<= APP_VERSION) are dropped from
<config dir>/updates/ when the Updater is created.

Only a frozen app (core.FROZEN) checks on a schedule (about 20 s after launch, then every 6 h);
a checkout never auto-updates and cannot apply (there is no bundle), but a manual check / download
works for testing, and MIQIPET_UPDATE_CHECK=1 turns the schedule on in a checkout too. The 自动检查更新
switch on the settings page (preference update_auto) turns the scheduled check off: the server is then
only asked when the user clicks 检查更新. Nothing is downloaded without the user asking (menu or
settings page).

State machine, read by the menu and the settings page through status():
    idle -> checking -> available(version) -> downloading(pct) -> ready -> (apply, app exits)
    checking -> idle (up to date); any step -> error(msg)
"""

from __future__ import annotations

import hashlib
import http.client
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import core
import server
from i18n import tr

BUNDLE_ID = "dev.miqi.pet"               # MiqiPet.spec's CFBundleIdentifier
WINDOWS = sys.platform == "win32"
LINUX = sys.platform.startswith("linux")
FOLDER = WINDOWS or LINUX                 # the install is the onedir folder MiqiPet/ (exe + _internal/), not a .app
APP_NAME = "MiqiPet" if FOLDER else "MiqiPet.app"   # the onedir folder / the bundle inside the zip
EXE_NAME = "MiqiPet.exe" if WINDOWS else "MiqiPet"
if WINDOWS:
    OS, ARCH = "windows", "x86_64"        # tools/release_win.py (GitHub Actions, windows-latest)
elif LINUX:                               # tools/release_linux.py (GitHub Actions, ubuntu)
    import platform as _platform
    OS, ARCH = "linux", {"aarch64": "arm64", "arm64": "arm64"}.get(_platform.machine(), "x86_64")
else:
    OS, ARCH = "mac", "arm64"             # tools/release.sh
LATEST_PATH = f"/api/v1/app/latest?os={OS}&arch={ARCH}"
FIRST_CHECK_S = 20
CHECK_EVERY_S = 6 * 3600
SLACK = 64 * 1024                         # bytes past the announced size before the download is abandoned
DOWNLOAD_TIMEOUT_S = 60                   # per read, not for the whole file
MAX_NOTES = 4000
PROGRESS_STEP = 2                         # the UI is told every this many percent
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RELEASE_PUBKEY = core.BASE / "assets" / "release.pub"   # the public half of the offline release-signing key
SIG_HEADER = "miqipet-release-v1"                       # the release tooling signs the same message: keep in step
MAX_SIG_BYTES = 1024                                    # a .sig is 88 base64 characters and a newline


class UpdateError(Exception):
    """Shown to the user as is (Chinese), logged by the app."""


# ── versions ─────────────────────────────────────────────────────

def parse_version(text: str):
    """(nums, prerelease identifiers) or None when it is not a semver string."""
    m = SEMVER_RE.match(str(text).strip())
    if not m:
        return None
    return [int(m.group(1)), int(m.group(2)), int(m.group(3))], (m.group(4).split(".") if m.group(4) else [])


def compare_versions(a: str, b: str) -> int:
    """Negative when a < b, positive when a > b, 0 when equal: the server's compareVersions(). Build
    metadata (+...) is ignored; an invalid version sorts below every valid one, two invalid ones
    compare as strings."""
    pa, pb = parse_version(a), parse_version(b)
    if pa is None and pb is None:
        return (a > b) - (a < b)
    if pa is None:
        return -1
    if pb is None:
        return 1
    for x, y in zip(pa[0], pb[0]):
        if x != y:
            return -1 if x < y else 1
    pre_a, pre_b = pa[1], pb[1]
    if not pre_a and not pre_b:
        return 0
    if not pre_a:
        return 1
    if not pre_b:
        return -1
    for i in range(max(len(pre_a), len(pre_b))):
        if i >= len(pre_a):
            return -1
        if i >= len(pre_b):
            return 1
        x, y = pre_a[i], pre_b[i]
        if x == y:
            continue
        xn, yn = x.isdigit(), y.isdigit()
        if xn and yn:
            return -1 if int(x) < int(y) else 1
        if xn:
            return -1
        if yn:
            return 1
        return -1 if x < y else 1
    return 0


def is_newer(candidate: str, current: str = server.APP_VERSION) -> bool:
    return parse_version(candidate) is not None and compare_versions(candidate, current) > 0


# ── where things are ─────────────────────────────────────────────

def updates_dir() -> Path:
    """Next to config.json, so MIQIPET_CONFIG moves it too."""
    return core.config_path().parent / "updates"


def running_bundle() -> Path | None:
    """What gets replaced: the .app this process runs from (sys.executable is
    <bundle>/Contents/MacOS/MiqiPet), or on Windows the onedir folder holding MiqiPet.exe and
    _internal/. None in a checkout or anything that is not one of those."""
    if not core.FROZEN:
        return None
    exe = Path(sys.executable).resolve()
    if FOLDER:
        folder = exe.parent
        return folder if exe.name.lower() == EXE_NAME.lower() and (folder / "_internal").is_dir() else None
    for parent in exe.parents:
        if parent.suffix == ".app" and (parent / "Contents" / "MacOS").is_dir():
            return parent
    return None


def is_install(folder: Path) -> bool:
    """A staged or installed copy: the bundle's Contents/MacOS, or the Windows / Linux folder's executable."""
    if FOLDER:
        return (folder / EXE_NAME).is_file() and (folder / "_internal").is_dir()
    return (folder / "Contents" / "MacOS").is_dir()


def _codesign_info(app: Path) -> str:
    try:
        proc = subprocess.run(["codesign", "-dv", "--verbose=2", str(app)], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stderr + proc.stdout   # codesign prints the description on stderr


def team_id(app: Path | None) -> str | None:
    """The TeamIdentifier of a signed bundle; None for ad-hoc / unsigned / not a bundle."""
    if app is None:
        return None
    m = re.search(r"^TeamIdentifier=(\S+)$", _codesign_info(app), re.M)
    if not m or m.group(1) == "not" or m.group(1).lower() == "not set":
        return None
    return m.group(1)


def bundle_info(app: Path) -> dict:
    try:
        with open(app / "Contents" / "Info.plist", "rb") as fh:
            info = plistlib.load(fh)
    except (OSError, ValueError, plistlib.InvalidFileException) as e:
        raise UpdateError(tr("新版本的 Info.plist 读不了：{0}", e)) from None
    return info if isinstance(info, dict) else {}


# ── 1. check ─────────────────────────────────────────────────────

def pick_asset(info: dict) -> dict | None:
    """The asset to install: the mac/arm64 zip (what release.sh's ditto -c -k makes), else None (the
    user gets the download page instead). The server's own `asset` match is not used: a dmg cannot
    be installed by the app."""
    assets = info.get("assets") if isinstance(info.get("assets"), list) else []
    for a in assets:
        if isinstance(a, dict) and a.get("os") == OS and a.get("arch") == ARCH and a.get("kind") == "zip":
            return a
    return None


def check_for_update(current: str = server.APP_VERSION) -> dict | None:
    """{"version", "channel", "notes", "url", "asset"} when the server has a newer version, else None.
    Raises server.HttpError when it cannot be asked."""
    info = server.get_json(LATEST_PATH)
    if not isinstance(info, dict) or not isinstance(info.get("version"), str):
        return None
    version = info["version"].strip()
    if not is_newer(version, current):
        return None
    notes = info.get("notes") if isinstance(info.get("notes"), str) else ""
    url = info.get("url") if isinstance(info.get("url"), str) else ""
    return {"version": version, "channel": info.get("channel"), "notes": notes[:MAX_NOTES], "url": url,
            "asset": pick_asset(info)}


# ── 2.–4. download, verify, unzip ────────────────────────────────

def _download_url_ok(url: str) -> bool:
    """https only; plain http only when the server itself is plain http (a test server on 127.0.0.1)."""
    scheme = urllib.parse.urlsplit(url).scheme
    if scheme == "https":
        return True
    return scheme == "http" and urllib.parse.urlsplit(server.base_url()).scheme == "http"


def _asset_fields(asset: dict) -> tuple:
    url, sha, size = asset.get("url"), str(asset.get("sha256", "")).lower(), asset.get("size")
    if not isinstance(url, str) or not _download_url_ok(url):
        raise UpdateError(tr("安装包地址不是 https"))
    if not SHA256_RE.match(sha):
        raise UpdateError(tr("服务器没有给出安装包的 sha256"))
    if not isinstance(size, int) or isinstance(size, bool) or size <= 0:
        raise UpdateError(tr("服务器没有给出安装包的大小"))
    return url, sha, size


def release_message(version: str, os_name: str, arch: str, kind: str, name: str, sha256: str, size: int) -> bytes:
    """What a release signature covers, byte for byte (the release tooling has the same function): UTF-8,
    each field on its own line, a newline after the last one too."""
    return "".join(f"{field}\n" for field in (SIG_HEADER, version, os_name, arch, kind, name, sha256, size)).encode("utf-8")


def release_public_key():
    """assets/release.pub; in a checkout MIQIPET_RELEASE_PUBKEY (PEM text, or the path of a PEM file)
    replaces it, for tests with a throwaway key pair. The frozen app never looks at the variable."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    from cryptography.hazmat.primitives.serialization import load_pem_public_key
    override = "" if core.FROZEN else os.environ.get("MIQIPET_RELEASE_PUBKEY", "").strip()
    try:
        if override.startswith("-----BEGIN"):
            pem = override.encode("ascii")
        else:
            pem = (Path(override) if override else RELEASE_PUBKEY).read_bytes()
        key = load_pem_public_key(pem)
    except (OSError, ValueError, UnicodeError) as e:
        raise UpdateError(tr("读不了验证更新用的公钥：{0}", e)) from None
    if not isinstance(key, Ed25519PublicKey):
        raise UpdateError(tr("验证更新用的公钥不是 Ed25519"))
    return key


def signature_url(url: str) -> str:
    """<asset url>.sig: same folder, the file name plus .sig (query and fragment dropped)."""
    parts = urllib.parse.urlsplit(url)
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc, parts.path + ".sig", "", ""))


def fetch_signature(url: str) -> bytes:
    """The 64 raw bytes of the release signature at <url>.sig (a base64 line)."""
    req = urllib.request.Request(signature_url(url), headers={"User-Agent": f"miqipet-desktop/{server.APP_VERSION}"})
    try:
        with server.urlopen(req, timeout=DOWNLOAD_TIMEOUT_S) as resp:
            raw = resp.read(MAX_SIG_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise UpdateError(tr("拿不到这个版本的签名（服务器返回 {0}），没有安装", e.code)) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        raise UpdateError(tr("拿不到这个版本的签名：{0}", getattr(e, 'reason', e))) from None
    if len(raw) > MAX_SIG_BYTES:
        raise UpdateError(tr("这个版本的签名文件太大，没有安装"))
    import base64
    import binascii
    try:
        signature = base64.b64decode(raw.strip(), validate=True)
    except (binascii.Error, ValueError):
        signature = b""
    if len(signature) != 64:
        raise UpdateError(tr("这个版本的签名格式不对，没有安装"))
    return signature


def verify_release(asset: dict, version: str) -> None:
    """Rule 2: the release signature over this version / OS / arch / kind / file name / sha256 / size,
    before the download. The download then has to match the same sha256 and size."""
    from cryptography.exceptions import InvalidSignature
    url, sha, size = _asset_fields(asset)
    name = Path(urllib.parse.urlsplit(url).path).name
    message = release_message(version, OS, ARCH, str(asset.get("kind", "")), name, sha, size)
    key = release_public_key()
    signature = fetch_signature(url)
    try:
        key.verify(signature, message)
    except InvalidSignature:
        raise UpdateError(tr("这个版本的签名不对（不是 MiqiPet 作者发的，或者和版本号对不上），没有安装")) from None


def download(asset: dict, dest: Path, progress=None) -> Path:
    """Streams the asset to dest/<name>.part (at most size + SLACK bytes), checks size and sha256,
    renames to dest/<name>. progress(pct) is called as it goes. The finished file is kept, so a second
    attempt only re-verifies."""
    url, sha, size = _asset_fields(asset)
    name = Path(urllib.parse.urlsplit(url).path).name or f"MiqiPet-{OS}-{ARCH}.zip"
    if not name.endswith(".zip"):
        name += ".zip"
    dest.mkdir(parents=True, exist_ok=True)
    final, part = dest / name, dest / (name + ".part")
    if final.is_file() and final.stat().st_size == size and _sha256(final) == sha:
        if progress:
            progress(100)
        return final
    req = urllib.request.Request(url, headers={"User-Agent": f"miqipet-desktop/{server.APP_VERSION}"})
    digest = hashlib.sha256()
    got, last_pct = 0, -1
    try:
        with server.urlopen(req, timeout=DOWNLOAD_TIMEOUT_S) as resp, open(part, "wb") as out:   # no https → http
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                got += len(chunk)
                if got > size + SLACK:
                    raise UpdateError(tr("下载的内容比服务器说的大"))
                digest.update(chunk)
                out.write(chunk)
                pct = min(99, got * 100 // size)
                if progress and pct - last_pct >= PROGRESS_STEP:
                    last_pct = pct
                    progress(pct)
    except UpdateError:
        part.unlink(missing_ok=True)
        raise
    except urllib.error.HTTPError as e:
        part.unlink(missing_ok=True)
        raise UpdateError(tr("下载失败：服务器返回 {0}", e.code)) from None
    except (urllib.error.URLError, http.client.HTTPException, OSError, ValueError) as e:
        part.unlink(missing_ok=True)
        raise UpdateError(tr("下载失败：{0}", getattr(e, 'reason', e))) from None
    if got != size:
        part.unlink(missing_ok=True)
        raise UpdateError(tr("下载的大小不对（{0} 字节，应为 {1}）", got, size))
    if digest.hexdigest() != sha:
        part.unlink(missing_ok=True)
        raise UpdateError(tr("下载的安装包 sha256 不对，没有安装"))
    os.replace(part, final)
    if progress:
        progress(100)
    return final


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _run(argv: list, what: str, timeout: int = 300) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as e:
        raise UpdateError(tr("{0}：{1}", what, e)) from None


def unzip(zip_path: Path, staging: Path) -> Path:
    """Into a fresh staging folder: `ditto -x -k` on macOS (ditto keeps the signature's resource forks
    and permissions, unzip does not always), zipfile on Windows. Returns the MiqiPet.app / MiqiPet
    folder inside."""
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    if WINDOWS:
        import zipfile
        try:
            with zipfile.ZipFile(zip_path) as zf:
                zf.extractall(staging)   # Python strips absolute paths and ".." members
        except (OSError, zipfile.BadZipFile) as e:
            raise UpdateError(tr("解压失败：{0}", e)) from None
    elif LINUX:
        import zipfile
        try:
            unzip_unix(zip_path, staging)
        except (OSError, ValueError, zipfile.BadZipFile) as e:
            raise UpdateError(tr("解压失败：{0}", e)) from None
    else:
        proc = _run(["ditto", "-x", "-k", str(zip_path), str(staging)], tr("解压失败"))
        if proc.returncode != 0:
            raise UpdateError(tr("解压失败：{0}", (proc.stderr or proc.stdout).strip()[:300]))
    app = staging / APP_NAME
    if not is_install(app):
        found = [p.name for p in staging.iterdir()]
        raise UpdateError(tr("安装包里没有 {0}", APP_NAME) + (tr("（有 {0}）", ', '.join(found)) if found else ""))
    return app


def unzip_unix(zip_path: Path, staging: Path) -> None:
    """Linux: zipfile, plus what it leaves out: the permission bits (the executable, hook.sh) and the
    symbolic links PyInstaller makes inside _internal/ (tools/release_linux.py stores both the way
    Info-ZIP does). A link must be relative and stay inside the folder it is extracted into."""
    import stat
    import zipfile
    root = staging.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        links, made = [], []
        for info in zf.infolist():
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                links.append(info)
                continue
            out = Path(zf.extract(info, staging))   # Python strips absolute paths and ".." members
            if out.is_file() and mode & 0o777:
                out.chmod(mode & 0o777)
        for info in links:
            name = Path(info.filename)
            if name.is_absolute() or ".." in name.parts:
                raise ValueError(tr("安装包里的路径不对：{0}", info.filename))
            link = root / name
            target = zf.read(info).decode("utf-8")
            if os.path.isabs(target) or root not in (link.parent / target).resolve().parents:
                raise ValueError(tr("安装包里的链接指到了外面：{0}", info.filename))
            link.parent.mkdir(parents=True, exist_ok=True)
            link.unlink(missing_ok=True)
            os.symlink(target, link)
            made.append(link)
        # Once more with every link in place: a link checked alone can end up outside through one made after it
        for link in made:
            if root not in link.resolve().parents:
                raise ValueError(tr("安装包里的链接指到了外面：{0}", link.relative_to(root)))


def verify_app(app: Path, version: str, required_team: str | None) -> None:
    """Rules 3 and 4: identity, version, code signature; same Developer ID + notarization when the
    running app has one. Windows: MiqiPet.exe present and _internal/VERSION equal to the version (the
    build has no code signature: verify_release() + the sha256 check in download() are the integrity check).
    Linux: the same as Windows."""
    if FOLDER:
        if not (app / EXE_NAME).is_file():
            raise UpdateError(tr("安装包里没有 {0}，没有安装", EXE_NAME))
        try:
            found = (app / "_internal" / "VERSION").read_text(encoding="utf-8").strip()
        except OSError as e:
            raise UpdateError(tr("新版本的 VERSION 读不了：{0}", e)) from None
        if found != version:
            raise UpdateError(tr("安装包里的版本是 {0!r}，不是 {1}", found, version))
        return
    info = bundle_info(app)
    if info.get("CFBundleIdentifier") != BUNDLE_ID:
        raise UpdateError(tr("不是 MiqiPet（{0!r}），没有安装", info.get('CFBundleIdentifier')))
    if str(info.get("CFBundleShortVersionString", "")).strip() != version:
        raise UpdateError(tr("安装包里的版本是 {0!r}，不是 {1}", info.get('CFBundleShortVersionString'), version))
    proc = _run(["codesign", "--verify", "--deep", "--strict", "--verbose=1", str(app)], tr("没法校验签名"))
    if proc.returncode != 0:
        raise UpdateError(tr("新版本的签名校验不过：{0}", (proc.stderr or proc.stdout).strip()[:300]))
    if required_team:
        team = team_id(app)
        if team != required_team:
            raise UpdateError(tr("新版本的开发者（{0}）和当前的（{1}）不一样，没有安装", team or tr("无"), required_team))
        proc = _run(["spctl", "-a", "-vv", "-t", "exec", str(app)], tr("没法做 Gatekeeper 检查"))
        if proc.returncode != 0:
            raise UpdateError(tr("Gatekeeper 不认新版本：{0}", (proc.stderr or proc.stdout).strip()[:300]))


def download_and_stage(asset: dict, version: str, progress=None, required_team: str | None = None,
                       base: Path | None = None) -> Path:
    """Release signature + download + verify + unzip + verify: the staged MiqiPet.app, ready for
    apply_and_relaunch()."""
    if not isinstance(asset, dict):
        raise UpdateError(tr("这个版本没有可自动安装的 zip 包"))
    verify_release(asset, version)
    folder = (base or updates_dir()) / version
    zip_path = download(asset, folder, progress)
    app = unzip(zip_path, folder / "staged")
    verify_app(app, version, required_team)
    return app


def forget_downloads(keep: str | None = None, base: Path | None = None) -> None:
    """Drops <updates>/<version> folders other than `keep` (old attempts, the version just installed)."""
    root = base or updates_dir()
    try:
        children = list(root.iterdir())
    except OSError:
        return
    for child in children:
        if child.is_dir() and child.name not in (keep, scripts_dir().name):
            shutil.rmtree(child, ignore_errors=True)


def prune_installed(current: str = server.APP_VERSION, base: Path | None = None) -> list:
    """Drops <updates>/<version> folders whose version is not newer than the running app (the zip and
    staged/ of the version just installed, left there by the previous run), and the apply scripts
    of earlier updates (a script still finishing keeps running from the open file). apply.log and
    the apply.failed marker are files, untouched. Returns the names dropped."""
    root = base or updates_dir()
    try:
        children = list(root.iterdir())
    except OSError:
        return []
    dropped = []
    run = root / scripts_dir().name
    for script in (run.glob("miqipet-update-*") if run.is_dir() else ()):
        try:
            script.unlink()
        except OSError:   # Windows: PowerShell may still hold it; the next start
            pass
    for child in children:
        if child.is_dir() and parse_version(child.name) is not None and compare_versions(child.name, current) <= 0:
            shutil.rmtree(child, ignore_errors=True)
            dropped.append(child.name)
    return dropped


FAILED_MARKER = "apply.failed"   # <updates>/apply.failed: the apply script's reason, one line


def drop_old_install(target: Path | None = None) -> bool:
    """Windows: the apply script may leave <folder>.old when the old files were still locked; gone at
    the next start. True when something was removed."""
    target = target or running_bundle()
    if target is None:
        return False
    old = target.with_name(target.name + ".old")
    if not old.is_dir():
        return False
    shutil.rmtree(old, ignore_errors=True)
    return not old.exists()


def take_failure(base: Path | None = None) -> str | None:
    """The reason the last apply script failed, and removes the marker; None when there is none."""
    marker = (base or updates_dir()) / FAILED_MARKER
    try:
        reason = marker.read_text(encoding="utf-8-sig", errors="replace").strip()   # -sig: PowerShell's Set-Content writes a BOM
    except OSError:
        return None
    marker.unlink(missing_ok=True)
    return reason or tr("原因不明，见 updates/apply.log")


# ── 5. apply ─────────────────────────────────────────────────────

APPLY_SCRIPT = """#!/bin/sh
# MiqiPet update: written by updater.py, runs after the app has quit. Log: $LOG
PID={pid}
TARGET={target}
NEW={new}
OLD="$TARGET.old"
LOG={log}
FAILED={failed}
DAEMON_RE={daemon_re}
MOVED_ASIDE=
exec >>"$LOG" 2>&1
fail() {{   # fail <reason>: old app back in place, reason into $FAILED (the app shows it), reopen, exit 1
  echo "FAILED: $1"
  if [ -n "$MOVED_ASIDE" ] && [ -d "$OLD/Contents" ]; then
    rm -rf "$TARGET"
    mv "$OLD" "$TARGET" && echo "old app put back at $TARGET"
  fi
  echo "$1" > "$FAILED"
  if [ -z "$MIQIPET_UPDATE_NO_OPEN" ]; then
    open -a "$TARGET" --args --background || echo "open failed ($?)"
  fi
  exit 1
}}
echo "$(date '+%Y-%m-%d %H:%M:%S') waiting for pid $PID to exit"
i=0
while kill -0 "$PID" 2>/dev/null; do
  sleep 0.2
  i=$((i + 1))
  if [ "$i" -gt 600 ]; then fail "MiqiPet（进程 $PID）120 秒后还没退出"; fi
done
[ -d "$NEW/Contents" ] || fail "下载好的新版本不在了：$NEW"
if pkill -f "$DAEMON_RE"; then
  echo "stopped the daemon the old app started"
  sleep 0.5
fi
rm -rf "$OLD"
if [ -e "$TARGET" ]; then
  mv "$TARGET" "$OLD" || fail "没法把 $TARGET 挪开（没有权限？）"
  MOVED_ASIDE=1
fi
if mv "$NEW" "$TARGET" 2>/dev/null; then
  echo "moved $NEW -> $TARGET"
else
  echo "mv failed (another volume?), copying with ditto"
  if ditto "$NEW" "$TARGET"; then
    rm -rf "$NEW"
  else
    fail "没法把新版本拷到 $TARGET"
  fi
fi
xattr -dr com.apple.quarantine "$TARGET" 2>/dev/null
if [ -e "$OLD" ]; then
  TRASH="$HOME/.Trash"
  if [ -d "$TRASH" ] && mv "$OLD" "$TRASH/MiqiPet-old-$(date +%s).app" 2>/dev/null; then
    echo "old app moved to the trash"
  else
    rm -rf "$OLD" && echo "old app removed"
  fi
fi
echo "installed $(defaults read "$TARGET/Contents/Info" CFBundleShortVersionString 2>/dev/null) at $TARGET"
if [ -z "$MIQIPET_UPDATE_NO_OPEN" ]; then
  open -a "$TARGET" --args --background || echo "open failed ($?)"
fi
"""


# Linux: the same script as the macOS one, for the onedir folder (MiqiPet/MiqiPet + _internal/): no
# quarantine, no trash, and the new app is started directly (no LaunchServices).
APPLY_SCRIPT_LINUX = """#!/bin/sh
# MiqiPet update: written by updater.py, runs after the app has quit. Log: $LOG
PID={pid}
TARGET={target}
NEW={new}
OLD="$TARGET.old"
LOG={log}
FAILED={failed}
DAEMON_RE={daemon_re}
MOVED_ASIDE=
exec >>"$LOG" 2>&1
start() {{   # this script is already its own session (start_new_session), so the app outlives it as it is
  if [ -z "$MIQIPET_UPDATE_NO_OPEN" ]; then
    "$TARGET/MiqiPet" --background >/dev/null 2>&1 < /dev/null &
    sleep 1
    if kill -0 "$!" 2>/dev/null; then echo "started $TARGET/MiqiPet (pid $!)"; else echo "start failed: $TARGET/MiqiPet did not stay up"; fi
  fi
}}
fail() {{   # fail <reason>: old folder back in place, reason into $FAILED (the app shows it), restart, exit 1
  echo "FAILED: $1"
  if [ -n "$MOVED_ASIDE" ] && [ -d "$OLD/_internal" ]; then
    rm -rf "$TARGET"
    mv "$OLD" "$TARGET" && echo "old app put back at $TARGET"
  fi
  echo "$1" > "$FAILED"
  start
  exit 1
}}
echo "$(date '+%Y-%m-%d %H:%M:%S') waiting for pid $PID to exit"
i=0
while kill -0 "$PID" 2>/dev/null; do
  sleep 0.2
  i=$((i + 1))
  if [ "$i" -gt 600 ]; then fail "MiqiPet（进程 $PID）120 秒后还没退出"; fi
done
[ -d "$NEW/_internal" ] || fail "下载好的新版本不在了：$NEW"
if pkill -f "$DAEMON_RE"; then
  echo "stopped the daemon the old app started"
  sleep 0.5
fi
rm -rf "$OLD"
if [ -e "$TARGET" ]; then
  mv "$TARGET" "$OLD" || fail "没法把 $TARGET 挪开（没有权限？）"
  MOVED_ASIDE=1
fi
if mv "$NEW" "$TARGET" 2>/dev/null; then
  echo "moved $NEW -> $TARGET"
else
  echo "mv failed (another file system?), copying"
  rm -rf "$TARGET"   # whatever a half-done mv left: cp -a into an existing folder would nest the new one inside it
  if cp -a "$NEW" "$TARGET"; then
    rm -rf "$NEW"
  else
    fail "没法把新版本拷到 $TARGET"
  fi
fi
[ -x "$TARGET/MiqiPet" ] && [ -d "$TARGET/_internal" ] || fail "换上去的新版本不完整：$TARGET"
rm -rf "$OLD" && echo "old app removed"
echo "installed $(cat "$TARGET/_internal/VERSION" 2>/dev/null) at $TARGET"
start
"""


# PowerShell, substituted with .replace (no .format: the script is full of braces). Paths go in as
# single-quoted PowerShell strings (a ' inside doubled). Same shape as the sh script: wait for the
# pid, stop the daemon the old folder started, move the old folder aside (retried: files stay locked
# a moment after the process ends), move the staged one in, start the new MiqiPet.exe --background.
APPLY_SCRIPT_WIN = r"""# MiqiPet update: written by updater.py, runs after the app has quit. Log: @LOG@
$ErrorActionPreference = 'Continue'
$AppPid = @PID@
$Target = '@TARGET@'
$New = '@NEW@'
$Old = "$Target.old"
$Log = '@LOG@'
$Failed = '@FAILED@'
$Exe = Join-Path $Target 'MiqiPet.exe'
$MovedAside = $false
function Say($m) { Add-Content -LiteralPath $Log -Value ("{0:yyyy-MM-dd HH:mm:ss} {1}" -f (Get-Date), $m) -Encoding UTF8 }
function Reopen() { if (-not $env:MIQIPET_UPDATE_NO_OPEN) { try { Start-Process -FilePath $Exe -ArgumentList '--background' } catch { Say "start failed: $_" } } }
function Fail($reason) {
  Say "FAILED: $reason"
  if ($MovedAside -and (Test-Path -LiteralPath (Join-Path $Old 'MiqiPet.exe'))) {
    Remove-Item -LiteralPath $Target -Recurse -Force -ErrorAction SilentlyContinue
    # Move-Item onto a folder that still exists (a half copy that could not be removed) puts the old
    # app inside it, as $Target\<name>.old: only move it back onto nothing
    if (Test-Path -LiteralPath $Target) { Say "cannot put the old app back: $Target is still there; it stays at $Old" }
    else {
      Move-Item -LiteralPath $Old -Destination $Target -ErrorAction SilentlyContinue
      if (Test-Path -LiteralPath $Exe) { Say "old app put back at $Target" } else { Say "putting the old app back failed; it stays at $Old" }
    }
  }
  Set-Content -LiteralPath $Failed -Value $reason -Encoding UTF8
  Reopen
  exit 1
}
Say "waiting for pid $AppPid to exit"
$i = 0
while (Get-Process -Id $AppPid -ErrorAction SilentlyContinue) {
  Start-Sleep -Milliseconds 200
  $i++
  if ($i -gt 600) { Fail "MiqiPet（进程 $AppPid）120 秒后还没退出" }
}
if (-not (Test-Path -LiteralPath (Join-Path $New 'MiqiPet.exe'))) { Fail "下载好的新版本不在了：$New" }
# the daemon the old folder started (MiqiPet.exe --daemon): same executable path
Get-CimInstance Win32_Process -Filter "Name = 'MiqiPet.exe'" -ErrorAction SilentlyContinue |
  Where-Object { $_.ExecutablePath -and ($_.ExecutablePath -ieq $Exe) } |
  ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Say "stopped pid $($_.ProcessId): $($_.CommandLine)" }
Start-Sleep -Milliseconds 500
if (Test-Path -LiteralPath $Old) { Remove-Item -LiteralPath $Old -Recurse -Force -ErrorAction SilentlyContinue }
if (Test-Path -LiteralPath $Target) {
  $moved = $false
  for ($n = 0; $n -lt 25; $n++) {
    try { Move-Item -LiteralPath $Target -Destination $Old -ErrorAction Stop; $moved = $true; break }
    catch { Start-Sleep -Milliseconds 400 }
  }
  if (-not $moved) { Fail "没法把 $Target 挪开（文件还被占用，或没有权限）" }
  $MovedAside = $true
}
try { Move-Item -LiteralPath $New -Destination $Target -ErrorAction Stop; Say "moved $New -> $Target" }
catch {
  Say "move failed ($_), copying"
  # Across volumes Move-Item may leave part of $Target behind, and Copy-Item onto an existing folder
  # copies into it ($Target\MiqiPet): clear it, then copy the contents into a fresh folder
  if (Test-Path -LiteralPath $Target) { Remove-Item -LiteralPath $Target -Recurse -Force -ErrorAction SilentlyContinue }
  if (Test-Path -LiteralPath $Target) { Fail "没法清掉 $Target 里没挪完的文件" }
  try {
    New-Item -ItemType Directory -Path $Target -ErrorAction Stop | Out-Null
    Get-ChildItem -LiteralPath $New -Force | Copy-Item -Destination $Target -Recurse -Force -ErrorAction Stop
    Remove-Item -LiteralPath $New -Recurse -Force -ErrorAction SilentlyContinue
  } catch { Fail "没法把新版本拷到 ${Target}：$_" }
}
if (Test-Path -LiteralPath $Old) {
  Remove-Item -LiteralPath $Old -Recurse -Force -ErrorAction SilentlyContinue
  if (Test-Path -LiteralPath $Old) { Say "old app left at $Old (still in use), removed at the next start" } else { Say "old app removed" }
}
$installed = Get-Content -LiteralPath (Join-Path $Target '_internal\VERSION') -ErrorAction SilentlyContinue
Say "installed $installed at $Target"
Reopen
"""


_REASON = re.compile(r'((?:fail|Fail) ")([^"\n]*)(")')


def _localized(script: str) -> str:
    """An apply script with its failure reasons (fail "…") in the language in use: the app shows the
    reason after it starts again. The translations are checked by tools/check.py like tr()'s texts."""
    return _REASON.sub(lambda m: m.group(1) + tr(m.group(2)) + m.group(3), script)


def _ps_quote(text: str) -> str:
    return str(text).replace("'", "''")


def apply_script_win(pid: int, target: Path, staged: Path, log: Path) -> str:
    out = _localized(APPLY_SCRIPT_WIN)
    for key, value in (("@PID@", str(int(pid))), ("@TARGET@", _ps_quote(target)), ("@NEW@", _ps_quote(staged)),
                       ("@LOG@", _ps_quote(log)), ("@FAILED@", _ps_quote(log.parent / FAILED_MARKER))):
        out = out.replace(key, value)
    return out


def _ere_escape(text: str) -> str:
    """Escapes what is special in pkill -f's extended regex (not re.escape: that also escapes spaces,
    which ERE does not understand)."""
    return re.sub(r"([][.*+?^${}()|\\])", r"\\\1", text)


def apply_script(pid: int, target: Path, staged: Path, log: Path) -> str:
    exe = f"{target}/MiqiPet" if LINUX else f"{target}/Contents/MacOS/MiqiPet"
    daemon_re = "^" + _ere_escape(f"{exe} --daemon")   # anchored at the start only
    return _localized(APPLY_SCRIPT_LINUX if LINUX else APPLY_SCRIPT).format(pid=int(pid), target=shlex.quote(str(target)), new=shlex.quote(str(staged)),
                               log=shlex.quote(str(log)), failed=shlex.quote(str(log.parent / FAILED_MARKER)),
                               daemon_re=shlex.quote(daemon_re))


def scripts_dir() -> Path:
    """Where the apply script is written: <config dir>/updates/run, mode 700. Not the shared temp
    folder, where another account could have put a file or a link under the predictable name first."""
    return updates_dir() / "run"


def write_apply_script(pid: int, target: Path, staged: Path, log: Path, folder: Path | None = None) -> Path:
    folder = folder or scripts_dir()
    folder.mkdir(parents=True, exist_ok=True)
    if not WINDOWS:
        folder.chmod(0o700)
    if WINDOWS:
        path = folder / f"miqipet-update-{pid}.ps1"
        path.write_text(apply_script_win(pid, target, staged, log), encoding="utf-8-sig")   # BOM: PowerShell reads UTF-8
        return path
    path = folder / f"miqipet-update-{pid}.sh"
    path.unlink(missing_ok=True)   # a leftover (or a link) is not written through
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o700)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(apply_script(pid, target, staged, log))
    return path


def spawn_apply_script(script: Path) -> None:
    """Runs the apply script detached from this process (it outlives us)."""
    if WINDOWS:
        argv = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                "-File", str(script)]
        flags = 0x00000008 | 0x08000000 | 0x00000200   # DETACHED_PROCESS | CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True)
        return
    # system_env: on Linux the script's pkill / mv / cp must not load the app's own libraries
    subprocess.Popen(["/bin/sh", str(script)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True, env=core.system_env())


def can_write(folder: Path) -> bool:
    """Whether the apply script will be able to move things in folder. On Windows os.access only reads
    the read-only attribute, not the ACLs (C:\\Program Files says yes and then refuses), so a
    temporary file is made and removed there."""
    if not WINDOWS:
        return os.access(folder, os.W_OK)
    try:
        fd, probe = tempfile.mkstemp(prefix=".miqipet-write-", dir=folder)
    except OSError:
        return False
    os.close(fd)
    try:
        os.unlink(probe)
    except OSError:
        pass
    return True


def apply_and_relaunch(staged_app: Path, quit, target: Path | None = None) -> None:
    """Spawns the apply script (detached) and calls quit(), which must end this process (app.py's quit
    does os._exit). `target` is the running bundle unless given (tests)."""
    target = target or running_bundle()
    if target is None:
        raise UpdateError(tr("这不是打包的 MiqiPet（源码检出），不替换"))
    if not WINDOWS and "/AppTranslocation/" in str(target):
        raise UpdateError(tr("MiqiPet 是从下载位置直接打开的，请先把它放进「应用程序」再更新"))
    if not can_write(target.parent):
        raise UpdateError(tr("没有权限改写 {0}", target.parent))
    if not is_install(staged_app):
        raise UpdateError(tr("下载好的新版本不在了，请重新下载"))
    log = updates_dir() / "apply.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    script = write_apply_script(os.getpid(), target, staged_app, log)
    try:
        spawn_apply_script(script)
    except OSError as e:
        raise UpdateError(tr("启动安装脚本失败：{0}", e)) from None
    quit()


# ── the state machine the UI reads ───────────────────────────────

def auto_enabled() -> bool:
    return core.FROZEN or os.environ.get("MIQIPET_UPDATE_CHECK") == "1"


class Updater:
    """One background job at a time. on_change() after every state change (the menu rebuilds itself),
    log(str) for desktop.log, quit() to end the app once the apply script is running, auto() for the
    自动检查更新 switch (asked before every scheduled check)."""

    def __init__(self, on_change=lambda: None, log=lambda m: None, quit=lambda: None, auto=lambda: True) -> None:
        self._on_change, self._log, self._quit, self._auto = on_change, log, quit, auto
        self.lock = threading.Lock()
        self.state = "idle"
        self.version = None      # the newer version offered
        self.notes = ""
        self.url = ""
        self.asset = None
        self.pct = 0
        self.error = None
        self.staged = None       # Path of the verified MiqiPet.app
        self.checked_at = None   # time.time() of the last successful check
        self.busy = False
        self.install_after = False
        self.apply_failed = None   # what the last apply script reported; shown until the user checks or installs
        try:
            dropped = prune_installed()
            if dropped:
                self._log(f"update: dropped downloads of {', '.join(dropped)} (already installed)")
            if drop_old_install():
                self._log("update: removed the previous version's folder (.old)")
            reason = take_failure()
        except Exception as e:   # noqa: BLE001  housekeeping must never stop the app
            self._log(f"update: startup housekeeping failed: {e!r}")
            reason = None
        if reason:   # the last apply script failed and reopened the old app: say so (menu, settings page)
            self.apply_failed = tr("上次更新失败：{0}", reason)
            self.state, self.error = "error", self.apply_failed
            self._log(f"update: last apply failed: {reason}")

    # ── what the UI shows ──

    def status(self) -> dict:
        with self.lock:
            return {"state": self.state, "current": server.APP_VERSION, "version": self.version,
                    "notes": self.notes, "url": self.url, "pct": self.pct, "error": self.error,
                    "checked_at": self.checked_at, "auto": auto_enabled() and bool(self._auto()),
                    "can_install": running_bundle() is not None,
                    "has_zip": isinstance(self.asset, dict) and self.asset.get("kind") == "zip"}

    def _set(self, state: str, **fields) -> None:
        with self.lock:
            self.state = state
            for key, value in fields.items():
                setattr(self, key, value)
        self._on_change()

    # ── actions (each runs on its own thread) ──

    def start_schedule(self) -> None:
        """Frozen app: a check ~20 s after launch, then every 6 h. Never downloads by itself. The
        switch is read before each check, so turning it off takes effect without a restart (and
        turning it on, at the next round)."""
        if not auto_enabled():
            return

        def loop():
            time.sleep(FIRST_CHECK_S)
            while True:
                if self._auto():
                    self.check(manual=False)
                time.sleep(CHECK_EVERY_S)

        threading.Thread(target=loop, name="update-schedule", daemon=True).start()

    def check(self, manual: bool = True) -> None:
        """manual: the user asked. The scheduled check is quiet: it only ever adds an offer. When it
        cannot reach the server, what was shown before stays (an offer found earlier, an error), and a
        failed apply stays on display until the user checks or installs."""
        with self.lock:
            if self.busy or self.state in ("downloading", "ready"):
                return
            self.busy = True
            before, before_error = self.state, self.error
            if manual:
                self.apply_failed = None   # the user has seen it and asks again
            failed = self.apply_failed
        self._set("checking", error=None)

        def run():
            try:
                found = check_for_update()
            except server.HttpError as e:
                with self.lock:
                    self.busy = False
                if manual:
                    self._set("error", error=tr("检查更新失败：{0}", e))
                else:   # offline: back to what was shown (the offer's version and asset were not touched)
                    self._set(before if before in ("available", "error") else "idle", error=before_error)
                self._log(f"update check: {e}")
                return
            except Exception as e:   # noqa: BLE001  never leave the state stuck on "checking"
                with self.lock:
                    self.busy = False
                self._set("error", error=tr("检查更新失败：{0}", e))
                self._log(f"update check: {e!r}")
                return
            with self.lock:
                self.busy = False
                self.checked_at = time.time()
            # A failed apply stays on display ("error"; with an offer it carries the retry)
            if found is None:
                self._set("error" if failed else "idle", error=failed, version=None, notes="", url="", asset=None)
                self._log(f"update check: {server.APP_VERSION} is current")
            else:
                self._set("error" if failed else "available", error=failed, version=found["version"],
                          notes=found["notes"], url=found["url"], asset=found["asset"], pct=0)
                self._log(f"update check: {found['version']} available (running {server.APP_VERSION})")

        threading.Thread(target=run, name="update-check", daemon=True).start()

    def install(self) -> None:
        """Menu / settings: download, verify, then apply and relaunch, no further questions. From
        "ready" (a download that is already verified) it goes straight to apply."""
        with self.lock:
            if self.busy:
                return
            if self.state == "ready" and self.staged is not None:
                self.busy = True
                staged, version = self.staged, self.version
            elif self.state in ("available", "error") and self.version and self.asset is not None:
                self.busy = True
                staged, version = None, self.version
            else:
                return
            self.apply_failed = None   # the user is trying again
        if staged is None:
            self._set("downloading", pct=0, error=None)

        def progress(pct: int) -> None:
            self._set("downloading", pct=pct)

        def run():
            nonlocal staged, version
            try:
                if staged is None:
                    # The offer may be hours old (the check runs every 6 h): ask once more, so the version
                    # downloaded is the newest, not the one found at the last check
                    try:
                        fresh = check_for_update()
                    except Exception as e:   # noqa: BLE001  offline now: try what was offered
                        fresh = False
                        self._log(f"update {version}: re-check failed ({e}), installing the version found earlier")
                    if fresh is None:
                        with self.lock:
                            self.busy = False
                        self._set("idle", version=None, notes="", url="", asset=None, staged=None)
                        self._log(f"update {version}: the server no longer offers it, nothing to install")
                        return
                    if fresh and fresh["version"] != version and fresh["asset"] is not None:
                        self._log(f"update {version}: the server now offers {fresh['version']}, installing that instead")
                        version = fresh["version"]
                        self._set("downloading", version=version, notes=fresh["notes"], url=fresh["url"], asset=fresh["asset"], pct=0)
                    team = team_id(running_bundle())
                    staged = download_and_stage(self.asset, version, progress, required_team=team)
                    forget_downloads(keep=version)
                    self._set("ready", staged=staged, pct=100)
                    self._log(f"update {version}: downloaded and verified at {staged}")
                # Still busy: apply_and_relaunch ends the process, and a second click in between
                # must not start a second apply script. When it refuses, the handlers below let go
                self._log(f"update {version}: applying and relaunching")
                apply_and_relaunch(staged, self._quit)
            except UpdateError as e:
                with self.lock:
                    self.busy = False
                    keep_ready = staged is not None and is_install(staged)
                self._set("ready" if keep_ready else "error", error=core.scrub(str(e)), staged=staged if keep_ready else None)
                self._log(f"update {version}: {e}")
            except Exception as e:   # noqa: BLE001
                with self.lock:
                    self.busy = False
                self._set("error", error=tr("更新失败：{0}", e), staged=None)
                self._log(f"update {version}: {e!r}")

        threading.Thread(target=run, name="update-install", daemon=True).start()
