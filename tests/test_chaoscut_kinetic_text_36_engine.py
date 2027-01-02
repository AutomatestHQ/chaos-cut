# SPDX-License-Identifier: MIT
"""Unit tests for chaoscut_kinetic_text_36_engine (KTX-CUT-E1)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import chaoscut_kinetic_text_36_engine as eng  # noqa: E402


class TestChaosCutKineticText36Engine(unittest.TestCase):
    def test_determinism_audio_and_safe_boxes(self) -> None:
        self.assertTrue(eng.assert_remotion_deterministic_and_audio_clean())
        with self.assertRaises(ValueError):
            eng.assert_remotion_deterministic_and_audio_clean(runtime_libs=("gsap",))
        with self.assertRaises(ValueError):
            eng.assert_remotion_deterministic_and_audio_clean(runtime_libs=("g\u200bsap",))
        with self.assertRaises(ValueError):
            eng.assert_remotion_deterministic_and_audio_clean(bgm_source="tkandz_not_done_yet")
        with self.assertRaises(ValueError):
            eng.assert_remotion_deterministic_and_audio_clean(true_peak_dbtp=-1.0)
        self.assertEqual(eng.clamp_safe_box(990.0, 1200.0, "9:16", lower_row=True), (772.0, 1200.0))
        self.assertEqual(eng.clamp_safe_box(990.0, 1200.0, "9:16", lower_row=False), (948.0, 1200.0))
        with self.assertRaises(ValueError):
            eng.clamp_safe_box(500.0, 500.0, "4:3")

    def test_tx36_tx05_tx12_tx22_arabic_fallback_tx23_and_tx29(self) -> None:
        st = eng.plan_tx36_scroll_fill("DESIGN", frame=45, fps=30, total_frames=90)
        self.assertEqual((st.glyph_shift_px, st.progress), (0.0, 0.5))
        self.assertEqual(eng.plan_tx05_word_wheel(30).label, "TEST")
        self.assertEqual(eng.plan_tx12_circle_stroke(24), 0.0)
        self.assertEqual(eng.plan_tx22_compare_split("تصميم", 30)[1], "dual_fill_clip")
        self.assertEqual(eng.plan_tx22_compare_split("DESIGN", 30)[1], "solid_vs_stroke_clip")
        rack = eng.plan_tx23_clause_rack_focus(["one", "two"], 1)
        self.assertEqual((rack[0]["blur_px"], rack[1]["blur_px"]), (2.0, 0.0))
        self.assertEqual(len(eng.plan_tx29_voice_bars([0.5] * 290)), 29)

    def test_hardening_rejects_bool_nan_and_bad_pcm(self) -> None:
        with self.assertRaises(ValueError):
            eng.snap_to_bar(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            eng.plan_tx29_voice_bars([float("nan")])
        with self.assertRaises(ValueError):
            eng.clamp_safe_box(float("inf"), 500.0)


if __name__ == "__main__":
    unittest.main()
