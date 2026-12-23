import QtQuick

// Real-time procedural 3D undulating wireframe energy sphere (NO static image/GIF/video).
// Renders layered latitude/longitude ribbons shifting cyan -> cobalt -> violet -> magenta
// with soft radial illumination, depth fade, crest highlights, orbiting dust particles,
// and live reactivity to assistant state and microphone/speech amplitude (0.0 .. 1.0).
Item {
    id: orb

    property string state: "idle"
    property real amplitude: 0.0
    property bool effectsEnabled: true
    property bool active: true
    property bool compact: false
    property real phase: 0.0

    readonly property color cLeft: Theme.stateColor(orb.state)
    readonly property color cRight: Theme.stateSecondaryColor(orb.state)
    readonly property bool isBusy: orb.state === "thinking" || orb.state === "transcribing" || orb.state === "speaking" || orb.state === "listening"

    implicitWidth: compact ? 84 : 280
    implicitHeight: compact ? 84 : 280

    // Seeded pseudo-random orbiting halo particles generated once
    readonly property var particles: {
        const list = [];
        const count = orb.compact ? 22 : 56;
        let seed = 1337;
        function rand() {
            seed = (seed * 16807) % 2147483647;
            return (seed - 1) / 2147483646;
        }
        for (let i = 0; i < count; i++) {
            list.push({
                theta: rand() * Math.PI * 2,
                phi: (rand() - 0.5) * Math.PI,
                dist: 1.04 + rand() * 0.28,
                size: 0.8 + rand() * (orb.compact ? 1.1 : 1.9),
                speed: 0.25 + rand() * 0.55,
                phase: rand() * Math.PI * 2
            });
        }
        return list;
    }

    Timer {
        // Low idle CPU (~15 fps idle, ~30 fps active). Pauses cleanly when hidden or FX off.
        interval: orb.isBusy ? 33 : 66
        running: orb.active && orb.effectsEnabled && orb.visible
        repeat: true
        onTriggered: {
            const speed = orb.state === "thinking" ? 0.055 :
                          orb.state === "transcribing" ? 0.072 :
                          orb.state === "speaking" ? 0.048 :
                          orb.state === "listening" ? 0.036 :
                          orb.state === "error" ? 0.042 : 0.018;
            orb.phase = (orb.phase + speed) % (Math.PI * 400);
            canvas.requestPaint();
        }
    }

    onStateChanged: canvas.requestPaint()
    onAmplitudeChanged: canvas.requestPaint()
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
            if (w <= 2 || h <= 2) return;
            const cx = w * 0.5;
            const cy = h * 0.5;
            const baseR = Math.min(w, h) * 0.35;
            ctx.reset();

            const t = orb.phase;
            const amp = Math.max(0.0, Math.min(1.0, orb.amplitude));
            const colA = orb.cLeft;
            const colB = orb.cRight;
            const colMid = Qt.rgba(
                (colA.r + colB.r) * 0.5,
                (colA.g + colB.g) * 0.5,
                (colA.b + colB.b) * 0.5,
                1.0
            );

            // Multi-layer organic radial glow matching reference energy sphere
            const auraR = baseR * (1.42 + amp * 0.14);
            const leftGlow = ctx.createRadialGradient(
                cx - baseR * 0.42, cy - baseR * 0.25, baseR * 0.05,
                cx - baseR * 0.18, cy - baseR * 0.10, auraR * 0.85
            );
            leftGlow.addColorStop(0.0, Qt.rgba(colA.r, colA.g, colA.b, 0.46 + amp * 0.18));
            leftGlow.addColorStop(0.45, Qt.rgba(colA.r, colA.g, colA.b, 0.16));
            leftGlow.addColorStop(1.0, "rgba(0,0,0,0)");
            ctx.fillStyle = leftGlow;
            ctx.beginPath();
            ctx.arc(cx, cy, auraR, 0, Math.PI * 2);
            ctx.fill();

            const rightGlow = ctx.createRadialGradient(
                cx + baseR * 0.42, cy + baseR * 0.32, baseR * 0.05,
                cx + baseR * 0.18, cy + baseR * 0.14, auraR * 0.88
            );
            rightGlow.addColorStop(0.0, Qt.rgba(colB.r, colB.g, colB.b, 0.44 + amp * 0.18));
            rightGlow.addColorStop(0.48, Qt.rgba(colB.r, colB.g, colB.b, 0.15));
            rightGlow.addColorStop(1.0, "rgba(0,0,0,0)");
            ctx.fillStyle = rightGlow;
            ctx.beginPath();
            ctx.arc(cx, cy, auraR, 0, Math.PI * 2);
            ctx.fill();

            // Subtle translucent sphere body for 3D glass depth
            const bodyGrad = ctx.createRadialGradient(
                cx - baseR * 0.28, cy - baseR * 0.28, baseR * 0.08,
                cx, cy, baseR * 1.08
            );
            bodyGrad.addColorStop(0.0, Qt.rgba(0.62, 0.90, 1.0, 0.16));
            bodyGrad.addColorStop(0.55, Qt.rgba(colMid.r, colMid.g, colMid.b, 0.10));
            bodyGrad.addColorStop(1.0, Qt.rgba(0.02, 0.04, 0.14, 0.28));
            ctx.fillStyle = bodyGrad;
            ctx.beginPath();
            ctx.arc(cx, cy, baseR * 1.02, 0, Math.PI * 2);
            ctx.fill();

            // State-reactive organic wave distortion parameters
            const waveStrength = (orb.state === "speaking" ? 0.17 :
                                  orb.state === "thinking" ? 0.15 :
                                  orb.state === "transcribing" ? 0.16 :
                                  orb.state === "listening" ? 0.13 :
                                  orb.state === "error" ? 0.14 : 0.11) + amp * 0.14;
            const rotY = t * 0.52;
            const rotX = 0.42 + Math.sin(t * 0.27) * 0.18;
            const cosY = Math.cos(rotY), sinY = Math.sin(rotY);
            const cosX = Math.cos(rotX), sinX = Math.sin(rotX);

            function displace(u, v) {
                // Smooth multi-harmonic standing/traveling waves -> organic energy ribbons
                const w1 = Math.sin(u * 4.0 + t * 1.5) * Math.cos(v * 3.0 - t * 0.9);
                const w2 = Math.sin(v * 5.0 + t * 1.2 + u * 2.0) * 0.55;
                const w3 = Math.cos(u * 6.0 - v * 4.0 + t * 1.8) * 0.32;
                return baseR * (1.0 + waveStrength * (w1 + w2 + w3) * 0.58);
            }

            function project(theta, phi) {
                const r = displace(theta, phi);
                const cp = Math.cos(phi);
                const x0 = r * cp * Math.cos(theta);
                const y0 = r * Math.sin(phi);
                const z0 = r * cp * Math.sin(theta);

                const x1 = x0 * cosY + z0 * sinY;
                const z1 = -x0 * sinY + z0 * cosY;
                const y2 = y0 * cosX - z1 * sinX;
                const z2 = y0 * sinX + z1 * cosX;

                const perspective = 3.2 * baseR / (3.2 * baseR - z2 * 0.65);
                return {
                    x: cx + x1 * perspective,
                    y: cy + y2 * perspective,
                    z: z2 / baseR,
                    nx: x1 / baseR,
                    ny: y2 / baseR
                };
            }

            function ribbonColor(nx, ny, depthAlpha) {
                // Diagonal blend across sphere: cyan/blue top-left -> violet center -> magenta bottom-right
                const mix = Math.max(0.0, Math.min(1.0, (nx * 0.45 + ny * 0.38) + 0.5));
                const r = colA.r + (colB.r - colA.r) * mix;
                const g = colA.g + (colB.g - colA.g) * mix;
                const b = colA.b + (colB.b - colA.b) * mix;
                // Lift rim crests slightly toward luminous ice-white
                const rim = Math.max(0.0, Math.min(0.45, (Math.sqrt(nx * nx + ny * ny) - 0.58) * 0.8));
                return Qt.rgba(
                    Math.min(1.0, r + rim),
                    Math.min(1.0, g + rim),
                    Math.min(1.0, b + rim),
                    depthAlpha
                );
            }

            const latLines = orb.compact ? 13 : 26;
            const lonSteps = orb.compact ? 40 : 80;
            const lonLines = orb.compact ? 13 : 26;
            const latSteps = orb.compact ? 28 : 52;

            ctx.lineCap = "round";
            ctx.lineWidth = orb.compact ? 0.72 : 1.05;

            // Latitude flowing energy ribbons
            for (let i = 1; i < latLines; i++) {
                const phi = -Math.PI * 0.47 + (i / latLines) * Math.PI * 0.94;
                let prev = null;
                for (let j = 0; j <= lonSteps; j++) {
                    const theta = (j / lonSteps) * Math.PI * 2;
                    const p = project(theta, phi);
                    if (prev !== null) {
                        const avgZ = (p.z + prev.z) * 0.5;
                        const alpha = Math.max(0.06, Math.min(0.92, 0.24 + (avgZ + 1.0) * 0.34));
                        ctx.strokeStyle = ribbonColor((p.nx + prev.nx) * 0.5, (p.ny + prev.ny) * 0.5, alpha);
                        ctx.beginPath();
                        ctx.moveTo(prev.x, prev.y);
                        ctx.lineTo(p.x, p.y);
                        ctx.stroke();
                    }
                    prev = p;
                }
            }

            // Longitude flowing energy ribbons
            ctx.lineWidth = orb.compact ? 0.6 : 0.8;
            for (let j = 0; j < lonLines; j++) {
                const theta = (j / lonLines) * Math.PI * 2;
                let prev = null;
                for (let i = 0; i <= latSteps; i++) {
                    const phi = -Math.PI * 0.47 + (i / latSteps) * Math.PI * 0.94;
                    const p = project(theta, phi);
                    if (prev !== null) {
                        const avgZ = (p.z + prev.z) * 0.5;
                        const alpha = Math.max(0.04, Math.min(0.76, 0.16 + (avgZ + 1.0) * 0.27));
                        ctx.strokeStyle = ribbonColor((p.nx + prev.nx) * 0.5, (p.ny + prev.ny) * 0.5, alpha);
                        ctx.beginPath();
                        ctx.moveTo(prev.x, prev.y);
                        ctx.lineTo(p.x, p.y);
                        ctx.stroke();
                    }
                    prev = p;
                }
            }

            // Luminous surface node sparkles along key crests
            if (!orb.compact) {
                for (let i = 2; i < latLines; i += 3) {
                    const phi = -Math.PI * 0.47 + (i / latLines) * Math.PI * 0.94;
                    for (let j = 0; j < lonSteps; j += 6) {
                        const theta = (j / lonSteps) * Math.PI * 2 + t * 0.08;
                        const p = project(theta, phi);
                        if (p.z > -0.15) {
                            const alpha = Math.min(0.95, 0.30 + p.z * 0.65);
                            ctx.fillStyle = Qt.rgba(0.94, 0.98, 1.0, alpha);
                            ctx.beginPath();
                            ctx.arc(p.x, p.y, 1.2 + p.z * 0.7, 0, Math.PI * 2);
                            ctx.fill();
                        }
                    }
                }
            }

            // Luminous inner silk rim highlight matching orb-reference.jpg
            const rim = ctx.createRadialGradient(
                cx, cy, baseR * 0.72,
                cx, cy, baseR * 1.12
            );
            rim.addColorStop(0.0, "rgba(0,0,0,0)");
            rim.addColorStop(0.55, Qt.rgba(colMid.r, colMid.g, colMid.b, 0.14 + amp * 0.10));
            rim.addColorStop(1.0, "rgba(0,0,0,0)");
            ctx.fillStyle = rim;
            ctx.beginPath();
            ctx.arc(cx, cy, baseR * 1.14, 0, Math.PI * 2);
            ctx.fill();

            // Orbiting ambient particles around the sphere (like orb-reference.jpg)
            const pts = orb.particles;
            for (let k = 0; k < pts.length; k++) {
                const pt = pts[k];
                const ang = pt.theta + t * pt.speed * 0.22;
                const d = baseR * pt.dist * (1.0 + Math.sin(t + pt.phase) * 0.03 + amp * 0.06);
                const px = cx + d * Math.cos(pt.phi) * Math.cos(ang);
                const py = cy + d * Math.sin(pt.phi) * 0.92;
                const twinkle = 0.32 + 0.58 * (0.5 + 0.5 * Math.sin(t * 1.9 + pt.phase));
                const mix = Math.max(0.0, Math.min(1.0, ((px - cx) / (baseR * 1.3) + (py - cy) / (baseR * 1.6)) * 0.5 + 0.5));
                ctx.fillStyle = Qt.rgba(
                    colA.r + (colB.r - colA.r) * mix,
                    colA.g + (colB.g - colA.g) * mix,
                    colA.b + (colB.b - colA.b) * mix,
                    twinkle
                );
                ctx.beginPath();
                ctx.arc(px, py, pt.size, 0, Math.PI * 2);
                ctx.fill();
            }
        }
    }
}
