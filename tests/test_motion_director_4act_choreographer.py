#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for frame-deterministic 4-Act choreographer, safe-stage clamp, and Lottie preflight."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = str(ROOT / "shared" / "scripts")
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import motion_director_4act_choreographer as ch  # noqa: E402


class MotionDirector4ActChoreographerTests(unittest.TestCase):
    def test_4act_schedule_conserves_exact_frame_count(self) -> None:
        sched = ch.compile_4act_beat_schedule(start_frame=15, total_frames=24, fps=30)
        total = (
            sched.anticipation_frames
            + sched.action_frames
            + sched.reaction_frames
            + sched.resolution_frames
        )
        self.assertEqual(total, 24)
        self.assertGreater(sched.anticipation_frames, 0)
        self.assertEqual(sched.secondary_offset_frames, 2)
        self.assertEqual(sched.ambient_counter_ratio, -0.25)

        for fps in (24, 30, 60):
            for n in range(2, 60):
                s = ch.compile_4act_beat_schedule(start_frame=0, total_frames=n, fps=fps)
                self.assertEqual(
                    s.anticipation_frames + s.action_frames + s.reaction_frames + s.resolution_frames,
                    n,
                )
                self.assertGreaterEqual(s.resolution_frames, 0)

    def test_sub_150ms_beat_skips_act1_anticipation(self) -> None:
        sched = ch.compile_4act_beat_schedule(start_frame=0, total_frames=4, fps=30)
        self.assertEqual(sched.anticipation_frames, 0)
        self.assertEqual(
            sched.action_frames + sched.reaction_frames + sched.resolution_frames,
            4,
        )

    def test_clean_caliber_stage_and_stationary_caption_hold_pass(self) -> None:
        self.assertEqual(ch.STAGE_CENTER, (540.0, 960.0))
        self.assertEqual(ch.SAFE_X_BOUNDS, (144.0, 936.0))
        self.assertEqual(ch.SAFE_Y_BOUNDS, (339.0, 1581.0))
        self.assertEqual(ch.COMPANION_CLEARANCE_MAX_X, 772.0)
        self.assertAlmostEqual(ch.MAX_ONE_THIRD_STAGE_DX, 264.0, places=4)
        self.assertAlmostEqual(ch.MAX_ONE_THIRD_STAGE_DY, 414.0, places=4)

        issues = ch.validate_video_vs_ui_reconciliation(
            fps=30,
            clause_hold_frames=14,
            caption_jitter_px_during_hold=0.0,
            card_bbox=(144.0, 420.0, 760.0, 980.0),
            travel_dx=180.0,
            travel_dy=120.0,
            active_non_ambient_count=2,
            companion_present=True,
            component_source="const x = interpolate(frame, [0, 12], [0, 1]);",
        )
        self.assertEqual(issues, [])

    def test_caption_jitter_margin_breach_and_companion_overlap_flagged(self) -> None:
        issues = ch.validate_video_vs_ui_reconciliation(
            fps=30,
            clause_hold_frames=8,
            caption_jitter_px_during_hold=2.5,
            card_bbox=(120.0, 420.0, 820.0, 980.0),
            travel_dx=280.0,
            travel_dy=100.0,
            active_non_ambient_count=4,
            companion_present=True,
        )
        for code in (
            "INSUFFICIENT_READABLE_CLAUSE_HOLD",
            "CAPTION_HOLD_TRANSLATION_FORBIDDEN",
            "SAFE_STAGE_MARGIN_BREACH",
            "COMPANION_SAFE_BOX_COLLISION",
            "ONE_THIRD_STAGE_TRAVEL_EXCEEDED",
            "ATTENTION_BUDGET_EXCEEDED",
        ):
            self.assertIn(code, issues)

    def test_remotion_nondeterminism_flagged(self) -> None:
        issues = ch.validate_video_vs_ui_reconciliation(
            fps=30,
            clause_hold_frames=15,
            caption_jitter_px_during_hold=0.0,
            card_bbox=(144.0, 420.0, 700.0, 900.0),
            travel_dx=40.0,
            travel_dy=40.0,
            active_non_ambient_count=1,
            component_source="style={{ transition: 'all 200ms ease', transitionDuration: '200ms' }}; const r = Math.random();",
        )
        self.assertEqual(issues.count("CSS_TRANSITION_FLICKER_IN_REMOTION"), 1)
        self.assertIn("NONDETERMINISTIC_MATH_RANDOM", issues)

        # Bypasses caught & 'none' not false-positived
        bypass = ch.validate_video_vs_ui_reconciliation(
            fps=30,
            clause_hold_frames=15,
            caption_jitter_px_during_hold=0.0,
            card_bbox=(144.0, 420.0, 700.0, 900.0),
            travel_dx=0.0,
            travel_dy=0.0,
            active_non_ambient_count=1,
            component_source=(
                "Math . random?.(); Date.now?.(); requestAnimationFrame?.(cb); "
                "style={{ 'transition': 'all 200ms ease', 'transition-duration': '200ms' }};"
            ),
        )
        for code in (
            "NONDETERMINISTIC_MATH_RANDOM",
            "NONDETERMINISTIC_WALL_CLOCK",
            "NONDETERMINISTIC_RAF_LOOP",
            "CSS_TRANSITION_FLICKER_IN_REMOTION",
        ):
            self.assertIn(code, bypass)
        none_ok = ch.validate_video_vs_ui_reconciliation(
            fps=30,
            clause_hold_frames=15,
            caption_jitter_px_during_hold=0.0,
            card_bbox=(144.0, 420.0, 700.0, 900.0),
            travel_dx=0.0,
            travel_dy=0.0,
            active_non_ambient_count=1,
            component_source="/* Date() in comment */ style={{ transition: 'none !important' // disabled\n }};",
        )
        self.assertEqual(none_ok, [])
        with self.assertRaises(ValueError):
            ch.validate_video_vs_ui_reconciliation(
                fps=30,
                clause_hold_frames=15,
                caption_jitter_px_during_hold=0.0,
                card_bbox=(144.0, 420.0, 700.0, 900.0),
                travel_dx=10**400,
                travel_dy=0.0,
                active_non_ambient_count=1,
            )

    def test_lottie_export_preflight_blocks_incompatible_and_cwe95(self) -> None:
        blockers = ch.preflight_vector_lottie_export(
            {
                "repeating_gradient": True,
                "transformed_svg_gradient": True,
                "animated_alpha_color": True,
                "woff_font": True,
                "lottie_json": {"layers": [{"t": {"x": "$bm_rt = 1"}, "shapes": [{"ty": "mm"}]}]},
            }
        )
        self.assertEqual(len(blockers), 6)
        self.assertIn("LOTTIE_TRANSFORMED_SVG_GRADIENT_UNSUPPORTED", blockers)
        self.assertIn("LOTTIE_BOOLEAN_PATH_OP_UNSUPPORTED", blockers)
        self.assertIn("LOTTIE_EXPRESSION_CWE95_FORBIDDEN", blockers)
        # Cyclic dict, deep list, raw JSON string, and non-mapping guard
        cyc: dict[str, object] = {}
        cyc["self"] = cyc
        self.assertEqual(ch.preflight_vector_lottie_export({"lottie_json": cyc}), [])
        deep: object = {"$bm_rt": 1}
        for _ in range(1500):
            deep = [deep]
        self.assertEqual(ch.preflight_vector_lottie_export({"lottie_json": deep}), [])
        self.assertIn(
            "LOTTIE_EXPRESSION_CWE95_FORBIDDEN",
            ch.preflight_vector_lottie_export({"lottie_json": '{"x": "alert(1)"}'}),
        )
        # Raw JSON string with BOTH $bm_rt and ty:mm must report both; bytes & malformed JSON fail closed
        both = ch.preflight_vector_lottie_export(
            {"lottie_json": '{"layers":[{"t":{"x":"$bm_rt = 1"},"shapes":[{"ty":"mm"}]}]}'}
        )
        self.assertIn("LOTTIE_EXPRESSION_CWE95_FORBIDDEN", both)
        self.assertIn("LOTTIE_BOOLEAN_PATH_OP_UNSUPPORTED", both)
        self.assertIn(
            "LOTTIE_EXPRESSION_CWE95_FORBIDDEN",
            ch.preflight_vector_lottie_export({"lottie_json": b'{"x": "$bm_rt = 1"}'}),
        )
        self.assertIn(
            "LOTTIE_INVALID_JSON",
            ch.preflight_vector_lottie_export({"lottie_json": '{"x": "alert(1)", }'}),
        )
        with self.assertRaises(ValueError):
            ch.preflight_vector_lottie_export({"repeating_gradient": "false"})
        with self.assertRaises(ValueError):
            ch.preflight_vector_lottie_export(None)  # type: ignore[arg-type]
        # Bezier tangent numeric "x" must NOT false-positive as JS expression
        self.assertEqual(
            ch.preflight_vector_lottie_export({"lottie_json": {"o": {"x": [0.42], "y": [0.0]}}}),
            [],
        )


if __name__ == "__main__":
    unittest.main()
