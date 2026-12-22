#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for Issue #210 (WS-CC-11b): rhythm_ranker, music_cut, and find_hit_sync."""
from __future__ import annotations

import contextlib
import io
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / 'tests') not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / 'tests'))
from overlay_support import overlay_dir_or_repo  # private brand overlay fallback

sys.path.insert(0, str(overlay_dir_or_repo("skills/automatest-bgm-composer/scripts")))
sys.path.insert(0, str(REPO_ROOT / "skills/retro-bgm-sfx/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/motion-sfx-transitions/scripts"))

import find_hit_sync  # noqa: E402
try:
    import music_cut  # noqa: E402
except ModuleNotFoundError:
    music_cut = None
try:
    import rhythm_ranker  # noqa: E402
except ModuleNotFoundError:
    rhythm_ranker = None

SR = 48000


def _click_track(bpm: float, duration_s: float, sr: int = SR, offset_s: float = 0.0) -> np.ndarray:
    n = int(round(duration_s * sr))
    y = np.zeros(n, dtype=np.float64)
    beat_s = 60.0 / bpm
    hit_len = int(0.035 * sr)
    t_hit = np.arange(hit_len, dtype=np.float64) / sr
    # Broadband kick+click so 4 kHz onset and low/mid/high flux bands all see crisp pulses.
    pulse = (
        0.55 * np.sin(2.0 * math.pi * 110.0 * t_hit)
        + 0.30 * np.sin(2.0 * math.pi * 900.0 * t_hit)
        + 0.15 * np.sin(2.0 * math.pi * 3200.0 * t_hit)
    ) * np.exp(-t_hit * 85.0)
    k = 0
    while True:
        t0 = offset_s + k * beat_s
        i0 = int(round(t0 * sr))
        if i0 >= n:
            break
        if i0 >= 0:
            i1 = min(n, i0 + hit_len)
            y[i0:i1] += pulse[: i1 - i0]
        k += 1
    return np.clip(y, -1.0, 1.0)


def _drop_track(bpm: float = 120.0, drop_s: float = 6.0, duration_s: float = 14.0, sr: int = SR) -> np.ndarray:
    n = int(round(duration_s * sr))
    t = np.arange(n, dtype=np.float64) / sr
    y = np.zeros(n, dtype=np.float64)
    # Quiet flat intro (-20 dBFS RMS-ish), then loud drop body (~ -6 dBFS RMS) with strong kick hits.
    intro_mask = t < drop_s
    drop_mask = ~intro_mask
    y[intro_mask] = 0.08 * np.sin(2.0 * math.pi * 220.0 * t[intro_mask])
    y[drop_mask] = 0.60 * np.sin(2.0 * math.pi * 90.0 * t[drop_mask]) + 0.18 * np.sin(2.0 * math.pi * 440.0 * t[drop_mask])
    beat_s = 60.0 / bpm
    hit_len = int(0.05 * sr)
    th = np.arange(hit_len, dtype=np.float64) / sr
    kick = 0.50 * np.sin(2.0 * math.pi * (120.0 * np.exp(-th * 28.0) + 45.0) * th) * np.exp(-th * 35.0)
    bt = drop_s
    while bt < duration_s:
        i0 = int(round(bt * sr))
        i1 = min(n, i0 + hit_len)
        y[i0:i1] += kick[: i1 - i0]
        bt += beat_s
    return np.clip(y, -0.99, 0.99)


def _sfx_hit(sr: int = SR, dur_s: float = 0.18) -> np.ndarray:
    n = int(round(dur_s * sr))
    t = np.arange(n, dtype=np.float64) / sr
    env = np.exp(-t * 26.0)
    sig = 0.7 * np.sin(2.0 * math.pi * (240.0 * np.exp(-t * 18.0) + 120.0) * t) + 0.25 * np.sin(2.0 * math.pi * 2200.0 * t)
    return np.clip(sig * env, -0.95, 0.95)


