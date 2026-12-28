# SPDX-License-Identifier: Apache-2.0
"""Clean-Room Analytical Damped-Spring, Closed-Path Morph & PCM Peak Extractor (MDS-CUT-E1).

Replaces proprietary/copyleft or unmaintained npm utilities in ChaosCut (AutomatestHQ/chaos-cut)
with deterministic, pure-stdlib Python primitives maintaining workstation GPU & Cloud-VM CPU parity:
  1. Velocity-continuous analytical harmonic oscillator (under/critically/over-damped) retargeting
     (clean-room math replacing greensock/GSAP Webflow license & motiondivision/motion runtime dep).
  2. Arc-length closed-polygon resampling + winding-safe minimum-L2-rotation alignment
     (clean-room replacement for unmaintained veltman/flubber).
  3. Streaming 16-bit PCM WAV sample-peak envelope quantizer + house peak screening gate
     (reads shared/house-standards.json loudness.true_peak_max_dbtp; clean-room LGPL-safe screening
     replacement for GPL-3.0-only bbc/audiowaveform). Note: measures sample peak in dBFS, NOT
     4x oversampled ITU-R BS.1770 true peak; final true-peak mastering remains in master_linear.sh.
"""

from __future__ import annotations

import math
import os
from pathlib import Path
import stat
import struct
import sys
import wave

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402
from icm_episode_bundle_gate import _has_symlink_ancestor  # noqa: E402

HOUSE_TRUE_PEAK_MAX_DBTP = float(house_standards.get("loudness.true_peak_max_dbtp"))
_WAV_CHUNK_FRAMES = 4096

Point2D = tuple[float, float]


def _is_real_finite(val: object) -> bool:
    if not isinstance(val, (int, float)) or isinstance(val, bool):
        return False
    try:
        return math.isfinite(val)
    except OverflowError:
        return False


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
        _is_real_finite(val) for val in (t_sec, from_value, to_value, initial_velocity, stiffness, damping, mass)
    ):
        raise ValueError("All spring parameters must be finite non-boolean numbers")
    if t_sec < 0.0 or stiffness <= 0.0 or damping < 0.0 or mass <= 0.0:
        raise ValueError("t_sec >= 0, stiffness > 0, damping >= 0, and mass > 0 are required")
    if t_sec == 0.0:
        return (from_value, initial_velocity)

    x0 = from_value - to_value
    v0 = initial_velocity
    sk = math.sqrt(stiffness)
    sm = math.sqrt(mass)
    omega0 = sk / sm
    zeta = damping / (2.0 * sk) / sm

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
        if decay == 0.0:
            return (to_value, 0.0)
        c1 = x0
        c2 = v0 + omega0 * x0
        x = decay * (c1 + c2 * t_sec)
        v = decay * (c2 - omega0 * (c1 + c2 * t_sec))
    else:
        rad_factor = zeta * math.sqrt(1.0 - (1.0 / zeta) ** 2)
        r1 = -omega0 / (zeta + rad_factor)
        r2 = -omega0 * (zeta + rad_factor)
        c1 = (v0 - r2 * x0) / (r1 - r2)
        c2 = (r1 * x0 - v0) / (r1 - r2)
        e1 = math.exp(r1 * t_sec)
        e2 = math.exp(r2 * t_sec)
        x = c1 * e1 + c2 * e2
        v = c1 * r1 * e1 + c2 * r2 * e2

    span = abs(from_value - to_value)
    scale = span if span > 0.0 else abs(initial_velocity)
    rest_eps = 1e-4 if scale >= 1.0 or scale == 0.0 else 1e-4 * scale
    if damping > 0.0 and abs(x) < rest_eps and abs(v) < rest_eps:
        return (to_value, 0.0)
    return (to_value + x, v)


def resample_closed_ring(points: list[Point2D], sample_count: int = 32) -> list[Point2D]:
    if isinstance(sample_count, bool) or not isinstance(sample_count, int) or sample_count < 3:
        raise ValueError("Closed ring requires >= 3 vertices and integer sample_count >= 3")
    ring = list(points)
    while len(ring) >= 2 and ring[0] == ring[-1]:
        ring.pop()
    if len(ring) < 3:
        raise ValueError("Closed ring requires >= 3 vertices and integer sample_count >= 3")
    n = len(ring)
    seg_lengths: list[float] = []
    total = 0.0
    for i in range(n):
        x1, y1 = ring[i]
        x2, y2 = ring[(i + 1) % n]
        if not all(_is_real_finite(val) for val in (x1, y1, x2, y2)):
            raise ValueError("Polygon vertices must be finite non-boolean numbers")
        seg = math.hypot(x2 - x1, y2 - y1)
        seg_lengths.append(seg)
        total += seg
    if not math.isfinite(total) or total <= 0.0:
        raise ValueError("Degenerate zero-perimeter or overflowing polygon")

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
    if not _is_real_finite(progress):
        raise ValueError("progress must be a finite non-boolean number")
    t = max(0.0, min(1.0, progress))
    a = resample_closed_ring(ring_a, sample_count)
    b_fwd = resample_closed_ring(ring_b, sample_count)
    b_rev = list(reversed(b_fwd))
    norm_scale = max(max(abs(x), abs(y)) for pt in (*a, *b_fwd) for x, y in (pt,)) or 1.0

    best_cost = math.inf
    best_b = b_fwd
    best_shift = 0
    for cand in (b_fwd, b_rev):
        for shift in range(sample_count):
            cost = sum(
                ((a[i][0] - cand[(i + shift) % sample_count][0]) / norm_scale) ** 2
                + ((a[i][1] - cand[(i + shift) % sample_count][1]) / norm_scale) ** 2
                for i in range(sample_count)
            )
            if cost < best_cost:
                best_cost = cost
                best_b = cand
                best_shift = shift

    return [
        (
            a[i][0] + t * (best_b[(i + best_shift) % sample_count][0] - a[i][0]),
            a[i][1] + t * (best_b[(i + best_shift) % sample_count][1] - a[i][1]),
        )
        for i in range(sample_count)
    ]


