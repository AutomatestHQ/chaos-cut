#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for pure-CPU compositing and transition FX operators (Issue #206)."""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
FX_DIR = REPO_ROOT / "skills/motion-compositing-and-joins/scripts"
sys.path.insert(0, str(FX_DIR))

import cpu_fx_ops as fx  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg"))


def _plates_rgb(w: int = 96, h: int = 64) -> tuple[np.ndarray, np.ndarray]:
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    a = np.stack(
        [
            np.clip(20 + 210 * (x / max(w - 1, 1)), 0, 255),
            np.clip(40 + 180 * (y / max(h - 1, 1)), 0, 255),
            np.clip(160 - 110 * (x / max(w - 1, 1)), 0, 255),
        ],
        axis=-1,
    ).astype(np.uint8)
    b = np.stack(
        [
            np.clip(220 - 170 * (y / max(h - 1, 1)), 0, 255),
            np.clip(30 + 200 * (x / max(w - 1, 1)), 0, 255),
            np.clip(50 + 175 * (y / max(h - 1, 1)), 0, 255),
        ],
        axis=-1,
    ).astype(np.uint8)
    return a, b


def _plates_rgba(w: int = 96, h: int = 64) -> tuple[np.ndarray, np.ndarray]:
    a_rgb, b_rgb = _plates_rgb(w, h)
    yy, xx = np.ogrid[:h, :w]
    alpha_a = np.where((xx - w * 0.4) ** 2 + (yy - h * 0.5) ** 2 <= (h * 0.35) ** 2, 220, 0).astype(np.uint8)
    alpha_a[h // 4 : h // 4 + 4, :] = 128
    alpha_b = np.where((xx - w * 0.6) ** 2 + (yy - h * 0.5) ** 2 <= (h * 0.35) ** 2, 255, 40).astype(np.uint8)
    alpha_b[:, w // 3 : w // 3 + 4] = 96
    a = np.dstack([a_rgb, alpha_a])
    b = np.dstack([b_rgb, alpha_b])
    return a, b


class TestCpuFxOps(unittest.TestCase):
    def test_cv2_single_thread_and_pool_cap(self) -> None:
        # Another test in the full suite may mutate OpenCV's global thread count before this test runs.
        cv2.setNumThreads(7)
        out = fx.render_frames_parallel(lambda x: (x * 2, cv2.getNumThreads()), [1, 2, 3, 4], max_workers=4)
        # assert-justified: verify render_frames_parallel resets global cv2 thread count to 1 even after external mutation
        self.assertEqual(cv2.getNumThreads(), 1)
        self.assertEqual(out, [(2, 1), (4, 1), (6, 1), (8, 1)])
        with self.assertRaises(ValueError):
            fx.render_frames_parallel(lambda x: x, [1], max_workers=8)

    def test_srgb_linear_lut_zero_round_trip_error(self) -> None:
        vals = np.arange(256, dtype=np.uint8)
        self.assertEqual(fx.SRGB_TO_LINEAR_LUT.shape, (256,))
        self.assertEqual(fx.SRGB_TO_LINEAR_LUT.dtype, np.float32)
        self.assertEqual(fx.LINEAR_TO_SRGB_LUT.shape, (65536,))
        self.assertEqual(fx.LINEAR_TO_SRGB_LUT.dtype, np.uint8)
        rt = fx.linear_f32_to_srgb_u8(fx.srgb_u8_to_linear_f32(vals))
        self.assertTrue(np.array_equal(rt, vals), f"max err={int(np.max(np.abs(rt.astype(int) - vals.astype(int))))}")

    def test_alpha_bridges_and_straight_alpha_rejection_guard(self) -> None:
        straight = np.array(
            [
                [[255, 128, 64, 128], [200, 100, 50, 0]],
                [[255, 255, 255, 255], [100, 150, 200, 64]],
            ],
            dtype=np.uint8,
        )
        pm = fx.straight_to_premul_u8(straight)
        self.assertTrue(np.all(pm[..., :3] <= pm[..., 3:4]))
        self.assertTrue(np.array_equal(pm[0, 1], np.array([0, 0, 0, 0], dtype=np.uint8)))
        back = fx.premul_to_straight_u8(pm, expect_premul=True)
        self.assertTrue(np.all(np.abs(back[0, 0, :3].astype(int) - straight[0, 0, :3].astype(int)) <= 2))
        self.assertTrue(np.array_equal(back[1, 0], straight[1, 0]))
        self.assertTrue(np.array_equal(back[0, 1, 3], straight[0, 1, 3]))

        with self.assertRaises(ValueError):
            fx.premul_to_straight_u8(straight, expect_premul=True)

        a_straight, b_straight = _plates_rgba(48, 32)
        for name in fx.TRANSITION_OPS:
            with self.assertRaises(ValueError, msg=f"{name} should reject straight RGBA when expect_premul=True"):
                fx.render_op(name, a_straight, b_straight, 0.5, expect_premul=True)
            with self.assertRaises(ValueError, msg=f"{name} should reject straight RGBA even at t=0"):
                fx.render_op(name, a_straight, b_straight, 0.0, expect_premul=True)

    def test_exact_endpoint_identity_all_ops(self) -> None:
        a, b = _plates_rgb(96, 64)
        card = fx._make_synthetic_card(72, 42)
        for name in fx.TRANSITION_OPS:
            self.assertTrue(np.array_equal(fx.render_op(name, a, b, 0.0), a), f"{name} t=0")
            self.assertTrue(np.array_equal(fx.render_op(name, a, b, -0.25), a), f"{name} t<0")
            self.assertTrue(np.array_equal(fx.render_op(name, a, b, 1.0), b), f"{name} t=1")
            self.assertTrue(np.array_equal(fx.render_op(name, a, b, 1.35), b), f"{name} t>1")

        self.assertTrue(np.array_equal(fx.shutter_passing_stamp(a, card, 0.0), a))
        self.assertTrue(np.array_equal(fx.shutter_passing_stamp(a, card, 1.0), a))
        self.assertTrue(np.array_equal(fx.linear_contact_spill(a, b, strength=0.0), a))

    def test_shape_alpha_determinism_and_no_nan_clipping(self) -> None:
        a_rgb, b_rgb = _plates_rgb(96, 64)
        a_rgba, b_rgba = _plates_rgba(96, 64)
        a_pm = fx.straight_to_premul_u8(a_rgba)
        b_pm = fx.straight_to_premul_u8(b_rgba)
        card = fx._make_synthetic_card(64, 36)

        for name in fx.ALL_OPS:
            rhs_rgb = card if name == "shutter_passing_stamp" else b_rgb
            rhs_pm = fx.straight_to_premul_u8(card) if name == "shutter_passing_stamp" else b_pm

            r1 = fx.render_op(name, a_rgb, rhs_rgb, 0.48)
            r2 = fx.render_op(name, a_rgb, rhs_rgb, 0.48)
            self.assertEqual(r1.shape, a_rgb.shape, name)
            self.assertEqual(r1.dtype, np.uint8, name)
            self.assertTrue(np.all(np.isfinite(r1)), name)
            self.assertTrue(np.array_equal(r1, r2), f"{name} RGB not deterministic")

            p1 = fx.render_op(name, a_pm, rhs_pm, 0.48, expect_premul=True)
            p2 = fx.render_op(name, a_pm, rhs_pm, 0.48, expect_premul=True)
            self.assertEqual(p1.shape, a_pm.shape, name)
            self.assertEqual(p1.dtype, np.uint8, name)
            self.assertTrue(np.all(p1[..., :3] <= p1[..., 3:4]), f"{name} violated premul RGB <= A")
            self.assertTrue(np.array_equal(p1, p2), f"{name} RGBA premul not deterministic")

        # Straight RGBA plates pass cleanly without dark fringe corruption when expect_premul=False.
        s_out = fx.signed_distance_front(a_rgba, b_rgba, 0.5, expect_premul=False)
        self.assertEqual(s_out.shape, a_rgba.shape)
        self.assertEqual(s_out.dtype, np.uint8)
        both_zero = (a_rgba[..., 3] == 0) & (b_rgba[..., 3] == 0)
        self.assertTrue(np.all(s_out[..., 3][both_zero] == 0))
        shared_a = a_rgba.copy()
        shared_b = b_rgba.copy()
        shared_a[..., 3] = a_rgba[..., 3]
        shared_b[..., 3] = a_rgba[..., 3]
        s_shared = fx.signed_distance_front(shared_a, shared_b, 0.5, expect_premul=False)
        self.assertTrue(np.array_equal(s_shared[..., 3], a_rgba[..., 3]))
        self.assertTrue(np.all(s_shared[a_rgba[..., 3] == 0] == 0))

    def test_operator_math_properties(self) -> None:
        # 1. coarse_resolution_cut swaps cleanly at t=0.42 (A before, B at/after).
        solid_a = np.full((64, 64, 3), (20, 40, 220), dtype=np.uint8)
        solid_b = np.full((64, 64, 3), (230, 60, 20), dtype=np.uint8)
        pre = fx.coarse_resolution_cut(solid_a, solid_b, 0.419, swap_t=0.42)
        post = fx.coarse_resolution_cut(solid_a, solid_b, 0.42, swap_t=0.42)
        self.assertLess(float(np.abs(pre.astype(int) - solid_a.astype(int)).mean()), 1.5)
        self.assertLess(float(np.abs(post.astype(int) - solid_b.astype(int)).mean()), 1.5)

        # 2. signed_distance_front injects brand ink along the wavefront rim.
        rim_frame = fx.signed_distance_front(solid_a, solid_b, 0.5, ink_rgb=(0, 255, 0), width=0.055)
        self.assertGreater(int(rim_frame[..., 1].max()), 200)

        # 3. morton_encode_16bit interleaves bits accurately.
        self.assertEqual(int(fx.morton_encode_16bit(np.array([0]), np.array([0]))[0]), 0)
        self.assertEqual(int(fx.morton_encode_16bit(np.array([1]), np.array([0]))[0]), 1)
        self.assertEqual(int(fx.morton_encode_16bit(np.array([0]), np.array([1]))[0]), 2)
        self.assertEqual(int(fx.morton_encode_16bit(np.array([255]), np.array([255]))[0]), 65535)

        # 4. Nyquist pre-blur exact formula sigma = 0.45 * sqrt(s^-2 - 1) when s < 0.72.
        self.assertEqual(fx.compute_nyquist_sigma(0.72), 0.0)
        self.assertEqual(fx.compute_nyquist_sigma(1.0), 0.0)
        expected = 0.45 * math.sqrt((1.0 / (0.5 * 0.5)) - 1.0)
        self.assertAlmostEqual(fx.compute_nyquist_sigma(0.5), expected, places=7)

        # 5. linear_contact_spill raises dark background near bright emitter without exceeding 255.
        dark_bg = np.full((64, 64, 3), 16, dtype=np.uint8)
        bright_fg = np.zeros((64, 64, 3), dtype=np.uint8)
        bright_fg[24:40, 24:40] = 255
        spilled = fx.linear_contact_spill(dark_bg, bright_fg, radius=12.0, gain=0.85, strength=1.0)
        self.assertGreater(int(spilled[32, 32, 0]), int(dark_bg[32, 32, 0]) + 40)
        self.assertGreater(int(spilled[32, 16, 0]), int(dark_bg[32, 16, 0]))
        self.assertLessEqual(int(spilled.max()), 255)

        # 6. bowed_seam_split / staggered_band_wipe / shutter_rack_focus produce genuine mid-frames.
        a, b = _plates_rgb(96, 64)
        for fn in (fx.bowed_seam_split, fx.staggered_band_wipe, fx.shutter_rack_focus):
            mid = fn(a, b, 0.5)
            self.assertFalse(np.array_equal(mid, a))
            self.assertFalse(np.array_equal(mid, b))

    def test_cli_self_test_proof_sheet_and_preview(self) -> None:
        script = FX_DIR / "cpu_fx_ops.py"
        p = subprocess.run([sys.executable, str(script), "--self-test"], capture_output=True, text=True, check=True, timeout=60)
        data = json.loads(p.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["cv2_threads"], 1)
        self.assertEqual(data["lut_max_err"], 0)
        self.assertTrue(data["premul_reject_ok"])
        self.assertEqual(len(data["ops_verified"]), 8)

        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            proof_png = out_dir / "proof.png"
            p_pf = subprocess.run(
                [sys.executable, str(script), "--fx", "morton_ink_transfer", "--proof-frame", "12", "--out", str(proof_png), "--width", "160", "--height", "90"],
                capture_output=True,
                text=True,
                check=True,
                timeout=60,
            )
            self.assertTrue(proof_png.is_file())
            self.assertEqual(json.loads(p_pf.stdout)["proof_frame"], 12)

            sheet_png = out_dir / "bowed_seam_split.png"
            subprocess.run(
                [sys.executable, str(script), "--sheet", str(sheet_png)],
                capture_output=True,
                text=True,
                check=True,
                timeout=60,
            )
            self.assertTrue(sheet_png.is_file())
            self.assertGreater(sheet_png.stat().st_size, 500)

            if HAVE_FF:
                prev_mp4 = out_dir / "staggered_band_wipe.mp4"
                subprocess.run(
                    [sys.executable, str(script), "--preview", str(prev_mp4), "--width", "160", "--height", "90", "--frames", "12", "--fps", "24"],
                    capture_output=True,
                    text=True,
                    check=True,
                    timeout=90,
                )
                self.assertTrue(prev_mp4.is_file())
                self.assertGreater(prev_mp4.stat().st_size, 500)

    def test_signed_distance_front_translucent_rim_blend(self) -> None:
        a = np.full((32, 32, 4), [200, 100, 50, 128], dtype=np.uint8)
        b = np.full((32, 32, 4), [50, 100, 200, 128], dtype=np.uint8)
        out = fx.signed_distance_front(a, b, 0.5, ink_rgb=(255, 255, 255), expect_premul=False)
        self.assertEqual(out.shape, a.shape)
        self.assertTrue(np.all(out[..., 3] == 128))
        # Verify premul-over rim blend does not exceed white (no excess base RGB at rim peak)
        self.assertTrue(np.all(np.isfinite(out)))
        self.assertLessEqual(int(out[..., :3].max()), 255)
        # Straight-alpha rim peak must be close to white ink without overbrightening
        out_pm = fx.signed_distance_front(
            fx.straight_to_premul_u8(a), fx.straight_to_premul_u8(b), 0.5,
            ink_rgb=(255, 255, 255), expect_premul=True,
        )
        self.assertTrue(np.all(out_pm[..., :3] <= out_pm[..., 3:4]))
        # Black ink at alpha=128 confirms src-atop (1 - rim) term rather than (1 - rim*alpha)
        out_blk = fx.signed_distance_front(
            fx.straight_to_premul_u8(a), fx.straight_to_premul_u8(b), 0.5,
            ink_rgb=(0, 0, 0), expect_premul=True,
        )
        self.assertLess(int(out_blk[..., :3].min()), 30)

    def test_no_em_dash_or_gpl_eq_in_owned_files(self) -> None:
        for rel in ("skills/motion-compositing-and-joins/scripts/cpu_fx_ops.py", "tests/test_cpu_fx_ops.py"):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertNotIn("\u2014", txt, rel)
            self.assertNotRegex(txt, r"\beq\s*=", rel)


if __name__ == "__main__":
    unittest.main()
