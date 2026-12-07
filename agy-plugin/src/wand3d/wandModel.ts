/**
 * High-fidelity Three.js PBR 3D Model of the Sogou / Teemo Dictionary Pen S10 (TR205).
 * Faithfully modeled from real studio & macro hardware photographs:
 * - Sculpted matte pearl-white tapered shell with concave circular thumb dimple
 * - Flush white glass faceplate bezel + 1.9" live CanvasTexture touchscreen
 * - Right-side physical button cluster: Vol+ (white/blue dash), Vol- (white/coral dash), Crimson Power key
 * - Gunmetal anodized tail cap, curved micro-perforated rear speaker mesh, recessed USB-C port & mic holes
 * - Back shell authentic QR + embossed Teemo + TR205 spec markings
 * - Smoked translucent polycarbonate scan hood, front center aiming line, twin white spring-loaded trigger prongs
 * - Internal OV7251 optical lens + dual SMD fill LEDs + mode-reactive optical halo
 */

import * as THREE from "three";
import {
  createBackLabelTexture,
  createScreenCanvasController,
  createSpeakerMeshTextures,
  type ScreenCanvasController,
} from "./screenTexture.ts";
import type { WandButtonId, WandMode, WandTelemetry } from "./types.ts";

export interface WandModelRig {
  root: THREE.Group;
  anchors: Record<WandButtonId, THREE.Object3D>;
  interactiveMeshes: THREE.Object3D[];
  screenCtrl: ScreenCanvasController;
  update: (params: {
    timeSec: number;
    wandMode: WandMode;
    telemetry: WandTelemetry;
    selectedButton: WandButtonId | null;
    hoveredButton: WandButtonId | null;
    hoveredLabel: string | null;
  }) => void;
  dispose: () => void;
}

function clamp(v: number, lo: number, hi: number): number {
  return Math.max(lo, Math.min(hi, v));
}

function smoothstep(edge0: number, edge1: number, x: number): number {
  const t = clamp((x - edge0) / (edge1 - edge0), 0, 1);
  return t * t * (3 - 2 * t);
}

function lerp(a: number, b: number, t: number): number {
  return a + (b - a) * t;
}

/**
 * Cross-section dimensions of the real TR205 shell at vertical coordinate y ∈ [-2.18, 2.62].
 */
function sampleBodyProfile(y: number): {
  hw: number;
  fz: number;
  bz: number;
} {
  const yMin = -2.18;
  const yMax = 2.62;
  const u = clamp((y - yMin) / (yMax - yMin), 0, 1);

  // Width: smoothly tapers from 0.72 at upper screen body down to 0.47 at scan hood collar
  let hw: number;
  if (u < 0.56) {
    hw = lerp(0.47, 0.715, smoothstep(0.0, 0.56, u));
  } else if (u < 0.9) {
    hw = lerp(0.715, 0.725, Math.sin(((u - 0.56) / 0.34) * Math.PI));
  } else {
    hw = lerp(0.715, 0.665, smoothstep(0.9, 1.0, u));
  }

  // Front Z (+Z, screen face): flat through screen/chin, subtle taper toward scan tip
  let fz: number;
  if (u < 0.38) {
    fz = lerp(0.245, 0.335, smoothstep(0.0, 0.38, u));
  } else if (u < 0.94) {
    fz = 0.335;
  } else {
    fz = lerp(0.335, 0.295, smoothstep(0.94, 1.0, u));
  }

  // Back Z (-Z, ergonomic palm curve + tip scoop + upper speaker bevel)
  let bz: number;
  if (u < 0.16) {
    bz = lerp(-0.22, -0.255, smoothstep(0.0, 0.16, u));
  } else if (u < 0.32) {
    bz = lerp(-0.255, -0.355, smoothstep(0.16, 0.32, u));
  } else if (u < 0.82) {
    bz = -0.355 - 0.015 * Math.sin(((u - 0.32) / 0.5) * Math.PI);
  } else {
    // Diagonal bevel cut where curved metallic speaker grille sits
    bz = lerp(-0.355, -0.185, smoothstep(0.82, 1.0, u));
  }

  return { hw, fz, bz };
}

/**
 * Evaluates a point on the rounded superellipse perimeter of the pen cross-section.
 */
function sampleCrossSectionPoint(
  y: number,
  angle: number,
): { x: number; z: number } {
  const { hw, fz, bz } = sampleBodyProfile(y);
  const ca = Math.cos(angle);
  const sa = Math.sin(angle);
  const isFront = sa >= 0;

  // Front face is flatter/squarer (p=3.3), back palm face is rounder (p=2.45)
  const p = isFront ? 3.35 : 2.45;
  const invP = 2 / p;
  const sx = Math.sign(ca) * Math.pow(Math.abs(ca), invP);
  const sz = Math.sign(sa) * Math.pow(Math.abs(sa), invP);

  const x = sx * hw;
  let z = isFront ? sz * fz : sz * Math.abs(bz);

  // Subtle sculpted thumb-rest concave circular dimple on front face around (x=0, y=-1.04)
  if (isFront && z > 0.12) {
    const dx = x;
    const dy = y - -1.04;
    const dist = Math.hypot(dx, dy);
    const dimpleRadius = 0.255;
    if (dist < dimpleRadius) {
      const k = 1 - smoothstep(0.0, dimpleRadius, dist);
      z -= 0.056 * k * k;
    }
  }

  // Subtle ergonomic flat scoop on back near scan tip (matches 1796550177590.jpg)
  if (!isFront && y < -1.35 && Math.abs(x) < hw * 0.72) {
    const scoopY = 1 - smoothstep(-1.92, -1.35, y);
    const scoopX = 1 - smoothstep(hw * 0.45, hw * 0.72, Math.abs(x));
    z += 0.032 * scoopY * scoopX;
  }

  return { x, z };
}

