#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for pure-CPU InkFlow, Imprint sweep, and 24-axis SAT collision (Issue #209)."""
from __future__ import annotations

import math
import sys
import unittest
import warnings
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "skills/motion-compositing-and-joins/scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import imprint_sweep as imp  # noqa: E402
import ink_flow as flow  # noqa: E402
import sat_collision as sat  # noqa: E402


def _rot_quad(cx: float, cy: float, w: float, h: float, angle_rad: float) -> np.ndarray:
    hw, hh = 0.5 * w, 0.5 * h
    local = np.array([[-hw, -hh], [hw, -hh], [hw, hh], [-hw, hh]], dtype=np.float64)
    c, s = math.cos(angle_rad), math.sin(angle_rad)
    rot = np.array([[c, -s], [s, c]], dtype=np.float64)
    return local @ rot.T + np.array([cx, cy], dtype=np.float64)


def _shaped_arabic_word_mask(height: int, width: int, baseline_y: int, shift_y: int = 0) -> np.ndarray:
    """Synthetic already-shaped cursive Arabic word mask with one connected horizontal baseline."""
    m = np.zeros((height, width), dtype=np.float32)
    by = baseline_y + shift_y
    # Continuous cursive baseline ligature joining columns 6..38 without gaps.
    m[by : by + 2, 6:38] = 1.0
    # Ascenders (alif / lam-like stems) joined cleanly to the baseline.
    m[by - 9 : by, 8:11] = 1.0
    m[by - 7 : by, 20:22] = 1.0
    m[by - 10 : by, 33:36] = 1.0
    # Descender loop and detached diacritic dot (nuqta) above middle stem.
    m[by + 2 : by + 6, 14:17] = 0.85
    m[by - 12 : by - 10, 20:22] = 0.9
    return m


def _connected_components_count(binary: np.ndarray) -> int:
    """Pure-NumPy 4-connected component counter for small test masks."""
    h, w = binary.shape
    seen = np.zeros_like(binary, dtype=np.bool_)
    count = 0
    for y in range(h):
        for x in range(w):
            if binary[y, x] and not seen[y, x]:
                count += 1
                stack = [(y, x)]
                seen[y, x] = True
                while stack:
                    cy, cx = stack.pop()
                    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                        ny, nx = cy + dy, cx + dx
                        if 0 <= ny < h and 0 <= nx < w and binary[ny, nx] and not seen[ny, nx]:
                            seen[ny, nx] = True
                            stack.append((ny, nx))
    return count


