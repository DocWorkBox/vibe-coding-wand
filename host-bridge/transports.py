# -*- coding: utf-8 -*-
"""
Triple-Channel NDJSON Gateway for Vibe Coding Wand Host Bridge.

100% aligned with pen-firmware NDJSON protocol:
1. TCP Server (0.0.0.0:8766) with 16MB StreamReader line limit (handles long Base64 WAV ptt_audio!)
   - Supports USB adb reverse (127.0.0.1), Windows Hotspot (192.168.137.1), and Wi-Fi LAN.
2. UDP Auto-Discovery Responder (0.0.0.0:8767)
   - Replies {"magic":"VIBEWAND_HOST","port":8766} immediately to {"magic":"VIBEWAND_DISCOVER"}.
3. Windows Native Bluetooth RFCOMM Client / Reconnector
   - socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM) Channel 1
   - Automatically connects & exchanges identical NDJSON lines when Wi-Fi/USB is disconnected!
"""

from __future__ import annotations

import asyncio
import json
import queue
import re
import socket
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, Optional

from config import ConfigManager

STREAM_LINE_LIMIT = 16 * 1024 * 1024  # 16 MB for Base64 16kHz WAV frames
MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}([:\-][0-9A-Fa-f]{2}){5}$")


def normalize_bt_mac(mac: str) -> str:
    raw = (mac or "").strip().upper().replace("-", ":")
    return raw if MAC_RE.match(raw) else ""


def _loopback_port_in_use(port: int) -> bool:
    """True if something already accepts connections on 127.0.0.1:<port>."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def _make_listen_socket(host: str, port: int, exclusive: bool) -> Optional[socket.socket]:
    """Create a bound, listening, non-blocking TCP socket.
    On Windows `exclusive=True` uses SO_EXCLUSIVEADDRUSE so nobody can silently share the port."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32":
            if exclusive:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((host, port))
        s.listen(16)
        s.setblocking(False)
        return s
    except OSError:
        s.close()
        return None


def encode_ndjson(payload: Dict[str, Any]) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


@dataclass
class PenSession:
    session_id: str
    transport: str  # "usb" | "wifi" | "bt"
    peer: str
    send_fn: Callable[[bytes], Awaitable[bool]]
    close_fn: Callable[[], None]
    device: str = "TR205"
    battery: int = 100
    mode: str = "code_input"
    bt_mac: str = ""
    connected_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)


class UDPDiscoveryProtocol(asyncio.DatagramProtocol):
    """Responds to {"magic":"VIBEWAND_DISCOVER"} with {"magic":"VIBEWAND_HOST","port":8766}."""

    def __init__(self, tcp_port: int, on_event: Optional[Callable[[str], None]] = None) -> None:
        self.tcp_port = tcp_port
        self.on_event = on_event
        self.transport: Optional[asyncio.DatagramTransport] = None

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport  # type: ignore[assignment]
        sock = transport.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except OSError:
                pass

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        try:
            text = data.decode("utf-8", errors="ignore").strip()
            if not text:
                return
            is_discover = False
            if "VIBEWAND_DISCOVER" in text:
                try:
                    obj = json.loads(text)
                    is_discover = obj.get("magic") == "VIBEWAND_DISCOVER"
                except Exception:
                    is_discover = True
            if is_discover and self.transport is not None:
                reply = json.dumps(
                    {"magic": "VIBEWAND_HOST", "port": self.tcp_port},
                    separators=(",", ":"),
                ).encode("utf-8")
                self.transport.sendto(reply, addr)
                if self.on_event:
                    self.on_event(f"UDP discovery from {addr[0]}:{addr[1]} -> replied port {self.tcp_port}")
        except Exception:
            pass


class UDPMouseProtocol(asyncio.DatagramProtocol):
    """
    Ultra-low-latency UDP 0.0.0.0:8768 optical pen mouse receiver for @pen-mouse:
    {"t":"m","active":true,"dx":int,"dy":int,"lb":0|1|-1,"rb":0|1|-1,"click":"left|right|","wheel":int}
    """

    def __init__(self, on_mouse_packet: Callable[[Dict[str, Any], str], None]) -> None:
        self.on_mouse_packet = on_mouse_packet

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        try:
            # Support single JSON or newline-batched JSON datagrams
            for line in data.decode("utf-8", errors="ignore").splitlines():
                s = line.strip()
                if not s:
                    continue
                pkt = json.loads(s)
                if isinstance(pkt, dict) and (pkt.get("t") == "m" or pkt.get("type") == "mouse"):
                    self.on_mouse_packet(pkt, f"udp:{addr[0]}")
        except Exception:
            pass


