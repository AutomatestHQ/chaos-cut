// SPDX-License-Identifier: Apache-2.0
// Dependency-free C1 camera, cursor, stagger, idle, and BiDi token helpers for motion compositing and joins.
// Runs inside Remotion and plain Node (node --experimental-strip-types) with no imports, enums, or parameter properties.
// Rigid transforms only: uniform scale plus translation on plates (cursor lean applies to the cursor sprite, never the plate).

export interface FollowTarget {
  at: number;
  to: number;
  h: number;
}

export interface Keyframe1D {
  t: number;
  v: number;
}

export interface IdleConfig {
  ampX: number;
  ampY: number;
  logPushAmp: number;
  logPushRefS: number;
  phaseX1: number;
  phaseX2: number;
  phaseY1: number;
  phaseY2: number;
}

export interface IdleMotion {
  dx: number;
  dy: number;
  scale: number;
  logPush: number;
}

export interface Point2D {
  x: number;
  y: number;
}

export type CursorPhase = "before" | "during" | "after" | "idle";

export interface CursorSpec {
  from: Point2D;
  to: Point2D;
  fps: number;
  moveStartFrame?: number;
  beforeFrames?: number;
  duringFrames?: number;
  afterFrames?: number;
  bowSign?: 1 | -1;
  baseScale?: number;
}

export interface CursorState {
  x: number;
  y: number;
  phase: CursorPhase;
  bowOffset: number;
  leanDeg: number;
  clickDip: boolean;
  cursorScale: number;
  buttonScale: number;
  buttonBrightness: number;
}

export interface JoinSpec {
  at: number;
  len: number;
  kind: string;
}

export const JOINS: readonly JoinSpec[] = Object.freeze([]);

export const SETTLE_HALF_LIFE_K = 1.678347;

export const IDLE_STILLNESS_BUDGET = Object.freeze({
  maxConsecutiveS: 0.5,
  maxTotalFrac: 0.15,
});

export const DEFAULT_IDLE_CONFIG: Readonly<IdleConfig> = Object.freeze({
  ampX: 6,
  ampY: 4,
  logPushAmp: 0.005,
  logPushRefS: 1.0,
  phaseX1: 0.0,
  phaseX2: 1.1,
  phaseY1: 0.7,
  phaseY2: 2.3,
});

const ARABIC_CHAR_RE = /[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]/;

function clamp(v: number, lo: number, hi: number): number {
  return Math.min(hi, Math.max(lo, v));
}

function assertPositiveFps(fps: number): void {
  if (!Number.isFinite(fps) || fps <= 0) {
    throw new RangeError(`fps must be finite and > 0, got ${fps}`);
  }
}

/**
 * Critically damped step response: 1 - (1 + x) * exp(-x), x = 1.678347 * df / h.
 * Reaches 0.5 at df == h and approaches 1 monotonically with zero overshoot.
 */
export function settleCriticallyDamped(df: number, h: number): number {
  if (df <= 0) return 0;
  if (h <= 0) return 1;
  const x = (SETTLE_HALF_LIFE_K * df) / h;
  return 1 - (1 + x) * Math.exp(-x);
}

/**
 * Summed critically damped settle deltas across sequential target changes.
 */
export function followTargets(
  frame: number,
  targets: readonly FollowTarget[],
  initial = 0,
): number {
  if (targets.length === 0) return initial;
  const ordered = [...targets].sort((a, b) => a.at - b.at);
  let value = initial;
  let prev = initial;
  for (const target of ordered) {
    const delta = target.to - prev;
    value += delta * settleCriticallyDamped(frame - target.at, target.h);
    prev = target.to;
  }
  return value;
}

