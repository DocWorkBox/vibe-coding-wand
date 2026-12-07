#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Vibe Coding Wand — Safe Antigravity Hooks Installer & Toggle (`install_hooks.py`).

Manages the `"vibe-coding-wand"` lifecycle hook entry inside Antigravity's global
configuration (`~/.gemini/config/hooks.json` by default).

Safety Guarantees:
1. Automatic Backup: Whenever target `hooks.json` already exists before a write,
   creates an exact copy `hooks.json.bak.<timestamp>` first.
2. Non-Destructive Merge: Only writes/updates the `"vibe-coding-wand"` key,
   preserving every other user/plugin hook configuration intact.
3. Corrupt-File Protection: Refuses to overwrite if an existing `hooks.json`
   contains malformed JSON.

Usage:
  python -X utf8 -u install_hooks.py --status
  python -X utf8 -u install_hooks.py --enable
  python -X utf8 -u install_hooks.py --disable
  python -X utf8 -u install_hooks.py --approve-all on|off
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import sys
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

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import quota_tracker  # noqa: E402

HOOK_KEY = "vibe-coding-wand"
DEFAULT_GLOBAL_HOOKS_PATH = Path.home() / ".gemini" / "config" / "hooks.json"
PLUGIN_HOOKS_PATH = (
    Path.home() / ".gemini" / "config" / "plugins" / "vibe-coding-wand" / "hooks.json"
)
DEFAULT_HOOK_SCRIPT_PATH = _THIS_DIR / "agy_wand_hook.py"


def build_hook_command(
    python_exe: Optional[str] = None, hook_script: Optional[Path] = None
) -> str:
    """
    Build a cross-platform shell-safe command string invoking `python -X utf8 -u`.
    Only quotes paths that actually contain spaces so Windows `cmd.exe /c` (both
    raw shell mode and Go/Win32 `EscapeArg` mode) executes cleanly without `\\"` issues.
    """
    exe = str(python_exe or sys.executable or "python").strip()
    script = str((hook_script or DEFAULT_HOOK_SCRIPT_PATH).resolve())

    exe_part = f'"{exe}"' if " " in exe else exe
    script_part = f'"{script}"' if " " in script else script
    if os.name == "nt" and " " in exe and " " in script:
        return f"call {exe_part} -X utf8 -u {script_part}"
    return f"{exe_part} -X utf8 -u {script_part}"


