#!/usr/bin/env node
// Regenerates tests/fixtures/camera_fx/remotion_goldens.json from the REAL Remotion package.
// Usage: node gen_remotion_goldens.mjs REMOTION_PROJECT_DIR OUT.json     (REMOTION_PROJECT_DIR has node_modules/remotion)
// The Python ports (shared/scripts/remotion_math.py) and the dependency-free TS mirrors (templates/camera_math.ts,
// skills/pixel-transform-intro/templates/pixel_math.ts) are checked against this file in CI, so nothing there needs Remotion installed.
import { createRequire } from "node:module";
import { writeFileSync, readFileSync } from "node:fs";
import { join } from "node:path";

const [dir, out] = process.argv.slice(2);
if (!dir || !out) { console.error("usage: gen_remotion_goldens.mjs REMOTION_PROJECT_DIR OUT.json"); process.exit(2); }
const require = createRequire(join(dir, "package.json"));
const { spring, random } = require("remotion");
const version = JSON.parse(readFileSync(join(dir, "node_modules/remotion/package.json"), "utf8")).version;

// every spring config the v4 Control render and the house camera defaults use
const CONFIGS = [
  { damping: 14, stiffness: 180, mass: 0.6 }, // punch-in / cold-open scale
  { damping: 200, stiffness: 180, mass: 0.6 }, // release (critically damped)
  { damping: 11, stiffness: 180, mass: 0.6 }, // caption pop
  { damping: 10, stiffness: 180, mass: 0.6 },
  { damping: 12, stiffness: 180, mass: 0.6 },
  { damping: 9, stiffness: 180, mass: 0.6 },
  { damping: 9, stiffness: 220, mass: 0.5 }, // kinetic word / sprite pop
  { damping: 16, stiffness: 200, mass: 1 }, // split panel in
  { damping: 200, stiffness: 100, mass: 1 }, // default stiffness, critically damped
  { damping: 10, stiffness: 100, mass: 1 }, // Remotion defaults
];
const FPS = 30, FRAMES = 150;
const springs = CONFIGS.map((c) => ({ ...c, fps: FPS, values: Array.from({ length: FRAMES + 1 }, (_, f) => spring({ frame: f, fps: FPS, config: c })) }));

const seeds = [];
for (let r = 0; r < 22; r++) for (let c = 0; c < 12; c++) seeds.push(`w${r}-${c}`);       // PixelWipe order
for (let k = 0; k < 120; k++) seeds.push(`pr${k}`);                                           // split-panel reveal
for (let f = 0; f < 150; f++) seeds.push(`cx${f}`, `cy${f}`, `x${f}`, `y${f}`);        // shakes
const rnd = Object.fromEntries(seeds.map((s) => [s, random(s)]));
const numeric = Object.fromEntries([1, 2.5, 7].map((n) => [String(n), random(n)]));

writeFileSync(out, JSON.stringify({ remotion_version: version, fps: FPS, springs, random: rnd, random_numeric: numeric }));
console.log(`wrote ${out}: remotion ${version}, ${springs.length} springs x ${FRAMES + 1} frames, ${seeds.length} seeds`);
