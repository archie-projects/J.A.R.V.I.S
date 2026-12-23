import QtQuick
import QtQuick.Layouts
import Quickshell
import Quickshell.Wayland

ShellRoot {
    id: root

    property bool hudVisible: false
    property bool orbVisible: true
    property bool effectsEnabled: true
    property int orbSize: 78
    property int orbRightMargin: 28
    property int orbBottomMargin: 28
    property string rightTab: "memory" // "memory" or "audit"

    JarvisClient {
        id: client
        onHudVisibilityRequested: vis => {
            root.hudVisible = vis;
        }
    }

    // --- Persistent Floating Assistant Orb (frameless, transparent, always-on-top) ---
    PanelWindow {
        id: orbWin
        visible: root.orbVisible && !root.hudVisible
        color: "transparent"
        implicitWidth: root.orbSize + 20
        implicitHeight: root.orbSize + 20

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
                width: root.orbSize
                height: root.orbSize
                state: client.assistantState
                effectsEnabled: root.effectsEnabled
                active: orbWin.visible
            }

            // Tiny pending-approval badge
            Rectangle {
                visible: client.pendingApprovals.length > 0
                anchors.top: parent.top
                anchors.right: parent.right
                width: 20
                height: 20
                radius: 10
                color: Theme.danger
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

    // --- Full-Screen Futuristic J.A.R.V.I.S. HUD ---
    PanelWindow {
        id: hudWin
        visible: root.hudVisible
        color: Theme.bgBackdrop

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

        Item {
            anchors.fill: parent
            focus: hudWin.visible
            Keys.onEscapePressed: root.hudVisible = false

            // Subtle technical grid overlay (disabled when effectsEnabled=false)
            Canvas {
                anchors.fill: parent
                visible: root.effectsEnabled
                opacity: 0.14
                onPaint: {
                    const ctx = getContext("2d");
                    ctx.reset();
                    ctx.strokeStyle = "#00E5FF";
                    ctx.lineWidth = 0.5;
                    const step = 48;
                    for (let x = 0; x < width; x += step) {
                        ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, height); ctx.stroke();
                    }
                    for (let y = 0; y < height; y += step) {
                        ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(width, y); ctx.stroke();
                    }
                }
            }

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 22
                spacing: 14

                // Top Header Bar
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12

                    Text {
                        text: "J.A.R.V.I.S."
                        color: Theme.cyan
                        font.family: Theme.fontMono
                        font.pixelSize: 20
                        font.bold: true
                        font.letterSpacing: 4
                    }
                    Rectangle {
                        radius: 4
                        color: client.connected ? "#221DE9B6" : "#22FF5252"
                        border.color: client.connected ? Theme.ok : Theme.danger
                        implicitWidth: connTxt.implicitWidth + 14
                        implicitHeight: 22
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
                    Item { Layout.fillWidth: true }
                    Rectangle {
                        radius: 4
                        height: 28
                        width: fxTxt.implicitWidth + 16
                        color: root.effectsEnabled ? "#2200E5FF" : "#14FFFFFF"
                        border.color: Theme.borderSubtle
                        Text {
                            id: fxTxt
                            anchors.centerIn: parent
                            text: root.effectsEnabled ? "FX: ON" : "FX: OFF"
                            color: Theme.textSecondary
                            font.family: Theme.fontMono
                            font.pixelSize: 10
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.effectsEnabled = !root.effectsEnabled
                        }
                    }
                    Rectangle {
                        radius: 4
                        height: 28
                        width: hideTxt.implicitWidth + 16
                        color: "#14FFFFFF"
                        border.color: Theme.borderSubtle
                        Text {
                            id: hideTxt
                            anchors.centerIn: parent
                            text: root.orbVisible ? "HIDE ORB" : "SHOW ORB"
                            color: Theme.textSecondary
                            font.family: Theme.fontMono
                            font.pixelSize: 10
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.orbVisible = !root.orbVisible
                        }
                    }
                    Rectangle {
                        radius: 4
                        height: 28
                        width: 68
                        color: "#22FF5252"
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
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: root.hudVisible = false
                        }
                    }
                }

                // Main 3-Column HUD Body
                RowLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 14

                    // LEFT PANEL: Status, Provider, Voice, Recent Activity
                    Rectangle {
                        Layout.preferredWidth: Math.max(240, parent.width * 0.22)
                        Layout.fillHeight: true
                        radius: 10
                        color: Theme.bgPanel
                        border.color: Theme.border

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 14
                            spacing: 10

                            Text {
                                text: "SYSTEM STATUS"
                                color: Theme.cyan
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                font.bold: true
                            }
                            Text {
                                text: "State:    " + Theme.stateLabel(client.assistantState)
                                color: Theme.stateColor(client.assistantState)
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Provider: " + client.providerName + (client.modelName ? " (" + client.modelName + ")" : "")
                                color: Theme.textPrimary
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                wrapMode: Text.Wrap
                            }
                            Text {
                                text: "Tools:    " + client.toolsCount + " registered"
                                color: Theme.textSecondary
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                            }
                            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.borderSubtle }
                            Text {
                                text: "VOICE STATUS"
                                color: Theme.cyan
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                font.bold: true
                            }
                            Text {
                                text: "State: " + Theme.stateLabel(client.voiceState)
                                color: Theme.stateColor(client.voiceState)
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                            }
                            Repeater {
                                model: client.voiceNotes
                                delegate: Text {
                                    required property string modelData
                                    Layout.fillWidth: true
                                    text: "• " + modelData
                                    color: Theme.textMuted
                                    font.family: Theme.fontSans
                                    font.pixelSize: 10
                                    wrapMode: Text.Wrap
                                }
                            }
                            Rectangle { Layout.fillWidth: true; height: 1; color: Theme.borderSubtle }
                            Text {
                                text: "RECENT ACTIVITY"
                                color: Theme.cyan
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                font.bold: true
                            }
                            ListView {
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true
                                spacing: 4
                                model: client.recentActivity
                                delegate: Text {
                                    required property var modelData
                                    width: ListView.view.width
                                    text: "• " + (modelData.label || "")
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

                    // CENTER PANEL: Large Reactive Orb + Live Conversation + Transcript
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        radius: 10
                        color: Theme.bgPanel
                        border.color: Theme.border

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 16
                            spacing: 10

                            JarvisOrb {
                                Layout.alignment: Qt.AlignHCenter
                                width: Math.min(200, Math.max(120, hudWin.height * 0.22))
                                height: width
                                state: client.assistantState
                                effectsEnabled: root.effectsEnabled
                                active: hudWin.visible
                            }

                            Text {
                                Layout.alignment: Qt.AlignHCenter
                                text: Theme.stateLabel(client.assistantState) + (client.stateDetail ? "  ·  " + client.stateDetail : "")
                                color: Theme.stateColor(client.assistantState)
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                font.letterSpacing: 2
                            }

                            Rectangle {
                                visible: client.lastTranscript.length > 0
                                Layout.fillWidth: true
                                radius: 6
                                color: "#1A1DE9B6"
                                border.color: "#441DE9B6"
                                implicitHeight: trTxt.implicitHeight + 10
                                Text {
                                    id: trTxt
                                    anchors.fill: parent
                                    anchors.margins: 5
                                    text: "Transcript: " + client.lastTranscript
                                    color: Theme.ok
                                    font.family: Theme.fontMono
                                    font.pixelSize: 11
                                    wrapMode: Text.Wrap
                                }
                            }

                            Text {
                                visible: client.lastError.length > 0
                                Layout.fillWidth: true
                                text: "Error: " + client.lastError
                                color: Theme.danger
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                wrapMode: Text.Wrap
                            }

                            ListView {
                                id: convoList
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true
                                spacing: 8
                                model: client.conversation
                                onCountChanged: positionViewAtEnd()
                                delegate: Rectangle {
                                    required property var modelData
                                    width: ListView.view.width
                                    radius: 8
                                    color: modelData.role === "user" ? "#262979FF" : Theme.bgCard
                                    border.color: modelData.role === "user" ? Theme.blueDim : Theme.borderSubtle
                                    implicitHeight: msgCol.implicitHeight + 14

                                    ColumnLayout {
                                        id: msgCol
                                        anchors.fill: parent
                                        anchors.margins: 8
                                        spacing: 3
                                        Text {
                                            text: (modelData.role === "user" ? "YOU" : "J.A.R.V.I.S.") +
                                                  (modelData.provider ? " · " + modelData.provider : "")
                                            color: modelData.role === "user" ? Theme.blue : Theme.cyan
                                            font.family: Theme.fontMono
                                            font.pixelSize: 9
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

                    // RIGHT PANEL: Pending Approvals + Memory / Audit Tabs
                    Rectangle {
                        Layout.preferredWidth: Math.max(290, parent.width * 0.27)
                        Layout.fillHeight: true
                        radius: 10
                        color: Theme.bgPanel
                        border.color: Theme.border

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 12
                            spacing: 10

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
                                spacing: 6
                                Rectangle {
                                    Layout.fillWidth: true
                                    height: 28
                                    radius: 5
                                    color: root.rightTab === "memory" ? "#3300E5FF" : "#14FFFFFF"
                                    border.color: root.rightTab === "memory" ? Theme.cyan : Theme.borderSubtle
                                    Text {
                                        anchors.centerIn: parent
                                        text: "MEMORY (" + client.memories.length + ")"
                                        color: root.rightTab === "memory" ? Theme.cyan : Theme.textSecondary
                                        font.family: Theme.fontMono
                                        font.pixelSize: 10
                                    }
                                    MouseArea {
                                        anchors.fill: parent
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: root.rightTab = "memory"
                                    }
                                }
                                Rectangle {
                                    Layout.fillWidth: true
                                    height: 28
                                    radius: 5
                                    color: root.rightTab === "audit" ? "#3300E5FF" : "#14FFFFFF"
                                    border.color: root.rightTab === "audit" ? Theme.cyan : Theme.borderSubtle
                                    Text {
                                        anchors.centerIn: parent
                                        text: "AUDIT (" + client.auditEvents.length + ")"
                                        color: root.rightTab === "audit" ? Theme.cyan : Theme.textSecondary
                                        font.family: Theme.fontMono
                                        font.pixelSize: 10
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
                        }
                    }
                }

                // Bottom Control Bar
                Rectangle {
                    Layout.fillWidth: true
                    height: 54
                    radius: 10
                    color: Theme.bgPanel
                    border.color: Theme.border

                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 8

                        Rectangle {
                            width: 78
                            height: 34
                            radius: 6
                            color: "#221DE9B6"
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
                            height: 34
                            radius: 6
                            color: Theme.bgInput
                            border.color: Theme.border
                            TextInput {
                                id: commandInput
                                anchors.fill: parent
                                anchors.margins: 8
                                color: Theme.textPrimary
                                font.family: Theme.fontSans
                                font.pixelSize: 13
                                clip: true
                                Text {
                                    anchors.fill: parent
                                    text: "Enter command for J.A.R.V.I.S. (Esc closes HUD)..."
                                    color: Theme.textMuted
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
                            width: 68
                            height: 34
                            radius: 6
                            color: "#3300E5FF"
                            border.color: Theme.cyan
                            Text {
                                anchors.centerIn: parent
                                text: "SEND"
                                color: Theme.cyan
                                font.family: Theme.fontMono
                                font.pixelSize: 11
                                font.bold: true
                            }
                            MouseArea {
                                anchors.fill: parent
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
                            width: 82
                            height: 34
                            radius: 6
                            color: "#22FFD740"
                            border.color: Theme.warn
                            Text {
                                anchors.centerIn: parent
                                text: "STOP TTS"
                                color: Theme.warn
                                font.family: Theme.fontMono
                                font.pixelSize: 10
                            }
                            MouseArea {
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                onClicked: client.send("voice_stop_speaking", {})
                            }
                        }

                        Rectangle {
                            width: 86
                            height: 34
                            radius: 6
                            color: "#22FF5252"
                            border.color: Theme.danger
                            Text {
                                anchors.centerIn: parent
                                text: "INTERRUPT"
                                color: Theme.danger
                                font.family: Theme.fontMono
                                font.pixelSize: 10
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
