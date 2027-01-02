# SPDX-License-Identifier: MIT
"""Deterministic spring physics, SVG chart keyframes, and caption gate for ChaosCut.

Clean-room pure Python stdlib module (FBM-CUT-E1). Zero third-party dependencies.
"""
from __future__ import annotations

import math
from pathlib import Path
import re
import sys
from typing import Any

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402

_WALL_CLOCK_PATTERNS = (
    ("WALL_CLOCK_RAF", re.compile(r"\brequestAnimationFrame\s*\(")),
    ("WALL_CLOCK_PERF_NOW", re.compile(r"\bperformance\.now\s*\(")),
    ("WALL_CLOCK_DATE_NOW", re.compile(r"\bDate\.now\s*\(")),
    ("NONDETERMINISTIC_MATH_RANDOM", re.compile(r"\bMath\.random\s*\(")),
)
_PER_CHAR_SPAN_RE = re.compile(
    r"<span\b[^>]*>\s*(?:[^<\s][\u064B-\u065F\u0670]*)\s*</span>",
    re.IGNORECASE,
)
_MAX_CHART_FRAMES = 1_000_000


def spring_displacement(
    frame: int,
    fps: float = 30.0,
    mass: float = 1.0,
    stiffness: float = 120.0,
    damping: float = 18.0,
    velocity: float = 0.0,
) -> float:
    """Frame-pure 3-branch damped harmonic oscillator evaluated strictly at t = frame / fps."""
    frame_i = _h.require_strict_int(frame, "frame", min_value=0)
    fps_f = _h.require_finite_number(fps, "fps", strict_gt=0.0)
    mass_f = _h.require_finite_number(mass, "mass", strict_gt=0.0)
    stiffness_f = _h.require_finite_number(stiffness, "stiffness", strict_gt=0.0)
    damping_f = _h.require_finite_number(damping, "damping", min_value=0.0)
    velocity_f = _h.require_finite_number(velocity, "velocity")

    t = frame_i / fps_f
    k_over_m = stiffness_f / mass_f
    k_times_m = stiffness_f * mass_f
    if not (math.isfinite(k_over_m) and k_over_m > 0.0 and math.isfinite(k_times_m) and k_times_m > 0.0):
        raise ValueError("spring stiffness/mass parameters underflowed or overflowed")
    omega_n = math.sqrt(k_over_m)
    denom = 2.0 * math.sqrt(k_times_m)
    if not (math.isfinite(omega_n) and omega_n > 0.0 and math.isfinite(denom) and denom > 0.0):
        raise ValueError("spring natural frequency or damping denominator underflowed/overflowed")
    zeta = damping_f / denom
    if not math.isfinite(zeta):
        raise ValueError("spring damping ratio overflowed")
    x0 = 1.0
    v0 = velocity_f
    if math.isclose(zeta, 1.0, rel_tol=1e-9, abs_tol=1e-9):
        val = (x0 + (v0 + omega_n * x0) * t) * math.exp(-omega_n * t)
    elif zeta < 1.0:
        omega_d = omega_n * math.sqrt(1.0 - zeta * zeta)
        if not (math.isfinite(omega_d) and omega_d > 0.0):
            raise ValueError("underdamped spring frequency underflowed")
        b_coeff = (v0 + zeta * omega_n * x0) / omega_d
        val = math.exp(-zeta * omega_n * t) * (
            x0 * math.cos(omega_d * t) + b_coeff * math.sin(omega_d * t)
        )
    else:
        s_root = math.sqrt(zeta * zeta - 1.0)
        r1 = -omega_n * (zeta - s_root)
        r2 = -omega_n * (zeta + s_root)
        if not (math.isfinite(r1 - r2) and (r1 - r2) != 0.0):
            raise ValueError("overdamped spring roots collapsed")
        c1 = (v0 - r2 * x0) / (r1 - r2)
        c2 = x0 - c1
        val = c1 * math.exp(r1 * t) + c2 * math.exp(r2 * t)
    if not math.isfinite(val):
        raise ValueError("spring displacement overflowed to non-finite value")
    return val


