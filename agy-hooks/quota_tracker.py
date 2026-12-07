#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Vibe Coding Wand — Antigravity Subscription Quota & Session Usage Tracker.

Maintains 5-hour rolling/reset window & daily turn/invocation/step counters,
incremental token estimation from `transcriptPath`, manual quota percentage
calibration (from CLI or `host-bridge` Web UI), and active Antigravity
ConversationService session metadata for `host-bridge` integration.

Run with: python -X utf8 -u quota_tracker.py [--status | --calibrate 85 | --approve-all on|off]
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# Ensure UTF-8 stdio on Windows
for _stream_name in ("stdout", "stderr"):
    _stream = getattr(sys, _stream_name, None)
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

WINDOW_5H_SECONDS = 5 * 3600  # 5-hour quota window (18,000s)
MAX_TRANSCRIPT_TAIL_BYTES = 256 * 1024  # Cap cold transcript reads at 256 KB (< 3ms)
MAX_SUMMARY_TAIL_BYTES = 128 * 1024
MAX_TRACKED_CONVERSATIONS = 40
MAX_RECENT_FILES = 15

LOCAL_FALLBACK_QUOTA_FILE = Path(__file__).resolve().parent / "vibewand_quota.json"
PRIMARY_QUOTA_FILE = Path.home() / ".gemini" / "vibewand_quota.json"

_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_TRUNCATED_TAG_RE = re.compile(r"<truncated\b[^>]*>", re.IGNORECASE)
_SYSTEM_WRAPPER_RE = re.compile(
    r"</?(?:USER_REQUEST|SYSTEM_MESSAGE|ADDITIONAL_METADATA|plugin-card)[^>]*>", re.IGNORECASE
)
_FENCED_CODE_RE = re.compile(r"```[\s\S]*?(?:```|$)")
_SIDECAR_LINK_RE = re.compile(r"\[[^\]]*\]\(sidecar://[^)]+\)", re.IGNORECASE)
_MD_IMAGE_RE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_BARE_URL_RE = re.compile(
    r"(?:https?|file|sidecar|customization|conversation)://[^\s<>\"')\]）}]+",
    re.IGNORECASE,
)
_TABLE_SEP_RE = re.compile(r"^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$")
_LINE_PREFIX_RE = re.compile(r"^\s*(?:#{1,6}\s+|>\s*|(?:[-*+•]|(?:\d{1,3}[.)、]))\s+)+")
_MD_DECOR_RE = re.compile(r"[`*~#|]+|__+|(?<!\w)_+|_+(?!\w)")
_WHITESPACE_RE = re.compile(r"\s+")


def _now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _today_str(now_ts: Optional[float] = None) -> str:
    if now_ts is None:
        return dt.datetime.now().strftime("%Y-%m-%d")
    return dt.datetime.fromtimestamp(now_ts).strftime("%Y-%m-%d")


def get_quota_paths() -> List[Path]:
    """Return candidate quota file paths in priority order."""
    env_override = os.environ.get("VIBEWAND_QUOTA_PATH", "").strip()
    if env_override:
        return [Path(env_override)]
    return [PRIMARY_QUOTA_FILE, LOCAL_FALLBACK_QUOTA_FILE]


def _default_state(now_ts: Optional[float] = None) -> Dict[str, Any]:
    ts = now_ts if now_ts is not None else time.time()
    return {
        "version": 1,
        "updated_at": _now_iso(),
        "approve_all_commands": False,
        "calibration": {
            "base_pct": 100.0,
            "calibrated_at_ts": ts,
            "cost_since_cal_pct": 0.0,
        },
        "window_5h": {
            "window_start_ts": ts,
            "window_seconds": WINDOW_5H_SECONDS,
            "invocations": 0,
            "tool_steps": 0,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "weighted_cost_pct": 0.0,
        },
        "daily": {
            "date": _today_str(ts),
            "turns": 0,
            "invocations": 0,
            "tool_steps": 0,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
        },
        "conversations": {},
        "agy_session": {
            "ls_address": "",
            "csrf_token": "",
            "project_id": "",
            "active_conversation_id": "",
            "cwd": "",
            "workspace_paths": [],
            "recent_files": [],
            "last_model": "auto",
            "last_focus": "",
            "last_text": "",
        },
        "quota_pct": 100,
        "quota_label": "余量 100% · 今日 0 轮",
    }


