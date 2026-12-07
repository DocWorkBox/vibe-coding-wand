"""Pack Blender Cycles renders -> crisp RGBA WebP + Studio Contact Sheet + TypeScript bundle."""

import base64
import json
import os
import shutil
from PIL import Image, ImageDraw, ImageFont

BLENDER_DIR = os.path.dirname(os.path.abspath(__file__))
RENDER_DIR = os.path.join(BLENDER_DIR, "renders")
WAND3D_DIR = os.path.abspath(os.path.join(BLENDER_DIR, "..", "src", "wand3d"))
ASSETS_DIR = os.path.join(WAND3D_DIR, "assets")
BRAIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "renders")

os.makedirs(ASSETS_DIR, exist_ok=True)

VIEW_FILES = {
    "front": "view1_front.png",
    "front_mouse": "view1_front_mouse.png",
    "side_keys": "view2_side_vol.png",
    "rear_port": "view3_back_speaker.png",
    "optical_tip": "view4_tip_macro.png",
    "optical_tip_lit": "view4_tip_macro_lit.png",
}


def load_font(size: int, bold: bool = False):
    paths = (
        [r"C:\Windows\Fonts\msyhbd.ttc", r"C:\Windows\Fonts\segoeuib.ttf"]
        if bold
        else [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\segoeui.ttf"]
    )
    for p in paths:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def build_contact_sheet():
    """Creates a museum-grade 3x2 obsidian-black Studio Contact Sheet of all 6 Cycles renders."""
    CELL_W, CELL_H = 560, 580
    PAD = 24
    HEADER_H = 84
    W = PAD * 4 + CELL_W * 3
    H = HEADER_H + PAD * 3 + CELL_H * 2

    sheet = Image.new("RGB", (W, H), (4, 5, 8))
    draw = ImageDraw.Draw(sheet)

    draw.text((PAD, 22), "TEEMO VIBE WAND (TR205)  ·  BLENDER 4.3 CYCLES RTX STUDIO RENDERS", font=load_font(26, bold=True), fill=(244, 247, 252))
    draw.text((PAD, 56), "SubD CAD Precision Modeling · Real Polycarbonate Refraction (IOR 1.585) · 1:1 Portrait Main.qml Screen Mirror", font=load_font(15, bold=False), fill=(138, 148, 166))

    cards = [
        ("front", "视图 1 · 正面影棚主视图（默认语音态）", "170×320 竖屏小反 HUD · 凹面圆弧指托 · 右侧三键"),
        ("front_mouse", "视图 1 · 正面笔鼠激活态（冰电蓝补光）", "笔鼠模式屏显 + 双 SMD 补光灯折射点亮"),
        ("side_keys", "视图 2 · 右侧三键精雕侧面视图", "白底蓝线音量+ · 白底红线音量- · 亮面绯红电源键"),
        ("rear_port", "视图 3 · 背部弧面音网与丝印 3/4 视图", "枪灰金属尾盖 · 曲面微孔扬声器网罩 · Teemo 浮雕"),
        ("optical_tip", "视图 4 · 底部光学扫描头微距（待机态）", "烟熏半透明扫描罩 · 双白压感滑轨 · 双黄色灯珠"),
        ("optical_tip_lit", "视图 4 · 底部光学扫描头微距（笔鼠亮灯态）", "OV7251 蓝宝石镜头 + 冰电蓝光流补光折射"),
    ]

    for idx, (key, title, sub) in enumerate(cards):
        col = idx % 3
        row = idx // 3
        x0 = PAD + col * (CELL_W + PAD)
        y0 = HEADER_H + PAD + row * (CELL_H + PAD)

        # Subtle obsidian studio card frame
        draw.rounded_rectangle([x0, y0, x0 + CELL_W, y0 + CELL_H], radius=14, fill=(10, 12, 16), outline=(34, 39, 48), width=1)

        img_path = os.path.join(RENDER_DIR, VIEW_FILES[key])
        im = Image.open(img_path).convert("RGBA")
        # Fit nicely inside 500x500 upper area
        im.thumbnail((496, 496), Image.Resampling.LANCZOS)
        ix = x0 + (CELL_W - im.width) // 2
        iy = y0 + 10 + (496 - im.height) // 2
        sheet.paste(im, (ix, iy), im)

        # Crisp caption bar at bottom of card
        draw.line([(x0 + 18, y0 + CELL_H - 64), (x0 + CELL_W - 18, y0 + CELL_H - 64)], fill=(28, 33, 42), width=1)
        accent = (0, 184, 252) if "mouse" in key or "lit" in key else (240, 244, 250)
        draw.text((x0 + 20, y0 + CELL_H - 52), title, font=load_font(16, bold=True), fill=accent)
        draw.text((x0 + 20, y0 + CELL_H - 27), sub, font=load_font(13, bold=False), fill=(138, 148, 166))

    out_sheet = os.path.join(BRAIN_DIR, "wand_blender_studio_sheet.png")
    sheet.save(out_sheet, optimize=True)
    print(f"[pack] Wrote 6-view Cycles contact sheet -> {out_sheet} ({os.path.getsize(out_sheet)/1024:.1f} KB)")


def pack_assets_ts():
    """Converts 6 Cycles PNGs -> crisp 896x896 RGBA WebP and writes blenderAssets.ts."""
    webp_uris = {}
    total_webp_kb = 0.0

    for key, fname in VIEW_FILES.items():
        src_path = os.path.join(RENDER_DIR, fname)
        im = Image.open(src_path).convert("RGBA")
        im_resized = im.resize((896, 896), Image.Resampling.LANCZOS)
        webp_path = os.path.join(ASSETS_DIR, f"{key}.webp")
        im_resized.save(webp_path, format="WEBP", quality=90, method=6)
        raw = open(webp_path, "rb").read()
        kb = len(raw) / 1024.0
        total_webp_kb += kb
        webp_uris[key] = "data:image/webp;base64," + base64.b64encode(raw).decode("ascii")
        print(f"  - {key}.webp: {kb:.1f} KB")

    anchors = json.load(open(os.path.join(RENDER_DIR, "anchors.json"), "r", encoding="utf-8"))

    src_glb_path = os.path.join(BLENDER_DIR, "tr205_blender.glb")
    glb_path = os.path.join(ASSETS_DIR, "tr205_blender.glb")
    if os.path.exists(src_glb_path):
        shutil.copy2(src_glb_path, glb_path)
    glb_b64 = ""
    glb_kb = 0.0
    if os.path.exists(glb_path):
        glb_raw = open(glb_path, "rb").read()
        glb_kb = len(glb_raw) / 1024.0
        glb_b64 = base64.b64encode(glb_raw).decode("ascii")
        print(f"  - tr205_blender.glb: {glb_kb:.1f} KB")

    ts_out = os.path.join(WAND3D_DIR, "blenderAssets.ts")
    with open(ts_out, "w", encoding="utf-8") as f:
        f.write("/** Auto-generated by agy-plugin/blender/pack_blender_assets.py — DO NOT EDIT MANUALLY. */\n\n")
        f.write("export interface ProjectedPoint { x: number; y: number; z: number; }\n")
        f.write("export const BLENDER_RENDERS: Record<string, string> = ")
        json.dump(webp_uris, f, indent=2)
        f.write(";\n\n")
        f.write("export const BLENDER_ANCHORS: Record<string, Record<string, ProjectedPoint>> = ")
        json.dump(anchors, f, indent=2)
        f.write(";\n\n")
        f.write(f'export const BLENDER_GLB_BASE64: string = "{glb_b64}";\n')

    print(f"[pack] Total WebP renders: {total_webp_kb:.1f} KB | GLB: {glb_kb:.1f} KB | Wrote {ts_out}")


if __name__ == "__main__":
    build_contact_sheet()
    pack_assets_ts()
