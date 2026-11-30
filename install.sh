#!/usr/bin/env bash
# Instala ffmapper para tu usuario (sin root): programa, mapeo para tu pantalla y acceso en el menú.
# Sólo instala el mapeador: Droidloom y Free Fire van aparte.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
DEST="$DATA/ffmapper"
BIN="$HOME/.local/bin/ffmapper"
DESKTOP="$DATA/applications/ffmapper-freefire.desktop"
CONFIG="${XDG_CONFIG_HOME:-$HOME/.config}/ffmapper"
COMPILE=0 UNINSTALL=0 NEW=0 RES=""

usage() {
    cat <<'TXT'
Uso: ./install.sh [opciones]
  --resolucion ANCHOxALTO  usar esta resolución en vez de detectarla (para crear el mapeo)
  --nuevo-mapeo            rehacer el mapeo para tu pantalla (guarda una copia del actual)
  --compilar               compilar el componente de Android (necesita JDK y d8)
  --desinstalar            quitar el programa y el acceso del menú (conserva tu mapeo)
  --ayuda                  mostrar esta ayuda
TXT
}
step() { printf '\n→ %s\n' "$*"; }
warn() { printf '  ⚠ %s\n' "$*"; }
die()  { printf '\n✘ %s\n' "$*" >&2; exit 1; }

refresh_menu() {
    update-desktop-database "$DATA/applications" >/dev/null 2>&1 || true
    local tool
    for tool in kbuildsycoca6 kbuildsycoca5; do
        if command -v "$tool" >/dev/null; then "$tool" >/dev/null 2>&1 || true; return 0; fi
    done
}

mapper_running() {
    gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
        --method org.freedesktop.DBus.NameHasOwner io.ffmapper.Daemon 2>/dev/null | grep -q true
}

