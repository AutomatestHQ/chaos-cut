#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for HSV 4x4 frame comparator, calibrated visual critic, and paused RTL seek harness."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "skills/video-qa-gate/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/external-review-triage/scripts"))

import calibrated_critic  # noqa: E402
import hsv_compare  # noqa: E402

HARNESS_JS = REPO_ROOT / "skills/motion-compositing-and-joins/templates/paused-gsap-rtl/seek_harness.js"
PAUSED_README = REPO_ROOT / "skills/motion-compositing-and-joins/templates/paused-gsap-rtl/README.md"
HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
HAVE_NODE = bool(shutil.which("node"))


class TestHsvCompare(unittest.TestCase):
    def test_aspect_grid_resolution_and_letterbox_filter(self) -> None:
        self.assertEqual(hsv_compare.resolve_grid("9:16"), ("9:16", (144, 256)))
        self.assertEqual(hsv_compare.resolve_grid("16:9"), ("16:9", (256, 144)))
        self.assertEqual(hsv_compare.resolve_grid("auto", (1080, 1920)), ("9:16", (144, 256)))
        self.assertEqual(hsv_compare.resolve_grid("auto", (1920, 1080)), ("16:9", (256, 144)))
        vf_p = hsv_compare.build_letterbox_vf(144, 256)
        self.assertIn("force_original_aspect_ratio=decrease", vf_p)
        self.assertIn("pad=144:256:(ow-iw)/2:(oh-ih)/2:black", vf_p)
        self.assertIn("setsar=1", vf_p)
        self.assertNotIn("e" + "q=", vf_p)
        with self.assertRaises(ValueError):
            hsv_compare.resolve_grid("4:3")

    def test_4x4_hsv_delta_pinpoints_localized_saturation_and_brightness_shifts(self) -> None:
        # Neutral mid-gray saturated base: R=180, G=120, B=120 (S=0.333, V=0.706)
        ref = np.full((256, 144, 3), [180, 120, 120], dtype=np.uint8)
        cand = ref.copy()

        # Cell (1, 2): rows [64:128], cols [72:108] -> strong saturation drop (desaturated gray at same V=180)
        cand[64:128, 72:108] = [180, 180, 180]
        # Cell (3, 0): rows [192:256], cols [0:36] -> strong brightness drop (same S=0.333, lower V)
        cand[192:256, 0:36] = [90, 60, 60]

        report = hsv_compare.compare_hsv_grid(ref, cand, grid_cells=4, sat_threshold=0.10, val_threshold=0.10)
        self.assertFalse(report["pass"])
        self.assertEqual(report["flagged_cells"], [{"row": 1, "col": 2}, {"row": 3, "col": 0}])

        by_rc = {(c["row"], c["col"]): c for c in report["cells"]}
        sat_cell = by_rc[(1, 2)]
        self.assertLess(sat_cell["delta_sat"], -0.30)
        self.assertAlmostEqual(sat_cell["delta_val"], 0.0, places=4)
        self.assertTrue(sat_cell["flag"])

        val_cell = by_rc[(3, 0)]
        self.assertLess(val_cell["delta_val"], -0.30)
        self.assertAlmostEqual(val_cell["delta_sat"], 0.0, places=4)
        self.assertTrue(val_cell["flag"])

        clean_cell = by_rc[(0, 0)]
        self.assertFalse(clean_cell["flag"])
        self.assertAlmostEqual(clean_cell["delta_sat"], 0.0, places=6)
        self.assertAlmostEqual(clean_cell["delta_val"], 0.0, places=6)

    @unittest.skipUnless(HAVE_FF, "ffmpeg and ffprobe required")
    def test_letterbox_safety_both_aspects_and_stack_png(self) -> None:
        with tempfile.TemporaryDirectory(prefix="cc-hsv-") as td:
            d = Path(td)
            wide = d / "wide.png"
            tall = d / "tall.png"
            tall_dim = d / "tall_dim.png"
            Image.new("RGB", (640, 360), (200, 80, 80)).save(wide)
            Image.new("RGB", (360, 640), (80, 200, 100)).save(tall)
            arr = np.full((640, 360, 3), [80, 200, 100], dtype=np.uint8)
            arr[480:640, 270:360] = [20, 50, 25]
            Image.fromarray(arr, mode="RGB").save(tall_dim)

            wide_on_portrait = hsv_compare.extract_frame_rgb(wide, grid=(144, 256))
            self.assertEqual(wide_on_portrait.shape, (256, 144, 3))
            self.assertLess(int(wide_on_portrait[10, 72].max()), 5)
            self.assertLess(int(wide_on_portrait[245, 72].max()), 5)
            self.assertGreater(int(wide_on_portrait[128, 72, 0]), 180)

            tall_on_landscape = hsv_compare.extract_frame_rgb(tall, grid=(256, 144))
            self.assertEqual(tall_on_landscape.shape, (144, 256, 3))
            self.assertLess(int(tall_on_landscape[72, 10].max()), 5)
            self.assertLess(int(tall_on_landscape[72, 245].max()), 5)
            self.assertGreater(int(tall_on_landscape[72, 128, 1]), 180)

            stack_9x16 = d / "stack_9x16.png"
            rep_same = hsv_compare.compare_media(tall, tall, aspect="auto", stack_out=stack_9x16)
            self.assertTrue(rep_same["pass"])
            self.assertEqual(rep_same["aspect"], "9:16")
            self.assertEqual(rep_same["grid_size"], {"width": 144, "height": 256})
            with Image.open(stack_9x16) as im:
                self.assertEqual(im.size, (288, 256))

            stack_16x9 = d / "stack_16x9.png"
            rep_wide = hsv_compare.compare_media(wide, wide, aspect="auto", stack_out=stack_16x9)
            self.assertTrue(rep_wide["pass"])
            self.assertEqual(rep_wide["aspect"], "16:9")
            self.assertEqual(rep_wide["grid_size"], {"width": 256, "height": 144})
            with Image.open(stack_16x9) as im:
                self.assertEqual(im.size, (512, 144))

            cli = subprocess.run(
                [sys.executable, str(REPO_ROOT / "skills/video-qa-gate/scripts/hsv_compare.py"),
                 str(tall), str(tall_dim), "--aspect", "9:16", "--json"],
                capture_output=True, text=True, timeout=60, check=False,
            )
            self.assertEqual(cli.returncode, 1, cli.stderr)
            payload = json.loads(cli.stdout)
            self.assertEqual(payload["flagged_cells"], [{"row": 3, "col": 3}])


