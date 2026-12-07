//! Offline Chinese Neural TTS ("思思") via Sogou's local Unix socket `/tmp/sgxserver.socket.tts`
//! using pure-std HTTP/2 cleartext (h2c prior knowledge) + HPACK + gRPC + Protobuf,
//! plus queued ALSA `aplay` playback and crisp musical chime fallback.

use std::fs;
use std::io::{Read, Write};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, AtomicU8, Ordering};
use std::sync::mpsc::{self, Sender};
use std::sync::Arc;
use std::thread;
use std::time::{Duration, Instant};

use crate::codec::{synth_chime_wav, wrap_wav_s16le_16k, ChimeKind};

pub const SGX_TTS_SOCKET: &str = "/tmp/sgxserver.socket.tts";
pub const DEFAULT_SPEAKER_VOLUME: u8 = 80;
const H2_PREFACE: &[u8] = b"PRI * HTTP/2.0\r\n\r\nSM\r\n\r\n";

/// Smooth perceptual gain curve aligned with `host-bridge` (`(vol/100)^1.5 * 1.25`):
/// 0% -> 0.0, 20% -> ~0.11x, 80% -> ~0.90x, 100% -> 1.25x (clamped to S16_LE).
pub fn volume_gain(volume: u8) -> f64 {
    let v = (volume.min(100) as f64) / 100.0;
    if v <= 0.0 {
        0.0
    } else {
        v.powf(1.5) * 1.25
    }
}

/// Scale S16_LE PCM samples inside a RIFF/WAVE buffer with safe saturation clamping.
/// Locates the `"data"` subchunk rather than assuming a fixed 44-byte offset.
pub fn scale_wav_pcm_s16le(wav: &[u8], volume: u8) -> Vec<u8> {
    let mut out = wav.to_vec();
    if out.len() < 44 {
        return out;
    }

    // Locate "data" chunk payload bounds
    let mut data_start = 44usize;
    let mut data_end = out.len();
    if &out[0..4] == b"RIFF" && &out[8..12] == b"WAVE" {
        let mut pos = 12usize;
        while pos + 8 <= out.len() {
            let chunk_id = &out[pos..pos + 4];
            let chunk_size =
                u32::from_le_bytes([out[pos + 4], out[pos + 5], out[pos + 6], out[pos + 7]])
                    as usize;
            let payload_start = pos + 8;
            if chunk_id == b"data" {
                data_start = payload_start;
                if chunk_size > 0 && payload_start.saturating_add(chunk_size) <= out.len() {
                    data_end = payload_start + chunk_size;
                } else {
                    data_end = out.len();
                }
                break;
            }
            let step = 8usize
                .saturating_add(chunk_size)
                .saturating_add(chunk_size & 1);
            if step == 0 || pos.saturating_add(step) <= pos {
                break;
            }
            pos = pos.saturating_add(step);
        }
    }

    let gain = volume_gain(volume);
    if (gain - 1.0).abs() < 1e-4 {
        return out;
    }

    let aligned_end = data_start + ((data_end.saturating_sub(data_start)) & !1);
    for pair in out[data_start..aligned_end].chunks_exact_mut(2) {
        let s = i16::from_le_bytes([pair[0], pair[1]]) as f64;
        let scaled = (s * gain).round().clamp(-32767.0, 32767.0) as i16;
        let le = scaled.to_le_bytes();
        pair[0] = le[0];
        pair[1] = le[1];
    }
    out
}

/// Best-effort non-blocking ALSA mixer sync (silently ignored on boards without a Master/Speaker slider).
pub fn sync_alsa_mixer_best_effort(volume: u8) {
    let pct = format!("{}%", volume.min(100));
    thread::spawn(move || {
        for ctrl in ["Master", "Speaker", "DAC", "Playback"] {
            let status = Command::new("amixer")
                .args(["-q", "sset", ctrl, &pct])
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status();
            if let Ok(st) = status {
                if st.success() {
                    break;
                }
            }
        }
    });
}

#[derive(Debug)]
pub enum AudioJob {
    Speak {
        text: String,
        fallback: ChimeKind,
    },
    PlayWav {
        wav_bytes: Vec<u8>,
    },
    #[allow(dead_code)]
    PlayChime {
        kind: ChimeKind,
    },
}