check_requirements() {
    local missing=()
    command -v python3 >/dev/null || die "Falta Python 3."
    command -v adb >/dev/null || missing+=("adb (Arch/CachyOS: android-tools)")
    python3 -c 'import evdev' 2>/dev/null || missing+=("evdev para Python (python-evdev)")
    python3 -c 'import cairo' 2>/dev/null || missing+=("pycairo (python-cairo)")
    python3 -c 'import gi' 2>/dev/null || missing+=("PyGObject (python-gobject)")
    python3 -c 'import gi; gi.require_version("Gtk", "4.0")' 2>/dev/null || missing+=("GTK 4 (gtk4)")
    python3 -c 'import gi; gi.require_version("Gtk4LayerShell", "1.0")' 2>/dev/null \
        || missing+=("gtk4-layer-shell")
    if ((${#missing[@]})); then
        printf '  Falta: %s\n' "${missing[@]}" >&2
        die "Instala lo que falta con el gestor de paquetes de tu sistema y repite. No se ha cambiado nada."
    fi
    command -v droidloomctl >/dev/null || warn "No encuentro droidloomctl: instala Droidloom antes de jugar."
    [[ "${XDG_CURRENT_DESKTOP:-}" == *KDE* ]] || warn "Esta sesión no parece KDE Plasma, que es lo que necesita el mapeador."
    local event readable=0
    for event in /dev/input/event*; do if [[ -r "$event" ]]; then readable=1; break; fi; done
    ((readable)) || warn "Tu usuario no puede leer el teclado y el ratón (/dev/input/event*): mira «Permisos» en el README."
    [[ -w /dev/uinput ]] || warn "Tu usuario no puede usar /dev/uinput: mira «Permisos» en el README."
}

# Deja en $1 el componente de Android: el ya compilado o, con --compilar, uno nuevo
prepare_dex() {
    if ((COMPILE)); then
        local d8 tools
        command -v javac >/dev/null || die "Para --compilar hace falta un JDK (javac). No se ha cambiado nada."
        d8="$(command -v d8 || true)"
        if [[ -z "$d8" ]]; then
            tools="${BUILD_TOOLS:-$(printf '%s\n' /opt/android-sdk/build-tools/* | sort -V | tail -1)}"
            d8="$tools/d8"
        fi
        [[ -x "$d8" ]] || die "Para --compilar hace falta d8 (Android SDK Build Tools). No se ha cambiado nada."
        mkdir "$TMP/classes"
        javac --release 11 -nowarn -Xlint:-options -d "$TMP/classes" android/FFInject.java
        "$d8" --min-api 30 --output "$TMP" "$TMP"/classes/*.class
        mv "$TMP/classes.dex" "$1"
    else
        (cd android && sha256sum --check --status prebuilt.sha256) \
            || die "El componente de Android no corresponde a este código. Descarga el repositorio otra vez o usa --compilar."
        cp android/ffmapper.dex "$1"
    fi
}

uninstall() {
    rm -rf "$DEST"
    rm -f "$BIN" "$DESKTOP"
    refresh_menu
    echo "✔ ffmapper desinstalado. Tu mapeo sigue en $CONFIG"
}

while (($#)); do
    case "$1" in
        --resolucion) [[ $# -ge 2 ]] || die "--resolucion necesita un valor, por ejemplo 1920x1080."; RES="$2"; shift ;;
        --resolucion=*) RES="${1#*=}" ;;
        --nuevo-mapeo) NEW=1 ;;
        --compilar) COMPILE=1 ;;
        --desinstalar) UNINSTALL=1 ;;
        --ayuda|-h|--help) usage; exit 0 ;;
        *) usage >&2; die "Opción desconocida: $1" ;;
    esac
    shift
done

[[ $EUID -ne 0 ]] || die "No lo ejecutes con sudo ni como root: se instala sólo para tu usuario."
if mapper_running; then die "El mapeador está abierto. Cierra Free Fire y ejecuta «ffmapper --quit». No se ha cambiado nada."; fi
if ((UNINSTALL)); then uninstall; exit 0; fi

step "Comprobando requisitos"
check_requirements

mkdir -p "$DATA"
TMP="$(mktemp -d "$DATA/.ffmapper-instalar.XXXXXX")"      # mismo disco que el destino: cambio rápido y seguro
trap 'rm -rf "$TMP"' EXIT

step "Preparando el programa"
cp -r ffmapper "$TMP/ffmapper"
find "$TMP/ffmapper" -name __pycache__ -prune -exec rm -rf {} +
cp kwin/ffmapper-focus.js "$TMP/ffmapper/ffmapper-focus.js"
prepare_dex "$TMP/ffmapper/ffmapper.dex"

step "Detectando tu pantalla"
args=()
if ((NEW)); then args+=(--nuevo-mapeo); fi
# se elige antes de instalar: si falla, no se ha cambiado nada
out="$(PYTHONPATH="$TMP" PYTHONDONTWRITEBYTECODE=1 python3 -m ffmapper.screen "${args[@]}" \
    ${RES:+--resolucion "$RES"} --solo-comprobar </dev/null)" || {
    [[ -n "$out" ]] && printf '%s\n' "$out"
    if [[ -t 0 ]]; then
        read -r -p "  Resolución de la pantalla donde jugarás (ej. 1920x1080): " RES
        out="$(PYTHONPATH="$TMP" PYTHONDONTWRITEBYTECODE=1 python3 -m ffmapper.screen "${args[@]}" \
            --resolucion "$RES" --solo-comprobar)" || die "Resolución no válida. No se ha cambiado nada."
    else
        die "No se pudo elegir la resolución. No se ha cambiado nada."
    fi
}
printf '%s\n' "$out" | grep -v '^RESOLUCION=' || true
RES="$(printf '%s\n' "$out" | sed -n 's/^RESOLUCION=//p')"

step "Instalando en $DEST"
mkdir "$TMP/new"
mv "$TMP/ffmapper" "$TMP/new/ffmapper"
if [[ -e "$DEST" ]]; then mv "$DEST" "$TMP/old"; fi
if ! mv "$TMP/new" "$DEST"; then
    if [[ -e "$TMP/old" ]]; then mv "$TMP/old" "$DEST"; fi
    die "No se pudo instalar: se conserva la versión anterior."
fi
if [[ -n "$RES" ]]; then
    PYTHONPATH="$DEST" PYTHONDONTWRITEBYTECODE=1 python3 -m ffmapper.screen "${args[@]}" --resolucion "$RES"
fi

mkdir -p "$(dirname "$BIN")" "$(dirname "$DESKTOP")"
printf '#!/bin/sh\ncd %q && exec python3 -m ffmapper "$@"\n' "$DEST" > "$BIN"
chmod +x "$BIN"

step "Añadiendo el acceso al menú de aplicaciones"
# el icono de Free Fire que creó Droidloom; si aún no está, uno genérico
icon=""
for f in "$DATA"/applications/droidloom-*.desktop; do
    if [[ -f "$f" ]] && grep -q '^X-Droidloom-Package=com\.dts\.freefireth$' "$f"; then
        icon="$(sed -n 's/^Icon=//p' "$f" | head -1)"
        break
    fi
done
cat > "$DESKTOP" <<DESK
[Desktop Entry]
Type=Application
Name=Free Fire (Mapeador)
Comment=Free Fire en Droidloom con controles de teclado y ratón
Exec="$BIN"
Icon=${icon:-input-gaming}
Terminal=false
Categories=Game;
StartupWMClass=com.dts.freefireth
Actions=edit;quit;

[Desktop Action edit]
Name=Editar controles
Exec="$BIN" --edit

[Desktop Action quit]
Name=Cerrar mapeador
Exec="$BIN" --quit
DESK
refresh_menu

printf '\n✔ Listo. Abre «Free Fire (Mapeador)» desde el menú de aplicaciones (sección Juegos).\n'
