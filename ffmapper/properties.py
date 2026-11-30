"""Ajustes de un control (clic derecho en el editor)."""
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import keys as K  # noqa: E402
from . import profile as P  # noqa: E402

DIRECTIONS = (("up", "Arriba"), ("down", "Abajo"), ("left", "Izquierda"), ("right", "Derecha"))


class PropertiesForm:
    """Formulario que edita directamente el control `c`."""

    def __init__(self, overlay, c, part):
        self.ov, self.c = overlay, c
        self.W, self.H = overlay.eng.AW, overlay.eng.AH
        self.grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        for side in ("top", "bottom", "start", "end"):
            getattr(self.grid, f"set_margin_{side}")(8)
        self.row = 0
        title = Gtk.Label(label="Botón de disparo" if part == "fire" else P.TYPE_NAMES[c["type"]])
        title.add_css_class("ff-panel-title")
        self.add_wide(title)
        if part == "fire":
            self.fire_rows()
            return
        {"dpad": self.dpad_rows, "aim": self.aim_rows, "swipe": self.swipe_rows}.get(c["type"], self.button_rows)()
        self.add("X (px)", self.spin("x", 0, self.W, 1, 0, self.W))
        self.add("Y (px)", self.spin("y", 0, self.H, 1, 0, self.H))
        delete = Gtk.Button(label="Eliminar control")
        delete.add_css_class("ff-danger")
        delete.connect("clicked", lambda *_: overlay.delete_control(c["id"]))
        self.add_wide(delete)

    # ---- filas
    def add(self, label, widget):
        lab = Gtk.Label(label=label)
        lab.set_xalign(0)
        self.grid.attach(lab, 0, self.row, 1, 1)
        self.grid.attach(widget, 1, self.row, 1, 1)
        self.row += 1

    def add_wide(self, widget):
        self.grid.attach(widget, 0, self.row, 2, 1)
        self.row += 1

    def set(self, field, value):
        self.c[field] = value
        self.ov.area.queue_draw()

    # ---- campos
    def key_button(self, field, allow_clear=True):
        button = Gtk.Button(label=K.label(self.c.get(field)) if self.c.get(field) else "(ninguna)")

        def capture(_b):
            self.ov.capture = (self.c["id"], field)
            self.ov.close_popover()
            self.ov.area.queue_draw()
        button.connect("clicked", capture)
        if not allow_clear:
            return button

        def clear(_b):
            button.set_label("(ninguna)")
            self.set(field, "")
        remove = Gtk.Button(label="✕")
        remove.set_tooltip_text("Quitar tecla")
        remove.connect("clicked", clear)
        box = Gtk.Box(spacing=4)
        box.append(button)
        box.append(remove)
        return box

    def spin(self, field, lo, hi, step, digits=0, scale=1.0):
        s = Gtk.SpinButton.new_with_range(lo, hi, step)
        s.set_digits(digits)
        s.set_value(self.c.get(field, lo) * scale)
        s.connect("value-changed", lambda w: self.set(field, w.get_value() / scale))
        return s

    def switch(self, field):
        sw = Gtk.Switch()
        sw.set_active(bool(self.c.get(field)))
        sw.set_halign(Gtk.Align.START)
        sw.connect("notify::active", lambda w, _p: self.set(field, w.get_active()))
        return sw

    def choice(self, field, names, default):
        keys = list(names)
        d = Gtk.DropDown.new_from_strings([names[k] for k in keys])
        d.set_selected(keys.index(self.c.get(field) if self.c.get(field) in names else default))
        d.connect("notify::selected", lambda w, _p: self.c.__setitem__(field, keys[w.get_selected()]))
        return d

    # ---- contenido según el control
    def add_fire_mode(self):
        self.add("Al disparar, apuntar con", self.choice("fire_mode", P.FIRE_MODE_NAMES, P.DEFAULT_FIRE_MODE))

    def fire_rows(self):
        c, W, H = self.c, self.W, self.H
        sx, sy = self.spin("fire_x", 0, W, 1, 0, W), self.spin("fire_y", 0, H, 1, 0, H)
        self.add("X (px)", sx)
        self.add("Y (px)", sy)
        prev = self.ov.fire_previous(c)
        back = Gtk.Button(label="Restaurar posición anterior" + (
            f" ({prev[0] * W:.0f}, {prev[1] * H:.0f})" if prev else ""))
        back.set_sensitive(bool(prev))

        def restore(_b):
            # los campos redondean a píxeles: los valores exactos se ponen después
            sx.set_value(prev[0] * W)
            sy.set_value(prev[1] * H)
            c["fire_x"], c["fire_y"] = prev
            back.set_sensitive(False)
            self.ov.area.queue_draw()
        back.connect("clicked", restore)
        self.add_wide(back)
        self.add_fire_mode()

    def button_rows(self):
        self.add("Tecla", self.key_button("key"))
        if self.c["type"] == "repeat":
            self.add("Repetir hasta soltar", self.switch("until_release"))
            self.add("Número de toques", self.spin("count", 1, 50, 1))
            self.add("Intervalo (ms)", self.spin("interval_ms", 30, 1000, 10))
        elif self.c["type"] == "freelook":
            self.add("Sensibilidad", self.spin("sens", 0.1, 5, 0.05, 2))

    def dpad_rows(self):
        for field, name in DIRECTIONS:
            self.add(name, self.key_button(field))
        self.add("Modificador (caminar)", self.key_button("mod1"))
        self.add("Radio (px)", self.spin("radius", 10, 300, 1, 0, self.H))
        self.add("Radio con modificador (px)", self.spin("radius1", 5, 300, 1, 0, self.H))
        self.add("Tiempo de activación (ms)", self.spin("activation_ms", 10, 200, 5))

    def swipe_rows(self):
        for field, name in DIRECTIONS:
            self.add(name, self.key_button(field))
        self.add("Radio (px)", self.spin("radius", 10, 300, 1, 0, self.H))
        self.add("Duración (ms)", self.spin("duration_ms", 30, 1000, 10))
        self.add("Deslizar y mantener", self.switch("hold"))

    def aim_rows(self):
        self.add("Iniciar/Detener", self.key_button("toggle", False))
        self.add("Suspender (liberar cursor)", self.key_button("suspend"))
        self.add("Velocidad de apuntado", self.spin("aim_speed", 0.1, 5, 0.05, 2))
        self.add("Sensibilidad X", self.spin("sens_x", 0.05, 6, 0.05, 2))
        self.add("Sensibilidad Y", self.spin("sens_y", 0.05, 6, 0.05, 2))
        self.add("Compensar aceleración del juego", self.spin("game_accel", 0, 0.05, 0.001, 3))
        self.add("Zona muerta del ratón", self.spin("aim_deadzone", 0, 20, 0.5, 1))
        self.add("Aceleración del ratón", self.switch("accel"))
        self.add("Fuerza de la aceleración", self.spin("accel_strength", 0, 3, 0.05, 2))
        self.add("Zona de cámara: medio ancho (px)", self.spin("cam_w", 30, 500, 5, 0, self.W))
        self.add("Zona de cámara: medio alto (px)", self.spin("cam_h", 30, 380, 5, 0, self.H))
        self.add("Disparar con clic izquierdo", self.switch("fire_left_click"))
        self.add_fire_mode()
        self.add("Mira (crosshair)", self.switch("crosshair"))
        self.add("Tamaño de la mira", self.spin("crosshair_size", 6, 60, 1))


class PropertiesMixin:
    def close_popover(self):
        if self.popover:
            p = self.popover
            self.popover = None
            p.popdown()
            GLib.idle_add(lambda: (p.unparent(), False)[1])

    def open_props(self, c, x, y, part=None):
        self.close_popover()
        pop = Gtk.Popover()
        pop.add_css_class("ff-props")
        pop.set_parent(self.area)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        pop.set_pointing_to(rect)
        pop.set_autohide(True)
        pop.set_child(PropertiesForm(self, c, part).grid)
        self.show_popover(pop)

    def show_popover(self, pop):
        pop.connect("closed", lambda *_: self.popover is pop and self.close_popover())
        self.popover = pop
        pop.popup()
