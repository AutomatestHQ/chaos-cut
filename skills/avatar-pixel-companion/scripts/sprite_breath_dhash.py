"""Pure-CPU integer pixel idle breathing warp, grid-locked Rhubarb face-bake
viseme stamper, and 9x8 dHash duplicate/hold/jump QA for pixel companion sprites.

Clean-room NumPy/Pillow implementation (0 MiB VRAM, zero interpolation on warp/stamp).
"""
from __future__ import annotations

import math
from typing import Mapping, Sequence

import numpy as np
from PIL import Image

VALID_RHUBARB_SHAPES: tuple[str, ...] = ("A", "B", "C", "D", "E", "F", "G", "H", "X")

# 5x7 crisp binary pixel-art mouth glyphs (1=mouth line/cavity, 2=teeth/highlight, 0=skip).
_GLYPHS_5X7: dict[str, tuple[str, ...]] = {
    "A": (
        ".......",
        ".......",
        ".11111.",
        ".......",
        ".......",
    ),
    "B": (
        ".......",
        ".11111.",
        ".12221.",
        ".11111.",
        ".......",
    ),
    "C": (
        ".......",
        "..111..",
        ".10001.",
        "..111..",
        ".......",
    ),
    "D": (
        "..111..",
        ".12221.",
        ".10001.",
        ".10001.",
        "..111..",
    ),
    "E": (
        ".......",
        "..111..",
        ".10001.",
        ".10001.",
        "..111..",
    ),
    "F": (
        ".......",
        "...1...",
        "..101..",
        "...1...",
        ".......",
    ),
    "G": (
        ".......",
        ".12221.",
        "..111..",
        ".......",
        ".......",
    ),
    "H": (
        ".......",
        ".11111.",
        ".10201.",
        "..111..",
        ".......",
    ),
    "X": (
        ".......",
        ".......",
        "..111..",
        ".......",
        ".......",
    ),
}

_GLYPH_MAP = {".": 0, "0": 1, "1": 2, "2": 3}


def _as_rgba_uint8(frame: np.ndarray) -> np.ndarray:
    arr = np.asarray(frame)
    if arr.ndim != 3 or arr.shape[2] != 4 or arr.dtype != np.uint8:
        raise ValueError(f"expected RGBA uint8 HxWx4 array, got shape={arr.shape} dtype={arr.dtype}")
    return arr


def _row_opaque_width(src: np.ndarray, y: int, alpha_threshold: int) -> int:
    return int(np.count_nonzero(src[y, :, 3] > alpha_threshold))


def _breath_head_cut(
    src: np.ndarray,
    y_min: int,
    foot_cut: int,
    span: int,
    alpha_threshold: int,
) -> int:
    """First row that may move. Head, chin, ears, and neck stay above this cut."""
    fallback = y_min + max(1, int(round(span * 0.38)))
    widths = [_row_opaque_width(src, y, alpha_threshold) for y in range(src.shape[0])]
    max_before = 0
    for y in range(y_min, foot_cut + 1):
        max_before = max(max_before, widths[y])
        # A visor notch is a small dip. A neck falls well below the head peak
        # and the shoulders widen again before the foot band.
        if max_before < 4 or widths[y] >= max_before * 0.75:
            continue
        min_w = widths[y]
        rise = None
        for yy in range(y + 1, foot_cut + 1):
            if widths[yy] < min_w:
                min_w = widths[yy]
            elif widths[yy] >= min_w + max(3, int(round(max_before * 0.08))):
                rise = yy
                break
        if rise is not None:
            # A visor notch widens straight back to the head. A neck stays narrow
            # until the shoulders, which can sit below the 38% band.
            if widths[rise] >= max_before * 0.90:
                continue
            return max(rise, fallback)
        break

    head_cut = fallback
    if head_cut <= y_min or head_cut > foot_cut:
        return head_cut
    ref = max(widths[y_min:head_cut])
    while head_cut <= foot_cut:
        cur = widths[head_cut]
        if cur == 0:
            break
        # A 2 px inset on each side drops opaque width by 4.
        if cur == ref or 0 < ref - cur <= 4:
            head_cut += 1
            continue
        if cur > ref:
            narrows_later = any(widths[yy] < ref for yy in range(head_cut + 1, foot_cut + 1))
            if narrows_later:
                ref = cur
                head_cut += 1
                continue
        break
    return head_cut


