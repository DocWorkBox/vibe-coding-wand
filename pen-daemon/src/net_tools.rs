//! On-device Wi-Fi (`wpa_cli`) and Classic Bluetooth (`hciconfig` / `hcitool`) scan & connect helpers.
//! Never calls `bluetoothctl` (not installed on TR205). All blocking scans run on detached threads
//! and push clean sanitized JSON messages back to `Main.qml` over `WsHub`.

use std::collections::HashMap;
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::Duration;

use crate::json::JsonBuilder;
use crate::ws::WsHub;

static WIFI_SCANNING: AtomicBool = AtomicBool::new(false);
static BT_SCANNING: AtomicBool = AtomicBool::new(false);

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct SavedNet {
    pub id: i32,
    pub ssid: String,
    pub current: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct WifiNetwork {
    pub ssid: String,
    pub rssi: i32,
    pub secured: bool,
    pub saved_id: i32, // -1 if not saved
    pub current: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct BtDevice {
    pub mac: String,
    pub name: String,
    pub connected: bool,
}

/// Decode `wpa_supplicant` `\xHH` UTF-8 hex escapes (used for non-ASCII / Chinese SSIDs).
pub fn decode_wpa_escaped_ssid(raw: &str) -> String {
    let bytes = raw.as_bytes();
    let mut out = Vec::with_capacity(bytes.len());
    let mut i = 0usize;
    while i < bytes.len() {
        if bytes[i] == b'\\' && i + 3 < bytes.len() && bytes[i + 1] == b'x' {
            if let (Some(hi), Some(lo)) = (hex_nibble(bytes[i + 2]), hex_nibble(bytes[i + 3])) {
                out.push((hi << 4) | lo);
                i += 4;
                continue;
            }
        }
        out.push(bytes[i]);
        i += 1;
    }
    String::from_utf8_lossy(&out).to_string()
}

fn hex_nibble(b: u8) -> Option<u8> {
    match b {
        b'0'..=b'9' => Some(b - b'0'),
        b'a'..=b'f' => Some(b - b'a' + 10),
        b'A'..=b'F' => Some(b - b'A' + 10),
        _ => None,
    }
}

fn encode_hex_bytes(s: &str) -> String {
    let mut out = String::with_capacity(s.len() * 2);
    for b in s.as_bytes() {
        out.push_str(&format!("{:02x}", b));
    }
    out
}

pub fn parse_wpa_list_networks(output: &str) -> Vec<SavedNet> {
    let mut out = Vec::new();
    for line in output.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with("network id") {
            continue;
        }
        let parts: Vec<&str> = line.split('\t').collect();
        if parts.len() < 2 {
            continue;
        }
        let Ok(id) = parts[0].trim().parse::<i32>() else {
            continue;
        };
        let ssid = decode_wpa_escaped_ssid(parts[1].trim());
        if ssid.is_empty() {
            continue;
        }
        let flags = parts.get(3).copied().unwrap_or("");
        let current = flags.contains("CURRENT");
        out.push(SavedNet { id, ssid, current });
    }
    out
}

pub fn parse_wpa_scan_results(
    output: &str,
    saved: &[SavedNet],
    sanitize: &dyn Fn(&str) -> String,
) -> Vec<WifiNetwork> {
    let mut saved_map: HashMap<String, &SavedNet> = HashMap::new();
    for s in saved {
        let clean = sanitize(&s.ssid);
        if !clean.is_empty() {
            saved_map.insert(clean, s);
        }
    }

    let mut dedup: HashMap<String, WifiNetwork> = HashMap::new();

    for line in output.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with("bssid") {
            continue;
        }
        let parts: Vec<&str> = line.split('\t').collect();
        if parts.len() < 5 {
            continue;
        }
        let rssi = parts[2].trim().parse::<i32>().unwrap_or(-90);
        let flags = parts[3].trim();
        let raw_ssid = parts[4..].join("\t");
        let decoded = decode_wpa_escaped_ssid(raw_ssid.trim());
        let ssid = sanitize(&decoded);
        if ssid.is_empty() {
            continue;
        }
        let secured = flags.contains("WPA") || flags.contains("WEP") || flags.contains("RSN");
        let (saved_id, current) = match saved_map.get(&ssid) {
            Some(sv) => (sv.id, sv.current),
            None => (-1, false),
        };

        let replace = match dedup.get(&ssid) {
            Some(existing) => rssi > existing.rssi,
            None => true,
        };
        if replace {
            dedup.insert(
                ssid.clone(),
                WifiNetwork {
                    ssid,
                    rssi,
                    secured,
                    saved_id,
                    current,
                },
            );
        }
    }

    // Ensure currently connected / saved networks still appear even if scan missed one
    for s in saved {
        let ssid = sanitize(&s.ssid);
        if !ssid.is_empty() && !dedup.contains_key(&ssid) {
            dedup.insert(
                ssid.clone(),
                WifiNetwork {
                    ssid,
                    rssi: if s.current { -50 } else { -85 },
                    secured: true,
                    saved_id: s.id,
                    current: s.current,
                },
            );
        }
    }

    let mut list: Vec<WifiNetwork> = dedup.into_values().collect();
    list.sort_by(|a, b| {
        b.current
            .cmp(&a.current)
            .then_with(|| (b.saved_id >= 0).cmp(&(a.saved_id >= 0)))
            .then_with(|| b.rssi.cmp(&a.rssi))
            .then_with(|| a.ssid.cmp(&b.ssid))
    });
    list.truncate(12);
    list
}

