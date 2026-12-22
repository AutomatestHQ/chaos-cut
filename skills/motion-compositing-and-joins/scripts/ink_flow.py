#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""1D column-wise Wasserstein-1 optimal transport ink morph (0 MiB VRAM, pure NumPy).

Clean-room implementation for Issue #209 (CIN-CC-S6).
BiDi invariant: operates solely on already-shaped rasterized (H, W) coverage masks
so Arabic joins and ligatures are never split at the glyph or character level.

Algorithm per active column:
  1. Collapse contiguous vertical coverage runs into cumulative ink-mass quantiles q in [0, 1].
  2. Form the sorted quantile union Q = unique(qA U qB). Empty source or target columns
     collapse onto a vertical centerline guide (explicit scalar/array or active column centroid).
  3. Interpolate span endpoints linearly at t in (0, 1) and rasterize constant-density spans
     via dual np.bincount prefix-sum impulses followed by np.cumsum.
  4. Preserve exact endpoints: t <= 0 returns a copy of mask_a, t >= 1 returns a copy of mask_b.
"""
from __future__ import annotations

import numpy as np


def _validate_mask(mask: np.ndarray, name: str) -> np.ndarray:
    arr = np.asarray(mask)
    if arr.ndim != 2:
        raise ValueError(f"{name} must be a 2D coverage mask, got shape {arr.shape}")
    if np.issubdtype(arr.dtype, np.bool_):
        return arr.astype(np.float32)
    if np.issubdtype(arr.dtype, np.unsignedinteger) and arr.dtype == np.uint8:
        return arr.astype(np.float32) / np.float32(255.0)
    if not np.issubdtype(arr.dtype, np.floating):
        raise ValueError(f"{name} must have float, bool, or uint8 dtype, got {arr.dtype}")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} contains non-finite values")
    if arr.size and (float(np.min(arr)) < 0.0 or float(np.max(arr)) > 1.0 + 1e-6):
        raise ValueError(f"{name} values must be within [0, 1]")
    return arr


def _resolve_guide(
    guide: float | np.ndarray | None,
    width: int,
    height: int,
) -> np.ndarray | None:
    if guide is None:
        return None
    g = np.asarray(guide, dtype=np.float64)
    if not np.all(np.isfinite(g)):
        raise ValueError("guide contains non-finite values")
    if g.ndim == 0:
        val = float(np.clip(g.item(), 0.0, float(height)))
        return np.full(width, val, dtype=np.float64)
    if g.ndim == 1 and g.shape[0] == width:
        return np.clip(g, 0.0, float(height))
    raise ValueError(f"guide must be None, scalar, or shape ({width},), got {g.shape}")


def extract_column_runs(
    col: np.ndarray,
    eps: float = 1e-8,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Collapse contiguous vertical coverage runs in one column into quantile intervals.

    Returns (y0, y1, q_edges, total_mass) where:
      - y0, y1 have shape (K,) with continuous row bounds in [0, H]
      - q_edges has shape (K + 1,) starting at 0.0 and ending at 1.0
      - total_mass is the sum of active pixel coverage in the column
    When the column is empty (total_mass <= eps), returns empty y0/y1, q_edges=[0.0, 1.0], mass=0.0.
    """
    if eps < 0.0 or not np.isfinite(eps):
        raise ValueError(f"eps must be finite and >= 0, got {eps}")
    c = np.asarray(col, dtype=np.float64)
    if c.ndim != 1:
        raise ValueError(f"col must be 1D, got shape {c.shape}")
    active = c > eps
    if not np.any(active):
        return (
            np.empty(0, dtype=np.float64),
            np.empty(0, dtype=np.float64),
            np.array([0.0, 1.0], dtype=np.float64),
            0.0,
        )

    padded = np.empty(c.size + 2, dtype=np.bool_)
    padded[0] = False
    padded[1:-1] = active
    padded[-1] = False
    starts = np.flatnonzero(padded[1:] & ~padded[:-1])
    ends = np.flatnonzero(~padded[1:] & padded[:-1])

    # Run masses via cumulative sum difference in O(H).
    weights = np.where(active, c, 0.0)
    prefix = np.empty(c.size + 1, dtype=np.float64)
    prefix[0] = 0.0
    np.cumsum(weights, out=prefix[1:])
    masses = prefix[ends] - prefix[starts]
    total_mass = float(masses.sum())
    if total_mass <= eps:
        return (
            np.empty(0, dtype=np.float64),
            np.empty(0, dtype=np.float64),
            np.array([0.0, 1.0], dtype=np.float64),
            0.0,
        )

    valid = masses > 0.0
    starts = starts[valid]
    ends = ends[valid]
    masses = masses[valid]

    q_edges = np.empty(masses.size + 1, dtype=np.float64)
    q_edges[0] = 0.0
    np.cumsum(masses / total_mass, out=q_edges[1:])
    q_edges[-1] = 1.0
    return (
        starts.astype(np.float64),
        ends.astype(np.float64),
        q_edges,
        total_mass,
    )


