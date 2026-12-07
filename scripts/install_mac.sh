#!/usr/bin/env bash
set -euo pipefail

SKIP_MODEL_DOWNLOAD="false"
SKIP_PLUGIN_DEPLOY="false"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-model-download)
      SKIP_MODEL_DOWNLOAD="true"
      shift
      ;;
    --skip-plugin-deploy)
      SKIP_PLUGIN_DEPLOY="true"
      shift
      ;;
    *)
      shift
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

find_python() {
  if [[ -n "${VIBEWAND_PYTHON:-}" ]] && [[ -x "$VIBEWAND_PYTHON" ]]; then
    echo "$VIBEWAND_PYTHON"
    return 0
  fi
  for cand in python3.12 python3.11 python3.10 python3 \
    /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 /opt/homebrew/bin/python3; do
    if command -v "$cand" >/dev/null 2>&1; then
      local exe
      exe="$(command -v "$cand")"
      if "$exe" -c "import sys; assert sys.version_info >= (3, 10)" >/dev/null 2>&1; then
        echo "$exe"
        return 0
      fi
    fi
  done
  return 1
}

if ! PY_EXE="$(find_python)"; then
  echo "[FAIL] Python 3.10+ not found. On macOS: brew install python@3.12" >&2
  exit 1
fi
if ! command -v node >/dev/null 2>&1; then
  echo "[FAIL] Node.js 18+ not found. On macOS: brew install node" >&2
  exit 1
fi

echo "[install_mac] Python: $PY_EXE"
echo "[install_mac] Node: $(command -v node) ($(node -v))"

echo "[install_mac] Installing Host Bridge Python packages ..."
"$PY_EXE" -X utf8 -u -m pip install -r "$REPO_ROOT/host-bridge/requirements.txt"

MODEL_DIR="$REPO_ROOT/host-bridge/models/sensevoice"
ONNX_PATH="$MODEL_DIR/model.int8.onnx"
if [[ "$SKIP_MODEL_DOWNLOAD" == "false" ]] && [[ ! -f "$ONNX_PATH" ]]; then
  echo "[install_mac] Downloading SenseVoiceSmall offline ASR archive (~1 GB download; extracted INT8 weights ~228 MB)..."
  mkdir -p "$MODEL_DIR"
  ARC_PATH="$MODEL_DIR/sensevoice.tar.bz2"
  URL="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2"
  curl -fL "$URL" -o "$ARC_PATH"
  tar -xjf "$ARC_PATH" -C "$MODEL_DIR"
  EXTRACTED="$MODEL_DIR/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
  if [[ -d "$EXTRACTED" ]]; then
    cp -R "$EXTRACTED/"* "$MODEL_DIR/"
    rm -rf "$EXTRACTED"
  fi
  rm -f "$ARC_PATH"
fi

CFG_PATH="$REPO_ROOT/host-bridge/config.json"
if [[ ! -f "$CFG_PATH" ]]; then
  cp "$REPO_ROOT/host-bridge/config.example.json" "$CFG_PATH"
  echo "[install_mac] Initialized host-bridge/config.json"
fi

CMD_FILE="$REPO_ROOT/START_VIBE_WAND.command"
cat > "$CMD_FILE" <<EOF
#!/usr/bin/env bash
cd "$REPO_ROOT/host-bridge" || exit 1
export PYTHONUTF8=1
export PYTHONIOENCODING=utf-8
nohup "$PY_EXE" -X utf8 -u "$REPO_ROOT/host-bridge/main.py" --with-sogou-revival >/tmp/vibewand_host.log 2>&1 &
echo "Vibe Coding Wand Host Bridge started (PID \$!). Log: /tmp/vibewand_host.log"
EOF
chmod +x "$CMD_FILE"
echo "[install_mac] Created launcher: $CMD_FILE"

PLUGIN_SRC="$REPO_ROOT/agy-plugin"
export VIBEWAND_PYTHON="$PY_EXE"
(
  cd "$PLUGIN_SRC"
  if [[ ! -d "$PLUGIN_SRC/node_modules" ]]; then
    echo "[install_mac] Installing Node dependencies in agy-plugin ..."
    npm install
  fi
  echo "[install_mac] Building Antigravity sidebar plugin ..."
  npm run build
  node scripts/self_test.mjs
)

if [[ "$SKIP_PLUGIN_DEPLOY" == "false" ]]; then
  INSTALL_DIR="$HOME/.gemini/config/plugins/vibe-coding-wand"
  mkdir -p "$INSTALL_DIR"
  cp -R "$PLUGIN_SRC/plugin-dist/"* "$INSTALL_DIR/"
  echo "[install_mac] Plugin deployed to $INSTALL_DIR"
fi

cat <<'NOTE'

[install_mac] macOS setup complete!
IMPORTANT: To let Vibe Coding Wand paste voice input and control the cursor on macOS:
  Open「系统设置 -> 隐私与安全性 -> 辅助功能 (Accessibility)」
  (macOS 27+ has renamed this pane to「设备控制和数据访问 (Device Control and Data Access)」)
  Shortcut command (works across macOS versions):
    open "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"

  Only add the SINGLE parent launcher app you use to start Host Bridge:
  - If launching from Antigravity sidebar (recommended): click '+' at the bottom-left
    and select the exact running /Applications/Antigravity.app (watch out for duplicate
    variants like 'Antigravity 中文.app'). Its Python child inherits permission automatically.
  - If launching from Terminal / iTerm2 / START_VIBE_WAND.command: add that terminal app instead.
  Note: On macOS 27+, child-process prompts do not always auto-add apps to the list; use '+' manually.

Next: reload plugins in Antigravity and run:
  bash ./scripts/verify_e2e.sh
NOTE
