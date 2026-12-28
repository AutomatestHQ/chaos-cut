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
                {"id": "card", "role": "stage", "x1": -20, "y1": 340, "x2": 1110, "y2": 900, "z": 1},
                {
                    "id": "sub",
                    "role": "lower_card",
                    "x1": 100,
                    "y1": 1200,
                    "x2": 820,
                    "y2": 1320,
                    "z": 2,
                    "fg_hex": "#777777",
                    "bg_hex": "#666666",
                    "font_px": 64,
                    "text": "قصة Valve Half-Life بدون عزل",
                },
            ],
            dark_encode_delta_rmse=6.0,
        )
        self.assertFalse(res["ok"])
        codes = {f["code"] for f in res["fixes"]}
        self.assertTrue(
            {
                "STAGE_SAFE_CENTER",
                "FRAME_CLIP_OVERFLOW",
                "COMPANION_CLEARANCE",
                "LOW_CONTRAST",
                "TEXT_OVERFLOW",
                "MISSING_BDI_LTR",
                "DARK_BLOTCHING_ENCODE_LOSS",
            }
            <= codes
        )
        clip = next(f for f in res["fixes"] if f["code"] == "FRAME_CLIP_OVERFLOW")
        self.assertEqual(clip["clip_left_px"], 20.0)
        self.assertEqual(clip["clip_right_px"], 102.0 - 72.0)
        self.assertNotIn("delta_x_px", clip)

    def test_clean_frame_and_valid_companion_alcove_pass(self) -> None:
        ok = qse.inspect_frame_scene_graph(
            0,
            [
                {
                    "id": "wm",
                    "role": "frame0_wordmark",
                    "x1": 120,
                    "y1": 360,
                    "x2": 960,
                    "y2": 560,
                    "fg_hex": "#F8FAFC",
                    "bg_hex": "#070914",
                    "font_px": 36,
                    "text": 'بداية <bdi dir="ltr" style="color:#FFD08A;">Half-Life</bdi>',
                },
                {
                    "id": "companion",
                    "role": "companion",
                    "x1": 792,
                    "y1": 1159,
                    "x2": 984,
                    "y2": 1351,
                },
            ],
        )
        self.assertTrue(ok["ok"], ok["fixes"])

    def test_scene_graph_edge_guards(self) -> None:
        # Invalid/short hex fails closed instead of silently returning 0.0 luminance.
        with self.assertRaises(ValueError):
            qse.wcag_contrast("invalid", "#FFFFFF")
        with self.assertRaises(ValueError):
            qse.wcag_contrast("#fff", "#000000")
        # Mid-gray frame0_wordmark picks higher-contrast #FFFFFF (5.74) over #0F172A (3.11).
        low = qse.inspect_frame_scene_graph(
            0,
            [{"id": "wm", "role": "frame0_wordmark", "x1": 120, "y1": 100, "x2": 960, "y2": 200, "fg_hex": "#777777", "bg_hex": "#666666"}],
        )
        self.assertEqual(low["fixes"][0]["contrast_fix_hex"], "#FFFFFF")
        # Inverted bbox fails P0; BiDi parser rejects attr/comment/nested/entity bypasses without false positives.
        bad = qse.inspect_frame_scene_graph(
            1,
            [
                {"id": "inv", "role": "stage", "x1": 500, "y1": 200, "x2": 200, "y2": 300},
                {"id": "bdi_bad", "role": "stage", "x1": 120, "y1": 400, "x2": 960, "y2": 500, "font_px": 24, "text": "بداية <bdi dir=\"ltr'>Half-Life</bdi>"},
                {"id": "bdi_cmt", "role": "stage", "x1": 120, "y1": 600, "x2": 960, "y2": 700, "font_px": 24, "text": "بداية <!-- <bdi dir=\"ltr\"> -->Valve<!-- </bdi> -->"},
                {"id": "bdi_data", "role": "stage", "x1": 120, "y1": 800, "x2": 960, "y2": 900, "font_px": 24, "text": 'بداية <bdi data-dir="ltr" dir="rtl">Valve</bdi>'},
                {"id": "bdi_title", "role": "stage", "x1": 120, "y1": 950, "x2": 960, "y2": 1050, "font_px": 24, "text": 'بداية <bdi dir="rtl" title="dir=\'ltr\'">Valve</bdi>'},
                {"id": "bdi_nest", "role": "stage", "x1": 120, "y1": 1100, "x2": 960, "y2": 1200, "font_px": 24, "text": 'بداية <bdi dir="ltr"><bdi dir="rtl">Valve</bdi></bdi>'},
                {"id": "bdi_ent", "role": "stage", "x1": 120, "y1": 1250, "x2": 960, "y2": 1350, "font_px": 24, "text": "&#1576;&#1583;&#1575;&#1610;&#1577; Valve"},
                {"id": "ar_span", "role": "stage", "x1": 120, "y1": 1400, "x2": 960, "y2": 1500, "font_px": 24, "text": 'بداية <span style="color:#FFD08A;">النهاية</span>'},
            ],
        )
        self.assertEqual(sum(1 for f in bad["fixes"] if f["code"] == "INVALID_BBOX"), 1)
        self.assertEqual(
            {f["id"] for f in bad["fixes"] if f["code"] == "MISSING_BDI_LTR"},
            {"bdi_bad", "bdi_cmt", "bdi_data", "bdi_title", "bdi_nest", "bdi_ent"},
        )
        # lower_card 772 px rule is 1080x1920 vertical-only; does not fire on 1920x1080.
        land = qse.inspect_frame_scene_graph(
            0, [{"id": "sub", "role": "lower_card", "x1": 100, "y1": 800, "x2": 1200, "y2": 920}], canvas_w=1920, canvas_h=1080
        )
        self.assertTrue(land["ok"], land["fixes"])
        with self.assertRaises(ValueError):
            qse.inspect_frame_scene_graph(0, [], dark_encode_delta_rmse=float("nan"))

    def test_paper_edit_word_cues_and_markup_overrides(self) -> None:
        words = [
            {"word": "Zero,", "start_s": 0.50, "end_s": 0.80},
            {"word": "trust!", "start_s": 0.82, "end_s": 1.15},
            {"word": "mesh.", "start_s": 1.20, "end_s": 1.60},
        ]
        edl = qse.compile_transcript_paper_edit(words, [(0, 2)], fps=30)
        self.assertEqual(edl["edl_spans"][0]["room_tone_dbfs"], -58.0)
        self.assertGreater(edl["edl_spans"][0]["end_frame"], edl["edl_spans"][0]["start_frame"])
        for bad_kwargs in ({"fps": 0}, {"pad_s": -0.1}, {"short_grace_s": -0.1}):
            with self.assertRaises(ValueError):
                qse.compile_transcript_paper_edit(words, [(0, 1)], **bad_kwargs)
        with self.assertRaises(ValueError):
            qse.compile_transcript_paper_edit(words, [(0, 1), (1, 2)])
        with self.assertRaises(ValueError):
            qse.compile_transcript_paper_edit([{"word": "x", "start_s": float("nan"), "end_s": 1.0}], [(0, 0)])

        cues = qse.bind_word_cues(words, [{"beat_id": "b1", "cue_on_phrase": "trust mesh"}, {"beat_id": "b_empty", "cue_on_phrase": "   "}], fps=30)
        self.assertEqual(cues[0]["trigger_frame"], round(0.82 * 30))
        self.assertFalse(cues[1]["matched"])
        self.assertEqual(cues[1]["severity"], "P0")
        with self.assertRaises(ValueError):
            qse.bind_word_cues(words, [], fps=0)

        ov = qse.resolve_review_markup_to_overrides([
            {"frame": 90, "target_id": "late", "action": "nudge_y", "norm_bbox": [0.1, 0.2, 0.9, 0.3], "note": "second"},
            {"frame": 45, "target_id": "title", "action": "nudge_y", "norm_bbox": [0.1, 0.2, 0.9, 0.3], "note": "lift 12px"},
        ])
        self.assertEqual([o["frame"] for o in ov["overrides"]], [45, 90])
        self.assertFalse(ov["overrides"][0]["mutates_locked_asset"])
        for bad_m in (
            {"frame": -1, "action": "x", "norm_bbox": [0.1, 0.2, 0.3, 0.4]},
            {"frame": 1, "action": "x", "norm_bbox": [float("nan"), 0.2, 0.3, 0.4]},
            {"frame": 1, "action": "x", "norm_bbox": [0.9, 0.2, 0.1, 0.4]},
            {"frame": 1, "action": "x", "norm_bbox": [0.1, 0.2, 0.3]},
            {"frame": 1, "action": "x", "norm_bbox": [-0.1, 0.2, 0.3, 0.4]},
        ):
            with self.assertRaises(ValueError):
                qse.resolve_review_markup_to_overrides([bad_m])


if __name__ == "__main__":
    unittest.main()
