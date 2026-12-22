#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Continuous-time quadratic disc/brush sweep baker (0 MiB VRAM, pure NumPy).

Clean-room implementation for Issue #209 (CIN-CC-S6).
Solves the earliest contact parameter u in [0, 1] of a linearly swept disc
(t0, x0, y0, r0) -> (t1, x1, y1, r1) against pixel coordinates in 64-row strips:

    A*u^2 - 2*B*u + C <= 0
    A = dx^2 + dy^2 - dr^2
    B = r0*dr - (ox*dx + oy*dy)
    C = ox^2 + oy^2 - r0^2

Uses the numerically stable conjugate root u = C / (B + sqrt(disc)) when B > 0
and the exact non-cancelling root u = (B - sqrt(disc)) / A when A < 0 and B <= 0.
Earliest contact timestamps ensure return passes never re-wet already dry marks.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

import numpy as np

STRIP_ROWS = 64


@dataclass(frozen=True)
class SweepSegment:
    """Linear disc sweep segment from (t0, x0, y0, r0) to (t1, x1, y1, r1)."""

    t0: float
    x0: float
    y0: float
    r0: float
    t1: float
    x1: float
    y1: float
    r1: float


SegmentLike = SweepSegment | tuple[float, float, float, float, float, float, float, float]


def _normalize_segment(seg: SegmentLike) -> SweepSegment:
    if isinstance(seg, SweepSegment):
        s = seg
    elif len(seg) == 8:
        s = SweepSegment(*(float(v) for v in seg))
    else:
        raise ValueError(f"Segment must be SweepSegment or 8-tuple, got {type(seg).__name__}")
    vals = (s.t0, s.x0, s.y0, s.r0, s.t1, s.x1, s.y1, s.r1)
    if not all(np.isfinite(v) for v in vals):
        raise ValueError(f"Segment contains non-finite value: {s}")
    if s.t1 < s.t0:
        raise ValueError(f"Segment t1 ({s.t1}) must be >= t0 ({s.t0})")
    if s.r0 < 0.0 or s.r1 < 0.0:
        raise ValueError(f"Segment radii must be >= 0, got r0={s.r0}, r1={s.r1}")
    return s


def _solve_segment_strip(
    px: np.ndarray,
    py: np.ndarray,
    seg: SweepSegment,
) -> np.ndarray:
    """Compute earliest contact time on a 2D pixel coordinate strip for one segment.

    Returns float64 array of shape (strip_h, width) with +inf where no contact occurs
    for u in [0, 1].
    """
    ox = seg.x0 - px
    oy = seg.y0 - py
    dx = seg.x1 - seg.x0
    dy = seg.y1 - seg.y0
    dr = seg.r1 - seg.r0

    a = dx * dx + dy * dy - dr * dr
    b = seg.r0 * dr - (ox * dx + oy * dy)
    c = ox * ox + oy * oy - seg.r0 * seg.r0
    grid_shape = c.shape

    u = np.full(grid_shape, np.inf, dtype=np.float64)

    # Already covered at segment start (also handles degenerate zero-length segments).
    at_start = c <= 0.0
    if np.any(at_start):
        u[at_start] = 0.0

    # Branch 1: C > 0 and B > 0 -> stable conjugate root u = C / (B + sqrt(disc)).
    # Handles A > 0, A == 0, and A < 0 uniformly without cancellation.
    pos_b = (~at_start) & (b > 0.0)
    if np.any(pos_b):
        b_pb = b[pos_b]
        c_pb = c[pos_b]
        disc = b_pb * b_pb - a * c_pb
        has_root = disc >= 0.0
        if np.any(has_root):
            idx = np.flatnonzero(pos_b)[has_root]
            b_hit = b_pb[has_root]
            c_hit = c_pb[has_root]
            root = c_hit / (b_hit + np.sqrt(disc[has_root]))
            valid = (root >= 0.0) & (root <= 1.0)
            if np.any(valid):
                u.ravel()[idx[valid]] = root[valid]

    # Branch 2: C > 0 and B <= 0 -> contact only possible if A < 0 and f(1) <= 0.
    # Direct root (B - sqrt(disc)) / A has no cancellation since B <= 0.
    if a < 0.0:
        neg_b = (~at_start) & (b <= 0.0)
        if np.any(neg_b):
            b_nb = b[neg_b]
            c_nb = c[neg_b]
            f1 = a - 2.0 * b_nb + c_nb
            hits_end = f1 <= 0.0
            if np.any(hits_end):
                idx = np.flatnonzero(neg_b)[hits_end]
                b_hit = b_nb[hits_end]
                c_hit = c_nb[hits_end]
                disc = np.maximum(b_hit * b_hit - a * c_hit, 0.0)
                root = np.clip((b_hit - np.sqrt(disc)) / a, 0.0, 1.0)
                u.ravel()[idx] = root

    hit = np.isfinite(u)
    t_out = np.full(grid_shape, np.inf, dtype=np.float64)
    if np.any(hit):
        t_out[hit] = seg.t0 + u[hit] * (seg.t1 - seg.t0)
    return t_out


