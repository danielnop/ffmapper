"""Puente con el servidor FFInject que corre dentro de Android (vía adb).

Escribir en adb puede bloquearse si la conexión se congela. Por eso las órdenes van a una cola
que vacía un hilo propio: el motor nunca espera a adb. Un latido cada HEARTBEAT s vigila las dos
puntas: si faltan respuestas, aquí se reinicia el inyector; si falta el latido, Android lo suelta todo.
"""
import collections
import os
import re
import subprocess
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DEX_LOCAL = os.path.join(HERE, "ffmapper.dex")
DEX_REMOTE = "/data/local/tmp/ffmapper.dex"
PACKAGE = "com.dts.freefireth"

HEARTBEAT = 0.25        # s
PONG_TIMEOUT = 3.0      # s sin respuesta = conexión muerta
READY_TIMEOUT = 60.0    # s para arrancar (con el PC muy cargado llegó a tardar ~1 min)
MAX_QUEUE = 4000        # órdenes sin enviar: muy por encima de lo normal


def find_device():
    """Devuelve el serial adb del Android de Droidloom."""
    env = os.environ.get("FFMAPPER_ADB_SERIAL")
    if env:
        return env
    try:
        out = subprocess.run(["adb", "devices"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    devs = [l.split()[0] for l in out.splitlines()[1:] if l.strip().endswith("device")]
    return devs[0] if devs else None


def parse_frame(text, package=PACKAGE):
    """Marco (x, y, w, h) de la ventana principal del juego en `dumpsys window windows`."""
    inside = False
    for line in text.splitlines():
        if line.lstrip().startswith("Window #"):
            inside = f"{package}/" in line
        elif inside:
            m = re.search(r"\bframe=\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]", line)
            if m:
                x0, y0, x1, y1 = map(int, m.groups())
                if x1 - x0 > 50 and y1 - y0 > 50:
                    return x0, y0, x1 - x0, y1 - y0
    return None


class Link:
    """Un proceso del inyector con su cola de salida."""

    def __init__(self, proc, log):
        self.proc = proc
        self.log = log
        self.q = collections.deque()
        self.cv = threading.Condition()
        self.closed = False
        self.ready = False
        self.started = self.last_pong = time.monotonic()
        threading.Thread(target=self._write, daemon=True).start()

    def send(self, cmd):
        with self.cv:
            if self.closed:
                return False
            if len(self.q) >= MAX_QUEUE:
                self.closed = True      # nadie lee: lo acumulado ya es viejo, mejor reiniciar
                self.q.clear()
                self.cv.notify()
                self.log("La conexión con Android no avanza: se descarta la cola")
                return False
            if cmd[0] == "cr" and self.q and self.q[-1][0] == "cr":
                last = self.q[-1]       # movimientos seguidos sin enviar: se suman, no se pierden
                self.q[-1] = ("cr", last[1] + cmd[1], last[2] + cmd[2])
            else:
                self.q.append(cmd)
            self.cv.notify()
            return True

    @staticmethod
    def encode(cmd):
        return f"cr {cmd[1]:.3f} {cmd[2]:.3f}\n" if cmd[0] == "cr" else cmd[1]

    def _write(self):
        while True:
            with self.cv:
                while not self.q and not self.closed:
                    self.cv.wait()
                if self.closed:
                    return
                data = "".join(map(self.encode, self.q))
                self.q.clear()
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
            except (OSError, ValueError) as e:
                if not self.closed:
                    self.log("Se cortó la conexión con Android:", e)
                self.close()
                return

    def close(self):
        with self.cv:
            self.closed = True
            self.q.clear()
            self.cv.notify()

    def kill(self):
        self.close()
        try:
            self.proc.kill()
        except OSError as e:
            self.log("No pude cerrar el inyector:", e)


class Injector:
    def __init__(self, on_ime=None, log=print):
        self.on_ime = on_ime
        self.on_ready = None     # (re)conectado: hay que reenviar el estado
        self.on_lost = None      # (motivo): Android o la conexión lo han soltado todo
        self.on_fire_ack = None  # (número, "down"|"up", motivo)
        self.log = log
        self.serial = None
        self.link = None
        self.display_w = 1366    # tamaño del juego (no siempre el de toda la pantalla)
        self.display_h = 768
        self.off_x = self.off_y = 0
        self.frame_known = False  # leído del juego de verdad, no supuesto a partir de la pantalla
        self.diag = False
        self.rec_file = None     # grabación de la cámara en curso
        self.rec_lock = threading.Lock()
        self._stop = False
        self._restart_why = None
        self._frame_lock = threading.Lock()
        self._sync = 0

    # ------------------------------------------------------------ conexión
    def adb(self, *args, timeout=15):
        return subprocess.run(["adb", "-s", self.serial, *args], capture_output=True, text=True, timeout=timeout)

    def start(self):
        for attempt in range(30):
            self.serial = find_device()
            if self.serial:
                break
            try:
                subprocess.run(["adb", "connect", "10.177.0.2:5555"], capture_output=True, timeout=10)
            except (OSError, subprocess.SubprocessError) as e:
                self.log("adb connect:", e)
            time.sleep(1)
        if not self.serial:
            raise RuntimeError("No encuentro el Android de Droidloom por adb")
        self.adb("push", DEX_LOCAL, DEX_REMOTE)
        self.refresh_frame()
        self._spawn()
        threading.Thread(target=self._health, daemon=True).start()

    def command(self):
        return ["adb", "-s", self.serial, "shell",
                # Sin el trap, al cortarse adb Android mata el inyector (SIGHUP) antes de que suelte los
                # dedos. Así sobrevive, ve cerrada su entrada, lo suelta todo y sale
                "trap '' HUP; " + ("FFDEBUG=1 " if os.environ.get("FFMAPPER_DEBUG") else "")
                + f"CLASSPATH={DEX_REMOTE} exec app_process / FFInject"]

    def _spawn(self):
        proc = subprocess.Popen(self.command(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=-1)
        link = self.link = Link(proc, self.log)
        threading.Thread(target=self._reader, args=(link,), daemon=True).start()

    def _reader(self, link):
        for line in link.proc.stdout:
            if link is not self.link:
                return              # salida de un inyector ya sustituido
            try:
                self.handle_line(link, line.strip())
            except Exception as e:  # una línea rara no puede dejar al PC sin confirmaciones
                self.log(f"Inyector: error con la respuesta {line[:80]!r}: {e!r}")
        link.close()

    def handle_line(self, link, line):
        a = line.split(" ")
        if a[0] in ("rr", "rv", "rs"):
            self.rec_write(line)
        elif a[0] == "pong":
            link.last_pong = time.monotonic()
        elif a[0] == "fa" and len(a) >= 3:
            if self.on_fire_ack:
                self.on_fire_ack(int(a[1]), a[2], " ".join(a[3:]))
        elif a[0] == "ime" and len(a) == 2:
            if self.on_ime:
                self.on_ime(a[1] == "1")
        elif line == "ready":
            link.last_pong = time.monotonic()
            link.send(("raw", f"sz {self.display_w} {self.display_h} {self.off_x} {self.off_y}\n"))
            link.send(("raw", f"dg {int(self.diag)}\n"))
            if self.rec_file:
                link.send(("raw", "rec 1\n"))
                self.rec_write(f"rp {time.monotonic_ns() // 1000} inyector reconectado")
            link.send(("raw", "p\n"))
            link.ready = True
            self.log(f"Inyector listo ({self.display_w}x{self.display_h})")
            if self.on_ready:
                self.on_ready()
        elif a[0] == "lost":
            # Android ignora todo lo anterior a "sync": lo que hubiera en camino ya es viejo
            why = line[5:]
            self.log("Android soltó todos los contactos:", why)
            self._sync += 1
            link.send(("raw", f"sync {self._sync}\n"))
            if self.on_lost:
                self.on_lost(why)
        elif a[0] == "err":
            self.log("Inyector:", line)
        elif a[0] == "log":
            self.log("Inyector:", line[4:])
        elif a[0] == "ev" and os.environ.get("FFMAPPER_EVLOG"):
            with open(os.environ["FFMAPPER_EVLOG"], "a") as f:
                f.write(f"{time.monotonic():.4f} {line}\n")
        elif line and a[0] not in ("synced", "ev", "e"):
            self.log("Inyector:", line[:200])    # p. ej. errores de adb o de app_process

    def check_link(self, now):
        """Motivo por el que hay que reiniciar el inyector, o None."""
        link = self.link
        if self._restart_why:
            return self._restart_why
        if link.proc.poll() is not None or link.closed:
            return "el inyector se cerró"
        if link.ready and now - link.last_pong > PONG_TIMEOUT:
            return "Android no responde"
        if not link.ready and now - link.started > READY_TIMEOUT:
            return "el inyector no arranca"
        return None

    def _health(self):
        retry_at = 0.0
        while not self._stop:
            time.sleep(HEARTBEAT)
            now = time.monotonic()
            why = self.check_link(now)
            if why is None:
                if self.link.ready:
                    self.link.send(("raw", "p\n"))
                continue
            if now < retry_at or self._stop:
                continue
            retry_at = now + 2.0
            self._restart_why = None
            was_ready, self.link.ready = self.link.ready, False
            self.link.kill()           # al cortarse, Android suelta sus contactos
            self.log("Reiniciando el inyector:", why)
            if was_ready and self.on_lost:
                self.on_lost(why)
            try:
                self._spawn()
            except OSError as e:
                self.log("No se pudo reiniciar el inyector:", e)

    def request_restart(self, why):
        self._restart_why = why

    # ------------------------------------------------------------ tamaño del juego
    def refresh_frame(self):
        """Lee dónde está el juego dentro de Android. Devuelve True si cambió.

        Free Fire corre en una ventana de Android que puede cambiar de tamaño. Se consulta sólo
        al arrancar y cuando cambia la ventana: `dumpsys` repetido llegó a congelar el juego."""
        with self._frame_lock:
            try:
                frame = parse_frame(self.adb("shell", "dumpsys", "window", "windows", timeout=10).stdout)
                self.frame_known = bool(frame)
                if not frame:           # el juego aún no está abierto: toda la pantalla
                    m = re.findall(r"size: (\d+)x(\d+)", self.adb("shell", "wm", "size").stdout)
                    if not m:
                        return False
                    frame = (0, 0, int(m[-1][0]), int(m[-1][1]))    # "Override size", si existe, va la última
            except (OSError, subprocess.SubprocessError) as e:
                self.log("No pude leer el tamaño del juego:", e)
                return False
            if frame == (self.off_x, self.off_y, self.display_w, self.display_h):
                return False
            self.log("Juego en Android: {2}x{3} en ({0},{1})".format(*frame))
            self.off_x, self.off_y, self.display_w, self.display_h = frame
            self._send(f"sz {self.display_w} {self.display_h} {self.off_x} {self.off_y}\n")
            return True

    # ------------------------------------------------------------ órdenes (nunca bloquean)
    def _send(self, s):
        link = self.link
        return bool(link and link.ready and link.send(("raw", s)))

    def down(self, pid, x, y):
        return self._send(f"d {pid} {x:.1f} {y:.1f}\n")

    def move(self, pid, x, y):
        return self._send(f"m {pid} {x:.1f} {y:.1f}\n")

    def up(self, pid):
        return self._send(f"u {pid}\n")

    def release_all(self, why="orden del PC"):
        return self._send(f"r {why}\n")

    # cámara del modo disparo (calculada dentro de Android, ver FFInject.java)
    def cam_on(self, cx, cy, half_w, half_h):
        return self._send(f"ca {cx:.1f} {cy:.1f} {half_w:.1f} {half_h:.1f}\n")

    def cam_points(self, pts):
        return self._send("cp " + " ".join(f"{x:.0f} {y:.0f}" for x, y in pts) + "\n")

    def cam_start(self, x, y):
        return self._send(f"cs {x:.0f} {y:.0f}\n")

    def cam_accel(self, k):
        return self._send(f"cg {k:.5f}\n")

    def cam_off(self):
        return self._send("co\n")

    def cam_report(self, dx, dy):
        link = self.link
        return bool(link and link.ready and link.send(("cr", dx, dy)))

    def fire_down(self, seq, x, y, mode):
        return self._send(f"fd {seq} {x:.1f} {y:.1f} {mode}\n")

    def fire_up(self, seq, by_user=False):
        return self._send(f"fu {seq} {int(by_user)}\n")

    # ------------------------------------------------------------ grabación de la cámara
    def rec_start(self, path):
        """Grabar ratón y dedos de cámara/disparo (nunca teclas). Las horas son las del kernel,
        comunes al PC y a Android: se pueden comparar directamente."""
        self.rec_stop()
        with self.rec_lock:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            self.rec_file = os.fdopen(fd, "w", encoding="utf-8")
        self.rec_write(f"rp {time.monotonic_ns() // 1000} inicio")
        return self._send("rec 1\n")

    def rec_stop(self):
        with self.rec_lock:
            f, self.rec_file = self.rec_file, None
            if f:
                f.close()
        if f:
            self._send("rec 0\n")
        return bool(f)

    def rec_write(self, line):
        with self.rec_lock:
            if self.rec_file:
                self.rec_file.write(line + "\n")

    def rec_note(self, what):
        if self.rec_file:
            self.rec_write(f"rp {time.monotonic_ns() // 1000} {what}")

    def set_diag(self, on):
        self.diag = on
        return self._send(f"dg {int(on)}\n")

    def ime_watch(self):
        """Vigilar unos segundos si se abre el teclado de Android (chat)."""
        return self._send("iq\n")

    def stop(self):
        self.rec_stop()
        self._stop = True
        link = self.link
        if not link:
            return
        link.send(("raw", "q\n"))      # suelta todo y sale
        try:
            link.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.log("El inyector no se cerró a tiempo: corto la conexión")
            link.kill()
        link.close()
