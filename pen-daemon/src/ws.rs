//! Pure-std RFC 6455 WebSocket server on 127.0.0.1:18765 for QtQuick 2.7 Main.qml HUD.

use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use crate::codec::websocket_accept_key;

#[derive(Clone)]
pub struct WsHub {
    clients: Arc<Mutex<Vec<TcpStream>>>,
    latest_snapshot: Arc<Mutex<String>>,
}

impl WsHub {
    pub fn new(initial_snapshot: String) -> Self {
        Self {
            clients: Arc::new(Mutex::new(Vec::new())),
            latest_snapshot: Arc::new(Mutex::new(initial_snapshot)),
        }
    }

    pub fn start_listener(&self, bind_addr: &str, ui_tx: Sender<String>) {
        let hub = self.clone();
        let addr = bind_addr.to_string();
        thread::spawn(move || loop {
            match TcpListener::bind(&addr) {
                Ok(listener) => {
                    eprintln!("[ws] Listening for QML HUD on ws://{}", addr);
                    for incoming in listener.incoming() {
                        if let Ok(stream) = incoming {
                            let hub_c = hub.clone();
                            let tx_c = ui_tx.clone();
                            thread::spawn(move || handle_ws_client(stream, hub_c, tx_c));
                        }
                    }
                }
                Err(e) => {
                    eprintln!("[ws] Bind {} failed: {}, retrying in 1s...", addr, e);
                    thread::sleep(Duration::from_secs(1));
                }
            }
        });
    }

    /// Update stored snapshot and broadcast to all connected QML HUD clients.
    pub fn broadcast_snapshot(&self, snapshot_json: String) {
        if let Ok(mut snap) = self.latest_snapshot.lock() {
            *snap = snapshot_json.clone();
        }
        self.broadcast_raw_text(&snapshot_json);
    }

    /// Broadcast transient high-rate frames (e.g., 20Hz RMS bars) without overwriting snapshot.
    pub fn broadcast_ephemeral(&self, msg_json: &str) {
        self.broadcast_raw_text(msg_json);
    }

    fn broadcast_raw_text(&self, text: &str) {
        let frame = encode_ws_frame(0x1, text.as_bytes());
        if let Ok(mut list) = self.clients.lock() {
            list.retain_mut(|stream| stream.write_all(&frame).is_ok() && stream.flush().is_ok());
        }
    }
}

pub fn encode_ws_frame(opcode: u8, payload: &[u8]) -> Vec<u8> {
    let mut frame = Vec::with_capacity(10 + payload.len());
    frame.push(0x80 | (opcode & 0x0F)); // FIN = 1, unmasked server->client
    let len = payload.len();
    if len < 126 {
        frame.push(len as u8);
    } else if len <= 65535 {
        frame.push(126);
        frame.extend_from_slice(&(len as u16).to_be_bytes());
    } else {
        frame.push(127);
        frame.extend_from_slice(&(len as u64).to_be_bytes());
    }
    frame.extend_from_slice(payload);
    frame
}

fn read_http_upgrade_headers(stream: &mut TcpStream) -> Result<String, String> {
    let mut buf = Vec::with_capacity(512);
    let mut byte = [0u8; 1];
    while buf.len() < 8192 {
        match stream.read(&mut byte) {
            Ok(0) => return Err("EOF during WS handshake".to_string()),
            Ok(_) => {
                buf.push(byte[0]);
                if buf.ends_with(b"\r\n\r\n") {
                    return String::from_utf8(buf)
                        .map_err(|_| "Non-UTF8 HTTP headers".to_string());
                }
            }
            Err(e) => return Err(format!("Read error during handshake: {}", e)),
        }
    }
    Err("HTTP header too large".to_string())
}

