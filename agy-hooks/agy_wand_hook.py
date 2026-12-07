#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Vibe Coding Wand — Unified Antigravity Lifecycle Hook Processor (`agy_wand_hook.py`).

Handles `PreInvocation`, `PreToolUse`, `PostToolUse`, and `Stop` events from
Antigravity (`hooks.json`), bridging real-time state, subscription quota, TTS
completion summaries, and physical Volume+/Volume- command approval to
`host-bridge` (`http://127.0.0.1:8765`).

Key Guarantees:
- Zero third-party dependencies (pure Python 3.12 stdlib, cold start < 10ms).
- Strict 150ms Offline Escape Hatch: TCP connect timeout = `0.15s` (`45s` read
  timeout ONLY on `/api/approval` after `/api/status` confirms wand is online).
- Never blocks or breaks Antigravity when `host-bridge` or wand is disconnected.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Tuple

# Ensure UTF-8 stdio on Windows
for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name, None)
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

# Ensure sibling imports work regardless of hook working directory
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import quota_tracker  # noqa: E402

DEFAULT_BRIDGE_URL = "http://127.0.0.1:8765"
CONNECT_TIMEOUT_SEC = 0.15
FAST_READ_TIMEOUT_SEC = 0.15
APPROVAL_READ_TIMEOUT_SEC = 45.0
USER_STATUS_TIMEOUT_SEC = 0.20
HOST_BRIDGE_CONFIG_PATH = _THIS_DIR.parent / "host-bridge" / "config.json"

# High-risk shell command regex (case-insensitive, token-boundary aware so
# harmless substrings like Python `.format()` or `--format=json` do NOT false-trigger)
HIGH_RISK_CMD_RE = re.compile(
    r"(?:"
    r"(?:^|[;&|()\s])(?:sudo\s+)?rm(?:\.exe)?(?:\s|$)"
    r"|(?:^|[;&|()\s])del(?:\s|/|$)"
    r"|(?:^|[;&|()\s])erase(?:\s|/|$)"
    r"|(?:^|[;&|()\s])(?:rmdir|rd)\s+(?:-[a-zA-Z]*r|/[sSqQ])"
    r"|\bRemove-Item\b"
    r"|\bClear-RecycleBin\b"
    r"|\bgit\s+push\b"
    r"|\bgit\s+reset\s+--hard\b"
    r"|\bgit\s+clean\s+-[a-zA-Z]*f"
    r"|\bgit\s+branch\s+-D\b"
    r"|(?:^|[;&|]\s*|\bsudo\s+|\bcmd(?:\.exe)?\s+/[cC]\s+)format(?:\.com|\.exe)?(?:\s+[a-zA-Z]:|\s+/|\s*$)"
    r"|\bFormat-Volume\b"
    r"|\bdiskpart\b"
    r"|\bmkfs(?:\.[a-z0-9]+)?\b"
    r"|\breg(?:\.exe)?\s+delete\b"
    r"|\bsc(?:\.exe)?\s+delete\b"
    r"|\bbcdedit\b"
    r"|\b(?:Stop-Computer|Restart-Computer)\b"
    r"|(?:^|[;&|]\s*)shutdown(?:\.exe)?\s+[/\-]"
    r")",
    re.IGNORECASE,
)


