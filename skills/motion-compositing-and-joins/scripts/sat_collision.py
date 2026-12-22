#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""24-axis Separating Axis Theorem clearance and pixel-mask collision verifier (pure NumPy).

Clean-room implementation for Issue #209 (CIN-CC-S6), 0 MiB VRAM.
  - quad_sat_axes: 8 edge normals + 16 vertex-to-vertex axes for two convex quads.
  - quad_gap: exact signed Euclidean clearance (positive separated, 0 touching,
    negative minimum penetration depth along edge normals).
  - ink_contacts: strict mask-based overlap and clearance summary with optional padding.
  - pixel_pass: boolean 0 px collision proof gate.
"""
from __future__ import annotations

import numpy as np


def _validate_quad(quad: np.ndarray, name: str) -> np.ndarray:
    q = np.asarray(quad, dtype=np.float64)
    if q.shape != (4, 2):
        raise ValueError(f"{name} must have shape (4, 2), got {q.shape}")
    if not np.all(np.isfinite(q)):
        raise ValueError(f"{name} contains non-finite coordinates")
    return q


def _validate_mask_bool(mask: np.ndarray, name: str, threshold: float) -> np.ndarray:
    arr = np.asarray(mask)
    if arr.ndim != 2:
        raise ValueError(f"{name} must be 2D, got shape {arr.shape}")
    if np.issubdtype(arr.dtype, np.bool_):
        return arr
    if np.issubdtype(arr.dtype, np.unsignedinteger) and arr.dtype == np.uint8:
        return (arr.astype(np.float64) / 255.0) > threshold
    if not np.issubdtype(arr.dtype, np.floating):
        raise ValueError(f"{name} must have bool, uint8, or float dtype, got {arr.dtype}")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} contains non-finite values")
    if arr.size and float(np.min(arr)) < 0.0:
        raise ValueError(f"{name} contains negative coverage values")
    return arr > threshold


def _unit_axes(vectors: np.ndarray, eps: float = 1e-12) -> np.ndarray:
    norms = np.linalg.norm(vectors, axis=1)
    keep = norms > eps
    if not np.any(keep):
        return np.empty((0, 2), dtype=np.float64)
    return vectors[keep] / norms[keep, None]


def quad_sat_axes(quad_a: np.ndarray, quad_b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return the 8 edge normals and 16 vertex-to-vertex axes (normalized, zero-length dropped).

    Returns (edge_normals, vertex_axes) each with shape (<=8, 2) and (<=16, 2).
    """
    a = _validate_quad(quad_a, "quad_a")
    b = _validate_quad(quad_b, "quad_b")

    edges_a = np.roll(a, -1, axis=0) - a
    edges_b = np.roll(b, -1, axis=0) - b
    raw_edges = np.vstack((edges_a, edges_b))
    raw_normals = np.column_stack((-raw_edges[:, 1], raw_edges[:, 0]))

    raw_v2v = (b[None, :, :] - a[:, None, :]).reshape(16, 2)
    return _unit_axes(raw_normals), _unit_axes(raw_v2v)


def _axis_gaps(a: np.ndarray, b: np.ndarray, axes: np.ndarray) -> np.ndarray:
    proj_a = a @ axes.T
    proj_b = b @ axes.T
    gap_ab = np.min(proj_b, axis=0) - np.max(proj_a, axis=0)
    gap_ba = np.min(proj_a, axis=0) - np.max(proj_b, axis=0)
    return np.maximum(gap_ab, gap_ba)


def quad_gap(quad_a: np.ndarray, quad_b: np.ndarray) -> float:
    """Compute exact signed Euclidean clearance between two convex quads via 24-axis SAT.

    Positive: exact Euclidean distance between closest features (edge or vertex pair).
    Zero: touching boundary (edge-edge, vertex-edge, or vertex-vertex).
    Negative: negative minimum translation depth (evaluated over edge normals).
    """
    a = _validate_quad(quad_a, "quad_a")
    b = _validate_quad(quad_b, "quad_b")
    edge_normals, vertex_axes = quad_sat_axes(a, b)
    if edge_normals.shape[0] == 0:
        raise ValueError("quad_a and quad_b have no non-degenerate edges")

    all_axes = edge_normals if vertex_axes.shape[0] == 0 else np.vstack((edge_normals, vertex_axes))
    all_gaps = _axis_gaps(a, b, all_axes)
    max_all = float(np.max(all_gaps))
    if max_all > 0.0:
        return max_all

    edge_gaps = _axis_gaps(a, b, edge_normals)
    val = float(np.max(edge_gaps))
    return 0.0 if val == 0.0 else val