/**
 * Parametric lofted BufferGeometry for the main pearl-white TR205 body shell.
 */
function buildLoftedBodyGeometry(yMin: number, yMax: number, segY = 72, segR = 64): THREE.BufferGeometry {
  const positions: number[] = [];
  const uvs: number[] = [];
  const indices: number[] = [];

  for (let iy = 0; iy <= segY; iy++) {
    const v = iy / segY;
    const y = lerp(yMin, yMax, v);
    for (let ir = 0; ir <= segR; ir++) {
      const u = ir / segR;
      const angle = u * Math.PI * 2;
      const { x, z } = sampleCrossSectionPoint(y, angle);
      positions.push(x, y, z);
      uvs.push(u, v);
    }
  }

  const ringStride = segR + 1;
  for (let iy = 0; iy < segY; iy++) {
    for (let ir = 0; ir < segR; ir++) {
      const a = iy * ringStride + ir;
      const b = a + 1;
      const c = (iy + 1) * ringStride + ir;
      const d = c + 1;
      indices.push(a, c, b);
      indices.push(b, c, d);
    }
  }

  // Cap bottom collar (yMin) and top collar (yMax) so shell is completely watertight
  const bottomCenterIdx = positions.length / 3;
  positions.push(0, yMin, 0);
  uvs.push(0.5, 0);
  for (let ir = 0; ir < segR; ir++) {
    indices.push(bottomCenterIdx, ir, ir + 1);
  }

  const topCenterIdx = positions.length / 3;
  positions.push(0, yMax, 0.04);
  uvs.push(0.5, 1);
  const topRingStart = segY * ringStride;
  for (let ir = 0; ir < segR; ir++) {
    indices.push(topCenterIdx, topRingStart + ir + 1, topRingStart + ir);
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
  geo.setIndex(indices);
  geo.computeVertexNormals();
  return geo;
}

/**
 * Rounded rectangle THREE.Shape centered at (0, 0).
 */
function createRoundedRectShape(w: number, h: number, r: number): THREE.Shape {
  const hw = w / 2;
  const hh = h / 2;
  const rad = Math.min(r, hw, hh);
  const s = new THREE.Shape();
  s.moveTo(-hw + rad, -hh);
  s.lineTo(hw - rad, -hh);
  s.quadraticCurveTo(hw, -hh, hw, -hh + rad);
  s.lineTo(hw, hh - rad);
  s.quadraticCurveTo(hw, hh, hw - rad, hh);
  s.lineTo(-hw + rad, hh);
  s.quadraticCurveTo(-hw, hh, -hw, hh - rad);
  s.lineTo(-hw, -hh + rad);
  s.quadraticCurveTo(-hw, -hh, -hw + rad, -hh);
  return s;
}

/**
 * Builds the dark metallic tail cap (gunmetal anodized aluminum look, y = 2.55..2.87).
 */
function buildTailCapGeometry(): THREE.BufferGeometry {
  const segY = 18;
  const segR = 56;
  const yStart = 2.54;
  const yEnd = 2.86;
  const positions: number[] = [];
  const uvs: number[] = [];
  const indices: number[] = [];

  for (let iy = 0; iy <= segY; iy++) {
    const v = iy / segY;
    const y = lerp(yStart, yEnd, v);
    const bevelShrink = v > 0.72 ? lerp(1, 0.92, smoothstep(0.72, 1.0, v)) : 1.0;
    const hw = lerp(0.675, 0.635, v) * bevelShrink;
    const fz = lerp(0.305, 0.255, v) * bevelShrink;
    const bz = lerp(0.285, 0.245, v) * bevelShrink;

    for (let ir = 0; ir <= segR; ir++) {
      const u = ir / segR;
      const angle = u * Math.PI * 2;
      const ca = Math.cos(angle);
      const sa = Math.sin(angle);
      const isFront = sa >= 0;
      const p = 3.1;
      const invP = 2 / p;
      const x = Math.sign(ca) * Math.pow(Math.abs(ca), invP) * hw;
      const z = Math.sign(sa) * Math.pow(Math.abs(sa), invP) * (isFront ? fz : bz);
      positions.push(x, y, z);
      uvs.push(u, v);
    }
  }

  const stride = segR + 1;
  for (let iy = 0; iy < segY; iy++) {
    for (let ir = 0; ir < segR; ir++) {
      const a = iy * stride + ir;
      const b = a + 1;
      const c = (iy + 1) * stride + ir;
      const d = c + 1;
      indices.push(a, c, b);
      indices.push(b, c, d);
    }
  }

  // Flat top face where USB-C port sits
  const topCenter = positions.length / 3;
  positions.push(0, yEnd, 0);
  uvs.push(0.5, 0.5);
  const topRing = segY * stride;
  for (let ir = 0; ir < segR; ir++) {
    indices.push(topCenter, topRing + ir + 1, topRing + ir);
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
  geo.setIndex(indices);
  geo.computeVertexNormals();
  return geo;
}

/**
 * Builds the curved rear micro-perforated speaker grille wrap (matches 1796550177616.jpg & 1796550177627.jpg).
 */
function buildSpeakerGrilleGeometry(): THREE.BufferGeometry {
  const segY = 20;
  const segA = 36;
  const yStart = 2.04;
  const yEnd = 2.74;
  const positions: number[] = [];
  const uvs: number[] = [];
  const indices: number[] = [];

  for (let iy = 0; iy <= segY; iy++) {
    const v = iy / segY;
    const y = lerp(yStart, yEnd, v);
    // Width of grille narrows gracefully at bottom arch (matching U-cutout in white shell)
    const archFactor = Math.sin(smoothstep(0, 0.55, v) * (Math.PI / 2));
    const halfSpanAngle = lerp(0.55, 1.38, archFactor);
    const hw = lerp(0.695, 0.648, v);
    const bz = lerp(0.352, 0.275, v);

    for (let ia = 0; ia <= segA; ia++) {
      const u = ia / segA;
      // Centered on -Z (angle = 1.5 * PI)
      const angle = Math.PI * 1.5 + lerp(-halfSpanAngle, halfSpanAngle, u);
      const ca = Math.cos(angle);
      const sa = Math.sin(angle);
      const p = 2.7;
      const invP = 2 / p;
      const x = Math.sign(ca) * Math.pow(Math.abs(ca), invP) * hw;
      const z = Math.sign(sa) * Math.pow(Math.abs(sa), invP) * bz;
      positions.push(x, y, z);
      uvs.push(u, v);
    }
  }

  const stride = segA + 1;
  for (let iy = 0; iy < segY; iy++) {
    for (let ia = 0; ia < segA; ia++) {
      const a = iy * stride + ia;
      const b = a + 1;
      const c = (iy + 1) * stride + ia;
      const d = c + 1;
      indices.push(a, c, b);
      indices.push(b, c, d);
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
  geo.setIndex(indices);
  geo.computeVertexNormals();
  return geo;
}

/**
 * Builds the smoked translucent polycarbonate scan hood (matches 8601a1...png & 1796550177590.jpg).
 * Front flat window + sculpted smoked side cheeks tapering cleanly down to the optical tip.
 */
function buildSmokedScanHoodGeometry(): THREE.BufferGeometry {
  const segY = 18;
  const segR = 40;
  const yTop = -2.14;
  const yBot = -2.94;
  const positions: number[] = [];
  const uvs: number[] = [];
  const indices: number[] = [];

  for (let iy = 0; iy <= segY; iy++) {
    const v = iy / segY; // 0 at top collar, 1 at scan tip edge
    const y = lerp(yTop, yBot, v);
    const hw = lerp(0.455, 0.385, v);
    const fz = lerp(0.235, 0.145, v);
    const bz = lerp(0.205, 0.115, v);

    for (let ir = 0; ir <= segR; ir++) {
      const u = ir / segR;
      // U-shaped open-back-bottom hood covering front + sides (-0.28*PI to 1.28*PI)
      const angle = lerp(-0.22 * Math.PI, 1.22 * Math.PI, u);
      const ca = Math.cos(angle);
      const sa = Math.sin(angle);
      const p = 3.6;
      const invP = 2 / p;
      const x = Math.sign(ca) * Math.pow(Math.abs(ca), invP) * hw;
      const z =
        sa >= 0
          ? Math.sign(sa) * Math.pow(Math.abs(sa), invP) * fz
          : Math.sign(sa) * Math.pow(Math.abs(sa), invP) * bz;
      positions.push(x, y, z);
      uvs.push(u, v);
    }
  }

  const stride = segR + 1;
  for (let iy = 0; iy < segY; iy++) {
    for (let ir = 0; ir < segR; ir++) {
      const a = iy * stride + ir;
      const b = a + 1;
      const c = (iy + 1) * stride + ir;
      const d = c + 1;
      indices.push(a, b, c);
      indices.push(b, d, c);
    }
  }

  const geo = new THREE.BufferGeometry();
  geo.setAttribute("position", new THREE.Float32BufferAttribute(positions, 3));
  geo.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
  geo.setIndex(indices);
  geo.computeVertexNormals();
  return geo;
}

/**
 * Generates a pure-procedural darkroom photography softbox PMREM environment map.
 * Zero external HDRI network calls (100% CSP `default-src 'none'` safe!).
 */
export function createStudioEnvironment(renderer: THREE.WebGLRenderer): THREE.Texture {
  const pmrem = new THREE.PMREMGenerator(renderer);
  pmrem.compileEquirectangularShader();

  const envScene = new THREE.Scene();
  envScene.background = new THREE.Color(0x06070a);

  // Overhead key softbox panel
  const overhead = new THREE.Mesh(
    new THREE.PlaneGeometry(14, 18),
    new THREE.MeshBasicMaterial({ color: new THREE.Color(2.4, 2.45, 2.55), side: THREE.DoubleSide }),
  );
  overhead.position.set(0, 10, 4);
  overhead.rotation.x = Math.PI / 2.2;
  envScene.add(overhead);

  // Left cool-white studio strip light (sculpts the pearl-white curve & thumb dimple)
  const leftStrip = new THREE.Mesh(
    new THREE.PlaneGeometry(5, 20),
    new THREE.MeshBasicMaterial({ color: new THREE.Color(2.2, 2.28, 2.4), side: THREE.DoubleSide }),
  );
  leftStrip.position.set(-11, 2, 5);
  leftStrip.lookAt(0, 0, 0);
  envScene.add(leftStrip);

  // Right crisp ice-tinted rim strip (highlights side buttons & metallic speaker mesh)
  const rightRim = new THREE.Mesh(
    new THREE.PlaneGeometry(4.5, 20),
    new THREE.MeshBasicMaterial({ color: new THREE.Color(1.45, 1.95, 2.55), side: THREE.DoubleSide }),
  );
  rightRim.position.set(11, 1.5, -2.5);
  rightRim.lookAt(0, 0, 0);
  envScene.add(rightRim);

  // Warm subtle fill panel from lower front-right
  const warmFill = new THREE.Mesh(
    new THREE.PlaneGeometry(8, 8),
    new THREE.MeshBasicMaterial({ color: new THREE.Color(1.1, 0.92, 0.78), side: THREE.DoubleSide }),
  );
  warmFill.position.set(6, -8, 8);
  warmFill.lookAt(0, 0, 0);
  envScene.add(warmFill);

  const renderTarget = pmrem.fromScene(envScene, 0.035);
  pmrem.dispose();
  // Clean up temporary env meshes
  envScene.traverse((obj) => {
    if (obj instanceof THREE.Mesh) {
      obj.geometry.dispose();
      if (Array.isArray(obj.material)) obj.material.forEach((m) => m.dispose());
      else obj.material.dispose();
    }
  });
  return renderTarget.texture;
}

/**
 * Helper to create a precision capsule/pill physical button with dark slot surround + optional indicator bar.
 */
function createSidePillButton(opts: {
  buttonId: WandButtonId;
  lengthY: number;
  widthZ: number;
  depthX: number;
  capColor: number;
  capRoughness?: number;
  capClearcoat?: number;
  dashColor?: number;
}): {
  group: THREE.Group;
  capMat: THREE.MeshPhysicalMaterial;
  hitMesh: THREE.Mesh;
} {
  const group = new THREE.Group();

  // Dark micro-recess collar seated into the white side shell
  const bezelShape = createRoundedRectShape(opts.widthZ + 0.036, opts.lengthY + 0.036, (opts.widthZ + 0.036) * 0.48);
  const bezelGeo = new THREE.ExtrudeGeometry(bezelShape, {
    depth: 0.025,
    bevelEnabled: false,
    curveSegments: 16,
  });
  bezelGeo.rotateY(Math.PI / 2);
  const bezelMat = new THREE.MeshStandardMaterial({
    color: 0x262a31,
    roughness: 0.65,
    metalness: 0.2,
  });
  const bezelMesh = new THREE.Mesh(bezelGeo, bezelMat);
  bezelMesh.position.x = -0.012;
  group.add(bezelMesh);

  // Pill button cap
  const capShape = createRoundedRectShape(opts.widthZ, opts.lengthY, opts.widthZ * 0.48);
  const capGeo = new THREE.ExtrudeGeometry(capShape, {
    depth: opts.depthX,
    bevelEnabled: true,
    bevelThickness: 0.014,
    bevelSize: 0.012,
    bevelSegments: 5,
    curveSegments: 18,
  });
  capGeo.rotateY(Math.PI / 2);

  const capMat = new THREE.MeshPhysicalMaterial({
    color: opts.capColor,
    roughness: opts.capRoughness ?? 0.22,
    metalness: 0.05,
    clearcoat: opts.capClearcoat ?? 0.72,
    clearcoatRoughness: 0.16,
    emissive: new THREE.Color(0x000000),
    emissiveIntensity: 0,
  });

  const capMesh = new THREE.Mesh(capGeo, capMat);
  capMesh.userData.buttonId = opts.buttonId;
  group.add(capMesh);

  // Crisp colored indicator micro-dash printed on the real Vol+ (blue) and Vol- (coral red) buttons!
  if (opts.dashColor !== undefined) {
    const dashGeo = new THREE.BoxGeometry(0.01, 0.15, 0.022);
    const dashMat = new THREE.MeshBasicMaterial({ color: opts.dashColor });
    const dashMesh = new THREE.Mesh(dashGeo, dashMat);
    dashMesh.position.set(opts.depthX + 0.013, 0, 0);
    dashMesh.userData.buttonId = opts.buttonId;
    group.add(dashMesh);
  }

  return { group, capMat, hitMesh: capMesh };
}

/**
 * Builds the complete interactive Teemo S10 (TR205) 3D Wand rig.
 */
export function buildTeemoWandModel(sprites?: Record<string, string>): WandModelRig {
  const root = new THREE.Group();
  const disposables: Array<{ dispose: () => void }> = [];
  const interactiveMeshes: THREE.Object3D[] = [];

  // ------------------------------------------------------------------
  // 1. Main Pearl-White Sculpted Body Shell
  // ------------------------------------------------------------------
  const bodyGeo = buildLoftedBodyGeometry(-2.18, 2.62, 76, 68);
  const bodyMat = new THREE.MeshPhysicalMaterial({
    color: 0xf4f3ee,
    roughness: 0.25,
    metalness: 0.02,
    clearcoat: 0.52,
    clearcoatRoughness: 0.24,
    reflectivity: 0.65,
  });
  const bodyMesh = new THREE.Mesh(bodyGeo, bodyMat);
  bodyMesh.castShadow = true;
  bodyMesh.receiveShadow = true;
  root.add(bodyMesh);
  disposables.push(bodyGeo, bodyMat);

  // ------------------------------------------------------------------
  // 2. Front Flush White Glass Faceplate Bezel & 1.9" Live Touchscreen
  // ------------------------------------------------------------------
  // Hairline recessed bezel seam (gives the authentic flush glass panel look from 8601a1...png)
  const seamShape = createRoundedRectShape(1.19, 2.86, 0.155);
  const seamGeo = new THREE.ShapeGeometry(seamShape, 20);
  const seamMat = new THREE.MeshStandardMaterial({
    color: 0xc8ccd3,
    roughness: 0.5,
    metalness: 0.15,
  });
  const seamMesh = new THREE.Mesh(seamGeo, seamMat);
  seamMesh.position.set(0, 1.04, 0.3355);
  root.add(seamMesh);
  disposables.push(seamGeo, seamMat);

  // Raised white glass faceplate surround (covers screen + white lower chin)
  const plateShape = createRoundedRectShape(1.155, 2.825, 0.145);
  const plateGeo = new THREE.ExtrudeGeometry(plateShape, {
    depth: 0.012,
    bevelEnabled: true,
    bevelThickness: 0.006,
    bevelSize: 0.006,
    bevelSegments: 3,
    curveSegments: 20,
  });
  const plateMat = new THREE.MeshPhysicalMaterial({
    color: 0xf9f9f6,
    roughness: 0.1,
    metalness: 0.02,
    clearcoat: 0.96,
    clearcoatRoughness: 0.08,
  });
  const plateMesh = new THREE.Mesh(plateGeo, plateMat);
  plateMesh.position.set(0, 1.04, 0.334);
  root.add(plateMesh);
  disposables.push(plateGeo, plateMat);

  // Black inner screen border recess
  const screenBorderShape = createRoundedRectShape(1.02, 2.04, 0.045);
  const screenBorderGeo = new THREE.ShapeGeometry(screenBorderShape, 12);
  const screenBorderMat = new THREE.MeshStandardMaterial({
    color: 0x050608,
    roughness: 0.18,
    metalness: 0.1,
  });
  const screenBorderMesh = new THREE.Mesh(screenBorderGeo, screenBorderMat);
  screenBorderMesh.position.set(0, 1.31, 0.353);
  root.add(screenBorderMesh);
  disposables.push(screenBorderGeo, screenBorderMat);

  // Live 1.9" OLED/LCD Screen Surface (`screen_touch`)
  const screenCtrl = createScreenCanvasController(sprites);
  disposables.push(screenCtrl);

  const screenGeo = new THREE.PlaneGeometry(0.96, 1.92);
  const screenMat = new THREE.MeshPhysicalMaterial({
    map: screenCtrl.texture,
    emissive: new THREE.Color(0xffffff),
    emissiveMap: screenCtrl.texture,
    emissiveIntensity: 0.78,
    roughness: 0.06,
    metalness: 0.02,
    clearcoat: 1.0,
    clearcoatRoughness: 0.04,
  });
  const screenMesh = new THREE.Mesh(screenGeo, screenMat);
  screenMesh.position.set(0, 1.31, 0.3555);
  screenMesh.userData.buttonId = "screen_touch";
  root.add(screenMesh);
  interactiveMeshes.push(screenMesh);
  disposables.push(screenGeo, screenMat);

  // Subtle glowing selection outline around the touchscreen
  const screenRimGeo = new THREE.EdgesGeometry(new THREE.PlaneGeometry(1.03, 2.05));
  const screenRimMat = new THREE.LineBasicMaterial({
    color: 0x00b8fc,
    transparent: true,
    opacity: 0,
  });
  const screenRimLine = new THREE.LineSegments(screenRimGeo, screenRimMat);
  screenRimLine.position.set(0, 1.31, 0.358);
  root.add(screenRimLine);
  disposables.push(screenRimGeo, screenRimMat);

  // ------------------------------------------------------------------
  // 3. Right-Side Physical Buttons (+X edge, matching 1796550177655.jpg)
  // ------------------------------------------------------------------
  const volUpY = 1.76;
  const volUpProf = sampleBodyProfile(volUpY);
  const volUpBtn = createSidePillButton({
    buttonId: "vol_up",
    lengthY: 0.54,
    widthZ: 0.145,
    depthX: 0.042,
    capColor: 0xf7f7f3,
    dashColor: 0x3ea6ff, // Signature sky-blue micro-line from photo
  });
  volUpBtn.group.position.set(volUpProf.hw - 0.015, volUpY, 0.02);
  root.add(volUpBtn.group);
  interactiveMeshes.push(volUpBtn.hitMesh);

  const volDownY = 1.08;
  const volDownProf = sampleBodyProfile(volDownY);
  const volDownBtn = createSidePillButton({
    buttonId: "vol_down",
    lengthY: 0.54,
    widthZ: 0.145,
    depthX: 0.042,
    capColor: 0xf7f7f3,
    dashColor: 0xef5350, // Signature coral-red micro-line from photo
  });
  volDownBtn.group.position.set(volDownProf.hw - 0.015, volDownY, 0.02);
  root.add(volDownBtn.group);
  interactiveMeshes.push(volDownBtn.hitMesh);

  const powerY = -0.32;
  const powerProf = sampleBodyProfile(powerY);
  const powerBtn = createSidePillButton({
    buttonId: "power",
    lengthY: 0.48,
    widthZ: 0.135,
    depthX: 0.045,
    capColor: 0xb91c24, // Glossy crimson power key from photo
    capRoughness: 0.15,
    capClearcoat: 0.95,
  });
  powerBtn.group.position.set(powerProf.hw - 0.016, powerY, 0.01);
  // Slight organic tilt following the lower taper of the right edge
  powerBtn.group.rotation.z = -0.095;
  root.add(powerBtn.group);
  interactiveMeshes.push(powerBtn.hitMesh);

  // ------------------------------------------------------------------
  // 4. Gunmetal Tail Cap, Curved Speaker Mesh, USB-C Port & Mic Holes
  // ------------------------------------------------------------------
  const tailCapGeo = buildTailCapGeometry();
  const tailCapMat = new THREE.MeshStandardMaterial({
    color: 0x4b515c,
    roughness: 0.34,
    metalness: 0.78,
  });
  const tailCapMesh = new THREE.Mesh(tailCapGeo, tailCapMat);
  root.add(tailCapMesh);
  disposables.push(tailCapGeo, tailCapMat);

  const speakerTextures = createSpeakerMeshTextures();
  disposables.push(speakerTextures);
  const speakerGeo = buildSpeakerGrilleGeometry();
  const speakerMat = new THREE.MeshStandardMaterial({
    map: speakerTextures.map,
    bumpMap: speakerTextures.bumpMap,
    bumpScale: 0.022,
    roughness: 0.44,
    metalness: 0.72,
  });
  const speakerMesh = new THREE.Mesh(speakerGeo, speakerMat);
  root.add(speakerMesh);
  disposables.push(speakerGeo, speakerMat);

  // Recessed USB Type-C port on top flat tail end (y = +2.86)
  const usbcBezelShape = createRoundedRectShape(0.46, 0.17, 0.082);
  const usbcBezelGeo = new THREE.ExtrudeGeometry(usbcBezelShape, {
    depth: 0.018,
    bevelEnabled: false,
    curveSegments: 16,
  });
  usbcBezelGeo.rotateX(-Math.PI / 2);
  const usbcBezelMat = new THREE.MeshStandardMaterial({
    color: 0x1a1d22,
    roughness: 0.35,
    metalness: 0.85,
  });
  const usbcBezelMesh = new THREE.Mesh(usbcBezelGeo, usbcBezelMat);
  usbcBezelMesh.position.set(0, 2.852, 0);
  root.add(usbcBezelMesh);
  disposables.push(usbcBezelGeo, usbcBezelMat);

  const usbcInnerGeo = new THREE.BoxGeometry(0.32, 0.012, 0.042);
  const usbcInnerMat = new THREE.MeshStandardMaterial({
    color: 0xd4a459,
    roughness: 0.3,
    metalness: 0.9,
  });
  const usbcInnerMesh = new THREE.Mesh(usbcInnerGeo, usbcInnerMat);
  usbcInnerMesh.position.set(0, 2.862, 0);
  root.add(usbcInnerMesh);
  disposables.push(usbcInnerGeo, usbcInnerMat);

  // Dual tiny microphone pinholes beside USB-C cap
  const micGeo = new THREE.CylinderGeometry(0.022, 0.022, 0.02, 12);
  const micMat = new THREE.MeshBasicMaterial({ color: 0x090b0f });
  for (const mx of [-0.36, 0.36]) {
    const mic = new THREE.Mesh(micGeo, micMat);
    mic.position.set(mx, 2.858, 0.04);
    root.add(mic);
  }
  disposables.push(micGeo, micMat);

  // Back-shell QR + embossed Teemo + TR205 spec markings decal
  const backLabelTex = createBackLabelTexture();
  disposables.push(backLabelTex);
  const backLabelGeo = new THREE.PlaneGeometry(0.96, 2.08);
  const backLabelMat = new THREE.MeshStandardMaterial({
    map: backLabelTex,
    transparent: true,
    roughness: 0.42,
    metalness: 0.02,
    depthWrite: false,
  });
  const backLabelMesh = new THREE.Mesh(backLabelGeo, backLabelMat);
  backLabelMesh.position.set(0, 0.72, -0.371);
  backLabelMesh.rotation.y = Math.PI;
  root.add(backLabelMesh);
  disposables.push(backLabelGeo, backLabelMat);

  // ------------------------------------------------------------------
  // 5. Smoked Translucent Scan Hood, Twin White Trigger Prongs & OV7251
  // ------------------------------------------------------------------
  // Dark interior optical housing collar
  const cavityGeo = new THREE.BoxGeometry(0.66, 0.36, 0.32);
  const cavityMat = new THREE.MeshStandardMaterial({
    color: 0x12151a,
    roughness: 0.65,
    metalness: 0.25,
  });
  const cavityMesh = new THREE.Mesh(cavityGeo, cavityMat);
  cavityMesh.position.set(0, -2.28, -0.01);
  root.add(cavityMesh);
  disposables.push(cavityGeo, cavityMat);

  // OV7251 Optical Macro Lens Assembly (`optical_sensor`)
  const opticalGroup = new THREE.Group();
  opticalGroup.position.set(0, -2.44, -0.02);

  const lensRingGeo = new THREE.CylinderGeometry(0.145, 0.16, 0.08, 28);
  const lensRingMat = new THREE.MeshStandardMaterial({
    color: 0x3b4250,
    roughness: 0.28,
    metalness: 0.88,
  });
  const lensRing = new THREE.Mesh(lensRingGeo, lensRingMat);
  lensRing.rotation.x = 0.26;
  lensRing.userData.buttonId = "optical_sensor";
  opticalGroup.add(lensRing);

  const lensGlassGeo = new THREE.SphereGeometry(0.115, 24, 16, 0, Math.PI * 2, 0, Math.PI / 2);
  const lensGlassMat = new THREE.MeshPhysicalMaterial({
    color: 0x0b2545,
    emissive: new THREE.Color(0x004e89),
    emissiveIntensity: 0.45,
    roughness: 0.05,
    metalness: 0.12,
    clearcoat: 1.0,
  });
  const lensGlass = new THREE.Mesh(lensGlassGeo, lensGlassMat);
  lensGlass.position.y = -0.03;
  lensGlass.rotation.x = Math.PI + 0.26;
  lensGlass.userData.buttonId = "optical_sensor";
  opticalGroup.add(lensGlass);

  // Twin rectangular SMD LED fill chips (visible as dual yellow/white chips in 1796550177590.jpg!)
  const ledGeo = new THREE.BoxGeometry(0.115, 0.055, 0.075);
  const ledMat = new THREE.MeshStandardMaterial({
    color: 0xfff0b3,
    emissive: new THREE.Color(0xe59a59),
    emissiveIntensity: 1.25,
    roughness: 0.15,
  });
  for (const lx of [-0.185, 0.185]) {
    const led = new THREE.Mesh(ledGeo, ledMat);
    led.position.set(lx, 0.02, 0.085);
    led.userData.buttonId = "optical_sensor";
    opticalGroup.add(led);
  }

  // Real PointLight inside the scan hood illuminating the cavity & optical reticle
  const tipLight = new THREE.PointLight(0xe59a59, 0.65, 3.8, 1.8);
  tipLight.position.set(0, -0.25, 0.06);
  opticalGroup.add(tipLight);

  root.add(opticalGroup);
  interactiveMeshes.push(lensRing, lensGlass);
  disposables.push(lensRingGeo, lensRingMat, lensGlassGeo, lensGlassMat, ledGeo, ledMat);

  // Twin White Spring-Loaded Trigger Rails (`tip_trigger` — matches 1796550177590.jpg!)
  const tipTriggerGroup = new THREE.Group();
  const prongGeo = new THREE.CapsuleGeometry(0.048, 0.56, 8, 14);
  const prongMat = new THREE.MeshPhysicalMaterial({
    color: 0xf5f5f2,
    roughness: 0.24,
    metalness: 0.02,
    clearcoat: 0.45,
    emissive: new THREE.Color(0x000000),
    emissiveIntensity: 0,
  });
  for (const px of [-0.265, 0.265]) {
    const prong = new THREE.Mesh(prongGeo, prongMat);
    prong.position.set(px, -2.69, -0.055);
    prong.rotation.z = px < 0 ? 0.045 : -0.045;
    prong.rotation.x = 0.08;
    prong.userData.buttonId = "tip_trigger";
    tipTriggerGroup.add(prong);
    interactiveMeshes.push(prong);
  }
  root.add(tipTriggerGroup);
  disposables.push(prongGeo, prongMat);

  // Outer Smoked Translucent Polycarbonate Scan Hood
  const hoodGeo = buildSmokedScanHoodGeometry();
  const hoodMat = new THREE.MeshPhysicalMaterial({
    color: 0x20252e,
    roughness: 0.09,
    metalness: 0.08,
    transmission: 0.56,
    thickness: 0.22,
    ior: 1.49,
    transparent: true,
    opacity: 0.78,
    clearcoat: 1.0,
    clearcoatRoughness: 0.06,
    side: THREE.DoubleSide,
  });
  const hoodMesh = new THREE.Mesh(hoodGeo, hoodMat);
  hoodMesh.userData.buttonId = "optical_sensor";
  root.add(hoodMesh);
  interactiveMeshes.push(hoodMesh);
  disposables.push(hoodGeo, hoodMat);

  // Glossy dark chrome-smoked outer cheek rails on left/right of scan hood
  const cheekGeo = new THREE.CylinderGeometry(0.036, 0.042, 0.76, 14);
  const cheekMat = new THREE.MeshPhysicalMaterial({
    color: 0x16191f,
    roughness: 0.14,
    metalness: 0.68,
    clearcoat: 1.0,
  });
  for (const side of [-1, 1]) {
    const cheek = new THREE.Mesh(cheekGeo, cheekMat);
    cheek.position.set(side * 0.412, -2.56, 0.02);
    cheek.rotation.z = side * 0.085;
    root.add(cheek);
  }
  disposables.push(cheekGeo, cheekMat);

  // Signature center white aiming crosshair line printed on the front smoked hood
  const aimGeo = new THREE.BoxGeometry(0.015, 0.26, 0.008);
  const aimMat = new THREE.MeshBasicMaterial({
    color: 0xe2e8f0,
    transparent: true,
    opacity: 0.85,
  });
  const aimLine = new THREE.Mesh(aimGeo, aimMat);
  aimLine.position.set(0, -2.81, 0.168);
  aimLine.rotation.x = -0.11;
  root.add(aimLine);
  disposables.push(aimGeo, aimMat);

  // Volumetric Optical Floor Reticle (ignites in Logitech Ice-Blue when in Pen-Mouse Mode!)
  const haloRingGeo = new THREE.RingGeometry(0.32, 0.48, 48);
  const haloRingMat = new THREE.MeshBasicMaterial({
    color: 0x00b8fc,
    transparent: true,
    opacity: 0.0,
    side: THREE.DoubleSide,
    depthWrite: false,
  });
  const haloRing = new THREE.Mesh(haloRingGeo, haloRingMat);
  haloRing.position.set(0, -3.12, 0);
  haloRing.rotation.x = Math.PI / 2;
  root.add(haloRing);

  const haloCoreGeo = new THREE.CircleGeometry(0.31, 36);
  const haloCoreMat = new THREE.MeshBasicMaterial({
    color: 0x00b8fc,
    transparent: true,
    opacity: 0.0,
    side: THREE.DoubleSide,
    depthWrite: false,
  });
  const haloCore = new THREE.Mesh(haloCoreGeo, haloCoreMat);
  haloCore.position.set(0, -3.125, 0);
  haloCore.rotation.x = Math.PI / 2;
  root.add(haloCore);
  disposables.push(haloRingGeo, haloRingMat, haloCoreGeo, haloCoreMat);

  // ------------------------------------------------------------------
  // 6. Precision 3D Anchor Points for Real-Time G HUB Callout Projection
  // ------------------------------------------------------------------
  function makeAnchor(x: number, y: number, z: number): THREE.Object3D {
    const obj = new THREE.Object3D();
    obj.position.set(x, y, z);
    root.add(obj);
    return obj;
  }

  const anchors: Record<WandButtonId, THREE.Object3D> = {
    vol_up: makeAnchor(volUpProf.hw + 0.055, volUpY, 0.02),
    vol_down: makeAnchor(volDownProf.hw + 0.055, volDownY, 0.02),
    power: makeAnchor(powerProf.hw + 0.055, powerY, 0.01),
    screen_touch: makeAnchor(-0.46, 1.32, 0.365),
    tip_trigger: makeAnchor(-0.27, -2.74, 0.04),
    optical_sensor: makeAnchor(0.06, -2.48, 0.16),
  };

  // ------------------------------------------------------------------
  // 7. Frame-Synced Update Loop (Highlights, Tactile Press, LED & HUD)
  // ------------------------------------------------------------------
  let lastScreenRender = -1;
  const iceBlue = new THREE.Color(0x00b8fc);
  const warmCopper = new THREE.Color(0xe59a59);
  const crimsonGlow = new THREE.Color(0xff3b47);
  const blackColor = new THREE.Color(0x000000);

  function applyHighlight(
    mat: THREE.MeshPhysicalMaterial,
    active: boolean,
    color: THREE.Color,
    baseIntensity: number,
    pulse: number,
  ): void {
    if (active) {
      mat.emissive.lerp(color, 0.22);
      mat.emissiveIntensity = lerp(mat.emissiveIntensity, baseIntensity * (0.85 + 0.25 * pulse), 0.22);
    } else {
      mat.emissive.lerp(blackColor, 0.18);
      mat.emissiveIntensity = lerp(mat.emissiveIntensity, 0, 0.18);
    }
  }

  function update({
    timeSec,
    wandMode,
    telemetry,
    selectedButton,
    hoveredButton,
    hoveredLabel,
  }: {
    timeSec: number;
    wandMode: WandMode;
    telemetry: WandTelemetry;
    selectedButton: WandButtonId | null;
    hoveredButton: WandButtonId | null;
    hoveredLabel: string | null;
  }): void {
    const pulse = 0.5 + 0.5 * Math.sin(timeSec * 4.2);
    const isMouse = wandMode === "mouse_mode" || Boolean(telemetry.mouseActive);

    // Subtle organic floating levitation on the studio stage
    root.position.y = Math.sin(timeSec * 1.35) * 0.045;

    // Button emissive highlights + subtle tactile actuation
    const volUpActive = selectedButton === "vol_up" || hoveredButton === "vol_up";
    const volDownActive = selectedButton === "vol_down" || hoveredButton === "vol_down";
    const powerActive = selectedButton === "power" || hoveredButton === "power";
    const screenActive = selectedButton === "screen_touch" || hoveredButton === "screen_touch";
    const tipActive = selectedButton === "tip_trigger" || hoveredButton === "tip_trigger";
    const optActive = selectedButton === "optical_sensor" || hoveredButton === "optical_sensor";

    applyHighlight(volUpBtn.capMat, volUpActive, iceBlue, 0.65, pulse);
    applyHighlight(volDownBtn.capMat, volDownActive, iceBlue, 0.65, pulse);
    applyHighlight(powerBtn.capMat, powerActive, crimsonGlow, 0.85, pulse);
    applyHighlight(prongMat, tipActive || isMouse, iceBlue, tipActive ? 0.85 : 0.28, pulse);

    // Tactile press travel when hovered/selected
    volUpBtn.group.position.x = lerp(
      volUpBtn.group.position.x,
      volUpProf.hw - (volUpActive ? 0.026 : 0.015),
      0.22,
    );
    volDownBtn.group.position.x = lerp(
      volDownBtn.group.position.x,
      volDownProf.hw - (volDownActive ? 0.026 : 0.015),
      0.22,
    );
    powerBtn.group.position.x = lerp(
      powerBtn.group.position.x,
      powerProf.hw - (powerActive ? 0.028 : 0.016),
      0.22,
    );

    // Twin white trigger prongs slightly compress in Pen-Mouse mode or when hovered
    const targetProngY = isMouse ? 0.045 : tipActive ? 0.032 : 0;
    tipTriggerGroup.position.y = lerp(tipTriggerGroup.position.y, targetProngY, 0.16);

    // Touchscreen highlight rim
    screenRimMat.opacity = lerp(screenRimMat.opacity, screenActive ? 0.88 : 0.0, 0.2);

    // Optical sensor SMD LEDs & under-tip volumetric halo
    const ledBrightnessFactor = clamp((telemetry.ledBrightness ?? 85) / 100, 0.25, 1.3);
    const targetLedColor = isMouse || optActive ? iceBlue : warmCopper;
    const targetLedIntensity =
      (isMouse ? 3.2 : optActive ? 2.4 : 0.72) * ledBrightnessFactor * (0.9 + 0.12 * pulse);

    ledMat.emissive.lerp(targetLedColor, 0.14);
    ledMat.emissiveIntensity = lerp(ledMat.emissiveIntensity, targetLedIntensity, 0.14);

    lensGlassMat.emissive.lerp(isMouse || optActive ? iceBlue : new THREE.Color(0x004e89), 0.14);
    lensGlassMat.emissiveIntensity = lerp(
      lensGlassMat.emissiveIntensity,
      isMouse || optActive ? 1.35 : 0.35,
      0.14,
    );

    tipLight.color.lerp(targetLedColor, 0.14);
    tipLight.intensity = lerp(
      tipLight.intensity,
      (isMouse ? 2.8 : optActive ? 1.8 : 0.45) * ledBrightnessFactor,
      0.14,
    );

    // Floor optical projection halo beneath pen tip
    const targetHaloOpacity = isMouse ? 0.68 + 0.16 * pulse : optActive ? 0.28 : 0.07;
    haloRingMat.color.lerp(targetLedColor, 0.14);
    haloCoreMat.color.lerp(targetLedColor, 0.14);
    haloRingMat.opacity = lerp(haloRingMat.opacity, targetHaloOpacity, 0.14);
    haloCoreMat.opacity = lerp(haloCoreMat.opacity, targetHaloOpacity * 0.46, 0.14);
    const ringScale = isMouse ? 1.0 + 0.08 * Math.sin(timeSec * 3.5) : 0.78;
    haloRing.scale.set(ringScale, ringScale, 1);

    // Refresh dynamic 1.9" OLED canvas at ~18 FPS (super smooth, zero CPU waste)
    if (timeSec - lastScreenRender >= 0.055) {
      lastScreenRender = timeSec;
      screenCtrl.render(timeSec, wandMode, telemetry, hoveredLabel);
    }
  }

  function dispose(): void {
    for (const d of disposables) {
      d.dispose();
    }
    root.traverse((obj) => {
      if (obj instanceof THREE.Mesh) {
        obj.geometry?.dispose();
        if (Array.isArray(obj.material)) obj.material.forEach((m) => m.dispose());
        else obj.material?.dispose();
      }
    });
  }

  return {
    root,
    anchors,
    interactiveMeshes,
    screenCtrl,
    update,
    dispose,
  };
}
