import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Wayland

ShellRoot {
    id: root

    property bool hudVisible: Quickshell.env("JARVIS_HUD_START_OPEN") === "1"
    property bool orbVisible: true
    property bool effectsEnabled: true
    property bool leftPanelVisible: true
    property bool rightPanelVisible: true
    property int orbSize: 92
    property int orbRightMargin: 32
    property int orbBottomMargin: 32
    property string rightTab: Quickshell.env("JARVIS_HUD_RIGHT_TAB") || "memory"
    property real wavePhase: 0.0

    JarvisClient {
        id: client
        onHudVisibilityRequested: vis => {
            root.hudVisible = vis;
        }
    }

    // Smooth ambient phase for bottom dock energy waveform ribbon
    Timer {
        interval: 40
        running: root.hudVisible && root.effectsEnabled
        repeat: true
        onTriggered: {
            root.wavePhase = (root.wavePhase + 0.09) % (Math.PI * 200);
            waveCanvas.requestPaint();
        }
    }

    // --- Compact Floating Living Energy-Sphere Orb (transparent, draggable, always-on-top) ---
    PanelWindow {
        id: orbWin
        visible: root.orbVisible && !root.hudVisible
        color: "transparent"
        implicitWidth: root.orbSize + 36
        implicitHeight: root.orbSize + 36

        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.namespace: "jarvis-orb"
        WlrLayershell.keyboardFocus: WlrKeyboardFocus.None
        WlrLayershell.exclusionMode: ExclusionMode.Ignore

        anchors {
            right: true
            bottom: true
        }
        margins {
            right: Math.max(4, root.orbRightMargin)
            bottom: Math.max(4, root.orbBottomMargin)
        }

        Item {
            anchors.fill: parent

            JarvisOrb {
                anchors.centerIn: parent
                width: root.orbSize + 24
                height: root.orbSize + 24
                state: client.assistantState
                amplitude: client.amplitude
                effectsEnabled: root.effectsEnabled
                active: orbWin.visible
                compact: true
            }

            // Tiny mic-active indicator dot
            Rectangle {
                visible: client.micEnabled
                anchors.left: parent.left
                anchors.bottom: parent.bottom
                anchors.margins: 10
                width: 10
                height: 10
                radius: 5
                color: Theme.ok
                border.color: "#030612"
                border.width: 1.5
            }

            // Pending approval count badge
            Rectangle {
                visible: client.pendingApprovals.length > 0
                anchors.top: parent.top
                anchors.right: parent.right
                anchors.margins: 8
                width: 22
                height: 22
                radius: 11
                color: Theme.danger
                border.color: "#FFFFFF"
                border.width: 1
                Text {
                    anchors.centerIn: parent
                    text: String(client.pendingApprovals.length)
                    color: "#FFFFFF"
                    font.family: Theme.fontMono
                    font.pixelSize: 10
                    font.bold: true
                }
            }

            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.LeftButton | Qt.RightButton
                cursorShape: Qt.PointingHandCursor
                property real startX: 0
                property real startY: 0
                property bool dragged: false

                onPressed: mouse => {
                    startX = mouse.x;
                    startY = mouse.y;
                    dragged = false;
                }
                onPositionChanged: mouse => {
                    if (pressed) {
                        const dx = mouse.x - startX;
                        const dy = mouse.y - startY;
                        if (Math.abs(dx) > 3 || Math.abs(dy) > 3) {
                            dragged = true;
                            root.orbRightMargin = Math.max(4, root.orbRightMargin - dx);
                            root.orbBottomMargin = Math.max(4, root.orbBottomMargin - dy);
                        }
                    }
                }
                onClicked: mouse => {
                    if (dragged) return;
                    if (mouse.button === Qt.RightButton) {
                        root.effectsEnabled = !root.effectsEnabled;
                    } else {
                        root.hudVisible = !root.hudVisible;
                    }
                }
            }
        }
    }

    // --- Full-Screen Frosted Holographic J.A.R.V.I.S. HUD ---
    PanelWindow {
        id: hudWin
        visible: root.hudVisible
        color: "transparent"

        WlrLayershell.layer: WlrLayer.Overlay
        WlrLayershell.namespace: "jarvis-hud"
        WlrLayershell.keyboardFocus: WlrKeyboardFocus.OnDemand
        WlrLayershell.exclusionMode: ExclusionMode.Ignore

        anchors {
            top: true
            bottom: true
            left: true
            right: true
        }

        // Cosmic deep-navy backdrop gradient matching reference images
        Rectangle {
            anchors.fill: parent
            gradient: Gradient {
                GradientStop { position: 0.0; color: "#EC071026" }
                GradientStop { position: 0.52; color: "#E8050B1D" }
                GradientStop { position: 1.0; color: "#F2030510" }
            }
        }

        // Ambient cyan/violet radial light pools & subtle starfield dust
        Canvas {
            anchors.fill: parent
            visible: root.effectsEnabled
            onPaint: {
                const ctx = getContext("2d");
                ctx.reset();
                const cx = width * 0.5;
                const cy = height * 0.44;
                const r = Math.min(width, height) * 0.62;

                const g1 = ctx.createRadialGradient(cx - width * 0.14, cy - height * 0.08, 20, cx - width * 0.1, cy, r);
                g1.addColorStop(0.0, "rgba(38, 230, 255, 0.16)");
                g1.addColorStop(0.5, "rgba(59, 130, 255, 0.06)");
                g1.addColorStop(1.0, "rgba(0,0,0,0)");
                ctx.fillStyle = g1;
                ctx.fillRect(0, 0, width, height);

                const g2 = ctx.createRadialGradient(cx + width * 0.18, cy + height * 0.10, 20, cx + width * 0.12, cy + height * 0.05, r * 0.9);
                g2.addColorStop(0.0, "rgba(236, 72, 255, 0.14)");
                g2.addColorStop(0.55, "rgba(108, 92, 231, 0.05)");
                g2.addColorStop(1.0, "rgba(0,0,0,0)");
                ctx.fillStyle = g2;
                ctx.fillRect(0, 0, width, height);

                // Subtle static starfield dust (low cost, painted once)
                let seed = 4201;
                function rand() { seed = (seed * 16807) % 2147483647; return (seed - 1) / 2147483646; }
                for (let i = 0; i < 95; i++) {
                    const x = rand() * width;
                    const y = rand() * height;
                    const sz = 0.7 + rand() * 1.4;
                    const a = 0.14 + rand() * 0.42;
                    ctx.fillStyle = i % 3 === 0
                        ? "rgba(168, 238, 255, " + a + ")"
                        : (i % 3 === 1 ? "rgba(220, 180, 255, " + a + ")" : "rgba(255, 255, 255, " + a + ")");
                    ctx.beginPath();
                    ctx.arc(x, y, sz, 0, Math.PI * 2);
                    ctx.fill();
                }
            }
        }

        Item {
            anchors.fill: parent
            focus: hudWin.visible
            Keys.onEscapePressed: root.hudVisible = false

            // Compact notification toast banner (non-intrusive; dismissible on click)
            Rectangle {
                visible: !!client.lastNotification && !!client.lastNotification.title
                anchors.top: parent.top
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.topMargin: 94
                z: 20
                radius: 12
                implicitWidth: Math.min(540, toastRow.implicitWidth + 28)
                height: 38
                color: Theme.glassSurfaceStrong
                border.color: (client.lastNotification && client.lastNotification.severity === "critical")
                    ? Theme.danger
                    : ((client.lastNotification && client.lastNotification.severity === "warning") ? Theme.warn : Theme.cyan)
                RowLayout {
                    id: toastRow
                    anchors.centerIn: parent
                    spacing: 10
                    Text {
                        text: client.lastNotification ? String(client.lastNotification.severity || "info").toUpperCase() : ""
                        color: (client.lastNotification && client.lastNotification.severity === "critical")
                            ? Theme.danger
                            : ((client.lastNotification && client.lastNotification.severity === "warning") ? Theme.warn : Theme.cyan)
                        font.family: Theme.fontMono
                        font.pixelSize: 9
                        font.bold: true
                    }
                    Text {
                        text: client.lastNotification ? String(client.lastNotification.title || "") : ""
                        color: Theme.textPrimary
                        font.family: Theme.fontSans
                        font.pixelSize: 11
                        elide: Text.ElideRight
                        Layout.maximumWidth: 380
                    }
                    Text {
                        text: "×"
                        color: Theme.textMuted
                        font.family: Theme.fontMono
                        font.pixelSize: 13
                    }
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: client.lastNotification = null
                }
            }

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 28
                spacing: 18

                // --- FLOATING TOP GLASS PILL BAR ---
                Rectangle {
                    Layout.fillWidth: true
                    Layout.maximumWidth: 1600
                    Layout.alignment: Qt.AlignHCenter
                    height: 54
                    radius: 27
                    color: Theme.glassSurfaceStrong
                    border.width: 1
                    border.color: Theme.borderCyan

                    // Subtle top-edge luminous gradient sheen
                    Rectangle {
                        anchors.top: parent.top
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.leftMargin: 28
                        anchors.rightMargin: 28
                        height: 1
                        gradient: Gradient {
                            orientation: Gradient.Horizontal
                            GradientStop { position: 0.0; color: "#0026E6FF" }
                            GradientStop { position: 0.3; color: "#BB26E6FF" }
                            GradientStop { position: 0.7; color: "#AAEC48FF" }
                            GradientStop { position: 1.0; color: "#00EC48FF" }
                        }
                    }

                    RowLayout {
                        anchors.fill: parent
                        anchors.leftMargin: 22
                        anchors.rightMargin: 16
                        spacing: 12

                        // Mini arc mark
                        Rectangle {
                            width: 12
                            height: 12
                            radius: 6
                            color: Theme.stateColor(client.assistantState)
                        }
                        Text {
                            text: "J.A.R.V.I.S."
                            color: Theme.textPrimary
                            font.family: Theme.fontMono
                            font.pixelSize: 17
                            font.bold: true
                            font.letterSpacing: 4
                        }
                        Rectangle {
                            radius: 10
                            height: 24
                            implicitWidth: connTxt.implicitWidth + 16
                            color: client.connected ? "#222CF5C5" : "#26FF5C77"
                            border.color: client.connected ? Theme.ok : Theme.danger
                            Text {
                                id: connTxt
                                anchors.centerIn: parent
                                text: client.connected ? "ONLINE" : "OFFLINE"
                                color: client.connected ? Theme.ok : Theme.danger
                                font.family: Theme.fontMono
                                font.pixelSize: 10
                                font.bold: true
                            }
                        }
                        Rectangle {
                            radius: 10
                            height: 24
                            implicitWidth: provTxt.implicitWidth + 16
                            color: "#1F3B82FF"
                            border.color: Theme.borderSubtle
                            Text {
                                id: provTxt
                                anchors.centerIn: parent
                                text: client.providerName.toUpperCase() + (client.modelName ? "  ·  " + client.modelName : "")
                                color: Theme.iceBlue
                                font.family: Theme.fontMono
                                font.pixelSize: 10
                            }
                        }
                        Rectangle {
                            radius: 10
                            height: 24
                            implicitWidth: micPillTxt.implicitWidth + 16
                            color: client.micEnabled ? "#262CF5C5" : "#18FFFFFF"
                            border.color: client.micEnabled ? Theme.ok : Theme.borderSubtle
                            Text {
                                id: micPillTxt
                                anchors.centerIn: parent
                                text: client.micEnabled ? (client.wakeActive ? "MIC LIVE · WAKE" : "MIC LIVE") : "MIC OFF"
                                color: client.micEnabled ? Theme.ok : Theme.textSecondary
                                font.family: Theme.fontMono
                                font.pixelSize: 10
                                font.bold: client.micEnabled
                            }
                        }
                        Rectangle {
                            radius: 10
                            height: 24
                            implicitWidth: visPillTxt.implicitWidth + 14
                            color: client.visionMode === "cloud+local" ? "#26FFD75A" : "#163B82FF"
                            border.color: client.visionMode === "cloud+local" ? Theme.warn : Theme.borderSubtle
                            Text {
                                id: visPillTxt
                                anchors.centerIn: parent
                                text: client.visionMode === "cloud+local" ? "VISION: CLOUD" : "VISION: LOCAL"
                                color: client.visionMode === "cloud+local" ? Theme.warn : Theme.iceBlue
                                font.family: Theme.fontMono
                                font.pixelSize: 9
                            }
                        }
                        Rectangle {
                            visible: client.conversationActive
                            radius: 10
                            height: 24
                            implicitWidth: actConvoTxt.implicitWidth + 14
                            color: "#2626E6FF"
                            border.color: Theme.cyan
                            Text {
                                id: actConvoTxt
                                anchors.centerIn: parent
                                text: Theme.stateLabel(client.assistantState)
                                color: Theme.cyan
                                font.family: Theme.fontMono
                                font.pixelSize: 9
                                font.bold: true
                            }
                        }

                        Item { Layout.fillWidth: true }

                        // Collapse/expand panel pills
                        Repeater {
                            model: [
                                { label: "STATUS", active: root.leftPanelVisible, key: "left" },
                                { label: "DATA", active: root.rightPanelVisible, key: "right" },
                                { label: root.effectsEnabled ? "FX ON" : "FX OFF", active: root.effectsEnabled, key: "fx" },
                                { label: root.orbVisible ? "ORB" : "NO ORB", active: root.orbVisible, key: "orb" }
                            ]
                            delegate: Rectangle {
                                required property var modelData
                                height: 30
                                radius: 15
                                implicitWidth: pillLbl.implicitWidth + 20
                                color: modelData.active ? "#2B26E6FF" : "#12FFFFFF"
                                border.color: modelData.active ? Theme.borderCyan : Theme.borderSubtle
                                Text {
                                    id: pillLbl
                                    anchors.centerIn: parent
                                    text: modelData.label
                                    color: modelData.active ? Theme.iceBlue : Theme.textSecondary
                                    font.family: Theme.fontMono
                                    font.pixelSize: 10
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        if (modelData.key === "left") root.leftPanelVisible = !root.leftPanelVisible;
                                        else if (modelData.key === "right") root.rightPanelVisible = !root.rightPanelVisible;
                                        else if (modelData.key === "fx") root.effectsEnabled = !root.effectsEnabled;
                                        else if (modelData.key === "orb") root.orbVisible = !root.orbVisible;
                                    }
                                }
                            }
                        }

                        Rectangle {
                            height: 30
                            width: 72
                            radius: 15
                            color: closeArea.containsMouse ? "#44FF5C77" : "#22FF5C77"
                            border.color: Theme.danger
                            Text {
                                anchors.centerIn: parent
                                text: "CLOSE"
                                color: Theme.danger
                                font.family: Theme.fontMono
                                font.pixelSize: 10
                                font.bold: true
                            }
                            MouseArea {
                                id: closeArea
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: root.hudVisible = false
                            }
                        }
                    }
                }

                // --- MAIN 3-ZONE FROSTED GLASS WORKSPACE ---
                RowLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.maximumWidth: 1600
                    Layout.alignment: Qt.AlignHCenter
                    spacing: 18

                    // LEFT FLOATING PANEL (collapsible): Status, Voice/Mic Control, Recent Activity
                    Rectangle {
                        visible: root.leftPanelVisible
                        Layout.preferredWidth: Math.max(250, Math.min(310, hudWin.width * 0.20))
                        Layout.fillHeight: true
                        radius: 20
                        color: Theme.glassSurface
                        border.width: 1
                        border.color: Theme.borderCyan

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 18
                            spacing: 12

                            Text {
                                text: "SYSTEM & VOICE"
                                color: Theme.iceBlue
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                font.bold: true
                                font.letterSpacing: 2
                            }
                            Rectangle {
                                Layout.fillWidth: true
                                radius: 12
                                color: Theme.glassCard
                                border.color: Theme.borderSubtle
                                implicitHeight: stCol.implicitHeight + 18
                                ColumnLayout {
                                    id: stCol
                                    anchors.fill: parent
                                    anchors.margins: 9
                                    spacing: 5
                                    Text {
                                        text: "State   ·  " + Theme.stateLabel(client.assistantState)
                                        color: Theme.stateColor(client.assistantState)
                                        font.family: Theme.fontMono
                                        font.pixelSize: 12
                                        font.bold: true
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: "Brain   ·  " + client.providerName
                                        color: Theme.textPrimary
                                        font.family: Theme.fontMono
                                        font.pixelSize: 11
                                    }
                                    Text {
                                        text: "Tools   ·  " + client.toolsCount + " active"
                                        color: Theme.textSecondary
                                        font.family: Theme.fontMono
                                        font.pixelSize: 11
                                    }
                                    Text {
                                        text: "Voice   ·  " + Theme.stateLabel(client.voiceState)
                                        color: Theme.stateColor(client.voiceState)
                                        font.family: Theme.fontMono
                                        font.pixelSize: 11
                                    }
                                }
                            }

                            // Prominent Mic Enable / Disable control
                            Rectangle {
                                Layout.fillWidth: true
                                height: 38
                                radius: 12
                                color: client.micEnabled ? "#2E2CF5C5" : "#1CFFFFFF"
                                border.color: client.micEnabled ? Theme.ok : Theme.borderSubtle
                                Text {
                                    anchors.centerIn: parent
                                    text: client.micEnabled ? "DISABLE MICROPHONE" : "ENABLE MICROPHONE"
                                    color: client.micEnabled ? Theme.ok : Theme.textPrimary
                                    font.family: Theme.fontMono
                                    font.pixelSize: 11
                                    font.bold: true
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: client.send(client.micEnabled ? "voice_stop" : "voice_start", {})
                                }
                            }

                            Repeater {
                                model: client.voiceNotes
                                delegate: Text {
                                    required property string modelData
                                    Layout.fillWidth: true
                                    text: "• " + modelData
                                    color: Theme.textMuted
                                    font.family: Theme.fontSans
                                    font.pixelSize: 11
                                    wrapMode: Text.Wrap
                                }
                            }

                            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.borderSubtle }

                            Text {
                                text: "RECENT ACTIVITY"
                                color: Theme.iceBlue
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                font.bold: true
                                font.letterSpacing: 2
                            }
                            Text {
                                visible: client.recentActivity.length === 0
                                text: "Waiting for commands..."
                                color: Theme.textMuted
                                font.family: Theme.fontSans
                                font.pixelSize: 12
                            }
                            ListView {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true
                                spacing: 6
                                model: client.recentActivity
                                delegate: Rectangle {
                                    required property var modelData
                                    width: ListView.view.width
                                    radius: 8
                                    color: "#330B1B3A"
                                    implicitHeight: actTxt.implicitHeight + 10
                                    Text {
                                        id: actTxt
                                        anchors.fill: parent
                                        anchors.margins: 5
                                        text: modelData.label || ""
                                        color: modelData.kind === "warn" ? Theme.warn :
                                               modelData.kind === "error" ? Theme.danger :
                                               modelData.kind === "ok" ? Theme.ok : Theme.textSecondary
                                        font.family: Theme.fontMono
                                        font.pixelSize: 10
                                        wrapMode: Text.Wrap
                                    }
                                }
                            }
                        }
                    }

                    // CENTER HERO: Huge Living Energy-Sphere Orb + Transcription + Conversation
                    Item {
                        Layout.fillWidth: true
                        Layout.fillHeight: true

                        ColumnLayout {
                            anchors.fill: parent
                            spacing: 10

                            // Dominant Hero Energy Sphere
                            JarvisOrb {
                                Layout.alignment: Qt.AlignHCenter
                                Layout.preferredWidth: Math.min(470, Math.max(290, hudWin.height * 0.48))
                                Layout.preferredHeight: Layout.preferredWidth
                                state: client.assistantState
                                amplitude: client.amplitude
                                effectsEnabled: root.effectsEnabled
                                active: hudWin.visible
                                compact: false
                            }

                            Rectangle {
                                Layout.alignment: Qt.AlignHCenter
                                radius: 14
                                height: 28
                                implicitWidth: heroStateTxt.implicitWidth + 28
                                color: Theme.glassSurface
                                border.color: Theme.stateColor(client.assistantState)
                                Text {
                                    id: heroStateTxt
                                    anchors.centerIn: parent
                                    text: Theme.stateLabel(client.assistantState) + (client.stateDetail ? "  ·  " + client.stateDetail : "")
                                    color: Theme.stateColor(client.assistantState)
                                    font.family: Theme.fontMono
                                    font.pixelSize: 11
                                    font.bold: true
                                    font.letterSpacing: 2
                                }
                            }

                            Rectangle {
                                visible: client.lastTranscript.length > 0
                                Layout.fillWidth: true
                                Layout.maximumWidth: 720
                                Layout.alignment: Qt.AlignHCenter
                                radius: 12
                                color: "#282CF5C5"
                                border.color: "#552CF5C5"
                                implicitHeight: trTxt.implicitHeight + 14
                                Text {
                                    id: trTxt
                                    anchors.fill: parent
                                    anchors.margins: 7
                                    horizontalAlignment: Text.AlignHCenter
                                    text: "“" + client.lastTranscript + "”"
                                    color: Theme.ok
                                    font.family: Theme.fontSans
                                    font.pixelSize: 13
                                    wrapMode: Text.Wrap
                                }
                            }

                            Text {
                                visible: client.lastError.length > 0
                                Layout.fillWidth: true
                                horizontalAlignment: Text.AlignHCenter
                                text: client.lastError
                                color: Theme.danger
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                wrapMode: Text.Wrap
                            }

                            // Floating conversation glass card
                            Rectangle {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                radius: 18
                                color: "#4A0A1632"
                                border.color: Theme.borderSubtle

                                Text {
                                    visible: client.conversation.length === 0
                                    anchors.centerIn: parent
                                    horizontalAlignment: Text.AlignHCenter
                                    text: "Say \"Hey JARVIS\" or type a command below."
                                    color: Theme.textSecondary
                                    font.family: Theme.fontSans
                                    font.pixelSize: 14
                                }

                                ListView {
                                    anchors.fill: parent
                                    anchors.margins: 14
                                    clip: true
                                    spacing: 10
                                    model: client.conversation
                                    onCountChanged: positionViewAtEnd()
                                    delegate: Rectangle {
                                        required property var modelData
                                        width: ListView.view.width
                                        radius: 12
                                        color: modelData.role === "user" ? "#403B82FF" : "#55142856"
                                        border.color: modelData.role === "user" ? "#663B82FF" : Theme.borderSubtle
                                        implicitHeight: msgCol.implicitHeight + 18

                                        ColumnLayout {
                                            id: msgCol
                                            anchors.fill: parent
                                            anchors.margins: 9
                                            spacing: 3
                                            Text {
                                                text: (modelData.role === "user" ? "YOU" : "J.A.R.V.I.S.") +
                                                      (modelData.provider ? "  ·  " + modelData.provider : "")
                                                color: modelData.role === "user" ? Theme.iceBlue : Theme.cyan
                                                font.family: Theme.fontMono
                                                font.pixelSize: 10
                                                font.bold: true
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: modelData.text || ""
                                                color: Theme.textPrimary
                                                font.family: Theme.fontSans
                                                font.pixelSize: 13
                                                wrapMode: Text.Wrap
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // RIGHT FLOATING PANEL (collapsible): Approvals, Memory, Audit
                    Rectangle {
                        visible: root.rightPanelVisible
                        Layout.preferredWidth: Math.max(300, Math.min(370, hudWin.width * 0.25))
                        Layout.fillHeight: true
                        radius: 20
                        color: Theme.glassSurface
                        border.width: 1
                        border.color: Theme.borderViolet

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 16
                            spacing: 12

                            Repeater {
                                model: client.pendingApprovals
                                delegate: ApprovalCard {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    approval: modelData
                                    onDecided: (reqId, ok) => client.respondApproval(reqId, ok)
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Rectangle {
                                    Layout.fillWidth: true
                                    height: 32
                                    radius: 10
                                    color: root.rightTab === "memory" ? "#3326E6FF" : "#14FFFFFF"
                                    border.color: root.rightTab === "memory" ? Theme.cyan : Theme.borderSubtle
                                    Text {
                                        anchors.centerIn: parent
                                        text: "MEMORY (" + client.memories.length + ")"
                                        color: root.rightTab === "memory" ? Theme.iceBlue : Theme.textSecondary
                                        font.family: Theme.fontMono
                                        font.pixelSize: 10
                                        font.bold: root.rightTab === "memory"
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.rightTab = "memory"
                                    }
                                }
                                Rectangle {
                                    Layout.fillWidth: true
                                    height: 32
                                    radius: 10
                                    color: root.rightTab === "audit" ? "#33B24DFF" : "#14FFFFFF"
                                    border.color: root.rightTab === "audit" ? Theme.violet : Theme.borderSubtle
                                    Text {
                                        anchors.centerIn: parent
                                        text: "AUDIT (" + client.auditEvents.length + ")"
                                        color: root.rightTab === "audit" ? Theme.textPrimary : Theme.textSecondary
                                        font.family: Theme.fontMono
                                        font.pixelSize: 10
                                        font.bold: root.rightTab === "audit"
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            root.rightTab = "audit";
                                            client.refreshAudit("");
                                        }
                                    }
                                }
                                Rectangle {
                                    Layout.fillWidth: true
                                    height: 32
                                    radius: 10
                                    color: root.rightTab === "tasks" ? "#332CF5C5" : "#14FFFFFF"
                                    border.color: root.rightTab === "tasks" ? Theme.ok : Theme.borderSubtle
                                    Text {
                                        anchors.centerIn: parent
                                        text: "TASKS (" + client.tasks.length + ")"
                                        color: root.rightTab === "tasks" ? Theme.ok : Theme.textSecondary
                                        font.family: Theme.fontMono
                                        font.pixelSize: 10
                                        font.bold: true
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            root.rightTab = "tasks";
                                            client.refreshTasks();
                                        }
                                    }
                                }
                                Rectangle {
                                    Layout.fillWidth: true
                                    height: 32
                                    radius: 10
                                    color: root.rightTab === "monitors" ? "#3326E6FF" : "#14FFFFFF"
                                    border.color: root.rightTab === "monitors" ? Theme.cyan : Theme.borderSubtle
                                    Text {
                                        anchors.centerIn: parent
                                        text: "MON (" + client.monitors.length + ")"
                                        color: root.rightTab === "monitors" ? Theme.iceBlue : Theme.textSecondary
                                        font.family: Theme.fontMono
                                        font.pixelSize: 10
                                        font.bold: true
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: {
                                            root.rightTab = "monitors";
                                            client.refreshMonitors();
                                        }
                                    }
                                }
                            }

                            MemoryPanel {
                                visible: root.rightTab === "memory"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                client: client
                            }

                            AuditPanel {
                                visible: root.rightTab === "audit"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                client: client
                            }

                            TasksPanel {
                                visible: root.rightTab === "tasks"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                client: client
                            }

                            MonitorsPanel {
                                visible: root.rightTab === "monitors"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                client: client
                            }
                        }
                    }
                }

                // --- FLOATING BOTTOM GLASS COMMAND DOCK WITH ENERGY WAVEFORM ---
                Rectangle {
                    Layout.fillWidth: true
                    Layout.maximumWidth: 1200
                    Layout.alignment: Qt.AlignHCenter
                    height: 88
                    radius: 22
                    color: Theme.glassSurfaceStrong
                    border.width: 1
                    border.color: Theme.borderCyan
                    clip: true

                    // Flowing cyan -> cobalt -> violet waveform ribbon (inspired by hud-reference.jpeg)
                    Canvas {
                        id: waveCanvas
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.bottom: parent.bottom
                        height: 36
                        visible: root.effectsEnabled
                        opacity: 0.92
                        onPaint: {
                            const ctx = getContext("2d");
                            ctx.reset();
                            const grad = ctx.createLinearGradient(0, 0, width, 0);
                            grad.addColorStop(0.0, "rgba(38, 230, 255, 0.10)");
                            grad.addColorStop(0.28, "rgba(38, 230, 255, 0.95)");
                            grad.addColorStop(0.55, "rgba(59, 130, 255, 0.90)");
                            grad.addColorStop(0.75, "rgba(178, 77, 255, 0.95)");
                            grad.addColorStop(1.0, "rgba(236, 72, 255, 0.10)");
                            ctx.strokeStyle = grad;
                            const ampPx = 5.0 + client.amplitude * 11.0;

                            for (let l = 0; l < 3; l++) {
                                ctx.lineWidth = l === 0 ? 2.2 : 1.0;
                                ctx.beginPath();
                                for (let x = 0; x <= width; x += 6) {
                                    const y = height * 0.56 + Math.sin(x * 0.011 + root.wavePhase + l * 1.35) * ampPx
                                              * Math.sin((x / width) * Math.PI);
                                    if (x === 0) ctx.moveTo(x, y);
                                    else ctx.lineTo(x, y);
                                }
                                ctx.stroke();
                            }
                        }
                    }

                    RowLayout {
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 12
                        height: 44
                        spacing: 10

                        Rectangle {
                            width: 82
                            height: 40
                            radius: 12
                            color: client.micEnabled ? "#332CF5C5" : "#222CF5C5"
                            border.color: Theme.ok
                            Text {
                                anchors.centerIn: parent
                                text: "MIC / PTT"
                                color: Theme.ok
                                font.family: Theme.fontMono
                                font.pixelSize: 10
                                font.bold: true
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: client.send("voice_ptt", {})
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            height: 40
                            radius: 12
                            color: Theme.glassInput
                            border.color: Theme.borderCyan
                            TextInput {
                                id: commandInput
                                anchors.fill: parent
                                anchors.leftMargin: 14
                                anchors.rightMargin: 14
                                verticalAlignment: TextInput.AlignVCenter
                                color: Theme.textPrimary
                                font.family: Theme.fontSans
                                font.pixelSize: 14
                                clip: true
                                Text {
                                    anchors.verticalCenter: parent.verticalCenter
                                    text: "Ask J.A.R.V.I.S. anything or issue a command... (Esc closes HUD)"
                                    color: Theme.textMuted
                                    font.pixelSize: 13
                                    visible: !commandInput.text && !commandInput.activeFocus
                                }
                                onAccepted: {
                                    if (text.trim().length > 0) {
                                        client.sendMessage(text);
                                        text = "";
                                    }
                                }
                            }
                        }

                        Rectangle {
                            width: 78
                            height: 40
                            radius: 12
                            color: sendBtn.containsMouse ? "#4D26E6FF" : "#2E26E6FF"
                            border.color: Theme.cyan
                            Text {
                                anchors.centerIn: parent
                                text: "SEND"
                                color: Theme.iceBlue
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                font.bold: true
                            }
                            MouseArea {
                                id: sendBtn
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (commandInput.text.trim().length > 0) {
                                        client.sendMessage(commandInput.text);
                                        commandInput.text = "";
                                    }
                                }
                            }
                        }

                        Rectangle {
                            width: 84
                            height: 40
                            radius: 12
                            color: "#22FFD75A"
                            border.color: Theme.warn
                            Text {
                                anchors.centerIn: parent
                                text: "STOP TTS"
                                color: Theme.warn
                                font.family: Theme.fontMono
                                font.pixelSize: 10
                                font.bold: true
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: client.send("voice_stop_speaking", {})
                            }
                        }

                        Rectangle {
                            width: 92
                            height: 40
                            radius: 12
                            color: "#26FF5C77"
                            border.color: Theme.danger
                            Text {
                                anchors.centerIn: parent
                                text: "INTERRUPT"
                                color: Theme.danger
                                font.family: Theme.fontMono
                                font.pixelSize: 10
                                font.bold: true
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: client.send("interrupt", {})
                            }
                        }
                    }
                }
            }
        }
    }
}