def pixel_breath_warp(
    frame: np.ndarray,
    phase: float,
    *,
    amplitude_px: int = 1,
    mode: str = "bob",
    anchor_frac: float = 0.72,
    alpha_threshold: int = 0,
) -> np.ndarray:
    """Apply zero-interpolation, area-preserving integer pixel idle breathing warp.

    mode="bob": rigid integer vertical shift dy in [-amplitude_px, 0] (conserves exact
    RGBA pixel multiset and silhouette with zero blur).
    mode="sway": feet-locked integer horizontal row-block shift above anchor_frac
    (step <= 1 px between adjacent bands, exact per-row RGBA conservation).
    """
    src = _as_rgba_uint8(frame)
    if not math.isfinite(phase):
        raise ValueError(f"phase must be finite, got {phase}")
    if amplitude_px < 0:
        raise ValueError(f"amplitude_px must be >= 0, got {amplitude_px}")
    if not (0.0 < anchor_frac <= 1.0):
        raise ValueError(f"anchor_frac must be in (0, 1], got {anchor_frac}")

    ys, xs = np.nonzero(src[..., 3] > alpha_threshold)
    if ys.size == 0:
        raise ValueError("cannot breath-warp empty sprite frame")
    if amplitude_px == 0:
        return src.copy()
    if mode not in {"bob", "sway"}:
        raise ValueError(f"unsupported mode={mode!r}; use 'bob' or 'sway'")

    h, w, _ = src.shape
    y_min, y_max = int(ys.min()), int(ys.max())
    span = max(y_max - y_min + 1, 1)
    # Envelope is 0 on the head/neck band and the foot contact band.
    # Prefer the first neck after the head peak so a tall chibi head stays locked.
    # Fall back to the 38% band when the silhouette never narrows under the head.
    foot_cut = y_max - max(1, int(round(span * 0.22)))
    head_cut = _breath_head_cut(src, y_min, foot_cut, span, alpha_threshold)
    out = src.copy()
    wave = math.sin(2.0 * math.pi * phase) if mode == "sway" else 0.5 * (1.0 - math.cos(2.0 * math.pi * phase))
    dx = int(round(amplitude_px * wave))
    if dx == 0 or foot_cut <= head_cut:
        return out
    for y in range(head_cut, foot_cut + 1):
        row_xs = np.nonzero(src[y, :, 3] > alpha_threshold)[0]
        if row_xs.size == 0:
            continue
        if int(row_xs.min()) + dx < 0 or int(row_xs.max()) + dx >= w:
            raise ValueError(
                f"breath {mode} dx={dx} at row {y} clips sprite horizontally (canvas width={w})"
            )
        shifted = np.zeros_like(src[y])
        if dx > 0:
            shifted[dx:] = src[y, : w - dx]
        else:
            shifted[: w + dx] = src[y, -dx:]
        out[y] = shifted
    return out


def generate_breath_cycle(
    frame: np.ndarray,
    *,
    num_frames: int = 4,
    amplitude_px: int = 1,
    mode: str = "bob",
    anchor_frac: float = 0.72,
    alpha_threshold: int = 0,
) -> list[np.ndarray]:
    """Generate num_frames evenly spaced integer breathing frames over phase [0, 1)."""
    if num_frames < 4:
        raise ValueError(f"num_frames must be >= 4, got {num_frames}")
    return [
        pixel_breath_warp(
            frame,
            i / float(num_frames),
            amplitude_px=amplitude_px,
            mode=mode,
            anchor_frac=anchor_frac,
            alpha_threshold=alpha_threshold,
        )
        for i in range(num_frames)
    ]


