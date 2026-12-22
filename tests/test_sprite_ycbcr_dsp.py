"""Unit tests for sprite_ycbcr_dsp.py (#213 CVM-CC-S1). Pure CPU NumPy/Pillow."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/avatar-pixel-companion/scripts"
sys.path.insert(0, str(SCRIPTS))

import sprite_ycbcr_dsp as dsp  # noqa: E402


class YCbCrChromaMatteTests(unittest.TestCase):
    def test_magenta_key_and_color_preservation(self) -> None:
        img = np.full((12, 14, 3), (255, 0, 255), dtype=np.uint8)
        swatches = {
            (2, 2): (0, 255, 0),
            (2, 5): (0, 255, 255),
            (2, 8): (255, 255, 0),
            (2, 11): (0, 0, 0),
            (6, 2): (224, 172, 130),
            (6, 5): (240, 180, 175),
            (6, 8): (24, 6, 24),
        }
        for (y, x), rgb in swatches.items():
            img[y : y + 2, x : x + 2] = rgb

        # Spilled semi-transparent magenta fringe pixel (50% white over #FF00FF).
        img[9, 9] = (255, 128, 255)

        out = dsp.ycbcr_chroma_matte(img)
        self.assertEqual(out.dtype, np.uint8)
        self.assertEqual(out.shape, (12, 14, 4))
        self.assertEqual(tuple(out[0, 0]), (0, 0, 0, 0))
        for (y, x), rgb in swatches.items():
            self.assertEqual(tuple(out[y, x, :3]), rgb, f"swatch at {(y, x)} changed")
            self.assertEqual(int(out[y, x, 3]), 255, f"swatch at {(y, x)} lost alpha")
        r, g, b, a = (int(v) for v in out[9, 9])
        self.assertGreater(a, 0)
        self.assertLess(a, 255)
        self.assertLessEqual(min(r, b) - g, 1)

    def test_binary_alpha_option_crisp_cutout(self) -> None:
        img = np.full((6, 6, 3), (255, 0, 255), dtype=np.uint8)
        img[2:4, 2:4] = (0, 200, 100)
        img[1, 2] = (255, 128, 255)
        out = dsp.ycbcr_chroma_matte(img, binary_alpha=True, alpha_threshold=0.5)
        self.assertEqual(set(np.unique(out[..., 3]).tolist()), {0, 255})
        self.assertEqual(tuple(out[2, 2]), (0, 200, 100, 255))
        self.assertEqual(tuple(out[0, 0]), (0, 0, 0, 0))

    def test_invalid_tolerances_rejected(self) -> None:
        img = np.zeros((4, 4, 3), dtype=np.uint8)
        with self.assertRaises(ValueError):
            dsp.ycbcr_chroma_matte(img, inner_tol=50.0, outer_tol=40.0)


class DPStripCutterTests(unittest.TestCase):
    def test_dp_splits_four_uneven_sprites_without_slicing_limbs(self) -> None:
        sheet = np.zeros((24, 180, 4), dtype=np.uint8)
        # 4 uneven widths: 16, 52 (with an internal 1px gap), 20, 40.
        spans = [(8, 24), (34, 86), (96, 116), (126, 166)]
        colors = [
            (220, 60, 60, 255),
            (60, 220, 60, 255),
            (60, 120, 240, 255),
            (240, 200, 40, 255),
        ]
        for (x0, x1), c in zip(spans, colors):
            sheet[4:20, x0:x1] = c
        sheet[4:20, 72] = (0, 0, 0, 0)

        frames, bounds = dsp.cut_sprite_strip_dp(sheet, num_frames=4)
        self.assertEqual(len(frames), 4)
        self.assertEqual(len(bounds), 4)
        ink = dsp.column_ink_profile(sheet)
        for i in range(1, 4):
            cut_x = bounds[i][0]
            self.assertEqual(int(ink[cut_x]), 0, f"cut {cut_x} sliced ink")
            self.assertTrue(spans[i - 1][1] <= cut_x <= spans[i][0], f"cut {cut_x} missed gutter {i}")
        for f, (x0, x1), c in zip(frames, spans, colors):
            expected = int((sheet[:, x0:x1, 3] > 0).sum())
            actual = int((f[..., 3] > 0).sum())
            self.assertEqual(actual, expected)
            self.assertTrue(np.any(np.all(f == c, axis=-1)))

    def test_dp_rejects_empty_sheet(self) -> None:
        empty = np.zeros((16, 40, 4), dtype=np.uint8)
        with self.assertRaises(ValueError):
            dsp.cut_sprite_strip_dp(empty, num_frames=2)


class PixelUnfakeTests(unittest.TestCase):
    def test_recovers_native_grid_from_4x_upscale_with_noise(self) -> None:
        rng = np.random.default_rng(7)
        native = np.zeros((12, 10, 4), dtype=np.uint8)
        palette = [
            (0, 0, 0, 0),
            (20, 24, 40, 255),
            (0, 140, 220, 255),
            (255, 190, 70, 255),
            (225, 175, 140, 255),
        ]
        for y in range(12):
            for x in range(10):
                native[y, x] = palette[int(rng.integers(0, len(palette)))]
        upscaled = np.repeat(np.repeat(native, 4, axis=0), 4, axis=1)
        upscaled[1, 1] = (255, 0, 0, 255)
        upscaled[13, 21] = (0, 255, 0, 255)

        recovered, est = dsp.unfake_pixel_grid(upscaled)
        self.assertEqual((est.pitch_x, est.pitch_y), (4, 4))
        self.assertGreater(est.score_x, 0.7)
        self.assertGreater(est.score_y, 0.7)
        self.assertEqual(recovered.shape, native.shape)
        self.assertTrue(np.array_equal(recovered, native))

    def test_native_1x_sprite_stays_1x(self) -> None:
        native = np.zeros((8, 8, 4), dtype=np.uint8)
        native[::2, ::2] = (255, 255, 255, 255)
        native[1::2, 1::2] = (20, 40, 200, 255)
        recovered, est = dsp.unfake_pixel_grid(native)
        self.assertEqual((est.pitch_x, est.pitch_y), (1, 1))
        self.assertTrue(np.array_equal(recovered, native))


class BaselineLockTests(unittest.TestCase):
    def test_align_frames_zero_baseline_drift(self) -> None:
        f1 = np.zeros((32, 32, 4), dtype=np.uint8)
        f1[10:25, 4:14] = (200, 50, 50, 255)
        f2 = np.zeros((32, 32, 4), dtype=np.uint8)
        f2[6:30, 18:28] = (50, 200, 50, 255)
        f3 = np.zeros((32, 32, 4), dtype=np.uint8)
        f3[12:20, 10:22] = (50, 100, 220, 255)

        self.assertEqual(dsp.baseline_drift_px([f1, f2, f3]), 10)
        aligned, meta = dsp.align_frames_baseline([f1, f2, f3], lock_x="centroid", padding=2)
        self.assertEqual(dsp.baseline_drift_px(aligned), 0)
        self.assertEqual(len({m["aligned_foot_y"] for m in meta}), 1)
        self.assertEqual(len({m["aligned_anchor_x"] for m in meta}), 1)
        for src, dst in zip([f1, f2, f3], aligned):
            self.assertEqual(int((dst[..., 3] > 0).sum()), int((src[..., 3] > 0).sum()))

    def test_empty_frame_fails_closed(self) -> None:
        empty = np.zeros((16, 16, 4), dtype=np.uint8)
        with self.assertRaises(ValueError):
            dsp.align_frames_baseline([empty])


if __name__ == "__main__":
    unittest.main()
