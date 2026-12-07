# Antigravity Native Hooks & Quota Integration (`agy-hooks`)

Zero-intrusion, ultra-low-latency (`<= 150ms` offline escape hatch) lifecycle hook integration connecting **Google Antigravity** with the **Vibe Coding Wand** (`host-bridge` at `http://127.0.0.1:8765`).

## Files

| File | Purpose |
| :--- | :--- |
| `agy_wand_hook.py` | Unified lifecycle hook handler (`PreInvocation`, `PreToolUse`, `PostToolUse`, `Stop`) reading `camelCase` JSON from `stdin` and emitting strict contract JSON on `stdout`. |
| `quota_tracker.py` | 5-hour rolling reset window + daily session tracker, incremental `transcriptPath` token parser, manual quota percentage calibration, and `ConversationService` context cache (`~/.gemini/vibewand_quota.json` + local mirror). |
| `install_hooks.py` | Safe installer & toggle CLI (`--enable`, `--disable`, `--remove`, `--status`) for `~/.gemini/config/hooks.json` with automatic `hooks.json.bak.<timestamp>` backup and non-destructive `"vibe-coding-wand"` key merge. |
| `test_hooks.py` | End-to-end automated unit & subprocess test suite (offline `< 150ms` escape hatch, `cmd /c` execution, all 4 lifecycle events, Volume+/Volume- wand approval, quota reset, and backup/merge safety). |

## Quick Commands

```powershell
# 1. Run full unit & subprocess integration tests
python -X utf8 -u .\agy-hooks\test_hooks.py

# 2. Check global hooks.json & quota status (read-only)
python -X utf8 -u .\agy-hooks\install_hooks.py --status

# 3. Safely backup hooks.json and enable Vibe Coding Wand hooks
python -X utf8 -u .\agy-hooks\install_hooks.py --enable

# 4. Temporarily disable Vibe Coding Wand hooks (preserves all other hooks)
python -X utf8 -u .\agy-hooks\install_hooks.py --disable

# 5. Calibrate subscription remaining quota (e.g. 85%) or toggle full-command wand approval
python -X utf8 -u .\agy-hooks\quota_tracker.py --calibrate 85
python -X utf8 -u .\agy-hooks\quota_tracker.py --approve-all on
```

## `host-bridge` (`127.0.0.1:8765`) HTTP Contract

- **`GET /api/status`** (`connect_timeout=0.15s`, `read_timeout=0.15s`):
  - Recognizes wand online via `wand_connected` / `pen_connected` / `connected` / `online` booleans or `transport in ("usb", "wifi", "bt", ...)`.
  - Optionally syncs `approve_all_commands` and `calibrated_quota_pct` + `calibrated_at_ts`.
- **`POST /api/state`** (`connect_timeout=0.15s`, `read_timeout=0.15s`):
  ```json
  {
    "status": "running | idle",
    "model": "gemini-4-carbon-high",
    "quota_pct": 84,
    "quota_label": "余量 84% · 今日 18 轮",
    "focus": "正在编辑 main.rs",
    "last_text": "...",
    "speak": ""
  }
  ```
- **`POST /api/approval`** (`connect_timeout=0.15s`, `read_timeout=45.0s` — invoked **only** on `PreToolUse` (`matcher: "run_command"`) when risky / `BypassSandbox: true` / `approve_all_commands` and `/api/status` confirms wand is online):
  - Safe sandboxed `run_command` (even when offline) -> outputs `{"decision": "allow"}` (zero popup)
  - Risky / `BypassSandbox: true` & wand online -> Request: `{"id": "toolu_01", "tool": "run_command", "summary": "...", "command": "...", "timeout": 45}`
    - Approve (`{"decision": "allow"}` via wand touchscreen `[批准]` / console) -> outputs `{"decision": "allow", "reason": "Approved via Vibe Coding Wand"}`
    - Reject (`{"decision": "deny"}` via wand touchscreen `[拒绝]` / console) -> outputs `{"decision": "deny", "reason": "Rejected via Vibe Coding Wand"}`
  - Risky / `BypassSandbox: true` & wand offline / timeout / exception -> outputs `{"decision": "ask"}` (safely delegates to Antigravity native confirmation UI; never emits `{}` on `PreToolUse` since Antigravity treats missing `decision` as hard deny)
