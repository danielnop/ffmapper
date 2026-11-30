"""Identificadores de los dedos que se envían a Android.

Los de la cámara (1 y 3) y el del disparo (2) los gestiona FFInject.java.
"""
PID_DPAD, PID_MOUSE = 0, 9
DYNAMIC_PIDS = list(range(4, 9))     # botones, deslizamientos y mirada libre