def load_quota_state(now_ts: Optional[float] = None) -> Dict[str, Any]:
    """Load quota state from primary or fallback path, initializing defaults safely."""
    ts = now_ts if now_ts is not None else time.time()
    loaded: Optional[Dict[str, Any]] = None
    loaded_mtime = -1.0

    # Pick the freshest readable state file across candidate paths
    for path in get_quota_paths():
        try:
            if path.exists():
                st_mtime = path.stat().st_mtime
                raw = path.read_text(encoding="utf-8")
                if raw.strip():
                    data = json.loads(raw)
                    if isinstance(data, dict) and st_mtime >= loaded_mtime:
                        loaded = data
                        loaded_mtime = st_mtime
        except (OSError, ValueError, TypeError):
            continue

    base = _default_state(ts)
    if loaded:
        for k, v in loaded.items():
            if isinstance(v, dict) and isinstance(base.get(k), dict) and k != "conversations":
                base[k].update(v)
            else:
                base[k] = v

    _apply_external_calibration_if_any(base, ts)
    _roll_windows_if_needed(base, ts)
    _recompute_summary(base)
    return base


def save_quota_state(state: Dict[str, Any]) -> Optional[Path]:
    """Persist quota state atomically (UTF-8). Mirrors to local project path when possible."""
    state["updated_at"] = _now_iso()
    _recompute_summary(state)
    serialized = json.dumps(state, ensure_ascii=False, indent=2)

    saved_primary: Optional[Path] = None
    paths = get_quota_paths()
    for path in paths:
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}")
            tmp_path.write_text(serialized, encoding="utf-8")
            os.replace(str(tmp_path), str(path))
            if saved_primary is None:
                saved_primary = path
        except OSError:
            try:
                if "tmp_path" in locals() and tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            continue
    return saved_primary


def _apply_external_calibration_if_any(state: Dict[str, Any], now_ts: float) -> None:
    """
    Allow `host-bridge` Web UI to write calibration directly into `vibewand_quota.json`
    using keys such as `manual_quota_pct` / `calibrated_quota_pct` + `manual_calibrated_at`.
    """
    ext_pct = state.pop("manual_quota_pct", None)
    if ext_pct is None:
        ext_pct = state.pop("calibrated_quota_pct", None)
    ext_ts = state.pop("manual_calibrated_at", None) or now_ts

    if ext_pct is not None:
        try:
            pct_val = max(0.0, min(100.0, float(ext_pct)))
            cal = state.setdefault("calibration", {})
            cal["base_pct"] = pct_val
            cal["calibrated_at_ts"] = float(ext_ts)
            cal["cost_since_cal_pct"] = 0.0
        except (ValueError, TypeError):
            pass


def _roll_windows_if_needed(state: Dict[str, Any], now_ts: float) -> None:
    """Reset 5-hour quota window and daily statistics when their boundaries pass."""
    today = _today_str(now_ts)
    daily = state.setdefault("daily", {})
    if daily.get("date") != today:
        state["daily"] = {
            "date": today,
            "turns": 0,
            "invocations": 0,
            "tool_steps": 0,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
        }

    w5 = state.setdefault("window_5h", {})
    win_secs = int(w5.get("window_seconds") or WINDOW_5H_SECONDS)
    win_start = float(w5.get("window_start_ts") or now_ts)
    if now_ts - win_start >= win_secs or now_ts < win_start - 60:
        state["window_5h"] = {
            "window_start_ts": now_ts,
            "window_seconds": win_secs,
            "invocations": 0,
            "tool_steps": 0,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "weighted_cost_pct": 0.0,
        }
        # Auto-restore subscription quota to 100% upon 5-hour window reset
        cal = state.setdefault("calibration", {})
        if float(cal.get("calibrated_at_ts") or 0.0) <= win_start + win_secs:
            state["calibration"] = {
                "base_pct": 100.0,
                "calibrated_at_ts": now_ts,
                "cost_since_cal_pct": 0.0,
            }


def model_invocation_weight(model_name: str) -> float:
    """Smooth percentage weight per model invocation based on model tier."""
    m = (model_name or "auto").lower()
    if any(k in m for k in ("flash-lite", "flash_lite", "-lite", "-nano", "-mini")):
        return 0.15
    if "flash" in m and "high" not in m:
        return 0.28
    if any(k in m for k in ("carbon", "ultra", "opus", "high", "thinking")):
        return 0.65
    if "pro" in m or m == "auto":
        return 0.45
    return 0.40


def token_cost_weight(
    delta_in: int, delta_cache: int, delta_out: int, model_name: str = "auto"
) -> float:
    """Compute smooth fractional % cost from incremental input/cache/output tokens."""
    tier_mult = model_invocation_weight(model_name) / 0.45
    in_cost = (max(0, delta_in) / 250_000.0) * 0.22
    cache_cost = (max(0, delta_cache) / 1_000_000.0) * 0.06
    out_cost = (max(0, delta_out) / 25_000.0) * 0.32
    return (in_cost + cache_cost + out_cost) * tier_mult


def estimate_text_tokens(text: str) -> int:
    """Fast heuristic token estimator for CJK + English/code text when raw counts absent."""
    if not text:
        return 0
    cjk_count = len(_CJK_RE.findall(text))
    other_count = max(0, len(text) - cjk_count)
    return max(1, int(math.ceil(cjk_count * 0.68 + other_count * 0.26)))


