#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shift-right Formula v9.3 QA Gate (audio crest/LUFS/TP/level=0, 4-zone face Y & rim yellow, end-card, firewall, RPC size)."""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any, Mapping, Optional, Sequence
import unicodedata

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SHARED_SCRIPTS = str(_REPO_ROOT / "shared" / "scripts")
if _SHARED_SCRIPTS not in sys.path:
    sys.path.insert(0, _SHARED_SCRIPTS)
import house_standards  # noqa: E402

__all__ = ["evaluate_formula_v93_metrics"]

MAX_JSON_BYTES = 2 * 1024 * 1024
_NORMALIZE_STRIP_RE = re.compile(r"[\u00AD\u061C\u064B-\u065F\u0670\u0640]")
_ALIMITER_SEGMENT_RE = re.compile(r"\balimiter(?:\s*=\s*([^,;]*))?", re.IGNORECASE)
_LEVEL_DISABLED_VALS = frozenset({"0", "false", "disabled"})


def _as_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {type(value).__name__}")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} overflows float") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    return value


def _as_strict_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValueError(f"{name} must be a strict bool, got {type(value).__name__}")
    return value


def _normalize_arabic_text(text: str) -> str:
    """Normalize Unicode, strip all Cf format chars & Arabic tashkeel/tatweel, collapse whitespace, casefold."""
    nfkc = unicodedata.normalize("NFKC", text)
    no_cf = "".join(ch for ch in nfkc if unicodedata.category(ch) != "Cf")
    stripped = _NORMALIZE_STRIP_RE.sub("", no_cf)
    return " ".join(stripped.split()).casefold()


def _check_alimiter_filter_level_zero(filter_str: str) -> list[str]:
    """Require explicit `alimiter=...level=0|false|disabled` (fail closed when `level=` omitted)."""
    matches = list(_ALIMITER_SEGMENT_RE.finditer(filter_str))
    if not matches:
        return ["alimiter_filter_missing_alimiter"]
    errs: list[str] = []
    for idx, m in enumerate(matches):
        opts_raw = m.group(1)
        if opts_raw is None or not opts_raw.strip():
            errs.append(f"alimiter_filter_missing_explicit_level_0:{idx}")
            continue
        level_vals: list[str] = []
        for token in opts_raw.split(":"):
            tok = token.strip()
            if "=" not in tok:
                continue
            k, v = tok.split("=", 1)
            if k.strip().lower() == "level":
                level_vals.append(v.strip().lower())
        if not level_vals or any(v not in _LEVEL_DISABLED_VALS for v in level_vals):
            errs.append(f"alimiter_filter_missing_explicit_level_0:{idx}")
    return errs


