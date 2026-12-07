//! Shared low-latency real-time audio stream player (16kHz mono S16_LE PCM).
//! Accepts packets from BOTH:
//!   1. Wi-Fi UDP `0.0.0.0:8769` (20ms raw PCM packets)
//!   2. Control channel `pcm_chunk` over Bluetooth RFCOMM / TCP (`handle.push_pcm(...)`)
//! Both feed a single lazy persistent `aplay -q -D default -r 16000 -c 1 -f S16_LE -t raw` pipe
//! with shared `AtomicU8` volume scaling, PTT recording preemption, RMS mascot animation, and 1.5s idle release.

use std::io::{ErrorKind, Write};
use std::net::UdpSocket;
use std::process::{Child, ChildStdin, Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};
use std::sync::mpsc::{self, RecvTimeoutError, Sender};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use crate::codec::compute_rms_level;
use crate::tts::volume_gain;

pub const AUDIO_STREAM_BIND_ADDR: &str = "0.0.0.0:8769";
const IDLE_CLOSE_TIMEOUT: Duration = Duration::from_millis(1500);
const SPEAKING_HOLD_TIMEOUT: Duration = Duration::from_millis(280);
const SPEAKING_RMS_THRESHOLD: f32 = 0.06;

#[derive(Clone)]
pub struct AudioStreamHandle {
    tx: Sender<Vec<u8>>,
}

impl AudioStreamHandle {
    /// Enqueue a raw 16kHz mono S16_LE PCM chunk from UDP, Bluetooth RFCOMM, or TCP.
    pub fn push_pcm(&self, pcm: Vec<u8>) {
        if pcm.len() >= 2 {
            let _ = self.tx.send(pcm);
        }
    }
}

/// Align incoming raw S16_LE PCM packet to an even byte length, apply perceptual volume gain
/// with safe [-32767, 32767] clamping, and return `(scaled_pcm, perceptual_rms)`.
pub fn prepare_pcm_packet(raw: &[u8], volume: u8) -> (Vec<u8>, f32) {
    if volume == 0 || raw.len() < 2 {
        return (Vec::new(), 0.0);
    }
    let aligned_len = raw.len() & !1;
    let gain = volume_gain(volume);
    if gain <= 0.0 {
        return (Vec::new(), 0.0);
    }

    let mut scaled = Vec::with_capacity(aligned_len);
    for pair in raw[..aligned_len].chunks_exact(2) {
        let s = i16::from_le_bytes([pair[0], pair[1]]) as f64;
        let out = (s * gain).round().clamp(-32767.0, 32767.0) as i16;
        scaled.extend_from_slice(&out.to_le_bytes());
    }
    let rms = compute_rms_level(&scaled);
    (scaled, rms)
}

struct AplayPipe {
    child: Child,
    stdin: ChildStdin,
}

impl AplayPipe {
    fn spawn() -> Option<Self> {
        let mut child = Command::new("aplay")
            .args([
                "-q",
                "-D",
                "default",
                "-r",
                "16000",
                "-c",
                "1",
                "-f",
                "S16_LE",
                "-t",
                "raw",
            ])
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .spawn()
            .ok()?;
        let stdin = child.stdin.take()?;
        eprintln!("[audio-stream] Opened persistent aplay pipe (16kHz mono S16_LE)");
        Some(Self { child, stdin })
    }

    fn write_pcm(&mut self, pcm: &[u8]) -> bool {
        self.stdin.write_all(pcm).is_ok()
    }

    fn close(mut self) {
        drop(self.stdin);
        let _ = self.child.kill();
        let _ = self.child.wait();
        eprintln!("[audio-stream] Closed aplay pipe (ALSA released)");
    }
}

fn close_pipe(slot: &mut Option<AplayPipe>) {
    if let Some(pipe) = slot.take() {
        pipe.close();
    }
}

