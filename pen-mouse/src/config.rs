//! Zero-dependency JSON configuration & wire-packet serializer for `penmoused`.
//! Supports live hot-reloading of `/userdata/vibewand/mouse_config.json`, automatic v1->v2
//! calibration migration, and host IP sync with `vibewandd` (`/tmp/vibewand_host.ip`).

use std::collections::HashMap;
use std::fs;
use std::time::SystemTime;

pub const MOUSE_CONFIG_PATH: &str = "/userdata/vibewand/mouse_config.json";
pub const VIBEWAND_CONFIG_PATH: &str = "/userdata/vibewand/config.json";
pub const VIBEWAND_HOST_IP_FILE: &str = "/tmp/vibewand_host.ip";
pub const CURRENT_CONFIG_VERSION: u32 = 5;

pub const DEFAULT_UDP_PORT: u16 = 8768;
pub const DEFAULT_LOCAL_FORWARD_PORT: u16 = 18768;
pub const DEFAULT_DISCOVER_PORT: u16 = 8767;

#[derive(Clone, Debug)]
pub struct MouseConfig {
    /// Schema version for automatic migration of pre-fix v1 configs on device.
    pub config_version: u32,

    /// Primary V4L2 capture node (`rkisp1_mainpath` = `/dev/video0`, fallback `/dev/video1`).
    pub video_device: String,
    /// OV7251 (640x480) hardware crop matching physical pen-tip optical window.
    pub crop_left: i32,
    pub crop_top: i32,
    pub crop_width: u32,
    pub crop_height: u32,
    /// ISP output luma dimensions (128x96 @ 120fps = 2x hardware binning of 256x192 window).
    pub frame_width: u32,
    pub frame_height: u32,
    pub fps: u32,
    /// Keep V4L2 stream warm for N ms after pen lift so double-taps & re-lifts have 0ms wake latency.
    pub idle_keep_warm_ms: u64,

    /// Macro fill-light sysfs brightness path & active brightness (0..=255).
    pub led_path: String,
    pub led_brightness: u8,
    /// Number of initial frames to skip for motion after LED turns on (avoids flash/3A transient jump).
    pub led_settle_frames: u32,

    /// Sensor-to-desk coordinate orientation calibration.
    /// Real-hardware verified on Sogou S10 (TR205): `swap_xy = true, invert_x = false, invert_y = true`.
    pub swap_xy: bool,
    pub invert_x: bool,
    pub invert_y: bool,

    /// Pointer speed, ballistics, confidence gates & One-Euro adaptive dual-stage smoothing.
    pub sensitivity: f32,
    pub accel_factor: f32,
    pub accel_knee: f32,
    pub deadzone: f32,
    pub one_euro_min_cutoff: f32,
    pub one_euro_beta: f32,
    pub one_euro_d_cutoff: f32,
    /// Legacy EMA fields retained for config backwards compatibility.
    pub ema_alpha_slow: f32,
    pub ema_alpha_fast: f32,
    /// Minimum spatial gradient energy (SQUAL) inside 64x64 center ROI to accept motion.
    pub min_squal: u32,
    /// Minimum peak-to-valley match contrast ratio `(far_ssd - best_ssd) / far_ssd` (`0.0..0.9`).
    pub min_valley_ratio: f32,
    /// Maximum plausible raw sensor pixel shift per 120Hz frame before spike rejection/clamping.
    pub max_raw_step: f32,
    /// Maximum single-frame velocity jump (sensor px/frame) allowed without strong SNR lock.
    pub max_jump_delta: f32,
    /// Hard output screen pixel cap per single 120Hz frame (prevents cursor teleports).
    pub max_out_step: i32,

    /// Ergonomic button & gesture timings.
    pub double_tap_ms: u64,
    pub drag_hold_ms: u64,
    pub post_lift_right_click_ms: u64,

    /// Touchscreen (`event1` cst3xx) scroll wheel parameters during mouse mode.
    pub enable_touch_wheel: bool,
    pub scroll_step_px: i32,
    pub scroll_invert: bool,