@unittest.skipIf(rhythm_ranker is None, 'private brand overlay skills/automatest-bgm-composer not available')
class TestRhythmRanker(unittest.TestCase):
    def test_120_bpm_click_track_drift_under_half_beat_over_25s(self) -> None:
        true_bpm = 120.0
        y = _click_track(true_bpm, duration_s=28.0, offset_s=0.12)
        rep = rhythm_ranker.analyze_rhythm(y, sr=SR)

        for key in ("bpm", "bpm_onset_4k_refined", "bpm_flux_refined"):
            est_bpm = float(rep[key])
            drift_beats = abs((est_bpm - true_bpm) / 60.0) * 25.0
            self.assertLess(drift_beats, 0.5, f"{key}={est_bpm} drifted {drift_beats:.4f} beats over 25s")

        # Verify +-1.5% comb refines a deliberately detuned seed (118.8 BPM -> 120.0 BPM).
        onset_env, onset_fps = rhythm_ranker.onset_envelope_4k(y, sr=SR)
        ref_bpm, _, _ = rhythm_ranker.refine_bpm_phase_comb(onset_env, onset_fps, initial_bpm=118.8)
        drift_comb = abs((ref_bpm - true_bpm) / 60.0) * 25.0
        self.assertLess(drift_comb, 0.5, f"comb refined {ref_bpm} drifted {drift_comb:.4f} beats over 25s")

    def test_multiband_flux_handles_wide_range_and_folding(self) -> None:
        y = _click_track(142.0, duration_s=18.0, offset_s=0.05)
        rep = rhythm_ranker.analyze_rhythm(y, sr=SR)
        self.assertGreaterEqual(rep["bpm_onset_4k_raw"], 85.0)
        self.assertLessEqual(rep["bpm_onset_4k_raw"], 170.0)
        self.assertGreaterEqual(rep["bpm_flux_raw"], 65.0)
        self.assertLessEqual(rep["bpm_flux_raw"], 186.0)
        drift_beats = abs((rep["bpm"] - 142.0) / 60.0) * 25.0
        self.assertLess(drift_beats, 0.5, f"bpm={rep['bpm']} drifted {drift_beats:.4f} beats over 25s")

    def test_payoff_lift_ranker_picks_step_up_drop_over_flat_intro(self) -> None:
        y = _drop_track(bpm=120.0, drop_s=6.0, duration_s=14.0)
        ranked = rhythm_ranker.rank_payoff_offsets(
            y,
            SR,
            enter_frame=60,
            fps=30.0,
            bpm=120.0,
            phase_s=0.0,
            top_n=5,
        )
        self.assertGreaterEqual(len(ranked), 1)
        best = ranked[0]
        self.assertAlmostEqual(best["beat_s"], 6.0, delta=0.5)
        self.assertAlmostEqual(best["start_offset_s"], 4.0, delta=0.5)
        self.assertGreater(best["lift_db"], 10.0)

        flat_candidates = [
            r
            for r in rhythm_ranker.rank_payoff_offsets(y, SR, enter_frame=60, fps=30.0, bpm=120.0, phase_s=0.0, top_n=40)
            if abs(r["beat_s"] - 2.5) < 0.26
        ]
        self.assertTrue(flat_candidates)
        self.assertGreater(best["score"], flat_candidates[0]["score"] + 5.0)

        # CLI `fit --enter` smoke check.
        with tempfile.TemporaryDirectory() as td:
            wav = Path(td) / "drop.wav"
            sf.write(str(wav), y.astype(np.float32), SR, subtype="PCM_16")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = rhythm_ranker.main(["fit", str(wav), "--enter", "60", "--fps", "30", "--bpm", "120", "--phase-s", "0", "--json"])
            self.assertEqual(rc, 0)
            rep = json.loads(buf.getvalue())
            self.assertAlmostEqual(rep["candidates"][0]["beat_s"], 6.0, delta=0.5)

    def test_damped_oscillator_and_pressure_bounded_finite(self) -> None:
        dt = 1.0 / 400.0
        step = np.ones(400, dtype=np.float64)
        step[:20] = 0.0
        osc = rhythm_ranker.damped_osc(step, hz=6.5, damping=0.62, dt=dt)
        self.assertTrue(np.all(np.isfinite(osc)))
        self.assertGreaterEqual(float(np.min(osc)), -1e-6)
        # Analytical overshoot for zeta=0.62 is exp(-pi*zeta/sqrt(1-zeta^2)) ~ 0.0837.
        expected_peak = 1.0 + math.exp(-math.pi * 0.62 / math.sqrt(1.0 - 0.62 ** 2))
        self.assertAlmostEqual(float(np.max(osc)), expected_peak, delta=0.02)
        self.assertAlmostEqual(float(osc[-1]), 1.0, delta=0.01)

        # Critical and overdamped branches stay bounded and finite.
        osc_crit = rhythm_ranker.damped_osc(step, hz=6.5, damping=1.0, dt=dt)
        osc_over = rhythm_ranker.damped_osc(step, hz=6.5, damping=1.4, dt=dt)
        self.assertTrue(np.all(np.isfinite(osc_crit)) and float(np.max(osc_crit)) <= 1.001)
        self.assertTrue(np.all(np.isfinite(osc_over)) and float(np.max(osc_over)) <= 1.001)

        # Sub-bass 48 kHz pressure envelope on silence and pulsing 60 Hz tone.
        silent_p, hop_hz = rhythm_ranker.pressure(np.zeros(SR, dtype=np.float64), sr=SR)
        self.assertAlmostEqual(hop_hz, 400.0, delta=1e-6)
        self.assertTrue(np.all(silent_p == 0.0))

        t = np.arange(2 * SR, dtype=np.float64) / SR
        burst = np.where((t >= 0.4) & (t < 0.8), 0.7 * np.sin(2.0 * math.pi * 60.0 * t), 0.0)
        p_env, hop_hz = rhythm_ranker.pressure(burst, sr=SR)
        self.assertGreater(p_env.size, 100)
        self.assertTrue(np.all(np.isfinite(p_env)))
        self.assertGreaterEqual(float(np.min(p_env)), 0.0)
        self.assertLessEqual(float(np.max(p_env)), 1.0)
        osc_audio = rhythm_ranker.damped_osc(p_env, hz=6.5, damping=0.62, dt=1.0 / hop_hz)
        self.assertTrue(np.all(np.isfinite(osc_audio)))
        self.assertLess(float(np.max(osc_audio)), 1.2)


