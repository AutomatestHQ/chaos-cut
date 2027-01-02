# SPDX-License-Identifier: MIT
"""Unit tests for ux_pattern_split_explainer_compiler (UXE-CUT-E1)."""
from __future__ import annotations

import importlib.util
import pathlib
import unittest

_MOD = pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts" / "ux_pattern_split_explainer_compiler.py"
_SPEC = importlib.util.spec_from_file_location("ux_pattern_split_explainer_compiler", _MOD)
assert _SPEC and _SPEC.loader
comp = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(comp)


class TestUxPatternSplitExplainerCompiler(unittest.TestCase):
    def test_valid_9_16_split_scene_and_bdi_wrapping(self) -> None:
        res = comp.compile_ux_split_explainer_scene(
            {
                "aspect": "9:16",
                "before_border_count": 12,
                "after_border_count": 1,
                "enter_ms": 300,
                "exit_ms": 200,
                "card_right_x": 760,
            }
        )
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["center"], (540, 960))
        self.assertEqual(res["enter_frames"], 9)
        self.assertEqual(res["exit_frames"], 6)
        self.assertEqual(res["border_counter_tabular"], "12 -> 01")
        self.assertIn('<bdi dir="ltr">3:1</bdi>', res["caption_formatted"])

    def test_rejects_bounce_stopwatch_and_right_rail_collision(self) -> None:
        bad = comp.compile_ux_split_explainer_scene(
            {
                "aspect": "9:16",
                "enter_ms": 300,
                "exit_ms": 290,
                "bezier_p1y": 1.32,
                "has_red_stopwatch_overlay": True,
                "card_right_x": 910,
                "true_peak_dbtp": -0.3,
            }
        )
        self.assertFalse(bad["ok"])
        self.assertEqual(len(bad["violations"]), 5)

    def test_bdi_wrap_escapes_xss_forged_bdi_cf_terms_and_bad_types(self) -> None:
        wrapped = comp.wrap_ltr_technical_terms("عرض Settings و dir", ("Settings", "dir", "ltr"))
        self.assertIn('<bdi dir="ltr">Settings</bdi>', wrapped)
        self.assertIn('<bdi dir="ltr">dir</bdi>', wrapped)
        self.assertNotIn("<bdi <bdi", wrapped)
        xss = comp.wrap_ltr_technical_terms('<bdi dir="ltr"><script>alert(1)</script></bdi> Settings', ("Settings",))
        self.assertNotIn("<script>", xss)
        self.assertIn("&lt;script&gt;", xss)
        cf_only = comp.wrap_ltr_technical_terms("سلام", ("\u200b",))
        self.assertEqual(cf_only, "سلام")
        with self.assertRaises(ValueError):
            comp.wrap_ltr_technical_terms("سلام", "Settings")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            comp.wrap_ltr_technical_terms("سلام", [123])  # type: ignore[list-item]
        with self.assertRaises(ValueError):
            comp.compile_ux_split_explainer_scene({"fps": True})
        with self.assertRaises(ValueError):
            comp.compile_ux_split_explainer_scene({"bezier_p1y": float("nan")})
        with self.assertRaises(ValueError):
            comp.compile_ux_split_explainer_scene({"aspect": "4:3"})


if __name__ == "__main__":
    unittest.main()
