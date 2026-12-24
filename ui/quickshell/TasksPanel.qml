import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: panel

    required property var client
    spacing: 8

    RowLayout {
        Layout.fillWidth: true
        Text {
            text: "BACKGROUND TASKS"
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
                onClicked: panel.client.refreshTasks()
            }
        }
    }

    Text {
        visible: panel.client.tasks.length === 0
        Layout.fillWidth: true
        Layout.topMargin: 16
        horizontalAlignment: Text.AlignHCenter
        text: "No background tasks yet.\nAsk J.A.R.V.I.S. for multi-step work to monitor progress here."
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
        model: panel.client.tasks
        delegate: Rectangle {
            required property var modelData
            readonly property bool isActive:
                modelData.status === "queued" ||
                modelData.status === "running" ||
                modelData.status === "waiting_for_approval"

            width: ListView.view.width
            radius: 10
            color: Theme.glassCard
            border.color: modelData.status === "waiting_for_approval"
                ? Theme.warn
                : Theme.borderSubtle
            implicitHeight: col.implicitHeight + 14

            ColumnLayout {
                id: col
                anchors.fill: parent
                anchors.margins: 8
                spacing: 4

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: (modelData.status || "queued").toUpperCase().replace(/_/g, " ")
                        color: modelData.status === "waiting_for_approval"
                            ? Theme.warn
                            : (modelData.status === "completed" ? Theme.cyan : Theme.statusColor(modelData.status))
                        font.family: Theme.fontMono
                        font.pixelSize: 9
                        font.bold: true
                    }
                    Item { Layout.fillWidth: true }
                    Text {
                        text: Math.round((modelData.progress || 0) * 100) + "%"
                        color: Theme.textMuted
                        font.family: Theme.fontMono
                        font.pixelSize: 9
                    }
                    Text {
                        visible: isActive
                        text: "CANCEL"
                        color: Theme.warn
                        font.family: Theme.fontMono
                        font.pixelSize: 9
                        font.bold: true
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: panel.client.cancelTask(modelData.task_id)
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    height: 3
                    radius: 2
                    color: Theme.borderSubtle
                    Rectangle {
                        width: parent.width * Math.max(0.0, Math.min(1.0, modelData.progress || 0))
                        height: parent.height
                        radius: 2
                        color: modelData.status === "waiting_for_approval" ? Theme.warn : Theme.cyan
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: modelData.goal || modelData.task_id || ""
                    color: Theme.textPrimary
                    font.family: Theme.fontSans
                    font.pixelSize: 11
                    font.bold: true
                    wrapMode: Text.Wrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }

                Text {
                    Layout.fillWidth: true
                    visible: !!(modelData.current_step || modelData.result_summary || modelData.error)
                    text: modelData.error || (isActive ? modelData.current_step : modelData.result_summary) || ""
                    color: modelData.error ? Theme.warn : Theme.textSecondary
                    font.family: Theme.fontSans
                    font.pixelSize: 10
                    wrapMode: Text.Wrap
                    maximumLineCount: 3
                    elide: Text.ElideRight
                }
            }
        }
    }
}
