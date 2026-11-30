"""Motor: cada forma conocida de quedarse atascado, sin dispositivos ni juego reales."""
import threading
import time
import types
import unittest
from unittest import mock

import evdev
from evdev import ecodes as E

from ffmapper import profile as P
from ffmapper.fire import FireState as S


class FakeInj:
    """Se comporta como Android: confirma al momento y lleva la cuenta de los dedos."""
    display_w, display_h = 1366, 768

    def __init__(self):
        self.fingers, self.fire, self.cam, self.auto = {}, None, False, True
        self.on_fire_ack = self.on_lost = self.on_ready = None
        self.downs, self.moves, self.restarts, self.reports = [], [], [], []
        self.positions = []

    def down(self, pid, x, y):
        assert pid not in self.fingers, f"dos DOWN del dedo {pid}"
        self.fingers[pid] = (x, y)
        return True

    def move(self, pid, x, y):
        if pid in self.fingers:
            self.fingers[pid] = (x, y)
        return True

    def up(self, pid):
        self.fingers.pop(pid, None)
        return True

    def fire_down(self, seq, x, y, mode):
        assert self.fire is None, "dos contactos de disparo"
        self.fire = seq
        self.downs.append(seq)
        self.positions.append((x, y, mode))
        if self.auto:
            self.on_fire_ack(seq, "down", "")
        return True

    def fire_up(self, seq, by_user=False):
        self.fire = None
        self.by_user = by_user
        if self.auto:
            self.on_fire_ack(seq, "up", "")
        return True

    def release_all(self, why=""):
        self.fingers.clear()
        self.fire, self.cam = None, False
        return True

    def cam_on(self, *a):
        self.cam = True
        return True

    def cam_off(self):
        self.cam = False
        return True

    def cam_report(self, dx, dy):
        self.reports.append((dx, dy))
        return True

    def request_restart(self, why):
        self.restarts.append(why)

    def __getattr__(self, n):
        if n.startswith("__"):
            raise AttributeError(n)
        return lambda *a, **k: True


def ev(t, c, v):
    return types.SimpleNamespace(type=t, code=c, value=v)


class EngineTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(evdev, "UInput", side_effect=lambda *a, **k: mock.MagicMock())
        p.start()
        self.addCleanup(p.stop)
        from ffmapper.engine import Engine
        self.logs = []
        self.inj = FakeInj()
        prof = P.default_profile()
        self.aim = next(c for c in prof["controls"] if c["type"] == "aim")
        self.aim["suspend"] = "KEY_F2"
        self.e = Engine(self.inj, prof, log=lambda *a: self.logs.append(" ".join(map(str, a))))
        self.e.mods_held = lambda: (False, False)
        self.e.set_focus(True)
        self.e.set_aim(True)
        self.m = self.device("mouse", "raton")
        self.k = self.device("kbd", "teclado")

    def device(self, kind, path):
        from ffmapper.engine import Dev
        d = mock.MagicMock()
        d.name, d.fd = path, 1000
        d.active_keys.return_value = []
        dv = Dev(d, kind)
        dv.grabbed = True
        self.e.devs[path] = dv
        return dv

    def click(self, v, dv=None):
        dv = dv or self.m
        dv.dev.active_keys.return_value = [E.BTN_LEFT] if v else []
        self.e.handle(dv, ev(E.EV_KEY, E.BTN_LEFT, v))

    def key(self, code, v):
        self.e.handle(self.k, ev(E.EV_KEY, code, v))

    def assertReleased(self):
        self.assertIsNone(self.inj.fire)
        self.assertIs(self.e.fire.state, S.RELEASED)

    # ---- disparo normal
    def test_click_and_hold(self):
        self.click(1)
        for _ in range(50):
            self.e.handle(self.m, ev(E.EV_REL, E.REL_Y, -3))
            self.e.handle(self.m, ev(E.EV_SYN, E.SYN_REPORT, 0))
            self.e.check_inputs()
        self.assertIs(self.e.fire.state, S.ACTIVE)
        self.assertEqual(self.inj.downs, [1])              # una sola pulsación, sin repetir
        self.assertEqual(len(self.inj.reports), 50)        # y apuntar sigue funcionando
        self.click(0)
        self.assertReleased()
        self.assertTrue(self.inj.by_user)
        self.click(1)
        self.e.focus_warning()
        self.assertFalse(self.inj.by_user)                 # no fue el usuario: nada de toque corto

    def test_rapid_clicks(self):
        for _ in range(200):
            self.click(1)
            self.click(0)
        self.assertEqual(len(self.inj.downs), 200)
        self.assertReleased()

    def test_autorepeat_and_duplicate_down(self):
        self.click(1)
        self.e.handle(self.m, ev(E.EV_KEY, E.BTN_LEFT, 2))
        self.e.handle(self.m, ev(E.EV_KEY, E.BTN_LEFT, 1))
        self.assertEqual(len(self.inj.downs), 1)

    def test_two_mice(self):
        m2 = self.device("mouse", "raton2")
        self.click(1)
        self.click(1, m2)
        self.click(0)
        self.assertTrue(self.e.fire.held)
        self.click(0, m2)
        self.assertReleased()

    # ---- cambios de modo
    def test_suspend_while_firing(self):
        self.click(1)
        self.key(E.KEY_F2, 1)
        self.assertReleased()
        self.assertFalse(self.e.mouse_should_grab())
        self.click(0)
        self.key(E.KEY_F2, 0)
        self.assertReleased()
        self.assertTrue(self.e.mouse_should_grab() and self.inj.cam)
        self.click(1)
        self.assertIsNotNone(self.inj.fire)

    def test_suspend_released_with_click_still_held_does_not_fire(self):
        self.click(1)
        self.key(E.KEY_F2, 1)
        self.key(E.KEY_F2, 0)
        self.assertReleased()

    def test_suspend_keeps_walking(self):
        self.key(E.KEY_W, 1)
        self.key(E.KEY_F2, 1)
        self.assertIn(0, self.inj.fingers)

    def test_aim_off_while_firing_and_on_again(self):
        for _ in range(3):
            self.click(1)
            self.e.set_aim(False)
            self.assertReleased()
            self.click(0)
            self.e.set_aim(True)
            self.assertTrue(self.inj.cam)
        self.click(1)
        self.assertTrue(self.e.fire.held)

    def test_focus_edit_typing_pause_release_everything(self):
        for act, back in ((lambda: self.e.set_focus(False), lambda: self.e.set_focus(True)),
                          (lambda: self.e.set_typing(True), lambda: self.e.set_typing(False)),
                          (lambda: self.e.set_edit_mode(True), lambda: self.e.set_edit_mode(False))):
            self.e.set_aim(True)
            self.click(1)
            self.key(E.KEY_W, 1)
            act()
            self.assertReleased()
            self.assertEqual(self.inj.fingers, {})
            self.assertFalse(self.e.aim_on)
            self.click(0)
            self.key(E.KEY_W, 0)
            back()
            self.assertReleased()

    def test_focus_warning_stops_fire_at_once(self):
        self.click(1)
        self.key(E.KEY_W, 1)
        self.e.focus_warning()
        self.assertReleased()
        self.assertTrue(self.e.aim_on)
        self.assertIn(0, self.inj.fingers)

    # ---- grabación
    def test_recording_shows_lost_mouse_motion_but_never_keys(self):
        notes = []
        self.inj.rec_note = notes.append
        self.e.record("/ruta")
        self.key(E.KEY_W, 1)
        self.key(E.KEY_SPACE, 1)
        self.click(1)
        self.e.handle(self.m, ev(E.EV_REL, E.REL_X, 7))
        self.m.grabbed = False                             # el ratón no está capturado: se pierde
        self.e.handle(self.m, ev(E.EV_REL, E.REL_Y, -3))
        text = "\n".join(notes)
        self.assertIn("raton x 7 usado", text)
        self.assertIn("raton y -3 SIN_USAR", text)
        self.assertIn("clic 1", text)
        for word in ("KEY", "W", "SPACE", "Espacio"):
            self.assertNotIn(word, text.replace("SIN_USAR", "").replace("RELEASED", "").replace("ACTIVE", ""))
        self.e.record(None)
        n = len(notes)
        self.e.handle(self.m, ev(E.EV_REL, E.REL_X, 7))
        self.assertEqual(len(notes), n)

    # ---- inicio de la cámara
    def test_camera_start_is_safe_and_as_far_right_as_possible(self):
        import math
        for fire in ((.8566, .7235), (.86, .62), (.80, .60), (.70, .60)):
            self.aim["fire_x"], self.aim["fire_y"] = fire
            pts = self.e.cam_press_points()
            x, y = self.e.cam_start_point(pts)
            self.assertGreaterEqual(x, 844)
            for ox, oy in self.e._obstacles():
                self.assertGreaterEqual(math.hypot(x - ox, y - oy), 89.9)
            self.assertGreaterEqual(math.dist((x, y), self.e.apos(self.aim, "fire_x", "fire_y")), 109.9)
            band = [p for p in pts if abs(p[1] - .6 * 768) <= 40 and p[0] >= .8 * 1366]
            if band:
                self.assertEqual(x, max(p[0] for p in band))

    # ---- cursor fijo en modo disparo
    def test_touchpad_is_detected_and_blocked_only_when_aiming(self):
        keys = [E.BTN_LEFT, E.BTN_TOOL_FINGER, E.BTN_TOUCH]
        d = mock.MagicMock(fd=1001)
        d.name = "Touchpad"
        d.capabilities.return_value = {E.EV_KEY: keys, E.EV_ABS: [(E.ABS_X, None)]}
        d.active_keys.return_value = []
        with mock.patch.object(evdev, "list_devices", lambda: ["pad", "raton", "teclado"]), \
                mock.patch.object(evdev, "InputDevice", lambda p: d):
            self.e.scan_devices()
        pad = self.e.devs["pad"]
        self.assertEqual(pad.kind, "pad")
        self.assertFalse(self.e.pointer_locked())
        self.e.update_grabs()
        d.grab.assert_called_once()
        self.assertTrue(self.e.pointer_locked())
        for code in keys:                                  # tocarlo no hace nada
            self.e.handle(pad, ev(E.EV_KEY, code, 1))
        self.assertEqual((self.inj.fingers, self.inj.downs), ({}, []))
        self.e.set_aim(False)
        self.e.update_grabs()
        d.ungrab.assert_called_once()

    def test_pointer_never_touches_the_game_while_aiming(self):
        self.e.mouse_touch("down", 300, 300)
        self.e.mouse_scroll(300, 300, 1)
        self.assertEqual(self.inj.fingers, {})
        self.e.set_aim(False)
        self.e.mouse_touch("down", 300, 300)
        self.assertIn(9, self.inj.fingers)
        self.e.set_aim(True)                               # Tab con un clic a medias: se suelta
        self.assertEqual(self.inj.fingers, {})
        self.e.mouse_touch("move", 400, 400)
        self.e.mouse_touch("up", 0, 0)
        self.assertEqual(self.inj.fingers, {})

    def test_lock_waits_for_held_button_then_notifies(self):
        self.e.set_aim(False)
        self.m.grabbed = False
        self.m.dev.active_keys.return_value = [E.BTN_LEFT]
        self.e.set_aim(True)
        self.e.update_grabs()
        self.assertFalse(self.e.pointer_locked())
        calls = []
        self.e.notify = lambda: calls.append(1)
        self.m.dev.active_keys.return_value = []
        self.e.update_grabs()
        self.assertTrue(self.e.pointer_locked() and calls)

    def test_place_pointer_always_produces_movement(self):
        for fx, fy in ((.5, .5), (.5, .5), (0, 0), (1, 1), (2, -1)):
            self.e.vabs.reset_mock()
            self.e.place_pointer(fx, fy)
            xs = [c.args[2] for c in self.e.vabs.write.call_args_list if c.args[1] == E.ABS_X]
            ys = [c.args[2] for c in self.e.vabs.write.call_args_list if c.args[1] == E.ABS_Y]
            self.assertEqual(len(xs), 2)
            self.assertNotEqual(xs[0], xs[1])              # si no, el kernel lo descartaría
            self.assertTrue(all(0 <= v <= 65535 for v in xs + ys))
            self.assertEqual((xs[1], ys[1]), (round(min(1, max(0, fx)) * 65535), round(min(1, max(0, fy)) * 65535)))
            self.assertEqual(self.e.vabs.syn.call_count, 2)

    # ---- eventos perdidos y desconexiones
    def test_syn_dropped_recovers_lost_release(self):
        self.click(1)
        self.m.dev.active_keys.return_value = []           # se soltó, pero el evento se perdió
        self.e.handle(self.m, ev(E.EV_SYN, E.SYN_DROPPED, 0))
        self.e.handle(self.m, ev(E.EV_REL, E.REL_X, 500))  # basura hasta el SYN_REPORT
        self.e.handle(self.m, ev(E.EV_SYN, E.SYN_REPORT, 0))
        self.assertReleased()
        self.assertEqual(self.inj.reports, [])

    def test_syn_dropped_keeps_fire_if_still_pressed(self):
        self.click(1)
        self.e.handle(self.m, ev(E.EV_SYN, E.SYN_DROPPED, 0))
        self.e.handle(self.m, ev(E.EV_SYN, E.SYN_REPORT, 0))
        self.assertTrue(self.e.fire.held)

    def test_periodic_check_recovers_lost_release(self):
        self.click(1)
        self.key(E.KEY_W, 1)
        self.m.dev.active_keys.return_value = []
        self.e.check_inputs()
        self.assertReleased()
        time.sleep(.05)
        self.assertNotIn(0, self.inj.fingers)

    def test_mouse_unplugged(self):
        self.click(1)
        self.e.drop_device("raton")
        self.assertReleased()

    def test_mouse_unplugged_detected_by_check(self):
        self.click(1)
        self.m.dev.active_keys.side_effect = OSError(19, "No such device")
        self.e.check_inputs()
        self.assertReleased()
        self.assertNotIn("raton", self.e.devs)

    def test_keyboard_unplugged(self):
        self.key(E.KEY_W, 1)
        self.e.drop_device("teclado")
        self.assertEqual(self.inj.fingers, {})

    # ---- errores y tareas antiguas
    def test_input_thread_survives_exception(self):
        self.click(1)
        self.e.scan_devices = lambda: None
        self.e.update_grabs = lambda: None
        calls = []

        def boom():
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("fallo simulado")
            time.sleep(.01)
        self.e.read_inputs = boom
        t = threading.Thread(target=self.e.run, daemon=True)
        t.start()
        time.sleep(.3)
        self.assertTrue(t.is_alive() and len(calls) > 1)
        self.assertReleased()
        self.assertFalse(self.e.aim_on)                    # el cursor vuelve
        self.assertTrue(any("fallo simulado" in l for l in self.logs))
        self.e._running = False
        t.join(1)

    def test_scheduled_task_error_releases(self):
        self.click(1)

        def boom():
            raise RuntimeError("tarea rota")
        self.e.later(1, boom)
        time.sleep(.1)
        self.assertReleased()

    def test_old_task_cannot_touch_new_contact(self):
        c = {"id": "a", "x": .5, "y": .5}
        self.e.quick_tap(c)
        self.e.emergency_release("prueba")
        self.e.control_key({"id": "b", "x": .6, "y": .6}, "tap", "KEY_Z", True)
        self.assertEqual(len(self.inj.fingers), 1)
        time.sleep(.12)
        self.assertEqual(len(self.inj.fingers), 1)

    def test_android_lost_contacts(self):
        self.click(1)
        self.key(E.KEY_W, 1)
        self.inj.release_all()
        self.inj.on_lost("sin señal del PC")
        self.assertReleased()
        self.assertEqual(self.inj.fingers, {})
        self.assertTrue(self.inj.cam)                      # la cámara vuelve sola
        self.click(0)
        self.click(1)
        self.assertTrue(self.e.fire.held)                  # sin reiniciar nada

    def test_missing_ack_restarts_injector_and_recovers(self):
        self.inj.auto = False
        self.click(1)
        self.e.fire.since -= 10
        self.e.check_inputs()
        self.assertEqual(len(self.inj.restarts), 1)
        self.assertIsNone(self.inj.fire)
        self.assertIs(self.e.fire.state, S.ERROR_RECOVERY)
        self.inj.on_ready()
        self.assertReleased()
        self.assertTrue(self.inj.cam)

    def test_stop_releases(self):
        self.click(1)
        self.key(E.KEY_W, 1)
        self.e.stop()
        self.assertReleased()
        self.assertEqual(self.inj.fingers, {})

    # ---- independencia, posición y fugas
    def test_controls_are_independent(self):
        self.key(E.KEY_W, 1)
        self.key(E.KEY_SPACE, 1)
        self.click(1)
        self.assertEqual(len(self.inj.fingers), 2)
        self.key(E.KEY_SPACE, 0)
        self.assertTrue(self.e.fire.held and 0 in self.inj.fingers)
        self.click(0)
        self.assertEqual(list(self.inj.fingers), [0])
        self.key(E.KEY_W, 0)
        self.assertEqual(self.inj.fingers, {})

    def test_fire_position_follows_profile_and_size(self):
        prof = P.clone(self.e.profile)
        aim = next(c for c in prof["controls"] if c["type"] == "aim")
        aim.update(fire_x=.5, fire_y=.25)
        self.e.set_profile(prof)
        self.click(1)
        self.click(0)
        self.inj.display_w, self.inj.display_h = 1000, 800
        self.e.on_frame_changed()
        self.click(1)
        self.assertEqual([p[:2] for p in self.inj.positions], [(683, 192), (500, 200)])
        self.assertEqual(self.inj.positions[0][2], P.FIRE_MODES["independent"])

    def test_freelook_does_not_leak_fingers(self):
        c = P.new_control("freelook")
        c["key"] = "KEY_L"
        self.e.profile["controls"].append(c)
        self.e.rebuild_index()
        for _ in range(10):
            self.e.set_aim(True)
            self.key(E.KEY_L, 1)
            self.e.set_aim(False)
            self.key(E.KEY_L, 0)
        self.assertEqual(sorted(self.e.free_pids), [4, 5, 6, 7, 8])

    def test_diagnostics_never_log_keys(self):
        self.e.set_diag(True)
        self.key(E.KEY_W, 1)
        self.key(E.KEY_W, 0)
        self.click(1)
        self.click(0)
        text = "\n".join(self.logs)
        self.assertNotIn("KEY_", text)
        self.assertIn("clic izquierdo pulsado", text)


if __name__ == "__main__":
    unittest.main()