    /// Network targets.
    pub udp_port: u16,
    pub local_forward_port: u16,
    pub host_ips: Vec<String>,
}

impl Default for MouseConfig {
    fn default() -> Self {
        Self {
            config_version: CURRENT_CONFIG_VERSION,

            video_device: "/dev/video0".to_string(),
            crop_left: 196,
            crop_top: 200,
            crop_width: 256,
            crop_height: 192,
            frame_width: 128,
            frame_height: 96,
            fps: 120,
            idle_keep_warm_ms: 3000,

            led_path: "/sys/class/leds/camera-led/brightness".to_string(),
            led_brightness: 195,
            led_settle_frames: 4,

            // Hardware-calibrated for TR205 optical prism (180-deg fix per real-device test #105)
            swap_xy: true,
            invert_x: false,
            invert_y: true,

            sensitivity: 1.75,
            accel_factor: 0.45,
            accel_knee: 2.5,
            deadzone: 0.14,
            one_euro_min_cutoff: 6.5,
            one_euro_beta: 1.10,
            one_euro_d_cutoff: 1.8,
            ema_alpha_slow: 0.35,
            ema_alpha_fast: 0.85,
            min_squal: 1400,
            min_valley_ratio: 0.20,
            max_raw_step: 16.0,
            max_jump_delta: 7.5,
            max_out_step: 28,

            double_tap_ms: 320,
            drag_hold_ms: 250,
            post_lift_right_click_ms: 800,

            enable_touch_wheel: true,
            scroll_step_px: 18,
            scroll_invert: false,

            udp_port: DEFAULT_UDP_PORT,
            local_forward_port: DEFAULT_LOCAL_FORWARD_PORT,
            host_ips: vec![
                "192.168.137.1".to_string(),
                // Configured host LAN IP can be appended via /userdata/vibewand/mouse_config.json
                "127.0.0.1".to_string(),
            ],
        }
    }
}

impl MouseConfig {
    pub fn to_pretty_json(&self) -> String {
        let ips: Vec<String> = self
            .host_ips
            .iter()
            .map(|s| format!("\"{}\"", escape_json(s)))
            .collect();
        format!(
            "{{\n\
             \x20 \"config_version\": {},\n\
             \x20 \"video_device\": \"{}\",\n\
             \x20 \"crop_left\": {},\n\
             \x20 \"crop_top\": {},\n\
             \x20 \"crop_width\": {},\n\
             \x20 \"crop_height\": {},\n\
             \x20 \"frame_width\": {},\n\
             \x20 \"frame_height\": {},\n\
             \x20 \"fps\": {},\n\
             \x20 \"idle_keep_warm_ms\": {},\n\
             \x20 \"led_path\": \"{}\",\n\
             \x20 \"led_brightness\": {},\n\
             \x20 \"led_settle_frames\": {},\n\
             \x20 \"swap_xy\": {},\n\
             \x20 \"invert_x\": {},\n\
             \x20 \"invert_y\": {},\n\
             \x20 \"sensitivity\": {:.2},\n\
             \x20 \"accel_factor\": {:.2},\n\
             \x20 \"accel_knee\": {:.2},\n\
             \x20 \"deadzone\": {:.3},\n\
             \x20 \"one_euro_min_cutoff\": {:.2},\n\
             \x20 \"one_euro_beta\": {:.2},\n\
             \x20 \"one_euro_d_cutoff\": {:.2},\n\
             \x20 \"min_squal\": {},\n\
             \x20 \"min_valley_ratio\": {:.2},\n\
             \x20 \"max_raw_step\": {:.1},\n\
             \x20 \"max_jump_delta\": {:.1},\n\
             \x20 \"max_out_step\": {},\n\
             \x20 \"double_tap_ms\": {},\n\
             \x20 \"drag_hold_ms\": {},\n\
             \x20 \"post_lift_right_click_ms\": {},\n\
             \x20 \"enable_touch_wheel\": {},\n\
             \x20 \"scroll_step_px\": {},\n\
             \x20 \"scroll_invert\": {},\n\
             \x20 \"udp_port\": {},\n\
             \x20 \"local_forward_port\": {},\n\
             \x20 \"host_ips\": [{}]\n\
             }}\n",
            self.config_version,
            escape_json(&self.video_device),
            self.crop_left,
            self.crop_top,
            self.crop_width,
            self.crop_height,
            self.frame_width,
            self.frame_height,
            self.fps,
            self.idle_keep_warm_ms,
            escape_json(&self.led_path),
            self.led_brightness,
            self.led_settle_frames,
            self.swap_xy,
            self.invert_x,
            self.invert_y,
            self.sensitivity,
            self.accel_factor,
            self.accel_knee,
            self.deadzone,
            self.one_euro_min_cutoff,
            self.one_euro_beta,
            self.one_euro_d_cutoff,
            self.min_squal,
            self.min_valley_ratio,
            self.max_raw_step,
            self.max_jump_delta,
            self.max_out_step,
            self.double_tap_ms,
            self.drag_hold_ms,
            self.post_lift_right_click_ms,
            self.enable_touch_wheel,
            self.scroll_step_px,
            self.scroll_invert,
            self.udp_port,
            self.local_forward_port,
            ips.join(", ")
        )
    }

