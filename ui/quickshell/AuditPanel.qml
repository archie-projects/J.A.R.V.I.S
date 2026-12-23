import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: panel

    required property var client
    spacing: 8

    RowLayout {
        Layout.fillWidth: true
        Text {
            text: "READ-ONLY AUDIT TIMELINE"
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
                onClicked: panel.client.refreshAudit("")
            }
        }
    }

    Text {
        visible: panel.client.auditEvents.length === 0
        Layout.fillWidth: true
        Layout.topMargin: 16
        horizontalAlignment: Text.AlignHCenter
        text: "No audit events recorded yet.\nTool calls and approvals appear here automatically."
        color: Theme.textMuted
        font.family: Theme.fontSans
        font.pixelSize: 12
        wrapMode: Text.Wrap
    }

    ListView {
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        spacing: 7
        model: panel.client.auditEvents
        delegate: Rectangle {
            required property var modelData
            width: ListView.view.width
            radius: 10
            color: Theme.glassCard
            border.color: Theme.borderSubtle
            implicitHeight: col.implicitHeight + 14

            ColumnLayout {
                id: col
                anchors.fill: parent
                anchors.margins: 8
                spacing: 4

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: (modelData.status || "info").toUpperCase()
                        color: Theme.statusColor(modelData.status)
                        font.family: Theme.fontMono
                        font.pixelSize: 10
                        font.bold: true
                    }
                    Text {
                        text: modelData.tool_name || modelData.action_name || ""
                        color: Theme.textPrimary
                        font.family: Theme.fontMono
                        font.pixelSize: 11
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                    }
                    Text {
                        text: Math.round(modelData.duration_ms || 0) + "ms"
                        color: Theme.textMuted
                        font.family: Theme.fontMono
                        font.pixelSize: 10
                    }
                }

                Text {
                    Layout.fillWidth: true
                    visible: !!modelData.failure_reason || !!modelData.target
                    text: modelData.failure_reason || ("target: " + modelData.target)
                    color: modelData.failure_reason ? Theme.warn : Theme.textSecondary
                    font.family: Theme.fontSans
                    font.pixelSize: 11
                    wrapMode: Text.Wrap
                }

                Text {
                    Layout.fillWidth: true
                    text: modelData.timestamp || ""
                    color: Theme.textMuted
                    font.family: Theme.fontMono
                    font.pixelSize: 9
                }
            }
        }
    }
}
