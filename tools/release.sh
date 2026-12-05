#!/usr/bin/env bash
# Builds, signs, notarizes and packs MiqiPet.app for macOS arm64 (the only architecture built).
#
#     tools/release.sh                   full release: needs CODESIGN_IDENTITY and NOTARY_PROFILE
#     tools/release.sh --skip-notarize   sign only (or ad-hoc when CODESIGN_IDENTITY is unset)
#     tools/release.sh --skip-check      do not insist that web/clawd.js is current (local trial builds only)
#
# Environment:
#     CODESIGN_IDENTITY   "Developer ID Application: ..." ; unset = ad-hoc signature, notarization skipped
#     NOTARY_PROFILE      the keychain profile saved with `xcrun notarytool store-credentials`
#
# Output: build/dist/MiqiPet.app, build/out/MiqiPet-<ver>-mac-arm64.zip (what the app updates from),
# build/out/MiqiPet-<ver>-mac-arm64.dmg, build/out/SHA256SUMS. The maintainer's release tooling uploads them.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

SKIP_NOTARIZE=0
SKIP_CHECK=0
for arg in "$@"; do
  case "$arg" in
    --skip-notarize) SKIP_NOTARIZE=1 ;;
    --skip-check) SKIP_CHECK=1 ;;
    -h|--help) sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) echo "unknown argument: $arg (usage: release.sh [--skip-notarize] [--skip-check])" >&2; exit 2 ;;
  esac
done

VERSION="$(tr -d '[:space:]' < VERSION)"
[ -n "$VERSION" ] || { echo "VERSION is empty" >&2; exit 1; }
IDENTITY="${CODESIGN_IDENTITY:-}"
for tool in uv rsvg-convert sips iconutil hdiutil codesign ditto xcrun shasum; do
  command -v "$tool" >/dev/null || { echo "missing $tool$( [ "$tool" = rsvg-convert ] && echo ' (brew install librsvg)')" >&2; exit 1; }
done

APP="build/dist/MiqiPet.app"
OUT="build/out"
STEM="MiqiPet-$VERSION-mac-arm64"
ZIP="$OUT/$STEM.zip"
DMG="$OUT/$STEM.dmg"

step() { printf '\n==> %s\n' "$*"; }

notarize() {   # notarize <file> : submit, wait, staple
  local file="$1" upload="$1"
  if [ -d "$file" ]; then   # an .app has to go up as a zip
    upload="build/notarize-$(basename "$file").zip"
    rm -f "$upload"
    ditto -c -k --keepParent "$file" "$upload"
  fi
  xcrun notarytool submit "$upload" --keychain-profile "$NOTARY_PROFILE" --wait
  xcrun stapler staple "$file"
  [ "$upload" = "$file" ] || rm -f "$upload"
}

step "MiqiPet $VERSION (arm64)"
if [ -n "$IDENTITY" ]; then
  echo "signing as: $IDENTITY"
  if [ "$SKIP_NOTARIZE" = 0 ]; then
    [ -n "${NOTARY_PROFILE:-}" ] || { echo "NOTARY_PROFILE is not set (xcrun notarytool store-credentials <name>); or pass --skip-notarize" >&2; exit 1; }
  fi
else
  echo "notice: CODESIGN_IDENTITY is unset: ad-hoc signature, notarization skipped (Gatekeeper will refuse this build on other Macs)"
  SKIP_NOTARIZE=1
fi

step "web/clawd.js current?"
if [ "$SKIP_CHECK" = 1 ]; then
  echo "skipped (--skip-check)"
elif ! uv run tools/build.py --check; then
  echo "web/clawd.js (or web/previews/) is not built from the current firmware/ sources: run" >&2
  echo "    uv run tools/build.py --verify" >&2
  echo "and commit web/, then release again." >&2
  exit 1
fi

step "snapshot of hook/ -> build/miqipet-plugin"
uv run tools/bundle_repo.py

step "app icon -> build/AppIcon.icns"
ICONSET="build/AppIcon.iconset"
rm -rf "$ICONSET" build/AppIcon.icns
mkdir -p "$ICONSET"
rsvg-convert -w 16 assets/app-icon-small.svg -o "$ICONSET/icon_16x16.png"
rsvg-convert -w 32 assets/app-icon-small.svg -o "$ICONSET/icon_16x16@2x.png"
rsvg-convert -w 32 assets/app-icon-small.svg -o "$ICONSET/icon_32x32.png"
sips -z 64 64 assets/app-icon-1024.png --out "$ICONSET/icon_32x32@2x.png" >/dev/null
for s in 128 256 512; do
  sips -z $s $s assets/app-icon-1024.png --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) assets/app-icon-1024.png --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o build/AppIcon.icns
rm -rf "$ICONSET"

step "PyInstaller -> $APP"
rm -rf build/dist build/MiqiPet
uv sync --group build --quiet
uv run --group build pyinstaller --noconfirm --clean --distpath build/dist --workpath build/pyinstaller MiqiPet.spec
[ -x "$APP/Contents/MacOS/MiqiPet" ] || { echo "PyInstaller produced no $APP" >&2; exit 1; }

if [ -n "$IDENTITY" ]; then
  step "verifying the signature"
  codesign --verify --deep --strict --verbose=2 "$APP"
  if [ "$SKIP_NOTARIZE" = 0 ]; then
    step "notarizing the app"
    notarize "$APP"
  fi
fi

step "packing -> $OUT"
rm -rf "$OUT" build/dmg
mkdir -p "$OUT" build/dmg
ditto -c -k --keepParent "$APP" "$ZIP"
ditto "$APP" "build/dmg/MiqiPet.app"
ln -s /Applications build/dmg/Applications
hdiutil create -volname MiqiPet -srcfolder build/dmg -ov -format UDZO -quiet "$DMG"
rm -rf build/dmg
if [ -n "$IDENTITY" ]; then
  codesign --sign "$IDENTITY" --timestamp "$DMG"
  if [ "$SKIP_NOTARIZE" = 0 ]; then
    step "notarizing the dmg"
    notarize "$DMG"
  fi
fi
(cd "$OUT" && shasum -a 256 "$STEM.zip" "$STEM.dmg" > SHA256SUMS)

step "done"
[ "$SKIP_NOTARIZE" = 0 ] || echo "notice: not notarized$( [ -z "$IDENTITY" ] && echo ' (ad-hoc build)' )"
ls -la "$OUT"
du -sh "$APP" | sed 's/^/app: /'
