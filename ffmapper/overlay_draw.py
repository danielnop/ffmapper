"""Dibujo de los controles, la mira y los avisos sobre el juego."""
import math

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
gi.require_foreign("cairo")
from gi.repository import Pango, PangoCairo  # noqa: E402

from . import keys as K  # noqa: E402

ORANGE = (1.0, 0.55, 0.0)
WHITE = (1, 1, 1)


def rgb(hexs):
    hexs = hexs.lstrip("#")
    return tuple(int(hexs[i:i + 2], 16) / 255 for i in (0, 2, 4))


class DrawingMixin:
    def text(self, cr, s, x, y, size=11, color=WHITE, bold=True, alpha=1.0, anchor="c"):
        layout = PangoCairo.create_layout(cr)
        fd = Pango.FontDescription.from_string(f"Sans {'Bold ' if bold else ''}{size}")
        layout.set_font_description(fd)
        layout.set_text(s, -1)
        w, h = layout.get_pixel_size()
        if anchor == "c":
            x, y = x - w / 2, y - h / 2
        cr.set_source_rgba(0, 0, 0, 0.7 * alpha)
        cr.move_to(x + 1, y + 1)
        PangoCairo.show_layout(cr, layout)
        cr.set_source_rgba(*color, alpha)
        cr.move_to(x, y)
        PangoCairo.show_layout(cr, layout)
        return w, h

    def key_bubble(self, cr, x, y, label, alpha, sel=False, capturing=False, minr=15):
        layout_w = max(minr * 2, 14 + 8 * len(label))
        r = minr
        w = max(layout_w, 2 * r)
        cr.new_path()
        cr.arc(x - w / 2 + r, y, r, math.pi / 2, 3 * math.pi / 2)
        cr.arc(x + w / 2 - r, y, r, -math.pi / 2, math.pi / 2)
        cr.close_path()
        if capturing:
            cr.set_source_rgba(*ORANGE, 0.95)
        else:
            cr.set_source_rgba(0.08, 0.08, 0.1, 0.62 * alpha + (0.2 if self.editing else 0))
        cr.fill_preserve()
        cr.set_line_width(2.5 if sel else 1.5)
        cr.set_source_rgba(*(ORANGE if sel else WHITE), (0.95 if sel else 0.55) * max(alpha, 0.5))
        cr.stroke()
        self.text(cr, "…" if capturing else label, x, y, 10, (0.1, 0.1, 0.1) if capturing else WHITE,
                  alpha=max(alpha, 0.85) if self.editing else alpha)
        return w, 2 * r

    def is_cap(self, c, field):
        return self.capture == (c["id"], field)

    def draw(self, area, cr, W, H):
        self.screen = (W, H)
        self.parts = []
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        if not self.visible():
            return
        e = self.eng
        prof = self.prof
        if self.editing:
            cr.set_source_rgba(0, 0, 0, 0.38)
            cr.paint()
        show = self.editing or (prof.get("show_hints", True) and not e.typing and not e.paused)
        alpha = 1.0 if self.editing else prof.get("hint_opacity", 0.65)
        if show:
            for c in prof["controls"]:
                if not self.editing and e.aim_on and not e.aim_suspended and c["type"] == "aim":
                    continue
                self.draw_control(cr, c, alpha)

        self.draw_crosshair(cr)
        if self.editing:
            self.text(cr, "Arrastra o usa las flechas (Shift: 10 px) · Clic: asignar tecla · Clic derecho: ajustes · "
                          "Supr: borrar · Rueda sobre D-pad: tamaño · /: guardar · Esc: cancelar",
                      W / 2, H - 18, 10, (0.9, 0.9, 0.9), bold=False)
            if self.capture:
                self.text(cr, "Pulsa una tecla o botón del ratón para asignarla (Esc cancela)",
                          W / 2, 60, 13, ORANGE)

        if self.toast:
            layout_w = 16 + 7.5 * len(self.toast)
            x, y = W / 2, 44
            cr.new_path()
            cr.rectangle(x - layout_w / 2, y - 14, layout_w, 28)
            cr.set_source_rgba(0.08, 0.08, 0.1, 0.8)
            cr.fill()
            self.text(cr, self.toast, x, y, 11)

    def draw_crosshair(self, cr):
        aim = next((c for c in self.prof["controls"] if c["type"] == "aim"), None)
        if aim and self.eng.aim_on and not self.eng.aim_suspended and not self.editing and aim.get("crosshair", True):
            gx, gy, gw, gh = self.geom
            cx, cy = gx + gw / 2, gy + gh / 2
            s = aim.get("crosshair_size", 18)
            col = rgb(aim.get("crosshair_color", "#ff3b3b"))
            cr.set_line_width(2)
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                cr.move_to(cx + dx * 4, cy + dy * 4)
                cr.line_to(cx + dx * s / 2 + dx * 4, cy + dy * s / 2 + dy * 4)
            cr.set_source_rgba(0, 0, 0, 0.6)
            cr.set_line_width(4)
            cr.stroke_preserve()
            cr.set_source_rgba(*col, 0.95)
            cr.set_line_width(2)
            cr.stroke()
            cr.arc(cx, cy, 1.6, 0, 2 * math.pi)
            cr.set_source_rgba(*col, 1)
            cr.fill()

    def add_part(self, cid, part, x, y, w, h):
        self.parts.append((cid, part, x - w / 2, y - h / 2, w, h))

    def draw_control(self, cr, c, alpha):
        sel = self.editing and c["id"] == self.selected
        x, y = self.to_screen(c["x"], c["y"])
        draw = {"dpad": self.draw_dpad, "aim": self.draw_aim, "swipe": self.draw_swipe}.get(c["type"], self.draw_button)
        draw(cr, c, x, y, sel, alpha)

    def draw_button(self, cr, c, x, y, sel, alpha):
        lab = K.label(c.get("key")) if c.get("key") else "?"
        if c["type"] == "freelook":
            lab = "👁 " + lab
        w, h = self.key_bubble(cr, x, y, lab, alpha, sel, self.is_cap(c, "key"))
        if c["type"] == "repeat":
            cr.arc(x + w / 2 - 3, y - h / 2 + 3, 6, 0, 2 * math.pi)
            cr.set_source_rgba(*ORANGE, 0.9 * max(alpha, .6))
            cr.fill()
            self.text(cr, "⟳", x + w / 2 - 3, y - h / 2 + 3, 7, (0, 0, 0))
        self.add_part(c["id"], "key", x, y, w + 6, h + 6)

    def draw_dpad(self, cr, c, x, y, sel, alpha):
        r = self.rpx(c["radius"])
        cr.new_path()
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.set_source_rgba(0.08, 0.08, 0.1, (0.25 if self.editing else 0.15) * alpha + 0.05)
        cr.fill_preserve()
        cr.set_line_width(2.5 if sel else 1.5)
        cr.set_source_rgba(*(ORANGE if sel else WHITE), 0.7 * max(alpha, 0.5))
        cr.stroke()
        if self.editing:
            cr.arc(x, y, self.rpx(c.get("radius1", 0.06)), 0, 2 * math.pi)
            cr.set_dash([4, 4])
            cr.set_source_rgba(1, 1, 1, 0.35)
            cr.set_line_width(1)
            cr.stroke()
            cr.set_dash([])
        for d, (dx, dy) in (("up", (0, -1)), ("down", (0, 1)), ("left", (-1, 0)), ("right", (1, 0))):
            px, py = x + dx * r, y + dy * r
            w, h = self.key_bubble(cr, px, py, K.label(c.get(d)), alpha, sel, self.is_cap(c, d), 13)
            self.add_part(c["id"], d, px, py, w + 4, h + 4)
        if self.editing:
            # agarradera para redimensionar
            hx, hy = x + r * 0.707, y + r * 0.707
            cr.rectangle(hx - 6, hy - 6, 12, 12)
            cr.set_source_rgba(*ORANGE, 0.95)
            cr.fill()
            self.add_part(c["id"], "resize", hx, hy, 18, 18)
            if c.get("mod1"):
                self.text(cr, "Mod: " + K.label(c["mod1"]), x, y + r * 0.45, 9, alpha=0.9)
        self.add_part(c["id"], "body", x, y, r * 1.2, r * 1.2)

    def draw_aim(self, cr, c, x, y, sel, alpha):
        r = 24
        cr.new_path()
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.set_source_rgba(0.08, 0.08, 0.1, 0.55 * alpha + 0.1)
        cr.fill_preserve()
        cr.set_line_width(2.5 if sel else 1.5)
        cr.set_source_rgba(*(ORANGE if sel else WHITE), 0.8 * max(alpha, 0.5))
        cr.stroke()
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            cr.move_to(x + dx * 8, y + dy * 8)
            cr.line_to(x + dx * 18, y + dy * 18)
        cr.stroke()
        cap = self.is_cap(c, "toggle")
        self.key_bubble(cr, x, y + r + 14, K.label(c.get("toggle")), alpha, sel, cap, 11)
        self.add_part(c["id"], "toggle", x, y + r + 14, 50, 24)
        self.add_part(c["id"], "body", x, y, 2 * r + 6, 2 * r + 6)
        if self.editing:
            self.text(cr, "Apuntar / cámara", x, y - r - 12, 9)
            self.draw_camera_zone(cr, c, sel)
        if c.get("fire_left_click", True):
            fx, fy = self.to_screen(c["fire_x"], c["fire_y"])
            if self.editing:
                cr.move_to(x, y)
                cr.line_to(fx, fy)
                cr.set_dash([3, 5])
                cr.set_source_rgba(1, 1, 1, 0.35)
                cr.stroke()
                cr.set_dash([])
            self.draw_fire(cr, c, fx, fy, alpha)

    def draw_camera_zone(self, cr, c, sel):
        # zona por la que se mueve el dedo de la cámara (ya recortada para no pisar
        # botones): se arrastra desde su etiqueta
        gx, gy, gw, gh = self.geom
        ecx, ecy, ehw, ehh = self.eng.cam_zone_for(self.prof)
        zx, zy = gx + ecx / self.eng.AW * gw, gy + ecy / self.eng.AH * gh
        hw, hh = ehw / self.eng.AW * gw, ehh / self.eng.AH * gh
        cr.rectangle(zx - hw, zy - hh, 2 * hw, 2 * hh)
        cr.set_dash([6, 6])
        cr.set_line_width(1.5)
        cr.set_source_rgba(0.4, 0.9, 1.0, 0.7)
        cr.stroke()
        cr.set_dash([])
        lx, ly = zx - hw + 70, zy - hh + 12
        self.key_bubble(cr, lx, ly, "⠿ zona cámara", 1.0, sel, False, 10)
        self.add_part(c["id"], "zone", lx, ly, 130, 22)

    def draw_swipe(self, cr, c, x, y, sel, alpha):
        r = self.rpx(c["radius"])
        cr.new_path()
        cr.arc(x, y, 6, 0, 2 * math.pi)
        cr.set_source_rgba(*(ORANGE if sel else WHITE), 0.8)
        cr.fill()
        cr.arc(x, y, r, 0, 2 * math.pi)
        cr.set_dash([2, 6])
        cr.set_line_width(1.5)
        cr.set_source_rgba(1, 1, 1, 0.4 * max(alpha, 0.5))
        cr.stroke()
        cr.set_dash([])
        for d, (dx, dy) in (("up", (0, -1)), ("down", (0, 1)), ("left", (-1, 0)), ("right", (1, 0))):
            if not c.get(d) and not self.editing:
                continue
            px, py = x + dx * r, y + dy * r
            w, h = self.key_bubble(cr, px, py, K.label(c.get(d)) if c.get(d) else "·", alpha, sel,
                                   self.is_cap(c, d), 12)
            self.add_part(c["id"], d, px, py, w + 4, h + 4)
        if self.editing:
            self.text(cr, "Deslizar", x, y + 16, 8)
        self.add_part(c["id"], "body", x, y, 24, 24)

    def draw_fire(self, cr, c, fx, fy, alpha):
        chosen = self.editing and c["id"] == self.selected and self.selected_part == "fire"
        cr.new_path()
        cr.arc(fx, fy, 24 if self.editing else 20, 0, 2 * math.pi)
        cr.set_source_rgba(0.75, 0.15, 0.1, (0.35 if self.editing else 0.55) * alpha + 0.1)
        cr.fill_preserve()
        cr.set_source_rgba(*(ORANGE if chosen else WHITE), 0.95 if chosen else 0.7 * max(alpha, 0.5))
        cr.set_line_width(3 if chosen else 1.5)
        cr.stroke()
        if not self.editing:
            self.text(cr, "🔥", fx, fy - 2, 11)
            self.text(cr, "Clic izq", fx, fy + 30, 9, alpha=max(alpha, 0.7))
        else:
            # cruz en el punto EXACTO que se tocará, para centrarla sobre el botón del juego
            for col, width in (((0, 0, 0), 3), (WHITE, 1.2)):
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    cr.move_to(fx + dx * 3, fy + dy * 3)
                    cr.line_to(fx + dx * 34, fy + dy * 34)
                cr.set_source_rgba(*col, 0.85)
                cr.set_line_width(width)
                cr.stroke()
            self.text(cr, "🔥 Disparo (clic izq)", fx, fy - 46, 9, ORANGE if chosen else WHITE)
            self.text(cr, f"X {c['fire_x'] * self.eng.AW:.0f}  Y {c['fire_y'] * self.eng.AH:.0f}", fx, fy + 46, 9)
        self.add_part(c["id"], "fire", fx, fy, 68, 68)
