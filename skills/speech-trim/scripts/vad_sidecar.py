#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Streaming PCM VAD sidecar cache, Schmitt-trigger hysteresis, and GCC-PHAT delay estimation.

Clean-room implementation of the cobanov/autocut v0.5.0 (MIT) streaming VAD + hysteresis +
GCC-PHAT multi-mic sync algorithm. Zero GPL FFmpeg sidecars and zero silent model downloads
or scorer fallbacks.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable

import numpy as np

SIDECAR_SCHEMA = "chaoscut/vad-sidecar/v1"
DEFAULT_SR = 16000
DEFAULT_FRAME_SAMPLES = 512  # 32 ms at 16 kHz
STREAM_CHUNK_BYTES = 65536  # 64 KiB
DEFAULT_TIMEOUT_S = 180.0
MIN_EXIT_THRESHOLD = 0.05
HYSTERESIS_DROP = 0.15

# Asymmetric speech padding (pad_before_ms, pad_after_ms) for stops and trailing tails.
LANG_PADS_MS: dict[str, tuple[float, float]] = {
    "ar": (120.0, 220.0),
    "en": (80.0, 140.0),
}

FrameScorer = Callable[[np.ndarray, int], float]


def _nice_prefix() -> list[str]:
    return ["nice", "-n", "10"] if shutil.which("nice") else []