#[derive(Clone)]
pub struct AudioPlayer {
    tx: Sender<AudioJob>,
    pub speaking_active: Arc<AtomicBool>,
    pub volume: Arc<AtomicU8>,
}

impl AudioPlayer {
    pub fn start(recording_active: Arc<AtomicBool>, volume: Arc<AtomicU8>) -> Self {
        let (tx, rx) = mpsc::channel::<AudioJob>();
        let speaking_active = Arc::new(AtomicBool::new(false));
        let speak_flag = speaking_active.clone();
        let vol_arc = volume.clone();
        thread::spawn(move || {
            while let Ok(job) = rx.recv() {
                // Avoid running aplay concurrently with active PTT recording on RK817 codec
                let wait_start = Instant::now();
                while recording_active.load(Ordering::Relaxed)
                    && wait_start.elapsed() < Duration::from_secs(15)
                {
                    thread::sleep(Duration::from_millis(50));
                }

                let cur_vol = vol_arc.load(Ordering::Relaxed).min(100);
                if cur_vol == 0 {
                    continue;
                }

                match job {
                    AudioJob::Speak { text, fallback } => {
                        let clean = sanitize_tts_text(&text);
                        if clean.is_empty() {
                            let wav = scale_wav_pcm_s16le(&synth_chime_wav(fallback), cur_vol);
                            play_wav_bytes(&wav, "/tmp/vw_chime.wav");
                        } else {
                            speak_flag.store(true, Ordering::Relaxed);
                            match synthesize_sogou_tts_with_retry(&clean) {
                                Ok(wav) => {
                                    let scaled = scale_wav_pcm_s16le(&wav, cur_vol);
                                    play_wav_bytes(&scaled, "/tmp/vw_tts.wav");
                                }
                                Err(err) => {
                                    eprintln!(
                                        "[tts] Offline TTS unavailable ({}), playing chime fallback",
                                        err
                                    );
                                    let wav =
                                        scale_wav_pcm_s16le(&synth_chime_wav(fallback), cur_vol);
                                    play_wav_bytes(&wav, "/tmp/vw_chime.wav");
                                }
                            }
                            speak_flag.store(false, Ordering::Relaxed);
                        }
                    }
                    AudioJob::PlayWav { wav_bytes } => {
                        // Host `edge-tts` WAV is already scaled by `speaker_volume`; do NOT double-attenuate!
                        speak_flag.store(true, Ordering::Relaxed);
                        let data = if wav_bytes.starts_with(b"RIFF") {
                            wav_bytes
                        } else {
                            wrap_wav_s16le_16k(&wav_bytes)
                        };
                        play_wav_bytes(&data, "/tmp/vw_play.wav");
                        speak_flag.store(false, Ordering::Relaxed);
                    }
                    AudioJob::PlayChime { kind } => {
                        let wav = scale_wav_pcm_s16le(&synth_chime_wav(kind), cur_vol);
                        play_wav_bytes(&wav, "/tmp/vw_chime.wav");
                    }
                }
            }
        });
        Self {
            tx,
            speaking_active,
            volume,
        }
    }

    pub fn set_volume(&self, vol: u8) {
        self.volume.store(vol.min(100), Ordering::Relaxed);
    }

    pub fn speak(&self, text: impl Into<String>, fallback: ChimeKind) {
        let _ = self.tx.send(AudioJob::Speak {
            text: text.into(),
            fallback,
        });
    }

    pub fn play_wav(&self, wav_bytes: Vec<u8>) {
        let _ = self.tx.send(AudioJob::PlayWav { wav_bytes });
    }

    #[allow(dead_code)]
    pub fn chime(&self, kind: ChimeKind) {
        let _ = self.tx.send(AudioJob::PlayChime { kind });
    }
}

/// `--tts-test`: strict synthesize+play, returns the error instead of falling back to a chime.
pub fn tts_test_strict(text: &str) -> Result<usize, String> {
    let wav = synthesize_sogou_tts_with_retry(text)?;
    let n = wav.len();
    play_wav_bytes(&wav, "/tmp/vw_tts.wav");
    Ok(n)
}

