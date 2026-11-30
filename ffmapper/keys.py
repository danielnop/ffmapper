"""Nombres de teclas: códigos evdev <-> nombres legibles."""
from evdev import ecodes

# Pseudo-teclas para la rueda del ratón
WHEEL_UP = "WHEEL_UP"
WHEEL_DOWN = "WHEEL_DOWN"

MOUSE_BUTTONS = {"BTN_LEFT", "BTN_RIGHT", "BTN_MIDDLE", "BTN_SIDE", "BTN_EXTRA", WHEEL_UP, WHEEL_DOWN}

_FRIENDLY = {
    "KEY_SPACE": "Espacio", "KEY_LEFTSHIFT": "Shift", "KEY_RIGHTSHIFT": "Shift D",
    "KEY_LEFTCTRL": "Ctrl", "KEY_RIGHTCTRL": "Ctrl D", "KEY_LEFTALT": "Alt", "KEY_RIGHTALT": "AltGr",
    "KEY_TAB": "Tab", "KEY_ENTER": "Enter", "KEY_ESC": "Esc", "KEY_BACKSPACE": "Retroceso",
    "KEY_CAPSLOCK": "Bloq", "KEY_GRAVE": "º", "KEY_MINUS": "'", "KEY_EQUAL": "¡",
    "KEY_LEFTBRACE": "`", "KEY_RIGHTBRACE": "+", "KEY_SEMICOLON": "Ñ", "KEY_APOSTROPHE": "´",
    "KEY_BACKSLASH": "Ç", "KEY_COMMA": ",", "KEY_DOT": ".", "KEY_SLASH": "-", "KEY_102ND": "<",
    "KEY_UP": "↑", "KEY_DOWN": "↓", "KEY_LEFT": "←", "KEY_RIGHT": "→",
    "KEY_INSERT": "Ins", "KEY_DELETE": "Supr", "KEY_HOME": "Inicio", "KEY_END": "Fin",
    "KEY_PAGEUP": "RePág", "KEY_PAGEDOWN": "AvPág",
    "BTN_LEFT": "Clic Izq", "BTN_RIGHT": "Clic Der", "BTN_MIDDLE": "Clic Medio",
    "BTN_SIDE": "Ratón 4", "BTN_EXTRA": "Ratón 5",
    WHEEL_UP: "Rueda ↑", WHEEL_DOWN: "Rueda ↓",
}


def code_of(name):
    """Nombre -> código evdev (int) o None. Las pseudo-teclas de rueda devuelven None."""
    if not name or name in (WHEEL_UP, WHEEL_DOWN):
        return None
    return ecodes.ecodes.get(name)


def name_of(code):
    """Código evdev -> nombre canónico ('KEY_A', 'BTN_LEFT', ...)."""
    n = ecodes.KEY.get(code) or ecodes.BTN.get(code)
    if isinstance(n, (list, tuple)):
        # algunos códigos tienen alias; preferimos KEY_/BTN_ más corto
        n = sorted(n, key=len)[0]
    return n or f"KEY_{code}"


def label(name):
    if not name:
        return "?"
    if name in _FRIENDLY:
        return _FRIENDLY[name]
    if name.startswith("KEY_KP"):
        return "Num " + name[6:]
    if name.startswith("KEY_"):
        return name[4:].capitalize() if len(name) > 5 else name[4:]
    if name.startswith("BTN_"):
        return name[4:].capitalize()
    return name
