"""Estado del botón de disparo: una pulsación física = un contacto táctil.

            press()            enviado           "fa n down"
  RELEASED ────────► PRESSED ────────► INJECTING ────────► ACTIVE
     ▲                                     │ release()       │ release()
     │        "fa n up"                    ▼                 ▼
     └──────────────────────────────── RELEASING ◄───────────┘
  Sin confirmación a tiempo ► ERROR_RECOVERY ► recovered() ► RELEASED

Cada pulsación lleva un número creciente. Las confirmaciones de otro número se ignoran, y
Android rechaza números ya usados: nada antiguo puede volver a activar el disparo.

No tiene cerrojo propio: el motor la usa siempre con el suyo (Engine.lock), así las
transiciones quedan en serie aunque vengan de hilos distintos.
"""
import enum
import time


class FireState(enum.Enum):
    RELEASED = "suelto"
    PRESSED = "pulsado"
    INJECTING = "inyectando"
    ACTIVE = "activo"
    RELEASING = "soltando"
    ERROR_RECOVERY = "recuperando"


S = FireState
ACK_TIMEOUT = 1.5   # s: muy por encima de lo normal (unos ms); sólo detecta una conexión rota


class FireControl:
    def __init__(self, inj, log=print, diag=lambda msg: None, on_fault=lambda why: None,
                 clock=time.monotonic):
        self.inj = inj
        self.log = log
        self.diag = diag
        self.on_fault = on_fault
        self.clock = clock
        self.state = S.RELEASED
        self.seq = 0
        self.since = clock()

    @property
    def held(self):
        """¿Debería haber un contacto de disparo apoyado?"""
        return self.state in (S.PRESSED, S.INJECTING, S.ACTIVE)

    def _set(self, state, why=""):
        if state is not self.state:
            self.diag(f"disparo {self.seq}: {self.state.value} -> {state.value}" + (f" ({why})" if why else ""))
            self.state = state
            self.since = self.clock()

    def press(self, x, y, mode):
        """Pulsación física. Devuelve False si se ignora (repetida o en recuperación)."""
        if self.state not in (S.RELEASED, S.RELEASING):
            self.diag(f"pulsación ignorada en estado {self.state.value}")
            return False
        # Desde RELEASING se puede pulsar ya: la conexión conserva el orden (antes el "soltar")
        self.seq += 1
        self._set(S.PRESSED, "clic físico")
        self._set(S.INJECTING)      # antes de enviar: la confirmación puede llegar enseguida
        if not self.inj.fire_down(self.seq, x, y, mode):
            self._set(S.RELEASED, "inyector no disponible")
            self.log("Disparo ignorado: el inyector no está disponible")
            return False
        return True

    def release(self, why, by_user=False):
        """Soltar por cualquier motivo. Devuelve False si no había nada que soltar.

        by_user: lo soltó el usuario. Sólo entonces un clic muy rápido, que aún esperaba a la
        cámara, se da como toque corto; por cualquier otro motivo se anula."""
        if not self.held:
            return False
        self._set(S.RELEASING, why)
        if not self.inj.fire_up(self.seq, by_user):
            # sin inyector no hay a quién avisar: Android suelta al cortarse la conexión
            self._set(S.RELEASED, "inyector no disponible")
        return True

    def on_ack(self, seq, what, why=""):
        """Confirmación de Android ("down" o "up")."""
        if seq != self.seq or self.state is S.ERROR_RECOVERY:
            self.diag(f"confirmación antigua ignorada: {seq} {what}")
            return
        if what == "down" and self.state is S.INJECTING:
            self._set(S.ACTIVE)
        elif what == "up" and self.state is not S.RELEASED:
            # también cuando lo suelta Android por su cuenta: hará falta otro clic
            self._set(S.RELEASED, why)

    def poll(self):
        """Llamar de vez en cuando: detecta confirmaciones que nunca llegan."""
        if self.state in (S.PRESSED, S.INJECTING, S.RELEASING) and self.clock() - self.since > ACK_TIMEOUT:
            why = f"Android no confirmó el disparo {self.seq} ({self.state.value})"
            self._set(S.ERROR_RECOVERY, why)
            self.on_fault(why)

    def recovered(self, why):
        """Se ha soltado todo con seguridad y la conexión vuelve a estar sincronizada."""
        self._set(S.RELEASED, why)
