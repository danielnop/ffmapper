"""Controles del perfil -> toques: botones, toques repetidos, joystick, deslizar y mirada libre."""
import math

from .fingers import DYNAMIC_PIDS, PID_DPAD


class ControlsMixin:
    def alloc_pid(self):
        return self.free_pids.pop(0) if self.free_pids else None

    def free_pid(self, pid):
        if pid is not None and pid in DYNAMIC_PIDS and pid not in self.free_pids:
            self.free_pids.append(pid)

    def lift(self, pid):
        """Levantar un dedo y dejar libre su identificador."""
        self.inj.up(pid)
        self.free_pid(pid)

    def lift_control(self, cid):
        """Levantar el dedo que mantiene un control, si lo hay."""
        pid = self.ctrl_pid.pop(cid, None)
        if pid is not None:
            self.lift(pid)

    def control_key(self, c, role, name, down):
        if role == "tap":
            self.tap_key(c, down)
        elif role == "repeat":
            self.repeat_key(c, down)
        elif role == "dpad":
            self.update_dpad(c)
        elif role.startswith("swipe_"):
            if down:
                self.do_swipe(c, role[6:])
            elif c.get("hold"):
                self.lift_control(c["id"])
        elif role == "freelook":
            self.freelook_key(c, down)

    def tap_key(self, c, down):
        if not down:
            self.lift_control(c["id"])
            return
        pid = self.alloc_pid()
        if pid is not None:
            self.ctrl_pid[c["id"]] = pid
            self.inj.down(pid, *self.apos(c))

    def repeat_key(self, c, down):
        if down:
            token = object()
            self.repeat_active[c["id"]] = token
            self.repeat_tap(c, token, c.get("count", 5) if not c.get("until_release") else -1)
        elif c.get("until_release"):
            self.repeat_active.pop(c["id"], None)

    def freelook_key(self, c, down):
        if not self.aim_on or self.aim_suspended:
            return
        if down and not self.freelook_ctrl:
            pid = self.alloc_pid()
            if pid is None:
                return
            self.inj.cam_off()
            self.ctrl_pid[c["id"]] = pid
            self.freelook_ctrl = c
            self.freelook_pos = self.apos(c)
            self.inj.down(pid, *self.freelook_pos)
        elif not down and self.freelook_ctrl is c:
            self.end_freelook()
            self.cam_resume()

    def end_freelook(self):
        if self.freelook_ctrl:
            self.lift_control(self.freelook_ctrl["id"])
            self.freelook_ctrl = None

    def repeat_tap(self, c, token, remaining):
        if self.repeat_active.get(c["id"]) is not token:
            return
        if remaining == 0:
            self.repeat_active.pop(c["id"], None)
            return
        pid = self.alloc_pid()
        if pid is None:
            return
        x, y = self.apos(c)
        self.inj.down(pid, x, y)
        half = max(15, int(c.get("interval_ms", 70)) // 2)
        self.later(half, self.lift, pid)
        self.later(half * 2, self.repeat_tap, c, token, remaining - 1 if remaining > 0 else -1)

    def do_swipe(self, c, direction):
        pid = self.alloc_pid()
        if pid is None:
            return
        cx, cy = self.apos(c)
        r = c.get("radius", 0.12) * self.AH
        dx, dy = {"up": (0, -1), "down": (0, 1), "left": (-1, 0), "right": (1, 0)}[direction]
        steps = 6
        dur = max(30, int(c.get("duration_ms", 120)))
        self.inj.down(pid, cx, cy)
        for i in range(1, steps + 1):
            f = i / steps
            self.later(dur * f, self.inj.move, pid, cx + dx * r * f, cy + dy * r * f)
        if c.get("hold"):
            self.ctrl_pid[c["id"]] = pid
        else:
            self.later(dur + 20, self.lift, pid)

    def update_dpad(self, c):
        vx = (1 if c.get("right") in self.held else 0) - (1 if c.get("left") in self.held else 0)
        vy = (1 if c.get("down") in self.held else 0) - (1 if c.get("up") in self.held else 0)
        cx, cy = self.apos(c)
        if vx == 0 and vy == 0:
            if self.dpad_down:
                self.inj.up(PID_DPAD)
                self.dpad_down = self.dpad_ready = False
            return
        radius = c.get("radius1", 0.06) if c.get("mod1") and c.get("mod1") in self.held else c.get("radius", 0.11)
        r = radius * self.AH
        n = math.hypot(vx, vy)
        tx, ty = cx + vx / n * r, cy + vy / n * r
        if not self.dpad_down:
            self.dpad_down = True
            self.dpad_ready = False
            self.inj.down(PID_DPAD, cx, cy)

            def go():
                if self.dpad_down:
                    self.dpad_ready = True
                    self.update_dpad(c)
            # pequeño retraso: el juego registra el centro y luego la dirección
            self.later(max(10, int(c.get("activation_ms", 25))), go)
        elif self.dpad_ready:
            self.inj.move(PID_DPAD, tx, ty)

    def quick_tap(self, c):
        pid = self.alloc_pid()
        if pid is None:
            return
        self.inj.down(pid, *self.apos(c))
        self.later(40, self.lift, pid)
