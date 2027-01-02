# SPDX-License-Identifier: MIT
"""CPU-only 3D globe, anti-slop split-wipe, and swarm-build replay planner (0 MiB VRAM)."""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import html
import json
import math
from pathlib import Path
import re
from typing import Any
import unicodedata

_HOUSE_STANDARDS_PATH = Path(__file__).resolve().parents[2] / "shared" / "house-standards.json"
_HEX_COLOR_RE = re.compile(r"\A#[0-9A-Fa-f]{6}\Z")
_LATIN_METRIC_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.,/%+\-: ]*[A-Za-z0-9%]|[0-9]+")
_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_GOLDEN_ANGLE = math.pi * (3.0 - math.sqrt(5.0))
_MAX_INT_BITS = 64
_MAX_DURATION_S = 3600.0
_MAX_DOTS = 100_000
_MAX_STR_LEN = 65_536


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a bool")
    return value


def _require_strict_int(
    value: Any,
    name: str,
    *,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be a strict non-bool int")
    if value.bit_length() > _MAX_INT_BITS:
        raise ValueError(f"{name} exceeds {_MAX_INT_BITS}-bit bound")
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None and value > max_value:
        raise ValueError(f"{name} must be <= {max_value}")
    return value


def _require_finite_number(
    value: Any,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    strict_gt: float | None = None,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite non-bool number")
    if isinstance(value, int) and value.bit_length() > 512:
        raise ValueError(f"{name} exceeds numeric bit bound")
    num = float(value)
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite")
    if min_value is not None and num < min_value:
        raise ValueError(f"{name} must be >= {min_value}")
    if max_value is not None and num > max_value:
        raise ValueError(f"{name} must be <= {max_value}")
    if strict_gt is not None and not (num > strict_gt):
        raise ValueError(f"{name} must be > {strict_gt}")
    return num


def _require_str(
    value: Any,
    name: str,
    *,
    non_empty: bool = False,
    max_len: int = _MAX_STR_LEN,
) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a str")
    if len(value) > max_len:
        raise ValueError(f"{name} exceeds max length {max_len}")
    if "\x00" in value:
        raise ValueError(f"{name} must not contain NUL bytes")
    if non_empty and not value.strip():
        raise ValueError(f"{name} must be non-empty")
    return value


def _require_sequence(value: Any, name: str, *, non_empty: bool = False) -> Sequence[Any]:
    if isinstance(value, (str, bytes, bytearray)) or not isinstance(value, Sequence):
        raise ValueError(f"{name} must be a sequence, not a raw str/bytes")
    if non_empty and len(value) == 0:
        raise ValueError(f"{name} must be non-empty")
    return value


def _load_house_loudness_defaults() -> dict[str, float]:
    data = json.loads(_HOUSE_STANDARDS_PATH.read_text(encoding="utf-8"))
    loud = data["loudness"]
    return {
        "integrated_lufs": _require_finite_number(loud["integrated_lufs"], "loudness.integrated_lufs"),
        "true_peak_max_dbtp": _require_finite_number(
            loud["true_peak_max_dbtp"], "loudness.true_peak_max_dbtp"
        ),
    }


_HOUSE_LOUDNESS = _load_house_loudness_defaults()

CALIBER_SLATE_BG = "#0F172A"
CALIBER_PANEL_BG = "#162033"
_FORBIDDEN_LEGACY_HEX = "#" + bytes((0x00, 0x55, 0x96)).hex().upper()
FORBIDDEN_HEX_SET: frozenset[str] = frozenset({_FORBIDDEN_LEGACY_HEX})
PURPLE_SLOP_HEXES: frozenset[str] = frozenset(
    {"#7C3AED", "#8B5CF6", "#9333EA", "#A855F7", "#6D28D9"}
)
HOUSE_LUFS_TARGET: float = _HOUSE_LOUDNESS["integrated_lufs"]
HOUSE_LUFS_TOLERANCE = 0.5
HOUSE_TRUE_PEAK_CEIL_DBTP: float = _HOUSE_LOUDNESS["true_peak_max_dbtp"]
VRAM_BUDGET_MIB = 0
CANVAS_PROFILES: dict[str, tuple[int, int, tuple[int, int]]] = {
    "9:16": (1080, 1920, (540, 960)),
    "16:9": (1920, 1080, (960, 540)),
}
FSI = "\u2068"
PDI = "\u2069"


@dataclass(frozen=True)
class GlobeBarSpec:
    label: str
    lat_deg: float
    lon_deg: float
    value: float
    color_hex: str = "#38BDF8"


@dataclass(frozen=True)
class SwarmStageSpec:
    module_id: str
    label: str
    weight: float
    bundle_kb: float


def _check_hex(c: str) -> str:
    raw = _require_str(c, "color_hex", non_empty=True, max_len=16)
    if _HEX_COLOR_RE.fullmatch(raw) is None:
        raise ValueError(f"invalid_hex_color:{raw!r}")
    norm = raw.upper()
    if norm in FORBIDDEN_HEX_SET:
        raise ValueError(f"forbidden_brand_hex:{norm}")
    return norm


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _ease_out_cubic(t: float) -> float:
    u = 1.0 - _clamp(t, 0.0, 1.0)
    return 1.0 - u * u * u


def _validate_point3(pt: Any, name: str = "pt") -> tuple[float, float, float]:
    seq = _require_sequence(pt, name)
    if len(seq) != 3:
        raise ValueError(f"{name} must have length 3")
    return (
        _require_finite_number(seq[0], f"{name}[0]"),
        _require_finite_number(seq[1], f"{name}[1]"),
        _require_finite_number(seq[2], f"{name}[2]"),
    )


def spherical_fibonacci_lattice(n_points: int, radius: float = 1.0) -> list[dict[str, float]]:
    count = _require_strict_int(n_points, "n_points", min_value=8, max_value=_MAX_DOTS)
    rad = _require_finite_number(radius, "radius", strict_gt=0.0)
    dots: list[dict[str, float]] = []
    for i in range(count):
        y = 1.0 - (2.0 * (i + 0.5) / count)
        r_xz = math.sqrt(max(0.0, 1.0 - y * y))
        th = _GOLDEN_ANGLE * i
        x, z = math.cos(th) * r_xz, math.sin(th) * r_xz
        dots.append(
            {
                "x": round(x * rad, 6),
                "y": round(y * rad, 6),
                "z": round(z * rad, 6),
                "lat_deg": round(math.degrees(math.asin(_clamp(y, -1.0, 1.0))), 4),
                "lon_deg": round(math.degrees(math.atan2(z, x)), 4),
            }
        )
    return dots


def lat_lon_to_cartesian(lat_deg: float, lon_deg: float, r: float) -> tuple[float, float, float]:
    lat = _require_finite_number(lat_deg, "lat_deg")
    lon = _require_finite_number(lon_deg, "lon_deg")
    rad = _require_finite_number(r, "r", min_value=0.0)
    la, lo = math.radians(_clamp(lat, -90.0, 90.0)), math.radians(lon)
    return (
        rad * math.cos(la) * math.cos(lo),
        rad * math.sin(la),
        rad * math.cos(la) * math.sin(lo),
    )


def _rot_y(pt: tuple[float, float, float], yaw: float) -> tuple[float, float, float]:
    x, y, z = _validate_point3(pt, "pt")
    angle = _require_finite_number(yaw, "yaw")
    c, s = math.cos(angle), math.sin(angle)
    return (x * c + z * s, y, -x * s + z * c)


def project_point(
    pt: tuple[float, float, float],
    *,
    mode: str,
    center: tuple[int, int],
    scale_px: float,
    camera_z: float = 3.2,
) -> dict[str, Any]:
    x, y, z = _validate_point3(pt, "pt")
    proj_mode = _require_str(mode, "mode", non_empty=True, max_len=32)
    ctr = _require_sequence(center, "center")
    if len(ctr) != 2:
        raise ValueError("center must have length 2")
    cx = _require_strict_int(ctr[0], "center[0]")
    cy = _require_strict_int(ctr[1], "center[1]")
    scale = _require_finite_number(scale_px, "scale_px", strict_gt=0.0)
    cam_z = _require_finite_number(camera_z, "camera_z", strict_gt=0.25)
    if proj_mode == "orthographic":
        f = 1.0
    elif proj_mode == "perspective":
        f = cam_z / max(0.25, cam_z - z)
    else:
        raise ValueError(f"unsupported_projection:{proj_mode}")
    return {
        "x": round(cx + x * scale * f, 2),
        "y": round(cy - y * scale * f, 2),
        "depth": round(z, 5),
        "visible": z >= -0.15,
    }


def plan_globe_keyframes(
    bars: Sequence[GlobeBarSpec],
    *,
    aspect: str = "9:16",
    fps: int = 30,
    duration_s: float = 4.0,
    n_dots: int = 96,
    projection: str = "perspective",
    prefers_reduced_motion: bool = False,
    stack_glass_layers: int = 2,
    yaw_speed_deg_s: float = 18.0,
) -> dict[str, Any]:
    bar_seq = _require_sequence(bars, "bars")
    aspect_key = _require_str(aspect, "aspect", non_empty=True, max_len=16)
    fps_val = _require_strict_int(fps, "fps")
    dur = _require_finite_number(duration_s, "duration_s", strict_gt=0.0, max_value=_MAX_DURATION_S)
    dots_count = _require_strict_int(n_dots, "n_dots", min_value=8, max_value=_MAX_DOTS)
    proj_mode = _require_str(projection, "projection", non_empty=True, max_len=32)
    reduced = _require_bool(prefers_reduced_motion, "prefers_reduced_motion")
    glass = _require_strict_int(stack_glass_layers, "stack_glass_layers", min_value=0, max_value=3)
    yaw_in = _require_finite_number(yaw_speed_deg_s, "yaw_speed_deg_s")

    if aspect_key not in CANVAS_PROFILES or fps_val not in (30, 60):
        raise ValueError("invalid_globe_canvas_params")
    if proj_mode not in ("orthographic", "perspective"):
        raise ValueError(f"unsupported_projection:{proj_mode}")

    validated_bars: list[tuple[str, float, float, float, str]] = []
    for idx, bar in enumerate(bar_seq):
        if not isinstance(bar, GlobeBarSpec):
            raise ValueError(f"bars[{idx}] must be a GlobeBarSpec")
        label = _require_str(bar.label, f"bars[{idx}].label", non_empty=True, max_len=256)
        lat = _require_finite_number(bar.lat_deg, f"bars[{idx}].lat_deg")
        lon = _require_finite_number(bar.lon_deg, f"bars[{idx}].lon_deg")
        val = _require_finite_number(bar.value, f"bars[{idx}].value", min_value=0.0)
        color = _check_hex(bar.color_hex)
        validated_bars.append((label, lat, lon, val, color))

    w, h, center = CANVAS_PROFILES[aspect_key]
    scale = min(w, h) * 0.28
    max_val = max((val for _, _, _, val, _ in validated_bars), default=1.0) or 1.0
    dots = spherical_fibonacci_lattice(dots_count, 1.0)
    frames = max(1, int(round(dur * fps_val)))
    yaw_spd = 0.0 if reduced else yaw_in
    kfs: list[dict[str, Any]] = []
    for i in range(frames):
        t = 0.0 if reduced else i / max(1, frames - 1)
        ext = 1.0 if reduced else _ease_out_cubic(min(1.0, t / 0.6))
        yaw = math.radians(yaw_spd * (i / fps_val))
        pbars = []
        for label, lat, lon, val, color in validated_bars:
            hr = 0.12 + 0.58 * (val / max_val) * ext
            base = _rot_y(lat_lon_to_cartesian(lat, lon, 1.0), yaw)
            tip = _rot_y(lat_lon_to_cartesian(lat, lon, 1.0 + hr), yaw)
            pbars.append(
                {
                    "label": label,
                    "height_ratio": round(hr, 4),
                    "color_hex": color,
                    "base": project_point(base, mode=proj_mode, center=center, scale_px=scale),
                    "tip": project_point(tip, mode=proj_mode, center=center, scale_px=scale),
                }
            )
        kfs.append(
            {
                "frame": i,
                "time_s": round(i / fps_val, 4),
                "yaw_deg": round(math.degrees(yaw), 3),
                "extrusion": round(ext, 4),
                "bars": pbars,
                "stack_glass_layers": glass,
            }
        )
    return {
        "vram_mib": VRAM_BUDGET_MIB,
        "raster_texture_used": False,
        "texture_policy": "procedural_fibonacci_no_three_globe_125",
        "aspect": aspect_key,
        "width": w,
        "height": h,
        "center": list(center),
        "fps": fps_val,
        "projection": proj_mode,
        "prefers_reduced_motion": reduced,
        "lattice_dot_count": len(dots),
        "keyframes": kfs,
    }


def isolate_bdi_metrics(text: str) -> tuple[str, str]:
    raw_in = _require_str(text, "text", max_len=_MAX_STR_LEN)
    raw = "".join(ch for ch in raw_in if unicodedata.category(ch) != "Cf")
    if not _ARABIC_CHAR_RE.search(raw):
        return (raw, html.escape(raw, quote=True))
    plain = _LATIN_METRIC_RE.sub(lambda m: f"{FSI}{m.group(0)}{PDI}", raw)
    parts: list[str] = []
    pos = 0
    for m in _LATIN_METRIC_RE.finditer(raw):
        parts.append(html.escape(raw[pos : m.start()], quote=True))
        parts.append(f'<bdi dir="ltr">{html.escape(m.group(0), quote=True)}</bdi>')
        pos = m.end()
    parts.append(html.escape(raw[pos:], quote=True))
    return (plain, "".join(parts))


def plan_anti_slop_split_wipe(
    callouts: Sequence[str],
    *,
    aspect: str = "9:16",
    fps: int = 30,
    duration_s: float = 3.0,
    before_bg_hex: str = "#7C3AED",
    after_bg_hex: str = CALIBER_SLATE_BG,
    after_panel_hex: str = CALIBER_PANEL_BG,
    prefers_reduced_motion: bool = False,
) -> dict[str, Any]:
    callout_seq = _require_sequence(callouts, "callouts")
    aspect_key = _require_str(aspect, "aspect", non_empty=True, max_len=16)
    fps_val = _require_strict_int(fps, "fps")
    dur = _require_finite_number(duration_s, "duration_s", strict_gt=0.0, max_value=_MAX_DURATION_S)
    reduced = _require_bool(prefers_reduced_motion, "prefers_reduced_motion")

    if aspect_key not in CANVAS_PROFILES:
        raise ValueError(f"unsupported_aspect:{aspect_key}")
    if fps_val not in (30, 60):
        raise ValueError("invalid_wipe_fps")

    before_h = _check_hex(before_bg_hex)
    after_h = _check_hex(after_bg_hex)
    panel_h = _check_hex(after_panel_hex)
    if after_h != CALIBER_SLATE_BG or panel_h != CALIBER_PANEL_BG:
        raise ValueError("after_palette_must_match_caliber_v21_slate")

    validated_callouts = [
        _require_str(item, f"callouts[{idx}]", max_len=1024) for idx, item in enumerate(callout_seq)
    ]
    w, h, center = CANVAS_PROFILES[aspect_key]
    frames = max(1, int(round(dur * fps_val)))
    track = [
        {
            "frame": i,
            "divider_x_px": round(
                w
                * (
                    0.5
                    if reduced
                    else 0.5 + 0.32 * math.sin((i / max(1, frames - 1)) * 2.0 * math.pi)
                ),
                1,
            ),
            "glyph": "<>",
        }
        for i in range(frames)
    ]
    rendered_callouts = []
    for raw in validated_callouts:
        plain_bdi, html_bdi = isolate_bdi_metrics(raw)
        rendered_callouts.append({"raw": raw, "plain_bdi": plain_bdi, "html_bdi": html_bdi})
    return {
        "vram_mib": VRAM_BUDGET_MIB,
        "aspect": aspect_key,
        "width": w,
        "height": h,
        "center": list(center),
        "before_bg_hex": before_h,
        "before_flagged_purple_slop": before_h in PURPLE_SLOP_HEXES,
        "after_bg_hex": after_h,
        "after_panel_hex": panel_h,
        "prefers_reduced_motion": reduced,
        "divider_track": track,
        "callouts": rendered_callouts,
    }


def plan_swarm_build_replay(
    stages: Sequence[SwarmStageSpec],
    *,
    fps: int = 30,
    duration_s: float = 6.0,
    integrated_lufs: float | None = None,
    true_peak_dbtp: float | None = None,
    prefers_reduced_motion: bool = False,
) -> dict[str, Any]:
    stage_seq = _require_sequence(stages, "stages", non_empty=True)
    fps_val = _require_strict_int(fps, "fps")
    dur = _require_finite_number(duration_s, "duration_s", strict_gt=0.0, max_value=_MAX_DURATION_S)
    reduced = _require_bool(prefers_reduced_motion, "prefers_reduced_motion")

    if fps_val not in (30, 60):
        raise ValueError("invalid_swarm_params")

    lufs_val = (
        HOUSE_LUFS_TARGET
        if integrated_lufs is None
        else _require_finite_number(integrated_lufs, "integrated_lufs")
    )
    tp_val = (
        HOUSE_TRUE_PEAK_CEIL_DBTP
        if true_peak_dbtp is None
        else _require_finite_number(true_peak_dbtp, "true_peak_dbtp")
    )
    if abs(lufs_val - HOUSE_LUFS_TARGET) > HOUSE_LUFS_TOLERANCE:
        raise ValueError(f"lufs_out_of_range:{lufs_val}")
    if tp_val > HOUSE_TRUE_PEAK_CEIL_DBTP:
        raise ValueError(f"true_peak_exceeds_ceiling:{tp_val}")

    validated_stages: list[tuple[str, str, float, float]] = []
    for idx, st in enumerate(stage_seq):
        if not isinstance(st, SwarmStageSpec):
            raise ValueError(f"stages[{idx}] must be a SwarmStageSpec")
        mod_id = _require_str(st.module_id, f"stages[{idx}].module_id", non_empty=True, max_len=128)
        label = _require_str(st.label, f"stages[{idx}].label", non_empty=True, max_len=256)
        weight = _require_finite_number(st.weight, f"stages[{idx}].weight", strict_gt=0.0)
        bundle_kb = _require_finite_number(st.bundle_kb, f"stages[{idx}].bundle_kb", min_value=0.0)
        validated_stages.append((mod_id, label, weight, bundle_kb))

    total_frames = max(1, int(round(dur * fps_val)))
    if len(validated_stages) > total_frames:
        raise ValueError("too_many_stages_for_total_frames")
    tot_w = sum(max(0.01, weight) for _, _, weight, _ in validated_stages)
    tot_kb = sum(bundle_kb for _, _, _, bundle_kb in validated_stages)
    cur, cum_kb, out = 0, 0.0, []
    for idx, (mod_id, label, weight, bundle_kb) in enumerate(validated_stages):
        remaining_stages = len(validated_stages) - idx - 1
        max_span = total_frames - cur - remaining_stages
        span = (
            total_frames - cur
            if idx == len(validated_stages) - 1
            else max(1, min(max_span, int(round(total_frames * max(0.01, weight) / tot_w))))
        )
        end_f = min(total_frames, cur + span)
        cum_kb += bundle_kb
        out.append(
            {
                "order": idx + 1,
                "module_id": mod_id,
                "label": label,
                "start_frame": 0 if reduced else cur,
                "end_frame": total_frames - 1 if reduced else max(cur, end_f - 1),
                "bundle_kb": round(bundle_kb, 2),
                "cumulative_progress_pct": round(
                    100.0 if tot_kb == 0.0 else _clamp((cum_kb / tot_kb) * 100.0, 0.0, 100.0),
                    2,
                ),
            }
        )
        cur = end_f
    return {
        "replaces": "seanaiux/uberdesigner-skills agent-swarm-build",
        "vram_mib": VRAM_BUDGET_MIB,
        "fps": fps_val,
        "duration_s": dur,
        "total_frames": total_frames,
        "prefers_reduced_motion": reduced,
        "audio_gate": {
            "integrated_lufs": lufs_val,
            "true_peak_dbtp": tp_val,
            "passed": True,
        },
        "total_bundle_kb": round(tot_kb, 2),
        "stages": out,
    }