function sortKeyframes(keyframes: readonly Keyframe1D[]): Keyframe1D[] {
  if (keyframes.length === 0) {
    throw new RangeError("fritschCarlsonChain requires at least 1 keyframe");
  }
  const pts = [...keyframes].sort((a, b) => a.t - b.t);
  for (let i = 0; i < pts.length - 1; i++) {
    if (pts[i + 1].t <= pts[i].t) {
      throw new RangeError(`Keyframe times must be strictly increasing (duplicate at t=${pts[i].t})`);
    }
  }
  return pts;
}

/**
 * Monotone C1 cubic Hermite tangents using weighted harmonic means, clamped to 0 at extrema,
 * with Fritsch-Carlson radius-3 clamping so every interval stays strictly monotone.
 */
export function fritschCarlsonTangents(keyframes: readonly Keyframe1D[]): number[] {
  const pts = sortKeyframes(keyframes);
  const n = pts.length;
  if (n === 1) return [0];
  const dx: number[] = [];
  const delta: number[] = [];
  for (let k = 0; k < n - 1; k++) {
    const h = pts[k + 1].t - pts[k].t;
    dx.push(h);
    delta.push((pts[k + 1].v - pts[k].v) / h);
  }
  if (n === 2) return [delta[0], delta[0]];

  const m = new Array<number>(n).fill(0);
  m[0] = delta[0];
  m[n - 1] = delta[n - 2];

  for (let k = 1; k < n - 1; k++) {
    const d0 = delta[k - 1];
    const d1 = delta[k];
    if (d0 * d1 <= 0) {
      m[k] = 0;
    } else {
      const w1 = 2 * dx[k] + dx[k - 1];
      const w2 = dx[k] + 2 * dx[k - 1];
      m[k] = (w1 + w2) / (w1 / d0 + w2 / d1);
    }
  }

  for (let k = 0; k < n - 1; k++) {
    const d = delta[k];
    if (d === 0) {
      m[k] = 0;
      m[k + 1] = 0;
    } else {
      const a = m[k] / d;
      const b = m[k + 1] / d;
      const r2 = a * a + b * b;
      if (r2 > 9) {
        const tau = 3 / Math.sqrt(r2);
        m[k] = tau * a * d;
        m[k + 1] = tau * b * d;
      }
    }
  }
  return m;
}

/**
 * Evaluates a monotone C1 cubic Hermite spline (Fritsch-Carlson) at time t.
 */
export function fritschCarlsonChain(keyframes: readonly Keyframe1D[], t: number): number {
  const pts = sortKeyframes(keyframes);
  const n = pts.length;
  if (n === 1 || t <= pts[0].t) return pts[0].v;
  if (t >= pts[n - 1].t) return pts[n - 1].v;

  const m = fritschCarlsonTangents(pts);
  let idx = 0;
  for (let k = 0; k < n - 1; k++) {
    if (t >= pts[k].t && t <= pts[k + 1].t) {
      idx = k;
      break;
    }
  }
  const h = pts[idx + 1].t - pts[idx].t;
  const u = (t - pts[idx].t) / h;
  const u2 = u * u;
  const u3 = u2 * u;
  const h00 = 2 * u3 - 3 * u2 + 1;
  const h10 = u3 - 2 * u2 + u;
  const h01 = -2 * u3 + 3 * u2;
  const h11 = u3 - u2;
  const v0 = pts[idx].v;
  const v1 = pts[idx + 1].v;
  const y = h00 * v0 + h10 * h * m[idx] + h01 * v1 + h11 * h * m[idx + 1];
  // Guard against 1-ULP IEEE-754 overshoot on monotone/flat segments.
  return clamp(y, Math.min(v0, v1), Math.max(v0, v1));
}

/**
 * Exponential incoming velocity decay across a cut with tau = dur / 4.
 */
export function carryCutVelocity(incomingVel: number, df: number, dur: number): number {
  if (df <= 0) return incomingVel;
  if (dur <= 0) return 0;
  const tau = dur / 4;
  return incomingVel * Math.exp(-df / tau);
}

/**
 * Frame-count equivalent of the physical-time stillness budget (<= 0.50 s consecutive / <= 15% total).
 */
