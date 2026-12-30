# SPDX-License-Identifier: MIT
"""Clean-room Wave CVX ChaosCut VR Spectator B-Roll Crop, Flash Gate & Caliber v2.1 Telemetry HUD Engine.

Transforms dual-eye SBS/OU VR gameplay & cinema captures from `Chaos VR` into comfortable single-eye
spectator B-roll plates (modeled clean-room on `godot-xr-tools` v4.5.2 MIT spectator-camera separation)
with Caliber v2.1 `tabular-nums slashed-zero` FPS/frame-time/disparity HUD specs and WCAG 2.3.1 gating.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

PLATE_SCHEMA = "chaoscut-vr-spectator-plate/v1"
BANNED_HEXES = frozenset({"#005596", "#F2F7FC", "#FFB547", "#06080D", "#10141C", "#FF3B4D"})
MAX_FLASH_HZ = 3.0


def _is_finite_real(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


@dataclass(frozen=True)
class SpectatorCropPlan:
    source_layout: str
    crop_x: int
    crop_y: int
    crop_w: int
    crop_h: int
    target_aspect: str
    ffmpeg_filter: str


def plan_single_eye_spectator_crop(
    source_layout: str,
    src_w: int,
    src_h: int,
    *,
    target_aspect: str = "9:16",
    eye: str = "left",
) -> SpectatorCropPlan:
    """Extracts a single-eye mono plate from SBS/OU stereo captures with even YUV420p dimensions."""
    if not isinstance(source_layout, str) or not isinstance(eye, str) or not isinstance(target_aspect, str):
        raise ValueError("source_layout, eye, and target_aspect must be strings")
    if isinstance(src_w, bool) or not isinstance(src_w, int) or isinstance(src_h, bool) or not isinstance(src_h, int):
        raise ValueError("Source dimensions must be integers")
    if src_w < 64 or src_h < 64:
        raise ValueError("Source dimensions too small")
    layout = source_layout.strip().lower()
    which_eye = eye.strip().lower()
    aspect = target_aspect.strip()
    if which_eye not in ("left", "right"):
        raise ValueError("eye must be 'left' or 'right'")
    if layout == "sbs":
        eye_y = 0
        eye_h = src_h & ~1
        if which_eye == "left":
            eye_x = 0
            eye_w = (src_w // 2) & ~1
        else:
            eye_x = (src_w // 2 + 1) & ~1
            eye_w = (src_w - eye_x) & ~1
    elif layout == "ou":
        eye_x = 0
        eye_w = src_w & ~1
        if which_eye == "left":
            eye_y = 0
            eye_h = (src_h // 2) & ~1
        else:
            eye_y = (src_h // 2 + 1) & ~1
            eye_h = (src_h - eye_y) & ~1
    else:
        raise ValueError(f"Unsupported stereo layout: {source_layout!r}")

    if aspect == "9:16":
        desired_w = min(eye_w, int(round(eye_h * (9.0 / 16.0)))) & ~1
        desired_h = min(eye_h, int(round(desired_w * (16.0 / 9.0)))) & ~1
    elif aspect == "16:9":
        desired_h = min(eye_h, int(round(eye_w * (9.0 / 16.0)))) & ~1
        desired_w = min(eye_w, int(round(desired_h * (16.0 / 9.0)))) & ~1
    else:
        raise ValueError(f"Unsupported target_aspect: {target_aspect!r}")

    cx = eye_x + ((eye_w - desired_w) // 2)
    cy = eye_y + ((eye_h - desired_h) // 2)
    cx &= ~1
    cy &= ~1
    # Guard against rounding down across the right-eye boundary on non-mod-4 dimensions.
    if cx < eye_x:
        cx = eye_x
    if cy < eye_y:
        cy = eye_y
    flt = f"crop={desired_w}:{desired_h}:{cx}:{cy},setsar=1"
    return SpectatorCropPlan(layout, cx, cy, desired_w, desired_h, aspect, flt)


def build_caliber_vr_telemetry_hud_spec(
    *,
    fps: int,
    p99_frame_ms: float,
    disparity_deg: float,
    flash_hz: float,
    dark_mode: bool = True,
) -> dict[str, object]:
    """Builds a Caliber v2.1 HUD overlay descriptor for ChaosCut Remotion Shorts & 16:9 deep-dives."""
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise ValueError(f"fps must be a positive integer, got {fps!r}")
    if not _is_finite_real(p99_frame_ms) or float(p99_frame_ms) < 0.0:
        raise ValueError(f"p99_frame_ms must be a finite non-negative number, got {p99_frame_ms!r}")
    if not _is_finite_real(disparity_deg):
        raise ValueError(f"disparity_deg must be a finite number, got {disparity_deg!r}")
    if not _is_finite_real(flash_hz) or float(flash_hz) < 0.0:
        raise ValueError(f"flash_hz must be a finite non-negative number, got {flash_hz!r}")
    if not isinstance(dark_mode, bool):
        raise ValueError(f"dark_mode must be a bool, got {dark_mode!r}")
    if float(flash_hz) > MAX_FLASH_HZ or abs(float(disparity_deg)) > 1.5:
        raise ValueError("Capture failed WCAG 2.3.1 flash or 1.5 deg stereo comfort gate")
    surface_hex = "#162033" if dark_mode else "#FFFFFF"
    accent_hex = "#4ADE32" if dark_mode else "#3C8527"
    text_hex = "#F8FAFC" if dark_mode else "#0F172A"
    for hx in (surface_hex, accent_hex, text_hex):
        if hx.upper() in BANNED_HEXES:
            raise ValueError(f"Banned Caliber hex: {hx}")
    return {
        "schema": PLATE_SCHEMA,
        "brand_title": "Chaos VR",
        "numeric_css": "tabular-nums slashed-zero",
        "surface_hex": surface_hex,
        "accent_hex": accent_hex,
        "text_hex": text_hex,
        "metrics": {
            "fps": fps,
            "p99_frame_ms": round(float(p99_frame_ms), 2),
            "disparity_deg": round(float(disparity_deg), 2),
            "flash_hz": round(float(flash_hz), 2),
        },
    }
