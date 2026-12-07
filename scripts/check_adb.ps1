param(
    [string]$Serial = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$ToolsDir = Join-Path $RepoRoot "tools"
$AdbExe = Join-Path $ToolsDir "platform-tools\adb.exe"

if (-not (Test-Path $AdbExe)) {
    $cmd = Get-Command adb -ErrorAction SilentlyContinue
    if ($cmd) {
        $AdbExe = $cmd.Source
    }
}

if (-not (Test-Path $AdbExe)) {
    Write-Host "[check_adb] Local platform-tools not found. Downloading official Google Android platform-tools..." -ForegroundColor Yellow
    New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null
    $zipPath = Join-Path $ToolsDir "platform-tools-latest-windows.zip"
    Invoke-WebRequest -Uri "https://dl.google.com/android/repository/platform-tools-latest-windows.zip" -OutFile $zipPath -UseBasicParsing
    Expand-Archive -Path $zipPath -DestinationPath $ToolsDir -Force
    Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
    $AdbExe = Join-Path $ToolsDir "platform-tools\adb.exe"
}

if (-not (Test-Path $AdbExe)) {
    Write-Error "adb.exe still missing at $AdbExe"
    exit 1
}

Write-Host "[check_adb] Using ADB: $AdbExe" -ForegroundColor Cyan
& $AdbExe start-server | Out-Null
$devLines = & $AdbExe devices -l
$devLines | ForEach-Object { Write-Host $_ }

$onlineSerials = @()
foreach ($line in $devLines) {
    if ($line -match '^([^\s]+)\s+device\b') {
        $onlineSerials += $Matches[1]
    }
}

if ($onlineSerials.Count -eq 0) {
    Write-Host "[FAIL] No authorized TR205 device found via ADB." -ForegroundColor Red
    Write-Host "Please follow docs\ADB_UNLOCK_GUIDE.md to enable ADB on the pen and verify Windows USB driver." -ForegroundColor Yellow
    exit 2
}

if (-not $Serial) {
    $Serial = $onlineSerials[0]
}

Write-Host "[check_adb] Probing device $Serial ..." -ForegroundColor Cyan
$arch = (& $AdbExe -s $Serial shell "uname -m").Trim()
$hookCheck = (& $AdbExe -s $Serial shell "grep -c '/userdata/system/dicpen' /oem/bin/sg_launch.sh 2>/dev/null || echo 0").Trim()
$btMac = (& $AdbExe -s $Serial shell "cat /tmp/vibewand_bt.mac 2>/dev/null || hciconfig hci0 2>/dev/null | grep 'BD Address' | awk '{print \$3}' || true").Trim()

[PSCustomObject]@{
    ok = ($arch -eq "aarch64" -and [int]$hookCheck -gt 0)
    adb_exe = $AdbExe
    serial = $Serial
    arch = $arch
    sg_launch_hook_present = ([int]$hookCheck -gt 0)
    bt_mac = $btMac
} | ConvertTo-Json -Depth 3
