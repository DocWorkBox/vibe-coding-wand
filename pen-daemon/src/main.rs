//! `vibewandd` — Vibe Coding Wand hardware daemon for Sogou S10 (`TR205`, Rockchip RK3326 aarch64).
//! 100% pure Rust `std` (zero third-party dependencies).
//!
//! Updated interaction contract (#8 & #10):
//! - Pen-Tip (`KEY_CAMERA = 212`, `event3`) pressed -> Optical Mouse mode active (`mouse_active = true`),
//!   volume keys yielded to `penmoused`, HUD displays `🖱 笔鼠激活` & PetAvatar enters `"mouse"`.
//! - Pen-Tip lifted (`mouse_active = false`):
//!   - Hold `KEY_VOLUMEUP (115)` -> `code_input` PTT dictation (cursor prompt input on PC).
//!   - Hold `KEY_VOLUMEDOWN (114)` -> `agent_chat` continuous multi-turn voice chat with Agent.
//! - Dangerous command approval -> Pure touchscreen operation (`[批准]` / `[拒绝]`).
//! - Stock Dicpen switch -> HUD `[原厂词典]` button; return from Stock Dicpen via Vol+ & Vol- 2s hold.

mod audio;
mod audio_stream;
mod bt_agent;
mod codec;
mod input;
mod json;
mod net_tools;
mod transport;
mod tts;
mod ws;

use std::env;
use std::fs;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};
use std::sync::mpsc::{self, Sender};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use audio::PttRecorder;
use audio_stream::AudioStreamHandle;
use bt_agent::BtAgentHandle;
use codec::{base64_decode, base64_encode, ChimeKind};
use input::{KeyEvent, KEY_CAMERA, KEY_POWER, KEY_VOLUMEDOWN, KEY_VOLUMEUP};
use json::{JsonBuilder, JsonValue};
use transport::{HostBridge, TransportEvent};
use tts::{sync_alsa_mixer_best_effort, AudioPlayer, DEFAULT_SPEAKER_VOLUME};
use ws::WsHub;

const WS_BIND_ADDR: &str = "127.0.0.1:18765";
const SWITCH_STOCK_FLAG: &str = "/tmp/vibewand_switch_stock";
const CMD_STOCK_TRIGGER: &str = "/tmp/vibewand_cmd_stock";
const KEY_BINDINGS_PATH: &str = "/userdata/vibewand/key_bindings.json";
const VOLUME_PATH: &str = "/userdata/vibewand/volume.txt";
const BRIGHTNESS_PATH: &str = "/userdata/vibewand/brightness.txt";
const BT_MAC_RUNTIME_PATH: &str = "/tmp/vibewand_bt.mac";
const BT_MAC_PERSIST_PATH: &str = "/userdata/vibewand/bt_bdaddr";
const BL_POWER_PATH: &str = "/sys/class/backlight/backlight/bl_power";
const BL_BRIGHTNESS_PATH: &str = "/sys/class/backlight/backlight/brightness";
const DEFAULT_BRIGHTNESS_PCT: u8 = 80;
const DEFAULT_BRIGHTNESS: u8 = 204;

fn brightness_pct_to_raw(pct: u8) -> u8 {
    let clamped = pct.clamp(20, 100);
    ((clamped as f32) * 2.55).round().clamp(51.0, 255.0) as u8
}

fn load_brightness_pct_from_disk() -> u8 {
    if let Ok(raw) = fs::read_to_string(BRIGHTNESS_PATH) {
        if let Ok(v) = raw.trim().parse::<i32>() {
            if v > 100 {
                let pct = ((v.clamp(51, 255) as f32) / 2.55).round() as i32;
                return pct.clamp(20, 100) as u8;
            }
            return v.clamp(20, 100) as u8;
        }
    }
    DEFAULT_BRIGHTNESS_PCT
}

fn save_brightness_pct_to_disk(pct: u8) {
    if fs::metadata("/userdata/vibewand").is_ok() {
        let _ = fs::write(BRIGHTNESS_PATH, format!("{}\n", pct.clamp(20, 100)));
    }
}

fn read_wifi_info() -> (String, String) {
    let mut ssid = String::new();
    let mut ip = String::new();

    if let Ok(out) = Command::new("wpa_cli")
        .args(["-i", "wlan0", "status"])
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
    {
        if let Ok(txt) = String::from_utf8(out.stdout) {
            for line in txt.lines() {
                if let Some(v) = line.strip_prefix("ssid=") {
                    ssid = strip_unsupported_glyphs(v.trim());
                } else if let Some(v) = line.strip_prefix("ip_address=") {
                    let cand = v.trim();
                    if !cand.is_empty() && !cand.starts_with("169.254.") {
                        ip = cand.to_string();
                    }
                }
            }
        }
    }

    if ip.is_empty() {
        if let Ok(out) = Command::new("ifconfig")
            .arg("wlan0")
            .stdin(Stdio::null())
            .stderr(Stdio::null())
            .output()
        {
            if let Ok(txt) = String::from_utf8(out.stdout) {
                for line in txt.lines() {
                    if let Some(pos) = line.find("inet addr:") {
                        let rest = &line[pos + 10..];
                        if let Some(addr) = rest.split_whitespace().next() {
                            if !addr.starts_with("169.254.") {
                                ip = addr.to_string();
                                break;
                            }
                        }
                    }
                }
            }
        }
    }

    if ssid.is_empty() {
        if let Ok(conf) = fs::read_to_string("/userdata/cfg/wpa_supplicant.conf") {
            for line in conf.lines() {
                let t = line.trim();
                if let Some(rest) = t.strip_prefix("ssid=") {
                    ssid = strip_unsupported_glyphs(rest.trim_matches('"'));
                    break;
                }
            }
        }
    }

    (ssid, ip)
}

fn read_bt_enabled() -> bool {
    if let Ok(out) = Command::new("hciconfig")
        .arg("hci0")
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .output()
    {
        if let Ok(txt) = String::from_utf8(out.stdout) {
            return txt.contains("PSCAN") || txt.contains("ISCAN");
        }
    }
    !read_bt_mac().is_empty()
}

fn trigger_wifi_reconnect_async() {
    thread::spawn(|| {
        let _ = Command::new("/bin/sh")
            .args([
                "-c",
                "mkdir -p /var/run/wpa_supplicant; ifconfig wlan0 up 2>/dev/null || true; \
                 killall -q wpa_supplicant udhcpc 2>/dev/null || true; sleep 0.5; \
                 if [ -f /userdata/cfg/wpa_supplicant.conf ]; then \
                   /usr/sbin/wpa_supplicant -B -D nl80211 -i wlan0 -c /userdata/cfg/wpa_supplicant.conf 2>/dev/null \
                   || wpa_supplicant -B -D nl80211 -i wlan0 -c /userdata/cfg/wpa_supplicant.conf 2>/dev/null || true; \
                   sleep 3; \
                   udhcpc -i wlan0 -b -q 2>/dev/null || dhcpcd wlan0 2>/dev/null || true; \
                 fi",
            ])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    });
}

fn set_bt_discoverable_async(enabled: bool) {
    let arg = if enabled { "piscan" } else { "noscan" };
    thread::spawn(move || {
        let _ = Command::new("hciconfig")
            .args(["hci0", arg])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    });
}

fn load_volume_from_disk() -> u8 {
    fs::read_to_string(VOLUME_PATH)
        .ok()
        .and_then(|s| s.trim().parse::<i32>().ok())
        .map(|v| v.clamp(0, 100) as u8)
        .unwrap_or(DEFAULT_SPEAKER_VOLUME)
}

fn save_volume_to_disk(volume: u8) {
    if fs::metadata("/userdata/vibewand").is_ok() {
        let _ = fs::write(VOLUME_PATH, format!("{}\n", volume.min(100)));
    }
}

fn read_bt_mac() -> String {
    for path in [BT_MAC_RUNTIME_PATH, BT_MAC_PERSIST_PATH] {
        if let Ok(raw) = fs::read_to_string(path) {
            let trimmed = raw.trim();
            if trimmed.len() >= 11 && trimmed.contains(':') {
                return trimmed.to_ascii_uppercase();
            }
        }
    }
    String::new()
}

