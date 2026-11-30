// Script de KWin: informa al mapeador qué ventana tiene el foco y su geometría.
// Envía un JSON por D-Bus a io.ffmapper.Daemon.
function report() {
    var w = workspace.activeWindow;
    var info = { cls: "", x: 0, y: 0, w: 0, h: 0, full: false, caption: "" };
    if (w) {
        var g = w.clientGeometry ? w.clientGeometry : w.frameGeometry;
        info.cls = String(w.resourceClass || "");
        info.caption = String(w.caption || "");
        info.x = g.x; info.y = g.y; info.w = g.width; info.h = g.height;
        info.full = !!w.fullScreen;
    }
    callDBus("io.ffmapper.Daemon", "/io/ffmapper/Daemon", "io.ffmapper.Daemon", "Focus", JSON.stringify(info));
}

workspace.windowActivated.connect(function (w) {
    if (w && !w.ffmapperHooked) {
        w.ffmapperHooked = true;
        w.frameGeometryChanged.connect(function () { if (workspace.activeWindow === w) report(); });
        w.fullScreenChanged.connect(function () { if (workspace.activeWindow === w) report(); });
    }
    report();
});

var ffmapperTimer = new QTimer();
ffmapperTimer.interval = 1000;
ffmapperTimer.timeout.connect(report);
ffmapperTimer.start();
report();
