#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Pure-CPU, commercial-free compositing and transition FX operators (0 MiB VRAM).

Clean-room NumPy / OpenCV / SciPy implementation of 8 deterministic operators:
  1. coarse_resolution_cut   - origin-locked 2^k mosaic step with single swap at t=0.42
  2. signed_distance_front   - exact L2 EDT smoothstep cover + triangular brand-ink rim
  3. bowed_seam_split        - bowed seam phase + rolled lip compression via subpixel remap
  4. staggered_band_wipe     - multi-strip staggered wipe with parabolic 2*u*(1-u) motion blur
  5. morton_ink_transfer     - 16-bit Morton Z-order stratified ink transfer + Gaussian splat
  6. shutter_rack_focus      - cubic (1-t)^3 defocus + up to 17 shutter subframe translations
  7. shutter_passing_stamp   - tight-ROI premultiplied stamp + Nyquist pre-blur + up to 23 warps
  8. linear_contact_spill    - 3-lobe linear RGB Gaussian scatter with soft-knee roll-off

All spatial blending and resampling run in premultiplied linear float32 with
IEC 61966-2-1 LUT bridges (256->f32 decode, 65536->u8 encode, 0 round-trip error).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import functools
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Callable, Iterable, Sequence, TypeVar

import cv2
import numpy as np
from scipy.ndimage import distance_transform_edt

# Enforce single-threaded OpenCV per worker so pool concurrency stays bounded.
cv2.setNumThreads(1)

MAX_POOL_THREADS = 7
_T = TypeVar("_T")
_R = TypeVar("_R")


def _build_srgb_to_linear_lut() -> np.ndarray:
    """IEC 61966-2-1 256-entry sRGB u8 -> linear float32 decode LUT."""
    s = np.arange(256, dtype=np.float64) / 255.0
    lin = np.where(s <= 0.04045, s / 12.92, ((s + 0.055) / 1.055) ** 2.4)
    return lin.astype(np.float32)


def _build_linear_to_srgb_lut() -> np.ndarray:
    """IEC 61966-2-1 65536-entry linear [0,1] -> sRGB u8 encode LUT."""
    lin = np.arange(65536, dtype=np.float64) / 65535.0
    srgb = np.where(
        lin <= 0.0031308,
        lin * 12.92,
        1.055 * (np.maximum(lin, 0.0) ** (1.0 / 2.4)) - 0.055,
    )
    return np.clip(np.rint(srgb * 255.0), 0, 255).astype(np.uint8)


SRGB_TO_LINEAR_LUT: np.ndarray = _build_srgb_to_linear_lut()
LINEAR_TO_SRGB_LUT: np.ndarray = _build_linear_to_srgb_lut()

TRANSITION_OPS: tuple[str, ...] = (
    "coarse_resolution_cut",
    "signed_distance_front",
    "bowed_seam_split",
    "staggered_band_wipe",
    "morton_ink_transfer",
    "shutter_rack_focus",
)
ALL_OPS: tuple[str, ...] = (
    *TRANSITION_OPS,
    "shutter_passing_stamp",
    "linear_contact_spill",
)


def srgb_u8_to_linear_f32(arr_u8: np.ndarray) -> np.ndarray:
    """Decode sRGB uint8 values to linear float32 via the 256-entry LUT."""
    arr = np.asarray(arr_u8)
    if arr.dtype != np.uint8:
        raise ValueError(f"Expected uint8 sRGB array, got dtype={arr.dtype}")
    return SRGB_TO_LINEAR_LUT[arr]


def linear_f32_to_srgb_u8(arr_f32: np.ndarray) -> np.ndarray:
    """Encode linear float32 values in [0, 1] to sRGB uint8 via the 65536-entry LUT."""
    arr = np.asarray(arr_f32, dtype=np.float32)
    if not np.all(np.isfinite(arr)):
        raise ValueError("Non-finite value encountered during linear->sRGB encode")
    idx = np.rint(np.clip(arr, 0.0, 1.0) * 65535.0).astype(np.int32)
    return LINEAR_TO_SRGB_LUT[idx]


def validate_premul_u8(rgba: np.ndarray, *, expect_premul: bool = True) -> np.ndarray:
    """Validate 4-channel uint8 RGBA frame and reject RGB > A when expect_premul=True."""
    arr = np.asarray(rgba)
    if arr.dtype != np.uint8 or arr.ndim != 3 or arr.shape[2] != 4:
        raise ValueError(f"Expected (H, W, 4) uint8 RGBA image, got shape={arr.shape}, dtype={arr.dtype}")
    if expect_premul and np.any(arr[..., :3] > arr[..., 3:4]):
        raise ValueError("Expected premultiplied RGBA input, found pixel(s) with RGB > A")
    return arr


def straight_to_premul_u8(rgba: np.ndarray) -> np.ndarray:
    """Convert straight-alpha (H, W, 4) uint8 RGBA to premultiplied uint8 RGBA."""
    arr = validate_premul_u8(rgba, expect_premul=False)
    rgb = arr[..., :3].astype(np.uint16)
    alpha = arr[..., 3:4].astype(np.uint16)
    pm_rgb = ((rgb * alpha) + 127) // 255
    out = np.empty_like(arr)
    out[..., :3] = pm_rgb.astype(np.uint8)
    out[..., 3] = arr[..., 3]
    return out


def premul_to_straight_u8(rgba: np.ndarray, *, expect_premul: bool = True) -> np.ndarray:
    """Convert premultiplied (H, W, 4) uint8 RGBA to straight-alpha uint8 RGBA."""
    arr = validate_premul_u8(rgba, expect_premul=expect_premul)
    rgb = arr[..., :3].astype(np.float32)
    alpha = arr[..., 3:4].astype(np.float32)
    out = np.zeros_like(arr)
    nz = alpha[..., 0] > 0.0
    if np.any(nz):
        unpm = np.rint(rgb[nz] * (255.0 / alpha[nz]))
        out[..., :3][nz] = np.clip(unpm, 0.0, 255.0).astype(np.uint8)
    out[..., 3] = arr[..., 3]
    return out


def _validate_plate(plate: np.ndarray, *, name: str = "plate", expect_premul: bool = False) -> np.ndarray:
    arr = np.asarray(plate)
    if arr.dtype != np.uint8 or arr.ndim != 3 or arr.shape[2] not in (3, 4):
        raise ValueError(f"{name}: expected (H, W, 3|4) uint8 array, got shape={arr.shape}, dtype={arr.dtype}")
    if arr.shape[0] < 1 or arr.shape[1] < 1:
        raise ValueError(f"{name}: empty spatial dimensions {arr.shape[:2]}")
    if expect_premul and arr.shape[2] == 4:
        validate_premul_u8(arr, expect_premul=True)
    return arr


def _validate_pair_and_t(
    a: np.ndarray,
    b: np.ndarray,
    t: float,
    *,
    expect_premul: bool = False,
) -> tuple[np.ndarray, np.ndarray, float]:
    a_arr = _validate_plate(a, name="a", expect_premul=expect_premul)
    b_arr = _validate_plate(b, name="b", expect_premul=expect_premul)
    if a_arr.shape != b_arr.shape:
        raise ValueError(f"Plate shape mismatch: a={a_arr.shape} vs b={b_arr.shape}")
    tf = float(t)
    if not math.isfinite(tf):
        raise ValueError(f"Non-finite transition progress t={t!r}")
    return a_arr, b_arr, tf


