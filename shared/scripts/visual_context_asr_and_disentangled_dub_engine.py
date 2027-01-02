# SPDX-License-Identifier: MIT
"""Clean-room Multimodal Visual-Context ASR & Disentangled Dubbing Engine (QA4-CUT-E1).

Bridges Qwen-Audio-4-ASR & Qwen-Audio-4-TTS architectural findings into ChaosCut:
  1. Closes the public HTTP visual-context gap by compiling slide/IDE/HUD OCR tokens
     into weight-50 super-hotwords (<= 50) + weight 1..5 vocabulary (<= 2,000) and
     ~510s speech-boundary chunks (avoiding Earnings22 ~9-min truncation).
  2. Enforces streaming ASR mutual exclusions (speaker_diarization_enabled XOR
     disfluency_removal_enabled; smooth_level 1..4 XOR smooth_prompt), builds
     non-overlapping speaker diarization timelines, restores spaced phonetic acronyms
     (SHAFT, AG-UI, ES256, CHB1), HTML-escapes and wraps pure-Latin callouts in
     <bdi dir="ltr">, and proportionally chunks captions into <= 2 lines without
     truncation.
  3. Plans disentangled speaker_timbre / speaker_prosody & speech_mode ("prosody" vs
     "similarity") dubbing with native duration (0 < d <= 60s) + gap-first 0.88x..1.15x
     absorption, streaming SSE requirement for word_timestamp_enabled, Opus sample-rate
     guard, and mandatory pre-mix dereverb -> house-standards.json loudness target &
     true-peak ceiling master.
"""

from __future__ import annotations

from dataclasses import dataclass
import html
import re
from typing import Any, Sequence

try:
    from _cut3_hardening import (
        load_house_loudness_defaults,
        require_bool,
        require_finite_number,
        require_str,
        require_strict_int,
        strip_cf_format_chars,
    )
except ImportError:
    from ._cut3_hardening import (
        load_house_loudness_defaults,
        require_bool,
        require_finite_number,
        require_str,
        require_strict_int,
        strip_cf_format_chars,
    )

_HOUSE_DEFAULTS = load_house_loudness_defaults()
_HOUSE_AUDIO_SR_HZ: int = _HOUSE_DEFAULTS["audio_sample_rate_hz"]

MAX_SUPER_HOTWORDS: int = 50
MAX_TOTAL_HOTWORDS: int = 2000
SAFE_ASR_CHUNK_MAX_SEC: float = 510.0
OPUS_ALLOWED_SAMPLE_RATES: frozenset[int] = frozenset(
    {8000, 12000, 16000, 24000, _HOUSE_AUDIO_SR_HZ}
)
ALL_ALLOWED_SAMPLE_RATES: frozenset[int] = frozenset(
    {8000, 12000, 16000, 22050, 24000, 44100, _HOUSE_AUDIO_SR_HZ}
)
PREMIX_VOCAL_STEM_LUFS: float = -16.0
MASTER_TARGET_LUFS: float = _HOUSE_DEFAULTS["integrated_lufs"]
MASTER_MAX_TRUE_PEAK_DBTP: float = _HOUSE_DEFAULTS["true_peak_max_dbtp"]

_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
_ACRONYM_FIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bS\s+H\s+A\s+F\s+T\b", re.IGNORECASE), "SHAFT"),
    (re.compile(r"\bA\s+G\s*[-]?\s*U\s+I\b", re.IGNORECASE), "AG-UI"),
    (re.compile(r"\bE\s+S\s*2\s*5\s*6\b", re.IGNORECASE), "ES256"),
    (re.compile(r"\bC\s+H\s+B\s*1\b", re.IGNORECASE), "CHB1"),
    (re.compile(r"\bWeb\s+Driver\s+Bye[-\s]*Die\b", re.IGNORECASE), "WebDriver BiDi"),
)


def _require_sequence(value: Any, name: str) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a non-string Sequence")
    return value


