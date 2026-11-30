"""Editor de controles con GTK real. Se ejecuta con tests/run_gui.sh (sesión virtual aislada)."""
import os
import tempfile
import unittest
from unittest import mock

GUI = os.environ.get("FFMAPPER_GUI_TEST")


@unittest.skipUnless(GUI, "usa tests/run_gui.sh")
class OverlayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import evdev
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import GLib, Gtk
        cls.Gtk, cls.ctx = Gtk, GLib.MainContext.default()
        cls.patch = mock.patch.object(evdev, "UInput", mock.MagicMock())
        cls.patch.start()
        cls.app = Gtk.Application(application_id="io.ffmapper.Test")
        cls.app.register(None)

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()

    def setUp(self):
        from ffmapper import overlay as O, profile as P
        from ffmapper.engine import Engine
        from tests.test_engine import FakeInj
        self.P, self.dir = P, tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        for k, v in (("CONFIG_DIR", self.dir.name), ("PROFILE_PATH", os.path.join(self.dir.name, "p.json"))):
            p = mock.patch.object(P, k, v)
            p.start()
            self.addCleanup(p.stop)
        self.inj = FakeInj()
        self.eng = Engine(self.inj, P.default_profile(), log=lambda *a: None)
        self.eng.set_focus(True)
        self.ov = O.Overlay(self.app, self.eng, log=lambda *a: None)
        self.addCleanup(self.ov.win.destroy)
        self.pump()

    def pump(self, n=200):
        for _ in range(n):
            self.ctx.iteration(False)

    def render(self, name=None, size=(1366, 768)):
        import cairo
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)
        self.ov.draw(self.ov.area, cairo.Context(surf), *size)
        if name and os.environ.get("FFMAPPER_GUI_OUT"):
            surf.write_to_png(os.path.join(os.environ["FFMAPPER_GUI_OUT"], name + ".png"))

    def aim(self):
        return next(c for c in self.ov.prof["controls"] if c["type"] == "aim")

    def widgets(self, w, kind):
        out, ch = [], w.get_first_child()
        while ch:
            if isinstance(ch, kind):
                out.append(ch)
            out += self.widgets(ch, kind)
            ch = ch.get_next_sibling()
        return out

    def drag_fire(self, dx, dy):
        x, y = self.ov.to_screen(self.aim()["fire_x"], self.aim()["fire_y"])
        self.assertEqual(self.ov.hit(x, y)[1], "fire")
        self.ov.on_drag_begin(None, x, y)
        self.ov.on_drag_update(None, dx, dy)
        self.ov.on_drag_end(None, dx, dy)
        self.render()

    def key(self, name, state=0):
        from evdev import ecodes
        from gi.repository import Gdk
        return self.ov.on_key(None, 0, ecodes.ecodes[name] + 8, Gdk.ModifierType(state))

    def test_drag_nudge_save_and_restore(self):
        from gi.repository import Gdk
        x0, y0 = self.aim()["fire_x"], self.aim()["fire_y"]
        self.ov.enter_edit()
        self.render()
        self.drag_fire(50, -30)
        self.assertAlmostEqual(self.aim()["fire_x"] * 1366, x0 * 1366 + 50, places=3)
        self.assertTrue(self.key("KEY_LEFT"))
        self.assertTrue(self.key("KEY_DOWN", Gdk.ModifierType.SHIFT_MASK))
        self.assertAlmostEqual(self.aim()["fire_x"] * 1366, x0 * 1366 + 49, places=3)
        self.assertAlmostEqual(self.aim()["fire_y"] * 768, y0 * 768 - 20, places=3)
        self.render("editor_disparo")
        self.assertEqual(self.inj.fingers, {})              # editar nunca toca el juego
        self.assertEqual(self.inj.downs, [])
        moved = (self.aim()["fire_x"], self.aim()["fire_y"])
        self.ov.save_and_close()
        self.assertFalse(self.ov.editing)
        saved = next(c for c in self.P.load_profile()["controls"] if c["type"] == "aim")
        self.assertEqual((saved["fire_x"], saved["fire_y"]), moved)    # persiste
        self.assertEqual(tuple(saved["fire_prev"]), (x0, y0))
        # reabrir: se puede volver a la anterior, con los valores exactos
        self.ov.enter_edit()
        self.render()
        self.ov.open_props(self.aim(), 600, 300, "fire")
        self.pump()
        back = next(b for b in self.widgets(self.ov.popover, self.Gtk.Button)
                    if (b.get_label() or "").startswith("Restaurar"))
        self.assertTrue(back.get_sensitive())
        back.emit("clicked")
        self.assertEqual((self.aim()["fire_x"], self.aim()["fire_y"]), (x0, y0))
        self.ov.close_popover()
        self.pump()
        self.ov.save_and_close()

    def test_cancel_discards(self):
        before = self.aim()["fire_x"]
        self.ov.enter_edit()
        self.render()
        self.drag_fire(50, 0)
        self.ov.cancel_edit()
        self.assertEqual(self.aim()["fire_x"], before)

    def test_delete_never_removes_aim_from_fire(self):
        self.ov.enter_edit()
        self.render()
        self.drag_fire(10, 0)
        self.key("KEY_DELETE")
        self.assertTrue(self.aim())

    def test_save_error_keeps_editor_open(self):
        self.ov.enter_edit()
        self.render()
        self.drag_fire(50, 0)
        with mock.patch.object(self.P, "save_profile", side_effect=OSError(28, "Sin espacio")):
            self.ov.save_and_close()
        self.assertTrue(self.ov.editing)
        self.assertIn("Sin espacio", self.ov.toast)
        self.ov.cancel_edit()

    def test_aim_properties_edit_profile(self):
        self.ov.enter_edit()
        self.render()
        self.ov.open_props(self.aim(), 600, 300, "body")
        self.pump()
        drops = self.widgets(self.ov.popover, self.Gtk.DropDown)
        self.assertEqual(len(drops), 1)
        for k, mode in enumerate(self.P.FIRE_MODE_NAMES):
            drops[0].set_selected(k)
            self.assertEqual(self.aim()["fire_mode"], mode)
        labels = [l.get_text() for l in self.widgets(self.ov.popover, self.Gtk.Label)]
        for t in ("Sensibilidad X", "Sensibilidad Y", "Velocidad de apuntado", "Zona muerta del ratón",
                  "Aceleración del ratón", "Suspender (liberar cursor)", "Iniciar/Detener"):
            self.assertIn(t, labels)
        self.ov.close_popover()
        self.pump()
        self.ov.cancel_edit()

    def test_position_matches_after_resize_and_borders(self):
        aim = self.aim()
        aim.update(fire_x=.85, fire_y=.72)
        for geom, size in (((0, 0, 1366, 768), (1366, 768)), ((100, 60, 800, 600), (800, 600)),
                           ((33, 47, 1000, 500), (2000, 1000)), ((0, 28, 1920, 1052), (1920, 1052))):
            self.ov.set_geometry(*geom)
            self.inj.display_w, self.inj.display_h = size
            sx, sy = self.ov.to_screen(aim["fire_x"], aim["fire_y"])
            ax, ay = self.ov.to_android(sx, sy)
            ex, ey = self.eng.apos(aim, "fire_x", "fire_y")
            self.assertAlmostEqual(ax, ex, places=6)        # lo dibujado y lo tocado coinciden
            self.assertAlmostEqual(ay, ey, places=6)
            self.render()

    def test_pointer_is_centered_when_aiming(self):
        calls, nudges = [], []
        self.eng.place_pointer = lambda fx, fy: calls.append((fx, fy))
        self.eng.nudge_pointer = lambda: nudges.append(1)
        locked = [False]
        self.eng.pointer_locked = lambda: locked[0]

        def settle():
            import time
            self.ov.refresh()
            end = time.monotonic() + .2
            while time.monotonic() < end:
                self.ctx.iteration(False)
        self.ov.set_geometry(0, 0, 1366, 768)
        settle()
        self.eng.set_aim(True)
        settle()
        self.assertEqual(calls, [(.5, .5)])                 # al pulsar Tab
        self.assertEqual(self.ov.area.get_cursor().get_name(), "none")
        locked[0] = True
        settle()
        self.assertEqual(len(calls), 2)                     # y al quedar todo capturado
        settle()
        self.assertEqual(len(calls), 2)
        self.eng.set_aim(False)
        settle()
        self.assertEqual(len(calls), 2)
        self.assertTrue(nudges)
        self.assertIsNone(self.ov.area.get_cursor())
        locked[0] = False
        self.ov.set_geometry(0, 0, 683, 384)                # ventana en una esquina: su centro
        self.eng.set_aim(True)
        settle()
        self.assertEqual(calls[-1], (.25, .25))

    def drag_panel(self, path):
        """Arrastra el panel por su título como lo haría GTK, que da el desplazamiento respecto al
        widget del gesto DONDE ESTÁ AHORA. Devuelve las posiciones del panel tras cada paso."""
        from gi.repository import Graphene
        root, header = self.ov.root, self.ov.panel.get_first_child()
        gest = None
        for w in (header, root):
            ctl = w.observe_controllers()
            for i in range(ctl.get_n_items()):
                if isinstance(ctl.get_item(i), self.Gtk.GestureDrag):
                    gest = gest or ctl.get_item(i)
        self.assertIsNotNone(gest, "no hay gesto para arrastrar el panel")
        w = gest.get_widget()

        def local(x, y):
            ok, q = root.compute_point(w, Graphene.Point().init(x, y))
            self.assertTrue(ok)
            return q.x, q.y
        ok, b = header.compute_bounds(root)
        px, py = b.get_x() + 20, b.get_y() + b.get_height() / 2
        sx, sy = local(px, py)
        gest.emit("drag-begin", sx, sy)
        res = []
        for dx, dy in path:
            x, y = local(px + dx, py + dy)
            gest.emit("drag-update", x - sx, y - sy)
            self.settle_layout()
            ok, q = self.ov.panel.compute_bounds(root)
            res.append((round(q.get_x()), round(q.get_y())))
        gest.emit("drag-end", x - sx, y - sy)
        return res

    def settle_layout(self):
        import time
        end = time.monotonic() + .08
        while time.monotonic() < end:
            self.ctx.iteration(False)

    def test_panel_follows_pointer_without_jumping(self):
        self.ov.enter_edit()
        self.settle_layout()
        ok, b = self.ov.panel.compute_bounds(self.ov.root)
        x0, y0 = round(b.get_x()), round(b.get_y())
        path = [(-10 * k, 0) for k in range(1, 13)]
        got = self.drag_panel(path)
        want = [(x0 + dx, y0 + dy) for dx, dy in path]
        for g, w in zip(got, want):
            self.assertLessEqual(abs(g[0] - w[0]) + abs(g[1] - w[1]), 2, f"el panel hizo {got}; debía hacer {want}")
        self.ov.cancel_edit()

    def test_panel_moves_only_from_its_title(self):
        self.ov.enter_edit()
        self.settle_layout()
        ok, b = self.ov.panel.compute_bounds(self.ov.root)
        before = round(b.get_x()), round(b.get_y())
        g = mock.Mock()
        for x, y in ((b.get_x() + 40, b.get_y() + b.get_height() - 60), (300, 300)):
            self.ov.on_panel_drag_begin(g, x, y)
            self.ov.on_panel_drag_update(g, -50, 20)
            g.set_state.assert_called_with(self.Gtk.EventSequenceState.DENIED)
        self.settle_layout()
        ok, b = self.ov.panel.compute_bounds(self.ov.root)
        self.assertEqual((round(b.get_x()), round(b.get_y())), before)
        self.ov.cancel_edit()

    def test_panel_never_leaves_screen_while_dragging(self):
        self.ov.enter_edit()
        self.settle_layout()
        W, H = self.ov.area.get_width(), self.ov.area.get_height()
        pw, ph = self.ov.panel.get_width(), self.ov.panel.get_height()
        for dx, dy in ((3000, 0), (-3000, 0), (0, 3000), (0, -3000)):
            x, y = self.drag_panel([(dx / 2, dy / 2), (dx, dy)])[-1]
            self.assertTrue(0 <= x <= max(0, W - pw) and 0 <= y <= max(0, H - ph), (x, y, pw, ph, W, H))
            self.assertEqual((self.ov.panel.get_width(), self.ov.panel.get_height()), (pw, ph))
        self.ov.cancel_edit()

    def test_drag_cancel_releases_touch(self):
        self.ov.on_drag_begin(None, 300, 300)
        self.assertIn(9, self.inj.fingers)
        self.ov.on_drag_cancel(None, None)
        self.assertEqual(self.inj.fingers, {})


if __name__ == "__main__":
    unittest.main()
