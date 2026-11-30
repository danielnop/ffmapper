"""Grabación opcional del ratón y la cámara para diagnosticar fallos. Nunca guarda teclas."""
from evdev import ecodes as E


class RecordingMixin:
    REC_MAX_S = 120

    def record(self, path):
        """Empezar (con ruta) o parar (None) la grabación. Se para sola a los 2 minutos."""
        with self.lock:
            self.rec_id += 1
            self.recording = bool(path)
            if not path:
                return self.inj.rec_stop()
            self.inj.rec_start(path)
            self.record_state("estado inicial")
            rid = self.rec_id
            self.sched.after(self.REC_MAX_S * 1000, lambda: self.record(None) if rid == self.rec_id else None)
            return True

    def record_state(self, what):
        if self.recording:
            mice = sum(d.kind == "mouse" for d in self.devs.values())
            got = sum(d.kind == "mouse" and d.grabbed for d in self.devs.values())
            self.inj.rec_note(f"{what}: apuntando={int(self.aim_on)} suspendido={int(self.aim_suspended)} "
                              f"activo={int(self.mapping_active())} ratones={got}/{mice} disparo={self.fire.state.name}")

    def record_mouse(self, dv, ev):
        """El ratón físico, se use o no: así se ve si el movimiento se pierde antes de llegar a Android."""
        if ev.type == E.EV_REL and ev.code in (E.REL_X, E.REL_Y):
            use = "usado" if dv.grabbed and self.mouse_should_grab() else "SIN_USAR"
            self.inj.rec_note(f"raton {'x' if ev.code == E.REL_X else 'y'} {ev.value} {use}")
        elif ev.type == E.EV_KEY and ev.code == E.BTN_LEFT:
            self.inj.rec_note(f"clic {ev.value}")