@dataclass(frozen=True)
class DiarizedSpan:
    speaker_id: str
    begin_ms: int
    end_ms: int
    text: str

    def __post_init__(self) -> None:
        require_str(self.speaker_id, "speaker_id", non_empty=True)
        b_ms = require_strict_int(self.begin_ms, "begin_ms", min_value=0)
        e_ms = require_strict_int(self.end_ms, "end_ms", min_value=0)
        if e_ms < b_ms:
            raise ValueError(f"end_ms ({e_ms}) must be >= begin_ms ({b_ms})")
        require_str(self.text, "text", max_len=1_000_000)


def compile_visual_context_hotwords(
    ocr_slide_tokens: Sequence[str],
    domain_terms: Sequence[str],
) -> dict[str, list[dict[str, object]]]:
    """Compile OCR slide/IDE symbols into capped weight-50 super-hotwords + weight-3 vocabulary."""
    ocr_seq = _require_sequence(ocr_slide_tokens, "ocr_slide_tokens")
    term_seq = _require_sequence(domain_terms, "domain_terms")
    seen: set[str] = set()
    super_hw: list[dict[str, object]] = []
    regular_hw: list[dict[str, object]] = []

    for idx, tok in enumerate(ocr_seq):
        clean = strip_cf_format_chars(require_str(tok, f"ocr_slide_tokens[{idx}]")).strip()
        low = clean.lower()
        if len(clean) < 2 or low in seen:
            continue
        seen.add(low)
        if len(super_hw) < MAX_SUPER_HOTWORDS:
            super_hw.append({"text": clean, "weight": 50, "source": "visual_ocr"})
        elif len(super_hw) + len(regular_hw) < MAX_TOTAL_HOTWORDS:
            regular_hw.append({"text": clean, "weight": 4, "source": "visual_ocr_overflow"})

    for idx, term in enumerate(term_seq):
        clean = strip_cf_format_chars(require_str(term, f"domain_terms[{idx}]")).strip()
        low = clean.lower()
        if len(clean) < 2 or low in seen:
            continue
        if len(super_hw) + len(regular_hw) >= MAX_TOTAL_HOTWORDS:
            break
        seen.add(low)
        regular_hw.append({"text": clean, "weight": 3, "source": "domain_glossary"})

    return {"super_hotwords": super_hw, "regular_hotwords": regular_hw}


def validate_streaming_asr_config(
    *,
    speaker_diarization_enabled: bool,
    disfluency_removal_enabled: bool,
    smooth_level: int | None,
    smooth_prompt: str,
) -> tuple[bool, list[str]]:
    """Enforce qwen-audio-4-asr-streaming mutual exclusions before connection start."""
    diar = require_bool(speaker_diarization_enabled, "speaker_diarization_enabled")
    disf = require_bool(disfluency_removal_enabled, "disfluency_removal_enabled")
    level: int | None = None
    if smooth_level is not None:
        level = require_strict_int(smooth_level, "smooth_level")
    prompt = strip_cf_format_chars(require_str(smooth_prompt, "smooth_prompt"))

    errors: list[str] = []
    if diar and disf:
        errors.append("diarization_and_disfluency_mutually_exclusive")
    if level is not None and not (1 <= level <= 4):
        errors.append(f"smooth_level_out_of_range:{level}")
    if level is not None and prompt.strip():
        errors.append("smooth_level_and_smooth_prompt_mutually_exclusive")
    return len(errors) == 0, errors


