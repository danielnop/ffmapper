"""Perfil: migración, guardado y posición del disparo."""
import json
import os
import tempfile
import unittest
from unittest import mock

from ffmapper import profile as P


class ProfileTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        path = os.path.join(self.dir.name, "freefire.json")
        for k, v in (("CONFIG_DIR", self.dir.name), ("PROFILE_PATH", path)):
            p = mock.patch.object(P, k, v)
            p.start()
            self.addCleanup(p.stop)
        self.path = path

    def write_v1(self, **aim):
        old = P.default_profile()
        old["version"] = 1
        old.pop("diagnostics")
        a = next(c for c in old["controls"] if c["type"] == "aim")
        for k in ("fire_mode", "aim_speed", "game_accel", "aim_deadzone", "accel", "accel_strength"):
            a.pop(k)
        a.update(toggle="KEY_TAB", sens_x=1.3, fire_x=.8736, fire_y=.7525, fire_drag=True, **aim)
        with open(self.path, "w") as f:
            json.dump(old, f)
        return old

    def aim(self, p):
        return next(c for c in p["controls"] if c["type"] == "aim")

    def test_migration_keeps_user_settings(self):
        old = self.write_v1(fire_button_aims=False)
        a = self.aim(P.load_profile())
        self.assertEqual((a["toggle"], a["sens_x"], a["fire_x"], a["fire_y"]), ("KEY_TAB", 1.3, .8736, .7525))
        self.assertEqual((a["fire_mode"], a["aim_speed"], a["aim_deadzone"], a["accel"]),
                         (P.DEFAULT_FIRE_MODE, 1.0, 0.0, False))
        self.assertNotIn("fire_drag", a)
        with open(self.path + ".v1.bak") as f:
            self.assertEqual(json.load(f), old)

    def test_migration_keeps_button_choice(self):
        self.write_v1(fire_button_aims=True)
        self.assertEqual(self.aim(P.load_profile())["fire_mode"], "button")

    def test_fire_position_survives_restart(self):
        p = P.default_profile()
        self.aim(p).update(fire_x=.123456, fire_y=.654321, fire_prev=[.5, .6])
        P.save_profile(p)
        a = self.aim(P.load_profile())
        self.assertEqual((a["fire_x"], a["fire_y"], a["fire_prev"]), (.123456, .654321, [.5, .6]))

    def test_crosshair_hidden_once_and_can_be_restored(self):
        self.write_v1(crosshair=True)
        p = P.load_profile()
        self.assertFalse(self.aim(p)["crosshair"])
        self.aim(p)["crosshair"] = True                     # el usuario la vuelve a activar
        P.save_profile(p)
        self.assertTrue(self.aim(P.load_profile())["crosshair"])
        self.assertFalse(self.aim(P.default_profile())["crosshair"])

    def test_modes_match_names(self):
        self.assertEqual(set(P.FIRE_MODES), set(P.FIRE_MODE_NAMES))
        self.assertIn(P.DEFAULT_FIRE_MODE, P.FIRE_MODES)


if __name__ == "__main__":
    unittest.main()
