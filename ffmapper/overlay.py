"""Overlay sobre Free Fire (GTK4 + layer-shell) y editor de controles."""
import time

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
gi.require_foreign("cairo")
from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell as LS  # noqa: E402

from . import keys as K  # noqa: E402
from .editor import EditorMixin  # noqa: E402
from .overlay_draw import DrawingMixin  # noqa: E402
from .panel import PanelMixin  # noqa: E402
from .properties import PropertiesMixin  # noqa: E402

CSS = b"""
window.ffmapper, window.ffmapper > * { background: transparent; }
.ff-pill { background: rgba(20,20,26,0.55); color: #fff; border-radius: 999px; padding: 2px 12px;
           border: 1px solid rgba(255,255,255,0.25); font-weight: 600; min-height: 22px; font-size: 12px; }
.ff-pill:hover { background: rgba(255,140,0,0.85); }
.ff-panel { background: rgba(22,22,30,0.94); color: #eee; border-radius: 12px;
            border: 1px solid rgba(255,255,255,0.12); padding: 10px; }
.ff-panel-title { font-weight: 800; font-size: 14px; color: #ffb347; }
.ff-drag { background: rgba(255,255,255,0.06); border-radius: 8px; padding: 4px; }
.ff-add { padding: 4px 8px; }
.ff-save { background: #ff8c00; color: #111; font-weight: 800; }
.ff-danger { background: #c0392b; color: #fff; }
.ff-hint { font-size: 11px; color: #aaa; }
popover.ff-props > contents { background: rgba(28,28,36,0.98); color: #eee; }
"""


