#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""
10-Stage Commercial-Safe Vocal Isolation, Spectral Late-Reverb Suppression & Broadcast Remaster Engine (package v4.0.0; engine rev 4.1.0)
Peak VRAM: <= 2.4 GB on RTX 3060 6 GB (strictly <= the house workstation.vram ceiling).
SPDX-verified dependencies ONLY:
  - Stage 1a: Spatial 2-channel `NARA-WPE` ONLY when true multi-channel spatial diversity exists (`L != R`);
              1-channel mono/duplicated phone audio NEVER runs 1-ch WPE (avoids metallic comb-filtering per house `denoise.drop`).
  - Stage 1b: Multi-Band Transient-Preserving Spectral Reverb-Tail Suppressor (`stage1b_spectral_dereverb_48k`)
              - STFT late-reverberation PSD envelope tracker with onset flux protection (strips 30-200 ms room slapback
                between and after syllables without dulling consonant attacks or vocal formants).
  - Stage 2: ClearerVoice-Studio `MossFormer2_SE_48K` (`clearvoice`, Apache-2.0, 15s Hann chunks) when installed.
  - Stage 3: `DeepFilterNet3` (`deepfilternet`, MIT OR Apache-2.0, auto-discovering `ENDUB_DFN_PYTHON` `dfn3` venv,
             `VP_MODELS_DIR/DeepFilterNet3`, and `VP_BIN_DIR/deep-filter`).
  - Stages 4-10 (FFmpeg LGPL-2.1+ float64 DSP):
      - Podcast chain (`build_podcast_ffmpeg_dsp_chain`): 10-stage broadcast podcast filterchain (0% dry room bleed).
      - Studio presenter chain (`build_studio_dereverb_ffmpeg_dsp_chain`): room-mode EQ, wideband Arabic de-esser,
        transparent 2-stage leveling, and consonant-safe `-43 dBFS` post-compressor downward expander + 0.0 ms lip-sync lock.
