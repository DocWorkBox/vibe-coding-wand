/**
 * Single-Source-of-Truth 170x320 Portrait HUD Renderer (1:1 Mirror of `pen-ui/Main.qml`)
 * + Procedural PBR Textures for Three.js fallback / 360° GLB live OLED display.
 *
 * Strictly aligned with `#53` `pen-ui/Main.qml`:
 * - Canvas base: `#06070A` + center halo `128x128 @ y=54`
 * - Top bar (`y=4, h=20`): connection dot + label, `[词典]` capsule + battery % + `17x9` icon
 * - Mode capsule (`y=28, w=152, h=24, r=12`): copper default / cyan mouse & chat / copper approval
 * - Center Pet Agy stage (`y=58, h=118`)
 * - 15 symmetric silver/copper (or silver/cyan) waveform bars (`y=178, h=30`)
 * - Headline (`y=212, h=30`)
 * - Bottom quota card (`y=246, w=156, h=66, r=10, #13161C`) OR Approval Card (`y=164, w=158, h=150`)
 */

import * as THREE from "three";
import type { WandMode, WandTelemetry } from "./types.ts";

export interface ScreenCanvasController {
  canvas: HTMLCanvasElement;
  texture: THREE.CanvasTexture;
  render: (
    timeSec: number,
    wandMode: WandMode,
    telemetry: WandTelemetry,
    hoveredPart: string | null,
  ) => void;
  setSprites: (sprites?: Record<string, string>) => void;
  dispose: () => void;
}

function drawRoundedRect(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
): void {
  const rad = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rad, y);
  ctx.arcTo(x + w, y, x + w, y + h, rad);
  ctx.arcTo(x + w, y + h, x, y + h, rad);
  ctx.arcTo(x, y + h, x, y, rad);
  ctx.arcTo(x, y, x + w, y, rad);
  ctx.closePath();
}

function drawFourPointStar(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  r: number,
  fill: string,
): void {
  const ri = r * 0.34;
  ctx.fillStyle = fill;
  ctx.beginPath();
  ctx.moveTo(cx, cy - r);
  ctx.lineTo(cx + ri, cy - ri);
  ctx.lineTo(cx + r, cy);
  ctx.lineTo(cx + ri, cy + ri);
  ctx.lineTo(cx, cy + r);
  ctx.lineTo(cx - ri, cy + ri);
  ctx.lineTo(cx - r, cy);
  ctx.lineTo(cx - ri, cy - ri);
  ctx.closePath();
  ctx.fill();
}

function drawVectorPetAgy(
  ctx: CanvasRenderingContext2D,
  cx: number,
  cy: number,
  radius: number,
  timeSec: number,
  isMouse: boolean,
): void {
  const bob = Math.sin(timeSec * 2.8) * 3;
  const y = cy + bob;
  const accent = isMouse ? "#00B8FC" : "#E08B4F";

  ctx.save();
  ctx.strokeStyle = accent;
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  ctx.ellipse(cx, y - radius * 1.1, radius * 0.54, radius * 0.14, 0, 0, Math.PI * 2);
  ctx.stroke();

  ctx.fillStyle = "#1c2332";
  ctx.strokeStyle = "rgba(230,236,245,0.45)";
  ctx.lineWidth = 2;
  drawRoundedRect(ctx, cx - radius * 0.8, y - radius * 0.72, radius * 1.6, radius * 1.44, radius * 0.54);
  ctx.fill();
  ctx.stroke();

  ctx.fillStyle = "#06070A";
  drawRoundedRect(ctx, cx - radius * 0.6, y - radius * 0.4, radius * 1.2, radius * 0.76, radius * 0.3);
  ctx.fill();

  const blink = (timeSec % 4.2) > 4.05;
  ctx.fillStyle = isMouse ? "#7AD8FF" : "#F4B881";
  for (const dir of [-1, 1]) {
    const ex = cx + dir * radius * 0.26;
    const ey = y - radius * 0.04;
    if (blink) {
      ctx.fillRect(ex - 7, ey - 1.5, 14, 3);
    } else {
      drawRoundedRect(ctx, ex - 6, ey - 9, 12, 18, 5);
      ctx.fill();
    }
  }
  ctx.restore();
}