    pub fn load_or_init(path: &str) -> Self {
        let mut cfg = Self::default();
        // Merge shared host IPs from /userdata/vibewand/config.json first if present
        if let Ok(shared_raw) = fs::read_to_string(VIBEWAND_CONFIG_PATH) {
            if let Some(val) = MiniJson::parse(&shared_raw) {
                cfg.merge_host_ips_from_json(&val);
            }
        }

        if let Ok(raw) = fs::read_to_string(path) {
            if let Some(val) = MiniJson::parse(&raw) {
                let file_ver = val.get_f64("config_version").map(|v| v as u32).unwrap_or(1);
                if file_ver < CURRENT_CONFIG_VERSION {
                    // Auto-migrate stale v1 device config (fixes inverted axes + upgrades smoothing)
                    eprintln!(
                        "[config] Migrating {} from v{} -> v{} (axis 180-deg fix + One-Euro filter)",
                        path, file_ver, CURRENT_CONFIG_VERSION
                    );
                    cfg.merge_host_ips_from_json(&val);
                    if let Some(v) = val.get_f64("udp_port") {
                        if (1.0..=65535.0).contains(&v) {
                            cfg.udp_port = v as u16;
                        }
                    }
                    if let Some(v) = val.get_f64("led_brightness") {
                        cfg.led_brightness = (v as i32).clamp(0, 255) as u8;
                    }
                    cfg.config_version = CURRENT_CONFIG_VERSION;
                    let _ = fs::write(path, cfg.to_pretty_json());
                } else {
                    cfg.apply_json(&val);
                }
            }
        } else if path == MOUSE_CONFIG_PATH && fs::metadata("/userdata/vibewand").is_ok() {
            let _ = fs::write(path, cfg.to_pretty_json());
        }
        cfg
    }