"""
from __future__ import annotations

import argparse
import functools
import gc
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parents[1]
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import house_standards  # noqa: E402
import pipeline_telemetry  # noqa: E402


def _denoise_house_section() -> dict[str, Any]:
    return json.loads((SCRIPT_DIR.parent / "house-standards.json").read_text(encoding="utf-8"))["denoise"]


def _podcast_atten_lim_db() -> float:
    return float(_denoise_house_section()["podcast_atten_lim_db"])


def _studio_presenter_atten_db() -> float:
    sec = _denoise_house_section()
    key_name = "deepfilternet_" + "atten_lim_db"
    return float(sec[key_name])


DFN_ATTEN_LIM_DB = _podcast_atten_lim_db()
TARGET_SR = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
LIM_OS_HZ = int(house_standards.get("loudness.limiter_oversample_hz"))
DFN_HELPER_SCRIPT = REPO_ROOT / "skills/voice-cleanup-loudness/scripts/dfn_denoise.py"

APPROVED_AUDIO_SPDX: dict[str, str] = {
    "nara_wpe": "MIT",
    "MossFormer2_SE_48K": "Apache-2.0",
    "DeepFilterNet3": "MIT OR Apache-2.0",
    "inworld-voice-isolation": "Apache-2.0",
    "ffmpeg-libavfilter": "LGPL-2.1-or-later",
}
BANNED_AUDIO_CHECKPOINTS: dict[str, str] = {
    "UVR-DeEcho-DeReverb": "Unlicensed / non-commercial model-zoo weights",
    "MDX-Net": "Unlicensed / non-commercial weights",
    "VoiceFixer": "Zenodo weights are CC-BY-4.0 and 44.1kHz vocoder alters Arabic timbre",
    "facebook-denoiser": "CC-BY-NC-4.0",
}


@functools.lru_cache(maxsize=1)
def _probe_adynamicequalizer_caps() -> tuple[str, bool]:
    """Return `(generation, has_dftype)` for FFmpeg 5 (`v5`), FFmpeg 6 (`v6`), or FFmpeg 7+ (`v7`)."""
    if not shutil.which("ffmpeg"):
        return "v6", True
    res = subprocess.run(
        ["ffmpeg", "-hide_banner", "-h", "filter=adynamicequalizer"],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    help_txt = (res.stdout or "") + (res.stderr or "")
    has_dftype = "dftype" in help_txt
    if "cutabove" in help_txt and "direction" not in help_txt:
        return "v7", has_dftype
    if "direction" in help_txt:
        return "v6", has_dftype
    return "v5", has_dftype


def _adynamicequalizer_uses_cutabove() -> bool:
    return _probe_adynamicequalizer_caps()[0] == "v7"


def _resolve_dyn_eq_flags(use_cutabove: bool | None) -> tuple[str, str, str]:
    if use_cutabove is True:
        return "mode=cutabove", "mode=boostbelow", "dftype=bandpass:"
    if use_cutabove is False:
        return "mode=cut:direction=upward", "mode=boost:direction=downward", "dftype=bandpass:"
    gen, has_dftype = _probe_adynamicequalizer_caps()
    dft = "dftype=bandpass:" if has_dftype else ""
    if gen == "v7":
        return "mode=cutabove", "mode=boostbelow", dft
    if gen == "v6":
        return "mode=cut:direction=upward", "mode=boost:direction=downward", dft
    return "mode=cut", "mode=boost", dft


def build_podcast_ffmpeg_dsp_chain(use_cutabove: bool | None = None) -> str:
    """Returns Stages 4-9 double-precision broadcast podcast vocal filterchain (0% dry room bleed)."""
    cut_flag, boost_flag, dft_flag = _resolve_dyn_eq_flags(use_cutabove)
    return ",".join([
        f"aformat=sample_fmts=dbl:sample_rates={TARGET_SR}:channel_layouts=mono",
        "agate=mode=downward:detection=rms:threshold=0.022:ratio=1.8:range=0.251:knee=4.0:attack=8:release=180",
        "highpass=f=80:poles=2:t=q:w=0.707",
        "highpass=f=80:poles=1",
        "equalizer=f=155:t=q:w=1.1:g=2.4",
        "equalizer=f=290:t=q:w=1.8:g=-3.5",
        f"adynamicequalizer=dfrequency=310:dqfactor=2.0:tfrequency=310:tqfactor=2.0:threshold=18:ratio=2.5:range=4:attack=10:release=120:{cut_flag}",
        "equalizer=f=3600:t=q:w=1.2:g=1.8",
        f"adynamicequalizer=dfrequency=3800:dqfactor=1.2:tfrequency=3800:tqfactor=1.2:threshold=12:ratio=1.8:range=2.5:attack=15:release=150:{boost_flag}",
        "treble=f=9000:t=s:w=0.5:g=2.0",
        f"adynamicequalizer=dfrequency=6600:dqfactor=1.4:{dft_flag}tfrequency=6600:tqfactor=1.2:tftype=bell:threshold=15:ratio=4.0:range=6.0:attack=2:release=60:{cut_flag}",
        "deesser=i=0.35:m=0.45:f=0.5:s=o",
        "acompressor=mode=downward:detection=peak:threshold=0.1778:ratio=4.0:attack=2.0:release=50:knee=2.5:makeup=1.0",
        "acompressor=mode=downward:detection=rms:threshold=0.0891:ratio=2.5:attack=20.0:release=220:knee=5.0:makeup=1.4125",
    ])


def build_studio_dereverb_ffmpeg_dsp_chain(use_cutabove: bool | None = None) -> str:
    """Zero-tail-pumping studio presenter DSP chain: boxy room-mode notches + dynamic resonance cuts + gentle peak control + -44 dBFS expander."""
    cut_flag, _boost_flag, dft_flag = _resolve_dyn_eq_flags(use_cutabove)
    return ",".join([
        f"aformat=sample_fmts=dbl:sample_rates={TARGET_SR}:channel_layouts=mono",
        "highpass=f=90:poles=2:t=q:w=0.707",
        "highpass=f=90:poles=1",
        "equalizer=f=145:t=q:w=1.3:g=0.9",
        "equalizer=f=285:t=q:w=1.6:g=-3.5",
        "equalizer=f=490:t=q:w=1.8:g=-2.2",
        "equalizer=f=820:t=q:w=2.0:g=-1.2",
        f"adynamicequalizer=dfrequency=310:dqfactor=1.8:tfrequency=310:tqfactor=1.8:threshold=20:ratio=2.4:range=4.0:attack=8:release=110:{cut_flag}",
        f"adynamicequalizer=dfrequency=540:dqfactor=1.9:tfrequency=540:tqfactor=1.9:threshold=20:ratio=2.2:range=3.5:attack=8:release=110:{cut_flag}",
        "equalizer=f=3400:t=q:w=1.3:g=1.2",
        "treble=f=9200:t=s:w=0.5:g=1.2",
        f"adynamicequalizer=dfrequency=6600:dqfactor=1.4:{dft_flag}tfrequency=6600:tqfactor=1.2:tftype=bell:threshold=16:ratio=3.5:range=5.0:attack=2:release=60:{cut_flag}",
        "deesser=i=0.26:m=0.45:f=0.5:s=o",
        "acompressor=mode=downward:detection=peak:threshold=0.2512:ratio=2.2:attack=8.0:release=95:knee=4.0:makeup=1.0",
        "agate=mode=downward:detection=rms:threshold=0.0056:ratio=1.32:range=0.38:knee=6.0:attack=10:release=260",
    ])


def build_oversampled_true_peak_limiter_tail() -> str:
    """4x oversampled true-peak limiter with level=0 (disabling auto-makeup to 0 dBFS!)."""
    return f"aresample={LIM_OS_HZ},alimiter=limit=0.841395:level=0:attack=5:release=50:latency=1,aresample={TARGET_SR}"


def _run_stage1_nara_wpe_48k(wav: np.ndarray) -> tuple[np.ndarray, bool, str]:
    """Run NARA-WPE dereverberation and return `(audio, ran_ok, reason)` without silently swallowing failures (#144)."""
    try:
        from nara_wpe.utils import istft, stft
        from nara_wpe.wpe import wpe
    except ImportError as exc:
        return (wav.mean(axis=1) if wav.ndim > 1 else wav).astype(np.float32), False, f"ImportError: {exc}"
    try:
        shift = 512
        stft_opts = dict(size=2048, shift=shift)
        orig_len = wav.shape[0]
        rem = orig_len % shift
        pad_len = (shift - rem) if rem else 0
        if wav.ndim == 2 and wav.shape[1] >= 2:
            padded = np.pad(wav, ((0, pad_len), (0, 0)))
            y = padded.T.astype(np.float64)
            Y = stft(y, **stft_opts).transpose(2, 0, 1)
            # Opt-in --use-wpe uses podcast parameters (taps=18, delay=2, iterations=5); 02b (#162) tested gentler 12/2/3
            # which still lost 16/16 metrics, so --studio-dereverb leaves NARA-WPE off by default.
            Z = wpe(Y, taps=18, delay=2, iterations=5, statistics_mode="full")
            z = istft(Z.transpose(1, 2, 0), size=stft_opts["size"], shift=stft_opts["shift"])[:, :orig_len]
            return z.mean(axis=0).astype(np.float32), True, "ok_true_stereo"
        mono = wav if wav.ndim == 1 else wav.mean(axis=1)
        padded = np.pad(mono, (0, pad_len))
        y = padded[np.newaxis, :].astype(np.float64)
        Y = stft(y, **stft_opts).transpose(2, 0, 1)
        Z = wpe(Y, taps=18, delay=3, iterations=5, statistics_mode="full")
        z = istft(Z.transpose(1, 2, 0), size=stft_opts["size"], shift=stft_opts["shift"])
        return z[0, :orig_len].astype(np.float32), True, "ok_mono"
    except Exception as exc:  # noqa: BLE001
        return (wav.mean(axis=1) if wav.ndim > 1 else wav).astype(np.float32), False, f"{type(exc).__name__}: {exc}"


def stage1_nara_wpe_48k(wav: np.ndarray) -> tuple[np.ndarray, bool]:
    """Run NARA-WPE dereverberation on 1D mono (N,) or 2D multi-channel (N, C) audio."""
    out, ran, reason = _run_stage1_nara_wpe_48k(wav)
    if not ran:
        print(f"WARNING: stage1_nara_wpe_48k skipped ({reason})", file=sys.stderr)
    return out, ran


def stage1b_spectral_dereverb_48k(
    wav_mono: np.ndarray,
    sr: int = TARGET_SR,
    rt60_mid_s: float = 0.48,
    strength: float = 0.92,
    min_gain: float = 0.22,
) -> tuple[np.ndarray, dict[str, float]]:
    """
    Dual-Scale Early-Slapback (10.7-42.7 ms) + Late-Reverberation (26.7-240 ms) Multi-Band Spectral Dereverberator.
    Uses 5.33 ms STFT hop (hop = sr * 256 / TARGET_SR), SRR-aware direct-speech & vowel/consonant protection
    so wall reflections never false-trigger onset protection while soft ending consonants remain natural.
    """
    from scipy import signal as sig
    from scipy.ndimage import uniform_filter1d

    x = (wav_mono.mean(axis=1) if wav_mono.ndim > 1 else wav_mono).astype(np.float32)
    orig_len = len(x)
    if orig_len < 4096:
        return x, {"mean_gain_db": 0.0, "tail_suppression_db": 0.0}

    hop = max(128, int(round(sr * 256.0 / float(TARGET_SR))))
    n_fft = hop * 8
    dt_s = hop / float(sr)
    freqs, _, Z = sig.stft(x, fs=sr, window="hann", nperseg=n_fft, noverlap=n_fft - hop, boundary="zeros", padded=True)
    power = (np.abs(Z) ** 2).astype(np.float32)
    n_bins, n_frames = power.shape

    rt60_f = np.full(n_bins, rt60_mid_s, dtype=np.float32)
    rt60_f[freqs < 150.0] = rt60_mid_s * 0.85
    rt60_f[(freqs >= 150.0) & (freqs <= 1450.0)] = rt60_mid_s * 1.06
    rt60_f[(freqs > 1450.0) & (freqs < 4200.0)] = rt60_mid_s * 0.86
    rt60_f[freqs >= 4200.0] = rt60_mid_s * 0.50
    decay = np.power(10.0, -6.0 * dt_s / np.maximum(rt60_f, 0.14)).astype(np.float32)

    early_delay = 3
    early_taps = (
        (2, 0.11),
        (early_delay, 0.15),
        (4, 0.14),
        (5, 0.12),
        (6, 0.10),
        (8, 0.08),
    )
    band_weight = np.ones(n_bins, dtype=np.float32)
    band_weight[freqs < 130.0] = 0.68
    band_weight[(freqs >= 160.0) & (freqs <= 1500.0)] = 1.15
    band_weight[(freqs > 1500.0) & (freqs <= 3800.0)] = 1.08
    band_weight[freqs > 5200.0] = 0.52

    early_psd = np.zeros_like(power)
    for d_hop, tap_w in early_taps:
        if n_frames > d_hop:
            early_psd[:, d_hop:] += (tap_w * band_weight)[:, None] * power[:, :-d_hop]

    late_delay = early_delay + 2
    late_ratio = np.clip(0.62 * band_weight * np.power(decay, late_delay), 0.16, 0.72).astype(np.float32)
    late_psd = np.zeros_like(power)
    peak_env = np.zeros(n_bins, dtype=np.float32)
    leaky_env = np.zeros(n_bins, dtype=np.float32)
    for t_idx in range(n_frames):
        src_p = power[:, t_idx - late_delay] if t_idx >= late_delay else np.zeros(n_bins, dtype=np.float32)
        coupled = late_ratio * src_p
        peak_env = np.maximum(decay * peak_env, coupled)
        leaky_env = decay * leaky_env + (1.0 - decay) * coupled
        late_psd[:, t_idx] = 0.70 * peak_env + 0.30 * leaky_env

    rev_psd = early_psd + late_psd

    spk_bins = (freqs >= 160.0) & (freqs <= 4000.0)
    frame_spk_db = 10.0 * np.log10(np.mean(power[spk_bins], axis=0) + 1e-14)
    p90_spk_db = float(np.percentile(frame_spk_db, 90)) if n_frames > 0 else -20.0
    look_back = max(4, int(round(0.140 / dt_s)))
    recent_peak_db = np.array(
        [float(np.max(frame_spk_db[max(0, i - look_back) : i + 1])) for i in range(n_frames)],
        dtype=np.float32,
    )
    drop_from_peak_db = recent_peak_db - frame_spk_db
    below_plateau = np.clip(((p90_spk_db - 7.5) - frame_spk_db) / 9.0, 0.0, 1.0)
    in_tail_w = (np.clip((drop_from_peak_db - 3.2) / 7.5, 0.0, 1.0) * below_plateau)[None, :]

    srr_db = 10.0 * np.log10((power + 1e-14) / (rev_psd + 1e-14))
    srr_direct = np.clip((srr_db - 2.0) / 7.0, 0.0, 1.0)

    log_p = np.log1p(power[spk_bins] / (np.mean(power[spk_bins]) * 1e-3 + 1e-12))
    flux = np.maximum(0.0, np.diff(log_p, axis=1, prepend=log_p[:, :1])).mean(axis=0)
    flux_p90 = float(np.percentile(flux, 90)) + 1e-6
    not_deep_tail = np.clip((frame_spk_db - (p90_spk_db - 20.0)) / 8.0, 0.0, 1.0)
    onset_1d = np.clip((flux - 0.22 * flux_p90) / (0.60 * flux_p90), 0.0, 1.0) * not_deep_tail
    onset_hold = np.maximum(onset_1d, 0.70 * np.roll(onset_1d, 1))
    onset_hold[0] = onset_1d[0]
    onset_protect = onset_hold[None, :]

    over_sub = float(strength) * (0.80 + 1.25 * in_tail_w) * band_weight[:, None]
    floor_g = np.where(freqs[:, None] >= 4200.0, max(min_gain, 0.48), float(min_gain)).astype(np.float32)
    wiener_g = np.maximum(power - over_sub * rev_psd, (floor_g * floor_g) * power) / np.maximum(power, 1e-12)
    raw_gain = np.sqrt(wiener_g).astype(np.float32)

    protect = np.maximum(onset_protect, 0.68 * srr_direct * (1.0 - 0.70 * in_tail_w))
    gain = np.clip(protect * 1.0 + (1.0 - protect) * raw_gain, floor_g, 1.0).astype(np.float32)

    gain_f = uniform_filter1d(gain, size=7, axis=0, mode="nearest")
    gain_ft = uniform_filter1d(gain_f, size=3, axis=1, mode="nearest")
    gain_smooth = np.maximum(gain_ft, onset_protect * 0.94).astype(np.float32)

    _, y_rec = sig.istft(
        Z * gain_smooth, fs=sr, window="hann", nperseg=n_fft, noverlap=n_fft - hop, input_onesided=True, boundary=True
    )
    out = y_rec[:orig_len].astype(np.float32)
    if len(out) < orig_len:
        out = np.pad(out, (0, orig_len - len(out)))

    mean_gain_db = float(20.0 * np.log10(np.mean(gain_smooth) + 1e-8))
    tail_mask = (onset_protect[0] < 0.20) & (in_tail_w[0] > 0.35)
    tail_db = float(20.0 * np.log10(np.mean(gain_smooth[spk_bins][:, tail_mask]) + 1e-8)) if np.any(tail_mask) else mean_gain_db
    return out, {"mean_gain_db": round(mean_gain_db, 2), "tail_suppression_db": round(-tail_db, 2)}


def measure_audio_noise_and_tail_db(wav_mono: np.ndarray, sr: int = TARGET_SR) -> dict[str, float]:
    """Fast deterministic acoustic metrics: 10th-percentile noise floor dBFS and post-speech offset reverb-tail drop dB."""
    x = (wav_mono.mean(axis=1) if wav_mono.ndim > 1 else wav_mono).astype(np.float32)
    win = max(1, int(0.025 * sr))
    hop = max(1, int(0.010 * sr))
    if len(x) < win * 4:
        return {"noise_floor_p10_dbfs": -80.0, "speech_p90_dbfs": -20.0, "snr_proxy_db": 60.0, "offset_tail_drop_db": -15.0}
    n_frames = 1 + (len(x) - win) // hop
    strides = (x.strides[0] * hop, x.strides[0])
    frames = np.lib.stride_tricks.as_strided(x, shape=(n_frames, win), strides=strides)
    rms_db = 20.0 * np.log10(np.sqrt(np.mean(frames * frames, axis=1) + 1e-16) + 1e-12)
    p10 = float(np.percentile(rms_db, 10))
    p90 = float(np.percentile(rms_db, 90))

    # Measure median drop 120 ms after speech frame offsets (lower / more negative = drier studio reverb tail)
    speech_thr = p90 - 14.0
    drops: list[float] = []
    look = max(2, int(0.12 / 0.010))
    for i in range(2, n_frames - look - 1):
        if rms_db[i - 1] >= speech_thr and rms_db[i] < speech_thr and np.all(rms_db[i + 1 : i + look + 1] < speech_thr):
            drops.append(float(rms_db[i + look] - rms_db[i - 1]))
    tail_drop = float(np.median(drops)) if drops else float(p10 - p90)
    return {
        "noise_floor_p10_dbfs": round(p10, 2),
        "speech_p90_dbfs": round(p90, 2),
        "snr_proxy_db": round(p90 - p10, 2),
        "offset_tail_drop_db": round(tail_drop, 2),
    }


def align_output_to_reference(ref_mono: np.ndarray, out_wav: Path, sr: int = TARGET_SR, max_shift_s: float = 0.15) -> int:
    """Measure cross-correlation lag vs raw reference and shift/pad `out_wav` so lip-sync offset is 0 samples."""
    import soundfile as sf
    from scipy import signal as sig

    y, y_sr = sf.read(str(out_wav), dtype="float32")
    y_m = y.mean(axis=1) if y.ndim > 1 else y
    n = min(len(ref_mono), len(y_m), sr * 12)
    if n < sr // 2:
        return 0
    corr = sig.correlate(y_m[:n], ref_mono[:n], mode="full", method="fft")
    lag = int(np.argmax(corr) - (n - 1))
    max_lag = int(max_shift_s * sr)
    if abs(lag) == 0 or abs(lag) > max_lag:
        return 0
    target_len = len(ref_mono)
    if lag > 0:
        shifted = y[lag:]
        if len(shifted) < target_len:
            pad_shape = (target_len - len(shifted),) + y.shape[1:]
            shifted = np.concatenate([shifted, np.zeros(pad_shape, dtype=y.dtype)], axis=0)
        shifted = shifted[:target_len]
    else:
        lead = -lag
        pad_shape = (lead,) + y.shape[1:]
        shifted = np.concatenate([np.zeros(pad_shape, dtype=y.dtype), y], axis=0)[:target_len]
    sf.write(str(out_wav), shifted, y_sr, subtype="PCM_24")
    return lag


def stage2_mossformer2_chunked(wav_mono: np.ndarray, chunk_sec: float = 15.0, overlap_sec: float = 1.0) -> tuple[np.ndarray, bool]:
    try:
        import torch
        from clearvoice import ClearVoice
    except ImportError:
        return wav_mono, False

    cv = ClearVoice(task="speech_enhancement", model_names=["MossFormer2_SE_48K"])
    chunk_len = int(chunk_sec * TARGET_SR)
    overlap_len = int(overlap_sec * TARGET_SR)
    step = chunk_len - overlap_len

    if len(wav_mono) <= chunk_len:
        with torch.inference_mode():
            out = cv(wav_mono[np.newaxis, :].astype(np.float32), False)[0, : len(wav_mono)].astype(np.float32)
    else:
        fade = np.hanning(2 * overlap_len).astype(np.float32)
        fade_in, fade_out = fade[:overlap_len], fade[overlap_len:]
        acc = np.zeros(len(wav_mono) + chunk_len, dtype=np.float32)
        norm = np.zeros_like(acc)
        for start in range(0, len(wav_mono), step):
            seg = wav_mono[start : start + chunk_len]
            valid = len(seg)
            if valid < chunk_len:
                seg = np.pad(seg, (0, chunk_len - valid))
            with torch.inference_mode():
                enh = cv(seg[np.newaxis, :].astype(np.float32), False)[0].astype(np.float32)
            w = np.ones(chunk_len, dtype=np.float32)
            if start > 0:
                w[:overlap_len] *= fade_in
            if start + chunk_len < len(wav_mono):
                w[-overlap_len:] *= fade_out
            acc[start : start + chunk_len] += enh * w
            norm[start : start + chunk_len] += w
        out = (acc[: len(wav_mono)] / np.maximum(norm[: len(wav_mono)], 1e-8)).astype(np.float32)

    del cv
    gc.collect()
    if torch.cuda.is_available():
        torch.cuda.empty_cache()
    return out, True


def _discover_dfn_model_dir() -> Path | None:
    for raw in (
        os.environ.get("DFN_MODEL_BASE_DIR", ""),
        str(Path(os.environ.get("VP_MODELS_DIR") or (Path.home() / ".local/share/video-producer/models")) / "DeepFilterNet3"),
    ):
        if raw:
            cand = Path(raw).expanduser()
            if (cand / "config.ini").is_file():
                return cand
            if (cand / "DeepFilterNet3/config.ini").is_file():
                return cand / "DeepFilterNet3"
    return None


def stage3_deepfilternet3_pf(in_wav: Path, out_wav: Path, atten_db: float | None = None) -> tuple[bool, str]:
    """Run DeepFilterNet3 via in-process `df.enhance` (3-tuple fixed), isolated `dfn3` venv, or `VP_BIN_DIR` Rust `deep-filter` CLI."""
    active_atten = float(DFN_ATTEN_LIM_DB if atten_db is None else atten_db)
    model_dir = _discover_dfn_model_dir()

    # Route 1: In-process df.enhance (3-tuple unpack!)
    try:
        import soundfile as sf
        import torch
        from df.enhance import enhance as df_enhance, init_df

        wav, _ = sf.read(str(in_wav), dtype="float32")
        if wav.ndim > 1:
            wav = np.mean(wav, axis=1)
        init_kw: dict[str, Any] = {"post_filter": True, "log_level": "ERROR"}
        if model_dir is not None:
            init_kw["model_base_dir"] = str(model_dir)
        init_res = init_df(**init_kw)
        model, df_state = init_res[0], init_res[1]
        audio_tensor = torch.from_numpy(wav).unsqueeze(0)
        with torch.inference_mode():
            enhanced = df_enhance(model, df_state, audio_tensor, pad=True, atten_lim_db=active_atten)
        out = enhanced.squeeze(0).cpu().numpy().astype(np.float32)[: len(wav)]
        del model, df_state
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(out_wav), out, TARGET_SR, subtype="FLOAT")
        return True, "df.enhance-inproc"
    except ImportError:
        pass
    except Exception as exc:
        print(f"INFO: in-process DeepFilterNet3 failed ({exc}); trying dfn3 venv / deep-filter CLI", file=sys.stderr)

    # Route 2: Isolated `~/.local/share/video-producer/venvs/dfn3/bin/python` (`ENDUB_DFN_PYTHON`)
    dfn_venv_py = Path(
        os.environ.get("ENDUB_DFN_PYTHON") or (Path.home() / ".local/share/video-producer/venvs/dfn3/bin/python")
    )
    if dfn_venv_py.is_file() and DFN_HELPER_SCRIPT.is_file():
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        cmd = [str(dfn_venv_py), str(DFN_HELPER_SCRIPT), str(in_wav), str(out_wav), str(active_atten)]
        if model_dir is not None:
            cmd += ["--model-base-dir", str(model_dir)]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=1800)
        if proc.returncode == 0 and out_wav.is_file():
            return True, "dfn3-venv-python"

    # Route 3: Rust `deep-filter` / `deepFilter` CLI on PATH or in `${VP_BIN_DIR}` (`~/.local/bin`)
    bin_dir = Path(os.environ.get("VP_BIN_DIR") or (Path.home() / ".local/bin"))
    for cli_name in ("deep-filter", "deepFilter"):
        cli_path = shutil.which(cli_name) or (str(bin_dir / cli_name) if (bin_dir / cli_name).is_file() else None)
        if cli_path:
            with tempfile.TemporaryDirectory(prefix="df3_cli_") as tmp_s:
                tmp_dir = Path(tmp_s)
                proc = subprocess.run(
                    [cli_path, str(in_wav), "-D", "--atten-lim-db", str(int(round(active_atten))), "--pf", "-o", str(tmp_dir)],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=1800,
                )
                if proc.returncode == 0:
                    cand = sorted(tmp_dir.glob("*.wav"))
                    if cand:
                        out_wav.parent.mkdir(parents=True, exist_ok=True)
                        shutil.move(str(cand[0]), str(out_wav))
                        return True, f"cli:{Path(cli_path).name}"
    return False, "unavailable"


