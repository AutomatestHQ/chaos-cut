# SPDX-License-Identifier: MIT
"""Unit tests for window_seat_callout_and_morph_planner (WSA-CUT-E1)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from chaos_cut import window_seat_callout_and_morph_planner as planner  # noqa: E402


class TestWindowSeatCalloutAndMorphPlanner(unittest.TestCase):
    def test_vertical_and_landscape_specs(self) -> None:
        v = planner.canvas_spec("9:16")
        self.assertEqual((v["width"], v["height"]), (1080, 1920))
        self.assertEqual(v["center"], (540.0, 960.0))
        self.assertEqual(v["safe_x"], (72, 1008))
        self.assertEqual(v["safe_y"], (339, 1581))
        self.assertEqual(v["lower_row_max_x"], 772)
        h = planner.canvas_spec("16:9")
        self.assertEqual((h["width"], h["height"]), (1920, 1080))

    def test_callout_clamping_and_html_escape(self) -> None:
        pill = planner.plan_callout_pill(
            '<script>alert("xss")</script>',
            frame_start=0,
            frame_end=30,
            x=999.0,
            y=1900.0,
            aspect="9:16",
            lower_row=True,
        )
        self.assertEqual(pill.x, 772.0)
        self.assertEqual(pill.y, 1581.0)
        self.assertNotIn("<script>", pill.label_html)
        self.assertIn("&lt;script&gt;", pill.label_html)

    def test_wall_clock_lib_rejection_including_obfuscation(self) -> None:
        bad = planner.validate_no_wall_clock_libs("import gsap from 'gsap'; // typed.js")
        self.assertFalse(bad["ok"])
        self.assertIn("gsap", bad["banned_hits"])
        self.assertIn("typed.js", bad["banned_hits"])
        self.assertEqual(bad["vram_mib"], 0)
        obf = planner.validate_no_wall_clock_libs("import g\u200bsap from 'g&#x73;ap';")
        self.assertFalse(obf["ok"])
        self.assertIn("gsap", obf["banned_hits"])

    def test_loudness_and_reel_plan(self) -> None:
        self.assertTrue(planner.validate_house_loudness(-14.0, -1.6)["ok"])
        self.assertFalse(planner.validate_house_loudness(-14.0, -0.8)["ok"])
        plan = planner.build_window_seat_reel_plan(aspect="9:16")
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["fps"], 30)
        self.assertEqual(plan["vram_mib"], 0)
        self.assertFalse(plan["has_nan"])
        self.assertEqual(plan["loupe_frames"], 30)
        self.assertEqual(plan["shade_frames"], 30)
        self.assertEqual(plan["morph_frames"], 16)

    def test_shade_pull_and_flip_morph_endpoints_and_reduced_motion(self) -> None:
        shade = planner.plan_cabin_shade_pull(0, 10, max_occlusion=0.7)
        self.assertAlmostEqual(shade[0].warm_amber_occlusion, 0.0, places=6)
        self.assertAlmostEqual(shade[-1].warm_amber_occlusion, 0.7, places=6)
        shade_rm = planner.plan_cabin_shade_pull(0, 10, max_occlusion=0.7, reduced_motion=True)
        self.assertTrue(all(f.pull_progress == 1.0 for f in shade_rm))

        morph = planner.plan_shared_element_flip_morph(
            {"x": 10.0, "y": 20.0, "width": 100.0, "height": 50.0},
            {"x": 50.0, "y": 60.0, "width": 200.0, "height": 120.0},
            frame_start=0,
            frame_end=15,
            start_radius_px=32.0,
            end_radius_px=24.0,
        )
        self.assertAlmostEqual(morph[0].x, 10.0, places=3)
        self.assertAlmostEqual(morph[-1].x, 50.0, places=3)
        self.assertAlmostEqual(morph[-1].border_radius_px, 24.0, places=3)
        morph_rm = planner.plan_shared_element_flip_morph(
            {"x": 10.0, "y": 20.0, "width": 100.0, "height": 50.0},
            {"x": 50.0, "y": 60.0, "width": 200.0, "height": 120.0},
            frame_start=0,
            frame_end=15,
            reduced_motion=True,
        )
        self.assertTrue(all(m.x == 50.0 and m.progress == 1.0 for m in morph_rm))

    def test_hardening_rejects_trailing_newline_hex_bool_nan_and_non_str_source(self) -> None:
        with self.assertRaises(ValueError):
            planner.plan_callout_pill("ok", frame_start=0, frame_end=10, x=500.0, y=500.0, accent_hex="#3C8527\n")
        with self.assertRaises(ValueError):
            planner.plan_callout_pill("ok", frame_start=False, frame_end=10, x=500.0, y=500.0)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            planner.validate_house_loudness(float("nan"), -1.6)
        for bad_src in (None, False, 0, [], {}):
            with self.assertRaises(ValueError):
                planner.validate_no_wall_clock_libs(bad_src)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
