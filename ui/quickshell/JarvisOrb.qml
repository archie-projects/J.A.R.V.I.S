import QtQuick

Item {
    id: orb

    property string state: "idle"
    property bool effectsEnabled: true
    property bool active: true
    property real phase: 0.0

    readonly property color accent: Theme.stateColor(orb.state)
    readonly property bool isBusy: orb.state === "thinking" || orb.state === "transcribing" || orb.state === "speaking" || orb.state === "listening"

    implicitWidth: 160
    implicitHeight: 160

    Timer {
        // Low idle CPU usage (~12 fps calm idle, ~30 fps when active). Pauses if hidden or effects off.
        interval: orb.isBusy ? 33 : 85
        running: orb.active && orb.effectsEnabled && orb.visible
        repeat: true
        onTriggered: {
            const step = orb.state === "thinking" ? 0.11 :
                         orb.state === "transcribing" ? 0.14 :
                         orb.state === "speaking" ? 0.09 :
                         orb.state === "listening" ? 0.06 : 0.025;
            orb.phase = (orb.phase + step) % (Math.PI * 200);
            canvas.requestPaint();
        }
    }

    onStateChanged: canvas.requestPaint()
    onEffectsEnabledChanged: canvas.requestPaint()
    onWidthChanged: canvas.requestPaint()
    onHeightChanged: canvas.requestPaint()

    Canvas {
        id: canvas
        anchors.fill: parent
        renderTarget: Canvas.FramebufferObject
        onPaint: {
            const ctx = getContext("2d");
            const w = width;
            const h = height;
            const cx = w / 2;
            const cy = h / 2;
            const r = Math.min(w, h) * 0.44;
            ctx.reset();

            const col = orb.accent;
            const pulse = orb.effectsEnabled
                ? (1.0 + Math.sin(orb.phase * (orb.state === "speaking" ? 3.2 : 1.4)) * (orb.isBusy ? 0.07 : 0.025))
                : 1.0;

            // Ambient outer halo
            const halo = ctx.createRadialGradient(cx, cy, r * 0.15, cx, cy, r * 1.15);
            halo.addColorStop(0, Qt.rgba(col.r, col.g, col.b, orb.state === "error" ? 0.42 : 0.30));
            halo.addColorStop(0.55, Qt.rgba(col.r, col.g, col.b, 0.08));
            halo.addColorStop(1, "rgba(0,0,0,0)");
            ctx.fillStyle = halo;
            ctx.beginPath();
            ctx.arc(cx, cy, r * 1.15, 0, Math.PI * 2);
            ctx.fill();

            // Outer technical arc ring
            ctx.save();
            ctx.translate(cx, cy);
            ctx.rotate(orb.phase * 0.45);
            ctx.strokeStyle = Qt.rgba(col.r, col.g, col.b, 0.72);
            ctx.lineWidth = Math.max(1.5, r * 0.032);
            for (let i = 0; i < 3; i++) {
                const start = i * (Math.PI * 2 / 3);
                ctx.beginPath();
                ctx.arc(0, 0, r * 0.96, start, start + 1.45);
                ctx.stroke();
            }
            ctx.restore();

            // Counter-rotating inner segmented ring
            ctx.save();
            ctx.translate(cx, cy);
            ctx.rotate(-orb.phase * (orb.state === "thinking" ? 1.4 : 0.7));
            ctx.strokeStyle = Qt.rgba(col.r, col.g, col.b, 0.42);
            ctx.lineWidth = Math.max(1.0, r * 0.024);
            for (let j = 0; j < 6; j++) {
                const s = j * (Math.PI / 3);
                ctx.beginPath();
                ctx.arc(0, 0, r * 0.78, s, s + 0.55);
                ctx.stroke();
            }
            ctx.restore();

            // Speaking / Listening waveform ring
            if (orb.state === "speaking" || orb.state === "listening") {
                const bars = 28;
                ctx.strokeStyle = Qt.rgba(0.91, 0.97, 1.0, 0.85);
                ctx.lineWidth = Math.max(1.2, r * 0.025);
                for (let b = 0; b < bars; b++) {
                    const ang = (b / bars) * Math.PI * 2 + orb.phase * 0.2;
                    const wave = Math.abs(Math.sin(orb.phase * 2.5 + b * 0.7));
                    const len = r * (0.06 + wave * (orb.state === "speaking" ? 0.16 : 0.09));
                    ctx.beginPath();
                    ctx.moveTo(cx + Math.cos(ang) * r * 0.58, cy + Math.sin(ang) * r * 0.58);
                    ctx.lineTo(cx + Math.cos(ang) * (r * 0.58 + len), cy + Math.sin(ang) * (r * 0.58 + len));
                    ctx.stroke();
                }
            }

            // Inner glowing arc-reactor core
            const coreR = r * 0.44 * pulse;
            const core = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR);
            core.addColorStop(0, Qt.rgba(1.0, 1.0, 1.0, 0.95));
            core.addColorStop(0.32, Qt.rgba(col.r, col.g, col.b, 0.92));
            core.addColorStop(1, Qt.rgba(col.r, col.g, col.b, 0.05));
            ctx.fillStyle = core;
            ctx.beginPath();
            ctx.arc(cx, cy, coreR, 0, Math.PI * 2);
            ctx.fill();

            // Subtle core ring highlight
            ctx.strokeStyle = Qt.rgba(0.91, 0.97, 1.0, 0.55);
            ctx.lineWidth = Math.max(1.0, r * 0.02);
            ctx.beginPath();
            ctx.arc(cx, cy, r * 0.52, 0, Math.PI * 2);
            ctx.stroke();
        }
    }
}
