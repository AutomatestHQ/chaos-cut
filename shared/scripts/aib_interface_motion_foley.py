# SPDX-License-Identifier: MIT
"""Clean-room 30 fps math evaluators for 10 AIB interface motion primitives & UI foley."""
from __future__ import annotations

import math
from pathlib import Path
import re
import sys
from typing import Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402

_HOUSE_LOUDNESS = _h.load_house_loudness_defaults()
HOUSE_TRUE_PEAK_MAX_DBTP = _HOUSE_LOUDNESS["true_peak_max_dbtp"]
ALIMITER_LIMIT_LINEAR_2DBTP = _HOUSE_LOUDNESS["alimiter_limit_linear_2dbtp"]
HOUSE_AUDIO_SAMPLE_RATE_HZ = _HOUSE_LOUDNESS["audio_sample_rate_hz"]

BLOCKED_LICENSES = frozenset(
    {
        "Libraries.dev Model License 1.8",
        "Libraries.dev-Model-1.8",
        "Bencho Pro",
        "Bencho-Pro",
        "Commons Clause",
        "Commons-Clause",
        "CC-BY-NC-4.0",
        "CC-BY-NC-ND-4.0",
        "UNVERIFIED_LICENSE",
    }
)
_BLOCKED_LICENSES_NORM = frozenset(" ".join(x.lower().split()) for x in BLOCKED_LICENSES)
_SPDX_SPLIT_RE = re.compile(r"[(),;]+|\b(?:and|or|with)\b", re.IGNORECASE)
_BLOCKED_PATTERNS = tuple(
    re.compile(rf"(?<![a-z0-9]){re.escape(item)}(?![a-z0-9])", re.IGNORECASE)
    for item in _BLOCKED_LICENSES_NORM
)

AGENTIC_STATES = (
    "idle",
    "thinking",
    "searching",
    "reading",
    "writing",
    "tool_call",
    "streaming",
    "awaiting_approval",
    "error",
)


def assert_clean_license(spdx: str) -> None:
    """Fail closed if a single or compound SPDX license matches the clean-room firewall."""
    raw = _h.require_str(spdx, "spdx", non_empty=True, max_len=512)
    decoded = " ".join(_h.decode_escapes_fixed_point(raw).lower().split())
    if raw in BLOCKED_LICENSES or decoded in _BLOCKED_LICENSES_NORM:
        raise ValueError(f"License blocked by clean-room firewall: {spdx}")
    clauses = [" ".join(part.strip().split()) for part in _SPDX_SPLIT_RE.split(decoded) if part.strip()]
    if any(clause in _BLOCKED_LICENSES_NORM for clause in clauses) or any(
        pat.search(decoded) for pat in _BLOCKED_PATTERNS
    ):
        raise ValueError(f"License blocked by clean-room firewall: {spdx}")


def gooey_melt_smin(d1: float, d2: float, k: float = 16.0) -> float:
    """Polynomial smooth-minimum SDF: h = max(k - |d1 - d2|, 0) / k."""
    d1_f = _h.require_finite_number(d1, "d1")
    d2_f = _h.require_finite_number(d2, "d2")
    k_f = _h.require_finite_number(k, "k")
    if k_f <= 0.0:
        return min(d1_f, d2_f)
    h = max(k_f - abs(d1_f - d2_f), 0.0) / k_f
    return min(d1_f, d2_f) - h * h * k_f * 0.25


def _goertzel_mag(samples: Sequence[float], sample_rate: int, freq_hz: float) -> float:
    n = len(samples)
    if n == 0 or sample_rate <= 0:
        return 0.0
    k = int(0.5 + (n * freq_hz) / sample_rate)
    w = (2.0 * math.pi * k) / n
    coeff = 2.0 * math.cos(w)
    s1 = 0.0
    s2 = 0.0
    for x in samples:
        s0 = x + coeff * s1 - s2
        s2 = s1
        s1 = s0
    power = max(0.0, s1 * s1 + s2 * s2 - coeff * s1 * s2)
    return math.sqrt(power) / n


def voice_glow_envelope(
    pcm_samples: Sequence[float], sample_rate: int = HOUSE_AUDIO_SAMPLE_RATE_HZ
) -> dict[str, object]:
    """Pure-stdlib RMS + 3-band Goertzel formant energy (zero ML weights)."""
    sr = _h.require_strict_int(sample_rate, "sample_rate", min_value=1, max_value=384_000)
    samples = [_h.require_finite_number(x, f"pcm_samples[{i}]") for i, x in enumerate(pcm_samples)]
    n = len(samples)
    if n == 0:
        return {"rms": 0.0, "bands": (0.0, 0.0, 0.0)}
    rms = math.sqrt(sum(x * x for x in samples) / n)
    b0 = _goertzel_mag(samples, sr, 300.0)
    b1 = _goertzel_mag(samples, sr, 1100.0)
    b2 = _goertzel_mag(samples, sr, 2600.0)
    return {"rms": rms, "bands": (b0, b1, b2)}


