// Dependency-free camera maths: the TypeScript twin of skills/camera-moves/scripts/camera_moves.py (evaluate()).
// Runs inside Remotion AND in plain Node (node camera_math_eval.mjs), so CI can compare it with the Python reference frame by frame
// without installing Remotion. random() and spring() are exact replicas of remotion@4.0.549 (= 4.0.548) (checked against golden values from the
// real package: tests/fixtures/camera_fx/remotion_goldens.json). Keep this file free of imports and of TS-only runtime syntax
// (no enums, no parameter properties) so Node can strip the types.

export type Ease = "linear" | "in_out_sine" | "in_out_cubic" | "in_out_quad" | "out_cubic";
export type SpringCfg = { damping: number; stiffness: number; mass: number };
export type Move =
  | { id?: string; type: "hold"; t0: number; t1: number }
  | { id?: string; type: "push_in" | "zoom_in" | "pull_out" | "zoom_out"; t0: number; t1: number; from?: number; to: number; ease?: Ease }
  | { id?: string; type: "punch_in"; t0: number; amount?: number; hold_frames?: number; release_frames?: number; spring?: Partial<SpringCfg>; release?: Partial<SpringCfg> }
  | { id?: string; type: "angle_cut"; t: number; scale: number; origin?: { x: number; y: number }; label?: string }
  | { id?: string; type: "pan"; t0: number; t1: number; dx?: number; dy?: number; ease?: Ease }
  | { id?: string; type: "shake"; t0: number; frames: number; amp: number; tau?: number; seed?: string };
export type CameraPlan = {
  schema: "camera-plan/1"; fps: number; duration_frames: number; frame: { w: number; h: number };
  plate?: { kind?: "presenter" | "broll" | "background"; mirror?: boolean; [k: string]: unknown };
  start?: { scale?: number; origin?: { x: number; y: number } }; moves: Move[]; [k: string]: unknown;
};
export type CameraState = { frame: number; scale: number; ox: number; oy: number; dx: number; dy: number };

// Mirrors shared/house-standards.json camera.*; tests/test_camera_fx.py fails if these drift from the house file.
export const CAMERA_DEFAULTS = {
  punch_in: { amount: 0.08, hold_frames: 40, release_frames: 30, spring: { damping: 14, stiffness: 180, mass: 0.6 }, release_damping: 200 },
  ramp_ease: "in_out_sine" as Ease,
  shake_tau_frames: 3,
};

function imul(a: number, b: number): number { return Math.imul(a, b); }
function mulberry32(a: number): number {
  let t = a + 0x6d2b79f5;
  t = imul(t ^ (t >>> 15), t | 1);
  t ^= t + imul(t ^ (t >>> 7), t | 61);
  return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
}
function hashCode(str: string): number {
  let hash = 0;
  for (let i = 0; i < str.length; i++) { hash = (hash << 5) - hash + str.charCodeAt(i); hash |= 0; }
  return hash;
}
export function random(seed: string): number { return mulberry32(hashCode(seed)); }

const springCache: Record<string, { v: number[]; vel: number; last: number }> = {};
function advance(cur: number, vel: number, last: number, now: number, c: number, m: number, k: number): [number, number] {
  const dt = Math.min(now - last, 64);
  const v0 = -vel, x0 = 1 - cur;
  const zeta = c / (2 * Math.sqrt(k * m));
  const omega0 = Math.sqrt(k / m);
  const t = dt / 1000;
  if (zeta < 1) {
    const omega1 = omega0 * Math.sqrt(1 - zeta ** 2);
    const s1 = Math.sin(omega1 * t), c1 = Math.cos(omega1 * t);
    const env = Math.exp(-zeta * omega0 * t);
    const frag = env * (s1 * ((v0 + zeta * omega0 * x0) / omega1) + x0 * c1);
    return [1 - frag, zeta * omega0 * frag - env * (c1 * (v0 + zeta * omega0 * x0) - omega1 * x0 * s1)];
  }
  const env = Math.exp(-omega0 * t);
  return [1 - env * (x0 + (v0 + omega0 * x0) * t), env * (v0 * (t * omega0 - 1) + t * x0 * omega0 * omega0)];
}
/** Remotion spring() for an integer frame, from 0 to 1, no overshoot clamping. */
export function spring(frame: number, fps: number, cfg: SpringCfg): number {
  const f = Math.max(0, Math.floor(frame));
  const key = [fps, cfg.damping, cfg.stiffness, cfg.mass].join("-");
  const st = (springCache[key] ??= { v: [], vel: 0, last: 0 });
  while (st.v.length <= f) {
    const now = (st.v.length / fps) * 1000;
    const cur = st.v.length ? st.v[st.v.length - 1] : 0;
    const [nc, nv] = advance(cur, st.vel, st.last, now, cfg.damping, cfg.mass, cfg.stiffness);
    st.vel = nv; st.last = now; st.v.push(nc);
  }
  return st.v[f];
}

