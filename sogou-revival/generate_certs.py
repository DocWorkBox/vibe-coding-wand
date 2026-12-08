#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Local Development TLS Certificate Generator for Sogou TR205 Revival Server.

Generates:
  - certs/revival_root_ca.key & certs/revival_root_ca.pem (Local Root CA)
  - certs/<subject_hash>.0 & certs/<subject_hash_old>.0 (OpenSSL CAPath hash files for Qt5/libcurl)
  - certs/server_key.pem & certs/server_cert.pem (SAN leaf cert for discontinued Sogou domains + LAN IPs)
  - certs/ca_hashes.json (Metadata for pen_revival_ctl.py and diagnostics)
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path
from typing import List, Set

BASE_DIR = Path(__file__).resolve().parent
CERTS_DIR = BASE_DIR / "certs"

SOGOU_REVIVAL_DOMAINS: List[str] = [
    "api.zhiyin.sogou.com",
    "*.zhiyin.sogou.com",
    "tr.teemo.cn",
    "*.tr.teemo.cn",
    "test01.tr.teemo.cn",
    "dict.thanos.sogou",
    "dict.pre.thanos.sogou",
    "test01.iot.sogou.com",
    "iot.sogou.com",
    "localhost",
]


def find_openssl() -> str:
    candidates = [
        r"C:\Program Files\Git\mingw64\bin\openssl.exe",
        shutil.which("openssl"),
        r"C:\Program Files\Git\usr\bin\openssl.exe",
        r"C:\Program Files (x86)\Git\mingw64\bin\openssl.exe",
        r"C:\Program Files (x86)\Git\usr\bin\openssl.exe",
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    raise RuntimeError("OpenSSL executable not found (checked PATH and Git for Windows).")


def detect_host_ipv4s(extra_ips: List[str] | None = None) -> List[str]:
    ips: Set[str] = {"127.0.0.1", "192.168.137.1"}
    if extra_ips:
        for ip in extra_ips:
            ip = ip.strip()
            if ip:
                ips.add(ip)
    try:
        _, _, host_ips = socket.gethostbyname_ex(socket.gethostname())
        for ip in host_ips:
            try:
                addr = ipaddress.ip_address(ip)
                if addr.version == 4 and not addr.is_unspecified:
                    ips.add(str(addr))
            except ValueError:
                pass
    except Exception:
        pass
    return sorted(ips)


def run_openssl(openssl_bin: str, args: List[str]) -> str:
    kw: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "stdin": subprocess.DEVNULL,
        "timeout": 30,
    }
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    proc = subprocess.run([openssl_bin, *args], **kw)
    if proc.returncode != 0:
        raise RuntimeError(
            f"openssl {' '.join(args)} failed (rc={proc.returncode}):\n{proc.stderr}"
        )
    return proc.stdout.strip()


