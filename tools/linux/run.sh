#!/bin/sh
# MiqiPet on Linux from a Mac (or any machine with Docker): a container with an X display (Xvfb), a
# compositing window manager and a system tray. The checkout is mounted at /src; the Linux virtualenv,
# the build and the app's config live in Docker volumes, so nothing Linux lands in the checkout
# (except build/miqipet-plugin, the same snapshot every platform makes).
#
#   tools/linux/run.sh app [args]     uv run app.py in the container; a screenshot in build/linux/desktop.png
#   tools/linux/run.sh smoke          tools/smoke_linux.py against the checkout (python app.py)
#   tools/linux/run.sh build          tools/release_linux.py, then the smoke test against the build;
#                                     the zip lands in build/out/ (this machine's architecture)
#   tools/linux/run.sh shell          a shell in the container, the desktop running
#
# The container has no screen to look at: the smoke test's screenshots are in build/linux/smoke/.
set -eu
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
IMAGE=miqipet-linux
# MIQIPET_APT_MIRROR=http://mirrors.tuna.tsinghua.edu.cn, MIQIPET_PIP_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple:
# mirrors for building the image and (the second) for uv inside it
docker build -q -t "$IMAGE" --build-arg APT_MIRROR="${MIQIPET_APT_MIRROR:-}" --build-arg PIP_INDEX="${MIQIPET_PIP_INDEX:-}" \
  "$ROOT/tools/linux" >/dev/null
mkdir -p "$ROOT/build/linux" "$ROOT/build/out"
MODE=${1:-app}
[ $# -gt 0 ] && shift
# the container has no Arduino libraries for tools/build.py --check: run that on the Mac (tools/release.sh does)
EXTRA=
[ "$MODE" = build ] && EXTRA=--skip-check
exec docker run --rm -i $([ -t 0 ] && echo -t) --shm-size=1g \
  -v "$ROOT":/src -v miqipet-linux-venv:/opt/venv -v miqipet-linux-python:/opt/python \
  -v miqipet-linux-build:/build -v miqipet-linux-cache:/root/.cache \
  -e MIQIPET_BUILD_DIR=/build -e UV_DEFAULT_INDEX="${MIQIPET_PIP_INDEX:-}" -e MIQIPET_NO_COMPOSITOR="${MIQIPET_NO_COMPOSITOR:-}" -e MIQIPET_SERVER="${MIQIPET_SERVER:-}" -e MIQIPET_SMOKE_ARGS="${MIQIPET_SMOKE_ARGS:-}" \
  "$IMAGE" sh /src/tools/linux/session.sh "$MODE" $EXTRA "$@"
