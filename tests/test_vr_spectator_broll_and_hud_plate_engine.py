# SPDX-License-Identifier: MIT
"""Unit tests for shared.scripts.vr_spectator_broll_and_hud_plate_engine."""

from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

_MOD_PATH = Path(__file__).resolve().parents[1] / "shared" / "scripts" / "vr_spectator_broll_and_hud_plate_engine.py"
_SPEC = importlib.util.spec_from_file_location("vr_spectator_engine", _MOD_PATH)
assert _SPEC and _SPEC.loader
eng = importlib.util.module_from_spec(_SPEC)
sys.modules["vr_spectator_engine"] = eng
_SPEC.loader.exec_module(eng)


class TestVrSpectatorBrollAndHudPlateEngine(unittest.TestCase):
    def test_sbs_and_ou_single_eye_crops_preserve_even_yuv420p_bounds(self) -> None:
        sbs_916 = eng.plan_single_eye_spectator_crop("sbs", 3840, 1080, target_aspect="9:16", eye="left")
        self.assertEqual(sbs_916.crop_w % 2, 0)
        self.assertEqual(sbs_916.crop_h % 2, 0)
        self.assertLess(sbs_916.crop_x + sbs_916.crop_w, 1921)

        ou_169 = eng.plan_single_eye_spectator_crop("ou", 1920, 2160, target_aspect="16:9", eye="right")
        self.assertGreaterEqual(ou_169.crop_y, 1080)
        self.assertEqual(ou_169.crop_w, 1920)
        self.assertEqual(ou_169.crop_h, 1080)

    def test_caliber_hud_spec_enforces_flash_disparity_and_tokens(self) -> None:
        hud = eng.build_caliber_vr_telemetry_hud_spec(fps=90, p99_frame_ms=8.12, disparity_deg=0.9, flash_hz=1.8)
        self.assertEqual(hud["brand_title"], "Chaos VR")
        self.assertEqual(hud["accent_hex"], "#4ADE32")
        with self.assertRaises(ValueError):
            eng.build_caliber_vr_telemetry_hud_spec(fps=60, p99_frame_ms=14.0, disparity_deg=2.0, flash_hz=1.0)
        with self.assertRaises(ValueError):
            eng.build_caliber_vr_telemetry_hud_spec(fps=60, p99_frame_ms=14.0, disparity_deg=0.8, flash_hz=3.5)

    def test_right_eye_no_bleed_on_non_mod_4_dimensions(self) -> None:
        # SBS: src_w=1922 -> half=961 -> right eye starts at >= 962 (even), never bleeds into left eye
        sbs_r = eng.plan_single_eye_spectator_crop("sbs", 1922, 1080, target_aspect="9:16", eye="right")
        self.assertGreaterEqual(sbs_r.crop_x, 962)
        self.assertEqual(sbs_r.crop_x % 2, 0)
        self.assertEqual(sbs_r.crop_w % 2, 0)
        self.assertLessEqual(sbs_r.crop_x + sbs_r.crop_w, 1922)

        # OU: src_h=2162 -> half=1081 -> right eye starts at >= 1082 (even), never bleeds into left eye
        ou_r = eng.plan_single_eye_spectator_crop("ou", 1920, 2162, target_aspect="16:9", eye="right")
        self.assertGreaterEqual(ou_r.crop_y, 1082)
        self.assertEqual(ou_r.crop_y % 2, 0)
        self.assertEqual(ou_r.crop_h % 2, 0)
        self.assertLessEqual(ou_r.crop_y + ou_r.crop_h, 2162)

        # Non-string / bool / non-int input validation
        with self.assertRaises(ValueError):
            eng.plan_single_eye_spectator_crop("sbs", True, 1080)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            eng.plan_single_eye_spectator_crop("sbs", 1920, 1080.0)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            eng.plan_single_eye_spectator_crop(123, 1920, 1080)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            eng.plan_single_eye_spectator_crop("sbs", 1920, 1080, eye=None)  # type: ignore[arg-type]

        # Whitespace-padded target_aspect is normalized cleanly
        padded = eng.plan_single_eye_spectator_crop("sbs", 3840, 1080, target_aspect=" 9:16 ", eye="left")
        self.assertEqual(padded.target_aspect, "9:16")

    def test_hud_spec_light_mode_tokens(self) -> None:
        hud = eng.build_caliber_vr_telemetry_hud_spec(
            fps=60, p99_frame_ms=12.34, disparity_deg=0.4, flash_hz=0.8, dark_mode=False
        )
        self.assertEqual(hud["surface_hex"], "#FFFFFF")
        self.assertEqual(hud["accent_hex"], "#3C8527")
        self.assertEqual(hud["text_hex"], "#0F172A")

    def test_hud_spec_rejects_nan_inf_negative_bool_and_includes_legacy_hexes(self) -> None:
        self.assertTrue(
            {"#005596", "#F2F7FC", "#FFB547", "#06080D", "#10141C", "#FF3B4D"}.issubset(eng.BANNED_HEXES)
        )
        base = dict(fps=90, p99_frame_ms=8.0, disparity_deg=0.5, flash_hz=1.0, dark_mode=True)
        for bad_fps in (True, False, 0, -60, 60.0):
            with self.assertRaises(ValueError):
                eng.build_caliber_vr_telemetry_hud_spec(**{**base, "fps": bad_fps})
        for bad_ms in (True, -0.1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                eng.build_caliber_vr_telemetry_hud_spec(**{**base, "p99_frame_ms": bad_ms})
        for bad_disp in (True, float("nan"), float("inf"), float("-inf")):
            with self.assertRaises(ValueError):
                eng.build_caliber_vr_telemetry_hud_spec(**{**base, "disparity_deg": bad_disp})
        for bad_flash in (True, -0.5, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                eng.build_caliber_vr_telemetry_hud_spec(**{**base, "flash_hz": bad_flash})
        with self.assertRaises(ValueError):
            eng.build_caliber_vr_telemetry_hud_spec(**{**base, "dark_mode": 1})  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
