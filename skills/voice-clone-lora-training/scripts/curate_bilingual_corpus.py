#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Curate and validate a clause-level bilingual (Arabic + inline English) voice-cloning corpus.

Enforces the [4.0, 11.5] second complete-clause law (zero <2s scraps, zero >12s mid-word truncations),
blocks non-target foreign-language ASR hallucinations, flags classical Fusha tanween (with opt-in
common Egyptian spoken adverb allowance), verifies optional secondary ASR agreement, enforces audio-root
path containment (pass --audio-root for untrusted manifests), and emits stratified deterministic
train/val/holdout JSONL manifests plus a Gate-0 corpus audit report.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import wave
from pathlib import Path
from typing import Any

AR_RE = re.compile(r"[\u0600-\u06FF]")
LATIN_RE = re.compile(r"[A-Za-z]{2,}")
TANWEEN_RE = re.compile(r"[\u064B\u064C\u064D]")
NON_TANWEEN_DIACRITICS_RE = re.compile(r"[\u0640\u064E-\u0652\u0670]")
# Common Egyptian colloquial adverbials/greetings that naturally keep fathatan in everyday speech/transcripts.
COMMON_ADVERB_TANWEEN_WORDS = frozenset({
    "تقريبًا", "تقريباً",
    "مثلًا", "مثلاً",
    "أصلًا", "أصلاً", "اصلًا", "اصلاً",
    "فعلًا", "فعلاً",
    "طبعًا", "طبعاً",
    "حرفيًا", "حرفياً",
    "جدًا", "جداً",
    "دائمًا", "دائماً",
    "عادةً",
    "أحيانًا", "أحياناً", "احيانًا", "احياناً",
    "تمامًا", "تماماً",
    "عمومًا", "عموماً",
    "خصوصًا", "خصوصاً",
    "نوعًا", "نوعاً",
    "مباشرةً",
    "أولًا", "أولاً", "اولًا", "اولاً",
    "ثانيًا", "ثانياً",
    "مؤخرًا", "مؤخراً",
    "حالًا", "حالاً",
    "أخيرًا", "أخيراً",
    "شكرًا", "شكراً",
    "أهلًا", "أهلاً", "اهلًا", "اهلاً",
    "عفوًا", "عفواً",
})
ALLOWED_LANGS = {"ar", "ar_eg"}
SUSPECT_HALLUCINATION_RE = re.compile(
    r"(?i)\b(?:este\s+mes|por\s+lo\s+menos|subtitles\s+by|amara\.org|thank\s+you\s+for\s+watching)\b"
)
PUNCT_STRIP_RE = re.compile(r"[^\w\u0600-\u06FF+#]+")
EDGE_PUNCT = ".,!?;:\"'()[]{}،؛؟«»—–-…“”‘’"


def _parse_duration_s(raw: Any, label: str = "duration") -> float:
    """Parse a finite non-negative duration in seconds, raising ValueError on 'N/A' or invalid tokens."""
    if raw is None or isinstance(raw, bool):
        raise ValueError(f"Invalid duration {raw!r} for {label}")
    text = str(raw).strip()
    if not text or text.upper() == "N/A":
        raise ValueError(f"Invalid duration {raw!r} for {label}")
    val = float(text)
    if not math.isfinite(val) or val < 0.0:
        raise ValueError(f"Non-finite or negative duration {raw!r} for {label}")
    return round(val, 4)


def _normalize_lang(raw: str) -> str:
    return raw.strip().lower().replace("-", "_")


def _strip_allowed_adverb_tanween(text: str) -> str:
    tokens = text.split()
    kept = []
    for tok in tokens:
        cleaned = NON_TANWEEN_DIACRITICS_RE.sub("", tok.strip(EDGE_PUNCT))
        if cleaned in COMMON_ADVERB_TANWEEN_WORDS:
            kept.append(TANWEEN_RE.sub("", tok))
        else:
            # Handle inline dashes like "أحيانًا—ده" by checking sub-parts without removing them from non-matches.
            subparts = re.split(r"([—–…]+)", tok)
            if len(subparts) > 1:
                rebuilt = [
                    TANWEEN_RE.sub("", sp) if NON_TANWEEN_DIACRITICS_RE.sub("", sp.strip(EDGE_PUNCT)) in COMMON_ADVERB_TANWEEN_WORDS else sp
                    for sp in subparts
                ]
                kept.append("".join(rebuilt))
            else:
                kept.append(tok)
    return " ".join(kept)