def _recompute_summary(state: Dict[str, Any]) -> Tuple[int, str]:
    # Prefer live real Antigravity quota from `GetUserStatus` whenever present & fresh
    live = state.get("live_quota")
    if isinstance(live, dict) and live.get("quota_pct") is not None and live.get("quota_label"):
        quota_pct = max(0, min(100, int(live["quota_pct"])))
        quota_label = str(live["quota_label"])
        state["quota_pct"] = quota_pct
        state["quota_label"] = quota_label
        state["quota_source"] = "antigravity_live"
        return quota_pct, quota_label

    cal = state.setdefault("calibration", {})
    base_pct = float(cal.get("base_pct", 100.0))
    cost_since = float(cal.get("cost_since_cal_pct", 0.0))
    rem_float = max(0.0, min(100.0, base_pct - cost_since))
    if cost_since > 1e-6 and rem_float > 0.0:
        quota_pct = int(math.floor(rem_float + 1e-9))
    else:
        quota_pct = int(round(rem_float))

    daily = state.setdefault("daily", {})
    turns = int(daily.get("turns") or 0)
    invocations = int(daily.get("invocations") or 0)
    display_turns = turns if turns > 0 else invocations

    quota_label = f"余量 {quota_pct}% · 今日 {display_turns} 轮"
    state["quota_pct"] = quota_pct
    state["quota_label"] = quota_label
    state["quota_source"] = "local_estimated"
    return quota_pct, quota_label


_TOKEN_SPLIT_RE = re.compile(r"[a-z0-9]+", re.IGNORECASE)
_BJ_TZ = dt.timezone(dt.timedelta(hours=8))


def format_reset_time_bj(reset_time_iso: str) -> str:
    """Convert RFC3339 UTC timestamp (e.g. '2026-12-06T17:47:40Z') to Beijing HH:MM ('01:47')."""
    s = (reset_time_iso or "").strip()
    if not s:
        return ""
    try:
        if s.endswith("Z") or s.endswith("z"):
            s = s[:-1] + "+00:00"
        parsed = dt.datetime.fromisoformat(s)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=dt.timezone.utc)
        bj_dt = parsed.astimezone(_BJ_TZ)
        return bj_dt.strftime("%H:%M")
    except Exception:
        return ""


def _model_tokens(text: str) -> List[str]:
    return [t.lower() for t in _TOKEN_SPLIT_RE.findall(text or "")]


def parse_user_status_quotas(
    user_status_resp: Dict[str, Any], target_model: str = ""
) -> Optional[Dict[str, Any]]:
    """
    Parse Antigravity `GetUserStatus` response:
      `userStatus.cascadeModelConfigData.clientModelConfigs[]`
    Returns matched `{quota_pct, quota_label, model_label, model_id, remaining_fraction,
    reset_time, reset_time_bj, real_quotas}` or None if no quota entries exist.
    """
    if not isinstance(user_status_resp, dict):
        return None
    u_status = user_status_resp.get("userStatus")
    if not isinstance(u_status, dict):
        u_status = user_status_resp
    cfg_data = u_status.get("cascadeModelConfigData")
    if not isinstance(cfg_data, dict):
        return None
    configs = cfg_data.get("clientModelConfigs")
    if not isinstance(configs, list):
        return None

    real_quotas: List[Dict[str, Any]] = []
    for item in configs:
        if not isinstance(item, dict):
            continue
        q_info = item.get("quotaInfo")
        if not isinstance(q_info, dict) or q_info.get("remainingFraction") is None:
            continue
        try:
            frac = max(0.0, min(1.0, float(q_info["remainingFraction"])))
        except (ValueError, TypeError):
            continue
        pct = max(0, min(100, int(round(frac * 100.0))))
        label = str(item.get("label") or "").strip()
        moa = item.get("modelOrAlias") if isinstance(item.get("modelOrAlias"), dict) else {}
        model_id = str(moa.get("model") or moa.get("alias") or "").strip()
        reset_iso = str(q_info.get("resetTime") or "").strip()
        reset_bj = format_reset_time_bj(reset_iso)
        real_quotas.append(
            {
                "label": label or model_id,
                "model": model_id,
                "remaining_fraction": round(frac, 6),
                "quota_pct": pct,
                "reset_time": reset_iso,
                "reset_time_bj": reset_bj,
            }
        )

    if not real_quotas:
        return None

    # Match `target_model` (e.g. "gemini-4-neon-high") against `label` ("Gemini 4 Neon (High)") or `model`
    chosen = real_quotas[0]
    t_raw = (target_model or "").strip().lower()
    if t_raw and t_raw != "auto":
        t_tokens = _model_tokens(t_raw)
        t_set = set(t_tokens)
        best_score = -1.0
        for entry in real_quotas:
            lbl = entry["label"].lower()
            mid = entry["model"].lower()
            if t_raw == mid or t_raw == lbl:
                chosen = entry
                break
            e_tokens = set(_model_tokens(entry["label"]) + _model_tokens(entry["model"]))
            if not e_tokens:
                continue
            overlap = len(t_set & e_tokens)
            if overlap == 0:
                continue
            # Prefer exact token-set match and higher Jaccard similarity
            score = overlap * 10.0 + (overlap / float(len(t_set | e_tokens))) * 5.0
            if t_set == set(_model_tokens(entry["label"])):
                score += 100.0
            if score > best_score:
                best_score = score
                chosen = entry

    pct = int(chosen["quota_pct"])
    reset_bj = chosen["reset_time_bj"]
    quota_label = f"余量 {pct}% · {reset_bj}重置" if reset_bj else f"余量 {pct}%"
    return {
        "quota_pct": pct,
        "quota_label": quota_label,
        "model_label": chosen["label"],
        "model_id": chosen["model"],
        "remaining_fraction": chosen["remaining_fraction"],
        "reset_time": chosen["reset_time"],
        "reset_time_bj": reset_bj,
        "real_quotas": real_quotas,
    }


