#!/bin/sh
# /userdata/vibewand/wifi_setup.sh — One-command LAN Wi-Fi Provisioning Helper for TR205
# Usage: sh /userdata/vibewand/wifi_setup.sh "<SSID>" "<PASSWORD>" [OPTIONAL_HOST_IP]

set -e
export PATH=/usr/sbin:/usr/bin:/sbin:/bin

SSID="$1"
PASS="$2"
HOST_IP="$3"

if [ -z "${SSID}" ]; then
    echo "Usage: $0 <WIFI_SSID> [WIFI_PASSWORD] [OPTIONAL_HOST_IP]"
    exit 1
fi

mkdir -p /userdata/cfg /userdata/vibewand
CONF=/userdata/cfg/wpa_supplicant.conf

# Escape double quotes and backslashes safely
ESC_SSID=$(printf '%s' "${SSID}" | sed 's/\\/\\\\/g; s/"/\\"/g')
ESC_PASS=$(printf '%s' "${PASS}" | sed 's/\\/\\\\/g; s/"/\\"/g')

if [ -z "${PASS}" ]; then
    cat >"${CONF}" <<EOF
ctrl_interface=/var/run/wpa_supplicant
ap_scan=1
update_config=1

network={
    ssid="${ESC_SSID}"
    key_mgmt=NONE
    scan_ssid=1
}
EOF
else
    cat >"${CONF}" <<EOF
ctrl_interface=/var/run/wpa_supplicant
ap_scan=1
update_config=1

network={
    ssid="${ESC_SSID}"
    psk="${ESC_PASS}"
    scan_ssid=1
}
EOF
fi
chmod 600 "${CONF}"

if [ -n "${HOST_IP}" ]; then
    cat >/userdata/vibewand/config.json <<EOF
{
  "host_ips": ["${HOST_IP}"],
  "port": 8766
}
EOF
    echo "[wifi] Updated /userdata/vibewand/config.json with host IP ${HOST_IP}"
fi

echo "[wifi] Connecting wlan0 to SSID: ${SSID} ..."
ifconfig wlan0 up 2>/dev/null || ip link set wlan0 up 2>/dev/null || true
wpa_cli -i wlan0 disconnect >/dev/null 2>&1 || true
killall -q wpa_supplicant 2>/dev/null || true
sleep 0.5

wpa_supplicant -B -i wlan0 -c "${CONF}"

# Wait up to 10s for WPA COMPLETED state
i=0
while [ $i -lt 20 ]; do
    STATE=$(wpa_cli -i wlan0 status 2>/dev/null | grep "^wpa_state=" | cut -d= -f2)
    if [ "${STATE}" = "COMPLETED" ]; then
        break
    fi
    sleep 0.5
    i=$((i + 1))
done

echo "[wifi] Requesting DHCP lease on wlan0..."
killall -q udhcpc 2>/dev/null || true
udhcpc -i wlan0 -n -q -t 8 || dhcpcd wlan0 || true

IP_INFO=$(ifconfig wlan0 2>/dev/null | grep "inet " || ip addr show wlan0 2>/dev/null | grep "inet ")
echo "[wifi] Connected! ${IP_INFO}"
echo "[wifi] vibewandd will auto-discover PC host via UDP :8767 or /userdata/vibewand/config.json."
