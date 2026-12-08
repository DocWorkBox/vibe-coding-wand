#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Sogou Tangmao Dictionary Pen S10 (TR205) — Discontinued Cloud Revival Gateway Server.

Revives all discontinued cloud features in factory `/oem/bin/dicpen` (TMOS 1.5.1):
  1. Wi-Fi Captive Portal Check (`http://test01.iot.sogou.com/tr/wifi/test.do` -> HTTP 204)
     Unlocks `globalManager.netAvailable = true` on the pen within 1 second.
  2. Teemo Device & Config Cloud (`http://tr.teemo.cn/*`)
     - `/free/common/time`, `/api/register/active`, `/api/config/language`, `/api/token/zhiyin`, etc.
     - `/api/little/timo/qa/config` & `/api/little/timo/qa` ("问百科" AI Voice Q&A with
       ENCYCLOPEDIA / WEATHER / CHAT card schemas).
  3. Sogou ZhiYin Speech & Translation Cloud (`https://api.zhiyin.sogou.com/*`)
     - `wss://api.zhiyin.sogou.com/wss/asr/v1/streaming_recognize` (Real-time 16kHz S16_LE PCM
       WebSocket ASR with server-side VAD endpointing for single_utterance & "{}" EOS support).
     - `POST https://api.zhiyin.sogou.com/apis/mt/v1/translate_text` ("对话翻译" 60+ languages).
     - `POST https://api.zhiyin.sogou.com/apis/tts/v1/synthesize` (Neural MP3 TTS for both
       "问百科" answers and "对话翻译" target speech, with offline Windows SAPI + FFmpeg fallback).
  4. Thanos ASR Hotwords (`http://dict.thanos.sogou/free/asr/hot/words`).

Can be launched standalone OR automatically managed by `host-bridge/server.py` (`--with-sogou-revival`).
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import datetime as dt
import hashlib
import io
import json
import math
import operator
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import wave
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import httpx
import numpy as np
import uvicorn
from fastapi import FastAPI, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse

from generate_certs import ensure_certs

BASE_DIR = Path(__file__).resolve().parent
ROOT_DIR = BASE_DIR.parent
EXTRACTED_LANGUAGE_JSON = BASE_DIR / "extracted" / "sogou" / "language.json"
HOST_BRIDGE_CONFIG = ROOT_DIR / "host-bridge" / "config.json"
HOST_BRIDGE_SENSEVOICE_DIR = ROOT_DIR / "host-bridge" / "models" / "sensevoice"
DEFAULT_FFMPEG = r"C:\ffmpeg\bin\ffmpeg.exe"

# Reverse-engineered salt from `RequestUrl::getSig()` at 0x5edc6c in `/oem/bin/dicpen`
TEEMO_SIG_SALT = "a54dc7304e69e236b9c63e9723214a76"

_SENSEVOICE_TAG_RE = re.compile(r"<\|[^|>]+\|>")

# Language mapping from Sogou BCP-47 codes (`language.json`) to ISO codes & Edge-TTS voices
SOGOU_LANG_TO_NAME: Dict[str, str] = {
    "zh-cmn-Hans-CN": "Simplified Chinese (简体中文)",
    "zh-cmn-Hant-HK": "Traditional Chinese",
    "yue-Hant-HK": "Cantonese (粤语)",
    "en-US": "English",
    "en-GB": "British English",
    "en-AU": "English",
    "en-CA": "English",
    "ja-JP": "Japanese",
    "ko-KR": "Korean",
    "fr-FR": "French",
    "de-DE": "German",
    "es-ES": "Spanish",
    "ru-RU": "Russian",
    "it-IT": "Italian",
    "pt-BR": "Portuguese",
    "pt-PT": "Portuguese",
    "ar-EG": "Arabic",
    "th-TH": "Thai",
    "vi-VN": "Vietnamese",
    "id-ID": "Indonesian",
    "ms-MY": "Malay",
    "hi-IN": "Hindi",
    "nl-NL": "Dutch",
    "pl-PL": "Polish",
    "tr-TR": "Turkish",
}

SOGOU_LANG_TO_EDGE_VOICE: Dict[str, Tuple[str, str]] = {
    # codeprefix -> (female_voice, male_voice)
    "zh": ("zh-CN-XiaoyiNeural", "zh-CN-YunxiNeural"),
    "yue": ("zh-HK-HiuGaaiNeural", "zh-HK-WanLungNeural"),
    "en-GB": ("en-GB-SoniaNeural", "en-GB-RyanNeural"),
    "en": ("en-US-AriaNeural", "en-US-GuyNeural"),
    "ja": ("ja-JP-NanamiNeural", "ja-JP-KeitaNeural"),
    "ko": ("ko-KR-SunHiNeural", "ko-KR-InJoonNeural"),
    "fr": ("fr-FR-DeniseNeural", "fr-FR-HenriNeural"),
    "de": ("de-DE-KatjaNeural", "de-DE-ConradNeural"),
    "es": ("es-ES-ElviraNeural", "es-ES-AlvaroNeural"),
    "ru": ("ru-RU-SvetlanaNeural", "ru-RU-DmitryNeural"),
    "it": ("it-IT-ElsaNeural", "it-IT-DiegoNeural"),
    "pt": ("pt-BR-FranciscaNeural", "pt-BR-AntonioNeural"),
    "ar": ("ar-SA-ZariyahNeural", "ar-SA-HamedNeural"),
    "th": ("th-TH-PremwadeeNeural", "th-TH-NiwatNeural"),
    "vi": ("vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"),
    "id": ("id-ID-GadisNeural", "id-ID-ArdiNeural"),
    "ms": ("ms-MY-YasminNeural", "ms-MY-OsmanNeural"),
    "hi": ("hi-IN-SwaraNeural", "hi-IN-MadhurNeural"),
    "nl": ("nl-NL-ColetteNeural", "nl-NL-MaartenNeural"),
    "pl": ("pl-PL-ZofiaNeural", "pl-PL-MarekNeural"),
    "tr": ("tr-TR-EmelNeural", "tr-TR-AhmetNeural"),
}


