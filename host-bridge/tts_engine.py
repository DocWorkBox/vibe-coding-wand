# -*- coding: utf-8 -*-
"""
Dual-Mode Voice Output Engine for Vibe Coding Wand Host Bridge.

1. pen_offline (Default, <50ms dispatch):
   Sends {"type": "tts_speak", "text": "..."} so the pen's local Sogou Neural TTS ("思思")
   synthesizes and plays offline immediately via /tmp/sgxserver.socket.tts.
2. host_edgetts (High-realism PC synthesis):
   Synthesizes speech with Microsoft Edge Neural TTS (edge-tts) + ffmpeg in memory into
   standard 16kHz mono 16-bit PCM WAV and sends {"type": "play_wav", "audio_b64": "..."}.
   Automatically falls back to pen_offline if internet/edge-tts is unreachable.
"""

from __future__ import annotations

import asyncio
import base64
import io
import os
import re
import wave
from typing import Any, Dict, List, Optional

import numpy as np

from config import ConfigManager


def clamp_speaker_volume(volume: Any, default: int = 80) -> int:
    try:
        return max(0, min(100, int(round(float(volume)))))
    except (TypeError, ValueError):
        return default


def compute_volume_gain(volume: int) -> float:
    """Perceptual loudness gain curve: 0% -> 0.0, 20% -> ~0.11x, 80% -> ~0.90x, 100% -> 1.25x."""
    vol = clamp_speaker_volume(volume)
    if vol <= 0:
        return 0.0
    return round(((vol / 100.0) ** 1.5) * 1.25, 4)


def scale_wav_pcm16(wav_bytes: bytes, gain: float) -> bytes:
    """Apply clipping-safe perceptual volume scaling to standard 16-bit PCM WAV bytes."""
    if not wav_bytes or abs(gain - 1.0) < 1e-4:
        return wav_bytes
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as rf:
            params = rf.getparams()
            raw = rf.readframes(rf.getnframes())
        if params.sampwidth != 2 or not raw:
            return wav_bytes
        arr = np.frombuffer(raw, dtype="<i2").astype(np.float32)
        scaled = np.clip(np.round(arr * float(gain)), -32768.0, 32767.0).astype("<i2")
        out_buf = io.BytesIO()
        with wave.open(out_buf, "wb") as wf:
            wf.setparams(params)
            wf.writeframes(scaled.tobytes())
        return out_buf.getvalue()
    except Exception:
        return wav_bytes

TTS_VOICE_PRESETS: List[Dict[str, str]] = [
    {
        "id": "sogou_sisi",
        "mode": "pen_offline",
        "voice": "sogou_sisi",
        "label": "词典笔原生离线 · 思思 (Sogou Offline <50ms)",
    },
    {
        "id": "zh-CN-XiaoyiNeural",
        "mode": "host_edgetts",
        "voice": "zh-CN-XiaoyiNeural",
        "label": "桌宠元气少女 · 晓伊 (zh-CN-XiaoyiNeural) [小反推荐]",
    },
    {
        "id": "zh-CN-XiaoxiaoNeural",
        "mode": "host_edgetts",
        "voice": "zh-CN-XiaoxiaoNeural",
        "label": "自然温柔女声 · 晓晓 (zh-CN-XiaoxiaoNeural)",
    },
    {
        "id": "zh-CN-YunxiNeural",
        "mode": "host_edgetts",
        "voice": "zh-CN-YunxiNeural",
        "label": "清朗极客男声 · 云希 (zh-CN-YunxiNeural)",
    },
    {
        "id": "zh-CN-YunjianNeural",
        "mode": "host_edgetts",
        "voice": "zh-CN-YunjianNeural",
        "label": "沉稳播音男声 · 云健 (zh-CN-YunjianNeural)",
    },
    {
        "id": "zh-CN-liaoning-XiaobeiNeural",
        "mode": "host_edgetts",
        "voice": "zh-CN-liaoning-XiaobeiNeural",
        "label": "快乐东北话 · 晓北 (zh-CN-liaoning-XiaobeiNeural)",
    },
]


