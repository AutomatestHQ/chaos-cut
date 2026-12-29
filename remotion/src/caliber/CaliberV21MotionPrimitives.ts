// SPDX-License-Identifier: Apache-2.0
/**
 * Caliber v2.1 frame-deterministic Remotion motion primitives & UX law guards.
 *
 * Clean-room implementation for 30 fps / 60 fps compositions (geometry: caliber-v1).
 * Zero external runtime dependencies, zero layout-thrashing animations, no zero-scale pops,
 * logical RTL/LTR directional primitives only, and Studio-only preview speed scaling.
 */

export const CALIBER_GEOMETRY = "caliber-v1" as const;
export const CALIBER_DESIGN_SYSTEM = "caliber-v2.1" as const;

export const CALIBER_V21_SURFACES = {
  light: {
    canvas: "#FFFFFF",
    raised: "#F8FAFC",
    ink: "#0F172A",
    mutedInk: "#475569",
    border: "#CBD5E1",
    accent: "#00335C",
    accentSoft: "#E2E8F0",
    shadowSm: "0 1px 2px rgba(15, 23, 42, 0.06), 0 2px 6px rgba(15, 23, 42, 0.05)",
    shadowMd: "0 4px 12px rgba(15, 23, 42, 0.08), 0 12px 28px rgba(15, 23, 42, 0.10)",
    emeraldRing: "#3C8527",
    emeraldText: "#2D6A1E",
    voxelCore: "#4ADE32",
    titaniumUpper: "#526378",
  },
  dark: {
    canvas: "#0F172A",
    raised: "#162033",
    ink: "#F8FAFC",
    mutedInk: "#CBD5E1",
    border: "#64748B",
    accent: "#4ADE32",
    accentSoft: "#1E293B",
    shadowSm: "0 1px 3px rgba(2, 6, 23, 0.35), 0 4px 10px rgba(2, 6, 23, 0.25)",
    shadowMd: "0 8px 20px rgba(2, 6, 23, 0.42), 0 20px 44px rgba(2, 6, 23, 0.36)",
    emeraldRing: "#3C8527",
    emeraldText: "#4ADE32",
    voxelCore: "#4ADE32",
    titaniumUpper: "#526378",
  },
} as const;

export const REQUIRED_8_STATES = [
  "default",
  "hover",
  "focus_visible",
  "active",
  "disabled",
  "loading",
  "empty",
  "error",
] as const;

export type CaliberComponentState = (typeof REQUIRED_8_STATES)[number];

export const CALIBER_KIT_COMPONENTS = [
  "CaliberSquircleBadge",
  "CaliberActionButton",
  "CaliberCalmPill",
  "CaliberCardSurface",
  "CaliberSharedModalSheet",
  "CaliberSegmentedSwitch",
  "CaliberStatusIndicator",
  "CaliberDisclosurePanel",
  "CaliberToastBanner",
  "CaliberSearchCommandBar",
  "CaliberMetricTile",
  "CaliberEmptyErrorState",
] as const;

export type CaliberKitComponentName = (typeof CALIBER_KIT_COMPONENTS)[number];

export const CALIBER_V21_FITTS_FLOORS = {
  android_dp: 48,
  ios_pt: 44,
  web_px: 40,
  desktop_px: 36,
} as const;

export type FittsPlatform = keyof typeof CALIBER_V21_FITTS_FLOORS;

export const DOHERTY_SYNC_FEEDBACK_MAX_MS = 100 as const;
export const DOHERTY_SETTLE_MAX_MS = 400 as const;
export const CHOREOGRAPH_MAX_STAGGER_MS = 300 as const;
export const RUBBER_BAND_DEFAULT_COEFF = 0.55 as const;
const MAX_SPRING_FRAME = 36000;

export const STUDIO_PREVIEW_SPEEDS = [1, 0.25, 0.05] as const;
export type StudioPreviewSpeed = (typeof STUDIO_PREVIEW_SPEEDS)[number];

export type SupportedFps = 30 | 60;

export interface MotionLawSpec {
  readonly id: string;
  readonly name: string;
  readonly duration_ms: number;
  readonly sync_feedback_ms: number;
  readonly reduced_motion_ms: 0;
  readonly rtl_logical: true;
}

