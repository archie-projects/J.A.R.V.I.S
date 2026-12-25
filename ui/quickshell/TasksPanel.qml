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
                        text: "PAUSE"
                        color: Theme.cyan
                        font.family: Theme.fontMono
                        font.pixelSize: 9
                        font.bold: true
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: panel.client.pauseTask(modelData.task_id)
                        }
                    }
                    Text {
                        visible: !isActive
                        text: "RETRY"
                        color: Theme.iceBlue
                        font.family: Theme.fontMono
                        font.pixelSize: 9
                        font.bold: true
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: panel.client.retryTask(modelData.task_id)
                        }
                    }
                    Text {
                        text: "INFO"
                        color: Theme.textSecondary
                        font.family: Theme.fontMono
                        font.pixelSize: 9
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: panel.client.inspectTask(modelData.task_id)
                        }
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
                Text {
                    Layout.fillWidth: true
                    visible: !!(modelData.budget && modelData.budget.max_steps) || !!modelData.has_uncertain_mutation
                    text: (modelData.has_uncertain_mutation ? "⚠ uncertain mutation · " : "") +
                          "verify=" + (modelData.verification_state || "attempted") +
                          (modelData.budget && modelData.budget.max_steps
                              ? " · steps " + (modelData.budget.steps_used || 0) + "/" + modelData.budget.max_steps +
                                " · calls " + (modelData.budget.tool_calls_used || 0) + "/" + (modelData.budget.max_tool_calls || 40)
                              : "")
                    color: modelData.has_uncertain_mutation ? Theme.warn : Theme.textMuted
                    font.family: Theme.fontMono
                    font.pixelSize: 8
                    elide: Text.ElideRight
                }
            }
        }
    }

    Rectangle {
        visible: !!panel.client.selectedTaskDetail
        Layout.fillWidth: true
        radius: 8
        color: "#22142856"
        border.color: Theme.borderCyan
        implicitHeight: inspCol.implicitHeight + 12

        ColumnLayout {
            id: inspCol
            anchors.fill: parent
            anchors.margins: 6
            spacing: 2
            RowLayout {
                Layout.fillWidth: true
                Text {
                    text: "INSPECTOR · " + (panel.client.selectedTaskDetail ? panel.client.selectedTaskDetail.task_id : "")
                    color: Theme.cyan
                    font.family: Theme.fontMono
                    font.pixelSize: 9
                    font.bold: true
                }
                Item { Layout.fillWidth: true }
                Text {
                    text: "×"
                    color: Theme.textMuted
                    font.family: Theme.fontMono
                    font.pixelSize: 11
                    MouseArea {
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: panel.client.selectedTaskDetail = null
                    }
                }
            }
            Text {
                Layout.fillWidth: true
                text: panel.client.selectedTaskDetail
                    ? ("status=" + panel.client.selectedTaskDetail.status +
                       " · verify=" + panel.client.selectedTaskDetail.verification_state +
                       " · provider=" + (panel.client.selectedTaskDetail.provider || "-") +
                       ((panel.client.selectedTaskDetail.recovery_events && panel.client.selectedTaskDetail.recovery_events.length)
                           ? "\nrecovery: " + panel.client.selectedTaskDetail.recovery_events.slice(-3).join(", ")
                           : ""))
                    : ""
                color: Theme.textSecondary
                font.family: Theme.fontMono
                font.pixelSize: 8
                wrapMode: Text.Wrap
            }
        }
    }

    Rectangle {
        Layout.fillWidth: true
        height: 1
        color: Theme.borderSubtle
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        Text {
            text: "SKILLS: " + (panel.client.skills ? panel.client.skills.length : 0)
            color: Theme.cyan
            font.family: Theme.fontMono
            font.pixelSize: 9
        }
        Text {
            text: "SPECIALISTS: " + (panel.client.specialists ? panel.client.specialists.length : 0)
            color: Theme.textSecondary
            font.family: Theme.fontMono
            font.pixelSize: 9
        }
        Item { Layout.fillWidth: true }
        Text {
            text: "SCHEDULES"
            color: Theme.textMuted
            font.family: Theme.fontMono
            font.pixelSize: 9
            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: panel.client.refreshSchedules()
            }
        }
    }

    Text {
        visible: !panel.client.schedules || panel.client.schedules.length === 0
        Layout.fillWidth: true
        text: "No scheduled jobs."
        color: Theme.textMuted
        font.family: Theme.fontSans
        font.pixelSize: 10
    }

    ListView {
        visible: panel.client.schedules && panel.client.schedules.length > 0
        Layout.fillWidth: true
        Layout.preferredHeight: Math.min(130, contentHeight)
        clip: true
        spacing: 5
        model: panel.client.schedules
        delegate: Rectangle {
            required property var modelData
            width: ListView.view.width
            radius: 8
            color: Theme.glassCard
            border.color: Theme.borderSubtle
            implicitHeight: sCol.implicitHeight + 10

            ColumnLayout {
                id: sCol
                anchors.fill: parent
                anchors.margins: 6
                spacing: 2

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: modelData.name || modelData.schedule_id || ""
                        color: Theme.textPrimary
                        font.family: Theme.fontSans
                        font.pixelSize: 10
                        font.bold: true
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                    }
                    Text {
                        visible: modelData.status === "active"
                        text: "CANCEL"
                        color: Theme.warn
                        font.family: Theme.fontMono
                        font.pixelSize: 8
                        font.bold: true
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: panel.client.cancelSchedule(modelData.schedule_id)
                        }
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: (modelData.schedule_type || "") + " (" + (modelData.schedule_expr || "") + ") · " + (modelData.status || "") + (modelData.next_run_at ? " · next " + modelData.next_run_at.slice(0, 16) : "")
                    color: Theme.textMuted
                    font.family: Theme.fontMono
                    font.pixelSize: 8
                    elide: Text.ElideRight
                }
            }
        }
    }
}
