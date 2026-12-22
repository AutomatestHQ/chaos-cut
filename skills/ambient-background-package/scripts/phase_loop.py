#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room phase-wrapped loop builder and validator for 30/60 fps motion.

Uses exact modular phase wrapping:
    phase = 2 * pi * (frame % period_frames) / period_frames
with strictly integer harmonic cycle counts so f(period) == f(0) to float
tolerance and multi-loop playback produces zero shimmer drift.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

TWO_PI = 2.0 * math.pi
DEFAULT_FPS = 60
DEFAULT_TOLERANCE = 1e-12
DEFAULT_SEAM_MAX_RATIO = 1.5


@dataclass(frozen=True)
class HarmonicTerm:
    """Single integer-cycle sinusoidal component of a periodic loop."""

    cycles: int
    amplitude: float = 1.0
    phase_offset: float = 0.0
    kind: str = "sin"

    def __post_init__(self) -> None:
        validate_integer_cycles(self.cycles)
        if not math.isfinite(self.amplitude):
            raise ValueError(f"amplitude must be finite, got {self.amplitude!r}")
        if not math.isfinite(self.phase_offset):
            raise ValueError(f"phase_offset must be finite, got {self.phase_offset!r}")
        if self.kind not in ("sin", "cos"):
            raise ValueError(f"kind must be 'sin' or 'cos', got {self.kind!r}")


def validate_period_frames(period_frames: int) -> int:
    if isinstance(period_frames, bool) or not isinstance(period_frames, int) or period_frames < 2:
        raise ValueError(f"period_frames must be an integer >= 2, got {period_frames!r}")
    return period_frames


def validate_fps(fps: int | float) -> float:
    if isinstance(fps, bool) or not isinstance(fps, (int, float)) or not math.isfinite(fps) or fps <= 0:
        raise ValueError(f"fps must be finite and > 0, got {fps!r}")
    return float(fps)


def validate_integer_cycles(cycles: int | float) -> int:
    if isinstance(cycles, bool) or not isinstance(cycles, (int, float)) or not math.isfinite(cycles):
        raise ValueError(f"cycles must be a finite positive integer, got {cycles!r}")
    rounded = int(round(cycles))
    if rounded <= 0 or abs(float(cycles) - float(rounded)) > 0.0:
        raise ValueError(f"cycles must be a positive integer to prevent shimmer drift, got {cycles!r}")
    return rounded


def period_frames_for_duration(duration_s: float, fps: int = DEFAULT_FPS) -> int:
    """Convert loop duration in seconds to an exact integer period frame count."""
    fps_val = validate_fps(fps)
    if isinstance(duration_s, bool) or not isinstance(duration_s, (int, float)) or not math.isfinite(duration_s) or duration_s <= 0:
        raise ValueError(f"duration_s must be finite and > 0, got {duration_s!r}")
    exact = float(duration_s) * fps_val
    rounded = int(round(exact))
    if rounded < 2 or abs(exact - float(rounded)) > 1e-9:
        raise ValueError(f"duration_s={duration_s} at fps={fps} does not yield an integer frame count ({exact})")
    return rounded


def phase_angle(frame: int, period_frames: int) -> float:
    """Return exact wrapped phase in [0, 2*pi) for a frame index."""
    period = validate_period_frames(period_frames)
    if isinstance(frame, bool) or not isinstance(frame, (int, float)) or not math.isfinite(frame):
        raise ValueError(f"frame must be finite, got {frame!r}")
    wrapped = frame % period
    return TWO_PI * float(wrapped) / float(period)


def eval_harmonic_terms(phase: float, terms: Sequence[HarmonicTerm], offset: float = 0.0) -> float:
    """Evaluate a sum of validated integer-cycle harmonic terms at phase."""
    if not math.isfinite(phase):
        raise ValueError(f"phase must be finite, got {phase!r}")
    if not math.isfinite(offset):
        raise ValueError(f"offset must be finite, got {offset!r}")
    total = float(offset)
    for term in terms:
        angle = term.cycles * phase + term.phase_offset
        wave = math.sin(angle) if term.kind == "sin" else math.cos(angle)
        total += term.amplitude * wave
    return total


