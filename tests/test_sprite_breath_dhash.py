"""Unit tests for sprite_breath_dhash.py (#214 CVM-CC-S2). Pure CPU NumPy/Pillow."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/avatar-pixel-companion/scripts"
sys.path.insert(0, str(SCRIPTS))

import sprite_breath_dhash as sbd  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback


def _make_character(h: int = 32, w: int = 24) -> np.ndarray:
    spr = np.zeros((h, w, 4), dtype=np.uint8)
    spr[6:16, 6:18] = (225, 178, 140, 255)   # head
    spr[9:11, 8:10] = (25, 25, 35, 255)      # left eye
    spr[9:11, 14:16] = (25, 25, 35, 255)     # right eye
    spr[16:26, 5:19] = (0, 100, 180, 255)    # torso
    spr[26:32, 6:10] = (40, 45, 65, 255)     # left leg
    spr[26:32, 14:18] = (40, 45, 65, 255)    # right leg
    return spr


def _rgba_histogram(arr: np.ndarray) -> dict[tuple[int, int, int, int], int]:
    flat = arr.reshape(-1, 4)
    vals, counts = np.unique(flat, axis=0, return_counts=True)
    return {tuple(int(c) for c in v): int(n) for v, n in zip(vals, counts)}


class BreathWarpTests(unittest.TestCase):
    def test_bob_conserves_exact_area_and_colors(self) -> None:
        spr = _make_character()
        base_area = int((spr[..., 3] > 0).sum())
        base_hist = _rgba_histogram(spr)
        cycle = sbd.generate_breath_cycle(spr, num_frames=4, amplitude_px=2, mode="bob")
        self.assertEqual(len(cycle), 4)
        for out in cycle:
            self.assertEqual(int((out[..., 3] > 0).sum()), base_area)
            self.assertEqual(_rgba_histogram(out), base_hist)
            self.assertTrue(np.array_equal(out[6:16], spr[6:16]))
            self.assertTrue(np.array_equal(out[26:32], spr[26:32]))
        # Torso must move while head and feet stay byte-identical.
        self.assertFalse(np.array_equal(cycle[1][16:26], spr[16:26]))

    def test_sway_keeps_feet_locked_and_area_exact(self) -> None:
        spr = _make_character()
        base_area = int((spr[..., 3] > 0).sum())
        base_hist = _rgba_histogram(spr)
        warped = sbd.pixel_breath_warp(spr, phase=0.25, amplitude_px=2, mode="sway")
        self.assertEqual(int((warped[..., 3] > 0).sum()), base_area)
        self.assertEqual(_rgba_histogram(warped), base_hist)
        # Head, glasses band, and feet stay byte-identical; torso carries the breath.
        self.assertTrue(np.array_equal(warped[6:16], spr[6:16]))
        self.assertTrue(np.array_equal(warped[26:32], spr[26:32]))
        self.assertFalse(np.array_equal(warped[16:26], spr[16:26]))

    def test_clipping_bob_raises_instead_of_dropping_pixels(self) -> None:
        spr = _make_character()
        spr[0:1, 10:12] = (255, 255, 255, 255)
        out = sbd.pixel_breath_warp(spr, phase=0.5, amplitude_px=2, mode="bob")
        self.assertTrue(np.array_equal(out[0:1], spr[0:1]))
        wide = _make_character()
        wide[20, 0:24] = (9, 9, 9, 255)
        with self.assertRaises(ValueError):
            sbd.pixel_breath_warp(wide, phase=0.25, amplitude_px=2, mode="sway")

    def test_chibi_head_below_fraction_band_stays_locked(self) -> None:
        spr = np.zeros((64, 64, 4), dtype=np.uint8)
        spr[8:36, 16:48] = (200, 80, 80, 255)
        spr[18:22, 22:42] = (20, 20, 20, 255)
        spr[36:50, 20:44] = (40, 120, 200, 255)
        spr[50:58, 22:42] = (30, 30, 30, 255)
        warped = sbd.pixel_breath_warp(spr, phase=0.25, amplitude_px=2, mode="bob")
        self.assertTrue(np.array_equal(warped[8:36], spr[8:36]))
        self.assertTrue(np.array_equal(warped[50:58], spr[50:58]))
        self.assertFalse(np.array_equal(warped[36:50], spr[36:50]))
        cycle = sbd.generate_breath_cycle(spr, num_frames=6, amplitude_px=2, mode="bob")
        for frame in cycle:
            self.assertTrue(np.array_equal(frame[8:36], spr[8:36]))
            self.assertTrue(np.array_equal(frame[50:58], spr[50:58]))

    def test_tapered_chibi_chin_and_neck_stay_locked(self) -> None:
        spr = np.zeros((64, 64, 4), dtype=np.uint8)
        for y, half in ((6, 6), (7, 8), (8, 10), (9, 12), (10, 14)):
            spr[y, 32 - half : 32 + half] = (200, 80, 80, 255)
        spr[11:28, 16:48] = (200, 80, 80, 255)
        for i, y in enumerate(range(28, 36)):
            half = 15 - i
            spr[y, 32 - half : 32 + half] = (200, 80, 80, 255)
        spr[36:39, 28:36] = (200, 80, 80, 255)
        spr[39:50, 18:46] = (40, 120, 200, 255)
        spr[50:58, 22:42] = (30, 30, 30, 255)
        warped = sbd.pixel_breath_warp(spr, phase=0.25, amplitude_px=2, mode="bob")
        self.assertTrue(np.array_equal(warped[6:39], spr[6:39]))
        self.assertTrue(np.array_equal(warped[50:58], spr[50:58]))
        self.assertFalse(np.array_equal(warped[39:50], spr[39:50]))

    def test_chibi_chin_inset_and_ears_stay_locked(self) -> None:
        inset = np.zeros((64, 64, 4), dtype=np.uint8)
        inset[8:34, 16:48] = (200, 80, 80, 255)
        inset[34:36, 17:47] = (200, 80, 80, 255)
        inset[36:50, 20:44] = (40, 120, 200, 255)
        inset[50:58, 22:42] = (30, 30, 30, 255)
        warped = sbd.pixel_breath_warp(inset, phase=0.25, amplitude_px=2, mode="bob")
        self.assertTrue(np.array_equal(warped[8:36], inset[8:36]))
        self.assertFalse(np.array_equal(warped[36:50], inset[36:50]))

        ears = np.zeros((64, 64, 4), dtype=np.uint8)
        ears[8:36, 18:46] = (200, 80, 80, 255)
        ears[28:36, 14:18] = (200, 80, 80, 255)
        ears[28:36, 46:50] = (200, 80, 80, 255)
        ears[36:50, 20:44] = (40, 120, 200, 255)
        ears[50:58, 22:42] = (30, 30, 30, 255)
        warped_ears = sbd.pixel_breath_warp(ears, phase=0.25, amplitude_px=2, mode="bob")
        self.assertTrue(np.array_equal(warped_ears[8:36], ears[8:36]))
        self.assertFalse(np.array_equal(warped_ears[36:50], ears[36:50]))

        inset2 = np.zeros((64, 64, 4), dtype=np.uint8)
        inset2[8:34, 16:48] = (200, 80, 80, 255)
        inset2[34:36, 18:46] = (200, 80, 80, 255)
        inset2[36:50, 20:44] = (40, 120, 200, 255)
        inset2[50:58, 22:42] = (30, 30, 30, 255)
        warped_inset2 = sbd.pixel_breath_warp(inset2, phase=0.25, amplitude_px=2, mode="bob")
        self.assertTrue(np.array_equal(warped_inset2[8:36], inset2[8:36]))
        self.assertFalse(np.array_equal(warped_inset2[36:50], inset2[36:50]))

    def test_shipped_pixel_companion_idle_locks_chin_and_neck(self) -> None:
        root = Path(__file__).resolve().parents[1]
        frames = (
            overlay_path("episodes/control-oldest-house/assets/sprites/pixel_companion_control/frames/01_idle_calm.png"),
            overlay_path("episodes/control-oldest-house/assets/sprites/pixel_companion_control/frames/02_idle_blink.png"),
            overlay_path("episodes/sonic-why-blue/assets/sprites/pixel_companion_sonic/frames/01_idle_calm.png"),
            overlay_path("episodes/sonic-why-blue/assets/sprites/pixel_companion_sonic/frames/02_idle_blink.png"),
        )
        from PIL import Image

        for path in frames:
            spr = np.array(Image.open(path).convert("RGBA"))
            ys = np.nonzero(spr[..., 3] > 0)[0]
            y_min, y_max = int(ys.min()), int(ys.max())
            span = y_max - y_min + 1
            lock_through = y_min + max(1, int(round(span * 0.38)))
            foot_cut = y_max - max(1, int(round(span * 0.22)))
            head_cut = sbd._breath_head_cut(spr, y_min, foot_cut, span, 0)
            warped = sbd.pixel_breath_warp(spr, phase=0.25, amplitude_px=2, mode="bob")
            self.assertGreaterEqual(head_cut, lock_through, path.name)
            self.assertTrue(np.array_equal(warped[:head_cut], spr[:head_cut]), path.name)
            self.assertTrue(np.array_equal(warped[:lock_through], spr[:lock_through]), path.name)
            self.assertTrue(np.array_equal(warped[foot_cut + 1 :], spr[foot_cut + 1 :]), path.name)
            self.assertFalse(np.array_equal(warped[head_cut:foot_cut], spr[head_cut:foot_cut]), path.name)

    def test_two_frame_toggle_rejected_and_six_to_twelve_keep_head_feet(self) -> None:
        spr = _make_character()
        with self.assertRaises(ValueError):
            sbd.generate_breath_cycle(spr, num_frames=2)
        for n in (6, 12):
            cycle = sbd.generate_breath_cycle(spr, num_frames=n, amplitude_px=1, mode="bob")
            self.assertEqual(len(cycle), n)
            for out in cycle:
                self.assertTrue(np.array_equal(out[6:16], spr[6:16]))
                self.assertTrue(np.array_equal(out[26:32], spr[26:32]))


class FaceBakeVisemeTests(unittest.TestCase):
    def test_grid_locked_visemes_preserve_silhouette_and_outer_pixels(self) -> None:
        spr = _make_character()
        head_box = (8, 11, 16, 16)
        baked = sbd.bake_viseme_set(spr, head_box)
        self.assertEqual(tuple(baked.keys()), sbd.VALID_RHUBARB_SHAPES)
        for shape, frame in baked.items():
            # Alpha silhouette is bit-for-bit unchanged.
            self.assertTrue(np.array_equal(frame[..., 3], spr[..., 3]), shape)
            # Pixels outside head_box are untouched.
            outside = np.ones(spr.shape[:2], dtype=bool)
            outside[head_box[1] : head_box[3], head_box[0] : head_box[2]] = False
            self.assertTrue(np.array_equal(frame[outside], spr[outside]), shape)
            # Mouth visibly painted inside head_box.
            self.assertFalse(np.array_equal(frame[head_box[1] : head_box[3], head_box[0] : head_box[2]],
                                            spr[head_box[1] : head_box[3], head_box[0] : head_box[2]]), shape)
        # Distinct visemes produce distinct face pixels (e.g. A closed vs D wide open).
        self.assertFalse(np.array_equal(baked["A"], baked["D"]))

    def test_oversized_or_invalid_viseme_rejected(self) -> None:
        spr = _make_character()
        with self.assertRaises(ValueError):
            sbd.stamp_face_viseme(spr, "Z", (8, 11, 16, 16))
        big_patch = np.full((10, 10, 4), 255, dtype=np.uint8)
        with self.assertRaises(ValueError):
            sbd.stamp_face_viseme(spr, "A", (8, 11, 16, 16), mouth_sprites={"A": big_patch})


class DHashQATests(unittest.TestCase):
    def test_identical_zero_distinct_positive(self) -> None:
        spr = _make_character()
        h0 = sbd.dhash_9x8(spr)
        h1 = sbd.dhash_9x8(spr.copy())
        self.assertEqual(sbd.hamming_dist(h0, h1), 0)
        # Distinct inverted / rearranged sprite yields positive Hamming distance.
        alt = np.zeros_like(spr)
        alt[2:18, 2:10] = (240, 240, 240, 255)
        alt[18:30, 12:22] = (20, 200, 120, 255)
        h2 = sbd.dhash_9x8(alt)
        self.assertGreater(sbd.hamming_dist(h0, h2), 0)

    def test_transparent_hidden_rgb_ignored(self) -> None:
        a = _make_character()
        b = a.copy()
        transparent = b[..., 3] == 0
        b[transparent, :3] = (255, 0, 255)
        self.assertEqual(sbd.hamming_dist(sbd.dhash_9x8(a), sbd.dhash_9x8(b)), 0)

    def test_hold_detection_and_jump_detection(self) -> None:
        # 8x8 high-contrast checkerboard and its exact inverse flip all 64 dHash gradient bits.
        a = np.zeros((32, 32, 4), dtype=np.uint8)
        a[..., 3] = 255
        for y in range(8):
            for x in range(8):
                a[y * 4 : (y + 1) * 4, x * 4 : (x + 1) * 4, :3] = 255 if (x + y) % 2 == 0 else 10
        b = a.copy()
        b[..., :3] = (265 - a[..., :3].astype(np.int16)).astype(np.uint8)

        seq = [a, a.copy(), a.copy(), b]
        report = sbd.analyze_sequence_dhash(seq, dup_threshold=0, jump_threshold=20, max_hold_run=2)
        self.assertFalse(report["ok"])
        self.assertEqual(report["duplicate_pairs"], [(0, 1, 0), (1, 2, 0)])
        self.assertEqual(len(report["excessive_holds"]), 1)
        self.assertEqual(report["excessive_holds"][0]["start"], 0)
        self.assertEqual(report["excessive_holds"][0]["end"], 2)
        self.assertEqual(report["excessive_holds"][0]["length"], 3)
        self.assertEqual(len(report["large_jumps"]), 1)
        self.assertEqual(report["large_jumps"][0][:2], (2, 3))


if __name__ == "__main__":
    unittest.main()
