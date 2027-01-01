# SPDX-License-Identifier: Apache-2.0
"""Export studio media QA gates and evidence descriptors to SHAFT Dashboard."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import re
import sys
from typing import Mapping, Sequence

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import house_standards  # noqa: E402

_HEX6_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

CALIBER_V21_TOKENS: dict[str, str] = {
    "canvas_dark": "#0F172A",
    "surface_dark": "#162033",
    "text_dark": "#F8FAFC",
    "accent_dark": "#38BDF8",
    "pass_dark": "#4ADE32",
    "fail_dark": "#F87171",
    "canvas_light": "#F8FAFC",
    "surface_light": "#FFFFFF",
    "text_light": "#0F172A",
    "accent_light": "#0284C7",
    "pass_light": "#15803D",
    "fail_light": "#C4162A",
}

LUFS_TARGET = float(house_standards.get("loudness.integrated_lufs"))
TP_MAX = float(house_standards.get("loudness.true_peak_max_dbtp"))
TARGET_LUFS = LUFS_TARGET
TARGET_DBTP = TP_MAX
LUFS_TOLERANCE = 0.5
STUDIO_QA_CHECKS = 17
PUBLISH_GATE_CHECKS = 143
_LEGACY_BLUE = "#" + bytes((0x00, 0x55, 0x96)).hex().upper()


@dataclass(frozen=True)
class MediaQaCheckResult:
    """Single studio QA or publish-gate check record for SHAFT Dashboard export."""

    check_id: str
    passed: bool
    detail: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.check_id, str) or not self.check_id.strip():
            raise ValueError("check_id must be a non-empty string")
        if not isinstance(self.passed, bool):
            raise ValueError(f"passed must be a bool, got {self.passed!r}")


def _require_non_bool_int(value: object, name: str, *, minimum: int = 0, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an int (not bool), got {value!r}")
    if value < minimum or (maximum is not None and value > maximum):
        raise ValueError(f"{name} out of range [{minimum}, {maximum}]: {value}")
    return value


def _require_finite_float(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number (not bool), got {value!r}")
    try:
        fval = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{name} overflow or invalid number: {value!r}") from None
    if not math.isfinite(fval):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return fval


def _validate_evidence_filename(filename: str) -> str:
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("contact_sheet_filename must be a non-empty filename")
    if "\x00" in filename or "\n" in filename or "\r" in filename:
        raise ValueError(f"Unsafe contact_sheet_filename (control characters forbidden): {filename!r}")
    cleaned = filename.strip()
    p = Path(cleaned)
    if (
        cleaned.startswith("-")
        or p.is_absolute()
        or p.name != cleaned
        or ".." in p.parts
        or "/" in cleaned
        or "\\" in cleaned
    ):
        raise ValueError(f"Unsafe contact_sheet_filename (must be a bare filename): {filename!r}")
    return cleaned


def _resolve_palette(overrides: Mapping[str, str] | None) -> dict[str, str]:
    pal = dict(CALIBER_V21_TOKENS)
    if overrides is not None:
        if not isinstance(overrides, Mapping):
            raise ValueError("palette_overrides must be a mapping")
        for k, v in overrides.items():
            if k not in CALIBER_V21_TOKENS:
                raise ValueError(f"Unknown palette key '{k}'")
            if not isinstance(v, str) or not _HEX6_RE.fullmatch(v.strip()):
                raise ValueError(f"Palette key '{k}' must be a #RRGGBB hex string, got {v!r}")
            norm = v.strip().upper()
            if norm == _LEGACY_BLUE:
                raise ValueError(f"Legacy blue token forbidden in palette key '{k}'")
            pal[k] = norm
    return pal


def build_contact_sheet_evidence(
    *,
    episode_id: str,
    contact_sheet_filename: str = "qa_contact_sheet.png",
    all_ok: bool,
    palette: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Build the MEDIA_EVIDENCE_ATTACHED descriptor event for a studio contact sheet."""
    if not isinstance(episode_id, str) or not episode_id.strip():
        raise ValueError("episode_id must be a non-empty string")
    if not isinstance(all_ok, bool):
        raise ValueError(f"all_ok must be a bool, got {all_ok!r}")
    safe_name = _validate_evidence_filename(contact_sheet_filename)
    pal = _resolve_palette(palette)
    return {
        "type": "MEDIA_EVIDENCE_ATTACHED",
        "episodeId": episode_id.strip(),
        "artifact": safe_name,
        "accentColor": pal["accent_dark"],
        "statusColor": pal["pass_dark"] if all_ok else pal["fail_dark"],
    }