def extract_pcm16_wav_peaks(
    wav_path: str | Path,
    *,
    bucket_count: int = 64,
    max_true_peak_dbtp: float | None = None,
) -> dict[str, object]:
    """Stream 16-bit PCM WAV sample peaks in O(bucket_count) RAM and screen against peak ceiling.

    Measures sample peak (dBFS), not 4x oversampled true peak. Both `true_peak_gate_ok`
    (backward-compatible key) and `sample_peak_screening_ok` report `raw_sample_peak_dbfs <= ceiling`.
    """
    if isinstance(bucket_count, bool) or not isinstance(bucket_count, int) or bucket_count < 1:
        raise ValueError("bucket_count must be an integer >= 1")
    if max_true_peak_dbtp is not None and not _is_real_finite(max_true_peak_dbtp):
        raise ValueError("max_true_peak_dbtp must be a finite non-boolean number")
    ceiling_dbtp = HOUSE_TRUE_PEAK_MAX_DBTP if max_true_peak_dbtp is None else float(max_true_peak_dbtp)
    if _has_symlink_ancestor(Path(wav_path)):
        raise ValueError(f"WAV path must not traverse symlinks: {wav_path}")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(wav_path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"WAV path must be a regular non-symlink file: {wav_path}")
        fh = os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise

    with fh, wave.open(fh, "rb") as wf:
        channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        nframes = wf.getnframes()
        if sampwidth != 2 or channels < 1 or framerate < 1:
            raise ValueError("Only 16-bit PCM WAV input with valid sample rate is supported")

        frame_bytes = 2 * channels
        total_f_est = nframes
        if total_f_est <= 0:
            counted = 0
            while True:
                raw_cnt = wf.readframes(_WAV_CHUNK_FRAMES)
                if not raw_cnt:
                    break
                counted += len(raw_cnt) // frame_bytes
            total_f_est = max(counted, 1)
            wf.rewind()
        bucket_peaks = [0.0] * bucket_count
        bucket_seen = [False] * bucket_count
        max_amp = 0.0
        frames_read = 0

        while True:
            raw = wf.readframes(_WAV_CHUNK_FRAMES)
            if not raw:
                break
            chunk_frames = len(raw) // frame_bytes
            if chunk_frames <= 0:
                break
            sample_count = chunk_frames * channels
            samples = struct.unpack(f"<{sample_count}h", raw[: sample_count * 2])
            for fi in range(chunk_frames):
                base = fi * channels
                amp = max(abs(samples[base + ch]) for ch in range(channels)) / 32768.0
                if amp > max_amp:
                    max_amp = amp
                global_idx = frames_read + fi
                b = min(bucket_count - 1, (global_idx * bucket_count) // total_f_est)
                if amp > bucket_peaks[b]:
                    bucket_peaks[b] = amp
                bucket_seen[b] = True
            frames_read += chunk_frames

    if frames_read == 0:
        empty_ok = -120.0 <= ceiling_dbtp
        return {
            "peaks": [0.0] * bucket_count,
            "sample_peak_dbfs": -120.0,
            "duration_sec": 0.0,
            "true_peak_gate_ok": empty_ok,
            "sample_peak_screening_ok": empty_ok,
            "measurement_kind": "sample_peak_dbfs",
        }

    # If a bucket received no sample because bucket_count > frames_read, copy the nearest mapped sample peak.
    if not all(bucket_seen):
        last_val = 0.0
        for b in range(bucket_count):
            if bucket_seen[b]:
                last_val = bucket_peaks[b]
            else:
                bucket_peaks[b] = last_val

    peaks = [round(p, 4) for p in bucket_peaks]
    raw_peak_dbfs = -120.0 if max_amp <= 1e-9 else 20.0 * math.log10(max_amp)
    gate_ok = raw_peak_dbfs <= ceiling_dbtp
    return {
        "peaks": peaks,
        "sample_peak_dbfs": round(raw_peak_dbfs, 2),
        "duration_sec": round(frames_read / float(framerate), 4),
        "true_peak_gate_ok": gate_ok,
        "sample_peak_screening_ok": gate_ok,
        "measurement_kind": "sample_peak_dbfs",
    }