/// Synchronous TTS helper used right before switching to stock OS so audio finishes cleanly.
#[allow(dead_code)]
pub fn speak_blocking_now(text: &str, fallback: ChimeKind, volume: u8) {
    let vol = volume.min(100);
    if vol == 0 {
        return;
    }
    let clean = sanitize_tts_text(text);
    if !clean.is_empty() {
        if let Ok(wav) = synthesize_sogou_tts_with_retry(&clean) {
            let scaled = scale_wav_pcm_s16le(&wav, vol);
            play_wav_bytes(&scaled, "/tmp/vw_tts.wav");
            return;
        }
    }
    let chime = scale_wav_pcm_s16le(&synth_chime_wav(fallback), vol);
    play_wav_bytes(&chime, "/tmp/vw_chime.wav");
}

fn sanitize_tts_text(input: &str) -> String {
    let mut out = String::with_capacity(input.len());
    let mut prev_space = false;
    for ch in input.chars() {
        if matches!(ch, '`' | '*' | '#' | '_' | '~' | '<' | '>') {
            continue;
        }
        if ch.is_whitespace() {
            if !prev_space && !out.is_empty() {
                out.push('，');
                prev_space = true;
            }
        } else {
            prev_space = false;
            out.push(ch);
        }
        if out.chars().count() >= 140 {
            break;
        }
    }
    out.trim_matches('，').trim().to_string()
}

fn play_wav_bytes(wav: &[u8], path: &str) {
    if fs::write(path, wav).is_ok() {
        let _ = Command::new("aplay")
            .args(["-q", "-D", "default", path])
            .status();
    }
}

fn synthesize_sogou_tts_with_retry(text: &str) -> Result<Vec<u8>, String> {
    match synthesize_sogou_tts_once(text) {
        Ok(wav) => Ok(wav),
        Err(first_err) => {
            thread::sleep(Duration::from_millis(120));
            synthesize_sogou_tts_once(text).map_err(|e| format!("{}; retry: {}", first_err, e))
        }
    }
}

#[cfg(unix)]
fn synthesize_sogou_tts_once(text: &str) -> Result<Vec<u8>, String> {
    use std::os::unix::net::UnixStream;

    let mut sock = UnixStream::connect(SGX_TTS_SOCKET)
        .map_err(|e| format!("connect {}: {}", SGX_TTS_SOCKET, e))?;
    let _ = sock.set_read_timeout(Some(Duration::from_secs(6)));
    let _ = sock.set_write_timeout(Some(Duration::from_secs(3)));

    let req_bytes = build_h2_grpc_tts_request(text);
    sock.write_all(&req_bytes)
        .map_err(|e| format!("h2 write: {}", e))?;
    sock.flush().map_err(|e| format!("h2 flush: {}", e))?;

    read_h2_grpc_tts_response(&mut sock)
}

#[cfg(not(unix))]
fn synthesize_sogou_tts_once(_text: &str) -> Result<Vec<u8>, String> {
    Err("Unix domain sockets not supported on non-Unix host".to_string())
}

// ============================================================================
// Protobuf + gRPC + HTTP/2 (h2c + HPACK) Wire Protocol Implementation
// ============================================================================

fn push_varint(mut v: usize, out: &mut Vec<u8>) {
    while v >= 0x80 {
        out.push(((v as u8) & 0x7F) | 0x80);
        v >>= 7;
    }
    out.push(v as u8);
}

fn encode_proto_bytes_field(field_number: u8, payload: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(2 + payload.len());
    out.push((field_number << 3) | 2); // wire type 2 = length-delimited
    push_varint(payload.len(), &mut out);
    out.extend_from_slice(payload);
    out
}

fn encode_proto_varint_field(field_number: u8, val: usize) -> Vec<u8> {
    let mut out = Vec::with_capacity(4);
    out.push(field_number << 3); // wire type 0 = varint
    push_varint(val, &mut out);
    out
}

