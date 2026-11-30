"""Punto de entrada: abre Free Fire en Droidloom y arranca el mapeador."""
import argparse
import json
import logging
import logging.handlers
import os
import signal
import subprocess
import sys
import threading
import time

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from . import profile as P  # noqa: E402
from .anr import AnrWatcher  # noqa: E402
from .engine import Engine  # noqa: E402
from .injector import Injector  # noqa: E402

PACKAGE = "com.dts.freefireth"
HERE = os.path.dirname(os.path.abspath(__file__))
KWIN_SCRIPT = os.path.join(HERE, "ffmapper-focus.js")
KWIN_PLUGIN = "ffmapper-focus"
ACTIVATE_JS = """var ws = workspace.windowList();
for (var i = 0; i < ws.length; i++) { if (ws[i].resourceClass == "com.dts.freefireth") { workspace.activeWindow = ws[i]; } }
"""
BUS_NAME = "io.ffmapper.Daemon"
OBJ_PATH = "/io/ffmapper/Daemon"
DBUS_XML = """<node><interface name="io.ffmapper.Daemon">
  <method name="Focus"><arg type="s" direction="in"/></method>
  <method name="Edit"/>
  <method name="Quit"/>
  <method name="Record"><arg type="b" direction="in"/></method>
</interface></node>"""


STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")), "ffmapper")
LOG_PATH = os.path.join(STATE_DIR, "ffmapper.log")
REC_PATH = os.path.join(STATE_DIR, "grabacion.txt")
_file_log = None


def setup_file_log():
    """Registro en disco, pequeño y rotatorio. Nunca guarda teclas ni títulos de ventanas."""
    global _file_log
    try:
        os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(LOG_PATH, maxBytes=512 * 1024, backupCount=1, encoding="utf-8")
    except OSError as e:
        log("No pude abrir el registro:", e)
        return
    h.setFormatter(logging.Formatter("%(asctime)s.%(msecs)03d %(message)s", "%Y-%m-%d %H:%M:%S"))
    _file_log = logging.getLogger("ffmapper")
    _file_log.setLevel(logging.INFO)
    _file_log.propagate = False
    _file_log.addHandler(h)


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)
    if _file_log:
        _file_log.info(" ".join(map(str, a)))


def kwin(*args):
    return subprocess.run(["qdbus6", "org.kde.KWin", "/Scripting", *args], capture_output=True, text=True)


