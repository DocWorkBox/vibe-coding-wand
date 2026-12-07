@echo off
chcp 65001 >nul
setlocal
set PYTHONUTF8=1

cd /d "%~dp0"
echo ==============================================================
echo   Vibe Coding Wand - Windows Host Bridge ^& Sogou Revival
echo   HTTP Console : http://127.0.0.1:8765
echo   Pen NDJSON   : TCP 0.0.0.0:8766 ^| UDP Discovery :8767
echo   Optical Mouse: UDP 0.0.0.0:8768 ^| Bluetooth RFCOMM Ch 1
echo ==============================================================

echo [1/1] Starting Host Bridge daemon (it auto-manages `adb reverse` incl. port-conflict relocation)...
python -X utf8 -u main.py --with-sogou-revival --open-browser %*
endlocal
