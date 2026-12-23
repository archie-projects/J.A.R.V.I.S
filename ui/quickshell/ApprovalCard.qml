import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card

    required property var approval
    signal decided(string requestId, bool approved)

    radius: 14
    color: "#AA241126"
    border.width: 1
    border.color: approval.risk_level === "high" ? Theme.danger : Theme.warn
    implicitHeight: layout.implicitHeight + 22

    ColumnLayout {
        id: layout
        anchors.fill: parent
        anchors.margins: 12
        spacing: 8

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
                radius: 6
                color: card.approval.risk_level === "high" ? "#44FF5C77" : "#44FFD75A"
                implicitWidth: riskTxt.implicitWidth + 12
                implicitHeight: riskTxt.implicitHeight + 6
                Text {
                    id: riskTxt
                    anchors.centerIn: parent
                    text: (card.approval.risk_level || "medium").toUpperCase()
                    color: Theme.textPrimary
                    font.family: Theme.fontMono
                    font.pixelSize: 10
                    font.bold: true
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
            font.pixelSize: 12
            wrapMode: Text.Wrap
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Rectangle {
                Layout.fillWidth: true
                height: 32
                radius: 8
                color: approveArea.containsMouse ? "#442CF5C5" : "#222CF5C5"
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
                height: 32
                radius: 8
                color: denyArea.containsMouse ? "#44FF5C77" : "#22FF5C77"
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
