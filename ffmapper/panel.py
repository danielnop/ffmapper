"""Panel flotante del editor: añadir controles y opciones generales."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gtk  # noqa: E402

from . import profile as P  # noqa: E402


class PanelMixin:
    def build_panel(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.add_css_class("ff-panel")
        box.set_halign(Gtk.Align.START)
        box.set_valign(Gtk.Align.START)
        box.set_size_request(230, -1)

        header = Gtk.Box(spacing=6)
        header.add_css_class("ff-drag")
        title = Gtk.Label(label="⠿  Controles del juego")
        title.add_css_class("ff-panel-title")
        title.set_xalign(0)
        header.append(title)
        box.append(header)
        self.panel_header = header

        sub = Gtk.Label(label="Añade un control y arrástralo\nsobre el botón del juego.")
        sub.add_css_class("ff-hint")
        sub.set_xalign(0)
        box.append(sub)

        self.add_buttons = {}
        for kind in ("tap", "repeat", "dpad", "aim", "freelook", "swipe"):
            b = Gtk.Button(label="+ " + P.TYPE_NAMES[kind])
            b.add_css_class("ff-add")
            b.set_tooltip_text(P.TYPE_DESCRIPTIONS[kind])
            b.get_child().set_xalign(0)
            b.connect("clicked", lambda _b, k=kind: self.add_control(k))
            box.append(b)
            self.add_buttons[kind] = b

        box.append(Gtk.Separator())
        self.hints_switch = Gtk.CheckButton(label="Mostrar teclas en el juego")
        self.hints_switch.connect("toggled", lambda b: self.work and self.work.__setitem__("show_hints", b.get_active()))
        box.append(self.hints_switch)
        self.diag_switch = Gtk.CheckButton(label="Registro de diagnóstico")
        self.diag_switch.set_tooltip_text("Anota clics y contactos táctiles (nunca qué teclas pulsas)\n"
                                          "en ~/.local/state/ffmapper/ffmapper.log")
        self.diag_switch.connect("toggled", lambda b: self.work and self.work.__setitem__("diagnostics", b.get_active()))
        box.append(self.diag_switch)
        lab = Gtk.Label(label="Opacidad de las teclas")
        lab.add_css_class("ff-hint")
        lab.set_xalign(0)
        box.append(lab)
        self.opacity = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.1, 1.0, 0.05)
        self.opacity.connect("value-changed",
                             lambda s: self.work and self.work.__setitem__("hint_opacity", round(s.get_value(), 2)))
        box.append(self.opacity)

        reset = Gtk.Button(label="Restaurar distribución predeterminada")
        reset.connect("clicked", lambda *_: self.reset_default())
        box.append(reset)
        box.append(Gtk.Separator())
        row = Gtk.Box(spacing=6, homogeneous=True)
        cancel = Gtk.Button(label="Cancelar")
        cancel.connect("clicked", lambda *_: self.cancel_edit())
        save = Gtk.Button(label="Guardar")
        save.add_css_class("ff-save")
        save.connect("clicked", lambda *_: self.save_and_close())
        row.append(cancel)
        row.append(save)
        box.append(row)
        box.set_margin_start(1366 - 260)
        box.set_margin_top(90)
        return box

    def sync_panel(self):
        if not self.work:
            return
        self.hints_switch.set_active(self.work.get("show_hints", True))
        self.diag_switch.set_active(bool(self.work.get("diagnostics", False)))
        self.opacity.set_value(self.work.get("hint_opacity", 0.65))
        has_aim = any(c["type"] == "aim" for c in self.work["controls"])
        self.add_buttons["aim"].set_sensitive(not has_aim)
        W = self.area.get_width() or self.screen[0]
        if self.panel.get_margin_start() > W - 200:
            self.panel.set_margin_start(max(0, W - 260))

    def on_panel_drag_begin(self, g, x, y):
        self.panel_origin = None
        ok, b = self.panel_header.compute_bounds(self.root)
        inside = ok and b.get_x() <= x <= b.get_x() + b.get_width() and b.get_y() <= y <= b.get_y() + b.get_height()
        if not (self.panel.get_visible() and inside):
            g.set_state(Gtk.EventSequenceState.DENIED)      # el clic sigue su camino normal
            return
        g.set_state(Gtk.EventSequenceState.CLAIMED)
        self.panel_origin = self.panel.get_margin_start(), self.panel.get_margin_top()

    def on_panel_drag_update(self, g, dx, dy):
        if self.panel_origin:
            self.move_panel(self.panel_origin[0] + dx, self.panel_origin[1] + dy)

    def move_panel(self, x, y):
        """Colocar el panel sin que se salga de la pantalla."""
        W, H = self.screen
        x = int(min(max(0, x), max(0, W - self.panel.get_width() - 8)))
        y = int(min(max(0, y), max(0, H - self.panel.get_height() - 8)))
        if (x, y) != (self.panel.get_margin_start(), self.panel.get_margin_top()):
            self.panel.set_margin_start(x)
            self.panel.set_margin_top(y)

    def clamp_panel(self):
        if self.panel.get_visible() and self.panel.get_width() > 0:
            self.move_panel(self.panel.get_margin_start(), self.panel.get_margin_top())

    def reset_default(self):
        d = P.default_profile(self.eng.AW, self.eng.AH)
        self.work["controls"] = d["controls"]
        self.selected = None
        self.capture = None
        self.sync_panel()
        self.area.queue_draw()
