#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ADR-VSC-CUT-002: Content-addressed dirty-segment (+-1 neighbor) Remotion
render planner, 16-category lossless WAV OLS beat-grid solver, house loudness
gate, 3x4 QA contact-sheet token budgeter, and pure-stdlib cross-OS 7-track
CapCut/OTIO draft exporter (zero pyJianYingDraft dependency).
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import sys
from typing import Any, Mapping, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

HOUSE_SAMPLE_RATE_HZ: int = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
HOUSE_INTEGRATED_LUFS: float = float(house_standards.get("loudness.integrated_lufs"))
HOUSE_TRUE_PEAK_MAX_DBTP: float = float(house_standards.get("loudness.true_peak_max_dbtp"))
MAX_SHOT_PAYLOAD_DEPTH: int = 32

SIXTEEN_FOLEY_CATEGORIES: frozenset[str] = frozenset({
    "whoosh", "riser", "impact", "click", "type", "pop", "sweep", "glitch",
    "chime", "tick", "shutter", "paper", "slide", "sub_drop", "ambience", "stinger",
})

SEVEN_NLE_TRACKS: tuple[str, ...] = (
    "A-Roll",
    "2.5D-PageCam",
    "UI-Overlay",
    "AR-EN-Captions",
    "Voiceover",
    "Zen-BGM",
    "16-Cat-Foley",
)

PERMITTED_SFX_LICENSES: frozenset[str] = frozenset({"MIT", "CC0-1.0"})


def _check_json_depth_iterative(obj: Any, max_depth: int = MAX_SHOT_PAYLOAD_DEPTH) -> None:
    """Iteratively verify container nesting depth without Python recursion."""
    stack: list[tuple[Any, int]] = [(obj, 0)]
    while stack:
        cur, depth = stack.pop()
        if depth > max_depth:
            raise ValueError(f"payload nesting exceeds max depth {max_depth}")
        if isinstance(cur, Mapping):
            for v in cur.values():
                if isinstance(v, (Mapping, list, tuple)):
                    stack.append((v, depth + 1))
        elif isinstance(cur, (list, tuple)):
            for v in cur:
                if isinstance(v, (Mapping, list, tuple)):
                    stack.append((v, depth + 1))


def compute_segment_hash(shot: Mapping[str, Any], fps: int) -> str:
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise ValueError("fps must be a positive integer")
    payload = {
        "recipe": shot.get("recipe", {}),
        "props": shot.get("props", {}),
        "override": shot.get("override", {}),
        "fps": int(fps),
    }
    _check_json_depth_iterative(payload)
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def plan_dirty_segments_with_neighbors(
    shots: Sequence[Mapping[str, Any]],
    cached_hashes: Mapping[int, str],
    fps: int = 30,
) -> dict[str, Any]:
    """Plan incremental --concurrency=1 chrome-headless-shell renders for dirty shots +-1."""
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise ValueError("fps must be a positive integer")
    n = len(shots)
    current_hashes: dict[int, str] = {}
    dirty: set[int] = set()
    for i, shot in enumerate(shots):
        h = compute_segment_hash(shot, fps)
        current_hashes[i] = h
        if cached_hashes.get(i) != h:
            dirty.add(i)

    render_indices: set[int] = set()
    for idx in dirty:
        for nbr in (idx - 1, idx, idx + 1):
            if 0 <= nbr < n:
                render_indices.add(nbr)

    ordered_render = sorted(render_indices)
    ordered_cached = [i for i in range(n) if i not in render_indices]
    return {
        "total_shots": n,
        "dirty_indices": sorted(dirty),
        "render_indices": ordered_render,
        "reused_indices": ordered_cached,
        "current_hashes": current_hashes,
        "render_cmd_flags": ["--concurrency=1", "--browser-executable=chrome-headless-shell"],
        "concat_strategy": "ffmpeg -f concat -c:v copy",
    }


