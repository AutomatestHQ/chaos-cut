#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Zero-context, owner-calibrated visual critic offset helper and stills gate (clean-room).

Zero-context critics score rendered stills or clips without seeing author intent,
prior revision history, or target rubric thresholds. This helper aligns raw critic
scores to the owner's anchor ratings via a signed offset:
  delta = owner_score - critic_score
  calibrated = clamp(critic_score + offset, scale_min, scale_max)
and enforces a fail-closed stills-approval check before expensive video renders.
"""
from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

DEFAULT_SCALE_MIN = 0.0
DEFAULT_SCALE_MAX = 10.0
CALIBRATION_METHODS = ("median", "mean")


def _validate_bounds(scale_min: float, scale_max: float) -> tuple[float, float]:
    lo = float(scale_min)
    hi = float(scale_max)
    if not (math.isfinite(lo) and math.isfinite(hi)) or lo >= hi:
        raise ValueError(f"invalid scale bounds: scale_min={scale_min!r}, scale_max={scale_max!r}")
    return lo, hi


def _validate_finite(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be numeric, got bool")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be numeric, got {value!r}") from exc
    if not math.isfinite(num):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return num


def _extract_deltas(
    pairs: Sequence[tuple[float, float]],
    *,
    scale_min: float,
    scale_max: float,
) -> tuple[list[tuple[float, float]], list[float]]:
    lo, hi = _validate_bounds(scale_min, scale_max)
    if not isinstance(pairs, Sequence) or isinstance(pairs, (str, bytes)) or len(pairs) == 0:
        raise ValueError("pairs must be a non-empty sequence of (critic_score, owner_score) tuples")
    clean_pairs: list[tuple[float, float]] = []
    deltas: list[float] = []
    for idx, item in enumerate(pairs):
        if isinstance(item, (str, bytes)) or not isinstance(item, Sequence) or len(item) != 2:
            raise ValueError(f"pair[{idx}] must be a 2-tuple of (critic_score, owner_score)")
        critic = _validate_finite(item[0], f"pair[{idx}].critic_score")
        owner = _validate_finite(item[1], f"pair[{idx}].owner_score")
        if critic < lo or critic > hi or owner < lo or owner > hi:
            raise ValueError(
                f"pair[{idx}] ({critic}, {owner}) outside scale [{lo}, {hi}]"
            )
        clean_pairs.append((critic, owner))
        deltas.append(owner - critic)
    return clean_pairs, deltas


def fit_calibration_offset(
    pairs: Sequence[tuple[float, float]],
    *,
    method: str = "median",
    scale_min: float = DEFAULT_SCALE_MIN,
    scale_max: float = DEFAULT_SCALE_MAX,
) -> float:
    """Compute signed offset (owner - critic) using median (robust default) or mean."""
    if method not in CALIBRATION_METHODS:
        raise ValueError(f"unsupported method {method!r}; expected one of {CALIBRATION_METHODS}")
    _, deltas = _extract_deltas(pairs, scale_min=scale_min, scale_max=scale_max)
    if method == "median":
        return float(statistics.median(deltas))
    return float(statistics.fmean(deltas))


def apply_calibration(
    score: float,
    offset: float,
    *,
    scale_min: float = DEFAULT_SCALE_MIN,
    scale_max: float = DEFAULT_SCALE_MAX,
) -> float:
    """Shift a raw critic score by signed offset and clamp cleanly to [scale_min, scale_max]."""
    lo, hi = _validate_bounds(scale_min, scale_max)
    raw = _validate_finite(score, "score")
    shift = _validate_finite(offset, "offset")
    return max(lo, min(hi, raw + shift))


def calibration_summary(
    pairs: Sequence[tuple[float, float]],
    *,
    method: str = "median",
    scale_min: float = DEFAULT_SCALE_MIN,
    scale_max: float = DEFAULT_SCALE_MAX,
) -> dict[str, Any]:
    """Return full signed-delta calibration statistics and raw vs calibrated MAE."""
    if method not in CALIBRATION_METHODS:
        raise ValueError(f"unsupported method {method!r}; expected one of {CALIBRATION_METHODS}")
    clean_pairs, deltas = _extract_deltas(pairs, scale_min=scale_min, scale_max=scale_max)
    median_delta = float(statistics.median(deltas))
    mean_delta = float(statistics.fmean(deltas))
    offset = median_delta if method == "median" else mean_delta
    mae_raw = statistics.fmean(abs(owner - critic) for critic, owner in clean_pairs)
    mae_cal = statistics.fmean(
        abs(owner - apply_calibration(critic, offset, scale_min=scale_min, scale_max=scale_max))
        for critic, owner in clean_pairs
    )
    return {
        "count": len(clean_pairs),
        "method": method,
        "offset": round(offset, 6),
        "median_delta": round(median_delta, 6),
        "mean_delta": round(mean_delta, 6),
        "min_delta": round(min(deltas), 6),
        "max_delta": round(max(deltas), 6),
        "mae_raw": round(mae_raw, 6),
        "mae_calibrated": round(mae_cal, 6),
        "scale_min": float(scale_min),
        "scale_max": float(scale_max),
    }


def check_stills_approval(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Fail-closed pre-render gate requiring explicit owner approval on every key still."""
    errors: list[str] = []
    unapproved: list[dict[str, Any]] = []
    if not isinstance(manifest, Mapping):
        return {
            "ok": False,
            "approved_count": 0,
            "total": 0,
            "unapproved": [],
            "errors": ["stills manifest must be a JSON object"],
        }

    owner_flag = manifest.get("owner_approved")
    if owner_flag is not True:
        errors.append("owner_approved must be explicitly true")

    stills = manifest.get("stills")
    if not isinstance(stills, list) or len(stills) == 0:
        errors.append("manifest must include a non-empty 'stills' list")
        return {
            "ok": False,
            "approved_count": 0,
            "total": 0,
            "unapproved": [],
            "errors": errors,
        }

    approved_count = 0
    seen_ids: set[str] = set()
    for idx, entry in enumerate(stills):
        if not isinstance(entry, Mapping):
            unapproved.append({"index": idx, "id": f"#{idx}", "status": "invalid"})
            errors.append(f"stills[{idx}] must be an object")
            continue
        still_id = entry.get("id") or entry.get("path")
        if not isinstance(still_id, str) or not still_id.strip():
            unapproved.append({"index": idx, "id": f"#{idx}", "status": "missing_id"})
            errors.append(f"stills[{idx}] missing non-empty 'id' or 'path'")
            continue
        still_key = still_id.strip()
        if still_key in seen_ids:
            errors.append(f"duplicate still id {still_key!r}")
            unapproved.append({"index": idx, "id": still_key, "status": "duplicate"})
            continue
        seen_ids.add(still_key)
        status_raw = entry.get("status")
        status = status_raw.strip().lower() if isinstance(status_raw, str) else ""
        if status == "approved":
            approved_count += 1
        else:
            unapproved.append({"index": idx, "id": still_id, "status": status or "missing"})

    ok = len(errors) == 0 and len(unapproved) == 0 and approved_count == len(stills)
    return {
        "ok": ok,
        "approved_count": approved_count,
        "total": len(stills),
        "unapproved": unapproved,
        "errors": errors,
    }