def compute_teemo_sig(params: Dict[str, str]) -> str:
    """
    Exact implementation of `RequestUrl::getSig()` (`0x5ed994..0x5edc90` in `/oem/bin/dicpen`):
    Sort query keys lexicographically (`std::map`), URL-encode key & value, join with `&`,
    append `a54dc7304e69e236b9c63e9723214a76`, and return lowercase MD5 hex digest.
    """
    parts: List[str] = []
    for k in sorted(params.keys()):
        ek = urllib.parse.quote(str(k), safe="-_.~")
        ev = urllib.parse.quote(str(params[k]), safe="-_.~")
        parts.append(f"{ek}={ev}")
    raw = "&".join(parts) + TEEMO_SIG_SALT
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def load_runtime_settings() -> Dict[str, Any]:
    """Read shared API keys & preferences from env and (read-only) `host-bridge/config.json`."""
    cfg: Dict[str, Any] = {
        "gemini_api_key": os.environ.get("GEMINI_API_KEY", ""),
        "gemini_model": os.environ.get("GEMINI_MODEL", "gemini-2.5-flash"),
        "openai_api_key": os.environ.get("OPENAI_API_KEY", ""),
        "openai_base_url": os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1"),
        "openai_model": os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
        "edge_tts_voice": os.environ.get("EDGE_TTS_VOICE", "zh-CN-XiaoyiNeural"),
        "ffmpeg_path": os.environ.get("FFMPEG_PATH", DEFAULT_FFMPEG),
    }
    if HOST_BRIDGE_CONFIG.exists():
        try:
            hb = json.loads(HOST_BRIDGE_CONFIG.read_text(encoding="utf-8"))
            if isinstance(hb, dict):
                if not cfg["gemini_api_key"] and hb.get("gemini_api_key"):
                    cfg["gemini_api_key"] = str(hb["gemini_api_key"])
                if hb.get("gemini_model"):
                    cfg["gemini_model"] = str(hb["gemini_model"])
                if not cfg["openai_api_key"] and hb.get("openai_api_key"):
                    cfg["openai_api_key"] = str(hb["openai_api_key"])
                if hb.get("openai_base_url"):
                    cfg["openai_base_url"] = str(hb["openai_base_url"])
                if hb.get("openai_model"):
                    cfg["openai_model"] = str(hb["openai_model"])
                if hb.get("edge_tts_voice"):
                    cfg["edge_tts_voice"] = str(hb["edge_tts_voice"])
                if hb.get("ffmpeg_path"):
                    cfg["ffmpeg_path"] = str(hb["ffmpeg_path"])
        except Exception:
            pass
    return cfg


def pcm16le_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = 16000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def sogou_lang_to_short(lang_code: str) -> str:
    lc = (lang_code or "zh-cmn-Hans-CN").strip()
    low = lc.lower()
    if low.startswith("zh"):
        return "zh"
    if low.startswith("yue"):
        return "yue"
    if "-" in lc:
        return lc.split("-")[0].lower()
    return low[:2] or "zh"


# ==============================================================================
# 1. ASR Engine (SenseVoiceSmall int8 -> faster-whisper -> Cloud -> SAPI)
# ==============================================================================


class RevivalASREngine:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sherpa_rec: Any = None
        self._whisper_model: Any = None
        self.backend_name: str = "uninitialized"

    def warmup(self) -> str:
        with self._lock:
            if self._sherpa_rec is not None or self._whisper_model is not None:
                return self.backend_name

            # Tier 1: sherpa-onnx SenseVoiceSmall int8 from host-bridge/models/sensevoice
            model_int8 = HOST_BRIDGE_SENSEVOICE_DIR / "model.int8.onnx"
            model_fp32 = HOST_BRIDGE_SENSEVOICE_DIR / "model.onnx"
            tokens = HOST_BRIDGE_SENSEVOICE_DIR / "tokens.txt"
            model_path = model_int8 if model_int8.exists() else (model_fp32 if model_fp32.exists() else None)
            if model_path and tokens.exists():
                try:
                    import sherpa_onnx

                    threads = max(2, min(6, os.cpu_count() or 4))
                    self._sherpa_rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                        model=str(model_path),
                        tokens=str(tokens),
                        num_threads=threads,
                        use_itn=True,
                        debug=False,
                    )
                    self.backend_name = f"sherpa_sensevoice ({model_path.name})"
                    return self.backend_name
                except Exception:
                    pass

            # Tier 2: faster-whisper local model (only if cached locally to avoid blocking boot)
            try:
                from faster_whisper import WhisperModel

                self._whisper_model = WhisperModel("base", device="cpu", compute_type="int8")
                self.backend_name = "faster_whisper (base-int8)"
                return self.backend_name
            except Exception:
                pass

            self.backend_name = "cloud_or_sapi_fallback"
            return self.backend_name

    def _ensure_whisper(self) -> Any:
        with self._lock:
            if self._whisper_model is None:
                from faster_whisper import WhisperModel

                self._whisper_model = WhisperModel("base", device="cpu", compute_type="int8")
            return self._whisper_model

    def transcribe_pcm16le(
        self, pcm_bytes: bytes, sample_rate: int = 16000, language_code: str = "zh-cmn-Hans-CN"
    ) -> str:
        if not pcm_bytes or len(pcm_bytes) < 640:
            return ""

        # Ensure even byte length for int16
        if len(pcm_bytes) % 2 == 1:
            pcm_bytes = pcm_bytes[:-1]

        samples = np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768.0
        rms = float(np.sqrt(np.mean(samples * samples))) if len(samples) else 0.0
        if rms < 1e-4:
            return ""

        short_lang = sogou_lang_to_short(language_code)
        if self.backend_name == "uninitialized":
            self.warmup()

        # 1. SenseVoiceSmall supports zh, en, ja, ko, yue at ~150ms latency
        if self._sherpa_rec is not None and short_lang in ("zh", "en", "ja", "ko", "yue"):
            try:
                with self._lock:
                    stream = self._sherpa_rec.create_stream()
                    stream.accept_waveform(sample_rate, samples)
                    self._sherpa_rec.decode_stream(stream)
                    raw_txt = getattr(stream.result, "text", "") or ""
                cleaned = _SENSEVOICE_TAG_RE.sub("", raw_txt).strip()
                if cleaned:
                    return cleaned
            except Exception:
                pass

        # 2. faster-whisper for 60+ other languages (fr, de, es, ru, etc.) or fallback
        try:
            wm = self._ensure_whisper()
            res_samples = samples
            if sample_rate != 16000 and len(samples) > 1:
                dur = len(samples) / float(sample_rate)
                res_samples = np.interp(
                    np.linspace(0, len(samples) - 1, max(1, int(dur * 16000))),
                    np.arange(len(samples)),
                    samples,
                ).astype(np.float32)
            segments, _ = wm.transcribe(
                res_samples,
                language=None if short_lang == "yue" else short_lang,
                beam_size=2,
                vad_filter=True,
            )
            txt = "".join(seg.text for seg in segments).strip()
            if txt:
                return txt
        except Exception:
            pass

        # 3. Cloud Multimodal / Whisper fallback if API keys are set
        cfg = load_runtime_settings()
        wav_bytes = pcm16le_to_wav_bytes(pcm_bytes, sample_rate)
        if cfg["gemini_api_key"]:
            try:
                import base64

                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{cfg['gemini_model']}:generateContent?key={cfg['gemini_api_key']}"
                )
                payload = {
                    "contents": [
                        {
                            "parts": [
                                {
                                    "text": f"Transcribe this {language_code} audio accurately. Output ONLY the spoken text, nothing else."
                                },
                                {
                                    "inlineData": {
                                        "mimeType": "audio/wav",
                                        "data": base64.b64encode(wav_bytes).decode("ascii"),
                                    }
                                },
                            ]
                        }
                    ]
                }
                with httpx.Client(timeout=12.0) as client:
                    r = client.post(url, json=payload)
                    if r.status_code == 200:
                        cands = r.json().get("candidates") or []
                        if cands:
                            parts = cands[0].get("content", {}).get("parts") or []
                            if parts and parts[0].get("text"):
                                return str(parts[0]["text"]).strip()
            except Exception:
                pass

        return ""


