"""
Blender 4.3 Industrial CAD / SubD Model & Cycles Ray-Traced Studio Renderer (v2)
for Sogou / Teemo Dictionary Pen S10 (TR205) — Vibe Coding Wand Edition.

v2 Precision Upgrades (strictly matching real macro photos):
  1. True parametric C2-smooth rounded U-arch cutout in the pearl-white body shell
     with 3-ring beveled inward collar (ZERO white occlusion, ZERO boolean sawtooth!).
  2. Recessed curved metallic speaker grille with 1:1 non-stretched cylindrical UV,
     top solid matte silver-grey narrow band, high-contrast circular perforations
     (#0B0D12 holes / #9AA2AE web), and baked tangent-space Normal Map exported to GLB!
  3. Authentic D-shaped fine sandblasted matte silver-grey aluminum top cap
     (straight front edge, arched back) with TRUE 3D recessed stadium USB-C cavity,
     beveled metallic lip, brushed steel sleeve, and ultra-thin centered USB-C tongue!

Outputs (without touching agy-plugin/src/ until user sign-off):
  - agy-plugin/blender/tr205_wand.blend
  - agy-plugin/blender/tr205_blender.glb
  - agy-plugin/blender/renders/view1_front.png
  - agy-plugin/blender/renders/view1_front_mouse.png
  - agy-plugin/blender/renders/view2_side_vol.png
  - agy-plugin/blender/renders/view3_back_speaker.png
  - agy-plugin/blender/renders/view3_back_closeup.png
  - agy-plugin/blender/renders/view4_tip_macro.png
  - agy-plugin/blender/renders/view4_tip_macro_lit.png
  - agy-plugin/blender/renders/view5_top_usbc.png
  - agy-plugin/blender/renders/anchors.json
"""

import json
import math
import os

import bpy
import bmesh
from mathutils import Euler, Vector
from bpy_extras.object_utils import world_to_camera_view

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TEX_DIR = os.path.join(SCRIPT_DIR, "textures")
RENDER_DIR = os.path.join(SCRIPT_DIR, "renders")
os.makedirs(RENDER_DIR, exist_ok=True)


