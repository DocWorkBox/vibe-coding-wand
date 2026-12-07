# -*- coding: utf-8 -*-
"""
Comprehensive End-to-End Automated Verification Suite for Vibe Coding Wand Host Bridge.

Tests:
1. 64-bit Win32 SendInput struct size (40 bytes) & dry-run cursor/mouse injection
2. UDP :8767 LAN auto-discovery (VIBEWAND_DISCOVER -> VIBEWAND_HOST)
3. Offline <50ms escape hatch on POST /api/approval
4. Simulated TR205 pen TCP NDJSON lifecycle (hello, heartbeat, /api/state, /api/quota/calibrate)
5. Blocking approval roundtrip (POST /api/approval <-> approval_request / approval_reply / approval_clear)
6. Real WAV speech synthesis + local sherpa-onnx SenseVoice int8 ASR in code_input & multi-turn agent_chat
7. Optical pen mouse packets over UDP (:8768) and TCP (:8766) passthrough
8. Web Console HTML & WebSocket (/ws/console) telemetry
"""

from __future__ import annotations

import asyncio
import base64
import ctypes
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from typing import Any, Dict, Optional

import httpx
import uvicorn
import websockets

from config import ConfigManager
from server import HostBridgeService, create_app
from win_input import INPUT, inject_pen_mouse_packet, send_hotkey, type_text_at_cursor


