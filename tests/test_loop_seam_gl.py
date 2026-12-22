#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for phase_loop, loop_seam_check --phase-report, and GLViewPool/DuotoneNormalizer/TilesTurn."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
AMBIENT_SCRIPTS = ROOT / "skills/ambient-background-package/scripts"
QA_SCRIPTS = ROOT / "skills/video-qa-gate/scripts"
TPL_DIR = ROOT / "skills/motion-compositing-and-joins/templates"

sys.path.insert(0, str(AMBIENT_SCRIPTS))
sys.path.insert(0, str(QA_SCRIPTS))

import loop_seam_check  # noqa: E402
import phase_loop  # noqa: E402

HAVE_FFMPEG = bool(shutil.which("ffmpeg"))
HAVE_NODE = bool(shutil.which("node"))

OWNED_FILES = (
    AMBIENT_SCRIPTS / "phase_loop.py",
    QA_SCRIPTS / "loop_seam_check.py",
    TPL_DIR / "GLViewPool.tsx",
    TPL_DIR / "DuotoneNormalizer.tsx",
    TPL_DIR / "TilesTurn.tsx",
    Path(__file__).resolve(),
)


def _extract_pure_ts(tsx_path: Path, stop_marker: str) -> str:
    src = tsx_path.read_text(encoding="utf-8")
    if stop_marker not in src:
        raise AssertionError(f"Marker {stop_marker!r} not found in {tsx_path}")
    pure = src.split(stop_marker, 1)[0]
    lines = [ln for ln in pure.splitlines() if not ln.startswith("import ")]
    return "\n".join(lines) + "\n"


def _run_node_ts(module_name: str, pure_ts: str, driver_js: str) -> dict:
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node runtime required")
    script = f"""
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import {{ pathToFileURL }} from "node:url";

const tmpFile = path.join(os.tmpdir(), "{module_name}_" + process.pid + "_" + Date.now() + ".ts");
fs.writeFileSync(tmpFile, {json.dumps(pure_ts)}, "utf8");
try {{
  const mod = await import(pathToFileURL(tmpFile).href);
  {driver_js}
}} finally {{
  if (fs.existsSync(tmpFile)) {{
    fs.unlinkSync(tmpFile);
  }}
}}
"""
    proc = subprocess.run(
        [node, "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", script],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Node test failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    return json.loads(proc.stdout.strip().splitlines()[-1])


def _write_synthetic_video(path: Path, frames: np.ndarray, fps: int = 30) -> None:
    h, w = frames.shape[1], frames.shape[2]
    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-threads", "2",
        "-f", "rawvideo", "-pix_fmt", "gray",
        "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
        "-c:v", "ffv1", str(path),
    ]
    subprocess.run(cmd, input=frames.astype(np.uint8).tobytes(), check=True, timeout=60)


