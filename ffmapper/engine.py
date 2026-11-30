"""Motor del mapeador: lee teclado/ratón con evdev y los convierte en toques.

Reglas importantes:
- El teclado sólo se "captura" (grab) mientras Free Fire tiene el foco. Las teclas
  no asignadas se reenvían a un teclado virtual (uinput), así todo lo demás sigue
  funcionando (Esc, atajos del sistema, etc.).
- El ratón sólo se captura en modo disparo (cursor bloqueado). Fuera de él, el
  ratón es el de siempre, con tu configuración de KDE intacta.
- Al escribir en el juego (se abre el campo de texto de Android), en modo edición
  o sin foco, nada se mapea: todas las teclas pasan tal cual.
- Una tecla se decide al pulsarse (consumida o reenviada) y su liberación sigue la
  misma decisión, así nunca se quedan teclas "pegadas".
- Soltar SIEMPRE se atiende, aunque el modo disparo esté suspendido. Además se compara lo que
  creemos pulsado con el botón real (reconcile), por si el kernel descarta algún evento.
- Todo lo que obliga a soltar (foco, errores, desconexiones, cierre...) pasa por
  emergency_release(), que también anula las tareas programadas antes.
"""
import os
import threading
import time
import traceback

from . import keys as K
from .aimcurve import AimCurve
from .camera import CameraMixin
from .controls import ControlsMixin
from .devices import Dev, DevicesMixin  # noqa: F401  (Dev también se importa desde aquí)
from .fingers import DYNAMIC_PIDS, PID_MOUSE
from .fire import FireControl
from .keyboard import KeyboardMixin
from .mouse import MouseMixin
from .pointer import PointerMixin
from .recording import RecordingMixin
from .scheduler import Scheduler


