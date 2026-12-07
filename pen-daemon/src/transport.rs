//! Tri-mode NDJSON communication bridge (Wi-Fi TCP + UDP Discovery + USB adb-reverse + BT RFCOMM).
//! Strictly implements the shared line-delimited JSON protocol with `host-bridge`.

use std::fs;
use std::io::{BufRead, BufReader, Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpStream, UdpSocket};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::Duration;

use crate::json::{JsonBuilder, JsonValue};

pub const TCP_PORT: u16 = 8766;
pub const UDP_DISCOVER_PORT: u16 = 8767;
pub const LOCAL_MOUSE_RELAY_ADDR: &str = "127.0.0.1:18768";
pub const DISCOVERED_HOST_IP_FILE: &str = "/tmp/vibewand_host.ip";
pub const CONFIG_PATH: &str = "/userdata/vibewand/config.json";
pub const DEFAULT_FALLBACK_IP: &str = "192.168.137.1";
pub const HOTSPOT_GATEWAY_IP: &str = "192.168.137.1";

#[derive(Clone, Debug)]
pub enum TransportEvent {
    Connected {
        session_id: u64,
        transport: String, // "usb" | "wifi" | "bt"
        peer: String,
    },
    Disconnected {
        session_id: u64,
    },
    HostMessage {
        line: String,
    },
}

struct ActiveWriter {
    session_id: u64,
    transport: String,
    peer: String,
    writer: Box<dyn Write + Send>,
}

#[derive(Clone)]
pub struct HostBridge {
    active: Arc<Mutex<Option<ActiveWriter>>>,
    next_id: Arc<AtomicU64>,
    has_active: Arc<AtomicBool>,
}

impl HostBridge {
    pub fn new() -> Self {
        ensure_default_config();
        Self {
            active: Arc::new(Mutex::new(None)),
            next_id: Arc::new(AtomicU64::new(1)),
            has_active: Arc::new(AtomicBool::new(false)),
        }
    }

    pub fn is_connected(&self) -> bool {
        self.has_active.load(Ordering::Relaxed)
    }

    /// Send a single NDJSON object line to the connected host (if any).
    pub fn send_json_line(&self, json_no_newline: &str) -> bool {
        let mut line = String::with_capacity(json_no_newline.len() + 1);
        line.push_str(json_no_newline);
        line.push('\n');

        let mut guard = match self.active.lock() {
            Ok(g) => g,
            Err(_) => return false,
        };
        if let Some(active) = guard.as_mut() {
            if active.writer.write_all(line.as_bytes()).is_ok() && active.writer.flush().is_ok() {
                return true;
            }
            eprintln!(
                "[transport] Write failed on {} ({}), dropping session #{}",
                active.transport, active.peer, active.session_id
            );
            *guard = None;
            self.has_active.store(false, Ordering::Relaxed);
        }
        false
    }

    pub fn start(&self, ev_tx: Sender<TransportEvent>) {
        // 1. Start TCP (USB + Wi-Fi Discovery + Hotspot + Config IPs) connector loop
        let bridge_tcp = self.clone();
        let tx_tcp = ev_tx.clone();
        thread::spawn(move || tcp_connector_loop(bridge_tcp, tx_tcp));

        // 2. Start local UDP mouse packet relay (127.0.0.1:18768 -> USB/BT NDJSON)
        let bridge_mouse = self.clone();
        thread::spawn(move || local_mouse_relay_loop(bridge_mouse));

        // 3. Start Bluetooth RFCOMM Channel 1 server loop (Linux aarch64)
        #[cfg(target_os = "linux")]
        {
            let bridge_bt = self.clone();
            let tx_bt = ev_tx;
            thread::spawn(move || bt_rfcomm_server_loop(bridge_bt, tx_bt));
        }
    }

    pub fn active_transport_kind(&self) -> Option<String> {
        self.active
            .lock()
            .ok()
            .and_then(|g| g.as_ref().map(|a| a.transport.clone()))
    }