export const CALIBER_V21_MOTION_LAWS: readonly MotionLawSpec[] = [
  { id: "11", name: "ConfirmPulse", duration_ms: 240, sync_feedback_ms: 40, reduced_motion_ms: 0, rtl_logical: true },
  { id: "12", name: "SharedElementMorph", duration_ms: 320, sync_feedback_ms: 60, reduced_motion_ms: 0, rtl_logical: true },
  { id: "13", name: "OpticalIconSwap", duration_ms: 180, sync_feedback_ms: 40, reduced_motion_ms: 0, rtl_logical: true },
  { id: "14", name: "RubberBandBoundary", duration_ms: 280, sync_feedback_ms: 16, reduced_motion_ms: 0, rtl_logical: true },
  { id: "15", name: "MaskedDirectionalReveal", duration_ms: 300, sync_feedback_ms: 50, reduced_motion_ms: 0, rtl_logical: true },
  { id: "16", name: "StagedFocusScrim", duration_ms: 260, sync_feedback_ms: 40, reduced_motion_ms: 0, rtl_logical: true },
  { id: "17", name: "FrequencyZeroGate", duration_ms: 0, sync_feedback_ms: 0, reduced_motion_ms: 0, rtl_logical: true },
  { id: "18", name: "FittsHitTargetGuard", duration_ms: 120, sync_feedback_ms: 16, reduced_motion_ms: 0, rtl_logical: true },
  { id: "19", name: "HicksProgressiveDisclosure", duration_ms: 240, sync_feedback_ms: 50, reduced_motion_ms: 0, rtl_logical: true },
  { id: "20", name: "DohertyFlowBudget", duration_ms: 400, sync_feedback_ms: 100, reduced_motion_ms: 0, rtl_logical: true },
] as const;

export interface SpringConfig {
  damping: number;
  stiffness: number;
  mass: number;
}

const DEFAULT_SPRING: SpringConfig = {
  damping: 20,
  stiffness: 240,
  mass: 1,
};

function assertFiniteNumber(value: number, label: string): number {
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new RangeError(`${label} must be a finite number`);
  }
  return value;
}

function assertPositiveFps(fps: number): number {
  assertFiniteNumber(fps, "fps");
  if (fps <= 0) {
    throw new RangeError("fps must be > 0");
  }
  return fps;
}

export function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  if (value <= 0) return 0;
  if (value >= 1) return 1;
  return value;
}

/**
 * Compute concentric outer border radius so R_outer = R_inner + padding.
 */
export function concentricOuterRadius(innerRadiusPx: number, paddingPx: number): number {
  const inner = assertFiniteNumber(innerRadiusPx, "innerRadiusPx");
  const pad = assertFiniteNumber(paddingPx, "paddingPx");
  if (inner < 0 || pad < 0) {
    throw new RangeError("innerRadiusPx and paddingPx must be >= 0");
  }
  const sum = inner + pad;
  if (!Number.isFinite(sum)) {
    throw new RangeError("concentricOuterRadius overflow");
  }
  return sum;
}

/**
 * Studio-only preview speed scaling (100% / 25% / 5%). Production always locks to 1x.
 */
export function resolveStudioPreviewFrame(
  frame: number,
  speed: StudioPreviewSpeed,
  isStudio: boolean,
): number {
  const f = assertFiniteNumber(frame, "frame");
  if (!isStudio) {
    return f;
  }
  if (!STUDIO_PREVIEW_SPEEDS.includes(speed)) {
    throw new RangeError(`Unsupported studio preview speed: ${String(speed)}`);
  }
  return f * speed;
}

interface SpringState {
  cur: number;
  vel: number;
  lastMs: number;
}

interface SpringCacheEntry {
  values: number[];
  state: SpringState;
}

const SPRING_CACHE = new Map<string, SpringCacheEntry>();
const SPRING_CACHE_MAX_KEYS = 64;

