# SPDX-License-Identifier: MIT
"""Unit tests for unslop_before_after_story_and_split_wipe_planner (USP-CUT-E1)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import tempfile
import unittest

MOD_PATH = Path(__file__).resolve().parents[1] / "scripts" / "unslop_before_after_story_and_split_wipe_planner.py"
SPEC = importlib.util.spec_from_file_location("story_planner", MOD_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class TestUnslopStoryPlanner(unittest.TestCase):
    def test_chromium_container_safe_flags_and_env_binary(self) -> None:
        cfg = MOD.build_chromium_launch_args({"CHAOSCUT_CHROMIUM_BIN": "/usr/bin/chromium-safe"})
        self.assertEqual(cfg["executable_path"], "/usr/bin/chromium-safe")
        self.assertIn("--no-sandbox", cfg["args"])
        self.assertIn("--disable-dev-shm-usage", cfg["args"])
        self.assertTrue(cfg["container_safe"])
        self.assertIsNone(MOD.build_chromium_launch_args({"CHAOSCUT_CHROMIUM_BIN": "   "})["executable_path"])
        for bad_bin in ("--evil-flag", "\u200b--evil-flag", "/usr/bin/chr\x7f"):
            with self.assertRaises(ValueError):
                MOD.build_chromium_launch_args({"CHAOSCUT_CHROMIUM_BIN": bad_bin})

    def test_arabic_rtl_word_cluster_and_bdi_wrapping(self) -> None:
        out = MOD.format_bilingual_rtl_title("\u062a\u062d\u0633\u064a\u0646 UI \u0648 OKLCH \u0644\u0644\u0645\u0648\u0642\u0639")
        self.assertIn('dir="rtl"', out)
        self.assertIn('data-shaping="word-cluster"', out)
        self.assertIn('<bdi dir="ltr">UI</bdi>', out)
        self.assertIn('<bdi dir="ltr">OKLCH</bdi>', out)
        self.assertIn("\u062a\u062d\u0633\u064a\u0646", out)
        # BiDi override Cf chars are stripped
        stripped = MOD.format_bilingual_rtl_title("\u202e\u062a\u062d\u0633\u064a\u0646 UI")
        self.assertNotIn("\u202e", stripped)

    def test_output_path_confinement_blocks_traversal_and_root_self(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "out"
            root.mkdir()
            ok_path = MOD.story_output_confinement(root / "story.mp4", root)
            self.assertTrue(str(ok_path).startswith(str(root.resolve())))
            with self.assertRaises(ValueError):
                MOD.story_output_confinement(root / ".." / "escape.mp4", root)
            with self.assertRaises(ValueError):
                MOD.story_output_confinement(root, root)
            for bad_path in (None, False, 123):
                with self.assertRaises(ValueError):
                    MOD.story_output_confinement(bad_path, root)  # type: ignore[arg-type]
                with self.assertRaises(ValueError):
                    MOD.story_output_confinement(root / "a.mp4", bad_path)  # type: ignore[arg-type]

    def test_log_harmonic_beats_cover_us01_to_us10_under_300_frames(self) -> None:
        beats = MOD.plan_split_wipe_beats(duration_sec=9.0, fps=30)
        self.assertEqual(len(beats), 10)
        self.assertEqual(beats[0]["tip"], "US01")
        self.assertEqual(beats[-1]["tip"], "US10")
        self.assertEqual(beats[-1]["end_frame"], 270)
        self.assertEqual(beats[-1]["wipe_progress_pct"], 100.0)
        self.assertTrue(all(beats[i]["end_frame"] == beats[i + 1]["start_frame"] for i in range(9)))

    def test_duration_cap_and_hardening_enforced(self) -> None:
        with self.assertRaises(ValueError):
            MOD.plan_split_wipe_beats(duration_sec=10.5)
        with self.assertRaises(ValueError):
            MOD.plan_split_wipe_beats(duration_sec=float("nan"))
        with self.assertRaises(ValueError):
            MOD.plan_split_wipe_beats(fps=True)  # type: ignore[arg-type]

    def test_build_story_plan_profiles_and_loudness(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p1 = MOD.build_story_plan("Clean UI Before/After", "story_1x1", Path(td) / "a.mp4", td, 8.0)
            p2 = MOD.build_story_plan("Clean UI Before/After", "short_9x16", Path(td) / "b.mp4", td, 9.5)
            self.assertEqual((p1["width"], p1["height"]), (1080, 1080))
            self.assertEqual((p2["width"], p2["height"]), (1080, 1920))
            self.assertLessEqual(p2["total_frames"], 300)
            self.assertEqual(p1["loudness"]["target_lufs"], -14.0)
            self.assertEqual(p1["loudness"]["true_peak_dbtp"], -1.5)
            self.assertAlmostEqual(p1["loudness"]["alimiter_limit_linear_2dbtp"], 0.794328, places=6)


if __name__ == "__main__":
    unittest.main()
