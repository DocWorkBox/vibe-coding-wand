//! Multi-device Linux `evdev` hardware input reader for Sogou S10 (`TR205`, RK3326 aarch64).
//!
//! Verified device mapping from `/proc/bus/input/devices`:
//! - `/dev/input/event0` (`rk8xx_pwrkey`): `KEY_POWER = 116`
//! - `/dev/input/event1` (`cst3xx` Multi-Touch Protocol B):
//!     `ABS_MT_SLOT = 47`, `ABS_MT_POSITION_X = 53`, `ABS_MT_POSITION_Y = 54`, `ABS_MT_TRACKING_ID = 57`
//! - `/dev/input/event2` (`adc-keys`): `KEY_VOLUMEDOWN = 114`, `KEY_VOLUMEUP = 115`
//! - `/dev/input/event3` (`gpio-keys`): `KEY_CAMERA = 212` (pen-tip microswitch)

use std::fs::{self, File};
use std::io::Read;
use std::sync::atomic::Ordering;
use std::sync::mpsc::Sender;
use std::thread;
use std::time::{Duration, Instant};

use crate::led::SHUTDOWN_REQUESTED;

pub const EV_SYN: u16 = 0x00;
pub const EV_KEY: u16 = 0x01;
pub const EV_ABS: u16 = 0x03;

pub const SYN_REPORT: u16 = 0;

pub const KEY_VOLUMEDOWN: u16 = 114;
pub const KEY_VOLUMEUP: u16 = 115;
pub const KEY_POWER: u16 = 116;
pub const KEY_CAMERA: u16 = 212;

pub const ABS_X: u16 = 0x00;
pub const ABS_Y: u16 = 0x01;
pub const ABS_MT_SLOT: u16 = 0x2f; // 47
pub const ABS_MT_POSITION_X: u16 = 0x35; // 53
pub const ABS_MT_POSITION_Y: u16 = 0x36; // 54
pub const ABS_MT_TRACKING_ID: u16 = 0x39; // 57

pub const DEV_PWRKEY: &str = "/dev/input/event0";
pub const DEV_TOUCH: &str = "/dev/input/event1";
pub const DEV_ADC_KEYS: &str = "/dev/input/event2";
pub const DEV_GPIO_KEYS: &str = "/dev/input/event3";

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum RawInputEvent {
    Key { code: u16, pressed: bool },
    TouchDelta { dx: i32, dy: i32 },
    TouchUp,
}

#[derive(Clone, Copy, Debug)]
pub struct DecodedEvdev {
    pub type_: u16,
    pub code: u16,
    pub value: i32,
}

/// Decode 24-byte `aarch64` Linux `struct input_event`:
/// `tv_sec: u64 (0..8), tv_usec: u64 (8..16), type: u16 (16..18), code: u16 (18..20), value: i32 (20..24)`
pub fn decode_evdev_24(raw: &[u8; 24]) -> DecodedEvdev {
    DecodedEvdev {
        type_: u16::from_le_bytes([raw[16], raw[17]]),
        code: u16::from_le_bytes([raw[18], raw[19]]),
        value: i32::from_le_bytes([raw[20], raw[21], raw[22], raw[23]]),
    }
}

/// Stateful Multi-Touch Protocol B (`cst3xx`) + Single-Touch decoder for `/dev/input/event1`.
#[derive(Default)]
pub struct TouchScrollTracker {
    active_slot: i32,
    finger_down: bool,
    cur_x: Option<i32>,
    cur_y: Option<i32>,
    last_x: Option<i32>,
    last_y: Option<i32>,
    dirty_xy: bool,
    pending_lift: bool,
}

impl TouchScrollTracker {
    pub fn feed(&mut self, ev: DecodedEvdev) -> Option<RawInputEvent> {
        match ev.type_ {
            EV_ABS => match ev.code {
                ABS_MT_SLOT => {
                    self.active_slot = ev.value;
                }
                ABS_MT_TRACKING_ID if self.active_slot == 0 => {
                    if ev.value < 0 {
                        self.finger_down = false;
                        self.last_x = None;
                        self.last_y = None;
                        self.cur_x = None;
                        self.cur_y = None;
                        self.dirty_xy = false;
                        self.pending_lift = true;
                    } else {
                        self.finger_down = true;
                        self.last_x = None;
                        self.last_y = None;
                    }
                }
                ABS_MT_POSITION_X | ABS_X if self.active_slot == 0 => {
                    self.finger_down = true;
                    self.cur_x = Some(ev.value);
                    self.dirty_xy = true;
                }
                ABS_MT_POSITION_Y | ABS_Y if self.active_slot == 0 => {
                    self.finger_down = true;
                    self.cur_y = Some(ev.value);
                    self.dirty_xy = true;
                }
                _ => {}
            },
            EV_SYN if ev.code == SYN_REPORT => {
                if self.pending_lift {
                    self.pending_lift = false;
                    return Some(RawInputEvent::TouchUp);
                }
                if self.finger_down && self.dirty_xy {
                    self.dirty_xy = false;
                    let cx = self.cur_x.or(self.last_x);
                    let cy = self.cur_y.or(self.last_y);
                    if let (Some(nx), Some(ny)) = (cx, cy) {
                        let out = if let (Some(px), Some(py)) = (self.last_x, self.last_y) {
                            let dx = nx - px;
                            let dy = ny - py;
                            if dx != 0 || dy != 0 {
                                Some(RawInputEvent::TouchDelta { dx, dy })
                            } else {
                                None
                            }
                        } else {
                            None
                        };
                        self.last_x = Some(nx);
                        self.last_y = Some(ny);
                        return out;
                    }
                }
            }
            _ => {}
        }
        None
    }
}