@unittest.skipIf(music_cut is None, 'private brand overlay skills/automatest-bgm-composer not available')
class TestMusicCut(unittest.TestCase):
    def test_28ms_equal_power_downbeat_cut_click_free(self) -> None:
        t = np.arange(8 * SR, dtype=np.float64) / SR
        # Continuous 220 Hz tone stereo bed + 120 BPM clicks starting at 0.0 (downbeats every 2.0 s).
        tone = 0.45 * np.sin(2.0 * math.pi * 220.0 * t)
        stereo = np.stack((tone, tone * 0.9), axis=1)
        out, meta = music_cut.cut_music_equal_power(
            stereo,
            SR,
            target_end_s=4.12,
            bpm=120.0,
            phase_s=0.0,
            beats_per_bar=4,
            tolerance_s=0.35,
            fade_ms=28.0,
        )
        self.assertEqual(out.ndim, 2)
        self.assertEqual(out.shape[1], 2)
        self.assertTrue(meta["is_downbeat"])
        self.assertAlmostEqual(meta["cut_s"], 4.0, delta=0.01)
        self.assertEqual(meta["fade_curve"], "equal_power_cos")
        self.assertEqual(meta["fade_samples"], int(round(0.028 * SR)))
        self.assertEqual(float(np.max(np.abs(out[-1]))), 0.0)

        # Verify equal-power cosine curve shape directly on the tail fade window.
        fade_n = meta["fade_samples"]
        ref_tail = stereo[out.shape[0] - fade_n : out.shape[0], 0]
        actual_tail = out[-fade_n:, 0]
        valid = np.abs(ref_tail) > 0.2
        gain = actual_tail[valid] / ref_tail[valid]
        expected_curve = np.cos(np.linspace(0.0, 0.5 * math.pi, fade_n))
        expected_curve[-1] = 0.0
        self.assertLess(float(np.max(np.abs(gain - expected_curve[valid]))), 1e-6)

        # Tail fades smoothly with zero hard-step click between consecutive final samples.
        max_last_step = float(np.max(np.abs(np.diff(out[-32:, 0]))))
        self.assertLess(max_last_step, 0.02)

    def test_music_cut_fails_closed_when_no_beat_within_tolerance(self) -> None:
        tone = 0.3 * np.sin(2.0 * math.pi * 220.0 * np.arange(4 * SR) / SR)
        with self.assertRaises(ValueError):
            music_cut.cut_music_equal_power(
                tone,
                SR,
                target_end_s=2.25,
                bpm=120.0,
                phase_s=0.0,
                tolerance_s=0.05,
            )


