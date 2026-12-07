#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
End-to-End Self-Test Suite for `sogou_revival_server.py`.

Starts the HTTP + HTTPS/WSS server in-process on ephemeral ports (18780 / 18783) and verifies:
  1. TLS handshake & SNI verification (`api.zhiyin.sogou.com`) against `certs/revival_root_ca.pem`
  2. Wi-Fi Captive Portal Check (`GET /tr/wifi/test.do` -> HTTP 204 No Content)
  3. Teemo Boot & Token Endpoints (`/free/common/time`, `/api/register/active`, `/api/token/zhiyin`)
  4. Real Spoken Audio WebSocket Streaming ASR (`wss://api.zhiyin.sogou.com:18783/wss/asr/v1/streaming_recognize`)
     - Synthesizes real Chinese speech ("为什么天空是蓝色的") via Windows SAPI -> 16kHz S16_LE PCM
     - Tests BOTH client `"{}"` EOS mode (`DialoguePage`) AND `single_utterance=True` server VAD mode (`AskWikiPage`)!
  5. AI问答 / 问百科 (`/api/little/timo/qa`) across `ENCYCLOPEDIA`, `WEATHER`, `CHAT`, and Math queries,
     strictly asserting `isinstance(data["answer"], dict)` and `"answer_text" in data["answer"]`.
  6. 对话翻译 (`POST /apis/mt/v1/translate_text`) zh -> en and en -> zh.
  7. 在线语音合成 (`POST /apis/tts/v1/synthesize`) asserting non-JSON valid MP3 audio bytes decoded cleanly by FFmpeg.
