//! Pure-std BlueZ 4.101 D-Bus Pairing Agent over `unix:///var/run/dbus/system_bus_socket`.
//!
//! Zero third-party dependencies. Implements SASL EXTERNAL authentication, little-endian D-Bus
//! wire framing/unmarshaling, `org.bluez.Adapter.RegisterAgent("/vibewand/agent", "NoInputNoOutput")`,
//! automatic approval of `RequestConfirmation` / `Authorize` / `RequestPinCode` / `RequestPasskey`,
//! `Device.SetProperty("Trusted", true)`, and interactive `CreatePairedDevice` initiated from the HUD.

#[cfg(unix)]
use std::io::{ErrorKind, Read, Write};
use std::sync::mpsc::{self, Sender};
#[cfg(unix)]
use std::thread;
#[cfg(unix)]
use std::time::{Duration, Instant};

#[cfg(unix)]
use crate::json::JsonBuilder;
use crate::ws::WsHub;

#[cfg(unix)]
pub const SYSTEM_BUS_PATH: &str = "/var/run/dbus/system_bus_socket";
pub const AGENT_PATH: &str = "/vibewand/agent";
#[cfg(unix)]
pub const PAIR_AGENT_PATH: &str = "/vibewand/pair_agent";
pub const AGENT_CAPABILITY: &str = "NoInputNoOutput";
pub const ADAPTER_ALIAS: &str = "VibeCodingWand-TR205";

const MSG_METHOD_CALL: u8 = 1;
const MSG_METHOD_RETURN: u8 = 2;
#[cfg(unix)]
const MSG_ERROR: u8 = 3;

#[derive(Clone)]
pub struct BtAgentHandle {
    tx: Sender<AgentCmd>,
}

#[allow(dead_code)]
enum AgentCmd {
    PairDevice { mac: String, name: String },
}

impl BtAgentHandle {
    pub fn pair_device(&self, mac: String, name: String) -> bool {
        self.tx.send(AgentCmd::PairDevice { mac, name }).is_ok()
    }
}

#[cfg(unix)]
fn broadcast_bt_status(ws_hub: &WsHub, busy: bool, ok: bool, message: &str) {
    let mut b = JsonBuilder::new();
    b.str("type", "bt_connect_status")
        .bool("busy", busy)
        .bool("ok", ok)
        .str("message", message);
    ws_hub.broadcast_ephemeral(&b.finish());
}

// ============================================================================
// Pure-std D-Bus Wire Protocol Codec (Little-Endian 'l')
// ============================================================================

#[inline]
fn pad_to(buf: &mut Vec<u8>, align: usize) {
    let rem = buf.len() % align;
    if rem != 0 {
        buf.resize(buf.len() + (align - rem), 0u8);
    }
}

fn write_dbus_str(buf: &mut Vec<u8>, s: &str) {
    pad_to(buf, 4);
    buf.extend_from_slice(&(s.len() as u32).to_le_bytes());
    buf.extend_from_slice(s.as_bytes());
    buf.push(0u8);
}

fn write_dbus_sig(buf: &mut Vec<u8>, sig: &str) {
    buf.push(sig.len() as u8);
    buf.extend_from_slice(sig.as_bytes());
    buf.push(0u8);
}

fn write_dbus_u32(buf: &mut Vec<u8>, v: u32) {
    pad_to(buf, 4);
    buf.extend_from_slice(&v.to_le_bytes());
}

fn write_dbus_bool(buf: &mut Vec<u8>, v: bool) {
    write_dbus_u32(buf, if v { 1 } else { 0 });
}

fn write_header_field_str(fields: &mut Vec<u8>, code: u8, sig: &str, val: &str) {
    // Each struct (yv) in the header array is 8-byte aligned (array data starts at msg offset 16 = 8*2)
    pad_to(fields, 8);
    fields.push(code);
    write_dbus_sig(fields, sig);
    write_dbus_str(fields, val);
}

fn write_header_field_sig(fields: &mut Vec<u8>, code: u8, sig_val: &str) {
    pad_to(fields, 8);
    fields.push(code);
    write_dbus_sig(fields, "g");
    write_dbus_sig(fields, sig_val);
}

