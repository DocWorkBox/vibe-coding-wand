"""Generate high-resolution (2K) PBR textures for Blender Cycles & GLB TR205 Dictionary Pen (v2).
Includes:
  - High-contrast matte silver-grey + jet-black circular acoustic speaker grille with top solid silver collar
  - True tangent-space Normal Map (`speaker_normal.png`) so BOTH Cycles and Three.js GLB render crisp 3D holes!
  - Authentic TR205 back markings (QR sticker + embossed Teemo + spec plate)
  - Pixel-exact 1:1 `pen-ui/Main.qml` (170x320) portrait OLED HUD with approved Gemini Star Crystal (`✦`)
"""

import math
import os
from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "textures")
PEN_ASSETS = os.path.abspath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "pen-ui", "assets")
)
os.makedirs(OUT_DIR, exist_ok=True)


def load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            r"C:\Windows\Fonts\msyhbd.ttc",
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\msyh.ttc",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\msyh.ttc",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\consola.ttf",
        ]
    )
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()


def load_mono_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\consolab.ttf" if bold else r"C:\Windows\Fonts\consola.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return load_font(size, bold)


def heightfield_to_normal_map(height_img: Image.Image, strength: float = 4.2) -> Image.Image:
    """Converts a grayscale height map (PIL 'L') to an OpenGL/glTF tangent-space RGB Normal Map."""
    w, h = height_img.size
    px = height_img.load()
    out = Image.new("RGB", (w, h), (128, 128, 255))
    opx = out.load()

    for y in range(h):
        ym = max(0, y - 1)
        yp = min(h - 1, y + 1)
        for x in range(w):
            xm = max(0, x - 1)
            xp = min(w - 1, x + 1)
            dx = (px[xp, y] - px[xm, y]) / 255.0 * strength
            dy = (px[x, yp] - px[x, ym]) / 255.0 * strength
            nx = -dx
            ny = dy  # OpenGL +Y up tangent space
            nz = 1.0
            inv_len = 1.0 / math.sqrt(nx * nx + ny * ny + nz * nz)
            r = int(max(0, min(255, round((nx * inv_len * 0.5 + 0.5) * 255.0))))
            g = int(max(0, min(255, round((ny * inv_len * 0.5 + 0.5) * 255.0))))
            b = int(max(0, min(255, round((nz * inv_len * 0.5 + 0.5) * 255.0))))
            opx[x, y] = (r, g, b)
    return out


