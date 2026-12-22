// SPDX-License-Identifier: Apache-2.0
// Zero-dependency keyframe curve (UnitBezier + hold) & shortest-arc quaternion slerp evaluator.
const EPS = 1e-9;
const clamp01 = (x) => (Number.isFinite(x) ? (x <= 0 ? 0 : x >= 1 ? 1 : x) : 0);

export class UnitBezier {
  constructor(x1, y1, x2, y2) {
    this.x1 = clamp01(Number(x1));
    this.y1 = Number(y1);
    this.x2 = clamp01(Number(x2));
    this.y2 = Number(y2);
    this.cx = 3 * this.x1;
    this.bx = 3 * (this.x2 - this.x1) - this.cx;
    this.ax = 1 - this.cx - this.bx;
    this.cy = 3 * this.y1;
    this.by = 3 * (this.y2 - this.y1) - this.cy;
    this.ay = 1 - this.cy - this.by;
  }
  sampleX(u) { return ((this.ax * u + this.bx) * u + this.cx) * u; }
  sampleY(u) { return ((this.ay * u + this.by) * u + this.cy) * u; }
  sampleDerivX(u) { return (3 * this.ax * u + 2 * this.bx) * u + this.cx; }
  solveCurveX(x) {
    if (x <= 0) return 0;
    if (x >= 1) return 1;
    let u = x;
    for (let i = 0; i < 8; i++) {
      const err = this.sampleX(u) - x;
      if (Math.abs(err) < 1e-7) return u;
      const d = this.sampleDerivX(u);
      if (Math.abs(d) < 1e-7) break;
      const next = u - err / d;
      if (next < 0 || next > 1) break;
      u = next;
    }
    let lo = 0, hi = 1;
    u = x;
    for (let i = 0; i < 32; i++) {
      const val = this.sampleX(u);
      if (Math.abs(val - x) < 1e-7) return u;
      if (x > val) lo = u; else hi = u;
      u = 0.5 * (lo + hi);
    }
    return u;
  }
  evaluate(t) { return this.sampleY(this.solveCurveX(clamp01(t))); }
}

export function normalizeQuaternion(q) {
  const [x, y, z, w] = q;
  const len = Math.hypot(x, y, z, w);
  return len < EPS ? [0, 0, 0, 1] : [x / len, y / len, z / len, w / len];
}

// Exact 4D unit quaternion orthogonal to q0 (dot == 0, norm == 1 for all unit q0).
function orthogonalUnitQuat(q0) {
  return normalizeQuaternion([-q0[1], q0[0], -q0[3], q0[2]]);
}

export function slerpQuaternion(q0Raw, q1Raw, tRaw, { shortestArc = true } = {}) {
  const t = clamp01(tRaw);
  const q0 = normalizeQuaternion(q0Raw);
  let q1 = normalizeQuaternion(q1Raw);
  let dot = q0[0] * q1[0] + q0[1] * q1[1] + q0[2] * q1[2] + q0[3] * q1[3];
  if (shortestArc && dot < 0) {
    q1 = [-q1[0], -q1[1], -q1[2], -q1[3]];
    dot = -dot;
  }
  if (dot > 0.9995) {
    return normalizeQuaternion(q0.map((v, i) => v + t * (q1[i] - v)));
  }
  if (dot < -0.9995) {
    const mid = orthogonalUnitQuat(q0);
    const c = Math.cos(Math.PI * t), s = Math.sin(Math.PI * t);
    return normalizeQuaternion(q0.map((v, i) => c * v + s * mid[i]));
  }
  const theta0 = Math.acos(Math.max(-1, Math.min(1, dot)));
  const sinTheta0 = Math.sin(theta0);
  if (Math.abs(sinTheta0) < 1e-6) return q0;
  const s0 = Math.sin((1 - t) * theta0) / sinTheta0;
  const s1 = Math.sin(t * theta0) / sinTheta0;
  return normalizeQuaternion(q0.map((v, i) => s0 * v + s1 * q1[i]));
}

function easeProgress(left, right, u) {
  if (left.interpolation === "linear" || (!left.handles && !right.handles)) return clamp01(u);
  const lh = left.handles || [0, 0, 0, 0];
  const rh = right.handles || [1, 1, 1, 1];
  return new UnitBezier(lh[2], lh[3], rh[0], rh[1]).evaluate(u);
}

function lerpValue(a, b, e) {
  if (typeof a === "number" && typeof b === "number") return a + (b - a) * e;
  if (Array.isArray(a) && Array.isArray(b)) return a.map((v, i) => v + ((b[i] ?? v) - v) * e);
  if (a && b && typeof a === "object" && typeof b === "object") {
    const out = {};
    for (const k of new Set([...Object.keys(a), ...Object.keys(b)])) {
      out[k] = k in a && k in b ? lerpValue(a[k], b[k], e) : (k in a ? a[k] : b[k]);
    }
    return out;
  }
  return a;
}

export function evaluateCurveTrack(track, t) {
  const kfs = track?.keyframes;
  if (!Array.isArray(kfs) || kfs.length === 0) throw new Error("ChaosCurveTrack requires non-empty keyframes");
  for (let i = 1; i < kfs.length; i++) {
    if (kfs[i].position < kfs[i - 1].position) throw new Error("ChaosCurveTrack keyframes must be sorted by position");
  }
  if (t <= kfs[0].position) return kfs[0].value;
  if (t >= kfs[kfs.length - 1].position) return kfs[kfs.length - 1].value;
  let lo = 0, hi = kfs.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (kfs[mid].position <= t) lo = mid; else hi = mid;
  }
  const left = kfs[lo], right = kfs[hi];
  if (left.connectedRight === false || left.interpolation === "hold" || track.type === "hold") return left.value;
  const span = right.position - left.position;
  if (span <= EPS) return right.value;
  const e = easeProgress(left, right, clamp01((t - left.position) / span));
  if (track.type === "QuaternionSlerpTrack" || track.type === "quaternion") {
    return slerpQuaternion(left.value, right.value, e, { shortestArc: track.shortestArc !== false });
  }
  return lerpValue(left.value, right.value, e);
}

export function evaluateTrackSet(curveDoc, t) {
  const out = {};
  for (const [name, track] of Object.entries(curveDoc?.tracks || {})) out[name] = evaluateCurveTrack(track, t);
  return out;
}
