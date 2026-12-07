/**
 * TEEMO VIBE WAND — Logitech G HUB Flagship Peripheral Driver UI (`ui://vibe-wand/console.html`).
 *
 * Built with `@modelcontextprotocol/ext-apps` + Three.js PBR `Wand3DMapper`:
 * - Zero direct `fetch()` inside the iframe (100% CSP `default-src 'none'` safe)
 * - Full G HUB visual architecture: #000000 obsidian stage, 56px #00B8FC electric-blue
 *   vertical icon rail, TEEMO VIBE WAND bold top bar, and #16181C floating panels
 * - Live bidirectional sync of 3D key bindings, DPI/optical mouse, TTS voices,
 *   SenseVoice 68ms ASR, subscription quota, dangerous command approvals & Sogou revival
 */

import { App, applyHostStyleVariables } from "@modelcontextprotocol/ext-apps";
import { COMMAND_BY_ID, mountWand3DMapper } from "../wand3d/Wand3DMapper.ts";

const SPRITES = (typeof window !== "undefined" && window.__AGY_SPRITES__) || {};

// -------------------- UI <-> Firmware/Host-Bridge Key Binding Mapping --------------------

const LEGACY_TO_W3D_CMD = {
  code_input: "ptt_code_input",
  agent_chat: "ptt_agent_chat",
  approval_ui: "approve_deny_touch",
  mouse_mode: "enter_mouse_mode",
  optical_move: "optical_flow_move",
  mouse_left_hold: "mouse_drag",
  mouse_wheel: "mouse_scroll",
};

function normCmdFor3D(val, fallback) {
  if (!val) return fallback;
  if (val in COMMAND_BY_ID) return val;
  if (val in LEGACY_TO_W3D_CMD) return LEGACY_TO_W3D_CMD[val];
  return val;
}

function toBridgeKeyBindings(uiBindings) {
  const dm = { ...(uiBindings?.default_mode || {}) };
  const mm = { ...(uiBindings?.mouse_mode || {}) };
  if (dm.power === "screen_sleep_wake") dm.power = "";
  return {
    default_mode: dm,
    mouse_mode: mm,
  };
}

function fromBridgeKeyBindings(raw) {
  if (!raw || typeof raw !== "object") return undefined;
  const dm = raw.default_mode || {};
  const mm = raw.mouse_mode || {};
  const rawPower = dm.power ?? dm.power_red;
  return {
    default_mode: {
      vol_up: normCmdFor3D(dm.vol_up, "ptt_code_input"),
      vol_down: normCmdFor3D(dm.vol_down, "ptt_agent_chat"),
      power:
        !rawPower || rawPower === "screen_sleep_wake"
          ? ""
          : normCmdFor3D(rawPower, ""),
      screen_touch: normCmdFor3D(
        dm.screen_touch || dm.touch_screen,
        "approve_deny_touch",
      ),
      tip_trigger: normCmdFor3D(
        dm.tip_trigger || dm.tip_switch,
        "enter_mouse_mode",
      ),
      optical_sensor: normCmdFor3D(dm.optical_sensor, "toggle_led_fill"),
    },
    mouse_mode: {
      vol_up: normCmdFor3D(mm.vol_up, "mouse_drag"),
      vol_down: normCmdFor3D(mm.vol_down, "mouse_right"),
      power: normCmdFor3D(mm.power || mm.power_red, "mouse_right"),
      screen_touch: normCmdFor3D(
        mm.screen_touch || mm.touch_screen,
        "mouse_scroll",
      ),
      tip_trigger: normCmdFor3D(
        mm.tip_trigger || mm.tip_double,
        "mouse_left",
      ),
      optical_sensor: normCmdFor3D(
        mm.optical_sensor || mm.tip_sensor,
        "optical_flow_move",
      ),
    },
  };
}

// -------------------- Global UI State --------------------

const state = {
  connectedToHost: false,
  capabilities: {},
  snapshot: null,
  activeModule: "keys", // "keys" | "dpi" | "voice" | "approval" | "settings"
  voiceSubTab: "tts", // "tts" | "asr" | "quota"
  popoverOpen: false,
  pollInFlight: false,
  busyAction: false,
  toast: null,
  petHappyUntil: 0,
  petBlinkTick: 0,
  petPreviewPose: null,
  lastHwMouseActive: undefined,
  lastBindingsSig: "",
  lastNonZeroVolume: 80,
  btScanning: false,
  btConnectingMac: "",
  btDevices: [],
  btFeedback: null,
  lastQuotaSyncTime: "",
  dirtyInputs: new Set(),
  wand3d: null,
};

const app = new App(
  { name: "TEEMO VIBE WAND", version: "1.0.0" },
  { autoResize: true },
);