    pub fn apply_json(&mut self, val: &MiniJson) {
        if let Some(v) = val.get_f64("config_version") {
            self.config_version = (v as u32).max(1);
        }
        if let Some(s) = val.get_str("video_device") {
            if !s.is_empty() {
                self.video_device = s.to_string();
            }
        }
        if let Some(v) = val.get_f64("crop_left") {
            self.crop_left = (v as i32).clamp(0, 608);
        }
        if let Some(v) = val.get_f64("crop_top") {
            self.crop_top = (v as i32).clamp(0, 464);
        }
        if let Some(v) = val.get_f64("crop_width") {
            self.crop_width = (v as u32).clamp(32, 640);
        }
        if let Some(v) = val.get_f64("crop_height") {
            self.crop_height = (v as u32).clamp(32, 480);
        }
        if let Some(v) = val.get_f64("frame_width") {
            self.frame_width = ((v as u32).clamp(64, 640)) & !7;
        }
        if let Some(v) = val.get_f64("frame_height") {
            self.frame_height = ((v as u32).clamp(64, 480)) & !7;
        }
        if let Some(v) = val.get_f64("fps") {
            self.fps = (v as u32).clamp(30, 120);
        }
        if let Some(v) = val.get_f64("idle_keep_warm_ms") {
            self.idle_keep_warm_ms = (v as u64).clamp(0, 60_000);
        }
        if let Some(s) = val.get_str("led_path") {
            if !s.is_empty() {
                self.led_path = s.to_string();
            }
        }
        if let Some(v) = val.get_f64("led_brightness") {
            self.led_brightness = (v as i32).clamp(0, 255) as u8;
        }
        if let Some(v) = val.get_f64("led_settle_frames") {
            self.led_settle_frames = (v as u32).clamp(0, 12);
        }
        if let Some(b) = val.get_bool("swap_xy") {
            self.swap_xy = b;
        }
        if let Some(b) = val.get_bool("invert_x") {
            self.invert_x = b;
        }
        if let Some(b) = val.get_bool("invert_y") {
            self.invert_y = b;
        }
        if let Some(v) = val.get_f64("sensitivity") {
            self.sensitivity = (v as f32).clamp(0.1, 20.0);
        }
        if let Some(v) = val.get_f64("accel_factor") {
            self.accel_factor = (v as f32).clamp(0.0, 5.0);
        }
        if let Some(v) = val.get_f64("accel_knee") {
            self.accel_knee = (v as f32).clamp(0.2, 20.0);
        }
        if let Some(v) = val.get_f64("deadzone") {
            self.deadzone = (v as f32).clamp(0.0, 2.0);
        }
        if let Some(v) = val.get_f64("one_euro_min_cutoff") {
            self.one_euro_min_cutoff = (v as f32).clamp(0.5, 60.0);
        }
        if let Some(v) = val.get_f64("one_euro_beta") {
            self.one_euro_beta = (v as f32).clamp(0.0, 10.0);
        }
        if let Some(v) = val.get_f64("one_euro_d_cutoff") {
            self.one_euro_d_cutoff = (v as f32).clamp(0.2, 30.0);
        }
        if let Some(v) = val.get_f64("ema_alpha_slow") {
            self.ema_alpha_slow = (v as f32).clamp(0.05, 1.0);
        }
        if let Some(v) = val.get_f64("ema_alpha_fast") {
            self.ema_alpha_fast = (v as f32).clamp(0.05, 1.0);
        }
        if let Some(v) = val.get_f64("min_squal") {
            self.min_squal = (v as u32).clamp(0, 100_000);
        }
        if let Some(v) = val.get_f64("min_valley_ratio") {
            self.min_valley_ratio = (v as f32).clamp(0.0, 0.9);
        }
        if let Some(v) = val.get_f64("max_raw_step") {
            self.max_raw_step = (v as f32).clamp(2.0, 32.0);
        }
        if let Some(v) = val.get_f64("max_jump_delta") {
            self.max_jump_delta = (v as f32).clamp(1.0, 32.0);
        }
        if let Some(v) = val.get_f64("max_out_step") {
            self.max_out_step = (v as i32).clamp(4, 120);
        }
        if let Some(v) = val.get_f64("double_tap_ms") {
            self.double_tap_ms = (v as u64).clamp(120, 700);
        }
        if let Some(v) = val.get_f64("drag_hold_ms") {
            self.drag_hold_ms = (v as u64).clamp(100, 700);
        }
        if let Some(v) = val.get_f64("post_lift_right_click_ms") {
            self.post_lift_right_click_ms = (v as u64).clamp(100, 2500);
        }
        if let Some(b) = val.get_bool("enable_touch_wheel") {
            self.enable_touch_wheel = b;
        }
        if let Some(v) = val.get_f64("scroll_step_px") {
            self.scroll_step_px = (v as i32).clamp(4, 120);
        }
        if let Some(b) = val.get_bool("scroll_invert") {
            self.scroll_invert = b;
        }
        if let Some(v) = val.get_f64("udp_port") {
            if (1.0..=65535.0).contains(&v) {
                self.udp_port = v as u16;
            }
        }
        if let Some(v) = val.get_f64("local_forward_port") {
            if (1.0..=65535.0).contains(&v) {
                self.local_forward_port = v as u16;
            }
        }
        self.merge_host_ips_from_json(val);
    }

