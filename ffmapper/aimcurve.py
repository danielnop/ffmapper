"""Ajustes del ratón al apuntar: velocidad, sensibilidad X/Y, zona muerta y aceleración.

Con la aceleración apagada la relación es lineal: el mismo recorrido del ratón mueve
siempre lo mismo. evdev entrega el movimiento sin la aceleración de KDE.
"""
import math

IDLE_RESET = 0.15          # s sin moverse para que la zona muerta vuelva a contar
ACCEL_LOW, ACCEL_HIGH = 0.5, 4.0   # unidades del ratón por ms: donde empieza y donde llega al máximo


class AimCurve:
    def __init__(self):
        self.reset()

    def reset(self):
        self.last = None
        self.hx = self.hy = 0.0    # movimiento retenido por la zona muerta
        self.moving = False

    def apply(self, dx, dy, aim, now):
        """Informe del ratón (unidades) -> movimiento de la mira (px de Android)."""
        dt = None if self.last is None else now - self.last
        self.last = now
        if dt is None or dt > IDLE_RESET:
            self.moving = False
            self.hx = self.hy = 0.0
        dead = aim.get("aim_deadzone", 0.0)
        if dead > 0 and not self.moving:
            self.hx += dx
            self.hy += dy
            if math.hypot(self.hx, self.hy) < dead:
                return 0.0, 0.0
            dx, dy = self.hx, self.hy      # al superarla se entrega entero: sólo filtra el temblor
            self.hx = self.hy = 0.0
        self.moving = True
        gain = aim.get("aim_speed", 1.0)
        if aim.get("accel", False) and dt and dt <= IDLE_RESET:
            speed = math.hypot(dx, dy) / max(dt * 1000.0, 0.5)
            k = min(1.0, max(0.0, (speed - ACCEL_LOW) / (ACCEL_HIGH - ACCEL_LOW)))
            gain *= 1.0 + aim.get("accel_strength", 0.5) * k
        return dx * gain * aim.get("sens_x", 1.0), dy * gain * aim.get("sens_y", 1.0)
