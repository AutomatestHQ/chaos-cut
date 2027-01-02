# SPDX-License-Identifier: Apache-2.0
"""Clean-room Wave LPM beat-sync OLS grid, 120Hz->30fps freeze quantization, and Remotion contract."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
from pathlib import Path
import sys
from typing import Dict, Sequence, Tuple

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402

MAX_BEAT_TIME_MS = 1e12
MIN_BEAT_PERIOD_MS = 1e-3
MAX_HIT_TIME_S = 1e7
MAX_FREEZE_S = 1e4


@dataclass(frozen=True)
class BeatGridFit:
    period_ms: float
    offset_ms: float
    bpm: float
    max_abs_error_ms: float
    within_tolerance: bool


def fit_ols_beat_grid(beat_times_ms: Sequence[float], tolerance_ms: float = 15.0) -> BeatGridFit:
    """Fit t_i = offset + period * i via ordinary least squares (stdlib only)."""
    tol = _h.require_finite_number(tolerance_ms, "tolerance_ms", min_value=0.0, max_value=MAX_BEAT_TIME_MS)
    n = len(beat_times_ms)
    if n < 2:
        raise ValueError("need at least 2 beat timestamps")
    xs = [float(i) for i in range(n)]
    ys = [
        _h.require_finite_number(t, f"beat_times_ms[{i}]", min_value=0.0, max_value=MAX_BEAT_TIME_MS)
        for i, t in enumerate(beat_times_ms)
    ]
    for i in range(1, n):
        if ys[i] <= ys[i - 1]:
            raise ValueError("beat timestamps must be strictly increasing")
    mx = sum(xs) / n
    my = sum(ys) / n
    denom = sum((x - mx) ** 2 for x in xs)
    period = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / denom
    if not math.isfinite(period) or period < MIN_BEAT_PERIOD_MS:
        raise ValueError("beat period must be finite and >= 1e-3 ms")
    bpm = 60000.0 / period
    if not math.isfinite(bpm):
        raise ValueError("computed bpm is non-finite")
    offset = my - period * mx
    max_err = max(abs((offset + period * x) - y) for x, y in zip(xs, ys))
    return BeatGridFit(
        period_ms=round(period, 4),
        offset_ms=round(offset, 4),
        bpm=round(bpm, 2),
        max_abs_error_ms=round(max_err, 4),
        within_tolerance=max_err <= tol,
    )


def disambiguate_tempo_octave(raw_bpm: float, target_min: float = 85.0, target_max: float = 170.0) -> float:
    """Normalize 0.5x / 1x / 2x librosa tempo estimates into target window."""
    bpm = _h.require_finite_number(raw_bpm, "raw_bpm", strict_gt=0.0, max_value=1e6)
    lo = _h.require_finite_number(target_min, "target_min", strict_gt=0.0, max_value=1e6)
    hi = _h.require_finite_number(target_max, "target_max", strict_gt=0.0, max_value=1e6)
    if hi < lo:
        raise ValueError("target_max must be >= target_min")
    for mult in (1.0, 2.0, 0.5):
        cand = bpm * mult
        if lo <= cand <= hi:
            return round(cand, 2)
    return round(bpm, 2)


def quantize_hit_freeze_frames(hit_time_s: float, freeze_s: float, sim_hz: int = 120, fps: int = 30) -> Dict[str, int]:
    """Quantize pixelfx 120 Hz hit freeze metadata cleanly onto integer Remotion frames."""
    hit_s = _h.require_finite_number(hit_time_s, "hit_time_s", min_value=0.0, max_value=MAX_HIT_TIME_S)
    frz_s = _h.require_finite_number(freeze_s, "freeze_s", min_value=0.0, max_value=MAX_FREEZE_S)
    hz = _h.require_strict_int(sim_hz, "sim_hz", min_value=1, max_value=10_000)
    out_fps = _h.require_strict_int(fps, "fps", min_value=1, max_value=1_000)
    hit_exact = Fraction(str(hit_s))
    sim_frame = round(hit_exact * hz)
    out_frame = round(hit_exact * out_fps)
    freeze_frames = max(1, math.ceil(Fraction(str(frz_s)) * out_fps)) if frz_s > 0.0 else 0
    return {
        "sim_frame_120hz": sim_frame,
        "video_frame": out_frame,
        "freeze_frames": freeze_frames,
    }


def rapier_remotion_props(fps: int = 30) -> Dict[str, object]:
    """Emit deterministic @react-three/rapier props for Remotion frame-accurate renders."""
    out_fps = _h.require_strict_int(fps, "fps", min_value=1, max_value=1_000)
    return {
        "paused": True,
        "timeStep": round(1.0 / out_fps, 8),
        "interpolate": False,
        "manualStep": True,
        "requireDelayRenderGate": True,
        "banTimeStepVary": True,
        "snapshotRandomAccess": True,
    }


def integer_bake_scale(base_px: int, target_px: int) -> Tuple[int, bool]:
    """Return integer pixel-art scale factor and whether shimmer-free exactness holds."""
    b_px = _h.require_strict_int(base_px, "base_px", min_value=1)
    t_px = _h.require_strict_int(target_px, "target_px", min_value=1)
    scale = max(1, t_px // b_px)
    return scale, (b_px * scale == t_px)
