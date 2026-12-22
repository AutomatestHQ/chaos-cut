#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""28 ms equal-power downbeat-ending music cut aligned to the nearest beat boundary within tolerance.

Preserves existing retro-bgm-sfx scripts. Fails closed if no beat boundary lies within tolerance.
Pure CPU NumPy (zero GPU VRAM).
"""
from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import numpy as np
import soundfile as sf

SCRIPT_DIR = Path(__file__).resolve().parent
RHYTHM_SCRIPTS = SCRIPT_DIR.parents[1] / "automatest-bgm-composer" / "scripts"
if str(RHYTHM_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(RHYTHM_SCRIPTS))

import rhythm_ranker  # noqa: E402

DEFAULT_FADE_MS = 28.0
DEFAULT_TOLERANCE_S = 0.35
DEFAULT_BEATS_PER_BAR = 4


def _load_audio(path: Path) -> tuple[np.ndarray, int]:
    try:
        data, sr = sf.read(str(path), dtype="float64", always_2d=True)
        return data, int(sr)
    except sf.LibsndfileError:
        if not shutil.which("ffmpeg"):
            raise RuntimeError(f"ffmpeg unavailable to decode non-PCM audio: {path}")
        sr = int(rhythm_ranker.HOUSE_SR)
        cmd = [
            *(["nice", "-n", "10"] if shutil.which("nice") else []),
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-filter_threads",
            "3",
            "-threads",
            "4",
            "-i",
            str(path),
            "-ar",
            str(sr),
            "-f",
            "f32le",
            "-",
        ]
        # Probe channels via ffprobe if available, else default stereo.
        ch = 2
        if shutil.which("ffprobe"):
            pr = subprocess.run(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "a:0",
                    "-show_entries",
                    "stream=channels",
                    "-of",
                    "default=nw=1:nk=1",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if pr.returncode == 0 and pr.stdout.strip().isdigit():
                ch = max(1, int(pr.stdout.strip()))
        raw = subprocess.run(cmd, capture_output=True, check=True, timeout=180).stdout
        arr = np.frombuffer(raw, dtype=np.float32).astype(np.float64, copy=False)
        n = (arr.size // ch) * ch
        return arr[:n].reshape(-1, ch), sr


def _select_beat_boundary(
    beats: list[float],
    target_end_s: float,
    tolerance_s: float,
    fade_s: float,
    duration_s: float,
    beats_per_bar: int,
    prefer_downbeat: bool,
) -> tuple[int, float, bool]:
    valid: list[tuple[int, float, bool, float]] = []
    for idx, t in enumerate(beats):
        if t < fade_s or t > duration_s + 1e-9:
            continue
        dist = abs(t - target_end_s)
        if dist <= tolerance_s + 1e-9:
            is_db = (idx % max(1, beats_per_bar)) == 0
            valid.append((idx, min(t, duration_s), is_db, dist))
    if not valid:
        raise ValueError(
            f"no beat boundary within +-{tolerance_s:.3f}s of target_end_s={target_end_s:.3f}s "
            "(refusing hard chop mid-transient)"
        )
    if prefer_downbeat:
        downbeats = [row for row in valid if row[2]]
        if downbeats:
            downbeats.sort(key=lambda r: (r[3], r[1]))
            return downbeats[0][0], downbeats[0][1], True
    valid.sort(key=lambda r: (r[3], r[1]))
    return valid[0][0], valid[0][1], valid[0][2]


def _avoid_mid_transient(
    mono: np.ndarray,
    sr: int,
    cut_sample: int,
    fade_samples: int,
    min_sample: int,
) -> tuple[int, bool]:
    """Check if the final cut sits inside a rising transient peak and pull back to the quiet edge."""
    if cut_sample <= min_sample or fade_samples < 4:
        return cut_sample, False
    guard = min(int(round(0.012 * sr)), max(1, fade_samples // 2))
    lo = max(min_sample, cut_sample - fade_samples)
    hi = min(mono.size, cut_sample + guard)
    if hi - lo < 8:
        return cut_sample, False

    win = max(4, int(round(0.002 * sr)))  # 2 ms energy window
    hop = max(1, win // 2)
    seg = mono[lo:hi]
    n_w = 1 + (seg.size - win) // hop
    if n_w < 3:
        return cut_sample, False
    idx = np.arange(n_w)[:, None] * hop + np.arange(win)[None, :]
    rms = np.sqrt(np.mean(seg[idx] ** 2, axis=1))
    local_med = float(np.median(rms))
    cut_rel = max(0, min(n_w - 1, (cut_sample - lo - win // 2) // hop))
    # Only nudge when the cut sample itself lands on a strong transient spike (> 3x local median).
    cut_energy = float(rms[cut_rel])
    if local_med > 1e-6 and cut_energy > 3.0 * local_med and cut_rel > 0:
        valley_rel = int(np.argmin(rms[: cut_rel + 1]))
        nudged = lo + valley_rel * hop + win // 2
        if nudged >= min_sample:
            return nudged, True
    return cut_sample, False


def cut_music_equal_power(
    audio: np.ndarray,
    sr: int,
    *,
    target_end_s: float,
    bpm: float | None = None,
    phase_s: float | None = None,
    beats_per_bar: int = DEFAULT_BEATS_PER_BAR,
    tolerance_s: float = DEFAULT_TOLERANCE_S,
    fade_ms: float = DEFAULT_FADE_MS,
    prefer_downbeat: bool = True,
) -> tuple[np.ndarray, dict[str, Any]]:
    """Cut audio cleanly to an aligned beat/downbeat boundary with an equal-power fade-out."""
    arr = np.asarray(audio, dtype=np.float64)
    was_1d = arr.ndim == 1
    data = arr[:, None] if was_1d else arr
    if data.ndim != 2 or data.shape[0] == 0:
        raise ValueError("audio must be non-empty 1D or 2D array")
    if sr <= 0:
        raise ValueError("sample rate must be positive")
    if not (math.isfinite(fade_ms) and fade_ms > 0.0):
        raise ValueError("fade_ms must be finite and positive")
    if not (math.isfinite(tolerance_s) and tolerance_s >= 0.0):
        raise ValueError("tolerance_s must be finite and non-negative")

    duration_s = data.shape[0] / float(sr)
    fade_s = fade_ms / 1000.0
    fade_samples = max(2, int(round(fade_s * sr)))
    if fade_samples > data.shape[0]:
        raise ValueError("audio shorter than fade_ms")

    mono = data.mean(axis=1)
    if bpm is None or phase_s is None:
        info = rhythm_ranker.analyze_rhythm(mono, sr=sr)
        bpm_val = float(info["bpm"]) if bpm is None else float(bpm)
        phase_val = float(info["phase_s"]) if phase_s is None else float(phase_s)
    else:
        bpm_val = float(bpm)
        phase_val = float(phase_s)

    beats = rhythm_ranker.estimate_beat_times(duration_s, bpm_val, phase_val)
    beat_idx, beat_s, is_downbeat = _select_beat_boundary(
        beats,
        target_end_s=float(target_end_s),
        tolerance_s=float(tolerance_s),
        fade_s=fade_s,
        duration_s=duration_s,
        beats_per_bar=int(beats_per_bar),
        prefer_downbeat=bool(prefer_downbeat),
    )

    raw_cut_sample = min(data.shape[0], int(round(beat_s * sr)))
    min_sample = max(fade_samples, int(round(max(0.0, beat_s - tolerance_s) * sr)))
    cut_sample, transient_nudged = _avoid_mid_transient(mono, sr, raw_cut_sample, fade_samples, min_sample)
    cut_s = cut_sample / float(sr)
    if abs(cut_s - target_end_s) > tolerance_s + 1e-3:
        cut_sample = raw_cut_sample
        cut_s = cut_sample / float(sr)
        transient_nudged = False

    out = data[:cut_sample].copy()
    # Equal-power cosine fade-out: g(t)^2 + sin^2 == 1, ending at exact 0.0.
    theta = np.linspace(0.0, 0.5 * math.pi, fade_samples, dtype=np.float64)
    curve = np.cos(theta)
    curve[-1] = 0.0
    out[-fade_samples:] *= curve[:, None]

    meta: dict[str, Any] = {
        "bpm": round(bpm_val, 4),
        "phase_s": round(phase_val, 6),
        "target_end_s": round(float(target_end_s), 6),
        "aligned_beat_s": round(beat_s, 6),
        "cut_s": round(cut_s, 6),
        "beat_index": int(beat_idx),
        "is_downbeat": bool(is_downbeat),
        "offset_from_target_s": round(cut_s - float(target_end_s), 6),
        "fade_ms": round(float(fade_ms), 3),
        "fade_samples": int(fade_samples),
        "fade_curve": "equal_power_cos",
        "transient_nudged": bool(transient_nudged),
        "sample_rate": int(sr),
        "end_abs_peak": float(np.max(np.abs(out[-1]))),
    }
    return (out[:, 0] if was_1d else out), meta


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Cut music cleanly on a beat/downbeat with 28 ms equal-power fade-out")
    ap.add_argument("input")
    ap.add_argument("output")
    ap.add_argument("--end-s", type=float, required=True, help="Desired cut end time in seconds")
    ap.add_argument("--bpm", type=float, default=None)
    ap.add_argument("--phase-s", type=float, default=None)
    ap.add_argument("--beats-per-bar", type=int, default=DEFAULT_BEATS_PER_BAR)
    ap.add_argument("--tolerance-s", type=float, default=DEFAULT_TOLERANCE_S)
    ap.add_argument("--fade-ms", type=float, default=DEFAULT_FADE_MS)
    ap.add_argument("--no-prefer-downbeat", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    data, sr = _load_audio(Path(args.input))
    try:
        cut_audio, meta = cut_music_equal_power(
            data,
            sr,
            target_end_s=args.end_s,
            bpm=args.bpm,
            phase_s=args.phase_s,
            beats_per_bar=args.beats_per_bar,
            tolerance_s=args.tolerance_s,
            fade_ms=args.fade_ms,
            prefer_downbeat=not args.no_prefer_downbeat,
        )
    except ValueError as exc:
        print(f"music_cut error: {exc}", file=sys.stderr)
        return 1

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_path), cut_audio.astype(np.float32), sr, subtype="PCM_16")
    if args.json:
        print(json.dumps(meta, indent=2))
    else:
        print(
            f"cut_s={meta['cut_s']:.4f} beat_s={meta['aligned_beat_s']:.4f} "
            f"downbeat={meta['is_downbeat']} fade_ms={meta['fade_ms']:.1f} wrote={out_path}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
