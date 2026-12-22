#!/usr/bin/env node
// Evaluates a camera plan with the TypeScript twin (templates/camera_math.ts) in plain Node, for the CI comparison with camera_moves.py.
// Usage: node camera_math_eval.mjs PLAN.json  ->  JSON array of per-frame states on stdout.   Needs Node 22.6+ (type stripping).
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
const here = dirname(fileURLToPath(import.meta.url));
const { evaluate, CAMERA_DEFAULTS } = await import(join(here, "../templates/camera_math.ts"));
if (process.argv[2] === "--defaults") { console.log(JSON.stringify(CAMERA_DEFAULTS)); process.exit(0); }
const plan = JSON.parse(readFileSync(process.argv[2], "utf8"));
console.log(JSON.stringify(Array.from({ length: plan.duration_frames }, (_, f) => evaluate(plan, f))));
