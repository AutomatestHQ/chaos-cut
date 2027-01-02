# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/scripts"))

import procedural_cinema_and_beatsync_pipeline as pipe  # noqa: E402


class TestProceduralCinemaAndBeatsyncPipeline(unittest.TestCase):
    def test_ols_beat_grid(self) -> None:
        beats = [100.0 + i * 500.0 + (2.0 if i % 2 else -2.0) for i in range(8)]
        fit = pipe.fit_ols_beat_grid(beats)
        self.assertTrue(fit.within_tolerance)
        self.assertAlmostEqual(fit.bpm, 120.0, delta=0.5)

    def test_octave_disambiguation(self) -> None:
        self.assertEqual(pipe.disambiguate_tempo_octave(60.0), 120.0)
        self.assertEqual(pipe.disambiguate_tempo_octave(240.0), 120.0)
        self.assertEqual(pipe.disambiguate_tempo_octave(128.0), 128.0)

    def test_freeze_quantization(self) -> None:
        q = pipe.quantize_hit_freeze_frames(1.5, 0.05, sim_hz=120, fps=30)
        self.assertEqual(q["sim_frame_120hz"], 180)
        self.assertEqual(q["video_frame"], 45)
        self.assertEqual(q["freeze_frames"], 2)
        q0 = pipe.quantize_hit_freeze_frames(0.0, 0.0, sim_hz=120, fps=30)
        self.assertEqual(q0["freeze_frames"], 0)

    def test_rapier_props_and_integer_scale(self) -> None:
        props = pipe.rapier_remotion_props(30)
        self.assertTrue(props["paused"])
        self.assertFalse(props["interpolate"])
        self.assertTrue(props["banTimeStepVary"])
        self.assertEqual(pipe.integer_bake_scale(64, 384), (6, True))
        self.assertEqual(pipe.integer_bake_scale(64, 400), (6, False))

    def test_e2e_beat_grid_to_remotion_quantized_shot_and_input_guards(self) -> None:
        # 64 BPM half-time detected track -> 128 BPM disambiguated -> quantized impact frame + deterministic Rapier props
        period_ms = 60000.0 / 64.0
        beats = [125.0 + i * period_ms for i in range(12)]
        fit = pipe.fit_ols_beat_grid(beats, tolerance_ms=15.0)
        self.assertTrue(fit.within_tolerance)
        resolved_bpm = pipe.disambiguate_tempo_octave(fit.bpm)
        self.assertEqual(resolved_bpm, 128.0)
        beat4_s = (fit.offset_ms + 4 * fit.period_ms) / 1000.0
        quant = pipe.quantize_hit_freeze_frames(beat4_s, 0.066, sim_hz=120, fps=30)
        props = pipe.rapier_remotion_props(30)
        scale, exact = pipe.integer_bake_scale(180, 1080)
        self.assertEqual((scale, exact), (6, True))
        self.assertEqual(quant["freeze_frames"], 2)
        self.assertAlmostEqual(float(props["timeStep"]), 1.0 / 30.0, places=6)

        with self.assertRaises(ValueError):
            pipe.fit_ols_beat_grid([100.0, float("nan"), 1100.0])
        with self.assertRaises(ValueError):
            pipe.fit_ols_beat_grid([0.0, 1e-320])
        with self.assertRaises(ValueError):
            pipe.fit_ols_beat_grid([1000.0, 2000.0, 1500.0, 3000.0])
        with self.assertRaises(ValueError):
            pipe.quantize_hit_freeze_frames(-0.1, 0.05)
        with self.assertRaises(ValueError):
            pipe.quantize_hit_freeze_frames(1e307, 0.05)
        # Exact rational ceiling prevents float phantom frame (0.14 * 50 == 7, not 8)
        self.assertEqual(pipe.quantize_hit_freeze_frames(0.0, 0.14, fps=50)["freeze_frames"], 7)
        with self.assertRaises(ValueError):
            pipe.rapier_remotion_props(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            pipe.integer_bake_scale(0, 384)


if __name__ == "__main__":
    unittest.main()
