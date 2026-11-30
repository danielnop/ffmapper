"""Dispositivos virtuales que ocultan y colocan el cursor del escritorio."""
import evdev
from evdev import ecodes as E

ABS_MAX = 65535


class PointerMixin:
    def open_virtual_pointers(self):
        try:  # ratón virtual sólo para "despertar" el cursor del compositor
            self.vmouse = evdev.UInput({E.EV_REL: [E.REL_X, E.REL_Y], E.EV_KEY: [E.BTN_LEFT, E.BTN_RIGHT]},
                                       name="ffmapper pointer")
        except Exception as e:
            self.vmouse = None
            self.log("Sin ratón virtual:", e)
        try:  # puntero absoluto: coloca el cursor en un punto exacto (Wayland no deja moverlo de otro modo)
            axis = evdev.AbsInfo(value=0, min=0, max=ABS_MAX, fuzz=0, flat=0, resolution=0)
            self.vabs = evdev.UInput({E.EV_ABS: [(E.ABS_X, axis), (E.ABS_Y, axis)],
                                      E.EV_KEY: [E.BTN_LEFT, E.BTN_RIGHT, E.BTN_MIDDLE]}, name="ffmapper centro")
        except Exception as e:
            self.vabs = None
            self.log("No podré centrar el puntero:", e)

    def nudge_pointer(self):
        """Mueve el cursor 1px ida y vuelta para que el compositor aplique el cursor oculto."""
        if self.vmouse:
            try:
                self.vmouse.write(E.EV_REL, E.REL_X, 1)
                self.vmouse.syn()
                self.vmouse.write(E.EV_REL, E.REL_X, -1)
                self.vmouse.syn()
            except OSError:
                pass

    def place_pointer(self, fx, fy):
        """Llevar el cursor a un punto del escritorio (fracciones 0..1 de su ancho y alto)."""
        if not self.vabs:
            return self.nudge_pointer()
        x, y = (round(min(1.0, max(0.0, f)) * ABS_MAX) for f in (fx, fy))
        try:
            # el kernel descarta un valor absoluto repetido: primero ~1 px al lado y luego el exacto
            for off in (-64 if x > ABS_MAX // 2 else 64, 0):
                self.vabs.write(E.EV_ABS, E.ABS_X, x + off)
                self.vabs.write(E.EV_ABS, E.ABS_Y, y)
                self.vabs.syn()
        except OSError as e:
            self.log("No pude centrar el puntero:", e)
