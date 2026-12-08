# -*- coding: utf-8 -*-
"""
FastAPI Control Plane & Bridge Orchestrator for Vibe Coding Wand Host Bridge (127.0.0.1:8765).

Integrates:
- Triple-channel NDJSON Pen Gateway (TCP :8766, UDP :8767, Bluetooth RFCOMM Ch 1)
- Dual-mode Voice Engine (code_input Win32 global cursor typing + agent_chat real-time Q&A)
- Antigravity Hooks HTTP API (/api/status, /api/state, /api/approval)
- Real-time Browser Web Console (GET / + WebSocket /ws/console)
- Sogou Stock Firmware AI/Translation Revival companion process manager
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import os
import socket
import subprocess
import sys
import time
import uuid
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

import httpx
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from agent_engine import AgentChatEngine
from asr_engine import ASREngine
from audio_stream import WandAudioStreamer
from bt_manager import scan_bluetooth_devices
from config import (
    BASE_DIR,
    DEFAULT_CONFIG,
    ConfigManager,
    calibrate_quota_file,
    persist_ls_session_to_quota_file,
    persist_recent_conversations_to_quota_file,
    read_quota_file,
)
from transports import PenSession, WandTransportGateway, normalize_bt_mac
from tts_engine import TTS_VOICE_PRESETS, TTSEngine, clamp_speaker_volume
from win_input import (
    PenMouseSmoother,
    click_antigravity_delete_queued_msg,
    click_antigravity_pc_approval,
    click_antigravity_send_queued_now,
    ensure_antigravity_chat_input_focused,
    focus_antigravity_window,
    get_active_antigravity_conversation_title,
    get_antigravity_queued_message_info,
    get_desktop_info,
    has_antigravity_queued_messages,
    inject_pen_mouse_packet,
    inspect_antigravity_pc_approval,
    parse_hotkey_vks,
    send_hotkey,
    switch_antigravity_conversation,
    toggle_antigravity_voice_mode,
    type_text_at_cursor,
)

# Baseline orientation built into updated penmoused (#105): host applies delta transforms only!
PEN_MOUSE_BASELINE_SWAP_XY = True
PEN_MOUSE_BASELINE_INVERT_X = False
PEN_MOUSE_BASELINE_INVERT_Y = True

STATIC_INDEX_PATH = BASE_DIR / "static" / "index.html"


# -------------------- Pydantic Request Schemas --------------------


class StatePushRequest(BaseModel):
    status: Optional[str] = None
    model: Optional[str] = None
    quota_pct: Optional[int] = None
    quota_label: Optional[str] = None
    focus: Optional[str] = None
    last_text: Optional[str] = None
    speak: Optional[str] = None
    ls_address: Optional[str] = None
    csrf_token: Optional[str] = None
    project_id: Optional[str] = None
    conversation_id: Optional[str] = None
    conversation_title: Optional[str] = None
    real_quotas: Optional[List[Dict[str, Any]]] = None
    reply_summary: str = ""
    termination_reason: str = ""


class ApprovalRequestModel(BaseModel):
    id: Optional[str] = None
    tool: str = "run_command"
    summary: str = ""
    command: str = ""
    timeout: float = Field(default=45.0, ge=1.0, le=300.0)
    speak: Optional[str] = None
    force_console: bool = False


class ApprovalResolveModel(BaseModel):
    decision: str = Field(..., pattern="^(allow|deny|ask)$")
    reason: Optional[str] = None


class QuotaCalibrateModel(BaseModel):
    quota_pct: int = Field(..., ge=0, le=100)


class TTSTestModel(BaseModel):
    text: str
    mode: Optional[str] = None  # "pen_offline" | "host_edgetts"
    voice: Optional[str] = None


class PTTTestModel(BaseModel):
    mode: str = "code_input"  # "code_input" | "agent_chat"
    audio_b64: Optional[str] = None
    text: Optional[str] = None
    dry_run_input: bool = False


class BTConnectModel(BaseModel):
    mac: str
    channel: int = Field(default=1, ge=1, le=30)


@dataclass
class PendingApproval:
    req_id: str
    tool: str
    summary: str
    command: str
    timeout: float
    created_at: float
    future: asyncio.Future
    speak: str = ""
    source_kind: str = "hook"  # "hook" | "pc_uia"
    fingerprint: str = ""

    def to_public_dict(self) -> Dict[str, Any]:
        remaining = max(0.0, round(self.timeout - (time.time() - self.created_at), 1))
        return {
            "id": self.req_id,
            "tool": self.tool,
            "summary": self.summary,
            "command": self.command,
            "timeout": self.timeout,
            "remaining_s": remaining,
            "created_at": self.created_at,
            "source_kind": self.source_kind,
        }


# -------------------- Core Bridge Service --------------------


class HostBridgeService:
    def __init__(
        self,
        config: Optional[ConfigManager] = None,
        tcp_port: Optional[int] = None,
        udp_port: Optional[int] = None,
        mouse_udp_port: Optional[int] = None,
        dry_run_input: bool = False,
        enable_adb: bool = True,
    ) -> None:
        self.enable_adb = enable_adb
        self.config = config or ConfigManager()
        self.tcp_port_override = tcp_port
        self.udp_port_override = udp_port
        self.mouse_udp_port_override = mouse_udp_port
        self.dry_run_input = dry_run_input

        self.asr = ASREngine(self.config)
        self.agent = AgentChatEngine(self.config)
        self.tts = TTSEngine(self.config)
        self.audio_streamer = WandAudioStreamer(
            udp_port=int(self.config.get("audio_stream_udp_port", 8769) or 8769),
            on_log=self.log_event,
        )
        self.gateway = WandTransportGateway(
            config=self.config,
            on_pen_message=self.handle_pen_message,
            on_session_change=self._on_session_change,
            on_mouse_packet=self.handle_mouse_packet,
            on_log=self.log_event,
        )

        # Initialize HUD state from shared ~/.gemini/vibewand_quota.json if present
        q_init = read_quota_file()
        init_pct = int(
            q_init.get("quota_pct")
            if q_init.get("quota_pct") is not None
            else self.config.get("quota_calibrated_pct", 85)
        )
        init_label = str(q_init.get("quota_label") or f"余量 {init_pct}% · 今日 0 轮")
        init_model = str(
            (q_init.get("agy_session") or {}).get("last_model") or "gemini-2.5-pro"
        )

        self.hud_state: Dict[str, Any] = {
            "status": "idle",
            "model": init_model,
            "quota_pct": init_pct,
            "quota_label": init_label,
            "focus": "Vibe Coding 魔棒就绪",
            "last_text": "按住音量+写码 · 按住音量-对话",
            "queued_text": "",
            "conversation_title": "",
            "speak": "",
        }
        self._pre_listen_status: str = "idle"
        self._pre_listen_focus: str = "待命"
        self._agy_task_focus: str = "待命"
        self._agy_busy: bool = False

        self.device_name: str = "TR205"
        self.battery: int = 100
        self.wand_mode: str = "code_input"
        self.pen_bt_mac: str = ""

        # Freshest in-memory Antigravity LS credentials received from POST /api/state or /api/config
        self._latest_state_ls_address: str = ""
        self._latest_state_csrf_token: str = ""
        self._active_ls_address: str = ""
        self._active_csrf_token: str = ""

        # Optical Pen Mouse telemetry & One-Euro sub-pixel smoother (UDP :8768 + TCP/BT fallback)
        self.mouse_active: bool = False
        self.mouse_packets_rx: int = 0
        self.mouse_packets_deduped: int = 0
        self.mouse_last_ts: float = 0.0
        self._mouse_last_udp_ts: float = 0.0
        self._mouse_max_seq: int = 0
        self._mouse_last_src_kind: str = ""
        self.mouse_last_source: str = ""
        self.mouse_last_event: Dict[str, Any] = {}
        self.mouse_smoother = PenMouseSmoother()

        self.pending_approvals: Dict[str, PendingApproval] = {}
        self.voice_history: Deque[Dict[str, Any]] = deque(maxlen=80)
        self.approval_history: Deque[Dict[str, Any]] = deque(maxlen=60)
        self.event_logs: Deque[Dict[str, Any]] = deque(maxlen=120)
        self.console_ws: Set[WebSocket] = set()

        self.real_quotas: List[Dict[str, Any]] = []
        self.real_quota_updated_at: float = 0.0
        self.real_quota_error: str = ""
        self.ls_stale: bool = False
        self.conversations_cache: List[Dict[str, Any]] = self._load_persisted_recent_conversations(q_init)
        self.conversations_updated_at: float = float(q_init.get("recent_conversations_updated_at") or 0.0)

        # One-shot Antigravity voice reply latch (volume- initiated chat -> Stop Hook speaks real reply once)
        self.pending_voice_reply_until: float = 0.0
        self.pending_voice_query: str = ""
        self._pending_voice_record_id: str = ""
        self._last_complete_notify_ts: float = 0.0

        # Interactive desktop check (WinSta0\Default vs sandbox isolated desktop exebox-*)
        desk_info = get_desktop_info()
        self.desktop_name: str = str(desk_info.get("desktop") or "unknown")
        self.desktop_isolated: bool = not bool(desk_info.get("interactive_desktop", False))
        self._uvicorn_server: Any = None

        self._sogou_proc: Optional[subprocess.Popen] = None
        self._adb_task: Optional[asyncio.Task] = None
        self._quota_poll_task: Optional[asyncio.Task] = None
        self._queued_watch_task: Optional[asyncio.Task] = None
        self._conv_watch_task: Optional[asyncio.Task] = None
        self._conv_list_task: Optional[asyncio.Task] = None
        self._pc_approval_watch_task: Optional[asyncio.Task] = None
        self._dismissed_pc_approval_fp: Tuple[str, float] = ("", 0.0)
        self._pc_approval_prev_status: str = "idle"

    def log_event(self, message: str) -> None:
        entry = {
            "ts": time.strftime("%H:%M:%S"),
            "epoch": round(time.time(), 3),
            "message": message,
        }
        self.event_logs.appendleft(entry)
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.broadcast_console({"type": "log", "entry": entry}))
        except RuntimeError:
            pass

    def is_wand_connected(self) -> bool:
        return self.gateway.primary_session() is not None

    def get_status_snapshot(self) -> Dict[str, Any]:
        sess = self.gateway.primary_session()
        connected = sess is not None
        transport = sess.transport if sess else "offline"
        peer = sess.peer if sess else ""
        if sess:
            self.device_name = sess.device
            self.battery = sess.battery
            self.wand_mode = sess.mode

        q_data = read_quota_file()
        cal_obj = q_data.get("calibration") if isinstance(q_data.get("calibration"), dict) else {}
        cal_pct = int(
            round(
                float(
                    cal_obj.get("base_pct")
                    if cal_obj.get("base_pct") is not None
                    else self.config.get("quota_calibrated_pct", 85)
                )
            )
        )
        cal_ts = float(
            cal_obj.get("calibrated_at_ts")
            or self.config.get("quota_calibrated_at_ts", 0.0)
            or 0.0
        )

        # Keep quota_pct fresh from shared quota file ONLY when live GetUserStatus hasn't superseded it
        if not self.real_quotas:
            if isinstance(q_data.get("quota_pct"), (int, float)):
                self.hud_state["quota_pct"] = int(q_data["quota_pct"])
            if isinstance(q_data.get("quota_label"), str) and q_data["quota_label"]:
                self.hud_state["quota_label"] = q_data["quota_label"]

        revival_script = Path(str(self.config.get("sogou_revival_script", "")))
        revival_running = self._sogou_proc is not None and self._sogou_proc.poll() is None

        last_asr_ms = (
            self.voice_history[0].get("asr_latency_ms")
            if self.voice_history
            else None
        )

        return {
            "ok": True,
            "connected": connected,
            "online": connected,
            "wand_online": connected,
            "transport": transport,
            "peer": peer,
            "sessions_count": len(self.gateway.sessions),
            "device": self.device_name,
            "battery": self.battery,
            "mode": self.wand_mode,
            "approve_all_commands": bool(self.config.get("approve_all_commands", False)),
            "auto_speak_on_stop": bool(self.config.get("auto_speak_on_stop", False)),
            "notify_on_complete": self.get_notify_on_complete(),
            "notify_on_approval": self.get_notify_on_approval(),
            "desktop_name": self.desktop_name,
            "desktop_isolated": self.desktop_isolated,
            "pending_voice_reply": self.pending_voice_reply_until > time.time(),
            "offline_approval_fallback": str(self.config.get("offline_approval_fallback", "ask")),
            "calibrated_quota_pct": cal_pct,
            "calibrated_at_ts": cal_ts,
            "state": dict(self.hud_state),
            "real_quotas": list(self.real_quotas),
            "real_quota_updated_at": self.real_quota_updated_at,
            "ls_stale": self.ls_stale,
            "ls_error": self.real_quota_error,
            "quota": {
                "quota_pct": self.hud_state["quota_pct"],
                "quota_label": self.hud_state["quota_label"],
                "source": "antigravity_live" if self.real_quotas else "local_cache",
                "real_quotas": list(self.real_quotas),
                "real_quota_updated_at": self.real_quota_updated_at,
                "calibrated_pct": cal_pct,
                "calibrated_at_ts": cal_ts,
                "daily": q_data.get("daily", {}),
                "window_5h": q_data.get("window_5h", {}),
            },
            "pending_approvals": [
                p.to_public_dict() for p in self.pending_approvals.values()
            ],
            "asr_ready": self.asr.ready,
            "asr_backend": self.asr.active_backend,
            "asr_engine": str(self.config.get("asr_engine", "auto")),
            "asr_polish_llm": bool(self.config.get("asr_polish_llm", False)),
            "last_asr_latency_ms": last_asr_ms,
            "tts_mode": str(self.config.get("tts_mode", "pen_offline")),
            "edge_tts_voice": str(self.config.get("edge_tts_voice", "zh-CN-XiaoyiNeural")),
            "speaker_volume": self.get_speaker_volume(),
            "vol_down_mode": self.get_vol_down_mode(),
            "audio_stream_enabled": bool(self.config.get("audio_stream_enabled", False)),
            "audio_stream_auto_on_voice_mode": bool(
                self.config.get("audio_stream_auto_on_voice_mode", True)
            ),
            "audio_stream_device": str(self.config.get("audio_stream_device", "default")),
            "audio_stream": {
                **self.audio_streamer.get_status(refresh_devices=False),
                "enabled": bool(self.config.get("audio_stream_enabled", False)),
                "auto_on_voice_mode": bool(
                    self.config.get("audio_stream_auto_on_voice_mode", True)
                ),
                "configured_device": str(self.config.get("audio_stream_device", "default")),
            },
            "tts_presets": TTS_VOICE_PRESETS,
            "auto_enter": bool(self.config.get("auto_enter", False)),
            "chat_turns_in_memory": len(self.agent.history) // 2,
            "mouse": {
                "enabled": bool(self.config.get("mouse_enabled", True)),
                "sensitivity": float(self.config.get("mouse_sensitivity", 1.0)),
                "dpi": int(self.config.get("mouse_dpi", 1200) or 1200),
                "swap_xy": bool(self.config.get("mouse_swap_xy", True)),
                "invert_x": bool(self.config.get("mouse_invert_x", True)),
                "invert_y": bool(self.config.get("mouse_invert_y", False)),
                "led_brightness": int(self.config.get("mouse_led_brightness", 210) or 210),
                "active": self.mouse_active and (time.time() - self.mouse_last_ts < 3.0),
                "packets_rx": self.mouse_packets_rx,
                "packets_deduped": self.mouse_packets_deduped,
                "last_source": self.mouse_last_source,
                "udp_port": int(self.mouse_udp_port_override or self.config.get("mouse_udp_port", 8768)),
            },
            "key_bindings": self.get_key_bindings(),
            "bt_status": self.gateway.bt_status,
            "bt_connected": self.gateway.has_bt_session(),
            "bt_voice_mode_audio": bool(self.config.get("bt_voice_mode_audio", True)),
            "pen_bt_mac": self.get_known_pen_bt_mac(),
            "quota_groups": self.build_quota_groups(),
            "conversations": self.get_pen_conversations(),
            "ports": {
                "http": int(self.config.get("http_port", 8765)),
                "tcp": self.gateway.tcp_port or int(self.config.get("tcp_port", 8766)),
                "usb_host_port": self.gateway.usb_host_port or int(self.config.get("tcp_port", 8766)),
                "usb_device_port": int(self.config.get("tcp_port", 8766)),
                "warnings": list(self.gateway.port_warnings),
            },
            "bt_mac": str(self.config.get("bt_mac", "")),
            "sogou_revival": {
                "script_exists": revival_script.exists(),
                "script_path": str(revival_script),
                "running": revival_running,
                "pid": self._sogou_proc.pid if revival_running and self._sogou_proc else None,
            },
        }

    async def start(self) -> None:
        await self.gateway.start(
            tcp_port=self.tcp_port_override,
            udp_port=self.udp_port_override,
            mouse_udp_port=self.mouse_udp_port_override,
        )
        self.log_event("Gateway started (TCP :8766 / UDP Discovery :8767 / UDP Mouse :8768 / BT RFCOMM)")

        # Background warmup of ASR so server port binds immediately
        asyncio.create_task(self._warmup_asr_bg())

        # Optional ADB reverse auto-setup when USB cable is plugged in
        if self.enable_adb and self.config.get("auto_adb_reverse", True):
            self._adb_task = asyncio.create_task(self._auto_adb_reverse_loop())

        # Live Antigravity real quota polling (every 10s)
        self._quota_poll_task = asyncio.create_task(self._real_quota_poll_loop())
        # Queued Messages auto-hide watcher (idle = 0 cost; probes UIA only when queued_text is non-empty)
        self._queued_watch_task = asyncio.create_task(self._queued_messages_watch_loop())
        # Zero-lag active Antigravity conversation title poller (0.25s pure Win32 GetWindowTextW)
        self._conv_watch_task = asyncio.create_task(self._active_conversation_watch_loop())
        # Active Antigravity conversation list refresher (every 10s)
        self._conv_list_task = asyncio.create_task(self._conversations_poll_loop())
        # 1:1 PC Antigravity Approval Card Mirror (every 1.2s when running/approval)
        self._pc_approval_watch_task = asyncio.create_task(self._pc_approval_watch_loop())

    async def stop(self) -> None:
        for t in (
            self._adb_task,
            self._quota_poll_task,
            self._queued_watch_task,
            self._conv_watch_task,
            self._conv_list_task,
            self._pc_approval_watch_task,
        ):
            if t is not None:
                t.cancel()
        for pa in list(self.pending_approvals.values()):
            if not pa.future.done():
                pa.future.set_result({"decision": "ask", "reason": "Server shutting down", "source": "shutdown"})
        self.pending_approvals.clear()
        self.audio_streamer.stop()
        self.stop_sogou_revival()
        await self.gateway.stop()

    async def _warmup_asr_bg(self) -> None:
        backend = await asyncio.to_thread(self.asr.warmup)
        self.log_event(f"Local ASR engine warmed up: {backend}")
        await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})

    @staticmethod
    def _format_reset_bj_hhmm(reset_iso: str) -> str:
        """Convert RFC3339 UTC resetTime (e.g. '2026-12-06T17:47:40Z') to Beijing Time HH:MM."""
        raw = (reset_iso or "").strip()
        if not raw:
            return ""
        try:
            norm = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            parsed = dt.datetime.fromisoformat(norm)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=dt.timezone.utc)
            bj = parsed.astimezone(dt.timezone(dt.timedelta(hours=8)))
            return bj.strftime("%H:%M")
        except Exception:
            return ""

    @staticmethod
    def _match_model_quota(
        quotas: List[Dict[str, Any]], active_model: str
    ) -> Optional[Dict[str, Any]]:
        """Match current active model name to the closest clientModelConfigs entry."""
        if not quotas:
            return None
        import re

        def _norm(s: str) -> str:
            return re.sub(r"[^a-z0-9]+", "", (s or "").lower())

        target = (active_model or "").strip().lower()
        target_norm = _norm(target)
        if target and target != "auto":
            # 1. Exact raw or alphanumeric-normalized match (e.g. 'gemini-4-neon-high' == 'Gemini 4 Neon (High)')
            for q in quotas:
                if (
                    target == q["model"].lower()
                    or target == q["label"].lower()
                    or (target_norm and target_norm in (_norm(q["model"]), _norm(q["label"])))
                ):
                    return q
            # 2. Substring match on raw or normalized label/model
            for q in quotas:
                if (
                    target in q["model"].lower()
                    or target in q["label"].lower()
                    or (target_norm and target_norm in _norm(q["label"]))
                ):
                    return q
            # 3. Family keyword match (neon / carbon / hydrogen / opus / sonnet / flash / pro)
            for kw in ("neon", "carbon", "hydrogen", "opus", "sonnet", "flash", "gemini", "claude"):
                if kw in target:
                    for q in quotas:
                        if kw in q["model"].lower() or kw in q["label"].lower():
                            return q
        # Default fallback: first entry with remainingFraction (prefer active Gemini pool if available)
        for q in quotas:
            if "gemini" in q["label"].lower() or "gemini" in q["model"].lower():
                return q
        return quotas[0]

    def get_known_pen_bt_mac(self) -> str:
        """Return pen-reported BT MAC if known, else configured bt_mac."""
        if self.pen_bt_mac:
            return self.pen_bt_mac
        for sess in self.gateway.sessions.values():
            if sess.bt_mac:
                return sess.bt_mac
        return normalize_bt_mac(str(self.config.get("bt_mac", "")))

    def _collect_ls_credentials(self) -> List[tuple[str, str]]:
        """Return candidate (ls_address, csrf_token) pairs in freshest-first priority."""
        candidates: List[tuple[str, str]] = []
        seen = set()

        def _add(addr: Any, tok: Any) -> None:
            a = str(addr or "").strip()
            t = str(tok or "").strip()
            if a and t and (a, t) not in seen:
                seen.add((a, t))
                candidates.append((a, t))

        # 1. Freshest in-memory credentials pushed via POST /api/state
        _add(self._latest_state_ls_address, self._latest_state_csrf_token)
        # 2. Shared ~/.gemini/vibewand_quota.json agy_session (written on every hook)
        q_sess = read_quota_file().get("agy_session")
        if isinstance(q_sess, dict):
            _add(q_sess.get("ls_address"), q_sess.get("csrf_token"))
        # 3. Process environment variables
        _add(os.environ.get("ANTIGRAVITY_LS_ADDRESS"), os.environ.get("ANTIGRAVITY_CSRF_TOKEN"))
        # 4. Last fallback: persisted config.json (may hold an older restarted LS port)
        _add(self.config.get("antigravity_ls_address"), self.config.get("antigravity_csrf_token"))
        return candidates

    def build_quota_groups(self) -> List[Dict[str, Any]]:
        """
        Deduplicate self.real_quotas into up to 4 clean model-family pool summaries for pen HUD & plugin.
        Merges shared-pool Gemini 4 variants (Neon/Carbon/Hydrogen/Orchestrator) into one 'Gemini 4' row
        so Claude Opus 5.5, Claude Sonnet 5.5, and other distinct families are never crowded out.
        """
        if not self.real_quotas:
            return []
        import re

        groups: List[Dict[str, Any]] = []
        seen_family_keys: set[str] = set()
        seen_gemini4_resets: set[str] = set()
        for item in self.real_quotas:
            raw_label = str(item.get("label") or item.get("model") or "").strip()
            if not raw_label:
                continue
            # Strip trailing tier suffix like '(High)', '(Low)', '(Thinking)', '(Medium)'
            base_label = re.sub(r"\s*\([^)]*\)\s*$", "", raw_label).strip() or raw_label
            pct = max(0, min(100, int(item.get("pct", 0))))
            reset_str = self._clean_pen_text(item.get("reset_bj_hhmm") or "")

            # Canonicalize shared Gemini 4 quota pool variants (Neon/Carbon/Hydrogen/Orchestrator) -> "Gemini 4"
            is_g4_shared = bool(
                re.match(r"(?i)^gemini\s*4(\s+(neon|carbon|hydrogen|orchestrator|pro))?\b", base_label)
                or re.match(r"(?i)^orchestrator\b", base_label)
            )
            if is_g4_shared:
                display_label = "Gemini 4"
                fam_key = "gemini 4"
                if fam_key in seen_family_keys or (reset_str and reset_str in seen_gemini4_resets):
                    continue
                seen_family_keys.add(fam_key)
                if reset_str:
                    seen_gemini4_resets.add(reset_str)
            else:
                clean_label = self._clean_pen_text(base_label)[:22]
                if not clean_label:
                    continue
                fam_key = clean_label.lower()
                # Also fold any other Gemini 4 sub-variant that shares the exact same reset timestamp
                if fam_key.startswith("gemini 4") and reset_str and reset_str in seen_gemini4_resets:
                    continue
                if fam_key in seen_family_keys:
                    continue
                seen_family_keys.add(fam_key)
                display_label = clean_label

            groups.append({"label": display_label, "pct": pct, "reset": reset_str})
            if len(groups) >= 4:
                break
        return groups

    async def _call_conversation_service(
        self, method: str, payload: Dict[str, Any]
    ) -> Optional[Dict[str, Any]]:
        """Invoke Antigravity official product.v1.ConversationService using freshest LS credentials."""
        creds = self._collect_ls_credentials()
        if not creds:
            return None
        async with httpx.AsyncClient(timeout=2.5, trust_env=False) as client:
            for ls_addr, csrf in creds:
                scheme = "" if ls_addr.startswith("http") else "http://"
                url = f"{scheme}{ls_addr}/product.v1.ConversationService/{method}"
                headers = {
                    "Content-Type": "application/json",
                    "Connect-Protocol-Version": "1",
                    "x-antigravity-csrf-token": csrf,
                }
                try:
                    resp = await client.post(url, headers=headers, json=payload)
                    if resp.status_code == 200:
                        data = resp.json()
                        if isinstance(data, dict):
                            return data
                except Exception:
                    continue
        return None

    def get_pen_conversations(self) -> List[Dict[str, Any]]:
        """Return up to 6 clean active conversations with live `active` marker matching current title."""
        cur_title = self._clean_pen_text(self.hud_state.get("conversation_title", "")).strip()
        cur_low = cur_title.lower()
        out: List[Dict[str, Any]] = []
        for item in self.conversations_cache[:6]:
            title = self._clean_pen_text(item.get("title") or "").strip()
            if not title:
                continue
            t_low = title.lower()
            is_active = bool(
                cur_low
                and (t_low == cur_low or (len(cur_low) >= 4 and (cur_low in t_low or t_low in cur_low)))
            )
            out.append(
                {
                    "id": str(item.get("id") or ""),
                    "title": title[:32],
                    "running": bool(item.get("running", False)),
                    "active": is_active,
                }
            )
        return out

    @classmethod
    def _load_persisted_recent_conversations(cls, q_data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Restore persisted recent_conversations (<=6) from vibewand_quota.json on startup."""
        raw_list = q_data.get("recent_conversations") if isinstance(q_data, dict) else None
        if not isinstance(raw_list, list):
            return []
        restored: List[Dict[str, Any]] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            title = cls._clean_pen_text(item.get("title") or "").strip()
            if not title:
                continue
            restored.append(
                {
                    "id": str(item.get("id") or "").strip(),
                    "title": title[:48],
                    "running": bool(item.get("running", False)),
                }
            )
            if len(restored) >= 6:
                break
        return restored

    def _ensure_active_title_in_conversations(self, title: str, running: Optional[bool] = None) -> bool:
        """
        Pin active conversation title at the top of conversations_cache when ListConversations
        is temporarily unreachable (e.g. during Antigravity restart), preventing a blank pen list.
        """
        clean = self._clean_pen_text(title).strip()
        if not clean:
            return False
        low = clean.lower()
        for idx, item in enumerate(self.conversations_cache):
            t_low = str(item.get("title") or "").strip().lower()
            if t_low == low or (len(low) >= 4 and (low in t_low or t_low in low)):
                if idx == 0:
                    return False
                existing = self.conversations_cache.pop(idx)
                self.conversations_cache.insert(0, existing)
                return True
        is_running = (
            bool(running)
            if running is not None
            else (self.hud_state.get("status") == "running")
        )
        self.conversations_cache.insert(
            0, {"id": "", "title": clean[:48], "running": is_running}
        )
        if len(self.conversations_cache) > 6:
            self.conversations_cache = self.conversations_cache[:6]
        return True

    def _schedule_ls_resync(self, push_to_wand: bool = True) -> None:
        """Immediately trigger both quota & conversation refresh in parallel (zero 10-15s delay)."""
        asyncio.create_task(self._poll_real_quotas_once(push_to_wand=push_to_wand))
        asyncio.create_task(self._refresh_conversations_once(push_to_wand=push_to_wand))

    async def _poll_real_quotas_once(self, push_to_wand: bool = True) -> Dict[str, Any]:
        return await self.poll_real_antigravity_quotas(push_to_wand=push_to_wand)

    async def _refresh_conversations_once(self, push_to_wand: bool = True) -> List[Dict[str, Any]]:
        return await self.refresh_conversations(push_to_wand=push_to_wand)

    async def refresh_conversations(self, push_to_wand: bool = False) -> List[Dict[str, Any]]:
        """Fetch recent non-archived conversations from Antigravity ConversationService/ListConversations."""
        data = await self._call_conversation_service(
            "ListConversations", {"pageSize": 8, "includeArchived": False}
        )
        if not isinstance(data, dict):
            cur_title = str(self.hud_state.get("conversation_title") or "").strip()
            if cur_title and self._ensure_active_title_in_conversations(cur_title):
                if push_to_wand:
                    await self.push_hud_state_to_wand(speak_text="")
            return self.get_pen_conversations()
        raw_list = data.get("conversations")
        if not isinstance(raw_list, list):
            return self.get_pen_conversations()

        import re

        def _extract_readable_title(entry_obj: Dict[str, Any]) -> str:
            ann = entry_obj.get("annotations") if isinstance(entry_obj.get("annotations"), dict) else {}
            st = entry_obj.get("state") if isinstance(entry_obj.get("state"), dict) else {}
            raw_candidates = [
                str(ann.get("title") or "").strip(),
                str(st.get("summary") or "").strip(),
                str(entry_obj.get("title") or "").strip(),
            ]
            # First pass: prefer clean candidates without system XML tags like <voice_instructions>
            for cand in raw_candidates:
                if not cand:
                    continue
                if "<voice_instructions" in cand.lower() or cand.startswith("<"):
                    continue
                cleaned = self._clean_pen_text(cand).strip()
                if cleaned:
                    return cleaned[:48]
            # Second pass: strip XML tags / system wrappers and take first 20 readable chars
            for cand in raw_candidates:
                if not cand:
                    continue
                stripped = re.sub(r"<[^>]+>", " ", cand)
                cleaned = self._clean_pen_text(stripped).strip()
                if cleaned:
                    return cleaned[:20]
            return ""

        parsed: List[Dict[str, Any]] = []
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            cid = str(entry.get("id") or "").strip()
            title = _extract_readable_title(entry)
            if not title:
                continue
            st_obj = entry.get("state") if isinstance(entry.get("state"), dict) else {}
            run_state = str(
                st_obj.get("runState")
                or st_obj.get("run_state")
                or entry.get("runState")
                or entry.get("run_state")
                or ""
            ).upper()
            running = "RUNNING" in run_state
            parsed.append({"id": cid, "title": title, "running": running})
            if len(parsed) >= 6:
                break

        changed = parsed != self.conversations_cache
        if parsed:
            self.conversations_cache = parsed
            self.conversations_updated_at = time.time()
            if changed:
                await asyncio.to_thread(persist_recent_conversations_to_quota_file, parsed)
        if push_to_wand and (changed or self.is_wand_connected()):
            await self.push_hud_state_to_wand(speak_text="")
        return self.get_pen_conversations()

    async def _sync_conversation_run_state(self, active_title: str) -> None:
        """Refresh conversation list on title switch and align status with matching runState."""
        convs = await self.refresh_conversations(push_to_wand=False)
        cur_low = self._clean_pen_text(active_title).strip().lower()
        matched_running: Optional[bool] = None
        for c in convs:
            t_low = str(c.get("title") or "").lower()
            if cur_low and (t_low == cur_low or (len(cur_low) >= 4 and (cur_low in t_low or t_low in cur_low))):
                matched_running = bool(c.get("running", False))
                break

        status_changed = False
        if matched_running is not None and self.hud_state.get("status") not in ("approval", "listening"):
            new_status = "running" if matched_running else "idle"
            if self.hud_state.get("status") != new_status:
                self.hud_state["status"] = new_status
                self._agy_busy = matched_running
                status_changed = True
        if status_changed or convs:
            await self.push_hud_state_to_wand(speak_text="")

    async def poll_real_antigravity_quotas(self, push_to_wand: bool = True) -> Dict[str, Any]:
        """
        Query Antigravity local LanguageServerService/GetUserStatus for 100% real remaining quotas.
        Updates self.real_quotas, self.hud_state['quota_pct'], and self.hud_state['quota_label'].
        """
        creds = self._collect_ls_credentials()
        if not creds:
            self.ls_stale = True
            self.real_quota_error = "no_ls_credentials"
            return {"ok": False, "reason": "no_ls_credentials", "real_quotas": []}

        last_err = ""
        async with httpx.AsyncClient(timeout=2.0, trust_env=False) as client:
            for ls_addr, csrf in creds:
                scheme = "" if ls_addr.startswith("http") else "http://"
                url = f"{scheme}{ls_addr}/exa.language_server_pb.LanguageServerService/GetUserStatus"
                headers = {
                    "Content-Type": "application/json",
                    "x-codeium-csrf-token": csrf,
                }
                try:
                    resp = await client.post(url, headers=headers, json={})
                    if resp.status_code != 200:
                        last_err = f"HTTP {resp.status_code} from {ls_addr}"
                        continue
                    data = resp.json()
                    configs = (
                        data.get("userStatus", {})
                        .get("cascadeModelConfigData", {})
                        .get("clientModelConfigs", [])
                    )
                    if not isinstance(configs, list):
                        last_err = "missing clientModelConfigs"
                        continue

                    parsed: List[Dict[str, Any]] = []
                    for item in configs:
                        if not isinstance(item, dict):
                            continue
                        qi = item.get("quotaInfo")
                        if not isinstance(qi, dict) or qi.get("remainingFraction") is None:
                            continue
                        try:
                            frac = float(qi["remainingFraction"])
                        except (TypeError, ValueError):
                            continue
                        pct = max(0, min(100, int(round(frac * 100.0))))
                        label = str(item.get("label") or "").strip()
                        moa = item.get("modelOrAlias") if isinstance(item.get("modelOrAlias"), dict) else {}
                        model_id = str(moa.get("model") or label).strip()
                        reset_iso = str(qi.get("resetTime") or "").strip()
                        bj_hhmm = self._format_reset_bj_hhmm(reset_iso)
                        q_label = f"余量 {pct}% · {bj_hhmm}重置" if bj_hhmm else f"余量 {pct}%"
                        parsed.append(
                            {
                                "label": label or model_id,
                                "model": model_id,
                                "pct": pct,
                                "remaining_fraction": round(frac, 6),
                                "reset_time": reset_iso,
                                "reset_bj_hhmm": bj_hhmm,
                                "quota_label": q_label,
                            }
                        )

                    if not parsed:
                        last_err = "empty quotaInfo list"
                        continue

                    # Persist working credentials to both config.json and ~/.gemini/vibewand_quota.json
                    self._active_ls_address = ls_addr
                    self._active_csrf_token = csrf
                    if ls_addr != self.config.get("antigravity_ls_address") or csrf != self.config.get("antigravity_csrf_token"):
                        self.config.update(
                            {"antigravity_ls_address": ls_addr, "antigravity_csrf_token": csrf}
                        )
                    await asyncio.to_thread(persist_ls_session_to_quota_file, ls_addr, csrf)

                    prev_groups = self.build_quota_groups()
                    self.real_quotas = parsed
                    self.real_quota_updated_at = time.time()
                    self.real_quota_error = ""
                    self.ls_stale = False
                    new_groups = self.build_quota_groups()

                    matched = self._match_model_quota(parsed, str(self.hud_state.get("model") or ""))
                    changed = new_groups != prev_groups
                    if matched is not None:
                        if self.hud_state.get("quota_pct") != matched["pct"]:
                            self.hud_state["quota_pct"] = matched["pct"]
                            changed = True
                        if self.hud_state.get("quota_label") != matched["quota_label"]:
                            self.hud_state["quota_label"] = matched["quota_label"]
                            changed = True
                        cur_m = str(self.hud_state.get("model") or "").strip().lower()
                        if cur_m in ("", "auto", "gemini-2.5-pro") and matched.get("label"):
                            self.hud_state["model"] = matched["label"]
                            changed = True

                    if push_to_wand and changed:
                        await self.push_hud_state_to_wand(speak_text="")
                    else:
                        await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})

                    return {
                        "ok": True,
                        "matched": matched,
                        "real_quotas": parsed,
                        "count": len(parsed),
                    }
                except Exception as exc:
                    last_err = f"{ls_addr}: {exc}"
                    continue

        self.ls_stale = True
        self.real_quota_error = last_err or "unreachable"
        return {"ok": False, "reason": self.real_quota_error, "real_quotas": list(self.real_quotas)}

    async def _real_quota_poll_loop(self) -> None:
        """Background 10-second Antigravity real quota synchronizer."""
        await asyncio.sleep(0.6)
        while True:
            try:
                await self.poll_real_antigravity_quotas(push_to_wand=True)
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(10.0)

    async def _queued_messages_watch_loop(self) -> None:
        """
        Bidirectional Queued Messages watcher (#146 + #206):
        - Idle = 0 cost: skips completely when isolated or when status != 'running' AND queued_text is empty.
        - When running or queued_text is non-empty, probes Antigravity UIA every 2.0s:
          - Desktop-typed queued message detected -> populates queued_text & pushes [插队发送 | 删除] card to pen!
          - Queued panel cleared on desktop -> clears queued_text & auto-hides pen card!
          - Unknown/error (known=False) -> leaves queued_text untouched (never falsely clears!).
        """
        while True:
            try:
                await asyncio.sleep(2.0)
                if self.desktop_isolated:
                    continue
                if self.hud_state.get("status") != "running" and not self.hud_state.get("queued_text"):
                    continue
                info = await asyncio.to_thread(get_antigravity_queued_message_info)
                if not isinstance(info, dict) or not info.get("known"):
                    continue
                if info.get("exists"):
                    new_q = self._clean_pen_text(info.get("text") or "电脑端排队消息")[:36].strip() or "电脑端排队消息"
                    if new_q != str(self.hud_state.get("queued_text") or ""):
                        self.hud_state["queued_text"] = new_q
                        await self.push_hud_state_to_wand(speak_text="")
                        self.log_event(f"[queued_watch] Synced desktop Queued Message -> '{new_q}'")
                elif self.hud_state.get("queued_text"):
                    self.hud_state["queued_text"] = ""
                    await self.push_hud_state_to_wand(speak_text="")
                    self.log_event("[queued_watch] Queued Messages cleared on desktop -> auto-hid pen card")
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    async def _active_conversation_watch_loop(self) -> None:
        """
        Zero-lag active Antigravity conversation watcher (#147):
        Polls pure Win32 GetWindowTextW every 0.25s (<0.05ms, ~0.00% CPU).
        Immediately pushes conversation_title to pen & sidebar when user switches conversations.
        """
        while True:
            try:
                await asyncio.sleep(0.25)
                if self.desktop_isolated:
                    continue
                title = get_active_antigravity_conversation_title()
                if title is None:
                    continue
                clean_title = self._clean_pen_text(title).strip()
                if clean_title and clean_title != self.hud_state.get("conversation_title", ""):
                    self.hud_state["conversation_title"] = clean_title
                    # Switching conversations invalidates any previous conversation's queued prompt card
                    self.hud_state["queued_text"] = ""
                    # Keep pen conversation list populated even if ListConversations is momentarily unreachable
                    self._ensure_active_title_in_conversations(clean_title)
                    await self.push_hud_state_to_wand(speak_text="")
                    self.log_event(f"[conversation] Active -> {clean_title}")
                    asyncio.create_task(self._sync_conversation_run_state(clean_title))
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    async def _conversations_poll_loop(self) -> None:
        """Background 10-second active conversations refresher for pen 6-card view (#154)."""
        await asyncio.sleep(1.2)
        while True:
            try:
                prev = list(self.conversations_cache)
                await self.refresh_conversations(push_to_wand=False)
                if self.conversations_cache != prev and self.is_wand_connected():
                    await self.push_hud_state_to_wand(speak_text="")
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(10.0)

    async def _auto_adb_reverse_loop(self) -> None:
        """Periodically ensure `adb reverse tcp:8766 tcp:8766` when explicitly enabled."""
        while True:
            try:
                if self.config.get("auto_adb_reverse", False) and not self.is_wand_connected():
                    await self.setup_adb_reverse(silent=True)
            except asyncio.CancelledError:
                break
            except Exception:
                pass
            await asyncio.sleep(12.0)

    async def setup_adb_reverse(self, silent: bool = False) -> Dict[str, Any]:
        adb_exe = str(self.config.get("adb_path", ""))
        serial = str(self.config.get("adb_serial", ""))
        # Pen always dials its own 127.0.0.1:<device_port>; reverse it to our (possibly relocated) host port.
        device_port = int(self.config.get("tcp_port", 8766))
        tcp_port = int(self.gateway.usb_host_port or self.tcp_port_override or device_port)
        if not adb_exe or not os.path.exists(adb_exe):
            return {"ok": False, "reason": f"adb.exe not found at {adb_exe}"}

        def _run_adb() -> Dict[str, Any]:
            cmd = [adb_exe]
            if serial:
                cmd.extend(["-s", serial])
            cmd.extend(["reverse", f"tcp:{device_port}", f"tcp:{tcp_port}"])
            kwargs: Dict[str, Any] = {
                "capture_output": True,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
                "stdin": subprocess.DEVNULL,
                "timeout": 15,
            }
            if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            try:
                proc = subprocess.run(cmd, **kwargs)
            except subprocess.TimeoutExpired:
                return {
                    "ok": False,
                    "reason": "adb reverse timed out after 15s (adb daemon cold start or device unresponsive)",
                    "port": tcp_port,
                    "device_port": device_port,
                }
            except OSError as exc:
                return {
                    "ok": False,
                    "reason": f"adb execution error: {exc}",
                    "port": tcp_port,
                    "device_port": device_port,
                }
            return {
                "ok": proc.returncode == 0,
                "returncode": proc.returncode,
                "stdout": proc.stdout.strip(),
                "stderr": proc.stderr.strip(),
                "port": tcp_port,
                "device_port": device_port,
            }

        res = await asyncio.to_thread(_run_adb)
        if res.get("ok") and not silent:
            self.log_event(f"ADB USB reverse established: device tcp:{device_port} -> host 127.0.0.1:{tcp_port}")
        return res

    async def _on_session_change(self) -> None:
        await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})

    async def broadcast_console(self, payload: Dict[str, Any]) -> None:
        if not self.console_ws:
            return
        dead: List[WebSocket] = []
        for ws in list(self.console_ws):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self.console_ws.discard(ws)

    @staticmethod
    def _clean_pen_text(text: Any) -> str:
        """Strip Emoji / unsupported glyphs so TR205 NotoSansSC never renders crossed boxes (☒)."""
        raw = str(text or "")
        if not raw:
            return ""
        kept = []
        for ch in raw:
            cp = ord(ch)
            if (
                0x20 <= cp <= 0x7E
                or 0x4E00 <= cp <= 0x9FFF
                or 0x3000 <= cp <= 0x303F
                or 0xFF00 <= cp <= 0xFFEF
                or cp == 0x00B7
                or cp in (0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2026)
            ):
                kept.append(ch)
        return " ".join("".join(kept).split())

    async def push_hud_state_to_wand(self, speak_text: str = "") -> int:
        """Broadcast current HUD state NDJSON to all connected pen channels."""
        tts_mode = str(self.config.get("tts_mode", "pen_offline")).lower()
        effective_speak = "" if self.get_speaker_volume() <= 0 else speak_text
        msg = {
            "type": "state",
            "status": str(self.hud_state.get("status", "idle")),
            "model": self._clean_pen_text(self.hud_state.get("model", "auto")),
            "quota_pct": int(self.hud_state.get("quota_pct", 85)),
            "quota_label": self._clean_pen_text(self.hud_state.get("quota_label", "")),
            "focus": self._clean_pen_text(self.hud_state.get("focus", "")),
            "last_text": self._clean_pen_text(self.hud_state.get("last_text", "")),
            "queued_text": self._clean_pen_text(self.hud_state.get("queued_text", "")),
            "conversation_title": self._clean_pen_text(self.hud_state.get("conversation_title", "")),
            "quota_groups": self.build_quota_groups(),
            "conversations": self.get_pen_conversations(),
            "notify_on_complete": self.get_notify_on_complete(),
            "notify_on_approval": self.get_notify_on_approval(),
            # In pen_offline mode, pen speaks `speak` directly via Sogou Sisi TTS;
            # in host_edgetts mode, clear `speak` in state and stream 16kHz WAV separately.
            "speak": effective_speak if (effective_speak and tts_mode == "pen_offline") else "",
        }
        delivered = await self.gateway.broadcast(msg)
        if effective_speak and tts_mode == "host_edgetts" and delivered > 0:
            asyncio.create_task(self.speak_to_wand(effective_speak, override_mode="host_edgetts"))
        await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
        return delivered

    def get_speaker_volume(self) -> int:
        return clamp_speaker_volume(self.config.get("speaker_volume", 80), default=80)

    @staticmethod
    def normalize_notify_mode(val: Any, default: str = "off") -> str:
        raw = str(val or "").strip().lower()
        if raw in ("off", "chime", "tts"):
            return raw
        return default

    def get_notify_on_complete(self) -> str:
        return self.normalize_notify_mode(self.config.get("notify_on_complete", "off"), default="off")

    def get_notify_on_approval(self) -> str:
        return self.normalize_notify_mode(self.config.get("notify_on_approval", "tts"), default="tts")

    def get_vol_down_mode(self) -> str:
        raw = str(self.config.get("vol_down_mode", "agent_chat") or "agent_chat").strip().lower()
        return raw if raw in ("agent_chat", "voice_mode") else "agent_chat"

    def get_pen_ipv4(self) -> str:
        sess = self.gateway.primary_session()
        if sess is None or not sess.peer:
            return ""
        peer = sess.peer.strip()
        if peer.startswith("bt://"):
            return ""
        if ":" in peer:
            return peer.rsplit(":", 1)[0].strip("[]")
        return peer

    def _can_stream_voice_audio(self) -> bool:
        return bool(self.get_pen_ipv4()) or (
            self.gateway.has_bt_session() and bool(self.config.get("bt_voice_mode_audio", True))
        )

    async def start_audio_stream(
        self,
        device: Optional[str] = None,
        target_ip: Optional[str] = None,
        transport: Optional[str] = None,
    ) -> Dict[str, Any]:
        wifi_ip = (target_ip or self.get_pen_ipv4()).strip()
        dev = (device or str(self.config.get("audio_stream_device", "default"))).strip() or "default"
        bt_connected = self.gateway.has_bt_session()
        bt_audio_enabled = bool(self.config.get("bt_voice_mode_audio", True))
        primary = self.gateway.primary_session()

        chosen_transport = (transport or "").strip().lower()
        if chosen_transport not in ("udp", "bt_rfcomm"):
            if bt_connected and bt_audio_enabled and (not wifi_ip or (primary is not None and primary.transport == "bt")):
                chosen_transport = "bt_rfcomm"
            else:
                chosen_transport = "udp"

        if chosen_transport == "bt_rfcomm":
            if not bt_connected:
                return {"ok": False, "reason": "bt_not_connected", **self.audio_streamer.get_status()}
            res = await asyncio.to_thread(
                self.audio_streamer.start,
                "",
                dev,
                "bt_rfcomm",
                self.gateway.send_to_bt_threadsafe,
            )
        else:
            res = await asyncio.to_thread(self.audio_streamer.start, wifi_ip, dev)

        if res.get("ok"):
            self.config.update({"audio_stream_enabled": True})
        await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
        return res

    async def stop_audio_stream(self) -> Dict[str, Any]:
        res = await asyncio.to_thread(self.audio_streamer.stop)
        self.config.update({"audio_stream_enabled": False})
        await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
        return res

    async def toggle_audio_stream(
        self,
        device: Optional[str] = None,
        target_ip: Optional[str] = None,
        transport: Optional[str] = None,
    ) -> Dict[str, Any]:
        if self.audio_streamer.active:
            return await self.stop_audio_stream()
        return await self.start_audio_stream(device=device, target_ip=target_ip, transport=transport)

    async def trigger_toggle_voice_mode(
        self, dry_run: bool = False, inspect_only: bool = False
    ) -> Dict[str, Any]:
        """Toggle Antigravity native Voice Mode silently (no TTS interruption) and auto-toggle WASAPI stream."""
        res = await asyncio.to_thread(
            toggle_antigravity_voice_mode, dry_run=dry_run, inspect_only=inspect_only
        )
        stream_res = None
        if res.get("ok") and not inspect_only:
            if not dry_run and self.config.get("audio_stream_auto_on_voice_mode", True):
                if self.audio_streamer.active:
                    stream_res = await self.stop_audio_stream()
                elif self._can_stream_voice_audio():
                    stream_res = await self.start_audio_stream()
            self.hud_state["focus"] = "已切换 Antigravity Voice Mode"
            self.hud_state["last_text"] = f"Voice Mode：{res.get('button_name', '已触发')}"
            await self.push_hud_state_to_wand(speak_text="")
            self.log_event(
                f"[toggle_voice_mode] OK via {res.get('method')} (button='{res.get('button_name')}')"
            )
        elif not res.get("ok"):
            self.log_event(
                f"[toggle_voice_mode] Failed ({res.get('reason', 'unknown')}) candidates={len(res.get('candidates') or [])}"
            )
        return {
            "ok": bool(res.get("ok")),
            "kind": "toggle_voice_mode",
            "result": res,
            "audio_stream": stream_res,
        }

    async def push_volume_to_wand(self) -> int:
        vol = self.get_speaker_volume()
        return await self.gateway.broadcast({"type": "set_volume", "volume": vol})

    async def speak_to_wand(
        self,
        text: str,
        override_mode: Optional[str] = None,
        override_voice: Optional[str] = None,
    ) -> Dict[str, Any]:
        if self.get_speaker_volume() <= 0:
            self.log_event(f"TTS muted (speaker_volume=0), skipped: {text[:40]}")
            return {"ok": True, "delivered": 0, "muted": True, "payload_type": "muted"}
        payload = await self.tts.build_wand_tts_payload(
            text, override_mode=override_mode, override_voice=override_voice
        )
        if not payload:
            return {"ok": False, "delivered": 0, "reason": "empty_text"}
        delivered = await self.gateway.broadcast(payload)
        self.log_event(f"TTS [{payload['type']}] ({delivered} pen): {text[:48]}")
        return {"ok": True, "delivered": delivered, "payload_type": payload["type"]}

    # -------------------- G-HUB Style Key Bindings & Hotkey Execution --------------------

    def get_key_bindings(self) -> Dict[str, Any]:
        raw = self.config.get("key_bindings")
        if not isinstance(raw, dict):
            return {
                "default_mode": dict(DEFAULT_CONFIG["key_bindings"]["default_mode"]),
                "mouse_mode": dict(DEFAULT_CONFIG["key_bindings"]["mouse_mode"]),
            }
        out = {
            "default_mode": dict(DEFAULT_CONFIG["key_bindings"]["default_mode"]),
            "mouse_mode": dict(DEFAULT_CONFIG["key_bindings"]["mouse_mode"]),
        }
        for mode_k, mode_v in raw.items():
            if isinstance(mode_v, dict) and isinstance(out.get(mode_k), dict):
                out[mode_k].update(mode_v)
            else:
                out[mode_k] = mode_v
        return out

    @staticmethod
    def _flatten_binding_map(mode_map: Any) -> Dict[str, str]:
        """Flatten binding entries to clean key -> action_id strings for pen Rust parser."""
        flat: Dict[str, str] = {}
        if not isinstance(mode_map, dict):
            return flat
        for k, v in mode_map.items():
            if isinstance(v, dict):
                act = v.get("action") or v.get("id") or v.get("command") or ""
                flat[str(k)] = str(act)
            elif v is not None:
                flat[str(k)] = str(v)
        return flat

    async def push_key_bindings_to_wand(self) -> int:
        kb = self.get_key_bindings()
        frame = {
            "type": "key_bindings",
            "default_mode": self._flatten_binding_map(kb.get("default_mode")),
            "mouse_mode": self._flatten_binding_map(kb.get("mouse_mode")),
        }
        return await self.gateway.broadcast(frame)

    async def execute_key_action(
        self,
        action: str,
        key: str = "",
        mode: str = "",
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Execute a custom key_action reported by the pen (hotkeys, approvals, mouse clicks, TTS)."""
        act_raw = (action or "").strip()
        act = act_raw.lower()
        if not act:
            return {"ok": False, "reason": "empty_action"}

        # 1. Hotkey combinations (hotkey:ctrl+s, ctrl+z, ctrl+c, ctrl+v, enter, save, undo, ...)
        if act.startswith("hotkey:") or parse_hotkey_vks(act):
            res = await asyncio.to_thread(send_hotkey, act_raw, dry_run=dry_run)
            if res.get("ok"):
                label = act_raw.replace("hotkey:", "").upper()
                self.hud_state["focus"] = f"快捷键：{label}"
                self.hud_state["last_text"] = f"快捷键：已发送 {label}"
                await self.push_hud_state_to_wand(speak_text="")
                self.log_event(f"[key_action] ({key or 'pen'}) hotkey -> {label}")
            return {"ok": bool(res.get("ok")), "kind": "hotkey", "action": act_raw, "result": res}

        # 2. Approval shortcuts
        if act in ("approve", "approve_cmd", "approval_allow", "allow"):
            resolved = await self.resolve_approval("", "allow", source="wand_key_action")
            return {"ok": resolved, "kind": "approval", "decision": "allow"}
        if act in ("deny", "deny_cmd", "approval_deny"):
            resolved = await self.resolve_approval("", "deny", source="wand_key_action")
            return {"ok": resolved, "kind": "approval", "decision": "deny"}

        # 2b. Toggle Antigravity native Voice Mode (live continuous voice conversation)
        if act in ("toggle_voice_mode", "antigravity_voice_mode", "voice_mode"):
            return await self.trigger_toggle_voice_mode(dry_run=dry_run)

        # 3. Status TTS broadcast — silently ignored (#94) to prevent accidental screen/key chatter
        if act in ("status_tts", "request_status_tts", "speak_status"):
            return {"ok": True, "kind": "status_tts", "ignored": True}

        # 4. Mouse click shortcuts
        if act in ("mouse_left", "mouse_click_left", "click_left"):
            res = self.handle_mouse_packet(
                {"t": "m", "active": True, "click": "left", "dry_run_input": dry_run},
                source="key_action",
            )
            return {"ok": True, "kind": "mouse", "result": res}
        if act in ("mouse_right", "mouse_click_right", "click_right"):
            res = self.handle_mouse_packet(
                {"t": "m", "active": True, "click": "right", "dry_run_input": dry_run},
                source="key_action",
            )
            return {"ok": True, "kind": "mouse", "result": res}

        # 5. Clear continuous chat memory
        if act in ("clear_chat", "reset_chat"):
            cleared = self.agent.clear_history()
            self.log_event(f"[key_action] cleared agent_chat history ({cleared})")
            return {"ok": True, "kind": "clear_chat", "cleared_messages": cleared}

        self.log_event(f"[key_action] unhandled action='{act_raw}' key='{key}' mode='{mode}'")
        return {"ok": False, "reason": "unknown_action", "action": act_raw}

    # -------------------- Pen -> PC NDJSON & Optical Mouse Handler --------------------

    def handle_mouse_packet(self, pkt: Dict[str, Any], source: str = "udp") -> Dict[str, Any]:
        """Direct zero-latency handler for optical pen mouse frames (UDP :8768 or TCP/BT) with dual-path dedupe."""
        if not self.config.get("mouse_enabled", True):
            return {"ok": False, "reason": "mouse_disabled"}

        now = time.time()
        try:
            seq = int(pkt.get("seq") or 0)
        except (TypeError, ValueError):
            seq = 0

        src_low = str(source or "").lower()
        src_kind = (
            "udp"
            if src_low.startswith("udp")
            else ("bt" if src_low == "bt" else ("tcp" if src_low.startswith("tcp") else src_low))
        )

        # 1. Sticky UDP-over-BT priority lock (checked BEFORE seq tracking so dropped BT frames never poison UDP seq!)
        if src_kind == "udp":
            self._mouse_last_udp_ts = now
        elif src_kind == "bt" and self._mouse_last_udp_ts > 0.0 and (now - self._mouse_last_udp_ts) < 4.0:
            self.mouse_packets_deduped += 1
            drop_res: Dict[str, Any] = {
                "ok": True,
                "deduped": True,
                "reason": "udp_priority",
                "source": source,
            }
            if seq > 0:
                drop_res["seq"] = seq
            return drop_res

        # 2. Strict monotonic sequence gate (blocks delayed/evicted/out-of-order dual-path replays forever)
        if seq > 0:
            if self._mouse_max_seq > 0 and seq <= self._mouse_max_seq:
                restarted = (
                    seq <= 64
                    and self.mouse_last_ts > 0.0
                    and (now - self.mouse_last_ts) > 2.0
                )
                wrapped = (self._mouse_max_seq - seq) > 0x7FFFFFFF
                if not restarted and not wrapped:
                    self.mouse_packets_deduped += 1
                    return {
                        "ok": True,
                        "deduped": True,
                        "reason": "stale_seq",
                        "seq": seq,
                        "source": source,
                    }
            self._mouse_max_seq = seq

        # 3. Reset One-Euro smoother on transport handoff (udp <-> bt) so filter velocity never bridges transports
        if self._mouse_last_src_kind and self._mouse_last_src_kind != src_kind and src_kind in ("udp", "bt", "tcp"):
            self.mouse_smoother.reset()
        if src_kind in ("udp", "bt", "tcp"):
            self._mouse_last_src_kind = src_kind

        self.mouse_packets_rx += 1
        self.mouse_last_ts = now
        self.mouse_last_source = source
        prev_active = self.mouse_active
        self.mouse_active = bool(pkt.get("active", True))
        base_sens = float(self.config.get("mouse_sensitivity", 1.0) or 1.0)
        dpi = float(self.config.get("mouse_dpi", 1200) or 1200)
        sens = base_sens * max(0.25, min(3.5, dpi / 1200.0))

        # Delta orientation relative to penmoused baseline (prevents double-inversion while allowing instant live toggle!)
        cfg_swap = bool(self.config.get("mouse_swap_xy", PEN_MOUSE_BASELINE_SWAP_XY))
        cfg_inv_x = bool(self.config.get("mouse_invert_x", PEN_MOUSE_BASELINE_INVERT_X))
        cfg_inv_y = bool(self.config.get("mouse_invert_y", PEN_MOUSE_BASELINE_INVERT_Y))
        delta_swap = cfg_swap != PEN_MOUSE_BASELINE_SWAP_XY
        delta_flip_x = cfg_inv_x != PEN_MOUSE_BASELINE_INVERT_X
        delta_flip_y = cfg_inv_y != PEN_MOUSE_BASELINE_INVERT_Y

        dry_run = bool(pkt.get("dry_run_input", False) or self.dry_run_input)
        res = inject_pen_mouse_packet(
            pkt,
            sensitivity=sens,
            dry_run=dry_run,
            swap_xy=delta_swap,
            flip_x=delta_flip_x,
            flip_y=delta_flip_y,
            smoother=self.mouse_smoother,
        )
        self.mouse_last_event = res
        # Notify Web Console only on state transitions (active toggle or every 40th packet) so 120Hz stays zero-overhead!
        if prev_active != self.mouse_active or self.mouse_packets_rx % 40 == 1:
            try:
                loop = asyncio.get_running_loop()
                loop.create_task(
                    self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
                )
            except RuntimeError:
                pass
        return res

    async def handle_pen_message(self, sess: PenSession, msg: Dict[str, Any]) -> None:
        # Support optical mouse frames multiplexed over TCP (:8766) or Bluetooth RFCOMM!
        if msg.get("t") == "m" or msg.get("type") == "mouse":
            self.handle_mouse_packet(msg, source=sess.transport)
            return

        msg_type = str(msg.get("type", "")).strip()

        if msg_type == "hello":
            sess.device = str(msg.get("device") or "TR205")
            if isinstance(msg.get("battery"), (int, float)):
                sess.battery = max(0, min(100, int(msg["battery"])))
            if msg.get("mode") in ("code_input", "agent_chat"):
                sess.mode = str(msg["mode"])
            reported_mac = normalize_bt_mac(str(msg.get("bt_mac") or ""))
            if reported_mac:
                sess.bt_mac = reported_mac
                self.pen_bt_mac = reported_mac
                if not normalize_bt_mac(str(self.config.get("bt_mac", ""))):
                    self.config.update({"bt_mac": reported_mac})
            self.device_name = sess.device
            self.battery = sess.battery
            self.wand_mode = sess.mode
            self.log_event(
                f"Pen HELLO: device={sess.device} transport={sess.transport} battery={sess.battery}% mode={sess.mode}"
                + (f" bt_mac={reported_mac}" if reported_mac else "")
            )
            # Immediately sync HUD state, custom key_bindings, and speaker_volume to pen
            await self.push_hud_state_to_wand(speak_text="")
            await self.push_key_bindings_to_wand()
            await self.push_volume_to_wand()
            # Trigger immediate fresh real-quota and active-conversation sync for the reconnecting pen
            asyncio.create_task(self.poll_real_antigravity_quotas(push_to_wand=True))
            asyncio.create_task(self.refresh_conversations(push_to_wand=True))
            # Re-deliver any active approval popup if pen reconnected mid-approval
            for pa in list(self.pending_approvals.values()):
                await self.gateway.broadcast(
                    {
                        "type": "approval_request",
                        "id": pa.req_id,
                        "tool": pa.tool,
                        "summary": pa.summary,
                        "command": pa.command,
                        "timeout": int(max(5, pa.timeout - (time.time() - pa.created_at))),
                        "speak": "",
                    }
                )
            return

        if msg_type == "heartbeat":
            if isinstance(msg.get("battery"), (int, float)):
                sess.battery = max(0, min(100, int(msg["battery"])))
                self.battery = sess.battery
            if msg.get("mode") in ("code_input", "agent_chat"):
                sess.mode = str(msg["mode"])
                self.wand_mode = sess.mode
            reported_mac = normalize_bt_mac(str(msg.get("bt_mac") or ""))
            if reported_mac:
                sess.bt_mac = reported_mac
                self.pen_bt_mac = reported_mac
            await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
            return

        if msg_type == "mode_change":
            new_mode = str(msg.get("mode", "code_input"))
            if new_mode in ("code_input", "agent_chat"):
                sess.mode = new_mode
                self.wand_mode = new_mode
                label = "写码光标输入" if new_mode == "code_input" else "智能体实时对话"
                self.log_event(f"Wand switched mode -> {new_mode} ({label})")
                await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
            return

        if msg_type == "ptt_start":
            mode = str(msg.get("mode") or sess.mode or "code_input")
            sess.mode = mode
            self.wand_mode = mode
            if self.hud_state.get("status") != "listening":
                self._pre_listen_status = str(self.hud_state.get("status", "idle"))
                self._pre_listen_focus = str(self.hud_state.get("focus", "待命"))
            self.hud_state["status"] = "listening"
            self.hud_state["focus"] = (
                "正在倾听代码指令..." if mode == "code_input" else "正在倾听语音提问..."
            )
            await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
            return

        if msg_type == "ptt_audio":
            mode = str(msg.get("mode") or sess.mode or "code_input")
            audio_b64 = str(msg.get("audio_b64") or "")
            dry_run = bool(msg.get("dry_run_input", False) or self.dry_run_input)
            asyncio.create_task(self.process_ptt_audio(mode, audio_b64, dry_run=dry_run))
            return

        if msg_type == "approval_reply":
            req_id = str(msg.get("id") or "")
            decision = str(msg.get("decision") or "").lower()
            if decision in ("allow", "deny"):
                await self.resolve_approval(
                    req_id=req_id,
                    decision=decision,
                    source="wand_button",
                )
            return

        if msg_type == "request_status_tts":
            # Silently ignore (#94): prevent accidental touch/screen taps from reciting status aloud
            return

        if msg_type == "send_queued_now":
            dry_run = bool(msg.get("dry_run_input", False) or self.dry_run_input)
            await self.trigger_send_queued_now(dry_run=dry_run)
            return

        if msg_type == "delete_queued_msg":
            dry_run = bool(msg.get("dry_run_input", False) or self.dry_run_input)
            await self.trigger_delete_queued_msg(dry_run=dry_run)
            return

        if msg_type == "volume_change":
            vol = clamp_speaker_volume(msg.get("volume", self.get_speaker_volume()), default=80)
            if vol != self.get_speaker_volume():
                self.config.update({"speaker_volume": vol})
                self.log_event(f"[volume_change] Pen synced speaker_volume -> {vol}%")
            # Broadcast to console/sidebar only (do NOT echo set_volume back to pen to avoid loop)
            await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
            return

        if msg_type == "notify_settings":
            patch: Dict[str, Any] = {}
            if "notify_on_complete" in msg:
                patch["notify_on_complete"] = self.normalize_notify_mode(
                    msg.get("notify_on_complete"), default=self.get_notify_on_complete()
                )
            if "notify_on_approval" in msg:
                patch["notify_on_approval"] = self.normalize_notify_mode(
                    msg.get("notify_on_approval"), default=self.get_notify_on_approval()
                )
            if patch:
                self.config.update(patch)
                self.log_event(
                    f"[notify_settings] Pen synced complete={self.get_notify_on_complete()} approval={self.get_notify_on_approval()}"
                )
            # Broadcast to console/sidebar only (do NOT echo back to pen to avoid loop)
            await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
            return

        if msg_type == "refresh_conversations":
            await self.refresh_conversations(push_to_wand=True)
            return

        if msg_type == "switch_conversation":
            target_title = str(msg.get("title") or "").strip()
            target_id = str(msg.get("id") or "").strip()
            dry_run = bool(msg.get("dry_run_input", False) or self.dry_run_input)
            await self.trigger_switch_conversation(
                title=target_title, conv_id=target_id, dry_run=dry_run
            )
            return

        if msg_type in ("key_action", "hotkey"):
            action = str(msg.get("action") or msg.get("combo") or "").strip()
            key = str(msg.get("key") or "")
            mode = str(msg.get("mode") or "")
            dry_run = bool(msg.get("dry_run_input", False) or self.dry_run_input)
            await self.execute_key_action(action=action, key=key, mode=mode, dry_run=dry_run)
            return

    async def trigger_send_queued_now(
        self, dry_run: bool = False, inspect_only: bool = False
    ) -> Dict[str, Any]:
        """Clear queued_text on HUD and click Antigravity's Queued Messages 'Send now' button."""
        prev_q = str(self.hud_state.get("queued_text") or "")
        if not inspect_only:
            self.hud_state["queued_text"] = ""
            self.hud_state["focus"] = "已触发立即插队发送"
            await self.push_hud_state_to_wand(speak_text="")

        res = await asyncio.to_thread(
            click_antigravity_send_queued_now, dry_run=dry_run, inspect_only=inspect_only
        )
        if res.get("ok") and not inspect_only:
            self.log_event(
                f"[send_queued_now] Clicked '{res.get('button', 'Send now')}' via {res.get('method')} (queued='{prev_q[:24]}')"
            )
        elif not res.get("ok"):
            self.log_event(
                f"[send_queued_now] Failed ({res.get('reason', 'unknown')}) for queued='{prev_q[:24]}'"
            )
        return {"ok": bool(res.get("ok")), "queued_text": prev_q, "result": res}

    async def trigger_delete_queued_msg(
        self, dry_run: bool = False, inspect_only: bool = False
    ) -> Dict[str, Any]:
        """Silently clear queued_text on HUD and click Antigravity's Queued Messages Delete button."""
        prev_q = str(self.hud_state.get("queued_text") or "")
        if not inspect_only:
            self.hud_state["queued_text"] = ""
            self.hud_state["focus"] = "已删除排队消息"
            await self.push_hud_state_to_wand(speak_text="")

        res = await asyncio.to_thread(
            click_antigravity_delete_queued_msg, dry_run=dry_run, inspect_only=inspect_only
        )
        if res.get("ok") and not inspect_only:
            self.log_event(
                f"[delete_queued_msg] Clicked '{res.get('button', 'Delete')}' via {res.get('method')} (queued='{prev_q[:24]}')"
            )
        elif not res.get("ok"):
            self.log_event(
                f"[delete_queued_msg] Failed ({res.get('reason', 'unknown')}) for queued='{prev_q[:24]}'"
            )
        return {"ok": bool(res.get("ok")), "queued_text": prev_q, "result": res}

    async def trigger_switch_conversation(
        self,
        title: str = "",
        conv_id: str = "",
        dry_run: bool = False,
        inspect_only: bool = False,
    ) -> Dict[str, Any]:
        """Switch desktop Antigravity conversation from pen/sidebar via Windows UIA."""
        target = (title or "").strip()
        if not target and conv_id:
            for item in self.conversations_cache:
                if item.get("id") == conv_id and item.get("title"):
                    target = str(item["title"]).strip()
                    break
        if not target:
            return {"ok": False, "reason": "missing_conversation_title"}

        res = await asyncio.to_thread(
            switch_antigravity_conversation,
            target,
            dry_run=dry_run,
            inspect_only=inspect_only,
        )
        if res.get("ok") and not inspect_only:
            clean_t = self._clean_pen_text(target).strip()
            if clean_t:
                self.hud_state["conversation_title"] = clean_t
            self.hud_state["queued_text"] = ""
            self.hud_state["focus"] = f"已切换：{clean_t[:20]}"
            await self.push_hud_state_to_wand(speak_text="")
            self.log_event(
                f"[switch_conversation] Switched to '{clean_t}' via {res.get('method')}"
            )
        elif not res.get("ok"):
            self.log_event(
                f"[switch_conversation] Failed ({res.get('reason', 'unknown')}) for '{target[:24]}'"
            )
        return {"ok": bool(res.get("ok")), "title": target, "id": conv_id, "result": res}

    async def process_ptt_audio(
        self,
        mode: str,
        audio_b64: str = "",
        direct_text: Optional[str] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """Full pipeline for ptt_audio in either `code_input` or `agent_chat` mode."""
        was_busy = bool(
            self._agy_busy
            or self._pre_listen_status == "running"
            or self.hud_state.get("status") == "running"
        )
        if direct_text is not None:
            asr_res = {
                "ok": bool(direct_text.strip()),
                "text": direct_text.strip(),
                "latency_ms": 0.0,
                "duration_s": 0.0,
                "backend": "direct_text",
            }
        else:
            try:
                wav_bytes = base64.b64decode(audio_b64) if audio_b64 else b""
            except Exception:
                wav_bytes = b""
            asr_res = await asyncio.to_thread(self.asr.transcribe_sync, wav_bytes)

        text = str(asr_res.get("text") or "").strip()
        if not asr_res.get("ok") or not text:
            self.hud_state["status"] = (
                "approval" if self.pending_approvals else "idle"
            )
            self.hud_state["focus"] = self._pre_listen_focus or "待命"
            self.hud_state["last_text"] = "（未识别到有效语音，请靠近麦克风重试）"
            await self.push_hud_state_to_wand(speak_text="")
            return {"ok": False, "mode": mode, "asr": asr_res}

        # ---- Mode 1: Vibe Coding Global Cursor Voice Input ----
        if mode == "code_input":
            final_prompt = await self.asr.polish_prompt_if_enabled(text)
            auto_enter = bool(self.config.get("auto_enter", False))
            inject_res = await asyncio.to_thread(
                type_text_at_cursor,
                final_prompt,
                auto_enter=auto_enter,
                dry_run=dry_run,
            )
            self.hud_state["status"] = "approval" if self.pending_approvals else ("running" if was_busy else "idle")
            if inject_res.get("ok"):
                self.hud_state["focus"] = f"已输入 ({asr_res.get('latency_ms', 0)}ms)"
                self.hud_state["last_text"] = final_prompt
                if auto_enter and was_busy:
                    self.hud_state["queued_text"] = self._clean_pen_text(final_prompt)[:36]
                self.log_event(
                    f"[code_input] ({asr_res.get('latency_ms')}ms) -> {final_prompt[:60]}"
                )
            else:
                self.hud_state["focus"] = "需重启桌面桥接以输入光标"
                self.hud_state["last_text"] = final_prompt
                self.log_event(
                    f"[code_input] SendInput FAILED (desktop={inject_res.get('desktop')}, "
                    f"interactive={inject_res.get('interactive_desktop')}): {final_prompt[:60]}"
                )
            await self.push_hud_state_to_wand(speak_text="")

            record = {
                "id": uuid.uuid4().hex[:8],
                "ts": time.strftime("%H:%M:%S"),
                "mode": "code_input",
                "text": final_prompt,
                "asr_latency_ms": asr_res.get("latency_ms", 0),
                "asr_backend": asr_res.get("backend", ""),
                "inject": inject_res,
            }
            self.voice_history.appendleft(record)
            await self.broadcast_console({"type": "voice_event", "entry": record})
            return {
                "ok": bool(inject_res.get("ok")),
                "mode": "code_input",
                "text": final_prompt,
                "asr": asr_res,
                "inject": inject_res,
            }

        # ---- Mode 2: Real-Time Direct Antigravity Voice Chat (Zero API Key) ----
        snap_before_ask = self.get_status_snapshot()
        snap_before_ask["state"]["focus"] = self._agy_task_focus

        # Step 1: Ultra-fast (<30ms) local hardware/quota/voice-switch/volume skill check
        local_hit = await self.agent.try_local_skill(text, snap_before_ask)
        if local_hit is not None:
            if "volume_changed" in local_hit:
                await self.push_volume_to_wand()
            reply = str(local_hit.get("reply") or "").strip()
            self.hud_state["status"] = "approval" if self.pending_approvals else "idle"
            self.hud_state["focus"] = f"本地响应 ({local_hit.get('source', 'local')})"
            self.hud_state["last_text"] = reply
            await self.push_hud_state_to_wand(speak_text="")
            tts_res = await self.speak_to_wand(reply) if reply else {"ok": False, "payload_type": ""}

            record = {
                "id": uuid.uuid4().hex[:8],
                "ts": time.strftime("%H:%M:%S"),
                "mode": "agent_chat",
                "text": text,
                "reply": reply,
                "asr_latency_ms": asr_res.get("latency_ms", 0),
                "agent_latency_ms": local_hit.get("latency_ms", 0),
                "agent_source": local_hit.get("source", "local_skill"),
                "tts_type": tts_res.get("payload_type", ""),
            }
            self.voice_history.appendleft(record)
            self.log_event(f"[agent_chat:local] Q: {text[:32]} | A: {reply[:42]}")
            await self.broadcast_console({"type": "voice_event", "entry": record})
            return {
                "ok": bool(local_hit.get("ok", True)),
                "mode": "agent_chat",
                "text": text,
                "reply": reply,
                "asr": asr_res,
                "agent": local_hit,
                "tts": tts_res,
            }

        # Step 2: Zero-API-Key Direct Antigravity Submission (never parrot user speech!)
        desk = get_desktop_info()
        interactive = bool(desk.get("interactive_desktop", False))
        record_id = uuid.uuid4().hex[:8]

        # Primary path: interactive desktop (or dry_run) -> focus Antigravity & inject with Enter
        if interactive or dry_run:
            focused_title = None
            if not dry_run:
                focused_title = await asyncio.to_thread(focus_antigravity_window)
                await asyncio.to_thread(ensure_antigravity_chat_input_focused, True)
            inject_res = await asyncio.to_thread(
                type_text_at_cursor,
                text,
                auto_enter=True,
                dry_run=dry_run,
            )
            if inject_res.get("ok"):
                self.pending_voice_reply_until = time.time() + 180.0
                self.pending_voice_query = text
                self._pending_voice_record_id = record_id
                self.hud_state["status"] = "running"
                if was_busy:
                    self.hud_state["queued_text"] = self._clean_pen_text(text)[:36]
                    self.hud_state["focus"] = "已排队等待，可点屏幕立即插队"
                else:
                    self.hud_state["queued_text"] = ""
                    self.hud_state["focus"] = "已发往 Antigravity，等待回复..."
                self.hud_state["last_text"] = f"语音：{text}"
                await self.push_hud_state_to_wand(speak_text="")

                record = {
                    "id": record_id,
                    "ts": time.strftime("%H:%M:%S"),
                    "mode": "agent_chat",
                    "text": text,
                    "reply": "",
                    "asr_latency_ms": asr_res.get("latency_ms", 0),
                    "agent_latency_ms": 0.0,
                    "agent_source": "antigravity_direct_chat",
                    "tts_type": "",
                    "inject": inject_res,
                    "focused_window": focused_title or inject_res.get("foreground_window", ""),
                }
                self.voice_history.appendleft(record)
                self.log_event(f"[agent_chat:direct] Sent to Antigravity: {text[:48]}")
                await self.broadcast_console({"type": "voice_event", "entry": record})
                return {
                    "ok": True,
                    "mode": "agent_chat",
                    "text": text,
                    "reply": "",
                    "asr": asr_res,
                    "agent": {
                        "ok": True,
                        "source": "antigravity_direct_chat",
                        "pending_voice_reply": True,
                    },
                    "inject": inject_res,
                }

        # Zero-API-key fallback path (isolated desktop or SendInput unavailable): ConversationService
        conv_res = await self.agent.send_to_new_antigravity_conversation(text)
        if conv_res.get("ok"):
            self.pending_voice_reply_until = time.time() + 180.0
            self.pending_voice_query = text
            self._pending_voice_record_id = record_id
            self.hud_state["status"] = "running"
            self.hud_state["focus"] = "已发往 Antigravity，等待回复..."
            self.hud_state["last_text"] = f"语音：{text}"
            await self.push_hud_state_to_wand(speak_text="")

            record = {
                "id": record_id,
                "ts": time.strftime("%H:%M:%S"),
                "mode": "agent_chat",
                "text": text,
                "reply": "",
                "asr_latency_ms": asr_res.get("latency_ms", 0),
                "agent_latency_ms": 0.0,
                "agent_source": "antigravity_conversation_service",
                "conversation_id": conv_res.get("conversation_id", ""),
                "tts_type": "",
            }
            self.voice_history.appendleft(record)
            self.log_event(
                f"[agent_chat:conv_svc] Created Antigravity conversation {conv_res.get('conversation_id', '')[:8]}: {text[:44]}"
            )
            await self.broadcast_console({"type": "voice_event", "entry": record})
            return {
                "ok": True,
                "mode": "agent_chat",
                "text": text,
                "reply": "",
                "asr": asr_res,
                "agent": conv_res,
            }

        # Both Antigravity direct paths unavailable: concise spoken error (never mention API Key)
        err_msg = "未能连接到 Antigravity，请在魔棒侧边栏重启桌面桥接。"
        self.hud_state["status"] = "approval" if self.pending_approvals else "idle"
        self.hud_state["focus"] = "需重启桌面桥接"
        self.hud_state["last_text"] = err_msg
        await self.push_hud_state_to_wand(speak_text="")
        tts_res = await self.speak_to_wand(err_msg)

        record = {
            "id": record_id,
            "ts": time.strftime("%H:%M:%S"),
            "mode": "agent_chat",
            "text": text,
            "reply": err_msg,
            "asr_latency_ms": asr_res.get("latency_ms", 0),
            "agent_latency_ms": 0.0,
            "agent_source": "antigravity_unavailable",
            "tts_type": tts_res.get("payload_type", ""),
        }
        self.voice_history.appendleft(record)
        self.log_event(f"[agent_chat:error] Antigravity unreachable for query: {text[:40]}")
        await self.broadcast_console({"type": "voice_event", "entry": record})
        return {
            "ok": False,
            "mode": "agent_chat",
            "text": text,
            "reply": err_msg,
            "asr": asr_res,
            "agent": {"ok": False, "source": "antigravity_unavailable"},
            "tts": tts_res,
        }

    # -------------------- Blocking Approval Coordinator --------------------

    async def request_approval(self, req: ApprovalRequestModel) -> Dict[str, Any]:
        req_id = (req.id or f"apr-{uuid.uuid4().hex[:8]}").strip()

        # Instant Escape Hatch when wand is offline (never block Antigravity workflow!)
        if not self.is_wand_connected() and not req.force_console:
            fallback = str(self.config.get("offline_approval_fallback", "ask"))
            if fallback not in ("allow", "deny", "ask"):
                fallback = "ask"
            return {
                "id": req_id,
                "decision": fallback,
                "reason": "Vibe Coding Wand offline; delegated to Antigravity UI",
                "offline": True,
            }

        loop = asyncio.get_running_loop()
        fut: asyncio.Future = loop.create_future()
        summary = req.summary or req.command[:60] or req.tool
        spoken_alert = req.speak or "有命令待审批"

        pa = PendingApproval(
            req_id=req_id,
            tool=req.tool,
            summary=summary,
            command=req.command,
            timeout=req.timeout,
            created_at=time.time(),
            future=fut,
            speak=spoken_alert,
        )
        self.pending_approvals[req_id] = pa
        prev_status = str(self.hud_state.get("status", "idle"))
        self.hud_state["status"] = "approval"
        self.hud_state["focus"] = f"待审批：{summary[:26]}"

        await self._broadcast_approval_to_wand(pa)

        self.log_event(f"Approval requested [{req_id}] {req.tool}: {summary[:48]}")
        await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})

        try:
            result = await asyncio.wait_for(fut, timeout=req.timeout)
        except asyncio.TimeoutError:
            result = {
                "decision": "ask",
                "reason": "Wand approval timed out; delegated to Antigravity native UI",
                "source": "timeout",
            }
        finally:
            self.pending_approvals.pop(req_id, None)
            await self.gateway.broadcast({"type": "approval_clear", "id": req_id})
            if not self.pending_approvals:
                decision_val = result.get("decision", "ask")
                self.hud_state["status"] = (
                    "running" if decision_val == "allow" else (prev_status if prev_status != "approval" else "idle")
                )
                self.hud_state["focus"] = (
                    f"已批准：{summary[:22]}"
                    if decision_val == "allow"
                    else (f"已拒绝：{summary[:22]}" if decision_val == "deny" else "审批超时已转交桌面")
                )
                await self.push_hud_state_to_wand(speak_text="")
            else:
                await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})

        hist_entry = {
            "id": req_id,
            "ts": time.strftime("%H:%M:%S"),
            "tool": req.tool,
            "summary": summary,
            "command": req.command[:160],
            "decision": result["decision"],
            "source": result.get("source", "wand"),
            "reason": result.get("reason", ""),
        }
        self.approval_history.appendleft(hist_entry)
        self.log_event(
            f"Approval resolved [{req_id}] -> {result['decision'].upper()} ({result.get('source')})"
        )
        await self.broadcast_console({"type": "approval_event", "entry": hist_entry})

        return {
            "id": req_id,
            "decision": result["decision"],
            "reason": result["reason"],
            "source": result.get("source", "wand"),
        }

    async def resolve_approval(
        self,
        req_id: str,
        decision: str,
        source: str = "wand",
        custom_reason: Optional[str] = None,
    ) -> bool:
        target: Optional[PendingApproval] = self.pending_approvals.get(req_id)
        # Convenience: if pen sends empty id or mismatched id when only 1 approval is active, match it!
        if target is None and len(self.pending_approvals) == 1:
            target = next(iter(self.pending_approvals.values()))
        if target is None or target.future.done():
            return False

        default_reason = (
            "Approved via Vibe Coding Wand"
            if decision == "allow"
            else ("Rejected via Vibe Coding Wand" if decision == "deny" else "Delegated to Antigravity UI")
        )
        if source == "web_console":
            default_reason = (
                "Approved via Wand Local Web Console"
                if decision == "allow"
                else "Rejected via Wand Local Web Console"
            )

        target.future.set_result(
            {
                "decision": decision,
                "reason": custom_reason or default_reason,
                "source": source,
            }
        )

        if target.source_kind == "pc_uia":
            click_res: Dict[str, Any] = {}
            if decision in ("allow", "deny"):
                click_res = await asyncio.to_thread(
                    click_antigravity_pc_approval, decision, dry_run=self.dry_run_input
                )
            self._dismissed_pc_approval_fp = (target.fingerprint, time.time() + 2.8)
            self.pending_approvals.pop(target.req_id, None)
            await self.gateway.broadcast({"type": "approval_clear", "id": target.req_id})

            if not self.pending_approvals:
                self.hud_state["status"] = (
                    "running"
                    if decision == "allow"
                    else (
                        self._pc_approval_prev_status
                        if self._pc_approval_prev_status != "approval"
                        else "idle"
                    )
                )
                self.hud_state["focus"] = (
                    f"已批准：{target.summary[:22]}"
                    if decision == "allow"
                    else (
                        f"已拒绝：{target.summary[:22]}"
                        if decision == "deny"
                        else "审批已转交桌面"
                    )
                )
                await self.push_hud_state_to_wand(speak_text="")
            else:
                await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})

            click_note = click_res.get("method") or click_res.get("reason") or ""
            hist_entry = {
                "id": target.req_id,
                "ts": time.strftime("%H:%M:%S"),
                "tool": target.tool,
                "summary": target.summary,
                "command": target.command[:160],
                "decision": decision,
                "source": source,
                "reason": custom_reason or f"{default_reason} ({click_note})".strip(" ()"),
            }
            self.approval_history.appendleft(hist_entry)
            self.log_event(
                f"[pc_approval] Resolved [{target.req_id}] -> {decision.upper()} ({source}, {click_note})"
            )
            await self.broadcast_console({"type": "approval_event", "entry": hist_entry})

        return True

    async def _broadcast_approval_to_wand(self, pa: PendingApproval) -> None:
        """Broadcast an approval card to connected pens respecting audio notification settings."""
        tts_mode = str(self.config.get("tts_mode", "pen_offline")).lower()
        ap_notify = self.get_notify_on_approval()
        muted = self.get_speaker_volume() <= 0
        ap_speak = ""
        ap_chime = ""
        speak_host_tts = False
        if not muted:
            if ap_notify == "chime":
                ap_chime = "approval"
            elif ap_notify == "tts":
                if tts_mode == "host_edgetts":
                    speak_host_tts = True
                else:
                    ap_speak = "请审批"

        await self.gateway.broadcast(
            {
                "type": "approval_request",
                "id": pa.req_id,
                "tool": self._clean_pen_text(pa.tool),
                "summary": self._clean_pen_text(pa.summary),
                "command": self._clean_pen_text(pa.command),
                "timeout": int(round(pa.timeout)),
                "speak": ap_speak,
                "chime": ap_chime,
            }
        )
        if speak_host_tts and self.is_wand_connected():
            asyncio.create_task(self.speak_to_wand("请审批", override_mode="host_edgetts"))

    async def _sync_pc_approval_once(
        self, info: Optional[Dict[str, Any]] = None
    ) -> None:
        """
        Reconcile active Antigravity PC approval prompt cards with pen modal state 1:1.
        PC has an approval card -> mirror to pen; PC has none -> dismiss mirrored pen modal.
        """
        if info is None:
            info = await asyncio.to_thread(inspect_antigravity_pc_approval)
        if not isinstance(info, dict) or not info.get("known"):
            return

        if info.get("exists"):
            summary = str(info.get("summary") or "Antigravity 等待审批").strip()
            command = str(info.get("command") or summary).strip()
            fp = str(info.get("fingerprint") or "").strip() or f"fp-{len(summary)}"

            supp_fp, supp_until = self._dismissed_pc_approval_fp
            if fp == supp_fp and time.time() < supp_until:
                return

            # Already mirrored with the same fingerprint
            for pa in self.pending_approvals.values():
                if pa.source_kind == "pc_uia" and pa.fingerprint == fp:
                    return

            # Clear any older pc_uia approval with a different fingerprint
            for old_id, old_pa in list(self.pending_approvals.items()):
                if old_pa.source_kind == "pc_uia":
                    self.pending_approvals.pop(old_id, None)
                    if not old_pa.future.done():
                        old_pa.future.set_result(
                            {
                                "decision": "replaced",
                                "reason": "Replaced by newer PC approval",
                                "source": "pc_ui",
                            }
                        )
                    await self.gateway.broadcast({"type": "approval_clear", "id": old_id})

            req_id = f"pc-{fp[:8]}"
            loop = asyncio.get_running_loop()
            pa = PendingApproval(
                req_id=req_id,
                tool="antigravity_pc",
                summary=summary,
                command=command,
                timeout=300.0,
                created_at=time.time(),
                future=loop.create_future(),
                speak="请审批",
                source_kind="pc_uia",
                fingerprint=fp,
            )
            cur_st = str(self.hud_state.get("status") or "idle")
            if cur_st != "approval":
                self._pc_approval_prev_status = cur_st
            self.pending_approvals[req_id] = pa
            self.hud_state["status"] = "approval"
            self.hud_state["focus"] = f"待审批：{summary[:26]}"
            await self._broadcast_approval_to_wand(pa)
            await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
            self.log_event(f"[pc_approval_watch] Mirrored PC approval [{req_id}]: {summary[:42]}")
            return

        # info.get("known") is True and exists is False -> auto-dismiss any mirrored pc_uia entries
        stale_ids = [
            k for k, v in self.pending_approvals.items() if v.source_kind == "pc_uia"
        ]
        if not stale_ids:
            return

        for rid in stale_ids:
            pa = self.pending_approvals.pop(rid, None)
            if pa is None:
                continue
            if not pa.future.done():
                pa.future.set_result(
                    {
                        "decision": "resolved_on_pc",
                        "reason": "Resolved on PC Antigravity UI",
                        "source": "pc_ui",
                    }
                )
            await self.gateway.broadcast({"type": "approval_clear", "id": rid})
            hist_entry = {
                "id": rid,
                "ts": time.strftime("%H:%M:%S"),
                "tool": pa.tool,
                "summary": pa.summary,
                "command": pa.command[:160],
                "decision": "resolved_on_pc",
                "source": "pc_ui",
                "reason": "Cleared/approved on PC Antigravity",
            }
            self.approval_history.appendleft(hist_entry)
            await self.broadcast_console({"type": "approval_event", "entry": hist_entry})

        if not self.pending_approvals:
            self.hud_state["status"] = (
                self._pc_approval_prev_status
                if self._pc_approval_prev_status != "approval"
                else "idle"
            )
            self.hud_state["focus"] = "电脑端已完成审批"
            await self.push_hud_state_to_wand(speak_text="")
        else:
            await self.broadcast_console({"type": "status", "data": self.get_status_snapshot()})
        self.log_event("[pc_approval_watch] PC approval cleared -> auto-dismissed pen modal")

    async def _pc_approval_watch_loop(self) -> None:
        """Poll PC Antigravity UIA every 1.2s when running/approval so pen approvals match PC 1:1."""
        while True:
            try:
                await asyncio.sleep(1.2)
                if self.desktop_isolated or not self.is_wand_connected():
                    continue
                has_pc_pending = any(
                    v.source_kind == "pc_uia" for v in self.pending_approvals.values()
                )
                if (
                    self.hud_state.get("status") not in ("running", "approval")
                    and not has_pc_pending
                ):
                    continue
                await self._sync_pc_approval_once()
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    # -------------------- Sogou Revival Companion Manager --------------------

    def start_sogou_revival(self) -> Dict[str, Any]:
        script = Path(str(self.config.get("sogou_revival_script", "")))
        if not script.exists():
            return {"ok": False, "running": False, "reason": f"Script not yet present: {script}"}
        if self._sogou_proc is not None and self._sogou_proc.poll() is None:
            return {"ok": True, "running": True, "pid": self._sogou_proc.pid}

        revival_port = int(self.config.get("sogou_revival_port", 8780) or 8780)
        try:
            with socket.create_connection(("127.0.0.1", revival_port), timeout=0.25):
                self.log_event(f"Sogou Revival companion already listening on :{revival_port}; skipping duplicate spawn")
                return {"ok": True, "running": True, "pid": None, "already_listening": True}
        except OSError:
            pass

        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        if self.config.get("gemini_api_key"):
            env.setdefault("GEMINI_API_KEY", str(self.config.get("gemini_api_key")))
        if self.config.get("openai_api_key"):
            env.setdefault("OPENAI_API_KEY", str(self.config.get("openai_api_key")))

        py_exe = sys.executable
        if sys.platform == "win32":
            pyw = Path(sys.executable).with_name("pythonw.exe")
            if pyw.exists():
                py_exe = str(pyw)

        popen_kwargs: Dict[str, Any] = {
            "cwd": str(script.parent),
            "env": env,
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            if hasattr(subprocess, "CREATE_NO_WINDOW"):
                popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            try:
                si = subprocess.STARTUPINFO()
                si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
                si.wShowWindow = 0
                popen_kwargs["startupinfo"] = si
            except Exception:
                pass

        self._sogou_proc = subprocess.Popen(
            [py_exe, "-X", "utf8", "-u", str(script)],
            **popen_kwargs,
        )
        self.log_event(f"Started Sogou Revival companion server (PID={self._sogou_proc.pid})")
        return {"ok": True, "running": True, "pid": self._sogou_proc.pid}

    def stop_sogou_revival(self) -> Dict[str, Any]:
        if self._sogou_proc is not None and self._sogou_proc.poll() is None:
            self._sogou_proc.terminate()
            try:
                self._sogou_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._sogou_proc.kill()
            self.log_event("Stopped Sogou Revival companion server")
        self._sogou_proc = None
        return {"ok": True, "running": False}


# -------------------- FastAPI Application Factory --------------------


def create_app(
    service: Optional[HostBridgeService] = None,
    tcp_port: Optional[int] = None,
    udp_port: Optional[int] = None,
    mouse_udp_port: Optional[int] = None,
    dry_run_input: bool = False,
) -> FastAPI:
    svc = service or HostBridgeService(
        tcp_port=tcp_port,
        udp_port=udp_port,
        mouse_udp_port=mouse_udp_port,
        dry_run_input=dry_run_input,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await svc.start()
        try:
            yield
        finally:
            await svc.stop()

    app = FastAPI(
        title="Vibe Coding Wand — Host Bridge",
        version="1.0.0",
        lifespan=lifespan,
    )
    app.state.bridge = svc

    @app.get("/", response_class=HTMLResponse)
    async def console_index() -> HTMLResponse:
        if STATIC_INDEX_PATH.exists():
            html = STATIC_INDEX_PATH.read_text(encoding="utf-8")
            return HTMLResponse(content=html)
        return HTMLResponse("<h1>Vibe Coding Wand Host Bridge Online</h1>")

    @app.get("/api/status")
    async def api_status() -> Dict[str, Any]:
        return svc.get_status_snapshot()

    @app.post("/api/shutdown")
    async def api_shutdown() -> Dict[str, Any]:
        """Gracefully shut down Host Bridge after 0.15s so desktop MCP plugin can respawn on WinSta0\\Default."""
        svc.log_event("Received POST /api/shutdown; scheduling graceful exit")

        async def _do_exit() -> None:
            await asyncio.sleep(0.15)
            uv = getattr(svc, "_uvicorn_server", None)
            if uv is not None:
                uv.should_exit = True
                # Safety fallback if an active connection delays uvicorn shutdown
                await asyncio.sleep(1.0)
                os._exit(0)

        asyncio.create_task(_do_exit())
        return {"ok": True}

    @app.post("/api/state")
    async def api_push_state(body: StatePushRequest) -> Dict[str, Any]:
        # Sync optional Antigravity LS runtime hints if passed
        cfg_patch: Dict[str, Any] = {}
        ls_updated = False
        ls_changed = False
        if body.ls_address:
            new_addr = body.ls_address.strip()
            if new_addr != svc._active_ls_address or new_addr != svc._latest_state_ls_address:
                ls_changed = True
            svc._latest_state_ls_address = new_addr
            cfg_patch["antigravity_ls_address"] = new_addr
            ls_updated = True
        if body.csrf_token:
            new_tok = body.csrf_token.strip()
            if new_tok != svc._active_csrf_token or new_tok != svc._latest_state_csrf_token:
                ls_changed = True
            svc._latest_state_csrf_token = new_tok
            cfg_patch["antigravity_csrf_token"] = new_tok
            ls_updated = True
        if body.project_id:
            cfg_patch["antigravity_project_id"] = body.project_id
        if cfg_patch:
            svc.config.update(cfg_patch)

        if body.conversation_title:
            inc_ct = svc._clean_pen_text(body.conversation_title).strip()
            if inc_ct:
                if not svc.hud_state.get("conversation_title"):
                    svc.hud_state["conversation_title"] = inc_ct
                if svc.ls_stale or not svc.conversations_cache:
                    svc._ensure_active_title_in_conversations(inc_ct)

        prev_model = svc.hud_state.get("model")
        # Prevent background Swarm subagent hooks from hijacking the main screen's displayed model
        skip_model_override = False
        active_conv_title = str(svc.hud_state.get("conversation_title") or "").strip()
        if body.model is not None and active_conv_title:
            if body.conversation_title:
                inc_title = svc._clean_pen_text(body.conversation_title).strip()
                if inc_title and inc_title.lower() != active_conv_title.lower():
                    skip_model_override = True
            elif body.conversation_id and svc.conversations_cache:
                active_ids = {
                    str(c.get("id") or "")
                    for c in svc.get_pen_conversations()
                    if c.get("active") and c.get("id")
                }
                if active_ids and body.conversation_id.strip() not in active_ids:
                    skip_model_override = True

        for field_name in ("status", "model", "quota_pct", "quota_label", "focus", "last_text"):
            if field_name == "model" and skip_model_override:
                continue
            val = getattr(body, field_name)
            if val is not None:
                svc.hud_state[field_name] = val
        if body.focus is not None:
            svc._agy_task_focus = body.focus
        if body.status == "running":
            svc._agy_busy = True
            # Clear queued_text if Antigravity started executing this queued prompt
            q_cur = str(svc.hud_state.get("queued_text") or "").strip()
            if q_cur and (
                (body.last_text and q_cur[:12] in body.last_text)
                or (body.focus and q_cur[:12] in body.focus)
            ):
                svc.hud_state["queued_text"] = ""
        elif body.status == "idle":
            svc._agy_busy = False
            svc.hud_state["queued_text"] = ""
        if isinstance(body.real_quotas, list) and body.real_quotas:
            svc.real_quotas = list(body.real_quotas)
            svc.real_quota_updated_at = time.time()

        # Immediately re-match or resync live quotas + conversations when LS credentials arrive/change or LS is stale
        if ls_changed or (ls_updated and svc.ls_stale):
            if svc.real_quotas and body.model:
                matched = svc._match_model_quota(svc.real_quotas, body.model)
                if matched:
                    svc.hud_state["quota_pct"] = matched["pct"]
                    svc.hud_state["quota_label"] = matched["quota_label"]
            svc._schedule_ls_resync(push_to_wand=True)
        elif ls_updated or (body.model and body.model != prev_model) or not svc.real_quotas:
            if svc.real_quotas and body.model:
                matched = svc._match_model_quota(svc.real_quotas, body.model)
                if matched:
                    svc.hud_state["quota_pct"] = matched["pct"]
                    svc.hud_state["quota_label"] = matched["quota_label"]
            asyncio.create_task(svc._poll_real_quotas_once(push_to_wand=True))

        # Preserve approval modal status if an approval is still actively pending
        if svc.pending_approvals and body.status == "idle":
            svc.hud_state["status"] = "approval"

        speak_str = (body.speak or "").strip()
        # Belt-and-suspenders anti-chatter guard: mute idle Stop recitations unless auto_speak_on_stop is True
        if (
            speak_str
            and body.status == "idle"
            and not svc.config.get("auto_speak_on_stop", False)
            and speak_str.startswith("任务已完成")
        ):
            speak_str = ""

        # One-shot Antigravity real reply readout when this turn was initiated via wand volume- voice chat
        reply_summary = (body.reply_summary or "").strip()
        term_reason = (body.termination_reason or "").strip()
        voice_reply_spoken = False
        if (
            body.status == "idle"
            and term_reason == "NO_TOOL_CALL"
            and reply_summary
            and svc.pending_voice_reply_until > time.time()
        ):
            # Strict one-shot reset so subsequent normal chats / Swarm turns stay 100% silent!
            svc.pending_voice_reply_until = 0.0
            rec_id = svc._pending_voice_record_id
            svc._pending_voice_record_id = ""
            svc.pending_voice_query = ""

            svc.hud_state["focus"] = "Antigravity 已回复"
            svc.hud_state["last_text"] = reply_summary[:120]
            speak_str = ""  # Avoid double-speaking in state frame; dispatch via speak_to_wand below
            voice_reply_spoken = True

            # Backfill real Antigravity reply into the matching voice_history record
            for item in svc.voice_history:
                if rec_id and item.get("id") == rec_id:
                    item["reply"] = reply_summary
                    asyncio.create_task(svc.broadcast_console({"type": "voice_event", "entry": item}))
                    break

            svc.log_event(f"[agent_chat:reply] Speaking Antigravity reply: {reply_summary[:52]}")
            asyncio.create_task(svc.speak_to_wand(reply_summary))
        elif body.status == "idle" and term_reason == "NO_TOOL_CALL":
            complete_mode = svc.get_notify_on_complete()
            now_ts = time.time()
            if complete_mode in ("chime", "tts") and (now_ts - svc._last_complete_notify_ts) >= 4.0:
                svc._last_complete_notify_ts = now_ts
                speak_str = ""
                if complete_mode == "chime":
                    if svc.get_speaker_volume() > 0:
                        await svc.gateway.broadcast({"type": "play_chime", "kind": "complete"})
                elif complete_mode == "tts":
                    asyncio.create_task(svc.speak_to_wand("任务已完成"))
            elif complete_mode == "off" and not svc.config.get("auto_speak_on_stop", False):
                speak_str = ""

        delivered = await svc.push_hud_state_to_wand(speak_text=speak_str)
        return {
            "ok": True,
            "delivered": delivered,
            "connected": svc.is_wand_connected(),
            "voice_reply_spoken": voice_reply_spoken,
            "state": dict(svc.hud_state),
        }

    @app.post("/api/approval")
    async def api_request_approval(body: ApprovalRequestModel) -> Dict[str, Any]:
        return await svc.request_approval(body)

    @app.post("/api/approval/{approval_id}/resolve")
    async def api_resolve_approval(
        approval_id: str, body: ApprovalResolveModel
    ) -> Dict[str, Any]:
        ok = await svc.resolve_approval(
            req_id=approval_id,
            decision=body.decision,
            source="web_console",
            custom_reason=body.reason,
        )
        if not ok:
            raise HTTPException(status_code=404, detail="Pending approval not found or already resolved")
        return {"ok": True, "id": approval_id, "decision": body.decision}

    @app.post("/api/quota/refresh")
    async def api_refresh_real_quota() -> Dict[str, Any]:
        return await svc.poll_real_antigravity_quotas(push_to_wand=True)

    @app.post("/api/quota/calibrate")
    async def api_calibrate_quota(body: QuotaCalibrateModel) -> Dict[str, Any]:
        now_ts = time.time()
        q_data = calibrate_quota_file(body.quota_pct)
        svc.config.update(
            {
                "quota_calibrated_pct": body.quota_pct,
                "quota_calibrated_at_ts": now_ts,
            }
        )
        svc.hud_state["quota_pct"] = body.quota_pct
        svc.hud_state["quota_label"] = str(q_data.get("quota_label", f"余量 {body.quota_pct}%"))
        delivered = await svc.push_hud_state_to_wand(speak_text="")
        svc.log_event(f"Calibrated subscription quota -> {body.quota_pct}%")
        return {
            "ok": True,
            "quota_pct": body.quota_pct,
            "quota_label": svc.hud_state["quota_label"],
            "delivered": delivered,
        }

    @app.post("/api/tts")
    async def api_test_tts(body: TTSTestModel) -> Dict[str, Any]:
        return await svc.speak_to_wand(
            body.text, override_mode=body.mode, override_voice=body.voice
        )

    @app.post("/api/voice/send_queued_now")
    async def api_send_queued_now(body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = body or {}
        dry_run = bool(payload.get("dry_run_input", False) or svc.dry_run_input)
        inspect_only = bool(payload.get("inspect_only", False))
        return await svc.trigger_send_queued_now(dry_run=dry_run, inspect_only=inspect_only)

    @app.post("/api/voice/delete_queued_msg")
    async def api_delete_queued_msg(body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = body or {}
        dry_run = bool(payload.get("dry_run_input", False) or svc.dry_run_input)
        inspect_only = bool(payload.get("inspect_only", False))
        return await svc.trigger_delete_queued_msg(dry_run=dry_run, inspect_only=inspect_only)

    @app.post("/api/voice/toggle_voice_mode")
    async def api_toggle_voice_mode(body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = body or {}
        dry_run = bool(payload.get("dry_run_input", False) or svc.dry_run_input)
        inspect_only = bool(payload.get("inspect_only", False))
        return await svc.trigger_toggle_voice_mode(dry_run=dry_run, inspect_only=inspect_only)

    @app.post("/api/conversations/refresh")
    async def api_refresh_conversations() -> Dict[str, Any]:
        convs = await svc.refresh_conversations(push_to_wand=True)
        return {"ok": True, "conversations": convs, "conversation_title": svc.hud_state.get("conversation_title", "")}

    @app.post("/api/conversations/switch")
    async def api_switch_conversation(body: Dict[str, Any]) -> Dict[str, Any]:
        dry_run = bool(body.get("dry_run_input", False) or svc.dry_run_input)
        inspect_only = bool(body.get("inspect_only", False))
        return await svc.trigger_switch_conversation(
            title=str(body.get("title") or ""),
            conv_id=str(body.get("id") or ""),
            dry_run=dry_run,
            inspect_only=inspect_only,
        )

    @app.post("/api/bt/scan")
    async def api_bt_scan(body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = body or {}
        known_mac = svc.get_known_pen_bt_mac()
        timeout_mult = int(payload.get("timeout_multiplier", 3) or 3)
        issue_inquiry = bool(payload.get("issue_inquiry", True))
        devices = await asyncio.to_thread(
            scan_bluetooth_devices,
            known_pen_mac=known_mac,
            timeout_multiplier=timeout_mult,
            issue_inquiry=issue_inquiry,
        )
        return {
            "ok": True,
            "devices": devices,
            "pen_bt_mac": known_mac,
            "bt_connected": svc.gateway.has_bt_session(),
            "bt_status": svc.gateway.bt_status,
        }

    @app.post("/api/bt/connect")
    async def api_bt_connect(body: BTConnectModel) -> Dict[str, Any]:
        res = await svc.gateway.connect_bt(body.mac, body.channel)
        svc.log_event(
            f"[bt_connect] {body.mac} ch{body.channel} -> ok={res.get('ok')} "
            f"paired={res.get('paired')} pin={res.get('pin_code') or '-'} msg={res.get('message') or res.get('error', '')}"
        )
        await svc.broadcast_console({"type": "status", "data": svc.get_status_snapshot()})
        return res

    @app.post("/api/bt/disconnect")
    async def api_bt_disconnect() -> Dict[str, Any]:
        res = await svc.gateway.disconnect_bt()
        svc.log_event(f"[bt_disconnect] closed={res.get('closed_sessions', 0)}")
        await svc.broadcast_console({"type": "status", "data": svc.get_status_snapshot()})
        return res

    @app.post("/api/bt/open_win_settings")
    async def api_bt_open_win_settings() -> Dict[str, Any]:
        """Open native Windows Bluetooth Settings page (ms-settings:bluetooth) as one-click fallback."""
        uri = "ms-settings:bluetooth"
        if sys.platform != "win32":
            return {"ok": False, "uri": uri, "error": "unsupported_os"}
        try:
            os.startfile(uri)  # type: ignore[attr-defined]
            svc.log_event("[bt] Opened Windows Bluetooth settings (ms-settings:bluetooth)")
            return {"ok": True, "uri": uri, "method": "os.startfile"}
        except Exception as exc:
            try:
                kwargs: Dict[str, Any] = {}
                if hasattr(subprocess, "CREATE_NO_WINDOW"):
                    kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
                subprocess.Popen(["explorer.exe", uri], **kwargs)
                svc.log_event("[bt] Opened Windows Bluetooth settings via explorer.exe")
                return {"ok": True, "uri": uri, "method": "explorer"}
            except Exception as exc2:
                return {"ok": False, "uri": uri, "error": f"{exc}; {exc2}"}

    @app.post("/api/bt/test_audio")
    async def api_bt_test_audio(body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = body or {}
        text = str(payload.get("text") or "蓝牙音频通道测试正常").strip()
        # If BT session is active, also send a crisp 180ms 880Hz pcm_chunk tone directly over RFCOMM
        bt_chunks_sent = 0
        if svc.gateway.has_bt_session():
            import math
            import struct

            samples = 960  # 60ms @ 16kHz (1920 bytes)
            pcm = bytearray()
            for i in range(samples):
                val = int(12000 * math.sin(2.0 * math.pi * 880.0 * (i / 16000.0)))
                pcm.extend(struct.pack("<h", val))
            b64 = base64.b64encode(bytes(pcm)).decode("ascii")
            for _ in range(3):
                if await svc.gateway.send_to_bt({"type": "pcm_chunk", "audio_b64": b64}):
                    bt_chunks_sent += 1
            return {
                "ok": bt_chunks_sent > 0,
                "transport": "bt_rfcomm",
                "chunks_sent": bt_chunks_sent,
                "bt_connected": True,
            }
        tts_res = await svc.speak_to_wand(text)
        return {
            **tts_res,
            "transport": svc.get_status_snapshot().get("transport", "offline"),
            "bt_connected": False,
        }

    @app.post("/api/audio_stream/start")
    async def api_audio_stream_start(body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = body or {}
        return await svc.start_audio_stream(
            device=payload.get("device"),
            target_ip=payload.get("target_ip"),
            transport=payload.get("transport"),
        )

    @app.post("/api/audio_stream/stop")
    async def api_audio_stream_stop() -> Dict[str, Any]:
        return await svc.stop_audio_stream()

    @app.post("/api/audio_stream/toggle")
    async def api_audio_stream_toggle(body: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = body or {}
        return await svc.toggle_audio_stream(
            device=payload.get("device"),
            target_ip=payload.get("target_ip"),
            transport=payload.get("transport"),
        )

    @app.post("/api/test/ptt")
    async def api_test_ptt(body: PTTTestModel) -> Dict[str, Any]:
        return await svc.process_ptt_audio(
            mode=body.mode,
            audio_b64=body.audio_b64 or "",
            direct_text=body.text,
            dry_run=body.dry_run_input,
        )

    @app.post("/api/test/mouse")
    async def api_test_mouse(pkt: Dict[str, Any]) -> Dict[str, Any]:
        pkt.setdefault("t", "m")
        return svc.handle_mouse_packet(pkt, source="http_test")

    @app.post("/api/chat/clear")
    async def api_clear_chat() -> Dict[str, Any]:
        cleared = svc.agent.clear_history()
        svc.log_event(f"Cleared multi-turn agent_chat history ({cleared} messages)")
        await svc.broadcast_console({"type": "status", "data": svc.get_status_snapshot()})
        return {"ok": True, "cleared_messages": cleared}

    @app.get("/api/history")
    async def api_history() -> Dict[str, Any]:
        return {
            "ok": True,
            "voice_history": list(svc.voice_history),
            "approval_history": list(svc.approval_history),
            "event_logs": list(svc.event_logs),
        }

    @app.get("/api/key-bindings")
    async def api_get_key_bindings() -> Dict[str, Any]:
        return {"ok": True, "key_bindings": svc.get_key_bindings()}

    @app.post("/api/key-bindings")
    async def api_update_key_bindings(body: Dict[str, Any]) -> Dict[str, Any]:
        # Accept either {"default_mode": {...}, "mouse_mode": {...}} or {"key_bindings": {...}}
        incoming = body.get("key_bindings") if isinstance(body.get("key_bindings"), dict) else body
        if not isinstance(incoming, dict):
            raise HTTPException(status_code=400, detail="key_bindings payload must be a JSON object")
        merged = svc.get_key_bindings()
        for mode_k, mode_v in incoming.items():
            if mode_k in ("default_mode", "mouse_mode") and isinstance(mode_v, dict):
                merged[mode_k].update(mode_v)
            elif mode_k not in ("ok",):
                merged[mode_k] = mode_v
        svc.config.update({"key_bindings": merged})
        delivered = await svc.push_key_bindings_to_wand()
        svc.log_event(f"Updated key_bindings and synced to {delivered} pen(s)")
        await svc.broadcast_console({"type": "status", "data": svc.get_status_snapshot()})
        return {"ok": True, "key_bindings": merged, "delivered": delivered}

    @app.post("/api/test/key-action")
    async def api_test_key_action(body: Dict[str, Any]) -> Dict[str, Any]:
        action = str(body.get("action") or body.get("combo") or "").strip()
        key = str(body.get("key") or "test")
        mode = str(body.get("mode") or "default_mode")
        dry_run = bool(body.get("dry_run_input", False) or svc.dry_run_input)
        return await svc.execute_key_action(action=action, key=key, mode=mode, dry_run=dry_run)

    @app.get("/api/config")
    async def api_get_config() -> Dict[str, Any]:
        return {"ok": True, "config": svc.config.all(mask_secrets=True)}

    @app.post("/api/config")
    async def api_update_config(patch: Dict[str, Any]) -> Dict[str, Any]:
        if "bt_mac" in patch and patch["bt_mac"]:
            norm = normalize_bt_mac(str(patch["bt_mac"]))
            if not norm:
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": "蓝牙 MAC 地址格式应为 AA:BB:CC:DD:EE:FF"},
                )
            patch["bt_mac"] = norm

        # Merge nested key_bindings safely if included in general /api/config patch
        sync_bindings = False
        if isinstance(patch.get("key_bindings"), dict):
            merged_kb = svc.get_key_bindings()
            for mode_k, mode_v in patch["key_bindings"].items():
                if mode_k in ("default_mode", "mouse_mode") and isinstance(mode_v, dict):
                    merged_kb[mode_k].update(mode_v)
                else:
                    merged_kb[mode_k] = mode_v
            patch["key_bindings"] = merged_kb
            sync_bindings = True
            # Keep vol_down_mode aligned if vol_down was edited directly via key_bindings
            vd = merged_kb.get("default_mode", {}).get("vol_down")
            if "vol_down_mode" not in patch:
                if vd == "toggle_voice_mode":
                    patch["vol_down_mode"] = "voice_mode"
                elif vd in ("ptt_agent_chat", "agent_chat"):
                    patch["vol_down_mode"] = "agent_chat"

        if "vol_down_mode" in patch:
            vdm = str(patch["vol_down_mode"] or "").strip().lower()
            if vdm not in ("agent_chat", "voice_mode"):
                return JSONResponse(
                    status_code=400,
                    content={"ok": False, "error": "vol_down_mode must be 'agent_chat' or 'voice_mode'"},
                )
            patch["vol_down_mode"] = vdm
            merged_kb = patch.get("key_bindings") if isinstance(patch.get("key_bindings"), dict) else svc.get_key_bindings()
            merged_kb.setdefault("default_mode", {})
            merged_kb["default_mode"]["vol_down"] = (
                "toggle_voice_mode" if vdm == "voice_mode" else "ptt_agent_chat"
            )
            patch["key_bindings"] = merged_kb
            sync_bindings = True

        sync_volume = False
        if "speaker_volume" in patch:
            patch["speaker_volume"] = clamp_speaker_volume(patch["speaker_volume"], default=80)
            sync_volume = True

        sync_notify = False
        if "notify_on_complete" in patch:
            patch["notify_on_complete"] = svc.normalize_notify_mode(
                patch["notify_on_complete"], default=svc.get_notify_on_complete()
            )
            sync_notify = True
        if "notify_on_approval" in patch:
            patch["notify_on_approval"] = svc.normalize_notify_mode(
                patch["notify_on_approval"], default=svc.get_notify_on_approval()
            )
            sync_notify = True

        ls_cfg_trigger = False
        raw_ls_addr = patch.get("antigravity_ls_address")
        if isinstance(raw_ls_addr, str) and raw_ls_addr.strip():
            clean_addr = raw_ls_addr.strip()
            if clean_addr != svc._active_ls_address or svc.ls_stale:
                ls_cfg_trigger = True
            svc._latest_state_ls_address = clean_addr
            patch["antigravity_ls_address"] = clean_addr
        raw_csrf = patch.get("antigravity_csrf_token")
        if isinstance(raw_csrf, str) and raw_csrf.strip() and "..." not in raw_csrf and raw_csrf != "****":
            clean_csrf = raw_csrf.strip()
            if clean_csrf != svc._active_csrf_token or svc.ls_stale:
                ls_cfg_trigger = True
            svc._latest_state_csrf_token = clean_csrf
            patch["antigravity_csrf_token"] = clean_csrf

        svc.config.update(patch)
        if ls_cfg_trigger:
            svc._schedule_ls_resync(push_to_wand=True)
        if sync_bindings:
            await svc.push_key_bindings_to_wand()
        if sync_volume:
            await svc.push_volume_to_wand()
        if sync_notify:
            await svc.push_hud_state_to_wand(speak_text="")
        # Also mirror approve_all_commands into ~/.gemini/vibewand_quota.json if toggled
        if "approve_all_commands" in patch:
            q_data = read_quota_file()
            if q_data:
                q_data["approve_all_commands"] = bool(patch["approve_all_commands"])
                try:
                    from config import QUOTA_PATH
                    import json

                    QUOTA_PATH.write_text(
                        json.dumps(q_data, ensure_ascii=False, indent=2), encoding="utf-8"
                    )
                except Exception:
                    pass

        svc.log_event("Updated Host Bridge configuration")
        await svc.broadcast_console({"type": "status", "data": svc.get_status_snapshot()})
        return {"ok": True, "config": svc.config.all(mask_secrets=True)}

    @app.post("/api/adb/reverse")
    async def api_adb_reverse() -> Dict[str, Any]:
        return await svc.setup_adb_reverse(silent=False)

    @app.post("/api/sogou-revival/{action}")
    async def api_sogou_revival(action: str) -> Dict[str, Any]:
        if action == "start":
            return svc.start_sogou_revival()
        if action == "stop":
            return svc.stop_sogou_revival()
        snap = svc.get_status_snapshot()
        return {"ok": True, **snap["sogou_revival"]}

    @app.websocket("/ws/console")
    async def ws_console(ws: WebSocket) -> None:
        await ws.accept()
        svc.console_ws.add(ws)
        try:
            await ws.send_json(
                {
                    "type": "init",
                    "status": svc.get_status_snapshot(),
                    "voice_history": list(svc.voice_history),
                    "approval_history": list(svc.approval_history),
                    "event_logs": list(svc.event_logs),
                }
            )
            while True:
                data = await ws.receive_text()
                if data == "ping":
                    await ws.send_json({"type": "pong"})
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            svc.console_ws.discard(ws)

    return app