fn write_header_field_u32(fields: &mut Vec<u8>, code: u8, val: u32) {
    pad_to(fields, 8);
    fields.push(code);
    write_dbus_sig(fields, "u");
    write_dbus_u32(fields, val);
}

pub fn build_method_call(
    serial: u32,
    destination: &str,
    path: &str,
    interface: &str,
    member: &str,
    signature: &str,
    body: &[u8],
) -> Vec<u8> {
    let mut fields = Vec::with_capacity(128);
    write_header_field_str(&mut fields, 1, "o", path);
    if !interface.is_empty() {
        write_header_field_str(&mut fields, 2, "s", interface);
    }
    write_header_field_str(&mut fields, 3, "s", member);
    if !destination.is_empty() {
        write_header_field_str(&mut fields, 6, "s", destination);
    }
    if !signature.is_empty() {
        write_header_field_sig(&mut fields, 8, signature);
    }

    let mut msg = Vec::with_capacity(16 + fields.len() + 8 + body.len());
    msg.push(b'l'); // little-endian
    msg.push(MSG_METHOD_CALL);
    msg.push(0u8); // flags
    msg.push(1u8); // protocol version
    msg.extend_from_slice(&(body.len() as u32).to_le_bytes());
    msg.extend_from_slice(&serial.to_le_bytes());
    msg.extend_from_slice(&(fields.len() as u32).to_le_bytes());
    msg.extend_from_slice(&fields);
    pad_to(&mut msg, 8);
    msg.extend_from_slice(body);
    msg
}

pub fn build_method_return(
    serial: u32,
    reply_serial: u32,
    destination: &str,
    signature: &str,
    body: &[u8],
) -> Vec<u8> {
    let mut fields = Vec::with_capacity(64);
    write_header_field_u32(&mut fields, 5, reply_serial);
    if !destination.is_empty() {
        write_header_field_str(&mut fields, 6, "s", destination);
    }
    if !signature.is_empty() {
        write_header_field_sig(&mut fields, 8, signature);
    }

    let mut msg = Vec::with_capacity(16 + fields.len() + 8 + body.len());
    msg.push(b'l');
    msg.push(MSG_METHOD_RETURN);
    msg.push(0u8);
    msg.push(1u8);
    msg.extend_from_slice(&(body.len() as u32).to_le_bytes());
    msg.extend_from_slice(&serial.to_le_bytes());
    msg.extend_from_slice(&(fields.len() as u32).to_le_bytes());
    msg.extend_from_slice(&fields);
    pad_to(&mut msg, 8);
    msg.extend_from_slice(body);
    msg
}

pub fn encode_set_property_str_body(prop: &str, val: &str) -> Vec<u8> {
    let mut b = Vec::new();
    write_dbus_str(&mut b, prop);
    write_dbus_sig(&mut b, "s");
    write_dbus_str(&mut b, val);
    b
}

pub fn encode_set_property_bool_body(prop: &str, val: bool) -> Vec<u8> {
    let mut b = Vec::new();
    write_dbus_str(&mut b, prop);
    write_dbus_sig(&mut b, "b");
    write_dbus_bool(&mut b, val);
    b
}

#[allow(dead_code)]
pub fn encode_set_property_u32_body(prop: &str, val: u32) -> Vec<u8> {
    let mut b = Vec::new();
    write_dbus_str(&mut b, prop);
    write_dbus_sig(&mut b, "u");
    write_dbus_u32(&mut b, val);
    b
}

pub fn encode_register_agent_body(agent_path: &str, capability: &str) -> Vec<u8> {
    let mut b = Vec::new();
    write_dbus_str(&mut b, agent_path);
    write_dbus_str(&mut b, capability);
    b
}

pub fn encode_create_paired_device_body(mac: &str, agent_path: &str, capability: &str) -> Vec<u8> {
    let mut b = Vec::new();
    write_dbus_str(&mut b, mac);
    write_dbus_str(&mut b, agent_path);
    write_dbus_str(&mut b, capability);
    b
}

#[derive(Debug, Default)]
pub struct DbusMessage {
    pub little_endian: bool,
    pub msg_type: u8,
    pub serial: u32,
    pub path: String,
    pub interface: String,
    pub member: String,
    pub error_name: String,
    pub reply_serial: Option<u32>,
    pub sender: String,
    pub signature: String,
    pub body: Vec<u8>,
}

