// Dependency-free maths of the pixel transformation intro (TypeScript twin of skills/pixel-transform-intro/scripts/pixel_transform.py).
// Imports nothing, so Node can run it (node pixel_math_eval.mjs) and CI can compare it with the Python model and with golden values
// recorded from the real Remotion package, without installing Remotion. random() replicates remotion@4.0.549 (= 4.0.548) exactly.

export type Kind = "ink" | "accent";
export type Cell = { r: number; c: number; kind: Kind };
export type WipeParams = { cols: number; rows: number; pitchX: number; pitchY: number; cellW: number; cellH: number; accentEvery: number; seed: (r: number, c: number) => string };

// v4 constants (RerenderV4.tsx PixelWipe). tests/test_camera_fx.py fails if these drift from templates/pixel-transform-intro.v4.json.
export const V4_GRID: WipeParams = { cols: 12, rows: 22, pitchX: 90, pitchY: 87.3, cellW: 91, cellH: 88.3, accentEvery: 7, seed: (r, c) => "w" + r + "-" + c };
export const V4_LEN_FRAMES = 12;
export const V4_INK = "#0B0F1A";
export const V4_ACCENT = "#E11D48";

function mulberry32(a: number): number {
  let t = a + 0x6d2b79f5;
  t = Math.imul(t ^ (t >>> 15), t | 1);
  t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
function hashCode(str: string): number {
  let hash = 0;
  for (let i = 0; i < str.length; i++) { hash = (hash << 5) - hash + str.charCodeAt(i); hash |= 0; }
  return hash;
}
export const random = (seed: string): number => mulberry32(hashCode(seed));

export type Box = [number, number, number, number]; // x0, y0, x1, y1 in frame pixels

/** v4 keep-out test: a cell touching the (grown) face box is not drawn. */
export const touches = (g: WipeParams, r: number, c: number, box: Box | null | undefined): boolean => {
  if (!box) return false;
  const x0 = c * g.pitchX, y0 = r * g.pitchY;
  return x0 < box[2] && x0 + g.cellW > box[0] && y0 < box[3] && y0 + g.cellH > box[1];
};

/** Cells drawn at a dissolve-local frame, in paint order. forward: threshold < f/len; reverse: threshold > f/len. */
export function wipeCells(frame: number, len: number, reverse: boolean, box: Box | null | undefined, g: WipeParams = V4_GRID): Cell[] {
  const p = frame / len;
  const out: Cell[] = [];
  for (let r = 0; r < g.rows; r++) for (let c = 0; c < g.cols; c++) {
    const th = random(g.seed(r, c));
    if (touches(g, r, c, box)) continue;
    if (reverse ? th > p : th < p) out.push({ r, c, kind: (r + c) % g.accentEvery === 0 ? "accent" : "ink" });
  }
  return out;
}

/** The face box the dissolve must keep clear: raw box mapped through the plate zoom about (ox, oy) and grown by pad. */
export function keepoutBox(raw: Box | null | undefined, scale: number, ox: number, oy: number, pad: number, fallback: Box = [300, 0, 800, 900]): Box {
  if (!raw) return fallback;
  const m = (x: number, o: number) => o + (x - o) * scale;
  return [m(raw[0], ox) - pad, m(raw[1], oy) - pad, m(raw[2], ox) + pad, m(raw[3], oy) + pad];
}

/** Characters of the typed subtitle visible at sequence frame f (v4: floor((f - 52) * 1.1), never negative). */
export const typedChars = (f: number, start = 52, perFrame = 1.1): number => Math.max(0, Math.floor((f - start) * perFrame));
/** True on the frames where the title glitch offset is on (v4: f % 23 < 2). */
export const glitchOn = (f: number, period = 23, onFrames = 2): boolean => f % period < onFrames;
