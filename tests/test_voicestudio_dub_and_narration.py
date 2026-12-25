#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Deterministic unittest suite for voicestudio_dub_and_narration ([VST-CUT-E1])."""
from __future__ import annotations

import hashlib
import importlib.util
from pathlib import Path
import struct
import sys
import time
import unittest

MOD_PATH = Path(__file__).resolve().parents[1] / "shared" / "scripts" / "voicestudio_dub_and_narration.py"
_SPEC = importlib.util.spec_from_file_location("voicestudio_dub_and_narration", MOD_PATH)
assert _SPEC and _SPEC.loader
vdn = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = vdn
_SPEC.loader.exec_module(vdn)


def _synthetic_wav(duration_s: float = 4.0, sample_rate: int = 24000, *, extra_info: bytes = b"") -> bytes:
    n_samples = int(duration_s * sample_rate)
    data = b"\x00\x00" * n_samples
    byte_rate = sample_rate * 2
    fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, sample_rate, byte_rate, 2, 16)
    data_chunk = struct.pack("<4sI", b"data", len(data)) + data
    body = b"WAVE" + fmt + extra_info + data_chunk
    return struct.pack("<4sI", b"RIFF", len(body)) + body


class VoiceStudioDubAndNarrationTests(unittest.TestCase):
    def test_commercial_license_allowlist_consent_and_strict_wav_gate(self) -> None:
        wav = _synthetic_wav(5.0)
        sha = hashlib.sha256(wav).hexdigest()
        blocked_licenses = (
            "CC-BY-NC-4.0",
            "GPLv3",
            "AGPLv3",
            "LGPLv2.1",
            "NON_COMMERCIAL",
            "All Rights Reserved",
            "SSPL-1.0",
            "MIT OR GPLv3",
            "N\u200bC",
            "\u0410GPL-3.0",
            "  ",
        )
        for lic in blocked_licenses:
            res = vdn.verify_voice_asset_commercial_gate(
                asset_id="bad",
                spdx_license=lic,
                commercial_use_flag=True,
                commercial_delivery=True,
            )
            self.assertFalse(res["ok"], msg=f"Should block license {lic!r}")

        # Non-bool commercial_delivery fails closed
        self.assertFalse(
            vdn.verify_voice_asset_commercial_gate(
                asset_id="bad-flag",
                spdx_license="Apache-2.0",
                commercial_use_flag=True,
                commercial_delivery=0,  # type: ignore[arg-type]
            )["ok"]
        )

        # Forged bits_per_sample=0 WAV fails closed
        forged_fmt = struct.pack("<4sIHHIIHH", b"fmt ", 16, 1, 1, 24000, 1, 1, 0)
        forged_data = struct.pack("<4sI", b"data", 5) + b"\x00" * 5
        forged_body = b"WAVE" + forged_fmt + forged_data
        forged_wav = struct.pack("<4sI", b"RIFF", len(forged_body)) + forged_body
        self.assertFalse(
            vdn.verify_voice_asset_commercial_gate(
                asset_id="forged",
                spdx_license="Apache-2.0",
                commercial_use_flag=True,
                wav_bytes=forged_wav,
            )["ok"]
        )

        no_consent = vdn.verify_voice_asset_commercial_gate(
            asset_id="clone-no-consent",
            spdx_license="Apache-2.0",
            commercial_use_flag=True,
            is_cloned_voice=True,
            speaker_consent_verified=False,
        )
        self.assertIn("VOICE_CLONE_CONSENT_REQUIRED", no_consent["errors"])

        ok = vdn.verify_voice_asset_commercial_gate(
            asset_id="studio-consented-v1",
            spdx_license="Apache-2.0",
            commercial_use_flag=True,
            commercial_delivery=True,
            is_cloned_voice=True,
            speaker_consent_verified=True,
            wav_bytes=wav,
            expected_sha256=sha,
        )
        self.assertTrue(ok["ok"])
        self.assertEqual(ok["vocal_stem_target_lufs"], -16.0)
        self.assertEqual(ok["master_target_lufs"], vdn.MASTER_TARGET_LUFS)

        # Structural RIFF walker skips 'data' bytes inside metadata chunk
        meta_payload = b"data\x01\x00\x00\x00xy"
        list_chunk = struct.pack("<4sI", b"LIST", len(meta_payload)) + meta_payload
        meta_wav = _synthetic_wav(5.0, extra_info=list_chunk)
        meta_ok = vdn.verify_voice_asset_commercial_gate(
            asset_id="studio-meta-wav",
            spdx_license="CC-BY-4.0",
            commercial_use_flag=True,
            wav_bytes=meta_wav,
            expected_sha256=hashlib.sha256(meta_wav).hexdigest(),
        )
        self.assertTrue(meta_ok["ok"], meta_ok)
        self.assertEqual(meta_ok["duration_s"], 5.0)

    def test_measured_voice_rate_dub_autofit_and_gap_absorption(self) -> None:
        segs = [
            {"start_s": 0.0, "end_s": 2.0, "speaker_id": "host_a", "translated_text": "A" * 30},
            {"start_s": 2.4, "end_s": 3.4, "speaker_id": 0, "translated_text": "B" * 30},
        ]
        plans = vdn.plan_dub_segment_autofit(segs, {"host_a": 14.0, "0": 15.0})
        self.assertEqual(plans[0].action, "FIT_WITHIN_PROSODY_BOUNDS")
        self.assertGreater(plans[0].absorbed_gap_s, 0.0)
        self.assertEqual(plans[1].speaker_id, "0")
        self.assertEqual(plans[1].action, "REWRITE_TRANSLATION_TOO_LONG")

        with self.assertRaises(ValueError):
            vdn.plan_dub_segment_autofit(segs, {"host_a": float("nan")})
        with self.assertRaises(ValueError):
            vdn.plan_dub_segment_autofit([{"start_s": 1.0, "end_s": 1.0, "translated_text": "hi"}], {})

    def test_transactional_lexicon_currencies_and_linear_digit_runs(self) -> None:
        lex = vdn.PronunciationLexicon()
        self.assertEqual(
            lex.import_entries([
                {"term": "SHAFT", "replacement": "shaft engine", "language": "en"},
                {"term": "BACKREF", "replacement": r"\1 literal", "language": "en"},
                {"term": "DISABLEME", "replacement": "old", "language": "en"},
                {"term": "DISABLEME", "replacement": "new", "language": "en", "enabled": False},
            ]),
            4,
        )
        with self.assertRaises(ValueError):
            lex.import_entries(
                [
                    {"term": "Valid", "replacement": "valid"},
                    {"term": "", "replacement": "broken"},
                ],
                replace=True,
            )
        self.assertEqual(len(lex.export_entries()), 4)

        rendered = lex.preview_text("SHAFT BACKREF DISABLEME saved $1.5 million and £3.50 via [[SHAFT]].", language="en")
        self.assertIn("shaft engine", rendered)
        self.assertIn(r"\1 literal", rendered)
        self.assertIn("DISABLEME", rendered)
        self.assertIn("1.5 million dollars", rendered)
        self.assertIn("3 pounds, 50 pence", rendered)
        self.assertTrue(rendered.endswith("via SHAFT."))

        self.assertEqual(vdn.verbalize_currencies_and_number_runs("$1,000.50"), "1,000 dollars, 50 cents")
        self.assertEqual(vdn.verbalize_currencies_and_number_runs("$1,000,000"), "1,000,000 dollars")
        self.assertEqual(vdn.verbalize_currencies_and_number_runs("$100 million dollars"), "100 million dollars")
        self.assertEqual(vdn.verbalize_currencies_and_number_runs("$100 dollars"), "100 dollars")
        self.assertEqual(vdn.verbalize_currencies_and_number_runs("£3.50 pounds"), "3 pounds, 50 pence")
        self.assertEqual(vdn.verbalize_currencies_and_number_runs("€1.234,56"), "1.234 euros, 56 cents")
        self.assertEqual(vdn.verbalize_currencies_and_number_runs("BR$100"), "BR$100")
        huge = "$" + ("9" * 5000) + ".01"
        self.assertEqual(vdn.verbalize_currencies_and_number_runs(huge), huge)

        # #4971 regression: 500 three-digit groups must complete in < 50 ms
        long_digits = " ".join(["123"] * 500)
        t0 = time.perf_counter()
        _ = lex.preview_text(long_digits)
        self.assertLess(time.perf_counter() - t0, 0.05)

    def test_longform_heading_guards_seed_retry_and_honest_watermark(self) -> None:
        script = (
            "## Chapter 1: Setup ##\n"
            "This sentence wraps onto the next line and\n"
            "part two of the sentence must still be spoken aloud.\n\n"
            "PART 2 of the guide explains nothing about headings.\n\n"
            "SECTION DID not start a chapter.\n\n"
            "CHAPTER : Empty roman rejected.\n\n"
            "CHAPTER 2: Verification\n"
            "book the runner and verify green gates.\n"
        )
        chaps = vdn.plan_longform_chapters(script, voice_id="v1")
        self.assertEqual(len(chaps), 2)
        self.assertEqual(chaps[0]["title"], "Chapter 1: Setup")
        self.assertIn("PART 2 of the guide", chaps[0]["text"])
        self.assertIn("SECTION DID not start a chapter", chaps[0]["text"])
        self.assertIn("CHAPTER : Empty roman rejected", chaps[0]["text"])
        self.assertIn("book the runner", chaps[1]["text"])

        k1 = vdn.plan_longform_chapters("Hello", voice_id="a|b", lexicon_sha256="c")[0]["content_cache_key"]
        k2 = vdn.plan_longform_chapters("Hello", voice_id="a", lexicon_sha256="b|c")[0]["content_cache_key"]
        self.assertNotEqual(k1, k2)

        self.assertTrue(
            vdn.should_retry_missing_sentence(
                returned_audio_frames=0, attempt=1, seed_alters_speaker_identity=False
            )
        )
        self.assertFalse(
            vdn.should_retry_missing_sentence(
                returned_audio_frames=0, attempt=1, seed_alters_speaker_identity=True
            )
        )

        self.assertFalse(
            vdn.evaluate_watermark_provenance(
                route_kind="transcoder",
                watermark_detector_ready=False,
                watermark_embedder_ready=True,
            )["apply_synthetic_watermark"]
        )
        self.assertFalse(
            vdn.evaluate_watermark_provenance(
                route_kind="synthesis_producer",
                watermark_detector_ready=True,
                watermark_embedder_ready=False,
            )["ok"]
        )
        det_ready = vdn.evaluate_watermark_provenance(
            route_kind="watermark_detect",
            watermark_detector_ready=True,
            watermark_embedder_ready=False,
        )
        self.assertTrue(det_ready["ok"])
        self.assertIsNone(det_ready["detected"])
        self.assertTrue(det_ready["detector_ready"])


if __name__ == "__main__":
    unittest.main()