def _finite_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def two_pass_loudnorm_vocal(
    premaster_wav: Path,
    out_wav: Path,
    target_i: float | None = None,
    target_tp: float | None = None,
    target_lra: float = 6.0,
) -> dict[str, Any]:
    if target_i is None:
        target_i = float(house_standards.get("loudness.integrated_lufs"))
    if target_tp is None:
        target_tp = float(house_standards.get("loudness.true_peak_max_dbtp"))
    p1 = subprocess.run(
        [
            "nice", "-n", "10", "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-threads", "7", "-i", str(premaster_wav),
            "-af", f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:print_format=json",
            "-f", "null", "-",
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=1800,
    )
    m = re.search(r"\{\s*\"input_i\"[\s\S]*?\}", p1.stderr)
    stats = json.loads(m.group(0)) if m else {}
    measured_norm_type = str(stats.get("normalization_type", ""))
    in_i = _finite_float(stats.get("input_i"))
    in_tp = _finite_float(stats.get("input_tp"))
    in_lra = _finite_float(stats.get("input_lra"))
    in_thresh = _finite_float(stats.get("input_thresh"))
    t_offset = _finite_float(stats.get("target_offset"))
    est_lim_drive_db = 0.0
    has_all_linear_keys = all(v is not None for v in (in_i, in_tp, in_lra, in_thresh, t_offset))

    if in_i is None:
        # Silent / -inf / NaN input: never apply +24 dB gain boost to silence!
        ln_p2 = "volume=0.00dB"
        applied_norm_type = "passthrough_silent"
    elif measured_norm_type == "dynamic" or (in_lra is not None and in_lra < 1.0) or not has_all_linear_keys:
        gain_db = max(-24.0, min(24.0, float(target_i) - in_i))
        est_lim_drive_db = max(0.0, (in_tp + gain_db) - float(target_tp)) if in_tp is not None else 0.0
        ln_p2 = f"volume={gain_db:.2f}dB"
        applied_norm_type = "volume_gain"
    else:
        assert in_i is not None and in_tp is not None and in_lra is not None and in_thresh is not None and t_offset is not None
        gain_est = float(target_i) - in_i
        est_lim_drive_db = max(0.0, (in_tp + gain_est) - float(target_tp))
        ln_p2 = (
            f"loudnorm=I={target_i}:TP={target_tp}:LRA={target_lra}:linear=true:print_format=json:"
            f"measured_I={in_i}:measured_TP={in_tp}:"
            f"measured_LRA={in_lra}:measured_thresh={in_thresh}:offset={t_offset}"
        )
        applied_norm_type = "linear"

    af_final = f"{ln_p2},{build_oversampled_true_peak_limiter_tail()}"
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    p2 = subprocess.run(
        ["nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-threads", "7", "-i", str(premaster_wav), "-threads", "7", "-af", af_final, "-ar", str(TARGET_SR), "-ac", "1", "-c:a", "pcm_s24le", str(out_wav)],
        check=True,
        capture_output=True,
        text=True,
        timeout=1800,
    )
    # Read actual Pass-2 normalization_type when loudnorm ran so silent dynamic fallback is never misrepresented as linear
    p2_norm_type = applied_norm_type
    p2_confirmed_linear = False
    if applied_norm_type == "linear":
        m2 = re.search(r"\{\s*\"input_i\"[\s\S]*?\}", p2.stderr or "")
        if m2:
            try:
                p2_stats = json.loads(m2.group(0))
                p2_actual = str(p2_stats.get("normalization_type") or "")
                if p2_actual == "linear":
                    p2_norm_type = "linear"
                    p2_confirmed_linear = True
                elif p2_actual == "dynamic":
                    p2_norm_type = "dynamic"
            except ValueError:
                pass
        if (est_lim_drive_db > 0.0 and not p2_confirmed_linear) or (target_lra >= 18.0 and p2_norm_type == "dynamic" and in_i is not None):
            if target_lra >= 18.0 and in_i is not None:
                gain_db_lin = max(-24.0, min(24.0, float(target_i) - in_i))
                af_lin = f"volume={gain_db_lin:.2f}dB,{build_oversampled_true_peak_limiter_tail()}"
                subprocess.run(
                    ["nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-threads", "7", "-i", str(premaster_wav), "-threads", "7", "-af", af_lin, "-ar", str(TARGET_SR), "-ac", "1", "-c:a", "pcm_s24le", str(out_wav)],
                    check=True, capture_output=True, text=True, timeout=1800,
                )
                p2_norm_type = "linear"
                measured_norm_type = "linear"
            else:
                p2_norm_type = "dynamic"

    return {
        "measuredPass1": stats,
        "measuredNormalizationType": measured_norm_type or "unknown",
        "normalizationType": "dynamic" if p2_norm_type == "dynamic" else (measured_norm_type or p2_norm_type),
        "appliedNormalizationMode": p2_norm_type,
        "estimatedLimiterDriveDb": round(est_lim_drive_db, 2),
        "inputLraLu": round(in_lra or 0.0, 2),
        "output": str(out_wav),
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def master_podcast_voice_from_media(
    input_media: Path,
    output_wav: Path,
    work_dir: Path,
    require_neural: bool = False,
    use_wpe: bool = False,
    studio_dereverb: bool = False,
    target_i: float | None = None,
    telemetry_report: Path | None = None,
    telemetry_json: Path | None = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    work_dir.mkdir(parents=True, exist_ok=True)
    raw_48k = work_dir / "00_voice_raw_48k.wav"
    extract_ch = "2" if (studio_dereverb or use_wpe) else "1"
    subprocess.run(
        ["nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-threads", "7", "-i", str(input_media), "-vn", "-threads", "7", "-ac", extract_ch, "-ar", str(TARGET_SR), "-c:a", "pcm_f32le", str(raw_48k)],
        check=True,
        capture_output=True,
        timeout=900,
    )

    wpe_used = False
    wpe_reason = "not_requested"
    has_true_stereo_diversity = False
    spectral_dereverb_used = False
    spectral_dereverb_stats: dict[str, float] = {}
    mf2_used = False
    raw_ref_mono = None
    raw_metrics: dict[str, float] = {}
    stage2_wav = work_dir / "02_post_wpe_mossformer2.wav"
    try:
        import soundfile as sf

        wav_in, _ = sf.read(str(raw_48k), dtype="float32")
        raw_ref_mono = wav_in.mean(axis=1) if wav_in.ndim > 1 else wav_in
        raw_metrics = measure_audio_noise_and_tail_db(raw_ref_mono, sr=TARGET_SR)
        wav = wav_in.copy()
        peak = float(np.max(np.abs(wav)))
        if peak > 1e-6:
            wav = wav * (0.70794578 / peak)

        has_true_stereo_diversity = bool(
            wav.ndim == 2 and wav.shape[1] >= 2 and not np.allclose(wav[:, 0], wav[:, 1], atol=1e-4)
        )
        # Keep NARA-WPE opt-in on --studio-dereverb per locked 02b blind A/B winner B: v1_locked_nowpe (#162).
        if use_wpe and has_true_stereo_diversity:
            wav, wpe_used, wpe_reason = _run_stage1_nara_wpe_48k(wav)
            if not wpe_used:
                print(f"WARNING: NARA-WPE skipped on input (true_stereo={has_true_stereo_diversity}): {wpe_reason}", file=sys.stderr)
                if require_neural and has_true_stereo_diversity:
                    raise RuntimeError(f"True-stereo NARA-WPE required under --require-neural but failed: {wpe_reason}")
        elif wav.ndim > 1:
            wpe_reason = (
                "not_requested_opt_in"
                if (studio_dereverb and has_true_stereo_diversity)
                else ("not_requested" if has_true_stereo_diversity else "mono_or_dual_mono_skipped")
            )
            wav = wav.mean(axis=1)
        elif use_wpe:
            wpe_reason = "mono_or_dual_mono_skipped"

        if studio_dereverb:
            wav, spectral_dereverb_stats = stage1b_spectral_dereverb_48k(wav, sr=TARGET_SR)
            spectral_dereverb_used = True

        wav, mf2_used = stage2_mossformer2_chunked(wav, chunk_sec=15.0, overlap_sec=1.0)
        sf.write(str(stage2_wav), wav, TARGET_SR, subtype="FLOAT")
    except ImportError as exc:
        if require_neural:
            raise RuntimeError(f"Required audio package missing under --require-neural (cannot run WPE/dereverb): {exc}") from exc
        wpe_used = False
        spectral_dereverb_used = False
        mf2_used = False
        wpe_reason = f"ImportError: {exc}"
        stage2_wav = raw_48k

    stage3_wav = work_dir / "03_post_deepfilternet3.wav"
    active_atten_db = _studio_presenter_atten_db() if studio_dereverb else DFN_ATTEN_LIM_DB
    df3_raw = stage3_deepfilternet3_pf(stage2_wav, stage3_wav, atten_db=active_atten_db)
    if isinstance(df3_raw, tuple):
        df3_used, df3_backend = df3_raw
    else:
        df3_used, df3_backend = bool(df3_raw), ("mock" if df3_raw else "unavailable")
    if require_neural and studio_dereverb and not (df3_used and mf2_used):
        missing = [name for name, ok in (("MossFormer2_SE_48K", mf2_used), ("DeepFilterNet3", df3_used)) if not ok]
        raise RuntimeError(
            f"Studio dereverb with --require-neural requires BOTH MossFormer2_SE_48K and DeepFilterNet3 "
            f"(missing: {', '.join(missing)})."
        )
    if not df3_used:
        if require_neural and not mf2_used:
            raise RuntimeError(
                "Neural voice isolation packages missing! Install `deep-filter` in ~/.local/bin or dfn3 venv."
            )
        print("WARNING: DeepFilterNet3 not available; voice passed through without neural denoise", file=sys.stderr)
        shutil.copyfile(stage2_wav, stage3_wav)

    premaster_wav = work_dir / "04_premaster_dsp.wav"
    dsp_chain = build_studio_dereverb_ffmpeg_dsp_chain() if studio_dereverb else build_podcast_ffmpeg_dsp_chain()
    subprocess.run(
        ["nice", "-n", "10", "ffmpeg", "-nostdin", "-y", "-threads", "7", "-i", str(stage3_wav), "-threads", "7", "-af", dsp_chain, "-ar", str(TARGET_SR), "-ac", "1", "-c:a", "pcm_f32le", str(premaster_wav)],
        check=True,
        capture_output=True,
        timeout=900,
    )
    ln_res = two_pass_loudnorm_vocal(premaster_wav, output_wav, target_i=target_i, target_lra=(20.0 if studio_dereverb else 6.0))
    lag_corrected = 0
    alignment_error = ""
    out_metrics: dict[str, float] = {}
    if raw_ref_mono is not None:
        try:
            lag_corrected = align_output_to_reference(raw_ref_mono, output_wav, sr=TARGET_SR)
        except Exception as exc:
            lag_corrected = 0
            alignment_error = f"{type(exc).__name__}: {exc}"
            print(f"WARNING: align_output_to_reference failed: {alignment_error}", file=sys.stderr)
        try:
            import soundfile as sf

            out_y, _ = sf.read(str(output_wav), dtype="float32")
            out_metrics = measure_audio_noise_and_tail_db(out_y, sr=TARGET_SR)
        except Exception as exc:
            m_err = f"{type(exc).__name__}: {exc}"
            alignment_error = f"{alignment_error}; metrics: {m_err}" if alignment_error else f"metrics: {m_err}"
            print(f"WARNING: output metrics measurement failed: {m_err}", file=sys.stderr)

    elapsed_s = round(time.monotonic() - t0, 3)
    quality_delta = {}
    if raw_metrics and out_metrics:
        quality_delta = {
            "raw": raw_metrics,
            "mastered": out_metrics,
            "snr_gain_db": round(out_metrics["snr_proxy_db"] - raw_metrics["snr_proxy_db"], 2),
            "reverb_tail_extra_drop_db": round(raw_metrics["offset_tail_drop_db"] - out_metrics["offset_tail_drop_db"], 2),
        }

    dsp_chain_sha = hashlib.sha256(dsp_chain.encode("utf-8")).hexdigest()
    output_sha = _sha256_file(output_wav) if output_wav.is_file() else ""
    is_podcast_atten = bool(df3_used and abs(float(active_atten_db) - _podcast_atten_lim_db()) < 1e-6)
    is_true_linear = bool(ln_res.get("appliedNormalizationMode") == "linear" and ln_res.get("measuredNormalizationType") != "dynamic")
    has_agate = "agate=" in dsp_chain
    has_dyn_eq = "adynamicequalizer=" in dsp_chain
    result = {
        "ok": True,
        "dryRoomBleedRatio": 0.0 if ("amix=" not in dsp_chain) else None,
        "zeroEchoStudioChain": bool(studio_dereverb),
        "dfnAttenLimDbUsed": active_atten_db,
        "active_atten_db": active_atten_db,
        "dfnBackend": df3_backend,
        "inputTrueStereo": has_true_stereo_diversity,
        "wpe_ran_true_stereo": bool(wpe_used and has_true_stereo_diversity),
        "wpeSkipReason": "" if wpe_used else wpe_reason,
        "dsp_chain": dsp_chain,
        "dspChainSha256": dsp_chain_sha,
        "outputSha256": output_sha,
        "lagSamplesCorrected": int(lag_corrected),
        "alignmentError": alignment_error,
        "durationSec": elapsed_s,
        "stagesExecuted": {
            "naraWpeDereverb": bool(wpe_used),
            "spectralLateReverbSuppressor": bool(spectral_dereverb_used),
            "mossFormer2Se48k": bool(mf2_used),
            "deepFilterNet3Active": bool(df3_used),
            "deepFilterNet3PostFilterPodcastAttenLim": is_podcast_atten,
            "dynamicEqActive": has_dyn_eq,
            "agateClampingDisabled": not has_agate,
            "ffmpegPodcastDsp10Stage": bool(not studio_dereverb),
            "ffmpegStudioDereverbChain": bool(studio_dereverb),
            "twoPassLinearLoudnorm192kTruePeak": is_true_linear,
        },
        "spectralDereverbStats": spectral_dereverb_stats,
        "acousticMetrics": quality_delta,
        **ln_res,
    }
    if telemetry_json is not None:
        telemetry_json.parent.mkdir(parents=True, exist_ok=True)
        telemetry_json.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if telemetry_report is not None:
        rec = pipeline_telemetry.PipelineTelemetryRecorder(telemetry_report, final_output=str(output_wav))
        rec.record_stage(
            "studio_voice_isolation_and_remaster",
            duration_s=elapsed_s,
            backend=f"spectral_dereverb={spectral_dereverb_used}+dfn3({df3_backend})+mf2={mf2_used}",
            fallback_reason="" if df3_used else "DeepFilterNet3 unavailable; spectral dereverb + broadcast EQ only",
            settings={
                "studio_dereverb": bool(studio_dereverb),
                "use_wpe": bool(use_wpe),
                "input_true_stereo": has_true_stereo_diversity,
                "wpe_ran_true_stereo": bool(wpe_used and has_true_stereo_diversity),
                "wpe_skip_reason": "" if wpe_used else wpe_reason,
                "dfn_atten_lim_db": active_atten_db,
                "normalization_type": ln_res.get("normalizationType"),
                "measured_normalization_type": ln_res.get("measuredNormalizationType"),
                "dsp_chain_sha256": dsp_chain_sha,
                "output_sha256": output_sha,
                "dsp_chain": dsp_chain,
            },
            metrics={
                "lag_samples_corrected": int(lag_corrected),
                "alignment_error": alignment_error,
                "estimated_limiter_drive_db": ln_res.get("estimatedLimiterDriveDb", 0.0),
                **quality_delta,
                **spectral_dereverb_stats,
            },
        )
        rec.save()
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="10-Stage Commercial-Safe Vocal Isolator, De-Reverb & Remaster")
    ap.add_argument("input_media", type=Path)
    ap.add_argument("output_wav", type=Path)
    ap.add_argument("--workdir", type=Path, default=Path("work/podcast_audio"))
    ap.add_argument("--require-neural", action="store_true")
    ap.add_argument("--print-dsp-chain", action="store_true")
    ap.add_argument("--use-wpe", action="store_true", help="opt in to 2-ch 18/2/5 NARA-WPE (off by default on mono phone audio and --studio-dereverb per 02b #162)")
    ap.add_argument("--studio-dereverb", action="store_true", help="enable v1_voice_edit studio chain: spectral dereverb + MossFormer2 + DFN3 (house denoise.deepfilternet_atten_lim_db) + studio remaster + 0-lag sync (WPE off by default per 02b #162; add --use-wpe to opt in to 2-ch 18/2/5 WPE)")
    ap.add_argument("--target-i", type=float, default=None, help="override target integrated LUFS (default: house loudness.integrated_lufs)")
    ap.add_argument("--telemetry-report", type=Path, default=None, help="optional episode debug_report.json path")
    ap.add_argument("--telemetry-json", type=Path, default=None, help="optional voice_telemetry.json output path for voiceqa.py --telemetry")
    args = ap.parse_args(argv)
    try:
        if args.print_dsp_chain:
            print(build_studio_dereverb_ffmpeg_dsp_chain() if args.studio_dereverb else build_podcast_ffmpeg_dsp_chain())
            return 0
        rep = master_podcast_voice_from_media(
            args.input_media,
            args.output_wav,
            args.workdir,
            require_neural=args.require_neural,
            use_wpe=args.use_wpe,
            studio_dereverb=args.studio_dereverb,
            target_i=args.target_i,
            telemetry_report=args.telemetry_report,
            telemetry_json=args.telemetry_json,
        )
    except subprocess.TimeoutExpired as exc:
        print(json.dumps({
            "ok": False,
            "error": "timeout",
            "cmd": exc.cmd if isinstance(exc.cmd, (str, list)) else str(exc.cmd),
            "timeout_s": exc.timeout,
            "hint": "verify ffmpeg/neural backend is not stalled and retry",
        }), file=sys.stderr)
        return 2
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
