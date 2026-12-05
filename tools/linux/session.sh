#!/bin/sh
# Starts a small X desktop (Xvfb, xfwm4 with its compositor, a system tray, a D-Bus session), then
# does what was asked in it. Used inside the container of tools/linux/run.sh and by
# .github/workflows/linux.yml on the runner.
#
#   session.sh app [args]        uv run app.py; a screenshot of the desktop after a moment
#   session.sh smoke [args]      tools/smoke_linux.py --checkout
#   session.sh build [args]      tools/release_linux.py [args], then the smoke test against the build and its zip
#   session.sh smoke-build       the smoke test against an existing build
#   session.sh shell
# MIQIPET_BUILD_DIR: where the build goes (default build/). MIQIPET_NO_COMPOSITOR=1: no compositing.
# MIQIPET_SMOKE_ARGS: more arguments for the smoke test after a build (the workflow's --agents).
set -u
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
MODE=${1:-app}
[ $# -gt 0 ] && shift
BUILD=${MIQIPET_BUILD_DIR:-$ROOT/build}
SHOTS=$ROOT/build/linux
mkdir -p "$SHOTS"
[ -n "${MIQIPET_SERVER:-}" ] || unset MIQIPET_SERVER
[ -n "${UV_DEFAULT_INDEX:-}" ] || unset UV_DEFAULT_INDEX
# dbus-launch (below) needs a machine id: a container has none
if [ ! -s /etc/machine-id ] && [ "$(id -u)" = 0 ]; then dbus-uuidgen > /etc/machine-id; fi
export DISPLAY=${MIQIPET_DISPLAY:-:99}
Xvfb "$DISPLAY" -screen 0 1600x1000x24 -nolisten tcp >/tmp/xvfb.log 2>&1 &
i=0
until xdpyinfo >/dev/null 2>&1; do
  i=$((i + 1)); [ "$i" -gt 100 ] && { echo "Xvfb did not start"; cat /tmp/xvfb.log; exit 1; }
  sleep 0.1
done
eval "$(dbus-launch --sh-syntax)"
xsetroot -solid '#2b3a55'
if [ -z "${MIQIPET_NO_COMPOSITOR:-}" ]; then COMPOSITOR=on; else COMPOSITOR=off; fi
xfwm4 --compositor=$COMPOSITOR >/tmp/xfwm4.log 2>&1 &
sleep 1
stalonetray --geometry 4x1+1400+0 --icon-size 24 --background '#222222' >/tmp/tray.log 2>&1 &
sleep 0.5
cd "$ROOT"
case "$MODE" in
  shell) exec bash ;;
  app)
    uv run app.py "$@" &
    APP=$!
    sleep "${MIQIPET_SHOT_AFTER:-15}"
    import -window root "$SHOTS/desktop.png" && echo "screenshot: build/linux/desktop.png"
    wait "$APP" ;;
  smoke)
    uv run python tools/smoke_linux.py --checkout --out "$SHOTS/smoke" "$@" ;;
  build)
    VERSION=$(cat "$ROOT/VERSION")
    uv run tools/release_linux.py "$@" || exit 1
    if [ "$BUILD" != "$ROOT/build" ]; then
      # this version's zip(s) and their lines only: the volume also holds older builds
      mkdir -p "$ROOT/build/out"
      SUMS=$ROOT/build/out/SHA256SUMS.linux
      touch "$SUMS"
      grep "  MiqiPet-$VERSION-linux-" "$BUILD/out/SHA256SUMS.linux" | while read -r digest name; do
        cp "$BUILD/out/$name" "$ROOT/build/out/"
        grep -v "  $name\$" "$SUMS" > "$SUMS.new" || true
        echo "$digest  $name" >> "$SUMS.new"
        mv "$SUMS.new" "$SUMS"
      done
    fi
    ZIP=$(ls "$BUILD"/out/MiqiPet-"$VERSION"-linux-*.zip | head -1)
    uv run python tools/smoke_linux.py "$BUILD/dist/MiqiPet" --zip "$ZIP" --out "$SHOTS/smoke" ${MIQIPET_SMOKE_ARGS:-} ;;
  smoke-build)
    uv run python tools/smoke_linux.py "$BUILD/dist/MiqiPet" --out "$SHOTS/smoke" "$@" ;;
  *) echo "unknown mode $MODE"; exit 2 ;;
esac
