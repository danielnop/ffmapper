// Servidor de inyección multitáctil para Android (estilo scrcpy).
// Se ejecuta como usuario "shell" con app_process, que tiene permiso INJECT_EVENTS.
// Todo vía reflexión: no necesita android.jar para compilar.
//
// Protocolo por stdin (una orden por línea):
//   d|m <id> <x> <y>, u <id>   dedo abajo / mover / arriba (coordenadas relativas al juego)
//   fd <n> <x> <y> <modo>      pulsar el disparo nº n (modo: 0 ceder, 1 botón, 2 independiente)
//   fu <n> [1]                 soltar el disparo (1 = lo soltó el usuario)
//   ca/cs/cp/co/cr             cámara: activar, inicio, puntos, apagar, movimiento
//   cg <k>                     aceleración horizontal del juego que se deshace (0 = nada)
//   r <motivo>                 soltarlo todo      q   soltarlo todo y salir
//   sz <w> <h> [<x> <y>]       tamaño del juego y su posición en la pantalla de Android
//   p                          latido -> "pong". Desde el primero, si el PC calla LEASE_NS se suelta todo
//   sync <n>                   volver a aceptar órdenes tras "lost" -> "synced <n>"
//   dg 0|1                     registro de contactos
//   iq                         vigilar unos segundos si se abre el teclado de Android
//   rec 0|1                    grabar ratón y dedos: rr <us> <dx> <dy>,
//                              rv <us> <acción> <id> <id:x:y>..., rs <us> <estado>
// Salida: ready, pong, synced <n>, lost <motivo>, ime 0|1, log ..., err ...,
//   fa <n> down | fa <n> up <motivo>   confirmación del disparo nº n

import java.io.BufferedReader;
import java.io.InputStreamReader;
import java.io.PrintStream;
import java.lang.reflect.Array;
import java.lang.reflect.Method;
import java.util.ArrayList;

public class FFInject {
    static final int ACTION_DOWN = 0, ACTION_UP = 1, ACTION_MOVE = 2, ACTION_CANCEL = 3;
    static final int ACTION_POINTER_DOWN = 5, ACTION_POINTER_UP = 6;
    static final int SOURCE_TOUCHSCREEN = 0x00001002;
    static final int TOOL_TYPE_FINGER = 1;
    static final int MAX = 10;

    static Class<?> meCls, propCls, coordCls;
    static Method obtain, injectMethod, setDisplayId, recycle;
    static Object injector;
    static Method uptimeMillis;

    static final ArrayList<int[]> pointers = new ArrayList<>(); // {id}
    static final float[] px = new float[MAX], py = new float[MAX];
    static long downTime;
    static PrintStream out;
    static final Object imeLock = new Object();
    static long imeWatchUntil = 0;   // vigilar el teclado de Android hasta esta hora
    static final boolean DEBUG = System.getenv("FFDEBUG") != null;
    static final boolean DRY = System.getenv("FFDRY") != null;   // pruebas: no inyectar nada

    // La salida va por una cola y un hilo propio: si adb deja de leer, println se bloquea, y el reloj
    // (que tiene el cerrojo L) no podría soltar los dedos.
    static final java.util.concurrent.LinkedBlockingQueue<String> outQ = new java.util.concurrent.LinkedBlockingQueue<>(20000);
    static volatile boolean outBusy = false;
    static volatile boolean diag = false;
    // Grabación para estudiar la cámara ("rec 1"): ratón, dedos y quién apunta, con la hora de cada
    // cosa. De los demás dedos sólo se anota que están apoyados: no revela qué teclas se usan.
    static volatile boolean rec = false;

    static void recordTouch(int action) {
        StringBuilder sb = new StringBuilder("rv ").append(System.nanoTime() / 1000).append(' ').append(action & 255);
        int idx = action >> 8;
        int who = (action & 255) != ACTION_MOVE && idx < pointers.size() ? pointers.get(idx)[0] : -1;
        sb.append(' ').append(who < 0 || (who >= 1 && who <= 3) ? String.valueOf(who) : "x");
        int others = 0;
        for (int[] q : pointers) {
            int id = q[0];
            if (id >= 1 && id <= 3) sb.append(' ').append(id).append(':').append(px[id]).append(':').append(py[id]);
            else others++;
        }
        say(sb.append(" x").append(others).toString());
    }

    static void note(String what) {
        if (rec) say("rs " + System.nanoTime() / 1000 + " " + what);
    }

    static void say(String line) { outQ.offer(line); }

    static void startOutput() {
        Thread t = new Thread(() -> {
            try {
                while (true) {
                    String l = outQ.take();
                    outBusy = true;
                    // todo lo pendiente en UNA escritura: si se manda línea a línea, adb retiene la segunda
                    // hasta el siguiente envío (medido: la confirmación llegaba 25 ms tarde)
                    StringBuilder sb = new StringBuilder(l).append('\n');
                    while (sb.length() < 8192 && (l = outQ.poll()) != null) sb.append(l).append('\n');
                    out.print(sb);
                    out.flush();
                    outBusy = !outQ.isEmpty();
                }
            } catch (InterruptedException e) { /* saliendo */ }
        });
        t.setDaemon(true);
        t.start();
    }

    static void drainOutput() {               // al salir: hasta 300 ms para que llegue lo último
        long end = System.nanoTime() + 300000000L;
        while ((outBusy || !outQ.isEmpty()) && System.nanoTime() < end)
            java.util.concurrent.locks.LockSupport.parkNanos(2000000L);
    }

    static String cause(Throwable e) {
        Throwable c = e instanceof java.lang.reflect.InvocationTargetException && e.getCause() != null ? e.getCause() : e;
        return c.toString().replace('\n', ' ');
    }

    static long now() {
        try { return (Long) uptimeMillis.invoke(null); } catch (Exception e) { return System.nanoTime() / 1000000L; }
    }

    static void init() throws Exception {
        meCls = Class.forName("android.view.MotionEvent");
        propCls = Class.forName("android.view.MotionEvent$PointerProperties");
        coordCls = Class.forName("android.view.MotionEvent$PointerCoords");
        Object propsArr = Array.newInstance(propCls, 0), coordsArr = Array.newInstance(coordCls, 0);
        obtain = meCls.getMethod("obtain", long.class, long.class, int.class, int.class,
                propsArr.getClass(), coordsArr.getClass(), int.class, int.class, float.class, float.class,
                int.class, int.class, int.class, int.class);
        try { setDisplayId = meCls.getMethod("setDisplayId", int.class); } catch (Exception e) { setDisplayId = null; }
        recycle = meCls.getMethod("recycle");
        uptimeMillis = Class.forName("android.os.SystemClock").getMethod("uptimeMillis");
        Class<?> inputEvent = Class.forName("android.view.InputEvent");
        try {
            Class<?> g = Class.forName("android.hardware.input.InputManagerGlobal");
            injector = g.getMethod("getInstance").invoke(null);
            injectMethod = g.getMethod("injectInputEvent", inputEvent, int.class);
        } catch (Exception e) {
            Class<?> im = Class.forName("android.hardware.input.InputManager");
            Method gi = im.getDeclaredMethod("getInstance");
            gi.setAccessible(true);
            injector = gi.invoke(null);
            injectMethod = im.getMethod("injectInputEvent", inputEvent, int.class);
        }
    }