    fn attach_session(
        &self,
        transport: &str,
        peer: &str,
        reader: Box<dyn Read + Send>,
        writer: Box<dyn Write + Send>,
        ev_tx: &Sender<TransportEvent>,
    ) -> u64 {
        if transport == "wifi" {
            if let Some((ip_part, _)) = peer.rsplit_once(':') {
                let _ = fs::write(DISCOVERED_HOST_IP_FILE, format!("{}\n", ip_part));
            }
        }
        let sid = self.next_id.fetch_add(1, Ordering::SeqCst);
        if let Ok(mut guard) = self.active.lock() {
            *guard = Some(ActiveWriter {
                session_id: sid,
                transport: transport.to_string(),
                peer: peer.to_string(),
                writer,
            });
            self.has_active.store(true, Ordering::Relaxed);
        }

        let _ = ev_tx.send(TransportEvent::Connected {
            session_id: sid,
            transport: transport.to_string(),
            peer: peer.to_string(),
        });

        let bridge = self.clone();
        let tx = ev_tx.clone();
        let transport_owned = transport.to_string();
        let peer_owned = peer.to_string();

        thread::spawn(move || {
            let mut buf_reader = BufReader::new(reader);
            let mut line = String::new();
            loop {
                line.clear();
                match buf_reader.read_line(&mut line) {
                    Ok(0) => break, // EOF
                    Ok(_) => {
                        let trimmed = line.trim();
                        if !trimmed.is_empty() {
                            let _ = tx.send(TransportEvent::HostMessage {
                                line: trimmed.to_string(),
                            });
                        }
                    }
                    Err(_) => break,
                }
            }
            eprintln!(
                "[transport] Session #{} ({} {}) closed",
                sid, transport_owned, peer_owned
            );
            if let Ok(mut guard) = bridge.active.lock() {
                if guard.as_ref().map(|a| a.session_id) == Some(sid) {
                    *guard = None;
                    bridge.has_active.store(false, Ordering::Relaxed);
                }
            }
            let _ = tx.send(TransportEvent::Disconnected { session_id: sid });
        });

        sid
    }
}

fn ensure_default_config() {
    if fs::metadata("/userdata/vibewand").is_ok() && fs::metadata(CONFIG_PATH).is_err() {
        let default_cfg = format!(
            "{{\n  \"host_ips\": [\"{}\"],\n  \"port\": {}\n}}\n",
            DEFAULT_FALLBACK_IP, TCP_PORT
        );
        let _ = fs::write(CONFIG_PATH, default_cfg);
    }
}

/// Relays local `penmoused` UDP packets (`127.0.0.1:18768`) over USB adb-reverse or Bluetooth RFCOMM
/// when direct LAN Wi-Fi UDP is not the active transport.
fn local_mouse_relay_loop(bridge: HostBridge) {
    let Ok(sock) = UdpSocket::bind(LOCAL_MOUSE_RELAY_ADDR) else {
        eprintln!("[mouse-relay] Could not bind {}", LOCAL_MOUSE_RELAY_ADDR);
        return;
    };
    let mut buf = [0u8; 512];
    while let Ok((n, _)) = sock.recv_from(&mut buf) {
        if let Some(kind) = bridge.active_transport_kind() {
            if kind == "usb" || kind == "bt" {
                if let Ok(s) = std::str::from_utf8(&buf[..n]) {
                    let trimmed = s.trim();
                    if !trimmed.is_empty() {
                        bridge.send_json_line(trimmed);
                    }
                }
            }
        }
    }
}

