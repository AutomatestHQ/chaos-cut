#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room two-pass shuffled determinism prover and 6 missing visual QA gates for Wave OPF."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import math
import random
from typing import Callable, Dict, List, Sequence, Tuple

SAFE_ZONE_X_MIN = 72.0
SAFE_ZONE_X_MAX = 1008.0
SAFE_ZONE_Y_MIN = 339.0
SAFE_ZONE_Y_MAX = 1581.0
CENTER_X = 540.0
CENTER_Y = 960.0
COMPANION_MAX_X = 772.0
WCAG_AA_MIN_CONTRAST = 4.5
MIN_FULL_CLAUSE_HOLD_SEC = 0.40


@dataclass(frozen=True)
class FrameProbe:
    frame_index: int
    digest: str
    media_ready: bool
    fg_rgb: Tuple[int, int, int]
    bg_rgb: Tuple[int, int, int]
    clause_visible_frames: int
    bbox: Tuple[float, float, float, float]
    companion_x_max: float
    webgl_black_frame: bool
    cut_text: bool = False


def relative_luminance(rgb: Tuple[int, int, int]) -> float:
    if len(rgb) != 3:
        raise ValueError("rgb must have 3 channels")

    def chan(v: int) -> float:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise ValueError(f"invalid RGB channel value: {v!r}")
        if not (0.0 <= float(v) <= 255.0):
            raise ValueError(f"RGB channel out of [0, 255]: {v!r}")
        s = float(v) / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = rgb
    return 0.2126 * chan(r) + 0.7152 * chan(g) + 0.0722 * chan(b)


def wcag_contrast_ratio(fg: Tuple[int, int, int], bg: Tuple[int, int, int]) -> float:
    l1 = relative_luminance(fg)
    l2 = relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def shuffled_indices(indices: Sequence[int], seed: int) -> List[int]:
    out = list(indices)
    random.Random(seed).shuffle(out)
    return out


def verify_two_pass_determinism(
    frame_indices: Sequence[int],
    render_fn: Callable[[int, int], FrameProbe],
    *,
    max_frames: int = 200,
) -> Dict[str, object]:
    """Render frames in two independent shuffled orders and verify byte-exact equality (avoids #966)."""
    if isinstance(max_frames, bool) or not isinstance(max_frames, int) or max_frames < 0:
        raise ValueError("max_frames must be a non-negative integer")
    sample = list(frame_indices)[:max_frames]
    pass1: Dict[int, FrameProbe] = {}
    pass2: Dict[int, FrameProbe] = {}
    unready: List[int] = []
    for idx in shuffled_indices(sample, 1):
        p = render_fn(idx, 1)
        pass1[idx] = p
        if not p.media_ready:
            unready.append(idx)
    for idx in shuffled_indices(sample, 2):
        p = render_fn(idx, 2)
        pass2[idx] = p
        if not p.media_ready:
            unready.append(idx)
    mismatches = [
        idx for idx in sample
        if pass1[idx].media_ready and pass2[idx].media_ready and pass1[idx].digest != pass2[idx].digest
    ]
    return {
        "ok": len(mismatches) == 0 and len(unready) == 0,
        "frames_checked": len(sample),
        "mismatches": mismatches,
        "unready_media_frames": sorted(set(unready)),
    }


def evaluate_visual_qa_gates(probes: Sequence[FrameProbe], fps: int) -> Dict[str, object]:
    """Enforce the 6 visual QA gates absent from upstream look.mjs."""
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise ValueError("fps must be a positive integer")
    min_hold = int(round(MIN_FULL_CLAUSE_HOLD_SEC * fps))
    failures: List[str] = []
    cut_streak = 0
    for p in probes:
        if p.webgl_black_frame:
            failures.append(f"webgl_black_frame:{p.frame_index}")
        contrast = wcag_contrast_ratio(p.fg_rgb, p.bg_rgb)
        if contrast < WCAG_AA_MIN_CONTRAST:
            failures.append(f"wcag_contrast:{p.frame_index}:{contrast:.2f}")
        if p.clause_visible_frames < min_hold:
            failures.append(f"short_clause_hold:{p.frame_index}:{p.clause_visible_frames}<{min_hold}")
        x0, y0, x1, y1 = p.bbox
        if (
            not all(math.isfinite(float(v)) for v in (x0, y0, x1, y1))
            or x0 > x1
            or y0 > y1
            or x0 < SAFE_ZONE_X_MIN
            or x1 > SAFE_ZONE_X_MAX
            or y0 < SAFE_ZONE_Y_MIN
            or y1 > SAFE_ZONE_Y_MAX
        ):
            failures.append(f"safe_zone:{p.frame_index}")
        if not math.isfinite(float(p.companion_x_max)) or p.companion_x_max > COMPANION_MAX_X:
            failures.append(f"companion_overlap:{p.frame_index}:{p.companion_x_max}")
        cut_streak = cut_streak + 1 if p.cut_text else 0
        if cut_streak >= 2:
            failures.append(f"persistent_cut_text:{p.frame_index}")
    return {"ok": len(failures) == 0, "failures": failures, "min_hold_frames": min_hold}


def frame_digest(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
