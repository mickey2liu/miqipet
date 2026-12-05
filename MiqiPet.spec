# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for MiqiPet: MiqiPet.app on macOS arm64 (tools/release.sh), the onedir folder
MiqiPet/ (MiqiPet.exe + _internal/) on Windows x86_64 (tools/release_win.py, run in GitHub Actions),
and the same folder (MiqiPet + _internal/) on Linux (tools/release_linux.py, GitHub Actions or
tools/linux/run.sh):

    uv run --group build pyinstaller --noconfirm --clean --distpath build/dist MiqiPet.spec

Needs build/miqipet-plugin/ (tools/bundle_repo.py) and the icon first: build/AppIcon.icns (release.sh
makes it) or build/AppIcon.ico (tools/win_icon.py). Signing (macOS): CODESIGN_IDENTITY in the environment
is the Developer ID; unset means ad-hoc, which PyInstaller does itself on arm64 (with --timestamp and
--options runtime when an identity is given). The Windows build is not signed.

onefile is forbidden: agents.py writes sys._MEIPASS/miqipet-plugin into the agents' hook configs, which must
stay the same path from one launch to the next.
"""

import ast
import os
import plistlib
import sys
from pathlib import Path

ROOT = Path(SPECPATH).resolve()
BUILD = ROOT / "build"
SNAPSHOT = BUILD / "miqipet-plugin"         # tools/bundle_repo.py's copy of hook/
WINDOWS = sys.platform == "win32"
LINUX = sys.platform.startswith("linux")
FOLDER = WINDOWS or LINUX   # the product is the onedir folder build/dist/MiqiPet/, not a .app
ICON = BUILD / ("AppIcon.ico" if WINDOWS else "AppIcon.icns")   # tools/win_icon.py / tools/release.sh make it
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
BUNDLE_ID = "dev.miqi.pet"
IDENTITY = os.environ.get("CODESIGN_IDENTITY") or None   # None: ad-hoc

if not (SNAPSHOT / "plugin" / "scripts" / "daemon.py").is_file():
    raise SystemExit(f"missing {SNAPSHOT}: run uv run tools/bundle_repo.py first")
if not LINUX and not ICON.is_file():   # Linux: no icon in an ELF; the windows and the launcher use assets/app-icon-1024.png
    raise SystemExit(f"missing {ICON}: tools/release.sh (macOS) or tools/win_icon.py (Windows) makes it")
if sys.platform != "darwin" and not FOLDER:
    raise SystemExit("MiqiPet.spec builds the macOS app and the Windows / Linux folder only")


def imports_of(path: Path) -> list:
    """Top-level module names a script imports anywhere (also inside functions). daemon.py, hook.py
    (app.py --hook) and tools/cursor_hooks.py, qoder_hooks.py, antigravity_hooks.py run through runpy,
    so PyInstaller's static analysis never sees them."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            names.add(node.module)
    return sorted(names)


RUNPY_SCRIPTS = [SNAPSHOT / "plugin" / "scripts" / "daemon.py", SNAPSHOT / "plugin" / "scripts" / "hook.py",
                 *(SNAPSHOT / "tools" / f"{name}_hooks.py" for name in ("cursor", "qoder", "antigravity"))]

if WINDOWS:
    platform_imports = {
        "serial.tools.list_ports_windows", "serial.win32", "serial.serialwin32",
        "bleak.backends.winrt",   # its winrt-* packages are collected below (collect_all)
        # imported inside functions in app.py; the tray (pystray + Pillow) is only used here
        "desktop_win", "desktop_tray", "pystray", "pystray._win32", "PIL", "PIL.Image", "PIL.PngImagePlugin",
        "winreg", "ctypes.wintypes", "zipfile",
    }
    platform_excludes = ["desktop_mac", "objc", "AppKit", "Foundation", "Quartz", "PyObjCTools",
                         "desktop_linux", "PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy"]
elif LINUX:
    platform_imports = {
        "serial.tools.list_ports_linux", "serial.tools.list_ports_posix", "serial.serialposix",
        "bleak.backends.bluezdbus",
        # pywebview's Qt backend (app.py forces it) and what desktop_linux.py imports inside functions
        "desktop_linux", "webview.platforms.qt", "qtpy", "qtpy.QtCore", "qtpy.QtGui", "qtpy.QtWidgets",
        "qtpy.QtNetwork", "qtpy.QtWebChannel", "qtpy.QtWebEngineCore", "qtpy.QtWebEngineWidgets",
        "PySide6.QtCore", "PySide6.QtGui", "PySide6.QtWidgets", "PySide6.QtNetwork", "PySide6.QtWebChannel",
        "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtDBus",
        "pwd", "jump", "notify", "zipfile",
    }
    platform_excludes = ["desktop_mac", "objc", "AppKit", "Foundation", "Quartz", "PyObjCTools",
                         "pystray", "PIL", "desktop_tray", "desktop_win", "PyQt5", "PyQt6", "PySide2"]