def _to_premul_linear_f32(plate: np.ndarray, *, expect_premul: bool) -> np.ndarray:
    """Bridge uint8 RGB or RGBA (straight or premul) to premultiplied linear float32 RGBA."""
    h, w, c = plate.shape
    out = np.empty((h, w, 4), dtype=np.float32)
    if c == 3:
        out[..., :3] = srgb_u8_to_linear_f32(plate)
        out[..., 3] = 1.0
        return out
    straight = premul_to_straight_u8(plate, expect_premul=True) if expect_premul else plate
    alpha = straight[..., 3:4].astype(np.float32) * (1.0 / 255.0)
    rgb_lin = srgb_u8_to_linear_f32(straight[..., :3])
    out[..., :3] = rgb_lin * alpha
    out[..., 3:4] = alpha
    return out


def _from_premul_linear_f32(
    pm_f32: np.ndarray,
    *,
    channels: int,
    output_premul: bool,
) -> np.ndarray:
    """Bridge premultiplied linear float32 RGBA back to uint8 RGB or RGBA."""
    if not np.all(np.isfinite(pm_f32)):
        raise ValueError("Non-finite value produced by compositing operator")
    alpha = np.clip(pm_f32[..., 3:4], 0.0, 1.0)
    rgb_pm = np.clip(pm_f32[..., :3], 0.0, 1.0)
    if channels == 3:
        return linear_f32_to_srgb_u8(rgb_pm)
    rgb_lin = np.zeros_like(rgb_pm)
    nz = alpha[..., 0] > 1e-6
    if np.any(nz):
        rgb_lin[nz] = np.clip(rgb_pm[nz] / alpha[nz], 0.0, 1.0)
    out_straight = np.empty(pm_f32.shape, dtype=np.uint8)
    out_straight[..., :3] = linear_f32_to_srgb_u8(rgb_lin)
    out_straight[..., 3] = np.clip(np.rint(alpha[..., 0] * 255.0), 0, 255).astype(np.uint8)
    if output_premul:
        return straight_to_premul_u8(out_straight)
    return out_straight


def _clamp_premul_f32(pm: np.ndarray) -> np.ndarray:
    """Clamp alpha to [0, 1] and premultiplied RGB to [0, alpha] to avoid fringe clipping."""
    out = np.empty_like(pm, dtype=np.float32)
    a = np.clip(pm[..., 3:4], 0.0, 1.0)
    out[..., :3] = np.clip(pm[..., :3], 0.0, a)
    out[..., 3:4] = a
    return out


def _smoothstep(edge0: float | np.ndarray, edge1: float | np.ndarray, x: float | np.ndarray) -> np.ndarray:
    denom = np.where(np.abs(np.asarray(edge1) - np.asarray(edge0)) < 1e-12, 1e-12, edge1 - edge0)
    u = np.clip((x - edge0) / denom, 0.0, 1.0)
    return (u * u * (3.0 - 2.0 * u)).astype(np.float32)


def _ensure_worker_single_thread(fn: Callable[[_T], _R], item: _T) -> _R:
    cv2.setNumThreads(1)
    return fn(item)


def render_frames_parallel(
    fn: Callable[[_T], _R],
    items: Sequence[_T] | Iterable[_T],
    *,
    max_workers: int = 4,
) -> list[_R]:
    """Run CPU frame jobs in a bounded pool (<= 7 threads) with cv2.setNumThreads(1) per worker."""
    workers = int(max_workers)
    if workers < 1 or workers > MAX_POOL_THREADS:
        raise ValueError(f"max_workers must be in [1, {MAX_POOL_THREADS}], got {max_workers}")
    item_list = list(items)
    cv2.setNumThreads(1)
    if workers == 1 or len(item_list) <= 1:
        return [fn(item) for item in item_list]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(lambda x: _ensure_worker_single_thread(fn, x), item_list))


def _origin_locked_mosaic(pm: np.ndarray, block: int, cx: float, cy: float) -> np.ndarray:
    """Compute an origin-locked dyadic block-average mosaic in premultiplied linear float32."""
    if block <= 1:
        return pm
    h, w, c = pm.shape
    cx_i = int(math.floor(cx))
    cy_i = int(math.floor(cy))
    pad_l = (-cx_i) % block
    pad_t = (-cy_i) % block
    pad_r = (-(pad_l + w)) % block
    pad_b = (-(pad_t + h)) % block

    padded = np.pad(pm, ((pad_t, pad_b), (pad_l, pad_r), (0, 0)), mode="constant", constant_values=0.0)
    valid = np.pad(
        np.ones((h, w, 1), dtype=np.float32),
        ((pad_t, pad_b), (pad_l, pad_r), (0, 0)),
        mode="constant",
        constant_values=0.0,
    )
    ph, pw, _ = padded.shape
    gy = ph // block
    gx = pw // block
    sums = padded.reshape(gy, block, gx, block, c).sum(axis=(1, 3))
    cnts = np.maximum(valid.reshape(gy, block, gx, block, 1).sum(axis=(1, 3)), 1.0)
    means = sums / cnts
    expanded = np.repeat(np.repeat(means, block, axis=0), block, axis=1)
    return expanded[pad_t : pad_t + h, pad_l : pad_l + w].astype(np.float32, copy=False)


def coarse_resolution_cut(
    a: np.ndarray,
    b: np.ndarray,
    t: float,
    *,
    cx: float | None = None,
    cy: float | None = None,
    max_octave: int = 6,
    swap_t: float = 0.42,
    expect_premul: bool = False,
) -> np.ndarray:
    """Origin-locked (cx, cy) 2^k mosaic step, adjacent-octave smoothstep, single swap at t=0.42."""
    a_arr, b_arr, tf = _validate_pair_and_t(a, b, t, expect_premul=expect_premul)
    if tf <= 0.0:
        return a_arr.copy()
    if tf >= 1.0:
        return b_arr.copy()
    if not (0.0 < swap_t < 1.0):
        raise ValueError(f"swap_t must be strictly in (0, 1), got {swap_t}")

    h, w, c = a_arr.shape
    ox = (w * 0.5) if cx is None else float(cx)
    oy = (h * 0.5) if cy is None else float(cy)
    cap_oct = max(1, int(math.floor(math.log2(max(2, min(h, w))))))
    n_oct = max(1, min(int(max_octave), cap_oct))

    if tf < swap_t:
        plate_pm = _to_premul_linear_f32(a_arr, expect_premul=expect_premul)
        phase = tf / swap_t
    else:
        plate_pm = _to_premul_linear_f32(b_arr, expect_premul=expect_premul)
        phase = (1.0 - tf) / (1.0 - swap_t)

    u = float(np.clip(phase, 0.0, 1.0)) * n_oct
    k0 = min(int(math.floor(u)), n_oct)
    k1 = min(k0 + 1, n_oct)
    frac = float(_smoothstep(0.0, 1.0, u - k0))

    m0 = _origin_locked_mosaic(plate_pm, 1 << k0, ox, oy)
    if k1 == k0 or frac <= 0.0:
        out_pm = m0
    else:
        m1 = _origin_locked_mosaic(plate_pm, 1 << k1, ox, oy)
        out_pm = m0 * (1.0 - frac) + m1 * frac

    return _from_premul_linear_f32(_clamp_premul_f32(out_pm), channels=c, output_premul=expect_premul)


