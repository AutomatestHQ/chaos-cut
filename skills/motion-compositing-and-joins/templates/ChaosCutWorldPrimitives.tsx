// Clean-room OKLab color-world primitives for ChaosCut motion-graphics stages.
// Idea credit: color-world separation and luminance-gated finishing studied from
// Leonxlnx/cinetic v3.0.0 (MIT); 0 source lines copied.
// Math: Bjorn Ottosson OKLab forward/inverse matrices and Rec.709 relative luminance.
// Presenter A-roll plates keep house `picture.grain = "none"`; AntiBandingDither and
// LuminanceGatedGrain target synthetic motion-graphics stage grounds only.

import React, { useId } from "react";
import { AbsoluteFill, useCurrentFrame } from "remotion";

export interface OklabColor {
  L: number;
  a: number;
  b: number;
}

export type Rgb01 = [number, number, number];

export interface BisquareStop {
  positionPct: number;
  weight: number;
  color: string;
}

export const DARK_FLOOR_MIN_HEX = "#08090C";
export const HOUSE_DARK_FLOOR_HEX = "#141820";
export const LIGHT_GRAIN_DISABLE_Y709 = 0.6;
export const DARK_STAGE_DEFAULT_LIFT = 0.14;
export const DARK_STAGE_MAX_LIFT = 0.3;
export const LIGHT_STAGE_DEFAULT_LIFT = 0.025;
export const LIGHT_STAGE_MAX_LIFT = 0.04;
export const BISQUARE_STOP_COUNT = 9;
export const DITHER_BASE_FREQUENCY = 1.1;
export const DITHER_SEED_MOD = 48;
export const DITHER_OPACITY_SCALE = 0.07;
export const GRAIN_BASE_FREQUENCY = 0.85;
export const GRAIN_OCTAVES = 2;
export const GRAIN_SEED_MOD = 8;
export const GRAIN_DEFAULT_AMOUNT = 0.015;

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  if (value <= 0) return 0;
  if (value >= 1) return 1;
  return value;
}

function posMod(n: number, mod: number): number {
  const m = Math.floor(n) % mod;
  return m < 0 ? m + mod : m;
}

export function srgbChannelToLinear(channel: number): number {
  const c = clamp01(channel);
  return c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
}

export function linearToSrgbChannel(channel: number): number {
  const c = clamp01(channel);
  return c <= 0.0031308 ? 12.92 * c : 1.055 * Math.pow(c, 1 / 2.4) - 0.055;
}