class TestInkFlow(unittest.TestCase):
    def test_exact_endpoints_and_dtype_preservation(self) -> None:
        a32 = np.zeros((24, 16), dtype=np.float32)
        b32 = np.zeros((24, 16), dtype=np.float32)
        a32[2:8, 2:10] = 0.75
        b32[14:20, 4:14] = 1.0

        self.assertTrue(np.array_equal(flow.ink_flow_morph(a32, b32, 0.0), a32))
        self.assertTrue(np.array_equal(flow.ink_flow_morph(a32, b32, -0.5), a32))
        self.assertTrue(np.array_equal(flow.ink_flow_morph(a32, b32, 1.0), b32))
        self.assertTrue(np.array_equal(flow.ink_flow_morph(a32, b32, 1.8), b32))

        a64 = a32.astype(np.float64)
        b64 = b32.astype(np.float64)
        out0 = flow.ink_flow_morph(a64, b64, 0.0)
        out1 = flow.ink_flow_morph(a64, b64, 1.0)
        self.assertEqual(out0.dtype, np.float64)
        self.assertEqual(out1.dtype, np.float64)
        self.assertTrue(np.array_equal(out0, a64))
        self.assertTrue(np.array_equal(out1, b64))

    def test_mass_conservation_and_zero_nan(self) -> None:
        h, w = 48, 20
        a = np.zeros((h, w), dtype=np.float64)
        b = np.zeros((h, w), dtype=np.float64)
        # Multi-run anti-aliased source and target columns.
        a[4:12, 2:12] = np.linspace(0.25, 1.0, 8)[:, None]
        a[26:34, 2:12] = 0.9
        b[10:15, 5:18] = 1.0
        b[22:26, 5:18] = 0.6
        b[36:44, 5:18] = 0.8

        mass_a = float(a.sum())
        mass_b = float(b.sum())
        for t in (0.1, 0.25, 0.5, 0.75, 0.9):
            out = flow.ink_flow_morph(a, b, t)
            self.assertTrue(np.all(np.isfinite(out)))
            self.assertGreaterEqual(float(out.min()), 0.0)
            self.assertLessEqual(float(out.max()), 1.0 + 1e-6)
            expected = (1.0 - t) * mass_a + t * mass_b
            self.assertAlmostEqual(float(out.sum()), expected, places=9)
            expected_cols = (1.0 - t) * a.sum(axis=0) + t * b.sum(axis=0)
            np.testing.assert_allclose(out.sum(axis=0), expected_cols, rtol=0.0, atol=1e-10)

    def test_empty_column_guide_mapping(self) -> None:
        h, w = 40, 4
        a = np.zeros((h, w), dtype=np.float64)
        b = np.zeros((h, w), dtype=np.float64)
        # Col 0: A active [20, 30] (centroid 25.0), B empty -> guide at 10.0.
        a[20:30, 0] = 1.0
        # Col 1: A empty, B active [28, 36] (centroid 32.0) -> guide at 8.0.
        b[28:36, 1] = 1.0
        # Col 2: A active [10, 20] (centroid 15.0), B empty -> default guide=None stays at 15.0.
        a[10:20, 2] = 1.0
        # Col 3: both empty -> remains zero.

        rows = np.arange(h, dtype=np.float64) + 0.5
        out_scalar = flow.ink_flow_morph(a, b, 0.5, guide=10.0)
        self.assertAlmostEqual(float(out_scalar[:, 0].sum()), 5.0, places=10)
        c0 = float(np.dot(rows, out_scalar[:, 0]) / out_scalar[:, 0].sum())
        self.assertAlmostEqual(c0, 17.5, places=10)
        np.testing.assert_array_equal(out_scalar[:, 3], 0.0)

        guides = np.array([10.0, 8.0, 15.0, 20.0], dtype=np.float64)
        out_arr = flow.ink_flow_morph(a, b, 0.5, guide=guides)
        self.assertAlmostEqual(float(out_arr[:, 1].sum()), 4.0, places=10)
        c1 = float(np.dot(rows, out_arr[:, 1]) / out_arr[:, 1].sum())
        self.assertAlmostEqual(c1, 20.0, places=10)

        out_default = flow.ink_flow_morph(a, b, 0.5, guide=None)
        c2 = float(np.dot(rows, out_default[:, 2]) / out_default[:, 2].sum())
        self.assertAlmostEqual(c2, 15.0, places=10)

    def test_rasterize_spans_analytic_and_degenerate(self) -> None:
        # [1.3, 4.2] with mass 2.9 -> density 1.0 -> [0, 0.7, 1.0, 1.0, 0.2, 0]
        got = flow.rasterize_spans(6, np.array([1.3]), np.array([4.2]), np.array([2.9]))
        self.assertAlmostEqual(float(got.sum()), 2.9, places=12)
        np.testing.assert_allclose(got, [0.0, 0.7, 1.0, 1.0, 0.2, 0.0], atol=1e-12)
        # Same-pixel span [1.3, 1.8] mass 0.25 -> pixel 1 = 0.25
        same = flow.rasterize_spans(5, np.array([1.3]), np.array([1.8]), np.array([0.25]))
        self.assertAlmostEqual(float(same[1]), 0.25, places=12)
        np.testing.assert_allclose(same, [0.0, 0.25, 0.0, 0.0, 0.0], atol=1e-12)
        # Adjacent-pixel span [1.3, 2.2] mass 0.9 -> p1=0.7, p2=0.2
        adj = flow.rasterize_spans(5, np.array([1.3]), np.array([2.2]), np.array([0.9]))
        self.assertAlmostEqual(float(adj.sum()), 0.9, places=12)
        np.testing.assert_allclose(adj, [0.0, 0.7, 0.2, 0.0, 0.0], atol=1e-12)
        # Degenerate point span at bottom boundary y=5.0 clamps cleanly and conserves mass.
        pt = flow.rasterize_spans(5, np.array([5.0]), np.array([5.0]), np.array([0.6]))
        self.assertAlmostEqual(float(pt[4]), 0.6, places=12)
        np.testing.assert_allclose(pt, [0.0, 0.0, 0.0, 0.0, 0.6], atol=1e-12)

    def test_arabic_shaped_word_block_preservation(self) -> None:
        h, w = 44, 44
        word_a = _shaped_arabic_word_mask(h, w, baseline_y=18)
        word_b = _shaped_arabic_word_mask(h, w, baseline_y=28)
        # Baseline + stems + descender form 1 connected block; detached dot is component #2.
        self.assertEqual(_connected_components_count(word_a > 0.0), 2)
        self.assertEqual(_connected_components_count(word_b > 0.0), 2)

        for t in (0.2, 0.5, 0.8):
            morphed = flow.ink_flow_morph(word_a, word_b, t)
            self.assertTrue(np.all(np.isfinite(morphed)))
            # Every column along the joined Arabic baseline remains non-empty (no split joins).
            baseline_cols_active = np.all(morphed[:, 6:38].sum(axis=0) > 0.0)
            self.assertTrue(bool(baseline_cols_active), f"Arabic baseline split at t={t}")
            # Full word keeps exact 2 components: 1 connected cursive body + 1 detached dot.
            self.assertEqual(_connected_components_count(morphed > 0.1), 2)
            # Baseline row at interpolated position spans all joined columns 6..37 continuously.
            interp_by = int(round((1.0 - t) * 18 + t * 28))
            self.assertTrue(bool(np.all(morphed[interp_by, 6:38] > 0.5)), f"baseline gap at t={t}")
            self.assertAlmostEqual(float(morphed.sum()), float(word_a.sum()), delta=1e-4)

    def test_validation_errors(self) -> None:
        a = np.zeros((4, 4), dtype=np.float32)
        with self.assertRaises(ValueError):
            flow.ink_flow_morph(np.zeros((4,)), np.zeros((4,)), 0.5)
        with self.assertRaises(ValueError):
            flow.ink_flow_morph(a, np.zeros((4, 5), dtype=np.float32), 0.5)
        with self.assertRaises(ValueError):
            flow.ink_flow_morph(a, a, float("nan"))
        with self.assertRaises(ValueError):
            flow.ink_flow_morph(np.full((4, 4), np.nan, dtype=np.float32), a, 0.5)
        with self.assertRaises(ValueError):
            flow.ink_flow_morph(a, a, 0.5, guide=np.zeros((3,)))


