#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Pen-side Setup & Rollback Utility for Sogou TR205 Discontinued Cloud Revival.

Modes:
  --status            : Read-only check of /etc/hosts, /etc/ssl/certs, and ADB reverse tunnels.
  --enable-usb        : Route discontinued Sogou domains to 127.0.0.1 on the pen + install local
                        Revival Root CA + set up `adb reverse tcp:80 tcp:8780` & `tcp:443 tcp:8783`.
  --enable-lan [IP]   : Route discontinued Sogou domains directly to the Windows PC's LAN IPv4
                        (e.g. your PC LAN IP or 192.168.137.1) + install local Revival Root CA
                        for 100% wireless Wi-Fi operation on ports 80/443.
  --disable           : Cleanly remove Revival hosts block, Root CA, and ADB reverse rules.
"""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

from generate_certs import ensure_certs

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
DEFAULT_ADB = ROOT_DIR / "tools" / "platform-tools" / "adb.exe"
DEFAULT_SERIAL = ""

REVIVAL_DOMAINS = [
    "tr.teemo.cn",
    "test01.tr.teemo.cn",
    "api.zhiyin.sogou.com",
    "dict.thanos.sogou",
    "dict.pre.thanos.sogou",
    "test01.iot.sogou.com",
]

HOSTS_BEGIN = "# BEGIN VIBEWAND SOGOU REVIVAL"
HOSTS_END = "# END VIBEWAND SOGOU REVIVAL"
CA_BEGIN = "# BEGIN VIBEWAND REVIVAL CA"
CA_END = "# END VIBEWAND REVIVAL CA"


def _strip_block(text: str, begin_marker: str, end_marker: str) -> str:
    lines = text.splitlines()
    out: List[str] = []
    skipping = False
    for line in lines:
        if line.strip() == begin_marker:
            skipping = True
            continue
        if line.strip() == end_marker:
            skipping = False
            continue
        if not skipping:
            out.append(line)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out) + ("\n" if out else "")


def _win_no_window_kwargs(**extra: Any) -> Dict[str, Any]:
    kw: Dict[str, Any] = {
        "capture_output": True,
        "stdin": subprocess.DEVNULL,
    }
    kw.update(extra)
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    return kw


class PenAdb:
    def __init__(self, adb_path: Path, serial: str) -> None:
        self.adb = str(adb_path)
        self.serial = serial

    def run(self, args: List[str], timeout: int = 20) -> subprocess.CompletedProcess:
        cmd = [self.adb]
        if self.serial:
            cmd.extend(["-s", self.serial])
        cmd.extend(["wait-for-device", *args])
        return subprocess.run(
            cmd,
            **_win_no_window_kwargs(
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            ),
        )

    def shell(self, sh_cmd: str, timeout: int = 20) -> str:
        proc = self.run(["shell", sh_cmd], timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(f"adb shell failed ({proc.returncode}): {proc.stderr.strip()}")
        return proc.stdout

    def push_lf_text(self, content: str, remote_path: str) -> None:
        tmp_local = BASE_DIR / "certs" / f"_stage_{Path(remote_path).name}"
        tmp_local.parent.mkdir(parents=True, exist_ok=True)
        # Ensure strict Unix LF line endings for Buildroot Linux
        normalized = content.replace("\r\n", "\n").replace("\r", "\n")
        tmp_local.write_bytes(normalized.encode("utf-8"))
        try:
            proc = self.run(["push", str(tmp_local), remote_path], timeout=30)
            if proc.returncode != 0:
                raise RuntimeError(f"adb push {remote_path} failed: {proc.stderr.strip()}")
        finally:
            tmp_local.unlink(missing_ok=True)


def auto_detect_lan_ip(pen_wlan_ip: Optional[str]) -> str:
    _, _, host_ips = socket.gethostbyname_ex(socket.gethostname())
    if pen_wlan_ip and "." in pen_wlan_ip:
        prefix = ".".join(pen_wlan_ip.split(".")[:3]) + "."
        for ip in host_ips:
            if ip.startswith(prefix):
                return ip
    for ip in host_ips:
        if ip.startswith("192.168.137."):
            return ip
    for ip in host_ips:
        if ip.startswith("192.168.") or ip.startswith("10."):
            return ip
    raise RuntimeError(f"Could not auto-detect LAN IP matching pen ({pen_wlan_ip}); pass --ip <HOST_IP>.")


def get_status(adb: PenAdb) -> dict:
    hosts_txt = adb.shell("cat /etc/hosts")
    wlan_txt = adb.shell("ip -4 addr show wlan0 2>/dev/null || ifconfig wlan0 2>/dev/null || true")
    ca_has_marker = "yes" in adb.shell(
        f"grep -q '{CA_BEGIN}' /etc/ssl/certs/ca-certificates.crt && echo yes || echo no"
    )
    rev_proc = subprocess.run(
        [adb.adb, *(["-s", adb.serial] if adb.serial else []), "reverse", "--list"],
        **_win_no_window_kwargs(text=True, encoding="utf-8", errors="replace"),
    )
    pen_ip = None
    for token in wlan_txt.replace("addr:", " ").split():
        if token.count(".") == 3 and not token.startswith("255."):
            pen_ip = token.split("/")[0]
            break
    return {
        "pen_wlan0_ip": pen_ip,
        "hosts_revival_active": HOSTS_BEGIN in hosts_txt,
        "ca_installed_in_bundle": ca_has_marker,
        "adb_reverse_list": [ln.strip() for ln in rev_proc.stdout.splitlines() if ln.strip()],
        "etc_hosts": hosts_txt,
    }


def apply_revival(
    adb: PenAdb,
    target_ip: str,
    usb_reverse: bool,
    http_port: int,
    https_port: int,
) -> dict:
    meta = ensure_certs(extra_ips=[target_ip] if target_ip != "127.0.0.1" else None)
    ca_pem_text = Path(meta["ca_pem"]).read_text(encoding="utf-8").strip()

    # Remount rootfs rw safely and create factory backups if not present
    adb.shell(
        "mount -o remount,rw / && mkdir -p /userdata/vibewand/factory_net_bak && "
        "[ -f /userdata/vibewand/factory_net_bak/hosts ] || cp -a /etc/hosts /userdata/vibewand/factory_net_bak/hosts && "
        "[ -f /userdata/vibewand/factory_net_bak/ca-certificates.crt ] || cp -a /etc/ssl/certs/ca-certificates.crt /userdata/vibewand/factory_net_bak/ca-certificates.crt"
    )

    # 1. Update /etc/hosts idempotently
    orig_hosts = adb.shell("cat /etc/hosts")
    clean_hosts = _strip_block(orig_hosts, HOSTS_BEGIN, HOSTS_END)
    hosts_lines = [
        HOSTS_BEGIN,
        *[f"{target_ip} {dom}" for dom in REVIVAL_DOMAINS],
        HOSTS_END,
    ]
    new_hosts = clean_hosts + ("\n" if clean_hosts and not clean_hosts.endswith("\n") else "") + "\n".join(hosts_lines) + "\n"
    adb.push_lf_text(new_hosts, "/etc/hosts")
    adb.shell("chmod 644 /etc/hosts")

    # 2. Install Root CA into /etc/ssl/certs/<hash>.0 AND /etc/ssl/certs/ca-certificates.crt
    for hfile in meta.get("capath_files", []):
        adb.push_lf_text(ca_pem_text + "\n", f"/etc/ssl/certs/{hfile}")
        adb.shell(f"chmod 644 /etc/ssl/certs/{hfile}")

    orig_bundle = adb.shell("cat /etc/ssl/certs/ca-certificates.crt")
    clean_bundle = _strip_block(orig_bundle, CA_BEGIN, CA_END)
    new_bundle = (
        clean_bundle
        + ("\n" if clean_bundle and not clean_bundle.endswith("\n") else "")
        + f"{CA_BEGIN}\n{ca_pem_text}\n{CA_END}\n"
    )
    adb.push_lf_text(new_bundle, "/etc/ssl/certs/ca-certificates.crt")
    adb.shell("chmod 644 /etc/ssl/certs/ca-certificates.crt && sync")

    # 3. Configure or clear ADB reverse rules for ports 80/443
    if usb_reverse:
        adb.run(["reverse", "tcp:80", f"tcp:{http_port}"])
        adb.run(["reverse", "tcp:443", f"tcp:{https_port}"])
    else:
        subprocess.run([adb.adb, "-s", adb.serial, "reverse", "--remove", "tcp:80"], **_win_no_window_kwargs())
        subprocess.run([adb.adb, "-s", adb.serial, "reverse", "--remove", "tcp:443"], **_win_no_window_kwargs())

    return {
        "ok": True,
        "mode": "usb_reverse" if usb_reverse else "lan_wifi",
        "target_ip": target_ip,
        "capath_files": meta.get("capath_files", []),
        "status": get_status(adb),
    }


def disable_revival(adb: PenAdb) -> dict:
    meta_path = BASE_DIR / "certs" / "ca_hashes.json"
    hash_files: List[str] = []
    if meta_path.exists():
        try:
            hash_files = json.loads(meta_path.read_text(encoding="utf-8")).get("capath_files", [])
        except Exception:
            pass

    adb.shell("mount -o remount,rw /")
    orig_hosts = adb.shell("cat /etc/hosts")
    adb.push_lf_text(_strip_block(orig_hosts, HOSTS_BEGIN, HOSTS_END), "/etc/hosts")

    orig_bundle = adb.shell("cat /etc/ssl/certs/ca-certificates.crt")
    adb.push_lf_text(_strip_block(orig_bundle, CA_BEGIN, CA_END), "/etc/ssl/certs/ca-certificates.crt")

    for hfile in hash_files:
        adb.shell(f"rm -f /etc/ssl/certs/{hfile}")
    adb.shell("chmod 644 /etc/hosts /etc/ssl/certs/ca-certificates.crt && sync")

    subprocess.run([adb.adb, "-s", adb.serial, "reverse", "--remove", "tcp:80"], **_win_no_window_kwargs())
    subprocess.run([adb.adb, "-s", adb.serial, "reverse", "--remove", "tcp:443"], **_win_no_window_kwargs())

    return {"ok": True, "mode": "disabled", "status": get_status(adb)}


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Configure Sogou TR205 pen for local cloud revival")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--status", action="store_true", help="Read-only check of pen revival status")
    group.add_argument("--enable-usb", action="store_true", help="Enable revival over USB adb reverse")
    group.add_argument("--enable-lan", action="store_true", help="Enable wireless revival over LAN Wi-Fi")
    group.add_argument("--disable", action="store_true", help="Restore factory /etc/hosts and CA bundle")

    parser.add_argument("--ip", default=None, help="Explicit Windows PC LAN IPv4 for --enable-lan")
    parser.add_argument("--http-port", type=int, default=8780, help="Host HTTP port for --enable-usb (default 8780)")
    parser.add_argument("--https-port", type=int, default=8783, help="Host HTTPS port for --enable-usb (default 8783)")
    parser.add_argument("--adb", default=str(DEFAULT_ADB), help="Path to adb.exe")
    parser.add_argument("--serial", default=DEFAULT_SERIAL, help="Pen ADB serial")
    args = parser.parse_args()

    adb = PenAdb(Path(args.adb), args.serial)
    if args.status:
        print(json.dumps(get_status(adb), ensure_ascii=False, indent=2))
    elif args.enable_usb:
        res = apply_revival(adb, "127.0.0.1", True, args.http_port, args.https_port)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.enable_lan:
        st = get_status(adb)
        ip = args.ip or auto_detect_lan_ip(st.get("pen_wlan0_ip"))
        res = apply_revival(adb, ip, False, args.http_port, args.https_port)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif args.disable:
        res = disable_revival(adb)
        print(json.dumps(res, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
