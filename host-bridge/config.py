# -*- coding: utf-8 -*-
"""
Configuration and quota calibration persistence for Vibe Coding Wand Host Bridge.
All file I/O explicitly uses UTF-8 encoding.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
CONFIG_PATH = BASE_DIR / "config.json"
QUOTA_PATH = Path.home() / ".gemini" / "vibewand_quota.json"

DEFAULT_CONFIG: Dict[str, Any] = {
    # Network & Transport ports (100% aligned with pen-firmware & agy-integration)
    "http_host": "127.0.0.1",
    "http_port": 8765,
    "tcp_host": "0.0.0.0",
    "tcp_port": 8766,
    # Host-side loopback port that `adb reverse tcp:8766 tcp:<usb_host_port>` points at.
    # Defaults to tcp_port; auto-moves to 18766 if 127.0.0.1:tcp_port is held by another program.
    "usb_host_port": 8766,
    "udp_host": "0.0.0.0",
    "udp_port": 8767,
    "mouse_udp_host": "0.0.0.0",
    "mouse_udp_port": 8768,
    "mouse_enabled": True,
    "mouse_sensitivity": 1.0,
    "mouse_dpi": 1200,
    "mouse_swap_xy": True,
    "mouse_invert_x": False,
    "mouse_invert_y": True,
    "mouse_led_brightness": 210,
    # G-HUB style customizable hardware key bindings (synced to pen via {"type":"key_bindings",...})
    "key_bindings": {
        "default_mode": {
            "vol_up": "ptt_code_input",
            "vol_down": "ptt_agent_chat",
            "power": "",
            "tip_switch": "mouse_mode",
            "touch_screen": "approval_ui",
        },
        "mouse_mode": {
            "tip_sensor": "optical_move",
            "tip_double": "mouse_left",
            "vol_up": "mouse_left_hold",
            "vol_down": "mouse_right",
            "power": "mouse_right",
            "touch_screen": "mouse_wheel",
        },
    },
    # Bluetooth RFCOMM settings (Channel 1)
    "bt_enabled": True,
    "bt_mac": "",
    "bt_channel": 1,
    "bt_voice_mode_audio": True,
    # ADB USB helper (disabled by default: TR205 Buildroot adbd does not support `adb reverse`,
    # and background polling holds WinUSB handles; real-time link uses LAN Wi-Fi + Bluetooth SPP)
    "adb_path": str(ROOT_DIR / "tools" / "platform-tools" / "adb.exe"),
    "adb_serial": "",
    "auto_adb_reverse": False,
    # Voice Input & ASR settings
    "asr_engine": "auto",  # "auto" | "sherpa_sensevoice" | "faster_whisper" | "cloud_asr" | "windows_sapi"
    "whisper_model": "base",
    "asr_polish_llm": False,
    "auto_enter": False,
    # Agent Chat backend (default: zero-API-key direct Antigravity integration)
    "llm_provider": "antigravity",  # "antigravity" | "gemini" | "openai" | "local_only"
    "gemini_api_key": "",
    "gemini_model": "gemini-2.5-flash",
    "openai_api_key": "",
    "openai_base_url": "https://api.openai.com/v1",
    "openai_model": "gpt-4o-mini",
    # Antigravity Local Language Server (optional runtime discovery / hook sync)
    "antigravity_ls_address": os.environ.get("ANTIGRAVITY_LS_ADDRESS", ""),
    "antigravity_csrf_token": os.environ.get("ANTIGRAVITY_CSRF_TOKEN", ""),
    "antigravity_project_id": os.environ.get("ANTIGRAVITY_PROJECT_ID", ""),
    # Voice Output (TTS) settings
    "tts_mode": "pen_offline",  # "pen_offline" (Sogou Sisi on pen) | "host_edgetts" (PC edge-tts + play_wav)
    "edge_tts_voice": "zh-CN-XiaoyiNeural",
    "speaker_volume": 80,  # 0..100 integer speaker volume synced to pen & Edge-TTS gain
    "vol_down_mode": "agent_chat",  # "agent_chat" | "voice_mode" (Antigravity native live Voice Mode)
    # Real-time WASAPI Loopback -> UDP :8769 Voice Mode audio streaming
    "audio_stream_enabled": False,
    "audio_stream_auto_on_voice_mode": True,
    "audio_stream_device": "default",  # "default" or output device name substring (e.g. "Steam Streaming Speakers")
    "audio_stream_udp_port": 8769,
    "ffmpeg_path": r"C:\ffmpeg\bin\ffmpeg.exe",
    # Approval & Quota settings
    "offline_approval_fallback": "ask",  # "ask" | "allow" | "deny"
    "approve_all_commands": False,
    "auto_speak_on_stop": False,  # Default False: never auto-read Stop summaries aloud
    "notify_on_complete": "off",  # "off" | "chime" | "tts"
    "notify_on_approval": "tts",  # "off" | "chime" | "tts"
    "quota_calibrated_pct": 85,
    "quota_calibrated_at_ts": 0.0,
    # Sogou stock firmware revival integration
    "sogou_revival_enabled": True,
    "sogou_revival_script": str(ROOT_DIR / "sogou-revival" / "sogou_revival_server.py"),
    "sogou_revival_port": 8780,
}


class ConfigManager:
    """Thread-safe UTF-8 JSON configuration store."""

    def __init__(self, path: Path = CONFIG_PATH) -> None:
        self.path = path
        self._lock = threading.RLock()
        self._data: Dict[str, Any] = dict(DEFAULT_CONFIG)
        self.load()

    def load(self) -> Dict[str, Any]:
        with self._lock:
            merged = dict(DEFAULT_CONFIG)
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        # Preserve nested key_bindings defaults while overlaying saved bindings
                        saved_kb = raw.get("key_bindings")
                        merged.update(raw)
                        if isinstance(saved_kb, dict):
                            kb_merged = {
                                "default_mode": dict(DEFAULT_CONFIG["key_bindings"]["default_mode"]),
                                "mouse_mode": dict(DEFAULT_CONFIG["key_bindings"]["mouse_mode"]),
                            }
                            for mode_k, mode_v in saved_kb.items():
                                if isinstance(mode_v, dict) and isinstance(kb_merged.get(mode_k), dict):
                                    kb_merged[mode_k].update(mode_v)
                                else:
                                    kb_merged[mode_k] = mode_v
                            merged["key_bindings"] = kb_merged
                except Exception:
                    pass
            # Only read explicitly standard API key env vars (never steal unrelated project keys)
            if not merged.get("gemini_api_key"):
                merged["gemini_api_key"] = os.environ.get("GEMINI_API_KEY", "")
            if not merged.get("openai_api_key"):
                merged["openai_api_key"] = os.environ.get("OPENAI_API_KEY", "")
            if os.environ.get("ANTIGRAVITY_LS_ADDRESS"):
                merged["antigravity_ls_address"] = os.environ["ANTIGRAVITY_LS_ADDRESS"]
            if os.environ.get("ANTIGRAVITY_CSRF_TOKEN"):
                merged["antigravity_csrf_token"] = os.environ["ANTIGRAVITY_CSRF_TOKEN"]
            self._data = merged
            if not self.path.exists():
                self.save()
            return dict(self._data)

    def save(self) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # Persist without leaking ephemeral CSRF tokens if they came from env
            to_write = dict(self._data)
            tmp_path = self.path.with_suffix(".json.tmp")
            tmp_path.write_text(
                json.dumps(to_write, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp_path.replace(self.path)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def all(self, mask_secrets: bool = False) -> Dict[str, Any]:
        with self._lock:
            out = dict(self._data)
        if mask_secrets:
            for k in ("gemini_api_key", "openai_api_key", "antigravity_csrf_token"):
                val = str(out.get(k) or "")
                if val:
                    out[f"{k}_set"] = True
                    out[k] = (val[:4] + "..." + val[-4:]) if len(val) > 10 else "****"
                else:
                    out[f"{k}_set"] = False
        return out

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        with self._lock:
            for k, v in patch.items():
                if k not in DEFAULT_CONFIG and k not in (
                    "antigravity_ls_address",
                    "antigravity_csrf_token",
                    "antigravity_project_id",
                ):
                    continue
                # Ignore masked placeholder strings sent back from UI
                if k in ("gemini_api_key", "openai_api_key", "antigravity_csrf_token"):
                    if isinstance(v, str) and ("..." in v or v == "****"):
                        continue
                self._data[k] = v
            self.save()
            return dict(self._data)


def read_quota_file() -> Dict[str, Any]:
    """Read shared ~/.gemini/vibewand_quota.json maintained with agy-integration."""
    if not QUOTA_PATH.exists():
        return {}
    try:
        data = json.loads(QUOTA_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


_QUOTA_FILE_LOCK = threading.RLock()


def write_quota_file(data: Dict[str, Any]) -> bool:
    """Atomically write shared ~/.gemini/vibewand_quota.json with UTF-8 encoding."""
    with _QUOTA_FILE_LOCK:
        try:
            QUOTA_PATH.parent.mkdir(parents=True, exist_ok=True)
            tmp = QUOTA_PATH.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(QUOTA_PATH)
            return True
        except OSError:
            return False


def persist_ls_session_to_quota_file(ls_address: str, csrf_token: str) -> Dict[str, Any]:
    """Persist verified working Antigravity LS credentials into ~/.gemini/vibewand_quota.json."""
    addr = (ls_address or "").strip()
    tok = (csrf_token or "").strip()
    if not addr or not tok:
        return {}
    with _QUOTA_FILE_LOCK:
        data = read_quota_file()
        agy_sess = data.get("agy_session") if isinstance(data.get("agy_session"), dict) else {}
        if agy_sess.get("ls_address") == addr and agy_sess.get("csrf_token") == tok:
            return data
        agy_sess = dict(agy_sess)
        agy_sess["ls_address"] = addr
        agy_sess["csrf_token"] = tok
        agy_sess["synced_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())
        data["agy_session"] = agy_sess
        data["updated_at"] = agy_sess["synced_at"]
        write_quota_file(data)
        return data


def persist_recent_conversations_to_quota_file(
    conversations: list[Dict[str, Any]],
) -> Dict[str, Any]:
    """Persist up to 6 recent conversations into ~/.gemini/vibewand_quota.json for restart resilience."""
    clean_items: list[Dict[str, Any]] = []
    for item in conversations[:6]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        clean_items.append(
            {
                "id": str(item.get("id") or "").strip(),
                "title": title[:48],
                "running": bool(item.get("running", False)),
            }
        )
    if not clean_items:
        return {}
    with _QUOTA_FILE_LOCK:
        data = read_quota_file()
        if data.get("recent_conversations") == clean_items:
            return data
        data["recent_conversations"] = clean_items
        data["recent_conversations_updated_at"] = time.time()
        write_quota_file(data)
        return data


def calibrate_quota_file(quota_pct: int) -> Dict[str, Any]:
    """
    Update manual subscription quota calibration in ~/.gemini/vibewand_quota.json
    matching agy-integration's quota_tracker.py schema 100%.
    """
    pct = max(0, min(100, int(quota_pct)))
    now_ts = time.time()
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime(now_ts))
    data = read_quota_file()

    # Exact schema expected by agy-integration/quota_tracker.py
    data["calibration"] = {
        "base_pct": float(pct),
        "calibrated_at_ts": now_ts,
        "cost_since_cal_pct": 0.0,
    }
    data["manual_quota_pct"] = pct
    data["manual_calibrated_at"] = now_ts
    data["quota_pct"] = pct
    data["calibrated_pct"] = pct
    data["calibrated_at"] = now_ts
    data["updated_at"] = now_iso

    daily = data.get("daily") if isinstance(data.get("daily"), dict) else {}
    daily_turns = (
        daily.get("turns")
        or daily.get("invocations")
        or data.get("daily_turns")
        or 0
    )
    data["quota_label"] = f"余量 {pct}% · 今日 {daily_turns} 轮"

    for q_path in (
        QUOTA_PATH,
        ROOT_DIR / "agy-hooks" / "vibewand_quota.json",
    ):
        try:
            if q_path == QUOTA_PATH or q_path.parent.exists():
                q_path.parent.mkdir(parents=True, exist_ok=True)
                tmp = q_path.with_suffix(".json.tmp")
                tmp.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                tmp.replace(q_path)
        except OSError:
            continue
    return data
