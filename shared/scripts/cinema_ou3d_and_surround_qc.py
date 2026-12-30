#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""ChaosCut Formula v9.3 VR Cinema OU-3D stereo export & 5.1/7.1 vocal-pocket loudness QC."""

from __future__ import annotations

import math
from dataclasses import dataclass

_VALID_STEREO_LAYOUTS = frozenset({"MONO_2D", "OU_FULL", "OU_HALF"})
# Cinema/VR masters allow a slightly hotter true-peak ceiling (-1.0 dBTP) than vertical Shorts
# (whose stricter ceiling lives under house key loudness.true_peak_max_dbtp in shared/house-standards.json)
# because theatrical/HRTF playback chains apply calibrated headroom normalization rather than aggressive mobile AAC encoding.
_CINEMA_TRUE_PEAK_CEILING_DBTP = -1.0


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_finite_real(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


@dataclass(frozen=True)
class CinemaMasterInspection:
    width: int
    height: int
    active_crop_top: int
    active_crop_bottom: int
    stereo_layout: str
    audio_channels: int
    integrated_lufs: float
    true_peak_dbtp: float
    center_dialogue_ratio: float
    ou_seam_crosstalk_db: float


def detect_letterbox_roi(luma_rows: list[float], threshold: float = 0.035) -> tuple[int, int]:
    """Detects active content top/bottom row indices with deterministic border scan.

    Enforces even alignment (`% 2`) on `top` and on `bottom` for all even `len(luma_rows)`.
    For odd `n = len(luma_rows)`, `bottom` is clamped to `<= n` so active pixels at index `n - 1`
    are never dropped while keeping `0 <= top < bottom <= n`.
    """
    if not luma_rows or len(luma_rows) < 2:
        raise ValueError("luma_rows must contain at least 2 rows")
    if not _is_finite_real(threshold):
        raise ValueError(f"threshold must be a finite real number, got {threshold!r}")
    for idx, val in enumerate(luma_rows):
        if not _is_finite_real(val):
            raise ValueError(f"luma_rows[{idx}] must be a finite real number, got {val!r}")
    thr = float(threshold)
    n = len(luma_rows)
    top = 0
    while top < n and float(luma_rows[top]) <= thr:
        top += 1
    bottom = n - 1
    while bottom >= top and float(luma_rows[bottom]) <= thr:
        bottom -= 1
    if top > bottom:
        return (0, n)
    # Enforce even alignment (% 2) for YUV420p and Over-Under per-eye packing, clamped to [0, n].
    top_even = (top // 2) * 2
    bottom_even = min(n, ((bottom + 2) // 2) * 2)
    if bottom_even - top_even < 2:
        if top_even + 2 <= n:
            bottom_even = top_even + 2
        else:
            top_even = max(0, ((n - 2) // 2) * 2)
            bottom_even = min(n, max(bottom + 1, top_even + 2))
    return (top_even, bottom_even)


def validate_chaoscut_vr_cinema_master(meta: CinemaMasterInspection) -> dict[str, object]:
    """Validates ChaosCut OU-3D / 2D cinema deliverables before Chaos VR playback.

    Note: The true-peak ceiling is -1.0 dBTP for calibrated VR/cinema HRTF masters, whereas
    vertical Shorts use the stricter house key loudness.true_peak_max_dbtp from shared/house-standards.json.
    """
    errors: list[str] = []
    layout_ok = isinstance(meta.stereo_layout, str) and meta.stereo_layout in _VALID_STEREO_LAYOUTS
    if not layout_ok:
        errors.append(f"unsupported_stereo_layout:{meta.stereo_layout}")

    dims_int = _is_strict_int(meta.width) and _is_strict_int(meta.height)
    if not dims_int or meta.width <= 0 or meta.height <= 0 or (meta.width % 2) != 0 or (meta.height % 2) != 0:
        errors.append("dimensions_must_be_positive_even")
    if layout_ok and meta.stereo_layout == "OU_FULL" and dims_int and (meta.height % 4) != 0:
        errors.append("ou_full_height_must_be_mod_4")

    crop_int = _is_strict_int(meta.active_crop_top) and _is_strict_int(meta.active_crop_bottom)
    active_h = (meta.active_crop_bottom - meta.active_crop_top) if crop_int else 0
    if not crop_int or not dims_int or active_h <= 0 or meta.active_crop_top < 0 or meta.active_crop_bottom > meta.height:
        errors.append("invalid_active_crop_bounds")
    elif (meta.active_crop_top % 2) != 0 or (meta.active_crop_bottom % 2) != 0:
        errors.append("active_crop_not_even_aligned")

    ch_int = _is_strict_int(meta.audio_channels)
    if not ch_int or meta.audio_channels not in {1, 2, 6, 8}:
        errors.append(f"unsupported_channel_count:{meta.audio_channels}")

    if not _is_finite_real(meta.integrated_lufs):
        errors.append("invalid_integrated_lufs")
    elif not (-16.0 <= float(meta.integrated_lufs) <= -13.0):
        errors.append(f"lufs_out_of_cinema_window:{float(meta.integrated_lufs):.2f}")

    if not _is_finite_real(meta.true_peak_dbtp):
        errors.append("invalid_true_peak_dbtp")
    elif float(meta.true_peak_dbtp) > _CINEMA_TRUE_PEAK_CEILING_DBTP:
        errors.append(f"true_peak_exceeds_minus_1dbtp:{float(meta.true_peak_dbtp):.2f}")

    if not _is_finite_real(meta.center_dialogue_ratio) or not (0.0 <= float(meta.center_dialogue_ratio) <= 1.0):
        errors.append("invalid_center_dialogue_ratio")
    elif float(meta.center_dialogue_ratio) < 0.55:
        errors.append("center_dialogue_anchor_too_weak")

    if not _is_finite_real(meta.ou_seam_crosstalk_db):
        errors.append("invalid_ou_seam_crosstalk_db")
    elif layout_ok and meta.stereo_layout in {"OU_FULL", "OU_HALF"} and float(meta.ou_seam_crosstalk_db) > -42.0:
        errors.append("ou_seam_crosstalk_too_high")

    audio_mode = "TRUE_SURROUND_HRTF" if (ch_int and meta.audio_channels >= 6) else "SIMULATED_CINEMA_71_UPMIX"
    video_mode = "NATIVE_STEREO_PASS" if (layout_ok and meta.stereo_layout != "MONO_2D") else "REALTIME_2D_TO_OU3D_VSR"
    active_aspect = round(meta.width / max(1, active_h), 4) if (dims_int and active_h > 0) else 0.0
    return {
        "ok": not errors,
        "errors": errors,
        "audio_mode": audio_mode,
        "video_mode": video_mode,
        "active_aspect": active_aspect,
    }


def compute_mono_collapse_gain_db(left_phase_rad: float, right_phase_rad: float) -> float:
    """Verifies 90-degree quadrature surround decorrelation does not comb-cancel on mono sum."""
    if not _is_finite_real(left_phase_rad) or not _is_finite_real(right_phase_rad):
        raise ValueError("phase arguments must be finite real numbers")
    lp = float(left_phase_rad)
    rp = float(right_phase_rad)
    re = math.cos(lp) + math.cos(rp)
    im = math.sin(lp) + math.sin(rp)
    amp = math.hypot(re, im) / 2.0
    return 20.0 * math.log10(max(1e-6, amp))
