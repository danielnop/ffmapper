"""Integración: el inyector REAL (FFInject.java) en el PC, contra un Android de prueba que
comprueba las reglas de MotionEvent. También la conexión (Injector) de extremo a extremo."""
import math
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import unittest

from ffmapper.injector import Injector, Link, parse_frame

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
JOYSTICK_X = 683       # mitad de 1366: a su izquierda, Free Fire puede enganchar el dedo al joystick
CAM = ("cs 1093 461", "ca 1144.5 424.2 123.5 89.2")
MIN_CAM_GAP = 40       # ms entre levantar un dedo de cámara y apoyar el siguiente (el inyector deja 50)
BUILD = None


def setUpModule():
    global BUILD
    if not shutil.which("javac") or not shutil.which("java"):
        raise unittest.SkipTest("hace falta un JDK")
    BUILD = tempfile.mkdtemp(prefix="ffmapper-test-")
    src = [os.path.join(d, f) for d, _, fs in os.walk(os.path.join(HERE, "fakeandroid")) for f in fs]
    subprocess.run(["javac", "--release", "11", "-nowarn", "-Xlint:-options", "-d", BUILD, *src,
                    os.path.join(ROOT, "android", "FFInject.java")], check=True, capture_output=True)


def tearDownModule():
    if BUILD:
        shutil.rmtree(BUILD)


class Android:
    """Un FFInject en marcha."""

    def __init__(self, lease=1500):
        self.dir = tempfile.mkdtemp(dir=BUILD)
        self.out, self.fail_file = os.path.join(self.dir, "out"), os.path.join(self.dir, "fail")
        self.env = dict(os.environ, FFTEST_OUT=self.out, FFTEST_FAIL=self.fail_file, FFLEASE=str(lease))
        self.cmd = ["java", "-cp", BUILD, "FFInject"]
        self.lines, self.p = [], None

    def start(self):
        self.p = subprocess.Popen(self.cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                                  bufsize=1, env=self.env)
        self.reader = threading.Thread(target=lambda: [self.lines.append(l.strip()) for l in self.p.stdout], daemon=True)
        self.reader.start()
        self.wait(lambda: "ready" in self.lines, 15)
        return self

    def w(self, *cmds):
        self.p.stdin.write("\n".join(cmds) + "\n")
        self.p.stdin.flush()

    def fail(self, actions, mode="throw", times=1):
        with open(self.fail_file + ".tmp", "w") as f:
            f.write(f"{actions} {mode} {times}")
        os.replace(self.fail_file + ".tmp", self.fail_file)

    @staticmethod
    def wait(cond, secs=3):
        end = time.monotonic() + secs
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(.005)
        raise AssertionError("no ocurrió a tiempo")

    def log(self):
        with open(self.out) as f:
            return f.read().splitlines()

    def events(self):
        """[(ms, acción, id del dedo, {id: (x, y)}, {dedos apoyados})]"""
        res = []
        for l in self.log():
            m = re.match(r"EV (\d+) (\d+) (-?\d+) (.*) \| \[(.*)\]$", l)
            if m:
                pts = {int(a): (float(x), float(y)) for a, x, y in (q.split(":") for q in m[4].split())}
                res.append((int(m[1]), int(m[2]), int(m[3]), pts, {int(v) for v in m[5].split(",") if v.strip()}))
        return res

    def fingers(self):
        e = self.events()
        return e[-1][4] if e else set()

    def downs(self, pid):
        return sum(1 for e in self.events() if e[1] in (0, 5) and e[2] == pid)

    def crossed(self):
        """Eventos en que un dedo de cámara o de disparo se acerca a la mitad izquierda."""
        return [(e[0], k, e[3][k]) for e in self.events() for k in (1, 2, 3)
                if k in e[3] and e[3][k][0] < JOYSTICK_X + 35]

    def cam_gaps(self):
        """[(ms del apoyo, ms desde que se levantó el dedo de cámara anterior)]"""
        res, before, lifted = [], set(), None
        for e in self.events():
            cam = e[4] & {1, 3}
            if cam - before and lifted is not None:
                res.append((e[0], e[0] - lifted))
            if before - cam:
                lifted = e[0]
            before = cam
        return res

    def stop(self):
        if not self.p:
            return
        if self.p.poll() is None:
            self.p.kill()
            self.p.wait()
        self.reader.join(2)
        for pipe in (self.p.stdin, self.p.stdout):
            try:
                pipe.close()
            except BrokenPipeError:
                pass        # quedaba algo por enviar a un proceso ya cerrado