fn read_u32_endian(buf: &[u8], pos: &mut usize, le: bool) -> Option<u32> {
    let rem = *pos % 4;
    if rem != 0 {
        *pos += 4 - rem;
    }
    if *pos + 4 > buf.len() {
        return None;
    }
    let bytes = [buf[*pos], buf[*pos + 1], buf[*pos + 2], buf[*pos + 3]];
    *pos += 4;
    Some(if le {
        u32::from_le_bytes(bytes)
    } else {
        u32::from_be_bytes(bytes)
    })
}

fn read_dbus_str(buf: &[u8], pos: &mut usize, le: bool) -> Option<String> {
    let len = read_u32_endian(buf, pos, le)? as usize;
    if *pos + len + 1 > buf.len() {
        return None;
    }
    let s = String::from_utf8_lossy(&buf[*pos..*pos + len]).to_string();
    *pos += len + 1;
    Some(s)
}

fn read_dbus_sig(buf: &[u8], pos: &mut usize) -> Option<String> {
    if *pos >= buf.len() {
        return None;
    }
    let len = buf[*pos] as usize;
    *pos += 1;
    if *pos + len + 1 > buf.len() {
        return None;
    }
    let s = String::from_utf8_lossy(&buf[*pos..*pos + len]).to_string();
    *pos += len + 1;
    Some(s)
}

pub fn parse_dbus_message(raw_hdr_16: &[u8; 16], fields_buf: &[u8], body: Vec<u8>) -> DbusMessage {
    let le = raw_hdr_16[0] == b'l';
    let msg_type = raw_hdr_16[1];
    let serial = if le {
        u32::from_le_bytes([raw_hdr_16[8], raw_hdr_16[9], raw_hdr_16[10], raw_hdr_16[11]])
    } else {
        u32::from_be_bytes([raw_hdr_16[8], raw_hdr_16[9], raw_hdr_16[10], raw_hdr_16[11]])
    };

    let mut msg = DbusMessage {
        little_endian: le,
        msg_type,
        serial,
        body,
        ..Default::default()
    };

    let mut pos = 0usize;
    while pos < fields_buf.len() {
        let rem = pos % 8;
        if rem != 0 {
            pos += 8 - rem;
        }
        if pos >= fields_buf.len() {
            break;
        }
        let code = fields_buf[pos];
        pos += 1;
        let Some(sig) = read_dbus_sig(fields_buf, &mut pos) else {
            break;
        };
        match sig.as_str() {
            "s" | "o" => {
                let Some(val) = read_dbus_str(fields_buf, &mut pos, le) else {
                    break;
                };
                match code {
                    1 => msg.path = val,
                    2 => msg.interface = val,
                    3 => msg.member = val,
                    4 => msg.error_name = val,
                    7 => msg.sender = val,
                    _ => {}
                }
            }
            "g" => {
                let Some(val) = read_dbus_sig(fields_buf, &mut pos) else {
                    break;
                };
                if code == 8 {
                    msg.signature = val;
                }
            }
            "u" => {
                let Some(val) = read_u32_endian(fields_buf, &mut pos, le) else {
                    break;
                };
                if code == 5 {
                    msg.reply_serial = Some(val);
                }
            }
            _ => break,
        }
    }

    msg
}

pub fn decode_body_first_str(msg: &DbusMessage) -> Option<String> {
    let mut pos = 0usize;
    read_dbus_str(&msg.body, &mut pos, msg.little_endian)
}

pub fn decode_body_str_and_u32(msg: &DbusMessage) -> Option<(String, u32)> {
    let mut pos = 0usize;
    let s = read_dbus_str(&msg.body, &mut pos, msg.little_endian)?;
    let n = read_u32_endian(&msg.body, &mut pos, msg.little_endian)?;
    Some((s, n))
}

