# SPDX-License-Identifier: Apache-2.0
"""Clean-Room Analytical Damped-Spring, Closed-Path Morph & PCM Peak Extractor (MDS-CUT-E1).

Replaces proprietary/copyleft or unmaintained npm utilities in ChaosCut (AutomatestHQ/chaos-cut)
with deterministic, pure-stdlib Python primitives maintaining ROG GPU & Cloud-VM CPU parity:
  1. Velocity-continuous analytical harmonic oscillator (under/critically/over-damped) retargeting
     (clean-room math replacing greensock/GSAP Webflow license & motiondivision/motion runtime dep).
  2. Arc-length closed-polygon resampling + minimum-L2-rotation alignment (clean-room replacement
     for unmaintained veltman/flubber).
  3. 16-bit PCM WAV sample-peak envelope quantizer + house loudness peak gate
     (reads shared/house-standards.json loudness.true_peak_max_dbtp; clean-room LGPL-safe screening
     replacement for GPL-3.0-only bbc/audiowaveform; oversampled true-peak mastering stays in master_linear.sh).
"""

from __future__ import annotations

import math
from pathlib import Path
import struct
import sys
import wave

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

HOUSE_TRUE_PEAK_MAX_DBTP = float(house_standards.get("loudness.true_peak_max_dbtp"))

Point2D = tuple[float, float]


def evaluate_damped_spring(
    t_sec: float,
    *,
    from_value: float = 0.0,
    to_value: float = 1.0,
    initial_velocity: float = 0.0,
    stiffness: float = 180.0,
    damping: float = 24.0,
    mass: float = 1.0,
) -> tuple[float, float]:
    """Return (position, velocity) at t_sec >= 0 using exact closed-form ODE solutions."""
    if not all(
        math.isfinite(val) for val in (t_sec, from_value, to_value, initial_velocity, stiffness, damping, mass)
    ):
        raise ValueError("All spring parameters must be finite numbers")
    if t_sec < 0.0 or stiffness <= 0.0 or damping < 0.0 or mass <= 0.0:
        raise ValueError("t_sec >= 0, stiffness > 0, damping >= 0, and mass > 0 are required")
    if t_sec == 0.0:
        return (from_value, initial_velocity)

    x0 = from_value - to_value
    v0 = initial_velocity
    omega0 = math.sqrt(stiffness / mass)
    zeta = damping / (2.0 * math.sqrt(stiffness * mass))

    if zeta < 1.0 - 1e-7:
        omega_d = omega0 * math.sqrt(1.0 - zeta * zeta)
        decay = math.exp(-zeta * omega0 * t_sec)
        c1 = x0
        c2 = (v0 + zeta * omega0 * x0) / omega_d
        cos_t = math.cos(omega_d * t_sec)
        sin_t = math.sin(omega_d * t_sec)
        x = decay * (c1 * cos_t + c2 * sin_t)
        v = decay * ((c2 * omega_d - zeta * omega0 * c1) * cos_t - (c1 * omega_d + zeta * omega0 * c2) * sin_t)
    elif zeta <= 1.0 + 1e-7:
        decay = math.exp(-omega0 * t_sec)
        c1 = x0
        c2 = v0 + omega0 * x0
        x = decay * (c1 + c2 * t_sec)
        v = decay * (c2 - omega0 * (c1 + c2 * t_sec))
    else:
        rad = omega0 * math.sqrt(zeta * zeta - 1.0)
        r1 = -zeta * omega0 + rad
        r2 = -zeta * omega0 - rad
        c1 = (v0 - r2 * x0) / (r1 - r2)
        c2 = x0 - c1
        e1 = math.exp(r1 * t_sec)
        e2 = math.exp(r2 * t_sec)
        x = c1 * e1 + c2 * e2
        v = c1 * r1 * e1 + c2 * r2 * e2

    if abs(x) < 1e-4 and abs(v) < 1e-4:
        return (to_value, 0.0)
    return (to_value + x, v)