def sha256_file(path: str | Path, chunk_bytes: int = STREAM_CHUNK_BYTES) -> str:
    """Stream-hash file contents so in-place same-size edits invalidate cached sidecars."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            buf = fh.read(chunk_bytes)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def sidecar_paths(media_path: str | Path, cache_dir: str | Path | None = None) -> tuple[Path, Path]:
    """Return (vad_f32_path, meta_json_path) for a media file."""
    src = Path(media_path)
    base_dir = Path(cache_dir) if cache_dir is not None else src.parent
    stem = src.name
    return base_dir / f"{stem}.vad.f32", base_dir / f"{stem}.meta.json"


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp_name, dest)
    except BaseException:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def iter_pcm_frames(
    media_path: str | Path,
    *,
    sr: int = DEFAULT_SR,
    frame_samples: int = DEFAULT_FRAME_SAMPLES,
    chunk_bytes: int = STREAM_CHUNK_BYTES,
    timeout: float = DEFAULT_TIMEOUT_S,
):
    """Single-pass streaming ffmpeg s16le decode yielding normalized float32 frames.

    Yields (frame_f32, valid_samples) where frame_f32 has length `frame_samples` and
    valid_samples <= frame_samples on a zero-padded final partial frame.
    """
    if sr <= 0 or frame_samples <= 0 or chunk_bytes <= 0 or timeout <= 0:
        raise ValueError("sr, frame_samples, chunk_bytes, and timeout must be positive")
    src = Path(media_path)
    if not src.is_file():
        raise FileNotFoundError(f"Media file not found: {src}")
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found in PATH")

    cmd = [
        *_nice_prefix(),
        ffmpeg,
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "2",
        "-i",
        str(src),
        "-vn",
        "-ac",
        "1",
        "-ar",
        str(sr),
        "-f",
        "s16le",
        "-",
    ]
    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    stderr_chunks: list[bytes] = []
    timed_out = threading.Event()

    def _drain_stderr() -> None:
        assert proc.stderr is not None
        while True:
            data = proc.stderr.read(4096)
            if not data:
                break
            stderr_chunks.append(data)

    def _on_timeout() -> None:
        timed_out.set()
        if proc.poll() is None:
            proc.kill()

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    timer = threading.Timer(timeout, _on_timeout)
    err_thread.start()
    timer.start()
    byte_tail = b""
    sample_buf = np.empty(0, dtype=np.int16)
    try:
        assert proc.stdout is not None
        while True:
            raw = proc.stdout.read(chunk_bytes)
            if not raw:
                break
            data = byte_tail + raw
            even_len = len(data) & ~1
            byte_tail = data[even_len:]
            if even_len:
                samples = np.frombuffer(data[:even_len], dtype="<i2")
                if sample_buf.size:
                    sample_buf = np.concatenate((sample_buf, samples))
                else:
                    sample_buf = samples
                while sample_buf.size >= frame_samples:
                    frame = sample_buf[:frame_samples].astype(np.float32) / 32768.0
                    sample_buf = sample_buf[frame_samples:]
                    yield frame, frame_samples
        rc = proc.wait()
        err_thread.join(timeout=5.0)
        if timed_out.is_set():
            raise subprocess.TimeoutExpired(cmd, timeout, stderr=b"".join(stderr_chunks))
        if rc != 0:
            err_msg = b"".join(stderr_chunks).decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"ffmpeg decode failed (exit {rc}): {err_msg}")
        if byte_tail:
            raise ValueError(f"Truncated s16le PCM stream from {src} (odd trailing byte)")
        if sample_buf.size:
            padded = np.zeros(frame_samples, dtype=np.float32)
            padded[: sample_buf.size] = sample_buf.astype(np.float32) / 32768.0
            yield padded, int(sample_buf.size)
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                pass
        err_thread.join(timeout=2.0)
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()


def energy_envelope_scorer(floor_db: float = -45.0, ceil_db: float = -18.0) -> FrameScorer:
    """Deterministic RMS-dBFS frame scorer for unit tests and explicit offline use."""
    if ceil_db <= floor_db:
        raise ValueError("ceil_db must be greater than floor_db")
    span = float(ceil_db - floor_db)

    def _score(frame: np.ndarray, sr: int) -> float:
        del sr
        arr = np.asarray(frame, dtype=np.float32)
        if arr.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(arr * arr)))
        db = 20.0 * math.log10(max(rms, 1e-12))
        return float(np.clip((db - floor_db) / span, 0.0, 1.0))

    _score.scorer_id = f"energy:{floor_db:.2f}:{ceil_db:.2f}"  # type: ignore[attr-defined]
    return _score


def make_silero_onnx_scorer(
    model_path: str | Path,
    *,
    sr: int = DEFAULT_SR,
    providers: list[str] | None = None,
    allow_cpu: bool = False,
) -> FrameScorer:
    """Create a stateful Silero VAD ONNX scorer without downloading or falling back."""
    if sr not in (8000, 16000):
        raise ValueError(f"Silero VAD supports sr=8000 or 16000, got {sr}")
    if providers is None:
        if not allow_cpu:
            raise ValueError(
                "Explicit providers or allow_cpu=True is required for Silero ONNX VAD "
                "(Directive #3: no silent CPU fallback)."
            )
        use_providers = ["CPUExecutionProvider"]
    else:
        if not providers:
            raise ValueError("providers must be a non-empty list when specified")
        use_providers = list(providers)
        if "CPUExecutionProvider" in use_providers and not allow_cpu:
            raise ValueError(
                "CPUExecutionProvider requires explicit allow_cpu=True "
                "(Directive #3: no silent CPU fallback)."
            )
    path = Path(model_path)
    if not path.is_file():
        raise FileNotFoundError(
            f"Silero ONNX model not found at {path}. Auto-download and fallback are disabled."
        )
    try:
        import onnxruntime as ort
    except ImportError as exc:
        raise ImportError(
            "onnxruntime is required for Silero ONNX VAD. Fallback is disabled."
        ) from exc

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    sess = ort.InferenceSession(str(path), sess_options=opts, providers=use_providers)
    non_cpu_requested = [p for p in use_providers if p != "CPUExecutionProvider"]
    if non_cpu_requested:
        active_providers = list(sess.get_providers())
        if not any(p in active_providers for p in non_cpu_requested):
            raise RuntimeError(
                f"Requested ONNX provider(s) {non_cpu_requested} unavailable; "
                f"active providers={active_providers} (silent CPU fallback blocked)"
            )
    input_names = [inp.name for inp in sess.get_inputs()]
    expected_frame = 512 if sr == 16000 else 256
    context_size = 64 if sr == 16000 else 32
    sr_arr = np.array(sr, dtype=np.int64)
    model_hash = sha256_file(path)[:16]

    if {"input", "state", "sr"}.issubset(input_names):
        state_holder = {
            "state": np.zeros((2, 1, 128), dtype=np.float32),
            "ctx": np.zeros(context_size, dtype=np.float32),
        }

        def _reset() -> None:
            state_holder["state"] = np.zeros((2, 1, 128), dtype=np.float32)
            state_holder["ctx"] = np.zeros(context_size, dtype=np.float32)

        def _score_v5(frame: np.ndarray, frame_sr: int) -> float:
            if frame_sr != sr:
                raise ValueError(f"Silero scorer configured for sr={sr}, got {frame_sr}")
            arr = np.asarray(frame, dtype=np.float32)
            if arr.shape != (expected_frame,):
                raise ValueError(f"Expected frame shape ({expected_frame},), got {arr.shape}")
            inp = np.concatenate((state_holder["ctx"], arr))[None, :]
            out, new_state = sess.run(None, {"input": inp, "state": state_holder["state"], "sr": sr_arr})
            state_holder["state"] = new_state
            state_holder["ctx"] = arr[-context_size:].copy()
            return float(np.clip(np.asarray(out).reshape(-1)[0], 0.0, 1.0))

        _score_v5.reset = _reset  # type: ignore[attr-defined]
        _score_v5.scorer_id = f"silero-v5:{model_hash}:{sr}"  # type: ignore[attr-defined]
        return _score_v5

    if {"input", "h", "c", "sr"}.issubset(input_names):
        hc_holder = {
            "h": np.zeros((2, 1, 64), dtype=np.float32),
            "c": np.zeros((2, 1, 64), dtype=np.float32),
        }

        def _reset() -> None:
            hc_holder["h"] = np.zeros((2, 1, 64), dtype=np.float32)
            hc_holder["c"] = np.zeros((2, 1, 64), dtype=np.float32)

        def _score_v4(frame: np.ndarray, frame_sr: int) -> float:
            if frame_sr != sr:
                raise ValueError(f"Silero scorer configured for sr={sr}, got {frame_sr}")
            arr = np.asarray(frame, dtype=np.float32)
            if arr.shape != (expected_frame,):
                raise ValueError(f"Expected frame shape ({expected_frame},), got {arr.shape}")
            out, h_out, c_out = sess.run(
                None,
                {"input": arr[None, :], "h": hc_holder["h"], "c": hc_holder["c"], "sr": sr_arr},
            )
            hc_holder["h"] = h_out
            hc_holder["c"] = c_out
            return float(np.clip(np.asarray(out).reshape(-1)[0], 0.0, 1.0))

        _score_v4.reset = _reset  # type: ignore[attr-defined]
        _score_v4.scorer_id = f"silero-v4:{model_hash}:{sr}"  # type: ignore[attr-defined]
        return _score_v4

    raise ValueError(f"Unsupported Silero ONNX input signature: {input_names}")


def _load_valid_cache(
    vad_path: Path,
    meta_path: Path,
    *,
    content_sha256: str,
    sr: int,
    frame_samples: int,
    scorer_id: str,
) -> tuple[np.ndarray, dict] | None:
    if not (vad_path.is_file() and meta_path.is_file()):
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(meta, dict):
        return None
    expected = {
        "schema": SIDECAR_SCHEMA,
        "content_sha256": content_sha256,
        "sample_rate": sr,
        "frame_samples": frame_samples,
        "scorer_id": scorer_id,
    }
    if any(meta.get(k) != v for k, v in expected.items()):
        return None
    num_frames = meta.get("num_frames")
    if isinstance(num_frames, bool) or not isinstance(num_frames, int) or num_frames < 0:
        return None
    if vad_path.stat().st_size != num_frames * 4:
        return None
    probs = np.fromfile(vad_path, dtype="<f4")
    if probs.size != num_frames or not np.all(np.isfinite(probs)) or np.any((probs < 0.0) | (probs > 1.0)):
        return None
    return probs.astype(np.float32, copy=False), meta


def compute_or_load_vad_probs(
    media_path: str | Path,
    *,
    scorer: FrameScorer | None = None,
    silero_model_path: str | Path | None = None,
    silero_providers: list[str] | None = None,
    allow_cpu: bool = False,
    scorer_id: str | None = None,
    cache_dir: str | Path | None = None,
    sr: int = DEFAULT_SR,
    frame_samples: int = DEFAULT_FRAME_SAMPLES,
    chunk_bytes: int = STREAM_CHUNK_BYTES,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> tuple[np.ndarray, dict, bool]:
    """Compute or load SHA-256 content-keyed `.vad.f32` + `.meta.json` sidecar.

    Returns (probs_f32, meta_dict, cache_hit). Fails loudly if no scorer is configured
    or if Silero ONNX is requested and unavailable.
    """
    if scorer is not None and silero_model_path is not None:
        raise ValueError("Pass either scorer or silero_model_path, not both")
    if scorer is None:
        if silero_model_path is None:
            raise ValueError("Explicit scorer or silero_model_path is required (no silent fallback)")
        scorer = make_silero_onnx_scorer(
            silero_model_path,
            sr=sr,
            providers=silero_providers,
            allow_cpu=allow_cpu,
        )

    eff_scorer_id = scorer_id or getattr(scorer, "scorer_id", None) or f"{type(scorer).__name__}:{getattr(scorer, '__name__', 'fn')}"
    src = Path(media_path)
    if not src.is_file():
        raise FileNotFoundError(f"Media file not found: {src}")
    digest = sha256_file(src, chunk_bytes=chunk_bytes)
    vad_path, meta_path = sidecar_paths(src, cache_dir=cache_dir)

    cached = _load_valid_cache(
        vad_path,
        meta_path,
        content_sha256=digest,
        sr=sr,
        frame_samples=frame_samples,
        scorer_id=eff_scorer_id,
    )
    if cached is not None:
        probs, meta = cached
        return probs, meta, True

    reset_fn = getattr(scorer, "reset", None)
    if callable(reset_fn):
        reset_fn()

    scores: list[float] = []
    total_samples = 0
    for frame, valid in iter_pcm_frames(
        src,
        sr=sr,
        frame_samples=frame_samples,
        chunk_bytes=chunk_bytes,
        timeout=timeout,
    ):
        total_samples += valid
        p = float(scorer(frame, sr))
        if not math.isfinite(p):
            raise ValueError(f"Scorer returned non-finite probability: {p!r}")
        scores.append(min(1.0, max(0.0, p)))

    probs = np.asarray(scores, dtype="<f4")
    meta = {
        "schema": SIDECAR_SCHEMA,
        "content_sha256": digest,
        "sample_rate": sr,
        "frame_samples": frame_samples,
        "frame_ms": (frame_samples * 1000.0) / sr,
        "num_frames": int(probs.size),
        "total_samples": int(total_samples),
        "duration_s": round(total_samples / sr, 6),
        "scorer_id": eff_scorer_id,
        "source_name": src.name,
    }
    _atomic_write_bytes(vad_path, probs.tobytes())
    _atomic_write_bytes(meta_path, (json.dumps(meta, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    return probs.astype(np.float32, copy=False), meta, False


def hysteresis_segments(
    probs: np.ndarray | list[float],
    *,
    frame_ms: float = 32.0,
    threshold: float = 0.5,
    exit_threshold: float | None = None,
) -> list[tuple[float, float]]:
    """O(N) Schmitt-trigger hysteresis: enter >= threshold, exit < max(0.05, threshold - 0.15)."""
    if not (math.isfinite(frame_ms) and frame_ms > 0.0):
        raise ValueError(f"frame_ms must be finite and positive, got {frame_ms!r}")
    enter_thr = float(threshold)
    if not (0.0 < enter_thr <= 1.0):
        raise ValueError(f"threshold must be in (0, 1], got {threshold}")
    exit_thr = max(MIN_EXIT_THRESHOLD, enter_thr - HYSTERESIS_DROP) if exit_threshold is None else float(exit_threshold)
    if not (0.0 <= exit_thr <= enter_thr):
        raise ValueError(f"exit_threshold ({exit_thr}) must be in [0, enter_threshold={enter_thr}]")

    frame_s = frame_ms / 1000.0
    in_speech = False
    start_idx = 0
    out: list[tuple[float, float]] = []
    n = len(probs)
    for i in range(n):
        p = float(probs[i])
        if not math.isfinite(p):
            raise ValueError(f"Non-finite probability at frame {i}: {p!r}")
        if not in_speech and p >= enter_thr:
            in_speech = True
            start_idx = i
        elif in_speech and p < exit_thr:
            in_speech = False
            out.append((start_idx * frame_s, i * frame_s))
    if in_speech:
        out.append((start_idx * frame_s, n * frame_s))
    return out


def merge_close(segments: list[tuple[float, float]], max_gap_s: float) -> list[tuple[float, float]]:
    """Merge adjacent speech spans separated by at most max_gap_s."""
    if not segments:
        return []
    ordered = sorted((float(s), float(e)) for s, e in segments if e > s)
    if not ordered:
        return []
    out = [ordered[0]]
    for s, e in ordered[1:]:
        ps, pe = out[-1]
        if s <= pe + max_gap_s + 1e-12:
            out[-1] = (ps, max(pe, e))
        else:
            out.append((s, e))
    return out


def drop_short(segments: list[tuple[float, float]], min_dur_s: float) -> list[tuple[float, float]]:
    """Drop speech spans shorter than min_dur_s."""
    return [(float(s), float(e)) for s, e in segments if (e - s) >= min_dur_s - 1e-9]


def pad_segments(
    segments: list[tuple[float, float]],
    duration_s: float,
    *,
    pad_before_ms: float,
    pad_after_ms: float,
) -> list[tuple[float, float]]:
    """Apply asymmetric padding clamped to [0, duration_s] and merge resulting overlaps."""
    if duration_s < 0 or pad_before_ms < 0 or pad_after_ms < 0:
        raise ValueError("duration_s, pad_before_ms, and pad_after_ms must be non-negative")
    before_s = pad_before_ms / 1000.0
    after_s = pad_after_ms / 1000.0
    padded = [(max(0.0, float(s) - before_s), min(duration_s, float(e) + after_s)) for s, e in segments if e > s]
    return merge_close(padded, max_gap_s=0.0)


def segments_from_probs(
    probs: np.ndarray | list[float],
    duration_s: float,
    *,
    frame_ms: float = 32.0,
    threshold: float = 0.5,
    exit_threshold: float | None = None,
    merge_close_ms: float = 250.0,
    drop_short_ms: float = 120.0,
    lang: str = "ar",
    pad_before_ms: float | None = None,
    pad_after_ms: float | None = None,
) -> list[tuple[float, float]]:
    """Run hysteresis -> merge_close -> drop_short -> asymmetric clamped padding."""
    if lang not in LANG_PADS_MS and (pad_before_ms is None or pad_after_ms is None):
        raise ValueError(f"Unsupported lang preset {lang!r}; expected one of {sorted(LANG_PADS_MS)}")
    default_before, default_after = LANG_PADS_MS.get(lang, LANG_PADS_MS["ar"])
    pb = default_before if pad_before_ms is None else float(pad_before_ms)
    pa = default_after if pad_after_ms is None else float(pad_after_ms)
    segs = hysteresis_segments(probs, frame_ms=frame_ms, threshold=threshold, exit_threshold=exit_threshold)
    segs = merge_close(segs, max_gap_s=merge_close_ms / 1000.0)
    segs = drop_short(segs, min_dur_s=drop_short_ms / 1000.0)
    return pad_segments(segs, duration_s, pad_before_ms=pb, pad_after_ms=pa)


def gcc_phat_lag_samples(
    ref: np.ndarray,
    target: np.ndarray,
    sr: int,
    *,
    max_tau_s: float | None = None,
) -> int:
    """Estimate integer sample lag of `target` relative to `ref` via FFT GCC-PHAT.

    Positive return value +d means `target[n]` lags `ref[n]` by d samples (target[n] ~= ref[n - d]).
    """
    if sr <= 0:
        raise ValueError(f"Sample rate sr must be positive, got {sr}")
    a = np.asarray(ref, dtype=np.float64)
    b = np.asarray(target, dtype=np.float64)
    if a.ndim != 1 or b.ndim != 1:
        raise ValueError("ref and target must be 1-D mono arrays")
    if a.size == 0 or b.size == 0:
        raise ValueError("ref and target must be non-empty")
    if not (np.all(np.isfinite(a)) and np.all(np.isfinite(b))):
        raise ValueError("ref and target must contain only finite samples")

    n_lin = a.size + b.size - 1
    n_fft = 1 << (n_lin - 1).bit_length()
    spec_a = np.fft.rfft(a, n=n_fft)
    spec_b = np.fft.rfft(b, n=n_fft)
    cross = spec_b * np.conj(spec_a)
    mag = np.abs(cross)
    if float(np.max(mag)) < 1e-12:
        return 0
    cross_phat = cross / np.maximum(mag, 1e-12)
    cc = np.fft.irfft(cross_phat, n=n_fft)

    max_shift = max(0, (n_fft // 2) - 1)
    if max_tau_s is not None:
        if max_tau_s <= 0:
            raise ValueError("max_tau_s must be positive when provided")
        max_shift = min(max_shift, int(round(max_tau_s * sr)))
    if max_shift <= 0:
        return 0
    cc_shifted = np.concatenate((cc[-max_shift:], cc[: max_shift + 1]))
    shift_idx = int(np.argmax(np.abs(cc_shifted)))
    return shift_idx - max_shift


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compute SHA-256 cached VAD sidecar and speech segments.")
    ap.add_argument("--input", required=True, help="Input audio or video file")
    ap.add_argument("--cache-dir", help="Directory for .vad.f32 and .meta.json sidecars (default: beside input)")
    ap.add_argument("--scorer", choices=("silero", "energy"), required=True, help="Explicit scorer backend")
    ap.add_argument("--silero-model", help="Path to local Silero ONNX model (required when --scorer silero)")
    ap.add_argument("--silero-provider", action="append", dest="silero_providers", help="Explicit ONNX Runtime provider (repeatable)")
    ap.add_argument("--allow-cpu", action="store_true", help="Explicitly opt in to CPUExecutionProvider for Silero VAD")
    ap.add_argument("--floor-db", type=float, default=-45.0, help="Energy scorer floor in dBFS")
    ap.add_argument("--ceil-db", type=float, default=-18.0, help="Energy scorer ceiling in dBFS")
    ap.add_argument("--threshold", type=float, default=0.5, help="Hysteresis enter threshold")
    ap.add_argument("--exit-threshold", type=float, help="Hysteresis exit threshold (default: max(0.05, thr-0.15))")
    ap.add_argument("--merge-close-ms", type=float, default=250.0, help="Merge gaps up to this many ms")
    ap.add_argument("--drop-short-ms", type=float, default=120.0, help="Drop segments shorter than this many ms")
    ap.add_argument("--lang", choices=sorted(LANG_PADS_MS), default="ar", help="Default asymmetric pad preset")
    ap.add_argument("--pad-before-ms", type=float, help="Override lead pad in ms")
    ap.add_argument("--pad-after-ms", type=float, help="Override trail pad in ms")
    ap.add_argument("--out-json", help="Optional path to write detected speech segments JSON")
    args = ap.parse_args(argv)

    if args.scorer == "silero":
        if not args.silero_model:
            ap.error("--silero-model is required with --scorer silero (no silent download or fallback)")
        probs, meta, hit = compute_or_load_vad_probs(
            args.input,
            silero_model_path=args.silero_model,
            silero_providers=args.silero_providers,
            allow_cpu=args.allow_cpu,
            cache_dir=args.cache_dir,
        )
    else:
        scorer = energy_envelope_scorer(floor_db=args.floor_db, ceil_db=args.ceil_db)
        probs, meta, hit = compute_or_load_vad_probs(
            args.input,
            scorer=scorer,
            cache_dir=args.cache_dir,
        )

    segs = segments_from_probs(
        probs,
        float(meta["duration_s"]),
        frame_ms=float(meta["frame_ms"]),
        threshold=args.threshold,
        exit_threshold=args.exit_threshold,
        merge_close_ms=args.merge_close_ms,
        drop_short_ms=args.drop_short_ms,
        lang=args.lang,
        pad_before_ms=args.pad_before_ms,
        pad_after_ms=args.pad_after_ms,
    )
    payload = {
        "schema": SIDECAR_SCHEMA,
        "cache_hit": hit,
        "meta": meta,
        "segments": [{"start": round(s, 6), "end": round(e, 6)} for s, e in segs],
    }
    encoded = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if args.out_json:
        _atomic_write_bytes(Path(args.out_json), encoded.encode("utf-8"))
    sys.stdout.write(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