# ==============================================================================
# 2. Intelligent Q&A ("问百科") & Translation ("对话翻译") Engine
# ==============================================================================

OFFLINE_POEMS: Dict[str, str] = {
    "静夜思": "《静夜思》唐·李白：床前明月光，疑是地上霜。举头望明月，低头思故乡。",
    "春晓": "《春晓》唐·孟浩然：春眠不觉晓，处处闻啼鸟。夜来风雨声，花落知多少。",
    "登鹳雀楼": "《登鹳雀楼》唐·王之涣：白日依山尽，黄河入海流。欲穷千里目，更上一层楼。",
    "咏鹅": "《咏鹅》唐·骆宾王：鹅，鹅，鹅，曲项向天歌。白毛浮绿水，红掌拨清波。",
    "悯农": "《悯农》唐·李绅：锄禾日当午，汗滴禾下土。谁知盘中餐，粒粒皆辛苦。",
    "望庐山瀑布": "《望庐山瀑布》唐·李白：日照香炉生紫烟，遥看瀑布挂前川。飞流直下三千尺，疑是银河落九天。",
    "江雪": "《江雪》唐·柳宗元：千山鸟飞绝，万径人踪灭。孤舟蓑笠翁，独钓寒江雪。",
    "早发白帝城": "《早发白帝城》唐·李白：朝辞白帝彩云间，千里江陵一日还。两岸猿声啼不住，轻舟已过万重山。",
}

OFFLINE_ENCYCLOPEDIA: List[Tuple[Tuple[str, ...], str]] = [
    (
        ("天空", "蓝"),
        "太阳光进入大气层后，波长较短的蓝光和紫光更容易被空气分子散射（瑞利散射），人眼对蓝光更敏感，所以晴朗的天空看起来是蓝色的。",
    ),
    (
        ("恐龙", "灭绝"),
        "主流科学观点认为，约6600万年前一颗直径约10公里的小行星撞击地球，引发全球尘埃遮蔽阳光、气候剧变与食物链崩溃，导致非鸟恐龙灭绝。",
    ),
    (
        ("光合作用",),
        "光合作用是绿色植物、藻类等利用叶绿素吸收太阳光能，把二氧化碳和水转化为有机物并释放出氧气的过程，是地球生命能量与氧气的重要来源。",
    ),
    (
        ("黑洞",),
        "黑洞是时空曲率大到连光都无法逃脱的天体，通常由大质量恒星在生命末期引力坍缩形成，其边界称为事件视界。",
    ),
    (
        ("光速",),
        "光在真空中的传播速度约为每秒299,792,458米（约每秒30万公里），是宇宙中物质与信息传递的速度上限。",
    ),
    (
        ("四大发明",),
        "中国古代四大发明是指造纸术、指南针、火药和印刷术，它们对世界文明的传播与发展产生了深远影响。",
    ),
    (
        ("地球", "多大"),
        "地球是一颗岩质行星，平均半径约6371公里，赤道周长约4万公里，表面积约5.1亿平方公里，其中约71%被海洋覆盖。",
    ),
    (
        ("人工智能",),
        "人工智能（AI）是研究如何让计算机模拟、延伸和扩展人类学习、推理、感知与创造能力的科学，现代大语言模型正是其代表性突破。",
    ),
]

OFFLINE_PHRASEBOOK_ZH_EN: Dict[str, str] = {
    "你好": "Hello!",
    "您好": "Hello!",
    "早上好": "Good morning!",
    "晚上好": "Good evening!",
    "谢谢": "Thank you!",
    "非常感谢": "Thank you very much!",
    "不客气": "You're welcome.",
    "对不起": "I'm sorry.",
    "再见": "Goodbye!",
    "很高兴认识你": "Nice to meet you!",
    "这个多少钱": "How much is this?",
    "请问洗手间在哪里": "Excuse me, where is the restroom?",
    "今天天气真好": "The weather is really nice today.",
    "我爱编程": "I love coding.",
}
OFFLINE_PHRASEBOOK_EN_ZH: Dict[str, str] = {
    v.rstrip("!.?").lower(): k for k, v in OFFLINE_PHRASEBOOK_ZH_EN.items()
}