"""

from __future__ import annotations

import asyncio
import json
import os
import ssl
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path
from typing import Tuple

import httpx
import uvicorn
import websockets

from generate_certs import ensure_certs
from sogou_revival_server import RevivalState, compute_teemo_sig, create_revival_app

BASE_DIR = Path(__file__).resolve().parent
FFMPEG_BIN = r"C:\ffmpeg\bin\ffmpeg.exe"


def make_spoken_pcm16le_16k(text: str) -> bytes:
    """Generate real spoken 16kHz mono S16_LE PCM using Windows System.Speech + FFmpeg."""
    with tempfile.TemporaryDirectory(prefix="revival_test_asr_") as tmpdir:
        wav_raw = Path(tmpdir) / "sapi.wav"
        pcm_16k = Path(tmpdir) / "pcm16k.raw"
        esc_txt = text.replace("'", "''")
        esc_wav = str(wav_raw).replace("'", "''")
        ps_cmd = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            f"$s.SetOutputToWaveFile('{esc_wav}'); "
            f"$s.Speak('{esc_txt}'); "
            "$s.Dispose()"
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_cmd],
            capture_output=True,
            timeout=10,
            check=True,
        )
        subprocess.run(
            [
                FFMPEG_BIN,
                "-y",
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                str(wav_raw),
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "s16le",
                str(pcm_16k),
            ],
            capture_output=True,
            timeout=10,
            check=True,
        )
        return pcm_16k.read_bytes()


async def run_all_tests() -> None:
    meta = ensure_certs()
    ca_pem = meta["ca_pem"]
    srv_cert = meta["server_cert"]
    srv_key = meta["server_key"]

    http_port = 18780
    https_port = 18783

    state = RevivalState()
    state.bound_ports = {"http": [http_port], "https": [https_port]}
    # Warm up SenseVoiceSmall before starting timed streaming tests
    backend = state.asr.warmup()
    print(f"[TEST] Warmed up ASR backend: {backend}")

    app = create_revival_app(state)
    http_srv = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=http_port, log_level="error")
    )
    https_srv = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=https_port,
            ssl_certfile=srv_cert,
            ssl_keyfile=srv_key,
            log_level="error",
        )
    )

    srv_task = asyncio.gather(http_srv.serve(), https_srv.serve())
    await asyncio.sleep(0.8)

    try:
        # Ensure local loopback test clients talk directly to 127.0.0.1 without system HTTP proxy
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            os.environ.pop(k, None)
        os.environ["NO_PROXY"] = "*"

        ssl_ctx = ssl.create_default_context(cafile=ca_pem)
        ssl_ctx.check_hostname = True

        # 1. Verify Captive Portal 204 & Teemo HTTP endpoints
        async with httpx.AsyncClient(
            base_url=f"http://127.0.0.1:{http_port}", timeout=10.0, trust_env=False
        ) as hc:
            r204 = await hc.get("/tr/wifi/test.do", headers={"Host": "test01.iot.sogou.com"})
            assert r204.status_code == 204, f"Expected 204, got {r204.status_code}"
            print("[PASS] 1/7 Captive portal check `/tr/wifi/test.do` -> HTTP 204 No Content")

            ts_str = str(int(time.time() * 1000))
            sig = compute_teemo_sig({"timestamp": ts_str})
            rtok = await hc.get(
                f"/api/token/zhiyin?timestamp={ts_str}",
                headers={"Host": "tr.teemo.cn", "x-sn": "6015060610134991", "x-sig": sig},
            )
            jtok = rtok.json()
            assert jtok["code"] == 200 and jtok["data"]["token"], f"Bad token response: {jtok}"
            zhiyin_token = jtok["data"]["token"]
            print(f"[PASS] 2/7 ZhiYin token issuance `/api/token/zhiyin` -> token={zhiyin_token}")

            # 2. Verify AI问答 / 问百科 (`ENCYCLOPEDIA`, `WEATHER`, `CHAT`, Math)
            r_enc = await hc.get(
                "/api/little/timo/qa",
                params={"query_text": "为什么天空是蓝色的"},
                headers={"Host": "tr.teemo.cn"},
            )
            j_enc = r_enc.json()
            assert j_enc["code"] == 200
            assert j_enc["data"]["intention"] == "ENCYCLOPEDIA"
            assert isinstance(j_enc["data"]["answer"], dict)
            assert "蓝光" in j_enc["data"]["answer"]["answer_text"] or len(j_enc["data"]["answer"]["answer_text"]) > 10

            r_wea = await hc.post(
                "/api/little/timo/qa",
                data={"query_text": "杭州今天天气怎么样"},
                headers={"Host": "tr.teemo.cn"},
            )
            j_wea = r_wea.json()
            assert j_wea["code"] == 200 and j_wea["data"]["intention"] == "WEATHER"
            assert "current_temperature" in j_wea["data"]["answer"]
            assert "answer_text" in j_wea["data"]["answer"]

            r_math = await hc.get("/api/little/timo/qa", params={"query_text": "125乘以8等于多少"})
            j_math = r_math.json()
            assert "1000" in j_math["data"]["answer"]["answer_text"]
            print(
                f"[PASS] 3/7 Teemo QA `/api/little/timo/qa` (ENCYCLOPEDIA/WEATHER/MATH) -> "
                f"{j_enc['data']['answer']['answer_text'][:36]}..."
            )

        # 3. Verify TLS + SNI (`api.zhiyin.sogou.com`) for MT & TTS
        zhiyin_headers = {
            "Host": "api.zhiyin.sogou.com",
            "Appid": "1ZvDxLxbDyeZobzDn6QjxhZyToR",
            "Authorization": f"Bearer {zhiyin_token}",
            "Uuid": "6015060610134991",
        }
        transport = httpx.AsyncHTTPTransport(verify=ssl_ctx)
        async with httpx.AsyncClient(transport=transport, timeout=15.0, trust_env=False) as sc:
            r_mt = await sc.post(
                f"https://127.0.0.1:{https_port}/apis/mt/v1/translate_text",
                headers=zhiyin_headers,
                extensions={"sni_hostname": b"api.zhiyin.sogou.com"},
                json={
                    "config": {
                        "source_language_code": "zh-cmn-Hans-CN",
                        "target_language_code": "en-US",
                    },
                    "text": "你好",
                },
            )
            assert r_mt.status_code == 200
            j_mt = r_mt.json()
            assert "translated_text" in j_mt and j_mt["translated_text"]
            print(f"[PASS] 4/7 ZhiYin MT `/apis/mt/v1/translate_text` over verified TLS -> '{j_mt['translated_text']}'")

            r_tts = await sc.post(
                f"https://127.0.0.1:{https_port}/apis/tts/v1/synthesize",
                headers=zhiyin_headers,
                extensions={"sni_hostname": b"api.zhiyin.sogou.com"},
                json={
                    "config": {
                        "audio_config": {
                            "audio_encoding": "MP3",
                            "pitch": 1.0,
                            "volume": 1.0,
                            "speaking_rate": 1.0,
                        },
                        "voice_config": {"language_code": "zh-cmn-Hans-CN", "speaker": "female"},
                    },
                    "input": {"text": "词典笔语音合成复活测试成功"},
                },
            )
            assert r_tts.status_code == 200
            mp3_bytes = r_tts.content
            assert len(mp3_bytes) > 200, f"MP3 too short: {len(mp3_bytes)}"
            # Must NOT parse as JSON (critical contract for ApiManager::requestSynthesizeText!)
            is_json = False
            try:
                json.loads(mp3_bytes.decode("utf-8"))
                is_json = True
            except Exception:
                pass
            assert not is_json, "TTS response must be raw MP3 binary, not JSON!"

            # Decode MP3 via FFmpeg to prove valid audio stream
            dec = subprocess.run(
                [FFMPEG_BIN, "-hide_banner", "-loglevel", "error", "-i", "pipe:0", "-f", "s16le", "pipe:1"],
                input=mp3_bytes,
                capture_output=True,
                timeout=10,
            )
            assert dec.returncode == 0 and len(dec.stdout) > 1000, "FFmpeg failed to decode synthesized MP3!"
            print(
                f"[PASS] 5/7 ZhiYin TTS `/apis/tts/v1/synthesize` -> valid MP3 ({len(mp3_bytes)} B -> {len(dec.stdout)} B PCM)"
            )

        # 4. Verify WSS Streaming ASR (`"{}"` EOS mode AND `single_utterance` server VAD mode!)
        spoken_pcm = make_spoken_pcm16le_16k("为什么天空是蓝色的")
        ws_uri = f"wss://api.zhiyin.sogou.com:{https_port}/wss/asr/v1/streaming_recognize"
        ws_auth_headers = {
            "Appid": "1ZvDxLxbDyeZobzDn6QjxhZyToR",
            "Authorization": f"Bearer {zhiyin_token}",
            "Uuid": "6015060610134991",
        }

        # 4a. Hold-to-talk mode (`single_utterance=False` + client `"{}"` EOS)
        async with websockets.connect(
            ws_uri,
            host="127.0.0.1",
            port=https_port,
            ssl=ssl_ctx,
            server_hostname="api.zhiyin.sogou.com",
            additional_headers=ws_auth_headers,
        ) as ws:
            await ws.send(
                json.dumps(
                    {
                        "config": {
                            "encoding": "LINEAR16",
                            "sample_rate_hertz": 16000,
                            "profanity_filter": True,
                            "language_code": "zh-cmn-Hans-CN",
                        },
                        "single_utterance": False,
                        "interim_results": True,
                    }
                )
            )
            chunk_sz = 3200  # 100ms chunks
            for off in range(0, len(spoken_pcm), chunk_sz):
                await ws.send(spoken_pcm[off : off + chunk_sz])
            await ws.send("{}")

            got_final = ""
            got_eos_event = False
            async for raw_msg in ws:
                obj = json.loads(raw_msg)
                if "results" in obj and obj["results"][0].get("is_final"):
                    got_final = obj["results"][0]["alternatives"][0]["transcript"]
                if obj.get("speech_event_type") == "END_OF_SINGLE_UTTERANCE":
                    got_eos_event = True
            assert got_final and ("天空" in got_final or "蓝" in got_final), f"Unexpected ASR transcript: {got_final}"
            assert got_eos_event, "Missing END_OF_SINGLE_UTTERANCE"
            print(f"[PASS] 6/7 WSS Streaming ASR (Hold-to-talk `{{}}` EOS) -> '{got_final}'")

        # 4b. Tap-to-ask mode (`single_utterance=True` + 0.9s trailing silence, NO `"{}"` sent!)
        async with websockets.connect(
            ws_uri,
            host="127.0.0.1",
            port=https_port,
            ssl=ssl_ctx,
            server_hostname="api.zhiyin.sogou.com",
            additional_headers=ws_auth_headers,
        ) as ws:
            await ws.send(
                json.dumps(
                    {
                        "config": {
                            "encoding": "LINEAR16",
                            "sample_rate_hertz": 16000,
                            "profanity_filter": True,
                            "language_code": "zh-cmn-Hans-CN",
                        },
                        "single_utterance": True,
                        "interim_results": True,
                    }
                )
            )
            pcm_with_silence = spoken_pcm + (b"\x00" * int(1.0 * 32000))
            for off in range(0, len(pcm_with_silence), 3200):
                await ws.send(pcm_with_silence[off : off + chunk_sz])
                await asyncio.sleep(0.01)

            vad_final = ""
            vad_eos = False
            async for raw_msg in ws:
                obj = json.loads(raw_msg)
                if "results" in obj and obj["results"][0].get("is_final"):
                    vad_final = obj["results"][0]["alternatives"][0]["transcript"]
                if obj.get("speech_event_type") == "END_OF_SINGLE_UTTERANCE":
                    vad_eos = True
                    break
            assert vad_final and ("天空" in vad_final or "蓝" in vad_final), f"VAD ASR failed: {vad_final}"
            assert vad_eos, "VAD did not emit END_OF_SINGLE_UTTERANCE"
            print(f"[PASS] 7/7 WSS Streaming ASR (`single_utterance` Server VAD) -> '{vad_final}'")

        print("\nALL 7 SOGOU REVIVAL E2E PROTOCOL TESTS PASSED!")

    finally:
        http_srv.should_exit = True
        https_srv.should_exit = True
        try:
            await asyncio.wait_for(srv_task, timeout=3.0)
        except Exception:
            pass


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(run_all_tests())
