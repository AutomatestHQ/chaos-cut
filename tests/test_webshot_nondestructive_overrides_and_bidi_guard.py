# SPDX-License-Identifier: Apache-2.0
"""Unit tests for webshot_nondestructive_overrides_and_bidi_guard (OPF-CUT-S1)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import webshot_nondestructive_overrides_and_bidi_guard as guard  # noqa: E402


class TestWebShotOverridesAndBidiGuard(unittest.TestCase):
    def test_arabic_cursive_and_harakat_preserved_as_word_tokens(self) -> None:
        sample = "\u0645\u064e\u0631\u0652\u062d\u064e\u0628\u064b\u0627 \u0628\u0650\u0643\u064f\u0645"
        tokens = guard.split_word_clusters_preserving_harakat(sample)
        self.assertEqual(tokens, ["\u0645\u064e\u0631\u0652\u062d\u064e\u0628\u064b\u0627", " ", "\u0628\u0650\u0643\u064f\u0645"])

    def test_latin_runs_wrapped_with_bdi_in_arabic(self) -> None:
        sample = "\u0627\u062e\u062a\u0628\u0627\u0631 WebShot v0.6.4 \u0627\u0644\u0622\u0646"
        out = guard.isolate_bidi_latin_runs(sample)
        self.assertIn('<bdi dir="ltr">WebShot</bdi>', out)
        self.assertIn('<bdi dir="ltr">v0.6.4</bdi>', out)

    def test_pure_latin_text_unchanged_by_bidi_guard(self) -> None:
        sample = "Pure English copy 123"
        self.assertEqual(guard.isolate_bidi_latin_runs(sample), sample)

    def test_anchor_validation_passes_when_hashes_match(self) -> None:
        txt = "Deterministic frames"
        ov = guard.OverrideEntry("hook_1", guard.sha256_text(txt), 0.5, {"color": "#FFFFFF"})
        res = guard.validate_override_anchors({"hook_1": txt}, [ov])
        self.assertTrue(res["ok"])
        self.assertEqual(res["cap_band_shift_px"], 0)

    def test_anchor_validation_catches_drift_and_missing(self) -> None:
        ov_drift = guard.OverrideEntry("hook_1", guard.sha256_text("old copy"), 0.5, {})
        ov_miss = guard.OverrideEntry("hook_9", guard.sha256_text("x"), 1.0, {})
        res = guard.validate_override_anchors({"hook_1": "new copy"}, [ov_drift, ov_miss])
        self.assertFalse(res["ok"])
        self.assertEqual(res["drifted"], ["hook_1"])
        self.assertEqual(res["missing"], ["hook_9"])

    def test_override_entry_rejects_invalid_timestamp_or_anchor(self) -> None:
        with self.assertRaises(ValueError):
            guard.OverrideEntry("hook_1", guard.sha256_text("x"), float("nan"), {})
        with self.assertRaises(ValueError):
            guard.OverrideEntry("hook_1", guard.sha256_text("x"), -0.1, {})
        with self.assertRaises(ValueError):
            guard.OverrideEntry("   ", guard.sha256_text("x"), 0.0, {})


if __name__ == "__main__":
    unittest.main()