class LocalBridgeClient:
    """
    Ultra-low-latency HTTP client for `127.0.0.1:8765` with explicit separation
    between TCP `connect_timeout` (`0.15s`) and socket `read_timeout` (`0.15s`
    for state/status vs `45.0s` for interactive wand approval).
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        connect_timeout: Optional[float] = None,
        fast_read_timeout: Optional[float] = None,
        approval_read_timeout: Optional[float] = None,
        transport_override: Optional[
            Callable[[str, str, Optional[Dict[str, Any]], float, float], Tuple[int, Dict[str, Any]]]
        ] = None,
    ) -> None:
        raw_url = (base_url or os.environ.get("VIBEWAND_BRIDGE_URL") or DEFAULT_BRIDGE_URL).strip()
        addr_part = raw_url.split("://", 1)[-1].split("/", 1)[0]
        host_str, _, port_str = addr_part.partition(":")
        self.host = host_str or "127.0.0.1"
        try:
            self.port = int(port_str) if port_str else 8765
        except ValueError:
            self.port = 8765
        self.connect_timeout = float(
            connect_timeout
            if connect_timeout is not None
            else os.environ.get("VIBEWAND_CONNECT_TIMEOUT", CONNECT_TIMEOUT_SEC)
        )
        self.fast_read_timeout = float(
            fast_read_timeout
            if fast_read_timeout is not None
            else os.environ.get("VIBEWAND_FAST_READ_TIMEOUT", FAST_READ_TIMEOUT_SEC)
        )
        self.approval_read_timeout = float(
            approval_read_timeout
            if approval_read_timeout is not None
            else os.environ.get("VIBEWAND_APPROVAL_TIMEOUT", APPROVAL_READ_TIMEOUT_SEC)
        )
        self._transport_override = transport_override
        self.unreachable = False

    def request_json(
        self,
        method: str,
        path: str,
        body: Optional[Dict[str, Any]] = None,
        read_timeout: Optional[float] = None,
        is_approval_wait: bool = False,
    ) -> Optional[Dict[str, Any]]:
        """
        Perform HTTP JSON request. On any connection failure or timeout, sets
        `self.unreachable = True` (unless waiting on long approval) and returns `None`.
        """
        if self.unreachable:
            return None

        r_timeout = (
            float(read_timeout)
            if read_timeout is not None
            else (self.approval_read_timeout if is_approval_wait else self.fast_read_timeout)
        )

        if self._transport_override is not None:
            try:
                status_code, data = self._transport_override(
                    method, path, body, self.connect_timeout, r_timeout
                )
                if 200 <= status_code < 300 and isinstance(data, dict):
                    return data
                return None
            except OSError:
                if not is_approval_wait:
                    self.unreachable = True
                return None
            except Exception:
                return None

        t0 = time.perf_counter()
        sock: Optional[socket.socket] = None
        conn: Optional[http.client.HTTPConnection] = None
        try:
            sock = socket.create_connection((self.host, self.port), timeout=self.connect_timeout)
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            except OSError:
                pass

            # Keep total non-approval HTTP round-trip strictly within the 150ms budget
            if not is_approval_wait:
                elapsed = time.perf_counter() - t0
                effective_read_timeout = max(0.025, min(r_timeout, 0.15 - elapsed))
            else:
                effective_read_timeout = r_timeout

            sock.settimeout(effective_read_timeout)
            conn = http.client.HTTPConnection(self.host, self.port, timeout=effective_read_timeout)
            conn.sock = sock

            headers = {"Accept": "application/json", "Connection": "close"}
            payload_bytes: Optional[bytes] = None
            if body is not None:
                payload_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
                headers["Content-Type"] = "application/json; charset=utf-8"
                headers["Content-Length"] = str(len(payload_bytes))

            conn.request(method.upper(), path, body=payload_bytes, headers=headers)
            resp = conn.getresponse()
            raw = resp.read()
            if 200 <= resp.status < 300:
                if not raw:
                    return {}
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
                return parsed if isinstance(parsed, dict) else {"result": parsed}
            return None
        except (OSError, http.client.HTTPException, ValueError):
            if not is_approval_wait:
                self.unreachable = True
            return None
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            elif sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass

    def get_status(self) -> Optional[Dict[str, Any]]:
        return self.request_json("GET", "/api/status", body=None, is_approval_wait=False)

    def post_state(self, state_payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return self.request_json("POST", "/api/state", body=state_payload, is_approval_wait=False)

    def post_approval(self, approval_payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        return self.request_json(
            "POST",
            "/api/approval",
            body=approval_payload,
            read_timeout=self.approval_read_timeout,
            is_approval_wait=True,
        )


def is_wand_online(status_data: Optional[Dict[str, Any]]) -> bool:
    """
    Accurately determine if the physical Vibe Coding Wand is currently connected
    to `host-bridge` across USB, Wi-Fi, or Bluetooth RFCOMM.
    """
    if not isinstance(status_data, dict):
        return False

    # 1. Explicit root boolean flags
    for key in (
        "wand_connected",
        "wand_online",
        "pen_connected",
        "connected",
        "online",
        "device_connected",
        "is_connected",
    ):
        if key in status_data and isinstance(status_data[key], bool):
            return status_data[key]

    # 2. Nested device/wand/connection sub-objects
    for nested_key in ("wand", "pen", "device", "connection"):
        sub = status_data.get(nested_key)
        if isinstance(sub, dict):
            for bkey in ("connected", "online", "active", "is_connected"):
                if bkey in sub and isinstance(sub[bkey], bool):
                    return sub[bkey]
            transport = str(sub.get("transport") or "").strip().lower()
            if transport in ("usb", "wifi", "bt", "bluetooth", "rfcomm", "tcp", "lan"):
                return True

    # 3. Root transport / status strings
    transport = str(status_data.get("transport") or "").strip().lower()
    if transport in ("usb", "wifi", "bt", "bluetooth", "rfcomm", "tcp", "lan"):
        return True

    conn_state = str(
        status_data.get("wand_status") or status_data.get("connection_status") or ""
    ).strip().lower()
    if conn_state in ("connected", "online", "ready"):
        return True

    return False


def _short_filename(raw_path: Any) -> str:
    if not raw_path:
        return "文件"
    s = str(raw_path).strip().replace("\\", "/")
    name = s.rsplit("/", 1)[-1] or s
    return name[:36]


def format_tool_focus(tool_name: str, tool_args: Dict[str, Any]) -> str:
    """Create a concise Chinese HUD status line (<= 42 chars) for `PreToolUse`."""
    t = (tool_name or "").strip()
    args = tool_args if isinstance(tool_args, dict) else {}

    path_val = (
        args.get("Path")
        or args.get("TargetFile")
        or args.get("file_path")
        or args.get("DirectoryPath")
        or ""
    )

    if t in ("edit_file", "replace_file_content", "multi_replace_file_content"):
        return f"正在编辑 {_short_filename(path_val)}"
    if t == "write_file":
        return f"正在写入 {_short_filename(path_val)}"
    if t in ("read_file", "view_file", "view_file_outline", "view_code_item"):
        return f"正在读取 {_short_filename(path_val)}"
    if t == "run_command":
        summary = str(args.get("toolSummary") or "").strip()
        cmd = str(args.get("CommandLine") or args.get("command") or "").strip()
        label = quota_tracker.clean_display_text(summary or cmd, max_chars=30)
        return f"执行命令: {label}" if label else "执行终端命令"
    if t == "search_web":
        q = quota_tracker.clean_display_text(str(args.get("query") or ""), max_chars=28)
        return f"搜索网页: {q}" if q else "搜索网页"
    if t in ("grep_search", "find_by_name", "code_search"):
        q = quota_tracker.clean_display_text(
            str(args.get("Query") or args.get("Pattern") or args.get("query") or ""),
            max_chars=28,
        )
        return f"检索代码: {q}" if q else "检索代码"
    if t == "invoke_subagent":
        sub = quota_tracker.clean_display_text(
            str(args.get("Name") or args.get("SubagentName") or args.get("name") or "subagent"),
            max_chars=24,
        )
        return f"调用子代理: {sub}"
    return f"正在调用 {t[:28]}" if t else "正在执行工具"


def _is_truthy_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in ("1", "true", "yes", "on")
    return False


def evaluate_wand_approval_requirement(
    tool_name: str,
    tool_args: Dict[str, Any],
    approve_all_commands: bool = False,
) -> Tuple[bool, str, str]:
    """
    Check whether a `PreToolUse` step requires physical Vibe Coding Wand approval.
    By default returns `(False, "", "")` so Antigravity's native Turbo/Ask policy
    decides approvals on PC and `host-bridge` mirrors PC approval cards 1:1 to the pen.
    Only active if `VIBEWAND_HOOK_APPROVAL=1` is explicitly opted in.
    """
    if not _is_truthy_bool(os.environ.get("VIBEWAND_HOOK_APPROVAL", "")):
        return (False, "", "")

    t = (tool_name or "").strip()
    args = tool_args if isinstance(tool_args, dict) else {}

    env_approve_all = _is_truthy_bool(os.environ.get("VIBEWAND_APPROVE_ALL", ""))
    approve_all = approve_all_commands or env_approve_all

    cmd_line = str(
        args.get("CommandLine") or args.get("command") or args.get("cmd") or ""
    ).strip()
    tool_summary = str(args.get("toolSummary") or "").strip()
    bypass_sandbox = _is_truthy_bool(
        args.get("BypassSandbox", args.get("bypassSandbox", False))
    )

    if t == "run_command":
        short_cmd = quota_tracker.clean_display_text(cmd_line or tool_summary, max_chars=48)
        if HIGH_RISK_CMD_RE.search(cmd_line):
            return (True, f"高危命令拦截: {short_cmd}", cmd_line)
        if bypass_sandbox:
            return (True, f"沙盒外执行审批: {short_cmd}", cmd_line)
        if approve_all:
            return (True, f"命令执行审批: {short_cmd}", cmd_line)
        return (False, "", cmd_line)

    # Also catch any custom shell tool running a high-risk command
    if cmd_line and HIGH_RISK_CMD_RE.search(cmd_line):
        short_cmd = quota_tracker.clean_display_text(cmd_line, max_chars=48)
        return (True, f"高危操作拦截 ({t}): {short_cmd}", cmd_line)

    # Optional strict mode (`VIBEWAND_APPROVE_ALL=strict`) gates file deletions/writes too
    if os.environ.get("VIBEWAND_APPROVE_ALL", "").strip().lower() == "strict" and t in (
        "write_file",
        "edit_file",
        "delete_file",
    ):
        target = _short_filename(args.get("Path") or args.get("TargetFile") or t)
        return (True, f"严格模式审批 ({t}): {target}", str(args.get("Path") or t))

    return (False, "", cmd_line)


def is_auto_speak_on_stop_enabled() -> bool:
    """
    `Stop` hook is SILENT by default (`speak=""`) so subagents/normal turns never
    turn the wand into a chatterbox. Only returns True if `host-bridge/config.json`
    explicitly sets `"auto_speak_on_stop": true` (or env `VIBEWAND_AUTO_SPEAK_ON_STOP=1`).
    """
    env_flag = os.environ.get("VIBEWAND_AUTO_SPEAK_ON_STOP", "").strip()
    if env_flag:
        return _is_truthy_bool(env_flag)

    cfg_path_env = os.environ.get("VIBEWAND_HOST_CONFIG_PATH", "").strip()
    cfg_path = Path(cfg_path_env) if cfg_path_env else HOST_BRIDGE_CONFIG_PATH
    try:
        if cfg_path.exists():
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return bool(data.get("auto_speak_on_stop", False))
    except Exception:
        pass
    return False


def fetch_antigravity_user_status(
    quota_state: Optional[Dict[str, Any]] = None,
    timeout_sec: float = USER_STATUS_TIMEOUT_SEC,
) -> Optional[Dict[str, Any]]:
    """
    Query Antigravity's official local LanguageServerService/GetUserStatus endpoint
    within a strict `<= 0.2s` budget (never blocks).
      POST http://{ANTIGRAVITY_LS_ADDRESS}/exa.language_server_pb.LanguageServerService/GetUserStatus
      Headers: Content-Type: application/json, x-codeium-csrf-token: {ANTIGRAVITY_CSRF_TOKEN}
      Body: {}
    """
    sess = (quota_state or {}).get("agy_session") or {}
    ls_addr = (
        os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
        or str(sess.get("ls_address") or "").strip()
    )
    csrf = (
        os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
        or str(sess.get("csrf_token") or "").strip()
    )
    if not (ls_addr and csrf):
        return None

    addr_clean = ls_addr.split("://", 1)[-1].split("/", 1)[0]
    if ":" not in addr_clean:
        return None
    host, _, port_str = addr_clean.rpartition(":")
    try:
        port = int(port_str)
    except ValueError:
        return None

    t0 = time.perf_counter()
    connect_to = min(0.10, max(0.03, timeout_sec * 0.5))
    sock: Optional[socket.socket] = None
    conn: Optional[http.client.HTTPConnection] = None
    try:
        sock = socket.create_connection((host, port), timeout=connect_to)
        try:
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        rem = max(0.03, timeout_sec - (time.perf_counter() - t0))
        sock.settimeout(rem)
        conn = http.client.HTTPConnection(host, port, timeout=rem)
        conn.sock = sock
        body = b"{}"
        headers = {
            "Content-Type": "application/json",
            "x-codeium-csrf-token": csrf,
            "Content-Length": str(len(body)),
            "Connection": "close",
        }
        conn.request(
            "POST",
            "/exa.language_server_pb.LanguageServerService/GetUserStatus",
            body=body,
            headers=headers,
        )
        resp = conn.getresponse()
        if 200 <= resp.status < 300:
            raw = resp.read()
            if raw:
                parsed = json.loads(raw.decode("utf-8", errors="replace"))
                if isinstance(parsed, dict):
                    return parsed
    except Exception:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        elif sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return None


def refresh_live_quota(
    q_state: Dict[str, Any],
    model_name: str = "",
    user_status_fetcher: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]] = None,
    min_refresh_interval_sec: float = 0.0,
) -> bool:
    """Fetch real Antigravity quota (<= 0.2s) and persist into `q_state` if available."""
    if min_refresh_interval_sec > 0.0 and user_status_fetcher is None:
        live = q_state.get("live_quota")
        if isinstance(live, dict):
            last_ts = float(live.get("updated_at_ts") or 0.0)
            if time.time() - last_ts < min_refresh_interval_sec:
                return False
    fetcher = user_status_fetcher or fetch_antigravity_user_status
    try:
        resp = fetcher(q_state)
    except Exception:
        resp = None
    if isinstance(resp, dict) and quota_tracker.apply_live_user_status(
        q_state, resp, target_model=model_name
    ):
        quota_tracker.save_quota_state(q_state)
        return True
    return False


def query_agy_conversation_title(conversation_id: str) -> str:
    """
    Optional sub-40ms query to Antigravity's local `ConversationService/GetConversation`
    when `ANTIGRAVITY_LS_ADDRESS` & `ANTIGRAVITY_CSRF_TOKEN` are available and
    `lastUserInput` is empty. Fails silently if unavailable.
    """
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    conv_id = (conversation_id or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")).strip()
    if not (ls_addr and csrf and conv_id) or ":" not in ls_addr:
        return ""

    host, _, port_str = ls_addr.rpartition(":")
    try:
        port = int(port_str)
    except ValueError:
        return ""

    sock: Optional[socket.socket] = None
    conn: Optional[http.client.HTTPConnection] = None
    try:
        sock = socket.create_connection((host, port), timeout=0.04)
        sock.settimeout(0.04)
        conn = http.client.HTTPConnection(host, port, timeout=0.04)
        conn.sock = sock
        body = json.dumps({"conversationId": conv_id}).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": csrf,
            "Content-Length": str(len(body)),
            "Connection": "close",
        }
        conn.request(
            "POST", "/product.v1.ConversationService/GetConversation", body=body, headers=headers
        )
        resp = conn.getresponse()
        if resp.status == 200:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            ann_title = (data.get("annotations") or {}).get("title") or ""
            st_summary = (data.get("state") or {}).get("summary") or ""
            return quota_tracker.clean_display_text(str(ann_title or st_summary), max_chars=48)
    except Exception:
        return ""
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        elif sock is not None:
            try:
                sock.close()
            except Exception:
                pass
    return ""


def _build_state_body(
    status: str,
    quota_state: Dict[str, Any],
    model_override: str = "",
    focus: str = "",
    last_text: str = "",
    speak: str = "",
    reply_summary: Optional[str] = None,
    termination_reason: Optional[str] = None,
) -> Dict[str, Any]:
    sess = quota_state.get("agy_session") or {}
    model = (model_override or sess.get("last_model") or "auto").strip()
    body: Dict[str, Any] = {
        "status": status,
        "model": model,
        "quota_pct": int(quota_state.get("quota_pct", 100)),
        "quota_label": str(quota_state.get("quota_label") or "余量 100% · 今日 0 轮"),
        "focus": focus,
        "last_text": last_text,
        "speak": speak,
    }
    if reply_summary is not None:
        body["reply_summary"] = reply_summary
    if termination_reason is not None:
        body["termination_reason"] = termination_reason
    if sess.get("ls_address"):
        body["ls_address"] = str(sess["ls_address"])
    if sess.get("csrf_token"):
        body["csrf_token"] = str(sess["csrf_token"])
    if sess.get("project_id"):
        body["project_id"] = str(sess["project_id"])
    return body


def process_hook_event(
    payload: Dict[str, Any],
    bridge: Optional[LocalBridgeClient] = None,
    user_status_fetcher: Optional[Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """
    Core deterministic event router for Antigravity lifecycle hooks.
    Returns the exact JSON dict to emit on `stdout`.
    """
    if not isinstance(payload, dict):
        return {}

    client = bridge or LocalBridgeClient()
    event_name = str(payload.get("hookEventName") or "").strip()
    conv_id = str(payload.get("conversationId") or "")
    model_name = str(payload.get("modelName") or "")

    # 1. PreInvocation: Refresh real Antigravity quota (<= 0.2s), push `status="running"` + prompt focus
    if event_name == "PreInvocation":
        q_state = quota_tracker.record_pre_invocation(payload)
        refresh_live_quota(q_state, model_name=model_name, user_status_fetcher=user_status_fetcher)
        raw_input = str(payload.get("lastUserInput") or "").strip()
        focus_summary = quota_tracker.clean_display_text(raw_input, max_chars=48)
        if not focus_summary:
            focus_summary = query_agy_conversation_title(conv_id) or "Agent 正在思考..."
        last_txt = quota_tracker.clean_display_text(raw_input, max_chars=60)
        q_state.setdefault("agy_session", {})["last_focus"] = focus_summary
        if last_txt:
            q_state["agy_session"]["last_text"] = last_txt
            quota_tracker.save_quota_state(q_state)

        state_body = _build_state_body(
            status="running",
            quota_state=q_state,
            model_override=model_name if model_name and model_name != "auto" else "",
            focus=focus_summary,
            last_text=last_txt,
            speak="",
        )
        client.post_state(state_body)
        return {}

    # 2. PreToolUse: Non-blocking HUD update for normal tools; touchscreen approval on wand
    #    for BypassSandbox / high-risk regex / approve-all mode.
    #    (Reuses live_quota refreshed on PreInvocation/Stop & host-bridge 30s poller so
    #     PreToolUse never pays a second network round-trip when offline!)
    if event_name == "PreToolUse":
        q_state = quota_tracker.record_pre_tool_use(payload)
        tool_call = payload.get("toolCall") or {}
        tool_id = str(tool_call.get("id") or f"wand_{int(time.time() * 1000)}")
        tool_name = str(tool_call.get("name") or "")
        tool_args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}

        focus_summary = format_tool_focus(tool_name, tool_args)
        local_approve_all = bool(q_state.get("approve_all_commands", False))
        needs_approval, approval_summary, cmd_text = evaluate_wand_approval_requirement(
            tool_name, tool_args, approve_all_commands=local_approve_all
        )

        # For `run_command` or any approval candidate, probe `/api/status` (<= 150ms)
        # so we also pick up dynamic `approve_all` or quota calibration from `host-bridge`.
        if needs_approval or tool_name == "run_command":
            status_resp = client.get_status()
            if status_resp is None:
                # `host-bridge` offline -> instant escape hatch within 150ms:
                # safe sandboxed commands pass with `allow`; risky/unsandboxed delegate to native `ask`.
                return {"decision": "ask"} if needs_approval else {"decision": "allow"}

            if quota_tracker.sync_bridge_status(q_state, status_resp):
                quota_tracker.save_quota_state(q_state)
                if not needs_approval and bool(q_state.get("approve_all_commands", False)):
                    needs_approval, approval_summary, cmd_text = (
                        evaluate_wand_approval_requirement(
                            tool_name, tool_args, approve_all_commands=True
                        )
                    )

            if needs_approval and is_wand_online(status_resp):
                approval_timeout = int(round(client.approval_read_timeout))
                approval_req = {
                    "id": tool_id,
                    "tool": tool_name,
                    "summary": approval_summary,
                    "command": cmd_text or focus_summary,
                    "timeout": approval_timeout,
                    "speak": "有命令待审批",
                }
                approval_resp = client.post_approval(approval_req)
                if isinstance(approval_resp, dict):
                    raw_dec = str(approval_resp.get("decision") or "").strip().lower()
                    if raw_dec == "allow" or approval_resp.get("approved") is True:
                        return {
                            "decision": "allow",
                            "reason": "Approved via Vibe Coding Wand",
                        }
                    if raw_dec in ("deny", "reject", "rejected", "block") or (
                        "approved" in approval_resp and approval_resp.get("approved") is False
                    ):
                        return {
                            "decision": "deny",
                            "reason": "Rejected via Vibe Coding Wand",
                        }
                # High-risk command fallback if wand disconnected mid-approval or timed out:
                # return `"ask"` to safely delegate to Antigravity's native confirmation UI
                return {"decision": "ask"}

            # `host-bridge` is up:
            # - safe sandboxed command -> push HUD update and return `"allow"` (zero popup)
            # - high-risk / BypassSandbox command while wand offline -> push HUD update and return `"ask"`
            last_txt = str((q_state.get("agy_session") or {}).get("last_text") or "")
            client.post_state(
                _build_state_body(
                    status="running",
                    quota_state=q_state,
                    model_override=model_name if model_name and model_name != "auto" else "",
                    focus=focus_summary,
                    last_text=last_txt,
                    speak="",
                )
            )
            return {"decision": "ask"} if needs_approval else {"decision": "allow"}

        # Non-command read/edit/search tool (defensive fallback if matched):
        # push HUD progress and immediately return `"allow"` (never `{}` which AGY treats as deny!)
        last_txt = str((q_state.get("agy_session") or {}).get("last_text") or "")
        client.post_state(
            _build_state_body(
                status="running",
                quota_state=q_state,
                model_override=model_name if model_name and model_name != "auto" else "",
                focus=focus_summary,
                last_text=last_txt,
                speak="",
            )
        )
        return {"decision": "allow"}

    # 3. PostToolUse (`matcher: "edit_file|write_file|run_command"`):
    #    Push error alert if `error` is non-empty, or concise file-edit progress to HUD; always returns `{}`.
    if event_name == "PostToolUse":
        raw_err = payload.get("error")
        err_str = ""
        if isinstance(raw_err, str):
            err_str = raw_err.strip()
        elif raw_err:
            err_str = json.dumps(raw_err, ensure_ascii=False)

        tool_call = payload.get("toolCall") or {}
        tool_name = str(tool_call.get("name") or "tool")
        tool_args = tool_call.get("args") if isinstance(tool_call.get("args"), dict) else {}

        if err_str:
            q_state = quota_tracker.load_quota_state()
            clean_err = quota_tracker.clean_display_text(err_str, max_chars=48)
            focus_alert = f"异常: {tool_name} 报错"
            last_alert = f"错误: {clean_err}"
            client.post_state(
                _build_state_body(
                    status="running",
                    quota_state=q_state,
                    model_override=model_name if model_name and model_name != "auto" else "",
                    focus=focus_alert,
                    last_text=last_alert,
                    speak="",
                )
            )
        elif tool_name in ("edit_file", "write_file", "replace_file_content", "multi_replace_file_content"):
            q_state = quota_tracker.record_pre_tool_use(payload)
            path_val = (
                tool_args.get("Path")
                or tool_args.get("TargetFile")
                or tool_args.get("file_path")
                or ""
            )
            verb = "已写入" if tool_name == "write_file" else "已编辑"
            focus_prog = f"{verb} {_short_filename(path_val)}"
            last_txt = str((q_state.get("agy_session") or {}).get("last_text") or "")
            client.post_state(
                _build_state_body(
                    status="running",
                    quota_state=q_state,
                    model_override=model_name if model_name and model_name != "auto" else "",
                    focus=focus_prog,
                    last_text=last_txt,
                    speak="",
                )
            )
        return {}

    # 4. Stop: Refresh real quota, quietly update HUD screen text (`speak=""` by default!),
    #    and pass clean `reply_summary` (<= 160 chars) + `termination_reason` so `host-bridge`
    #    can speak the real Antigravity answer ONLY when this turn was initiated by wand `音量-`.
    if event_name == "Stop":
        q_state = quota_tracker.record_stop(payload)
        refresh_live_quota(q_state, model_name=model_name, user_status_fetcher=user_status_fetcher)
        term_reason = str(payload.get("terminationReason") or "").strip()
        transcript_path = str(payload.get("transcriptPath") or "")

        if term_reason == "NO_TOOL_CALL":
            reply_summary = quota_tracker.extract_last_assistant_summary(
                transcript_path, max_chars=160
            )
            if not reply_summary:
                fallback_resp = str(
                    payload.get("lastAssistantResponse") or payload.get("response") or ""
                )
                reply_summary = quota_tracker.clean_display_text(fallback_resp, max_chars=160)

            speak_text = "任务已完成" if is_auto_speak_on_stop_enabled() else ""
            display_last = (reply_summary[:60].rstrip() if reply_summary else "") or "本轮任务已完成"
            q_state.setdefault("agy_session", {})["last_focus"] = "任务已完成"
            q_state["agy_session"]["last_text"] = display_last
            quota_tracker.save_quota_state(q_state)

            client.post_state(
                _build_state_body(
                    status="idle",
                    quota_state=q_state,
                    model_override=model_name if model_name and model_name != "auto" else "",
                    focus="任务已完成",
                    last_text=display_last,
                    speak=speak_text,
                    reply_summary=reply_summary,
                    termination_reason="NO_TOOL_CALL",
                )
            )
        else:
            # Other stop reasons (ERROR, USER_CANCELED, MAX_INVOCATIONS, etc.) — always silent!
            err_detail = quota_tracker.clean_display_text(str(payload.get("error") or ""), 50)
            focus_idle = (
                "执行异常中止"
                if term_reason == "ERROR"
                else ("用户已取消" if term_reason == "USER_CANCELED" else f"已停止 ({term_reason or 'IDLE'})")
            )
            client.post_state(
                _build_state_body(
                    status="idle",
                    quota_state=q_state,
                    model_override=model_name if model_name and model_name != "auto" else "",
                    focus=focus_idle,
                    last_text=err_detail or focus_idle,
                    speak="",
                    reply_summary="",
                    termination_reason=term_reason,
                )
            )
        return {"decision": "stop"}

    # Graceful no-op for any other hook event (`SessionStart`, `PostInvocation`, etc.)
    return {}


def _safe_default_for_event(event_name: str) -> Dict[str, Any]:
    # Antigravity requires `decision` on PreToolUse (`{}` is treated as hard deny!).
    if event_name == "PreToolUse":
        return {"decision": "ask"}
    if event_name == "Stop":
        return {"decision": "stop"}
    return {}


def main() -> int:
    event_hint = ""
    try:
        raw_bytes = sys.stdin.buffer.read()
        if not raw_bytes or not raw_bytes.strip():
            sys.stdout.write("{}\n")
            sys.stdout.flush()
            return 0

        payload = json.loads(raw_bytes.decode("utf-8", errors="replace"))
        if isinstance(payload, dict):
            event_hint = str(payload.get("hookEventName") or "")
            result = process_hook_event(payload)
        else:
            result = {}
    except BaseException:
        result = _safe_default_for_event(event_hint)

    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
