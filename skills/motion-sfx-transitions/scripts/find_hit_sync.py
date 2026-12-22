#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""MAD-normalized muxed-audio cross-correlation SFX sync verifier.

Measures lag in frames/ms between expected SFX hit cue(s) and a rendered audio/video track.
Exits 0 when every cue aligns within tolerance and meets match thresholds, else exit 1.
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
HOUSE_SCRIPTS = SCRIPT_DIR.parents[2] / "shared" / "scripts"
if str(HOUSE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(HOUSE_SCRIPTS))

import house_standards  # noqa: E402

HOUSE_SR = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
MAD_SCALE = 1.4826
DEFAULT_FPS = 30.0
DEFAULT_TOLERANCE_FRAMES = 0.5
DEFAULT_MAX_LAG_FRAMES = 10
DEFAULT_MIN_CORR = 0.50
DEFAULT_MIN_MAD_Z = 5.0


def _decode_ffmpeg_mono(path: Path, sr: int) -> np.ndarray:
    if not shutil.which("ffmpeg"):
        raise RuntimeError(f"ffmpeg unavailable to decode muxed audio: {path}")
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
        "-ac",
        "1",
        "-ar",
        str(sr),
        "-f",
        "f32le",
        "-",
    ]
    raw = subprocess.run(cmd, capture_output=True, check=True, timeout=180).stdout
    return np.frombuffer(raw, dtype=np.float32).astype(np.float64, copy=False)


def _resample_linear(x: np.ndarray, src_sr: int, dst_sr: int) -> np.ndarray:
    if src_sr == dst_sr or x.size == 0:
        return x.copy()
    n_out = max(1, int(round(x.size * dst_sr / src_sr)))
    pos = np.linspace(0.0, max(0.0, float(x.size - 1)), n_out)
    return np.interp(pos, np.arange(x.size, dtype=np.float64), x)


def load_mono(path: str | Path, target_sr: int = HOUSE_SR) -> np.ndarray:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"audio/video file not found: {p}")
    try:
        data, sr = sf.read(str(p), dtype="float64", always_2d=True)
        return _resample_linear(data.mean(axis=1), int(sr), target_sr)
    except sf.LibsndfileError:
        return _decode_ffmpeg_mono(p, target_sr)


