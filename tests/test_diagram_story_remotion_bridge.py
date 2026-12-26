#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for diagram_story_remotion_bridge.py (ARC-CUT-E1)."""
from __future__ import annotations

import io
from pathlib import Path
import sys
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "scripts"))

from diagram_story_remotion_bridge import (  # noqa: E402
    compile_story_to_remotion_timeline,
    export_diagram_to_excalidraw,
    export_story_to_pptx_bytes,
    wrap_bilingual_diagram_label,
)


class DiagramStoryRemotionBridgeTests(unittest.TestCase):
    def test_exact_frame_count_without_mediarecorder_inflation_and_skips_rejected_branches(self) -> None:
        story = {
            "rejected_branches": ["rollback_dead"],
            "beats": [
                {"id": "b1", "op": "enter", "anchor": "ingest", "duration_sec": 3.0, "caption": "Ingest"},
                {"id": "b_skip", "op": "trace", "anchor": "rollback_dead", "duration_sec": 4.0, "caption": "Dead"},
                {
                    "id": "b2",
                    "op": "detail",
                    "anchor": "router",
                    "duration_sec": 3.0,
                    "lines": ["def route():", "    return True"],
                    "revision": "0123456789abcdef0123456789abcdef01234567",
                    "caption": "Pinned SHA",
                },
            ],
        }
        tl = compile_story_to_remotion_timeline(story, fps=60)
        self.assertEqual(tl["total_frames"], 360)
        self.assertEqual(tl["exact_duration_sec"], 6.0)
        self.assertEqual([t["beat_id"] for t in tl["tracks"]], ["b1", "b2"])

        with self.assertRaises(ValueError):
            compile_story_to_remotion_timeline(
                {"beats": [{"id": "d1", "op": "detail", "anchor": "a", "duration_sec": 1.0, "lines": ["x"] * 21, "revision": "head"}]}
            )
        with self.assertRaises(ValueError):
            compile_story_to_remotion_timeline(
                {"beats": [{"id": "n1", "op": "enter", "anchor": "a", "duration_sec": float("nan")}]}
            )
        with self.assertRaises(ValueError):
            compile_story_to_remotion_timeline(
                {"beats": [{"id": "d2", "op": "detail", "anchor": "a", "duration_sec": 1.0, "lines": ["ok"], "revision": "0" * 40 + "\n"}]}
            )
        with self.assertRaises(ValueError):
            compile_story_to_remotion_timeline(
                {"beats": [{"id": "d3", "op": "detail", "anchor": "a", "duration_sec": 1.0, "lines": "a\nb", "revision": "head"}]}
            )
        with self.assertRaises(ValueError):
            compile_story_to_remotion_timeline(
                {"beats": [{"id": "b1", "op": "enter", "anchor": "a", "duration_sec": 1.0}]},
                width=float("nan"),  # type: ignore[arg-type]
            )

    def test_bilingual_arabic_english_wrapping_never_splits_arabic_words_mid_token(self) -> None:
        label = "معمارية نظام Remotion لمعالجة الصوت والصورة بدون أخطاء"
        res = wrap_bilingual_diagram_label(label, max_units_per_line=22.0)
        self.assertTrue(res["is_rtl"])
        self.assertEqual(res["html_dir"], "rtl")
        self.assertEqual(res["svg_scene_direction"], "ltr")
        self.assertEqual(" ".join(res["lines"]), label)
        self.assertTrue(any('<bdi dir="ltr">Remotion</bdi>' in ln for ln in res["bdi_lines"]))
        self.assertGreater(res["grapheme_cluster_count"], 0)

        punct = wrap_bilingual_diagram_label("اختبار (Remotion) مع نص", max_units_per_line=30.0)
        self.assertTrue(any('(<bdi dir="ltr">Remotion</bdi>)' in ln for ln in punct["bdi_lines"]))

        xss = wrap_bilingual_diagram_label("نص <tag> آمن", max_units_per_line=30.0)
        self.assertTrue(all("<tag>" not in ln for ln in xss["bdi_lines"]))

        multi = wrap_bilingual_diagram_label("اختبار Hello World الآن", max_units_per_line=30.0)
        self.assertIn('<bdi dir="ltr">Hello World</bdi>', multi["bdi_lines"][0])

        for expr in ("O(1)", "C++", "sleep()", "50%"):
            expr_res = wrap_bilingual_diagram_label(f"قياس {expr} هنا", max_units_per_line=30.0)
            self.assertIn(f'<bdi dir="ltr">{expr}</bdi>', expr_res["bdi_lines"][0])

        clitic = wrap_bilingual_diagram_label("والAPI جاهز", max_units_per_line=30.0)
        self.assertIn('وال<bdi dir="ltr">API</bdi>', clitic["bdi_lines"][0])
        self.assertEqual(wrap_bilingual_diagram_label("اختبار (A) and (B) الآن", max_units_per_line=30.0)["bdi_lines"][0], 'اختبار <bdi dir="ltr">(A) and (B)</bdi> الآن')
        self.assertEqual(wrap_bilingual_diagram_label('اختبار "Hello" "World" الآن', max_units_per_line=30.0)["bdi_lines"][0], 'اختبار <bdi dir="ltr">"Hello" "World"</bdi> الآن')
        self.assertEqual(wrap_bilingual_diagram_label("اختبار [a] [b] الآن", max_units_per_line=30.0)["bdi_lines"][0], 'اختبار <bdi dir="ltr">[a] [b]</bdi> الآن')
        self.assertEqual(wrap_bilingual_diagram_label("استخدم والAPI.", max_units_per_line=30.0)["bdi_lines"][0], 'استخدم وال<bdi dir="ltr">API</bdi>.')
        self.assertEqual(wrap_bilingual_diagram_label("استخدم والAPI, الآن", max_units_per_line=30.0)["bdi_lines"][0], 'استخدم وال<bdi dir="ltr">API</bdi>, الآن')
        self.assertEqual(wrap_bilingual_diagram_label("استخدم والsleep() الآن", max_units_per_line=30.0)["bdi_lines"][0], 'استخدم وال<bdi dir="ltr">sleep()</bdi> الآن')
        self.assertEqual(wrap_bilingual_diagram_label("اختبار (والAPI) الآن", max_units_per_line=30.0)["bdi_lines"][0], 'اختبار (وال<bdi dir="ltr">API</bdi>) الآن')

    def test_pptx_zip32_ooxml_escaping_and_excalidraw_roughness_contracts(self) -> None:
        story = {"beats": [{"id": "s1", "op": "focus", "anchor": "core&1", "duration_sec": 2.0, "caption": "Core <ok> \x00\ufffe\ud800"}]}
        pptx_raw = export_story_to_pptx_bytes(story)
        with zipfile.ZipFile(io.BytesIO(pptx_raw), "r") as zf:
            names = set(zf.namelist())
            self.assertIn("[Content_Types].xml", names)
            self.assertIn("ppt/presentation.xml", names)
            self.assertIn("ppt/slides/slide1.xml", names)
            slide_xml = zf.read("ppt/slides/slide1.xml").decode("utf-8")
            self.assertIn("core&amp;1", slide_xml)
            self.assertIn("Core &lt;ok&gt;", slide_xml)
            self.assertNotIn("\x00", slide_xml)
            self.assertNotIn("\ufffe", slide_xml)
            import xml.etree.ElementTree as ET
            ET.fromstring(slide_xml)

        spec = {"nodes": [{"id": "n1", "x": 16, "y": 24, "label": "DB", "erd_change": "added"}], "edges": []}
        crisp = export_diagram_to_excalidraw(spec, preset="editorial")
        sketch = export_diagram_to_excalidraw(spec, preset="sketch")
        self.assertEqual(crisp["elements"][0]["roughness"], 0)
        self.assertEqual(sketch["elements"][0]["roughness"], 1)
        self.assertEqual(crisp["elements"][0]["customData"]["erdChange"], "added")
        with self.assertRaises(ValueError):
            export_diagram_to_excalidraw({"nodes": [{"id": "n1", "x": 0, "y": 0}], "edges": [{"id": "e1", "from": "n1", "to": "missing"}]})
        with self.assertRaises(ValueError):
            export_diagram_to_excalidraw({"nodes": [], "edges": [{"id": "e1", "points": [[float("nan"), 0], [1, 1]]}]})


if __name__ == "__main__":
    unittest.main()