def _is_strict_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def validate_foley_asset(asset: Mapping[str, Any]) -> dict[str, Any]:
    """Reject lossy Freesound MP3 previews and non-commercial SFX; require house sample-rate 24-bit WAV."""
    errors: list[str] = []
    cat = str(asset.get("category", "")).strip().lower()
    if cat not in SIXTEEN_FOLEY_CATEGORIES:
        errors.append(f"unknown_foley_category:{cat}")
    fmt = str(asset.get("format", "")).strip().lower()
    if fmt != "wav":
        errors.append(f"lossy_or_invalid_format:{fmt}")
    sr = asset.get("sample_rate_hz", 0)
    if not _is_strict_int(sr) or sr != HOUSE_SAMPLE_RATE_HZ:
        errors.append(f"sample_rate_must_be_{HOUSE_SAMPLE_RATE_HZ}hz")
    bd = asset.get("bit_depth", 0)
    if not _is_strict_int(bd) or bd != 24:
        errors.append("bit_depth_must_be_24")
    lic = str(asset.get("license", "")).strip().upper()
    if lic not in PERMITTED_SFX_LICENSES:
        errors.append(f"blocked_sfx_license:{lic}")
    src_url = str(asset.get("source_url", "")).lower()
    if "freesound" in src_url and "preview" in src_url:
        errors.append("freesound_mp3_preview_blocked")
    return {"ok": len(errors) == 0, "errors": errors}


def fit_ols_beat_grid(
    beat_times_s: Sequence[float],
    cut_frames: Sequence[int],
    fps: int = 30,
    max_frame_error: int = 3,
) -> dict[str, Any]:
    """Closed-form Ordinary Least Squares fit t_k = beta0 + k * T_beat and <= 3f cut check."""
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise ValueError("fps must be a positive integer")
    if isinstance(max_frame_error, bool) or not isinstance(max_frame_error, int) or max_frame_error < 0:
        raise ValueError("max_frame_error must be a non-negative integer")
    m = len(beat_times_s)
    if m < 2:
        return {"ok": False, "errors": ["at least 2 beat timestamps required"]}
    beats: list[float] = []
    for bt in beat_times_s:
        if isinstance(bt, bool) or not math.isfinite(float(bt)):
            return {"ok": False, "errors": ["beat_times_s must contain only finite numbers"]}
        beats.append(float(bt))

    k_mean = (m - 1) / 2.0
    t_mean = sum(beats) / float(m)
    s_kk = sum((k - k_mean) ** 2 for k in range(m))
    s_kt = sum((k - k_mean) * (beats[k] - t_mean) for k in range(m))
    t_beat = s_kt / s_kk
    if not math.isfinite(t_beat) or t_beat <= 0.0:
        return {"ok": False, "errors": ["non-positive OLS beat interval"]}
    beta0 = t_mean - t_beat * k_mean

    max_err = 0
    for cf in cut_frames:
        if not _is_strict_int(cf):
            return {"ok": False, "errors": ["cut_frames must contain only integers"]}
        t_cut = float(cf) / float(fps)
        k_hat = round((t_cut - beta0) / t_beat)
        pred_frame = round((beta0 + k_hat * t_beat) * fps)
        err = abs(cf - pred_frame)
        if err > max_err:
            max_err = err

    return {
        "ok": max_err <= max_frame_error,
        "beta0_s": round(beta0, 6),
        "t_beat_s": round(t_beat, 6),
        "bpm": round(60.0 / t_beat, 2),
        "max_cut_error_frames": max_err,
        "limit_frames": max_frame_error,
    }


def check_house_loudness_gate(
    pre_limiter_dbtp: float,
    integrated_lufs: float,
    final_true_peak_dbtp: float,
    silent_master: bool = False,
) -> dict[str, Any]:
    """Check house mastering targets from shared/house-standards.json (pre-limiter, integrated LUFS, true peak)."""
    if silent_master:
        return {"ok": True, "mode": "silent_master", "issues": []}
    issues: list[str] = []
    vals = {
        "pre_limiter_dbtp": pre_limiter_dbtp,
        "integrated_lufs": integrated_lufs,
        "final_true_peak_dbtp": final_true_peak_dbtp,
    }
    for name, val in vals.items():
        if isinstance(val, bool) or not math.isfinite(float(val)):
            issues.append(f"non_finite_{name}:{val}")
    if issues:
        return {"ok": False, "mode": "mastered", "issues": issues}
    pre = float(pre_limiter_dbtp)
    lufs = float(integrated_lufs)
    tp = float(final_true_peak_dbtp)
    if pre > -6.8 + 0.05:
        issues.append(f"pre_limiter_above_target:{pre}")
    if abs(lufs - HOUSE_INTEGRATED_LUFS) > 0.8:
        issues.append(f"integrated_lufs_out_of_band:{lufs}")
    if tp > HOUSE_TRUE_PEAK_MAX_DBTP + 0.05:
        issues.append(f"true_peak_above_target:{tp}")
    return {"ok": len(issues) == 0, "mode": "mastered", "issues": issues}