class InjectorJavaTest(unittest.TestCase):
    def setUp(self):
        self.a = Android()

    def tearDown(self):
        self.a.stop()
        if os.path.exists(self.a.out):
            self.assertEqual([l for l in self.a.log() if l.startswith("MAL")], [], "secuencia MotionEvent incorrecta")
            self.assertEqual(self.a.crossed()[:1], [], "un dedo cruzó hacia el joystick")
            self.assertEqual([g for g in self.a.cam_gaps() if g[1] < MIN_CAM_GAP][:3], [],
                             "dedo de cámara nuevo sin pausa tras levantar el anterior")

    def ready(self, aim=True):
        self.a.start()
        if aim:
            self.a.w(*CAM)
            self.a.wait(lambda: self.a.fingers())
            time.sleep(.12)
        return self.a

    def test_hold_and_aim_keeps_fire_fixed(self):
        a = self.ready()
        a.w("fd 1 1162 554 2")
        a.wait(lambda: "fa 1 down" in a.lines)
        start = len(a.events())
        for k in range(300):                              # 3 s girando en círculos con el clic pulsado
            a.w(f"cr {(8, 0, -8, 0)[k // 10 % 4]} {(0, -8, 0, 8)[k // 10 % 4]}")
            time.sleep(.01)
        ev = a.events()[start:]
        self.assertEqual({e[3][2] for e in ev}, {(1162.0, 554.0)})   # el botón no se mueve
        self.assertTrue(all(e[1] == 2 for e in ev))                  # ni se suelta ni se repite nada
        cam = {e[3][k] for e in ev for k in e[3] if k in (1, 3)}
        self.assertGreater(len(cam), 100)                            # y la cámara se mueve
        t = time.monotonic()
        a.w("fu 1")
        a.wait(lambda: 2 not in a.fingers())
        self.assertLess(time.monotonic() - t, .1)
        self.assertEqual(a.downs(2), 1)
        self.assertTrue(any(l.startswith("fa 1 up") for l in a.lines))

    def test_aim_continues_off_screen_with_same_finger(self):
        for dx, dy in ((0, -50), (0, 50), (50, 0)):
            with self.subTest(dx=dx, dy=dy):
                a = Android().start()
                try:
                    a.w(*CAM, "cg 0.012")
                    time.sleep(.2)
                    a.w("fd 1 1162 554 2")
                    a.wait(lambda: "fa 1 down" in a.lines)
                    n, cam = len(a.events()), (a.fingers() - {2}).pop()
                    a.w(*[f"cr {dx} {dy}"] * 40)
                    time.sleep(.5)
                    ev = a.events()[n:]
                    x, y = ev[-1][3][cam]
                    self.assertTrue(x > 1366 or y < 0 or y > 768, (x, y))
                    self.assertTrue(all(e[1] == 2 for e in ev))          # ni un dedo nuevo
                    self.assertEqual({e[3][2] for e in ev}, {(1162, 554)})
                    a.w("fu 1 1")
                    a.wait(lambda: 2 not in a.fingers())
                    for e in a.events():                                 # nunca se APOYA a la izquierda
                        if e[1] in (0, 5):
                            self.assertGreaterEqual(e[3][e[2]][0], 843)
                    self.assertEqual([l for l in a.log() if l.startswith("MAL")], [])
                finally:
                    a.stop()

    def test_position_is_settled_when_finger_stops(self):
        a = self.ready()
        for _ in range(20):
            a.w("cr 4 -2")
            time.sleep(.005)
        time.sleep(.3)
        ev = a.events()
        last = ev[-1][3]
        same = 0
        while all(e == 2 for e in [ev[-1 - same][1]]) and ev[-1 - same][3] == last:
            same += 1
        self.assertEqual(same, 4)                           # la última y 3 repeticiones...
        n = len(ev)
        time.sleep(.2)
        self.assertEqual(len(a.events()), n)                # ...y luego silencio

    def aim_travel(self, a, n):
        """Cuánto han arrastrado la cámara y el botón de disparo desde el evento n (sin contar re-apoyos)."""
        total, pos = [0.0, 0.0], {k: v for k, v in a.events()[n - 1][3].items() if k in a.events()[n - 1][4]}
        for _, act, who, pts, _ in a.events()[n:]:
            for k in (1, 2, 3):
                if act in (0, 5) and who == k:
                    pos[k] = pts[k]
                elif k in pts and k in pos:
                    total[0] += pts[k][0] - pos[k][0]
                    total[1] += pts[k][1] - pos[k][1]
                    pos[k] = pts[k]
            if act in (1, 3, 6):
                pos.pop(who, None)
        return total

    def game_turn(self, a, n=0):
        """Lo que giraría Free Fire desde el evento n: los primeros 16 px de cada dedo no cuentan."""
        f, gx, gy = {}, 0.0, 0.0
        for i, (_, act, who, pts, _) in enumerate(a.events()):
            for k in (1, 3):
                if act in (0, 5) and who == k:
                    f[k] = [pts[k], pts[k], False]
                elif k in pts and k in f:
                    (x0, y0), last, on = f[k]
                    x, y = pts[k]
                    r = math.hypot(x - x0, y - y0)
                    if not on and r > 16:
                        on, last = True, (x0 + (x - x0) * 16 / r, y0 + (y - y0) * 16 / r)
                    if on:
                        if i >= n:
                            gx, gy = gx + x - last[0], gy + y - last[1]
                        f[k] = [(x0, y0), (x, y), True]
            if act in (1, 3, 6):
                f.pop(who, None)
        return gx, gy

    def nudge_then_slow(self, nudge, dx, dy, burst=1, nudge_px=3, pause=.3):
        a = Android().start()
        try:
            a.w(*CAM)
            a.wait(lambda: a.fingers())
            time.sleep(.15)
            for _ in range(nudge_px if any(nudge) else 0):          # 3 px: salta, pero no sale de la zona muerta
                a.w(f"cr {nudge[0]} {nudge[1]}")
                time.sleep(.008)
            time.sleep(pause)
            n = len(a.events())
            before = self.game_turn(a)
            for _ in range(40 // burst):
                a.w(*[f"cr {dx} {dy}"] * burst)               # burst > 1: informes que llegan a la vez
                time.sleep(.005 * burst)
            time.sleep(.2)
            gx, gy = self.game_turn(a, n)
            return before, gx * dx + gy * dy
        finally:
            a.stop()

    def test_slow_reversal_after_small_nudge_is_not_dead(self):
        """Un toque pequeño hacia un lado y despacio hacia el contrario: cruzar la zona muerta perdía 28 px."""
        for nudge, dx, dy in (((1, 0), -1, 0), ((0, -1), 0, 1), ((1, -1), -1, 0), ((1, 0), 0, 1), ((1, 0), 1, 0)):
            for px in (1, 2, 3, 4, 6, 9):                    # de no salir de la zona muerta a salir de sobra
                with self.subTest(nudge=nudge, dx=dx, dy=dy, px=px):
                    before, got = self.nudge_then_slow(nudge, dx, dy, nudge_px=px)
                    self.assertLess(math.hypot(*before), px * 1.5)   # compensar no gira nada de más
                    self.assertGreaterEqual(got, 40 - 6)             # de 40 px (antes: 8)
                    self.assertLessEqual(got, 40 + px * 1.5)

    def test_bunched_reports_are_not_taken_as_fast_motion(self):
        """200 px/s con informes que llegan de 2 en 2, 4 en 4 u 8 en 8 sigue siendo lento."""
        for burst in (1, 2, 4, 8):
            with self.subTest(burst=burst):
                _, got = self.nudge_then_slow((0, 0), 1, 0, burst)
                self.assertGreaterEqual(got, 34)

    def test_camera_never_reaches_joystick_half(self):
        """Visto en partida: al cruzar x=683 por (662,634) disparando, el joystick se quedó con el dedo:
        la cámara dejó de girar y el personaje andaba solo."""
        for mode in ("sin disparar", 0, 1, 2):
            for dx, dy in ((-9, 0), (-40, 0), (-9, 5), (-9, -5), (-1, 0)):
                with self.subTest(mode=mode, dx=dx, dy=dy):
                    a = Android().start()
                    try:
                        a.w(*CAM, "cg 0.012")
                        time.sleep(.25)
                        if mode != "sin disparar":
                            a.w(f"fd 1 1170 556 {mode}")
                            a.wait(lambda: "fa 1 down" in a.lines)
                        for _ in range(350):
                            a.w(f"cr {dx} {dy}" if dx < -1 else "cr -8 0")
                            time.sleep(.003)
                        for _ in range(60 if dx == -1 else 0):   # y despacio justo en el límite
                            a.w("cr -1 0")
                            time.sleep(.008)
                        time.sleep(.3)
                        self.assertEqual(a.crossed()[:1], [])
                    finally:
                        a.stop()

    def test_new_camera_finger_waits_after_lift_at_left_limit(self):
        # Grabado en partida: al llegar a x=720 se apoyaba otro dedo 1-3 ms después de levantar el
        # primero, y en los dos casos la cámara casi no respondió en los disparos siguientes
        a = self.ready()
        for _ in range(150):
            a.w("cr -40 0")
            time.sleep(.008)
        time.sleep(.3)
        gaps = a.cam_gaps()
        self.assertTrue(gaps, "no llegó al límite izquierdo")
        self.assertGreaterEqual(min(g for _, g in gaps), MIN_CAM_GAP)

    def test_click_during_camera_gap_still_lets_camera_aim(self):
        a = self.ready()
        n0 = len(a.cam_gaps())
        a.w("co")                                          # Tab fuera y dentro: se levanta y se vuelve a apoyar
        a.wait(lambda: not a.fingers() & {1, 3})
        a.w(*CAM)
        a.w("fd 1 1170 556 2")                             # clic dentro de la pausa
        a.wait(lambda: "fa 1 down" in a.lines)
        self.assertGreater(len(a.cam_gaps()), n0)
        self.assertGreaterEqual(min(g for _, g in a.cam_gaps()), MIN_CAM_GAP)
        self.assertTrue(a.fingers() & {1, 3}, "el disparo salió sin el dedo de cámara")
        fire = next(e[0] for e in a.events() if e[1] in (0, 5) and e[2] == 2)
        cam = [e[0] for e in a.events() if e[1] in (0, 5) and e[2] in (1, 3)][-1]
        self.assertGreaterEqual(fire - cam, 55)            # llevaba ~60 ms apoyado: manda la cámara
        a.w("fu 1")
        a.wait(lambda: 2 not in a.fingers())

    def test_aim_never_dies_while_firing(self):
        """Punto muerto visto en partida: al agotar el recorrido disparando, la mira no respondía."""
        for before, dx, dy in (((0, 0), 0, 8), ((0, 6), 0, 8), ((0, -9), 0, -8), ((0, 0), -8, 0), ((0, 0), 8, 0)):
            with self.subTest(before=before, dx=dx, dy=dy):
                a = Android().start()
                try:
                    a.w(*CAM)
                    time.sleep(.2)
                    for _ in range(100 if any(before) else 0):
                        a.w(f"cr {before[0]} {before[1]}")
                        time.sleep(.004)
                    time.sleep(.2)
                    a.w("fd 1 1162 554 2")
                    a.wait(lambda: "fa 1 down" in a.lines)
                    for part in range(8):                    # 8 tramos de 480 px
                        n = len(a.events())
                        for _ in range(60):
                            a.w(f"cr {dx} {dy}")
                            time.sleep(.004)
                        time.sleep(.2)
                        gx, gy = self.aim_travel(a, n)
                        self.assertGreater((gx * dx + gy * dy) / 8, 300, f"muerta en el tramo {part}")
                    a.w("fu 1 1")
                    a.wait(lambda: 2 not in a.fingers())
                    time.sleep(.2)
                    self.assertNotIn(2, a.fingers())
                    self.assertEqual([l for l in a.log() if l.startswith("MAL")], [])
                finally:
                    a.stop()

    def test_far_finger_recenters_in_short_pause_only_when_not_firing(self):
        for dist, firing, expected in ((500, False, True), (100, False, False), (500, True, False)):
            with self.subTest(dist=dist, firing=firing):
                a = Android().start()
                try:
                    a.w(*CAM)
                    time.sleep(.2)
                    if firing:
                        a.w("fd 1 1162 554 2")
                        a.wait(lambda: "fa 1 down" in a.lines)
                    for _ in range(dist // 10):
                        a.w("cr 0 10")
                        time.sleep(.004)
                    time.sleep(.1)
                    n = sum(e[1] in (0, 5) and e[2] in (1, 3) for e in a.events())
                    time.sleep(.2)                           # pausa corta: nada
                    self.assertEqual(sum(e[1] in (0, 5) and e[2] in (1, 3) for e in a.events()), n)
                    time.sleep(.6)
                    new = sum(e[1] in (0, 5) and e[2] in (1, 3) for e in a.events()) - n
                    self.assertEqual(new, 1 if expected else 0)
                    cam = (a.fingers() - {2}).pop()
                    if expected:
                        self.assertEqual(a.events()[-1][3][cam], (1093, 461))
                finally:
                    a.stop()

    def test_click_without_ready_camera_can_still_aim(self):
        """Si la cámara no llega a poder mandar, apunta el botón: ningún disparo se queda sin mira."""
        a = self.ready(aim=False)
        a.w("cs 1093 461", "ca 1144.5 424.2 123.5 89.2")
        a.wait(lambda: a.fingers())
        for k in range(1, 6):
            a.w("co", "ca 1144.5 424.2 123.5 89.2", f"fd {k} 1162 554 2")
            for _ in range(12):                              # giro muy rápido a la izquierda: re-apoya sin parar
                a.w("cr -400 0")
                time.sleep(.004)
            a.wait(lambda: f"fa {k} down" in a.lines)
            last = -1                                        # esperar a que termine de entregar ese giro
            while last != len(a.events()):
                last = len(a.events())
                time.sleep(.3)
            n = len(a.events())
            for _ in range(40):
                a.w("cr 0 -4")
                time.sleep(.004)
            time.sleep(.2)
            self.assertLess(self.aim_travel(a, n)[1], -140)      # de 160 pedidos
            a.w(f"fu {k} 1")
            a.wait(lambda: 2 not in a.fingers())
            time.sleep(.1)

    def test_dead_zone_still_compensated_after_short_fast_move(self):
        """Un movimiento rápido que no sale de la zona muerta no puede gastar su compensación."""
        for first in ([(5, 0)] * 10 + [(-5, 0)] * 10, [(6, 0)], [(0, -7)], [(-4, 4)]):
            for dx, dy in ((1, 0), (-1, 0), (0, -1), (0, 1)):
                with self.subTest(first=first[:1], dx=dx, dy=dy):
                    a = Android().start()
                    try:
                        a.w(*CAM)
                        a.wait(lambda: a.fingers())
                        time.sleep(.15)
                        a.w(*[f"cr {x} {y}" for x, y in first])
                        time.sleep(.6)
                        n = len(a.events())
                        for _ in range(30):
                            a.w(f"cr {dx} {dy}")
                            time.sleep(.008)
                        time.sleep(.2)
                        gx, gy = self.game_turn(a, n)
                        self.assertGreaterEqual(gx * dx + gy * dy, 30 - 6)   # antes se perdían 17
                        self.assertLessEqual(gx * dx + gy * dy, 31)
                        self.assertLess(abs(gx * dy) + abs(gy * dx), 1)      # y ni un píxel de lado
                    finally:
                        a.stop()

    def test_game_acceleration_is_undone(self):
        def turn(d):                                  # lo que gira Free Fire (medido)
            return d + .012 * d * abs(d) / 2
        a = self.ready()
        a.w("cg 0.012", "fd 1 1162 554 2")
        a.wait(lambda: "fa 1 down" in a.lines)
        cam = (a.fingers() - {2}).pop()
        x0 = a.events()[-1][3][cam][0]
        turns = []
        for step in (100, 100, 100, 100, 300, -700, -300, 300):
            for _ in range(20):
                a.w(f"cr {step / 20} 0")
                time.sleep(.004)
            time.sleep(.12)
            turns.append(turn(a.events()[-1][3][cam][0] - x0))
        base = turns[0] - 100                         # el salto inicial de la zona muerta, si lo hay
        want, acc = [], 0
        for step in (100, 100, 100, 100, 300, -700, -300, 300):
            acc += step
            want.append(acc + base)
        for got, exp in zip(turns, want):
            self.assertAlmostEqual(got, exp, delta=2)

    def test_click_waits_for_camera_to_own_aim(self):
        a = self.ready(aim=False)
        a.w(*CAM, "fd 1 1162 554 2")
        a.wait(lambda: "fa 1 down" in a.lines)
        ev = [e for e in a.events() if e[1] in (0, 5)]
        self.assertIn(ev[0][2], (1, 3))
        self.assertEqual(ev[1][2], 2)
        self.assertTrue(55 <= ev[1][0] - ev[0][0] <= 120, ev[1][0] - ev[0][0])

    def test_forced_release_while_waiting_never_fires(self):
        for cmd in ("fu 1", "r pérdida de foco"):
            with self.subTest(cmd=cmd):
                a = Android().start()
                try:
                    a.w(*CAM, "fd 1 1162 554 2", cmd)
                    time.sleep(.4)
                    self.assertEqual(a.downs(2), 0)
                    self.assertTrue(any(l.startswith("fa 1 up") for l in a.lines))
                finally:
                    a.stop()

    def test_user_click_while_waiting_is_one_short_tap(self):
        a = self.ready(aim=False)
        a.w(*CAM, "fd 1 1162 554 2", "fu 1 1", "fu 1 1")
        a.wait(lambda: any(l.startswith("fa 1 up") for l in a.lines))
        time.sleep(.3)
        t = {e[1] in (0, 5): e[0] for e in a.events() if e[2] == 2 and e[1] in (0, 1, 5, 6)}
        self.assertEqual(a.downs(2), 1)
        self.assertTrue(35 <= t[False] - t[True] <= 80, t)
        self.assertNotIn(2, a.fingers())

    def test_rapid_clicks_while_turning_are_never_lost(self):
        a = self.ready()
        for n in range(1, 61):
            for k, cmd in enumerate((f"fd {n} 1162 554 2", f"fu {n} 1")):
                a.w(cmd)
                for _ in range(5):
                    a.w(f"cr {12 if n // 15 % 2 else -12} 0")
                    time.sleep(.005)
        a.wait(lambda: any(l.startswith("fa 60 up") for l in a.lines))
        self.assertEqual(a.downs(2), 60)
        self.assertNotIn(2, a.fingers())

    def test_duplicate_and_old_presses_rejected(self):
        a = self.ready()
        a.w("fd 5 1162 554 2", "fd 6 1162 554 2", "fu 5", "fd 5 1162 554 2", "fd 4 1162 554 2", "fu 5", "fu 5")
        time.sleep(.3)
        self.assertEqual(a.downs(2), 1)
        self.assertNotIn(2, a.fingers())

    def test_rapid_clicks(self):
        a = self.ready()
        for n in range(1, 101):
            a.w(f"fd {n} 1162 554 2", f"fu {n}")
        a.wait(lambda: any(l.startswith("fa 100 up") for l in a.lines))
        self.assertEqual(a.downs(2), 100)
        self.assertEqual(sum(l.startswith("fa ") and " up" in l for l in a.lines), 100)
        self.assertNotIn(2, a.fingers())

    def test_old_release_does_not_stop_new_press(self):
        a = self.ready()
        a.w("fd 1 1162 554 2", "fu 1", "fd 2 1162 554 2", "fu 1")
        time.sleep(.3)
        self.assertIn(2, a.fingers())

    def test_release_cancels_pending_repress(self):
        for mode in (1,):
            with self.subTest(mode=mode):
                a = Android().start()
                try:
                    a.w(*CAM)
                    time.sleep(.2)
                    a.w(f"fd 1 1162 554 {mode}")
                    for _ in range(80):                  # hasta agotar el recorrido del botón
                        a.w("cr 0 -40")
                        time.sleep(.004)
                    a.wait(lambda: any(e[1] == 6 and e[2] == 2 for e in a.events()) or a.downs(2) > 1)
                    a.w("fu 1")
                    time.sleep(.05)
                    n = a.downs(2)
                    time.sleep(.3)
                    self.assertEqual(a.downs(2), n)
                    self.assertNotIn(2, a.fingers())
                finally:
                    a.stop()

    def test_multitouch_is_independent(self):
        a = self.ready()
        a.w("d 0 228 578", "d 4 1313 530", "fd 1 1162 554 2", "m 0 228 530", "cr 0 -30")
        time.sleep(.2)
        self.assertTrue({0, 2, 4} <= a.fingers())
        a.w("u 4")
        a.wait(lambda: 4 not in a.fingers())
        self.assertTrue({0, 2} <= a.fingers())
        a.w("fu 1")
        a.wait(lambda: 2 not in a.fingers())
        self.assertIn(0, a.fingers())
        a.w("u 0")
        a.wait(lambda: 0 not in a.fingers())

    def test_injection_error_on_release_recovers(self):
        for mode in ("throw", "false"):
            with self.subTest(mode=mode):
                a = Android().start()
                try:
                    a.w(*CAM, "d 0 228 578")
                    time.sleep(.2)
                    a.w("fd 1 1162 554 2")
                    a.wait(lambda: 2 in a.fingers())
                    a.fail("6", mode)
                    a.w("fu 1")
                    a.wait(lambda: any(l.startswith("lost") for l in a.lines))
                    self.assertEqual(a.fingers(), set())
                    a.w("fd 2 1162 554 2", "d 5 100 100")       # antiguo: ignorado hasta "sync"
                    time.sleep(.2)
                    self.assertEqual(a.fingers(), set())
                    a.w("sync 1", *CAM, "fd 3 1162 554 2")
                    a.wait(lambda: 2 in a.fingers())             # sin reiniciar nada
                    self.assertEqual([l for l in a.log() if l.startswith("MAL")], [])
                finally:
                    a.stop()

    def test_injection_error_on_press_and_move(self):
        for actions, cmds in (("5", ("fd 1 1162 554 2",)), ("2", ("cr 0 -30",))):
            with self.subTest(actions=actions):
                a = Android().start()
                try:
                    a.w(*CAM)
                    time.sleep(.2)
                    a.fail(actions)
                    a.w(*cmds)
                    a.wait(lambda: any(l.startswith("lost") for l in a.lines))
                    self.assertNotIn("fa 1 down", a.lines)
                    real = [l for l in a.log() if l.startswith("MAL")]
                    if actions == "2":
                        self.assertEqual(a.fingers(), set())
                        self.assertEqual(real, [])
                finally:
                    a.stop()

    def test_lease_releases_when_pc_goes_silent(self):
        self.a = Android(lease=300)
        a = self.ready()
        a.w("p", "d 0 228 578", "fd 1 1162 554 2")
        for _ in range(8):                                  # con latido, se mantiene
            time.sleep(.1)
            a.w("p")
        self.assertTrue({0, 2} <= a.fingers())
        t = time.monotonic()
        a.wait(lambda: not a.fingers())
        self.assertLess(time.monotonic() - t, .6)
        a.wait(lambda: any(l.startswith("lost sin") for l in a.lines))
        n = a.downs(2)
        a.w("cr 5 5", "fd 2 1162 554 2", "p")               # lo que estuviera en camino se descarta
        time.sleep(.2)
        self.assertEqual((a.downs(2), a.fingers()), (n, set()))

    def test_every_exit_releases_everything(self):
        for how in ("q", "eof", "term"):
            for wait in (.02, .03, .2):
                with self.subTest(how=how, wait=wait):
                    a = Android().start()
                    try:
                        a.w(*CAM)
                        time.sleep(.2)
                        a.w("co", "d 0 228 578", CAM[1], *["cr 0 -60"] * 4)
                        time.sleep(wait)
                        a.w("fd 1 1162 554 0")
                        a.wait(lambda: 2 in a.fingers())
                        if how == "q":
                            a.w("q")
                        elif how == "eof":
                            a.p.stdin.close()
                        else:
                            a.p.send_signal(signal.SIGTERM)
                        a.p.wait(timeout=5)
                        self.assertEqual(a.fingers(), set())
                        self.assertEqual([l for l in a.log() if l.startswith("MAL")], [])
                    finally:
                        a.stop()

    def test_frame_offset_and_resize(self):
        a = self.ready(aim=False)
        a.w("sz 1000 600 100 50", "d 4 500 300")
        a.wait(lambda: a.fingers() == {4})
        self.assertEqual(a.events()[-1][3][4], (600, 350))
        a.w("sz 800 600 0 0")                               # cambiar de tamaño suelta lo apoyado
        a.wait(lambda: not a.fingers())

    def test_diagnostics_are_rate_limited(self):
        a = self.ready(aim=False)
        a.w("dg 1", *CAM)
        time.sleep(.2)
        n = len(a.lines)
        for _ in range(250):
            a.w("cr 1 0")
            time.sleep(.008)
        self.assertLess(len(a.lines) - n, 15)


class LinkTest(unittest.TestCase):
    def test_frozen_connection_never_blocks(self):
        p = subprocess.Popen(["sleep", "30"], stdin=subprocess.PIPE, text=True)
        logs = []
        link = Link(p, lambda *a: logs.append(a))
        try:
            t = time.monotonic()
            for k in range(200000):
                link.send(("cr", 1.0, 2.0))
                if k % 2 == 0 and not link.closed:
                    link.send(("raw", "m 0 100 100\n" * 4))
            self.assertLess(time.monotonic() - t, 5)
            self.assertTrue(link.closed)                    # lo detecta y descarta lo antiguo
            self.assertEqual(len(link.q), 0)
            self.assertFalse(link.send(("raw", "fu 1\n")))
        finally:
            p.kill()
            p.wait()

    def test_motion_is_merged_not_lost(self):
        p = subprocess.Popen(["cat"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        link = Link(p, print)
        for _ in range(5000):
            link.send(("cr", 1.0, -2.0))
        link.send(("raw", "fin\n"))
        x = y = 0
        for line in p.stdout:
            if line == "fin\n":
                break
            _, a, b = line.split()
            x, y = x + float(a), y + float(b)
        self.assertEqual((x, y), (5000, -10000))
        link.kill()
        p.wait()


class EndToEndTest(unittest.TestCase):
    """Injector (PC) + FFInject (Android de prueba), incluida la reconexión."""

    def setUp(self):
        self.a = Android()
        self.acks, self.lost, self.readies = [], [], []
        self.inj = Injector(log=lambda *a: None)
        self.inj.command = lambda: ["env", f"FFTEST_OUT={self.a.out}", f"FFTEST_FAIL={self.a.fail_file}", *self.a.cmd]
        self.inj.on_fire_ack = lambda *a: self.acks.append(a)
        self.inj.on_lost = self.lost.append
        self.inj.on_ready = lambda: self.readies.append(1)
        self.inj._spawn()
        threading.Thread(target=self.inj._health, daemon=True).start()
        Android.wait(lambda: self.readies, 15)

    def tearDown(self):
        self.inj.stop()

    def test_recording_has_mouse_fingers_and_state_only(self):
        path = os.path.join(self.a.dir, "rec.txt")
        self.inj.rec_start(path)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.inj.down(5, 333, 444)                          # otra tecla: ni su id ni su sitio
        self.inj.cam_start(1230, 450)
        self.inj.cam_on(1144.5, 424.2, 123.5, 89.2)
        time.sleep(.3)
        self.inj.fire_down(1, 1170, 556, 2)
        Android.wait(lambda: (1, "down", "") in self.acks)
        for _ in range(30):
            self.inj.cam_report(0, -4)
            time.sleep(.005)
        self.inj.fire_up(1, True)
        time.sleep(.3)
        self.assertTrue(self.inj.rec_stop())
        with open(path) as f:
            text = f.read()
        self.assertIn("apunta=camara", text)
        self.assertIn("suelta disparo", text)
        self.assertEqual(len(re.findall(r"^rr \d+ ", text, re.M)) > 5, True)
        self.assertRegex(text, r"(?m)^rv \d+ 2 -1 .*2:1170\.0:556\.0 x1$")
        self.assertNotRegex(text, r"333\.0|444\.0|\s5:")
        times = [int(l.split()[1]) / 1e6 for l in text.splitlines()]
        self.assertLess(abs(times[-1] - time.monotonic()), 5)   # misma hora que el PC
        size = os.path.getsize(path)
        self.inj.cam_report(5, 5)
        time.sleep(.2)
        self.assertEqual(os.path.getsize(path), size)

    def test_press_ack_release_stop(self):
        self.assertTrue(self.inj.fire_down(1, 1162, 554, 2))
        Android.wait(lambda: (1, "down", "") in self.acks)
        time.sleep(2)                                       # más que el plazo: los latidos lo mantienen
        self.assertEqual(self.a.fingers(), {2})
        self.assertEqual(self.lost, [])
        self.inj.stop()
        self.assertEqual(self.a.fingers(), set())

    def test_frozen_android_is_restarted(self):
        self.inj.fire_down(1, 1162, 554, 2)
        Android.wait(lambda: self.acks)
        pid = self.inj.link.proc.pid
        os.kill(pid, signal.SIGSTOP)
        t = time.monotonic()
        for _ in range(2000):
            self.inj.cam_report(1, 1)
        self.assertLess(time.monotonic() - t, 1)            # el PC no se bloquea
        Android.wait(lambda: self.lost, 8)
        Android.wait(lambda: len(self.readies) == 2, 15)
        self.assertTrue(self.inj.fire_down(2, 1162, 554, 2))
        Android.wait(lambda: (2, "down", "") in self.acks)

    def test_killed_android_is_restarted(self):
        self.inj.link.proc.kill()
        Android.wait(lambda: len(self.readies) == 2, 15)
        self.assertEqual(len(self.lost), 1)

    def test_recovers_after_injection_error(self):
        self.inj.fire_down(1, 1162, 554, 2)
        Android.wait(lambda: self.acks)
        self.a.fail("1")
        self.inj.fire_up(1)
        Android.wait(lambda: self.lost)
        self.assertEqual(self.a.fingers(), set())
        time.sleep(.1)
        self.inj.fire_down(2, 1162, 554, 2)
        Android.wait(lambda: (2, "down", "") in self.acks)  # "sync" automático, sin reiniciar
        self.assertEqual(len(self.readies), 1)


class FrameTest(unittest.TestCase):
    TEXT = """  Window #3 Window{aa u0 StatusBar}:
    Frames: parent=[0,0][1366,768] frame=[0,0][1366,24] last=[0,0][0,0]
  Window #4 Window{bb u0 com.dts.freefireth/com.dts.freefireth.FFMainActivity}:
    Frames: parent=[40,30][1040,630] display=[0,0][1366,768] frame=[40,30][1040,630] last=[0,0][1366,768]
"""

    def test_parse(self):
        self.assertEqual(parse_frame(self.TEXT), (40, 30, 1000, 600))
        self.assertIsNone(parse_frame(self.TEXT.replace("com.dts.freefireth/", "otra/")))


if __name__ == "__main__":
    unittest.main()