/// Encode `sogou.speech.tts.v1.SynthesizeRequest`:
/// - field 1 (`input`): message `{ field 1 (text): utf8 }`
/// - field 2 (`config`): message `{
///     field 1 (voice_config): message `{ field 1 (language_code): "zh-cmn-Hans-CN" }`,
///     field 2 (audio_config): message `{ field 1 (audio_encoding): 1 (LINEAR16/WAV) }`
///   }`
pub fn encode_synthesize_request_proto(text: &str) -> Vec<u8> {
    let input_msg = encode_proto_bytes_field(1, text.as_bytes());
    let voice_cfg = encode_proto_bytes_field(1, b"zh-cmn-Hans-CN");
    // AudioConfig { 1 audio_encoding=LINEAR16(1), 2 speaking_rate(double), 3 pitch(double), 4 volume(double) }
    let mut audio_cfg = encode_proto_varint_field(1, 1);
    audio_cfg.push(0x11); // field 2, wire type 1 (fixed64): speaking_rate
    audio_cfg.extend_from_slice(&1.0f64.to_le_bytes());
    audio_cfg.push(0x21); // field 4, wire type 1 (fixed64): volume
    audio_cfg.extend_from_slice(&1.2f64.to_le_bytes());

    let mut config_inner = Vec::new();
    config_inner.extend_from_slice(&encode_proto_bytes_field(1, &voice_cfg));
    config_inner.extend_from_slice(&encode_proto_bytes_field(2, &audio_cfg));

    let mut root = Vec::new();
    root.extend_from_slice(&encode_proto_bytes_field(1, &input_msg));
    root.extend_from_slice(&encode_proto_bytes_field(2, &config_inner));
    root
}

fn push_h2_frame(frame_type: u8, flags: u8, stream_id: u32, payload: &[u8], out: &mut Vec<u8>) {
    let len = payload.len();
    out.push(((len >> 16) & 0xFF) as u8);
    out.push(((len >> 8) & 0xFF) as u8);
    out.push((len & 0xFF) as u8);
    out.push(frame_type);
    out.push(flags);
    out.extend_from_slice(&(stream_id & 0x7FFF_FFFF).to_be_bytes());
    out.extend_from_slice(payload);
}

fn push_hpack_str(s: &[u8], out: &mut Vec<u8>) {
    // Uncompressed literal string (H = 0) with 7-bit prefix integer
    if s.len() < 127 {
        out.push(s.len() as u8);
    } else {
        out.push(0x7F);
        push_varint(s.len() - 127, out);
    }
    out.extend_from_slice(s);
}

fn encode_grpc_hpack_headers() -> Vec<u8> {
    let mut h = Vec::with_capacity(128);
    // :method = POST (static table index 3 -> 0x80 | 3 = 0x83)
    h.push(0x83);
    // :scheme = http (static table index 6 -> 0x80 | 6 = 0x86)
    h.push(0x86);
    // :path = /sogou.speech.tts.v1.tts/Synthesize (literal without indexing, indexed name :path = 4)
    h.push(0x04);
    push_hpack_str(b"/sogou.speech.tts.v1.tts/StreamingSynthesize", &mut h);
    // :authority = localhost (literal without indexing, indexed name :authority = 1)
    h.push(0x01);
    push_hpack_str(b"localhost", &mut h);
    // content-type: application/grpc
    h.push(0x00);
    push_hpack_str(b"content-type", &mut h);
    push_hpack_str(b"application/grpc", &mut h);
    // te: trailers (required by gRPC HTTP/2 spec)
    h.push(0x00);
    push_hpack_str(b"te", &mut h);
    push_hpack_str(b"trailers", &mut h);
    // grpc-accept-encoding: identity (keeps response uncompressed)
    h.push(0x00);
    push_hpack_str(b"grpc-accept-encoding", &mut h);
    push_hpack_str(b"identity", &mut h);
    h
}

