# A Linux desktop in a container, for trying MiqiPet on Linux from a Mac (or any machine without a
# Linux desktop): Xvfb + a compositing window manager (transparent windows need one) + a system tray.
# tools/linux/run.sh builds and uses it.
FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive LANG=C.UTF-8
# --build-arg APT_MIRROR=http://mirrors.tuna.tsinghua.edu.cn (tools/linux/run.sh: MIQIPET_APT_MIRROR) where
# the Ubuntu archive is slow (http: the base image has no CA certificates yet); PIP_INDEX likewise for PyPI
ARG APT_MIRROR=
ARG PIP_INDEX=
RUN if [ -n "$APT_MIRROR" ]; then sed -i -E "s#https?://(ports|archive|security)\\.ubuntu\\.com#$APT_MIRROR#g" /etc/apt/sources.list.d/ubuntu.sources; fi \
    && echo 'Acquire::Retries "8";' > /etc/apt/apt.conf.d/80retries
# Several layers, so a download that fails half way does not start everything over
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl git python3 python3-pip xz-utils binutils file procps unzip
# the desktop: an X server without a screen, a compositing window manager, a tray, and the smoke test's tools
RUN apt-get update && apt-get install -y --no-install-recommends \
      xvfb xfwm4 stalonetray dbus-x11 x11-utils x11-xserver-utils xdotool imagemagick xterm libnotify-bin
RUN apt-get update && apt-get install -y --no-install-recommends fonts-wqy-microhei
# what Qt 6 (the PySide6 wheels: xcb platform plugin + QtWebEngine) loads from the system;
# .github/workflows/linux.yml installs the same list
RUN apt-get update && apt-get install -y --no-install-recommends \
      libegl1 libgl1 libopengl0 libglib2.0-0t64 libdbus-1-3 libfontconfig1 libfreetype6 \
      libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1 \
      libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xfixes0 libxcb-xinerama0 libxcb-xkb1 \
      libx11-xcb1 libxcomposite1 libxdamage1 libxrandr2 libxtst6 libxi6 libxkbfile1 libxrender1 \
      libnss3 libnspr4 libasound2t64 libgbm1 libdrm2
# the arm64 QtWebEngine wheel links these from the system (a PyInstaller build carries them along)
RUN apt-get update && apt-get install -y --no-install-recommends libminizip1t64 libopus0 libsnappy1v5
# PyInstaller needs the system Python's shared library
RUN apt-get update && apt-get install -y --no-install-recommends libpython3.12t64
# MiqiPet.spec takes the Wayland libraries along from the build machine (QtWebEngine links libwayland-server)
RUN apt-get update && apt-get install -y --no-install-recommends libwayland-server0 libwayland-client0 libwayland-cursor0 libwayland-egl1
# uv from PyPI (ghcr.io and GitHub releases are slow or blocked in some regions)
RUN pip install --break-system-packages --no-cache-dir ${PIP_INDEX:+-i "$PIP_INDEX"} uv
# The project environment lives in the image's volume, not in the mounted checkout (whose .venv is the Mac's)
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_PYTHON_INSTALL_DIR=/opt/python \
    DISPLAY=:99 QT_QPA_PLATFORM=xcb
WORKDIR /src