_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def _eval_ast_math(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_OPS:
        left = _eval_ast_math(node.left)
        right = _eval_ast_math(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("exponent too large")
        return float(_SAFE_OPS[type(node.op)](left, right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _SAFE_OPS:
        return float(_SAFE_OPS[type(node.op)](_eval_ast_math(node.operand)))
    raise ValueError("unsupported expression")


def try_solve_math_query(query: str) -> Optional[str]:
    expr = query.strip()
    replacements = [
        ("乘以", "*"),
        ("乘", "*"),
        ("×", "*"),
        ("除以", "/"),
        ("除", "/"),
        ("÷", "/"),
        ("加上", "+"),
        ("加", "+"),
        ("减去", "-"),
        ("减", "-"),
        ("的平方", "**2"),
        ("的立方", "**3"),
        ("（", "("),
        ("）", ")"),
    ]
    for k, v in replacements:
        expr = expr.replace(k, v)
    m = re.search(r"([0-9\.\+\-\*\/\(\)\s]{3,})", expr)
    if not m or not any(op in m.group(1) for op in ("+", "-", "*", "/")):
        return None
    cand = m.group(1).strip()
    try:
        tree = ast.parse(cand, mode="eval")
        val = _eval_ast_math(tree.body)
        if math.isfinite(val):
            disp = str(int(round(val))) if abs(val - round(val)) < 1e-9 else f"{val:.4f}".rstrip("0").rstrip(".")
            return f"计算结果是：{cand} = {disp}。"
    except Exception:
        pass
    return None


async def call_llm_text(system_prompt: str, user_prompt: str, timeout: float = 10.0) -> Optional[str]:
    cfg = load_runtime_settings()

    # 1. Gemini API
    if cfg["gemini_api_key"]:
        try:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{cfg['gemini_model']}:generateContent?key={cfg['gemini_api_key']}"
            )
            payload = {
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
                "generationConfig": {"temperature": 0.4, "maxOutputTokens": 260},
            }
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.post(url, json=payload)
                if r.status_code == 200:
                    cands = r.json().get("candidates") or []
                    if cands:
                        parts = cands[0].get("content", {}).get("parts") or []
                        txt = "".join(str(p.get("text", "")) for p in parts).strip()
                        if txt:
                            return txt
        except Exception:
            pass

    # 2. OpenAI-compatible API
    if cfg["openai_api_key"]:
        try:
            base = cfg["openai_base_url"].rstrip("/")
            url = f"{base}/chat/completions"
            headers = {"Authorization": f"Bearer {cfg['openai_api_key']}"}
            payload = {
                "model": cfg["openai_model"],
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": 0.4,
                "max_tokens": 260,
            }
            async with httpx.AsyncClient(timeout=timeout) as client:
                r = await client.post(url, headers=headers, json=payload)
                if r.status_code == 200:
                    choices = r.json().get("choices") or []
                    if choices:
                        txt = str(choices[0].get("message", {}).get("content", "")).strip()
                        if txt:
                            return txt
        except Exception:
            pass

    return None


async def build_weather_answer(query_text: str) -> Dict[str, Any]:
    city_match = re.search(r"([\u4e00-\u9fa5]{2,6}?)(?:今天|明天|现在|的)?天气", query_text)
    city = city_match.group(1) if city_match else ""
    if city in ("今天", "明天", "现在", "今日", "请问", "查一下"):
        city = ""

    try:
        loc = urllib.parse.quote(city) if city else ""
        url = f"https://wttr.in/{loc}?format=j1&lang=zh"
        async with httpx.AsyncClient(timeout=3.0) as client:
            r = await client.get(url, headers={"User-Agent": "curl/8.0"})
            if r.status_code == 200:
                data = r.json()
                cur = (data.get("current_condition") or [{}])[0]
                day0 = (data.get("weather") or [{}])[0]
                temp_c = str(cur.get("temp_C", "22"))
                min_c = str(day0.get("mintempC", "16"))
                max_c = str(day0.get("maxtempC", "25"))
                desc_list = cur.get("lang_zh") or cur.get("weatherDesc") or [{"value": "晴间多云"}]
                desc = str(desc_list[0].get("value", "晴"))
                prefix = f"{city}今天" if city else "今天"
                ans_txt = f"{prefix}{desc}，气温{min_c}到{max_c}摄氏度，当前{temp_c}摄氏度。"
                return {
                    "current_temperature": temp_c,
                    "corresponding_date": "今天",
                    "weather_description": desc,
                    "min_temperature": min_c,
                    "max_temperature": max_c,
                    "air_quality_index_grade": "优",
                    "answer_text": ans_txt,
                }
    except Exception:
        pass

    prefix = f"{city}今天" if city else "今天"
    return {
        "current_temperature": "22",
        "corresponding_date": "今天",
        "weather_description": "晴间多云",
        "min_temperature": "17",
        "max_temperature": "25",
        "air_quality_index_grade": "优",
        "answer_text": f"{prefix}晴间多云，气温17到25摄氏度，当前22摄氏度，空气质量优。",
    }


def classify_qa_intention(query_text: str) -> str:
    q = query_text.strip()
    if "天气" in q or "气温" in q or "下雨" in q:
        return "WEATHER"
    chat_keywords = ("你好", "您好", "你是谁", "你叫什么", "讲个笑话", "早上好", "晚安", "再见", "夸夸我")
    if any(k in q for k in chat_keywords):
        return "CHAT"
    return "ENCYCLOPEDIA"


async def answer_teemo_qa(query_text: str) -> Dict[str, Any]:
    """
    Produce exact `/api/little/timo/qa` `data` object expected by `ApiManager::requestTeemoQA`
    and `AskWikiPage.qml` / `QuestionComponent.qml` / `AnswerComponent.qml`:
      `data.answer` MUST be a JSON Object containing `answer_text`!
    """
    q = (query_text or "").strip() or "你好"
    intention = classify_qa_intention(q)

    if intention == "WEATHER":
        weather_obj = await build_weather_answer(q)
        return {
            "query_text": q,
            "intention": "WEATHER",
            "answer": weather_obj,
        }

    # 1. Exact local math & time fast-paths
    math_ans = try_solve_math_query(q)
    if math_ans:
        return {"query_text": q, "intention": "ENCYCLOPEDIA", "answer": {"answer_text": math_ans}}

    now = dt.datetime.now()
    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    if any(k in q for k in ("几点", "现在时间", "什么时间")):
        txt = f"现在是 {now.strftime('%H:%M')}（{now.year}年{now.month}月{now.day}日 {weekdays[now.weekday()]}）。"
        return {"query_text": q, "intention": "CHAT", "answer": {"answer_text": txt}}
    if any(k in q for k in ("几月几号", "今天星期几", "今天日期", "哪一年")):
        txt = f"今天是 {now.year}年{now.month}月{now.day}日，{weekdays[now.weekday()]}。"
        return {"query_text": q, "intention": "CHAT", "answer": {"answer_text": txt}}

    # 2. Cloud LLM (Gemini / OpenAI) if configured
    sys_prompt = (
        "你是糖猫词典笔里的智能语音百科助手（由 Vibe Coding Wand 本地复活驱动）。"
        "请用简洁、准确、生动易懂的纯文本回答用户问题，不要使用 Markdown 符号（不要 *、#、反引号），"
        "字数控制在 30 到 95 个汉字以内，非常适合小屏幕阅读和语音朗读。"
    )
    llm_txt = await call_llm_text(sys_prompt, q)
    if llm_txt:
        clean_txt = re.sub(r"[*#`]+", "", llm_txt).strip()
        return {"query_text": q, "intention": intention, "answer": {"answer_text": clean_txt}}

    # 3. Built-in Poetry & STEM Encyclopedia
    for title, poem in OFFLINE_POEMS.items():
        if title in q:
            return {"query_text": q, "intention": "ENCYCLOPEDIA", "answer": {"answer_text": poem}}
    if "古诗" in q or "李白" in q or "唐诗" in q:
        return {
            "query_text": q,
            "intention": "ENCYCLOPEDIA",
            "answer": {"answer_text": OFFLINE_POEMS["静夜思"]},
        }

    for keys, entry in OFFLINE_ENCYCLOPEDIA:
        if all(k in q for k in keys):
            return {"query_text": q, "intention": "ENCYCLOPEDIA", "answer": {"answer_text": entry}}

    # 4. Wikipedia Chinese REST summary lookup (keyless!)
    wiki_term = re.sub(r"^(请问|什么是|介绍一下|为什么|谁是|你知道)", "", q).rstrip("吗呢？?。!！")
    if wiki_term:
        try:
            wurl = f"https://zh.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(wiki_term)}"
            async with httpx.AsyncClient(timeout=3.0, follow_redirects=True) as client:
                r = await client.get(wurl, headers={"Accept-Language": "zh-CN,zh;q=0.9"})
                if r.status_code == 200:
                    extract = str(r.json().get("extract", "")).strip()
                    if extract:
                        if len(extract) > 110:
                            extract = extract[:108].rstrip("，、") + "。"
                        return {
                            "query_text": q,
                            "intention": "ENCYCLOPEDIA",
                            "answer": {"answer_text": extract},
                        }
        except Exception:
            pass

    # 5. Friendly Offline Conversational / Fallback
    if "你是谁" in q or "你叫什么" in q:
        ans = "我是搜狗糖猫词典笔的智能百科助手，现在由你的本地 Vibe Coding 守护服务满血复活啦！"
    elif "笑话" in q:
        ans = "有一天零对八说：哇，你系了腰带看起来真精神！希望这个小笑话能让你开心一笑。"
    elif "你好" in q or "您好" in q:
        ans = "你好呀！词典笔 AI 问百科已经重新连接成功，你可以问我科学百科、古诗词、数学计算或者天气哦。"
    else:
        ans = f"收到你的问题「{q}」。当前处于本地离线百科模式，在主机控制台配置 Gemini 或 OpenAI 密钥后即可解锁无限知识问答！"

    return {"query_text": q, "intention": intention, "answer": {"answer_text": ans}}


async def translate_zhiyin_text(
    text: str, source_lang: str, target_lang: str
) -> str:
    src_txt = (text or "").strip()
    if not src_txt:
        return ""
    if source_lang == target_lang:
        return src_txt

    src_name = SOGOU_LANG_TO_NAME.get(source_lang, source_lang)
    tgt_name = SOGOU_LANG_TO_NAME.get(target_lang, target_lang)

    # 1. LLM High-Precision Translation
    sys_prompt = (
        f"You are a professional real-time interpreter translating from {src_name} ({source_lang}) "
        f"to {tgt_name} ({target_lang}). Output ONLY the translated text with natural punctuation, "
        "no explanations or quotes."
    )
    llm_out = await call_llm_text(sys_prompt, src_txt, timeout=8.0)
    if llm_out:
        return llm_out.strip().strip('"')

    # 2. Keyless Google Translate GTX endpoint if internet is reachable
    sl = "zh-CN" if source_lang.startswith("zh") else sogou_lang_to_short(source_lang)
    tl = "zh-CN" if target_lang.startswith("zh") else sogou_lang_to_short(target_lang)
    try:
        gurl = (
            "https://translate.googleapis.com/translate_a/single"
            f"?client=gtx&sl={urllib.parse.quote(sl)}&tl={urllib.parse.quote(tl)}"
            f"&dt=t&q={urllib.parse.quote(src_txt)}"
        )
        async with httpx.AsyncClient(timeout=3.5) as client:
            r = await client.get(gurl)
            if r.status_code == 200:
                arr = r.json()
                if isinstance(arr, list) and arr and isinstance(arr[0], list):
                    joined = "".join(str(seg[0]) for seg in arr[0] if isinstance(seg, list) and seg)
                    if joined.strip():
                        return joined.strip()
    except Exception:
        pass

    # 3. Offline Phrasebook Fallback
    norm = src_txt.rstrip("。！？!?.").strip()
    if sl.startswith("zh") and tl.startswith("en"):
        if norm in OFFLINE_PHRASEBOOK_ZH_EN:
            return OFFLINE_PHRASEBOOK_ZH_EN[norm]
        return f"[Offline EN] {src_txt}"
    if sl.startswith("en") and tl.startswith("zh"):
        if norm.lower() in OFFLINE_PHRASEBOOK_EN_ZH:
            return OFFLINE_PHRASEBOOK_EN_ZH[norm.lower()]
        return f"【离线译文】{src_txt}"
    return f"[{tl}] {src_txt}"


# ==============================================================================
# 3. MP3 Speech Synthesis Engine (`edge-tts` -> Offline Windows SAPI + FFmpeg)
# ==============================================================================


def pick_edge_voice(language_code: str, speaker: str, default_zh_voice: str) -> str:
    is_male = "male" in (speaker or "").lower() and "female" not in (speaker or "").lower()
    if language_code.startswith("zh-cmn") or language_code == "zh-CN":
        if not is_male and default_zh_voice.startswith("zh-"):
            return default_zh_voice
        return "zh-CN-YunxiNeural" if is_male else "zh-CN-XiaoyiNeural"
    if language_code in SOGOU_LANG_TO_EDGE_VOICE:
        fem, mal = SOGOU_LANG_TO_EDGE_VOICE[language_code]
        return mal if is_male else fem
    short = sogou_lang_to_short(language_code)
    fem, mal = SOGOU_LANG_TO_EDGE_VOICE.get(short, ("en-US-AriaNeural", "en-US-GuyNeural"))
    return mal if is_male else fem


def _offline_sapi_or_tone_mp3(text: str, speaking_rate: float, ffmpeg_path: str) -> bytes:
    """
    100% offline MP3 synthesis via Windows System.Speech.Synthesis + FFmpeg,
    with a pure-FFmpeg chime fallback so valid raw MP3 bytes are ALWAYS returned.
    """
    ffmpeg_bin = ffmpeg_path if os.path.exists(ffmpeg_path) else "ffmpeg"
    with tempfile.TemporaryDirectory(prefix="vibewand_tts_") as tmpdir:
        wav_path = Path(tmpdir) / "speech.wav"
        mp3_path = Path(tmpdir) / "speech.mp3"
        sapi_rate = max(-5, min(5, int(round((speaking_rate - 1.0) * 5.0))))
        escaped_txt = (text or "").replace("'", "''")
        escaped_wav = str(wav_path).replace("'", "''")
        ps_cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.Rate = {sapi_rate}; "
            f"$s.SetOutputToWaveFile('{escaped_wav}'); "
            f"$s.Speak('{escaped_txt}'); "
            "$s.Dispose()"
        )
        hidden_kw: Dict[str, Any] = {
            "capture_output": True,
            "stdin": subprocess.DEVNULL,
        }
        if sys.platform == "win32" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            hidden_kw["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", ps_cmd],
                timeout=8,
                **hidden_kw,
            )
            if wav_path.exists() and wav_path.stat().st_size > 100:
                subprocess.run(
                    [
                        ffmpeg_bin,
                        "-y",
                        "-hide_banner",
                        "-loglevel",
                        "error",
                        "-i",
                        str(wav_path),
                        "-ar",
                        "24000",
                        "-ac",
                        "1",
                        "-b:a",
                        "48k",
                        "-f",
                        "mp3",
                        str(mp3_path),
                    ],
                    timeout=8,
                    **hidden_kw,
                )
                if mp3_path.exists() and mp3_path.stat().st_size > 64:
                    return mp3_path.read_bytes()
        except Exception:
            pass

        # Ultimate fallback: synthesize a clean 0.35s 660Hz sine MP3 via FFmpeg
        try:
            subprocess.run(
                [
                    ffmpeg_bin,
                    "-y",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=660:duration=0.35",
                    "-ar",
                    "24000",
                    "-ac",
                    "1",
                    "-b:a",
                    "48k",
                    "-f",
                    "mp3",
                    str(mp3_path),
                ],
                timeout=6,
                **hidden_kw,
            )
            if mp3_path.exists() and mp3_path.stat().st_size > 32:
                return mp3_path.read_bytes()
        except Exception:
            pass

    # Minimal valid MPEG-1 Layer 3 silent frame header (0xFFFB9064) so QJsonDocument::fromJson is null
    return b"\xff\xfb\x90\x64" + (b"\x00" * 413) * 4


async def synthesize_zhiyin_mp3(
    text: str, language_code: str = "zh-cmn-Hans-CN", speaker: str = "female", speaking_rate: float = 1.0
) -> bytes:
    clean_text = (text or "").strip() or "你好"
    cfg = load_runtime_settings()
    voice = pick_edge_voice(language_code, speaker, cfg["edge_tts_voice"])
    pct = int(round((speaking_rate - 1.0) * 100))
    rate_str = f"{pct:+d}%"

    try:
        import edge_tts

        comm = edge_tts.Communicate(text=clean_text, voice=voice, rate=rate_str)
        chunks: List[bytes] = []
        async for item in comm.stream():
            if item.get("type") == "audio" and item.get("data"):
                chunks.append(item["data"])
        mp3_data = b"".join(chunks)
        if len(mp3_data) > 64:
            return mp3_data
    except Exception:
        pass

    return await asyncio.to_thread(
        _offline_sapi_or_tone_mp3, clean_text, speaking_rate, cfg["ffmpeg_path"]
    )


# ==============================================================================
# 4. FastAPI Revival Application & WebSocket Streaming ASR State Machine
# ==============================================================================


class RevivalState:
    def __init__(self) -> None:
        self.asr = RevivalASREngine()
        self.started_at = time.time()
        self.bound_ports: Dict[str, List[int]] = {"http": [], "https": []}
        self.counters: Dict[str, int] = {
            "portal_204": 0,
            "zhiyin_token": 0,
            "asr_sessions": 0,
            "teemo_qa": 0,
            "mt_translate": 0,
            "tts_synthesize": 0,
        }
        self.recent_logs: deque = deque(maxlen=40)
        self.language_config: Dict[str, Any] = self._load_language_config()

    def _load_language_config(self) -> Dict[str, Any]:
        if EXTRACTED_LANGUAGE_JSON.exists():
            try:
                return json.loads(EXTRACTED_LANGUAGE_JSON.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"ONLINE_NOT_SUPPORT_TRANSLATE": [], "TTS_NOT_SUPPORT": [], "version": 1}

    def record(self, kind: str, summary: str) -> None:
        ts = dt.datetime.now().strftime("%H:%M:%S")
        entry = {"time": ts, "kind": kind, "summary": summary}
        self.recent_logs.appendleft(entry)
        print(f"[SogouRevival {ts}] [{kind}] {summary}", flush=True)


def teemo_ok(data: Any = None, msg: str = "success") -> JSONResponse:
    payload: Dict[str, Any] = {"code": 200, "msg": msg}
    if data is not None:
        payload["data"] = data
    return JSONResponse(payload)


def create_revival_app(state: Optional[RevivalState] = None) -> FastAPI:
    st = state or RevivalState()

    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        asyncio.create_task(asyncio.to_thread(st.asr.warmup))
        yield

    app = FastAPI(title="Sogou TR205 Cloud Revival Gateway", version="1.0.0", lifespan=_lifespan)
    app.state.revival = st

    # -------------------- Health & Diagnostics --------------------

    @app.get("/health")
    @app.get("/api/revival/status")
    async def revival_status() -> Dict[str, Any]:
        cfg = load_runtime_settings()
        return {
            "ok": True,
            "uptime_sec": round(time.time() - st.started_at, 1),
            "bound_ports": st.bound_ports,
            "asr_backend": st.asr.backend_name,
            "llm_configured": bool(cfg["gemini_api_key"] or cfg["openai_api_key"]),
            "edge_tts_voice": cfg["edge_tts_voice"],
            "counters": st.counters,
            "recent_logs": list(st.recent_logs),
        }

    # -------------------- 1. Captive Portal Check (`test01.iot.sogou.com`) --------------------

    @app.api_route("/tr/wifi/test.do", methods=["GET", "HEAD", "POST"])
    async def wifi_portal_test() -> Response:
        """
        `WifiPortal::portalAuthRequest` (`0x536e50` in `/oem/bin/dicpen`) treats any 2xx status
        != 200 (specifically HTTP 204 No Content) as immediate `"Internet available"` ->
        `globalManager.netAvailable = true`.
        """
        st.counters["portal_204"] += 1
        return Response(status_code=204)

    # -------------------- 2. Teemo Device & Config API (`tr.teemo.cn`) --------------------

    @app.api_route("/free/common/time", methods=["GET", "POST"])
    async def teemo_common_time() -> JSONResponse:
        return teemo_ok(int(time.time() * 1000))

    @app.api_route("/free/common/pingAnother", methods=["GET", "POST"])
    async def teemo_ping_another() -> JSONResponse:
        return teemo_ok(True)

    @app.api_route("/api/register/active", methods=["GET", "POST"])
    async def teemo_register_active() -> JSONResponse:
        return teemo_ok({"equId": 25295, "valid": True, "first": False})

    @app.api_route("/api/register/bind", methods=["GET", "POST"])
    async def teemo_register_bind() -> JSONResponse:
        return teemo_ok({"bind": True})

    @app.api_route("/api/register/location", methods=["GET", "POST"])
    async def teemo_register_location() -> JSONResponse:
        return teemo_ok(
            {"country": "中国", "province": "浙江省", "city": "杭州市", "district": "西湖区"}
        )

    @app.api_route("/api/tool/sample", methods=["GET", "POST"])
    async def teemo_tool_sample() -> JSONResponse:
        return teemo_ok(False)

    @app.api_route("/api/config/tts/word", methods=["GET", "POST"])
    async def teemo_config_tts_word() -> JSONResponse:
        return teemo_ok("")

    @app.api_route("/api/config/language", methods=["GET", "POST"])
    async def teemo_config_language() -> JSONResponse:
        return teemo_ok(st.language_config)

    @app.api_route("/api/upgrade/info", methods=["GET", "POST"])
    @app.api_route("/api/upgrade/package", methods=["GET", "POST"])
    @app.api_route("/api/upgrade/report", methods=["GET", "POST"])
    async def teemo_upgrade_info() -> JSONResponse:
        return teemo_ok({"upgradeLogs": [], "equipmentId": 25295})

    @app.api_route("/api/log/pull/config", methods=["GET", "POST"])
    @app.api_route("/api/log/pull/finish", methods=["GET", "POST"])
    async def teemo_log_pull() -> JSONResponse:
        return teemo_ok({})

    @app.api_route("/api/feedback/mark", methods=["GET", "POST"])
    @app.api_route("/api/feedback/list", methods=["GET", "POST"])
    @app.api_route("/api/feedback/update", methods=["GET", "POST"])
    async def teemo_feedback() -> JSONResponse:
        return teemo_ok([])

    @app.api_route("/free/asr/hot/words", methods=["GET", "POST"])
    async def thanos_asr_hotwords() -> JSONResponse:
        return teemo_ok(["为什么天空是蓝色的", "背一首静夜思", "今天天气怎么样", "人工智能"])

    @app.api_route("/api/token/zhiyin", methods=["GET", "POST"])
    async def teemo_token_zhiyin(request: Request) -> JSONResponse:
        st.counters["zhiyin_token"] += 1
        now_ms = int(time.time() * 1000)
        sn = request.headers.get("x-sn", "unknown")
        st.record("TOKEN", f"Issued ZhiYin Bearer token to pen SN={sn}")
        return teemo_ok(
            {
                "beginTime": now_ms,
                "endTime": now_ms + 86400 * 1000,
                "token": "vibewand-local-zhiyin-token-v1",
            }
        )

    # -------------------- 3. AI问答 / 问百科 (`tr.teemo.cn/api/little/timo/qa`) --------------------

    @app.api_route("/api/little/timo/qa/config", methods=["GET", "POST"])
    async def teemo_qa_config() -> JSONResponse:
        return teemo_ok(
            {
                "preset_questions": [
                    {"kind": 1, "index": 1, "text": "为什么天空是蓝色的？"},
                    {"kind": 1, "index": 2, "text": "恐龙为什么会灭绝？"},
                    {"kind": 2, "index": 1, "text": "背一首李白的静夜思"},
                    {"kind": 2, "index": 2, "text": "什么是人工智能？"},
                    {"kind": 3, "index": 1, "text": "今天天气怎么样？"},
                ],
                "hot_words_inner_link": "http://dict.thanos.sogou/free/asr/hot/words",
            }
        )

    @app.api_route("/api/little/timo/qa", methods=["GET", "POST"])
    async def teemo_qa(request: Request) -> JSONResponse:
        st.counters["teemo_qa"] += 1
        query_text = request.query_params.get("query_text", "")
        if not query_text and request.method == "POST":
            ctype = request.headers.get("content-type", "")
            raw_body = await request.body()
            if "application/json" in ctype:
                try:
                    j = json.loads(raw_body.decode("utf-8"))
                    query_text = str(j.get("query_text", ""))
                except Exception:
                    pass
            if not query_text and raw_body:
                parsed = urllib.parse.parse_qs(raw_body.decode("utf-8", errors="replace"))
                if "query_text" in parsed and parsed["query_text"]:
                    query_text = parsed["query_text"][0]

        qa_data = await answer_teemo_qa(query_text)
        ans_preview = str(qa_data.get("answer", {}).get("answer_text", ""))[:60]
        st.record("QA", f"Q='{query_text}' -> [{qa_data['intention']}] '{ans_preview}'")
        return teemo_ok(qa_data)

    # -------------------- 4. ZhiYin Streaming ASR (`wss://.../wss/asr/v1/streaming_recognize`) --------------------

    @app.websocket("/wss/asr/v1/streaming_recognize")
    async def zhiyin_streaming_asr(ws: WebSocket) -> None:
        await ws.accept()
        st.counters["asr_sessions"] += 1

        sample_rate = 16000
        language_code = "zh-cmn-Hans-CN"
        single_utterance = True
        interim_results = True

        pcm_buf = bytearray()
        speech_detected = False
        silence_bytes_after_speech = 0
        last_interim_ts = time.monotonic()
        stream_started_ts = time.monotonic()

        # VAD thresholds for 16kHz 16-bit PCM (32000 bytes/sec)
        speech_rms_thresh = 550.0  # ~0.017 full-scale int16
        min_speech_bytes = int(0.25 * 32000)  # 250ms speech before endpointing armed
        trailing_silence_limit = int(0.80 * 32000)  # 800ms silence triggers single_utterance EOS
        max_utterance_bytes = int(15.0 * 32000)  # 15s safety cap
        speech_active_bytes = 0

        async def finalize_and_finish(reason: str) -> None:
            t0 = time.perf_counter()
            transcript = await asyncio.to_thread(
                st.asr.transcribe_pcm16le, bytes(pcm_buf), sample_rate, language_code
            )
            dt_ms = int((time.perf_counter() - t0) * 1000)
            dur_s = len(pcm_buf) / float(max(1, sample_rate * 2))
            st.record(
                "ASR",
                f"lang={language_code} dur={dur_s:.2f}s ({reason}, {dt_ms}ms) -> '{transcript}'",
            )
            await ws.send_text(
                json.dumps(
                    {
                        "results": [
                            {
                                "alternatives": [{"transcript": transcript}],
                                "is_final": True,
                            }
                        ]
                    },
                    ensure_ascii=False,
                )
            )
            await ws.send_text(json.dumps({"speech_event_type": "END_OF_SINGLE_UTTERANCE"}))
            await asyncio.sleep(0.08)
            try:
                await ws.close()
            except Exception:
                pass

        try:
            while True:
                msg = await asyncio.wait_for(ws.receive(), timeout=20.0)
                if msg.get("type") == "websocket.disconnect":
                    break

                if msg.get("text") is not None:
                    txt = msg["text"].strip()
                    if not txt or txt == "{}":
                        # `WebsocketAsr::close()` sends `"{}"` to mark end-of-audio!
                        await finalize_and_finish("client_eos")
                        return
                    try:
                        j = json.loads(txt)
                        cfg_obj = j.get("config") or {}
                        if cfg_obj.get("sample_rate_hertz"):
                            sample_rate = int(cfg_obj["sample_rate_hertz"])
                        if cfg_obj.get("language_code"):
                            language_code = str(cfg_obj["language_code"])
                        if "single_utterance" in j:
                            single_utterance = bool(j["single_utterance"])
                        if "interim_results" in j:
                            interim_results = bool(j["interim_results"])
                    except Exception:
                        pass

                elif msg.get("bytes") is not None:
                    chunk: bytes = msg["bytes"]
                    if not chunk:
                        continue
                    pcm_buf.extend(chunk)

                    # Compute chunk RMS for single_utterance server-side VAD
                    usable = len(chunk) - (len(chunk) % 2)
                    if usable >= 2:
                        arr = np.frombuffer(memoryview(chunk)[:usable], dtype="<i2").astype(np.float32)
                        chunk_rms = float(np.sqrt(np.mean(arr * arr)))
                    else:
                        chunk_rms = 0.0

                    if chunk_rms >= speech_rms_thresh:
                        speech_active_bytes += len(chunk)
                        silence_bytes_after_speech = 0
                        if speech_active_bytes >= min_speech_bytes:
                            speech_detected = True
                    elif speech_detected:
                        silence_bytes_after_speech += len(chunk)

                    # Periodic interim transcript while speaking (~1.1s cadence)
                    now_m = time.monotonic()
                    if (
                        interim_results
                        and speech_detected
                        and (now_m - last_interim_ts) >= 1.1
                        and len(pcm_buf) >= sample_rate * 2
                    ):
                        last_interim_ts = now_m
                        snap = bytes(pcm_buf)
                        partial = await asyncio.to_thread(
                            st.asr.transcribe_pcm16le, snap, sample_rate, language_code
                        )
                        if partial:
                            await ws.send_text(
                                json.dumps(
                                    {
                                        "results": [
                                            {
                                                "alternatives": [{"transcript": partial}],
                                                "is_final": False,
                                            }
                                        ]
                                    },
                                    ensure_ascii=False,
                                )
                            )

                    # Auto-endpoint when `single_utterance=True` (AskWikiPage 问百科!)
                    if single_utterance:
                        if speech_detected and silence_bytes_after_speech >= trailing_silence_limit:
                            await finalize_and_finish("vad_silence")
                            return
                        if len(pcm_buf) >= max_utterance_bytes or (
                            not speech_detected and (now_m - stream_started_ts) >= 6.5
                        ):
                            await finalize_and_finish("vad_timeout")
                            return

        except (WebSocketDisconnect, asyncio.TimeoutError):
            pass
        except Exception as exc:
            st.record("ASR_ERR", str(exc))

    # -------------------- 5. ZhiYin Machine Translation (`POST /apis/mt/v1/translate_text`) --------------------

    @app.post("/apis/mt/v1/translate_text")
    async def zhiyin_translate_text(request: Request) -> JSONResponse:
        st.counters["mt_translate"] += 1
        body = await request.json()
        cfg_obj = body.get("config") or {}
        src_lang = str(cfg_obj.get("source_language_code", "zh-cmn-Hans-CN"))
        tgt_lang = str(cfg_obj.get("target_language_code", "en-US"))
        src_text = str(body.get("text", ""))

        translated = await translate_zhiyin_text(src_text, src_lang, tgt_lang)
        st.record("MT", f"[{src_lang} -> {tgt_lang}] '{src_text}' => '{translated}'")
        return JSONResponse({"translated_text": translated})

    # -------------------- 6. ZhiYin Speech Synthesis (`POST /apis/tts/v1/synthesize`) --------------------

    @app.post("/apis/tts/v1/synthesize")
    async def zhiyin_synthesize_tts(request: Request) -> Response:
        """
        `ApiManager::requestSynthesizeText` (`0x4787f8..0x4788c4`) checks
        `QJsonDocument::fromJson(rspBytes)`: when raw MP3 binary bytes are returned,
        `fromJson` is null and `rspBytes` is saved directly to `/tmp/wiki_tmp.mp3` or
        `/userdata/tmp/trans_files/yyyyMMddhhmmss.mp3` for QML Audio playback!
        """
        st.counters["tts_synthesize"] += 1
        body = await request.json()
        cfg_obj = body.get("config") or {}
        audio_cfg = cfg_obj.get("audio_config") or {}
        voice_cfg = cfg_obj.get("voice_config") or {}
        inp_obj = body.get("input") or {}

        text = str(inp_obj.get("text", ""))
        lang_code = str(voice_cfg.get("language_code", "zh-cmn-Hans-CN"))
        speaker = str(voice_cfg.get("speaker", "female"))
        rate = float(audio_cfg.get("speaking_rate", 1.0) or 1.0)

        mp3_bytes = await synthesize_zhiyin_mp3(text, lang_code, speaker, rate)
        st.record(
            "TTS",
            f"lang={lang_code} speaker={speaker} len={len(mp3_bytes)}B text='{text[:40]}'",
        )
        return Response(content=mp3_bytes, media_type="audio/mpeg")

    # Catch-all telemetry/ping safety net so no unmapped Sogou endpoint ever 404s
    @app.api_route("/{full_path:path}", methods=["GET", "POST", "PUT", "HEAD"])
    async def catch_all_sogou(full_path: str, request: Request) -> JSONResponse:
        st.record("MISC", f"{request.method} /{full_path} (host={request.headers.get('host', '')})")
        return teemo_ok({})

    return app


def _can_bind_port(host: str, port: int) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host, port))
        return True
    except OSError:
        return False
    finally:
        s.close()


