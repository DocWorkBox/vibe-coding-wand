/**
 * Vibe Coding Wand — 3D G-HUB Style Key Mapper Types & Command Catalog.
 * Hardware model: Sogou / Teemo Dictionary Pen S10 (TR205).
 */

export type WandMode = "default_mode" | "mouse_mode";

export type WandViewId =
  | "front"
  | "side_keys"
  | "rear_port"
  | "optical_tip"
  | "orbit_360";

export type WandButtonId =
  | "vol_up"
  | "vol_down"
  | "power"
  | "screen_touch"
  | "tip_trigger"
  | "optical_sensor";

export type CommandCategory =
  | "voice_ai"
  | "pen_mouse"
  | "edit_shortcuts"
  | "system";

export type ModeBindingMap = Record<WandButtonId, string>;

export interface KeyBindingsConfig {
  default_mode: ModeBindingMap;
  mouse_mode: ModeBindingMap;
}

export interface WandTelemetry {
  connected?: boolean;
  mode?: string;
  mouseActive?: boolean;
  battery?: number;
  quotaPct?: number;
  focus?: string;
  model?: string;
  connectionType?: string;
  ledBrightness?: number;
  conversationTitle?: string;
}

export interface Wand3DOptions {
  initialBindings?: Partial<{
    default_mode: Partial<ModeBindingMap>;
    mouse_mode: Partial<ModeBindingMap>;
  }>;
  initialMode?: WandMode;
  initialView?: WandViewId;
  initialTelemetry?: WandTelemetry;
  sprites?: Record<string, string>;
  onBindingsChange?: (bindings: KeyBindingsConfig) => void;
  onModeChange?: (mode: WandMode) => void;
  onButtonSelect?: (buttonId: WandButtonId | null) => void;
}

export interface Wand3DInstance {
  updateTelemetry: (telemetry: WandTelemetry) => void;
  setBindings: (
    bindings: Partial<{
      default_mode: Partial<ModeBindingMap>;
      mouse_mode: Partial<ModeBindingMap>;
    }>,
  ) => void;
  getBindings: () => KeyBindingsConfig;
  setMode: (mode: WandMode) => void;
  setView: (view: WandViewId) => void;
  focusButton: (buttonId: WandButtonId | null) => void;
  resetBindings: () => void;
  resize: () => void;
  destroy: () => void;
}

export interface CommandItem {
  id: string;
  category: CommandCategory;
  label: string;
  shortLabel: string;
  subLabel: string;
  hotkey?: string;
  recommendedModes?: WandMode[];
}

export interface HardwareNodeMeta {
  id: WandButtonId;
  name: string;
  shortTag: string;
  hardwareHint: string;
  accentColor: string;
}

export interface ViewPreset {
  id: WandViewId;
  label: string;
  shortLabel: string;
  /** Spherical camera coordinates around the wand target */
  theta: number;
  phi: number;
  distance: number;
  targetY: number;
  /** Preferred side ("left" | "right") and vertical order for callout pins */
  calloutSides: Record<WandButtonId, "left" | "right">;
  visibleNodes?: WandButtonId[];
}

export const CATEGORY_TABS: ReadonlyArray<{
  id: CommandCategory;
  label: string;
  groupTitle: string;
}> = [
  { id: "voice_ai", label: "语音与AI", groupTitle: "魔棒语音与 Agent 交互" },
  { id: "pen_mouse", label: "笔鼠控制", groupTitle: "OV7251 120fps 光学笔鼠" },
  { id: "edit_shortcuts", label: "编辑快捷键", groupTitle: "IDE 常用编辑组合键" },
  { id: "system", label: "系统功能", groupTitle: "机身硬件与原厂切换" },
];

export const HARDWARE_NODES: Record<WandButtonId, HardwareNodeMeta> = {
  vol_up: {
    id: "vol_up",
    name: "音量+ 键",
    shortTag: "VOL+",
    hardwareHint: "右侧上方白色胶囊键（蓝线标识）",
    accentColor: "#3ea6ff",
  },
  vol_down: {
    id: "vol_down",
    name: "音量- 键",
    shortTag: "VOL-",
    hardwareHint: "右侧中上方白色胶囊键（红线标识）",
    accentColor: "#f06565",
  },
  power: {
    id: "power",
    name: "红色电源键",
    shortTag: "PWR",
    hardwareHint: "右侧下方亮面绯红实体电源键",
    accentColor: "#ef4444",
  },
  screen_touch: {
    id: "screen_touch",
    name: "1.9\" 触控屏",
    shortTag: "SCR",
    hardwareHint: "正面 320×170 电容触控屏",
    accentColor: "#e59a59",
  },
  tip_trigger: {
    id: "tip_trigger",
    name: "笔头微动",
    shortTag: "TIP",
    hardwareHint: "笔尖双白导轨机械压感开关",
    accentColor: "#00b8fc",
  },
  optical_sensor: {
    id: "optical_sensor",
    name: "笔头微距光学头",
    shortTag: "OPT",
    hardwareHint: "烟熏透明罩内 OV7251 镜头 + 双补光灯",
    accentColor: "#38d399",
  },
};

