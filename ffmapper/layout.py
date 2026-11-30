"""Adapta a otras pantallas las posiciones del HUD medidas en 1366x768.

Con la misma proporción (16:9) la posición relativa no cambia. Con otra, se supone que cada botón
mantiene su distancia (escalada) al borde más cercano, como suelen hacer los juegos. Es un punto de
partida: no está medido en Free Fire, y además cada jugador puede tener su propio HUD.
"""
BASE_W, BASE_H = 1366, 768
TOP_AREA = 300      # por encima de esta altura (en 768), el botón va pegado al borde de arriba


def unit(w, h):
    """Cuánto mide en esta pantalla un píxel de la de referencia."""
    return min(w / BASE_W, h / BASE_H)


def same_shape(w, h):
    """¿Es 16:9? 1366x768 no es 16:9 exacto: las diferencias de menos del 1 % no cuentan."""
    return abs(w * BASE_H / (h * BASE_W) - 1) < 0.01


def fraction(x, y, w, h):
    """Píxeles de 1366x768 -> posición relativa (0..1) en una pantalla de w x h."""
    if same_shape(w, h):
        return x / BASE_W, y / BASE_H
    u = unit(w, h)
    px = x * u if x < BASE_W / 2 else w - (BASE_W - x) * u
    py = y * u if y < TOP_AREA else h - (BASE_H - y) * u
    return px / w, py / h