def _invert_quantiles(
    y0: np.ndarray,
    y1: np.ndarray,
    q_edges: np.ndarray,
    q_lo: np.ndarray,
    q_hi: np.ndarray,
    guide_y: float,
) -> tuple[np.ndarray, np.ndarray]:
    if y0.size == 0:
        lo = np.full(q_lo.shape, guide_y, dtype=np.float64)
        return lo, lo.copy()
    q_mid = 0.5 * (q_lo + q_hi)
    idx = np.clip(np.searchsorted(q_edges, q_mid, side="right") - 1, 0, y0.size - 1)
    q_start = q_edges[idx]
    dq_run = q_edges[idx + 1] - q_start
    frac_lo = np.clip((q_lo - q_start) / dq_run, 0.0, 1.0)
    frac_hi = np.clip((q_hi - q_start) / dq_run, 0.0, 1.0)
    span = y1[idx] - y0[idx]
    return y0[idx] + frac_lo * span, y0[idx] + frac_hi * span


def _column_centroid(col: np.ndarray, total_mass: float) -> float:
    rows = np.arange(col.size, dtype=np.float64) + 0.5
    return float(np.dot(rows, np.maximum(col, 0.0)) / total_mass)


def rasterize_spans(
    height: int,
    y0: np.ndarray,
    y1: np.ndarray,
    mass: np.ndarray,
    eps: float = 1e-12,
) -> np.ndarray:
    """Rasterize non-overlapping constant-density spans via dual np.bincount + np.cumsum.

    Each span i covers continuous interval [y0[i], y1[i]] subset of [0, height] with total
    ink mass mass[i]. Degenerate point spans (y1 - y0 <= eps) deposit mass linearly onto
    their containing pixel(s) so mass is conserved with zero NaN.
    """
    if height <= 0:
        return np.empty(0, dtype=np.float64)
    y0_arr = np.clip(np.asarray(y0, dtype=np.float64), 0.0, float(height))
    y1_arr = np.clip(np.asarray(y1, dtype=np.float64), 0.0, float(height))
    m_arr = np.asarray(mass, dtype=np.float64)
    if y0_arr.size == 0:
        return np.zeros(height, dtype=np.float64)

    lo = np.minimum(y0_arr, y1_arr)
    hi = np.maximum(y0_arr, y1_arr)
    span = hi - lo
    wide = span > eps

    out = np.zeros(height, dtype=np.float64)
    if np.any(wide):
        a = lo[wide]
        b = hi[wide]
        d = m_arr[wide] / span[wide]

        p0 = np.floor(a).astype(np.int64)
        p1 = np.floor(b).astype(np.int64)
        f0 = a - p0
        f1 = b - p1

        # Forward-difference impulse pairs:
        #   start adds +d*(1-f0) at p0 and +d*f0 at p0+1
        #   end   adds -d*(1-f1) at p1 and -d*f1 at p1+1
        bins = height + 2
        idx_pos = np.concatenate((p0, p0 + 1))
        w_pos = np.concatenate((d * (1.0 - f0), d * f0))
        idx_neg = np.concatenate((p1, p1 + 1))
        w_neg = np.concatenate((d * (1.0 - f1), d * f1))
        pos = np.bincount(idx_pos, weights=w_pos, minlength=bins)
        neg = np.bincount(idx_neg, weights=w_neg, minlength=bins)
        out += np.cumsum(pos - neg)[:height]

    point = ~wide & (m_arr > 0.0)
    if np.any(point):
        yc = np.clip(0.5 * (lo[point] + hi[point]), 0.0, max(float(height - 1), 0.0))
        pm = m_arr[point]
        idx0 = np.floor(yc).astype(np.int64)
        frac = yc - idx0
        idx1 = np.minimum(idx0 + 1, height - 1)
        out += np.bincount(idx0, weights=pm * (1.0 - frac), minlength=height)
        out += np.bincount(idx1, weights=pm * frac, minlength=height)

    # Guard against negative rounding dust around zero without altering positive mass.
    return np.maximum(out, 0.0)


