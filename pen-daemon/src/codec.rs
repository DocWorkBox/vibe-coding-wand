//! Pure-std codecs: Base64 (RFC 4648), SHA-1 (for RFC 6455 WebSocket handshake),
//! 44-byte 16kHz mono S16_LE WAV builder, RMS meter, and crisp fallback chimes.

const B64_TABLE: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

pub fn base64_encode(data: &[u8]) -> String {
    let mut out = String::with_capacity(((data.len() + 2) / 3) * 4);
    let mut i = 0;
    while i + 3 <= data.len() {
        let n = ((data[i] as u32) << 16) | ((data[i + 1] as u32) << 8) | (data[i + 2] as u32);
        out.push(B64_TABLE[((n >> 18) & 0x3F) as usize] as char);
        out.push(B64_TABLE[((n >> 12) & 0x3F) as usize] as char);
        out.push(B64_TABLE[((n >> 6) & 0x3F) as usize] as char);
        out.push(B64_TABLE[(n & 0x3F) as usize] as char);
        i += 3;
    }
    let rem = data.len() - i;
    if rem == 1 {
        let n = (data[i] as u32) << 16;
        out.push(B64_TABLE[((n >> 18) & 0x3F) as usize] as char);
        out.push(B64_TABLE[((n >> 12) & 0x3F) as usize] as char);
        out.push('=');
        out.push('=');
    } else if rem == 2 {
        let n = ((data[i] as u32) << 16) | ((data[i + 1] as u32) << 8);
        out.push(B64_TABLE[((n >> 18) & 0x3F) as usize] as char);
        out.push(B64_TABLE[((n >> 12) & 0x3F) as usize] as char);
        out.push(B64_TABLE[((n >> 6) & 0x3F) as usize] as char);
        out.push('=');
    }
    out
}

#[inline]
fn b64_val(b: u8) -> Option<u8> {
    match b {
        b'A'..=b'Z' => Some(b - b'A'),
        b'a'..=b'z' => Some(b - b'a' + 26),
        b'0'..=b'9' => Some(b - b'0' + 52),
        b'+' | b'-' => Some(62),
        b'/' | b'_' => Some(63),
        _ => None,
    }
}

pub fn base64_decode(input: &str) -> Result<Vec<u8>, String> {
    let mut clean = Vec::with_capacity(input.len());
    for &b in input.as_bytes() {
        if b == b' ' || b == b'\r' || b == b'\n' || b == b'\t' {
            continue;
        }
        clean.push(b);
    }
    if clean.is_empty() {
        return Ok(Vec::new());
    }
    let mut out = Vec::with_capacity((clean.len() / 4) * 3);
    let mut buf = [0u8; 4];
    let mut count = 0usize;
    let mut pad = 0usize;

    for &b in &clean {
        if b == b'=' {
            buf[count] = 0;
            count += 1;
            pad += 1;
        } else if let Some(v) = b64_val(b) {
            if pad > 0 {
                return Err("Invalid padding in base64".to_string());
            }
            buf[count] = v;
            count += 1;
        } else {
            return Err(format!("Invalid base64 byte: 0x{:02x}", b));
        }

        if count == 4 {
            let n = ((buf[0] as u32) << 18)
                | ((buf[1] as u32) << 12)
                | ((buf[2] as u32) << 6)
                | (buf[3] as u32);
            out.push(((n >> 16) & 0xFF) as u8);
            if pad < 2 {
                out.push(((n >> 8) & 0xFF) as u8);
            }
            if pad < 1 {
                out.push((n & 0xFF) as u8);
            }
            count = 0;
            pad = 0;
        }
    }
    if count != 0 {
        if count == 2 {
            let n = ((buf[0] as u32) << 18) | ((buf[1] as u32) << 12);
            out.push(((n >> 16) & 0xFF) as u8);
        } else if count == 3 {
            let n = ((buf[0] as u32) << 18) | ((buf[1] as u32) << 12) | ((buf[2] as u32) << 6);
            out.push(((n >> 16) & 0xFF) as u8);
            out.push(((n >> 8) & 0xFF) as u8);
        } else {
            return Err("Truncated base64 input".to_string());
        }
    }
    Ok(out)
}