def rms_envelope_1ms(x: np.ndarray, sr: int = HOUSE_SR) -> np.ndarray:
    block = max(1, sr // 1000)
    n = x.size // block
    if n == 0:
        return np.zeros(0, dtype=np.float64)
    frames = x[: n * block].reshape(n, block)
    return np.sqrt(np.mean(frames * frames, axis=1))


def _mad_norm(v: np.ndarray) -> tuple[np.ndarray, str]:
    med = float(np.median(v))
    centered = v - med
    mad = float(np.median(np.abs(centered)))
    scale = MAD_SCALE * mad
    peak = float(np.max(np.abs(centered))) if centered.size else 0.0
    if scale > 1e-6 * max(peak, 1e-9):
        return centered / scale, "mad"
    std = float(np.sqrt(np.mean(centered * centered))) if centered.size else 0.0
    if std > 1e-12:
        return centered / std, "std_fallback"
    return np.zeros_like(v, dtype=np.float64), "flat"


def measure_hit_sync(
    render_audio: np.ndarray,
    sfx_audio: np.ndarray,
    expected_s: float,
    *,
    sr: int = HOUSE_SR,
    fps: float = DEFAULT_FPS,
    max_lag_frames: int = DEFAULT_MAX_LAG_FRAMES,
    tolerance_frames: float = DEFAULT_TOLERANCE_FRAMES,
    min_corr: float = DEFAULT_MIN_CORR,
    min_mad_z: float = DEFAULT_MIN_MAD_Z,
    max_template_ms: int = 400,
) -> dict[str, Any]:
    """Cross-correlate MAD-normalized 1 ms envelopes to measure SFX lag in ms and frames."""
    if fps <= 0.0:
        raise ValueError("fps must be positive")
    render_env = rms_envelope_1ms(np.asarray(render_audio, dtype=np.float64).ravel(), sr=sr)
    sfx_env = rms_envelope_1ms(np.asarray(sfx_audio, dtype=np.float64).ravel(), sr=sr)
    if sfx_env.size == 0 or float(np.max(sfx_env)) <= 1e-9:
        return {
            "ok": False,
            "reason": "empty_or_silent_sfx_template",
            "expected_s": round(float(expected_s), 6),
            "expected_frame": round(float(expected_s) * fps, 3),
            "lag_ms": None,
            "lag_frames": None,
            "corr": 0.0,
            "mad_z": 0.0,
            "norm_mode": "flat",
        }

    tpl_len = max(10, min(sfx_env.size, int(max_template_ms)))
    tpl_raw = sfx_env[:tpl_len]
    tpl_norm, tpl_mode = _mad_norm(tpl_raw)
    tpl_l2 = float(np.linalg.norm(tpl_norm))
    if tpl_l2 <= 1e-12:
        return {
            "ok": False,
            "reason": "flat_sfx_template",
            "expected_s": round(float(expected_s), 6),
            "expected_frame": round(float(expected_s) * fps, 3),
            "lag_ms": None,
            "lag_frames": None,
            "corr": 0.0,
            "mad_z": 0.0,
            "norm_mode": tpl_mode,
        }

    max_lag_ms = max(1, int(math.ceil((max_lag_frames / float(fps)) * 1000.0)))
    exp_ms = int(round(float(expected_s) * 1000.0))
    lags: list[int] = []
    corrs: list[float] = []
    norm_mode = tpl_mode

    for lag_ms in range(-max_lag_ms, max_lag_ms + 1):
        start = exp_ms + lag_ms
        if start < 0:
            continue
        n = min(tpl_len, render_env.size - start)
        if n < min(10, tpl_len):
            continue
        win_norm, w_mode = _mad_norm(render_env[start : start + n])
        if w_mode == "std_fallback" and norm_mode == "mad":
            norm_mode = "mad_with_std_fallback"
        t_slice = tpl_norm[:n]
        denom = float(np.linalg.norm(win_norm) * np.linalg.norm(t_slice))
        score = float(np.dot(win_norm, t_slice) / denom) if denom > 1e-12 else 0.0
        lags.append(lag_ms)
        corrs.append(score)

    if not corrs:
        return {
            "ok": False,
            "reason": "search_window_out_of_bounds",
            "expected_s": round(float(expected_s), 6),
            "expected_frame": round(float(expected_s) * fps, 3),
            "lag_ms": None,
            "lag_frames": None,
            "corr": 0.0,
            "mad_z": 0.0,
            "norm_mode": norm_mode,
        }

    corr_arr = np.asarray(corrs, dtype=np.float64)
    best_i = int(np.argmax(corr_arr))
    best_lag_ms = lags[best_i]
    best_corr = float(corr_arr[best_i])
    med = float(np.median(corr_arr))
    mad = float(np.median(np.abs(corr_arr - med)))
    scale = MAD_SCALE * mad
    if scale <= 1e-9:
        scale = float(np.std(corr_arr))
    mad_z = (best_corr - med) / scale if scale > 1e-9 else 0.0
    lag_frames = (best_lag_ms / 1000.0) * fps

    reasons: list[str] = []
    if best_corr < min_corr:
        reasons.append(f"corr {best_corr:.3f} < min_corr {min_corr:.3f}")
    if mad_z < min_mad_z:
        reasons.append(f"mad_z {mad_z:.2f} < min_mad_z {min_mad_z:.2f}")
    frame_ms = 1000.0 / float(fps)
    if abs(lag_frames) + 1e-9 >= 1.0 or abs(float(best_lag_ms)) + 1e-9 >= math.floor(frame_ms) or abs(lag_frames) + 1e-9 >= tolerance_frames:
        reasons.append(
            f"|lag_frames| {abs(lag_frames):.2f} exceeds 1-frame sync gate (tolerance {tolerance_frames:.2f})"
        )

    return {
        "ok": len(reasons) == 0,
        "reason": "; ".join(reasons) if reasons else "ok",
        "expected_s": round(float(expected_s), 6),
        "expected_frame": round(float(expected_s) * fps, 3),
        "lag_ms": int(best_lag_ms),
        "lag_frames": round(lag_frames, 3),
        "corr": round(best_corr, 4),
        "mad_z": round(mad_z, 3),
        "norm_mode": norm_mode,
    }


def _build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="MAD-normalized SFX hit sync verifier")
    ap.add_argument("render", help="Rendered audio/video file")
    ap.add_argument("sfx", nargs="?", help="Reference SFX audio file (single-cue mode)")
    ap.add_argument("--cues", default=None, help="JSON cue list file (batch mode)")
    ap.add_argument("--sfx-root", default=".", help="Base directory for cue 'sound' paths")
    ap.add_argument("--frame", type=float, default=None, help="Expected hit frame (single-cue mode)")
    ap.add_argument("--expected-s", type=float, default=None, help="Expected hit time in seconds (single-cue mode)")
    ap.add_argument("--fps", type=float, default=DEFAULT_FPS)
    ap.add_argument("--tolerance-frames", type=float, default=DEFAULT_TOLERANCE_FRAMES)
    ap.add_argument("--max-lag-frames", type=int, default=DEFAULT_MAX_LAG_FRAMES)
    ap.add_argument("--min-corr", type=float, default=DEFAULT_MIN_CORR)
    ap.add_argument("--min-mad-z", type=float, default=DEFAULT_MIN_MAD_Z)
    ap.add_argument("--json", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    render_audio = load_mono(args.render, target_sr=HOUSE_SR)
    rows: list[dict[str, Any]] = []

    if args.cues:
        raw = json.loads(Path(args.cues).read_text(encoding="utf-8"))
        cues = raw.get("cues", []) if isinstance(raw, dict) else list(raw)
        if not cues:
            print("find_hit_sync error: empty cue list", file=sys.stderr)
            return 2
        root = Path(args.sfx_root)
        for c in cues:
            sfx_path = root / str(c["sound"])
            sfx_audio = load_mono(sfx_path, target_sr=HOUSE_SR)
            exp_s = float(c["expected_s"]) if "expected_s" in c else float(c["frame"]) / float(args.fps)
            res = measure_hit_sync(
                render_audio,
                sfx_audio,
                exp_s,
                sr=HOUSE_SR,
                fps=args.fps,
                max_lag_frames=args.max_lag_frames,
                tolerance_frames=args.tolerance_frames,
                min_corr=args.min_corr,
                min_mad_z=args.min_mad_z,
            )
            res["event"] = c.get("event")
            res["sound"] = str(c["sound"])
            rows.append(res)
    else:
        if not args.sfx or (args.frame is None and args.expected_s is None):
            print("find_hit_sync error: provide SFX plus --frame or --expected-s, or use --cues", file=sys.stderr)
            return 2
        exp_s = float(args.expected_s) if args.expected_s is not None else float(args.frame) / float(args.fps)
        sfx_audio = load_mono(args.sfx, target_sr=HOUSE_SR)
        res = measure_hit_sync(
            render_audio,
            sfx_audio,
            exp_s,
            sr=HOUSE_SR,
            fps=args.fps,
            max_lag_frames=args.max_lag_frames,
            tolerance_frames=args.tolerance_frames,
            min_corr=args.min_corr,
            min_mad_z=args.min_mad_z,
        )
        res["sound"] = str(args.sfx)
        rows.append(res)

    ok = all(r["ok"] for r in rows)
    report = {
        "ok": ok,
        "fps": args.fps,
        "tolerance_frames": args.tolerance_frames,
        "max_lag_frames": args.max_lag_frames,
        "min_corr": args.min_corr,
        "min_mad_z": args.min_mad_z,
        "cues": rows,
    }
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for r in rows:
            print(
                f"sound={r.get('sound')} lag_frames={r['lag_frames']} lag_ms={r['lag_ms']} "
                f"corr={r['corr']:.3f} mad_z={r['mad_z']:.2f} status={'PASS' if r['ok'] else 'FAIL'} ({r['reason']})"
            )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
