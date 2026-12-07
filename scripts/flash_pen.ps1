param(
    [string]$Serial = "",
    [switch]$UninstallHook,
    [switch]$FromSource
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$AdbExe = Join-Path $RepoRoot "tools\platform-tools\adb.exe"
if (-not (Test-Path $AdbExe)) {
    $cmd = Get-Command adb -ErrorAction SilentlyContinue
    if ($cmd) { $AdbExe = $cmd.Source }
}
if (-not (Test-Path $AdbExe)) {
    Write-Error "adb.exe not found. Run .\scripts\check_adb.ps1 first."
    exit 1
}

if (-not $Serial) {
    $devLines = & $AdbExe devices
    foreach ($line in $devLines) {
        if ($line -match '^([^\s]+)\s+device\b') {
            $Serial = $Matches[1]
            break
        }
    }
}
if (-not $Serial) {
    Write-Error "No online TR205 device found."
    exit 2
}

if ($UninstallHook) {
    Write-Host "[flash_pen] Restoring 100% stock factory boot on $Serial ..." -ForegroundColor Yellow
    & $AdbExe -s $Serial shell "rm -f /userdata/system/dicpen && sync && reboot"
    Write-Host "[flash_pen] Done! Pen is rebooting into factory Sogou OS." -ForegroundColor Green
    exit 0
}

$PreDir = Join-Path $RepoRoot "prebuilt\aarch64-musl"
$DaemonBin = Join-Path $PreDir "vibewandd"
$MouseBin = Join-Path $PreDir "penmoused"

if ($FromSource) {
    Write-Host "[flash_pen] Building Rust pen-daemon & pen-mouse for aarch64-unknown-linux-musl ..." -ForegroundColor Cyan
    Push-Location (Join-Path $RepoRoot "pen-daemon")
    cargo build --release --target aarch64-unknown-linux-musl
    if ($LASTEXITCODE -ne 0) { Pop-Location; exit 3 }
    $DaemonBin = Join-Path (Get-Location) "target\aarch64-unknown-linux-musl\release\vibewandd"
    Pop-Location

    Push-Location (Join-Path $RepoRoot "pen-mouse")
    cargo build --release --target aarch64-unknown-linux-musl
    if ($LASTEXITCODE -ne 0) { Pop-Location; exit 3 }
    $MouseBin = Join-Path (Get-Location) "target\aarch64-unknown-linux-musl\release\penmoused"
    Pop-Location
} else {
    $sumFile = Join-Path $PreDir "SHA256SUMS.txt"
    if (Test-Path $sumFile) {
        foreach ($line in Get-Content $sumFile -Encoding UTF8) {
            if ($line -match '^([a-f0-9]{64})\s+(.+)$') {
                $expected = $Matches[1]
                $fname = $Matches[2].Trim()
                $actual = (Get-FileHash (Join-Path $PreDir $fname) -Algorithm SHA256).Hash.ToLower()
                if ($actual -ne $expected) {
                    Write-Error "SHA256 mismatch for prebuilt\$fname!"
                    exit 4
                }
            }
        }
        Write-Host "[flash_pen] Prebuilt binaries SHA256 verified." -ForegroundColor Green
    }
}

Write-Host "[flash_pen] Creating target directories on $Serial ..." -ForegroundColor Cyan
& $AdbExe -s $Serial shell "mkdir -p /userdata/vibewand/assets /userdata/vibewand/logs /userdata/system"

# Stop running VibeWand processes gently so binaries can be replaced atomically
& $AdbExe -s $Serial shell "killall -q qmlscene penmoused vibewandd 2>/dev/null || true"
Start-Sleep -Milliseconds 500

Write-Host "[flash_pen] Pushing binaries, UI, scripts & assets ..." -ForegroundColor Cyan
& $AdbExe -s $Serial push $DaemonBin /userdata/vibewand/vibewandd.new
& $AdbExe -s $Serial push $MouseBin /userdata/vibewand/penmoused.new
& $AdbExe -s $Serial push (Join-Path $RepoRoot "pen-ui\Main.qml") /userdata/vibewand/Main.qml
& $AdbExe -s $Serial push (Join-Path $RepoRoot "pen-ui\PetAvatar.qml") /userdata/vibewand/PetAvatar.qml

Get-ChildItem (Join-Path $RepoRoot "pen-ui\assets") -File | ForEach-Object {
    & $AdbExe -s $Serial push $_.FullName "/userdata/vibewand/assets/$($_.Name)" | Out-Null
}

foreach ($sc in @("bt_sp_init.sh", "wifi_setup.sh", "vibewand_ctl.sh")) {
    & $AdbExe -s $Serial push (Join-Path $RepoRoot "pen-scripts\$sc") "/userdata/vibewand/$sc"
}
& $AdbExe -s $Serial push (Join-Path $RepoRoot "pen-scripts\config.json") /userdata/vibewand/config.json
& $AdbExe -s $Serial push (Join-Path $RepoRoot "pen-scripts\dicpen") /userdata/system/dicpen

Write-Host "[flash_pen] Setting LF line endings, permissions & launching VibeWand HUD ..." -ForegroundColor Cyan
$setupCmd = 'sed -i "s/\r$//" /userdata/system/dicpen /userdata/vibewand/*.sh /userdata/vibewand/config.json 2>/dev/null || true; ' +
    'mv /userdata/vibewand/vibewandd.new /userdata/vibewand/vibewandd; ' +
    'mv /userdata/vibewand/penmoused.new /userdata/vibewand/penmoused; ' +
    'chmod +x /userdata/system/dicpen /userdata/vibewand/vibewandd /userdata/vibewand/penmoused /userdata/vibewand/*.sh; ' +
    'sync; ' +
    'killall -q dicpen qmlscene vibewandd penmoused 2>/dev/null || true; ' +
    'nohup /userdata/system/dicpen >/userdata/vibewand/logs/boot_dicpen.log 2>&1 &'
& $AdbExe -s $Serial shell $setupCmd

Start-Sleep -Seconds 3
Write-Host "[flash_pen] Verifying pen daemons & QML log ..." -ForegroundColor Cyan
& $AdbExe -s $Serial shell 'echo "vibewandd=$(pidof vibewandd)"; echo "qmlscene=$(pidof qmlscene)"; echo "penmoused=$(pidof penmoused)"; tail -n 12 /userdata/vibewand/logs/qmlscene.log 2>/dev/null'