pub fn spawn_all_input_readers(tx: Sender<RawInputEvent>) {
    for key_dev in [DEV_GPIO_KEYS, DEV_PWRKEY, DEV_ADC_KEYS] {
        let tx_k = tx.clone();
        let path = key_dev.to_string();
        thread::spawn(move || {
            while !SHUTDOWN_REQUESTED.load(Ordering::Relaxed) {
                match File::open(&path) {
                    Ok(mut f) => {
                        eprintln!("[input] Listening on {}", path);
                        let mut buf = [0u8; 24];
                        while f.read_exact(&mut buf).is_ok() {
                            if SHUTDOWN_REQUESTED.load(Ordering::Relaxed) {
                                return;
                            }
                            let ev = decode_evdev_24(&buf);
                            if ev.type_ == EV_KEY && (ev.value == 0 || ev.value == 1) {
                                if tx_k
                                    .send(RawInputEvent::Key {
                                        code: ev.code,
                                        pressed: ev.value == 1,
                                    })
                                    .is_err()
                                {
                                    return;
                                }
                            }
                        }
                        thread::sleep(Duration::from_millis(800));
                    }
                    Err(_) => {
                        thread::sleep(Duration::from_secs(2));
                    }
                }
            }
        });
    }

    // Touchscreen (`event1`) scroll tracker
    thread::spawn(move || {
        while !SHUTDOWN_REQUESTED.load(Ordering::Relaxed) {
            match File::open(DEV_TOUCH) {
                Ok(mut f) => {
                    eprintln!("[input] Listening on {} (touch scroll)", DEV_TOUCH);
                    let mut tracker = TouchScrollTracker::default();
                    let mut buf = [0u8; 24];
                    while f.read_exact(&mut buf).is_ok() {
                        if SHUTDOWN_REQUESTED.load(Ordering::Relaxed) {
                            return;
                        }
                        let ev = decode_evdev_24(&buf);
                        if let Some(out) = tracker.feed(ev) {
                            if tx.send(out).is_err() {
                                return;
                            }
                        }
                    }
                    thread::sleep(Duration::from_millis(800));
                }
                Err(_) => {
                    thread::sleep(Duration::from_secs(3));
                }
            }
        }
    });
}

/// Cached check whether Stock Sogou `/oem/bin/dicpen` is currently running so `penmoused`
/// automatically yields `/dev/video0` & `camera-led` during Stock Dictionary OCR scanning.
pub struct StockOsGuard {
    allow_with_dicpen: bool,
    last_check: Option<Instant>,
    cached_running: bool,
}

impl StockOsGuard {
    pub fn new(allow_with_dicpen: bool) -> Self {
        Self {
            allow_with_dicpen,
            last_check: None,
            cached_running: false,
        }
    }

    pub fn should_yield_to_stock(&mut self) -> bool {
        if self.allow_with_dicpen {
            return false;
        }
        if fs::metadata("/tmp/vibewand_switch_stock").is_ok() {
            return true;
        }
        let now = Instant::now();
        if let Some(prev) = self.last_check {
            if now.duration_since(prev) < Duration::from_millis(900) {
                return self.cached_running;
            }
        }
        self.last_check = Some(now);
        self.cached_running = is_oem_dicpen_running();
        self.cached_running
    }
}

fn is_oem_dicpen_running() -> bool {
    let Ok(entries) = fs::read_dir("/proc") else {
        return false;
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(s) = name.to_str() else {
            continue;
        };
        if !s.bytes().all(|b| b.is_ascii_digit()) {
            continue;
        }
        let mut cmd_path = entry.path();
        cmd_path.push("cmdline");
        if let Ok(cmd) = fs::read(&cmd_path) {
            // Match exact stock `/oem/bin/dicpen` binary (NOT `/userdata/system/dicpen` shell script!)
            if cmd.starts_with(b"/oem/bin/dicpen\0") || cmd == b"/oem/bin/dicpen" {
                return true;
            }
        }
    }
    false
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pack_ev(type_: u16, code: u16, value: i32) -> DecodedEvdev {
        let mut raw = [0u8; 24];
        raw[16..18].copy_from_slice(&type_.to_le_bytes());
        raw[18..20].copy_from_slice(&code.to_le_bytes());
        raw[20..24].copy_from_slice(&value.to_le_bytes());
        decode_evdev_24(&raw)
    }

    #[test]
    fn test_mt_protocol_b_touch_tracking() {
        let mut tr = TouchScrollTracker::default();
        assert_eq!(tr.feed(pack_ev(EV_ABS, ABS_MT_SLOT, 0)), None);
        assert_eq!(tr.feed(pack_ev(EV_ABS, ABS_MT_TRACKING_ID, 12)), None);
        assert_eq!(tr.feed(pack_ev(EV_ABS, ABS_MT_POSITION_X, 80)), None);
        assert_eq!(tr.feed(pack_ev(EV_ABS, ABS_MT_POSITION_Y, 100)), None);
        // First SYN_REPORT anchors start coordinate without jump
        assert_eq!(tr.feed(pack_ev(EV_SYN, SYN_REPORT, 0)), None);

        // Next touch frame moves Y +24
        assert_eq!(tr.feed(pack_ev(EV_ABS, ABS_MT_POSITION_Y, 124)), None);
        assert_eq!(
            tr.feed(pack_ev(EV_SYN, SYN_REPORT, 0)),
            Some(RawInputEvent::TouchDelta { dx: 0, dy: 24 })
        );

        // Finger lift
        assert_eq!(tr.feed(pack_ev(EV_ABS, ABS_MT_TRACKING_ID, -1)), None);
        assert_eq!(
            tr.feed(pack_ev(EV_SYN, SYN_REPORT, 0)),
            Some(RawInputEvent::TouchUp)
        );
    }
}
