//! Linux `/dev/input/event*` hardware button reader for Rockchip RK3326 (aarch64).
//! `struct input_event` is 24 bytes: `tv_sec: u64, tv_usec: u64, type_: u16, code: u16, value: i32`.
//! - `/dev/input/event2` (`adc-keys`): `KEY_VOLUMEUP = 115`, `KEY_VOLUMEDOWN = 114`
//! - `/dev/input/event3` (`gpio-keys`): `KEY_CAMERA = 212` (pen-tip microswitch)

use std::fs::File;
use std::io::Read;
use std::sync::mpsc::{self, Sender};
use std::thread;
use std::time::{Duration, Instant};

pub const EV_KEY: u16 = 1;
pub const EV_ABS: u16 = 3;
pub const KEY_VOLUMEDOWN: u16 = 114;
pub const KEY_VOLUMEUP: u16 = 115;
pub const KEY_POWER: u16 = 116;
pub const KEY_CAMERA: u16 = 212;
pub const BTN_TOUCH: u16 = 330;

pub const DEV_POWER_KEY: &str = "/dev/input/event0";
pub const DEV_TOUCHSCREEN: &str = "/dev/input/event1";
pub const DEV_ADC_KEYS: &str = "/dev/input/event2";
pub const DEV_GPIO_KEYS: &str = "/dev/input/event3";

#[derive(Clone, Copy, Debug)]
pub struct KeyEvent {
    pub code: u16,
    pub pressed: bool,
}

pub fn decode_input_event_24(raw: &[u8; 24]) -> Option<KeyEvent> {
    let type_ = u16::from_le_bytes([raw[16], raw[17]]);
    let code = u16::from_le_bytes([raw[18], raw[19]]);
    let value = i32::from_le_bytes([raw[20], raw[21], raw[22], raw[23]]);
    if type_ == EV_KEY && (value == 0 || value == 1) {
        Some(KeyEvent {
            code,
            pressed: value == 1,
        })
    } else {
        None
    }
}

pub fn spawn_evdev_readers(key_tx: Sender<KeyEvent>) {
    spawn_evdev_list(&[DEV_POWER_KEY, DEV_ADC_KEYS, DEV_GPIO_KEYS], key_tx);
}

/// Lightweight touchscreen wake listener (`/dev/input/event1`, cst3xx).
/// Emits debounced wake pulses (at most once per 250ms) on touch contact without grabbing the device.
pub fn spawn_touch_wake_reader(wake_tx: Sender<()>) {
    thread::spawn(move || loop {
        match File::open(DEV_TOUCHSCREEN) {
            Ok(mut f) => {
                eprintln!("[input] Opened {} (touch wake)", DEV_TOUCHSCREEN);
                let mut buf = [0u8; 24];
                let mut last_emit = Instant::now() - Duration::from_secs(1);
                while f.read_exact(&mut buf).is_ok() {
                    let type_ = u16::from_le_bytes([buf[16], buf[17]]);
                    let code = u16::from_le_bytes([buf[18], buf[19]]);
                    let value = i32::from_le_bytes([buf[20], buf[21], buf[22], buf[23]]);
                    let is_touch = (type_ == EV_KEY && code == BTN_TOUCH && value == 1)
                        || (type_ == EV_ABS);
                    if is_touch && last_emit.elapsed() >= Duration::from_millis(250) {
                        last_emit = Instant::now();
                        if wake_tx.send(()).is_err() {
                            return;
                        }
                    }
                }
                thread::sleep(Duration::from_secs(1));
            }
            Err(_) => {
                thread::sleep(Duration::from_secs(3));
            }
        }
    });
}

fn spawn_evdev_list(paths: &[&str], key_tx: Sender<KeyEvent>) {
    for &dev_path in paths {
        let tx = key_tx.clone();
        let path = dev_path.to_string();
        thread::spawn(move || loop {
            match File::open(&path) {
                Ok(mut f) => {
                    eprintln!("[input] Opened {}", path);
                    let mut buf = [0u8; 24];
                    while f.read_exact(&mut buf).is_ok() {
                        if let Some(ev) = decode_input_event_24(&buf) {
                            if tx.send(ev).is_err() {
                                return;
                            }
                        }
                    }
                    eprintln!("[input] EOF/error reading {}, reopening in 1s...", path);
                    thread::sleep(Duration::from_secs(1));
                }
                Err(e) => {
                    eprintln!("[input] Cannot open {}: {}, retrying in 3s...", path, e);
                    thread::sleep(Duration::from_secs(3));
                }
            }
        });
    }
}

