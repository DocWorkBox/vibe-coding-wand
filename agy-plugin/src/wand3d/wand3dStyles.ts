/**
 * Runtime self-contained style injector for `wand3d.css`.
 * Ensures `mountWand3DMapper()` renders with full Logitech G HUB styling even if the host
 * bundler didn't concatenate `wand3d.css` manually, while respecting external `wand3d.css` if already loaded.
 */

const WAND3D_STYLE_ID = "vibe-wand3d-inline-styles";

export const WAND3D_CSS_TEXT = `
.w3d-root{position:relative;display:grid;grid-template-columns:316px minmax(0,1fr);gap:18px;width:100%;height:100%;min-height:600px;background:#000;color:#f3f5f8;font-family:"Segoe UI","PingFang SC","Microsoft YaHei",system-ui,-apple-system,sans-serif;box-sizing:border-box;padding:14px 16px 16px;user-select:none;overflow:hidden}
.w3d-root *,.w3d-root *::before,.w3d-root *::after{box-sizing:border-box}
.w3d-panel{display:flex;flex-direction:column;min-height:0;background:#16181c;border:1px solid rgba(255,255,255,.07);border-radius:12px;padding:18px 16px 14px;box-shadow:0 18px 42px rgba(0,0,0,.55);overflow:hidden;z-index:4}
.w3d-panel-head{display:flex;align-items:center;justify-content:space-between;margin-bottom:14px}
.w3d-panel-title{margin:0;font-size:21px;font-weight:600;letter-spacing:.01em;color:#fff}
.w3d-icon-btn{display:inline-flex;align-items:center;gap:5px;background:transparent;border:1px solid rgba(255,255,255,.1);color:#8b929e;border-radius:7px;padding:4px 9px;font-size:11px;font-family:inherit;cursor:pointer;transition:color .16s ease,border-color .16s ease,background .16s ease}
.w3d-icon-btn:hover{color:#fff;border-color:rgba(255,255,255,.28);background:rgba(255,255,255,.05)}
.w3d-cat-tabs{display:flex;align-items:center;gap:14px;border-bottom:1px solid rgba(255,255,255,.06);margin-bottom:12px;overflow-x:auto;scrollbar-width:none}
.w3d-cat-tabs::-webkit-scrollbar{display:none}
.w3d-cat-tab{position:relative;background:transparent;border:none;color:#8b929e;font-family:inherit;font-size:13px;font-weight:500;padding:6px 0 9px;cursor:pointer;white-space:nowrap;transition:color .16s ease}
.w3d-cat-tab:hover{color:#e2e8f0}
.w3d-cat-tab.active{color:#fff;font-weight:600}
.w3d-cat-tab.active::after{content:"";position:absolute;left:0;right:0;bottom:-1px;height:2px;background:#fff;border-radius:2px}
.w3d-hint-line{font-size:11.5px;color:#8b929e;margin:0 0 12px;line-height:1.45}
.w3d-search-wrap{position:relative;display:flex;align-items:center;border-bottom:1px solid rgba(255,255,255,.16);padding-bottom:6px;margin-bottom:12px;transition:border-color .18s ease}
.w3d-search-wrap:focus-within{border-bottom-color:#00b8fc}
.w3d-search-icon{width:14px;height:14px;color:#8b929e;margin-right:8px;flex-shrink:0}
.w3d-search-input{width:100%;background:transparent;border:none;outline:none;color:#fff;font-family:inherit;font-size:13px}
.w3d-search-input::placeholder{color:#5c6370}
.w3d-search-clear{background:transparent;border:none;color:#8b929e;cursor:pointer;font-size:14px;padding:0 2px;line-height:1}
.w3d-search-clear:hover{color:#fff}
.w3d-target-bar{display:flex;align-items:center;justify-content:space-between;gap:8px;padding:8px 10px;margin-bottom:10px;border-radius:8px;background:rgba(0,184,252,.08);border:1px solid rgba(0,184,252,.28);font-size:12px}
.w3d-target-bar.idle{background:rgba(255,255,255,.03);border-color:rgba(255,255,255,.06)}
.w3d-target-left{display:flex;align-items:center;gap:7px;min-width:0}
.w3d-target-dot{width:7px;height:7px;border-radius:50%;background:#00b8fc;box-shadow:0 0 8px #00b8fc;flex-shrink:0}
.w3d-target-bar.idle .w3d-target-dot{background:#5c6370;box-shadow:none}
.w3d-target-name{font-weight:600;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.w3d-target-sub{font-size:11px;color:#00b8fc;white-space:nowrap}
.w3d-target-bar.idle .w3d-target-sub{color:#8b929e}
.w3d-group-head{display:flex;align-items:center;justify-content:space-between;font-size:12.5px;font-weight:600;color:#e4e8ef;padding:4px 0 8px;letter-spacing:.02em}
.w3d-cmd-list{flex:1 1 auto;min-height:0;overflow-y:auto;padding-right:4px;scrollbar-width:thin;scrollbar-color:rgba(255,255,255,.22) transparent}
.w3d-cmd-list::-webkit-scrollbar{width:4px}
.w3d-cmd-list::-webkit-scrollbar-track{background:transparent}
.w3d-cmd-list::-webkit-scrollbar-thumb{background:rgba(255,255,255,.24);border-radius:4px}
.w3d-cmd-row{display:grid;grid-template-columns:minmax(0,1.15fr) minmax(0,1fr) auto;align-items:center;gap:8px;padding:9px 8px;border-bottom:1px solid rgba(255,255,255,.055);border-radius:6px;cursor:grab;transition:background .14s ease,border-color .14s ease,transform .12s ease}
.w3d-cmd-row:hover{background:rgba(255,255,255,.055)}
.w3d-cmd-row:active{cursor:grabbing}
.w3d-cmd-row.is-assigned{background:rgba(0,184,252,.09)}
.w3d-cmd-row.dragging{opacity:.48;background:rgba(0,184,252,.14)}
.w3d-cmd-primary{font-size:12.5px;font-weight:600;color:#f2f5f9;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.w3d-cmd-sub{font-size:11.5px;color:#8b929e;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.w3d-cmd-badges{display:flex;align-items:center;gap:4px;justify-content:flex-end}
.w3d-cmd-keytag{font-family:"Cascadia Code","JetBrains Mono",Consolas,monospace;font-size:10.5px;font-weight:700;color:#d6dde8;background:rgba(255,255,255,.08);border:1px solid rgba(255,255,255,.14);border-radius:4px;padding:1px 5px;letter-spacing:.03em}
.w3d-cmd-row.is-assigned .w3d-cmd-keytag{color:#00b8fc;background:rgba(0,184,252,.14);border-color:rgba(0,184,252,.42)}
.w3d-cmd-empty{padding:28px 12px;text-align:center;color:#5c6370;font-size:12.5px}
.w3d-stage{position:relative;display:flex;flex-direction:column;min-width:0;min-height:0;background:radial-gradient(ellipse 58% 62% at 50% 47%,rgba(255,255,255,.04) 0%,rgba(0,0,0,.98) 72%,#000 100%);border-radius:12px;overflow:hidden;transition:background .35s ease}
.w3d-stage.mode-mouse{background:radial-gradient(ellipse 58% 62% at 50% 47%,rgba(0,184,252,.09) 0%,rgba(2,9,18,.98) 68%,#000 100%)}
.w3d-canvas-wrap{position:relative;flex:1 1 auto;min-height:0;cursor:grab;touch-action:none}
.w3d-canvas-wrap.orbiting{cursor:grabbing}
.w3d-canvas{display:block;width:100%;height:100%;opacity:0;transition:opacity .28s ease}
.w3d-canvas.is-3d-active{opacity:1}
.w3d-studio-layer{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;pointer-events:none;z-index:3;transition:opacity .28s ease}
.w3d-studio-layer.is-hidden{opacity:0}
.w3d-studio-frame{position:relative;flex-shrink:0;filter:drop-shadow(0 28px 54px rgba(0,0,0,.78));transition:transform .35s cubic-bezier(.22,1,.36,1)}
.w3d-studio-img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;user-select:none;-webkit-user-drag:none;transition:opacity .36s ease}
.w3d-studio-img-lit{opacity:0}
.w3d-studio-img-lit.visible{opacity:1}
.w3d-live-screen{position:absolute;border-radius:3px;overflow:hidden;pointer-events:none;opacity:0;transition:opacity .25s ease;box-shadow:inset 0 0 8px rgba(0,0,0,.45)}
.w3d-live-screen.visible{opacity:1}
.w3d-live-screen canvas{display:block;width:100%;height:100%}
.w3d-live-screen::after{content:"";position:absolute;inset:0;background:linear-gradient(125deg,rgba(255,255,255,.14) 0%,rgba(255,255,255,.03) 34%,rgba(255,255,255,0) 56%);pointer-events:none}
.w3d-view-pill.pill-360{border-color:rgba(0,184,252,.45);color:#7ad8ff}
.w3d-view-pill.pill-360.active{background:#00b8fc;color:#000;border-color:#00b8fc;box-shadow:0 0 18px rgba(0,184,252,.45)}
.w3d-stage-meta{position:absolute;top:12px;left:16px;display:flex;align-items:center;gap:8px;z-index:6;pointer-events:none;white-space:nowrap}
.w3d-stage-chip{font-size:11px;color:rgba(255,255,255,.56);background:rgba(16,18,23,.72);border:1px solid rgba(255,255,255,.09);border-radius:999px;padding:4px 10px;backdrop-filter:blur(8px)}
.w3d-stage-chip.mouse-on{color:#00b8fc;border-color:rgba(0,184,252,.42);background:rgba(0,184,252,.1)}
.w3d-toast{position:absolute;top:14px;left:50%;transform:translateX(-50%) translateY(-10px);opacity:0;pointer-events:none;z-index:12;background:rgba(14,18,25,.92);border:1px solid rgba(0,184,252,.55);color:#eef6ff;font-size:12px;font-weight:500;padding:6px 14px;border-radius:999px;box-shadow:0 8px 24px rgba(0,184,252,.22);transition:opacity .2s ease,transform .2s ease;white-space:nowrap}
.w3d-toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
.w3d-svg-overlay{position:absolute;inset:0;width:100%;height:100%;pointer-events:none;z-index:5;overflow:visible}
.w3d-leader-line{fill:none;stroke:rgba(255,255,255,.36);stroke-width:1.15;stroke-linecap:round;stroke-linejoin:round;transition:stroke .18s ease,stroke-width .18s ease,opacity .2s ease}
.w3d-leader-line.active,.w3d-leader-line.drop-over{stroke:#00b8fc;stroke-width:1.85;filter:drop-shadow(0 0 6px rgba(0,184,252,.7))}
.w3d-callout-layer{position:absolute;inset:0;pointer-events:none;z-index:6}
.w3d-pin-dot{position:absolute;width:13px;height:13px;margin-left:-6.5px;margin-top:-6.5px;border-radius:50%;background:radial-gradient(circle at 42% 40%,#fff 0%,#f0f6ff 58%,rgba(255,255,255,.8) 100%);border:1.5px solid rgba(255,255,255,.95);box-shadow:0 0 10px rgba(255,255,255,.92),0 0 22px rgba(255,255,255,.45);cursor:pointer;pointer-events:auto;transition:transform .18s ease,background .18s ease,box-shadow .18s ease,border-color .18s ease,opacity .2s ease;animation:w3dPulseDot 2.8s ease-in-out infinite}
.w3d-pin-dot::after{content:"";position:absolute;inset:-7px;border-radius:50%;border:1px solid rgba(255,255,255,.24);opacity:0;transition:opacity .18s ease,transform .18s ease,border-color .18s ease}
.w3d-pin-dot:hover,.w3d-pin-dot.active{transform:scale(1.24);background:radial-gradient(circle at 42% 40%,#fff 0%,#7ee2ff 45%,#00b8fc 100%);border-color:#fff;box-shadow:0 0 12px rgba(0,184,252,.98),0 0 26px rgba(0,184,252,.65)}
.w3d-pin-dot.active::after,.w3d-pin-dot.drop-over::after{opacity:1;border-color:rgba(0,184,252,.85)}
.w3d-pin-dot.drop-over{transform:scale(1.45);background:#00b8fc;box-shadow:0 0 16px #00b8fc,0 0 34px rgba(0,184,252,.85)}
@keyframes w3dPulseDot{0%,100%{box-shadow:0 0 9px rgba(255,255,255,.85),0 0 18px rgba(255,255,255,.35)}50%{box-shadow:0 0 13px #fff,0 0 26px rgba(255,255,255,.58)}}
.w3d-pin-label{position:absolute;pointer-events:auto;cursor:pointer;display:flex;flex-direction:column;gap:1px;padding:4px 9px 5px;border-radius:7px;background:rgba(8,10,14,.62);border:1px solid transparent;backdrop-filter:blur(6px);transform:translateY(-100%);transition:border-color .16s ease,background .16s ease,box-shadow .16s ease,opacity .2s ease;max-width:176px}
.w3d-pin-label.side-left{align-items:flex-start;text-align:left}
.w3d-pin-label.side-right{align-items:flex-end;text-align:right;transform:translate(-100%,-100%)}
.w3d-pin-label:hover,.w3d-pin-label.active{background:rgba(12,22,34,.88);border-color:rgba(0,184,252,.72);box-shadow:0 4px 18px rgba(0,184,252,.24)}
.w3d-pin-label.drop-over{background:rgba(0,184,252,.2);border-color:#00b8fc;box-shadow:0 0 20px rgba(0,184,252,.45)}
.w3d-pin-cmd{font-size:13px;font-weight:600;color:#f6f8fb;line-height:1.25;white-space:nowrap}
.w3d-pin-label.active .w3d-pin-cmd,.w3d-pin-label.drop-over .w3d-pin-cmd{color:#fff}
.w3d-pin-hw{font-size:10.5px;color:#8c95a6;white-space:nowrap;display:flex;align-items:center;gap:5px}
.w3d-pin-tag{font-family:"Cascadia Code","JetBrains Mono",Consolas,monospace;font-size:9.5px;font-weight:700;color:rgba(255,255,255,.65);background:rgba(255,255,255,.08);border-radius:3px;padding:0 4px}
.w3d-pin-label.active .w3d-pin-tag{color:#00b8fc;background:rgba(0,184,252,.16)}
.w3d-stage-footer{display:flex;flex-direction:column;align-items:center;gap:13px;padding:8px 14px 18px;z-index:7;background:linear-gradient(to top,rgba(0,0,0,.94) 52%,rgba(0,0,0,0) 100%)}
.w3d-view-pills{display:flex;flex-wrap:wrap;justify-content:center;gap:9px}
.w3d-view-pill{background:transparent;color:#c8d0dc;border:1px solid rgba(255,255,255,.28);border-radius:999px;padding:5px 15px;font-family:inherit;font-size:12px;font-weight:600;cursor:pointer;transition:background .18s ease,color .18s ease,border-color .18s ease,transform .12s ease}
.w3d-view-pill:hover{border-color:rgba(255,255,255,.72);color:#fff}
.w3d-view-pill.active{background:#fff;color:#000;border-color:#fff;box-shadow:0 0 18px rgba(255,255,255,.25)}
.w3d-mode-switch{display:inline-flex;align-items:center;gap:12px;font-size:12.5px;font-weight:600}
.w3d-mode-lbl{color:#6b7280;cursor:pointer;transition:color .18s ease;white-space:nowrap}
.w3d-mode-lbl.active-default{color:#fff}
.w3d-mode-lbl.active-mouse{color:#00b8fc;text-shadow:0 0 12px rgba(0,184,252,.45)}
.w3d-toggle-track{position:relative;width:44px;height:22px;border-radius:999px;background:#2f333c;border:1px solid rgba(255,255,255,.18);cursor:pointer;padding:0;transition:background .22s ease,border-color .22s ease,box-shadow .22s ease}
.w3d-toggle-track.is-mouse{background:#00b8fc;border-color:#66d9ff;box-shadow:0 0 16px rgba(0,184,252,.48)}
.w3d-toggle-knob{position:absolute;top:2px;left:2px;width:16px;height:16px;border-radius:50%;background:#fff;box-shadow:0 2px 5px rgba(0,0,0,.42);transition:transform .22s cubic-bezier(.22,1,.36,1)}
.w3d-toggle-track.is-mouse .w3d-toggle-knob{transform:translateX(22px)}
@media (max-width:820px){.w3d-root{grid-template-columns:1fr;grid-template-rows:minmax(380px,1.15fr) minmax(260px,1fr);min-height:700px;padding:10px;gap:12px}.w3d-panel{order:2}.w3d-stage{order:1}}
`;

export function ensureWand3DStyles(): void {
  if (typeof document === "undefined") return;
  const loadedVar = getComputedStyle(document.documentElement)
    .getPropertyValue("--w3d-loaded")
    .trim();
  if (loadedVar === "1" || document.getElementById(WAND3D_STYLE_ID)) {
    return;
  }
  const style = document.createElement("style");
  style.id = WAND3D_STYLE_ID;
  style.textContent = WAND3D_CSS_TEXT;
  document.head.appendChild(style);
}
