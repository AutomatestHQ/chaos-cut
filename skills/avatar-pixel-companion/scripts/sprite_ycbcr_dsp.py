"""Pure-CPU YCbCr #FF00FF chroma matte, DP strip cutter, pixel-unfake lattice
detector/resampler, and integer baseline lock for pixel companion sprites.

Clean-room NumPy/Pillow implementation (0 MiB VRAM, zero interpolation).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

# ITU-R BT.601 full-range RGB -> YCbCr conversion constants.
_Y_R, _Y_G, _Y_B = 0.299, 0.587, 0.114
_CB_R, _CB_G, _CB_B = -0.168736, -0.331264, 0.5
_CR_R, _CR_G, _CR_B = 0.5, -0.418688, -0.081312


def _as_uint8_image(image: np.ndarray, *, require_rgba: bool = False) -> np.ndarray:
    arr = np.asarray(image)
    if arr.ndim != 3 or arr.dtype != np.uint8:
        raise ValueError(f"expected uint8 HxWxC array, got shape={arr.shape} dtype={arr.dtype}")
    channels = arr.shape[2]
    if require_rgba and channels != 4:
        raise ValueError(f"expected RGBA HxWx4 array, got {channels} channels")
    if channels not in (3, 4):
        raise ValueError(f"expected 3 or 4 channels, got {channels}")
    return arr


def rgb_to_ycbcr(rgb: np.ndarray) -> np.ndarray:
    """Convert uint8 or float RGB image (..., 3) to float32 YCbCr [0, 255]."""
    arr = np.asarray(rgb, dtype=np.float32)
    if arr.ndim < 1 or arr.shape[-1] != 3:
        raise ValueError(f"expected trailing RGB axis of length 3, got shape={arr.shape}")
    r, g, b = arr[..., 0], arr[..., 1], arr[..., 2]
    y = _Y_R * r + _Y_G * g + _Y_B * b
    cb = 128.0 + _CB_R * r + _CB_G * g + _CB_B * b
    cr = 128.0 + _CR_R * r + _CR_G * g + _CR_B * b
    return np.stack((y, cb, cr), axis=-1)


def _skin_protection_mask(ycbcr: np.ndarray) -> np.ndarray:
    """Standard BT.601 CbCr skin-tone locus protecting warm/neutral skin pixels."""
    y, cb, cr = ycbcr[..., 0], ycbcr[..., 1], ycbcr[..., 2]
    return (y >= 30.0) & (cb >= 77.0) & (cb <= 127.0) & (cr >= 133.0) & (cr <= 173.0)


def ycbcr_chroma_matte(
    image: np.ndarray,
    *,
    key_rgb: tuple[int, int, int] = (255, 0, 255),
    inner_tol: float = 38.0,
    outer_tol: float = 88.0,
    despill_tol: float = 112.0,
    min_key_luma: float = 28.0,
    protect_skin: bool = True,
    binary_alpha: bool = False,
    alpha_threshold: float = 0.5,
) -> np.ndarray:
    """Soft YCbCr CbCr-axis chroma matte and spill suppression for #FF00FF plates.

    Protects skin tones and dark non-magenta outlines; supports binary_alpha=True
    for crisp native pixel-art cutouts. Always returns RGBA uint8.
    """
    arr = _as_uint8_image(image)
    if inner_tol < 0.0 or outer_tol <= inner_tol:
        raise ValueError(f"require 0 <= inner_tol < outer_tol, got {inner_tol}, {outer_tol}")
    if despill_tol < outer_tol:
        raise ValueError(f"require despill_tol >= outer_tol, got {despill_tol} < {outer_tol}")
    if not (0.0 <= alpha_threshold <= 1.0):
        raise ValueError(f"alpha_threshold must be in [0, 1], got {alpha_threshold}")
    if len(key_rgb) != 3 or any(not (0 <= int(c) <= 255) for c in key_rgb):
        raise ValueError(f"key_rgb must be 3 uint8 ints, got {key_rgb}")

    rgb = arr[..., :3].astype(np.float32)
    src_alpha = (
        arr[..., 3].astype(np.float32) / 255.0
        if arr.shape[2] == 4
        else np.ones(arr.shape[:2], dtype=np.float32)
    )
    ycbcr = rgb_to_ycbcr(rgb)
    key_ycbcr = rgb_to_ycbcr(np.asarray(key_rgb, dtype=np.float32))
    dist = np.hypot(ycbcr[..., 1] - key_ycbcr[1], ycbcr[..., 2] - key_ycbcr[2])

    # Smoothstep matte ramp in CbCr chroma distance (luma-independent key axis).
    t = np.clip((dist - inner_tol) / (outer_tol - inner_tol), 0.0, 1.0)
    key_alpha = t * t * (3.0 - 2.0 * t)

    dark_guard = ycbcr[..., 0] < min_key_luma
    protected = dark_guard
    if protect_skin:
        protected = protected | _skin_protection_mask(ycbcr)

    # Protected outlines/skin stay untouched by keying and despill.
    key_alpha = np.where(protected, 1.0, key_alpha)
    alpha = src_alpha * key_alpha

    # Magenta spill suppression on edge and near-key pixels only.
    out_rgb = rgb.copy()
    is_magenta_key = (key_rgb[0] > key_rgb[1] + 64) and (key_rgb[2] > key_rgb[1] + 64)
    spill_zone = (~protected) & (dist < despill_tol) & (key_alpha > 0.0)
    if np.any(spill_zone):
        key_f = np.asarray(key_rgb, dtype=np.float32)
        soft_mask = spill_zone & (key_alpha < 0.999)
        if np.any(soft_mask):
            a_s = np.maximum(key_alpha[soft_mask], 0.15)[:, None]
            unmixed = (out_rgb[soft_mask] - (1.0 - key_alpha[soft_mask])[:, None] * key_f) / a_s
            out_rgb[soft_mask] = np.clip(unmixed, 0.0, 255.0)
        if is_magenta_key:
            # Suppress full magenta excess inside the soft fringe band, tapering across despill_tol.
            taper = np.clip((despill_tol - dist) / max(despill_tol - outer_tol, 1.0), 0.0, 1.0)
            w = np.where(key_alpha < 0.999, 1.0, taper)
            r_c, g_c, b_c = out_rgb[..., 0], out_rgb[..., 1], out_rgb[..., 2]
            excess = np.maximum(0.0, np.minimum(r_c, b_c) - g_c) * w
            apply_mask = spill_zone & (excess > 0.0)
            out_rgb[..., 0] = np.where(apply_mask, r_c - excess, r_c)
            out_rgb[..., 2] = np.where(apply_mask, b_c - excess, b_c)
        else:
            w = np.clip((despill_tol - dist) / max(despill_tol - inner_tol, 1.0), 0.0, 1.0)
            luma = ycbcr[..., 0:1]
            blend = np.where(spill_zone, w, 0.0)[..., None] * 0.5
            out_rgb = out_rgb * (1.0 - blend) + luma * blend

    if binary_alpha:
        out_a = np.where(alpha >= alpha_threshold, 255, 0).astype(np.uint8)
    else:
        out_a = np.rint(np.clip(alpha, 0.0, 1.0) * 255.0).astype(np.uint8)

    # Clear RGB behind fully transparent pixels to stop key bleed under rescaling.
    out_rgb_u8 = np.rint(np.clip(out_rgb, 0.0, 255.0)).astype(np.uint8)
    out_rgb_u8[out_a == 0] = 0
    return np.dstack((out_rgb_u8, out_a))


def column_ink_profile(image_rgba: np.ndarray, *, alpha_threshold: int = 16) -> np.ndarray:
    """Count opaque ink pixels per column for an RGBA sprite sheet."""
    arr = _as_uint8_image(image_rgba, require_rgba=True)
    if not (0 <= alpha_threshold <= 255):
        raise ValueError(f"alpha_threshold must be in [0, 255], got {alpha_threshold}")
    return (arr[..., 3] > alpha_threshold).sum(axis=0).astype(np.int64)


def _gutter_center_distance(ink: np.ndarray) -> np.ndarray:
    """Distance from each column to the nearest non-zero ink column (0 on ink)."""
    w = len(ink)
    dist = np.full(w, w, dtype=np.float64)
    last = -w
    for i in range(w):
        if ink[i] > 0:
            last = i
            dist[i] = 0.0
        elif last >= 0:
            dist[i] = float(i - last)
    last = -1
    for i in range(w - 1, -1, -1):
        if ink[i] > 0:
            last = i
        elif last >= 0:
            d = float(last - i)
            if d < dist[i]:
                dist[i] = d
    return dist


def find_strip_cuts_dp(
    ink_profile: np.ndarray,
    num_frames: int,
    *,
    min_width: int = 1,
    max_width: int | None = None,
    balance_weight: float = 0.05,
    gutter_weight: float = 0.25,
) -> list[tuple[int, int]]:
    """Find optimal horizontal [x0, x1) slices via DP over a column ink profile.

    Cuts strictly prefer minimum-ink columns (zero-ink gutter centers first) and
    use a tiny balance tie-breaker so uneven sprite widths never get sliced.
    """
    ink = np.asarray(ink_profile, dtype=np.float64)
    if ink.ndim != 1 or ink.size == 0:
        raise ValueError("ink_profile must be a non-empty 1D array")
    if num_frames < 1:
        raise ValueError(f"num_frames must be >= 1, got {num_frames}")
    if min_width < 1:
        raise ValueError(f"min_width must be >= 1, got {min_width}")
    w = int(ink.size)
    if w < num_frames * min_width:
        raise ValueError(f"sheet width {w} too small for {num_frames} frames of min_width={min_width}")
    if max_width is not None:
        if max_width < min_width:
            raise ValueError(f"max_width ({max_width}) must be >= min_width ({min_width})")
        if num_frames * max_width < w:
            raise ValueError(f"sheet width {w} exceeds {num_frames} * max_width={max_width}")

    if num_frames == 1:
        return [(0, w)]

    # Anchor active span to first/last inked column so outer margins never form blank frames.
    active = np.flatnonzero(ink > 0)
    if active.size == 0:
        raise ValueError("ink_profile contains no inked columns")
    x_start = int(active[0])
    x_end = int(active[-1]) + 1
    active_w = x_end - x_start
    if active_w < num_frames * min_width:
        raise ValueError(
            f"active ink span {active_w} too small for {num_frames} frames of min_width={min_width}"
        )

    eff_max = max_width if max_width is not None else active_w
    gdist = _gutter_center_distance(ink)
    # Strong ink cost dominates width balance and gutter centering.
    node_cost = ink * 100.0 - gutter_weight * np.minimum(gdist, 16.0)
    expected_w = active_w / float(num_frames)

    def _seg_penalty(seg_w: int) -> float:
        if balance_weight == 0.0:
            return 0.0
        rel = (seg_w - expected_w) / max(expected_w, 1.0)
        return balance_weight * rel * rel

    inf = float("inf")
    dp = np.full((num_frames + 1, active_w + 1), inf, dtype=np.float64)
    prev = np.full((num_frames + 1, active_w + 1), -1, dtype=np.int64)
    dp[0, 0] = 0.0

    for j in range(1, num_frames + 1):
        lo_x = j * min_width
        hi_x = active_w - (num_frames - j) * min_width
        xs = [active_w] if j == num_frames else range(lo_x, hi_x + 1)
        for x in xs:
            p_lo = max((j - 1) * min_width, x - eff_max)
            p_hi = x - min_width
            if p_lo > p_hi:
                continue
            cut_c = 0.0 if j == num_frames else float(node_cost[x_start + x])
            best_cost = inf
            best_p = -1
            for p in range(p_lo, p_hi + 1):
                c0 = dp[j - 1, p]
                if not np.isfinite(c0):
                    continue
                cand = c0 + _seg_penalty(x - p) + cut_c
                if cand < best_cost:
                    best_cost = cand
                    best_p = p
            dp[j, x] = best_cost
            prev[j, x] = best_p

    if not np.isfinite(dp[num_frames, active_w]):
        raise ValueError("no valid DP split satisfies width constraints")

    cuts = [active_w]
    cur = active_w
    for j in range(num_frames, 0, -1):
        p = int(prev[j, cur])
        if p < 0:
            raise ValueError("DP backtrack failed")
        cuts.append(p)
        cur = p
    cuts.reverse()

    bounds: list[tuple[int, int]] = []
    for i in range(num_frames):
        s = 0 if i == 0 else x_start + cuts[i]
        e = w if i == num_frames - 1 else x_start + cuts[i + 1]
        bounds.append((s, e))
    return bounds


def cut_sprite_strip_dp(
    image_rgba: np.ndarray,
    num_frames: int,
    *,
    alpha_threshold: int = 16,
    min_width: int = 1,
    max_width: int | None = None,
    balance_weight: float = 0.05,
    trim_padding: int | None = None,
) -> tuple[list[np.ndarray], list[tuple[int, int]]]:
    """Split a horizontal RGBA sprite sheet into num_frames using DP projection cuts."""
    arr = _as_uint8_image(image_rgba, require_rgba=True)
    ink = column_ink_profile(arr, alpha_threshold=alpha_threshold)
    bounds = find_strip_cuts_dp(
        ink,
        num_frames,
        min_width=min_width,
        max_width=max_width,
        balance_weight=balance_weight,
    )
    frames: list[np.ndarray] = []
    for x0, x1 in bounds:
        crop = arr[:, x0:x1].copy()
        if trim_padding is not None:
            if trim_padding < 0:
                raise ValueError(f"trim_padding must be >= 0, got {trim_padding}")
            ys, xs = np.nonzero(crop[..., 3] > alpha_threshold)
            if ys.size > 0:
                y_lo = max(0, int(ys.min()) - trim_padding)
                y_hi = min(crop.shape[0], int(ys.max()) + 1 + trim_padding)
                x_lo = max(0, int(xs.min()) - trim_padding)
                x_hi = min(crop.shape[1], int(xs.max()) + 1 + trim_padding)
                crop = crop[y_lo:y_hi, x_lo:x_hi].copy()
        frames.append(crop)
    return frames, bounds


@dataclass(frozen=True)
class LatticeEstimate:
    pitch_x: int
    pitch_y: int
    phase_x: int
    phase_y: int
    score_x: float
    score_y: float


def _best_phase_for_pitch(profile: np.ndarray, pitch: int) -> int:
    if pitch <= 1 or profile.size == 0:
        return 0
    best_phase = 0
    best_energy = -1.0
    for phase in range(pitch):
        idx = np.arange((phase - 1) % pitch, profile.size, pitch)
        energy = float(profile[idx].sum())
        if energy > best_energy:
            best_energy = energy
            best_phase = phase
    return best_phase


def _axis_pitch_and_phase(
    profile: np.ndarray,
    *,
    min_pitch: int,
    max_pitch: int,
    min_corr: float,
) -> tuple[int, int, float]:
    n = int(profile.size)
    if n < min_pitch + 2 or float(profile.sum()) <= 1e-6:
        return 1, 0, 0.0

    centered = profile - profile.mean()
    if float(np.dot(centered, centered)) <= 1e-9:
        return 1, 0, 0.0

    hi_lag = min(max_pitch, max(min_pitch, n // 2))
    corrs: dict[int, float] = {}
    for lag in range(min_pitch, hi_lag + 1):
        a = centered[:-lag]
        b = centered[lag:]
        if a.size < 3:
            continue
        na = float(np.linalg.norm(a))
        nb = float(np.linalg.norm(b))
        if na <= 1e-9 or nb <= 1e-9:
            continue
        corrs[lag] = float(np.dot(a, b) / (na * nb))

    if not corrs:
        return 1, 0, 0.0

    best_lag, best_score = max(corrs.items(), key=lambda kv: kv[1])
    if best_score < min_corr:
        return 1, 0, best_score

    # Pick the smallest strong local peak to recover fundamental pitch over 2x harmonics.
    chosen_lag = best_lag
    chosen_score = best_score
    threshold = max(min_corr, 0.85 * best_score)
    for lag in sorted(corrs):
        val = corrs[lag]
        if val < threshold:
            continue
        if val >= corrs.get(lag - 1, -1.0) and val >= corrs.get(lag + 1, -1.0):
            chosen_lag = lag
            chosen_score = val
            break

    return chosen_lag, _best_phase_for_pitch(profile, chosen_lag), chosen_score


def detect_pixel_pitch(
    image: np.ndarray,
    *,
    min_pitch: int = 2,
    max_pitch: int = 24,
    min_corr: float = 0.35,
    force_square: bool = True,
) -> LatticeEstimate:
    """Estimate native pixel cell pitch and phase via edge-profile autocorrelation."""
    arr = _as_uint8_image(image).astype(np.float32)
    if min_pitch < 2 or max_pitch < min_pitch:
        raise ValueError(f"require 2 <= min_pitch <= max_pitch, got {min_pitch}, {max_pitch}")

    weights = np.array([1.0, 1.0, 1.0, 2.0], dtype=np.float32) if arr.shape[2] == 4 else np.ones(3, dtype=np.float32)
    dx = np.abs(arr[:, 1:, :] - arr[:, :-1, :]) * weights
    dy = np.abs(arr[1:, :, :] - arr[:-1, :, :]) * weights
    prof_x = dx.sum(axis=(0, 2)).astype(np.float64)
    prof_y = dy.sum(axis=(1, 2)).astype(np.float64)

    px, phx, sx = _axis_pitch_and_phase(prof_x, min_pitch=min_pitch, max_pitch=max_pitch, min_corr=min_corr)
    py, phy, sy = _axis_pitch_and_phase(prof_y, min_pitch=min_pitch, max_pitch=max_pitch, min_corr=min_corr)

    if force_square and px != py:
        if sx >= sy and px > 1:
            py = px
            phy = _best_phase_for_pitch(prof_y, py)
        elif py > 1:
            px = py
            phx = _best_phase_for_pitch(prof_x, px)
    return LatticeEstimate(pitch_x=px, pitch_y=py, phase_x=phx, phase_y=phy, score_x=sx, score_y=sy)


def _cell_starts(length: int, pitch: int, phase: int) -> list[tuple[int, int]]:
    if pitch <= 1:
        return [(i, i + 1) for i in range(length)]
    starts: list[tuple[int, int]] = []
    pos = phase
    if pos > 0 and pos >= max(1, pitch // 2):
        starts.append((0, pos))
    while pos < length:
        end = min(length, pos + pitch)
        if end - pos >= max(1, pitch // 2) or not starts:
            starts.append((pos, end))
        pos += pitch
    return starts


def _majority_pixel(cell: np.ndarray) -> np.ndarray:
    flat = cell.reshape(-1, cell.shape[-1])
    if flat.shape[0] == 1:
        return flat[0]
    packed = (
        flat[:, 0].astype(np.uint32)
        | (flat[:, 1].astype(np.uint32) << 8)
        | (flat[:, 2].astype(np.uint32) << 16)
    )
    if flat.shape[1] == 4:
        packed |= flat[:, 3].astype(np.uint32) << 24
    vals, counts = np.unique(packed, return_counts=True)
    winner = int(vals[int(np.argmax(counts))])
    if flat.shape[1] == 4:
        return np.array(
            [winner & 0xFF, (winner >> 8) & 0xFF, (winner >> 16) & 0xFF, (winner >> 24) & 0xFF],
            dtype=np.uint8,
        )
    return np.array([winner & 0xFF, (winner >> 8) & 0xFF, (winner >> 16) & 0xFF], dtype=np.uint8)


def unfake_pixel_grid(
    image: np.ndarray,
    *,
    pitch: int | tuple[int, int] | None = None,
    min_pitch: int = 2,
    max_pitch: int = 24,
    min_corr: float = 0.35,
    force_square: bool = True,
) -> tuple[np.ndarray, LatticeEstimate]:
    """Majority-vote downsample an upscaled sprite back onto its crisp native pixel grid."""
    arr = _as_uint8_image(image)
    if pitch is None:
        est = detect_pixel_pitch(
            arr,
            min_pitch=min_pitch,
            max_pitch=max_pitch,
            min_corr=min_corr,
            force_square=force_square,
        )
    elif isinstance(pitch, int):
        if pitch < 1:
            raise ValueError(f"pitch must be >= 1, got {pitch}")
        est = LatticeEstimate(pitch_x=pitch, pitch_y=pitch, phase_x=0, phase_y=0, score_x=1.0, score_y=1.0)
    else:
        px, py = pitch
        if px < 1 or py < 1:
            raise ValueError(f"pitch tuple must be >= (1, 1), got {pitch}")
        est = LatticeEstimate(pitch_x=px, pitch_y=py, phase_x=0, phase_y=0, score_x=1.0, score_y=1.0)

    if est.pitch_x == 1 and est.pitch_y == 1:
        return arr.copy(), est

    h, w, c = arr.shape
    rows = _cell_starts(h, est.pitch_y, est.phase_y)
    cols = _cell_starts(w, est.pitch_x, est.phase_x)
    out = np.zeros((len(rows), len(cols), c), dtype=np.uint8)
    for ry, (y0, y1) in enumerate(rows):
        for cx, (x0, x1) in enumerate(cols):
            out[ry, cx] = _majority_pixel(arr[y0:y1, x0:x1])
    return out, est


def _frame_anchors(frame: np.ndarray, alpha_threshold: int, lock_x: str) -> tuple[int, int, int, int, int, int]:
    """Return (x_min, y_min, x_max, y_max, anchor_x, foot_y) for opaque pixels."""
    ys, xs = np.nonzero(frame[..., 3] > alpha_threshold)
    if ys.size == 0:
        raise ValueError("cannot align empty sprite frame with zero opaque pixels")
    x_min, x_max = int(xs.min()), int(xs.max())
    y_min, y_max = int(ys.min()), int(ys.max())
    foot_y = y_max
    if lock_x == "centroid":
        weights = frame[ys, xs, 3].astype(np.float64)
        anchor_x = int(round(float((xs.astype(np.float64) * weights).sum() / weights.sum())))
    elif lock_x == "bbox_center":
        anchor_x = int(round((x_min + x_max) / 2.0))
    elif lock_x == "none":
        anchor_x = 0
    else:
        raise ValueError(f"unsupported lock_x={lock_x!r}; use 'centroid', 'bbox_center', or 'none'")
    return x_min, y_min, x_max, y_max, anchor_x, foot_y


def align_frames_baseline(
    frames: Sequence[np.ndarray],
    *,
    alpha_threshold: int = 16,
    lock_x: str = "centroid",
    padding: int = 0,
    canvas_size: tuple[int, int] | None = None,
    baseline_y: int | None = None,
) -> tuple[list[np.ndarray], list[dict[str, int]]]:
    """Integer-align RGBA sprite frames to one common foot baseline (and optional x anchor).

    Guarantees 0 px foot-baseline drift across all aligned frames with zero interpolation.
    """
    if not frames:
        raise ValueError("frames sequence must not be empty")
    if padding < 0:
        raise ValueError(f"padding must be >= 0, got {padding}")
    if not (0 <= alpha_threshold <= 255):
        raise ValueError(f"alpha_threshold must be in [0, 255], got {alpha_threshold}")

    checked = [_as_uint8_image(f, require_rgba=True) for f in frames]
    anchors = [_frame_anchors(f, alpha_threshold, lock_x) for f in checked]

    max_above = max(foot_y - y_min for _, y_min, _, _, _, foot_y in anchors)
    if lock_x == "none":
        max_left = 0
        max_right = max(f.shape[1] - 1 for f in checked)
    else:
        max_left = max(ax - x_min for x_min, _, _, _, ax, _ in anchors)
        max_right = max(x_max - ax for _, _, x_max, _, ax, _ in anchors)

    min_w = max_left + max_right + 1 + 2 * padding
    min_h = max_above + 1 + 2 * padding

    if canvas_size is None:
        out_w, out_h = min_w, min_h
    else:
        out_w, out_h = int(canvas_size[0]), int(canvas_size[1])
        if out_w < min_w or out_h < min_h:
            raise ValueError(
                f"canvas_size ({out_w}, {out_h}) too small for aligned frames (need >= ({min_w}, {min_h}))"
            )

    if baseline_y is None:
        target_foot_y = out_h - 1 - padding
    else:
        target_foot_y = int(baseline_y)
        if target_foot_y - max_above < 0 or target_foot_y >= out_h:
            raise ValueError(
                f"baseline_y={target_foot_y} clips frame height {max_above + 1} on canvas height {out_h}"
            )

    if lock_x == "none":
        target_ax = 0
    else:
        slack_x = out_w - (max_left + max_right + 1 + 2 * padding)
        target_ax = padding + max_left + slack_x // 2

    aligned: list[np.ndarray] = []
    meta: list[dict[str, int]] = []
    for f, (x_min, y_min, x_max, y_max, ax, foot_y) in zip(checked, anchors):
        dx = 0 if lock_x == "none" else (target_ax - ax)
        dy = target_foot_y - foot_y
        canvas = np.zeros((out_h, out_w, 4), dtype=np.uint8)
        crop = f[y_min : y_max + 1, x_min : x_max + 1]
        dst_x0 = x_min + dx
        dst_y0 = y_min + dy
        canvas[dst_y0 : dst_y0 + crop.shape[0], dst_x0 : dst_x0 + crop.shape[1]] = crop
        aligned.append(canvas)
        _, _, _, _, new_ax, new_foot_y = _frame_anchors(canvas, alpha_threshold, lock_x)
        meta.append(
            {
                "dx": int(dx),
                "dy": int(dy),
                "orig_foot_y": int(foot_y),
                "aligned_foot_y": int(new_foot_y),
                "orig_anchor_x": int(ax),
                "aligned_anchor_x": int(new_ax),
            }
        )
    return aligned, meta


def baseline_drift_px(frames: Iterable[np.ndarray], *, alpha_threshold: int = 16) -> int:
    """Return max-minus-min foot baseline row across non-empty RGBA frames."""
    foots: list[int] = []
    for f in frames:
        arr = _as_uint8_image(f, require_rgba=True)
        ys = np.nonzero(arr[..., 3] > alpha_threshold)[0]
        if ys.size == 0:
            raise ValueError("empty sprite frame in baseline_drift_px")
        foots.append(int(ys.max()))
    if not foots:
        raise ValueError("frames must not be empty")
    return max(foots) - min(foots)