pub fn parse_hcitool_con(output: &str) -> Vec<String> {
    let mut macs = Vec::new();
    for line in output.lines() {
        for tok in line.split_whitespace() {
            if tok.len() == 17
                && tok.as_bytes().iter().enumerate().all(|(i, &b)| {
                    if i % 3 == 2 {
                        b == b':'
                    } else {
                        b.is_ascii_hexdigit()
                    }
                })
            {
                let up = tok.to_ascii_uppercase();
                if !macs.contains(&up) {
                    macs.push(up);
                }
            }
        }
    }
    macs
}

pub fn parse_hcitool_scan(
    output: &str,
    connected_macs: &[String],
    sanitize: &dyn Fn(&str) -> String,
) -> Vec<BtDevice> {
    let mut seen: HashMap<String, BtDevice> = HashMap::new();
    for line in output.lines() {
        let trimmed = line.trim();
        if trimmed.is_empty() || trimmed.starts_with("Scanning") {
            continue;
        }
        let mut parts = trimmed.splitn(2, |c: char| c == '\t' || c == ' ');
        let Some(mac_raw) = parts.next() else {
            continue;
        };
        let mac = mac_raw.trim().to_ascii_uppercase();
        if mac.len() != 17 || !mac.contains(':') {
            continue;
        }
        let name_raw = parts.next().unwrap_or("").trim();
        let clean_name = sanitize(name_raw);
        let name = if clean_name.is_empty() {
            mac.clone()
        } else {
            clean_name
        };
        let connected = connected_macs.iter().any(|m| m == &mac);
        seen.insert(
            mac.clone(),
            BtDevice {
                mac,
                name,
                connected,
            },
        );
    }

    // Include connected devices even if inquiry didn't report them
    for mac in connected_macs {
        if !seen.contains_key(mac) {
            seen.insert(
                mac.clone(),
                BtDevice {
                    mac: mac.clone(),
                    name: format!("已连设备 {}", &mac[9..]),
                    connected: true,
                },
            );
        }
    }

    let mut list: Vec<BtDevice> = seen.into_values().collect();
    list.sort_by(|a, b| b.connected.cmp(&a.connected).then_with(|| a.name.cmp(&b.name)));
    list.truncate(12);
    list
}

fn run_cmd_stdout(candidates: &[&str], args: &[&str]) -> Option<String> {
    for &bin in candidates {
        if let Ok(out) = Command::new(bin)
            .args(args)
            .stdin(Stdio::null())
            .stderr(Stdio::null())
            .output()
        {
            if out.status.success() || !out.stdout.is_empty() {
                return Some(String::from_utf8_lossy(&out.stdout).to_string());
            }
        }
    }
    None
}

fn serialize_wifi_networks_json(nets: &[WifiNetwork]) -> String {
    let mut out = String::from("[");
    for (i, n) in nets.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        let mut b = JsonBuilder::with_capacity(128);
        b.str("ssid", &n.ssid)
            .i64("rssi", n.rssi as i64)
            .bool("secured", n.secured)
            .i64("saved_id", n.saved_id as i64)
            .bool("current", n.current);
        out.push_str(&b.finish());
    }
    out.push(']');
    out
}

