import QtQuick 2.7
import QtWebSockets 1.0

Rectangle {
    id: root
    // Outer Wayland surface matches Weston transform=270 (320x170) without touching weston.ini
    width: 320
    height: 170
    visible: true
    color: "#06070A"

    // 90 aligns UI top with the gunmetal speaker/Type-C end under Weston transform=270.
    property int portraitRotation: 90

    // ========================================================================
    // Embedded System Fonts (/usr/share/fonts on TR205; graceful fallback on PC)
    // ========================================================================
    FontLoader { id: fontSansReg; source: "file:///usr/share/fonts/notosanssc_regular.otf" }
    FontLoader { id: fontSansBold; source: "file:///usr/share/fonts/notosanssc_bold.otf" }
    FontLoader { id: fontNumBold; source: "file:///usr/share/fonts/gilroy_bold.otf" }

    readonly property string familySans: fontSansReg.status === FontLoader.Ready ? fontSansReg.name : "sans-serif"
    readonly property string familyBold: fontSansBold.status === FontLoader.Ready ? fontSansBold.name : familySans
    readonly property string familyNum: fontNumBold.status === FontLoader.Ready ? fontNumBold.name : familyBold

    // ========================================================================
    // Palette — Darkroom Obsidian (#06070A) / Ice Platinum / Film Copper / Electric Blue
    // ========================================================================
    readonly property color colBg: "#06070A"
    readonly property color colCard: "#12151C"
    readonly property color colCardHi: "#181D27"
    readonly property color colCardBorder: "#202736"
    readonly property color colPlatinum: "#E6ECF5"
    readonly property color colMuted: "#7E8A9E"
    readonly property color colCopper: "#E08B4F"
    readonly property color colCopperLight: "#F4B881"
    readonly property color colCopperBg: "#1F1610"
    readonly property color colCyan: "#00B8FC"
    readonly property color colCyanLight: "#7AD8FF"
    readonly property color colCyanBg: "#0D1E2B"
    readonly property color colEmerald: "#2ECC8F"
    readonly property color colEmeraldBg: "#123326"
    readonly property color colCoral: "#EB5757"
    readonly property color colCoralBg: "#381519"
    readonly property color colAmber: "#F5B841"

    readonly property var pageTitles: ["全览", "桌宠", "额度", "对话", "专注", "设置"]

    // ========================================================================
    // Live Reactive State (synced via ws://127.0.0.1:18765)
    // ========================================================================
    property bool wsOnline: false
    property bool hostConnected: false
    property string transportKind: "offline"
    property string hostAddr: ""
    property int batteryPct: 100
    property bool batteryCharging: false
    property bool _chargingInited: false
    property bool chargeToastVisible: false
    property int volumePct: 80
    property int brightnessPct: 80
    property string wifiSsid: ""
    property string wifiIp: ""
    property bool btEnabled: true
    property string btMac: ""
    property string notifyOnComplete: "off"
    property string notifyOnApproval: "tts"
    property string wandMode: "code_input"
    property bool mouseActive: false
    property bool ttsSpeaking: false
    property string agentStatus: "idle"
    property string modelName: "gemini-4-neon"
    property int quotaPct: 100
    property string quotaLabel: "VOL+写码 · VOL-对话 · 压笔尖笔鼠"
    property string focusText: "小反待命中 · 按住音量+开始写码"
    property string lastText: "Vibe Coding 魔棒已就绪"
    property string queuedText: ""
    property string conversationTitle: ""
    property var quotaGroups: []
    property var conversations: []
    property bool recording: false
    property real rmsLevel: 0.0
    property int recMs: 0
    property var approvalObj: null
    property real wavePhase: 0.0
    property real speakAnimLevel: 0.48
    property bool poweroffArmed: false
    property bool screenOn: true
    property int powerHoldStage: 0

    // Subpage state ("", "wifi", "bt") + mini soft keyboard state
    property string subPage: ""
    property bool wifiScanning: false
    property var wifiNetworks: []
    property string wifiStatusMsg: ""
    property string wifiPwdTargetSsid: ""
    property string wifiPwdInput: ""
    property int kbMode: 0 // 0=abc, 1=ABC, 2=123
    property bool btScanning: false
    property var btDevices: []
    property string btStatusMsg: ""

    readonly property var kbKeysLower: [
        "a","b","c","d","e","f","g",
        "h","i","j","k","l","m","n",
        "o","p","q","r","s","t","u",
        "v","w","x","y","z","_","-"
    ]
    readonly property var kbKeysUpper: [
        "A","B","C","D","E","F","G",
        "H","I","J","K","L","M","N",
        "O","P","Q","R","S","T","U",
        "V","W","X","Y","Z",".","@"
    ]
    readonly property var kbKeysNum: [
        "1","2","3","4","5","6","7",
        "8","9","0","!","@","#","$",
        "%","^","&","*","(",")","-",
        "_","+","=",".",",","?","/"
    ]

    function rssiToBars(rssi) {
        if (rssi >= -55) return 4;
        if (rssi >= -67) return 3;
        if (rssi >= -78) return 2;
        return 1;
    }

    function notifyModeLabel(mode) {
        if (mode === "chime") return "提示音";
        if (mode === "tts") return "语音";
        return "静音";
    }

    readonly property string computedPetState: {
        if (mouseActive) return "mouse";
        if (approvalObj !== null) return "approval";
        if (recording) {
            return wandMode === "agent_chat" ? "listening_chat" : "listening_code";
        }
        if (ttsSpeaking) return "speaking";
        if (agentStatus === "running") return "running";
        return "idle";
    }

    readonly property real computedAudioLevel: {
        if (recording) return rmsLevel;
        if (ttsSpeaking) return speakAnimLevel;
        return 0.0;
    }

    readonly property string activeHeadline: {
        if (recording) {
            var sec = (recMs / 1000.0).toFixed(1) + "s";
            return (wandMode === "agent_chat" ? "正在对话小反 · " : "正在口述写码 · ") + sec;
        }
        if (mouseActive) return "120fps 光学笔鼠已激活";
        if (focusText && focusText.length > 0) return focusText;
        return lastText;
    }

    readonly property string workStatusTitle: {
        if (mouseActive) return "120fps 笔鼠中";
        if (recording) return "语音录流中";
        if (ttsSpeaking) return "语音播报中";
        if (agentStatus === "running") return "Agent 运行中";
        return "待命就绪";
    }

    function quotaColorFor(pct) {
        if (pct < 20) return root.colCoral;
        if (pct < 50) return root.colCopper;
        return root.colEmerald;
    }

    function sendAction(payloadObj) {
        if (ws.status === WebSocket.Open) {
            ws.sendTextMessage(JSON.stringify(payloadObj));
        }
    }

    // ========================================================================
    // WebSocket Client to Local Rust Daemon (vibewandd @ 127.0.0.1:18765)
    // ========================================================================
    WebSocket {
        id: ws
        url: "ws://127.0.0.1:18765"
        active: true

        onStatusChanged: {
            root.wsOnline = (ws.status === WebSocket.Open);
        }

        onTextMessageReceived: {
            try {
                var msg = JSON.parse(message);
                if (!msg || !msg.type) return;

                if (msg.type === "hud_snapshot") {
                    root.hostConnected = !!msg.connected;
                    root.transportKind = msg.transport ? String(msg.transport) : "offline";
                    root.hostAddr = msg.host_addr ? String(msg.host_addr) : "";
                    if (msg.battery !== undefined) root.batteryPct = Number(msg.battery);
                    var prevChg = root.batteryCharging;
                    var nextChg = !!msg.charging;
                    root.batteryCharging = nextChg;
                    if (!root._chargingInited) {
                        root._chargingInited = true;
                    } else if (nextChg && !prevChg) {
                        root.chargeToastVisible = true;
                        chargeToastTimer.restart();
                    } else if (!nextChg) {
                        root.chargeToastVisible = false;
                        chargeToastTimer.stop();
                    }
                    if (msg.volume !== undefined) root.volumePct = Number(msg.volume);
                    if (msg.screen_on !== undefined) root.screenOn = !!msg.screen_on;
                    if (msg.power_hold_stage !== undefined) root.powerHoldStage = Number(msg.power_hold_stage);
                    if (msg.brightness_pct !== undefined) root.brightnessPct = Number(msg.brightness_pct);
                    if (msg.wifi_ssid !== undefined) root.wifiSsid = msg.wifi_ssid ? String(msg.wifi_ssid) : "";
                    if (msg.wifi_ip !== undefined) root.wifiIp = msg.wifi_ip ? String(msg.wifi_ip) : "";
                    if (msg.bt_enabled !== undefined) root.btEnabled = !!msg.bt_enabled;
                    if (msg.bt_mac !== undefined) root.btMac = msg.bt_mac ? String(msg.bt_mac) : "";
                    if (msg.notify_on_complete) root.notifyOnComplete = String(msg.notify_on_complete);
                    if (msg.notify_on_approval) root.notifyOnApproval = String(msg.notify_on_approval);
                    if (msg.mode) root.wandMode = String(msg.mode);
                    root.mouseActive = !!msg.mouse_active;
                    root.ttsSpeaking = !!msg.tts_speaking;
                    if (msg.status) root.agentStatus = String(msg.status);
                    if (msg.model) root.modelName = String(msg.model);
                    if (msg.quota_pct !== undefined) root.quotaPct = Number(msg.quota_pct);
                    if (msg.quota_label) root.quotaLabel = String(msg.quota_label);
                    if (msg.focus) root.focusText = String(msg.focus);
                    if (msg.last_text) root.lastText = String(msg.last_text);
                    if (msg.queued_text !== undefined) root.queuedText = msg.queued_text ? String(msg.queued_text) : "";
                    if (msg.conversation_title !== undefined) root.conversationTitle = msg.conversation_title ? String(msg.conversation_title) : "";
                    if (msg.quota_groups && msg.quota_groups.length !== undefined) root.quotaGroups = msg.quota_groups;
                    if (msg.conversations && msg.conversations.length !== undefined) root.conversations = msg.conversations;
                    root.recording = !!msg.recording;
                    if (msg.rms !== undefined) root.rmsLevel = Number(msg.rms);
                    if (msg.rec_ms !== undefined) root.recMs = Number(msg.rec_ms);
                    root.approvalObj = msg.approval ? msg.approval : null;
                } else if (msg.type === "rms") {
                    root.recording = !!msg.recording;
                    if (msg.rms !== undefined) root.rmsLevel = Number(msg.rms);
                    if (msg.rec_ms !== undefined) root.recMs = Number(msg.rec_ms);
                } else if (msg.type === "wifi_scan_result") {
                    root.wifiScanning = !!msg.scanning;
                    if (msg.networks && msg.networks.length !== undefined) {
                        root.wifiNetworks = msg.networks;
                    }
                } else if (msg.type === "wifi_connect_status") {
                    if (msg.message !== undefined) root.wifiStatusMsg = String(msg.message);
                } else if (msg.type === "bt_scan_result") {
                    root.btScanning = !!msg.scanning;
                    if (msg.devices && msg.devices.length !== undefined) {
                        root.btDevices = msg.devices;
                    }
                } else if (msg.type === "bt_connect_status") {
                    if (msg.message !== undefined) root.btStatusMsg = String(msg.message);
                }
            } catch (e) {
                console.log("WS JSON parse err:", e);
            }
        }
    }

    // Auto-reconnect WebSocket
    Timer {
        interval: 1200
        running: true
        repeat: true
        onTriggered: {
            if (ws.status === WebSocket.Closed || ws.status === WebSocket.Error) {
                ws.active = false;
                ws.active = true;
            }
        }
    }

    // Two-tap poweroff safety auto-disarm timer (3s)
    Timer {
        id: poweroffDisarmTimer
        interval: 3000
        repeat: false
        onTriggered: root.poweroffArmed = false
    }

    // Continuous smooth animation phase driver
    Timer {
        interval: 70
        running: true
        repeat: true
        onTriggered: {
            var step = (root.recording || root.ttsSpeaking) ? 0.42 : 0.14;
            root.wavePhase = (root.wavePhase + step) % 62.8318;
            if (root.ttsSpeaking) {
                root.speakAnimLevel = 0.34 + 0.46 * Math.abs(Math.sin(root.wavePhase * 1.4));
            }
        }
    }

    // ========================================================================
    // PORTRAIT CONTAINER (170 × 320 rotated inside 320 × 170 Weston canvas)
    // ========================================================================
    Rectangle {
        id: portraitRoot
        width: 170
        height: 320
        anchors.centerIn: parent
        rotation: root.portraitRotation
        color: root.colBg
        clip: true

        // Outer state border frame during Approval or Optical Pen Mouse mode
        Rectangle {
            anchors.fill: parent
            color: "transparent"
            border.width: root.approvalObj !== null ? 2 : (root.mouseActive ? 2 : 0)
            border.color: root.approvalObj !== null ? root.colCopper : root.colCyan
            z: 100
        }

        // ====================================================================
        // PERSISTENT MINIMAL TOP STATUS BAR (y: 0..24)
        // ====================================================================
        Rectangle {
            id: topBar
            x: 0
            y: 0
            width: 170
            height: 24
            color: "#090B10"
            z: 95

            Rectangle {
                anchors.bottom: parent.bottom
                width: parent.width
                height: 1
                color: "#181E2B"
            }

            // Left: Connection status dot + Active Card Title
            Row {
                x: 8
                anchors.verticalCenter: parent.verticalCenter
                spacing: 5

                Rectangle {
                    width: 6
                    height: 6
                    radius: 3
                    anchors.verticalCenter: parent.verticalCenter
                    color: root.hostConnected ? root.colEmerald : root.colCoral
                }

                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    font.family: root.familyBold
                    font.pixelSize: 10
                    font.bold: true
                    color: root.colPlatinum
                    text: root.approvalObj !== null
                          ? "安全审批"
                          : (root.subPage === "wifi"
                             ? "Wi-Fi"
                             : (root.subPage === "bt"
                                ? "蓝牙"
                                : (root.subPage === "notify"
                                   ? "提示音"
                                   : root.pageTitles[Math.max(0, Math.min(5, cardPager.currentIndex))])))
                }

                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    font.family: root.familyNum
                    font.pixelSize: 8
                    color: root.colMuted
                    text: root.hostConnected
                          ? (root.transportKind === "bt" ? "BT" : (root.transportKind === "usb" ? "USB" : "Wi-Fi"))
                          : "离线"
                }
            }

            // Right: Real Battery % + Crisp Animated Charging Lightning & Flowing Wave
            Row {
                anchors.right: parent.right
                anchors.rightMargin: 7
                anchors.verticalCenter: parent.verticalCenter
                spacing: 3

                Canvas {
                    id: topChargeBolt
                    width: 7
                    height: 10
                    visible: root.batteryCharging
                    anchors.verticalCenter: parent.verticalCenter
                    onPaint: {
                        var ctx = getContext("2d");
                        ctx.clearRect(0, 0, width, height);
                        ctx.fillStyle = "#3EF5A6";
                        ctx.beginPath();
                        ctx.moveTo(4.6, 0.3);
                        ctx.lineTo(0.8, 5.5);
                        ctx.lineTo(3.5, 5.5);
                        ctx.lineTo(2.4, 9.7);
                        ctx.lineTo(6.4, 4.4);
                        ctx.lineTo(3.8, 4.4);
                        ctx.closePath();
                        ctx.fill();
                    }
                    Component.onCompleted: requestPaint()
                    onVisibleChanged: if (visible) requestPaint()

                    SequentialAnimation on opacity {
                        loops: Animation.Infinite
                        running: root.batteryCharging
                        NumberAnimation { from: 0.42; to: 1.0; duration: 680; easing.type: Easing.InOutSine }
                        NumberAnimation { from: 1.0; to: 0.42; duration: 680; easing.type: Easing.InOutSine }
                    }
                }

                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    font.family: root.familyNum
                    font.pixelSize: 9
                    font.bold: true
                    color: root.batteryCharging ? "#3EF5A6" : (root.batteryPct <= 15 ? root.colCoral : root.colPlatinum)
                    text: String(root.batteryPct) + "%"
                }

                Item {
                    width: 20
                    height: 10
                    anchors.verticalCenter: parent.verticalCenter

                    Rectangle {
                        x: 0
                        y: 0
                        width: 18
                        height: 10
                        radius: 2
                        color: root.batteryCharging ? "#122B22" : "transparent"
                        border.width: 1
                        border.color: root.batteryCharging ? "#3EF5A6" : "#9AA8BE"

                        Item {
                            x: 2
                            y: 2
                            width: 14
                            height: 6
                            clip: true

                            Rectangle {
                                x: 0
                                y: 0
                                width: Math.max(2, Math.round(14 * (Math.max(0, Math.min(100, root.batteryPct)) / 100.0)))
                                height: 6
                                radius: 1
                                color: root.batteryCharging
                                       ? "#1FD68B"
                                       : (root.batteryPct <= 15 ? root.colCoral : "#4ED6A5")

                                SequentialAnimation on opacity {
                                    loops: Animation.Infinite
                                    running: root.batteryCharging
                                    NumberAnimation { from: 0.72; to: 1.0; duration: 680; easing.type: Easing.InOutSine }
                                    NumberAnimation { from: 1.0; to: 0.72; duration: 680; easing.type: Easing.InOutSine }
                                }
                            }

                            Rectangle {
                                visible: root.batteryCharging
                                y: 0
                                width: 6
                                height: 6
                                radius: 2
                                color: "#C8FFE8"
                                opacity: 0.85

                                SequentialAnimation on x {
                                    loops: Animation.Infinite
                                    running: root.batteryCharging
                                    NumberAnimation { from: -6; to: 15; duration: 1050; easing.type: Easing.InOutQuad }
                                    PauseAnimation { duration: 280 }
                                }
                            }
                        }
                    }

                    Rectangle {
                        x: 18
                        y: 3
                        width: 2
                        height: 4
                        radius: 1
                        color: root.batteryCharging ? "#3EF5A6" : "#9AA8BE"
                    }
                }
            }
        }

        // Plug-In Charging Toast Pill (auto-dismisses after 2.6s)
        Rectangle {
            id: chargeToastPill
            z: 88
            y: 28
            anchors.horizontalCenter: parent.horizontalCenter
            width: 118
            height: 24
            radius: 12
            color: "#E60A221A"
            border.width: 1
            border.color: "#3EF5A6"
            opacity: root.chargeToastVisible ? 1.0 : 0.0
            visible: opacity > 0.01

            Behavior on opacity {
                NumberAnimation { duration: 220 }
            }

            Timer {
                id: chargeToastTimer
                interval: 2600
                repeat: false
                onTriggered: root.chargeToastVisible = false
            }

            Row {
                anchors.centerIn: parent
                spacing: 5

                Canvas {
                    width: 8
                    height: 11
                    anchors.verticalCenter: parent.verticalCenter
                    onPaint: {
                        var ctx = getContext("2d");
                        ctx.clearRect(0, 0, width, height);
                        ctx.fillStyle = "#3EF5A6";
                        ctx.beginPath();
                        ctx.moveTo(5.2, 0.3);
                        ctx.lineTo(0.8, 6.1);
                        ctx.lineTo(3.9, 6.1);
                        ctx.lineTo(2.7, 10.7);
                        ctx.lineTo(7.3, 4.9);
                        ctx.lineTo(4.3, 4.9);
                        ctx.closePath();
                        ctx.fill();
                    }
                    Component.onCompleted: requestPaint()
                }

                Text {
                    anchors.verticalCenter: parent.verticalCenter
                    font.family: root.familyBold
                    font.pixelSize: 10
                    font.bold: true
                    color: "#D9FFF0"
                    text: "正在充电 " + String(root.batteryPct) + "%"
                }
            }
        }

        // ====================================================================
        // MAIN 6-CARD HORIZONTAL SWIPEABLE LISTVIEW (circular wrap-around!)
        // ====================================================================
        ListView {
            id: cardPager
            x: 0
            y: 24
            width: 170
            height: 282
            clip: true
            orientation: ListView.Horizontal
            snapMode: ListView.SnapOneItem
            highlightRangeMode: ListView.StrictlyEnforceRange
            boundsBehavior: Flickable.DragOverBounds
            flickDeceleration: 3200
            maximumFlickVelocity: 1800
            cacheBuffer: 170 * 6
            interactive: root.approvalObj === null && root.subPage === ""
            model: 6

            onDragEnded: {
                if (currentIndex === 5 && contentX > 5 * width + 20) {
                    currentIndex = 0;
                    positionViewAtIndex(0, ListView.Beginning);
                } else if (currentIndex === 0 && contentX < -20) {
                    currentIndex = 5;
                    positionViewAtIndex(5, ListView.Beginning);
                }
            }

            delegate: Item {
                width: 170
                height: 282

                Loader {
                    anchors.fill: parent
                    sourceComponent: {
                        if (index === 0) return cardOverviewComp;
                        if (index === 1) return cardMascotComp;
                        if (index === 2) return cardQuotaComp;
                        if (index === 3) return cardConversationsComp;
                        if (index === 4) return cardWorkComp;
                        return cardSettingsComp;
                    }
                }
            }
        }

        // ====================================================================
        // PERSISTENT 6-DOT PAGE INDICATOR (y: 308..318)
        // ====================================================================
        Row {
            id: pageDots
            anchors.horizontalCenter: parent.horizontalCenter
            y: 310
            height: 6
            spacing: 5
            z: 70
            visible: root.approvalObj === null && root.subPage === ""

            Repeater {
                model: 6
                Rectangle {
                    width: cardPager.currentIndex === index ? 14 : 5
                    height: 4
                    radius: 2
                    anchors.verticalCenter: parent.verticalCenter
                    color: cardPager.currentIndex === index ? root.colCyan : "#343E52"
                    Behavior on width { NumberAnimation { duration: 150 } }

                    MouseArea {
                        anchors.fill: parent
                        anchors.margins: -4
                        onClicked: cardPager.currentIndex = index
                    }
                }
            }
        }

        // ====================================================================
        // SUBPAGE A: WI-FI SCAN & CONNECT (z: 82)
        // ====================================================================
        Rectangle {
            id: wifiSubPage
            x: 0
            y: 24
            width: 170
            height: 296
            color: root.colBg
            visible: root.subPage === "wifi" && root.approvalObj === null
            z: 82

            // Subpage Header: [< 返回] + [扫描]
            Rectangle {
                x: 0
                y: 0
                width: 170
                height: 30
                color: "#0C1018"

                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width
                    height: 1
                    color: "#1B2230"
                }

                Rectangle {
                    x: 6
                    y: 4
                    width: 52
                    height: 22
                    radius: 6
                    color: wifiBackTouch.pressed ? "#263042" : root.colCardHi
                    border.width: 1
                    border.color: "#323F57"

                    Text {
                        anchors.centerIn: parent
                        font.family: root.familyBold
                        font.pixelSize: 9
                        font.bold: true
                        color: root.colPlatinum
                        text: "< 返回"
                    }

                    MouseArea {
                        id: wifiBackTouch
                        anchors.fill: parent
                        onClicked: {
                            root.wifiPwdTargetSsid = "";
                            root.wifiPwdInput = "";
                            root.subPage = "";
                        }
                    }
                }

                Rectangle {
                    anchors.right: parent.right
                    anchors.rightMargin: 6
                    y: 4
                    width: 54
                    height: 22
                    radius: 6
                    color: wifiScanBtnTouch.pressed ? "#183B57" : "#0F2436"
                    border.width: 1
                    border.color: root.colCyan

                    Text {
                        anchors.centerIn: parent
                        font.family: root.familyBold
                        font.pixelSize: 9
                        font.bold: true
                        color: root.colCyanLight
                        text: root.wifiScanning ? "扫描中" : "扫描"
                    }

                    MouseArea {
                        id: wifiScanBtnTouch
                        anchors.fill: parent
                        onClicked: {
                            if (!root.wifiScanning) root.sendAction({ action: "wifi_scan" });
                        }
                    }
                }
            }

            // Connection Status Strip
            Rectangle {
                id: wifiStatusBanner
                x: 6
                y: 34
                width: 158
                height: 22
                radius: 6
                color: "#0E1C2A"
                border.width: 1
                border.color: "#223952"
                visible: root.wifiStatusMsg.length > 0

                Text {
                    x: 7
                    width: 144
                    anchors.verticalCenter: parent.verticalCenter
                    elide: Text.ElideRight
                    font.family: root.familySans
                    font.pixelSize: 8
                    color: "#CBE6FF"
                    text: root.wifiStatusMsg
                }
            }

            // Scanned & Saved Networks List
            ListView {
                x: 6
                y: wifiStatusBanner.visible ? 60 : 35
                width: 158
                height: wifiStatusBanner.visible ? 230 : 255
                clip: true
                spacing: 5
                boundsBehavior: Flickable.StopAtBounds
                model: root.wifiNetworks.length

                delegate: Rectangle {
                    property var net: root.wifiNetworks[index]
                    property string nSsid: net && net.ssid ? String(net.ssid) : ""
                    property int nRssi: net && net.rssi !== undefined ? Number(net.rssi) : -80
                    property bool nSec: !!(net && net.secured)
                    property int nSaved: net && net.saved_id !== undefined ? Number(net.saved_id) : -1
                    property bool nCur: !!(net && net.current)
                    property int bars: root.rssiToBars(nRssi)

                    width: 158
                    height: 36
                    radius: 7
                    color: netRowTouch.pressed ? "#1C293B" : (nCur ? "#102336" : root.colCard)
                    border.width: 1
                    border.color: nCur ? root.colEmerald : (nSaved >= 0 ? "#24405C" : root.colCardBorder)

                    Column {
                        x: 8
                        anchors.verticalCenter: parent.verticalCenter
                        width: 112
                        spacing: 2

                        Text {
                            width: 112
                            elide: Text.ElideRight
                            font.family: root.familyBold
                            font.pixelSize: 10
                            font.bold: true
                            color: nCur ? "#FFFFFF" : root.colPlatinum
                            text: nSsid
                        }

                        Text {
                            font.family: root.familySans
                            font.pixelSize: 8
                            color: nCur ? root.colEmerald : (nSaved >= 0 ? root.colCyanLight : root.colMuted)
                            text: nCur ? "已连接" : (nSaved >= 0 ? "已保存 · 点按直连" : (nSec ? "加密 · 需密码" : "开放网络"))
                        }
                    }

                    // Pure-QML 4-bar Vector Wi-Fi Signal Strength Meter
                    Row {
                        anchors.right: parent.right
                        anchors.rightMargin: 8
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 2
                        height: 14

                        Repeater {
                            model: 4
                            Rectangle {
                                width: 3
                                height: 4 + index * 3
                                radius: 1
                                anchors.bottom: parent.bottom
                                color: (index < bars)
                                       ? (nCur ? root.colEmerald : root.colCyan)
                                       : "#2A3242"
                            }
                        }
                    }

                    MouseArea {
                        id: netRowTouch
                        anchors.fill: parent
                        onClicked: {
                            if (nSaved >= 0 || !nSec) {
                                root.sendAction({ action: "wifi_connect", ssid: nSsid, password: "", net_id: nSaved });
                            } else {
                                root.wifiPwdTargetSsid = nSsid;
                                root.wifiPwdInput = "";
                                root.kbMode = 0;
                            }
                        }
                    }
                }
            }

            Text {
                anchors.centerIn: parent
                visible: root.wifiNetworks.length === 0
                font.family: root.familySans
                font.pixelSize: 9
                color: root.colMuted
                text: root.wifiScanning ? "正在扫描周边热点..." : "未发现热点，点击扫描重试"
            }

            // Compact Touch Mini Soft Keyboard Modal (z: 86)
            Rectangle {
                id: miniKeyboardOverlay
                anchors.fill: parent
                color: "#07090E"
                visible: root.wifiPwdTargetSsid.length > 0
                z: 86

                Text {
                    x: 8
                    y: 4
                    width: 154
                    elide: Text.ElideRight
                    font.family: root.familyBold
                    font.pixelSize: 9
                    font.bold: true
                    color: root.colCyanLight
                    text: "输入密码: " + root.wifiPwdTargetSsid
                }

                // Clear-text Password Input Box
                Rectangle {
                    x: 7
                    y: 20
                    width: 156
                    height: 26
                    radius: 6
                    color: "#0E131D"
                    border.width: 1
                    border.color: root.colCyan

                    Text {
                        x: 7
                        width: 142
                        anchors.verticalCenter: parent.verticalCenter
                        elide: Text.ElideLeft
                        font.family: root.familyNum
                        font.pixelSize: 11
                        font.bold: true
                        color: "#FFFFFF"
                        text: root.wifiPwdInput + "_"
                    }
                }

                // Action Row: [取消] [退格] [连接]
                Row {
                    x: 7
                    y: 50
                    spacing: 5

                    Rectangle {
                        width: 46
                        height: 26
                        radius: 6
                        color: kbCancelTouch.pressed ? "#3D2024" : root.colCardHi
                        border.width: 1
                        border.color: "#3A4459"

                        Text {
                            anchors.centerIn: parent
                            font.family: root.familyBold
                            font.pixelSize: 9
                            font.bold: true
                            color: root.colPlatinum
                            text: "取消"
                        }

                        MouseArea {
                            id: kbCancelTouch
                            anchors.fill: parent
                            onClicked: {
                                root.wifiPwdTargetSsid = "";
                                root.wifiPwdInput = "";
                            }
                        }
                    }

                    Rectangle {
                        width: 46
                        height: 26
                        radius: 6
                        color: kbBackTouch.pressed ? "#2B364A" : root.colCardHi
                        border.width: 1
                        border.color: "#3A4459"

                        Text {
                            anchors.centerIn: parent
                            font.family: root.familyBold
                            font.pixelSize: 9
                            font.bold: true
                            color: root.colCopperLight
                            text: "退格"
                        }

                        MouseArea {
                            id: kbBackTouch
                            anchors.fill: parent
                            onClicked: {
                                if (root.wifiPwdInput.length > 0) {
                                    root.wifiPwdInput = root.wifiPwdInput.slice(0, root.wifiPwdInput.length - 1);
                                }
                            }
                        }
                    }

                    Rectangle {
                        width: 54
                        height: 26
                        radius: 6
                        color: kbOkTouch.pressed ? "#1B523E" : root.colEmeraldBg
                        border.width: 1
                        border.color: root.colEmerald

                        Text {
                            anchors.centerIn: parent
                            font.family: root.familyBold
                            font.pixelSize: 10
                            font.bold: true
                            color: "#EAFFF6"
                            text: "连接"
                        }

                        MouseArea {
                            id: kbOkTouch
                            anchors.fill: parent
                            onClicked: {
                                var target = root.wifiPwdTargetSsid;
                                var pwd = root.wifiPwdInput;
                                root.wifiPwdTargetSsid = "";
                                root.wifiPwdInput = "";
                                root.sendAction({ action: "wifi_connect", ssid: target, password: pwd, net_id: -1 });
                            }
                        }
                    }
                }

                // Mode Tabs: [abc] [ABC] [123]
                Row {
                    x: 7
                    y: 81
                    spacing: 5

                    Repeater {
                        model: ["abc", "ABC", "123"]
                        Rectangle {
                            width: 48
                            height: 21
                            radius: 5
                            color: root.kbMode === index ? "#12324A" : root.colCard
                            border.width: 1
                            border.color: root.kbMode === index ? root.colCyan : root.colCardBorder

                            Text {
                                anchors.centerIn: parent
                                font.family: root.familyNum
                                font.pixelSize: 9
                                font.bold: true
                                color: root.kbMode === index ? "#FFFFFF" : root.colMuted
                                text: modelData
                            }

                            MouseArea {
                                anchors.fill: parent
                                onClicked: root.kbMode = index
                            }
                        }
                    }
                }

                // 4x7 Touch Key Grid (generous 21x42 keys!)
                Grid {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 107
                    columns: 7
                    columnSpacing: 2
                    rowSpacing: 4

                    Repeater {
                        model: 28
                        Rectangle {
                            property string ch: root.kbMode === 0
                                                ? root.kbKeysLower[index]
                                                : (root.kbMode === 1 ? root.kbKeysUpper[index] : root.kbKeysNum[index])
                            width: 21
                            height: 42
                            radius: 5
                            color: keyTap.pressed ? "#1C496B" : "#151B26"
                            border.width: 1
                            border.color: keyTap.pressed ? root.colCyan : "#273144"

                            Text {
                                anchors.centerIn: parent
                                font.family: root.familyNum
                                font.pixelSize: 12
                                font.bold: true
                                color: "#F0F4FA"
                                text: ch
                            }

                            MouseArea {
                                id: keyTap
                                anchors.fill: parent
                                onClicked: {
                                    if (root.wifiPwdInput.length < 48) {
                                        root.wifiPwdInput = root.wifiPwdInput + ch;
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // ====================================================================
        // SUBPAGE B: BLUETOOTH SCAN & CONNECT (z: 82)
        // ====================================================================
        Rectangle {
            id: btSubPage
            x: 0
            y: 24
            width: 170
            height: 296
            color: root.colBg
            visible: root.subPage === "bt" && root.approvalObj === null
            z: 82

            // Subpage Header: [< 返回] + [开关] + [扫描]
            Rectangle {
                x: 0
                y: 0
                width: 170
                height: 30
                color: "#0C1018"

                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width
                    height: 1
                    color: "#1B2230"
                }

                Rectangle {
                    x: 5
                    y: 4
                    width: 48
                    height: 22
                    radius: 6
                    color: btBackTouch.pressed ? "#263042" : root.colCardHi
                    border.width: 1
                    border.color: "#323F57"

                    Text {
                        anchors.centerIn: parent
                        font.family: root.familyBold
                        font.pixelSize: 9
                        font.bold: true
                        color: root.colPlatinum
                        text: "< 返回"
                    }

                    MouseArea {
                        id: btBackTouch
                        anchors.fill: parent
                        onClicked: root.subPage = ""
                    }
                }

                Rectangle {
                    x: 58
                    y: 4
                    width: 46
                    height: 22
                    radius: 6
                    color: root.btEnabled ? "#113326" : "#222733"
                    border.width: 1
                    border.color: root.btEnabled ? root.colEmerald : "#3B4559"

                    Text {
                        anchors.centerIn: parent
                        font.family: root.familyBold
                        font.pixelSize: 9
                        font.bold: true
                        color: root.btEnabled ? "#EAFFF6" : root.colMuted
                        text: root.btEnabled ? "已开启" : "已关闭"
                    }

                    MouseArea {
                        anchors.fill: parent
                        onClicked: root.sendAction({ action: "bt_toggle", enabled: !root.btEnabled })
                    }
                }

                Rectangle {
                    anchors.right: parent.right
                    anchors.rightMargin: 5
                    y: 4
                    width: 54
                    height: 22
                    radius: 6
                    color: btScanBtnTouch.pressed ? "#183B57" : "#0F2436"
                    border.width: 1
                    border.color: root.colCyan

                    Text {
                        anchors.centerIn: parent
                        font.family: root.familyBold
                        font.pixelSize: 9
                        font.bold: true
                        color: root.colCyanLight
                        text: root.btScanning ? "扫描中" : "扫描"
                    }

                    MouseArea {
                        id: btScanBtnTouch
                        anchors.fill: parent
                        onClicked: {
                            if (!root.btScanning) root.sendAction({ action: "bt_scan" });
                        }
                    }
                }
            }

            // Local Device Info Strip
            Rectangle {
                x: 6
                y: 34
                width: 158
                height: 34
                radius: 7
                color: root.colCard
                border.width: 1
                border.color: root.colCardBorder

                Column {
                    x: 8
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2

                    Text {
                        width: 142
                        elide: Text.ElideRight
                        font.family: root.familyNum
                        font.pixelSize: 9
                        font.bold: true
                        color: root.colPlatinum
                        text: "本机: VibeCodingWand-TR205"
                    }

                    Text {
                        width: 142
                        elide: Text.ElideRight
                        font.family: root.familyNum
                        font.pixelSize: 8
                        color: root.colCyanLight
                        text: "MAC: " + (root.btMac.length > 0 ? root.btMac : "初始化中...")
                    }
                }
            }

            // BT Action Feedback Banner
            Rectangle {
                id: btStatusBanner
                x: 6
                y: 72
                width: 158
                height: 22
                radius: 6
                color: "#0E1C2A"
                border.width: 1
                border.color: "#223952"
                visible: root.btStatusMsg.length > 0

                Text {
                    x: 7
                    width: 144
                    anchors.verticalCenter: parent.verticalCenter
                    elide: Text.ElideRight
                    font.family: root.familySans
                    font.pixelSize: 8
                    color: "#CBE6FF"
                    text: root.btStatusMsg
                }
            }

            // Scanned Bluetooth Devices List
            ListView {
                x: 6
                y: btStatusBanner.visible ? 98 : 73
                width: 158
                height: btStatusBanner.visible ? 192 : 217
                clip: true
                spacing: 5
                boundsBehavior: Flickable.StopAtBounds
                model: root.btDevices.length

                delegate: Rectangle {
                    property var dev: root.btDevices[index]
                    property string dName: dev && dev.name ? String(dev.name) : "未知设备"
                    property string dMac: dev && dev.mac ? String(dev.mac) : ""
                    property bool dCon: !!(dev && dev.connected)

                    width: 158
                    height: 38
                    radius: 7
                    color: btDevTouch.pressed ? "#1C293B" : (dCon ? "#102336" : root.colCard)
                    border.width: 1
                    border.color: dCon ? root.colEmerald : root.colCardBorder

                    Column {
                        x: 8
                        anchors.verticalCenter: parent.verticalCenter
                        width: 108
                        spacing: 2

                        Text {
                            width: 108
                            elide: Text.ElideRight
                            font.family: root.familyBold
                            font.pixelSize: 9
                            font.bold: true
                            color: dCon ? "#FFFFFF" : root.colPlatinum
                            text: dName
                        }

                        Text {
                            width: 108
                            elide: Text.ElideRight
                            font.family: root.familyNum
                            font.pixelSize: 8
                            color: root.colMuted
                            text: dMac
                        }
                    }

                    Rectangle {
                        anchors.right: parent.right
                        anchors.rightMargin: 6
                        anchors.verticalCenter: parent.verticalCenter
                        width: 34
                        height: 20
                        radius: 5
                        color: dCon ? root.colEmeraldBg : "#102638"
                        border.width: 1
                        border.color: dCon ? root.colEmerald : root.colCyan

                        Text {
                            anchors.centerIn: parent
                            font.family: root.familyBold
                            font.pixelSize: 8
                            font.bold: true
                            color: dCon ? "#EAFFF6" : root.colCyanLight
                            text: dCon ? "已连" : "连接"
                        }
                    }

                    MouseArea {
                        id: btDevTouch
                        anchors.fill: parent
                        onClicked: {
                            root.sendAction({ action: "bt_connect_device", mac: dMac, name: dName });
                        }
                    }
                }
            }

            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 168
                visible: root.btDevices.length === 0
                font.family: root.familySans
                font.pixelSize: 9
                color: root.colMuted
                text: root.btScanning ? "正在扫描周边蓝牙设备..." : "点右上角扫描发现周边蓝牙"
            }
        }

        // ====================================================================
        // SUBPAGE C: NOTIFICATION SOUND SETTINGS (z: 82)
        // ====================================================================
        Rectangle {
            id: notifySubPage
            x: 0
            y: 24
            width: 170
            height: 296
            color: root.colBg
            visible: root.subPage === "notify" && root.approvalObj === null
            z: 82

            // Subpage Header: [< 返回] + 提示音设置
            Rectangle {
                x: 0
                y: 0
                width: 170
                height: 30
                color: "#0C1018"

                Rectangle {
                    anchors.bottom: parent.bottom
                    width: parent.width
                    height: 1
                    color: "#1B2230"
                }

                Rectangle {
                    x: 6
                    y: 4
                    width: 52
                    height: 22
                    radius: 6
                    color: notifyBackTouch.pressed ? "#263042" : root.colCardHi
                    border.width: 1
                    border.color: "#323F57"

                    Text {
                        anchors.centerIn: parent
                        font.family: root.familyBold
                        font.pixelSize: 9
                        font.bold: true
                        color: root.colPlatinum
                        text: "< 返回"
                    }

                    MouseArea {
                        id: notifyBackTouch
                        anchors.fill: parent
                        onClicked: root.subPage = ""
                    }
                }

                Text {
                    anchors.right: parent.right
                    anchors.rightMargin: 8
                    anchors.verticalCenter: parent.verticalCenter
                    font.family: root.familyBold
                    font.pixelSize: 9
                    font.bold: true
                    color: root.colMuted
                    text: "双向同步插件"
                }
            }

            Column {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 38
                width: 156
                spacing: 10

                // Section 1: Task Complete Notification
                Rectangle {
                    width: 156
                    height: 92
                    radius: 9
                    color: root.colCard
                    border.width: 1
                    border.color: root.colCardBorder

                    Text {
                        x: 9
                        y: 8
                        font.family: root.familyBold
                        font.pixelSize: 10
                        font.bold: true
                        color: root.colPlatinum
                        text: "任务完成提醒"
                    }

                    Text {
                        anchors.right: parent.right
                        anchors.rightMargin: 9
                        y: 9
                        font.family: root.familyBold
                        font.pixelSize: 8
                        color: root.colCyanLight
                        text: root.notifyModeLabel(root.notifyOnComplete)
                    }

                    Row {
                        x: 8
                        y: 28
                        spacing: 4

                        Repeater {
                            model: [
                                { key: "off", label: "静音" },
                                { key: "chime", label: "提示音" },
                                { key: "tts", label: "语音" }
                            ]

                            Rectangle {
                                property bool active: root.notifyOnComplete === modelData.key
                                width: 44
                                height: 34
                                radius: 7
                                color: active ? "#11314A" : root.colCardHi
                                border.width: active ? 2 : 1
                                border.color: active ? root.colCyan : "#303B50"

                                Text {
                                    anchors.centerIn: parent
                                    font.family: root.familyBold
                                    font.pixelSize: 10
                                    font.bold: true
                                    color: active ? "#FFFFFF" : root.colMuted
                                    text: modelData.label
                                }

                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: {
                                        root.notifyOnComplete = modelData.key;
                                        root.sendAction({
                                            action: "set_notify_settings",
                                            notify_on_complete: modelData.key,
                                            notify_on_approval: root.notifyOnApproval
                                        });
                                    }
                                }
                            }
                        }
                    }

                    Text {
                        x: 9
                        y: 70
                        width: 138
                        elide: Text.ElideRight
                        font.family: root.familySans
                        font.pixelSize: 8
                        color: root.colMuted
                        text: "语音模式播报: 任务已完成"
                    }
                }

                // Section 2: Approval Request Notification
                Rectangle {
                    width: 156
                    height: 92
                    radius: 9
                    color: root.colCard
                    border.width: 1
                    border.color: root.colCardBorder

                    Text {
                        x: 9
                        y: 8
                        font.family: root.familyBold
                        font.pixelSize: 10
                        font.bold: true
                        color: root.colPlatinum
                        text: "需要审批提醒"
                    }

                    Text {
                        anchors.right: parent.right
                        anchors.rightMargin: 9
                        y: 9
                        font.family: root.familyBold
                        font.pixelSize: 8
                        color: root.colCopperLight
                        text: root.notifyModeLabel(root.notifyOnApproval)
                    }

                    Row {
                        x: 8
                        y: 28
                        spacing: 4

                        Repeater {
                            model: [
                                { key: "off", label: "静音" },
                                { key: "chime", label: "提示音" },
                                { key: "tts", label: "语音" }
                            ]

                            Rectangle {
                                property bool active: root.notifyOnApproval === modelData.key
                                width: 44
                                height: 34
                                radius: 7
                                color: active ? "#2B1B11" : root.colCardHi
                                border.width: active ? 2 : 1
                                border.color: active ? root.colCopper : "#303B50"

                                Text {
                                    anchors.centerIn: parent
                                    font.family: root.familyBold
                                    font.pixelSize: 10
                                    font.bold: true
                                    color: active ? "#FFFFFF" : root.colMuted
                                    text: modelData.label
                                }

                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: {
                                        root.notifyOnApproval = modelData.key;
                                        root.sendAction({
                                            action: "set_notify_settings",
                                            notify_on_complete: root.notifyOnComplete,
                                            notify_on_approval: modelData.key
                                        });
                                    }
                                }
                            }
                        }
                    }

                    Text {
                        x: 9
                        y: 70
                        width: 138
                        elide: Text.ElideRight
                        font.family: root.familySans
                        font.pixelSize: 8
                        color: root.colMuted
                        text: "语音模式播报: 请审批"
                    }
                }

                Text {
                    width: 156
                    horizontalAlignment: Text.AlignHCenter
                    font.family: root.familySans
                    font.pixelSize: 8
                    color: "#5C687D"
                    text: "切至提示音可即刻试听和弦"
                }
            }
        }

        // ====================================================================
        // TOP-LAYER FULL-SCREEN APPROVAL OVERLAY (overrides ALL 6 cards!)
        // ====================================================================
        Rectangle {
            id: approvalOverlay
            x: 0
            y: 24
            width: 170
            height: 296
            color: "#090A0F"
            visible: root.approvalObj !== null
            z: 90

            // Countdown header capsule
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 6
                width: 154
                height: 24
                radius: 12
                color: "#2A1811"
                border.width: 1
                border.color: root.colCopper

                Row {
                    anchors.centerIn: parent
                    spacing: 6

                    Rectangle {
                        width: 6
                        height: 6
                        radius: 1
                        rotation: 45
                        anchors.verticalCenter: parent.verticalCenter
                        color: root.colAmber
                    }

                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        font.family: root.familyBold
                        font.pixelSize: 10
                        font.bold: true
                        color: root.colCopperLight
                        text: {
                            var rem = root.approvalObj && root.approvalObj.remaining !== undefined
                                      ? String(root.approvalObj.remaining) : "45";
                            return "命令待审批 · " + rem + "s";
                        }
                    }
                }
            }

            // Agy Mascot in "approval" pose holding warning sign
            Item {
                x: 0
                y: 34
                width: 170
                height: 102

                Loader {
                    id: approvalPetLoader
                    anchors.centerIn: parent
                    width: 96
                    height: 116
                    scale: 0.86
                    active: root.approvalObj !== null
                    source: "PetAvatar.qml"
                    onLoaded: {
                        if (item) {
                            item.petState = Qt.binding(function() { return "approval"; });
                            item.audioLevel = Qt.binding(function() { return root.computedAudioLevel; });
                        }
                    }
                }
            }

            // Command card + Pure-QML vector [批准] & [拒绝] buttons
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 138
                width: 158
                height: 152
                radius: 10
                color: "#151218"
                border.width: 2
                border.color: root.colCopper

                Text {
                    x: 8
                    y: 7
                    width: 142
                    elide: Text.ElideRight
                    font.family: root.familyBold
                    font.pixelSize: 10
                    font.bold: true
                    color: root.colCopperLight
                    text: (root.approvalObj && root.approvalObj.tool ? String(root.approvalObj.tool) : "run_command")
                          + " · "
                          + (root.approvalObj && root.approvalObj.summary ? String(root.approvalObj.summary) : "请求授权")
                }

                Rectangle {
                    x: 7
                    y: 24
                    width: 144
                    height: 76
                    radius: 6
                    color: "#090B10"
                    border.width: 1
                    border.color: "#283042"

                    Text {
                        anchors.fill: parent
                        anchors.margins: 6
                        wrapMode: Text.WrapAnywhere
                        elide: Text.ElideRight
                        maximumLineCount: 4
                        lineHeight: 1.15
                        font.family: root.familyNum
                        font.pixelSize: 9
                        color: "#E2EAF7"
                        text: root.approvalObj && root.approvalObj.command && String(root.approvalObj.command).length > 0
                              ? String(root.approvalObj.command)
                              : (root.approvalObj && root.approvalObj.summary ? String(root.approvalObj.summary) : "")
                    }
                }

                Row {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 106
                    spacing: 6

                    Rectangle {
                        width: 69
                        height: 39
                        radius: 7
                        color: allowTouch.pressed ? "#1E5640" : root.colEmeraldBg
                        border.width: 2
                        border.color: root.colEmerald

                        Row {
                            anchors.centerIn: parent
                            spacing: 5

                            Canvas {
                                width: 12
                                height: 12
                                anchors.verticalCenter: parent.verticalCenter
                                onPaint: {
                                    var ctx = getContext("2d");
                                    ctx.clearRect(0, 0, width, height);
                                    ctx.strokeStyle = "#EAFFF6";
                                    ctx.lineWidth = 2.2;
                                    ctx.lineCap = "round";
                                    ctx.lineJoin = "round";
                                    ctx.beginPath();
                                    ctx.moveTo(1.5, 6.2);
                                    ctx.lineTo(4.8, 9.6);
                                    ctx.lineTo(10.5, 2.6);
                                    ctx.stroke();
                                }
                            }

                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                font.family: root.familyBold
                                font.pixelSize: 12
                                font.bold: true
                                color: "#EAFFF6"
                                text: "批准"
                            }
                        }

                        MouseArea {
                            id: allowTouch
                            anchors.fill: parent
                            onClicked: {
                                var aid = root.approvalObj && root.approvalObj.id ? String(root.approvalObj.id) : "";
                                root.sendAction({ action: "approval_reply", id: aid, decision: "allow" });
                            }
                        }
                    }

                    Rectangle {
                        width: 69
                        height: 39
                        radius: 7
                        color: denyTouch.pressed ? "#591E25" : root.colCoralBg
                        border.width: 2
                        border.color: root.colCoral

                        Row {
                            anchors.centerIn: parent
                            spacing: 5

                            Canvas {
                                width: 11
                                height: 11
                                anchors.verticalCenter: parent.verticalCenter
                                onPaint: {
                                    var ctx = getContext("2d");
                                    ctx.clearRect(0, 0, width, height);
                                    ctx.strokeStyle = "#FFECEE";
                                    ctx.lineWidth = 2.2;
                                    ctx.lineCap = "round";
                                    ctx.beginPath();
                                    ctx.moveTo(2.0, 2.0);
                                    ctx.lineTo(9.0, 9.0);
                                    ctx.moveTo(9.0, 2.0);
                                    ctx.lineTo(2.0, 9.0);
                                    ctx.stroke();
                                }
                            }

                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                font.family: root.familyBold
                                font.pixelSize: 12
                                font.bold: true
                                color: "#FFECEE"
                                text: "拒绝"
                            }
                        }

                        MouseArea {
                            id: denyTouch
                            anchors.fill: parent
                            onClicked: {
                                var aid = root.approvalObj && root.approvalObj.id ? String(root.approvalObj.id) : "";
                                root.sendAction({ action: "approval_reply", id: aid, decision: "deny" });
                            }
                        }
                    }
                }
            }
        }

        // ====================================================================
        // POWER-KEY LONG-PRESS COUNTDOWN OVERLAY (2.5s HOLD -> POWEROFF)
        // ====================================================================
        Rectangle {
            id: powerHoldOverlay
            anchors.fill: parent
            color: "#E806080D"
            visible: root.powerHoldStage > 0
            z: 9990

            MouseArea {
                anchors.fill: parent
            }

            Rectangle {
                anchors.centerIn: parent
                width: 148
                height: 112
                radius: 12
                color: "#111622"
                border.width: 2
                border.color: root.colCoral

                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 22
                    font.family: root.familyBold
                    font.pixelSize: 13
                    font.bold: true
                    color: "#FFFFFF"
                    text: root.powerHoldStage >= 3
                          ? "正在安全关机..."
                          : (root.powerHoldStage >= 2 ? "继续长按关机 (1s)" : "继续长按关机 (2s)")
                }

                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 52
                    width: 116
                    height: 8
                    radius: 4
                    color: "#26161B"

                    Rectangle {
                        height: parent.height
                        radius: 4
                        color: root.colCoral
                        width: root.powerHoldStage >= 3
                               ? 116
                               : (root.powerHoldStage >= 2 ? 78 : 38)
                    }
                }

                Text {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 74
                    font.family: root.familySans
                    font.pixelSize: 10
                    color: root.powerHoldStage >= 3 ? root.colCoral : root.colMuted
                    text: root.powerHoldStage >= 3 ? "正在同步并关闭电源" : "松手取消"
                }
            }
        }

        // ====================================================================
        // SCREEN-OFF TOUCH SHIELD (Swallows all pocket/accidental touches)
        // ====================================================================
        Rectangle {
            id: screenOffShield
            anchors.fill: parent
            color: "#000000"
            visible: !root.screenOn
            z: 9999

            MouseArea {
                anchors.fill: parent
            }
        }
    }

    // ========================================================================
    // REUSABLE QUEUED-MESSAGES DUAL-BUTTON CARD COMPONENT
    // ========================================================================
    Component {
        id: queuedCardComp

        Rectangle {
            width: 156
            height: 62
            radius: 10
            color: "#0C1926"
            border.width: 1
            border.color: root.colCyan

            Row {
                x: 8
                y: 6
                width: 140
                spacing: 5

                Rectangle {
                    width: 5
                    height: 5
                    radius: 3
                    anchors.verticalCenter: parent.verticalCenter
                    color: root.colCyan
                }

                Text {
                    width: 130
                    elide: Text.ElideRight
                    font.family: root.familyBold
                    font.pixelSize: 9
                    font.bold: true
                    color: "#D8EEFF"
                    text: "排队中: " + root.queuedText
                }
            }

            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 23
                spacing: 6

                Rectangle {
                    width: 86
                    height: 33
                    radius: 7
                    color: qSendTouch.pressed ? "#0088C2" : "#0F3857"
                    border.width: 2
                    border.color: root.colCyan

                    Row {
                        anchors.centerIn: parent
                        spacing: 4

                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            font.family: root.familyBold
                            font.pixelSize: 10
                            font.bold: true
                            color: "#FFFFFF"
                            text: "插队发送"
                        }

                        Canvas {
                            width: 10
                            height: 10
                            anchors.verticalCenter: parent.verticalCenter
                            onPaint: {
                                var ctx = getContext("2d");
                                ctx.clearRect(0, 0, width, height);
                                ctx.strokeStyle = "#FFFFFF";
                                ctx.lineWidth = 1.8;
                                ctx.lineCap = "round";
                                ctx.lineJoin = "round";
                                ctx.beginPath();
                                ctx.moveTo(1.2, 5.0);
                                ctx.lineTo(8.5, 5.0);
                                ctx.moveTo(5.5, 2.0);
                                ctx.lineTo(8.6, 5.0);
                                ctx.lineTo(5.5, 8.0);
                                ctx.stroke();
                            }
                        }
                    }

                    MouseArea {
                        id: qSendTouch
                        anchors.fill: parent
                        onClicked: root.sendAction({ action: "send_queued_now" })
                    }
                }

                Rectangle {
                    width: 52
                    height: 33
                    radius: 7
                    color: qDelTouch.pressed ? "#591E25" : root.colCoralBg
                    border.width: 2
                    border.color: root.colCoral

                    Row {
                        anchors.centerIn: parent
                        spacing: 3

                        Canvas {
                            width: 9
                            height: 9
                            anchors.verticalCenter: parent.verticalCenter
                            onPaint: {
                                var ctx = getContext("2d");
                                ctx.clearRect(0, 0, width, height);
                                ctx.strokeStyle = "#FFECEE";
                                ctx.lineWidth = 1.8;
                                ctx.lineCap = "round";
                                ctx.beginPath();
                                ctx.moveTo(1.8, 1.8);
                                ctx.lineTo(7.2, 7.2);
                                ctx.moveTo(7.2, 1.8);
                                ctx.lineTo(1.8, 7.2);
                                ctx.stroke();
                            }
                        }

                        Text {
                            anchors.verticalCenter: parent.verticalCenter
                            font.family: root.familyBold
                            font.pixelSize: 10
                            font.bold: true
                            color: "#FFECEE"
                            text: "删除"
                        }
                    }

                    MouseArea {
                        id: qDelTouch
                        anchors.fill: parent
                        onClicked: root.sendAction({ action: "delete_queued_msg" })
                    }
                }
            }
        }
    }

    // ========================================================================
    // CARD 0: 全览模式 (Default Overview)
    // ========================================================================
    Component {
        id: cardOverviewComp

        Item {
            anchors.fill: parent

            // Ambient halo behind Agy
            Rectangle {
                width: 112
                height: 112
                radius: 56
                anchors.horizontalCenter: parent.horizontalCenter
                y: 36
                color: root.mouseActive ? "#0A1B29" : (root.wandMode === "agent_chat" ? "#0B1624" : "#121015")
                opacity: 0.72
            }

            // Mode Capsule (y: 4, h: 22)
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 4
                width: 152
                height: 22
                radius: 11
                color: (root.mouseActive || root.wandMode === "agent_chat") ? root.colCyanBg : root.colCopperBg
                border.width: 1
                border.color: (root.mouseActive || root.wandMode === "agent_chat") ? root.colCyan : root.colCopper

                Row {
                    anchors.centerIn: parent
                    spacing: 6

                    Rectangle {
                        width: (root.mouseActive || root.wandMode === "agent_chat") ? 7 : 6
                        height: width
                        radius: (root.mouseActive || root.wandMode === "agent_chat") ? 3 : 1
                        rotation: (root.mouseActive || root.wandMode === "agent_chat") ? 0 : 45
                        anchors.verticalCenter: parent.verticalCenter
                        color: (root.mouseActive || root.wandMode === "agent_chat") ? root.colCyan : root.colCopper
                    }

                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        font.family: root.familyBold
                        font.pixelSize: 10
                        font.bold: true
                        color: (root.mouseActive || root.wandMode === "agent_chat") ? root.colCyanLight : root.colCopperLight
                        text: {
                            if (root.mouseActive) return "120fps 笔鼠激活";
                            if (root.wandMode === "agent_chat") return "Agent 对话 · 小反";
                            return "魔棒语音 · 小反 Agy";
                        }
                    }
                }

                MouseArea {
                    anchors.fill: parent
                    onClicked: {
                        if (!root.mouseActive) root.sendAction({ action: "toggle_mode" });
                    }
                }
            }

            // Live Conversation Title Bar (y: 29, h: 17)
            Rectangle {
                id: ovConvBar
                anchors.horizontalCenter: parent.horizontalCenter
                y: 29
                width: 156
                height: 17
                radius: 8
                color: "#0D1520"
                border.width: 1
                border.color: "#1F334D"
                visible: root.conversationTitle.length > 0

                Row {
                    x: 7
                    width: 142
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 4

                    Rectangle {
                        width: 4
                        height: 4
                        radius: 2
                        anchors.verticalCenter: parent.verticalCenter
                        color: root.colCyan
                    }

                    Text {
                        width: 134
                        anchors.verticalCenter: parent.verticalCenter
                        elide: Text.ElideRight
                        font.family: root.familyBold
                        font.pixelSize: 9
                        font.bold: true
                        color: "#D8ECFF"
                        text: "当前: " + root.conversationTitle
                    }
                }
            }

            // Center Mascot Stage
            Item {
                x: 0
                y: ovConvBar.visible ? 47 : 30
                width: 170
                height: ovConvBar.visible ? 98 : 114

                Loader {
                    anchors.centerIn: parent
                    width: 96
                    height: 116
                    scale: ovConvBar.visible ? 0.84 : 0.96
                    active: cardPager.currentIndex === 0 && root.approvalObj === null
                    source: "PetAvatar.qml"
                    onLoaded: {
                        if (item) {
                            item.petState = Qt.binding(function() { return root.computedPetState; });
                            item.audioLevel = Qt.binding(function() { return root.computedAudioLevel; });
                        }
                    }
                }
            }

            // Lower Deck: Queued Card OR Waveform + Subtitle, plus Quota Card
            Item {
                x: 0
                y: 146
                width: 170
                height: 134

                Loader {
                    id: ovQueuedLoader
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 0
                    active: root.queuedText.length > 0 && !root.recording && !root.mouseActive
                    visible: active
                    sourceComponent: queuedCardComp
                }

                // 15-bar Acoustic Waveform
                Row {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 2
                    height: 28
                    spacing: 4
                    visible: !ovQueuedLoader.visible

                    Repeater {
                        model: 15
                        Rectangle {
                            property real distNorm: Math.abs(index - 7) / 7.0
                            property real bell: Math.max(0.22, 1.0 - distNorm * distNorm * 0.82)
                            property real activeAmp: (root.recording || root.ttsSpeaking)
                                                     ? (0.28 + root.computedAudioLevel * 0.92)
                                                     : (0.24 + 0.14 * (0.5 + 0.5 * Math.sin(root.wavePhase + index * 0.72)))
                            property real waveOsc: 0.65 + 0.35 * Math.sin(root.wavePhase * 1.45 + index * 0.88)
                            property real barHeight: Math.max(5, Math.min(26, 4 + 23 * bell * activeAmp * waveOsc))

                            width: 4
                            height: barHeight
                            radius: 2
                            anchors.verticalCenter: parent.verticalCenter
                            color: (root.mouseActive || root.wandMode === "agent_chat")
                                   ? ((index % 2 === 1) ? root.colCyan : root.colPlatinum)
                                   : ((index % 2 === 1) ? root.colCopper : root.colPlatinum)
                            Behavior on height { NumberAnimation { duration: 60 } }
                        }
                    }
                }

                // 2-line Subtitle
                Text {
                    x: 8
                    y: 33
                    width: 154
                    height: 28
                    visible: !ovQueuedLoader.visible
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                    wrapMode: Text.WrapAnywhere
                    elide: Text.ElideRight
                    maximumLineCount: 2
                    lineHeight: 1.15
                    font.family: root.familyBold
                    font.pixelSize: 10
                    font.bold: true
                    color: root.recording ? root.colCopperLight : "#F0F4FA"
                    text: root.activeHeadline
                }

                // Bottom Subscription Quota Card (also touch PTT)
                Rectangle {
                    anchors.horizontalCenter: parent.horizontalCenter
                    y: 66
                    width: 156
                    height: 66
                    radius: 10
                    color: root.colCard
                    border.width: 1
                    border.color: root.recording
                                  ? (root.wandMode === "agent_chat" ? root.colCyan : root.colCopper)
                                  : root.colCardBorder

                    Text {
                        x: 9
                        y: 8
                        width: 88
                        elide: Text.ElideRight
                        font.family: root.familyNum
                        font.pixelSize: 9
                        font.bold: true
                        color: root.colPlatinum
                        text: root.modelName
                    }

                    Text {
                        anchors.right: parent.right
                        anchors.rightMargin: 9
                        y: 8
                        font.family: root.familyBold
                        font.pixelSize: 9
                        font.bold: true
                        color: root.quotaPct <= 15 ? root.colCoral : root.colCopperLight
                        text: "余量 " + String(root.quotaPct) + "%"
                    }

                    Rectangle {
                        x: 9
                        y: 25
                        width: 138
                        height: 6
                        radius: 3
                        color: "#262B35"

                        Rectangle {
                            width: Math.max(6, Math.min(138, Math.round(138 * (Math.max(0, Math.min(100, root.quotaPct)) / 100.0))))
                            height: parent.height
                            radius: 3
                            color: root.quotaPct <= 15 ? root.colCoral : root.colCopper
                            Behavior on width { NumberAnimation { duration: 180 } }
                        }
                    }

                    Text {
                        x: 6
                        y: 38
                        width: 144
                        horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideRight
                        font.family: root.familySans
                        font.pixelSize: 8
                        color: root.colMuted
                        text: root.recording
                              ? "松开按键或轻点卡片 · 立即发送"
                              : "VOL+写码 · VOL-对话 · 压笔尖笔鼠"
                    }

                    Text {
                        x: 6
                        y: 51
                        width: 144
                        horizontalAlignment: Text.AlignHCenter
                        elide: Text.ElideRight
                        font.family: root.familySans
                        font.pixelSize: 8
                        color: "#5B667A"
                        text: root.recording ? "正在采集 16kHz 语音流..." : "长按此卡说话 · 左右滑动切换视图"
                    }

                    MouseArea {
                        anchors.fill: parent
                        onPressed: {
                            if (root.recording) root.sendAction({ action: "ptt_up" });
                            else root.sendAction({ action: "ptt_down" });
                        }
                        onReleased: {
                            if (root.recording) root.sendAction({ action: "ptt_up" });
                        }
                        onCanceled: {
                            if (root.recording) root.sendAction({ action: "ptt_up" });
                        }
                    }
                }
            }
        }
    }

    // ========================================================================
    // CARD 1: 桌宠模式 (Full-Stage Star-Crystal Mascot + Reactive Aura)
    // ========================================================================
    Component {
        id: cardMascotComp

        Item {
            anchors.fill: parent

            // Outer reactive audio ring
            Rectangle {
                property real ringScale: 0.92 + ((root.recording || root.ttsSpeaking)
                                                 ? root.computedAudioLevel * 0.28
                                                 : 0.05 * Math.sin(root.wavePhase))
                width: Math.round(142 * ringScale)
                height: width
                radius: width / 2
                anchors.horizontalCenter: parent.horizontalCenter
                y: Math.round(124 - height / 2)
                color: "transparent"
                border.width: 2
                border.color: (root.mouseActive || root.ttsSpeaking) ? root.colCyan : root.colCopper
                opacity: (root.recording || root.ttsSpeaking) ? 0.55 : 0.22
            }

            // Inner soft aura glow
            Rectangle {
                property real innerScale: 0.94 + ((root.recording || root.ttsSpeaking)
                                                  ? root.computedAudioLevel * 0.18
                                                  : 0.04 * Math.cos(root.wavePhase))
                width: Math.round(112 * innerScale)
                height: width
                radius: width / 2
                anchors.horizontalCenter: parent.horizontalCenter
                y: Math.round(124 - height / 2)
                color: (root.mouseActive || root.ttsSpeaking) ? "#0B2436" : "#1B1510"
                opacity: 0.65
            }

            // Enlarged 148x176 centered PetAvatar stage
            Item {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 34
                width: 148
                height: 176

                Loader {
                    anchors.centerIn: parent
                    width: 96
                    height: 116
                    scale: 1.50
                    active: cardPager.currentIndex === 1 && root.approvalObj === null
                    source: "PetAvatar.qml"
                    onLoaded: {
                        if (item) {
                            item.petState = Qt.binding(function() { return root.computedPetState; });
                            item.audioLevel = Qt.binding(function() { return root.computedAudioLevel; });
                        }
                    }
                }
            }

            // Minimal bottom single-line status capsule
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 238
                width: 148
                height: 26
                radius: 13
                color: root.colCard
                border.width: 1
                border.color: (root.recording || root.ttsSpeaking || root.mouseActive) ? root.colCyan : root.colCardBorder

                Row {
                    anchors.centerIn: parent
                    spacing: 6

                    Rectangle {
                        width: 6
                        height: 6
                        radius: 1
                        rotation: 45
                        anchors.verticalCenter: parent.verticalCenter
                        color: (root.recording || root.ttsSpeaking || root.mouseActive) ? root.colCyan : root.colCopper
                    }

                    Text {
                        anchors.verticalCenter: parent.verticalCenter
                        font.family: root.familyBold
                        font.pixelSize: 10
                        font.bold: true
                        color: root.colPlatinum
                        text: "星晶小反 · " + root.workStatusTitle
                    }
                }
            }
        }
    }

    // ========================================================================
    // CARD 2: 额度显示 (Multi-Model Quota Groups Dashboard)
    // ========================================================================
    Component {
        id: cardQuotaComp

        Item {
            anchors.fill: parent

            // Hero Current Model Quota Card
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 4
                width: 156
                height: 74
                radius: 10
                color: root.colCard
                border.width: 1
                border.color: root.colCardBorder

                Text {
                    x: 10
                    y: 8
                    width: 84
                    elide: Text.ElideRight
                    font.family: root.familyNum
                    font.pixelSize: 10
                    font.bold: true
                    color: root.colPlatinum
                    text: root.modelName
                }

                Text {
                    anchors.right: parent.right
                    anchors.rightMargin: 10
                    y: 4
                    font.family: root.familyNum
                    font.pixelSize: 20
                    font.bold: true
                    color: root.quotaColorFor(root.quotaPct)
                    text: String(root.quotaPct) + "%"
                }

                Rectangle {
                    x: 10
                    y: 34
                    width: 136
                    height: 7
                    radius: 3
                    color: "#252B36"

                    Rectangle {
                        width: Math.max(6, Math.min(136, Math.round(136 * (Math.max(0, Math.min(100, root.quotaPct)) / 100.0))))
                        height: parent.height
                        radius: 3
                        color: root.quotaColorFor(root.quotaPct)
                        Behavior on width { NumberAnimation { duration: 180 } }
                    }
                }

                Text {
                    x: 10
                    y: 48
                    width: 136
                    elide: Text.ElideRight
                    font.family: root.familySans
                    font.pixelSize: 9
                    color: root.colMuted
                    text: root.quotaLabel
                }
            }

            // Section Title
            Text {
                x: 10
                y: 83
                font.family: root.familyBold
                font.pixelSize: 9
                font.bold: true
                color: root.colMuted
                text: "多模型组实时余量"
            }

            // Up to 4 Quota Group Cards
            Column {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 98
                width: 156
                spacing: 5
                visible: root.quotaGroups.length > 0

                Repeater {
                    model: Math.min(4, root.quotaGroups.length)

                    Rectangle {
                        property var grp: root.quotaGroups[index]
                        property int gPct: grp && grp.pct !== undefined ? Number(grp.pct) : 0
                        property string gLabel: grp && grp.label ? String(grp.label) : "Model"
                        property string gReset: grp && grp.reset ? String(grp.reset) : ""

                        width: 156
                        height: 41
                        radius: 8
                        color: root.colCard
                        border.width: 1
                        border.color: root.colCardBorder

                        Text {
                            x: 8
                            y: 5
                            width: 104
                            elide: Text.ElideRight
                            font.family: root.familyNum
                            font.pixelSize: 9
                            font.bold: true
                            color: root.colPlatinum
                            text: gLabel
                        }

                        Text {
                            anchors.right: parent.right
                            anchors.rightMargin: 8
                            y: 5
                            font.family: root.familyNum
                            font.pixelSize: 10
                            font.bold: true
                            color: root.quotaColorFor(gPct)
                            text: String(gPct) + "%"
                        }

                        Rectangle {
                            x: 8
                            y: 21
                            width: 140
                            height: 5
                            radius: 2
                            color: "#252B36"

                            Rectangle {
                                width: Math.max(4, Math.min(140, Math.round(140 * (Math.max(0, Math.min(100, gPct)) / 100.0))))
                                height: parent.height
                                radius: 2
                                color: root.quotaColorFor(gPct)
                            }
                        }

                        Text {
                            x: 8
                            y: 28
                            width: 140
                            elide: Text.ElideRight
                            font.family: root.familySans
                            font.pixelSize: 8
                            color: "#69758A"
                            text: gReset.length > 0 ? ("重置时间: " + gReset) : "已同步 Antigravity 实时配额"
                        }
                    }
                }
            }

            // Empty placeholder when quota_groups not yet received
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 104
                width: 156
                height: 60
                radius: 8
                color: root.colCard
                border.width: 1
                border.color: root.colCardBorder
                visible: root.quotaGroups.length === 0

                Text {
                    anchors.centerIn: parent
                    font.family: root.familySans
                    font.pixelSize: 9
                    color: root.colMuted
                    text: "等待主机推送多模型组余量..."
                }
            }
        }
    }

    // ========================================================================
    // CARD 3: 对话列表 (Tap to Switch Antigravity Conversation)
    // ========================================================================
    Component {
        id: cardConversationsComp

        Item {
            anchors.fill: parent

            // Active Conversation Highlight Box
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 4
                width: 156
                height: 36
                radius: 8
                color: "#0C1D2E"
                border.width: 1
                border.color: root.colCyan

                Text {
                    x: 8
                    y: 4
                    font.family: root.familyBold
                    font.pixelSize: 8
                    font.bold: true
                    color: root.colCyanLight
                    text: "当前对话"
                }

                Text {
                    x: 8
                    y: 17
                    width: 140
                    elide: Text.ElideRight
                    font.family: root.familyBold
                    font.pixelSize: 10
                    font.bold: true
                    color: "#FFFFFF"
                    text: root.conversationTitle.length > 0 ? root.conversationTitle : "未检测到活跃对话"
                }
            }

            // Scrollable Conversations List (up to 6 items)
            ListView {
                id: convList
                anchors.horizontalCenter: parent.horizontalCenter
                y: 45
                width: 156
                height: 199
                clip: true
                spacing: 5
                boundsBehavior: Flickable.StopAtBounds
                model: Math.min(6, root.conversations.length)

                delegate: Rectangle {
                    property var itemObj: root.conversations[index]
                    property string cId: itemObj && itemObj.id ? String(itemObj.id) : ""
                    property string cTitle: itemObj && itemObj.title ? String(itemObj.title) : "未命名对话"
                    property bool cRunning: !!(itemObj && itemObj.running)
                    property bool cActive: !!(itemObj && itemObj.active)

                    width: 156
                    height: 29
                    radius: 7
                    color: convTouch.pressed ? "#1B2A3D" : (cActive ? "#102233" : root.colCard)
                    border.width: 1
                    border.color: cActive ? root.colCyan : root.colCardBorder

                    Row {
                        x: 8
                        width: 140
                        anchors.verticalCenter: parent.verticalCenter
                        spacing: 6

                        Rectangle {
                            width: 6
                            height: 6
                            radius: 3
                            anchors.verticalCenter: parent.verticalCenter
                            color: cRunning ? root.colCyan : (cActive ? root.colEmerald : "#4B576E")
                        }

                        Text {
                            width: 128
                            anchors.verticalCenter: parent.verticalCenter
                            elide: Text.ElideRight
                            font.family: root.familyBold
                            font.pixelSize: 9
                            font.bold: cActive
                            color: cActive ? "#FFFFFF" : "#C6D1E3"
                            text: cTitle
                        }
                    }

                    MouseArea {
                        id: convTouch
                        anchors.fill: parent
                        onClicked: {
                            root.sendAction({ action: "switch_conversation", id: cId, title: cTitle });
                        }
                    }
                }
            }

            // Empty placeholder
            Text {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 126
                visible: root.conversations.length === 0
                font.family: root.familySans
                font.pixelSize: 9
                color: root.colMuted
                text: "点击下方刷新获取近期对话"
            }

            // Bottom [ 刷新列表 ] Button
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 249
                width: 156
                height: 28
                radius: 7
                color: refreshConvTouch.pressed ? "#1B2738" : root.colCardHi
                border.width: 1
                border.color: "#2E3B52"

                Text {
                    anchors.centerIn: parent
                    font.family: root.familyBold
                    font.pixelSize: 10
                    font.bold: true
                    color: root.colPlatinum
                    text: "刷新列表"
                }

                MouseArea {
                    id: refreshConvTouch
                    anchors.fill: parent
                    onClicked: root.sendAction({ action: "refresh_conversations" })
                }
            }
        }
    }

    // ========================================================================
    // CARD 4: 工作模式 (Pure High-Contrast Focus Dashboard — Zero Clutter)
    // ========================================================================
    Component {
        id: cardWorkComp

        Item {
            anchors.fill: parent

            // Big Status Hero Banner
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 4
                width: 156
                height: 46
                radius: 9
                color: root.colCard
                border.width: 1
                border.color: (root.agentStatus === "running" || root.recording) ? root.colCyan : root.colCardBorder

                Rectangle {
                    x: 8
                    y: 9
                    width: 4
                    height: 28
                    radius: 2
                    color: root.mouseActive
                           ? root.colCyan
                           : (root.recording ? root.colCopper : (root.agentStatus === "running" ? root.colCyan : root.colEmerald))
                }

                Text {
                    x: 18
                    y: 7
                    width: 130
                    elide: Text.ElideRight
                    font.family: root.familyBold
                    font.pixelSize: 14
                    font.bold: true
                    color: "#FFFFFF"
                    text: root.workStatusTitle
                }

                Text {
                    x: 18
                    y: 27
                    width: 130
                    elide: Text.ElideRight
                    font.family: root.familySans
                    font.pixelSize: 8
                    color: root.colMuted
                    text: root.modelName + " · 余量 " + String(root.quotaPct) + "%"
                }
            }

            // Active Conversation Strip
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 55
                width: 156
                height: 26
                radius: 7
                color: "#0D1520"
                border.width: 1
                border.color: "#1E3047"

                Text {
                    x: 8
                    anchors.verticalCenter: parent.verticalCenter
                    width: 140
                    elide: Text.ElideRight
                    font.family: root.familyBold
                    font.pixelSize: 9
                    font.bold: true
                    color: "#D8ECFF"
                    text: "对话: " + (root.conversationTitle.length > 0 ? root.conversationTitle : "未绑定")
                }
            }

            // Multi-line Focus Task & Latest Transcript Card
            Rectangle {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 86
                width: 156
                height: root.queuedText.length > 0 ? 124 : 190
                radius: 9
                color: root.colCard
                border.width: 1
                border.color: root.colCardBorder

                Text {
                    x: 9
                    y: 7
                    font.family: root.familyBold
                    font.pixelSize: 8
                    font.bold: true
                    color: root.colCopperLight
                    text: "当前焦点任务"
                }

                Text {
                    x: 9
                    y: 21
                    width: 138
                    height: root.queuedText.length > 0 ? 44 : 74
                    wrapMode: Text.WrapAnywhere
                    elide: Text.ElideRight
                    maximumLineCount: root.queuedText.length > 0 ? 3 : 5
                    lineHeight: 1.2
                    font.family: root.familyBold
                    font.pixelSize: 10
                    font.bold: true
                    color: root.colPlatinum
                    text: root.activeHeadline
                }

                Rectangle {
                    x: 9
                    y: root.queuedText.length > 0 ? 68 : 100
                    width: 138
                    height: 1
                    color: "#1F2636"
                }

                Text {
                    x: 9
                    y: root.queuedText.length > 0 ? 73 : 106
                    font.family: root.familyBold
                    font.pixelSize: 8
                    font.bold: true
                    color: root.colMuted
                    text: "最近摘要"
                }

                Text {
                    x: 9
                    y: root.queuedText.length > 0 ? 86 : 120
                    width: 138
                    height: root.queuedText.length > 0 ? 34 : 64
                    wrapMode: Text.WrapAnywhere
                    elide: Text.ElideRight
                    maximumLineCount: root.queuedText.length > 0 ? 2 : 4
                    lineHeight: 1.18
                    font.family: root.familySans
                    font.pixelSize: 9
                    color: "#A4B2C8"
                    text: root.lastText
                }
            }

            // Queued Messages Action Card at bottom when active
            Loader {
                anchors.horizontalCenter: parent.horizontalCenter
                y: 214
                active: root.queuedText.length > 0
                visible: active
                sourceComponent: queuedCardComp
            }
        }
    }

    // ========================================================================
    // CARD 5: 设置 (Wi-Fi / Bluetooth / Brightness / Volume / Stock / Poweroff)
    // ========================================================================
    Component {
        id: cardSettingsComp

        Flickable {
            anchors.fill: parent
            contentWidth: 170
            contentHeight: settingsCol.height + 12
            clip: true
            boundsBehavior: Flickable.StopAtBounds

            Column {
                id: settingsCol
                anchors.horizontalCenter: parent.horizontalCenter
                y: 4
                width: 156
                spacing: 6

                // 1. Wi-Fi Card (Tap card body -> open Wi-Fi scan/connect subpage!)
                Rectangle {
                    width: 156
                    height: 46
                    radius: 8
                    color: wifiOpenTouch.pressed ? "#1B2638" : root.colCard
                    border.width: 1
                    border.color: root.colCardBorder

                    MouseArea {
                        id: wifiOpenTouch
                        anchors.fill: parent
                        onClicked: {
                            root.wifiStatusMsg = "";
                            root.subPage = "wifi";
                            root.sendAction({ action: "wifi_scan" });
                        }
                    }

                    Column {
                        x: 8
                        anchors.verticalCenter: parent.verticalCenter
                        width: 96
                        spacing: 2

                        Text {
                            width: 96
                            elide: Text.ElideRight
                            font.family: root.familyBold
                            font.pixelSize: 9
                            font.bold: true
                            color: root.colPlatinum
                            text: "Wi-Fi: " + (root.wifiSsid.length > 0 ? root.wifiSsid : "点按搜网 >")
                        }

                        Text {
                            width: 96
                            elide: Text.ElideRight
                            font.family: root.familyNum
                            font.pixelSize: 8
                            color: root.colMuted
                            text: root.wifiIp.length > 0 ? (root.wifiIp + " >") : "点按管理热点 >"
                        }
                    }

                    Rectangle {
                        anchors.right: parent.right
                        anchors.rightMargin: 6
                        anchors.verticalCenter: parent.verticalCenter
                        width: 44
                        height: 26
                        radius: 6
                        color: wifiReTouch.pressed ? "#1B3A54" : "#112436"
                        border.width: 1
                        border.color: root.colCyan

                        Text {
                            anchors.centerIn: parent
                            font.family: root.familyBold
                            font.pixelSize: 9
                            font.bold: true
                            color: root.colCyanLight
                            text: "重连"
                        }

                        MouseArea {
                            id: wifiReTouch
                            anchors.fill: parent
                            onClicked: root.sendAction({ action: "wifi_reconnect" })
                        }
                    }
                }

                // 2. Bluetooth Card (Tap card body -> open Bluetooth scan/connect subpage!)
                Rectangle {
                    width: 156
                    height: 46
                    radius: 8
                    color: btOpenTouch.pressed ? "#1B2638" : root.colCard
                    border.width: 1
                    border.color: root.colCardBorder

                    MouseArea {
                        id: btOpenTouch
                        anchors.fill: parent
                        onClicked: {
                            root.btStatusMsg = "";
                            root.subPage = "bt";
                            root.sendAction({ action: "bt_scan" });
                        }
                    }

                    Column {
                        x: 8
                        anchors.verticalCenter: parent.verticalCenter
                        width: 96
                        spacing: 2

                        Text {
                            width: 96
                            elide: Text.ElideRight
                            font.family: root.familyBold
                            font.pixelSize: 9
                            font.bold: true
                            color: root.colPlatinum
                            text: "蓝牙管理 >"
                        }

                        Text {
                            width: 96
                            elide: Text.ElideRight
                            font.family: root.familyNum
                            font.pixelSize: 8
                            color: root.colMuted
                            text: root.btMac.length > 0 ? root.btMac : "TR205"
                        }
                    }

                    Rectangle {
                        anchors.right: parent.right
                        anchors.rightMargin: 6
                        anchors.verticalCenter: parent.verticalCenter
                        width: 44
                        height: 26
                        radius: 6
                        color: root.btEnabled ? "#113326" : "#222733"
                        border.width: 1
                        border.color: root.btEnabled ? root.colEmerald : "#3B4559"

                        Text {
                            anchors.centerIn: parent
                            font.family: root.familyBold
                            font.pixelSize: 9
                            font.bold: true
                            color: root.btEnabled ? "#EAFFF6" : root.colMuted
                            text: root.btEnabled ? "开启" : "关闭"
                        }

                        MouseArea {
                            anchors.fill: parent
                            onClicked: root.sendAction({ action: "bt_toggle", enabled: !root.btEnabled })
                        }
                    }
                }

                // 3. Screen Brightness Card (20% - 100%, step 15%)
                Rectangle {
                    width: 156
                    height: 54
                    radius: 8
                    color: root.colCard
                    border.width: 1
                    border.color: root.colCardBorder

                    Text {
                        x: 8
                        y: 6
                        font.family: root.familyBold
                        font.pixelSize: 9
                        font.bold: true
                        color: root.colPlatinum
                        text: "屏幕亮度"
                    }

                    Text {
                        anchors.right: parent.right
                        anchors.rightMargin: 8
                        y: 6
                        font.family: root.familyNum
                        font.pixelSize: 9
                        font.bold: true
                        color: root.colCopperLight
                        text: String(root.brightnessPct) + "%"
                    }

                    Row {
                        x: 8
                        y: 23
                        width: 140
                        spacing: 6

                        Rectangle {
                            width: 32
                            height: 24
                            radius: 6
                            color: brDownTouch.pressed ? "#2A3346" : root.colCardHi
                            border.width: 1
                            border.color: "#36425A"

                            Text {
                                anchors.centerIn: parent
                                font.family: root.familyNum
                                font.pixelSize: 12
                                font.bold: true
                                color: root.colPlatinum
                                text: "-"
                            }

                            MouseArea {
                                id: brDownTouch
                                anchors.fill: parent
                                onClicked: {
                                    var next = Math.max(20, root.brightnessPct - 15);
                                    root.sendAction({ action: "set_brightness", pct: next });
                                }
                            }
                        }

                        Rectangle {
                            width: 64
                            height: 6
                            radius: 3
                            anchors.verticalCenter: parent.verticalCenter
                            color: "#252B36"

                            Rectangle {
                                width: Math.max(6, Math.round(64 * (Math.max(20, Math.min(100, root.brightnessPct)) / 100.0)))
                                height: parent.height
                                radius: 3
                                color: root.colCopper
                            }
                        }

                        Rectangle {
                            width: 32
                            height: 24
                            radius: 6
                            color: brUpTouch.pressed ? "#2A3346" : root.colCardHi
                            border.width: 1
                            border.color: "#36425A"

                            Text {
                                anchors.centerIn: parent
                                font.family: root.familyNum
                                font.pixelSize: 12
                                font.bold: true
                                color: root.colPlatinum
                                text: "+"
                            }

                            MouseArea {
                                id: brUpTouch
                                anchors.fill: parent
                                onClicked: {
                                    var next = Math.min(100, root.brightnessPct + 15);
                                    root.sendAction({ action: "set_brightness", pct: next });
                                }
                            }
                        }
                    }
                }

                // 4. Speaker Volume Card (0% - 100%, step 10% + Mute)
                Rectangle {
                    width: 156
                    height: 58
                    radius: 8
                    color: root.colCard
                    border.width: 1
                    border.color: root.colCardBorder

                    Text {
                        x: 8
                        y: 6
                        font.family: root.familyBold
                        font.pixelSize: 9
                        font.bold: true
                        color: root.colPlatinum
                        text: "扬声器音量"
                    }

                    Text {
                        anchors.right: parent.right
                        anchors.rightMargin: 8
                        y: 6
                        font.family: root.familyNum
                        font.pixelSize: 9
                        font.bold: true
                        color: root.volumePct === 0 ? root.colCoral : root.colCyanLight
                        text: root.volumePct === 0 ? "静音" : (String(root.volumePct) + "%")
                    }

                    Rectangle {
                        x: 8
                        y: 20
                        width: 140
                        height: 4
                        radius: 2
                        color: "#252B36"

                        Rectangle {
                            width: Math.round(140 * (Math.max(0, Math.min(100, root.volumePct)) / 100.0))
                            height: parent.height
                            radius: 2
                            color: root.volumePct === 0 ? root.colCoral : root.colCyan
                        }
                    }

                    Row {
                        x: 8
                        y: 28
                        width: 140
                        spacing: 5

                        Rectangle {
                            width: 40
                            height: 24
                            radius: 6
                            color: volDownTouch.pressed ? "#2A3346" : root.colCardHi
                            border.width: 1
                            border.color: "#36425A"

                            Text {
                                anchors.centerIn: parent
                                font.family: root.familyNum
                                font.pixelSize: 12
                                font.bold: true
                                color: root.colPlatinum
                                text: "-"
                            }

                            MouseArea {
                                id: volDownTouch
                                anchors.fill: parent
                                onClicked: {
                                    var next = Math.max(0, root.volumePct - 10);
                                    root.sendAction({ action: "set_volume", volume: next });
                                }
                            }
                        }

                        Rectangle {
                            width: 50
                            height: 24
                            radius: 6
                            color: root.volumePct === 0 ? root.colCoralBg : root.colCardHi
                            border.width: 1
                            border.color: root.volumePct === 0 ? root.colCoral : "#36425A"

                            Text {
                                anchors.centerIn: parent
                                font.family: root.familyBold
                                font.pixelSize: 9
                                font.bold: true
                                color: root.volumePct === 0 ? "#FFECEE" : root.colPlatinum
                                text: root.volumePct === 0 ? "取消静音" : "静音"
                            }

                            MouseArea {
                                anchors.fill: parent
                                onClicked: {
                                    var next = root.volumePct === 0 ? 80 : 0;
                                    root.sendAction({ action: "set_volume", volume: next });
                                }
                            }
                        }

                        Rectangle {
                            width: 40
                            height: 24
                            radius: 6
                            color: volUpTouch.pressed ? "#2A3346" : root.colCardHi
                            border.width: 1
                            border.color: "#36425A"

                            Text {
                                anchors.centerIn: parent
                                font.family: root.familyNum
                                font.pixelSize: 12
                                font.bold: true
                                color: root.colPlatinum
                                text: "+"
                            }

                            MouseArea {
                                id: volUpTouch
                                anchors.fill: parent
                                onClicked: {
                                    var next = Math.min(100, root.volumePct + 10);
                                    root.sendAction({ action: "set_volume", volume: next });
                                }
                            }
                        }
                    }
                }

                // 4B. Notification Sound Settings Card (Tap -> open Notify subpage)
                Rectangle {
                    width: 156
                    height: 44
                    radius: 8
                    color: notifyOpenTouch.pressed ? "#1B2638" : root.colCard
                    border.width: 1
                    border.color: root.colCardBorder

                    MouseArea {
                        id: notifyOpenTouch
                        anchors.fill: parent
                        onClicked: root.subPage = "notify"
                    }

                    Column {
                        x: 8
                        anchors.verticalCenter: parent.verticalCenter
                        width: 126
                        spacing: 2

                        Text {
                            font.family: root.familyBold
                            font.pixelSize: 9
                            font.bold: true
                            color: root.colPlatinum
                            text: "提示音"
                        }

                        Text {
                            width: 126
                            elide: Text.ElideRight
                            font.family: root.familySans
                            font.pixelSize: 8
                            color: root.colCyanLight
                            text: "完成:" + root.notifyModeLabel(root.notifyOnComplete)
                                  + " / 审批:" + root.notifyModeLabel(root.notifyOnApproval)
                        }
                    }

                    Text {
                        anchors.right: parent.right
                        anchors.rightMargin: 10
                        anchors.verticalCenter: parent.verticalCenter
                        font.family: root.familyNum
                        font.pixelSize: 11
                        font.bold: true
                        color: root.colMuted
                        text: ">"
                    }
                }

                // 5. System Power Section: [返回词典笔模式] + Two-Tap Safety [关机]
                Rectangle {
                    width: 156
                    height: 32
                    radius: 7
                    color: stockSwitchTouch.pressed ? "#2A3448" : root.colCardHi
                    border.width: 1
                    border.color: "#3D4B66"

                    Text {
                        anchors.centerIn: parent
                        font.family: root.familyBold
                        font.pixelSize: 10
                        font.bold: true
                        color: root.colPlatinum
                        text: "返回词典笔模式"
                    }

                    MouseArea {
                        id: stockSwitchTouch
                        anchors.fill: parent
                        onClicked: root.sendAction({ action: "switch_stock" })
                    }
                }

                Rectangle {
                    width: 156
                    height: 32
                    radius: 7
                    color: root.poweroffArmed ? "#7A1C24" : (pwrOffTouch.pressed ? "#521A20" : root.colCoralBg)
                    border.width: 2
                    border.color: root.colCoral

                    Text {
                        anchors.centerIn: parent
                        font.family: root.familyBold
                        font.pixelSize: 10
                        font.bold: true
                        color: "#FFECEE"
                        text: root.poweroffArmed ? "再次点击确认关机?" : "安全关机"
                    }

                    MouseArea {
                        id: pwrOffTouch
                        anchors.fill: parent
                        onClicked: {
                            if (root.poweroffArmed) {
                                poweroffDisarmTimer.stop();
                                root.poweroffArmed = false;
                                root.sendAction({ action: "poweroff" });
                            } else {
                                root.poweroffArmed = true;
                                poweroffDisarmTimer.restart();
                            }
                        }
                    }
                }
            }
        }
    }
}
