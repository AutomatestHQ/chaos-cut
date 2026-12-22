#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for issues #144 & #149: anti-overprocessing/anti-chop voice QA, ungated dereverb tails, and honest telemetry."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/video-qa-gate/scripts"))


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


PVI = _load("pvi_r2", "shared/scripts/podcast_voice_isolator.py")
VQA = _load("voiceqa_r2", "skills/video-qa-gate/scripts/voiceqa.py")
QA_SH = REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"
SR = 48000


def _synth_speech(dur_s: float = 4.0, seed: int = 7) -> np.ndarray:
    """Broadband speech-like pulsed noise+formants (~17 dB crest) + natural low room floor (-62 dBFS)."""
    import scipy.signal as sig

    rng = np.random.default_rng(seed)
    n = int(dur_s * SR)
    sos_bp = sig.butter(3, [180.0, 7200.0], btype="bandpass", fs=SR, output="sos")
    carrier = sig.sosfilt(sos_bp, rng.normal(0.0, 0.25, size=n))
    t = np.arange(n, dtype=np.float64) / SR
    carrier = carrier + 0.08 * np.sin(2 * np.pi * 240 * t) + 0.06 * np.sin(2 * np.pi * 520 * t)
    env = np.zeros(n, dtype=np.float64)
    for start_s in (0.15, 0.85, 1.55, 2.25, 2.95):
        i0 = int(start_s * SR)
        i1 = min(n, int((start_s + 0.45) * SR))
        ln = i1 - i0
        if ln > 2000:
            env[i0:i1] = 0.22 + 0.48 * np.hanning(ln)
            # Short plosive/consonant transient at syllable peak -> realistic ~17 dB speech crest
            mid = i0 + ln // 3
            env[mid : min(i1, mid + 320)] *= 3.0
    room = rng.normal(0.0, 10.0 ** (-62.0 / 20.0), size=n)
    return np.clip(carrier * env + room, -0.95, 0.95).astype(np.float32)


def _add_echo(x: np.ndarray, delays_gains: tuple[tuple[float, float], ...] = ((0.020, 0.42), (0.080, 0.35))) -> np.ndarray:
    y = x.astype(np.float64).copy()
    for d_s, g in delays_gains:
        off = int(round(d_s * SR))
        if off < len(y):
            y[off:] += g * x[:-off]
    peak = float(np.max(np.abs(y)))
    if peak > 0.95:
        y *= 0.95 / peak
    return y.astype(np.float32)


