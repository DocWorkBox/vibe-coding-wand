param(
    [switch]$SkipModelDownload,
    [switch]$SkipPluginDeploy
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

function Find-PythonExe {
    if ($env:VIBEWAND_PYTHON -and (Test-Path $env:VIBEWAND_PYTHON)) { return $env:VIBEWAND_PYTHON }
    $localPy = Join-Path $env:LOCALAPPDATA "Programs\Python"
    foreach ($ver in @("Python312", "Python311", "Python313", "Python310")) {
        $cand = Join-Path $localPy "$ver\python.exe"
        if (Test-Path $cand) { return $cand }
    }
    $cmd = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    throw "Python 3.10+ not found. Please install Python 3.12 first."
}

$PyExe = Find-PythonExe
$PywExe = Join-Path (Split-Path $PyExe -Parent) "pythonw.exe"
if (-not (Test-Path $PywExe)) { $PywExe = $PyExe }

Write-Host "[install_pc] Python: $PyExe" -ForegroundColor Cyan

# 1. Install Python dependencies for Host Bridge
Write-Host "[install_pc] Installing Host Bridge Python packages ..." -ForegroundColor Cyan
& $PyExe -X utf8 -u -m pip install -r (Join-Path $RepoRoot "host-bridge\requirements.txt")
if ($LASTEXITCODE -ne 0) { throw "pip install failed" }

# 2. Download SenseVoice INT8 ONNX model if absent
$ModelDir = Join-Path $RepoRoot "host-bridge\models\sensevoice"
$OnnxPath = Join-Path $ModelDir "model.int8.onnx"
if (-not $SkipModelDownload -and -not (Test-Path $OnnxPath)) {
    Write-Host "[install_pc] Downloading SenseVoiceSmall offline ASR archive (~1 GB download; extracted INT8 weights ~228 MB)..." -ForegroundColor Cyan
    New-Item -ItemType Directory -Force -Path $ModelDir | Out-Null
    $url = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2"
    $arcPath = Join-Path $ModelDir "sensevoice.tar.bz2"
    Invoke-WebRequest -Uri $url -OutFile $arcPath -UseBasicParsing
    tar -xjf $arcPath -C $ModelDir
    $extracted = Join-Path $ModelDir "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
    if (Test-Path $extracted) {
        Copy-Item -Path (Join-Path $extracted "*") -Destination $ModelDir -Force -Recurse
        Remove-Item -Path $extracted -Recurse -Force -ErrorAction SilentlyContinue
    }
    Remove-Item -Path $arcPath -Force -ErrorAction SilentlyContinue
}

# 3. Create user-local host-bridge/config.json if absent
$CfgPath = Join-Path $RepoRoot "host-bridge\config.json"
if (-not (Test-Path $CfgPath)) {
    Copy-Item -Path (Join-Path $RepoRoot "host-bridge\config.example.json") -Destination $CfgPath
    Write-Host "[install_pc] Initialized host-bridge\config.json" -ForegroundColor Green
}

# 4. Generate silent START_VIBE_WAND.bat for current path
$BatContent = "@echo off`r`nset PYTHONUTF8=1`r`nset PYTHONIOENCODING=utf-8`r`nstart `"`" /B `"$PywExe`" -X utf8 -u `"$RepoRoot\host-bridge\main.py`" --with-sogou-revival`r`n"
$BatContent | Out-File -FilePath (Join-Path $RepoRoot "START_VIBE_WAND.bat") -Encoding ascii

# 5. Build & deploy Antigravity MCP App Plugin (`vibe-coding-wand`)
$PluginSrc = Join-Path $RepoRoot "agy-plugin"
$env:VIBEWAND_PYTHON = $PyExe
Push-Location $PluginSrc
try {
    if (-not (Test-Path (Join-Path $PluginSrc "node_modules"))) {
        Write-Host "[install_pc] Installing Node dependencies in agy-plugin ..." -ForegroundColor Cyan
        npm install
        if ($LASTEXITCODE -ne 0) { throw "npm install failed" }
    }
    Write-Host "[install_pc] Building Antigravity sidebar plugin ..." -ForegroundColor Cyan
    npm run build
    if ($LASTEXITCODE -ne 0) { throw "npm run build failed" }

    node scripts/self_test.mjs
    if ($LASTEXITCODE -ne 0) { throw "self_test.mjs failed" }

    if (-not $SkipPluginDeploy) {
        $InstallDir = Join-Path $env:USERPROFILE ".gemini\config\plugins\vibe-coding-wand"
        New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
        Copy-Item -Path (Join-Path $PluginSrc "plugin-dist\*") -Destination $InstallDir -Recurse -Force
        Write-Host "[install_pc] Plugin deployed to $InstallDir" -ForegroundColor Green
    }
} finally {
    Pop-Location
}

Write-Host "[install_pc] PC installation complete! Next: reload plugins in Antigravity and run .\scripts\verify_e2e.ps1" -ForegroundColor Green