class TestImprintSweep(unittest.TestCase):
    def test_analytic_contact_times_all_quadratic_branches(self) -> None:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            # Branch 1 (A > 0, B > 0): constant radius r=3 moving (0,10) -> (20,10) over t=[0, 2].
            t_move = imp.bake_contact_times(21, 25, [(0.0, 0.0, 10.0, 3.0, 2.0, 20.0, 10.0, 3.0)])
            # At (0, 10): already inside at t=0.0.
            self.assertAlmostEqual(float(t_move[10, 0]), 0.0, places=12)
            # At (10, 10): disc edge reaches x=10 when center is at x=7 -> u=7/20 -> t=0.7.
            self.assertAlmostEqual(float(t_move[10, 10]), 0.7, places=12)
            # At (10, 13): tangent graze at center x=10 -> u=0.5 -> t=1.0.
            self.assertAlmostEqual(float(t_move[13, 10]), 1.0, places=12)
            # At (10, 14): outside swept disc -> inf.
            self.assertTrue(math.isinf(float(t_move[14, 10])))

            # Branch 1 (A == 0, B > 0): moving disc speed == radius growth (dx=4, dr=4).
            t_lin = imp.bake_contact_times(15, 20, [(0.0, 2.0, 7.0, 1.0, 1.0, 6.0, 7.0, 5.0)])
            # At (10, 7): right edge is x0+r0 + u*(dx+dr) = 3 + 8*u = 10 -> u=7/8=0.875.
            self.assertAlmostEqual(float(t_lin[7, 10]), 0.875, places=12)

            # Branch 2 (A < 0, B <= 0): stationary expanding disc (dx=dy=0, r0=0 -> r1=5).
            t_grow = imp.bake_contact_times(15, 15, [(0.0, 7.0, 7.0, 0.0, 1.0, 7.0, 7.0, 5.0)])
            # At (10, 11): distance = 5 -> u = 1.0.
            self.assertAlmostEqual(float(t_grow[11, 10]), 1.0, places=12)
            # At (7, 10): distance = 3 -> u = 0.6.
            self.assertAlmostEqual(float(t_grow[10, 7]), 0.6, places=12)
            # At (13, 7): distance = 6 -> no contact.
            self.assertTrue(math.isinf(float(t_grow[7, 13])))

            self.assertEqual(len(caught), 0, f"Unexpected warnings: {caught}")

    def test_strip_continuity_across_64_row_boundaries(self) -> None:
        h, w = 140, 80
        segs = [
            imp.SweepSegment(0.0, 10.0, 20.0, 6.0, 0.6, 50.0, 70.0, 10.0),
            imp.SweepSegment(0.4, 50.0, 60.0, 8.0, 1.0, 20.0, 132.0, 4.0),
            imp.SweepSegment(0.8, 70.0, 10.0, 3.0, 1.2, 60.0, 130.0, 12.0),
        ]
        ref_t = imp.bake_contact_times(h, w, segs, strip_rows=h)
        ref_fill, ref_wet = imp.sample_imprint(ref_t, t_now=0.95, dry_time=0.25)

        for strip_rows in (64, 17, 1):
            t_strip = imp.bake_contact_times(h, w, segs, strip_rows=strip_rows)
            fill, wet = imp.render_imprint_sweep(h, w, segs, t_now=0.95, dry_time=0.25, strip_rows=strip_rows)
            self.assertTrue(np.array_equal(t_strip, ref_t), f"strip_rows={strip_rows} differed on t_hit")
            self.assertTrue(np.array_equal(fill, ref_fill), f"strip_rows={strip_rows} differed on fill")
            self.assertTrue(np.array_equal(wet, ref_wet), f"strip_rows={strip_rows} differed on wet_shine")

    def test_return_pass_never_rewets_dry_marks_and_order_independent(self) -> None:
        # First pass covers (10..30, 20) over t=[0.0, 0.2]; dry_time=0.25 -> completely dry by t=0.45.
        pass1 = imp.SweepSegment(0.0, 10.0, 20.0, 4.0, 0.2, 30.0, 20.0, 4.0)
        # Return pass sweeps back over same line and extends to x=45 over t=[0.5, 0.7].
        pass2 = imp.SweepSegment(0.5, 45.0, 20.0, 4.0, 0.7, 10.0, 20.0, 4.0)

        fill, wet = imp.render_imprint_sweep(40, 60, [pass1, pass2], t_now=0.60, dry_time=0.25)
        # At (20, 20): hit on pass1 at t=0.06, already dried by t=0.31 -> MUST remain dry at t=0.60.
        self.assertEqual(float(fill[20, 20]), 1.0)
        self.assertEqual(float(wet[20, 20]), 0.0)
        # At (42, 20): first touched by pass2 near t=0.50 -> MUST be wet at t=0.60.
        self.assertEqual(float(fill[20, 42]), 1.0)
        self.assertGreater(float(wet[20, 42]), 0.5)

        # Out-of-order segments produce bit-identical earliest contact times.
        t_fwd = imp.bake_contact_times(40, 60, [pass1, pass2])
        t_rev = imp.bake_contact_times(40, 60, [pass2, pass1])
        self.assertTrue(np.array_equal(t_fwd, t_rev))

    def test_degenerate_zero_length_segment_and_validation(self) -> None:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            dot = imp.SweepSegment(0.5, 8.0, 8.0, 0.0, 0.5, 8.0, 8.0, 0.0)
            fill, wet = imp.render_imprint_sweep(16, 16, [dot], t_now=0.5, dry_time=0.25)
            self.assertEqual(int(np.count_nonzero(fill)), 1)
            self.assertEqual(float(fill[8, 8]), 1.0)
            self.assertEqual(float(wet[8, 8]), 1.0)
            self.assertTrue(np.all(np.isfinite(fill)))
            self.assertTrue(np.all(np.isfinite(wet)))

            disc = imp.SweepSegment(0.2, 8.0, 8.0, 2.0, 0.2, 8.0, 8.0, 2.0)
            fill_d, wet_d = imp.render_imprint_sweep(16, 16, [disc], t_now=0.3, dry_time=0.2)
            self.assertEqual(int(np.count_nonzero(fill_d)), 13)
            self.assertAlmostEqual(float(wet_d[8, 8]), 0.5, places=6)
            self.assertEqual(len(caught), 0, f"Unexpected warnings: {caught}")

        with self.assertRaises(ValueError):
            imp.bake_contact_times(10, 10, [(1.0, 0.0, 0.0, 1.0, 0.5, 1.0, 1.0, 1.0)])
        with self.assertRaises(ValueError):
            imp.bake_contact_times(10, 10, [(0.0, 0.0, 0.0, -1.0, 1.0, 1.0, 1.0, 1.0)])
        with self.assertRaises(ValueError):
            imp.bake_contact_times(10, 10, [], strip_rows=0)
        with self.assertRaises(ValueError):
            imp.sample_imprint(np.zeros((4, 4)), 0.5, dry_time=0.0)


