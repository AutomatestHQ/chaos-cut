# SPDX-License-Identifier: MIT
"""Unit tests for tri_viewport_bento_microinteraction_stage (ATH-CUT-E1)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import tri_viewport_bento_microinteraction_stage as stage  # noqa: E402


class TestTriViewportBentoStage(unittest.TestCase):
    def test_4x5_20_cell_bento_respects_avatar_clear_zone(self) -> None:
        cells = stage.compile_bento_cells(4, 5, reserve_lower_right_avatar=True)
        self.assertEqual(len(cells), 20)
        self.assertTrue(all(c["x1"] <= stage.AVATAR_CLEAR_X_MAX for c in cells))

    def test_choreography_foley_and_robo_mohab_tombstone(self) -> None:
        kfs = [
            stage.CursorKeyframe(15, "move", 200, 420, "accordion"),
            stage.CursorKeyframe(30, "click", 210, 430, "accordion"),
            stage.CursorKeyframe(75, "slide_confirm", 480, 900, "slide_to_confirm"),
        ]
        ok = stage.validate_short_stage_and_audio(
            avatar_pack="pixel-mohab-hd-v1",
            center_xy=(540.0, 960.0),
            fps=30,
            lufs=-14.0,
            true_peak_dbtp=-1.6,
            keyframes=kfs,
            bgm_track="automatest_zen_120bpm",
            ffmpeg_args=["-protocol_whitelist", "file,pipe", "-i", "in.mp4", "out.mp4"],
        )
        self.assertTrue(ok["ok"])
        self.assertEqual(len(ok["foley_cues"]), 2)
        self.assertAlmostEqual(ok["alimiter_limit_linear_2dbtp"], 0.794328, places=6)

        bad = stage.validate_short_stage_and_audio(
            avatar_pack="robo_mohab",
            center_xy=(500.0, 960.0),
            fps=24,
            lufs=-10.0,
            true_peak_dbtp=-0.5,
            keyframes=[stage.CursorKeyframe(10, "click", 900, 900, "toast_stack")],
            bgm_track="kanye_west_runaway",
            ffmpeg_args=["-i", "in.mp4", "-protocol_whitelist", "file"],
        )
        self.assertFalse(bad["ok"])
        self.assertGreaterEqual(len(bad["errors"]), 7)

    def test_hardening_rejects_bool_nan_and_y_out_of_bounds(self) -> None:
        with self.assertRaises(ValueError):
            stage.compile_bento_cells(True, 5)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            stage.validate_short_stage_and_audio(
                avatar_pack="pixel-mohab-hd-v1",
                center_xy=(540.0, 960.0),
                fps=30,
                lufs=float("nan"),
                true_peak_dbtp=-1.6,
                keyframes=[],
            )
        y_bad = stage.validate_short_stage_and_audio(
            avatar_pack="pixel-mohab-hd-v1",
            center_xy=(540.0, 960.0),
            fps=30,
            lufs=-14.0,
            true_peak_dbtp=-1.6,
            keyframes=[stage.CursorKeyframe(10, "click", 400, 1800, "toast_stack")],
        )
        self.assertFalse(y_bad["ok"])
        self.assertIn("CURSOR_OVERLAPS_AVATAR_OR_MARGIN", y_bad["errors"])


if __name__ == "__main__":
    unittest.main()
