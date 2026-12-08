# -*- coding: utf-8 -*-
"""
Comprehensive pytest unit & integration tests for Vibe Coding Wand Host Bridge (#84 fixes).

Covers:
1. Clean config.py & config.json (zero VIDEO_TO_ZSXQ_* leakage, default key_bindings, auto_adb_reverse=False)
2. Win32 desktop isolation detection & focus_antigravity_window / type_text_at_cursor metadata
3. Zero API-key prompts & zero user-speech parroting across all agent_chat code paths
4. code_input honest HUD reporting when SendInput fails on isolated desktop
5. Direct Antigravity voice chat -> Stop Hook one-shot real reply TTS readout loop
6. ConversationService zero-API-key fallback when desktop is isolated / SendInput unavailable
7. Both-paths-failed concise spoken error (no API Key mention) & POST /api/shutdown
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from config import CONFIG_PATH, ConfigManager
from server import HostBridgeService, create_app
from transports import PenSession
from win_input import get_desktop_info, send_hotkey, type_text_at_cursor


def _make_service_with_fake_pen(tmp_path: Path, dry_run: bool = True):
    cfg = ConfigManager(path=tmp_path / "test_config.json")
    svc = HostBridgeService(config=cfg, dry_run_input=dry_run, enable_adb=False)
    sent_frames: List[Dict[str, Any]] = []

    async def fake_send(raw: bytes) -> bool:
        sent_frames.append(json.loads(raw.decode("utf-8")))
        return True

    svc.gateway.sessions["pen-1"] = PenSession(
        session_id="pen-1",
        transport="wifi",
        peer="192.0.2.35:55614",
        send_fn=fake_send,
        close_fn=lambda: None,
    )
    app = create_app(service=svc)
    return svc, app, sent_frames


def test_config_does_not_steal_unrelated_env_vars(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("VIDEO_TO_ZSXQ_GEMINI_API_KEY", "sk-unrelated-should-never-load")
    monkeypatch.setenv("VIDEO_TO_ZSXQ_GEMINI_API_BASE_URL", "https://api.ukiyostudio.co")

    cfg = ConfigManager(path=tmp_path / "clean_config.json")
    assert cfg.get("openai_api_key") == ""
    assert cfg.get("gemini_api_key") == ""
    assert cfg.get("openai_base_url") == "https://api.openai.com/v1"
    assert cfg.get("llm_provider") == "antigravity"
    assert cfg.get("auto_adb_reverse") is False
    assert cfg.get("auto_speak_on_stop") is False
    assert cfg.get("asr_polish_llm") is False
    assert cfg.get("auto_enter") is False

    kb = cfg.get("key_bindings")
    assert kb["default_mode"]["vol_up"] == "ptt_code_input"
    assert kb["default_mode"]["vol_down"] == "ptt_agent_chat"
    assert kb["default_mode"]["power"] == ""
    assert kb["default_mode"]["tip_switch"] == "mouse_mode"
    assert kb["default_mode"]["touch_screen"] == "approval_ui"


def test_real_config_json_is_clean() -> None:
    cfg_file = CONFIG_PATH if CONFIG_PATH.exists() else CONFIG_PATH.with_name("config.example.json")
    data = json.loads(cfg_file.read_text(encoding="utf-8"))
    assert data["key_bindings"]["default_mode"]["vol_up"] == "ptt_code_input"
    assert data["key_bindings"]["default_mode"]["vol_down"] in ("ptt_agent_chat", "toggle_voice_mode")
    assert data["key_bindings"]["default_mode"]["power"] == ""
    assert data["auto_adb_reverse"] is False
    assert data["auto_speak_on_stop"] is False
    assert data["openai_api_key"] == ""
    assert data["gemini_api_key"] == ""
    assert data["llm_provider"] == "antigravity"
    assert "ukiyostudio" not in json.dumps(data, ensure_ascii=False)


def test_uia_scripts_match_antigravity_by_process_id_with_lazy_retry() -> None:
    from win_input import (
        _UIA_FIND_ANTIGRAVITY_WIN_PS,
        _UIA_SEND_QUEUED_PS,
        _UIA_TOGGLE_VOICE_MODE_PS,
        get_window_process_basename,
    )

    assert "Get-Process -Name 'Antigravity'" in _UIA_FIND_ANTIGRAVITY_WIN_PS
    assert "Start-Sleep -Milliseconds 180" in _UIA_FIND_ANTIGRAVITY_WIN_PS
    assert "ControlType]::Edit" in _UIA_FIND_ANTIGRAVITY_WIN_PS
    assert "r.Width -gt 96" in _UIA_TOGGLE_VOICE_MODE_PS
    assert "bn.Length -gt 36" in _UIA_TOGGLE_VOICE_MODE_PS
    assert "composerRect.Top - 280" in _UIA_SEND_QUEUED_PS
    assert "full\\s*screen" in _UIA_TOGGLE_VOICE_MODE_PS
    assert "acr.Left + 1350" in _UIA_TOGGLE_VOICE_MODE_PS
    assert callable(get_window_process_basename)


def test_win_input_desktop_info_and_hotkeys() -> None:
    desk = get_desktop_info()
    assert isinstance(desk.get("desktop"), str) and len(desk["desktop"]) > 0
    assert isinstance(desk.get("interactive_desktop"), bool)

    res = type_text_at_cursor("hello world", auto_enter=False, dry_run=True)
    assert res["ok"] is True
    assert "desktop" in res and "interactive_desktop" in res

    hk = send_hotkey("hotkey:Ctrl+S", dry_run=True)
    assert hk["ok"] is True and hk["vks"] == [0x11, 0x53]


def test_status_exposes_desktop_isolation_and_shutdown_endpoint(tmp_path: Path) -> None:
    svc, app, _frames = _make_service_with_fake_pen(tmp_path)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            st = (await client.get("/api/status")).json()
            assert "desktop_name" in st
            assert isinstance(st["desktop_isolated"], bool)
            assert st["desktop_isolated"] == (st["desktop_name"].lower() != "default")

            sd = (await client.post("/api/shutdown")).json()
            assert sd["ok"] is True

    asyncio.run(_run())


def test_code_input_reports_failure_honestly_when_sendinput_fails(tmp_path: Path) -> None:
    svc, _app, frames = _make_service_with_fake_pen(tmp_path, dry_run=False)

    fake_fail = {
        "ok": False,
        "method": "sendinput_unicode",
        "sent_events": 0,
        "desktop": "exebox-isolated",
        "interactive_desktop": False,
    }

    async def _run() -> None:
        with patch("server.type_text_at_cursor", return_value=fake_fail):
            res = await svc.process_ptt_audio(
                mode="code_input", direct_text="帮我写个单元测试", dry_run=False
            )
        assert res["ok"] is False
        assert svc.hud_state["focus"] == "需重启桌面桥接以输入光标"
        assert "已输入" not in svc.hud_state["focus"]
        assert any(f.get("type") == "state" and f.get("focus") == "需重启桌面桥接以输入光标" for f in frames)

    asyncio.run(_run())


def test_agent_chat_direct_antigravity_and_oneshot_stop_reply(tmp_path: Path) -> None:
    svc, app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            # 1. User speaks question via volume-
            res = (
                await client.post(
                    "/api/test/ptt",
                    json={"mode": "agent_chat", "text": "这个项目的架构是怎么分的？", "dry_run_input": True},
                )
            ).json()
            assert res["ok"] is True
            assert res["agent"]["source"] == "antigravity_direct_chat"
            assert res["reply"] == ""  # Never parrot user speech!
            assert svc.pending_voice_reply_until > time.time()
            # Ensure no TTS was sent parroting user question or asking for API Key
            tts_frames = [f for f in frames if f.get("type") == "tts_speak"]
            assert len(tts_frames) == 0

            # 2. Antigravity finishes and Stop Hook posts real reply_summary
            stop1 = (
                await client.post(
                    "/api/state",
                    json={
                        "status": "idle",
                        "termination_reason": "NO_TOOL_CALL",
                        "reply_summary": "项目分为笔端固件、桌面桥接、原生钩子和左侧栏插件四大模块。",
                    },
                )
            ).json()
            await asyncio.sleep(0.05)
            assert stop1["ok"] is True and stop1["voice_reply_spoken"] is True
            assert svc.pending_voice_reply_until == 0.0
            assert svc.hud_state["focus"] == "Antigravity 已回复"
            assert "四大模块" in svc.voice_history[0]["reply"]

            tts_frames = [f for f in frames if f.get("type") == "tts_speak"]
            assert len(tts_frames) == 1
            assert "四大模块" in tts_frames[0]["text"]
            assert "API Key" not in tts_frames[0]["text"]

            # 3. Subsequent normal Stop Hook MUST stay 100% silent (strictly one-shot!)
            stop2 = (
                await client.post(
                    "/api/state",
                    json={
                        "status": "idle",
                        "termination_reason": "NO_TOOL_CALL",
                        "reply_summary": "这是一条普通键盘对话或子代理的结束回复。",
                    },
                )
            ).json()
            await asyncio.sleep(0.05)
            assert stop2["ok"] is True and stop2["voice_reply_spoken"] is False
            tts_frames_after = [f for f in frames if f.get("type") == "tts_speak"]
            assert len(tts_frames_after) == 1

    asyncio.run(_run())


def test_agent_chat_conversation_service_fallback_on_isolated_desktop(tmp_path: Path) -> None:
    svc, _app, frames = _make_service_with_fake_pen(tmp_path, dry_run=False)

    async def _run() -> None:
        with (
            patch("server.get_desktop_info", return_value={"desktop": "exebox-1", "interactive_desktop": False}),
            patch.object(
                svc.agent,
                "send_to_new_antigravity_conversation",
                new=AsyncMock(
                    return_value={
                        "ok": True,
                        "conversation_id": "conv-12345678",
                        "source": "antigravity_conversation_service",
                    }
                ),
            ) as mock_conv,
        ):
            res = await svc.process_ptt_audio(
                mode="agent_chat", direct_text="帮我排查一下构建失败的原因", dry_run=False
            )

        assert res["ok"] is True
        mock_conv.assert_awaited_once_with("帮我排查一下构建失败的原因")
        assert res["agent"]["source"] == "antigravity_conversation_service"
        assert svc.pending_voice_reply_until > time.time()
        assert svc.voice_history[0]["agent_source"] == "antigravity_conversation_service"
        # Quiet HUD update, zero parroting, zero API Key mention
        assert [f for f in frames if f.get("type") == "tts_speak"] == []

    asyncio.run(_run())


def test_agent_chat_both_paths_failed_never_mentions_api_key(tmp_path: Path) -> None:
    svc, _app, frames = _make_service_with_fake_pen(tmp_path, dry_run=False)

    async def _run() -> None:
        with (
            patch("server.get_desktop_info", return_value={"desktop": "exebox-1", "interactive_desktop": False}),
            patch.object(
                svc.agent,
                "send_to_new_antigravity_conversation",
                new=AsyncMock(return_value={"ok": False, "reason": "unreachable"}),
            ),
        ):
            res = await svc.process_ptt_audio(
                mode="agent_chat", direct_text="你好，帮我查个问题", dry_run=False
            )

        assert res["ok"] is False
        assert res["reply"] == "未能连接到 Antigravity，请在魔棒侧边栏重启桌面桥接。"
        assert "API Key" not in res["reply"]
        assert "你好，帮我查个问题" not in res["reply"]
        tts_frames = [f for f in frames if f.get("type") == "tts_speak"]
        assert len(tts_frames) == 1 and tts_frames[0]["text"] == res["reply"]

    asyncio.run(_run())


def test_local_skills_still_respond_instantly(tmp_path: Path) -> None:
    svc, _app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        res = await svc.process_ptt_audio(
            mode="agent_chat", direct_text="切换音色为晓伊", dry_run=True
        )
        assert res["ok"] is True
        assert svc.config.get("edge_tts_voice") == "zh-CN-XiaoyiNeural"
        assert "晓伊" in res["reply"]

    asyncio.run(_run())


def test_speaker_volume_config_gain_curve_mute_and_voice_commands(tmp_path: Path) -> None:
    import io
    import wave
    import numpy as np
    from tts_engine import compute_volume_gain, scale_wav_pcm16

    # 1. Perceptual gain curve & clipping-safe PCM16 WAV scaling
    assert compute_volume_gain(0) == 0.0
    assert 0.10 <= compute_volume_gain(20) <= 0.13
    assert 0.85 <= compute_volume_gain(80) <= 0.95
    assert compute_volume_gain(100) == 1.25

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(np.array([10000, -10000, 30000], dtype="<i2").tobytes())
    scaled_wav = scale_wav_pcm16(buf.getvalue(), 0.5)
    with wave.open(io.BytesIO(scaled_wav), "rb") as rf:
        samples = np.frombuffer(rf.readframes(3), dtype="<i2")
    assert list(samples) == [5000, -5000, 15000]

    # 2. HTTP /api/status, POST /api/config -> set_volume downlink, hello sync, mute skip, voice commands
    svc, app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            st = (await client.get("/api/status")).json()
            assert st["speaker_volume"] == 80

            # Update volume via /api/config -> sends set_volume frame to pen
            r = (await client.post("/api/config", json={"speaker_volume": 55})).json()
            assert r["ok"] is True and r["config"]["speaker_volume"] == 55
            assert any(f == {"type": "set_volume", "volume": 55} for f in frames)

            # Pen hello reconnect also syncs current speaker_volume
            frames.clear()
            await svc.handle_pen_message(
                svc.gateway.sessions["pen-1"],
                {"type": "hello", "device": "TR205", "transport": "wifi", "battery": 99, "mode": "code_input"},
            )
            assert any(f == {"type": "set_volume", "volume": 55} for f in frames)

            # Voice commands: set 50%, quieter (-15 -> 35%), louder (+15 -> 50%), mute (0%), unmute (50%)
            r_50 = await svc.process_ptt_audio(mode="agent_chat", direct_text="音量调到50%", dry_run=True)
            assert r_50["ok"] and svc.get_speaker_volume() == 50
            assert any(f == {"type": "set_volume", "volume": 50} for f in frames)

            r_down = await svc.process_ptt_audio(mode="agent_chat", direct_text="声音调小一点", dry_run=True)
            assert r_down["ok"] and svc.get_speaker_volume() == 35

            r_up = await svc.process_ptt_audio(mode="agent_chat", direct_text="调大一点", dry_run=True)
            assert r_up["ok"] and svc.get_speaker_volume() == 50

            frames.clear()
            r_mute = await svc.process_ptt_audio(mode="agent_chat", direct_text="静音", dry_run=True)
            assert r_mute["ok"] and svc.get_speaker_volume() == 0
            assert any(f == {"type": "set_volume", "volume": 0} for f in frames)
            # When muted (volume == 0), TTS payload must be None and zero audio frames sent!
            assert await svc.tts.build_wand_tts_payload("测试播报") is None
            assert [f for f in frames if f.get("type") in ("tts_speak", "play_wav")] == []

            r_unmute = await svc.process_ptt_audio(mode="agent_chat", direct_text="取消静音", dry_run=True)
            assert r_unmute["ok"] and svc.get_speaker_volume() == 50
            assert any(f == {"type": "set_volume", "volume": 50} for f in frames)

    asyncio.run(_run())


def test_request_status_tts_and_status_tts_key_action_are_silently_ignored(tmp_path: Path) -> None:
    svc, _app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        await svc.handle_pen_message(
            svc.gateway.sessions["pen-1"], {"type": "request_status_tts"}
        )
        res = await svc.execute_key_action("status_tts", key="screen", mode="default_mode")
        assert res["ok"] is True and res.get("ignored") is True
        res2 = await svc.execute_key_action("speak_status", key="screen", mode="default_mode")
        assert res2["ok"] is True and res2.get("ignored") is True
        assert [f for f in frames if f.get("type") in ("tts_speak", "play_wav")] == []

    asyncio.run(_run())


def test_pen_hud_text_strips_emojis_and_special_glyphs(tmp_path: Path) -> None:
    svc, _app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        svc.hud_state["focus"] = "⚠ 异常：✦ 测试任务"
        svc.hud_state["last_text"] = "🎙 语音：⌨ Ctrl+S 🖱"
        await svc.push_hud_state_to_wand(speak_text="")
        st = next(f for f in reversed(frames) if f.get("type") == "state")
        for sym in ("⚠", "✦", "🎙", "⌨", "🖱", "⚡"):
            assert sym not in st["focus"]
            assert sym not in st["last_text"]
        assert "测试任务" in st["focus"] and "Ctrl+S" in st["last_text"]

    asyncio.run(_run())


def test_pen_mouse_smoother_spike_suppression_subpixel_and_delta_axis(tmp_path: Path) -> None:
    from win_input import PenMouseSmoother

    sm = PenMouseSmoother(min_cutoff=14.0, beta=0.06, max_step=45.0, glitch_drop_threshold=95.0)

    # 1. Sub-pixel remainder accumulation: 10 frames of +0.4px at 120Hz must emit ~4px total (zero lost sub-pixels!)
    t = 1.0
    emitted_x = 0
    for _ in range(10):
        dx, dy = sm.process(0.4, 0.0, active=True, now=t)
        emitted_x += dx
        assert dy == 0
        t += 1.0 / 120.0
    assert 3 <= emitted_x <= 5, emitted_x

    # 2. Extreme single-frame glitch (>95px right after slow movement) is dropped cleanly
    gx, gy = sm.process(140.0, -120.0, active=True, now=t)
    assert (gx, gy) == (0, 0)
    t += 1.0 / 120.0

    # 3. Large legitimate swipe (>45px) is clamped to <= 45px per packet so cursor never teleports
    sm.reset()
    cx, cy = sm.process(75.0, 0.0, active=True, now=t)
    assert 0 < cx <= 45 and cy == 0

    # 4. Lift (active=False) and >80ms gap reset internal smoother state cleanly
    lx, ly = sm.process(10.0, 10.0, active=False, now=t + 0.008)
    assert (lx, ly) == (0, 0)
    assert sm._initialized is False

    # 5. Server delta axis toggle: default matches penmoused baseline (zero double inversion);
    # toggling mouse_invert_x / mouse_invert_y flips sign immediately on host!
    svc, _app, _frames = _make_service_with_fake_pen(tmp_path, dry_run=True)
    r_def = svc.handle_mouse_packet({"t": "m", "active": True, "dx": 10, "dy": -6, "dry_run_input": True})
    assert r_def["dx"] == 10 and r_def["dy"] == -6

    svc.mouse_smoother.reset()
    svc.config.update({"mouse_invert_x": True, "mouse_invert_y": False})
    r_flip = svc.handle_mouse_packet({"t": "m", "active": True, "dx": 10, "dy": -6, "dry_run_input": True})
    assert r_flip["dx"] == -10 and r_flip["dy"] == 6


def test_queued_messages_state_flow_and_send_queued_now(tmp_path: Path) -> None:
    svc, app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            # 1. Mark Antigravity as busy running
            await client.post("/api/state", json={"status": "running", "focus": "正在构建项目"})
            assert svc._agy_busy is True

            # 2. User submits voice chat while Antigravity is busy -> queued_text pops up on wand HUD
            frames.clear()
            await client.post(
                "/api/test/ptt",
                json={"mode": "agent_chat", "text": "先停一下帮我看个报错", "dry_run_input": True},
            )
            assert svc.hud_state["queued_text"] == "先停一下帮我看个报错"
            assert any(
                f.get("type") == "state" and f.get("queued_text") == "先停一下帮我看个报错"
                for f in frames
            )

            # 3. Pen taps [立即插队发送] -> sends {"type": "send_queued_now"} -> clears queued_text & clicks UIA
            frames.clear()
            await svc.handle_pen_message(
                svc.gateway.sessions["pen-1"], {"type": "send_queued_now", "dry_run_input": True}
            )
            assert svc.hud_state["queued_text"] == ""
            assert svc.hud_state["focus"] == "已触发立即插队发送"
            assert any(f.get("type") == "state" and f.get("queued_text") == "" for f in frames)
            assert [f for f in frames if f.get("type") in ("tts_speak", "play_wav")] == []

            # 4. Also verify HTTP /api/voice/send_queued_now and idle auto-clear
            svc.hud_state["queued_text"] = "第二条排队消息"
            r_http = (await client.post("/api/voice/send_queued_now", json={"dry_run_input": True})).json()
            assert r_http["ok"] is True and r_http["queued_text"] == "第二条排队消息"
            assert svc.hud_state["queued_text"] == ""

            svc.hud_state["queued_text"] = "待清理排队"
            await client.post("/api/state", json={"status": "idle", "focus": "待命"})
            assert svc.hud_state["queued_text"] == "" and svc._agy_busy is False

    asyncio.run(_run())


def test_vol_down_mode_switch_and_antigravity_voice_mode_toggle(tmp_path: Path) -> None:
    svc, app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            st0 = (await client.get("/api/status")).json()
            assert st0["vol_down_mode"] == "agent_chat"
            assert st0["key_bindings"]["default_mode"]["vol_down"] == "ptt_agent_chat"

            # 1. Switch vol_down_mode -> voice_mode: auto-syncs vol_down=toggle_voice_mode & pushes to pen!
            frames.clear()
            r1 = (await client.post("/api/config", json={"vol_down_mode": "voice_mode"})).json()
            assert r1["ok"] is True
            assert r1["config"]["vol_down_mode"] == "voice_mode"
            assert r1["config"]["key_bindings"]["default_mode"]["vol_down"] == "toggle_voice_mode"
            assert any(
                f.get("type") == "key_bindings"
                and f["default_mode"]["vol_down"] == "toggle_voice_mode"
                for f in frames
            )

            # 2. Pen sends key_action: toggle_voice_mode -> silently toggles Voice Mode (zero TTS interruption!)
            frames.clear()
            await svc.handle_pen_message(
                svc.gateway.sessions["pen-1"],
                {
                    "type": "key_action",
                    "key": "vol_down",
                    "mode": "default_mode",
                    "action": "toggle_voice_mode",
                    "dry_run_input": True,
                },
            )
            assert svc.hud_state["focus"] == "已切换 Antigravity Voice Mode"
            assert any(f.get("type") == "state" and "Voice Mode" in f.get("focus", "") for f in frames)
            assert [f for f in frames if f.get("type") in ("tts_speak", "play_wav")] == []

            # 3. Direct HTTP POST /api/voice/toggle_voice_mode
            r_http = (await client.post("/api/voice/toggle_voice_mode", json={"dry_run_input": True})).json()
            assert r_http["ok"] is True and r_http["result"]["button_name"] == "Voice Mode"

            # 4. Switch back -> agent_chat restores ptt_agent_chat and syncs to pen
            frames.clear()
            r2 = (await client.post("/api/config", json={"vol_down_mode": "agent_chat"})).json()
            assert r2["ok"] is True
            assert r2["config"]["key_bindings"]["default_mode"]["vol_down"] == "ptt_agent_chat"
            assert any(
                f.get("type") == "key_bindings"
                and f["default_mode"]["vol_down"] == "ptt_agent_chat"
                for f in frames
            )

            # 5. Invalid mode rejected cleanly with HTTP 400
            r_bad = await client.post("/api/config", json={"vol_down_mode": "bogus"})
            assert r_bad.status_code == 400

    asyncio.run(_run())


def test_audio_stream_resample_devices_and_api_lifecycle(tmp_path: Path) -> None:
    import numpy as np
    from audio_stream import FRAME_BYTES, list_wasapi_loopback_devices, resample_to_16k_mono_s16le

    # 1. Vectorized 48kHz stereo -> 16kHz mono S16_LE downmix/resample produces exact 640 bytes for 20ms
    t = np.linspace(0.0, 0.02, 960, endpoint=False)  # 20ms @ 48kHz
    sine = (np.sin(2.0 * np.pi * 440.0 * t) * 16000.0).astype("<i2")
    stereo = np.stack([sine, sine], axis=1).reshape(-1).tobytes()
    out_pcm = resample_to_16k_mono_s16le(stereo, src_rate=48000, src_channels=2, is_float32=False)
    assert len(out_pcm) == FRAME_BYTES  # 320 samples * 2 bytes == 640 bytes

    # 2. PyAudioWPatch WASAPI Loopback enumeration works without error
    devs = list_wasapi_loopback_devices()
    assert isinstance(devs, list)

    # 3. API lifecycle & Voice Mode auto-stream toggle + pythonw no-window check
    svc, app, _frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            st = (await client.get("/api/status")).json()
            assert "audio_stream" in st
            assert st["audio_stream"]["udp_port"] == 8769
            assert st["audio_stream_auto_on_voice_mode"] is True

            with (
                patch.object(svc.audio_streamer, "start", return_value={"ok": True, "active": True, "target_ip": "192.0.2.35"}) as m_start,
                patch.object(svc.audio_streamer, "stop", return_value={"ok": True, "active": False}) as m_stop,
            ):
                r_start = (await client.post("/api/audio_stream/start", json={"device": "default"})).json()
                assert r_start["ok"] is True
                m_start.assert_called_once_with("192.0.2.35", "default")

                r_stop = (await client.post("/api/audio_stream/stop")).json()
                assert r_stop["ok"] is True
                m_stop.assert_called_once()

            # Verify Voice Mode triggers auto-start when auto_on_voice_mode=True and not dry_run
            with (
                patch("server.toggle_antigravity_voice_mode", return_value={"ok": True, "method": "uia_invoke", "button_name": "Send message"}),
                patch.object(svc.audio_streamer, "start", return_value={"ok": True, "active": True}) as m_auto_start,
            ):
                r_vm = await svc.trigger_toggle_voice_mode(dry_run=False, inspect_only=False)
                assert r_vm["ok"] is True
                m_auto_start.assert_called_once_with("192.0.2.35", "default")

    asyncio.run(_run())


def test_ls_credentials_priority_fresh_quota_and_hello_refresh(tmp_path: Path) -> None:
    svc, app, _frames = _make_service_with_fake_pen(tmp_path, dry_run=True)
    # Seed stale config.json credentials
    svc.config.update(
        {
            "antigravity_ls_address": "127.0.0.1:40001",
            "antigravity_csrf_token": "stale-cfg-token",
        }
    )

    fake_quota_file = {
        "agy_session": {
            "ls_address": "127.0.0.1:50002",
            "csrf_token": "hook-file-token",
        }
    }
    with patch("server.read_quota_file", return_value=fake_quota_file):
        # 1. Quota file agy_session MUST outrank stale config.json
        creds1 = svc._collect_ls_credentials()
        assert creds1[0] == ("127.0.0.1:50002", "hook-file-token")
        assert creds1[-1] == ("127.0.0.1:40001", "stale-cfg-token")

        # 2. Freshest in-memory POST /api/state credentials MUST outrank everything
        svc._latest_state_ls_address = "127.0.0.1:60003"
        svc._latest_state_csrf_token = "state-live-token"
        creds2 = svc._collect_ls_credentials()
        assert creds2[0] == ("127.0.0.1:60003", "state-live-token")
        assert creds2[1] == ("127.0.0.1:50002", "hook-file-token")

    # 3. Pen HELLO with bt_mac records pen_bt_mac & triggers immediate quota refresh
    async def _run() -> None:
        with (
            patch.object(svc, "poll_real_antigravity_quotas", new=AsyncMock(return_value={"ok": True})) as m_poll,
            patch.object(svc, "refresh_conversations", new=AsyncMock(return_value=[])) as m_conv,
        ):
            await svc.handle_pen_message(
                svc.gateway.sessions["pen-1"],
                {
                    "type": "hello",
                    "device": "TR205",
                    "battery": 91,
                    "mode": "code_input",
                    "bt_mac": "aa-bb-cc-dd-ee-ff",
                },
            )
            await asyncio.sleep(0.05)
            assert svc.pen_bt_mac == "AA:BB:CC:DD:EE:FF"
            assert svc.get_known_pen_bt_mac() == "AA:BB:CC:DD:EE:FF"
            assert m_poll.await_count >= 1
            assert m_conv.await_count >= 1

        # 4. POST /api/state with empty real_quotas also triggers poll_real_antigravity_quotas
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            svc.real_quotas = []
            with patch.object(svc, "poll_real_antigravity_quotas", new=AsyncMock(return_value={"ok": True})) as m_poll2:
                r = await client.post("/api/state", json={"status": "running", "focus": "编辑文件"})
                assert r.status_code == 200
                await asyncio.sleep(0.05)
                assert m_poll2.await_count >= 1

    asyncio.run(_run())


def test_bluetooth_scan_connect_disconnect_and_bt_pcm_chunk_stream(tmp_path: Path) -> None:
    import base64
    import ctypes
    import bt_manager as bm
    from audio_stream import BT_FRAME_BYTES, chunk_pcm_for_bt_rfcomm

    # 1. Verify Windows x64 BluetoothApis ctypes struct sizes & MAC roundtrip
    assert ctypes.sizeof(bm.BLUETOOTH_DEVICE_SEARCH_PARAMS) >= 32
    assert ctypes.sizeof(bm.BLUETOOTH_DEVICE_INFO) == 560
    assert bm.bth_addr_to_mac_str(bm.mac_str_to_bth_addr("AA:BB:CC:DD:EE:FF")) == "AA:BB:CC:DD:EE:FF"

    # 2. Verify 60ms (1920-byte) BT RFCOMM pcm_chunk framing
    pcm_buf = bytearray(b"\x01\x02" * 2000)  # 4000 bytes -> 2 complete 1920B frames + 160B remainder
    chunks = chunk_pcm_for_bt_rfcomm(pcm_buf)
    assert len(chunks) == 2
    assert len(pcm_buf) == 4000 - 2 * BT_FRAME_BYTES
    assert chunks[0]["type"] == "pcm_chunk"
    assert len(base64.b64decode(chunks[0]["audio_b64"])) == BT_FRAME_BYTES

    # 3. Verify /api/bt/* endpoints & BT-only auto-selection for audio streaming
    svc, app, _wifi_frames = _make_service_with_fake_pen(tmp_path, dry_run=True)
    svc.pen_bt_mac = "AA:BB:CC:DD:EE:FF"

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            with patch(
                "server.scan_bluetooth_devices",
                return_value=[
                    {
                        "name": "VibeCodingWand-TR205",
                        "mac": "AA:BB:CC:DD:EE:FF",
                        "paired": False,
                        "connected": False,
                        "is_wand": True,
                        "known_from_pen": True,
                    }
                ],
            ):
                r_scan = (await client.post("/api/bt/scan", json={"issue_inquiry": False})).json()
                assert r_scan["ok"] is True
                assert r_scan["pen_bt_mac"] == "AA:BB:CC:DD:EE:FF"
                assert r_scan["devices"][0]["mac"] == "AA:BB:CC:DD:EE:FF"

            # Simulate active BT-only session (no Wi-Fi)
            svc.gateway.sessions.clear()
            bt_frames: list[dict] = []

            async def _bt_send(raw: bytes) -> bool:
                bt_frames.append(json.loads(raw.decode("utf-8").strip()))
                return True

            svc.gateway.sessions["bt-1"] = PenSession(
                session_id="bt-1",
                transport="bt",
                peer="bt://AA:BB:CC:DD:EE:FF:1",
                send_fn=_bt_send,
                close_fn=lambda: None,
                bt_mac="AA:BB:CC:DD:EE:FF",
            )

            st = (await client.get("/api/status")).json()
            assert st["bt_connected"] is True
            assert st["bt_voice_mode_audio"] is True
            assert st["pen_bt_mac"] == "AA:BB:CC:DD:EE:FF"

            # /api/bt/test_audio over active BT sends 3 pcm_chunk frames
            r_ta = (await client.post("/api/bt/test_audio")).json()
            assert r_ta["ok"] is True and r_ta["transport"] == "bt_rfcomm" and r_ta["chunks_sent"] == 3
            assert sum(1 for f in bt_frames if f.get("type") == "pcm_chunk") == 3

            # Audio stream auto-selects bt_rfcomm when BT connected without Wi-Fi IP
            with patch.object(
                svc.audio_streamer,
                "start",
                return_value={"ok": True, "active": True, "transport": "bt_rfcomm"},
            ) as m_bt_stream:
                r_as = (await client.post("/api/audio_stream/start", json={"device": "default"})).json()
                assert r_as["ok"] is True
                args = m_bt_stream.call_args[0]
                assert args[2] == "bt_rfcomm" and callable(args[3])

            # /api/bt/disconnect closes BT session cleanly
            r_disc = (await client.post("/api/bt/disconnect")).json()
            assert r_disc["ok"] is True and r_disc["connected"] is False
            assert svc.gateway.has_bt_session() is False

    asyncio.run(_run())


def test_delete_queued_msg_and_auto_hide_watcher(tmp_path: Path) -> None:
    svc, app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            # 1. Pen sends delete_queued_msg -> silently clears queued_text & triggers UIA delete
            svc.hud_state["queued_text"] = "帮我删除这条排队消息"
            frames.clear()
            await svc.handle_pen_message(
                svc.gateway.sessions["pen-1"],
                {"type": "delete_queued_msg", "dry_run_input": True},
            )
            assert svc.hud_state["queued_text"] == ""
            assert svc.hud_state["focus"] == "已删除排队消息"
            assert any(f.get("type") == "state" and f.get("queued_text") == "" for f in frames)
            assert [f for f in frames if f.get("type") in ("tts_speak", "play_wav")] == []

            # 2. HTTP /api/voice/delete_queued_msg also works
            svc.hud_state["queued_text"] = "第二条待删排队"
            r_del = (await client.post("/api/voice/delete_queued_msg", json={"dry_run_input": True})).json()
            assert r_del["ok"] is True and r_del["queued_text"] == "第二条待删排队"
            assert svc.hud_state["queued_text"] == ""

            # 3. Watcher NEVER falsely clears when probe returns known=False, DOES clear when known=True, exists=False
            svc.desktop_isolated = False
            svc.hud_state["queued_text"] = "还在排队的消息"
            frames.clear()
            with patch(
                "server.get_antigravity_queued_message_info",
                return_value={"known": False, "exists": False, "text": ""},
            ):
                watcher = asyncio.create_task(svc._queued_messages_watch_loop())
                try:
                    await asyncio.sleep(2.2)
                finally:
                    watcher.cancel()
                    try:
                        await watcher
                    except asyncio.CancelledError:
                        pass
                assert svc.hud_state["queued_text"] == "还在排队的消息"

            with patch(
                "server.get_antigravity_queued_message_info",
                return_value={"known": True, "exists": False, "text": ""},
            ):
                watcher = asyncio.create_task(svc._queued_messages_watch_loop())
                try:
                    await asyncio.sleep(2.2)
                finally:
                    watcher.cancel()
                    try:
                        await watcher
                    except asyncio.CancelledError:
                        pass
                assert svc.hud_state["queued_text"] == ""
                assert any(f.get("type") == "state" and f.get("queued_text") == "" for f in frames)

    asyncio.run(_run())


def test_desktop_typed_queued_message_auto_popup_and_auto_hide(tmp_path: Path) -> None:
    from win_input import extract_queued_text_from_button_name

    # 1. Exact extraction of queued prompt text from Antigravity UIA 'Send now: <text>' button name
    assert extract_queued_text_from_button_name("Send now: 帮我检查一下蓝牙连接日志") == "帮我检查一下蓝牙连接日志"
    assert extract_queued_text_from_button_name("立即发送：优化渲染性能") == "优化渲染性能"
    assert extract_queued_text_from_button_name("Send now") == ""

    svc, _app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)
    svc.desktop_isolated = False

    async def _run() -> None:
        # 2. Idle with empty queued_text -> 0 UIA probes invoked
        svc.hud_state["status"] = "idle"
        svc.hud_state["queued_text"] = ""
        with patch("server.get_antigravity_queued_message_info") as m_idle_probe:
            w_idle = asyncio.create_task(svc._queued_messages_watch_loop())
            try:
                await asyncio.sleep(2.2)
            finally:
                w_idle.cancel()
                try:
                    await w_idle
                except asyncio.CancelledError:
                    pass
            assert m_idle_probe.call_count == 0

        # 3. Running + user types message on desktop into Queued Messages -> pen auto-pops queued_text,
        #    then user deletes it on desktop -> pen auto-hides queued_text!
        svc.hud_state["status"] = "running"
        svc.hud_state["queued_text"] = ""
        frames.clear()

        probe_seq = [
            {"known": True, "exists": True, "text": "电脑端键盘打字的排队指令"},
            {"known": True, "exists": False, "text": ""},
        ]
        idx = {"n": 0}

        def _fake_probe():
            i = min(idx["n"], len(probe_seq) - 1)
            idx["n"] += 1
            return probe_seq[i]

        with patch("server.get_antigravity_queued_message_info", side_effect=_fake_probe):
            w_live = asyncio.create_task(svc._queued_messages_watch_loop())
            try:
                # Tick 1 (~2.0s): detects desktop queued message -> pops on pen
                await asyncio.sleep(2.3)
                assert svc.hud_state["queued_text"] == "电脑端键盘打字的排队指令"
                assert any(
                    f.get("type") == "state" and f.get("queued_text") == "电脑端键盘打字的排队指令"
                    for f in frames
                )
                # Tick 2 (~4.0s): desktop cleared -> auto-hides on pen
                await asyncio.sleep(2.2)
                assert svc.hud_state["queued_text"] == ""
                assert frames[-1].get("type") == "state" and frames[-1].get("queued_text") == ""
            finally:
                w_live.cancel()
                try:
                    await w_live
                except asyncio.CancelledError:
                    pass

    asyncio.run(_run())


def test_conversation_title_sync_quota_groups_and_pen_reverse_control(tmp_path: Path) -> None:
    from win_input import extract_conversation_title_from_window_text

    # 1. Exact title extraction from Antigravity Win32 window caption
    assert (
        extract_conversation_title_from_window_text(
            "搜狗糖猫词典笔识别状态 - Outside of project - Antigravity"
        )
        == "搜狗糖猫词典笔识别状态"
    )
    assert extract_conversation_title_from_window_text("Antigravity") == ""

    svc, app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)
    svc.desktop_isolated = False
    svc.real_quotas = [
        {"label": "Claude Opus 5.5 (Thinking)", "model": "claude-opus-5-5", "pct": 100, "reset_bj_hhmm": "18:25"},
        {"label": "Claude Opus 5.5 (Low)", "model": "claude-opus-5-5-low", "pct": 100, "reset_bj_hhmm": "18:25"},
        {"label": "Gemini 4 Neon (High)", "model": "gemini-4-neon-high", "pct": 80, "reset_bj_hhmm": "21:00"},
        {"label": "Gemini 4 Carbon", "model": "gemini-4-carbon", "pct": 60, "reset_bj_hhmm": "22:30"},
    ]

    async def _run() -> None:
        # 2. Deduplicated quota_groups (<=4) & conversations included in pushed state
        groups = svc.build_quota_groups()
        assert len(groups) == 2
        assert groups[0] == {"label": "Claude Opus 5.5", "pct": 100, "reset": "18:25"}
        assert groups[1] == {"label": "Gemini 4", "pct": 80, "reset": "21:00"}

        fake_list_resp = {
            "conversations": [
                {
                    "id": "c-1",
                    "annotations": {"title": "搜狗糖猫词典笔识别状态"},
                    "state": {"runState": "RUN_STATE_RUNNING", "summary": "备用摘要"},
                },
                {
                    "id": "c-2",
                    "annotations": {"title": ""},
                    "state": {"runState": "RUN_STATE_IDLE", "summary": "修复前端构建缓存"},
                },
                {
                    "id": "c-3",
                    "annotations": {"title": "<voice_instructions>请简短回复用户关于蓝牙音频流的问题</voice_instructions>"},
                    "state": {"runState": "RUN_STATE_IDLE", "summary": "蓝牙语音对话"},
                },
                {
                    "id": "c-4",
                    "annotations": {"title": "<voice_instructions>没有摘要时的系统语音提示词超长测试内容截取前二十字</voice_instructions>"},
                    "state": {"runState": "RUN_STATE_IDLE"},
                },
            ]
        }
        with (
            patch("server.get_active_antigravity_conversation_title", return_value="搜狗糖猫词典笔识别状态"),
            patch.object(svc, "_call_conversation_service", new=AsyncMock(return_value=fake_list_resp)),
        ):
            svc.hud_state["queued_text"] = "旧对话遗留排队"
            frames.clear()
            watch_task = asyncio.create_task(svc._active_conversation_watch_loop())
            try:
                await asyncio.sleep(0.45)
            finally:
                watch_task.cancel()
                try:
                    await watch_task
                except asyncio.CancelledError:
                    pass

            assert svc.hud_state["conversation_title"] == "搜狗糖猫词典笔识别状态"
            assert svc.hud_state["queued_text"] == ""
            assert svc.hud_state["status"] == "running"
            state_frames = [f for f in frames if f.get("type") == "state"]
            assert state_frames
            last_state = state_frames[-1]
            assert last_state["conversation_title"] == "搜狗糖猫词典笔识别状态"
            assert len(last_state["quota_groups"]) == 2
            assert len(last_state["conversations"]) == 4
            assert last_state["conversations"][0]["active"] is True
            assert last_state["conversations"][0]["running"] is True
            assert last_state["conversations"][1]["title"] == "修复前端构建缓存"
            assert last_state["conversations"][1]["running"] is False
            # System <voice_instructions> placeholder falls back cleanly to state.summary or stripped <=20 chars
            assert last_state["conversations"][2]["title"] == "蓝牙语音对话"
            assert "<voice_instructions>" not in last_state["conversations"][3]["title"]
            assert len(last_state["conversations"][3]["title"]) <= 20

        # 3. Pen reverse volume_change updates config WITHOUT echoing set_volume back to pen
        frames.clear()
        await svc.handle_pen_message(
            svc.gateway.sessions["pen-1"],
            {"type": "volume_change", "volume": 35},
        )
        assert svc.get_speaker_volume() == 35
        assert [f for f in frames if f.get("type") == "set_volume"] == []

        # 4. Pen reverse switch_conversation switches conversation and pushes updated title
        frames.clear()
        await svc.handle_pen_message(
            svc.gateway.sessions["pen-1"],
            {"type": "switch_conversation", "id": "c-2", "title": "修复前端构建缓存", "dry_run_input": True},
        )
        assert svc.hud_state["conversation_title"] == "修复前端构建缓存"
        assert any(
            f.get("type") == "state" and f.get("conversation_title") == "修复前端构建缓存"
            for f in frames
        )

    asyncio.run(_run())


def test_bt_ssp_auth_callback_structs_response_and_win_settings(tmp_path: Path) -> None:
    import ctypes
    import bt_manager as bm

    # 1. Exact x64 Windows SDK bluetoothapis.h struct sizes
    assert ctypes.sizeof(bm.BLUETOOTH_DEVICE_INFO) == 560
    assert ctypes.sizeof(bm.BLUETOOTH_AUTHENTICATION_CALLBACK_PARAMS) == 576
    assert ctypes.sizeof(bm.BLUETOOTH_AUTHENTICATE_RESPONSE) == 48

    # 2. build_auth_response for NumericComparison, Legacy PIN, and Passkey
    addr = bm.mac_str_to_bth_addr("AA:BB:CC:DD:EE:FF")

    p_num = bm.BLUETOOTH_AUTHENTICATION_CALLBACK_PARAMS()
    p_num.deviceInfo.Address = addr
    p_num.authenticationMethod = bm.BLUETOOTH_AUTHENTICATION_METHOD_NUMERIC_COMPARISON
    p_num.value.Numeric_Value = 42089
    r_num, m_num = bm.build_auth_response(p_num)
    assert r_num.negativeResponse == 0
    assert r_num.authMethod == bm.BLUETOOTH_AUTHENTICATION_METHOD_NUMERIC_COMPARISON
    assert r_num.info.numericCompInfo.NumericValue == 42089
    assert m_num["method"] == "numeric_comparison" and m_num["pin_code"] == "042089"

    p_leg = bm.BLUETOOTH_AUTHENTICATION_CALLBACK_PARAMS()
    p_leg.deviceInfo.Address = addr
    p_leg.authenticationMethod = bm.BLUETOOTH_AUTHENTICATION_METHOD_LEGACY
    r_leg, m_leg = bm.build_auth_response(p_leg, default_pin="0000")
    assert r_leg.negativeResponse == 0
    assert r_leg.info.pinInfo.pinLength == 4
    assert bytes(r_leg.info.pinInfo.pin[:4]) == b"0000"
    assert m_leg["method"] == "legacy_pin" and m_leg["pin_code"] == "0000"

    p_pk = bm.BLUETOOTH_AUTHENTICATION_CALLBACK_PARAMS()
    p_pk.deviceInfo.Address = addr
    p_pk.authenticationMethod = bm.BLUETOOTH_AUTHENTICATION_METHOD_PASSKEY
    r_pk, m_pk = bm.build_auth_response(p_pk)
    assert r_pk.negativeResponse == 0 and r_pk.info.passkeyInfo.passkey == 0
    assert m_pk["method"] == "passkey" and m_pk["pin_code"] == "000000"

    # 3. Simulate full Register -> Authenticate (invokes callback) -> SendResponse -> Unregister lifecycle
    recorded: Dict[str, Any] = {"unregistered": False, "sent_numeric": None, "sent_negative": None}

    class _FakeBthDll:
        def __init__(self) -> None:
            self._cb = None

        def BluetoothRegisterForAuthenticationEx(self, _p_dev, p_hreg, cb, _pv):
            self._cb = cb
            p_hreg._obj.value = 0x1234
            return bm.ERROR_SUCCESS

        def BluetoothSendAuthenticationResponseEx(self, _hradio, p_resp):
            resp_obj = p_resp._obj
            recorded["sent_numeric"] = int(resp_obj.info.numericCompInfo.NumericValue)
            recorded["sent_negative"] = int(resp_obj.negativeResponse)
            return bm.ERROR_SUCCESS

        def BluetoothAuthenticateDeviceEx(self, _hwnd, _hradio, p_dev, _poob, _req):
            cb_params = bm.BLUETOOTH_AUTHENTICATION_CALLBACK_PARAMS()
            cb_params.deviceInfo = p_dev._obj
            cb_params.authenticationMethod = bm.BLUETOOTH_AUTHENTICATION_METHOD_NUMERIC_COMPARISON
            cb_params.value.Numeric_Value = 654321
            assert self._cb is not None
            ok = self._cb(None, ctypes.pointer(cb_params))
            assert ok == 1
            return bm.ERROR_SUCCESS

        def BluetoothUnregisterAuthentication(self, hreg):
            if hreg.value == 0x1234:
                recorded["unregistered"] = True
            return 1

    with patch("bt_manager._get_bth_auth_dll", return_value=_FakeBthDll()):
        res = bm.authenticate_bt_device("AA:BB:CC:DD:EE:FF")
        assert res["ok"] is True and res["paired"] is True
        assert res["method"] == "numeric_comparison"
        assert res["pin_code"] == "654321"
        assert res["callback_invoked"] is True
        assert res["send_response_code"] == bm.ERROR_SUCCESS
        assert recorded["sent_numeric"] == 654321
        assert recorded["sent_negative"] == 0
        assert recorded["unregistered"] is True

    # 4. Verify POST /api/bt/connect returns rich pairing info & POST /api/bt/open_win_settings opens URI
    svc, app, _frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            with patch(
                "bt_manager.authenticate_bt_device",
                return_value={
                    "ok": True,
                    "paired": True,
                    "already_paired": False,
                    "method": "numeric_comparison",
                    "pin_code": "654321",
                    "win32_error": 0,
                    "message": "蓝牙配对成功（PIN 654321 已确认）",
                    "error": "",
                },
            ):
                r_conn = (
                    await client.post("/api/bt/connect", json={"mac": "AA:BB:CC:DD:EE:FF", "channel": 1})
                ).json()
                assert r_conn["paired"] is True
                assert r_conn["pin_code"] == "654321"
                assert r_conn["win32_error"] == 0
                assert "message" in r_conn and r_conn["message"]

            with patch("server.os.startfile", create=True) as m_startfile:
                r_set = (await client.post("/api/bt/open_win_settings")).json()
                assert r_set["ok"] is True and r_set["uri"] == "ms-settings:bluetooth"
                m_startfile.assert_called_once_with("ms-settings:bluetooth")

    asyncio.run(_run())


def test_notify_settings_complete_approval_and_pen_reverse_sync(tmp_path: Path) -> None:
    svc, app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _run() -> None:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            # 1. Defaults exposed in /api/status
            st0 = (await client.get("/api/status")).json()
            assert st0["notify_on_complete"] == "off"
            assert st0["notify_on_approval"] == "tts"

            # 2. notify_on_complete = off -> silent on Stop NO_TOOL_CALL
            frames.clear()
            with patch.object(svc, "speak_to_wand", new=AsyncMock(return_value={"ok": True})) as m_spk:
                await client.post(
                    "/api/state",
                    json={"status": "idle", "termination_reason": "NO_TOOL_CALL", "focus": "完成"},
                )
                await asyncio.sleep(0.05)
                assert m_spk.await_count == 0
                assert [f for f in frames if f.get("type") == "play_chime"] == []

            # 3. notify_on_complete = chime -> sends play_chime(complete) with 4s debounce
            frames.clear()
            r_cfg = (await client.post("/api/config", json={"notify_on_complete": "chime"})).json()
            assert r_cfg["config"]["notify_on_complete"] == "chime"
            assert any(f.get("type") == "state" and f.get("notify_on_complete") == "chime" for f in frames)

            frames.clear()
            svc._last_complete_notify_ts = 0.0
            await client.post("/api/state", json={"status": "idle", "termination_reason": "NO_TOOL_CALL"})
            await client.post("/api/state", json={"status": "idle", "termination_reason": "NO_TOOL_CALL"})
            chimes = [f for f in frames if f.get("type") == "play_chime" and f.get("kind") == "complete"]
            assert len(chimes) == 1  # debounced second Stop within 4s!

            # 4. notify_on_complete = tts -> speaks "任务已完成"
            await client.post("/api/config", json={"notify_on_complete": "tts"})
            svc._last_complete_notify_ts = 0.0
            with patch.object(svc, "speak_to_wand", new=AsyncMock(return_value={"ok": True})) as m_spk2:
                await client.post("/api/state", json={"status": "idle", "termination_reason": "NO_TOOL_CALL"})
                await asyncio.sleep(0.05)
                m_spk2.assert_awaited_once_with("任务已完成")

            # 5. notify_on_approval = off / chime / tts (pen_offline & host_edgetts)
            async def _run_approval_case(mode: str, tts_mode: str):
                svc.config.update({"notify_on_approval": mode, "tts_mode": tts_mode})
                frames.clear()
                with patch.object(svc, "speak_to_wand", new=AsyncMock(return_value={"ok": True})) as m_ap_spk:
                    task = asyncio.create_task(
                        client.post(
                            "/api/approval",
                            json={"id": f"ap-{mode}-{tts_mode}", "tool": "run_command", "summary": "测试命令", "timeout": 5.0},
                        )
                    )
                    await asyncio.sleep(0.06)
                    await svc.resolve_approval(f"ap-{mode}-{tts_mode}", "allow", source="wand_button")
                    resp = await task
                    assert resp.json()["decision"] == "allow"
                    await asyncio.sleep(0.02)
                    ap_frames = [f for f in frames if f.get("type") == "approval_request"]
                    assert len(ap_frames) == 1
                    return ap_frames[0], m_ap_spk

            f_off, m_off = await _run_approval_case("off", "pen_offline")
            assert f_off["speak"] == "" and f_off["chime"] == "" and m_off.await_count == 0

            f_chime, m_chime = await _run_approval_case("chime", "pen_offline")
            assert f_chime["speak"] == "" and f_chime["chime"] == "approval" and m_chime.await_count == 0

            f_tts_pen, m_tts_pen = await _run_approval_case("tts", "pen_offline")
            assert f_tts_pen["speak"] == "请审批" and f_tts_pen["chime"] == "" and m_tts_pen.await_count == 0

            f_tts_edge, m_tts_edge = await _run_approval_case("tts", "host_edgetts")
            assert f_tts_edge["speak"] == "" and f_tts_edge["chime"] == ""
            m_tts_edge.assert_awaited_once_with("请审批", override_mode="host_edgetts")

            # 6. Pen reverse notify_settings updates config WITHOUT echoing state back to pen
            frames.clear()
            await svc.handle_pen_message(
                svc.gateway.sessions["pen-1"],
                {"type": "notify_settings", "notify_on_complete": "chime", "notify_on_approval": "off"},
            )
            assert svc.get_notify_on_complete() == "chime"
            assert svc.get_notify_on_approval() == "off"
            assert [f for f in frames if f.get("type") == "state"] == []

    asyncio.run(_run())


def test_quota_groups_family_merge_dirty_push_and_subagent_model_guard(tmp_path: Path) -> None:
    svc, app, frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    # 1. 14 Gemini 4 variants + 6 Claude 5.5 variants -> must output Gemini 4 AND Claude Opus 5.5 + Claude Sonnet 5.5
    def _make_mock_configs(g4_frac: float) -> list[dict]:
        g4_variants = [
            "Gemini 4 Neon (High)",
            "Gemini 4 Neon (Medium)",
            "Gemini 4 Neon (Low)",
            "Gemini 4 Carbon (High)",
            "Gemini 4 Carbon (Medium)",
            "Gemini 4 Carbon (Low)",
            "Gemini 4 Hydrogen (High)",
            "Gemini 4 Hydrogen (Low)",
            "Gemini 4 Orchestrator",
            "Gemini 4 Pro (High)",
            "Gemini 4 Pro (Low)",
            "Gemini 4 Flash (Preview)",
            "Orchestrator (Default)",
            "Gemini 4 Neon",
        ]
        claude_variants = [
            "Claude Opus 5.5 (Thinking)",
            "Claude Opus 5.5 (High)",
            "Claude Opus 5.5 (Low)",
            "Claude Sonnet 5.5 (Thinking)",
            "Claude Sonnet 5.5 (High)",
            "Claude Sonnet 5.5 (Low)",
        ]
        out = []
        for lbl in g4_variants:
            out.append(
                {
                    "label": lbl,
                    "modelOrAlias": {"model": lbl.lower().replace(" ", "-")},
                    "quotaInfo": {"remainingFraction": g4_frac, "resetTime": "2026-12-07T10:13:00Z"},
                }
            )
        for lbl in claude_variants:
            out.append(
                {
                    "label": lbl,
                    "modelOrAlias": {"model": lbl.lower().replace(" ", "-")},
                    "quotaInfo": {"remainingFraction": 1.0, "resetTime": "2026-12-07T10:25:00Z"},
                }
            )
        return out

    svc._latest_state_ls_address = "127.0.0.1:59999"
    svc._latest_state_csrf_token = "tok-quota"
    # Active model is Claude Opus 5.5 (100% unchanged), while Gemini 4 pool drops 64% -> 62%!
    svc.hud_state["model"] = "Claude Opus 5.5 (Thinking)"

    class _MockResp:
        def __init__(self, frac: float) -> None:
            self.status_code = 200
            self._frac = frac

        def json(self) -> dict:
            return {
                "userStatus": {
                    "cascadeModelConfigData": {"clientModelConfigs": _make_mock_configs(self._frac)}
                }
            }

    async def _run() -> None:
        # First poll: Gemini 4 at 64%, Claude Opus 5.5 & Sonnet 5.5 at 100%
        with patch("server.httpx.AsyncClient.post", new=AsyncMock(return_value=_MockResp(0.64))):
            r1 = await svc.poll_real_antigravity_quotas(push_to_wand=True)
            assert r1["ok"] is True
            groups1 = svc.build_quota_groups()
            labels1 = [g["label"] for g in groups1]
            assert labels1 == ["Gemini 4", "Claude Opus 5.5", "Claude Sonnet 5.5"]
            assert groups1[0]["pct"] == 64
            assert groups1[1]["pct"] == 100
            assert groups1[2]["pct"] == 100

        # Second poll: main model (Claude Opus 5.5) STILL 100%, ONLY Gemini 4 pool drops 64% -> 62%
        frames.clear()
        with patch("server.httpx.AsyncClient.post", new=AsyncMock(return_value=_MockResp(0.62))):
            r2 = await svc.poll_real_antigravity_quotas(push_to_wand=True)
            assert r2["ok"] is True
            state_frames = [f for f in frames if f.get("type") == "state"]
            assert len(state_frames) == 1
            assert state_frames[0]["quota_groups"][0] == {"label": "Gemini 4", "pct": 62, "reset": "18:13"}
            assert state_frames[0]["quota_groups"][1]["label"] == "Claude Opus 5.5"
            assert state_frames[0]["quota_groups"][2]["label"] == "Claude Sonnet 5.5"

        # 3. Background Swarm subagent conversation_id does NOT hijack main screen model
        svc.hud_state["conversation_title"] = "主对话"
        svc.conversations_cache = [{"id": "main-conv-1", "title": "主对话", "running": True}]
        svc.hud_state["model"] = "Claude Opus 5.5 (Thinking)"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            await client.post(
                "/api/state",
                json={"status": "running", "model": "gemini-4-neon-low", "conversation_id": "subagent-99"},
            )
            assert svc.hud_state["model"] == "Claude Opus 5.5 (Thinking)"
            await client.post(
                "/api/state",
                json={"status": "running", "model": "Gemini 4 Neon (High)", "conversation_id": "main-conv-1"},
            )
            assert svc.hud_state["model"] == "Gemini 4 Neon (High)"

    asyncio.run(_run())


def test_ls_stale_self_healing_recent_conversations_persistence_and_sync_script(
    tmp_path: Path, monkeypatch
) -> None:
    import config as cfg_mod
    import sync_agy_ls

    fake_quota_path = tmp_path / "vibewand_quota.json"
    monkeypatch.setattr(cfg_mod, "QUOTA_PATH", fake_quota_path)
    monkeypatch.delenv("ANTIGRAVITY_LS_ADDRESS", raising=False)
    monkeypatch.delenv("ANTIGRAVITY_CSRF_TOKEN", raising=False)

    svc, app, _frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    class _FailClientPost:
        async def __call__(self, *_a, **_kw):
            raise httpx.ConnectError("Connection refused")

    class _OkQuotaResp:
        status_code = 200

        def json(self) -> dict:
            return {
                "userStatus": {
                    "cascadeModelConfigData": {
                        "clientModelConfigs": [
                            {
                                "label": "Gemini 4 Neon (High)",
                                "modelOrAlias": {"model": "gemini-4-neon-high"},
                                "quotaInfo": {"remainingFraction": 0.72, "resetTime": "2026-12-07T10:13:00Z"},
                            }
                        ]
                    }
                }
            }

    async def _run() -> None:
        # 1. All LS credentials fail -> ls_stale becomes True and exposed in /api/status
        svc._latest_state_ls_address = "127.0.0.1:41111"
        svc._latest_state_csrf_token = "old-token"
        with patch("server.httpx.AsyncClient.post", new=AsyncMock(side_effect=httpx.ConnectError("refused"))):
            res_fail = await svc.poll_real_antigravity_quotas(push_to_wand=False)
            assert res_fail["ok"] is False
            assert svc.ls_stale is True
            assert svc.real_quota_error

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", trust_env=False
        ) as client:
            st = (await client.get("/api/status")).json()
            assert st["ls_stale"] is True
            assert st["ls_error"]

            # 2. Receiving new ls_address via POST /api/config IMMEDIATELY schedules both quota & conversation refresh
            with (
                patch.object(svc, "_poll_real_quotas_once", new=AsyncMock(return_value={"ok": True})) as m_q1,
                patch.object(svc, "_refresh_conversations_once", new=AsyncMock(return_value=[])) as m_c1,
            ):
                r_cfg = await client.post(
                    "/api/config",
                    json={"antigravity_ls_address": "127.0.0.1:52222", "antigravity_csrf_token": "fresh-tok-1"},
                )
                assert r_cfg.status_code == 200
                await asyncio.sleep(0.05)
                assert m_q1.await_count == 1
                assert m_c1.await_count == 1

            # 3. Receiving new ls_address via POST /api/state ALSO immediately schedules both quota & conversation refresh
            with (
                patch.object(svc, "_poll_real_quotas_once", new=AsyncMock(return_value={"ok": True})) as m_q2,
                patch.object(svc, "_refresh_conversations_once", new=AsyncMock(return_value=[])) as m_c2,
            ):
                r_st = await client.post(
                    "/api/state",
                    json={"ls_address": "127.0.0.1:53333", "csrf_token": "fresh-tok-2"},
                )
                assert r_st.status_code == 200
                await asyncio.sleep(0.05)
                assert m_q2.await_count == 1
                assert m_c2.await_count == 1

        # 4. Successful poll flips ls_stale -> False & persists working LS credentials to config.json + quota file
        with patch("server.httpx.AsyncClient.post", new=AsyncMock(return_value=_OkQuotaResp())):
            res_ok = await svc.poll_real_antigravity_quotas(push_to_wand=False)
            assert res_ok["ok"] is True
            assert svc.ls_stale is False
            assert svc.real_quota_error == ""
            assert svc.config.get("antigravity_ls_address") == "127.0.0.1:53333"
            saved_q = json.loads(fake_quota_path.read_text(encoding="utf-8"))
            assert saved_q["agy_session"]["ls_address"] == "127.0.0.1:53333"
            assert saved_q["agy_session"]["csrf_token"] == "fresh-tok-2"

        # 5. Successful refresh_conversations persists recent_conversations; fresh service reloads them on startup
        fake_convs = {
            "conversations": [
                {"id": "conv-a", "annotations": {"title": "搜狗魔棒全栈联调"}, "state": {"runState": "RUN_STATE_RUNNING"}},
                {"id": "conv-b", "annotations": {"title": "蓝牙音频低延迟优化"}, "state": {"runState": "RUN_STATE_IDLE"}},
            ]
        }
        with patch.object(svc, "_call_conversation_service", new=AsyncMock(return_value=fake_convs)):
            convs = await svc.refresh_conversations(push_to_wand=False)
            assert len(convs) == 2
            saved_q2 = json.loads(fake_quota_path.read_text(encoding="utf-8"))
            assert len(saved_q2["recent_conversations"]) == 2
            assert saved_q2["recent_conversations"][0]["title"] == "搜狗魔棒全栈联调"

        # Simulate brand-new HostBridgeService restart -> automatically restores persisted recent_conversations!
        svc_restarted = HostBridgeService(
            config=ConfigManager(tmp_path / "cfg_restart.json"),
            dry_run_input=True,
            enable_adb=False,
        )
        assert len(svc_restarted.conversations_cache) == 2
        assert svc_restarted.conversations_cache[0]["title"] == "搜狗魔棒全栈联调"

        # When ListConversations is temporarily unreachable, active window title is pinned at top (never blank!)
        svc_restarted.hud_state["conversation_title"] = "重启后当前新对话"
        with patch.object(svc_restarted, "_call_conversation_service", new=AsyncMock(return_value=None)):
            pinned = await svc_restarted.refresh_conversations(push_to_wand=False)
            assert pinned[0]["title"] == "重启后当前新对话"
            assert pinned[0]["active"] is True

    asyncio.run(_run())

    # 6. Verify pure-stdlib sync_agy_ls.py idempotency (synced -> unchanged -> ls_stale resync -> offline clean exit 0)
    fake_cfg_path = tmp_path / "sync_config.json"
    posted_urls: list[tuple[str, dict]] = []

    def _fake_post(url: str, payload: dict, timeout: float = 1.5) -> dict:
        posted_urls.append((url, payload))
        return {"ok": True, "status": 200}

    with (
        patch.object(sync_agy_ls, "_probe_bridge_status", return_value={"online": True, "ls_stale": False}),
        patch.object(sync_agy_ls, "_post_json_no_proxy", side_effect=_fake_post),
    ):
        # First call: files differ -> status == "synced", updates BOTH files and posts to /api/config & /api/state
        sync_res1 = sync_agy_ls.sync_antigravity_ls(
            ls_address="127.0.0.1:54444",
            csrf_token="super-secret-csrf-tok",
            quota_path=fake_quota_path,
            config_path=fake_cfg_path,
            bridge_base="http://127.0.0.1:8765",
            if_changed=True,
        )
        assert sync_res1["ok"] is True and sync_res1["status"] == "synced"
        assert sync_res1["quota_file_updated"] is True and sync_res1["config_file_updated"] is True
        assert sync_res1["config_pushed"] is True and sync_res1["state_pushed"] is True
        # Never leak CSRF token into output JSON!
        assert "super-secret-csrf-tok" not in json.dumps(sync_res1)
        assert [u for u, _ in posted_urls] == [
            "http://127.0.0.1:8765/api/config",
            "http://127.0.0.1:8765/api/state",
        ]
        reloaded_q = json.loads(fake_quota_path.read_text(encoding="utf-8"))
        reloaded_c = json.loads(fake_cfg_path.read_text(encoding="utf-8"))
        assert reloaded_q["agy_session"]["ls_address"] == "127.0.0.1:54444"
        assert reloaded_c["antigravity_ls_address"] == "127.0.0.1:54444"

        # Second call with identical credentials & ls_stale=False -> fast <20ms status == "unchanged", ZERO HTTP POSTs!
        posted_urls.clear()
        sync_res2 = sync_agy_ls.sync_antigravity_ls(
            ls_address="127.0.0.1:54444",
            csrf_token="super-secret-csrf-tok",
            quota_path=fake_quota_path,
            config_path=fake_cfg_path,
            bridge_base="http://127.0.0.1:8765",
            if_changed=True,
        )
        assert sync_res2["ok"] is True and sync_res2["status"] == "unchanged"
        assert posted_urls == []

        # Force flag overrides unchanged and triggers sync
        sync_res_force = sync_agy_ls.sync_antigravity_ls(
            ls_address="127.0.0.1:54444",
            csrf_token="super-secret-csrf-tok",
            quota_path=fake_quota_path,
            config_path=fake_cfg_path,
            bridge_base="http://127.0.0.1:8765",
            if_changed=True,
            force=True,
        )
        assert sync_res_force["status"] == "synced" and len(posted_urls) == 2

    # When bridge reports ls_stale=True even with same files -> must resync!
    posted_urls.clear()
    with (
        patch.object(sync_agy_ls, "_probe_bridge_status", return_value={"online": True, "ls_stale": True}),
        patch.object(sync_agy_ls, "_post_json_no_proxy", side_effect=_fake_post),
    ):
        sync_res_stale = sync_agy_ls.sync_antigravity_ls(
            ls_address="127.0.0.1:54444",
            csrf_token="super-secret-csrf-tok",
            quota_path=fake_quota_path,
            config_path=fake_cfg_path,
            bridge_base="http://127.0.0.1:8765",
            if_changed=True,
        )
        assert sync_res_stale["status"] == "synced" and len(posted_urls) == 2

    # When bridge is offline -> CLI main() still updates files cleanly and exits 0!
    with patch.object(sync_agy_ls, "_probe_bridge_status", return_value={"online": False, "ls_stale": False}):
        rc = sync_agy_ls.main(
            [
                "--if-changed",
                "--ls-address",
                "127.0.0.1:55555",
                "--csrf-token",
                "offline-tok",
                "--quota-path",
                str(fake_quota_path),
                "--config-path",
                str(fake_cfg_path),
            ]
        )
        assert rc == 0
        assert json.loads(fake_cfg_path.read_text(encoding="utf-8"))["antigravity_ls_address"] == "127.0.0.1:55555"


def test_antigravity_focus_guard_and_auto_enter_suppression() -> None:
    import win_input as wi

    # 1. Non-Antigravity foreground window skips ensure_antigravity_chat_input_focused completely
    sent_vks_other: list[int] = []

    def _capture_other(inputs):
        for inp in inputs:
            if inp.type == wi.INPUT_KEYBOARD:
                sent_vks_other.append(int(inp.union.ki.wVk))
        return len(inputs)

    with (
        patch.object(wi.user32, "GetForegroundWindow", return_value=12345),
        patch.object(wi.user32, "IsClipboardFormatAvailable", return_value=0),
        patch("win_input.get_window_process_basename", return_value="notepad.exe"),
        patch("win_input.ensure_antigravity_chat_input_focused") as m_guard_skip,
        patch("win_input.set_clipboard_unicode", return_value=True),
        patch("win_input._send_inputs", side_effect=_capture_other),
    ):
        r_other = wi.type_text_at_cursor("hello notepad", auto_enter=True, dry_run=False, restore_delay_s=0.0)
        assert r_other["ok"] is True
        assert r_other["auto_enter"] is True
        assert r_other["auto_enter_suppressed"] is False
        assert m_guard_skip.call_count == 0
        assert wi.VK_RETURN in sent_vks_other

    # 2. Antigravity foreground window: calls ensure_antigravity_chat_input_focused(force=False) BEFORE paste & Enter
    call_order: list[str] = []
    sent_vks_agy: list[int] = []

    def _fake_focus_ok(force: bool = False):
        call_order.append(f"guard:force={force}")
        return {"ok": True, "focused_composer": True, "method": "uia_focus_composer", "name": "Ask anything"}

    def _capture_agy(inputs):
        for inp in inputs:
            if inp.type == wi.INPUT_KEYBOARD:
                vk = int(inp.union.ki.wVk)
                sent_vks_agy.append(vk)
                if vk == wi.VK_V and not (inp.union.ki.dwFlags & wi.KEYEVENTF_KEYUP):
                    call_order.append("paste")
                elif vk == wi.VK_RETURN and not (inp.union.ki.dwFlags & wi.KEYEVENTF_KEYUP):
                    call_order.append("enter")
        return len(inputs)

    with (
        patch.object(wi.user32, "GetForegroundWindow", return_value=54321),
        patch.object(wi.user32, "IsClipboardFormatAvailable", return_value=0),
        patch("win_input.get_window_process_basename", return_value="Antigravity.exe"),
        patch("win_input.ensure_antigravity_chat_input_focused", side_effect=_fake_focus_ok),
        patch("win_input.set_clipboard_unicode", return_value=True),
        patch("win_input._send_inputs", side_effect=_capture_agy),
    ):
        r_agy = wi.type_text_at_cursor("帮我跑单测", auto_enter=True, dry_run=False, restore_delay_s=0.0)
        assert r_agy["ok"] is True
        assert r_agy["auto_enter"] is True
        assert r_agy["auto_enter_suppressed"] is False
        assert r_agy["focus_guard"]["focused_composer"] is True
        assert call_order == ["guard:force=False", "paste", "enter"]

    # 3. Antigravity foreground window when composer is NOT found (e.g. image lightbox open):
    #    SAFELY suppresses VK_RETURN (auto_enter_suppressed=True), never blindly presses Enter!
    sent_vks_suppressed: list[int] = []

    def _capture_suppressed(inputs):
        for inp in inputs:
            if inp.type == wi.INPUT_KEYBOARD:
                sent_vks_suppressed.append(int(inp.union.ki.wVk))
        return len(inputs)

    with (
        patch.object(wi.user32, "GetForegroundWindow", return_value=54321),
        patch.object(wi.user32, "IsClipboardFormatAvailable", return_value=0),
        patch("win_input.get_window_process_basename", return_value="Antigravity.exe"),
        patch(
            "win_input.ensure_antigravity_chat_input_focused",
            return_value={"ok": False, "reason": "composer_not_found"},
        ),
        patch("win_input.set_clipboard_unicode", return_value=True),
        patch("win_input._send_inputs", side_effect=_capture_suppressed),
    ):
        r_sup = wi.type_text_at_cursor("不要误点截图", auto_enter=True, dry_run=False, restore_delay_s=0.0)
        assert r_sup["ok"] is True
        assert r_sup["auto_enter"] is False
        assert r_sup["auto_enter_suppressed"] is True
        assert r_sup["focus_guard"]["reason"] == "composer_not_found"
        assert wi.VK_RETURN not in sent_vks_suppressed


def test_hook_does_not_invent_independent_approvals_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    hook_dir = str(Path(__file__).resolve().parent.parent / "agy-hooks")
    if hook_dir not in sys.path:
        sys.path.insert(0, hook_dir)
    import agy_wand_hook as hook_mod

    monkeypatch.delenv("VIBEWAND_HOOK_APPROVAL", raising=False)
    monkeypatch.delenv("VIBEWAND_APPROVE_ALL", raising=False)

    need, summary, cmd = hook_mod.evaluate_wand_approval_requirement(
        "run_command", {"CommandLine": "Remove-Item -Recurse -Force ./tmp"}
    )
    assert need is False
    assert summary == ""
    assert cmd == ""

    monkeypatch.setenv("VIBEWAND_HOOK_APPROVAL", "1")
    need2, summary2, _ = hook_mod.evaluate_wand_approval_requirement(
        "run_command", {"CommandLine": "Remove-Item -Recurse -Force ./tmp"}
    )
    assert need2 is True
    assert "Remove-Item" in summary2


def test_pc_approval_sync_mirrors_clicks_and_auto_dismisses(tmp_path: Path) -> None:
    svc, _app, sent_frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    async def _scenario() -> None:
        svc.hud_state["status"] = "running"

        await svc._sync_pc_approval_once(
            {
                "known": True,
                "exists": True,
                "fingerprint": "abc123def456",
                "allow_name": "Allow",
                "deny_name": "Reject",
                "summary": "Run pytest",
                "command": "pytest -q",
            }
        )
        assert "pc-abc123de" in svc.pending_approvals
        assert svc.pending_approvals["pc-abc123de"].source_kind == "pc_uia"
        assert svc.hud_state["status"] == "approval"
        assert any(
            f.get("type") == "approval_request" and f.get("id") == "pc-abc123de"
            for f in sent_frames
        )

        sent_frames.clear()
        await svc._sync_pc_approval_once({"known": True, "exists": False})
        assert "pc-abc123de" not in svc.pending_approvals
        assert svc.hud_state["status"] == "running"
        assert any(
            f.get("type") == "approval_clear" and f.get("id") == "pc-abc123de"
            for f in sent_frames
        )

        sent_frames.clear()
        await svc._sync_pc_approval_once(
            {
                "known": True,
                "exists": True,
                "fingerprint": "fedcba987654",
                "allow_name": "Run command",
                "deny_name": "Cancel",
                "summary": "Run cargo build",
                "command": "cargo build",
            }
        )
        assert "pc-fedcba98" in svc.pending_approvals
        with patch(
            "server.click_antigravity_pc_approval",
            return_value={"ok": True, "method": "uia_invoke", "decision": "allow"},
        ) as m_click:
            ok = await svc.resolve_approval("pc-fedcba98", "allow", source="wand_button")
        assert ok is True
        assert m_click.call_count == 1
        assert m_click.call_args.args[0] == "allow"
        assert "pc-fedcba98" not in svc.pending_approvals
        assert any(
            f.get("type") == "approval_clear" and f.get("id") == "pc-fedcba98"
            for f in sent_frames
        )

    asyncio.run(_scenario())


def test_macos_platform_branches() -> None:
    import bt_manager as bm
    import win_input as wi

    with patch.object(wi, "IS_WINDOWS", False), patch.object(wi, "IS_MACOS", True):
        desk = wi.get_desktop_info()
        assert desk["desktop"] == "macos-aqua"
        assert desk["interactive_desktop"] is True

        with (
            patch("win_input.get_clipboard_unicode", return_value="old clip"),
            patch("win_input.set_clipboard_unicode", return_value=True) as m_set_clip,
            patch("win_input._run_osascript", return_value=(True, "")) as m_osa,
        ):
            r = wi.type_text_at_cursor("hello mac", auto_enter=True, dry_run=False, restore_delay_s=0.0)
            assert r["ok"] is True
            assert r["method"] == "macos_pbcopy_cmd_v"
            assert m_set_clip.call_count == 2
            assert m_osa.call_count == 3
            osa_scripts = [c.args[0] for c in m_osa.call_args_list]
            assert any('keystroke "v"' in s for s in osa_scripts)
            assert any("key code 36" in s for s in osa_scripts)

        with patch("win_input._run_osascript", return_value=(True, "")) as m_hk:
            hk = wi.send_hotkey("hotkey:Ctrl+S", dry_run=False)
            assert hk["ok"] is True
            assert hk["method"] == "macos_osascript_hotkey"
            assert "command down" in m_hk.call_args.args[0]

    with patch.object(bm, "IS_WINDOWS", False), patch.object(bm, "IS_MACOS", True):
        res = bm.authenticate_bt_device("AA:BB:CC:DD:EE:FF")
        assert res["ok"] is False
        assert "macOS" in res["message"]


def test_mouse_dual_path_seq_dedup_and_udp_priority(tmp_path: Path) -> None:
    svc, _app, _frames = _make_service_with_fake_pen(tmp_path, dry_run=True)

    r1 = svc.handle_mouse_packet(
        {"t": "m", "seq": 42, "active": True, "dx": 8, "dy": -4, "click": "left", "dry_run_input": True},
        source="udp:192.168.137.50",
    )
    assert r1["ok"] is True and not r1.get("deduped")
    assert r1["dx"] == 8 and r1["dy"] == -4

    r2 = svc.handle_mouse_packet(
        {"t": "m", "seq": 42, "active": True, "dx": 8, "dy": -4, "click": "left", "dry_run_input": True},
        source="bt",
    )
    assert r2["ok"] is True and r2["deduped"] is True and r2["seq"] == 42
    assert r2["reason"] == "udp_priority"
    assert svc.mouse_packets_rx == 1
    assert svc.mouse_packets_deduped == 1

    # No BT-poisons-UDP double-drop: BT arriving early for seq=43 does not block subsequent UDP seq=43
    r_bt_early = svc.handle_mouse_packet(
        {"t": "m", "seq": 43, "active": True, "dx": 4, "dy": 0, "dry_run_input": True},
        source="bt",
    )
    assert r_bt_early["deduped"] is True and r_bt_early["reason"] == "udp_priority"
    r_udp_43 = svc.handle_mouse_packet(
        {"t": "m", "seq": 43, "active": True, "dx": 4, "dy": 0, "dry_run_input": True},
        source="udp:192.168.137.50",
    )
    assert not r_udp_43.get("deduped") and r_udp_43["dx"] > 0

    r_udp_50 = svc.handle_mouse_packet(
        {"t": "m", "seq": 50, "active": True, "dx": 5, "dy": 0, "dry_run_input": True},
        source="udp:192.168.137.50",
    )
    assert not r_udp_50.get("deduped")

    r_udp = svc.handle_mouse_packet(
        {"t": "m", "active": True, "dx": 5, "dy": 0, "dry_run_input": True},
        source="udp:192.168.137.50",
    )
    assert not r_udp.get("deduped")

    r_bt_drop = svc.handle_mouse_packet(
        {"t": "m", "active": True, "dx": 5, "dy": 0, "dry_run_input": True},
        source="bt",
    )
    assert r_bt_drop["deduped"] is True and r_bt_drop["reason"] == "udp_priority"

    svc._mouse_last_udp_ts = time.time() - 5.0
    for stale_seq in (48, 50):
        r_stale = svc.handle_mouse_packet(
            {"t": "m", "seq": stale_seq, "active": True, "dx": -12, "dy": 9, "dry_run_input": True},
            source="bt",
        )
        assert r_stale["deduped"] is True and r_stale["reason"] == "stale_seq"

    r_bt_takeover = svc.handle_mouse_packet(
        {"t": "m", "seq": 51, "active": True, "dx": 6, "dy": 0, "dry_run_input": True},
        source="bt",
    )
    assert not r_bt_takeover.get("deduped") and r_bt_takeover["dx"] > 0

    svc.mouse_last_ts = time.time() - 3.0
    r_restart = svc.handle_mouse_packet(
        {"t": "m", "seq": 1, "active": True, "dx": 3, "dy": 2, "dry_run_input": True},
        source="udp:192.168.137.50",
    )
    assert not r_restart.get("deduped") and svc._mouse_max_seq == 1


def test_pen_mouse_smoother_zero_stop_damping() -> None:
    from win_input import PenMouseSmoother

    sm = PenMouseSmoother()
    assert sm.min_cutoff == 30.0
    assert sm.beta == 0.22

    t = 10.0
    sm.process(6.4, 3.3, active=True, now=t)
    zdx, zdy = sm.process(0.0, 0.0, active=True, now=t + 1.0 / 120.0)
    assert (zdx, zdy) == (0, 0)
    assert sm._rem_x == 0.0 and sm._rem_y == 0.0
    assert sm._filt_x == 0.0 and sm._filt_y == 0.0


def test_linear_mouse_move_bypasses_epp_and_smoother_caps_spikes() -> None:
    import ctypes
    import win_input as wi

    # 1. PenMouseSmoother drops single-frame 40px glitch from standstill (>34px) & slew-caps spikes during glide
    sm = wi.PenMouseSmoother()
    assert sm.max_step == 20.0
    assert sm.glitch_drop_threshold == 34.0
    assert sm.reset_gap_s == 0.12

    t = 20.0
    assert sm.process(40.0, 0.0, active=True, now=t) == (0, 0)

    sm.process(4.0, 0.0, active=True, now=t + 0.01)
    sdx, sdy = sm.process(25.0, 0.0, active=True, now=t + 0.02)
    assert 0 < sdx <= int(sm.max_step) and sdy == 0

    # 2. Win32 _make_linear_mouse_move_input maps delta linearly onto virtual desktop (bypasses EPP & 20/20 speed)
    if wi.IS_WINDOWS:
        def _fake_cursor(cx: int, cy: int):
            def _fn(pt_ptr) -> int:
                pt = ctypes.cast(pt_ptr, ctypes.POINTER(wi.POINT)).contents
                pt.x = cx
                pt.y = cy
                return 1
            return _fn

        metrics_single = {
            wi.SM_XVIRTUALSCREEN: 0,
            wi.SM_YVIRTUALSCREEN: 0,
            wi.SM_CXVIRTUALSCREEN: 3840,
            wi.SM_CYVIRTUALSCREEN: 2160,
        }
        with (
            patch.object(wi.user32, "GetCursorPos", side_effect=_fake_cursor(1920, 1080)),
            patch.object(wi.user32, "GetSystemMetrics", side_effect=lambda k: metrics_single[k]),
        ):
            inp = wi._make_linear_mouse_move_input(10, -5)
            expected_flags = wi.MOUSEEVENTF_MOVE | wi.MOUSEEVENTF_ABSOLUTE | wi.MOUSEEVENTF_VIRTUALDESK
            assert inp.union.mi.dwFlags == expected_flags
            assert (inp.union.mi.dx * 3840) // 65536 == 1930
            assert (inp.union.mi.dy * 2160) // 65536 == 1075

        metrics_multi = {
            wi.SM_XVIRTUALSCREEN: -1920,
            wi.SM_YVIRTUALSCREEN: 0,
            wi.SM_CXVIRTUALSCREEN: 5760,
            wi.SM_CYVIRTUALSCREEN: 2160,
        }
        with (
            patch.object(wi.user32, "GetCursorPos", side_effect=_fake_cursor(-100, 500)),
            patch.object(wi.user32, "GetSystemMetrics", side_effect=lambda k: metrics_multi[k]),
        ):
            inp_m = wi._make_linear_mouse_move_input(-15, 20)
            assert 0 <= inp_m.union.mi.dx <= 65535
            assert 0 <= inp_m.union.mi.dy <= 65535
            assert (-1920 + (inp_m.union.mi.dx * 5760) // 65536) == -115
            assert ((inp_m.union.mi.dy * 2160) // 65536) == 520