class MapperApp(Gtk.Application):
    def __init__(self, args):
        super().__init__(application_id="io.ffmapper.Overlay", flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.args = args
        self.overlay = None
        self.engine = None
        self.injector = None
        self.missing_checks = 0
        self._focus_loss_timer = 0
        self._last_cls = None
        self._frame_timer = 0
        self._closing = False
        self.anr = None
        self.launched_at = float("-inf")
        self._game_gone = False
        self.started_at = time.monotonic()
        self.connect("activate", self.on_activate)

    def on_activate(self, *_):
        if self.overlay:
            # ya estaba abierto (p. ej. doble clic en el menú): no arrancar el juego otra vez
            self.show_game()
            return
        self.hold()
        if not self.args.no_launch:
            self.launch_game()
        self.injector = Injector(on_ime=self.on_ime, log=log)
        try:
            self.injector.start()
        except Exception as e:
            log("ERROR:", e)
            self.quit()
            return
        self.engine = Engine(self.injector, P.load_profile(), notify=self.notify, log=log)
        threading.Thread(target=self.engine.run, daemon=True).start()

        from .overlay import Overlay
        self.overlay = Overlay(self, self.engine, log=log)
        self.overlay.win.connect("close-request", self.shutdown_all)   # sin superposición no hay mapeador
        self.setup_dbus()
        GLib.timeout_add_seconds(4, self.check_game)
        self.anr = AnrWatcher(
            self.injector.adb,
            lambda: ["adb", "-s", self.injector.serial, "logcat", "-b", "events", "-v", "brief", "-T", "1", "am_anr:I", "*:S"],
            before_tap=lambda: self.engine.emergency_release("aviso de Android", aim_off=True),
            on_message=lambda text: GLib.idle_add(lambda: (self.overlay.show_toast(text, 6), False)[1]),
            log=log)
        self.anr.start()
        for s in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, s, self.shutdown_all)

    def record(self, on):
        try:
            self.engine.record(REC_PATH if on else None)
            log("Grabación de la cámara", f"en {REC_PATH} (2 min como máximo, sin teclas)" if on else "detenida")
        except OSError as e:
            log("No pude grabar:", e)

    def launch_game(self):
        self.launched_at = time.monotonic()
        launch_game()

    def show_game(self):
        """Traer el juego al frente o, si no está abierto (ni arrancando), abrirlo."""
        def work():
            try:
                running = bool(self.injector.adb("shell", "pidof", PACKAGE, timeout=8).stdout.strip())
            except (OSError, subprocess.SubprocessError) as e:
                log("No pude comprobar si el juego está abierto:", e)
                return
            if running:
                self.reactivate_game()
            elif time.monotonic() - self.launched_at > 60:
                self.launch_game()
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ D-Bus / KWin
    def setup_dbus(self):
        node = Gio.DBusNodeInfo.new_for_xml(DBUS_XML)

        def on_call(conn, sender, path, iface, method, params, inv):
            if method == "Focus":
                self.on_focus(params.unpack()[0])
            elif method == "Edit":
                self.overlay.toggle_edit()
            elif method == "Record":
                self.record(params.unpack()[0])
            elif method == "Quit":
                # prioridad alta: con la normal de idle_add el cierre llegó a esperar >15 s
                GLib.idle_add(self.shutdown_all, priority=GLib.PRIORITY_HIGH)
            inv.return_value(None)

        def on_bus(conn, name):
            conn.register_object(OBJ_PATH, node.interfaces[0], on_call, None, None)

        def on_name(conn, name):
            kwin("org.kde.kwin.Scripting.unloadScript", KWIN_PLUGIN)
            r = kwin("org.kde.kwin.Scripting.loadScript", KWIN_SCRIPT, KWIN_PLUGIN)
            kwin("org.kde.kwin.Scripting.start")
            log("Script de KWin cargado" if r.returncode == 0 else f"KWin: {r.stderr.strip()}")

        self.bus_id = Gio.bus_own_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.NONE,
                                       on_bus, on_name, lambda *a: log("No pude registrar el nombre D-Bus"))

    def on_focus(self, payload):
        try:
            info = json.loads(payload)
        except ValueError:
            return
        cls = info.get("cls", "")
        if cls != getattr(self, "_last_cls", None):
            self._last_cls = cls
            log(f"Ventana activa: {cls!r}")     # sin título: puede llevar datos privados
        is_ff = cls == PACKAGE or info.get("caption") == "Free Fire" and cls.startswith("com.dts")
        if is_ff:
            if self.overlay.set_geometry(info["x"], info["y"], info["w"], info["h"]):
                self.schedule_frame_refresh()
        if self.overlay.editing:
            return  # el editor tiene el teclado: no cambiar nada
        if cls.startswith("python") or cls in ("ffmapper", "io.ffmapper.Overlay"):
            # KDE le dio el foco a nuestra capa (al hacer clic sobre ella): devolvérselo a
            # Free Fire, si no el juego queda sin foco e ignora los toques
            if self.engine.focused:
                self.cancel_focus_loss()      # si no, el aviso pendiente soltaría las teclas
                self.reactivate_game()
            return
        if is_ff:
            self.cancel_focus_loss()
            if not self.engine.focused and not self.injector.frame_known:
                self.schedule_frame_refresh()     # al arrancar, el juego aún no estaba abierto
            self.engine.set_focus(True)
        elif self.engine.focused and not self._focus_loss_timer:
            # El disparo se suelta ya. Para lo demás hay un pequeño margen: un cambio de foco
            # momentáneo (una notificación) no apaga el modo disparo
            self.engine.focus_warning()
            self._focus_loss_timer = GLib.timeout_add(300, self._focus_lost)

    def cancel_focus_loss(self):
        if self._focus_loss_timer:
            GLib.source_remove(self._focus_loss_timer)
            self._focus_loss_timer = 0

    def schedule_frame_refresh(self):
        """Releer el tamaño del juego cuando la ventana deje de cambiar (dumpsys es caro)."""
        if self._frame_timer:
            GLib.source_remove(self._frame_timer)
        self._frame_timer = GLib.timeout_add(700, self._refresh_frame)

    def _refresh_frame(self):
        self._frame_timer = 0

        def work():
            if self.injector.refresh_frame():
                self.engine.on_frame_changed()
                self.notify()
        threading.Thread(target=work, daemon=True).start()
        return False

    def reactivate_game(self):
        now = time.monotonic()
        if now - getattr(self, "_last_reactivate", 0) < 0.3:
            return
        self._last_reactivate = now

        def work():
            path = os.path.join(P.CONFIG_DIR, "activate-ff.js")
            try:
                os.makedirs(P.CONFIG_DIR, exist_ok=True)
                with open(path, "w") as f:
                    f.write(ACTIVATE_JS)
                kwin("org.kde.kwin.Scripting.unloadScript", "ffmapper-activate")
                kwin("org.kde.kwin.Scripting.loadScript", path, "ffmapper-activate")
                kwin("org.kde.kwin.Scripting.start")
                kwin("org.kde.kwin.Scripting.unloadScript", "ffmapper-activate")
            except Exception as e:
                log("No pude devolver el foco a Free Fire:", e)
        threading.Thread(target=work, daemon=True).start()

    def _focus_lost(self):
        self._focus_loss_timer = 0
        if self._last_cls != PACKAGE:
            self.engine.set_focus(False)
        return False

    # ------------------------------------------------------------ eventos
    def notify(self):
        if self.overlay:
            self.overlay.queue_refresh()

    def on_ime(self, shown):
        if self.engine:
            self.engine.set_typing(shown)

    def check_game(self):
        """Cerrar el mapeador cuando Free Fire deja de ejecutarse."""
        def work():
            try:
                r = self.injector.adb("shell", "pidof", PACKAGE, timeout=8)
            except (OSError, subprocess.SubprocessError):
                return      # sin adb no se sabe: de la conexión ya se ocupa el inyector
            if r.stderr.strip():
                return
            out = r.stdout.strip()
            GLib.idle_add(self._game_state, bool(out))
        threading.Thread(target=work, daemon=True).start()
        return True

    def _game_state(self, running):
        if not running and not self._game_gone:
            self._game_gone = True
            self.engine.emergency_release("Free Fire no se está ejecutando", aim_off=True)
        if running:
            self._game_gone = False
            self.missing_checks = 0
        elif time.monotonic() - self.started_at > 90:
            self.missing_checks += 1
            # ~30 s sin el juego: si Free Fire se reinicia (p. ej. tras un "no responde"), seguir
            if self.missing_checks >= 8 and not self.args.stay:
                log("Free Fire se cerró; saliendo del mapeador")
                self.shutdown_all()
        return False

    def shutdown_all(self, *_):
        if self._closing:
            return False
        self._closing = True
        log("Cerrando…")
        if self.anr:
            self.anr.stop()
        # primero soltar dedos y dispositivos: lo demás puede tardar
        try:
            if self.engine:
                self.engine.stop()
        finally:
            if self.injector:
                self.injector.stop()
        try:
            kwin("org.kde.kwin.Scripting.unloadScript", KWIN_PLUGIN)
        except OSError as e:
            log("KWin:", e)
        self.release()
        self.quit()
        return False


def launch_game():
    log("Abriendo Free Fire en Droidloom…")
    subprocess.Popen(["droidloomctl", "launch", PACKAGE,
                      "--component", f"{PACKAGE}/{PACKAGE}.FFMainActivity", "--user", "0"],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def main():
    ap = argparse.ArgumentParser(description="Mapeador de teclado y ratón para Free Fire en Droidloom")
    ap.add_argument("--no-launch", action="store_true", help="no abrir Free Fire (ya está abierto)")
    ap.add_argument("--stay", action="store_true", help="no salir cuando se cierre Free Fire")
    ap.add_argument("--edit", action="store_true", help="abrir el editor de controles en una instancia ya abierta")
    ap.add_argument("--quit", action="store_true", help="cerrar el mapeador que está en ejecución")
    args = ap.parse_args()

    if args.edit or args.quit:
        subprocess.run(["gdbus", "call", "--session", "--dest", BUS_NAME, "--object-path", OBJ_PATH,
                        "--method", f"{BUS_NAME}.{'Edit' if args.edit else 'Quit'}"])
        return 0
    setup_file_log()
    app = MapperApp(args)
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(main())
