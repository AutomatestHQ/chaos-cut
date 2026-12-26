# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ChaosCut clean-room motion & PCM peak primitives (MDS-CUT-E1)."""

from __future__ import annotations

import importlib.util
import math
import pathlib
import struct
import tempfile
import unittest
import wave

_MOD_PATH = pathlib.Path(__file__).resolve().parents[1] / "shared" / "scripts" / "motion_primitives_and_peak_gate.py"
_SPEC = importlib.util.spec_from_file_location("motion_primitives_and_peak_gate", _MOD_PATH)
assert _SPEC and _SPEC.loader
prim = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(prim)


class MotionPrimitivesAndPeakGateTests(unittest.TestCase):
    def test_spring_retargeting_and_overdamped_convergence(self) -> None:
        pos_mid, vel_mid = prim.evaluate_damped_spring(0.12, from_value=0.0, to_value=100.0, stiffness=210.0, damping=20.0)
        self.assertGreater(pos_mid, 10.0)
        self.assertNotEqual(vel_mid, 0.0)
        pos_ret, vel_ret = prim.evaluate_damped_spring(0.0, from_value=pos_mid, to_value=40.0, initial_velocity=vel_mid)
        self.assertAlmostEqual(pos_ret, pos_mid)
        self.assertAlmostEqual(vel_ret, vel_mid)
        pos_end, vel_end = prim.evaluate_damped_spring(4.0, from_value=0.0, to_value=1.0, stiffness=200.0, damping=60.0)
        self.assertAlmostEqual(pos_end, 1.0, places=4)
        self.assertEqual(vel_end, 0.0)
        # Critically damped branch and non-finite input rejection.
        crit_pos, _ = prim.evaluate_damped_spring(0.25, from_value=0.0, to_value=10.0, stiffness=100.0, damping=20.0, mass=1.0)
        self.assertTrue(0.0 < crit_pos < 10.0)
        with self.assertRaises(ValueError):
            prim.evaluate_damped_spring(math.nan)

    def test_closed_ring_morph_alignment(self) -> None:
        square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        shifted_square = [(10.0, 10.0), (0.0, 10.0), (0.0, 0.0), (10.0, 0.0)]
        mid = prim.interpolate_aligned_rings(square, shifted_square, 0.5, sample_count=16)
        self.assertEqual(len(mid), 16)
        for x, y in mid:
            self.assertTrue(0.0 <= x <= 10.0 and 0.0 <= y <= 10.0)
        with self.assertRaises(ValueError):
            prim.resample_closed_ring([(0.0, 0.0), (1.0, 0.0), (0.0, 0.0)], sample_count=8)

    def test_pcm16_wav_peak_extractor_replaces_gpl_audiowaveform(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            wav_file = pathlib.Path(tmp) / "tone.wav"
            sr = 8000
            frames = [int(0.5 * 32767 * math.sin(2.0 * math.pi * 440.0 * i / sr)) for i in range(sr // 2)]
            with wave.open(str(wav_file), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(struct.pack(f"<{len(frames)}h", *frames))
            res = prim.extract_pcm16_wav_peaks(wav_file, bucket_count=8)
            self.assertEqual(len(res["peaks"]), 8)
            self.assertTrue(res["true_peak_gate_ok"])
            self.assertLessEqual(float(res["sample_peak_dbfs"]), -5.5)

            hot_wav = pathlib.Path(tmp) / "hot.wav"
            hot_frames = [int(0.87 * 32767 * math.sin(2.0 * math.pi * 440.0 * i / sr)) for i in range(sr // 4)]
            with wave.open(str(hot_wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(struct.pack(f"<{len(hot_frames)}h", *hot_frames))
            hot_res = prim.extract_pcm16_wav_peaks(hot_wav, bucket_count=8)
            self.assertFalse(hot_res["true_peak_gate_ok"])


if __name__ == "__main__":
    unittest.main()