class Overlay(DrawingMixin, EditorMixin, PanelMixin, PropertiesMixin):
    """Ventana transparente sobre el juego. El dibujo y el editor están en sus módulos."""

    def __init__(self, app, engine, log=print):
        self.app = app
        self.eng = engine
        self.log = log
        self.geom = (0, 0, 1366, 768)   # ventana de Free Fire en pantalla
        self.screen = (1366, 768)
        self.editing = False
        self.work = None                # copia del perfil mientras se edita
        self.selected = None            # id de control
        self.selected_part = None       # "fire" si lo elegido es el botón de disparo
        self.capture = None             # (id, campo) esperando una tecla
        self.drag = None
        self.panel_origin = None        # dónde estaba el panel al empezar a arrastrarlo
        self.parts = []
        self.toast = None
        self.toast_until = 0
        self.popover = None
        self._refresh_queued = False

        self.win = Gtk.ApplicationWindow(application=app)
        self.win.add_css_class("ffmapper")
        self.win.set_title("ffmapper")
        LS.init_for_window(self.win)
        LS.set_namespace(self.win, "ffmapper")
        LS.set_layer(self.win, LS.Layer.OVERLAY)
        for edge in (LS.Edge.TOP, LS.Edge.BOTTOM, LS.Edge.LEFT, LS.Edge.RIGHT):
            LS.set_anchor(self.win, edge, True)
        LS.set_exclusive_zone(self.win, -1)
        LS.set_keyboard_mode(self.win, LS.KeyboardMode.NONE)

        prov = Gtk.CssProvider()
        prov.load_from_data(CSS)
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), prov,
                                                  Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.root = Gtk.Overlay()
        self.win.set_child(self.root)
        self.area = Gtk.DrawingArea()
        self.area.set_hexpand(True)
        self.area.set_vexpand(True)
        self.area.set_draw_func(self.draw)
        self.root.set_child(self.area)

        # botón flotante "Editar"
        self.pill = Gtk.Button(label="⌨ Editar controles")
        self.pill.add_css_class("ff-pill")
        self.pill.set_halign(Gtk.Align.START)
        self.pill.set_valign(Gtk.Align.START)
        self.pill.set_tooltip_text("Editar controles (/)")
        self.pill.connect("clicked", lambda *_: self.toggle_edit())
        self.root.add_overlay(self.pill)

        self.panel = self.build_panel()
        self.root.add_overlay(self.panel)
        self.panel.set_visible(False)
        # El gesto va en el fondo, que no se mueve. GTK mide el arrastre respecto al widget del gesto:
        # puesto en la cabecera, que se mueve con el panel, cada paso alteraba la medida del siguiente
        # y el panel temblaba y avanzaba la mitad.
        pdrag = Gtk.GestureDrag()
        pdrag.set_button(1)
        pdrag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        pdrag.connect("drag-begin", self.on_panel_drag_begin)
        pdrag.connect("drag-update", self.on_panel_drag_update)
        self.root.add_controller(pdrag)

        # entrada en el lienzo (sólo en modo edición)
        drag = Gtk.GestureDrag()
        drag.set_button(1)
        drag.connect("drag-begin", self.on_drag_begin)
        drag.connect("drag-update", self.on_drag_update)
        drag.connect("drag-end", self.on_drag_end)
        drag.connect("cancel", self.on_drag_cancel)
        self.area.add_controller(drag)
        click = Gtk.GestureClick()
        click.set_button(0)
        click.connect("pressed", self.on_click)
        self.area.add_controller(click)
        scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
        scroll.connect("scroll", self.on_scroll)
        self.area.add_controller(scroll)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", lambda c, x, y: setattr(self, "_pointer", (x, y)))
        self.area.add_controller(motion)
        keyc = Gtk.EventControllerKey()
        keyc.connect("key-pressed", self.on_key)
        self.win.add_controller(keyc)

        self.win.connect("realize", lambda *_: GLib.idle_add(self.update_input_region))
        self.win.present()
        GLib.timeout_add(400, self._tick)
        aim = engine.aim_ctrl()
        self.show_toast(f"Mapeador activo · {K.label(aim.get('toggle')) if aim else '?'}: modo disparo "
                        "(Esc para salir) · /: editar", 5)

    # ---------------------------------------------------------------- estado
    @property
    def prof(self):
        return self.work if self.editing else self.eng.profile

    def visible(self):
        return self.eng.focused or self.editing

    def queue_refresh(self):
        if not self._refresh_queued:
            self._refresh_queued = True
            GLib.idle_add(self.refresh)

    def refresh(self):
        self._refresh_queued = False
        if self.eng.edit_requested:
            self.eng.edit_requested = False
            if self.eng.focused or self.editing:
                self.toggle_edit()
        if self.eng.typing:
            self.show_toast("⌨ Escribiendo… controles en pausa", 0.8)
        if self.eng.paused != getattr(self, "_last_paused", False):
            self._last_paused = self.eng.paused
            self.show_toast("Mapeo en pausa (Ctrl+Shift+P para reanudar)" if self.eng.paused
                            else "Mapeo reanudado", 2.5)
        aim_mode = self.eng.aim_on and not self.eng.aim_suspended and not self.editing
        self.pill.set_visible(self.visible() and not self.eng.aim_on and not self.eng.typing)
        self.area.set_cursor(Gdk.Cursor.new_from_name("none") if aim_mode else None)
        self.position_pill()
        self.update_input_region()
        # Al entrar: cursor oculto y al centro. Otra vez al quedar capturados todos los ratones, por
        # si se movió mientras tanto (no se capturan hasta que sueltas sus botones).
        lock = (aim_mode, aim_mode and self.eng.pointer_locked())
        if lock != getattr(self, "_last_lock", (False, False)):
            self._last_lock = lock
            GLib.timeout_add(30, lambda: (self.center_pointer() if aim_mode else self.eng.nudge_pointer(), False)[1])
        self.area.queue_draw()
        return False

    def _tick(self):
        # recalcular región de entrada (el botón puede cambiar de tamaño) y los avisos
        self.update_input_region()
        self.clamp_panel()
        if self.toast and time.monotonic() > self.toast_until:
            self.toast = None
            self.area.queue_draw()
        return True

    def show_toast(self, text, secs=2.5):
        self.toast = text
        self.toast_until = time.monotonic() + secs
        self.area.queue_draw()

    def set_geometry(self, x, y, w, h):
        if w > 0 and h > 0 and (x, y, w, h) != self.geom:
            self.geom = (x, y, w, h)
            self.queue_refresh()
            return True
        return False

    def center_pointer(self):
        """Poner el cursor en el centro del juego, donde está la mira de Free Fire."""
        if not (self.eng.aim_on and not self.eng.aim_suspended and not self.editing):
            return          # se salió del modo disparo mientras tanto
        cx, cy = self.to_screen(0.5, 0.5)
        mons = Gdk.Display.get_default().get_monitors()
        rects = [mons.get_item(i).get_geometry() for i in range(mons.get_n_items())]
        surf = self.win.get_surface()
        own = Gdk.Display.get_default().get_monitor_at_surface(surf) if surf else None
        own = own.get_geometry() if own else rects[0]
        # la superposición empieza en la esquina de su monitor; el puntero absoluto abarca todo el escritorio
        x0, y0 = min(r.x for r in rects), min(r.y for r in rects)
        w = max(r.x + r.width for r in rects) - x0
        h = max(r.y + r.height for r in rects) - y0
        self.eng.place_pointer((own.x + cx - x0) / w, (own.y + cy - y0) / h)

    def position_pill(self):
        W = max(1, self.area.get_width()) or self.screen[0]
        eb = self.prof.get("edit_button", {"x": 0.5, "y": 0.012})
        pw = max(self.pill.get_width(), 130)
        gx, gy, gw, gh = self.geom
        self.pill.set_margin_start(int(max(0, min(W - pw, gx + eb["x"] * gw - pw / 2))))
        self.pill.set_margin_top(int(max(0, gy + eb["y"] * gh)))

    def update_input_region(self):
        surf = self.win.get_surface()
        if not surf:
            return False
        W, H = self.area.get_width() or self.screen[0], self.area.get_height() or self.screen[1]
        self.screen = (W, H)
        region = cairo.Region()
        aim_mode = self.eng.aim_on and not self.eng.aim_suspended and not self.editing and self.eng.focused
        if self.editing or aim_mode or (self.eng.focused and self.eng.mouse_takeover):
            # el mapeador recibe los clics y los convierte en toques él mismo, para que no
            # choquen con los suyos (si Droidloom y el mapeador inyectan a la vez, Android
            # rechaza los toques de Droidloom y los clics dejan de funcionar)
            region = cairo.Region(cairo.RectangleInt(0, 0, W, H))
        elif self.visible() and self.pill.get_visible():
            ok, b = self.pill.compute_bounds(self.win)
            if ok:
                region = cairo.Region(cairo.RectangleInt(int(b.get_x()), int(b.get_y()),
                                                         int(b.get_width()) + 1, int(b.get_height()) + 1))
        surf.set_input_region(region)
        return False

    # ------------------------------------------------------------ coordenadas
    def to_screen(self, nx, ny):
        gx, gy, gw, gh = self.geom
        return gx + nx * gw, gy + ny * gh

    def to_android(self, sx, sy):
        nx, ny = self.to_norm(sx, sy)
        return nx * self.eng.AW, ny * self.eng.AH

    def to_norm(self, sx, sy):
        gx, gy, gw, gh = self.geom
        return (sx - gx) / gw, (sy - gy) / gh

    def rpx(self, r):
        return r * self.geom[3]

    def find(self, cid):
        for c in self.prof["controls"]:
            if c["id"] == cid:
                return c
        return None