def signed_distance_front(
    a: np.ndarray,
    b: np.ndarray,
    t: float,
    *,
    seed_mask: np.ndarray | None = None,
    seed_xy: tuple[float, float] | None = None,
    ink_rgb: tuple[int, int, int] = (0, 212, 255),
    width: float = 0.055,
    expect_premul: bool = False,
) -> np.ndarray:
    """Exact L2 EDT wavefront wipe with smoothstep cover and triangular brand-ink rim."""
    a_arr, b_arr, tf = _validate_pair_and_t(a, b, t, expect_premul=expect_premul)
    if tf <= 0.0:
        return a_arr.copy()
    if tf >= 1.0:
        return b_arr.copy()
    w_rim = float(width)
    if not (math.isfinite(w_rim) and w_rim > 0.0):
        raise ValueError(f"width must be > 0, got {width}")

    h, w, c = a_arr.shape
    if seed_mask is None:
        sx = (w * 0.5) if seed_xy is None else float(seed_xy[0])
        sy = (h * 0.5) if seed_xy is None else float(seed_xy[1])
        yy, xx = np.ogrid[:h, :w]
        r0 = max(1.0, 0.02 * min(h, w))
        seed_bool = ((xx - sx) ** 2 + (yy - sy) ** 2) <= (r0 * r0)
        if not np.any(seed_bool):
            cy_i = max(0, min(h - 1, int(round(sy))))
            cx_i = max(0, min(w - 1, int(round(sx))))
            seed_bool[cy_i, cx_i] = True
    else:
        sm = np.asarray(seed_mask)
        if sm.shape != (h, w):
            raise ValueError(f"seed_mask shape {sm.shape} must match frame {(h, w)}")
        seed_bool = sm.astype(bool)
        if not np.any(seed_bool):
            raise ValueError("seed_mask must contain at least one foreground pixel")

    dist = distance_transform_edt(~seed_bool).astype(np.float32)
    d_max = float(dist.max())
    d_norm = dist / d_max if d_max > 1e-6 else np.zeros_like(dist)

    front = -w_rim + tf * (1.0 + 2.0 * w_rim)
    cover = 1.0 - _smoothstep(front - w_rim, front + w_rim, d_norm)
    rim = np.maximum(0.0, 1.0 - np.abs(d_norm - front) / w_rim).astype(np.float32)

    a_pm = _to_premul_linear_f32(a_arr, expect_premul=expect_premul)
    b_pm = _to_premul_linear_f32(b_arr, expect_premul=expect_premul)
    base = a_pm * (1.0 - cover[..., None]) + b_pm * cover[..., None]

    ink_u8 = np.clip(np.asarray(ink_rgb, dtype=np.int32), 0, 255).astype(np.uint8)
    if ink_u8.shape != (3,):
        raise ValueError(f"ink_rgb must have 3 elements, got {ink_u8.shape}")
    ink_lin = SRGB_TO_LINEAR_LUT[ink_u8].reshape(1, 1, 3)

    rim_a = rim * base[..., 3]
    out_pm = np.empty_like(base)
    out_pm[..., :3] = base[..., :3] * (1.0 - rim[..., None]) + ink_lin * rim_a[..., None]
    out_pm[..., 3] = base[..., 3]

    return _from_premul_linear_f32(_clamp_premul_f32(out_pm), channels=c, output_premul=expect_premul)


