#!/usr/bin/env bash
# Prueba el editor en una sesión virtual de KWin (no aparece nada en tu pantalla).
set -euo pipefail
cd "$(dirname "$0")/.."
RT="$(mktemp -d)"
trap 'rm -rf "$RT"' EXIT
chmod 700 "$RT"
LAYER="$(ls /usr/lib/libgtk4-layer-shell.so /usr/lib64/libgtk4-layer-shell.so /usr/lib/*/libgtk4-layer-shell.so 2>/dev/null | head -1)" || true
cat > "$RT/test.sh" <<SH
#!/bin/sh
env LD_PRELOAD="$LAYER" GDK_BACKEND=wayland FFMAPPER_GUI_TEST=1 python3 -W ignore -m unittest -v tests.test_overlay > "$RT/out" 2>&1
echo \$? > "$RT/code"
SH
chmod +x "$RT/test.sh"
env -u DISPLAY -u WAYLAND_DISPLAY XDG_RUNTIME_DIR="$RT" XDG_CONFIG_HOME="$RT/config" XDG_CACHE_HOME="$RT/cache" \
    timeout 100 dbus-run-session -- kwin_wayland --virtual --width 1366 --height 768 --no-lockscreen \
    --socket ffmapper-test --exit-with-session "$RT/test.sh" > "$RT/kwin.log" 2>&1 || true
cat "$RT/out" 2>/dev/null || { echo "La sesión virtual no arrancó:"; tail -20 "$RT/kwin.log"; }
exit "$(cat "$RT/code" 2>/dev/null || echo 1)"
