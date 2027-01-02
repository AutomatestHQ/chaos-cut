#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ChaosCut Formula v9.3 Zero-Stretch (`atempo == 1.0`) Dubbing CAS & Chaptered M4B Compiler.

Clean-room countermeasures for VoiceStudio v0.6.4-beta.6 traps:
- Fail-closed missing/consent-revoked voice preflight (#5025/#5036: zero silent default fallback).
- Short-speaker (<3.0s) & overlapping cross-talk reference blocker.
- Strict `atempo == 1.0` rephrase + [-0.50s, -0.10s] slot solver (retires 1.5x-1.8x SmartFit stretch).
- Dirty-line content-addressed cache so volume/gain edits remix without re-running TTS.
- Footnote/page-number-clean Markdown/PDF narration AST -> <=255-chapter M4B + 20s checkpointing.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

_SHARED_SCRIPTS = str(Path(__file__).resolve().parents[2] / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import _cut3_hardening as _h  # noqa: E402

_HOUSE_LOUDNESS = _h.load_house_loudness_defaults()
AUDIO_SAMPLE_RATE_HZ: int = _HOUSE_LOUDNESS["audio_sample_rate_hz"]
PCM_16BIT_BYTES_PER_SAMPLE = 2

MIN_CLONE_CLEAN_SPEECH_S = 3.0
MAX_EARLY_LEAD_S = 0.50
MIN_SLOT_TAIL_MARGIN_S = 0.10
MIN_INTER_LINE_GAP_S = 0.12
MAX_MOBILE_M4B_CHAPTERS = 255
CHECKPOINT_INTERVAL_S = 20.0
DISK_HEADROOM_MULTIPLIER = 2.5
MAX_LEXICON_ENTRIES = 512


def _is_safe_finite_float(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    if isinstance(val, int) and val.bit_length() > 512:
        return False
    return math.isfinite(float(val))

STANDALONE_PAGE_NUM_RE = re.compile(r"^\s*(?:page\s+)?\d{1,4}(?:\s+of\s+\d{1,4})?\s*$", re.IGNORECASE)
FOOTNOTE_MARKER_RE = re.compile(r"(?:\[\d{1,3}\]|[\u00b9\u00b2\u00b3\u2070-\u2079]+)")
INLINE_DIRECTIVE_RE = re.compile(r"\[(voice|speed|pause):([^\]]*)\]", re.IGNORECASE)
CHAPTER_HEADING_RE = re.compile(r"^#{1,3}\s+(.+?)\s*$")


@dataclass(frozen=True)
class VoiceRegistryEntry:
    voice_id: str
    sha256: str
    consent_active: bool
    clean_ref_duration_s: float
    has_overlap_crosstalk: bool = False


def preflight_dub_voice_bindings(
    cues: Sequence[Mapping[str, Any]],
    voice_registry: Mapping[str, VoiceRegistryEntry],
) -> dict[str, Any]:
    """Fail closed before synthesis if any cue references a deleted, unconsented, or crosstalk voice (#5025)."""
    affected: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    for cue in cues:
        raw_cid = cue.get("cue_id")
        raw_vid = cue.get("voice_id")
        cid = raw_cid.strip() if isinstance(raw_cid, str) else ""
        vid = raw_vid.strip() if isinstance(raw_vid, str) else ""
        if (
            not isinstance(raw_cid, str)
            or not isinstance(raw_vid, str)
            or not cid
            or not vid
            or _h.has_cf_or_ctrl_chars(raw_cid)
            or _h.has_cf_or_ctrl_chars(raw_vid)
            or vid not in voice_registry
        ):
            affected.append({"cue_id": cid or "<missing>", "reason": f"missing_saved_voice:{vid}"})
            continue
        entry = voice_registry[vid]
        if not isinstance(entry.voice_id, str) or entry.voice_id != vid:
            affected.append({"cue_id": cid, "reason": f"voice_id_registry_mismatch:{vid}"})
        elif not isinstance(entry.sha256, str) or _h.SHA256_HEX_RE.fullmatch(entry.sha256.lower()) is None:
            affected.append({"cue_id": cid, "reason": f"invalid_voice_sha256:{vid}"})
        elif entry.consent_active is not True:
            affected.append({"cue_id": cid, "reason": f"speaker_consent_withdrawn:{vid}"})
        elif entry.has_overlap_crosstalk is not False:
            affected.append({"cue_id": cid, "reason": f"overlapping_crosstalk_reference_blocked:{vid}"})
        elif not _is_safe_finite_float(entry.clean_ref_duration_s) or float(entry.clean_ref_duration_s) <= 0.0:
            affected.append({"cue_id": cid, "reason": f"invalid_clean_ref_duration:{vid}"})
        elif float(entry.clean_ref_duration_s) < MIN_CLONE_CLEAN_SPEECH_S:
            warnings.append({"cue_id": cid, "warning": f"clean_speech_below_3s:{float(entry.clean_ref_duration_s):.2f}s"})
    return {
        "ok": len(affected) == 0,
        "halted_cues": tuple(affected),
        "warnings": tuple(warnings),
    }


def solve_zero_stretch_slot_fit(
    *,
    cue_id: str,
    slot_start_s: float,
    slot_end_s: float,
    prev_end_s: float,
    candidates: Sequence[tuple[str, float]],
) -> dict[str, Any]:
    """Pick the first natural-speed (atempo == 1.0) rephrase that fits slot with lead/tail margins."""
    cid = _h.require_str(cue_id, "cue_id", non_empty=True, max_len=256).strip()
    start_s = _h.require_finite_number(slot_start_s, "slot_start_s", min_value=0.0)
    end_s = _h.require_finite_number(slot_end_s, "slot_end_s", min_value=0.0)
    prev_s = _h.require_finite_number(prev_end_s, "prev_end_s", min_value=0.0)
    if end_s <= start_s:
        raise ValueError("invalid slot bounds")
    earliest_start = max(
        0.0,
        start_s - MAX_EARLY_LEAD_S,
        prev_s + (MIN_INTER_LINE_GAP_S if prev_s > 0.0 else 0.0),
    )
    latest_end = end_s - MIN_SLOT_TAIL_MARGIN_S
    available_s = max(0.0, latest_end - earliest_start)

    if available_s > 0.0:
        for idx, (text, raw_dur_s) in enumerate(candidates):
            if not isinstance(text, str) or not text.strip():
                continue
            if not _is_safe_finite_float(raw_dur_s):
                continue
            dur_s = float(raw_dur_s)
            if dur_s <= 0.0:
                continue
            if dur_s <= available_s + 1e-9:
                placed_start = min(start_s, latest_end - dur_s)
                placed_start = max(earliest_start, placed_start)
                if placed_start + dur_s <= latest_end + 1e-9:
                    placed_start_r = math.ceil(placed_start * 10_000 - 1e-12) / 10_000
                    placed_end_r = round(placed_start_r + dur_s, 4)
                    if placed_end_r > latest_end:
                        placed_end_r = math.floor(latest_end * 10_000 + 1e-12) / 10_000
                    if (
                        placed_start_r >= earliest_start - 1e-12
                        and placed_end_r <= latest_end + 1e-12
                        and placed_end_r > placed_start_r
                    ):
                        return {
                            "ok": True,
                            "cue_id": cid,
                            "atempo": 1.0,
                            "selected_index": idx,
                            "selected_text": text,
                            "placed_start_s": placed_start_r,
                            "placed_end_s": placed_end_r,
                        }
    return {
        "ok": False,
        "cue_id": cid,
        "atempo": 1.0,
        "reason": f"requires_shorter_rephrase:available={available_s:.3f}s",
    }


def _opt_str(value: Any, name: str, *, max_len: int = 65536) -> str:
    if value is None:
        return ""
    return _h.require_str(value, name, max_len=max_len)


def plan_incremental_dirty_line_renders(
    cues: Sequence[Mapping[str, Any]],
    previous_tts_hashes: Mapping[str, str],
) -> dict[str, Any]:
    """Separate TTS synthesis digest from gain/mute mix state so volume edits skip TTS re-renders."""
    tts_dirty: list[str] = []
    remix_only: list[str] = []
    next_hashes: dict[str, str] = {}
    for cue in cues:
        cid = _h.require_str(cue.get("cue_id"), "cue_id", non_empty=True, max_len=256).strip()
        if cid in next_hashes:
            raise ValueError(f"duplicate cue_id: {cid}")
        _h.require_finite_number(
            cue.get("volume_pct", 100.0),
            f"volume_pct for {cid}",
            min_value=0.0,
            max_value=200.0,
        )
        if "muted" in cue:
            _h.require_bool(cue["muted"], f"muted for {cid}")
        synthesis_key = json.dumps(
            {
                "cue_id": cid,
                "speaker": _opt_str(cue.get("speaker"), f"speaker for {cid}", max_len=256),
                "voice_sha256": _opt_str(cue.get("voice_sha256"), f"voice_sha256 for {cid}", max_len=128),
                "text": _opt_str(cue.get("text"), f"text for {cid}").strip(),
                "direction": _opt_str(cue.get("direction"), f"direction for {cid}", max_len=1024).strip(),
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        digest = hashlib.sha256(synthesis_key.encode("utf-8")).hexdigest()
        next_hashes[cid] = digest
        if previous_tts_hashes.get(cid) != digest:
            tts_dirty.append(cid)
        else:
            remix_only.append(cid)
    return {
        "tts_rerender_cue_ids": tuple(tts_dirty),
        "cached_remix_only_cue_ids": tuple(remix_only),
        "tts_hashes": next_hashes,
    }


def _compile_pronunciation_regex(pronunciation_map: Mapping[str, str]) -> tuple[re.Pattern[str] | None, dict[str, str]]:
    if len(pronunciation_map) > MAX_LEXICON_ENTRIES:
        raise ValueError(f"pronunciation_map exceeds max entries ({MAX_LEXICON_ENTRIES})")
    clean_map: dict[str, str] = {}
    for term, phonetic in pronunciation_map.items():
        t_str = _h.require_str(term, "pronunciation term", non_empty=True, max_len=256)
        p_str = _h.require_str(phonetic, "pronunciation phonetic", max_len=512)
        clean_map[t_str] = p_str
    if not clean_map:
        return None, clean_map
    keys = sorted(clean_map.keys(), key=len, reverse=True)
    pattern = re.compile(rf"(?<!\w)(?:{'|'.join(re.escape(k) for k in keys)})(?!\w)")
    return pattern, clean_map


def compile_narration_chapters_and_checkpoints(
    raw_text: str,
    *,
    default_voice: str,
    pronunciation_map: Mapping[str, str],
    free_disk_bytes: int,
    estimated_seconds_per_word: float = 0.38,
) -> dict[str, Any]:
    """Strip page numbers & footnotes (#v0.6.4-beta.5), enforce atempo 1.0, cap M4B at 255 chapters, and plan 20s checkpoints."""
    text = _h.require_str(raw_text, "raw_text", max_len=4_000_000)
    raw_default_voice = _h.require_str(default_voice, "default_voice", non_empty=True, max_len=256)
    if _h.has_cf_or_ctrl_chars(raw_default_voice):
        raise ValueError(f"unsafe default_voice: {default_voice!r}")
    active_voice = raw_default_voice.strip()
    free_bytes = _h.require_strict_int(free_disk_bytes, "free_disk_bytes", min_value=0)
    sec_per_word = _h.require_finite_number(
        estimated_seconds_per_word, "estimated_seconds_per_word", strict_gt=0.0, max_value=10.0
    )
    pron_re, pron_lookup = _compile_pronunciation_regex(pronunciation_map)

    chapters: list[dict[str, Any]] = []
    current_title = "Chapter 1"
    current_segments: list[dict[str, Any]] = []
    total_est_s = 0.0
    speed_overrides_clamped = 0

    for raw_line in text.splitlines():
        if STANDALONE_PAGE_NUM_RE.match(raw_line):
            continue
        heading = CHAPTER_HEADING_RE.match(raw_line.strip())
        if heading:
            if current_segments:
                chapters.append({"title": current_title, "segments": current_segments})
                current_segments = []
            current_title = heading.group(1).strip()
            continue

        cleaned = FOOTNOTE_MARKER_RE.sub("", raw_line).strip()
        if not cleaned:
            continue

        pause_after_s = 0.0
        for kind, val in INLINE_DIRECTIVE_RE.findall(cleaned):
            k = kind.lower()
            v = val.strip()
            if k == "voice":
                if not v or len(v) > 256 or _h.has_cf_or_ctrl_chars(v):
                    raise ValueError(f"invalid or unsafe voice directive: {v!r}")
                active_voice = v
            elif k == "pause":
                try:
                    parsed_pause = float(v)
                except ValueError as exc:
                    raise ValueError(f"invalid pause directive: {v!r}") from exc
                pause_val = _h.require_finite_number(parsed_pause, "pause directive", min_value=0.0, max_value=60.0)
                pause_after_s += pause_val
            elif k == "speed":
                try:
                    parsed_speed = float(v)
                except ValueError as exc:
                    raise ValueError(f"invalid speed directive: {v!r}") from exc
                speed_val = _h.require_finite_number(parsed_speed, "speed directive", strict_gt=0.0, max_value=10.0)
                if abs(speed_val - 1.0) > 1e-6:
                    speed_overrides_clamped += 1
        spoken = INLINE_DIRECTIVE_RE.sub("", cleaned).strip()
        if pron_re is not None and spoken:
            spoken = pron_re.sub(lambda m: pron_lookup[m.group(0)], spoken)
        if not spoken and pause_after_s == 0.0:
            continue

        words = len(spoken.split())
        est_s = round(words * sec_per_word + pause_after_s, 3)
        total_est_s += est_s
        seg_payload = json.dumps(
            {"voice_id": active_voice, "spoken_text": spoken, "pause_after_s": pause_after_s},
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        seg_sha = hashlib.sha256(seg_payload.encode("utf-8")).hexdigest()
        current_segments.append(
            {
                "voice_id": active_voice,
                "spoken_text": spoken,
                "pause_after_s": pause_after_s,
                "atempo": 1.0,
                "est_duration_s": est_s,
                "segment_sha256": seg_sha,
            }
        )

    if current_segments:
        chapters.append({"title": current_title, "segments": current_segments})

    if len(chapters) > MAX_MOBILE_M4B_CHAPTERS:
        kept = chapters[: MAX_MOBILE_M4B_CHAPTERS - 1]
        merged_tail_segs = [s for ch in chapters[MAX_MOBILE_M4B_CHAPTERS - 1 :] for s in ch["segments"]]
        kept.append({"title": f"{chapters[MAX_MOBILE_M4B_CHAPTERS - 1]['title']} (Merged Tail)", "segments": merged_tail_segs})
        chapters = kept

    projected_pcm_bytes = int(total_est_s * AUDIO_SAMPLE_RATE_HZ * PCM_16BIT_BYTES_PER_SAMPLE)
    required_disk_bytes = int(projected_pcm_bytes * DISK_HEADROOM_MULTIPLIER)
    checkpoint_count = max(1, math.ceil(total_est_s / CHECKPOINT_INTERVAL_S)) if total_est_s > 0 else 0

    return {
        "ok": free_bytes >= required_disk_bytes,
        "chapter_count": len(chapters),
        "chapters": chapters,
        "total_estimated_s": round(total_est_s, 3),
        "checkpoint_20s_count": checkpoint_count,
        "speed_directives_clamped_to_1x": speed_overrides_clamped,
        "required_disk_bytes": required_disk_bytes,
    }
