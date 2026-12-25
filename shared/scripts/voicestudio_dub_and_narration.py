#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room commercial voice-license gate, measured-rate dubbing autofit,
transactional pronunciation lexicon + O(N) currency verbalizer, content-addressed
long-form chapter planner, and producer-only watermark policy for ChaosCut.

CWE-798 clean (0 PII, 0 secrets, 0 AGPL lines copied from debpalash/VoiceStudio v0.6.3).
Preserves Formula v9.3 (-16.0 LUFS pre-mix vocal stem; master LUFS & true-peak limits
read dynamically from shared/house-standards.json).
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import hmac
import importlib.util
import json
import math
import re
import struct
import unicodedata
from pathlib import Path
from typing import Any, Mapping, Sequence


def _load_house_standards() -> Any:
    try:
        import house_standards as _hs

        return _hs
    except ImportError:  # pragma: no cover - direct spec_from_file_location load
        _spec = importlib.util.spec_from_file_location(
            "house_standards", Path(__file__).resolve().with_name("house_standards.py")
        )
        assert _spec is not None and _spec.loader is not None
        _mod = importlib.util.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        return _mod


_HS = _load_house_standards()

VOCAL_STEM_TARGET_LUFS = -16.0
MASTER_TARGET_LUFS = float(_HS.get("loudness.integrated_lufs"))
MASTER_MAX_TRUE_PEAK_DBTP = float(_HS.get("loudness.true_peak_max_dbtp"))
MIN_CLONE_REF_DURATION_S = 3.0
MAX_CLONE_REF_DURATION_S = 75.0
MIN_NATURAL_TEMPO_RATIO = 0.88
MAX_NATURAL_TEMPO_RATIO = 1.15
MAX_CURRENCY_INT_DIGITS = 30

_HEX64_RE = re.compile(r"\A[0-9a-fA-F]{64}\Z")
_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u2060\ufeff\u00ad]")
_COMMERCIAL_SPDX_ALLOWLIST = frozenset({
    "MIT",
    "APACHE-2.0",
    "BSD-2-CLAUSE",
    "BSD-3-CLAUSE",
    "ISC",
    "0BSD",
    "UNLICENSE",
    "CC0-1.0",
    "CC-BY-4.0",
    "CC-BY-3.0",
    "OPENRAIL-M",
})
_SPDX_OPERATORS = frozenset({"AND", "OR", "WITH"})
_SPDX_SPLIT_RE = re.compile(r"[\s()]+")
_PCM_GUID_TAIL = b"\x00\x00\x10\x00\x80\x00\x00\xaa\x00\x38\x9b\x71"
_INLINE_PHONEME_RE = re.compile(r"\[\[([^\[\]\n]{1,120})\]\]")
_CURRENCY_MAG_RE = re.compile(
    r"(?<![A-Za-z])(?P<sym>R\$|\$|£|€)\s*"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)"
    r"(?:\s+(?P<mag>million|billion|trillion|milh(?:ão|ões)|bilh(?:ão|ões)))?"
    r"(?:\s+(?:dollars?|pounds?|pence|penny|euros?|cents?|reais|real|centavos?)\b)?",
    re.IGNORECASE,
)
# O(N) non-backtracking digit-group matcher preventing v0.6.3 #4971 catastrophic freeze
_LONG_DIGIT_RUN_RE = re.compile(r"\b\d{1,3}(?:[ ,]\d{3}){3,}\b")
_MD_HEADING_RE = re.compile(r"^#{1,3}\s+(.+?)(?:\s+#+)?\s*$")
_PLAIN_HEADING_RE = re.compile(
    r"^(?:CHAPTER|PART|BOOK|SECTION)\s+(?:\d+|(?=[IVXLCDM])M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3}))"
    r"(?:[:.-](?:\s.*)?|\s+-\s*.*|\s*)$"
)

_CURRENCY_NAMES: dict[str, tuple[str, str, str, str]] = {
    "$": ("dollar", "dollars", "cent", "cents"),
    "£": ("pound", "pounds", "penny", "pence"),
    "€": ("euro", "euros", "cent", "cents"),
    "R$": ("real", "reais", "centavo", "centavos"),
}


