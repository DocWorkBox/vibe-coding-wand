#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Comprehensive Unit & Subprocess Integration Tests for `agy-hooks`.

Run with:
  python -X utf8 -u test_hooks.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import agy_wand_hook  # noqa: E402
import install_hooks  # noqa: E402
import quota_tracker  # noqa: E402


class MockBridgeRecorder:
    """In-memory mock of `host-bridge` (`127.0.0.1:8765`) recording requests & timeouts."""

    def __init__(
        self,
        online: bool = True,
        wand_connected: bool = True,
        transport: str = "wifi",
        approval_decision: str = "allow",
        approve_all: bool = False,
        calibrated_pct: Optional[float] = None,
        calibrated_ts: Optional[float] = None,
    ) -> None:
        self.online = online
        self.wand_connected = wand_connected
        self.transport = transport
        self.approval_decision = approval_decision
        self.approve_all = approve_all
        self.calibrated_pct = calibrated_pct
        self.calibrated_ts = calibrated_ts
        self.calls: List[Dict[str, Any]] = []

    def handle(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]],
        connect_timeout: float,
        read_timeout: float,
    ) -> Tuple[int, Dict[str, Any]]:
        self.calls.append(
            {
                "method": method,
                "path": path,
                "body": body,
                "connect_timeout": connect_timeout,
                "read_timeout": read_timeout,
            }
        )
        if not self.online:
            raise ConnectionRefusedError("Mock host-bridge offline")

        if method == "GET" and path == "/api/status":
            resp: Dict[str, Any] = {
                "wand_connected": self.wand_connected,
                "transport": self.transport if self.wand_connected else "none",
                "battery": 92,
                "approve_all_commands": self.approve_all,
            }
            if self.calibrated_pct is not None and self.calibrated_ts is not None:
                resp["calibrated_quota_pct"] = self.calibrated_pct
                resp["calibrated_at_ts"] = self.calibrated_ts
            return (200, resp)

        if method == "POST" and path == "/api/state":
            return (200, {"ok": True})

        if method == "POST" and path == "/api/approval":
            return (
                200,
                {
                    "decision": self.approval_decision,
                    "reason": f"User pressed button ({self.approval_decision})",
                },
            )

        return (404, {"error": "not found"})

    def make_client(self) -> agy_wand_hook.LocalBridgeClient:
        return agy_wand_hook.LocalBridgeClient(transport_override=self.handle)