else:
    platform_imports = {
        "serial.tools.list_ports_osx", "serial.tools.list_ports_posix",
        "bleak.backends.corebluetooth",
        # imported inside functions in app.py / core.py
        "desktop_mac", "objc", "AppKit", "Foundation", "Quartz", "PyObjCTools", "PyObjCTools.AppHelper",
        "UserNotifications",   # notify.py
        "plistlib", "pwd", "jump", "notify",
        "mac_windows", "ApplicationServices",   # jump.py: raising a session's window (辅助功能)
    }
    platform_excludes = ["pystray", "PIL", "desktop_tray", "desktop_win",
                         "desktop_linux", "PyQt5", "PyQt6", "PySide2", "PySide6", "qtpy"]

hiddenimports = sorted({
    *(name for script in RUNPY_SCRIPTS for name in imports_of(script)),
    *platform_imports,
    # pyserial loads its platform backend by name
    "serial", "serial.tools", "serial.tools.list_ports", "serial.tools.list_ports_common",
    "bleak",
    "shlex", "argparse", "runpy", "contextlib", "io", "atexit", "signal", "errno",
    "asyncio", "collections", "typing", "tempfile",
    # imported inside functions in updater.py (the update signature)
    "secrets",
    "cryptography.exceptions", "cryptography.hazmat.primitives.serialization",
    "cryptography.hazmat.primitives.asymmetric.ed25519",
    "hardware",
})

datas = [
    (str(ROOT / "web"), "web"),
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "VERSION"), "."),
    # the licence and the third-party notices go with every copy of the program
    (str(ROOT / "LICENSE"), "."),
    (str(ROOT / "THIRD-PARTY-NOTICES.md"), "."),
    (str(SNAPSHOT), "miqipet-plugin"),
]
binaries = []

# esptool (hardware.py flashes the board with it) is imported inside a function and loads its chip
# targets by name and the flasher stubs (JSON) as data. Measured in-process: flashing loads click,
# rich, rich_click and intelhex, never the excluded ones below (pygments alone is 5 MB).
from PyInstaller.utils.hooks import collect_data_files, collect_submodules
hiddenimports = sorted({*hiddenimports, *collect_submodules("esptool")})
datas += collect_data_files("esptool")
ESPTOOL_EXCLUDES = ["pygments", "yaml", "_yaml", "espefuse", "espsecure", "esp_rfc2217_server"]