def bake_contact_times(
    height: int,
    width: int,
    segments: Sequence[SegmentLike],
    strip_rows: int = STRIP_ROWS,
) -> np.ndarray:
    """Bake per-pixel earliest brush contact time in horizontal strips.

    Returns float64 array of shape (height, width) containing earliest hit time,
    or +inf for pixels never touched by any segment.
    """
    if height < 0 or width < 0:
        raise ValueError(f"height and width must be >= 0, got ({height}, {width})")
    if strip_rows <= 0:
        raise ValueError(f"strip_rows must be > 0, got {strip_rows}")

    segs = [_normalize_segment(s) for s in segments]
    t_hit = np.full((height, width), np.inf, dtype=np.float64)
    if height == 0 or width == 0 or not segs:
        return t_hit

    seg_ymin = [min(s.y0 - s.r0, s.y1 - s.r1) for s in segs]
    seg_ymax = [max(s.y0 + s.r0, s.y1 + s.r1) for s in segs]
    xs = np.arange(width, dtype=np.float64)[None, :]

    for row0 in range(0, height, strip_rows):
        row1 = min(row0 + strip_rows, height)
        ys = np.arange(row0, row1, dtype=np.float64)[:, None]
        strip = t_hit[row0:row1, :]
        y_lo = float(row0)
        y_hi = float(row1 - 1)
        for s, ymin, ymax in zip(segs, seg_ymin, seg_ymax):
            if ymax < y_lo or ymin > y_hi:
                continue
            seg_t = _solve_segment_strip(xs, ys, s)
            np.minimum(strip, seg_t, out=strip)

    return t_hit


def sample_imprint(
    t_hit: np.ndarray,
    t_now: float,
    dry_time: float = 0.25,
) -> tuple[np.ndarray, np.ndarray]:
    """Evaluate (fill, wet_shine) float32 masks at time t_now from baked earliest contact times.

    Because t_hit stores only the earliest contact per pixel, subsequent return passes
    never increase wet_shine on marks that have already dried.
    """
    th = np.asarray(t_hit, dtype=np.float64)
    if th.ndim != 2:
        raise ValueError(f"t_hit must be 2D, got shape {th.shape}")
    if not np.isfinite(t_now):
        raise ValueError(f"t_now must be finite, got {t_now}")
    if not np.isfinite(dry_time) or dry_time <= 0.0:
        raise ValueError(f"dry_time must be finite and > 0, got {dry_time}")

    fill = np.zeros(th.shape, dtype=np.float32)
    wet_shine = np.zeros(th.shape, dtype=np.float32)

    active = np.isfinite(th) & (th <= t_now)
    if np.any(active):
        fill[active] = 1.0
        age = t_now - th[active]
        wet = np.clip(1.0 - age / dry_time, 0.0, 1.0)
        wet_shine[active] = wet.astype(np.float32)

    return fill, wet_shine


def render_imprint_sweep(
    height: int,
    width: int,
    segments: Sequence[SegmentLike],
    t_now: float,
    dry_time: float = 0.25,
    strip_rows: int = STRIP_ROWS,
) -> tuple[np.ndarray, np.ndarray]:
    """Bake continuous-time disc sweep segments and emit (fill, wet_shine) at t_now."""
    t_hit = bake_contact_times(height, width, segments, strip_rows=strip_rows)
    return sample_imprint(t_hit, t_now, dry_time=dry_time)