# ---------------------------------------------------------------------------
# Math helpers
# ---------------------------------------------------------------------------
def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def smoothstep(e0: float, e1: float, x: float) -> float:
    t = clamp((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def angular_dist(a: float, b: float) -> float:
    d = (a - b + math.pi) % math.tau - math.pi
    return abs(d)


# ---------------------------------------------------------------------------
# Parametric TR205 Cross-Section Profile (1 unit = 10 mm; Z up, -Y front, +X right)
# ---------------------------------------------------------------------------
Z_BODY_MIN = -5.28
Z_BODY_MAX = 6.96  # Front white shell rises right up to the ~1.8mm gunmetal top lid (ed73e536.jpg!)
Z_U_BOTTOM = 5.04  # Flat horizontal back U-arch lip right above QR sticker (8c5180ea.jpg!)


def soft_diagonal_ramp(s: float, s0: float = 0.11, s1: float = 0.88, r: float = 0.075) -> float:
    """C1-smooth linear diagonal ramp from (s0, 0) to (s1, 1) with crisp small rounded fillets."""
    span = s1 - s0
    if s <= s0 - r:
        return 0.0
    if s < s0 + r:
        t = (s - (s0 - r)) / (2.0 * r)
        return (r * t * t) / span
    if s <= s1 - r:
        return (s - s0) / span
    if s < s1 + r:
        t = ((s1 + r) - s) / (2.0 * r)
        return 1.0 - (r * t * t) / span
    return 1.0


def body_top_z_for_angle(angle: float) -> float:
    """Returns exact top contour of the pearl-white outer shell:
    - Front (-Y): full height Z_BODY_MAX (6.96) right beneath the gunmetal top lid
    - Left/Right sides: crisp straight ~45-52° diagonal bevel cut (matching ed73e536.jpg!)
    - Back (+Y): smooth rounded-corner horizontal U-arch lip at Z_U_BOTTOM (5.04) (matching 8c5180ea.jpg!)
    """
    _, y_ref = sample_d_cap_xy(angle, 1.47, 0.65, 0.68)
    s = clamp((y_ref + 0.65) / (0.65 + 0.68), 0.0, 1.0)
    ramp = soft_diagonal_ramp(s, s0=0.11, s1=0.88, r=0.075)
    return lerp(Z_BODY_MAX, Z_U_BOTTOM, ramp)


def sample_body_profile(z: float):
    """Returns (half_width_x, front_y_neg, back_y_pos) at height z."""
    u = clamp((z - Z_BODY_MIN) / (Z_BODY_MAX - Z_BODY_MIN), 0.0, 1.0)

    if u < 0.56:
        hw = lerp(1.01, 1.56, smoothstep(0.0, 0.56, u))
    elif u < 0.90:
        hw = 1.56 + 0.022 * math.sin(((u - 0.56) / 0.34) * math.pi)
    else:
        hw = lerp(1.56, 1.47, smoothstep(0.90, 1.0, u))

    # v5 Feature 1: Strictly monotonic convex downward sweep along lower front (-Y) to Z_BODY_MIN
    # (NO S-curve flattening/kick-out at u=0; matches real side photo 521f0a21.jpg!)
    if u < 0.42:
        t = clamp((0.42 - u) / 0.42, 0.0, 1.0)
        fy = 0.71 - 0.215 * (t ** 1.72)  # 0.71 -> 0.495, C1 continuous with flat screen landing
    elif u < 0.945:
        fy = 0.71
    else:
        fy = lerp(0.71, 0.65, smoothstep(0.945, 1.0, u))

    # Upper & mid back depth (lower back arched chamfer + slim lower arc face applied in sample_body_point!)
    if u < 0.85:
        by = 0.76 + 0.022 * math.sin(clamp((u - 0.30) / 0.55, 0.0, 1.0) * math.pi)
    else:
        by = lerp(0.76, 0.68, smoothstep(0.85, 1.0, u))

    return hw, fy, by


def spherical_dimple_depth(dist: float, radius: float = 0.62, depth: float = 0.175) -> float:
    """True CNC-molded circular spherical-cap bowl with crisp C1-smooth cubic Hermite rim fillet
    (zero overshoot, razor-clean circular highlight/shadow crescent matching real photo 804ff80f.jpg!).
    """
    r_in = 0.88 * radius
    r_out = 1.04 * radius
    if dist >= r_out:
        return 0.0
    r_sph = (radius * radius + depth * depth) / (2.0 * depth)
    if dist <= r_in:
        return math.sqrt(max(0.0, r_sph * r_sph - dist * dist)) - (r_sph - depth)
    # Exact C1 Hermite fillet from (r_in, h0, m0) to (r_out, 0, 0)
    sq_in = math.sqrt(max(1e-8, r_sph * r_sph - r_in * r_in))
    h0 = sq_in - (r_sph - depth)
    m0 = -r_in / sq_in
    w = r_out - r_in
    t = (dist - r_in) / w
    h00 = (2.0 * t - 3.0) * t * t + 1.0
    h10 = ((t - 2.0) * t + 1.0) * t
    return max(0.0, h00 * h0 + h10 * (m0 * w))


def sample_body_point(z: float, angle: float, inset: float = 0.0):
    """Evaluates (x, y) around the D-rounded superellipse perimeter at height z."""
    hw, fy, by = sample_body_profile(z)
    ca = math.cos(angle)
    sa = math.sin(angle)
    is_front = sa < 0.0

    # v5 Feature 3: Back lower arched chamfer step (切角) + slim rounded lower arc face (圆弧面)
    # Matching real photos 521f0a21.jpg & 09aed996.jpg cleanly below Back_DecalPatch (CCC/10)!
    back_chamfer_t = 0.0
    if not is_front:
        x_norm = clamp(abs(ca), 0.0, 1.0)
        # Gently arched crescent crease across back width: highest at center (-2.14), curving down to sides (-2.48)
        z_ridge_top = -2.14 - 0.34 * (x_norm ** 1.8)
        z_ridge_bot = z_ridge_top - 0.72  # Crisp 7.2mm ergonomic step-in bevel band
        back_chamfer_t = 1.0 - smoothstep(z_ridge_bot, z_ridge_top, z)
        if back_chamfer_t > 0.0:
            low_t = clamp((z_ridge_bot - z) / max(0.25, z_ridge_bot - Z_BODY_MIN), 0.0, 1.0)
            by_lower = lerp(0.502, 0.468, low_t)  # Slim lower back arc face tapering smoothly to 0.468 collar
            by = lerp(by, by_lower, back_chamfer_t)

    hw = max(0.1, hw - inset)
    fy = max(0.1, fy - inset)
    by = max(0.1, by - inset)

    # Front stays truly flat across screen landing (p=8.6), rounding organically at lower grip;
    # Back transitions from smooth rounded upper palm (p=2.45) to sleek crowned lower arc face (p=3.15)!
    top_t = smoothstep(4.2, Z_BODY_MAX, z)
    if is_front:
        mid_flat = smoothstep(-2.4, -0.7, z)
        p = lerp(lerp(3.65, 8.6, mid_flat), 6.5, smoothstep(5.9, Z_BODY_MAX, z))
    else:
        p_upper = lerp(2.45, 2.20, top_t)
        p = lerp(p_upper, 3.15, back_chamfer_t)
    inv_p = 2.0 / p
    x = math.copysign(abs(ca) ** inv_p, ca) * hw
    y = math.copysign(abs(sa) ** inv_p, sa) * (fy if is_front else by)

    # v5 Feature 2: High-precision perfectly circular spherical-cap front thumb dimple (x=0, z=-2.38, r=0.62)
    if is_front and inset == 0.0 and y < -0.25:
        dist = math.hypot(x, z - (-2.38))
        d_push = spherical_dimple_depth(dist, radius=0.62, depth=0.175)
        if d_push > 0.0:
            y += d_push

    return x, y


def sample_d_cap_xy(angle: float, hw: float, fy: float, by: float):
    """Exact D-profile matching Photo 2 (straight front edge -Y, arched rounded back +Y)."""
    ca = math.cos(angle)
    sa = math.sin(angle)
    is_front = sa < 0.0
    p = 6.5 if is_front else 2.15
    inv_p = 2.0 / p
    x = math.copysign(abs(ca) ** inv_p, ca) * hw
    y = math.copysign(abs(sa) ** inv_p, sa) * (fy if is_front else by)
    return x, y


def sample_stadium_xy(angle: float, total_w: float, total_h: float):
    """Exact ray-cast point on a stadium (pill) boundary centered at (0, 0) for given polar angle."""
    r = total_h * 0.5
    half_straight = max(0.0, total_w * 0.5 - r)
    dx = math.cos(angle)
    dy = math.sin(angle)

    # Ray (t*dx, t*dy) intersection with horizontal lines y = ±r or end semicircles centered at (±half_straight, 0)
    t_best = 1e9
    if abs(dy) > 1e-7:
        t_y = r / abs(dy)
        if abs(t_y * dx) <= half_straight + 1e-6:
            t_best = min(t_best, t_y)

    # Circle intersection: (t*dx - cx)^2 + (t*dy)^2 = r^2
    cx = half_straight if dx >= 0 else -half_straight
    # t^2 - 2*t*(cx*dx) + (cx^2 - r^2) = 0
    b = -2.0 * cx * dx
    c = cx * cx - r * r
    disc = b * b - 4.0 * c
    if disc >= 0.0:
        sq = math.sqrt(disc)
        for t_cand in ((-b + sq) * 0.5, (-b - sq) * 0.5):
            if t_cand > 0.0:
                px = t_cand * dx
                if (cx >= 0 and px >= cx - 1e-6) or (cx < 0 and px <= cx + 1e-6):
                    t_best = min(t_best, t_cand)

    return t_best * dx, t_best * dy


# ---------------------------------------------------------------------------
# Scene Reset & Cycles RTX Setup
# ---------------------------------------------------------------------------
def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"

    prefs = bpy.context.preferences.addons["cycles"].preferences
    device_set = False
    for backend in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = backend
            prefs.get_devices()
            gpu_found = False
            for d in prefs.devices:
                if d.type == backend:
                    d.use = True
                    gpu_found = True
                else:
                    d.use = False
            if gpu_found:
                scene.cycles.device = "GPU"
                device_set = True
                print(f"[blender] Cycles GPU enabled: {backend}")
                break
        except Exception:
            pass
    if not device_set:
        scene.cycles.device = "CPU"
        print("[blender] Cycles fallback to CPU")

    scene.cycles.samples = 144
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.012
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.max_bounces = 10
    scene.cycles.diffuse_bounces = 4
    scene.cycles.glossy_bounces = 6
    scene.cycles.transmission_bounces = 10
    scene.cycles.transparent_max_bounces = 8

    scene.render.film_transparent = True
    scene.render.resolution_x = 1024
    scene.render.resolution_y = 1024
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.render.image_settings.compression = 15

    scene.view_settings.view_transform = "AgX"
    try:
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        pass
    scene.view_settings.exposure = 0.05

    world = bpy.data.worlds.new("StudioWorld")
    scene.world = world
    world.use_nodes = True
    nt = world.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = (0.014, 0.016, 0.020, 1.0)
    bg.inputs["Strength"].default_value = 0.42
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


# ---------------------------------------------------------------------------
# PBR Material Builders
# ---------------------------------------------------------------------------
def load_image_packed(path: str, colorspace: str = "sRGB"):
    img = bpy.data.images.load(path, check_existing=False)
    img.colorspace_settings.name = colorspace
    try:
        img.pack()
    except Exception:
        pass
    return img


def make_materials():
    mats = {}

    # 1. Ceramic Satin Pearl-White ABS/PC Body Shell
    m = bpy.data.materials.new("Mat_PearlWhite")
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.918, 0.912, 0.895, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.0
    bsdf.inputs["Roughness"].default_value = 0.24
    bsdf.inputs["Specular IOR Level"].default_value = 0.56
    bsdf.inputs["Coat Weight"].default_value = 0.55
    bsdf.inputs["Coat Roughness"].default_value = 0.14
    bsdf.inputs["Coat IOR"].default_value = 1.52

    tex_coord = nt.nodes.new("ShaderNodeTexCoord")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 280.0
    noise.inputs["Detail"].default_value = 6.0
    ramp = nt.nodes.new("ShaderNodeMapRange")
    ramp.inputs["From Min"].default_value = 0.3
    ramp.inputs["From Max"].default_value = 0.7
    ramp.inputs["To Min"].default_value = 0.21
    ramp.inputs["To Max"].default_value = 0.27
    nt.links.new(tex_coord.outputs["Object"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], ramp.inputs["Value"])
    nt.links.new(ramp.outputs["Result"], bsdf.inputs["Roughness"])
    mats["pearl_white"] = m

    # 2. Glossy White Acrylic Front Faceplate Bezel
    m = bpy.data.materials.new("Mat_WhiteAcrylic")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.955, 0.952, 0.942, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.07
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.03
    mats["white_acrylic"] = m

    # 3. Hairline Dark Shadow Seam / Recess
    m = bpy.data.materials.new("Mat_DarkSeam")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.035, 0.04, 0.048, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.58
    mats["dark_seam"] = m

    # 4. Glossy Piano-Black Screen Surround
    m = bpy.data.materials.new("Mat_BlackBezel")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.008, 0.009, 0.012, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.06
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.02
    mats["black_bezel"] = m

    # 5. Live 1.9" OLED Screen Emissive Material
    m = bpy.data.materials.new("Mat_ScreenOLED")
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.01, 0.01, 0.012, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.04
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.02
    bsdf.inputs["Emission Strength"].default_value = 1.25
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.name = "ScreenTexNode"
    tex.image = load_image_packed(os.path.join(TEX_DIR, "screen_default.png"), "sRGB")
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Emission Color"])
    mats["screen_oled"] = m

    # 6. Side White Volume Buttons
    m = bpy.data.materials.new("Mat_VolButton")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.945, 0.942, 0.932, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.16
    bsdf.inputs["Coat Weight"].default_value = 0.85
    bsdf.inputs["Coat Roughness"].default_value = 0.08
    mats["vol_button"] = m

    # 7. Sky-Blue (#3A86E8) & Coral-Red (#E6453A) Side Volume Key Indicator Bars (matches ed73e536.jpg!)
    for key, col in [
        ("dash_blue", (0.042, 0.238, 0.807, 1.0)),
        ("dash_coral", (0.791, 0.060, 0.042, 1.0)),
    ]:
        m = bpy.data.materials.new(f"Mat_{key}")
        m.use_nodes = True
        bsdf = m.node_tree.nodes["Principled BSDF"]
        bsdf.inputs["Base Color"].default_value = col
        bsdf.inputs["Roughness"].default_value = 0.18
        bsdf.inputs["Emission Color"].default_value = col
        bsdf.inputs["Emission Strength"].default_value = 0.12
        mats[key] = m

    # 8. Glossy Crimson Power Button
    m = bpy.data.materials.new("Mat_PowerRed")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.58, 0.025, 0.042, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.22
    bsdf.inputs["Roughness"].default_value = 0.14
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.04
    mats["power_red"] = m

    # 9. Unified Deep Sandblasted Titanium-Gunmetal Anodized Aluminum D-Cap (#58606B, Metallic=0.78, Roughness=0.32)
    #    Clean scalar PBR inputs (zero unexportable procedural noise) matching Tail_SpeakerGrille 100%!
    m = bpy.data.materials.new("Mat_SilverCap")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    # sRGB #58606B (88, 96, 107) -> linear RGB (0.098, 0.117, 0.147)
    bsdf.inputs["Base Color"].default_value = (0.098, 0.117, 0.147, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.78
    bsdf.inputs["Roughness"].default_value = 0.32
    bsdf.inputs["Specular IOR Level"].default_value = 0.52
    mats["silver_cap"] = m

    # 10. USB-C Brushed Stainless Inner Sleeve + Dark Cavity + Ultra-Thin Tongue
    m = bpy.data.materials.new("Mat_USBC_Sleeve")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.36, 0.38, 0.42, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.94
    bsdf.inputs["Roughness"].default_value = 0.26
    mats["usbc_sleeve"] = m

    m = bpy.data.materials.new("Mat_USBC_Cavity")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.015, 0.017, 0.022, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.15
    bsdf.inputs["Roughness"].default_value = 0.72
    mats["usbc_cavity"] = m

    m = bpy.data.materials.new("Mat_USBC_Tongue")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.12, 0.13, 0.15, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.25
    bsdf.inputs["Roughness"].default_value = 0.42
    mats["usbc_tongue"] = m

    m = bpy.data.materials.new("Mat_USBC_PinStrip")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.76, 0.72, 0.62, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.96
    bsdf.inputs["Roughness"].default_value = 0.22
    mats["usbc_pins"] = m

    # 11. High-Contrast Curved Micro-Perforated Speaker Grille with TRUE Tangent-Space Normal Map!
    #     Metallic=0.78, Roughness=0.32 & web color #58606B match Mat_SilverCap 100% for one-piece gunmetal unibody!
    m = bpy.data.materials.new("Mat_SpeakerGrille")
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Metallic"].default_value = 0.78
    bsdf.inputs["Roughness"].default_value = 0.32

    img_col = nt.nodes.new("ShaderNodeTexImage")
    img_col.name = "SpkColorTex"
    img_col.image = load_image_packed(os.path.join(TEX_DIR, "speaker_color.png"), "sRGB")

    img_norm = nt.nodes.new("ShaderNodeTexImage")
    img_norm.name = "SpkNormalTex"
    img_norm.image = load_image_packed(os.path.join(TEX_DIR, "speaker_normal.png"), "Non-Color")

    img_rough = nt.nodes.new("ShaderNodeTexImage")
    img_rough.name = "SpkRoughTex"
    img_rough.image = load_image_packed(os.path.join(TEX_DIR, "speaker_rough.png"), "Non-Color")

    nmap = nt.nodes.new("ShaderNodeNormalMap")
    nmap.inputs["Strength"].default_value = 1.35

    nt.links.new(img_col.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(img_rough.outputs["Color"], bsdf.inputs["Roughness"])
    nt.links.new(img_norm.outputs["Color"], nmap.inputs["Color"])
    nt.links.new(nmap.outputs["Normal"], bsdf.inputs["Normal"])
    mats["speaker_grille"] = m

    # 12. Back Shell Conformal Silkscreen + Embossed Teemo Decal
    m = bpy.data.materials.new("Mat_BackDecal")
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.28
    bsdf.inputs["Coat Weight"].default_value = 0.45

    img_dc = nt.nodes.new("ShaderNodeTexImage")
    img_dc.name = "BackDecalColor"
    img_dc.image = load_image_packed(os.path.join(TEX_DIR, "back_decal_color.png"), "sRGB")
    img_db = nt.nodes.new("ShaderNodeTexImage")
    img_db.name = "BackDecalBump"
    img_db.image = load_image_packed(os.path.join(TEX_DIR, "back_decal_bump.png"), "Non-Color")
    bump_d = nt.nodes.new("ShaderNodeBump")
    bump_d.inputs["Strength"].default_value = 0.55
    bump_d.inputs["Distance"].default_value = 0.018

    nt.links.new(img_dc.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(img_dc.outputs["Alpha"], bsdf.inputs["Alpha"])
    nt.links.new(img_db.outputs["Color"], bump_d.inputs["Height"])
    nt.links.new(bump_d.outputs["Normal"], bsdf.inputs["Normal"])
    mats["back_decal"] = m

    # 13. Smoked Translucent Polycarbonate Scan Hood (deep smoky charcoal PC matching Photos 1-4!)
    m = bpy.data.materials.new("Mat_SmokedPolycarb")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.16, 0.17, 0.19, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.0
    bsdf.inputs["Roughness"].default_value = 0.04
    bsdf.inputs["IOR"].default_value = 1.585
    bsdf.inputs["Transmission Weight"].default_value = 0.86
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.015
    mats["smoked_hood"] = m

    # 14. Dark Smoked Chrome Inner Structural Trim
    m = bpy.data.materials.new("Mat_SmokedChrome")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.045, 0.052, 0.065, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.78
    bsdf.inputs["Roughness"].default_value = 0.14
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.04
    mats["smoked_chrome"] = m

    # 15. Frosted Light-Grey Semi-Translucent Trigger Guide Rails (matching Photos 1, 2, 3, 4!)
    m = bpy.data.materials.new("Mat_WhiteProng")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.80, 0.82, 0.85, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.34
    bsdf.inputs["Subsurface Weight"].default_value = 0.25
    bsdf.inputs["Coat Weight"].default_value = 0.32
    bsdf.inputs["Coat Roughness"].default_value = 0.18
    mats["white_prong"] = m

    # 16. Aiming Crosshair Line (crisp thin white-silver line)
    m = bpy.data.materials.new("Mat_AimLine")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.94, 0.95, 0.96, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.18
    bsdf.inputs["Emission Color"].default_value = (0.94, 0.95, 0.96, 1.0)
    bsdf.inputs["Emission Strength"].default_value = 0.25
    mats["aim_line"] = m

    # 17. Internal Optical Chamber & Machined Lens Barrel & Ceramic SMD LED Housing
    m = bpy.data.materials.new("Mat_OpticalBlack")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.018, 0.020, 0.025, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.48
    mats["optical_black"] = m

    m = bpy.data.materials.new("Mat_LensAluminum")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.14, 0.15, 0.18, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.88
    bsdf.inputs["Roughness"].default_value = 0.22
    mats["lens_alu"] = m

    m = bpy.data.materials.new("Mat_SMD_Housing")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.90, 0.90, 0.88, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.26
    mats["smd_housing"] = m

    # 18. Multi-Coated Dark Optical OV7251 Macro Lens
    m = bpy.data.materials.new("Mat_SapphireLens")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.012, 0.025, 0.055, 1.0)
    bsdf.inputs["Metallic"].default_value = 0.12
    bsdf.inputs["Roughness"].default_value = 0.02
    bsdf.inputs["IOR"].default_value = 1.76
    bsdf.inputs["Coat Weight"].default_value = 1.0
    bsdf.inputs["Coat Roughness"].default_value = 0.01
    bsdf.inputs["Emission Color"].default_value = (0.0, 0.35, 0.85, 1.0)
    bsdf.inputs["Emission Strength"].default_value = 0.12
    mats["sapphire_lens"] = m

    # 19. Dual Bright Warm-Yellow Rectangular SMD Fill LED Dies (matching Photo 2!)
    m = bpy.data.materials.new("Mat_TipLED")
    m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.96, 0.82, 0.16, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.14
    bsdf.inputs["Emission Color"].default_value = (1.0, 0.84, 0.18, 1.0)
    bsdf.inputs["Emission Strength"].default_value = 2.8
    mats["tip_led"] = m

    return mats


# ---------------------------------------------------------------------------
# High-Precision CAD/SubD Geometry Builders
# ---------------------------------------------------------------------------
def create_mesh_object(name: str, mesh: bpy.types.Mesh, mat, parent=None) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    if mat is not None:
        obj.data.materials.append(mat)
    if parent is not None:
        obj.parent = parent
    for p in obj.data.polygons:
        p.use_smooth = True
    return obj


def build_lofted_body_with_smooth_u_arch(mats, parent) -> bpy.types.Object:
    """Pure quad-manifold TR205 pearl-white body shell with:
    - High-density perimeter (seg_r=144) & adaptive dense Z-rings (~0.0375) across z in [-4.4, -1.4]
      for razor-smooth circular thumb dimple & crisp arched back chamfer even without Subsurf!
    - Smooth 45° side diagonal cut + C2 rounded U-arch cutout + 3-ring beveled inward collar!
    """
    seg_r = 128
    z_split = 4.45
    seg_upper = 20

    # Adaptive non-uniform Z-rings: square-quad ~0.045 density across thumb dimple (-3.1..-1.6) & back chamfer (-4.2..-1.9)
    z_levels = []
    for i in range(11):
        z_levels.append(lerp(Z_BODY_MIN, -4.20, i / 10))
    for i in range(1, 59):
        z_levels.append(lerp(-4.20, -1.55, i / 58))
    for i in range(1, 35):
        z_levels.append(lerp(-1.55, z_split, i / 34))

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    rings = []

    # 1. Lower & mid constant-Z rings (z = -5.28 .. 4.45)
    for z in z_levels:
        ring = []
        for ir in range(seg_r):
            angle = (ir / seg_r) * math.tau
            x, y = sample_body_point(z, angle, inset=0.0)
            ring.append(bm.verts.new((x, y, z)))
        rings.append(ring)

    # 2. Upper conformal U-arch rings (z = 4.45 .. body_top_z_for_angle(angle))
    for iz in range(1, seg_upper + 1):
        w = iz / seg_upper
        ring = []
        for ir in range(seg_r):
            angle = (ir / seg_r) * math.tau
            z_top = body_top_z_for_angle(angle)
            z = lerp(z_split, z_top, w)
            x, y = sample_body_point(z, angle, inset=0.0)
            ring.append(bm.verts.new((x, y, z)))
        rings.append(ring)

    # 3. 3-Ring Smooth Beveled Inward Collar along the entire U-arch + top lip!
    #    Folds cleanly inward by 0.088 so the white shell shows real thickness & soft bevel against the metal grille.
    bevel_steps = [
        (0.015, -0.008),  # Soft outer edge round
        (0.040, -0.022),  # Smooth chamfer mid-point
        (0.095, -0.030),  # Deep inner tuck behind recessed speaker grille & D-cap
    ]
    for inset_val, z_drop in bevel_steps:
        ring = []
        for ir in range(seg_r):
            angle = (ir / seg_r) * math.tau
            z_top = body_top_z_for_angle(angle) + z_drop
            x, y = sample_body_point(z_top, angle, inset=inset_val)
            ring.append(bm.verts.new((x, y, z_top)))
        rings.append(ring)

    total_rings = len(rings)
    for iz in range(total_rings - 1):
        v0 = iz / (total_rings - 1)
        v1 = (iz + 1) / (total_rings - 1)
        for ir in range(seg_r):
            ir_n = (ir + 1) % seg_r
            u0 = ir / seg_r
            u1 = (ir + 1) / seg_r
            f = bm.faces.new((
                rings[iz][ir],
                rings[iz][ir_n],
                rings[iz + 1][ir_n],
                rings[iz + 1][ir],
            ))
            for loop, uv in zip(f.loops, [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]):
                loop[uv_layer].uv = uv

    # Watertight bottom cap at scan hood collar
    bot_c = bm.verts.new((0.0, 0.0, Z_BODY_MIN + 0.02))
    for ir in range(seg_r):
        ir_n = (ir + 1) % seg_r
        bm.faces.new((bot_c, rings[0][ir_n], rings[0][ir]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new("TR205_Body_Mesh")
    bm.to_mesh(mesh)
    bm.free()

    obj = create_mesh_object("TR205_Body", mesh, mats["pearl_white"], parent)
    sub = obj.modifiers.new("Subsurf", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 2
    return obj


def build_recessed_speaker_grille(mats, parent) -> bpy.types.Object:
    """Recessed curved deep titanium-gunmetal speaker grille meeting Tail_D_Cap flush at z=6.96!
    Wraps across both sides (behind the 45° white diagonal shell cut) and the entire back,
    with 1:1 arc-length cylindrical UV coordinates so every micro-perforation is a razor-sharp circle!
    """
    seg_z = 24
    seg_a = 80
    gz0 = 4.86   # Tucks cleanly 1.8mm behind white U-arch bottom (5.04) -> zero gaps!
    gz1 = 6.96   # Meets Tail_D_Cap outer wall flush edge-to-edge with ZERO step or overlap!
    half_span = 2.15  # Extends cleanly into front-left & front-right white cheeks behind the 45° diagonal cut!
    recess = 0.036    # Clean physical recess inside white shell outer wall -> ZERO Z-fighting!

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")

    z_mid = (gz0 + gz1) * 0.5
    mid_pts = []
    for ia in range(seg_a + 1):
        a = math.pi * 0.5 + lerp(-half_span, half_span, ia / seg_a)
        x, y = sample_body_point(z_mid, a, inset=recess)
        mid_pts.append((x, y))
    cum_len = [0.0]
    for i in range(1, len(mid_pts)):
        cum_len.append(cum_len[-1] + math.hypot(mid_pts[i][0] - mid_pts[i - 1][0], mid_pts[i][1] - mid_pts[i - 1][1]))
    total_arc = max(1e-5, cum_len[-1])
    u_arc = [L / total_arc for L in cum_len]

    # Exact top boundary profile matching Tail_D_Cap's z_join ring (hw=1.434, fy=0.614, by=0.644)
    g_rings = []
    for iz in range(seg_z + 1):
        v = iz / seg_z
        z = lerp(gz0, gz1, v)
        blend_top = smoothstep(6.50, gz1, z)
        ring = []
        for ia in range(seg_a + 1):
            a = math.pi * 0.5 + lerp(-half_span, half_span, ia / seg_a)
            bx, by = sample_body_point(z, a, inset=recess)
            dx, dy = sample_d_cap_xy(a, 1.434, 0.614, 0.644)
            x = lerp(bx, dx, blend_top)
            y = lerp(by, dy, blend_top)
            ring.append(bm.verts.new((x, y, z)))
        g_rings.append(ring)

    for iz in range(seg_z):
        v0 = iz / seg_z
        v1 = (iz + 1) / seg_z
        for ia in range(seg_a):
            u0 = u_arc[ia]
            u1 = u_arc[ia + 1]
            f = bm.faces.new((
                g_rings[iz][ia + 1],
                g_rings[iz][ia],
                g_rings[iz + 1][ia],
                g_rings[iz + 1][ia + 1],
            ))
            for loop, uv in zip(f.loops, [(u1, v0), (u0, v0), (u0, v1), (u1, v1)]):
                loop[uv_layer].uv = uv

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new("Tail_SpeakerGrille_Mesh")
    bm.to_mesh(mesh)
    bm.free()

    return create_mesh_object("Tail_SpeakerGrille", mesh, mats["speaker_grille"], parent)


def build_d_cap_and_3d_usbc(mats, parent):
    """D-shaped deep titanium-gunmetal anodized aluminum top cap seamlessly flush with Tail_SpeakerGrille
    at z=6.96 (only ~1.8mm sleek top rim protruding above white front shell, matching ed73e536.jpg & 8c5180ea.jpg!),
    with TRUE 3D recessed stadium USB-C cavity & centered tongue!
    """
    seg_r = 96
    z_base = 6.66       # Hidden interior base tucked cleanly inside white front shell & speaker grille
    z_join = 6.96       # EXACT flush join plane with top of Tail_SpeakerGrille (hw=1.434, fy=0.614, by=0.644)
    z_shoulder = 7.03   # Sleek ~1.8mm total exposed gunmetal lid above white front wall (matches ed73e536.jpg!)
    z_top = 7.14        # Flat top deck with recessed USB-C
    z_cavity_bot = 6.71

    hw_join, fy_join, by_join = 1.434, 0.614, 0.644
    hw_top, fy_top, by_top = 1.372, 0.568, 0.594

    port_w = 0.94
    port_h = 0.35
    lip_w = port_w + 0.075
    lip_h = port_h + 0.075

    bm = bmesh.new()

    def make_d_ring(z_val: float, hw: float, fy: float, by: float):
        pts = []
        for ir in range(seg_r):
            a = (ir / seg_r) * math.tau
            x, y = sample_d_cap_xy(a, hw, fy, by)
            pts.append(bm.verts.new((x, y, z_val)))
        return pts

    def make_stadium_ring(z_val: float, w: float, h: float):
        pts = []
        for ir in range(seg_r):
            a = (ir / seg_r) * math.tau
            x, y = sample_stadium_xy(a, w, h)
            pts.append(bm.verts.new((x, y, z_val)))
        return pts

    # Below z_join (6.66..6.96), tuck interior base slightly inward so it NEVER pokes through speaker grille or white shell!
    r_base = []
    for ir in range(seg_r):
        a = (ir / seg_r) * math.tau
        tuck = 0.945
        x, y = sample_d_cap_xy(a, hw_join * tuck, fy_join * tuck, by_join * tuck)
        r_base.append(bm.verts.new((x, y, z_base)))

    r_join = make_d_ring(z_join, hw_join, fy_join, by_join)
    r_mid = make_d_ring(z_shoulder, hw_join, fy_join, by_join)
    r_ch1 = make_d_ring(lerp(z_shoulder, z_top, 0.55), lerp(hw_join, hw_top, 0.42), lerp(fy_join, fy_top, 0.42), lerp(by_join, by_top, 0.42))
    r_top_out = make_d_ring(z_top, hw_top, fy_top, by_top)

    r_deck_mid = [
        bm.verts.new((
            lerp(r_top_out[ir].co.x, sample_stadium_xy((ir / seg_r) * math.tau, lip_w, lip_h)[0], 0.52),
            lerp(r_top_out[ir].co.y, sample_stadium_xy((ir / seg_r) * math.tau, lip_w, lip_h)[1], 0.52),
            z_top,
        ))
        for ir in range(seg_r)
    ]
    r_port_lip_out = make_stadium_ring(z_top, lip_w, lip_h)
    r_port_lip_in = make_stadium_ring(z_top - 0.028, port_w, port_h)
    r_sleeve_top = make_stadium_ring(z_top - 0.042, port_w, port_h)
    r_sleeve_bot = make_stadium_ring(z_cavity_bot, port_w * 0.98, port_h * 0.98)

    ring_chain = [
        (r_base, r_join, 0),
        (r_join, r_mid, 0),
        (r_mid, r_ch1, 0),
        (r_ch1, r_top_out, 0),
        (r_top_out, r_deck_mid, 0),
        (r_deck_mid, r_port_lip_out, 0),
        (r_port_lip_out, r_port_lip_in, 0),
        (r_port_lip_in, r_sleeve_top, 1),
        (r_sleeve_top, r_sleeve_bot, 1),
    ]

    for ring_a, ring_b, mat_idx in ring_chain:
        for ir in range(seg_r):
            ir_n = (ir + 1) % seg_r
            f = bm.faces.new((ring_a[ir], ring_a[ir_n], ring_b[ir_n], ring_b[ir]))
            f.material_index = mat_idx

    cav_center = bm.verts.new((0.0, 0.0, z_cavity_bot))
    for ir in range(seg_r):
        ir_n = (ir + 1) % seg_r
        f = bm.faces.new((r_sleeve_bot[ir], r_sleeve_bot[ir_n], cav_center))
        f.material_index = 2

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new("Tail_D_Cap_Mesh")
    bm.to_mesh(mesh)
    bm.free()

    cap_obj = bpy.data.objects.new("Tail_D_Cap", mesh)
    bpy.context.collection.objects.link(cap_obj)
    cap_obj.data.materials.append(mats["silver_cap"])
    cap_obj.data.materials.append(mats["usbc_sleeve"])
    cap_obj.data.materials.append(mats["usbc_cavity"])
    cap_obj.parent = parent
    for p in cap_obj.data.polygons:
        p.use_smooth = True

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 6.88))
    tongue = bpy.context.active_object
    tongue.name = "Tail_USBC_Tongue"
    tongue.scale = (0.68, 0.056, 0.34)
    tongue.data.materials.append(mats["usbc_tongue"])
    tongue.parent = parent
    bev = tongue.modifiers.new("Bevel", "BEVEL")
    bev.width = 0.014
    bev.segments = 3
    for p in tongue.data.polygons:
        p.use_smooth = True

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 7.032))
    pins = bpy.context.active_object
    pins.name = "Tail_USBC_Contacts"
    pins.scale = (0.62, 0.062, 0.032)
    pins.data.materials.append(mats["usbc_pins"])
    pins.parent = parent

    return cap_obj


def build_rounded_plate(
    name: str,
    width_x: float,
    height_z: float,
    thickness_y: float,
    corner_r: float,
    mat,
    parent,
    bevel_w: float = 0.015,
    bevel_seg: int = 4,
) -> bpy.types.Object:
    hw = width_x / 2.0
    hh = height_z / 2.0
    r = min(corner_r, hw * 0.95, hh * 0.95)
    arc_steps = 10

    pts = []
    corners = [
        (hw - r, hh - r, 0.0, math.pi * 0.5),
        (-hw + r, hh - r, math.pi * 0.5, math.pi),
        (-hw + r, -hh + r, math.pi, math.pi * 1.5),
        (hw - r, -hh + r, math.pi * 1.5, math.tau),
    ]
    for cx, cz, a0, a1 in corners:
        for i in range(arc_steps + 1):
            a = lerp(a0, a1, i / arc_steps)
            pts.append((cx + r * math.cos(a), cz + r * math.sin(a)))

    bm = bmesh.new()
    front_v = [bm.verts.new((px, -thickness_y, pz)) for px, pz in pts]
    back_v = [bm.verts.new((px, 0.0, pz)) for px, pz in pts]
    bm.faces.new(front_v)
    bm.faces.new(list(reversed(back_v)))
    n = len(pts)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((back_v[i], back_v[j], front_v[j], front_v[i]))
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

    mesh = bpy.data.meshes.new(f"{name}_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = create_mesh_object(name, mesh, mat, parent)
    if bevel_w > 0:
        bev = obj.modifiers.new("Bevel", "BEVEL")
        bev.width = bevel_w
        bev.segments = bevel_seg
        bev.limit_method = "ANGLE"
    return obj


def build_front_faceplate_and_screen(mats, parent):
    """Strictly flush inlaid front acrylic faceplate + piano-black glass bezel + 1.9\" OLED screen.
    Front surface sits within 0.003-0.006 of the body's y=-0.710 flat front plane (ZERO floating slab
    or protrusion from side view — fixing #208!), with back faces sunk cleanly inside the shell.
    """
    seam = build_rounded_plate("Front_PartingSeam", 2.40, 6.62, 0.0365, 0.32, mats["dark_seam"], parent, bevel_w=0.0)
    seam.location = (0.0, -0.675, 2.74)  # Front face at y = -0.7115 (flush hairline seam)

    plate = build_rounded_plate("Front_WhiteFaceplate", 2.35, 6.57, 0.043, 0.30, mats["white_acrylic"], parent, bevel_w=0.005, bevel_seg=3)
    plate.location = (0.0, -0.670, 2.74)  # Front face at y = -0.7130 (+0.003 proud, back sunk inside body!)

    bezel = build_rounded_plate("Front_ScreenBlackBezel", 2.16, 4.40, 0.0245, 0.09, mats["black_bezel"], parent, bevel_w=0.003, bevel_seg=2)
    bezel.location = (0.0, -0.690, 3.24)  # Front glass at y = -0.7145 (+0.0045 proud!)

    sw, sh = 2.05, 4.16
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    v0 = bm.verts.new((-sw / 2, 0.0, -sh / 2))
    v1 = bm.verts.new((sw / 2, 0.0, -sh / 2))
    v2 = bm.verts.new((sw / 2, 0.0, sh / 2))
    v3 = bm.verts.new((-sw / 2, 0.0, sh / 2))
    f = bm.faces.new((v0, v1, v2, v3))
    for loop, uv in zip(f.loops, [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]):
        loop[uv_layer].uv = uv
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new("Front_ScreenOLED_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    screen = create_mesh_object("Front_ScreenOLED", mesh, mats["screen_oled"], parent)
    screen.location = (0.0, -0.7162, 3.24)  # Flush OLED plane (+0.0062 proud of body, zero Z-fighting!)
    return screen


def build_side_button(
    name: str,
    z_pos: float,
    length_z: float,
    width_y: float,
    protrude_x: float,
    mat_cap,
    mat_seam,
    parent,
    tilt_y: float = 0.0,
    dash_mat=None,
):
    hw, _, _ = sample_body_profile(z_pos)
    anchor_grp = bpy.data.objects.new(f"{name}_Grp", None)
    bpy.context.collection.objects.link(anchor_grp)
    anchor_grp.parent = parent
    anchor_grp.location = (hw - 0.035, 0.04, z_pos)
    anchor_grp.rotation_euler = Euler((0.0, tilt_y, 0.0), "XYZ")

    slot = build_rounded_plate(f"{name}_Slot", width_y + 0.075, length_z + 0.075, 0.06, (width_y + 0.075) * 0.48, mat_seam, anchor_grp, bevel_w=0.0)
    slot.rotation_euler = Euler((0.0, 0.0, math.pi * 0.5), "XYZ")
    slot.location = (0.01, 0.0, 0.0)

    cap = build_rounded_plate(name, width_y, length_z, protrude_x + 0.05, width_y * 0.48, mat_cap, anchor_grp, bevel_w=0.032, bevel_seg=5)
    cap.rotation_euler = Euler((0.0, 0.0, math.pi * 0.5), "XYZ")
    cap.location = (0.0, 0.0, 0.0)

    if dash_mat is not None:
        dash = build_rounded_plate(f"{name}_Dash", 0.044, 0.38, 0.014, 0.020, dash_mat, anchor_grp, bevel_w=0.004, bevel_seg=2)
        dash.rotation_euler = Euler((0.0, 0.0, math.pi * 0.5), "XYZ")
        dash.location = (protrude_x + 0.044, 0.0, 0.0)

    return anchor_grp


def build_back_decal_patch(mats, parent):
    """Conformal curved silkscreen + embossed Teemo decal patch hugging +Y back shell cleanly below U-arch."""
    seg_z = 28
    seg_x = 24
    z0, z1 = -2.05, 4.68
    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("UVMap")
    grid = []
    for iz in range(seg_z + 1):
        v = iz / seg_z
        z = lerp(z0, z1, v)
        row = []
        for ix in range(seg_x + 1):
            u = ix / seg_x
            a = math.pi * 0.5 + lerp(-0.56, 0.56, u)
            x, y = sample_body_point(z, a, inset=0.0)
            row.append(bm.verts.new((x, y + 0.012, z)))
        grid.append(row)

    for iz in range(seg_z):
        v0, v1 = iz / seg_z, (iz + 1) / seg_z
        for ix in range(seg_x):
            u0, u1 = ix / seg_x, (ix + 1) / seg_x
            f = bm.faces.new((grid[iz][ix], grid[iz][ix + 1], grid[iz + 1][ix + 1], grid[iz + 1][ix]))
            for loop, uv in zip(f.loops, [(u0, v0), (u1, v0), (u1, v1), (u0, v1)]):
                loop[uv_layer].uv = uv

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new("Back_DecalPatch_Mesh")
    bm.to_mesh(mesh)
    bm.free()
    return create_mesh_object("Back_DecalPatch", mesh, mats["back_decal"], parent)


def build_optical_scan_tip(mats, parent):
    """v3 Precision Scan Tip — 1:1 faithful to all 4 macro hardware photos:
    - Compact trapezoidal smoked polycarbonate hood (exposed height = 1.20 / root width 1.98 = 0.606x!)
    - Asymmetric ~33° side chisel profile: front (-Y) almost straight, back (+Y) cleanly beveled at ~33°
    - Open optical window mouth at bottom (-Z): centered black-rimmed OV7251 circular macro lens,
      flanked left & right by dual ceramic-framed bright warm-yellow rectangular SMD LEDs
    - Twin frosted light-grey tapered pressure rails hugging inside walls, angled inward toward tip
      and protruding ~1.0mm (0.10 units) past the smoked hood mouth
    - Crisp centered vertical silver-white aiming lines on BOTH front and back smoked walls!
    """
    z_root = -5.24     # Tucks 0.4mm smoothly into white body collar (-5.28)
    z_mouth = -6.48    # Exposed height = 1.20 units (0.606x of 1.98 root width!)

    # ------------------------------------------------------------------
    # 1. Internal Matte-Black Optical Plate + Centered Circular OV7251 Lens
    #    + Left/Right Ceramic-Framed Bright Yellow SMD LEDs (Photo 2!)
    # ------------------------------------------------------------------
    # Optical floor plate seated inside upper half of the compact hood
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -0.05, -5.42))
    chamber = bpy.context.active_object
    chamber.name = "Tip_OpticalChamber"
    chamber.scale = (1.42, 0.58, 0.34)
    chamber.data.materials.append(mats["optical_black"])
    chamber.parent = parent

    # Centered black anodized circular OV7251 macro lens barrel (dead-center in swept tip mouth y=-0.215!)
    bpy.ops.mesh.primitive_cylinder_add(vertices=40, radius=0.22, depth=0.14, location=(0.0, -0.215, -5.62))
    barrel = bpy.context.active_object
    barrel.name = "Tip_OV7251_Barrel"
    barrel.data.materials.append(mats["lens_alu"])
    barrel.parent = parent
    for p in barrel.data.polygons:
        p.use_smooth = True

    # Recessed dark circular inner lens recess ring
    bpy.ops.mesh.primitive_cylinder_add(vertices=36, radius=0.165, depth=0.15, location=(0.0, -0.215, -5.63))
    inner_ring = bpy.context.active_object
    inner_ring.name = "Tip_OV7251_Inner"
    inner_ring.data.materials.append(mats["optical_black"])
    inner_ring.parent = parent
    for p in inner_ring.data.polygons:
        p.use_smooth = True

    # Glossy multi-coated spherical optical glass pupil centered in barrel
    bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=18, radius=0.135, location=(0.0, -0.215, -5.67))
    lens = bpy.context.active_object
    lens.name = "Tip_OV7251_Lens"
    lens.scale = (1.0, 1.0, 0.42)
    lens.data.materials.append(mats["sapphire_lens"])
    lens.parent = parent
    for p in lens.data.polygons:
        p.use_smooth = True

    # Dual Left & Right Rectangular SMD LED Packages (white ceramic frame + bright yellow phosphor die!)
    for idx, lx in enumerate((-0.37, 0.37)):
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(lx, -0.215, -5.61))
        housing = bpy.context.active_object
        housing.name = f"Tip_SMD_Housing_{idx}"
        housing.scale = (0.24, 0.21, 0.08)
        housing.data.materials.append(mats["smd_housing"])
        housing.parent = parent

        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(lx, -0.215, -5.652))
        led = bpy.context.active_object
        led.name = f"Tip_SMD_LED_{idx}"
        led.scale = (0.18, 0.16, 0.025)
        led.data.materials.append(mats["tip_led"])
        led.parent = parent

    # Internal real Cycles Area light + Pen-Mouse point light inside optical cavity
    led_ldata = bpy.data.lights.new("Tip_LED_Light", type="AREA")
    led_ldata.shape = "RECTANGLE"
    led_ldata.size = 0.96
    led_ldata.size_y = 0.28
    led_ldata.energy = 0.85
    led_ldata.color = (1.0, 0.88, 0.36)
    led_lobj = bpy.data.objects.new("Tip_LED_Light", led_ldata)
    bpy.context.collection.objects.link(led_lobj)
    led_lobj.location = (0.0, -0.215, -5.72)
    led_lobj.rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    led_lobj.parent = parent

    led_p_data = bpy.data.lights.new("Tip_LED_GlowPt", type="POINT")
    led_p_data.shadow_soft_size = 0.28
    led_p_data.energy = 0.0
    led_p_data.color = (0.0, 0.72, 1.0)
    led_p_obj = bpy.data.objects.new("Tip_LED_GlowPt", led_p_data)
    bpy.context.collection.objects.link(led_p_obj)
    led_p_obj.location = (0.0, -0.22, -6.18)
    led_p_obj.parent = led_lobj

    # ------------------------------------------------------------------
    # 2. Twin Tapered Frosted Light-Grey Trigger Guide Rails (Photos 1, 2, 3, 4!)
    #    Angled cleanly inward from root (x=±0.72) to tip (x=±0.56), aligned with
    #    the continuous convex front sweep + back chisel and protruding ~1.0mm past z_mouth!
    # ------------------------------------------------------------------
    def build_tapered_rail(side: float, name: str):
        z_r_top = -5.32
        z_r_tip = -6.58  # Protrudes exactly 0.10 units (~1.0 mm) past z_mouth (-6.48)!
        steps = 16
        bm = bmesh.new()
        sec_rings = []
        for i in range(steps + 1):
            t = i / steps  # 0 at root, 1 at protruding tip
            z = lerp(z_r_top, z_r_tip, t)
            # Inward trapezoid angle matching Photo 4!
            xc = side * lerp(0.71, 0.56, t)
            # Width tapers smoothly from broader base (0.23) to sleek rounded tip (0.13)
            rw = lerp(0.115, 0.062, t)
            # Follows the swept hood cavity seamlessly from root to tip
            y_back = lerp(0.36, -0.07, t)
            y_front = lerp(0.06, -0.23, t)
            # Round off the protruding nose slightly in final 14%
            if t > 0.86:
                rt = smoothstep(0.86, 1.0, t)
                nose_shrink = math.sqrt(max(0.12, 1.0 - 0.78 * rt * rt))
                rw *= nose_shrink
                ymid = (y_back + y_front) * 0.5
                half_y = (y_back - y_front) * 0.5 * nose_shrink
                y_back = ymid + half_y
                y_front = ymid - half_y

            # 8-point rounded rectangular rail cross-section
            pts = [
                (xc - rw * 0.75, y_front),
                (xc + rw * 0.75, y_front),
                (xc + rw, lerp(y_front, y_back, 0.25)),
                (xc + rw, lerp(y_front, y_back, 0.75)),
                (xc + rw * 0.75, y_back),
                (xc - rw * 0.75, y_back),
                (xc - rw, lerp(y_front, y_back, 0.75)),
                (xc - rw, lerp(y_front, y_back, 0.25)),
            ]
            sec_rings.append([bm.verts.new((px, py, z)) for px, py in pts])

        for i in range(steps):
            for j in range(8):
                jn = (j + 1) % 8
                bm.faces.new((sec_rings[i][j], sec_rings[i][jn], sec_rings[i + 1][jn], sec_rings[i + 1][j]))
        bm.faces.new(list(reversed(sec_rings[0])))
        bm.faces.new(sec_rings[-1])
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        mesh = bpy.data.meshes.new(f"{name}_Mesh")
        bm.to_mesh(mesh)
        bm.free()
        obj = create_mesh_object(name, mesh, mats["white_prong"], parent)
        sub = obj.modifiers.new("Subsurf", "SUBSURF")
        sub.levels = 1
        sub.render_levels = 1
        return obj

    build_tapered_rail(-1.0, "Tip_WhiteProng_0")
    build_tapered_rail(1.0, "Tip_WhiteProng_1")

    # ------------------------------------------------------------------
    # 3. Compact Asymmetric Smoked Polycarbonate Hood (v5 — matches real side photo 521f0a21.jpg!)
    #    Front (-Y) continues the exact convex tangent sweep (-0.495 -> -0.345);
    #    Back (+Y) cleanly chisels forward from +0.468 down to -0.080!
    # ------------------------------------------------------------------
    seg_z = 22
    seg_r = 64
    bm = bmesh.new()
    rings = []
    for iz in range(seg_z + 1):
        v = iz / seg_z  # 0 at white collar root, 1 at tip mouth
        z = lerp(z_root, z_mouth, v)
        # Trapezoidal front/back width taper (1.98 -> 1.44 matching Photo 3!)
        hw = lerp(0.99, 0.72, v)
        # Front (-Y) continues smooth gentle downward convex sweep from white body (-0.495 -> -0.345)
        y_front = lerp(-0.495, -0.345, v ** 1.08)
        # Back (+Y) slices forward cleanly from slim lower arc collar (+0.468 -> -0.080)
        y_back = lerp(0.468, -0.080, v)
        y_center = (y_front + y_back) * 0.5
        y_half = (y_back - y_front) * 0.5

        ring = []
        for ir in range(seg_r):
            a = (ir / seg_r) * math.tau
            ca, sa = math.cos(a), math.sin(a)
            # Crisp rounded-rectangle optical window cross-section (Photo 2!)
            p = lerp(3.4, 4.4, v)
            inv_p = 2.0 / p
            x = math.copysign(abs(ca) ** inv_p, ca) * hw
            y = y_center + math.copysign(abs(sa) ** inv_p, sa) * y_half
            ring.append(bm.verts.new((x, y, z)))
        rings.append(ring)

    for iz in range(seg_z):
        for ir in range(seg_r):
            ir_n = (ir + 1) % seg_r
            bm.faces.new((rings[iz][ir], rings[iz][ir_n], rings[iz + 1][ir_n], rings[iz + 1][ir]))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    h_mesh = bpy.data.meshes.new("Tip_SmokedHood_Mesh")
    bm.to_mesh(h_mesh)
    bm.free()
    hood = create_mesh_object("Tip_SmokedHood", h_mesh, mats["smoked_hood"], parent)
    sol = hood.modifiers.new("Solidify", "SOLIDIFY")
    sol.thickness = 0.085
    sol.offset = -1.0
    bev = hood.modifiers.new("Bevel", "BEVEL")
    bev.width = 0.015
    bev.segments = 3

    # ------------------------------------------------------------------
    # 4. Crisp Centered Thin Silver-White Aiming Crosshair Lines on BOTH Front & Back
    #    Aligned 100% flush with the v5 swept front (-0.495->-0.345) & back (+0.468->-0.080) walls!
    # ------------------------------------------------------------------
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, -0.378, -6.26))
    aim_front = bpy.context.active_object
    aim_front.name = "Tip_AimingCrosshair_Front"
    aim_front.scale = (0.024, 0.010, 0.40)
    aim_front.rotation_euler = Euler((0.128, 0.0, 0.0), "XYZ")
    aim_front.data.materials.append(mats["aim_line"])
    aim_front.parent = parent

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.013, -6.28))
    aim_back = bpy.context.active_object
    aim_back.name = "Tip_AimingCrosshair_Back"
    aim_back.scale = (0.024, 0.010, 0.36)
    aim_back.rotation_euler = Euler((-0.419, 0.0, 0.0), "XYZ")
    aim_back.data.materials.append(mats["aim_line"])
    aim_back.parent = parent

    return led_lobj


