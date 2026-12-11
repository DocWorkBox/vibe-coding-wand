/**
 * Vibe Coding Wand — Native Antigravity MCP App Server (`wand_console`).
 *
 * Implements SEP-1865 MCP Apps specification via `@modelcontextprotocol/sdk`
 * and `@modelcontextprotocol/ext-apps/server`:
 * - Resource: `ui://vibe-wand/console.html` (`text/html;profile=mcp-app`, `prefersBorder: false`)
 * - Entrypoint Tool: `open_wand_console` (`global` Left Sidebar + `aux_pane` Right Side Pane)
 * - Model Helper Tool: `wand_quick_control` (voice switch, TTS speak, quota calibration from chat)
 * - App-Only Tools (`visibility: ["app"]`):
 *   - `app_get_status`
 *   - `app_start_bridge`
 *   - `app_update_config`
 *   - `app_calibrate_quota`
 *   - `app_test_tts`
 *   - `app_send_state`
 *   - `app_resolve_approval`
 *   - `app_trigger_test_approval`
 *   - `app_bridge_action`
 *
 * NOTE: Never write non-JSON-RPC text to stdout (MCP stdio transport owns stdout).
 */

import { execFile, spawn } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import {
  registerAppResource,
  registerAppTool,
  RESOURCE_MIME_TYPE,
} from "@modelcontextprotocol/ext-apps/server";
import { z } from "zod";

const APP_URI = "ui://vibe-wand/console.html";

// Preserve the advertised closed input schema while still stripping unknown fields.
function toolInput(shape) {
  return z.object(shape).meta({ additionalProperties: false });
}

const BRIDGE_BASE_URL = (
  process.env.VIBEWAND_BRIDGE_URL || "http://127.0.0.1:8765"
).replace(/\/+$/, "");

const VIBEWAND_ROOT = (() => {
  if (process.env.VIBEWAND_ROOT) return process.env.VIBEWAND_ROOT;
  const repoCandidate = path.resolve(__dirname, "..", "..");
  if (fs.existsSync(path.join(repoCandidate, "host-bridge", "main.py"))) {
    return repoCandidate;
  }
  return path.join(os.homedir(), ".gemini", "antigravity", "scratch", "vibe-coding-wand");
})();

const HOST_BRIDGE_DIR = path.join(VIBEWAND_ROOT, "host-bridge");
const HOST_BRIDGE_MAIN = path.join(HOST_BRIDGE_DIR, "main.py");
const HOST_BRIDGE_CONFIG = path.join(HOST_BRIDGE_DIR, "config.json");
const SENSEVOICE_MODEL_PATH = path.join(
  HOST_BRIDGE_DIR,
  "models",
  "sensevoice",
  "model.int8.onnx",
);
const QUOTA_FILE_PATH = path.join(os.homedir(), ".gemini", "vibewand_quota.json");
const HOOK_SCRIPT_PATH = path.join(VIBEWAND_ROOT, "agy-hooks", "agy_wand_hook.py");
const PLUGIN_HOOKS_PATH = path.join(
  os.homedir(),
  ".gemini",
  "config",
  "plugins",
  "vibe-coding-wand",
  "hooks.json",
);

const DEFAULT_PYTHON_EXE = (() => {
  if (process.env.VIBEWAND_PYTHON && fs.existsSync(process.env.VIBEWAND_PYTHON)) {
    return process.env.VIBEWAND_PYTHON;
  }
  if (process.platform === "win32") {
    const venvPyw = path.join(VIBEWAND_ROOT, ".venv", "Scripts", "pythonw.exe");
    if (fs.existsSync(venvPyw)) return venvPyw;
    const localPyBase = path.join(os.homedir(), "AppData", "Local", "Programs", "Python");
    for (const ver of ["Python312", "Python311", "Python313", "Python310"]) {
      const pyDir = path.join(localPyBase, ver);
      const pyw = path.join(pyDir, "pythonw.exe");
      if (fs.existsSync(pyw)) return pyw;
      const pyExe = path.join(pyDir, "python.exe");
      if (fs.existsSync(pyExe)) return pyExe;
    }
    return "pythonw";
  }
  const venvPy = path.join(VIBEWAND_ROOT, ".venv", "bin", "python3");
  if (fs.existsSync(venvPy)) return venvPy;
  for (const macPy of [
    "/opt/homebrew/bin/python3.12",
    "/opt/homebrew/bin/python3.11",
    "/opt/homebrew/bin/python3",
    "/usr/local/bin/python3",
  ]) {
    if (fs.existsSync(macPy)) return macPy;
  }
  return "python3";
})();

const FALLBACK_TTS_PRESETS = [
  {
    id: "sogou_sisi",
    mode: "pen_offline",
    voice: "sogou_sisi",
    label: "词典笔原生离线 · 思思 (Sogou Offline <50ms)",
  },
  {
    id: "zh-CN-XiaoyiNeural",
    mode: "host_edgetts",
    voice: "zh-CN-XiaoyiNeural",
    label: "桌宠元气少女 · 晓伊 (zh-CN-XiaoyiNeural) [小反推荐]",
  },
  {
    id: "zh-CN-XiaoxiaoNeural",
    mode: "host_edgetts",
    voice: "zh-CN-XiaoxiaoNeural",
    label: "自然温柔女声 · 晓晓 (zh-CN-XiaoxiaoNeural)",
  },
  {
    id: "zh-CN-YunxiNeural",
    mode: "host_edgetts",
    voice: "zh-CN-YunxiNeural",
    label: "清朗极客男声 · 云希 (zh-CN-YunxiNeural)",
  },
  {
    id: "zh-CN-YunjianNeural",
    mode: "host_edgetts",
    voice: "zh-CN-YunjianNeural",
    label: "沉稳播音男声 · 云健 (zh-CN-YunjianNeural)",
  },
  {
    id: "zh-CN-liaoning-XiaobeiNeural",
    mode: "host_edgetts",
    voice: "zh-CN-liaoning-XiaobeiNeural",
    label: "快乐东北话 · 晓北 (zh-CN-liaoning-XiaobeiNeural)",
  },
];

// -------------------- Safe JSON & File Helpers --------------------

function readJsonSafe(filePath, fallback = {}) {
  try {
    if (!fs.existsSync(filePath)) return fallback;
    const raw = fs.readFileSync(filePath, "utf-8");
    if (!raw.trim()) return fallback;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" ? parsed : fallback;
  } catch {
    return fallback;
  }
}

function writeJsonAtomic(filePath, data) {
  const dir = path.dirname(filePath);
  fs.mkdirSync(dir, { recursive: true });
  const tmpPath = `${filePath}.tmp.${process.pid}.${Date.now()}`;
  fs.writeFileSync(tmpPath, JSON.stringify(data, null, 2) + "\n", "utf-8");
  fs.renameSync(tmpPath, filePath);
}