def make_speaker_grille_textures() -> None:
    """Deep sandblasted titanium-gunmetal (#58606B) staggered circular micro-perforation speaker grille
    unified seamlessly with Tail_D_Cap (#58606B, Metallic=0.78, Roughness=0.32):
    - Narrow ~4% solid gunmetal top rim + solid gunmetal left/right front-side cheeks
    - Subtle rounded-corner recessed hairline bezel framing the circular perforations
      (matching real hardware macro photos ed73e536.jpg & 8c5180ea.jpg!)
    - Aspect-compensated elliptical draw so 3D holes on the 54mm x 21mm wrap are 1.000:1 true circles!
    """
    W, H = 2048, 1024
    # Exact unified deep sandblasted titanium-gunmetal anodized aluminum (#58606B = 88, 96, 107)
    base_rgb = (88, 96, 107)
    col = Image.new("RGB", (W, H), base_rgb)
    height = Image.new("L", (W, H), 236)
    rough = Image.new("L", (W, H), 82)  # ~0.32 roughness matching Mat_SilverCap!

    dc = ImageDraw.Draw(col)
    dh = ImageDraw.Draw(height)
    dr = ImageDraw.Draw(rough)

    # Subtle fine sandblasted horizontal sheen variation
    for y in range(0, H, 2):
        delta = int(math.sin(y * 0.27) * 2)
        dc.line(
            [(0, y), (W, y)],
            fill=(base_rgb[0] + delta, base_rgb[1] + delta, base_rgb[2] + delta),
            width=2,
        )

    # Narrow solid gunmetal top border (~4.2%) + solid front-side gunmetal cheeks (~8.8% each side)
    top_band_h = int(H * 0.042)
    side_margin = int(W * 0.088)
    corner_r = 68

    # Subtle recessed hairline rounded-corner bezel around the perforated field (matches ed73e536.jpg & 8c5180ea.jpg!)
    frame_box = [side_margin, top_band_h, W - side_margin, H + 80]
    dc.rounded_rectangle(frame_box, radius=corner_r, outline=(36, 40, 48), width=7)
    dh.rounded_rectangle(frame_box, radius=corner_r, outline=124, width=7)
    # Soft inner specular bevel highlight right next to the hairline bezel
    inner_bevel_box = [side_margin + 6, top_band_h + 6, W - side_margin - 6, H + 80]
    dc.rounded_rectangle(inner_bevel_box, radius=max(8, corner_r - 6), outline=(108, 116, 128), width=3)

    # Helper to test if a perforation circle center lies cleanly inside the rounded-corner bezel
    pad_x = 22.0
    pad_y = 24.0
    ix0 = side_margin + pad_x
    ix1 = W - side_margin - pad_x
    iy0 = top_band_h + pad_y
    irad = max(8.0, corner_r - 18.0)

    def inside_rounded_grille(cx: float, cy: float) -> bool:
        if cx < ix0 or cx > ix1 or cy < iy0 or cy > H + 12:
            return False
        # Top-left rounded corner check
        if cx < ix0 + irad and cy < iy0 + irad:
            dx = (ix0 + irad) - cx
            dy = (iy0 + irad) - cy
            return (dx * dx + dy * dy) <= irad * irad
        # Top-right rounded corner check
        if cx > ix1 - irad and cy < iy0 + irad:
            dx = cx - (ix1 - irad)
            dy = (iy0 + irad) - cy
            return (dx * dx + dy * dy) <= irad * irad
        return True

    # Aspect-compensated circular perforations (~18-19 visible rows, exact 1:1 round holes on 46mm x 21mm wrap)
    sx = 40.0
    sy = 44.0
    rx_hole = 12.8
    ry_hole = 14.0

    start_y = top_band_h + 28
    rows = int((H - start_y) / sy) + 2
    cols = int(W / sx) + 2

    for row in range(rows):
        cy = start_y + row * sy
        ox = (sx * 0.5) if (row % 2 == 1) else 0.0
        for ci in range(-1, cols + 1):
            cx = ci * sx + ox
            if not inside_rounded_grille(cx, cy):
                continue
            # Subtle machined micro-chamfer rim around hole mouth
            dc.ellipse(
                [cx - rx_hole - 2.0, cy - ry_hole - 2.4, cx + rx_hole + 2.0, cy + ry_hole + 2.4],
                fill=(112, 120, 132),
            )
            # Steep dark anodized wall
            dc.ellipse(
                [cx - rx_hole - 0.8, cy - ry_hole - 1.0, cx + rx_hole + 0.8, cy + ry_hole + 1.0],
                fill=(30, 34, 42),
            )
            # Deep jet-black acoustic cavity (#080A0E)
            dc.ellipse(
                [cx - rx_hole + 0.6, cy - ry_hole + 0.8, cx + rx_hole - 0.6, cy + ry_hole - 0.8],
                fill=(8, 10, 14),
            )

            dh.ellipse(
                [cx - rx_hole - 1.8, cy - ry_hole - 2.2, cx + rx_hole + 1.8, cy + ry_hole + 2.2],
                fill=170,
            )
            dh.ellipse(
                [cx - rx_hole - 0.5, cy - ry_hole - 0.6, cx + rx_hole + 0.5, cy + ry_hole + 0.6],
                fill=64,
            )
            dh.ellipse(
                [cx - rx_hole + 1.3, cy - ry_hole + 1.6, cx + rx_hole - 1.3, cy + ry_hole - 1.6],
                fill=6,
            )

            dr.ellipse([cx - rx_hole, cy - ry_hole, cx + rx_hole, cy + ry_hole], fill=244)

    height_blur = height.filter(ImageFilter.GaussianBlur(radius=1.6))
    normal_2k = heightfield_to_normal_map(height_blur, strength=5.0)

    col.save(os.path.join(OUT_DIR, "speaker_color.png"))
    height_blur.convert("RGB").save(os.path.join(OUT_DIR, "speaker_bump.png"))
    normal_2k.save(os.path.join(OUT_DIR, "speaker_normal.png"))
    rough.convert("RGB").save(os.path.join(OUT_DIR, "speaker_rough.png"))

    col.resize((1024, 512), Image.Resampling.LANCZOS).save(os.path.join(OUT_DIR, "speaker_color_glb.png"))
    normal_2k.resize((1024, 512), Image.Resampling.LANCZOS).save(os.path.join(OUT_DIR, "speaker_normal_glb.png"))