class Engine(DevicesMixin, KeyboardMixin, MouseMixin, ControlsMixin, CameraMixin, PointerMixin, RecordingMixin):
    """Estado del mapeador. Cada parte (dispositivos, cámara, controles...) está en su módulo."""

    DEBUG = bool(os.environ.get("FFMAPPER_DEBUG"))      # sólo desarrollo: muestra teclas

    def __init__(self, injector, profile, notify=lambda: None, log=print):
        self.inj = injector
        self.notify = notify
        self.log = log
        self.lock = threading.RLock()
        self.sched = Scheduler(self.lock, self.on_internal_error)
        self.epoch = 0                  # sube al soltarlo todo: anula las tareas anteriores
        self.diag_on = False
        self.recording = False
        self.rec_id = 0
        self.last_error = 0.0
        self.fire = FireControl(injector, log=log, diag=self.diag, on_fault=self.on_fire_fault)
        self.curve = AimCurve()
        injector.on_fire_ack = self.on_fire_ack
        injector.on_lost = self.on_link_lost
        injector.on_ready = self.on_link_ready

        self.profile = profile
        self.focused = False
        self.edit_mode = False
        self.typing = False
        self.aim_on = False
        self.aim_suspended = False
        self.edit_requested = False
        self.paused = False
        self.mouse_takeover = True      # los clics del ratón los convierte el mapeador en toques
        self.mouse_touch_down = False

        self.devs = {}  # path -> Dev
        self._wake_r, self._wake_w = os.pipe()
        self._running = True

        # estado de controles
        self.held = set()              # nombres de teclas mantenidas (consumidas)
        self.free_pids = list(DYNAMIC_PIDS)
        self.ctrl_pid = {}             # id control -> pid (tap/freelook/swipe hold)
        self.repeat_active = {}        # id control -> token
        self.dpad_down = False
        self.dpad_ready = False
        self.acc_dx = 0.0
        self.acc_dy = 0.0
        self.flush_pending = False
        self.last_input = 0.0
        self.rep_dx = self.rep_dy = 0.0   # informe del ratón en curso (hasta SYN_REPORT)
        self.rep_last = 0.0               # hora del último informe
        self.rep_interval = 0.008         # intervalo medido entre informes del ratón
        self.spread_end = 0.0             # hora a la que debe terminar de entregarse lo pendiente
        self.tick_last = 0.0
        self.freelook_ctrl = None
        self.freelook_pos = (0.0, 0.0)
        self.index = {}
        self.rebuild_index()
        self.set_diag(bool(profile.get("diagnostics", False)))
        self.open_virtual_pointers()

    # ------------------------------------------------------------------ util
    @property
    def AW(self):
        return self.inj.display_w

    @property
    def AH(self):
        return self.inj.display_h

    def apos(self, c, xk="x", yk="y"):
        return c[xk] * self.AW, c[yk] * self.AH

    def aim_ctrl(self):
        for c in self.profile["controls"]:
            if c["type"] == "aim":
                return c
        return None

    def rebuild_index(self):
        """nombre de tecla -> [(control, rol)]"""
        idx = {}

        def add(name, c, role):
            if name:
                idx.setdefault(name, []).append((c, role))

        for c in self.profile["controls"]:
            t = c["type"]
            if t in ("tap", "repeat", "freelook"):
                add(c.get("key"), c, t)
            elif t == "dpad":
                for d in ("up", "down", "left", "right"):
                    add(c.get(d), c, "dpad")
                add(c.get("mod1"), c, "dpad")
            elif t == "swipe":
                for d in ("up", "down", "left", "right"):
                    add(c.get(d), c, "swipe_" + d)
        self.index = idx

    def set_profile(self, profile):
        with self.lock:
            self.emergency_release("cambio de perfil")
            self.profile = profile
            self.rebuild_index()
            self.set_diag(bool(profile.get("diagnostics", False)))
            self.cam_resume()

    def mapping_active(self):
        return self.focused and not self.edit_mode and not self.typing and not self.paused

    def wake(self):
        try:
            os.write(self._wake_w, b"x")
        except OSError:
            pass

    # --------------------------------------------------------- diagnóstico
    def set_diag(self, on):
        if on != self.diag_on:
            self.diag_on = on
            self.inj.set_diag(on)

    def diag(self, msg):
        """Registro detallado opcional. Sólo clics y contactos: nunca qué teclas se pulsan."""
        if self.diag_on:
            self.log("diag:", msg)

    # --------------------------------------------------------- liberación central
    def emergency_release(self, why, aim_off=False):
        """ÚNICA vía para soltarlo todo: disparo, dedos, teclas mantenidas y tareas pendientes.

        Con aim_off también sale del modo disparo y devuelve el cursor. Quien llama decide si
        después hay que reactivar la cámara (cam_resume). Nada vuelve a pulsarse hasta que haya
        una pulsación física nueva."""
        with self.lock:
            self.epoch += 1
            had = self.fire.held or self.held or self.ctrl_pid or self.dpad_down or self.mouse_touch_down
            self.fire.release(why)
            self.held.clear()
            self.ctrl_pid.clear()
            self.repeat_active.clear()
            self.free_pids = list(DYNAMIC_PIDS)
            self.dpad_down = self.dpad_ready = False
            self.mouse_touch_down = False
            self.freelook_ctrl = None
            self.acc_dx = self.acc_dy = 0.0
            self.rep_dx = self.rep_dy = 0.0
            self.flush_pending = False
            self.curve.reset()
            if aim_off:
                self.aim_on = False
                self.aim_suspended = False
            self.inj.release_all(why)      # Android: suelta los dedos y apaga la cámara
            self.record_state("todo soltado")
            if had:
                self.log("Todo soltado:", why)
        self.wake()
        self.notify()

    def cam_resume(self):
        """Volver a activar la cámara en Android si el modo disparo sigue activo."""
        if self.mouse_should_grab() and not self.freelook_ctrl:
            self.cam_enable()

    def later(self, ms, fn, *args):
        """Programar una tarea que se anula sola si antes se suelta todo."""
        epoch = self.epoch
        self.sched.after(ms, lambda: fn(*args) if epoch == self.epoch else None)

    def on_internal_error(self, where):
        """Error inesperado: se registra, se suelta todo y se sigue funcionando."""
        now = time.monotonic()
        if now - self.last_error > 1.0:     # sin inundar el registro si se repite
            self.log(f"ERROR en {where}:\n{traceback.format_exc()}")
        self.last_error = now
        self.emergency_release(f"error en {where}", aim_off=True)

    def on_fire_ack(self, seq, what, why):
        with self.lock:
            self.fire.on_ack(seq, what, why)

    def on_fire_fault(self, why):
        self.log("ERROR:", why)
        self.emergency_release(why)
        self.inj.request_restart(why)      # la conexión no es fiable: on_link_ready termina la recuperación

    def on_link_lost(self, why):
        """Android ya lo ha soltado todo, o se ha cortado la conexión."""
        with self.lock:
            self.emergency_release(why)
            self.fire.recovered(why)
            self.cam_resume()

    def on_link_ready(self):
        with self.lock:
            self.emergency_release("inyector conectado")
            self.fire.recovered("inyector conectado")
            self.cam_resume()

    def on_frame_changed(self):
        """El juego cambió de tamaño o de sitio (Android ya ha soltado todo en "sz")."""
        with self.lock:
            self.emergency_release("cambio de tamaño del juego")
            self.cam_resume()

    def focus_warning(self):
        """Otra ventana tiene el foco: dejar de disparar ya, sin esperar a set_focus(False)."""
        with self.lock:
            self.fire.release("pérdida de foco")

    # --------------------------------------------------------- estado global
    def set_focus(self, focused):
        with self.lock:
            if focused == self.focused:
                return
            self.focused = focused
            self.log("Free Fire con foco: mapeo activo" if focused else "Free Fire sin foco: mapeo en pausa")
            if not focused:
                self.emergency_release("pérdida de foco", aim_off=True)
        self.wake()
        self.notify()

    def set_typing(self, typing):
        with self.lock:
            if typing == self.typing:
                return
            self.typing = typing
            self.log("Escribiendo en el juego: controles desactivados" if typing else "Controles reactivados")
            if typing:
                self.emergency_release("escribiendo en el juego", aim_off=True)
        self.wake()
        self.notify()

    def set_edit_mode(self, on):
        with self.lock:
            self.edit_mode = on
            if on:
                self.emergency_release("modo edición", aim_off=True)
        self.wake()
        self.notify()

    def set_aim(self, on):
        with self.lock:
            if on and not self.aim_ctrl():
                on = False
            if on == self.aim_on:
                return
            self.aim_on = on
            self.aim_suspended = False
            self.curve.reset()
            self.record_state("modo disparo")
            if on:
                self.release_pointer_touch()
                self.cam_enable()
            else:
                self.release_mouse_controls("fin del modo disparo")
        self.wake()
        self.notify()

    def set_suspended(self, on):
        """Suspensión temporal: libera el cursor mientras se mantiene su tecla."""
        with self.lock:
            if not self.aim_on or on == self.aim_suspended:
                return
            self.aim_suspended = on
            self.curve.reset()
            if on:
                self.release_mouse_controls("modo disparo suspendido")
            else:
                self.release_pointer_touch()
                self.cam_resume()
        self.wake()
        self.notify()

    def release_pointer_touch(self):
        """Soltar el dedo del cursor: si siguiera apoyado, la cámara no mandaría."""
        if self.mouse_touch_down:
            self.inj.up(PID_MOUSE)
            self.mouse_touch_down = False

    def release_mouse_controls(self, why):
        """Soltar lo que depende del ratón (disparo, cámara, sus botones). Moverse sigue igual."""
        self.fire.release(why)
        for name in [n for n in self.held if n in K.MOUSE_BUTTONS]:
            self.held.discard(name)
            for c, role in self.index.get(name, []):
                self.control_key(c, role, name, False)
        self.end_freelook()
        self.inj.cam_off()
        self.acc_dx = self.acc_dy = 0.0
        self.rep_dx = self.rep_dy = 0.0

    def mouse_should_grab(self):
        return self.aim_on and not self.aim_suspended and self.mapping_active()

    def kbd_should_grab(self):
        return self.focused