    static int indexOf(int id) {
        for (int i = 0; i < pointers.size(); i++) if (pointers.get(i)[0] == id) return i;
        return -1;
    }

    static void send(int action, long eventTime) throws Exception {
        int n = pointers.size();
        Object props = Array.newInstance(propCls, n);
        Object coords = Array.newInstance(coordCls, n);
        for (int i = 0; i < n; i++) {
            int id = pointers.get(i)[0];
            Object p = propCls.newInstance();
            propCls.getField("id").setInt(p, id);
            propCls.getField("toolType").setInt(p, TOOL_TYPE_FINGER);
            Array.set(props, i, p);
            Object c = coordCls.newInstance();
            coordCls.getField("x").setFloat(c, px[id] + offX);
            coordCls.getField("y").setFloat(c, py[id] + offY);
            coordCls.getField("pressure").setFloat(c, 1f);
            coordCls.getField("size").setFloat(c, 0.05f);
            Array.set(coords, i, c);
        }
        Object ev = obtain.invoke(null, downTime, eventTime, action, n, props, coords, 0, 0, 1f, 1f, 0, 0,
                SOURCE_TOUCHSCREEN, 0);
        if (setDisplayId != null) setDisplayId.invoke(ev, 0);
        // ASYNC: "true" significa que Android aceptó el evento en su cola, no que el juego lo recibiera
        boolean ok = DRY || !Boolean.FALSE.equals(injectMethod.invoke(injector, ev, 0 /* INJECT_INPUT_EVENT_MODE_ASYNC */));
        if (action == ACTION_MOVE) moveCount++;
        if (!ok) { recycle.invoke(ev); throw new IllegalStateException("Android rechazó el evento " + action); }
        if (DEBUG) {
            StringBuilder sb = new StringBuilder("ev " + action + " " + eventTime);
            for (int[] q : pointers) sb.append(" ").append(q[0]).append(":").append(px[q[0]]).append(":").append(py[q[0]]);
            say(sb.toString());
        }
        if (rec) recordTouch(action);
        recycle.invoke(ev);
    }

    // ---- Ritmo fijo, como una pantalla táctil real ----
    // Los movimientos NO se inyectan al llegar: sólo se actualiza la posición del dedo.
    // Un hilo "reloj" emite un ACTION_MOVE cada PERIOD_MS exactos con marcas de tiempo
    // perfectamente regulares. Android re-muestrea los toques en cada fotograma usando
    // esas marcas; si son irregulares, extrapola mal y la cámara tiembla.
    static final Object L = new Object();
    static final int PERIOD_MS = envInt("FFPERIOD", 4);   // ms entre eventos de movimiento

    static int envInt(String k, int def) {
        try { String v = System.getenv(k); return v == null ? def : Integer.parseInt(v); } catch (Exception e) { return def; }
    }
    static boolean dirty = false;
    static long moveCount = 0;
    static float offX = 0, offY = 0;          // posición del juego dentro de la pantalla de Android
    static long lastEventTime = 0;

    static long stamp(long t) {               // tiempos siempre no decrecientes
        if (t < lastEventTime) t = lastEventTime;
        lastEventTime = t;
        return t;
    }

    static void flushMove() throws Exception {
        if (dirty && !pointers.isEmpty()) send(ACTION_MOVE, stamp(now()));
        dirty = false;
    }

    // `pointers` es el registro ÚNICO de dedos apoyados. down/up/cancelOrUp son las únicas
    // transiciones; si una falla, fail() deja el registro y Android en un estado seguro.
    static void down(int id, float x, float y) {
        if (id < 0 || id >= MAX) return;
        synchronized (L) {
            if (indexOf(id) >= 0) {           // ya está apoyado: nunca dos DOWN del mismo dedo
                if (diag) say("log DOWN repetido del dedo " + id + " ignorado");
                return;
            }
            try {
                flushMove();
                px[id] = x; py[id] = y;
                long t = stamp(now());
                pointers.add(new int[]{id});
                if (pointers.size() == 1) { downTime = t; send(ACTION_DOWN, t); }
                else send(ACTION_POINTER_DOWN | ((pointers.size() - 1) << 8), t);
                if (diag) say("log dedo " + id + " apoyado en " + Math.round(x) + "," + Math.round(y));
            } catch (Throwable e) { fail("apoyar el dedo " + id, e); }
        }
    }

    static void move(int id, float x, float y) throws Exception {
        if (id < 0 || id >= MAX) return;
        synchronized (L) {
            if (indexOf(id) < 0) return;
            px[id] = x; py[id] = y;
            dirty = true;
        }
    }

    static void sendUp(int idx) throws Exception {
        flushMove();                           // que se levante en su última posición
        long t = stamp(now());
        if (pointers.size() == 1) send(ACTION_UP, t);
        else send(ACTION_POINTER_UP | (idx << 8), t);
    }

    static void up(int id) {
        synchronized (L) {
            int idx = indexOf(id);
            if (idx < 0) return;               // ya estaba suelto: nunca dos UP del mismo dedo
            try {
                sendUp(idx);
                pointers.remove(idx);
                if (isCam(id)) camLiftedAt = System.nanoTime();     // tras enviarlo
                if (diag) say("log dedo " + id + " levantado");
            } catch (Throwable e) { fail("soltar el dedo " + id, e); }
        }
    }