function esc(val) {
  return String(val ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function showToast(msg, isError = false) {
  state.toast = { msg: String(msg), isError, ts: Date.now() };
  const slot = document.getElementById("toast-slot");
  if (slot) {
    slot.innerHTML = `<div class="gh-toast ${isError ? "error" : ""}">${esc(msg)}</div>`;
  }
  setTimeout(() => {
    if (state.toast && Date.now() - state.toast.ts >= 3100) {
      state.toast = null;
      const s = document.getElementById("toast-slot");
      if (s) s.innerHTML = "";
    }
  }, 3200);
}

async function invokeAppTool(name, args = {}, { silent = false } = {}) {
  if (!state.connectedToHost) {
    if (!silent) showToast("演示预览模式：变更已在前端即时生效");
    return null;
  }
  if (!silent) state.busyAction = true;
  try {
    const res = await app.callServerTool({ name, arguments: args });
    const sc = res?.structuredContent;
    if (sc && (sc.status || sc.bridge_online !== undefined)) {
      ingestSnapshot(sc);
    }
    if (res?.isError || sc?.action_ok === false) {
      const errText =
        sc?.action_error || res?.content?.[0]?.text || `操作失败 (${name})`;
      if (!silent) showToast(errText, true);
      return sc || null;
    }
    return sc || res;
  } catch (err) {
    if (!silent) showToast(`调用异常: ${err?.message || err}`, true);
    return null;
  } finally {
    if (!silent) state.busyAction = false;
  }
}

async function ensureBridgeRunning() {
  if (!state.connectedToHost || state.snapshot?.bridge_online) return true;
  showToast("正在后台无窗口拉起 Host Bridge 守护进程...");
  const sc = await invokeAppTool("app_start_bridge", { with_sogou_revival: true });
  return Boolean(sc?.bridge_online);
}

// -------------------- DOM Skeleton (Logitech G HUB Layout) --------------------

function mountSkeleton() {
  const root = document.getElementById("app");
  root.innerHTML = `
    <!-- Top Minimalist G HUB Hardware Bar -->
    <header class="gh-topbar">
      <div class="gh-top-left">
        <button id="btn-top-refresh" class="gh-back-btn" title="同步设备与守护进程状态">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
            <path d="M19 12H5"></path>
            <path d="M12 19l-7-7 7-7"></path>
          </svg>
        </button>
        <h1 class="gh-device-title">
          TEEMO VIBE WAND
          <span class="gh-device-model">S10 · TR205 LIGHTSPEED</span>
        </h1>
      </div>

      <div class="gh-top-right">
        <div id="urgent-pill-slot"></div>

        <button id="btn-top-vmode-chip" class="gh-top-vmode-chip" type="button" title="点击切换『音量-』按键模式：Agent 对话 vs Antigravity 原生 Voice Mode">
          <span id="top-vmode-label">VOL- · Agent 对话</span>
        </button>

        <div class="gh-profile-wrap">
          <button id="btn-profile-pill" class="gh-profile-pill" type="button">
            <span class="gh-profile-pill-left">
              <span id="top-status-dot" class="gh-status-dot"></span>
              <span id="top-profile-text">桌面: Vibe Coding · 待连接</span>
            </span>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2">
              <polyline points="6 9 12 15 18 9"></polyline>
            </svg>
          </button>

          <div id="profile-popover" class="gh-popover">
            <div style="font-weight:700;color:#fff;font-size:13px;">连接与守护服务控制</div>
            <div class="gh-popover-row">
              <span>Host Bridge (:8765)</span>
              <strong id="pop-bridge-st" style="color:var(--gh-blue);">检测中</strong>
            </div>
            <div class="gh-popover-row">
              <span>词典笔链路</span>
              <strong id="pop-pen-st">待握手</strong>
            </div>
            <div class="gh-popover-row">
              <span>蓝牙无线通道</span>
              <strong id="pop-bt-st" style="color:var(--gh-text-muted);">未连接</strong>
            </div>
            <div class="gh-popover-row">
              <span>订阅剩余额度</span>
              <strong id="pop-quota-st">--%</strong>
            </div>
            <div class="gh-vol-card" style="margin:2px 0;padding:8px 10px;">
              <div class="gh-vol-head">
                <span class="gh-vol-title">魔棒扬声器音量</span>
                <span id="pop-vol-pct" class="gh-vol-pct">80%</span>
              </div>
              <div class="gh-vol-controls">
                <button type="button" id="btn-pop-mute" class="gh-mute-btn" title="一键静音 / 恢复音量"></button>
                <input type="range" id="inp-pop-vol" class="gh-vol-slider" min="0" max="100" step="1" value="80" />
              </div>
            </div>
            <div class="gh-seg-card" style="margin:2px 0;padding:8px 10px;">
              <div class="gh-vol-head">
                <span class="gh-vol-title">音量- 按键模式</span>
              </div>
              <div class="gh-seg-track" data-role="vdown-seg">
                <button type="button" class="gh-seg-btn active" data-vdmode="agent_chat">Agent 对话</button>
                <button type="button" class="gh-seg-btn" data-vdmode="voice_mode">Voice Mode 连续</button>
              </div>
            </div>
            <div id="pop-port-warn" style="display:none;font-size:11px;color:var(--gh-warn);background:rgba(255,176,32,0.1);padding:6px 8px;border-radius:6px;"></div>
            <div style="display:flex;flex-direction:column;gap:6px;margin-top:4px;">
              <button id="btn-pop-start-bridge" class="gh-btn gh-btn-blue" type="button">🚀 启动 / 唤醒守护服务</button>
              <button id="btn-pop-bt-jump" class="gh-btn" type="button">📶 蓝牙搜索与一键连接</button>
              <button id="btn-pop-restart-bridge" class="gh-btn" type="button">🔄 重启桌面桥接 (修复光标/笔鼠)</button>
              <button id="btn-pop-adb" class="gh-btn" type="button">🔌 建立 USB ADB 端口映射</button>
              <button id="btn-pop-test-apr" class="gh-btn" type="button">🧪 发送模拟高危命令审批</button>
              <button id="btn-pop-open-web" class="gh-btn" type="button" style="display:none;">🌐 浏览器打开 :8765 控制台</button>
            </div>
          </div>
        </div>

        <button id="btn-avatar-jump" class="gh-avatar-btn" title="查看桌宠「小反 Agy」与语音引擎">
          ${SPRITES.idle_smile ? `<img src="${SPRITES.idle_smile}" alt="Agy" />` : `<span>✦</span>`}
        </button>
      </div>
    </header>

    <!-- Prominent Isolated Desktop Warning Slot -->
    <div id="isolated-desktop-slot"></div>

    <!-- Main Body: 56px Left Icon Rail + Full-Bleed Obsidian Workspace -->
    <div class="gh-body">
      <nav class="gh-rail" aria-label="G HUB 主模块导航">
        <div class="gh-rail-top">
          <!-- 1. Key Assignments (Default Home: G HUB [+] square icon) -->
          <button class="gh-rail-btn active" data-mod="keys" title="按键分配 (3D 魔棒交互映射)">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <rect x="4" y="4" width="16" height="16" rx="2.5"></rect>
              <line x1="12" y1="8.5" x2="12" y2="15.5"></line>
              <line x1="8.5" y1="12" x2="15.5" y2="12"></line>
            </svg>
          </button>

          <!-- 2. Sensitivity / Optical Pen Mouse (G HUB 4-way crosshair icon) -->
          <button class="gh-rail-btn" data-mod="dpi" title="灵敏度 (DPI) · 120fps 光学笔鼠调校">
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 3l2.2 2.5L12 8 9.8 5.5 12 3z"></path>
              <path d="M12 16l2.2 2.5L12 21l-2.2-2.5L12 16z"></path>
              <path d="M3 12l2.5-2.2L8 12l-2.5 2.2L3 12z"></path>
              <path d="M16 12l2.5-2.2L21 12l-2.5 2.2L16 12z"></path>
              <circle cx="12" cy="12" r="1.4" fill="currentColor"></circle>
            </svg>
          </button>

          <!-- 3. Voice Studio & Pet Agy -->
          <button class="gh-rail-btn" data-mod="voice" title="语音引擎 · TTS 音色 · 桌宠「小反 Agy」">
            <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <rect x="9" y="2" width="6" height="12" rx="3"></rect>
              <path d="M5 10a7 7 0 0 0 14 0"></path>
              <line x1="12" y1="19" x2="12" y2="22"></line>
            </svg>
          </button>

          <!-- 4. Command Approvals & Sogou Stock Revival -->
          <button class="gh-rail-btn" data-mod="approval" title="高危命令触控审批 · 语音历史 · 搜狗停服复活">
            <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"></path>
              <polyline points="9 12 11 14 15 10"></polyline>
            </svg>
            <span id="rail-apr-dot" class="gh-rail-dot" style="display:none;"></span>
          </button>
        </div>

        <div class="gh-rail-bottom">
          <!-- Bottom Gear Box (Exact G HUB bottom-left settings square) -->
          <button class="gh-rail-btn gear-box" data-mod="settings" title="桌面桥接、无线蓝牙与直连 Antigravity 设置">
            <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round">
              <circle cx="12" cy="12" r="3"></circle>
              <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.09a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.09a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"></path>
            </svg>
          </button>
        </div>
      </nav>

      <main class="gh-workspace">
        <!-- ==================== MODULE 1: 3D KEY MAPPER (DEFAULT) ==================== -->
        <div id="view-keys" class="gh-view active"></div>

        <!-- ==================== MODULE 2: DPI & 120FPS OPTICAL PEN MOUSE ==================== -->
        <div id="view-dpi" class="gh-view">
          <div class="gh-split">
            <aside class="gh-panel">
              <div class="gh-panel-head">
                <h2 class="gh-panel-title">灵敏度 (DPI)</h2>
                <span style="font-size:11px;color:var(--gh-blue);font-weight:700;">OV7251</span>
              </div>
              <p class="gh-hint">压下词典笔尖微动开关自动点亮双补光灯，切入 120fps 全局快门光学笔鼠模式。</p>

              <div class="gh-section-label">
                <span>DPI 档位预设</span>
                <span id="lbl-dpi-mult" style="color:var(--gh-blue);">1.0x</span>
              </div>
              <div class="gh-row-list" id="dpi-preset-list">
                <button type="button" class="gh-list-row" data-dpi="600" data-sens="0.5">
                  <div>
                    <div class="gh-row-primary">◆ 600 DPI</div>
                    <div class="gh-row-secondary">精细像素级修图 / 框选</div>
                  </div>
                  <span class="gh-row-tag">0.5x</span>
                </button>
                <button type="button" class="gh-list-row active" data-dpi="1200" data-sens="1.0">
                  <div>
                    <div class="gh-row-primary">◆ 1200 DPI (默认)</div>
                    <div class="gh-row-secondary">1080P / 2K 标准桌面操控</div>
                  </div>
                  <span class="gh-row-tag">1.0x</span>
                </button>
                <button type="button" class="gh-list-row" data-dpi="1800" data-sens="1.5">
                  <div>
                    <div class="gh-row-primary">◆ 1800 DPI</div>
                    <div class="gh-row-secondary">4K 显示器高速巡航</div>
                  </div>
                  <span class="gh-row-tag">1.5x</span>
                </button>
                <button type="button" class="gh-list-row" data-dpi="2600" data-sens="2.2">
                  <div>
                    <div class="gh-row-primary">◆ 2600 DPI</div>
                    <div class="gh-row-secondary">双屏超大幅面瞬移</div>
                  </div>
                  <span class="gh-row-tag">2.2x</span>
                </button>
              </div>

              <div class="gh-section-label" style="margin-top:16px;">
                <span>报告率 (每秒)</span>
                <span style="color:#fff;">120 Hz 原生满帧</span>
              </div>
              <div style="display:flex;gap:6px;margin-bottom:12px;">
                <span class="gh-view-pill">60</span>
                <span class="gh-view-pill active">120 RPS</span>
              </div>

              <div class="gh-switch-row">
                <div>
                  <div class="gh-switch-label">启用笔尖压感光学笔鼠</div>
                  <div class="gh-switch-sub">KEY_CAMERA(212) 压下接管光标</div>
                </div>
                <label class="gh-switch">
                  <input type="checkbox" id="chk-mouse-enabled" checked />
                  <span class="gh-switch-track"></span>
                </label>
              </div>

              <div class="gh-switch-row">
                <div>
                  <div class="gh-switch-label">镜头 90° 顺时针坐标校准</div>
                  <div class="gh-switch-sub">适配 S10 横置微距传感器 (swap_xy)</div>
                </div>
                <label class="gh-switch">
                  <input type="checkbox" id="chk-mouse-swapxy" checked />
                  <span class="gh-switch-track"></span>
                </label>
              </div>

              <div style="margin-top:12px;">
                <div class="gh-section-label">
                  <span>笔尖双 SMD LED 补光灯亮度</span>
                  <strong id="lbl-led-val" style="color:#fff;">210 / 255</strong>
                </div>
                <input type="range" id="inp-led-bright" class="gh-range" min="0" max="255" step="5" value="210" />
              </div>
            </aside>

            <section class="gh-stage">
              <div>
                <div class="gh-dpi-ruler-box">
                  <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;">
                    <div>
                      <div style="font-size:11.5px;color:var(--gh-text-muted);text-transform:uppercase;letter-spacing:0.08em;">DPI 光流速度刻度</div>
                      <div class="gh-dpi-big">
                        <span id="stage-dpi-number">1200</span>
                        <span class="gh-dpi-unit">DPI · 灵敏度 <span id="stage-sens-number">1.0</span>x</span>
                      </div>
                    </div>
                    <div style="text-align:right;font-size:12px;color:var(--gh-text-muted);">
                      <div>实时已收光流帧：<strong id="kpi-mouse-pkts" style="color:#fff;">0</strong></div>
                      <div>传感器：<strong>OV7251 128×96 @ 119.1fps (曝光 1.03ms)</strong></div>
                    </div>
                  </div>

                  <input type="range" id="inp-mouse-sens" class="gh-range" min="0.4" max="2.5" step="0.1" value="1.0" />
                  <div class="gh-dpi-ticks">
                    <span>400</span>
                    <span>800</span>
                    <span>1200</span>
                    <span>1600</span>
                    <span>2000</span>
                    <span>2400</span>
                    <span>3000</span>
                  </div>
                </div>

                <div class="gh-glide-pad" id="glide-pad">
                  <canvas id="glide-canvas" class="gh-glide-canvas"></canvas>
                  <div class="gh-glide-overlay">
                    <strong style="color:#fff;">光流轨迹实时测试靶场</strong> · 在此区域滑动笔鼠或鼠标，实时检验顺滑度与左右键响应
                    <span id="glide-delta-readout" style="margin-left:10px;color:var(--gh-blue);font-family:var(--gh-mono);">dx: 0, dy: 0</span>
                  </div>
                </div>
              </div>

              <div style="display:flex;align-items:center;justify-content:space-between;padding-top:12px;color:var(--gh-text-muted);font-size:11.5px;">
                <span>手势速查：双戳笔尖 = 左键单击 · 压笔尖按音量+ = 左键拖拽 · 音量-/电源键 = 右键 · 触控屏上下滑 = 滚轮</span>
                <span id="dpi-active-pill" class="gh-view-pill">待命</span>
              </div>
            </section>
          </div>
        </div>

        <!-- ==================== MODULE 3: VOICE STUDIO & PET AGY ==================== -->
        <div id="view-voice" class="gh-view">
          <div class="gh-split">
            <aside class="gh-panel">
              <div class="gh-panel-head">
                <h2 class="gh-panel-title">语音与桌宠</h2>
              </div>

              <div class="gh-subtabs" id="voice-subtabs">
                <button type="button" class="gh-subtab active" data-vtab="tts">音色分配</button>
                <button type="button" class="gh-subtab" data-vtab="asr">极速识别</button>
                <button type="button" class="gh-subtab" data-vtab="quota">订阅额度</button>
              </div>

              <!-- Subtab 1: TTS Voices & Speaker Volume -->
              <div id="vpane-tts">
                <div class="gh-vol-card">
                  <div class="gh-vol-head">
                    <span class="gh-vol-title">魔棒扬声器音量</span>
                    <span id="lbl-speaker-vol" class="gh-vol-pct">80%</span>
                  </div>
                  <div class="gh-vol-controls">
                    <button type="button" id="btn-speaker-mute" class="gh-mute-btn" title="一键静音 / 取消静音"></button>
                    <input type="range" id="inp-speaker-vol" class="gh-vol-slider" min="0" max="100" step="1" value="80" />
                  </div>
                </div>

                <!-- Bidirectional Chime & TTS Notification Selectors (#180, synced with pen 设置 → 提示音) -->
                <div id="notify-sound-card" class="gh-seg-card">
                  <div class="gh-vol-head">
                    <span class="gh-vol-title">提示音与播报提醒</span>
                    <span style="font-size:10px;color:var(--gh-blue);font-weight:700;">与笔端双向同步</span>
                  </div>

                  <div style="font-size:11px;color:#cfd7e4;font-weight:600;margin-top:1px;">任务完成提醒</div>
                  <div class="gh-seg-track gh-seg-track-3" data-role="notify-complete-seg">
                    <button type="button" class="gh-seg-btn active" data-ncomp="off">静音</button>
                    <button type="button" class="gh-seg-btn" data-ncomp="chime">提示音</button>
                    <button type="button" class="gh-seg-btn" data-ncomp="tts">语音("任务已完成")</button>
                  </div>

                  <div style="font-size:11px;color:#cfd7e4;font-weight:600;margin-top:3px;">需要审批提醒</div>
                  <div class="gh-seg-track gh-seg-track-3" data-role="notify-approval-seg">
                    <button type="button" class="gh-seg-btn" data-napr="off">静音</button>
                    <button type="button" class="gh-seg-btn" data-napr="chime">提示音</button>
                    <button type="button" class="gh-seg-btn active" data-napr="tts">语音("请审批")</button>
                  </div>
                </div>

                <!-- Segmented Toggle: Agent Chat vs Native Antigravity Voice Mode -->
                <div class="gh-seg-card">
                  <div class="gh-vol-head">
                    <span class="gh-vol-title">『音量-』对话模式</span>
                    <span id="lbl-vdown-badge" style="font-size:10.5px;color:var(--gh-blue);font-weight:700;">按住对话</span>
                  </div>
                  <div class="gh-seg-track" data-role="vdown-seg">
                    <button type="button" class="gh-seg-btn active" data-vdmode="agent_chat">Agent 对话</button>
                    <button type="button" class="gh-seg-btn" data-vdmode="voice_mode">Voice Mode 连续对话</button>
                  </div>
                  <div id="lbl-vdown-desc" style="font-size:11px;color:var(--gh-text-muted);line-height:1.4;">
                    按住 音量- 录音发进对话框，完成后语音念出 Antigravity 真实回复。
                  </div>
                  <button type="button" id="btn-toggle-native-vmode" class="gh-btn gh-btn-sm" style="width:100%;margin-top:2px;">
                    立即开关 Antigravity Voice Mode
                  </button>
                </div>

                <!-- Voice Mode live audio stream -> wand speaker (WASAPI loopback -> UDP :8769) -->
                <div class="gh-seg-card">
                  <div class="gh-vol-head">
                    <span class="gh-vol-title">魔棒实时音频流</span>
                    <span id="lbl-astream-state" style="font-size:10.5px;font-weight:700;color:var(--gh-text-muted);">待机</span>
                  </div>
                  <button type="button" id="btn-astream-toggle" class="gh-btn gh-btn-sm" style="width:100%;">
                    魔棒实时音频流：待机
                  </button>
                  <div class="gh-switch-row" style="padding:6px 0;">
                    <div>
                      <div class="gh-switch-label" style="font-size:11.5px;">从魔棒进 Voice Mode 时自动将声音推到魔棒喇叭</div>
                    </div>
                    <label class="gh-switch">
                      <input type="checkbox" id="chk-astream-auto" checked />
                      <span class="gh-switch-track"></span>
                    </label>
                  </div>
                  <div class="gh-switch-row" style="padding:6px 0;border-top:1px solid rgba(255,255,255,0.05);">
                    <div>
                      <div class="gh-switch-label" style="font-size:11.5px;">蓝牙已连接时，Voice Mode 直接从笔端发声</div>
                      <div class="gh-switch-sub" style="font-size:10.5px;">无 Wi-Fi 时自动经蓝牙 RFCOMM 通道低延迟推流</div>
                    </div>
                    <label class="gh-switch">
                      <input type="checkbox" id="chk-bt-vmode-voice" checked />
                      <span class="gh-switch-track"></span>
                    </label>
                  </div>
                  <div style="display:flex;gap:6px;margin:2px 0 4px;">
                    <button type="button" id="btn-voice-jump-bt" class="gh-btn gh-btn-sm" style="flex:1;">📶 蓝牙扫描与连接</button>
                    <button type="button" id="btn-voice-bt-test" class="gh-btn gh-btn-sm" style="flex:1;">🔊 测试笔端发声</button>
                  </div>
                  <div class="gh-section-label" style="margin:2px 0;"><span>音频抓取通道</span></div>
                  <select id="sel-astream-device" class="gh-select">
                    <option value="default">默认扬声器</option>
                  </select>
                  <div style="font-size:10.5px;color:var(--gh-text-muted);line-height:1.45;">
                    若要电脑完全静音、仅魔棒发声，可在 Win11 音量合成器把 Antigravity 输出设为 Steam Streaming Speakers 并在此选择它。
                  </div>
                </div>

                <p class="gh-hint">点击选择魔棒语音播报音色，支持本机 &lt;50ms 离线「思思」与高拟真「晓伊」等云端神经音色。</p>
                <div id="voice-list-rows" class="gh-row-list"></div>

                <div class="gh-section-label" style="margin-top:14px;">
                  <span>自定义音色 ID</span>
                </div>
                <div style="display:flex;gap:6px;">
                  <input type="text" id="inp-custom-voice" class="gh-input" placeholder="如 zh-CN-XiaoyiNeural" />
                  <button type="button" id="btn-apply-voice" class="gh-btn gh-btn-sm" style="height:34px;">应用</button>
                </div>

                <div class="gh-section-label" style="margin-top:14px;">
                  <span>语音播报试听</span>
                </div>
                <input type="text" id="inp-tts-sample" class="gh-input" value="你好呀！我是星晶小反 Agy，你的 Vibe Coding 魔棒随时待命！" />
                <button type="button" id="btn-test-tts" class="gh-btn gh-btn-blue" style="width:100%;margin-top:8px;">🔊 立即推送魔棒播报</button>
              </div>

              <!-- Subtab 2: SenseVoice ASR -->
              <div id="vpane-asr" style="display:none;">
                <p class="gh-hint">SenseVoiceSmall (int8 · 228MB) 已本地预热，实测转写耗时 ~68ms，松开音量+瞬间全局光标出字。</p>
                <div class="gh-section-label">
                  <span>离线/云端识别后端</span>
                  <span id="lbl-asr-lat" style="color:var(--gh-ok);">~68 ms</span>
                </div>
                <select id="sel-asr-engine" class="gh-select">
                  <option value="auto">自动优选 (SenseVoiceSmall int8 极速离线)</option>
                  <option value="sherpa_sensevoice">强制 SenseVoiceSmall (sherpa-onnx)</option>
                  <option value="faster_whisper">Faster-Whisper 本地模型</option>
                  <option value="windows_sapi">Windows 原生语音兜底</option>
                </select>

                <div class="gh-switch-row" style="margin-top:10px;">
                  <div>
                    <div class="gh-switch-label">识别后自动回车发送</div>
                    <div class="gh-switch-sub">光标粘贴 Prompt 后自动敲击 Enter</div>
                  </div>
                  <label class="gh-switch">
                    <input type="checkbox" id="chk-auto-enter" />
                    <span class="gh-switch-track"></span>
                  </label>
                </div>

                <div class="gh-switch-row">
                  <div>
                    <div class="gh-switch-label">大模型口语智能润色</div>
                    <div class="gh-switch-sub">自动清理口头禅并修正代码标识符</div>
                  </div>
                  <label class="gh-switch">
                    <input type="checkbox" id="chk-asr-polish" />
                    <span class="gh-switch-track"></span>
                  </label>
                </div>
              </div>

              <!-- Subtab 3: Quota Calibration & Official Live Quotas -->
              <div id="vpane-quota" style="display:none;">
                <p class="gh-hint">已直连 Antigravity 官方实时额度接口 (<code>GetUserStatus</code>，每 10 秒自动静默同步上屏)。</p>
                <div class="gh-section-label">
                  <span id="lbl-quota-source">官方实时余量</span>
                  <button type="button" id="btn-refresh-live-quota" class="gh-btn gh-btn-sm">↻ 刷新实时额度</button>
                </div>
                <div id="lbl-quota-sync-ts" style="font-size:10.5px;color:var(--gh-text-muted);margin:-2px 0 6px;">
                  最近同步：刚刚刷新 · 官方 GetUserStatus
                </div>
                <div style="display:flex;align-items:baseline;justify-content:space-between;margin-bottom:6px;">
                  <strong id="lbl-quota-pct" style="color:var(--gh-blue);font-size:20px;">34%</strong>
                  <span id="lbl-quota-reset" style="font-size:11.5px;color:var(--gh-text-muted);">实时同步</span>
                </div>
                <div class="gh-meter" style="margin-bottom:12px;">
                  <div id="quota-bar-fill" class="gh-meter-fill" style="width:34%;"></div>
                </div>

                <div id="real-quotas-list" class="gh-row-list" style="max-height:175px;overflow-y:auto;margin-bottom:12px;"></div>

                <div class="gh-section-label">
                  <span>离线备用校准滑块</span>
                  <span id="lbl-quota-slider">85%</span>
                </div>
                <input type="range" id="inp-quota-slider" class="gh-range" min="0" max="100" step="1" value="85" />

                <div style="display:flex;gap:6px;margin:10px 0;">
                  <button type="button" class="gh-btn gh-btn-sm" data-qpreset="100" style="flex:1;">100%</button>
                  <button type="button" class="gh-btn gh-btn-sm" data-qpreset="85" style="flex:1;">85%</button>
                  <button type="button" class="gh-btn gh-btn-sm" data-qpreset="50" style="flex:1;">50%</button>
                  <button type="button" class="gh-btn gh-btn-sm" data-qpreset="20" style="flex:1;">20%</button>
                </div>
                <button type="button" id="btn-save-quota" class="gh-btn" style="width:100%;">手动覆盖校准值</button>
              </div>
            </aside>

            <section class="gh-stage">
              <div style="display:flex;align-items:center;justify-content:space-between;">
                <span style="font-size:12px;color:var(--gh-text-muted);">实机 1:1 竖屏 <code>170×320</code> HUD 实时镜像 · <strong>星晶四角星核 ✦ 小反 (Agy)</strong></span>
                <span id="voice-active-pill" class="gh-view-pill">当前音色：思思离线</span>
              </div>

              <div class="gh-pet-showcase">
                <div class="gh-s10-portrait-bezel">
                  <div class="gh-s10-screen">
                    <!-- Row 1: Top Status + View Title + 100% (No [词典] pill in topbar — matches #153/#155/#156) -->
                    <div class="gh-s10-topbar">
                      <span id="hud-mirror-conn">● Wi-Fi</span>
                      <span style="font-size:10px;color:#8e9bb0;font-weight:600;">全览模式</span>
                      <span id="hud-mirror-bat" style="color:#4ed6a5;">100% 🔋</span>
                    </div>

                    <!-- Row 2: Mode Capsule -->
                    <div id="hud-mirror-capsule" class="gh-s10-mode-pill">✦ 魔棒语音 · 小反 Agy</div>

                    <!-- Row 2.5: Live Active Conversation Bar (Matches #148/#150 Main.qml 1:1) -->
                    <div id="hud-mirror-conv" class="gh-s10-conv-bar" style="display:none;">
                      <span class="gh-s10-conv-dot"></span>
                      <span id="hud-mirror-conv-text" style="overflow:hidden;text-overflow:ellipsis;">当前: --</span>
                    </div>

                    <!-- Row 3: Gemini Star Mascot (220x220 1:1 Pixel Art) -->
                    <div class="gh-s10-pet-wrap" id="pet-pedestal" title="点击星晶小反 Agy 互动并同步到词典笔屏幕！">
                      <img id="stage-pet-img" class="gh-pet-img" style="width:128px;height:128px;" alt="Gemini Star Agy" />
                      <img id="stage-pet-halo" class="gh-pet-halo" style="width:104px;height:26px;" alt="" />
                    </div>

                    <!-- Row 4: 15 Silver/Copper Symmetric Waveform Bars -->
                    <div class="gh-s10-wave">
                      ${Array.from({ length: 15 })
                        .map((_, i) => {
                          const isCopper = i % 2 === 1;
                          const dist = Math.abs(i - 7);
                          const delay = (dist * 0.11).toFixed(2);
                          return `<span style="background:${isCopper ? "#e59a59" : "#dce6f2"};animation-delay:${delay}s;"></span>`;
                        })
                        .join("")}
                    </div>

                    <!-- Row 5: Two-Line Focus / Subtitle -->
                    <div id="hud-mirror-focus" class="gh-s10-focus">Vibe 魔棒已就绪</div>

                    <!-- Row 6: Bottom Quota Card (#13161C) -->
                    <div id="hud-mirror-qcard" class="gh-s10-quota-card">
                      <div style="display:flex;align-items:center;justify-content:space-between;font-size:10.5px;">
                        <span id="hud-mirror-model" style="color:#e6ecf5;font-weight:600;">gemini-2.5-pro</span>
                        <span id="hud-mirror-quota" style="color:#f4b881;font-weight:700;">余量 88%</span>
                      </div>
                      <div class="gh-s10-qbar">
                        <div id="hud-mirror-qfill" class="gh-s10-qfill" style="width:88%;"></div>
                      </div>
                      <div id="hud-mirror-last" style="font-size:9.5px;color:#7e8a9e;text-align:center;">
                        VOL+写码 · VOL-对话 · 压笔尖笔鼠
                      </div>
                      <div style="font-size:9px;color:#5b667a;text-align:center;margin-top:-2px;">
                        左右滑切换 6 视图 · 审批弹卡触屏确认
                      </div>
                    </div>

                    <!-- 6-dot horizontal card indicator (Matches #153 Main.qml) -->
                    <div style="display:flex;align-items:center;justify-content:center;gap:6px;height:8px;">
                      <span style="width:6px;height:6px;border-radius:50%;background:var(--gh-blue);"></span>
                      <span style="width:4px;height:4px;border-radius:50%;background:#2b3240;"></span>
                      <span style="width:4px;height:4px;border-radius:50%;background:#2b3240;"></span>
                      <span style="width:4px;height:4px;border-radius:50%;background:#2b3240;"></span>
                      <span style="width:4px;height:4px;border-radius:50%;background:#2b3240;"></span>
                      <span style="width:4px;height:4px;border-radius:50%;background:#2b3240;"></span>
                    </div>

                    <!-- Row 6 Alt: Approval Modal Card (Matches #53 Main.qml 1:1) -->
                    <div id="hud-mirror-aprcard" style="display:none;width:100%;border-radius:11px;background:#151218;border:2px solid #e08b4f;padding:9px 10px;flex-direction:column;gap:7px;">
                      <div style="font-size:10.5px;font-weight:700;color:#f4b881;">⚠ [run_command] 待触控确认</div>
                      <div id="hud-mirror-aprcmd" style="background:#090b10;border-radius:6px;padding:7px 8px;font-family:var(--gh-mono);font-size:9.5px;color:#e6ecf5;min-height:48px;word-break:break-all;">git push origin main</div>
                      <div style="display:grid;grid-template-columns:1fr 1fr;gap:7px;">
                        <span style="height:32px;border-radius:7px;background:#123326;border:1px solid #2ecc8f;color:#2ecc8f;font-weight:700;font-size:11px;display:flex;align-items:center;justify-content:center;">✓ 批准</span>
                        <span style="height:32px;border-radius:7px;background:#381519;border:1px solid #eb5757;color:#eb5757;font-weight:700;font-size:11px;display:flex;align-items:center;justify-content:center;">✕ 拒绝</span>
                      </div>
                    </div>
                  </div>
                </div>
              </div>

              <div style="display:flex;flex-direction:column;align-items:center;gap:10px;">
                <div class="gh-pill-group" id="pet-pose-pills">
                  <button type="button" class="gh-view-pill active" data-pose="auto">实时联动</button>
                  <button type="button" class="gh-view-pill" data-pose="code" data-push="listening">听写态</button>
                  <button type="button" class="gh-view-pill" data-pose="run" data-push="running">编码态</button>
                  <button type="button" class="gh-view-pill" data-pose="approval">审批警示</button>
                  <button type="button" class="gh-view-pill" data-pose="mouse">笔鼠飞行</button>
                </div>
              </div>
            </section>
          </div>
        </div>

        <!-- ==================== MODULE 4: APPROVAL GATE & SOGOU REVIVAL ==================== -->
        <div id="view-approval" class="gh-view">
          <div class="gh-split">
            <aside class="gh-panel">
              <div class="gh-panel-head">
                <h2 class="gh-panel-title">安全与复活</h2>
              </div>
              <p class="gh-hint">Antigravity 执行高危或越狱命令时，自动推送到词典笔触控屏与本面板等待授权；离线时零阻塞交回原生界面。</p>

              <div class="gh-switch-row">
                <div>
                  <div class="gh-switch-label">全命令魔棒触控审批</div>
                  <div class="gh-switch-sub">开启后所有 run_command 均需魔棒放行</div>
                </div>
                <label class="gh-switch">
                  <input type="checkbox" id="chk-approve-all" />
                  <span class="gh-switch-track"></span>
                </label>
              </div>

              <div class="gh-section-label" style="margin-top:12px;">
                <span>魔棒离线时回退策略</span>
              </div>
              <select id="sel-offline-fallback" class="gh-select">
                <option value="ask">转交 Antigravity 原生确认框 (ask · 推荐)</option>
                <option value="allow">自动放行 (allow)</option>
                <option value="deny">自动拦截 (deny)</option>
              </select>

              <button type="button" id="btn-trigger-approval" class="gh-btn" style="width:100%;margin-top:10px;">
                🧪 发送模拟高危命令审批弹窗
              </button>

              <div class="gh-section-label" style="margin-top:18px;">
                <span>原厂搜狗词典停服复活网关</span>
                <span id="lbl-sogou-badge" style="color:var(--gh-text-muted);">未启动</span>
              </div>
              <p class="gh-hint" style="margin-bottom:8px;">本地接管已停服的「问百科 (AI问答)」与「对话翻译」（HTTP :80/:8780 + WSS :443/:8783）。</p>
              <button type="button" id="btn-toggle-sogou" class="gh-btn gh-btn-blue" style="width:100%;">
                🔮 启动原厂 AI 复活网关
              </button>

              <div class="gh-section-label" style="margin-top:18px;">
                <span>模拟语音全链路自检</span>
                <button type="button" id="btn-clear-chat" class="gh-btn gh-btn-sm">清空记忆</button>
              </div>
              <select id="sel-sim-mode" class="gh-select" style="margin-bottom:6px;">
                <option value="agent_chat">模拟 音量- 智能体对话</option>
                <option value="code_input">模拟 音量+ 写码听写 (不注入按键)</option>
              </select>
              <div style="display:flex;gap:6px;">
                <input type="text" id="inp-sim-text" class="gh-input" placeholder="如：现在还剩多少额度？" />
                <button type="button" id="btn-sim-send" class="gh-btn" style="height:34px;">发送</button>
              </div>
            </aside>

            <section class="gh-stage" style="justify-content:flex-start;gap:14px;">
              <div style="display:flex;align-items:center;justify-content:space-between;">
                <h3 style="margin:0;font-size:15px;color:#fff;">实时待审批队列 & 语音对话流</h3>
                <span style="font-size:11.5px;color:var(--gh-text-muted);">Hooks Matcher: <code>run_command</code></span>
              </div>
              <div id="pending-approvals-box"></div>
              <div id="history-stream-box" style="flex:1;overflow-y:auto;"></div>
            </section>
          </div>
        </div>

        <!-- ==================== MODULE 5: SETTINGS (BOTTOM GEAR) ==================== -->
        <div id="view-settings" class="gh-view">
          <div class="gh-split">
            <aside class="gh-panel">
              <div class="gh-panel-head">
                <h2 class="gh-panel-title">设备设置</h2>
                <span style="font-size:11px;color:var(--gh-text-muted);">v1.0.0</span>
              </div>
              <p class="gh-hint">管理 Windows 桌面桥接守护服务、蓝牙无线通道，语音对话默认直连本地 Antigravity（免 API Key）。</p>

              <div class="gh-row-list">
                <div class="gh-list-row" style="cursor:default;">
                  <div>
                    <div class="gh-row-primary">硬件型号</div>
                    <div class="gh-row-secondary">搜狗糖猫词典笔 S10 (TR205 · RK3326)</div>
                  </div>
                  <span class="gh-row-tag">aarch64</span>
                </div>
                <div class="gh-list-row" style="cursor:default;">
                  <div>
                    <div class="gh-row-primary">语音对话通道</div>
                    <div class="gh-row-secondary">直连本地 Antigravity（免 API Key）</div>
                  </div>
                  <span class="gh-row-tag">DIRECT</span>
                </div>
                <div class="gh-list-row" style="cursor:default;">
                  <div>
                    <div class="gh-row-primary">桌面环境状态</div>
                    <div class="gh-row-secondary" id="set-usb-port-desc">WinSta0\\Default 真实交互桌面</div>
                  </div>
                  <span class="gh-row-tag" id="set-bridge-tag">检测中</span>
                </div>
              </div>

              <div style="display:flex;flex-direction:column;gap:8px;margin-top:16px;">
                <button type="button" id="btn-set-start-bridge" class="gh-btn gh-btn-blue">🚀 启动桌面桥接守护服务</button>
                <button type="button" id="btn-set-restart-bridge" class="gh-btn">🔄 重启桌面桥接 (恢复键盘打字/笔鼠)</button>
                <button type="button" id="btn-set-adb" class="gh-btn">🔌 手动建立 USB ADB 映射</button>
              </div>

              <!-- Conversation Surface Buttons (Hidden automatically in Global Left Sidebar view!) -->
              <div id="conv-cap-section" style="display:none;margin-top:18px;padding-top:14px;border-top:1px solid var(--gh-border);">
                <div class="gh-section-label"><span>当前会话联动 (Aux Pane)</span></div>
                <div style="display:flex;flex-direction:column;gap:7px;">
                  <button type="button" id="btn-send-conv-msg" class="gh-btn" style="display:none;">💬 发送魔棒状态摘要到当前对话</button>
                  <button type="button" id="btn-attach-conv-ctx" class="gh-btn" style="display:none;">📎 附加最近语音记录到下条消息</button>
                </div>
              </div>
            </aside>

            <section class="gh-stage" style="justify-content:flex-start;gap:14px;overflow-y:auto;">
              <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
                <h3 style="margin:0;font-size:16px;color:#fff;">蓝牙连接与音频 · 本地 Antigravity 直连设置</h3>
                <span style="font-size:11px;color:var(--gh-blue);font-family:var(--gh-mono);">SPP RFCOMM CH.1 · PCM 16kHz</span>
              </div>

              <div style="max-width:580px;display:flex;flex-direction:column;gap:13px;">
                <!-- Logitech G HUB Obsidian + Electric Blue Bluetooth Manager Card (#144) -->
                <div id="bt-manager-card" class="gh-bt-card">
                  <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;">
                    <div style="display:flex;align-items:center;gap:8px;">
                      <strong style="font-size:13.5px;color:#fff;">蓝牙连接与音频</strong>
                      <span id="bt-conn-badge" class="gh-bt-chip">未连接</span>
                    </div>
                    <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                      <button type="button" id="btn-bt-scan" class="gh-btn gh-btn-blue gh-btn-sm">🔍 扫描周边蓝牙</button>
                      <button type="button" id="btn-bt-quick-conn" class="gh-btn gh-btn-sm">⚡ 直连词典笔</button>
                      <button type="button" id="btn-bt-quick-disc" class="gh-btn gh-btn-sm" style="display:none;">断开蓝牙</button>
                      <button type="button" id="btn-bt-open-win" class="gh-btn gh-btn-sm" title="打开 Windows 原生蓝牙与设备管理页">⚙ 打开系统蓝牙设置</button>
                    </div>
                  </div>

                  <div id="bt-live-feedback" class="gh-bt-feedback" style="display:none;"></div>

                  <div class="gh-bt-status-bar">
                    <div>
                      <div style="font-size:11.5px;color:#e6ecf5;font-weight:600;">
                        词典笔蓝牙广播名：<span style="color:var(--gh-blue);">VibeCodingWand-TR205</span>
                      </div>
                      <div style="font-size:11px;color:var(--gh-text-muted);margin-top:2px;">
                        已知笔端 MAC：<code id="lbl-pen-bt-mac" class="gh-bt-mac-mono">AA:BB:CC:DD:EE:FF</code>
                        <span id="lbl-bt-transport-hint" style="margin-left:6px;color:var(--gh-text-dim);">· 支持免 Wi-Fi 控制与笔端语音输出</span>
                      </div>
                    </div>
                  </div>

                  <div class="gh-section-label" style="margin:2px 0 -2px;">
                    <span>周边蓝牙设备列表 (词典笔自动置顶高亮)</span>
                    <span id="lbl-bt-scan-count" style="font-size:10.5px;color:var(--gh-text-muted);">点击上方扫描获取周边设备</span>
                  </div>
                  <div id="bt-dev-list" class="gh-bt-dev-list"></div>

                  <div class="gh-switch-row" style="padding:8px 10px;border-radius:8px;background:#0a0c10;border:1px solid rgba(255,255,255,0.06);">
                    <div>
                      <div class="gh-switch-label">蓝牙已连接时，Voice Mode 直接从笔端发声</div>
                      <div class="gh-switch-sub">开启后即使无 Wi-Fi 局域网，也可通过蓝牙流式播放 Antigravity 实时语音与 TTS</div>
                    </div>
                    <label class="gh-switch">
                      <input type="checkbox" id="chk-bt-vmode-audio" checked />
                      <span class="gh-switch-track"></span>
                    </label>
                  </div>

                  <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap;">
                    <div style="display:flex;gap:6px;flex:1;min-width:240px;">
                      <input type="text" id="inp-bt-mac" class="gh-input" placeholder="AA:BB:CC:DD:EE:FF (手动指定蓝牙 MAC)" />
                      <button type="button" id="btn-bt-manual-conn" class="gh-btn gh-btn-sm" style="height:34px;white-space:nowrap;">指定 MAC 连接</button>
                    </div>
                    <button type="button" id="btn-bt-test-audio" class="gh-btn gh-btn-sm" style="height:34px;">🔊 测试笔端发声</button>
                  </div>
                </div>

                <div style="padding:11px 14px;border-radius:10px;background:rgba(0,184,252,0.08);border:1px solid rgba(0,184,252,0.24);font-size:12px;color:#dce6f2;">
                  <strong style="color:var(--gh-blue);">✦ 零配置直连本地 Antigravity（免 API Key）</strong><br />
                  按住词典笔 <strong>音量+</strong> 口述代码指令直接打入当前光标/输入框；按住 <strong>音量-</strong> 直接向电脑上的 Antigravity 发起对话或开关原生 Voice Mode，全程无需填写任何 API Key。
                </div>

                <div style="display:flex;align-items:flex-end;gap:10px;flex-wrap:wrap;">
                  <div style="flex:1;min-width:240px;">
                    <div class="gh-section-label"><span>音量- 语音对话路由模式</span></div>
                    <select id="sel-llm-provider" class="gh-select">
                      <option value="antigravity">直连本地 Antigravity（免 API Key · 默认推荐）</option>
                      <option value="local_only">仅本地硬件状态快查（电量/额度/切换音色）</option>
                    </select>
                  </div>
                  <button type="button" id="btn-save-settings" class="gh-btn gh-btn-blue" style="height:36px;padding:0 18px;">
                    💾 保存无线与路由设置
                  </button>
                </div>
              </div>
            </section>
          </div>
        </div>
      </main>
    </div>

    <div id="toast-slot"></div>
  `;

  mount3DKeyMapper();
  initGlideTestCanvas();
  bindAllEvents();
}

// -------------------- Mount @model-3d's Three.js PBR Key Mapper --------------------

function mount3DKeyMapper() {
  const container = document.getElementById("view-keys");
  if (!container) return;

  const initialBindings = fromBridgeKeyBindings(
    state.snapshot?.status?.key_bindings,
  );

  state.wand3d = mountWand3DMapper(container, {
    initialBindings,
    initialMode: "default_mode",
    sprites: SPRITES,
    initialTelemetry: {
      connected: Boolean(state.snapshot?.status?.connected),
      battery: state.snapshot?.status?.battery ?? 100,
      quotaPct: state.snapshot?.status?.quota?.quota_pct ?? 85,
      focus: state.snapshot?.status?.state?.focus || "Vibe 魔棒已就绪",
      model: state.snapshot?.status?.state?.model || "gemini-2.5-pro",
      conversationTitle:
        state.snapshot?.status?.state?.conversation_title ||
        state.snapshot?.status?.conversation_title ||
        "",
      connectionType: String(
        state.snapshot?.status?.transport || "USB-C",
      ).toUpperCase(),
    },
    onBindingsChange: async (newUiBindings) => {
      const bridgePayload = toBridgeKeyBindings(newUiBindings);
      state.lastBindingsSig = JSON.stringify(newUiBindings);
      await invokeAppTool("app_save_key_bindings", bridgePayload, {
        silent: true,
      });
      showToast("按键分配已保存并实时同步至魔棒固件");
    },
  });
}

// -------------------- Interactive 120fps Glide Test Canvas --------------------

function initGlideTestCanvas() {
  const pad = document.getElementById("glide-pad");
  const canvas = document.getElementById("glide-canvas");
  const readout = document.getElementById("glide-delta-readout");
  if (!pad || !canvas) return;

  const points = [];
  let lastX = null;
  let lastY = null;

  const resizeCanvas = () => {
    const rect = pad.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      canvas.width = Math.floor(rect.width * window.devicePixelRatio);
      canvas.height = Math.floor(rect.height * window.devicePixelRatio);
    }
  };
  window.addEventListener("resize", resizeCanvas);

  pad.addEventListener("pointermove", (e) => {
    const rect = pad.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    const dx = lastX !== null ? Math.round(x - lastX) : 0;
    const dy = lastY !== null ? Math.round(y - lastY) : 0;
    lastX = x;
    lastY = y;
    if (readout) readout.textContent = `dx: ${dx}, dy: ${dy}`;
    points.push({ x, y, t: performance.now(), down: e.buttons > 0 });
    if (points.length > 90) points.shift();
    drawTrail();
  });

  pad.addEventListener("pointerdown", (e) => {
    const rect = pad.getBoundingClientRect();
    points.push({
      x: e.clientX - rect.left,
      y: e.clientY - rect.top,
      t: performance.now(),
      click: true,
    });
    drawTrail();
  });

  function drawTrail() {
    if (canvas.width === 0) resizeCanvas();
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const dpr = window.devicePixelRatio || 1;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, canvas.width / dpr, canvas.height / dpr);

    const now = performance.now();
    for (let i = 1; i < points.length; i++) {
      const p0 = points[i - 1];
      const p1 = points[i];
      const age = (now - p1.t) / 1200;
      if (age > 1) continue;
      ctx.beginPath();
      ctx.moveTo(p0.x, p0.y);
      ctx.lineTo(p1.x, p1.y);
      ctx.strokeStyle = p1.down
        ? `rgba(229, 154, 89, ${(1 - age).toFixed(2)})`
        : `rgba(0, 184, 252, ${(1 - age).toFixed(2)})`;
      ctx.lineWidth = p1.down ? 3 : 2;
      ctx.lineCap = "round";
      ctx.stroke();

      if (p1.click) {
        ctx.beginPath();
        ctx.arc(p1.x, p1.y, 8 + age * 10, 0, Math.PI * 2);
        ctx.strokeStyle = `rgba(0, 184, 252, ${(1 - age).toFixed(2)})`;
        ctx.stroke();
      }
    }
  }
}

// -------------------- Event Handlers --------------------

function switchModule(mod) {
  if (!["keys", "dpi", "voice", "approval", "settings"].includes(mod)) return;
  state.activeModule = mod;
  document.querySelectorAll(".gh-rail-btn[data-mod]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.mod === mod);
  });
  document.querySelectorAll(".gh-view").forEach((v) => {
    v.classList.toggle("active", v.id === `view-${mod}`);
  });
  if (mod === "keys" && state.wand3d) {
    requestAnimationFrame(() => state.wand3d.resize());
  }
}

function bindAllEvents() {
  for (const id of [
    "inp-mouse-sens",
    "inp-led-bright",
    "inp-speaker-vol",
    "inp-pop-vol",
    "inp-custom-voice",
    "inp-tts-sample",
    "inp-quota-slider",
    "inp-sim-text",
    "inp-bt-mac",
  ]) {
    document.getElementById(id)?.addEventListener("input", () => {
      state.dirtyInputs.add(id);
    });
  }

  // Left 56px Rail navigation
  document.querySelectorAll(".gh-rail-btn[data-mod]").forEach((btn) => {
    btn.addEventListener("click", () => switchModule(btn.dataset.mod));
  });

  document.getElementById("btn-avatar-jump").addEventListener("click", () => {
    switchModule("voice");
  });

  document.getElementById("btn-top-refresh").addEventListener("click", async () => {
    await invokeAppTool("app_get_status", {});
    showToast("已同步最新硬件与守护服务状态");
  });

  // Top-right Profile Capsule Popover
  const pop = document.getElementById("profile-popover");
  document.getElementById("btn-profile-pill").addEventListener("click", (e) => {
    e.stopPropagation();
    state.popoverOpen = !state.popoverOpen;
    pop.classList.toggle("open", state.popoverOpen);
  });
  document.addEventListener("click", (e) => {
    if (state.popoverOpen && !e.target.closest(".gh-profile-wrap")) {
      state.popoverOpen = false;
      pop.classList.remove("open");
    }
  });

  const handleStartBridge = async () => {
    showToast("正在后台拉起桌面桥接守护服务...");
    const sc = await invokeAppTool("app_start_bridge", {
      with_sogou_revival: true,
      restart: false,
    });
    if (sc?.bridge_online) {
      showToast("桌面桥接守护服务已在线就绪 (:8765)");
    }
  };
  const handleRestartDesktopBridge = async () => {
    showToast("正在关闭旧实例并从真实桌面重新拉起桥接服务...");
    const sc = await invokeAppTool("app_start_bridge", {
      with_sogou_revival: true,
      restart: true,
    });
    if (sc?.bridge_online) {
      showToast("桌面桥接已在真实桌面重启完成，键盘输入与光学笔鼠已就绪！");
    }
  };
  document.getElementById("btn-pop-start-bridge").addEventListener("click", handleStartBridge);
  document.getElementById("btn-set-start-bridge").addEventListener("click", handleStartBridge);
  document.getElementById("btn-pop-restart-bridge")?.addEventListener("click", handleRestartDesktopBridge);
  document.getElementById("btn-set-restart-bridge")?.addEventListener("click", handleRestartDesktopBridge);

  const handleAdbReverse = async () => {
    await ensureBridgeRunning();
    const sc = await invokeAppTool("app_bridge_action", { action: "adb_reverse" });
    if (sc?.action_result?.ok) {
      showToast("USB ADB 端口映射建立成功！");
    } else {
      showToast(sc?.action_result?.reason || sc?.action_result?.stderr || "请检查 USB 数据线连接", true);
    }
  };
  document.getElementById("btn-pop-adb").addEventListener("click", handleAdbReverse);
  document.getElementById("btn-set-adb").addEventListener("click", handleAdbReverse);

  const handleTriggerApproval = async () => {
    await ensureBridgeRunning();
    switchModule("approval");
    state.popoverOpen = false;
    pop.classList.remove("open");
    await invokeAppTool("app_trigger_test_approval", {
      tool: "run_command",
      summary: "测试高危操作：推送远端分支并清理临时目录",
      command: "git push origin main && Remove-Item -Recurse -Force ./tmp_build",
      timeout: 45,
    });
    showToast("已发起高危命令审批弹窗（可在词典笔触控屏或右侧直接批准/拒绝）");
  };
  document.getElementById("btn-pop-test-apr").addEventListener("click", handleTriggerApproval);
  document.getElementById("btn-trigger-approval").addEventListener("click", handleTriggerApproval);

  document.getElementById("btn-pop-open-web").addEventListener("click", async () => {
    if (state.capabilities?.openLinks) {
      await app.openLink({ url: "http://127.0.0.1:8765" });
    }
  });

  // Module 2: DPI & Optical Pen Mouse
  document.querySelectorAll("#dpi-preset-list [data-dpi]").forEach((row) => {
    row.addEventListener("click", async () => {
      const dpi = Number(row.dataset.dpi);
      const sens = Number(row.dataset.sens);
      state.dirtyInputs.delete("inp-mouse-sens");
      document.getElementById("inp-mouse-sens").value = String(sens);
      syncDpiVisuals(dpi, sens);
      await invokeAppTool("app_update_config", {
        patch: { mouse_dpi: dpi, mouse_sensitivity: sens },
      });
      showToast(`光流灵敏度已切换为 ${dpi} DPI (${sens.toFixed(1)}x)`);
    });
  });

  const sensInput = document.getElementById("inp-mouse-sens");
  sensInput.addEventListener("input", () => {
    const sens = Number(sensInput.value);
    syncDpiVisuals(Math.round(sens * 1200), sens);
  });
  sensInput.addEventListener("change", async () => {
    const sens = Number(sensInput.value);
    const dpi = Math.round(sens * 1200);
    state.dirtyInputs.delete("inp-mouse-sens");
    await invokeAppTool("app_update_config", {
      patch: { mouse_sensitivity: sens, mouse_dpi: dpi },
    });
    showToast(`灵敏度已保存：${dpi} DPI (${sens.toFixed(1)}x)`);
  });

  document.getElementById("chk-mouse-enabled").addEventListener("change", async (e) => {
    await invokeAppTool("app_update_config", {
      patch: { mouse_enabled: e.target.checked },
    });
    showToast(`光学笔鼠已${e.target.checked ? "开启" : "关闭"}`);
  });

  document.getElementById("chk-mouse-swapxy").addEventListener("change", async (e) => {
    await invokeAppTool("app_update_config", {
      patch: { mouse_swap_xy: e.target.checked },
    });
    showToast("传感器 XY 旋转校准已更新");
  });

  const ledSlider = document.getElementById("inp-led-bright");
  ledSlider.addEventListener("input", () => {
    document.getElementById("lbl-led-val").textContent = `${ledSlider.value} / 255`;
  });
  ledSlider.addEventListener("change", async () => {
    state.dirtyInputs.delete("inp-led-bright");
    await invokeAppTool("app_update_config", {
      patch: { mouse_led_brightness: Number(ledSlider.value) },
    });
    showToast(`笔尖补光灯亮度已设为 ${ledSlider.value}`);
  });

  // Module 3: Voice & Pet Agy Subtabs
  document.getElementById("voice-subtabs").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-vtab]");
    if (!btn) return;
    state.voiceSubTab = btn.dataset.vtab;
    document.querySelectorAll("#voice-subtabs .gh-subtab").forEach((b) => {
      b.classList.toggle("active", b.dataset.vtab === state.voiceSubTab);
    });
    for (const k of ["tts", "asr", "quota"]) {
      document.getElementById(`vpane-${k}`).style.display =
        k === state.voiceSubTab ? "block" : "none";
    }
  });

  // Speaker Volume (0-100%) + Mute Toggle (Synced across Voice Panel & Top Popover)
  const commitSpeakerVolume = async (rawVol) => {
    const vol = Math.max(0, Math.min(100, Math.round(Number(rawVol))));
    if (vol > 0) state.lastNonZeroVolume = vol;
    state.dirtyInputs.delete("inp-speaker-vol");
    state.dirtyInputs.delete("inp-pop-vol");
    syncSpeakerVolumeUI(vol);
    await invokeAppTool("app_update_config", {
      speaker_volume: vol,
      patch: { speaker_volume: vol },
    });
    showToast(vol === 0 ? "魔棒扬声器已静音 (0%)" : `魔棒扬声器音量已设为 ${vol}%`);
  };

  for (const sliderId of ["inp-speaker-vol", "inp-pop-vol"]) {
    const el = document.getElementById(sliderId);
    el?.addEventListener("input", () => {
      const v = Math.max(0, Math.min(100, Math.round(Number(el.value))));
      if (v > 0) state.lastNonZeroVolume = v;
      syncSpeakerVolumeUI(v, sliderId);
    });
    el?.addEventListener("change", () => commitSpeakerVolume(el.value));
  }

  for (const muteBtnId of ["btn-speaker-mute", "btn-pop-mute"]) {
    document.getElementById(muteBtnId)?.addEventListener("click", () => {
      const cur = Number(document.getElementById("inp-speaker-vol")?.value ?? 80);
      const nextVol = cur > 0 ? 0 : state.lastNonZeroVolume || 80;
      commitSpeakerVolume(nextVol);
    });
  }

  // 3-Way Notification Selectors (#180): notify_on_complete & notify_on_approval
  const commitNotifyComplete = async (rawVal) => {
    const val = ["off", "chime", "tts"].includes(rawVal) ? rawVal : "off";
    document.querySelectorAll("[data-ncomp]").forEach((b) => {
      b.classList.toggle("active", b.dataset.ncomp === val);
    });
    await invokeAppTool("app_update_config", {
      notify_on_complete: val,
      patch: { notify_on_complete: val },
    });
    const labelMap = { off: "静音", chime: "提示音", tts: '语音("任务已完成")' };
    showToast(`任务完成提醒已设为：${labelMap[val]}`);
  };

  const commitNotifyApproval = async (rawVal) => {
    const val = ["off", "chime", "tts"].includes(rawVal) ? rawVal : "tts";
    document.querySelectorAll("[data-napr]").forEach((b) => {
      b.classList.toggle("active", b.dataset.napr === val);
    });
    await invokeAppTool("app_update_config", {
      notify_on_approval: val,
      patch: { notify_on_approval: val },
    });
    const labelMap = { off: "静音", chime: "提示音", tts: '语音("请审批")' };
    showToast(`需要审批提醒已设为：${labelMap[val]}`);
  };

  document.querySelectorAll("[data-ncomp]").forEach((btn) => {
    btn.addEventListener("click", () => commitNotifyComplete(btn.dataset.ncomp));
  });
  document.querySelectorAll("[data-napr]").forEach((btn) => {
    btn.addEventListener("click", () => commitNotifyApproval(btn.dataset.napr));
  });

  // Segmented Toggle: vol_down_mode ("agent_chat" | "voice_mode") + Quick Voice Mode Trigger
  const commitVolDownMode = async (nextMode) => {
    const mode = nextMode === "voice_mode" ? "voice_mode" : "agent_chat";
    syncVolDownModeUI(mode);
    await invokeAppTool("app_update_config", {
      vol_down_mode: mode,
      patch: { vol_down_mode: mode },
    });
    showToast(
      mode === "voice_mode"
        ? "音量- 已切换为：开关 Antigravity 原生 Voice Mode 连续对话"
        : "音量- 已切换为：按住录音发起 Agent 对话并播报回复",
    );
  };

  document.querySelectorAll("[data-vdmode]").forEach((btn) => {
    btn.addEventListener("click", () => commitVolDownMode(btn.dataset.vdmode));
  });

  document.getElementById("btn-top-vmode-chip")?.addEventListener("click", () => {
    const cur =
      state.snapshot?.status?.vol_down_mode ||
      state.snapshot?.config?.vol_down_mode ||
      "agent_chat";
    commitVolDownMode(cur === "voice_mode" ? "agent_chat" : "voice_mode");
  });

  document.getElementById("btn-toggle-native-vmode")?.addEventListener("click", async () => {
    await ensureBridgeRunning();
    const sc = await invokeAppTool("app_bridge_action", {
      action: "toggle_voice_mode",
    });
    if (sc?.action_result?.ok) {
      showToast("已触发 Antigravity 输入框右下角原生 Voice Mode 开关！");
    } else {
      showToast(
        sc?.action_result?.reason || "已发送切换指令（请确认 Antigravity 窗口可见）",
      );
    }
  });

  // Live audio stream controls (Voice Mode -> wand speaker)
  document.getElementById("btn-astream-toggle")?.addEventListener("click", async () => {
    await ensureBridgeRunning();
    const sc = await invokeAppTool("app_bridge_action", { action: "audio_stream_toggle" });
    const on = Boolean(sc?.status?.audio_stream?.active);
    showToast(on ? "魔棒实时音频流已开启" : "魔棒实时音频流已关闭");
  });
  document.getElementById("chk-astream-auto")?.addEventListener("change", async (e) => {
    await invokeAppTool("app_update_config", {
      audio_stream_auto_on_voice_mode: e.target.checked,
    });
    showToast(
      e.target.checked
        ? "已开启：进入 Voice Mode 自动推送声音到魔棒喇叭"
        : "已关闭自动推流（可手动开关）",
    );
  });
  document.getElementById("sel-astream-device")?.addEventListener("change", async (e) => {
    await invokeAppTool("app_update_config", { audio_stream_device: e.target.value });
    showToast(`音频抓取通道已设为：${e.target.selectedOptions[0]?.textContent || e.target.value}`);
  });

  document.getElementById("btn-apply-voice").addEventListener("click", async () => {
    const v = document.getElementById("inp-custom-voice").value.trim();
    if (!v) return;
    state.dirtyInputs.delete("inp-custom-voice");
    const patch =
      v === "sogou_sisi"
        ? { tts_mode: "pen_offline" }
        : { tts_mode: "host_edgetts", edge_tts_voice: v };
    await invokeAppTool("app_update_config", { patch });
    showToast(`已切换播报音色为：${v}`);
  });

  document.getElementById("btn-test-tts").addEventListener("click", async () => {
    await ensureBridgeRunning();
    const text =
      document.getElementById("inp-tts-sample").value.trim() ||
      "你好，我是星晶小反 Agy！";
    await invokeAppTool("app_test_tts", { text });
    showToast("已推送语音播报至词典笔扬声器");
  });

  document.getElementById("chk-auto-speak-stop")?.addEventListener("change", async (e) => {
    await invokeAppTool("app_update_config", {
      patch: { auto_speak_on_stop: e.target.checked },
    });
    showToast(
      e.target.checked
        ? "已开启任务完成简短提示音"
        : "已保持任务结束静音模式（不打扰）",
    );
  });

  document.getElementById("btn-refresh-live-quota")?.addEventListener("click", async () => {
    await ensureBridgeRunning();
    await invokeAppTool("app_bridge_action", { action: "refresh_quota" });
    showToast("已从 Antigravity 同步最新官方实时模型额度");
  });

  document.getElementById("sel-asr-engine").addEventListener("change", async (e) => {
    await invokeAppTool("app_update_config", {
      patch: { asr_engine: e.target.value },
    });
    showToast(`识别引擎已切换：${e.target.value}`);
  });

  document.getElementById("chk-auto-enter").addEventListener("change", async (e) => {
    await invokeAppTool("app_update_config", {
      patch: { auto_enter: e.target.checked },
    });
    showToast(`识别后自动回车已${e.target.checked ? "开启" : "关闭"}`);
  });

  document.getElementById("chk-asr-polish").addEventListener("change", async (e) => {
    await invokeAppTool("app_update_config", {
      patch: { asr_polish_llm: e.target.checked },
    });
    showToast(`大模型口语润色已${e.target.checked ? "开启" : "关闭"}`);
  });

  const qSlider = document.getElementById("inp-quota-slider");
  qSlider.addEventListener("input", () => {
    document.getElementById("lbl-quota-slider").textContent = `${qSlider.value}%`;
  });
  document.querySelectorAll("[data-qpreset]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const pct = Number(btn.dataset.qpreset);
      qSlider.value = String(pct);
      document.getElementById("lbl-quota-slider").textContent = `${pct}%`;
      state.dirtyInputs.delete("inp-quota-slider");
      await invokeAppTool("app_calibrate_quota", { quota_pct: pct });
      showToast(`订阅剩余额度已校准为 ${pct}%`);
    });
  });
  document.getElementById("btn-save-quota").addEventListener("click", async () => {
    const pct = Number(qSlider.value);
    state.dirtyInputs.delete("inp-quota-slider");
    await invokeAppTool("app_calibrate_quota", { quota_pct: pct });
    showToast(`额度 ${pct}% 已同步至魔棒 HUD`);
  });

  document.getElementById("pet-pedestal").addEventListener("click", async () => {
    state.petHappyUntil = Date.now() + 2600;
    updateVoiceAndPetStage();
    if (state.snapshot?.bridge_online) {
      await invokeAppTool(
        "app_send_state",
        {
          status: "idle",
          focus: "小反 Agy 收到互动 (>▽<)",
          last_text: "随时准备好听写代码或帮你拦截危险命令啦！",
        },
        { silent: true },
      );
    }
  });

  document.getElementById("pet-pose-pills").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-pose]");
    if (!btn) return;
    const pose = btn.dataset.pose;
    state.petPreviewPose = pose === "auto" ? null : pose;
    document.querySelectorAll("#pet-pose-pills .gh-view-pill").forEach((b) => {
      b.classList.toggle("active", b === btn);
    });
    updateVoiceAndPetStage();
    if (btn.dataset.push && state.snapshot?.bridge_online) {
      await invokeAppTool(
        "app_send_state",
        { status: btn.dataset.push, focus: `魔棒切换至${btn.textContent}` },
        { silent: true },
      );
    }
  });

  // Module 4: Approval & Sogou Revival
  document.getElementById("chk-approve-all").addEventListener("change", async (e) => {
    await invokeAppTool("app_update_config", {
      patch: { approve_all_commands: e.target.checked },
    });
    showToast(e.target.checked ? "已开启全命令魔棒审批" : "已恢复仅高危命令审批");
  });

  document.getElementById("sel-offline-fallback").addEventListener("change", async (e) => {
    await invokeAppTool("app_update_config", {
      patch: { offline_approval_fallback: e.target.value },
    });
    showToast(`离线审批回退已设为：${e.target.value}`);
  });

  document.getElementById("btn-toggle-sogou").addEventListener("click", async () => {
    await ensureBridgeRunning();
    const running = Boolean(state.snapshot?.status?.sogou_revival?.running);
    await invokeAppTool("app_bridge_action", {
      action: running ? "sogou_stop" : "sogou_start",
    });
    showToast(running ? "已停止原厂复活网关" : "已启动原厂搜狗 AI问答/翻译复活网关");
  });

  document.getElementById("btn-clear-chat").addEventListener("click", async () => {
    await ensureBridgeRunning();
    await invokeAppTool("app_bridge_action", { action: "clear_chat" });
    showToast("多轮语音对话记忆已清空");
  });

  document.getElementById("btn-sim-send").addEventListener("click", async () => {
    await ensureBridgeRunning();
    const mode = document.getElementById("sel-sim-mode").value;
    const inp = document.getElementById("inp-sim-text");
    const text = inp.value.trim() || "现在还剩多少额度？";
    inp.value = "";
    state.dirtyInputs.delete("inp-sim-text");
    const sc = await invokeAppTool("app_bridge_action", {
      action: "simulate_voice",
      mode,
      text,
    });
    if (sc?.action_result?.reply) {
      showToast(`小反回复：${sc.action_result.reply}`);
    } else {
      showToast(`已完成模拟语音测试 (${mode})`);
    }
  });

  // Module 5: Bluetooth Manager (#144 & #172) & Settings & Conversation Integration
  const setBtFeedback = (kind, text) => {
    state.btFeedback = text ? { kind, text: String(text) } : null;
    const el = document.getElementById("bt-live-feedback");
    if (!el) return;
    if (!state.btFeedback) {
      el.style.display = "none";
      el.textContent = "";
      return;
    }
    el.style.display = "block";
    el.className = `gh-bt-feedback ${kind || ""}`;
    el.textContent = state.btFeedback.text;
  };

  const runBtScan = async () => {
    if (state.btScanning) return;
    await ensureBridgeRunning();
    state.btScanning = true;
    setBtFeedback("progress", "⏳ 正在扫描周边蓝牙广播（重点搜索 VibeCodingWand-TR205）...");
    syncBluetoothUI(state.snapshot?.status || {}, state.snapshot?.config || {});
    showToast("正在扫描周边蓝牙设备（重点识别 VibeCodingWand-TR205）...");
    try {
      const sc = await invokeAppTool("app_bridge_action", { action: "bt_scan" });
      const rawDevs =
        sc?.action_result?.devices ||
        sc?.action_result?.items ||
        sc?.status?.bt_devices ||
        sc?.status?.bt?.devices ||
        [];
      if (Array.isArray(rawDevs)) {
        state.btDevices = rawDevs;
      }
      const wandHit = (state.btDevices || []).find(
        (d) =>
          d?.is_wand ||
          d?.known_from_pen ||
          /tr205|vibecodingwand|teemo|sogou/i.test(String(d?.name || "")),
      );
      if (wandHit) {
        const msg = `✓ 扫描发现词典笔蓝牙：${wandHit.name || "VibeCodingWand-TR205"} (${wandHit.mac})，点击右侧「连接」即可自动配对连通！`;
        setBtFeedback("ok", msg);
        showToast(msg);
      } else {
        const msg = `扫描完成：周边共发现 ${state.btDevices.length} 台设备（已置顶已知词典笔 MAC，可直接点击「连接」）`;
        setBtFeedback("ok", msg);
        showToast(msg);
      }
    } finally {
      state.btScanning = false;
      syncBluetoothUI(state.snapshot?.status || {}, state.snapshot?.config || {});
    }
  };

  const runBtConnect = async (targetMac = "") => {
    await ensureBridgeRunning();
    const st = state.snapshot?.status || {};
    const cfg = state.snapshot?.config || {};
    const mac = String(
      targetMac ||
        document.getElementById("inp-bt-mac")?.value?.trim() ||
        st.pen_bt_mac ||
        st.bt_mac ||
        cfg.bt_mac ||
        "AA:BB:CC:DD:EE:FF",
    ).trim();
    state.btConnectingMac = mac;
    setBtFeedback(
      "progress",
      `⏳ 正在配对并连接 RFCOMM Ch.1 (${mac})... 自动应答 SSP PIN 确认，首次配对约需 3–12 秒，请稍候`,
    );
    syncBluetoothUI(st, cfg);
    showToast(`正在配对并连接蓝牙 ${mac}...`);
    try {
      const sc = await invokeAppTool(
        "app_bridge_action",
        {
          action: "bt_connect",
          mac,
          channel: 1,
        },
        { silent: true },
      );
      const res = sc?.action_result || {};
      const auth = res.auth || res.pairing || {};
      const pinCode = res.pin_code || auth.pin_code || res.pin || "";
      const isPaired = Boolean(res.paired ?? auth.paired);
      if (res.ok !== false && sc?.action_ok !== false) {
        state.dirtyInputs.delete("inp-bt-mac");
        const pinDetail = pinCode
          ? `（PIN ${pinCode} 确认通过 · RFCOMM Ch.1 已连通）`
          : isPaired
            ? "（PIN 确认通过 · RFCOMM Ch.1 已连通）"
            : "（RFCOMM Ch.1 已连通）";
        const okMsg = `✓ 已连接 ${res.mac || mac} ${pinDetail}`;
        setBtFeedback("ok", okMsg);
        showToast(okMsg);
      } else {
        const errReason =
          res.reason ||
          res.error ||
          res.message ||
          sc?.action_error ||
          (res.win32_error ? `Win32 错误码 ${res.win32_error}` : "配对或 RFCOMM 握手超时");
        const pinNote = pinCode ? ` [PIN ${pinCode}]` : "";
        const failMsg = `✕ 连接未成功 (${mac})${pinNote}：${errReason}。请确认笔端「设置 -> 蓝牙」已开启，或点击右上角「打开系统蓝牙设置」查看。`;
        setBtFeedback("err", failMsg);
        showToast(`蓝牙连接失败：${errReason}`, true);
      }
    } finally {
      state.btConnectingMac = "";
      syncBluetoothUI(state.snapshot?.status || {}, state.snapshot?.config || {});
    }
  };

  const runBtDisconnect = async () => {
    await ensureBridgeRunning();
    setBtFeedback("progress", "⏳ 正在断开词典笔蓝牙 RFCOMM 连接...");
    const sc = await invokeAppTool("app_bridge_action", { action: "bt_disconnect" });
    if (sc?.action_ok !== false) {
      setBtFeedback("ok", "已断开词典笔蓝牙 RFCOMM 连接");
      showToast("已断开词典笔蓝牙连接");
    }
    syncBluetoothUI(state.snapshot?.status || {}, state.snapshot?.config || {});
  };

  const runBtOpenWinSettings = async () => {
    await ensureBridgeRunning();
    const sc = await invokeAppTool("app_bridge_action", { action: "bt_open_win_settings" });
    if (sc?.action_result?.ok !== false && sc?.action_ok !== false) {
      setBtFeedback("ok", "已打开 Windows 系统「蓝牙和其他设备」设置页");
      showToast("已打开 Windows 系统蓝牙设置页");
    }
  };

  const runBtTestAudio = async () => {
    await ensureBridgeRunning();
    setBtFeedback("progress", "⏳ 正在向词典笔扬声器推送测试音频...");
    showToast("正在通过当前通道发送笔端发声测试...");
    const sc = await invokeAppTool("app_bridge_action", { action: "bt_test_audio" });
    if (sc?.action_result?.ok !== false && sc?.action_ok !== false) {
      setBtFeedback("ok", "✓ 已触发词典笔扬声器测试发声！");
      showToast("已触发词典笔扬声器测试发声！");
    } else {
      const reason =
        sc?.action_result?.reason || sc?.action_result?.error || "请先确认词典笔蓝牙或 Wi-Fi 已连接";
      setBtFeedback("err", `✕ 测试发声失败：${reason}`);
      showToast(reason, true);
    }
  };

  const commitBtVoiceModeAudio = async (checked) => {
    const val = Boolean(checked);
    for (const cid of ["chk-bt-vmode-audio", "chk-bt-vmode-voice"]) {
      const el = document.getElementById(cid);
      if (el) el.checked = val;
    }
    await invokeAppTool("app_update_config", {
      bt_voice_mode_audio: val,
      patch: { bt_voice_mode_audio: val },
    });
    showToast(
      val
        ? "已开启：蓝牙已连接时，Voice Mode 直接从笔端发声"
        : "已关闭蓝牙笔端 Voice Mode 自动发声",
    );
  };

  const jumpToBluetoothCard = () => {
    state.popoverOpen = false;
    document.getElementById("profile-popover")?.classList.remove("open");
    switchModule("settings");
    document.getElementById("bt-manager-card")?.scrollIntoView({ behavior: "smooth", block: "start" });
    if (!state.btScanning && state.btDevices.length === 0) {
      runBtScan();
    }
  };

  document.getElementById("btn-pop-bt-jump")?.addEventListener("click", jumpToBluetoothCard);
  document.getElementById("btn-voice-jump-bt")?.addEventListener("click", jumpToBluetoothCard);
  document.getElementById("btn-bt-scan")?.addEventListener("click", runBtScan);
  document.getElementById("btn-bt-quick-conn")?.addEventListener("click", () => runBtConnect(""));
  document.getElementById("btn-bt-quick-disc")?.addEventListener("click", runBtDisconnect);
  document.getElementById("btn-bt-open-win")?.addEventListener("click", runBtOpenWinSettings);
  document.getElementById("btn-bt-manual-conn")?.addEventListener("click", () => {
    const manualMac = document.getElementById("inp-bt-mac")?.value?.trim() || "";
    runBtConnect(manualMac);
  });
  document.getElementById("btn-bt-test-audio")?.addEventListener("click", runBtTestAudio);
  document.getElementById("btn-voice-bt-test")?.addEventListener("click", runBtTestAudio);
  document
    .getElementById("chk-bt-vmode-audio")
    ?.addEventListener("change", (e) => commitBtVoiceModeAudio(e.target.checked));
  document
    .getElementById("chk-bt-vmode-voice")
    ?.addEventListener("change", (e) => commitBtVoiceModeAudio(e.target.checked));

  document.getElementById("bt-dev-list")?.addEventListener("click", (e) => {
    const connBtn = e.target.closest("[data-bt-conn]");
    if (connBtn) {
      runBtConnect(connBtn.dataset.btConn);
      return;
    }
    const discBtn = e.target.closest("[data-bt-disc]");
    if (discBtn) {
      runBtDisconnect();
    }
  });

  document.getElementById("btn-save-settings").addEventListener("click", async () => {
    const patch = {
      bt_mac: document.getElementById("inp-bt-mac").value.trim(),
      bt_voice_mode_audio: Boolean(document.getElementById("chk-bt-vmode-audio")?.checked ?? true),
      llm_provider: document.getElementById("sel-llm-provider").value,
    };
    state.dirtyInputs.delete("inp-bt-mac");
    const sc = await invokeAppTool("app_update_config", {
      bt_mac: patch.bt_mac || undefined,
      bt_voice_mode_audio: patch.bt_voice_mode_audio,
      patch,
    });
    if (sc?.action_ok !== false) {
      showToast("无线蓝牙与直连 Antigravity 设置已保存");
    }
  });

  document.getElementById("btn-send-conv-msg").addEventListener("click", async () => {
    if (!state.capabilities?.message) return;
    const st = state.snapshot?.status || {};
    const msg =
      `[TEEMO VIBE WAND] 链路: ${st.connected ? `${st.transport} (电量 ${st.battery}%)` : "待连"} | ` +
      `${st.quota?.quota_label || ""} | 音色: ${st.tts_mode === "pen_offline" ? "思思离线" : st.edge_tts_voice}`;
    await app.sendMessage({ role: "user", content: [{ type: "text", text: msg }] });
    showToast("已发送状态摘要至当前会话");
  });

  document.getElementById("btn-attach-conv-ctx").addEventListener("click", async () => {
    if (!state.capabilities?.updateModelContext) return;
    const hist = state.snapshot?.history?.voice_history || [];
    const body = hist
      .slice(0, 5)
      .map((h) => `[${h.ts} ${h.mode}] ${h.text}${h.reply ? ` -> ${h.reply}` : ""}`)
      .join("\n");
    await app.updateModelContext({
      content: [{ type: "text", text: body || "当前暂无最近语音记录。" }],
    });
    showToast("已附加语音上下文 Pill 至下一条提问");
  });
}

// -------------------- Incremental DOM Synchronization --------------------

const ICON_VOL_ON = `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><path d="M15.54 8.46a5 5 0 0 1 0 7.07"></path><path d="M19.07 4.93a10 10 0 0 1 0 14.14"></path></svg>`;
const ICON_VOL_MUTE = `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"></polygon><line x1="23" y1="9" x2="17" y2="15"></line><line x1="17" y1="9" x2="23" y2="15"></line></svg>`;

function syncSpeakerVolumeUI(volInput, activeSliderId = null) {
  const vol = Math.max(0, Math.min(100, Math.round(Number(volInput ?? 80))));
  const isMuted = vol === 0;
  for (const sid of ["inp-speaker-vol", "inp-pop-vol"]) {
    const s = document.getElementById(sid);
    if (!s) continue;
    if (sid !== activeSliderId) s.value = String(vol);
    s.style.setProperty("--vol-pct", `${vol}%`);
  }
  for (const lid of ["lbl-speaker-vol", "pop-vol-pct"]) {
    const l = document.getElementById(lid);
    if (!l) continue;
    l.textContent = isMuted ? "静音 0%" : `${vol}%`;
    l.classList.toggle("muted", isMuted);
  }
  for (const bid of ["btn-speaker-mute", "btn-pop-mute"]) {
    const b = document.getElementById(bid);
    if (!b) continue;
    b.innerHTML = isMuted ? ICON_VOL_MUTE : ICON_VOL_ON;
    b.classList.toggle("muted", isMuted);
  }
}

function syncAudioStreamUI(st, cfg) {
  const as = st.audio_stream || {};
  const active = Boolean(as.active);
  const btn = document.getElementById("btn-astream-toggle");
  const lbl = document.getElementById("lbl-astream-state");
  if (btn) {
    btn.textContent = active
      ? `魔棒实时音频流：已开启${as.packets_tx ? ` · ${as.packets_tx} 包` : ""}`
      : "魔棒实时音频流：待机";
    btn.classList.toggle("gh-btn-blue", active);
  }
  if (lbl) {
    lbl.textContent = active ? "已开启" : "待机";
    lbl.style.color = active ? "var(--gh-ok)" : "var(--gh-text-muted)";
  }
  const auto = document.getElementById("chk-astream-auto");
  if (auto && document.activeElement !== auto) {
    auto.checked = Boolean(
      st.audio_stream_auto_on_voice_mode ??
        as.auto_on_voice_mode ??
        cfg.audio_stream_auto_on_voice_mode ??
        true,
    );
  }
  const sel = document.getElementById("sel-astream-device");
  if (sel && document.activeElement !== sel) {
    const devs = Array.isArray(as.devices) ? as.devices : [];
    const cur = String(cfg.audio_stream_device || as.device || "default");
    const names = devs.map((d) => (typeof d === "string" ? d : d?.name || "")).filter(Boolean);
    const sig = names.join("|") + "@" + cur;
    if (sel.dataset.sig !== sig) {
      sel.dataset.sig = sig;
      const opts = [`<option value="default">默认扬声器</option>`].concat(
        names.map((n) => `<option value="${esc(n)}">${esc(n)}</option>`),
      );
      sel.innerHTML = opts.join("");
      const match = ["default", ...names].find(
        (n) => n === cur || (cur !== "default" && n.toLowerCase().includes(cur.toLowerCase())),
      );
      sel.value = match || "default";
    }
  }
}

function syncVolDownModeUI(modeInput) {
  const isVoiceMode = modeInput === "voice_mode";
  document.querySelectorAll("[data-vdmode]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.vdmode === (isVoiceMode ? "voice_mode" : "agent_chat"));
  });
  const topChip = document.getElementById("btn-top-vmode-chip");
  const topLbl = document.getElementById("top-vmode-label");
  if (topChip && topLbl) {
    topChip.classList.toggle("voice-live", isVoiceMode);
    topLbl.textContent = isVoiceMode
      ? "VOL- · 原生 Voice Mode"
      : "VOL- · Agent 对话";
  }
  const badge = document.getElementById("lbl-vdown-badge");
  if (badge) {
    badge.textContent = isVoiceMode ? "点按开关连续语音" : "按住录音对话";
  }
  const desc = document.getElementById("lbl-vdown-desc");
  if (desc) {
    desc.textContent = isVoiceMode
      ? "按一下 音量- 直接开关 Antigravity 输入框右下角原生 Voice Mode 连续语音对话（不抢麦克风）。"
      : "按住 音量- 录音发进对话框，完成后语音念出 Antigravity 真实回复。";
  }
}

function syncDpiVisuals(dpi, sens) {
  document.getElementById("stage-dpi-number").textContent = String(dpi);
  document.getElementById("stage-sens-number").textContent = sens.toFixed(1);
  document.getElementById("lbl-dpi-mult").textContent = `${sens.toFixed(1)}x`;
  document.querySelectorAll("#dpi-preset-list [data-dpi]").forEach((row) => {
    row.classList.toggle("active", Math.abs(Number(row.dataset.sens) - sens) < 0.08);
  });
}

function normMacKey(m) {
  return String(m || "")
    .trim()
    .toUpperCase()
    .replace(/-/g, ":");
}

function syncBluetoothUI(st = {}, cfg = {}) {
  const btObj = st.bt || st.bluetooth || {};
  const btConnected = Boolean(
    st.bt_connected ||
      btObj.connected ||
      String(st.transport || "").toLowerCase() === "bluetooth",
  );
  const knownPenMac =
    normMacKey(st.pen_bt_mac || btObj.pen_bt_mac || st.bt_mac || cfg.bt_mac) ||
    "AA:BB:CC:DD:EE:FF";
  const activeBtMac = normMacKey(
    btObj.connected_mac || st.bt_connected_mac || (btConnected ? knownPenMac : ""),
  );

  // Top popover Bluetooth status
  const popBt = document.getElementById("pop-bt-st");
  if (popBt) {
    popBt.textContent = btConnected ? `已连接 (${activeBtMac || knownPenMac})` : "未连接";
    popBt.style.color = btConnected ? "var(--gh-ok)" : "var(--gh-text-muted)";
  }

  // Bluetooth card header badge & buttons
  const badge = document.getElementById("bt-conn-badge");
  if (badge) {
    badge.textContent = btConnected ? "● 已连接" : "未连接";
    badge.classList.toggle("ok", btConnected);
  }
  const macCode = document.getElementById("lbl-pen-bt-mac");
  if (macCode) {
    macCode.textContent = knownPenMac;
  }
  const scanBtn = document.getElementById("btn-bt-scan");
  if (scanBtn) {
    scanBtn.disabled = state.btScanning;
    scanBtn.textContent = state.btScanning ? "⏳ 正在扫描..." : "🔍 扫描周边蓝牙";
  }
  const qConnBtn = document.getElementById("btn-bt-quick-conn");
  const qDiscBtn = document.getElementById("btn-bt-quick-disc");
  if (qConnBtn && qDiscBtn) {
    qConnBtn.style.display = btConnected ? "none" : "inline-flex";
    qConnBtn.disabled = Boolean(state.btConnectingMac);
    qConnBtn.textContent = state.btConnectingMac ? "⏳ 连接中..." : "⚡ 直连词典笔";
    qDiscBtn.style.display = btConnected ? "inline-flex" : "none";
  }

  // Sync bt_voice_mode_audio switches across Voice Studio & Settings
  const btVoiceAudio = Boolean(
    st.bt_voice_mode_audio ??
      btObj.voice_mode_audio ??
      cfg.bt_voice_mode_audio ??
      true,
  );
  for (const cid of ["chk-bt-vmode-audio", "chk-bt-vmode-voice"]) {
    const chk = document.getElementById(cid);
    if (chk && document.activeElement !== chk) {
      chk.checked = btVoiceAudio;
    }
  }

  // Merge discovered Bluetooth devices + ensure known pen MAC is always visible at top
  const srvDevs = Array.isArray(st.bt_devices)
    ? st.bt_devices
    : Array.isArray(btObj.devices)
      ? btObj.devices
      : [];
  const rawPool = state.btDevices.length > 0 ? state.btDevices : srvDevs;
  const byMac = new Map();
  for (const item of rawPool) {
    const m = normMacKey(item?.mac || item?.address);
    if (!m) continue;
    byMac.set(m, { ...item, mac: m });
  }
  if (!byMac.has(knownPenMac)) {
    byMac.set(knownPenMac, {
      name: "VibeCodingWand-TR205",
      mac: knownPenMac,
      is_wand: true,
      known_from_pen: Boolean(st.pen_bt_mac),
      paired: btConnected,
      connected: btConnected,
    });
  }

  const items = Array.from(byMac.values())
    .map((d) => {
      const m = normMacKey(d.mac);
      const isWand = Boolean(
        d.is_wand ||
          d.known_from_pen ||
          m === knownPenMac ||
          /tr205|vibecodingwand|teemo|sogou/i.test(String(d.name || "")),
      );
      const isConn = Boolean(
        d.connected || (btConnected && (m === activeBtMac || (isWand && !activeBtMac))),
      );
      return {
        ...d,
        mac: m,
        isWand,
        isConn,
        displayName:
          d.name && String(d.name).trim()
            ? String(d.name).trim()
            : isWand
              ? "VibeCodingWand-TR205"
              : "蓝牙设备",
      };
    })
    .sort((a, b) => {
      if (a.isConn !== b.isConn) return a.isConn ? -1 : 1;
      if (a.isWand !== b.isWand) return a.isWand ? -1 : 1;
      if (Boolean(a.paired) !== Boolean(b.paired)) return a.paired ? -1 : 1;
      return a.displayName.localeCompare(b.displayName);
    });

  const countLbl = document.getElementById("lbl-bt-scan-count");
  if (countLbl) {
    countLbl.textContent = state.btScanning
      ? "正在搜索周边蓝牙广播..."
      : rawPool.length > 0
        ? `共发现 ${items.length} 台设备`
        : "已置顶已知词典笔 · 点击扫描可发现周边全部设备";
  }

  const listEl = document.getElementById("bt-dev-list");
  if (listEl) {
    listEl.innerHTML = items
      .map((d) => {
        const connectingThis = state.btConnectingMac && normMacKey(state.btConnectingMac) === d.mac;
        return `
          <div class="gh-bt-dev-item ${d.isWand ? "wand-hi" : ""}">
            <div style="min-width:0;flex:1;">
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;">
                <strong style="font-size:12px;color:#fff;">${esc(d.displayName)}</strong>
                ${d.isWand ? `<span class="gh-bt-chip">✦ 词典笔</span>` : ""}
                ${d.isConn ? `<span class="gh-bt-chip ok">已连接</span>` : d.paired ? `<span class="gh-bt-chip">已配对</span>` : ""}
              </div>
              <div class="gh-bt-mac-mono" style="margin-top:2px;">
                ${esc(d.mac)}${d.known_from_pen ? " · 笔端实时上报" : ""}
              </div>
            </div>
            <div>
              ${
                d.isConn
                  ? `<button type="button" class="gh-btn gh-btn-sm" data-bt-disc="${esc(d.mac)}">断开</button>`
                  : `<button type="button" class="gh-btn ${d.isWand ? "gh-btn-blue" : ""} gh-btn-sm" data-bt-conn="${esc(d.mac)}" ${connectingThis ? "disabled" : ""}>${connectingThis ? "⏳ 配对连接中..." : "连接"}</button>`
              }
            </div>
          </div>
        `;
      })
      .join("");
  }
}

function ingestSnapshot(sc) {
  if (!sc) return;
  state.snapshot = sc;

  if (sc.initial_tab) {
    const mapTab = sc.initial_tab === "overview" ? "keys" : sc.initial_tab;
    if (["keys", "dpi", "voice", "approval", "settings"].includes(mapTab)) {
      switchModule(mapTab);
    }
    sc.initial_tab = null;
  }

  const st = sc.status || {};
  const cfg = sc.config || {};
  const pending = st.pending_approvals || [];

  // 1. Update Top Bar & Popover
  const dot = document.getElementById("top-status-dot");
  const topText = document.getElementById("top-profile-text");
  if (dot && topText) {
    dot.className = `gh-status-dot ${st.connected ? "online" : sc.bridge_online ? "warn" : ""}`;
    const connPart = !sc.bridge_online
      ? "守护未启"
      : st.connected
        ? `${String(st.transport || "USB").toUpperCase()} · 🔋 ${st.battery ?? 100}%`
        : "等待连笔";
    topText.textContent = `桌面: Vibe Coding · ${connPart}`;
  }

  document.getElementById("pop-bridge-st").textContent = sc.bridge_online
    ? "在线运行中"
    : "未运行";
  document.getElementById("pop-pen-st").textContent = st.connected
    ? `${st.transport} (${st.battery ?? 100}%)`
    : "未连接";
  document.getElementById("pop-quota-st").textContent =
    st.quota?.quota_label || `${st.quota?.quota_pct ?? 85}%`;

  const warnings = st.ports?.warnings || [];
  const warnBox = document.getElementById("pop-port-warn");
  if (warnBox) {
    if (warnings.length > 0) {
      warnBox.style.display = "block";
      warnBox.textContent = `端口避让提示：${warnings.join("；")}`;
    } else {
      warnBox.style.display = "none";
    }
  }

  // Urgent Pending Approvals Pill & Rail Dot
  const urgentSlot = document.getElementById("urgent-pill-slot");
  const railDot = document.getElementById("rail-apr-dot");
  if (railDot) railDot.style.display = pending.length > 0 ? "block" : "none";
  if (urgentSlot) {
    if (pending.length > 0) {
      urgentSlot.innerHTML = `
        <button type="button" id="btn-jump-urgent" class="gh-urgent-pill">
          ⚠ ${pending.length} 项高危命令待审批 · 点击处理
        </button>
      `;
      document.getElementById("btn-jump-urgent")?.addEventListener("click", () => {
        switchModule("approval");
      });
    } else {
      urgentSlot.innerHTML = "";
    }
  }

  // Isolated Desktop Prominent Warning Banner
  const isoSlot = document.getElementById("isolated-desktop-slot");
  if (isoSlot) {
    if (sc.bridge_online && st.desktop_isolated === true) {
      const deskLabel = st.desktop_name ? ` (${esc(st.desktop_name)})` : "";
      isoSlot.innerHTML = `
        <div class="gh-isolated-banner">
          <div style="font-size:12.5px;color:#ffd485;font-weight:600;">
            ⚠ 桥接服务当前在隔离桌面${deskLabel}，点击右侧『重启桌面桥接』恢复键盘打字与光学笔鼠
          </div>
          <button type="button" id="btn-banner-restart-bridge" class="gh-btn gh-btn-blue gh-btn-sm">
            🔄 重启桌面桥接
          </button>
        </div>
      `;
      document
        .getElementById("btn-banner-restart-bridge")
        ?.addEventListener("click", async (e) => {
          const btn = e.currentTarget;
          btn.disabled = true;
          btn.textContent = "⏳ 正在切换至真实桌面...";
          const res = await invokeAppTool("app_start_bridge", {
            with_sogou_revival: true,
            restart: true,
          });
          if (res?.bridge_online && !res?.status?.desktop_isolated) {
            showToast("已切换至真实桌面，键盘输入与光学笔鼠已恢复！");
          } else {
            btn.disabled = false;
            btn.textContent = "🔄 重启桌面桥接";
          }
        });
    } else {
      isoSlot.innerHTML = "";
    }
  }

  // 2. Sync 3D Key Mapper Telemetry & Bindings (without snapping user's manual mode switch!)
  if (state.wand3d) {
    const hwMouse = Boolean(st.mouse?.active);
    const telemPatch = {
      connected: Boolean(st.connected),
      mode: st.state?.status || "idle",
      battery: st.battery ?? 100,
      quotaPct: st.quota?.quota_pct ?? 85,
      focus: st.state?.focus || "Vibe 魔棒已就绪",
      model: st.state?.model || "gemini-2.5-pro",
      conversationTitle: String(
        st.state?.conversation_title || st.conversation_title || "",
      ),
      connectionType: sc.bridge_online
        ? String(st.transport || "USB-C").toUpperCase()
        : "OFFLINE",
      ledBrightness: st.mouse?.led_brightness ?? 210,
    };
    if (state.lastHwMouseActive !== undefined && state.lastHwMouseActive !== hwMouse) {
      telemPatch.mouseActive = hwMouse;
    }
    state.lastHwMouseActive = hwMouse;
    state.wand3d.updateTelemetry(telemPatch);

    if (st.key_bindings) {
      const parsedUi = fromBridgeKeyBindings(st.key_bindings);
      const sig = JSON.stringify(parsedUi);
      if (parsedUi && sig !== state.lastBindingsSig) {
        state.lastBindingsSig = sig;
        state.wand3d.setBindings(parsedUi);
      }
    }
  }

  // 3. Sync DPI & Optical Pen Mouse View
  const sens = Number(st.mouse?.sensitivity ?? cfg.mouse_sensitivity ?? 1.0);
  const dpi = Number(st.mouse?.dpi ?? cfg.mouse_dpi ?? Math.round(sens * 1200));
  const sensEl = document.getElementById("inp-mouse-sens");
  if (sensEl && !state.dirtyInputs.has("inp-mouse-sens") && document.activeElement !== sensEl) {
    sensEl.value = String(sens);
    syncDpiVisuals(dpi, sens);
  }
  document.getElementById("kpi-mouse-pkts").textContent = String(st.mouse?.packets_rx ?? 0);
  document.getElementById("dpi-active-pill").textContent = st.mouse?.active
    ? "🖱 光学笔鼠激活中"
    : "笔尖悬空待命";

  const chkMouse = document.getElementById("chk-mouse-enabled");
  if (chkMouse && document.activeElement !== chkMouse) {
    chkMouse.checked = st.mouse?.enabled !== false;
  }
  const chkSwap = document.getElementById("chk-mouse-swapxy");
  if (chkSwap && document.activeElement !== chkSwap) {
    chkSwap.checked = st.mouse?.swap_xy !== false;
  }
  const ledEl = document.getElementById("inp-led-bright");
  if (ledEl && !state.dirtyInputs.has("inp-led-bright") && document.activeElement !== ledEl) {
    const lv = Number(st.mouse?.led_brightness ?? cfg.mouse_led_brightness ?? 210);
    ledEl.value = String(lv);
    document.getElementById("lbl-led-val").textContent = `${lv} / 255`;
  }

  // 4. Sync Voice, Quota & Pet Agy View
  updateVoiceAndPetStage();

  // 5. Sync Approvals, History & Settings
  updateApprovalsAndSettings();
}

function updateVoiceAndPetStage() {
  const snap = state.snapshot;
  if (!snap) return;
  const st = snap.status || {};
  const cfg = snap.config || {};
  const presets = st.tts_presets || [];
  const activeMode = st.tts_mode || cfg.tts_mode || "pen_offline";
  const activeVoice = st.edge_tts_voice || cfg.edge_tts_voice || "zh-CN-XiaoyiNeural";

  if (
    !state.dirtyInputs.has("inp-speaker-vol") &&
    !state.dirtyInputs.has("inp-pop-vol") &&
    document.activeElement?.id !== "inp-speaker-vol" &&
    document.activeElement?.id !== "inp-pop-vol"
  ) {
    const srvVol = Number(st.speaker_volume ?? cfg.speaker_volume ?? 80);
    if (srvVol > 0) state.lastNonZeroVolume = srvVol;
    syncSpeakerVolumeUI(srvVol);
  }

  const srvVolDownMode = st.vol_down_mode || cfg.vol_down_mode || "agent_chat";
  syncVolDownModeUI(srvVolDownMode);
  syncAudioStreamUI(st, cfg);

  const rawNComp = st.notify_on_complete || st.state?.notify_on_complete || cfg.notify_on_complete || "off";
  const nComp = ["off", "chime", "tts"].includes(rawNComp) ? rawNComp : "off";
  document.querySelectorAll("[data-ncomp]").forEach((b) => {
    b.classList.toggle("active", b.dataset.ncomp === nComp);
  });

  const rawNApr = st.notify_on_approval || st.state?.notify_on_approval || cfg.notify_on_approval || "tts";
  const nApr = ["off", "chime", "tts"].includes(rawNApr) ? rawNApr : "tts";
  document.querySelectorAll("[data-napr]").forEach((b) => {
    b.classList.toggle("active", b.dataset.napr === nApr);
  });

  document.getElementById("voice-active-pill").textContent =
    activeMode === "pen_offline"
      ? "当前音色：思思离线 (<50ms)"
      : `当前音色：${activeVoice}`;

  const voiceRows = document.getElementById("voice-list-rows");
  if (voiceRows) {
    voiceRows.innerHTML = presets
      .map((p) => {
        const isCurrent =
          p.mode === "pen_offline"
            ? activeMode === "pen_offline"
            : activeMode === "host_edgetts" && activeVoice === p.voice;
        const [title, rest] = String(p.label || p.id).split(" (");
        return `
          <button type="button" class="gh-list-row ${isCurrent ? "active" : ""}" data-vmode="${esc(p.mode)}" data-vid="${esc(p.voice)}" data-vlabel="${esc(title)}">
            <div>
              <div class="gh-row-primary">${isCurrent ? "✦ " : ""}${esc(title)}</div>
              <div class="gh-row-secondary">${esc(rest ? `(${rest}` : p.voice)}</div>
            </div>
            <span class="gh-row-tag">${p.mode === "pen_offline" ? "离线" : "Edge"}</span>
          </button>
        `;
      })
      .join("");

    voiceRows.querySelectorAll("[data-vid]").forEach((row) => {
      row.addEventListener("click", async () => {
        const mode = row.dataset.vmode;
        const voice = row.dataset.vid;
        const patch =
          mode === "pen_offline"
            ? { tts_mode: "pen_offline" }
            : { tts_mode: "host_edgetts", edge_tts_voice: voice };
        await invokeAppTool("app_update_config", { patch });
        showToast(`已切换音色：${row.dataset.vlabel}`);
      });
    });
  }

  // ASR & Quota controls
  const lat = st.last_asr_latency_ms;
  document.getElementById("lbl-asr-lat").textContent =
    lat !== null && lat !== undefined ? `${Math.round(Number(lat))} ms` : "~68 ms 就绪";
  const selAsr = document.getElementById("sel-asr-engine");
  if (selAsr && document.activeElement !== selAsr && cfg.asr_engine) {
    selAsr.value = cfg.asr_engine;
  }
  const chkEnter = document.getElementById("chk-auto-enter");
  if (chkEnter && document.activeElement !== chkEnter) {
    chkEnter.checked = Boolean(st.auto_enter ?? cfg.auto_enter);
  }
  const chkPol = document.getElementById("chk-asr-polish");
  if (chkPol && document.activeElement !== chkPol) {
    chkPol.checked = Boolean(cfg.asr_polish_llm);
  }

  const chkSpeakStop = document.getElementById("chk-auto-speak-stop");
  if (chkSpeakStop && document.activeElement !== chkSpeakStop) {
    chkSpeakStop.checked = Boolean(st.auto_speak_on_stop ?? cfg.auto_speak_on_stop ?? false);
  }

  const pct = Math.max(0, Math.min(100, Number(st.quota?.quota_pct ?? 85)));
  document.getElementById("lbl-quota-pct").textContent = `${pct}%`;
  const resetEl = document.getElementById("lbl-quota-reset");
  if (resetEl) {
    resetEl.textContent = st.quota?.quota_label || `余量 ${pct}%`;
  }
  const srcEl = document.getElementById("lbl-quota-source");
  if (srcEl) {
    srcEl.textContent =
      st.quota?.source === "antigravity_live"
        ? "✦ 官方实时额度 (已同步)"
        : "当前剩余额度";
  }
  const syncTsEl = document.getElementById("lbl-quota-sync-ts");
  if (syncTsEl) {
    const tsDate = snap.timestamp ? new Date(snap.timestamp) : new Date();
    const hhmmss = tsDate.toTimeString().slice(0, 8);
    const srcTag =
      st.quota?.source === "antigravity_live"
        ? "Antigravity GetUserStatus 实时同步"
        : "本地快照同步";
    syncTsEl.textContent = `最近刷新：${hhmmss} · ${srcTag}`;
  }
  const rqList = document.getElementById("real-quotas-list");
  if (rqList) {
    const rqs =
      Array.isArray(st.quota_groups) && st.quota_groups.length > 0
        ? st.quota_groups
        : Array.isArray(st.real_quotas)
          ? st.real_quotas
          : [];
    rqList.innerHTML = rqs
      .slice(0, 8)
      .map((item) => {
        const qVal = item.quota_pct ?? item.pct ?? 100;
        const rRaw = item.reset_hhmm || item.reset || "";
        const rTime = rRaw
          ? `${rRaw}重置`
          : item.reset_label || "";
        return `
          <div class="gh-list-row" style="cursor:default;padding:7px 6px;">
            <div>
              <div class="gh-row-primary" style="font-size:11.5px;">${esc(item.label || item.model || "")}</div>
              ${rTime ? `<div class="gh-row-secondary" style="font-size:10.5px;">${esc(rTime)}</div>` : ""}
            </div>
            <span class="gh-row-tag">${esc(qVal)}%</span>
          </div>
        `;
      })
      .join("");
  }
  document.getElementById("quota-bar-fill").style.width = `${pct}%`;
  const qSlider = document.getElementById("inp-quota-slider");
  if (qSlider && !state.dirtyInputs.has("inp-quota-slider") && document.activeElement !== qSlider) {
    qSlider.value = String(pct);
    document.getElementById("lbl-quota-slider").textContent = `${pct}%`;
  }

  // Pet Agy Sprite & Glass HUD Mirror
  let spriteKey = "idle_open";
  if (Date.now() < state.petHappyUntil) {
    spriteKey = "idle_happy";
  } else if (state.petPreviewPose) {
    spriteKey = state.petPreviewPose;
  } else if ((st.pending_approvals || []).length > 0 || st.state?.status === "approval") {
    spriteKey = "approval";
  } else if (st.mouse?.active) {
    spriteKey = "mouse";
  } else if (st.state?.status === "listening") {
    spriteKey = st.mode === "agent_chat" ? "talk" : "code";
  } else if (st.state?.status === "running") {
    spriteKey = "run";
  } else {
    const m = state.petBlinkTick % 8;
    spriteKey = m === 7 ? "idle_blink" : m === 3 ? "idle_smile" : "idle_open";
  }

  const petImg = document.getElementById("stage-pet-img");
  const haloImg = document.getElementById("stage-pet-halo");
  if (petImg && SPRITES[spriteKey] && petImg.getAttribute("src") !== SPRITES[spriteKey]) {
    petImg.setAttribute("src", SPRITES[spriteKey]);
  }
  if (haloImg && SPRITES.halo && haloImg.getAttribute("src") !== SPRITES.halo) {
    haloImg.setAttribute("src", SPRITES.halo);
  }

  document.getElementById("hud-mirror-conn").textContent = st.connected
    ? `● ${String(st.transport || "Wi-Fi").toUpperCase()}`
    : "● 离线";
  document.getElementById("hud-mirror-conn").style.color = st.connected
    ? "#38d399"
    : "#f46868";
  document.getElementById("hud-mirror-model").textContent =
    st.state?.model || "gemini-2.5-pro";
  document.getElementById("hud-mirror-bat").textContent = `${st.battery ?? 100}% 🔋`;
  document.getElementById("hud-mirror-focus").textContent =
    st.state?.focus || "Vibe 魔棒已就绪";
  document.getElementById("hud-mirror-quota").textContent = `余量 ${pct}%`;
  const qFill = document.getElementById("hud-mirror-qfill");
  if (qFill) qFill.style.width = `${pct}%`;

  const isAprView =
    (st.pending_approvals || []).length > 0 || spriteKey === "approval";
  const capEl = document.getElementById("hud-mirror-capsule");
  if (capEl) {
    if (isAprView) {
      capEl.textContent = "⚠ 命令待审批 · 45s";
      capEl.className = "gh-s10-mode-pill";
    } else if (st.mouse?.active || spriteKey === "mouse") {
      capEl.textContent = "🖱 120fps 笔鼠激活";
      capEl.className = "gh-s10-mode-pill blue";
    } else if (st.mode === "agent_chat") {
      capEl.textContent = "🎙 Agent 对话 · 小反";
      capEl.className = "gh-s10-mode-pill blue";
    } else {
      capEl.textContent = "✦ 魔棒语音 · 小反 Agy";
      capEl.className = "gh-s10-mode-pill";
    }
  }
  const convTitle = String(
    st.state?.conversation_title || st.conversation_title || "",
  ).trim();
  const convBarEl = document.getElementById("hud-mirror-conv");
  const convTxtEl = document.getElementById("hud-mirror-conv-text");
  const petWrapEl = document.getElementById("pet-pedestal");
  if (convBarEl && convTxtEl) {
    const showConv = !isAprView && convTitle.length > 0;
    convBarEl.style.display = showConv ? "flex" : "none";
    if (showConv) {
      convTxtEl.textContent = `当前: ${convTitle}`;
      convBarEl.title = `当前对话: ${convTitle}`;
    }
    if (petWrapEl) {
      petWrapEl.style.height = showConv ? "144px" : "166px";
    }
  }
  const qCardEl = document.getElementById("hud-mirror-qcard");
  const aprCardEl = document.getElementById("hud-mirror-aprcard");
  const waveEl = document.querySelector(".gh-s10-wave");
  const focusEl = document.getElementById("hud-mirror-focus");
  if (qCardEl && aprCardEl && waveEl && focusEl) {
    qCardEl.style.display = isAprView ? "none" : "flex";
    waveEl.style.display = isAprView ? "none" : "flex";
    focusEl.style.display = isAprView ? "none" : "-webkit-box";
    aprCardEl.style.display = isAprView ? "flex" : "none";
    if (isAprView && (st.pending_approvals || [])[0]?.command) {
      document.getElementById("hud-mirror-aprcmd").textContent =
        st.pending_approvals[0].command;
    }
  }
  document.getElementById("hud-mirror-last").textContent =
    "VOL+写码 · VOL-对话 · 压笔尖笔鼠";
}

function updateApprovalsAndSettings() {
  const snap = state.snapshot;
  if (!snap) return;
  const st = snap.status || {};
  const cfg = snap.config || {};
  const pending = st.pending_approvals || [];

  const aprBox = document.getElementById("pending-approvals-box");
  if (aprBox) {
    aprBox.innerHTML = pending
      .map(
        (p) => `
      <div class="gh-approval-card">
        <div style="display:flex;align-items:center;justify-content:space-between;">
          <strong style="color:#ffd485;">⚠ [${esc(p.tool)}] ${esc(p.summary || "待确认命令")}</strong>
          <span style="font-size:11.5px;color:#fca5a5;">剩余 ${esc(p.remaining_s)}s</span>
        </div>
        ${p.command ? `<div class="gh-code">${esc(p.command)}</div>` : ""}
        <div style="display:flex;justify-content:flex-end;gap:8px;">
          <button type="button" class="gh-btn gh-btn-deny gh-btn-sm" data-rid="${esc(p.id)}" data-rdec="deny">✕ 拦截拒绝</button>
          <button type="button" class="gh-btn gh-btn-allow gh-btn-sm" data-rid="${esc(p.id)}" data-rdec="allow">✓ 批准放行</button>
        </div>
      </div>
    `,
      )
      .join("");

    aprBox.querySelectorAll("[data-rid]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        await invokeAppTool("app_resolve_approval", {
          id: btn.dataset.rid,
          decision: btn.dataset.rdec,
        });
        showToast(btn.dataset.rdec === "allow" ? "已批准执行命令" : "已拦截高危命令");
      });
    });
  }

  const streamBox = document.getElementById("history-stream-box");
  if (streamBox) {
    const vHist = snap.history?.voice_history || [];
    const aHist = snap.history?.approval_history || [];
    const blocks = [];
    for (const v of vHist.slice(0, 12)) {
      blocks.push(`
        <div class="gh-stream-item">
          <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--gh-text-muted);">
            <span>${v.mode === "agent_chat" ? "💬 智能体对话" : "🎙 写码光标听写"} · ${esc(v.ts)}</span>
            <span style="color:var(--gh-blue);">ASR ${esc(v.asr_latency_ms ?? 68)}ms</span>
          </div>
          <div style="color:#fff;">${esc(v.text)}</div>
          ${v.reply ? `<div class="gh-stream-reply">小反：${esc(v.reply)}</div>` : ""}
        </div>
      `);
    }
    for (const a of aHist.slice(0, 8)) {
      blocks.push(`
        <div class="gh-stream-item">
          <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--gh-text-muted);">
            <span>🛡 审批决策 [${esc(a.tool)}] · ${esc(a.ts)}</span>
            <strong style="color:${a.decision === "allow" ? "var(--gh-ok)" : "var(--gh-danger)"};">${esc(String(a.decision || "").toUpperCase())}</strong>
          </div>
          <div>${esc(a.summary || a.command || "")}</div>
        </div>
      `);
    }
    streamBox.innerHTML =
      blocks.length > 0
        ? blocks.join("")
        : `<div style="padding:28px;text-align:center;color:var(--gh-text-dim);border:1px dashed var(--gh-border);border-radius:10px;">暂无语音输入或审批记录。按下词典笔 <strong>音量+</strong> 开始极速写码，或在左侧点击发送模拟测试。</div>`;
  }

  const chkAll = document.getElementById("chk-approve-all");
  if (chkAll && document.activeElement !== chkAll) {
    chkAll.checked = Boolean(st.approve_all_commands ?? cfg.approve_all_commands);
  }
  const selFb = document.getElementById("sel-offline-fallback");
  if (selFb && document.activeElement !== selFb) {
    selFb.value = st.offline_approval_fallback || cfg.offline_approval_fallback || "ask";
  }

  const sogou = st.sogou_revival || {};
  document.getElementById("lbl-sogou-badge").textContent = sogou.running
    ? `运行中 (PID ${sogou.pid})`
    : "未运行";
  document.getElementById("btn-toggle-sogou").textContent = sogou.running
    ? "⏹ 停止原厂复活网关"
    : "🔮 启动原厂 AI 复活网关";

  // Settings view
  const deskDesc = st.desktop_isolated
    ? `隔离桌面 (${st.desktop_name || "isolated"}) · 需重启桥接`
    : `真实桌面 (${st.desktop_name || "Default"}) · 键鼠正常`;
  document.getElementById("set-usb-port-desc").textContent = deskDesc;
  document.getElementById("set-bridge-tag").textContent = !snap.bridge_online
    ? "STOPPED"
    : st.desktop_isolated
      ? "ISOLATED"
      : "ONLINE";

  const btEl = document.getElementById("inp-bt-mac");
  if (btEl && !state.dirtyInputs.has("inp-bt-mac") && document.activeElement !== btEl) {
    btEl.value = st.bt_mac || st.pen_bt_mac || cfg.bt_mac || "AA:BB:CC:DD:EE:FF";
  }
  syncBluetoothUI(st, cfg);
  const llmEl = document.getElementById("sel-llm-provider");
  if (llmEl && document.activeElement !== llmEl) {
    llmEl.value =
      cfg.llm_provider === "local_only" ? "local_only" : "antigravity";
  }
}

