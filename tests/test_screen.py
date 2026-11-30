"""Detección de la pantalla, mapeo para cada resolución e instalador (en carpetas temporales)."""
import configparser
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

from ffmapper import layout, profile as P, screen

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SIZES = [(1280, 720), (1366, 768), (1600, 900), (1920, 1080), (2560, 1440), (3840, 2160),      # 16:9
         (1280, 800), (1920, 1200), (2560, 1600), (1024, 768), (2256, 1504), (2560, 1080), (3440, 1440)]


def output(name, w, h, priority=1, rotation=1, scale=1, enabled=True):
    return {"name": name, "enabled": enabled, "connected": True, "priority": priority, "rotation": rotation,
            "scale": scale, "currentModeId": "b",
            "modes": [{"id": "a", "size": {"width": 640, "height": 480}},
                      {"id": "b", "size": {"width": w, "height": h}}]}


def kde(*outputs):
    return json.dumps({"outputs": list(outputs)})


class DetectTest(unittest.TestCase):
    def test_primary_first_and_current_mode(self):
        got = screen.kde_screens(kde(output("HDMI-A-1", 2560, 1440, 2), output("eDP-1", 1920, 1080, 1, scale=1.5),
                                     output("DP-9", 3840, 2160, 0, enabled=False)))
        self.assertEqual(got, [("eDP-1", 1920, 1080), ("HDMI-A-1", 2560, 1440)])   # la escala no cuenta

    def test_rotation(self):
        for rot, want in ((1, (1080, 1920)), (2, (1920, 1080)), (4, (1080, 1920)), (8, (1920, 1080))):
            self.assertEqual(screen.kde_screens(kde(output("DSI-1", 1080, 1920, rotation=rot)))[0][1:], want)

    def test_parse_size(self):
        self.assertEqual(screen.parse_size(" 1920X1080\n"), (1920, 1080))
        for bad in ("", "1920", "1080x1920", "1000x1000", "0x0", "1920x1080; rm -rf x", "-1920x1080"):
            with self.assertRaises(ValueError, msg=bad):
                screen.parse_size(bad)

    def test_broken_kscreen_never_crashes(self):
        for out in ("", "no es json", "{}", "[]", '{"outputs":[{"enabled":true,"connected":true,"modes":null}]}'):
            r = mock.Mock(returncode=0, stdout=out)
            with mock.patch.object(subprocess, "run", return_value=r), mock.patch.object(screen.glob, "glob", lambda p: []):
                self.assertEqual(screen.detect(), [], out)

    def test_portrait_screen_asks_for_resolution(self):
        with mock.patch.object(screen, "detect", lambda: [("DSI-1", 1080, 1920)]), self.assertRaises(ValueError):
            screen.choose(None)


class LayoutTest(unittest.TestCase):
    def test_16_9_keeps_exact_layout(self):
        strip = [{k: v for k, v in c.items() if k != "id"} for c in P.default_profile()["controls"]]
        for w, h in SIZES[:6]:
            self.assertEqual([{k: v for k, v in c.items() if k != "id"} for c in P.default_profile(w, h)["controls"]], strip)

    def test_other_shapes_keep_distance_to_edges(self):
        for w, h in SIZES[6:]:
            u = min(w / 1366, h / 768)
            c = {x.get("key") or x["type"]: x for x in P.default_profile(w, h)["controls"]}
            self.assertAlmostEqual((1 - c["KEY_SPACE"]["x"]) * w, (1366 - 1313) * u, places=6)
            self.assertAlmostEqual((1 - c["KEY_SPACE"]["y"]) * h, (768 - 530) * u, places=6)
            self.assertAlmostEqual(c["dpad"]["x"] * w, 228 * u, places=6)
            self.assertAlmostEqual(c["KEY_1"]["y"] * h, 160 * u, places=6)
            self.assertAlmostEqual(c["dpad"]["radius"] * h, .108 * 768 * u, places=6)
            for k in c.values():
                self.assertTrue(0 < k["x"] < 1 and 0 < k["y"] < 1, (w, h, k))

    def test_camera_is_safe_on_every_screen(self):
        import evdev
        from ffmapper.engine import Engine
        from tests.test_engine import FakeInj
        for w, h in SIZES:
            with self.subTest(size=f"{w}x{h}"), mock.patch.object(evdev, "UInput", mock.MagicMock()):
                inj = FakeInj()
                inj.display_w, inj.display_h = w, h
                e = Engine(inj, P.default_profile(w, h), log=lambda *a: None)
                u, pts = layout.unit(w, h), e.cam_press_points()
                self.assertTrue(pts)
                start = e.cam_start_point(pts)
                self.assertIsNotNone(start)
                for x, y in (*pts, start):
                    self.assertGreaterEqual(x / w, 843 / 1366)                # lejos de la mitad del joystick
                    self.assertTrue(0 < x < w and 0 < y < h)
                    self.assertGreaterEqual(min(((x - a) ** 2 + (y - b) ** 2) ** .5 for a, b in e._obstacles()), 89.9 * u)
                cx, cy, hw, hh = e.cam_zone()
                self.assertGreaterEqual((cx - hw) / w, 843 / 1366)
                self.assertTrue(hw > 0 and hh > 0 and cx + hw < w and cy + hh < h)


