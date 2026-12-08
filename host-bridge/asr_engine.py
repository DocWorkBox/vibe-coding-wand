# -*- coding: utf-8 -*-
"""
Ultra-fast Hybrid ASR Engine for Vibe Coding Wand Host Bridge.

Supports:
1. Primary Local Ultra-Fast Engine: sherpa-onnx SenseVoiceSmall int8 (~150-300ms on CPU,
   native Mandarin + English mixed code terminology + ITN punctuation).
2. Secondary Local Engine: faster-whisper (int8 CTranslate2, code-term initial_prompt).
3. Optional Cloud Spoken-to-Prompt Polish via Gemini / OpenAI API.
"""

from __future__ import annotations

import io
import os
import re
import subprocess
import threading
import time
import wave
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import httpx
import numpy as np

from config import BASE_DIR, ConfigManager

SENSEVOICE_DIR = BASE_DIR / "models" / "sensevoice"

# SenseVoice sometimes emits special tags like <|zh|><|NEUTRAL|><|Speech|> depending on version
_TAG_RE = re.compile(r"<\|[^|>]+\|>")

# Spoken code-term normalization table for cleaner Vibe Coding prompts
_CODE_TERM_FIXES = [
    (re.compile(r"\bfast\s+api\b", re.IGNORECASE), "FastAPI"),
    (re.compile(r"\btype\s+script\b", re.IGNORECASE), "TypeScript"),
    (re.compile(r"\bjava\s+script\b", re.IGNORECASE), "JavaScript"),
    (re.compile(r"\bweb\s+socket(s?)\b", re.IGNORECASE), r"WebSocket\1"),
    (re.compile(r"\banti\s*gravity\b", re.IGNORECASE), "Antigravity"),
    (re.compile(r"\bgit\s+hub\b", re.IGNORECASE), "GitHub"),
    (re.compile(r"\bpull\s+request\b", re.IGNORECASE), "PR"),
]


def decode_wav_to_float32_16k(
    wav_bytes: bytes, ffmpeg_path: str = r"C:\ffmpeg\bin\ffmpeg.exe"
) -> Tuple[np.ndarray, float, float]:
    """
    Decode WAV bytes into 16kHz mono float32 numpy array in [-1.0, 1.0].
    Returns (samples, duration_sec, rms).
    Fast-paths standard 16kHz mono 16-bit PCM WAV directly in memory without subprocess!
    """
    if not wav_bytes:
        return np.zeros(0, dtype=np.float32), 0.0, 0.0

    # Fast path: standard 16-bit PCM WAV via Python stdlib wave
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            n_channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            framerate = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
            if sampwidth == 2 and n_frames > 0:
                arr = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
                if n_channels > 1:
                    arr = arr.reshape(-1, n_channels).mean(axis=1)
                if framerate != 16000 and len(arr) > 1:
                    # Linear resample to 16000 Hz
                    duration = len(arr) / float(framerate)
                    target_len = max(1, int(round(duration * 16000)))
                    arr = np.interp(
                        np.linspace(0, len(arr) - 1, target_len),
                        np.arange(len(arr)),
                        arr,
                    ).astype(np.float32)
                duration_sec = len(arr) / 16000.0
                rms = float(np.sqrt(np.mean(arr * arr))) if len(arr) else 0.0
                return arr, duration_sec, rms
    except Exception:
        pass

    # Fallback: soundfile
    try:
        import soundfile as sf

        arr, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32", always_2d=False)
        if arr.ndim > 1:
            arr = arr.mean(axis=1)
        if sr != 16000 and len(arr) > 1:
            duration = len(arr) / float(sr)
            target_len = max(1, int(round(duration * 16000)))
            arr = np.interp(
                np.linspace(0, len(arr) - 1, target_len),
                np.arange(len(arr)),
                arr,
            ).astype(np.float32)
        duration_sec = len(arr) / 16000.0
        rms = float(np.sqrt(np.mean(arr * arr))) if len(arr) else 0.0
        return arr, duration_sec, rms
    except Exception:
        pass

    # Ultimate fallback: ffmpeg decode any audio container (webm/ogg/mp3/wav) -> s16le 16kHz mono
    exe = ffmpeg_path if os.path.exists(ffmpeg_path) else "ffmpeg"
    run_kwargs: Dict[str, Any] = {
        "input": wav_bytes,
        "capture_output": True,
        "timeout": 10,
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
            "-ar",
            "16000",
            "-ac",
            "1",
            "-f",
            "s16le",
            "pipe:1",
        ],
        **run_kwargs,
    )
    if proc.returncode == 0 and proc.stdout:
        arr = np.frombuffer(proc.stdout, dtype="<i2").astype(np.float32) / 32768.0
        duration_sec = len(arr) / 16000.0
        rms = float(np.sqrt(np.mean(arr * arr))) if len(arr) else 0.0
        return arr, duration_sec, rms

    return np.zeros(0, dtype=np.float32), 0.0, 0.0


