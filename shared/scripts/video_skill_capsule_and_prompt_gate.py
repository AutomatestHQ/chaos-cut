#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Cross-model video prompt-skill sanitizer, watermark-row ingest guard,
honest-delivery render provenance stamp, and scheduled publish approval hold.
"""
from __future__ import annotations

import math
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
import house_standards  # noqa: E402

SUPPORTED_MODELS: frozenset[str] = frozenset({"claude", "muse", "chatgpt", "gemini"})
BANNED_CHAOS_HEX: frozenset[str] = frozenset({"#005596"})
WATERMARK_KEYWORDS: tuple[str, ...] = (
    "tiktok watermark", "capcut watermark", "shutterstock", "getty images", "istockphoto", "unlicensed logo",
)
VALID_RENDER_BACKENDS: frozenset[str] = frozenset({"ROG_NATIVE_GPU", "CLOUD_VM_CPU_FAILOVER"})
TARGET_LUFS = float(house_standards.get("loudness.integrated_lufs"))
TARGET_LUFS_TOL = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
TARGET_DBTP = float(house_standards.get("loudness.true_peak_max_dbtp"))
_BANNED_CHAOS_RGB_RE = re.compile(
    r"\brgba?\(\s*0+(?:\.0+)?(?:\s*,\s*|\s+)0*85(?:\.0+)?(?:\s*,\s*|\s+)0*150(?:\.0+)?(?:\s*(?:,|/)\s*[^)]*)?\s*\)",
    re.I,
)
_PLUGIN_ROOT_RE = re.compile(r"\$(?:\{CLAUDE_PLUGIN_ROOT\}|CLAUDE_PLUGIN_ROOT\b)[/\\]?")
_PATH_PREFIX = r"(?:/" + r"home/|/Users/|/root/|~/|[A-Za-z]:[/\\])"
_PATH_BODY = r"(?:[^\s\"'<>]| (?=[^\s\"'<>]*(?:[/\\]|\.[A-Za-z0-9]{1,8}(?=[\s\"'<>)\],;]|$))))*"
_HOME_PATH_RE = re.compile(
    rf'(?:"{_PATH_PREFIX}[^"\r\n]*"|\'{_PATH_PREFIX}[^\'\r\n]*\'|(?<![A-Za-z0-9_~]){_PATH_PREFIX}{_PATH_BODY})'
)


def _is_finite_real(v: object) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:
        return False


def sanitize_cross_model_video_prompt(model: str, prompt: str, *, brand: str = "chaos-cut") -> dict[str, Any]:
    norm_model = model.strip().lower()
    if norm_model not in SUPPORTED_MODELS:
        return {"ok": False, "code": "UNSUPPORTED_MODEL", "model": norm_model}
    if "\u2014" in prompt or "\u2014" in brand:
        return {"ok": False, "code": "HB5_EM_DASH_FORBIDDEN", "model": norm_model}
    if brand.strip().lower().startswith("chaos"):
        for hx in BANNED_CHAOS_HEX:
            if hx.lower() in prompt.lower():
                return {"ok": False, "code": "CALIBER_DUO_HEX_FORBIDDEN_ON_CHAOS", "hex": hx}
        if _BANNED_CHAOS_RGB_RE.search(prompt):
            return {"ok": False, "code": "CALIBER_DUO_HEX_FORBIDDEN_ON_CHAOS", "hex": "#005596"}
    cleaned = _PLUGIN_ROOT_RE.sub("", prompt)
    cleaned = _HOME_PATH_RE.sub("<REDACTED_PATH>", cleaned)
    return {"ok": True, "model": norm_model, "brand": brand, "sanitized_prompt": cleaned.strip()}


def check_watermark_row_ingest(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    rejected: list[dict[str, str]] = []
    accepted: list[str] = []
    for row in rows:
        clip_id = str(row.get("clip_id") or "")
        notes = " ".join(str(row.get("notes") or "").lower().split())
        has_watermark = bool(row.get("has_third_party_watermark")) or any(k in notes for k in WATERMARK_KEYWORDS)
        static_pan_only = bool(row.get("is_static_pan_filler"))
        if has_watermark:
            rejected.append({"clip_id": clip_id, "reason": "THIRD_PARTY_WATERMARK_REJECTED"})
        elif static_pan_only:
            rejected.append({"clip_id": clip_id, "reason": "STATIC_PAN_FILLER_REJECTED"})
        else:
            accepted.append(clip_id)
    return {"accepted": accepted, "rejected": rejected, "all_clean": len(rejected) == 0}


def build_honest_delivery_stamp(
    *,
    render_backend: str,
    measured_lufs: float,
    measured_dbtp: float,
    dereverb_applied: bool,
) -> dict[str, Any]:
    if render_backend not in VALID_RENDER_BACKENDS:
        return {"ok": False, "code": "UNKNOWN_RENDER_BACKEND"}
    if not (_is_finite_real(measured_lufs) and _is_finite_real(measured_dbtp)):
        return {"ok": False, "code": "INVALID_LOUDNESS_METRICS", "honest_delivery_verified": False}
    lufs_ok = abs(measured_lufs - TARGET_LUFS) <= TARGET_LUFS_TOL
    dbtp_ok = measured_dbtp <= TARGET_DBTP
    return {
        "ok": lufs_ok and dbtp_ok,
        "render_backend": render_backend,
        "measured_lufs": round(measured_lufs, 2),
        "target_lufs": TARGET_LUFS,
        "measured_dbtp": round(measured_dbtp, 2),
        "target_dbtp_max": TARGET_DBTP,
        "dereverb_applied": dereverb_applied is True,
        "honest_delivery_verified": lufs_ok and dbtp_ok,
    }


def hold_scheduled_publish(
    *,
    job_id: str,
    scheduled_iso: str,
    owner_approved: bool,
) -> dict[str, Any]:
    if owner_approved is not True:
        return {
            "job_id": job_id,
            "scheduled_iso": scheduled_iso,
            "status": "AWAITING_OWNER_APPROVAL",
            "publish_allowed": False,
        }
    return {
        "job_id": job_id,
        "scheduled_iso": scheduled_iso,
        "status": "APPROVED_FOR_PUBLISH",
        "publish_allowed": True,
    }