def have_requirements():
    code = ("import evdev, cairo, gi; gi.require_version('Gtk','4.0'); gi.require_version('Gtk4LayerShell','1.0')")
    return bool(shutil.which("adb") and shutil.which("bash")
                and subprocess.run(["python3", "-c", code], capture_output=True).returncode == 0)


class InstallTest(unittest.TestCase):
    """El install.sh real, con otra carpeta personal (con espacios y ñ) y una pantalla simulada."""

    def setUp(self):
        if os.geteuid() == 0 or not have_requirements():
            self.skipTest("faltan requisitos del mapeador (o se ejecuta como root)")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home, self.bin = os.path.join(self.tmp.name, "mi peña"), os.path.join(self.tmp.name, "bin")
        self.src = os.path.join(self.tmp.name, "src")
        os.mkdir(self.home)
        os.mkdir(self.bin)
        shutil.copytree(ROOT, self.src, ignore=shutil.ignore_patterns(".git", "__pycache__", "build"))
        for tool in ("kbuildsycoca6", "update-desktop-database"):
            self.tool(tool, f'echo {tool} >> "$HOME/llamadas"')
        self.tool("gdbus", 'echo "(false,)"')
        self.display(output("eDP-1", 1920, 1080))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
        self.env.update(HOME=self.home, PATH=self.bin + ":" + os.environ["PATH"], PYTHONDONTWRITEBYTECODE="1")
        self.data = os.path.join(self.home, ".local/share")
        self.profile = os.path.join(self.home, ".config/ffmapper/freefire.json")
        self.desktop = os.path.join(self.data, "applications/ffmapper-freefire.desktop")

    def tool(self, name, body):
        path = os.path.join(self.bin, name)
        with open(path, "w") as f:
            f.write("#!/bin/sh\n" + body + "\n")
        os.chmod(path, 0o755)

    def display(self, *outputs):
        self.tool("kscreen-doctor", "cat <<'X'\n" + kde(*outputs) + "\nX")

    def install(self, *args, ok=True):
        r = subprocess.run([os.path.join(self.src, "install.sh"), *args], env=self.env, cwd="/", text=True,
                           capture_output=True, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(r.returncode == 0, ok, r.stdout + r.stderr)
        self.assertEqual([f for f in (os.listdir(self.data) if os.path.isdir(self.data) else [])
                          if f.startswith(".ffmapper")], [], "quedan archivos temporales")
        return r.stdout + r.stderr

    def space(self):
        with open(self.profile) as f:
            return next(c for c in json.load(f)["controls"] if c.get("key") == "KEY_SPACE")

    def test_install_without_free_fire_creates_menu_entry(self):
        self.install()                              # antes fallaba aquí si Droidloom aún no tenía Free Fire
        self.assertAlmostEqual(self.space()["x"], 1313 / 1366)
        d = configparser.ConfigParser(interpolation=None)
        d.optionxform = str
        d.read(self.desktop)
        entry = d["Desktop Entry"]
        launcher = os.path.join(self.home, ".local/bin/ffmapper")
        self.assertEqual((entry["Exec"], entry["Icon"]), (f'"{launcher}"', "input-gaming"))
        self.assertTrue(os.stat(launcher).st_mode & stat.S_IXUSR)
        if shutil.which("desktop-file-validate"):
            r = subprocess.run(["desktop-file-validate", self.desktop], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout)
        with open(os.path.join(self.home, "llamadas")) as f:
            self.assertIn("kbuildsycoca6", f.read())
        r = subprocess.run([launcher, "--help"], env=self.env, cwd="/", capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)     # la copia instalada arranca, aun con espacios y ñ
        self.assertIn("--edit", r.stdout)

    def test_uses_free_fire_icon_from_droidloom(self):
        os.makedirs(os.path.dirname(self.desktop))
        for name, pkg, icon in (("a", "otra.app", "malo"), ("b", "com.dts.freefireth", "icono-ff")):
            with open(os.path.join(self.data, f"applications/droidloom-{name}.desktop"), "w") as f:
                f.write(f"[Desktop Entry]\nIcon={icon}\nX-Droidloom-Package={pkg}\n")
        self.install()
        with open(self.desktop) as f:
            self.assertIn("\nIcon=icono-ff\n", f.read())

    def test_maps_for_detected_screen(self):
        self.display(output("HDMI-A-1", 1920, 1080, 2), output("DP-1", 3440, 1440, 1))
        self.assertIn("3440x1440", self.install())
        self.assertAlmostEqual((1 - self.space()["x"]) * 3440, 53 * 1440 / 768, places=4)

    def test_update_never_touches_existing_profile(self):
        os.makedirs(os.path.dirname(self.profile))
        with open(self.profile, "w") as f:
            f.write('{"mio": 1}')
        self.display(output("DP-1", 3440, 1440))
        self.assertIn("no se cambia", self.install())
        self.install("--resolucion", "1920x1200")
        with open(self.profile) as f:
            self.assertEqual(f.read(), '{"mio": 1}')
        self.install("--nuevo-mapeo")               # sólo si se pide, y con copia
        self.assertTrue(self.space())
        backups = [f for f in os.listdir(os.path.dirname(self.profile)) if f.endswith(".bak")]
        self.assertEqual(len(backups), 1)
        with open(os.path.join(os.path.dirname(self.profile), backups[0])) as f:
            self.assertEqual(f.read(), '{"mio": 1}')

    def test_failures_change_nothing(self):
        def nothing(*args):
            self.install(*args, ok=False)
            self.assertFalse(os.path.exists(os.path.join(self.data, "ffmapper")))
            self.assertFalse(os.path.exists(self.desktop))
            self.assertFalse(os.path.exists(self.profile))
        nothing("--resolucion", "hola")
        nothing("--no-existe")
        self.display(output("DSI-1", 1080, 1920))
        nothing()                                   # pantalla en vertical y nadie a quien preguntar
        self.display(output("eDP-1", 1920, 1080))
        self.tool("gdbus", 'echo "(true,)"')
        nothing()                                   # mapeador abierto
        self.tool("gdbus", 'echo "(false,)"')
        with open(os.path.join(self.src, "android/FFInject.java"), "a") as f:
            f.write("// cambiado\n")
        nothing()                                   # el componente ya compilado no es de este código

    def test_uninstall_keeps_profile(self):
        self.install()
        self.install("--desinstalar")
        self.assertFalse(os.path.exists(os.path.join(self.data, "ffmapper")))
        self.assertFalse(os.path.exists(self.desktop))
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local/bin/ffmapper")))
        self.assertTrue(os.path.exists(self.profile))


class PrebuiltTest(unittest.TestCase):
    def test_prebuilt_component_matches_source(self):
        """Si falla: recompila android/ffmapper.dex y actualiza prebuilt.sha256 (ver README)."""
        with open(os.path.join(ROOT, "android/prebuilt.sha256")) as f:
            sums = dict(reversed(line.split()) for line in f)
        self.assertEqual(set(sums), {"FFInject.java", "ffmapper.dex"})
        for name, digest in sums.items():
            with open(os.path.join(ROOT, "android", name), "rb") as f:
                self.assertEqual(hashlib.sha256(f.read()).hexdigest(), digest, name)


if __name__ == "__main__":
    unittest.main()
