#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Formula v9.3 Packaging-First, 8-Gate Virality & EDL Correlator (YTS-CUT-E1)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

SCRIPT_DIR = Path(__file__).resolve().parents[1] / "shared" / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import youtube_packaging_virality_and_edl_correlator as yts_cut  # noqa: E402


class YouTubePackagingViralityEdlTests(unittest.TestCase):
    def _five_valid_pairs(self) -> list[dict[str, object]]:
        return [
            {"title": "Why Selenium Tests Flake Under CI Load", "thumbnail_text": "ZERO SLEEP()", "click_score": 5, "deliver_score": 5},
            {"title": "Stop Guessing Explicit Waits in Java", "thumbnail_text": "3MS DOM CLOCK", "click_score": 4, "deliver_score": 4},
            {"title": "The Hidden Cost of Thread.sleep in QA", "thumbnail_text": "42X FASTER", "click_score": 4, "deliver_score": 5},
            {"title": "How Senior SDETs Stabilize Parallel Grids", "thumbnail_text": "CLEAN RETRIES", "click_score": 4, "deliver_score": 4},
            {"title": "Fix StaleElementReference Without Retries", "thumbnail_text": "ATOMIC LOCATOR", "click_score": 5, "deliver_score": 4},
        ]

    def test_packaging_first_locks_best_of_five_pairs(self) -> None:
        rep = yts_cut.evaluate_packaging_first_pairs(self._five_valid_pairs())
        self.assertTrue(rep.locked)
        self.assertEqual(rep.winning_index, 0)
        self.assertEqual(rep.gate_errors, ())

    def test_packaging_blocks_fewer_than_five_title_duplication_and_hb_bans(self) -> None:
        bad = self._five_valid_pairs()[:3]
        bad[0]["thumbnail_text"] = "Selenium Tests Flake"
        bad[1]["title"] = "Wait &mdash; Fix Flakes"
        bad[1]["thumbnail_text"] = "#01_BADGE"
        bad[2]["title"] = "Wait &#08212; Flakes"
        bad[2]["click_score"] = 99
        rep = yts_cut.evaluate_packaging_first_pairs(bad)
        self.assertFalse(rep.locked)
        self.assertIn("INSUFFICIENT_PACKAGING_PAIRS:3<5", rep.gate_errors)
        self.assertIn("THUMBNAIL_REPEATS_TITLE_WORDS", rep.pairs[0].defects)
        self.assertIn("HB5_EM_DASH_FORBIDDEN", rep.pairs[1].defects)
        self.assertIn("HB4_HASH01_BADGE_FORBIDDEN", rep.pairs[1].defects)
        self.assertIn("HB5_EM_DASH_FORBIDDEN", rep.pairs[2].defects)
        self.assertIn("SCORE_OUT_OF_RANGE_1_TO_5", rep.pairs[2].defects)

        padded = list(self._five_valid_pairs())
        padded[1] = dict(padded[1], title="Why  Selenium Tests Flake Under CI Load")
        dup_rep = yts_cut.evaluate_packaging_first_pairs(padded)
        self.assertFalse(dup_rep.locked)
        self.assertIn("DUPLICATE_PAIR_TITLE", dup_rep.pairs[1].defects)

        ar_dup = list(self._five_valid_pairs())
        ar_dup[0] = {"title": "إصلاح خطأ صوت لعب", "thumbnail_text": "خطا صوت", "click_score": 5, "deliver_score": 5}
        ar_rep = yts_cut.evaluate_packaging_first_pairs(ar_dup)
        self.assertIn("THUMBNAIL_REPEATS_TITLE_WORDS", ar_rep.pairs[0].defects)

    def test_eight_gate_virality_ship_fix_and_kill_transitions(self) -> None:
        base = {
            "demand_verified": True,
            "packaging_locked": True,
            "deliver_promise_intact": True,
            "visual_hook_s": 0.4,
            "cold_open_s": 2.8,
            "isolated_variables_count": 1,
            "squint_contrast_ratio": 7.2,
            "format_kind": "shorts_9x16",
            "max_static_span_s": 2.5,
            "changes_within_3s": 1,
            "vocal_lufs": -16.0,
            "master_lufs": -14.0,
            "true_peak_dbtp": -1.8,
            "visibility": "private_draft",
            "auto_publish": False,
        }
        ship = yts_cut.evaluate_eight_gate_virality(base)
        self.assertEqual(ship.verdict, "SHIP")
        self.assertEqual(ship.passed_gates, 8)

        fix = yts_cut.evaluate_eight_gate_virality(dict(base, squint_contrast_ratio=3.1))
        self.assertEqual(fix.verdict, "FIX")
        self.assertIn("G5_SQUINT_CONTRAST_BELOW_4_5", fix.failed_gate_codes)

        nan_fix = yts_cut.evaluate_eight_gate_virality(
            dict(base, visual_hook_s=float("nan"), isolated_variables_count=True, format_kind="SHORTS_9X16", max_static_span_s=5.0)
        )
        self.assertEqual(nan_fix.verdict, "FIX")
        self.assertIn("G3_COLD_OPEN_TIMING_DRIFT", nan_fix.failed_gate_codes)
        self.assertIn("G4_MULTI_VARIABLE_CONFOUND", nan_fix.failed_gate_codes)
        self.assertIn("G6_STATE_CHANGE_CADENCE_VIOLATION", nan_fix.failed_gate_codes)

        str_bool_kill = yts_cut.evaluate_eight_gate_virality(dict(base, demand_verified="false", visibility=""))
        self.assertEqual(str_bool_kill.verdict, "KILL")
        self.assertIn("G1_MISSING_OUTLIER_OR_COMMENT_DEMAND", str_bool_kill.failed_gate_codes)
        self.assertIn("G8_ADR008_DRAFT_CEILING_BREACH", str_bool_kill.failed_gate_codes)

        kill = yts_cut.evaluate_eight_gate_virality(dict(base, demand_verified=False))
        self.assertEqual(kill.verdict, "KILL")

    def test_eight_gate_kills_adr008_public_autopublish_bypass(self) -> None:
        verdict = yts_cut.evaluate_eight_gate_virality(
            {
                "demand_verified": True,
                "packaging_locked": True,
                "deliver_promise_intact": True,
                "visual_hook_s": 0.3,
                "cold_open_s": 2.5,
                "isolated_variables_count": 1,
                "squint_contrast_ratio": 8.0,
                "format_kind": "shorts_9x16",
                "max_static_span_s": 2.2,
                "changes_within_3s": 1,
                "vocal_lufs": -16.0,
                "master_lufs": -14.0,
                "true_peak_dbtp": -1.6,
                "visibility": "public",
                "auto_publish": True,
            }
        )
        self.assertEqual(verdict.verdict, "KILL")
        self.assertIn("G8_ADR008_DRAFT_CEILING_BREACH", verdict.failed_gate_codes)

    def test_retention_correlator_defers_under_48h_analytics_lag(self) -> None:
        rep = yts_cut.correlate_retention_cliffs_to_edl(
            duration_s=45.0,
            curve_101=None,
            published_age_hours=18.0,
        )
        self.assertTrue(rep.lag_deferred)
        self.assertEqual(rep.shorts_2s_status, "NOT_RETURNED_48H_LAG")
        self.assertEqual(rep.recut_rows, ())

    def test_retention_correlator_joins_101_bin_cliffs_with_static_and_audio_spans(self) -> None:
        curve = [100.0 - (i * 0.2) for i in range(101)]
        for j in range(30, 101):
            curve[j] -= 8.0
        rep = yts_cut.correlate_retention_cliffs_to_edl(
            duration_s=40.0,
            curve_101=curve,
            published_age_hours=72.0,
            static_spans=[(10.0, 15.0)],
            audio_anomaly_timestamps_s=[11.8],
            stayed_to_watch_2s_pct=91.5,
            outro_logo_hold_s=2.0,
            fps=30,
        )
        self.assertFalse(rep.lag_deferred)
        self.assertEqual(rep.shorts_2s_status, "ELITE_90_PLUS")
        self.assertFalse(rep.clean_payoff_end)
        actions = [r.action for r in rep.recut_rows]
        self.assertIn("CUT_DEAD_AIR_AND_INJECT_BROLL_STATE_CHANGE", actions)
        self.assertIn("REMOVE_DEAD_OUTRO_HOLD_BEFORE_STINGER", actions)

        with self.assertRaises(ValueError):
            yts_cut.correlate_retention_cliffs_to_edl(duration_s=40.0, curve_101=[90.0] * 50, published_age_hours=72.0)
        with self.assertRaises(ValueError):
            yts_cut.correlate_retention_cliffs_to_edl(duration_s=40.0, curve_101=b"a" * 101, published_age_hours=72.0)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            yts_cut.correlate_retention_cliffs_to_edl(duration_s=30.0, curve_101=curve, published_age_hours=72.0, outro_logo_hold_s=45.0)
        with self.assertRaises(ValueError):
            yts_cut.correlate_retention_cliffs_to_edl(duration_s=30.0, curve_101=curve, published_age_hours=72.0, static_spans=[(10.0, 5.0)])
        with self.assertRaises(ValueError):
            yts_cut.correlate_retention_cliffs_to_edl(duration_s=30.0, curve_101=b"", published_age_hours=10.0)  # type: ignore[arg-type]

        empty_then_valid = list(self._five_valid_pairs())
        empty_then_valid.insert(0, {"title": empty_then_valid[0]["title"], "thumbnail_text": "", "click_score": 5, "deliver_score": 5})
        ev_rep = yts_cut.evaluate_packaging_first_pairs(empty_then_valid)
        self.assertTrue(ev_rep.locked)
        self.assertNotIn("DUPLICATE_PAIR_TITLE", ev_rep.pairs[1].defects)

    def test_low_2s_stayed_to_watch_emits_frame_zero_cold_open_recut(self) -> None:
        curve = [95.0 - (i * 0.1) for i in range(101)]
        rep = yts_cut.correlate_retention_cliffs_to_edl(
            duration_s=30.0,
            curve_101=curve,
            published_age_hours=96.0,
            stayed_to_watch_2s_pct=64.0,
        )
        self.assertEqual(rep.shorts_2s_status, "FAIL_UNDER_70_SWIPE_AWAY")
        self.assertEqual(rep.recut_rows[0].start_frame, 0)
        self.assertEqual(rep.recut_rows[0].action, "REPLACE_0_TO_2S_COLD_OPEN")


if __name__ == "__main__":
    unittest.main()
