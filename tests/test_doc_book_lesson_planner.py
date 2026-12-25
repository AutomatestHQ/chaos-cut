# SPDX-License-Identifier: Apache-2.0
"""Tests for shared/scripts/doc_book_lesson_planner.py."""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import doc_book_lesson_planner as planner


class DocBookLessonPlannerTest(unittest.TestCase):
    def test_spdx_gate(self) -> None:
        for ok in ("MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "CC-BY-4.0", "CC0-1.0"):
            self.assertEqual(planner.validate_source_spdx(ok), ok)
        for bad in ("AGPL-3.0", "GPL-3.0", "CC-BY-NC-4.0", "NOASSERTION", "", 123, None):
            with self.assertRaises(ValueError):
                planner.validate_source_spdx(bad)  # type: ignore[arg-type]

    def test_atomic_code_math_and_hud_breadcrumbs(self) -> None:
        md = "# Guide\n\nIntro.\n\n$$\na^2 + b^2 = c^2\n$$\n\n## Auth\n\n```python\n" + "\n".join(f"x{i}={i}" for i in range(8)) + "\n```\n"
        plan = planner.plan_lesson_beats(md, spdx="Apache-2.0", source_id="shaft", max_beat_tokens=16)
        self.assertEqual(plan["schema"], "chaoscut-doc-beats/1")
        self.assertEqual(plan["attribution"], {"source_id": "shaft", "spdx": "Apache-2.0"})
        self.assertTrue(any(b["has_math"] and "$$" in b["text"] for b in plan["beats"]))
        code = [b for b in plan["beats"] if b["has_code"]]
        self.assertEqual(len(code), 1)
        self.assertEqual(code[0]["hud_title"], "Guide > Auth")
        self.assertEqual(code[0]["text"].count("```"), 2)

    def test_oversized_table_repeats_header(self) -> None:
        md = "# Ref\n\n| K | V |\n| --- | --- |\n" + "\n".join(f"| k{i} | v{i} word extra |" for i in range(6)) + "\n"
        plan = planner.plan_lesson_beats(md, spdx="MIT", source_id="ref", max_beat_tokens=20, wpm=120)
        self.assertGreaterEqual(len(plan["beats"]), 2)
        for b in plan["beats"]:
            self.assertIn("| K | V |\n| --- | --- |", b["text"])
            self.assertGreater(b["est_seconds"], 0)

    def test_table_div_redos_linear_and_param_validation(self) -> None:
        evil = "| --- " * 4000 + "x"
        t0 = time.monotonic()
        self.assertFalse(planner._is_table_div(evil))
        self.assertLess(time.monotonic() - t0, 0.1)

        for bad_kwargs in (
            {"source_id": 123},
            {"source_id": "ok", "max_beat_tokens": True},
            {"source_id": "ok", "wpm": float("nan")},
        ):
            with self.assertRaises(ValueError):
                planner.plan_lesson_beats("hi", spdx="MIT", **bad_kwargs)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