fn serialize_bt_devices_json(devs: &[BtDevice]) -> String {
    let mut out = String::from("[");
    for (i, d) in devs.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        let mut b = JsonBuilder::with_capacity(128);
        b.str("mac", &d.mac)
            .str("name", &d.name)
            .bool("connected", d.connected);
        out.push_str(&b.finish());
    }
    out.push(']');
    out
}

/// Spawn asynchronous Wi-Fi scan (`wpa_cli list_networks` + `scan` + `scan_results`).
pub fn spawn_wifi_scan(ws_hub: WsHub, sanitize: fn(&str) -> String) {
    if WIFI_SCANNING
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return;
    }

    let mut start_msg = JsonBuilder::new();
    start_msg
        .str("type", "wifi_scan_result")
        .bool("scanning", true);
    ws_hub.broadcast_ephemeral(&start_msg.finish());

    thread::spawn(move || {
        let wpa_bins = ["/usr/sbin/wpa_cli", "wpa_cli"];
        let saved_raw = run_cmd_stdout(&wpa_bins, &["-i", "wlan0", "list_networks"])
            .unwrap_or_default();
        let saved = parse_wpa_list_networks(&saved_raw);

        let _ = run_cmd_stdout(&wpa_bins, &["-i", "wlan0", "scan"]);
        thread::sleep(Duration::from_millis(1600));

        let scan_raw = run_cmd_stdout(&wpa_bins, &["-i", "wlan0", "scan_results"])
            .unwrap_or_default();
        let nets = parse_wpa_scan_results(&scan_raw, &saved, &sanitize);
        let nets_json = serialize_wifi_networks_json(&nets);

        let mut done_msg = JsonBuilder::with_capacity(64 + nets_json.len());
        done_msg
            .str("type", "wifi_scan_result")
            .bool("scanning", false)
            .raw_json("networks", &nets_json);
        ws_hub.broadcast_ephemeral(&done_msg.finish());
        WIFI_SCANNING.store(false, Ordering::SeqCst);
    });
}

fn broadcast_wifi_status(ws_hub: &WsHub, busy: bool, ok: bool, message: &str) {
    let mut b = JsonBuilder::new();
    b.str("type", "wifi_connect_status")
        .bool("busy", busy)
        .bool("ok", ok)
        .str("message", message);
    ws_hub.broadcast_ephemeral(&b.finish());
}

