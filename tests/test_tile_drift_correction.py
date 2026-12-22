#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for quarter-overlap Hann blender and 64-px color-drift correction (#225)."""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import tile_planner as tp  # noqa: E402


def _make_smooth_bokeh_with_detail(h: int, w: int) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    yn = yy / float(h)
    xn = xx / float(w)
    base_r = 0.42 + 0.14 * np.sin(2.0 * math.pi * xn) * np.cos(2.0 * math.pi * yn)
    base_g = 0.44 + 0.12 * np.exp(-((xn - 0.35) ** 2 + (yn - 0.45) ** 2) / 0.12)
    base_b = 0.50 + 0.12 * np.exp(-((xn - 0.65) ** 2 + (yn - 0.55) ** 2) / 0.14)
    hf = 0.06 * np.sin(2.0 * math.pi * xx / 7.0) * np.cos(2.0 * math.pi * yy / 5.0)
    return np.clip(np.stack([base_r + hf, base_g + hf, base_b + hf], axis=-1), 0.15, 0.85).astype(np.float32)


def _laplacian_energy(img: np.ndarray) -> float:
    lap = (
        -4.0 * img[1:-1, 1:-1, :]
        + img[:-2, 1:-1, :]
        + img[2:, 1:-1, :]
        + img[1:-1, :-2, :]
        + img[1:-1, 2:, :]
    )
    return float(np.sqrt(np.mean(lap.astype(np.float64) ** 2)))