    // ---- Cámara del modo disparo, calculada DENTRO de Android ----
    // El PC sólo envía los informes crudos del ratón ("cr dx dy", ya con sensibilidad).
    // Aquí se reparten a velocidad constante hasta el siguiente informe, se mueve el dedo
    // virtual, se re-centra cuando hace falta y todo sale con el reloj fijo de 4 ms.
    // Así la irregularidad de la conexión adb no llega al juego.
    static final int PID_CAM_A = 1, PID_CAM_B = 3, PID_FIRE = 2;
    static final long TICK_NS = PERIOD_MS * 1000000L;
    static boolean camOn = false, camDown = false, fireDrag = false;
    static float ccx, ccy, chw, chh, camX, camY, fireX, fireY;   // centro y medio ancho/alto de la zona
    static int camPid = PID_CAM_A;
    static float pressX, pressY;
    static double pendX = 0, pendY = 0, intervalNs = 10e6;
    static long spreadEndNs = 0, lastTickNs = 0, lastReportNs = 0, lastMotionNs = 0, blockUntilNs = 0;
    static float scrW = 1366, scrH = 768;
    static float camMaxDist = 0;                 // cuánto se alejó el dedo desde que se apoyó
    static int pendingLiftPid = -1;              // dedo a levantar más tarde (sin provocar un toque)
    static long pendingLiftAt = 0;
    static final float TAP_SLOP = 17f;           // menos que esto entre apoyar y levantar = "toque"
    // Un dedo que baja y sube dentro del mismo fotograma del juego es un CLIC para Unity
    // (no llega a ver el arrastre). Cada dedo de cámara vive al menos esto:
    static final long MIN_TOUCH_NS = 40000000L;    // ~2 fotogramas: nunca un toque "instantáneo"
    static final long PRESS_HOLD_NS = 8000000L;    // pausa mínima entre apoyar y mover
    static long camDownAt = 0;
    // PAUSA ENTRE DEDOS DE CÁMARA. Grabado en partida: en los dos casos en que el único dedo se levantó
    // y otro se apoyó 1-3 ms después, la cámara casi no respondió en los disparos siguientes (85 % de
    // los tramos, frente al 8 % con pausas de ~0,2 s o más). Puede que el juego vea "soltar" y "apoyar" en el
    // mismo fotograma y los confunda; no está demostrado. 50 ms son ~3 fotogramas a 60 fps; entre
    // 4 y 196 ms no hay medidas. El ratón movido durante la pausa se guarda y se aplica después.
    static final long CAM_GAP_NS = 50000000L;
    static long camLiftedAt = System.nanoTime() - CAM_GAP_NS;
    static boolean camGapOk(long now) { return pendingLiftPid < 0 && now - camLiftedAt >= CAM_GAP_NS; }
    // ZONA MUERTA DE FREE FIRE (medida en el juego, 4 direcciones): los primeros ~16 px de cada
    // dedo nuevo no giran la cámara (saltar 15 px = 0 de giro; 17 px ya gira). Se gastan con un
    // salto previo de 13 px en la dirección del giro; con 15 la cámara ya daba tirones. El salto
    // necesita su propio fotograma antes y después (~40 ms), así que en giros rápidos no se hace:
    // ahí se notaría más la espera que los ~14 px perdidos.
    // hasta 15 px seguro que no gira; desde 17 (TAP_SLOP), seguro que sí
    static final float PREROLL = 13f, DEAD_ZONE = 15f;
    static final long PREROLL_HOLD_NS = 20000000L;
    static final double PREROLL_MAX_SPEED = 500;   // px/s
    static final double PREROLL_MIN_MOVE = 3;      // px antes de elegir la dirección del salto
    static boolean prerollPending = false;
    static double camSpeed = 0;


    // LÍMITES. La mitad izquierda (x < 683 de 1366) es del joystick. NUNCA se apoya ni se lleva allí un
    // dedo de cámara o de disparo:
    //  - apoyarlo con x <= 675 lo activa siempre (medido);
    //  - y cruzar con él YA APOYADO también puede. Visto en partida, disparando: cruzó por (662,634),
    //    el joystick apareció ahí sin ninguna tecla, la cámara dejó de girar y el personaje andaba
    //    solo. Seis pruebas a la altura de y ~ 450 no lo mostraron: no era seguro para toda la pantalla.
    // Se apoya con x >= 844 y se mueve con x >= 720 (el margen cubre lo que Android adelanta el dedo).
    // Por los otros tres lados el mismo dedo puede salir de la pantalla y seguir girando. Al disparar es
    // la mejor forma de seguir apuntando: volver a apoyarlo falla según la dirección, y cambiar de
    // dedo, siempre. Al llegar a un límite disparando, sigue el botón.
    static final float EDGE = 12, MIN_X_FRAC = 0.6177f, MOVE_X_FRAC = 720 / 1366f;
    // Con 700 px, controlar el retroceso agotaba el recorrido en plena ráfaga y la mira se quedaba muerta
    static final float OFFSCREEN = 2000;
    static float minX() { return scrW * MOVE_X_FRAC; }
    static float minY() { return -OFFSCREEN; }
    static float maxX() { return scrW + OFFSCREEN; }
    static float maxY() { return scrH + OFFSCREEN; }

    // ACELERACIÓN DE FREE FIRE (medida con un dedo, en los dos sentidos y desde dos inicios): en
    // horizontal, cada píxel gira 2,5 + 0,03·d, con d = distancia horizontal al punto donde se apoyó
    // (a 550 px gira 6 veces más). No depende del tiempo; en vertical no ocurre. Se deshace aquí:
    //   giro(d) ~ d + k·d²/2   =>   d(u) = (raíz(1 + 2k·u) - 1) / k,   k = 0,03 / 2,5 = 0,012
    // con u = movimiento pedido acumulado. Así el mismo recorrido del ratón gira siempre lo mismo.
    static double gameAccel = 0;
    static double turnOf(double d) { return d * (1 + gameAccel * Math.abs(d) / 2); }
    static double fingerOf(double u) {
        return gameAccel <= 0 ? u : Math.signum(u) * (Math.sqrt(1 + 2 * gameAccel * Math.abs(u)) - 1) / gameAccel;
    }
    // Punto de inicio FIJO de la cámara ("cs"), como hace SwagPlayer. Al saber de antemano dónde
    // empieza, el dedo se deja apoyado desde que se entra en modo disparo y tras cada levantada:
    // así, al disparar, ya lleva los ~60 ms que Free Fire exige para que mande él.
    static float startX = Float.NaN, startY = Float.NaN;

    static void camPress(float x, float y, long now) throws Exception {
        camPid = camPid == PID_CAM_A ? PID_CAM_B : PID_CAM_A;
        if (camPid == pendingLiftPid) { up(pendingLiftPid); pendingLiftPid = -1; }
        down(camPid, x, y);
        camDown = true; camX = x; camY = y; camMaxDist = 0;
        pressX = x; pressY = y;
        camDownAt = System.nanoTime();        // tras enviarlo: el primer envío puede tardar decenas de ms
        prerollPending = true;                // si hace falta o no se decide al empezar a mover
    }
    // Cuánto avanzar en la dirección unitaria (ux,uy) para quedar a `r` px de donde se apoyó el dedo,
    // en el lado hacia el que se mueve. Si ya está en ese lado, 0. Si está en el contrario, cruza
    // la zona muerta de un salto: como nunca se pasa de `r` (< 16 px), no gira la cámara.
    static double jumpTo(double r, double ux, double uy) {
        double ox = camX - pressX, oy = camY - pressY, c = ox * ox + oy * oy - r * r;
        double b = ox * ux + oy * uy, disc = b * b - c;
        if (c >= 0 && b >= 0 || disc <= 0) return 0;
        return -b + Math.sqrt(disc);
    }
    static boolean inside(double x, double y) { return x >= minX() && x <= maxX() && y >= minY() && y <= maxY(); }

    // fracción (0..1) de (vx,vy) que cabe desde (x,y) sin salirse de los límites
    static double fits(double x, double y, double vx, double vy) {
        double f = 1.0;
        if (vx > 0) f = Math.min(f, (maxX() - x) / vx); else if (vx < 0) f = Math.min(f, (minX() - x) / vx);
        if (vy > 0) f = Math.min(f, (maxY() - y) / vy); else if (vy < 0) f = Math.min(f, (minY() - y) / vy);
        return Math.max(0, Math.min(1, f));
    }

    // el botón de disparo, si se arrastra, no sale de la mitad derecha de la pantalla
    static double fitsFire(double x, double y, double vx, double vy) {
        double f = 1.0, x0 = scrW * MIN_X_FRAC, x1 = scrW - EDGE, y0 = EDGE, y1 = scrH - EDGE;
        if (vx > 0) f = Math.min(f, (x1 - x) / vx); else if (vx < 0) f = Math.min(f, (x0 - x) / vx);
        if (vy > 0) f = Math.min(f, (y1 - y) / vy); else if (vy < 0) f = Math.min(f, (y0 - y) / vy);
        return Math.max(0, Math.min(1, f));
    }