export function ease(name: Ease, t: number): number {
  t = Math.min(1, Math.max(0, t));
  switch (name) {
    case "linear": return t;
    case "in_out_sine": return 0.5 - Math.cos(Math.PI * t) / 2;
    case "in_out_cubic": return t < 0.5 ? 4 * t ** 3 : 1 - ((-2 * t + 2) ** 3) / 2;
    case "in_out_quad": return t < 0.5 ? 2 * t * t : 1 - ((-2 * t + 2) ** 2) / 2;
    case "out_cubic": return 1 - (1 - t) ** 3;
    default: throw new Error("unknown ease " + name);
  }
}

const RAMP = ["push_in", "zoom_in", "pull_out", "zoom_out"];
const startOf = (m: Move): number => (m.type === "angle_cut" ? m.t : m.t0);
function punchParts(m: Extract<Move, { type: "punch_in" }>) {
  const d = CAMERA_DEFAULTS.punch_in;
  const up: SpringCfg = { ...d.spring, ...(m.spring ?? {}) };
  const rel: SpringCfg = { damping: d.release_damping, stiffness: up.stiffness, mass: up.mass, ...(m.release ?? {}) };
  return { amount: m.amount ?? d.amount, up, rel, hold: m.hold_frames ?? d.hold_frames, release: m.release_frames ?? d.release_frames };
}
export function endFrame(m: Move): number {
  if (m.type === "angle_cut") return m.t;
  if (m.type === "punch_in") { const p = punchParts(m); return m.t0 + p.hold + p.release; }
  if (m.type === "shake") return m.t0 + m.frames;
  return m.t1;
}

/** Camera state at frame f. Same algorithm, same order of operations as camera_moves.evaluate(). */
export function evaluate(plan: CameraPlan, f: number): CameraState {
  const fps = plan.fps;
  let base = plan.start?.scale ?? 1;
  let ox = plan.start?.origin?.x ?? 0.5, oy = plan.start?.origin?.y ?? 0.5;
  let inprog: number | null = null;
  let mult = 1, px = 0, py = 0, sx = 0, sy = 0;
  const moves = [...plan.moves].sort((a, b) => startOf(a) - startOf(b) || (a.id ?? "").localeCompare(b.id ?? ""));
  for (const mv of moves) {
    const s0 = startOf(mv);
    if (f < s0) continue;
    if (RAMP.includes(mv.type)) {
      const r = mv as Extract<Move, { t1: number; to: number }>;
      const frm = r.from ?? base;
      if (f >= r.t1) base = r.to;
      else inprog = frm + (r.to - frm) * ease(r.ease ?? CAMERA_DEFAULTS.ramp_ease, (f - s0) / (r.t1 - s0));
    } else if (mv.type === "angle_cut") {
      base = mv.scale; inprog = null;
      if (mv.origin) { ox = mv.origin.x; oy = mv.origin.y; }
    } else if (mv.type === "punch_in") {
      const p = punchParts(mv);
      if (f < endFrame(mv)) mult *= 1 + p.amount * spring(f - s0, fps, p.up) - p.amount * spring(f - s0 - p.hold, fps, p.rel);
    } else if (mv.type === "pan") {
      const k = f >= mv.t1 ? 1 : ease(mv.ease ?? CAMERA_DEFAULTS.ramp_ease, (f - s0) / (mv.t1 - s0));
      px += (mv.dx ?? 0) * k; py += (mv.dy ?? 0) * k;
    } else if (mv.type === "shake") {
      const t = f - s0;
      if (t >= 0 && t < mv.frames) {
        const amp = mv.amp * Math.exp(-t / (mv.tau ?? CAMERA_DEFAULTS.shake_tau_frames));
        const seed = mv.seed ?? "";
        sx += (random(seed + "x" + f) - 0.5) * 2 * amp;
        sy += (random(seed + "y" + f) - 0.5) * 2 * amp;
      }
    }
  }
  return { frame: f, scale: (inprog ?? base) * mult, ox, oy, dx: px + sx, dy: py + sy };
}

/** CSS for one camera state on a W x H plate layer. Only translate + uniform scale: never rotate, skew, perspective or filter. */
export function cssFor(s: CameraState, W: number, H: number): { transform: string; transformOrigin: string } {
  return { transform: "translate(" + s.dx + "px," + s.dy + "px) scale(" + s.scale + ")", transformOrigin: s.ox * W + "px " + s.oy * H + "px" };
}
