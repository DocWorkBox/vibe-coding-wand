/**
 * Vibe Coding Wand — Hybrid Blender Cycles Studio + Three.js GLTFLoader 3D Key Mapper.
 *
 * Architecture:
 *   - Views 1 ~ 4 (`front`, `side_keys`, `rear_port`, `optical_tip`):
 *       Displays Blender 4.3 Cycles RTX ray-traced studio photography (transparent RGBA WebP)
 *       with exact CAD-projected G HUB breathing dots & 1px elbow leader lines, smooth
 *       crossfade to Pen-Mouse ice-blue lit renders, and a live 1:1 `pen-ui/Main.qml` (170x320)
 *       HUD canvas synced seamlessly onto View 1's 1.9" display!
 *   - View 5 (`自由 360°` / `orbit_360` — or dragging directly on the wand):
 *       Lazy-mounts Three.js WebGL + `GLTFLoader.parse()` loading our Blender-exported
 *       `tr205_blender.glb` completely in-memory (zero network calls, 100% CSP `default-src 'none'`
 *       compliant!), with procedural softbox PMREM reflections, live 170x320 screen texture,
 *       360° damped orbit, wheel zoom, raycast button selection, and real-time 3D->2D callouts!
 */

import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";
import {
  BLENDER_ANCHORS,
  BLENDER_GLB_BASE64,
  BLENDER_RENDERS,
} from "./blenderAssets.ts";
import { createCanvasFallback, type CanvasFallbackController } from "./canvasFallback.ts";
import { createScreenCanvasController } from "./screenTexture.ts";
import {
  CATEGORY_TABS,
  COMMAND_BY_ID,
  COMMAND_CATALOG,
  DEFAULT_KEY_BINDINGS,
  HARDWARE_NODE_ORDER,
  HARDWARE_NODES,
  VIEW_PRESETS,
  cloneBindings,
  getCommandLabel,
  type CommandCategory,
  type KeyBindingsConfig,
  type Wand3DInstance,
  type Wand3DOptions,
  type WandButtonId,
  type WandMode,
  type WandTelemetry,
  type WandViewId,
} from "./types.ts";
import {
  buildTeemoWandModel,
  createStudioEnvironment,
  type WandModelRig,
} from "./wandModel.ts";
import { ensureWand3DStyles } from "./wand3dStyles.ts";

export {
  CATEGORY_TABS,
  COMMAND_BY_ID,
  COMMAND_CATALOG,
  DEFAULT_KEY_BINDINGS,
  HARDWARE_NODES,
  HARDWARE_NODE_ORDER,
  VIEW_PRESETS,
  cloneBindings,
  getCommandLabel,
};

export type {
  CommandCategory,
  KeyBindingsConfig,
  Wand3DInstance,
  Wand3DOptions,
  WandButtonId,
  WandMode,
  WandTelemetry,
  WandViewId,
};

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function escHtml(s: string): string {
  return String(s)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function base64ToArrayBuffer(b64: string): ArrayBuffer {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) {
    bytes[i] = bin.charCodeAt(i);
  }
  return bytes.buffer;
}

/**
 * 100% CSP-safe (`blob:`-free) 1024x512 PBR CanvasTextures for `Tail_SpeakerGrille`.
 * Exact 1:1 port of Cycles v4 `generate_textures.py` (#204/#205/#209):
 * - Unified deep sandblasted titanium-gunmetal (#58606B, metalness 0.78, roughness 82/255 ~0.32)
 * - 4.2% top solid gunmetal rim + 8.8% left/right front-side gunmetal cheeks + rounded hairline bezel
 * - Aspect-compensated elliptical draw (rx=6.4, ry=7.0) so 3D wrapped holes are 1.000:1 true circles (#080A0E).
 */
function createGlbSpeakerGrilleTextures(anisotropy: number): {
  map: THREE.CanvasTexture;
  bumpMap: THREE.CanvasTexture;
  roughnessMap: THREE.CanvasTexture;
} {
  const W = 1024;
  const H = 512;
  const topBandH = Math.round(H * 0.042);
  const sideMargin = Math.round(W * 0.088);
  const cornerR = 34;

  const colCanvas = document.createElement("canvas");
  colCanvas.width = W;
  colCanvas.height = H;
  const dc = colCanvas.getContext("2d")!;

  const bumpCanvas = document.createElement("canvas");
  bumpCanvas.width = W;
  bumpCanvas.height = H;
  const db = bumpCanvas.getContext("2d")!;

  const roughCanvas = document.createElement("canvas");
  roughCanvas.width = W;
  roughCanvas.height = H;
  const dr = roughCanvas.getContext("2d")!;

  // Unified deep sandblasted titanium-gunmetal base: #58606B (rgb 88, 96, 107), roughness 82/255 (~0.32)
  dc.fillStyle = "#58606B";
  dc.fillRect(0, 0, W, H);
  db.fillStyle = "rgb(236,236,236)";
  db.fillRect(0, 0, W, H);
  dr.fillStyle = "rgb(82,82,82)";
  dr.fillRect(0, 0, W, H);

  for (let y = 0; y < H; y += 2) {
    const delta = Math.round(Math.sin(y * 0.54) * 2);
    dc.fillStyle = `rgb(${88 + delta},${96 + delta},${107 + delta})`;
    dc.fillRect(0, y, W, 1);
  }

  const strokeRoundRect = (
    ctx: CanvasRenderingContext2D,
    x: number,
    y: number,
    w: number,
    h: number,
    r: number,
  ) => {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
    ctx.stroke();
  };

  // Subtle recessed hairline rounded-corner bezel framing the perforated field (matches ed73e536.jpg & 8c5180ea.jpg)
  dc.strokeStyle = "rgb(36,40,48)";
  dc.lineWidth = 3.5;
  strokeRoundRect(dc, sideMargin, topBandH, W - sideMargin * 2, H + 40, cornerR);

  db.strokeStyle = "rgb(124,124,124)";
  db.lineWidth = 3.5;
  strokeRoundRect(db, sideMargin, topBandH, W - sideMargin * 2, H + 40, cornerR);

  dc.strokeStyle = "rgb(108,116,128)";
  dc.lineWidth = 1.5;
  strokeRoundRect(
    dc,
    sideMargin + 3,
    topBandH + 3,
    W - (sideMargin + 3) * 2,
    H + 40,
    Math.max(4, cornerR - 3),
  );

  const padX = 11.0;
  const padY = 12.0;
  const ix0 = sideMargin + padX;
  const ix1 = W - sideMargin - padX;
  const iy0 = topBandH + padY;
  const irad = Math.max(4.0, cornerR - 9.0);

  const insideRoundedGrille = (cx: number, cy: number): boolean => {
    if (cx < ix0 || cx > ix1 || cy < iy0 || cy > H + 6) return false;
    if (cx < ix0 + irad && cy < iy0 + irad) {
      const dx = ix0 + irad - cx;
      const dy = iy0 + irad - cy;
      return dx * dx + dy * dy <= irad * irad;
    }
    if (cx > ix1 - irad && cy < iy0 + irad) {
      const dx = cx - (ix1 - irad);
      const dy = iy0 + irad - cy;
      return dx * dx + dy * dy <= irad * irad;
    }
    return true;
  };

  // Aspect-compensated staggered perforations (exact 1:1 round holes on 3D cylindrical wrap)
  const sx = 20.0;
  const sy = 22.0;
  const rxHole = 6.4;
  const ryHole = 7.0;
  const startY = topBandH + 14.0;
  const rows = Math.floor((H - startY) / sy) + 2;
  const cols = Math.floor(W / sx) + 2;

  for (let row = 0; row < rows; row++) {
    const cy = startY + row * sy;
    const ox = row % 2 === 1 ? sx * 0.5 : 0.0;

    for (let ci = -1; ci <= cols; ci++) {
      const cx = ci * sx + ox;
      if (!insideRoundedGrille(cx, cy)) continue;

      // Color: machined micro-chamfer rim -> steep dark anodized wall -> deep jet-black cavity (#080A0E)
      dc.beginPath();
      dc.ellipse(cx, cy, rxHole + 1.0, ryHole + 1.2, 0, 0, Math.PI * 2);
      dc.fillStyle = "rgb(112,120,132)";
      dc.fill();

      dc.beginPath();
      dc.ellipse(cx, cy, rxHole + 0.4, ryHole + 0.5, 0, 0, Math.PI * 2);
      dc.fillStyle = "rgb(30,34,42)";
      dc.fill();

      dc.beginPath();
      dc.ellipse(cx, cy, rxHole - 0.3, ryHole - 0.4, 0, 0, Math.PI * 2);
      dc.fillStyle = "#080A0E";
      dc.fill();

      // Bump: smooth sloped bevel gradient
      const bGrad = db.createRadialGradient(cx, cy, rxHole * 0.45, cx, cy, ryHole + 1.2);
      bGrad.addColorStop(0.0, "rgb(8,8,8)");
      bGrad.addColorStop(0.68, "rgb(24,24,24)");
      bGrad.addColorStop(0.86, "rgb(140,140,140)");
      bGrad.addColorStop(1.0, "rgb(236,236,236)");
      db.beginPath();
      db.ellipse(cx, cy, rxHole + 1.1, ryHole + 1.2, 0, 0, Math.PI * 2);
      db.fillStyle = bGrad;
      db.fill();

      // Roughness: matte 0.95 inside acoustic hole cavity so holes never glare
      dr.beginPath();
      dr.ellipse(cx, cy, rxHole, ryHole, 0, 0, Math.PI * 2);
      dr.fillStyle = "rgb(242,242,242)";
      dr.fill();
    }
  }

  const map = new THREE.CanvasTexture(colCanvas);
  map.flipY = false;
  map.colorSpace = THREE.SRGBColorSpace;
  map.anisotropy = anisotropy;
  map.needsUpdate = true;

  const bumpMap = new THREE.CanvasTexture(bumpCanvas);
  bumpMap.flipY = false;
  bumpMap.anisotropy = anisotropy;
  bumpMap.needsUpdate = true;

  const roughnessMap = new THREE.CanvasTexture(roughCanvas);
  roughnessMap.flipY = false;
  roughnessMap.anisotropy = anisotropy;
  roughnessMap.needsUpdate = true;

  return { map, bumpMap, roughnessMap };
}

