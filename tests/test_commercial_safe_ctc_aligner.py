"""Issue 259: Apache-2.0 CTC guards, star bounds, ara ISO code, display tokens."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chaos_cut.captions.commercial_safe_ctc_aligner import (
    NonCommercialAlignerError,
    align_display_tokens,
    assert_checkpoint_allowed,
    clamp_star_index,
    preserve_display_tokens,
    require_iso_ara,
)


class CommercialSafeCtcAlignerTests(unittest.TestCase):
    def test_nc_mms_checkpoint_is_rejected(self) -> None:
        with self.assertRaises(NonCommercialAlignerError):
            assert_checkpoint_allowed("MahmoudAshraf/mms-300m-1130-forced-aligner")
        self.assertEqual(
            assert_checkpoint_allowed("jonatasgrosman/wav2vec2-large-xlsr-53-arabic"),
            "jonatasgrosman/wav2vec2-large-xlsr-53-arabic",
        )

    def test_star_index_must_be_inside_vocab(self) -> None:
        self.assertEqual(clamp_star_index(3, 8), 3)
        with self.assertRaises(ValueError):
            clamp_star_index(8, 8)

    def test_iso_ara_required(self) -> None:
        self.assertEqual(require_iso_ara("ara"), "ara")
        with self.assertRaises(ValueError):
            require_iso_ara("ar")

    def test_display_tokens_keep_arabic_and_english_and_stay_monotonic(self) -> None:
        tokens = ["مرحبا", "Selenium", "WebDriver"]
        self.assertEqual(preserve_display_tokens(tokens), tokens)
        aligned = align_display_tokens(tokens, [(0, 100), (100, 180), (180, 260)])
        self.assertEqual([row["text"] for row in aligned], tokens)
        with self.assertRaises(ValueError):
            align_display_tokens(tokens, [(0, 100), (90, 180), (180, 260)])


if __name__ == "__main__":
    unittest.main()
