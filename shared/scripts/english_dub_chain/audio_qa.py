#!/usr/bin/env python3
"""Course-dub audio QA gate: HF click/glitch detector and non-speech gap-bed / digital-zero verifier.

Ported from course-dub/scripts/glitch.py and noise_verify.py; thresholds live in
shared/house-standards.json (qa_thresholds.dub_audio_qa).
Usage: audio_qa.py WAV [--spans-json PATH | --lead S --tail S] [--strict] [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import numpy as np
import scipy.signal as ss
import soundfile as sf

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import endub_house  # noqa: E402


def _cfg() -> dict:
    return dict(endub_house.get("qa_thresholds.dub_audio_qa"))


def _read_mono(path: str | Path) -> tuple[np.ndarray, int]:
    x, sr = sf.read(str(path), dtype="float64")
    if x.ndim > 1:
        x = x.mean(axis=1)
    return x, int(sr)


def detect_glitches(x: np.ndarray, sr: int, cfg: dict | None = None) -> list[dict]:
    """Detect high-frequency clicks (> cutoff Hz) whose 1 ms RMS spikes above the local median."""
    c = cfg or _cfg()
    cutoff = float(c["hf_cutoff_hz"])
    if sr <= 2.0 * cutoff or len(x) <= 15:
        return []
    b, a = ss.butter(4, cutoff / (sr / 2.0), "high")
    h = ss.filtfilt(b, a, x)
    win = max(1, int(sr * float(c["hf_window_s"])))
    n = len(h) // win
    if n == 0:
        return []
    e = np.sqrt((h[: n * win].reshape(n, win) ** 2).mean(axis=1)) + 1e-9
    k = int(c["hf_median_kernel"])
    if k % 2 == 0:
        k += 1
    k = min(k, n if n % 2 == 1 else max(1, n - 1))
    med = ss.medfilt(e, k) + 1e-6 if k >= 3 else np.median(e) + 1e-6
    ratio_db = 20.0 * np.log10(e / med)
    level_db = 20.0 * np.log10(e)
    thr_db = float(c["glitch_thresh_db"])
    min_lvl = float(c["glitch_min_level_dbfs"])
    min_gap = int(c["glitch_min_gap_windows"])
    idx = np.where((ratio_db > thr_db) & (level_db > min_lvl))[0]
    out: list[dict] = []
    last_i = None
    for i in idx:
        ii = int(i)
        if last_i is None or ii - last_i > min_gap:
            out.append({
                "time_s": round(ii * win / sr, 3),
                "ratio_db": round(float(ratio_db[ii]), 1),
                "level_dbfs": round(float(level_db[ii]), 1),
            })
            last_i = ii
    return out


def _load_spans(spans_json: str | Path) -> list[tuple[float, float]]:
    data = json.loads(Path(spans_json).read_text(encoding="utf-8"))
    if isinstance(data, dict) and "table" in data:
        return [
            (float(r["en_onset_s"]) - 0.06, float(r["en_onset_s"]) + float(r["en_dur_s"]) + 0.05)
            for r in data["table"]
        ]
    rows = data.get("spans", data) if isinstance(data, dict) else data
    return [(float(r["start"]), float(r["end"])) for r in rows]


def verify_gap_bed(
    x: np.ndarray,
    sr: int,
    speech_spans: list[tuple[float, float]],
    cfg: dict | None = None,
) -> dict:
    """Measure non-speech gap frames against the room-tone median and digital-zero floor."""
    c = cfg or _cfg()
    frame_s = float(c["gap_frame_s"])
    f = max(1, int(frame_s * sr))
    n = len(x) // f
    if n == 0:
        return {"gap_frames": 0, "bed_median_dbfs": None, "digital_zero_frames": 0, "burst_frames": []}
    e = 20.0 * np.log10(np.sqrt((x[: n * f].reshape(n, f) ** 2).mean(axis=1)) + 1e-12)
    t = np.arange(n) * frame_s
    gap_mask = np.array(
        [not any(float(tt) < b and (float(tt) + frame_s) > a for a, b in speech_spans) for tt in t],
        dtype=bool,
    )
    if not gap_mask.any():
        return {"gap_frames": 0, "bed_median_dbfs": None, "digital_zero_frames": 0, "burst_frames": []}
    g = e[gap_mask]
    bed_med = float(np.median(g))
    burst_lim = bed_med + float(c["gap_burst_above_bed_db"])
    dz_lim = float(c["digital_zero_dbfs"])
    bursts = [
        {"time_s": round(float(tt), 2), "dbfs": round(float(val), 1)}
        for tt, val, is_gap in zip(t, e, gap_mask)
        if is_gap and float(val) > burst_lim
    ]
    return {
        "gap_frames": int(gap_mask.sum()),
        "gap_s": round(float(gap_mask.sum() * float(c["gap_frame_s"])), 2),
        "bed_median_dbfs": round(bed_med, 1),
        "p5_dbfs": round(float(np.percentile(g, 5)), 1),
        "p95_dbfs": round(float(np.percentile(g, 95)), 1),
        "digital_zero_frames": int((g < dz_lim).sum()),
        "burst_frames": bursts,
    }


def check_file(
    wav_path: str | Path,
    *,
    spans_json: str | Path | None = None,
    lead_s: float | None = None,
    tail_s: float | None = None,
) -> dict:
    """Run glitch and optional gap-bed checks on a WAV file."""
    cfg = _cfg()
    x, sr = _read_mono(wav_path)
    dur_s = len(x) / sr if sr else 0.0
    glitches = detect_glitches(x, sr, cfg)
    spans: list[tuple[float, float]] | None = None
    if spans_json:
        spans = _load_spans(spans_json)
    elif lead_s is not None or tail_s is not None:
        ld = float(lead_s or 0.0)
        tl = float(tail_s or 0.0)
        if dur_s > ld + tl:
            spans = [(ld, dur_s - tl)]
    gap = verify_gap_bed(x, sr, spans, cfg) if spans is not None else None
    passed = len(glitches) == 0 and (
        gap is None or (gap["digital_zero_frames"] == 0 and len(gap["burst_frames"]) == 0)
    )
    return {
        "file": str(wav_path),
        "sample_rate_hz": sr,
        "dur_s": round(dur_s, 3),
        "glitches": glitches,
        "gap_bed": gap,
        "passed": passed,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Dub audio QA: HF glitch and non-speech gap-bed checks.")
    ap.add_argument("wav")
    ap.add_argument("--spans-json", default=None)
    ap.add_argument("--lead", type=float, default=None, help="Lead room-tone seconds (for single-line mixes)")
    ap.add_argument("--tail", type=float, default=None, help="Tail room-tone seconds (for single-line mixes)")
    ap.add_argument("--strict", action="store_true", help="Exit 1 when glitches or gap anomalies are found")
    ap.add_argument("--json", action="store_true", dest="as_json", help="Print compact JSON")
    args = ap.parse_args(argv)
    report = check_file(args.wav, spans_json=args.spans_json, lead_s=args.lead, tail_s=args.tail)
    print(json.dumps(report, indent=None if args.as_json else 2))
    return 0 if (not args.strict or report["passed"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