#[cfg(unix)]
fn read_next_dbus_msg<R: Read>(io: &mut R) -> Result<Option<DbusMessage>, String> {
    let mut hdr = [0u8; 16];
    match io.read(&mut hdr[0..1]) {
        Ok(0) => return Err("D-Bus EOF".to_string()),
        Ok(_) => {}
        Err(e)
            if matches!(
                e.kind(),
                ErrorKind::WouldBlock | ErrorKind::TimedOut | ErrorKind::Interrupted
            ) =>
        {
            return Ok(None);
        }
        Err(e) => return Err(format!("read hdr0: {}", e)),
    }
    // Once first byte arrived, read rest of message synchronously
    io.read_exact(&mut hdr[1..16])
        .map_err(|e| format!("read hdr1..16: {}", e))?;

    let le = hdr[0] == b'l';
    let body_len = if le {
        u32::from_le_bytes([hdr[4], hdr[5], hdr[6], hdr[7]]) as usize
    } else {
        u32::from_be_bytes([hdr[4], hdr[5], hdr[6], hdr[7]]) as usize
    };
    let fields_len = if le {
        u32::from_le_bytes([hdr[12], hdr[13], hdr[14], hdr[15]]) as usize
    } else {
        u32::from_be_bytes([hdr[12], hdr[13], hdr[14], hdr[15]]) as usize
    };
    if fields_len > 65536 || body_len > 1_048_576 {
        return Err("D-Bus frame exceeds safety limit".to_string());
    }

    let padded_fields_len = (fields_len + 7) & !7;
    let mut fields_buf = vec![0u8; padded_fields_len];
    if padded_fields_len > 0 {
        io.read_exact(&mut fields_buf)
            .map_err(|e| format!("read fields: {}", e))?;
    }
    let mut body = vec![0u8; body_len];
    if body_len > 0 {
        io.read_exact(&mut body)
            .map_err(|e| format!("read body: {}", e))?;
    }

    Ok(Some(parse_dbus_message(&hdr, &fields_buf[..fields_len], body)))
}

#[cfg(unix)]
fn sasl_handshake<IO: Read + Write>(io: &mut IO) -> Result<(), String> {
    io.write_all(b"\0AUTH EXTERNAL 30\r\n")
        .map_err(|e| format!("sasl write: {}", e))?;
    io.flush().map_err(|e| format!("sasl flush: {}", e))?;

    let mut line = Vec::with_capacity(64);
    let mut b = [0u8; 1];
    while line.len() < 256 {
        io.read_exact(&mut b)
            .map_err(|e| format!("sasl read: {}", e))?;
        line.push(b[0]);
        if line.ends_with(b"\r\n") {
            break;
        }
    }
    let resp = String::from_utf8_lossy(&line);
    if !resp.starts_with("OK ") {
        return Err(format!("SASL rejected: {}", resp.trim()));
    }
    io.write_all(b"BEGIN\r\n")
        .map_err(|e| format!("sasl begin: {}", e))?;
    io.flush().map_err(|e| format!("sasl begin flush: {}", e))?;
    Ok(())
}

#[cfg(unix)]
fn wait_for_reply<IO: Read + Write>(
    io: &mut IO,
    target_serial: u32,
    timeout: Duration,
) -> Result<DbusMessage, String> {
    let deadline = Instant::now() + timeout;
    while Instant::now() < deadline {
        if let Some(msg) = read_next_dbus_msg(io)? {
            if msg.reply_serial == Some(target_serial) {
                return Ok(msg);
            }
        }
    }
    Err("D-Bus reply timeout".to_string())
}

#[cfg(unix)]
fn send_trust_device<IO: Write>(io: &mut IO, next_serial: &mut u32, device_path: &str) {
    if !device_path.starts_with('/') {
        return;
    }
    let s = *next_serial;
    *next_serial += 1;
    let body = encode_set_property_bool_body("Trusted", true);
    let call = build_method_call(
        s,
        "org.bluez",
        device_path,
        "org.bluez.Device",
        "SetProperty",
        "sv",
        &body,
    );
    let _ = io.write_all(&call);
    let _ = io.flush();
}

