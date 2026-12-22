"""Issue 259: exact rational time, 0-sample drift, fail-closed MissingReference."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chaos_cut.timeline.exact_otio_bridge import (
    ExactTime,
    MissingReferenceError,
    export_otio,
    frames_to_time,
    roundtrip_pcm_samples,
)


class ExactOtioBridgeTests(unittest.TestCase):
    def test_thousand_cuts_have_zero_pcm_drift(self) -> None:
        cuts_30 = [(1, 30, 1)] * 1000
        cuts_60 = [(1, 60, 1)] * 1000
        samples_30 = roundtrip_pcm_samples(cuts_30)
        samples_60 = roundtrip_pcm_samples(cuts_60)
        self.assertEqual(samples_30, 1000 * (48000 // 30))
        self.assertEqual(samples_60, 1000 * (48000 // 60))
        # Concatenating ExactTime then converting matches per-cut conversion.
        total = ExactTime(0, 48000, 1)
        for _ in range(1000):
            total = total + frames_to_time(1, 30, 1)
        self.assertEqual(total.pcm_samples(), samples_30)

    def test_ntsc_rate_stays_integer_ticks(self) -> None:
        t = frames_to_time(1001, 30000, 1001)
        from fractions import Fraction
        self.assertEqual(t.fraction(), Fraction(1001 * 1001, 30000))

    def test_missing_reference_fails_closed(self) -> None:
        with self.assertRaises(MissingReferenceError):
            export_otio(
                [
                    {
                        "name": "b0",
                        "start": ExactTime(0, 30, 1),
                        "duration": ExactTime(30, 30, 1),
                        "media_reference": {"OTIO_SCHEMA": "MissingReference.1"},
                    }
                ]
            )

    def test_export_keeps_integer_tick_metadata(self) -> None:
        doc = export_otio(
            [
                {
                    "name": "b0",
                    "start": ExactTime(0, 30, 1),
                    "duration": ExactTime(30, 30, 1),
                    "media_reference": {"target_url": "clip.mov"},
                }
            ]
        )
        meta = doc["tracks"]["children"][0]["children"][0]["metadata"]["chaoscut"]
        self.assertEqual(meta["duration_ticks"], 30)
        self.assertEqual(meta["duration_rate_num"], 30)


if __name__ == "__main__":
    unittest.main()
