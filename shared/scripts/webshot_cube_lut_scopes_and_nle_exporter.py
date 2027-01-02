#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room trilinear .cube 3D LUT evaluator, Rec.709 color scopes, and hardened NLE/loudness exporter."""
from __future__ import annotations

import math
from pathlib import Path
import sys
from typing import Dict, List, Sequence, Tuple
import xml.etree.ElementTree as ET

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

TARGET_LUFS: float = float(house_standards.get("loudness.integrated_lufs"))
LUFS_TOLERANCE: float = 0.25
MAX_TRUE_PEAK_DBTP: float = float(house_standards.get("loudness.true_peak_max_dbtp"))
ALIMITER_LIMIT: float = float(house_standards.get("loudness.alimiter_limit_linear_2dbtp"))
LIMITER_OVERSAMPLE_HZ: int = int(house_standards.get("loudness.limiter_oversample_hz"))
AUDIO_SAMPLE_RATE_HZ: int = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))


def _require_finite_rgb(rgb: Tuple[float, float, float], label: str) -> Tuple[float, float, float]:
    if len(rgb) != 3:
        raise ValueError(f"{label} must be a 3-tuple")
    out = []
    for c in rgb:
        if isinstance(c, bool) or not math.isfinite(float(c)):
            raise ValueError(f"{label} components must be finite real numbers")
        out.append(float(c))
    return (out[0], out[1], out[2])


def eval_cube_lut_trilinear(
    lut: Sequence[Tuple[float, float, float]],
    size: int,
    rgb: Tuple[float, float, float],
) -> Tuple[float, float, float]:
    """Evaluate a standard .cube 3D LUT (R-fastest lattice ordering) with trilinear interpolation."""
    if isinstance(size, bool) or not isinstance(size, int) or size < 2 or len(lut) != size ** 3:
        raise ValueError("invalid LUT size or data length")
    cr, cg, cb = _require_finite_rgb(rgb, "rgb")
    r, g, b = (min(1.0, max(0.0, c)) * (size - 1) for c in (cr, cg, cb))
    r0, g0, b0 = int(math.floor(r)), int(math.floor(g)), int(math.floor(b))
    r1, g1, b1 = min(r0 + 1, size - 1), min(g0 + 1, size - 1), min(b0 + 1, size - 1)
    fr, fg, fb = r - r0, g - g0, b - b0

    def at(ri: int, gi: int, bi: int) -> Tuple[float, float, float]:
        # .cube standard order: R varies fastest
        return _require_finite_rgb(lut[bi * size * size + gi * size + ri], "lut entry")

    c000, c100 = at(r0, g0, b0), at(r1, g0, b0)
    c010, c110 = at(r0, g1, b0), at(r1, g1, b0)
    c001, c101 = at(r0, g0, b1), at(r1, g0, b1)
    c011, c111 = at(r0, g1, b1), at(r1, g1, b1)

    out: List[float] = []
    for k in range(3):
        c00 = c000[k] * (1.0 - fr) + c100[k] * fr
        c10 = c010[k] * (1.0 - fr) + c110[k] * fr
        c01 = c001[k] * (1.0 - fr) + c101[k] * fr
        c11 = c011[k] * (1.0 - fr) + c111[k] * fr
        c0 = c00 * (1.0 - fg) + c10 * fg
        c1 = c01 * (1.0 - fg) + c11 * fg
        out.append(c0 * (1.0 - fb) + c1 * fb)
    return (out[0], out[1], out[2])


def compute_rec709_scopes(pixels: Sequence[Tuple[float, float, float]]) -> Dict[str, object]:
    """Compute Rec.709 luma waveform stats, RGB parade averages, and Cb/Cr vectorscope skin-tone I-line angle."""
    if not pixels:
        raise ValueError("pixels must be non-empty")
    lumas: List[float] = []
    r_sum = g_sum = b_sum = 0.0
    cb_vals: List[float] = []
    cr_vals: List[float] = []
    for px in pixels:
        r, g, b = _require_finite_rgb(px, "pixel")
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        cb = -0.114572 * r - 0.385428 * g + 0.5 * b
        cr = 0.5 * r - 0.454153 * g - 0.045847 * b
        lumas.append(y)
        r_sum += r
        g_sum += g
        b_sum += b
        cb_vals.append(cb)
        cr_vals.append(cr)
    n = float(len(pixels))
    mean_cb = sum(cb_vals) / n
    mean_cr = sum(cr_vals) / n
    angle_deg = math.degrees(math.atan2(mean_cr, mean_cb)) % 360.0
    return {
        "luma_min": min(lumas),
        "luma_max": max(lumas),
        "luma_mean": sum(lumas) / n,
        "rgb_parade_mean": (r_sum / n, g_sum / n, b_sum / n),
        "vectorscope_mean_cb_cr": (mean_cb, mean_cr),
        "vectorscope_angle_deg": angle_deg,
    }


def build_ffmpeg_loudness_args() -> List[str]:
    """Build hardened FFmpeg audio mastering args avoiding aeval overflow and AAC true-peak overshoot."""
    return [
        "-protocol_whitelist",
        "file,pipe",
        "-af",
        (
            f"sidechaincompress=threshold=0.04:ratio=4:attack=15:release=250,"
            f"aresample={LIMITER_OVERSAMPLE_HZ},"
            f"alimiter=limit={ALIMITER_LIMIT}:level=0,"
            f"aresample={AUDIO_SAMPLE_RATE_HZ}"
        ),
    ]


def validate_loudness_master(integrated_lufs: float, true_peak_dbtp: float) -> bool:
    if isinstance(integrated_lufs, bool) or isinstance(true_peak_dbtp, bool):
        return False
    lufs = float(integrated_lufs)
    tp = float(true_peak_dbtp)
    if not (math.isfinite(lufs) and math.isfinite(tp)):
        return False
    return abs(lufs - TARGET_LUFS) <= LUFS_TOLERANCE and tp <= MAX_TRUE_PEAK_DBTP


def export_fcpxml_110_with_opacity(clip_name: str, duration_frames: int, fps: int, opacity_pct: float) -> str:
    """Export minimal FCPXML 1.10 preserving clip opacity (remediates defect #970)."""
    if not isinstance(clip_name, str) or not clip_name.strip():
        raise ValueError("clip_name must be non-empty")
    if isinstance(duration_frames, bool) or not isinstance(duration_frames, int) or duration_frames <= 0:
        raise ValueError("duration_frames must be a positive integer")
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise ValueError("fps must be a positive integer")
    if isinstance(opacity_pct, bool) or not math.isfinite(float(opacity_pct)) or not (0.0 <= float(opacity_pct) <= 100.0):
        raise ValueError("opacity_pct out of range")
    root = ET.Element("fcpxml", version="1.10")
    resources = ET.SubElement(root, "resources")
    ET.SubElement(resources, "format", id="r1", frameDuration=f"1/{fps}s")
    lib = ET.SubElement(root, "library")
    evt = ET.SubElement(lib, "event", name="WaveOPF")
    proj = ET.SubElement(evt, "project", name=clip_name)
    seq = ET.SubElement(proj, "sequence", format="r1", duration=f"{duration_frames}/{fps}s")
    spine = ET.SubElement(seq, "spine")
    clip = ET.SubElement(spine, "clip", name=clip_name, duration=f"{duration_frames}/{fps}s")
    ET.SubElement(clip, "adjust-blend", amount=f"{float(opacity_pct) / 100.0:.4f}")
    return ET.tostring(root, encoding="unicode")
