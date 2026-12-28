# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

_P = Path(__file__).resolve().parents[1] / "shared/scripts/queryable_scene_and_transcript_cut_engine.py"
_S = importlib.util.spec_from_file_location("qse", _P)
assert _S and _S.loader
qse = importlib.util.module_from_spec(_S)
_S.loader.exec_module(qse)


class TestQueryableSceneAndTranscriptCutEngine(unittest.TestCase):
    def test_scene_graph_catches_clip_contrast_rtl_and_companion_overlap(self) -> None:
        res = qse.inspect_frame_scene_graph(
            12,
            [
                {"id": "card", "role": "stage", "x1": 40, "y1": 340, "x2": 1000, "y2": 900, "z": 1},
                {"id": "sub", "role": "lower_card", "x1": 100, "y1": 1200, "x2": 820, "y2": 1320, "z": 2,
                 "fg_hex": "#777777", "bg_hex": "#666666", "font_px": 64, "text": "قصة Valve Half-Life بدون عزل"},
            ],
            dark_encode_delta_rmse=6.0,
        )
        self.assertFalse(res["ok"])
        codes = {f["code"] for f in res["fixes"]}
        self.assertTrue({"STAGE_SAFE_CENTER", "COMPANION_CLEARANCE", "LOW_CONTRAST", "TEXT_OVERFLOW", "MISSING_BDI_LTR", "DARK_BLOTCHING_ENCODE_LOSS"} <= codes)

    def test_clean_frame_passes(self) -> None:
        ok = qse.inspect_frame_scene_graph(
            0,
            [{"id": "wm", "role": "frame0_wordmark", "x1": 120, "y1": 360, "x2": 960, "y2": 560, "fg_hex": "#F8FAFC", "bg_hex": "#070914", "font_px": 36, "text": "بداية <bdi dir=\"ltr\">Half-Life</bdi>"}],
        )
        self.assertTrue(ok["ok"])

    def test_paper_edit_word_cues_and_markup_overrides(self) -> None:
        words = [
            {"word": "Zero", "start_s": 0.50, "end_s": 0.80},
            {"word": "trust", "start_s": 0.82, "end_s": 1.15},
            {"word": "mesh", "start_s": 1.20, "end_s": 1.60},
        ]
        edl = qse.compile_transcript_paper_edit(words, [(0, 2)], fps=30)
        self.assertEqual(edl["edl_spans"][0]["room_tone_dbfs"], -58.0)
        cues = qse.bind_word_cues(words, [{"beat_id": "b1", "cue_on_phrase": "trust mesh"}, {"beat_id": "b_empty", "cue_on_phrase": "   "}], fps=30)
        self.assertEqual(cues[0]["trigger_frame"], round(0.82 * 30))
        self.assertFalse(cues[1]["matched"])
        self.assertEqual(cues[1]["severity"], "P0")
        ov = qse.resolve_review_markup_to_overrides([{"frame": 45, "target_id": "title", "action": "nudge_y", "norm_bbox": [0.1, 0.2, 0.9, 0.3], "note": "lift 12px"}])
        self.assertFalse(ov["overrides"][0]["mutates_locked_asset"])


if __name__ == "__main__":
    unittest.main()
