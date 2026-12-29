# SPDX-License-Identifier: Apache-2.0
"""Studio Meshic procedural SVG/RGBA-PNG plate compiler & 0.6s cold-open engine.

Formula v9.3 compatible, ROG & Cloud-VM CPU parity, +0 B L1 budget.
Enforces WCAG 2.3.1 <= 3.0 Hz PSE flash clamp (0 luminance reversals) across
the 18-frame (0.6s @ 30 fps) monotonic cell_size morph schedule.
"""

from __future__ import annotations

import math
import re
import struct
import zlib
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

PlateEffect = Literal[
    "lego_mosaic",
    "halftone_dots",
    "ascii_grid",
    "scanlines",
    "ordered_dither",
    "starburst",
]

SUPPORTED_EFFECTS: tuple[PlateEffect, ...] = (
    "lego_mosaic",
    "halftone_dots",
    "ascii_grid",
    "scanlines",
    "ordered_dither",
    "starburst",
)

BAYER_4X4: tuple[tuple[int, ...], ...] = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)

_HEX_RE = re.compile(r"#?([0-9A-Fa-f]{6})\Z")
_MAX_FRAMES = 3600
_MAX_FPS = 240
_MAX_DIM = 4096
_MAX_CELL_SIZE = 512
_MAX_SVG_CELLS = 262_144
_MAX_PNG_PIXELS = 2_073_600
_WCAG_MAX_HZ = 3.0


@dataclass(frozen=True)
class MorphFrame:
    frame_index: int
    time_s: float
    cell_size: int
    luminance: float


def _require_int(value: object, name: str, lo: int, hi: int) -> int:
    if type(value) is not int or not (lo <= value <= hi):
        raise ValueError(f"{name} must be int in [{lo}, {hi}], got {value!r}")
    return value


def _require_finite_num(value: object, name: str, lo: float, hi: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number in [{lo}, {hi}], got {value!r}")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} overflow: {value!r}") from exc
    if not math.isfinite(out) or not (lo <= out <= hi):
        raise ValueError(f"{name} must be finite in [{lo}, {hi}], got {value!r}")
    return out


def _normalize_hex(hex_color: object) -> str:
    if not isinstance(hex_color, str):
        raise ValueError(f"Expected 6-digit hex color string, got {hex_color!r}")
    match = _HEX_RE.fullmatch(hex_color)
    if match is None:
        raise ValueError(f"Expected 6-digit hex color, got {hex_color!r}")
    return f"#{match.group(1).upper()}"


def _validate_schedule(schedule: Sequence[MorphFrame]) -> list[MorphFrame]:
    if isinstance(schedule, (str, bytes)) or not isinstance(schedule, Sequence):
        raise ValueError("schedule must be a sequence of MorphFrame")
    frames: list[MorphFrame] = []
    prev_t: float | None = None
    for idx, frame in enumerate(schedule):
        if not isinstance(frame, MorphFrame):
            raise ValueError(f"schedule[{idx}] must be MorphFrame, got {type(frame).__name__}")
        t = _require_finite_num(frame.time_s, f"schedule[{idx}].time_s", 0.0, 86_400.0)
        _require_finite_num(frame.luminance, f"schedule[{idx}].luminance", 0.0, 1.0)
        if prev_t is not None and t <= prev_t:
            raise ValueError(f"schedule time_s must be strictly increasing at index {idx}: {t} <= {prev_t}")
        prev_t = t
        frames.append(frame)
    return frames


def _reversal_times(frames: list[MorphFrame]) -> list[float]:
    times: list[float] = []
    prev_sign = 0
    for i in range(1, len(frames)):
        delta = frames[i].luminance - frames[i - 1].luminance
        if abs(delta) < 1e-6:
            continue
        sign = 1 if delta > 0 else -1
        if prev_sign != 0 and sign != prev_sign:
            times.append(frames[i].time_s)
        prev_sign = sign
    return times


