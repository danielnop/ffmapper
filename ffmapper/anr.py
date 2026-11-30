"""Aviso de Android «Free Fire no responde».

Si el PC va muy cargado (sobre todo el disco, recién encendido), Android puede creer que el juego
se ha bloqueado y mostrar ese aviso. Aunque el juego termine de cargar, el aviso se queda con el
foco de Android y ni los clics ni las teclas llegan al juego; además, Droidloom puede no mostrarlo.

Aquí se pulsa «Esperar», que nunca cierra el juego, y sólo si el aviso es de Free Fire. Se escucha
el registro de eventos de Android (am_anr) en vez de consultarlo: `dumpsys` repetido llegó a
congelar el juego. Sólo se consulta al arrancar y después de cada aviso.
"""
import re
import subprocess
import threading
import time

from .injector import PACKAGE

MAX_WAITS, WINDOW = 5, 600      # como mucho 5 «Esperar» cada 10 min: si se repite, está colgado de verdad
UI_FILE = "/data/local/tmp/ffmapper-ui.xml"


def is_anr_event(line, package=PACKAGE):
    """¿La línea del registro de eventos es un bloqueo de este juego?"""
    return "am_anr" in line and re.search(rf"[\[,]{re.escape(package)},", line) is not None


def anr_has_focus(dumpsys_window, package=PACKAGE):
    return re.search(rf"mCurrentFocus=.*Application Not Responding: {re.escape(package)}\}}", dumpsys_window) is not None


def wait_button(ui_xml):
    """Centro del botón «Esperar» del sistema, en cualquier idioma, o None si no está claro."""
    found = [n for n in re.findall(r"<node [^>]*>", ui_xml)
             if 'resource-id="android:id/aerr_wait"' in n and 'package="android"' in n]
    m = re.search(r'bounds="\[(\d+),(\d+)\]\[(\d+),(\d+)\]"', found[0]) if len(found) == 1 else None
    if not m:
        return None
    x0, y0, x1, y1 = map(int, m.groups())
    return (x0 + x1) // 2, (y0 + y1) // 2


class AnrWatcher:
    def __init__(self, adb, command, before_tap, on_message, log, clock=time.monotonic):
        self.adb = adb                  # adb(*args, timeout=) -> CompletedProcess
        self.command = command          # () -> orden que escucha los eventos
        self.before_tap = before_tap    # soltar los dedos del mapeador antes de tocar
        self.on_message = on_message    # aviso para el usuario
        self.log = log
        self.clock = clock
        self.waits = []
        self.proc = None
        self._stop = threading.Event()
        self._event = threading.Event()

    def start(self):
        threading.Thread(target=self._listen, daemon=True).start()
        threading.Thread(target=self._work, daemon=True).start()

    def stop(self):
        self._stop.set()
        self._event.set()
        if self.proc:
            self.proc.terminate()

    def shell(self, cmd):
        return self.adb("shell", cmd, timeout=40).stdout

    def _listen(self):
        while not self._stop.is_set():
            try:
                self.proc = subprocess.Popen(self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, text=True, errors="replace")
                for line in self.proc.stdout:
                    if is_anr_event(line):
                        self._event.set()
                self.proc.wait()
            except OSError as e:
                self.log("No pude escuchar los avisos de Android:", e)
            self._stop.wait(5)          # adb se cortó: volver a intentarlo

    def _work(self):
        self._try()                     # el aviso pudo salir antes de abrir el mapeador
        while True:
            self._event.wait()
            self._event.clear()
            for _ in range(10):         # el aviso tarda unos segundos en aparecer tras el evento
                if self._stop.wait(3):
                    return
                if self._try():
                    break

    def _try(self):
        try:
            return self.dismiss()
        except (OSError, subprocess.SubprocessError) as e:
            self.log("No pude revisar el aviso de Android:", e)
            return False

    def dismiss(self):
        """Pulsa «Esperar» si el aviso de Free Fire tiene el foco. True si ya no hay que insistir."""
        if not anr_has_focus(self.shell("dumpsys window | grep mCurrentFocus")):
            return False
        now = self.clock()
        self.waits = [t for t in self.waits if now - t < WINDOW]
        if len(self.waits) >= MAX_WAITS:
            self.log("Free Fire sigue sin responder: dejo el aviso de Android en pantalla")
            self.on_message("Free Fire sigue sin responder. Ciérralo y vuelve a abrirlo")
            return True
        pos = wait_button(self.shell(f"uiautomator dump {UI_FILE} >/dev/null 2>&1; cat {UI_FILE}; rm -f {UI_FILE}"))
        # leer los botones tarda: comprobar otra vez que el aviso sigue ahí justo antes de tocar
        if not pos or not anr_has_focus(self.shell("dumpsys window | grep mCurrentFocus")):
            return False
        self.before_tap()
        self.shell(f"input tap {pos[0]} {pos[1]}")
        self.waits.append(now)
        time.sleep(1)
        if anr_has_focus(self.shell("dumpsys window | grep mCurrentFocus")):
            return False
        self.log("Android avisó de que Free Fire no respondía: pulsado «Esperar»")
        self.on_message("Free Fire tardó en responder: he pulsado «Esperar»")
        return True
