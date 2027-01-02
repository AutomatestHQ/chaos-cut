# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ADR-CFC-CUT-002 live voice guardrail and BPE caption governor."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import struct
import sys
import unittest

_MOD_PATH = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "chaos_cut"
    / "audio"
    / "live_voice_guardrail_and_bpe_caption_governor.py"
)
_SPEC = importlib.util.spec_from_file_location("live_voice_guardrail_and_bpe_caption_governor", _MOD_PATH)
assert _SPEC and _SPEC.loader
_MOD = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MOD
_SPEC.loader.exec_module(_MOD)

MAX_CAPTION_QUEUE_SIZE = _MOD.MAX_CAPTION_QUEUE_SIZE
MAX_UNVERIFIED_BUFFER_MS = _MOD.MAX_UNVERIFIED_BUFFER_MS
budget_bilingual_caption_line = _MOD.budget_bilingual_caption_line
evaluate_live_voice_guardrail_release = _MOD.evaluate_live_voice_guardrail_release


def _make_pcm(duration_ms: int, sample_rate_hz: int, tail_amp: int = 32) -> bytes:
    total_samples = (duration_ms * sample_rate_hz) // 1000
    samples = [tail_amp] * total_samples
    return struct.pack(f"<{total_samples}h", *samples)


class TestLiveVoiceGuardrailAndBpeCaptionGovernor(unittest.TestCase):
    def test_release_allowed_when_all_guards_pass(self) -> None:
        pcm = _make_pcm(200, 16000, tail_amp=40)
        res = evaluate_live_voice_guardrail_release(
            pcm16le_bytes=pcm,
            start_ms=100,
            end_ms=300,
            sample_rate_hz=16000,
            generation_epoch=5,
            active_epoch=5,
            caption_queue_depth=12,
            usage_snapshots_seconds=[10.0, 10.2],
            loudness_metrics={
                "pre_limiter_dbtp": -7.2,
                "integrated_lufs": -14.0,
                "true_peak_dbtp": -1.8,
            },
        )
        self.assertTrue(res["release_allowed"])
        self.assertEqual(res["snapshot_usage_seconds"], 10.2)
        self.assertTrue(res["loudness_ok"])

    def test_rejects_stale_epoch_and_non_silent_tail(self) -> None:
        pcm = _make_pcm(200, 16000, tail_amp=900)
        res = evaluate_live_voice_guardrail_release(
            pcm16le_bytes=pcm,
            start_ms=0,
            end_ms=200,
            sample_rate_hz=16000,
            generation_epoch=2,
            active_epoch=3,
            caption_queue_depth=0,
            usage_snapshots_seconds=[1.0, 1.2],
            loudness_metrics={
                "pre_limiter_dbtp": -7.0,
                "integrated_lufs": -14.1,
                "true_peak_dbtp": -1.6,
            },
        )
        self.assertFalse(res["release_allowed"])
        self.assertIn("stale_generation_epoch:2!=3", res["violations"])
        self.assertTrue(any(v.startswith("silence_gate_failed:") for v in res["violations"]))

    def test_rejects_pcm_mismatch_buffer_cap_and_queue_overflow(self) -> None:
        pcm = _make_pcm(100, 16000, tail_amp=10)
        res = evaluate_live_voice_guardrail_release(
            pcm16le_bytes=pcm,
            start_ms=0,
            end_ms=MAX_UNVERIFIED_BUFFER_MS + 500,
            sample_rate_hz=16000,
            generation_epoch=1,
            active_epoch=1,
            caption_queue_depth=MAX_CAPTION_QUEUE_SIZE + 1,
            usage_snapshots_seconds=[5.0, 4.0],
            loudness_metrics={
                "pre_limiter_dbtp": -5.0,
                "integrated_lufs": -12.0,
                "true_peak_dbtp": -0.5,
            },
        )
        self.assertFalse(res["release_allowed"])
        self.assertTrue(any(v.startswith("pcm_byte_mismatch:") for v in res["violations"]))
        self.assertTrue(any(v.startswith("unverified_buffer_cap_exceeded:") for v in res["violations"]))
        self.assertTrue(any(v.startswith("caption_queue_overflow:") for v in res["violations"]))
        self.assertIn("non_monotonic_usage_snapshot", res["violations"])
        self.assertFalse(res["loudness_ok"])

    def test_rejects_non_finite_metrics_negative_queue_and_odd_pcm(self) -> None:
        res = evaluate_live_voice_guardrail_release(
            pcm16le_bytes=b"\x00\x00\x00",
            start_ms=0,
            end_ms=100,
            sample_rate_hz=16000,
            generation_epoch=1,
            active_epoch=1,
            caption_queue_depth=-1,
            usage_snapshots_seconds=[1.0, float("nan")],
            loudness_metrics={
                "pre_limiter_dbtp": float("inf"),
                "integrated_lufs": -14.0,
                "true_peak_dbtp": -1.8,
            },
        )
        self.assertFalse(res["release_allowed"])
        self.assertTrue(any(v.startswith("pcm_odd_byte_length:") for v in res["violations"]))
        self.assertTrue(any(v.startswith("negative_caption_queue_depth:") for v in res["violations"]))
        self.assertIn("non_finite_usage_snapshot", res["violations"])
        self.assertIn("non_finite_loudness_metrics", res["violations"])
        self.assertFalse(res["loudness_ok"])

    def test_bilingual_caption_wraps_ltr_runs_with_bdi_and_fsi_pdi(self) -> None:
        res = budget_bilingual_caption_line("جرب SHAFT مع Selenium الآن", "9:16")
        self.assertTrue(res["has_bidi"])
        self.assertTrue(res["within_budget"])
        self.assertEqual(res["safe_box"], [72, 339, 1008, 1581])
        self.assertIn('\u2068<bdi dir="ltr">SHAFT</bdi>\u2069', res["formatted_caption"])
        self.assertGreater(res["bpe_fertility_multiplier"], 1.5)

    def test_bilingual_caption_raises_on_special_control_tokens(self) -> None:
        with self.assertRaises(ValueError):
            budget_bilingual_caption_line("hello <|call|> world", "16:9")

    def test_bilingual_caption_raises_on_unsupported_aspect_ratio(self) -> None:
        with self.assertRaises(ValueError):
            budget_bilingual_caption_line("hello", "4:3")

    def test_rejects_non_monotonic_usage_dip_before_last_pair(self) -> None:
        pcm = _make_pcm(200, 16000, tail_amp=40)
        res = evaluate_live_voice_guardrail_release(
            pcm16le_bytes=pcm,
            start_ms=0,
            end_ms=200,
            sample_rate_hz=16000,
            generation_epoch=1,
            active_epoch=1,
            caption_queue_depth=0,
            usage_snapshots_seconds=[5.0, 1.0, 2.0],
            loudness_metrics={
                "pre_limiter_dbtp": -7.2,
                "integrated_lufs": -14.0,
                "true_peak_dbtp": -1.8,
            },
        )
        self.assertFalse(res["release_allowed"])
        self.assertIn("non_monotonic_usage_snapshot", res["violations"])

    def test_bilingual_caption_escapes_html_injection(self) -> None:
        res = budget_bilingual_caption_line("جرب <script>x</script> الآن", "9:16")
        self.assertTrue(res["has_bidi"])
        self.assertNotIn("<script>", res["formatted_caption"])
        self.assertNotIn("</script>", res["formatted_caption"])
        self.assertIn("&lt;", res["formatted_caption"])
        self.assertIn("&gt;", res["formatted_caption"])

    def test_bilingual_caption_flags_over_budget_line(self) -> None:
        res = budget_bilingual_caption_line("x" * 200, "9:16", max_lines=2, px_per_char=18.0)
        self.assertFalse(res["within_budget"])
        self.assertEqual(res["safe_width_px"], 936)


if __name__ == "__main__":
    unittest.main()