def image_accordion_widths(
    total_px: float, count: int, active_idx: int, expand_ratio: float = 2.5
) -> list[float]:
    """Strictly conserves sum(w_i) == total_px (CLS = 0.000)."""
    total_f = _h.require_finite_number(total_px, "total_px", strict_gt=0.0)
    count_i = _h.require_strict_int(count, "count", min_value=1, max_value=1024)
    idx_i = _h.require_strict_int(active_idx, "active_idx")
    if not (0 <= idx_i < count_i):
        raise IndexError("active_idx out of range")
    ratio_f = _h.require_finite_number(expand_ratio, "expand_ratio", strict_gt=0.0)
    weights = [ratio_f if i == idx_i else 1.0 for i in range(count_i)]
    denom = sum(weights)
    widths = [total_f * (w / denom) for w in weights]
    widths[idx_i] += total_f - sum(widths)
    return widths


def border_beam_frame(
    frame_idx: int, fps: float = 30.0, period_s: float = 2.4, reduced_motion: bool = False
) -> dict[str, object]:
    """Return perimeter angle in [0, 360), bloom opacity, and static aria-busy fallback."""
    f_idx = _h.require_strict_int(frame_idx, "frame_idx", min_value=0)
    fps_f = _h.require_finite_number(fps, "fps")
    period_f = _h.require_finite_number(period_s, "period_s")
    rm_b = _h.require_bool(reduced_motion, "reduced_motion")
    if rm_b or period_f <= 0.0 or fps_f <= 0.0:
        return {"angle_deg": 0.0, "bloom_opacity": 0.0, "aria_busy": True, "static_fallback": True}
    phase = ((f_idx / fps_f) % period_f) / period_f
    return {
        "angle_deg": phase * 360.0,
        "bloom_opacity": 0.35 + 0.45 * math.sin(phase * 2.0 * math.pi) ** 2,
        "aria_busy": True,
        "static_fallback": False,
    }


def create_menu_flip_radii(target_r_px: float, scale_x: float, scale_y: float) -> tuple[float, float]:
    """Inverse-scale FLIP corner compensation (r / sx, r / sy)."""
    r_f = _h.require_finite_number(target_r_px, "target_r_px", min_value=0.0)
    sx_f = _h.require_finite_number(scale_x, "scale_x", strict_gt=0.0)
    sy_f = _h.require_finite_number(scale_y, "scale_y", strict_gt=0.0)
    return (r_f / sx_f, r_f / sy_f)


def liquid_metal_fresnel(
    cursor_dx: float, cursor_dy: float, radius_px: float, f0: float = 0.88
) -> dict[str, float]:
    """Analytic Schlick Fresnel + proximity normal warp without WebGL."""
    dx_f = _h.require_finite_number(cursor_dx, "cursor_dx")
    dy_f = _h.require_finite_number(cursor_dy, "cursor_dy")
    rad_f = _h.require_finite_number(radius_px, "radius_px", strict_gt=0.0)
    f0_f = _h.require_finite_number(f0, "f0", min_value=0.0, max_value=1.0)
    r = max(1e-6, rad_f)
    dist = math.hypot(dx_f, dy_f)
    ndotv = max(0.0, min(1.0, 1.0 - min(dist / r, 1.0)))
    fresnel = f0_f + (1.0 - f0_f) * ((1.0 - ndotv) ** 5)
    warp = math.exp(-(dist * dist) / (2.0 * (r * 0.5) ** 2))
    return {"fresnel": fresnel, "warp_nx": (dx_f / r) * warp, "warp_ny": (dy_f / r) * warp}


def voice_ring_radii(
    base_r_px: float, band_energies: tuple[float, float, float], angles_rad: Sequence[float]
) -> list[float]:
    """Harmonic radial ring modulation driven by 3 formant bands."""
    base_f = _h.require_finite_number(base_r_px, "base_r_px", strict_gt=0.0)
    if len(band_energies) != 3:
        raise ValueError("band_energies must have exactly 3 elements")
    b0 = _h.require_finite_number(band_energies[0], "band_energies[0]")
    b1 = _h.require_finite_number(band_energies[1], "band_energies[1]")
    b2 = _h.require_finite_number(band_energies[2], "band_energies[2]")
    angles = [_h.require_finite_number(a, f"angles_rad[{i}]") for i, a in enumerate(angles_rad)]
    return [
        base_f + 6.0 * b0 * math.cos(a) + 4.0 * b1 * math.sin(2.0 * a) + 2.5 * b2 * math.cos(3.0 * a)
        for a in angles
    ]