/// Start the shared real-time PCM player + UDP `:8769` listener and return a handle
/// for pushing Bluetooth RFCOMM / TCP `pcm_chunk` frames into the exact same pipeline.
pub fn start_audio_stream(
    recording_active: Arc<AtomicBool>,
    volume: Arc<AtomicU8>,
    stream_speaking: Arc<AtomicBool>,
    stop_flag: Arc<AtomicBool>,
) -> AudioStreamHandle {
    let (tx, rx) = mpsc::channel::<Vec<u8>>();
    let handle = AudioStreamHandle { tx };

    // 1. Consumer thread: owns the single persistent `aplay` pipe
    {
        let rec = recording_active;
        let vol = volume;
        let speaking = stream_speaking;
        let stop = stop_flag.clone();
        thread::spawn(move || {
            let mut pipe: Option<AplayPipe> = None;
            let mut last_packet_at = Instant::now() - IDLE_CLOSE_TIMEOUT;
            let mut last_voice_at = Instant::now() - SPEAKING_HOLD_TIMEOUT;

            while !stop.load(Ordering::Relaxed) {
                match rx.recv_timeout(Duration::from_millis(200)) {
                    Ok(raw) => {
                        let cur_vol = vol.load(Ordering::Relaxed).min(100);
                        if rec.load(Ordering::Relaxed) || cur_vol == 0 {
                            close_pipe(&mut pipe);
                            speaking.store(false, Ordering::Relaxed);
                            continue;
                        }

                        let (scaled, rms) = prepare_pcm_packet(&raw, cur_vol);
                        if scaled.is_empty() {
                            continue;
                        }

                        if pipe.is_none() {
                            pipe = AplayPipe::spawn();
                        }

                        if let Some(p) = pipe.as_mut() {
                            if !p.write_pcm(&scaled) {
                                close_pipe(&mut pipe);
                            }
                        }

                        let now = Instant::now();
                        last_packet_at = now;
                        if rms >= SPEAKING_RMS_THRESHOLD {
                            last_voice_at = now;
                            speaking.store(true, Ordering::Relaxed);
                        } else if now.duration_since(last_voice_at) >= SPEAKING_HOLD_TIMEOUT {
                            speaking.store(false, Ordering::Relaxed);
                        }
                    }
                    Err(RecvTimeoutError::Timeout) => {
                        let now = Instant::now();
                        let should_release = rec.load(Ordering::Relaxed)
                            || vol.load(Ordering::Relaxed) == 0
                            || now.duration_since(last_packet_at) >= IDLE_CLOSE_TIMEOUT;
                        if should_release {
                            close_pipe(&mut pipe);
                        }
                        if now.duration_since(last_voice_at) >= SPEAKING_HOLD_TIMEOUT {
                            speaking.store(false, Ordering::Relaxed);
                        }
                    }
                    Err(RecvTimeoutError::Disconnected) => break,
                }
            }

            close_pipe(&mut pipe);
            speaking.store(false, Ordering::Relaxed);
        });
    }

    // 2. UDP `:8769` producer thread feeding the shared handle
    {
        let udp_handle = handle.clone();
        let stop = stop_flag;
        thread::spawn(move || {
            let sock = loop {
                if stop.load(Ordering::Relaxed) {
                    return;
                }
                match UdpSocket::bind(AUDIO_STREAM_BIND_ADDR) {
                    Ok(s) => {
                        let _ = s.set_read_timeout(Some(Duration::from_millis(250)));
                        eprintln!(
                            "[audio-stream] Listening for 16kHz S16_LE PCM on udp://{}",
                            AUDIO_STREAM_BIND_ADDR
                        );
                        break s;
                    }
                    Err(e) => {
                        eprintln!(
                            "[audio-stream] Bind {} failed: {}, retrying in 2s...",
                            AUDIO_STREAM_BIND_ADDR, e
                        );
                        thread::sleep(Duration::from_secs(2));
                    }
                }
            };

            let mut buf = [0u8; 8192];
            while !stop.load(Ordering::Relaxed) {
                match sock.recv_from(&mut buf) {
                    Ok((n, _src)) if n >= 2 => {
                        udp_handle.push_pcm(buf[..n].to_vec());
                    }
                    Ok(_) => {}
                    Err(e)
                        if matches!(
                            e.kind(),
                            ErrorKind::WouldBlock | ErrorKind::TimedOut | ErrorKind::Interrupted
                        ) => {}
                    Err(_) => {
                        thread::sleep(Duration::from_millis(50));
                    }
                }
            }
        });
    }

    handle
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_udp_pcm_packet_alignment_scaling_and_mute() {
        // Odd-length packet (7 bytes -> aligned to 6 bytes = 3 S16_LE samples)
        let mut raw = Vec::new();
        raw.extend_from_slice(&10000i16.to_le_bytes());
        raw.extend_from_slice(&(-30000i16).to_le_bytes());
        raw.extend_from_slice(&30000i16.to_le_bytes());
        raw.push(0xAA); // trailing odd byte must be dropped safely

        // Mute (volume = 0) -> empty buffer, 0.0 RMS
        let (m_pcm, m_rms) = prepare_pcm_packet(&raw, 0);
        assert!(m_pcm.is_empty());
        assert_eq!(m_rms, 0.0);

        // Volume 80% -> ~0.8944x scaling, strict even length 6 bytes, active RMS > 0
        let (v80, rms80) = prepare_pcm_packet(&raw, 80);
        assert_eq!(v80.len(), 6);
        let s0 = i16::from_le_bytes([v80[0], v80[1]]);
        assert!((8900..=9000).contains(&s0), "expected ~8944, got {}", s0);
        assert!(rms80 > SPEAKING_RMS_THRESHOLD);

        // Volume 100% -> 1.25x scaling with safe saturation clamping at +/-32767
        let (v100, _) = prepare_pcm_packet(&raw, 100);
        assert_eq!(v100.len(), 6);
        assert_eq!(i16::from_le_bytes([v100[2], v100[3]]), -32767);
        assert_eq!(i16::from_le_bytes([v100[4], v100[5]]), 32767);
    }

    #[test]
    fn test_audio_stream_handle_push_accepts_bt_pcm_chunk() {
        let (tx, rx) = mpsc::channel::<Vec<u8>>();
        let handle = AudioStreamHandle { tx };
        handle.push_pcm(vec![1]); // <2 bytes ignored
        assert!(rx.try_recv().is_err());

        let chunk = vec![0x10, 0x20, 0x30, 0x40];
        handle.push_pcm(chunk.clone());
        assert_eq!(rx.try_recv().unwrap(), chunk);
    }
}