function advanceSpringStep(
  state: SpringState,
  to: number,
  nowMs: number,
  c: number,
  m: number,
  k: number,
): SpringState {
  const dt = Math.min(nowMs - state.lastMs, 64.0);
  const v0 = -state.vel;
  const x0 = to - state.cur;
  const zeta = c / (2 * Math.sqrt(k * m));
  const omega0 = Math.sqrt(k / m);
  const t = dt / 1000.0;

  if (zeta < 1) {
    const omega1 = omega0 * Math.sqrt(1 - zeta * zeta);
    const s1 = Math.sin(omega1 * t);
    const c1 = Math.cos(omega1 * t);
    const env = Math.exp(-zeta * omega0 * t);
    const frag = env * (s1 * ((v0 + zeta * omega0 * x0) / omega1) + x0 * c1);
    return {
      cur: to - frag,
      vel: zeta * omega0 * frag - env * (c1 * (v0 + zeta * omega0 * x0) - omega1 * x0 * s1),
      lastMs: nowMs,
    };
  }

  const env = Math.exp(-omega0 * t);
  return {
    cur: to - env * (x0 + (v0 + omega0 * x0) * t),
    vel: env * (v0 * (t * omega0 - 1) + t * x0 * omega0 * omega0),
    lastMs: nowMs,
  };
}

/**
 * Frame-deterministic damped harmonic oscillator matching Remotion spring()
 * and shared/scripts/remotion_math.py at any positive fps (memoized O(1) amortized).
 */
export function sampleDeterministicSpring(
  frame: number,
  fps: number,
  config: Partial<SpringConfig> = {},
): number {
  const fRaw = assertFiniteNumber(frame, "frame");
  const safeFps = assertPositiveFps(fps);
  const damping = assertFiniteNumber(config.damping ?? DEFAULT_SPRING.damping, "damping");
  const stiffness = assertFiniteNumber(config.stiffness ?? DEFAULT_SPRING.stiffness, "stiffness");
  const mass = assertFiniteNumber(config.mass ?? DEFAULT_SPRING.mass, "mass");
  if (damping < 0 || stiffness <= 0 || mass <= 0) {
    throw new RangeError("damping >= 0, stiffness > 0, and mass > 0 are required");
  }
  if (fRaw <= 0) return 0;
  if (fRaw > MAX_SPRING_FRAME) {
    throw new RangeError(`frame exceeds maximum spring sample ceiling (${MAX_SPRING_FRAME})`);
  }

  const key = `${safeFps}|${damping}|${stiffness}|${mass}`;
  let entry = SPRING_CACHE.get(key);
  if (!entry) {
    if (SPRING_CACHE.size >= SPRING_CACHE_MAX_KEYS) {
      const oldest = SPRING_CACHE.keys().next().value;
      if (oldest !== undefined) SPRING_CACHE.delete(oldest);
    }
    entry = { values: [], state: { cur: 0, vel: 0, lastMs: 0 } };
    SPRING_CACHE.set(key, entry);
  }

  const lo = Math.floor(fRaw);
  const frac = fRaw - lo;
  const targetStep = frac > 0 ? lo + 1 : lo;
  while (entry.values.length <= targetStep) {
    const idx = entry.values.length;
    const nowMs = (idx / safeFps) * 1000.0;
    entry.state = advanceSpringStep(entry.state, 1.0, nowMs, damping, mass, stiffness);
    entry.values.push(entry.state.cur);
  }
  if (frac > 0) {
    return entry.values[lo] + (entry.values[lo + 1] - entry.values[lo]) * frac;
  }
  return entry.values[lo];
}

function resolveBoundedDurationMs(durationMs: number | undefined, fallbackMs: number): number {
  if (durationMs === undefined) return fallbackMs;
  const d = assertFiniteNumber(durationMs, "durationMs");
  if (d <= 0) return 0;
  return Math.min(d, DOHERTY_SETTLE_MAX_MS);
}

function resolveProgress(
  frame: number,
  fps: number,
  startFrame: number,
  durationMs: number,
): number {
  const safeFps = assertPositiveFps(fps);
  const elapsed = assertFiniteNumber(frame, "frame") - assertFiniteNumber(startFrame, "startFrame");
  if (durationMs <= 0) return elapsed >= 0 ? 1 : 0;
  if (elapsed <= 0) return 0;
  const totalFrames = (durationMs / 1000.0) * safeFps;
  if (elapsed >= totalFrames) return 1;
  return clamp01(elapsed / totalFrames);
}