def follow_through_bezier(
    p0: tuple[float, float],
    p2: tuple[float, float],
    vel_x: float,
    vel_y: float,
    stiffness: float = 180.0,
    damping: float = 26.8,
    dt: float = 1.0 / 30.0,
) -> tuple[float, float]:
    """Critically-damped lag midpoint quadratic Bezier control point."""
    p0x = _h.require_finite_number(p0[0], "p0[0]")
    p0y = _h.require_finite_number(p0[1], "p0[1]")
    p2x = _h.require_finite_number(p2[0], "p2[0]")
    p2y = _h.require_finite_number(p2[1], "p2[1]")
    vx = _h.require_finite_number(vel_x, "vel_x")
    vy = _h.require_finite_number(vel_y, "vel_y")
    stiff = _h.require_finite_number(stiffness, "stiffness", strict_gt=0.0)
    damp = _h.require_finite_number(damping, "damping", min_value=0.0)
    dt_f = _h.require_finite_number(dt, "dt", strict_gt=0.0)
    mid_x = 0.5 * (p0x + p2x)
    mid_y = 0.5 * (p0y + p2y)
    gain = max(0.0, 1.0 - damp * dt_f) / max(1.0, stiff * dt_f)
    return (mid_x - vx * dt_f * gain, mid_y - vy * dt_f * gain)


_ORB_PARAMS = {
    "idle": (0.2, 0.25, 1.0),
    "thinking": (1.4, 0.70, 2.0),
    "searching": (2.2, 0.85, 3.0),
    "reading": (0.9, 0.55, 1.0),
    "writing": (1.8, 0.75, 2.0),
    "tool_call": (3.1, 0.90, 4.0),
    "streaming": (4.0, 0.95, 3.0),
    "awaiting_approval": (0.6, 0.45, 1.0),
    "error": (5.0, 1.00, 5.0),
}


def thinking_orbs_kinematics(state: str, t_s: float) -> list[tuple[float, float]]:
    """9 distinct semantic agentic phase orbits returning 3 orb (x, y) offsets."""
    state_s = _h.require_str(state, "state", non_empty=True, max_len=64)
    if state_s not in _ORB_PARAMS:
        raise KeyError(f"Unknown agentic state: {state_s}")
    t_f = _h.require_finite_number(t_s, "t_s")
    freq, radius, harm = _ORB_PARAMS[state_s]
    orbs = []
    for i in range(3):
        phi = t_f * freq + (2.0 * math.pi * i / 3.0)
        orbs.append((radius * math.cos(phi), radius * math.sin(phi * harm)))
    return orbs


def distortion_wave_uv(u: float, v: float, cx: float, cy: float, t_s: float) -> tuple[float, float]:
    """Damped radial shockwave confirm warp."""
    u_f = _h.require_finite_number(u, "u")
    v_f = _h.require_finite_number(v, "v")
    cx_f = _h.require_finite_number(cx, "cx")
    cy_f = _h.require_finite_number(cy, "cy")
    t_f = _h.require_finite_number(t_s, "t_s")
    dx = u_f - cx_f
    dy = v_f - cy_f
    dist = math.hypot(dx, dy)
    if dist < 1e-9 or t_f < 0.0:
        return (u_f, v_f)
    amp = 0.03 * math.exp(-4.0 * t_f) * math.sin(24.0 * dist - 18.0 * t_f)
    return (u_f + (dx / dist) * amp, v_f + (dy / dist) * amp)


def synthesize_ui_foley_pcm16(
    kind: str, sample_rate: int = HOUSE_AUDIO_SAMPLE_RATE_HZ
) -> list[int]:
    """Zero-asset procedural PCM16 sound generator clamped below house true_peak_max_dbtp."""
    kind_s = _h.require_str(kind, "kind", non_empty=True, max_len=32)
    sr = _h.require_strict_int(sample_rate, "sample_rate", min_value=8000, max_value=192_000)
    house_peak = int(32767 * (10.0 ** (HOUSE_TRUE_PEAK_MAX_DBTP / 20.0)))
    max_peak = min(27525, house_peak)
    specs = {
        "tick": (0.04, 1800.0, 900.0),
        "pop": (0.07, 420.0, 880.0),
        "whoosh": (0.18, 220.0, 1200.0),
        "confirm": (0.20, 523.25, 1046.5),
    }
    if kind_s not in specs:
        raise KeyError(f"Unknown foley kind: {kind_s}")
    dur_s, f_start, f_end = specs[kind_s]
    n = max(1, int(sr * dur_s))
    out: list[int] = []
    for i in range(n):
        t = i / n
        env = math.sin(math.pi * t) ** 1.5
        freq = f_start + (f_end - f_start) * t
        s = math.sin(2.0 * math.pi * freq * (i / sr)) * env
        val = int(round(s * max_peak * 0.85))
        out.append(max(-max_peak, min(max_peak, val)))
    return out