class TestCalibratedCritic(unittest.TestCase):
    def test_fit_offset_median_vs_mean_and_apply_clamping(self) -> None:
        # Signed deltas (owner - critic): [-1.0, -1.0, -1.0, -5.0] -> median -1.0, mean -2.0
        pairs = [(8.0, 7.0), (7.5, 6.5), (6.0, 5.0), (9.0, 4.0)]
        med = calibrated_critic.fit_calibration_offset(pairs, method="median")
        mean = calibrated_critic.fit_calibration_offset(pairs, method="mean")
        self.assertAlmostEqual(med, -1.0, places=6)
        self.assertAlmostEqual(mean, -2.0, places=6)

        summary = calibrated_critic.calibration_summary(pairs, method="median")
        self.assertEqual(summary["count"], 4)
        self.assertAlmostEqual(summary["mae_calibrated"], 1.0, places=6)
        self.assertLess(summary["mae_calibrated"], summary["mae_raw"])

        self.assertAlmostEqual(calibrated_critic.apply_calibration(8.2, med), 7.2, places=6)
        self.assertEqual(calibrated_critic.apply_calibration(0.4, -2.0), 0.0)
        self.assertEqual(calibrated_critic.apply_calibration(9.5, 2.0), 10.0)
        self.assertEqual(calibrated_critic.apply_calibration(98.0, 5.0, scale_min=0.0, scale_max=100.0), 100.0)

        with self.assertRaises(ValueError):
            calibrated_critic.fit_calibration_offset([])
        with self.assertRaises(ValueError):
            calibrated_critic.fit_calibration_offset(pairs, method="mode")
        with self.assertRaises(ValueError):
            calibrated_critic.apply_calibration(float("nan"), -1.0)
        with self.assertRaises(ValueError):
            calibrated_critic.fit_calibration_offset([(11.0, 9.0)])

    def test_stills_approval_gate_fails_closed(self) -> None:
        ok = calibrated_critic.check_stills_approval({
            "owner_approved": True,
            "stills": [
                {"id": "s01_hook", "status": "approved"},
                {"id": "s02_split", "status": "Approved"},
            ],
        })
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["approved_count"], 2)

        pending = calibrated_critic.check_stills_approval({
            "stills": [
                {"id": "s01_hook", "status": "approved"},
                {"id": "s02_split", "status": "pending"},
            ],
        })
        self.assertFalse(pending["ok"])
        self.assertEqual(pending["unapproved"][0]["id"], "s02_split")

        blocked_owner = calibrated_critic.check_stills_approval({
            "owner_approved": False,
            "stills": [{"id": "s01_hook", "status": "approved"}],
        })
        self.assertFalse(blocked_owner["ok"])

        empty = calibrated_critic.check_stills_approval({"stills": []})
        self.assertFalse(empty["ok"])


