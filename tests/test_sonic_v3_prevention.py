"""Regression tests for Sonic v2 -> v3 prevention gates and utilities:
1. matte_flicker.py face_enclosed_hole_frames fails enclosed eyeglass/face lens cutouts and passes solid interior.
2. alpha_cleanup.py fill_glasses_roi fills enclosed holes inside the face ROI without blunting outer concavities.
3. layout.ts split-seam captionBox and chunk-level captionLayoutForChunk straddle splitPanel.bottom without mid-phrase jumps.
4. qa_gate.sh split_caption_seam and no_static_plate mechanical checks reject offending layouts/plates and pass fixed ones.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MAT_DIR = ROOT / "skills/video-matting-flicker-free/scripts"
QA_DIR = ROOT / "skills/video-qa-gate/scripts"
sys.path.insert(0, str(MAT_DIR))
import alpha_cleanup as ac  # noqa: E402
import matte_flicker as mf  # noqa: E402


class TestSonicV3Prevention(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="vp-sonic-v3-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_matte_flicker_flags_enclosed_face_lens_holes_and_passes_solid(self) -> None:
        # 540x960 silhouette matching realistic head+shoulders inside torso box, static source.
        h, w = 240, 160
        luma = np.full((6, h, w), 120.0, dtype=np.float32)
        base = np.zeros((h, w), dtype=np.float32)
        # Head + torso silhouette (solid 1.0)
        yy, xx = np.ogrid[:h, :w]
        head = ((xx - 80) / 36.0) ** 2 + ((yy - 70) / 42.0) ** 2 <= 1.0
        torso = (yy >= 100) & (np.abs(xx - 80) <= 52)
        base[head | torso] = 1.0

        # Face box normalized fractions covering eyes/glasses region inside head
        face_boxes = [[(80 - 22) / w, (70 - 14) / h, 44 / w, 34 / h] for _ in range(6)]

        # Case A: enclosed eyeglass lens hole punched inside the head on frames 2..4
        with_holes = np.repeat(base[None, ...], 6, axis=0)
        hole = ((xx - 72) ** 2 + (yy - 68) ** 2) <= 7 ** 2  # ~153 px enclosed cutout (> scaled min_px)
        with_holes[2:5, hole] = 0.0
        res_hole = mf.measure(with_holes, luma, face_box=face_boxes)
        self.assertGreaterEqual(res_hole["face_enclosed_hole_frames"], 1, res_hole)

        # Case B: filled / solid glasses interior
        res_clean = mf.measure(np.repeat(base[None, ...], 6, axis=0), luma, face_box=face_boxes)
        self.assertEqual(res_clean["face_enclosed_hole_frames"], 0, res_clean)

    def test_alpha_cleanup_fill_glasses_roi_preserves_outer_concavities(self) -> None:
        h, w = 240, 160
        out = np.zeros((h, w), dtype=np.float32)
        yy, xx = np.ogrid[:h, :w]
        head = ((xx - 80) / 36.0) ** 2 + ((yy - 70) / 42.0) ** 2 <= 1.0
        out[head] = 1.0
        # Punch enclosed lens hole inside eye ROI
        hole = ((xx - 72) ** 2 + (yy - 68) ** 2) <= 6 ** 2
        out[hole] = 0.0
        # Outer background concavity far from glasses hole (left edge indent)
        indent = (xx <= 50) & (np.abs(yy - 50) <= 4)
        out[indent] = 0.0

        box = [(80 - 22) / w, (70 - 14) / h, 44 / w, 34 / h]
        fixed = ac.fill_glasses_roi(out.copy(), box, w, h, sc=w / 540.0, glasses_close_px=5.5, thr=0.45)
        self.assertGreater(float(fixed[68, 72]), 0.9, "enclosed glasses hole must be filled to opaque")
        self.assertLess(float(fixed[50, 48]), 0.1, "outer silhouette concavity must stay untouched")

    @unittest.skipUnless(shutil.which("node"), "node required for layout.ts geometry checks")
    def test_layout_ts_split_caption_straddles_seam_and_chunk_stays_sticky(self) -> None:
        house = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
        tol = float(house["captions"]["split_seam_clearance_px_max"])
        js = f"""