export function stillnessBudgetFrames(fps: number): {
  maxConsecutiveS: number;
  maxConsecutiveFrames: number;
  maxTotalFrac: number;
} {
  assertPositiveFps(fps);
  return {
    maxConsecutiveS: IDLE_STILLNESS_BUDGET.maxConsecutiveS,
    maxConsecutiveFrames: Math.floor(IDLE_STILLNESS_BUDGET.maxConsecutiveS * fps),
    maxTotalFrac: IDLE_STILLNESS_BUDGET.maxTotalFrac,
  };
}

/**
 * Non-harmonic dual-sine idle drift (9.3s/5.1s X, 10.7s/6.3s Y) plus subtle micro log-push.
 * Parameterized by physical time t = frame / fps so 30 fps and 60 fps share identical motion budgets.
 */
export function liveNonHarmonicIdle(
  frame: number,
  fps: number,
  cfg?: Partial<IdleConfig>,
): IdleMotion {
  assertPositiveFps(fps);
  const c: IdleConfig = { ...DEFAULT_IDLE_CONFIG, ...cfg };
  const t = Math.max(0, frame) / fps;
  const dx =
    c.ampX *
    (0.5 * Math.sin((2 * Math.PI * t) / 9.3 + c.phaseX1) +
      0.5 * Math.sin((2 * Math.PI * t) / 5.1 + c.phaseX2));
  const dy =
    c.ampY *
    (0.5 * Math.sin((2 * Math.PI * t) / 10.7 + c.phaseY1) +
      0.5 * Math.sin((2 * Math.PI * t) / 6.3 + c.phaseY2));
  const logPush = c.logPushAmp * Math.log1p(t / Math.max(1e-6, c.logPushRefS));
  return { dx, dy, scale: Math.exp(logPush), logPush };
}

/**
 * Sub-linear power-law stagger delay: round(base * i^0.82).
 */
export function powerLawStagger(i: number, base: number): number {
  if (i <= 0 || base <= 0) return 0;
  return Math.round(base * Math.pow(i, 0.82));
}

/**
 * Scaled cursor phase durations: Before 8-15f -> During 1-3f -> After 20-45f at 30 fps,
 * doubled at 60 fps (proportional to fps / 30).
 */
export function cursorPhaseRanges(fps: number): {
  before: [number, number];
  during: [number, number];
  after: [number, number];
  defaults: { before: number; during: number; after: number };
} {
  assertPositiveFps(fps);
  const s = fps / 30;
  return {
    before: [Math.round(8 * s), Math.round(15 * s)],
    during: [Math.round(1 * s), Math.round(3 * s)],
    after: [Math.round(20 * s), Math.round(45 * s)],
    defaults: {
      before: Math.round(12 * s),
      during: Math.round(2 * s),
      after: Math.round(30 * s),
    },
  };
}

function cursorPositionAtProgress(
  from: Point2D,
  to: Point2D,
  rawP: number,
  bowSign: 1 | -1,
): { x: number; y: number; bowOffset: number } {
  const p = clamp(rawP, 0, 1);
  // Cubic smoothstep keeps endpoints stationary while peaking velocity mid-arc.
  const eased = p * p * (3 - 2 * p);
  const dx = to.x - from.x;
  const dy = to.y - from.y;
  const length = Math.hypot(dx, dy);
  const bowOffset = bowSign * Math.sin(Math.PI * eased) * Math.min(80, 0.12 * length);
  if (length === 0) {
    return { x: from.x, y: from.y, bowOffset: 0 };
  }
  const nx = -dy / length;
  const ny = dx / length;
  return {
    x: from.x + dx * eased + nx * bowOffset,
    y: from.y + dy * eased + ny * bowOffset,
    bowOffset,
  };
}

/**
 * Evaluates a bowed cursor move with velocity lean, -16% click dip, and -6% scale / +15% brightness button press.
 */