class TestTileDriftCorrection(unittest.TestCase):
    def test_plan_windows_quarter_overlap_covers_image(self) -> None:
        wins = tp.plan_windows(1920, 1080, side=512)
        self.assertEqual(len(wins), 15)
        self.assertEqual(wins[0], (0, 0, 512, 512))
        self.assertEqual(wins[1], (384, 0, 896, 512))
        self.assertEqual(wins[-1], (1408, 568, 1920, 1080))
        cov = np.zeros((1080, 1920), dtype=np.int32)
        for x0, y0, x1, y1 in wins:
            self.assertEqual((x1 - x0, y1 - y0), (512, 512))
            cov[y0:y1, x0:x1] += 1
        self.assertTrue(np.all(cov >= 1))

    def test_pad_edges_and_small_input_blend(self) -> None:
        rng = np.random.default_rng(7)
        small = rng.uniform(0.2, 0.8, (180, 220, 3)).astype(np.float32)
        padded = tp.pad_edges(small, 512, 512)
        self.assertEqual(padded.shape, (512, 512, 3))
        self.assertTrue(np.array_equal(padded[:180, :220, :], small))
        self.assertTrue(np.array_equal(padded[180:, :220, :], np.repeat(small[-1:, :, :], 332, axis=0)))
        self.assertTrue(np.array_equal(padded[:180, 220:, :], np.repeat(small[:, -1:, :], 292, axis=1)))

        wins = tp.plan_windows(220, 180, side=512)
        self.assertEqual(wins, [(0, 0, 512, 512)])
        out = tp.blend_hann_drift_corrected([padded], [padded], wins, small.shape, correct_drift=True)
        self.assertEqual(out.shape, small.shape)
        self.assertLessEqual(float(np.max(np.abs(out - small))), 1e-6)

    def test_drift_correction_eliminates_bokeh_seams_and_preserves_detail(self) -> None:
        h, w = 896, 896
        base = _make_smooth_bokeh_with_detail(h, w)
        wins = tp.plan_windows(w, h, side=512)
        self.assertEqual(len(wins), 4)

        drift_vec = np.array([0.0, 18.0 / 255.0, -30.0 / 255.0], dtype=np.float32)
        tile_inputs: list[np.ndarray] = []
        tile_outputs: list[np.ndarray] = []
        for idx, (x0, y0, x1, y1) in enumerate(wins):
            t_in = base[y0:y1, x0:x1, :]
            t_out = t_in.copy()
            if idx in (1, 2):
                t_out = np.clip(t_out + drift_vec[None, None, :], 0.0, 1.0)
            tile_inputs.append(t_in)
            tile_outputs.append(t_out)

        plain = tp.blend_hann_drift_corrected(tile_outputs, tile_inputs, wins, base.shape, correct_drift=False)
        fixed = tp.blend_hann_drift_corrected(tile_outputs, tile_inputs, wins, base.shape, correct_drift=True)

        plain_err = np.abs(plain - base)
        fixed_err = np.abs(fixed - base)
        seam_mask = np.zeros((h, w), dtype=bool)
        seam_mask[:, 384:512] = True
        seam_mask[384:512, :] = True

        self.assertGreater(float(np.max(plain_err[seam_mask])), 12.0 / 255.0)
        self.assertLessEqual(float(np.max(fixed_err[seam_mask])), 3.0 / 255.0)
        self.assertLessEqual(float(np.median(fixed_err[seam_mask])), 0.5 / 255.0)
        self.assertLessEqual(float(np.max(fixed_err)), 2.0 / 255.0)

        ratio = _laplacian_energy(fixed) / _laplacian_energy(base)
        self.assertGreaterEqual(ratio, 0.985)

        t_in_f64 = [t.astype(np.float64) for t in tile_inputs]
        t_out_f64 = [t.astype(np.float64) for t in tile_outputs]
        fixed_f64 = tp.blend_hann_drift_corrected(t_out_f64, t_in_f64, wins, base.shape, correct_drift=True)
        self.assertTrue(np.all(np.isfinite(fixed_f64)))
        self.assertLessEqual(float(np.max(np.abs(fixed_f64 - fixed))), 1e-6)

    def test_drift_correction_smooth_2x_and_non_divisible_tile(self) -> None:
        # Exercise 2x Lanczos3 input resize and non-divisible cell grid (side=250 -> out=500)
        h, w = 437, 437
        base = _make_smooth_bokeh_with_detail(h * 2, w * 2)
        base_in = base[::2, ::2, :]
        wins = tp.plan_windows(w, h, side=250)
        self.assertEqual(len(wins), 4)
        drift_vec = np.array([0.0, 18.0 / 255.0, -30.0 / 255.0], dtype=np.float32)

        t_in_list: list[np.ndarray] = []
        t_out_list: list[np.ndarray] = []
        for idx, (x0, y0, x1, y1) in enumerate(wins):
            t_in = base_in[y0:y1, x0:x1, :]
            t_out = base[y0 * 2 : y1 * 2, x0 * 2 : x1 * 2, :].copy()
            if idx == 1:
                t_out = np.clip(t_out + drift_vec[None, None, :], 0.0, 1.0)
            t_in_list.append(t_in)
            t_out_list.append(t_out)

        plain = tp.blend_hann_drift_corrected(t_out_list, t_in_list, wins, base.shape, cell_size=64, correct_drift=False)
        fixed = tp.blend_hann_drift_corrected(t_out_list, t_in_list, wins, base.shape, cell_size=64, correct_drift=True)
        self.assertGreater(float(np.max(np.abs(plain - base))), 12.0 / 255.0)
        self.assertLessEqual(float(np.max(np.abs(fixed - base))), 2.0 / 255.0)
        self.assertLessEqual(float(np.median(np.abs(fixed - base))), 0.5 / 255.0)
        self.assertGreaterEqual(_laplacian_energy(fixed) / _laplacian_energy(base), 0.985)

    def test_uncovered_windows_raise_value_error(self) -> None:
        tile = np.full((64, 64, 3), 0.5, dtype=np.float32)
        with self.assertRaises(ValueError):
            tp.blend_hann_drift_corrected([tile], [tile], [(0, 0, 64, 64)], (128, 128, 3), correct_drift=True)


if __name__ == "__main__":
    unittest.main()
