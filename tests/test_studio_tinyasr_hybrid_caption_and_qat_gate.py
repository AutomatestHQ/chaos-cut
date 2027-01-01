#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for studio_tinyasr_hybrid_caption_and_qat_gate."""

from __future__ import annotations

import pathlib
import sys
import unittest

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent.parent / "shared" / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))

import studio_tinyasr_hybrid_caption_and_qat_gate as mod  # noqa: E402


class TestStudioTinyAsrHybridCaptionAndQatGate(unittest.TestCase):
    def test_verify_pinned_artifacts_and_tinylid(self) -> None:
        for fname, sha in mod.PINNED_TINYASR_ARTIFACTS.items():
            res = mod.verify_tinyasr_artifact_allowlist(fname, sha)
            self.assertTrue(res["allowed"], fname)
            self.assertEqual(res["reason_code"], "ARTIFACT_VERIFIED")
            self.assertEqual(res["sha256"], sha)

        bad_sha = mod.verify_tinyasr_artifact_allowlist("ar.tzf.gz", "0" * 64)
        self.assertFalse(bad_sha["allowed"])
        self.assertEqual(bad_sha["reason_code"], "SHA256_MISMATCH_BLOCKED")

    def test_block_raw_pickle_extensions(self) -> None:
        for bad_name in ("model.bin", "model.bin.", "model.pkl ", "weights.pkl", "data.pickle", "net.pt", "net.pth"):
            res = mod.verify_tinyasr_artifact_allowlist(bad_name, "0" * 64)
            self.assertFalse(res["allowed"], bad_name)
            self.assertEqual(res["reason_code"], "RAW_PICKLE_EXTENSION_BLOCKED", bad_name)

    def test_dequantized_requires_partial_init(self) -> None:
        ar_sha = mod.PINNED_TINYASR_ARTIFACTS["ar.tzf.gz"]
        blocked = mod.verify_tinyasr_artifact_allowlist(
            "ar.tzf.gz", ar_sha, weight_origin="dequantized", partial_init_enabled=False
        )
        self.assertFalse(blocked["allowed"])
        self.assertEqual(blocked["reason_code"], "DEQUANTIZED_PARTIAL_INIT_REQUIRED")

        allowed = mod.verify_tinyasr_artifact_allowlist(
            "ar.tzf.gz", ar_sha, weight_origin="dequantized", partial_init_enabled=True
        )
        self.assertTrue(allowed["allowed"])

    def test_verify_allowlist_adversarial_inputs(self) -> None:
        ar_sha = mod.PINNED_TINYASR_ARTIFACTS["ar.tzf.gz"]
        for bad_name in (
            "",
            "   ",
            "../ar.tzf.gz",
            "models/../ar.tzf.gz",
            "models\\..\\ar.tzf.gz",
            "ar.tzf.gz\x00.txt",
            "ar.tzf.gz\n",
            "\ufeffar.tzf.gz",
            "\u200bar.tzf.gz",
            "ar\u202e.tzf.gz",
            "ar\u2066.tzf.gz",
            "ar.tzf.gz\x85",
            "ar.tzf.gz/",
            "unknown.tzf.gz",
            "https://example.com/ar.tzf.gz",
            "file:///tmp/ar.tzf.gz",
            "file,:/ar.tzf.gz",
            r"\\host\share\ar.tzf.gz",
            "//host/share/ar.tzf.gz",
            "C:ar.tzf.gz",
            r"C:\a:b\ar.tzf.gz",
        ):
            res = mod.verify_tinyasr_artifact_allowlist(bad_name, ar_sha)
            self.assertFalse(res["allowed"], bad_name)
            self.assertEqual(res["reason_code"], "UNPINNED_ARTIFACT_BLOCKED", bad_name)
            if mod._has_control_or_format_char(bad_name):
                self.assertEqual(res["filename"], "", repr(bad_name))

        self.assertEqual(
            mod.verify_tinyasr_artifact_allowlist(None, ar_sha)["reason_code"],  # type: ignore[arg-type]
            "UNPINNED_ARTIFACT_BLOCKED",
        )
        for bad_sha in (
            None,
            f"{ar_sha}\n",
            f" {ar_sha}",
            f"{ar_sha} ",
            f"\u00a0{ar_sha}",
            f"\u200b{ar_sha}",
            f"\u202e{ar_sha}",
            ar_sha[:-1],
        ):
            res = mod.verify_tinyasr_artifact_allowlist("ar.tzf.gz", bad_sha)  # type: ignore[arg-type]
            self.assertFalse(res["allowed"], repr(bad_sha))
            self.assertEqual(res["reason_code"], "SHA256_MISMATCH_BLOCKED", repr(bad_sha))
        self.assertEqual(
            mod.verify_tinyasr_artifact_allowlist("ar.tzf.gz", ar_sha, weight_origin="quantized")["reason_code"],
            "INVALID_WEIGHT_ORIGIN",
        )
        self.assertEqual(
            mod.verify_tinyasr_artifact_allowlist("ar.tzf.gz", ar_sha, weight_origin=None)["reason_code"],  # type: ignore[arg-type]
            "INVALID_WEIGHT_ORIGIN",
        )
        for bad_flag in (1, 0, "true", None):
            res = mod.verify_tinyasr_artifact_allowlist(
                "ar.tzf.gz", ar_sha, weight_origin="dequantized", partial_init_enabled=bad_flag  # type: ignore[arg-type]
            )
            self.assertFalse(res["allowed"], bad_flag)
            self.assertEqual(res["reason_code"], "INVALID_PARTIAL_INIT_FLAG", bad_flag)

        nested_ok = mod.verify_tinyasr_artifact_allowlist("models/ar.tzf.gz", ar_sha)
        self.assertTrue(nested_ok["allowed"])
        self.assertEqual(nested_ok["filename"], "ar.tzf.gz")

    def test_build_pyav_free_ffmpeg_argv(self) -> None:
        argv = mod.build_pyav_free_16khz_padded_ffmpeg_argv(
            "/tmp/clean_stem.wav", dereverb_stem_verified=True
        )
        self.assertEqual(
            argv,
            [
                "ffmpeg",
                "-nostdin",
                "-hide_banner",
                "-loglevel",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                "/tmp/clean_stem.wav",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-af",
                "apad=pad_dur=0.85",
                "-f",
                "f32le",
                "-",
            ],
        )

        win_argv = mod.build_pyav_free_16khz_padded_ffmpeg_argv(
            r"C:\audio\clean_stem.wav", dereverb_stem_verified=True
        )
        self.assertEqual(win_argv[8], r"C:\audio\clean_stem.wav")

        rel_argv = mod.build_pyav_free_16khz_padded_ffmpeg_argv(
            "relative/dir/stem.wav", dereverb_stem_verified=True
        )
        self.assertEqual(rel_argv[8], "relative/dir/stem.wav")

        with self.assertRaisesRegex(ValueError, "REMOTE_MEDIA_URL_BLOCKED"):
            mod.build_pyav_free_16khz_padded_ffmpeg_argv(
                "https://example.com/audio.mp4", dereverb_stem_verified=True
            )
        with self.assertRaisesRegex(ValueError, "UPSTREAM_DEREVERB_REQUIRED"):
            mod.build_pyav_free_16khz_padded_ffmpeg_argv(
                "/tmp/noisy.wav", dereverb_stem_verified=False
            )

    def test_build_ffmpeg_argv_rejects_injection_and_non_bool_dereverb(self) -> None:
        for bad_path in (
            "",
            "   ",
            "-i",
            "-f",
            "-",
            "\ufeff-i",
            "\u200b-i",
            "/tmp/a\u202e.wav",
            "/tmp/a\u200f.wav",
            "/tmp/a\u00ad.wav",
            "/tmp/a.wav\x00.mp4",
            "/tmp/a.wav\n-f",
            "/tmp/a.wav\r",
            "/tmp/a.wav\x85",
            "/tmp/../etc/passwd",
            "dir/../stem.wav",
            "dir\\..\\stem.wav",
            r"\\host\share\stem.wav",
            "//host/share/stem.wav",
            "C:relative.wav",
            r"C:\a:b",
            "http:example.com/a.wav",
            "https://example.com/a.wav",
            "pipe:0",
            "tcp://127.0.0.1:9000",
            "udp://127.0.0.1:9000",
            "udplite://127.0.0.1:9000",
            "rtmp://example.com/live",
            "rtmpt://example.com/live",
            "rtsp://example.com/stream",
            "ftp://example.com/a.wav",
            "concat:/tmp/a.wav|/tmp/b.wav",
            "subfile:/tmp/a.wav",
            "subfile,,start,0,end,10,,:/dev/null",
            "file,:/dev/null",
            "crypto:/tmp/a.wav",
            "data:audio/wav;base64,AA==",
            "fd:3",
            "file:/tmp/a.wav",
            "file:///tmp/a.wav",
            "bluray:/dev/sr0",
            "srtp://127.0.0.1:9000",
            "httpproxy://127.0.0.1:8080",
            "zmq:tcp://127.0.0.1:5555",
            "amqp://127.0.0.1:5672",
            "rist://127.0.0.1:9000",
            "gophers://example.com/1",
            "ffrtmphttp://example.com/live",
        ):
            with self.assertRaisesRegex(ValueError, "REMOTE_MEDIA_URL_BLOCKED", msg=repr(bad_path)):
                mod.build_pyav_free_16khz_padded_ffmpeg_argv(bad_path, dereverb_stem_verified=True)

        with self.assertRaisesRegex(ValueError, "REMOTE_MEDIA_URL_BLOCKED"):
            mod.build_pyav_free_16khz_padded_ffmpeg_argv(None, dereverb_stem_verified=True)  # type: ignore[arg-type]

        for bad_verified in (1, "true", None, []):
            with self.assertRaisesRegex(ValueError, "UPSTREAM_DEREVERB_REQUIRED", msg=repr(bad_verified)):
                mod.build_pyav_free_16khz_padded_ffmpeg_argv(
                    "/tmp/clean_stem.wav", dereverb_stem_verified=bad_verified  # type: ignore[arg-type]
                )

    def test_reconcile_code_switched_caption_spans(self) -> None:
        tinyasr_tokens = [
            {"text": "\u0647\u0646\u062c\u0631\u0628", "start": 0.0, "end": 0.5},
            {"text": "\u0633\u064a\u0644\u064a\u0646\u064a\u0648\u0645", "start": 0.5, "end": 1.1},
            {"text": "\u0648\u064a\u0628", "start": 1.1, "end": 1.5},
            {"text": "\u0627\u0644\u0646\u0647\u0627\u0631\u062f\u0647", "start": 1.6, "end": 2.1},
        ]
        whisper_spans = [
            {"text": "selenium webdriver", "start": 0.5, "end": 1.5},
        ]
        glossary = {"selenium webdriver": "Selenium WebDriver"}
        merged = mod.reconcile_code_switched_caption_spans(
            tinyasr_tokens, whisper_spans, glossary
        )
        self.assertEqual(len(merged), 3)
        self.assertEqual(merged[1]["text"], "Selenium WebDriver")
        self.assertEqual(merged[1]["source"], "whisper_en_span")
        self.assertEqual(merged[0]["source"], "tinyasr_stage0")

    def test_reconcile_multi_span_unmatched_and_zero_length_token(self) -> None:
        multi = mod.reconcile_code_switched_caption_spans(
            [{"text": "combined", "start": 0.0, "end": 3.0}],
            [
                {"text": "alpha", "start": 0.0, "end": 1.0},
                {"text": "beta", "start": 1.5, "end": 2.5},
            ],
            {"alpha": "Alpha", "beta": "Beta"},
        )
        self.assertEqual(
            multi,
            [
                {"text": "Alpha", "start": 0.0, "end": 1.0, "source": "whisper_en_span"},
                {"text": "Beta", "start": 1.5, "end": 2.5, "source": "whisper_en_span"},
            ],
        )

        unmatched = mod.reconcile_code_switched_caption_spans(
            [{"text": "hi", "start": 0.0, "end": 0.5}],
            [{"text": "api", "start": 1.0, "end": 1.5}],
            {"api": "API"},
        )
        self.assertEqual(
            unmatched,
            [
                {"text": "hi", "start": 0.0, "end": 0.5, "source": "tinyasr_stage0"},
                {"text": "API", "start": 1.0, "end": 1.5, "source": "whisper_en_span"},
            ],
        )

        zero_tok = mod.reconcile_code_switched_caption_spans(
            [{"text": "marker", "start": 1.0, "end": 1.0}],
            [{"text": "api", "start": 0.5, "end": 1.5}],
            {"api": "API"},
        )
        self.assertEqual(len(zero_tok), 2)
        self.assertEqual(zero_tok[0]["source"], "whisper_en_span")
        self.assertEqual(zero_tok[1]["source"], "tinyasr_stage0")

    def test_reconcile_rejects_invalid_timestamps(self) -> None:
        good_tok = [{"text": "ok", "start": 0.0, "end": 1.0}]
        for bad_start, bad_end in (
            (True, 1.0),
            (0.0, False),
            (float("nan"), 1.0),
            (0.0, float("inf")),
            (float("-inf"), 1.0),
            (-0.1, 1.0),
            (10**400, 10**400),
            (2.0, 1.0),
            ("0.0", 1.0),
        ):
            with self.assertRaises(ValueError, msg=repr((bad_start, bad_end))):
                mod.reconcile_code_switched_caption_spans(
                    [{"text": "bad", "start": bad_start, "end": bad_end}], [], {}
                )
            with self.assertRaises(ValueError, msg=repr((bad_start, bad_end))):
                mod.reconcile_code_switched_caption_spans(
                    good_tok, [{"text": "bad", "start": bad_start, "end": bad_end}], {}
                )
        with self.assertRaises(ValueError):
            mod.reconcile_code_switched_caption_spans(
                good_tok, [{"text": "zero", "start": 0.5, "end": 0.5}], {}
            )
        for args in (
            ("not-list", [], {}),
            ([], "not-list", {}),
            ([], [], "not-dict"),
            ([{}], [], {}),
            ([{"start": 0.0, "end": 1.0}], [], {}),
            ([{"text": 123, "start": 0.0, "end": 1.0}], [], {}),
            ([], [{"text": None, "start": 0.0, "end": 1.0}], {}),
            ([], [], {1: "a"}),
            ([], [], {"a": 1}),
            ([], [], {"api": "API", "API": "Api"}),
        ):
            with self.assertRaises(ValueError, msg=repr(args)):
                mod.reconcile_code_switched_caption_spans(*args)  # type: ignore[arg-type]

    def test_validate_shorts_caption_stage_and_qat_recipe(self) -> None:
        ok = mod.validate_shorts_caption_stage_and_qat_recipe(
            100.0, 720.0, "#C4162A", 4, 1500
        )
        self.assertTrue(ok["valid"])
        self.assertEqual(ok["reason_code"], "STAGE_AND_QAT_VALID")
        self.assertEqual(ok["stage_center"], (540.0, 960.0))

        legacy_blue = f"#{0x00:02X}{0x55:02X}{0x96:02X}"
        bad_color = mod.validate_shorts_caption_stage_and_qat_recipe(
            100.0, 720.0, legacy_blue, 4, 1500
        )
        self.assertFalse(bad_color["valid"])
        self.assertEqual(bad_color["reason_code"], "LEGACY_BLUE_BLOCKED")

        bad_x = mod.validate_shorts_caption_stage_and_qat_recipe(
            100.0, 820.0, "#00335C", 4, 1500
        )
        self.assertFalse(bad_x["valid"])
        self.assertEqual(bad_x["reason_code"], "CAPTION_SAFE_ZONE_VIOLATION")

        bad_qat = mod.validate_shorts_caption_stage_and_qat_recipe(
            100.0, 720.0, "#00335C", 2, 1000
        )
        self.assertFalse(bad_qat["valid"])
        self.assertEqual(bad_qat["reason_code"], "INVALID_SOUP_CHECKPOINT_COUNT")

    def test_validate_stage_and_qat_adversarial_inputs(self) -> None:
        for bad_hex in ("", "#123", "#12345678", "#C4162A\n", "  #00335C\t", "ZZZZZZ", None, 123):
            res = mod.validate_shorts_caption_stage_and_qat_recipe(
                100.0, 720.0, bad_hex, 4, 1500  # type: ignore[arg-type]
            )
            self.assertFalse(res["valid"], repr(bad_hex))
            self.assertEqual(res["reason_code"], "INVALID_HEX_COLOR", repr(bad_hex))

        for bad_x_left, bad_x_right in (
            (True, 720.0),
            (100.0, False),
            (float("nan"), 720.0),
            (100.0, float("inf")),
            (10**400, 720.0),
            (100.0, 10**400),
            (720.0, 720.0),
            (700.0, 200.0),
            (71.9, 720.0),
            (100.0, 772.1),
        ):
            res = mod.validate_shorts_caption_stage_and_qat_recipe(
                bad_x_left, bad_x_right, "#00335C", 4, 1500
            )
            self.assertFalse(res["valid"], (bad_x_left, bad_x_right))
            self.assertEqual(res["reason_code"], "CAPTION_SAFE_ZONE_VIOLATION")

        for bad_soup in (True, False, 4.0, 2, 6, "4"):
            res = mod.validate_shorts_caption_stage_and_qat_recipe(
                100.0, 720.0, "#00335C", bad_soup, 1500  # type: ignore[arg-type]
            )
            self.assertFalse(res["valid"], repr(bad_soup))
            self.assertEqual(res["reason_code"], "INVALID_SOUP_CHECKPOINT_COUNT")

        for bad_steps in (True, False, 1500.0, 1499, 1501, "1500"):
            res = mod.validate_shorts_caption_stage_and_qat_recipe(
                100.0, 720.0, "#00335C", 4, bad_steps  # type: ignore[arg-type]
            )
            self.assertFalse(res["valid"], repr(bad_steps))
            self.assertEqual(res["reason_code"], "INVALID_QAT_STEPS")

        no_hash = mod.validate_shorts_caption_stage_and_qat_recipe(
            72.0, 772.0, "00335c", 3, 1500
        )
        self.assertTrue(no_hash["valid"])
        self.assertEqual(no_hash["hex_color"], "#00335C")


if __name__ == "__main__":
    unittest.main()