function updateCapabilityGating() {
  const caps = state.capabilities || {};
  const hasMsg = Boolean(caps.message);
  const hasCtx = Boolean(caps.updateModelContext);
  const hasLinks = Boolean(caps.openLinks);

  document.getElementById("btn-pop-open-web").style.display = hasLinks ? "flex" : "none";
  document.getElementById("conv-cap-section").style.display =
    hasMsg || hasCtx ? "block" : "none";
  document.getElementById("btn-send-conv-msg").style.display = hasMsg ? "flex" : "none";
  document.getElementById("btn-attach-conv-ctx").style.display = hasCtx ? "flex" : "none";
}

// -------------------- MCP App Handshake & Standalone Preview Boot --------------------

app.ontoolinput = ({ arguments: args }) => {
  if (args?.tab) {
    const t = args.tab === "overview" ? "keys" : args.tab;
    switchModule(t);
  }
};

app.ontoolresult = (result) => {
  if (result?.structuredContent) {
    ingestSnapshot(result.structuredContent);
  }
};

app.ontoolcancelled = () => {
  state.busyAction = false;
};

app.onhostcontextchanged = (ctx) => {
  if (ctx?.styles?.variables) {
    try {
      applyHostStyleVariables(ctx.styles.variables);
    } catch {}
  }
};