def _norm_tokens(text: str) -> list[str]:
    low = text.lower().strip()
    low = low.replace("\u0623", "\u0627").replace("\u0625", "\u0627").replace("\u0622", "\u0627")
    low = low.replace("\u0649", "\u064a").replace("\u0629", "\u0647")
    low = TANWEEN_RE.sub("", NON_TANWEEN_DIACRITICS_RE.sub("", low))
    low = PUNCT_STRIP_RE.sub(" ", low)
    return [t for t in low.split() if t]


def _word_error_rate(ref_text: str, hyp_text: str) -> float:
    ref = _norm_tokens(ref_text)
    hyp = _norm_tokens(hyp_text)
    if not ref and not hyp:
        return 0.0
    if not ref:
        return 1.0
    dp = list(range(len(hyp) + 1))
    for i, rw in enumerate(ref, start=1):
        prev = dp[0]
        dp[0] = i
        for j, hw in enumerate(hyp, start=1):
            cur = dp[j]
            cost = 0 if rw == hw else 1
            dp[j] = min(dp[j] + 1, dp[j - 1] + 1, prev + cost)
            prev = cur
    return round(dp[len(hyp)] / float(len(ref)), 4)


def _resolve_audio_path(raw_audio: str, audio_root: Path | None) -> tuple[Path | None, str | None]:
    """Resolve and guard audio path against directory traversal and root-directory references."""
    cleaned = raw_audio.strip()
    if not cleaned or "\x00" in cleaned:
        return None, "missing_or_unreadable_audio"
    cand = Path(cleaned)
    if any(part == ".." for part in cand.parts):
        return None, "audio_path_traversal_rejected"
    if audio_root is not None:
        root_resolved = audio_root.resolve()
        full = cand if cand.is_absolute() else (root_resolved / cand)
        try:
            resolved = full.resolve(strict=False)
            resolved.relative_to(root_resolved)
        except ValueError:
            return None, "audio_path_traversal_rejected"
        if resolved == root_resolved:
            return None, "missing_or_unreadable_audio"
        return resolved, None
    return cand, None


def probe_duration_s(audio_path: Path) -> float:
    """Measure audio duration in seconds via stdlib wave (PCM WAV) with ffprobe fallback."""
    if audio_path.suffix.lower() == ".wav":
        try:
            with wave.open(str(audio_path), "rb") as wf:
                frames = wf.getnframes()
                rate = wf.getframerate()
                if rate > 0:
                    return round(frames / float(rate), 4)
        except wave.Error:
            pass
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(audio_path),
        ],
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if proc.returncode != 0:
        return 0.0
    raw = proc.stdout.strip()
    if not raw:
        return 0.0
    return _parse_duration_s(raw, label=str(audio_path))