/**
 * [17] FrequencyZeroGate: collapses duration to 0ms for high-frequency or reduced-motion paths.
 */
export function applyFrequencyZeroGate<T>(
  highFrequency: boolean,
  reducedMotion: boolean,
  activeValue: T,
  instantValue: T,
  activeDurationMs = 240,
): { durationMs: number; gated: boolean; value: T } {
  if (highFrequency || reducedMotion) {
    return { durationMs: 0, gated: true, value: instantValue };
  }
  return {
    durationMs: resolveBoundedDurationMs(activeDurationMs, 240),
    gated: false,
    value: activeValue,
  };
}

/**
 * [11] ConfirmPulse: tactile micro-pulse without zero-scale pops.
 */
export function evaluateConfirmPulse(
  frame: number,
  fps: number,
  options: {
    startFrame?: number;
    durationMs?: number;
    peakScale?: number;
    reducedMotion?: boolean;
    highFrequency?: boolean;
  } = {},
): { scale: number; opacity: number; transform: string } {
  const identity = { scale: 1, opacity: 1, transform: "scale(1)" };
  if (options.reducedMotion || options.highFrequency) {
    return identity;
  }
  const durationMs = resolveBoundedDurationMs(options.durationMs, 240);
  const p = resolveProgress(frame, fps, options.startFrame ?? 0, durationMs);
  if (p <= 0 || p >= 1) return identity;
  const peak = Math.max(1.01, Math.min(1.12, assertFiniteNumber(options.peakScale ?? 1.04, "peakScale")));
  const wave = Math.sin(p * Math.PI);
  const scale = Number((1 + (peak - 1) * wave).toFixed(5));
  return {
    scale,
    opacity: 1,
    transform: `scale(${scale})`,
  };
}

/**
 * [12] SharedElementMorph: transform/opacity-only interpolation (zero layout properties, no zero-scale pops).
 */
export function evaluateSharedElementMorph(
  frame: number,
  fps: number,
  from: { x: number; y: number; scaleX: number; scaleY: number },
  to: { x: number; y: number; scaleX: number; scaleY: number },
  options: {
    startFrame?: number;
    durationMs?: number;
    reducedMotion?: boolean;
    springConfig?: Partial<SpringConfig>;
  } = {},
): { x: number; y: number; scaleX: number; scaleY: number; opacity: number; transform: string } {
  const fx = assertFiniteNumber(from.x, "from.x");
  const fy = assertFiniteNumber(from.y, "from.y");
  const tx = assertFiniteNumber(to.x, "to.x");
  const ty = assertFiniteNumber(to.y, "to.y");
  const safeFromSX = Math.max(0.5, assertFiniteNumber(from.scaleX, "from.scaleX"));
  const safeFromSY = Math.max(0.5, assertFiniteNumber(from.scaleY, "from.scaleY"));
  const safeToSX = Math.max(0.5, assertFiniteNumber(to.scaleX, "to.scaleX"));
  const safeToSY = Math.max(0.5, assertFiniteNumber(to.scaleY, "to.scaleY"));

  if (options.reducedMotion) {
    return {
      x: tx,
      y: ty,
      scaleX: safeToSX,
      scaleY: safeToSY,
      opacity: 1,
      transform: `translate3d(${tx}px, ${ty}px, 0) scale(${safeToSX}, ${safeToSY})`,
    };
  }

  const startFrame = options.startFrame ?? 0;
  const durationMs = resolveBoundedDurationMs(options.durationMs, 320);
  const p = resolveProgress(frame, fps, startFrame, durationMs);
  const s =
    p <= 0
      ? 0
      : p >= 1
        ? 1
        : clamp01(
            sampleDeterministicSpring(
              frame - startFrame,
              fps,
              options.springConfig ?? { damping: 24, stiffness: 260, mass: 1 },
            ),
          );
  const x = Number((fx + (tx - fx) * s).toFixed(4));
  const y = Number((fy + (ty - fy) * s).toFixed(4));
  const scaleX = Number((safeFromSX + (safeToSX - safeFromSX) * s).toFixed(5));
  const scaleY = Number((safeFromSY + (safeToSY - safeFromSY) * s).toFixed(5));
  return {
    x,
    y,
    scaleX,
    scaleY,
    opacity: 1,
    transform: `translate3d(${x}px, ${y}px, 0) scale(${scaleX}, ${scaleY})`,
  };
}

