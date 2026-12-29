# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import base64
import hashlib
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
        for bad_name in (
            "../escape.html", ".", "..", "-flag.html", ".hidden", "foo.html.", "CON.html",
            "foo.html\n", "a/b.html", "a\\b.html", "x\x00.html", "",
        ):
            with self.assertRaises(ValueError):
                cut_lgx.sanitize_output_filename(bad_name)

        viz = cut_lgx.render_caliber_hitl_visualizer(out["transcript"], out["grounded"], output_name="ep01_review.html")
        self.assertNotIn("<script>alert(1)</script>", viz["html"])
        self.assertIn("Content-Security-Policy", viz["html"])
        self.assertIn("base-uri 'none'", viz["html"])
        self.assertNotIn("script-src 'unsafe-inline'", viz["html"])
        self.assertIn("exportCorrectedJsonl", viz["html"])
        self.assertIn(r'lines.join("\n") + "\n"', viz["html"])
        self.assertNotIn("#005596", viz["html"].lower())

        scripts = re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", viz["html"], re.S)
        self.assertEqual(len(scripts), 2)
        expected_hash = base64.b64encode(hashlib.sha256(scripts[1].encode("utf-8")).digest()).decode("ascii")
        self.assertIn(f"script-src 'sha256-{expected_hash}'", viz["html"])

        if shutil.which("node"):
            with tempfile.NamedTemporaryFile("w", suffix=".js", encoding="utf-8", delete=True) as tf:
                tf.write(scripts[1])
                tf.flush()
                proc = subprocess.run(["node", "--check", tf.name], capture_output=True, text=True, timeout=15)
                self.assertEqual(proc.returncode, 0, proc.stderr)
            harness = (
                "const jsonPayload = " + repr(scripts[0]) + ";\n"
                "const window = {};\n"
                "const document = { getElementById: id => id === 'lgx-state' ? { textContent: jsonPayload } : null };\n"
                + scripts[1] + "\n"
                "if (!window.applyHitlPatch('span-1', 'reclassify', { className: 'hook_v2' })) process.exit(1);\n"
                "if (window.applyHitlPatch('span-1', 'reclassify', { className: 42 })) process.exit(2);\n"
                "if (window.applyHitlPatch('span-1', 'attributes', { attributes: 'abc' })) process.exit(3);\n"
                "if (window.applyHitlPatch('span-1', 'unknown', {})) process.exit(4);\n"
                "const protoAttack = JSON.parse('{\"__proto__\":{\"polluted\":\"YES\"},\"safe\":\"ok\"}');\n"
                "if (!window.applyHitlPatch('span-1', 'attributes', { attributes: protoAttack })) process.exit(5);\n"
                "if (({}).polluted !== undefined) process.exit(6);\n"
                "const rows = window.exportCorrectedJsonl().trim().split('\\n').map(l => JSON.parse(l));\n"
                "if (rows[0].class !== 'hook_v2' || rows[0].attributes.safe !== 'ok' || rows[0].attributes.polluted !== undefined) process.exit(7);\n"
                "if (!window.applyHitlPatch('span-2', 'delete')) process.exit(8);\n"
                "if (window.exportCorrectedJsonl().trim().split('\\n').length !== 1) process.exit(9);\n"
            )
            run = subprocess.run(["node", "-e", harness], capture_output=True, text=True, timeout=15)
            self.assertEqual(run.returncode, 0, f"rc={run.returncode} stderr={run.stderr}")

    def test_vocalized_arabic_duplicates_out_of_order_and_dom_sync(self) -> None:
        # Vocalized Arabic & tatweel stay single tokens and fold cleanly.
        self.assertEqual([t[0] for t in cut_lgx._tokenize_transcript("الْكِتَاب تَـجْـرِبَـة")], ["كتاب", "تجربه"])
        # Duplicate identical extraction is quarantined instead of overlapping as match_fuzzy.
        dup = cut_lgx.ground_transcript_beats_to_frames(
            [{"word": "hello", "start_ms": 0, "end_ms": 100}, {"word": "world", "start_ms": 100, "end_ms": 200}],
            [{"class": "a", "text": "hello"}, {"class": "b", "text": "hello"}],
        )
        self.assertEqual(len(dup["grounded"]), 1)
        self.assertEqual(len(dup["quarantined"]), 1)
        # Out-of-order exact matches both resolve as match_exact without overlap.
        ooo = cut_lgx.ground_transcript_beats_to_frames(
            [{"word": "hello", "start_ms": 0, "end_ms": 100}, {"word": "world", "start_ms": 100, "end_ms": 200}],
            [{"class": "w", "text": "world"}, {"class": "h", "text": "hello"}],
        )
        self.assertEqual({s["status"] for s in ooo["grounded"]}, {"match_exact"})
        self.assertEqual(len(ooo["grounded"]), 2)
        # OOB / None char_interval skipped from BOTH DOM and lgx-state.
        viz = cut_lgx.render_caliber_hitl_visualizer(
            "hello world",
            [
                {"id": "ok", "class": "c", "char_interval": [0, 5]},
                {"id": "oob", "class": "c", "char_interval": [0, 999]},
                {"id": "none_iv", "class": "c", "char_interval": None},
            ],
        )
        self.assertEqual(viz["html"].count("<mark "), 1)
        self.assertNotIn('"id":"oob"', viz["html"])
        self.assertNotIn('"id":"none_iv"', viz["html"])

    def test_validation_guards_fuzzy_and_forbidden_hex(self) -> None:
        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames([{"word": "ok", "start_ms": 0, "end_ms": 100}], [], fps=0)
        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames(
                [{"word": "ok", "start_ms": 0, "end_ms": 100}], [{"class": "c", "text": "ok"}], fps=1e308
            )
        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames([{"word": "ok", "start_ms": -0.5, "end_ms": 100}], [])
        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames([{"word": "   ", "start_ms": -99, "end_ms": -100}], [])
        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames([{"word": "ok", "start_ms": 200, "end_ms": 100}], [])
        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames([{"word": "ok", "start_ms": float("nan"), "end_ms": 100}], [])
        with self.assertRaises(ValueError):
            cut_lgx.ground_transcript_beats_to_frames([{"word": "ok", "start_ms": 10**400, "end_ms": 10**400}], [])
        # Overlapping/unsorted word spans produce non-inverted min..max interval.
        ov = cut_lgx.ground_transcript_beats_to_frames(
            [{"word": "alpha", "start_ms": 500, "end_ms": 600}, {"word": "beta", "start_ms": 100, "end_ms": 200}],
            [{"class": "cue", "text": "alpha beta"}],
        )
        self.assertEqual((ov["grounded"][0]["start_ms"], ov["grounded"][0]["end_ms"]), (100, 600))
        # NaN in attributes fails closed (allow_nan=False).
        with self.assertRaises(ValueError):
            cut_lgx.render_caliber_hitl_visualizer(
                "hello", [{"id": "s1", "class": "c", "char_interval": [0, 5], "attributes": {"x": float("nan")}}]
            )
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
