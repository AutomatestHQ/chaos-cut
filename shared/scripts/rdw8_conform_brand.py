#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Wave-8 Conform, B-Roll & Brand validators (#20, 0 copied upstream lines).

Includes:
- 2nd-pass verify_cut gate (EXTRA ghost-speech, MISSING, >= 0.40s interior pause,
  (seg_idx + 1) * 0.020 + 0.08s A/V drift budget) + snap_tail cut-span clamping.
- Dual hard-cut + 10fps visual-event read-only style profiler -> owner-approved rule proposal.
- Thesis-first B-roll routing (<= 60% screenshot cap).
- Unauthenticated-only yt-dlp ingest guard (forbids --cookies-from-browser / --cookies).
- 3-file brand/font-weight/WCAG (>= 7:1 ink, >= 4.5:1 muted, >= 3:1 large accent) sync validator.
"""
from __future__ import annotations

import re
from typing import Any, Mapping, Sequence


def snap_tail_span(start_s: float, end_s: float, *, max_end_s: float, tail_pad_s: float = 0.04) -> tuple[float, float]:
    """Clamp cut-span tail cleanly within [start_s, max_end_s] (#20)."""
    s = max(0.0, float(start_s))
    e = min(float(max_end_s), max(s, float(end_s) + float(tail_pad_s)))
    return (round(s, 4), round(e, 4))


def _norm_tok(w: str) -> str:
    return re.sub(r"[^\w\u0600-\u06FF]+", "", w.lower())


def verify_cut_second_pass(
    expected_segments: Sequence[Mapping[str, Any]],
    observed_words: Sequence[Mapping[str, Any]],
    *,
    max_interior_pause_s: float = 0.40,
) -> dict[str, Any]:
    """2nd-pass ASR cut verification catching EXTRA ghost-speech, MISSING words, pauses, and A/V drift (#20)."""
    extra: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    interior_pauses: list[dict[str, Any]] = []
    drift_violations: list[dict[str, Any]] = []

    obs_norm = [
        {**w, "_tok": _norm_tok(str(w.get("word") or ""))}
        for w in observed_words
        if _norm_tok(str(w.get("word") or ""))
    ]
    used_obs: set[int] = set()

    for seg_idx, seg in enumerate(expected_segments):
        s0 = float(seg["start_s"])
        s1 = float(seg["end_s"])
        drift_budget = (seg_idx + 1) * 0.020 + 0.08
        exp_tokens = [_norm_tok(t) for t in str(seg.get("text") or "").split() if _norm_tok(t)]

        in_seg = [
            (i, w) for i, w in enumerate(obs_norm)
            if float(w["start_s"]) >= s0 - drift_budget and float(w["end_s"]) <= s1 + drift_budget
        ]
        # Interior pause check
        for (_, a), (_, b) in zip(in_seg, in_seg[1:]):
            gap = float(b["start_s"]) - float(a["end_s"])
            if gap > max_interior_pause_s:
                interior_pauses.append({"seg_idx": seg_idx, "gap_s": round(gap, 3), "limit_s": max_interior_pause_s})

        # Match expected words & check segment-onset drift against first matched word only
        obs_by_tok: list[tuple[int, dict[str, Any]]] = list(in_seg)
        checked_onset = False
        for tok in exp_tokens:
            match_idx = next((k for k, (oi, w) in enumerate(obs_by_tok) if oi not in used_obs and w["_tok"] == tok), None)
            if match_idx is None:
                missing.append({"seg_idx": seg_idx, "word": tok})
            else:
                oi, w = obs_by_tok[match_idx]
                used_obs.add(oi)
                if not checked_onset and "expected_start_s" in seg:
                    checked_onset = True
                    drift = abs(float(w["start_s"]) - float(seg["expected_start_s"]))
                    if drift > drift_budget:
                        drift_violations.append({"seg_idx": seg_idx, "drift_s": round(drift, 4), "budget_s": round(drift_budget, 4)})

    for i, w in enumerate(obs_norm):
        if i not in used_obs:
            extra.append({"word": w.get("word"), "start_s": w.get("start_s"), "end_s": w.get("end_s")})

    ok = not extra and not missing and not interior_pauses and not drift_violations
    return {
        "ok": ok,
        "extra_ghost_speech": extra,
        "missing_words": missing,
        "interior_pauses": interior_pauses,
        "drift_violations": drift_violations,
    }


def profile_style_readonly(
    hard_cut_times_s: Sequence[float],
    visual_event_times_s: Sequence[float],
    *,
    duration_s: float,
    sample_fps: float = 10.0,
) -> dict[str, Any]:
    """Read-only dual hard-cut + 10fps visual-event style profiler emitting an owner-approved rule proposal (#20)."""
    if duration_s <= 0:
        raise ValueError("duration_s must be positive")
    cut_rate = len(hard_cut_times_s) / float(duration_s)
    event_rate = len(visual_event_times_s) / float(duration_s)
    return {
        "read_only": True,
        "requires_owner_approval": True,
        "sample_fps": float(sample_fps),
        "hard_cuts_per_sec": round(cut_rate, 4),
        "visual_events_per_sec": round(event_rate, 4),
        "proposal": {
            "target_cut_cadence_s": round(1.0 / cut_rate, 2) if cut_rate > 0 else round(duration_s, 2),
            "target_visual_change_s": round(1.0 / event_rate, 2) if event_rate > 0 else round(duration_s, 2),
        },
    }


def validate_thesis_broll_mix(beats: Sequence[Mapping[str, Any]], *, max_screenshot_frac: float = 0.60) -> dict[str, Any]:
    """Enforce thesis-first B-roll routing with <= 60% screenshot cap (#20)."""
    total = len(beats)
    if total == 0:
        return {"ok": True, "screenshot_frac": 0.0, "total": 0}
    shots = sum(1 for b in beats if str(b.get("asset_kind") or "").lower() == "screenshot")
    frac = shots / float(total)
    return {"ok": frac <= max_screenshot_frac + 1e-9, "screenshot_frac": round(frac, 4), "limit": max_screenshot_frac, "total": total}


def validate_ytdlp_unauthenticated_args(argv: Sequence[str]) -> dict[str, Any]:
    """Enforce unauthenticated-only yt-dlp policy; reject browser cookie or credential flags (#20)."""
    banned_prefixes = ("--cookies-from-browser", "--cookies", "--username", "--password", "--netrc")
    bad = [a for a in argv if any(a == p or a.startswith(p + "=") for p in banned_prefixes)]
    if bad:
        raise PermissionError(f"Unauthenticated-only yt-dlp policy violated: {bad}")
    return {"ok": True, "argv": list(argv)}


def _rel_lum(hex_color: str) -> float:
    h = hex_color.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    rgb = [int(h[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def wcag_contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1, l2 = _rel_lum(fg_hex), _rel_lum(bg_hex)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def validate_three_file_brand_wcag(
    brand_files: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Verify 3-file brand/font-weight sync and WCAG (>=7:1 ink, >=4.5:1 muted, >=3:1 large accent) (#20)."""
    errors: list[str] = []
    if len(brand_files) != 3:
        errors.append(f"expected 3 synced brand files, got {len(brand_files)}")
    if brand_files:
        ref_bg = str((brand_files[0].get("colors") or {}).get("bg") or "").upper()
        ref_weights = dict(brand_files[0].get("font_weights") or {})
        for idx, doc in enumerate(brand_files):
            colors = doc.get("colors") or {}
            bg = str(colors.get("bg") or "").upper()
            if bg != ref_bg:
                errors.append(f"file[{idx}] bg mismatch {bg} != {ref_bg}")
            if dict(doc.get("font_weights") or {}) != ref_weights:
                errors.append(f"file[{idx}] font_weights drift from file[0]")
            for role, floor in (("ink", 7.0), ("muted", 4.5), ("accent", 3.0)):
                col = colors.get(role)
                if col and bg:
                    ratio = wcag_contrast_ratio(str(col), bg)
                    if ratio < floor:
                        errors.append(f"file[{idx}] {role} ({col}) on {bg}: WCAG {ratio:.2f}:1 < {floor}:1")
    return {"ok": not errors, "errors": errors}
