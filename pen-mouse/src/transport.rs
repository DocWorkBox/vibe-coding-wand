//! Ultra-low-latency non-blocking UDP mouse packet dispatcher (`transport.rs`).
//!
//! Coordinates seamlessly with both `host-bridge` (`UDP :8768`) and `vibewandd` (`#12`):
//! 1. Always sends a copy to `127.0.0.1:18768` (`local_forward_port`): when `vibewandd` is on
//!    USB (`adb reverse`) or Bluetooth RFCOMM, `vibewandd` relays it with zero latency to
//!    `host-bridge` (and suppresses forwarding when on Wi-Fi so there are zero duplicates!).
//! 2. Reads `/tmp/vibewand_host.ip` (written by `vibewandd` upon Wi-Fi connection): if present,
//!    sends UDP `:8768` directly to that single verified host IP!
//! 3. If `/tmp/vibewand_host.ip` is absent (e.g., standalone `penmoused` mode), automatically
//!    runs lightweight background UDP `:8767` `VIBEWAND_DISCOVER` probes and falls back to
//!    configured `host_ips` (`192.168.137.1`, ``, `127.0.0.1`) on `:8768`.

use std::fs;
use std::net::{IpAddr, Ipv4Addr, SocketAddr, UdpSocket};
use std::sync::{Arc, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use crate::config::{
    DEFAULT_DISCOVER_PORT, MiniJson, MouseConfig, MousePacket, VIBEWAND_HOST_IP_FILE,
};
use crate::led::SHUTDOWN_REQUESTED;
use std::sync::atomic::Ordering;

pub struct MouseUdpSender {
    sock: UdpSocket,
    discovered_ip: Arc<Mutex<Option<IpAddr>>>,
    cached_vibewand_ip: Option<IpAddr>,
    last_ip_refresh: Instant,
    fallback_addrs: Vec<SocketAddr>,
    local_bridge_addr: SocketAddr,
    udp_port: u16,
    next_seq: u32,
}

impl MouseUdpSender {
    pub fn new(cfg: &MouseConfig) -> Result<Self, String> {
        let sock = UdpSocket::bind("0.0.0.0:0")
            .map_err(|e| format!("UDP socket bind failed: {}", e))?;
        let _ = sock.set_nonblocking(true);

        let discovered_ip: Arc<Mutex<Option<IpAddr>>> = Arc::new(Mutex::new(None));
        spawn_lan_discovery_worker(discovered_ip.clone());

        let mut sender = Self {
            sock,
            discovered_ip,
            cached_vibewand_ip: None,
            last_ip_refresh: Instant::now() - Duration::from_secs(5),
            fallback_addrs: Vec::new(),
            local_bridge_addr: SocketAddr::new(
                IpAddr::V4(Ipv4Addr::LOCALHOST),
                cfg.local_forward_port,
            ),
            udp_port: cfg.udp_port,
            next_seq: 1,
        };
        sender.sync_config(cfg);
        sender.refresh_vibewand_ip_now();
        Ok(sender)
    }

    pub fn sync_config(&mut self, cfg: &MouseConfig) {
        self.udp_port = cfg.udp_port;
        self.local_bridge_addr =
            SocketAddr::new(IpAddr::V4(Ipv4Addr::LOCALHOST), cfg.local_forward_port);

        let mut addrs = Vec::new();
        for s in &cfg.host_ips {
            if let Ok(ip) = s.trim().parse::<IpAddr>() {
                let sa = SocketAddr::new(ip, cfg.udp_port);
                if !addrs.contains(&sa) {
                    addrs.push(sa);
                }
            }
        }
        self.fallback_addrs = addrs;
    }

    fn refresh_vibewand_ip_now(&mut self) {
        self.last_ip_refresh = Instant::now();
        self.cached_vibewand_ip = fs::read_to_string(VIBEWAND_HOST_IP_FILE)
            .ok()
            .and_then(|s| {
                let token = s.trim().split(':').next().unwrap_or("").trim();
                token.parse::<IpAddr>().ok()
            })
            .filter(|ip| !ip.is_loopback() && !ip.is_unspecified());
    }

    pub fn send_packet(&mut self, pkt: &MousePacket) {
        if self.last_ip_refresh.elapsed() >= Duration::from_millis(1000) {
            self.refresh_vibewand_ip_now();
        }

        let mut stamped = pkt.clone();
        if stamped.seq == 0 {
            stamped.seq = self.next_seq;
            self.next_seq = self.next_seq.wrapping_add(1).max(1);
        }
        let json = stamped.to_json();
        let bytes = json.as_bytes();

        // 1. Always forward to local vibewandd (:18768) for USB adb-reverse & Bluetooth RFCOMM
        let _ = self.sock.send_to(bytes, self.local_bridge_addr);

        // 2. Direct UDP :8768 to verified Wi-Fi host IP (or discovered/fallback IPs)
        if let Some(vw_ip) = self.cached_vibewand_ip {
            let _ = self.sock.send_to(bytes, SocketAddr::new(vw_ip, self.udp_port));
            return;
        }

        if let Ok(guard) = self.discovered_ip.lock() {
            if let Some(disc_ip) = *guard {
                let _ = self
                    .sock
                    .send_to(bytes, SocketAddr::new(disc_ip, self.udp_port));
                return;
            }
        }

        for &target in &self.fallback_addrs {
            let _ = self.sock.send_to(bytes, target);
        }
    }
}

fn spawn_lan_discovery_worker(slot: Arc<Mutex<Option<IpAddr>>>) {
    thread::spawn(move || {
        while !SHUTDOWN_REQUESTED.load(Ordering::Relaxed) {
            // Skip active broadcast probing when vibewandd already published /tmp/vibewand_host.ip
            if fs::metadata(VIBEWAND_HOST_IP_FILE).is_err() {
                if let Some(ip) = probe_host_once() {
                    if let Ok(mut g) = slot.lock() {
                        if *g != Some(ip) {
                            eprintln!("[udp] Auto-discovered host-bridge at {}:8768", ip);
                            *g = Some(ip);
                        }
                    }
                }
            }
            for _ in 0..8 {
                if SHUTDOWN_REQUESTED.load(Ordering::Relaxed) {
                    return;
                }
                thread::sleep(Duration::from_millis(500));
            }
        }
    });
}

fn probe_host_once() -> Option<IpAddr> {
    let sock = UdpSocket::bind("0.0.0.0:0").ok()?;
    let _ = sock.set_broadcast(true);
    let _ = sock.set_read_timeout(Some(Duration::from_millis(350)));

    let probe = br#"{"magic":"VIBEWAND_DISCOVER"}"#;
    let mut targets = vec![
        SocketAddr::new(IpAddr::V4(Ipv4Addr::BROADCAST), DEFAULT_DISCOVER_PORT),
        SocketAddr::new(IpAddr::V4(Ipv4Addr::new(192, 168, 137, 255)), DEFAULT_DISCOVER_PORT),
        SocketAddr::new(IpAddr::V4(Ipv4Addr::new(192, 168, 31, 255)), DEFAULT_DISCOVER_PORT),
    ];

    if let Ok(route_sock) = UdpSocket::bind("0.0.0.0:0") {
        if route_sock.connect("192.168.1.1:80").is_ok() {
            if let Ok(SocketAddr::V4(local_v4)) = route_sock.local_addr() {
                let o = local_v4.ip().octets();
                if o[0] != 127 && o[0] != 0 {
                    let bcast = SocketAddr::new(
                        IpAddr::V4(Ipv4Addr::new(o[0], o[1], o[2], 255)),
                        DEFAULT_DISCOVER_PORT,
                    );
                    if !targets.contains(&bcast) {
                        targets.push(bcast);
                    }
                }
            }
        }
    }

    for t in &targets {
        let _ = sock.send_to(probe, t);
    }

    let mut buf = [0u8; 512];
    let (n, src) = sock.recv_from(&mut buf).ok()?;
    let text = std::str::from_utf8(&buf[..n]).ok()?.trim();
    let parsed = MiniJson::parse(text)?;
    if parsed.get_str("magic") == Some("VIBEWAND_HOST") {
        let ip = parsed
            .get_str("ip")
            .and_then(|s| s.parse::<IpAddr>().ok())
            .filter(|ip| !ip.is_unspecified())
            .unwrap_or_else(|| src.ip());
        if !ip.is_loopback() {
            return Some(ip);
        }
    }
    None
}