def _write_wav(path: Path, x: np.ndarray) -> None:
    import soundfile as sf

    sf.write(str(path), x, SR, subtype="PCM_24")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class TestAudioOverprocessAndDereverbQA(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="r2-voice-qa-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_synthetic_echo_and_digital_zero_fake_pass_caught_fast(self) -> None:
        dry = _synth_speech(dur_s=4.0)
        echoey = _add_echo(dry)
        gated = echoey.copy()
        win = int(0.010 * SR)
        for i in range(0, len(gated) - win, win):
            rms = float(np.sqrt(np.mean(gated[i : i + win] ** 2)))
            if 20.0 * np.log10(max(rms, 1e-12)) < -32.0:
                gated[i : i + win] = 0.0

        gentle = _add_echo(dry, delays_gains=((0.020, 0.14), (0.080, 0.08)))
        p_echo, p_gated, p_clean = self.d / "echo.wav", self.d / "gated.wav", self.d / "clean.wav"
        _write_wav(p_echo, echoey)
        _write_wav(p_gated, gated)
        _write_wav(p_clean, gentle)

        res = VQA.analyze([str(p_echo), str(p_gated), str(p_clean)])
        self.assertEqual(set(res.keys()), {str(p_echo), str(p_gated), str(p_clean)})

        # Digital-zero hard-gated stem MUST fail digital_zero_crush and tail_wiped_by_gating
        ok_g, reasons_g = VQA.evaluate_studio(res[str(p_echo)], res[str(p_gated)], max_tail_db=0.0, min_snr_db=0.0)
        self.assertFalse(ok_g, (res[str(p_gated)], reasons_g))
        self.assertTrue(any("digital_zero_crush" in r for r in reasons_g), reasons_g)
        self.assertTrue(any("tail_wiped_by_gating" in r or "gap_wiped_by_gating" in r for r in reasons_g), reasons_g)

        # Echoey unchanged stem fails --require-dereverb-improve against itself in 160-1400 Hz & 300-4000 Hz
        ok_e, reasons_e = VQA.evaluate_studio(
            res[str(p_echo)], res[str(p_echo)], max_tail_db=0.0, min_snr_db=0.0, require_dereverb_improve=True
        )
        self.assertFalse(ok_e, reasons_e)
        self.assertTrue(any("dereverb_insufficient" in r for r in reasons_e), reasons_e)

        # Clean gentle dereverb passes anti-overprocessing checks cleanly
        ok_c, reasons_c = VQA.evaluate_studio(res[str(p_echo)], res[str(p_clean)], max_tail_db=0.0, min_snr_db=0.0)
        self.assertTrue(ok_c, reasons_c)

    def test_choppy_modulation_active_dropout_muffling_crest_lra_and_nan(self) -> None:
        import scipy.signal as sig

        raw = _synth_speech(dur_s=4.0, seed=19)
        t = np.arange(len(raw), dtype=np.float64) / SR
        gate_wave = np.where(np.sin(2 * np.pi * 10.0 * t) > 0.15, 1.0, 0.02).astype(np.float32)
        choppy = raw * gate_wave

        sos_lp = sig.butter(4, 1500.0, btype="lowpass", fs=SR, output="sos")
        muffled = sig.sosfiltfilt(sos_lp, raw).astype(np.float32)
        slammed = np.clip(raw * 6.0, -0.35, 0.35).astype(np.float32)

        # Quiet/sparse clip with 10 Hz 12 dB flutter (raw_mod < 1.0 must NOT bypass!)
        quiet_ref = (raw * 0.0005).astype(np.float32)
        quiet_flut = (quiet_ref * np.where(np.sin(2 * np.pi * 10.0 * t) > 0.0, 1.0, 0.2)).astype(np.float32)

        p_raw, p_chop, p_muf, p_slam = self.d / "raw.wav", self.d / "chop.wav", self.d / "muf.wav", self.d / "slam.wav"
        p_qref, p_qflut = self.d / "qref.wav", self.d / "qflut.wav"
        for p, x in ((p_raw, raw), (p_chop, choppy), (p_muf, muffled), (p_slam, slammed), (p_qref, quiet_ref), (p_qflut, quiet_flut)):
            _write_wav(p, x)

        res = VQA.analyze([str(p_raw), str(p_chop), str(p_muf), str(p_slam)])
        res_q = VQA.analyze([str(p_qref), str(p_qflut)])
        self.assertIn(str(p_qflut), res_q)
        ok_ch, r_ch = VQA.evaluate_studio(res[str(p_raw)], res[str(p_chop)], max_tail_db=0.0, min_snr_db=0.0)
        self.assertFalse(ok_ch, r_ch)
        self.assertTrue(any("abrupt_d12_chop" in r or "digital_zero_crush" in r for r in r_ch), r_ch)

        ok_m, r_m = VQA.evaluate_studio(res[str(p_raw)], res[str(p_muf)], max_tail_db=0.0, min_snr_db=0.0)
        self.assertFalse(ok_m, r_m)
        self.assertTrue(any("spectral_muffling_2_4k" in r for r in r_m), r_m)

        ok_s, r_s = VQA.evaluate_studio(res[str(p_raw)], res[str(p_slam)], max_tail_db=0.0, min_snr_db=0.0)
        self.assertFalse(ok_s, r_s)
        self.assertTrue(any("crest_collapse" in r for r in r_s), r_s)

        # Synthetic non-finite / bool metrics and NaN thresholds MUST fail closed
        for bad_label, bad_kw in (
            ("cand_crest_nan", {"cand": dict(res[str(p_raw)], crest_db=float("nan"))}),
            ("cand_tail_nan", {"cand": dict(res[str(p_raw)], offset_tail_db=float("nan"))}),
            ("cand_hf_nan", {"cand": dict(res[str(p_raw)], hf2_4k_vs_mid_db=float("nan"))}),
            ("cand_contrast_nan", {"cand": dict(res[str(p_raw)], active_to_gap_contrast_db=float("nan"))}),
            ("cand_bool", {"cand": dict(res[str(p_raw)], crest_db=True)}),
            ("cand_str", {"cand": dict(res[str(p_raw)], crest_db="bad")}),
            ("base_nan", {"base_metrics": dict(res[str(p_raw)], hf4_8k_vs_mid_db=float("nan"))}),
            ("thresh_nan", {"max_tail_db": float("nan")}),
            ("snr_nan", {"min_snr_db": float("nan")}),
            ("lag_nan", {"max_lag_ms": float("nan")}),
        ):
            ok_b, r_b = VQA.evaluate_studio(
                res[str(p_raw)],
                bad_kw.get("cand", res[str(p_raw)]),
                base_metrics=bad_kw.get("base_metrics"),
                max_tail_db=bad_kw.get("max_tail_db", 0.0),
                min_snr_db=bad_kw.get("min_snr_db", 0.0),
                max_lag_ms=bad_kw.get("max_lag_ms", 15.0),
            )
            self.assertFalse(ok_b, f"{bad_label} unexpectedly passed")
            self.assertTrue(any("non_finite_" in r for r in r_b), (bad_label, r_b))

        # Single-file --check-studio must exit 2 (never self-compare)
        self.assertEqual(VQA.main(["--check-studio", str(p_raw)]), 2)

        # Quiet-raw modulation flutter check (< 1.0 raw floor does not bypass)
        ok_fl, r_fl = VQA.evaluate_studio(
            dict(res[str(p_raw)], mod_6_16hz_power=0.12),
            dict(res[str(p_raw)], mod_6_16hz_power=12.8),
            max_tail_db=0.0, min_snr_db=0.0,
        )
        self.assertFalse(ok_fl)
        self.assertTrue(any("mod_6_16hz_flutter" in r for r in r_fl), r_fl)

        # 16 kHz and 8 kHz audio STFT scale cleanly without NaN (e.g. empty 4-8 kHz band at 8 kHz Nyquist)
        import soundfile as sf
        import warnings

        p16 = self.d / "r16.wav"
        sf.write(str(p16), raw[::3], 16000, subtype="PCM_24")
        res16 = VQA.analyze([str(p16), str(p16)])
        self.assertIn(str(p16), res16)

        p8 = self.d / "r8.wav"
        sf.write(str(p8), raw[::6], 8000, subtype="PCM_24")
        with warnings.catch_warnings():
            warnings.simplefilter("error", RuntimeWarning)
            res8 = VQA.analyze([str(p8), str(p8)])
        self.assertTrue(np.isfinite(res8[str(p8)]["b4_8k_db"]))
        self.assertTrue(np.isfinite(res8[str(p8)]["hf4_8k_vs_mid_db"]))

    def test_honest_telemetry_matrix_loudnorm_silent_and_wpe_require_neural(self) -> None:
        wav_p = self.d / "stem.wav"
        _write_wav(wav_p, _synth_speech(dur_s=1.0))
        real_sha = _sha256(wav_p)

        # Lying telemetry matrix (all fail closed)
        for label, bad_t in (
            ("empty", {}),
            ("missing_sha", {"normalizationType": "linear", "dfnAttenLimDbUsed": 24.0, "stagesExecuted": {}}),
            ("bad_sha", {"normalizationType": "linear", "dfnAttenLimDbUsed": 24.0, "outputSha256": "0" * 64, "stagesExecuted": {}}),
            ("dyn_claims_lin", {"normalizationType": "dynamic", "dfnAttenLimDbUsed": 24.0, "outputSha256": real_sha, "stagesExecuted": {"twoPassLinearLoudnorm192kTruePeak": True}}),
            ("mp1_list", {"normalizationType": "linear", "measuredPass1": ["bad"], "dfnAttenLimDbUsed": 24.0, "outputSha256": real_sha, "stagesExecuted": {}}),
            ("nan_atten", {"normalizationType": "linear", "dfnAttenLimDbUsed": float("nan"), "outputSha256": real_sha, "stagesExecuted": {"deepFilterNet3PostFilterPodcastAttenLim": True}}),
            ("bool_atten", {"normalizationType": "linear", "dfnAttenLimDbUsed": True, "outputSha256": real_sha, "stagesExecuted": {}}),
            ("wpe_missing", {"normalizationType": "linear", "dfnAttenLimDbUsed": 24.0, "inputTrueStereo": True, "outputSha256": real_sha, "stagesExecuted": {}}),
            ("agate_lie", {"normalizationType": "linear", "dfnAttenLimDbUsed": 24.0, "dsp_chain": "agate=threshold=0.025", "dspChainSha256": hashlib.sha256(b"agate=threshold=0.025").hexdigest(), "outputSha256": real_sha, "stagesExecuted": {"agateClampingDisabled": True}}),
            ("dyneq_lie", {"normalizationType": "linear", "dfnAttenLimDbUsed": 24.0, "dsp_chain": "highpass=f=80", "dspChainSha256": hashlib.sha256(b"highpass=f=80").hexdigest(), "outputSha256": real_sha, "stagesExecuted": {"dynamicEqActive": True}}),
            ("dsp_sha_missing", {"normalizationType": "linear", "dfnAttenLimDbUsed": 24.0, "dsp_chain": "highpass=f=80", "outputSha256": real_sha, "stagesExecuted": {}}),
            ("dsp_chain_missing", {"normalizationType": "linear", "dfnAttenLimDbUsed": 24.0, "dspChainSha256": "a" * 64, "outputSha256": real_sha, "stagesExecuted": {}}),
            ("pf_missing_active", {"normalizationType": "linear", "dfnAttenLimDbUsed": 42.0, "outputSha256": real_sha, "stagesExecuted": {"deepFilterNet3PostFilterPodcastAttenLim": True}}),
            ("wpe_stage_lie", {"normalizationType": "linear", "dfnAttenLimDbUsed": 24.0, "inputTrueStereo": True, "wpe_ran_true_stereo": True, "outputSha256": real_sha, "stagesExecuted": {"naraWpeDereverb": False}}),
            ("bool_norm_type", {"normalizationType": True, "dfnAttenLimDbUsed": 24.0, "outputSha256": real_sha, "stagesExecuted": {}}),
            ("missing_applied_norm", {"normalizationType": "linear", "dfnAttenLimDbUsed": 24.0, "outputSha256": real_sha, "stagesExecuted": {"twoPassLinearLoudnorm192kTruePeak": True}}),
            ("mp1_meas_mismatch", {"normalizationType": "linear", "measuredNormalizationType": "linear", "measuredPass1": {"normalization_type": "dynamic"}, "dfnAttenLimDbUsed": 24.0, "outputSha256": real_sha, "stagesExecuted": {}}),
        ):
            errs = VQA.check_telemetry(bad_t, str(wav_p))
            self.assertTrue(errs, f"{label} unexpectedly passed: {bad_t}")

        # --telemetry null / [] / scalar JSON must fail closed (exit 2), never skip checks
        for bad_json_txt in ("null", "[]", '"str"'):
            tj = self.d / "bad_telem.json"
            tj.write_text(bad_json_txt, encoding="utf-8")
            self.assertEqual(VQA.main(["--check-studio", "--telemetry", str(tj), str(wav_p), str(wav_p)]), 2)

        honest_telem = {
            "normalizationType": "linear",
            "appliedNormalizationMode": "linear",
            "measuredNormalizationType": "linear",
            "dfnAttenLimDbUsed": 24.0,
            "inputTrueStereo": True,
            "wpe_ran_true_stereo": True,
            "outputSha256": real_sha,
            "stagesExecuted": {
                "naraWpeDereverb": True,
                "twoPassLinearLoudnorm192kTruePeak": True,
                "deepFilterNet3Active": True,
                "deepFilterNet3PostFilterPodcastAttenLim": False,
            },
        }
        self.assertEqual(VQA.check_telemetry(honest_telem, str(wav_p)), [])

        # Silent/-inf/NaN/missing-keys loudnorm MUST NOT apply +24 dB gain boost or crash with KeyError
        fake_p1 = mock.MagicMock(stderr='{"input_i": "-inf", "input_tp": "-inf", "input_lra": "0.0", "normalization_type": "dynamic"}')
        fake_p2 = mock.MagicMock(stderr="")
        out_ln = self.d / "ln_sil.wav"
        with mock.patch.object(PVI.subprocess, "run", side_effect=[fake_p1, fake_p2]) as sp_run:
            ln_rep = PVI.two_pass_loudnorm_vocal(wav_p, out_ln)
        self.assertEqual(ln_rep["appliedNormalizationMode"], "passthrough_silent")
        self.assertIn("volume=0.00dB", " ".join(sp_run.call_args_list[1].args[0]))

        # Pass-1 claims linear, Pass-2 omits JSON with est_lim_drive_db > 0 -> must flip to dynamic
        p1_lin_drive = mock.MagicMock(stderr='{"input_i": "-20.0", "input_tp": "-1.0", "input_lra": "5.0", "input_thresh": "-30.0", "target_offset": "0.0", "normalization_type": "linear"}')
        with mock.patch.object(PVI.subprocess, "run", side_effect=[p1_lin_drive, mock.MagicMock(stderr="")]):
            ln_drv = PVI.two_pass_loudnorm_vocal(wav_p, out_ln, target_i=-14.0, target_tp=-1.5)
        self.assertEqual(ln_drv["appliedNormalizationMode"], "dynamic")
        self.assertEqual(ln_drv["normalizationType"], "dynamic")

        # Pass-2 explicitly reports dynamic -> normalizationType must report dynamic
        p2_dyn_json = mock.MagicMock(stderr='{"input_i": "-20.0", "normalization_type": "dynamic"}')
        with mock.patch.object(PVI.subprocess, "run", side_effect=[p1_lin_drive, p2_dyn_json]):
            ln_p2d = PVI.two_pass_loudnorm_vocal(wav_p, out_ln, target_i=-14.0, target_tp=-1.5)
        self.assertEqual(ln_p2d["appliedNormalizationMode"], "dynamic")
        self.assertEqual(ln_p2d["normalizationType"], "dynamic")

        # Missing input_tp in volume_gain branch must not invent fake limiter drive
        p1_no_tp = mock.MagicMock(stderr='{"input_i": "-20.0", "input_lra": "0.5", "normalization_type": "dynamic"}')
        with mock.patch.object(PVI.subprocess, "run", side_effect=[p1_no_tp, mock.MagicMock(stderr="")]):
            ln_notp = PVI.two_pass_loudnorm_vocal(wav_p, out_ln, target_i=-14.0, target_tp=-1.5)
        self.assertEqual(ln_notp["estimatedLimiterDriveDb"], 0.0)

        # Confirm studio_dereverb=True keeps WPE OFF by default on true stereo (#162 locked 02b winner B: v1_locked_nowpe),
        # and raises loudly on true-stereo WPE failure when use_wpe=True under --require-neural.
        import soundfile as sf

        stereo_p = self.d / "stereo.wav"
        t = np.arange(SR // 2, dtype=np.float32) / SR
        sf.write(str(stereo_p), np.stack([np.sin(2 * np.pi * 220 * t), np.cos(2 * np.pi * 220 * t)], axis=1), SR)
        with mock.patch.object(PVI, "stage3_deepfilternet3_pf", return_value=(False, "unavailable")):
            rep_def = PVI.master_podcast_voice_from_media(
                stereo_p, self.d / "out_st_def.wav", self.d / "work_st_def", require_neural=False, studio_dereverb=True
            )
        self.assertFalse(rep_def["wpe_ran_true_stereo"])
        self.assertEqual(rep_def["wpeSkipReason"], "not_requested_opt_in")
        with mock.patch.dict(sys.modules, {"nara_wpe": None, "nara_wpe.utils": None, "nara_wpe.wpe": None}):
            with self.assertRaisesRegex(RuntimeError, "True-stereo NARA-WPE required"):
                PVI.master_podcast_voice_from_media(
                    stereo_p, self.d / "out_st.wav", self.d / "work_st", require_neural=True, use_wpe=True, studio_dereverb=True
                )

        # Confirm ImportError after WPE succeeds resets wpe_used/spectral_dereverb_used/mf2_used honestly
        def _fake_wpe(w):
            return w, True, ""

        with mock.patch.object(PVI, "_run_stage1_nara_wpe_48k", side_effect=_fake_wpe):
            with mock.patch.object(PVI, "stage1b_spectral_dereverb_48k", side_effect=ImportError("no scipy")):
                with mock.patch.object(PVI, "stage3_deepfilternet3_pf", return_value=(False, "unavailable")):
                    tj_pvi = self.d / "pvi_telem.json"
                    out_pvi = self.d / "out_pvi.wav"
                    rep = PVI.master_podcast_voice_from_media(
                        stereo_p, out_pvi, self.d / "work_imp", require_neural=False, use_wpe=True, studio_dereverb=True, telemetry_json=tj_pvi
                    )
        self.assertFalse(rep["wpe_ran_true_stereo"])
        self.assertFalse(rep["stagesExecuted"]["naraWpeDereverb"])
        self.assertFalse(rep["stagesExecuted"]["spectralLateReverbSuppressor"])
        self.assertIn("dsp_chain", rep)
        self.assertEqual(VQA.check_telemetry(json.loads(tj_pvi.read_text(encoding="utf-8")), str(out_pvi), allow_no_wpe=True), [])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_qa_gate_short_voice_requirements_and_clean_stem_does_not_trip_bgm(self) -> None:
        vid = self.d / "clip.mp4"
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=black:s=1080x1920:r=30:d=2",
                "-f", "lavfi", "-i", "sine=f=220:d=2",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                "-c:a", "aac", "-ar", "48000", "-shortest", str(vid),
            ],
            check=True,
        )
        # Missing VOICE_RAW fails studio_voice_qa in short profile
        r = subprocess.run(
            ["bash", str(QA_SH), str(vid)],
            capture_output=True, text=True,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "QA_PROFILE": "short", "VP_PYTHON": sys.executable},
        )
        self.assertIn("FAIL studio_voice_qa (not checked: VOICE_RAW is required for QA_PROFILE=short)", r.stdout, r.stdout + r.stderr)
        self.assertNotEqual(r.returncode, 0)

        # VOICE_RAW + VOICE_CLEAN_STEM with unset MUSIC_STEM must NOT fail bgm_under_voice!
        vraw = self.d / "vraw.wav"
        vclean = self.d / "vclean.wav"
        raw_sig = _synth_speech(dur_s=2.0)
        _write_wav(vraw, raw_sig)
        _write_wav(vclean, _add_echo(raw_sig, delays_gains=((0.020, 0.05),)))
        r2 = subprocess.run(
            ["bash", str(QA_SH), str(vid)],
            capture_output=True, text=True,
            env={
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "QA_PROFILE": "short",
                "VP_PYTHON": sys.executable,
                "VOICE_RAW": str(vraw),
                "VOICE_CLEAN_STEM": str(vclean),
            },
        )
        self.assertIn("FAIL bgm_under_voice", r2.stdout, r2.stdout + r2.stderr)

        # End-to-end non-studio voice_chain.sh --telemetry-json on true-stereo WAV emits dsp_chain + true inputTrueStereo + valid SHA
        import soundfile as sf

        st_raw = self.d / "st_raw.wav"
        st_out = self.d / "st_out.wav"
        st_tj = self.d / "st_telem.json"
        left = _synth_speech(dur_s=1.0, seed=11)
        right = np.roll(left, 17)
        sf.write(str(st_raw), np.stack([left, right], axis=1), SR, subtype="PCM_24")
        vc_sh = REPO_ROOT / "skills/voice-cleanup-loudness/scripts/voice_chain.sh"
        vc_env = {
            **os.environ,
            "VIDEO_AI_PYTHON": sys.executable,
            "DEREVERB": "0",
            "DFN": "0",
            "POLISH": "1",
        }
        r_vc = subprocess.run(
            ["bash", str(vc_sh), "--telemetry-json", str(st_tj), "--", str(st_raw), str(st_out), "0"],
            capture_output=True, text=True, env=vc_env,
        )
        self.assertEqual(r_vc.returncode, 0, r_vc.stdout + r_vc.stderr)
        st_data = json.loads(st_tj.read_text(encoding="utf-8"))
        self.assertTrue(st_data["inputTrueStereo"])
        self.assertFalse(st_data["zeroEchoStudioChain"])
        self.assertFalse(st_data["stagesExecuted"]["ffmpegStudioDereverbChain"])
        self.assertIn("agate=", st_data["dsp_chain"])
        self.assertEqual(VQA.check_telemetry(st_data, str(st_out)), [])

        # Check render_short.sh only auto-exports voice_telemetry.json with voice_clean_14lufs.wav
        rs_txt = (REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        self.assertIn("VOICE_CLEAN_STEM", rs_txt)
        self.assertNotIn('elif [ -f "$REMOTION_DIR/public/audio/voice_edit.wav" ]; then export VOICE_STEM=', rs_txt)
        edit_branch = rs_txt.split('elif [ -f "$EP_ROOT/work/voice_edit_raw.wav" ]', 1)[1].split("fi", 1)[0]
        self.assertNotIn("VOICE_TELEMETRY_JSON", edit_branch)

        # True-stereo --studio runs keep WPE off by default (#162 02b); both DAG and qa_gate must pass --allow-no-wpe
        qa_txt = QA_SH.read_text(encoding="utf-8")
        dag_txt = (REPO_ROOT / "shared/scripts/episode_dag_runner.py").read_text(encoding="utf-8")
        self.assertIn("--allow-no-wpe", qa_txt)
        self.assertEqual(qa_txt.count("--allow-no-wpe"), 2)
        self.assertIn('"--allow-no-wpe"', dag_txt)
        self.assertEqual(
            VQA.check_telemetry(
                {
                    "normalizationType": "linear",
                    "appliedNormalizationMode": "linear",
                    "measuredNormalizationType": "linear",
                    "zeroEchoStudioChain": True,
                    "dfnAttenLimDbUsed": 24.0,
                    "inputTrueStereo": True,
                    "wpe_ran_true_stereo": False,
                    "wpeSkipReason": "not_requested_opt_in",
                    "outputSha256": _sha256(st_out),
                    "stagesExecuted": {"naraWpeDereverb": False, "deepFilterNet3Active": True, "twoPassLinearLoudnorm192kTruePeak": True},
                },
                str(st_out),
                allow_no_wpe=True,
            ),
            [],
        )

    def test_studio_require_neural_demands_both_mf2_and_dfn3(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pvi-both-neural-") as td:
            root = Path(td)
            raw_wav = root / "raw.wav"
            out_wav = root / "out.wav"
            import soundfile as sf
            sf.write(str(raw_wav), _synth_speech(1.0), SR, subtype="PCM_24")

            # Case 1: MossFormer2 succeeds, DeepFilterNet3 unavailable -> must fail loudly
            with mock.patch.object(PVI, "stage2_mossformer2_chunked", return_value=(_synth_speech(1.0), True)), \
                 mock.patch.object(PVI, "stage3_deepfilternet3_pf", return_value=(False, "unavailable")):
                with self.assertRaisesRegex(RuntimeError, "BOTH MossFormer2_SE_48K and DeepFilterNet3"):
                    PVI.master_podcast_voice_from_media(raw_wav, out_wav, root / "w1", require_neural=True, studio_dereverb=True)

            # Case 2: MossFormer2 unavailable, DeepFilterNet3 succeeds -> must fail loudly
            def _fake_df3(src_p, dst_p, atten_db=24.0):
                shutil.copyfile(src_p, dst_p)
                return True, "mock"

            with mock.patch.object(PVI, "stage2_mossformer2_chunked", return_value=(_synth_speech(1.0), False)), \
                 mock.patch.object(PVI, "stage3_deepfilternet3_pf", side_effect=_fake_df3):
                with self.assertRaisesRegex(RuntimeError, "missing: MossFormer2_SE_48K"):
                    PVI.master_podcast_voice_from_media(raw_wav, out_wav, root / "w2", require_neural=True, studio_dereverb=True)

            # Case 3: Both missing -> both model names reported
            with mock.patch.object(PVI, "stage2_mossformer2_chunked", return_value=(_synth_speech(1.0), False)), \
                 mock.patch.object(PVI, "stage3_deepfilternet3_pf", return_value=(False, "unavailable")):
                with self.assertRaisesRegex(RuntimeError, "missing: MossFormer2_SE_48K, DeepFilterNet3"):
                    PVI.master_podcast_voice_from_media(raw_wav, out_wav, root / "w3", require_neural=True, studio_dereverb=True)

    def test_alignment_error_surfaced_in_stderr_and_telemetry(self) -> None:
        import io
        import contextlib
        import soundfile as sf
        with tempfile.TemporaryDirectory(prefix="pvi-align-err-") as td:
            root = Path(td)
            raw_wav = root / "raw.wav"
            out_wav = root / "out.wav"
            telem_json = root / "telem.json"
            sf.write(str(raw_wav), _synth_speech(1.0), SR, subtype="PCM_24")
            err_buf = io.StringIO()
            with mock.patch.object(PVI, "stage2_mossformer2_chunked", return_value=(_synth_speech(1.0), False)), \
                 mock.patch.object(PVI, "stage3_deepfilternet3_pf", return_value=(False, "unavailable")), \
                 mock.patch.object(PVI, "align_output_to_reference", side_effect=RuntimeError("xcorr boom")), \
                 contextlib.redirect_stderr(err_buf):
                rep = PVI.master_podcast_voice_from_media(
                    raw_wav, out_wav, root / "w", require_neural=False, studio_dereverb=True, telemetry_json=telem_json
                )
            self.assertIn("align_output_to_reference failed: RuntimeError: xcorr boom", err_buf.getvalue())
            self.assertEqual(rep["lagSamplesCorrected"], 0)
            self.assertIn("RuntimeError: xcorr boom", rep["alignmentError"])
            saved = json.loads(telem_json.read_text(encoding="utf-8"))
            self.assertIn("xcorr boom", saved["alignmentError"])

    def test_voice_chain_non_studio_guards_require_neural_and_88_12_comment(self) -> None:
        vc = REPO_ROOT / "skills/voice-cleanup-loudness/scripts/voice_chain.sh"
        vc_txt = vc.read_text(encoding="utf-8")
        self.assertIn("88/12 high-passed wet/dry naturalness blend", vc_txt)
        self.assertNotIn("85/15", vc_txt)
        self.assertIn('REQUIRE_NEURAL=1 with DFN=1 requires deep-filter or dfn_denoise.py', vc_txt)
        self.assertIn('RAW_P10_DB measurement failed', vc_txt)
        with tempfile.TemporaryDirectory(prefix="vc-req-neural-") as td:
            root = Path(td)
            raw_wav = root / "raw.wav"
            out_wav = root / "out.wav"
            import soundfile as sf
            sf.write(str(raw_wav), _synth_speech(0.8), SR, subtype="PCM_24")
            empty_bin = root / "empty_bin"
            empty_bin.mkdir()
            env = {
                **os.environ,
                "VIDEO_AI_PYTHON": sys.executable,
                "VP_BIN_DIR": str(empty_bin),
                "ENDUB_DFN_PYTHON": "/nonexistent/dfn/python",
                "DFN": "1",
                "REQUIRE_NEURAL": "1",
                "CHAOSCUT_ALLOW_CPU_TESTS": "1",  # explicit REQUIRE_NEURAL=1 must still fail closed!
                "PATH": "/usr/bin:/bin",
            }
            proc = subprocess.run(
                ["bash", str(vc), str(raw_wav), str(out_wav), "0"],
                capture_output=True, text=True, env=env, timeout=60,
            )
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("refusing silent passthrough", proc.stderr)


    def test_calibrated_studio_voice_qa_accepts_02b_winner_and_rejects_regressions(self) -> None:
        ab_path = REPO_ROOT / "docs/setup/ab-records/audio-wpe-02b-2026-12-19.json"
        ab = json.loads(ab_path.read_text(encoding="utf-8"))
        m = ab["metrics"]
        # Synthetic defaults for fields omitted from the 02b summary table (snr_p90_p10_db, crest_db, isolated-stem
        # stem_lra_lu, mid_300_1k_db, b2_4k_db, b4_8k_db) — explicitly tracked for full-JSON capture in #167 I4.
        def _row(src: dict, **extra) -> dict:
            return {
                "snr_proxy_db": src["snr_proxy_db"],
                "snr_p90_p10_db": src["snr_proxy_db"],
                "offset_tail_db": src["offset_tail_db"],
                "offset_tail_160_1400hz_db": src["offset_tail_160_1400hz_db"],
                "offset_tail_300_4000hz_db": src["offset_tail_300_4000hz_db"],
                "active_to_gap_contrast_db": src["active_to_gap_contrast_db"],
                "frac_lt_neg85_pct": src["frac_lt_neg85_pct"],
                "frac_lt_neg120_pct": src["frac_lt_neg120_pct"],
                "active_drop15_pct": src["active_drop15_pct"],
                "soft_median_delta_db": src["soft_median_delta_db"],
                "mod_6_16hz_power": src["mod_6_16hz_power"],
                "d12_per_min": src["d12_per_min"],
                "crest_db": 17.0,
                "stem_lra_lu": 1.9,
                "lag_ms_vs_ref": abs(src["lag_samples"]) * 1000.0 / SR,
                "mid_300_1k_db": -25.0,
                "b2_4k_db": -35.0,
                "b4_8k_db": -38.0,
                "hf2_4k_vs_mid_db": src["hf2_4k_vs_mid_db"],
                "hf4_8k_vs_mid_db": src["hf4_8k_vs_mid_db"],
                **extra,
            }
        ref = _row(m["raw_baseline"], stem_lra_lu=4.0)
        b_trim = _row(m["candidate_v1_locked_nowpe_trimmed"])
        b_full = _row(m["candidate_v1_locked_nowpe_full"])
        a_trim = _row(m["incumbent_v1_plus_wpe_gentle_trimmed"])
        ok_bt, r_bt = VQA.evaluate_studio(ref, b_trim)
        ok_bf, r_bf = VQA.evaluate_studio(ref, b_full)
        self.assertTrue(ok_bt, r_bt)
        self.assertTrue(ok_bf, r_bf)
        # Option A fails max_tail_db (+3.7 > 3.0) and lag (29.81 ms > 15.0 ms)
        ok_a, r_a = VQA.evaluate_studio(ref, a_trim)
        self.assertFalse(ok_a)
        self.assertTrue(any("offset_tail_db" in x for x in r_a), r_a)
        self.assertTrue(any("lag " in x for x in r_a), r_a)
        # Raw fails min_snr_db (31.7 < 38.0) when both SNR proxies are below threshold
        ok_raw, r_raw = VQA.evaluate_studio(ref, ref)
        self.assertFalse(ok_raw)
        self.assertTrue(any("snr " in x for x in r_raw), r_raw)
        # Severe v2 digital-zero gating (72.1%) still fails decisively
        ok_v2, r_v2 = VQA.evaluate_studio(ref, dict(b_trim, frac_lt_neg85_pct=72.1, frac_lt_neg120_pct=40.0))
        self.assertFalse(ok_v2)
        self.assertTrue(any("digital_zero_crush" in x for x in r_v2), r_v2)
        # Single-variable exact-pass & fail boundary checks for calibrated limits (18.0, 17.0, 1.5)
        self.assertEqual(VQA.evaluate_studio(ref, dict(b_trim, frac_lt_neg85_pct=0.74 + 18.0, frac_lt_neg120_pct=0.72 + 10.0)), (True, []))
        ok_n85, r_n85 = VQA.evaluate_studio(ref, dict(b_trim, frac_lt_neg85_pct=0.74 + 18.1, frac_lt_neg120_pct=0.72 + 10.0))
        self.assertFalse(ok_n85)
        self.assertEqual(len(r_n85), 1, r_n85)
        self.assertIn("<-85 dBFS excess", r_n85[0])
        self.assertEqual(VQA.evaluate_studio(ref, dict(b_trim, frac_lt_neg85_pct=0.74 + 10.0, frac_lt_neg120_pct=0.72 + 17.0)), (True, []))
        ok_n120, r_n120 = VQA.evaluate_studio(ref, dict(b_trim, frac_lt_neg85_pct=0.74 + 10.0, frac_lt_neg120_pct=0.72 + 17.1))
        self.assertFalse(ok_n120)
        self.assertEqual(len(r_n120), 1, r_n120)
        self.assertIn("<-120 dBFS excess", r_n120[0])
        self.assertEqual(VQA.evaluate_studio(ref, dict(b_trim, stem_lra_lu=1.5)), (True, []))
        ok_lra, r_lra = VQA.evaluate_studio(ref, dict(b_trim, stem_lra_lu=1.4))
        self.assertFalse(ok_lra)
        self.assertEqual(len(r_lra), 1, r_lra)
        self.assertIn("lra_collapse", r_lra[0])


if __name__ == "__main__":
    unittest.main()