function maskSecrets(cfg) {
  const out = { ...(cfg || {}) };
  for (const key of ["gemini_api_key", "openai_api_key", "antigravity_csrf_token"]) {
    const val = String(out[key] || "");
    if (val && !val.includes("...") && val !== "****") {
      out[`${key}_set`] = true;
      out[key] = val.length > 10 ? `${val.slice(0, 4)}...${val.slice(-4)}` : "****";
    } else if (val) {
      out[`${key}_set`] = true;
    } else {
      out[`${key}_set`] = false;
      out[key] = "";
    }
  }
  return out;
}

function normalizeBtMac(raw) {
  const cleaned = String(raw || "")
    .trim()
    .toUpperCase()
    .replace(/[-.]/g, ":");
  if (!cleaned) return "";
  if (/^([0-9A-F]{2}:){5}[0-9A-F]{2}$/.test(cleaned)) return cleaned;
  if (/^[0-9A-F]{12}$/.test(cleaned)) {
    return cleaned.match(/.{1,2}/g).join(":");
  }
  return null;
}

// -------------------- Bridge HTTP Client --------------------

async function bridgeFetch(pathname, { method = "GET", body, timeoutMs = 1500 } = {}) {
  const url = `${BRIDGE_BASE_URL}${pathname}`;
  const headers = { Accept: "application/json" };
  let payload;
  if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const resp = await fetch(url, {
    method,
    headers,
    body: payload,
    signal: AbortSignal.timeout(timeoutMs),
  });
  const text = await resp.text();
  let json = {};
  try {
    json = text ? JSON.parse(text) : {};
  } catch {
    json = { raw: text };
  }
  if (!resp.ok) {
    const detail = json?.error || json?.detail || `HTTP ${resp.status}`;
    throw new Error(String(detail));
  }
  return json;
}

function getLocalDiagnostics() {
  let sensevoiceOnDisk = false;
  let sensevoiceSizeMb = 0;
  try {
    if (fs.existsSync(SENSEVOICE_MODEL_PATH)) {
      const st = fs.statSync(SENSEVOICE_MODEL_PATH);
      sensevoiceOnDisk = st.size > 10 * 1024 * 1024;
      sensevoiceSizeMb = Math.round((st.size / (1024 * 1024)) * 10) / 10;
    }
  } catch {
    // ignore
  }
  return {
    sensevoice_on_disk: sensevoiceOnDisk,
    sensevoice_size_mb: sensevoiceSizeMb,
    hook_script_exists: fs.existsSync(HOOK_SCRIPT_PATH),
    plugin_hooks_active: fs.existsSync(PLUGIN_HOOKS_PATH),
    host_bridge_main_exists: fs.existsSync(HOST_BRIDGE_MAIN),
    bridge_url: BRIDGE_BASE_URL,
  };
}

function buildOfflineSnapshot() {
  const diskCfg = readJsonSafe(HOST_BRIDGE_CONFIG, {});
  const qData = readJsonSafe(QUOTA_FILE_PATH, {});
  const calPct = Number.isFinite(Number(qData?.calibration?.base_pct))
    ? Math.round(Number(qData.calibration.base_pct))
    : Number(diskCfg.quota_calibrated_pct ?? 85);
  const quotaPct = Number.isFinite(Number(qData?.quota_pct))
    ? Math.round(Number(qData.quota_pct))
    : calPct;
  const dailyTurns =
    qData?.daily?.turns ?? qData?.daily?.invocations ?? qData?.daily_turns ?? 0;
  const quotaLabel =
    qData?.quota_label || `余量 ${quotaPct}% · 今日 ${dailyTurns} 轮`;
  const diag = getLocalDiagnostics();

  return {
    bridge_online: false,
    timestamp: Date.now(),
    diagnostics: diag,
    status: {
      ok: true,
      connected: false,
      online: false,
      wand_online: false,
      transport: "bridge_stopped",
      peer: "",
      device: "TR205 (S10)",
      battery: 100,
      mode: "code_input",
      approve_all_commands: Boolean(
        qData?.approve_all_commands ?? diskCfg.approve_all_commands ?? false,
      ),
      offline_approval_fallback: String(diskCfg.offline_approval_fallback || "ask"),
      calibrated_quota_pct: calPct,
      state: {
        status: "idle",
        model: qData?.agy_session?.last_model || "gemini-2.5-pro",
        quota_pct: quotaPct,
        quota_label: quotaLabel,
        focus: "守护服务未启动 · 点击上方按钮一键启动",
        last_text: "启动 Host Bridge 后，按住词典笔 音量+ 即可极速听写代码，音量- 与小反对话",
        speak: "",
      },
      quota: {
        quota_pct: quotaPct,
        quota_label: quotaLabel,
        calibrated_pct: calPct,
        daily: qData?.daily || {},
        window_5h: qData?.window_5h || {},
      },
      pending_approvals: [],
      asr_ready: diag.sensevoice_on_disk,
      asr_backend: diag.sensevoice_on_disk
        ? `SenseVoiceSmall (int8 · ${diag.sensevoice_size_mb}MB 已就绪)`
        : String(diskCfg.asr_engine || "auto"),
      last_asr_latency_ms: null,
      tts_mode: String(diskCfg.tts_mode || "pen_offline"),
      edge_tts_voice: String(diskCfg.edge_tts_voice || "zh-CN-XiaoyiNeural"),
      vol_down_mode: String(diskCfg.vol_down_mode || "agent_chat"),
      notify_on_complete: String(diskCfg.notify_on_complete || "off"),
      notify_on_approval: String(diskCfg.notify_on_approval || "tts"),
      speaker_volume: Math.max(
        0,
        Math.min(100, Math.round(Number(diskCfg.speaker_volume ?? 80))),
      ),
      tts_presets: FALLBACK_TTS_PRESETS,
      auto_enter: Boolean(diskCfg.auto_enter ?? false),
      chat_turns_in_memory: 0,
      mouse: {
        enabled: Boolean(diskCfg.mouse_enabled ?? true),
        sensitivity: Number(diskCfg.mouse_sensitivity ?? 1.0),
        dpi: Number(diskCfg.mouse_dpi ?? 1200),
        swap_xy: Boolean(diskCfg.mouse_swap_xy ?? true),
        invert_x: Boolean(diskCfg.mouse_invert_x ?? false),
        invert_y: Boolean(diskCfg.mouse_invert_y ?? true),
        led_brightness: Number(diskCfg.mouse_led_brightness ?? 210),
        active: false,
        packets_rx: 0,
        last_source: "",
        udp_port: Number(diskCfg.mouse_udp_port ?? 8768),
      },
      bt_status: "bridge_stopped",
      bt_connected: false,
      bt_mac: String(diskCfg.bt_mac || ""),
      pen_bt_mac: String(diskCfg.pen_bt_mac || diskCfg.bt_mac || ""),
      bt_voice_mode_audio: Boolean(diskCfg.bt_voice_mode_audio ?? true),
      desktop_name: "Default",
      desktop_isolated: false,
      key_bindings: diskCfg.key_bindings || null,
      ports: {
        tcp: Number(diskCfg.tcp_port ?? 8766),
        usb_host_port: Number(diskCfg.usb_host_port ?? 8766),
        usb_device_port: 8766,
        warnings: [],
      },
      sogou_revival: {
        script_exists: fs.existsSync(
          path.join(VIBEWAND_ROOT, "sogou-revival", "sogou_revival_server.py"),
        ),
        running: false,
        pid: null,
      },
    },
    config: maskSecrets({
      asr_engine: "auto",
      whisper_model: "base",
      asr_polish_llm: false,
      auto_enter: false,
      tts_mode: "pen_offline",
      edge_tts_voice: "zh-CN-XiaoyiNeural",
      vol_down_mode: "agent_chat",
      notify_on_complete: "off",
      notify_on_approval: "tts",
      speaker_volume: 80,
      mouse_enabled: true,
      mouse_sensitivity: 1.0,
      bt_enabled: true,
      bt_mac: "",
      bt_voice_mode_audio: true,
      auto_adb_reverse: false,
      approve_all_commands: false,
      offline_approval_fallback: "ask",
      llm_provider: "antigravity",
      ...diskCfg,
    }),
    history: {
      voice_history: [],
      approval_history: [],
      event_logs: [
        {
          ts: new Date().toTimeString().slice(0, 8),
          message: "Host Bridge (127.0.0.1:8765) 当前未运行，可在插件面板内一键后台拉起。",
        },
      ],
    },
  };
}