class TestSatCollision(unittest.TestCase):
    def test_24_axes_count_and_unit_norms(self) -> None:
        qa = _rot_quad(0.0, 0.0, 2.0, 2.0, 0.3)
        qb = _rot_quad(5.0, 4.0, 3.0, 1.5, -0.4)
        edges, v2v = sat.quad_sat_axes(qa, qb)
        self.assertEqual(edges.shape, (8, 2))
        self.assertEqual(v2v.shape, (16, 2))
        np.testing.assert_allclose(np.linalg.norm(edges, axis=1), 1.0, atol=1e-12)
        np.testing.assert_allclose(np.linalg.norm(v2v, axis=1), 1.0, atol=1e-12)

    def test_quad_gap_separated_touching_and_overlapping(self) -> None:
        unit_a = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]])
        # Axis-aligned separated by 2.5.
        sep_x = unit_a + np.array([3.5, 0.0])
        self.assertAlmostEqual(sat.quad_gap(unit_a, sep_x), 2.5, places=12)

        # Corner-to-corner separated diagonally: exact Euclidean distance is sqrt(2).
        sep_diag = unit_a + np.array([2.0, 2.0])
        self.assertAlmostEqual(sat.quad_gap(unit_a, sep_diag), math.sqrt(2.0), places=12)

        # Edge-touching and vertex-touching return exact 0.0.
        touch_edge = unit_a + np.array([1.0, 0.0])
        touch_corner = unit_a + np.array([1.0, 1.0])
        self.assertEqual(sat.quad_gap(unit_a, touch_edge), 0.0)
        self.assertEqual(sat.quad_gap(unit_a, touch_corner), 0.0)

        # Overlapping axis-aligned squares: exact -MTV = -0.5.
        overlap_x = unit_a + np.array([0.5, 0.0])
        self.assertAlmostEqual(sat.quad_gap(unit_a, overlap_x), -0.5, places=12)

        # Overlapping rotated squares: check negative penetration matches analytic overlap.
        # Square of side 2 centered at (0,0) rotated 45 deg has projection half-extent 1.0 on edge normals.
        rot_a = _rot_quad(0.0, 0.0, 2.0, 2.0, math.pi / 4.0)
        rot_b = _rot_quad(2.0, 0.0, 2.0, 2.0, math.pi / 4.0)
        expected_pen = math.sqrt(2.0) - 2.0
        self.assertAlmostEqual(sat.quad_gap(rot_a, rot_b), expected_pen, places=12)

        # CW vs CCW reversal and global rotation invariance.
        theta = 0.73
        rot = np.array([[math.cos(theta), -math.sin(theta)], [math.sin(theta), math.cos(theta)]])
        self.assertAlmostEqual(
            sat.quad_gap(unit_a[::-1] @ rot.T, sep_diag @ rot.T),
            math.sqrt(2.0),
            places=12,
        )
        self.assertAlmostEqual(
            sat.quad_gap(rot_a[::-1] @ rot.T, rot_b @ rot.T),
            expected_pen,
            places=12,
        )

    def test_ink_contacts_and_pixel_pass(self) -> None:
        a = np.zeros((20, 20), dtype=np.float32)
        b = np.zeros((20, 20), dtype=np.float32)
        a[2:5, 2:5] = 1.0
        # Closest pair is (4, 4) and (7, 8) -> exact 3-4-5 distance = 5.0 px.
        b[7:10, 8:11] = 1.0

        res_clear = sat.ink_contacts(a, b)
        self.assertTrue(res_clear["pass"])
        self.assertEqual(res_clear["overlap_px"], 0)
        self.assertEqual(res_clear["raw_overlap_px"], 0)
        self.assertIsNone(res_clear["bbox"])
        self.assertAlmostEqual(float(res_clear["min_gap_px"]), 5.0, places=12)
        self.assertTrue(sat.pixel_pass(a, b))

        # pad_px=4 passes gap=5.0, pad_px=5 catches contact.
        self.assertTrue(sat.pixel_pass(a, b, pad_px=4))
        res_pad = sat.ink_contacts(a, b, pad_px=5)
        self.assertFalse(res_pad["pass"])
        self.assertEqual(res_pad["raw_overlap_px"], 0)
        self.assertGreater(int(res_pad["overlap_px"]), 0)
        self.assertEqual(res_pad["bbox"], (7, 8, 8, 9))

        # Introduce 2 overlapping pixels.
        b[4, 3:5] = 0.2
        res_hit = sat.ink_contacts(a, b)
        self.assertFalse(res_hit["pass"])
        self.assertEqual(res_hit["overlap_px"], 2)
        self.assertEqual(res_hit["raw_overlap_px"], 2)
        self.assertEqual(res_hit["bbox"], (4, 3, 5, 5))
        self.assertEqual(float(res_hit["min_gap_px"]), 0.0)
        self.assertFalse(sat.pixel_pass(a, b))
        # Raising threshold above 0.2 excludes the faint overlap.
        self.assertTrue(sat.pixel_pass(a, b, threshold=0.25))

        # uint8 mask and empty mask handling.
        u8_a = np.zeros((10, 10), dtype=np.uint8)
        u8_b = np.zeros((10, 10), dtype=np.uint8)
        u8_a[2, 2] = 200
        res_empty = sat.ink_contacts(u8_a, u8_b)
        self.assertTrue(res_empty["pass"])
        self.assertTrue(math.isinf(float(res_empty["min_gap_px"])))

    def test_validation_errors(self) -> None:
        with self.assertRaises(ValueError):
            sat.quad_gap(np.zeros((3, 2)), np.zeros((4, 2)))
        with self.assertRaises(ValueError):
            sat.quad_gap(np.zeros((4, 2)), np.zeros((4, 2)))
        with self.assertRaises(ValueError):
            sat.ink_contacts(np.zeros((4, 4)), np.zeros((4, 5)))
        with self.assertRaises(ValueError):
            sat.ink_contacts(np.zeros((4, 4)), np.zeros((4, 4)), pad_px=-1)
        with self.assertRaises(ValueError):
            sat.ink_contacts(np.full((4, 4), -0.1), np.zeros((4, 4)))


if __name__ == "__main__":
    unittest.main()
