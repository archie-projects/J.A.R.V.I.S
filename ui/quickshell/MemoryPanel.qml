import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: panel

    required property var client
    property string selectedCategory: ""
    property int pendingDeleteId: -1

    spacing: 8

    RowLayout {
        Layout.fillWidth: true
        spacing: 6
        Rectangle {
            Layout.fillWidth: true
            height: 30
            radius: 5
            color: Theme.bgInput
            border.color: Theme.borderSubtle
            border.width: 1
            TextInput {
                id: searchBox
                anchors.fill: parent
                anchors.margins: 6
                color: Theme.textPrimary
                font.family: Theme.fontMono
                font.pixelSize: 11
                clip: true
                Text {
                    anchors.fill: parent
                    text: "Search memories..."
                    color: Theme.textMuted
                    visible: !searchBox.text && !searchBox.activeFocus
                }
                onAccepted: panel.client.searchMemories(text, panel.selectedCategory)
            }
        }
        Rectangle {
            width: 52
            height: 30
            radius: 5
            color: searchBtn.containsMouse ? "#3300E5FF" : "#1A00E5FF"
            border.color: Theme.border
            Text {
                anchors.centerIn: parent
                text: "FIND"
                color: Theme.cyan
                font.family: Theme.fontMono
                font.pixelSize: 10
            }
            MouseArea {
                id: searchBtn
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: panel.client.searchMemories(searchBox.text, panel.selectedCategory)
            }
        }
    }

    Flow {
        Layout.fillWidth: true
        spacing: 4
        Repeater {
            model: ["", "preference", "fact", "project", "decision"]
            delegate: Rectangle {
                required property string modelData
                radius: 4
                height: 22
                width: catTxt.implicitWidth + 12
                color: panel.selectedCategory === modelData ? "#3300E5FF" : "#14FFFFFF"
                border.color: panel.selectedCategory === modelData ? Theme.cyan : Theme.borderSubtle
                Text {
                    id: catTxt
                    anchors.centerIn: parent
                    text: modelData === "" ? "ALL" : modelData.toUpperCase()
                    color: panel.selectedCategory === modelData ? Theme.cyan : Theme.textSecondary
                    font.family: Theme.fontMono
                    font.pixelSize: 9
                }
                MouseArea {
                    anchors.fill: parent
                    cursorShape: Qt.PointingHandCursor
                    onClicked: {
                        panel.selectedCategory = modelData;
                        panel.client.searchMemories(searchBox.text, modelData);
                    }
                }
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 6
        Rectangle {
            Layout.fillWidth: true
            height: 30
            radius: 5
            color: Theme.bgInput
            border.color: Theme.borderSubtle
            TextInput {
                id: addBox
                anchors.fill: parent
                anchors.margins: 6
                color: Theme.textPrimary
                font.family: Theme.fontSans
                font.pixelSize: 11
                clip: true
                Text {
                    anchors.fill: parent
                    text: "Save explicit memory (no secrets)..."
                    color: Theme.textMuted
                    visible: !addBox.text && !addBox.activeFocus
                }
                onAccepted: {
                    if (text.trim().length > 0) {
                        panel.client.saveMemory(text.trim(), panel.selectedCategory || "explicit", 3);
                        text = "";
                    }
                }
            }
        }
        Rectangle {
            width: 52
            height: 30
            radius: 5
            color: saveBtn.containsMouse ? "#331DE9B6" : "#1A1DE9B6"
            border.color: Theme.ok
            Text {
                anchors.centerIn: parent
                text: "SAVE"
                color: Theme.ok
                font.family: Theme.fontMono
                font.pixelSize: 10
            }
            MouseArea {
                id: saveBtn
                anchors.fill: parent
                hoverEnabled: true
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                    if (addBox.text.trim().length > 0) {
                        panel.client.saveMemory(addBox.text.trim(), panel.selectedCategory || "explicit", 3);
                        addBox.text = "";
                    }
                }
            }
        }
    }

    ListView {
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        spacing: 6
        model: panel.client.memories
        delegate: Rectangle {
            required property var modelData
            width: ListView.view.width
            radius: 6
            color: Theme.bgCard
            border.color: Theme.borderSubtle
            implicitHeight: memCol.implicitHeight + 14

            ColumnLayout {
                id: memCol
                anchors.fill: parent
                anchors.margins: 7
                spacing: 4

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: "#" + modelData.id + " · " + (modelData.category || "explicit").toUpperCase()
                        color: Theme.cyan
                        font.family: Theme.fontMono
                        font.pixelSize: 9
                    }
                    Text {
                        text: "IMP " + modelData.importance + "/5"
                        color: Theme.textMuted
                        font.family: Theme.fontMono
                        font.pixelSize: 9
                    }
                    Item { Layout.fillWidth: true }
                    Text {
                        text: panel.pendingDeleteId === modelData.id ? "CONFIRM?" : "DEL"
                        color: panel.pendingDeleteId === modelData.id ? Theme.danger : Theme.textMuted
                        font.family: Theme.fontMono
                        font.pixelSize: 9
                        font.bold: panel.pendingDeleteId === modelData.id
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            onClicked: {
                                if (panel.pendingDeleteId === modelData.id) {
                                    panel.client.deleteMemory(modelData.id);
                                    panel.pendingDeleteId = -1;
                                } else {
                                    panel.pendingDeleteId = modelData.id;
                                }
                            }
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: modelData.content || ""
                    color: Theme.textPrimary
                    font.family: Theme.fontSans
                    font.pixelSize: 11
                    wrapMode: Text.Wrap
                }
            }
        }
    }
}