def validate_phase_loop(
    sampler: Callable[[int], float],
    period_frames: int,
    *,
    loops: int = 2,
    tol: float = DEFAULT_TOLERANCE,
    max_seam_ratio: float = DEFAULT_SEAM_MAX_RATIO,
) -> dict[str, Any]:
    """Verify exact wrap periodicity f(period) == f(0), zero multi-loop drift, and smooth seam step."""
    period = validate_period_frames(period_frames)
    if isinstance(loops, bool) or not isinstance(loops, int) or loops < 1:
        raise ValueError(f"loops must be an integer >= 1, got {loops!r}")
    if not math.isfinite(tol) or tol < 0:
        raise ValueError(f"tol must be finite and >= 0, got {tol!r}")

    base = [float(sampler(i)) for i in range(period)]
    if not all(math.isfinite(v) for v in base):
        raise ValueError("sampler returned non-finite value")

    wrap_val = float(sampler(period))
    closure_error = abs(wrap_val - base[0])

    drift_error = 0.0
    for loop_idx in range(1, loops + 1):
        start = loop_idx * period
        for i in range(period):
            drift_error = max(drift_error, abs(float(sampler(start + i)) - base[i]))

    steps = sorted(abs(base[i + 1] - base[i]) for i in range(period - 1))
    mid = len(steps) // 2
    median_step = steps[mid] if len(steps) % 2 == 1 else 0.5 * (steps[mid - 1] + steps[mid])
    seam_step = abs(base[0] - base[-1])
    seam_ratio = 0.0 if (seam_step == 0.0 and median_step == 0.0) else seam_step / max(median_step, 1e-12)

    ok = closure_error <= tol and drift_error <= tol and seam_ratio <= max_seam_ratio
    return {
        "ok": ok,
        "period_frames": period,
        "loops_checked": loops,
        "closure_error": closure_error,
        "drift_error": drift_error,
        "seam_step": seam_step,
        "median_step": median_step,
        "seam_ratio": seam_ratio,
        "tolerance": tol,
        "max_seam_ratio": max_seam_ratio,
    }


def build_phase_loop(
    period_frames: int,
    terms: Sequence[HarmonicTerm] | None = None,
    *,
    fps: int = DEFAULT_FPS,
    offset: float = 0.0,
    loops_check: int = 3,
    tol: float = DEFAULT_TOLERANCE,
    max_seam_ratio: float = DEFAULT_SEAM_MAX_RATIO,
) -> dict[str, Any]:
    """Build a phase-wrapped loop series and validate exact closure and zero drift."""
    period = validate_period_frames(period_frames)
    fps_val = validate_fps(fps)
    active_terms = tuple(terms) if terms is not None else (HarmonicTerm(cycles=1, amplitude=1.0),)
    if not active_terms:
        raise ValueError("terms must be non-empty")

    def sample(frame: int) -> float:
        return eval_harmonic_terms(phase_angle(frame, period), active_terms, offset=offset)

    phases = [phase_angle(i, period) for i in range(period)]
    values = [sample(i) for i in range(period)]
    validation = validate_phase_loop(
        sample,
        period,
        loops=loops_check,
        tol=tol,
        max_seam_ratio=max_seam_ratio,
    )
    return {
        "ok": validation["ok"],
        "fps": fps_val,
        "period_frames": period,
        "duration_s": period / fps_val,
        "terms": [
            {"cycles": t.cycles, "amplitude": t.amplitude, "phase_offset": t.phase_offset, "kind": t.kind}
            for t in active_terms
        ],
        "phases": phases,
        "values": values,
        "validation": validation,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Build and validate a phase-wrapped zero-shimmer loop.")
    ap.add_argument("--fps", type=int, default=DEFAULT_FPS)
    ap.add_argument("--period-frames", type=int, default=None)
    ap.add_argument("--duration-s", type=float, default=None)
    ap.add_argument("--cycles", type=int, nargs="+", default=[1])
    ap.add_argument("--amplitude", type=float, default=1.0)
    ap.add_argument("--offset", type=float, default=0.0)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    if args.period_frames is not None and args.duration_s is not None:
        ap.error("pass either --period-frames or --duration-s, not both")
    if args.period_frames is not None:
        period = validate_period_frames(args.period_frames)
    elif args.duration_s is not None:
        period = period_frames_for_duration(args.duration_s, args.fps)
    else:
        period = validate_period_frames(int(round(validate_fps(args.fps))))

    terms = [HarmonicTerm(cycles=c, amplitude=args.amplitude) for c in args.cycles]
    result = build_phase_loop(period, terms, fps=args.fps, offset=args.offset)
    if args.json:
        summary = {k: v for k, v in result.items() if k not in ("phases", "values")}
        summary["sample_count"] = len(result["values"])
        print(json.dumps(summary))
    else:
        val = result["validation"]
        print(
            f"ok={val['ok']} fps={args.fps} period={period} "
            f"closure_error={val['closure_error']:.3e} drift_error={val['drift_error']:.3e} "
            f"seam_ratio={val['seam_ratio']:.3f}"
        )
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
