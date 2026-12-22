#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Bounded 5-pass reference-clip clarity selector for un-transcribed TTS cloning audio.

Clean-room design (issue #192): when no reference transcript is supplied, scans at most
75.0 s across at most MAX_PASSES = 5 windows of 15.0 s, scores SNR, clipping penalty,
active-speech ratio, and an optional caller-supplied ASR confidence callback, then
deterministically selects the clearest passage.

Pure NumPy signal analysis; does not load GPU models or fall back silently to CPU ASR.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any, Callable

import numpy as np

WINDOW_SECONDS = 15.0
MAX_PASSES = 5
MAX_SCAN_SECONDS = WINDOW_SECONDS * MAX_PASSES
FRAME_SECONDS = 0.02
CLIP_THRESHOLD = 0.999
EPS = 1e-10

AsrConfidenceFn = Callable[[np.ndarray, int, float, float], float]

_ENGINE_REF_METADATA: dict[str, dict[str, Any]] = {
    "chatterbox-nano": {
        "engine_id": "chatterbox-nano",
        "max_ref_seconds": 15.0,
        "ref_strategy": "single_clean_clip",
    },
    "qwen3-tts-1.7b": {
        "engine_id": "qwen3-tts-1.7b",
        "max_ref_seconds": 15.0,
        "ref_strategy": "icl_reference_clip",
    },
    "english-clone": {
        "engine_id": "english-clone",
        "max_ref_seconds": 26.0,
        "ref_strategy": "trimmed_clean_take",
    },
}


def get_engine_ref_metadata(engine_id: str) -> dict[str, Any]:
    """Return dynamic reference-clip metadata for a known TTS engine id."""
    if not isinstance(engine_id, str) or not engine_id.strip():
        raise ValueError("engine_id must be a non-empty string")
    key = engine_id.strip().lower()
    meta = _ENGINE_REF_METADATA.get(key)
    if meta is None:
        known = ", ".join(sorted(_ENGINE_REF_METADATA))
        raise ValueError(f"Unknown TTS engine_id {engine_id!r}; expected one of: {known}")
    return dict(meta)


def _to_mono_float32(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
        raise ValueError(f"sample_rate must be a positive integer, got {sample_rate!r}")
    arr = np.asarray(samples, dtype=np.float32)
    if arr.ndim == 2:
        arr = arr.mean(axis=1, dtype=np.float32)
    elif arr.ndim != 1:
        raise ValueError(f"samples must be 1D mono or 2D frames x channels, got shape {arr.shape}")
    if arr.size == 0:
        raise ValueError("samples must not be empty")
    if not np.all(np.isfinite(arr)):
        raise ValueError("samples must contain only finite values")
    return arr


def _build_windows(
    duration_s: float,
    window_s: float = WINDOW_SECONDS,
    max_passes: int = MAX_PASSES,
    max_scan_seconds: float = MAX_SCAN_SECONDS,
) -> list[tuple[float, float]]:
    if not math.isfinite(window_s) or window_s <= 0.0:
        raise ValueError(f"window_s must be positive and finite, got {window_s!r}")
    if isinstance(max_passes, bool) or not isinstance(max_passes, int) or not (1 <= max_passes <= MAX_PASSES):
        raise ValueError(f"max_passes must be an integer in [1, {MAX_PASSES}], got {max_passes!r}")
    if not math.isfinite(max_scan_seconds) or max_scan_seconds <= 0.0:
        raise ValueError(f"max_scan_seconds must be positive and finite, got {max_scan_seconds!r}")

    scan_limit = min(duration_s, float(max_scan_seconds), window_s * max_passes)
    if scan_limit <= window_s:
        return [(0.0, round(scan_limit, 6))]

    windows: list[tuple[float, float]] = []
    start = 0.0
    while len(windows) < max_passes and start + window_s <= scan_limit + 1e-9:
        end = min(scan_limit, start + window_s)
        windows.append((round(start, 6), round(end, 6)))
        start += window_s

    last_end = windows[-1][1]
    if len(windows) < max_passes and scan_limit - last_end > 1e-6:
        tail_start = max(0.0, scan_limit - window_s)
        if tail_start > windows[-1][0] + 1e-6:
            windows.append((round(tail_start, 6), round(scan_limit, 6)))

    return windows[:max_passes]


def score_window(
    samples: np.ndarray,
    sample_rate: int,
    *,
    start_s: float = 0.0,
    end_s: float | None = None,
    asr_confidence: float | None = None,
) -> dict[str, Any]:
    """Score one audio window for reference-clip clarity."""
    mono = _to_mono_float32(samples, sample_rate)
    if asr_confidence is not None:
        if isinstance(asr_confidence, bool) or not isinstance(asr_confidence, (int, float)):
            raise ValueError(f"asr_confidence must be a float in [0.0, 1.0], got {asr_confidence!r}")
        asr_conf = float(asr_confidence)
        if not math.isfinite(asr_conf) or not (0.0 <= asr_conf <= 1.0):
            raise ValueError(f"asr_confidence must be finite in [0.0, 1.0], got {asr_confidence!r}")
    else:
        asr_conf = None

    duration_s = float(mono.size) / float(sample_rate)
    win_end_s = float(end_s) if end_s is not None else start_s + duration_s

    frame_len = max(1, int(round(FRAME_SECONDS * sample_rate)))
    n_frames = mono.size // frame_len
    if n_frames >= 1:
        framed = mono[: n_frames * frame_len].reshape(n_frames, frame_len)
        frame_rms = np.sqrt(np.mean(framed * framed, axis=1) + EPS)
    else:
        frame_rms = np.array([float(np.sqrt(np.mean(mono * mono) + EPS))], dtype=np.float32)

    frame_db = 20.0 * np.log10(np.maximum(frame_rms, EPS))
    peak_amp = float(np.max(np.abs(mono)))
    p10_db = float(np.percentile(frame_db, 10))
    p90_db = float(np.percentile(frame_db, 90))

    if p90_db < -60.0 or peak_amp < 1e-3:
        active_ratio = 0.0
        snr_db = 0.0
    else:
        active_thresh_db = max(p10_db + 6.0, p90_db - 25.0, -50.0)
        active_mask = frame_db >= active_thresh_db
        active_ratio = float(np.mean(active_mask))
        if np.any(active_mask):
            speech_db = float(np.median(frame_db[active_mask]))
            snr_db = float(np.clip(speech_db - p10_db, 0.0, 60.0))
        else:
            snr_db = 0.0

    clipped_samples = int(np.sum(np.abs(mono) >= CLIP_THRESHOLD))
    clip_ratio = float(clipped_samples) / float(mono.size)
    snr_norm = float(np.clip(snr_db / 40.0, 0.0, 1.0))
    activity_norm = float(np.clip(active_ratio / 0.6, 0.0, 1.0))
    clip_penalty = float(np.clip(clip_ratio * 50.0, 0.0, 1.0))

    if asr_conf is None:
        raw_score = 0.55 * snr_norm + 0.35 * activity_norm - 0.60 * clip_penalty
    else:
        raw_score = 0.45 * snr_norm + 0.25 * activity_norm + 0.30 * asr_conf - 0.60 * clip_penalty

    return {
        "start_s": round(float(start_s), 6),
        "end_s": round(win_end_s, 6),
        "duration_s": round(duration_s, 6),
        "snr_db": round(snr_db, 4),
        "active_speech_ratio": round(active_ratio, 6),
        "clipped_samples": clipped_samples,
        "clip_ratio": round(clip_ratio, 6),
        "clip_penalty": round(clip_penalty, 6),
        "asr_confidence": None if asr_conf is None else round(asr_conf, 6),
        "score": round(float(raw_score), 6),
    }


def select_reference_clip(
    samples: np.ndarray,
    sample_rate: int,
    *,
    engine_id: str | None = None,
    window_s: float = WINDOW_SECONDS,
    max_passes: int = MAX_PASSES,
    max_scan_seconds: float = MAX_SCAN_SECONDS,
    asr_confidence_fn: AsrConfidenceFn | None = None,
) -> dict[str, Any]:
    """Deterministically select the clearest bounded passage from un-transcribed audio."""
    mono = _to_mono_float32(samples, sample_rate)
    engine_meta = get_engine_ref_metadata(engine_id) if engine_id is not None else None
    duration_s = float(mono.size) / float(sample_rate)
    windows = _build_windows(
        duration_s,
        window_s=window_s,
        max_passes=max_passes,
        max_scan_seconds=max_scan_seconds,
    )

    candidates: list[dict[str, Any]] = []
    for pass_idx, (start_s, end_s) in enumerate(windows):
        i0 = max(0, int(round(start_s * sample_rate)))
        i1 = min(mono.size, int(round(end_s * sample_rate)))
        if i1 <= i0:
            continue
        seg = mono[i0:i1]
        asr_conf = None
        if asr_confidence_fn is not None:
            asr_conf = asr_confidence_fn(seg, sample_rate, start_s, end_s)
        entry = score_window(
            seg,
            sample_rate,
            start_s=start_s,
            end_s=end_s,
            asr_confidence=asr_conf,
        )
        entry["pass_index"] = pass_idx
        candidates.append(entry)

    if not candidates:
        raise ValueError("No non-empty windows available for reference-clip selection")

    best = min(
        candidates,
        key=lambda c: (-c["score"], c["clip_ratio"], -c["snr_db"], c["start_s"]),
    )
    result: dict[str, Any] = {
        "selected": best,
        "passes_used": len(candidates),
        "max_passes": max_passes,
        "scanned_seconds": round(max(c["end_s"] for c in candidates), 6),
        "audio_duration_s": round(duration_s, 6),
        "window_seconds": float(window_s),
        "candidates": candidates,
    }
    if engine_meta is not None:
        result["engine_metadata"] = engine_meta
    return result


def select_reference_clip_from_wav(
    wav_path: str | Path,
    *,
    engine_id: str | None = None,
    window_s: float = WINDOW_SECONDS,
    max_passes: int = MAX_PASSES,
    max_scan_seconds: float = MAX_SCAN_SECONDS,
    asr_confidence_fn: AsrConfidenceFn | None = None,
) -> dict[str, Any]:
    """Load a WAV file via soundfile and run bounded reference-clip selection."""
    import soundfile as sf

    samples, sr = sf.read(str(wav_path), dtype="float32", always_2d=False)
    out = select_reference_clip(
        samples,
        int(sr),
        engine_id=engine_id,
        window_s=window_s,
        max_passes=max_passes,
        max_scan_seconds=max_scan_seconds,
        asr_confidence_fn=asr_confidence_fn,
    )
    out["source_wav"] = str(wav_path)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Bounded 5-pass reference-clip clarity selector.")
    ap.add_argument("wav", help="Path to source audio WAV file (no transcript supplied).")
    ap.add_argument("--engine", default=None, help="Optional TTS engine id for metadata.")
    ap.add_argument("--window-s", type=float, default=WINDOW_SECONDS)
    ap.add_argument("--max-passes", type=int, default=MAX_PASSES)
    ap.add_argument("--max-scan-s", type=float, default=MAX_SCAN_SECONDS)
    ap.add_argument("--out", default=None, help="Optional JSON output path.")
    args = ap.parse_args(argv)

    result = select_reference_clip_from_wav(
        args.wav,
        engine_id=args.engine,
        window_s=args.window_s,
        max_passes=args.max_passes,
        max_scan_seconds=args.max_scan_s,
    )
    payload = json.dumps(result, indent=2)
    if args.out:
        Path(args.out).write_text(payload + "\n", encoding="utf-8")
    print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