fn load_config_targets() -> Vec<SocketAddr> {
    let mut out = Vec::new();
    let mut port = TCP_PORT;

    if let Ok(raw) = fs::read_to_string(CONFIG_PATH) {
        if let Ok(val) = JsonValue::parse(&raw) {
            if let Some(p) = val.get_i64("port") {
                if (1..=65535).contains(&p) {
                    port = p as u16;
                }
            }
            if let Some(ip_str) = val.get_str("host_ip") {
                if let Ok(ip) = ip_str.parse::<IpAddr>() {
                    out.push(SocketAddr::new(ip, port));
                }
            }
            if let Some(arr) = val.get_array("host_ips") {
                for item in arr {
                    if let JsonValue::Str(s) = item {
                        if let Ok(ip) = s.parse::<IpAddr>() {
                            let sa = SocketAddr::new(ip, port);
                            if !out.contains(&sa) {
                                out.push(sa);
                            }
                        }
                    }
                }
            }
        }
    }

    if let Ok(default_ip) = DEFAULT_FALLBACK_IP.parse::<IpAddr>() {
        let fallback = SocketAddr::new(default_ip, port);
        if !out.contains(&fallback) {
            out.push(fallback);
        }
    }
    out
}

fn try_tcp_connect(addr: SocketAddr, timeout: Duration) -> Option<TcpStream> {
    let stream = TcpStream::connect_timeout(&addr, timeout).ok()?;
    let _ = stream.set_nodelay(true);
    let _ = stream.set_write_timeout(Some(Duration::from_secs(3)));
    let _ = stream.set_read_timeout(None);
    Some(stream)
}

fn udp_discover_host() -> Option<SocketAddr> {
    let sock = UdpSocket::bind("0.0.0.0:0").ok()?;
    let _ = sock.set_broadcast(true);
    let _ = sock.set_read_timeout(Some(Duration::from_millis(450)));

    let mut b = JsonBuilder::new();
    b.str("magic", "VIBEWAND_DISCOVER");
    let probe = b.finish();

    let mut broadcast_targets = vec![
        SocketAddr::new(IpAddr::V4(Ipv4Addr::new(255, 255, 255, 255)), UDP_DISCOVER_PORT),
        SocketAddr::new(IpAddr::V4(Ipv4Addr::new(192, 168, 137, 255)), UDP_DISCOVER_PORT),
        SocketAddr::new(IpAddr::V4(Ipv4Addr::new(192, 168, 31, 255)), UDP_DISCOVER_PORT),
    ];

    // Also compute local subnet .255 broadcast (pure kernel route lookup, sends 0 packets)
    if let Ok(probe_sock) = UdpSocket::bind("0.0.0.0:0") {
        if probe_sock.connect("192.168.1.1:80").is_ok() {
            if let Ok(SocketAddr::V4(local_v4)) = probe_sock.local_addr() {
                let oct = local_v4.ip().octets();
                if oct[0] != 127 && oct[0] != 0 {
                    let sub_bcast = SocketAddr::new(
                        IpAddr::V4(Ipv4Addr::new(oct[0], oct[1], oct[2], 255)),
                        UDP_DISCOVER_PORT,
                    );
                    if !broadcast_targets.contains(&sub_bcast) {
                        broadcast_targets.push(sub_bcast);
                    }
                }
            }
        }
    }

    for target in &broadcast_targets {
        let _ = sock.send_to(probe.as_bytes(), target);
    }

    let mut buf = [0u8; 512];
    if let Ok((n, src)) = sock.recv_from(&mut buf) {
        if let Ok(txt) = std::str::from_utf8(&buf[..n]) {
            if let Ok(val) = JsonValue::parse(txt.trim()) {
                if val.get_str("magic") == Some("VIBEWAND_HOST") {
                    let port = val
                        .get_i64("port")
                        .filter(|&p| (1..=65535).contains(&p))
                        .map(|p| p as u16)
                        .unwrap_or(TCP_PORT);
                    let ip = val
                        .get_str("ip")
                        .and_then(|s| s.parse::<IpAddr>().ok())
                        .unwrap_or_else(|| src.ip());
                    return Some(SocketAddr::new(ip, port));
                }
            }
        }
    }
    None
}

