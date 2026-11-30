"""Perfil de controles: tipos, valores por defecto y guardado en JSON.

Las posiciones se guardan normalizadas (0..1) respecto a la ventana del juego,
así funcionan aunque cambie la resolución. Los radios son fracción de la altura.
"""
import copy
import json
import os
import shutil
import uuid

from . import layout

CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "ffmapper")
PROFILE_PATH = os.path.join(CONFIG_DIR, "freefire.json")

VERSION = 3

# Qué mueve la mira mientras se dispara (los números son los de FFInject.java)
FIRE_MODES = {"handoff": 0, "button": 1, "independent": 2}
FIRE_MODE_NAMES = {
    "independent": "Independiente (el botón no se mueve)",
    "handoff": "Cámara y, en su límite, el botón",
    "button": "Arrastrar siempre el botón",
}
DEFAULT_FIRE_MODE = "independent"

# Aceleración horizontal propia de Free Fire (medida, por píxel a 1366 de ancho). 0 = no compensar
GAME_ACCEL = 0.012

TYPE_NAMES = {
    "tap": "Toque",
    "repeat": "Toque repetido",
    "dpad": "D-pad",
    "aim": "Apuntar, mover y disparar",
    "freelook": "Mirada libre",
    "swipe": "Deslizar",
}

TYPE_DESCRIPTIONS = {
    "tap": "Toca un punto mientras mantienes la tecla.",
    "repeat": "Toca repetidamente (ideal para disparo rápido).",
    "dpad": "Joystick de movimiento con 4 teclas.",
    "aim": "Bloquea el ratón para mover la cámara; clic izq. dispara.",
    "freelook": "Mantén la tecla y mueve el ratón para mirar alrededor.",
    "swipe": "Desliza en 4 direcciones desde un punto.",
}


def _id():
    return uuid.uuid4().hex[:8]


def new_control(kind, x=0.5, y=0.5):
    c = {"id": _id(), "type": kind, "x": x, "y": y}
    if kind == "tap":
        c.update(key="")
    elif kind == "repeat":
        c.update(key="", count=5, until_release=True, interval_ms=70)
    elif kind == "dpad":
        c.update(up="KEY_W", down="KEY_S", left="KEY_A", right="KEY_D",
                 mod1="", radius=0.11, radius1=0.06, deadzone=0.0, activation_ms=25)
    elif kind == "aim":
        c.update(toggle="KEY_LEFTALT", suspend="", sens_x=1.0, sens_y=1.0,
                 reset_radius=0.4, cam_cx=770 / 1366, cam_cy=250 / 768, cam_w=150 / 1366, cam_h=190 / 768, fire_left_click=True, fire_mode=DEFAULT_FIRE_MODE,
                 aim_speed=1.0, game_accel=GAME_ACCEL, aim_deadzone=0.0, accel=False, accel_strength=0.5, fire_x=0.86, fire_y=0.62,
                 crosshair=False, crosshair_color="#ff3b3b", crosshair_size=18)
    elif kind == "freelook":
        c.update(key="", sens=1.0)
    elif kind == "swipe":
        c.update(up="", down="", left="", right="", radius=0.12, duration_ms=120, hold=False)
    return c


def default_profile(w=layout.BASE_W, h=layout.BASE_H):
    """Distribución de partida para una pantalla de w x h, calibrada con un HUD personalizado a 1366x768.
    Si tu HUD es distinto, mueve los controles con 'Editar' (tecla /)."""
    def at(x, y):
        return layout.fraction(x, y, w, h)

    def _tap(key, x, y):
        c = new_control("tap", *at(x, y))
        c["key"] = key
        return c

    aim = new_control("aim", 680 / 1366, 250 / 768)       # centro de la zona sin botones (cielo)
    aim["fire_x"], aim["fire_y"] = at(1157, 557)          # botón de disparo derecho
    dpad = new_control("dpad", *at(228, 578))
    dpad["radius"] = 0.108
    if not layout.same_shape(w, h):                       # los radios son fracción de la altura
        k = layout.unit(w, h) * layout.BASE_H / h
        dpad["radius"], dpad["radius1"] = dpad["radius"] * k, dpad["radius1"] * k
    controls = [
        dpad,
        aim,
        _tap("BTN_RIGHT", 1313, 412),    # mira / scope
        _tap("KEY_SPACE", 1313, 530),    # saltar
        _tap("KEY_C", 1281, 683),        # agacharse
        _tap("KEY_Z", 1121, 708),        # tumbarse
        _tap("KEY_F", 967, 375),         # recoger / interactuar
        _tap("KEY_Q", 860, 485),         # pared gloo
        _tap("KEY_E", 980, 672),         # habilidad
        _tap("KEY_X", 976, 512),         # curación (corazón +)
        _tap("KEY_G", 68, 568),          # granada
        _tap("KEY_H", 70, 495),          # botiquín
        _tap("KEY_TAB", 68, 410),        # mochila
        _tap("KEY_1", 1150, 160),        # arma 1
        _tap("KEY_2", 1240, 160),        # arma 2
        _tap("KEY_3", 1320, 160),        # cuerpo a cuerpo
        _tap("KEY_M", 107, 100),         # mapa
        _tap("KEY_V", 227, 328),         # correr
    ]
    return {
        "version": VERSION,
        "diagnostics": False,
        "hint_opacity": 0.65,
        "show_hints": True,
        "edit_button": {"x": 0.5, "y": 0.012},
        "controls": controls,
    }


def migrate(p):
    """Adapta un perfil antiguo sin tocar posiciones, teclas ni sensibilidad. True si cambió."""
    if p.get("version", 1) >= VERSION:
        return False
    for c in p["controls"]:
        if c.get("type") == "aim":
            # v1: "fire_button_aims" = arrastrar siempre el botón; "fire_drag" ya no se usaba
            always_button = c.pop("fire_button_aims", False)
            c.pop("fire_drag", None)
            c.setdefault("fire_mode", "button" if always_button else DEFAULT_FIRE_MODE)
            # v3: la mira roja tapaba la del juego; se puede volver a activar en el editor
            c["crosshair"] = False
    p["version"] = VERSION
    return True


def load_profile():
    try:
        with open(PROFILE_PATH) as f:
            p = json.load(f)
        if isinstance(p, dict) and isinstance(p.get("controls"), list):
            old_version = p.get("version", 1)
            if migrate(p):
                backup = f"{PROFILE_PATH}.v{old_version}.bak"
                if not os.path.exists(backup):
                    shutil.copy2(PROFILE_PATH, backup)
            base = default_profile()
            for k, v in base.items():
                p.setdefault(k, v)
            # completar campos nuevos en controles antiguos
            for c in p["controls"]:
                tmpl = new_control(c.get("type", "tap"))
                for k, v in tmpl.items():
                    c.setdefault(k, v)
            return p
    except FileNotFoundError:
        pass
    except Exception as e:  # perfil corrupto: no perder el archivo
        try:
            os.replace(PROFILE_PATH, PROFILE_PATH + ".roto")
        except OSError:
            pass
        print("Perfil inválido, usando el predeterminado:", e)
    return default_profile()


def save_profile(p):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    tmp = PROFILE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(p, f, indent=2, ensure_ascii=False)
    os.replace(tmp, PROFILE_PATH)


def clone(p):
    return copy.deepcopy(p)