/**
 * 100% CSP-safe (`blob:`-free) 512x1024 RGBA CanvasTexture for `Back_DecalPatch`.
 * Transparent background composited cleanly onto the pearl-white shell:
 * square QR sticker + subtle embossed "Teemo" wordmark + crisp TR205 regulatory inscription.
 */
function createGlbBackDecalTexture(anisotropy: number): THREE.CanvasTexture {
  const W = 512;
  const H = 1024;
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d")!;
  ctx.clearRect(0, 0, W, H);

  const roundRect = (x: number, y: number, w: number, h: number, r: number) => {
    ctx.beginPath();
    ctx.moveTo(x + r, y);
    ctx.arcTo(x + w, y, x + w, y + h, r);
    ctx.arcTo(x + w, y + h, x, y + h, r);
    ctx.arcTo(x, y + h, x, y, r);
    ctx.arcTo(x, y, x + w, y, r);
    ctx.closePath();
  };

  // 1. Clean square QR sticker right below the white U-arch
  const qs = 122;
  const qx = Math.round((W - qs) / 2);
  const qy = 55;
  roundRect(qx, qy, qs, qs, 7);
  ctx.fillStyle = "rgba(222, 224, 226, 0.94)";
  ctx.fill();
  ctx.lineWidth = 1;
  ctx.strokeStyle = "rgba(182, 186, 192, 0.72)";
  ctx.stroke();

  const gridN = 15;
  const pad = 12;
  const cell = (qs - pad * 2) / gridN;
  const isFinder = (rr: number, cc: number): boolean => {
    if (rr === 0 || rr === 4 || cc === 0 || cc === 4) return true;
    if (rr === 1 || rr === 3 || cc === 1 || cc === 3) return false;
    return true;
  };
  ctx.fillStyle = "rgba(32, 36, 42, 0.96)";
  for (let r = 0; r < gridN; r++) {
    for (let c = 0; c < gridN; c++) {
      let filled = false;
      if (r < 5 && c < 5) {
        filled = isFinder(r, c);
      } else if (r < 5 && c >= gridN - 5) {
        filled = isFinder(r, c - (gridN - 5));
      } else if (r >= gridN - 5 && c < 5) {
        filled = isFinder(r - (gridN - 5), c);
      } else if (r === 5 || c === 5) {
        filled = false;
      } else {
        filled = (r * 29 + c * 17 + r * c * 7) % 11 < 5;
      }
      if (filled) {
        ctx.fillRect(
          qx + pad + c * cell,
          qy + pad + r * cell,
          Math.max(1, cell - 0.55),
          Math.max(1, cell - 0.55),
        );
      }
    }
  }

  // 2. Tone-on-tone embossed "Teemo" wordmark along barrel (rotated 90° CW)
  ctx.save();
  ctx.translate(W / 2, 362);
  ctx.rotate(Math.PI / 2);
  ctx.font = '700 62px "Segoe UI", "Helvetica Neue", Arial, sans-serif';
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.lineWidth = 2.6;
  ctx.strokeStyle = "rgba(166, 172, 180, 0.42)";
  ctx.strokeText("Teemo", 0, 1);
  ctx.fillStyle = "rgba(202, 206, 212, 0.56)";
  ctx.fillText("Teemo", 0, 0);
  ctx.restore();

  // 3. Crisp laser-etched TR205 specification & certification marks (rotated 90° CW)
  ctx.save();
  ctx.translate(W / 2, 712);
  ctx.rotate(Math.PI / 2);
  const ink = "rgba(68, 74, 84, 0.84)";
  ctx.textAlign = "left";
  ctx.textBaseline = "alphabetic";
  ctx.fillStyle = ink;
  ctx.font = '700 18px "Microsoft YaHei", "Segoe UI", sans-serif';
  ctx.fillText("糖猫词典笔", -146, -64);
  ctx.font = '400 14.5px "Microsoft YaHei", "Segoe UI", sans-serif';
  ctx.fillText("型      号: TR205", -146, -36);
  ctx.fillText("输      入: 5.0V = 1A", -146, -11);
  ctx.fillText("CMIIT ID: 2020DP3875", -146, 14);
  ctx.fillStyle = "rgba(82, 88, 98, 0.8)";
  ctx.font = '400 12.5px "Microsoft YaHei", "Segoe UI", sans-serif';
  ctx.fillText("北京搜狗科技发展有限公司", -146, 42);
  ctx.fillStyle = "rgba(110, 118, 130, 0.75)";
  ctx.font = '700 11px "Cascadia Code", Consolas, monospace';
  ctx.fillText("VIBE CODING WAND EDITION", -146, 66);

  // RoHS 10 circle & CCC oval
  ctx.strokeStyle = ink;
  ctx.lineWidth = 1.8;
  ctx.beginPath();
  ctx.arc(119, -52, 17, 0, Math.PI * 2);
  ctx.stroke();
  ctx.fillStyle = ink;
  ctx.font = '700 13px "Cascadia Code", Consolas, monospace';
  ctx.textAlign = "center";
  ctx.textBaseline = "middle";
  ctx.fillText("10", 119, -52);

  ctx.beginPath();
  ctx.ellipse(119, -8, 21, 13.5, 0, 0, Math.PI * 2);
  ctx.stroke();
  ctx.font = '700 11.5px "Cascadia Code", Consolas, monospace';
  ctx.fillText("CCC", 119, -8);
  ctx.restore();

  const tex = new THREE.CanvasTexture(canvas);
  tex.flipY = false;
  tex.colorSpace = THREE.SRGBColorSpace;
  tex.anisotropy = anisotropy;
  tex.needsUpdate = true;
  return tex;
}

interface PinDomElements {
  id: WandButtonId;
  line: SVGPolylineElement;
  dot: HTMLButtonElement;
  label: HTMLDivElement;
  cmdEl: HTMLSpanElement;
  hwEl: HTMLSpanElement;
}

interface GlbRigHandle {
  root: THREE.Group;
  anchors: Record<WandButtonId, THREE.Object3D>;
  interactiveMeshes: THREE.Object3D[];
  ledMaterials: THREE.MeshStandardMaterial[];
  lensMaterials: THREE.MeshStandardMaterial[];
  tipPointLight: THREE.PointLight;
  buttonMats: Partial<Record<WandButtonId, THREE.MeshStandardMaterial[]>>;
}

