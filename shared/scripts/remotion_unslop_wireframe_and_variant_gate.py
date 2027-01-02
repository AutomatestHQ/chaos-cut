# SPDX-License-Identifier: MIT
"""Clean-room Remotion greyscale wireframe, domain slop, N=10 trait, and CPU failover gate."""
from __future__ import annotations

from pathlib import Path
import sys
from typing import Any, Mapping, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402

_HOUSE_LOUDNESS = _h.load_house_loudness_defaults()
HOUSE_TARGET_LUFS = _HOUSE_LOUDNESS["integrated_lufs"]
HOUSE_TRUE_PEAK_MAX_DBTP = _HOUSE_LOUDNESS["true_peak_max_dbtp"]
ALIMITER_LIMIT_LINEAR_2DBTP = _HOUSE_LOUDNESS["alimiter_limit_linear_2dbtp"]

SAFE_ZONES: dict[str, tuple[float, float, float, float]] = {
    "9:16": (72.0, 339.0, 1008.0, 1581.0),
    "16:9": (96.0, 72.0, 1824.0, 1008.0),
}
CANVAS_CENTERS: dict[str, tuple[float, float]] = {
    "9:16": (540.0, 960.0),
    "16:9": (960.0, 540.0),
}
PROFILES: dict[str, dict[str, Any]] = {
    "studio_course": {
        "allow": frozenset({"topic_hud", "pip_frame"}),
        "ban": frozenset({"eyebrow_pill_clutter", "infinite_bounce", "fake_stat_banner", "hype_copy"}),
    },
    "arcade_gaming_hud": {
        "allow": frozenset({"cyan_gold_hud_accent", "pixel_companion"}),
        "ban": frozenset({"purple_cyberpunk_gradient", "fake_stat_banner", "hype_copy"}),
    },
}
_HYPE_TOKENS = ("revolutionary", "game-changing", "10x your", "mind-blowing", "unbelievable")
_LEGACY_BLUE_HEX = bytes((0x00, 0x55, 0x96)).hex()


