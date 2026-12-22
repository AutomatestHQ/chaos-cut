#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Dynamic Vocal-Pocket BGM Processor: 15 ms lookahead 1.6-3.4 kHz syllable-ducked presence pocket (ChaosCut v4.2).

Upgrades static `-4.5 dB @ 2.4 kHz` BGM carving (`bgm_vocal_pocket.sh --voice-ref VOICE.wav`):
  - Tracks active speech presence energy in `[1.6, 3.4] kHz` with a `15 ms` lookahead attack and smooth `160 ms` release.
  - Carves the `1.6-3.4 kHz` vocal presence pocket dynamically (`0.0` to `pocket_db`, e.g. `-4.5 dB`) strictly during
    spoken syllables so Arabic/English consonants cut through effortlessly while the score blooms back to full
    harmonic richness during breath pauses.
  - Preserves low-end HPF (`90 Hz`) and HF roll-off (`11.5 kHz`) and levels integrated BGM loudness to `target_lufs`
    (house key `bgm.under_voice_lufs`) over active voice frames.
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
from scipy import signal
import soundfile as sf

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[2]
if str(REPO_ROOT / "shared/scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import house_standards  # noqa: E402


def compute_syllable_presence_envelope(
    voice_mono: np.ndarray,
    sr: int,
    *,
    lookahead_ms: float = 15.0,
    attack_ms: float = 10.0,
    release_ms: float = 160.0,
) -> np.ndarray:
    """Return `[0.0, 1.0]` lookahead speech envelope tracking active `[1.6, 3.4] kHz` vocal presence."""
    n = voice_mono.size
    if n < 128:
        return np.zeros(n, dtype=np.float32)
    nyq = 0.5 * float(sr)
    sos_pres = signal.butter(2, [min(0.85, 1600.0 / nyq), min(0.92, 3400.0 / nyq)], btype="bandpass", output="sos")
    v_pres = signal.sosfiltfilt(sos_pres, voice_mono.astype(np.float64))

    win = max(32, int(0.012 * sr))
    ker = np.ones(win, dtype=np.float64) / float(win)
    rms = np.sqrt(np.convolve(v_pres * v_pres, ker, mode="same") + 1e-12)
    db = 20.0 * np.log10(rms + 1e-12)

    # Shift envelope earlier by lookahead_ms so the pocket opens 15 ms BEFORE plosive/consonant transients
    la_samples = max(0, int(round((lookahead_ms / 1000.0) * sr)))
    if la_samples > 0 and la_samples < n:
        db = np.concatenate([db[la_samples:], np.full(la_samples, db[-1], dtype=np.float64)])

    raw_drive = np.clip((db - (-45.0)) / 18.0, 0.0, 1.0)

    # Asymmetric one-pole ballistic smoother (fast attack, smooth musical release) to hop grid (2 ms) then upsample
    hop = max(1, int(0.002 * sr))
    coarse = raw_drive[::hop]
    dt = float(hop) / float(sr)
    a_att = 1.0 - math.exp(-dt / max(1e-4, attack_ms / 1000.0))
    a_rel = 1.0 - math.exp(-dt / max(1e-4, release_ms / 1000.0))

    sm = np.empty_like(coarse)
    cur = 0.0
    for i, val in enumerate(coarse):
        coeff = a_att if val > cur else a_rel
        cur = cur + coeff * (float(val) - cur)
        sm[i] = cur

    x_coarse = np.arange(coarse.size, dtype=np.float64) * hop
    x_full = np.arange(n, dtype=np.float64)
    return np.clip(np.interp(x_full, x_coarse, sm), 0.0, 1.0).astype(np.float32)


def _silero_vad_mask(
    voice_mono: np.ndarray,
    sr: int,
    onnx_path: Path | None,
    expected_sha256: str | None,
    *,
    session=None,
) -> np.ndarray:
    """Opt-in CPU-only Silero-VAD v5+ ONNX smoothed speech gate (0 MiB GPU, zero torchaudio)."""
    src_dir = str(REPO_ROOT / "src")
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from chaos_cut.audio import silero_onnx_vad as vad

    arr = np.asarray(voice_mono, dtype=np.float32).reshape(-1)
    if arr.size == 0:
        return np.zeros(0, dtype=np.float32)
    vad_sr = vad.SAMPLE_RATE
    if sr != vad_sr:
        g = math.gcd(int(sr), int(vad_sr))
        arr_16k = signal.resample_poly(arr, int(vad_sr) // g, int(sr) // g).astype(np.float32)
    else:
        arr_16k = arr
    if session is None:
        if onnx_path is None or not expected_sha256:
            raise ValueError("--use-silero-vad requires both --silero-onnx and --silero-sha256 (refusing silent stub fallback)")
        session = vad.load_onnx_session(onnx_path, expected_sha256)
    intervals = vad.speech_intervals(arr_16k, session=session)
    mask = np.zeros(arr.size, dtype=np.float32)
    scale = float(sr) / float(vad_sr)
    for a, b in intervals:
        sa = max(0, min(arr.size, int(round(a * scale))))
        sb = max(sa, min(arr.size, int(round(b * scale))))
        mask[sa:sb] = 1.0
    # Smooth hard 0/1 mask with 10 ms Hann kernel to avoid step clicks in the 1.6-3.4 kHz pocket.
    win = max(3, int(round(0.010 * sr)))
    if win % 2 == 0:
        win += 1
    ker = np.hanning(win).astype(np.float32)
    ker /= max(1e-8, float(ker.sum()))
    return np.clip(np.convolve(mask, ker, mode="same"), 0.0, 1.0).astype(np.float32)


def apply_dynamic_vocal_pocket_arrays(
    bgm: np.ndarray,
    voice_ref: np.ndarray,
    sr: int,
    *,
    pocket_db: float = -4.5,
    f_low_pocket: float = 1600.0,
    f_high_pocket: float = 3400.0,
    use_silero_vad: bool = False,
    silero_onnx: Path | None = None,
    silero_sha256: str | None = None,
    vad_session=None,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Carve `1.6-3.4 kHz` presence band dynamically on `bgm` using `voice_ref` syllable lookahead envelope."""
    bgm_2d = bgm if bgm.ndim == 2 else bgm[:, None]
    n_bgm, ch = bgm_2d.shape
    v_mono = voice_ref.mean(axis=1) if voice_ref.ndim == 2 else voice_ref
    if v_mono.size < n_bgm:
        v_pad = np.zeros(n_bgm, dtype=np.float32)
        v_pad[: v_mono.size] = v_mono
        v_mono = v_pad
    else:
        v_mono = v_mono[:n_bgm]

    env = compute_syllable_presence_envelope(v_mono, sr, lookahead_ms=15.0)
    if use_silero_vad:
        env = env * _silero_vad_mask(v_mono, sr, silero_onnx, silero_sha256, session=vad_session)
    nyq = 0.5 * float(sr)
    sos_hpf = signal.butter(2, min(0.45, 90.0 / nyq), btype="highpass", output="sos")
    sos_lpf = signal.butter(2, min(0.96, 11500.0 / nyq), btype="lowpass", output="sos")
    sos_pocket = signal.butter(
        2,
        [min(0.85, f_low_pocket / nyq), min(0.92, f_high_pocket / nyq)],
        btype="bandpass",
        output="sos",
    )

    cut_lin_delta = (10.0 ** (float(pocket_db) / 20.0)) - 1.0  # negative scalar (e.g. -0.404 for -4.5 dB)
    out_ch: list[np.ndarray] = []
    for c_idx in range(ch):
        sig = bgm_2d[:, c_idx].astype(np.float64)
        sig = signal.sosfiltfilt(sos_hpf, sig)
        sig = signal.sosfiltfilt(sos_lpf, sig)
        pres_band = signal.sosfiltfilt(sos_pocket, sig)
        carved = sig + cut_lin_delta * env.astype(np.float64) * pres_band
        out_ch.append(carved.astype(np.float32))

    out = np.stack(out_ch, axis=1) if bgm.ndim == 2 else out_ch[0]
    active_frac = float(np.mean(env > 0.20))
    return out, {
        "pocketDb": round(float(pocket_db), 3),
        "pocketBandHz": [f_low_pocket, f_high_pocket],
        "lookaheadMs": 15.0,
        "activeDuckDutyCycle": round(active_frac, 4),
        "meanEnvelope": round(float(np.mean(env)), 4),
    }


def _read_any_audio_48k(path: Path, sr: int, stereo: bool = True) -> np.ndarray:
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
        ac = "2" if stereo else "1"
        subprocess.run(
            [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "3", "-i", str(path), "-threads", "4", "-ar", str(sr), "-ac", ac, "-c:a", "pcm_f32le", tmp.name],
            check=True,
            timeout=180,
        )
        arr, _ = sf.read(tmp.name, dtype="float32")
    return arr


def _measure_ebur128_i(wav_path: Path) -> float | None:
    proc = subprocess.run(
        [*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-filter_threads", "3", "-threads", "4", "-i", str(wav_path), "-af", "ebur128", "-f", "null", "-"],
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    txt = proc.stderr or ""
    idx = txt.rfind("Summary:")
    tail = txt[idx:] if idx >= 0 else txt
    for line in tail.splitlines():
        s = line.strip()
        if s.startswith("I:") and "LUFS" in s:
            toks = s.split()
            if len(toks) >= 2:
                try:
                    val = float(toks[1])
                    if math.isfinite(val):
                        return val
                except ValueError:
                    pass
    return None


def process_dynamic_vocal_pocket(
    bgm_in: Path,
    out_wav: Path,
    *,
    voice_ref: Path,
    target_lufs: float | None = None,
    pocket_db: float | None = None,
    use_silero_vad: bool = False,
    silero_onnx: Path | None = None,
    silero_sha256: str | None = None,
) -> dict[str, Any]:
    sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    eff_target = float(house_standards.get("bgm.under_voice_lufs")) if target_lufs is None else float(target_lufs)
    eff_pocket = -4.5 if pocket_db is None else float(pocket_db)

    bgm_arr = _read_any_audio_48k(bgm_in, sr=sr, stereo=True)
    voice_arr = _read_any_audio_48k(voice_ref, sr=sr, stereo=False)
    carved, metrics = apply_dynamic_vocal_pocket_arrays(
        bgm_arr,
        voice_arr,
        sr,
        pocket_db=eff_pocket,
        use_silero_vad=use_silero_vad,
        silero_onnx=silero_onnx,
        silero_sha256=silero_sha256,
    )

    out_wav.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".wav", dir=out_wav.parent, delete=True) as pre_tmp:
        sf.write(pre_tmp.name, carved, sr, subtype="FLOAT")
        meas_i = _measure_ebur128_i(Path(pre_tmp.name))
        gain_db = round(max(-40.0, min(40.0, eff_target - meas_i)), 2) if meas_i is not None else 0.0
        gain_lin = 10.0 ** (gain_db / 20.0)
        leveled = np.clip(carved * gain_lin, -0.985, 0.985).astype(np.float32)
        sf.write(str(out_wav), leveled, sr, subtype="PCM_24")

    return {
        "ok": True,
        "sampleRate": sr,
        "targetLufs": eff_target,
        "linearGainDb": gain_db,
        "output": str(out_wav),
        **metrics,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="15 ms lookahead 1.6-3.4 kHz dynamic vocal-pocket BGM processor.")
    ap.add_argument("bgm_in", type=Path)
    ap.add_argument("out_wav", type=Path)
    ap.add_argument("--voice-ref", type=Path, required=True)
    ap.add_argument("--target-lufs", type=float, default=None)
    ap.add_argument("--pocket-db", type=float, default=None)
    ap.add_argument("--use-silero-vad", action="store_true", help="Opt-in CPU-only Silero-VAD v5+ ONNX speech gate (0 MiB GPU)")
    ap.add_argument("--silero-onnx", type=Path, default=None)
    ap.add_argument("--silero-sha256", default=None)
    args = ap.parse_args(argv)
    if not args.bgm_in.is_file() or not args.voice_ref.is_file():
        print(json.dumps({"ok": False, "error": "bgm_in or --voice-ref not found"}), file=sys.stderr)
        return 2
    rep = process_dynamic_vocal_pocket(
        args.bgm_in,
        args.out_wav,
        voice_ref=args.voice_ref,
        target_lufs=args.target_lufs,
        pocket_db=args.pocket_db,
        use_silero_vad=args.use_silero_vad,
        silero_onnx=args.silero_onnx,
        silero_sha256=args.silero_sha256,
    )
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
