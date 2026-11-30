"""Aviso «no responde»: sólo se pulsa «Esperar» y sólo si es de Free Fire."""
import types
import unittest

from ffmapper import anr

FF = "  mCurrentFocus=Window{a93b6e0 u0 Application Not Responding: com.dts.freefireth}\n"
GAME = "  mCurrentFocus=Window{58e6021 u0 com.dts.freefireth/com.dts.freefireth.FFMainActivity}\n"
OTHER = "  mCurrentFocus=Window{1 u0 Application Not Responding: com.instagram.android}\n"
CLOSE = '<node index="1" text="Cerrar app" resource-id="android:id/aerr_close" package="android" bounds="[328,355][1037,419]" />'
WAIT = '<node index="2" text="Esperar" resource-id="android:id/aerr_wait" package="android" bounds="[328,419][1037,483]" />'


class Device:
    def __init__(self, focus, ui, after=GAME):
        self.focus, self.ui, self.after, self.taps = list(focus), ui, after, []

    def adb(self, _shell, cmd, timeout):
        if cmd.startswith("dumpsys"):
            out = self.after if self.taps else (self.focus.pop(0) if len(self.focus) > 1 else self.focus[0])
        elif cmd.startswith("uiautomator"):
            out = self.ui
        else:
            self.taps.append(cmd)
            out = ""
        return types.SimpleNamespace(stdout=out)


class AnrTest(unittest.TestCase):
    def watcher(self, dev):
        self.released, self.msgs, self.t = [], [], 0.0
        anr.time.sleep, self._sleep = (lambda s: None), anr.time.sleep
        self.addCleanup(setattr, anr.time, "sleep", self._sleep)
        return anr.AnrWatcher(dev.adb, lambda: [], lambda: self.released.append(len(dev.taps)), self.msgs.append,
                              lambda *a: None, clock=lambda: self.t)

    def test_presses_only_wait(self):
        d = Device([FF], CLOSE + WAIT)
        self.assertTrue(self.watcher(d).dismiss())
        self.assertEqual(d.taps, ["input tap 682 451"])
        self.assertEqual(self.released, [0])               # suelta los dedos ANTES de tocar
        self.assertEqual(len(self.msgs), 1)

    def test_never_taps_otherwise(self):
        for name, d in {"sin aviso": Device([GAME], CLOSE + WAIT), "otra app": Device([OTHER], CLOSE + WAIT),
                        "sin boton": Device([FF], CLOSE), "dos botones": Device([FF], WAIT + WAIT),
                        "boton falso": Device([FF], WAIT.replace('package="android"', 'package="otra.app"')),
                        "desaparece": Device([FF, GAME], CLOSE + WAIT)}.items():
            with self.subTest(name):
                self.assertFalse(self.watcher(d).dismiss())
                self.assertEqual(d.taps, [])

    def test_gives_up_if_it_keeps_hanging(self):
        d = Device([FF], WAIT, after=FF)
        w = self.watcher(d)
        for _ in range(10):
            w.dismiss()
        self.assertEqual(len(d.taps), anr.MAX_WAITS)
        self.t = anr.WINDOW + 1
        w.dismiss()
        self.assertEqual(len(d.taps), anr.MAX_WAITS + 1)

    def test_event_filter(self):
        line = "I/am_anr  (  575): [0,2346,com.dts.freefireth,851983940,Process failed to complete startup]"
        self.assertTrue(anr.is_anr_event(line))
        self.assertFalse(anr.is_anr_event(line.replace("com.dts.freefireth", "com.instagram.android")))
        self.assertFalse(anr.is_anr_event(line.replace("com.dts.freefireth", "com.dts.freefirethmax")))
        self.assertFalse(anr.is_anr_event(line.replace("am_anr", "am_kill")))


if __name__ == "__main__":
    unittest.main()