export function createScreenCanvasController(
  initialSprites?: Record<string, string>,
): ScreenCanvasController {
  // Exact 2x scale of real pen-ui/Main.qml 170x320 portrait layout -> 340x640
  const S = 2;
  const W = 170 * S;
  const H = 320 * S;
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d")!;

  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 8;
  texture.needsUpdate = true;

  const loadedImages: Record<string, HTMLImageElement> = {};

  function setSprites(sprites?: Record<string, string>): void {
    if (!sprites) return;
    for (const [k, dataUrl] of Object.entries(sprites)) {
      if (!dataUrl || loadedImages[k]) continue;
      const img = new Image();
      img.src = dataUrl;
      loadedImages[k] = img;
    }
  }

  setSprites(initialSprites);

  function render(
    timeSec: number,
    wandMode: WandMode,
    telemetry: WandTelemetry,
    _hoveredPart: string | null,
  ): void {
    const isMouse = wandMode === "mouse_mode" || Boolean(telemetry.mouseActive);
    const isApproval = telemetry.mode === "approval";
    const isChat = telemetry.mode === "talk" || telemetry.mode === "agent_chat";
    const connected = telemetry.connected ?? true;
    const battery = Math.max(0, Math.min(100, Math.round(telemetry.battery ?? 96)));
    const quota = Math.max(0, Math.min(100, Math.round(telemetry.quotaPct ?? 84)));
    const connText = connected ? (telemetry.connectionType || "Wi-Fi") : "离线";

    ctx.save();
    ctx.scale(S, S);

    // 0. Pure Obsidian Base (#06070A) matching Main.qml colBg
    ctx.fillStyle = "#06070A";
    ctx.fillRect(0, 0, 170, 320);

    // Ambient Center Halo (128x128 @ y=54, opacity=0.72)
    const haloColor = isMouse
      ? "rgba(10, 27, 41, 0.88)"
      : isApproval
        ? "rgba(31, 20, 12, 0.88)"
        : isChat
          ? "rgba(11, 22, 36, 0.88)"
          : "rgba(22, 18, 22, 0.85)";
    const haloGrad = ctx.createRadialGradient(85, 118, 6, 85, 118, 64);
    haloGrad.addColorStop(0, haloColor);
    haloGrad.addColorStop(1, "rgba(6, 7, 10, 0)");
    ctx.fillStyle = haloGrad;
    ctx.beginPath();
    ctx.arc(85, 118, 64, 0, Math.PI * 2);
    ctx.fill();

    // Outer 2px border highlight in Mouse / Approval mode (Main.qml L236-242)
    if (isMouse || isApproval) {
      ctx.strokeStyle = isApproval ? "#E08B4F" : "#00B8FC";
      ctx.lineWidth = 2;
      ctx.strokeRect(1, 1, 168, 318);
    }

    // 1. TOP BAR (y=4, h=20) — Connection Dot + [词典] + Battery
    const topCy = 14;
    ctx.fillStyle = connected ? "#2ECC8F" : "#EB5757";
    ctx.beginPath();
    ctx.arc(11, topCy, 3, 0, Math.PI * 2);
    ctx.fill();

    ctx.fillStyle = "#E6ECF5";
    ctx.font = '700 9px "Microsoft YaHei", "Segoe UI", sans-serif';
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(connText, 18, topCy + 0.5);

    // Right: Battery 17x9 icon
    const batX = 170 - 7 - 17;
    ctx.strokeStyle = "#9AA8BE";
    ctx.lineWidth = 1;
    drawRoundedRect(ctx, batX, topCy - 4.5, 15, 9, 2);
    ctx.stroke();
    ctx.fillStyle = battery <= 15 ? "#EB5757" : "#4ED6A5";
    drawRoundedRect(ctx, batX + 2, topCy - 2.5, Math.max(2, (11 * battery) / 100), 5, 1);
    ctx.fill();
    ctx.fillStyle = "#9AA8BE";
    drawRoundedRect(ctx, batX + 15, topCy - 2, 2, 4, 1);
    ctx.fill();

    // Battery %
    const pctX = batX - 4;
    ctx.fillStyle = battery <= 15 ? "#EB5757" : "#E6ECF5";
    ctx.font = '700 9px "Cascadia Code", Consolas, monospace';
    ctx.textAlign = "right";
    ctx.fillText(`${battery}%`, pctX, topCy + 0.5);

    // Center: Current swipeable view title (matches #153/#155 Main.qml 6-view status bar — no [词典] button in topbar!)
    ctx.fillStyle = "#8E9BB0";
    ctx.font = '600 8.2px "Microsoft YaHei", "Segoe UI", sans-serif';
    ctx.textAlign = "center";
    ctx.fillText("全览模式", 85, topCy + 0.5);

    // 2. MODE CAPSULE (centered, y=28, w=152, h=24, r=12)
    const capX = 9;
    const capY = 28;
    const isCyanMode = isMouse || isChat;
    ctx.fillStyle = isApproval ? "#2A1811" : isCyanMode ? "#0D1E2B" : "#1F1610";
    ctx.strokeStyle = isApproval ? "#E08B4F" : isCyanMode ? "#00B8FC" : "#E08B4F";
    ctx.lineWidth = 1;
    drawRoundedRect(ctx, capX, capY, 152, 24, 12);
    ctx.fill();
    ctx.stroke();

    const capTextColor = isApproval ? "#F4B881" : isCyanMode ? "#7AD8FF" : "#F4B881";
    drawFourPointStar(ctx, capX + 20, capY + 12, 5.2, capTextColor);
    ctx.fillStyle = capTextColor;
    ctx.font = '700 10px "Microsoft YaHei", "Segoe UI", sans-serif';
    ctx.textAlign = "center";
    ctx.fillText(
      isApproval
        ? "命令待审批 · 45s"
        : isMouse
          ? "120fps 笔鼠激活"
          : isChat
            ? "Agent 对话 · 小反"
            : "魔棒语音 · 小反 Agy",
      89,
      capY + 12.5,
    );

    // 2.5 ACTIVE CONVERSATION TITLE BAR (y=54, h=16, matches pen-ui/Main.qml #148/#150)
    const rawConvTitle = !isApproval ? String(telemetry.conversationTitle || "").trim() : "";
    const hasConvBar = rawConvTitle.length > 0;
    if (hasConvBar) {
      ctx.fillStyle = "#0E1520";
      ctx.strokeStyle = "rgba(0, 184, 252, 0.34)";
      ctx.lineWidth = 0.9;
      drawRoundedRect(ctx, 10, 55, 150, 16, 8);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = "#00B8FC";
      ctx.beginPath();
      ctx.arc(18, 63, 2.3, 0, Math.PI * 2);
      ctx.fill();

      const fullLabel = `当前: ${rawConvTitle}`;
      const clippedConv = fullLabel.length > 16 ? fullLabel.slice(0, 15) + "…" : fullLabel;
      ctx.fillStyle = "#BFEFFF";
      ctx.font = '600 8.2px "Microsoft YaHei", "Segoe UI", sans-serif';
      ctx.textAlign = "left";
      ctx.fillText(clippedConv, 24, 63.5);
    }

    // 3. CENTER HERO STAGE — "小反 Agy" PetAvatar (y=58, h=118; approval y=54, h=104)
    const spriteKey = isMouse
      ? "mouse"
      : isApproval
        ? "approval"
        : isChat
          ? "talk"
          : telemetry.mode === "code"
            ? "code"
            : (timeSec % 4.4) > 4.24
              ? "idle_blink"
              : "idle_open";
    const sprite = loadedImages[spriteKey] || loadedImages.idle_open;
    const bob = Math.sin(timeSec * 2.7) * 2.5;
    const petSize = isApproval ? 98 : hasConvBar ? 98 : 110;
    const petY = (isApproval ? 56 : hasConvBar ? 73 : 60) + bob;
    if (sprite && sprite.complete && sprite.naturalWidth > 0) {
      const prevSmooth = ctx.imageSmoothingEnabled;
      ctx.imageSmoothingEnabled = false;
      ctx.drawImage(sprite, (170 - petSize) / 2, petY, petSize, petSize);
      ctx.imageSmoothingEnabled = prevSmooth;
    } else {
      drawVectorPetAgy(ctx, 85, petY + petSize / 2, 34, timeSec, isMouse);
    }

    if (isApproval) {
      // 7. HIGH-RISK APPROVAL CARD (y=164, w=158, h=150, r=10, #151218, border 2px #E08B4F)
      ctx.fillStyle = "#151218";
      ctx.strokeStyle = "#E08B4F";
      ctx.lineWidth = 2;
      drawRoundedRect(ctx, 6, 164, 158, 150, 10);
      ctx.fill();
      ctx.stroke();

      ctx.fillStyle = "#F4B881";
      ctx.font = '700 9px "Microsoft YaHei", sans-serif';
      ctx.textAlign = "left";
      ctx.fillText("高危终端命令确认", 14, 176);

      // Command dark box (144x74 @ y=187, #090B10)
      ctx.fillStyle = "#090B10";
      drawRoundedRect(ctx, 13, 187, 144, 74, 6);
      ctx.fill();
      ctx.fillStyle = "#E6ECF5";
      ctx.font = '600 9px "Cascadia Code", Consolas, monospace';
      ctx.fillText(telemetry.focus || "git push --force", 20, 206);
      ctx.fillStyle = "#7E8A9E";
      ctx.font = '500 8px "Microsoft YaHei", sans-serif';
      ctx.fillText("请点下方按钮确认是否放行", 20, 224);

      // Side-by-side large touch buttons: [✓ 批准] & [✕ 拒绝] (69x39 @ y=268)
      ctx.fillStyle = "#123326";
      ctx.strokeStyle = "#2ECC8F";
      ctx.lineWidth = 1.2;
      drawRoundedRect(ctx, 13, 268, 69, 39, 7);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = "#2ECC8F";
      ctx.font = '700 11px "Microsoft YaHei", sans-serif';
      ctx.textAlign = "center";
      ctx.fillText("✓ 批准", 47.5, 288);

      ctx.fillStyle = "#381519";
      ctx.strokeStyle = "#EB5757";
      drawRoundedRect(ctx, 88, 268, 69, 39, 7);
      ctx.fill();
      ctx.stroke();
      ctx.fillStyle = "#EB5757";
      ctx.fillText("✕ 拒绝", 122.5, 288);
    } else {
      // 4. SYMMETRIC 15-BAR WAVEFORM (centered, y=178, h=30, w=4, spacing=4)
      const barCount = 15;
      const barW = 4;
      const barSp = 4;
      const totalW = barCount * barW + (barCount - 1) * barSp;
      const startX = (170 - totalW) / 2;
      const waveCy = 193;
      const accentBar = isCyanMode ? "#00B8FC" : "#E08B4F";

      for (let i = 0; i < barCount; i++) {
        const norm = Math.abs(i - 7) / 7;
        const env = 1 - norm * 0.68;
        const amp = 3.5 + 10.5 * env * (0.45 + 0.55 * Math.abs(Math.sin(timeSec * 3.4 + i * 0.65)));
        const bx = startX + i * (barW + barSp);
        ctx.fillStyle = i % 2 === 1 ? accentBar : "#E6ECF5";
        drawRoundedRect(ctx, bx, waveCy - amp, barW, amp * 2, 2);
        ctx.fill();
      }

      // 5. LIVE HEADLINE (x=8, y=212, w=154, h=30)
      const headline =
        telemetry.focus ||
        (isMouse ? "120fps 光学笔鼠已激活" : "小反待命中 · 按住音量+写码");
      const clipped = headline.length > 15 ? headline.slice(0, 14) + "…" : headline;
      ctx.fillStyle = "#F0F4FA";
      ctx.font = '700 10px "Microsoft YaHei", "Segoe UI", sans-serif';
      ctx.textAlign = "center";
      ctx.fillText(clipped, 85, 226);

      // 6. BOTTOM QUOTA CARD (centered, y=246, w=156, h=66, r=10, #13161C, border #202633)
      const cx0 = 7;
      const cy0 = 246;
      ctx.fillStyle = "#13161C";
      ctx.strokeStyle = "#202633";
      ctx.lineWidth = 1;
      drawRoundedRect(ctx, cx0, cy0, 156, 66, 10);
      ctx.fill();
      ctx.stroke();

      ctx.textAlign = "left";
      ctx.fillStyle = "#E6ECF5";
      ctx.font = '700 9px "Microsoft YaHei", sans-serif';
      ctx.fillText(telemetry.model || "gemini-4-neon", cx0 + 9, cy0 + 12);

      ctx.textAlign = "right";
      ctx.fillStyle = isCyanMode ? "#7AD8FF" : "#F4B881";
      ctx.font = '700 9px "Microsoft YaHei", sans-serif';
      ctx.fillText(`余量 ${quota}%`, cx0 + 147, cy0 + 12);

      // Progress bar (x=9, y=25, w=138, h=6, r=3)
      ctx.fillStyle = "#262B35";
      drawRoundedRect(ctx, cx0 + 9, cy0 + 25, 138, 6, 3);
      ctx.fill();
      ctx.fillStyle = accentBar;
      drawRoundedRect(ctx, cx0 + 9, cy0 + 25, Math.max(6, (138 * quota) / 100), 6, 3);
      ctx.fill();

      ctx.textAlign = "center";
      ctx.fillStyle = "#7E8A9E";
      ctx.font = '500 7.6px "Microsoft YaHei", sans-serif';
      ctx.fillText("VOL+写码 · VOL-对话 · 压笔尖笔鼠", 85, cy0 + 41);
      ctx.fillStyle = "#5B667A";
      ctx.font = '500 7.2px "Microsoft YaHei", sans-serif';
      ctx.fillText("左右滑切换 6 视图 · 审批弹卡触屏确认", 85, cy0 + 53);

      // 6-dot horizontal view indicator at bottom (y=315, matches #153 Main.qml)
      const dotGap = 7;
      const dotStartX = 85 - (5 * dotGap) / 2;
      for (let d = 0; d < 6; d++) {
        ctx.fillStyle = d === 0 ? accentBar : "#2B3240";
        ctx.beginPath();
        ctx.arc(dotStartX + d * dotGap, 315.5, d === 0 ? 1.9 : 1.4, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    ctx.restore();
    texture.needsUpdate = true;
  }

  return {
    canvas,
    texture,
    render,
    setSprites,
    dispose: () => texture.dispose(),
  };
}

/**
 * Procedural metallic micro-perforated speaker grille textures (used by procedural fallback only).
 */
export function createSpeakerMeshTextures(): {
  map: THREE.CanvasTexture;
  bumpMap: THREE.CanvasTexture;
  dispose: () => void;
} {
  const size = 512;
  const colorCanvas = document.createElement("canvas");
  colorCanvas.width = size;
  colorCanvas.height = size;
  const cCtx = colorCanvas.getContext("2d")!;

  const bumpCanvas = document.createElement("canvas");
  bumpCanvas.width = size;
  bumpCanvas.height = size;
  const bCtx = bumpCanvas.getContext("2d")!;

  cCtx.fillStyle = "#5c626d";
  cCtx.fillRect(0, 0, size, size);
  bCtx.fillStyle = "#dcdcdc";
  bCtx.fillRect(0, 0, size, size);

  const spacingX = 16;
  const spacingY = 14;
  for (let row = 0; row < Math.ceil(size / spacingY) + 1; row++) {
    const offsetX = (row % 2) * (spacingX / 2);
    for (let col = -1; col < Math.ceil(size / spacingX) + 1; col++) {
      const x = col * spacingX + offsetX;
      const y = row * spacingY;
      cCtx.fillStyle = "#14171c";
      cCtx.beginPath();
      cCtx.arc(x, y, 4.3, 0, Math.PI * 2);
      cCtx.fill();
      bCtx.fillStyle = "#101010";
      bCtx.beginPath();
      bCtx.arc(x, y, 4.5, 0, Math.PI * 2);
      bCtx.fill();
    }
  }

  const map = new THREE.CanvasTexture(colorCanvas);
  map.colorSpace = THREE.SRGBColorSpace;
  map.wrapS = THREE.RepeatWrapping;
  map.wrapT = THREE.RepeatWrapping;
  map.repeat.set(2.2, 1.3);

  const bumpMap = new THREE.CanvasTexture(bumpCanvas);
  bumpMap.wrapS = THREE.RepeatWrapping;
  bumpMap.wrapT = THREE.RepeatWrapping;
  bumpMap.repeat.set(2.2, 1.3);

  return {
    map,
    bumpMap,
    dispose: () => {
      map.dispose();
      bumpMap.dispose();
    },
  };
}

export function createBackLabelTexture(): THREE.CanvasTexture {
  const canvas = document.createElement("canvas");
  canvas.width = 256;
  canvas.height = 512;
  const tex = new THREE.CanvasTexture(canvas);
  tex.colorSpace = THREE.SRGBColorSpace;
  return tex;
}
