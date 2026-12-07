/**
 * Lightweight 2.5D Canvas fallback renderer for environments where WebGL is unavailable.
 * Preserves the exact Teemo S10 (TR205) silhouette, multi-view presets, and 2D anchor points
 * so the Logitech G HUB key-binding UI stays 100% functional even without GPU acceleration.
 */

import type { WandButtonId, WandMode, WandTelemetry, WandViewId } from "./types.ts";

export interface FallbackAnchorMap {
  [key: string]: { x: number; y: number; visible: boolean };
}

export interface CanvasFallbackController {
  render: (params: {
    width: number;
    height: number;
    view: WandViewId;
    yawOffset: number;
    timeSec: number;
    wandMode: WandMode;
    telemetry: WandTelemetry;
    selectedButton: WandButtonId | null;
    hoveredButton: WandButtonId | null;
  }) => FallbackAnchorMap;
  dispose: () => void;
}

function roundRect(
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

export function createCanvasFallback(canvas: HTMLCanvasElement): CanvasFallbackController {
  const ctx = canvas.getContext("2d")!;

  function render({
    width,
    height,
    view,
    yawOffset,
    timeSec,
    wandMode,
    telemetry,
    selectedButton,
    hoveredButton,
  }: {
    width: number;
    height: number;
    view: WandViewId;
    yawOffset: number;
    timeSec: number;
    wandMode: WandMode;
    telemetry: WandTelemetry;
    selectedButton: WandButtonId | null;
    hoveredButton: WandButtonId | null;
  }): FallbackAnchorMap {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
    }

    ctx.save();
    ctx.scale(dpr, dpr);
    ctx.clearRect(0, 0, width, height);

    const isMouse = wandMode === "mouse_mode" || Boolean(telemetry.mouseActive);
    const cx = width * 0.5 + Math.sin(yawOffset) * 10;
    const cy = height * 0.47 + Math.sin(timeSec * 1.4) * 3;
    const scale = Math.min(width / 560, height / 520) * (view === "optical_tip" ? 1.38 : 1.0);
    const penH = 370 * scale;
    const topY = cy - penH * 0.5 + (view === "optical_tip" ? -68 * scale : 0);
    const bodyW = (view === "side_keys" ? 56 : 86) * scale;

    // Subtle studio stage radial glow
    const glow = ctx.createRadialGradient(cx, cy, 18, cx, cy, 240 * scale);
    glow.addColorStop(0, isMouse ? "rgba(0,184,252,0.16)" : "rgba(255,255,255,0.06)");
    glow.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = glow;
    ctx.fillRect(0, 0, width, height);

    // Gunmetal tail cap
    const capGrad = ctx.createLinearGradient(cx - bodyW / 2, topY, cx + bodyW / 2, topY);
    capGrad.addColorStop(0, "#353a43");
    capGrad.addColorStop(0.45, "#6b7382");
    capGrad.addColorStop(1, "#2a2e36");
    ctx.fillStyle = capGrad;
    roundRect(ctx, cx - bodyW * 0.45, topY, bodyW * 0.9, 26 * scale, 9 * scale);
    ctx.fill();

    // Pearl-white tapered body silhouette
    const bodyGrad = ctx.createLinearGradient(cx - bodyW / 2, topY, cx + bodyW / 2, topY);
    bodyGrad.addColorStop(0, "#dcdad3");
    bodyGrad.addColorStop(0.32, "#f8f7f3");
    bodyGrad.addColorStop(0.75, "#ecebe5");
    bodyGrad.addColorStop(1, "#c8c6bf");
    ctx.fillStyle = bodyGrad;
    ctx.beginPath();
    ctx.moveTo(cx - bodyW * 0.48, topY + 20 * scale);
    ctx.lineTo(cx + bodyW * 0.48, topY + 20 * scale);
    ctx.quadraticCurveTo(cx + bodyW * 0.51, topY + 185 * scale, cx + bodyW * 0.34, topY + 314 * scale);
    ctx.lineTo(cx - bodyW * 0.34, topY + 314 * scale);
    ctx.quadraticCurveTo(cx - bodyW * 0.51, topY + 185 * scale, cx - bodyW * 0.48, topY + 20 * scale);
    ctx.closePath();
    ctx.fill();

    // Front screen & thumb dimple (visible in front / optical_tip views)
    if (view !== "rear_port" && view !== "side_keys") {
      const scrW = bodyW * 0.68;
      const scrH = 128 * scale;
      const scrX = cx - scrW / 2;
      const scrY = topY + 38 * scale;
      ctx.fillStyle = isMouse ? "#061526" : "#0b0d13";
      ctx.strokeStyle =
        selectedButton === "screen_touch" || hoveredButton === "screen_touch"
          ? "#00b8fc"
          : "rgba(255,255,255,0.12)";
      ctx.lineWidth = 2;
      roundRect(ctx, scrX, scrY, scrW, scrH, 5 * scale);
      ctx.fill();
      ctx.stroke();

      // Mini HUD accent inside screen
      ctx.fillStyle = isMouse ? "#00b8fc" : "#e59a59";
      ctx.beginPath();
      ctx.arc(cx, scrY + scrH * 0.45, 14 * scale, 0, Math.PI * 2);
      ctx.fill();

      // Concave circular thumb dimple
      const dimpleGrad = ctx.createRadialGradient(
        cx - 4 * scale,
        topY + 244 * scale,
        2,
        cx,
        topY + 248 * scale,
        16 * scale,
      );
      dimpleGrad.addColorStop(0, "rgba(180,178,172,0.45)");
      dimpleGrad.addColorStop(1, "rgba(255,255,255,0.12)");
      ctx.fillStyle = dimpleGrad;
      ctx.beginPath();
      ctx.arc(cx, topY + 248 * scale, 15 * scale, 0, Math.PI * 2);
      ctx.fill();
    }

    // Physical Right-Side Buttons (Vol+, Vol-, Crimson Power)
    const btnX = view === "side_keys" ? cx - 6 * scale : cx + bodyW * 0.46;
    const btnW = view === "side_keys" ? 12 * scale : 6 * scale;

    const drawBtn = (
      id: WandButtonId,
      yOffset: number,
      h: number,
      fill: string,
      dash?: string,
    ): { x: number; y: number } => {
      const active = selectedButton === id || hoveredButton === id;
      ctx.fillStyle = active ? "#00b8fc" : fill;
      roundRect(ctx, btnX, topY + yOffset * scale, btnW, h * scale, 3 * scale);
      ctx.fill();
      if (dash && !active) {
        ctx.fillStyle = dash;
        ctx.fillRect(btnX + btnW * 0.25, topY + (yOffset + h * 0.44) * scale, btnW * 0.5, 4 * scale);
      }
      return { x: btnX + btnW * 0.5, y: topY + (yOffset + h * 0.5) * scale };
    };

    const volUpPos = drawBtn("vol_up", 62, 34, "#ffffff", "#3ea6ff");
    const volDownPos = drawBtn("vol_down", 104, 34, "#ffffff", "#ef5350");
    const powerPos = drawBtn("power", 184, 30, "#c81e28");

    // Smoked translucent scan hood + LED glow
    const tipTop = topY + 312 * scale;
    const tipH = 54 * scale;
    const ledGlow = ctx.createRadialGradient(cx, tipTop + tipH, 4, cx, tipTop + tipH, 48 * scale);
    ledGlow.addColorStop(0, isMouse ? "rgba(0,184,252,0.55)" : "rgba(229,154,89,0.28)");
    ledGlow.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = ledGlow;
    ctx.beginPath();
    ctx.arc(cx, tipTop + tipH, 48 * scale, 0, Math.PI * 2);
    ctx.fill();

    ctx.fillStyle = "rgba(32,37,46,0.82)";
    ctx.strokeStyle = "rgba(220,230,245,0.32)";
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.moveTo(cx - bodyW * 0.33, tipTop);
    ctx.lineTo(cx + bodyW * 0.33, tipTop);
    ctx.lineTo(cx + bodyW * 0.27, tipTop + tipH);
    ctx.lineTo(cx - bodyW * 0.27, tipTop + tipH);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();

    // Twin white trigger prongs
    ctx.fillStyle = selectedButton === "tip_trigger" ? "#00b8fc" : "#f5f5f2";
    roundRect(ctx, cx - bodyW * 0.23, tipTop + 10 * scale, 5 * scale, tipH - 6 * scale, 2 * scale);
    ctx.fill();
    roundRect(ctx, cx + bodyW * 0.23 - 5 * scale, tipTop + 10 * scale, 5 * scale, tipH - 6 * scale, 2 * scale);
    ctx.fill();

    // Aiming line
    ctx.strokeStyle = "rgba(255,255,255,0.75)";
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(cx, tipTop + tipH - 16 * scale);
    ctx.lineTo(cx, tipTop + tipH);
    ctx.stroke();

    ctx.restore();

    return {
      vol_up: { x: volUpPos.x, y: volUpPos.y, visible: true },
      vol_down: { x: volDownPos.x, y: volDownPos.y, visible: true },
      power: { x: powerPos.x, y: powerPos.y, visible: true },
      screen_touch: { x: cx, y: topY + 102 * scale, visible: true },
      tip_trigger: { x: cx - bodyW * 0.21, y: tipTop + tipH * 0.65, visible: true },
      optical_sensor: { x: cx + bodyW * 0.04, y: tipTop + tipH * 0.42, visible: true },
    };
  }

  return {
    render,
    dispose: () => {},
  };
}
