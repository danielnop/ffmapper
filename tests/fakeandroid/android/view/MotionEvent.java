package android.view;
/** Doble de prueba: sólo lo que FFInject usa por reflexión. */
public class MotionEvent extends InputEvent {
    public static class PointerProperties { public int id, toolType; public PointerProperties() {} }
    public static class PointerCoords { public float x, y, pressure, size; public PointerCoords() {} }
    public long downTime, eventTime; public int action; public int[] ids; public float[] xs, ys;
    public static MotionEvent obtain(long downTime, long eventTime, int action, int n, PointerProperties[] p, PointerCoords[] c,
            int meta, int buttons, float xp, float yp, int dev, int edge, int source, int flags) {
        MotionEvent e = new MotionEvent();
        e.downTime = downTime; e.eventTime = eventTime; e.action = action;
        e.ids = new int[n]; e.xs = new float[n]; e.ys = new float[n];
        for (int i = 0; i < n; i++) { e.ids[i] = p[i].id; e.xs[i] = c[i].x; e.ys[i] = c[i].y; }
        return e;
    }
    public void setDisplayId(int d) {}
    public void recycle() {}
}