export function mountWand3DMapper(
  container: HTMLElement,
  opts: Wand3DOptions = {},
): Wand3DInstance {
  ensureWand3DStyles();

  // -------------------- Reactive State --------------------
  let bindings: KeyBindingsConfig = cloneBindings(opts.initialBindings);
  let activeMode: WandMode = opts.initialMode ?? "default_mode";
  let activeView: WandViewId = opts.initialView ?? "front";
  let activeCategory: CommandCategory =
    activeMode === "mouse_mode" ? "pen_mouse" : "voice_ai";
  let searchQuery = "";
  let selectedButton: WandButtonId | null = "vol_up";
  let hoveredButton: WandButtonId | null = null;
  let draggingCmdId: string | null = null;
  let userHasOrbited = false;
  let destroyed = false;

  let telemetry: WandTelemetry = {
    connected: true,
    mode: "idle",
    mouseActive: activeMode === "mouse_mode",
    battery: 96,
    quotaPct: 84,
    focus: "小反待命中 · 按住音量+写码",
    model: "gemini-4-neon",
    connectionType: "Wi-Fi",
    ledBrightness: 90,
    ...(opts.initialTelemetry ?? {}),
  };

  // -------------------- DOM Skeleton --------------------
  container.innerHTML = "";
  const root = document.createElement("div");
  root.className = "w3d-root";
  root.innerHTML = `
    <aside class="w3d-panel" aria-label="按键分配面板">
      <div class="w3d-panel-head">
        <h2 class="w3d-panel-title">按键分配</h2>
        <button type="button" class="w3d-icon-btn" data-role="reset-btn" title="恢复全部默认按键绑定">
          ↺ 重置默认
        </button>
      </div>
      <div class="w3d-cat-tabs" data-role="cat-tabs"></div>
      <p class="w3d-hint-line">将命令拖至右侧发光圆点，或先点选按键再点击命令完成改绑。</p>
      <div class="w3d-search-wrap">
        <svg class="w3d-search-icon" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2">
          <circle cx="9" cy="9" r="6"></circle>
          <path d="M13.8 13.8L18 18" stroke-linecap="round"></path>
        </svg>
        <input type="text" class="w3d-search-input" data-role="search-input" placeholder="搜索命令" autocomplete="off" />
        <button type="button" class="w3d-search-clear" data-role="search-clear" style="display:none;" title="清空搜索">×</button>
      </div>
      <div class="w3d-target-bar" data-role="target-bar">
        <div class="w3d-target-left">
          <span class="w3d-target-dot"></span>
          <span class="w3d-target-name" data-role="target-name"></span>
        </div>
        <span class="w3d-target-sub" data-role="target-sub"></span>
      </div>
      <div class="w3d-group-head">
        <span data-role="group-title"></span>
        <span style="font-size:11px;color:#6e7684;font-weight:500;" data-role="group-count"></span>
      </div>
      <div class="w3d-cmd-list" data-role="cmd-list"></div>
    </aside>

    <section class="w3d-stage" data-role="stage" aria-label="Blender Cycles 与 3D 魔棒交互舞台">
      <div class="w3d-toast" data-role="toast"></div>
      <div class="w3d-stage-meta">
        <span class="w3d-stage-chip" data-role="mode-chip">默认模式 · 魔棒语音</span>
        <span class="w3d-stage-chip" data-role="render-chip">Blender Cycles 光追影棚 · 拖拽进入 360°</span>
      </div>
      <div class="w3d-canvas-wrap" data-role="canvas-wrap">
        <div class="w3d-studio-layer" data-role="studio-layer">
          <div class="w3d-studio-frame" data-role="studio-frame">
            <img class="w3d-studio-img" data-role="studio-img-base" alt="Teemo TR205 Studio Render" draggable="false" />
            <img class="w3d-studio-img w3d-studio-img-lit" data-role="studio-img-lit" alt="Teemo TR205 Pen-Mouse Lit Render" draggable="false" />
            <div class="w3d-live-screen" data-role="live-screen"></div>
          </div>
        </div>
        <canvas class="w3d-canvas" data-role="canvas"></canvas>
        <svg class="w3d-svg-overlay" data-role="svg-overlay"></svg>
        <div class="w3d-callout-layer" data-role="callout-layer"></div>
      </div>
      <footer class="w3d-stage-footer">
        <div class="w3d-view-pills" data-role="view-pills"></div>
        <div class="w3d-mode-switch" role="group" aria-label="默认模式与笔鼠模式切换">
          <span class="w3d-mode-lbl" data-role="lbl-default">默认模式 (魔棒语音)</span>
          <button type="button" class="w3d-toggle-track" data-role="mode-toggle" aria-pressed="false" title="切换默认模式 / 笔鼠模式">
            <span class="w3d-toggle-knob"></span>
          </button>
          <span class="w3d-mode-lbl" data-role="lbl-mouse">笔鼠模式 (笔头压下)</span>
        </div>
      </footer>
    </section>
  `;
  container.appendChild(root);

  const q = <T extends Element>(role: string): T =>
    root.querySelector(`[data-role="${role}"]`) as T;

  const resetBtn = q<HTMLButtonElement>("reset-btn");
  const catTabsEl = q<HTMLDivElement>("cat-tabs");
  const searchInput = q<HTMLInputElement>("search-input");
  const searchClear = q<HTMLButtonElement>("search-clear");
  const targetBarEl = q<HTMLDivElement>("target-bar");
  const targetNameEl = q<HTMLSpanElement>("target-name");
  const targetSubEl = q<HTMLSpanElement>("target-sub");
  const groupTitleEl = q<HTMLSpanElement>("group-title");
  const groupCountEl = q<HTMLSpanElement>("group-count");
  const cmdListEl = q<HTMLDivElement>("cmd-list");
  const stageEl = q<HTMLElement>("stage");
  const toastEl = q<HTMLDivElement>("toast");
  const modeChipEl = q<HTMLSpanElement>("mode-chip");
  const renderChipEl = q<HTMLSpanElement>("render-chip");
  const canvasWrap = q<HTMLDivElement>("canvas-wrap");
  const studioLayer = q<HTMLDivElement>("studio-layer");
  const studioFrame = q<HTMLDivElement>("studio-frame");
  const studioImgBase = q<HTMLImageElement>("studio-img-base");
  const studioImgLit = q<HTMLImageElement>("studio-img-lit");
  const liveScreenSlot = q<HTMLDivElement>("live-screen");
  const canvasEl = q<HTMLCanvasElement>("canvas");
  const svgOverlay = q<SVGSVGElement>("svg-overlay");
  const calloutLayer = q<HTMLDivElement>("callout-layer");
  const viewPillsEl = q<HTMLDivElement>("view-pills");
  const lblDefaultEl = q<HTMLSpanElement>("lbl-default");
  const lblMouseEl = q<HTMLSpanElement>("lbl-mouse");
  const modeToggleBtn = q<HTMLButtonElement>("mode-toggle");

  // -------------------- Live 1:1 Main.qml (170x320) Screen Canvas --------------------
  const sprites =
    opts.sprites ??
    (typeof window !== "undefined"
      ? (window as unknown as { __AGY_SPRITES__?: Record<string, string> })
          .__AGY_SPRITES__
      : undefined);
  const screenCtrl = createScreenCanvasController(sprites);
  liveScreenSlot.appendChild(screenCtrl.canvas);

  // -------------------- Toast Helper --------------------
  let toastTimer: number | null = null;
  function showToast(message: string): void {
    toastEl.textContent = message;
    toastEl.classList.add("show");
    if (toastTimer !== null) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      toastEl.classList.remove("show");
      toastTimer = null;
    }, 2400);
  }

  // -------------------- Pin Overlay Creation --------------------
  const SVG_NS = "http://www.w3.org/2000/svg";
  const pinMap = new Map<WandButtonId, PinDomElements>();

  for (const id of HARDWARE_NODE_ORDER) {
    const meta = HARDWARE_NODES[id];

    const line = document.createElementNS(SVG_NS, "polyline");
    line.setAttribute("class", "w3d-leader-line");
    svgOverlay.appendChild(line);

    const dot = document.createElement("button");
    dot.type = "button";
    dot.className = "w3d-pin-dot";
    dot.setAttribute("aria-label", meta.name);
    dot.title = `${meta.name} · ${meta.hardwareHint}`;
    calloutLayer.appendChild(dot);

    const label = document.createElement("div");
    label.className = "w3d-pin-label";
    label.innerHTML = `
      <span class="w3d-pin-cmd"></span>
      <span class="w3d-pin-hw">
        <span class="w3d-pin-tag">${escHtml(meta.shortTag)}</span>
        <span class="w3d-pin-hwname">${escHtml(meta.name)}</span>
      </span>
    `;
    calloutLayer.appendChild(label);

    const cmdEl = label.querySelector(".w3d-pin-cmd") as HTMLSpanElement;
    const hwEl = label.querySelector(".w3d-pin-hwname") as HTMLSpanElement;

    const bindDropHandlers = (el: HTMLElement) => {
      el.addEventListener("mouseenter", () => {
        hoveredButton = id;
        syncPinHighlightClasses();
      });
      el.addEventListener("mouseleave", () => {
        if (hoveredButton === id) {
          hoveredButton = null;
          syncPinHighlightClasses();
        }
      });
      el.addEventListener("click", (ev) => {
        ev.stopPropagation();
        selectButton(id, true);
      });
      el.addEventListener("dragover", (ev) => {
        ev.preventDefault();
        if (ev.dataTransfer) ev.dataTransfer.dropEffect = "copy";
        hoveredButton = id;
        dot.classList.add("drop-over");
        label.classList.add("drop-over");
        line.classList.add("drop-over");
      });
      el.addEventListener("dragleave", () => {
        dot.classList.remove("drop-over");
        label.classList.remove("drop-over");
        line.classList.remove("drop-over");
      });
      el.addEventListener("drop", (ev) => {
        ev.preventDefault();
        dot.classList.remove("drop-over");
        label.classList.remove("drop-over");
        line.classList.remove("drop-over");
        const cmdId =
          ev.dataTransfer?.getData("text/plain") || draggingCmdId || "";
        if (cmdId && COMMAND_BY_ID[cmdId]) {
          assignCommand(id, cmdId);
        }
        draggingCmdId = null;
      });
    };

    bindDropHandlers(dot);
    bindDropHandlers(label);

    pinMap.set(id, { id, line, dot, label, cmdEl, hwEl });
  }

  // -------------------- Studio Render Layer Sync --------------------
  function syncStudioImages(): void {
    const is360 = activeView === "orbit_360";
    const isMouse = activeMode === "mouse_mode" || Boolean(telemetry.mouseActive);

    studioLayer.classList.toggle("is-hidden", is360);
    canvasEl.classList.toggle("is-3d-active", is360);
    renderChipEl.textContent = is360
      ? "Blender 高精度 .GLB · 360° 拖拽旋转 / 滚轮缩放"
      : "Blender Cycles 光追影棚 · 拖拽进入 360°";

    if (is360) {
      liveScreenSlot.classList.remove("visible");
      ensure3DEngine();
      return;
    }

    if (activeView === "front") {
      studioImgBase.src = BLENDER_RENDERS.front;
      studioImgLit.src = BLENDER_RENDERS.front_mouse;
      studioImgLit.classList.toggle("visible", isMouse);
      liveScreenSlot.classList.add("visible");
      positionLiveScreenOverlay();
    } else if (activeView === "optical_tip") {
      studioImgBase.src = BLENDER_RENDERS.optical_tip;
      studioImgLit.src = BLENDER_RENDERS.optical_tip_lit;
      studioImgLit.classList.toggle("visible", isMouse);
      liveScreenSlot.classList.remove("visible");
    } else if (activeView === "side_keys") {
      studioImgBase.src = BLENDER_RENDERS.side_keys;
      studioImgLit.classList.remove("visible");
      liveScreenSlot.classList.remove("visible");
    } else {
      studioImgBase.src = BLENDER_RENDERS.rear_port;
      studioImgLit.classList.remove("visible");
      liveScreenSlot.classList.remove("visible");
    }
  }

  function positionLiveScreenOverlay(): void {
    const frontAnchors = BLENDER_ANCHORS.front;
    if (!frontAnchors?.screen_tl || !frontAnchors?.screen_br) return;
    const tl = frontAnchors.screen_tl;
    const tr = frontAnchors.screen_tr;
    const bl = frontAnchors.screen_bl;
    const br = frontAnchors.screen_br;

    const leftPct = Math.min(tl.x, bl.x) * 100;
    const rightPct = Math.max(tr.x, br.x) * 100;
    const topPct = Math.min(tl.y, tr.y) * 100;
    const botPct = Math.max(bl.y, br.y) * 100;

    liveScreenSlot.style.left = `${(leftPct + 0.12).toFixed(3)}%`;
    liveScreenSlot.style.top = `${(topPct + 0.12).toFixed(3)}%`;
    liveScreenSlot.style.width = `${Math.max(1, rightPct - leftPct - 0.24).toFixed(3)}%`;
    liveScreenSlot.style.height = `${Math.max(1, botPct - topPct - 0.24).toFixed(3)}%`;
  }

  // -------------------- UI Rendering Functions --------------------
  function getBoundButtonsForCommand(cmdId: string): WandButtonId[] {
    const modeMap = bindings[activeMode];
    return HARDWARE_NODE_ORDER.filter((btnId) => modeMap[btnId] === cmdId);
  }

  function syncPinLabelsText(): void {
    const modeMap = bindings[activeMode];
    for (const id of HARDWARE_NODE_ORDER) {
      const pin = pinMap.get(id)!;
      const cmdId = modeMap[id];
      pin.cmdEl.textContent = getCommandLabel(cmdId);
    }
  }

  function syncPinHighlightClasses(): void {
    for (const id of HARDWARE_NODE_ORDER) {
      const pin = pinMap.get(id)!;
      const isActive = selectedButton === id || hoveredButton === id;
      pin.dot.classList.toggle("active", isActive);
      pin.label.classList.toggle("active", isActive);
      pin.line.classList.toggle("active", isActive);
    }
  }

  function renderCategoryTabs(): void {
    catTabsEl.innerHTML = CATEGORY_TABS.map(
      (tab) => `
        <button type="button" class="w3d-cat-tab ${tab.id === activeCategory ? "active" : ""}" data-cat="${tab.id}">
          ${escHtml(tab.label)}
        </button>
      `,
    ).join("");

    catTabsEl.querySelectorAll<HTMLButtonElement>(".w3d-cat-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeCategory = btn.dataset.cat as CommandCategory;
        renderCategoryTabs();
        renderCommandList();
      });
    });
  }

  function renderTargetBar(): void {
    const modeText = activeMode === "mouse_mode" ? "笔鼠模式" : "默认模式";
    if (!selectedButton) {
      targetBarEl.classList.add("idle");
      targetNameEl.textContent = "点击右侧魔棒圆点选择按键";
      targetSubEl.textContent = modeText;
      return;
    }
    const meta = HARDWARE_NODES[selectedButton];
    const currentCmd = getCommandLabel(bindings[activeMode][selectedButton]);
    targetBarEl.classList.remove("idle");
    targetNameEl.textContent = `${meta.shortTag} · ${meta.name}`;
    targetSubEl.textContent = `${modeText} → ${currentCmd}`;
  }

  function renderCommandList(): void {
    const query = searchQuery.trim().toLowerCase();
    const currentCat = CATEGORY_TABS.find((t) => t.id === activeCategory)!;

    const filtered = COMMAND_CATALOG.filter((item) => {
      if (query) {
        return (
          item.label.toLowerCase().includes(query) ||
          item.shortLabel.toLowerCase().includes(query) ||
          item.subLabel.toLowerCase().includes(query) ||
          (item.hotkey && item.hotkey.toLowerCase().includes(query))
        );
      }
      return item.category === activeCategory;
    });

    groupTitleEl.textContent = query ? "搜索结果" : currentCat.groupTitle;
    groupCountEl.textContent = `${filtered.length} 项`;

    if (filtered.length === 0) {
      cmdListEl.innerHTML = `<div class="w3d-cmd-empty">未找到匹配「${escHtml(searchQuery)}」的命令</div>`;
      return;
    }

    const selectedCmdId = selectedButton
      ? bindings[activeMode][selectedButton]
      : null;

    cmdListEl.innerHTML = filtered
      .map((item) => {
        const boundBtns = getBoundButtonsForCommand(item.id);
        const isCurrentSelected = selectedCmdId === item.id;
        const badgesHtml = boundBtns
          .map(
            (bId) =>
              `<span class="w3d-cmd-keytag" title="当前已绑定至 ${escHtml(HARDWARE_NODES[bId].name)}">${escHtml(HARDWARE_NODES[bId].shortTag)}</span>`,
          )
          .join("");

        return `
          <div class="w3d-cmd-row ${isCurrentSelected ? "is-assigned" : ""}" draggable="true" data-cmd-id="${escHtml(item.id)}" title="点击分配给当前选中按键，或拖拽到 3D 魔棒发光圆点">
            <span class="w3d-cmd-primary">${escHtml(item.shortLabel)}</span>
            <span class="w3d-cmd-sub">${escHtml(item.subLabel)}</span>
            <span class="w3d-cmd-badges">${badgesHtml}</span>
          </div>
        `;
      })
      .join("");

    cmdListEl.querySelectorAll<HTMLDivElement>(".w3d-cmd-row").forEach((row) => {
      const cmdId = row.dataset.cmdId!;
      row.addEventListener("dragstart", (ev) => {
        draggingCmdId = cmdId;
        row.classList.add("dragging");
        if (ev.dataTransfer) {
          ev.dataTransfer.setData("text/plain", cmdId);
          ev.dataTransfer.effectAllowed = "copy";
        }
      });
      row.addEventListener("dragend", () => {
        row.classList.remove("dragging");
        draggingCmdId = null;
        for (const pin of pinMap.values()) {
          pin.dot.classList.remove("drop-over");
          pin.label.classList.remove("drop-over");
          pin.line.classList.remove("drop-over");
        }
      });
      row.addEventListener("click", () => {
        const target = selectedButton ?? "vol_up";
        assignCommand(target, cmdId);
      });
    });
  }

  function renderViewPills(): void {
    viewPillsEl.innerHTML = VIEW_PRESETS.map(
      (vp) => `
        <button type="button" class="w3d-view-pill ${vp.id === "orbit_360" ? "pill-360" : ""} ${vp.id === activeView ? "active" : ""}" data-view="${vp.id}">
          ${vp.id === "orbit_360" ? "↻ " : ""}${escHtml(vp.label)}
        </button>
      `,
    ).join("");

    viewPillsEl.querySelectorAll<HTMLButtonElement>(".w3d-view-pill").forEach((btn) => {
      btn.addEventListener("click", () => {
        setView(btn.dataset.view as WandViewId);
      });
    });
  }

  function renderModeSwitch(): void {
    const isMouse = activeMode === "mouse_mode";
    stageEl.classList.toggle("mode-mouse", isMouse);
    modeToggleBtn.classList.toggle("is-mouse", isMouse);
    modeToggleBtn.setAttribute("aria-pressed", String(isMouse));
    lblDefaultEl.className = `w3d-mode-lbl ${!isMouse ? "active-default" : ""}`;
    lblMouseEl.className = `w3d-mode-lbl ${isMouse ? "active-mouse" : ""}`;
    modeChipEl.className = `w3d-stage-chip ${isMouse ? "mouse-on" : ""}`;
    modeChipEl.textContent = isMouse
      ? "✦ 笔鼠模式 · OV7251 120fps 补光已点亮"
      : "默认模式 · 魔棒语音与触控审批";
    syncStudioImages();
  }

  // -------------------- Mutations & Actions --------------------
  function selectButton(id: WandButtonId | null, focusCategory = false): void {
    selectedButton = id;
    if (id && focusCategory && !searchQuery.trim()) {
      const boundCmd = COMMAND_BY_ID[bindings[activeMode][id]];
      if (boundCmd && boundCmd.category !== activeCategory) {
        activeCategory = boundCmd.category;
        renderCategoryTabs();
      }
    }
    renderTargetBar();
    renderCommandList();
    syncPinHighlightClasses();
    opts.onButtonSelect?.(id);
  }

  function assignCommand(buttonId: WandButtonId, cmdId: string): void {
    if (!COMMAND_BY_ID[cmdId]) return;
    bindings[activeMode][buttonId] = cmdId;
    selectedButton = buttonId;
    syncPinLabelsText();
    renderTargetBar();
    renderCommandList();
    syncPinHighlightClasses();
    const hwName = HARDWARE_NODES[buttonId].name;
    const cmdName = getCommandLabel(cmdId);
    const modeName = activeMode === "mouse_mode" ? "笔鼠模式" : "默认模式";
    showToast(`已分配 [${modeName}] ${hwName} → ${cmdName}`);
    opts.onBindingsChange?.(cloneBindings(bindings));
  }

  function setMode(mode: WandMode): void {
    if (activeMode === mode) return;
    activeMode = mode;
    telemetry.mouseActive = mode === "mouse_mode";
    if (!searchQuery.trim()) {
      activeCategory = mode === "mouse_mode" ? "pen_mouse" : "voice_ai";
      renderCategoryTabs();
    }
    renderModeSwitch();
    syncPinLabelsText();
    renderTargetBar();
    renderCommandList();
    showToast(
      mode === "mouse_mode"
        ? "已切换：笔鼠模式 (笔头压下) · 补光灯与 120fps 光流激活"
        : "已切换：默认模式 (魔棒语音) · SenseVoice 听写就绪",
    );
    opts.onModeChange?.(mode);
  }

  function setView(viewId: WandViewId): void {
    const preset = VIEW_PRESETS.find((v) => v.id === viewId) ?? VIEW_PRESETS[0];
    activeView = preset.id;
    userHasOrbited = preset.id === "orbit_360";
    camTarget.theta = preset.theta;
    camTarget.phi = preset.phi;
    camTarget.distance = preset.distance;
    camTarget.targetY = preset.targetY;
    renderViewPills();
    syncStudioImages();
    updateCallouts();
  }

  function resetBindings(): void {
    bindings = cloneBindings(DEFAULT_KEY_BINDINGS);
    syncPinLabelsText();
    renderTargetBar();
    renderCommandList();
    showToast("已恢复出厂默认双模式按键映射");
    opts.onBindingsChange?.(cloneBindings(bindings));
  }

  // -------------------- Event Wiring --------------------
  resetBtn.addEventListener("click", resetBindings);

  searchInput.addEventListener("input", () => {
    searchQuery = searchInput.value;
    searchClear.style.display = searchQuery ? "inline-block" : "none";
    renderCommandList();
  });

  searchClear.addEventListener("click", () => {
    searchQuery = "";
    searchInput.value = "";
    searchClear.style.display = "none";
    renderCommandList();
  });

  modeToggleBtn.addEventListener("click", () => {
    setMode(activeMode === "default_mode" ? "mouse_mode" : "default_mode");
  });
  lblDefaultEl.addEventListener("click", () => setMode("default_mode"));
  lblMouseEl.addEventListener("click", () => setMode("mouse_mode"));

  // -------------------- Lazy Three.js + Blender GLB Loader (for 自由 360°) --------------------
  const initialPreset =
    VIEW_PRESETS.find((v) => v.id === activeView) ?? VIEW_PRESETS[0];
  const camCurrent = {
    theta: initialPreset.theta,
    phi: initialPreset.phi,
    distance: initialPreset.distance,
    targetY: initialPreset.targetY,
  };
  const camTarget = { ...camCurrent };

  let engineInitialized = false;
  let renderer: THREE.WebGLRenderer | null = null;
  let scene: THREE.Scene | null = null;
  let camera: THREE.PerspectiveCamera | null = null;
  let envTexture: THREE.Texture | null = null;
  const glbCanvasTextures: THREE.Texture[] = [];
  let glbRig: GlbRigHandle | null = null;
  let proceduralFallbackRig: WandModelRig | null = null;
  let fallback2D: CanvasFallbackController | null = null;
  let useWebGL = false;

  function loadBlenderGlbIntoScene(targetScene: THREE.Scene): void {
    if (!BLENDER_GLB_BASE64) {
      proceduralFallbackRig = buildTeemoWandModel(sprites);
      targetScene.add(proceduralFallbackRig.root);
      return;
    }

    const loader = new GLTFLoader();
    const arrayBuf = base64ToArrayBuffer(BLENDER_GLB_BASE64);
    loader.parse(
      arrayBuf,
      "",
      (gltf) => {
        if (destroyed) return;
        const modelRoot = new THREE.Group();
        const sceneObj = gltf.scene;
        // Scale Blender 10mm-unit model (~14.5 units tall) cleanly to ~5.95 Three.js units
        const scale = 0.41;
        sceneObj.scale.setScalar(scale);
        modelRoot.add(sceneObj);

        const anchors = {} as Record<WandButtonId, THREE.Object3D>;
        const interactiveMeshes: THREE.Object3D[] = [];
        const ledMaterials: THREE.MeshStandardMaterial[] = [];
        const lensMaterials: THREE.MeshStandardMaterial[] = [];
        const buttonMats: Partial<Record<WandButtonId, THREE.MeshStandardMaterial[]>> = {};

        const registerBtn = (mesh: THREE.Mesh, btnId: WandButtonId) => {
          mesh.userData.buttonId = btnId;
          interactiveMeshes.push(mesh);
          const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
          if (!buttonMats[btnId]) buttonMats[btnId] = [];
          for (const m of mats) {
            if (m instanceof THREE.MeshStandardMaterial) {
              buttonMats[btnId]!.push(m);
            }
          }
        };

        const maxAniso = Math.min(8, renderer?.capabilities.getMaxAnisotropy() ?? 4);
        const speakerTexSet = createGlbSpeakerGrilleTextures(maxAniso);
        const backDecalTex = createGlbBackDecalTexture(maxAniso);
        glbCanvasTextures.push(
          speakerTexSet.map,
          speakerTexSet.bumpMap,
          speakerTexSet.roughnessMap,
          backDecalTex,
        );

        // Shared deep sandblasted titanium-gunmetal anodized aluminum (#58606B, metalness 0.78, roughness ~0.32)
        // so Tail_D_Cap & Tail_SpeakerGrille fuse seamlessly with zero bluish plastic or silver collar seam (#205/#209)
        const unifiedSilverCapMat = new THREE.MeshStandardMaterial({
          color: new THREE.Color("#58606B"),
          metalness: 0.78,
          roughness: 82 / 255, // exact match to speakerTexSet.roughnessMap rgb(82,82,82) (~0.32)
          envMapIntensity: 1.0,
        });

        sceneObj.traverse((obj) => {
          const n = obj.name || "";
          const parentName = obj.parent?.name || "";
          // Bind exported Blender Empties (`Anchor_vol_up`, etc.)
          if (n.startsWith("Anchor_")) {
            const key = n.slice("Anchor_".length) as WandButtonId;
            if (HARDWARE_NODES[key]) {
              anchors[key] = obj;
            }
          }

          if (obj instanceof THREE.Mesh) {
            const isTailDCap =
              n.includes("Tail_D_Cap") ||
              parentName.includes("Tail_D_Cap") ||
              n.includes("Tail_Frame") ||
              parentName.includes("Tail_Frame");

            if (n.includes("Front_ScreenOLED")) {
              // Mount live 1:1 Main.qml dynamic CanvasTexture onto Blender's OLED mesh!
              screenCtrl.texture.flipY = false;
              const liveMat = new THREE.MeshPhysicalMaterial({
                map: screenCtrl.texture,
                emissive: new THREE.Color(0xffffff),
                emissiveMap: screenCtrl.texture,
                emissiveIntensity: 0.85,
                roughness: 0.05,
                metalness: 0.02,
                clearcoat: 1.0,
                clearcoatRoughness: 0.03,
              });
              obj.material = liveMat;
              registerBtn(obj, "screen_touch");
            } else if (isTailDCap) {
              // Unify outer D-cap shell (`Mat_SilverCap`) with speaker grille aluminum while preserving dark USB-C cavity/sleeve
              if (Array.isArray(obj.material)) {
                obj.material = obj.material.map((m) =>
                  m && /usbc/i.test(m.name || "") ? m : unifiedSilverCapMat,
                );
              } else {
                const matName = (obj.material as THREE.Material | undefined)?.name || "";
                if (!/usbc/i.test(matName)) {
                  obj.material = unifiedSilverCapMat;
                }
              }
            } else if (
              n.includes("Tail_SpeakerGrille") ||
              n.includes("SpeakerGrille")
            ) {
              // Mount 100% CSP-safe 1024x512 CanvasTextures unified 1:1 with Tail_D_Cap (#98A1AC, metalness 0.78, roughness ~0.30)
              obj.material = new THREE.MeshStandardMaterial({
                color: new THREE.Color(0xffffff),
                map: speakerTexSet.map,
                bumpMap: speakerTexSet.bumpMap,
                bumpScale: 0.025,
                roughnessMap: speakerTexSet.roughnessMap,
                roughness: 1.0,
                metalness: 0.78,
                envMapIntensity: 1.0,
              });
            } else if (
              n.includes("Back_Decal") ||
              n.includes("Body_Decal") ||
              n.includes("Back_QR")
            ) {
              // Mount 100% CSP-safe 512x1024 transparent RGBA decal CanvasTexture onto pearl-white shell
              obj.material = new THREE.MeshStandardMaterial({
                color: new THREE.Color(0xffffff),
                map: backDecalTex,
                transparent: true,
                depthWrite: false,
                polygonOffset: true,
                polygonOffsetFactor: -1,
                polygonOffsetUnits: -1,
                roughness: 0.32,
                metalness: 0.02,
              });
            } else if (n.includes("Btn_VolUp")) {
              registerBtn(obj, "vol_up");
            } else if (n.includes("Btn_VolDown")) {
              registerBtn(obj, "vol_down");
            } else if (n.includes("Btn_PowerRed")) {
              registerBtn(obj, "power");
            } else if (n.includes("Tip_WhiteProng")) {
              registerBtn(obj, "tip_trigger");
            } else if (n.includes("Tip_SmokedHood")) {
              const mats = Array.isArray(obj.material) ? obj.material : [obj.material];
              for (const m of mats) {
                if (m instanceof THREE.MeshStandardMaterial) {
                  m.transparent = true;
                  m.opacity = 0.72;
                  m.roughness = 0.08;
                  m.depthWrite = false;
                }
              }
              registerBtn(obj, "optical_sensor");
            } else if (n.includes("Tip_SMD_LED")) {
              const m = obj.material as THREE.MeshStandardMaterial;
              if (m instanceof THREE.MeshStandardMaterial) ledMaterials.push(m);
              registerBtn(obj, "optical_sensor");
            } else if (n.includes("Tip_OV7251_Lens")) {
              const m = obj.material as THREE.MeshStandardMaterial;
              if (m instanceof THREE.MeshStandardMaterial) lensMaterials.push(m);
              registerBtn(obj, "optical_sensor");
            }
          }
        });

        // Fill any missing anchors with safe fallback positions
        const fallbackAnchorCoords: Record<WandButtonId, [number, number, number]> = {
          vol_up: [0.68, 1.71, 0.02],
          vol_down: [0.68, 1.12, 0.02],
          power: [0.62, -0.23, 0.02],
          screen_touch: [-0.42, 1.32, 0.34],
          tip_trigger: [-0.25, -2.74, 0.02],
          optical_sensor: [0.02, -2.48, 0.14],
        };
        for (const id of HARDWARE_NODE_ORDER) {
          if (!anchors[id]) {
            const dummy = new THREE.Object3D();
            dummy.position.set(...fallbackAnchorCoords[id]);
            modelRoot.add(dummy);
            anchors[id] = dummy;
          }
        }

        const tipPointLight = new THREE.PointLight(0xe59a59, 0.6, 3.6, 1.6);
        tipPointLight.position.set(0, -2.55, 0.12);
        modelRoot.add(tipPointLight);

        targetScene.add(modelRoot);
        glbRig = {
          root: modelRoot,
          anchors,
          interactiveMeshes,
          ledMaterials,
          lensMaterials,
          tipPointLight,
          buttonMats,
        };
      },
      () => {
        if (destroyed) return;
        proceduralFallbackRig = buildTeemoWandModel(sprites);
        targetScene.add(proceduralFallbackRig.root);
      },
    );
  }

  function ensure3DEngine(): void {
    if (engineInitialized) return;
    engineInitialized = true;

    try {
      renderer = new THREE.WebGLRenderer({
        canvas: canvasEl,
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
        preserveDrawingBuffer: true,
      });
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
      renderer.toneMapping = THREE.ACESFilmicToneMapping;
      renderer.toneMappingExposure = 1.18;
      renderer.outputColorSpace = THREE.SRGBColorSpace;

      scene = new THREE.Scene();
      envTexture = createStudioEnvironment(renderer);
      scene.environment = envTexture;

      camera = new THREE.PerspectiveCamera(32, Math.max(1, stageW) / Math.max(1, stageH), 0.1, 60);
      renderer.setSize(stageW, stageH, false);

      // Flagship studio 3-point + rim lighting matching our Cycles rig
      const hemi = new THREE.HemisphereLight(0xe6f0ff, 0x151924, 0.72);
      scene.add(hemi);

      const keyLight = new THREE.DirectionalLight(0xfffaf2, 2.25);
      keyLight.position.set(-4.6, 6.2, 7.6);
      scene.add(keyLight);

      const rimLight = new THREE.DirectionalLight(0x88ccff, 1.55);
      rimLight.position.set(6.4, 3.2, -5.2);
      scene.add(rimLight);

      const leftRim = new THREE.DirectionalLight(0xdbe8ff, 1.05);
      leftRim.position.set(-6.0, 1.2, -4.5);
      scene.add(leftRim);

      const fillLight = new THREE.DirectionalLight(0xf3dbc4, 0.55);
      fillLight.position.set(3.2, -5.2, 4.6);
      scene.add(fillLight);

      loadBlenderGlbIntoScene(scene);
      useWebGL = true;
    } catch {
      useWebGL = false;
      fallback2D = createCanvasFallback(canvasEl);
    }
  }

  // -------------------- Pointer Orbit, Wheel Zoom & 3D Raycast --------------------
  let isPointerDown = false;
  let pointerMovedDist = 0;
  let lastPtrX = 0;
  let lastPtrY = 0;
  const raycaster = new THREE.Raycaster();
  const pointerNdc = new THREE.Vector2();

  function pickButtonUnderPointer(clientX: number, clientY: number): WandButtonId | null {
    if (activeView !== "orbit_360" || !useWebGL || !camera) return null;
    const meshes = glbRig?.interactiveMeshes ?? proceduralFallbackRig?.interactiveMeshes;
    if (!meshes || meshes.length === 0) return null;
    const rect = canvasEl.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    pointerNdc.x = ((clientX - rect.left) / rect.width) * 2 - 1;
    pointerNdc.y = -((clientY - rect.top) / rect.height) * 2 + 1;
    raycaster.setFromCamera(pointerNdc, camera);
    const hits = raycaster.intersectObjects(meshes, false);
    for (const h of hits) {
      const btnId = h.object.userData?.buttonId as WandButtonId | undefined;
      if (btnId && HARDWARE_NODES[btnId]) return btnId;
    }
    return null;
  }

  const onPointerDown = (ev: PointerEvent) => {
    if (ev.button !== 0) return;
    isPointerDown = true;
    pointerMovedDist = 0;
    lastPtrX = ev.clientX;
    lastPtrY = ev.clientY;
    canvasWrap.classList.add("orbiting");
    canvasEl.setPointerCapture?.(ev.pointerId);
  };

  const onPointerMove = (ev: PointerEvent) => {
    if (isPointerDown) {
      const dx = ev.clientX - lastPtrX;
      const dy = ev.clientY - lastPtrY;
      lastPtrX = ev.clientX;
      lastPtrY = ev.clientY;
      pointerMovedDist += Math.hypot(dx, dy);

      // Dragging on any Cycles studio view seamlessly transitions into interactive 自由 360°!
      if (activeView !== "orbit_360" && pointerMovedDist > 10) {
        const curPreset = VIEW_PRESETS.find((v) => v.id === activeView) ?? VIEW_PRESETS[0];
        camCurrent.theta = curPreset.theta;
        camCurrent.phi = curPreset.phi;
        camCurrent.distance = Math.max(10.8, curPreset.distance);
        camCurrent.targetY = 0;
        camTarget.theta = camCurrent.theta;
        camTarget.phi = camCurrent.phi;
        camTarget.distance = camCurrent.distance;
        camTarget.targetY = 0;
        activeView = "orbit_360";
        userHasOrbited = true;
        renderViewPills();
        syncStudioImages();
      }

      if (activeView === "orbit_360") {
        userHasOrbited = true;
        camTarget.theta -= dx * 0.0085;
        camTarget.phi = clamp(camTarget.phi - dy * 0.0072, 0.3, Math.PI - 0.3);
      }
      return;
    }

    const picked = pickButtonUnderPointer(ev.clientX, ev.clientY);
    if (picked !== hoveredButton) {
      hoveredButton = picked;
      canvasEl.style.cursor = picked ? "pointer" : "";
      syncPinHighlightClasses();
    }
  };

  const onPointerUp = (ev: PointerEvent) => {
    if (!isPointerDown) return;
    isPointerDown = false;
    canvasWrap.classList.remove("orbiting");
    if (pointerMovedDist < 5 && activeView === "orbit_360") {
      const picked = pickButtonUnderPointer(ev.clientX, ev.clientY);
      if (picked) {
        selectButton(picked, true);
      }
    }
  };

  const onWheel = (ev: WheelEvent) => {
    if (activeView !== "orbit_360") return;
    ev.preventDefault();
    userHasOrbited = true;
    camTarget.distance = clamp(camTarget.distance + ev.deltaY * 0.006, 4.8, 19.0);
  };

  const onDblClick = () => {
    if (activeView === "orbit_360") {
      setView("orbit_360");
    }
  };

  canvasEl.addEventListener("pointerdown", onPointerDown);
  window.addEventListener("pointermove", onPointerMove);
  window.addEventListener("pointerup", onPointerUp);
  canvasEl.addEventListener("wheel", onWheel, { passive: false });
  canvasEl.addEventListener("dblclick", onDblClick);

  // -------------------- Resize Management --------------------
  let stageW = 640;
  let stageH = 540;
  let studioFrameSize = 500;
  let studioFrameLeft = 70;
  let studioFrameTop = 20;

  function resize(): void {
    const rect = canvasWrap.getBoundingClientRect();
    stageW = Math.max(260, Math.round(rect.width));
    stageH = Math.max(260, Math.round(rect.height));
    svgOverlay.setAttribute("viewBox", `0 0 ${stageW} ${stageH}`);

    // Square 1:1 studio frame scaled generously inside the stage (matches Blender 1024x1024 aspect!)
    studioFrameSize = Math.round(Math.min(stageW * 0.92, stageH * 0.96));
    studioFrameLeft = Math.round((stageW - studioFrameSize) / 2);
    studioFrameTop = Math.round((stageH - studioFrameSize) / 2);
    studioFrame.style.width = `${studioFrameSize}px`;
    studioFrame.style.height = `${studioFrameSize}px`;

    if (useWebGL && renderer && camera) {
      renderer.setSize(stageW, stageH, false);
      camera.aspect = stageW / stageH;
      camera.updateProjectionMatrix();
    }
    updateCallouts();
  }

  const resizeObserver =
    typeof ResizeObserver !== "undefined"
      ? new ResizeObserver(() => resize())
      : null;
  resizeObserver?.observe(canvasWrap);
  window.addEventListener("resize", resize);

  // -------------------- Exact Studio & 3D->2D G HUB Leader-Line Projection --------------------
  const tmpWorld = new THREE.Vector3();
  const tmpProj = new THREE.Vector3();

  interface ProjectedPin {
    id: WandButtonId;
    ax: number;
    ay: number;
    side: "left" | "right";
    visible: boolean;
    shelfY: number;
  }

  function updateCallouts(
    fallbackAnchors?: Record<string, { x: number; y: number; visible: boolean }>,
  ): void {
    const preset = VIEW_PRESETS.find((v) => v.id === activeView) ?? VIEW_PRESETS[0];
    const items: ProjectedPin[] = [];
    const isStudio = activeView !== "orbit_360";
    const studioAnchors = BLENDER_ANCHORS[activeView];

    for (const id of HARDWARE_NODE_ORDER) {
      let ax = stageW * 0.5;
      let ay = stageH * 0.5;
      let visible = true;

      if (preset.visibleNodes && !userHasOrbited && !preset.visibleNodes.includes(id)) {
        visible = false;
      }

      if (isStudio && studioAnchors && studioAnchors[id]) {
        ax = studioFrameLeft + studioAnchors[id].x * studioFrameSize;
        ay = studioFrameTop + studioAnchors[id].y * studioFrameSize;
      } else if (!isStudio && useWebGL && camera) {
        const anchorObj =
          glbRig?.anchors[id] ?? proceduralFallbackRig?.anchors[id];
        if (anchorObj) {
          anchorObj.getWorldPosition(tmpWorld);
          tmpProj.copy(tmpWorld).project(camera);
          ax = (tmpProj.x * 0.5 + 0.5) * stageW;
          ay = (-tmpProj.y * 0.5 + 0.5) * stageH;
          if (tmpProj.z > 1.05 || ay < 12 || ay > stageH - 12 || ax < 12 || ax > stageW - 12) {
            visible = false;
          }
        }
      } else if (fallbackAnchors && fallbackAnchors[id]) {
        ax = fallbackAnchors[id].x;
        ay = fallbackAnchors[id].y;
        visible = visible && fallbackAnchors[id].visible;
      }

      const side: "left" | "right" =
        activeView === "orbit_360" && userHasOrbited
          ? ax < stageW * 0.5
            ? "left"
            : "right"
          : preset.calloutSides[id];

      items.push({ id, ax, ay, side, visible, shelfY: ay });
    }

    // Anti-overlap shelf relaxation per side (preserves crisp G HUB parallel spacing)
    const minGap = stageH < 440 ? 46 : 60;
    const minY = 66;
    const maxY = Math.max(minY + 40, stageH - 22);

    for (const side of ["left", "right"] as const) {
      const group = items
        .filter((it) => it.visible && it.side === side)
        .sort((a, b) => a.ay - b.ay);

      for (let i = 0; i < group.length; i++) {
        let y = clamp(group[i].ay, minY, maxY);
        if (i > 0 && y - group[i - 1].shelfY < minGap) {
          y = group[i - 1].shelfY + minGap;
        }
        group[i].shelfY = y;
      }

      if (group.length > 0 && group[group.length - 1].shelfY > maxY) {
        group[group.length - 1].shelfY = maxY;
        for (let i = group.length - 2; i >= 0; i--) {
          if (group[i + 1].shelfY - group[i].shelfY < minGap) {
            group[i].shelfY = Math.max(minY, group[i + 1].shelfY - minGap);
          }
        }
      }
    }

    const leftOuterX = Math.max(18, Math.min(stageW * 0.055, 44));
    const rightOuterX = Math.min(stageW - 18, Math.max(stageW * 0.945, stageW - 44));
    const kneeSpan = Math.min(44, stageW * 0.075);

    for (const it of items) {
      const pin = pinMap.get(it.id)!;
      if (!it.visible) {
        pin.dot.style.opacity = "0";
        pin.dot.style.pointerEvents = "none";
        pin.label.style.opacity = "0";
        pin.label.style.pointerEvents = "none";
        pin.line.setAttribute("opacity", "0");
        continue;
      }

      pin.dot.style.opacity = "1";
      pin.dot.style.pointerEvents = "auto";
      pin.label.style.opacity = "1";
      pin.label.style.pointerEvents = "auto";
      pin.line.setAttribute("opacity", "1");

      pin.dot.style.left = `${it.ax.toFixed(1)}px`;
      pin.dot.style.top = `${it.ay.toFixed(1)}px`;

      const dy = it.shelfY - it.ay;
      const diagDx = Math.min(kneeSpan, Math.max(18, Math.abs(dy) * 0.65 + 16));

      if (it.side === "left") {
        const kneeX = Math.max(leftOuterX + 95, it.ax - diagDx);
        const endX = leftOuterX;
        pin.line.setAttribute(
          "points",
          `${it.ax.toFixed(1)},${it.ay.toFixed(1)} ${kneeX.toFixed(1)},${it.shelfY.toFixed(1)} ${endX.toFixed(1)},${it.shelfY.toFixed(1)}`,
        );
        pin.label.classList.remove("side-right");
        pin.label.classList.add("side-left");
        pin.label.style.left = `${endX.toFixed(1)}px`;
        pin.label.style.top = `${(it.shelfY - 5).toFixed(1)}px`;
      } else {
        const kneeX = Math.min(rightOuterX - 95, it.ax + diagDx);
        const endX = rightOuterX;
        pin.line.setAttribute(
          "points",
          `${it.ax.toFixed(1)},${it.ay.toFixed(1)} ${kneeX.toFixed(1)},${it.shelfY.toFixed(1)} ${endX.toFixed(1)},${it.shelfY.toFixed(1)}`,
        );
        pin.label.classList.remove("side-left");
        pin.label.classList.add("side-right");
        pin.label.style.left = `${endX.toFixed(1)}px`;
        pin.label.style.top = `${(it.shelfY - 5).toFixed(1)}px`;
      }
    }
  }

  // -------------------- Main Animation Loop --------------------
  let rafId = 0;
  const startTime = performance.now();
  let lastFrame = startTime;
  let lastScreenTick = -1;
  const iceBlue = new THREE.Color(0x00b8fc);
  const warmCopper = new THREE.Color(0xe59a59);
  const blackColor = new THREE.Color(0x000000);

  function tick(now: number): void {
    if (destroyed) return;
    rafId = requestAnimationFrame(tick);

    const dt = Math.min(0.05, Math.max(0.001, (now - lastFrame) / 1000));
    lastFrame = now;
    const timeSec = (now - startTime) / 1000;

    // Update live 1:1 Main.qml (170x320) screen canvas (~16 FPS) for View 1 & 360° GLB
    if ((activeView === "front" || activeView === "orbit_360") && timeSec - lastScreenTick >= 0.062) {
      lastScreenTick = timeSec;
      const hoveredLabel = hoveredButton ? HARDWARE_NODES[hoveredButton].name : null;
      screenCtrl.render(timeSec, activeMode, telemetry, hoveredLabel);
    }

    if (activeView !== "orbit_360") return;

    // Silky damped spherical camera interpolation for 自由 360°
    const damp = 1 - Math.exp(-8.5 * dt);
    camCurrent.theta += (camTarget.theta - camCurrent.theta) * damp;
    camCurrent.phi += (camTarget.phi - camCurrent.phi) * damp;
    camCurrent.distance += (camTarget.distance - camCurrent.distance) * damp;
    camCurrent.targetY += (camTarget.targetY - camCurrent.targetY) * damp;

    if (useWebGL && renderer && scene && camera) {
      const sinPhi = Math.sin(camCurrent.phi);
      camera.position.set(
        camCurrent.distance * sinPhi * Math.sin(camCurrent.theta),
        camCurrent.targetY + camCurrent.distance * Math.cos(camCurrent.phi),
        camCurrent.distance * sinPhi * Math.cos(camCurrent.theta),
      );
      camera.lookAt(0, camCurrent.targetY, 0);

      if (glbRig) {
        const isMouse = activeMode === "mouse_mode" || Boolean(telemetry.mouseActive);
        const pulse = 0.5 + 0.5 * Math.sin(timeSec * 4.0);
        glbRig.root.position.y = Math.sin(timeSec * 1.35) * 0.04;

        // Reactive tip SMD LED & optical lens glow in 360° Blender GLB!
        const ledColor = isMouse ? iceBlue : warmCopper;
        for (const m of glbRig.ledMaterials) {
          m.emissive.lerp(ledColor, 0.16);
          m.emissiveIntensity = isMouse ? 2.6 + 0.4 * pulse : 0.75;
        }
        for (const m of glbRig.lensMaterials) {
          m.emissive.lerp(iceBlue, 0.14);
          m.emissiveIntensity = isMouse ? 1.5 : 0.35;
        }
        glbRig.tipPointLight.color.lerp(ledColor, 0.16);
        glbRig.tipPointLight.intensity = isMouse ? 2.6 : 0.45;

        // Subtle emissive highlight on hovered/selected 3D physical buttons
        for (const btnId of HARDWARE_NODE_ORDER) {
          const mats = glbRig.buttonMats[btnId];
          if (!mats) continue;
          const active = selectedButton === btnId || hoveredButton === btnId;
          for (const m of mats) {
            if (btnId === "screen_touch" || btnId === "optical_sensor") continue;
            m.emissive.lerp(active ? iceBlue : blackColor, 0.2);
            m.emissiveIntensity = active ? 0.45 + 0.12 * pulse : 0;
          }
        }
      } else if (proceduralFallbackRig) {
        const hoveredLabel = hoveredButton ? HARDWARE_NODES[hoveredButton].name : null;
        proceduralFallbackRig.update({
          timeSec,
          wandMode: activeMode,
          telemetry,
          selectedButton,
          hoveredButton,
          hoveredLabel,
        });
      }

      renderer.render(scene, camera);
      updateCallouts();
    } else if (fallback2D) {
      const anchors = fallback2D.render({
        width: stageW,
        height: stageH,
        view: "front",
        yawOffset: camCurrent.theta,
        timeSec,
        wandMode: activeMode,
        telemetry,
        selectedButton,
        hoveredButton,
      });
      updateCallouts(anchors);
    }
  }

  // -------------------- Initial Render & Start --------------------
  renderCategoryTabs();
  renderViewPills();
  renderModeSwitch();
  syncPinLabelsText();
  renderTargetBar();
  renderCommandList();
  syncPinHighlightClasses();
  screenCtrl.render(0, activeMode, telemetry, null);
  resize();
  if (activeView === "orbit_360") {
    ensure3DEngine();
  }
  rafId = requestAnimationFrame(tick);

  // -------------------- Public Instance API --------------------
  return {
    updateTelemetry(next: WandTelemetry): void {
      telemetry = { ...telemetry, ...next };
      if (typeof next.mouseActive === "boolean") {
        const desiredMode: WandMode = next.mouseActive ? "mouse_mode" : "default_mode";
        if (desiredMode !== activeMode) {
          activeMode = desiredMode;
          renderModeSwitch();
          syncPinLabelsText();
          renderTargetBar();
          renderCommandList();
        }
      }
      screenCtrl.render((performance.now() - startTime) / 1000, activeMode, telemetry, null);
    },

    setBindings(next): void {
      bindings = cloneBindings(next);
      syncPinLabelsText();
      renderTargetBar();
      renderCommandList();
    },

    getBindings(): KeyBindingsConfig {
      return cloneBindings(bindings);
    },

    setMode,
    setView,

    focusButton(buttonId: WandButtonId | null): void {
      selectButton(buttonId, true);
    },

    resetBindings,
    resize,

    destroy(): void {
      destroyed = true;
      cancelAnimationFrame(rafId);
      if (toastTimer !== null) window.clearTimeout(toastTimer);
      resizeObserver?.disconnect();
      window.removeEventListener("resize", resize);
      window.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      canvasEl.removeEventListener("pointerdown", onPointerDown);
      canvasEl.removeEventListener("wheel", onWheel);
      canvasEl.removeEventListener("dblclick", onDblClick);
      screenCtrl.dispose();
      for (const t of glbCanvasTextures) {
        t.dispose();
      }
      glbCanvasTextures.length = 0;
      proceduralFallbackRig?.dispose();
      envTexture?.dispose();
      renderer?.dispose();
      fallback2D?.dispose();
      container.innerHTML = "";
    },
  };
}