fn tcp_connector_loop(bridge: HostBridge, ev_tx: Sender<TransportEvent>) {
    let usb_addr = SocketAddr::new(IpAddr::V4(Ipv4Addr::new(127, 0, 0, 1)), TCP_PORT);
    let hotspot_addr = SocketAddr::new(
        HOTSPOT_GATEWAY_IP
            .parse::<IpAddr>()
            .unwrap_or(IpAddr::V4(Ipv4Addr::new(192, 168, 137, 1))),
        TCP_PORT,
    );

    loop {
        if bridge.is_connected() {
            thread::sleep(Duration::from_millis(600));
            continue;
        }

        // Priority 1: USB adb reverse (127.0.0.1:8766)
        if let Some(stream) = try_tcp_connect(usb_addr, Duration::from_millis(300)) {
            if let Ok(writer) = stream.try_clone() {
                eprintln!("[transport] Connected over USB ({})", usb_addr);
                bridge.attach_session(
                    "usb",
                    &usb_addr.to_string(),
                    Box::new(stream),
                    Box::new(writer),
                    &ev_tx,
                );
                continue;
            }
        }

        if bridge.is_connected() {
            continue;
        }

        // Priority 2: UDP LAN Broadcast Discovery (:8767 -> :8766)
        if let Some(discovered) = udp_discover_host() {
            if let Some(stream) = try_tcp_connect(discovered, Duration::from_millis(750)) {
                if let Ok(writer) = stream.try_clone() {
                    let kind = if discovered.ip().is_loopback() {
                        "usb"
                    } else {
                        "wifi"
                    };
                    eprintln!("[transport] Discovered & connected over {} ({})", kind, discovered);
                    bridge.attach_session(
                        kind,
                        &discovered.to_string(),
                        Box::new(stream),
                        Box::new(writer),
                        &ev_tx,
                    );
                    continue;
                }
            }
        }

        if bridge.is_connected() {
            continue;
        }

        // Priority 3: Windows Mobile Hotspot Gateway (192.168.137.1:8766)
        if let Some(stream) = try_tcp_connect(hotspot_addr, Duration::from_millis(450)) {
            if let Ok(writer) = stream.try_clone() {
                eprintln!("[transport] Connected over Hotspot Wi-Fi ({})", hotspot_addr);
                bridge.attach_session(
                    "wifi",
                    &hotspot_addr.to_string(),
                    Box::new(stream),
                    Box::new(writer),
                    &ev_tx,
                );
                continue;
            }
        }

        // Priority 4: Configured Host IPs in /userdata/vibewand/config.json (default 192.168.137.1 / auto-discovered via UDP :8767)
        for cfg_addr in load_config_targets() {
            if bridge.is_connected() {
                break;
            }
            if let Some(stream) = try_tcp_connect(cfg_addr, Duration::from_millis(550)) {
                if let Ok(writer) = stream.try_clone() {
                    eprintln!("[transport] Connected over Configured Wi-Fi ({})", cfg_addr);
                    bridge.attach_session(
                        "wifi",
                        &cfg_addr.to_string(),
                        Box::new(stream),
                        Box::new(writer),
                        &ev_tx,
                    );
                    break;
                }
            }
        }

        if !bridge.is_connected() {
            thread::sleep(Duration::from_millis(1200));
        }
    }
}

// ============================================================================
// Classic Bluetooth RFCOMM SPP Channel 1 Server (AF_BLUETOOTH=31, BTPROTO_RFCOMM=3)
// ============================================================================

#[cfg(target_os = "linux")]
#[repr(C)]
struct SockAddrRc {
    rc_family: u16,
    rc_bdaddr: [u8; 6],
    rc_channel: u8,
}