class TestPausedSeekHarnessAndHygiene(unittest.TestCase):
    @unittest.skipUnless(HAVE_NODE, "node required")
    def test_node_forward_reverse_random_seek_determinism_90_frames(self) -> None:
        script = f"""
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const harness = require({json.dumps(str(HARNESS_JS))});

const mockWindow = {{ __timelines: [], document: {{ getAnimations: () => [] }} }};
let updateCallsBeforeSeek = 0;
const tl = harness.createPureTimeline({{
  id: "rtl-card",
  durationS: 3.0,
  tracks: [
    {{
      target: "headline",
      startS: 0.0,
      durationS: 1.5,
      from: {{ opacity: 0, translateY: 24 }},
      to: {{ opacity: 1, translateY: 0 }},
      ease: "easeOutCubic",
      immediateRender: false,
    }},
    {{
      target: "headline",
      startS: 1.5,
      durationS: 1.5,
      from: {{ opacity: 1, translateY: 0 }},
      to: {{ opacity: 0.5, translateY: -12 }},
      ease: "easeInOutCubic",
      immediateRender: false,
    }},
    {{
      target: "badge",
      startS: 0.5,
      durationS: 1.0,
      from: {{ scale: 0.85 }},
      to: {{ scale: 1.0 }},
      ease: "linear",
      immediateRender: false,
    }},
  ],
  onUpdate: () => {{ updateCallsBeforeSeek += 1; }},
}});
assert.equal(updateCallsBeforeSeek, 0, "immediateRender: false must not mutate at construction");
assert.equal(tl.isPaused(), true);
harness.registerTimeline(tl, mockWindow);
assert.equal(mockWindow.__timelines.length, 1);

const hashFrame = (f) => {{
  const snap = harness.seekAll(f, 30, mockWindow);
  return crypto.createHash("sha256").update(JSON.stringify(snap)).digest("hex");
}};

const forward = Array.from({{ length: 90 }}, (_, i) => hashFrame(i));
const reverse = Array.from({{ length: 90 }}, (_, i) => i).reverse().map((f) => [f, hashFrame(f)]);
const reverseByFrame = Array.from({{ length: 90 }});
for (const [f, h] of reverse) reverseByFrame[f] = h;

// Deterministic LCG permutation across all 90 frames
const order = Array.from({{ length: 90 }}, (_, i) => i);
let seed = 1337;
for (let i = order.length - 1; i > 0; i -= 1) {{
  seed = (seed * 1664525 + 1013904223) >>> 0;
  const j = seed % (i + 1);
  [order[i], order[j]] = [order[j], order[i]];
}}
const randomByFrame = Array.from({{ length: 90 }});
for (const f of order) randomByFrame[f] = hashFrame(f);

assert.deepEqual(reverseByFrame, forward);
assert.deepEqual(randomByFrame, forward);

// immediateRender: false and key-parity enforcement
assert.throws(() => harness.validateFromToSpec({{
  target: "x", startS: 0, durationS: 1, from: {{ opacity: 0 }}, to: {{ opacity: 1 }},
}}));
assert.throws(() => harness.validateFromToSpec({{
  target: "x", startS: 0, durationS: 1, from: {{ opacity: 0 }}, to: {{ opacity: 1 }}, immediateRender: true,
}}));
assert.throws(() => harness.validateFromToSpec({{
  target: "x", startS: 0, durationS: 1, from: {{ opacity: 0 }}, to: {{ x: 1 }}, immediateRender: false,
}}));

// RTL bidi run grouping
const runs = harness.buildRtlBidiRuns([
  {{ word: "اختبار", lang: "ar" }},
  {{ word: "Oldest", lang: "en" }},
  {{ word: "House", lang: "en" }},
  {{ word: "اليوم", lang: "ar" }},
]);
assert.equal(runs.length, 3);
assert.equal(runs[1].dir, "ltr");
assert.deepEqual(runs[1].words.map((w) => w.word), ["Oldest", "House"]);

// Static lint checks
assert.equal(harness.lintTimelineSource("tl.fromTo(el, {{x:0}}, {{x:1, immediateRender: false}});").length, 0);
const cdnUrl = "https://" + "cdn.jsdelivr.net/npm/gsap";
const badFindings = harness.lintTimelineSource(
  `requestAnimationFrame(tick); tl.from(el, {{x:0}}); tl.to(el, {{x:1}}); const u = "${{cdnUrl}}";`
).map((x) => x.rule);
assert.ok(badFindings.includes("WALL_CLOCK_API"));
assert.ok(badFindings.includes("MISSING_IMMEDIATE_RENDER_FALSE"));
assert.ok(badFindings.includes("RELATIVE_TO_TWEEN"));
assert.ok(badFindings.includes("EXTERNAL_CDN"));

(async () => {{
  let readyAwaited = false;
  const goodDoc = {{
    fonts: {{
      load: async (spec) => [{{ family: spec }}],
      ready: new Promise((resolve) => {{ setTimeout(() => {{ readyAwaited = true; resolve(); }}, 1); }}),
    }},
  }};
  const fr = await harness.waitForFonts(goodDoc, ["700 48px CairoLocal"]);
  assert.equal(fr.ready, true);
  assert.equal(fr.loadedCount, 1);
  assert.equal(readyAwaited, true);

  await assert.rejects(() => harness.waitForFonts({{}}, ["700 48px CairoLocal"]));
  await assert.rejects(() => harness.waitForFonts({{
    fonts: {{ load: async () => [], ready: Promise.resolve() }},
  }}, ["700 48px MissingFont"]));
  console.log("OK_90_FRAMES");
}})().catch((err) => {{
  console.error(err);
  process.exit(1);
}});
"""
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
        self.assertIn("OK_90_FRAMES", proc.stdout)

    def test_owned_files_hygiene_zero_emdash_zero_cdn_zero_gpl_eq(self) -> None:
        owned = [
            REPO_ROOT / "skills/video-qa-gate/scripts/hsv_compare.py",
            REPO_ROOT / "skills/external-review-triage/scripts/calibrated_critic.py",
            PAUSED_README,
            HARNESS_JS,
            Path(__file__).resolve(),
        ]
        em_dash = "\u2014"
        gpl_eq = "e" + "q="
        bad_cdns = (
            "https://" + "unpkg.com",
            "https://" + "cdnjs.",
            "https://" + "fonts.googleapis.com",
            "https://" + "cdn.jsdelivr.net",
        )
        for p in owned:
            text = p.read_text(encoding="utf-8")
            self.assertNotIn(em_dash, text, msg=f"U+2014 found in {p}")
            self.assertNotIn(gpl_eq, text, msg=f"GPL filter '{gpl_eq}' found in {p}")
            for bad_cdn in bad_cdns:
                self.assertNotIn(bad_cdn, text, msg=f"external CDN {bad_cdn} in {p}")

    def test_wave3_r1_seek_harness_and_critic_regressions(self) -> None:
        # Missing owner_approved and duplicate still IDs must fail closed.
        missing_owner = calibrated_critic.check_stills_approval({
            "stills": [{"id": "s1", "status": "approved"}],
        })
        self.assertFalse(missing_owner["ok"])
        dup_ids = calibrated_critic.check_stills_approval({
            "owner_approved": True,
            "stills": [
                {"id": "s1", "status": "approved"},
                {"id": "s1", "status": "approved"},
            ],
        })
        self.assertFalse(dup_ids["ok"])

        script = f"""
const assert = require("node:assert/strict");
const harness = require({json.dumps(str(HARNESS_JS))});

// Regex literal containing quote must not swallow subsequent .to() call.
const f1 = harness.lintTimelineSource('const re = /"/; const s = "//"; tl.to(x, {{opacity:1}});');
assert.ok(f1.some((f) => f.rule === "RELATIVE_TO_TWEEN"), JSON.stringify(f1));

// Closing paren inside string must not break immediateRender check.
const f2 = harness.lintTimelineSource('tl.fromTo(el, {{ a: 0 }}, {{ a: 1, label: ")", immediateRender: false }});');
assert.equal(f2.length, 0, JSON.stringify(f2));

// Fake immediateRender: false inside string literal must still fail.
const f3 = harness.lintTimelineSource('tl.fromTo(el, {{ a: 0 }}, {{ a: 1, label: "immediateRender: false" }});');
assert.ok(f3.some((f) => f.rule === "MISSING_IMMEDIATE_RENDER_FALSE"), JSON.stringify(f3));

// Wall-clock / tween tokens inside strings must not false-positive.
const f4 = harness.lintTimelineSource('const note = "never call setTimeout or a.to(b)";');
assert.equal(f4.length, 0, JSON.stringify(f4));

// Broadened CDN patterns incl. protocol-relative must be flagged.
for (const u of ["https://ajax.googleapis.com/a.js", "https://esm.sh/pkg", "//cdn.jsdelivr.net/npm/x"]) {{
  const fc = harness.lintTimelineSource('const src = "' + u + '";');
  assert.ok(fc.some((f) => f.rule === "EXTERNAL_CDN"), u + " => " + JSON.stringify(fc));
}}

// Two default-id timelines must not collide in seekAll().
const host = {{}};
const ta = harness.createPureTimeline({{ durationS: 1, tracks: [{{ target: "a", startS: 0, durationS: 1, from: {{ x: 0 }}, to: {{ x: 10 }}, immediateRender: false }}] }});
const tb = harness.createPureTimeline({{ durationS: 1, tracks: [{{ target: "b", startS: 0, durationS: 1, from: {{ x: 0 }}, to: {{ x: 20 }}, immediateRender: false }}] }});
harness.registerTimeline(ta, host);
harness.registerTimeline(tb, host);
const snap = harness.seekAll(15, 30, host);
assert.equal(Object.keys(snap.timelines).length, 2);

// Non-finite initialState must throw.
assert.throws(() => harness.createPureTimeline({{
  durationS: 1,
  initialState: {{ a: {{ x: NaN }} }},
  tracks: [{{ target: "a", startS: 0, durationS: 1, from: {{ x: 0 }}, to: {{ x: 1 }}, immediateRender: false }}],
}}));

// Postfix ++/-- followed by division must not enter regex state and hide lint errors.
const fp1 = harness.lintTimelineSource("const x = a++ / b;\\ntl.to(el, {{ opacity: 1 }});\\nconst y = c / d;");
assert.ok(fp1.some((f) => f.rule === "RELATIVE_TO_TWEEN"), JSON.stringify(fp1));
const fp2 = harness.lintTimelineSource("const x = a-- / b; setTimeout(fn, 10); const y = c / d;");
assert.ok(fp2.some((f) => f.rule === "WALL_CLOCK_API"), JSON.stringify(fp2));

// Duplicate fallback key must not overwrite literal "foo#2".
const h2 = {{}};
harness.registerTimeline(harness.createPureTimeline({{ id: "foo#2", durationS: 1, tracks: [{{ target: "t1", startS: 0, durationS: 1, from: {{ x: 0 }}, to: {{ x: 1 }}, immediateRender: false }}] }}), h2);
harness.registerTimeline(harness.createPureTimeline({{ id: "foo", durationS: 1, tracks: [{{ target: "t2", startS: 0, durationS: 1, from: {{ x: 0 }}, to: {{ x: 1 }}, immediateRender: false }}] }}), h2);
harness.registerTimeline(harness.createPureTimeline({{ id: "foo", durationS: 1, tracks: [{{ target: "t3", startS: 0, durationS: 1, from: {{ x: 0 }}, to: {{ x: 1 }}, immediateRender: false }}] }}), h2);
assert.equal(Object.keys(harness.seekAll(15, 30, h2).timelines).length, 3);
console.log("OK_R1");
"""
        proc = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("OK_R1", proc.stdout)


if __name__ == "__main__":
    unittest.main()