class WandTransportGateway:
    """Manages TCP Server, UDP Discovery, and Windows Native Bluetooth RFCOMM Reconnector."""

    def __init__(
        self,
        config: ConfigManager,
        on_pen_message: Callable[[PenSession, Dict[str, Any]], Awaitable[None]],
        on_session_change: Callable[[], Awaitable[None]],
        on_mouse_packet: Optional[Callable[[Dict[str, Any], str], None]] = None,
        on_log: Optional[Callable[[str], None]] = None,
    ) -> None:
        self.config = config
        self.on_pen_message = on_pen_message
        self.on_session_change = on_session_change
        self.on_mouse_packet = on_mouse_packet
        self.on_log = on_log

        self.sessions: Dict[str, PenSession] = {}
        self._tcp_server: Optional[asyncio.AbstractServer] = None
        self._usb_server: Optional[asyncio.AbstractServer] = None
        self.tcp_port: int = 0
        self.usb_host_port: int = 0
        self.port_warnings: list[str] = []
        self._udp_transport: Optional[asyncio.DatagramTransport] = None
        self._mouse_udp_transport: Optional[asyncio.DatagramTransport] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._running = False

        # Bluetooth RFCOMM background worker state
        self._bt_thread: Optional[threading.Thread] = None
        self._bt_stop_evt = threading.Event()
        self._bt_wake_evt = threading.Event()
        self._bt_attempt_done = threading.Event()
        self._bt_force_connect: bool = False
        self._bt_active_mac: str = ""
        self.bt_status: str = "idle"
        self.bt_last_error: str = ""

    def _log(self, msg: str) -> None:
        if self.on_log:
            self.on_log(msg)

    def primary_session(self) -> Optional[PenSession]:
        """Return most recently active pen session (preferring USB/Wi-Fi, then BT)."""
        if not self.sessions:
            return None
        return max(self.sessions.values(), key=lambda s: s.last_seen)

    def has_tcp_session(self) -> bool:
        return any(s.transport in ("usb", "wifi") for s in self.sessions.values())

    def get_bt_session(self) -> Optional[PenSession]:
        bt_sessions = [s for s in self.sessions.values() if s.transport == "bt"]
        if not bt_sessions:
            return None
        return max(bt_sessions, key=lambda s: s.last_seen)

    def has_bt_session(self) -> bool:
        return self.get_bt_session() is not None

    async def send_to_bt(self, payload: Dict[str, Any]) -> bool:
        sess = self.get_bt_session()
        if sess is None:
            return False
        raw = encode_ndjson(payload)
        try:
            return await sess.send_fn(raw)
        except Exception:
            return False

    def send_to_bt_threadsafe(self, payload: Dict[str, Any]) -> bool:
        """Thread-safe non-blocking helper for audio capture thread -> BT RFCOMM session."""
        sess = self.get_bt_session()
        if sess is None or self._loop is None or not self._running:
            return False
        raw = encode_ndjson(payload)
        try:
            asyncio.run_coroutine_threadsafe(sess.send_fn(raw), self._loop)
            return True
        except Exception:
            return False

    def _close_bt_sessions(self) -> int:
        closed = 0
        for sid, sess in list(self.sessions.items()):
            if sess.transport == "bt":
                try:
                    sess.close_fn()
                except Exception:
                    pass
                self.sessions.pop(sid, None)
                closed += 1
        return closed

    async def connect_bt(self, mac: str, channel: int = 1) -> Dict[str, Any]:
        """
        Save BT MAC & channel, attempt best-effort Windows SSP pairing if needed,
        and immediately dial AF_BLUETOOTH RFCOMM (even when Wi-Fi is also active).
        """
        norm = normalize_bt_mac(mac)
        if not norm:
            return {"ok": False, "connected": False, "error": "invalid_mac", "bt_status": self.bt_status}
        ch = max(1, min(30, int(channel or 1)))

        self.config.update({"bt_mac": norm, "bt_channel": ch, "bt_enabled": True})
        self._bt_force_connect = True

        existing = self.get_bt_session()
        if existing is not None and self._bt_active_mac == norm:
            return {
                "ok": True,
                "connected": True,
                "already_connected": True,
                "mac": norm,
                "channel": ch,
                "bt_status": self.bt_status,
            }

        # Close stale BT session if switching target MAC
        if existing is not None:
            self._close_bt_sessions()
            await self.on_session_change()

        # Best-effort Windows SSP/PIN authentication with registered callback (no-op if already paired)
        pair_res: Dict[str, Any] = {}
        try:
            from bt_manager import authenticate_bt_device

            pair_res = await asyncio.to_thread(authenticate_bt_device, norm)
            self._log(
                f"BT auth {norm}: paired={pair_res.get('paired')} method={pair_res.get('method')} "
                f"pin={pair_res.get('pin_code') or '-'} win32={pair_res.get('win32_error')} msg={pair_res.get('message', '')}"
            )
        except Exception as exc:
            pair_res = {
                "ok": False,
                "paired": False,
                "already_paired": False,
                "method": "",
                "pin_code": "",
                "win32_error": -1,
                "message": f"配对调用异常：{exc}",
                "error": str(exc),
            }

        self.bt_last_error = ""
        self._bt_attempt_done.clear()
        self._bt_wake_evt.set()

        # Wait for the RFCOMM worker's immediate attempt (only if worker thread is alive)
        if self._bt_thread is not None and self._bt_thread.is_alive():
            await asyncio.to_thread(self._bt_attempt_done.wait, 7.5)

        connected = self.has_bt_session()
        pin_code = str(pair_res.get("pin_code") or "")
        paired = bool(pair_res.get("paired", False))
        pair_msg = str(pair_res.get("message") or "")

        if connected:
            if pin_code:
                summary_msg = f"已连接蓝牙 RFCOMM（PIN {pin_code} 确认通过）"
            elif pair_res.get("already_paired"):
                summary_msg = "已连接蓝牙 RFCOMM（已配对设备）"
            else:
                summary_msg = "已连接蓝牙 RFCOMM"
            err_msg = ""
        else:
            rfcomm_err = self.bt_last_error or "RFCOMM 通道 1 连接失败"
            if not paired and pair_msg:
                summary_msg = f"{pair_msg}；RFCOMM：{rfcomm_err}"
            else:
                summary_msg = f"已配对但 RFCOMM 连接失败：{rfcomm_err}"
            err_msg = summary_msg

        return {
            "ok": connected,
            "connected": connected,
            "mac": norm,
            "channel": ch,
            "bt_status": self.bt_status,
            "paired": paired,
            "already_paired": bool(pair_res.get("already_paired", False)),
            "method": str(pair_res.get("method") or ""),
            "pin_code": pin_code,
            "win32_error": pair_res.get("win32_error"),
            "message": summary_msg,
            "error": err_msg,
            "pairing": pair_res,
        }

    async def disconnect_bt(self) -> Dict[str, Any]:
        """Disconnect active Bluetooth RFCOMM session and disable auto-reconnect until re-enabled."""
        self._bt_force_connect = False
        self.config.update({"bt_enabled": False})
        closed = self._close_bt_sessions()
        self._bt_active_mac = ""
        self.bt_status = "disconnected"
        self.bt_last_error = ""
        self._bt_wake_evt.set()
        if closed:
            await self.on_session_change()
        return {
            "ok": True,
            "connected": False,
            "closed_sessions": closed,
            "bt_status": self.bt_status,
        }

    async def start(
        self,
        tcp_host: Optional[str] = None,
        tcp_port: Optional[int] = None,
        udp_host: Optional[str] = None,
        udp_port: Optional[int] = None,
        mouse_udp_host: Optional[str] = None,
        mouse_udp_port: Optional[int] = None,
    ) -> None:
        self._loop = asyncio.get_running_loop()
        self._running = True

        t_host = tcp_host or str(self.config.get("tcp_host", "0.0.0.0"))
        t_port = int(tcp_port if tcp_port is not None else self.config.get("tcp_port", 8766))
        u_host = udp_host or str(self.config.get("udp_host", "0.0.0.0"))
        u_port = int(udp_port if udp_port is not None else self.config.get("udp_port", 8767))
        m_host = mouse_udp_host or str(self.config.get("mouse_udp_host", "0.0.0.0"))
        m_port = int(mouse_udp_port if mouse_udp_port is not None else self.config.get("mouse_udp_port", 8768))

        # 0. Detect foreign program already listening on 127.0.0.1:<t_port> (would hijack adb reverse loopback)
        self.port_warnings.clear()
        foreign = await asyncio.to_thread(_loopback_port_in_use, t_port)
        cfg_usb = int(self.config.get("usb_host_port", t_port) or t_port)
        usb_port = cfg_usb
        if foreign:
            msg = (
                f"127.0.0.1:{t_port} is already used by another program; "
                f"USB adb reverse would be hijacked"
            )
            if usb_port == t_port:
                usb_port = 18766
            msg += f" -> USB channel moved to 127.0.0.1:{usb_port}"
            self.port_warnings.append(msg)
            self._log("WARNING: " + msg)
        self.usb_host_port = usb_port

        # 1. Start TCP NDJSON Server (:8766) with exclusive bind (no silent sharing on Windows)
        sock = _make_listen_socket(t_host, t_port, exclusive=True)
        if sock is None:
            sock = _make_listen_socket(t_host, t_port, exclusive=False)
            if sock is not None:
                self.port_warnings.append(
                    f"Could not exclusively bind {t_host}:{t_port}; fell back to shared bind"
                )
        if sock is None:
            raise OSError(f"Cannot bind TCP {t_host}:{t_port}")
        self._tcp_server = await asyncio.start_server(
            self._handle_tcp_client, sock=sock, limit=STREAM_LINE_LIMIT
        )
        actual_tcp_port = sock.getsockname()[1]
        self.tcp_port = actual_tcp_port

        # 1b. Extra dedicated loopback listener for USB adb reverse when usb_host_port differs
        if usb_port != actual_tcp_port:
            usb_sock = None
            candidate_ports = [usb_port] + [p for p in range(18766, 18776) if p != usb_port]
            for cand_port in candidate_ports:
                usb_sock = _make_listen_socket("127.0.0.1", cand_port, exclusive=True)
                if usb_sock is not None:
                    usb_port = cand_port
                    self.usb_host_port = cand_port
                    break
            if usb_sock is not None:
                self._usb_server = await asyncio.start_server(
                    self._handle_tcp_client, sock=usb_sock, limit=STREAM_LINE_LIMIT
                )
                self._log(f"USB loopback listener ready on 127.0.0.1:{usb_port}")
            else:
                self.port_warnings.append(f"Cannot bind USB loopback 127.0.0.1:{usb_port}")
                self.usb_host_port = actual_tcp_port

        # 2. Start UDP Auto-Discovery Responder (:8767)
        try:
            transport, _proto = await self._loop.create_datagram_endpoint(
                lambda: UDPDiscoveryProtocol(actual_tcp_port, on_event=self._log),
                local_addr=(u_host, u_port),
            )
            self._udp_transport = transport  # type: ignore[assignment]
        except Exception as exc:
            self._log(f"UDP discovery bind warning ({u_host}:{u_port}): {exc}")

        # 2b. Start Ultra-Low-Latency Optical Pen Mouse UDP Receiver (:8768)
        if self.on_mouse_packet is not None:
            try:
                m_transport, _m_proto = await self._loop.create_datagram_endpoint(
                    lambda: UDPMouseProtocol(self.on_mouse_packet),
                    local_addr=(m_host, m_port),
                )
                self._mouse_udp_transport = m_transport  # type: ignore[assignment]
            except Exception as exc:
                self._log(f"UDP mouse receiver bind warning ({m_host}:{m_port}): {exc}")

        # 3. Start Windows Native Bluetooth RFCOMM Reconnector Thread
        self._bt_stop_evt.clear()
        self._bt_wake_evt.clear()
        self._bt_thread = threading.Thread(
            target=self._bt_rfcomm_worker,
            name="vibewand-bt-rfcomm",
            daemon=True,
        )
        self._bt_thread.start()

    async def stop(self) -> None:
        self._running = False
        self._bt_stop_evt.set()
        self._bt_wake_evt.set()

        for sess in list(self.sessions.values()):
            try:
                sess.close_fn()
            except Exception:
                pass
        self.sessions.clear()

        if self._mouse_udp_transport is not None:
            self._mouse_udp_transport.close()
            self._mouse_udp_transport = None

        if self._udp_transport is not None:
            self._udp_transport.close()
            self._udp_transport = None

        for attr in ("_tcp_server", "_usb_server"):
            srv = getattr(self, attr)
            if srv is not None:
                srv.close()
                try:
                    await srv.wait_closed()
                except Exception:
                    pass
                setattr(self, attr, None)

    async def broadcast(self, payload: Dict[str, Any]) -> int:
        """Send an NDJSON line to all connected pen sessions. Returns number of deliveries."""
        if not self.sessions:
            return 0
        raw = encode_ndjson(payload)
        delivered = 0
        stale_ids = []
        for sid, sess in list(self.sessions.items()):
            try:
                ok = await sess.send_fn(raw)
                if ok:
                    delivered += 1
                else:
                    stale_ids.append(sid)
            except Exception:
                stale_ids.append(sid)

        for sid in stale_ids:
            self.sessions.pop(sid, None)
        if stale_ids:
            await self.on_session_change()
        return delivered

    async def _handle_tcp_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        peer_info = writer.get_extra_info("peername")
        peer_ip = str(peer_info[0]) if peer_info else "unknown"
        peer_port = int(peer_info[1]) if (peer_info and len(peer_info) > 1) else 0
        peer_str = f"{peer_ip}:{peer_port}"

        # Infer default transport from peer IP (127.0.0.1 == USB adb reverse!)
        inferred_transport = "usb" if peer_ip in ("127.0.0.1", "::1") else "wifi"
        session_id = f"tcp-{uuid.uuid4().hex[:8]}"
        write_lock = asyncio.Lock()

        async def _tcp_send(raw: bytes) -> bool:
            if writer.is_closing():
                return False
            async with write_lock:
                try:
                    writer.write(raw)
                    await writer.drain()
                    return True
                except Exception:
                    return False

        def _tcp_close() -> None:
            try:
                writer.close()
            except Exception:
                pass

        sess = PenSession(
            session_id=session_id,
            transport=inferred_transport,
            peer=peer_str,
            send_fn=_tcp_send,
            close_fn=_tcp_close,
        )
        self.sessions[session_id] = sess
        self._log(f"Pen TCP connected ({inferred_transport.upper()}) from {peer_str}")
        await self.on_session_change()

        try:
            while self._running:
                line = await reader.readline()
                if not line:
                    break
                sess.last_seen = time.time()
                text = line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    self._log(f"Invalid NDJSON from {peer_str}: {text[:120]}")
                    continue
                if isinstance(msg, dict):
                    # Refine transport label on hello while respecting 127.0.0.1 USB rule
                    if msg.get("type") == "hello":
                        reported = str(msg.get("transport", "")).lower()
                        if peer_ip in ("127.0.0.1", "::1") and reported != "bt":
                            sess.transport = "usb"
                        elif reported in ("usb", "wifi", "bt"):
                            sess.transport = reported
                    await self.on_pen_message(sess, msg)
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            pass
        except asyncio.LimitOverrunError:
            self._log(f"NDJSON frame exceeded {STREAM_LINE_LIMIT} bytes from {peer_str}")
        except Exception as exc:
            self._log(f"TCP client {peer_str} error: {exc}")
        finally:
            self.sessions.pop(session_id, None)
            _tcp_close()
            self._log(f"Pen TCP disconnected: {peer_str}")
            await self.on_session_change()

    def _bt_rfcomm_worker(self) -> None:
        """
        Windows Native Bluetooth RFCOMM Client/Reconnector (Channel 1).
        Uses socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM).
        """
        af_bt = getattr(socket, "AF_BLUETOOTH", None)
        proto_rfcomm = getattr(socket, "BTPROTO_RFCOMM", None)
        if af_bt is None or proto_rfcomm is None:
            self.bt_status = "unsupported_os"
            return

        backoff = 2.0
        while not self._bt_stop_evt.is_set():
            self._bt_wake_evt.clear()
            bt_enabled = bool(self.config.get("bt_enabled", True))
            bt_mac = normalize_bt_mac(str(self.config.get("bt_mac", "")))
            bt_channel = int(self.config.get("bt_channel", 1) or 1)

            if not bt_enabled or not bt_mac:
                self.bt_status = "standby_unconfigured" if not bt_mac else "disabled"
                self._bt_attempt_done.set()
                self._bt_wake_evt.wait(2.0)
                continue

            # When USB or Wi-Fi is active, stay in warm standby UNLESS user explicitly requested BT connect
            if self.has_tcp_session() and not self._bt_force_connect:
                self.bt_status = "standby_tcp_active"
                self._bt_wake_evt.wait(2.5)
                continue

            self.bt_status = f"connecting:{bt_mac}:ch{bt_channel}"
            sock: Optional[socket.socket] = None
            session_id = f"bt-{uuid.uuid4().hex[:8]}"
            send_q: "queue.Queue[Optional[bytes]]" = queue.Queue()

            try:
                sock = socket.socket(af_bt, socket.SOCK_STREAM, proto_rfcomm)
                sock.settimeout(6.0)
                sock.connect((bt_mac, bt_channel))
                sock.settimeout(1.0)
                backoff = 2.0
                self._bt_active_mac = bt_mac
                self.bt_status = f"connected:{bt_mac}"
                self.bt_last_error = ""

                def _close_bt() -> None:
                    send_q.put(None)
                    if sock is not None:
                        try:
                            sock.close()
                        except Exception:
                            pass

                async def _bt_send(raw: bytes) -> bool:
                    send_q.put(raw)
                    return True

                sess = PenSession(
                    session_id=session_id,
                    transport="bt",
                    peer=f"bt://{bt_mac}:{bt_channel}",
                    send_fn=_bt_send,
                    close_fn=_close_bt,
                    bt_mac=bt_mac,
                )

                # Writer helper thread for full-duplex RFCOMM socket
                def _bt_writer(s: socket.socket) -> None:
                    while not self._bt_stop_evt.is_set():
                        item = send_q.get()
                        if item is None:
                            break
                        try:
                            s.sendall(item)
                        except OSError:
                            break

                writer_thread = threading.Thread(
                    target=_bt_writer, args=(sock,), daemon=True
                )
                writer_thread.start()

                if self._loop is not None:
                    self.sessions[session_id] = sess
                    self._log(f"Pen Bluetooth RFCOMM connected: {bt_mac} ch {bt_channel}")
                    asyncio.run_coroutine_threadsafe(self.on_session_change(), self._loop)
                self._bt_attempt_done.set()

                recv_buf = bytearray()
                while not self._bt_stop_evt.is_set():
                    if not bool(self.config.get("bt_enabled", True)):
                        break
                    try:
                        chunk = sock.recv(65536)
                        if not chunk:
                            break
                        recv_buf.extend(chunk)
                        if len(recv_buf) > STREAM_LINE_LIMIT:
                            recv_buf.clear()
                            continue
                        while b"\n" in recv_buf:
                            nl_idx = recv_buf.index(b"\n")
                            raw_line = bytes(recv_buf[:nl_idx])
                            del recv_buf[: nl_idx + 1]
                            sess.last_seen = time.time()
                            text = raw_line.decode("utf-8", errors="replace").strip()
                            if not text:
                                continue
                            try:
                                msg = json.loads(text)
                            except json.JSONDecodeError:
                                continue
                            if isinstance(msg, dict) and self._loop is not None:
                                msg.setdefault("transport", "bt")
                                fut = asyncio.run_coroutine_threadsafe(
                                    self.on_pen_message(sess, msg), self._loop
                                )
                                try:
                                    fut.result(timeout=30.0)
                                except Exception:
                                    pass
                    except socket.timeout:
                        continue
                    except OSError:
                        break
            except Exception as exc:
                self.bt_last_error = str(exc)
                self.bt_status = "reconnecting"
                self._bt_attempt_done.set()
            finally:
                send_q.put(None)
                if sock is not None:
                    try:
                        sock.close()
                    except Exception:
                        pass
                self._bt_active_mac = ""
                if session_id in self.sessions:
                    self.sessions.pop(session_id, None)
                    self._log(f"Pen Bluetooth RFCOMM disconnected: {bt_mac}")
                    if self._loop is not None and self._running:
                        asyncio.run_coroutine_threadsafe(self.on_session_change(), self._loop)

            if self._bt_wake_evt.wait(backoff):
                backoff = 2.0
            else:
                backoff = min(10.0, backoff * 1.5)