def sanitize_spoken_text(text: str, max_chars: int = 160) -> str:
    """Strip markdown symbols and code fences so TTS sounds natural and concise."""
    if not text:
        return ""
    cleaned = re.sub(r"```[\s\S]*?```", " 代码片段 ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"[*_#~>|]", " ", cleaned)
    cleaned = re.sub(r"https?://\S+", "链接", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip("，,、 ") + "。"
    return cleaned


class TTSEngine:
    def __init__(self, config: ConfigManager) -> None:
        self.config = config

    async def synthesize_edge_wav_16k(
        self,
        text: str,
        voice: Optional[str] = None,
        volume: Optional[int] = None,
    ) -> Optional[bytes]:
        """Synthesize MP3 chunks via edge-tts and convert in-memory to 16kHz mono S16_LE WAV via ffmpeg."""
        vol = clamp_speaker_volume(
            self.config.get("speaker_volume", 80) if volume is None else volume
        )
        if vol <= 0:
            return None
        gain = compute_volume_gain(vol)

        spoken = sanitize_spoken_text(text, max_chars=240)
        if not spoken:
            return None

        try:
            import edge_tts
        except ImportError:
            return None

        chosen_voice = voice or str(self.config.get("edge_tts_voice", "zh-CN-XiaoyiNeural"))
        mp3_chunks = bytearray()
        try:
            communicate = edge_tts.Communicate(spoken, chosen_voice)
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    mp3_chunks.extend(chunk["data"])
        except Exception:
            return None

        if not mp3_chunks:
            return None

        ffmpeg_cfg = str(self.config.get("ffmpeg_path", r"C:\ffmpeg\bin\ffmpeg.exe"))
        exe = ffmpeg_cfg if os.path.exists(ffmpeg_cfg) else "ffmpeg"

        def _convert(raw_mp3: bytes) -> Optional[bytes]:
            import subprocess
            import sys

            run_kwargs: Dict[str, Any] = {
                "input": raw_mp3,
                "capture_output": True,
                "timeout": 12,
            }
            if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
                run_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            proc = subprocess.run(
                [
                    exe,
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-i",
                    "pipe:0",
                    "-af",
                    f"volume={gain:.4f}",
                    "-ar",
                    "16000",
                    "-ac",
                    "1",
                    "-sample_fmt",
                    "s16",
                    "-f",
                    "wav",
                    "pipe:1",
                ],
                **run_kwargs,
            )
            if proc.returncode == 0 and proc.stdout.startswith(b"RIFF"):
                return proc.stdout
            return None

        return await asyncio.to_thread(_convert, bytes(mp3_chunks))

    async def build_wand_tts_payload(
        self,
        text: str,
        override_mode: Optional[str] = None,
        override_voice: Optional[str] = None,
        override_volume: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Build the NDJSON message dict to send to the pen:
        either {"type": "tts_speak", "text": "..."} or {"type": "play_wav", "audio_b64": "..."}.
        Returns None when speaker_volume == 0 (muted).
        """
        vol = clamp_speaker_volume(
            self.config.get("speaker_volume", 80) if override_volume is None else override_volume
        )
        if vol <= 0:
            return None

        spoken = sanitize_spoken_text(text)
        if not spoken:
            return None

        mode = (override_mode or str(self.config.get("tts_mode", "pen_offline"))).lower()
        if mode == "host_edgetts":
            wav_bytes = await self.synthesize_edge_wav_16k(
                spoken, voice=override_voice, volume=vol
            )
            if wav_bytes:
                return {
                    "type": "play_wav",
                    "audio_b64": base64.b64encode(wav_bytes).decode("ascii"),
                }

        # Default & automatic fallback: pen local Sogou Neural TTS ("思思")
        return {
            "type": "tts_speak",
            "text": spoken,
        }