    fn merge_host_ips_from_json(&mut self, val: &MiniJson) {
        let mut custom = Vec::new();
        if let Some(ip) = val.get_str("host_ip") {
            let trimmed = ip.trim();
            if !trimmed.is_empty() {
                custom.push(trimmed.to_string());
            }
        }
        if let Some(arr) = val.get_array("host_ips") {
            for item in arr {
                if let MiniJson::Str(s) = item {
                    let trimmed = s.trim();
                    if !trimmed.is_empty() && !custom.iter().any(|x| x == trimmed) {
                        custom.push(trimmed.to_string());
                    }
                }
            }
        }
        if !custom.is_empty() {
            for existing in &self.host_ips {
                if !custom.iter().any(|x| x == existing) {
                    custom.push(existing.clone());
                }
            }
            self.host_ips = custom;
        }
    }
}

pub struct ConfigWatcher {
    path: String,
    last_mtime: Option<SystemTime>,
}

impl ConfigWatcher {
    pub fn new(path: &str) -> Self {
        let last_mtime = fs::metadata(path).and_then(|m| m.modified()).ok();
        Self {
            path: path.to_string(),
            last_mtime,
        }
    }

    pub fn poll_reload(&mut self, cfg: &mut MouseConfig) -> bool {
        let Ok(meta) = fs::metadata(&self.path) else {
            return false;
        };
        let Ok(mtime) = meta.modified() else {
            return false;
        };
        if self.last_mtime == Some(mtime) {
            return false;
        }
        self.last_mtime = Some(mtime);
        if let Ok(raw) = fs::read_to_string(&self.path) {
            if let Some(val) = MiniJson::parse(&raw) {
                cfg.apply_json(&val);
                return true;
            }
        }
        false
    }
}

/// Wire packet matching exact contract with `host-bridge` (:8768 / :8766) & `vibewandd` (:18768):
/// `{"t":"m","active":true,"dx":4,"dy":-2,"lb":0,"rb":0,"click":"","wheel":0}`
#[derive(Clone, Debug, PartialEq, Eq, Default)]
pub struct MousePacket {
    pub active: bool,
    pub dx: i32,
    pub dy: i32,
    pub lb: i32,
    pub rb: i32,
    pub click: &'static str,
    pub wheel: i32,
    pub seq: u32,
}

impl MousePacket {
    pub fn to_json(&self) -> String {
        let mut out = String::with_capacity(108);
        out.push_str("{\"t\":\"m\"");
        if self.seq > 0 {
            out.push_str(",\"seq\":");
            push_u32(&mut out, self.seq);
        }
        out.push_str(",\"active\":");
        out.push_str(if self.active { "true" } else { "false" });
        out.push_str(",\"dx\":");
        push_i32(&mut out, self.dx);
        out.push_str(",\"dy\":");
        push_i32(&mut out, self.dy);
        out.push_str(",\"lb\":");
        push_i32(&mut out, self.lb);
        out.push_str(",\"rb\":");
        push_i32(&mut out, self.rb);
        out.push_str(",\"click\":\"");
        out.push_str(self.click);
        out.push_str("\",\"wheel\":");
        push_i32(&mut out, self.wheel);
        out.push('}');
        out
    }
}

fn push_i32(buf: &mut String, val: i32) {
    use std::fmt::Write;
    let _ = write!(buf, "{}", val);
}

fn push_u32(buf: &mut String, val: u32) {
    use std::fmt::Write;
    let _ = write!(buf, "{}", val);
}

