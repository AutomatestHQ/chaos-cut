# SPDX-License-Identifier: MIT
"""Frame-pure Window-Seat callout, zoom-loupe, shade pull, and FLIP morph planner.

Stdlib-only, CPU-only Cloud-VM safe (0 MiB VRAM), 30 fps frame-deterministic
planner banning wall-clock animation libraries (WSA-CUT-E1). Supports 9:16
(1080x1920) and 16:9 (1920x1080) canvases with html.escape on overlay strings,
prefers-reduced-motion 0 ms settle snap, and dynamic house loudness validation
loaded from shared/house-standards.json.
"""
from __future__ import annotations

from dataclasses import dataclass
import html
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

FPS = 30
TARGET_VRAM_MIB = 0
BANNED_WALL_CLOCK_LIBS: tuple[str, ...] = ("gsap", "animejs", "typed.js")

VERTICAL_CANVAS = (1080, 1920)
VERTICAL_CENTER = (540.0, 960.0)
VERTICAL_SAFE_X = (72, 1008)
VERTICAL_SAFE_Y = (339, 1581)
VERTICAL_LOWER_ROW_MAX_X = 772

LANDSCAPE_CANVAS = (1920, 1080)
LANDSCAPE_CENTER = (960.0, 540.0)
LANDSCAPE_SAFE_X = (96, 1824)
LANDSCAPE_SAFE_Y = (60, 1020)

HOUSE_TARGET_LUFS = _HOUSE_LOUDNESS["integrated_lufs"]
HOUSE_LUFS_TOLERANCE = 0.5
HOUSE_MAX_TRUE_PEAK_DBTP = _HOUSE_LOUDNESS["true_peak_max_dbtp"]
ALIMITER_LIMIT_LINEAR_2DBTP = _HOUSE_LOUDNESS["alimiter_limit_linear_2dbtp"]

REEL_OUTER_RADIUS_PX = 32.0
REEL_INNER_RADIUS_PX = 24.0
REEL_PADDING_PX = 8.0
CALIBER_ACCENT_HEX = "#3C8527"
CALIBER_CALLOUT_HEX = "#0F172A"
CALIBER_PULSE_HEX = "#4ADE32"
CALIBER_WARN_HEX = "#C4162A"

_MAX_FRAME_SPAN = 100_000
_WALL_CLOCK_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (lib, re.compile(rf"\b{re.escape(lib)}\b", re.IGNORECASE))
    for lib in BANNED_WALL_CLOCK_LIBS
)


@dataclass(frozen=True)
class CalloutPill:
    frame_start: int
    frame_end: int
    x: float
    y: float
    label_html: str
    accent_hex: str


@dataclass(frozen=True)
class ZoomLoupeFrame:
    frame: int
    outer_radius_px: float
    inner_radius_px: float
    padding_px: float
    concentric_ok: bool
    center_x: float
    center_y: float


@dataclass(frozen=True)
class CabinShadeFrame:
    frame: int
    pull_progress: float
    warm_amber_occlusion: float


@dataclass(frozen=True)
class FlipMorphFrame:
    frame: int
    progress: float
    x: float
    y: float
    width: float
    height: float
    border_radius_px: float


def validate_no_wall_clock_libs(source_text: str) -> dict[str, Any]:
    """Reject wall-clock animation libraries that break frame-pure 30 fps renders."""
    text = _h.require_str(source_text or "", "source_text", max_len=1_000_000, reject_nul=False)
    decoded = _h.decode_escapes_fixed_point(text)
    hits = [lib for lib, pat in _WALL_CLOCK_PATTERNS if pat.search(text) or pat.search(decoded)]
    return {"ok": not hits, "banned_hits": hits, "vram_mib": TARGET_VRAM_MIB}


def validate_house_loudness(integrated_lufs: float, true_peak_dbtp: float) -> dict[str, Any]:
    """Validate audio master against dynamic house targets (-14.0 LUFS, <= -1.5 dBTP)."""
    lufs_f = _h.require_finite_number(integrated_lufs, "integrated_lufs")
    peak_f = _h.require_finite_number(true_peak_dbtp, "true_peak_dbtp")
    lufs_ok = abs(lufs_f - HOUSE_TARGET_LUFS) <= HOUSE_LUFS_TOLERANCE
    peak_ok = peak_f <= HOUSE_MAX_TRUE_PEAK_DBTP
    return {
        "ok": lufs_ok and peak_ok,
        "integrated_lufs": lufs_f,
        "true_peak_dbtp": peak_f,
        "lufs_ok": lufs_ok,
        "peak_ok": peak_ok,
        "alimiter_limit_linear_2dbtp": ALIMITER_LIMIT_LINEAR_2DBTP,
    }