# ---------------------------------------------------------------------------
# Studio Softbox Commercial Photography Lighting Rig
# ---------------------------------------------------------------------------
def build_studio_lights():
    rig = bpy.data.objects.new("StudioLights", None)
    bpy.context.collection.objects.link(rig)

    def add_area(name, loc, target, energy, color, sx, sy, spread_deg=85):
        ldata = bpy.data.lights.new(name, type="AREA")
        ldata.shape = "RECTANGLE"
        ldata.size = sx
        ldata.size_y = sy
        ldata.energy = energy
        ldata.color = color
        try:
            ldata.spread = math.radians(spread_deg)
        except Exception:
            pass
        obj = bpy.data.objects.new(name, ldata)
        bpy.context.collection.objects.link(obj)
        obj.location = Vector(loc)
        obj.rotation_euler = (Vector(target) - obj.location).to_track_quat("-Z", "Y").to_euler()
        obj.parent = rig
        return obj

    add_area("Key_Softbox", (-11.5, -13.0, 7.5), (0.0, 0.0, 0.0), 1150.0, (1.0, 0.985, 0.96), 8.0, 22.0, 78)
    add_area("Rim_CoolStrip", (11.5, 8.5, 4.5), (0.0, 0.0, 1.5), 1480.0, (0.86, 0.94, 1.0), 6.0, 24.0, 72)
    add_area("Rim_LeftStrip", (-10.5, 9.5, 1.5), (0.0, 0.0, 1.0), 1080.0, (0.94, 0.96, 1.0), 5.5, 22.0, 74)
    add_area("Fill_FrontRight", (10.0, -10.5, -2.5), (0.0, 0.0, -0.5), 420.0, (0.96, 0.97, 1.0), 10.0, 18.0, 95)
    # Dedicated soft overhead key sculpting the matte silver D-cap & recessed USB-C cavity!
    add_area("Top_SilverKey", (-2.2, -4.5, 16.0), (0.0, 0.0, 7.0), 920.0, (0.98, 0.99, 1.0), 8.5, 8.5, 68)
    add_area("Top_BackEdge", (4.0, 7.5, 14.5), (0.0, 0.0, 6.2), 640.0, (0.90, 0.94, 1.0), 6.0, 8.0, 72)
    add_area("Under_TipAccent", (-3.5, -6.5, -12.5), (0.0, 0.0, -6.2), 260.0, (0.85, 0.93, 1.0), 6.0, 6.0, 80)
    return rig


