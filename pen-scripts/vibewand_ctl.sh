#!/bin/sh
# /userdata/vibewand/vibewand_ctl.sh — Runtime Control & Diagnostics CLI for Vibe Coding Wand
# Usage: vibewand_ctl.sh {status|to-stock|to-wand|restart|uninstall}

export PATH=/usr/sbin:/usr/bin:/sbin:/bin:/oem/bin

CMD="${1:-status}"

case "${CMD}" in
    status)
        echo "=== Vibe Coding Wand Status ==="
        echo "Hook installed : $([ -f /userdata/system/dicpen ] && echo YES || echo NO)"
        echo "Battery        : $(cat /sys/class/power_supply/battery/capacity 2>/dev/null || echo '?')%"
        echo "Wi-Fi (wlan0)  : $(ifconfig wlan0 2>/dev/null | grep 'inet ' | awk '{print $2}' || echo 'disconnected')"
        echo "BT BD_ADDR     : $(cat /tmp/vibewand_bt.mac 2>/dev/null || echo 'initializing')"
        echo "Discovered PC  : $(cat /tmp/vibewand_host.ip 2>/dev/null || echo 'none')"
        echo "Processes      :"
        ps -ef 2>/dev/null | grep -E "vibewandd|qmlscene|penmoused|dicpen|sgxserver" | grep -v grep
        ;;
    to-stock)
        echo "1" >/tmp/vibewand_cmd_stock
        echo "[ctl] Triggered switch to Stock Sogou Dicpen."
        ;;
    to-wand)
        echo "1" >/tmp/vibewand_cmd_wand
        echo "[ctl] Triggered switch back to Vibe Coding Wand."
        ;;
    restart)
        killall -q qmlscene vibewandd penmoused 2>/dev/null || true
        echo "[ctl] Restarted VibeWand daemon & QML UI."
        ;;
    uninstall)
        rm -f /userdata/system/dicpen
        echo "1" >/tmp/vibewand_cmd_stock
        echo "[ctl] Removed /userdata/system/dicpen hook. Reboot or kill wrapper to run pure stock."
        ;;
    *)
        echo "Usage: $0 {status|to-stock|to-wand|restart|uninstall}"
        exit 1
        ;;
esac