/// Strip Emoji and any Unicode glyphs missing from TR205's embedded `notosanssc_bold` / `gilroy_bold` fonts
/// so the HUD never renders crossed boxes (☒).
/// Whitelist: ASCII printable (0x20..=0x7E), CJK Unified (4E00..=9FFF), CJK Punctuation (3000..=303F),
/// Fullwidth/Halfwidth forms (FF00..=FFEF), and middle dot (00B7).
pub fn strip_unsupported_glyphs(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut last_was_space = true;
    for ch in input.chars() {
        if matches!(ch, '\n' | '\r' | '\t') {
            if !last_was_space {
                out.push(' ');
                last_was_space = true;
            }
            continue;
        }
        let allowed = ('\u{0020}'..='\u{007E}').contains(&ch)
            || ('\u{4E00}'..='\u{9FFF}').contains(&ch)
            || ('\u{3000}'..='\u{303F}').contains(&ch)
            || ('\u{FF00}'..='\u{FFEF}').contains(&ch)
            || ch == '\u{00B7}';
        if allowed {
            if ch == ' ' {
                if !last_was_space {
                    out.push(' ');
                    last_was_space = true;
                }
            } else {
                out.push(ch);
                last_was_space = false;
            }
        }
    }
    out.trim().to_string()
}

fn read_backlight_is_on() -> bool {
    let bl_on = match fs::read_to_string(BL_POWER_PATH) {
        Ok(s) => s.trim() == "0",
        Err(_) => true,
    };
    let br_on = match fs::read_to_string(BL_BRIGHTNESS_PATH) {
        Ok(s) => s.trim() != "0",
        Err(_) => true,
    };
    bl_on && br_on
}