def apply_live_user_status(
    state: Dict[str, Any],
    user_status_resp: Dict[str, Any],
    target_model: str = "",
    now_ts: Optional[float] = None,
) -> bool:
    """Update `state` with live real Antigravity quota from `GetUserStatus`."""
    resolved_model = (
        target_model
        if target_model and target_model != "auto"
        else str((state.get("agy_session") or {}).get("last_model") or "")
    )
    parsed = parse_user_status_quotas(user_status_resp, target_model=resolved_model)
    if not parsed:
        return False

    ts = now_ts if now_ts is not None else time.time()
    state["live_quota"] = {
        "quota_pct": parsed["quota_pct"],
        "quota_label": parsed["quota_label"],
        "model_label": parsed["model_label"],
        "model_id": parsed["model_id"],
        "remaining_fraction": parsed["remaining_fraction"],
        "reset_time": parsed["reset_time"],
        "reset_time_bj": parsed["reset_time_bj"],
        "updated_at_ts": ts,
    }
    state["real_quotas"] = parsed["real_quotas"]
    state["quota_pct"] = parsed["quota_pct"]
    state["quota_label"] = parsed["quota_label"]
    state["quota_source"] = "antigravity_live"
    return True


def calibrate_quota(pct: float, now_ts: Optional[float] = None) -> Dict[str, Any]:
    """Manually calibrate current remaining subscription quota percentage (0-100)."""
    ts = now_ts if now_ts is not None else time.time()
    clamped = max(0.0, min(100.0, float(pct)))
    state = load_quota_state(ts)
    state.pop("live_quota", None)
    state["calibration"] = {
        "base_pct": clamped,
        "calibrated_at_ts": ts,
        "cost_since_cal_pct": 0.0,
    }
    _recompute_summary(state)
    save_quota_state(state)
    return state


def sync_bridge_status(
    state: Dict[str, Any], bridge_status: Dict[str, Any], now_ts: Optional[float] = None
) -> bool:
    """
    Sync manual quota calibration or `approve_all` mode returned by `host-bridge`
    `GET /api/status` if newer than our local state. Returns True if mutated.
    """
    if not isinstance(bridge_status, dict):
        return False
    ts = now_ts if now_ts is not None else time.time()
    changed = False

    # Sync approve-all mode if explicitly provided by host-bridge status
    for key in ("approve_all_commands", "approve_all", "force_wand_approval"):
        if key in bridge_status and isinstance(bridge_status[key], bool):
            if state.get("approve_all_commands") != bridge_status[key]:
                state["approve_all_commands"] = bridge_status[key]
                changed = True
            break
    if bridge_status.get("approval_mode") == "all" and not state.get("approve_all_commands"):
        state["approve_all_commands"] = True
        changed = True

    # Sync manual quota calibration from host-bridge Web UI if newer timestamp
    cal_pct = bridge_status.get("calibrated_quota_pct")
    if cal_pct is None and isinstance(bridge_status.get("quota"), dict):
        cal_pct = bridge_status["quota"].get("calibrated_pct")
    cal_ts = bridge_status.get("calibrated_at_ts") or bridge_status.get("quota_calibrated_at")
    if cal_pct is not None and cal_ts is not None:
        try:
            remote_ts = float(cal_ts)
            local_ts = float(state.get("calibration", {}).get("calibrated_at_ts") or 0.0)
            if remote_ts > local_ts + 0.5:
                state["calibration"] = {
                    "base_pct": max(0.0, min(100.0, float(cal_pct))),
                    "calibrated_at_ts": remote_ts,
                    "cost_since_cal_pct": 0.0,
                }
                _recompute_summary(state)
                changed = True
        except (ValueError, TypeError):
            pass

    if changed:
        _recompute_summary(state)
    return changed