def _is_finite_nonbool_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _is_nonbool_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _is_commercial_spdx_allowed(spdx_license: Any) -> bool:
    if not isinstance(spdx_license, str):
        return False
    norm = _ZERO_WIDTH_RE.sub("", unicodedata.normalize("NFKC", spdx_license)).strip()
    if not norm or not norm.isascii():
        return False
    tokens = [tok.upper() for tok in _SPDX_SPLIT_RE.split(norm) if tok]
    if not tokens:
        return False
    lic_tokens = [tok for tok in tokens if tok not in _SPDX_OPERATORS]
    if not lic_tokens:
        return False
    return all(tok in _COMMERCIAL_SPDX_ALLOWLIST for tok in lic_tokens)


def _parse_riff_wave(wav_bytes: bytes) -> tuple[int | None, float | None, list[str]]:
    """Walk RIFF/WAVE chunks structurally with strict PCM/float fmt validation."""
    if len(wav_bytes) < 44 or wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        return None, None, ["INVALID_RIFF_WAVE_HEADER"]
    (riff_size,) = struct.unpack_from("<I", wav_bytes, 4)
    if riff_size < 36 or riff_size + 8 != len(wav_bytes):
        return None, None, ["INVALID_RIFF_WAVE_HEADER"]

    offset = 12
    total_len = riff_size + 8
    fmt_info: tuple[int, int, int, int, int, int] | None = None
    data_bytes: int | None = None

    while offset + 8 <= total_len:
        fourcc = wav_bytes[offset : offset + 4]
        (chunk_size,) = struct.unpack_from("<I", wav_bytes, offset + 4)
        payload_start = offset + 8
        payload_end = payload_start + chunk_size
        if payload_end > total_len:
            if fourcc == b"data":
                return None, None, ["TRUNCATED_WAVE_DATA_CHUNK"]
            return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]
        if fourcc == b"fmt ":
            if fmt_info is not None or chunk_size < 16:
                return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]
            audio_fmt, channels, sample_rate_hz, byte_rate, block_align, bits_per_sample = struct.unpack_from(
                "<HHIIHH", wav_bytes, payload_start
            )
            if audio_fmt == 0xFFFE:
                if chunk_size < 40:
                    return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]
                (cb_size,) = struct.unpack_from("<H", wav_bytes, payload_start + 16)
                (valid_bps_field,) = struct.unpack_from("<H", wav_bytes, payload_start + 18)
                if cb_size < 22 or chunk_size < 18 + cb_size or not (1 <= valid_bps_field <= bits_per_sample):
                    return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]
                subfmt = wav_bytes[payload_start + 24 : payload_start + 40]
                if subfmt[4:] != _PCM_GUID_TAIL:
                    return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]
                (sub_tag,) = struct.unpack_from("<I", subfmt, 0)
                if sub_tag not in (1, 3):
                    return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]
                audio_fmt = sub_tag
            fmt_info = (audio_fmt, channels, sample_rate_hz, byte_rate, block_align, bits_per_sample)
        elif fourcc == b"data":
            if data_bytes is not None:
                return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]
            data_bytes = chunk_size
        offset = payload_end + (chunk_size & 1)

    if fmt_info is None or data_bytes is None:
        return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]

    audio_fmt, channels, sample_rate_hz, byte_rate, block_align, bits_per_sample = fmt_info
    valid_bps = (8, 16, 24, 32) if audio_fmt == 1 else (32, 64)
    if (
        audio_fmt not in (1, 3)
        or channels < 1
        or sample_rate_hz < 16000
        or bits_per_sample not in valid_bps
    ):
        return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]
    expected_block_align = channels * (bits_per_sample // 8)
    expected_byte_rate = sample_rate_hz * expected_block_align
    if block_align != expected_block_align or byte_rate != expected_byte_rate:
        return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]
    if data_bytes % block_align != 0:
        return None, None, ["INVALID_WAVE_FMT_OR_DATA_CHUNK"]

    duration_s = round(data_bytes / float(byte_rate), 3)
    return sample_rate_hz, duration_s, []


