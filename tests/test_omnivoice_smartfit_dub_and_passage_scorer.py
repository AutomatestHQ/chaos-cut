# SPDX-License-Identifier: Apache-2.0
"""Unit tests for omnivoice_smartfit_dub_and_passage_scorer ([OVS-CUT-E1])."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "shared" / "scripts"
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from omnivoice_smartfit_dub_and_passage_scorer import (  # noqa: E402
    audit_offline_dub_translation_retention,
    estimate_expected_speaking_duration_s,
    plan_smartfit_overlapping_timeline,
    render_karaoke_ass_sidecar,
    score_passage_and_select_retry,
    split_multilingual_sentences,
)


class TestOmniVoiceSmartFit(unittest.TestCase):
    def test_token_safe_multilingual_splitter_preserves_urls_versions_quotes(self) -> None:
        text = 'Read report.pdf at https://docs.automatest.org for v0.6.4 (beta 1.2). "Done!" Next؟ نعم۔'
        sents = split_multilingual_sentences(text)
        self.assertEqual(len(sents), 4)
        self.assertIn("report.pdf", sents[0])
        self.assertIn("https://docs.automatest.org", sents[0])
        self.assertIn("v0.6.4", sents[0])
        self.assertEqual(sents[1], '"Done!"')
        self.assertEqual(sents[2], "Next؟")
        self.assertEqual(sents[3], "نعم۔")

        self.assertEqual(split_multilingual_sentences(""), [])
        url_end = split_multilingual_sentences("Visit https://example.org. Next sentence.")
        self.assertEqual(url_end, ["Visit https://example.org.", "Next sentence."])
        sentinel_text = split_multilingual_sentences("Literal \x00OVST0\x00 and report.pdf.")
        self.assertEqual(sentinel_text, ["Literal \x00OVST0\x00 and report.pdf."])
        self.assertEqual(split_multilingual_sentences("Download archive.tar.gz now."), ["Download archive.tar.gz now."])
        self.assertEqual(split_multilingual_sentences("Go to docs.example.org now."), ["Go to docs.example.org now."])
        self.assertEqual(split_multilingual_sentences("Done.Next"), ["Done.", "Next"])

    def test_audit_offline_dub_detects_dropped_and_copied_lines(self) -> None:
        empty = audit_offline_dub_translation_retention("Hello.", "", source_lang="en", target_lang="ar", line_id="L41")
        self.assertEqual(empty.status, "NEEDS_ATTENTION")
        self.assertIn("EMPTY_TRANSLATION_OUTPUT_5020", empty.reason_codes)

        dropped = audit_offline_dub_translation_retention(
            "First sentence. Second sentence.", "جملة أولى.", source_lang="en", target_lang="ar", line_id="L42"
        )
        self.assertEqual(dropped.status, "NEEDS_ATTENTION")
        self.assertEqual(dropped.dropped_sentence_count, 1)
        self.assertIn("DROPPED_SENTENCE_DETECTED_5019", dropped.reason_codes)
        self.assertNotIn("First sentence", repr(dropped))

        copied = audit_offline_dub_translation_retention(
            "Hello world from studio", "Hello world from studio", source_lang="en", target_lang="de", line_id="L43"
        )
        self.assertEqual(copied.status, "NEEDS_ATTENTION")
        self.assertIn("COPIED_UNTRANSLATED_LINE_5017", copied.reason_codes)

        no_script = audit_offline_dub_translation_retention(
            "Welcome to the demo", "Welcome to the test", source_lang="en", target_lang="ar", line_id="L44"
        )
        self.assertEqual(no_script.status, "NEEDS_ATTENTION")
        self.assertIn("MISSING_TARGET_SCRIPT_5005", no_script.reason_codes)

        bcp47_no_script = audit_offline_dub_translation_retention(
            "Welcome to the demo", "Café résumé test", source_lang="en-US", target_lang="ar-EG", line_id="L45"
        )
        self.assertIn("MISSING_TARGET_SCRIPT_5005", bcp47_no_script.reason_codes)

        same_base = audit_offline_dub_translation_retention(
            "Hello world", "Hello world", source_lang="en", target_lang="en-US", line_id="L46"
        )
        self.assertEqual(same_base.status, "OK")

    def test_script_aware_duration_prevents_greek_arabic_inflation(self) -> None:
        el_dur = estimate_expected_speaking_duration_s("Καλημέρα κόσμε από το στούντιο", lang="el")
        ar_dur = estimate_expected_speaking_duration_s("مرحبا بالعالم من الاستوديو", lang="ar")
        ar_diac = estimate_expected_speaking_duration_s("مَرْحَبًا", lang="ar")
        ar_plain = estimate_expected_speaking_duration_s("مرحبا", lang="ar")
        yue_dur = estimate_expected_speaking_duration_s("你好世界今日測試", lang="yue")
        zh_dur = estimate_expected_speaking_duration_s("你好世界今日測試", lang="zh")
        self.assertLess(el_dur, 4.0)
        self.assertLess(ar_dur, 4.0)
        self.assertAlmostEqual(ar_diac, ar_plain, places=4)
        self.assertAlmostEqual(yue_dur, zh_dur, places=4)
        self.assertEqual(estimate_expected_speaking_duration_s(""), 0.0)

    def test_score_passage_flags_and_keeps_better_retry_take(self) -> None:
        res_bad = score_passage_and_select_retry(
            "automated verification pipeline",
            "automated pipeline",
            primary_duration_s=0.4,
            slot_duration_s=2.0,
            slot_end_clipped=True,
        )
        self.assertTrue(res_bad.should_retry)
        self.assertIn("EARLY_CUTOFF_UNDERRUN", res_bad.flags)
        self.assertIn("SLOT_END_CLIPPED_5014", res_bad.flags)

        res_best = score_passage_and_select_retry(
            "automated verification pipeline",
            "automated pipe",
            primary_duration_s=5.5,
            slot_duration_s=2.2,
            retry_asr_text="automated verification pipeline",
            retry_duration_s=2.1,
        )
        self.assertEqual(res_best.selected_take, "retry")
        self.assertGreater(res_best.selected_score, res_best.primary_score)

        res_keep_primary = score_passage_and_select_retry(
            "automated verification pipeline",
            "automated verification pipeline",
            primary_duration_s=2.0,
            slot_duration_s=2.2,
            retry_asr_text="broken",
            retry_duration_s=5.0,
        )
        self.assertEqual(res_keep_primary.selected_take, "primary")
        with self.assertRaises(ValueError):
            score_passage_and_select_retry("hello", "hello", float("nan"), 2.0)
        with self.assertRaises(ValueError):
            score_passage_and_select_retry("hello", "hello", 1.0, float("inf"))

    def test_smartfit_overlapping_speakers_slowdown_and_peak_clamp(self) -> None:
        empty_plan = plan_smartfit_overlapping_timeline([], bed_level=-2.0)
        self.assertEqual(empty_plan.overlap_group_count, 0)
        self.assertEqual(empty_plan.clamped_bed_level, 0.0)

        plan = plan_smartfit_overlapping_timeline(
            [
                {"cue_id": "c1", "speaker_id": "s1", "start_s": 1.0, "end_s": 3.0, "requested_video_slowdown": 1.15, "peak_dbtp": -2.0},
                {"cue_id": "c2", "speaker_id": "s2", "start_s": 2.0, "end_s": 4.0, "requested_video_slowdown": 1.30, "peak_dbtp": -2.0},
                {"cue_id": "c3", "speaker_id": "s1", "start_s": 5.0, "end_s": 6.0, "requested_video_slowdown": 1.0, "peak_dbtp": -3.0},
            ],
            bed_level=9.9,
        )
        self.assertEqual(plan.overlap_group_count, 2)
        self.assertEqual(plan.clamped_bed_level, 4.0)
        self.assertEqual(plan.cues[0].applied_video_slowdown, 1.3)
        self.assertEqual(plan.cues[1].applied_video_slowdown, 1.3)
        self.assertLess(plan.cues[0].peak_gain_db, 0.0)
        self.assertEqual(plan.cues[0].peak_gain_db, plan.cues[1].peak_gain_db)
        self.assertEqual(plan.cues[2].overlap_group_id, "ovg-2")
        self.assertGreater(plan.cues[2].mapped_onset_s, 5.0)
        with self.assertRaises(ValueError):
            plan_smartfit_overlapping_timeline([{"cue_id": "bad", "start_s": 3.0, "end_s": 1.0}])
        with self.assertRaises(ValueError):
            plan_smartfit_overlapping_timeline([], bed_level=float("nan"))
        with self.assertRaises(ValueError):
            plan_smartfit_overlapping_timeline([{"cue_id": "bad", "start_s": 0.0, "end_s": 1.0, "peak_dbtp": float("nan")}])
        ceil_plan = plan_smartfit_overlapping_timeline(
            [{"cue_id": "c1", "start_s": 0.0, "end_s": 1.0, "peak_dbtp": -1.4996}],
            peak_limit_dbtp=empty_plan.peak_limit_dbtp,
        )
        self.assertLessEqual(ceil_plan.cues[0].peak_gain_db, -0.001)

    def test_karaoke_ass_cjk_no_space_and_dual_layout_fallback(self) -> None:
        ass_zh = render_karaoke_ass_sidecar(
            [
                {
                    "start_s": 0.0,
                    "end_s": 1.5,
                    "tokens": [
                        {"word": "你好", "duration_s": 0.5},
                        {"word": "世界", "duration_s": 0.5},
                    ],
                }
            ],
            lang="zh",
            dual_layout=False,
        )
        self.assertIn("{\\kf50}你好{\\kf50}世界", ass_zh)
        self.assertNotIn("你好 ", ass_zh)

        ass_dual = render_karaoke_ass_sidecar(
            [{"start_s": 0.0, "end_s": 1.5, "text": "{\\pos(0,0)\\kf50}Hello\nDialogue: 0,injected"}],
            lang="zh_CN",
            dual_layout=True,
            style_name="Default,Evil\nInjected",
        )
        self.assertIn(",static-dual,\\pos(0,0)\\kf50Hello Dialogue: 0,injected", ass_dual)
        self.assertIn("Style: Default Evil Injected,", ass_dual)
        self.assertNotIn("{", ass_dual)
        self.assertNotIn("}", ass_dual)
        with self.assertRaises(ValueError):
            render_karaoke_ass_sidecar([{"start_s": float("nan"), "end_s": 1.0, "text": "Hi"}])
        with self.assertRaises(ValueError):
            render_karaoke_ass_sidecar([{"start_s": 2.0, "end_s": 1.0, "text": "Hi"}])


if __name__ == "__main__":
    unittest.main()