let lastLsPushTs = 0;
let lastPushedLsAddr = "";

async function pushFreshLsCredentialsToBridge({
  force = false,
  status = null,
  config = null,
} = {}) {
  const lsAddr = String(process.env.ANTIGRAVITY_LS_ADDRESS || "").trim();
  const csrf = String(process.env.ANTIGRAVITY_CSRF_TOKEN || "").trim();
  if (!lsAddr || !csrf) return false;

  const lsStale = Boolean(status?.ls_stale);
  const cfgMismatch = Boolean(
    config && config.antigravity_ls_address !== lsAddr,
  );
  const quotaGroupsEmpty = Boolean(
    status &&
      (!Array.isArray(status.quota_groups) || status.quota_groups.length === 0),
  );
  const realQuotasEmpty = Boolean(
    status &&
      (!Array.isArray(status.real_quotas) || status.real_quotas.length === 0),
  );

  if (!force && !lsStale && !cfgMismatch && !quotaGroupsEmpty && !realQuotasEmpty) {
    return false;
  }

  const now = Date.now();
  if (
    !force &&
    !lsStale &&
    !cfgMismatch &&
    lastPushedLsAddr === lsAddr &&
    now - lastLsPushTs < 3000
  ) {
    return false;
  }
  lastLsPushTs = now;
  lastPushedLsAddr = lsAddr;

  await Promise.allSettled([
    bridgeFetch("/api/config", {
      method: "POST",
      body: {
        antigravity_ls_address: lsAddr,
        antigravity_csrf_token: csrf,
      },
      timeoutMs: 1000,
    }),
    bridgeFetch("/api/state", {
      method: "POST",
      body: {
        ls_address: lsAddr,
        csrf_token: csrf,
      },
      timeoutMs: 1000,
    }),
  ]);
  return true;
}

async function collectFullSnapshot() {
  try {
    const [status, cfgResp, histResp] = await Promise.all([
      bridgeFetch("/api/status", { timeoutMs: 1200 }),
      bridgeFetch("/api/config", { timeoutMs: 1200 }).catch(() => ({ config: {} })),
      bridgeFetch("/api/history", { timeoutMs: 1200 }).catch(() => ({})),
    ]);

    const voiceHistory = Array.isArray(histResp?.voice_history)
      ? histResp.voice_history.slice(0, 25)
      : [];
    const approvalHistory = Array.isArray(histResp?.approval_history)
      ? histResp.approval_history.slice(0, 20)
      : [];
    const eventLogs = Array.isArray(histResp?.event_logs)
      ? histResp.event_logs.slice(0, 35)
      : [];

    if (
      status.last_asr_latency_ms === undefined &&
      voiceHistory.length > 0 &&
      voiceHistory[0]?.asr_latency_ms !== undefined
    ) {
      status.last_asr_latency_ms = voiceHistory[0].asr_latency_ms;
    }
    if (!Array.isArray(status.tts_presets) || status.tts_presets.length === 0) {
      status.tts_presets = FALLBACK_TTS_PRESETS;
    }

    // Proactively push fresh LS port/CSRF whenever ls_stale, config address mismatch, or quota_groups empty (#215)
    pushFreshLsCredentialsToBridge({
      status,
      config: cfgResp?.config || {},
    }).catch(() => {});

    return {
      bridge_online: true,
      timestamp: Date.now(),
      diagnostics: getLocalDiagnostics(),
      status,
      config: cfgResp?.config || {},
      history: {
        voice_history: voiceHistory,
        approval_history: approvalHistory,
        event_logs: eventLogs,
      },
    };
  } catch {
    return buildOfflineSnapshot();
  }
}

function summarizeSnapshotForModel(snap) {
  if (!snap.bridge_online) {
    return (
      `Vibe 魔棒控制台已打开（Host Bridge 守护进程未启动）。` +
      `当前本地额度：${snap.status?.quota?.quota_label || "未知"}，` +
      `预设音色：${snap.status?.tts_mode === "pen_offline" ? "词典笔离线·思思" : snap.status?.edge_tts_voice}。` +
      `可在面板点击「一键启动守护服务」立即连接词典笔。`
    );
  }
  const st = snap.status || {};
  const connText = st.connected
    ? `已连接 (${String(st.transport || "").toUpperCase()} · 电量 ${st.battery}% · 模式 ${st.mode})`
    : "未连接词典笔 (等待 USB/Wi-Fi/蓝牙握手)";
  const pendingCount = Array.isArray(st.pending_approvals)
    ? st.pending_approvals.length
    : 0;
  const lsHint = st.ls_stale ? " | ⚠ LS 端口已变更，待同步新端口" : "";
  return (
    `Vibe 魔棒控制台已就绪：Host Bridge 在线 | 词典笔${connText} | ` +
    `${st.quota?.quota_label || ""} | ASR: ${st.asr_backend || "auto"} | ` +
    `TTS: ${st.tts_mode === "pen_offline" ? "思思离线(<50ms)" : st.edge_tts_voice} | ` +
    `挂起审批: ${pendingCount} 项${lsHint}。`
  );
}

function makeToolResponse(text, structuredContent, isError = false) {
  return {
    isError,
    content: [{ type: "text", text }],
    structuredContent,
  };
}

// -------------------- Background Host Bridge Launcher --------------------

function psSingleQuote(val) {
  return `'${String(val ?? "").replace(/'/g, "''")}'`;
}

async function waitForBridgeReady(timeoutMs = 3000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, 240));
    try {
      const st = await bridgeFetch("/api/status", { timeoutMs: 650 });
      if (st) return st;
    } catch {
      // keep polling until deadline
    }
  }
  return null;
}

