"""Detecta la resolución de la pantalla y crea el primer perfil. Lo usa install.sh."""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

from . import layout
from . import profile as P

SIDEWAYS = (2, 8, 32, 128)      # giros de 90° y 270° en KScreen (con y sin espejo)


def parse_size(text):
    """'1920x1080' -> (1920, 1080). ValueError si no es una resolución horizontal razonable."""
    m = re.fullmatch(r"\s*(\d{3,5})\s*[xX×]\s*(\d{3,5})\s*", text)
    if not m:
        raise ValueError("escríbela como ANCHOxALTO, por ejemplo 1920x1080")
    w, h = int(m[1]), int(m[2])
    if w <= h:
        raise ValueError("Free Fire se juega en horizontal: el ancho debe ser mayor que el alto")
    return w, h


def kde_screens(text):
    """Pantallas activas en la salida de `kscreen-doctor -j`, la principal primero: [(nombre, w, h)]."""
    found = []
    for o in json.loads(text).get("outputs", []):
        if not (o.get("enabled") and o.get("connected")):
            continue
        mode = next((m for m in o.get("modes", []) if m.get("id") == o.get("currentModeId")), None)
        if not mode:
            continue
        # el modo son píxeles reales: la escala de KDE (125 %, 150 %...) no cambia la proporción
        w, h = mode["size"]["width"], mode["size"]["height"]
        if o.get("rotation") in SIDEWAYS:
            w, h = h, w
        found.append((o.get("priority") or 999, o.get("name", "?"), w, h))
    return [s[1:] for s in sorted(found, key=lambda s: s[0])]


def detect():
    """[(nombre, w, h)], la principal primero. Vacío si no se puede saber con seguridad."""
    try:
        r = subprocess.run(["kscreen-doctor", "-j"], capture_output=True, text=True, timeout=10)
        screens = kde_screens(r.stdout) if r.returncode == 0 else []
        if screens:
            return screens
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        pass
    # Sin KDE: lo que dice el kernel. Es la resolución recomendada, no siempre la que se usa, y con
    # varias pantallas no se sabe cuál es la principal.
    found = []
    for status in glob.glob("/sys/class/drm/card*-*/status"):
        try:
            with open(status) as f:
                if f.read().strip() != "connected":
                    continue
            with open(os.path.join(os.path.dirname(status), "modes")) as f:
                found.append((os.path.basename(os.path.dirname(status)), *parse_size(f.readline())))
        except (OSError, ValueError):
            continue
    return found if len(found) == 1 else []


def choose(wanted):
    """Resolución con la que preparar el mapeo."""
    if wanted:
        return parse_size(wanted)
    screens = detect()
    for i, (name, w, h) in enumerate(screens):
        print(f"  Pantalla {name}: {w}x{h}" + (" (principal)" if i == 0 and len(screens) > 1 else ""))
    if screens and screens[0][1] > screens[0][2]:
        return screens[0][1:]
    print("  La pantalla principal está en vertical." if screens else "  No pude detectar la pantalla.")
    raise ValueError("indica la resolución, por ejemplo: ./install.sh --resolucion 1920x1080")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python3 -m ffmapper.screen")
    ap.add_argument("--resolucion", metavar="ANCHOxALTO")
    ap.add_argument("--nuevo-mapeo", action="store_true", help="sustituir el perfil (guarda una copia del anterior)")
    ap.add_argument("--solo-comprobar", action="store_true", help="no crear ni cambiar el perfil")
    a = ap.parse_args(argv)
    exists = os.path.lexists(P.PROFILE_PATH)
    if exists and not a.nuevo_mapeo:
        print("  Ya tienes un perfil: no se cambia (para rehacerlo: ./install.sh --nuevo-mapeo)")
        return 0
    try:
        w, h = choose(a.resolucion)
    except ValueError as e:
        print("  Resolución:", e, file=sys.stderr)
        return 1
    if a.solo_comprobar:
        print(f"RESOLUCION={w}x{h}")
        return 0
    if exists:
        backup = f"{P.PROFILE_PATH}.{time.strftime('%Y%m%d-%H%M%S')}.bak"
        shutil.copy2(P.PROFILE_PATH, backup)
        print("  Copia del perfil anterior:", backup)
    P.save_profile(P.default_profile(w, h))
    print(f"  Mapeo preparado para {w}x{h}.")
    if not layout.same_shape(w, h):
        print("  Tu pantalla no es 16:9: las posiciones son aproximadas.")
    print("  Abre el juego y pulsa / para colocar cada control sobre su botón.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
