#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for clean-room detail_scale, pass cap, and uniform tiling (#224)."""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import tile_planner as tp  # noqa: E402


def _make_bloated_4x_still(base_h: int = 128, base_w: int = 128) -> np.ndarray:
    yy, xx = np.mgrid[0:base_h, 0:base_w].astype(np.float32)
    yn = yy / float(base_h)
    xn = xx / float(base_w)
    r = 0.5 + 0.30 * np.sin(2.0 * math.pi * 2.0 * xn) * np.cos(2.0 * math.pi * 1.5 * yn)
    g = 0.5 + 0.25 * np.cos(2.0 * math.pi * 3.0 * yn)
    b = 0.45 + 0.25 * np.exp(-((xn - 0.5) ** 2 + (yn - 0.4) ** 2) / 0.05)
    base = np.clip(np.stack([r, g, b], axis=-1), 0.0, 1.0)
    up = np.empty((base_h * 4, base_w * 4, 3), dtype=np.float32)
    for ch in range(3):
        pil = Image.fromarray(base[:, :, ch], mode="F").resize((base_w * 4, base_h * 4), Image.Resampling.LANCZOS)
        up[:, :, ch] = np.clip(np.asarray(pil, dtype=np.float32), 0.0, 1.0)
    return up


def _make_crisp_1px_line_art(h: int = 256, w: int = 256) -> np.ndarray:
    img = np.zeros((h, w, 3), dtype=np.float32)
    img[::2, :, :] = 1.0
    img[:, ::2, :] = 1.0
    return img


class TestTilePlanner(unittest.TestCase):
    def test_detail_scale_4x_bloated_returns_4(self) -> None:
        still = _make_bloated_4x_still(128, 128)
        self.assertEqual(tp.detail_scale(still), 4)
        still_u8 = np.rint(still * 255.0).astype(np.uint8)
        self.assertEqual(tp.detail_scale(still_u8), 4)

    def test_detail_scale_crisp_1px_line_art_returns_1(self) -> None:
        art = _make_crisp_1px_line_art(256, 256)
        self.assertEqual(tp.detail_scale(art), 1)

    def test_detail_scale_locked_gates_and_min_edge(self) -> None:
        still = _make_bloated_4x_still(128, 128)
        self.assertEqual(tp.detail_scale(still, allow_shrink=False), 1)
        self.assertEqual(tp.detail_scale(still, is_face_asset=True), 1)
        self.assertEqual(tp.detail_scale(still, is_generative_model=True), 1)
        tiny = np.full((63, 63, 3), 0.5, dtype=np.float32)
        self.assertEqual(tp.detail_scale(tiny, min_edge=64), 1)

    def test_detail_scale_rejects_invalid_and_non_finite(self) -> None:
        with self.assertRaises(ValueError):
            tp.detail_scale(np.zeros((64,), dtype=np.float32))
        with self.assertRaises(ValueError):
            tp.detail_scale(np.zeros((64, 64, 2), dtype=np.float32))
        bad = np.zeros((64, 64, 3), dtype=np.float32)
        bad[0, 0, 0] = np.nan
        with self.assertRaises(ValueError):
            tp.detail_scale(bad)
        bad_inf = np.zeros((64, 64, 3), dtype=np.float32)
        bad_inf[1, 1, 1] = np.inf
        with self.assertRaises(ValueError):
            tp.detail_scale(bad_inf, is_face_asset=True)

    def test_select_passes_caps_at_max_passes_3(self) -> None:
        self.assertEqual(tp.MAX_PASSES, 3)
        self.assertEqual(tp.select_passes((512, 512), 1.0), [])
        self.assertEqual(tp.select_passes((512, 512), 4.0), [4.0])
        self.assertEqual(tp.select_passes((512, 512), 8.0), [4.0, 2.0])
        self.assertEqual(tp.select_passes((512, 512), 16.0), [4.0, 4.0])
        capped = tp.select_passes((128, 128), 256.0)
        self.assertEqual(len(capped), tp.MAX_PASSES)
        self.assertEqual(capped, [4.0, 4.0, 4.0])
        with self.assertRaises(ValueError):
            tp.select_passes((0, 128), 2.0)
        with self.assertRaises(ValueError):
            tp.select_passes((128, 128), float("nan"))

    def test_plan_uniform_1920x1080_fixed_580_windows_zero_gaps(self) -> None:
        plan = tp.plan_uniform(1920, 1080, max_core=512, halo=34, blends=False)
        self.assertEqual((plan.win_h, plan.win_w), (580, 580))
        self.assertEqual(len(plan.tiles), 12)
        covered = np.zeros((1080, 1920), dtype=np.int32)
        for t in plan.tiles:
            self.assertEqual((t.win_h, t.win_w), (580, 580))
            self.assertGreaterEqual(t.wx0, 0)
            self.assertGreaterEqual(t.wy0, 0)
            self.assertLessEqual(t.wx1, 1920)
            self.assertLessEqual(t.wy1, 1080)
            self.assertLessEqual(t.wx0, t.cx0)
            self.assertLessEqual(t.wy0, t.cy0)
            self.assertGreaterEqual(t.wx1, t.cx1)
            self.assertGreaterEqual(t.wy1, t.cy1)
            if t.cx0 > 0:
                self.assertGreaterEqual(t.cx0 - t.wx0, 34)
            if t.cx1 < 1920:
                self.assertGreaterEqual(t.wx1 - t.cx1, 34)
            if t.cy0 > 0:
                self.assertGreaterEqual(t.cy0 - t.wy0, 34)
            if t.cy1 < 1080:
                self.assertGreaterEqual(t.wy1 - t.cy1, 34)
            covered[t.cy0 : t.cy1, t.cx0 : t.cx1] += 1
        self.assertTrue(np.all(covered == 1))

    def test_stitch_uniform_untiled_parity_exact_and_blended(self) -> None:
        h, w = 1080, 1920
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        grad = np.stack(
            [
                xx / float(w - 1),
                yy / float(h - 1),
                0.5 * (xx / float(w - 1) + yy / float(h - 1)),
            ],
            axis=-1,
        )
        const = np.full((h, w, 3), 0.37, dtype=np.float32)

        for blends in (False, True):
            plan = tp.plan_uniform(w, h, max_core=512, halo=34, blends=blends, overlap=32)
            self.assertEqual((plan.win_h, plan.win_w), (580, 580))
            for src in (const, grad):
                tiles = [src[t.wy0 : t.wy1, t.wx0 : t.wx1, :] for t in plan.tiles]
                stitched = tp.stitch_uniform(tiles, plan)
                self.assertEqual(stitched.shape, src.shape)
                self.assertLessEqual(float(np.max(np.abs(stitched - src))), 1e-6)

        small_w, small_h = 640, 480
        base = np.linspace(0.0, 1.0, small_h * small_w, dtype=np.float32).reshape(small_h, small_w)
        up_pil = np.asarray(
            Image.fromarray(base, mode="F").resize((small_w * 2, small_h * 2), Image.Resampling.NEAREST),
            dtype=np.float32,
        )
        for blends in (False, True):
            plan = tp.plan_uniform(small_w, small_h, max_core=256, halo=34, blends=blends, overlap=32)
            tiles = [up_pil[t.wy0 * 2 : t.wy1 * 2, t.wx0 * 2 : t.wx1 * 2] for t in plan.tiles]
            stitched = tp.stitch_uniform(tiles, plan)
            self.assertEqual(stitched.shape, up_pil.shape)
            self.assertLessEqual(float(np.max(np.abs(stitched - up_pil))), 1e-6)


if __name__ == "__main__":
    unittest.main()