#[cfg(target_os = "linux")]
extern "C" {
    fn socket(domain: i32, ty: i32, protocol: i32) -> i32;
    fn setsockopt(fd: i32, level: i32, optname: i32, optval: *const u8, optlen: u32) -> i32;
    fn bind(fd: i32, addr: *const SockAddrRc, addrlen: u32) -> i32;
    fn listen(fd: i32, backlog: i32) -> i32;
    fn accept(fd: i32, addr: *mut SockAddrRc, addrlen: *mut u32) -> i32;
    fn close(fd: i32) -> i32;
}

#[cfg(target_os = "linux")]
fn bt_rfcomm_server_loop(bridge: HostBridge, ev_tx: Sender<TransportEvent>) {
    use std::os::unix::io::FromRawFd;

    const AF_BLUETOOTH: i32 = 31;
    const SOCK_STREAM: i32 = 1;
    const BTPROTO_RFCOMM: i32 = 3;
    const SOL_SOCKET: i32 = 1;
    const SO_REUSEADDR: i32 = 2;

    loop {
        let fd = unsafe { socket(AF_BLUETOOTH, SOCK_STREAM, BTPROTO_RFCOMM) };
        if fd < 0 {
            // Bluetooth subsystem / hci0 may still be initializing; retry quietly
            thread::sleep(Duration::from_secs(4));
            continue;
        }

        let reuse: i32 = 1;
        unsafe {
            let _ = setsockopt(
                fd,
                SOL_SOCKET,
                SO_REUSEADDR,
                &reuse as *const i32 as *const u8,
                std::mem::size_of::<i32>() as u32,
            );
        }

        let local_addr = SockAddrRc {
            rc_family: AF_BLUETOOTH as u16,
            rc_bdaddr: [0u8; 6], // BDADDR_ANY
            rc_channel: 1,       // RFCOMM Channel 1
        };

        let bind_rc = unsafe {
            bind(
                fd,
                &local_addr as *const SockAddrRc,
                std::mem::size_of::<SockAddrRc>() as u32,
            )
        };
        if bind_rc < 0 {
            unsafe {
                let _ = close(fd);
            }
            thread::sleep(Duration::from_secs(4));
            continue;
        }

        if unsafe { listen(fd, 2) } < 0 {
            unsafe {
                let _ = close(fd);
            }
            thread::sleep(Duration::from_secs(4));
            continue;
        }

        eprintln!("[bt] Listening on Bluetooth RFCOMM SPP Channel 1");

        loop {
            let mut peer_addr = SockAddrRc {
                rc_family: 0,
                rc_bdaddr: [0u8; 6],
                rc_channel: 0,
            };
            let mut addr_len = std::mem::size_of::<SockAddrRc>() as u32;
            let client_fd = unsafe { accept(fd, &mut peer_addr as *mut SockAddrRc, &mut addr_len) };
            if client_fd < 0 {
                thread::sleep(Duration::from_millis(500));
                break;
            }

            // BlueZ stores bdaddr little-endian in rc_bdaddr
            let b = peer_addr.rc_bdaddr;
            let mac_str = format!(
                "{:02X}:{:02X}:{:02X}:{:02X}:{:02X}:{:02X}#ch{}",
                b[5], b[4], b[3], b[2], b[1], b[0], peer_addr.rc_channel
            );
            eprintln!("[bt] Accepted RFCOMM connection from {}", mac_str);

            let reader_file = unsafe { fs::File::from_raw_fd(client_fd) };
            match reader_file.try_clone() {
                Ok(writer_file) => {
                    bridge.attach_session(
                        "bt",
                        &mac_str,
                        Box::new(reader_file),
                        Box::new(writer_file),
                        &ev_tx,
                    );
                }
                Err(e) => {
                    eprintln!("[bt] Failed to dup RFCOMM fd: {}", e);
                }
            }
        }

        unsafe {
            let _ = close(fd);
        }
        thread::sleep(Duration::from_secs(2));
    }
}
