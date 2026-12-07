//! Pen-tip dual macro fill-light controller (`/sys/class/leds/camera-led/brightness`).
//! Verified on Sogou S10 (`TR205`): software-controlled sysfs LED (`max_brightness = 255`).
//! Includes Drop & POSIX SIGINT/SIGTERM safety shutoff so the LED never stays lit on exit.

use std::fs::{self, OpenOptions};
use std::io::{Seek, SeekFrom, Write};
use std::sync::atomic::AtomicBool;

pub static SHUTDOWN_REQUESTED: AtomicBool = AtomicBool::new(false);

#[cfg(target_os = "linux")]
extern "C" {
    fn signal(signum: i32, handler: usize) -> usize;
    fn open(pathname: *const u8, flags: i32) -> i32;
    fn write(fd: i32, buf: *const u8, count: usize) -> isize;
    fn close(fd: i32) -> i32;
}

#[cfg(target_os = "linux")]
extern "C" fn handle_posix_signal(_sig: i32) {
    SHUTDOWN_REQUESTED.store(true, std::sync::atomic::Ordering::SeqCst);
    // Async-signal-safe emergency LED shutoff (`O_WRONLY = 1`)
    const PATH_CS: &[u8] = b"/sys/class/leds/camera-led/brightness\0";
    const ZERO_NL: &[u8] = b"0\n";
    unsafe {
        let fd = open(PATH_CS.as_ptr(), 1);
        if fd >= 0 {
            let _ = write(fd, ZERO_NL.as_ptr(), ZERO_NL.len());
            let _ = close(fd);
        }
    }
}

pub fn install_signal_handlers() {
    #[cfg(target_os = "linux")]
    unsafe {
        const SIGINT: i32 = 2;
        const SIGTERM: i32 = 15;
        const SIGHUP: i32 = 1;
        let handler_ptr = handle_posix_signal as *const () as usize;
        let _ = signal(SIGINT, handler_ptr);
        let _ = signal(SIGTERM, handler_ptr);
        let _ = signal(SIGHUP, handler_ptr);
    }
}

pub struct CameraLed {
    path: String,
    file: Option<fs::File>,
    current: u8,
}

impl CameraLed {
    pub fn new(path: &str) -> Self {
        let file = OpenOptions::new().write(true).open(path).ok();
        let mut led = Self {
            path: path.to_string(),
            file,
            current: 255, // force initial write to 0
        };
        led.set_brightness(0);
        led
    }

    pub fn update_path(&mut self, new_path: &str) {
        if self.path != new_path {
            self.off();
            self.path = new_path.to_string();
            self.file = OpenOptions::new().write(true).open(new_path).ok();
            self.current = 255;
            self.set_brightness(0);
        }
    }

    pub fn on(&mut self, brightness: u8) {
        self.set_brightness(brightness.max(1));
    }

    pub fn off(&mut self) {
        self.set_brightness(0);
    }

    pub fn is_on(&self) -> bool {
        self.current > 0
    }

    pub fn set_brightness(&mut self, level: u8) {
        if self.current == level {
            return;
        }
        let mut buf = [0u8; 8];
        let len = format_u8_newline(level, &mut buf);

        if let Some(f) = self.file.as_mut() {
            if f.seek(SeekFrom::Start(0)).is_ok()
                && f.write_all(&buf[..len]).is_ok()
                && f.flush().is_ok()
            {
                self.current = level;
                return;
            }
            self.file = None;
        }

        // Reopen fallback
        if let Ok(mut f) = OpenOptions::new().write(true).open(&self.path) {
            if f.write_all(&buf[..len]).is_ok() && f.flush().is_ok() {
                self.current = level;
                self.file = Some(f);
            }
        }
    }
}

impl Drop for CameraLed {
    fn drop(&mut self) {
        self.off();
    }
}

fn format_u8_newline(mut v: u8, out: &mut [u8; 8]) -> usize {
    if v >= 100 {
        out[0] = b'0' + (v / 100);
        v %= 100;
        out[1] = b'0' + (v / 10);
        out[2] = b'0' + (v % 10);
        out[3] = b'\n';
        4
    } else if v >= 10 {
        out[0] = b'0' + (v / 10);
        out[1] = b'0' + (v % 10);
        out[2] = b'\n';
        3
    } else {
        out[0] = b'0' + v;
        out[1] = b'\n';
        2
    }
}