def capture_agy_env_context(state: Dict[str, Any], payload: Dict[str, Any]) -> None:
    """Record Antigravity LS environment & conversation info for `host-bridge` queries."""
    sess = state.setdefault("agy_session", {})
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    proj = os.environ.get("ANTIGRAVITY_PROJECT_ID", "").strip()
    conv_id = (
        payload.get("conversationId")
        or os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")
        or ""
    ).strip()

    if ls_addr:
        sess["ls_address"] = ls_addr
    if csrf:
        sess["csrf_token"] = csrf
    if proj:
        sess["project_id"] = proj
    if conv_id:
        sess["active_conversation_id"] = conv_id
    if payload.get("cwd"):
        sess["cwd"] = str(payload["cwd"])
    if isinstance(payload.get("workspacePaths"), list):
        sess["workspace_paths"] = [str(p) for p in payload["workspacePaths"][:5]]
    if payload.get("modelName"):
        sess["last_model"] = str(payload["modelName"])


def record_recent_file(state: Dict[str, Any], file_path: str) -> None:
    """Track recently modified/touched file paths for `host-bridge` agent_chat Q&A."""
    if not file_path:
        return
    sess = state.setdefault("agy_session", {})
    recent: List[str] = list(sess.get("recent_files") or [])
    norm = str(file_path).strip()
    if norm in recent:
        recent.remove(norm)
    recent.insert(0, norm)
    sess["recent_files"] = recent[:MAX_RECENT_FILES]


def _consume_transcript_incremental(
    state: Dict[str, Any], conversation_id: str, transcript_path: str
) -> Tuple[int, int, int]:
    """
    Read newly appended JSONL lines from `transcriptPath` since last offset.
    Returns `(delta_input_tokens, delta_cache_read_tokens, delta_output_tokens)`.
    """
    if not transcript_path:
        return (0, 0, 0)

    p = Path(transcript_path)
    try:
        if not p.exists() or not p.is_file():
            return (0, 0, 0)
        file_size = p.stat().st_size
    except OSError:
        return (0, 0, 0)

    convs = state.setdefault("conversations", {})
    conv_key = conversation_id or str(p)
    conv_entry = convs.get(conv_key) or {
        "last_offset": 0,
        "seen_steps": [],
        "input_tokens": 0,
        "cache_read_tokens": 0,
        "output_tokens": 0,
    }

    last_offset = int(conv_entry.get("last_offset") or 0)
    if file_size < last_offset:
        # Transcript rotated or reset
        last_offset = 0
        conv_entry["seen_steps"] = []

    if file_size == last_offset:
        return (0, 0, 0)

    # Bound cold-start read to tail 256 KB to guarantee sub-5ms hook execution
    start_pos = last_offset
    skip_partial_first_line = False
    if start_pos == 0 and file_size > MAX_TRANSCRIPT_TAIL_BYTES:
        start_pos = file_size - MAX_TRANSCRIPT_TAIL_BYTES
        skip_partial_first_line = True

    try:
        with p.open("rb") as fh:
            fh.seek(start_pos)
            chunk = fh.read(file_size - start_pos)
            new_offset = fh.tell()
    except OSError:
        return (0, 0, 0)

    text = chunk.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if skip_partial_first_line and lines:
        lines = lines[1:]

    seen_steps = set(conv_entry.get("seen_steps") or [])
    delta_in = 0
    delta_cache = 0
    delta_out = 0

    for line in lines:
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue

        step_idx = obj.get("step_index", obj.get("stepIndex"))
        if step_idx is not None and step_idx in seen_steps:
            continue
        if step_idx is not None:
            seen_steps.add(step_idx)

        if "input_tokens" in obj or "output_tokens" in obj:
            delta_in += int(obj.get("input_tokens") or 0)
            delta_cache += int(obj.get("cache_read_tokens") or 0)
            delta_out += int(obj.get("output_tokens") or 0)
            if obj.get("model"):
                conv_entry["model"] = str(obj["model"])
        else:
            # Fallback heuristic estimation for transcripts without explicit token counts
            step_type = str(obj.get("type") or "").upper()
            source = str(obj.get("source") or obj.get("role") or "").upper()
            body = _extract_text_from_transcript_obj(obj, include_thinking=True)
            if body:
                est = estimate_text_tokens(body)
                if source in ("MODEL", "ASSISTANT") and step_type != "GENERIC":
                    delta_out += est
                else:
                    delta_in += est

    conv_entry["last_offset"] = new_offset
    # Keep seen_steps bounded
    conv_entry["seen_steps"] = sorted(x for x in seen_steps if isinstance(x, int))[-200:]
    conv_entry["input_tokens"] = int(conv_entry.get("input_tokens") or 0) + delta_in
    conv_entry["cache_read_tokens"] = int(conv_entry.get("cache_read_tokens") or 0) + delta_cache
    conv_entry["output_tokens"] = int(conv_entry.get("output_tokens") or 0) + delta_out
    conv_entry["updated_ts"] = time.time()
    convs[conv_key] = conv_entry

    # Prune oldest conversations if exceeding MAX_TRACKED_CONVERSATIONS
    if len(convs) > MAX_TRACKED_CONVERSATIONS:
        sorted_keys = sorted(
            convs.keys(),
            key=lambda k: float(convs[k].get("updated_ts") or 0.0),
            reverse=True,
        )
        for old_k in sorted_keys[MAX_TRACKED_CONVERSATIONS:]:
            convs.pop(old_k, None)

    return (delta_in, delta_cache, delta_out)