# ---------------------------------------------------------------------------
# Camera Framing, Mode Switching & Export
# ---------------------------------------------------------------------------
def aim_camera(cam_obj, loc, target, lens_mm=65.0):
    cam_obj.location = Vector(loc)
    cam_obj.rotation_euler = (Vector(target) - cam_obj.location).to_track_quat("-Z", "Y").to_euler()
    cam_obj.data.lens = lens_mm
    cam_obj.data.clip_start = 0.1
    cam_obj.data.clip_end = 200.0
    bpy.context.view_layer.update()


def set_wand_mode_visuals(mats, led_light_obj, is_mouse: bool):
    screen_mat = mats["screen_oled"]
    tex_node = screen_mat.node_tree.nodes["ScreenTexNode"]
    tex_file = "screen_mouse.png" if is_mouse else "screen_default.png"
    tex_node.image = load_image_packed(os.path.join(TEX_DIR, tex_file), "sRGB")

    led_bsdf = mats["tip_led"].node_tree.nodes["Principled BSDF"]
    lens_bsdf = mats["sapphire_lens"].node_tree.nodes["Principled BSDF"]
    glow_pt = bpy.data.objects.get("Tip_LED_GlowPt")
    if is_mouse:
        led_bsdf.inputs["Base Color"].default_value = (0.72, 0.96, 1.0, 1.0)
        led_bsdf.inputs["Emission Color"].default_value = (0.06, 0.78, 1.0, 1.0)
        led_bsdf.inputs["Emission Strength"].default_value = 65.0
        lens_bsdf.inputs["Emission Color"].default_value = (0.0, 0.74, 1.0, 1.0)
        lens_bsdf.inputs["Emission Strength"].default_value = 7.5
        led_light_obj.data.color = (0.08, 0.78, 1.0)
        led_light_obj.data.energy = 68.0
        if glow_pt:
            glow_pt.data.energy = 42.0
    else:
        led_bsdf.inputs["Base Color"].default_value = (0.98, 0.78, 0.06, 1.0)
        led_bsdf.inputs["Emission Color"].default_value = (1.0, 0.76, 0.04, 1.0)
        led_bsdf.inputs["Emission Strength"].default_value = 1.45
        lens_bsdf.inputs["Base Color"].default_value = (0.010, 0.018, 0.032, 1.0)
        lens_bsdf.inputs["Emission Color"].default_value = (0.0, 0.35, 0.85, 1.0)
        lens_bsdf.inputs["Emission Strength"].default_value = 0.04
        led_light_obj.data.color = (1.0, 0.85, 0.32)
        led_light_obj.data.energy = 0.65
        if glow_pt:
            glow_pt.data.energy = 0.0


