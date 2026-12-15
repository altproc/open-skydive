import QtQuick
import QtQuick.Shapes

Window {
    id: root
    title: "OpenSkydive Panel"

    property bool running: false
    property string voice: "off"
    property string work: "none"
    property string task: ""
    property bool showSpeech: true
    property string modelText: ""
    property string questionText: ""
    property var choices: []
    property bool shown: false
    property bool typing: false
    property bool menuOpen: false
    property int settleLifetimeMs: 5000
    property int tooltipDelayMs: 600
    property bool tooltipReady: false

    readonly property var voiceNames: ({
        "off": "Idle",
        "listening": "Listening",
        "hearing": "Hearing you",
        "transcribing": "Transcribing"
    })
    readonly property var workNames: ({
        "thinking": "Thinking",
        "acting": "Dexter is acting",
        "asking": "Waiting for you",
        "stopping": "Stopping",
        "done": "Done",
        "error": "Failed"
    })
    readonly property string stateName: work === "none" ? voiceNames[voice] : voice === "off" ? workNames[work] : workNames[work] + ", " + voiceNames[voice].toLowerCase()
    readonly property bool working: work === "thinking" || work === "acting"

    readonly property int panelWidth: 600
    readonly property int orbSize: 36
    readonly property int orbRowHeight: 68
    readonly property int controlHeight: 30
    readonly property int pillPadding: 14
    readonly property int sideMargin: 20
    readonly property int lineWidth: panelWidth - 2 * sideMargin
    readonly property int textPadding: 7
    readonly property int gap: 8
    readonly property int bottomMargin: 12
    readonly property int menuLifetimeMs: 5000
    readonly property color surface: "#f21e1e20"
    readonly property color surfaceRaised: "#3a3a3c"
    readonly property color hairline: "#26ffffff"
    readonly property color primaryText: "#ffffff"
    readonly property color secondaryText: "#e5e5ea"
    readonly property color placeholderText: "#c7c7cc"
    readonly property color micAccent: "#ff9f0a"
    readonly property color transcribingAccent: "#8e5e15"
    readonly property color restingBlue: "#0a84ff"
    readonly property int baseFlags: Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint

    signal submitted(string text)
    signal choicePicked(int index)
    signal toggleRequested()
    signal stopRequested()
    signal quitRequested()

    function beginTyping() {
        menuOpen = false
        typing = true
        flags = baseFlags
        requestActivate()
        field.forceActiveFocus()
    }

    function endTyping() {
        typing = false
        field.text = ""
        field.focus = false
        flags = baseFlags | Qt.WindowDoesNotAcceptFocus
    }

    function toggleTyping() {
        if (typing)
            endTyping()
        else
            beginTyping()
    }

    function submit(text) {
        questionText = ""
        choices = []
        submitted(text)
    }

    function pickChoice(index) {
        questionText = ""
        choices = []
        choicePicked(index)
    }

    function choicesWidth() {
        var total = 0
        for (var i = 0; i < choices.length; i++)
            total += Math.min(Math.ceil(metrics.advanceWidth(choices[i])), lineWidth - 2 * pillPadding) + 2 * pillPadding
        return total + Math.max(choices.length - 1, 0) * gap
    }

    onWorkChanged: {
        if (work === "done" || work === "error")
            settleTimer.restart()
        else
            settleTimer.stop()
    }

    onMenuOpenChanged: {
        if (menuOpen)
            menuTimer.restart()
    }

    visible: shown
    flags: baseFlags | Qt.WindowDoesNotAcceptFocus
    color: "transparent"
    width: panelWidth
    height: orbRow.height + below.height + bottomMargin

    FontMetrics {
        id: metrics
        font.pixelSize: 13
        font.weight: Font.Medium
    }

    Timer {
        id: settleTimer
        interval: root.settleLifetimeMs
        onTriggered: {
            root.work = "none"
            root.task = ""
        }
    }

    Timer {
        id: tooltipTimer
        interval: root.tooltipDelayMs
        onTriggered: root.tooltipReady = true
    }

    Timer {
        id: menuTimer
        interval: root.menuLifetimeMs
        onTriggered: root.menuOpen = false
    }

    component Surface: Rectangle {
        id: surface
        radius: Math.min(height / 2, 15)
        color: root.surface
        border.color: root.hairline
        border.width: 1

        Rectangle {
            z: -1
            anchors.fill: parent
            anchors.margins: -1
            anchors.topMargin: 0
            anchors.bottomMargin: -2
            radius: surface.radius + 1
            color: "#1f000000"
        }
    }

    Item {
        id: orbRow
        width: root.width
        height: root.orbRowHeight

        HoverHandler {
            id: rowHover
        }

        readonly property real hoverX: rowHover.point.position.x
        readonly property bool nearKeyboard: rowHover.hovered
            && hoverX >= keyboard.x - keyboard.anchors.rightMargin
            && hoverX <= orb.x + orb.width + keyboard.anchors.rightMargin

        Item {
            id: orb
            objectName: "orb"
            width: root.orbSize
            height: root.orbSize
            x: (parent.width - width) / 2
            y: (parent.height - height) / 2

            Rectangle {
                id: disc
                anchors.fill: parent
                radius: width / 2
                color: root.voice === "hearing" ? root.micAccent : root.voice === "transcribing" ? root.transcribingAccent : root.voice === "off" && root.work === "none" ? root.restingBlue : root.surface
                border.color: root.voice === "listening" ? root.micAccent : root.hairline
                border.width: root.voice === "listening" ? 2 : 1

                Rectangle {
                    z: -1
                    anchors.fill: parent
                    anchors.margins: -1
                    anchors.topMargin: 0
                    anchors.bottomMargin: -2
                    radius: width / 2
                    color: "#1f000000"
                }

                Text {
                    anchors.centerIn: parent
                    text: root.work === "error" ? "!" : "?"
                    color: root.primaryText
                    font.pixelSize: 17
                    font.weight: Font.DemiBold
                    visible: root.work === "error" || root.work === "asking"
                }

                Rectangle {
                    anchors.centerIn: parent
                    width: 11
                    height: 11
                    radius: 2
                    color: root.primaryText
                    visible: root.work === "stopping"
                }

                Shape {
                    id: check
                    anchors.centerIn: parent
                    width: 16
                    height: 12
                    visible: root.work === "done"
                    preferredRendererType: Shape.CurveRenderer

                    ShapePath {
                        strokeColor: root.primaryText
                        strokeWidth: 2.2
                        capStyle: ShapePath.RoundCap
                        joinStyle: ShapePath.RoundJoin
                        fillColor: "transparent"
                        startX: 1
                        startY: 6.5
                        PathLine { x: 5.5; y: 11 }
                        PathLine { x: 15; y: 1 }
                    }
                }
            }

            Shape {
                id: spinner
                objectName: "spinner"
                anchors.centerIn: parent
                width: root.orbSize - 12
                height: width
                visible: root.working
                preferredRendererType: Shape.CurveRenderer

                ShapePath {
                    strokeColor: root.primaryText
                    strokeWidth: 2
                    capStyle: ShapePath.RoundCap
                    fillColor: "transparent"

                    PathAngleArc {
                        centerX: spinner.width / 2
                        centerY: spinner.height / 2
                        radiusX: spinner.width / 2 - 1
                        radiusY: spinner.height / 2 - 1
                        startAngle: 0
                        sweepAngle: 270
                    }
                }

                RotationAnimation on rotation {
                    running: spinner.visible
                    loops: Animation.Infinite
                    from: 0
                    to: 360
                    duration: 1000
                }
            }

            MouseArea {
                id: orbArea
                objectName: "orbArea"
                property point pressPoint
                property bool dragging: false
                anchors.fill: parent
                anchors.margins: -4
                acceptedButtons: Qt.LeftButton | Qt.RightButton
                hoverEnabled: true
                cursorShape: dragging ? Qt.ClosedHandCursor : Qt.PointingHandCursor
                onContainsMouseChanged: {
                    root.tooltipReady = false
                    if (containsMouse)
                        tooltipTimer.restart()
                    else
                        tooltipTimer.stop()
                }
                onPressed: function (mouse) {
                    tooltipTimer.stop()
                    root.tooltipReady = false
                    pressPoint = Qt.point(mouse.x, mouse.y)
                    dragging = false
                }
                onPositionChanged: function (mouse) {
                    if (dragging || !(mouse.buttons & Qt.LeftButton))
                        return
                    if (Math.hypot(mouse.x - pressPoint.x, mouse.y - pressPoint.y) <= Qt.styleHints.startDragDistance)
                        return
                    dragging = true
                    root.startSystemMove()
                }
                onClicked: function (mouse) {
                    if (mouse.button === Qt.RightButton)
                        root.menuOpen = !root.menuOpen
                    else if (!dragging)
                        root.toggleRequested()
                }
            }
        }

        Surface {
            id: keyboard
            objectName: "keyboardButton"
            width: root.controlHeight
            height: root.controlHeight
            anchors.right: orb.left
            anchors.rightMargin: 14
            anchors.verticalCenter: orb.verticalCenter
            color: root.typing ? root.surfaceRaised : root.surface
            opacity: orbRow.nearKeyboard || root.typing ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: 150 } }

            Rectangle {
                anchors.centerIn: parent
                width: 16
                height: 11
                radius: 2.5
                color: "transparent"
                border.color: root.primaryText
                border.width: 1.2

                Grid {
                    x: 3
                    y: 2.5
                    columns: 4
                    spacing: 1.2

                    Repeater {
                        model: 8

                        Rectangle {
                            width: 1.6
                            height: 1.6
                            color: root.primaryText
                        }
                    }
                }

                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: parent.height - 3.6
                    width: 7
                    height: 1.4
                    color: root.primaryText
                }
            }

            MouseArea {
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: root.toggleTyping()
            }
        }

        Surface {
            id: stop
            objectName: "stopButton"
            width: stopRow.implicitWidth + 2 * 12
            height: root.controlHeight
            anchors.left: orb.right
            anchors.leftMargin: 14
            anchors.verticalCenter: orb.verticalCenter
            visible: root.running || root.questionText !== ""
            color: stopArea.pressed ? root.surfaceRaised : root.surface

            Row {
                id: stopRow
                anchors.centerIn: parent
                spacing: 7

                Rectangle {
                    anchors.verticalCenter: parent.verticalCenter
                    width: 8
                    height: 8
                    radius: 1.5
                    color: root.primaryText
                }

                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    text: "Stop"
                    color: root.primaryText
                    font.pixelSize: 13
                    font.weight: Font.Medium
                }
            }

            MouseArea {
                id: stopArea
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: root.stopRequested()
            }
        }
    }

    Column {
        id: below
        anchors.top: orbRow.bottom
        anchors.horizontalCenter: parent.horizontalCenter
        width: root.lineWidth
        spacing: root.gap

        Surface {
            id: statusPill
            objectName: "statusPill"
            anchors.horizontalCenter: parent.horizontalCenter
            width: pillText.width + 2 * root.pillPadding
            height: Math.max(root.controlHeight, pillText.height + 2 * root.textPadding)
            visible: root.showSpeech && root.task !== ""

            Text {
                id: pillText
                objectName: "pillText"
                anchors.centerIn: parent
                width: Math.min(implicitWidth, root.lineWidth - 2 * root.pillPadding)
                text: root.task
                color: root.secondaryText
                font.pixelSize: 13
                wrapMode: Text.Wrap
            }
        }

        Surface {
            id: questionPill
            anchors.horizontalCenter: parent.horizontalCenter
            width: question.width + 2 * root.pillPadding
            height: Math.max(root.controlHeight + 2, question.height + 2 * root.textPadding)
            visible: root.questionText !== ""

            Text {
                id: question
                objectName: "questionText"
                anchors.centerIn: parent
                width: Math.min(implicitWidth, root.lineWidth - 2 * root.pillPadding)
                text: root.questionText
                color: root.primaryText
                font.pixelSize: 14
                font.weight: Font.Medium
                wrapMode: Text.Wrap
            }
        }

        Flow {
            anchors.horizontalCenter: parent.horizontalCenter
            width: Math.min(root.choicesWidth(), root.lineWidth)
            spacing: root.gap
            visible: root.questionText !== "" && root.choices.length > 0

            Repeater {
                model: root.choices

                Surface {
                    objectName: "choiceButton"
                    required property string modelData
                    required property int index
                    property alias text: label.text
                    width: label.width + 2 * root.pillPadding
                    height: Math.max(root.controlHeight, label.height + 2 * root.textPadding)
                    color: choiceArea.pressed ? root.surfaceRaised : "#f2333336"
                    border.color: "#40ffffff"

                    Text {
                        id: label
                        anchors.centerIn: parent
                        width: Math.min(implicitWidth, root.lineWidth - 2 * root.pillPadding)
                        text: modelData
                        color: root.primaryText
                        font.pixelSize: 13
                        font.weight: Font.Medium
                        wrapMode: Text.Wrap
                    }

                    MouseArea {
                        id: choiceArea
                        anchors.fill: parent
                        cursorShape: Qt.PointingHandCursor
                        onClicked: root.pickChoice(index)
                    }
                }
            }
        }

        Surface {
            anchors.horizontalCenter: parent.horizontalCenter
            width: 320
            height: 36
            visible: root.typing

            Text {
                anchors.verticalCenter: parent.verticalCenter
                x: 16
                text: root.questionText !== "" ? "Type an answer" : root.running ? "Type a steer" : "Type a task"
                color: root.placeholderText
                font.pixelSize: 14
                visible: field.text === ""
            }

            TextInput {
                id: field
                objectName: "textField"
                anchors.verticalCenter: parent.verticalCenter
                x: 16
                width: parent.width - 32
                color: root.primaryText
                selectionColor: "#636366"
                font.pixelSize: 14
                clip: true
                Keys.onEscapePressed: root.endTyping()
                onAccepted: {
                    var text = field.text.trim()
                    if (text === "")
                        return
                    root.endTyping()
                    root.submit(text)
                }
            }
        }

        Surface {
            objectName: "quitButton"
            anchors.horizontalCenter: parent.horizontalCenter
            width: quitLabel.implicitWidth + 2 * root.pillPadding
            height: root.controlHeight - 4
            visible: root.menuOpen
            color: quitArea.pressed ? root.surfaceRaised : root.surface

            Text {
                id: quitLabel
                anchors.centerIn: parent
                text: "Quit Open Skydive"
                color: root.primaryText
                font.pixelSize: 12
            }

            MouseArea {
                id: quitArea
                anchors.fill: parent
                cursorShape: Qt.PointingHandCursor
                onClicked: {
                    root.menuOpen = false
                    root.quitRequested()
                }
            }
        }
    }

    Rectangle {
        id: tooltip
        objectName: "orbTooltip"
        z: 10
        x: (stop.visible ? stop.x + stop.width : orb.x + orb.width) + 10
        y: orb.y + (orb.height - height) / 2
        width: tooltipText.implicitWidth + 16
        height: tooltipText.implicitHeight + 8
        radius: 5
        color: "#f22c2c2e"
        border.color: root.hairline
        border.width: 1
        visible: root.tooltipReady && orbArea.containsMouse && !orbArea.pressed

        Text {
            id: tooltipText
            objectName: "orbTooltipText"
            anchors.centerIn: parent
            text: root.stateName
            color: root.primaryText
            font.pixelSize: 12
        }
    }
}