#[cfg(unix)]
fn run_agent_session(
    ws_hub: &WsHub,
    cmd_rx: &mpsc::Receiver<AgentCmd>,
    sanitize: fn(&str) -> String,
) -> Result<(), String> {
    use std::os::unix::net::UnixStream;

    let mut sock = UnixStream::connect(SYSTEM_BUS_PATH)
        .map_err(|e| format!("connect {}: {}", SYSTEM_BUS_PATH, e))?;
    let _ = sock.set_read_timeout(Some(Duration::from_secs(3)));
    let _ = sock.set_write_timeout(Some(Duration::from_secs(3)));

    sasl_handshake(&mut sock)?;

    let mut serial: u32 = 1;

    // 1. org.freedesktop.DBus.Hello
    let hello_serial = serial;
    serial += 1;
    let hello = build_method_call(
        hello_serial,
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "Hello",
        "",
        &[],
    );
    sock.write_all(&hello).map_err(|e| e.to_string())?;
    sock.flush().map_err(|e| e.to_string())?;
    let _ = wait_for_reply(&mut sock, hello_serial, Duration::from_secs(3))?;

    // 2. org.bluez.Manager.DefaultAdapter -> e.g. "/org/bluez/1234/hci0"
    let da_serial = serial;
    serial += 1;
    let da = build_method_call(
        da_serial,
        "org.bluez",
        "/",
        "org.bluez.Manager",
        "DefaultAdapter",
        "",
        &[],
    );
    sock.write_all(&da).map_err(|e| e.to_string())?;
    sock.flush().map_err(|e| e.to_string())?;
    let da_reply = wait_for_reply(&mut sock, da_serial, Duration::from_secs(3))?;
    if da_reply.msg_type == MSG_ERROR {
        return Err(format!("DefaultAdapter failed: {}", da_reply.error_name));
    }
    let adapter_path = decode_body_first_str(&da_reply)
        .filter(|p| p.starts_with('/'))
        .ok_or_else(|| "Empty DefaultAdapter path".to_string())?;

    // 3. Configure adapter properties via BlueZ 4.101 D-Bus (Alias, Pairable, Discoverable, timeouts=0)
    let props: [(&str, Vec<u8>); 5] = [
        ("Alias", encode_set_property_str_body("Alias", ADAPTER_ALIAS)),
        ("Pairable", encode_set_property_bool_body("Pairable", true)),
        (
            "Discoverable",
            encode_set_property_bool_body("Discoverable", true),
        ),
        (
            "DiscoverableTimeout",
            encode_set_property_u32_body("DiscoverableTimeout", 0),
        ),
        (
            "PairableTimeout",
            encode_set_property_u32_body("PairableTimeout", 0),
        ),
    ];
    for (_name, body) in props {
        let s = serial;
        serial += 1;
        let call = build_method_call(
            s,
            "org.bluez",
            &adapter_path,
            "org.bluez.Adapter",
            "SetProperty",
            "sv",
            &body,
        );
        let _ = sock.write_all(&call);
    }
    let _ = sock.flush();

    // 4. Register BlueZ 4.101 Pairing Agent on /vibewand/agent
    let reg_serial = serial;
    serial += 1;
    let reg_body = encode_register_agent_body(AGENT_PATH, AGENT_CAPABILITY);
    let reg = build_method_call(
        reg_serial,
        "org.bluez",
        &adapter_path,
        "org.bluez.Adapter",
        "RegisterAgent",
        "os",
        &reg_body,
    );
    sock.write_all(&reg).map_err(|e| e.to_string())?;
    sock.flush().map_err(|e| e.to_string())?;
    let reg_reply = wait_for_reply(&mut sock, reg_serial, Duration::from_secs(3))?;
    if reg_reply.msg_type == MSG_ERROR && !reg_reply.error_name.contains("AlreadyExists") {
        return Err(format!("RegisterAgent error: {}", reg_reply.error_name));
    }

    eprintln!(
        "[bt-agent] Registered BlueZ 4.101 agent {} ({}) on {}",
        AGENT_PATH, AGENT_CAPABILITY, adapter_path
    );

    // 5. Continuous event loop: answer incoming BlueZ Agent calls & process HUD pair requests
    let _ = sock.set_read_timeout(Some(Duration::from_millis(120)));
    let mut pending_pair: Option<(u32, String, String)> = None; // (serial, mac, name)
    let mut pending_find: Option<(u32, String)> = None; // (serial, name)

    loop {
        // Check for HUD-initiated pairing requests
        if pending_pair.is_none() {
            if let Ok(AgentCmd::PairDevice { mac, name }) = cmd_rx.try_recv() {
                let clean_mac = mac.trim().to_ascii_uppercase();
                let clean_name = sanitize(if name.trim().is_empty() {
                    &clean_mac
                } else {
                    &name
                });
                broadcast_bt_status(
                    ws_hub,
                    true,
                    true,
                    &format!("正在配对 {}...", clean_name),
                );
                let s = serial;
                serial += 1;
                // BlueZ 4.101 requires a distinct temporary path from the already-registered default agent
                let body =
                    encode_create_paired_device_body(&clean_mac, PAIR_AGENT_PATH, AGENT_CAPABILITY);
                let call = build_method_call(
                    s,
                    "org.bluez",
                    &adapter_path,
                    "org.bluez.Adapter",
                    "CreatePairedDevice",
                    "sos",
                    &body,
                );
                if sock.write_all(&call).is_ok() && sock.flush().is_ok() {
                    pending_pair = Some((s, clean_mac, clean_name));
                } else {
                    broadcast_bt_status(ws_hub, false, false, "蓝牙代理发送失败");
                    return Err("D-Bus write error on CreatePairedDevice".to_string());
                }
            }
        }

        match read_next_dbus_msg(&mut sock)? {
            None => {}
            Some(msg) => {
                // Handle reply to CreatePairedDevice
                if let Some((ps, ref mac, ref name)) = pending_pair {
                    if msg.reply_serial == Some(ps) {
                        let mac_c = mac.clone();
                        let name_c = name.clone();
                        pending_pair = None;
                        if msg.msg_type == MSG_METHOD_RETURN {
                            if let Some(dev_path) = decode_body_first_str(&msg) {
                                send_trust_device(&mut sock, &mut serial, &dev_path);
                            }
                            if std::fs::metadata("/userdata/vibewand").is_ok() {
                                let _ = std::fs::write(
                                    "/userdata/vibewand/bt_peer_mac",
                                    format!("{}\n", mac_c),
                                );
                            }
                            eprintln!("[bt-agent] CreatePairedDevice succeeded for {}", mac_c);
                            broadcast_bt_status(
                                ws_hub,
                                false,
                                true,
                                "配对成功，请在电脑插件点连接",
                            );
                        } else if msg.error_name.contains("AlreadyExists") {
                            // Already paired: look up device path and mark Trusted=true
                            let fs = serial;
                            serial += 1;
                            let mut fb = Vec::new();
                            write_dbus_str(&mut fb, &mac_c);
                            let fcall = build_method_call(
                                fs,
                                "org.bluez",
                                &adapter_path,
                                "org.bluez.Adapter",
                                "FindDevice",
                                "s",
                                &fb,
                            );
                            let _ = sock.write_all(&fcall);
                            let _ = sock.flush();
                            pending_find = Some((fs, name_c));
                        } else {
                            let reason = msg
                                .error_name
                                .rsplit('.')
                                .next()
                                .unwrap_or(&msg.error_name);
                            eprintln!(
                                "[bt-agent] CreatePairedDevice failed for {}: {}",
                                mac_c, msg.error_name
                            );
                            broadcast_bt_status(
                                ws_hub,
                                false,
                                false,
                                &format!("配对失败: {}", sanitize(reason)),
                            );
                        }
                        continue;
                    }
                }

                // Handle reply to FindDevice (mark Trusted=true)
                if let Some((fs, ref _name)) = pending_find {
                    if msg.reply_serial == Some(fs) {
                        pending_find = None;
                        if msg.msg_type == MSG_METHOD_RETURN {
                            if let Some(dev_path) = decode_body_first_str(&msg) {
                                send_trust_device(&mut sock, &mut serial, &dev_path);
                            }
                        }
                        broadcast_bt_status(
                            ws_hub,
                            false,
                            true,
                            "已配对并信任，请在电脑插件点连接",
                        );
                        continue;
                    }
                }

                // Handle incoming org.bluez.Agent method calls on either default or pair agent path
                if msg.msg_type == MSG_METHOD_CALL
                    && (msg.interface == "org.bluez.Agent"
                        || msg.path == AGENT_PATH
                        || msg.path == PAIR_AGENT_PATH)
                {
                    let reply_s = serial;
                    serial += 1;
                    match msg.member.as_str() {
                        "RequestConfirmation" => {
                            if let Some((dev_path, passkey)) = decode_body_str_and_u32(&msg) {
                                eprintln!(
                                    "[bt-agent] RequestConfirmation dev={} pin={:06} -> ALLOW",
                                    dev_path, passkey
                                );
                                broadcast_bt_status(
                                    ws_hub,
                                    false,
                                    true,
                                    &format!("蓝牙配对确认: {:06}", passkey),
                                );
                                let ret =
                                    build_method_return(reply_s, msg.serial, &msg.sender, "", &[]);
                                let _ = sock.write_all(&ret);
                                send_trust_device(&mut sock, &mut serial, &dev_path);
                                let _ = sock.flush();
                            } else {
                                let ret =
                                    build_method_return(reply_s, msg.serial, &msg.sender, "", &[]);
                                let _ = sock.write_all(&ret);
                                let _ = sock.flush();
                            }
                        }
                        "Authorize" => {
                            let dev_path = decode_body_first_str(&msg).unwrap_or_default();
                            eprintln!("[bt-agent] Authorize dev={} -> ALLOW", dev_path);
                            let ret =
                                build_method_return(reply_s, msg.serial, &msg.sender, "", &[]);
                            let _ = sock.write_all(&ret);
                            send_trust_device(&mut sock, &mut serial, &dev_path);
                            let _ = sock.flush();
                        }
                        "RequestPinCode" => {
                            let dev_path = decode_body_first_str(&msg).unwrap_or_default();
                            eprintln!("[bt-agent] RequestPinCode dev={} -> 0000", dev_path);
                            let mut body = Vec::new();
                            write_dbus_str(&mut body, "0000");
                            let ret =
                                build_method_return(reply_s, msg.serial, &msg.sender, "s", &body);
                            let _ = sock.write_all(&ret);
                            send_trust_device(&mut sock, &mut serial, &dev_path);
                            let _ = sock.flush();
                        }
                        "RequestPasskey" => {
                            let dev_path = decode_body_first_str(&msg).unwrap_or_default();
                            eprintln!("[bt-agent] RequestPasskey dev={} -> 0", dev_path);
                            let mut body = Vec::new();
                            write_dbus_u32(&mut body, 0);
                            let ret =
                                build_method_return(reply_s, msg.serial, &msg.sender, "u", &body);
                            let _ = sock.write_all(&ret);
                            send_trust_device(&mut sock, &mut serial, &dev_path);
                            let _ = sock.flush();
                        }
                        "ConfirmModeChange" | "DisplayPasskey" | "Release" | "Cancel" => {
                            let ret =
                                build_method_return(reply_s, msg.serial, &msg.sender, "", &[]);
                            let _ = sock.write_all(&ret);
                            let _ = sock.flush();
                        }
                        other => {
                            eprintln!("[bt-agent] Unknown agent call {} -> empty OK", other);
                            let ret =
                                build_method_return(reply_s, msg.serial, &msg.sender, "", &[]);
                            let _ = sock.write_all(&ret);
                            let _ = sock.flush();
                        }
                    }
                }
            }
        }
    }
}

