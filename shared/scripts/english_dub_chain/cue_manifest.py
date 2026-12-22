#!/usr/bin/env python3
"""Per-cue prosody manifest schema, builder, validator, and non-destructive speaker refresh.

Clean-room implementation for dubbing pipelines: stores per-cue timing, text, speaker,
prosody controls, and explicit voice overrides, and lets diarization re-runs update speaker
labels by temporal overlap without erasing overrides or edits.
"""
from __future__ import annotations

import copy
import math
from collections.abc import Mapping, Sequence
from typing import Any

SCHEMA_VERSION = 1
DEFAULT_GAIN_DB = 0.0
DEFAULT_SPEED = 1.0

CUE_FIELDS: tuple[str, ...] = (
    "cue_id",
    "start_s",
    "end_s",
    "source_text",
    "translation",
    "speaker",
    "gain_db",
    "speed",
    "direction",
    "instruct",
    "effect_preset",
    "voice_override",
)
_CUE_FIELD_SET = frozenset(CUE_FIELDS)
_ALLOWED_MANIFEST_KEYS = frozenset({"schema_version", "cues", "metadata"})
_ALLOWED_SPAN_KEYS = frozenset({"start_s", "end_s", "speaker"})
_TIE_EPS = 1e-12


def _require_finite_number(value: Any, field_name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field_name} must be a finite number, got {value!r}")
    try:
        num = float(value)
    except OverflowError as exc:
        raise ValueError(f"{field_name} overflows float: {value!r}") from exc
    if not math.isfinite(num):
        raise ValueError(f"{field_name} must be finite, got {value!r}")
    return num