/// Spawn asynchronous Wi-Fi connect (`saved_id >= 0` or add new network via `wpa_cli`).
pub fn spawn_wifi_connect(
    ws_hub: WsHub,
    ssid: String,
    password: String,
    saved_id: i32,
    sanitize: fn(&str) -> String,
) {
    let clean_ssid = sanitize(&ssid);
    broadcast_wifi_status(
        &ws_hub,
        true,
        true,
        &format!("正在连接 {}...", clean_ssid),
    );

    thread::spawn(move || {
        let wpa_bins = ["/usr/sbin/wpa_cli", "wpa_cli"];
        let target_id: Option<i32> = if saved_id >= 0 {
            Some(saved_id)
        } else {
            let added = run_cmd_stdout(&wpa_bins, &["-i", "wlan0", "add_network"]);
            let new_id = added.and_then(|s| s.trim().parse::<i32>().ok());
            if let Some(nid) = new_id {
                let id_str = nid.to_string();
                let is_simple_ascii = !ssid.is_empty()
                    && ssid
                        .bytes()
                        .all(|b| b >= 0x20 && b <= 0x7E && b != b'"' && b != b'\\');
                let ssid_arg = if is_simple_ascii {
                    format!("\"{}\"", ssid)
                } else {
                    encode_hex_bytes(&ssid)
                };
                let _ = run_cmd_stdout(
                    &wpa_bins,
                    &["-i", "wlan0", "set_network", &id_str, "ssid", &ssid_arg],
                );
                if password.is_empty() {
                    let _ = run_cmd_stdout(
                        &wpa_bins,
                        &["-i", "wlan0", "set_network", &id_str, "key_mgmt", "NONE"],
                    );
                } else {
                    let psk_arg = format!("\"{}\"", password);
                    let _ = run_cmd_stdout(
                        &wpa_bins,
                        &["-i", "wlan0", "set_network", &id_str, "psk", &psk_arg],
                    );
                }
                let _ = run_cmd_stdout(
                    &wpa_bins,
                    &["-i", "wlan0", "set_network", &id_str, "scan_ssid", "1"],
                );
                Some(nid)
            } else {
                None
            }
        };

        let Some(nid) = target_id else {
            broadcast_wifi_status(&ws_hub, false, false, "连接失败: 无法创建配置");
            return;
        };

        let id_str = nid.to_string();
        let _ = run_cmd_stdout(&wpa_bins, &["-i", "wlan0", "enable_network", &id_str]);
        let sel = run_cmd_stdout(&wpa_bins, &["-i", "wlan0", "select_network", &id_str])
            .unwrap_or_default();
        let _ = run_cmd_stdout(&wpa_bins, &["-i", "wlan0", "save_config"]);

        if !sel.contains("OK") {
            broadcast_wifi_status(
                &ws_hub,
                false,
                false,
                &format!("连接失败: {}", clean_ssid),
            );
            return;
        }

        // Wait up to 8s for WPA COMPLETED state
        let mut completed = false;
        for _ in 0..16 {
            if let Some(st) = run_cmd_stdout(&wpa_bins, &["-i", "wlan0", "status"]) {
                if st.lines().any(|l| l.trim() == "wpa_state=COMPLETED") {
                    completed = true;
                    break;
                }
            }
            thread::sleep(Duration::from_millis(500));
        }

        let _ = Command::new("/bin/sh")
            .args([
                "-c",
                "killall -q udhcpc 2>/dev/null || true; udhcpc -i wlan0 -b -q 2>/dev/null || dhcpcd wlan0 2>/dev/null || true",
            ])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();

        if completed {
            broadcast_wifi_status(&ws_hub, false, true, &format!("已连接 {}", clean_ssid));
        } else {
            broadcast_wifi_status(
                &ws_hub,
                false,
                false,
                &format!("正在验证 {} (请检查密码)", clean_ssid),
            );
        }
        // Refresh scan list in background
        spawn_wifi_scan(ws_hub, sanitize);
    });
}

/// Spawn asynchronous Classic Bluetooth scan (`hciconfig hci0 up piscan` + `hcitool con` + `hcitool scan --flush`).
pub fn spawn_bt_scan(ws_hub: WsHub, sanitize: fn(&str) -> String) {
    if BT_SCANNING
        .compare_exchange(false, true, Ordering::SeqCst, Ordering::SeqCst)
        .is_err()
    {
        return;
    }

    let mut start_msg = JsonBuilder::new();
    start_msg
        .str("type", "bt_scan_result")
        .bool("scanning", true);
    ws_hub.broadcast_ephemeral(&start_msg.finish());

    thread::spawn(move || {
        let hci_cfg = ["/usr/sbin/hciconfig", "hciconfig"];
        let hci_tool = ["/usr/bin/hcitool", "hcitool"];

        let _ = run_cmd_stdout(&hci_cfg, &["hci0", "up"]);
        let _ = run_cmd_stdout(&hci_cfg, &["hci0", "piscan"]);

        let con_raw = run_cmd_stdout(&hci_tool, &["con"]).unwrap_or_default();
        let connected = parse_hcitool_con(&con_raw);

        let scan_raw = run_cmd_stdout(&hci_tool, &["scan", "--flush"]).unwrap_or_default();
        let devices = parse_hcitool_scan(&scan_raw, &connected, &sanitize);
        let devs_json = serialize_bt_devices_json(&devices);

        let mut done_msg = JsonBuilder::with_capacity(64 + devs_json.len());
        done_msg
            .str("type", "bt_scan_result")
            .bool("scanning", false)
            .raw_json("devices", &devs_json);
        ws_hub.broadcast_ephemeral(&done_msg.finish());
        BT_SCANNING.store(false, Ordering::SeqCst);
    });
}

fn broadcast_bt_status(ws_hub: &WsHub, busy: bool, ok: bool, message: &str) {
    let mut b = JsonBuilder::new();
    b.str("type", "bt_connect_status")
        .bool("busy", busy)
        .bool("ok", ok)
        .str("message", message);
    ws_hub.broadcast_ephemeral(&b.finish());
}

