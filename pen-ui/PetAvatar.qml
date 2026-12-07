import QtQuick 2.7

Item {
    id: root

    // Stage geometry compatible with Main.qml (96x116 centered inside 170x118 portrait hero stage)
    width: 96
    height: 116
    implicitWidth: 96
    implicitHeight: 116

    FontLoader {
        id: petFontBold
        source: "file:///usr/share/fonts/notosanssc_bold.otf"
    }
    readonly property string petFontFamily: petFontBold.status === FontLoader.Ready ? petFontBold.name : "sans-serif"

    // ========================================================================
    // Public Interface (100% compatible with pen-ui/Main.qml)
    // ========================================================================
    // States:
    //   "idle"           - Living Gemini Star Crystal (✦) floating + pixel blink + tap (>▽<) bounce
    //   "listening_code" -Radiating pixel soundwaves ((( ✦ ))) + audioLevel scale pulse
    //   "listening_chat" - Lip-sync & progressive pixel soundwave arcs driven by audioLevel
    //   "speaking"       - TTS / voice reply lip-sync + progressive pixel soundwave arcs
    //   "running"        - Translucent cyan geek visor + twinkling pixel code particles
    //   "approval"       - Warm amber-gold star crystal + bobbing pixel '!' alert
    //   "mouse"          - High-speed forward dash + '>' pixel cursor & comet speed-lines
    property string petState: "idle"
    property real audioLevel: 0.0
    property string bubbleText: ""

    signal tapped()

    // ========================================================================
    // Internal Normalization & Pixel Choreography State (Qt 5.9.4 ES5 Safe)
    // ========================================================================
    readonly property real safeAudio: {
        if (isNaN(root.audioLevel)) return 0.0;
        return Math.max(0.0, Math.min(1.0, root.audioLevel));
    }

    readonly property string normState: {
        var s = (root.petState || "idle").toLowerCase();
        if (s === "listening") return "listening_code";
        if (s === "chat" || s === "tts") return "speaking";
        if (s === "working" || s === "coding" || s === "busy") return "running";
        if (s === "idle" || s === "listening_code" || s === "listening_chat" ||
            s === "speaking" || s === "running" || s === "approval" || s === "mouse") {
            return s;
        }
        return "idle";
    }

    property bool isBlinking: false
    property bool isSmiling: false
    property bool isHappyTap: false
    property int actionFrame: 0
    property int talkMouthStep: 0
    property int tapPhraseIndex: 0
    property string transientBubble: ""

    readonly property var tapPhrases: [
        "星核闪耀 ^o^",
        "Gemini 在线!",
        "反重力满格!",
        "随时待命!"
    ]

    function triggerHappy(customMsg) {
        root.isHappyTap = true;
        if (customMsg && customMsg.length > 0) {
            root.transientBubble = customMsg;
        } else {
            root.transientBubble = root.tapPhrases[root.tapPhraseIndex % root.tapPhrases.length];
            root.tapPhraseIndex = (root.tapPhraseIndex + 1) % root.tapPhrases.length;
        }
        happyResetTimer.restart();
        bubbleHideTimer.restart();
        tapBounceAnim.restart();
        sparkleBurstAnim.restart();
    }

    onNormStateChanged: {
        root.actionFrame = 0;
        root.isBlinking = false;
        if (root.normState !== "idle") {
            root.isSmiling = false;
        }
    }

    // Active crisp pixel-art sprite frame selector
    readonly property string currentSprite: {
        if (root.isHappyTap && root.normState === "idle") {
            return "assets/agy_idle_happy.png";
        }
        if (root.normState === "idle") {
            if (root.isBlinking) return "assets/agy_idle_blink.png";
            if (root.isSmiling) return "assets/agy_idle_smile.png";
            return "assets/agy_idle_open.png";
        }
        if (root.normState === "listening_code") {
            if (root.safeAudio >= 0.32) return "assets/agy_code_2.png";
            return (root.actionFrame % 2 === 0) ? "assets/agy_code_1.png" : "assets/agy_code_2.png";
        }
        if (root.normState === "listening_chat" || root.normState === "speaking") {
            if (root.isBlinking) return "assets/agy_talk_blink.png";
            if (root.safeAudio > 0.06) {
                if (root.safeAudio >= 0.36) return "assets/agy_talk_2.png";
                if (root.safeAudio >= 0.14) return "assets/agy_talk_1.png";
                return "assets/agy_talk_0.png";
            }
            if (root.normState === "speaking") {
                var pattern = [1, 2, 1, 0, 2, 1, 2, 0];
                var m = pattern[root.talkMouthStep % pattern.length];
                if (m === 2) return "assets/agy_talk_2.png";
                if (m === 1) return "assets/agy_talk_1.png";
                return "assets/agy_talk_0.png";
            }
            return "assets/agy_talk_1.png";
        }
        if (root.normState === "running") {
            return (root.actionFrame % 2 === 0) ? "assets/agy_run_1.png" : "assets/agy_run_2.png";
        }
        if (root.normState === "approval") {
            return (root.actionFrame % 2 === 0) ? "assets/agy_approval_1.png" : "assets/agy_approval_2.png";
        }
        if (root.normState === "mouse") {
            return (root.actionFrame % 2 === 0) ? "assets/agy_mouse_1.png" : "assets/agy_mouse_2.png";
        }
        return "assets/agy_idle_open.png";
    }

    // ========================================================================
    // Stage Container (Crisp Nearest-Neighbor Pixel Art: smooth: false)
    // ========================================================================
    Item {
        id: stage
        width: 96
        height: 116
        anchors.centerIn: parent
        scale: Math.min(root.width / 96.0, root.height / 116.0)

        // 1. Subtle Ambient Pixel Aura behind Star Core during voice / approval
        Rectangle {
            id: stateAura
            width: 68 + Math.round(root.safeAudio * 20)
            height: width
            radius: width * 0.5
            anchors.centerIn: parent
            anchors.verticalCenterOffset: -2
            visible: root.normState !== "idle" || root.safeAudio > 0.05
            color: {
                if (root.normState === "approval") return "#2EF59E0B";
                if (root.normState === "running") return "#248B5CF6";
                return "#2400B8FC";
            }
            border.width: 1
            border.color: (root.normState === "approval") ? "#55FBBF24" : "#445CE8FF"
        }

        // 2. Anti-Gravity Pixel Floor Halo Ring (smooth: false for crisp pixel blocks)
        Image {
            id: floorHalo
            source: "assets/fx_halo.png"
            width: 64
            height: 20
            anchors.horizontalCenter: parent.horizontalCenter
            y: 96
            smooth: false
            mipmap: false
            visible: root.normState !== "mouse"
            opacity: Math.max(0.32, 0.78 + (bodyRig.floatOffsetY / 12.0))
        }

        // 3. Main Gemini Star Crystal Rig (Integer-rounded pixel-perfect bobbing!)
        Item {
            id: bodyRig
            width: 110
            height: 110
            anchors.horizontalCenter: parent.horizontalCenter

            property real floatOffsetY: 0.0
            property real jumpOffsetY: 0.0

            // Integer pixel rounding keeps pixel-art edges razor sharp during motion
            y: Math.round(1 + floatOffsetY + jumpOffsetY)

            scale: {
                if (root.normState === "listening_code" || root.normState === "listening_chat" || root.normState === "speaking") {
                    return 1.0 + root.safeAudio * 0.08;
                }
                return 1.0;
            }
            Behavior on scale {
                NumberAnimation { duration: 75 }
            }

            // Smooth Anti-Gravity Sine Levitation
            SequentialAnimation on floatOffsetY {
                loops: Animation.Infinite
                running: root.visible
                NumberAnimation {
                    from: -3.0
                    to: 3.0
                    duration: (root.normState === "mouse") ? 560 : 1400
                    easing.type: Easing.InOutSine
                }
                NumberAnimation {
                    from: 3.0
                    to: -3.0
                    duration: (root.normState === "mouse") ? 560 : 1400
                    easing.type: Easing.InOutSine
                }
            }

            // Tap Happy (>▽<) Anti-Gravity Hop
            SequentialAnimation {
                id: tapBounceAnim
                ParallelAnimation {
                    NumberAnimation { target: bodyRig; property: "jumpOffsetY"; from: 0; to: -10; duration: 140; easing.type: Easing.OutQuad }
                    NumberAnimation { target: petImage; property: "scale"; from: 1.0; to: 1.08; duration: 140; easing.type: Easing.OutQuad }
                }
                ParallelAnimation {
                    NumberAnimation { target: bodyRig; property: "jumpOffsetY"; from: -10; to: 0; duration: 180; easing.type: Easing.InQuad }
                    NumberAnimation { target: petImage; property: "scale"; from: 1.08; to: 0.95; duration: 180; easing.type: Easing.InQuad }
                }
                ParallelAnimation {
                    NumberAnimation { target: bodyRig; property: "jumpOffsetY"; from: 0; to: -4; duration: 100; easing.type: Easing.OutQuad }
                    NumberAnimation { target: petImage; property: "scale"; from: 0.95; to: 1.02; duration: 100; easing.type: Easing.OutQuad }
                }
                ParallelAnimation {
                    NumberAnimation { target: bodyRig; property: "jumpOffsetY"; from: -4; to: 0; duration: 110; easing.type: Easing.OutQuad }
                    NumberAnimation { target: petImage; property: "scale"; from: 1.02; to: 1.0; duration: 110; easing.type: Easing.OutQuad }
                }
            }

            // 220x220 PNG -> 110x110 QML Image with smooth: false (exact 2:1 integer texel stride!)
            Image {
                id: petImage
                anchors.fill: parent
                source: root.currentSprite
                fillMode: Image.PreserveAspectFit
                smooth: false
                mipmap: false
            }
        }

        // 4. Tap Celebration Pixel Sparkle Burst
        Item {
            id: sparkleBurstLayer
            anchors.fill: parent
            opacity: 0.0

            Image {
                source: "assets/fx_sparkle.png"
                width: 12; height: 12
                x: 4; y: 16
                smooth: false
                mipmap: false
            }
            Image {
                source: "assets/fx_sparkle.png"
                width: 12; height: 12
                x: 80; y: 14
                smooth: false
                mipmap: false
            }
            Image {
                source: "assets/fx_sparkle.png"
                width: 12; height: 12
                x: 78; y: 78
                smooth: false
                mipmap: false
            }

            SequentialAnimation {
                id: sparkleBurstAnim
                NumberAnimation { target: sparkleBurstLayer; property: "opacity"; from: 0.0; to: 1.0; duration: 90 }
                PauseAnimation { duration: 580 }
                NumberAnimation { target: sparkleBurstLayer; property: "opacity"; from: 1.0; to: 0.0; duration: 240 }
            }
        }

        // 5. Interactive Tap Micro-Pill Bubble
        Rectangle {
            id: topPill
            readonly property string displayMsg: {
                if (root.bubbleText && root.bubbleText.length > 0) return root.bubbleText;
                if (root.transientBubble.length > 0) return root.transientBubble;
                return "";
            }
            visible: displayMsg.length > 0
            opacity: visible ? 0.96 : 0.0
            height: 16
            width: Math.min(96, Math.max(46, pillLabel.implicitWidth + 12))
            radius: 8
            anchors.horizontalCenter: parent.horizontalCenter
            y: 0
            color: "#EB0D121E"
            border.width: 1
            border.color: "#5CE8FF"

            Text {
                id: pillLabel
                anchors.centerIn: parent
                text: topPill.displayMsg
                font.family: root.petFontFamily
                font.pixelSize: 9
                font.bold: true
                color: "#F2FDFF"
            }
        }
    }

    // ========================================================================
    // Deterministic Pixel Animation Timers
    // ========================================================================

    Timer {
        id: blinkTriggerTimer
        interval: 3100
        repeat: true
        running: root.visible && (root.normState === "idle" || root.normState === "listening_chat" || root.normState === "speaking") && !root.isHappyTap
        onTriggered: {
            root.isBlinking = true;
            blinkCloseTimer.restart();
            interval = 2400 + Math.floor(Math.random() * 2700);
        }
    }

    Timer {
        id: blinkCloseTimer
        interval: 140
        repeat: false
        onTriggered: {
            root.isBlinking = false;
        }
    }

    Timer {
        id: idleSmileTriggerTimer
        interval: 7500
        repeat: true
        running: root.visible && root.normState === "idle" && !root.isHappyTap
        onTriggered: {
            root.isSmiling = true;
            idleSmileHoldTimer.restart();
            interval = 7000 + Math.floor(Math.random() * 3500);
        }
    }

    Timer {
        id: idleSmileHoldTimer
        interval: 1400
        repeat: false
        onTriggered: {
            root.isSmiling = false;
        }
    }

    Timer {
        id: actionFrameTimer
        interval: {
            if (root.normState === "mouse") return 115;
            if (root.normState === "running") return 260;
            if (root.normState === "listening_code") return 220;
            if (root.normState === "approval") return 360;
            return 250;
        }
        repeat: true
        running: root.visible && (root.normState === "running" || root.normState === "mouse" || root.normState === "listening_code" || root.normState === "approval")
        onTriggered: {
            root.actionFrame = (root.actionFrame + 1) % 1000;
        }
    }

    Timer {
        id: talkCadenceTimer
        interval: 130
        repeat: true
        running: root.visible && root.normState === "speaking"
        onTriggered: {
            root.talkMouthStep = (root.talkMouthStep + 1) % 8;
        }
    }

    Timer {
        id: happyResetTimer
        interval: 1150
        repeat: false
        onTriggered: {
            root.isHappyTap = false;
        }
    }

    Timer {
        id: bubbleHideTimer
        interval: 1600
        repeat: false
        onTriggered: {
            root.transientBubble = "";
        }
    }

    // ========================================================================
    // Touch / Click Interaction Area
    // ========================================================================
    MouseArea {
        id: hitArea
        anchors.fill: parent
        onClicked: {
            root.triggerHappy("");
            root.tapped();
        }
    }
}