/// Start background BlueZ 4.101 D-Bus Pairing Agent thread with automatic reconnect.
pub fn start_bt_agent(ws_hub: WsHub, sanitize: fn(&str) -> String) -> BtAgentHandle {
    let (tx, rx) = mpsc::channel::<AgentCmd>();
    #[cfg(unix)]
    {
        thread::spawn(move || loop {
            match run_agent_session(&ws_hub, &rx, sanitize) {
                Ok(()) => {}
                Err(err) => {
                    eprintln!("[bt-agent] Session ended ({}), retrying in 3s...", err);
                    // Drain any queued pair request so user gets immediate feedback if D-Bus/bluetoothd isn't ready
                    while let Ok(AgentCmd::PairDevice { .. }) = rx.try_recv() {
                        broadcast_bt_status(&ws_hub, false, false, "蓝牙服务初始化中，请稍后重试");
                    }
                    thread::sleep(Duration::from_secs(3));
                }
            }
        });
    }
    #[cfg(not(unix))]
    {
        let _ = (ws_hub, sanitize, rx);
    }
    BtAgentHandle { tx }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_dbus_method_call_and_parse_roundtrip() {
        let body = encode_register_agent_body(AGENT_PATH, AGENT_CAPABILITY);
        let raw = build_method_call(
            7,
            "org.bluez",
            "/org/bluez/42/hci0",
            "org.bluez.Adapter",
            "RegisterAgent",
            "os",
            &body,
        );
        assert_eq!(raw[0], b'l');
        assert_eq!(raw[1], MSG_METHOD_CALL);

        let mut hdr = [0u8; 16];
        hdr.copy_from_slice(&raw[..16]);
        let body_len = u32::from_le_bytes([hdr[4], hdr[5], hdr[6], hdr[7]]) as usize;
        let fields_len = u32::from_le_bytes([hdr[12], hdr[13], hdr[14], hdr[15]]) as usize;
        let padded = (fields_len + 7) & !7;
        assert_eq!(16 + padded + body_len, raw.len());

        let parsed = parse_dbus_message(
            &hdr,
            &raw[16..16 + fields_len],
            raw[16 + padded..].to_vec(),
        );
        assert_eq!(parsed.serial, 7);
        assert_eq!(parsed.path, "/org/bluez/42/hci0");
        assert_eq!(parsed.interface, "org.bluez.Adapter");
        assert_eq!(parsed.member, "RegisterAgent");
        assert_eq!(parsed.signature, "os");
        assert_eq!(decode_body_first_str(&parsed), Some(AGENT_PATH.to_string()));
    }

    #[test]
    fn test_dbus_request_confirmation_and_return_codec() {
        let mut req_body = Vec::new();
        write_dbus_str(&mut req_body, "/org/bluez/42/hci0/dev_AA_BB_CC_DD_EE_FF");
        write_dbus_u32(&mut req_body, 482910);

        let raw_call = build_method_call(
            99,
            ":1.5",
            AGENT_PATH,
            "org.bluez.Agent",
            "RequestConfirmation",
            "ou",
            &req_body,
        );
        let mut hdr = [0u8; 16];
        hdr.copy_from_slice(&raw_call[..16]);
        let fields_len = u32::from_le_bytes([hdr[12], hdr[13], hdr[14], hdr[15]]) as usize;
        let padded = (fields_len + 7) & !7;

        let parsed = parse_dbus_message(
            &hdr,
            &raw_call[16..16 + fields_len],
            raw_call[16 + padded..].to_vec(),
        );
        assert_eq!(parsed.member, "RequestConfirmation");
        assert_eq!(
            decode_body_str_and_u32(&parsed),
            Some(("/org/bluez/42/hci0/dev_AA_BB_CC_DD_EE_FF".to_string(), 482910))
        );

        // Verify METHOD_RETURN framing with reply_serial = 99
        let ret = build_method_return(100, parsed.serial, ":1.2", "", &[]);
        let mut rhdr = [0u8; 16];
        rhdr.copy_from_slice(&ret[..16]);
        let rfl = u32::from_le_bytes([rhdr[12], rhdr[13], rhdr[14], rhdr[15]]) as usize;
        let rparsed = parse_dbus_message(&rhdr, &ret[16..16 + rfl], Vec::new());
        assert_eq!(rparsed.msg_type, MSG_METHOD_RETURN);
        assert_eq!(rparsed.reply_serial, Some(99));
    }

    #[test]
    fn test_dbus_set_property_and_create_paired_device_bodies() {
        let b_str = encode_set_property_str_body("Alias", ADAPTER_ALIAS);
        assert!(b_str.len() > ADAPTER_ALIAS.len() + 8);
        let b_bool = encode_set_property_bool_body("Trusted", true);
        assert_eq!(b_bool[b_bool.len() - 4..], 1u32.to_le_bytes());
        let b_pair =
            encode_create_paired_device_body("AA:BB:CC:DD:EE:FF", AGENT_PATH, AGENT_CAPABILITY);
        assert!(b_pair.windows(17).any(|w| w == b"AA:BB:CC:DD:EE:FF"));
    }
}
