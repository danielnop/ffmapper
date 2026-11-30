"""Teclado: qué teclas se usan, cuáles se reenvían y los atajos del mapeador."""
from evdev import ecodes as E

from . import keys as K


class KeyboardMixin:
    def forward(self, dv, ev):
        if self.DEBUG and ev.type == E.EV_KEY:
            self.log(f"DBG reenvía {K.name_of(ev.code)}={ev.value} ({dv.dev.name})")
        if dv.clone and dv.grabbed:
            dv.clone.write(ev.type, ev.code, ev.value)

    def handle(self, dv, ev):
        if self.DEBUG and ev.type == E.EV_KEY and (dv.grabbed or self.focused):
            self.log(f"DBG evento {K.name_of(ev.code)}={ev.value} ({dv.dev.name}) grab={dv.grabbed}")
        if ev.type == E.EV_SYN and ev.code == E.SYN_DROPPED:
            # El kernel descartó eventos (vamos atrasados) y quizá había un "soltar". Lo que queda
            # hasta el próximo SYN_REPORT no es fiable: se ignora y se mira el estado real.
            dv.dropped = True
            self.rep_dx = self.rep_dy = 0.0
            return
        if dv.dropped:
            if ev.type == E.EV_SYN and ev.code == E.SYN_REPORT:
                dv.dropped = False
                self.log("El sistema descartó eventos de entrada: estado comprobado de nuevo")
                self.reconcile(dv, "eventos descartados por el sistema")
            return
        if self.recording and dv.kind == "mouse":
            self.record_mouse(dv, ev)
        if not dv.grabbed or dv.kind == "pad":
            return  # el sistema ya lo recibe directamente; el touchpad capturado se ignora
        if dv.kind == "kbd":
            self.handle_kbd(dv, ev)
        else:
            self.handle_mouse(dv, ev)

    def handle_kbd(self, dv, ev):
        if ev.type != E.EV_KEY:
            self.forward(dv, ev)
            return
        code, val = ev.code, ev.value
        if val == 1 and code in (E.KEY_ENTER, E.KEY_KPENTER, E.KEY_T, E.KEY_Y):
            self.inj.ime_watch()       # teclas con las que se suele abrir el chat
        if val == 1:  # pulsación: decidir
            if self.decide_consume(code):
                dv.consumed.add(code)
                self.key_event(K.name_of(code), True)
            else:
                dv.forwarded.add(code)
                self.forward(dv, ev)
        elif val == 0:
            if code in dv.consumed:
                dv.consumed.discard(code)
                self.key_event(K.name_of(code), False)
            else:
                dv.forwarded.discard(code)
                self.forward(dv, ev)
        else:  # autorepetición
            if code not in dv.consumed:
                self.forward(dv, ev)

    def mods_held(self):
        ctrl = shift = False
        for dv in self.devs.values():
            if dv.kind != "kbd":
                continue
            try:
                ak = dv.dev.active_keys()
            except OSError:
                continue
            ctrl |= E.KEY_LEFTCTRL in ak or E.KEY_RIGHTCTRL in ak
            shift |= E.KEY_LEFTSHIFT in ak or E.KEY_RIGHTSHIFT in ak
        return ctrl, shift

    def decide_consume(self, code):
        name = K.name_of(code)
        if not self.focused:
            return False
        ctrl, shift = self.mods_held()
        # Ctrl+Shift+A: abrir/cerrar el editor (como en BlueStacks)
        if ctrl and shift and code in (E.KEY_A, E.KEY_P):
            return True
        if not self.mapping_active():
            return False
        if code == E.KEY_ESC and self.aim_on:
            # Esc sólo sale del modo disparo; no se envía al juego (allí Esc = "¿salir?")
            self.set_aim(False)
            return True
        if self.is_edit_key(code, ctrl, shift):
            return True
        if ctrl and shift and code == E.KEY_H:
            return True
        aim = self.aim_ctrl()
        if aim and name == aim.get("toggle"):
            return True
        if aim and self.aim_on and aim.get("suspend") and name == aim.get("suspend"):
            return True
        return name in self.index

    @staticmethod
    def is_edit_key(code, ctrl, shift):
        """'/' abre el editor: en teclado latinoamericano es Shift+7 o la / del numérico."""
        return code == E.KEY_KPSLASH or (shift and not ctrl and code == E.KEY_7)

    def request_edit(self):
        self.edit_requested = True
        self.notify()

    def toggle_pause(self):
        self.paused = not self.paused
        if self.paused:
            self.emergency_release("mapeo en pausa", aim_off=True)
        self.log("Mapeo en pausa" if self.paused else "Mapeo reanudado")
        self.notify()

    def toggle_hints(self):
        self.profile["show_hints"] = not self.profile.get("show_hints", True)
        self.notify()

    def key_event(self, name, down):
        """Tecla consumida (pulsada o soltada)."""
        if name in ("KEY_KPSLASH", "KEY_7") and self.mapping_active():
            ctrl, shift = self.mods_held()
            if self.is_edit_key(K.code_of(name), ctrl, shift) or name == "KEY_KPSLASH":
                if down:
                    self.request_edit()
                return
        shortcut = {"KEY_A": self.request_edit, "KEY_P": self.toggle_pause,
                    "KEY_H": self.toggle_hints}.get(name)       # siempre con Ctrl+Shift
        if shortcut and down and all(self.mods_held()):
            shortcut()
            return
        if not self.mapping_active():
            self.held.discard(name)
            return
        aim = self.aim_ctrl()
        if aim and name == aim.get("toggle"):
            if down:
                self.set_aim(not self.aim_on)
            return
        if aim and aim.get("suspend") and name == aim.get("suspend"):
            self.set_suspended(down)
            return
        if down:
            if name in self.held:
                return
            self.held.add(name)
        else:
            if name not in self.held:
                return
            self.held.discard(name)
        for c, role in self.index.get(name, []):
            self.control_key(c, role, name, down)
