#!/usr/bin/env node
// Prints the cells the TypeScript twin draws, for the CI comparison with pixel_transform.py (no Remotion needed; Node 22.6+).
// Usage: node pixel_math_eval.mjs FRAME LEN [--reverse] [--box x0,y0,x1,y1]   ->  JSON [[r,c,"ink"|"accent"], ...]
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
const here = dirname(fileURLToPath(import.meta.url));
const m = await import(join(here, "../templates/pixel_math.ts"));
const a = process.argv.slice(2);
if (a[0] === "--constants") {
  const g = m.V4_GRID;
  console.log(JSON.stringify({ cols: g.cols, rows: g.rows, pitch_x: g.pitchX, pitch_y: g.pitchY, cell_w: g.cellW, cell_h: g.cellH, accent_every: g.accentEvery, len: m.V4_LEN_FRAMES, ink: m.V4_INK, accent: m.V4_ACCENT, seed00: g.seed(0, 0), seed2111: g.seed(21, 11) }));
  process.exit(0);
}
const frame = Number(a[0]), len = Number(a[1]);
const reverse = a.includes("--reverse");
const bi = a.indexOf("--box");
const box = bi >= 0 ? a[bi + 1].split(",").map(Number) : null;
console.log(JSON.stringify(m.wipeCells(frame, len, reverse, box).map((c) => [c.r, c.c, c.kind])));
