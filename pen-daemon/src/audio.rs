//! ALSA `arecord` 16kHz mono S16_LE PCM streaming recorder with 20Hz RMS updates
//! and strict 2-byte sample boundary alignment.

use std::io::Read;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::Sender;
use std::sync::Arc;
use std::thread::{self, JoinHandle};
use std::time::Instant;

use crate::codec::{compute_rms_level, wrap_wav_s16le_16k};

const MAX_PCM_BYTES: usize = 60 * 32_000; // 60s max safety cap (~1.92 MB)
const MIN_PCM_BYTES: usize = 5_120;       // 160ms min valid utterance

pub struct PttRecorder {
    child: Child,
    reader_handle: Option<JoinHandle<Vec<u8>>>,
    recording_active: Arc<AtomicBool>,
}

impl PttRecorder {
    pub fn start(
        recording_active: Arc<AtomicBool>,
        rms_tx: Sender<(f32, u64)>,
    ) -> Result<Self, String> {
        let mut child = Command::new("arecord")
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
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| format!("spawn arecord failed: {}", e))?;

        let mut stdout = child
            .stdout
            .take()
            .ok_or_else(|| "arecord stdout unavailable".to_string())?;

        recording_active.store(true, Ordering::Relaxed);
        let active_flag = recording_active.clone();

        let reader_handle = thread::spawn(move || {
            let started = Instant::now();
            let mut pcm_all = Vec::with_capacity(160_000); // ~5s initial capacity
            let mut window_buf = Vec::with_capacity(1664);
            let mut read_buf = [0u8; 1600]; // 50ms @ 16kHz S16_LE = 1600 bytes

            loop {
                match stdout.read(&mut read_buf) {
                    Ok(0) => break,
                    Ok(n) => {
                        let remaining_cap = MAX_PCM_BYTES.saturating_sub(pcm_all.len());
                        let take = n.min(remaining_cap);
                        if take > 0 {
                            pcm_all.extend_from_slice(&read_buf[..take]);
                        }
                        window_buf.extend_from_slice(&read_buf[..n]);

                        // Emit RMS every >= 1600 bytes (~50ms = 20 FPS), preserving 2-byte S16_LE alignment
                        if window_buf.len() >= 1600 {
                            let aligned_len = window_buf.len() & !1;
                            let rms = compute_rms_level(&window_buf[..aligned_len]);
                            let elapsed_ms = started.elapsed().as_millis() as u64;
                            let _ = rms_tx.send((rms, elapsed_ms));
                            if aligned_len < window_buf.len() {
                                let leftover = window_buf[aligned_len];
                                window_buf.clear();
                                window_buf.push(leftover);
                            } else {
                                window_buf.clear();
                            }
                        }

                        if !active_flag.load(Ordering::Relaxed) || pcm_all.len() >= MAX_PCM_BYTES {
                            break;
                        }
                    }
                    Err(_) => break,
                }
            }
            pcm_all
        });

        Ok(Self {
            child,
            reader_handle: Some(reader_handle),
            recording_active,
        })
    }

    /// Stop `arecord`, join PCM reader, and return 44-byte WAV if utterance >= 160ms.
    pub fn stop(mut self) -> Option<Vec<u8>> {
        self.recording_active.store(false, Ordering::Relaxed);
        let _ = self.child.kill();
        let _ = self.child.wait();

        let mut pcm = self
            .reader_handle
            .take()
            .and_then(|h| h.join().ok())
            .unwrap_or_default();

        // Ensure strict 2-byte sample alignment
        if pcm.len() & 1 != 0 {
            pcm.pop();
        }

        if pcm.len() < MIN_PCM_BYTES {
            return None;
        }
        Some(wrap_wav_s16le_16k(&pcm))
    }
}