export const HARDWARE_NODE_ORDER: WandButtonId[] = [
  "vol_up",
  "vol_down",
  "power",
  "screen_touch",
  "tip_trigger",
  "optical_sensor",
];

export const COMMAND_CATALOG: ReadonlyArray<CommandItem> = [
  // 语音与 AI
  {
    id: "ptt_code_input",
    category: "voice_ai",
    label: "按住语音写码",
    shortLabel: "按住语音写码",
    subLabel: "口述写码进当前光标/输入框",
    recommendedModes: ["default_mode"],
  },
  {
    id: "ptt_agent_chat",
    category: "voice_ai",
    label: "直连 Antigravity 语音对话",
    shortLabel: "Antigravity 语音对话",
    subLabel: "免 API Key · 播报真实回复",
    recommendedModes: ["default_mode"],
  },
  {
    id: "toggle_voice_mode",
    category: "voice_ai",
    label: "开关原生 Voice Mode",
    shortLabel: "原生 Voice Mode",
    subLabel: "Antigravity 连续语音对话开关",
    recommendedModes: ["default_mode"],
  },
  {
    id: "approve_deny_touch",
    category: "voice_ai",
    label: "审批批准 / 拒绝",
    shortLabel: "审批批准 / 拒绝",
    subLabel: "触控屏绿盾放行 · 红盾拦截",
    recommendedModes: ["default_mode"],
  },
  {
    id: "approve",
    category: "voice_ai",
    label: "批准当前命令",
    shortLabel: "批准当前命令",
    subLabel: "Allow · 一键放行",
    recommendedModes: ["default_mode"],
  },
  {
    id: "deny",
    category: "voice_ai",
    label: "拒绝当前命令",
    shortLabel: "拒绝当前命令",
    subLabel: "Deny · 立即拦截",
    recommendedModes: ["default_mode"],
  },
  {
    id: "speak_status",
    category: "voice_ai",
    label: "播报当前状态",
    shortLabel: "播报当前状态",
    subLabel: "TTS 语音播报进度与余量",
    recommendedModes: ["default_mode", "mouse_mode"],
  },
  {
    id: "voice_polish_toggle",
    category: "voice_ai",
    label: "切换口语润色",
    shortLabel: "切换口语润色",
    subLabel: "AI 整理代码口述指令",
    recommendedModes: ["default_mode"],
  },
  {
    id: "pet_interact",
    category: "voice_ai",
    label: "互动小反 Agy",
    shortLabel: "互动小反 Agy",
    subLabel: "唤醒桌宠彩蛋与状态",
    recommendedModes: ["default_mode"],
  },

  // 笔鼠控制
  {
    id: "enter_mouse_mode",
    category: "pen_mouse",
    label: "按下进笔鼠模式",
    shortLabel: "按下进笔鼠模式",
    subLabel: "压下笔尖切入光流鼠标",
    recommendedModes: ["default_mode"],
  },
  {
    id: "optical_flow_move",
    category: "pen_mouse",
    label: "120fps 光流移动",
    shortLabel: "120fps 光流移动",
    subLabel: "OV7251 高速桌面追踪",
    recommendedModes: ["mouse_mode"],
  },
  {
    id: "mouse_drag",
    category: "pen_mouse",
    label: "光学鼠标左键/拖拽",
    shortLabel: "光学鼠标左键/拖拽",
    subLabel: "LMB Hold · 拖拽框选",
    recommendedModes: ["mouse_mode"],
  },
  {
    id: "mouse_left",
    category: "pen_mouse",
    label: "鼠标左键单击",
    shortLabel: "鼠标左键单击",
    subLabel: "双戳笔头 · LMB Click",
    recommendedModes: ["mouse_mode"],
  },
  {
    id: "mouse_right",
    category: "pen_mouse",
    label: "光学鼠标右键",
    shortLabel: "光学鼠标右键",
    subLabel: "RMB Context Menu",
    recommendedModes: ["mouse_mode"],
  },
  {
    id: "mouse_scroll",
    category: "pen_mouse",
    label: "触控屏滑动滚轮",
    shortLabel: "触控屏滑动滚轮",
    subLabel: "上下滑动平滑滚屏",
    recommendedModes: ["mouse_mode"],
  },
  {
    id: "mouse_dpi_cycle",
    category: "pen_mouse",
    label: "切换光流 DPI 档位",
    shortLabel: "切换 DPI 档位",
    subLabel: "600 / 1200 / 1800 DPI",
    recommendedModes: ["mouse_mode"],
  },

  // 编辑快捷键 (Logitech G HUB style crisp two-column list; exact hotkey:<combo> wire format)
  {
    id: "hotkey:Ctrl+S",
    category: "edit_shortcuts",
    label: "Ctrl + S 保存",
    shortLabel: "Ctrl + S",
    subLabel: "Save",
    hotkey: "Ctrl+S",
  },
  {
    id: "hotkey:Ctrl+Z",
    category: "edit_shortcuts",
    label: "Ctrl + Z 撤销",
    shortLabel: "Ctrl + Z",
    subLabel: "Undo",
    hotkey: "Ctrl+Z",
  },
  {
    id: "hotkey:Ctrl+Y",
    category: "edit_shortcuts",
    label: "Ctrl + Y 重做",
    shortLabel: "Ctrl + Y",
    subLabel: "Redo",
    hotkey: "Ctrl+Y",
  },
  {
    id: "hotkey:Ctrl+C",
    category: "edit_shortcuts",
    label: "Ctrl + C 复制",
    shortLabel: "Ctrl + C",
    subLabel: "Copy",
    hotkey: "Ctrl+C",
  },
  {
    id: "hotkey:Ctrl+V",
    category: "edit_shortcuts",
    label: "Ctrl + V 粘贴",
    shortLabel: "Ctrl + V",
    subLabel: "Paste",
    hotkey: "Ctrl+V",
  },
  {
    id: "hotkey:Ctrl+X",
    category: "edit_shortcuts",
    label: "Ctrl + X 剪切",
    shortLabel: "Ctrl + X",
    subLabel: "Cut",
    hotkey: "Ctrl+X",
  },
  {
    id: "hotkey:Ctrl+A",
    category: "edit_shortcuts",
    label: "Ctrl + A 全选",
    shortLabel: "Ctrl + A",
    subLabel: "Select All",
    hotkey: "Ctrl+A",
  },
  {
    id: "hotkey:Enter",
    category: "edit_shortcuts",
    label: "Enter 回车确认",
    shortLabel: "Enter",
    subLabel: "Confirm / Send",
    hotkey: "Enter",
  },
  {
    id: "hotkey:Escape",
    category: "edit_shortcuts",
    label: "Esc 取消返回",
    shortLabel: "Esc",
    subLabel: "Cancel / Escape",
    hotkey: "Escape",
  },
  {
    id: "hotkey:Ctrl+K",
    category: "edit_shortcuts",
    label: "Ctrl + K 行内指令",
    shortLabel: "Ctrl + K",
    subLabel: "Inline AI Edit",
    hotkey: "Ctrl+K",
  },

  // 系统功能
  {
    id: "switch_stock",
    category: "system",
    label: "切回原厂词典",
    shortLabel: "切回原厂词典",
    subLabel: "搜狗糖猫 S10 查词/复活",
  },
  {
    id: "toggle_led_fill",
    category: "system",
    label: "笔尖补光灯开关",
    shortLabel: "笔尖补光灯",
    subLabel: "双 SMD LED 扫描照明",
  },
  {
    id: "toggle_mode",
    category: "system",
    label: "切换语音 / 笔鼠模式",
    shortLabel: "切换语音/笔鼠",
    subLabel: "一键切入光流笔鼠",
  },
  {
    id: "",
    category: "system",
    label: "短按息屏 / 亮屏",
    shortLabel: "息屏 / 亮屏",
    subLabel: "电源键默认待机唤醒",
  },
  {
    id: "mute_tts",
    category: "system",
    label: "静音 / 恢复播报",
    shortLabel: "静音切换",
    subLabel: "机身尾部扬声器开关",
  },
  {
    id: "unassigned",
    category: "system",
    label: "禁用此按键",
    shortLabel: "未分配",
    subLabel: "Disable",
  },
];

