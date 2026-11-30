#!/usr/bin/env bash
# Compila el inyector de Android e instala el mapeador en ~/.local
set -euo pipefail
cd "$(dirname "$0")"
SRC="$PWD"
DEST="$HOME/.local/share/ffmapper"
BUILD_TOOLS="${BUILD_TOOLS:-$(ls -d /opt/android-sdk/build-tools/* 2>/dev/null | sort -V | tail -1)}"
D8="$(command -v d8 || echo "$BUILD_TOOLS/d8")"

echo "→ Compilando inyector (Java → dex)…"
rm -rf android/build && mkdir -p android/build
javac --release 11 -nowarn -d android/build android/FFInject.java
"$D8" --min-api 30 --output android/build android/build/*.class
cp android/build/classes.dex ffmapper/ffmapper.dex
cp kwin/ffmapper-focus.js ffmapper/ffmapper-focus.js

echo "→ Instalando en $DEST"
rm -rf "$DEST" && mkdir -p "$DEST"
cp -r ffmapper "$DEST/"
find "$DEST" -name __pycache__ -prune -exec rm -rf {} +

mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/ffmapper" <<SH
#!/bin/sh
cd "$DEST" && exec python3 -m ffmapper "\$@"
SH
chmod +x "$HOME/.local/bin/ffmapper"

ICON="$(grep -l 'X-Droidloom-Package=com.dts.freefireth' "$HOME"/.local/share/applications/droidloom-*.desktop 2>/dev/null | head -1 | xargs -r grep -m1 '^Icon=' | cut -d= -f2)"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/ffmapper-freefire.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=Free Fire (Mapeador)
Comment=Free Fire en Droidloom con controles de teclado y ratón
Exec=$HOME/.local/bin/ffmapper
Icon=${ICON:-input-gaming}
Terminal=false
Categories=Game;
StartupWMClass=com.dts.freefireth
Actions=edit;quit;

[Desktop Action edit]
Name=Editar controles
Exec=$HOME/.local/bin/ffmapper --edit

[Desktop Action quit]
Name=Cerrar mapeador
Exec=$HOME/.local/bin/ffmapper --quit
DESK
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true
echo "✔ Listo. Abre «Free Fire (Mapeador)» desde el menú, o ejecuta: ffmapper"
