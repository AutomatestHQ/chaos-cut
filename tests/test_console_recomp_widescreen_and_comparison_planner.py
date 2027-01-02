# SPDX-License-Identifier: Apache-2.0
"""Unit tests for console_recomp_widescreen_and_comparison_planner (CSK-CUT-E1)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

_SRC_DIR = str(Path(__file__).resolve().parents[1] / "src")
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from chaos_cut.console_recomp_widescreen_and_comparison_planner import (  # noqa: E402
    CLOUD_VM_VRAM_MIB,
    VERTICAL_CENTER,
    VERTICAL_LOWER_ROW_MAX_X,
    plan_comparison_render,
)


class TestConsoleRecompComparisonPlanner(unittest.TestCase):
    def _base_audio(self) -> dict[str, float | int]:
        return {"integrated_lufs": -14.0, "true_peak_dbtp": -1.8, "alimiter_level": 0}

    def test_valid_16_9_ntsc_plan(self) -> None:
        plan = plan_comparison_render(
            region="NTSC",
            fps=60,
            duration_seconds=10,
            aspect_mode="16:9",
            input_paths=["captures/before.mp4", "captures/after.mp4"],
            libraries=["remotion"],
            ffmpeg_args=["-protocol_whitelist file", "-i", "captures/before.mp4"],
            audio_metrics=self._base_audio(),
            callouts=["<script>alert(1)</script> TIM2 HD"],
        )
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["vram_budget_mib"], CLOUD_VM_VRAM_MIB)
        self.assertEqual(plan["source_resolution"], {"width": 640, "height": 448})
        self.assertEqual(plan["canvas"], {"width": 1920, "height": 1080})
        self.assertEqual(plan["safe_box"], {"x_min": 64, "y_min": 48, "x_max": 1856, "y_max": 984})
        self.assertEqual(plan["escaped_callouts"][0], "&lt;script&gt;alert(1)&lt;/script&gt; TIM2 HD")

    def test_valid_9_16_pal_symmetric_plan(self) -> None:
        plan = plan_comparison_render(
            region="PAL",
            fps=30,
            duration_seconds=8,
            aspect_mode="9:16",
            input_paths=["captures/orig.png", "captures/hd.png"],
            libraries=[],
            ffmpeg_args=["-protocol_whitelist", "file,pipe"],
            audio_metrics=self._base_audio(),
            callouts=["Before / After"],
            lower_row_max_x=VERTICAL_LOWER_ROW_MAX_X,
        )
        self.assertTrue(plan["ok"])
        self.assertEqual(plan["source_resolution"], {"width": 640, "height": 512})
        self.assertEqual(plan["center"], {"x": VERTICAL_CENTER[0], "y": VERTICAL_CENTER[1]})
        self.assertEqual(plan["safe_box"], {"x_min": 72, "y_min": 339, "x_max": 1008, "y_max": 1581})

    def test_rejects_wall_clock_libs_rom_inputs_and_bad_audio(self) -> None:
        plan = plan_comparison_render(
            region="NTSC",
            fps=30,
            duration_seconds=5,
            aspect_mode="9:16",
            input_paths=["game.iso", "bios.rom", "main.elf"],
            libraries=["gsap", "animejs", "typed.js"],
            ffmpeg_args=["-i", "game.iso"],
            audio_metrics={"integrated_lufs": -12.0, "true_peak_dbtp": -0.5, "alimiter_level": 1},
            callouts=["test"],
            lower_row_max_x=800,
        )
        self.assertFalse(plan["ok"])
        errs = set(plan["errors"])
        self.assertIn("blocked_copyrighted_input:game.iso", errs)
        self.assertIn("blocked_copyrighted_input:bios.rom", errs)
        self.assertIn("blocked_copyrighted_input:main.elf", errs)
        self.assertIn("banned_wall_clock_lib:gsap", errs)
        self.assertIn("banned_wall_clock_lib:animejs", errs)
        self.assertIn("banned_wall_clock_lib:typed.js", errs)
        self.assertIn("missing_protocol_whitelist_file", errs)
        self.assertIn("loudness_out_of_house_range", errs)
        self.assertIn("true_peak_exceeds_limit", errs)
        self.assertIn("alimiter_level_must_be_zero", errs)
        self.assertIn("vertical_lower_row_max_x_exceeded", errs)

    def test_rejects_non_finite_audio_and_network_protocol_whitelist(self) -> None:
        plan = plan_comparison_render(
            region="NTSC",
            fps=30,
            duration_seconds=5,
            aspect_mode="16:9",
            input_paths=["captures/a.mp4"],
            libraries=[],
            ffmpeg_args=["-protocol_whitelist", "file,http,https"],
            audio_metrics={"integrated_lufs": float("nan"), "true_peak_dbtp": float("nan"), "alimiter_level": 0},
            callouts=["ok"],
        )
        self.assertFalse(plan["ok"])
        errs = set(plan["errors"])
        self.assertIn("missing_protocol_whitelist_file", errs)
        self.assertIn("loudness_out_of_house_range", errs)
        self.assertIn("true_peak_exceeds_limit", errs)

    def test_rejects_duplicate_unsafe_whitelist_and_post_input_whitelist(self) -> None:
        dup = plan_comparison_render(
            region="NTSC",
            fps=30,
            duration_seconds=5,
            aspect_mode="16:9",
            input_paths=["captures/a.mp4"],
            libraries=[],
            ffmpeg_args=["-protocol_whitelist", "file", "-protocol_whitelist", "file,http,https", "-i", "captures/a.mp4"],
            audio_metrics=self._base_audio(),
            callouts=["ok"],
        )
        self.assertFalse(dup["ok"])
        self.assertIn("missing_protocol_whitelist_file", dup["errors"])

        post_input = plan_comparison_render(
            region="NTSC",
            fps=30,
            duration_seconds=5,
            aspect_mode="16:9",
            input_paths=["captures/a.mp4"],
            libraries=[],
            ffmpeg_args=["-i", "http://example.invalid/x.mp4", "-protocol_whitelist", "file"],
            audio_metrics=self._base_audio(),
            callouts=["ok"],
        )
        self.assertFalse(post_input["ok"])
        self.assertIn("missing_protocol_whitelist_file", post_input["errors"])


if __name__ == "__main__":
    unittest.main()