export const COMMAND_BY_ID: Record<string, CommandItem> = Object.fromEntries(
  COMMAND_CATALOG.map((item) => [item.id, item]),
);

export const DEFAULT_KEY_BINDINGS: KeyBindingsConfig = {
  default_mode: {
    vol_up: "ptt_code_input",
    vol_down: "ptt_agent_chat",
    power: "",
    screen_touch: "approve_deny_touch",
    tip_trigger: "enter_mouse_mode",
    optical_sensor: "toggle_led_fill",
  },
  mouse_mode: {
    vol_up: "mouse_drag",
    vol_down: "mouse_right",
    power: "mouse_right",
    screen_touch: "mouse_scroll",
    tip_trigger: "mouse_left",
    optical_sensor: "optical_flow_move",
  },
};

export const VIEW_PRESETS: ReadonlyArray<ViewPreset> = [
  {
    id: "front",
    label: "视图 1 (正面)",
    shortLabel: "视图 1",
    theta: 0.24,
    phi: 1.49,
    distance: 13.1,
    targetY: -0.08,
    calloutSides: {
      screen_touch: "left",
      tip_trigger: "left",
      optical_sensor: "left",
      vol_up: "right",
      vol_down: "right",
      power: "right",
    },
  },
  {
    id: "side_keys",
    label: "视图 2 (音量键侧)",
    shortLabel: "视图 2",
    theta: 1.44,
    phi: 1.51,
    distance: 12.6,
    targetY: -0.05,
    calloutSides: {
      vol_up: "left",
      vol_down: "left",
      power: "left",
      screen_touch: "right",
      tip_trigger: "right",
      optical_sensor: "right",
    },
    visibleNodes: ["vol_up", "vol_down", "power"],
  },
  {
    id: "rear_port",
    label: "视图 3 (电源/背侧)",
    shortLabel: "视图 3",
    theta: 2.38,
    phi: 1.38,
    distance: 12.9,
    targetY: -0.04,
    calloutSides: {
      vol_up: "left",
      vol_down: "left",
      power: "left",
      screen_touch: "right",
      tip_trigger: "right",
      optical_sensor: "right",
    },
    visibleNodes: ["vol_up", "vol_down", "power", "tip_trigger", "optical_sensor"],
  },
  {
    id: "optical_tip",
    label: "视图 4 (笔尖光学头)",
    shortLabel: "视图 4",
    theta: -0.44,
    phi: 1.72,
    distance: 6.45,
    targetY: -2.18,
    calloutSides: {
      tip_trigger: "left",
      optical_sensor: "right",
      power: "right",
      screen_touch: "left",
      vol_up: "right",
      vol_down: "right",
    },
    visibleNodes: ["tip_trigger", "optical_sensor"],
  },
  {
    id: "orbit_360",
    label: "自由 360°",
    shortLabel: "360°",
    theta: 0.34,
    phi: 1.46,
    distance: 13.6,
    targetY: -0.08,
    calloutSides: {
      screen_touch: "left",
      tip_trigger: "left",
      optical_sensor: "left",
      vol_up: "right",
      vol_down: "right",
      power: "right",
    },
  },
];