def build_cold_open_morph_schedule(
    total_frames: int = 18,
    fps: int = 30,
    start_cell_size: int = 48,
    end_cell_size: int = 4,
) -> list[MorphFrame]:
    """Deterministic 0.6s (18f @ 30fps) monotonic coarse-to-vector morph schedule."""
    total_frames = _require_int(total_frames, "total_frames", 2, _MAX_FRAMES)
    fps = _require_int(fps, "fps", 1, _MAX_FPS)
    end_cell_size = _require_int(end_cell_size, "end_cell_size", 1, _MAX_CELL_SIZE)
    start_cell_size = _require_int(start_cell_size, "start_cell_size", 1, _MAX_CELL_SIZE)
    if start_cell_size < end_cell_size:
        raise ValueError("Expected start_cell_size >= end_cell_size >= 1")
    schedule: list[MorphFrame] = []
    for i in range(total_frames):
        t = i / (total_frames - 1)
        # Smooth cubic ease-out, strictly non-increasing cell_size
        eased = 1.0 - pow(1.0 - t, 3)
        cell = int(round(start_cell_size - (start_cell_size - end_cell_size) * eased))
        if schedule and cell > schedule[-1].cell_size:
            cell = schedule[-1].cell_size
        # Monotonic luminance ramp: 0 reversals (WCAG 2.3.1 safe)
        lum = round(0.18 + 0.62 * eased, 4)
        schedule.append(MorphFrame(frame_index=i, time_s=round(i / fps, 4), cell_size=cell, luminance=lum))
    return schedule


def count_luminance_reversals(schedule: Sequence[MorphFrame]) -> int:
    """Count sign changes in frame-to-frame luminance delta (target: 0)."""
    return len(_reversal_times(_validate_schedule(schedule)))


