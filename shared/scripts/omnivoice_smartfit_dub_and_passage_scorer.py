#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Pure-stdlib offline dub translation auditor, passage retry scorer,
Smart Fit overlapping-timeline planner, and karaoke .ass sidecar renderer.

No third-party dependencies. Compatible with Python 3.11-3.14.
"""

from __future__ import annotations

import math
import re
import sys
import unicodedata
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Mapping, Sequence

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
import house_standards  # noqa: E402

# --- Constants ---------------------------------------------------------------

NO_SPACE_LANGS = frozenset({"zh", "ja", "yue", "th", "lo", "my", "km"})
RTL_LANGS = frozenset({"ar", "fa", "ur", "he"})

# Scripts where raw char count over-predicts speaking duration if treated like Latin
NON_LATIN_SCRIPT_CPS: dict[str, float] = {
    "el": 13.5,   # Greek
    "cop": 13.5,  # Coptic
    "tfn": 12.0,  # Tifinagh
    "ar": 12.5,   # Arabic
    "zh": 4.2,    # CJK
    "yue": 4.2,   # Cantonese
    "ja": 5.5,
    "th": 9.5,
    "lo": 9.0,
    "my": 8.5,
    "km": 8.5,
}
DEFAULT_LATIN_CPS = 14.5

_TARGET_SCRIPT_RANGES: dict[str, tuple[tuple[int, int], ...]] = {
    "ar": ((0x0600, 0x06FF), (0x0750, 0x077F), (0x08A0, 0x08FF), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF)),
    "fa": ((0x0600, 0x06FF), (0x0750, 0x077F), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF)),
    "ur": ((0x0600, 0x06FF), (0x0750, 0x077F), (0xFB50, 0xFDFF), (0xFE70, 0xFEFF)),
    "he": ((0x0590, 0x05FF), (0xFB1D, 0xFB4F)),
    "zh": ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF)),
    "yue": ((0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF)),
    "ja": ((0x3040, 0x30FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF)),
    "th": ((0x0E00, 0x0E7F),),
    "lo": ((0x0E80, 0x0EFF),),
    "my": ((0x1000, 0x109F),),
    "km": ((0x1780, 0x17FF),),
}

_PROTECTED_TOKEN_RE = re.compile(
    r"(?:https?://\S+|www\.\S+|\bv\d+\.\d+(?:\.\d+)*\b|\b\d+\.\d+\b|\b[\w\-]+(?:\.(?:[a-z0-9]{2,12}|[A-Z0-9]{2,12}))+\b)"
)

_CLOSING_CHARS = "\"'”’)]}»」』）】"
_TERMINATORS = frozenset(".!?؟۔。！？")
_TRAILING_SENTENCE_PUNCT = "".join(sorted(_TERMINATORS)) + _CLOSING_CHARS


@dataclass(frozen=True)
class DubRetentionAudit:
    status: str  # "OK" | "NEEDS_ATTENTION"
    line_id: str
    source_sentence_count: int
    target_sentence_count: int
    reason_codes: tuple[str, ...]
    dropped_sentence_count: int


@dataclass(frozen=True)
class PassageScoreResult:
    selected_take: str  # "primary" | "retry"
    selected_score: float
    primary_score: float
    retry_score: float | None
    expected_duration_s: float
    flags: tuple[str, ...]
    should_retry: bool


@dataclass(frozen=True)
class SmartFitCuePlan:
    cue_id: str
    speaker_id: str
    source_onset_s: float
    source_end_s: float
    mapped_onset_s: float
    mapped_end_s: float
    applied_video_slowdown: float
    peak_gain_db: float
    overlap_group_id: str


@dataclass(frozen=True)
class SmartFitTimelinePlan:
    cues: tuple[SmartFitCuePlan, ...]
    clamped_bed_level: float
    peak_limit_dbtp: float
    vocal_target_lufs: float
    master_target_lufs: float
    overlap_group_count: int


def split_multilingual_sentences(text: str) -> list[str]:
    """Token-safe multilingual splitter that preserves URLs, filenames, versions, decimals, and closing quotes."""
    raw = str(text or "").strip()
    if not raw:
        return []

    sentinel = "\x00OVST"
    while sentinel in raw:
        sentinel = "\x00" + sentinel
    placeholders: dict[str, str] = {}

    def _mask(match: re.Match[str]) -> str:
        tok = match.group(0)
        suffix = ""
        if tok.startswith(("http://", "https://", "www.")):
            stripped = tok.rstrip(_TRAILING_SENTENCE_PUNCT)
            if stripped:
                suffix = tok[len(stripped) :]
                tok = stripped
        key = f"{sentinel}{len(placeholders)}\x00"
        placeholders[key] = tok
        return key + suffix

    masked = _PROTECTED_TOKEN_RE.sub(_mask, raw)
    sentences: list[str] = []
    start = 0
    n = len(masked)
    i = 0
    while i < n:
        ch = masked[i]
        if ch in _TERMINATORS:
            j = i + 1
            while j < n and (masked[j] in _TERMINATORS or masked[j] in _CLOSING_CHARS):
                j += 1
            seg = masked[start:j].strip()
            if seg:
                for k, v in placeholders.items():
                    seg = seg.replace(k, v)
                sentences.append(seg)
            while j < n and masked[j].isspace():
                j += 1
            start = j
            i = j
            continue
        i += 1
    tail = masked[start:].strip()
    if tail:
        for k, v in placeholders.items():
            tail = tail.replace(k, v)
        sentences.append(tail)
    return sentences


def _base_lang(code: str) -> str:
    return str(code or "en").strip().lower().replace("_", "-").split("-")[0]


def _has_target_script(text: str, lang_base: str) -> bool:
    ranges = _TARGET_SCRIPT_RANGES.get(lang_base)
    if not ranges:
        return any(ord(c) > 127 and c.isalpha() for c in text)
    return any(lo <= ord(ch) <= hi for ch in text for lo, hi in ranges)


def _require_finite(val: float, name: str) -> float:
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {val!r}")
    return fval


def _normalize_for_copy_check(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def audit_offline_dub_translation_retention(
    source_text: str,
    target_text: str,
    *,
    source_lang: str = "en",
    target_lang: str = "ar",
    line_id: str = "L1",
) -> DubRetentionAudit:
    """Detect dropped sentences and copied-untranslated lines without logging raw text."""
    src_sents = split_multilingual_sentences(source_text)
    tgt_sents = split_multilingual_sentences(target_text)
    reasons: list[str] = []

    dropped = max(0, len(src_sents) - len(tgt_sents))
    if not tgt_sents and src_sents:
        reasons.append("EMPTY_TRANSLATION_OUTPUT_5020")
    elif dropped > 0:
        reasons.append("DROPPED_SENTENCE_DETECTED_5019")

    src_norm = _normalize_for_copy_check(source_text)
    tgt_norm = _normalize_for_copy_check(target_text)
    src_l = _base_lang(source_lang)
    tgt_l = _base_lang(target_lang)

    if src_l != tgt_l and src_norm and tgt_norm == src_norm and len(src_norm) >= 4:
        reasons.append("COPIED_UNTRANSLATED_LINE_5017")
    elif (
        src_l == "en"
        and tgt_l in _TARGET_SCRIPT_RANGES
        and tgt_norm
        and not _has_target_script(tgt_norm, tgt_l)
        and len(re.findall(r"[a-z]{3,}", tgt_norm)) >= 2
    ):
        reasons.append("MISSING_TARGET_SCRIPT_5005")

    status = "NEEDS_ATTENTION" if reasons else "OK"
    return DubRetentionAudit(
        status=status,
        line_id=str(line_id),
        source_sentence_count=len(src_sents),
        target_sentence_count=len(tgt_sents),
        reason_codes=tuple(reasons),
        dropped_sentence_count=dropped,
    )


def estimate_expected_speaking_duration_s(text: str, *, lang: str = "en") -> float:
    """Script-aware speaking duration estimate avoiding 2x inflation on Greek/Coptic/Tifinagh/Arabic."""
    compact = re.sub(r"\s+", " ", str(text or "").strip())
    if not compact:
        return 0.0
    norm_lang = _base_lang(lang)
    cps = NON_LATIN_SCRIPT_CPS.get(norm_lang, DEFAULT_LATIN_CPS)
    # Count visible non-space, non-combining characters to avoid diacritic/space inflation
    vis_chars = sum(1 for ch in compact if not ch.isspace() and unicodedata.category(ch) != "Mn")
    return max(0.35, vis_chars / cps)


def _score_single_take(
    ref_text: str,
    asr_text: str,
    actual_duration_s: float,
    slot_duration_s: float,
    expected_s: float,
    *,
    slot_end_clipped: bool,
) -> tuple[float, tuple[str, ...]]:
    ref_n = _normalize_for_copy_check(ref_text)
    asr_n = _normalize_for_copy_check(asr_text)
    sim = SequenceMatcher(None, ref_n, asr_n).ratio() if (ref_n or asr_n) else 1.0

    flags: list[str] = []
    duration_penalty = 0.0
    if expected_s > 0 and actual_duration_s > max(expected_s * 1.45, slot_duration_s * 1.25):
        flags.append("RAMBLED_OVERRUN")
        duration_penalty += 0.25
    if expected_s > 0.6 and actual_duration_s < expected_s * 0.55:
        flags.append("EARLY_CUTOFF_UNDERRUN")
        duration_penalty += 0.25
    if slot_end_clipped:
        flags.append("SLOT_END_CLIPPED_5014")
        duration_penalty += 0.20

    score = max(0.0, min(1.0, round(sim - duration_penalty, 4)))
    return score, tuple(flags)


def score_passage_and_select_retry(
    reference_text: str,
    primary_asr_text: str,
    primary_duration_s: float,
    slot_duration_s: float,
    *,
    lang: str = "en",
    retry_asr_text: str | None = None,
    retry_duration_s: float | None = None,
    slot_end_clipped: bool = False,
    retry_slot_end_clipped: bool = False,
) -> PassageScoreResult:
    """Score primary (and optional retry) TTS take via local ASR similarity & script-aware duration."""
    p_dur = _require_finite(primary_duration_s, "primary_duration_s")
    s_dur = _require_finite(slot_duration_s, "slot_duration_s")
    if p_dur < 0.0 or s_dur < 0.0:
        raise ValueError("primary_duration_s and slot_duration_s must be non-negative")
    expected_s = estimate_expected_speaking_duration_s(reference_text, lang=lang)
    p_score, p_flags = _score_single_take(
        reference_text,
        primary_asr_text,
        p_dur,
        s_dur,
        expected_s,
        slot_end_clipped=slot_end_clipped,
    )
    should_retry = bool(p_flags) or p_score < 0.78

    if retry_asr_text is None or retry_duration_s is None:
        return PassageScoreResult(
            selected_take="primary",
            selected_score=p_score,
            primary_score=p_score,
            retry_score=None,
            expected_duration_s=round(expected_s, 3),
            flags=p_flags,
            should_retry=should_retry,
        )

    r_dur = _require_finite(retry_duration_s, "retry_duration_s")
    if r_dur < 0.0:
        raise ValueError("retry_duration_s must be non-negative")
    r_score, r_flags = _score_single_take(
        reference_text,
        retry_asr_text,
        r_dur,
        s_dur,
        expected_s,
        slot_end_clipped=retry_slot_end_clipped,
    )
    if r_score > p_score:
        return PassageScoreResult(
            selected_take="retry",
            selected_score=r_score,
            primary_score=p_score,
            retry_score=r_score,
            expected_duration_s=round(expected_s, 3),
            flags=r_flags,
            should_retry=False,
        )
    return PassageScoreResult(
        selected_take="primary",
        selected_score=p_score,
        primary_score=p_score,
        retry_score=r_score,
        expected_duration_s=round(expected_s, 3),
        flags=p_flags,
        should_retry=False,
    )


def _db_to_lin(db: float) -> float:
    return 10.0 ** (db / 20.0)


def _lin_to_db(lin: float) -> float:
    return 20.0 * math.log10(max(1e-9, lin))


def plan_smartfit_overlapping_timeline(
    cues: Sequence[Mapping[str, Any]],
    *,
    bed_level: float = 1.0,
    peak_limit_dbtp: float | None = None,
    vocal_target_lufs: float = -16.0,
    master_target_lufs: float | None = None,
) -> SmartFitTimelinePlan:
    """Resolve overlapping speakers via shared-window slowdown and constant-factor peak attenuation."""
    peak_limit = (
        float(house_standards.get("loudness.true_peak_max_dbtp"))
        if peak_limit_dbtp is None
        else _require_finite(peak_limit_dbtp, "peak_limit_dbtp")
    )
    vocal_target = _require_finite(vocal_target_lufs, "vocal_target_lufs")
    master_target = (
        float(house_standards.get("loudness.integrated_lufs"))
        if master_target_lufs is None
        else _require_finite(master_target_lufs, "master_target_lufs")
    )
    clamped_bed = max(0.0, min(4.0, _require_finite(bed_level, "bed_level")))
    if not cues:
        return SmartFitTimelinePlan(
            cues=(),
            clamped_bed_level=clamped_bed,
            peak_limit_dbtp=peak_limit,
            vocal_target_lufs=vocal_target,
            master_target_lufs=master_target,
            overlap_group_count=0,
        )

    for cue in cues:
        s = _require_finite(cue["start_s"], "cue.start_s")
        e = _require_finite(cue["end_s"], "cue.end_s")
        if s < 0.0 or e < s:
            raise ValueError(f"Invalid cue interval start_s={s!r}, end_s={e!r}")
        _require_finite(cue.get("requested_video_slowdown", 1.0), "requested_video_slowdown")
        _require_finite(cue.get("peak_dbtp", -3.0), "peak_dbtp")

    ordered = sorted(cues, key=lambda c: (float(c["start_s"]), float(c["end_s"])))
    groups: list[list[Mapping[str, Any]]] = []
    cur_end = -1.0
    for cue in ordered:
        s = float(cue["start_s"])
        e = float(cue["end_s"])
        if not groups or s >= cur_end:
            groups.append([cue])
            cur_end = e
        else:
            groups[-1].append(cue)
            cur_end = max(cur_end, e)

    planned: list[SmartFitCuePlan] = []
    window_offset_s = 0.0
    ceiling_lin = _db_to_lin(max(-120.0, min(24.0, peak_limit)))
    for gi, grp in enumerate(groups):
        grp_id = f"ovg-{gi + 1}"
        win_start = min(float(c["start_s"]) for c in grp)
        win_end = max(float(c["end_s"]) for c in grp)
        win_dur = max(0.01, win_end - win_start)
        shared_slowdown = max(1.0, *(float(c.get("requested_video_slowdown", 1.0)) for c in grp))

        summed_peak_lin = sum(
            _db_to_lin(max(-120.0, min(24.0, float(c.get("peak_dbtp", -3.0))))) for c in grp
        )
        atten_db = 0.0
        if summed_peak_lin > ceiling_lin:
            raw_atten = _lin_to_db(ceiling_lin / summed_peak_lin)
            atten_db = math.floor(raw_atten * 1000.0) / 1000.0

        for c in grp:
            s = float(c["start_s"])
            e = float(c["end_s"])
            rel_onset = (s - win_start) * shared_slowdown
            rel_end = (e - win_start) * shared_slowdown
            mapped_onset = round(win_start + window_offset_s + rel_onset, 4)
            mapped_end = round(win_start + window_offset_s + rel_end, 4)
            planned.append(
                SmartFitCuePlan(
                    cue_id=str(c.get("cue_id") or ""),
                    speaker_id=str(c.get("speaker_id") or ""),
                    source_onset_s=s,
                    source_end_s=e,
                    mapped_onset_s=mapped_onset,
                    mapped_end_s=mapped_end,
                    applied_video_slowdown=round(shared_slowdown, 4),
                    peak_gain_db=atten_db,
                    overlap_group_id=grp_id,
                )
            )
        window_offset_s += win_dur * (shared_slowdown - 1.0)

    return SmartFitTimelinePlan(
        cues=tuple(planned),
        clamped_bed_level=clamped_bed,
        peak_limit_dbtp=peak_limit,
        vocal_target_lufs=vocal_target,
        master_target_lufs=master_target,
        overlap_group_count=len(groups),
    )


def _format_ass_time(seconds: float) -> str:
    sec = _require_finite(seconds, "ass_time")
    if sec < 0.0:
        raise ValueError(f"ASS timestamp must be non-negative, got {seconds!r}")
    total_cs = int(round(sec * 100))
    h, rem = divmod(total_cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _sanitize_ass_field(value: str) -> str:
    cleaned = re.sub(r"[\x00-\x1f\x7f\u2028\u2029]+", " ", str(value or ""))
    return cleaned.replace("{", "").replace("}", "")


def _sanitize_ass_style(value: str) -> str:
    return _sanitize_ass_field(value).replace(",", " ").strip() or "Default"


def render_karaoke_ass_sidecar(
    cues: Sequence[Mapping[str, Any]],
    *,
    lang: str = "en",
    dual_layout: bool = False,
    style_name: str = "Default",
) -> str:
    """Render retimed `\\kf` `.ass` karaoke sidecar, avoiding stray spaces in CJK/Thai and falling back for dual layout."""
    norm_lang = _base_lang(lang)
    no_space = norm_lang in NO_SPACE_LANGS
    safe_style = _sanitize_ass_style(style_name)

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: {safe_style},Arial,54,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,3,0,2,40,40,120,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = [header.rstrip("\n")]
    for cue in cues:
        start_s = _require_finite(cue["start_s"], "cue.start_s")
        end_s = _require_finite(cue["end_s"], "cue.end_s")
        if start_s < 0.0 or end_s < start_s:
            raise ValueError(f"Invalid ASS cue interval start_s={start_s!r}, end_s={end_s!r}")
        tokens = list(cue.get("tokens") or [])
        if dual_layout or not tokens:
            raw_text = _sanitize_ass_field(str(cue.get("text") or "")).strip()
            if not raw_text and tokens:
                sep = "" if no_space else " "
                raw_text = sep.join(_sanitize_ass_field(str(t.get("word") or "")) for t in tokens)
            effect = "static-dual" if dual_layout else ""
            lines.append(
                f"Dialogue: 0,{_format_ass_time(start_s)},{_format_ass_time(end_s)},{safe_style},,0,0,0,{effect},{raw_text}"
            )
        else:
            parts: list[str] = []
            for idx, tok in enumerate(tokens):
                word = _sanitize_ass_field(str(tok.get("word") or ""))
                tok_dur = _require_finite(tok.get("duration_s", 0.25), "token.duration_s")
                if tok_dur < 0.0:
                    raise ValueError(f"token.duration_s must be non-negative, got {tok_dur!r}")
                dur_cs = max(1, int(round(tok_dur * 100)))
                sep = "" if (no_space or idx == len(tokens) - 1) else " "
                parts.append(f"{{\\kf{dur_cs}}}{word}{sep}")
            lines.append(
                f"Dialogue: 0,{_format_ass_time(start_s)},{_format_ass_time(end_s)},{safe_style},,0,0,0,karaoke,{''.join(parts)}"
            )
    return "\n".join(lines) + "\n"