function normalizeModeMap(
  base: ModeBindingMap,
  raw?: Record<string, unknown>,
): ModeBindingMap {
  const out: ModeBindingMap = { ...base };
  if (!raw || typeof raw !== "object") return out;
  const keyAliases: Record<string, WandButtonId> = {
    vol_up: "vol_up",
    volume_up: "vol_up",
    vol_down: "vol_down",
    volume_down: "vol_down",
    power: "power",
    power_red: "power",
    power_key: "power",
    screen_touch: "screen_touch",
    tip_trigger: "tip_trigger",
    optical_sensor: "optical_sensor",
  };
  for (const [k, v] of Object.entries(raw)) {
    const slot = keyAliases[k];
    if (!slot) continue;
    if (typeof v === "string") {
      if (v === "" && slot === "power") {
        out[slot] = "";
      } else if (v) {
        out[slot] = v;
      }
    } else if (
      v &&
      typeof v === "object" &&
      typeof (v as { action?: unknown }).action === "string"
    ) {
      const act = (v as { action: string }).action;
      if (act === "" && slot === "power") out[slot] = "";
      else if (act) out[slot] = act;
    }
  }
  return out;
}

export function cloneBindings(
  src?: Partial<{
    default_mode: Partial<ModeBindingMap> & Record<string, unknown>;
    mouse_mode: Partial<ModeBindingMap> & Record<string, unknown>;
  }>,
): KeyBindingsConfig {
  return {
    default_mode: normalizeModeMap(
      DEFAULT_KEY_BINDINGS.default_mode,
      src?.default_mode as Record<string, unknown> | undefined,
    ),
    mouse_mode: normalizeModeMap(
      DEFAULT_KEY_BINDINGS.mouse_mode,
      src?.mouse_mode as Record<string, unknown> | undefined,
    ),
  };
}

export function getCommandLabel(cmdId: string): string {
  if (cmdId === "") return "息屏 / 亮屏";
  return COMMAND_BY_ID[cmdId]?.shortLabel ?? cmdId;
}