/// Ultra-lightweight background watcher used while Stock `/oem/bin/dicpen` is running.
/// Because `adc-keys` uses a single SARADC resistor ladder, Vol+ and Vol- cannot be held together.
/// Returns `0` as soon as ANY of these 3 hardware-reliable triggers fires:
///   1) 4 rapid presses of Vol+ (115) OR 4 rapid presses of Vol- (114) within 1.5s (ignores repeat=2)
///   2) Continuous hold of Vol- (114) for >= 3.0s
///   3) Cross-bus hold of Pen-Tip (`event3`, 212) + Vol+ (`event2`, 115) for >= 1.5s
pub fn run_stock_return_watcher() -> i32 {
    eprintln!(
        "[watch-return] Monitoring: 4x Vol+/Vol- (1.5s) | Hold Vol- (3s) | Tip+Vol+ (1.5s)..."
    );
    let (tx, rx) = mpsc::channel::<Option<KeyEvent>>();

    // Spawn evdev readers for both ADC volume keys (event2) and GPIO pen-tip (event3)
    let (ktx, krx) = mpsc::channel::<KeyEvent>();
    spawn_evdev_list(&[DEV_ADC_KEYS, DEV_GPIO_KEYS], ktx);
    let tx_keys = tx.clone();
    thread::spawn(move || {
        while let Ok(ev) = krx.recv() {
            if tx_keys.send(Some(ev)).is_err() {
                break;
            }
        }
    });

    // 100ms ticker for hold-duration checks
    thread::spawn(move || loop {
        thread::sleep(Duration::from_millis(100));
        if tx.send(None).is_err() {
            break;
        }
    });

    let mut vol_up_down = false;
    let mut tip_down = false;
    let mut vol_down_since: Option<Instant> = None;
    let mut tip_volup_since: Option<Instant> = None;

    let mut vol_up_taps: Vec<Instant> = Vec::new();
    let mut vol_down_taps: Vec<Instant> = Vec::new();

    while let Ok(msg) = rx.recv() {
        let now = Instant::now();
        if let Some(ev) = msg {
            match ev.code {
                KEY_VOLUMEUP => {
                    vol_up_down = ev.pressed;
                    if ev.pressed {
                        vol_up_taps.retain(|t| now.duration_since(*t) <= Duration::from_millis(1500));
                        let debounced = vol_up_taps
                            .last()
                            .map(|t| now.duration_since(*t) < Duration::from_millis(40))
                            .unwrap_or(false);
                        if !debounced {
                            vol_up_taps.push(now);
                            if vol_up_taps.len() >= 4 {
                                eprintln!("[watch-return] 4x Vol+ detected! Returning to VibeWand.");
                                return 0;
                            }
                        }
                    }
                }
                KEY_VOLUMEDOWN => {
                    if ev.pressed {
                        if vol_down_since.is_none() {
                            vol_down_since = Some(now);
                        }
                        vol_down_taps
                            .retain(|t| now.duration_since(*t) <= Duration::from_millis(1500));
                        let debounced = vol_down_taps
                            .last()
                            .map(|t| now.duration_since(*t) < Duration::from_millis(40))
                            .unwrap_or(false);
                        if !debounced {
                            vol_down_taps.push(now);
                            if vol_down_taps.len() >= 4 {
                                eprintln!("[watch-return] 4x Vol- detected! Returning to VibeWand.");
                                return 0;
                            }
                        }
                    } else {
                        vol_down_since = None;
                    }
                }
                KEY_CAMERA => {
                    tip_down = ev.pressed;
                }
                _ => {}
            }

            if tip_down && vol_up_down {
                if tip_volup_since.is_none() {
                    tip_volup_since = Some(now);
                }
            } else {
                tip_volup_since = None;
            }
        }

        if let Some(since) = vol_down_since {
            if now.duration_since(since) >= Duration::from_secs(3) {
                eprintln!("[watch-return] Vol- held 3.0s! Returning to VibeWand.");
                return 0;
            }
        }
        if let Some(since) = tip_volup_since {
            if now.duration_since(since) >= Duration::from_millis(1500) {
                eprintln!("[watch-return] Pen-Tip + Vol+ held 1.5s! Returning to VibeWand.");
                return 0;
            }
        }
    }
    1
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_decode_input_event_24() {
        let mut raw = [0u8; 24];
        raw[16..18].copy_from_slice(&1u16.to_le_bytes()); // EV_KEY
        raw[18..20].copy_from_slice(&212u16.to_le_bytes()); // KEY_CAMERA
        raw[20..24].copy_from_slice(&1i32.to_le_bytes()); // pressed
        let ev = decode_input_event_24(&raw).unwrap();
        assert_eq!(ev.code, KEY_CAMERA);
        assert!(ev.pressed);
    }
}
