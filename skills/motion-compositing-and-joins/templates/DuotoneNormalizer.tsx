// SPDX-License-Identifier: Apache-2.0
// Clean-room SVG feColorMatrix duotone normalizer using Rec.709 luminance weights.
// Maps input black (Y709 = 0) to shadowHex and input white (Y709 = 1) to highlightHex.

import React, { useId } from "react";

export type Rgb01 = [number, number, number];
export type Rgba01 = [number, number, number, number];

export const REC709_LUMA_R = 0.2126;
export const REC709_LUMA_G = 0.7152;
export const REC709_LUMA_B = 0.0722;

export const REC709_WEIGHTS: readonly [number, number, number] = Object.freeze([
  REC709_LUMA_R,
  REC709_LUMA_G,
  REC709_LUMA_B,
]);

function clamp01(value: number): number {
  if (!Number.isFinite(value)) {
    throw new RangeError(`Expected finite channel value, got ${value}`);
  }
  return Math.min(1, Math.max(0, value));
}

export function parseHexRgb(hex: string): Rgb01 {
  const clean = hex.trim().replace(/^#/, "");
  if (/^[0-9a-fA-F]{3}$/.test(clean)) {
    return [
      parseInt(clean[0] + clean[0], 16) / 255,
      parseInt(clean[1] + clean[1], 16) / 255,
      parseInt(clean[2] + clean[2], 16) / 255,
    ];
  }
  if (/^[0-9a-fA-F]{6}$/.test(clean)) {
    return [
      parseInt(clean.slice(0, 2), 16) / 255,
      parseInt(clean.slice(2, 4), 16) / 255,
      parseInt(clean.slice(4, 6), 16) / 255,
    ];
  }
  throw new RangeError(`Invalid hex color: ${hex}`);
}

/**
 * Compute an exact 4x5 row-major SVG feColorMatrix mapping dark -> shadowHex
 * and bright -> highlightHex using Rec.709 luminance weights (0.2126, 0.7152, 0.0722).
 * When intensity < 1, linearly blends from the identity matrix.
 */
export function computeDuotoneMatrix(
  shadowHex: string,
  highlightHex: string,
  intensity: number = 1
): number[] {
  const t = clamp01(intensity);
  const [sr, sg, sb] = parseHexRgb(shadowHex);
  const [hr, hg, hb] = parseHexRgb(highlightHex);
  const dr = hr - sr;
  const dg = hg - sg;
  const db = hb - sb;

  const duo = [
    dr * REC709_LUMA_R, dr * REC709_LUMA_G, dr * REC709_LUMA_B, 0, sr,
    dg * REC709_LUMA_R, dg * REC709_LUMA_G, dg * REC709_LUMA_B, 0, sg,
    db * REC709_LUMA_R, db * REC709_LUMA_G, db * REC709_LUMA_B, 0, sb,
    0,                  0,                  0,                  1, 0,
  ];

  if (t === 1) {
    return duo;
  }

  const identity = [
    1, 0, 0, 0, 0,
    0, 1, 0, 0, 0,
    0, 0, 1, 0, 0,
    0, 0, 0, 1, 0,
  ];
  return duo.map((val, idx) => identity[idx] + (val - identity[idx]) * t);
}

export function formatColorMatrixValues(matrix: readonly number[], precision: number = 6): string {
  if (matrix.length !== 20) {
    throw new RangeError(`Expected 20-element 4x5 matrix, got length ${matrix.length}`);
  }
  return matrix
    .map((n) => {
      if (!Number.isFinite(n)) {
        throw new RangeError(`Matrix entry must be finite, got ${n}`);
      }
      return n.toFixed(precision);
    })
    .join(" ");
}

export function applyColorMatrix(matrix: readonly number[], rgba: Rgba01): Rgba01 {
  if (matrix.length !== 20) {
    throw new RangeError(`Expected 20-element 4x5 matrix, got length ${matrix.length}`);
  }
  const [r, g, b, a] = rgba;
  return [
    matrix[0] * r + matrix[1] * g + matrix[2] * b + matrix[3] * a + matrix[4],
    matrix[5] * r + matrix[6] * g + matrix[7] * b + matrix[8] * a + matrix[9],
    matrix[10] * r + matrix[11] * g + matrix[12] * b + matrix[13] * a + matrix[14],
    matrix[15] * r + matrix[16] * g + matrix[17] * b + matrix[18] * a + matrix[19],
  ];
}

export interface DuotoneNormalizerProps {
  shadowHex: string;
  highlightHex: string;
  intensity?: number;
  width?: number | string;
  height?: number | string;
  children: React.ReactNode;
  style?: React.CSSProperties;
}

export const DuotoneNormalizer: React.FC<DuotoneNormalizerProps> = ({
  shadowHex,
  highlightHex,
  intensity = 1,
  width = "100%",
  height = "100%",
  children,
  style,
}) => {
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, "");
  const filterId = `cc-duotone-${id}`;
  const matrix = computeDuotoneMatrix(shadowHex, highlightHex, intensity);
  const values = formatColorMatrixValues(matrix);

  return (
    <div style={{ position: "relative", width, height, ...style }}>
      <svg
        width={0}
        height={0}
        aria-hidden="true"
        style={{ position: "absolute", width: 0, height: 0, pointerEvents: "none" }}
      >
        <defs>
          <filter id={filterId} colorInterpolationFilters="sRGB">
            <feColorMatrix type="matrix" values={values} />
          </filter>
        </defs>
      </svg>
      <div style={{ width: "100%", height: "100%", filter: `url(#${filterId})` }}>
        {children}
      </div>
    </div>
  );
};