pub fn build_h2_grpc_tts_request(text: &str) -> Vec<u8> {
    let proto = encode_synthesize_request_proto(text);
    let mut grpc_msg = Vec::with_capacity(5 + proto.len());
    grpc_msg.push(0x00); // uncompressed flag
    grpc_msg.extend_from_slice(&(proto.len() as u32).to_be_bytes());
    grpc_msg.extend_from_slice(&proto);

    let mut wire = Vec::with_capacity(256 + grpc_msg.len());
    // 1. HTTP/2 Connection Preface
    wire.extend_from_slice(H2_PREFACE);

    // 2. Client SETTINGS: ENABLE_PUSH=0, INITIAL_WINDOW_SIZE=4MB (so WAV > 64KB never stalls)
    let settings_payload: [u8; 12] = [
        0x00, 0x02, 0x00, 0x00, 0x00, 0x00, // ENABLE_PUSH = 0
        0x00, 0x04, 0x00, 0x40, 0x00, 0x00, // INITIAL_WINDOW_SIZE = 4,194,304
    ];
    push_h2_frame(0x04, 0x00, 0, &settings_payload, &mut wire);

    // 3. Connection-level WINDOW_UPDATE (+4MB on stream 0)
    let win_inc = 4_128_769u32.to_be_bytes();
    push_h2_frame(0x08, 0x00, 0, &win_inc, &mut wire);

    // 4. HEADERS frame on stream 1 (END_HEADERS = 0x04)
    let headers = encode_grpc_hpack_headers();
    push_h2_frame(0x01, 0x04, 1, &headers, &mut wire);

    // 5. DATA frame(s) on stream 1 (chunked <= 16384 bytes, END_STREAM = 0x01 on final chunk)
    let chunks: Vec<&[u8]> = if grpc_msg.is_empty() {
        vec![&[]]
    } else {
        grpc_msg.chunks(16384).collect()
    };
    for (idx, chunk) in chunks.iter().enumerate() {
        let flags = if idx + 1 == chunks.len() { 0x01 } else { 0x00 };
        push_h2_frame(0x00, flags, 1, chunk, &mut wire);
    }

    wire
}

pub fn read_h2_grpc_tts_response<R: Read + Write>(io: &mut R) -> Result<Vec<u8>, String> {
    let mut grpc_stream_data = Vec::new();
    let mut last_grpc_status: Option<String> = None;
    let deadline = Instant::now() + Duration::from_secs(8);

    while Instant::now() < deadline {
        let mut hdr = [0u8; 9];
        if let Err(e) = io.read_exact(&mut hdr) {
            if !grpc_stream_data.is_empty() {
                break;
            }
            return Err(format!("read frame hdr: {}", e));
        }
        let len = ((hdr[0] as usize) << 16) | ((hdr[1] as usize) << 8) | (hdr[2] as usize);
        let frame_type = hdr[3];
        let flags = hdr[4];
        let stream_id = u32::from_be_bytes([hdr[5], hdr[6], hdr[7], hdr[8]]) & 0x7FFF_FFFF;

        if len > 8 * 1024 * 1024 {
            return Err(format!("HTTP/2 frame too large: {}", len));
        }

        let mut payload = vec![0u8; len];
        if len > 0 {
            io.read_exact(&mut payload)
                .map_err(|e| format!("read frame payload: {}", e))?;
        }

        match frame_type {
            0x04 => {
                // SETTINGS: send ACK if not already ACK
                if (flags & 0x01) == 0 {
                    let mut ack = Vec::with_capacity(9);
                    push_h2_frame(0x04, 0x01, 0, &[], &mut ack);
                    let _ = io.write_all(&ack);
                    let _ = io.flush();
                }
            }
            0x06 => {
                // PING: echo PING ACK
                if (flags & 0x01) == 0 && payload.len() == 8 {
                    let mut ack = Vec::with_capacity(17);
                    push_h2_frame(0x06, 0x01, 0, &payload, &mut ack);
                    let _ = io.write_all(&ack);
                    let _ = io.flush();
                }
            }
            0x00 if stream_id == 1 => {
                // DATA frame on stream 1
                let data_slice = if (flags & 0x08) != 0 && !payload.is_empty() {
                    let pad = payload[0] as usize;
                    if 1 + pad <= payload.len() {
                        &payload[1..payload.len() - pad]
                    } else {
                        &[]
                    }
                } else {
                    payload.as_slice()
                };
                grpc_stream_data.extend_from_slice(data_slice);
                if (flags & 0x01) != 0 {
                    // END_STREAM on DATA
                    break;
                }
            }
            0x01 if stream_id == 1 => {
                // HEADERS or Trailers on stream 1 (best-effort grpc-status extraction)
                if let Some(st) = scan_grpc_status(&payload) {
                    last_grpc_status = Some(st);
                }
                if (flags & 0x01) != 0 {
                    // END_STREAM on trailers!
                    break;
                }
            }
            0x03 if stream_id == 1 => {
                // RST_STREAM
                break;
            }
            0x07 => {
                // GOAWAY — if we already received stream 1 data, parse it; else error
                if !grpc_stream_data.is_empty() {
                    break;
                }
            }
            _ => {}
        }
    }

    match extract_audio_from_grpc_stream(&grpc_stream_data) {
        Ok(wav) => Ok(wav),
        Err(e) => {
            if let Some(st) = last_grpc_status {
                if st != "0" {
                    eprintln!("[tts] grpc-status={}", st);
                    return Err(format!("grpc-status={} ({})", st, e));
                }
            }
            Err(e)
        }
    }
}