export function cursorAt(frame: number, spec: CursorSpec): CursorState {
  assertPositiveFps(spec.fps);
  const ranges = cursorPhaseRanges(spec.fps);
  const t0 = spec.moveStartFrame ?? 0;
  const before = Math.max(1, spec.beforeFrames ?? ranges.defaults.before);
  const during = Math.max(1, spec.duringFrames ?? ranges.defaults.during);
  const after = Math.max(1, spec.afterFrames ?? ranges.defaults.after);
  const bowSign: 1 | -1 = spec.bowSign ?? 1;
  const baseScale = spec.baseScale ?? 1;

  const tBeforeEnd = t0 + before;
  const tDuringEnd = tBeforeEnd + during;
  const tAfterEnd = tDuringEnd + after;

  let phase: CursorPhase = "idle";
  let x = spec.from.x;
  let y = spec.from.y;
  let bowOffset = 0;
  let leanDeg = 0;
  let clickDip = false;
  let cursorScale = baseScale;
  let buttonScale = 1;
  let buttonBrightness = 1;

  if (frame >= t0 && frame < tBeforeEnd) {
    phase = "before";
    const p = (frame - t0) / before;
    const pos = cursorPositionAtProgress(spec.from, spec.to, p, bowSign);
    x = pos.x;
    y = pos.y;
    bowOffset = pos.bowOffset;
    const eps = 0.25 * (spec.fps / 30);
    const pPrev = (frame - eps - t0) / before;
    const pNext = (frame + eps - t0) / before;
    const xPrev = cursorPositionAtProgress(spec.from, spec.to, pPrev, bowSign).x;
    const xNext = cursorPositionAtProgress(spec.from, spec.to, pNext, bowSign).x;
    // Normalize horizontal velocity to a 30 fps frame step so lean matches at 30 and 60 fps.
    const dtFrames = Math.min(frame + eps, tBeforeEnd) - Math.max(frame - eps, t0);
    const vxPer30f = dtFrames > 0 ? ((xNext - xPrev) / dtFrames) * (spec.fps / 30) : 0;
    leanDeg = clamp(0.35 * vxPer30f, -8, 8);
  } else if (frame >= tBeforeEnd && frame < tDuringEnd) {
    phase = "during";
    x = spec.to.x;
    y = spec.to.y;
    clickDip = true;
    cursorScale = baseScale * 0.84;
    buttonScale = 0.94;
    buttonBrightness = 1.15;
  } else if (frame >= tDuringEnd && frame < tAfterEnd) {
    phase = "after";
    x = spec.to.x;
    y = spec.to.y;
    const release = settleCriticallyDamped(frame - tDuringEnd, Math.max(1, after / 6));
    cursorScale = baseScale * (0.84 + 0.16 * release);
    buttonScale = 0.94 + 0.06 * release;
    buttonBrightness = 1.15 - 0.15 * release;
  } else if (frame >= tAfterEnd) {
    phase = "idle";
    x = spec.to.x;
    y = spec.to.y;
  }

  return {
    x,
    y,
    phase,
    bowOffset,
    leanDeg,
    clickDip,
    cursorScale,
    buttonScale,
    buttonBrightness,
  };
}

/**
 * Returns true only when token contains Arabic code points, has no internal whitespace,
 * appears in text, and every occurrence is strictly bounded by start/end of string or whitespace.
 */
export function isWhitespaceIsolatedArabicToken(text: string, token: string): boolean {
  if (!token || /\s/.test(token) || !ARABIC_CHAR_RE.test(token)) return false;
  let found = false;
  let start = 0;
  while (start <= text.length - token.length) {
    const idx = text.indexOf(token, start);
    if (idx === -1) break;
    found = true;
    const leftOk = idx === 0 || /\s/.test(text[idx - 1]);
    const rightIdx = idx + token.length;
    const rightOk = rightIdx === text.length || /\s/.test(text[rightIdx]);
    if (!leftOk || !rightOk) return false;
    start = idx + 1;
  }
  return found;
}