def plan_speech_boundary_chunks(
    silence_anchors_sec: Sequence[float],
    total_duration_sec: float,
    *,
    max_chunk_sec: float = SAFE_ASR_CHUNK_MAX_SEC,
) -> list[tuple[float, float]]:
    """Slice long recordings at silence anchors <= 510s to avoid ~9-min truncation."""
    anchor_seq = _require_sequence(silence_anchors_sec, "silence_anchors_sec")
    total = require_finite_number(total_duration_sec, "total_duration_sec")
    max_chunk = require_finite_number(max_chunk_sec, "max_chunk_sec", strict_gt=0.0)
    raw_anchors = [
        require_finite_number(a, f"silence_anchors_sec[{idx}]")
        for idx, a in enumerate(anchor_seq)
    ]

    if total <= 0.0:
        return []
    if total <= max_chunk:
        return [(0.0, round(total, 3))]
    anchors = sorted(a for a in raw_anchors if 0.0 < a < total)
    chunks: list[tuple[float, float]] = []
    cursor = 0.0
    while cursor < total:
        if total - cursor <= max_chunk:
            chunks.append((round(cursor, 3), round(total, 3)))
            break
        candidates = [a for a in anchors if cursor < a <= cursor + max_chunk]
        cut = candidates[-1] if candidates else (cursor + max_chunk)
        chunks.append((round(cursor, 3), round(cut, 3)))
        cursor = cut
    return chunks


def normalize_diarized_timeline(spans: Sequence[DiarizedSpan]) -> list[DiarizedSpan]:
    """Clamp micro-overlaps so single-track caption rendering stays strictly monotonic."""
    span_seq = _require_sequence(spans, "spans")
    validated: list[DiarizedSpan] = []
    for idx, sp in enumerate(span_seq):
        if not isinstance(sp, DiarizedSpan):
            raise ValueError(f"spans[{idx}] must be a DiarizedSpan")
        validated.append(sp)
    ordered = sorted(validated, key=lambda s: (s.begin_ms, s.end_ms))
    out: list[DiarizedSpan] = []
    cursor_ms = 0
    for sp in ordered:
        start = max(sp.begin_ms, cursor_ms)
        end = max(start + 10, sp.end_ms)
        out.append(DiarizedSpan(sp.speaker_id, start, end, refine_technical_acronyms(sp.text)))
        cursor_ms = end
    return out


def refine_technical_acronyms(text: str) -> str:
    refined = strip_cf_format_chars(require_str(text, "text", max_len=1_000_000))
    for pat, repl in _ACRONYM_FIXES:
        refined = pat.sub(repl, refined)
    return refined


def format_bdi_callout_and_two_lines(text: str) -> dict[str, object]:
    """HTML-escape text, wrap pure-Latin callouts in <bdi dir='ltr'>, and split into <= 2 lines."""
    clean = refine_technical_acronyms(" ".join(require_str(text, "text").strip().split()))
    has_arabic = bool(_ARABIC_CHAR_RE.search(clean))
    escaped = html.escape(clean, quote=True)
    callout_html = escaped if has_arabic else f'<bdi dir="ltr">{escaped}</bdi>'
    words = clean.split(" ") if clean else []
    if len(words) <= 3:
        lines = [clean] if clean else []
    else:
        total_len = sum(len(w) for w in words)
        acc = 0
        split_idx = 1
        best_diff = total_len
        for idx in range(1, len(words)):
            acc += len(words[idx - 1])
            diff = abs((total_len - acc) - acc)
            if diff < best_diff:
                best_diff = diff
                split_idx = idx
        lines = [" ".join(words[:split_idx]), " ".join(words[split_idx:])]
    return {"has_arabic": has_arabic, "callout_html": callout_html, "caption_lines": lines}


