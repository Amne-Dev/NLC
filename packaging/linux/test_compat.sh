#!/usr/bin/env bash
# Run only in a disposable CI container.
set -euo pipefail
case "$1" in
  ubuntu|debian)
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
      python3 ca-certificates xvfb fonts-dejavu-core libfontconfig1 libxkbcommon-x11-0 \
      libx11-xcb1 libxi6 libxrandr2 libxcursor1 libxinerama1 libgl1 libegl1 libwayland-client0 ;;
  fedora)
    dnf install -y python3 ca-certificates xorg-x11-server-Xvfb dejavu-sans-fonts \
      fontconfig libxkbcommon-x11 libX11-xcb libXi libXrandr libXcursor libXinerama libglvnd-glx libglvnd-egl libwayland-client ;;
  arch)
    pacman -Syu --needed --noconfirm python ca-certificates xorg-server-xvfb ttf-dejavu \
      fontconfig libxkbcommon-x11 libx11 libxi libxrandr libxcursor libxinerama libglvnd wayland ;;
  *) exit 2 ;;
esac
export DISPLAY=:93
Xvfb "$DISPLAY" -screen 0 1280x800x24 -nolisten tcp &
xvfb=$!
trap 'kill "$xvfb"' EXIT
for i in {1..50}; do
    [[ -S /tmp/.X11-unix/X93 ]] && break
    sleep 0.1
done
chmod +x NewLauncher-*-x86_64.AppImage
python3 scripts/linux_smoke.py NewLauncher-*-x86_64.AppImage

# Exercise a real Wayland socket without an XWayland fallback.
if [[ "$1" == ubuntu ]]; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends weston wl-clipboard
    export XDG_RUNTIME_DIR="$(mktemp -d)" WAYLAND_DISPLAY=wayland-nlc
    unset DISPLAY
    weston --backend=headless-backend.so --socket="$WAYLAND_DISPLAY" --idle-time=0 &
    compositor=$!
    for i in {1..100}; do
        [[ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]] && break
        sleep 0.1
    done
    [[ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ]]
    python3 scripts/linux_smoke.py NewLauncher-*-x86_64.AppImage
    kill "$compositor"
fi