async function boot() {
  mountSkeleton();

  // Seed default demo snapshot immediately so UI renders crisp telemetry in 0ms
  ingestSnapshot({
    bridge_online: true,
    status: {
      connected: true,
      transport: "wifi",
      battery: 100,
      mode: "code_input",
      tts_mode: "pen_offline",
      edge_tts_voice: "zh-CN-XiaoyiNeural",
      vol_down_mode: "agent_chat",
      speaker_volume: 80,
      tts_presets: [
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
      ],
      last_asr_latency_ms: 68,
      state: {
        status: "idle",
        model: "gemini-4-neon-high",
        quota_pct: 84,
        quota_label: "余量 84% · 01:47重置",
        focus: "Vibe 魔棒已就绪",
        last_text: "按住音量+写码 · 按住音量-对话",
      },
      quota: {
        quota_pct: 84,
        quota_label: "余量 84% · 01:47重置",
        source: "antigravity_live",
      },
      mouse: { enabled: true, sensitivity: 1.0, dpi: 1200, swap_xy: true, led_brightness: 210, packets_rx: 0 },
      pending_approvals: [],
      sogou_revival: { script_exists: true, running: false },
    },
    config: {},
    history: { voice_history: [], approval_history: [] },
  });

  if (window.parent !== window) {
    try {
      await app.connect();
      state.connectedToHost = true;
      state.capabilities = app.getHostCapabilities() || {};
      const ctx = app.getHostContext();
      if (ctx?.styles?.variables) {
        try {
          applyHostStyleVariables(ctx.styles.variables);
        } catch {}
      }
      updateCapabilityGating();
      await invokeAppTool("app_get_status", {}, { silent: true });
    } catch {
      // Standalone iframe preview
    }
  }

  setInterval(() => {
    state.petBlinkTick += 1;
    if (state.activeModule === "voice") updateVoiceAndPetStage();
  }, 1500);

  setInterval(async () => {
    if (!state.connectedToHost || state.pollInFlight || state.busyAction) return;
    state.pollInFlight = true;
    try {
      await invokeAppTool("app_get_status", {}, { silent: true });
    } finally {
      state.pollInFlight = false;
    }
  }, 1200);
}

boot();
