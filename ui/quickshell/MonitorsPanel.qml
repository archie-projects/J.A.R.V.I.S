import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: panel

    required property var client
    spacing: 8

    RowLayout {
        Layout.fillWidth: true
        Text {
            text: "PROACTIVE MONITORS"
            color: Theme.textMuted
            font.family: Theme.fontMono
            font.pixelSize: 10
        }
        Item { Layout.fillWidth: true }
        Text {
            text: "REFRESH"
            color: Theme.cyan
            font.family: Theme.fontMono
            font.pixelSize: 10
            font.bold: true
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: panel.client.refreshMonitors()
            }
        }
    }

    Text {
        visible: !panel.client.monitors || panel.client.monitors.length === 0
        Layout.fillWidth: true
        Layout.topMargin: 8
        horizontalAlignment: Text.AlignHCenter
        text: "No monitors configured.\nAsk J.A.R.V.I.S. to watch a repo, URL, release, or disk threshold."
        color: Theme.textMuted
        font.family: Theme.fontSans
        font.pixelSize: 11
        wrapMode: Text.Wrap
    }

    ListView {
        visible: panel.client.monitors && panel.client.monitors.length > 0
        Layout.fillWidth: true
        Layout.fillHeight: true
        Layout.minimumHeight: 80
        clip: true
        spacing: 6
        model: panel.client.monitors
        delegate: Rectangle {
            required property var modelData
            readonly property bool isPaused: modelData.status === "paused"
            readonly property bool isError: modelData.status === "error"
            width: ListView.view.width
            radius: 10
            color: Theme.glassCard
            border.color: isError ? Theme.danger : (isPaused ? Theme.borderSubtle : Theme.borderCyan)
            implicitHeight: mCol.implicitHeight + 12

            ColumnLayout {
                id: mCol
                anchors.fill: parent
                anchors.margins: 7
                spacing: 3

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Rectangle {
                        width: 7
                        height: 7
                        radius: 4
                        color: isError ? Theme.danger : (isPaused ? Theme.textMuted : Theme.ok)
                    }
                    Text {
                        text: modelData.name || modelData.monitor_id || ""
                        color: Theme.textPrimary
                        font.family: Theme.fontSans
                        font.pixelSize: 11
                        font.bold: true
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                    }
                    Text {
                        text: "RUN"
                        color: Theme.cyan
                        font.family: Theme.fontMono
                        font.pixelSize: 8
                        font.bold: true
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: panel.client.runMonitorNow(modelData.monitor_id)
                        }
                    }
                    Text {
                        text: isPaused ? "RESUME" : "PAUSE"
                        color: isPaused ? Theme.ok : Theme.warn
                        font.family: Theme.fontMono
                        font.pixelSize: 8
                        font.bold: true
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (isPaused) panel.client.resumeMonitor(modelData.monitor_id);
                                else panel.client.pauseMonitor(modelData.monitor_id);
                            }
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: (modelData.monitor_type || "") + " · " + (modelData.status || "") + " · " + (modelData.permission_scope || "read_only")
                    color: Theme.textMuted
                    font.family: Theme.fontMono
                    font.pixelSize: 8
                    elide: Text.ElideRight
                }

                Text {
                    Layout.fillWidth: true
                    text: "last: " + (modelData.last_run_at ? modelData.last_run_at.slice(11, 19) : "never") +
                          "  next: " + (modelData.next_run_at ? modelData.next_run_at.slice(11, 19) : "paused")
                    color: Theme.textSecondary
                    font.family: Theme.fontMono
                    font.pixelSize: 8
                }

                Text {
                    Layout.fillWidth: true
                    visible: !!modelData.last_error
                    text: "err: " + (modelData.last_error || "")
                    color: Theme.danger
                    font.family: Theme.fontSans
                    font.pixelSize: 9
                    wrapMode: Text.Wrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }
            }
        }
    }

    Rectangle {
        Layout.fillWidth: true
        height: 1
        color: Theme.borderSubtle
    }

    Text {
        text: "RECENT EVENTS (" + (panel.client.monitorEvents ? panel.client.monitorEvents.length : 0) + ")"
        color: Theme.textMuted
        font.family: Theme.fontMono
        font.pixelSize: 9
    }

    ListView {
        Layout.fillWidth: true
        Layout.preferredHeight: Math.min(130, Math.max(24, contentHeight))
        clip: true
        spacing: 4
        model: panel.client.monitorEvents
        delegate: Rectangle {
            required property var modelData
            readonly property string sev: modelData.severity || "info"
            width: ListView.view.width
            radius: 7
            color: "#12FFFFFF"
            border.color: sev === "critical" ? Theme.danger : (sev === "warning" ? Theme.warn : Theme.borderSubtle)
            implicitHeight: eCol.implicitHeight + 8

            ColumnLayout {
                id: eCol
                anchors.fill: parent
                anchors.margins: 5
                spacing: 1
                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: sev.toUpperCase()
                        color: sev === "critical" ? Theme.danger : (sev === "warning" ? Theme.warn : Theme.cyan)
                        font.family: Theme.fontMono
                        font.pixelSize: 8
                        font.bold: true
                    }
                    Item { Layout.fillWidth: true }
                    Text {
                        text: modelData.timestamp ? modelData.timestamp.slice(11, 19) : ""
                        color: Theme.textMuted
                        font.family: Theme.fontMono
                        font.pixelSize: 8
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: modelData.summary || ""
                    color: Theme.textPrimary
                    font.family: Theme.fontSans
                    font.pixelSize: 10
                    wrapMode: Text.Wrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }
            }
        }
    }
}
