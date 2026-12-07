#!/usr/bin/env bash
set -euo pipefail

SERIAL="${1:-}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
TOOLS_DIR="$REPO_ROOT/tools"
ADB_BIN="$TOOLS_DIR/platform-tools/adb"

find_adb() {
  if [[ -x "$ADB_BIN" ]]; then
    echo "$ADB_BIN"
    return 0
  fi
  if command -v adb >/dev/null 2>&1; then
    command -v adb
    return 0
  fi
  for cand in /opt/homebrew/bin/adb /usr/local/bin/adb; do
    if [[ -x "$cand" ]]; then
      echo "$cand"
      return 0
    fi
  done
  return 1
}

if ! RESOLVED_ADB="$(find_adb)"; then
  OS_NAME="$(uname -s)"
  if [[ "$OS_NAME" == "Darwin" ]]; then
    echo "[check_adb] Local adb not found. Downloading official Google Android platform-tools for macOS..." >&2
    mkdir -p "$TOOLS_DIR"
    ZIP_PATH="$TOOLS_DIR/platform-tools-latest-darwin.zip"
    curl -fL "https://dl.google.com/android/repository/platform-tools-latest-darwin.zip" -o "$ZIP_PATH"
    unzip -q -o "$ZIP_PATH" -d "$TOOLS_DIR"
    rm -f "$ZIP_PATH"
    chmod +x "$ADB_BIN"
    RESOLVED_ADB="$ADB_BIN"
  else
    echo "[FAIL] adb not found. Please install android-platform-tools or place adb in tools/platform-tools/." >&2
    exit 1
  fi
fi

echo "[check_adb] Using ADB: $RESOLVED_ADB"
"$RESOLVED_ADB" start-server >/dev/null 2>&1 || true

DEV_LINES="$("$RESOLVED_ADB" devices -l)"
printf '%s\n' "$DEV_LINES"

ONLINE_SERIALS=()
while IFS= read -r line; do
  if [[ "$line" =~ ^([^[:space:]]+)[[:space:]]+device([[:space:]]|$) ]]; then
    ONLINE_SERIALS+=("${BASH_REMATCH[1]}")
  fi
done <<< "$DEV_LINES"

if [[ ${#ONLINE_SERIALS[@]} -eq 0 ]]; then
  echo "[FAIL] No authorized TR205 device found via ADB." >&2
  if [[ "$(uname -s)" == "Darwin" ]] && command -v ioreg >/dev/null 2>&1; then
    USB_DUMP="$(ioreg -p IOUSB -l 2>/dev/null || true)"
    if grep -qiE "0x2207|8711" <<< "$USB_DUMP"; then
      echo "[HINT] Detected Rockchip USB device (VID_2207)." >&2
      echo "       If the pen is still in MTP mode (PID 0x0001), open on pen:" >&2
      echo "       设置 -> 关于本机 -> 连续快速点击「序列号」 -> 输入通用工程密码 741258963 -> 开启 ADB (PID 0x0011)." >&2
    fi
  fi
  echo "See docs/ADB_UNLOCK_GUIDE.md for full instructions." >&2
  exit 2
fi

if [[ -z "$SERIAL" ]]; then
  SERIAL="${ONLINE_SERIALS[0]}"
fi

echo "[check_adb] Probing device $SERIAL ..."
ARCH="$("$RESOLVED_ADB" -s "$SERIAL" shell "uname -m" | tr -d '\r\n')"
HOOK_CHECK="$("$RESOLVED_ADB" -s "$SERIAL" shell "grep -c '/userdata/system/dicpen' /oem/bin/sg_launch.sh 2>/dev/null || echo 0" | tr -d '\r\n')"
BT_MAC="$("$RESOLVED_ADB" -s "$SERIAL" shell "cat /tmp/vibewand_bt.mac 2>/dev/null || hciconfig hci0 2>/dev/null | grep 'BD Address' | awk '{print \$3}' || true" | tr -d '\r\n')"

OK_BOOL="false"
HOOK_BOOL="false"
if [[ "$HOOK_CHECK" =~ ^[0-9]+$ ]] && [[ "$HOOK_CHECK" -gt 0 ]]; then
  HOOK_BOOL="true"
fi
if [[ "$ARCH" == "aarch64" ]] && [[ "$HOOK_BOOL" == "true" ]]; then
  OK_BOOL="true"
fi

cat <<EOF
{
  "ok": $OK_BOOL,
  "adb_exe": "$RESOLVED_ADB",
  "serial": "$SERIAL",
  "arch": "$ARCH",
  "sg_launch_hook_present": $HOOK_BOOL,
  "bt_mac": "$BT_MAC"
}
EOF