    // puntos sin botones donde se puede apoyar el dedo (los calcula el PC con el perfil)
    static float[] pressPts = new float[0];
    // QUIÉN APUNTA MIENTRAS SE DISPARA (medido en Free Fire, 4 direcciones por caso):
    //  - si el dedo de cámara ya llevaba apoyado ~60 ms (aunque no se moviera), manda él;
    //  - si ese dedo se levanta sin soltar el disparo, pasa a mandar el botón de disparo;
    //  - un dedo de cámara apoyado DESPUÉS del disparo no gira nada, aunque se solapen;
    //  - soltar y volver a apoyar el botón 40 ms permite seguir apuntando con él;
    //  - con un dedo de cámara apoyado desde antes, arrastrar el botón no gira nada.
    static boolean camOwns = false;
    static final long OWN_AGE_NS = 60000000L;
    static final long HANDOFF_NS = 50000000L, FIRE_REPRESS_NS = 40000000L;
    static final long IDLE_LIFT_NS = 2500000000L;     // ratón quieto este tiempo: levantar la cámara
    static final long FAR_LIFT_NS = 400000000L;       // ...o ésta, si quedó lejos de donde se apoyó
    static final float FAR_X = 200, FAR_Y = 300;
    static final long UNSURE_LIFT_NS = 150000000L;
    static final float UNSURE_MAX = 19;
    static float fireHomeX, fireHomeY;
    static long fireRePressAt = 0;
    static boolean firePreroll = false;    // el botón está apoyado y aún no ha gastado su zona muerta

    // Velocidad del ratón: lo recorrido en los últimos 30 ms. Medirla entre dos informes no vale:
    // adb los entrega a veces juntos y un movimiento lento parecía rapidísimo (y se quedaba sin
    // compensar la zona muerta).
    static final long SPEED_WINDOW_NS = 30000000L;
    static final long[] repAt = new long[64];
    static final double[] repLen = new double[64];
    static int repIdx = 0;
    static double speedOf(long now, double len) {
        repAt[repIdx] = now; repLen[repIdx] = len; repIdx = (repIdx + 1) % repAt.length;
        double sum = 0;
        for (int q = 0; q < repAt.length; q++) if (repAt[q] != 0 && now - repAt[q] < SPEED_WINDOW_NS) sum += repLen[q];
        return sum / (SPEED_WINDOW_NS / 1e9);
    }

    static void camReport(double dx, double dy) {
        long now = System.nanoTime();
        long dt = now - lastReportNs;
        if (dt > 500000 && dt < 30000000) intervalNs = Math.max(1e6, Math.min(20e6, intervalNs * 0.8 + dt * 0.2));
        camSpeed = speedOf(now, Math.hypot(dx, dy));
        lastReportNs = now;
        if (rec) say("rr " + now / 1000 + " " + dx + " " + dy);
        pendX += dx; pendY += dy;
        spreadEndNs = now + (long) intervalNs;
    }

    static void camStep(long now) throws Exception {
        if (!camOn) { lastTickNs = now; return; }
        if (pendX != 0 || pendY != 0) {
            long span = spreadEndNs - lastTickNs;
            double f = span <= 0 ? 1.0 : Math.min(1.0, (double) (now - lastTickNs) / span);
            double tx = pendX * f, ty = pendY * f;
            pendX -= tx; pendY -= ty;
            if (Math.abs(pendX) < 1e-3 && Math.abs(pendY) < 1e-3) { pendX = 0; pendY = 0; }
            camApply(tx, ty, now);
        } else {
            camIdle(now);
            if (!camDown && !fireDrag && !Float.isNaN(startX) && now >= blockUntilNs && camGapOk(now)) {
                camPress(startX, startY, now);
                blockUntilNs = now + PREROLL_HOLD_NS;
            }
        }
        lastTickNs = now;
    }

