"""Modo edición: mover controles, asignarles teclas, guardar y descartar."""
import math

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk4LayerShell", "1.0")
from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell as LS  # noqa: E402

from . import keys as K  # noqa: E402
from . import profile as P  # noqa: E402


class EditorMixin:
    def toggle_edit(self):
        if self.editing:
            self.save_and_close()
        else:
            self.enter_edit()

    def enter_edit(self):
        self.work = P.clone(self.eng.profile)
        self.editing = True
        self.selected = self.selected_part = None
        self.capture = None
        if getattr(self, "_mouse_start", None):     # un clic a medias no pasa a ser un arrastre
            self._mouse_start = None
        self.eng.set_edit_mode(True)
        LS.set_keyboard_mode(self.win, LS.KeyboardMode.EXCLUSIVE)
        self.panel.set_visible(True)
        self.sync_panel()
        GLib.timeout_add(60, lambda: (self.clamp_panel(), False)[1])
        self.pill.set_label("✔ Guardar y salir")
        self.refresh()

    def exit_edit(self):
        self.close_popover()
        self.editing = False
        self.work = None
        self.capture = None
        self.selected = None
        self.drag = None
        self.panel.set_visible(False)
        LS.set_keyboard_mode(self.win, LS.KeyboardMode.NONE)
        self.pill.set_label("⌨ Editar controles")
        self.eng.set_edit_mode(False)
        self.refresh()

    def save_and_close(self):
        prof = self.work
        self.remember_fire(prof)
        try:
            P.save_profile(prof)
        except OSError as e:
            # seguir en el editor: si se cerrara, los cambios se perderían al reiniciar
            self.log("No se pudo guardar:", e)
            self.show_toast(f"No se pudo guardar: {e.strerror or e}", 5)
            return
        self.eng.set_profile(P.clone(prof))
        self.exit_edit()
        self.show_toast("Controles guardados ✔", 2)

    def remember_fire(self, prof):
        """Si el disparo cambió de sitio, guardar el anterior para poder restaurarlo."""
        old = self.eng.aim_ctrl()
        new = next((c for c in prof["controls"] if c["type"] == "aim"), None)
        if old and new and (old["fire_x"], old["fire_y"]) != (new["fire_x"], new["fire_y"]):
            new["fire_prev"] = [old["fire_x"], old["fire_y"]]

    def fire_previous(self, c):
        """Posición a la que volver: la guardada si se ha movido ahora; si no, la de antes de esa."""
        saved = self.eng.aim_ctrl()
        if saved and (saved["fire_x"], saved["fire_y"]) != (c["fire_x"], c["fire_y"]):
            return saved["fire_x"], saved["fire_y"]
        prev = c.get("fire_prev")
        return tuple(prev) if prev and tuple(prev) != (c["fire_x"], c["fire_y"]) else None

    def cancel_edit(self):
        self.exit_edit()
        self.show_toast("Cambios descartados", 2)

    def hit(self, x, y):
        # el último dibujado está encima; las teclas tienen prioridad sobre el cuerpo
        best = None
        for cid, part, px, py, w, h in reversed(self.parts):
            if px <= x <= px + w and py <= y <= py + h:
                if part != "body":
                    return cid, part
                best = best or (cid, part)
        return best

    def on_drag_begin(self, g, x, y):
        if not self.editing:
            if self.eng.focused:
                self._mouse_start = (x, y)
                self.eng.mouse_touch("down", *self.to_android(x, y))
            return
        h = self.hit(x, y)
        if not h:
            self.drag = None
            return
        cid, part = h
        c = self.find(cid)
        self.selected = cid
        self.selected_part = part if part == "fire" else None
        if part == "fire":
            ox, oy = c["fire_x"], c["fire_y"]
        elif part == "zone":
            ox, oy = c.get("cam_cx", 680 / 1366), c.get("cam_cy", 250 / 768)
        elif part == "resize":
            ox, oy = c["radius"], 0
        else:
            ox, oy = c["x"], c["y"]
        self.drag = {"cid": cid, "part": part, "ox": ox, "oy": oy, "sx": x, "sy": y, "moved": False}
        self.area.queue_draw()

    def on_drag_update(self, g, dx, dy):
        if not self.editing:
            st = getattr(self, "_mouse_start", None)
            if st:
                self.eng.mouse_touch("move", *self.to_android(st[0] + dx, st[1] + dy))
            return
        d = self.drag
        if not d:
            return
        if abs(dx) + abs(dy) > 4:
            d["moved"] = True
        if not d["moved"]:
            return
        c = self.find(d["cid"])
        gx, gy, gw, gh = self.geom
        if d["part"] == "resize":
            cx, cy = self.to_screen(c["x"], c["y"])
            px, py = d["sx"] + dx, d["sy"] + dy
            c["radius"] = round(max(0.03, min(0.3, math.hypot(px - cx, py - cy) / gh)), 4)
        elif d["part"] == "fire":
            c["fire_x"] = min(1, max(0, d["ox"] + dx / gw))
            c["fire_y"] = min(1, max(0, d["oy"] + dy / gh))
        elif d["part"] == "zone":
            c["cam_cx"] = min(1, max(0, d["ox"] + dx / gw))
            c["cam_cy"] = min(1, max(0, d["oy"] + dy / gh))
        else:
            c["x"] = min(1, max(0, d["ox"] + dx / gw))
            c["y"] = min(1, max(0, d["oy"] + dy / gh))
        self.area.queue_draw()

    def on_drag_end(self, g, dx, dy):
        if not self.editing:
            if getattr(self, "_mouse_start", None):
                self._mouse_start = None
                self.eng.mouse_touch("up", 0, 0)
            return
        d = self.drag
        self.drag = None
        if not d:
            return
        if not d["moved"]:
            # clic sin arrastrar: asignar tecla a esa parte
            field = {"key": "key", "toggle": "toggle", "up": "up", "down": "down",
                     "left": "left", "right": "right"}.get(d["part"])
            if field:
                self.capture = (d["cid"], field)
        self.area.queue_draw()

    def on_drag_cancel(self, g, seq):
        # GTK canceló el arrastre y no avisará de que se soltó: soltar aquí el dedo
        self.drag = None
        if getattr(self, "_mouse_start", None):
            self._mouse_start = None
            self.eng.mouse_touch("up", 0, 0)

    def on_click(self, g, n, x, y):
        btn = g.get_current_button()
        if not self.editing:
            # clic derecho fuera del modo disparo: nada (Atrás pedía "¿salir del juego?")
            return
        if self.capture and btn in (2, 3, 8, 9):
            self.assign({2: "BTN_MIDDLE", 3: "BTN_RIGHT", 8: "BTN_SIDE", 9: "BTN_EXTRA"}[btn])
            g.set_state(Gtk.EventSequenceState.CLAIMED)
            return
        if btn == 1:
            h = self.hit(x, y)
            if self.capture and (not h or (h[0], h[1]) != self.capture):
                self.capture = None
            if not h:
                self.selected = self.selected_part = None
            self.area.queue_draw()
        elif btn == 3:
            h = self.hit(x, y)
            if h:
                self.selected = h[0]
                self.selected_part = h[1] if h[1] == "fire" else None
                self.open_props(self.find(h[0]), x, y, h[1])
            self.area.queue_draw()

    def on_scroll(self, ctl, dx, dy):
        if not self.editing:
            if self.eng.focused and dy:
                x, y = getattr(self, "_pointer", (self.screen[0] / 2, self.screen[1] / 2))
                self.eng.mouse_scroll(*self.to_android(x, y), dy)
            return True
        if self.capture:
            self.assign(K.WHEEL_UP if dy < 0 else K.WHEEL_DOWN)
            return True
        c = self.find(self.selected) if self.selected else None
        if c and c["type"] in ("dpad", "swipe"):
            c["radius"] = round(max(0.03, min(0.3, c["radius"] - dy * 0.005)), 4)
            self.area.queue_draw()
            return True
        return False

    def on_key(self, ctl, keyval, keycode, state):
        if not self.editing:
            return False
        name = K.name_of(keycode - 8)
        if self.capture:
            if name == "KEY_ESC":
                self.capture = None
            else:
                self.assign(name)
            self.area.queue_draw()
            return True
        if name == "KEY_ESC":
            if self.selected:
                self.selected = self.selected_part = None
                self.area.queue_draw()
            else:
                self.cancel_edit()
            return True
        step = {"KEY_LEFT": (-1, 0), "KEY_RIGHT": (1, 0), "KEY_UP": (0, -1), "KEY_DOWN": (0, 1)}.get(name)
        if step and self.selected and not self.popover:
            self.nudge(*step, 10 if state & Gdk.ModifierType.SHIFT_MASK else 1)
            return True
        # con el disparo elegido no se borra nada: forma parte del control de apuntar
        if name in ("KEY_DELETE", "KEY_BACKSPACE") and self.selected and self.selected_part != "fire":
            self.delete_control(self.selected)
            return True
        ctrl = bool(state & Gdk.ModifierType.CONTROL_MASK)
        if keyval in (Gdk.KEY_slash, Gdk.KEY_KP_Divide):
            self.save_and_close()  # '/' otra vez: guardar y salir
            return True
        if ctrl and name == "KEY_S":
            self.save_and_close()
            return True
        return False

    def nudge(self, dx, dy, n):
        """Mover lo elegido n píxeles de Android con las flechas."""
        c = self.find(self.selected)
        if not c:
            return
        fx, fy = ("fire_x", "fire_y") if self.selected_part == "fire" else ("x", "y")
        c[fx] = min(1, max(0, c[fx] + dx * n / self.eng.AW))
        c[fy] = min(1, max(0, c[fy] + dy * n / self.eng.AH))
        self.area.queue_draw()

    def assign(self, name):
        cid, field = self.capture
        self.capture = None
        c = self.find(cid)
        if not c:
            return
        if name == "BTN_LEFT":
            self.show_toast("El clic izquierdo está reservado para disparar", 2.5)
            return
        aim = next((x for x in self.work["controls"] if x["type"] == "aim"), None)
        if aim and c is not aim and name in (aim.get("toggle"), aim.get("suspend")):
            self.show_toast(f"{K.label(name)} ya se usa para el modo disparo", 2.5)
            return
        c[field] = name
        if name in K.MOUSE_BUTTONS:
            self.show_toast("Los botones del ratón funcionan en modo disparo", 2.5)
        self.area.queue_draw()

    def add_control(self, kind):
        if kind == "aim" and any(c["type"] == "aim" for c in self.work["controls"]):
            self.show_toast("Sólo puede haber un control de apuntar", 2)
            return
        c = P.new_control(kind, 0.5, 0.5)
        if kind == "dpad":
            c.update(up="", down="", left="", right="") if any(
                x["type"] == "dpad" for x in self.work["controls"]) else None
        self.work["controls"].append(c)
        self.selected = c["id"]
        if kind in ("tap", "repeat", "freelook"):
            self.capture = (c["id"], "key")
        self.sync_panel()
        self.area.queue_draw()

    def delete_control(self, cid):
        self.work["controls"] = [c for c in self.work["controls"] if c["id"] != cid]
        if self.selected == cid:
            self.selected = None
        self.capture = None
        self.close_popover()
        self.sync_panel()
        self.area.queue_draw()
