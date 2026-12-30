#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Unit tests for ChaosCut VR Cinema OU-3D & Surround QC."""

from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
from cinema_ou3d_and_surround_qc import (  # noqa: E402
    CinemaMasterInspection,
    compute_mono_collapse_gain_db,
    detect_letterbox_roi,
    validate_chaoscut_vr_cinema_master,
)


class TestCinemaOu3dAndSurroundQc(unittest.TestCase):
    def test_detect_letterbox_239_in_1080p(self) -> None:
        rows = [0.01] * 138 + [0.42] * 804 + [0.01] * 138
        top, bottom = detect_letterbox_roi(rows)
        self.assertEqual((top, bottom), (138, 942))

    def test_2d_51_mkv_routes_to_realtime_ou3d_and_true_surround(self) -> None:
        meta = CinemaMasterInspection(
            width=1920,
            height=1080,
            active_crop_top=138,
            active_crop_bottom=942,
            stereo_layout="MONO_2D",
            audio_channels=6,
            integrated_lufs=-14.2,
            true_peak_dbtp=-1.3,
            center_dialogue_ratio=0.72,
            ou_seam_crosstalk_db=-60.0,
        )
        res = validate_chaoscut_vr_cinema_master(meta)
        self.assertTrue(res["ok"], res["errors"])
        self.assertEqual(res["audio_mode"], "TRUE_SURROUND_HRTF")
        self.assertEqual(res["video_mode"], "REALTIME_2D_TO_OU3D_VSR")
        self.assertAlmostEqual(res["active_aspect"], 2.3881, places=3)

    def test_stereo_upmix_quadrature_is_mono_safe(self) -> None:
        gain_db = compute_mono_collapse_gain_db(0.0, math.pi / 2.0)
        self.assertGreater(gain_db, -3.1)
        cancel_db = compute_mono_collapse_gain_db(0.0, math.pi)
        self.assertLess(cancel_db, -60.0)

    def test_detect_letterbox_roi_edge_cases_and_odd_n(self) -> None:
        with self.assertRaises(ValueError):
            detect_letterbox_roi([])
        with self.assertRaises(ValueError):
            detect_letterbox_roi([0.5])
        with self.assertRaises(ValueError):
            detect_letterbox_roi([0.0, float("nan"), 0.5])
        with self.assertRaises(ValueError):
            detect_letterbox_roi([0.0, float("inf"), 0.5])
        with self.assertRaises(ValueError):
            detect_letterbox_roi([0.0, True, 0.5])
        with self.assertRaises(ValueError):
            detect_letterbox_roi([0.0, 0.5, 0.5], threshold=float("nan"))
        with self.assertRaises(ValueError):
            detect_letterbox_roi([0.0, 0.5, 0.5], threshold=True)
        # Odd lengths must never return bottom_even > len(luma_rows)
        for rows in (
            [0.0, 0.0, 0.0, 0.0, 0.5],
            [0.0, 0.0, 0.5],
            [0.5, 0.0, 0.0, 0.0, 0.0],
            [0.0, 0.0, 0.5, 0.0, 0.0],
        ):
            top, bottom = detect_letterbox_roi(rows)
            self.assertGreaterEqual(top, 0)
            self.assertLess(top, bottom)
            self.assertLessEqual(bottom, len(rows))
            self.assertEqual(top % 2, 0)
        # Even lengths must enforce even alignment on BOTH top and bottom
        for rows in (
            [0.0, 0.0, 0.0, 0.5],
            [0.5, 0.0, 0.0, 0.0],
            [0.0, 0.5, 0.0, 0.0],
            [0.0] * 6,
            [0.0] * 3 + [0.4] * 5 + [0.0] * 4,
        ):
            top, bottom = detect_letterbox_roi(rows)
            self.assertGreaterEqual(top, 0)
            self.assertLess(top, bottom)
            self.assertLessEqual(bottom, len(rows))
            self.assertEqual(top % 2, 0)
            self.assertEqual(bottom % 2, 0)

    def test_validate_rejects_invalid_layout_bool_nan_and_odd_crop(self) -> None:
        base = dict(
            width=1920,
            height=1080,
            active_crop_top=138,
            active_crop_bottom=942,
            stereo_layout="MONO_2D",
            audio_channels=6,
            integrated_lufs=-14.2,
            true_peak_dbtp=-1.3,
            center_dialogue_ratio=0.72,
            ou_seam_crosstalk_db=-60.0,
        )
        # Invalid stereo layout
        r_layout = validate_chaoscut_vr_cinema_master(CinemaMasterInspection(**{**base, "stereo_layout": "SBS_FULL"}))
        self.assertFalse(r_layout["ok"])
        self.assertTrue(any(e.startswith("unsupported_stereo_layout:") for e in r_layout["errors"]))
        # Odd active crop
        r_crop = validate_chaoscut_vr_cinema_master(CinemaMasterInspection(**{**base, "active_crop_top": 139, "active_crop_bottom": 941}))
        self.assertFalse(r_crop["ok"])
        self.assertIn("active_crop_not_even_aligned", r_crop["errors"])
        # Booleans for int fields
        r_bool_dim = validate_chaoscut_vr_cinema_master(CinemaMasterInspection(**{**base, "width": True}))
        self.assertFalse(r_bool_dim["ok"])
        self.assertIn("dimensions_must_be_positive_even", r_bool_dim["errors"])
        r_bool_ch = validate_chaoscut_vr_cinema_master(CinemaMasterInspection(**{**base, "audio_channels": True}))
        self.assertFalse(r_bool_ch["ok"])
        self.assertTrue(any(e.startswith("unsupported_channel_count:") for e in r_bool_ch["errors"]))
        # NaN / Inf / bool / out-of-range floats
        for field, bad_val, expected_err in (
            ("integrated_lufs", float("nan"), "invalid_integrated_lufs"),
            ("integrated_lufs", True, "invalid_integrated_lufs"),
            ("true_peak_dbtp", float("inf"), "invalid_true_peak_dbtp"),
            ("true_peak_dbtp", False, "invalid_true_peak_dbtp"),
            ("center_dialogue_ratio", 1.2, "invalid_center_dialogue_ratio"),
            ("center_dialogue_ratio", -0.1, "invalid_center_dialogue_ratio"),
            ("center_dialogue_ratio", float("nan"), "invalid_center_dialogue_ratio"),
            ("ou_seam_crosstalk_db", float("-inf"), "invalid_ou_seam_crosstalk_db"),
            ("ou_seam_crosstalk_db", True, "invalid_ou_seam_crosstalk_db"),
        ):
            res = validate_chaoscut_vr_cinema_master(CinemaMasterInspection(**{**base, field: bad_val}))
            self.assertFalse(res["ok"], f"{field}={bad_val!r} should fail")
            self.assertIn(expected_err, res["errors"])

    def test_mono_collapse_rejects_non_finite_and_bool(self) -> None:
        for bad in (True, False, float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                compute_mono_collapse_gain_db(bad, 0.0)
            with self.assertRaises(ValueError):
                compute_mono_collapse_gain_db(0.0, bad)


if __name__ == "__main__":
    unittest.main()