if WINDOWS:
    # bleak's Windows backend is the winrt-* packages (a namespace package `winrt` of .pyd files that
    # PyInstaller's analysis does not follow). Best effort: without them the daemon only says
    # "Bluetooth unavailable" and works over USB (daemon.py's ble_enabled).
    from PyInstaller.utils.hooks import collect_all
    try:
        winrt_datas, winrt_binaries, winrt_hidden = collect_all("winrt")
        datas += winrt_datas
        binaries += winrt_binaries
        hiddenimports = sorted({*hiddenimports, *winrt_hidden})
        print(f"winrt: {len(winrt_binaries)} binaries, {len(winrt_hidden)} modules")
    except Exception as e:   # noqa: BLE001
        print(f"warning: winrt not collected ({e}); Bluetooth will be unavailable in this build")

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "_tkinter", *platform_excludes, *ESPTOOL_EXCLUDES,
              "gi", "cefpython3", "pytest", "setuptools"],
    noarchive=False,
    optimize=0,
)
if LINUX:
    # Qt arrives whole (602 MB unpacked, 242 MB zipped, at first): out go what a page in a QWidget never
    # loads. QML and the Quick / 3D / chart libraries behind it, every translation but Chromium's
    # Chinese and English locale files, and the GTK platform theme with the build machine's own GTK
    # (a distribution's GTK does not mix with another's). tools/release_linux.py then checks that
    # no library left in the folder misses one that was dropped; the smoke test runs the rest.
    import re
    DROP = re.compile(
        r"^PySide6/Qt/qml/"
        r"|^PySide6/Qt/translations/(?!qtwebengine_locales/(en-US|zh-CN|zh-TW)\.pak$)"
        r"|libQt6(Quick3D|QuickControls2|QuickDialogs2|QuickTemplates2|QuickTimeline|QuickParticles|QuickEffects"
        r"|QuickTest|QmlLocalStorage|3D|Charts|Graphs|Labs|Multimedia|SpatialAudio|TextToSpeech|Pdf|Sql|Test)[A-Za-z0-9]*\.so"
        r"|^PySide6/Qt/plugins/qmltooling/"
        r"|platformthemes/libqgtk3"
        r"|(^|/)libg[td]k-3\.so")
    kept = lambda table: [entry for entry in table if not DROP.search(entry[0].replace(os.sep, "/"))]
    before = len(a.binaries) + len(a.datas)
    a.binaries, a.datas = kept(a.binaries), kept(a.datas)
    print(f"linux: dropped {before - len(a.binaries) - len(a.datas)} Qt files the app does not load")
    # QtWebEngine links libwayland-server (and Qt's plugins the client libraries) even on X11.
    # PyInstaller leaves the Wayland libraries to the system, and a system without them (the
    # ubuntu-24.04 runner; an X11-only install) could not even import QtWebEngineCore: "libwayland-server.so.0:
    # cannot open shared object file"). Small, stable ABI: they go along.
    import subprocess
    have = {os.path.basename(entry[0]) for entry in a.binaries}
    cache = subprocess.run(["ldconfig", "-p"], capture_output=True, text=True).stdout
    for name in ("libwayland-server.so.0", "libwayland-client.so.0", "libwayland-cursor.so.0", "libwayland-egl.so.1"):
        found = re.search(rf"^\s*{re.escape(name)} .*=> (\S+)$", cache, re.M)
        if name in have:
            continue
        if found and os.path.isfile(found.group(1)):
            a.binaries.append((name, found.group(1), "BINARY"))
            print(f"linux: added {name} from {found.group(1)}")
        else:
            raise SystemExit(f"{name} is not on this machine (apt install libwayland-server0 libwayland-client0 "
                             "libwayland-cursor0 libwayland-egl1): the build would not start where it is missing")
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="MiqiPet",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,                             # windowed: no console on Windows; log() copes with stderr None
    disable_windowed_traceback=False,
    argv_emulation=False,
    icon=str(ICON) if WINDOWS else None,       # the .exe's icon; the .app's is on the BUNDLE
    target_arch=None if FOLDER else "arm64",
    codesign_identity=None if FOLDER else IDENTITY,
    entitlements_file=None if FOLDER else str(ROOT / "entitlements.plist"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="MiqiPet",
)
if WINDOWS:
    # Let .NET Framework (pythonnet / clr_loader / WebView2) load bundled assemblies even when
    # Windows File Explorer propagated Zone.Identifier (Mark of the Web) from a downloaded zip and
    # the install folder is read-only or on a network share (otherwise clr_loader fails with 0x80131515).
    (Path(DISTPATH) / "MiqiPet" / "MiqiPet.exe.config").write_text(
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<configuration>\n'
        '  <runtime>\n'
        '    <loadFromRemoteSources enabled="true"/>\n'
        '  </runtime>\n'
        '</configuration>\n',
        encoding="utf-8",
    )
if not FOLDER:   # on Windows and Linux the product is the folder build/dist/MiqiPet/ itself; tools/release_win.py / release_linux.py zip it
    app = BUNDLE(
        coll,
        name="MiqiPet.app",
        icon=str(ICON),
        bundle_identifier=BUNDLE_ID,
        version=VERSION,
        info_plist={
            "CFBundleName": "MiqiPet",
            "CFBundleDisplayName": "MiqiPet",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "LSMinimumSystemVersion": "11.0",
            "LSUIElement": True,                      # menu bar app: no Dock icon
            "NSHighResolutionCapable": True,
            "NSBluetoothAlwaysUsageDescription":
                "MiqiPet 通过蓝牙连接桌面小队的板子 / MiqiPet connects to the desk buddy board over Bluetooth",
            "NSAppTransportSecurity": {"NSAllowsLocalNetworking": True},   # the pet talks to 127.0.0.1
            "LSApplicationCategoryType": "public.app-category.utilities",
            "NSHumanReadableCopyright": "© MiqiPet",
        },
    )