    static void camApply(double vx, double vy, long now) throws Exception {
        if (fireDrag) {                       // disparando: el ratón arrastra el botón de disparo
            if (now < blockUntilNs || fireRePressAt != 0) { pendX += vx; pendY += vy; return; }
            // sólo en un toque corto (clic ya soltado): no hay nada que apuntar
            if (fireMode == MODE_INDEPENDENT && (!camOwns || !camDown)) return;
            if (!camOwns) {                   // apunta el propio botón de disparo
                // El botón tiene la misma zona muerta que un dedo de cámara (medido en Free Fire: sin
                // salto, 16 px casi no giran; con 13 px de salto, 8 y 16 px giran lo que deben)
                if (firePreroll) {
                    double ddx = vx + pendX, ddy = vy + pendY, dl = Math.hypot(ddx, ddy);
                    // 1-2 px sueltos no dicen hacia dónde va el ratón y desviarían el salto: se guardan
                    // (no se pierden). Dentro de la zona muerta no habrían girado la cámara igualmente
                    if (dl < PREROLL_MIN_MOVE) { pendX += vx; pendY += vy; return; }
                    firePreroll = false;
                    if (dl > 0 && camSpeed < PREROLL_MAX_SPEED
                            && fitsFire(fireX, fireY, ddx / dl * PREROLL, ddy / dl * PREROLL) >= 1) {
                        fireX = (float) (fireX + ddx / dl * PREROLL); fireY = (float) (fireY + ddy / dl * PREROLL);
                        px[PID_FIRE] = fireX; py[PID_FIRE] = fireY; dirty = true;
                        blockUntilNs = now + PREROLL_HOLD_NS;
                        pendX += vx; pendY += vy;
                        return;
                    }
                }
                double f = fitsFire(fireX, fireY, vx, vy);
                fireX = (float) (fireX + vx * f); fireY = (float) (fireY + vy * f);
                px[PID_FIRE] = fireX; py[PID_FIRE] = fireY; dirty = true;
                if (f >= 1) return;
                // sin más recorrido, y un dedo de cámara nuevo no serviría: volver a apoyar el botón
                note("limite del boton en " + fireX + "," + fireY + ": se vuelve a pulsar");
                up(PID_FIRE);
                fireRePressAt = now + FIRE_REPRESS_NS;
                pendX += vx * (1 - f); pendY += vy * (1 - f);
                return;
            }
        }
        if (now < blockUntilNs) { pendX += vx; pendY += vy; return; }
        if (!camDown) {
            if (!camGapOk(now)) { pendX += vx; pendY += vy; return; }
            // dedo nuevo (id alterno). Se apoya siempre en el lado de la franja CONTRARIO al giro
            // (también el primero), en los dos ejes y en proporción a la dirección: así tiene el
            // máximo recorrido por delante en cualquier ángulo y hay menos re-apoyos
            double ddx = vx + pendX, ddy = vy + pendY, dm = Math.max(Math.abs(ddx), Math.abs(ddy));
            float sx = dm == 0 ? ccx : (float) (ccx - ddx / dm * chw * 0.9);
            float sy = dm == 0 ? ccy : (float) (ccy - ddy / dm * chh * 0.9);
            if (dm > 0) {                     // el punto libre con más recorrido en esa dirección
                double k = 5000 / dm, best = -1;
                // con puntos seguros, sólo se usan ellos (la franja puede rozar un botón)
                if (!Float.isNaN(startX)) { sx = startX; sy = startY; best = fits(sx, sy, ddx * k, ddy * k); }
                for (int q = 0; q + 1 < pressPts.length; q += 2) {
                    double r = inside(pressPts[q], pressPts[q + 1])
                            ? fits(pressPts[q], pressPts[q + 1], ddx * k, ddy * k) : -1;
                    if (r > best) { best = r; sx = pressPts[q]; sy = pressPts[q + 1]; }
                }
            }
            camPress(sx, sy, now);
            blockUntilNs = now + (camSpeed < PREROLL_MAX_SPEED ? PREROLL_HOLD_NS : PRESS_HOLD_NS);
            pendX += vx; pendY += vy;
            return;
        }
        if (prerollPending) {
            double ddx = vx + pendX, ddy = vy + pendY, dl = Math.hypot(ddx, ddy);
            // Pendiente hasta SALIR de la zona muerta. Antes se daba por hecha con el primer
            // movimiento rápido aunque no saliera, y el siguiente movimiento lento se perdía entero
            // (simulado: 17 de 30 px y 120 ms sin respuesta).
            // Tampoco basta con haber saltado: si luego se va al lado contrario hay que volver a saltar
            // (cruzar la zona muerta despacio perdía 28 px, 120 ms sin respuesta).
            double jump = 0;
            // Entre 15 y 17 px no se sabe si ya gira: ahí no se salta (podría girar de golpe); si hay
            // una pausa, camIdle apoya un dedo nuevo.
            if (camMaxDist >= TAP_SLOP) prerollPending = false;
            else if (camMaxDist < DEAD_ZONE && dl > 0 && jumpTo(PREROLL, ddx / dl, ddy / dl) > 1) {
                if (dl < PREROLL_MIN_MOVE) { pendX += vx; pendY += vy; return; }
                if (camSpeed < PREROLL_MAX_SPEED) jump = jumpTo(PREROLL, ddx / dl, ddy / dl);
            }
            if (jump > 0) {
                camX = (float) (camX + ddx / dl * jump); camY = (float) (camY + ddy / dl * jump);
                px[camPid] = camX; py[camPid] = camY; dirty = true;
                camMaxDist = Math.max(camMaxDist, PREROLL);
                lastMotionNs = now;
                blockUntilNs = now + PREROLL_HOLD_NS;
                pendX += vx; pendY += vy;
                return;
            }
        }
        // El dedo se APOYA siempre en un punto sin botones y, una vez apoyado, recorre sólo la
        // mitad derecha (ver minX): nunca la del joystick.
        double mx = vx;                       // lo pedido; vx pasa a ser lo que se mueve el dedo
        vx = pressX + fingerOf(turnOf(camX - pressX) + mx) - camX;
        double nx = camX + vx, ny = camY + vy;
        if (inside(nx, ny)) {
            camX = (float) nx; camY = (float) ny;
            px[camPid] = camX; py[camPid] = camY; dirty = true;
            camMaxDist = Math.max(camMaxDist, (float) Math.hypot(camX - pressX, camY - pressY));
            lastMotionNs = now;
            return;
        }
        // llegó al borde de la pantalla: avanzar hasta él, levantar y seguir con otro dedo
        double f = fits(camX, camY, vx, vy);
        if (f > 0.01) {
            camX = (float) (camX + vx * f); camY = (float) (camY + vy * f);
            px[camPid] = camX; py[camPid] = camY; dirty = true;
            camMaxDist = Math.max(camMaxDist, (float) Math.hypot(camX - pressX, camY - pressY));
        }
        if (now - camDownAt < MIN_TOUCH_NS) {
            pendX += mx * (1 - f); pendY += vy * (1 - f);
            return;
        }
        pendX += mx * (1 - f); pendY += vy * (1 - f);
        if (fireDrag) {                       // disparando: le pasa el mando al botón de disparo
            // también en modo independiente: mover el botón es mejor que dejar la mira muerta
            up(camPid); camDown = false; camOwns = false;
            fireMode = MODE_HANDOFF; firePreroll = true;
            note("limite de la camara en " + camX + "," + camY + ": apunta el boton");
            blockUntilNs = now + HANDOFF_NS;
            return;
        }
        camRelease();
        blockUntilNs = now + TICK_NS / 2;
    }

    static void camIdle(long now) throws Exception {
        // ratón quieto: devolver el dedo al centro sin que se note
        if (fireDrag) return;
        // Cada dedo nuevo vuelve a tener zona muerta, y el que ya está apoyado es el que puede
        // apuntar al disparar: se conserva y sólo se levanta tras un buen rato quieto. Si casi no
        // se ha movido no se levanta (haría falta el empujón de camRelease y la cámara giraría sola).
        // Si quedó lejos, en cuanto hay una pausa corta: cerca del inicio tiene más precisión (por la
        // aceleración del juego) y todo el recorrido libre para la próxima ráfaga.
        // Si se movió tan poco que quizá siga en la zona muerta, el próximo movimiento podría perderse:
        // en una pausa corta se cambia por un dedo nuevo, cuya zona muerta sí se sabe compensar.
        if (camDown && camMaxDist > 1 && camMaxDist < UNSURE_MAX && now - lastMotionNs > UNSURE_LIFT_NS
                && now - camDownAt >= MIN_TOUCH_NS) {
            camRelease(); blockUntilNs = now + TICK_NS / 2;
            return;
        }
        boolean far = Math.abs(camX - pressX) > FAR_X || Math.abs(camY - pressY) > FAR_Y;
        if (camDown && camMaxDist >= TAP_SLOP && now - lastMotionNs > (far ? FAR_LIFT_NS : IDLE_LIFT_NS)
                && now - camDownAt >= MIN_TOUCH_NS) {
            camRelease(); blockUntilNs = now + TICK_NS / 2;
        }
    }

    static void camRelease() throws Exception {
        if (!camDown) return;
        if (pendingLiftPid >= 0 && pendingLiftPid != camPid) { up(pendingLiftPid); pendingLiftPid = -1; }
        camDown = false;
        long age = System.nanoTime() - camDownAt;
        if (camMaxDist >= TAP_SLOP && age >= MIN_TOUCH_NS) { up(camPid); return; }
        if (camMaxDist >= TAP_SLOP) {          // se movió pero vivió poco: levantarlo más tarde
            pendingLiftPid = camPid;
            pendingLiftAt = camDownAt + MIN_TOUCH_NS;
            return;
        }
        // no llegó a pasar la zona muerta: cancelarlo. Ni gira la cámara (un empujón sí lo haría,
        // porque la zona muerta sólo se come la ida) ni cuenta como toque si es el único dedo.
        cancelOrUp(camPid);
    }

    static void cancelOrUp(int id) {
        synchronized (L) {
            if (indexOf(id) < 0) return;
            if (pointers.size() > 1) { up(id); return; }   // cancelar soltaría también los demás
            try {
                flushMove();
                send(ACTION_CANCEL, stamp(now()));
                pointers.clear();
                if (isCam(id)) camLiftedAt = System.nanoTime();
                if (diag) say("log dedo " + id + " cancelado");
            } catch (Throwable e) { fail("cancelar el dedo " + id, e); }
        }
    }