def verify_voice_asset_commercial_gate(
    *,
    asset_id: str,
    spdx_license: str,
    commercial_use_flag: bool,
    commercial_delivery: bool = True,
    is_cloned_voice: bool = False,
    speaker_consent_verified: bool = False,
    wav_bytes: bytes | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Enforce commercial weight/voice licensing, consent, RIFF WAV header & 3-75s bounds."""
    errors: list[str] = []
    if not isinstance(commercial_delivery, bool):
        errors.append("INVALID_COMMERCIAL_DELIVERY_FLAG")
    elif commercial_delivery:
        if commercial_use_flag is not True or not _is_commercial_spdx_allowed(spdx_license):
            errors.append(f"NON_COMMERCIAL_WEIGHTS_OR_VOICE_FORBIDDEN:{spdx_license}")
    if not isinstance(is_cloned_voice, bool):
        errors.append("INVALID_CLONED_VOICE_FLAG")
    elif is_cloned_voice and speaker_consent_verified is not True:
        errors.append("VOICE_CLONE_CONSENT_REQUIRED")

    wav_buf: bytes | None = None
    if wav_bytes is not None:
        if not isinstance(wav_bytes, (bytes, bytearray)):
            errors.append("INVALID_WAV_BYTES_TYPE")
        else:
            wav_buf = bytes(wav_bytes)

    duration_s: float | None = None
    sample_rate_hz: int | None = None
    if expected_sha256 is not None:
        if not isinstance(expected_sha256, str) or not _HEX64_RE.fullmatch(expected_sha256.strip()):
            errors.append("INVALID_EXPECTED_SHA256")
        elif wav_buf is None:
            errors.append("MISSING_WAV_BYTES_FOR_SHA256")
        else:
            actual = hashlib.sha256(wav_buf).hexdigest()
            if not hmac.compare_digest(actual, expected_sha256.strip().lower()):
                errors.append("VOICE_CLIP_SHA256_MISMATCH")

    if wav_buf is not None:
        sample_rate_hz, duration_s, wav_errs = _parse_riff_wave(wav_buf)
        errors.extend(wav_errs)
        if duration_s is not None and (duration_s < MIN_CLONE_REF_DURATION_S or duration_s > MAX_CLONE_REF_DURATION_S):
            errors.append(f"CLONE_REF_DURATION_OUT_OF_RANGE:{duration_s}")

    return {
        "ok": not errors,
        "asset_id": asset_id,
        "duration_s": duration_s,
        "sample_rate_hz": sample_rate_hz,
        "vocal_stem_target_lufs": VOCAL_STEM_TARGET_LUFS,
        "master_target_lufs": MASTER_TARGET_LUFS,
        "master_max_true_peak_dbtp": MASTER_MAX_TRUE_PEAK_DBTP,
        "errors": errors,
    }


@dataclass(frozen=True)
class DubAutofitSegmentPlan:
    segment_index: int
    speaker_id: str
    slot_duration_s: float
    estimated_natural_s: float
    absorbed_gap_s: float
    tempo_ratio: float
    action: str


def plan_dub_segment_autofit(
    segments: Sequence[Mapping[str, Any]],
    measured_voice_chars_per_s: Mapping[str, float],
    *,
    fallback_language_chars_per_s: float = 14.5,
    max_gap_absorb_s: float = 0.35,
) -> list[DubAutofitSegmentPlan]:
    """Fit dubbed translations to original timestamps using each voice's measured rate (#4944).

    Absorbs trailing inter-segment silence before applying tempo changes, clamps
    natural speech rate within [0.88, 1.15], and flags over-long translations for
    script tightening rather than robotic >1.15x time compression.
    """
    if not _is_finite_nonbool_num(fallback_language_chars_per_s) or float(fallback_language_chars_per_s) <= 0:
        raise ValueError("fallback_language_chars_per_s must be a finite positive number")
    if not _is_finite_nonbool_num(max_gap_absorb_s) or float(max_gap_absorb_s) < 0:
        raise ValueError("max_gap_absorb_s must be a finite non-negative number")

    plans: list[DubAutofitSegmentPlan] = []
    n = len(segments)
    for idx, seg in enumerate(segments):
        if "start_s" not in seg or "end_s" not in seg:
            raise ValueError(f"segment {idx} missing start_s or end_s")
        raw_start, raw_end = seg["start_s"], seg["end_s"]
        if not _is_finite_nonbool_num(raw_start) or not _is_finite_nonbool_num(raw_end):
            raise ValueError(f"segment {idx} start_s/end_s must be finite numbers")
        start_s, end_s = float(raw_start), float(raw_end)
        if start_s < 0 or end_s <= start_s:
            raise ValueError(f"segment {idx} has invalid range ({start_s}, {end_s})")
        slot_s = end_s - start_s
        raw_speaker = seg.get("speaker_id")
        speaker = "default" if raw_speaker is None or raw_speaker == "" else str(raw_speaker)
        text = re.sub(r"\s+", " ", str(seg.get("translated_text") or "").strip())
        raw_rate = measured_voice_chars_per_s.get(speaker)
        if raw_rate is None:
            rate = float(fallback_language_chars_per_s)
        elif not _is_finite_nonbool_num(raw_rate) or float(raw_rate) <= 0:
            raise ValueError(f"speaking rate must be finite and > 0 for speaker {speaker}")
        else:
            rate = float(raw_rate)
        natural_s = len(text) / rate
        if not math.isfinite(natural_s):
            raise ValueError(f"speaking rate produced non-finite duration for speaker {speaker}")

        if idx + 1 < n:
            if "start_s" not in segments[idx + 1]:
                raise ValueError(f"segment {idx + 1} missing start_s")
            raw_next = segments[idx + 1]["start_s"]
            if not _is_finite_nonbool_num(raw_next):
                raise ValueError(f"segment {idx + 1} start_s must be a finite number")
            next_start = float(raw_next)
        else:
            next_start = end_s
        available_gap = max(0.0, min(float(max_gap_absorb_s), (next_start - end_s) * 0.75))
        absorbed = min(available_gap, max(0.0, natural_s - slot_s))
        effective_slot = slot_s + absorbed
        raw_ratio = natural_s / effective_slot
        if not math.isfinite(raw_ratio):
            raise ValueError(f"segment {idx} tempo ratio is non-finite")
        ratio = round(raw_ratio, 4)

        if raw_ratio > MAX_NATURAL_TEMPO_RATIO:
            action = "REWRITE_TRANSLATION_TOO_LONG"
        elif raw_ratio < MIN_NATURAL_TEMPO_RATIO:
            action = "PAD_PAUSE_NATURAL_PACE"
        else:
            action = "FIT_WITHIN_PROSODY_BOUNDS"

        plans.append(
            DubAutofitSegmentPlan(
                segment_index=idx,
                speaker_id=speaker,
                slot_duration_s=round(slot_s, 3),
                estimated_natural_s=round(natural_s, 3),
                absorbed_gap_s=round(absorbed, 3),
                tempo_ratio=ratio,
                action=action,
            )
        )
    return plans


@dataclass(frozen=True)
class PronEntry:
    term: str
    replacement: str
    entry_type: str = "respelling"
    language: str = "*"
    enabled: bool = True


class PronunciationLexicon:
    """Transactional pronunciation dictionary with dry-run [[...]] & O(N) currency expansion."""

    def __init__(self) -> None:
        self._entries: list[PronEntry] = []

    def export_entries(self) -> list[dict[str, Any]]:
        return [
            {
                "term": e.term,
                "replacement": e.replacement,
                "type": e.entry_type,
                "language": e.language,
                "enabled": e.enabled,
            }
            for e in self._entries
        ]

    def import_entries(self, rows: Sequence[Mapping[str, Any]], *, replace: bool = False) -> int:
        """Validate all rows upfront; 1 invalid row aborts the whole import cleanly."""
        staged: list[PronEntry] = []
        for idx, row in enumerate(rows):
            if not isinstance(row, Mapping):
                raise ValueError(f"INVALID_PRONUNCIATION_ROW:{idx}")
            raw_term = row.get("term")
            raw_repl = row.get("replacement")
            raw_type = row.get("type", "respelling")
            raw_lang = row.get("language", "*")
            enabled = row.get("enabled", True)
            if (
                not isinstance(raw_term, str)
                or not isinstance(raw_repl, str)
                or not isinstance(raw_type, str)
                or not isinstance(raw_lang, str)
                or not isinstance(enabled, bool)
            ):
                raise ValueError(f"INVALID_PRONUNCIATION_ROW:{idx}")
            term = raw_term.strip()
            repl = raw_repl.strip()
            etype = raw_type.strip()
            lang = raw_lang.strip()
            if not term or not repl or not lang or etype not in ("respelling", "ipa"):
                raise ValueError(f"INVALID_PRONUNCIATION_ROW:{idx}")
            if len(term) > 256 or len(repl) > 256:
                raise ValueError(f"INVALID_PRONUNCIATION_ROW:{idx}")
            staged.append(PronEntry(term=term, replacement=repl, entry_type=etype, language=lang, enabled=enabled))
        if replace:
            self._entries = staged
        else:
            self._entries.extend(staged)
        return len(staged)

    def preview_text(self, text: str, *, language: str = "en") -> str:
        """Model-free dry-run preview applying single-pass lexicon, currency/number safety & [[...]]."""
        lang_norm = language.lower().strip()
        active_map: dict[str, str] = {}
        for entry in self._entries:
            if entry.language != "*" and entry.language.lower() != lang_norm:
                continue
            if not entry.enabled:
                active_map.pop(entry.term, None)
                continue
            active_map[entry.term] = entry.replacement

        lex_re: re.Pattern[str] | None = None
        if active_map:
            ordered = sorted(active_map.keys(), key=len, reverse=True)
            lex_re = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(t) for t in ordered) + r")(?!\w)")

        parts: list[str] = []
        cursor = 0
        for m in _INLINE_PHONEME_RE.finditer(text):
            plain = text[cursor : m.start()]
            if lex_re is not None:
                plain = lex_re.sub(lambda lm: active_map[lm.group(0)], plain)
            plain = verbalize_currencies_and_number_runs(plain)
            parts.append(plain)
            parts.append(m.group(1).strip())
            cursor = m.end()

        tail = text[cursor:]
        if lex_re is not None:
            tail = lex_re.sub(lambda lm: active_map[lm.group(0)], tail)
        tail = verbalize_currencies_and_number_runs(tail)
        parts.append(tail)
        return "".join(parts)


def verbalize_currencies_and_number_runs(text: str) -> str:
    """Verbalize currency magnitudes (#4952/#4970) and normalize long 3-digit runs in O(N) (#4971)."""

    def _sub_curr(m: re.Match[str]) -> str:
        sym = m.group("sym")
        num_raw = m.group("num")
        mag = m.group("mag")
        sing, plur, sub_sing, sub_plur = _CURRENCY_NAMES.get(sym, ("unit", "units", "cent", "cents"))
        if mag:
            return f"{num_raw} {mag} {plur}"
        # EU thousands+decimal (1.234,56) or EU thousands (1.234)
        if "." in num_raw and "," in num_raw and num_raw.rfind(",") > num_raw.rfind("."):
            whole_s, frac_s = num_raw.rsplit(",", 1)
            whole_digits = whole_s.replace(".", "")
        elif "." in num_raw and re.fullmatch(r"\d{1,3}(?:\.\d{3})+", num_raw):
            whole_s, frac_s = num_raw, ""
            whole_digits = num_raw.replace(".", "")
        # US thousands-grouped integer/decimal: e.g. 1,000 or 1,234,567.89
        elif "," in num_raw and "." in num_raw:
            whole_s, frac_s = num_raw.split(".", 1)
            whole_digits = whole_s.replace(",", "")
        elif "," in num_raw and re.fullmatch(r"\d{1,3}(?:,\d{3})+", num_raw):
            whole_s, frac_s = num_raw, ""
            whole_digits = num_raw.replace(",", "")
        else:
            norm = num_raw.replace(",", ".")
            if "." in norm:
                whole_s, frac_s = norm.split(".", 1)
            else:
                whole_s, frac_s = norm, ""
            whole_digits = whole_s

        if len(whole_digits) > MAX_CURRENCY_INT_DIGITS:
            return m.group(0)
        if len(frac_s) == 2 and frac_s.isdigit():
            whole_i = int(whole_digits)
            frac_i = int(frac_s)
            w_lbl = sing if whole_i == 1 else plur
            f_lbl = sub_sing if frac_i == 1 else sub_plur
            if frac_i == 0:
                return f"{whole_s} {w_lbl}"
            return f"{whole_s} {w_lbl}, {frac_i} {f_lbl}"
        val_lbl = sing if (whole_digits == "1" and (not frac_s or frac_s == "0")) else plur
        return f"{num_raw} {val_lbl}"

    out = _CURRENCY_MAG_RE.sub(_sub_curr, text)
    out = _LONG_DIGIT_RUN_RE.sub(lambda m: " ".join(re.split(r"[ ,]+", m.group(0))), out)
    return out


def plan_longform_chapters(
    script_text: str,
    *,
    voice_id: str,
    lexicon_sha256: str = "default",
) -> list[dict[str, Any]]:
    """Split long-form script into content-addressed chapters without wrapped 'part/book' false headings (#4967)."""
    chapters: list[tuple[str, list[str]]] = []
    cur_title = "Chapter 1"
    cur_lines: list[str] = []
    prev_blank = True

    for raw_line in script_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            if cur_lines:
                cur_lines.append("")
            prev_blank = True
            continue
        md_match = _MD_HEADING_RE.match(stripped) if prev_blank else None
        is_plain = prev_blank and bool(_PLAIN_HEADING_RE.match(stripped))
        if md_match or is_plain:
            body = "\n".join(cur_lines).strip()
            if body:
                chapters.append((cur_title, [body]))
            cur_title = md_match.group(1).strip() if md_match else stripped
            cur_lines = []
        else:
            cur_lines.append(stripped)
        prev_blank = False

    tail = "\n".join(cur_lines).strip()
    if tail:
        chapters.append((cur_title, [tail]))

    planned: list[dict[str, Any]] = []
    for idx, (title, parts) in enumerate(chapters):
        text_norm = parts[0]
        key_payload = json.dumps(
            {
                "voice_id": voice_id,
                "lexicon_sha256": lexicon_sha256,
                "title": title,
                "text": text_norm,
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        cache_key = hashlib.sha256(key_payload).hexdigest()
        planned.append(
            {
                "chapter_index": idx,
                "title": title,
                "text": text_norm,
                "content_cache_key": cache_key,
            }
        )
    return planned


def should_retry_missing_sentence(
    *,
    returned_audio_frames: int,
    attempt: int,
    seed_alters_speaker_identity: bool,
    max_attempts: int = 2,
) -> bool:
    """Retry silent/empty sentence takes ONLY when rotating seed preserves speaker identity (#4944)."""
    if (
        not _is_nonbool_int(returned_audio_frames)
        or returned_audio_frames < 0
        or not _is_nonbool_int(attempt)
        or attempt < 0
        or not _is_nonbool_int(max_attempts)
        or max_attempts < 1
    ):
        raise ValueError("frame counts and attempt counters must be valid integers")
    if not isinstance(seed_alters_speaker_identity, bool):
        raise ValueError("seed_alters_speaker_identity must be a bool")
    if returned_audio_frames > 0 or attempt >= max_attempts or seed_alters_speaker_identity:
        return False
    return True


def evaluate_watermark_provenance(
    *,
    route_kind: str,
    watermark_detector_ready: bool,
    watermark_embedder_ready: bool,
) -> dict[str, Any]:
    """Enforce producer-only synthetic marking (#1169) and fail-closed preview checks (#4951)."""
    if not isinstance(watermark_detector_ready, bool) or not isinstance(watermark_embedder_ready, bool):
        raise ValueError("watermark readiness flags must be booleans")
    if route_kind == "transcoder":
        return {"ok": True, "apply_synthetic_watermark": False, "reason": "PURE_TRANSCODER_PRESERVES_UPSTREAM_PROVENANCE"}
    if route_kind == "synthesis_producer":
        if not watermark_embedder_ready:
            return {"ok": False, "apply_synthetic_watermark": False, "error": "WATERMARK_EMBEDDER_UNAVAILABLE_FAIL_CLOSED"}
        return {"ok": True, "apply_synthetic_watermark": True, "reason": "SYNTHETIC_PRODUCER_STAMPED"}
    if route_kind == "watermark_detect":
        if not watermark_detector_ready:
            return {"ok": False, "detected": None, "error": "WATERMARK_DETECTOR_OFFLINE_UNAVAILABLE"}
        return {"ok": True, "detected": None, "detector_ready": True, "reason": "DETECTOR_READY"}
    raise ValueError(f"unknown route_kind: {route_kind}")