def bowed_seam_split(
    a: np.ndarray,
    b: np.ndarray,
    t: float,
    *,
    beta: float = 0.35,
    lip_frac: float = 0.16,
    axis: str = "vertical",
    expect_premul: bool = False,
) -> np.ndarray:
    """Bowed seam t + beta*t*(1-t)*(1-2*v^2) with rolled lip compression within 0.16*W."""
    a_arr, b_arr, tf = _validate_pair_and_t(a, b, t, expect_premul=expect_premul)
    if tf <= 0.0:
        return a_arr.copy()
    if tf >= 1.0:
        return b_arr.copy()
    if axis not in ("vertical", "horizontal"):
        raise ValueError(f"axis must be 'vertical' or 'horizontal', got {axis!r}")

    h, w, c = a_arr.shape
    a_pm = _to_premul_linear_f32(a_arr, expect_premul=expect_premul)
    b_pm = _to_premul_linear_f32(b_arr, expect_premul=expect_premul)

    if axis == "horizontal":
        a_pm = np.swapaxes(a_pm, 0, 1).copy()
        b_pm = np.swapaxes(b_pm, 0, 1).copy()
        h, w = w, h

    y = np.arange(h, dtype=np.float32)
    x = np.arange(w, dtype=np.float32)[None, :]
    v = (2.0 * (y + 0.5) / float(h)) - 1.0
    phase = np.clip(tf + float(beta) * tf * (1.0 - tf) * (1.0 - 2.0 * v * v), 0.0, 1.0).astype(np.float32)
    seam_x = (phase * float(w))[:, None]

    dx = x - seam_x
    dist = np.abs(dx)
    lip_w = max(1.0, float(lip_frac) * float(w))
    q = np.clip(dist / lip_w, 0.0, 1.0)
    roll = 0.80 * math.sin(math.pi * tf)
    # C1-monotonic rolled lip compression: slope = 1 + roll at seam, slope = 1 at lip edge.
    d_src = lip_w * (q + roll * q * (1.0 - q) * (1.0 - q))

    map_y = np.broadcast_to(y[:, None], (h, w)).astype(np.float32)
    map_x_b = np.where(dist < lip_w, seam_x - d_src, np.broadcast_to(x, (h, w))).astype(np.float32)
    map_x_a = np.where(dist < lip_w, seam_x + d_src, np.broadcast_to(x, (h, w))).astype(np.float32)

    warped_a = cv2.remap(a_pm, map_x_a, map_y, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    warped_b = cv2.remap(b_pm, map_x_b, map_y, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)

    lip_shade = (1.0 - 0.18 * ((1.0 - q) ** 2) * math.sin(math.pi * tf)).astype(np.float32)
    warped_a[..., :3] *= lip_shade[..., None]
    warped_b[..., :3] *= lip_shade[..., None]

    b_cov = 1.0 - _smoothstep(-0.75, 0.75, dx)
    out_pm = warped_a * (1.0 - b_cov[..., None]) + warped_b * b_cov[..., None]
    if axis == "horizontal":
        out_pm = np.swapaxes(out_pm, 0, 1)

    return _from_premul_linear_f32(_clamp_premul_f32(out_pm), channels=c, output_premul=expect_premul)


def staggered_band_wipe(
    a: np.ndarray,
    b: np.ndarray,
    t: float,
    *,
    bands: int = 7,
    direction: str = "horizontal",
    stagger: float = 0.45,
    max_blur_px: float = 24.0,
    expect_premul: bool = False,
) -> np.ndarray:
    """Multi-strip interior cuts with staggered delay and parabolic 2*u*(1-u) motion blur."""
    a_arr, b_arr, tf = _validate_pair_and_t(a, b, t, expect_premul=expect_premul)
    if tf <= 0.0:
        return a_arr.copy()
    if tf >= 1.0:
        return b_arr.copy()
    if direction not in ("horizontal", "vertical"):
        raise ValueError(f"direction must be 'horizontal' or 'vertical', got {direction!r}")
    stag = float(stagger)
    if not (0.0 <= stag < 0.95):
        raise ValueError(f"stagger must be in [0, 0.95), got {stagger}")

    h, w, c = a_arr.shape
    a_pm = _to_premul_linear_f32(a_arr, expect_premul=expect_premul)
    b_pm = _to_premul_linear_f32(b_arr, expect_premul=expect_premul)

    if direction == "vertical":
        a_pm = np.swapaxes(a_pm, 0, 1).copy()
        b_pm = np.swapaxes(b_pm, 0, 1).copy()
        h, w = w, h

    n_bands = max(1, min(int(bands), h))
    edges = np.linspace(0, h, n_bands + 1, dtype=np.int32)
    span = 1.0 - stag
    xs = np.arange(w, dtype=np.float32)[None, :]
    out_pm = np.empty_like(a_pm)

    for i in range(n_bands):
        y0 = int(edges[i])
        y1 = int(edges[i + 1])
        if y1 <= y0:
            continue
        delay = (i / float(max(n_bands - 1, 1))) * stag
        u = float(np.clip((tf - delay) / span, 0.0, 1.0))
        strip_a = a_pm[y0:y1]
        strip_b = b_pm[y0:y1]
        if u <= 0.0:
            out_pm[y0:y1] = strip_a
            continue
        if u >= 1.0:
            out_pm[y0:y1] = strip_b
            continue

        cut_x = u * float(w)
        sh = y1 - y0
        m_a = np.array([[1.0, 0.0, cut_x], [0.0, 1.0, 0.0]], dtype=np.float32)
        m_b = np.array([[1.0, 0.0, cut_x - float(w)], [0.0, 1.0, 0.0]], dtype=np.float32)
        wa = cv2.warpAffine(strip_a, m_a, (w, sh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        wb = cv2.warpAffine(strip_b, m_b, (w, sh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        cov = 1.0 - _smoothstep(cut_x - 0.75, cut_x + 0.75, xs)
        strip = wa * (1.0 - cov[..., None]) + wb * cov[..., None]

        blur_weight = 2.0 * u * (1.0 - u)
        radius = int(round(blur_weight * float(max_blur_px)))
        if radius > 0:
            ksize = 1 + 2 * radius
            strip = cv2.blur(strip, (ksize, 1), borderType=cv2.BORDER_REPLICATE)
        out_pm[y0:y1] = strip

    if direction == "vertical":
        out_pm = np.swapaxes(out_pm, 0, 1)

    return _from_premul_linear_f32(_clamp_premul_f32(out_pm), channels=c, output_premul=expect_premul)


def morton_encode_16bit(x8: np.ndarray, y8: np.ndarray) -> np.ndarray:
    """Interleave 8-bit x and y coordinates into 16-bit 2D Morton Z-order codes."""
    def _spread(v: np.ndarray) -> np.ndarray:
        z = np.asarray(v, dtype=np.uint32) & 0xFF
        z = (z | (z << 4)) & 0x0F0F
        z = (z | (z << 2)) & 0x3333
        z = (z | (z << 1)) & 0x5555
        return z

    return (_spread(x8) | (_spread(y8) << 1)).astype(np.uint16)


@functools.lru_cache(maxsize=8)
def _morton_particle_plan(w: int, h: int, particles: int, seed: int) -> tuple[np.ndarray, ...]:
    """Build deterministic 16-bit Morton Z-order stratified source/destination sample coordinates."""
    n = max(1, int(particles))
    side = max(2, min(256, int(math.ceil(math.sqrt(n * 4.0)))))
    gx, gy = np.meshgrid(
        np.linspace(0, 255, side, dtype=np.uint32),
        np.linspace(0, 255, side, dtype=np.uint32),
    )
    gx_f = gx.ravel()
    gy_f = gy.ravel()
    codes = morton_encode_16bit(gx_f, gy_f)
    order = np.argsort(codes, kind="mergesort")
    gx_s = gx_f[order]
    gy_s = gy_f[order]

    total = len(order)
    rng = np.random.default_rng(int(seed))
    edges = np.linspace(0, total, n + 1, dtype=np.int64)
    picks = np.empty(n, dtype=np.int64)
    for i in range(n):
        lo = int(edges[i])
        hi = int(edges[i + 1])
        if hi <= lo:
            picks[i] = min(lo, total - 1)
        else:
            picks[i] = int(rng.integers(lo, hi))

    sx = (gx_s[picks].astype(np.float32) / 255.0) * float(max(w - 1, 0))
    sy = (gy_s[picks].astype(np.float32) / 255.0) * float(max(h - 1, 0))

    # Deterministic Morton-preserving destination shift for coherent ink travel.
    perm = np.roll(np.arange(n, dtype=np.int64), max(1, n // 7))
    jitter = rng.integers(0, 3, size=n)
    dst_idx = np.clip((np.arange(n) + (perm // 5) + jitter) % n, 0, n - 1)
    dx = sx[dst_idx].copy()
    dy = sy[dst_idx].copy()

    ranks = np.linspace(0.0, 1.0, n, dtype=np.float32)
    rng.shuffle(ranks)
    sgn = np.where(rng.random(n) < 0.5, -1.0, 1.0).astype(np.float32)
    return sx, sy, dx, dy, ranks, sgn


def _bilinear_sample(img: np.ndarray, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
    """Vectorized bilinear sample of (H, W, C) float32 image at float coordinates (xs, ys)."""
    h, w, _ = img.shape
    x0 = np.clip(np.floor(xs).astype(np.int32), 0, w - 1)
    y0 = np.clip(np.floor(ys).astype(np.int32), 0, h - 1)
    x1 = np.clip(x0 + 1, 0, w - 1)
    y1 = np.clip(y0 + 1, 0, h - 1)
    fx = (xs - x0)[..., None].astype(np.float32)
    fy = (ys - y0)[..., None].astype(np.float32)
    top = img[y0, x0] * (1.0 - fx) + img[y0, x1] * fx
    bot = img[y1, x0] * (1.0 - fx) + img[y1, x1] * fx
    return top * (1.0 - fy) + bot * fy


def morton_ink_transfer(
    a: np.ndarray,
    b: np.ndarray,
    t: float,
    *,
    particles: int = 2800,
    seed: int = 42,
    arc_height: float = 0.22,
    crossfade: float = 0.19,
    expect_premul: bool = False,
) -> np.ndarray:
    """16-bit Morton Z-order stratified ink transfer, parabolic arc 4*u*(1-u), Gaussian splat."""
    a_arr, b_arr, tf = _validate_pair_and_t(a, b, t, expect_premul=expect_premul)
    if tf <= 0.0:
        return a_arr.copy()
    if tf >= 1.0:
        return b_arr.copy()
    xfade = float(crossfade)
    if not (0.0 < xfade < 0.5):
        raise ValueError(f"crossfade must be strictly in (0, 0.5), got {crossfade}")
    n_particles = max(1, int(particles))

    h, w, c = a_arr.shape
    a_pm = _to_premul_linear_f32(a_arr, expect_premul=expect_premul)
    b_pm = _to_premul_linear_f32(b_arr, expect_premul=expect_premul)

    sx, sy, dx, dy, ranks, sgn = _morton_particle_plan(w, h, n_particles, int(seed))
    col_a = _bilinear_sample(a_pm, sx, sy)
    col_b = _bilinear_sample(b_pm, dx, dy)

    dur = 0.52
    delay = ranks * (1.0 - dur)
    u = np.clip((tf - delay) / dur, 0.0, 1.0).astype(np.float32)

    chord_x = dx - sx
    chord_y = dy - sy
    chord_len = np.maximum(np.hypot(chord_x, chord_y), 1e-4)
    nx = -chord_y / chord_len
    ny = chord_x / chord_len
    arc = 4.0 * u * (1.0 - u)
    amp = float(arc_height) * float(min(h, w))

    px = np.clip(sx + chord_x * u + nx * sgn * arc * amp, 0.0, float(w - 1))
    py = np.clip(sy + chord_y * u + ny * sgn * arc * amp, 0.0, float(h - 1))
    p_col = col_a * (1.0 - u[:, None]) + col_b * u[:, None]

    # Bilinear accumulation onto pixel lattice, followed by isotropic Gaussian splat kernel.
    splat_sum = np.zeros((h, w, 4), dtype=np.float32)
    w_sum = np.zeros((h, w), dtype=np.float32)
    x0 = np.clip(np.floor(px).astype(np.int32), 0, w - 1)
    y0 = np.clip(np.floor(py).astype(np.int32), 0, h - 1)
    x1 = np.clip(x0 + 1, 0, w - 1)
    y1 = np.clip(y0 + 1, 0, h - 1)
    fx = (px - x0).astype(np.float32)
    fy = (py - y0).astype(np.float32)

    corners = (
        (y0, x0, (1.0 - fx) * (1.0 - fy)),
        (y0, x1, fx * (1.0 - fy)),
        (y1, x0, (1.0 - fx) * fy),
        (y1, x1, fx * fy),
    )
    for cy_i, cx_i, wt in corners:
        np.add.at(splat_sum, (cy_i, cx_i), p_col * wt[:, None])
        np.add.at(w_sum, (cy_i, cx_i), wt)

    sigma = max(0.85, 0.012 * float(min(h, w)))
    splat_sum = cv2.GaussianBlur(splat_sum, (0, 0), sigmaX=sigma, borderType=cv2.BORDER_CONSTANT)
    w_sum = cv2.GaussianBlur(w_sum, (0, 0), sigmaX=sigma, borderType=cv2.BORDER_CONSTANT)

    density_gain = max(1.0, (float(h * w) / float(n_particles)) * 0.45)
    ink_cov = np.clip(w_sum * density_gain, 0.0, 1.0)
    safe_w = np.maximum(w_sum, 1e-6)
    ink_pm = np.where(w_sum[..., None] > 1e-6, splat_sum / safe_w[..., None], 0.0)
    ink_pm = _clamp_premul_f32(ink_pm) * ink_cov[..., None]

    # Ground plate transitions subtly underneath the ink particles with 0.19 endpoint crossfades.
    bg_mix = float(_smoothstep(xfade, 1.0 - xfade, tf))
    bg = a_pm * (1.0 - bg_mix) + b_pm * bg_mix
    mid_field = ink_pm + bg * (1.0 - ink_pm[..., 3:4])

    w_a = float(1.0 - _smoothstep(0.0, xfade, tf))
    w_b = float(_smoothstep(1.0 - xfade, 1.0, tf))
    mid_w = max(0.0, 1.0 - w_a - w_b)
    norm = max(w_a + w_b + mid_w, 1e-6)
    out_pm = (a_pm * w_a + mid_field * mid_w + b_pm * w_b) / norm

    return _from_premul_linear_f32(_clamp_premul_f32(out_pm), channels=c, output_premul=expect_premul)


def shutter_rack_focus(
    a: np.ndarray,
    b: np.ndarray,
    t: float,
    *,
    theta: float = 0.45,
    max_subframes: int = 17,
    max_blur_sigma: float = 12.0,
    shift_px: float = 18.0,
    expect_premul: bool = False,
) -> np.ndarray:
    """Cubic (1-t)^3 defocus with up to 17 subframe shutter translations (theta=0.45)."""
    a_arr, b_arr, tf = _validate_pair_and_t(a, b, t, expect_premul=expect_premul)
    if tf <= 0.0:
        return a_arr.copy()
    if tf >= 1.0:
        return b_arr.copy()
    th = float(theta)
    if not (0.0 <= th <= 1.0):
        raise ValueError(f"theta must be in [0, 1], got {theta}")
    n_sub = max(1, min(17, int(max_subframes)))
    if th == 0.0:
        n_sub = 1

    h, w, c = a_arr.shape
    a_pm = _to_premul_linear_f32(a_arr, expect_premul=expect_premul)
    b_pm = _to_premul_linear_f32(b_arr, expect_premul=expect_premul)

    sigma_a = max(0.0, float(max_blur_sigma) * (tf ** 3))
    sigma_b = max(0.0, float(max_blur_sigma) * ((1.0 - tf) ** 3))
    a_def = cv2.GaussianBlur(a_pm, (0, 0), sigmaX=sigma_a, borderType=cv2.BORDER_REPLICATE) if sigma_a > 0.05 else a_pm
    b_def = cv2.GaussianBlur(b_pm, (0, 0), sigmaX=sigma_b, borderType=cv2.BORDER_REPLICATE) if sigma_b > 0.05 else b_pm

    dt = 1.0 / 24.0
    env = 4.0 * tf * (1.0 - tf)
    accum = np.zeros_like(a_pm)
    inv_n = 1.0 / float(n_sub)
    for s in range(n_sub):
        frac = ((s + 0.5) / float(n_sub)) - 0.5
        ts = float(np.clip(tf + frac * th * dt, 0.0, 1.0))
        mix = float(_smoothstep(0.0, 1.0, ts))
        frame = a_def * (1.0 - mix) + b_def * mix
        tx = float(frac * th * float(shift_px) * env)
        if abs(tx) > 1e-4:
            mat = np.array([[1.0, 0.0, tx], [0.0, 1.0, 0.0]], dtype=np.float32)
            frame = cv2.warpAffine(frame, mat, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        accum += frame * inv_n

    return _from_premul_linear_f32(_clamp_premul_f32(accum), channels=c, output_premul=expect_premul)


def compute_nyquist_sigma(scale: float, *, threshold: float = 0.72, k: float = 0.45) -> float:
    """Compute Nyquist pre-blur sigma = 0.45 * sqrt(s^-2 - 1) when s < 0.72."""
    s = float(scale)
    if s >= threshold:
        return 0.0
    s_safe = max(s, 1e-3)
    return float(k * math.sqrt(max(0.0, (1.0 / (s_safe * s_safe)) - 1.0)))


def shutter_passing_stamp(
    bg: np.ndarray,
    card: np.ndarray,
    t: float,
    *,
    theta: float = 0.40,
    max_subframes: int = 23,
    nyquist_threshold: float = 0.72,
    nyquist_k: float = 0.45,
    expect_premul: bool = False,
) -> np.ndarray:
    """Tight-ROI premultiplied card projection, Nyquist pre-blur, up to 23 shutter warps (theta=0.40)."""
    bg_arr = _validate_plate(bg, name="bg", expect_premul=expect_premul)
    card_arr = _validate_plate(card, name="card", expect_premul=expect_premul)
    tf = float(t)
    if not math.isfinite(tf):
        raise ValueError(f"Non-finite transition progress t={t!r}")
    if tf <= 0.0 or tf >= 1.0:
        return bg_arr.copy()
    th = float(theta)
    if not (0.0 <= th <= 1.0):
        raise ValueError(f"theta must be in [0, 1], got {theta}")
    n_sub = max(1, min(23, int(max_subframes)))
    if th == 0.0:
        n_sub = 1

    bh, bw, bc = bg_arr.shape
    ch, cw, _ = card_arr.shape
    bg_pm = _to_premul_linear_f32(bg_arr, expect_premul=expect_premul)
    card_pm = _to_premul_linear_f32(card_arr, expect_premul=expect_premul)

    s_fit = min((0.68 * bw) / float(cw), (0.68 * bh) / float(ch))
    dt = 1.0 / 24.0
    corners = np.array(
        [[0.0, 0.0, 1.0], [float(cw), 0.0, 1.0], [float(cw), float(ch), 1.0], [0.0, float(ch), 1.0]],
        dtype=np.float32,
    )

    blur_cache: dict[int, np.ndarray] = {}
    sub_warps: list[tuple[int, int, int, int, np.ndarray]] = []
    ux0, uy0, ux1, uy1 = bw, bh, 0, 0

    for s_idx in range(n_sub):
        frac = ((s_idx + 0.5) / float(n_sub)) - 0.5
        ts = float(np.clip(tf + frac * th * dt, 0.0, 1.0))
        cx = (-0.35 + 1.70 * ts) * float(bw)
        cy = (0.50 - 0.04 * math.sin(math.pi * ts)) * float(bh)
        scale = max(1e-3, s_fit * (0.45 + 0.55 * math.sin(math.pi * ts)))
        angle_rad = math.radians(14.0 * (0.5 - ts))
        ca = math.cos(angle_rad) * scale
        sa = math.sin(angle_rad) * scale

        mat = np.array(
            [
                [ca, -sa, cx - 0.5 * (ca * cw - sa * ch)],
                [sa, ca, cy - 0.5 * (sa * cw + ca * ch)],
            ],
            dtype=np.float32,
        )
        dst_pts = corners @ mat.T
        rx0 = max(0, int(math.floor(float(dst_pts[:, 0].min()))) - 2)
        ry0 = max(0, int(math.floor(float(dst_pts[:, 1].min()))) - 2)
        rx1 = min(bw, int(math.ceil(float(dst_pts[:, 0].max()))) + 2)
        ry1 = min(bh, int(math.ceil(float(dst_pts[:, 1].max()))) + 2)
        if rx1 <= rx0 or ry1 <= ry0:
            continue

        sigma = min(12.0, compute_nyquist_sigma(scale, threshold=nyquist_threshold, k=nyquist_k))
        if sigma > 0.05:
            qkey = int(round(sigma * 10.0))
            if qkey not in blur_cache:
                blur_cache[qkey] = cv2.GaussianBlur(
                    card_pm, (0, 0), sigmaX=qkey * 0.1, borderType=cv2.BORDER_CONSTANT
                )
            src_card = blur_cache[qkey]
        else:
            src_card = card_pm

        m_roi = mat.copy()
        m_roi[0, 2] -= float(rx0)
        m_roi[1, 2] -= float(ry0)
        warped = cv2.warpAffine(
            src_card,
            m_roi,
            (rx1 - rx0, ry1 - ry0),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(0.0, 0.0, 0.0, 0.0),
        )
        sub_warps.append((rx0, ry0, rx1, ry1, warped))
        ux0 = min(ux0, rx0)
        uy0 = min(uy0, ry0)
        ux1 = max(ux1, rx1)
        uy1 = max(uy1, ry1)

    if not sub_warps:
        return bg_arr.copy()

    inv_n = 1.0 / float(n_sub)
    stamp_roi = np.zeros((uy1 - uy0, ux1 - ux0, 4), dtype=np.float32)
    for rx0, ry0, rx1, ry1, warped in sub_warps:
        stamp_roi[ry0 - uy0 : ry1 - uy0, rx0 - ux0 : rx1 - ux0] += warped * inv_n

    stamp_roi = _clamp_premul_f32(stamp_roi)
    bg_roi = bg_pm[uy0:uy1, ux0:ux1]
    inv_a = 1.0 - stamp_roi[..., 3:4]
    out_pm = bg_pm.copy()
    out_pm[uy0:uy1, ux0:ux1, :3] = stamp_roi[..., :3] + bg_roi[..., :3] * inv_a
    out_pm[uy0:uy1, ux0:ux1, 3:4] = stamp_roi[..., 3:4] + bg_roi[..., 3:4] * inv_a

    return _from_premul_linear_f32(_clamp_premul_f32(out_pm), channels=bc, output_premul=expect_premul)


def linear_contact_spill(
    bg: np.ndarray,
    fg: np.ndarray | None = None,
    *,
    radius: float = 18.0,
    gain: float = 0.85,
    strength: float = 1.0,
    composite_fg: bool = True,
    expect_premul: bool = False,
) -> np.ndarray:
    """3-lobe linear Gaussian scatter 0.40*G(0.12r)+0.36*G(0.38r)+0.24*G(r) with soft-knee roll-off."""
    bg_arr = _validate_plate(bg, name="bg", expect_premul=expect_premul)
    fg_arr = None if fg is None else _validate_plate(fg, name="fg", expect_premul=expect_premul)
    if fg_arr is not None and fg_arr.shape[:2] != bg_arr.shape[:2]:
        raise ValueError(f"bg/fg spatial mismatch: {bg_arr.shape[:2]} vs {fg_arr.shape[:2]}")

    r = float(radius)
    g = float(gain)
    t_str = float(strength)
    if not (math.isfinite(r) and math.isfinite(g) and math.isfinite(t_str)):
        raise ValueError("radius, gain, and strength must be finite")
    if r < 0.0 or g < 0.0 or t_str < 0.0:
        raise ValueError("radius, gain, and strength must be non-negative")
    if r <= 1e-6 or g == 0.0 or t_str == 0.0:
        return bg_arr.copy()

    bc = bg_arr.shape[2]
    bg_pm = _to_premul_linear_f32(bg_arr, expect_premul=expect_premul)
    fg_pm = None if fg_arr is None else _to_premul_linear_f32(fg_arr, expect_premul=expect_premul)
    emitter = bg_pm[..., :3] if fg_pm is None else fg_pm[..., :3]

    l0 = cv2.GaussianBlur(emitter, (0, 0), sigmaX=max(1e-3, 0.12 * r), borderType=cv2.BORDER_REPLICATE)
    l1 = cv2.GaussianBlur(emitter, (0, 0), sigmaX=max(1e-3, 0.38 * r), borderType=cv2.BORDER_REPLICATE)
    l2 = cv2.GaussianBlur(emitter, (0, 0), sigmaX=max(1e-3, r), borderType=cv2.BORDER_REPLICATE)
    scatter = np.maximum(0.40 * l0 + 0.36 * l1 + 0.24 * l2, 0.0)

    b_lin = bg_pm[..., :3]
    b_alpha = bg_pm[..., 3:4]
    spilled_rgb = b_lin + (1.0 - b_lin) * (1.0 - np.exp(-g * t_str * scatter))
    # Preserve premultiplied RGB <= A invariant on transparent backgrounds.
    out_pm = np.empty_like(bg_pm)
    out_pm[..., :3] = np.clip(spilled_rgb, 0.0, 1.0) * b_alpha
    out_pm[..., 3:4] = b_alpha

    if fg_pm is not None and composite_fg and fg_arr.shape[2] == 4:
        inv_fa = 1.0 - fg_pm[..., 3:4]
        out_pm[..., :3] = fg_pm[..., :3] + out_pm[..., :3] * inv_fa
        out_pm[..., 3:4] = fg_pm[..., 3:4] + out_pm[..., 3:4] * inv_fa

    return _from_premul_linear_f32(_clamp_premul_f32(out_pm), channels=bc, output_premul=expect_premul)


def render_op(
    fx_name: str,
    a: np.ndarray,
    b: np.ndarray,
    t: float,
    *,
    expect_premul: bool = False,
) -> np.ndarray:
    """Uniform dispatcher across all 8 pure-CPU FX operators."""
    if fx_name == "coarse_resolution_cut":
        return coarse_resolution_cut(a, b, t, expect_premul=expect_premul)
    if fx_name == "signed_distance_front":
        return signed_distance_front(a, b, t, expect_premul=expect_premul)
    if fx_name == "bowed_seam_split":
        return bowed_seam_split(a, b, t, expect_premul=expect_premul)
    if fx_name == "staggered_band_wipe":
        return staggered_band_wipe(a, b, t, expect_premul=expect_premul)
    if fx_name == "morton_ink_transfer":
        return morton_ink_transfer(a, b, t, expect_premul=expect_premul)
    if fx_name == "shutter_rack_focus":
        return shutter_rack_focus(a, b, t, expect_premul=expect_premul)
    if fx_name == "shutter_passing_stamp":
        return shutter_passing_stamp(a, b, t, expect_premul=expect_premul)
    if fx_name == "linear_contact_spill":
        return linear_contact_spill(a, b, strength=max(0.0, float(t)), expect_premul=expect_premul)
    raise ValueError(f"Unknown FX operator: {fx_name!r}. Valid: {', '.join(ALL_OPS)}")


def _make_synthetic_plates(width: int = 320, height: int = 180) -> tuple[np.ndarray, np.ndarray]:
    """Build deterministic high-contrast RGB test plates (zero external assets)."""
    y, x = np.mgrid[0:height, 0:width].astype(np.float32)
    xn = x / float(max(width - 1, 1))
    yn = y / float(max(height - 1, 1))

    a = np.zeros((height, width, 3), dtype=np.uint8)
    a[..., 0] = np.clip(np.rint(18 + 80 * yn), 0, 255).astype(np.uint8)
    a[..., 1] = np.clip(np.rint(36 + 110 * (1.0 - xn)), 0, 255).astype(np.uint8)
    a[..., 2] = np.clip(np.rint(88 + 145 * xn), 0, 255).astype(np.uint8)
    checker = (((x // 20).astype(np.int32) + (y // 20).astype(np.int32)) % 2) == 0
    a[checker] = np.clip(a[checker].astype(np.int32) + 28, 0, 255).astype(np.uint8)
    cv2.circle(a, (width // 3, height // 2), max(8, min(width, height) // 5), (255, 190, 40), -1)

    b = np.zeros((height, width, 3), dtype=np.uint8)
    b[..., 0] = np.clip(np.rint(180 * (1.0 - yn) + 40), 0, 255).astype(np.uint8)
    b[..., 1] = np.clip(np.rint(40 + 170 * xn), 0, 255).astype(np.uint8)
    b[..., 2] = np.clip(np.rint(110 + 90 * yn), 0, 255).astype(np.uint8)
    cv2.rectangle(b, (width // 5, height // 5), (4 * width // 5, 4 * height // 5), (15, 220, 240), 4)
    cv2.circle(b, (2 * width // 3, height // 2), max(8, min(width, height) // 6), (255, 70, 120), -1)
    return a, b


def _make_synthetic_card(width: int = 240, height: int = 140) -> np.ndarray:
    """Build deterministic straight-alpha RGBA stamp card."""
    card = np.zeros((height, width, 4), dtype=np.uint8)
    cv2.rectangle(card, (10, 10), (width - 11, height - 11), (18, 28, 52, 245), -1)
    cv2.rectangle(card, (10, 10), (width - 11, height - 11), (0, 212, 255, 255), 5)
    cv2.putText(card, "FX", (width // 4, int(height * 0.68)), cv2.FONT_HERSHEY_SIMPLEX, 2.0, (255, 255, 255, 255), 4)
    return card


def _infer_fx_name(cli_fx: str | None, out_path: Path | None, *, default: str) -> str:
    if cli_fx:
        if cli_fx == "all" or cli_fx in ALL_OPS:
            return cli_fx
        raise ValueError(f"Unknown --fx {cli_fx!r}. Valid: all, {', '.join(ALL_OPS)}")
    if out_path is not None and out_path.stem in ALL_OPS:
        return out_path.stem
    return default


def _save_rgb_png(path: Path, rgb: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    if not cv2.imwrite(str(path), bgr):
        raise RuntimeError(f"Failed to write image: {path}")


def run_self_test() -> dict[str, object]:
    """Run deterministic internal checks covering LUTs, alpha guards, threads, and all 8 ops."""
    lut_err = 0
    for u in range(256):
        rt = int(linear_f32_to_srgb_u8(srgb_u8_to_linear_f32(np.uint8(u))))
        lut_err = max(lut_err, abs(rt - u))
    if lut_err != 0:
        raise AssertionError(f"sRGB/linear LUT round-trip error {lut_err} != 0")

    straight = np.array([[[255, 128, 64, 128]]], dtype=np.uint8)
    pm = straight_to_premul_u8(straight)
    if np.any(pm[..., :3] > pm[..., 3:4]):
        raise AssertionError("straight_to_premul_u8 violated RGB <= A")
    rejected = False
    try:
        premul_to_straight_u8(straight, expect_premul=True)
    except ValueError:
        rejected = True
    if not rejected:
        raise AssertionError("premul_to_straight_u8 failed to reject straight RGBA input")

    if cv2.getNumThreads() != 1:
        raise AssertionError(f"Expected cv2.getNumThreads() == 1, got {cv2.getNumThreads()}")

    a, b = _make_synthetic_plates(96, 54)
    card = _make_synthetic_card(72, 42)
    digests: dict[str, str] = {}
    for fx in ALL_OPS:
        b_in = card if fx == "shutter_passing_stamp" else b
        f0 = render_op(fx, a, b_in, 0.0)
        f1 = render_op(fx, a, b_in, 1.0)
        if not np.array_equal(f0, a):
            raise AssertionError(f"{fx}: t=0 did not match input A exactly")
        if fx in TRANSITION_OPS and not np.array_equal(f1, b):
            raise AssertionError(f"{fx}: t=1 did not match input B exactly")
        if fx == "shutter_passing_stamp" and not np.array_equal(f1, a):
            raise AssertionError(f"{fx}: t=1 did not return background A exactly")
        mid_a = render_op(fx, a, b_in, 0.45)
        mid_b = render_op(fx, a, b_in, 0.45)
        if not np.array_equal(mid_a, mid_b):
            raise AssertionError(f"{fx}: non-deterministic output at t=0.45")
        if mid_a.shape != a.shape or mid_a.dtype != np.uint8:
            raise AssertionError(f"{fx}: shape/dtype drift {mid_a.shape} {mid_a.dtype}")
        digests[fx] = hashlib.sha256(mid_a.tobytes()).hexdigest()[:16]

    return {
        "ok": True,
        "cv2_threads": cv2.getNumThreads(),
        "lut_max_err": lut_err,
        "premul_reject_ok": rejected,
        "ops_verified": list(ALL_OPS),
        "mid_sha256_prefix": digests,
    }


def render_contact_sheet(fx_choice: str, out_path: Path, *, width: int = 240, height: int = 135) -> None:
    """Render proof contact sheet PNG for one operator or all 8 operators."""
    a, b = _make_synthetic_plates(width, height)
    card = _make_synthetic_card(int(width * 0.72), int(height * 0.72))
    ops = ALL_OPS if fx_choice == "all" else (fx_choice,)
    ts = (0.0, 0.2, 0.42, 0.5, 0.78, 1.0)
    rows: list[np.ndarray] = []
    for fx in ops:
        b_in = card if fx == "shutter_passing_stamp" else b
        tiles = render_frames_parallel(lambda t_val, name=fx, rhs=b_in: render_op(name, a, rhs, t_val), ts, max_workers=4)
        labeled: list[np.ndarray] = []
        for t_val, tile in zip(ts, tiles):
            tcopy = tile.copy()
            cv2.putText(
                tcopy,
                f"{fx[:12]} t={t_val:.2f}",
                (6, 18),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (255, 255, 255),
                2,
            )
            cv2.putText(
                tcopy,
                f"{fx[:12]} t={t_val:.2f}",
                (6, 18),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.45,
                (15, 20, 30),
                1,
            )
            labeled.append(tcopy)
        rows.append(np.concatenate(labeled, axis=1))
    sheet = np.concatenate(rows, axis=0)
    _save_rgb_png(out_path, sheet)


def render_preview_mp4(
    fx_name: str,
    out_path: Path,
    *,
    width: int = 320,
    height: int = 180,
    frames: int = 24,
    fps: int = 24,
    timeout_s: float = 120.0,
) -> None:
    """Render CPU-only MP4 preview via guarded FFmpeg (nice -n 10, -nostdin, threads sum <= 7)."""
    if fx_name == "all":
        raise ValueError("--preview requires a single operator name, not 'all'")
    if frames < 2 or width < 16 or height < 16 or (width % 2) or (height % 2):
        raise ValueError("Preview requires even width/height >= 16 and frames >= 2")
    a, b = _make_synthetic_plates(width, height)
    card = _make_synthetic_card(int(width * 0.72), int(height * 0.72))
    b_in = card if fx_name == "shutter_passing_stamp" else b
    ts = [i / float(frames - 1) for i in range(frames)]
    rendered = render_frames_parallel(lambda t_val: render_op(fx_name, a, b_in, t_val), ts, max_workers=4)
    raw_bytes = b"".join(np.ascontiguousarray(frame, dtype=np.uint8).tobytes() for frame in rendered)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    nice_prefix = ["nice", "-n", "10"] if shutil.which("nice") else []
    cmd = [
        *nice_prefix,
        "ffmpeg",
        "-nostdin",
        "-v",
        "error",
        "-y",
        "-threads",
        "2",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        str(int(fps)),
        "-i",
        "-",
        "-frames:v",
        str(int(frames)),
        "-threads",
        "4",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        str(out_path),
    ]
    subprocess.run(cmd, input=raw_bytes, check=True, timeout=timeout_s)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pure-CPU ChaosCut compositing and transition FX operators.")
    parser.add_argument("--fx", default=None, help=f"Operator name or 'all'. Valid: {', '.join(ALL_OPS)}")
    parser.add_argument("--self-test", action="store_true", help="Run deterministic self-tests and exit.")
    parser.add_argument("--proof-frame", type=int, default=None, help="Render single proof frame index N.")
    parser.add_argument("--total-frames", type=int, default=25, help="Total frames for --proof-frame normalization.")
    parser.add_argument("--out", default=None, help="Optional output PNG path for --proof-frame.")
    parser.add_argument("--sheet", default=None, help="Write contact sheet PNG (e.g. morton_ink_transfer.png).")
    parser.add_argument("--preview", default=None, help="Write MP4 preview (e.g. bowed_seam_split.mp4).")
    parser.add_argument("--width", type=int, default=320, help="Synthetic frame width.")
    parser.add_argument("--height", type=int, default=180, help="Synthetic frame height.")
    parser.add_argument("--frames", type=int, default=24, help="Preview frame count.")
    parser.add_argument("--fps", type=int, default=24, help="Preview FPS.")
    args = parser.parse_args(argv)

    if args.self_test:
        result = run_self_test()
        print(json.dumps(result, sort_keys=True))
        return 0

    if args.proof_frame is not None:
        fx_name = _infer_fx_name(args.fx, Path(args.out) if args.out else None, default="morton_ink_transfer")
        if fx_name == "all":
            raise ValueError("--proof-frame requires a single operator name")
        denom = max(1, int(args.total_frames) - 1)
        t_val = max(0.0, min(1.0, float(args.proof_frame) / float(denom)))
        a, b = _make_synthetic_plates(args.width, args.height)
        b_in = _make_synthetic_card(int(args.width * 0.72), int(args.height * 0.72)) if fx_name == "shutter_passing_stamp" else b
        frame = render_op(fx_name, a, b_in, t_val)
        if args.out:
            _save_rgb_png(Path(args.out), frame)
        print(
            json.dumps(
                {
                    "fx": fx_name,
                    "proof_frame": int(args.proof_frame),
                    "t": round(t_val, 6),
                    "shape": list(frame.shape),
                    "mean_rgb": [round(float(frame[..., k].mean()), 3) for k in range(3)],
                    "sha256": hashlib.sha256(frame.tobytes()).hexdigest(),
                },
                sort_keys=True,
            )
        )
        return 0

    if args.sheet:
        out_path = Path(args.sheet)
        fx_choice = _infer_fx_name(args.fx, out_path, default="all")
        render_contact_sheet(fx_choice, out_path)
        print(json.dumps({"sheet": str(out_path), "fx": fx_choice}, sort_keys=True))
        return 0

    if args.preview:
        out_path = Path(args.preview)
        fx_name = _infer_fx_name(args.fx, out_path, default="morton_ink_transfer")
        render_preview_mp4(
            fx_name,
            out_path,
            width=args.width,
            height=args.height,
            frames=args.frames,
            fps=args.fps,
        )
        print(json.dumps({"preview": str(out_path), "fx": fx_name}, sort_keys=True))
        return 0

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