/// Pure-std SHA-1 implementation (RFC 3174) solely for RFC 6455 WebSocket handshake.
pub fn sha1(data: &[u8]) -> [u8; 20] {
    let mut h0: u32 = 0x67452301;
    let mut h1: u32 = 0xEFCDAB89;
    let mut h2: u32 = 0x98BADCFE;
    let mut h3: u32 = 0x10325476;
    let mut h4: u32 = 0xC3D2E1F0;

    let bit_len = (data.len() as u64) * 8;
    let mut msg = Vec::with_capacity(data.len() + 72);
    msg.extend_from_slice(data);
    msg.push(0x80);
    while (msg.len() % 64) != 56 {
        msg.push(0x00);
    }
    msg.extend_from_slice(&bit_len.to_be_bytes());

    for chunk in msg.chunks_exact(64) {
        let mut w = [0u32; 80];
        for i in 0..16 {
            let j = i * 4;
            w[i] = u32::from_be_bytes([chunk[j], chunk[j + 1], chunk[j + 2], chunk[j + 3]]);
        }
        for i in 16..80 {
            w[i] = (w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16]).rotate_left(1);
        }

        let mut a = h0;
        let mut b = h1;
        let mut c = h2;
        let mut d = h3;
        let mut e = h4;

        for i in 0..80 {
            let (f, k) = match i {
                0..=19 => ((b & c) | ((!b) & d), 0x5A827999u32),
                20..=39 => (b ^ c ^ d, 0x6ED9EBA1u32),
                40..=59 => ((b & c) | (b & d) | (c & d), 0x8F1BBCDCu32),
                _ => (b ^ c ^ d, 0xCA62C1D6u32),
            };
            let temp = a
                .rotate_left(5)
                .wrapping_add(f)
                .wrapping_add(e)
                .wrapping_add(k)
                .wrapping_add(w[i]);
            e = d;
            d = c;
            c = b.rotate_left(30);
            b = a;
            a = temp;
        }

        h0 = h0.wrapping_add(a);
        h1 = h1.wrapping_add(b);
        h2 = h2.wrapping_add(c);
        h3 = h3.wrapping_add(d);
        h4 = h4.wrapping_add(e);
    }

    let mut digest = [0u8; 20];
    digest[0..4].copy_from_slice(&h0.to_be_bytes());
    digest[4..8].copy_from_slice(&h1.to_be_bytes());
    digest[8..12].copy_from_slice(&h2.to_be_bytes());
    digest[12..16].copy_from_slice(&h3.to_be_bytes());
    digest[16..20].copy_from_slice(&h4.to_be_bytes());
    digest
}

pub fn websocket_accept_key(client_key: &str) -> String {
    let mut combined = String::with_capacity(client_key.len() + 36);
    combined.push_str(client_key.trim());
    combined.push_str("258EAFA5-E914-47DA-95CA-C5AB0DC85B11");
    base64_encode(&sha1(combined.as_bytes()))
}

/// Wrap raw 16kHz 1-channel S16_LE PCM bytes with a standard 44-byte RIFF/WAVE header.
pub fn wrap_wav_s16le_16k(pcm: &[u8]) -> Vec<u8> {
    let pcm_len = pcm.len() as u32;
    let riff_len = 36u32.saturating_add(pcm_len);
    let mut wav = Vec::with_capacity(44 + pcm.len());
    wav.extend_from_slice(b"RIFF");
    wav.extend_from_slice(&riff_len.to_le_bytes());
    wav.extend_from_slice(b"WAVE");
    wav.extend_from_slice(b"fmt ");
    wav.extend_from_slice(&16u32.to_le_bytes()); // fmt chunk size
    wav.extend_from_slice(&1u16.to_le_bytes()); // PCM format = 1
    wav.extend_from_slice(&1u16.to_le_bytes()); // mono = 1 channel
    wav.extend_from_slice(&16000u32.to_le_bytes()); // sample rate = 16000 Hz
    wav.extend_from_slice(&32000u32.to_le_bytes()); // byte rate = 16000 * 1 * 2
    wav.extend_from_slice(&2u16.to_le_bytes()); // block align = 2
    wav.extend_from_slice(&16u16.to_le_bytes()); // bits per sample = 16
    wav.extend_from_slice(b"data");
    wav.extend_from_slice(&pcm_len.to_le_bytes());
    wav.extend_from_slice(pcm);
    wav
}

