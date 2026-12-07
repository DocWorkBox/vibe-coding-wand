#!/usr/bin/env bash
set -euo pipefail

SERIAL=""
UNINSTALL_HOOK="false"
FROM_SOURCE="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --uninstall-hook)
      UNINSTALL_HOOK="true"
      shift
      ;;
    --from-source)
      FROM_SOURCE="true"
      shift
      ;;
    --serial)
      SERIAL="${2:-}"
      shift 2
      ;;
    *)
      if [[ -z "$SERIAL" ]]; then
        SERIAL="$1"
      fi
      shift
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
ADB_BIN="$REPO_ROOT/tools/platform-tools/adb"

if [[ ! -x "$ADB_BIN" ]]; then
  ADB_BIN="$(command -v adb || echo /opt/homebrew/bin/adb)"
fi
if [[ ! -x "$ADB_BIN" ]]; then
  echo "[FAIL] adb not found. Run bash ./scripts/check_adb.sh first." >&2
  exit 1
fi

if [[ -z "$SERIAL" ]]; then
  SERIAL="$("$ADB_BIN" devices | awk '/\tdevice$/{print $1; exit}')"
fi
if [[ -z "$SERIAL" ]]; then
  echo "[FAIL] No online TR205 device found." >&2
  exit 2
fi

if [[ "$UNINSTALL_HOOK" == "true" ]]; then
  echo "[flash_pen] Restoring 100% stock factory boot on $SERIAL ..."
  "$ADB_BIN" -s "$SERIAL" shell "rm -f /userdata/system/dicpen && sync && reboot"
  echo "[flash_pen] Done! Pen is rebooting into factory Sogou OS."
  exit 0
fi

PRE_DIR="$REPO_ROOT/prebuilt/aarch64-musl"
DAEMON_BIN="$PRE_DIR/vibewandd"
MOUSE_BIN="$PRE_DIR/penmoused"

if [[ "$FROM_SOURCE" == "true" ]]; then
  echo "[flash_pen] Building Rust pen-daemon & pen-mouse for aarch64-unknown-linux-musl ..."
  (cd "$REPO_ROOT/pen-daemon" && cargo build --release --target aarch64-unknown-linux-musl)
  DAEMON_BIN="$REPO_ROOT/pen-daemon/target/aarch64-unknown-linux-musl/release/vibewandd"
  (cd "$REPO_ROOT/pen-mouse" && cargo build --release --target aarch64-unknown-linux-musl)
  MOUSE_BIN="$REPO_ROOT/pen-mouse/target/aarch64-unknown-linux-musl/release/penmoused"
elif [[ -f "$PRE_DIR/SHA256SUMS.txt" ]]; then
  (
    cd "$PRE_DIR"
    if command -v shasum >/dev/null 2>&1; then
      shasum -a 256 -c SHA256SUMS.txt
    else
      sha256sum -c SHA256SUMS.txt
    fi
  )
  echo "[flash_pen] Prebuilt binaries SHA256 verified."
fi

echo "[flash_pen] Creating target directories on $SERIAL ..."
"$ADB_BIN" -s "$SERIAL" shell "mkdir -p /userdata/vibewand/assets /userdata/vibewand/logs /userdata/system"
"$ADB_BIN" -s "$SERIAL" shell "killall -q qmlscene penmoused vibewandd 2>/dev/null || true"
sleep 0.5

echo "[flash_pen] Pushing binaries, UI, scripts & assets ..."
"$ADB_BIN" -s "$SERIAL" push "$DAEMON_BIN" /userdata/vibewand/vibewandd.new
"$ADB_BIN" -s "$SERIAL" push "$MOUSE_BIN" /userdata/vibewand/penmoused.new
"$ADB_BIN" -s "$SERIAL" push "$REPO_ROOT/pen-ui/Main.qml" /userdata/vibewand/Main.qml
"$ADB_BIN" -s "$SERIAL" push "$REPO_ROOT/pen-ui/PetAvatar.qml" /userdata/vibewand/PetAvatar.qml

for asset in "$REPO_ROOT/pen-ui/assets/"*; do
  [[ -f "$asset" ]] || continue
  "$ADB_BIN" -s "$SERIAL" push "$asset" "/userdata/vibewand/assets/$(basename "$asset")" >/dev/null
done

for sc in bt_sp_init.sh wifi_setup.sh vibewand_ctl.sh; do
  "$ADB_BIN" -s "$SERIAL" push "$REPO_ROOT/pen-scripts/$sc" "/userdata/vibewand/$sc"
done
"$ADB_BIN" -s "$SERIAL" push "$REPO_ROOT/pen-scripts/config.json" /userdata/vibewand/config.json
"$ADB_BIN" -s "$SERIAL" push "$REPO_ROOT/pen-scripts/dicpen" /userdata/system/dicpen

echo "[flash_pen] Setting LF line endings, permissions & launching VibeWand HUD ..."
"$ADB_BIN" -s "$SERIAL" shell 'sed -i "s/\r$//" /userdata/system/dicpen /userdata/vibewand/*.sh /userdata/vibewand/config.json 2>/dev/null || true; mv /userdata/vibewand/vibewandd.new /userdata/vibewand/vibewandd; mv /userdata/vibewand/penmoused.new /userdata/vibewand/penmoused; chmod +x /userdata/system/dicpen /userdata/vibewand/vibewandd /userdata/vibewand/penmoused /userdata/vibewand/*.sh; sync; killall -q dicpen qmlscene vibewandd penmoused 2>/dev/null || true; nohup /userdata/system/dicpen >/userdata/vibewand/logs/boot_dicpen.log 2>&1 &'

sleep 3
echo "[flash_pen] Verifying pen daemons & QML log ..."
"$ADB_BIN" -s "$SERIAL" shell 'echo "vibewandd=$(pidof vibewandd)"; echo "qmlscene=$(pidof qmlscene)"; echo "penmoused=$(pidof penmoused)"; tail -n 12 /userdata/vibewand/logs/qmlscene.log 2>/dev/null'
