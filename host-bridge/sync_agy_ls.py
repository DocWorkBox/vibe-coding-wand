# -*- coding: utf-8 -*-
"""
Zero-dependency pure-stdlib Antigravity LS credential synchronizer (<20ms idempotent).

Reads ANTIGRAVITY_LS_ADDRESS and ANTIGRAVITY_CSRF_TOKEN from environment (or CLI args),
checks ~/.gemini/vibewand_quota.json, host-bridge/config.json, and GET /api/status (0.2s timeout):
- With --if-changed (default): if both files already match and host-bridge is either offline or
  not ls_stale, exits 0 immediately with {"ok": true, "status": "unchanged"} (<20ms).
- Otherwise atomically updates both ~/.gemini/vibewand_quota.json and host-bridge/config.json,
  and when host-bridge is online immediately invokes POST /api/config and POST /api/state.
- Never prints or logs the CSRF token; exits 0 cleanly even if host-bridge is offline.

Usage:
    python -X utf8 -u sync_agy_ls.py --if-changed
    python -X utf8 -u sync_agy_ls.py --force
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, Optional

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_QUOTA_PATH = Path.home() / ".gemini" / "vibewand_quota.json"
DEFAULT_CONFIG_PATH = BASE_DIR / "config.json"
DEFAULT_BRIDGE_BASE = "http://127.0.0.1:8765"


def _read_json_dict(path: Path) -> Dict[str, Any]:
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def _atomic_write_json(path: Path, data: Dict[str, Any]) -> bool:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
        return True
    except Exception:
        return False


def _atomic_update_quota_json(
    quota_path: Path, ls_address: str, csrf_token: str, project_id: str = ""
) -> bool:
    data = _read_json_dict(quota_path)
    agy_sess = data.get("agy_session") if isinstance(data.get("agy_session"), dict) else {}
    agy_sess = dict(agy_sess)
    agy_sess["ls_address"] = ls_address
    agy_sess["csrf_token"] = csrf_token
    if project_id:
        agy_sess["project_id"] = project_id
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%S%z", time.localtime())
    agy_sess["synced_at"] = now_iso
    data["agy_session"] = agy_sess
    data["updated_at"] = now_iso
    return _atomic_write_json(quota_path, data)


def _atomic_update_config_json(
    config_path: Path, ls_address: str, csrf_token: str, project_id: str = ""
) -> bool:
    data = _read_json_dict(config_path)
    data["antigravity_ls_address"] = ls_address
    data["antigravity_csrf_token"] = csrf_token
    if project_id:
        data["antigravity_project_id"] = project_id
    return _atomic_write_json(config_path, data)


def _probe_bridge_status(bridge_base: str, timeout: float = 0.2) -> Dict[str, Any]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request(f"{bridge_base.rstrip('/')}/api/status", method="GET")
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            raw = resp.read().decode("utf-8", errors="replace")
            body = json.loads(raw) if raw else {}
            if not isinstance(body, dict):
                body = {}
            return {
                "online": 200 <= status < 300,
                "ls_stale": bool(body.get("ls_stale", False)),
            }
    except Exception:
        return {"online": False, "ls_stale": False}


def _post_json_no_proxy(url: str, payload: Dict[str, Any], timeout: float = 1.5) -> Dict[str, Any]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with opener.open(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            return {"ok": 200 <= status < 300, "status": status}
    except urllib.error.HTTPError as exc:
        return {"ok": False, "status": exc.code}
    except Exception:
        return {"ok": False, "status": 0}


def sync_antigravity_ls(
    ls_address: Optional[str] = None,
    csrf_token: Optional[str] = None,
    project_id: Optional[str] = None,
    quota_path: Path = DEFAULT_QUOTA_PATH,
    config_path: Path = DEFAULT_CONFIG_PATH,
    bridge_base: str = DEFAULT_BRIDGE_BASE,
    if_changed: bool = True,
    force: bool = False,
    probe_timeout: float = 0.2,
    post_timeout: float = 1.5,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    addr = (ls_address if ls_address is not None else os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")).strip()
    tok = (csrf_token if csrf_token is not None else os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")).strip()
    proj = (project_id if project_id is not None else os.environ.get("ANTIGRAVITY_PROJECT_ID", "")).strip()

    if not addr or not tok:
        return {
            "ok": True,
            "status": "skipped",
            "reason": "missing_env_credentials",
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    q_data = _read_json_dict(quota_path)
    q_sess = q_data.get("agy_session") if isinstance(q_data.get("agy_session"), dict) else {}
    quota_matches = (
        str(q_sess.get("ls_address") or "").strip() == addr
        and str(q_sess.get("csrf_token") or "").strip() == tok
    )

    c_data = _read_json_dict(config_path)
    config_matches = (
        str(c_data.get("antigravity_ls_address") or "").strip() == addr
        and str(c_data.get("antigravity_csrf_token") or "").strip() == tok
    )

    probe = _probe_bridge_status(bridge_base, timeout=probe_timeout)
    bridge_online = bool(probe.get("online", False))
    ls_stale = bool(probe.get("ls_stale", False))

    if if_changed and not force and quota_matches and config_matches and (not bridge_online or not ls_stale):
        return {
            "ok": True,
            "status": "unchanged",
            "ls_address": addr,
            "bridge_online": bridge_online,
            "ls_stale": ls_stale,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    quota_ok = _atomic_update_quota_json(quota_path, addr, tok, proj)
    config_ok = _atomic_update_config_json(config_path, addr, tok, proj)

    cfg_pushed = False
    state_pushed = False
    if bridge_online:
        base = bridge_base.rstrip("/")
        cfg_payload: Dict[str, Any] = {
            "antigravity_ls_address": addr,
            "antigravity_csrf_token": tok,
        }
        state_payload: Dict[str, Any] = {
            "ls_address": addr,
            "csrf_token": tok,
        }
        if proj:
            cfg_payload["antigravity_project_id"] = proj
            state_payload["project_id"] = proj
        cfg_pushed = bool(_post_json_no_proxy(f"{base}/api/config", cfg_payload, timeout=post_timeout).get("ok"))
        state_pushed = bool(_post_json_no_proxy(f"{base}/api/state", state_payload, timeout=post_timeout).get("ok"))

    return {
        "ok": True,
        "status": "synced",
        "ls_address": addr,
        "quota_file_updated": quota_ok,
        "config_file_updated": config_ok,
        "bridge_online": bridge_online,
        "config_pushed": cfg_pushed,
        "state_pushed": state_pushed,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Idempotent <20ms Antigravity LS credential synchronizer for Vibe Coding Wand."
    )
    parser.add_argument("--if-changed", action="store_true", default=True)
    parser.add_argument("--force", action="store_true", default=False)
    parser.add_argument("--ls-address", default=None)
    parser.add_argument("--csrf-token", default=None)
    parser.add_argument("--project-id", default=None)
    parser.add_argument("--bridge-base", default=DEFAULT_BRIDGE_BASE)
    parser.add_argument("--quota-path", default=str(DEFAULT_QUOTA_PATH))
    parser.add_argument("--config-path", default=str(DEFAULT_CONFIG_PATH))
    args = parser.parse_args(argv)

    res = sync_antigravity_ls(
        ls_address=args.ls_address,
        csrf_token=args.csrf_token,
        project_id=args.project_id,
        quota_path=Path(args.quota_path),
        config_path=Path(args.config_path),
        bridge_base=args.bridge_base,
        if_changed=bool(args.if_changed),
        force=bool(args.force),
    )
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
