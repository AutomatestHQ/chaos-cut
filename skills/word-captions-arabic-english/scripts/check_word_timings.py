#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Plan-stage caption checker: flag words timed inside silence or shorter than minimum duration (default 80 ms).

Usage:
  check_word_timings.py WORDS.json [--audio voice.wav] [--min-dur-ms 80]
                        [--silent-below-p95-db DB] [--above-floor-db 6] [--out report.json]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts"))
import house_standards  # noqa: E402


def _norm_words(data: Any) -> list[dict[str, Any]]:
    raw = data["words"] if isinstance(data, dict) else data
    if not isinstance(raw, list):
        raise ValueError("words JSON must be a list or a dict with a 'words' list")
    out: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("each word entry must be an object")
        tok = str(item.get("word", item.get("w", "")))
        s = float(item.get("start", item.get("s")))
        e = float(item.get("end", item.get("e")))
        out.append({"word": tok, "start": s, "end": e})
    return out


def _rms_db(seg: np.ndarray) -> float:
    if seg.size == 0:
        return -120.0
    val = float(np.mean(seg.astype(np.float64) ** 2))
    return max(-120.0, 10.0 * math.log10(val + 1e-12))


def _envelope_db(mono: np.ndarray, sr: int, hop_s: float = 0.005, win_s: float = 0.015) -> np.ndarray:
    hop, win = max(1, int(sr * hop_s)), max(2, int(sr * win_s))
    if mono.size == 0:
        return np.array([], dtype=np.float64)
    pad = np.pad(mono.astype(np.float64), (win // 2, win // 2))
    c = np.concatenate([[0.0], np.cumsum(pad * pad)])
    idx = np.arange(0, len(mono), hop)
    e = (c[idx + win] - c[idx]) / win
    return np.maximum(-120.0, 10.0 * np.log10(e + 1e-12))


def check_word_timings(
    words: list[dict[str, Any]] | dict[str, Any],
    audio: np.ndarray | None = None,
    sr: int | None = None,
    *,
    min_dur_ms: float = 80.0,
    silent_below_p95_db: float | None = None,
    above_floor_db: float = 6.0,
) -> dict[str, Any]:
    """Return report flagging words shorter than `min_dur_ms` or timed inside silence."""
    norm = _norm_words(words)
    short_words: list[dict[str, Any]] = []
    silent_words: list[dict[str, Any]] = []
    by_idx: dict[int, dict[str, Any]] = {}

    def _add_violation(idx: int, w: dict[str, Any], reason: str, **extra: Any) -> None:
        rec = by_idx.setdefault(
            idx,
            {
                "index": idx,
                "word": w["word"],
                "start": w["start"],
                "end": w["end"],
                "reasons": [],
            },
        )
        rec["reasons"].append(reason)
        rec.update(extra)

    audio_checked = audio is not None
    if audio_checked and (sr is None or sr <= 0):
        raise ValueError("positive sample rate `sr` is required when `audio` is provided")

    floor_db: float | None = None
    speech_p95_db: float | None = None
    thr_db: float | None = None
    mono: np.ndarray | None = None

    if audio_checked and audio is not None and sr is not None:
        arr = np.asarray(audio, dtype=np.float64)
        mono = arr.mean(axis=1) if arr.ndim == 2 else arr
        below_p95 = (
            float(silent_below_p95_db)
            if silent_below_p95_db is not None
            else float(house_standards.get("asr.qa.silent_word_db_below_p95"))
        )
        env = _envelope_db(mono, sr)
        active = env[env > -115.0]
        if active.size == 0:
            floor_db = -120.0
            speech_p95_db = -120.0
            thr_db = -90.0
        else:
            floor_db = float(np.percentile(active, 10))
            speech_p95_db = float(np.percentile(active, 95))
            if speech_p95_db <= -90.0:
                thr_db = -90.0
            elif speech_p95_db - floor_db >= 12.0:
                thr_db = max(floor_db + above_floor_db, speech_p95_db - below_p95)
            else:
                # Digital-silence pauses leave only voiced frames above -115 dB.
                thr_db = speech_p95_db - below_p95

    for idx, w in enumerate(norm):
        s, e = w["start"], w["end"]
        if not (math.isfinite(s) and math.isfinite(e)):
            dur_ms = 0.0
            item = {"index": idx, "word": w["word"], "start": s, "end": e, "dur_ms": dur_ms}
            short_words.append(item)
            _add_violation(idx, w, "invalid_time", dur_ms=dur_ms)
            continue
        dur_ms = (e - s) * 1000.0
        if dur_ms < min_dur_ms - 1e-6:
            item = {"index": idx, "word": w["word"], "start": round(s, 3), "end": round(e, 3), "dur_ms": round(dur_ms, 2)}
            short_words.append(item)
            _add_violation(idx, w, "short_duration", dur_ms=round(dur_ms, 2))
        if mono is not None and sr is not None and thr_db is not None:
            i0 = max(0, int(round(s * sr)))
            i1 = min(len(mono), int(round(e * sr)))
            if i1 <= i0 or s >= len(mono) / sr or e <= 0.0:
                item = {
                    "index": idx,
                    "word": w["word"],
                    "start": round(s, 3),
                    "end": round(e, 3),
                    "rms_db": -120.0,
                    "threshold_db": round(thr_db, 2),
                }
                silent_words.append(item)
                _add_violation(idx, w, "out_of_bounds", rms_db=-120.0, threshold_db=round(thr_db, 2))
            else:
                rms_db = _rms_db(mono[i0:i1])
                if rms_db < thr_db:
                    item = {
                        "index": idx,
                        "word": w["word"],
                        "start": round(s, 3),
                        "end": round(e, 3),
                        "rms_db": round(rms_db, 2),
                        "threshold_db": round(thr_db, 2),
                    }
                    silent_words.append(item)
                    _add_violation(idx, w, "in_silence", rms_db=round(rms_db, 2), threshold_db=round(thr_db, 2))

    violations = [by_idx[k] for k in sorted(by_idx)]
    result: dict[str, Any] = {
        "ok": not violations,
        "total_words": len(norm),
        "audio_checked": audio_checked,
        "min_dur_ms": float(min_dur_ms),
        "short_words": short_words,
        "silent_words": silent_words,
        "violations": violations,
    }
    if audio_checked and floor_db is not None and speech_p95_db is not None and thr_db is not None:
        result["floor_db"] = round(floor_db, 2)
        result["speech_p95_db"] = round(speech_p95_db, 2)
        result["silence_threshold_db"] = round(thr_db, 2)
    else:
        result["note"] = "audio omitted: pure timing check only (silence energy check skipped)"
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("words", help="Path to words JSON")
    ap.add_argument("--audio", help="Optional WAV path for silence-energy check")
    ap.add_argument("--min-dur-ms", type=float, default=80.0, help="Minimum word duration in ms (default: 80)")
    ap.add_argument("--silent-below-p95-db", type=float, default=None, help="Silence drop below p95 speech dB")
    ap.add_argument("--above-floor-db", type=float, default=6.0, help="Minimum margin above noise floor in dB")
    ap.add_argument("--out", help="Optional JSON report path")
    a = ap.parse_args(argv)

    try:
        raw_words = json.loads(Path(a.words).read_text(encoding="utf-8"))
        audio = None
        sr = None
        if a.audio:
            import soundfile as sf
            audio, sr = sf.read(a.audio, dtype="float32", always_2d=False)
        report = check_word_timings(
            raw_words,
            audio,
            sr,
            min_dur_ms=a.min_dur_ms,
            silent_below_p95_db=a.silent_below_p95_db,
            above_floor_db=a.above_floor_db,
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    txt = json.dumps(report, ensure_ascii=False, indent=1)
    if a.out:
        Path(a.out).write_text(txt + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
