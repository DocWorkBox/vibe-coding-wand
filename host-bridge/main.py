# -*- coding: utf-8 -*-
"""
CLI Entry Point for Vibe Coding Wand Host Bridge Daemon.

Run with:
    python -X utf8 -u main.py
"""

from __future__ import annotations

import argparse
import sys
import webbrowser
import threading
import time

import uvicorn

from config import ConfigManager
from server import HostBridgeService, create_app


def _ensure_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass


def main() -> None:
    _ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="Vibe Coding Wand — Windows Host Bridge")
    parser.add_argument("--http-host", default=None, help="FastAPI HTTP bind host (default 127.0.0.1)")
    parser.add_argument("--http-port", type=int, default=None, help="FastAPI HTTP port (default 8765)")
    parser.add_argument("--tcp-port", type=int, default=None, help="Pen NDJSON TCP port (default 8766)")
    parser.add_argument("--udp-port", type=int, default=None, help="UDP discovery port (default 8767)")
    parser.add_argument("--mouse-port", type=int, default=None, help="Optical mouse UDP port (default 8768)")
    parser.add_argument("--dry-run-input", action="store_true", help="Do not inject real Win32 keystrokes/mouse")
    parser.add_argument("--open-browser", action="store_true", help="Open Web Console in default browser")
    parser.add_argument("--with-sogou-revival", action="store_true", help="Auto-start Sogou Revival server if available")
    args = parser.parse_args()

    cfg = ConfigManager()
    http_host = args.http_host or str(cfg.get("http_host", "127.0.0.1"))
    http_port = int(args.http_port or cfg.get("http_port", 8765))
    tcp_port = int(args.tcp_port or cfg.get("tcp_port", 8766))
    udp_port = int(args.udp_port or cfg.get("udp_port", 8767))
    mouse_port = int(args.mouse_port or cfg.get("mouse_udp_port", 8768))

    svc = HostBridgeService(
        config=cfg,
        tcp_port=tcp_port,
        udp_port=udp_port,
        mouse_udp_port=mouse_port,
        dry_run_input=args.dry_run_input,
    )
    if args.with_sogou_revival:
        svc.start_sogou_revival()

    app = create_app(service=svc)

    print(
        f"[VibeWand Host Bridge] HTTP Console: http://{http_host}:{http_port} | "
        f"Pen TCP: 0.0.0.0:{tcp_port} | UDP Discovery: 0.0.0.0:{udp_port} | "
        f"UDP Mouse: 0.0.0.0:{mouse_port} | BT RFCOMM: Ch {cfg.get('bt_channel', 1)}"
    )

    if args.open_browser:
        def _open() -> None:
            time.sleep(1.2)
            webbrowser.open(f"http://127.0.0.1:{http_port}")
        threading.Thread(target=_open, daemon=True).start()

    uv_config = uvicorn.Config(app, host=http_host, port=http_port, log_level="info")
    uv_server = uvicorn.Server(uv_config)
    svc._uvicorn_server = uv_server
    uv_server.run()


if __name__ == "__main__":
    main()
