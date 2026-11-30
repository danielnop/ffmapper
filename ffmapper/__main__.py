import glob
import os
import sys

# gtk4-layer-shell debe cargarse antes que libwayland-client; con Python eso
# sólo se garantiza precargándola. Nos re-ejecutamos una vez con LD_PRELOAD.
if "libgtk4-layer-shell" not in os.environ.get("LD_PRELOAD", ""):
    libs = sorted(glob.glob("/usr/lib/libgtk4-layer-shell.so*") + glob.glob("/usr/lib64/libgtk4-layer-shell.so*")
                  + glob.glob("/usr/lib/*/libgtk4-layer-shell.so*"))
    if libs:
        os.environ["LD_PRELOAD"] = (libs[0] + " " + os.environ.get("LD_PRELOAD", "")).strip()
        os.execv(sys.executable, [sys.executable, "-m", "ffmapper", *sys.argv[1:]])

from .app import main  # noqa: E402

sys.exit(main())