/// Compute perceptual normalized RMS [0.0, 1.0] from S16_LE PCM slice.
pub fn compute_rms_level(pcm_s16le: &[u8]) -> f32 {
    let n_samples = pcm_s16le.len() / 2;
    if n_samples == 0 {
        return 0.0;
    }
    let mut sum_sq: f64 = 0.0;
    for pair in pcm_s16le.chunks_exact(2) {
        let s = i16::from_le_bytes([pair[0], pair[1]]) as f64 / 32768.0;
        sum_sq += s * s;
    }
    let rms = (sum_sq / (n_samples as f64)).sqrt() as f32;
    // Perceptual boost so normal speech (-24 dBFS .. -6 dBFS) drives lively HUD bars
    (rms * 5.2).sqrt().clamp(0.0, 1.0)
}

#[allow(dead_code)]
#[derive(Clone, Copy, Debug)]
pub enum ChimeKind {
    ModeSwitch,
    ApprovalAlert,
    ConfirmAllow,
    ConfirmDeny,
    Info,
}

/// Synthesize a crisp 16kHz S16_LE WAV chime in memory (fallback when offline TTS socket is busy).
pub fn synth_chime_wav(kind: ChimeKind) -> Vec<u8> {
    let notes: &[(f32, u32)] = match kind {
        ChimeKind::ModeSwitch => &[(587.33, 70), (880.0, 95)],          // D5 -> A5
        ChimeKind::ApprovalAlert => &[(783.99, 85), (1046.5, 85), (1318.5, 130)], // G5-C6-E6
        ChimeKind::ConfirmAllow => &[(659.25, 65), (987.77, 110)],      // E5 -> B5
        ChimeKind::ConfirmDeny => &[(493.88, 80), (329.63, 130)],       // B4 -> E4
        ChimeKind::Info => &[(698.46, 75), (880.0, 95)],                // F5 -> A5
    };
    let sr = 16000.0f32;
    let mut pcm = Vec::new();
    for &(freq, dur_ms) in notes {
        let total = ((sr * (dur_ms as f32)) / 1000.0) as usize;
        let attack = (sr * 0.008) as usize;
        let release = (sr * 0.030) as usize;
        for i in 0..total {
            let t = (i as f32) / sr;
            let mut env = 1.0f32;
            if i < attack && attack > 0 {
                env = (i as f32) / (attack as f32);
            } else if i + release > total && release > 0 {
                env = ((total - i) as f32) / (release as f32);
            }
            let fundamental = (2.0 * std::f32::consts::PI * freq * t).sin();
            let overtone = 0.22 * (2.0 * std::f32::consts::PI * freq * 2.0 * t).sin();
            let sample = ((fundamental + overtone) * env * 0.32 * 32767.0)
                .clamp(-32767.0, 32767.0) as i16;
            pcm.extend_from_slice(&sample.to_le_bytes());
        }
        // 18ms gap between notes
        let gap = (sr * 0.018) as usize;
        pcm.resize(pcm.len() + gap * 2, 0u8);
    }
    wrap_wav_s16le_16k(&pcm)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_rfc6455_websocket_accept() {
        assert_eq!(
            websocket_accept_key("dGhlIHNhbXBsZSBub25jZQ=="),
            "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="
        );
    }

    #[test]
    fn test_base64_roundtrip() {
        for len in [0usize, 1, 2, 3, 4, 5, 31, 64, 129] {
            let data: Vec<u8> = (0..len).map(|i| ((i * 73 + 19) & 0xFF) as u8).collect();
            let enc = base64_encode(&data);
            let dec = base64_decode(&enc).unwrap();
            assert_eq!(data, dec);
        }
    }

    #[test]
    fn test_wav_header() {
        let pcm = vec![0u8; 3200];
        let wav = wrap_wav_s16le_16k(&pcm);
        assert_eq!(wav.len(), 3244);
        assert_eq!(&wav[0..4], b"RIFF");
        assert_eq!(&wav[8..12], b"WAVE");
        assert_eq!(&wav[36..40], b"data");
        assert_eq!(u32::from_le_bytes([wav[40], wav[41], wav[42], wav[43]]), 3200);
    }
}