def clean_code_transcript(text: str) -> str:
    """Clean ASR tags and normalize common developer terms."""
    out = _TAG_RE.sub("", text or "").strip()
    for pat, repl in _CODE_TERM_FIXES:
        out = pat.sub(repl, out)
    # Collapse excess spaces while keeping space between ASCII words
    out = re.sub(r"[ \t]{2,}", " ", out).strip()
    return out


class ASREngine:
    """Thread-safe local ASR engine with lazy/warmup initialization."""

    def __init__(self, config: ConfigManager) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._sherpa_rec: Any = None
        self._whisper_model: Any = None
        self._whisper_loaded_name: Optional[str] = None
        self.active_backend: str = "initializing"
        self.ready: bool = False
        self.last_error: str = ""

    def _has_sensevoice_files(self) -> Tuple[Optional[Path], Optional[Path]]:
        model_int8 = SENSEVOICE_DIR / "model.int8.onnx"
        model_fp32 = SENSEVOICE_DIR / "model.onnx"
        tokens = SENSEVOICE_DIR / "tokens.txt"
        model_path = model_int8 if model_int8.exists() else (model_fp32 if model_fp32.exists() else None)
        if model_path and tokens.exists():
            return model_path, tokens
        return None, None

    def warmup(self) -> str:
        """Preload preferred local ASR model so first PTT press has sub-second latency."""
        pref = str(self.config.get("asr_engine", "auto")).lower()
        with self._lock:
            if pref in ("auto", "sherpa_sensevoice"):
                model_path, tokens_path = self._has_sensevoice_files()
                if model_path and tokens_path:
                    try:
                        import sherpa_onnx

                        threads = max(2, min(8, os.cpu_count() or 4))
                        self._sherpa_rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                            model=str(model_path),
                            tokens=str(tokens_path),
                            num_threads=threads,
                            sample_rate=16000,
                            use_itn=True,
                            language="auto",
                        )
                        # Execute dummy inference pass to pre-warm ONNX Runtime memory arenas (<150ms first real call)
                        warm_stream = self._sherpa_rec.create_stream()
                        warm_stream.accept_waveform(16000, np.zeros(8000, dtype=np.float32))
                        self._sherpa_rec.decode_stream(warm_stream)
                        self.active_backend = "sherpa_sensevoice_int8"
                        self.ready = True
                        return self.active_backend
                    except Exception as exc:
                        self.last_error = f"SenseVoice init failed: {exc}"

            if pref in ("auto", "faster_whisper", "sherpa_sensevoice"):
                try:
                    from faster_whisper import WhisperModel

                    model_name = str(self.config.get("whisper_model", "base"))
                    threads = max(2, min(6, (os.cpu_count() or 4) // 2))
                    self._whisper_model = WhisperModel(
                        model_name,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=threads,
                    )
                    self._whisper_loaded_name = model_name
                    self.active_backend = f"faster_whisper_{model_name}"
                    self.ready = True
                    return self.active_backend
                except Exception as exc:
                    self.last_error = f"faster-whisper init failed: {exc}"

            self.active_backend = "fallback_only"
            return self.active_backend

    def transcribe_sync(self, wav_bytes: bytes) -> Dict[str, Any]:
        """Synchronous transcription (run inside asyncio.to_thread)."""
        t0 = time.perf_counter()
        samples, duration_s, rms = decode_wav_to_float32_16k(
            wav_bytes,
            ffmpeg_path=str(self.config.get("ffmpeg_path", r"C:\ffmpeg\bin\ffmpeg.exe")),
        )
        if len(samples) < 1600 or duration_s < 0.12:
            return {
                "ok": False,
                "text": "",
                "reason": "audio_too_short",
                "duration_s": round(duration_s, 3),
                "rms": round(rms, 5),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                "backend": self.active_backend,
            }

        if rms < 0.0008:
            return {
                "ok": False,
                "text": "",
                "reason": "silence",
                "duration_s": round(duration_s, 3),
                "rms": round(rms, 5),
                "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                "backend": self.active_backend,
            }

        pref = str(self.config.get("asr_engine", "auto")).lower()

        # Ensure backend is loaded
        if not self.ready:
            self.warmup()

        # 1. Try sherpa-onnx SenseVoiceSmall int8 (fastest: ~150ms)
        if pref in ("auto", "sherpa_sensevoice"):
            if self._sherpa_rec is None:
                model_path, tokens_path = self._has_sensevoice_files()
                if model_path and tokens_path:
                    self.warmup()
            if self._sherpa_rec is not None:
                try:
                    stream = self._sherpa_rec.create_stream()
                    stream.accept_waveform(16000, samples)
                    self._sherpa_rec.decode_stream(stream)
                    raw_text = getattr(stream.result, "text", "") or ""
                    text = clean_code_transcript(raw_text)
                    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                    return {
                        "ok": bool(text),
                        "text": text,
                        "raw_text": raw_text,
                        "duration_s": round(duration_s, 3),
                        "rms": round(rms, 5),
                        "latency_ms": elapsed_ms,
                        "backend": "sherpa_sensevoice_int8",
                    }
                except Exception as exc:
                    self.last_error = f"SenseVoice decode error: {exc}"

        # 2. Try faster-whisper
        if pref in ("auto", "faster_whisper", "sherpa_sensevoice"):
            desired_name = str(self.config.get("whisper_model", "base"))
            if self._whisper_model is None or self._whisper_loaded_name != desired_name:
                try:
                    from faster_whisper import WhisperModel

                    threads = max(2, min(6, (os.cpu_count() or 4) // 2))
                    self._whisper_model = WhisperModel(
                        desired_name,
                        device="cpu",
                        compute_type="int8",
                        cpu_threads=threads,
                    )
                    self._whisper_loaded_name = desired_name
                    self.active_backend = f"faster_whisper_{desired_name}"
                    self.ready = True
                except Exception as exc:
                    self.last_error = f"Whisper load error: {exc}"

            if self._whisper_model is not None:
                try:
                    segments, _info = self._whisper_model.transcribe(
                        samples,
                        beam_size=2,
                        vad_filter=True,
                        initial_prompt=(
                            "以下是Vibe Coding中英文混合代码开发语音输入："
                            "Python, Rust, TypeScript, FastAPI, Antigravity, Git, API, Bug, Debug, Component。"
                        ),
                    )
                    raw_text = "".join(seg.text for seg in segments)
                    text = clean_code_transcript(raw_text)
                    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
                    return {
                        "ok": bool(text),
                        "text": text,
                        "raw_text": raw_text,
                        "duration_s": round(duration_s, 3),
                        "rms": round(rms, 5),
                        "latency_ms": elapsed_ms,
                        "backend": f"faster_whisper_{self._whisper_loaded_name}",
                    }
                except Exception as exc:
                    self.last_error = f"Whisper transcribe error: {exc}"

        return {
            "ok": False,
            "text": "",
            "reason": self.last_error or "no_asr_backend_available",
            "duration_s": round(duration_s, 3),
            "rms": round(rms, 5),
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
            "backend": self.active_backend,
        }

    async def polish_prompt_if_enabled(self, text: str) -> str:
        """Optional cloud LLM spoken-disfluency cleanup for code_input prompts."""
        if not text or not self.config.get("asr_polish_llm", False):
            return text

        sys_prompt = (
            "你是 Vibe Coding 语音输入润色器。去除口头禅、重复词与停顿词，保留全部技术细节与中英文代码术语，"
            "直接输出干净的一句话开发指令，绝不添加解释或引号。"
        )
        gemini_key = str(self.config.get("gemini_api_key") or "").strip()
        openai_key = str(self.config.get("openai_api_key") or "").strip()

        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                if gemini_key:
                    model = str(self.config.get("gemini_model") or "gemini-2.5-flash")
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={gemini_key}"
                    resp = await client.post(
                        url,
                        json={
                            "systemInstruction": {"parts": [{"text": sys_prompt}]},
                            "contents": [{"role": "user", "parts": [{"text": text}]}],
                            "generationConfig": {"temperature": 0.1, "maxOutputTokens": 200},
                        },
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        cand = (
                            data.get("candidates", [{}])[0]
                            .get("content", {})
                            .get("parts", [{}])[0]
                            .get("text", "")
                            .strip()
                        )
                        if cand:
                            return cand
                elif openai_key:
                    base = str(self.config.get("openai_base_url") or "https://api.openai.com/v1").rstrip("/")
                    model = str(self.config.get("openai_model") or "gpt-4o-mini")
                    resp = await client.post(
                        f"{base}/chat/completions",
                        headers={"Authorization": f"Bearer {openai_key}"},
                        json={
                            "model": model,
                            "messages": [
                                {"role": "system", "content": sys_prompt},
                                {"role": "user", "content": text},
                            ],
                            "temperature": 0.1,
                            "max_tokens": 200,
                        },
                    )
                    if resp.status_code == 200:
                        cand = (
                            resp.json()
                            .get("choices", [{}])[0]
                            .get("message", {})
                            .get("content", "")
                            .strip()
                        )
                        if cand:
                            return cand
        except Exception:
            pass
        return text
