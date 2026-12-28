# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import importlib.util as u
import pathlib as p
import re
import shutil
import subprocess
import tempfile
import unittest

_s = u.spec_from_file_location(
    "cut_lgx",
    p.Path(__file__).resolve().parents[1] / "shared/scripts/grounded_transcript_span_and_hitl_viz.py",
)
assert _s and _s.loader
cut_lgx = u.module_from_spec(_s)
_s.loader.exec_module(cut_lgx)


class TestChaosCutGroundedViz(unittest.TestCase):
    def test_arabic_english_whisper_frame_grounding_and_csp_hitl_html(self) -> None:
        words = [
            {"word": "هنشغل", "start_ms": 0, "end_ms": 400},
            {"word": "والاختبارات", "start_ms": 400, "end_ms": 900},
            {"word": "على", "start_ms": 900, "end_ms": 1100},
            {"word": "ChaosEngine", "start_ms": 1100, "end_ms": 1700},
            {"word": "<script>alert(1)</script>", "start_ms": 1700, "end_ms": 2000},
        ]
        out = cut_lgx.ground_transcript_beats_to_frames(
            words,
            [
                {"class": "broll_hook", "text": "الاختبارات على ChaosEngine", "attributes": {"camera": "zoom"}},
                {"class": "xss_probe", "text": "<script>alert(1)</script>"},
                {"class": "ghost", "text": "unmentioned_broll_clip"},
            ],
            fps=30,
        )
        self.assertEqual(len(out["grounded"]), 2)
        self.assertEqual(out["grounded"][0]["start_frame"], 12)
        self.assertEqual(out["grounded"][0]["end_frame"], 51)
        self.assertEqual(len(out["quarantined"]), 1)

        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames(words, [], fetch_urls=True)
        for bad_name in ("../escape.html", ".", "..", "-flag.html", "a/b.html", "a\\b.html", "x\x00.html", ""):
            with self.assertRaises(ValueError):
                cut_lgx.sanitize_output_filename(bad_name)

        viz = cut_lgx.render_caliber_hitl_visualizer(out["transcript"], out["grounded"], output_name="ep01_review.html")
        self.assertNotIn("<script>alert(1)</script>", viz["html"])
        self.assertIn("Content-Security-Policy", viz["html"])
        self.assertIn("base-uri 'none'", viz["html"])
        self.assertIn("exportCorrectedJsonl", viz["html"])
        self.assertIn(r'lines.join("\n") + "\n"', viz["html"])
        self.assertNotIn("#005596", viz["html"].lower())

        scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", viz["html"], re.S)
        self.assertEqual(len(scripts), 2)
        if shutil.which("node"):
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as tf:
                tf.write(scripts[1])
                tf.flush()
                proc = subprocess.run(["node", "--check", tf.name], capture_output=True, text=True, timeout=15)
                self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_validation_guards_fuzzy_and_forbidden_hex(self) -> None:
        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames([{"word": "ok", "start_ms": 0, "end_ms": 100}], [], fps=0)
        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames([{"word": "ok", "start_ms": 200, "end_ms": 100}], [])
        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames([{"word": "ok", "start_ms": float("nan"), "end_ms": 100}], [])
        # Forbidden hex fails closed even under python -O (ValueError, not assert).
        with self.assertRaises(ValueError):
            cut_lgx.render_caliber_hitl_visualizer("color #005596", [], output_name="bad.html")
        # Read-only mode omits toolbar and sets editable=false in JSON payload.
        ro = cut_lgx.render_caliber_hitl_visualizer("hello\u2028world", [], output_name="ro.html", editable=False)
        self.assertNotIn("hitl-toolbar", ro["html"])
        self.assertIn(r"\u2028", ro["html"])
        self.assertIn('"editable":false', ro["html"])
        # Fuzzy LCS matches 3 of 4 tokens (>= 0.75 threshold, >= 1/3 density).
        words = [
            {"word": "alpha", "start_ms": 0, "end_ms": 100},
            {"word": "beta", "start_ms": 100, "end_ms": 200},
            {"word": "gamma", "start_ms": 200, "end_ms": 300},
            {"word": "delta", "start_ms": 300, "end_ms": 400},
        ]
        res = cut_lgx.ground_transcript_beats_to_frames(
            words, [{"class": "cue", "text": "alpha beta noise delta"}], fps=30
        )
        self.assertEqual(res["grounded"][0]["status"], "match_fuzzy")


if __name__ == "__main__":
    unittest.main()