def load_input_rows(manifest_path: Path) -> list[dict[str, Any]]:
    """Load JSONL or pipe-delimited (path|text) corpus metadata."""
    rows: list[dict[str, Any]] = []
    for idx, raw in enumerate(manifest_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("{"):
            obj = json.loads(line)
            if not isinstance(obj, dict):
                raise ValueError(f"Expected JSON object at {manifest_path}:{idx}")
            audio = obj.get("audio") or obj.get("path") or ""
            raw_dur = obj.get("dur_s")
            if raw_dur is None:
                raw_dur = obj.get("duration")
            dur_s = _parse_duration_s(raw_dur, label=f"{manifest_path}:{idx}") if raw_dur is not None else 0.0
            rows.append(
                {
                    "id": str(obj.get("id") or f"utt_{idx:04d}"),
                    "audio": str(audio),
                    "text": str(obj.get("text") or "").strip(),
                    "lang": _normalize_lang(str(obj.get("lang") or "ar")),
                    "dur_s": dur_s,
                    "source": str(obj.get("source") or "unspecified"),
                }
            )
        elif "|" in line:
            audio, text = line.split("|", 1)
            rows.append(
                {
                    "id": f"utt_{idx:04d}",
                    "audio": audio.strip(),
                    "text": text.strip(),
                    "lang": "ar",
                    "dur_s": 0.0,
                    "source": "pipe_meta",
                }
            )
        else:
            raise ValueError(f"Unrecognized manifest line at {manifest_path}:{idx}")
    return rows


def load_second_asr_map(jsonl_path: Path) -> dict[str, Any]:
    """Load secondary ASR transcripts indexed by audio path/name and id (with audio cross-check)."""
    mapping: dict[str, Any] = {}
    for idx, raw in enumerate(jsonl_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        obj = json.loads(line)
        if not isinstance(obj, dict):
            raise ValueError(f"Expected JSON object at {jsonl_path}:{idx}")
        txt = str(obj.get("text") or "").strip()
        audio = str(obj.get("audio") or obj.get("path") or "").strip()
        entry = {"text": txt, "audio": audio}
        if audio:
            mapping[f"audio:{audio}"] = entry
        if obj.get("id"):
            mapping[f"id:{obj['id']}"] = entry
    return mapping


def _lookup_second_asr(second_asr: dict[str, Any], row: dict[str, Any]) -> str | None:
    audio = str(row.get("audio") or "").strip()
    by_audio = second_asr.get(f"audio:{audio}")
    if by_audio is not None:
        return by_audio["text"] if isinstance(by_audio, dict) else str(by_audio)
    by_id = second_asr.get(f"id:{row['id']}")
    if by_id is None:
        return None
    if isinstance(by_id, dict):
        rec_audio = str(by_id.get("audio") or "").strip()
        if rec_audio and rec_audio != audio:
            return None
        return str(by_id["text"])
    return str(by_id)


def curate_rows(
    rows: list[dict[str, Any]],
    min_s: float = 4.0,
    max_s: float = 11.5,
    ref_audio: str | None = None,
    *,
    audio_root: Path | None = None,
    allow_common_adverb_tanween: bool = False,
    allow_english_only: bool = False,
    second_asr: dict[str, Any] | None = None,
    max_asr_wer: float = 0.35,
    check_files: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Filter corpus rows by duration, script/language hygiene, path safety, and ASR agreement."""
    accepted: list[dict[str, Any]] = []
    rejected_reasons: dict[str, int] = {}

    def reject(reason: str) -> None:
        rejected_reasons[reason] = rejected_reasons.get(reason, 0) + 1

    for row in rows:
        raw_audio = str(row.get("audio") or "")
        txt = str(row.get("text") or "").strip()
        if any(ch in raw_audio for ch in ("\r", "\n", "|")) or any(ch in txt for ch in ("\r", "\n", "|")):
            reject("unsafe_meta_delimiter")
            continue
        ap, path_err = _resolve_audio_path(raw_audio, audio_root)
        if path_err is not None or ap is None:
            reject(path_err or "missing_or_unreadable_audio")
            continue
        if not txt:
            reject("empty_text")
            continue
        lang = _normalize_lang(str(row.get("lang") or "ar"))
        if lang not in ALLOWED_LANGS:
            reject(f"non_target_lang:{lang}")
            continue
        if not AR_RE.search(txt) and not (allow_english_only and LATIN_RE.search(txt)):
            reject("missing_arabic_script")
            continue
        if SUSPECT_HALLUCINATION_RE.search(txt):
            reject("asr_hallucination_phrase")
            continue
        tanween_target = _strip_allowed_adverb_tanween(txt) if allow_common_adverb_tanween else txt
        if TANWEEN_RE.search(tanween_target):
            reject("fusha_tanween_diacritic")
            continue

        if second_asr is not None:
            hyp = _lookup_second_asr(second_asr, row)
            if hyp is None:
                reject("second_asr_missing")
                continue
            wer = _word_error_rate(txt, hyp)
            if wer > max_asr_wer:
                reject("second_asr_mismatch")
                continue

        if check_files and not ap.is_file():
            reject("missing_or_unreadable_audio")
            continue

        raw_dur = row.get("dur_s", 0.0)
        parsed_dur = _parse_duration_s(raw_dur, label=str(row.get("id") or ap))
        if parsed_dur > 0.0:
            dur = parsed_dur
        elif ap.is_file():
            try:
                dur = probe_duration_s(ap)
            except (ValueError, subprocess.TimeoutExpired, OSError):
                dur = 0.0
        else:
            dur = 0.0

        if dur <= 0.0:
            reject("missing_or_unreadable_audio")
            continue
        if dur < min_s:
            reject("too_short_under_min_s")
            continue
        if dur > max_s:
            reject("too_long_over_max_s")
            continue

        clean_row: dict[str, Any] = {
            "id": row["id"],
            "audio": str(ap),
            "text": txt,
            "dur_s": round(dur, 3),
            "source": row["source"],
            "is_code_switched": bool(LATIN_RE.search(txt)),
        }
        if ref_audio:
            clean_row["ref_audio"] = ref_audio
        accepted.append(clean_row)

    total_s = sum(r["dur_s"] for r in accepted)
    cs_n = sum(1 for r in accepted if r["is_code_switched"])
    summary = {
        "input_rows": len(rows),
        "accepted_rows": len(accepted),
        "accepted_minutes": round(total_s / 60.0, 2),
        "code_switched_rows": cs_n,
        "pure_arabic_rows": len(accepted) - cs_n,
        "code_switched_ratio": round(cs_n / len(accepted), 3) if accepted else 0.0,
        "bounds_s": [min_s, max_s],
        "rejected_reasons": rejected_reasons,
    }
    return accepted, summary


def _hash_rank(row: dict[str, Any]) -> str:
    return hashlib.sha256(f"{row['id']}:{row['text']}".encode("utf-8")).hexdigest()


def split_deterministic(
    accepted: list[dict[str, Any]], val_mod: int = 12, holdout_count: int = 8
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Stratified deterministic split across code-switched and pure-Arabic clauses."""
    if not accepted:
        return [], [], []
    if val_mod < 2:
        raise ValueError(f"val_mod must be >= 2, got {val_mod}")

    cs = sorted((r for r in accepted if r.get("is_code_switched")), key=_hash_rank)
    pure = sorted((r for r in accepted if not r.get("is_code_switched")), key=_hash_rank)

    # Uniformly reserve at least 2 rows for train/val and cap holdout at one-third of the corpus.
    ratio_cap = max(1, len(accepted) // 3) if len(accepted) >= 3 else 0
    reserve_cap = max(0, len(accepted) - 2)
    target_holdout = min(max(0, holdout_count), ratio_cap, reserve_cap)

    cs_hold = 0
    pure_hold = 0
    if target_holdout > 0 and cs and pure:
        cs_share = round(target_holdout * (len(cs) / float(len(accepted))))
        cs_hold = max(1, min(len(cs), cs_share))
        if cs_hold == target_holdout and len(pure) > 0 and target_holdout >= 2:
            cs_hold -= 1
        pure_hold = min(len(pure), target_holdout - cs_hold)
        while cs_hold + pure_hold < target_holdout and cs_hold < len(cs):
            cs_hold += 1
        while cs_hold + pure_hold < target_holdout and pure_hold < len(pure):
            pure_hold += 1
    elif target_holdout > 0 and cs:
        cs_hold = min(len(cs), target_holdout)
    elif target_holdout > 0 and pure:
        pure_hold = min(len(pure), target_holdout)

    holdout = cs[:cs_hold] + pure[:pure_hold]
    val: list[dict[str, Any]] = []
    train: list[dict[str, Any]] = []
    for bucket in (cs[cs_hold:], pure[pure_hold:]):
        for i, row in enumerate(bucket):
            if i % val_mod == 0 and len(bucket) > 1:
                val.append(row)
            else:
                train.append(row)
    return train, val, holdout


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--input", required=True, type=Path, help="Input manifest (.jsonl or pipe-delimited .txt)")
    ap.add_argument("--out-dir", required=True, type=Path, help="Output directory for curated JSONL splits")
    ap.add_argument("--min-s", type=float, default=4.0, help="Minimum clause duration in seconds (default: 4.0)")
    ap.add_argument("--max-s", type=float, default=11.5, help="Maximum clause duration in seconds (default: 11.5)")
    ap.add_argument("--ref-audio", default=None, help="Optional fixed reference WAV path for Qwen3-TTS JSONL")
    ap.add_argument("--audio-root", type=Path, default=None, help="Root directory enforcing audio containment (recommended for untrusted manifests)")
    ap.add_argument("--check-files", action="store_true", help="Reject rows whose resolved audio path is not an existing file")
    ap.add_argument("--allow-common-adverb-tanween", action="store_true", help="Allow common Egyptian adverbial/greeting tanween words")
    ap.add_argument("--allow-english-only", action="store_true", help="Allow English-only clauses without Arabic script")
    ap.add_argument("--second-asr-jsonl", type=Path, default=None, help="Optional second-pass ASR JSONL for agreement filtering")
    ap.add_argument("--max-asr-wer", type=float, default=0.35, help="Max WER vs second ASR pass (default: 0.35)")
    ap.add_argument("--holdout-count", type=int, default=8, help="Target untouched holdout clip count (default: 8)")
    ap.add_argument("--require-holdout", action="store_true", help="Fail exit 2 if holdout split is empty")
    ap.add_argument("--min-target-minutes", type=float, default=0.0, help="Fail exit 2 if accepted minutes < threshold")
    args = ap.parse_args(argv)

    if args.min_s <= 0 or args.max_s <= 0 or args.min_s > args.max_s:
        print(json.dumps({"error": "min-s and max-s must be positive with min-s <= max-s"}), file=sys.stderr)
        return 2
    if args.holdout_count < 0 or args.max_asr_wer < 0 or args.min_target_minutes < 0:
        print(json.dumps({"error": "holdout-count, max-asr-wer, and min-target-minutes must be >= 0"}), file=sys.stderr)
        return 2

    rows = load_input_rows(args.input)
    second_asr = load_second_asr_map(args.second_asr_jsonl) if args.second_asr_jsonl else None
    accepted, summary = curate_rows(
        rows,
        min_s=args.min_s,
        max_s=args.max_s,
        ref_audio=args.ref_audio,
        audio_root=args.audio_root,
        allow_common_adverb_tanween=args.allow_common_adverb_tanween,
        allow_english_only=args.allow_english_only,
        second_asr=second_asr,
        max_asr_wer=args.max_asr_wer,
        check_files=args.check_files,
    )
    train, val, holdout = split_deterministic(accepted, holdout_count=args.holdout_count)
    summary["splits"] = {
        "train_n": len(train),
        "train_min": round(sum(x["dur_s"] for x in train) / 60.0, 2),
        "val_n": len(val),
        "val_min": round(sum(x["dur_s"] for x in val) / 60.0, 2),
        "holdout_n": len(holdout),
        "holdout_min": round(sum(x["dur_s"] for x in holdout) / 60.0, 2),
        "holdout_code_switched_n": sum(1 for x in holdout if x["is_code_switched"]),
    }

    gate_failed = (args.require_holdout and not holdout) or (
        args.min_target_minutes > 0 and summary["accepted_minutes"] < args.min_target_minutes
    )
    args.out_dir.mkdir(parents=True, exist_ok=True)
    (args.out_dir / "curation_report.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    if gate_failed:
        print(json.dumps(summary, ensure_ascii=False))
        return 2

    for name, subset in (("train.jsonl", train), ("val.jsonl", val), ("holdout.jsonl", holdout)):
        (args.out_dir / name).write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in subset),
            encoding="utf-8",
        )
    (args.out_dir / "train_meta.txt").write_text(
        "".join(f"{r['audio']}|{r['text']}\n" for r in train),
        encoding="utf-8",
    )
    (args.out_dir / "val_meta.txt").write_text(
        "".join(f"{r['audio']}|{r['text']}\n" for r in val),
        encoding="utf-8",
    )
    print(json.dumps(summary, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