def project_anchors(scene, cam_obj, anchor_positions: dict):
    out = {}
    for key, pos in anchor_positions.items():
        co = world_to_camera_view(scene, cam_obj, Vector(pos))
        out[key] = {
            "x": round(float(co.x), 5),
            "y": round(float(1.0 - co.y), 5),
            "z": round(float(co.z), 4),
        }
    return out


def export_glb_clean(wand_root, mats, led_light_obj):
    """Exports razor-clean tr205_blender.glb into agy-plugin/blender/ (preserving 100% crisp
    U-arch topology, high-contrast circular speaker holes + tangent normal map, and 3D USB-C D-cap!).
    NEVER decimates the U-arch body or speaker grille!
    """
    set_wand_mode_visuals(mats, led_light_obj, is_mouse=False)

    saved_subsurf = []
    for obj in bpy.data.objects:
        if obj.type == "MESH":
            for mod in obj.modifiers:
                if mod.type == "SUBSURF":
                    saved_subsurf.append((mod, mod.levels, mod.render_levels))
                    mod.levels = 0
                    mod.render_levels = 0

    # Use crisp 1024x512 GLB textures for speaker grille (color + true normal map!) & compact screen/decal
    saved_imgs = []
    swaps = [
        ("screen_oled", "ScreenTexNode", "screen_default_512.png", "sRGB"),
        ("speaker_grille", "SpkColorTex", "speaker_color_glb.png", "sRGB"),
        ("speaker_grille", "SpkNormalTex", "speaker_normal_glb.png", "Non-Color"),
        ("back_decal", "BackDecalColor", "back_decal_color_512.png", "sRGB"),
    ]
    for mk, node_name, fname, cspace in swaps:
        node = mats[mk].node_tree.nodes.get(node_name)
        if node and node.type == "TEX_IMAGE":
            saved_imgs.append((node, node.image))
            node.image = load_image_packed(os.path.join(TEX_DIR, fname), cspace)

    # Disconnect heavy 2K bump/rough images only where not needed in GLB (KEEP speaker Normal Map!)
    saved_links = []
    for mk, sock_names in [
        ("speaker_grille", ("Roughness",)),
        ("back_decal", ("Normal",)),
    ]:
        nt = mats[mk].node_tree
        for link in list(nt.links):
            if link.to_socket.name in sock_names:
                saved_links.append((nt, link.from_socket, link.to_socket))
                nt.links.remove(link)

    bpy.ops.object.select_all(action="DESELECT")
    wand_root.select_set(True)
    for obj in bpy.data.objects:
        if (obj.parent == wand_root or (obj.parent and obj.parent.parent == wand_root)) and obj.type in ("MESH", "EMPTY"):
            obj.select_set(True)

    glb_path = os.path.join(SCRIPT_DIR, "tr205_blender.glb")
    bpy.ops.export_scene.gltf(
        filepath=glb_path,
        export_format="GLB",
        use_selection=True,
        export_apply=True,
        export_materials="EXPORT",
        export_texcoords=True,
        export_normals=True,
        export_tangents=True,
        export_image_format="WEBP",
        export_image_quality=85,
        export_draco_mesh_compression_enable=False,
        export_yup=True,
    )
    print(f"[blender v2] Exported clean GLB -> {glb_path} ({os.path.getsize(glb_path) / 1024:.1f} KB)")

    for nt, fs, ts in saved_links:
        nt.links.new(fs, ts)
    for node, orig_img in saved_imgs:
        node.image = orig_img
    for mod, lv, rlv in saved_subsurf:
        mod.levels = lv
        mod.render_levels = rlv


