#!/usr/bin/env bash
set -euo pipefail

BRIDGE_URL="${1:-http://127.0.0.1:8765}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
PY_EXE="${VIBEWAND_PYTHON:-$(command -v python3 || command -v python)}"

echo "=== 1. macOS / POSIX Display & Desktop Context Check ==="
if [[ "$(uname -s)" == "Darwin" ]] && command -v system_profiler >/dev/null 2>&1; then
  system_profiler SPDisplaysDataType 2>/dev/null | grep -E "Resolution:|Retina|Main Display" || true
fi
if [[ "$(uname -s)" == "Darwin" ]]; then
  "$PY_EXE" -X utf8 -u -c "
import ctypes
lib = ctypes.cdll.LoadLibrary('/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices')
lib.AXIsProcessTrusted.restype = ctypes.c_bool
print('AXIsProcessTrusted:', bool(lib.AXIsProcessTrusted()), '(note: sandboxed agent shells may report False even when Antigravity is trusted)')
" || true
fi
"$PY_EXE" -X utf8 -u -c "import sys; sys.path.insert(0, '$REPO_ROOT/host-bridge'); import win_input; print(win_input.get_desktop_info())"

echo "=== 2. Antigravity LS Sync Test ==="
"$PY_EXE" -X utf8 -u "$REPO_ROOT/host-bridge/sync_agy_ls.py" --if-changed || true

echo "=== 3. Host Bridge & TR205 Live Status ==="
"$PY_EXE" -X utf8 -u -c "
import json, sys, urllib.request
url = '$BRIDGE_URL/api/status'
try:
    with urllib.request.urlopen(url, timeout=3) as resp:
        st = json.loads(resp.read().decode('utf-8'))
    out = {
        'bridge_online': True,
        'connected': st.get('connected'),
        'transport': st.get('transport'),
        'battery': st.get('battery'),
        'asr_backend': st.get('asr_backend'),
        'desktop': st.get('desktop_name'),
        'desktop_isolated': st.get('desktop_isolated'),
        'ls_stale': st.get('ls_stale'),
        'quota_label': (st.get('quota') or {}).get('quota_label'),
        'conversations_count': len(st.get('conversations') or []),
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
except Exception as exc:
    print(f'[WARN] Host Bridge not listening on $BRIDGE_URL yet ({exc}). Launch START_VIBE_WAND.command or start from Antigravity sidebar.')
    sys.exit(1)
"
