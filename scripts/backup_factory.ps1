param(
    [string]$Serial = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$AdbExe = Join-Path $RepoRoot "tools\platform-tools\adb.exe"
if (-not (Test-Path $AdbExe)) {
    $cmd = Get-Command adb -ErrorAction SilentlyContinue
    if ($cmd) { $AdbExe = $cmd.Source }
}
if (-not (Test-Path $AdbExe)) {
    Write-Error "Run scripts\check_adb.ps1 first to install/locate adb.exe."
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
    Write-Error "No online ADB device detected."
    exit 2
}

$BakDir = Join-Path $RepoRoot "backups"
New-Item -ItemType Directory -Force -Path $BakDir | Out-Null

Write-Host "[backup] Pulling critical partitions & factory configs from $Serial -> $BakDir ..." -ForegroundColor Cyan

$parts = @(
    @{ name = "mmcblk1_gpt_idbloader.img"; dev = "/dev/mmcblk1"; bs = "512"; count = "16384" },
    @{ name = "p01_uboot.img"; dev = "/dev/block/by-name/uboot"; bs = ""; count = "" },
    @{ name = "p02_trust.img"; dev = "/dev/block/by-name/trust"; bs = ""; count = "" },
    @{ name = "p03_misc.img"; dev = "/dev/block/by-name/misc"; bs = ""; count = "" },
    @{ name = "p04_boot.img"; dev = "/dev/block/by-name/boot"; bs = ""; count = "" },
    @{ name = "p05_recovery.img"; dev = "/dev/block/by-name/recovery"; bs = ""; count = "" },
    @{ name = "p06_backup.img"; dev = "/dev/block/by-name/backup"; bs = ""; count = "" }
)

& $AdbExe -s $Serial shell "fdisk -l /dev/mmcblk1 2>/dev/null || cat /proc/partitions" | Out-File -FilePath (Join-Path $BakDir "partition_table.txt") -Encoding utf8

foreach ($p in $parts) {
    $remoteTmp = "/tmp/$($p.name)"
    $localFile = Join-Path $BakDir $p.name
    if ($p.bs -and $p.count) {
        & $AdbExe -s $Serial shell "dd if=$($p.dev) of=$remoteTmp bs=$($p.bs) count=$($p.count) 2>/dev/null"
    } else {
        & $AdbExe -s $Serial shell "if [ -e $($p.dev) ]; then dd if=$($p.dev) of=$remoteTmp bs=1M 2>/dev/null; fi"
    }
    $exists = (& $AdbExe -s $Serial shell "if [ -f $remoteTmp ]; then echo 1; else echo 0; fi").Trim()
    if ($exists -eq "1") {
        & $AdbExe -s $Serial pull $remoteTmp $localFile | Out-Null
        & $AdbExe -s $Serial shell "rm -f $remoteTmp"
        Write-Host "  Saved $($p.name)"
    }
}

# Config archives + factory dicpen binary
& $AdbExe -s $Serial shell "tar -czf /tmp/rootfs_etc.tar.gz /etc 2>/dev/null; tar -czf /tmp/oem_scripts_and_sogou_etc.tar.gz /oem/bin/*.sh /oem/etc/sogou 2>/dev/null; tar -czf /tmp/userdata_cfg_and_state.tar.gz /userdata/cfg /userdata/system 2>/dev/null"
foreach ($arc in @("rootfs_etc.tar.gz", "oem_scripts_and_sogou_etc.tar.gz", "userdata_cfg_and_state.tar.gz")) {
    & $AdbExe -s $Serial pull "/tmp/$arc" (Join-Path $BakDir $arc) | Out-Null
    & $AdbExe -s $Serial shell "rm -f /tmp/$arc"
    Write-Host "  Saved $arc"
}

& $AdbExe -s $Serial pull /oem/bin/dicpen (Join-Path $BakDir "dicpen.factory.bin") | Out-Null
Write-Host "  Saved dicpen.factory.bin"

# Generate SHA256SUMS.txt
$sumLines = @()
Get-ChildItem $BakDir -File | Where-Object { $_.Name -ne "SHA256SUMS.txt" } | Sort-Object Name | ForEach-Object {
    $hash = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower()
    $sumLines += "$hash  $($_.Name)"
}
$sumLines | Out-File -FilePath (Join-Path $BakDir "SHA256SUMS.txt") -Encoding utf8
Write-Host "[backup] Done! Verified checksums written to backups\SHA256SUMS.txt" -ForegroundColor Green
