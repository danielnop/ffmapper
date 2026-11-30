"""Teclados, ratones y touchpads físicos: detección, captura y lectura."""
import os
import select
import time

import evdev
from evdev import ecodes as E

from . import keys as K

CHECK_INTERVAL = 0.25  # s entre comprobaciones del estado físico de los botones
class Dev:
    def __init__(self, dev, kind):
        self.dev = dev
        self.kind = kind  # "kbd" | "mouse" | "pad" (touchpad: sólo se bloquea en modo disparo)
        self.clone = None
        self.grabbed = False
        self.forwarded = set()  # códigos cuya pulsación reenviamos al clon
        self.consumed = set()   # códigos cuya pulsación consumimos (aún sin soltar)
        self.dropped = False    # SYN_DROPPED: ignorar hasta el siguiente SYN_REPORT


class DevicesMixin:
    def pointer_locked(self):
        """¿Está capturado todo lo que puede mover el cursor?"""
        return self.mouse_should_grab() and all(d.grabbed for d in list(self.devs.values()) if d.kind != "kbd")

    def scan_devices(self):
        seen = set()
        for path in evdev.list_devices():
            seen.add(path)
            if path in self.devs:
                continue
            try:
                d = evdev.InputDevice(path)
            except OSError:
                continue
            if d.name.startswith("ffmapper"):
                d.close()
                continue
            caps = d.capabilities()
            keys = set(caps.get(E.EV_KEY, []))
            rels = set(caps.get(E.EV_REL, []))
            kind = None
            if E.KEY_A in keys and E.KEY_SPACE in keys and E.KEY_ENTER in keys:
                kind = "kbd"
            elif E.REL_X in rels and E.BTN_LEFT in keys and E.EV_ABS not in caps:
                kind = "mouse"
            elif E.EV_ABS in caps and E.BTN_TOOL_FINGER in keys and E.BTN_LEFT in keys:
                kind = "pad"      # su cursor se movería, y tocarlo haría clic, en pleno modo disparo
            if not kind:
                d.close()
                continue
            dv = Dev(d, kind)
            if kind == "kbd":
                try:
                    dv.clone = evdev.UInput.from_device(d, name=f"ffmapper {d.name}"[:79])
                except Exception as e:
                    self.log("No pude crear teclado virtual para", d.name, e)
                    d.close()
                    continue
            self.devs[path] = dv
            self.log(f"Dispositivo: {d.name} ({dict(kbd='teclado', mouse='ratón', pad='touchpad')[kind]})")
        for path in list(self.devs):
            if path not in seen:
                self.drop_device(path)

    def drop_device(self, path):
        dv = self.devs.pop(path, None)
        if not dv:
            return
        if self._running:
            self.log("Dispositivo desconectado:", dv.dev.name)
        with self.lock:
            self.release_codes(dv, list(dv.consumed), "dispositivo desconectado")
        try:
            if dv.clone:
                for code in list(dv.forwarded):
                    dv.clone.write(E.EV_KEY, code, 0)
                dv.clone.syn()
                dv.clone.close()
        except OSError as e:
            self.log("Al cerrar el teclado virtual:", e)
        try:
            dv.dev.close()
        except OSError as e:
            self.log("Al cerrar el dispositivo:", e)

    # ---- comprobar lo pulsado contra el botón físico real ----
    def release_codes(self, dv, codes, why):
        """Soltar lo que este dispositivo tenía pulsado, como si llegara cada "soltar"."""
        for code in codes:
            dv.consumed.discard(code)
            if dv.kind == "mouse":
                self.mouse_button(dv, code, False, why)
            else:
                self.key_event(K.name_of(code), False)

    def reconcile(self, dv, why):
        """Suelta lo que creemos pulsado y físicamente ya no lo está."""
        if not dv.consumed and not dv.forwarded:
            return
        active = set(dv.dev.active_keys())
        gone = [c for c in dv.consumed if c not in active]
        if gone:
            self.diag(f"{len(gone)} liberaciones perdidas recuperadas: {why}")
            self.release_codes(dv, gone, why)
        for code in [c for c in dv.forwarded if c not in active]:
            dv.forwarded.discard(code)
            if dv.clone and dv.grabbed:
                dv.clone.write(E.EV_KEY, code, 0)
                dv.clone.syn()

    def check_inputs(self):
        """Revisión periódica (varias veces por segundo) de botones y confirmaciones."""
        for path, dv in list(self.devs.items()):
            try:
                self.reconcile(dv, "botón físico ya suelto")
            except OSError:
                self.drop_device(path)
        self.fire.poll()

    def update_grabs(self):
        for path, dv in list(self.devs.items()):
            want = self.kbd_should_grab() if dv.kind == "kbd" else self.mouse_should_grab()
            if want == dv.grabbed:
                continue
            try:
                if dv.dev.active_keys():
                    continue  # esperar a que suelte todo para no dejar teclas pegadas
            except OSError:
                self.drop_device(path)
                continue
            if self.DEBUG:
                self.log(f"DBG {'captura' if want else 'suelta'} {dv.dev.name}")
            try:
                if want:
                    dv.dev.grab()
                else:
                    if dv.clone:
                        for code in list(dv.forwarded):
                            dv.clone.write(E.EV_KEY, code, 0)
                        dv.clone.syn()
                    dv.forwarded.clear()
                    dv.consumed.clear()
                    dv.dev.ungrab()
                dv.grabbed = want
                if dv.kind == "mouse":
                    self.record_state("captura del ratón")
                if dv.kind != "kbd":
                    self.notify()      # la superposición vuelve a centrar el cursor al quedar todo capturado
            except OSError as e:
                self.log("grab:", dv.dev.name, e)

    def run(self):
        last_scan = last_check = 0
        while self._running:
            try:
                now = time.monotonic()
                if now - last_scan > 2:
                    last_scan = now
                    self.scan_devices()
                if now - last_check > CHECK_INTERVAL:
                    last_check = now
                    with self.lock:
                        self.check_inputs()
                with self.lock:
                    self.update_grabs()
                self.read_inputs()
            except Exception:      # el hilo de entrada no puede morir con el ratón capturado
                self.on_internal_error("la lectura de entradas")
                time.sleep(0.05)

    def read_inputs(self):
        fds = {dv.dev.fd: path for path, dv in list(self.devs.items())}
        try:
            r, _, _ = select.select(list(fds) + [self._wake_r], [], [], CHECK_INTERVAL)
        except (OSError, ValueError):      # un dispositivo se cerró mientras esperábamos
            for path, dv in list(self.devs.items()):
                if dv.dev.fd < 0:
                    self.drop_device(path)
            time.sleep(0.05)
            return
        for fd in r:
            if fd == self._wake_r:
                os.read(self._wake_r, 4096)
                continue
            path = fds[fd]
            dv = self.devs.get(path)
            if not dv:
                continue
            try:
                events = list(dv.dev.read())
            except BlockingIOError:
                continue
            except OSError:
                self.drop_device(path)
                continue
            with self.lock:
                for ev in events:
                    self.handle(dv, ev)

    def stop(self):
        self._running = False
        self.emergency_release("cierre del mapeador", aim_off=True)
        for path in list(self.devs):
            dv = self.devs[path]
            try:
                if dv.grabbed:
                    dv.dev.ungrab()
            except OSError as e:
                self.log("Al soltar el dispositivo:", e)
            self.drop_device(path)