fn escape_json(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    for ch in s.chars() {
        match ch {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c => out.push(c),
        }
    }
    out
}

// ============================================================================
// Minimal Pure-Std Recursive JSON Parser
// ============================================================================

#[derive(Clone, Debug)]
pub enum MiniJson {
    Null,
    Bool(bool),
    Num(f64),
    Str(String),
    Arr(Vec<MiniJson>),
    Obj(HashMap<String, MiniJson>),
}

impl MiniJson {
    pub fn parse(input: &str) -> Option<Self> {
        let bytes = input.as_bytes();
        let mut idx = 0;
        skip_ws(bytes, &mut idx);
        let val = parse_val(bytes, &mut idx)?;
        skip_ws(bytes, &mut idx);
        Some(val)
    }

    pub fn get_str(&self, key: &str) -> Option<&str> {
        match self {
            MiniJson::Obj(m) => match m.get(key)? {
                MiniJson::Str(s) => Some(s.as_str()),
                _ => None,
            },
            _ => None,
        }
    }

    pub fn get_f64(&self, key: &str) -> Option<f64> {
        match self {
            MiniJson::Obj(m) => match m.get(key)? {
                MiniJson::Num(n) => Some(*n),
                _ => None,
            },
            _ => None,
        }
    }

    pub fn get_bool(&self, key: &str) -> Option<bool> {
        match self {
            MiniJson::Obj(m) => match m.get(key)? {
                MiniJson::Bool(b) => Some(*b),
                _ => None,
            },
            _ => None,
        }
    }

    pub fn get_array(&self, key: &str) -> Option<&[MiniJson]> {
        match self {
            MiniJson::Obj(m) => match m.get(key)? {
                MiniJson::Arr(a) => Some(a.as_slice()),
                _ => None,
            },
            _ => None,
        }
    }
}

fn skip_ws(b: &[u8], i: &mut usize) {
    while *i < b.len() && matches!(b[*i], b' ' | b'\t' | b'\r' | b'\n') {
        *i += 1;
    }
}

fn parse_val(b: &[u8], i: &mut usize) -> Option<MiniJson> {
    skip_ws(b, i);
    if *i >= b.len() {
        return None;
    }
    match b[*i] {
        b'{' => parse_obj(b, i),
        b'[' => parse_arr(b, i),
        b'"' => parse_str(b, i).map(MiniJson::Str),
        b't' if b[*i..].starts_with(b"true") => {
            *i += 4;
            Some(MiniJson::Bool(true))
        }
        b'f' if b[*i..].starts_with(b"false") => {
            *i += 5;
            Some(MiniJson::Bool(false))
        }
        b'n' if b[*i..].starts_with(b"null") => {
            *i += 4;
            Some(MiniJson::Null)
        }
        c if c == b'-' || c.is_ascii_digit() => parse_num(b, i),
        _ => None,
    }
}

fn parse_str(b: &[u8], i: &mut usize) -> Option<String> {
    if b.get(*i)? != &b'"' {
        return None;
    }
    *i += 1;
    let mut raw = Vec::new();
    while *i < b.len() {
        let c = b[*i];
        *i += 1;
        if c == b'"' {
            return String::from_utf8(raw).ok();
        }
        if c == b'\\' {
            let esc = *b.get(*i)?;
            *i += 1;
            match esc {
                b'"' | b'\\' | b'/' => raw.push(esc),
                b'n' => raw.push(b'\n'),
                b'r' => raw.push(b'\r'),
                b't' => raw.push(b'\t'),
                b'b' => raw.push(0x08),
                b'f' => raw.push(0x0C),
                b'u' => {
                    if *i + 4 > b.len() {
                        return None;
                    }
                    let hex = std::str::from_utf8(&b[*i..*i + 4]).ok()?;
                    let code = u32::from_str_radix(hex, 16).ok()?;
                    *i += 4;
                    if let Some(ch) = char::from_u32(code) {
                        let mut u = [0u8; 4];
                        raw.extend_from_slice(ch.encode_utf8(&mut u).as_bytes());
                    }
                }
                _ => raw.push(esc),
            }
        } else {
            raw.push(c);
        }
    }
    None
}

