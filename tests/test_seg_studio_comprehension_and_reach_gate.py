# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ChaosCut Wave SEG Studio Comprehension, Drift & Media Probe Gate."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))

from seg_studio_comprehension_and_reach_gate import (  # noqa: E402
    ScriptCue,
    TimelineBeat,
    audit_stage6_naive_viewer_comprehension,
    build_safe_media_probe_plan,
    classify_probe_outcome,
    detect_script_timeline_drift,
    select_preferred_subtitle_track,
    validate_shortlink_redirect,
)


class SegStudioComprehensionAndReachTests(unittest.TestCase):
    def test_stage6_flags_missing_hook_dangling_callback_and_undefined_acronym(self) -> None:
        cues = (
            ScriptCue("c1", 0.0, 2.5, "As we saw earlier, XZRQ speeds up every run.", has_hook_marker=False),
        )
        issues = audit_stage6_naive_viewer_comprehension(cues)
        codes = {item.code for item in issues}
        self.assertIn("LATE_OR_MISSING_HOOK", codes)
        self.assertIn("DANGLING_CONTEXT_CALLBACK", codes)
        self.assertIn("UNDEFINED_ACRONYM_FOR_NAIVE_VIEWER", codes)

    def test_drift_detector_classifies_missing_deliberate_and_unexplained(self) -> None:
        cues = (
            ScriptCue("c1", 0.0, 2.0, "Stop flaky UI tests today.", has_hook_marker=True),
            ScriptCue("c2", 2.0, 5.5, "Run deterministic gates on every commit."),
            ScriptCue("c3", 5.5, 8.0, "Ship clean releases."),
        )
        beats = (
            TimelineBeat("c1", 0.0, 1.4, "Stop flaky UI tests today.", deliberate_note="Tightened cold open"),
            TimelineBeat("c2", 1.4, 4.9, "Run random checks sometimes."),
        )
        drifts = {d.cue_id: d.category for d in detect_script_timeline_drift(cues, beats)}
        self.assertEqual(drifts["c1"], "DELIBERATE_DURATION_TRIM")
        self.assertEqual(drifts["c2"], "UNEXPLAINED_CAPTION_DRIFT")
        self.assertEqual(drifts["c3"], "MISSING_TIMELINE_BEAT")

    def test_shortlink_ssrf_and_flag_injection_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "SSRF_BLOCKED"):
            validate_shortlink_redirect("https://b23.tv/abc123", "https://127.0.0.1/admin")
        with self.assertRaisesRegex(ValueError, "SSRF_BLOCKED"):
            validate_shortlink_redirect("https://b23.tv/abc123", "https://evil.example.com/v")
        with self.assertRaisesRegex(ValueError, "SSRF_BLOCKED"):
            validate_shortlink_redirect("https://b23.tv/abc123", "https://[::ffff:127.0.0.1]/v")
        with self.assertRaisesRegex(ValueError, "BAD_INPUT"):
            validate_shortlink_redirect("file:///etc/passwd", "https://www.youtube.com/watch?v=1")
        with self.assertRaisesRegex(ValueError, "BAD_INPUT"):
            validate_shortlink_redirect("https://evil.example.com/a", "https://www.youtube.com/watch?v=1")
        with self.assertRaisesRegex(ValueError, "BAD_INPUT"):
            validate_shortlink_redirect("https://www.youtube.com/%2e%2e/admin", "https://www.youtube.com/watch?v=1")
        with self.assertRaisesRegex(ValueError, "BAD_INPUT"):
            build_safe_media_probe_plan("--exec=id")

    def test_safe_probe_plan_enforces_no_playlist_30s_budget_and_zero_cookies(self) -> None:
        plan = build_safe_media_probe_plan("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIn("--no-playlist", plan.argv)
        self.assertEqual(plan.argv[-2], "--")
        self.assertEqual(plan.budget_seconds, 30.0)
        self.assertFalse(plan.uses_host_browser_cookies)
        self.assertNotIn("--cookies-from-browser", plan.argv)

    def test_subtitle_priority_prefers_human_over_spoken_and_auto(self) -> None:
        chosen = select_preferred_subtitle_track(
            [
                {"lang": "en", "kind": "auto"},
                {"lang": "en", "kind": "spoken"},
                {"lang": "en", "kind": "human"},
            ]
        )
        self.assertIsNotNone(chosen)
        assert chosen is not None
        self.assertEqual(chosen["kind"], "human")

    def test_outcome_classifier_separates_404_429_and_platform_blocked(self) -> None:
        self.assertEqual(classify_probe_outcome(404), "NOT_FOUND")
        self.assertEqual(classify_probe_outcome(410), "NOT_FOUND")
        self.assertEqual(classify_probe_outcome(429), "RATE_LIMITED")
        self.assertEqual(classify_probe_outcome(200, "Whoa there, pardner!"), "PLATFORM_BLOCKED")
        self.assertEqual(classify_probe_outcome(200, '{"id":"ok"}'), "OK")


if __name__ == "__main__":
    unittest.main()
