# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ChaosCut clean-room motion & PCM peak primitives (MDS-CUT-E1)."""

from __future__ import annotations

import importlib.util
import math
import os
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
        # Critically damped branch, tiny-scale spring, undamped oscillator, and invalid/bool inputs.
        crit_pos, _ = prim.evaluate_damped_spring(0.25, from_value=0.0, to_value=10.0, stiffness=100.0, damping=20.0, mass=1.0)
        self.assertTrue(0.0 < crit_pos < 10.0)
        tiny_pos, _ = prim.evaluate_damped_spring(0.01, from_value=0.0, to_value=5e-5, stiffness=180.0, damping=24.0)
        self.assertLess(tiny_pos, 5e-5)
        undamp_pos, undamp_vel = prim.evaluate_damped_spring(10.0, from_value=0.0, to_value=1.0, stiffness=1.0, damping=0.0)
        self.assertNotEqual(undamp_vel, 0.0)
        self.assertTrue(math.isfinite(undamp_pos))
        # Extreme over-damped finite values avoid catastrophic cancellation in c2 and velocity.
        ext_pos, ext_vel = prim.evaluate_damped_spring(1e-10, from_value=0.0, to_value=1.0, stiffness=1.0, damping=1e10, mass=1.0)
        self.assertTrue(math.isfinite(ext_pos))
        self.assertAlmostEqual(ext_vel, 1e-10 * (1.0 - math.exp(-1.0)), delta=1e-16)
        # Huge finite t_sec in critically damped branch returns exact rest state (not NaN).
        huge_pos, huge_vel = prim.evaluate_damped_spring(1e300, from_value=0.0, to_value=2.0, stiffness=100.0, damping=20.0, mass=1.0)
        self.assertEqual((huge_pos, huge_vel), (2.0, 0.0))
        for bad in (math.nan, math.inf, -1.0, True, 10**400):
            with self.assertRaises(ValueError):
                prim.evaluate_damped_spring(bad)  # type: ignore[arg-type]

    def test_closed_ring_morph_alignment(self) -> None:
        square = [(0.0, 0.0), (10.0, 0.0), (10.0, 10.0), (0.0, 10.0)]
        shifted_square = [(10.0, 10.0), (0.0, 10.0), (0.0, 0.0), (10.0, 0.0)]
        mid = prim.interpolate_aligned_rings(square, shifted_square, 0.5, sample_count=16)
        self.assertEqual(len(mid), 16)
        for x, y in mid:
            self.assertTrue(0.0 <= x <= 10.0 and 0.0 <= y <= 10.0)
        # Reversed winding matches without bowtie collapse.
        rev_square = list(reversed(square))
        mid_rev = prim.interpolate_aligned_rings(square, rev_square, 0.5, sample_count=16)
        for (ax, ay), (mx, my) in zip(prim.resample_closed_ring(square, 16), mid_rev):
            self.assertAlmostEqual(ax, mx, places=6)
            self.assertAlmostEqual(ay, my, places=6)
        with self.assertRaises(ValueError):
            prim.resample_closed_ring([(0.0, 0.0), (1.0, 0.0), (0.0, 0.0)], sample_count=8)
        with self.assertRaises(ValueError):
            prim.resample_closed_ring(square, sample_count=3.5)  # type: ignore[arg-type]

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
            self.assertTrue(res["sample_peak_screening_ok"])
            self.assertEqual(res["measurement_kind"], "sample_peak_dbfs")
            self.assertLessEqual(float(res["sample_peak_dbfs"]), -5.5)

            # Unrounded comparison: amplitude giving ~ -1.496 dBFS rounds to -1.50 but must FAIL <= -1.5.
            edge_amp = round(32768 * (10.0 ** (-1.496 / 20.0)))
            edge_wav = pathlib.Path(tmp) / "edge.wav"
            with wave.open(str(edge_wav), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(struct.pack("<h", edge_amp))
            edge_res = prim.extract_pcm16_wav_peaks(edge_wav, bucket_count=4)
            self.assertEqual(edge_res["sample_peak_dbfs"], -1.5)
            self.assertFalse(edge_res["true_peak_gate_ok"])

            # Empty WAV obeys ceiling_dbtp < -120.0 and symlink WAV is refused.
            empty_wav = pathlib.Path(tmp) / "empty.wav"
            with wave.open(str(empty_wav), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
            self.assertFalse(prim.extract_pcm16_wav_peaks(empty_wav, bucket_count=4, max_true_peak_dbtp=-121.0)["true_peak_gate_ok"])

            # Full-scale -32768 stereo sample stays safe without math domain error.
            fs_wav = pathlib.Path(tmp) / "fs.wav"
            with wave.open(str(fs_wav), "wb") as wf:
                wf.setnchannels(2)
                wf.setsampwidth(2)
                wf.setframerate(sr)
                wf.writeframes(struct.pack("<hh", -32768, 0))
            fs_res = prim.extract_pcm16_wav_peaks(fs_wav, bucket_count=2)
            self.assertEqual(fs_res["sample_peak_dbfs"], 0.0)
            self.assertFalse(fs_res["true_peak_gate_ok"])

            sym_wav = pathlib.Path(tmp) / "sym.wav"
            os.symlink(wav_file, sym_wav)
            with self.assertRaises(ValueError):
                prim.extract_pcm16_wav_peaks(sym_wav, bucket_count=4)

            with self.assertRaises(ValueError):
                prim.extract_pcm16_wav_peaks(wav_file, bucket_count=True)  # type: ignore[arg-type]
            with self.assertRaises(ValueError):
                prim.extract_pcm16_wav_peaks(wav_file, max_true_peak_dbtp=10**400)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
