#!/bin/sh
# /userdata/vibewand/bt_sp_init.sh — Broadcom BCM4343A1 + BlueZ 4.101 SPP Init (Wi-Fi Coexistence Safe)
# IMPORTANT:
#   1. Never touches `wlan0`!
#   2. TR205 runs BlueZ 4.101 which does NOT accept `--compat`!
#   3. `bluetoothd` resets adapter name to `rk3326_64-0`, so `hciconfig` & `sdptool` MUST run AFTER `bluetoothd` starts.

export PATH=/usr/sbin:/usr/bin:/sbin:/bin

VW_DIR=/userdata/vibewand
BDADDR_FILE=${VW_DIR}/bt_bdaddr
mkdir -p "${VW_DIR}"

get_stable_bdaddr() {
    if [ -f "${BDADDR_FILE}" ]; then
        cat "${BDADDR_FILE}"
        return
    fi
    if [ -f /sys/class/net/wlan0/address ]; then
        WLAN_MAC=$(cat /sys/class/net/wlan0/address | tr 'a-f' 'A-F')
        PREFIX=$(echo "${WLAN_MAC}" | cut -d: -f1-5)
        LAST_HEX=$(echo "${WLAN_MAC}" | cut -d: -f6)
        LAST_DEC=$((0x${LAST_HEX} ^ 1))
        BT_MAC=$(printf "%s:%02X" "${PREFIX}" "${LAST_DEC}")
        echo "${BT_MAC}" >"${BDADDR_FILE}"
        echo "${BT_MAC}"
        return
    fi
    echo ""
}

HCD_PATH="/system/etc/firmware/BCM4343A1.hcd"
if [ ! -f "${HCD_PATH}" ] && [ -f "/etc/firmware/BCM4343A1.hcd" ]; then
    HCD_PATH="/etc/firmware/BCM4343A1.hcd"
fi

if ! hciconfig hci0 >/dev/null 2>&1; then
    echo "[bt] Initializing BCM4343A1 over /dev/ttyS1 (preserving wlan0)..."
    if [ -w /sys/class/rfkill/rfkill0/state ]; then
        echo 0 >/sys/class/rfkill/rfkill0/state
        sleep 1
        echo 1 >/sys/class/rfkill/rfkill0/state
        sleep 1
    fi

    killall -q brcm_patchram_plus1 2>/dev/null || true
    BT_MAC=$(get_stable_bdaddr)
    if [ -n "${BT_MAC}" ]; then
        brcm_patchram_plus1 --bd_addr "${BT_MAC}" --enable_hci --no2bytes \
            --use_baudrate_for_download --tosleep 200000 --baudrate 1500000 \
            --patchram "${HCD_PATH}" /dev/ttyS1 >/tmp/brcm_patchram.log 2>&1 &
    else
        brcm_patchram_plus1 --bd_addr_rand --enable_hci --no2bytes \
            --use_baudrate_for_download --tosleep 200000 --baudrate 1500000 \
            --patchram "${HCD_PATH}" /dev/ttyS1 >/tmp/brcm_patchram.log 2>&1 &
    fi

    i=0
    while [ $i -lt 16 ]; do
        if hciconfig hci0 >/dev/null 2>&1; then
            break
        fi
        sleep 0.5
        i=$((i + 1))
    done
fi

if hciconfig hci0 >/dev/null 2>&1; then
    # Start BlueZ 4.101 bluetoothd WITHOUT `--compat` (unsupported in 4.101)
    if ! pidof bluetoothd >/dev/null 2>&1; then
        if [ -x /usr/sbin/bluetoothd ]; then
            /usr/sbin/bluetoothd >/tmp/bluetoothd.log 2>&1 &
            sleep 1
        elif command -v bluetoothd >/dev/null 2>&1; then
            bluetoothd >/tmp/bluetoothd.log 2>&1 &
            sleep 1
        fi
    fi

    # Apply adapter config AFTER bluetoothd starts so name isn't overwritten to rk3326_64-0
    hciconfig hci0 up || true
    hciconfig hci0 name "VibeCodingWand-TR205" 2>/dev/null || true
    hciconfig hci0 class 0x000100 2>/dev/null || true
    hciconfig hci0 sspmode 1 2>/dev/null || true
    hciconfig hci0 piscan || true

    if command -v sdptool >/dev/null 2>&1; then
        sdptool add --channel=1 SP 2>/dev/null || sdptool add SP 2>/dev/null || true
    fi

    ACTUAL_MAC=$(hciconfig hci0 | grep "BD Address:" | awk '{print $3}')
    echo "${ACTUAL_MAC}" >/tmp/vibewand_bt.mac
    echo "[bt] BlueZ 4.101 ready: hci0 UP, name=VibeCodingWand-TR205, SPP ch 1, BD_ADDR=${ACTUAL_MAC}"
else
    echo "[bt] WARNING: hci0 failed to register"
fi
