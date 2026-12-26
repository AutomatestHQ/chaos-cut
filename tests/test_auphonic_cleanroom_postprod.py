# SPDX-License-Identifier: Apache-2.0
"""Unit tests for auphonic_cleanroom_postprod ([AUP-CUT-E1])."""

from __future__ import annotations

import importlib.util
import math
import sys
import unittest
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_MOD_PATH = _ROOT / "shared" / "scripts" / "auphonic_cleanroom_postprod.py"
_SPEC = importlib.util.spec_from_file_location("auphonic_cleanroom_postprod", _MOD_PATH)
assert _SPEC and _SPEC.loader
eng = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = eng
_SPEC.loader.exec_module(eng)


class AuphonicCleanroomPostprodTests(unittest.TestCase):
    def test_keep_music_router_preserves_music_beds_unlike_speech_isolation(self) -> None:
        segs = [
            eng.AudioSegmentClass(0.0, 3.2, "music", -22.0, 0.8),
            eng.AudioSegmentClass(3.2, 12.0, "speech_over_music", -16.5, 0.75),
            eng.AudioSegmentClass(12.0, 12.6, "noise_or_breath", -41.0, 0.1),
            eng.AudioSegmentClass(12.6, 15.0, "speech", -17.0, 0.85),
        ]
        keep_plan = eng.plan_denoise_routing(segs, preset_mode="voice_cleaner_keep_music")
        iso_plan = eng.plan_denoise_routing(segs, preset_mode="speech_isolation")
        self.assertTrue(keep_plan[0]["preserve_music_bed"])
        self.assertFalse(keep_plan[0]["apply_deep_filter"])
        self.assertEqual(keep_plan[0]["denoise_db"], 0.0)
        self.assertTrue(keep_plan[1]["preserve_music_bed"])
        self.assertEqual(keep_plan[1]["denoise_db"], 9.0)
        self.assertEqual(keep_plan[1]["dereverb_db"], 6.0)
        self.assertFalse(keep_plan[2]["preserve_music_bed"])
        self.assertTrue(keep_plan[3]["apply_deep_filter"])
        self.assertFalse(iso_plan[0]["preserve_music_bed"])
        self.assertTrue(iso_plan[0]["apply_deep_filter"])
        with self.assertRaises(ValueError):
            eng.plan_denoise_routing(segs, preset_mode="cloud_upload")

    def test_classify_frame_window_uses_house_sample_rate_and_rejects_nan(self) -> None:
        self.assertEqual(eng.classify_frame_window([]), ("noise_or_breath", -96.0, 0.0))
        self.assertEqual(eng.classify_frame_window([0.0] * 64), ("noise_or_breath", -96.0, 0.0))
        sine = [0.25 * math.sin(2.0 * math.pi * 440.0 * i / 48000.0) for i in range(480)]
        kind, level_db, _ = eng.classify_frame_window(sine)
        self.assertEqual(kind, "music")
        self.assertGreater(level_db, -20.0)
        hi_8k = [0.25 * math.sin(2.0 * math.pi * 2000.0 * i / 8000.0) for i in range(160)]
        hi_48k = [0.25 * math.sin(2.0 * math.pi * 2000.0 * i / 48000.0) for i in range(960)]
        self.assertAlmostEqual(
            eng.classify_frame_window(hi_8k, sample_rate=8000)[2],
            eng.classify_frame_window(hi_48k, sample_rate=48000)[2],
            places=2,
        )
        with self.assertRaises(ValueError):
            eng.rms_dbfs([0.1, float("nan")])
        with self.assertRaises(ValueError):
            eng.classify_frame_window([float("inf"), 0.0])

    def test_speech_gated_bwe_adds_zero_air_gain_to_unvoiced_noise(self) -> None:
        sig = [0.15 * math.sin(2.0 * math.pi * 440.0 * i / 48000.0) for i in range(480)]
        empty_out, empty_meta = eng.apply_mobile_mic_autoeq_and_speech_bwe([], voiced_speech=True)
        self.assertEqual(empty_out, [])
        self.assertFalse(empty_meta["bwe_synthesized"])

        _, meta_noise = eng.apply_mobile_mic_autoeq_and_speech_bwe(sig, voiced_speech=False, bwe_air_gain_db=3.5)
        _, meta_speech = eng.apply_mobile_mic_autoeq_and_speech_bwe(sig, voiced_speech=True, bwe_air_gain_db=3.5)
        self.assertFalse(meta_noise["bwe_synthesized"])
        self.assertEqual(meta_noise["air_gain_applied_db"], 0.0)
        self.assertTrue(meta_speech["bwe_synthesized"])
        self.assertEqual(meta_speech["air_gain_applied_db"], 3.5)

        plosive_sig = [0.85] * 128
        p_out, p_meta = eng.apply_mobile_mic_autoeq_and_speech_bwe(plosive_sig, voiced_speech=True)
        self.assertTrue(p_meta["plosive_attenuated"])
        self.assertLessEqual(max(abs(x) for x in p_out), 0.8414)

        out_neg, meta_neg = eng.apply_mobile_mic_autoeq_and_speech_bwe(sig, voiced_speech=True, bwe_air_gain_db=-6.0)
        out_zero, _ = eng.apply_mobile_mic_autoeq_and_speech_bwe(sig, voiced_speech=True, bwe_air_gain_db=0.0)
        self.assertEqual(out_neg, out_zero)
        self.assertFalse(meta_neg["bwe_synthesized"])
        self.assertEqual(meta_neg["air_gain_applied_db"], 0.0)

    def test_dialogue_lra_ignores_music_outliers_and_never_amplifies_breaths(self) -> None:
        segs = [
            eng.AudioSegmentClass(0.0, 2.0, "music", -11.0, 0.9),
            eng.AudioSegmentClass(2.0, 6.0, "speech", -24.0, 0.8),
            eng.AudioSegmentClass(6.0, 7.0, "noise_or_breath", -44.0, 0.05),
            eng.AudioSegmentClass(7.0, 11.0, "speech", -16.0, 0.82),
        ]
        res = eng.compute_dialogue_and_music_loudness(
            segs,
            target_dialog_lufs=-16.0,
            gain_curve=[(2.0, 1.5), (6.5, 4.0)],
        )
        self.assertGreater(res["segment_gains_db"][1], 5.0)
        self.assertLessEqual(res["segment_gains_db"][2], 0.0)
        self.assertAlmostEqual(res["music_lufs"], -11.0, places=1)
        self.assertGreater(res["dialog_lra_lu"], 0.0)
        self.assertEqual(eng.interpolate_gain_curve_db([], 1.0), 0.0)
        self.assertEqual(eng.interpolate_gain_curve_db([(2.0, 1.0), (4.0, 3.0)], 3.0), 2.0)

        neg_inf = eng.compute_dialogue_and_music_loudness(
            [
                eng.AudioSegmentClass(0.0, 1.0, "speech", float("-inf"), 0.5),
                eng.AudioSegmentClass(1.0, 9.0, "speech", -16.0, 0.8),
            ]
        )
        self.assertGreater(neg_inf["dialog_lufs"], -20.0)

    def test_sync_tracks_offset_bleed_and_cmx3600_edl_and_subtitles(self) -> None:
        base = [math.sin(i * 0.25) + 0.5 * math.cos(i * 0.11) for i in range(120)]
        shifted = [0.0] * 5 + base[:-5]
        sync = eng.estimate_sync_offset_and_drift(base, shifted, hop_s=0.02, max_lag_hops=15)
        self.assertEqual(sync["offset_s"], 0.1)
        self.assertEqual(sync["confidence"], "confirmed")
        self.assertEqual(sync["drift_ppm"], 0.0)
        with self.assertRaises(ValueError):
            eng.estimate_sync_offset_and_drift(base, shifted, max_lag_hops=-1)
        short = eng.estimate_sync_offset_and_drift([0.1, 0.2], [0.1, 0.2])
        self.assertEqual(short["confidence"], "possible")
        const_sync = eng.estimate_sync_offset_and_drift([1.0] * 20, [1.0] * 20, max_lag_hops=10)
        self.assertEqual(const_sync["offset_s"], 0.0)
        self.assertEqual(const_sync["drift_ppm"], 0.0)
        silent_head = [0.0] * 60 + [math.sin(i * 0.3) for i in range(60)]
        silent_head_shifted = [0.0] * 2 + silent_head[:-2]
        sh_sync = eng.estimate_sync_offset_and_drift(silent_head, silent_head_shifted, hop_s=0.02, max_lag_hops=10)
        self.assertEqual(sh_sync["drift_ppm"], 0.0)

        self.assertEqual(eng.subtract_multitrack_bleed([], []), [])
        cleaned = eng.subtract_multitrack_bleed([0.05] * 64, [0.40] * 64, bleed_gain=0.2)
        self.assertLess(abs(cleaned[0]), 0.05)
        gentle = eng.subtract_multitrack_bleed([0.40] * 64, [0.40] * 64, bleed_gain=0.2)
        self.assertAlmostEqual(gentle[0], 0.38, places=4)
        with self.assertRaises(ValueError):
            eng.subtract_multitrack_bleed([0.1] * 8, [0.1] * 8, bleed_gain=float("nan"))

        edl = eng.export_cmx3600_edl(
            10.0,
            [
                eng.CutRegion(2.0, 3.0, "filler"),
                eng.CutRegion(2.8, 3.2, "cough"),
                eng.CutRegion(6.0, 7.5, "cough"),
            ],
            fps=30,
            title="SAFE\n001\x07INJECT",
        )
        self.assertIn("TITLE: SAFE 001 INJECT", edl)
        self.assertIn("001  AX", edl)
        self.assertIn("003  AX", edl)
        frac_edl = eng.export_cmx3600_edl(
            6.0,
            [eng.CutRegion(1.016, 2.0, "filler"), eng.CutRegion(3.016, 5.0, "cough")],
            fps=30,
        )
        ev2 = [ln for ln in frac_edl.splitlines() if ln.startswith("002  AX")][0].split()
        # src 00:00:02:00..00:00:03:00 (30f) must match rec 00:00:01:00..00:00:02:00 (30f)
        self.assertEqual(ev2[4:8], ["00:00:02:00", "00:00:03:00", "00:00:01:00", "00:00:02:00"])
        one_frame_edl = eng.export_cmx3600_edl(1.0, [eng.CutRegion(1.0 / 30.0, 1.0, "tail")], fps=30)
        self.assertIn("001  AX       AA/V  C        00:00:00:00 00:00:00:01 00:00:00:00 00:00:00:01", one_frame_edl)
        with self.assertRaises(ValueError):
            eng.export_cmx3600_edl(10.0, [eng.CutRegion(float("nan"), 2.0, "bad")], fps=30)
        with self.assertRaises(ValueError):
            eng.export_cmx3600_edl(10.0, [], fps=True)
        with self.assertRaises(ValueError):
            eng.export_cmx3600_edl(0.0, [], fps=30)

        self.assertFalse(eng.validate_burn_in_subtitle_style("color_bg", "glow")["ok"])
        self.assertFalse(eng.validate_burn_in_subtitle_style("white_bg", "reveal")["ok"])
        self.assertTrue(eng.validate_burn_in_subtitle_style("color_outline", "glow")["ok"])


if __name__ == "__main__":
    unittest.main()
