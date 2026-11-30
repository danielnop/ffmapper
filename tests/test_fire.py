"""Máquina de estados del disparo y ajustes de puntería."""
import random
import unittest

from ffmapper.aimcurve import AimCurve
from ffmapper.fire import ACK_TIMEOUT, FireControl, FireState as S


class FakeInj:
    def __init__(self):
        self.sent, self.ok = [], True

    def fire_down(self, seq, x, y, mode):
        if self.ok:
            self.sent.append(("down", seq))
        return self.ok

    def fire_up(self, seq, by_user=False):
        if self.ok:
            self.sent.append(("up", seq))
        return self.ok


class FireTest(unittest.TestCase):
    def setUp(self):
        self.t = 0.0
        self.faults = []
        self.inj = FakeInj()
        self.f = FireControl(self.inj, log=lambda *a: None, on_fault=self.faults.append, clock=lambda: self.t)

    def test_normal_cycle(self):
        self.assertIs(self.f.state, S.RELEASED)
        self.assertTrue(self.f.press(1, 2, 2))
        self.assertIs(self.f.state, S.INJECTING)
        self.f.on_ack(1, "down")
        self.assertIs(self.f.state, S.ACTIVE)
        self.t += 60                      # mantenido un minuto: sigue activo y no se reenvía nada
        self.f.poll()
        self.assertIs(self.f.state, S.ACTIVE)
        self.assertTrue(self.f.release("clic"))
        self.assertIs(self.f.state, S.RELEASING)
        self.f.on_ack(1, "up")
        self.assertIs(self.f.state, S.RELEASED)
        self.assertEqual(self.inj.sent, [("down", 1), ("up", 1)])
        self.assertEqual(self.faults, [])

    def test_duplicates_are_ignored(self):
        self.f.press(1, 2, 2)
        self.assertFalse(self.f.press(1, 2, 2))
        self.f.on_ack(1, "down")
        self.assertFalse(self.f.press(1, 2, 2))
        self.f.release("a")
        self.assertFalse(self.f.release("b"))
        self.assertEqual(self.inj.sent, [("down", 1), ("up", 1)])

    def test_release_before_confirmation_then_late_ack(self):
        self.f.press(1, 2, 2)
        self.f.release("a")
        self.f.on_ack(1, "down")          # llega tarde: no puede reactivar el disparo
        self.assertIs(self.f.state, S.RELEASING)
        self.f.on_ack(1, "up")
        self.assertIs(self.f.state, S.RELEASED)
        self.f.on_ack(1, "down")
        self.assertIs(self.f.state, S.RELEASED)

    def test_quick_reclick_ignores_old_acks(self):
        self.f.press(1, 2, 2)
        self.f.release("a")
        self.assertTrue(self.f.press(1, 2, 2))
        self.f.on_ack(1, "up")
        self.assertIs(self.f.state, S.INJECTING)
        self.f.on_ack(2, "down")
        self.assertIs(self.f.state, S.ACTIVE)

    def test_android_releases_by_itself(self):
        self.f.press(1, 2, 2)
        self.f.on_ack(1, "down")
        self.f.on_ack(1, "up", "sin señal del PC")
        self.assertIs(self.f.state, S.RELEASED)
        self.assertFalse(self.f.release("clic"))

    def test_missing_confirmation_enters_recovery(self):
        for prepare in (lambda: None, lambda: self.f.release("a")):
            self.faults.clear()
            self.f.press(1, 2, 2)
            prepare()
            self.t += ACK_TIMEOUT + .1
            self.f.poll()
            self.f.poll()
            self.assertEqual(len(self.faults), 1)
            self.assertIs(self.f.state, S.ERROR_RECOVERY)
            self.assertFalse(self.f.press(1, 2, 2))
            self.f.recovered("ok")
            self.assertIs(self.f.state, S.RELEASED)

    def test_injector_unavailable(self):
        self.inj.ok = False
        self.assertFalse(self.f.press(1, 2, 2))
        self.assertIs(self.f.state, S.RELEASED)
        self.inj.ok = True
        self.f.press(1, 2, 2)
        self.inj.ok = False
        self.f.release("x")
        self.assertIs(self.f.state, S.RELEASED)

    def test_random_sequences_keep_invariants(self):
        rnd = random.Random(7)
        for _ in range(20000):
            op = rnd.choice(("press", "release", "down", "up", "poll", "recovered"))
            if op == "press":
                self.f.press(1, 2, 2)
            elif op == "release":
                self.f.release("x")
                self.assertFalse(self.f.held)
            elif op in ("down", "up"):
                self.f.on_ack(self.f.seq - rnd.choice((0, 0, 1)), op)
            elif op == "poll":
                self.t += rnd.choice((.01, 2))
                self.f.poll()
            elif self.f.state is S.ERROR_RECOVERY:
                self.f.recovered("ok")
        downs = [n for k, n in self.inj.sent if k == "down"]
        ups = [n for k, n in self.inj.sent if k == "up"]
        self.assertEqual(downs, sorted(set(downs)))     # números nuevos, siempre crecientes
        self.assertEqual(ups, sorted(set(ups)))         # nunca dos "soltar" del mismo
        self.assertLessEqual(set(ups), set(downs))


class AimCurveTest(unittest.TestCase):
    def run_path(self, aim, reports, dt=.008):
        c, t, X, Y = AimCurve(), 0.0, 0.0, 0.0
        for dx, dy in reports:
            x, y = c.apply(dx, dy, aim, t)
            X, Y, t = X + x, Y + y, t + dt
        return X, Y

    def test_default_is_linear_at_any_speed(self):
        slow = self.run_path({}, [(1, 0)] * 100)
        fast = self.run_path({}, [(50, 0)] * 2)
        self.assertEqual(slow, (100, 0))
        self.assertEqual(fast, (100, 0))

    def test_axes_and_speed(self):
        self.assertEqual(self.run_path(dict(sens_x=2, sens_y=.5, aim_speed=1.5), [(10, 10)]), (30, 7.5))

    def test_accel_only_when_enabled_and_fast(self):
        aim = dict(accel=True, accel_strength=1.0)
        self.assertEqual(self.run_path(aim, [(1, 0)] * 100)[0], 100)
        self.assertGreater(self.run_path(aim, [(60, 0)] * 4)[0], 240)

    def test_deadzone_filters_noise_without_losing_motion(self):
        self.assertEqual(self.run_path(dict(aim_deadzone=3), [(1, 0), (-1, 0)] * 20), (0, 0))
        self.assertEqual(self.run_path(dict(aim_deadzone=3), [(1, 0)] * 10), (10, 0))


if __name__ == "__main__":
    unittest.main()
