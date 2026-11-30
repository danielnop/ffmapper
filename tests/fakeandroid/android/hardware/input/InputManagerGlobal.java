package android.hardware.input;
import android.view.InputEvent;
import android.view.MotionEvent;
import java.io.*;
import java.nio.file.*;
import java.util.*;
/**
 * "Android" de prueba. Comprueba que cada evento respeta las reglas de MotionEvent y anota todo en
 * $FFTEST_OUT. Si existe $FFTEST_FAIL ("acciones modo veces", p. ej. "1,6 throw 1") falla esos eventos.
 */
public class InputManagerGlobal {
    static final InputManagerGlobal I = new InputManagerGlobal();
    final TreeSet<Integer> down = new TreeSet<>();
    long downTime, lastTime;
    PrintStream log;
    public static InputManagerGlobal getInstance() { return I; }
    InputManagerGlobal() {
        try { log = new PrintStream(new FileOutputStream(System.getenv("FFTEST_OUT")), true); } catch (IOException e) { throw new RuntimeException(e); }
    }
    boolean shouldFail(int masked) throws IOException {
        Path f = Paths.get(System.getenv("FFTEST_FAIL"));
        if (!Files.exists(f)) return false;
        String[] a = Files.readString(f).trim().split(" ");
        if (a.length < 3 || !Arrays.asList(a[0].split(",")).contains("" + masked)) return false;
        int left = Integer.parseInt(a[2]) - 1;
        if (left <= 0) Files.delete(f); else Files.writeString(f, a[0] + " " + a[1] + " " + left);
        if (a[1].equals("throw")) throw new SecurityException("fallo simulado");
        return true;
    }
    void bad(String why) { log.println("MAL " + why); }
    public synchronized boolean injectInputEvent(InputEvent ie, int mode) throws IOException {
        MotionEvent e = (MotionEvent) ie;
        int m = e.action & 255, idx = e.action >> 8;
        if (shouldFail(m)) { log.println("FALLO " + m); return false; }
        TreeSet<Integer> ids = new TreeSet<>();
        for (int id : e.ids) if (!ids.add(id)) bad("id repetido " + id);
        if (e.eventTime < lastTime) bad("tiempo hacia atras");
        lastTime = e.eventTime;
        int who = e.ids.length > idx ? e.ids[idx] : -1;
        if (m != 0 && e.downTime != downTime) bad("downTime distinto");
        if (m == 0) { if (!down.isEmpty()) bad("DOWN con dedos " + down); down.clear(); down.add(who); downTime = e.downTime; if (e.ids.length != 1) bad("DOWN con varios"); }
        else if (m == 5) { if (down.isEmpty() || !down.add(who)) bad("POINTER_DOWN de " + who); if (!ids.equals(down)) bad("lista " + ids + " != " + down); }
        else {
            if (down.isEmpty()) bad("evento " + m + " sin dedos");
            if (!ids.equals(down)) bad("lista " + ids + " != " + down);
            if (m == 1) { if (down.size() != 1) bad("UP con varios dedos"); down.clear(); }
            else if (m == 6) { if (down.size() < 2 || !down.remove(who)) bad("POINTER_UP de " + who); }
            else if (m == 3) down.clear();
        }
        StringBuilder sb = new StringBuilder("EV " + System.nanoTime() / 1000000L + " " + m + " " + who);
        for (int i = 0; i < e.ids.length; i++) sb.append(' ').append(e.ids[i]).append(':').append(e.xs[i]).append(':').append(e.ys[i]);
        log.println(sb + " | " + down);
        return true;
    }
}