def main():
    reset_scene()
    scene = bpy.context.scene
    mats = make_materials()

    wand_root = bpy.data.objects.new("Teemo_TR205_Wand", None)
    bpy.context.collection.objects.link(wand_root)

    # Build v2 high-precision CAD/SubD assembly
    build_lofted_body_with_smooth_u_arch(mats, wand_root)
    build_recessed_speaker_grille(mats, wand_root)
    build_d_cap_and_3d_usbc(mats, wand_root)
    build_front_faceplate_and_screen(mats, wand_root)
    build_side_button("Btn_VolUp", 4.18, 1.24, 0.34, 0.088, mats["vol_button"], mats["dark_seam"], wand_root, dash_mat=mats["dash_blue"])
    build_side_button("Btn_VolDown", 2.74, 1.24, 0.34, 0.088, mats["vol_button"], mats["dark_seam"], wand_root, dash_mat=mats["dash_coral"])
    build_side_button("Btn_PowerRed", -0.56, 1.08, 0.31, 0.095, mats["power_red"], mats["dark_seam"], wand_root, tilt_y=0.092)
    build_back_decal_patch(mats, wand_root)
    led_light_obj = build_optical_scan_tip(mats, wand_root)

    # Named 3D anchors (exported inside GLB too)
    hw_vu, _, _ = sample_body_profile(4.18)
    hw_vd, _, _ = sample_body_profile(2.74)
    hw_pw, _, _ = sample_body_profile(-0.56)
    anchor_positions = {
        "vol_up": (hw_vu + 0.09, 0.04, 4.18),
        "vol_down": (hw_vd + 0.09, 0.04, 2.74),
        "power": (hw_pw + 0.09, 0.04, -0.56),
        "screen_touch": (-0.98, -0.717, 3.24),
        "tip_trigger": (-0.58, -0.10, -6.34),
        "optical_sensor": (0.02, -0.39, -5.88),
    }
    for key, pos in anchor_positions.items():
        emp = bpy.data.objects.new(f"Anchor_{key}", None)
        bpy.context.collection.objects.link(emp)
        emp.location = Vector(pos)
        emp.parent = wand_root

    screen_corners = {
        "screen_tl": (-1.025, -0.717, 3.24 + 2.08),
        "screen_tr": (1.025, -0.717, 3.24 + 2.08),
        "screen_bl": (-1.025, -0.717, 3.24 - 2.08),
        "screen_br": (1.025, -0.717, 3.24 - 2.08),
    }

    build_studio_lights()

    cam_data = bpy.data.cameras.new("StudioCam")
    cam_obj = bpy.data.objects.new("StudioCam", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    blend_path = os.path.join(SCRIPT_DIR, "tr205_wand.blend")
    bpy.ops.wm.save_as_mainfile(filepath=blend_path)
    print(f"[blender v2] Saved master project -> {blend_path}")

    export_glb_clean(wand_root, mats, led_light_obj)

    views = [
        ("front", "view1_front.png", (5.4, -29.0, 1.4), (0.0, 0.0, 0.15), 64.0, False),
        ("front_mouse", "view1_front_mouse.png", (5.4, -29.0, 1.4), (0.0, 0.0, 0.15), 64.0, True),
        ("side_keys", "view2_side_vol.png", (28.8, -4.5, 0.6), (0.0, 0.0, 0.15), 65.0, False),
        ("rear_port", "view3_back_speaker.png", (16.2, 24.4, 4.2), (0.0, 0.0, 0.30), 64.0, False),
        ("rear_closeup", "view3_back_closeup.png", (1.2, 11.4, 6.1), (0.0, 0.0, 5.25), 68.0, False),
        ("top_side_macro", "view3_top_side_macro.png", (10.6, 0.4, 5.8), (0.0, 0.0, 5.65), 70.0, False),
        ("top_45_macro", "view3_top_45_macro.png", (7.6, 8.2, 6.4), (0.0, 0.0, 5.60), 70.0, False),
        ("optical_tip", "view4_tip_macro.png", (-3.8, -11.2, -6.8), (0.0, 0.0, -5.40), 68.0, False),
        ("optical_tip_lit", "view4_tip_macro_lit.png", (-3.8, -11.2, -6.8), (0.0, 0.0, -5.40), 68.0, True),
        ("tip_back_macro", "view4_tip_back_macro.png", (2.4, 10.6, -6.6), (0.0, 0.0, -5.50), 70.0, False),
        ("tip_side_macro", "view4_tip_side_macro.png", (10.8, 0.6, -5.8), (0.0, 0.0, -5.60), 72.0, False),
        ("tip_bottom_macro", "view4_tip_bottom_macro.png", (0.0, 0.45, -12.8), (0.0, -0.14, -5.70), 82.0, False),
        ("top_usbc", "view5_top_usbc.png", (2.6, 4.4, 13.8), (0.0, 0.0, 6.85), 72.0, False),
        ("v5_side_profile", "v5_side_profile.png", (28.5, 0.0, 0.0), (0.0, 0.0, 0.15), 64.0, False),
        ("v5_front_dimple", "v5_front_dimple_macro.png", (-2.6, -11.4, -1.6), (0.0, -0.62, -2.38), 76.0, False),
        ("v5_back_chamfer", "v5_back_chamfer_macro.png", (-3.8, 12.2, -1.4), (0.0, 0.52, -2.75), 70.0, False),
        ("v5_lower_34", "v5_lower_34.png", (10.4, 8.8, -2.2), (0.0, 0.0, -3.15), 68.0, False),
    ]

    anchors_export = {}
    for vkey, fname, loc, target, lens_mm, is_mouse in views:
        set_wand_mode_visuals(mats, led_light_obj, is_mouse=is_mouse)
        aim_camera(cam_obj, loc, target, lens_mm)
        out_file = os.path.join(RENDER_DIR, fname)
        scene.render.filepath = out_file
        print(f"[blender v2] Rendering Cycles {vkey} -> {fname} ...")
        bpy.ops.render.render(write_still=True)

        if vkey in ("front", "side_keys", "rear_port", "optical_tip"):
            proj = project_anchors(scene, cam_obj, anchor_positions)
            if vkey == "front":
                proj.update(project_anchors(scene, cam_obj, screen_corners))
            anchors_export[vkey] = proj

    anchors_path = os.path.join(RENDER_DIR, "anchors.json")
    with open(anchors_path, "w", encoding="utf-8") as f:
        json.dump(anchors_export, f, indent=2)
    print(f"[blender v2] Wrote anchors -> {anchors_path}")


if __name__ == "__main__":
    main()