def canvas_spec(aspect: str) -> dict[str, Any]:
    """Return geometry constraints for '9:16' or '16:9'."""
    norm = _h.require_str(aspect, "aspect", non_empty=True, max_len=16).strip()
    if norm == "9:16":
        return {
            "aspect": "9:16",
            "width": VERTICAL_CANVAS[0],
            "height": VERTICAL_CANVAS[1],
            "center": VERTICAL_CENTER,
            "safe_x": VERTICAL_SAFE_X,
            "safe_y": VERTICAL_SAFE_Y,
            "lower_row_max_x": VERTICAL_LOWER_ROW_MAX_X,
        }
    if norm == "16:9":
        return {
            "aspect": "16:9",
            "width": LANDSCAPE_CANVAS[0],
            "height": LANDSCAPE_CANVAS[1],
            "center": LANDSCAPE_CENTER,
            "safe_x": LANDSCAPE_SAFE_X,
            "safe_y": LANDSCAPE_SAFE_Y,
            "lower_row_max_x": LANDSCAPE_SAFE_X[1],
        }
    raise ValueError(f"Unsupported aspect ratio: {aspect!r}")


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(value)))


def _ease_out_cubic(t: float) -> float:
    x = _clamp(t, 0.0, 1.0)
    return 1.0 - (1.0 - x) ** 3


def plan_callout_pill(
    label: str,
    *,
    frame_start: int,
    frame_end: int,
    x: float,
    y: float,
    aspect: str = "9:16",
    lower_row: bool = False,
    accent_hex: str = CALIBER_ACCENT_HEX,
) -> CalloutPill:
    """Create a safe-zone-clamped, HTML-escaped design-inspector callout pill."""
    f_start = _h.require_strict_int(frame_start, "frame_start", min_value=0)
    f_end = _h.require_strict_int(frame_end, "frame_end", min_value=f_start + 1)
    x_f = _h.require_finite_number(x, "x")
    y_f = _h.require_finite_number(y, "y")
    lower_b = _h.require_bool(lower_row, "lower_row")
    safe_hex = _h.require_hex_color(accent_hex, "accent_hex")
    raw_label = _h.strip_cf_format_chars(_h.require_str(label, "label", max_len=1024))
    spec = canvas_spec(aspect)
    max_x = spec["lower_row_max_x"] if lower_b else spec["safe_x"][1]
    clamped_x = _clamp(x_f, spec["safe_x"][0], max_x)
    clamped_y = _clamp(y_f, spec["safe_y"][0], spec["safe_y"][1])
    safe_label = html.escape(raw_label, quote=True)
    return CalloutPill(
        frame_start=f_start,
        frame_end=f_end,
        x=clamped_x,
        y=clamped_y,
        label_html=safe_label,
        accent_hex=safe_hex,
    )


def plan_concentric_zoom_loupe(
    frame_start: int,
    frame_end: int,
    *,
    outer_radius_px: float = REEL_OUTER_RADIUS_PX,
    inner_radius_px: float = REEL_INNER_RADIUS_PX,
    padding_px: float = REEL_PADDING_PX,
    aspect: str = "9:16",
) -> tuple[ZoomLoupeFrame, ...]:
    """Generate frame-pure concentric corner zoom-loupe samples."""
    f_start = _h.require_strict_int(frame_start, "frame_start", min_value=0)
    f_end = _h.require_strict_int(frame_end, "frame_end", min_value=f_start, max_value=f_start + _MAX_FRAME_SPAN)
    outer_f = _h.require_finite_number(outer_radius_px, "outer_radius_px", min_value=0.0)
    inner_f = _h.require_finite_number(inner_radius_px, "inner_radius_px", min_value=0.0)
    pad_f = _h.require_finite_number(padding_px, "padding_px", min_value=0.0)
    spec = canvas_spec(aspect)
    cx, cy = spec["center"]
    expected = max(0.0, outer_f - pad_f)
    ok = abs(inner_f - expected) <= 0.5
    return tuple(
        ZoomLoupeFrame(
            frame=f,
            outer_radius_px=outer_f,
            inner_radius_px=inner_f,
            padding_px=pad_f,
            concentric_ok=ok,
            center_x=cx,
            center_y=cy,
        )
        for f in range(f_start, f_end + 1)
    )


def plan_cabin_shade_pull(
    frame_start: int,
    frame_end: int,
    *,
    max_occlusion: float = 0.65,
    reduced_motion: bool = False,
) -> tuple[CabinShadeFrame, ...]:
    """Plan skeuomorphic cabin-shade pull (0.0 -> 1.0) with warm amber occlusion."""
    f_start = _h.require_strict_int(frame_start, "frame_start", min_value=0)
    f_end = _h.require_strict_int(
        frame_end, "frame_end", min_value=f_start + 1, max_value=f_start + _MAX_FRAME_SPAN
    )
    occ_f = _h.require_finite_number(max_occlusion, "max_occlusion", min_value=0.0, max_value=1.0)
    rm_b = _h.require_bool(reduced_motion, "reduced_motion")
    span = float(f_end - f_start)
    frames: list[CabinShadeFrame] = []
    for f in range(f_start, f_end + 1):
        p = 1.0 if rm_b else _ease_out_cubic((f - f_start) / span)
        progress_value = round(p, 6)
        frames.append(
            CabinShadeFrame(
                frame=f,
                pull_progress=progress_value,
                warm_amber_occlusion=round(progress_value * occ_f, 6),
            )
        )
    return tuple(frames)


