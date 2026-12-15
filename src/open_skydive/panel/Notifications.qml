import QtQuick

Window {
    id: root
    title: "OpenSkydive Notifications"

    property var notices: []
    property var steps: []
    property bool showSteps: false
    property bool shown: false

    readonly property int noticeWidth: 320
    readonly property int margin: 12
    readonly property int gap: 8
    readonly property int padding: 14
    property int motionMs: 220
    readonly property var stepOpacity: ({ "playing": 1, "queued": 0.78, "failed": 1, "done": 0.45, "stopped": 0.45 })

    function indexOfStep(stepId) {
        for (var i = 0; i < stepModel.count; i++)
            if (stepModel.get(i).stepId === stepId)
                return i
        return -1
    }

    function syncSteps() {
        var wanted = showSteps ? steps : []
        var ids = wanted.map(function (step) { return step.id })
        for (var i = stepModel.count - 1; i >= 0; i--)
            if (ids.indexOf(stepModel.get(i).stepId) < 0)
                stepModel.remove(i)
        for (var j = 0; j < wanted.length; j++) {
            var step = wanted[j]
            var found = indexOfStep(step.id)
            if (found < 0) {
                stepModel.insert(j, { "stepId": step.id, "stepLabel": step.label, "stepState": step.state })
                continue
            }
            if (found !== j)
                stepModel.move(found, j, 1)
            stepModel.setProperty(j, "stepLabel", step.label)
            stepModel.setProperty(j, "stepState", step.state)
        }
    }

    onStepsChanged: syncSteps()
    onShowStepsChanged: syncSteps()

    visible: shown && (notices.length > 0 || stepModel.count > 0)
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        | Qt.WindowTransparentForInput
    color: "transparent"
    width: noticeWidth + 2 * margin
    height: Math.max(stack.implicitHeight + 2 * margin, 1)

    ListModel {
        id: stepModel
    }

    component Bubble: Rectangle {
        id: bubble
        property alias text: label.text
        property alias weight: label.font.weight
        property alias struck: label.font.strikeout
        property alias textColor: label.color
        property alias labelName: label.objectName
        width: Math.min(label.implicitWidth, root.noticeWidth - 2 * root.padding) + 2 * root.padding
        height: label.implicitHeight + 2 * 9
        radius: Math.min(height / 2, 14)
        color: "#f21e1e20"
        border.color: "#26ffffff"
        border.width: 1

        Rectangle {
            z: -1
            anchors.fill: parent
            anchors.margins: -1
            anchors.topMargin: 0
            anchors.bottomMargin: -2
            radius: bubble.radius + 1
            color: "#1f000000"
        }

        Text {
            id: label
            x: root.padding
            y: 9
            width: Math.min(implicitWidth, root.noticeWidth - 2 * root.padding)
            color: "#ffffff"
            font.pixelSize: 13
            wrapMode: Text.Wrap
        }
    }

    Column {
        id: stack
        x: root.margin
        y: root.margin
        width: root.noticeWidth
        spacing: root.gap

        Repeater {
            model: root.notices

            Bubble {
                objectName: "notice"
                required property string modelData
                anchors.right: parent.right
                labelName: "noticeText"
                text: modelData
            }
        }

        ListView {
            id: stepList
            objectName: "stepList"
            width: root.noticeWidth
            height: Math.min(contentHeight, Math.max(Screen.desktopAvailableHeight - y - 3 * root.margin, 0))
            clip: contentHeight > height
            spacing: root.gap
            interactive: false
            onCountChanged: positionViewAtEnd()
            onContentHeightChanged: positionViewAtEnd()
            cacheBuffer: 100000
            model: stepModel
            visible: stepModel.count > 0

            delegate: Item {
                id: row
                objectName: "step"
                required property string stepLabel
                required property string stepState
                property string text: stepLabel
                width: stepList.width
                height: bubble.height

                Bubble {
                    id: bubble
                    anchors.right: parent.right
                    labelName: "stepText"
                    text: row.stepLabel
                    weight: row.stepState === "playing" ? Font.Medium : Font.Normal
                    struck: row.stepState === "done"
                    textColor: row.stepState === "failed" ? "#ff9b8f" : "#ffffff"
                    opacity: root.stepOpacity[row.stepState]
                    Behavior on opacity { NumberAnimation { duration: root.motionMs } }
                }
            }

            add: Transition {
                NumberAnimation { property: "opacity"; from: 0; to: 1; duration: root.motionMs }
                NumberAnimation { property: "y"; from: stepList.contentHeight + 12; duration: root.motionMs; easing.type: Easing.OutCubic }
            }

            remove: Transition {
                NumberAnimation { property: "opacity"; to: 0; duration: root.motionMs }
                NumberAnimation { property: "y"; to: -12; duration: root.motionMs; easing.type: Easing.InCubic }
            }

            displaced: Transition {
                NumberAnimation { property: "y"; duration: root.motionMs; easing.type: Easing.OutCubic }
            }
        }
    }
}