function launchBridgeViaExplorerShellCom(pythonExe, args, cwd) {
  return new Promise((resolve, reject) => {
    const argStr = args
      .map((a) => {
        const s = String(a);
        return /[\s"]/u.test(s) ? `"${s.replace(/"/g, '\\"')}"` : s;
      })
      .join(" ");
    const psCmd =
      `$ErrorActionPreference = 'Stop'; ` +
      `$shell = New-Object -ComObject Shell.Application; ` +
      `$hwnd = 0; ` +
      `$desk = $shell.Windows().FindWindowSW(0, 0, 8, [ref]$hwnd, 1); ` +
      `if ($null -eq $desk) { exit 2 }; ` +
      `$desk.Document.Application.ShellExecute(${psSingleQuote(pythonExe)}, ${psSingleQuote(argStr)}, ${psSingleQuote(cwd)}, 'open', 0)`;
    // Launch PowerShell via GUI-subsystem pythonw.exe with CREATE_NO_WINDOW + SW_HIDE so Windows 11 NEVER opens a blank Windows Terminal window.
    const pyHelper =
      "import subprocess, sys; " +
      "si = subprocess.STARTUPINFO(); " +
      "si.dwFlags |= subprocess.STARTF_USESHOWWINDOW; " +
      "si.wShowWindow = 0; " +
      "rc = subprocess.run(" +
      "['powershell.exe', '-STA', '-NoProfile', '-NonInteractive', '-WindowStyle', 'Hidden', '-Command', sys.argv[1]], " +
      "stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, " +
      "creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000), startupinfo=si, timeout=4" +
      ").returncode; sys.exit(rc)";
    execFile(
      pythonExe,
      ["-X", "utf8", "-c", pyHelper, psCmd],
      {
        cwd,
        windowsHide: true,
        timeout: 5500,
      },
      (err) => {
        if (err) reject(err);
        else resolve(true);
      },
    );
  });
}

async function startHostBridgeDaemon({
  withSogouRevival = true,
  restart = false,
} = {}) {
  if (!fs.existsSync(HOST_BRIDGE_MAIN)) {
    throw new Error(`找不到 Host Bridge 入口脚本: ${HOST_BRIDGE_MAIN}`);
  }

  let existingStatus = null;
  try {
    existingStatus = await bridgeFetch("/api/status", { timeoutMs: 800 });
  } catch {
    existingStatus = null;
  }

  if (existingStatus) {
    const needRestart = Boolean(restart || existingStatus.desktop_isolated);
    if (!needRestart) {
      return {
        started_now: false,
        already_running: true,
        desktop_isolated: false,
      };
    }

    // Gracefully stop the old/isolated instance via POST /api/shutdown and wait up to 3s for port release
    try {
      await bridgeFetch("/api/shutdown", { method: "POST", body: {}, timeoutMs: 1200 });
    } catch {
      // ignore if connection closed immediately on shutdown
    }
    const releaseDeadline = Date.now() + 3000;
    while (Date.now() < releaseDeadline) {
      await new Promise((r) => setTimeout(r, 160));
      try {
        await bridgeFetch("/api/status", { timeoutMs: 350 });
      } catch {
        break; // Port 8765 released!
      }
    }
  }

  const args = ["-X", "utf8", "-u", HOST_BRIDGE_MAIN];
  if (withSogouRevival) {
    args.push("--with-sogou-revival");
  }

  const spawnDirectFallback = () => {
    const env = {
      ...process.env,
      PYTHONUTF8: "1",
      PYTHONIOENCODING: "utf-8",
    };
    const child = spawn(DEFAULT_PYTHON_EXE, args, {
      cwd: HOST_BRIDGE_DIR,
      env,
      detached: true,
      stdio: "ignore",
      windowsHide: true,
    });
    child.unref();
    return child.pid ?? null;
  };

  let launchMethod = "shell_com_detached";
  let fallbackPid = null;
  let readyStatus = null;

  if (process.platform === "win32") {
    // Tier 1: Out-of-process Desktop Explorer COM (SWC_DESKTOP=8, vShow=0) so explorer.exe spawns pythonw.exe outside Antigravity's Job Object
    try {
      await launchBridgeViaExplorerShellCom(
        DEFAULT_PYTHON_EXE,
        args,
        HOST_BRIDGE_DIR,
      );
    } catch {
      // Fall through to mandatory port 8765 verification & Tier 2 direct spawn
    }
    readyStatus = await waitForBridgeReady(7500);

    // Tier 2: Mandatory automatic fallback if Tier 1 threw OR exited silently without bringing up :8765
    if (!readyStatus) {
      launchMethod = "node_spawn_fallback";
      fallbackPid = spawnDirectFallback();
      readyStatus = await waitForBridgeReady(5500);
    }
  } else {
    launchMethod = "node_spawn_fallback";
    fallbackPid = spawnDirectFallback();
    readyStatus = await waitForBridgeReady(5500);
  }

  if (readyStatus) {
    pushFreshLsCredentialsToBridge({ force: true }).catch(() => {});
    return {
      started_now: true,
      restarted: Boolean(existingStatus),
      launch_method: launchMethod,
      pid: readyStatus?.pid ?? fallbackPid,
      desktop_isolated: Boolean(readyStatus?.desktop_isolated),
    };
  }

  return {
    started_now: false,
    restarted: Boolean(existingStatus),
    launch_method: launchMethod,
    pid: fallbackPid,
    error: "Host Bridge failed to respond on 127.0.0.1:8765 after both Explorer COM and direct spawn",
  };
}

// -------------------- Offline Fallback Config & Quota Persistence --------------------

function updateDiskConfigOffline(patch) {
  const existing = readJsonSafe(HOST_BRIDGE_CONFIG, {});
  const next = { ...existing };
  for (const [k, v] of Object.entries(patch || {})) {
    if (v === undefined) continue;
    if (
      ["gemini_api_key", "openai_api_key", "antigravity_csrf_token"].includes(k) &&
      typeof v === "string" &&
      (v.includes("...") || v === "****")
    ) {
      continue;
    }
    next[k] = v;
  }
  if ("vol_down_mode" in next) {
    const kb = next.key_bindings && typeof next.key_bindings === "object" ? next.key_bindings : {};
    kb.default_mode = { ...(kb.default_mode || {}) };
    kb.default_mode.vol_down =
      next.vol_down_mode === "voice_mode" ? "toggle_voice_mode" : "ptt_agent_chat";
    next.key_bindings = kb;
  }
  writeJsonAtomic(HOST_BRIDGE_CONFIG, next);

  if ("approve_all_commands" in patch) {
    const qData = readJsonSafe(QUOTA_FILE_PATH, {});
    qData.approve_all_commands = Boolean(patch.approve_all_commands);
    writeJsonAtomic(QUOTA_FILE_PATH, qData);
  }
  return maskSecrets(next);
}

function calibrateQuotaOffline(pctInput) {
  const pct = Math.max(0, Math.min(100, Math.round(Number(pctInput))));
  const nowSec = Date.now() / 1000;
  const qData = readJsonSafe(QUOTA_FILE_PATH, {});
  const dailyTurns =
    qData?.daily?.turns ?? qData?.daily?.invocations ?? qData?.daily_turns ?? 0;

  qData.calibration = {
    base_pct: pct,
    calibrated_at_ts: nowSec,
    cost_since_cal_pct: 0.0,
  };
  qData.manual_quota_pct = pct;
  qData.manual_calibrated_at = nowSec;
  qData.quota_pct = pct;
  qData.calibrated_pct = pct;
  qData.calibrated_at = nowSec;
  qData.updated_at = new Date().toISOString();
  qData.quota_label = `余量 ${pct}% · 今日 ${dailyTurns} 轮`;

  writeJsonAtomic(QUOTA_FILE_PATH, qData);

  const cfg = readJsonSafe(HOST_BRIDGE_CONFIG, {});
  cfg.quota_calibrated_pct = pct;
  cfg.quota_calibrated_at_ts = nowSec;
  writeJsonAtomic(HOST_BRIDGE_CONFIG, cfg);
  return qData;
}

// -------------------- HTML Resource Loader --------------------

function loadConsoleHtml() {
  const candidates = [
    process.env.VIBEWAND_APP_HTML,
    path.join(__dirname, "console.html"),
    path.join(__dirname, "..", "ui", "console.html"),
  ].filter(Boolean);

  for (const p of candidates) {
    try {
      if (fs.existsSync(p)) {
        return fs.readFileSync(p, "utf-8");
      }
    } catch {
      // try next
    }
  }
  return "<!doctype html><html><body><h2>Vibe Wand Console HTML missing</h2></body></html>";
}

// -------------------- MCP Server Setup --------------------

const server = new McpServer({
  name: "wand_console",
  version: "1.0.0",
});

// 1. UI Resource: ui://vibe-wand/console.html
registerAppResource(
  server,
  "Vibe 魔棒控制台",
  APP_URI,
  {
    description:
      "Vibe Coding 魔棒 (搜狗词典笔 S10) 原生控制台：桌宠小反 Agy 实时状态、TTS 音色切换、ASR 延迟监控、订阅额度校准与命令触控审批。",
    mimeType: RESOURCE_MIME_TYPE,
    _meta: {
      ui: {
        prefersBorder: false,
      },
    },
  },
  async () => ({
    contents: [
      {
        uri: APP_URI,
        mimeType: RESOURCE_MIME_TYPE,
        text: loadConsoleHtml(),
        _meta: {
          ui: {
            prefersBorder: false,
          },
        },
      },
    ],
  }),
);

// 2. Entrypoint Tool: open_wand_console (Global Left Sidebar + Right Aux Pane)
registerAppTool(
  server,
  "open_wand_console",
  {
    title: "Vibe 魔棒",
    description:
      "打开 Vibe Coding 魔棒原生控制台面板（支持左侧边栏与右侧分栏），查看词典笔 S10 连接状态、电量、桌宠小反 Agy、切换 TTS 音色、校准订阅额度及处理命令审批。",
    inputSchema: toolInput({
      tab: z
        .enum(["keys", "dpi", "voice", "approval", "settings", "overview"])
        .optional()
        .describe("可选初始模块：keys (3D按键分配) | dpi (光学笔鼠灵敏度) | voice (语音与桌宠) | approval (审批与复活) | settings (设置)"),
    }),
    _meta: {
      ui: {
        resourceUri: APP_URI,
      },
      "com.google.antigravity/ui": {
        entrypoints: [
          { type: "global", title: "Vibe 魔棒" },
          { type: "aux_pane", title: "Vibe 魔棒" },
        ],
      },
    },
  },
  async (args = {}) => {
    const snapshot = await collectFullSnapshot();
    snapshot.initial_tab = args?.tab || "keys";
    return makeToolResponse(summarizeSnapshotForModel(snapshot), snapshot);
  },
);

// 3. Model-Accessible Quick Action Tool (for natural chat commands & suggestedPrompts)
server.registerTool(
  "wand_quick_control",
  {
    title: "控制 Vibe 魔棒 (音色/播报/额度/启动)",
    description:
      "在对话中直接控制 Vibe 魔棒：启动 Host Bridge 守护服务、切换 TTS 语音音色（思思离线/晓伊/晓晓/云希/晓北）、发送语音试听播报，或校准 Antigravity 订阅剩余额度百分比。",
    inputSchema: toolInput({
      action: z
        .enum([
          "status",
          "start_bridge",
          "switch_voice",
          "speak",
          "calibrate_quota",
          "set_volume",
          "set_vol_down_mode",
          "toggle_voice_mode",
        ])
        .describe("要执行的控制动作"),
      restart: z
        .boolean()
        .optional()
        .describe("start_bridge 时是否先关闭旧/隔离桌面实例并在真实桌面重启"),
      voice_id: z
        .string()
        .optional()
        .describe(
          "switch_voice 时的音色 ID，如 sogou_sisi、zh-CN-XiaoyiNeural、zh-CN-XiaoxiaoNeural、zh-CN-YunxiNeural、zh-CN-liaoning-XiaobeiNeural",
        ),
      speak_text: z.string().optional().describe("要让魔棒播报的语音文本"),
      speaker_volume: z
        .number()
        .min(0)
        .max(100)
        .optional()
        .describe("魔棒扬声器音量百分比 (0-100)"),
      vol_down_mode: z
        .enum(["agent_chat", "voice_mode"])
        .optional()
        .describe("音量- 键模式：agent_chat (Agent对话) | voice_mode (Antigravity原生连续语音)"),
      audio_stream_auto_on_voice_mode: z.boolean().optional(),
      audio_stream_device: z.string().optional(),
      quota_pct: z.number().min(0).max(100).optional().describe("校准剩余额度百分比 (0-100)"),
    }),
  },
  async ({
    action,
    restart = false,
    voice_id,
    speak_text,
    speaker_volume,
    vol_down_mode,
    quota_pct,
  }) => {
    if (vol_down_mode) {
      try {
        await bridgeFetch("/api/config", {
          method: "POST",
          body: { vol_down_mode },
          timeoutMs: 2000,
        });
      } catch {
        updateDiskConfigOffline({ vol_down_mode });
      }
      if (action === "set_vol_down_mode") {
        const snap = await collectFullSnapshot();
        return makeToolResponse(
          `已将 音量- 键模式切换为：${vol_down_mode === "voice_mode" ? "Antigravity 原生 Voice Mode 连续对话" : "Agent 对话模式"}。`,
          { action_result: { vol_down_mode }, ...snap },
        );
      }
    }
    if (action === "toggle_voice_mode") {
      const res = await bridgeFetch("/api/voice/toggle_voice_mode", {
        method: "POST",
        body: {},
        timeoutMs: 4000,
      });
      const snap = await collectFullSnapshot();
      return makeToolResponse("已触发 Antigravity 原生 Voice Mode 开关。", {
        action_result: res,
        ...snap,
      });
    }
    if (speaker_volume !== undefined && Number.isFinite(Number(speaker_volume))) {
      const vol = Math.max(0, Math.min(100, Math.round(Number(speaker_volume))));
      try {
        await bridgeFetch("/api/config", {
          method: "POST",
          body: { speaker_volume: vol },
          timeoutMs: 2000,
        });
      } catch {
        updateDiskConfigOffline({ speaker_volume: vol });
      }
      if (action === "set_volume") {
        const snap = await collectFullSnapshot();
        return makeToolResponse(
          vol === 0 ? "已将魔棒扬声器静音 (0%)。" : `已将魔棒扬声器音量设为 ${vol}%。`,
          { action_result: { speaker_volume: vol }, ...snap },
        );
      }
    }
    if (action === "start_bridge") {
      const startRes = await startHostBridgeDaemon({
        withSogouRevival: true,
        restart,
      });
      const snap = await collectFullSnapshot();
      return makeToolResponse(
        `Host Bridge 启动结果: ${JSON.stringify(startRes)}。${summarizeSnapshotForModel(snap)}`,
        { action_result: startRes, ...snap },
      );
    }

    if (action === "switch_voice" && voice_id) {
      const isOffline = voice_id === "sogou_sisi" || voice_id === "pen_offline";
      const patch = isOffline
        ? { tts_mode: "pen_offline" }
        : { tts_mode: "host_edgetts", edge_tts_voice: voice_id };
      try {
        await bridgeFetch("/api/config", { method: "POST", body: patch, timeoutMs: 2000 });
      } catch {
        updateDiskConfigOffline(patch);
      }
      let ttsResult = null;
      if (speak_text) {
        try {
          ttsResult = await bridgeFetch("/api/tts", {
            method: "POST",
            body: {
              text: speak_text,
              mode: patch.tts_mode,
              voice: isOffline ? undefined : voice_id,
            },
            timeoutMs: 12000,
          });
        } catch (err) {
          ttsResult = { ok: false, error: String(err.message || err) };
        }
      }
      const snap = await collectFullSnapshot();
      return makeToolResponse(
        `已切换魔棒音色为 ${isOffline ? "词典笔原生离线·思思" : voice_id}` +
          (ttsResult ? `，试听结果: ${JSON.stringify(ttsResult)}` : "") +
          "。",
        { action_result: { switched: patch, tts: ttsResult }, ...snap },
      );
    }

    if (action === "speak" && speak_text) {
      const ttsRes = await bridgeFetch("/api/tts", {
        method: "POST",
        body: { text: speak_text },
        timeoutMs: 12000,
      });
      const snap = await collectFullSnapshot();
      return makeToolResponse(`已向魔棒发送语音播报：${ JSON.stringify(ttsRes) }`, {
        action_result: ttsRes,
        ...snap,
      });
    }

    if (action === "calibrate_quota" && quota_pct !== undefined) {
      try {
        await bridgeFetch("/api/quota/calibrate", {
          method: "POST",
          body: { quota_pct: Math.round(quota_pct) },
          timeoutMs: 2000,
        });
      } catch {
        calibrateQuotaOffline(quota_pct);
      }
      const snap = await collectFullSnapshot();
      return makeToolResponse(
        `已校准订阅剩余额度为 ${Math.round(quota_pct)}%（${snap.status?.quota?.quota_label}）。`,
        snap,
      );
    }

    const snap = await collectFullSnapshot();
    return makeToolResponse(summarizeSnapshotForModel(snap), snap);
  },
);

// -------------------- App-Only Tools (`visibility: ["app"]`) --------------------

const APP_ONLY_META = {
  ui: {
    visibility: ["app"],
  },
};

// 4. app_get_status
server.registerTool(
  "app_get_status",
  {
    title: "查询魔棒与守护进程状态",
    description: "App-only: 查询 Host Bridge /api/status、/api/config 与 /api/history",
    inputSchema: {},
    _meta: APP_ONLY_META,
  },
  async () => {
    const snap = await collectFullSnapshot();
    return makeToolResponse("ok", snap);
  },
);

// 5. app_start_bridge
server.registerTool(
  "app_start_bridge",
  {
    title: "后台拉起或重启桌面 Host Bridge 守护服务",
    description:
      "App-only: 在真实桌面后台拉起 host-bridge/main.py（支持 restart=true 或自动替换隔离桌面实例）",
    inputSchema: toolInput({
      with_sogou_revival: z.boolean().optional(),
      restart: z.boolean().optional(),
    }),
    _meta: APP_ONLY_META,
  },
  async ({ with_sogou_revival = true, restart = false } = {}) => {
    try {
      const launchRes = await startHostBridgeDaemon({
        withSogouRevival: with_sogou_revival,
        restart,
      });
      const snap = await collectFullSnapshot();
      return makeToolResponse("Host Bridge started", {
        action_ok: true,
        launch: launchRes,
        ...snap,
      });
    } catch (err) {
      const snap = await collectFullSnapshot();
      return makeToolResponse(String(err.message || err), {
        action_ok: false,
        action_error: String(err.message || err),
        ...snap,
      }, true);
    }
  },
);

// 6. app_update_config
server.registerTool(
  "app_update_config",
  {
    title: "更新魔棒与语音引擎配置",
    description:
      "App-only: 实时保存魔棒扬声器音量 (speaker_volume 0-100)、TTS 音色、ASR 引擎、口语润色、自动回车、光学笔鼠灵敏度与蓝牙 MAC 配置",
    inputSchema: toolInput({
      patch: z.record(z.string(), z.any()).optional(),
      speaker_volume: z.number().min(0).max(100).optional(),
      vol_down_mode: z.enum(["agent_chat", "voice_mode"]).optional(),
      audio_stream_auto_on_voice_mode: z.boolean().optional(),
      audio_stream_device: z.string().optional(),
      bt_voice_mode_audio: z.boolean().optional(),
      bt_mac: z.string().optional(),
      bt_enabled: z.boolean().optional(),
      notify_on_complete: z.enum(["off", "chime", "tts"]).optional(),
      notify_on_approval: z.enum(["off", "chime", "tts"]).optional(),
    }),
    _meta: APP_ONLY_META,
  },
  async ({
    patch = {},
    speaker_volume,
    vol_down_mode,
    audio_stream_auto_on_voice_mode,
    audio_stream_device,
    bt_voice_mode_audio,
    bt_mac,
    bt_enabled,
    notify_on_complete,
    notify_on_approval,
  } = {}) => {
    try {
      const cleaned = { ...(patch || {}) };
      if (speaker_volume !== undefined) {
        cleaned.speaker_volume = speaker_volume;
      }
      if (vol_down_mode !== undefined) {
        cleaned.vol_down_mode = vol_down_mode;
      }
      if (audio_stream_auto_on_voice_mode !== undefined) {
        cleaned.audio_stream_auto_on_voice_mode = audio_stream_auto_on_voice_mode;
      }
      if (audio_stream_device !== undefined) {
        cleaned.audio_stream_device = audio_stream_device;
      }
      if (bt_voice_mode_audio !== undefined) {
        cleaned.bt_voice_mode_audio = bt_voice_mode_audio;
      }
      if (bt_mac !== undefined) {
        cleaned.bt_mac = bt_mac;
      }
      if (bt_enabled !== undefined) {
        cleaned.bt_enabled = bt_enabled;
      }
      if (notify_on_complete !== undefined) {
        cleaned.notify_on_complete = notify_on_complete;
      }
      if (notify_on_approval !== undefined) {
        cleaned.notify_on_approval = notify_on_approval;
      }
      if (
        "speaker_volume" in cleaned &&
        Number.isFinite(Number(cleaned.speaker_volume))
      ) {
        cleaned.speaker_volume = Math.max(
          0,
          Math.min(100, Math.round(Number(cleaned.speaker_volume))),
        );
      }
      if ("bt_mac" in cleaned && cleaned.bt_mac) {
        const norm = normalizeBtMac(cleaned.bt_mac);
        if (!norm) {
          const snap = await collectFullSnapshot();
          return makeToolResponse(
            "蓝牙 MAC 地址格式应为 AA:BB:CC:DD:EE:FF",
            {
              action_ok: false,
              action_error: "蓝牙 MAC 地址格式应为 AA:BB:CC:DD:EE:FF",
              ...snap,
            },
            true,
          );
        }
        cleaned.bt_mac = norm;
      }

      try {
        await bridgeFetch("/api/config", {
          method: "POST",
          body: cleaned,
          timeoutMs: 2500,
        });
      } catch {
        updateDiskConfigOffline(cleaned);
      }
      const snap = await collectFullSnapshot();
      return makeToolResponse("配置已保存", { action_ok: true, ...snap });
    } catch (err) {
      const snap = await collectFullSnapshot();
      return makeToolResponse(
        String(err.message || err),
        { action_ok: false, action_error: String(err.message || err), ...snap },
        true,
      );
    }
  },
);

// 7. app_calibrate_quota
server.registerTool(
  "app_calibrate_quota",
  {
    title: "校准订阅剩余额度百分比",
    description: "App-only: 校准剩余额度并实时同步至魔棒 HUD 与 ~/.gemini/vibewand_quota.json",
    inputSchema: toolInput({
      quota_pct: z.number().min(0).max(100),
    }),
    _meta: APP_ONLY_META,
  },
  async ({ quota_pct }) => {
    const pct = Math.max(0, Math.min(100, Math.round(Number(quota_pct))));
    try {
      await bridgeFetch("/api/quota/calibrate", {
        method: "POST",
        body: { quota_pct: pct },
        timeoutMs: 2000,
      });
    } catch {
      calibrateQuotaOffline(pct);
    }
    const snap = await collectFullSnapshot();
    return makeToolResponse(`额度已校准为 ${pct}%`, {
      action_ok: true,
      calibrated_pct: pct,
      ...snap,
    });
  },
);

// 8. app_test_tts
server.registerTool(
  "app_test_tts",
  {
    title: "测试魔棒 TTS 语音播报",
    description: "App-only: 调用 /api/tts 试听离线思思或在线晓伊等 Edge-TTS 音色",
    inputSchema: toolInput({
      text: z.string().min(1).max(300),
      mode: z.string().optional(),
      voice: z.string().optional(),
    }),
    _meta: APP_ONLY_META,
  },
  async ({ text, mode, voice }) => {
    try {
      const res = await bridgeFetch("/api/tts", {
        method: "POST",
        body: { text, mode, voice },
        timeoutMs: 14000,
      });
      const snap = await collectFullSnapshot();
      return makeToolResponse("语音已发送", {
        action_ok: Boolean(res?.ok),
        tts_result: res,
        ...snap,
      });
    } catch (err) {
      const snap = await collectFullSnapshot();
      return makeToolResponse(
        String(err.message || err),
        { action_ok: false, action_error: String(err.message || err), ...snap },
        true,
      );
    }
  },
);

// 9. app_send_state
server.registerTool(
  "app_send_state",
  {
    title: "向魔棒 HUD 与小反桌宠推送状态",
    description: "App-only: 调用 POST /api/state 实时切换桌宠小反状态、HUD 焦点文案或播报语音",
    inputSchema: toolInput({
      status: z.string().optional(),
      focus: z.string().optional(),
      last_text: z.string().optional(),
      speak: z.string().optional(),
      model: z.string().optional(),
    }),
    _meta: APP_ONLY_META,
  },
  async (body = {}) => {
    try {
      const res = await bridgeFetch("/api/state", {
        method: "POST",
        body,
        timeoutMs: 3000,
      });
      const snap = await collectFullSnapshot();
      return makeToolResponse("HUD 状态已同步", {
        action_ok: true,
        push_result: res,
        ...snap,
      });
    } catch (err) {
      const snap = await collectFullSnapshot();
      return makeToolResponse(
        String(err.message || err),
        { action_ok: false, action_error: String(err.message || err), ...snap },
        true,
      );
    }
  },
);

// 10. app_resolve_approval
server.registerTool(
  "app_resolve_approval",
  {
    title: "批准或拒绝挂起的高危命令",
    description: "App-only: 调用 POST /api/approval/{id}/resolve 直接放行或拦截挂起审批",
    inputSchema: toolInput({
      id: z.string().min(1),
      decision: z.enum(["allow", "deny", "ask"]),
      reason: z.string().optional(),
    }),
    _meta: APP_ONLY_META,
  },
  async ({ id, decision, reason }) => {
    try {
      const res = await bridgeFetch(
        `/api/approval/${encodeURIComponent(id)}/resolve`,
        {
          method: "POST",
          body: { decision, reason },
          timeoutMs: 2500,
        },
      );
      const snap = await collectFullSnapshot();
      return makeToolResponse(`审批已处理: ${decision}`, {
        action_ok: true,
        resolve_result: res,
        ...snap,
      });
    } catch (err) {
      const snap = await collectFullSnapshot();
      return makeToolResponse(
        String(err.message || err),
        { action_ok: false, action_error: String(err.message || err), ...snap },
        true,
      );
    }
  },
);

// 11. app_trigger_test_approval
server.registerTool(
  "app_trigger_test_approval",
  {
    title: "发起模拟高危命令审批弹窗",
    description:
      "App-only: 异步触发 POST /api/approval (force_console=true) 并在魔棒触控屏与本控制台同时弹出待审批卡片",
    inputSchema: toolInput({
      tool: z.string().optional(),
      summary: z.string().optional(),
      command: z.string().optional(),
      timeout: z.number().min(5).max(120).optional(),
    }),
    _meta: APP_ONLY_META,
  },
  async ({
    tool = "run_command",
    summary = "推送分支并清理临时构建目录",
    command = "git push origin main && Remove-Item -Recurse -Force ./dist-temp",
    timeout = 45,
  } = {}) => {
    const reqId = `test-${Math.random().toString(36).slice(2, 8)}`;
    // Fire blocking /api/approval asynchronously so we don't tie up an MCP App tool slot!
    fetch(`${BRIDGE_BASE_URL}/api/approval`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        id: reqId,
        tool,
        summary,
        command,
        timeout,
        force_console: true,
      }),
      signal: AbortSignal.timeout((timeout + 5) * 1000),
    }).catch(() => {});

    // Wait 200ms so FastAPI registers `pending_approvals[reqId]` and broadcasts to pen
    await new Promise((r) => setTimeout(r, 200));
    const snap = await collectFullSnapshot();
    return makeToolResponse(`已发起测试审批 ${reqId}`, {
      action_ok: true,
      triggered_approval_id: reqId,
      ...snap,
    });
  },
);

