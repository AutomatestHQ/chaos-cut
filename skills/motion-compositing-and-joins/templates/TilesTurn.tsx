// SPDX-License-Identifier: Apache-2.0
// Clean-room single-mount tiled reveal/turn progress helpers and React wrapper.
// Keeps a fixed row-major tile tree with deterministic keys so zero tiles remount across frames.

import React from "react";

export type TileOrigin =
  | "top-left"
  | "top-right"
  | "bottom-left"
  | "bottom-right"
  | "center"
  | "diagonal";

export interface TilesTurnConfig {
  rows: number;
  cols: number;
  stagger?: number;
  origin?: TileOrigin;
  maxAngleDeg?: number;
}

export interface TileTurnState {
  key: string;
  row: number;
  col: number;
  order: number;
  rawProgress: number;
  easedProgress: number;
  rotateYDeg: number;
  opacity: number;
}

function clamp01(value: number): number {
  if (!Number.isFinite(value)) return 0;
  if (value <= 0) return 0;
  if (value >= 1) return 1;
  return value;
}

function smoothstep01(t: number): number {
  const u = clamp01(t);
  return u * u * (3 - 2 * u);
}

function validateGrid(rows: number, cols: number): void {
  if (!Number.isInteger(rows) || rows < 1) {
    throw new RangeError(`rows must be an integer >= 1, got ${rows}`);
  }
  if (!Number.isInteger(cols) || cols < 1) {
    throw new RangeError(`cols must be an integer >= 1, got ${cols}`);
  }
}

function validateStagger(stagger: number): number {
  if (!Number.isFinite(stagger) || stagger < 0 || stagger >= 1) {
    throw new RangeError(`stagger must be finite in [0, 1), got ${stagger}`);
  }
  return stagger;
}

export function tileKey(row: number, col: number): string {
  return `tile-${row}-${col}`;
}

export function normalizedTileOrder(
  row: number,
  col: number,
  rows: number,
  cols: number,
  origin: TileOrigin = "diagonal"
): number {
  validateGrid(rows, cols);
  if (rows === 1 && cols === 1) {
    return 0;
  }
  const maxR = Math.max(1, rows - 1);
  const maxC = Math.max(1, cols - 1);
  if (origin === "top-left" || origin === "diagonal") {
    return (row + col) / (rows - 1 + cols - 1);
  }
  if (origin === "top-right") {
    return (row + (cols - 1 - col)) / (rows - 1 + cols - 1);
  }
  if (origin === "bottom-left") {
    return (rows - 1 - row + col) / (rows - 1 + cols - 1);
  }
  if (origin === "bottom-right") {
    return (rows - 1 - row + (cols - 1 - col)) / (rows - 1 + cols - 1);
  }
  const cr = maxR / 2;
  const cc = maxC / 2;
  const maxDist = Math.hypot(cr, cc) || 1;
  return clamp01(Math.hypot(row - cr, col - cc) / maxDist);
}

export function computeTileProgress(
  overallProgress: number,
  order: number,
  stagger: number = 0.45
): number {
  const s = validateStagger(stagger);
  const p = clamp01(overallProgress);
  const delay = clamp01(order) * s;
  const span = 1 - s;
  return clamp01((p - delay) / span);
}

export function computeTilesTurnGrid(
  overallProgress: number,
  config: TilesTurnConfig
): TileTurnState[] {
  const { rows, cols, stagger = 0.45, origin = "diagonal", maxAngleDeg = 90 } = config;
  validateGrid(rows, cols);
  validateStagger(stagger);
  if (!Number.isFinite(maxAngleDeg)) {
    throw new RangeError(`maxAngleDeg must be finite, got ${maxAngleDeg}`);
  }

  const states: TileTurnState[] = [];
  for (let row = 0; row < rows; row++) {
    for (let col = 0; col < cols; col++) {
      const order = normalizedTileOrder(row, col, rows, cols, origin);
      const rawProgress = computeTileProgress(overallProgress, order, stagger);
      const easedProgress = smoothstep01(rawProgress);
      states.push({
        key: tileKey(row, col),
        row,
        col,
        order,
        rawProgress,
        easedProgress,
        rotateYDeg: (1 - easedProgress) * maxAngleDeg,
        opacity: easedProgress,
      });
    }
  }
  return states;
}

export interface TilesTurnProps extends TilesTurnConfig {
  progress: number;
  width: number;
  height: number;
  perspectivePx?: number;
  renderTile: (tile: TileTurnState) => React.ReactNode;
  style?: React.CSSProperties;
}

export const TilesTurn: React.FC<TilesTurnProps> = ({
  progress,
  rows,
  cols,
  stagger = 0.45,
  origin = "diagonal",
  maxAngleDeg = 90,
  width,
  height,
  perspectivePx = 1200,
  renderTile,
  style,
}) => {
  const tiles = computeTilesTurnGrid(progress, { rows, cols, stagger, origin, maxAngleDeg });
  const tileW = width / cols;
  const tileH = height / rows;

  return (
    <div
      style={{
        position: "relative",
        width,
        height,
        display: "grid",
        gridTemplateColumns: `repeat(${cols}, ${tileW}px)`,
        gridTemplateRows: `repeat(${rows}, ${tileH}px)`,
        ...style,
      }}
    >
      {tiles.map((tile) => (
        <div
          key={tile.key}
          data-tile-key={tile.key}
          style={{
            width: tileW,
            height: tileH,
            opacity: tile.opacity,
            transform: `perspective(${perspectivePx}px) rotateY(${tile.rotateYDeg}deg)`,
            backfaceVisibility: "hidden",
            transformStyle: "preserve-3d",
          }}
        >
          {renderTile(tile)}
        </div>
      ))}
    </div>
  );
};