def _require_str(value: Any, field_name: str, *, non_empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string, got {type(value).__name__}")
    if non_empty and not value.strip():
        raise ValueError(f"{field_name} must be non-empty")
    return value


def _require_optional_str(value: Any, field_name: str) -> str | None:
    if value is None:
        return None
    return _require_str(value, field_name)


def validate_cue(cue: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a single cue dict and return a normalized shallow copy."""
    if not isinstance(cue, Mapping):
        raise ValueError(f"cue must be a mapping, got {type(cue).__name__}")
    keys = set(cue.keys())
    missing = [k for k in CUE_FIELDS if k not in keys]
    if missing:
        raise ValueError(f"cue missing required fields: {', '.join(missing)}")
    unknown = sorted(keys - _CUE_FIELD_SET)
    if unknown:
        raise ValueError(f"cue has unknown fields: {', '.join(unknown)}")

    cue_id = _require_str(cue["cue_id"], "cue_id", non_empty=True)
    start_s = _require_finite_number(cue["start_s"], "start_s")
    end_s = _require_finite_number(cue["end_s"], "end_s")
    if start_s < 0.0:
        raise ValueError(f"cue {cue_id!r}: start_s must be >= 0, got {start_s}")
    if end_s < start_s:
        raise ValueError(
            f"cue {cue_id!r}: negative duration (start_s={start_s}, end_s={end_s})"
        )

    gain_db = _require_finite_number(cue["gain_db"], "gain_db")
    speed = _require_finite_number(cue["speed"], "speed")
    if speed <= 0.0:
        raise ValueError(f"cue {cue_id!r}: speed must be > 0, got {speed}")

    return {
        "cue_id": cue_id,
        "start_s": start_s,
        "end_s": end_s,
        "source_text": _require_str(cue["source_text"], "source_text"),
        "translation": _require_str(cue["translation"], "translation"),
        "speaker": _require_str(cue["speaker"], "speaker"),
        "gain_db": gain_db,
        "speed": speed,
        "direction": _require_str(cue["direction"], "direction"),
        "instruct": _require_str(cue["instruct"], "instruct"),
        "effect_preset": _require_optional_str(cue["effect_preset"], "effect_preset"),
        "voice_override": _require_optional_str(cue["voice_override"], "voice_override"),
    }


def build_cue(
    cue_id: str,
    start_s: float,
    end_s: float,
    *,
    source_text: str = "",
    translation: str = "",
    speaker: str = "",
    gain_db: float = DEFAULT_GAIN_DB,
    speed: float = DEFAULT_SPEED,
    direction: str = "",
    instruct: str = "",
    effect_preset: str | None = None,
    voice_override: str | None = None,
) -> dict[str, Any]:
    """Build and validate a single normalized per-cue prosody record."""
    return validate_cue(
        {
            "cue_id": cue_id,
            "start_s": start_s,
            "end_s": end_s,
            "source_text": source_text,
            "translation": translation,
            "speaker": speaker,
            "gain_db": gain_db,
            "speed": speed,
            "direction": direction,
            "instruct": instruct,
            "effect_preset": effect_preset,
            "voice_override": voice_override,
        }
    )


def _normalize_input_cue(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"cue must be a mapping, got {type(raw).__name__}")
    unknown = sorted(set(raw.keys()) - _CUE_FIELD_SET)
    if unknown:
        raise ValueError(f"cue has unknown fields: {', '.join(unknown)}")
    for req in ("cue_id", "start_s", "end_s"):
        if req not in raw:
            raise ValueError(f"cue missing required field: {req}")
    return build_cue(
        raw["cue_id"],
        raw["start_s"],
        raw["end_s"],
        source_text=raw.get("source_text", ""),
        translation=raw.get("translation", ""),
        speaker=raw.get("speaker", ""),
        gain_db=raw.get("gain_db", DEFAULT_GAIN_DB),
        speed=raw.get("speed", DEFAULT_SPEED),
        direction=raw.get("direction", ""),
        instruct=raw.get("instruct", ""),
        effect_preset=raw.get("effect_preset", None),
        voice_override=raw.get("voice_override", None),
    )


def validate_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a full per-cue prosody manifest and return a normalized deep copy."""
    if not isinstance(manifest, Mapping):
        raise ValueError(f"manifest must be a mapping, got {type(manifest).__name__}")
    unknown = sorted(set(manifest.keys()) - _ALLOWED_MANIFEST_KEYS)
    if unknown:
        raise ValueError(f"manifest has unknown fields: {', '.join(unknown)}")
    if "schema_version" not in manifest:
        raise ValueError("manifest missing required field: schema_version")
    version = manifest["schema_version"]
    if isinstance(version, bool) or version != SCHEMA_VERSION:
        raise ValueError(
            f"unsupported schema_version: {version!r} (expected {SCHEMA_VERSION})"
        )
    if "cues" not in manifest:
        raise ValueError("manifest missing required field: cues")
    raw_cues = manifest["cues"]
    if isinstance(raw_cues, (str, bytes)) or not isinstance(raw_cues, Sequence):
        raise ValueError("manifest cues must be a sequence")

    seen_ids: set[str] = set()
    cues: list[dict[str, Any]] = []
    for raw in raw_cues:
        cue = validate_cue(raw)
        cid = cue["cue_id"]
        if cid in seen_ids:
            raise ValueError(f"duplicate cue_id: {cid!r}")
        seen_ids.add(cid)
        cues.append(cue)

    out: dict[str, Any] = {"schema_version": SCHEMA_VERSION, "cues": cues}
    if "metadata" in manifest:
        meta = manifest["metadata"]
        if not isinstance(meta, Mapping):
            raise ValueError("manifest metadata must be a mapping")
        out["metadata"] = copy.deepcopy(dict(meta))
    return out


def build_manifest(
    cues: Sequence[Mapping[str, Any]],
    *,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build and validate a manifest from full or partial cue mappings."""
    if isinstance(cues, (str, bytes)) or not isinstance(cues, Sequence):
        raise ValueError("cues must be a sequence")
    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "cues": [_normalize_input_cue(c) for c in cues],
    }
    if metadata is not None:
        if not isinstance(metadata, Mapping):
            raise ValueError("metadata must be a mapping")
        manifest["metadata"] = copy.deepcopy(dict(metadata))
    return validate_manifest(manifest)


def _validate_span(span: Mapping[str, Any]) -> tuple[float, float, str]:
    if not isinstance(span, Mapping):
        raise ValueError(f"diarization span must be a mapping, got {type(span).__name__}")
    unknown = sorted(set(span.keys()) - _ALLOWED_SPAN_KEYS)
    if unknown:
        raise ValueError(f"diarization span has unknown fields: {', '.join(unknown)}")
    for req in ("start_s", "end_s", "speaker"):
        if req not in span:
            raise ValueError(f"diarization span missing required field: {req}")
    start_s = _require_finite_number(span["start_s"], "span.start_s")
    end_s = _require_finite_number(span["end_s"], "span.end_s")
    if start_s < 0.0:
        raise ValueError(f"diarization span start_s must be >= 0, got {start_s}")
    if end_s < start_s:
        raise ValueError(
            f"diarization span negative duration (start_s={start_s}, end_s={end_s})"
        )
    speaker = _require_str(span["speaker"], "span.speaker", non_empty=True)
    return start_s, end_s, speaker


def _pick_speaker(
    start_s: float,
    end_s: float,
    current_speaker: str,
    spans: list[tuple[float, float, str]],
) -> str:
    overlaps: dict[str, float] = {}
    first_start: dict[str, float] = {}
    for sp_start, sp_end, spk in spans:
        ov = min(end_s, sp_end) - max(start_s, sp_start)
        if ov > 0.0:
            overlaps[spk] = overlaps.get(spk, 0.0) + ov
            if spk not in first_start or sp_start < first_start[spk]:
                first_start[spk] = sp_start
    if not overlaps:
        return current_speaker
    best = max(overlaps.values())
    tied = [spk for spk, ov in overlaps.items() if best - ov <= _TIE_EPS]
    if current_speaker in tied:
        return current_speaker
    return min(tied, key=lambda spk: (first_start[spk], spk))


def reanalyze_speakers(
    manifest: Mapping[str, Any],
    new_diarization_spans: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Return a new manifest with speakers updated by max temporal overlap.

    Preserves every cue's cue_id, start_s, end_s, source_text, translation, gain_db,
    speed, direction, instruct, effect_preset, and explicit voice_override verbatim.
    Does not mutate the input manifest.
    """
    out = validate_manifest(manifest)
    if isinstance(new_diarization_spans, (str, bytes)) or not isinstance(
        new_diarization_spans, Sequence
    ):
        raise ValueError("new_diarization_spans must be a sequence")
    spans = [_validate_span(sp) for sp in new_diarization_spans]

    for cue in out["cues"]:
        cue["speaker"] = _pick_speaker(
            cue["start_s"],
            cue["end_s"],
            cue["speaker"],
            spans,
        )
    return out