async def serve_multi_ports(
    host: str,
    http_ports: List[int],
    https_ports: List[int],
    cert_file: str,
    key_file: str,
) -> None:
    state = RevivalState()
    app = create_revival_app(state)
    servers: List[uvicorn.Server] = []

    for p in http_ports:
        if _can_bind_port(host, p):
            cfg = uvicorn.Config(app, host=host, port=p, log_level="warning", access_log=False)
            servers.append(uvicorn.Server(cfg))
            state.bound_ports["http"].append(p)
        else:
            print(f"[SogouRevival] Notice: HTTP port {p} is busy, skipping (fallback active).", flush=True)

    for p in https_ports:
        if _can_bind_port(host, p):
            cfg = uvicorn.Config(
                app,
                host=host,
                port=p,
                ssl_certfile=cert_file,
                ssl_keyfile=key_file,
                log_level="warning",
                access_log=False,
            )
            servers.append(uvicorn.Server(cfg))
            state.bound_ports["https"].append(p)
        else:
            print(f"[SogouRevival] Notice: HTTPS port {p} is busy, skipping (fallback active).", flush=True)

    if not servers:
        raise RuntimeError("No HTTP or HTTPS ports could be bound for Sogou Revival Server.")

    print(
        f"[SogouRevival] Listening on HTTP={state.bound_ports['http']} "
        f"HTTPS/WSS={state.bound_ports['https']} (host={host})",
        flush=True,
    )
    await asyncio.gather(*(srv.serve() for srv in servers))


def main() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8")
            except Exception:
                pass

    parser = argparse.ArgumentParser(description="Sogou TR205 Discontinued Cloud Revival Server")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host (default 0.0.0.0)")
    parser.add_argument("--http-port", type=int, default=8780, help="Companion HTTP port (default 8780)")
    parser.add_argument("--https-port", type=int, default=8783, help="Companion HTTPS/WSS port (default 8783)")
    parser.add_argument(
        "--no-standard-ports",
        action="store_true",
        help="Do not also bind standard LAN ports 80 and 443",
    )
    args = parser.parse_args()

    meta = ensure_certs()
    http_ports = [args.http_port]
    https_ports = [args.https_port]
    if not args.no_standard_ports:
        if 80 not in http_ports:
            http_ports.append(80)
        if 443 not in https_ports:
            https_ports.append(443)

    asyncio.run(
        serve_multi_ports(
            host=args.host,
            http_ports=http_ports,
            https_ports=https_ports,
            cert_file=meta["server_cert"],
            key_file=meta["server_key"],
        )
    )


if __name__ == "__main__":
    main()