def ensure_certs(force: bool = False, extra_ips: List[str] | None = None) -> dict:
    CERTS_DIR.mkdir(parents=True, exist_ok=True)
    ca_key = CERTS_DIR / "revival_root_ca.key"
    ca_pem = CERTS_DIR / "revival_root_ca.pem"
    srv_key = CERTS_DIR / "server_key.pem"
    srv_pem = CERTS_DIR / "server_cert.pem"
    meta_path = CERTS_DIR / "ca_hashes.json"

    ips = detect_host_ipv4s(extra_ips)
    if (
        not force
        and ca_key.exists()
        and ca_pem.exists()
        and srv_key.exists()
        and srv_pem.exists()
        and meta_path.exists()
    ):
        try:
            existing = json.loads(meta_path.read_text(encoding="utf-8"))
            if set(ips).issubset(set(existing.get("san_ips", []))):
                return existing
            # Host gained a new LAN IP; re-sign leaf cert while keeping the same Root CA!
        except Exception:
            pass

    openssl_bin = find_openssl()

    with tempfile.TemporaryDirectory(prefix="vibewand_certs_") as tmpdir:
        tmp = Path(tmpdir)

        # 1. Generate Root CA only if missing or --force (preserve installed pen trust!)
        if force or not (ca_key.exists() and ca_pem.exists()):
            ca_cnf = tmp / "ca.cnf"
            ca_cnf.write_text(
                "\n".join(
                    [
                        "[ req ]",
                        "default_bits = 2048",
                        "prompt = no",
                        "default_md = sha256",
                        "distinguished_name = dn",
                        "x509_extensions = v3_ca",
                        "",
                        "[ dn ]",
                        "C = CN",
                        "O = VibeWand Local Revival Dev",
                        "OU = TR205 Local Interoperability",
                        "CN = VibeWand Local Revival Root CA",
                        "",
                        "[ v3_ca ]",
                        "subjectKeyIdentifier = hash",
                        "authorityKeyIdentifier = keyid:always,issuer",
                        "basicConstraints = critical, CA:true",
                        "keyUsage = critical, digitalSignature, cRLSign, keyCertSign",
                        "",
                    ]
                ),
                encoding="utf-8",
            )
            run_openssl(
                openssl_bin,
                [
                    "req",
                    "-x509",
                    "-new",
                    "-nodes",
                    "-newkey",
                    "rsa:2048",
                    "-keyout",
                    str(ca_key),
                    "-sha256",
                    "-days",
                    "3650",
                    "-out",
                    str(ca_pem),
                    "-config",
                    str(ca_cnf),
                ],
            )

        # 2. Compute OpenSSL subject_hash and subject_hash_old for /etc/ssl/certs/<hash>.0
        hash_new = run_openssl(openssl_bin, ["x509", "-noout", "-subject_hash", "-in", str(ca_pem)])
        hash_old = run_openssl(
            openssl_bin, ["x509", "-noout", "-subject_hash_old", "-in", str(ca_pem)]
        )
        hash_files: List[str] = []
        ca_text = ca_pem.read_text(encoding="utf-8")
        for h in sorted({hash_new, hash_old}):
            if h:
                fname = f"{h}.0"
                (CERTS_DIR / fname).write_text(ca_text, encoding="utf-8")
                hash_files.append(fname)

        # 3. Generate Server Leaf Key + CSR + Signed Certificate (825 days max for modern TLS)
        san_lines = [f"DNS.{i + 1} = {d}" for i, d in enumerate(SOGOU_REVIVAL_DOMAINS)]
        san_lines.extend([f"IP.{i + 1} = {ip}" for i, ip in enumerate(ips)])

        srv_cnf = tmp / "server.cnf"
        srv_cnf.write_text(
            "\n".join(
                [
                    "[ req ]",
                    "default_bits = 2048",
                    "prompt = no",
                    "default_md = sha256",
                    "distinguished_name = dn",
                    "req_extensions = v3_req",
                    "",
                    "[ dn ]",
                    "C = CN",
                    "O = VibeWand Local Revival Dev",
                    "CN = api.zhiyin.sogou.com",
                    "",
                    "[ v3_req ]",
                    "basicConstraints = CA:FALSE",
                    "keyUsage = critical, digitalSignature, keyEncipherment",
                    "extendedKeyUsage = serverAuth",
                    "subjectAltName = @alt_names",
                    "",
                    "[ alt_names ]",
                    *san_lines,
                    "",
                ]
            ),
            encoding="utf-8",
        )
        csr_path = tmp / "server.csr"
        srl_path = tmp / "ca.srl"
        run_openssl(
            openssl_bin,
            [
                "req",
                "-new",
                "-nodes",
                "-newkey",
                "rsa:2048",
                "-keyout",
                str(srv_key),
                "-out",
                str(csr_path),
                "-config",
                str(srv_cnf),
            ],
        )
        run_openssl(
            openssl_bin,
            [
                "x509",
                "-req",
                "-in",
                str(csr_path),
                "-CA",
                str(ca_pem),
                "-CAkey",
                str(ca_key),
                "-CAserial",
                str(srl_path),
                "-CAcreateserial",
                "-out",
                str(srv_pem),
                "-days",
                "825",
                "-sha256",
                "-extensions",
                "v3_req",
                "-extfile",
                str(srv_cnf),
            ],
        )

    meta = {
        "ca_pem": str(ca_pem),
        "server_cert": str(srv_pem),
        "server_key": str(srv_key),
        "subject_hash": hash_new,
        "subject_hash_old": hash_old,
        "capath_files": hash_files,
        "san_domains": SOGOU_REVIVAL_DOMAINS,
        "san_ips": ips,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate local dev TLS certs for Sogou Revival")
    parser.add_argument("--force", action="store_true", help="Regenerate Root CA and leaf cert")
    parser.add_argument("--ip", action="append", default=[], help="Extra SAN IPv4 address")
    args = parser.parse_args()

    meta = ensure_certs(force=args.force, extra_ips=args.ip)
    print(json.dumps(meta, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
