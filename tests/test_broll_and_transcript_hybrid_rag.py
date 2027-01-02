# SPDX-License-Identifier: MIT
"""Unit tests for broll_and_transcript_hybrid_rag (Wave RGA-CUT-E1)."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))

from broll_and_transcript_hybrid_rag import (  # noqa: E402
    MediaAsset,
    chain_beat_to_plates,
    grade_media_crag,
    multi_query_hybrid_rrf,
    normalize_bilingual_text,
    parse_clean_rewrites,
    validate_caliber_palette_tokens,
)


class BrollAndTranscriptHybridRagTests(unittest.TestCase):
    def test_arabic_normalization(self) -> None:
        self.assertEqual(normalize_bilingual_text("إعدادات اللعبة ١٢"), "اعدادات اللعبه 12")
        self.assertEqual(normalize_bilingual_text("الأتمتة"), "الاتمته")

    def test_parse_clean_rewrites_caps_at_four(self) -> None:
        raw = [
            "1. plate one",
            "- plate two",
            "plate two",
            "3) plate three",
            "* plate four",
            "plate five",
        ]
        parsed = parse_clean_rewrites(raw)
        self.assertEqual(len(parsed), 4)
        self.assertEqual(parsed[0], "plate one")

    def test_bilingual_multi_query_rrf_retrieval(self) -> None:
        assets = (
            MediaAsset("a1", "broll", "لعبة أكشن boss fight explosion"),
            MediaAsset("a2", "earshot_sfx", "whoosh transition ui click"),
            MediaAsset("a3", "transcript_span", "شرح الـ automation بطريقة سهلة"),
        )
        hits = multi_query_hybrid_rrf(queries=["boss fight", "لعبه اكشن"], assets=assets)
        self.assertEqual(hits[0][0], "a1")

    def test_crag_fair_use_and_subtitle_grader(self) -> None:
        ok = grade_media_crag(MediaAsset("p1", "broll", "clean", False, 0.10, True))
        self.assertEqual(ok.verdict, "CORRECT")

        amb = grade_media_crag(MediaAsset("p2", "broll", "hud", False, 0.28, True))
        self.assertEqual(amb.verdict, "AMBIGUOUS")

        bad = grade_media_crag(MediaAsset("p3", "broll", "subbed", True, 0.05, True))
        self.assertEqual(bad.verdict, "INCORRECT")

    def test_crag_blocks_unverified_fair_use(self) -> None:
        bad = grade_media_crag(MediaAsset("p4", "broll", "clip", False, 0.0, False))
        self.assertEqual(bad.verdict, "INCORRECT")
        self.assertIn("FAIR_USE_UNVERIFIED", bad.reasons)

    def test_multihop_beat_to_plate_cycle_breaker(self) -> None:
        a1 = MediaAsset("b1", "broll", "intro", next_plate_id="b2")
        a2 = MediaAsset("b2", "broll", "climax", next_plate_id="b1")
        chain, cycle = chain_beat_to_plates(start_asset_id="b1", asset_map={"b1": a1, "b2": a2})
        self.assertTrue(cycle)
        self.assertEqual(chain, ["b1", "b2"])

    def test_caliber_palette_rejects_legacy_blue(self) -> None:
        self.assertTrue(validate_caliber_palette_tokens({"accent": "#00D4FF"}))
        bad_hex = "#" + bytes((0x00, 0x55, 0x96)).hex()
        with self.assertRaises(ValueError):
            validate_caliber_palette_tokens({"primary": bad_hex})

    def test_caliber_palette_strips_cf_chars(self) -> None:
        raw = bytes((0x00, 0x55, 0x96)).hex()
        obfuscated = f"#\u200b{raw[:2]}\u202e{raw[2:]}"
        with self.assertRaises(ValueError):
            validate_caliber_palette_tokens({"primary": obfuscated})

    def test_rejects_raw_string_and_bytes_sequences(self) -> None:
        asset = MediaAsset("a1", "broll", "boss fight")
        with self.assertRaises(ValueError):
            parse_clean_rewrites("boss fight")
        with self.assertRaises(ValueError):
            parse_clean_rewrites(b"boss fight")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            multi_query_hybrid_rrf(queries="boss", assets=(asset,))
        with self.assertRaises(ValueError):
            multi_query_hybrid_rrf(queries=("boss",), assets="not-a-seq")  # type: ignore[arg-type]

    def test_numeric_and_bool_hardening(self) -> None:
        asset = MediaAsset("a1", "broll", "boss fight")
        for bad_ratio in (-0.01, 1.01, float("nan"), float("inf"), True):
            with self.assertRaises(ValueError):
                MediaAsset("x", "broll", "t", False, bad_ratio, True)  # type: ignore[arg-type]
        for bad_k in (0, -5, True, 1.5):
            with self.assertRaises(ValueError):
                multi_query_hybrid_rrf(queries=("boss",), assets=(asset,), k=bad_k)  # type: ignore[arg-type]
        for bad_hops in (0, -1, True, 2.0):
            with self.assertRaises(ValueError):
                chain_beat_to_plates(
                    start_asset_id="a1",
                    asset_map={"a1": asset},
                    max_hops=bad_hops,  # type: ignore[arg-type]
                )
        with self.assertRaises(ValueError):
            parse_clean_rewrites(("one",), max_rewrites=0)
        with self.assertRaises(ValueError):
            parse_clean_rewrites(("one",), max_rewrites=True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            MediaAsset("x", "broll", "t", 1, 0.1, True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            multi_query_hybrid_rrf(
                queries=["test"],
                assets=(MediaAsset("dup", "broll", "one"), MediaAsset("dup", "broll", "two")),
            )
        with self.assertRaises(ValueError):
            validate_caliber_palette_tokens({"primary": "rgb(0, 85, 150)"})


if __name__ == "__main__":
    unittest.main()