export function parseHexRgb(hex: string): Rgb01 {
  const clean = hex.trim().replace(/^#/, "");
  if (/^[0-9a-fA-F]{3}$/.test(clean)) {
    const r = parseInt(clean[0] + clean[0], 16) / 255;
    const g = parseInt(clean[1] + clean[1], 16) / 255;
    const b = parseInt(clean[2] + clean[2], 16) / 255;
    return [r, g, b];
  }
  if (/^[0-9a-fA-F]{6}$/.test(clean)) {
    const r = parseInt(clean.slice(0, 2), 16) / 255;
    const g = parseInt(clean.slice(2, 4), 16) / 255;
    const b = parseInt(clean.slice(4, 6), 16) / 255;
    return [r, g, b];
  }
  throw new Error(`Invalid hex color: ${hex}`);
}

export function rgb01ToHex(rgb: Rgb01): string {
  const toByte = (c: number) =>
    Math.round(clamp01(c) * 255)
      .toString(16)
      .padStart(2, "0")
      .toUpperCase();
  return `#${toByte(rgb[0])}${toByte(rgb[1])}${toByte(rgb[2])}`;
}

export function relativeLuminance709(color: string | Rgb01): number {
  const [r, g, b] = typeof color === "string" ? parseHexRgb(color) : color;
  const rl = srgbChannelToLinear(r);
  const gl = srgbChannelToLinear(g);
  const bl = srgbChannelToLinear(b);
  return 0.2126 * rl + 0.7152 * gl + 0.0722 * bl;
}

export function srgbToOklab(r: number, g: number, b: number): OklabColor {
  const rl = srgbChannelToLinear(r);
  const gl = srgbChannelToLinear(g);
  const bl = srgbChannelToLinear(b);

  const l = 0.4122214708 * rl + 0.5363325363 * gl + 0.0514459929 * bl;
  const m = 0.2119034982 * rl + 0.6806995451 * gl + 0.1073969566 * bl;
  const s = 0.0883024619 * rl + 0.2817188376 * gl + 0.6299787005 * bl;

  const l_ = Math.cbrt(l);
  const m_ = Math.cbrt(m);
  const s_ = Math.cbrt(s);

  return {
    L: 0.2104542553 * l_ + 0.793617785 * m_ - 0.0040720468 * s_,
    a: 1.9779984951 * l_ - 2.428592205 * m_ + 0.4505937099 * s_,
    b: 0.0259040371 * l_ + 0.7827717662 * m_ - 0.808675766 * s_,
  };
}

export function oklabToSrgb(lab: OklabColor): Rgb01 {
  const l_ = lab.L + 0.3963377774 * lab.a + 0.2158037573 * lab.b;
  const m_ = lab.L - 0.1055613458 * lab.a - 0.0638541728 * lab.b;
  const s_ = lab.L - 0.0894841775 * lab.a - 1.291485548 * lab.b;

  const l = l_ * l_ * l_;
  const m = m_ * m_ * m_;
  const s = s_ * s_ * s_;

  const rl = 4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s;
  const gl = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s;
  const bl = -0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s;

  return [
    linearToSrgbChannel(rl),
    linearToSrgbChannel(gl),
    linearToSrgbChannel(bl),
  ];
}

export function mixOklabHex(hexA: string, hexB: string, t: number): string {
  const k = clamp01(t);
  const [ra, ga, ba] = parseHexRgb(hexA);
  const [rb, gb, bb] = parseHexRgb(hexB);
  const la = srgbToOklab(ra, ga, ba);
  const lb = srgbToOklab(rb, gb, bb);
  const mixed: OklabColor = {
    L: la.L + (lb.L - la.L) * k,
    a: la.a + (lb.a - la.a) * k,
    b: la.b + (lb.b - la.b) * k,
  };
  return rgb01ToHex(oklabToSrgb(mixed));
}

export function liftOklabHex(hex: string, deltaL: number): string {
  const [r, g, b] = parseHexRgb(hex);
  const lab = srgbToOklab(r, g, b);
  return rgb01ToHex(
    oklabToSrgb({
      L: clamp01(lab.L + deltaL),
      a: lab.a,
      b: lab.b,
    })
  );
}

export function clampDarkFloorHex(hex: string): string {
  const [r, g, b] = parseHexRgb(hex);
  if (r === 0 && g === 0 && b === 0) {
    return DARK_FLOOR_MIN_HEX;
  }
  const [fr, fg, fb] = parseHexRgb(DARK_FLOOR_MIN_HEX);
  if (r < fr && g < fg && b < fb) {
    return DARK_FLOOR_MIN_HEX;
  }
  return rgb01ToHex([r, g, b]);
}

export function bisquareWeight(t: number): number {
  const u = clamp01(t);
  const inner = 1 - u * u;
  return inner * inner;
}

export function buildBisquareStops(
  baseColor: string = HOUSE_DARK_FLOOR_HEX,
  lift?: number
): BisquareStop[] {
  const clampedBase = clampDarkFloorHex(baseColor);
  const y709 = relativeLuminance709(clampedBase);
  const isLight = y709 >= LIGHT_GRAIN_DISABLE_Y709;
  const maxLift = isLight ? LIGHT_STAGE_MAX_LIFT : DARK_STAGE_MAX_LIFT;
  const defaultLift = isLight ? LIGHT_STAGE_DEFAULT_LIFT : DARK_STAGE_DEFAULT_LIFT;
  const rawLift = lift === undefined ? defaultLift : lift;
  const effectiveLift = Math.min(Math.max(0, Number.isFinite(rawLift) ? rawLift : defaultLift), maxLift);

  const stops: BisquareStop[] = [];
  for (let i = 0; i < BISQUARE_STOP_COUNT; i++) {
    const t = i / (BISQUARE_STOP_COUNT - 1);
    const w = bisquareWeight(t);
    stops.push({
      positionPct: Math.round(t * 10000) / 100,
      weight: w,
      color: liftOklabHex(clampedBase, effectiveLift * w),
    });
  }
  return stops;
}

export function antiBandingDitherParams(
  frame: number,
  amount: number = 1
): { baseFrequency: number; numOctaves: number; seed: number; opacity: number } {
  return {
    baseFrequency: DITHER_BASE_FREQUENCY,
    numOctaves: 1,
    seed: posMod(frame, DITHER_SEED_MOD),
    opacity: DITHER_OPACITY_SCALE * clamp01(amount),
  };
}

export function shouldRenderGrain(bgColorHex: string): boolean {
  return relativeLuminance709(bgColorHex) < LIGHT_GRAIN_DISABLE_Y709;
}

export function luminanceGatedGrainParams(
  frame: number,
  bgColorHex: string,
  amount: number = GRAIN_DEFAULT_AMOUNT
): { baseFrequency: number; numOctaves: number; seed: number; opacity: number } | null {
  if (!shouldRenderGrain(bgColorHex)) {
    return null;
  }
  return {
    baseFrequency: GRAIN_BASE_FREQUENCY,
    numOctaves: GRAIN_OCTAVES,
    seed: posMod(frame, GRAIN_SEED_MOD),
    opacity: clamp01(amount),
  };
}

export interface BisquareStageGroundProps {
  /** Base stage color. Pure #000000 clamps to #08090C; default #141820 matches house 3.8 IRE floor. */
  baseColor?: string;
  /** OKLab lightness lift at center. Dark default 0.14 (cap 0.30); light default 0.025 (cap 0.04). */
  lift?: number;
  cxPct?: number;
  cyPct?: number;
  radiusPct?: number;
  style?: React.CSSProperties;
}

export const BisquareStageGround: React.FC<BisquareStageGroundProps> = ({
  baseColor = HOUSE_DARK_FLOOR_HEX,
  lift,
  cxPct = 50,
  cyPct = 50,
  radiusPct = 78,
  style,
}) => {
  const stops = buildBisquareStops(baseColor, lift);
  const stopExpr = stops.map((s) => `${s.color} ${s.positionPct}%`).join(", ");
  const background = `radial-gradient(${radiusPct}% ${radiusPct}% at ${cxPct}% ${cyPct}%, ${stopExpr})`;
  return <AbsoluteFill style={{ background, ...style }} />;
};

export interface AntiBandingDitherProps {
  /** Normalized strength multiplier; final overlay opacity = 0.07 * amount. */
  amount?: number;
  /** Optional explicit frame override for deterministic tests. */
  frame?: number;
}

export const AntiBandingDither: React.FC<AntiBandingDitherProps> = ({
  amount = 1,
  frame,
}) => {
  const currentFrame = useCurrentFrame();
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const params = antiBandingDitherParams(frame ?? currentFrame, amount);
  const filterId = `cc-dither-${id}`;

  return (
    <AbsoluteFill style={{ pointerEvents: "none", mixBlendMode: "overlay", opacity: params.opacity }}>
      <svg width="100%" height="100%" style={{ display: "block" }}>
        <filter id={filterId} x="0%" y="0%" width="100%" height="100%">
          <feTurbulence
            type="fractalNoise"
            baseFrequency={params.baseFrequency}
            numOctaves={params.numOctaves}
            seed={params.seed}
            stitchTiles="stitch"
          />
          <feColorMatrix type="saturate" values="0" />
        </filter>
        <rect width="100%" height="100%" filter={`url(#${filterId})`} />
      </svg>
    </AbsoluteFill>
  );
};

export interface LuminanceGatedGrainProps {
  /** Stage background hex used for the Rec.709 luminance gate (disabled at Y709 >= 0.60). */
  bgColor: string;
  /** Overlay opacity when enabled (default 0.015). */
  amount?: number;
  /** Optional explicit frame override for deterministic tests. */
  frame?: number;
}

export const LuminanceGatedGrain: React.FC<LuminanceGatedGrainProps> = ({
  bgColor,
  amount = GRAIN_DEFAULT_AMOUNT,
  frame,
}) => {
  const currentFrame = useCurrentFrame();
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const params = luminanceGatedGrainParams(frame ?? currentFrame, bgColor, amount);
  if (params === null) {
    return null;
  }
  const filterId = `cc-grain-${id}`;

  return (
    <AbsoluteFill style={{ pointerEvents: "none", mixBlendMode: "overlay", opacity: params.opacity }}>
      <svg width="100%" height="100%" style={{ display: "block" }}>
        <filter id={filterId} x="0%" y="0%" width="100%" height="100%">
          <feTurbulence
            type="fractalNoise"
            baseFrequency={params.baseFrequency}
            numOctaves={params.numOctaves}
            seed={params.seed}
            stitchTiles="stitch"
          />
          <feColorMatrix type="saturate" values="0" />
        </filter>
        <rect width="100%" height="100%" filter={`url(#${filterId})`} />
      </svg>
    </AbsoluteFill>
  );
};