def _load_pairs_json(path: Path) -> list[tuple[float, float]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, Mapping) and "pairs" in payload:
        raw_pairs = payload["pairs"]
    else:
        raw_pairs = payload
    if not isinstance(raw_pairs, list):
        raise ValueError("pairs JSON must be a list or an object containing 'pairs'")
    out: list[tuple[float, float]] = []
    for idx, item in enumerate(raw_pairs):
        if isinstance(item, Mapping) and "critic" in item and "owner" in item:
            out.append((item["critic"], item["owner"]))
        elif isinstance(item, list) and len(item) == 2:
            out.append((item[0], item[1]))
        else:
            raise ValueError(f"pairs[{idx}] must be [critic, owner] or {{'critic': ..., 'owner': ...}}")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Zero-context calibrated visual critic offset helper and stills approval gate."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_fit = sub.add_parser("fit", help="Fit calibration offset from anchor pairs JSON")
    p_fit.add_argument("pairs_json", type=Path)
    p_fit.add_argument("--method", choices=CALIBRATION_METHODS, default="median")
    p_fit.add_argument("--scale-min", type=float, default=DEFAULT_SCALE_MIN)
    p_fit.add_argument("--scale-max", type=float, default=DEFAULT_SCALE_MAX)

    p_apply = sub.add_parser("apply", help="Apply a fitted offset to a critic score")
    p_apply.add_argument("score", type=float)
    p_apply.add_argument("offset", type=float)
    p_apply.add_argument("--scale-min", type=float, default=DEFAULT_SCALE_MIN)
    p_apply.add_argument("--scale-max", type=float, default=DEFAULT_SCALE_MAX)

    p_gate = sub.add_parser("stills-gate", help="Validate pre-render owner stills approval manifest")
    p_gate.add_argument("manifest_json", type=Path)

    args = parser.parse_args(argv)
    try:
        if args.cmd == "fit":
            pairs = _load_pairs_json(args.pairs_json)
            summary = calibration_summary(
                pairs,
                method=args.method,
                scale_min=args.scale_min,
                scale_max=args.scale_max,
            )
            print(json.dumps(summary, indent=2))
            return 0
        if args.cmd == "apply":
            calibrated = apply_calibration(
                args.score,
                args.offset,
                scale_min=args.scale_min,
                scale_max=args.scale_max,
            )
            print(json.dumps({"score": args.score, "offset": args.offset, "calibrated": round(calibrated, 6)}))
            return 0
        manifest = json.loads(args.manifest_json.read_text(encoding="utf-8"))
        res = check_stills_approval(manifest)
        print(json.dumps(res, indent=2))
        return 0 if res["ok"] else 1
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