fn set_backlight(on: bool, brightness: u8) {
    if on {
        let level = if brightness == 0 {
            DEFAULT_BRIGHTNESS
        } else {
            brightness
        };
        let _ = fs::write(BL_POWER_PATH, b"0\n");
        let _ = fs::write(BL_BRIGHTNESS_PATH, format!("{}\n", level));
        eprintln!("[backlight] Screen ON (bl_power=0, brightness={})", level);
    } else {
        // RK3326 pwm-backlight requires both brightness=0 and FB_BLANK_POWERDOWN (4)
        let _ = fs::write(BL_BRIGHTNESS_PATH, b"0\n");
        let _ = fs::write(BL_POWER_PATH, b"4\n");
        eprintln!("[backlight] Screen OFF (bl_power=4, brightness=0)");
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
struct KeyBindings {
    vol_up: String,
    vol_down: String,
    power: String,
}

impl Default for KeyBindings {
    fn default() -> Self {
        Self {
            vol_up: "ptt_code_input".to_string(),
            vol_down: "ptt_agent_chat".to_string(),
            power: String::new(),
        }
    }
}

impl KeyBindings {
    fn load_from_disk() -> Self {
        let mut kb = Self::default();
        if let Ok(raw) = fs::read_to_string(KEY_BINDINGS_PATH) {
            if let Ok(val) = JsonValue::parse(&raw) {
                kb.apply_from_json(&val);
            }
        }
        kb
    }

    fn extract_action(node: &JsonValue) -> Option<String> {
        match node {
            JsonValue::Str(s) => Some(s.trim().to_string()),
            JsonValue::Object(_) => node
                .get_str("action")
                .or_else(|| node.get_str("id"))
                .or_else(|| node.get_str("cmd"))
                .map(|s| s.trim().to_string()),
            _ => None,
        }
    }

    fn lookup_slot(obj: &JsonValue, keys: &[&str]) -> Option<String> {
        for &k in keys {
            if let Some(node) = obj.get(k) {
                if let Some(act) = Self::extract_action(node) {
                    return Some(act);
                }
            }
        }
        None
    }

    fn apply_from_json(&mut self, val: &JsonValue) -> bool {
        let root = val
            .get("bindings")
            .or_else(|| val.get("key_bindings"))
            .unwrap_or(val);
        let target = root.get("default_mode").unwrap_or(root);
        let mut changed = false;

        if let Some(a) = Self::lookup_slot(target, &["vol_up", "volume_up", "key_vol_up"]) {
            if !a.is_empty() {
                self.vol_up = a;
                changed = true;
            }
        }
        if let Some(a) = Self::lookup_slot(target, &["vol_down", "volume_down", "key_vol_down"]) {
            if !a.is_empty() {
                self.vol_down = a;
                changed = true;
            }
        }
        if let Some(a) = Self::lookup_slot(target, &["power", "power_key", "key_power"]) {
            self.power = a;
            changed = true;
        }
        changed
    }

    fn action_for_code(&self, code: u16) -> Option<(&'static str, &str)> {
        match code {
            KEY_VOLUMEUP => Some(("vol_up", self.vol_up.as_str())),
            KEY_VOLUMEDOWN => Some(("vol_down", self.vol_down.as_str())),
            KEY_POWER => Some(("power", self.power.as_str())),
            _ => None,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum WandMode {
    CodeInput,
    AgentChat,
}

impl WandMode {
    fn as_str(self) -> &'static str {
        match self {
            WandMode::CodeInput => "code_input",
            WandMode::AgentChat => "agent_chat",
        }
    }

    fn from_str(s: &str) -> Option<Self> {
        match s {
            "code_input" => Some(WandMode::CodeInput),
            "agent_chat" => Some(WandMode::AgentChat),
            _ => None,
        }
    }

    fn toggle(self) -> Self {
        match self {
            WandMode::CodeInput => WandMode::AgentChat,
            WandMode::AgentChat => WandMode::CodeInput,
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
enum PttSource {
    Key(u16),
    Touch,
}

#[derive(Clone, Debug)]
struct ApprovalModal {
    id: String,
    tool: String,
    summary: String,
    command: String,
    timeout_sec: u32,
    started_at: Instant,
}

impl ApprovalModal {
    fn remaining_sec(&self) -> u32 {
        let elapsed = self.started_at.elapsed().as_secs() as u32;
        self.timeout_sec.saturating_sub(elapsed)
    }
}

enum AppEvent {
    Transport(TransportEvent),
    Key(KeyEvent),
    TouchWake,
    UiJson(String),
    RmsTick(f32, u64),
    Tick100ms,
}

struct DaemonState {
    connected: bool,
    active_session_id: u64,
    transport_kind: String, // "offline" | "usb" | "wifi" | "bt"
    host_peer: String,
    battery: u8,
    charging: bool,
    mode: WandMode,
    agent_status: String, // "idle" | "running" | "listening" | "approval"
    model_name: String,
    quota_pct: i64,
    quota_label: String,
    focus_text: String,
    last_text: String,
    queued_text: String,
    conversation_title: String,
    quota_groups_json: String,
    conversations_json: String,
    wifi_ssid: String,
    wifi_ip: String,
    bt_enabled: bool,
    bt_mac: String,
    notify_on_complete: String,
    notify_on_approval: String,
    approval: Option<ApprovalModal>,

    // Optical pen mouse state (KEY_CAMERA = 212)
    mouse_active: bool,
    mouse_released_at: Option<Instant>,

    // Recording / PTT & TTS state
    recorder: Option<PttRecorder>,
    ptt_source: Option<PttSource>,
    rms_level: f32,
    rec_ms: u64,
    tts_speaking: bool,

    // Physical key state tracking & customizable G-HUB bindings
    volup_held: bool,
    voldown_held: bool,
    power_down_at: Option<Instant>,
    power_woke_on_press: bool,
    power_long_fired: bool,
    power_hold_started_in_mouse: bool,
    power_hold_stage: u8,
    bindings: KeyBindings,
    volume: u8,
    screen_on: bool,
    brightness_pct: u8,
    screen_brightness: u8,

    // Periodic timers
    last_battery_poll: Instant,
    last_net_poll: Instant,
    last_heartbeat: Instant,
    last_approval_sec_broadcast: u32,
}

impl DaemonState {
    fn new() -> Self {
        let (bat, chg) = read_battery_info();
        let (wifi_ssid, wifi_ip) = read_wifi_info();
        let bt_mac = read_bt_mac();
        let bt_enabled = read_bt_enabled();
        let brightness_pct = load_brightness_pct_from_disk();
        let screen_brightness = brightness_pct_to_raw(brightness_pct);
        Self {
            connected: false,
            active_session_id: 0,
            transport_kind: "offline".to_string(),
            host_peer: String::new(),
            battery: bat,
            charging: chg,
            mode: WandMode::CodeInput,
            agent_status: "idle".to_string(),
            model_name: "Antigravity Agent".to_string(),
            quota_pct: 100,
            quota_label: "等待电脑桥接同步".to_string(),
            focus_text: "音量+口述写码 · 音量-连续对话 · 压笔尖当鼠标".to_string(),
            last_text: "小反已就绪，支持局域网 Wi-Fi / USB / 蓝牙三模自动连接".to_string(),
            queued_text: String::new(),
            conversation_title: String::new(),
            quota_groups_json: "[]".to_string(),
            conversations_json: "[]".to_string(),
            wifi_ssid,
            wifi_ip,
            bt_enabled,
            bt_mac,
            notify_on_complete: "off".to_string(),
            notify_on_approval: "tts".to_string(),
            approval: None,
            mouse_active: false,
            mouse_released_at: None,
            recorder: None,
            ptt_source: None,
            rms_level: 0.0,
            rec_ms: 0,
            tts_speaking: false,
            volup_held: false,
            voldown_held: false,
            power_down_at: None,
            power_woke_on_press: false,
            power_long_fired: false,
            power_hold_started_in_mouse: false,
            power_hold_stage: 0,
            bindings: KeyBindings::load_from_disk(),
            volume: load_volume_from_disk(),
            screen_on: true,
            brightness_pct,
            screen_brightness,
            last_battery_poll: Instant::now(),
            last_net_poll: Instant::now(),
            last_heartbeat: Instant::now(),
            last_approval_sec_broadcast: 0,
        }
    }

    fn ensure_screen_on(&mut self) {
        if !self.screen_on || !read_backlight_is_on() {
            set_backlight(true, self.screen_brightness);
            self.screen_on = true;
        }
    }

    fn set_screen_power(&mut self, on: bool) {
        set_backlight(on, self.screen_brightness);
        self.screen_on = on;
    }

    fn in_mouse_guard(&self) -> bool {
        if self.mouse_active {
            return true;
        }
        if let Some(t) = self.mouse_released_at {
            if t.elapsed() < Duration::from_millis(160) {
                return true;
            }
        }
        false
    }

    fn to_hud_snapshot_json(&self) -> String {
        let mut b = JsonBuilder::with_capacity(720);
        b.str("type", "hud_snapshot")
            .bool("connected", self.connected)
            .str("transport", &self.transport_kind)
            .str("host_addr", &self.host_peer)
            .i64("battery", self.battery as i64)
            .bool("charging", self.charging)
            .i64("volume", self.volume as i64)
            .bool("screen_on", self.screen_on)
            .i64("power_hold_stage", self.power_hold_stage as i64)
            .i64("brightness_pct", self.brightness_pct as i64)
            .str("wifi_ssid", &strip_unsupported_glyphs(&self.wifi_ssid))
            .str("wifi_ip", &self.wifi_ip)
            .bool("bt_enabled", self.bt_enabled)
            .str("bt_mac", &self.bt_mac)
            .str("notify_on_complete", &self.notify_on_complete)
            .str("notify_on_approval", &self.notify_on_approval)
            .str("mode", self.mode.as_str())
            .bool("mouse_active", self.mouse_active)
            .bool("tts_speaking", self.tts_speaking)
            .str(
                "status",
                if self.approval.is_some() {
                    "approval"
                } else if self.recorder.is_some() {
                    "listening"
                } else {
                    &self.agent_status
                },
            )
            .str("model", &strip_unsupported_glyphs(&self.model_name))
            .i64("quota_pct", self.quota_pct.clamp(0, 100))
            .str("quota_label", &strip_unsupported_glyphs(&self.quota_label))
            .str("focus", &strip_unsupported_glyphs(&self.focus_text))
            .str("last_text", &strip_unsupported_glyphs(&self.last_text))
            .str("queued_text", &strip_unsupported_glyphs(&self.queued_text))
            .str(
                "conversation_title",
                &strip_unsupported_glyphs(&self.conversation_title),
            )
            .raw_json("quota_groups", &self.quota_groups_json)
            .raw_json("conversations", &self.conversations_json)
            .bool("recording", self.recorder.is_some())
            .f32("rms", self.rms_level)
            .u64("rec_ms", self.rec_ms);

        if let Some(ap) = &self.approval {
            let mut ab = JsonBuilder::with_capacity(256);
            ab.str("id", &ap.id)
                .str("tool", &strip_unsupported_glyphs(&ap.tool))
                .str("summary", &strip_unsupported_glyphs(&ap.summary))
                .str("command", &strip_unsupported_glyphs(&ap.command))
                .i64("timeout", ap.timeout_sec as i64)
                .i64("remaining", ap.remaining_sec() as i64);
            b.raw_json("approval", &ab.finish());
        } else {
            b.null("approval");
        }
        b.finish()
    }
}

fn read_battery_info() -> (u8, bool) {
    let mut cap: Option<u8> = None;
    if let Ok(s) = fs::read_to_string("/sys/class/power_supply/battery/capacity") {
        if let Ok(v) = s.trim().parse::<i32>() {
            cap = Some(v.clamp(0, 100) as u8);
        }
    }
    let mut status_charging = false;
    if let Ok(uevent) = fs::read_to_string("/sys/class/power_supply/battery/uevent") {
        for line in uevent.lines() {
            if cap.is_none() {
                if let Some(rest) = line.strip_prefix("POWER_SUPPLY_CAPACITY=") {
                    if let Ok(v) = rest.trim().parse::<i32>() {
                        cap = Some(v.clamp(0, 100) as u8);
                    }
                }
            }
            if let Some(st) = line.strip_prefix("POWER_SUPPLY_STATUS=") {
                if st.trim().eq_ignore_ascii_case("Charging") {
                    status_charging = true;
                }
            }
        }
    }
    let usb_online = fs::read_to_string("/sys/class/power_supply/usb/online")
        .map(|s| s.trim() == "1")
        .unwrap_or(false);
    let ac_online = fs::read_to_string("/sys/class/power_supply/ac/online")
        .map(|s| s.trim() == "1")
        .unwrap_or(false);

    (cap.unwrap_or(100), status_charging || usb_online || ac_online)
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() >= 2 {
        match args[1].as_str() {
            "--watch-return" => {
                let rc = input::run_stock_return_watcher();
                if rc == 0 {
                    set_backlight(true, DEFAULT_BRIGHTNESS);
                }
                std::process::exit(rc);
            }
            "--tts-test" => {
                let text = if args.len() >= 3 {
                    args[2..].join(" ")
                } else {
                    "你好，我是小反，Vibe Coding 魔棒离线语音已就绪".to_string()
                };
                match tts::tts_test_strict(&text) {
                    Ok(n) => {
                        println!("tts ok: {} bytes wav", n);
                        return;
                    }
                    Err(e) => {
                        eprintln!("tts FAILED: {}", e);
                        std::process::exit(1);
                    }
                }
            }
            "--version" | "-V" => {
                println!("vibewandd {}", env!("CARGO_PKG_VERSION"));
                return;
            }
            _ => {}
        }
    }

    eprintln!("[vibewandd] Starting Vibe Coding Wand daemon...");
    let _ = fs::remove_file(SWITCH_STOCK_FLAG);
    let _ = fs::remove_file(CMD_STOCK_TRIGGER);
    let state = DaemonState::new();
    // Always power on LCD backlight at daemon startup using persisted brightness
    set_backlight(true, state.screen_brightness);
    let ws_hub = WsHub::new(state.to_hud_snapshot_json());
    let recording_active = Arc::new(AtomicBool::new(false));
    let volume_arc = Arc::new(AtomicU8::new(state.volume));
    let stream_speaking = Arc::new(AtomicBool::new(false));
    let stream_stop = Arc::new(AtomicBool::new(false));
    let player = AudioPlayer::start(recording_active.clone(), volume_arc.clone());
    let audio_stream = audio_stream::start_audio_stream(
        recording_active.clone(),
        volume_arc,
        stream_speaking.clone(),
        stream_stop.clone(),
    );
    let bt_agent = bt_agent::start_bt_agent(ws_hub.clone(), strip_unsupported_glyphs);
    let bridge = HostBridge::new();

    let (app_tx, app_rx) = mpsc::channel::<AppEvent>();

    // 1. WebSocket Server for Main.qml (:18765)
    {
        let (ui_tx, ui_rx) = mpsc::channel::<String>();
        ws_hub.start_listener(WS_BIND_ADDR, ui_tx);
        let tx = app_tx.clone();
        thread::spawn(move || {
            while let Ok(msg) = ui_rx.recv() {
                let _ = tx.send(AppEvent::UiJson(msg));
            }
        });
    }

    // 2. Host Bridge (USB / Wi-Fi / BT RFCOMM + local UDP mouse relay)
    {
        let (tr_tx, tr_rx) = mpsc::channel::<TransportEvent>();
        bridge.start(tr_tx);
        let tx = app_tx.clone();
        thread::spawn(move || {
            while let Ok(ev) = tr_rx.recv() {
                let _ = tx.send(AppEvent::Transport(ev));
            }
        });
    }

    // 3. Hardware Buttons (/dev/input/event0, event2, event3) + Touch Wake (event1)
    {
        let (k_tx, k_rx) = mpsc::channel::<KeyEvent>();
        input::spawn_evdev_readers(k_tx);
        let tx = app_tx.clone();
        thread::spawn(move || {
            while let Ok(kev) = k_rx.recv() {
                let _ = tx.send(AppEvent::Key(kev));
            }
        });
    }
    {
        let (tw_tx, tw_rx) = mpsc::channel::<()>();
        input::spawn_touch_wake_reader(tw_tx);
        let tx = app_tx.clone();
        thread::spawn(move || {
            while tw_rx.recv().is_ok() {
                let _ = tx.send(AppEvent::TouchWake);
            }
        });
    }

    // 4. 100ms System Ticker
    {
        let tx = app_tx.clone();
        thread::spawn(move || loop {
            thread::sleep(Duration::from_millis(100));
            if tx.send(AppEvent::Tick100ms).is_err() {
                break;
            }
        });
    }

    run_event_loop(
        state,
        app_rx,
        app_tx,
        ws_hub,
        bridge,
        player,
        audio_stream,
        bt_agent,
        recording_active,
        stream_speaking,
        stream_stop,
    );
}

fn run_event_loop(
    mut st: DaemonState,
    rx: mpsc::Receiver<AppEvent>,
    app_tx: Sender<AppEvent>,
    ws_hub: WsHub,
    bridge: HostBridge,
    player: AudioPlayer,
    audio_stream: AudioStreamHandle,
    bt_agent: BtAgentHandle,
    recording_active: Arc<AtomicBool>,
    stream_speaking: Arc<AtomicBool>,
    stream_stop: Arc<AtomicBool>,
) {
    while let Ok(ev) = rx.recv() {
        let mut dirty = false;

        match ev {
            AppEvent::Transport(tev) => match tev {
                TransportEvent::Connected {
                    session_id,
                    transport,
                    peer,
                } => {
                    st.connected = true;
                    st.active_session_id = session_id;
                    st.transport_kind = transport.clone();
                    st.host_peer = peer;
                    st.last_heartbeat = Instant::now();
                    if st.quota_label == "等待电脑桥接同步" {
                        st.quota_label = format!("已通过 {} 连接主机", transport.to_uppercase());
                    }

                    // Immediately send `hello` NDJSON to Host (with charging & bt_mac)
                    let bt_mac = read_bt_mac();
                    let mut hello = JsonBuilder::new();
                    hello
                        .str("type", "hello")
                        .str("device", "TR205")
                        .str("transport", &transport)
                        .i64("battery", st.battery as i64)
                        .bool("charging", st.charging)
                        .i64("volume", st.volume as i64)
                        .str("mode", st.mode.as_str())
                        .str("bt_mac", &bt_mac);
                    bridge.send_json_line(&hello.finish());
                    dirty = true;
                }
                TransportEvent::Disconnected { session_id } => {
                    if st.active_session_id == session_id {
                        st.connected = false;
                        st.transport_kind = "offline".to_string();
                        st.host_peer.clear();
                        dirty = true;
                    }
                }
                TransportEvent::HostMessage { line } => {
                    if handle_host_json(&mut st, &line, &bridge, &player, &audio_stream) {
                        dirty = true;
                    }
                }
            },

            AppEvent::Key(kev) => {
                if handle_key_event(
                    &mut st,
                    kev,
                    &app_tx,
                    &ws_hub,
                    &bridge,
                    &recording_active,
                    &stream_stop,
                ) {
                    dirty = true;
                }
            }

            AppEvent::TouchWake => {
                // Capacitive touch must not wake a sleeping screen (prevents palm/pocket wakeups).
            }

            AppEvent::UiJson(raw) => {
                if !st.screen_on {
                    continue;
                }
                if handle_ui_command(
                    &mut st,
                    &raw,
                    &app_tx,
                    &ws_hub,
                    &bridge,
                    &bt_agent,
                    &player,
                    &recording_active,
                    &stream_stop,
                ) {
                    dirty = true;
                }
            }

            AppEvent::RmsTick(rms, elapsed_ms) => {
                if st.recorder.is_some() {
                    st.rms_level = rms;
                    st.rec_ms = elapsed_ms;
                    let mut msg = JsonBuilder::with_capacity(96);
                    msg.str("type", "rms")
                        .bool("recording", true)
                        .f32("rms", rms)
                        .u64("rec_ms", elapsed_ms);
                    ws_hub.broadcast_ephemeral(&msg.finish());
                }
            }

            AppEvent::Tick100ms => {
                let now = Instant::now();

                // Long-press KEY_POWER (>= 2.5s -> safe shutdown with countdown overlay)
                if let Some(since) = st.power_down_at {
                    if !st.power_long_fired {
                        let held_ms = since.elapsed().as_millis() as u64;
                        if held_ms >= 2500 {
                            st.power_long_fired = true;
                            st.power_hold_stage = 3;
                            st.ensure_screen_on();
                            ws_hub.broadcast_snapshot(st.to_hud_snapshot_json());
                            player.chime(ChimeKind::ConfirmDeny);
                            thread::sleep(Duration::from_millis(220));
                            trigger_safe_poweroff(&mut st, &stream_stop);
                        } else if held_ms >= 800 {
                            let stage = if held_ms >= 1650 { 2 } else { 1 };
                            if stage != st.power_hold_stage {
                                st.power_hold_stage = stage;
                                st.ensure_screen_on();
                                dirty = true;
                            }
                        }
                    }
                }

                // External CLI trigger to switch to Stock Dicpen
                if fs::metadata(CMD_STOCK_TRIGGER).is_ok() {
                    let _ = fs::remove_file(CMD_STOCK_TRIGGER);
                    trigger_switch_to_stock_os(&mut st, &ws_hub, &stream_stop);
                }

                // Sync live TTS / UDP audio stream speaking state for PetAvatar mouth & waveform animation
                let speaking_now = player.speaking_active.load(Ordering::Relaxed)
                    || stream_speaking.load(Ordering::Relaxed);
                if speaking_now != st.tts_speaking {
                    st.tts_speaking = speaking_now;
                    dirty = true;
                }

                // Approval countdown update (1Hz HUD refresh + auto-expire)
                if let Some(ap) = &st.approval {
                    let rem = ap.remaining_sec();
                    if rem == 0 {
                        st.approval = None;
                        dirty = true;
                    } else if rem != st.last_approval_sec_broadcast {
                        st.last_approval_sec_broadcast = rem;
                        dirty = true;
                    }
                }

                // Fast 1s battery & USB-C charging poll so HUD charging animation/toast triggers within <=1s
                if now.duration_since(st.last_battery_poll) >= Duration::from_secs(1) {
                    st.last_battery_poll = now;
                    let (bat, chg) = read_battery_info();
                    if bat != st.battery || chg != st.charging {
                        let chg_changed = chg != st.charging;
                        st.battery = bat;
                        st.charging = chg;
                        dirty = true;
                        if chg_changed && st.connected {
                            st.last_heartbeat = now;
                            let bt_mac = read_bt_mac();
                            let mut hb = JsonBuilder::new();
                            hb.str("type", "heartbeat")
                                .i64("battery", st.battery as i64)
                                .bool("charging", st.charging)
                                .i64("volume", st.volume as i64)
                                .str("mode", st.mode.as_str())
                                .str("bt_mac", &bt_mac);
                            bridge.send_json_line(&hb.finish());
                        }
                    }
                }

                // Poll Wi-Fi SSID/IP & BT MAC telemetry every 5s
                if now.duration_since(st.last_net_poll) >= Duration::from_secs(5) {
                    st.last_net_poll = now;
                    let (ssid, ip) = read_wifi_info();
                    let bt_mac = read_bt_mac();
                    if ssid != st.wifi_ssid || ip != st.wifi_ip || bt_mac != st.bt_mac {
                        st.wifi_ssid = ssid;
                        st.wifi_ip = ip;
                        st.bt_mac = bt_mac;
                        dirty = true;
                    }
                }

                // Send heartbeat every 10s when connected (including charging & live bt_mac)
                if st.connected
                    && now.duration_since(st.last_heartbeat) >= Duration::from_secs(10)
                {
                    st.last_heartbeat = now;
                    let bt_mac = read_bt_mac();
                    let mut hb = JsonBuilder::new();
                    hb.str("type", "heartbeat")
                        .i64("battery", st.battery as i64)
                        .bool("charging", st.charging)
                        .i64("volume", st.volume as i64)
                        .str("mode", st.mode.as_str())
                        .str("bt_mac", &bt_mac);
                    bridge.send_json_line(&hb.finish());
                }
            }
        }

        if dirty {
            ws_hub.broadcast_snapshot(st.to_hud_snapshot_json());
        }
    }
}

#[derive(Debug, PartialEq, Eq)]
enum ApprovalAudio {
    Speak(String),
    Chime,
    Silent,
}

fn normalize_notify_mode(raw: &str, default_val: &str) -> String {
    match raw.trim().to_ascii_lowercase().as_str() {
        "off" | "mute" | "none" => "off".to_string(),
        "chime" | "beep" | "tone" => "chime".to_string(),
        "tts" | "voice" | "speech" => "tts".to_string(),
        _ => default_val.to_string(),
    }
}

/// Decide local pen audio for `approval_request`:
/// - `speak` non-empty -> Speak(text)
/// - else `chime` non-empty -> Chime (no speech)
/// - else if either `speak` or `chime` was explicitly present (e.g. `""`) -> Silent
/// - else (both keys absent) -> fallback Speak("请审批")
fn approval_audio_action(val: &JsonValue) -> ApprovalAudio {
    let speak_field = val.get("speak");
    let chime_field = val.get("chime");

    if let Some(JsonValue::Str(s)) = speak_field {
        if !s.trim().is_empty() {
            return ApprovalAudio::Speak(s.clone());
        }
    }
    if let Some(JsonValue::Str(c)) = chime_field {
        if !c.trim().is_empty() {
            return ApprovalAudio::Chime;
        }
    }
    if speak_field.is_some() || chime_field.is_some() {
        return ApprovalAudio::Silent;
    }
    ApprovalAudio::Speak("请审批".to_string())
}

fn handle_host_json(
    st: &mut DaemonState,
    line: &str,
    bridge: &HostBridge,
    player: &AudioPlayer,
    audio_stream: &AudioStreamHandle,
) -> bool {
    let Ok(val) = JsonValue::parse(line) else {
        eprintln!("[host] Ignored invalid JSON line: {}", line);
        return false;
    };

    let Some(msg_type) = val.get_str("type") else {
        return false;
    };

    match msg_type {
        "state" => {
            if let Some(status) = val.get_str("status") {
                if !status.is_empty() {
                    st.agent_status = status.to_string();
                }
            }
            if let Some(model) = val.get_str("model") {
                let clean = strip_unsupported_glyphs(model);
                if !clean.is_empty() {
                    st.model_name = clean;
                }
            }
            if let Some(q) = val.get_f64("quota_pct") {
                st.quota_pct = (q.round() as i64).clamp(0, 100);
            }
            if let Some(ql) = val.get_str("quota_label") {
                let clean = strip_unsupported_glyphs(ql);
                if !clean.is_empty() {
                    st.quota_label = clean;
                }
            }
            if let Some(focus) = val.get_str("focus") {
                let clean = strip_unsupported_glyphs(focus);
                if !clean.is_empty() {
                    st.focus_text = clean;
                }
            }
            if let Some(last) = val.get_str("last_text") {
                let clean = strip_unsupported_glyphs(last);
                if !clean.is_empty() {
                    st.last_text = clean;
                }
            }
            if let Some(qt_val) = val.get("queued_text") {
                match qt_val {
                    JsonValue::Str(s) => {
                        st.queued_text = strip_unsupported_glyphs(s);
                    }
                    JsonValue::Null => {
                        st.queued_text.clear();
                    }
                    _ => {}
                }
            }
            if let Some(ct_val) = val.get("conversation_title") {
                match ct_val {
                    JsonValue::Str(s) => {
                        st.conversation_title = strip_unsupported_glyphs(s);
                    }
                    JsonValue::Null => {
                        st.conversation_title.clear();
                    }
                    _ => {}
                }
            }
            if let Some(qg_val @ JsonValue::Array(_)) = val.get("quota_groups") {
                st.quota_groups_json = qg_val.to_sanitized_json(&strip_unsupported_glyphs);
            }
            if let Some(cv_val @ JsonValue::Array(_)) = val.get("conversations") {
                st.conversations_json = cv_val.to_sanitized_json(&strip_unsupported_glyphs);
            }
            if let Some(nc) = val.get_str("notify_on_complete") {
                st.notify_on_complete = normalize_notify_mode(nc, &st.notify_on_complete);
            }
            if let Some(na) = val.get_str("notify_on_approval") {
                st.notify_on_approval = normalize_notify_mode(na, &st.notify_on_approval);
            }
            if let Some(mode_s) = val.get_str("mode") {
                if let Some(m) = WandMode::from_str(mode_s) {
                    st.mode = m;
                }
            }
            if let Some(speak) = val.get_str("speak") {
                if !speak.trim().is_empty() {
                    player.speak(speak, ChimeKind::Info);
                }
            }
            true
        }

        "approval_request" => {
            let id = val.get_str("id").unwrap_or("req-0").to_string();
            let tool = strip_unsupported_glyphs(val.get_str("tool").unwrap_or("Command"));
            let summary = strip_unsupported_glyphs(
                val.get_str("summary").unwrap_or("请求执行敏感操作"),
            );
            let command = strip_unsupported_glyphs(val.get_str("command").unwrap_or(""));
            let timeout_sec = val
                .get_i64("timeout")
                .filter(|&t| t > 0)
                .map(|t| t as u32)
                .unwrap_or(45);

            st.last_approval_sec_broadcast = timeout_sec;
            st.approval = Some(ApprovalModal {
                id,
                tool,
                summary: summary.clone(),
                command,
                timeout_sec,
                started_at: Instant::now(),
            });
            st.ensure_screen_on();

            match approval_audio_action(&val) {
                ApprovalAudio::Speak(text) => player.speak(text, ChimeKind::ApprovalAlert),
                ApprovalAudio::Chime => player.chime(ChimeKind::ApprovalAlert),
                ApprovalAudio::Silent => {}
            }
            true
        }

        "play_chime" => {
            let kind = match val.get_str("kind").unwrap_or("info") {
                "complete" | "done" | "allow" => ChimeKind::ConfirmAllow,
                "approval" | "alert" => ChimeKind::ApprovalAlert,
                "deny" | "error" => ChimeKind::ConfirmDeny,
                _ => ChimeKind::Info,
            };
            player.chime(kind);
            false
        }

        "approval_clear" => {
            let clear_id = val.get_str("id").unwrap_or("");
            let should_clear = match &st.approval {
                Some(ap) => clear_id.is_empty() || ap.id == clear_id,
                None => false,
            };
            if should_clear {
                st.approval = None;
                true
            } else {
                false
            }
        }

        "tts_speak" => {
            if let Some(text) = val.get_str("text") {
                if !text.trim().is_empty() {
                    player.speak(text, ChimeKind::Info);
                }
            }
            false
        }

        "play_wav" => {
            if let Some(b64) = val.get_str("audio_b64") {
                if let Ok(wav_bytes) = base64_decode(b64) {
                    if !wav_bytes.is_empty() {
                        player.play_wav(wav_bytes);
                    }
                }
            }
            false
        }

        "pcm_chunk" => {
            if let Some(b64) = val.get_str("audio_b64") {
                if let Ok(pcm) = base64_decode(b64) {
                    if !pcm.is_empty() {
                        audio_stream.push_pcm(pcm);
                    }
                }
            }
            false
        }

        "set_volume" => {
            if let Some(raw_vol) = val.get_f64("volume") {
                let vol = (raw_vol.round() as i32).clamp(0, 100) as u8;
                st.volume = vol;
                player.set_volume(vol);
                save_volume_to_disk(vol);
                sync_alsa_mixer_best_effort(vol);
                eprintln!("[audio] Speaker volume set to {}%", vol);
                return true;
            }
            false
        }

        "key_bindings" => {
            if st.bindings.apply_from_json(&val) {
                if fs::metadata("/userdata/vibewand").is_ok() {
                    let _ = fs::write(KEY_BINDINGS_PATH, format!("{}\n", line));
                }
                eprintln!(
                    "[bindings] Updated: vol_up={}, vol_down={}, power={}",
                    st.bindings.vol_up, st.bindings.vol_down, st.bindings.power
                );
                st.focus_text = "按键映射方案已同步".to_string();
                return true;
            }
            false
        }

        "ping" => {
            let mut pong = JsonBuilder::new();
            pong.str("type", "pong");
            bridge.send_json_line(&pong.finish());
            false
        }

        _ => false,
    }
}

fn handle_key_event(
    st: &mut DaemonState,
    kev: KeyEvent,
    app_tx: &Sender<AppEvent>,
    ws_hub: &WsHub,
    bridge: &HostBridge,
    recording_active: &Arc<AtomicBool>,
    stream_stop: &Arc<AtomicBool>,
) -> bool {
    // 1. Pen-Tip switch (`KEY_CAMERA = 212`): Optical Pen Mouse active indicator!
    if kev.code == KEY_CAMERA {
        if kev.pressed {
            st.ensure_screen_on();
            st.mouse_active = true;
            st.mouse_released_at = None;
            // Cancel any ongoing physical-key PTT if user pressed pen tip onto desk
            if matches!(st.ptt_source, Some(PttSource::Key(_))) {
                cancel_ptt(st);
            }
        } else {
            st.mouse_active = false;
            st.mouse_released_at = Some(Instant::now());
        }
        return true;
    }

    // Track physical volume button hold state & wake screen on volume button press
    if kev.code == KEY_VOLUMEUP {
        st.volup_held = kev.pressed;
        if kev.pressed {
            st.ensure_screen_on();
        }
    } else if kev.code == KEY_VOLUMEDOWN {
        st.voldown_held = kev.pressed;
        if kev.pressed {
            st.ensure_screen_on();
        }
    }

    // 2. Power button: short press toggles sleep/wake (outside 850ms mouse right-click guard);
    //    2.5s long press (tracked in Tick100ms) works anytime to trigger safe shutdown.
    if kev.code == KEY_POWER {
        eprintln!("[input] KEY_POWER {}", if kev.pressed { "DOWN" } else { "UP" });
        if kev.pressed {
            let in_power_mouse_guard = st.mouse_active
                || st
                    .mouse_released_at
                    .map(|t| t.elapsed() < Duration::from_millis(850))
                    .unwrap_or(false);
            st.power_down_at = Some(Instant::now());
            st.power_long_fired = false;
            st.power_hold_stage = 0;
            st.power_hold_started_in_mouse = in_power_mouse_guard;
            st.power_woke_on_press = false;

            if !in_power_mouse_guard {
                let currently_on = st.screen_on && read_backlight_is_on();
                if !currently_on {
                    st.set_screen_power(true);
                    st.power_woke_on_press = true;
                    return true;
                }
            }
            return false;
        } else {
            let down_at = st.power_down_at.take();
            let long_fired = st.power_long_fired;
            let woke_on_press = st.power_woke_on_press;
            let started_in_mouse = st.power_hold_started_in_mouse;
            let had_stage = st.power_hold_stage > 0;
            st.power_long_fired = false;
            st.power_woke_on_press = false;
            st.power_hold_started_in_mouse = false;
            st.power_hold_stage = 0;

            if long_fired {
                return false;
            }
            if started_in_mouse || woke_on_press {
                return had_stage;
            }
            let held_ms = down_at.map(|t| t.elapsed().as_millis() as u64).unwrap_or(0);
            if held_ms < 1500 {
                let pwr_bind = st.bindings.power.as_str();
                if matches!(
                    pwr_bind,
                    "" | "none" | "disabled" | "default" | "power" | "mouse_right" | "screen_toggle"
                ) {
                    cancel_ptt(st);
                    st.set_screen_power(false);
                    return true;
                }
                let mut msg = JsonBuilder::with_capacity(128);
                msg.str("type", "key_action")
                    .str("key", "power")
                    .str("mode", "default_mode")
                    .str("action", pwr_bind);
                if bridge.send_json_line(&msg.finish()) {
                    st.focus_text = format!("已触发按键动作: {}", pwr_bind);
                } else {
                    st.focus_text = format!("电脑未连接，无法执行 {}", pwr_bind);
                }
                return true;
            }
            return had_stage;
        }
    } else if st.in_mouse_guard() {
        return false;
    }

    // Lookup bound action for this key in default_mode
    let Some((key_slot, action_raw)) = st.bindings.action_for_code(kev.code) else {
        return false;
    };
    let action = action_raw.to_string();

    // 3. During Approval Modal, touchscreen handles [批准] / [拒绝] by default (#8),
    //    unless the key is explicitly bound to approve/deny.
    if st.approval.is_some() {
        if kev.pressed {
            match action.as_str() {
                "approve" | "approval_allow" => {
                    submit_approval_decision(st, None, "allow", bridge);
                    return true;
                }
                "deny" | "approval_deny" => {
                    submit_approval_decision(st, None, "deny", bridge);
                    return true;
                }
                _ => {}
            }
        }
        return false;
    }

    // If user holds both Vol+ and Vol- simultaneously, cancel PTT cleanly
    if st.volup_held && st.voldown_held {
        if st.recorder.is_some() {
            cancel_ptt(st);
            return true;
        }
        return false;
    }

    // 4. Execute bound action (default: Vol+ => ptt_code_input, Vol- => ptt_agent_chat)
    match action.as_str() {
        "ptt_code_input" | "code_input" | "voice_code" => {
            if kev.pressed {
                if st.mode != WandMode::CodeInput {
                    st.mode = WandMode::CodeInput;
                    send_mode_change(st, bridge);
                }
                start_ptt(
                    st,
                    PttSource::Key(kev.code),
                    app_tx,
                    bridge,
                    recording_active,
                )
            } else if st.ptt_source == Some(PttSource::Key(kev.code)) {
                stop_ptt_and_send(st, bridge)
            } else {
                false
            }
        }

        "ptt_agent_chat" | "agent_chat" | "voice_chat" => {
            if kev.pressed {
                if st.mode != WandMode::AgentChat {
                    st.mode = WandMode::AgentChat;
                    send_mode_change(st, bridge);
                }
                start_ptt(
                    st,
                    PttSource::Key(kev.code),
                    app_tx,
                    bridge,
                    recording_active,
                )
            } else if st.ptt_source == Some(PttSource::Key(kev.code)) {
                stop_ptt_and_send(st, bridge)
            } else {
                false
            }
        }

        "speak_status" | "status_tts" => false,

        "toggle_mode" => {
            if kev.pressed && st.recorder.is_none() {
                toggle_wand_mode(st, bridge);
                return true;
            }
            false
        }

        "switch_stock" | "stock_dicpen" => {
            if kev.pressed {
                trigger_switch_to_stock_os(st, ws_hub, stream_stop);
            }
            false
        }

        "" | "none" | "disabled" | "default" | "power" | "mouse_right" => false,

        // Custom host-executed action (e.g. "hotkey:Ctrl+S", "ctrl_z", "enter", "mouse_left", ...)
        custom => {
            if kev.pressed {
                let mut msg = JsonBuilder::with_capacity(128);
                msg.str("type", "key_action")
                    .str("key", key_slot)
                    .str("mode", "default_mode")
                    .str("action", custom);
                if bridge.send_json_line(&msg.finish()) {
                    st.focus_text = format!("已触发按键动作: {}", custom);
                } else {
                    st.focus_text = format!("电脑未连接，无法执行 {}", custom);
                }
                return true;
            }
            false
        }
    }
}

fn handle_ui_command(
    st: &mut DaemonState,
    raw: &str,
    app_tx: &Sender<AppEvent>,
    ws_hub: &WsHub,
    bridge: &HostBridge,
    bt_agent: &BtAgentHandle,
    player: &AudioPlayer,
    recording_active: &Arc<AtomicBool>,
    stream_stop: &Arc<AtomicBool>,
) -> bool {
    let Ok(val) = JsonValue::parse(raw) else {
        return false;
    };
    let Some(action) = val.get_str("action") else {
        return false;
    };

    match action {
        "toggle_mode" => {
            if st.recorder.is_none() {
                toggle_wand_mode(st, bridge);
                return true;
            }
            false
        }
        "set_mode" => {
            if let Some(m_str) = val.get_str("mode") {
                if let Some(m) = WandMode::from_str(m_str) {
                    if st.mode != m && st.recorder.is_none() {
                        st.mode = m;
                        send_mode_change(st, bridge);
                        return true;
                    }
                }
            }
            false
        }
        "ptt_down" => {
            if st.approval.is_none() {
                if let Some(m_str) = val.get_str("mode") {
                    if let Some(m) = WandMode::from_str(m_str) {
                        if st.mode != m {
                            st.mode = m;
                            send_mode_change(st, bridge);
                        }
                    }
                }
                return start_ptt(
                    st,
                    PttSource::Touch,
                    app_tx,
                    bridge,
                    recording_active,
                );
            }
            false
        }
        "ptt_up" => {
            if st.ptt_source == Some(PttSource::Touch) {
                return stop_ptt_and_send(st, bridge);
            }
            false
        }
        "speak_status" | "pet_tap" => {
            // Silent by design (#93): never announce quota or tutorials on accidental touch
            false
        }
        "send_queued_now" => {
            let mut msg = JsonBuilder::new();
            msg.str("type", "send_queued_now");
            bridge.send_json_line(&msg.finish());
            st.queued_text.clear();
            st.focus_text = "已触发立即插队发送".to_string();
            true
        }
        "delete_queued_msg" => {
            let mut msg = JsonBuilder::new();
            msg.str("type", "delete_queued_msg");
            bridge.send_json_line(&msg.finish());
            st.queued_text.clear();
            st.focus_text = "已删除排队消息".to_string();
            true
        }
        "set_brightness" => {
            if let Some(raw_pct) = val.get_f64("pct") {
                let pct = (raw_pct.round() as i32).clamp(20, 100) as u8;
                st.brightness_pct = pct;
                st.screen_brightness = brightness_pct_to_raw(pct);
                st.set_screen_power(true);
                save_brightness_pct_to_disk(pct);
                return true;
            }
            false
        }
        "set_volume" => {
            if let Some(raw_vol) = val.get_f64("volume") {
                let vol = (raw_vol.round() as i32).clamp(0, 100) as u8;
                st.volume = vol;
                player.set_volume(vol);
                save_volume_to_disk(vol);
                sync_alsa_mixer_best_effort(vol);
                let mut msg = JsonBuilder::new();
                msg.str("type", "volume_change").i64("volume", vol as i64);
                bridge.send_json_line(&msg.finish());
                return true;
            }
            false
        }
        "set_notify_settings" => {
            let mut preview: Option<ChimeKind> = None;
            if let Some(nc) = val.get_str("notify_on_complete") {
                let norm = normalize_notify_mode(nc, &st.notify_on_complete);
                if norm == "chime" && st.notify_on_complete != "chime" {
                    preview = Some(ChimeKind::ConfirmAllow);
                }
                st.notify_on_complete = norm;
            }
            if let Some(na) = val.get_str("notify_on_approval") {
                let norm = normalize_notify_mode(na, &st.notify_on_approval);
                if norm == "chime" && st.notify_on_approval != "chime" {
                    preview = Some(ChimeKind::ApprovalAlert);
                }
                st.notify_on_approval = norm;
            }
            let mut msg = JsonBuilder::new();
            msg.str("type", "notify_settings")
                .str("notify_on_complete", &st.notify_on_complete)
                .str("notify_on_approval", &st.notify_on_approval);
            bridge.send_json_line(&msg.finish());
            if let Some(kind) = preview {
                player.chime(kind);
            }
            true
        }
        "wifi_reconnect" => {
            st.focus_text = "正在重连 Wi-Fi...".to_string();
            trigger_wifi_reconnect_async();
            true
        }
        "wifi_scan" => {
            net_tools::spawn_wifi_scan(ws_hub.clone(), strip_unsupported_glyphs);
            false
        }
        "wifi_connect" => {
            let ssid = val.get_str("ssid").unwrap_or("").to_string();
            let password = val.get_str("password").unwrap_or("").to_string();
            let net_id = val.get_i64("net_id").unwrap_or(-1) as i32;
            if !ssid.is_empty() || net_id >= 0 {
                net_tools::spawn_wifi_connect(
                    ws_hub.clone(),
                    ssid,
                    password,
                    net_id,
                    strip_unsupported_glyphs,
                );
            }
            false
        }
        "bt_toggle" => {
            let next = val.get_bool("enabled").unwrap_or(!st.bt_enabled);
            st.bt_enabled = next;
            set_bt_discoverable_async(next);
            true
        }
        "bt_scan" => {
            net_tools::spawn_bt_scan(ws_hub.clone(), strip_unsupported_glyphs);
            false
        }
        "bt_connect_device" => {
            let mac = val.get_str("mac").unwrap_or("").to_string();
            let name = val.get_str("name").unwrap_or("").to_string();
            if !mac.is_empty() {
                if !bt_agent.pair_device(mac.clone(), name.clone()) {
                    net_tools::spawn_bt_connect(
                        ws_hub.clone(),
                        mac,
                        name,
                        strip_unsupported_glyphs,
                    );
                }
            }
            false
        }
        "switch_conversation" => {
            let id = val.get_str("id").unwrap_or("");
            let title = val.get_str("title").unwrap_or("");
            let mut msg = JsonBuilder::with_capacity(160);
            msg.str("type", "switch_conversation")
                .str("id", id)
                .str("title", title);
            bridge.send_json_line(&msg.finish());
            let clean_title = strip_unsupported_glyphs(title);
            if !clean_title.is_empty() {
                st.conversation_title = clean_title;
            }
            st.focus_text = "正在切换对话...".to_string();
            true
        }
        "refresh_conversations" => {
            let mut msg = JsonBuilder::new();
            msg.str("type", "refresh_conversations");
            bridge.send_json_line(&msg.finish());
            false
        }
        "poweroff" => {
            trigger_safe_poweroff(st, stream_stop);
        }
        "approval_reply" => {
            let decision = val.get_str("decision").unwrap_or("deny");
            let id_opt = val.get_str("id");
            submit_approval_decision(st, id_opt, decision, bridge);
            true
        }
        "switch_stock" => {
            trigger_switch_to_stock_os(st, ws_hub, stream_stop);
        }
        _ => false,
    }
}

fn cancel_ptt(st: &mut DaemonState) {
    if let Some(rec) = st.recorder.take() {
        let _ = rec.stop();
    }
    st.ptt_source = None;
    st.rms_level = 0.0;
    st.rec_ms = 0;
}

fn start_ptt(
    st: &mut DaemonState,
    source: PttSource,
    app_tx: &Sender<AppEvent>,
    bridge: &HostBridge,
    recording_active: &Arc<AtomicBool>,
) -> bool {
    if st.recorder.is_some() {
        return false;
    }

    let (rms_tx, rms_rx) = mpsc::channel::<(f32, u64)>();
    let tx = app_tx.clone();
    thread::spawn(move || {
        while let Ok((rms, ms)) = rms_rx.recv() {
            if tx.send(AppEvent::RmsTick(rms, ms)).is_err() {
                break;
            }
        }
    });

    match PttRecorder::start(recording_active.clone(), rms_tx) {
        Ok(rec) => {
            st.recorder = Some(rec);
            st.ptt_source = Some(source);
            st.rms_level = 0.08;
            st.rec_ms = 0;

            let mut msg = JsonBuilder::new();
            msg.str("type", "ptt_start").str("mode", st.mode.as_str());
            bridge.send_json_line(&msg.finish());
            true
        }
        Err(e) => {
            eprintln!("[audio] Failed to start PTT recording: {}", e);
            st.focus_text = format!("麦克风启动失败: {}", e);
            true
        }
    }
}

fn stop_ptt_and_send(st: &mut DaemonState, bridge: &HostBridge) -> bool {
    let Some(rec) = st.recorder.take() else {
        return false;
    };
    st.ptt_source = None;
    st.rms_level = 0.0;
    let recorded_ms = st.rec_ms;
    st.rec_ms = 0;

    match rec.stop() {
        Some(wav_bytes) => {
            let b64 = base64_encode(&wav_bytes);
            let mut msg = JsonBuilder::with_capacity(128 + b64.len());
            msg.str("type", "ptt_audio")
                .str("mode", st.mode.as_str())
                .str("format", "wav_s16le_16k")
                .str("audio_b64", &b64);

            if bridge.send_json_line(&msg.finish()) {
                st.agent_status = "running".to_string();
                let tag = match st.mode {
                    WandMode::CodeInput => "写码听写",
                    WandMode::AgentChat => "Agent对话",
                };
                st.focus_text = format!(
                    "{} {:.1}s 已发送，等待响应...",
                    tag,
                    (recorded_ms.max(200) as f32) / 1000.0
                );
            } else {
                st.focus_text = "电脑尚未连接，语音未能发送".to_string();
            }
        }
        None => {
            st.focus_text = "按住音量+写代码，按住音量-与小反对话".to_string();
        }
    }
    true
}

fn toggle_wand_mode(st: &mut DaemonState, bridge: &HostBridge) {
    st.mode = st.mode.toggle();
    send_mode_change(st, bridge);
}

fn send_mode_change(st: &DaemonState, bridge: &HostBridge) {
    let mut msg = JsonBuilder::new();
    msg.str("type", "mode_change").str("mode", st.mode.as_str());
    bridge.send_json_line(&msg.finish());
}

fn submit_approval_decision(
    st: &mut DaemonState,
    explicit_id: Option<&str>,
    decision: &str,
    bridge: &HostBridge,
) {
    let normalized = if decision == "allow" { "allow" } else { "deny" };
    let id = explicit_id
        .map(|s| s.to_string())
        .or_else(|| st.approval.as_ref().map(|a| a.id.clone()))
        .unwrap_or_default();

    st.approval = None;

    if !id.is_empty() {
        let mut reply = JsonBuilder::new();
        reply
            .str("type", "approval_reply")
            .str("id", &id)
            .str("decision", normalized);
        bridge.send_json_line(&reply.finish());
    }

    if normalized == "allow" {
        st.focus_text = "已在魔棒触控屏批准命令执行".to_string();
    } else {
        st.focus_text = "已在魔棒触控屏拒绝命令执行".to_string();
    }
}

fn trigger_switch_to_stock_os(
    st: &mut DaemonState,
    ws_hub: &WsHub,
    stream_stop: &Arc<AtomicBool>,
) -> ! {
    eprintln!("[vibewandd] Switching to Stock Sogou Dicpen OS...");
    stream_stop.store(true, Ordering::Relaxed);
    cancel_ptt(st);
    set_backlight(true, st.screen_brightness);
    let _ = fs::write(SWITCH_STOCK_FLAG, b"1\n");

    let mut msg = JsonBuilder::new();
    msg.str("type", "switching_stock");
    ws_hub.broadcast_ephemeral(&msg.finish());

    let _ = Command::new("killall").args(["-q", "aplay"]).status();
    let _ = Command::new("killall").arg("qmlscene").status();
    std::process::exit(42);
}

fn trigger_safe_poweroff(st: &mut DaemonState, stream_stop: &Arc<AtomicBool>) -> ! {
    eprintln!("[vibewandd] Safe poweroff requested...");
    stream_stop.store(true, Ordering::Relaxed);
    cancel_ptt(st);
    let _ = Command::new("killall")
        .args(["-q", "penmoused", "qmlscene"])
        .status();
    set_backlight(false, st.screen_brightness);
    let _ = Command::new("sync").status();
    let _ = Command::new("/sbin/poweroff").status();
    thread::sleep(Duration::from_millis(1500));
    let _ = Command::new("/sbin/poweroff").arg("-f").status();
    let _ = Command::new("poweroff").arg("-f").status();
    let _ = Command::new("/sbin/reboot").arg("-p").status();
    std::process::exit(0);
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_key_bindings_parse_nested_and_flat() {
        let mut kb = KeyBindings::default();
        assert_eq!(kb.vol_up, "ptt_code_input");
        assert_eq!(kb.vol_down, "ptt_agent_chat");
        assert_eq!(kb.power, "");

        let nested = JsonValue::parse(
            r#"{"type":"key_bindings","bindings":{"default_mode":{"vol_up":"hotkey:Ctrl+S","vol_down":{"action":"speak_status","label":"播报"},"power":"hotkey:Enter"}}}"#,
        )
        .unwrap();
        assert!(kb.apply_from_json(&nested));
        assert_eq!(kb.vol_up, "hotkey:Ctrl+S");
        assert_eq!(kb.vol_down, "speak_status");
        assert_eq!(kb.power, "hotkey:Enter");

        let flat = JsonValue::parse(
            r#"{"type":"key_bindings","default_mode":{"volume_up":"ptt_code_input","volume_down":"ptt_agent_chat","power_key":""}}"#,
        )
        .unwrap();
        assert!(kb.apply_from_json(&flat));
        assert_eq!(kb.vol_up, "ptt_code_input");
        assert_eq!(kb.vol_down, "ptt_agent_chat");
        assert_eq!(kb.power, "");
    }

    #[test]
    fn test_strip_unsupported_glyphs() {
        assert_eq!(
            strip_unsupported_glyphs("⚠ 🎙 🖱 ✦ ⚡ ⌨ ✓ ✕ 你好 · Vibe 100% + - >▽<"),
            "你好 · Vibe 100% + - ><"
        );
        assert_eq!(
            strip_unsupported_glyphs("  🚀  正在执行：git push --force\n下一行 "),
            "正在执行：git push --force 下一行"
        );
    }

    #[test]
    fn test_approval_audio_action_modes() {
        let explicit_speak =
            JsonValue::parse(r#"{"type":"approval_request","speak":"请审批","chime":""}"#).unwrap();
        assert_eq!(
            approval_audio_action(&explicit_speak),
            ApprovalAudio::Speak("请审批".to_string())
        );

        let chime_only =
            JsonValue::parse(r#"{"type":"approval_request","speak":"","chime":"approval"}"#)
                .unwrap();
        assert_eq!(approval_audio_action(&chime_only), ApprovalAudio::Chime);

        // Explicit empty speak & chime => silent (host plays play_wav or off mode)
        let silent =
            JsonValue::parse(r#"{"type":"approval_request","speak":"","chime":""}"#).unwrap();
        assert_eq!(approval_audio_action(&silent), ApprovalAudio::Silent);

        let explicit_empty_speak_only =
            JsonValue::parse(r#"{"type":"approval_request","speak":""}"#).unwrap();
        assert_eq!(
            approval_audio_action(&explicit_empty_speak_only),
            ApprovalAudio::Silent
        );

        // Both keys completely absent => fallback "请审批"
        let missing = JsonValue::parse(r#"{"type":"approval_request","id":"a1"}"#).unwrap();
        assert_eq!(
            approval_audio_action(&missing),
            ApprovalAudio::Speak("请审批".to_string())
        );
    }

    #[test]
    fn test_hud_snapshot_exports_clean_queued_text() {
        let mut st = DaemonState::new();
        st.queued_text = "🚀 帮我重构 auth.rs".to_string();
        st.conversation_title = "✨ 搜狗糖猫词典笔识别状态".to_string();
        let snap = JsonValue::parse(&st.to_hud_snapshot_json()).unwrap();
        assert_eq!(snap.get_str("queued_text"), Some("帮我重构 auth.rs"));
        assert_eq!(
            snap.get_str("conversation_title"),
            Some("搜狗糖猫词典笔识别状态")
        );

        st.queued_text.clear();
        st.conversation_title.clear();
        let snap2 = JsonValue::parse(&st.to_hud_snapshot_json()).unwrap();
        assert_eq!(snap2.get_str("queued_text"), Some(""));
        assert_eq!(snap2.get_str("conversation_title"), Some(""));
    }

    #[test]
    fn test_quota_groups_and_conversations_sanitized_json() {
        let mut st = DaemonState::new();
        let qg = JsonValue::parse(
            r#"[{"label":"⚡ Claude Opus 5.5","pct":92,"reset":"18:25"},{"label":"Gemini 4 Neon","pct":45,"reset":"17:47"}]"#,
        )
        .unwrap();
        let cv = JsonValue::parse(
            r#"[{"id":"c1","title":"🚀 魔棒调试","running":true,"active":true}]"#,
        )
        .unwrap();
        st.quota_groups_json = qg.to_sanitized_json(&strip_unsupported_glyphs);
        st.conversations_json = cv.to_sanitized_json(&strip_unsupported_glyphs);

        let snap = JsonValue::parse(&st.to_hud_snapshot_json()).unwrap();
        let qarr = snap.get_array("quota_groups").unwrap();
        assert_eq!(qarr.len(), 2);
        assert_eq!(qarr[0].get_str("label"), Some("Claude Opus 5.5"));
        assert_eq!(qarr[0].get_i64("pct"), Some(92));

        let carr = snap.get_array("conversations").unwrap();
        assert_eq!(carr.len(), 1);
        assert_eq!(carr[0].get_str("title"), Some("魔棒调试"));
        assert_eq!(carr[0].get_bool("running"), Some(true));
        assert_eq!(brightness_pct_to_raw(20), 51);
        assert_eq!(brightness_pct_to_raw(100), 255);
    }

    #[test]
    fn test_hud_snapshot_exports_screen_and_power_hold_state() {
        let mut st = DaemonState::new();
        let snap1 = JsonValue::parse(&st.to_hud_snapshot_json()).unwrap();
        assert_eq!(snap1.get_bool("screen_on"), Some(true));
        assert_eq!(snap1.get_i64("power_hold_stage"), Some(0));

        st.screen_on = false;
        st.power_hold_stage = 2;
        let snap2 = JsonValue::parse(&st.to_hud_snapshot_json()).unwrap();
        assert_eq!(snap2.get_bool("screen_on"), Some(false));
        assert_eq!(snap2.get_i64("power_hold_stage"), Some(2));
    }
}