/**
 * [13] OpticalIconSwap: cross-fade + subtle non-zero micro-scale inside a fixed box.
 */
export function evaluateOpticalIconSwap(
  frame: number,
  fps: number,
  options: { startFrame?: number; durationMs?: number; minScale?: number; reducedMotion?: boolean } = {},
): {
  outgoingOpacity: number;
  outgoingScale: number;
  incomingOpacity: number;
  incomingScale: number;
  outgoingTransform: string;
  incomingTransform: string;
} {
  if (options.reducedMotion) {
    return {
      outgoingOpacity: 0,
      outgoingScale: 1,
      incomingOpacity: 1,
      incomingScale: 1,
      outgoingTransform: "scale(1)",
      incomingTransform: "scale(1)",
    };
  }
  const durationMs = resolveBoundedDurationMs(options.durationMs, 180);
  const p = resolveProgress(frame, fps, options.startFrame ?? 0, durationMs);
  const minScale = Math.max(0.8, Math.min(0.98, assertFiniteNumber(options.minScale ?? 0.86, "minScale")));
  const outgoingOpacity = Number((1 - p).toFixed(4));
  const incomingOpacity = Number(p.toFixed(4));
  const outgoingScale = Number((1 - (1 - minScale) * p).toFixed(5));
  const incomingScale = Number((minScale + (1 - minScale) * p).toFixed(5));
  return {
    outgoingOpacity,
    outgoingScale,
    incomingOpacity,
    incomingScale,
    outgoingTransform: `scale(${outgoingScale})`,
    incomingTransform: `scale(${incomingScale})`,
  };
}

/**
 * [14] RubberBandBoundary: d' = (0.55 * d * R) / (d + 0.55 * R), overflow-safe.
 */
export function rubberBandBoundary(
  distance: number,
  dimension: number,
  coeff: number = RUBBER_BAND_DEFAULT_COEFF,
): number {
  const d = assertFiniteNumber(distance, "distance");
  const r = assertFiniteNumber(dimension, "dimension");
  const c = assertFiniteNumber(coeff, "coeff");
  if (c < 0) {
    throw new RangeError("coeff must be >= 0");
  }
  if (d <= 0 || r <= 0 || c === 0) return 0;
  const m = Math.max(d, r);
  const dm = d / m;
  const rm = r / m;
  const cr = c * rm;
  if (!Number.isFinite(cr)) return d;
  const out = ((cr * dm) / (dm + cr)) * m;
  if (Number.isFinite(out)) return out;
  return Number.isFinite(c * r) ? Math.min(d, c * r) : d;
}

/**
 * [15] MaskedDirectionalReveal: RTL/LTR-logical clip-path wipe.
 */
export function evaluateMaskedDirectionalReveal(
  frame: number,
  fps: number,
  options: { startFrame?: number; durationMs?: number; direction?: "ltr" | "rtl"; reducedMotion?: boolean } = {},
): { progress: number; clipPath: string; opacity: number } {
  if (options.reducedMotion) {
    return { progress: 1, clipPath: "inset(0 0% 0 0%)", opacity: 1 };
  }
  const durationMs = resolveBoundedDurationMs(options.durationMs, 300);
  const p = resolveProgress(frame, fps, options.startFrame ?? 0, durationMs);
  const eased = 1 - Math.pow(1 - p, 3);
  const hiddenPct = Number(((1 - eased) * 100).toFixed(3));
  const dir = options.direction ?? "ltr";
  const clipPath = dir === "rtl" ? `inset(0 0% 0 ${hiddenPct}%)` : `inset(0 ${hiddenPct}% 0 0%)`;
  return {
    progress: Number(eased.toFixed(5)),
    clipPath,
    opacity: p <= 0 ? 0 : 1,
  };
}

/**
 * [16] StagedFocusScrim: backdrop scrim fade + non-zero content scale, always requiring an explicit close control.
 */
