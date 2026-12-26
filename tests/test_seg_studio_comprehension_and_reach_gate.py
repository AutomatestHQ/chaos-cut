# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ChaosCut Wave SEG Studio Comprehension, Drift & Media Probe Gate."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))

from seg_studio_comprehension_and_reach_gate import (  # noqa: E402
    ScriptCue,
    TimelineBeat,
    _is_forbidden_ip_or_local_host,
    audit_stage6_naive_viewer_comprehension,
    build_safe_media_probe_plan,
    classify_probe_outcome,
    detect_script_timeline_drift,
    main,
    select_preferred_subtitle_track,
    validate_shortlink_redirect,
)


class SegStudioComprehensionAndReachTests(unittest.TestCase):
    def test_stage6_flags_missing_hook_dangling_callback_and_undefined_acronym(self) -> None:
        cues = (
            ScriptCue("c1", 0.0, 2.5, "As we saw earlier, XZRQ speeds up every run. STOP waiting.", has_hook_marker=False),
            ScriptCue("c2", 2.5, 4.0, "Zero-Overhead Engine (ZOE) works."),
            ScriptCue("c3", 4.0, 5.0, "we ran the (ABCD) now."),
        )
        issues = audit_stage6_naive_viewer_comprehension(cues)
        codes = {item.code for item in issues}
        self.assertIn("LATE_OR_MISSING_HOOK", codes)
        self.assertIn("DANGLING_CONTEXT_CALLBACK", codes)
        self.assertIn("UNDEFINED_ACRONYM_FOR_NAIVE_VIEWER", codes)
        flagged_acronyms = [i.detail for i in issues if i.code == "UNDEFINED_ACRONYM_FOR_NAIVE_VIEWER"]
        self.assertTrue(any("XZRQ" in d for d in flagged_acronyms))
        self.assertTrue(any("ABCD" in d for d in flagged_acronyms))
        self.assertFalse(any("STOP" in d for d in flagged_acronyms))
        self.assertFalse(any("ZOE" in d for d in flagged_acronyms))

    def test_drift_detector_classifies_missing_deliberate_and_unexplained(self) -> None:
        cues = (
            ScriptCue("c1", 0.0, 2.0, "Stop flaky UI tests today.", has_hook_marker=True),
            ScriptCue("c2", 2.0, 5.5, "Run deterministic gates on every commit."),
            ScriptCue("c3", 5.5, 8.0, "Ship clean releases."),
            ScriptCue("c4", 8.0, 10.0, "Shifted cue."),
        )
        beats = (
            TimelineBeat("c1", 0.0, 1.4, "Stop flaky UI tests today.", deliberate_note="Tightened cold open"),
            TimelineBeat("c2", 1.4, 4.9, "Run random checks sometimes."),
            TimelineBeat("c4", 12.0, 14.0, "Shifted cue."),
            TimelineBeat("c4", 12.0, 14.0, "Shifted cue."),
            TimelineBeat("extra", 15.0, 16.0, "Bonus unscripted beat."),
        )
        drift_list = detect_script_timeline_drift(cues, beats)
        drifts = {(d.cue_id, d.category) for d in drift_list}
        self.assertIn(("c1", "DELIBERATE_DURATION_TRIM"), drifts)
        self.assertIn(("c2", "UNEXPLAINED_CAPTION_DRIFT"), drifts)
        self.assertIn(("c3", "MISSING_TIMELINE_BEAT"), drifts)
        self.assertIn(("c4", "UNEXPLAINED_CAPTION_DRIFT"), drifts)
        self.assertIn(("c4", "DUPLICATE_TIMELINE_BEAT"), drifts)
        self.assertIn(("extra", "UNSCRIPTED_TIMELINE_BEAT"), drifts)
        with self.assertRaisesRegex(ValueError, "BAD_INPUT"):
            detect_script_timeline_drift([cues[0], cues[0]], beats)

    def test_shortlink_ssrf_and_flag_injection_are_rejected(self) -> None:
        for src, dst, err in (
            ("https://b23.tv/abc123", "https://127.0.0.1/admin", "SSRF_BLOCKED"),
            ("https://b23.tv/abc123", "https://evil.example.com/v", "SSRF_BLOCKED"),
            ("https://b23.tv/abc123", "https://[::ffff:127.0.0.1]/v", "SSRF_BLOCKED"),
            ("https://www.youtube.com/watch?v=1", "https://www.bilibili.com/video/BV1", "SSRF_BLOCKED"),
            ("https://www.youtube.com/redirect?q=http://169.254.169.254/", "https://www.youtube.com/watch?v=1", "SSRF_BLOCKED"),
            ("https://www.youtube.com:8443/watch?v=1", "https://www.youtube.com/watch?v=1", "SSRF_BLOCKED"),
            ("https://user:pass@www.youtube.com/watch?v=1", "https://www.youtube.com/watch?v=1", "BAD_INPUT"),
            ("https://www.youtube.com\t/watch?v=1", "https://www.youtube.com/watch?v=1", "BAD_INPUT"),
            ("https://www.youtube.com../watch?v=1", "https://www.youtube.com/watch?v=1", "SSRF_BLOCKED"),
            ("file:///etc/passwd", "https://www.youtube.com/watch?v=1", "BAD_INPUT"),
            ("https://evil.example.com/a", "https://www.youtube.com/watch?v=1", "BAD_INPUT"),
            ("https://www.youtube.com/%2e%2e/admin", "https://www.youtube.com/watch?v=1", "BAD_INPUT"),
            ("https://www.youtube.com/%252e%252e/admin", "https://www.youtube.com/watch?v=1", "BAD_INPUT"),
            ("https://www.youtube.com/..%5cadmin", "https://www.youtube.com/watch?v=1", "BAD_INPUT"),
            ("https://www.youtube.com/%25252525252e%25252525252e/admin", "https://www.youtube.com/watch?v=1", "BAD_INPUT"),
            ("https://www.youtube.com//redirect?q=http://127.0.0.1", "https://www.youtube.com/watch?v=1", "SSRF_BLOCKED"),
            ("https://www.youtube.com/./redirect;foo", "https://www.youtube.com/watch?v=1", "SSRF_BLOCKED"),
            ("https://www.youtube.com/watch%00?v=1", "https://www.youtube.com/watch?v=1", "BAD_INPUT"),
            ("https://www.youtube.com/watch\x85?v=1", "https://www.youtube.com/watch?v=1", "BAD_INPUT"),
        ):
            with self.assertRaisesRegex(ValueError, err):
                validate_shortlink_redirect(src, dst)
        with self.assertRaisesRegex(ValueError, "BAD_INPUT"):
            build_safe_media_probe_plan("--exec=id")
        # Standalone host helper rejects alternate IPv4 encodings, zone IDs, and transition nets.
        for bad_host in ("0177.0.0.1", "0x7f000001", "2130706433", "127.1", "fe80::1%eth0", "64:ff9b::127.0.0.1", "2002:7f00:0001::", "foo.localdomain"):
            self.assertTrue(_is_forbidden_ip_or_local_host(bad_host), bad_host)

    def test_safe_probe_plan_enforces_no_playlist_30s_budget_and_zero_cookies(self) -> None:
        plan = build_safe_media_probe_plan("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertIn("--ignore-config", plan.argv)
        self.assertIn("--no-cookies-from-browser", plan.argv)
        self.assertIn("--no-cache-dir", plan.argv)
        self.assertIn("--no-playlist", plan.argv)
        self.assertEqual(plan.argv[-2], "--")
        self.assertEqual(plan.budget_seconds, 30.0)
        self.assertFalse(plan.uses_host_browser_cookies)
        self.assertNotIn("--cookies-from-browser", plan.argv)
        self.assertTrue(plan.requires_hop_by_hop_redirect_validation)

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
        ar = select_preferred_subtitle_track(
            [
                {"lang": "en", "kind": "human"},
                {"lang": "ar-EG", "kind": "auto"},
            ],
            preferred_lang="ar",
        )
        self.assertIsNotNone(ar)
        assert ar is not None
        self.assertEqual(ar["lang"], "ar-EG")

    def test_outcome_classifier_separates_404_429_and_platform_blocked(self) -> None:
        self.assertEqual(classify_probe_outcome(404), "NOT_FOUND")
        self.assertEqual(classify_probe_outcome(410), "NOT_FOUND")
        self.assertEqual(classify_probe_outcome(429), "RATE_LIMITED")
        self.assertEqual(classify_probe_outcome(403), "PLATFORM_BLOCKED")
        self.assertEqual(classify_probe_outcome(200, "Whoa there, pardner!"), "PLATFORM_BLOCKED")
        self.assertEqual(classify_probe_outcome(200, '{"title":"Whoa there, pardner!"}'), "OK")
        self.assertEqual(classify_probe_outcome(200, "<html>verify you are human</html>"), "PLATFORM_BLOCKED")
        self.assertEqual(classify_probe_outcome(200, '{"title":"How to verify you are human"}'), "OK")
        self.assertEqual(classify_probe_outcome(200, '{"id":"ok"}'), "OK")

    def test_cli_entrypoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cues_path = Path(tmp) / "cues.json"
            cues_path.write_text(json.dumps([
                {"cue_id": "c1", "start_sec": 0.0, "end_sec": 2.0, "text": "Stop flaky UI tests.", "has_hook_marker": True}
            ]), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["audit-comprehension", "--cues", str(cues_path)])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(out.getvalue())["ok"])

            beats_ok = Path(tmp) / "beats_ok.json"
            beats_ok.write_text(json.dumps([
                {"cue_id": "c1", "start_sec": 0.0, "end_sec": 1.4, "caption_text": "Stop flaky UI tests.", "deliberate_note": "Trim"}
            ]), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["drift-report", "--cues", str(cues_path), "--beats", str(beats_ok)])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(out.getvalue())["ok"])

            beats_bad = Path(tmp) / "beats_bad.json"
            beats_bad.write_text(json.dumps([]), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["drift-report", "--cues", str(cues_path), "--beats", str(beats_bad)])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["drifts"][0]["category"], "MISSING_TIMELINE_BEAT")

            bad_cues = Path(tmp) / "bad_cues.json"
            bad_cues.write_text(json.dumps([
                {"cue_id": "c1", "start_sec": True, "end_sec": 2.0, "text": "bad"}
            ]), encoding="utf-8")
            err = io.StringIO()
            with redirect_stderr(err):
                rc = main(["audit-comprehension", "--cues", str(bad_cues)])
            self.assertEqual(rc, 2)

            sym_cues = Path(tmp) / "sym_cues.json"
            os.symlink(cues_path, sym_cues)
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["audit-comprehension", "--cues", str(sym_cues)])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["code"], "SYMLINK_PATH_FORBIDDEN")

            # MAJOR dangling callback fails comprehension; glossary term silences NIT.
            major_cues = Path(tmp) / "major_cues.json"
            major_cues.write_text(json.dumps([
                {"cue_id": "c1", "start_sec": 0.0, "end_sec": 2.0, "text": "As we saw earlier, XZRQ works.", "has_hook_marker": True}
            ]), encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["audit-comprehension", "--cues", str(major_cues), "--glossary-term", "XZRQ"])
            self.assertEqual(rc, 1)
            codes = {i["code"] for i in json.loads(out.getvalue())["issues"]}
            self.assertIn("DANGLING_CONTEXT_CALLBACK", codes)
            self.assertNotIn("UNDEFINED_ACRONYM_FOR_NAIVE_VIEWER", codes)

            # Empty cues -> BLOCKER failure; negative/nan tolerance -> EXIT_USAGE; valid tolerance -> PASS.
            empty_cues = Path(tmp) / "empty.json"
            empty_cues.write_text("[]", encoding="utf-8")
            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["audit-comprehension", "--cues", str(empty_cues)])
            self.assertEqual(rc, 1)
            self.assertEqual(json.loads(out.getvalue())["issues"][0]["code"], "EMPTY_SCRIPT")

            out = io.StringIO()
            with redirect_stdout(out):
                rc = main(["drift-report", "--cues", str(cues_path), "--beats", str(beats_ok), "--duration-tolerance-sec", "0.75"])
            self.assertEqual(rc, 0)
            for bad_tol in ("-0.1", "nan"):
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = main(["drift-report", "--cues", str(cues_path), "--beats", str(beats_ok), "--duration-tolerance-sec", bad_tol])
                self.assertEqual(rc, 2, bad_tol)

            # Duplicate JSON keys and non-standard JSON constants rejected.
            for raw_bad in (
                '[{"cue_id": "c1", "start_sec": 0, "end_sec": 2, "text": "x", "has_hook_marker": false, "has_hook_marker": true}]',
                '[{"cue_id": "c1", "start_sec": NaN, "end_sec": 2, "text": "x"}]',
            ):
                dup = Path(tmp) / "dup.json"
                dup.write_text(raw_bad, encoding="utf-8")
                err = io.StringIO()
                with redirect_stderr(err):
                    rc = main(["audit-comprehension", "--cues", str(dup)])
                self.assertEqual(rc, 2, raw_bad)

        out = io.StringIO()
        with redirect_stdout(out):
            rc = main(["probe-plan", "--url", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(out.getvalue())["budget_seconds"], 30.0)

        out = io.StringIO()
        with redirect_stdout(out):
            rc = main(["probe-plan", "--url=--exec=id"])
        self.assertEqual(rc, 1)
        self.assertIn("BAD_INPUT", json.loads(out.getvalue())["error"])

        out = io.StringIO()
        with redirect_stdout(out):
            rc = main(["validate-redirect", "--source-url", "https://b23.tv/abc", "--target-url", "https://127.0.0.1/x"])
        self.assertEqual(rc, 1)
        self.assertIn("SSRF_BLOCKED", json.loads(out.getvalue())["error"])

        out = io.StringIO()
        with redirect_stdout(out):
            rc = main(["validate-redirect", "--source-url", "https://youtu.be/abc", "--target-url", "https://www.youtube.com/watch?v=abc"])
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out.getvalue())["ok"])

        # Subprocess smoke verifies __main__ guard.
        script = Path(__file__).resolve().parents[1] / "shared" / "scripts" / "seg_studio_comprehension_and_reach_gate.py"
        proc = subprocess.run(
            [sys.executable, str(script), "probe-plan", "--url", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(json.loads(proc.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