def verify_wcag_231_pse_safe(schedule: Sequence[MorphFrame], max_hz: float = 3.0) -> tuple[bool, float]:
    """Verify flash frequency <= max_hz (WCAG 2.3.1 PSE threshold, incl. 1s burst window)."""
    limit = _require_finite_num(max_hz, "max_hz", 0.0, _WCAG_MAX_HZ)
    frames = _validate_schedule(schedule)
    if len(frames) < 2:
        return (True, 0.0)
    rev_times = _reversal_times(frames)
    if not rev_times:
        return (True, 0.0)
    duration_s = frames[-1].time_s - frames[0].time_s
    total_flashes = (len(rev_times) + 1) // 2
    overall_hz = total_flashes / duration_s
    # Also enforce sliding 1.0s burst window so long schedules cannot dilute rapid flashes.
    left = 0
    max_window_reversals = 0
    for right, t_now in enumerate(rev_times):
        while t_now - rev_times[left] > 1.0:
            left += 1
        span = right - left + 1
        if span > max_window_reversals:
            max_window_reversals = span
    window_hz = float((max_window_reversals + 1) // 2)
    hz = max(overall_hz, window_hz)
    return (hz <= limit, round(hz, 3))


def compile_plate_svg(
    effect: PlateEffect,
    width: int = 1080,
    height: int = 1920,
    cell_size: int = 36,
    fg_hex: str = "#FF4081",
    bg_hex: str | None = "#0E0E12",
) -> str:
    """Compile Broadcast-HD / 9:16 compound-path SVG plate."""
    if effect not in SUPPORTED_EFFECTS:
        raise ValueError(f"Unsupported plate effect: {effect!r}")
    width = _require_int(width, "width", 1, _MAX_DIM)
    height = _require_int(height, "height", 1, _MAX_DIM)
    cell_size = _require_int(cell_size, "cell_size", 1, _MAX_CELL_SIZE)
    fg = _normalize_hex(fg_hex)
    bg = None if bg_hex is None else _normalize_hex(bg_hex)
    cols = max(1, width // cell_size)
    rows = max(1, height // cell_size)
    if cols * rows > _MAX_SVG_CELLS:
        raise ValueError(f"SVG grid too dense: {cols * rows} cells > {_MAX_SVG_CELLS}")
    w_step = min(cell_size, width)
    h_step = min(cell_size, height)
    min_step = min(w_step, h_step)
    d_parts: list[str] = []
    for y in range(rows):
        for x in range(cols):
            nx = (x + 0.5) / cols - 0.5
            ny = (y + 0.5) / rows - 0.5
            dist = math.hypot(nx, ny)
            val = max(0.0, 1.0 - dist * 1.45)
            if effect == "starburst":
                ray = 0.5 + 0.5 * math.cos(math.atan2(ny, nx) * 12.0)
                val = max(0.0, min(1.0, val * 0.65 + ray * 0.35))
            if effect == "ordered_dither":
                if val <= (BAYER_4X4[y % 4][x % 4] + 0.5) / 16.0:
                    continue
            elif val < 0.32:
                continue
            px = x * w_step
            py = y * h_step
            if effect == "halftone_dots":
                r = round(max(0.25, min(min_step * 0.48, min_step * 0.42 * val)), 2)
                cx = round(px + w_step * 0.5, 2)
                cy = round(py + h_step * 0.5, 2)
                d_parts.append(
                    f"M{round(cx - r, 2)},{cy}a{r},{r} 0 1,0 {round(2 * r, 2)},0a{r},{r} 0 1,0 {round(-2 * r, 2)},0"
                )
            elif effect == "scanlines":
                h = max(1, h_step // 2)
                d_parts.append(f"M{px},{py}h{w_step}v{h}h-{w_step}z")
            elif effect == "lego_mosaic":
                gap = 2 if min_step > 3 else (1 if min_step > 1 else 0)
                s = max(1, min_step - gap)
                d_parts.append(f"M{px},{py}h{s}v{s}h-{s}z")
            elif effect == "ascii_grid":
                if val >= 0.8:
                    ratio = 0.92
                elif val >= 0.62:
                    ratio = 0.72
                elif val >= 0.46:
                    ratio = 0.52
                else:
                    ratio = 0.32
                s = max(1, int(round(min_step * ratio)))
                ox = px + (w_step - s) // 2
                oy = py + (h_step - s) // 2
                d_parts.append(f"M{ox},{oy}h{s}v{s}h-{s}z")
            elif effect == "starburst":
                s = max(1, int(round(min_step * (0.4 + 0.6 * val))))
                ox = px + (w_step - s) // 2
                oy = py + (h_step - s) // 2
                d_parts.append(f"M{ox},{oy}h{s}v{s}h-{s}z")
            else:
                d_parts.append(f"M{px},{py}h{w_step}v{h_step}h-{w_step}z")
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}">'
    ]
    if bg is not None:
        parts.append(f'<rect width="{width}" height="{height}" fill="{bg}"/>')
    if d_parts:
        parts.append(f'<path fill="{fg}" d="{"".join(d_parts)}"/>')
    parts.append("</svg>")
    return "\n".join(parts)


def _png_chunk(tag: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(tag + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)


def render_plate_rgba_png(
    width: int = 32,
    height: int = 32,
    fg_hex: str = "#FF4081",
) -> bytes:
    """Render minimal 32-bit RGBA PNG (color_type=6) for overlay/plate checks."""
    width = _require_int(width, "width", 1, _MAX_DIM)
    height = _require_int(height, "height", 1, _MAX_DIM)
    if width * height > _MAX_PNG_PIXELS:
        raise ValueError(f"PNG pixel count too large: {width * height} > {_MAX_PNG_PIXELS}")
    h = _normalize_hex(fg_hex)[1:]
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        for x in range(width):
            if (x + y) % 2 == 0:
                raw.extend((r, g, b, 220))
            else:
                raw.extend((0, 0, 0, 0))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) + _png_chunk(b"IDAT", idat) + _png_chunk(b"IEND", b"")
