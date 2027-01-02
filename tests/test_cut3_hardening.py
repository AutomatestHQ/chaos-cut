# SPDX-License-Identifier: MIT
"""Unit tests for shared/scripts/_cut3_hardening.py."""
from __future__ import annotations

import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import _cut3_hardening as h  # noqa: E402


class TestCut3Hardening(unittest.TestCase):
    def test_strict_int_rejects_bool_float_and_unbounded(self) -> None:
        self.assertEqual(h.require_strict_int(42, "x", min_value=0, max_value=100), 42)
        for bad in (True, False, 1.0, "1", 1 << 65, -1, 101):
            with self.assertRaises(ValueError):
                h.require_strict_int(bad, "x", min_value=0, max_value=100)

    def test_finite_number_rejects_bool_nan_inf_and_huge_int(self) -> None:
        self.assertAlmostEqual(h.require_finite_number(3.5, "v", strict_gt=0.0), 3.5)
        for bad in (True, False, float("nan"), float("inf"), float("-inf"), 1 << 600, "3.5", 0.0):
            with self.assertRaises(ValueError):
                h.require_finite_number(bad, "v", strict_gt=0.0)

    def test_trailing_newline_anchored_regexes(self) -> None:
        pat = h.compile_exact_regex(r"[a-z]+")
        self.assertIsNotNone(pat.fullmatch("abc"))
        self.assertIsNone(pat.fullmatch("abc\n"))
        self.assertEqual(h.require_hex_color("#3C8527"), "#3C8527")
        with self.assertRaises(ValueError):
            h.require_hex_color("#3C8527\n")
        self.assertIsNone(h.LTR_TOKEN_RE.fullmatch("UI\n"))
        self.assertIsNone(h.SHA256_HEX_RE.fullmatch("a" * 64 + "\n"))

    def test_ffmpeg_protocol_whitelist_blocks_duplicates_post_input_and_unsafe(self) -> None:
        ok = h.validate_ffmpeg_protocol_whitelist(["-protocol_whitelist", "file,pipe", "-i", "in.mp4", "out.mp4"])
        self.assertEqual(ok[0], "-protocol_whitelist")
        ok_multi = h.validate_ffmpeg_protocol_whitelist(
            ["-protocol_whitelist", "file,pipe", "-i", "a.mp4", "-protocol_whitelist", "file", "-i", "b.mp4", "out.mp4"]
        )
        self.assertEqual(len(ok_multi), 9)
        with self.assertRaises(ValueError):
            h.validate_ffmpeg_protocol_whitelist(
                ["-protocol_whitelist", "file", "-i", "a.mp4", "-i", "http://evil.invalid/ssrf.mp4", "out.mp4"]
            )
        with self.assertRaises(ValueError):
            h.validate_ffmpeg_protocol_whitelist(
                ["-protocol_whitelist", "file", "-i", "a.mp4", "-protocol_whitelist", "file", "out.mp4"]
            )
        with self.assertRaises(ValueError):
            h.validate_ffmpeg_protocol_whitelist(
                ["-protocol_whitelist", "file", "-protocol_whitelist", "file", "-i", "in.mp4"]
            )
        with self.assertRaises(ValueError):
            h.validate_ffmpeg_protocol_whitelist(["-i", "in.mp4", "-protocol_whitelist", "file"])
        with self.assertRaises(ValueError):
            h.validate_ffmpeg_protocol_whitelist(["-i", "in.mp4", "out.mp4"])
        with self.assertRaises(ValueError):
            h.validate_ffmpeg_protocol_whitelist(["-protocol_whitelist", "file,http", "-i", "in.mp4"])
        with self.assertRaises(ValueError):
            h.validate_ffmpeg_protocol_whitelist(["-protocol_whitelist=tcp", "-i", "in.mp4"])

    def test_cf_strip_and_iterative_escape_decode(self) -> None:
        obfuscated = "request&#x41;nim\u200bation%46rame\\u0028\\x29"
        decoded = h.decode_escapes_fixed_point(obfuscated)
        self.assertEqual(decoded, "requestAnimationFrame()")
        nested = "\u202e&amp;#x67;sap"
        self.assertEqual(h.decode_escapes_fixed_point(nested), "gsap")
        synthetic_tok = "ghp" + "_" + "0" * 36
        self.assertEqual(len(h.decode_escapes_fixed_point(synthetic_tok)), 40)

    def test_dynamic_house_loudness_defaults(self) -> None:
        loud = h.load_house_loudness_defaults()
        self.assertAlmostEqual(loud["integrated_lufs"], -14.0, places=4)
        self.assertAlmostEqual(loud["true_peak_max_dbtp"], -1.5, places=4)
        self.assertAlmostEqual(loud["alimiter_limit_linear_2dbtp"], 0.794328, places=6)
        self.assertFalse(loud["alimiter_auto_level"])
        self.assertTrue(math.isfinite(loud["master_lufs_tol_strict"]))


if __name__ == "__main__":
    unittest.main()