    // ---- Limpieza central: TODAS las salidas (orden, cierre, conexión perdida, error) pasan por aquí
    static boolean isCam(int id) { return id == PID_CAM_A || id == PID_CAM_B; }

    static void releaseAll(String why) {
        synchronized (L) {
            boolean firing = fireState != FIRE_UP, broken = false;
            long n = fireSeq;
            StringBuilder ids = new StringBuilder();
            for (int[] q : pointers) ids.append(' ').append(q[0]);
            boolean young = camMaxDist < TAP_SLOP || System.nanoTime() - camDownAt < MIN_TOUCH_NS;
            // primero el estado: nada pendiente puede volver a apoyar un dedo
            camOn = camDown = camOwns = fireDrag = prerollPending = firePreroll = false;
            fireState = FIRE_UP; fireRePressAt = 0; fireTapUntil = 0; pendingLiftPid = -1;
            pendX = pendY = 0; blockUntilNs = 0;
            boolean hadCam = indexOf(PID_CAM_A) >= 0 || indexOf(PID_CAM_B) >= 0;
            while (!pointers.isEmpty()) {      // el disparo y los controles antes que la cámara
                int idx = 0;
                for (int i = 0; i < pointers.size(); i++) if (!isCam(pointers.get(i)[0])) { idx = i; break; }
                try {
                    // un dedo de cámara recién apoyado contaría como un toque: se cancela
                    if (pointers.size() == 1 && isCam(pointers.get(0)[0]) && young) {
                        flushMove();
                        send(ACTION_CANCEL, stamp(now()));
                    } else sendUp(idx);
                    pointers.remove(idx);
                } catch (Throwable e) {
                    broken = true;
                    say("err al soltar: " + cause(e));
                    try { send(ACTION_CANCEL, stamp(now())); } catch (Throwable e2) { say("err al cancelar: " + cause(e2)); }
                    pointers.clear();
                }
            }
            dirty = false;
            if (hadCam) camLiftedAt = System.nanoTime();
            if (ids.length() > 0) say("log soltados los dedos" + ids + ": " + why);
            if (firing) say("fa " + n + " up " + why);
            if (broken) sweepLater();          // último recurso: cancelar lo que Android aún vea apoyado
        }
    }

    static void sweepLater() {
        if (DRY) return;
        Thread t = new Thread(() -> {
            try { Thread.sleep(300); } catch (InterruptedException e) { return; }
            checkStuck(true);
        });
        t.setDaemon(true);
        t.start();
    }

    // Tras un fallo o una desconexión, lo que quede en la tubería es viejo: se ignora hasta "sync"
    static boolean fenced = false;
    static void lose(String why) {
        fenced = true;
        releaseAll(why);
        say("lost " + why);
    }

    static void fail(String what, Throwable e) {
        say("err al " + what + ": " + cause(e));
        lose("error de inyección");
    }

    static final long LEASE_NS = envInt("FFLEASE", 1500) * 1000000L;
    static volatile long lastLineNs = 0;
    static volatile boolean leaseOn = false;

    static void camOff() throws Exception {
        camOn = false; pendX = pendY = 0; camOwns = false;
        camRelease();
    }

    // ---- Disparo: una pulsación física = un contacto, con su número ----
    // FIRE_UP -> FIRE_WAIT (sólo si la cámara aún no puede mandar) -> FIRE_DOWN -> FIRE_UP
    static final int FIRE_UP = 0, FIRE_WAIT = 1, FIRE_DOWN = 2;
    static final int MODE_HANDOFF = 0, MODE_BUTTON = 1, MODE_INDEPENDENT = 2;
    static final long FIRE_WAIT_MAX_NS = 150000000L;
    static int fireState = FIRE_UP, fireMode = MODE_HANDOFF;
    static long fireSeq = 0, fireWaitUntil = 0, fireTapUntil = 0;

    static void fireDown(long seq, float x, float y, int mode) throws Exception {
        if (fireTapUntil != 0) fireUp("clic corto");      // otro clic antes de acabar el anterior
        if (fireState != FIRE_UP) { say("err disparo " + seq + " repetido: sigue activo el " + fireSeq); return; }
        if (seq <= fireSeq) { say("err disparo " + seq + " antiguo ignorado"); return; }
        long now = System.nanoTime();
        fireSeq = seq; fireMode = mode; fireHomeX = x; fireHomeY = y;
        if (mode == MODE_INDEPENDENT && camOn && !camReady(now)) {
            // Free Fire sólo deja apuntar a un dedo de cámara apoyado ANTES del disparo
            // (si se acaba de levantar el anterior, lo apoya pacer() al acabar la pausa)
            if (!camDown && camGapOk(now)) camPressStart(now);
            fireState = FIRE_WAIT; fireWaitUntil = System.nanoTime() + FIRE_WAIT_MAX_NS;   // después de enviar el dedo
            return;
        }
        firePress(now, false);
    }

    static void camPressStart(long now) throws Exception {
        camPress(Float.isNaN(startX) ? ccx : startX, Float.isNaN(startY) ? ccy : startY, now);
        blockUntilNs = Math.max(blockUntilNs, now + PREROLL_HOLD_NS);
    }

    static boolean camReady(long now) { return camDown && now - camDownAt >= OWN_AGE_NS; }

    static void firePress(long now, boolean tap) throws Exception {
        fireRePressAt = 0; fireX = fireHomeX; fireY = fireHomeY; fireDrag = true;
        camOwns = fireMode != MODE_BUTTON && camReady(now);
        // la cámara no llegó a poder mandar: que apunte el botón, o este disparo se quedaría sin mira
        if (fireMode == MODE_INDEPENDENT && !camOwns && camOn && !tap) fireMode = MODE_HANDOFF;
        firePreroll = fireMode != MODE_INDEPENDENT;
        if (fireMode != MODE_INDEPENDENT && !camOwns) {
            if (camDown) {                     // pedido así, o recién apoyado (no se sabe quién mandaría)
                if (camMaxDist < TAP_SLOP) cancelOrUp(camPid); else up(camPid);
                camDown = false; prerollPending = false;
                blockUntilNs = now + HANDOFF_NS;
            }
            // que el juego vea la pulsación antes del salto
            blockUntilNs = Math.max(blockUntilNs, now + PREROLL_HOLD_NS);
        }
        note("dispara modo=" + fireMode + " apunta=" + (camOwns ? "camara" : "boton") + " camara_apoyada_ms="
                + (camDown ? (System.nanoTime() - camDownAt) / 1000000 : -1) + " dedos=" + pointers.size());
        fireState = FIRE_DOWN;
        long n = fireSeq;
        down(PID_FIRE, fireX, fireY);
        if (fireState == FIRE_DOWN && fireSeq == n) say("fa " + n + " down");   // si falló, fail() ya lo soltó
    }

    // El usuario soltó mientras se esperaba a la cámara (<= 60 ms): ese clic no se pierde, se da
    // como un toque corto. Si se suelta por otra causa (foco, error...), se anula con fireUp().
    static void fireReleasedByUser(long now) throws Exception {
        if (fireState == FIRE_WAIT) {
            firePress(now, true);
            if (fireState == FIRE_DOWN) fireTapUntil = System.nanoTime() + MIN_TOUCH_NS;
        } else if (fireTapUntil == 0) fireUp("clic soltado");
    }

