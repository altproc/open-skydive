import QtQuick

Window {
    id: root
    title: "OpenSkydive Caption"

    property string text: ""
    property bool shown: false

    readonly property int maxWidth: 320
    readonly property int padX: 14
    readonly property int padY: 9

    visible: shown && text.length > 0
    flags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus
        | Qt.WindowTransparentForInput
    color: "transparent"
    width: label.width + 2 * padX
    height: label.height + 2 * padY

    Rectangle {
        objectName: "caption"
        anchors.fill: parent
        radius: Math.min(height / 2, 14)
        color: "#f21e1e20"
        border.color: "#26ffffff"
        border.width: 1

        Text {
            id: label
            objectName: "captionText"
            x: root.padX
            y: root.padY
            width: Math.min(implicitWidth, root.maxWidth - 2 * root.padX)
            text: root.text
            color: "#ffffff"
            font.pixelSize: 13
            wrapMode: Text.Wrap
        }
    }
}
