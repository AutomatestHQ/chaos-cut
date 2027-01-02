# SPDX-License-Identifier: MIT
"""Unit tests for deterministic_spring_and_chart_choreographer (FBM-CUT-E1)."""
from __future__ import annotations

import importlib.util
import pathlib
import sys
import unittest

_MOD_PATH = (
    pathlib.Path(__file__).resolve().parents[1]
    / "shared"
    / "scripts"
    / "deterministic_spring_and_chart_choreographer.py"
)
_SPEC = importlib.util.spec_from_file_location("fbm_cut", _MOD_PATH)
assert _SPEC and _SPEC.loader
mod = importlib.util.module_from_spec(_SPEC)
sys.modules["fbm_cut"] = mod
_SPEC.loader.exec_module(mod)


class TestDeterministicSpringChoreographer(unittest.TestCase):
    def test_spring_all_three_branches(self) -> None:
        under = mod.spring_displacement(6, fps=30.0, mass=1.0, stiffness=100.0, damping=4.0)
        crit = mod.spring_displacement(6, fps=30.0, mass=1.0, stiffness=100.0, damping=20.0)
        over = mod.spring_displacement(6, fps=30.0, mass=1.0, stiffness=100.0, damping=30.0)
        self.assertLess(under, crit)
        self.assertLess(crit, over)

    def test_spring_is_frame_pure(self) -> None:
        a = mod.spring_displacement(12, fps=30.0, mass=1.0, stiffness=120.0, damping=18.0)
        b = mod.spring_displacement(12, fps=30.0, mass=1.0, stiffness=120.0, damping=18.0)
        self.assertEqual(a, b)

    def test_chart_keyframes_monotonic_and_hold_settled(self) -> None:
        data = mod.generate_chart_keyframes(total_frames=30, end_card_hold_frames=6)
        frames = data["frames"]
        self.assertEqual(data["settle_frame"], 24)
        for i in range(1, len(frames)):
            self.assertGreaterEqual(frames[i]["progress"], frames[i - 1]["progress"])
            self.assertLessEqual(frames[i]["stroke_dashoffset"], frames[i - 1]["stroke_dashoffset"])
            self.assertGreaterEqual(frames[i]["bar_height"], frames[i - 1]["bar_height"])
            self.assertGreaterEqual(frames[i]["radial_arc_progress"], frames[i - 1]["radial_arc_progress"])
        for f in frames[24:]:
            self.assertEqual(f["stroke_dashoffset"], 0.0)
            self.assertEqual(f["radial_arc_progress"], 0.85)

    def test_scan_remotion_determinism_rejects_wall_clock_and_obfuscation(self) -> None:
        src = "const x = Date.now() + performance.now() + Math.random(); requestAnimationFrame(loop);"
        hits = mod.scan_remotion_determinism(src)
        self.assertEqual(
            set(hits),
            {"WALL_CLOCK_RAF", "WALL_CLOCK_PERF_NOW", "WALL_CLOCK_DATE_NOW", "NONDETERMINISTIC_MATH_RANDOM"},
        )
        self.assertEqual(mod.scan_remotion_determinism("const t = frame / fps;"), [])
        obf = "request\\u0041nimationFrame(cb); Date\u200b.now();"
        self.assertEqual(set(mod.scan_remotion_determinism(obf)), {"WALL_CLOCK_RAF", "WALL_CLOCK_DATE_NOW"})

    def test_arabic_kinetic_caption_word_unit_only(self) -> None:
        bad = mod.check_arabic_kinetic_caption("سلام", "<span>س</span><span>ل</span>")
        self.assertFalse(bad["ok"])
        self.assertIn("ARABIC_PER_CHAR_SPLIT_FORBIDDEN", bad["violations"])
        bad_entity = mod.check_arabic_kinetic_caption("سلام", "<span>&#x633;</span>")
        self.assertFalse(bad_entity["ok"])
        good = mod.check_arabic_kinetic_caption("سلام عليكم", "<span>سلام</span> <span>عليكم</span>")
        self.assertTrue(good["ok"])

    def test_reduced_motion_static_frame_resolver(self) -> None:
        self.assertEqual(mod.resolve_reduced_motion_frame(3, total_frames=30, reduced_motion=True), 24)
        self.assertEqual(mod.resolve_reduced_motion_frame(3, total_frames=30, reduced_motion=False), 3)

    def test_hardening_rejects_bool_nan_underflow_overflow_and_unbounded(self) -> None:
        with self.assertRaises(ValueError):
            mod.spring_displacement(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            mod.spring_displacement(5, fps=float("nan"))
        with self.assertRaises(ValueError):
            mod.spring_displacement(5, mass=1e-200, stiffness=1e-200)
        with self.assertRaises(ValueError):
            mod.spring_displacement(5, mass=1e200, stiffness=1e200)
        with self.assertRaises(ValueError):
            mod.generate_chart_keyframes(total_frames=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            mod.resolve_reduced_motion_frame(3, total_frames=30, reduced_motion=1)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
