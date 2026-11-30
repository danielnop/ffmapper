"""Ratón: disparo, cámara, botones asignados y clics normales sobre el juego."""
import time

from evdev import ecodes as E

from . import keys as K
from . import profile as P
from .fingers import PID_MOUSE

CAM_TICK_MS = 1        # la mirada libre se entrega a ritmo fijo (~1000 Hz), repartida de forma
                       # uniforme hasta el siguiente informe del ratón (ver cam_tick)


class MouseMixin:
    # ---- clics del ratón -> toques (fuera del modo disparo)
    def mouse_touch(self, what, x, y):
        with self.lock:
            if self.DEBUG and what != "move":
                self.log(f"DBG clic ratón {what} ({x:.0f},{y:.0f})")
            if what == "down":
                if self.mouse_should_grab():
                    return         # en modo disparo el cursor está fijo y oculto: nunca toca el juego
                if self.mouse_touch_down:
                    self.inj.up(PID_MOUSE)
                self.inj.down(PID_MOUSE, x, y)
                self.mouse_touch_down = True
            elif what == "move" and self.mouse_touch_down:
                self.inj.move(PID_MOUSE, x, y)
            elif what == "up" and self.mouse_touch_down:
                self.inj.up(PID_MOUSE)
                self.mouse_touch_down = False
                self.inj.ime_watch()   # un clic puede abrir el chat

    def mouse_scroll(self, x, y, dy):
        """Rueda = deslizar el dedo (los menús del juego se desplazan arrastrando)."""
        with self.lock:
            if self.mouse_touch_down or self.mouse_should_grab():
                return
            dist = -dy * 90
            y1 = min(max(y + dist, 10), self.AH - 10)
            self.inj.down(PID_MOUSE, x, y)
            self.mouse_touch_down = True
            for i in range(1, 7):
                self.later(12 * i, self.inj.move, PID_MOUSE, x, y + (y1 - y) * i / 6)

            def lift():
                self.inj.up(PID_MOUSE)
                self.mouse_touch_down = False
            self.later(12 * 6 + 40, lift)

    # ---- modo disparo
    def handle_mouse(self, dv, ev):
        # el ratón sólo está capturado en modo disparo: nada se reenvía
        if ev.type == E.EV_KEY:
            if ev.value == 1:
                dv.consumed.add(ev.code)
                self.mouse_button(dv, ev.code, True, "clic físico")
            elif ev.value == 0:            # soltar se atiende siempre, también en suspensión
                dv.consumed.discard(ev.code)
                self.mouse_button(dv, ev.code, False, "clic soltado", by_user=True)
            return
        if not self.mouse_should_grab():
            self.rep_dx = self.rep_dy = 0.0
            return
        aim = self.aim_ctrl()
        if ev.type == E.EV_REL:
            if ev.code == E.REL_X:
                self.rep_dx += ev.value
            elif ev.code == E.REL_Y:
                self.rep_dy += ev.value
            elif ev.code == E.REL_WHEEL:
                name = K.WHEEL_UP if ev.value > 0 else K.WHEEL_DOWN
                for c, role in self.index.get(name, []):
                    if role == "tap":
                        self.quick_tap(c)
        elif ev.type == E.EV_SYN and ev.code == E.SYN_REPORT and (self.rep_dx or self.rep_dy):
            # informe completo del ratón: medir su frecuencia y repartirlo hasta el próximo
            now = time.monotonic()
            dt = now - self.rep_last
            if 0.0005 < dt < 0.03:
                self.rep_interval = min(0.02, max(0.001, self.rep_interval * 0.8 + dt * 0.2))
            self.rep_last = now
            self.last_input = now
            if not self.freelook_ctrl and aim:
                dx, dy = self.curve.apply(self.rep_dx, self.rep_dy, aim, now)
                self.rep_dx = self.rep_dy = 0.0
                if dx or dy:
                    self.inj.cam_report(dx, dy)
                return
            self.acc_dx += self.rep_dx
            self.acc_dy += self.rep_dy
            self.rep_dx = self.rep_dy = 0.0
            self.spread_end = now + self.rep_interval
            if not self.flush_pending:
                self.flush_pending = True
                self.tick_last = now
                self.later(CAM_TICK_MS, self.cam_tick)

    def mouse_button(self, dv, code, down, why, by_user=False):
        name = K.name_of(code)
        aim = self.aim_ctrl()
        if name == "BTN_LEFT":
            self.diag("clic izquierdo " + ("pulsado" if down else f"soltado ({why})"))
            if not down:
                # con dos ratones, sólo se suelta cuando ninguno mantiene el clic
                if not any(code in d.consumed for d in self.devs.values() if d is not dv and d.kind == "mouse"):
                    self.fire.release(why, by_user)
                if not (aim and aim.get("fire_left_click", True)):
                    self.mapped_button(name, False)
            elif self.mouse_should_grab():
                if aim and aim.get("fire_left_click", True):
                    mode = P.FIRE_MODES.get(aim.get("fire_mode"), P.FIRE_MODES[P.DEFAULT_FIRE_MODE])
                    self.fire.press(*self.apos(aim, "fire_x", "fire_y"), mode)
                else:
                    self.mapped_button(name, True)
            return
        if not down or self.mouse_should_grab():
            self.mapped_button(name, down)

    def mapped_button(self, name, down):
        if down == (name in self.held):
            return
        (self.held.add if down else self.held.discard)(name)
        for c, role in self.index.get(name, []):
            self.control_key(c, role, name, down)

    def cam_tick(self):
        """Emisor a ritmo fijo: entrega el movimiento acumulado suavemente para que la
        cámara avance lo mismo en cada fotograma del juego (sin tirones)."""
        self.flush_pending = False
        if not self.mouse_should_grab():
            self.acc_dx = self.acc_dy = 0.0
            return
        now = time.monotonic()
        dx, dy = self.acc_dx, self.acc_dy
        if dx or dy:
            # velocidad constante: lo pendiente termina de entregarse justo en spread_end
            span = self.spread_end - self.tick_last
            f = 1.0 if span <= 0 else min(1.0, (now - self.tick_last) / span)
            tx, ty = dx * f, dy * f
            self.acc_dx -= tx
            self.acc_dy -= ty
            if abs(self.acc_dx) < 1e-3 and abs(self.acc_dy) < 1e-3:
                self.acc_dx = self.acc_dy = 0.0
            self.apply_motion(tx, ty)
        self.tick_last = now
        if self.acc_dx or self.acc_dy or now - self.last_input < 0.05:
            self.flush_pending = True
            self.later(CAM_TICK_MS, self.cam_tick)

    def apply_motion(self, dx, dy):
        if not (dx or dy) or not self.mouse_should_grab():
            return
        aim = self.aim_ctrl()
        if not aim:
            return
        # fuera de la mirada libre la cámara la mueve sólo Android (cam_report): lo que quede
        # pendiente se descarta, para no apoyar un segundo dedo de cámara desde aquí
        if self.freelook_ctrl:
            fl = self.freelook_ctrl
            cx, cy = self.apos(fl)
            s = fl.get("sens", 1.0)
            x = self.freelook_pos[0] + dx * s
            y = self.freelook_pos[1] + dy * s
            lim = 0.25 * self.AH
            x = min(max(x, cx - lim), cx + lim)
            y = min(max(y, cy - lim), cy + lim)
            self.freelook_pos = (x, y)
            pid = self.ctrl_pid.get(fl["id"])
            if pid is not None:
                self.inj.move(pid, x, y)