def _apply_usage_deltas(
    state: Dict[str, Any],
    model_name: str,
    add_invocation: bool = False,
    is_new_turn: bool = False,
    add_tool_step: bool = False,
    token_deltas: Tuple[int, int, int] = (0, 0, 0),
) -> None:
    d_in, d_cache, d_out = token_deltas
    w5 = state.setdefault("window_5h", {})
    daily = state.setdefault("daily", {})
    cal = state.setdefault("calibration", {})

    cost_inc = 0.0
    if add_invocation:
        w5["invocations"] = int(w5.get("invocations") or 0) + 1
        daily["invocations"] = int(daily.get("invocations") or 0) + 1
        cost_inc += model_invocation_weight(model_name)

    if is_new_turn:
        daily["turns"] = int(daily.get("turns") or 0) + 1

    if add_tool_step:
        w5["tool_steps"] = int(w5.get("tool_steps") or 0) + 1
        daily["tool_steps"] = int(daily.get("tool_steps") or 0) + 1

    if d_in or d_cache or d_out:
        w5["input_tokens"] = int(w5.get("input_tokens") or 0) + d_in
        w5["cache_read_tokens"] = int(w5.get("cache_read_tokens") or 0) + d_cache
        w5["output_tokens"] = int(w5.get("output_tokens") or 0) + d_out
        daily["input_tokens"] = int(daily.get("input_tokens") or 0) + d_in
        daily["cache_read_tokens"] = int(daily.get("cache_read_tokens") or 0) + d_cache
        daily["output_tokens"] = int(daily.get("output_tokens") or 0) + d_out
        cost_inc += token_cost_weight(d_in, d_cache, d_out, model_name)

    if cost_inc > 0.0:
        w5["weighted_cost_pct"] = round(float(w5.get("weighted_cost_pct") or 0.0) + cost_inc, 4)
        cal["cost_since_cal_pct"] = round(float(cal.get("cost_since_cal_pct") or 0.0) + cost_inc, 4)

    _recompute_summary(state)


def record_pre_invocation(payload: Dict[str, Any], now_ts: Optional[float] = None) -> Dict[str, Any]:
    """Update quota & session state on `PreInvocation`."""
    ts = now_ts if now_ts is not None else time.time()
    state = load_quota_state(ts)
    capture_agy_env_context(state, payload)

    conv_id = str(payload.get("conversationId") or "default")
    model_name = str(payload.get("modelName") or "auto")
    last_user_input = str(payload.get("lastUserInput") or "").strip()
    transcript_path = str(payload.get("transcriptPath") or "")
    invocation_num = payload.get("invocationNum")

    convs = state.setdefault("conversations", {})
    conv_entry = convs.setdefault(conv_id, {"last_offset": 0, "seen_steps": []})
    prev_prompt = conv_entry.get("last_user_input", "")

    # Determine if this PreInvocation starts a new user turn vs tool-loop continuation
    if invocation_num == 1:
        is_new_turn = True
    elif last_user_input and last_user_input != prev_prompt:
        is_new_turn = True
    elif int(state.get("daily", {}).get("turns") or 0) == 0:
        is_new_turn = True
    else:
        is_new_turn = False

    if last_user_input:
        conv_entry["last_user_input"] = last_user_input
    conv_entry["model"] = model_name

    deltas = _consume_transcript_incremental(state, conv_id, transcript_path)
    # Use specific model from transcript if `modelName` in hook was generic "auto"
    resolved_model = (
        conv_entry.get("model")
        if model_name in ("", "auto") and conv_entry.get("model")
        else model_name
    ) or "auto"
    state["agy_session"]["last_model"] = resolved_model

    _apply_usage_deltas(
        state,
        model_name=resolved_model,
        add_invocation=True,
        is_new_turn=is_new_turn,
        token_deltas=deltas,
    )
    save_quota_state(state)
    return state


