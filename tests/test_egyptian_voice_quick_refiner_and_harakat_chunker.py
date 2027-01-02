# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Egyptian voice quick-refiner, harakat chunker, and Dual-ASR gate."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/scripts"))
import egyptian_voice_quick_refiner_and_harakat_chunker as mod


class TestEgyptianVoiceQuickRefiner(unittest.TestCase):
    def test_reference_anchor_scorer(self) -> None:
        best = mod.score_reference_anchor(8.0, 0.5, 0.5)
        self.assertTrue(best["accepted"])
        self.assertEqual(best["score"], 1.0)
        self.assertFalse(mod.score_reference_anchor(4.2, 0.5, 0.5)["accepted"])
        self.assertFalse(mod.score_reference_anchor(8.0, 0.1, 0.5)["accepted"])
        self.assertFalse(mod.score_reference_anchor(float("nan"), 0.5, 0.5)["accepted"])
        self.assertFalse(mod.score_reference_anchor(8.0, float("inf"), 0.5)["accepted"])

    def test_harakat_safe_chunking(self) -> None:
        sample = "مَرْحَباً بِكُمْ فِي شَرْحِ الأَتْمَتَةِ بِالطَّرِيقَةِ المَصْرِيَّةِ السَّهْلَةِ"
        chunks = mod.chunk_arabic_harakat_safe(sample, max_chars=18)
        self.assertGreater(len(chunks), 1)
        for ch in chunks:
            self.assertFalse(mod.is_combining_arabic_mark(ch[0]))

    def test_harakat_chunking_makes_forward_progress_on_long_combining_run(self) -> None:
        sample = "ب" + "\u0651\u064e" * 10 + " " + "ت"
        chunks = mod.chunk_arabic_harakat_safe(sample, max_chars=2)
        self.assertGreaterEqual(len(chunks), 1)
        for ch in chunks:
            self.assertFalse(mod.is_combining_arabic_mark(ch[0]))
        with self.assertRaises(ValueError):
            mod.chunk_arabic_harakat_safe(sample, max_chars=1)

    def test_word_boundary_lexicon(self) -> None:
        out = mod.apply_word_boundary_lexicon("AI و Airdrop و AI.", {"AI": "إيه آي"})
        self.assertEqual(out, "إيه آي و Airdrop و إيه آي.")

    def test_persistent_prosody_across_pause(self) -> None:
        spans = mod.parse_persistent_prosody_spans("[slow] أهلا بيك [pause] عامل إيه [normal] يلا نبدأ")
        self.assertEqual(spans[0]["mode"], "slow")
        self.assertEqual(spans[1]["preserved_mode"], "slow")
        self.assertEqual(spans[2]["mode"], "slow")
        self.assertEqual(spans[3]["mode"], "normal")

    def test_currency_and_clock_verbalizer(self) -> None:
        out = mod.verbalize_egyptian_currency_and_clock("السعر 150 EGP الساعة 14:30")
        self.assertIn("150 جنيه مصري", out)
        self.assertIn("الساعة 14 و 30 دقيقة", out)
        self.assertIn("الساعة 9", mod.verbalize_egyptian_currency_and_clock("9:00"))
        # Already-verbalized Egyptian pounds must not duplicate "مصري", and invalid hours (>=24) stay untouched
        self.assertEqual(mod.verbalize_egyptian_currency_and_clock("السعر 150 جنيه مصري"), "السعر 150 جنيه مصري")
        self.assertEqual(mod.verbalize_egyptian_currency_and_clock("25:30"), "25:30")

    def test_dual_asr_anti_tanween_and_manifest(self) -> None:
        ok = mod.evaluate_dual_asr_anti_tanween(
            "اختبار API سهل", "اختبار API سهل", "اختبار api سهل", required_acronyms=["API"]
        )
        self.assertTrue(ok["passed"])
        # Whisper disagreement or missing acronym must fail the Dual-ASR gate
        whisper_drift = mod.evaluate_dual_asr_anti_tanween(
            "اختبار API سهل", "اختبار API سهل", "كلام مختلف تماما", required_acronyms=["API"]
        )
        self.assertFalse(whisper_drift["passed"])
        self.assertEqual(whisper_drift["missing_acronyms"], ["API"])
        self.assertEqual(whisper_drift["whisper_overlap"], 0.0)
        bad = mod.evaluate_dual_asr_anti_tanween("شكرا لك", "شكراً لك", "شكرا لك")
        self.assertFalse(bad["passed"])
        missing = mod.evaluate_dual_asr_anti_tanween("اختبار API سهل", "اختبار سهل", "اختبار سهل", required_acronyms=["API"])
        self.assertFalse(missing["passed"])
        self.assertEqual(missing["missing_acronyms"], ["API"])
        m = mod.build_resumable_piece_manifest(["a", "b"])
        self.assertEqual(len(m), 2)
        m2 = mod.build_resumable_piece_manifest(["a", "b"], completed_ids=[m[0]["id"]])
        self.assertEqual(m2[0]["status"], "done")
        self.assertEqual(m2[1]["status"], "pending")


if __name__ == "__main__":
    unittest.main()