// 12. app_bridge_action
server.registerTool(
  "app_bridge_action",
  {
    title: "执行守护服务辅助操作",
    description:
      "App-only: 执行 USB adb reverse 重连、清空多轮对话记忆、启停搜狗原厂 AI 复活网关或模拟语音指令",
    inputSchema: toolInput({
      action: z.enum([
        "adb_reverse",
        "clear_chat",
        "sogou_start",
        "sogou_stop",
        "simulate_voice",
        "refresh_quota",
        "toggle_voice_mode",
        "send_queued_now",
        "delete_queued_msg",
        "audio_stream_toggle",
        "audio_stream_start",
        "audio_stream_stop",
        "bt_scan",
        "bt_connect",
        "bt_disconnect",
        "bt_test_audio",
        "bt_open_win_settings",
      ]),
      mode: z.enum(["code_input", "agent_chat"]).optional(),
      text: z.string().optional(),
      mac: z.string().optional(),
      channel: z.number().int().min(1).max(30).optional(),
    }),
    _meta: APP_ONLY_META,
  },
  async ({ action, mode = "agent_chat", text = "", mac = "", channel = 1 }) => {
    try {
      let res = {};
      if (action === "adb_reverse") {
        res = await bridgeFetch("/api/adb/reverse", { method: "POST", timeoutMs: 6000 });
      } else if (action === "clear_chat") {
        res = await bridgeFetch("/api/chat/clear", { method: "POST", timeoutMs: 2500 });
      } else if (action === "sogou_start") {
        res = await bridgeFetch("/api/sogou-revival/start", { method: "POST", timeoutMs: 4000 });
      } else if (action === "sogou_stop") {
        res = await bridgeFetch("/api/sogou-revival/stop", { method: "POST", timeoutMs: 4000 });
      } else if (action === "refresh_quota") {
        res = await bridgeFetch("/api/quota/refresh", { method: "POST", timeoutMs: 3500 });
      } else if (action === "toggle_voice_mode") {
        res = await bridgeFetch("/api/voice/toggle_voice_mode", {
          method: "POST",
          body: {},
          timeoutMs: 4000,
        });
      } else if (action === "send_queued_now") {
        res = await bridgeFetch("/api/voice/send_queued_now", {
          method: "POST",
          body: {},
          timeoutMs: 4000,
        });
      } else if (action === "delete_queued_msg") {
        res = await bridgeFetch("/api/voice/delete_queued_msg", {
          method: "POST",
          body: {},
          timeoutMs: 4000,
        });
      } else if (action === "bt_scan") {
        res = await bridgeFetch("/api/bt/scan", {
          method: "POST",
          body: {},
          timeoutMs: 14000,
        });
      } else if (action === "bt_connect") {
        const norm = mac ? normalizeBtMac(mac) : "";
        if (mac && !norm) {
          throw new Error("蓝牙 MAC 地址格式应为 AA:BB:CC:DD:EE:FF");
        }
        res = await bridgeFetch("/api/bt/connect", {
          method: "POST",
          body: { mac: norm || mac, channel },
          timeoutMs: 24000,
        });
      } else if (action === "bt_disconnect") {
        res = await bridgeFetch("/api/bt/disconnect", {
          method: "POST",
          body: {},
          timeoutMs: 5000,
        });
      } else if (action === "bt_test_audio") {
        res = await bridgeFetch("/api/bt/test_audio", {
          method: "POST",
          body: {},
          timeoutMs: 10000,
        });
      } else if (action === "bt_open_win_settings") {
        res = await bridgeFetch("/api/bt/open_win_settings", {
          method: "POST",
          body: {},
          timeoutMs: 4000,
        });
      } else if (action === "audio_stream_toggle") {
        res = await bridgeFetch("/api/audio_stream/toggle", {
          method: "POST",
          body: {},
          timeoutMs: 5000,
        });
      } else if (action === "audio_stream_start") {
        res = await bridgeFetch("/api/audio_stream/start", {
          method: "POST",
          body: {},
          timeoutMs: 5000,
        });
      } else if (action === "audio_stream_stop") {
        res = await bridgeFetch("/api/audio_stream/stop", {
          method: "POST",
          body: {},
          timeoutMs: 4000,
        });
      } else if (action === "simulate_voice" && text.trim()) {
        res = await bridgeFetch("/api/test/ptt", {
          method: "POST",
          body: {
            mode,
            text: text.trim(),
            dry_run_input: true,
          },
          timeoutMs: 18000,
        });
      }
      const snap = await collectFullSnapshot();
      return makeToolResponse(`动作已完成: ${action}`, {
        action_ok: true,
        action_result: res,
        ...snap,
      });
    } catch (err) {
      const snap = await collectFullSnapshot();
      return makeToolResponse(
        String(err.message || err),
        { action_ok: false, action_error: String(err.message || err), ...snap },
        true,
      );
    }
  },
);