    static void fireUp(String why) {
        if (fireState == FIRE_UP) return;
        note("suelta disparo");
        long n = fireSeq;
        fireState = FIRE_UP;                   // también anula una pulsación en espera o un re-apoyo
        fireDrag = false; camOwns = false; fireRePressAt = 0; fireTapUntil = 0; firePreroll = false;
        up(PID_FIRE);
        if (!fenced) say("fa " + n + " up " + why);
    }

    // Al pararse, repetir la última posición, como una pantalla táctil real. Android remuestrea los
    // toques en cada fotograma y, con el dedo en marcha, ADELANTA su posición (InputConsumer, hasta
    // la mitad del tiempo entre las dos últimas muestras). Si después no llega nada, el juego se
    // queda con esa posición de más y el siguiente movimiento la pierde (medido: ~2 px al parar).
    static final int SETTLE_EVENTS = 3;
    static int settle = 0;
    static long diagAt = 0;
    static void pacer() {
        long base = now(), k = 0;
        long next = System.nanoTime();
        while (true) {
            next += PERIOD_MS * 1000000L;
            long wait;
            while ((wait = next - System.nanoTime()) > 0) java.util.concurrent.locks.LockSupport.parkNanos(wait);
            k++;
            long expected = base + k * PERIOD_MS;
            long real = now();
            if (Math.abs(real - expected) > 2) { base = real; k = 0; expected = real; next = System.nanoTime(); }
            synchronized (L) {
                long t = System.nanoTime();
                try {
                    if (leaseOn && !fenced && t - lastLineNs > LEASE_NS
                            && (camOn || !pointers.isEmpty() || fireState != FIRE_UP)) lose("sin señal del PC");
                    if (fireTapUntil != 0 && t >= fireTapUntil) fireUp("clic corto");
                    if (fireState == FIRE_WAIT && (camReady(t) || t >= fireWaitUntil)) firePress(t, false);
                    if (fireRePressAt != 0 && t >= fireRePressAt) {
                        fireRePressAt = 0;
                        if (fireDrag) {
                            fireX = fireHomeX; fireY = fireHomeY; firePreroll = true;
                            down(PID_FIRE, fireX, fireY);
                            blockUntilNs = System.nanoTime() + 30000000L;
                        }
                    }
                    if (pendingLiftPid >= 0 && t >= pendingLiftAt) { up(pendingLiftPid); pendingLiftPid = -1; }
                    if (fireState == FIRE_WAIT && camOn && !camDown && camGapOk(System.nanoTime()))
                        camPressStart(System.nanoTime());
                    camStep(System.nanoTime());
                    if (dirty && !pointers.isEmpty()) { send(ACTION_MOVE, stamp(expected)); settle = SETTLE_EVENTS; }
                    else if (settle > 0 && !pointers.isEmpty()) { send(ACTION_MOVE, stamp(expected)); settle--; }
                    dirty = false;
                } catch (Throwable e) { fail("mover", e); }
                if (diag && t - diagAt > 1000000000L) {     // resumen: nunca un registro por movimiento
                    if (moveCount > 0) say("log " + moveCount + " movimientos en el último segundo, dedos " + pointers.size());
                    moveCount = 0; diagAt = t;
                }
            }
        }
    }

    static void injectRaw(Object ev) throws Exception {
        if (setDisplayId != null) try { setDisplayId.invoke(ev, 0); } catch (Exception ignored) {}
        if (!DRY) injectMethod.invoke(injector, ev, 0);
    }

    // ---- Limpieza de gestos atascados ----
    // Si un dedo inyectado se queda "apoyado" (p. ej. el proceso murió sin levantarlo),
    // Android añade todos los toques nuevos a ese gesto viejo y los manda a la ventana
    // donde empezó (a veces el escritorio de Droidloom): nada funciona. Aquí se detecta
    // en dumpsys y se cancela.
    static String lastStuckKey = null;

    static void cancelPointers(int[] ids) throws Exception {
        int n = ids.length;
        Object props = Array.newInstance(propCls, n), coords = Array.newInstance(coordCls, n);
        for (int i = 0; i < n; i++) {
            Object pp = propCls.newInstance();
            propCls.getField("id").setInt(pp, ids[i]);
            propCls.getField("toolType").setInt(pp, TOOL_TYPE_FINGER);
            Array.set(props, i, pp);
            Array.set(coords, i, coordCls.newInstance());
        }
        // hora actual como downTime: Android rechaza un downTime anterior al último que vio
        long t = now();
        Object ev = obtain.invoke(null, t, t, ACTION_CANCEL, n, props, coords, 0, 0, 1f, 1f, 0, 0,
                SOURCE_TOUCHSCREEN, 0);
        injectRaw(ev);
        recycle.invoke(ev);
    }

