# SPDX-License-Identifier: Apache-2.0
"""Unit tests for AZ Productions HTTP-Range audio ingest and multi-arch bilingual LoRA gates."""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest

_SCRIPT_PATH = (
    Path(__file__).resolve().parents[1]
    / "shared"
    / "scripts"
    / "az_studio_stream_ingest_and_multiarch_lora_gate.py"
)
_SPEC = importlib.util.spec_from_file_location("az_studio_stream_ingest_and_multiarch_lora_gate", _SCRIPT_PATH)
assert _SPEC and _SPEC.loader
az = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = az
_SPEC.loader.exec_module(az)


class AzStudioStreamIngestAndMultiArchLoraGateTests(unittest.TestCase):
    def test_tier_classifier_matches_verified_az_productions_audit(self) -> None:
        owner = "studio-owner@example.org"
        nov5_mkv = az.RawStudioShootMeta(
            folder="2026-11-05 AI: Navigating the dangers of the new norm",
            filename="20261105_082101_1.mkv",
            drive_id="drv_fixture_nov5_boom_mkv",
            owner_email=owner,
            duration_s=1816.74,
            size_gb=0.19,
            peak_dbfs=-7.06,
            raw_snr_p90_p10_db=75.57,
            p10_noise_floor_dbfs=-97.46,
            pause_tail_40_120ms_db=-60.12,
        )
        v_nov5 = az.classify_studio_shoot_tier(nov5_mkv, expected_owner_email=owner)
        self.assertEqual(v_nov5.tier, "TIER_1A_BOOM_DRY")
        self.assertTrue(v_nov5.include_in_tier1_gold)
        self.assertFalse(v_nov5.requires_dfn3_and_studio_dereverb)

        sep15_pt2 = az.RawStudioShootMeta(
            folder="2026-09-15 Quality Strategy in the age of AI",
            filename="20260915_131945.mp4",
            drive_id="drv_fixture_sep15_pt2_mp4",
            owner_email=owner,
            duration_s=917.97,
            size_gb=6.01,
            peak_dbfs=-3.97,
            raw_snr_p90_p10_db=36.18,
            p10_noise_floor_dbfs=-54.01,
            pause_tail_40_120ms_db=-23.44,
        )
        v_sep15 = az.classify_studio_shoot_tier(sep15_pt2, expected_owner_email=owner)
        self.assertEqual(v_sep15.tier, "TIER_1B_STUDIO_CLOSE")
        self.assertTrue(v_sep15.include_in_tier1_gold)
        self.assertTrue(v_sep15.requires_dfn3_and_studio_dereverb)

        jul6_4k = az.RawStudioShootMeta(
            folder="2026-07-06 How to start in the field of Software Quality Engineering in 2026",
            filename="20260706-122609.mp4",
            drive_id="drv_fixture_jul6_4k_mp4",
            owner_email=owner,
            duration_s=1661.04,
            size_gb=6.75,
            peak_dbfs=-6.00,
            raw_snr_p90_p10_db=75.83,
            p10_noise_floor_dbfs=-93.23,
            pause_tail_40_120ms_db=-51.68,
        )
        v_jul6 = az.classify_studio_shoot_tier(jul6_4k, expected_owner_email=owner)
        self.assertEqual(v_jul6.tier, "TIER_2_RESERVE")
        self.assertFalse(v_jul6.include_in_tier1_gold)

        jun23_clipped = az.RawStudioShootMeta(
            folder="2026-06-23 Creating a new project using shaft-engine",
            filename="2026-06-23 09-42-39.mov",
            drive_id="drv_fixture_jun23_clipped",
            owner_email=owner,
            duration_s=753.82,
            size_gb=0.23,
            peak_dbfs=0.00,
            raw_snr_p90_p10_db=76.67,
            p10_noise_floor_dbfs=-87.01,
            pause_tail_40_120ms_db=-54.27,
        )
        self.assertEqual(az.classify_studio_shoot_tier(jun23_clipped, expected_owner_email=owner).tier, "EXCLUDED")

        jun24_echo = az.RawStudioShootMeta(
            folder="2026-06-24 Pre-twin room shoot",
            filename="20260624_090000.mov",
            drive_id="drv_fixture_jun24_echo",
            owner_email=owner,
            duration_s=1772.2,
            size_gb=1.29,
            peak_dbfs=-5.96,
            raw_snr_p90_p10_db=44.25,
            p10_noise_floor_dbfs=-60.74,
            pause_tail_40_120ms_db=-51.00,
            untreated_room_echo_flagged=True,
        )
        self.assertEqual(az.classify_studio_shoot_tier(jun24_echo, expected_owner_email=owner).tier, "EXCLUDED")

        final_folder = az.RawStudioShootMeta(
            folder="2026-11-05 FINAL cuts",
            filename="20261105_082101_1.mkv",
            drive_id="drv_fixture_final_folder",
            owner_email=owner,
            duration_s=1816.74,
            size_gb=0.19,
            peak_dbfs=-7.06,
            raw_snr_p90_p10_db=75.57,
            p10_noise_floor_dbfs=-97.46,
            pause_tail_40_120ms_db=-60.12,
        )
        self.assertEqual(az.classify_studio_shoot_tier(final_folder, expected_owner_email=owner).tier, "EXCLUDED")

        nan_peak = az.RawStudioShootMeta(
            folder="2026-11-05 AI",
            filename="20261105_082101_1.mkv",
            drive_id="drv_fixture_nan",
            owner_email=owner,
            duration_s=1816.74,
            size_gb=0.19,
            peak_dbfs=float("nan"),
            raw_snr_p90_p10_db=75.57,
            p10_noise_floor_dbfs=-97.46,
            pause_tail_40_120ms_db=-60.12,
        )
        self.assertEqual(az.classify_studio_shoot_tier(nan_peak, expected_owner_email=owner).tier, "EXCLUDED")

        empty_owner = az.RawStudioShootMeta(
            folder="2026-11-05 AI",
            filename="20261105_082101_1.mkv",
            drive_id="drv_fixture_empty_owner",
            owner_email="",
            duration_s=1816.74,
            size_gb=0.19,
            peak_dbfs=-7.06,
            raw_snr_p90_p10_db=75.57,
            p10_noise_floor_dbfs=-97.46,
            pause_tail_40_120ms_db=-60.12,
        )
        self.assertEqual(az.classify_studio_shoot_tier(empty_owner, expected_owner_email="").tier, "EXCLUDED")

        editor_export = az.RawStudioShootMeta(
            folder="2026-08-19 What is an Agentic Harness?",
            filename="What is an Agentic Harness_Part1.mp4",
            drive_id="drv_fixture_aug19_edited",
            owner_email="external-editor@example.org",
            duration_s=1200.0,
            size_gb=1.50,
            peak_dbfs=-3.0,
            raw_snr_p90_p10_db=60.0,
            p10_noise_floor_dbfs=-80.0,
            pause_tail_40_120ms_db=-40.0,
        )
        self.assertEqual(az.classify_studio_shoot_tier(editor_export, expected_owner_email=owner).tier, "EXCLUDED")

        upper_export = az.RawStudioShootMeta(
            folder="2026-11-05 AI",
            filename="EditedExport_1.MP4",
            drive_id="drv_fixture_upper_ext",
            owner_email=owner,
            duration_s=1816.74,
            size_gb=0.19,
            peak_dbfs=-7.06,
            raw_snr_p90_p10_db=75.57,
            p10_noise_floor_dbfs=-97.46,
            pause_tail_40_120ms_db=-60.12,
        )
        self.assertEqual(az.classify_studio_shoot_tier(upper_export, expected_owner_email=owner).tier, "EXCLUDED")

    def test_mkv_lightweight_dedup_and_http_range_command(self) -> None:
        mp4 = az.RawStudioShootMeta("2026-11-05 AI", "20261105_082101_1.mp4", "id1", "owner@example.org", 1816.74, 11.9, -7.06, 75.6, -97.5, -60.1)
        mkv = az.RawStudioShootMeta("2026-11-05 AI", "20261105_082101_1.mkv", "id2", "owner@example.org", 1816.74, 0.19, -7.06, 75.5, -97.4, -60.1)
        deduped = az.select_lightweight_audio_twin_containers([mp4, mkv])
        self.assertEqual(len(deduped), 1)
        self.assertEqual(deduped[0].filename, "20261105_082101_1.mkv")

        bad_nan = az.RawStudioShootMeta("2026-11-05 AI", "20261105_082101_1.mkv", "id3", "owner@example.org", 1816.74, float("nan"), -7.06, 75.5, -97.4, -60.1)
        with self.assertRaises(ValueError):
            az.select_lightweight_audio_twin_containers([bad_nan])

        with tempfile.TemporaryDirectory() as td:
            out_wav = str(Path(td) / "nov5.wav")
            cmd = az.build_http_range_audio_extract_command(
                loopback_port=18923,
                folder="2026-11-05 AI",
                filename="20261105_082101_1.mkv",
                output_wav_path=out_wav,
                allowed_output_root=td,
            )
            self.assertEqual(cmd[0], "ffmpeg")
            self.assertIn("-protocol_whitelist", cmd)
            self.assertIn("http,tcp", cmd)
            self.assertIn("-vn", cmd)
            self.assertIn("pcm_s24le", cmd)
            self.assertIn("http://127.0.0.1:18923/2026-11-05%20AI/20261105_082101_1.mkv", cmd)
            self.assertEqual(cmd[-1], out_wav)
            self.assertNotIn("-af", cmd)

            ipv6_cmd = az.build_http_range_audio_extract_command(
                loopback_port=18923,
                folder="shoots/2026-11-05 AI",
                filename="20261105_082101_1.mkv",
                output_wav_path=out_wav,
                loopback_host="::1",
                allowed_output_root=td,
            )
            self.assertIn("http://[::1]:18923/shoots/2026-11-05%20AI/20261105_082101_1.mkv", ipv6_cmd)

    def test_http_range_ssrf_injection_and_symlink_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            out_wav = str(root / "ok.wav")
            for bad_host in ("0.0.0.0", "169.254.169.254", "::ffff:169.254.169.254", "example.org", "127.0.0.1@evil.org", "::1%lo"):
                with self.assertRaises(ValueError, msg=bad_host):
                    az.build_http_range_audio_extract_command(
                        loopback_port=18923,
                        folder="2026-11-05 AI",
                        filename="take.mkv",
                        output_wav_path=out_wav,
                        loopback_host=bad_host,
                        allowed_output_root=root,
                    )
            for bad_port in (True, 80, 70000, "18923"):
                with self.assertRaises(ValueError, msg=repr(bad_port)):
                    az.build_http_range_audio_extract_command(
                        loopback_port=bad_port,  # type: ignore[arg-type]
                        folder="2026-11-05 AI",
                        filename="take.mkv",
                        output_wav_path=out_wav,
                        allowed_output_root=root,
                    )
            for bad_folder, bad_file in (
                ("../escape", "take.mkv"),
                ("/abs", "take.mkv"),
                ("a/./b", "take.mkv"),
                ("a?q=1", "take.mkv"),
                ("ok", "../take.mkv"),
                ("ok", "sub/take.mkv"),
                ("ok", "take.mkv#frag"),
            ):
                with self.assertRaises(ValueError, msg=f"{bad_folder}/{bad_file}"):
                    az.build_http_range_audio_extract_command(
                        loopback_port=18923,
                        folder=bad_folder,
                        filename=bad_file,
                        output_wav_path=out_wav,
                        allowed_output_root=root,
                    )
            for bad_out in (
                "-f",
                " -f",
                "pipe:1",
                "file:///etc/passwd",
                " file:///etc/passwd",
                "async_http:foo.wav",
                "sub_proto:bar.wav",
                "a,b:c.wav",
                "foo\x85bar.wav",
                "foo\u200bbar.wav",
                "missing/.",
                str(root / ".." / "escape.wav"),
            ):
                with self.assertRaises(ValueError, msg=bad_out):
                    az.build_http_range_audio_extract_command(
                        loopback_port=18923,
                        folder="ok",
                        filename="take.mkv",
                        output_wav_path=bad_out,
                        allowed_output_root=root,
                    )

            real_dir = root / "real"
            real_dir.mkdir()
            rel_cmd = az.build_http_range_audio_extract_command(
                loopback_port=18923,
                folder="ok",
                filename="take.mkv",
                output_wav_path="rel_out.wav",
                allowed_output_root=real_dir,
            )
            self.assertEqual(rel_cmd[-1], str(real_dir.resolve(strict=True) / "rel_out.wav"))

            sym_dir = root / "sym_dir"
            sym_dir.symlink_to(real_dir)
            with self.assertRaises(ValueError):
                az.build_http_range_audio_extract_command(
                    loopback_port=18923,
                    folder="ok",
                    filename="take.mkv",
                    output_wav_path=str(sym_dir / "out.wav"),
                    allowed_output_root=root,
                )
            with self.assertRaises(ValueError):
                az.verify_confined_output_path(str(sym_dir / "out.wav"), allowed_root=None)
            regular_parent = real_dir / "not_a_dir"
            regular_parent.write_bytes(b"x")
            with self.assertRaises(ValueError):
                az.verify_confined_output_path(str(regular_parent / "out.wav"), allowed_root=None)
            with self.assertRaises(ValueError):
                az.verify_confined_output_path("missing/.", allowed_root=None)
            with self.assertRaises(ValueError):
                az.open_output_wav_nofollow(str(sym_dir / "out.wav"), allowed_root=root)

            for bad_rel in ("./-f", "./-filter_complex", "./pipe:1", "./file:foo.wav", "./async_http:foo.wav", "./a,b:c.wav"):
                with self.assertRaises(ValueError, msg=bad_rel):
                    az.build_http_range_audio_extract_command(
                        loopback_port=18923,
                        folder="ok",
                        filename="take.mkv",
                        output_wav_path=bad_rel,
                    )
                with self.assertRaises(ValueError, msg=bad_rel):
                    az.verify_confined_output_path(bad_rel, allowed_root=None)

            fifo_path = real_dir / "trap.wav"
            os.mkfifo(fifo_path)
            with self.assertRaises(ValueError):
                az.open_output_wav_nofollow(str(fifo_path), allowed_root=root)

            dir_leaf = real_dir / "subdir"
            dir_leaf.mkdir()
            with self.assertRaises(ValueError):
                az.open_output_wav_nofollow(str(dir_leaf), allowed_root=root)

            sym_file = real_dir / "sym.wav"
            target_file = real_dir / "target.wav"
            target_file.write_bytes(b"")
            sym_file.symlink_to(target_file)
            with self.assertRaises(ValueError):
                az.open_output_wav_nofollow(str(sym_file), allowed_root=root)

            fd = az.open_output_wav_nofollow(str(real_dir / "good.wav"), allowed_root=root)
            try:
                os.write(fd, b"ok")
            finally:
                os.close(fd)
            self.assertEqual((real_dir / "good.wav").read_bytes(), b"ok")

    def test_bilingual_lexicon_clause_hygiene_and_anti_hallucination(self) -> None:
        lex = {
            "WebDriver BiDi": "Web Driver Bye-Die",
            "BiDi": "Bye-Die",
            "UI": "U I",
            "U": "You",
            "API": "A P I",
            "Automatest": "Auto-may-test",
            "SHAFT": "Shaft",
            "BACK": r"B\1K",
        }
        res = az.apply_longest_first_bilingual_lexicon(
            "من Automatest نشغل SHAFT مع SHAFTS و WebDriver BiDi for UI and API testing BACK",
            lex,
        )
        self.assertIn("Auto-may-test", res)
        self.assertIn("Shaft مع SHAFTS", res)
        self.assertIn("Web Driver Bye-Die for U I and A P I testing B\\1K", res)
        self.assertNotIn("You I", res)

        with self.assertRaises(ValueError):
            az.apply_longest_first_bilingual_lexicon("test", {"": "x"})
        with self.assertRaises(ValueError):
            az.apply_longest_first_bilingual_lexicon("test", {"   ": "x"})

        ok, reason = az.validate_bilingual_clause_hygiene(
            duration_s=7.4,
            transcript="علشان نشتغل كلنا من غير flaky tests على GitHub pull requests",
            required_latin_terms=("flaky tests", "GitHub"),
        )
        self.assertTrue(ok, reason)
        bad_tanween, r_t = az.validate_bilingual_clause_hygiene(duration_s=6.0, transcript="أهلاً ومرحباً بكم")
        self.assertFalse(bad_tanween)
        self.assertEqual(r_t, "msa_tanween_detected")
        bad_nan, r_nan = az.validate_bilingual_clause_hygiene(duration_s=float("nan"), transcript="test")
        self.assertFalse(bad_nan)
        self.assertEqual(r_nan, "duration_non_finite")
        bad_bound, r_b = az.validate_bilingual_clause_hygiene(
            duration_s=6.0,
            transcript="email check",
            required_latin_terms=("AI",),
        )
        self.assertFalse(bad_bound)
        self.assertEqual(r_b, "missing_native_latin_term:AI")

        self.assertTrue(
            az.has_unscripted_word_insertion(
                asr_transcript="الدليل لازم يطلع واضح في وكمان الاسم Allure test report",
                script_text="الدليل لازم يطلع واضح في Allure test report",
                duration_s=25.44,
            )
        )
        self.assertFalse(
            az.has_unscripted_word_insertion(
                asr_transcript="الدليل لازم يطلع واضح في Allure test report",
                script_text="الدليل لازم يطلع واضح في Allure test report",
                duration_s=24.08,
            )
        )
        self.assertTrue(
            az.has_unscripted_word_insertion(
                asr_transcript="وكمان وكمان test",
                script_text="وكمان test",
                duration_s=5.0,
            )
        )
        with self.assertRaises(ValueError):
            az.has_unscripted_word_insertion(asr_transcript="a", script_text="a", duration_s=float("nan"))
        with self.assertRaises(ValueError):
            az.has_unscripted_word_insertion(asr_transcript="a", script_text="a", duration_s=1.0, max_expected_duration_s=0.0)

    def test_causal_shift_gate0_qwen3_graft_and_spdx_firewall(self) -> None:
        shifted_len, ceil = az.verify_causal_shifted_t3_gate0(
            logits_seq_len=320,
            labels_seq_len=320,
            max_token_id=2351,
            initial_val_loss=4.82,
        )
        self.assertEqual(shifted_len, 319)
        self.assertGreater(ceil, 7.7)

        for kwargs in (
            dict(logits_seq_len=100, labels_seq_len=100, max_token_id=2400, initial_val_loss=4.5),
            dict(logits_seq_len=100, labels_seq_len=100, max_token_id=721, initial_val_loss=9.1),
            dict(logits_seq_len=100, labels_seq_len=100, max_token_id=721, initial_val_loss=-0.1),
            dict(logits_seq_len=100, labels_seq_len=100, max_token_id=721, initial_val_loss=float("nan")),
            dict(logits_seq_len=True, labels_seq_len=True, max_token_id=0, initial_val_loss=0.1),
            dict(logits_seq_len=10, labels_seq_len=10, max_token_id=0, initial_val_loss=0.1, vocab_size=1),
            dict(logits_seq_len=10, labels_seq_len=10, max_token_id=0, initial_val_loss=0.1, vocab_size=10**400),
        ):
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                az.verify_causal_shifted_t3_gate0(**kwargs)

        grafted, mtype = az.filter_qwen3_speaker_encoder_graft_keys(
            ["talker.layers.0.weight", "speaker_encoder.blocks.0.weight", "speaker_encoder.proj.bias"],
            "custom_voice",
        )
        self.assertEqual(grafted, ["speaker_encoder.blocks.0.weight", "speaker_encoder.proj.bias"])
        self.assertEqual(mtype, "base")
        with self.assertRaises(ValueError):
            az.filter_qwen3_speaker_encoder_graft_keys(["speaker_encoder.a", "speaker_encoder.a"], "base")
        with self.assertRaises(ValueError):
            az.filter_qwen3_speaker_encoder_graft_keys(["speaker_encoder."], "base")
        with self.assertRaises(ValueError):
            az.filter_qwen3_speaker_encoder_graft_keys(["speaker_encoder.\u200bweight"], "base")
        with self.assertRaises(ValueError):
            az.filter_qwen3_speaker_encoder_graft_keys(["speaker_encoder.a"], "unknown_mode")

        for blocked in (
            "debpalash/VoiceStudio",
            "debpalash/VoiceStudio\u200b",
            "debpalash/VoiceStudio/",
            "k2-fsa/OmniVoice",
            "bosonai/higgs-audio-v2-tokenizer",
            "bosonai/higgs-audio-v2-tokenizer/",
        ):
            with self.assertRaises(az.voice_weights_firewall.WeightsFirewallError, msg=blocked):
                az.validate_az_lora_model_spdx(
                    blocked,
                    code_spdx="MIT",
                    weights_spdx="MIT",
                    tokenizer_spdx="MIT",
                    commercial_outputs_ok=True,
                    pinned_revision="a" * 40,
                )
        res = az.validate_az_lora_model_spdx(
            "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
            pinned_revision="b" * 40,
        )
        self.assertTrue(res["ok"])


if __name__ == "__main__":
    unittest.main()