export function evaluateStagedFocusScrim(
  frame: number,
  fps: number,
  options: { startFrame?: number; durationMs?: number; maxOpacity?: number; reducedMotion?: boolean } = {},
): { scrimOpacity: number; contentScale: number; contentTransform: string; hasExplicitCloseControl: true } {
  const maxOpacity = Math.max(0.1, Math.min(0.85, assertFiniteNumber(options.maxOpacity ?? 0.48, "maxOpacity")));
  if (options.reducedMotion) {
    return {
      scrimOpacity: maxOpacity,
      contentScale: 1,
      contentTransform: "scale(1)",
      hasExplicitCloseControl: true,
    };
  }
  const durationMs = resolveBoundedDurationMs(options.durationMs, 260);
  const p = resolveProgress(frame, fps, options.startFrame ?? 0, durationMs);
  const eased = 1 - Math.pow(1 - p, 2);
  const contentScale = Number((0.96 + 0.04 * eased).toFixed(5));
  return {
    scrimOpacity: Number((maxOpacity * eased).toFixed(4)),
    contentScale,
    contentTransform: `scale(${contentScale})`,
    hasExplicitCloseControl: true,
  };
}

/**
 * Center-out choreographed stagger delays capped at <= 300ms total.
 * Odd counts put the single center item at 0ms; even counts put the center pair at 0ms.
 */
export function computeCenterStaggerDelaysMs(
  itemCount: number,
  totalCapMs: number = CHOREOGRAPH_MAX_STAGGER_MS,
): number[] {
  if (!Number.isInteger(itemCount) || itemCount < 0) {
    throw new RangeError("itemCount must be a non-negative integer");
  }
  if (itemCount === 0) return [];
  if (itemCount <= 2) return Array(itemCount).fill(0);
  const cap = Math.max(0, Math.min(assertFiniteNumber(totalCapMs, "totalCapMs"), CHOREOGRAPH_MAX_STAGGER_MS));
  const loCenter = Math.floor((itemCount - 1) / 2);
  const hiCenter = Math.ceil((itemCount - 1) / 2);
  const maxDist = loCenter;
  return Array.from({ length: itemCount }, (_, idx) => {
    const dist = Math.min(Math.abs(idx - loCenter), Math.abs(idx - hiCenter));
    return Number(((dist / maxDist) * cap).toFixed(2));
  });
}

/**
 * [18] FittsHitTargetGuard: validates platform minimum hit-target floors.
 */
export function guardFittsHitTarget(
  platform: FittsPlatform,
  size: number,
): { ok: boolean; minRequired: number; effectiveSize: number } {
  if (!Object.prototype.hasOwnProperty.call(CALIBER_V21_FITTS_FLOORS, platform)) {
    throw new RangeError(`Unsupported Fitts platform: ${String(platform)}`);
  }
  const minRequired = CALIBER_V21_FITTS_FLOORS[platform];
  const effectiveSize = assertFiniteNumber(size, "size");
  return { ok: effectiveSize >= minRequired, minRequired, effectiveSize };
}

/**
 * [19] HicksProgressiveDisclosure: enforces max 1 primary CTA per card or screen.
 */
export function guardHicksPrimaryCta(
  primaryCtaCount: number,
): { ok: boolean; maxAllowed: 1; count: number } {
  const ok = Number.isInteger(primaryCtaCount) && primaryCtaCount >= 0 && primaryCtaCount <= 1;
  return { ok, maxAllowed: 1, count: primaryCtaCount };
}

/**
 * [20] DohertyFlowBudget: <= 100ms sync feedback, <= 400ms total settle, and sync <= settle.
 */
export function guardDohertyFlowBudget(
  syncFeedbackMs: number,
  settleMs: number,
): { ok: boolean; syncOk: boolean; settleOk: boolean } {
  const sync = assertFiniteNumber(syncFeedbackMs, "syncFeedbackMs");
  const settle = assertFiniteNumber(settleMs, "settleMs");
  const syncOk = sync >= 0 && sync <= DOHERTY_SYNC_FEEDBACK_MAX_MS;
  const settleOk = settle >= 0 && settle <= DOHERTY_SETTLE_MAX_MS;
  return { ok: syncOk && settleOk && sync <= settle, syncOk, settleOk };
}