class TestPhaseLoop(unittest.TestCase):
    def test_exact_wrap_periodicity_at_30_and_60_fps(self) -> None:
        for fps, dur in ((30, 2.0), (60, 2.0), (60, 4.0)):
            period = phase_loop.period_frames_for_duration(dur, fps=fps)
            terms = (
                phase_loop.HarmonicTerm(cycles=1, amplitude=0.7, kind="sin"),
                phase_loop.HarmonicTerm(cycles=3, amplitude=0.3, phase_offset=0.4, kind="cos"),
            )
            res = phase_loop.build_phase_loop(period, terms, fps=fps, offset=0.25, loops_check=5)
            self.assertTrue(res["ok"], res)
            val = res["validation"]
            self.assertEqual(val["period_frames"], period)
            self.assertLessEqual(val["closure_error"], 1e-12)
            self.assertLessEqual(val["drift_error"], 1e-12)
            self.assertEqual(phase_loop.phase_angle(0, period), phase_loop.phase_angle(period, period))
            self.assertAlmostEqual(
                phase_loop.phase_angle(period // 2, period),
                math.pi,
                places=12,
            )

    def test_rejects_fractional_cycles_and_shimmer_drift(self) -> None:
        with self.assertRaises(ValueError):
            phase_loop.HarmonicTerm(cycles=1.5)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            phase_loop.validate_integer_cycles(2.25)
        with self.assertRaises(ValueError):
            phase_loop.validate_integer_cycles(0)
        with self.assertRaises(ValueError):
            phase_loop.period_frames_for_duration(1.01, fps=30)

        # Non-periodic drifting function (1.25 cycles) fails both closure and multi-loop drift
        drifting = phase_loop.validate_phase_loop(
            lambda f: math.sin(2.0 * math.pi * 1.25 * f / 60.0),
            60,
            loops=2,
        )
        self.assertFalse(drifting["ok"])
        self.assertGreater(drifting["closure_error"], 0.9)
        self.assertGreater(drifting["drift_error"], 0.9)

        # Half-integer cycles (1.5) match f(period)==f(0) accidentally yet fail drift check
        half_cycle = phase_loop.validate_phase_loop(
            lambda f: math.sin(2.0 * math.pi * 1.5 * f / 60.0),
            60,
            loops=2,
        )
        self.assertFalse(half_cycle["ok"])
        self.assertGreater(half_cycle["drift_error"], 0.9)

    def test_cli_json_output(self) -> None:
        proc = subprocess.run(
            [
                sys.executable,
                str(AMBIENT_SCRIPTS / "phase_loop.py"),
                "--fps", "60",
                "--duration-s", "2.0",
                "--cycles", "1",
                "--json",
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["period_frames"], 120)
        self.assertEqual(data["sample_count"], 120)
        self.assertLessEqual(data["validation"]["closure_error"], 1e-12)
        self.assertLessEqual(data["validation"]["seam_ratio"], 1.5)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg required")
class TestLoopSeamCheckPhaseReport(unittest.TestCase):
    def setUp(self) -> None:
        self._td = tempfile.TemporaryDirectory(prefix="cc-loop-seam-")
        self.addCleanup(self._td.cleanup)
        self.dir = Path(self._td.name)

    def _make_seamless_and_hardcut(self) -> tuple[Path, Path]:
        n, h, w = 60, 48, 64
        yy = np.linspace(0, 1, h, dtype=np.float64)[None, :, None]
        seamless = np.empty((n, h, w), dtype=np.uint8)
        hardcut = np.empty((n, h, w), dtype=np.uint8)
        for i in range(n):
            ph = phase_loop.phase_angle(i, n)
            smooth_val = 128.0 + 70.0 * math.sin(ph)
            seamless[i] = np.clip(smooth_val + 20.0 * yy[0], 0, 255).astype(np.uint8)
            ramp_val = 30.0 + (180.0 * i) / (n - 1)
            hardcut[i] = np.clip(ramp_val + 10.0 * yy[0], 0, 255).astype(np.uint8)

        p_ok = self.dir / "seamless.mkv"
        p_bad = self.dir / "hardcut.mkv"
        _write_synthetic_video(p_ok, seamless, fps=30)
        _write_synthetic_video(p_bad, hardcut, fps=30)
        return p_ok, p_bad

    def test_seamless_passes_and_hardcut_fails_with_phase_report_json(self) -> None:
        p_ok, p_bad = self._make_seamless_and_hardcut()

        r_ok = subprocess.run(
            [sys.executable, str(QA_SCRIPTS / "loop_seam_check.py"), str(p_ok), "--phase-report"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
        rep_ok = json.loads(r_ok.stdout)
        self.assertTrue(rep_ok["ok"], rep_ok)
        self.assertFalse(rep_ok["hard_seam_detected"], rep_ok)
        self.assertLessEqual(rep_ok["seam_jump_ratio"], rep_ok["max_ratio_limit"])
        self.assertEqual(rep_ok["frame_count"], 60)

        out_json = self.dir / "sub" / "hardcut_report.json"
        r_bad = subprocess.run(
            [
                sys.executable,
                str(QA_SCRIPTS / "loop_seam_check.py"),
                str(p_bad),
                "--phase-report",
                str(out_json),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(r_bad.returncode, 1, r_bad.stdout + r_bad.stderr)
        self.assertIn("seam_step=", r_bad.stdout)
        rep_bad = json.loads(out_json.read_text(encoding="utf-8"))
        self.assertFalse(rep_bad["ok"], rep_bad)
        self.assertTrue(rep_bad["hard_seam_detected"], rep_bad)
        self.assertGreater(rep_bad["boundary_mad"], 100.0)
        self.assertGreater(rep_bad["seam_jump_ratio"], rep_bad["max_ratio_limit"])

    def test_default_cli_output_remains_backward_compatible(self) -> None:
        p_ok, _ = self._make_seamless_and_hardcut()
        r = subprocess.run(
            [sys.executable, str(QA_SCRIPTS / "loop_seam_check.py"), str(p_ok)],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout.strip(), r"^seam_step=\d+\.\d+ median_step=\d+\.\d+ ratio=\d+\.\d+ limit=\d+\.\d+$")

    def test_phase_report_rejects_single_frame(self) -> None:
        with self.assertRaises(ValueError):
            loop_seam_check.phase_report(np.zeros((1, 8, 8), dtype=np.float32), 1.5)


@unittest.skipUnless(HAVE_NODE, "node required")
class TestMotionGLTemplatesViaNode(unittest.TestCase):
    def test_gl_view_pool_reuse_cap_recovery_and_zero_leak(self) -> None:
        tsx = TPL_DIR / "GLViewPool.tsx"
        src = tsx.read_text(encoding="utf-8")
        self.assertIn("event.preventDefault();", src)
        self.assertIn('canvas.removeEventListener("webglcontextlost", handleLost);', src)
        self.assertIn('canvas.removeEventListener("webglcontextrestored", handleRestored);', src)
        self.assertIn("pool.release(slotKey);", src)
        self.assertNotIn("2d", src)

        pure_ts = _extract_pure_ts(tsx, "export interface GLViewPoolCanvasProps")
        driver = """
assert.throws(() => new mod.GLViewPool({ maxActive: 0 }), RangeError);
assert.throws(() => new mod.GLViewPool({ maxActive: 3 }), RangeError);

const disposed = [];
const pool = new mod.GLViewPool({
  maxActive: 2,
  onCreate: (k) => ({ createdFor: k }),
  onDispose: (_res, k) => disposed.push(k),
});

const a = pool.acquire("a");
assert.equal(a.reused, false);
const b = pool.acquire("b");
assert.equal(b.reused, false);
assert.equal(pool.stats().activeCount, 2);
assert.equal(pool.tryAcquire("c"), null);
assert.throws(() => pool.acquire("c"), /cap reached/);

// Releasing "a" allows "c" to reuse the pooled slot while keeping live slots <= 2.
assert.equal(pool.release("a"), true);
const c = pool.acquire("c");
assert.equal(c.reused, true);
assert.equal(c.evictedKey, "a");
assert.equal(c.slot.id, a.slot.id);
assert.equal(pool.stats().liveSlotCount, 2);
assert.equal(pool.stats().totalCreated, 2);

// Context-loss recovery in place.
assert.equal(pool.markLost("c"), true);
assert.equal(c.slot.lost, true);
assert.equal(pool.markRestored("c"), true);
assert.equal(c.slot.lost, false);
assert.equal(c.slot.restoreCount, 1);

// Releasing a lost slot disposes it instead of recycling a broken context.
assert.equal(pool.markLost("b"), true);
assert.equal(pool.release("b"), true);
assert.deepEqual(disposed, ["a", "b"]);

// Idempotent double release and zero leak after release/dispose.
assert.equal(pool.release("b"), false);
assert.equal(pool.release("c"), true);
assert.equal(pool.stats().leakedCount, 0);
pool.disposeAll();
assert.equal(pool.stats().liveSlotCount, 0);

// Singleton cap enforcement and reset.
mod.resetGLViewPool();
const s1 = mod.getGLViewPool(1);
assert.equal(s1, mod.getGLViewPool(1));
assert.throws(() => mod.getGLViewPool(2), RangeError);
assert.equal(s1.acquire("only").reused, false);
assert.equal(s1.tryAcquire("second"), null);
mod.resetGLViewPool();

// Idle slot marked lost must be disposed immediately.
const p2 = new mod.GLViewPool({
  maxActive: 1,
  onCreate: (k) => ({ k }),
  onDispose: (_r, k) => disposed.push("idle-" + k),
});
p2.acquire("x");
p2.release("x");
assert.equal(p2.markLost("x"), true);
assert.equal(p2.stats().liveSlotCount, 0);
assert.ok(disposed.includes("idle-x"));

console.log(JSON.stringify({ ok: true }));
"""
        res = _run_node_ts("cc_gl_pool", pure_ts, driver)
        self.assertTrue(res["ok"])

    def test_duotone_normalizer_matrix_endpoints_and_rec709_weights(self) -> None:
        tsx = TPL_DIR / "DuotoneNormalizer.tsx"
        src = tsx.read_text(encoding="utf-8")
        self.assertIn("feColorMatrix", src)
        self.assertIn('colorInterpolationFilters="sRGB"', src)

        pure_ts = _extract_pure_ts(tsx, "export interface DuotoneNormalizerProps")
        driver = """
const shadowHex = "#102040";
const highlightHex = "#F0C080";
const sRgb = mod.parseHexRgb(shadowHex);
const hRgb = mod.parseHexRgb(highlightHex);
const m = mod.computeDuotoneMatrix(shadowHex, highlightHex);
assert.equal(m.length, 20);

const approx = (a, b, tol = 1e-9) => assert.ok(Math.abs(a - b) <= tol, `${a} != ${b}`);

const outBlack = mod.applyColorMatrix(m, [0, 0, 0, 0.75]);
approx(outBlack[0], sRgb[0]);
approx(outBlack[1], sRgb[1]);
approx(outBlack[2], sRgb[2]);
approx(outBlack[3], 0.75);

const outWhite = mod.applyColorMatrix(m, [1, 1, 1, 0.5]);
approx(outWhite[0], hRgb[0]);
approx(outWhite[1], hRgb[1]);
approx(outWhite[2], hRgb[2]);
approx(outWhite[3], 0.5);

// Verify exact Rec.709 weights on pure primaries.
for (const [vec, weight] of [
  [[1, 0, 0, 1], 0.2126],
  [[0, 1, 0, 1], 0.7152],
  [[0, 0, 1, 1], 0.0722],
]) {
  const out = mod.applyColorMatrix(m, vec);
  for (let c = 0; c < 3; c++) {
    approx(out[c], sRgb[c] + weight * (hRgb[c] - sRgb[c]));
  }
  approx(out[3], 1);
}

// Intensity 0 yields identity matrix.
const id = mod.computeDuotoneMatrix(shadowHex, highlightHex, 0);
const probe = mod.applyColorMatrix(id, [0.2, 0.5, 0.8, 0.9]);
approx(probe[0], 0.2);
approx(probe[1], 0.5);
approx(probe[2], 0.8);
approx(probe[3], 0.9);

// Matrix serialization has 20 numeric entries; invalid hex rejected.
assert.equal(mod.formatColorMatrixValues(m).split(" ").length, 20);
assert.throws(() => mod.parseHexRgb("not-a-color"), RangeError);

console.log(JSON.stringify({ ok: true }));
"""
        res = _run_node_ts("cc_duotone", pure_ts, driver)
        self.assertTrue(res["ok"])

    def test_tiles_turn_monotonic_bounds_and_stable_keys(self) -> None:
        tsx = TPL_DIR / "TilesTurn.tsx"
        src = tsx.read_text(encoding="utf-8")
        self.assertIn("key={tile.key}", src)
        self.assertIn("rotateY(", src)

        pure_ts = _extract_pure_ts(tsx, "export interface TilesTurnProps")
        driver = """
assert.throws(() => mod.computeTilesTurnGrid(0.5, { rows: 0, cols: 2 }), RangeError);
assert.throws(() => mod.computeTilesTurnGrid(0.5, { rows: 2, cols: 2, stagger: 1 }), RangeError);

const samples = Array.from({ length: 41 }, (_, i) => i / 40);
for (const origin of ["diagonal", "top-left", "top-right", "bottom-left", "bottom-right", "center"]) {
  let prevGrid = null;
  let refKeys = null;
  for (const p of samples) {
    const grid = mod.computeTilesTurnGrid(p, { rows: 3, cols: 4, stagger: 0.45, origin, maxAngleDeg: 90 });
    assert.equal(grid.length, 12);
    const keys = grid.map((t) => t.key);
    if (refKeys === null) {
      refKeys = keys;
    } else {
      assert.deepEqual(keys, refKeys);
    }
    for (let i = 0; i < grid.length; i++) {
      const t = grid[i];
      assert.ok(t.rawProgress >= 0 && t.rawProgress <= 1);
      assert.ok(t.easedProgress >= 0 && t.easedProgress <= 1);
      assert.ok(t.opacity >= 0 && t.opacity <= 1);
      assert.ok(t.rotateYDeg >= 0 && t.rotateYDeg <= 90);
      if (p === 0) {
        assert.equal(t.rawProgress, 0);
        assert.equal(t.easedProgress, 0);
        assert.equal(t.rotateYDeg, 90);
      }
      if (p === 1) {
        assert.equal(t.rawProgress, 1);
        assert.equal(t.easedProgress, 1);
        assert.equal(t.rotateYDeg, 0);
      }
      if (prevGrid !== null) {
        assert.ok(t.rawProgress + 1e-12 >= prevGrid[i].rawProgress);
        assert.ok(t.easedProgress + 1e-12 >= prevGrid[i].easedProgress);
        assert.ok(t.rotateYDeg <= prevGrid[i].rotateYDeg + 1e-12);
      }
    }
    prevGrid = grid;
  }
}

// 1x1 edge case clamps cleanly outside [0, 1].
const singleLow = mod.computeTilesTurnGrid(-0.5, { rows: 1, cols: 1 });
assert.equal(singleLow.length, 1);
assert.equal(singleLow[0].easedProgress, 0);
const singleHigh = mod.computeTilesTurnGrid(1.5, { rows: 1, cols: 1 });
assert.equal(singleHigh[0].easedProgress, 1);

console.log(JSON.stringify({ ok: true }));
"""
        res = _run_node_ts("cc_tiles_turn", pure_ts, driver)
        self.assertTrue(res["ok"])


class TestCleanRoomHygiene(unittest.TestCase):
    def test_owned_files_have_no_em_dash_or_gpl_eq(self) -> None:
        banned_filter = "e" + "q="
        for path in OWNED_FILES:
            txt = path.read_text(encoding="utf-8")
            self.assertNotIn("\u2014", txt, msg=f"U+2014 found in {path}")
            self.assertNotIn(banned_filter, txt, msg=f"GPL filter found in {path}")

    def test_gl_view_pool_keeps_canvas_mounted_on_loss_and_resets_evicted_slot(self) -> None:
        tsx = (ROOT / "skills/motion-compositing-and-joins/templates/GLViewPool.tsx").read_text(encoding="utf-8")
        self.assertIn('display: status === "lost" ? "none" : "block"', tsx)
        self.assertIn('status === "lost" ? fallback : null', tsx)
        self.assertIn("oldest.restoreCount = 0;", tsx)
        self.assertIn("if (status === \"pool-full\" || status === \"unavailable\")", tsx)


if __name__ == "__main__":
    unittest.main()
