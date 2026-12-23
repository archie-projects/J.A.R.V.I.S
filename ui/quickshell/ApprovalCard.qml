import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card

    required property var approval
    signal decided(string requestId, bool approved)

    radius: 8
    color: "#E6221418"
    border.width: 1
    border.color: approval.risk_level === "high" ? Theme.danger : Theme.warn
    implicitHeight: layout.implicitHeight + 20

    ColumnLayout {
        id: layout
        anchors.fill: parent
        anchors.margins: 10
        spacing: 6

        RowLayout {
            Layout.fillWidth: true
            Text {
                text: "APPROVAL REQUIRED"
                color: card.approval.risk_level === "high" ? Theme.danger : Theme.warn
                font.family: Theme.fontMono
                font.pixelSize: 11
                font.bold: true
            }
            Item { Layout.fillWidth: true }
            Rectangle {
                radius: 4
                color: card.approval.risk_level === "high" ? "#44FF5252" : "#44FFD740"
                implicitWidth: riskTxt.implicitWidth + 10
                implicitHeight: riskTxt.implicitHeight + 4
                Text {
                    id: riskTxt
                    anchors.centerIn: parent
                    text: (card.approval.risk_level || "medium").toUpperCase()
                    color: Theme.textPrimary
                    font.family: Theme.fontMono
                    font.pixelSize: 10
                }
            }
        }

        Text {
            Layout.fillWidth: true
            text: card.approval.action + (card.approval.target ? "  →  " + card.approval.target : "")
            color: Theme.textPrimary
            font.family: Theme.fontMono
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }

        Text {
            Layout.fillWidth: true
            text: card.approval.reason || "Sensitive action requires explicit confirmation."
            color: Theme.textSecondary
            font.family: Theme.fontSans
            font.pixelSize: 11
            wrapMode: Text.Wrap
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Rectangle {
                Layout.fillWidth: true
                height: 28
                radius: 5
                color: approveArea.containsMouse ? "#331DE9B6" : "#1F1DE9B6"
                border.color: Theme.ok
                border.width: 1
                Text {
                    anchors.centerIn: parent
                    text: "APPROVE"
                    color: Theme.ok
                    font.family: Theme.fontMono
                    font.pixelSize: 11
                    font.bold: true
                }
                MouseArea {
                    id: approveArea
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: card.decided(card.approval.request_id, true)
                }
            }

            Rectangle {
                Layout.fillWidth: true
                height: 28
                radius: 5
                color: denyArea.containsMouse ? "#33FF5252" : "#1FFF5252"
                border.color: Theme.danger
                border.width: 1
                Text {
                    anchors.centerIn: parent
                    text: "DENY"
                    color: Theme.danger
                    font.family: Theme.fontMono
                    font.pixelSize: 11
                    font.bold: true
                }
                MouseArea {
                    id: denyArea
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: card.decided(card.approval.request_id, false)
                }
            }
        }
    }
}