def export_media_qa_to_dashboard(
    *,
    episode_id: str,
    shift_left_passed: int,
    publish_gate_passed: int,
    integrated_lufs: float,
    true_peak_dbtp: float,
    dereverb_applied: bool,
    contact_sheet_filename: str = "qa_contact_sheet.png",
    palette_overrides: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Build SHAFT Dashboard events.ndjson lines and quality-gate.json verdict."""
    if not isinstance(episode_id, str) or not episode_id.strip():
        raise ValueError("episode_id must be a non-empty string")
    ep_id = episode_id.strip()
    sl_passed = _require_non_bool_int(shift_left_passed, "shift_left_passed", minimum=0, maximum=STUDIO_QA_CHECKS)
    pg_passed = _require_non_bool_int(publish_gate_passed, "publish_gate_passed", minimum=0, maximum=PUBLISH_GATE_CHECKS)
    lufs_val = _require_finite_float(integrated_lufs, "integrated_lufs")
    dbtp_val = _require_finite_float(true_peak_dbtp, "true_peak_dbtp")
    if not isinstance(dereverb_applied, bool):
        raise ValueError(f"dereverb_applied must be a bool, got {dereverb_applied!r}")
    safe_sheet = _validate_evidence_filename(contact_sheet_filename)

    palette = _resolve_palette(palette_overrides)

    lufs_ok = abs(lufs_val - LUFS_TARGET) <= LUFS_TOLERANCE
    dbtp_ok = dbtp_val <= TP_MAX
    shift_left_ok = sl_passed == STUDIO_QA_CHECKS
    publish_ok = pg_passed == PUBLISH_GATE_CHECKS
    all_ok = lufs_ok and dbtp_ok and shift_left_ok and publish_ok and dereverb_applied

    failures: list[str] = []
    if not shift_left_ok:
        failures.append(f"shift_left_qa:{sl_passed}/{STUDIO_QA_CHECKS}")
    if not publish_ok:
        failures.append(f"publish_gate:{pg_passed}/{PUBLISH_GATE_CHECKS}")
    if not lufs_ok:
        failures.append(f"loudness_lufs:{lufs_val:.2f}")
    if not dbtp_ok:
        failures.append(f"true_peak_dbtp:{dbtp_val:.2f}")
    if not dereverb_applied:
        failures.append("voice_dereverb_missing")

    evidence_event = build_contact_sheet_evidence(
        episode_id=ep_id,
        contact_sheet_filename=safe_sheet,
        all_ok=all_ok,
        palette=palette,
    )
    events = [
        {
            "type": "MEDIA_QA_SHIFT_LEFT",
            "episodeId": ep_id,
            "passed": sl_passed,
            "total": STUDIO_QA_CHECKS,
            "status": "PASSED" if shift_left_ok else "FAILED",
        },
        {
            "type": "MEDIA_LOUDNESS_AUDIT",
            "episodeId": ep_id,
            "integratedLufs": lufs_val,
            "truePeakDbtp": dbtp_val,
            "dereverbApplied": dereverb_applied,
            "status": "PASSED" if (lufs_ok and dbtp_ok and dereverb_applied) else "FAILED",
        },
        evidence_event,
    ]

    ndjson_lines = [json.dumps(e, sort_keys=True) for e in events]
    quality_gate = {
        "schema": "shaft.quality-gate/v1",
        "episodeId": ep_id,
        "verdict": "PASS" if all_ok else "FAIL",
        "checks": {
            "shiftLeftQa": {"passed": sl_passed, "required": STUDIO_QA_CHECKS},
            "publishGate": {"passed": pg_passed, "required": PUBLISH_GATE_CHECKS},
            "integratedLufs": {"value": lufs_val, "target": LUFS_TARGET, "ok": lufs_ok},
            "truePeakDbtp": {"value": dbtp_val, "max": TP_MAX, "ok": dbtp_ok},
            "dereverbApplied": dereverb_applied,
        },
        "evidence": [safe_sheet],
        "palette": palette,
        "failures": failures,
    }
    return {"eventsNdjsonLines": ndjson_lines, "qualityGateJson": quality_gate}


def _count_unique_passed_results(
    results: Sequence[MediaQaCheckResult],
    name: str,
    expected_total: int,
) -> int:
    seen: set[str] = set()
    passed = 0
    for idx, item in enumerate(results):
        if not isinstance(item, MediaQaCheckResult):
            raise ValueError(f"{name}[{idx}] must be a MediaQaCheckResult, got {item!r}")
        cid = item.check_id.strip()
        if cid in seen:
            raise ValueError(f"Duplicate check_id {cid!r} in {name}")
        seen.add(cid)
        if item.passed:
            passed += 1
    if len(seen) > expected_total:
        raise ValueError(f"{name} has {len(seen)} checks exceeding required {expected_total}")
    return passed


def export_studio_qa_to_dashboard(
    *,
    episode_id: str,
    shift_left_results: Sequence[MediaQaCheckResult] | None = None,
    publish_gate_results: Sequence[MediaQaCheckResult] | None = None,
    shift_left_passed: int | None = None,
    publish_gate_passed: int | None = None,
    integrated_lufs: float,
    true_peak_dbtp: float,
    dereverb_applied: bool,
    contact_sheet_filename: str = "qa_contact_sheet.png",
    palette_overrides: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """Export typed MediaQaCheckResult sequences (or counts) to SHAFT Dashboard NDJSON + quality-gate."""
    if shift_left_results is not None:
        sl_count = _count_unique_passed_results(shift_left_results, "shift_left_results", STUDIO_QA_CHECKS)
    elif shift_left_passed is not None:
        sl_count = shift_left_passed
    else:
        raise ValueError("Provide shift_left_results or shift_left_passed")

    if publish_gate_results is not None:
        pg_count = _count_unique_passed_results(publish_gate_results, "publish_gate_results", PUBLISH_GATE_CHECKS)
    elif publish_gate_passed is not None:
        pg_count = publish_gate_passed
    else:
        raise ValueError("Provide publish_gate_results or publish_gate_passed")

    return export_media_qa_to_dashboard(
        episode_id=episode_id,
        shift_left_passed=sl_count,
        publish_gate_passed=pg_count,
        integrated_lufs=integrated_lufs,
        true_peak_dbtp=true_peak_dbtp,
        dereverb_applied=dereverb_applied,
        contact_sheet_filename=contact_sheet_filename,
        palette_overrides=palette_overrides,
    )
