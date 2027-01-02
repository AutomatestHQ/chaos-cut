# SPDX-License-Identifier: MIT
"""Unit tests for fgs_a2f_ridge_and_bilingual_jali_60hz (FGS-CUT-S1)."""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
from fgs_a2f_ridge_and_bilingual_jali_60hz import jali_cls, parse_words, ridge1d, up60, vor  # noqa: E402


class TestFgsA2fRidgeAndBilingualJali60hz(unittest.TestCase):
    def test_parse_words_variants_and_skip_empty(self) -> None:
        res = parse_words(
            [
                {"word": "hi", "start": 0.1},
                {"text": "مرحبا", "t0": 0.4},
                {"word": "", "text": "fallback", "start_s": 0.8},
                {"word": "", "text": "", "start": float("nan")},
                {"word": "zero"},
            ]
        )
        self.assertEqual(
            res,
            [("hi", 0.1), ("مرحبا", 0.4), ("fallback", 0.8), ("zero", 0.0)],
        )

    def test_parse_words_rejects_bad_inputs(self) -> None:
        for bad in ("abc", b"abc", 123, None, [123], [{"word": 123}], [{"word": "hi", "start": True}], [{"word": "hi", "start": float("nan")}]):
            with self.assertRaises(ValueError):
                parse_words(bad)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            parse_words([{"word": "a\x00b", "start": 0.0}])
        with self.assertRaises(ValueError):
            parse_words([{"bad\x00k": "v", "word": "hi", "start": 0.0}])

    def test_up60_behavior_and_hardening(self) -> None:
        self.assertEqual(up60([]), [])
        self.assertEqual(up60([3.0]), [3.0])
        self.assertEqual(up60([0.0, 1.0]), [0.0, 0.5, 1.0])
        self.assertEqual(up60([0.0, 2.0, 6.0]), [0.0, 1.0, 2.0, 4.0, 6.0])
        for bad in ("01", b"01", None, [True], [float("nan")], [float("inf")], [1e308, 1e308]):
            with self.assertRaises(ValueError):
                up60(bad)  # type: ignore[arg-type]

    def test_vor_behavior_and_hardening(self) -> None:
        self.assertEqual(vor(10.0), -9.6)
        self.assertEqual(vor(10.0, g=-0.5), -5.0)
        for bad in (True, False, float("nan"), float("inf"), "10"):
            with self.assertRaises(ValueError):
                vor(bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                vor(1.0, g=bad)  # type: ignore[arg-type]

    def test_ridge1d_behavior_and_hardening(self) -> None:
        out = ridge1d([[1, 0], [0, 2]], [1, 4], 0.0)
        self.assertAlmostEqual(out[0], 1.0)
        self.assertAlmostEqual(out[1], 2.0)

        out_lam = ridge1d([[1, 0], [0, 2]], [1, 4], 0.01)
        self.assertAlmostEqual(out_lam[0], 1.0 / 1.01)
        self.assertAlmostEqual(out_lam[1], 8.0 / 4.01)

        with self.assertRaises(ValueError):
            ridge1d("ab", [1, 2])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ridge1d([[1, 0]], "1")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ridge1d(["ab"], [1])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ridge1d([], [])
        with self.assertRaises(ValueError):
            ridge1d([[]], [1])
        with self.assertRaises(ValueError):
            ridge1d([[1, 0], [0]], [1, 2])
        with self.assertRaises(ValueError):
            ridge1d([[1, 0], [0, 2]], [1])
        with self.assertRaises(ValueError):
            ridge1d([[0, 0]], [1], 0.0)
        with self.assertRaises(ValueError):
            ridge1d([[1, 0]], [1], -0.01)
        with self.assertRaises(ValueError):
            ridge1d([[True, 0]], [1])
        with self.assertRaises(ValueError):
            ridge1d([[1, float("nan")]], [1])
        with self.assertRaises(ValueError):
            ridge1d([[1e200]], [1.0], 0.0)

    def test_jali_cls_bilingual_and_hardening(self) -> None:
        for ch in ("m", "M", "m\u200b", "b", "p", "م", "ب", "پ"):
            self.assertEqual(jali_cls(ch), "BIL")
        for ch in ("f", "F", "v", "ف"):
            self.assertEqual(jali_cls(ch), "LAB")
        for ch in ("ط", "ض", "ص", "ظ"):
            self.assertEqual(jali_cls(ch), "EMP")
        for ch in ("a", "z", "ن", "", "mb", "fv"):
            self.assertEqual(jali_cls(ch), "NEU")
        for bad in (None, 1, b"m", True, "a\x00", "x" * 17):
            with self.assertRaises(ValueError):
                jali_cls(bad)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