fn handle_ws_client(mut stream: TcpStream, hub: WsHub, ui_tx: Sender<String>) {
    let _ = stream.set_nodelay(true);
    let _ = stream.set_read_timeout(Some(Duration::from_secs(5)));
    let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));

    let req = match read_http_upgrade_headers(&mut stream) {
        Ok(r) => r,
        Err(_) => return,
    };

    let mut ws_key: Option<String> = None;
    for line in req.lines() {
        if let Some((name, val)) = line.split_once(':') {
            if name.trim().eq_ignore_ascii_case("sec-websocket-key") {
                ws_key = Some(val.trim().to_string());
                break;
            }
        }
    }

    let Some(client_key) = ws_key else {
        let _ = stream.write_all(b"HTTP/1.1 400 Bad Request\r\n\r\n");
        return;
    };

    let accept = websocket_accept_key(&client_key);
    let resp = format!(
        "HTTP/1.1 101 Switching Protocols\r\n\
         Upgrade: websocket\r\n\
         Connection: Upgrade\r\n\
         Sec-WebSocket-Accept: {}\r\n\r\n",
        accept
    );
    if stream.write_all(resp.as_bytes()).is_err() || stream.flush().is_err() {
        return;
    }

    // Immediately push current full HUD snapshot to newly connected QML view
    if let Ok(snap) = hub.latest_snapshot.lock() {
        let init_frame = encode_ws_frame(0x1, snap.as_bytes());
        if stream.write_all(&init_frame).is_err() || stream.flush().is_err() {
            return;
        }
    }

    if let Ok(writer_clone) = stream.try_clone() {
        let _ = writer_clone.set_write_timeout(Some(Duration::from_millis(400)));
        if let Ok(mut list) = hub.clients.lock() {
            list.push(writer_clone);
        }
    }

    // Blocking read loop for incoming frames from QML HUD
    let _ = stream.set_read_timeout(None);
    let mut text_accum = Vec::new();

    loop {
        let mut hdr = [0u8; 2];
        if stream.read_exact(&mut hdr).is_err() {
            break;
        }
        let fin = (hdr[0] & 0x80) != 0;
        let opcode = hdr[0] & 0x0F;
        let masked = (hdr[1] & 0x80) != 0;
        let mut len = (hdr[1] & 0x7F) as usize;

        if len == 126 {
            let mut ext = [0u8; 2];
            if stream.read_exact(&mut ext).is_err() {
                break;
            }
            len = u16::from_be_bytes(ext) as usize;
        } else if len == 127 {
            let mut ext = [0u8; 8];
            if stream.read_exact(&mut ext).is_err() {
                break;
            }
            let raw_len = u64::from_be_bytes(ext);
            if raw_len > 1_048_576 {
                break;
            }
            len = raw_len as usize;
        }

        if len > 1_048_576 {
            break;
        }

        let mut mask_key = [0u8; 4];
        if masked && stream.read_exact(&mut mask_key).is_err() {
            break;
        }

        let mut payload = vec![0u8; len];
        if len > 0 && stream.read_exact(&mut payload).is_err() {
            break;
        }
        if masked {
            for (i, b) in payload.iter_mut().enumerate() {
                *b ^= mask_key[i & 3];
            }
        }

        match opcode {
            0x1 => {
                text_accum.clear();
                text_accum.extend_from_slice(&payload);
                if fin {
                    if let Ok(s) = String::from_utf8(std::mem::take(&mut text_accum)) {
                        let _ = ui_tx.send(s);
                    }
                }
            }
            0x0 => {
                text_accum.extend_from_slice(&payload);
                if fin {
                    if let Ok(s) = String::from_utf8(std::mem::take(&mut text_accum)) {
                        let _ = ui_tx.send(s);
                    }
                }
            }
            0x9 => {
                // Ping -> Pong
                let pong = encode_ws_frame(0xA, &payload);
                let _ = stream.write_all(&pong);
                let _ = stream.flush();
            }
            0x8 => {
                // Close
                let close = encode_ws_frame(0x8, &[]);
                let _ = stream.write_all(&close);
                break;
            }
            _ => {}
        }
    }
}
