#!/usr/bin/env bash
set -euo pipefail

SERIAL="${1:-}"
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
  echo "[FAIL] No online ADB device detected." >&2
  exit 2
fi

BAK_DIR="$REPO_ROOT/backups"
mkdir -p "$BAK_DIR"

echo "[backup] Pulling critical partitions & factory configs from $SERIAL -> $BAK_DIR ..."

"$ADB_BIN" -s "$SERIAL" shell "fdisk -l /dev/mmcblk1 2>/dev/null || cat /proc/partitions" | tr -d '\r' > "$BAK_DIR/partition_table.txt"

pull_part() {
  local name="$1"
  local dev="$2"
  local bs="${3:-}"
  local count="${4:-}"
  local remote_tmp="/tmp/$name"
  if [[ -n "$bs" && -n "$count" ]]; then
    "$ADB_BIN" -s "$SERIAL" shell "dd if=$dev of=$remote_tmp bs=$bs count=$count 2>/dev/null"
  else
    "$ADB_BIN" -s "$SERIAL" shell "if [ -e $dev ]; then dd if=$dev of=$remote_tmp bs=1M 2>/dev/null; fi"
  fi
  local exists
  exists="$("$ADB_BIN" -s "$SERIAL" shell "if [ -f $remote_tmp ]; then echo 1; else echo 0; fi" | tr -d '\r\n')"
  if [[ "$exists" == "1" ]]; then
    "$ADB_BIN" -s "$SERIAL" pull "$remote_tmp" "$BAK_DIR/$name" >/dev/null
    "$ADB_BIN" -s "$SERIAL" shell "rm -f $remote_tmp"
    echo "  Saved $name"
  fi
}

pull_part "mmcblk1_gpt_idbloader.img" "/dev/mmcblk1" "512" "16384"
pull_part "p01_uboot.img" "/dev/block/by-name/uboot"
pull_part "p02_trust.img" "/dev/block/by-name/trust"
pull_part "p03_misc.img" "/dev/block/by-name/misc"
pull_part "p04_boot.img" "/dev/block/by-name/boot"
pull_part "p05_recovery.img" "/dev/block/by-name/recovery"
pull_part "p06_backup.img" "/dev/block/by-name/backup"

"$ADB_BIN" -s "$SERIAL" shell "tar -czf /tmp/rootfs_etc.tar.gz /etc 2>/dev/null; tar -czf /tmp/oem_scripts_and_sogou_etc.tar.gz /oem/bin/*.sh /oem/etc/sogou 2>/dev/null; tar -czf /tmp/userdata_cfg_and_state.tar.gz /userdata/cfg /userdata/system 2>/dev/null"
for arc in rootfs_etc.tar.gz oem_scripts_and_sogou_etc.tar.gz userdata_cfg_and_state.tar.gz; do
  "$ADB_BIN" -s "$SERIAL" pull "/tmp/$arc" "$BAK_DIR/$arc" >/dev/null
  "$ADB_BIN" -s "$SERIAL" shell "rm -f /tmp/$arc"
  echo "  Saved $arc"
done

"$ADB_BIN" -s "$SERIAL" pull /oem/bin/dicpen "$BAK_DIR/dicpen.factory.bin" >/dev/null
echo "  Saved dicpen.factory.bin"

(
  cd "$BAK_DIR"
  rm -f SHA256SUMS.txt
  if command -v shasum >/dev/null 2>&1; then
    shasum -a 256 $(ls -1 | grep -v '^SHA256SUMS\.txt$') > SHA256SUMS.txt
  else
    sha256sum $(ls -1 | grep -v '^SHA256SUMS\.txt$') > SHA256SUMS.txt
  fi
)

echo "[backup] Done! Verified checksums written to backups/SHA256SUMS.txt"
