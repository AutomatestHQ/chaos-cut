#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Condenser Voice Polish: 32-bit float internal room-mode dynamic notch (200-450 Hz) + voiced-gated 9.5-15 kHz air shelf (ChaosCut v4.2).

Eliminates boxy untreated-room boom (`200-450 Hz`) and restores open large-diaphragm condenser air (`9.5-15 kHz`)
strictly on voiced harmonic frames (suppressing air boost during unvoiced `s/sh/f` sibilants and silence so hiss
and harshness never rise). Reads any PCM/float WAV, processes in `float32`/`float64`, and writes 24-bit PCM (`PCM_24`).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal
import soundfile as sf


def detect_dominant_room_mode_hz(mono_f32: np.ndarray, sr: int, f_low: float = 200.0, f_high: float = 450.0) -> tuple[float, float]:
    """Identify the dominant boxy room-resonance peak in `[200, 450] Hz` and return `(freq_hz, cut_db)`."""
    if mono_f32.size < max(1024, sr // 4):
        return 280.0, 0.0
    nperseg = min(8192, max(1024, 1 << int(math.log2(min(mono_f32.size, sr // 2)))))
    freqs, psd = signal.welch(mono_f32.astype(np.float64), fs=sr, nperseg=nperseg)
    band = (freqs >= f_low) & (freqs <= f_high)
    ref_band = (freqs >= 120.0) & (freqs <= 900.0)
    if not np.any(band) or not np.any(ref_band):
        return 280.0, 0.0

    psd_db = 10.0 * np.log10(np.maximum(psd, 1e-16))
    median_ref_db = float(np.median(psd_db[ref_band]))
    band_freqs = freqs[band]
    band_db = psd_db[band]
    pk_idx = int(np.argmax(band_db))
    pk_hz = float(band_freqs[pk_idx])
    prominence_db = float(band_db[pk_idx] - median_ref_db)

    if prominence_db <= 2.0:
        return pk_hz, 0.0
    cut_db = -float(np.clip(0.55 * (prominence_db - 2.0), 1.0, 3.5))
    return round(pk_hz, 2), round(cut_db, 3)


def _peaking_eq_biquad(freq_hz: float, sr: int, gain_db: float, q: float = 3.5) -> tuple[np.ndarray, np.ndarray]:
    A = 10.0 ** (gain_db / 40.0)
    w0 = 2.0 * math.pi * freq_hz / float(sr)
    alpha = math.sin(w0) / (2.0 * max(0.2, q))
    cos_w0 = math.cos(w0)
    b0 = 1.0 + alpha * A
    b1 = -2.0 * cos_w0
    b2 = 1.0 - alpha * A
    a0 = 1.0 + alpha / A
    a1 = -2.0 * cos_w0
    a2 = 1.0 - alpha / A
    b = np.array([b0 / a0, b1 / a0, b2 / a0], dtype=np.float64)
    a = np.array([1.0, a1 / a0, a2 / a0], dtype=np.float64)
    return b, a


def _band_air_filter(mono_f64: np.ndarray, sr: int, f_low: float = 9500.0, f_high: float = 15000.0) -> np.ndarray:
    nyq = 0.5 * float(sr)
    lo = min(0.92, max(0.05, f_low / nyq))
    hi = min(0.98, max(lo + 0.03, f_high / nyq))
    sos = signal.butter(2, [lo, hi], btype="bandpass", output="sos")
    return signal.sosfiltfilt(sos, mono_f64)


def polish_condenser_voice_array(
    audio_f32: np.ndarray,
    sr: int,
    *,
    air_gain_db: float = 1.35,
    max_notch_cut_db: float = 3.5,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Apply dynamic 200-450 Hz room-mode notch + voiced-gated 9.5-15 kHz condenser air shelf in float64/float32."""
    is_2d = audio_f32.ndim == 2
    x = audio_f32[:, 0].astype(np.float64) if is_2d else audio_f32.astype(np.float64)
    if x.size < 256:
        return audio_f32.astype(np.float32), {"roomModeHz": 280.0, "notchCutDb": 0.0, "voicedAirMeanGate": 0.0}

    mode_hz, cut_db = detect_dominant_room_mode_hz(x.astype(np.float32), sr)
    cut_db = -min(abs(max_notch_cut_db), abs(cut_db)) if cut_db < 0.0 else 0.0

    y = x.copy()
    if cut_db < -0.25:
        b, a = _peaking_eq_biquad(mode_hz, sr, gain_db=cut_db, q=3.5)
        # Dynamic envelope: apply full notch on resonant voiced peaks, relax in quiet tails
        win = max(64, int(0.015 * sr))
        ker = np.ones(win, dtype=np.float64) / float(win)
        env_rms = np.sqrt(np.convolve(x * x, ker, mode="same") + 1e-12)
        env_db = 20.0 * np.log10(env_rms + 1e-12)
        dyn_w = np.clip((env_db - (-42.0)) / 18.0, 0.0, 1.0)
        notched = signal.filtfilt(b, a, x)
        y = x * (1.0 - dyn_w) + notched * dyn_w

    voiced_mean = 0.0
    if air_gain_db > 0.05 and sr >= 24000:
        nyq = 0.5 * float(sr)
        # Voiced body energy (140 - 3200 Hz) vs sibilant energy (4800 - 11000 Hz)
        sos_body = signal.butter(2, [min(0.85, 140.0 / nyq), min(0.90, 3200.0 / nyq)], btype="bandpass", output="sos")
        sos_sib = signal.butter(2, [min(0.85, 4800.0 / nyq), min(0.95, 11000.0 / nyq)], btype="bandpass", output="sos")
        body = signal.sosfiltfilt(sos_body, y)
        sib = signal.sosfiltfilt(sos_sib, y)

        win = max(64, int(0.012 * sr))
        ker = np.ones(win, dtype=np.float64) / float(win)
        body_rms = np.sqrt(np.convolve(body * body, ker, mode="same") + 1e-12)
        sib_rms = np.sqrt(np.convolve(sib * sib, ker, mode="same") + 1e-12)

        body_db = 20.0 * np.log10(body_rms + 1e-12)
        active_gate = np.clip((body_db - (-44.0)) / 14.0, 0.0, 1.0)
        # Suppress air boost whenever sibilant-to-body ratio indicates 's'/'sh'/'f' fricatives!
        sib_ratio = sib_rms / np.maximum(body_rms, 1e-7)
        de_sib_gate = np.clip((0.55 - sib_ratio) / 0.30, 0.0, 1.0)
        air_gate = active_gate * de_sib_gate
        voiced_mean = float(np.mean(air_gate))

        air_band = _band_air_filter(y, sr, f_low=9500.0, f_high=min(15000.0, 0.47 * sr))
        air_lin_delta = (10.0 ** (float(air_gain_db) / 20.0)) - 1.0
        y = y + air_lin_delta * air_gate * air_band

    y_f32 = np.clip(y, -0.999, 0.999).astype(np.float32)
    if is_2d:
        y_out = np.repeat(y_f32[:, None], audio_f32.shape[1], axis=1)
    else:
        y_out = y_f32
    return y_out, {
        "roomModeHz": mode_hz,
        "notchCutDb": cut_db,
        "airGainDb": round(float(air_gain_db), 3),
        "voicedAirMeanGate": round(voiced_mean, 4),
    }


def process_condenser_voice_file(
    in_wav: Path,
    out_wav: Path,
    *,
    air_gain_db: float = 1.35,
    max_notch_cut_db: float = 3.5,
    float32_out: bool = False,
) -> dict[str, Any]:
    data, sr = sf.read(str(in_wav), dtype="float32")
    out_arr, metrics = polish_condenser_voice_array(
        data,
        sr,
        air_gain_db=air_gain_db,
        max_notch_cut_db=max_notch_cut_db,
    )
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    subtype = "FLOAT" if float32_out else "PCM_24"
    sf.write(str(out_wav), out_arr, sr, subtype=subtype)
    return {"ok": True, "sampleRate": sr, "subtype": subtype, "output": str(out_wav), **metrics}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="32-bit float room-mode dynamic notch + voiced-gated condenser air shelf.")
    ap.add_argument("in_wav", type=Path)
    ap.add_argument("out_wav", type=Path)
    ap.add_argument("--air-gain-db", type=float, default=1.35)
    ap.add_argument("--max-notch-cut-db", type=float, default=3.5)
    ap.add_argument("--float32", action="store_true", help="Write 32-bit float WAV instead of 24-bit PCM")
    args = ap.parse_args(argv)
    if not args.in_wav.is_file():
        print(json.dumps({"ok": False, "error": f"input WAV not found: {args.in_wav}"}), file=sys.stderr)
        return 2
    rep = process_condenser_voice_file(
        args.in_wav,
        args.out_wav,
        air_gain_db=args.air_gain_db,
        max_notch_cut_db=args.max_notch_cut_db,
        float32_out=args.float32,
    )
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