def make_back_decal_textures() -> None:
    """Authentic TR205 back shell markings: QR code + embossed Teemo + spec plate (matches Photo 3 & 1796550177640.jpg)."""
    W, H = 1024, 2048
    col = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    bump = Image.new("L", (W, H), 128)
    dc = ImageDraw.Draw(col)
    db = ImageDraw.Draw(bump)

    # 1. Matte silver-grey QR sticker near top (right below smooth white U-arch!)
    qs = 244
    qx = (W - qs) // 2
    qy = 110
    dc.rounded_rectangle([qx, qy, qx + qs, qy + qs], radius=14, fill=(214, 214, 210, 236))
    db.rounded_rectangle([qx, qy, qx + qs, qy + qs], radius=14, fill=140)

    grid_n = 15
    pad = 24
    cell = (qs - pad * 2) / grid_n

    def is_finder(rr: int, cc: int) -> bool:
        if rr in (0, 4) or cc in (0, 4):
            return True
        if rr in (1, 3) or cc in (1, 3):
            return False
        return True

    for r in range(grid_n):
        for c in range(grid_n):
            if r < 5 and c < 5:
                filled = is_finder(r, c)
            elif r < 5 and c >= grid_n - 5:
                filled = is_finder(r, c - (grid_n - 5))
            elif r >= grid_n - 5 and c < 5:
                filled = is_finder(r - (grid_n - 5), c)
            elif r == 5 or c == 5:
                filled = False
            else:
                filled = ((r * 29 + c * 17 + r * c * 7) % 11) < 5

            if filled:
                x0 = qx + pad + c * cell
                y0 = qy + pad + r * cell
                dc.rectangle([x0, y0, x0 + cell - 1, y0 + cell - 1], fill=(34, 38, 44, 248))

    # 2. Embossed tone-on-tone "Teemo" logo (matches Photo 3!)
    logo_img = Image.new("RGBA", (620, 220), (0, 0, 0, 0))
    logo_bump = Image.new("L", (620, 220), 128)
    dl = ImageDraw.Draw(logo_img)
    dlb = ImageDraw.Draw(logo_bump)
    f_logo = load_font(124, bold=True)
    dl.text((310, 110), "Teemo", font=f_logo, fill=(236, 235, 230, 210), anchor="mm", stroke_width=6, stroke_fill=(210, 209, 204, 225))
    dlb.text((310, 110), "Teemo", font=f_logo, fill=205, anchor="mm", stroke_width=6, stroke_fill=170)
    logo_rot = logo_img.rotate(-90, expand=True)
    logo_bump_rot = logo_bump.rotate(-90, expand=True).filter(ImageFilter.GaussianBlur(radius=2.2))
    col.alpha_composite(logo_rot, ((W - logo_rot.width) // 2, 415))
    bump.paste(logo_bump_rot, ((W - logo_bump_rot.width) // 2, 415))

    # 3. Authentic TR205 Spec Plate
    spec = Image.new("RGBA", (680, 400), (0, 0, 0, 0))
    ds = ImageDraw.Draw(spec)
    ds.rounded_rectangle([12, 12, 668, 388], radius=20, fill=(228, 227, 222, 120))
    f_title = load_font(36, bold=True)
    f_body = load_font(29, bold=False)
    f_small = load_font(25, bold=False)
    ink = (52, 57, 66, 235)
    ds.text((48, 52), "糖猫词典笔", font=f_title, fill=ink)
    ds.text((48, 110), "型      号: TR205", font=f_body, fill=ink)
    ds.text((48, 160), "输      入: 5.0V = 1A", font=f_body, fill=ink)
    ds.text((48, 210), "CMIIT ID: 2020DP3875", font=f_body, fill=ink)
    ds.text((48, 266), "北京搜狗科技发展有限公司", font=f_small, fill=(72, 78, 88, 225))
    ds.text((48, 314), "VIBE CODING WAND EDITION", font=load_mono_font(22, bold=True), fill=(108, 114, 126, 200))

    ds.ellipse([544, 60, 614, 130], outline=ink, width=4)
    ds.text((579, 95), "10", font=load_mono_font(28, bold=True), fill=ink, anchor="mm")
    ds.ellipse([536, 154, 622, 210], outline=ink, width=4)
    ds.text((579, 182), "CCC", font=load_mono_font(24, bold=True), fill=ink, anchor="mm")

    spec_rot = spec.rotate(-90, expand=True)
    col.alpha_composite(spec_rot, ((W - spec_rot.width) // 2, 1085))

    col.save(os.path.join(OUT_DIR, "back_decal_color.png"))
    bump.convert("RGB").save(os.path.join(OUT_DIR, "back_decal_bump.png"))
    col.resize((384, 768), Image.Resampling.LANCZOS).save(os.path.join(OUT_DIR, "back_decal_color_512.png"))


def draw_four_point_star(draw: ImageDraw.ImageDraw, cx: float, cy: float, r: float, fill):
    ri = r * 0.34
    pts = [
        (cx, cy - r),
        (cx + ri, cy - ri),
        (cx + r, cy),
        (cx + ri, cy + ri),
        (cx, cy + r),
        (cx - ri, cy + ri),
        (cx - r, cy),
        (cx - ri, cy - ri),
    ]
    draw.polygon(pts, fill=fill)


def make_screen_textures() -> None:
    """Pixel-exact 4x mirror of pen-ui/Main.qml (170x320 -> 680x1280) with Gemini Star Crystal."""
    S = 4
    W, H = 170 * S, 320 * S

    def render_one(is_mouse: bool, filename: str) -> None:
        img = Image.new("RGBA", (W, H), (6, 7, 10, 255))
        halo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        dh = ImageDraw.Draw(halo)
        hx0, hy0 = (170 - 128) * S // 2, 54 * S
        halo_col = (10, 27, 41, 215) if is_mouse else (26, 20, 18, 210)
        dh.ellipse([hx0, hy0, hx0 + 128 * S, hy0 + 128 * S], fill=halo_col)
        halo = halo.filter(ImageFilter.GaussianBlur(radius=34))
        img.alpha_composite(halo)
        d = ImageDraw.Draw(img)

        if is_mouse:
            d.rectangle([0, 0, W - 1, H - 1], outline=(0, 184, 252, 255), width=2 * S)

        bar_cy = (4 + 10) * S
        d.ellipse([8 * S, bar_cy - 3 * S, 14 * S, bar_cy + 3 * S], fill=(46, 204, 143, 255))
        d.text((18 * S, bar_cy), "Wi-Fi", font=load_font(9 * S, bold=True), fill=(230, 236, 245, 255), anchor="lm")

        bat_x = (170 - 7 - 17) * S
        d.rounded_rectangle([bat_x, bar_cy - 4.5 * S, bat_x + 15 * S, bar_cy + 4.5 * S], radius=2 * S, outline=(154, 168, 190, 255), width=S)
        d.rounded_rectangle([bat_x + 2 * S, bar_cy - 2.5 * S, bat_x + 13 * S, bar_cy + 2.5 * S], radius=S, fill=(78, 214, 165, 255))
        d.rounded_rectangle([bat_x + 15 * S, bar_cy - 2 * S, bat_x + 17 * S, bar_cy + 2 * S], radius=S, fill=(154, 168, 190, 255))

        pct_x = bat_x - 5 * S
        d.text((pct_x, bar_cy), "100%", font=load_mono_font(9 * S, bold=True), fill=(230, 236, 245, 255), anchor="rm")

        dict_r = pct_x - 28 * S
        dict_l = dict_r - 32 * S
        d.rounded_rectangle([dict_l, bar_cy - 8 * S, dict_r, bar_cy + 8 * S], radius=8 * S, fill=(21, 25, 35, 255), outline=(44, 53, 72, 255), width=S)
        d.text(((dict_l + dict_r) / 2, bar_cy), "词典", font=load_font(8 * S, bold=True), fill=(185, 197, 217, 255), anchor="mm")

        cap_x0 = (170 - 152) * S // 2
        cap_y0 = 28 * S
        cap_fill = (13, 30, 43, 255) if is_mouse else (31, 22, 16, 255)
        cap_border = (0, 184, 252, 255) if is_mouse else (224, 139, 79, 255)
        cap_text = (122, 216, 255, 255) if is_mouse else (244, 184, 129, 255)
        d.rounded_rectangle([cap_x0, cap_y0, cap_x0 + 152 * S, cap_y0 + 24 * S], radius=12 * S, fill=cap_fill, outline=cap_border, width=S)
        draw_four_point_star(d, cap_x0 + 21 * S, cap_y0 + 12 * S, 6.2 * S, cap_text)
        d.text(
            (W // 2 + 6 * S, cap_y0 + 12 * S),
            "120fps 笔鼠激活" if is_mouse else "魔棒语音 · 小反 Agy",
            font=load_font(10 * S, bold=True),
            fill=cap_text,
            anchor="mm",
        )

        sp_name = "agy_mouse_1.png" if is_mouse else "agy_idle_open.png"
        sp_path = os.path.join(PEN_ASSETS, sp_name)
        if not os.path.exists(sp_path):
            sp_path = os.path.join(PEN_ASSETS, "agy_idle_open.png")
        if os.path.exists(sp_path):
            sp = Image.open(sp_path).convert("RGBA")
            sp_size = 112 * S
            sp = sp.resize((sp_size, sp_size), Image.Resampling.NEAREST)
            img.alpha_composite(sp, ((W - sp_size) // 2, 59 * S))
            d = ImageDraw.Draw(img)

        bar_count = 15
        bar_w = 4 * S
        bar_sp = 4 * S
        total_w = bar_count * bar_w + (bar_count - 1) * bar_sp
        start_x = (W - total_w) // 2
        wave_cy = (178 + 15) * S
        accent_bar = (0, 184, 252, 255) if is_mouse else (224, 139, 79, 255)
        for i in range(bar_count):
            norm = abs(i - 7.0) / 7.0
            env = 1.0 - norm * 0.68
            amp = (4.5 + 10.5 * env * (0.55 + 0.45 * abs(math.sin(i * 0.85 + 0.5)))) * S
            bx = start_x + i * (bar_w + bar_sp)
            bc = accent_bar if (i % 2 == 1) else (230, 236, 245, 255)
            d.rounded_rectangle([bx, wave_cy - amp, bx + bar_w, wave_cy + amp], radius=2 * S, fill=bc)

        d.text(
            (W // 2, 226 * S),
            "120fps 光学笔鼠已激活" if is_mouse else "小反待命中 · 按住音量+写码",
            font=load_font(10 * S, bold=True),
            fill=(240, 244, 250, 255),
            anchor="mm",
        )

        cx0 = (170 - 156) * S // 2
        cy0 = 246 * S
        d.rounded_rectangle([cx0, cy0, cx0 + 156 * S, cy0 + 66 * S], radius=10 * S, fill=(19, 22, 28, 255), outline=(32, 38, 51, 255), width=S)
        d.text((cx0 + 9 * S, cy0 + 12 * S), "gemini-4-neon", font=load_font(9 * S, bold=True), fill=(230, 236, 245, 255), anchor="lm")
        d.text((cx0 + 147 * S, cy0 + 12 * S), "余量 84%", font=load_font(9 * S, bold=True), fill=(122, 216, 255, 255) if is_mouse else (244, 184, 129, 255), anchor="rm")

        px0 = cx0 + 9 * S
        py0 = cy0 + 25 * S
        d.rounded_rectangle([px0, py0, px0 + 138 * S, py0 + 6 * S], radius=3 * S, fill=(38, 43, 53, 255))
        d.rounded_rectangle([px0, py0, px0 + int(138 * 0.84 * S), py0 + 6 * S], radius=3 * S, fill=accent_bar)

        d.text((W // 2, cy0 + 42 * S), "VOL+写码 · VOL-对话 · 压笔尖笔鼠", font=load_font(7.6 * S, bold=False), fill=(126, 138, 158, 255), anchor="mm")
        d.text((W // 2, cy0 + 55 * S), "长按此卡说话 · 点上方波形播报", font=load_font(7.4 * S, bold=False), fill=(91, 102, 122, 255), anchor="mm")

        rgb = img.convert("RGB")
        rgb.save(os.path.join(OUT_DIR, filename))
        if not is_mouse:
            rgb.resize((340, 640), Image.Resampling.LANCZOS).save(os.path.join(OUT_DIR, "screen_default_512.png"))

    render_one(False, "screen_default.png")
    render_one(True, "screen_mouse.png")


if __name__ == "__main__":
    make_speaker_grille_textures()
    make_back_decal_textures()
    make_screen_textures()
    print("[textures v2] Generated 2K high-contrast speaker + normal map, back decal, and OLED textures ->", OUT_DIR)
