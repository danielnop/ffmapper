# ffmapper — mapeador de controles para Free Fire en Droidloom

Juega a Free Fire con teclado y ratón en Linux: teclas encima de los botones del juego, modo
disparo con el ratón bloqueado y editor para mover los controles.

> **No es Free Fire nativo para Linux.** El juego funciona en Android dentro de
> [Droidloom](#requisitos), y este programa convierte el teclado y el ratón en toques.
> Proyecto independiente, sin relación con Garena, Droidloom ni BlueStacks.

> ⚠️ **Riesgo para tu cuenta.** El mapeador necesita ADB, y Free Fire comprueba si está activado. No se
> oculta ni se esquiva ninguna comprobación. Nadie puede garantizar que sea seguro para tu cuenta:
> úsalo bajo tu responsabilidad.

No incluye aimbot, disparo automático ni seguimiento de enemigos: apuntas tú, con el ratón. El control
«Toque repetido» sí repite un botón mientras lo pides; no lo uses donde las normas no lo permitan.

## Estado
Sólo se ha usado en **un equipo**: CachyOS, KDE Plasma (Wayland), Droidloom con Android 17, pantalla de
1366x768. Las reglas táctiles de Free Fire se midieron ahí y pueden cambiar con otra versión del juego,
otra pantalla u otro HUD.

## Requisitos
- KDE Plasma con Wayland (el foco se detecta con un script de KWin) y Droidloom con Free Fire instalado.
- `adb` conectado al Android de Droidloom. **Si tienes más de un dispositivo (por ejemplo, un
  móvil por USB), indica cuál con `FFMAPPER_ADB_SERIAL`**: si no, usa el primero de `adb devices` y los
  toques podrían ir al móvil.
- Python 3 con `evdev`, PyGObject y pycairo; GTK 4 y `gtk4-layer-shell`. **No hace falta Java ni el SDK de Android.**
- Permiso para usar el teclado, el ratón y `/dev/uinput` (mira [Permisos](#permisos)).

En Arch o CachyOS, lo que usa el mapeador (Droidloom y Free Fire se instalan aparte):
```
sudo pacman -S --needed git android-tools python python-evdev python-gobject python-cairo gtk4 gtk4-layer-shell
```

## Instalar
```
git clone https://github.com/danielnop/ffmapper.git
cd ffmapper
./install.sh
```
`install.sh` es la forma de instalar **el mapeador** (no instala Droidloom, Free Fire ni paquetes del
sistema). No usa root, y si falta algo lo dice antes de cambiar nada:
1. Comprueba los requisitos.
2. Detecta la resolución de tu pantalla principal en KDE. Si no puede, te la pregunta.
3. Prepara el mapeo para esa resolución. **Si ya tienes un mapeo, no lo toca.**
4. Instala el programa en `~/.local` y añade **Free Fire (Mapeador)** al menú de aplicaciones de KDE.

| Opción | Para qué sirve |
|---|---|
| `--resolucion 1920x1080` | Elegir la resolución (por ejemplo, si juegas en otra pantalla) al crear el mapeo |
| `--nuevo-mapeo` | Rehacer el mapeo para tu pantalla; guarda una copia del anterior |
| `--compilar` | Compilar el componente de Android (necesita un JDK y `d8` de Android SDK Build Tools, en `PATH`, en `/opt/android-sdk` o en `BUILD_TOOLS=/ruta`) |
| `--desinstalar` | Quitar el programa y el acceso del menú; conserva tu mapeo |

**Actualizar:** cierra el juego y el mapeador, y ejecuta `git pull` y `./install.sh` en la carpeta del
repositorio.

### Resolución y HUD
Juega a pantalla completa. El mapeo de partida se midió en 1366x768 con un HUD personalizado:
- **16:9** (1280x720, 1600x900, 1920x1080, 2560x1440, 3840x2160...): se usan las mismas posiciones relativas.
- **Otras** (16:10, 4:3, 21:9...): cada botón se coloca según su borde más cercano. Es **aproximado**.

El instalador conoce tu pantalla, no tu HUD. **La primera vez, pulsa `/` y coloca cada control sobre su
botón**, sobre todo el de disparo. Las distancias de seguridad de la cámara se ajustan al tamaño
del juego, pero la zona muerta y otras medidas de Android siguen siendo las de 1366x768: **en otras
resoluciones el apuntado no está probado en el juego**. Si cambias de pantalla, usa `--nuevo-mapeo`.

### Permisos
El mapeador lee `/dev/input/event*` y escribe en `/dev/uinput`. `install.sh` avisa si faltan permisos, pero
no los cambia. **Ojo: con ellos, cualquier programa de tu usuario puede leer todo lo que escribes,
contraseñas incluidas.** Si lo aceptas, esta es una forma habitual de darlos (sólo se ha usado el grupo
`input` en el equipo de pruebas; la regla de `uinput` no está probada en otros):
```
sudo usermod -aG input "$USER"
echo 'KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' | sudo tee /etc/udev/rules.d/99-ffmapper-uinput.rules
echo uinput | sudo tee /etc/modules-load.d/ffmapper-uinput.conf
```
Después, reinicia el PC. Para quitarlos, borra esos dos archivos y ejecuta
`sudo gpasswd -d "$USER" input` (si nada más necesita ese grupo).

## Uso
- Abrir: «Free Fire (Mapeador)» en el menú de aplicaciones, o `ffmapper`.
  Abre Free Fire con `droidloomctl launch` y el mapeador encima. Se cierra solo al cerrar el juego.
- **Editar**: botón «⌨ Editar controles» (arriba) **/** (Shift+7 o la / del numérico) o **Ctrl+Shift+A**. Pulsa **/** otra vez para guardar.
  - Arrastra un control para moverlo · clic en una tecla para reasignarla (teclado, botón o rueda del ratón)
  - Clic derecho: ajustes (sensibilidad, radio, toques, etc.) y eliminar · Supr: borrar
  - Rueda sobre el D-pad: cambiar tamaño (o arrastra el cuadrito naranja)
  - Guardar / Cancelar (Esc) en el panel, que puedes arrastrar desde su título
- **Modo disparo**: su tecla se elige en «Apuntar, mover y disparar» → *Iniciar/Detener* (de fábrica, Alt).
  El cursor se oculta y queda fijo en el centro del juego: ratón = mira, clic izq. = disparar mientras
  lo mantengas. El touchpad se bloquea. La mira roja viene desactivada («Mira (crosshair)» en el editor).
  La misma tecla o **Esc** salen del modo (Esc no se envía al juego).
- **Suspender** (opcional, sin tecla de fábrica): libera el cursor mientras la mantienes. Si disparabas,
  se suelta; si sigues con el clic pulsado, el cursor se libera al soltarlo. Para volver a disparar hay
  que hacer clic de nuevo.
- Al escribir en el chat del juego los controles se desactivan solos.
  **Ctrl+Shift+P** los pausa a mano. **Ctrl+Shift+H** muestra/oculta las teclas.

## Tipos de control
Toque · Toque repetido · D-pad (con modificador para caminar) · Apuntar, mover y disparar ·
Mirada libre · Deslizar.

## Botón de disparo
1. Pulsa **/** para editar. El disparo es el círculo rojo con una cruz: **el centro de la cruz es
   el punto exacto que se toca**, y debajo están sus coordenadas.
2. Arrástralo hasta el botón del juego. Ajuste fino con las **flechas** (1 px; con Shift, 10 px).
3. Clic derecho sobre él: X/Y exactas, **Restaurar posición anterior** y con qué se apunta al disparar.
4. **/** otra vez para guardar. Si no se puede guardar, el editor sigue abierto y avisa.

**Al disparar, apuntar con:**
- *Independiente* (de fábrica): el botón no se mueve; apunta el dedo de cámara. Sólo si la cámara no
  puede mandar o agota su recorrido (2000 px fuera de la pantalla; por la izquierda, sólo hasta x=720) sigue arrastrando
  el botón, para que la mira nunca quede muerta. Sin disparar, si el dedo quedó lejos vuelve al inicio
  tras una pausa de 0,4 s.
- *Cámara y, en su límite, el botón*: cuando la cámara se queda sin recorrido, sigue arrastrando el
  botón. Si este también llega a su límite, se vuelve a pulsar (40 ms sin disparar).
- *Arrastrar siempre el botón*.

Reglas medidas en Free Fire: sólo apunta un dedo de cámara apoyado ~60 ms **antes** del disparo; uno
apoyado después no mueve nada, y con la cámara apoyada tampoco sirve arrastrar el botón. Por eso, si
haces clic justo al entrar en el modo disparo, la pulsación puede esperar esos ~60 ms.

**Aceleración de Free Fire.** En horizontal, cada píxel del dedo gira unas 2,5 + 0,03·d, con *d* = distancia
al punto donde se apoyó (en vertical no ocurre). El mapeador la deshace: «Compensar aceleración del
juego» (0,012 de fábrica; 0 = no compensar). Además, el mismo dedo de cámara puede seguir fuera de la
pantalla por arriba, abajo y la derecha, **pero nunca pasar de x=720 hacia la izquierda**: en una partida,
al cruzar la mitad (x=683) el joystick se enganchó al dedo. Al disparar, volver a apoyarlo falla según la dirección y cambiar de dedo falla siempre.

**Pausa entre dedos de cámara.** Tras levantar un dedo de cámara se esperan 50 ms antes de apoyar otro (el
movimiento del ratón se guarda). En una partida grabada, los dos apoyos hechos 1-3 ms después de levantar
el único dedo casi no respondieron al disparar. Es una relación fuerte, no una causa demostrada (sólo hay
dos casos), y entre 4 y 196 ms no hay medidas.

## Ratón
Sensibilidad X e Y, velocidad general, zona muerta (unidades del ratón; filtra el temblor sin perder
movimiento) y aceleración con fuerza ajustable. De fábrica no hay zona muerta ni aceleración: el mismo
recorrido del ratón gira siempre lo mismo. KDE no influye (se lee el ratón directamente).

## Cómo funciona
```
ratón/teclado ─evdev─► engine.py ─► fire.py (estados) ─► injector.py (cola + latido)
                                                             │ adb shell
                     Free Fire ◄─ MotionEvent ◄─ FFInject.java (registro de dedos, reloj de 4 ms)
```
- `ffmapper/engine.py`: estado general y liberación central. Cada tarea está en su archivo:
  - `devices.py`: teclados, ratones y touchpads (detección, captura, lectura). El teclado sólo se captura
    con Free Fire enfocado (lo no asignado se reenvía por un teclado virtual) y el ratón sólo en modo disparo.
  - `keyboard.py`, `mouse.py`: qué hace cada tecla, botón y movimiento. `controls.py`: controles → toques.
  - `layout.py`: posiciones para cada resolución. `screen.py`: detectar la pantalla al instalar.
  - `camera.py`: dónde puede apoyarse el dedo de la cámara. `pointer.py`: centrar el cursor.
  - `scheduler.py`: tareas programadas. `recording.py`: grabador de diagnóstico. `fingers.py`: números de dedo.
  - Hilos: lectura, tareas programadas y avisos del inyector; todos usan el mismo cerrojo.
- `ffmapper/fire.py`: RELEASED → PRESSED → INJECTING → ACTIVE → RELEASING, y ERROR_RECOVERY.
- `ffmapper/aimcurve.py`: ajustes del ratón.
- `ffmapper/injector.py`: conexión que nunca bloquea al motor; se reinicia sola si deja de responder.
- `android/FFInject.java`: inyecta multitáctil real (`InputManagerGlobal.injectInputEvent`) y confirma
  cada disparo. `pointers` es el registro único de dedos.
- `ffmapper/overlay.py`: ventana sobre el juego (GTK4 + layer-shell). `overlay_draw.py`: dibujo.
  `editor.py`: modo edición. `panel.py`: su panel. `properties.py`: ajustes de cada control.
- `ffmapper/anr.py`: avisos «no responde». `profile.py`: perfil. `app.py`: arranque, foco y cierre.
- `kwin/ffmapper-focus.js`: foco.
- Las posiciones se guardan de 0 a 1 respecto a la ventana del juego. Su tamaño real en Android se lee
  al arrancar y cuando cambia la ventana.

### Cómo se evita que algo quede pulsado
- **Soltar** se atiende siempre. Además, cada 0,25 s se comprueba el botón físico, y también cuando el
  sistema avisa de que ha descartado eventos (`SYN_DROPPED`) o se desconecta un dispositivo.
- En el PC todo se suelta con `Engine.emergency_release()`; en Android, con `releaseAll()`. Ambas
  anulan lo pendiente: ninguna tarea antigua puede volver a disparar.
- Si el PC calla 1,5 s, Android lo suelta todo e ignora las órdenes antiguas hasta resincronizarse.
- Al perder el foco, el disparo se suelta enseguida; lo demás, a los 0,3 s.

### «Free Fire no responde» (clics y teclas muertos)
Con el disco saturado (p. ej. recién encendido el PC), Android puede mostrar ese aviso. Se queda con el
foco aunque el juego cargue después, y Droidloom puede no mostrarlo. `ffmapper/anr.py` escucha el evento
`am_anr` y pulsa «Esperar», sólo si el aviso es de Free Fire (máx. 5 veces cada 10 min). Abrir la entrada
del menú dos veces ya no arranca el juego dos veces.

### Limitaciones
- Android acepta los toques en una cola (modo ASYNC): confirma que los ha aceptado, no que el juego
  los haya procesado.
- El mapeador necesita ADB, y Free Fire comprueba si está activado. No se oculta: si te preocupa tu
  cuenta, no lo uses.
- Si Android mata el inyector a la fuerza (`kill -9`), no puede soltar sus dedos: lo hace el siguiente
  al arrancar (`checkStuck`).
- Cuando apunta el botón de disparo y llega a su límite, hay que volver a pulsarlo y la mira se para
  unos 0,1 s.
- La pausa entre dedos de cámara corrige lo que se vio en una grabación, pero aún no está confirmado en
  varias partidas que elimine todos los puntos muertos.
- Si Droidloom se cierra o adb pierde la conexión, el mapeador sigue intentando reconectar y no se cierra
  solo: usa `ffmapper --quit`.

## Diagnóstico
Registro: `~/.local/state/ffmapper/ffmapper.log` (hasta 2 archivos de 512 KB). Siempre guarda errores y
liberaciones de emergencia con su motivo. Con **Registro de diagnóstico** (en el editor) añade clics,
estados y contactos, y resume los movimientos una vez por segundo. Nunca guarda qué teclas pulsas ni
títulos de ventanas. (`FFMAPPER_DEBUG=1` es sólo para desarrollo y sí muestra teclas: no lo uses para
compartir registros.)

**Grabador de la cámara** (sólo si se pide por D-Bus, método `Record`; 2 minutos como máximo): guarda en
`~/.local/state/ffmapper/grabacion.txt` el movimiento del ratón, el clic izquierdo, las posiciones de los
dedos de cámara y disparo y su estado. No guarda teclas, y de los demás dedos sólo cuenta cuántos hay.
Bórralo después de revisarlo.

## Pruebas
```
python3 -m unittest discover -s tests -t .   # lógica + inyector real contra un Android de prueba (JDK)
tests/run_gui.sh                             # editor con GTK real en una sesión virtual de KWin
```
Ninguna toca Free Fire ni tus dispositivos. El Android de prueba comprueba las reglas medidas, no el
juego real. `test_dead_zone_still_compensated_after_short_fast_move` depende de los tiempos y falla de
vez en cuando (1 de cada 6 veces en una comprobación pequeña) por un desvío lateral de algo más de 1 px.

Perfil: `~/.config/ffmapper/freefire.json` (al pasar a la versión 2 se guarda `freefire.json.v1.bak`).

### Componente de Android ya compilado
`android/ffmapper.dex` se compila de `android/FFInject.java`, y `android/prebuilt.sha256` guarda la suma de los
dos. `install.sh` no lo instala si alguna no coincide. Eso detecta archivos mezclados o sin actualizar; no
sustituye a revisar el código: si prefieres no usar un binario, usa `./install.sh --compilar`. Si cambias el `.java`, compílalo
y actualiza el `.dex` y las sumas:
```
mkdir /tmp/ff && javac --release 11 -d /tmp/ff android/FFInject.java
d8 --min-api 30 --output /tmp/ff /tmp/ff/*.class && cp /tmp/ff/classes.dex android/ffmapper.dex
(cd android && sha256sum FFInject.java ffmapper.dex > prebuilt.sha256)
```

## Licencia
Copyright (C) 2026 danielnop

ffmapper es software libre: puedes usarlo, modificarlo y distribuirlo según la
[Licencia Pública General de GNU, versión 3](LICENSE) (`GPL-3.0-only`). Si distribuyes el programa o una
versión modificada, debes ofrecer también su código fuente con esta misma licencia. Se ofrece **SIN
NINGUNA GARANTÍA**. Este resumen no sustituye al texto de la licencia.