def _validate_rect(rect: Mapping[str, float], name: str) -> dict[str, float]:
    return {
        "x": _h.require_finite_number(rect["x"], f"{name}.x"),
        "y": _h.require_finite_number(rect["y"], f"{name}.y"),
        "width": _h.require_finite_number(rect["width"], f"{name}.width", strict_gt=0.0),
        "height": _h.require_finite_number(rect["height"], f"{name}.height", strict_gt=0.0),
    }


def plan_shared_element_flip_morph(
    start_rect: Mapping[str, float],
    end_rect: Mapping[str, float],
    *,
    frame_start: int,
    frame_end: int,
    start_radius_px: float = REEL_OUTER_RADIUS_PX,
    end_radius_px: float = REEL_INNER_RADIUS_PX,
    reduced_motion: bool = False,
) -> tuple[FlipMorphFrame, ...]:
    """Interpolate a Login-to-Boarding-Pass FLIP morph at 30 fps (0 ms snap under reduced_motion)."""
    f_start = _h.require_strict_int(frame_start, "frame_start", min_value=0)
    f_end = _h.require_strict_int(
        frame_end, "frame_end", min_value=f_start + 1, max_value=f_start + _MAX_FRAME_SPAN
    )
    sr = _validate_rect(start_rect, "start_rect")
    er = _validate_rect(end_rect, "end_rect")
    r_start = _h.require_finite_number(start_radius_px, "start_radius_px", min_value=0.0)
    r_end = _h.require_finite_number(end_radius_px, "end_radius_px", min_value=0.0)
    rm_b = _h.require_bool(reduced_motion, "reduced_motion")
    span = float(f_end - f_start)
    out: list[FlipMorphFrame] = []
    for f in range(f_start, f_end + 1):
        e = 1.0 if rm_b else _ease_out_cubic((f - f_start) / span)
        out.append(
            FlipMorphFrame(
                frame=f,
                progress=round(e, 6),
                x=round(sr["x"] + (er["x"] - sr["x"]) * e, 3),
                y=round(sr["y"] + (er["y"] - sr["y"]) * e, 3),
                width=round(sr["width"] + (er["width"] - sr["width"]) * e, 3),
                height=round(sr["height"] + (er["height"] - sr["height"]) * e, 3),
                border_radius_px=round(r_start + (r_end - r_start) * e, 3),
            )
        )
    return tuple(out)


def build_window_seat_reel_plan(
    *,
    aspect: str = "9:16",
    callout_labels: Sequence[str] = ("32px outer", "24px inner", "8px pad"),
    integrated_lufs: float = HOUSE_TARGET_LUFS,
    true_peak_dbtp: float = -1.6,
    source_code: str = "",
    reduced_motion: bool = False,
) -> dict[str, Any]:
    """Assemble a complete deterministic 30 fps Window-Seat Reel plan."""
    rm_b = _h.require_bool(reduced_motion, "reduced_motion")
    lib_check = validate_no_wall_clock_libs(source_code)
    audio_check = validate_house_loudness(integrated_lufs, true_peak_dbtp)
    spec = canvas_spec(aspect)
    pills = [
        plan_callout_pill(
            lbl,
            frame_start=idx * 30,
            frame_end=(idx + 1) * 30,
            x=spec["center"][0],
            y=spec["safe_y"][1] - 40,
            aspect=aspect,
            lower_row=True,
        )
        for idx, lbl in enumerate(callout_labels)
    ]
    loupe = plan_concentric_zoom_loupe(0, 29, aspect=aspect)
    shade = plan_cabin_shade_pull(30, 59, reduced_motion=rm_b)
    morph = plan_shared_element_flip_morph(
        {"x": 120.0, "y": 500.0, "width": 840.0, "height": 520.0},
        {"x": 96.0, "y": 420.0, "width": 888.0, "height": 680.0},
        frame_start=60,
        frame_end=75,
        reduced_motion=rm_b,
    )
    ok = bool(lib_check["ok"] and audio_check["ok"] and all(x.concentric_ok for x in loupe))
    return {
        "ok": ok,
        "fps": FPS,
        "vram_mib": TARGET_VRAM_MIB,
        "reduced_motion": rm_b,
        "canvas": spec,
        "wall_clock_check": lib_check,
        "loudness_check": audio_check,
        "callout_count": len(pills),
        "callout_pills": pills,
        "loupe_frames": len(loupe),
        "shade_frames": len(shade),
        "morph_frames": len(morph),
        "has_nan": any(math.isnan(m.x) or math.isnan(m.y) for m in morph),
    }