/// Best-effort scan of an (uncompressed-literal) HPACK header block for `grpc-status`.
fn scan_grpc_status(block: &[u8]) -> Option<String> {
    let needle = b"grpc-status";
    let pos = block.windows(needle.len()).position(|w| w == needle)?;
    let mut p = pos + needle.len();
    if p >= block.len() {
        return None;
    }
    let len = (block[p] & 0x7F) as usize;
    p += 1;
    if len == 0 || p + len > block.len() {
        return None;
    }
    let val = &block[p..p + len];
    if val.iter().all(|b| b.is_ascii_digit()) {
        return Some(String::from_utf8_lossy(val).to_string());
    }
    None
}

fn read_varint(buf: &[u8], pos: &mut usize) -> Result<u64, String> {
    let mut val = 0u64;
    let mut shift = 0u32;
    while *pos < buf.len() {
        let b = buf[*pos];
        *pos += 1;
        val |= ((b & 0x7F) as u64) << shift;
        if (b & 0x80) == 0 {
            return Ok(val);
        }
        shift += 7;
        if shift >= 64 {
            return Err("Protobuf varint overflow".to_string());
        }
    }
    Err("Truncated protobuf varint".to_string())
}

pub fn extract_audio_from_grpc_stream(grpc_buf: &[u8]) -> Result<Vec<u8>, String> {
    if grpc_buf.len() < 5 {
        return Err(format!("Empty/short gRPC response ({} bytes)", grpc_buf.len()));
    }
    let mut cursor = 0usize;
    let mut collected_wav: Vec<u8> = Vec::new();
    let mut raw_pcm_chunks: Vec<u8> = Vec::new();

    while cursor + 5 <= grpc_buf.len() {
        let _compressed = grpc_buf[cursor];
        let msg_len = u32::from_be_bytes([
            grpc_buf[cursor + 1],
            grpc_buf[cursor + 2],
            grpc_buf[cursor + 3],
            grpc_buf[cursor + 4],
        ]) as usize;
        cursor += 5;
        if cursor + msg_len > grpc_buf.len() {
            return Err("Truncated gRPC message frame".to_string());
        }
        let proto = &grpc_buf[cursor..cursor + msg_len];
        cursor += msg_len;

        let mut p = 0usize;
        while p < proto.len() {
            let tag = read_varint(proto, &mut p)?;
            let field_num = tag >> 3;
            let wire_type = tag & 0x07;
            match wire_type {
                0 => {
                    let _ = read_varint(proto, &mut p)?;
                }
                1 => {
                    if p + 8 > proto.len() {
                        return Err("Truncated fixed64".to_string());
                    }
                    p += 8;
                }
                5 => {
                    if p + 4 > proto.len() {
                        return Err("Truncated fixed32".to_string());
                    }
                    p += 4;
                }
                2 => {
                    let len = read_varint(proto, &mut p)? as usize;
                    if p + len > proto.len() {
                        return Err("Truncated length-delimited field".to_string());
                    }
                    let slice = &proto[p..p + len];
                    p += len;
                    if field_num == 2 && !slice.is_empty() {
                        if slice.starts_with(b"RIFF") {
                            if collected_wav.is_empty() {
                                collected_wav.extend_from_slice(slice);
                            } else if slice.len() > 44 {
                                // Concatenate multi-chunk WAV PCM payloads if streamed
                                raw_pcm_chunks.extend_from_slice(&slice[44..]);
                            }
                        } else {
                            raw_pcm_chunks.extend_from_slice(slice);
                        }
                    }
                }
                _ => return Err(format!("Unsupported protobuf wire type {}", wire_type)),
            }
        }
    }

    if !collected_wav.is_empty() {
        if collected_wav.len() >= 44 {
            // Always rebuild the header: streaming WAV headers may carry 0 / 0xFFFFFFFF sizes.
            let mut full_pcm = Vec::with_capacity(collected_wav.len() - 44 + raw_pcm_chunks.len());
            full_pcm.extend_from_slice(&collected_wav[44..]);
            full_pcm.extend_from_slice(&raw_pcm_chunks);
            return Ok(wrap_wav_s16le_16k(&full_pcm));
        }
        return Ok(collected_wav);
    }
    if !raw_pcm_chunks.is_empty() {
        return Ok(wrap_wav_s16le_16k(&raw_pcm_chunks));
    }
    Err("No audio_content(2) found in SynthesizeResponse".to_string())
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Cursor;

    struct MockPipe {
        rx: Cursor<Vec<u8>>,
        tx: Vec<u8>,
    }

    impl Read for MockPipe {
        fn read(&mut self, buf: &mut [u8]) -> std::io::Result<usize> {
            self.rx.read(buf)
        }
    }

    impl Write for MockPipe {
        fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
            self.tx.extend_from_slice(buf);
            Ok(buf.len())
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    #[test]
    fn test_h2_grpc_tts_full_frame_roundtrip() {
        let _ = SGX_TTS_SOCKET;
        let wire_req = build_h2_grpc_tts_request("你好世界");
        assert!(wire_req.starts_with(H2_PREFACE));

        // Build mock server HTTP/2 response: SETTINGS + HEADERS + DATA + TRAILERS(END_STREAM)
        let wav = wrap_wav_s16le_16k(&[1u8, 2, 3, 4]);
        let proto_resp = encode_proto_bytes_field(2, &wav);
        let mut grpc_resp = vec![0x00];
        grpc_resp.extend_from_slice(&(proto_resp.len() as u32).to_be_bytes());
        grpc_resp.extend_from_slice(&proto_resp);

        let mut server_frames = Vec::new();
        push_h2_frame(0x04, 0x00, 0, &[], &mut server_frames); // Server SETTINGS
        push_h2_frame(0x01, 0x04, 1, &[0x88], &mut server_frames); // :status 200
        push_h2_frame(0x00, 0x00, 1, &grpc_resp, &mut server_frames); // DATA
        push_h2_frame(0x01, 0x05, 1, &[0x00], &mut server_frames); // Trailers + END_STREAM

        let mut pipe = MockPipe {
            rx: Cursor::new(server_frames),
            tx: Vec::new(),
        };
        let extracted = read_h2_grpc_tts_response(&mut pipe).unwrap();
        assert_eq!(extracted, wav);
        // Verify client sent SETTINGS ACK (9 bytes: 00 00 00 04 01 00 00 00 00)
        assert_eq!(&pipe.tx[..9], &[0, 0, 0, 4, 1, 0, 0, 0, 0]);
    }

    #[test]
    fn test_scale_wav_pcm_s16le_curve_and_clamp() {
        let mut pcm = Vec::new();
        for s in [10000i16, -10000i16, 30000i16, -30000i16] {
            pcm.extend_from_slice(&s.to_le_bytes());
        }
        let wav = wrap_wav_s16le_16k(&pcm);

        // Volume 0 -> silence
        let v0 = scale_wav_pcm_s16le(&wav, 0);
        for pair in v0[44..].chunks_exact(2) {
            assert_eq!(i16::from_le_bytes([pair[0], pair[1]]), 0);
        }

        // Volume 80 -> ~0.8944x (10000 -> ~8944)
        let v80 = scale_wav_pcm_s16le(&wav, 80);
        let s0 = i16::from_le_bytes([v80[44], v80[45]]);
        assert!((8900..=9000).contains(&s0), "expected ~8944, got {}", s0);

        // Volume 100 -> 1.25x with safe clipping at +/-32767
        let v100 = scale_wav_pcm_s16le(&wav, 100);
        let s_pos = i16::from_le_bytes([v100[48], v100[49]]);
        let s_neg = i16::from_le_bytes([v100[50], v100[51]]);
        assert_eq!(s_pos, 32767);
        assert_eq!(s_neg, -32767);
    }
}