    static void checkStuck(boolean immediate) {
        try {
            Process p = new ProcessBuilder("dumpsys", "input").redirectErrorStream(true).start();
            BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream()));
            String line, found = null;
            boolean inTouch = false;
            while ((line = r.readLine()) != null) {
                if (line.contains("TouchStatesByDisplay")) inTouch = true;
                else if (inTouch && line.contains("CursorStatesByDisplay")) inTouch = false;
                if (inTouch && line.contains("DeviceId(-1)") && line.contains("touchingPointers=[")) found = line;
            }
            p.waitFor();
            if (found == null) { lastStuckKey = null; return; }
            java.util.regex.Matcher dm = java.util.regex.Pattern.compile("downTimeInTarget=(\\d+)").matcher(found);
            if (!dm.find()) return;
            long downNs = Long.parseLong(dm.group(1));
            String tp = found.substring(found.indexOf("touchingPointers=["));
            tp = tp.substring(0, tp.indexOf("]") + 1);
            java.util.regex.Matcher im = java.util.regex.Pattern.compile("id=(\\d+)").matcher(tp);
            java.util.ArrayList<Integer> ids = new java.util.ArrayList<>();
            while (im.find()) ids.add(Integer.parseInt(im.group(1)));
            if (ids.isEmpty()) return;
            String key = downNs + ":" + ids;
            synchronized (L) {
                boolean ours = !pointers.isEmpty() || pendingLiftPid >= 0;
                // sólo si NO tenemos dedos propios y el gesto lleva así al menos dos comprobaciones
                if (!ours && (immediate || key.equals(lastStuckKey))) {
                    int[] arr = new int[ids.size()];
                    for (int i = 0; i < arr.length; i++) arr[i] = ids.get(i);
                    cancelPointers(arr);
                    say("log gesto atascado cancelado: dedos " + ids);
                    lastStuckKey = null;
                    return;
                }
            }
            lastStuckKey = key;
        } catch (Exception e) {
            say("err checkStuck " + cause(e));
        }
    }

    // ¿Hay un campo de texto abierto? Free Fire (Unity) abre un diálogo con EditText
    // cuando pulsas el chat, y el IME del host pasa a mostrarse.
    static boolean imeOpen() {
        try {
            Process p = new ProcessBuilder("dumpsys", "input_method").redirectErrorStream(true).start();
            BufferedReader r = new BufferedReader(new InputStreamReader(p.getInputStream()));
            String line;
            boolean shown = false, textEditor = false, nextIsEditor = false;
            while ((line = r.readLine()) != null) {
                String s = line.trim();
                if (s.startsWith("mInputShown=true")) shown = true;
                if (nextIsEditor) {
                    nextIsEditor = false;
                    // "inputType=0x280001 imeOptions=..." -> distinto de 0 = hay un campo de texto
                    if (s.startsWith("inputType=0x")) {
                        String hex = s.substring(12).split(" ")[0];
                        try { if (Long.parseLong(hex, 16) != 0) textEditor = true; } catch (Exception ignored) {}
                    }
                }
                if (s.equals("curEditorInfo:")) nextIsEditor = true;
            }
            p.waitFor();
            return shown || textEditor;
        } catch (Exception e) {
            return false;
        }
    }

    static void startDaemon(Runnable task, int priority) {
        Thread t = new Thread(task);
        t.setDaemon(true);
        t.setPriority(priority);
        t.start();
    }

    /** Avisa ("ime 0|1") al abrirse o cerrarse un campo de texto. Sólo mira tras una orden "iq". */
    static void watchIme() {
        boolean last = false;
        while (true) {
            long until;
            synchronized (imeLock) { until = imeWatchUntil; }
            try {
                if (last || System.nanoTime() < until) {
                    boolean cur = imeOpen();
                    if (cur != last) { last = cur; say("ime " + (cur ? 1 : 0)); }
                    Thread.sleep(last ? 700 : 300);
                } else {
                    synchronized (imeLock) { imeLock.wait(1000); }
                }
            } catch (InterruptedException e) { return; }
        }
    }

    // ---- Órdenes del PC ----
    // Las únicas que se atienden mientras se ignora lo viejo de la tubería (ver `fenced`)
    static final java.util.Set<String> ALWAYS = new java.util.HashSet<>(
            java.util.Arrays.asList("p", "r", "q", "u", "fu", "sync", "sz", "dg", "rec"));

    static float num(String[] a, int i) { return Float.parseFloat(a[i]); }

    static void enableCamera(String[] a) {     // cx cy medio-ancho medio-alto
        ccx = num(a, 1); ccy = num(a, 2);
        chw = num(a, 3); chh = a.length > 4 ? num(a, 4) : chw;
        chw = Math.max(20, Math.min(chw, Math.min(ccx - 8, scrW - 8 - ccx)));
        chh = Math.max(20, Math.min(chh, Math.min(ccy - 8, scrH - 8 - ccy)));
        camOn = true;
    }

    static void setPressPoints(String[] a) {   // x1 y1 x2 y2 ...
        float[] t = new float[(a.length - 1) / 2 * 2];
        for (int q = 0; q < t.length; q++) t[q] = num(a, q + 1);
        pressPts = t;
    }

    static void releaseFire(String[] a) throws Exception {   // [n [1]]: la pulsación n (1 = la soltó el usuario)
        if (a.length >= 2 && Long.parseLong(a[1]) < fireSeq) return;
        if (a.length > 2 && a[2].equals("1")) fireReleasedByUser(System.nanoTime());
        else fireUp("orden del PC");
    }

    static void setFrame(String[] a) {         // ancho alto [x y]
        float nox = a.length > 4 ? num(a, 3) : 0, noy = a.length > 4 ? num(a, 4) : 0;
        float nw = num(a, 1), nh = num(a, 2);
        // con dedos apoyados, cambiar las coordenadas los movería
        if (nw != scrW || nh != scrH || nox != offX || noy != offY) releaseAll("cambio de tamaño");
        scrW = nw; scrH = nh; offX = nox; offY = noy;
    }

    static void handle(String line) throws Exception {
        String[] a = line.trim().split(" ");
        synchronized (L) { if (fenced && !ALWAYS.contains(a[0])) return; }
        switch (a[0]) {
            case "d": down(Integer.parseInt(a[1]), num(a, 2), num(a, 3)); break;
            case "m": move(Integer.parseInt(a[1]), num(a, 2), num(a, 3)); break;
            case "u": up(Integer.parseInt(a[1])); break;
            case "fd": synchronized (L) { fireDown(Long.parseLong(a[1]), num(a, 2), num(a, 3), Integer.parseInt(a[4])); } break;
            case "fu": synchronized (L) { releaseFire(a); } break;
            case "cr": synchronized (L) { camReport(Double.parseDouble(a[1]), Double.parseDouble(a[2])); } break;
            case "ca": synchronized (L) { enableCamera(a); } break;
            case "co": synchronized (L) { camOff(); } break;
            case "cp": synchronized (L) { setPressPoints(a); } break;
            case "cg": synchronized (L) { gameAccel = Math.max(0, Math.min(0.1, Double.parseDouble(a[1]))); } break;
            case "cs":                         // x y (sin números = ninguno)
                synchronized (L) {
                    startX = a.length < 3 ? Float.NaN : num(a, 1);
                    startY = a.length < 3 ? Float.NaN : num(a, 2);
                }
                break;
            case "sz": synchronized (L) { setFrame(a); } break;
            case "sync": synchronized (L) { fenced = false; say("synced " + a[1]); } break;
            case "p": leaseOn = true; say("pong"); break;
            case "iq":
                synchronized (imeLock) { imeWatchUntil = System.nanoTime() + 3000000000L; imeLock.notifyAll(); }
                break;
            case "dg": diag = a[1].equals("1"); break;
            case "rec": rec = a[1].equals("1"); note("grabando"); break;
            case "r": releaseAll(line.length() > 2 ? line.substring(2) : "orden del PC"); sweepLater(); break;
            case "q": exit("salida"); break;
            default: break;
        }
    }

    static void exit(String why) {
        releaseAll(why);
        drainOutput();
        System.exit(0);
    }

    public static void main(String[] args) throws Exception {
        out = new PrintStream(new java.io.FileOutputStream(java.io.FileDescriptor.out), true);
        init();
        startOutput();
        lastLineNs = System.nanoTime();
        say("ready");
        // cierre normal de la máquina virtual (no cubre un "kill -9": para eso está checkStuck al arrancar)
        Runtime.getRuntime().addShutdownHook(new Thread(() -> releaseAll("cierre del inyector")));
        startDaemon(FFInject::pacer, Thread.MAX_PRIORITY);
        // OJO: dumpsys bloquea servicios del sistema mientras se ejecuta; hacerlo seguido
        // congela el juego. Sólo se comprueba al arrancar y cuando el PC suelta todo.
        if (!DRY) new Thread(() -> checkStuck(true)).start();
        startDaemon(FFInject::watchIme, Thread.NORM_PRIORITY);

        BufferedReader in = new BufferedReader(new InputStreamReader(System.in));
        String line;
        while ((line = in.readLine()) != null) {
            lastLineNs = System.nanoTime();
            try {
                handle(line);
            } catch (Exception e) {
                say("err orden '" + line.trim().split(" ")[0] + "': " + cause(e));
            }
        }
        exit("conexión cerrada");
    }
}