def resample_closed_ring(points: list[Point2D], sample_count: int = 32) -> list[Point2D]:
    if sample_count < 3:
        raise ValueError("Closed ring requires >= 3 vertices and sample_count >= 3")
    ring = list(points)
    if len(ring) >= 2 and ring[0] == ring[-1]:
        ring = ring[:-1]
    if len(ring) < 3:
        raise ValueError("Closed ring requires >= 3 vertices and sample_count >= 3")
    n = len(ring)
    seg_lengths: list[float] = []
    total = 0.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        if not (math.isfinite(x1) and math.isfinite(y1) and math.isfinite(x2) and math.isfinite(y2)):
            raise ValueError("Polygon vertices must be finite numbers")
        seg = math.hypot(x2 - x1, y2 - y1)
        seg_lengths.append(seg)
        total += seg
    if total <= 0.0:
        raise ValueError("Degenerate zero-perimeter polygon")

    out: list[Point2D] = []
    step = total / sample_count
    seg_idx = 0
    acc = 0.0
    for k in range(sample_count):
        target = k * step
        while seg_idx < n - 1 and acc + seg_lengths[seg_idx] < target:
            acc += seg_lengths[seg_idx]
            seg_idx += 1
        denom = seg_lengths[seg_idx]
        alpha = 0.0 if denom == 0.0 else max(0.0, min(1.0, (target - acc) / denom))
        x1, y1 = ring[seg_idx]
        x2, y2 = ring[(seg_idx + 1) % n]
        out.append((x1 + alpha * (x2 - x1), y1 + alpha * (y2 - y1)))
    return out


def interpolate_aligned_rings(
    ring_a: list[Point2D],
    ring_b: list[Point2D],
    progress: float,
    *,
    sample_count: int = 32,
) -> list[Point2D]:
    if not math.isfinite(progress):
        raise ValueError("progress must be a finite number")
    t = max(0.0, min(1.0, progress))
    a = resample_closed_ring(ring_a, sample_count)
    b = resample_closed_ring(ring_b, sample_count)
    best_shift = min(
        range(sample_count),
        key=lambda shift: sum(
            (a[i][0] - b[(i + shift) % sample_count][0]) ** 2
            + (a[i][1] - b[(i + shift) % sample_count][1]) ** 2
            for i in range(sample_count)
        ),
    )
    return [
        (
            a[i][0] + t * (b[(i + best_shift) % sample_count][0] - a[i][0]),
            a[i][1] + t * (b[(i + best_shift) % sample_count][1] - a[i][1]),
        )
        for i in range(sample_count)
    ]


def extract_pcm16_wav_peaks(
    wav_path: str | Path,
    *,
    bucket_count: int = 64,
    max_true_peak_dbtp: float | None = None,
) -> dict[str, object]:
    """Extract normalized 16-bit PCM sample peaks and screen against the house peak ceiling."""
    if bucket_count < 1:
        raise ValueError("bucket_count must be >= 1")
    ceiling_dbtp = HOUSE_TRUE_PEAK_MAX_DBTP if max_true_peak_dbtp is None else float(max_true_peak_dbtp)
    if not math.isfinite(ceiling_dbtp):
        raise ValueError("max_true_peak_dbtp must be a finite number")
    with wave.open(str(wav_path), "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        if sampwidth != 2 or channels < 1 or framerate < 1:
            raise ValueError("Only 16-bit PCM WAV input with valid sample rate is supported")
        raw = wf.readframes(nframes)

    frame_bytes = 2 * channels
    total_frames = len(raw) // frame_bytes
    total_samples = total_frames * channels
    samples = struct.unpack(f"<{total_samples}h", raw[: total_samples * 2]) if total_samples else ()
    mono_frames = [
        max(abs(samples[idx + ch]) for ch in range(channels)) / 32768.0
        for idx in range(0, len(samples), channels)
    ]
    if not mono_frames:
        return {
            "peaks": [0.0] * bucket_count,
            "sample_peak_dbfs": -120.0,
            "duration_sec": 0.0,
            "true_peak_gate_ok": True,
        }

    peaks: list[float] = []
    total_f = len(mono_frames)
    for b in range(bucket_count):
        lo = (b * total_f) // bucket_count
        hi = max(lo + 1, ((b + 1) * total_f) // bucket_count)
        peaks.append(round(max(mono_frames[lo:hi]), 4))
    max_amp = max(mono_frames)
    peak_dbfs = -120.0 if max_amp <= 1e-9 else round(20.0 * math.log10(max_amp), 2)
    return {
        "peaks": peaks,
        "sample_peak_dbfs": peak_dbfs,
        "duration_sec": round(total_f / float(framerate), 4),
        "true_peak_gate_ok": peak_dbfs <= ceiling_dbtp,
    }