def morph_column(
    col_a: np.ndarray,
    col_b: np.ndarray,
    t: float,
    guide: float | None = None,
    eps: float = 1e-8,
) -> np.ndarray:
    """Morph a single column pair using 1D Wasserstein-1 run-quantile optimal transport."""
    a = np.asarray(col_a, dtype=np.float64)
    b = np.asarray(col_b, dtype=np.float64)
    if a.ndim != 1 or b.ndim != 1 or a.shape != b.shape:
        raise ValueError(f"col_a and col_b must be 1D with equal length, got {a.shape} and {b.shape}")
    height = a.size
    if height == 0:
        return np.empty(0, dtype=np.float64)
    if not np.isfinite(t):
        raise ValueError(f"t must be finite, got {t}")
    if t <= 0.0:
        return a.copy()
    if t >= 1.0:
        return b.copy()

    ya0, ya1, qa, mass_a = extract_column_runs(a, eps=eps)
    yb0, yb1, qb, mass_b = extract_column_runs(b, eps=eps)
    if mass_a <= 0.0 and mass_b <= 0.0:
        return np.zeros(height, dtype=np.float64)

    if guide is not None:
        guide_y = float(np.clip(guide, 0.0, float(height)))
    elif mass_a > 0.0 and mass_b <= 0.0:
        guide_y = _column_centroid(a, mass_a)
    elif mass_b > 0.0 and mass_a <= 0.0:
        guide_y = _column_centroid(b, mass_b)
    else:
        guide_y = 0.5 * float(height)

    q_union = np.unique(np.concatenate((qa, qb)))
    dq = np.diff(q_union)
    keep = dq > 1e-12
    q_lo = q_union[:-1][keep]
    q_hi = q_union[1:][keep]
    dq = dq[keep]
    if dq.size == 0:
        return np.zeros(height, dtype=np.float64)
    dq /= float(dq.sum())

    alo, ahi = _invert_quantiles(ya0, ya1, qa, q_lo, q_hi, guide_y)
    blo, bhi = _invert_quantiles(yb0, yb1, qb, q_lo, q_hi, guide_y)

    one_minus_t = 1.0 - float(t)
    y0 = one_minus_t * alo + float(t) * blo
    y1 = one_minus_t * ahi + float(t) * bhi
    mass_t = (one_minus_t * mass_a + float(t) * mass_b) * dq
    return rasterize_spans(height, y0, y1, mass_t)


def ink_flow_morph(
    mask_a: np.ndarray,
    mask_b: np.ndarray,
    t: float,
    guide: float | np.ndarray | None = None,
    eps: float = 1e-8,
) -> np.ndarray:
    """Compute 1D column-wise Wasserstein-1 morph between shaped (H, W) coverage masks.

    Preserves exact endpoints (t <= 0 -> mask_a, t >= 1 -> mask_b) and global/per-column
    ink mass across active columns without splitting Arabic shaped horizontal runs.
    """
    if not np.isfinite(t):
        raise ValueError(f"t must be finite, got {t}")
    if eps < 0.0 or not np.isfinite(eps):
        raise ValueError(f"eps must be finite and >= 0, got {eps}")

    a = _validate_mask(mask_a, "mask_a")
    b = _validate_mask(mask_b, "mask_b")
    if a.shape != b.shape:
        raise ValueError(f"mask_a and mask_b shapes must match, got {a.shape} and {b.shape}")
    out_dtype = np.result_type(a.dtype, b.dtype)
    if not np.issubdtype(out_dtype, np.floating):
        out_dtype = np.float32

    if t <= 0.0:
        return a.astype(out_dtype, copy=True)
    if t >= 1.0:
        return b.astype(out_dtype, copy=True)

    height, width = a.shape
    out = np.zeros((height, width), dtype=np.float64)
    if height == 0 or width == 0:
        return out.astype(out_dtype)

    guide_arr = _resolve_guide(guide, width, height)
    for x in range(width):
        g = None if guide_arr is None else float(guide_arr[x])
        out[:, x] = morph_column(a[:, x], b[:, x], t, guide=g, eps=eps)

    return out.astype(out_dtype)