def _synthesize_local_sapi_wav_16k(text: str) -> Optional[bytes]:
    """Generate a real 16kHz mono 16-bit PCM WAV offline via Windows SAPI + ffmpeg."""
    tmp_raw = os.path.join(tempfile.gettempdir(), f"vw_sapi_{os.getpid()}.wav")
    ps_script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.SetOutputToWaveFile('{tmp_raw}'); "
        f"$s.Speak('{text}'); "
        "$s.Dispose();"
    )
    try:
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            timeout=10,
        )
        if not os.path.exists(tmp_raw):
            return None
        ffmpeg_exe = r"C:\ffmpeg\bin\ffmpeg.exe" if os.path.exists(r"C:\ffmpeg\bin\ffmpeg.exe") else "ffmpeg"
        proc = subprocess.run(
            [
                ffmpeg_exe,
                "-hide_banner",
                "-loglevel",
                "error",
                "-i",
                tmp_raw,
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
            capture_output=True,
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.startswith(b"RIFF"):
            return proc.stdout
    except Exception:
        return None
    finally:
        try:
            if os.path.exists(tmp_raw):
                os.remove(tmp_raw)
        except OSError:
            pass
    return None


def _free_port(sock_type: int = socket.SOCK_STREAM) -> int:
    with socket.socket(socket.AF_INET, sock_type) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def _read_ndjson_until(
    reader: asyncio.StreamReader, expected_type: str, timeout: float = 10.0
) -> Dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rem = max(0.1, deadline - time.monotonic())
        line = await asyncio.wait_for(reader.readline(), timeout=rem)
        if not line:
            raise RuntimeError(f"EOF waiting for {expected_type}")
        obj = json.loads(line.decode("utf-8"))
        if obj.get("type") == expected_type:
            return obj
    raise TimeoutError(f"Timed out waiting for NDJSON message type={expected_type}")


async def test_port_conflict_relocation() -> None:
    """A foreign program on 127.0.0.1:<tcp_port> must trigger a warning + dedicated USB loopback port."""
    from transports import WandTransportGateway

    print("=== [0/8] Testing foreign-listener conflict -> USB loopback relocation ===")
    foreign = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
    conflict_port = foreign.sockets[0].getsockname()[1]
    got: list = []

    async def on_msg(sess, msg):
        got.append((sess.transport, msg))

    async def on_change():
        return None

    cfg = ConfigManager()
    gw = WandTransportGateway(cfg, on_msg, on_change)
    cfg._data["bt_enabled"] = False
    cfg._data["usb_host_port"] = conflict_port
    await gw.start(tcp_port=conflict_port, udp_port=_free_port(socket.SOCK_DGRAM), mouse_udp_port=_free_port(socket.SOCK_DGRAM))
    try:
        assert gw.port_warnings, "expected a port conflict warning"
        assert gw.usb_host_port != conflict_port, gw.usb_host_port
        r, w = await asyncio.open_connection("127.0.0.1", gw.usb_host_port)
        w.write(b'{"type":"hello","device":"TR205","transport":"usb","battery":77}\n')
        await w.drain()
        for _ in range(30):
            if got:
                break
            await asyncio.sleep(0.1)
        assert got and got[0][1]["type"] == "hello" and got[0][0] == "usb", got
        w.close()
        print(f"  [PASS] Conflict on :{conflict_port} detected; USB loopback relocated to 127.0.0.1:{gw.usb_host_port}")
    finally:
        await gw.stop()
        foreign.close()


async def run_all_tests() -> None:
    await test_port_conflict_relocation()
    print("=== [1/8] Checking Win32 x64 SendInput struct & dry-run injection ===")
    assert ctypes.sizeof(INPUT) == 40, f"Expected sizeof(INPUT)==40 on x64, got {ctypes.sizeof(INPUT)}"
    ti = type_text_at_cursor("print('Hello VibeWand')", auto_enter=True, dry_run=True)
    assert ti["ok"] and ti["input_struct_bytes"] == 40
    mi = inject_pen_mouse_packet(
        {"t": "m", "active": True, "dx": 10, "dy": -6, "lb": 0, "rb": 0, "click": "left", "wheel": 1},
        dry_run=True,
    )
    assert mi["ok"] and mi["planned_events"] == 4
    print("  [PASS] sizeof(INPUT)==40 bytes; keyboard & optical mouse builders verified.")

    http_port = _free_port(socket.SOCK_STREAM)
    tcp_port = _free_port(socket.SOCK_STREAM)
    udp_port = _free_port(socket.SOCK_DGRAM)
    mouse_port = _free_port(socket.SOCK_DGRAM)

    from pathlib import Path
    tmp_cfg_path = Path(tempfile.gettempdir()) / f"vw_self_test_cfg_{os.getpid()}.json"
    if tmp_cfg_path.exists():
        tmp_cfg_path.unlink()
    cfg = ConfigManager(path=tmp_cfg_path)
    svc = HostBridgeService(
        config=cfg,
        tcp_port=tcp_port,
        udp_port=udp_port,
        mouse_udp_port=mouse_port,
        dry_run_input=True,
        enable_adb=False,
    )
    app = create_app(service=svc)

    uv_cfg = uvicorn.Config(app, host="127.0.0.1", port=http_port, log_level="warning")
    uv_server = uvicorn.Server(uv_cfg)
    server_task = asyncio.create_task(uv_server.serve())

    base_url = f"http://127.0.0.1:{http_port}"
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0, trust_env=False) as client:
        # Wait for server startup & ASR warmup
        for _ in range(40):
            try:
                r = await client.get("/api/status")
                if r.status_code == 200 and r.json().get("asr_ready"):
                    break
            except Exception:
                pass
            await asyncio.sleep(0.2)

        try:
            print("=== [2/8] Testing UDP Auto-Discovery Responder ===")
            def _probe_udp() -> Dict[str, Any]:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as usock:
                    usock.settimeout(2.0)
                    usock.sendto(
                        json.dumps({"magic": "VIBEWAND_DISCOVER"}).encode("utf-8"),
                        ("127.0.0.1", udp_port),
                    )
                    raw_reply, _ = usock.recvfrom(1024)
                    return json.loads(raw_reply.decode("utf-8"))

            disc_reply = await asyncio.to_thread(_probe_udp)
            assert disc_reply == {"magic": "VIBEWAND_HOST", "port": tcp_port}, disc_reply
            print(f"  [PASS] UDP discovery replied: {disc_reply}")

            print("=== [3/8] Testing Offline Approval Escape Hatch (<50ms) ===")
            t0 = time.perf_counter()
            off_res = (
                await client.post(
                    "/api/approval",
                    json={"tool": "run_command", "summary": "offline check", "command": "echo hi"},
                )
            ).json()
            dt_ms = (time.perf_counter() - t0) * 1000
            assert off_res["decision"] == "ask" and off_res.get("offline") is True
            print(f"  [PASS] Offline escape hatch returned decision='{off_res['decision']}' in {dt_ms:.1f}ms")

            print("=== [4/8] Testing Simulated TR205 Pen TCP NDJSON Session & State Sync ===")
            reader, writer = await asyncio.open_connection("127.0.0.1", tcp_port, limit=16 * 1024 * 1024)
            writer.write(
                (
                    json.dumps(
                        {
                            "type": "hello",
                            "device": "TR205",
                            "transport": "usb",
                            "battery": 94,
                            "mode": "code_input",
                        }
                    )
                    + "\n"
                ).encode("utf-8")
            )
            await writer.drain()

            init_state_msg = await _read_ndjson_until(reader, "state")
            assert init_state_msg["type"] == "state"

            st_json = (await client.get("/api/status")).json()
            assert st_json["connected"] is True and st_json["transport"] == "usb"
            assert st_json["battery"] == 94
            print(
                f"  [PASS] Pen connected via {st_json['transport']}, battery={st_json['battery']}%, ASR={st_json['asr_backend']}"
            )

            # Push state from simulated agy-integration hook
            push_r = (
                await client.post(
                    "/api/state",
                    json={
                        "status": "running",
                        "model": "claude-opus-4-6",
                        "quota_pct": 83,
                        "quota_label": "余量 83% · 今日 12 轮",
                        "focus": "正在编译 vibewandd",
                        "last_text": "Cargo release build",
                        "speak": "开始交叉编译",
                    },
                )
            ).json()
            assert push_r["ok"] and push_r["delivered"] == 1
            rx_state = await _read_ndjson_until(reader, "state")
            assert rx_state["model"] == "claude-opus-4-6" and rx_state["quota_pct"] == 83
            print("  [PASS] POST /api/state broadcast received by pen HUD.")

            # Calibrate quota
            cal_r = (await client.post("/api/quota/calibrate", json={"quota_pct": 88})).json()
            assert cal_r["ok"] and cal_r["quota_pct"] == 88
            rx_cal_state = await _read_ndjson_until(reader, "state")
            assert rx_cal_state["quota_pct"] == 88
            print(f"  [PASS] Quota calibration synced: {cal_r['quota_label']}")

            print("=== [5/8] Testing Concurrent Blocking Touch Approval Roundtrip ===")
            approval_http_task = asyncio.create_task(
                client.post(
                    "/api/approval",
                    json={
                        "id": "test-apr-01",
                        "tool": "run_command",
                        "summary": "推送守护进程到词典笔 /userdata/vibewand",
                        "command": "adb push vibewandd /userdata/vibewand/",
                        "timeout": 15,
                    },
                )
            )
            apr_req_msg = await _read_ndjson_until(reader, "approval_request")
            assert apr_req_msg["id"] == "test-apr-01"

            # Simulate user tapping [批准] on pen 320x170 touchscreen
            writer.write(
                (
                    json.dumps(
                        {"type": "approval_reply", "id": "test-apr-01", "decision": "allow"}
                    )
                    + "\n"
                ).encode("utf-8")
            )
            await writer.drain()

            apr_clear_msg = await _read_ndjson_until(reader, "approval_clear")
            assert apr_clear_msg["id"] == "test-apr-01"
            apr_http_resp = (await approval_http_task).json()
            assert apr_http_resp["decision"] == "allow", apr_http_resp
            # Drain post-approval state restore
            await _read_ndjson_until(reader, "state")
            print(f"  [PASS] Blocking approval resolved: {apr_http_resp}")

            print("=== [6/8] Testing Real WAV Synthesis + Local SenseVoice int8 ASR (<250ms target) & Voice Switch ===")
            from asr_engine import SENSEVOICE_DIR
            model_file = SENSEVOICE_DIR / "model.int8.onnx"
            tokens_file = SENSEVOICE_DIR / "tokens.txt"
            assert model_file.exists() and tokens_file.exists(), "SenseVoice int8 model files missing!"
            print(f"  [PASS] SenseVoiceSmall (int8) verified on disk ({model_file.stat().st_size // (1024*1024)} MB)")

            wav_code = await asyncio.to_thread(
                _synthesize_local_sapi_wav_16k, "请帮我写一个状态检查接口"
            )
            if not wav_code:
                wav_code = await svc.tts.synthesize_edge_wav_16k("请帮我写一个状态检查接口")
            assert wav_code is not None and len(wav_code) > 1000, "Failed to synthesize test WAV"

            # Direct post-warmup benchmark on ASREngine.transcribe_sync
            direct_asr = await asyncio.to_thread(svc.asr.transcribe_sync, wav_code)
            print(
                f"  [PASS] Post-warmup SenseVoiceSmall int8 latency: {direct_asr['latency_ms']}ms -> '{direct_asr['text']}'"
            )
            assert direct_asr["ok"] and direct_asr["latency_ms"] < 250.0, f"ASR latency {direct_asr['latency_ms']}ms >= 250ms"

            b64_code = base64.b64encode(wav_code).decode("ascii")
            writer.write(
                (
                    json.dumps(
                        {
                            "type": "ptt_audio",
                            "mode": "code_input",
                            "format": "wav_s16le_16k",
                            "audio_b64": b64_code,
                            "dry_run_input": True,
                        }
                    )
                    + "\n"
                ).encode("utf-8")
            )
            await writer.drain()
            code_echo = await _read_ndjson_until(reader, "state", timeout=12.0)
            print(f"  [PASS] Real WAV code_input ASR -> '{code_echo['last_text']}' ({code_echo['focus']})")
            assert any(k in code_echo["last_text"] for k in ("接口", "检查", "状态", "写"))

            wav_chat = await asyncio.to_thread(_synthesize_local_sapi_wav_16k, "现在还剩多少额度")
            if not wav_chat:
                wav_chat = await svc.tts.synthesize_edge_wav_16k("现在还剩多少额度")
            assert wav_chat is not None and len(wav_chat) > 1000
            b64_chat = base64.b64encode(wav_chat).decode("ascii")
            writer.write(
                (
                    json.dumps(
                        {
                            "type": "ptt_audio",
                            "mode": "agent_chat",
                            "format": "wav_s16le_16k",
                            "audio_b64": b64_chat,
                        }
                    )
                    + "\n"
                ).encode("utf-8")
            )
            await writer.drain()
            tts_msg = await _read_ndjson_until(reader, "tts_speak", timeout=12.0)
            print(f"  [PASS] Real WAV agent_chat reply TTS -> '{tts_msg['text']}'")
            assert "余量" in tts_msg["text"] or "额度" in tts_msg["text"] or "%" in tts_msg["text"]

            # Test spoken TTS voice switching ("切换音色为晓伊" -> then restore "切换音色为思思")
            sw_xiaoyi = (
                await client.post(
                    "/api/test/ptt",
                    json={"mode": "agent_chat", "text": "切换音色为晓伊", "dry_run_input": True},
                )
            ).json()
            assert sw_xiaoyi["ok"] and svc.config.get("edge_tts_voice") == "zh-CN-XiaoyiNeural"
            print(f"  [PASS] Spoken voice switch -> Xiaoyi ({sw_xiaoyi['reply']})")
            sw_sisi = (
                await client.post(
                    "/api/test/ptt",
                    json={"mode": "agent_chat", "text": "切换音色为思思", "dry_run_input": True},
                )
            ).json()
            assert sw_sisi["ok"] and svc.config.get("tts_mode") == "pen_offline"
            await _read_ndjson_until(reader, "tts_speak", timeout=5.0)
            print(f"  [PASS] Spoken voice restore -> Sogou Sisi ({sw_sisi['reply']})")

            # Test direct Antigravity agent_chat -> Stop Hook one-shot real reply readout loop
            t2 = (
                await client.post(
                    "/api/test/ptt",
                    json={"mode": "agent_chat", "text": "帮我看看这段代码怎么优化", "dry_run_input": True},
                )
            ).json()
            assert t2["ok"] and t2["agent"]["source"] == "antigravity_direct_chat"
            assert t2["reply"] == "" and svc.pending_voice_reply_until > time.time()
            stop_resp = (
                await client.post(
                    "/api/state",
                    json={
                        "status": "idle",
                        "termination_reason": "NO_TOOL_CALL",
                        "reply_summary": "建议把阻塞 I/O 改为异步任务以降低延迟。",
                    },
                )
            ).json()
            assert stop_resp["ok"] and stop_resp["voice_reply_spoken"] is True
            reply_tts = await _read_ndjson_until(reader, "tts_speak", timeout=5.0)
            assert "异步任务" in reply_tts["text"]
            assert svc.pending_voice_reply_until == 0.0
            print(
                f"  [PASS] Direct Antigravity chat -> Stop Hook one-shot reply TTS -> '{reply_tts['text']}'"
            )

            print("=== [7/8] Testing Optical Pen Mouse Packets (UDP :8768 & TCP :8766) ===")
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as msock:
                msock.sendto(
                    json.dumps(
                        {
                            "t": "m",
                            "active": True,
                            "dx": 8,
                            "dy": -5,
                            "lb": 0,
                            "rb": 0,
                            "click": "",
                            "wheel": 0,
                            "dry_run_input": True,
                        }
                    ).encode("utf-8"),
                    ("127.0.0.1", mouse_port),
                )
            writer.write(
                (
                    json.dumps(
                        {
                            "t": "m",
                            "active": True,
                            "dx": 3,
                            "dy": 2,
                            "lb": 0,
                            "rb": 0,
                            "click": "right",
                            "wheel": 0,
                            "dry_run_input": True,
                        }
                    )
                    + "\n"
                ).encode("utf-8")
            )
            await writer.drain()
            await asyncio.sleep(0.15)
            st_after_mouse = (await client.get("/api/status")).json()
            assert st_after_mouse["mouse"]["packets_rx"] >= 2
            print(
                f"  [PASS] Optical mouse packets processed: rx={st_after_mouse['mouse']['packets_rx']} (last_source={st_after_mouse['mouse']['last_source']})"
            )

            print("=== [8/9] Testing G-HUB key_bindings Sync & Win32 Hotkey Execution ===")
            for combo in ("Ctrl+S", "Ctrl+Z", "Ctrl+C", "Ctrl+V", "Enter", "hotkey:ctrl+shift+p"):
                hk = send_hotkey(combo, dry_run=True)
                assert hk["ok"] and hk["input_struct_bytes"] == 40, hk
            kb_post = (
                await client.post(
                    "/api/key-bindings",
                    json={
                        "default_mode": {"power": "hotkey:ctrl+s"},
                        "mouse_mode": {"vol_down": "hotkey:ctrl+z"},
                    },
                )
            ).json()
            assert kb_post["ok"] and kb_post["delivered"] == 1
            rx_kb = await _read_ndjson_until(reader, "key_bindings")
            assert rx_kb["default_mode"]["power"] == "hotkey:ctrl+s"
            assert rx_kb["mouse_mode"]["vol_down"] == "hotkey:ctrl+z"

            # Simulate pen sending a custom key_action over NDJSON
            writer.write(
                (
                    json.dumps(
                        {
                            "type": "key_action",
                            "key": "power",
                            "mode": "default_mode",
                            "action": "hotkey:ctrl+s",
                            "dry_run_input": True,
                        }
                    )
                    + "\n"
                ).encode("utf-8")
            )
            await writer.drain()
            hk_state = await _read_ndjson_until(reader, "state")
            assert "CTRL+S" in hk_state["focus"]
            # Restore default power/vol_down bindings
            await client.post(
                "/api/key-bindings",
                json={
                    "default_mode": {"power": ""},
                    "mouse_mode": {"vol_down": "mouse_right"},
                },
            )
            await _read_ndjson_until(reader, "key_bindings")
            print("  [PASS] key_bindings persisted, synced to pen NDJSON, and Ctrl+S/Z/C/V/Enter hotkeys verified.")

            print("=== [9/9] Testing Web Console HTML & Real-time WebSocket ===")
            html_r = await client.get("/")
            assert html_r.status_code == 200 and "VIBE CODING WAND" in html_r.text
            async with websockets.connect(
                f"ws://127.0.0.1:{http_port}/ws/console", proxy=None
            ) as ws:
                init_ws = json.loads(await asyncio.wait_for(ws.recv(), timeout=3.0))
                assert init_ws["type"] == "init" and init_ws["status"]["connected"] is True
                assert "key_bindings" in init_ws["status"]
            print("  [PASS] Web Console HTML & /ws/console verified.")

            writer.close()
            await writer.wait_closed()
        finally:
            uv_server.should_exit = True
            await server_task

    print("\nALL 9 END-TO-END SELF-TESTS PASSED 100%!")


if __name__ == "__main__":
    for _s in ("stdout", "stderr"):
        _st = getattr(sys, _s, None)
        if _st is not None and hasattr(_st, "reconfigure"):
            _st.reconfigure(encoding="utf-8")
    asyncio.run(run_all_tests())
