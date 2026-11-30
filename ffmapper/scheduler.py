"""Tareas programadas del motor."""
import heapq
import threading
import time
class Scheduler:
    """Temporizador simple: ejecuta callbacks bajo el lock del motor."""

    def __init__(self, lock, on_error):
        self.lock = lock
        self.on_error = on_error
        self.q = []
        self.cv = threading.Condition()
        self.seq = 0
        threading.Thread(target=self._run, daemon=True).start()

    def after(self, ms, fn, *args):
        with self.cv:
            self.seq += 1
            heapq.heappush(self.q, (time.monotonic() + ms / 1000.0, self.seq, fn, args))
            self.cv.notify()

    def _run(self):
        while True:
            with self.cv:
                while not self.q:
                    self.cv.wait()
                t, _, fn, args = self.q[0]
                delay = t - time.monotonic()
                if delay > 0:
                    self.cv.wait(delay)
                    continue
                heapq.heappop(self.q)
            with self.lock:
                try:
                    fn(*args)
                except Exception:  # nunca matar el hilo
                    self.on_error("una tarea programada")