/// Spawn asynchronous Classic Bluetooth pairing/connection (`hcitool cc <mac>` + `hcitool auth <mac>`).
pub fn spawn_bt_connect(ws_hub: WsHub, mac: String, name: String, sanitize: fn(&str) -> String) {
    let clean_name = sanitize(if name.trim().is_empty() { &mac } else { &name });
    let clean_mac = mac.trim().to_ascii_uppercase();
    if clean_mac.len() != 17 || !clean_mac.contains(':') {
        broadcast_bt_status(&ws_hub, false, false, "无效蓝牙地址");
        return;
    }

    broadcast_bt_status(
        &ws_hub,
        true,
        true,
        &format!("正在配对/连接 {}...", clean_name),
    );

    thread::spawn(move || {
        let hci_tool = ["/usr/bin/hcitool", "hcitool"];
        let cc_ok = Command::new(hci_tool[0])
            .args(["cc", &clean_mac])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .or_else(|_| {
                Command::new(hci_tool[1])
                    .args(["cc", &clean_mac])
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status()
            })
            .map(|s| s.success())
            .unwrap_or(false);

        let _ = Command::new(hci_tool[0])
            .args(["auth", &clean_mac])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
            .or_else(|_| {
                Command::new(hci_tool[1])
                    .args(["auth", &clean_mac])
                    .stdin(Stdio::null())
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status()
            });

        if std::fs::metadata("/userdata/vibewand").is_ok() {
            let _ = std::fs::write("/userdata/vibewand/bt_peer_mac", format!("{}\n", clean_mac));
        }

        if cc_ok {
            broadcast_bt_status(
                &ws_hub,
                false,
                true,
                &format!("已发起配对/连接 {}", clean_name),
            );
        } else {
            broadcast_bt_status(
                &ws_hub,
                false,
                false,
                &format!("连接超时，请在电脑端点击连接 {}", clean_name),
            );
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn identity_clean(s: &str) -> String {
        s.trim().to_string()
    }

    #[test]
    fn test_parse_wpa_list_and_scan_results_with_utf8_escape() {
        let list_out = "network id / ssid / bssid / flags\n0\tOfficeNet\tany\t[DISABLED]\n1\t\\xe5\\xae\\xb6\\xe9\\x87\\x8cWiFi\tany\t[CURRENT]\n";
        let saved = parse_wpa_list_networks(list_out);
        assert_eq!(saved.len(), 2);
        assert_eq!(saved[1].ssid, "家里WiFi");
        assert!(saved[1].current);

        let scan_out = "bssid / frequency / signal level / flags / ssid\n\
            aa:bb:cc:dd:ee:01\t2412\t-68\t[WPA2-PSK-CCMP][ESS]\tGuestNet\n\
            aa:bb:cc:dd:ee:02\t2437\t-52\t[WPA2-PSK-CCMP][ESS]\t\\xe5\\xae\\xb6\\xe9\\x87\\x8cWiFi\n\
            aa:bb:cc:dd:ee:03\t2462\t-60\t[ESS]\tOpenCafe\n";
        let nets = parse_wpa_scan_results(scan_out, &saved, &identity_clean);
        assert_eq!(nets[0].ssid, "家里WiFi");
        assert!(nets[0].current);
        assert_eq!(nets[0].saved_id, 1);
        assert_eq!(nets[1].ssid, "OfficeNet"); // saved ranks above unsaved
        assert_eq!(nets[1].saved_id, 0);
        assert_eq!(nets[2].ssid, "OpenCafe");
        assert!(!nets[2].secured);
        assert_eq!(nets[3].ssid, "GuestNet");
        assert!(nets[3].secured);
    }

    #[test]
    fn test_parse_hcitool_con_and_scan() {
        let con = "Connections:\n\t< ACL 11:22:33:44:55:66 handle 11 state 1 lm SLAVE\n";
        let connected = parse_hcitool_con(con);
        assert_eq!(connected, vec!["11:22:33:44:55:66".to_string()]);

        let scan = "Scanning ...\n\tAA:BB:CC:DD:EE:FF\tMyPC-Win11\n\t11:22:33:44:55:66\tWorkLaptop\n";
        let devs = parse_hcitool_scan(scan, &connected, &identity_clean);
        assert_eq!(devs.len(), 2);
        assert_eq!(devs[0].mac, "11:22:33:44:55:66");
        assert!(devs[0].connected);
        assert_eq!(devs[1].name, "MyPC-Win11");
    }
}