class TestFindHitSync(unittest.TestCase):
    def test_passes_0_frame_and_catches_4_frame_offset(self) -> None:
        fps = 30.0
        expected_frame = 30
        expected_s = expected_frame / fps
        sfx = _sfx_hit(SR)
        rng = np.random.default_rng(7)
        bed = 0.008 * rng.standard_normal(3 * SR)

        # 0-frame aligned render
        aligned = bed.copy()
        i0 = int(round(expected_s * SR))
        aligned[i0 : i0 + sfx.size] += sfx

        # +4-frame delayed render
        delayed = bed.copy()
        i4 = int(round(((expected_frame + 4) / fps) * SR))
        delayed[i4 : i4 + sfx.size] += sfx

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sfx_wav = root / "hit.wav"
            ok_wav = root / "render_ok.wav"
            bad_wav = root / "render_4f.wav"
            silent_wav = root / "render_silent.wav"
            sf.write(str(sfx_wav), sfx.astype(np.float32), SR, subtype="PCM_16")
            sf.write(str(ok_wav), aligned.astype(np.float32), SR, subtype="PCM_16")
            sf.write(str(bad_wav), delayed.astype(np.float32), SR, subtype="PCM_16")
            sf.write(str(silent_wav), bed.astype(np.float32), SR, subtype="PCM_16")

            out_ok = io.StringIO()
            with contextlib.redirect_stdout(out_ok):
                rc_ok = find_hit_sync.main([str(ok_wav), str(sfx_wav), "--frame", "30", "--fps", "30", "--json"])
            self.assertEqual(rc_ok, 0, out_ok.getvalue())
            rep_ok = json.loads(out_ok.getvalue())
            self.assertTrue(rep_ok["ok"])
            self.assertLessEqual(abs(rep_ok["cues"][0]["lag_frames"]), 0.1)
            self.assertGreaterEqual(rep_ok["cues"][0]["mad_z"], 5.0)

            shifted = bed.copy()
            i1 = int(round(((expected_frame + 1) / fps) * SR))
            shifted[i1 : i1 + sfx.size] += sfx
            one_wav = root / "render_1f.wav"
            sf.write(str(one_wav), shifted.astype(np.float32), SR, subtype="PCM_16")
            out_one = io.StringIO()
            with contextlib.redirect_stdout(out_one):
                rc_one = find_hit_sync.main([str(one_wav), str(sfx_wav), "--frame", "30", "--fps", "30", "--json"])
            self.assertEqual(rc_one, 1, out_one.getvalue())
            self.assertFalse(json.loads(out_one.getvalue())["ok"])

            out_bad = io.StringIO()
            with contextlib.redirect_stdout(out_bad):
                rc_bad = find_hit_sync.main([str(bad_wav), str(sfx_wav), "--frame", "30", "--fps", "30", "--json"])
            self.assertEqual(rc_bad, 1, out_bad.getvalue())
            rep_bad = json.loads(out_bad.getvalue())
            self.assertFalse(rep_bad["ok"])
            self.assertAlmostEqual(rep_bad["cues"][0]["lag_frames"], 4.0, delta=0.15)
            self.assertAlmostEqual(rep_bad["cues"][0]["lag_ms"], 133, delta=3)

            out_sil = io.StringIO()
            with contextlib.redirect_stdout(out_sil):
                rc_sil = find_hit_sync.main([str(silent_wav), str(sfx_wav), "--frame", "30", "--fps", "30", "--json"])
            self.assertEqual(rc_sil, 1, out_sil.getvalue())
            self.assertFalse(json.loads(out_sil.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
