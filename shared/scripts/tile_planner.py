#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room CPU tile planner, detail-scale estimator, and drift-corrected Hann blender.

Pure NumPy + Pillow helpers (0 MiB VRAM) for:
- Real-detail scale detection via Lanczos3 round-trip BT.709 luma RMS (`detail_scale`).
- Multi-pass upscale factor planning capped at `MAX_PASSES = 3` (`select_passes`).
- Uniform fixed-shape tiled inference planning and stitching (`plan_uniform`, `stitch_uniform`).
- Quarter-overlap Hann windowing with edge replication and 64-px coarse low-frequency
  color-drift subtraction (`plan_windows`, `pad_edges`, `blend_hann_drift_corrected`).
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import NamedTuple, Sequence

import numpy as np
from PIL import Image

MAX_PASSES: int = 3
_MAX_SINGLE_PASS_SCALE: float = 4.0
_BT709_WEIGHTS = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
_SMOOTH_3X3 = np.array(
    [
        [1.0, 2.0, 1.0],
        [2.0, 4.0, 2.0],
        [1.0, 2.0, 1.0],
    ],
    dtype=np.float32,
) / 16.0


@dataclass(frozen=True)
class UniformTile:
    """Single tile descriptor with fixed window bounds and assigned core bounds."""

    row: int
    col: int
    wx0: int
    wy0: int
    wx1: int
    wy1: int
    cx0: int
    cy0: int
    cx1: int
    cy1: int

    @property
    def win_w(self) -> int:
        return self.wx1 - self.wx0

    @property
    def win_h(self) -> int:
        return self.wy1 - self.wy0

    @property
    def core_w(self) -> int:
        return self.cx1 - self.cx0

    @property
    def core_h(self) -> int:
        return self.cy1 - self.cy0


@dataclass(frozen=True)
class UniformPlan:
    """Complete uniform-window tile plan covering `[0, height) x [0, width)`."""

    width: int
    height: int
    win_w: int
    win_h: int
    max_core: int
    halo: int
    blends: bool
    overlap: int
    tiles: tuple[UniformTile, ...]


class TileWindow(NamedTuple):
    """Input-space window coordinates `(x0, y0, x1, y1)` for overlapping tiling."""

    x0: int
    y0: int
    x1: int
    y1: int


def _require_pos_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive int, got {value!r}")
    return value


def _require_nonneg_int(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative int, got {value!r}")
    return value


def _validate_image_array(img: object, name: str = "img") -> np.ndarray:
    arr = np.asarray(img)
    if arr.ndim not in (2, 3):
        raise ValueError(f"{name} must be 2D (H, W) or 3D (H, W, C), got shape {arr.shape}")
    if arr.shape[0] < 1 or arr.shape[1] < 1:
        raise ValueError(f"{name} spatial dimensions must be positive, got shape {arr.shape}")
    if arr.ndim == 3 and arr.shape[2] < 1:
        raise ValueError(f"{name} channel count must be positive, got shape {arr.shape}")
    if np.issubdtype(arr.dtype, np.complexfloating) or arr.dtype == object:
        raise ValueError(f"{name} has unsupported dtype {arr.dtype}")
    if np.issubdtype(arr.dtype, np.floating) and not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} contains non-finite values")
    return arr


def _to_float32_unit(arr: np.ndarray) -> np.ndarray:
    if arr.dtype == np.uint8:
        return arr.astype(np.float32) / 255.0
    if arr.dtype == np.uint16:
        return arr.astype(np.float32) / 65535.0
    if np.issubdtype(arr.dtype, np.integer):
        info = np.iinfo(arr.dtype)
        span = float(info.max) if info.max > 0 else 1.0
        return arr.astype(np.float32) / span
    return arr.astype(np.float32, copy=False)


