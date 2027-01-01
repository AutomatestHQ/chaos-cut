# SPDX-License-Identifier: Apache-2.0
"""Unit tests for uiux101_rapid_dictionary_and_bento_scene."""
from __future__ import annotations

import math
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import uiux101_rapid_dictionary_and_bento_scene as s  # noqa: E402


class TestChaosCutUiUx101Scene(unittest.TestCase):
    def test_9_16_symmetric_rapid_dictionary_and_fade_the_rest(self) -> None:
        scene = s.compile_rapid_dictionary_scene(active_index=9, aspect="9:16")
        self.assertEqual(scene["symmetric_center_x"], 540.0)
        self.assertEqual(scene["cpu_failover_vram_mib"], 0)
        self.assertEqual(scene["optical_play_nudge_px"], 4.0)
        self.assertEqual(scene["bento_showcase"]["widgets_count"], 6)
        self.assertEqual(scene["bento_showcase"]["pre_cue_pill_lead_ms"], 180)
        self.assertTrue(scene["bento_showcase"]["uses_semantic_tokens_only"])
        active = [it for it in scene["checklist_items"] if it["opacity"] == 1.0]
        dimmed = [it for it in scene["checklist_items"] if it["opacity"] == 0.42]
        self.assertEqual(len(active), 1)
        self.assertEqual(active[0]["label"], "Semantic tokens")
        self.assertEqual(len(dimmed), 9)

    def test_16_9_training_layout_and_inward_gaze(self) -> None:
        scene = s.compile_rapid_dictionary_scene(
            active_index=4,
            aspect="16:9",
            presenter_gaze_target_x=1380.0,
            play_button_diameter_px=60.0,
        )
        self.assertEqual(scene["symmetric_center_x"], 960.0)
        self.assertEqual(scene["optical_play_nudge_px"], 5.0)
        self.assertEqual(scene["bento_showcase"]["bounds"]["center_x"], 1380.0)

    def test_bans_red_stopwatch_offstage_gaze_and_invalid_inputs(self) -> None:
        for bad_chrome in (
            ("red_7seg_stopwatch",),
            ("RED_TIMER_BADGE",),
            ("floating-red-timer",),
            ("digital-countdown-5470",),
            ("stop-watch",),
            ("stop_watch",),
            ("count-down",),
            ("redTimer",),
            ("red.timer",),
            ("red__timer",),
            ("7.seg",),
            "red_7seg_stopwatch",
        ):
            with self.assertRaises(ValueError):
                s.compile_rapid_dictionary_scene(chrome_widgets=bad_chrome)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            s.compile_rapid_dictionary_scene(terms="0123456789")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            s.compile_rapid_dictionary_scene(presenter_gaze_target_x=20.0)
        with self.assertRaises(ValueError):
            s.compile_rapid_dictionary_scene(presenter_gaze_target_x=math.nan)
        with self.assertRaises(ValueError):
            s.compile_rapid_dictionary_scene(presenter_gaze_target_x=10**400)
        with self.assertRaises(ValueError):
            s.compile_rapid_dictionary_scene(word_timestamps_ms=[])
        with self.assertRaises(ValueError):
            s.compile_rapid_dictionary_scene(word_timestamps_ms=[-10] + [i * 1000 for i in range(1, 10)])
        with self.assertRaises(ValueError):
            s.compile_rapid_dictionary_scene(play_button_diameter_px=0.0)


if __name__ == "__main__":
    unittest.main()
