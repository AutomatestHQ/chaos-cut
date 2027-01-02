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
        for raw_bad in ("-protocol_whitelist file -i in.mp4", b"-i in.mp4", bytearray(b"-i")):
            with self.assertRaises(ValueError):
                h.validate_ffmpeg_protocol_whitelist(raw_bad)  # type: ignore[arg-type]
        for bad_in in (
            "http://example.invalid/ssrf",
            "file:///etc/passwd",
            "concat:a.mp4|b.mp4",
            "android_content://media/external/video/1",
            "-bad.mp4",
            "\u200b-i",
            "\u200bhttp://example.invalid/",
            "\u202ehttp://127.0.0.1/x.mp4",
            "\ufeffconcat:a|b",
            "\x1b/tmp/in.mp4",
            "/tmp/in.mp4\x7f",
            "/tmp/in.mp4\t",
            "bad\n.mp4",
        ):
            with self.assertRaises(ValueError):
                h.validate_ffmpeg_protocol_whitelist(["-protocol_whitelist", "file,pipe", "-i", bad_in, "out.mp4"])
            with self.assertRaises(ValueError):
                h.guard_ffmpeg_operand(bad_in, "input")
        self.assertEqual(h.guard_ffmpeg_operand("video.mp4", "input"), "video.mp4")
        self.assertEqual(h.guard_ffmpeg_operand("clip_01.mp4", "input"), "clip_01.mp4")

    def test_wrap_bidi_ltr_html_escapes_xss_and_drops_cf_only(self) -> None:
        mixed = h.wrap_bidi_ltr_html("اختبار <img src=x onerror=alert(1)> hello")
        self.assertNotIn("<img", mixed)
        self.assertIn("&lt;", mixed)
        self.assertIn("&gt;", mixed)
        self.assertIn('<bdi dir="ltr">hello</bdi>', mixed)
        self.assertEqual(h.wrap_bidi_ltr_html("<svg onload=alert(1)>"), "&lt;svg onload=alert(1)&gt;")
        self.assertEqual(h.wrap_bidi_ltr_html("\u200b\u200d\u202e"), "")

    def test_assert_clean_license_compound_cf_confusable_and_lgpl_flag(self) -> None:
        for ok in ("MIT", "Apache-2.0", "MIT OR Apache-2.0", "(MIT AND BSD-3-Clause)"):
            self.assertEqual(h.assert_clean_license(ok), ok)
        for bad in (
            "GPL-3.0-only",
            "AGPL-3.0-only",
            "LGPL-2.1-only",
            "MIT AND GPL-3.0-only",
            "MIT OR GPL-3.0-only",
            "NOASSERTION",
            "PROPRIETARY",
            "SSPL-1.0",
            "Apache-2.0 WITH Commons Clause",
            "G\u200bPL-3.0-only",
            "NO\u200dASSERTION",
            "G\u0420L-3.0-only",
            "M\u200bIT",
            "MIT\n",
        ):
            with self.assertRaises(ValueError, msg=bad):
                h.assert_clean_license(bad)
        self.assertEqual(h.assert_clean_license("LGPL-2.1-only", allow_lgpl=True), "LGPL-2.1-only")
        self.assertEqual(h.assert_clean_license("MIT OR LGPL-2.1-only", allow_lgpl=True), "MIT OR LGPL-2.1-only")
        for bad_lgpl in (
            "GPL-3.0-only",
            "AGPL-3.0-only",
            "LGPL-2.1-only AND GPL-3.0-only",
            "G\u200bPL-3.0-only",
            "NO\u200dASSERTION",
            "NOASSERTION",
            "PROPRIETARY",
            "SSPL-1.0",
            "Apache-2.0 WITH Commons Clause",
        ):
            with self.assertRaises(ValueError, msg=bad_lgpl):
                h.assert_clean_license(bad_lgpl, allow_lgpl=True)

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
