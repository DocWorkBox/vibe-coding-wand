param(
    [string]$BridgeUrl = "http://127.0.0.1:8765"
)

$ErrorActionPreference = "Continue"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

Write-Host "=== 1. Multi-Resolution / DPI Awareness Check ===" -ForegroundColor Cyan
$PyExe = if ($env:VIBEWAND_PYTHON -and (Test-Path $env:VIBEWAND_PYTHON)) { $env:VIBEWAND_PYTHON } else { "python" }
& $PyExe -X utf8 -u -c "import sys; sys.path.insert(0, r'$RepoRoot\host-bridge'); import win_input; d = win_input.get_desktop_info(); w = win_input.user32.GetSystemMetrics(0); h = win_input.user32.GetSystemMetrics(1); print({'physical_resolution': f'{w}x{h}', 'desktop': d.get('desktop'), 'interactive_desktop': d.get('interactive_desktop')})"

Write-Host "=== 2. Antigravity LS Sync Test ===" -ForegroundColor Cyan
& $PyExe -X utf8 -u (Join-Path $RepoRoot "host-bridge\sync_agy_ls.py") --if-changed

Write-Host "=== 3. Host Bridge & TR205 Live Status ===" -ForegroundColor Cyan
try {
    $st = Invoke-RestMethod -Uri "$BridgeUrl/api/status" -TimeoutSec 3
    [PSCustomObject]@{
        bridge_online = $true
        connected = $st.connected
        transport = $st.transport
        battery = $st.battery
        asr_backend = $st.asr_backend
        desktop_isolated = $st.desktop_isolated
        ls_stale = $st.ls_stale
        quota_label = $st.quota.quota_label
        conversations_count = @($st.conversations).Count
    } | ConvertTo-Json -Depth 3
} catch {
    Write-Host "[WARN] Host Bridge not listening on $BridgeUrl yet. Start it from Antigravity sidebar or START_VIBE_WAND.bat." -ForegroundColor Yellow
    exit 1
}
