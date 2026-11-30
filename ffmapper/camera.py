"""Dónde puede apoyarse y moverse el dedo de la cámara sin tocar ningún botón."""
import math

from . import profile as P


class CameraMixin:
    # botones del HUD que no son controles del perfil pero que el dedo de la cámara no debe pisar
    # (sacados del HUD real del jugador, en píxeles de 1366x768)
    EXTRA_OBSTACLES = [(x / 1366, y / 768) for x, y in [
        (870, 272),                                   # chat rápido
        (253, 25), (253, 82), (313, 82), (253, 138), (311, 138), (253, 193), (313, 205),  # iconos arriba-izq
        (330, 330), (470, 405), (457, 665),           # disparo izq., cambiar, evento
        (1003, 112), (1045, 52), (1078, 93),          # salir vehículo, AUTO, flecha
        (1020, 290), (1110, 290), (1200, 290), (1290, 290),  # objetos
        (910, 270),                                   # marcador de mapa
        (1150, 75), (1320, 75),                       # panel del arma
        (757, 688), (795, 688), (827, 688),           # iconos de habilidades
    ]]
    TOP_BAR = 60                                      # la barra superior del HUD
    # En Free Fire, tocar en la mitad IZQUIERDA activa el joystick de movimiento (aparece donde
    # tocas). El dedo de la cámara debe quedarse siempre en la mitad derecha.
    # Con margen de sobra (x >= 844 en 1366): debe coincidir con MIN_X_FRAC de FFInject.java.
    RIGHT_HALF_MARGIN = 161

    def _obstacles(self):
        pts = []
        for c in self.profile["controls"]:
            if c["type"] in ("tap", "repeat", "freelook", "swipe"):
                pts.append(self.apos(c))
            elif c["type"] == "dpad":
                r = c.get("radius", 0.11) * self.AH
                px, py = self.apos(c)
                pts += [(px, py), (px + r, py), (px - r, py), (px, py + r), (px, py - r)]
            elif c["type"] == "aim":
                pts.append(self.apos(c, "fire_x", "fire_y"))
        pts += [(x * self.AW, y * self.AH) for x, y in self.EXTRA_OBSTACLES]
        return pts

    def _shrink(self, cx, cy, hw, hh, pts, M=45):
        x0, x1, y0, y1 = cx - hw, cx + hw, cy - hh, cy + hh
        x0, y0 = max(x0, self.AW / 2 + self.RIGHT_HALF_MARGIN), max(y0, self.TOP_BAR)
        x1, y1 = min(x1, self.AW - 8), min(y1, self.AH - 8)
        for _ in range(3):
            for px, py in pts:
                if x0 - M < px < x1 + M and y0 - M < py < y1 + M:
                    opts = []
                    if px >= cx: opts.append(("x1", (x1 - (px - M)) * (y1 - y0)))
                    if px <= cx: opts.append(("x0", ((px + M) - x0) * (y1 - y0)))
                    if py >= cy: opts.append(("y1", (y1 - (py - M)) * (x1 - x0)))
                    if py <= cy: opts.append(("y0", ((py + M) - y0) * (x1 - x0)))
                    side = min(opts, key=lambda o: o[1])[0]
                    if side == "x1": x1 = px - M
                    elif side == "x0": x0 = px + M
                    elif side == "y1": y1 = py - M
                    else: y0 = py + M
        return x0, x1, y0, y1

    def cam_zone(self):
        """Zona del dedo de la cámara (centro y medio ancho/alto en píxeles de Android).
        Se recorta para quedar a >= 45 px de cualquier botón (si el dedo pasa por encima de
        un botón, el juego lo pulsa). Si así queda pequeña, se busca sola el hueco libre
        más grande: una zona pequeña obliga a re-apoyar el dedo sin parar (cortes y clics)."""
        aim = self.aim_ctrl()
        hw = aim.get("cam_w", 150 / 1366) * self.AW
        hh = aim.get("cam_h", 190 / 768) * self.AH
        cx = aim.get("cam_cx", 680 / 1366) * self.AW
        cy = aim.get("cam_cy", 250 / 768) * self.AH
        pts = self._obstacles()

        def area(z):
            return max(0, z[1] - z[0]) * max(0, z[3] - z[2])
        z = self._shrink(cx, cy, hw, hh, pts)
        if self.DEBUG:
            self.log(f"DBG zona pedida -> x {z[0]:.0f}-{z[1]:.0f} y {z[2]:.0f}-{z[3]:.0f}")
        if (z[1] - z[0]) < 120 or (z[3] - z[2]) < 220:
            best = z
            for gx in range(int(self.AW / 2) + 40, 1300, 20):
                for gy in range(150, 560, 30):
                    cand = self._shrink(gx, gy, hw, hh, pts)
                    if area(cand) > area(best) * 1.02:
                        best = cand
            z = best
        x0, x1, y0, y1 = z
        if x1 - x0 < 60 or y1 - y0 < 60:   # no cabe nada: zona mínima en el centro pedido
            cx = max(cx, self.AW / 2 + self.RIGHT_HALF_MARGIN + 30)
            x0, x1, y0, y1 = cx - 30, cx + 30, cy - 30, cy + 30
        return (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2, (y1 - y0) / 2

    def cam_press_points(self, margin=90, fire_margin=110):
        """Puntos de la mitad derecha lejos de todos los botones, donde el dedo de la cámara
        puede apoyarse. Android elige en cada apoyo el que deja más recorrido según el giro."""
        obs = [(x, y, margin) for x, y in self._obstacles()]
        aim = self.aim_ctrl()
        obs.append((*self.apos(aim, "fire_x", "fire_y"), fire_margin))
        pts = []
        for x in range(int(self.AW / 2 + self.RIGHT_HALF_MARGIN + 6), int(self.AW - 20), 20):
            for y in range(self.TOP_BAR + 10, int(self.AH - 20), 20):
                if all(math.hypot(x - ox, y - oy) >= m for ox, oy, m in obs):
                    pts.append((x, y))
        return pts

    # Inicio fijo de la cámara: a la altura del de SwagPlayer y lo más a la derecha que se pueda.
    # A la izquierda el dedo sólo tiene hasta x=720 (después está el joystick); a la derecha puede
    # salir de la pantalla. Cuanto más a la derecha empiece, menos veces hay que volver a apoyarlo.
    CAM_START = (0.80, 0.60)
    CAM_START_BAND = 40 / 768      # cuánto puede variar la altura

    def cam_start_point(self, pts):
        """Punto fijo donde espera apoyado el dedo de la cámara, lejos de cualquier botón."""
        x, y = self.CAM_START[0] * self.AW, self.CAM_START[1] * self.AH
        band = [p for p in pts if abs(p[1] - y) <= self.CAM_START_BAND * self.AH and p[0] >= x]
        if band:
            return max(band, key=lambda p: (p[0], -abs(p[1] - y)))
        aim = self.aim_ctrl()
        ok = (all(math.hypot(x - ox, y - oy) >= 90 for ox, oy in self._obstacles())
              and math.dist((x, y), self.apos(aim, "fire_x", "fire_y")) >= 110)
        if ok or not pts:
            return (x, y) if ok else None
        return min(pts, key=lambda p: math.dist(p, (x, y)))

    def cam_zone_for(self, profile):
        """Zona de la cámara con otro perfil (el que se está editando)."""
        saved = self.profile
        try:
            self.profile = profile
            return self.cam_zone()
        finally:
            self.profile = saved

    def cam_enable(self):
        aim = self.aim_ctrl()
        if aim:
            pts = self.cam_press_points()
            self.inj.cam_points(pts)
            start = self.cam_start_point(pts)
            if start:
                self.inj.cam_start(*start)
            # medido a 1366 px de ancho: si el juego cambia de tamaño, la distancia cambia con él
            self.inj.cam_accel(aim.get("game_accel", P.GAME_ACCEL) * 1366 / self.AW)
            self.inj.cam_on(*self.cam_zone())