def record_pre_tool_use(payload: Dict[str, Any], now_ts: Optional[float] = None) -> Dict[str, Any]:
    """Fast `< 2ms` step counter & touched-file update on `PreToolUse`."""
    ts = now_ts if now_ts is not None else time.time()
    state = load_quota_state(ts)
    capture_agy_env_context(state, payload)

    tool_call = payload.get("toolCall") or {}
    tool_name = str(tool_call.get("name") or "")
    tool_args = tool_call.get("args") or {}
    if isinstance(tool_args, dict) and tool_name in (
        "edit_file",
        "write_file",
        "replace_file_content",
        "multi_replace_file_content",
    ):
        target_path = (
            tool_args.get("Path")
            or tool_args.get("TargetFile")
            or tool_args.get("file_path")
            or ""
        )
        if target_path:
            record_recent_file(state, str(target_path))

    model_name = str(
        payload.get("modelName") or state.get("agy_session", {}).get("last_model") or "auto"
    )
    _apply_usage_deltas(state, model_name=model_name, add_tool_step=True)
    save_quota_state(state)
    return state


def record_stop(payload: Dict[str, Any], now_ts: Optional[float] = None) -> Dict[str, Any]:
    """Consume final transcript tokens on `Stop` and update session summary."""
    ts = now_ts if now_ts is not None else time.time()
    state = load_quota_state(ts)
    capture_agy_env_context(state, payload)

    conv_id = str(payload.get("conversationId") or "default")
    transcript_path = str(payload.get("transcriptPath") or "")
    deltas = _consume_transcript_incremental(state, conv_id, transcript_path)

    conv_model = state.get("conversations", {}).get(conv_id, {}).get("model")
    raw_model = str(payload.get("modelName") or "auto")
    resolved_model = conv_model if raw_model in ("", "auto") and conv_model else raw_model
    state["agy_session"]["last_model"] = resolved_model

    _apply_usage_deltas(state, model_name=resolved_model, token_deltas=deltas)
    save_quota_state(state)
    return state


def clean_display_text(text: str, max_chars: int = 160) -> str:
    """
    Clean Markdown, fenced code blocks, sidecar/file/http URLs, list prefixes,
    and excess blank lines into natural plain text suitable for HUD & TTS playback.
    """
    if not text:
        return ""
    s = _TRUNCATED_TAG_RE.sub("", text)
    s = _SYSTEM_WRAPPER_RE.sub(" ", s)
    # Remove fenced code blocks completely
    s = _FENCED_CODE_RE.sub(" ", s)
    # Remove sidecar UI links (e.g. [Open the Swarm UI](sidecar://...)) and images
    s = _SIDECAR_LINK_RE.sub(" ", s)
    s = _MD_IMAGE_RE.sub(" ", s)
    # Convert regular Markdown links [label](url) -> label
    s = _MD_LINK_RE.sub(r"\1", s)
    # Strip any remaining bare http(s)://, file://, sidecar:// URLs
    s = _BARE_URL_RE.sub(" ", s)

    cleaned_lines: List[str] = []
    for raw_line in s.splitlines():
        line = raw_line.strip()
        if not line or _TABLE_SEP_RE.match(line):
            continue
        # Strip heading `#`, blockquote `>`, and bullet/numbered list prefixes
        line = _LINE_PREFIX_RE.sub("", line)
        # Strip inline markdown emphasis/code symbols (`**`, `` ` ``, `#`, `~`, `|`)
        line = _MD_DECOR_RE.sub("", line)
        line = _WHITESPACE_RE.sub(" ", line).strip()
        if line:
            cleaned_lines.append(line)

    if not cleaned_lines:
        return ""

    # Join lines naturally for speech without double punctuation
    joined_parts: List[str] = []
    for line in cleaned_lines:
        if not joined_parts:
            joined_parts.append(line)
        else:
            prev = joined_parts[-1]
            if prev[-1] in "。！？；，：.!?;,":
                joined_parts.append(line)
            else:
                joined_parts.append(" " + line)
    out = _WHITESPACE_RE.sub(" ", "".join(joined_parts)).strip()
    if not out:
        return ""
    if len(out) > max_chars:
        return out[:max_chars].rstrip()
    return out