def _dilate_disk(mask: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0 or not np.any(mask):
        return mask
    h, w = mask.shape
    max_dy = min(radius, h - 1)
    max_dx = min(radius, w - 1)
    r2 = radius * radius
    out = mask.copy()
    for dy in range(-max_dy, max_dy + 1):
        src_y0 = max(0, -dy)
        src_y1 = h - max(0, dy)
        dst_y0 = max(0, dy)
        dst_y1 = h - max(0, -dy)
        for dx in range(-max_dx, max_dx + 1):
            if dx == 0 and dy == 0:
                continue
            if dx * dx + dy * dy > r2:
                continue
            src_x0 = max(0, -dx)
            src_x1 = w - max(0, dx)
            dst_x0 = max(0, dx)
            dst_x1 = w - max(0, -dx)
            out[dst_y0:dst_y1, dst_x0:dst_x1] |= mask[src_y0:src_y1, src_x0:src_x1]
    return out


def _boundary_coords(mask: np.ndarray) -> np.ndarray:
    h, w = mask.shape
    if h == 0 or w == 0:
        return np.empty((0, 2), dtype=np.float64)
    interior = np.zeros_like(mask, dtype=np.bool_)
    if h > 2 and w > 2:
        interior[1:-1, 1:-1] = (
            mask[1:-1, 1:-1]
            & mask[:-2, 1:-1]
            & mask[2:, 1:-1]
            & mask[1:-1, :-2]
            & mask[1:-1, 2:]
        )
    # Border pixels with all in-bounds 4-neighbors True cannot be strictly closer to another mask.
    if h >= 2 and w >= 2:
        interior[0, 1:-1] = mask[0, 1:-1] & mask[1, 1:-1] & mask[0, :-2] & mask[0, 2:]
        interior[-1, 1:-1] = mask[-1, 1:-1] & mask[-2, 1:-1] & mask[-1, :-2] & mask[-1, 2:]
        interior[1:-1, 0] = mask[1:-1, 0] & mask[1:-1, 1] & mask[:-2, 0] & mask[2:, 0]
        interior[1:-1, -1] = mask[1:-1, -1] & mask[1:-1, -2] & mask[:-2, -1] & mask[2:, -1]
        interior[0, 0] = mask[0, 0] & mask[1, 0] & mask[0, 1]
        interior[0, -1] = mask[0, -1] & mask[1, -1] & mask[0, -2]
        interior[-1, 0] = mask[-1, 0] & mask[-2, 0] & mask[-1, 1]
        interior[-1, -1] = mask[-1, -1] & mask[-2, -1] & mask[-1, -2]
    return np.argwhere(mask & ~interior).astype(np.float64)


def _min_euclidean_gap(ink_a: np.ndarray, ink_b: np.ndarray, chunk: int = 512) -> float:
    coords_a = _boundary_coords(ink_a)
    coords_b = _boundary_coords(ink_b)
    if coords_a.shape[0] == 0 or coords_b.shape[0] == 0:
        return float("inf")
    best_d2 = np.inf
    for i in range(0, coords_a.shape[0], chunk):
        ca = coords_a[i : i + chunk]
        for j in range(0, coords_b.shape[0], chunk):
            cb = coords_b[j : j + chunk]
            diff = ca[:, None, :] - cb[None, :, :]
            d2 = float(np.min(np.sum(diff * diff, axis=-1)))
            if d2 < best_d2:
                best_d2 = d2
    return float(np.sqrt(best_d2))


def ink_contacts(
    mask_a: np.ndarray,
    mask_b: np.ndarray,
    threshold: float = 0.0,
    pad_px: int = 0,
) -> dict[str, object]:
    """Verify pixel-level ink collision and Euclidean clearance between two masks.

    Returns dict with keys:
      - overlap_px: colliding pixels after optional Euclidean pad_px dilation
      - raw_overlap_px: strict unpadded colliding pixels (ink_a & ink_b)
      - min_gap_px: exact Euclidean distance in pixels (0.0 if raw overlap, inf if either empty)
      - bbox: (y0, x0, y1, x1) exclusive bounding box of overlap region, or None
      - pass: True iff overlap_px == 0
    """
    if threshold < 0.0 or not np.isfinite(threshold):
        raise ValueError(f"threshold must be finite and >= 0, got {threshold}")
    if isinstance(pad_px, bool) or not isinstance(pad_px, int) or pad_px < 0:
        raise ValueError(f"pad_px must be a non-negative int, got {pad_px}")

    ink_a = _validate_mask_bool(mask_a, "mask_a", threshold)
    ink_b = _validate_mask_bool(mask_b, "mask_b", threshold)
    if ink_a.shape != ink_b.shape:
        raise ValueError(f"mask_a and mask_b shapes must match, got {ink_a.shape} and {ink_b.shape}")

    raw_overlap = ink_a & ink_b
    raw_overlap_px = int(np.count_nonzero(raw_overlap))
    if pad_px > 0:
        overlap = _dilate_disk(ink_a, pad_px) & ink_b
        overlap_px = int(np.count_nonzero(overlap))
    else:
        overlap = raw_overlap
        overlap_px = raw_overlap_px

    if overlap_px > 0:
        ys, xs = np.nonzero(overlap)
        bbox: tuple[int, int, int, int] | None = (
            int(ys.min()),
            int(xs.min()),
            int(ys.max()) + 1,
            int(xs.max()) + 1,
        )
    else:
        bbox = None

    if raw_overlap_px > 0:
        min_gap = 0.0
    elif not np.any(ink_a) or not np.any(ink_b):
        min_gap = float("inf")
    else:
        min_gap = _min_euclidean_gap(ink_a, ink_b)

    return {
        "overlap_px": overlap_px,
        "raw_overlap_px": raw_overlap_px,
        "min_gap_px": min_gap,
        "bbox": bbox,
        "pass": overlap_px == 0,
    }


def pixel_pass(
    mask_a: np.ndarray,
    mask_b: np.ndarray,
    threshold: float = 0.0,
    pad_px: int = 0,
) -> bool:
    """Return True iff mask_a and mask_b have 0 px collision under threshold and pad_px."""
    return bool(ink_contacts(mask_a, mask_b, threshold=threshold, pad_px=pad_px)["pass"])