fn parse_num(b: &[u8], i: &mut usize) -> Option<MiniJson> {
    let start = *i;
    if b.get(*i) == Some(&b'-') {
        *i += 1;
    }
    while *i < b.len() && matches!(b[*i], b'0'..=b'9' | b'.' | b'e' | b'E' | b'+' | b'-') {
        *i += 1;
    }
    let s = std::str::from_utf8(&b[start..*i]).ok()?;
    let n = s.parse::<f64>().ok()?;
    Some(MiniJson::Num(n))
}

fn parse_arr(b: &[u8], i: &mut usize) -> Option<MiniJson> {
    *i += 1; // '['
    let mut out = Vec::new();
    loop {
        skip_ws(b, i);
        if *b.get(*i)? == b']' {
            *i += 1;
            return Some(MiniJson::Arr(out));
        }
        out.push(parse_val(b, i)?);
        skip_ws(b, i);
        match *b.get(*i)? {
            b',' => *i += 1,
            b']' => {
                *i += 1;
                return Some(MiniJson::Arr(out));
            }
            _ => return None,
        }
    }
}

fn parse_obj(b: &[u8], i: &mut usize) -> Option<MiniJson> {
    *i += 1; // '{'
    let mut map = HashMap::new();
    loop {
        skip_ws(b, i);
        if *b.get(*i)? == b'}' {
            *i += 1;
            return Some(MiniJson::Obj(map));
        }
        let k = parse_str(b, i)?;
        skip_ws(b, i);
        if *b.get(*i)? != b':' {
            return None;
        }
        *i += 1;
        let v = parse_val(b, i)?;
        map.insert(k, v);
        skip_ws(b, i);
        match *b.get(*i)? {
            b',' => *i += 1,
            b'}' => {
                *i += 1;
                return Some(MiniJson::Obj(map));
            }
            _ => return None,
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_default_axes_match_tr205_v2() {
        let cfg = MouseConfig::default();
        assert_eq!(cfg.config_version, CURRENT_CONFIG_VERSION);
        assert!(cfg.swap_xy);
        assert!(!cfg.invert_x);
        assert!(cfg.invert_y);
    }

    #[test]
    fn test_packet_wire_format() {
        let pkt = MousePacket {
            active: true,
            dx: 4,
            dy: -2,
            lb: 0,
            rb: 0,
            click: "",
            wheel: 0,
            seq: 0,
        };
        assert_eq!(
            pkt.to_json(),
            r#"{"t":"m","active":true,"dx":4,"dy":-2,"lb":0,"rb":0,"click":"","wheel":0}"#
        );

        let click_pkt = MousePacket {
            active: false,
            dx: 0,
            dy: 0,
            lb: 0,
            rb: 0,
            click: "right",
            wheel: -1,
            seq: 42,
        };
        assert_eq!(
            click_pkt.to_json(),
            r#"{"t":"m","seq":42,"active":false,"dx":0,"dy":0,"lb":0,"rb":0,"click":"right","wheel":-1}"#
        );
    }

    #[test]
    fn test_config_roundtrip() {
        let mut cfg = MouseConfig::default();
        cfg.swap_xy = false;
        cfg.invert_x = true;
        cfg.sensitivity = 3.25;
        cfg.one_euro_min_cutoff = 6.5;
        let json_txt = cfg.to_pretty_json();
        let parsed = MiniJson::parse(&json_txt).expect("valid json");
        let mut loaded = MouseConfig::default();
        loaded.apply_json(&parsed);
        assert!(!loaded.swap_xy);
        assert!(loaded.invert_x);
        assert!((loaded.sensitivity - 3.25).abs() < 0.01);
        assert!((loaded.one_euro_min_cutoff - 6.5).abs() < 0.01);
    }
}