import {{ captionBox, captionLayoutForChunk, geometry }} from {(ROOT / "skills/remotion-vertical-short/templates/layout.ts").as_uri()!r};
import {{ readFileSync }} from "node:fs";
const house = JSON.parse(readFileSync({str(ROOT / "shared/house-standards.json")!r}, "utf-8"));
const kit = JSON.parse(readFileSync({str(ROOT / "skills/brand-kit-manifest/templates/brand-kit.example.json")!r}, "utf-8"));
const g = geometry(kit, house);
const bSplit = captionBox(g, "split");
const bPres = captionBox(g, "presenter");
const seam = g.L.splitPanel.bottom;
const cy = bSplit.y + bSplit.h / 2;
const shots = [{{ from: 0, to: 3, layout: "presenter" }}, {{ from: 3, to: 6, layout: "split" }}];
const lOverlap = captionLayoutForChunk(shots, {{ from: 2.5, to: 4.0 }});
const lPres = captionLayoutForChunk(shots, {{ from: 0.2, to: 2.8 }});
console.log(JSON.stringify({{ seam, cy, diff: Math.abs(cy - seam), presY: bPres.y, splitY: bSplit.y, lOverlap, lPres }}));
"""
        proc = subprocess.run(["node", "--experimental-strip-types", "--input-type=module", "-e", js], capture_output=True, text=True, check=True)
        res = json.loads(proc.stdout.strip())
        self.assertLessEqual(res["diff"], tol, res)
        self.assertLess(res["splitY"], res["presY"], res)
        self.assertEqual(res["lOverlap"], "split")
        self.assertEqual(res["lPres"], "presenter")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
    def test_qa_gate_split_caption_seam_and_no_static_plate(self) -> None:
        # 1) Create a 6 s solid-color frozen video (should fail no_static_plate) and an animated testsrc2 video (should pass no_static_plate)
        frozen = self.d / "frozen.mp4"
        moving = self.d / "moving.mp4"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=#0B1020:s=1080x1920:r=30:d=6",
             "-f", "lavfi", "-i", "sine=f=330:d=6,volume=0.1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
             "-c:a", "aac", "-ar", "48000", "-shortest", str(frozen)], check=True,
        )
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30:d=6",
             "-f", "lavfi", "-i", "sine=f=330:d=6,volume=0.1", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
             "-c:a", "aac", "-ar", "48000", "-shortest", str(moving)], check=True,
        )
        plan = {
            "schema": "short.plan.v1",
            "cold_open_s": 2.5, "duration_s": 6.0, "hook_text_frame0": "test hook",
            "broll": [{"t0": 3.0, "t1": 4.5}], "mascot": [{"t0": 3.0, "t1": 4.5}],
            "sfx": [], "shots": [], "presenter": [], "end_card": [{"t0": 4.6, "t1": 6.0}],
            "last_caption_t1": 4.5, "split_panel": "0:1060", "split_beats": "3.0:4.5",
        }
        plan_p = self.d / "plan.json"
        plan_p.write_text(json.dumps(plan), encoding="utf-8")

        bad_caps = [{"id": "c1", "x": 144, "y": 1315, "w": 792, "h": 175, "t0": 3.1, "t1": 4.2}]
        good_caps = [{"id": "c1", "x": 144, "y": 973, "w": 792, "h": 175, "t0": 3.1, "t1": 4.2}]
        bad_p = self.d / "bad_caps.json"
        good_p = self.d / "good_caps.json"
        bad_p.write_text(json.dumps(bad_caps), encoding="utf-8")
        good_p.write_text(json.dumps(good_caps), encoding="utf-8")

        # Check split_caption_seam fail vs pass under QA_PROFILE=generic
        r_bad = subprocess.run(
            ["bash", str(QA_DIR / "qa_gate.sh"), str(moving)],
            capture_output=True, text=True,
            env={**os.environ, "VP_PYTHON": sys.executable, "QA_PROFILE": "generic",
                 "PLAN_JSON": str(plan_p), "CAPTIONS_JSON": str(bad_p)},
        )
        self.assertIn("FAIL split_caption_seam", r_bad.stdout, r_bad.stdout + r_bad.stderr)

        # Check no_static_plate fail on frozen color vs combined split_caption_seam + no_static_plate pass on animated testsrc2 under QA_PROFILE=short
        r_frozen = subprocess.run(
            ["bash", str(QA_DIR / "qa_gate.sh"), str(frozen)],
            capture_output=True, text=True,
            env={**os.environ, "VP_PYTHON": sys.executable, "QA_PROFILE": "short",
                 "PLAN_JSON": str(plan_p), "CAPTIONS_JSON": str(good_p)},
        )
        self.assertIn("FAIL no_static_plate", r_frozen.stdout, r_frozen.stdout + r_frozen.stderr)

        r_mov = subprocess.run(
            ["bash", str(QA_DIR / "qa_gate.sh"), str(moving)],
            capture_output=True, text=True,
            env={**os.environ, "VP_PYTHON": sys.executable, "QA_PROFILE": "short",
                 "PLAN_JSON": str(plan_p), "CAPTIONS_JSON": str(good_p)},
        )
        self.assertIn("PASS split_caption_seam", r_mov.stdout, r_mov.stdout + r_mov.stderr)
        self.assertIn("PASS no_static_plate", r_mov.stdout, r_mov.stdout + r_mov.stderr)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
    def test_overlay_face_overlap_2x2_opening_and_cfr_check_bframe_boundary(self) -> None:
        # 1) overlay_face_overlap: isolated 1-px specks (120 single-pixel dots) pass after 2x2 opening,
        # while a real 10x10 (100 px >= 64 limit) contiguous overlay inside keep-out fails.
        alpha = self.d / "alpha.mkv"
        clean = self.d / "clean.mkv"
        speck = self.d / "speck.mkv"
        real_ov = self.d / "real_ov.mkv"
        # Centered white head oval on 320x320 black background (NumPy replaces slow per-pixel ffmpeg geq).
        yy, xx = np.ogrid[:320, :320]
        oval = np.where((((xx - 160) ** 2) / 900.0 + ((yy - 110) ** 2) / 1600.0) <= 1.0, 255, 0).astype(np.uint8)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "320x320", "-r", "30",
             "-i", "-", "-c:v", "ffv1", "-pix_fmt", "gray", str(alpha)],
            input=np.broadcast_to(oval[None, ...], (6, 320, 320)).tobytes(), check=True,
        )
        def write_rgb_ffv1(arr: np.ndarray, out_p: Path) -> None:
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "320x320", "-r", "30",
                 "-i", "-", "-c:v", "ffv1", "-pix_fmt", "bgr0", str(out_p)],
                input=arr.astype(np.uint8).tobytes(), check=True,
            )

        clean_arr = np.full((6, 320, 320, 3), 64, dtype=np.uint8)
        write_rgb_ffv1(clean_arr, clean)
        # Isolated 1-px specks inside head ROI (280 isolated single pixels, delta=136 > 24, 0 after 2x2 opening)
        speck_arr = clean_arr.copy()
        speck_arr[:, 90:130:3, 130:190:3] = 200
        write_rgb_ffv1(speck_arr, speck)
        # Real 10x10 contiguous white overlay inside head ROI (100 px > 64)
        real_arr = clean_arr.copy()
        real_arr[:, 95:105, 155:165] = 255
        write_rgb_ffv1(real_arr, real_ov)
        ov_js = self.d / "ov.json"
        ov_js.write_text(json.dumps([{"id": "cap", "kind": "caption", "x": 20, "y": 250, "w": 280, "h": 40, "t0": 0, "t1": 1}]))
        r_speck = subprocess.run(
            [sys.executable, str(QA_DIR / "overlay_face_overlap.py"), str(ov_js),
             "--alpha", str(alpha), "--render", str(speck), "--clean", str(clean)],
            capture_output=True, text=True,
        )
        self.assertEqual(r_speck.returncode, 0, r_speck.stdout + r_speck.stderr)
        r_real = subprocess.run(
            [sys.executable, str(QA_DIR / "overlay_face_overlap.py"), str(ov_js),
             "--alpha", str(alpha), "--render", str(real_ov), "--clean", str(clean)],
            capture_output=True, text=True,
        )
        self.assertEqual(r_real.returncode, 1, r_real.stdout + r_real.stderr)
        self.assertIn("pixel_offenders", r_real.stdout)

        # 2) cfr_check: B-frame pyramid (-bf 2) truncated with --frames 30 on a 60-frame strict CFR stream must still report jitter=0.000
        bfr = self.d / "bframes_cfr.mp4"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x320:r=30:d=2",
             "-c:v", "libx264", "-bf", "2", "-pix_fmt", "yuv420p", "-preset", "ultrafast", str(bfr)],
            check=True,
        )
        rcfr = subprocess.run(
            [sys.executable, str(QA_DIR / "cfr_check.py"), str(bfr), "--frames", "30"],
            capture_output=True, text=True,
        )
        self.assertEqual(rcfr.returncode, 0, rcfr.stdout + rcfr.stderr)
        self.assertIn("jitter=0.000", rcfr.stdout)


if __name__ == "__main__":
    unittest.main()