// 13. app_save_key_bindings
server.registerTool(
  "app_save_key_bindings",
  {
    title: "保存并下发 3D 魔棒按键映射",
    description:
      "App-only: 调用 POST /api/key-bindings 持久化按键绑定并实时通过 TCP/Wi-Fi/蓝牙广播给词典笔 vibewandd",
    inputSchema: toolInput({
      default_mode: z.record(z.string(), z.string()).optional(),
      mouse_mode: z.record(z.string(), z.string()).optional(),
    }),
    _meta: APP_ONLY_META,
  },
  async ({ default_mode = {}, mouse_mode = {} } = {}) => {
    const payload = { default_mode, mouse_mode };
    try {
      let res = {};
      try {
        res = await bridgeFetch("/api/key-bindings", {
          method: "POST",
          body: payload,
          timeoutMs: 2500,
        });
      } catch {
        updateDiskConfigOffline({ key_bindings: payload });
      }
      const snap = await collectFullSnapshot();
      return makeToolResponse("按键分配已同步下发", {
        action_ok: true,
        binding_result: res,
        ...snap,
      });
    } catch (err) {
      const snap = await collectFullSnapshot();
      return makeToolResponse(
        String(err.message || err),
        { action_ok: false, action_error: String(err.message || err), ...snap },
        true,
      );
    }
  },
);

async function main() {
  const transport = new StdioServerTransport();
  await server.connect(transport);
  // Immediately sync fresh Antigravity LS address & CSRF token to running host-bridge on MCP startup (#215)
  pushFreshLsCredentialsToBridge({ force: true }).catch(() => {});
}

main().catch((err) => {
  console.error("[wand_console MCP error]", err);
  process.exit(1);
});