def _stat_regular_size(path: Path, name: str) -> int:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    fd = os.open(os.fspath(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{name} must be a regular file: {path}")
        return int(st.st_size)
    finally:
        os.close(fd)


def _read_regular_json(path: Path, name: str) -> dict[str, Any]:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    fd = os.open(os.fspath(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{name} must be a regular file: {path}")
        if st.st_size > MAX_JSON_BYTES:
            raise ValueError(f"{name} exceeds {MAX_JSON_BYTES} byte limit")
        chunks: list[bytes] = []
        total = 0
        while True:
            buf = os.read(fd, 65536)
            if not buf:
                break
            total += len(buf)
            if total > MAX_JSON_BYTES:
                raise ValueError(f"{name} exceeds {MAX_JSON_BYTES} byte limit")
            chunks.append(buf)
        parsed = json.loads(b"".join(chunks).decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError(f"{name} JSON root must be an object")
        return parsed
    finally:
        os.close(fd)


def evaluate_formula_v93_metrics(
    metrics: Mapping[str, Any],
    *,
    rpc_mp4_path: Optional[Path] = None,
    strict_lufs: bool = False,
) -> dict[str, Any]:
    """Evaluate all Formula v9.3 shift-right gates against shared/house-standards.json."""
    if not isinstance(metrics, Mapping):
        raise ValueError("metrics must be a mapping")
    if not isinstance(strict_lufs, bool):
        raise ValueError("strict_lufs must be a bool")

    house_lufs = _as_finite_float(house_standards.get("loudness.integrated_lufs"), "house.integrated_lufs")
    house_tp = _as_finite_float(house_standards.get("loudness.true_peak_max_dbtp"), "house.true_peak_max_dbtp")
    house_lufs_tol = _as_finite_float(house_standards.get("qa_thresholds.loudness_tol_lu"), "house.loudness_tol_lu")
    house_strict_tol = _as_finite_float(
        house_standards.get("loudness.master_lufs_tol_strict"), "house.master_lufs_tol_strict"
    )
    house_alimiter_auto = house_standards.get("loudness.alimiter_auto_level")

    active_lufs_tol = house_strict_tol if strict_lufs else house_lufs_tol

    crest_min = _as_finite_float(house_standards.get("cpu_failover_hd.crest_db_min"), "house.crest_db_min")
    face_y_lo, face_y_hi = (
        _as_finite_float(x, "house.face_y_mean_range")
        for x in house_standards.get("cpu_failover_hd.face_y_mean_range")
    )
    rim_yellow_max = _as_finite_float(
        house_standards.get("cpu_failover_hd.rim_yellow_mean_max"), "house.rim_yellow_mean_max"
    )
    rpc_max_bytes = _as_int(house_standards.get("delivery.drive_rpc_max_bytes"), "house.drive_rpc_max_bytes")
    banned_subtitles = [_normalize_arabic_text(str(s)) for s in house_standards.get("end_card.banned_subtitles")]

    integrated_lufs = _as_finite_float(metrics["integrated_lufs"], "integrated_lufs")
    true_peak_dbtp = _as_finite_float(metrics["true_peak_dbtp"], "true_peak_dbtp")
    crest_db = _as_finite_float(metrics["crest_db"], "crest_db")
    face_y_mean = _as_finite_float(metrics["face_y_mean"], "face_y_mean")
    rim_yellow_mean = _as_finite_float(metrics["rim_yellow_mean"], "rim_yellow_mean")
    end_card_clean = _as_strict_bool(metrics["end_card_qissat_leba_removed"], "end_card_qissat_leba_removed")
    firewall_pass = _as_strict_bool(metrics["mentioned_only_firewall_pass"], "mentioned_only_firewall_pass")

    if rpc_mp4_path is not None:
        rpc_bytes = _stat_regular_size(rpc_mp4_path, "rpc_mp4_path")
    else:
        rpc_bytes = _as_int(metrics["rpc_mp4_bytes"], "rpc_mp4_bytes")

    failures: list[str] = []

    if house_alimiter_auto is not False:
        failures.append("house_alimiter_auto_level_not_false")
    if "alimiter_auto_level" in metrics:
        auto_lvl = _as_strict_bool(metrics["alimiter_auto_level"], "alimiter_auto_level")
        if auto_lvl is not False:
            failures.append("alimiter_auto_level_enabled")
    for filter_key in ("master_filter", "alimiter_filter"):
        if filter_key in metrics and metrics[filter_key] is not None:
            fval = metrics[filter_key]
            if not isinstance(fval, str):
                raise ValueError(f"{filter_key} must be a string")
            failures.extend(_check_alimiter_filter_level_zero(fval))

    lufs_lo, lufs_hi = house_lufs - active_lufs_tol, house_lufs + active_lufs_tol
    if not (lufs_lo <= integrated_lufs <= lufs_hi):
        failures.append(f"integrated_lufs_out_of_range:{integrated_lufs:.2f} not in [{lufs_lo:.2f},{lufs_hi:.2f}]")
    if true_peak_dbtp > house_tp:
        failures.append(f"true_peak_exceeds_ceiling:{true_peak_dbtp:.2f}>{house_tp:.2f}")
    if crest_db < crest_min:
        failures.append(f"crest_db_below_min_possible_alimiter_level1:{crest_db:.2f}<{crest_min:.2f}")
    if not (face_y_lo <= face_y_mean <= face_y_hi):
        failures.append(f"face_y_mean_out_of_range:{face_y_mean:.2f} not in [{face_y_lo:.1f},{face_y_hi:.1f}]")
    if rim_yellow_mean > rim_yellow_max:
        failures.append(f"rim_yellow_mean_exceeds_max:{rim_yellow_mean:.2f}>{rim_yellow_max:.2f}")
    if not end_card_clean:
        failures.append("end_card_banned_series_subtitle_present")
    extra_texts = metrics.get("end_card_texts")
    if extra_texts is not None:
        if isinstance(extra_texts, (str, bytes)) or not isinstance(extra_texts, Sequence):
            raise ValueError("end_card_texts must be a sequence of strings")
        for txt in extra_texts:
            if not isinstance(txt, str):
                raise ValueError("end_card_texts entries must be strings")
            norm_txt = _normalize_arabic_text(txt)
            for banned in banned_subtitles:
                if banned and banned in norm_txt:
                    failures.append("end_card_banned_series_subtitle_text_detected")
                    break
    if not firewall_pass:
        failures.append("mentioned_only_logo_firewall_failed")
    if rpc_bytes <= 0 or rpc_bytes > rpc_max_bytes:
        failures.append(f"rpc_mp4_bytes_invalid:{rpc_bytes} not in (0,{rpc_max_bytes}]")

    return {
        "ok": not failures,
        "failures": failures,
        "thresholds": {
            "integrated_lufs_range": [round(lufs_lo, 4), round(lufs_hi, 4)],
            "loudness_tol_lu": house_lufs_tol,
            "master_lufs_tol_strict": house_strict_tol,
            "strict_lufs": strict_lufs,
            "true_peak_max_dbtp": house_tp,
            "crest_db_min": crest_min,
            "face_y_mean_range": [face_y_lo, face_y_hi],
            "rim_yellow_mean_max": rim_yellow_max,
            "drive_rpc_max_bytes": rpc_max_bytes,
            "alimiter_auto_level": house_alimiter_auto,
        },
        "measured": {
            "integrated_lufs": integrated_lufs,
            "true_peak_dbtp": true_peak_dbtp,
            "crest_db": crest_db,
            "face_y_mean": face_y_mean,
            "rim_yellow_mean": rim_yellow_mean,
            "end_card_qissat_leba_removed": end_card_clean,
            "mentioned_only_firewall_pass": firewall_pass,
            "rpc_mp4_bytes": rpc_bytes,
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Formula v9.3 shift-right QA gate")
    ap.add_argument("--metrics-json", type=Path, required=True, help="JSON file with measured episode metrics")
    ap.add_argument("--rpc-mp4", type=Path, default=None, help="Optional Drive-RPC MP4 path to verify byte size")
    ap.add_argument("--strict-lufs", action="store_true", help="Enforce house loudness.master_lufs_tol_strict")
    args = ap.parse_args(argv)
    try:
        metrics = _read_regular_json(args.metrics_json, "metrics_json")
        report = evaluate_formula_v93_metrics(metrics, rpc_mp4_path=args.rpc_mp4, strict_lufs=args.strict_lufs)
    except (OSError, ValueError, KeyError, json.JSONDecodeError, RecursionError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