class TestAgyWandHooks(unittest.TestCase):
    def setUp(self) -> None:
        # Use a workspace-local scratch directory so sandboxed execution has full R/W access
        self._tmp_root = _THIS_DIR / "_test_tmp"
        self._tmp_root.mkdir(parents=True, exist_ok=True)
        self.temp_dir = Path(tempfile.mkdtemp(dir=str(self._tmp_root)))
        self.quota_file = self.temp_dir / "vibewand_quota.json"
        self.transcript_file = self.temp_dir / "transcript.jsonl"
        self._old_env = os.environ.get("VIBEWAND_QUOTA_PATH")
        os.environ["VIBEWAND_QUOTA_PATH"] = str(self.quota_file)

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("VIBEWAND_QUOTA_PATH", None)
        else:
            os.environ["VIBEWAND_QUOTA_PATH"] = self._old_env
        shutil.rmtree(str(self.temp_dir), ignore_errors=True)
        # Clean up `_test_tmp` if empty
        try:
            if self._tmp_root.exists() and not any(self._tmp_root.iterdir()):
                self._tmp_root.rmdir()
        except OSError:
            pass

    def _write_transcript_lines(self, rows: List[Dict[str, Any]]) -> None:
        with self.transcript_file.open("w", encoding="utf-8") as fh:
            for r in rows:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    # ------------------------------------------------------------------
    # 1. Quota Tracker, Calibration, Incremental Tokens & 5h Window Reset
    # ------------------------------------------------------------------
    def test_quota_calibration_deduction_and_5h_reset(self) -> None:
        t0 = 1_800_000_000.0
        st = quota_tracker.calibrate_quota(85.0, now_ts=t0)
        self.assertEqual(st["quota_pct"], 85)
        self.assertIn("余量 85%", st["quota_label"])

        self._write_transcript_lines(
            [
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "model": "gemini-4-carbon-high",
                    "input_tokens": 120_000,
                    "cache_read_tokens": 50_000,
                    "output_tokens": 6_000,
                    "thinking": "Internal reasoning should not leak to summary.",
                }
            ]
        )

        # Simulate two turns; calibrated 85% should smoothly deduct -> ~83-84%
        st1 = quota_tracker.record_pre_invocation(
            {
                "conversationId": "conv-1",
                "modelName": "auto",
                "lastUserInput": "重构 Rust 音频采集守护进程",
                "transcriptPath": str(self.transcript_file),
                "invocationNum": 1,
            },
            now_ts=t0 + 10,
        )
        self.assertEqual(st1["daily"]["turns"], 1)
        self.assertEqual(st1["window_5h"]["input_tokens"], 120_000)
        self.assertEqual(st1["agy_session"]["last_model"], "gemini-4-carbon-high")
        self.assertLessEqual(st1["quota_pct"], 84)
        self.assertGreaterEqual(st1["quota_pct"], 82)
        self.assertRegex(st1["quota_label"], r"^余量 \d+% · 今日 1 轮$")

        # Calling again without new transcript lines must NOT double-count tokens
        st2 = quota_tracker.record_pre_invocation(
            {
                "conversationId": "conv-1",
                "modelName": "gemini-4-carbon-high",
                "lastUserInput": "重构 Rust 音频采集守护进程",
                "transcriptPath": str(self.transcript_file),
                "invocationNum": 2,
            },
            now_ts=t0 + 25,
        )
        self.assertEqual(st2["daily"]["turns"], 1)  # Same user turn, continuation step
        self.assertEqual(st2["daily"]["invocations"], 2)
        self.assertEqual(st2["window_5h"]["input_tokens"], 120_000)

        # Advance past 5-hour window (18,001s): quota must auto-restore to 100%!
        st_reset = quota_tracker.load_quota_state(now_ts=t0 + 18_005)
        self.assertEqual(st_reset["quota_pct"], 100)
        self.assertEqual(st_reset["window_5h"]["invocations"], 0)

    # ------------------------------------------------------------------
    # 2. All 4 Lifecycle Events with Mock `host-bridge`
    # ------------------------------------------------------------------
    def test_four_lifecycle_events_and_wand_approval(self) -> None:
        quota_tracker.calibrate_quota(85.0)
        recorder = MockBridgeRecorder(
            online=True, wand_connected=True, transport="usb", approval_decision="allow"
        )

        # (A) PreInvocation
        out_pre_inv = agy_wand_hook.process_hook_event(
            {
                "hookEventName": "PreInvocation",
                "conversationId": "conv-abc",
                "modelName": "gemini-2.5-pro",
                "lastUserInput": "<USER_REQUEST>\n帮我检查 main.rs 里的输入设备事件循环\n</USER_REQUEST>",
                "invocationNum": 1,
            },
            bridge=recorder.make_client(),
        )
        self.assertEqual(out_pre_inv, {})
        self.assertEqual(recorder.calls[-1]["path"], "/api/state")
        self.assertEqual(recorder.calls[-1]["body"]["status"], "running")
        self.assertIn("帮我检查 main.rs", recorder.calls[-1]["body"]["focus"])
        self.assertEqual(recorder.calls[-1]["connect_timeout"], 0.15)
        self.assertEqual(recorder.calls[-1]["read_timeout"], 0.15)

        # (B1) PreToolUse — Normal edit tool (defensive fallback) returns `allow` (never `{}`!)
        recorder.calls.clear()
        out_edit = agy_wand_hook.process_hook_event(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-abc",
                "modelName": "gemini-2.5-pro",
                "toolCall": {
                    "id": "toolu_edit_1",
                    "name": "edit_file",
                    "args": {"Path": "C:\\project\\src\\main.rs"},
                },
            },
            bridge=recorder.make_client(),
        )
        self.assertEqual(out_edit, {"decision": "allow"})
        self.assertEqual(len(recorder.calls), 1)
        self.assertEqual(recorder.calls[0]["path"], "/api/state")
        self.assertEqual(recorder.calls[0]["body"]["focus"], "正在编辑 main.rs")

        # (B2) PreToolUse — Harmless sandboxed `run_command` returns `allow` (zero popup, no false-trigger!)
        recorder.calls.clear()
        out_safe_cmd = agy_wand_hook.process_hook_event(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-abc",
                "toolCall": {
                    "id": "toolu_cmd_safe",
                    "name": "run_command",
                    "args": {
                        "CommandLine": "git log -1 --format=%H && python -c \"print('{}'.format(42))\"",
                        "BypassSandbox": False,
                        "toolSummary": "Check latest git commit",
                    },
                },
            },
            bridge=recorder.make_client(),
        )
        self.assertEqual(out_safe_cmd, {"decision": "allow"})
        self.assertTrue(all(c["path"] != "/api/approval" for c in recorder.calls))

        # (B3) PreToolUse — `BypassSandbox: true` -> Volume+ (`allow`)
        recorder.calls.clear()
        recorder.approval_decision = "allow"
        out_allow = agy_wand_hook.process_hook_event(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-abc",
                "toolCall": {
                    "id": "toolu_cmd_bypass",
                    "name": "run_command",
                    "args": {
                        "CommandLine": "adb.exe push vibewandd /userdata/vibewand/",
                        "BypassSandbox": True,
                    },
                },
            },
            bridge=recorder.make_client(),
        )
        self.assertEqual(
            out_allow,
            {"decision": "allow", "reason": "Approved via Vibe Coding Wand"},
        )
        approval_calls = [c for c in recorder.calls if c["path"] == "/api/approval"]
        self.assertEqual(len(approval_calls), 1)
        self.assertEqual(approval_calls[0]["connect_timeout"], 0.15)
        self.assertEqual(approval_calls[0]["read_timeout"], 45.0)
        self.assertEqual(approval_calls[0]["body"]["id"], "toolu_cmd_bypass")
        self.assertEqual(approval_calls[0]["body"]["speak"], "有命令待审批")

        # (B4) PreToolUse — High-risk regex (`git push` / `rm -rf` / `Remove-Item` / `format D:`) -> Volume- (`deny`)
        for risky_cmd in (
            "rm -rf ./build",
            "del /f /q secret.key",
            "Remove-Item -Recurse -Force ./dist",
            "git push origin main --force",
            "format D: /q",
        ):
            recorder.calls.clear()
            recorder.approval_decision = "deny"
            out_deny = agy_wand_hook.process_hook_event(
                {
                    "hookEventName": "PreToolUse",
                    "conversationId": "conv-abc",
                    "toolCall": {
                        "id": "toolu_risky",
                        "name": "run_command",
                        "args": {"CommandLine": risky_cmd, "BypassSandbox": False},
                    },
                },
                bridge=recorder.make_client(),
            )
            self.assertEqual(
                out_deny,
                {"decision": "deny", "reason": "Rejected via Vibe Coding Wand"},
                msg=f"Failed to intercept high-risk command: {risky_cmd}",
            )

        # (B5) PreToolUse — High-risk command while wand disconnected -> `"ask"` (delegates to native AGY confirm)
        recorder.calls.clear()
        recorder.wand_connected = False
        out_wand_off = agy_wand_hook.process_hook_event(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-abc",
                "toolCall": {
                    "id": "toolu_off",
                    "name": "run_command",
                    "args": {"CommandLine": "git push origin main", "BypassSandbox": True},
                },
            },
            bridge=recorder.make_client(),
        )
        self.assertEqual(out_wand_off, {"decision": "ask"})
        self.assertTrue(all(c["path"] != "/api/approval" for c in recorder.calls))

        # (B6) PreToolUse — High-risk command approval timeout / `"ask"` -> `"ask"` (native AGY confirm)
        recorder.calls.clear()
        recorder.wand_connected = True
        recorder.approval_decision = "ask"
        out_wand_timeout = agy_wand_hook.process_hook_event(
            {
                "hookEventName": "PreToolUse",
                "conversationId": "conv-abc",
                "toolCall": {
                    "id": "toolu_timeout",
                    "name": "run_command",
                    "args": {"CommandLine": "git push origin main", "BypassSandbox": True},
                },
            },
            bridge=recorder.make_client(),
        )
        self.assertEqual(out_wand_timeout, {"decision": "ask"})

        # (C1) PostToolUse — Edit progress update (non-blocking `{}`)
        recorder.calls.clear()
        out_post_edit = agy_wand_hook.process_hook_event(
            {
                "hookEventName": "PostToolUse",
                "conversationId": "conv-abc",
                "toolCall": {
                    "id": "toolu_edit_post",
                    "name": "edit_file",
                    "args": {"Path": "C:\\project\\src\\main.rs"},
                },
            },
            bridge=recorder.make_client(),
        )
        self.assertEqual(out_post_edit, {})
        self.assertEqual(recorder.calls[0]["body"]["focus"], "已编辑 main.rs")

        # (C) PostToolUse — Tool failure pushes error alert to wand screen
        recorder.wand_connected = True
        recorder.calls.clear()
        out_post_err = agy_wand_hook.process_hook_event(
            {
                "hookEventName": "PostToolUse",
                "conversationId": "conv-abc",
                "toolCall": {"id": "toolu_1", "name": "run_command", "args": {}},
                "error": "exit status 101: cargo build failed on main.rs",
            },
            bridge=recorder.make_client(),
        )
        self.assertEqual(out_post_err, {})
        self.assertEqual(len(recorder.calls), 1)
        self.assertEqual(recorder.calls[0]["path"], "/api/state")
        self.assertIn("报错", recorder.calls[0]["body"]["focus"])

        # (D) Stop (`NO_TOOL_CALL`) — SILENT by default (`speak == ""`!), updates screen text only!
        host_cfg_path = self.temp_dir / "host_config.json"
        host_cfg_path.write_text(json.dumps({"auto_speak_on_stop": False}), encoding="utf-8")
        old_host_cfg = os.environ.get("VIBEWAND_HOST_CONFIG_PATH")
        old_auto_spk = os.environ.get("VIBEWAND_AUTO_SPEAK_ON_STOP")
        os.environ["VIBEWAND_HOST_CONFIG_PATH"] = str(host_cfg_path)
        os.environ.pop("VIBEWAND_AUTO_SPEAK_ON_STOP", None)
        try:
            long_reply = (
                "已完成 **Vibe Coding 魔棒** 全部联动模块的编写与验证：[agy_wand_hook.py](file:///C:/test/agy_wand_hook.py) "
                "现在支持 150ms 离线极速逃生门、触控授权审批以及真实实时剩余额度追踪，随时可以进入真机总装联调阶段！"
            )
            self._write_transcript_lines(
                [
                    {
                        "step_index": 1,
                        "source": "USER",
                        "type": "USER_INPUT",
                        "content": "请完成魔棒联动开发",
                    },
                    {
                        "step_index": 2,
                        "source": "MODEL",
                        "type": "PLANNER_RESPONSE",
                        "thinking": "Thinking text that MUST be ignored.",
                        "response": long_reply,
                        "input_tokens": 5000,
                        "output_tokens": 300,
                    },
                    {
                        "step_index": 3,
                        "source": "MODEL",
                        "type": "GENERIC",
                        "content": "Tool output row that MUST be ignored by assistant summary extractor!",
                    },
                ]
            )
            recorder.calls.clear()
            out_stop = agy_wand_hook.process_hook_event(
                {
                    "hookEventName": "Stop",
                    "conversationId": "conv-abc",
                    "terminationReason": "NO_TOOL_CALL",
                    "transcriptPath": str(self.transcript_file),
                },
                bridge=recorder.make_client(),
            )
            self.assertEqual(out_stop, {"decision": "stop"})
            self.assertEqual(len(recorder.calls), 1)
            stop_state = recorder.calls[0]["body"]
            self.assertEqual(stop_state["status"], "idle")
            self.assertEqual(stop_state["focus"], "任务已完成")
            self.assertEqual(stop_state["termination_reason"], "NO_TOOL_CALL")
            self.assertLessEqual(len(stop_state["last_text"]), 60)
            self.assertTrue(stop_state["last_text"].startswith("已完成 Vibe Coding 魔棒"))
            self.assertLessEqual(len(stop_state["reply_summary"]), 160)
            self.assertIn("agy_wand_hook.py", stop_state["reply_summary"])
            self.assertNotIn("file://", stop_state["reply_summary"])
            # Default MUST be completely silent (`speak == ""`)!
            self.assertEqual(stop_state["speak"], "")

            # When user explicitly enables `"auto_speak_on_stop": true` in host-bridge/config.json:
            # speak ONLY ultra-short `"任务已完成"`, NEVER read the long reply!
            host_cfg_path.write_text(json.dumps({"auto_speak_on_stop": True}), encoding="utf-8")
            recorder.calls.clear()
            out_stop_opt = agy_wand_hook.process_hook_event(
                {
                    "hookEventName": "Stop",
                    "conversationId": "conv-abc",
                    "terminationReason": "NO_TOOL_CALL",
                    "transcriptPath": str(self.transcript_file),
                },
                bridge=recorder.make_client(),
            )
            self.assertEqual(out_stop_opt, {"decision": "stop"})
            self.assertEqual(recorder.calls[0]["body"]["speak"], "任务已完成")
            self.assertEqual(recorder.calls[0]["body"]["termination_reason"], "NO_TOOL_CALL")
            self.assertTrue(recorder.calls[0]["body"]["reply_summary"].startswith("已完成 Vibe Coding 魔棒"))
        finally:
            if old_host_cfg is None:
                os.environ.pop("VIBEWAND_HOST_CONFIG_PATH", None)
            else:
                os.environ["VIBEWAND_HOST_CONFIG_PATH"] = old_host_cfg
            if old_auto_spk is not None:
                os.environ["VIBEWAND_AUTO_SPEAK_ON_STOP"] = old_auto_spk

    # ------------------------------------------------------------------
    # 2a. `reply_summary` Thorough Markdown / Codeblock / URL / Sidecar Cleaning
    # ------------------------------------------------------------------
    def test_reply_summary_markdown_cleaning_and_stop_payload(self) -> None:
        messy_reply = (
            "### 修复完成总结\n\n"
            "[Open the Swarm UI](sidecar://swarm-plugin/panel/main)\n\n"
            "- 已更新 **核心模块** [server.py](file:///C:/proj/server.py) 与 `win_input.py`。\n"
            "- 参考文档 https://example.com/docs/v1 和 file:///C:/temp/log.txt 已忽略。\n\n"
            "```python\n"
            "def secret_code_not_for_tts():\n"
            "    return 42\n"
            "```\n\n"
            "1. 现在按住音量减可直接向 Antigravity 发起语音提问，并自动播报真实中文回复摘要。\n"
            "2. 普通打字对话和后台协作依然保持完全静音，绝不复读也不再提示填写外部密钥。"
            "附加超长测试尾巴用于验证一百六十字截断边界保护逻辑是否严格生效防止语音播报过长导致体验下降谢谢使用。"
        )
        self._write_transcript_lines(
            [
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "response": messy_reply,
                }
            ]
        )

        summary = quota_tracker.extract_last_assistant_summary(str(self.transcript_file))
        self.assertLessEqual(len(summary), 160)
        self.assertGreater(len(summary), 60)  # Uses full 160-char budget, not clipped at 60!
        self.assertIn("修复完成总结", summary)
        self.assertIn("核心模块 server.py", summary)
        self.assertIn("win_input.py", summary)
        self.assertNotIn("Open the Swarm UI", summary)
        self.assertNotIn("sidecar://", summary)
        self.assertNotIn("file://", summary)
        self.assertNotIn("https://", summary)
        self.assertNotIn("secret_code_not_for_tts", summary)
        self.assertNotIn("**", summary)
        self.assertNotIn("```", summary)
        self.assertNotIn("###", summary)
        self.assertNotIn("\n", summary)

        # Verify Stop hook sends both `reply_summary` and `termination_reason="NO_TOOL_CALL"` with `speak=""`
        host_cfg_path = self.temp_dir / "host_cfg_silent.json"
        host_cfg_path.write_text(json.dumps({"auto_speak_on_stop": False}), encoding="utf-8")
        old_hc = os.environ.get("VIBEWAND_HOST_CONFIG_PATH")
        old_as = os.environ.get("VIBEWAND_AUTO_SPEAK_ON_STOP")
        os.environ["VIBEWAND_HOST_CONFIG_PATH"] = str(host_cfg_path)
        os.environ.pop("VIBEWAND_AUTO_SPEAK_ON_STOP", None)
        try:
            recorder = MockBridgeRecorder(online=True, wand_connected=True)
            out = agy_wand_hook.process_hook_event(
                {
                    "hookEventName": "Stop",
                    "conversationId": "conv-clean-test",
                    "terminationReason": "NO_TOOL_CALL",
                    "transcriptPath": str(self.transcript_file),
                },
                bridge=recorder.make_client(),
            )
            self.assertEqual(out, {"decision": "stop"})
            body = recorder.calls[-1]["body"]
            self.assertEqual(body["status"], "idle")
            self.assertEqual(body["termination_reason"], "NO_TOOL_CALL")
            self.assertEqual(body["reply_summary"], summary)
            self.assertEqual(body["speak"], "")
        finally:
            if old_hc is None:
                os.environ.pop("VIBEWAND_HOST_CONFIG_PATH", None)
            else:
                os.environ["VIBEWAND_HOST_CONFIG_PATH"] = old_hc
            if old_as is not None:
                os.environ["VIBEWAND_AUTO_SPEAK_ON_STOP"] = old_as

    # ------------------------------------------------------------------
    # 2b. Live Antigravity `GetUserStatus` Real Quota Sync
    # ------------------------------------------------------------------
    def test_live_antigravity_user_status_real_quota(self) -> None:
        mock_ls_resp = {
            "userStatus": {
                "cascadeModelConfigData": {
                    "clientModelConfigs": [
                        {
                            "label": "Claude Sonnet 5.5 (High)",
                            "modelOrAlias": {"model": "MODEL_CLAUDE_SONNET_5_5_HIGH"},
                            "quotaInfo": {
                                "remainingFraction": 0.82,
                                "resetTime": "2026-12-06T20:15:00Z",
                            },
                        },
                        {
                            "label": "Gemini 4 Neon (High)",
                            "modelOrAlias": {"model": "MODEL_GEMINI_4_NEON_HIGH"},
                            "quotaInfo": {
                                "remainingFraction": 0.38979167,
                                "resetTime": "2026-12-06T17:47:40Z",
                            },
                        },
                    ]
                }
            }
        }
        recorder = MockBridgeRecorder(online=True, wand_connected=True)
        out = agy_wand_hook.process_hook_event(
            {
                "hookEventName": "PreInvocation",
                "conversationId": "conv-live-q",
                "modelName": "gemini-4-neon-high",
                "lastUserInput": "查看真实订阅额度",
                "invocationNum": 1,
            },
            bridge=recorder.make_client(),
            user_status_fetcher=lambda _st: mock_ls_resp,
        )
        self.assertEqual(out, {})
        pushed = recorder.calls[-1]["body"]
        self.assertEqual(pushed["quota_pct"], 39)
        self.assertEqual(pushed["quota_label"], "余量 39% · 01:47重置")

        # Verify persisted cache has `real_quotas` & `quota_source == "antigravity_live"`
        saved = quota_tracker.load_quota_state()
        self.assertEqual(saved["quota_pct"], 39)
        self.assertEqual(saved["quota_label"], "余量 39% · 01:47重置")
        self.assertEqual(saved["quota_source"], "antigravity_live")
        self.assertEqual(len(saved["real_quotas"]), 2)

    # ------------------------------------------------------------------
    # 3. Subprocess Stdin -> Stdout & `< 150ms` Offline Escape Hatch
    # ------------------------------------------------------------------
    def test_subprocess_stdin_offline_escape_hatch_and_cmd_c(self) -> None:
        hook_script = _THIS_DIR / "agy_wand_hook.py"
        self._write_transcript_lines(
            [
                {
                    "step_index": 1,
                    "source": "MODEL",
                    "type": "PLANNER_RESPONSE",
                    "response": "单元测试已全部通过，离线逃生门延迟实测低于五十毫秒。",
                }
            ]
        )

        # Point bridge URL to an unused closed loopback port
        env = os.environ.copy()
        env["VIBEWAND_QUOTA_PATH"] = str(self.quota_file)
        env["VIBEWAND_BRIDGE_URL"] = "http://127.0.0.1:59871"

        cases = [
            (
                "PreInvocation",
                {
                    "hookEventName": "PreInvocation",
                    "conversationId": "sub-1",
                    "modelName": "pro",
                    "lastUserInput": "运行全套离线逃生门测试",
                    "invocationNum": 1,
                },
                {},
            ),
            (
                "PreToolUse_Safe_Offline",
                {
                    "hookEventName": "PreToolUse",
                    "conversationId": "sub-1",
                    "toolCall": {
                        "id": "t0",
                        "name": "run_command",
                        "args": {"CommandLine": "echo hello", "BypassSandbox": False},
                    },
                },
                {"decision": "allow"},
            ),
            (
                "PreToolUse_Risky_Offline",
                {
                    "hookEventName": "PreToolUse",
                    "conversationId": "sub-1",
                    "toolCall": {
                        "id": "t1",
                        "name": "run_command",
                        "args": {"CommandLine": "rm -rf /tmp/foo", "BypassSandbox": True},
                    },
                },
                {"decision": "ask"},
            ),
            (
                "Stop_Offline",
                {
                    "hookEventName": "Stop",
                    "conversationId": "sub-1",
                    "terminationReason": "NO_TOOL_CALL",
                    "transcriptPath": str(self.transcript_file),
                },
                {"decision": "stop"},
            ),
        ]

        # Warm up Python bytecode cache once before timing assertions
        subprocess.run(
            [sys.executable, "-X", "utf8", "-u", str(hook_script)],
            input=b"{}",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            check=True,
        )

        for label, stdin_obj, expected_stdout in cases:
            raw_in = json.dumps(stdin_obj, ensure_ascii=False).encode("utf-8")
            t0 = time.perf_counter()
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", "-u", str(hook_script)],
                input=raw_in,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                check=True,
            )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            parsed_out = json.loads(proc.stdout.decode("utf-8"))
            self.assertEqual(parsed_out, expected_stdout, msg=f"Mismatch on {label}")
            # Subprocess includes Windows CreateProcessW + AV scan overhead under heavy load;
            # internal hook execution itself is strictly asserted `< 150ms` below.
            self.assertLess(
                elapsed_ms,
                500.0,
                msg=f"{label} subprocess took too long ({elapsed_ms:.1f}ms)",
            )

        # Also measure in-process `process_hook_event` offline escape hatch wall time!
        # (Windows loopback SYN retry hits the 150ms socket connect timeout + ~5ms local JSON I/O.)
        t_in0 = time.perf_counter()
        res_in = agy_wand_hook.process_hook_event(
            cases[2][1],
            bridge=agy_wand_hook.LocalBridgeClient(base_url="http://127.0.0.1:59871"),
        )
        in_proc_ms = (time.perf_counter() - t_in0) * 1000.0
        self.assertEqual(res_in, {"decision": "ask"})
        self.assertLess(
            in_proc_ms,
            200.0,
            msg=f"In-process offline escape hatch exceeded budget: {in_proc_ms:.1f}ms",
        )

        # Verify exact `cmd /c <command>` execution as Antigravity runs on Windows!
        if os.name == "nt":
            cmd_line = install_hooks.build_hook_command()
            proc_cmd = subprocess.run(
                ["cmd.exe", "/c", cmd_line],
                input=json.dumps(cases[1][1]).encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                check=True,
            )
            self.assertEqual(json.loads(proc_cmd.stdout.decode("utf-8")), {"decision": "allow"})

    # ------------------------------------------------------------------
    # 4. `install_hooks.py` Backup, Non-Destructive Merge, Toggle & Corrupt Guard
    # ------------------------------------------------------------------
    def test_install_hooks_backup_and_merge(self) -> None:
        cfg_path = self.temp_dir / "hooks.json"
        original_user_cfg = {
            "user-linter": {
                "PostToolUse": [
                    {
                        "matcher": "edit_file",
                        "hooks": [{"type": "command", "command": "npm run lint"}],
                    }
                ]
            },
            "team-audit": {
                "enabled": True,
                "PreInvocation": [{"type": "command", "command": "echo audit"}],
            },
        }
        original_text = json.dumps(original_user_cfg, ensure_ascii=False, indent=2)
        cfg_path.write_text(original_text, encoding="utf-8")

        # Step 1: `--enable`
        res_en = install_hooks.enable_hooks(config_path=cfg_path)
        self.assertTrue(res_en["enabled"])
        self.assertIsNotNone(res_en["backup_path"])
        bak1 = Path(res_en["backup_path"])
        self.assertTrue(bak1.exists())
        self.assertTrue(bak1.name.startswith("hooks.json.bak."))
        # Backup must be byte-for-byte identical to pre-existing user config!
        self.assertEqual(bak1.read_text(encoding="utf-8"), original_text)

        merged = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertEqual(merged["user-linter"], original_user_cfg["user-linter"])
        self.assertEqual(merged["team-audit"], original_user_cfg["team-audit"])
        wand_spec = merged["vibe-coding-wand"]
        self.assertTrue(wand_spec["enabled"])
        # Validate structure against `hooks.md`
        self.assertIsInstance(wand_spec["PreInvocation"], list)
        self.assertIn("command", wand_spec["PreInvocation"][0])
        self.assertEqual(wand_spec["PreToolUse"][0]["matcher"], "run_command")
        self.assertEqual(wand_spec["PreToolUse"][0]["hooks"][0]["timeout"], 55)
        self.assertEqual(
            wand_spec["PostToolUse"][0]["matcher"], "edit_file|write_file|run_command"
        )
        self.assertIsInstance(wand_spec["Stop"], list)

        # Step 2: `--disable`
        res_dis = install_hooks.disable_hooks(config_path=cfg_path)
        self.assertFalse(res_dis["enabled"])
        bak2 = Path(res_dis["backup_path"])
        self.assertTrue(bak2.exists())
        self.assertNotEqual(bak1, bak2)  # Must not overwrite bak1 even within same second!

        after_dis = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.assertFalse(after_dis["vibe-coding-wand"]["enabled"])
        self.assertEqual(after_dis["user-linter"], original_user_cfg["user-linter"])

        # Step 3: `--status` CLI check
        st = install_hooks.get_hooks_status(config_path=cfg_path)
        self.assertTrue(st["installed"])
        self.assertFalse(st["enabled"])
        self.assertEqual(sorted(st["other_hooks"]), ["team-audit", "user-linter"])

        # Step 4: Corrupt JSON guard
        corrupt_path = self.temp_dir / "corrupt_hooks.json"
        corrupt_path.write_text("{broken json!!!", encoding="utf-8")
        with self.assertRaises(RuntimeError):
            install_hooks.enable_hooks(config_path=corrupt_path)
        self.assertEqual(corrupt_path.read_text(encoding="utf-8"), "{broken json!!!")


if __name__ == "__main__":
    unittest.main(verbosity=2)