def verify_wireframe_stage_safe_zone(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Validate Stage-1 achromatic wireframe chroma, safe-zone containment, symmetry, and luminance tiers."""
    aspect = _h.require_str(spec.get("aspect", "9:16"), "aspect", non_empty=True, max_len=16).strip()
    if aspect not in SAFE_ZONES:
        raise ValueError(f"Unsupported aspect: {aspect}")
    x0, y0, x1, y1 = SAFE_ZONES[aspect]
    cx, cy = CANVAS_CENTERS[aspect]
    reasons: list[str] = []

    chroma = _h.require_finite_number(spec.get("max_oklch_chroma", 1.0), "max_oklch_chroma", min_value=0.0)
    if chroma > 0.008:
        reasons.append("chroma_exceeds_0.008")

    raw_bbox = spec.get("content_bbox", (0.0, 0.0, 0.0, 0.0))
    if not isinstance(raw_bbox, (tuple, list)) or len(raw_bbox) != 4:
        raise ValueError("content_bbox must be a 4-element sequence (x0, y0, x1, y1)")
    bx = tuple(_h.require_finite_number(v, f"content_bbox[{i}]") for i, v in enumerate(raw_bbox))
    if bx[0] >= bx[2] or bx[1] >= bx[3]:
        reasons.append("degenerate_content_bbox")
    if not (x0 <= bx[0] and y0 <= bx[1] and bx[2] <= x1 and bx[3] <= y1):
        reasons.append("outside_safe_zone")

    center_tol = _h.require_finite_number(spec.get("center_tol_px", 24.0), "center_tol_px", min_value=0.0)
    scx, scy = (bx[0] + bx[2]) / 2.0, (bx[1] + bx[3]) / 2.0
    if abs(scx - cx) > center_tol or abs(scy - cy) > center_tol:
        reasons.append("asymmetric_center_drift")

    raw_tiers = spec.get("luminance_tiers", ())
    tiers = sorted(_h.require_finite_number(t, f"luminance_tiers[{i}]", min_value=0.0, max_value=1.0) for i, t in enumerate(raw_tiers))
    if len(tiers) < 3 or min(b - a for a, b in zip(tiers, tiers[1:])) < 0.14:
        reasons.append("luminance_tier_fail")

    return {"ok": not reasons, "aspect": aspect, "center": (cx, cy), "safe_zone": SAFE_ZONES[aspect], "reasons": reasons}


def audit_chrome_and_motion_slop(
    chrome_tags: Sequence[str], copy_text: str, profile: str = "studio_course"
) -> dict[str, Any]:
    """Audit chrome tags and copy text against domain-scoped anti-slop rules (escape/Cf-resilient)."""
    if isinstance(chrome_tags, (str, bytes)):
        raise ValueError("chrome_tags must be a sequence of tag strings, not a raw string")
    prof_s = _h.require_str(profile, "profile", non_empty=True, max_len=64)
    if prof_s not in PROFILES:
        raise ValueError(f"Unknown profile: {profile}")
    cfg = PROFILES[prof_s]
    low_tags = {
        _h.decode_escapes_fixed_point(_h.require_str(t, f"chrome_tags[{i}]", max_len=128)).strip().lower()
        for i, t in enumerate(chrome_tags)
    }
    low_copy = _h.decode_escapes_fixed_point(_h.require_str(copy_text, "copy_text", max_len=65536)).lower()
    hits = sorted(b for b in cfg["ban"] if b in low_tags)
    if "hype_copy" in cfg["ban"] and any(tok in low_copy for tok in _HYPE_TOKENS):
        hits.append("hype_copy")
    if _LEGACY_BLUE_HEX in low_copy or any(_LEGACY_BLUE_HEX in t for t in low_tags):
        hits.append("legacy_blue_hex")
    return {"ok": not hits, "profile": prof_s, "findings": sorted(set(hits))}


def recombine_shot_variants(variants: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Recombine N=10 orthogonal shot-variant trait winners under a 140-token per-variant budget."""
    if len(variants) != 10:
        raise ValueError("Expected exactly 10 shot variants")
    axes = ("framing", "typography", "palette", "motion")
    seen_ids: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for idx, v in enumerate(variants):
        vid = _h.require_str(v.get("id", ""), f"variants[{idx}].id", non_empty=True, max_len=64)
        if vid in seen_ids:
            raise ValueError(f"Duplicate variant id: {vid}")
        seen_ids.add(vid)
        est_tokens = _h.require_strict_int(v.get("est_tokens", 0), f"variants[{idx}].est_tokens", min_value=0)
        if est_tokens > 140:
            raise ValueError(f"Variant {vid} exceeds 140 tokens")
        raw_scores = v.get("scores")
        if not isinstance(raw_scores, Mapping):
            raise ValueError(f"Variant {vid} missing scores mapping")
        scores = {ax: _h.require_finite_number(raw_scores[ax], f"variants[{idx}].scores.{ax}") for ax in axes}
        normalized.append({"id": vid, "scores": scores})
    winners = {f"{ax}_winner": max(normalized, key=lambda item, a=ax: item["scores"][a])["id"] for ax in axes}
    return {"count": 10, "recombined": winners}


def verify_cloud_cpu_failover_parity(meta: Mapping[str, Any]) -> dict[str, Any]:
    """Verify 0 MiB VRAM CPU Cloud-VM failover parity, dynamic house loudness, and FFmpeg whitelist."""
    errs: list[str] = []
    vram_mib = _h.require_strict_int(meta.get("vram_mib", -1), "vram_mib")
    if vram_mib != 0:
        errs.append("vram_mib_nonzero")
    if meta.get("video_codec_remux") != "copy":
        errs.append("video_codec_remux_not_copy")
    lufs = _h.require_finite_number(meta.get("integrated_lufs", 0.0), "integrated_lufs")
    if abs(lufs - HOUSE_TARGET_LUFS) > 0.01:
        errs.append("lufs_not_minus_14")
    peak = _h.require_finite_number(meta.get("true_peak_dbtp", 0.0), "true_peak_dbtp")
    if peak > HOUSE_TRUE_PEAK_MAX_DBTP:
        errs.append("true_peak_above_minus_1_5")
    if meta.get("alimiter_level_in_out_neutral") is not True:
        errs.append("alimiter_not_neutral")
    if "alimiter_limit_linear" in meta:
        lim = _h.require_finite_number(meta["alimiter_limit_linear"], "alimiter_limit_linear", strict_gt=0.0, max_value=1.0)
        if abs(lim - ALIMITER_LIMIT_LINEAR_2DBTP) > 1e-5:
            errs.append("alimiter_limit_linear_mismatch")
    if "ffmpeg_args" in meta and meta["ffmpeg_args"] is not None:
        try:
            _h.validate_ffmpeg_protocol_whitelist(meta["ffmpeg_args"])
        except ValueError:
            errs.append("invalid_ffmpeg_protocol_whitelist")
    return {
        "ok": not errs,
        "alimiter_limit_linear_2dbtp": ALIMITER_LIMIT_LINEAR_2DBTP,
        "reasons": errs,
    }
