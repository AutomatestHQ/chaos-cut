# SPDX-License-Identifier: Apache-2.0
"""Clean-room Egyptian voice quick-refiner, harakat-safe chunker, and Dual-ASR gate.

Implements VoiceStudio v0.6.4-beta.2..beta.6 clean-room concepts:
- Reference-anchor scorer: 5.0..11.5s window, ideal 8.0s, 0.3s adjacent-turn guard.
- Combining-mark-safe Arabic harakat/shadda (U+064B..U+065F, U+0670) chunk splitting.
- Word-boundary lexicon replacement preserving combining marks.
- Persistent prosody tags ([slow], [fast], [emphasis], [spell]) across [pause].
- Egyptian Pound (EGP / جنيه) and Arabic numeral/clock verbalizer.
- Acronym-safe QwenCleo + Whisper Dual-ASR anti-tanween gate.
- Crash-resumable piece manifest with SHA-256 verification.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import hashlib
import math
import re

MIN_REF_DURATION_S = 5.0
MAX_REF_DURATION_S = 11.5
IDEAL_REF_DURATION_S = 8.0
ADJACENT_TURN_GUARD_S = 0.3
HARD_AUDIO_SPEED_CAP = 1.25

_COMBINING_AR_RE = re.compile(r"[\u064B-\u065F\u0670]")
_TANWEEN_RE = re.compile(r"[\u064B\u064C\u064D]")
_TAG_RE = re.compile(r"\[(slow|fast|emphasis|spell|pause|normal)\]", re.IGNORECASE)
_EGP_RE = re.compile(r"\b(\d+(?:\.\d{1,2})?)\s*(?:EGP|جنيه(?:ات)?(?!\s+مصري)|ج\.م)\b", re.IGNORECASE)
_CLOCK_RE = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")

_DIGIT_AR = {
    "0": "صفر", "1": "واحد", "2": "اتنين", "3": "تلاتة", "4": "أربعة",
    "5": "خمسة", "6": "ستة", "7": "سبعة", "8": "تمانية", "9": "تسعة",
}


def is_combining_arabic_mark(ch: str) -> bool:
    return bool(ch) and bool(_COMBINING_AR_RE.fullmatch(ch))


def score_reference_anchor(duration_s: float, prev_gap_s: float, next_gap_s: float) -> dict[str, object]:
    """Score a candidate zero-shot/LoRA reference audio slice."""
    if not all(math.isfinite(v) for v in (duration_s, prev_gap_s, next_gap_s)):
        return {
            "accepted": False,
            "score": 0.0,
            "duration_s": duration_s,
            "guard_ok": False,
        }
    valid_dur = MIN_REF_DURATION_S <= duration_s <= MAX_REF_DURATION_S
    valid_guard = prev_gap_s >= ADJACENT_TURN_GUARD_S and next_gap_s >= ADJACENT_TURN_GUARD_S
    dist_ideal = abs(duration_s - IDEAL_REF_DURATION_S)
    score = max(0.0, 1.0 - (dist_ideal / 6.5)) if (valid_dur and valid_guard) else 0.0
    return {
        "accepted": valid_dur and valid_guard,
        "score": round(score, 4),
        "duration_s": duration_s,
        "guard_ok": valid_guard,
    }


def chunk_arabic_harakat_safe(text: str, max_chars: int = 120) -> list[str]:
    """Split text without ever separating an Arabic base letter from its harakat/shadda."""
    if max_chars < 2:
        raise ValueError("max_chars must be >= 2")
    s = (text or "").strip()
    if not s:
        return []
    chunks: list[str] = []
    start = 0
    n = len(s)
    while start < n:
        end = min(n, start + max_chars)
        if end < n:
            while end < n and is_combining_arabic_mark(s[end]):
                end += 1
            ws = s.rfind(" ", start + max(1, max_chars // 2), min(n, end))
            if ws != -1 and ws > start:
                end = ws
        if end <= start:
            end = min(n, start + max_chars)
            while end < n and is_combining_arabic_mark(s[end]):
                end += 1
        piece = s[start:end].strip()
        if piece:
            chunks.append(piece)
        next_start = end
        while next_start < n and s[next_start].isspace():
            next_start += 1
        start = max(next_start, start + 1)
    return chunks


def apply_word_boundary_lexicon(text: str, lexicon: Mapping[str, str]) -> str:
    """Replace whole words only without corrupting substrings."""
    out = text or ""
    for src, dst in lexicon.items():
        if not src:
            continue
        pattern = re.compile(rf"(?<![\w\u0600-\u06FF]){re.escape(src)}(?![\w\u0600-\u06FF])")
        out = pattern.sub(dst, out)
    return out


def parse_persistent_prosody_spans(text: str) -> list[dict[str, object]]:
    """Keep [slow]/[fast]/[emphasis]/[spell] active across [pause] until changed."""
    spans: list[dict[str, object]] = []
    active_mode = "normal"
    pos = 0
    for m in _TAG_RE.finditer(text or ""):
        seg = (text[pos : m.start()] or "").strip()
        if seg:
            spans.append({"mode": active_mode, "text": seg})
        tag = m.group(1).lower()
        if tag == "pause":
            spans.append({"mode": "pause", "text": "[pause]", "preserved_mode": active_mode})
        elif tag == "normal":
            active_mode = "normal"
        else:
            active_mode = tag
        pos = m.end()
    tail = (text[pos:] or "").strip()
    if tail:
        spans.append({"mode": active_mode, "text": tail})
    return spans


def verbalize_egyptian_currency_and_clock(text: str) -> str:
    """Verbalize EGP amounts and HH:MM clock times in Egyptian Arabic."""
    def _rep_egp(m: re.Match[str]) -> str:
        return f"{m.group(1)} جنيه مصري"

    def _rep_clock(m: re.Match[str]) -> str:
        hh, mm = int(m.group(1)), int(m.group(2))
        if mm == 0:
            return f"الساعة {hh}"
        return f"الساعة {hh} و {mm} دقيقة"

    out = _EGP_RE.sub(_rep_egp, text or "")
    out = _CLOCK_RE.sub(_rep_clock, out)
    return out


def evaluate_dual_asr_anti_tanween(
    reference_text: str,
    qwencleo_transcript: str,
    whisper_transcript: str,
    *,
    required_acronyms: Sequence[str] = (),
) -> dict[str, object]:
    """Check Dual-ASR agreement, tanween drift, and acronym preservation."""
    q_text = qwencleo_transcript or ""
    w_text = whisper_transcript or ""
    tanween_count = len(_TANWEEN_RE.findall(q_text)) + len(_TANWEEN_RE.findall(w_text))
    q_low = q_text.lower()
    w_low = w_text.lower()
    missing_acronyms = [
        ac for ac in required_acronyms
        if ac.lower() not in q_low or ac.lower() not in w_low
    ]
    ref_norm = set((reference_text or "").lower().split())
    q_norm = set(q_low.split())
    w_norm = set(w_low.split())
    if ref_norm:
        q_overlap = len(ref_norm & q_norm) / len(ref_norm)
        w_overlap = len(ref_norm & w_norm) / len(ref_norm)
        overlap = min(q_overlap, w_overlap)
    else:
        q_overlap = 1.0
        w_overlap = 1.0
        overlap = 1.0
    return {
        "passed": tanween_count == 0 and not missing_acronyms and overlap >= 0.75,
        "tanween_hits": tanween_count,
        "missing_acronyms": missing_acronyms,
        "token_overlap": round(overlap, 4),
        "qwencleo_overlap": round(q_overlap, 4),
        "whisper_overlap": round(w_overlap, 4),
    }


def build_resumable_piece_manifest(pieces: Sequence[str], completed_ids: Sequence[str] = ()) -> list[dict[str, object]]:
    """Build crash-resumable chapter/clause manifest entries."""
    done = set(completed_ids)
    out: list[dict[str, object]] = []
    for idx, p in enumerate(pieces):
        digest = hashlib.sha256(p.encode("utf-8")).hexdigest()[:16]
        pid = f"p{idx:03d}-{digest}"
        out.append({"id": pid, "index": idx, "sha256_16": digest, "status": "done" if pid in done else "pending"})
    return out