def generate_chart_keyframes(
    total_frames: int,
    end_card_hold_frames: int = 6,
    spline_length: float = 100.0,
    max_bar_height: float = 120.0,
    target_pct: float = 0.85,
) -> dict[str, Any]:
    """Generate monotonic SVG spline/bar/radial-ring keyframes settling >= 6 frames before hold."""
    hold_i = _h.require_strict_int(
        end_card_hold_frames, "end_card_hold_frames", min_value=6, max_value=_MAX_CHART_FRAMES - 2
    )
    total_i = _h.require_strict_int(
        total_frames, "total_frames", min_value=hold_i + 2, max_value=_MAX_CHART_FRAMES
    )
    spline_f = _h.require_finite_number(spline_length, "spline_length", min_value=0.0)
    bar_f = _h.require_finite_number(max_bar_height, "max_bar_height", min_value=0.0)
    target_f = _h.require_finite_number(target_pct, "target_pct", min_value=0.0, max_value=1.0)

    settle_frame = total_i - hold_i
    frames: list[dict[str, float]] = []
    for f in range(total_i):
        raw_t = min(1.0, f / float(settle_frame))
        eased = raw_t * raw_t * (3.0 - 2.0 * raw_t)
        frames.append(
            {
                "frame": f,
                "progress": round(eased, 6),
                "stroke_dashoffset": round(spline_f * (1.0 - eased), 4),
                "bar_height": round(bar_f * eased, 4),
                "radial_arc_progress": round(target_f * eased, 6),
            }
        )
    return {
        "settle_frame": settle_frame,
        "end_card_hold_frames": hold_i,
        "frames": frames,
    }


def scan_remotion_determinism(source_code: str) -> list[str]:
    """Reject non-deterministic wall-clock or random calls in Remotion compositions."""
    raw = _h.require_str(source_code, "source_code", max_len=1_000_000, reject_nul=False)
    decoded = _h.decode_escapes_fixed_point(raw)
    return [
        code
        for code, pattern in _WALL_CLOCK_PATTERNS
        if pattern.search(raw) or pattern.search(decoded)
    ]


def check_arabic_kinetic_caption(text: str, markup: str) -> dict[str, Any]:
    """Require word-unit Arabic kinetic captions and forbid per-character span splitting."""
    raw_text = _h.require_str(text, "text", max_len=100_000)
    raw_markup = _h.require_str(markup, "markup", max_len=200_000)
    dec_text = _h.decode_escapes_fixed_point(raw_text)
    dec_markup = _h.decode_escapes_fixed_point(raw_markup)
    has_arabic = bool(_h.ARABIC_CHAR_RE.search(dec_text)) or bool(_h.ARABIC_CHAR_RE.search(dec_markup))
    violations: list[str] = []
    if has_arabic and (_PER_CHAR_SPAN_RE.search(raw_markup) or _PER_CHAR_SPAN_RE.search(dec_markup)):
        violations.append("ARABIC_PER_CHAR_SPLIT_FORBIDDEN")
    return {"ok": len(violations) == 0, "has_arabic": has_arabic, "violations": violations}


def resolve_reduced_motion_frame(
    frame: int,
    total_frames: int,
    reduced_motion: bool,
    end_card_hold_frames: int = 6,
) -> int:
    """Resolve frame index to static settled frame when prefers-reduced-motion is active."""
    frame_i = _h.require_strict_int(frame, "frame")
    total_i = _h.require_strict_int(total_frames, "total_frames", min_value=1, max_value=_MAX_CHART_FRAMES)
    rm_b = _h.require_bool(reduced_motion, "reduced_motion")
    hold_i = _h.require_strict_int(end_card_hold_frames, "end_card_hold_frames", min_value=0)
    if rm_b:
        return max(0, total_i - max(6, hold_i))
    return max(0, min(frame_i, total_i - 1))