def frame_to_microseconds(frame: int, fps: int = 30) -> int:
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise ValueError("fps must be a positive integer")
    return int(round(int(frame) * 1_000_000 / float(fps)))


def export_cross_os_nle_drafts(
    shots: Sequence[Mapping[str, Any]],
    fps: int = 30,
    target_os: str = "linux",
) -> dict[str, Any]:
    """Export pure-stdlib 7-track CapCut draft_content.json and OTIO JSON structures."""
    if isinstance(fps, bool) or not isinstance(fps, int) or fps <= 0:
        raise ValueError("fps must be a positive integer")
    capcut_tracks = []
    otio_tracks = []
    for tname in SEVEN_NLE_TRACKS:
        segments = []
        otio_children = []
        cursor_f = 0
        for s in shots:
            dur_f = max(1, int(s.get("dur_frames", 30)))
            start_us = frame_to_microseconds(cursor_f, fps)
            dur_us = frame_to_microseconds(dur_f, fps)
            segments.append({
                "id": f"{tname}-{s.get('id', cursor_f)}",
                "target_timerange": {"start": start_us, "duration": dur_us},
            })
            otio_children.append({
                "OTIO_SCHEMA": "Clip.1",
                "name": str(s.get("id", cursor_f)),
                "source_range": {
                    "OTIO_SCHEMA": "TimeRange.1",
                    "start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": start_us, "rate": 1_000_000},
                    "duration": {"OTIO_SCHEMA": "RationalTime.1", "value": dur_us, "rate": 1_000_000},
                },
            })
            cursor_f += dur_f
        capcut_tracks.append({"type": tname, "segments": segments})
        otio_tracks.append({"OTIO_SCHEMA": "Track.1", "name": tname, "children": otio_children})

    return {
        "target_os": target_os,
        "uses_pyjianyingdraft": False,
        "track_count": len(SEVEN_NLE_TRACKS),
        "capcut_draft_content": {
            "fps": fps,
            "tracks": capcut_tracks,
        },
        "otio_timeline": {
            "OTIO_SCHEMA": "Timeline.1",
            "name": "chaos_cut_shotcraft_timeline",
            "tracks": {"OTIO_SCHEMA": "Stack.1", "children": otio_tracks},
        },
    }


def evaluate_contact_sheet_and_qa_cap(
    raw_vlm_tokens: int,
    contact_sheet_tokens: int,
    qa_round: int,
    p0_p1_fixes: int,
) -> dict[str, Any]:
    if (
        not _is_strict_int(raw_vlm_tokens)
        or not _is_strict_int(contact_sheet_tokens)
        or not _is_strict_int(qa_round)
        or not _is_strict_int(p0_p1_fixes)
        or raw_vlm_tokens <= 0
        or contact_sheet_tokens < 0
        or qa_round < 0
        or p0_p1_fixes < 0
    ):
        raise ValueError("token counts, qa_round, and p0_p1_fixes must be valid non-negative integers (raw_vlm_tokens > 0)")
    reduction = (raw_vlm_tokens - contact_sheet_tokens) / float(raw_vlm_tokens)
    issues: list[str] = []
    if reduction < 0.70:
        issues.append(f"token_reduction_below_70pct:{reduction:.3f}")
    if qa_round > 1:
        issues.append(f"qa_round_exceeds_1:{qa_round}")
    if p0_p1_fixes > 3:
        issues.append(f"p0_p1_fixes_exceeds_3:{p0_p1_fixes}")
    return {
        "ok": len(issues) == 0,
        "token_reduction_ratio": round(reduction, 4),
        "panel_layout": "3x4",
        "issues": issues,
    }
