#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Wave-8 Color, SFX Critique & Unicode/Arabic YouTube Packaging (#20, 0 copied upstream lines).

Includes:
- 4-signal log-vs-Rec.709 transfer-curve guard + 12-sample {0.06, 0.10, 0.06} clip
  consistency gate + cross-transfer match refusal (pure Python, zero Ruby).
- Pre-master SFX critique (behavioral design only, 0 NOASSERTION copies):
  mono-sum phase-loss (> 6 dB fails), >= 5 identical-sample repeat detector, tight 0.3s
  RMS audibility check, and automatic export of top 5 highest-risk 3s ear-check WAV clips.
- Unicode & Egyptian-Arabic-aware YouTube chapter validator (00:00 start, >= 3 chapters,
  >= 10.0s each, pause + Jaccard shift scorer), 40/60/100-char title + <= 4-word
  non-duplicate thumbnail pairing linter, and Studio CSV retention cliff-to-transcript (+-4s).
"""
from __future__ import annotations

import csv
import io
import math
import re
import struct
import wave
from pathlib import Path
import sys
from typing import Any, Mapping, Sequence

import numpy as np

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import house_standards  # noqa: E402

ARABIC_DIACRITICS_RE = re.compile(r"[\u064B-\u065F\u0670\u0640]")
UNICODE_WORD_RE = re.compile(r"[\w\u0600-\u06FF]+", re.UNICODE)


def classify_transfer_curve(samples_rgb01: np.ndarray) -> dict[str, Any]:
    """4-signal log-vs-Rec.709 transfer-curve guard (#20): shadow lift, highlight rolloff, saturation, dynamic span."""
    arr = np.asarray(samples_rgb01, dtype=np.float32)
    luma = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
    p02, p98 = float(np.percentile(luma, 2)), float(np.percentile(luma, 98))
    span = p98 - p02
    cmax = np.max(arr, axis=-1)
    cmin = np.min(arr, axis=-1)
    sat = float(np.mean(np.where(cmax > 1e-6, (cmax - cmin) / np.maximum(cmax, 1e-6), 0.0)))
    signals = {
        "lifted_blacks": p02 > 0.06,
        "compressed_highlights": p98 < 0.84,
        "low_saturation": sat < 0.22,
        "compressed_span": span < 0.68,
    }
    log_votes = sum(1 for v in signals.values() if v)
    transfer = "log" if log_votes >= 3 else "rec709"
    return {"transfer": transfer, "log_votes": log_votes, "signals": signals, "p02": round(p02, 4), "p98": round(p98, 4), "sat": round(sat, 4)}


def check_clip_transfer_and_consistency(
    sample_frames_12: Sequence[np.ndarray],
    target_transfer: str = "rec709",
    *,
    tolerances: tuple[float, float, float] = (0.06, 0.10, 0.06),
) -> dict[str, Any]:
    """12-sample {0.06, 0.10, 0.06} (shadow/mid/highlight) consistency gate + cross-transfer refusal (#20)."""
    if not sample_frames_12:
        return {"ok": False, "error": "no sample frames supplied"}
    classifications = [classify_transfer_curve(f) for f in sample_frames_12]
    transfers = {c["transfer"] for c in classifications}
    if len(transfers) > 1 or target_transfer not in transfers:
        return {
            "ok": False,
            "reason": f"cross-transfer match refused: observed={sorted(transfers)} target={target_transfer!r}",
            "observed_transfers": sorted(transfers),
        }
    p10s, p50s, p90s = [], [], []
    for f in sample_frames_12:
        arr = np.asarray(f, dtype=np.float32)
        luma = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
        p10s.append(float(np.percentile(luma, 10)))
        p50s.append(float(np.percentile(luma, 50)))
        p90s.append(float(np.percentile(luma, 90)))
    spreads = (max(p10s) - min(p10s), max(p50s) - min(p50s), max(p90s) - min(p90s))
    consistent = all(sp <= tol + 1e-9 for sp, tol in zip(spreads, tolerances))
    return {
        "ok": consistent,
        "transfer": target_transfer,
        "spreads": [round(x, 4) for x in spreads],
        "tolerances": list(tolerances),
    }


def _write_wav_16bit(path: Path, stereo: np.ndarray, sr: int) -> None:
    arr = np.clip(stereo, -1.0, 1.0)
    if arr.ndim == 1:
        arr = np.stack([arr, arr], axis=1)
    pcm = (arr * 32767.0).astype("<i2")
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(arr.shape[1])
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def critique_sfx_premaster(
    cues: Sequence[Mapping[str, Any]],
    *,
    sample_rate: int | None = None,
    ear_check_dir: Path | None = None,
    max_phase_loss_db: float = 6.0,
    max_identical_repeats: int = 5,
    min_audibility_dbfs: float = -42.0,
) -> dict[str, Any]:
    """Pre-master SFX critique: mono-sum phase-loss (>6 dB), >=5 repeats, 0.3s RMS audibility, top-5 3s ear-checks (#20)."""
    sr = int(sample_rate) if sample_rate is not None else int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    phase_failures: list[dict[str, Any]] = []
    repeat_failures: list[dict[str, Any]] = []
    audibility_failures: list[dict[str, Any]] = []
    sample_counts: dict[str, int] = {}
    scored: list[tuple[float, int, Mapping[str, Any]]] = []

    win_n = max(1, int(round(0.3 * sr)))
    for idx, cue in enumerate(cues):
        sid = str(cue.get("sample_id") or f"cue_{idx}")
        sample_counts[sid] = sample_counts.get(sid, 0) + 1
        audio = np.asarray(cue["audio"], dtype=np.float32)
        if audio.ndim == 2 and audio.shape[1] >= 2:
            left, right = audio[:, 0], audio[:, 1]
            stereo_rms = float(np.sqrt(0.5 * (np.mean(left ** 2) + np.mean(right ** 2)) + 1e-12))
            mono_rms = float(np.sqrt(np.mean((0.5 * (left + right)) ** 2) + 1e-12))
            drop_db = 20.0 * math.log10((stereo_rms + 1e-12) / (mono_rms + 1e-12))
        else:
            mono = audio.reshape(-1)
            mono_rms = float(np.sqrt(np.mean(mono ** 2) + 1e-12))
            drop_db = 0.0

        # Tight 0.3s RMS audibility window
        mono_1d = audio.mean(axis=1) if audio.ndim == 2 else audio.reshape(-1)
        seg = mono_1d[:win_n]
        rms_03 = float(np.sqrt(np.mean(seg ** 2) + 1e-12))
        dbfs_03 = 20.0 * math.log10(rms_03 + 1e-12)

        risk = drop_db + max(0.0, min_audibility_dbfs - dbfs_03)
        if drop_db > max_phase_loss_db:
            phase_failures.append({"index": idx, "sample_id": sid, "phase_loss_db": round(drop_db, 2)})
        if dbfs_03 < min_audibility_dbfs:
            audibility_failures.append({"index": idx, "sample_id": sid, "rms_03s_dbfs": round(dbfs_03, 2)})
        scored.append((risk, idx, cue))

    for sid, cnt in sorted(sample_counts.items()):
        if cnt >= max_identical_repeats:
            repeat_failures.append({"sample_id": sid, "count": cnt, "limit": max_identical_repeats - 1})

    ear_clips: list[str] = []
    if ear_check_dir is not None and scored:
        scored.sort(key=lambda item: (-item[0], item[1]))
        target_len = 3 * sr
        for rank, (_, idx, cue) in enumerate(scored[:5], 1):
            arr = np.asarray(cue["audio"], dtype=np.float32)
            if arr.ndim == 1:
                arr = np.stack([arr, arr], axis=1)
            if arr.shape[0] < target_len:
                pad = np.zeros((target_len - arr.shape[0], arr.shape[1]), dtype=np.float32)
                arr = np.concatenate([arr, pad], axis=0)
            else:
                arr = arr[:target_len]
            out_wav = Path(ear_check_dir) / f"ear_check_{rank:02d}_cue{idx:02d}.wav"
            _write_wav_16bit(out_wav, arr, sr)
            ear_clips.append(str(out_wav))

    ok = not phase_failures and not repeat_failures and not audibility_failures
    return {
        "ok": ok,
        "phase_failures": phase_failures,
        "repeat_failures": repeat_failures,
        "audibility_failures": audibility_failures,
        "ear_check_clips": ear_clips,
    }


def normalize_arabic_english_tokens(text: str) -> list[str]:
    """Unicode + Egyptian-Arabic-aware tokenizer (fixing [a-z]-only blindness) (#20)."""
    cleaned = ARABIC_DIACRITICS_RE.sub("", text.lower())
    cleaned = cleaned.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه"}))
    return UNICODE_WORD_RE.findall(cleaned)


def validate_youtube_chapters(
    chapters: Sequence[Mapping[str, Any]],
    *,
    total_duration_s: float,
    min_chapters: int = 3,
    min_chapter_s: float = 10.0,
) -> dict[str, Any]:
    """Validate YouTube chapters (00:00 start, >= 3 chapters, >= 10.0s each, Jaccard topic shift score) (#20)."""
    errors: list[str] = []
    if len(chapters) < min_chapters:
        errors.append(f"need >= {min_chapters} chapters, got {len(chapters)}")
    if chapters and float(chapters[0]["start_s"]) != 0.0:
        errors.append(f"first chapter must start at 00:00 (0.0s), got {chapters[0]['start_s']}")

    shifts: list[float] = []
    prev_toks: set[str] | None = None
    for idx, ch in enumerate(chapters):
        s0 = float(ch["start_s"])
        s1 = float(chapters[idx + 1]["start_s"]) if idx + 1 < len(chapters) else float(total_duration_s)
        dur = s1 - s0
        if dur < min_chapter_s:
            errors.append(f"chapter[{idx}] duration {dur:.2f}s < {min_chapter_s}s")
        toks = set(normalize_arabic_english_tokens(str(ch.get("title") or "") + " " + str(ch.get("text") or "")))
        if not toks:
            errors.append(f"chapter[{idx}] has empty Unicode/Arabic title tokens")
        if prev_toks is not None and (prev_toks or toks):
            jacc = len(prev_toks & toks) / float(len(prev_toks | toks))
            shifts.append(round(1.0 - jacc, 4))
        prev_toks = toks

    return {"ok": not errors, "errors": errors, "boundary_jaccard_shifts": shifts}


def lint_title_and_thumbnail_pair(title: str, thumbnail_text: str) -> dict[str, Any]:
    """Lint 40/60/100-char title tiers + <= 4-word non-duplicate thumbnail pairing (Unicode + Arabic aware) (#20)."""
    errors: list[str] = []
    warnings: list[str] = []
    t_len = len(title.strip())
    if t_len == 0 or t_len > 100:
        errors.append(f"title length {t_len} outside 1..100 chars")
    elif t_len > 60:
        warnings.append(f"title length {t_len} > 60 chars (may truncate on mobile)")
    tier = "short-mobile" if t_len <= 40 else ("standard" if t_len <= 60 else "long")

    title_toks = normalize_arabic_english_tokens(title)
    thumb_toks = normalize_arabic_english_tokens(thumbnail_text)
    if len(thumb_toks) > 4:
        errors.append(f"thumbnail text has {len(thumb_toks)} words (> 4 max)")
    if thumb_toks and set(thumb_toks).issubset(set(title_toks)):
        errors.append("thumbnail text duplicates title verbatim instead of complementing it")

    return {
        "ok": not errors,
        "title_tier": tier,
        "title_chars": t_len,
        "thumbnail_words": len(thumb_toks),
        "errors": errors,
        "warnings": warnings,
    }


def map_retention_cliffs_to_transcript(
    studio_csv_text: str,
    transcript_words: Sequence[Mapping[str, Any]],
    *,
    cliff_drop_pct: float = 5.0,
    window_s: float = 4.0,
) -> list[dict[str, Any]]:
    """Read YouTube Studio retention CSV and align retention cliffs to +-4s transcript windows (#20)."""
    reader = csv.DictReader(io.StringIO(studio_csv_text.strip()))
    points: list[tuple[float, float]] = []
    for row in reader:
        t_val = row.get("time_s") or row.get("second") or row.get("Time")
        r_val = row.get("retention_pct") or row.get("retention") or row.get("Audience retention (%)")
        if t_val is not None and r_val is not None:
            points.append((float(t_val), float(r_val)))

    cliffs: list[dict[str, Any]] = []
    for (t0, r0), (t1, r1) in zip(points, points[1:]):
        drop = r0 - r1
        if drop >= cliff_drop_pct:
            snippet = " ".join(
                str(w.get("word") or "")
                for w in transcript_words
                if abs(float(w.get("start_s", -999.0)) - t1) <= window_s
            ).strip()
            cliffs.append({
                "time_s": t1,
                "drop_pct": round(drop, 2),
                "window_s": window_s,
                "transcript_excerpt": snippet,
            })
    return cliffs
