import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: panel

    required property var client
    property string selectedCategory: ""
    property int pendingDeleteId: -1

    spacing: 10

    RowLayout {
        Layout.fillWidth: true
        spacing: 6
        Rectangle {
            Layout.fillWidth: true
            height: 34
            radius: 9
            color: Theme.glassInput
            border.color: Theme.borderSubtle
            border.width: 1
            TextInput {
                id: searchBox
                anchors.fill: parent
                anchors.leftMargin: 10
                anchors.rightMargin: 10
                verticalAlignment: TextInput.AlignVCenter
                color: Theme.textPrimary
                font.family: Theme.fontSans
                font.pixelSize: 12
                clip: true
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Search memories..."
                    color: Theme.textMuted
                    font.pixelSize: 12
                    visible: !searchBox.text && !searchBox.activeFocus
                }
                onAccepted: panel.client.searchMemories(text, panel.selectedCategory)
            }
        }
        Rectangle {
            width: 56
            height: 34
            radius: 9
            color: searchBtn.containsMouse ? "#3326E6FF" : "#1A26E6FF"
            border.color: Theme.borderCyan
            Text {
                anchors.centerIn: parent
                text: "FIND"
                color: Theme.cyan
                font.family: Theme.fontMono
                font.pixelSize: 10
                font.bold: true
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
        spacing: 5
        Repeater {
            model: ["", "preference", "fact", "project", "decision"]
            delegate: Rectangle {
                required property string modelData
                radius: 7
                height: 24
                width: catTxt.implicitWidth + 14
                color: panel.selectedCategory === modelData ? "#3326E6FF" : "#14FFFFFF"
                border.color: panel.selectedCategory === modelData ? Theme.cyan : Theme.borderSubtle
                Text {
                    id: catTxt
                    anchors.centerIn: parent
                    text: modelData === "" ? "ALL" : modelData.toUpperCase()
                    color: panel.selectedCategory === modelData ? Theme.iceBlue : Theme.textSecondary
                    font.family: Theme.fontMono
                    font.pixelSize: 10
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
            height: 34
            radius: 9
            color: Theme.glassInput
            border.color: Theme.borderSubtle
            TextInput {
                id: addBox
                anchors.fill: parent
                anchors.leftMargin: 10
                anchors.rightMargin: 10
                verticalAlignment: TextInput.AlignVCenter
                color: Theme.textPrimary
                font.family: Theme.fontSans
                font.pixelSize: 12
                clip: true
                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Save explicit memory (no secrets)..."
                    color: Theme.textMuted
                    font.pixelSize: 12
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
            width: 56
            height: 34
            radius: 9
            color: saveBtn.containsMouse ? "#332CF5C5" : "#1A2CF5C5"
            border.color: Theme.ok
            Text {
                anchors.centerIn: parent
                text: "SAVE"
                color: Theme.ok
                font.family: Theme.fontMono
                font.pixelSize: 10
                font.bold: true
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

    Text {
        visible: panel.client.memories.length === 0
        Layout.fillWidth: true
        Layout.topMargin: 16
        horizontalAlignment: Text.AlignHCenter
        text: "No saved memories yet.\nAdd preferences or facts explicitly above."
        color: Theme.textMuted
        font.family: Theme.fontSans
        font.pixelSize: 12
        wrapMode: Text.Wrap
    }

    ListView {
        Layout.fillWidth: true
        Layout.fillHeight: true
        clip: true
        spacing: 8
        model: panel.client.memories
        delegate: Rectangle {
            required property var modelData
            width: ListView.view.width
            radius: 10
            color: Theme.glassCard
            border.color: Theme.borderSubtle
            implicitHeight: memCol.implicitHeight + 16

            ColumnLayout {
                id: memCol
                anchors.fill: parent
                anchors.margins: 9
                spacing: 4

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        text: "#" + modelData.id + " · " + (modelData.category || "explicit").toUpperCase()
                        color: Theme.cyan
                        font.family: Theme.fontMono
                        font.pixelSize: 10
                        font.bold: true
                    }
                    Text {
                        text: "IMP " + modelData.importance + "/5"
                        color: Theme.textMuted
                        font.family: Theme.fontMono
                        font.pixelSize: 10
                    }
                    Item { Layout.fillWidth: true }
                    Text {
                        text: panel.pendingDeleteId === modelData.id ? "CONFIRM?" : "DELETE"
                        color: panel.pendingDeleteId === modelData.id ? Theme.danger : Theme.textMuted
                        font.family: Theme.fontMono
                        font.pixelSize: 10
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
                    font.pixelSize: 12
                    wrapMode: Text.Wrap
                }
            }
        }
    }
}