def _extract_text_from_transcript_obj(
    obj: Dict[str, Any], include_thinking: bool = False
) -> str:
    """Extract visible message text from various Antigravity transcript JSONL schemas."""
    # Direct string fields in priority order
    for key in (
        "response",
        "modifiedResponse",
        "modified_response",
        "text",
        "output",
        "content",
    ):
        val = obj.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
        if isinstance(val, list):
            parts = []
            for item in val:
                if isinstance(item, str):
                    parts.append(item)
                elif isinstance(item, dict) and isinstance(item.get("text"), str):
                    parts.append(item["text"])
            if parts:
                return " ".join(parts).strip()

    # Nested `message` or `plannerResponse`
    for nested_key in ("plannerResponse", "planner_response", "message"):
        nested = obj.get(nested_key)
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
        if isinstance(nested, dict):
            sub = _extract_text_from_transcript_obj(nested, include_thinking=False)
            if sub:
                return sub

    # Gemini-style `candidates`
    candidates = obj.get("candidates")
    if isinstance(candidates, list) and candidates:
        first = candidates[0]
        if isinstance(first, dict):
            c_content = first.get("content")
            if isinstance(c_content, dict) and isinstance(c_content.get("parts"), list):
                texts = [
                    p["text"]
                    for p in c_content["parts"]
                    if isinstance(p, dict) and isinstance(p.get("text"), str)
                ]
                if texts:
                    return " ".join(texts).strip()

    if include_thinking and isinstance(obj.get("thinking"), str):
        return obj["thinking"].strip()

    return ""


def extract_last_assistant_summary(transcript_path: str, max_chars: int = 160) -> str:
    """
    Scan backwards from the tail of `transcriptPath` to extract up to `max_chars`
    characters of clean speech-ready text from the latest assistant reply
    (skipping tool-output `GENERIC` rows and internal `thinking` blocks).
    """
    if not transcript_path:
        return ""
    p = Path(transcript_path)
    try:
        if not p.exists() or not p.is_file():
            return ""
        size = p.stat().st_size
        if size == 0:
            return ""
        start = max(0, size - MAX_SUMMARY_TAIL_BYTES)
        with p.open("rb") as fh:
            fh.seek(start)
            raw_bytes = fh.read(size - start)
    except OSError:
        return ""

    lines = raw_bytes.decode("utf-8", errors="replace").splitlines()
    if start > 0 and lines:
        lines = lines[1:]

    # Also check `transcript_full.jsonl` only if needed — note: first 60 chars are always
    # preserved before `<truncated ...>` in `transcript.jsonl`, so tail scan is instant.
    for line in reversed(lines):
        s = line.strip()
        if not s:
            continue
        try:
            obj = json.loads(s)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue

        step_type = str(obj.get("type") or "").upper()
        source = str(obj.get("source") or obj.get("role") or "").upper()

        # Skip system messages, user inputs, and tool execution outputs (`GENERIC`)
        if step_type in ("GENERIC", "SYSTEM_MESSAGE", "USER_INPUT", "TOOL_RESULT"):
            continue
        if source in ("SYSTEM", "USER", "TOOL"):
            continue

        is_assistant = (
            source in ("MODEL", "ASSISTANT")
            or step_type in ("PLANNER_RESPONSE", "ASSISTANT_MESSAGE", "MODEL_RESPONSE")
        )
        if not is_assistant:
            continue

        raw_reply = _extract_text_from_transcript_obj(obj, include_thinking=False)
        if raw_reply:
            cleaned = clean_display_text(raw_reply, max_chars=max_chars)
            if cleaned:
                return cleaned

    return ""


def main(argv: Optional[List[str]] = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="Vibe Coding Wand — Antigravity Quota & Usage Tracker CLI"
    )
    parser.add_argument(
        "--status", action="store_true", help="Print current quota & usage JSON"
    )
    parser.add_argument(
        "--calibrate",
        type=float,
        metavar="PCT",
        help="Manually calibrate current remaining subscription quota percentage (0-100)",
    )
    parser.add_argument(
        "--reset-window",
        action="store_true",
        help="Reset 5-hour rolling window and restore quota to 100%%",
    )
    parser.add_argument(
        "--approve-all",
        choices=("on", "off"),
        help="Enable or disable wand approval for ALL run_command calls",
    )
    args = parser.parse_args(argv)

    if args.reset_window:
        now_ts = time.time()
        st = load_quota_state(now_ts)
        st["window_5h"] = {
            "window_start_ts": now_ts,
            "window_seconds": WINDOW_5H_SECONDS,
            "invocations": 0,
            "tool_steps": 0,
            "input_tokens": 0,
            "cache_read_tokens": 0,
            "output_tokens": 0,
            "weighted_cost_pct": 0.0,
        }
        st["calibration"] = {
            "base_pct": 100.0,
            "calibrated_at_ts": now_ts,
            "cost_since_cal_pct": 0.0,
        }
        save_quota_state(st)
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0

    if args.calibrate is not None:
        st = calibrate_quota(args.calibrate)
        print(json.dumps(st, ensure_ascii=False, indent=2))
        return 0

    if args.approve_all is not None:
        st = load_quota_state()
        st["approve_all_commands"] = args.approve_all == "on"
        save_quota_state(st)
        print(
            json.dumps(
                {
                    "approve_all_commands": st["approve_all_commands"],
                    "quota_pct": st["quota_pct"],
                    "quota_label": st["quota_label"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    st = load_quota_state()
    print(json.dumps(st, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