def _render_procedural_glyph(
    shape: str,
    box_w: int,
    box_h: int,
    pixel_scale: int,
    outline_rgba: tuple[int, int, int, int],
    fill_rgba: tuple[int, int, int, int],
    teeth_rgba: tuple[int, int, int, int],
) -> np.ndarray:
    rows = _GLYPHS_5X7[shape]
    gh, gw = len(rows), len(rows[0])
    grid = np.zeros((gh, gw, 4), dtype=np.uint8)
    palette = {
        1: np.asarray(fill_rgba, dtype=np.uint8),
        2: np.asarray(outline_rgba, dtype=np.uint8),
        3: np.asarray(teeth_rgba, dtype=np.uint8),
    }
    for r, row in enumerate(rows):
        for c, ch in enumerate(row):
            code = _GLYPH_MAP[ch]
            if code:
                grid[r, c] = palette[code]

    # Pick largest integer block scale fitting inside the head anchor box.
    max_sx = box_w // (gw * pixel_scale)
    max_sy = box_h // (gh * pixel_scale)
    unit = max(1, min(max_sx, max_sy)) * pixel_scale
    if gw * unit > box_w or gh * unit > box_h:
        # Compact fallback on tiny native boxes (min 3x2 grid cells).
        tw = max(1, box_w // pixel_scale)
        th = max(1, box_h // pixel_scale)
        if tw < 3 or th < 2:
            raise ValueError(f"head_box ({box_w}x{box_h}) too small for pixel_scale={pixel_scale}")
        iy = np.floor(np.arange(th) * (gh / float(th))).astype(np.int64)
        ix = np.floor(np.arange(tw) * (gw / float(tw))).astype(np.int64)
        compact = grid[np.ix_(iy, ix)]
        return np.repeat(np.repeat(compact, pixel_scale, axis=0), pixel_scale, axis=1)

    return np.repeat(np.repeat(grid, unit, axis=0), unit, axis=1)


def stamp_face_viseme(
    base_frame: np.ndarray,
    viseme: str,
    head_box: tuple[int, int, int, int],
    *,
    mouth_sprites: Mapping[str, np.ndarray] | None = None,
    pixel_scale: int = 1,
    outline_rgba: tuple[int, int, int, int] = (20, 16, 28, 255),
    fill_rgba: tuple[int, int, int, int] = (120, 28, 42, 255),
    teeth_rgba: tuple[int, int, int, int] = (245, 245, 240, 255),
    alpha_threshold: int = 128,
) -> np.ndarray:
    """Stamp a Rhubarb viseme (A-H, X) onto the native pixel grid inside head_box.

    Strictly preserves base_frame's alpha silhouette and all pixels outside head_box.
    """
    base = _as_rgba_uint8(base_frame)
    key = viseme.upper()
    if key not in VALID_RHUBARB_SHAPES:
        raise ValueError(f"unsupported viseme {viseme!r}; expected one of {VALID_RHUBARB_SHAPES}")
    if pixel_scale < 1:
        raise ValueError(f"pixel_scale must be >= 1, got {pixel_scale}")

    h, w, _ = base.shape
    x0, y0, x1, y1 = (int(v) for v in head_box)
    if not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h):
        raise ValueError(f"head_box {(x0, y0, x1, y1)} out of bounds for frame {(w, h)}")
    box_w, box_h = x1 - x0, y1 - y0

    if mouth_sprites is not None:
        if key not in mouth_sprites:
            raise KeyError(f"mouth_sprites missing Rhubarb shape {key!r}")
        patch = _as_rgba_uint8(mouth_sprites[key])
        if patch.shape[0] > box_h or patch.shape[1] > box_w:
            raise ValueError(
                f"mouth sprite {key!r} shape {patch.shape[:2]} exceeds head_box {(box_h, box_w)}"
            )
    else:
        patch = _render_procedural_glyph(
            key,
            box_w,
            box_h,
            pixel_scale,
            outline_rgba,
            fill_rgba,
            teeth_rgba,
        )

    ph, pw, _ = patch.shape
    # Grid-locked integer centering inside head_box.
    off_x = ((box_w - pw) // 2 // pixel_scale) * pixel_scale
    off_y = ((box_h - ph) // 2 // pixel_scale) * pixel_scale
    px0 = x0 + off_x
    py0 = y0 + off_y

    out = base.copy()
    region = out[py0 : py0 + ph, px0 : px0 + pw]
    # Write RGB strictly onto existing opaque silhouette pixels; alpha never changes.
    mask = (patch[..., 3] >= alpha_threshold) & (region[..., 3] > 0)
    region[mask, :3] = patch[mask, :3]
    return out


def bake_viseme_set(
    base_frame: np.ndarray,
    head_box: tuple[int, int, int, int],
    *,
    shapes: Sequence[str] = VALID_RHUBARB_SHAPES,
    mouth_sprites: Mapping[str, np.ndarray] | None = None,
    pixel_scale: int = 1,
) -> dict[str, np.ndarray]:
    """Bake a dictionary of grid-locked Rhubarb viseme frames from one base sprite."""
    return {
        s.upper(): stamp_face_viseme(
            base_frame,
            s,
            head_box,
            mouth_sprites=mouth_sprites,
            pixel_scale=pixel_scale,
        )
        for s in shapes
    }


def _to_gray_luma(image: np.ndarray, bg_rgb: tuple[int, int, int]) -> np.ndarray:
    arr = np.asarray(image)
    if arr.dtype != np.uint8:
        raise ValueError(f"expected uint8 image, got dtype={arr.dtype}")
    if arr.ndim == 2:
        return arr
    if arr.ndim != 3 or arr.shape[2] not in (3, 4):
        raise ValueError(f"expected HxW, HxWx3, or HxWx4 image, got shape={arr.shape}")
    if arr.shape[2] == 4:
        rgb = arr[..., :3].astype(np.float32)
        a = (arr[..., 3:4].astype(np.float32)) / 255.0
        bg = np.asarray(bg_rgb, dtype=np.float32).reshape(1, 1, 3)
        comp = rgb * a + bg * (1.0 - a)
    else:
        comp = arr.astype(np.float32)
    luma = 0.299 * comp[..., 0] + 0.587 * comp[..., 1] + 0.114 * comp[..., 2]
    return np.rint(np.clip(luma, 0.0, 255.0)).astype(np.uint8)


def dhash_9x8(frame: np.ndarray, *, bg_rgb: tuple[int, int, int] = (0, 0, 0)) -> int:
    """Compute 64-bit 9x8 horizontal difference hash (dHash) for duplicate/hold QA."""
    if len(bg_rgb) != 3 or any(not (0 <= int(c) <= 255) for c in bg_rgb):
        raise ValueError(f"bg_rgb must be 3 uint8 ints, got {bg_rgb}")
    gray = _to_gray_luma(frame, bg_rgb)
    small = np.asarray(
        Image.fromarray(gray, mode="L").resize((9, 8), Image.Resampling.BILINEAR),
        dtype=np.int16,
    )
    bits = (small[:, 1:] > small[:, :-1]).reshape(-1)
    value = 0
    for b in bits:
        value = (value << 1) | int(b)
    return value


def hamming_dist(h1: int, h2: int) -> int:
    """Hamming bit distance between two 64-bit dHash integers."""
    mask = (1 << 64) - 1
    if not (0 <= h1 <= mask and 0 <= h2 <= mask):
        raise ValueError("dHash values must be unsigned 64-bit integers")
    return (int(h1) ^ int(h2)).bit_count()


def analyze_sequence_dhash(
    frames: Sequence[np.ndarray],
    *,
    dup_threshold: int = 0,
    jump_threshold: int = 22,
    max_hold_run: int = 2,
    bg_rgb: tuple[int, int, int] = (0, 0, 0),
) -> dict[str, object]:
    """Detect static held duplicates and unintended large jumps via 9x8 dHash."""
    if not frames:
        raise ValueError("frames sequence must not be empty")
    if not (0 <= dup_threshold <= 64):
        raise ValueError(f"dup_threshold must be in [0, 64], got {dup_threshold}")
    if not (1 <= jump_threshold <= 64):
        raise ValueError(f"jump_threshold must be in [1, 64], got {jump_threshold}")
    if max_hold_run < 1:
        raise ValueError(f"max_hold_run must be >= 1, got {max_hold_run}")

    hashes = [dhash_9x8(f, bg_rgb=bg_rgb) for f in frames]
    distances = [hamming_dist(hashes[i], hashes[i + 1]) for i in range(len(hashes) - 1)]
    duplicate_pairs = [
        (i, i + 1, d) for i, d in enumerate(distances) if d <= dup_threshold
    ]
    large_jumps = [
        (i, i + 1, d) for i, d in enumerate(distances) if d >= jump_threshold
    ]

    hold_runs: list[dict[str, int | bool]] = []
    run_start = 0
    for i in range(1, len(hashes) + 1):
        still_same = i < len(hashes) and hamming_dist(hashes[run_start], hashes[i]) <= dup_threshold
        if not still_same:
            length = i - run_start
            if length >= 2:
                hold_runs.append(
                    {
                        "start": run_start,
                        "end": i - 1,
                        "length": length,
                        "excessive": length > max_hold_run,
                    }
                )
            run_start = i

    excessive_holds = [r for r in hold_runs if r["excessive"]]
    return {
        "hashes": hashes,
        "distances": distances,
        "duplicate_pairs": duplicate_pairs,
        "hold_runs": hold_runs,
        "excessive_holds": excessive_holds,
        "large_jumps": large_jumps,
        "unique_hash_count": len(set(hashes)),
        "ok": (not excessive_holds) and (not large_jumps),
    }