def _resize_lanczos3_plane(plane: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    src = np.ascontiguousarray(plane, dtype=np.float32)
    if src.shape == (out_h, out_w):
        return src.copy()
    pil_in = Image.fromarray(src, mode="F")
    pil_out = pil_in.resize((out_w, out_h), Image.Resampling.LANCZOS)
    return np.asarray(pil_out, dtype=np.float32).copy()


def _resize_lanczos3_hwc(img: np.ndarray, out_h: int, out_w: int) -> np.ndarray:
    h, w, c = img.shape
    if h == out_h and w == out_w:
        return img.astype(np.float32, copy=True)
    out = np.empty((out_h, out_w, c), dtype=np.float32)
    for ch in range(c):
        out[:, :, ch] = _resize_lanczos3_plane(img[:, :, ch], out_h, out_w)
    return out


def _bt709_luma_float32(arr: np.ndarray) -> np.ndarray:
    unit = _to_float32_unit(arr)
    if unit.ndim == 2:
        return unit
    if unit.shape[2] == 1:
        return unit[:, :, 0]
    if unit.shape[2] in (3, 4):
        return (
            unit[:, :, 0] * _BT709_WEIGHTS[0]
            + unit[:, :, 1] * _BT709_WEIGHTS[1]
            + unit[:, :, 2] * _BT709_WEIGHTS[2]
        ).astype(np.float32, copy=False)
    raise ValueError(f"Expected 1, 3, or 4 channels for BT.709 luma, got {unit.shape[2]}")


def detail_scale(
    img: np.ndarray,
    *,
    allow_shrink: bool = True,
    is_face_asset: bool = False,
    is_generative_model: bool = False,
    min_edge: int = 64,
    crop_size: int = 1024,
    rms_limit: float = 1.5 / 255.0,
) -> int:
    """Estimate the largest integer shrink factor k in (4, 3, 2) preserving real detail.

    Uses a center crop up to `crop_size x crop_size`, converts to BT.709 float32 luma,
    and runs a `1/k` then `k` Lanczos3 round-trip. Always returns `1` when shrinking is
    disallowed, for face assets, for generative models, or when `min(h, w) < min_edge`.
    """
    arr = _validate_image_array(img, "img")
    if arr.ndim == 3 and arr.shape[2] not in (1, 3, 4):
        raise ValueError(f"img must have 1, 3, or 4 channels, got shape {arr.shape}")
    min_edge_i = _require_pos_int(min_edge, "min_edge")
    crop_size_i = _require_pos_int(crop_size, "crop_size")
    if isinstance(rms_limit, bool) or not isinstance(rms_limit, (int, float)) or not math.isfinite(rms_limit) or rms_limit < 0.0:
        raise ValueError(f"rms_limit must be a finite non-negative number, got {rms_limit!r}")

    h, w = arr.shape[:2]
    if not allow_shrink or is_face_asset or is_generative_model or min(h, w) < min_edge_i:
        return 1

    ch = min(h, crop_size_i)
    cw = min(w, crop_size_i)
    y0 = (h - ch) // 2
    x0 = (w - cw) // 2
    luma = _bt709_luma_float32(arr[y0 : y0 + ch, x0 : x0 + cw])

    for k in (4, 3, 2):
        dh = round(ch / k)
        dw = round(cw / k)
        if dh < 1 or dw < 1:
            continue
        down = _resize_lanczos3_plane(luma, dh, dw)
        up = _resize_lanczos3_plane(down, ch, cw)
        diff = up.astype(np.float64) - luma.astype(np.float64)
        rms = math.sqrt(float(np.mean(diff * diff)))
        if rms <= rms_limit:
            return k
    return 1


def select_passes(
    in_size: int | tuple[int, int],
    target_scale: float,
    max_passes: int = MAX_PASSES,
) -> list[float]:
    """Return ordered per-pass upscale factors (each <= 4.0), capped at `max_passes`."""
    if isinstance(in_size, tuple):
        if len(in_size) != 2:
            raise ValueError(f"in_size tuple must have length 2, got {in_size!r}")
        _require_pos_int(in_size[0], "in_size[0]")
        _require_pos_int(in_size[1], "in_size[1]")
    else:
        _require_pos_int(in_size, "in_size")

    max_p = _require_pos_int(max_passes, "max_passes")
    if isinstance(target_scale, bool) or not isinstance(target_scale, (int, float)) or not math.isfinite(target_scale) or target_scale <= 0.0:
        raise ValueError(f"target_scale must be a finite positive number, got {target_scale!r}")

    remaining = float(target_scale)
    if remaining <= 1.0 + 1e-9:
        return []

    passes: list[float] = []
    while remaining > 1.0 + 1e-9 and len(passes) < max_p:
        if remaining <= _MAX_SINGLE_PASS_SCALE + 1e-9:
            passes.append(remaining)
            break
        passes.append(_MAX_SINGLE_PASS_SCALE)
        remaining /= _MAX_SINGLE_PASS_SCALE
    return passes


def _balanced_spans(total: int, count: int) -> list[tuple[int, int]]:
    base, rem = divmod(total, count)
    spans: list[tuple[int, int]] = []
    cursor = 0
    for idx in range(count):
        length = base + (1 if idx < rem else 0)
        spans.append((cursor, cursor + length))
        cursor += length
    return spans


def _window_origin(c0: int, c1: int, total: int, win: int) -> int:
    core = c1 - c0
    ideal = c0 - (win - core) // 2
    return max(0, min(ideal, total - win))


def plan_uniform(
    w: int,
    h: int,
    max_core: int = 512,
    halo: int = 34,
    blends: bool = False,
    overlap: int = 32,
) -> UniformPlan:
    """Plan uniform fixed-shape tiles covering `[0, h) x [0, w)` with zero gaps.

    Balances core sizes across tiles and shifts border windows inward so every GPU tile
    shares identical `(win_h, win_w)` dimensions.
    """
    width = _require_pos_int(w, "w")
    height = _require_pos_int(h, "h")
    max_c = _require_pos_int(max_core, "max_core")
    halo_px = _require_nonneg_int(halo, "halo")
    overlap_px = _require_nonneg_int(overlap, "overlap")
    if blends and overlap_px % 2 != 0:
        raise ValueError(f"overlap must be even when blends=True, got {overlap_px}")

    pad_px = max(halo_px, overlap_px // 2 if blends else 0)
    win_w = min(width, max_c + 2 * pad_px)
    win_h = min(height, max_c + 2 * pad_px)

    nx = math.ceil(width / max_c)
    ny = math.ceil(height / max_c)
    x_spans = _balanced_spans(width, nx)
    y_spans = _balanced_spans(height, ny)

    tiles: list[UniformTile] = []
    for row, (cy0, cy1) in enumerate(y_spans):
        wy0 = _window_origin(cy0, cy1, height, win_h)
        wy1 = wy0 + win_h
        for col, (cx0, cx1) in enumerate(x_spans):
            wx0 = _window_origin(cx0, cx1, width, win_w)
            wx1 = wx0 + win_w
            tiles.append(
                UniformTile(
                    row=row,
                    col=col,
                    wx0=wx0,
                    wy0=wy0,
                    wx1=wx1,
                    wy1=wy1,
                    cx0=cx0,
                    cy0=cy0,
                    cx1=cx1,
                    cy1=cy1,
                )
            )

    return UniformPlan(
        width=width,
        height=height,
        win_w=win_w,
        win_h=win_h,
        max_core=max_c,
        halo=halo_px,
        blends=bool(blends),
        overlap=overlap_px,
        tiles=tuple(tiles),
    )


def _linear_ramp_1d(length: int, half: int, blend_start: bool, blend_end: bool) -> np.ndarray:
    w = np.ones((length,), dtype=np.float64)
    ramp_len = 2 * half
    if ramp_len <= 0:
        return w
    ramp = (np.arange(ramp_len, dtype=np.float64) + 0.5) / float(ramp_len)
    if blend_start:
        w[:ramp_len] = ramp
    if blend_end:
        w[-ramp_len:] = 1.0 - ramp
    return w


def stitch_uniform(
    tile_outputs: Sequence[np.ndarray],
    plan: UniformPlan,
    *,
    blends: bool | None = None,
    overlap: int | None = None,
) -> np.ndarray:
    """Stitch uniform tiles produced from `plan` via exact core copy or linear inner-half ramp."""
    if not plan.tiles:
        raise ValueError("plan contains no tiles")
    if len(tile_outputs) != len(plan.tiles):
        raise ValueError(f"Expected {len(plan.tiles)} tile_outputs, got {len(tile_outputs)}")

    first = _validate_image_array(tile_outputs[0], "tile_outputs[0]")
    oh, ow = first.shape[:2]
    if oh % plan.win_h != 0 or ow % plan.win_w != 0:
        raise ValueError(
            f"tile_outputs[0] shape {(oh, ow)} is not an integer multiple of window {(plan.win_h, plan.win_w)}"
        )
    scale_y = oh // plan.win_h
    scale_x = ow // plan.win_w
    if scale_y != scale_x or scale_y < 1:
        raise ValueError(f"Expected uniform positive integer scale, got y={scale_y}, x={scale_x}")
    scale = scale_y

    tiles_arr: list[np.ndarray] = [first]
    for idx, t in enumerate(tile_outputs[1:], start=1):
        arr = _validate_image_array(t, f"tile_outputs[{idx}]")
        if arr.shape != first.shape:
            raise ValueError(f"tile_outputs[{idx}] shape {arr.shape} != expected {first.shape}")
        tiles_arr.append(arr)

    use_blends = plan.blends if blends is None else bool(blends)
    eff_overlap = plan.overlap if overlap is None else _require_nonneg_int(overlap, "overlap")
    if use_blends and eff_overlap % 2 != 0:
        raise ValueError(f"overlap must be even when blends=True, got {eff_overlap}")

    out_h = plan.height * scale
    out_w = plan.width * scale
    has_channels = first.ndim == 3
    out_shape = (out_h, out_w, first.shape[2]) if has_channels else (out_h, out_w)

    if not use_blends or eff_overlap == 0:
        out = np.empty(out_shape, dtype=first.dtype)
        for tile, arr in zip(plan.tiles, tiles_arr):
            sy0 = (tile.cy0 - tile.wy0) * scale
            sy1 = (tile.cy1 - tile.wy0) * scale
            sx0 = (tile.cx0 - tile.wx0) * scale
            sx1 = (tile.cx1 - tile.wx0) * scale
            out[tile.cy0 * scale : tile.cy1 * scale, tile.cx0 * scale : tile.cx1 * scale] = arr[sy0:sy1, sx0:sx1]
        return out

    base_half = (eff_overlap // 2) * scale
    min_core_h = min(t.core_h for t in plan.tiles) * scale
    min_core_w = min(t.core_w for t in plan.tiles) * scale
    half_y = min(base_half, min_core_h // 2)
    half_x = min(base_half, min_core_w // 2)

    for tile in plan.tiles:
        if tile.cy0 > 0 and (tile.cy0 - tile.wy0) * scale < half_y:
            raise ValueError("overlap exceeds top halo margin")
        if tile.cy1 < plan.height and (tile.wy1 - tile.cy1) * scale < half_y:
            raise ValueError("overlap exceeds bottom halo margin")
        if tile.cx0 > 0 and (tile.cx0 - tile.wx0) * scale < half_x:
            raise ValueError("overlap exceeds left halo margin")
        if tile.cx1 < plan.width and (tile.wx1 - tile.cx1) * scale < half_x:
            raise ValueError("overlap exceeds right halo margin")

    acc = np.zeros(out_shape, dtype=np.float64)
    wsum = np.zeros((out_h, out_w), dtype=np.float64)

    for tile, arr in zip(plan.tiles, tiles_arr):
        b_top = tile.cy0 > 0
        b_bot = tile.cy1 < plan.height
        b_left = tile.cx0 > 0
        b_right = tile.cx1 < plan.width

        ey0 = tile.cy0 * scale - (half_y if b_top else 0)
        ey1 = tile.cy1 * scale + (half_y if b_bot else 0)
        ex0 = tile.cx0 * scale - (half_x if b_left else 0)
        ex1 = tile.cx1 * scale + (half_x if b_right else 0)

        sy0 = ey0 - tile.wy0 * scale
        sy1 = ey1 - tile.wy0 * scale
        sx0 = ex0 - tile.wx0 * scale
        sx1 = ex1 - tile.wx0 * scale

        wy = _linear_ramp_1d(ey1 - ey0, half_y, b_top, b_bot)
        wx = _linear_ramp_1d(ex1 - ex0, half_x, b_left, b_right)
        w2d = wy[:, None] * wx[None, :]
        patch = arr[sy0:sy1, sx0:sx1].astype(np.float64, copy=False)

        if has_channels:
            acc[ey0:ey1, ex0:ex1, :] += patch * w2d[:, :, None]
        else:
            acc[ey0:ey1, ex0:ex1] += patch * w2d
        wsum[ey0:ey1, ex0:ex1] += w2d

    if np.any(wsum <= 0.0):
        raise ValueError("Uniform tile plan left uncovered pixels")

    stitched = acc / (wsum[:, :, None] if has_channels else wsum)
    if np.issubdtype(first.dtype, np.integer):
        info = np.iinfo(first.dtype)
        return np.clip(np.rint(stitched), info.min, info.max).astype(first.dtype)
    return stitched.astype(first.dtype)


def _axis_origins(total: int, side: int, stride: int) -> list[int]:
    if total <= side:
        return [0]
    last = total - side
    origins: list[int] = []
    pos = 0
    while pos < last:
        origins.append(pos)
        pos += stride
    origins.append(last)
    return origins


def plan_windows(w: int, h: int, side: int = 512) -> list[TileWindow]:
    """Plan quarter-overlap (`stride = (3 * side) // 4`) square windows covering `[0, h) x [0, w)`."""
    width = _require_pos_int(w, "w")
    height = _require_pos_int(h, "h")
    side_px = _require_pos_int(side, "side")
    if side_px < 2:
        raise ValueError(f"side must be >= 2 for positive overlap, got {side_px}")
    stride = (3 * side_px) // 4
    if stride < 1 or stride >= side_px:
        raise ValueError(f"Invalid stride {stride} for side {side_px}")

    xs = _axis_origins(width, side_px, stride)
    ys = _axis_origins(height, side_px, stride)
    return [TileWindow(x0, y0, x0 + side_px, y0 + side_px) for y0 in ys for x0 in xs]


def pad_edges(img: np.ndarray, target_h: int, target_w: int) -> np.ndarray:
    """Replicate right and bottom edge pixels up to at least `(target_h, target_w)`."""
    arr = _validate_image_array(img, "img")
    th = _require_pos_int(target_h, "target_h")
    tw = _require_pos_int(target_w, "target_w")

    h, w = arr.shape[:2]
    pad_h = max(0, th - h)
    pad_w = max(0, tw - w)
    if pad_h == 0 and pad_w == 0:
        return arr.copy()
    pad_spec = ((0, pad_h), (0, pad_w)) + ((0, 0),) * (arr.ndim - 2)
    return np.pad(arr, pad_spec, mode="edge")


def _hann_1d(n: int, pin_start: bool, pin_end: bool) -> np.ndarray:
    if n <= 1:
        return np.ones((n,), dtype=np.float64)
    idx = np.arange(n, dtype=np.float64)
    w = 0.5 - 0.5 * np.cos(2.0 * math.pi * idx / float(n))
    half = n // 2
    if pin_start:
        w[:half] = 1.0
    if pin_end:
        w[half:] = 1.0
    return w


def _pool_cells(diff: np.ndarray, cell_size: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    oh, ow, c = diff.shape
    gh = max(1, math.ceil(oh / cell_size))
    gw = max(1, math.ceil(ow / cell_size))

    if oh == gh * cell_size and ow == gw * cell_size:
        coarse = diff.reshape(gh, cell_size, gw, cell_size, c).mean(axis=(1, 3)).astype(np.float32)
        cy = (np.arange(gh, dtype=np.float32) + 0.5) * cell_size - 0.5
        cx = (np.arange(gw, dtype=np.float32) + 0.5) * cell_size - 0.5
        return coarse, cy, cx

    coarse = np.empty((gh, gw, c), dtype=np.float32)
    cy = np.empty((gh,), dtype=np.float32)
    cx = np.empty((gw,), dtype=np.float32)
    for r in range(gh):
        y0 = r * cell_size
        y1 = min(y0 + cell_size, oh)
        cy[r] = 0.5 * (y0 + y1 - 1)
        for col in range(gw):
            x0 = col * cell_size
            x1 = min(x0 + cell_size, ow)
            if r == 0:
                cx[col] = 0.5 * (x0 + x1 - 1)
            coarse[r, col, :] = diff[y0:y1, x0:x1, :].mean(axis=(0, 1))
    return coarse, cy, cx


def _smooth_3x3_reflect(grid: np.ndarray) -> np.ndarray:
    gh, gw, _ = grid.shape
    y_mode = "reflect" if gh >= 2 else "edge"
    x_mode = "reflect" if gw >= 2 else "edge"
    padded = np.pad(grid, ((1, 1), (0, 0), (0, 0)), mode=y_mode)
    padded = np.pad(padded, ((0, 0), (1, 1), (0, 0)), mode=x_mode)
    out = np.zeros_like(grid, dtype=np.float32)
    for dy in range(3):
        for dx in range(3):
            out += _SMOOTH_3X3[dy, dx] * padded[dy : dy + gh, dx : dx + gw, :]
    return out


def _bilinear_interp_weights(length: int, centers: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n = len(centers)
    if n == 1:
        zeros = np.zeros((length,), dtype=np.intp)
        ones = np.ones((length,), dtype=np.float32)
        return zeros, zeros, ones
    coords = np.interp(
        np.arange(length, dtype=np.float32),
        centers,
        np.arange(n, dtype=np.float32),
        left=0.0,
        right=float(n - 1),
    )
    i0 = np.clip(np.floor(coords).astype(np.intp), 0, n - 1)
    i1 = np.clip(i0 + 1, 0, n - 1)
    frac = (coords - i0).astype(np.float32)
    return i0, i1, frac


def _upsample_bilinear(grid: np.ndarray, cy: np.ndarray, cx: np.ndarray, oh: int, ow: int) -> np.ndarray:
    y0, y1, fy = _bilinear_interp_weights(oh, cy)
    x0, x1, fx = _bilinear_interp_weights(ow, cx)
    fy3 = fy[:, None, None]
    fx3 = fx[None, :, None]
    top = grid[y0][:, x0] * (1.0 - fx3) + grid[y0][:, x1] * fx3
    bot = grid[y1][:, x0] * (1.0 - fx3) + grid[y1][:, x1] * fx3
    return (top * (1.0 - fy3) + bot * fy3).astype(np.float32, copy=False)


def _correct_tile_drift(tile_out: np.ndarray, tile_in: np.ndarray, cell_size: int) -> np.ndarray:
    oh, ow, _ = tile_out.shape
    ref = _resize_lanczos3_hwc(tile_in, oh, ow)
    diff = tile_out - ref
    coarse, cy, cx = _pool_cells(diff, cell_size)
    smoothed = _smooth_3x3_reflect(coarse)
    delta_lf = _upsample_bilinear(smoothed, cy, cx, oh, ow)
    return np.clip(tile_out - delta_lf, 0.0, 1.0)


def blend_hann_drift_corrected(
    tile_outputs: Sequence[np.ndarray],
    tile_inputs: Sequence[np.ndarray] | None,
    windows: Sequence[tuple[int, int, int, int]],
    out_shape: tuple[int, ...],
    *,
    cell_size: int = 64,
    correct_drift: bool = True,
) -> np.ndarray:
    """Blend overlapping tiles with outer-pinned 2D Hann weights and optional 64-px drift subtraction.

    When `correct_drift=True`, estimates each tile's coarse low-frequency offset relative to
    `Lanczos3(tile_in)` pooled over `cell_size x cell_size` output-pixel cells, smooths with
    a 3x3 reflect-padded kernel, bilinearly upsamples `delta_lf`, and subtracts before clipping
    to `[0, 1]` and accumulating with Hann weights.
    """
    cs = _require_pos_int(cell_size, "cell_size")
    if len(out_shape) not in (2, 3):
        raise ValueError(f"out_shape must be 2D or 3D, got {out_shape!r}")
    out_h = _require_pos_int(out_shape[0], "out_shape[0]")
    out_w = _require_pos_int(out_shape[1], "out_shape[1]")
    is_2d = len(out_shape) == 2
    out_c = 1 if is_2d else _require_pos_int(out_shape[2], "out_shape[2]")

    if not windows:
        raise ValueError("windows must be non-empty")
    if len(tile_outputs) != len(windows):
        raise ValueError(f"Expected {len(windows)} tile_outputs, got {len(tile_outputs)}")
    if correct_drift:
        if tile_inputs is None or len(tile_inputs) != len(windows):
            raise ValueError("tile_inputs must match windows length when correct_drift=True")

    acc = np.zeros((out_h, out_w, out_c), dtype=np.float64)
    wsum = np.zeros((out_h, out_w), dtype=np.float64)
    ref_scale: tuple[float, float] | None = None

    for idx, win in enumerate(windows):
        if len(win) != 4:
            raise ValueError(f"windows[{idx}] must have 4 ints (x0, y0, x1, y1), got {win!r}")
        x0, y0, x1, y1 = (int(v) for v in win)
        in_w = x1 - x0
        in_h = y1 - y0
        if x0 < 0 or y0 < 0 or in_w < 1 or in_h < 1:
            raise ValueError(f"Invalid window coordinates windows[{idx}]={win!r}")

        raw_out = _validate_image_array(tile_outputs[idx], f"tile_outputs[{idx}]")
        out_f32 = _to_float32_unit(raw_out)
        if out_f32.ndim == 2:
            out_f32 = out_f32[:, :, None]
        if out_f32.shape[2] != out_c:
            raise ValueError(f"tile_outputs[{idx}] channel count {out_f32.shape[2]} != out_shape channels {out_c}")

        oh, ow, _ = out_f32.shape
        scale_y = oh / float(in_h)
        scale_x = ow / float(in_w)
        if ref_scale is None:
            ref_scale = (scale_y, scale_x)
        elif not (math.isclose(scale_y, ref_scale[0], rel_tol=1e-6) and math.isclose(scale_x, ref_scale[1], rel_tol=1e-6)):
            raise ValueError(f"Inconsistent tile scale at index {idx}: {(scale_y, scale_x)} vs {ref_scale}")

        if correct_drift:
            assert tile_inputs is not None
            raw_in = _validate_image_array(tile_inputs[idx], f"tile_inputs[{idx}]")
            in_f32 = _to_float32_unit(raw_in)
            if in_f32.ndim == 2:
                in_f32 = in_f32[:, :, None]
            if in_f32.shape != (in_h, in_w, out_c):
                raise ValueError(
                    f"tile_inputs[{idx}] shape {in_f32.shape} != expected {(in_h, in_w, out_c)}"
                )
            tile_corr = _correct_tile_drift(out_f32, in_f32, cs)
        else:
            tile_corr = out_f32

        dy0 = round(y0 * scale_y)
        dx0 = round(x0 * scale_x)
        dy1 = dy0 + oh
        dx1 = dx0 + ow

        wy = _hann_1d(oh, pin_start=(dy0 == 0), pin_end=(dy1 >= out_h))
        wx = _hann_1d(ow, pin_start=(dx0 == 0), pin_end=(dx1 >= out_w))
        w2d = wy[:, None] * wx[None, :]

        cy0 = max(0, dy0)
        cx0 = max(0, dx0)
        cy1 = min(out_h, dy1)
        cx1 = min(out_w, dx1)
        if cy1 <= cy0 or cx1 <= cx0:
            continue

        ty0 = cy0 - dy0
        tx0 = cx0 - dx0
        ty1 = ty0 + (cy1 - cy0)
        tx1 = tx0 + (cx1 - cx0)

        wt = w2d[ty0:ty1, tx0:tx1]
        acc[cy0:cy1, cx0:cx1, :] += tile_corr[ty0:ty1, tx0:tx1, :].astype(np.float64) * wt[:, :, None]
        wsum[cy0:cy1, cx0:cx1] += wt

    if np.any(wsum <= 0.0):
        raise ValueError("Windows do not cover full out_shape")

    blended = (acc / wsum[:, :, None]).astype(np.float32)
    return blended[:, :, 0] if is_2d else blended