const RTL_CHAR_RE = /[\u0591-\u07FF\u08A0-\u08FF\uFB1D-\uFDFD\uFE70-\uFEFC]/;
export const ARABIC_LETTER_RE =
  /[\u0621-\u064A\u066E-\u06D5\u06EE-\u06EF\u06FA-\u06FC\uFB50-\uFDFF\uFE70-\uFEFC]/;
const LTR_SEED_RE =
  /(?:--|#|@|\.(?=[A-Za-z0-9])|-(?=[A-Za-z0-9.]))?[A-Za-z0-9][A-Za-z0-9._%:/+#=-]*(?:\([^()]*\))?/g;
const LTR_CONNECTOR_RE = /^[ \t]*(?:[,=+/:-][ \t]*|[ \t]+)$/;
const TRAILING_PUNCT_RE = /[.,:;!?]+$/;

export interface BidiSegment {
  text: string;
  isLtrToken: boolean;
}

/**
 * Groups contiguous LTR tokens, prefixed CSS tokens (#hex, --var, -1px, .5rem, @media),
 * function calls (useEffect(), calc(...), rgba(...)), and inline-connected expressions
 * (A, B; R_outer = R_inner + padding; flex-direction: row) into ONE <bdi dir="ltr"> run
 * so RTL lines preserve left-to-right reading order (matches bidiRuns.ts semantics).
 * Keeps trailing sentence punctuation outside the LTR run and preserves exact spacing.
 */
export function segmentMixedScriptBdi(text: string): BidiSegment[] {
  if (!text) return [];
  if (!RTL_CHAR_RE.test(text)) {
    return [{ text, isLtrToken: false }];
  }
  const spans: Array<{ start: number; end: number }> = [];
  LTR_SEED_RE.lastIndex = 0;
  let match: RegExpExecArray | null = LTR_SEED_RE.exec(text);
  while (match !== null) {
    const start = match.index;
    const end = match.index + match[0].length;
    const prev = spans.length > 0 ? spans[spans.length - 1] : undefined;
    if (prev && LTR_CONNECTOR_RE.test(text.slice(prev.end, start))) {
      prev.end = end;
    } else {
      spans.push({ start, end });
    }
    match = LTR_SEED_RE.exec(text);
  }
  const segments: BidiSegment[] = [];
  let cursor = 0;
  for (const span of spans) {
    if (span.start > cursor) {
      segments.push({ text: text.slice(cursor, span.start), isLtrToken: false });
    }
    let core = text.slice(span.start, span.end);
    let suffix = "";
    const trailing = core.match(TRAILING_PUNCT_RE);
    if (trailing && !core.endsWith(")")) {
      suffix = trailing[0];
      core = core.slice(0, core.length - suffix.length);
    }
    if (core) {
      segments.push({ text: core, isLtrToken: true });
    }
    if (suffix) {
      segments.push({ text: suffix, isLtrToken: false });
    }
    cursor = span.end;
  }
  if (cursor < text.length) {
    segments.push({ text: text.slice(cursor), isLtrToken: false });
  }
  return segments;
}

/**
 * Wraps each contiguous LTR run in mixed RTL/Arabic text with a single
 * <bdi dir="ltr">...</bdi> span. Only adds U+0020 when directly touching an
 * Arabic letter with no intervening whitespace or punctuation.
 */
export function wrapMixedScriptBdi(text: string): string {
  if (!text || !RTL_CHAR_RE.test(text)) {
    return text;
  }
  const segments = segmentMixedScriptBdi(text);
  let out = "";
  for (let i = 0; i < segments.length; i++) {
    const seg = segments[i];
    if (!seg.isLtrToken) {
      out += seg.text;
      continue;
    }
    const prevChar = out.length > 0 ? out[out.length - 1] : "";
    if (prevChar && ARABIC_LETTER_RE.test(prevChar)) {
      out += " ";
    }
    out += `<bdi dir="ltr">${seg.text}</bdi>`;
    const next = segments[i + 1];
    const nextChar = next && next.text.length > 0 ? next.text[0] : "";
    if (nextChar && ARABIC_LETTER_RE.test(nextChar)) {
      out += " ";
    }
  }
  return out;
}