def plan_disentangled_iso_duration_dub(
    *,
    is_cloned_voice: bool,
    is_locked_voice_p: bool,
    speaker_timbre: str | None,
    speaker_prosody: str | None,
    speech_mode: str,
    target_duration_sec: float,
    natural_duration_sec: float,
    inter_sentence_gap_sec: float,
    output_format: str,
    sample_rate_hz: int,
    word_timestamp_enabled: bool,
    sse_streaming_enabled: bool,
    studio_dereverb_applied: bool,
    premix_vocal_lufs: float,
    master_lufs: float,
    master_dbtp: float,
) -> dict[str, object]:
    """Validate Qwen-Audio-4-TTS / local ROG dubbing parameters and loudness gates."""
    cloned = require_bool(is_cloned_voice, "is_cloned_voice")
    locked_voice_p = require_bool(is_locked_voice_p, "is_locked_voice_p")
    timbre = (
        strip_cf_format_chars(require_str(speaker_timbre, "speaker_timbre")).strip()
        if speaker_timbre is not None
        else None
    )
    prosody = (
        strip_cf_format_chars(require_str(speaker_prosody, "speaker_prosody")).strip()
        if speaker_prosody is not None
        else None
    )
    mode = strip_cf_format_chars(require_str(speech_mode, "speech_mode")).strip()
    target_dur = require_finite_number(target_duration_sec, "target_duration_sec")
    natural_dur = require_finite_number(
        natural_duration_sec, "natural_duration_sec", strict_gt=0.0
    )
    gap_sec = require_finite_number(
        inter_sentence_gap_sec, "inter_sentence_gap_sec", min_value=0.0
    )
    out_fmt = strip_cf_format_chars(require_str(output_format, "output_format")).strip().lower()
    sr_hz = require_strict_int(sample_rate_hz, "sample_rate_hz", min_value=1)
    word_ts = require_bool(word_timestamp_enabled, "word_timestamp_enabled")
    sse = require_bool(sse_streaming_enabled, "sse_streaming_enabled")
    dereverb = require_bool(studio_dereverb_applied, "studio_dereverb_applied")
    premix_lufs = require_finite_number(premix_vocal_lufs, "premix_vocal_lufs")
    m_lufs = require_finite_number(master_lufs, "master_lufs")
    m_dbtp = require_finite_number(master_dbtp, "master_dbtp")

    violations: list[str] = []
    if (timbre or prosody) and not cloned:
        violations.append("disentangled_timbre_prosody_requires_cloned_voice")
    if mode not in ("prosody", "similarity"):
        violations.append(f"invalid_speech_mode:{mode}")
    if mode == "similarity" and not cloned:
        violations.append("similarity_mode_requires_cloned_voice")
    if word_ts and not sse:
        violations.append("word_timestamps_require_sse_streaming")
    if out_fmt not in ("wav", "pcm", "flac", "mp3", "aac", "opus"):
        violations.append(f"unsupported_output_format:{out_fmt}")
    if sr_hz not in ALL_ALLOWED_SAMPLE_RATES:
        violations.append(f"unsupported_sample_rate:{sr_hz}")
    if out_fmt == "opus" and sr_hz not in OPUS_ALLOWED_SAMPLE_RATES:
        violations.append(f"opus_forbids_sample_rate:{sr_hz}")
    if not (0.0 < target_dur <= 60.0):
        violations.append(f"duration_outside_0_60s:{target_dur}")

    delta_sec = target_dur - natural_dur
    absorbed_by_gap = abs(delta_sec) <= gap_sec
    ratio = natural_dur / target_dur if target_dur > 0 else 1.0
    if not absorbed_by_gap and not (0.88 <= ratio <= 1.15):
        violations.append(f"iso_duration_ratio_outside_0.88_1.15:{ratio:.3f}")

    use_native_cloud_duration = (not locked_voice_p) and (not absorbed_by_gap)
    atempo_used = False  # permanently banned on Voice P and studio dubs

    if not dereverb:
        violations.append("missing_studio_dereverb")
    if abs(premix_lufs - PREMIX_VOCAL_STEM_LUFS) > 0.5:
        violations.append(f"premix_stem_must_be_-16_lufs:{premix_lufs}")
    if abs(m_lufs - MASTER_TARGET_LUFS) > 1.0 or m_dbtp > MASTER_MAX_TRUE_PEAK_DBTP:
        violations.append(f"master_loudness_violation:{m_lufs}LUFS/{m_dbtp}dBTP")

    return {
        "ok": len(violations) == 0,
        "absorbed_by_gap": absorbed_by_gap,
        "use_native_cloud_duration_param": use_native_cloud_duration,
        "atempo_used": atempo_used,
        "violations": violations,
    }