def build_wand_hook_spec(
    enabled: bool = True,
    python_exe: Optional[str] = None,
    hook_script: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Construct the Antigravity `hooks.json` specification for `"vibe-coding-wand"`
    conforming strictly to `agy-customizations/docs/hooks.md`:
    - `PreInvocation` & `Stop`: Flat handler list
    - `PreToolUse` & `PostToolUse`: Grouped `matcher` + `hooks` list
    - `PreToolUse` timeout = 55s (> 45s physical wand approval read timeout)
    """
    cmd = build_hook_command(python_exe=python_exe, hook_script=hook_script)
    return {
        "enabled": bool(enabled),
        "PreInvocation": [
            {
                "type": "command",
                "command": cmd,
                "timeout": 5,
            }
        ],
        "PreToolUse": [
            {
                "matcher": "run_command",
                "hooks": [
                    {
                        "type": "command",
                        "command": cmd,
                        "timeout": 55,
                    }
                ],
            }
        ],
        "PostToolUse": [
            {
                "matcher": "edit_file|write_file|run_command",
                "hooks": [
                    {
                        "type": "command",
                        "command": cmd,
                        "timeout": 5,
                    }
                ],
            }
        ],
        "Stop": [
            {
                "type": "command",
                "command": cmd,
                "timeout": 5,
            }
        ],
    }


def _resolve_config_path(custom_path: Optional[str] = None) -> Path:
    if custom_path:
        return Path(custom_path).expanduser().resolve()
    env_p = os.environ.get("VIBEWAND_HOOKS_JSON", "").strip()
    if env_p:
        return Path(env_p).expanduser().resolve()
    return DEFAULT_GLOBAL_HOOKS_PATH


def backup_existing_config(config_path: Path) -> Optional[Path]:
    """
    If `config_path` exists, create `hooks.json.bak.<timestamp>` alongside it
    before any modification. Never overwrites a prior backup file.
    """
    if not config_path.exists():
        return None

    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    base_name = f"{config_path.name}.bak.{stamp}"
    bak_path = config_path.with_name(base_name)
    seq = 1
    while bak_path.exists():
        bak_path = config_path.with_name(f"{base_name}_{seq}")
        seq += 1

    shutil.copy2(str(config_path), str(bak_path))
    return bak_path


def _load_existing_hooks_dict(config_path: Path) -> Dict[str, Any]:
    if not config_path.exists():
        return {}
    raw = config_path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise RuntimeError(
            f"Existing hooks config '{config_path}' contains invalid JSON ({exc}); "
            "refusing to overwrite."
        ) from exc
    if not isinstance(parsed, dict):
        raise RuntimeError(
            f"Existing hooks config '{config_path}' root must be a JSON object, "
            f"got {type(parsed).__name__}; refusing to overwrite."
        )
    return parsed


def _atomic_write_json(config_path: Path, data: Dict[str, Any]) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp_path = config_path.with_name(f"{config_path.name}.tmp.{os.getpid()}")
    try:
        tmp_path.write_text(serialized, encoding="utf-8")
        os.replace(str(tmp_path), str(config_path))
    except BaseException:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def enable_hooks(
    config_path: Optional[Path] = None,
    python_exe: Optional[str] = None,
    hook_script: Optional[Path] = None,
    force: bool = False,
) -> Dict[str, Any]:
    """Backup existing `hooks.json` (if any) and merge `"vibe-coding-wand"` enabled."""
    target = config_path or _resolve_config_path()

    # Guard against double-registration when the native `vibe-coding-wand` plugin
    # already ships `hooks.json` (unless `--force` or targeting a custom test file).
    if (
        not force
        and target == DEFAULT_GLOBAL_HOOKS_PATH
        and PLUGIN_HOOKS_PATH.exists()
    ):
        return {
            "action": "skip_plugin_active",
            "config_path": str(target),
            "plugin_hooks_path": str(PLUGIN_HOOKS_PATH),
            "enabled": True,
            "note": (
                "Native plugin 'vibe-coding-wand' already provides hooks.json; "
                "skipped writing duplicate global hooks.json entry (pass --force to override)."
            ),
        }

    existing = _load_existing_hooks_dict(target)
    backup_path = backup_existing_config(target)

    preserved_keys = [k for k in existing.keys() if k != HOOK_KEY]
    existing[HOOK_KEY] = build_wand_hook_spec(
        enabled=True, python_exe=python_exe, hook_script=hook_script
    )
    _atomic_write_json(target, existing)

    return {
        "action": "enable",
        "config_path": str(target),
        "backup_path": str(backup_path) if backup_path else None,
        "enabled": True,
        "preserved_hooks": preserved_keys,
        "command": existing[HOOK_KEY]["PreInvocation"][0]["command"],
    }


def disable_hooks(
    config_path: Optional[Path] = None,
    remove_key: bool = False,
) -> Dict[str, Any]:
    """
    Backup existing `hooks.json` and set `"vibe-coding-wand": {"enabled": false, ...}`
    (or remove the key completely if `remove_key=True`), keeping all other hooks intact.
    """
    target = config_path or _resolve_config_path()
    if not target.exists():
        return {
            "action": "remove" if remove_key else "disable",
            "config_path": str(target),
            "backup_path": None,
            "enabled": False,
            "installed": False,
            "preserved_hooks": [],
            "note": "Config file does not exist yet; nothing to disable.",
        }

    existing = _load_existing_hooks_dict(target)
    backup_path = backup_existing_config(target)
    preserved_keys = [k for k in existing.keys() if k != HOOK_KEY]

    if remove_key:
        existing.pop(HOOK_KEY, None)
        installed = False
    else:
        if isinstance(existing.get(HOOK_KEY), dict):
            existing[HOOK_KEY]["enabled"] = False
        else:
            existing[HOOK_KEY] = build_wand_hook_spec(enabled=False)
        installed = True

    _atomic_write_json(target, existing)
    return {
        "action": "remove" if remove_key else "disable",
        "config_path": str(target),
        "backup_path": str(backup_path) if backup_path else None,
        "enabled": False,
        "installed": installed,
        "preserved_hooks": preserved_keys,
    }


def get_hooks_status(config_path: Optional[Path] = None) -> Dict[str, Any]:
    """Read-only inspection of `hooks.json` and local quota tracker settings."""
    target = config_path or _resolve_config_path()
    exists = target.exists()
    installed = False
    enabled = False
    other_hooks: List[str] = []
    configured_cmd = ""
    parse_error = ""

    if exists:
        try:
            data = _load_existing_hooks_dict(target)
            other_hooks = [k for k in data.keys() if k != HOOK_KEY]
            wand_cfg = data.get(HOOK_KEY)
            if isinstance(wand_cfg, dict):
                installed = True
                enabled = bool(wand_cfg.get("enabled", True))
                pre_inv = wand_cfg.get("PreInvocation")
                if isinstance(pre_inv, list) and pre_inv and isinstance(pre_inv[0], dict):
                    configured_cmd = str(pre_inv[0].get("command") or "")
        except Exception as exc:
            parse_error = str(exc)

    q_state = quota_tracker.load_quota_state()
    plugin_hooks_exists = False
    try:
        plugin_hooks_exists = PLUGIN_HOOKS_PATH.exists()
    except OSError:
        plugin_hooks_exists = False

    result: Dict[str, Any] = {
        "config_path": str(target),
        "config_exists": exists,
        "plugin_hooks_path": str(PLUGIN_HOOKS_PATH),
        "plugin_hooks_installed": plugin_hooks_exists,
        "hook_key": HOOK_KEY,
        "installed": installed,
        "enabled": enabled,
        "effective_enabled": enabled or plugin_hooks_exists,
        "other_hooks": other_hooks,
        "configured_command": configured_cmd or build_hook_command(),
        "hook_script_exists": DEFAULT_HOOK_SCRIPT_PATH.exists(),
        "approve_all_commands": bool(q_state.get("approve_all_commands", False)),
        "quota_pct": q_state.get("quota_pct", 100),
        "quota_label": q_state.get("quota_label", ""),
    }
    if parse_error:
        result["error"] = parse_error
    return result


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Safe installer & toggle for Vibe Coding Wand Antigravity hooks"
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--enable",
        action="store_true",
        help="Backup hooks.json and merge/enable 'vibe-coding-wand' lifecycle hooks",
    )
    group.add_argument(
        "--disable",
        action="store_true",
        help="Backup hooks.json and set 'vibe-coding-wand.enabled = false'",
    )
    group.add_argument(
        "--remove",
        action="store_true",
        help="Backup hooks.json and remove 'vibe-coding-wand' key completely",
    )
    group.add_argument(
        "--status",
        action="store_true",
        help="Inspect current hooks.json status and quota settings (read-only)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force writing global hooks.json even if plugin hooks.json is already installed",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help=f"Target hooks.json path (default: {DEFAULT_GLOBAL_HOOKS_PATH})",
    )
    parser.add_argument(
        "--approve-all",
        choices=("on", "off"),
        default=None,
        help="Also toggle full-command wand approval mode in quota config",
    )
    parser.add_argument(
        "--calibrate",
        type=float,
        default=None,
        metavar="PCT",
        help="Optionally calibrate remaining subscription quota percentage (0-100)",
    )

    args = parser.parse_args(argv)
    target_path = _resolve_config_path(args.config)

    if args.calibrate is not None:
        quota_tracker.calibrate_quota(args.calibrate)

    if args.approve_all is not None:
        st = quota_tracker.load_quota_state()
        st["approve_all_commands"] = args.approve_all == "on"
        quota_tracker.save_quota_state(st)

    try:
        if args.enable:
            out = enable_hooks(config_path=target_path, force=args.force)
        elif args.disable:
            out = disable_hooks(config_path=target_path, remove_key=False)
        elif args.remove:
            out = disable_hooks(config_path=target_path, remove_key=True)
        else:
            out = get_hooks_status(config_path=target_path)
    except Exception as exc:
        err_out = {"ok": False, "error": str(exc), "config_path": str(target_path)}
        sys.stderr.write(json.dumps(err_out, ensure_ascii=False, indent=2) + "\n")
        return 1

    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
