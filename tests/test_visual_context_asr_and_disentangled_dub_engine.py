# SPDX-License-Identifier: MIT
"""Unit tests for visual_context_asr_and_disentangled_dub_engine (QA4-CUT-E1)."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))

from visual_context_asr_and_disentangled_dub_engine import (  # noqa: E402
    ALL_ALLOWED_SAMPLE_RATES,
    DiarizedSpan,
    MASTER_MAX_TRUE_PEAK_DBTP,
    MASTER_TARGET_LUFS,
    OPUS_ALLOWED_SAMPLE_RATES,
    PREMIX_VOCAL_STEM_LUFS,
    _HOUSE_AUDIO_SR_HZ,
    compile_visual_context_hotwords,
    format_bdi_callout_and_two_lines,
    normalize_diarized_timeline,
    plan_disentangled_iso_duration_dub,
    plan_speech_boundary_chunks,
    validate_streaming_asr_config,
)


class TestVisualContextAsrAndDisentangledDubEngine(unittest.TestCase):
    def test_house_defaults_loaded_dynamically(self) -> None:
        self.assertIn(_HOUSE_AUDIO_SR_HZ, OPUS_ALLOWED_SAMPLE_RATES)
        self.assertIn(_HOUSE_AUDIO_SR_HZ, ALL_ALLOWED_SAMPLE_RATES)
        self.assertLess(MASTER_TARGET_LUFS, 0.0)
        self.assertLess(MASTER_MAX_TRUE_PEAK_DBTP, 0.0)

    def test_visual_ocr_super_hotword_cap_and_dedupe(self) -> None:
        ocr = [f"Sym_{i}" for i in range(60)] + ["Sym_0"]
        hw = compile_visual_context_hotwords(ocr, ["Selenium", "Sym_1"])
        self.assertEqual(len(hw["super_hotwords"]), 50)
        self.assertEqual(hw["super_hotwords"][0]["weight"], 50)
        self.assertEqual(len(hw["regular_hotwords"]), 11)

    def test_streaming_asr_mutual_exclusions_and_chunking(self) -> None:
        ok, errs = validate_streaming_asr_config(
            speaker_diarization_enabled=True,
            disfluency_removal_enabled=True,
            smooth_level=2,
            smooth_prompt="Clean filler words",
        )
        self.assertFalse(ok)
        self.assertEqual(len(errs), 2)

        chunks = plan_speech_boundary_chunks([240.0, 495.0, 980.0], 1100.0)
        self.assertEqual(chunks, [(0.0, 495.0), (495.0, 980.0), (980.0, 1100.0)])

    def test_diarization_acronym_refinement_and_bdi_two_lines(self) -> None:
        spans = [
            DiarizedSpan("spk_1", 100, 900, "Testing S H A F T with A G U I"),
            DiarizedSpan("spk_2", 850, 1500, "Signed via E S 2 5 6 and Web Driver Bye-Die"),
        ]
        norm = normalize_diarized_timeline(spans)
        self.assertGreaterEqual(norm[1].begin_ms, norm[0].end_ms)
        self.assertIn("SHAFT", norm[0].text)
        self.assertIn("AG-UI", norm[0].text)
        self.assertIn("ES256", norm[1].text)
        self.assertIn("WebDriver BiDi", norm[1].text)

        latin_fmt = format_bdi_callout_and_two_lines("Selenium 4.54 Grid Parallel Execution Guide")
        self.assertFalse(latin_fmt["has_arabic"])
        self.assertTrue(str(latin_fmt["callout_html"]).startswith('<bdi dir="ltr">'))
        self.assertEqual(len(list(latin_fmt["caption_lines"])), 2)

    def test_bdi_callout_html_escapes_latin_and_arabic(self) -> None:
        latin_xss = format_bdi_callout_and_two_lines("<script>alert(1)</script>")
        self.assertFalse(latin_xss["has_arabic"])
        self.assertEqual(
            latin_xss["callout_html"],
            '<bdi dir="ltr">&lt;script&gt;alert(1)&lt;/script&gt;</bdi>',
        )

        arabic_xss = format_bdi_callout_and_two_lines("مرحبا <img src=x onerror=alert(1)>")
        self.assertTrue(arabic_xss["has_arabic"])
        self.assertEqual(
            arabic_xss["callout_html"],
            "مرحبا &lt;img src=x onerror=alert(1)&gt;",
        )

    def test_disentangled_dub_catches_api_and_opus_traps(self) -> None:
        bad = plan_disentangled_iso_duration_dub(
            is_cloned_voice=False,
            is_locked_voice_p=False,
            speaker_timbre="clone_a",
            speaker_prosody="clone_b",
            speech_mode="similarity",
            target_duration_sec=12.0,
            natural_duration_sec=11.8,
            inter_sentence_gap_sec=0.4,
            output_format="opus",
            sample_rate_hz=44100,
            word_timestamp_enabled=True,
            sse_streaming_enabled=False,
            studio_dereverb_applied=False,
            premix_vocal_lufs=MASTER_TARGET_LUFS,
            master_lufs=MASTER_TARGET_LUFS,
            master_dbtp=MASTER_MAX_TRUE_PEAK_DBTP,
        )
        self.assertFalse(bad["ok"])
        self.assertGreaterEqual(len(list(bad["violations"])), 5)

    def test_valid_voice_p_local_dub_passes_without_atempo(self) -> None:
        good = plan_disentangled_iso_duration_dub(
            is_cloned_voice=True,
            is_locked_voice_p=True,
            speaker_timbre="voice_p",
            speaker_prosody=None,
            speech_mode="similarity",
            target_duration_sec=10.0,
            natural_duration_sec=9.7,
            inter_sentence_gap_sec=0.40,
            output_format="wav",
            sample_rate_hz=_HOUSE_AUDIO_SR_HZ,
            word_timestamp_enabled=True,
            sse_streaming_enabled=True,
            studio_dereverb_applied=True,
            premix_vocal_lufs=PREMIX_VOCAL_STEM_LUFS,
            master_lufs=MASTER_TARGET_LUFS,
            master_dbtp=MASTER_MAX_TRUE_PEAK_DBTP - 0.1,
        )
        self.assertTrue(good["ok"])
        self.assertTrue(good["absorbed_by_gap"])
        self.assertFalse(good["atempo_used"])

    def test_rejects_raw_string_and_bytes_sequences(self) -> None:
        with self.assertRaises(ValueError):
            compile_visual_context_hotwords("Selenium", ["SHAFT"])
        with self.assertRaises(ValueError):
            compile_visual_context_hotwords(["Selenium"], b"SHAFT")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            plan_speech_boundary_chunks("120.0", 200.0)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            normalize_diarized_timeline("span")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            normalize_diarized_timeline(b"span")  # type: ignore[arg-type]

    def test_numeric_and_bool_hardening(self) -> None:
        with self.assertRaises(ValueError):
            validate_streaming_asr_config(
                speaker_diarization_enabled=1,  # type: ignore[arg-type]
                disfluency_removal_enabled=False,
                smooth_level=None,
                smooth_prompt="",
            )
        with self.assertRaises(ValueError):
            validate_streaming_asr_config(
                speaker_diarization_enabled=False,
                disfluency_removal_enabled=False,
                smooth_level=True,  # type: ignore[arg-type]
                smooth_prompt="",
            )
        with self.assertRaises(ValueError):
            plan_speech_boundary_chunks([float("nan")], 100.0)
        with self.assertRaises(ValueError):
            plan_speech_boundary_chunks([10.0], float("inf"))
        with self.assertRaises(ValueError):
            plan_speech_boundary_chunks([10.0], 100.0, max_chunk_sec=0.0)
        with self.assertRaises(ValueError):
            plan_disentangled_iso_duration_dub(
                is_cloned_voice=True,
                is_locked_voice_p=True,
                speaker_timbre="voice_p",
                speaker_prosody=None,
                speech_mode="similarity",
                target_duration_sec=float("nan"),
                natural_duration_sec=9.7,
                inter_sentence_gap_sec=0.40,
                output_format="wav",
                sample_rate_hz=_HOUSE_AUDIO_SR_HZ,
                word_timestamp_enabled=True,
                sse_streaming_enabled=True,
                studio_dereverb_applied=True,
                premix_vocal_lufs=PREMIX_VOCAL_STEM_LUFS,
                master_lufs=MASTER_TARGET_LUFS,
                master_dbtp=MASTER_MAX_TRUE_PEAK_DBTP - 0.1,
            )

        # R1 regressions: quote=True escaping, inverted DiarizedSpan, zero natural_duration_sec, output_format allowlist
        quoted = format_bdi_callout_and_two_lines('test "attr" <tag>')
        self.assertIn("&quot;attr&quot;", str(quoted["callout_html"]))
        with self.assertRaises(ValueError):
            DiarizedSpan("s1", 900, 100, "inverted")
        with self.assertRaises(ValueError):
            plan_disentangled_iso_duration_dub(
                is_cloned_voice=True,
                is_locked_voice_p=True,
                speaker_timbre="voice_p",
                speaker_prosody=None,
                speech_mode="similarity",
                target_duration_sec=5.0,
                natural_duration_sec=0.0,
                inter_sentence_gap_sec=10.0,
                output_format="wav",
                sample_rate_hz=48000,
                word_timestamp_enabled=True,
                sse_streaming_enabled=True,
                studio_dereverb_applied=True,
                premix_vocal_lufs=PREMIX_VOCAL_STEM_LUFS,
                master_lufs=MASTER_TARGET_LUFS,
                master_dbtp=MASTER_MAX_TRUE_PEAK_DBTP - 0.1,
            )
        bad_fmt = plan_disentangled_iso_duration_dub(
            is_cloned_voice=True,
            is_locked_voice_p=True,
            speaker_timbre="   ",
            speaker_prosody=None,
            speech_mode="similarity",
            target_duration_sec=5.0,
            natural_duration_sec=4.9,
            inter_sentence_gap_sec=0.4,
            output_format="exe",
            sample_rate_hz=48000,
            word_timestamp_enabled=True,
            sse_streaming_enabled=True,
            studio_dereverb_applied=True,
            premix_vocal_lufs=PREMIX_VOCAL_STEM_LUFS,
            master_lufs=MASTER_TARGET_LUFS,
            master_dbtp=MASTER_MAX_TRUE_PEAK_DBTP - 0.1,
        )
        self.assertFalse(bad_fmt["ok"])
        self.assertIn("unsupported_output_format:exe", list(bad_fmt["violations"]))
        with self.assertRaises(ValueError):
            plan_disentangled_iso_duration_dub(
                is_cloned_voice=True,
                is_locked_voice_p=True,
                speaker_timbre="voice_p",
                speaker_prosody=None,
                speech_mode="similarity",
                target_duration_sec=10.0,
                natural_duration_sec=9.7,
                inter_sentence_gap_sec=0.40,
                output_format="wav",
                sample_rate_hz=True,  # type: ignore[arg-type]
                word_timestamp_enabled=True,
                sse_streaming_enabled=True,
                studio_dereverb_applied=True,
                premix_vocal_lufs=PREMIX_VOCAL_STEM_LUFS,
                master_lufs=MASTER_TARGET_LUFS,
                master_dbtp=MASTER_MAX_TRUE_PEAK_DBTP - 0.1,
            )

        # R1 regressions: quote=True escaping, inverted DiarizedSpan, zero natural_duration_sec, output_format allowlist
        quoted = format_bdi_callout_and_two_lines('test "attr" <tag>')
        self.assertIn("&quot;attr&quot;", str(quoted["callout_html"]))
        with self.assertRaises(ValueError):
            DiarizedSpan("s1", 900, 100, "inverted")
        with self.assertRaises(ValueError):
            plan_disentangled_iso_duration_dub(
                is_cloned_voice=True,
                is_locked_voice_p=True,
                speaker_timbre="voice_p",
                speaker_prosody=None,
                speech_mode="similarity",
                target_duration_sec=5.0,
                natural_duration_sec=0.0,
                inter_sentence_gap_sec=10.0,
                output_format="wav",
                sample_rate_hz=48000,
                word_timestamp_enabled=True,
                sse_streaming_enabled=True,
                studio_dereverb_applied=True,
                premix_vocal_lufs=PREMIX_VOCAL_STEM_LUFS,
                master_lufs=MASTER_TARGET_LUFS,
                master_dbtp=MASTER_MAX_TRUE_PEAK_DBTP - 0.1,
            )
        bad_fmt = plan_disentangled_iso_duration_dub(
            is_cloned_voice=True,
            is_locked_voice_p=True,
            speaker_timbre="   ",
            speaker_prosody=None,
            speech_mode="similarity",
            target_duration_sec=5.0,
            natural_duration_sec=4.9,
            inter_sentence_gap_sec=0.4,
            output_format="exe",
            sample_rate_hz=48000,
            word_timestamp_enabled=True,
            sse_streaming_enabled=True,
            studio_dereverb_applied=True,
            premix_vocal_lufs=PREMIX_VOCAL_STEM_LUFS,
            master_lufs=MASTER_TARGET_LUFS,
            master_dbtp=MASTER_MAX_TRUE_PEAK_DBTP - 0.1,
        )
        self.assertFalse(bad_fmt["ok"])
        self.assertIn("unsupported_output_format:exe", list(bad_fmt["violations"]))


if __name__ == "__main__":
    unittest.main()
