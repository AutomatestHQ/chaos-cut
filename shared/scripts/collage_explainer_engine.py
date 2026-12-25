#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room torn-paper collage explainer engine for ChaosCut (0 upstream lines copied)."""

from __future__ import annotations

import argparse
from collections import OrderedDict
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import random
import re
import sys
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

__all__ = [
    "NARRATIVE_ARCS_14",
    "PAPER_STYLE_WORLDS_10",
    "EASINGS",
    "ShadowCache",
    "generate_torn_paper_mask",
    "box_blur_alpha",
    "ease",
    "quantize_stop_motion_time",
    "validate_arc_plan",
    "resolve_style_world",
    "build_dual_plate_host_filtergraph",
    "compute_bilingual_stepper_hud",
]

_KEY_HEX_RE = re.compile(r"^0x[0-9A-Fa-f]{6}$")
_BIDI_AND_ZW_RE = re.compile(r"[\u200B\u200C\u200D\u2060\uFEFF\u202A-\u202E\u2066-\u2069]")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1F\x7F]")
_CLOUD_LOCKIN_KEYS = frozenset({"atlascloud_api_key", "atlas_cloud_api_key", "cloud_provider"})
_VALID_BEAT_MODES = frozenset({"A", "B", "C", "Host"})
_MAX_MASK_DIM = 4096
_MAX_FPS = 10000

NARRATIVE_ARCS_14: Dict[str, Dict[str, Any]] = {
    "hook_payoff": {"label": "Hook-Payoff", "beats": [
        {"id": "hook", "mode": "A", "ratio": 0.14}, {"id": "setup", "mode": "B", "ratio": 0.28},
        {"id": "tension", "mode": "C", "ratio": 0.30}, {"id": "payoff", "mode": "A", "ratio": 0.28},
    ]},
    "pas": {"label": "Problem-Agitate-Solve", "beats": [
        {"id": "problem", "mode": "A", "ratio": 0.20}, {"id": "agitate", "mode": "B", "ratio": 0.35},
        {"id": "solve", "mode": "C", "ratio": 0.45},
    ]},
    "bab": {"label": "Before-After-Bridge", "beats": [
        {"id": "before", "mode": "B", "ratio": 0.30}, {"id": "after", "mode": "C", "ratio": 0.30},
        {"id": "bridge", "mode": "A", "ratio": 0.40},
    ]},
    "aida": {"label": "AIDA", "beats": [
        {"id": "attention", "mode": "A", "ratio": 0.15}, {"id": "interest", "mode": "B", "ratio": 0.30},
        {"id": "desire", "mode": "C", "ratio": 0.35}, {"id": "action", "mode": "Host", "ratio": 0.20},
    ]},
    "storybrand": {"label": "StoryBrand 7-Beat", "beats": [
        {"id": "hero", "mode": "A", "ratio": 0.12}, {"id": "problem", "mode": "B", "ratio": 0.16},
        {"id": "guide", "mode": "Host", "ratio": 0.14}, {"id": "plan", "mode": "C", "ratio": 0.18},
        {"id": "cta", "mode": "A", "ratio": 0.12}, {"id": "stakes", "mode": "B", "ratio": 0.12},
        {"id": "success", "mode": "Host", "ratio": 0.16},
    ]},
    "how_it_works": {"label": "How It Works", "beats": [
        {"id": "hook", "mode": "A", "ratio": 0.12}, {"id": "step_1", "mode": "C", "ratio": 0.24},
        {"id": "step_2", "mode": "C", "ratio": 0.24}, {"id": "step_3", "mode": "B", "ratio": 0.22},
        {"id": "recap", "mode": "Host", "ratio": 0.18},
    ]},
    "timeline": {"label": "Chronological Timeline", "beats": [
        {"id": "anchor", "mode": "A", "ratio": 0.14}, {"id": "era_1", "mode": "B", "ratio": 0.22},
        {"id": "era_2", "mode": "C", "ratio": 0.22}, {"id": "era_3", "mode": "B", "ratio": 0.22},
        {"id": "now", "mode": "Host", "ratio": 0.20},
    ]},
    "man_in_hole": {"label": "Man in a Hole", "beats": [
        {"id": "comfort", "mode": "B", "ratio": 0.18}, {"id": "drop", "mode": "A", "ratio": 0.24},
        {"id": "climb", "mode": "C", "ratio": 0.34}, {"id": "higher", "mode": "Host", "ratio": 0.24},
    ]},
    "story_spine": {"label": "Pixar Story Spine", "beats": [
        {"id": "once", "mode": "B", "ratio": 0.14}, {"id": "every_day", "mode": "B", "ratio": 0.14},
        {"id": "one_day", "mode": "A", "ratio": 0.18}, {"id": "because", "mode": "C", "ratio": 0.20},
        {"id": "until", "mode": "C", "ratio": 0.18}, {"id": "ever_since", "mode": "Host", "ratio": 0.16},
    ]},
    "origin": {"label": "Origin Story", "beats": [
        {"id": "spark", "mode": "A", "ratio": 0.16}, {"id": "constraint", "mode": "B", "ratio": 0.24},
        {"id": "breakthrough", "mode": "C", "ratio": 0.34}, {"id": "today", "mode": "Host", "ratio": 0.26},
    ]},
    "myth_buster": {"label": "Myth Buster", "beats": [
        {"id": "myth", "mode": "A", "ratio": 0.20}, {"id": "why_believed", "mode": "B", "ratio": 0.20},
        {"id": "evidence", "mode": "C", "ratio": 0.38}, {"id": "verdict", "mode": "Host", "ratio": 0.22},
    ]},
    "listicle": {"label": "Rapid Listicle", "beats": [
        {"id": "hook", "mode": "A", "ratio": 0.12}, {"id": "item_1", "mode": "C", "ratio": 0.22},
        {"id": "item_2", "mode": "B", "ratio": 0.22}, {"id": "item_3", "mode": "C", "ratio": 0.22},
        {"id": "close", "mode": "Host", "ratio": 0.22},
    ]},
    "three_act": {"label": "Three-Act Structure", "beats": [
        {"id": "act_1_setup", "mode": "A", "ratio": 0.25}, {"id": "act_2_confront", "mode": "C", "ratio": 0.50},
        {"id": "act_3_resolve", "mode": "Host", "ratio": 0.25},
    ]},
    "story_circle": {"label": "8-Step Story Circle", "beats": [
        {"id": "you", "mode": "B", "ratio": 0.12}, {"id": "need", "mode": "A", "ratio": 0.12},
        {"id": "go", "mode": "C", "ratio": 0.12}, {"id": "search", "mode": "B", "ratio": 0.14},
        {"id": "find", "mode": "C", "ratio": 0.14}, {"id": "take", "mode": "A", "ratio": 0.12},
        {"id": "return", "mode": "B", "ratio": 0.12}, {"id": "change", "mode": "Host", "ratio": 0.12},
    ]},
}

PAPER_STYLE_WORLDS_10: Dict[str, Dict[str, Any]] = {
    "newsprint-editorial":   {"paper_bg": "#EFECE6", "ink": "#18181B", "accent": "#C83E2B", "tear_px": 7,  "roughness": 0.50, "grain": 0.18},
    "swiss-grid-cutout":     {"paper_bg": "#F7F8FA", "ink": "#0F172A", "accent": "#0057FF", "tear_px": 4,  "roughness": 0.30, "grain": 0.08},
    "zine-halftone":         {"paper_bg": "#F3EED9", "ink": "#111111", "accent": "#E11D48", "tear_px": 10, "roughness": 0.72, "grain": 0.24},
    "constructivist-poster": {"paper_bg": "#ECE6D8", "ink": "#1C1917", "accent": "#B91C1C", "tear_px": 5,  "roughness": 0.38, "grain": 0.14},
    "archival-blueprint":    {"paper_bg": "#0F2942", "ink": "#E6F1FF", "accent": "#38BDF8", "tear_px": 6,  "roughness": 0.42, "grain": 0.16},
    "warm-craft-scrapbook":  {"paper_bg": "#E9DCC9", "ink": "#2C221E", "accent": "#B45309", "tear_px": 11, "roughness": 0.68, "grain": 0.22},
    "monochrome-ink":        {"paper_bg": "#F2F2F2", "ink": "#0A0A0A", "accent": "#52525B", "tear_px": 6,  "roughness": 0.52, "grain": 0.15},
    "retro-printshop":       {"paper_bg": "#EDE0C8", "ink": "#231F20", "accent": "#0F766E", "tear_px": 9,  "roughness": 0.60, "grain": 0.20},
    "deco-engraving":        {"paper_bg": "#151922", "ink": "#F8FAFC", "accent": "#D4AF37", "tear_px": 5,  "roughness": 0.35, "grain": 0.12},
    "quantum-paper-dark":    {"paper_bg": "#0B1020", "ink": "#E2E8F0", "accent": "#22D3EE", "tear_px": 8,  "roughness": 0.55, "grain": 0.14},
}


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


def _validate_alpha_mask(mask: Sequence[Sequence[int]], name: str) -> tuple[int, int]:
    if isinstance(mask, (str, bytes)):
        raise ValueError(f"{name} must be a 2D sequence of ints")
    h = len(mask)
    if h > _MAX_MASK_DIM:
        raise ValueError(f"{name} height exceeds {_MAX_MASK_DIM}")
    w = len(mask[0]) if h else 0
    if w > _MAX_MASK_DIM:
        raise ValueError(f"{name} width exceeds {_MAX_MASK_DIM}")
    for y, row in enumerate(mask):
        if isinstance(row, (str, bytes)) or len(row) != w:
            raise ValueError(f"Ragged or invalid row at index {y} in {name}")
        for x, px in enumerate(row):
            if isinstance(px, bool) or not isinstance(px, int) or not (0 <= px <= 255):
                raise ValueError(f"Mask pixel at ({y},{x}) must be int in [0, 255], got {px!r}")
    return h, w


def _scan_cloud_lockin(obj: Any, idx: int, errors: List[str], depth: int = 0) -> None:
    if depth > 32:
        errors.append(f"beat_nesting_depth_exceeded:{idx}")
        return
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            if isinstance(k, str):
                kl = k.strip().lower()
                if kl in _CLOUD_LOCKIN_KEYS or "atlascloud" in kl:
                    errors.append(f"cloud_lockin_forbidden:{idx}:{k}")
            _scan_cloud_lockin(v, idx, errors, depth + 1)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _scan_cloud_lockin(item, idx, errors, depth + 1)
    elif isinstance(obj, str):
        if "atlascloud" in obj.lower():
            errors.append(f"cloud_lockin_forbidden:{idx}:value")


def _strip_ass_override_tags(text: str) -> str:
    """Strip libass {...} override blocks containing '\\' on a single line in O(N) time."""
    out: List[str] = []
    open_braces: List[int] = []
    in_ass_pos: Optional[int] = None
    for ch in text:
        if ch in ("\n", "\r"):
            open_braces.clear()
            in_ass_pos = None
            out.append(ch)
            continue
        if ch == "{":
            if in_ass_pos is None:
                open_braces.append(len(out))
            out.append(ch)
        elif ch == "\\" and open_braces and in_ass_pos is None:
            in_ass_pos = open_braces[-1]
            out.append(ch)
        elif ch == "}":
            if in_ass_pos is not None:
                del out[in_ass_pos:]
                open_braces.pop()
                in_ass_pos = None
            elif open_braces:
                open_braces.pop()
                out.append(ch)
            else:
                out.append(ch)
        else:
            out.append(ch)
    return "".join(out)


def _sanitize_hud_text(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    cleaned = _CTRL_CHARS_RE.sub("", value)
    cleaned = _BIDI_AND_ZW_RE.sub("", cleaned)
    cleaned = _strip_ass_override_tags(cleaned)
    cleaned = " ".join(cleaned.split())
    if not cleaned:
        raise ValueError(f"{name} must be non-empty after sanitization")
    return cleaned


def resolve_style_world(config: Mapping[str, Any]) -> Dict[str, Any]:
    """Resolve single canonical `style_world` key and reject split keys."""
    if not isinstance(config, Mapping):
        raise ValueError("config must be a mapping")
    if "theme" in config or "collage_style" in config:
        raise ValueError("Split keys ('theme'/'collage_style') disallowed; use 'style_world'.")
    key = config.get("style_world", "quantum-paper-dark")
    if not isinstance(key, str):
        raise ValueError("style_world must be a string")
    if key not in PAPER_STYLE_WORLDS_10:
        raise KeyError(f"Unknown style_world: {key!r}")
    return {"style_world": key, **PAPER_STYLE_WORLDS_10[key]}


def validate_arc_plan(
    arc_id: str,
    beats: Iterable[Mapping[str, Any]],
    source_aroll_ids: Optional[Iterable[str]] = None,
    hook_max_s: Optional[float] = None,
) -> Dict[str, Any]:
    if isinstance(beats, (str, bytes, Mapping)):
        raise ValueError("beats must be a sequence/iterable of beat mappings")
    if source_aroll_ids is not None and isinstance(source_aroll_ids, (str, bytes, Mapping)):
        raise ValueError("source_aroll_ids must be an iterable of ID strings, not a bare string/mapping")
    beat_list = list(beats)

    cfg = house_standards.get("explainer.collage_explainer")
    max_hook = _as_finite_float(cfg["hook_max_s"] if hook_max_s is None else hook_max_s, "hook_max_s")
    if max_hook <= 0.0:
        raise ValueError("hook_max_s must be positive")
    errors: List[str] = []
    if not isinstance(arc_id, str) or arc_id not in NARRATIVE_ARCS_14:
        errors.append(f"unknown_arc:{arc_id}")
    if not beat_list:
        return {"ok": False, "errors": errors + ["empty_beats"], "arc_id": arc_id, "beat_count": 0}
    total_dur = 0.0
    prev_cam: Optional[str] = None
    seen_aroll: set[str] = set()
    for idx, beat in enumerate(beat_list):
        if not isinstance(beat, Mapping):
            errors.append(f"invalid_beat:{idx}")
            continue
        _scan_cloud_lockin(beat, idx, errors)
        try:
            dur = _as_finite_float(beat.get("duration_s", 0.0), f"beats[{idx}].duration_s")
        except ValueError:
            errors.append(f"beat_invalid_duration:{idx}")
            dur = 0.0
        if idx == 0:
            if dur <= 0.0:
                errors.append("beat1_nonpositive_duration")
            elif dur > max_hook:
                errors.append(f"beat1_hook_exceeds_max:{dur:.2f}>{max_hook:.2f}")
        elif dur <= 0.0:
            errors.append(f"beat_nonpositive_duration:{idx}")
        total_dur += max(0.0, dur)

        raw_mode = beat.get("mode", "B")
        mode = raw_mode.strip() if isinstance(raw_mode, str) else ""
        if mode not in _VALID_BEAT_MODES:
            errors.append(f"invalid_beat_mode:{idx}:{raw_mode!r}")

        cam = beat.get("camera_move")
        if cam is not None:
            if not isinstance(cam, str) or not cam.strip():
                errors.append(f"invalid_camera_move:{idx}")
            else:
                cam_norm = cam.strip().casefold()
                if prev_cam is not None and cam_norm == prev_cam:
                    errors.append(f"adjacent_camera_repeat:{idx}:{cam_norm}")
                prev_cam = cam_norm

        if mode == "C" and cfg.get("require_anchor_freeze_on_croll", True) and beat.get("anchor_freeze") is not True:
            errors.append(f"croll_missing_anchor_freeze:{idx}")
        if mode == "A":
            seen_aroll.add(str(beat.get("id", f"beat_{idx}")))

        wm_raw = beat.get("watermark", None)
        if wm_raw not in (None, False, ""):
            wm_str = _CTRL_CHARS_RE.sub("", str(wm_raw)).strip()
            if (wm_str or wm_raw is True) and cfg.get("forbid_vendor_watermark", True):
                errors.append(f"vendor_watermark_forbidden:{idx}:{wm_str or 'true'}")

    if not math.isfinite(total_dur):
        errors.append("total_duration_overflow")
        safe_total = 0.0
    else:
        safe_total = round(total_dur, 4)

    if source_aroll_ids is not None and cfg.get("forbid_dropped_aroll_beats", True):
        dropped = sorted({str(x) for x in source_aroll_ids} - seen_aroll)
        if dropped:
            errors.append(f"dropped_aroll_beats:{','.join(dropped)}")
    return {
        "ok": not errors,
        "errors": errors,
        "arc_id": arc_id,
        "beat_count": len(beat_list),
        "total_duration_s": safe_total,
    }


def _midpoint_displacement_1d(
    length: int, amplitude: float, roughness: float, rng: random.Random, subdivisions: int = 5
) -> List[float]:
    if length <= 1 or amplitude <= 0.0:
        return [0.0] * max(length, 1)
    pts, amp = [0.0, 0.0], amplitude
    for _ in range(subdivisions):
        nxt = [pts[0]]
        for i in range(len(pts) - 1):
            nxt.extend([0.5 * (pts[i] + pts[i + 1]) + rng.uniform(-amp, amp), pts[i + 1]])
        pts = nxt
        amp *= max(0.25, min(0.85, roughness))
    n = len(pts) - 1
    out: List[float] = []
    for i in range(length):
        pos = (i / max(length - 1, 1)) * n
        lo = int(math.floor(pos))
        hi = min(lo + 1, n)
        val = pts[lo] * (1.0 - (pos - lo)) + pts[hi] * (pos - lo)
        out.append(max(0.0, min(amplitude, 0.5 * amplitude + 0.5 * val)))
    return out


def generate_torn_paper_mask(
    width: int, height: int, tear_px: int = 8, roughness: float = 0.55, seed: int = 0
) -> List[List[int]]:
    """Deterministic seeded width x height deckle-edge alpha mask (0..255), pure stdlib."""
    w = _as_int(width, "width")
    h = _as_int(height, "height")
    tear = _as_int(tear_px, "tear_px")
    rough = _as_finite_float(roughness, "roughness")
    seed_i = _as_int(seed, "seed")
    if not (1 <= w <= _MAX_MASK_DIM) or not (1 <= h <= _MAX_MASK_DIM):
        raise ValueError(f"width/height must be in [1, {_MAX_MASK_DIM}]")
    if tear < 0:
        raise ValueError("tear_px must be >= 0")
    if not (0.0 <= rough <= 1.0):
        raise ValueError("roughness must be in [0.0, 1.0]")
    rng = random.Random(seed_i)
    amp = float(min(tear, max(0, min(w, h) // 4)))
    top = _midpoint_displacement_1d(w, amp, rough, rng)
    bottom = _midpoint_displacement_1d(w, amp, rough, rng)
    left = _midpoint_displacement_1d(h, amp, rough, rng)
    right = _midpoint_displacement_1d(h, amp, rough, rng)
    mask: List[List[int]] = []
    for y in range(h):
        row = [0] * w
        ly, ry = left[y], w - 1 - right[y]
        for x in range(w):
            ty, by = top[x], h - 1 - bottom[x]
            if ly <= x <= ry and ty <= y <= by:
                d = min(x - ly, ry - x, y - ty, by - y)
                row[x] = 255 if d >= 1.0 else max(0, min(255, int(round(d * 255.0))))
        mask.append(row)
    return mask


def box_blur_alpha(mask: Sequence[Sequence[int]], radius: int = 2) -> List[List[int]]:
    rad = _as_int(radius, "radius")
    if rad < 0:
        raise ValueError("radius must be >= 0")
    h, w = _validate_alpha_mask(mask, "mask")
    if rad == 0 or h == 0 or w == 0:
        return [list(r) for r in mask]
    horiz = [
        [
            sum(mask[y][max(0, x - rad):min(w, x + rad + 1)]) / (min(w - 1, x + rad) - max(0, x - rad) + 1)
            for x in range(w)
        ]
        for y in range(h)
    ]
    return [
        [
            max(0, min(255, int(round(
                sum(horiz[yy][x] for yy in range(max(0, y - rad), min(h, y + rad + 1)))
                / (min(h - 1, y + rad) - max(0, y - rad) + 1)
            ))))
            for x in range(w)
        ]
        for y in range(h)
    ]


class ShadowCache:
    """Once-per-layer bounded LRU drop-shadow cache (O(1) hit vs per-frame blur)."""

    def __init__(self, max_entries: int = 256) -> None:
        cap = _as_int(max_entries, "max_entries")
        if cap <= 0:
            raise ValueError("max_entries must be positive")
        self._max_entries = cap
        self._store: "OrderedDict[str, List[List[int]]]" = OrderedDict()
        self.build_count = 0
        self.hit_count = 0

    def get_or_build(
        self, layer_id: str, mask: Sequence[Sequence[int]], blur_radius: int = 3, opacity: float = 0.42
    ) -> List[List[int]]:
        if not isinstance(layer_id, str) or not layer_id.strip():
            raise ValueError("layer_id must be a non-empty string")
        rad = _as_int(blur_radius, "blur_radius")
        op = _as_finite_float(opacity, "opacity")
        if rad < 0 or not (0.0 <= op <= 1.0):
            raise ValueError("blur_radius must be >= 0 and opacity in [0.0, 1.0]")
        h, w = _validate_alpha_mask(mask, "mask")
        hasher = hashlib.sha256()
        lid = layer_id.encode("utf-8")
        hasher.update(f"{len(lid)}:".encode("ascii") + lid + f"\0{h}x{w}:{rad}:{op.hex()}\0".encode("ascii"))
        for row in mask:
            hasher.update(bytes(row))
        key = hasher.hexdigest()[:24]
        if key in self._store:
            self.hit_count += 1
            self._store.move_to_end(key)
            return self._store[key]
        blurred = box_blur_alpha(mask, radius=rad)
        shadow = [[max(0, min(255, int(round(px * op)))) for px in r] for r in blurred]
        self._store[key] = shadow
        while len(self._store) > self._max_entries:
            self._store.popitem(last=False)
        self.build_count += 1
        return shadow


def _ease_bounce(t: float) -> float:
    n1, d1 = 7.5625, 2.75
    if t < 1.0 / d1:
        return n1 * t * t
    if t < 2.0 / d1:
        t -= 1.5 / d1
        return n1 * t * t + 0.75
    if t < 2.5 / d1:
        t -= 2.25 / d1
        return n1 * t * t + 0.9375
    t -= 2.625 / d1
    return n1 * t * t + 0.984375


EASINGS: Dict[str, Callable[[float], float]] = {
    "linear": lambda t: t,
    "smooth": lambda t: t * t * (3.0 - 2.0 * t),
    "out_cubic": lambda t: 1.0 - (1.0 - t) ** 3,
    "back_overshoot": lambda t: 1.0 + 2.70158 * (t - 1.0) ** 3 + 1.70158 * (t - 1.0) ** 2,
    "bounce": _ease_bounce,
}


def ease(name: str, t: float) -> float:
    if name not in EASINGS:
        raise KeyError(f"Unknown easing: {name!r}")
    t_val = _as_finite_float(t, "t")
    return EASINGS[name](max(0.0, min(1.0, t_val)))


def quantize_stop_motion_time(
    t_s: float, master_fps: Optional[int] = None, posterize_fps: Optional[int] = None
) -> float:
    """Snap collage holds to `posterize_fps` inside a `master_fps` CFR timeline."""
    cfg = house_standards.get("explainer.collage_explainer")
    mfps = _as_int(cfg["master_fps"] if master_fps is None else master_fps, "master_fps")
    pfps = _as_int(cfg["posterize_fps"] if posterize_fps is None else posterize_fps, "posterize_fps")
    t_val = _as_finite_float(t_s, "t_s")
    if not (1 <= mfps <= _MAX_FPS) or not (1 <= pfps <= _MAX_FPS) or pfps > mfps or t_val < 0.0:
        raise ValueError("Invalid fps or negative time")
    try:
        scaled = t_val * pfps
        if not math.isfinite(scaled):
            raise ValueError("t_s * posterize_fps overflow")
        step = math.floor(scaled + 1e-9)
        master_frame = (step * mfps) // pfps
        out = master_frame / float(mfps)
    except OverflowError as exc:
        raise ValueError("stop-motion time quantization overflow") from exc
    if not math.isfinite(out):
        raise ValueError("quantized time overflow")
    return round(out, 6)


def build_dual_plate_host_filtergraph(
    key_hex: str = "0x00B140",
    similarity: float = 0.20,
    blend: float = 0.06,
    despill_mix: float = 0.5,
    target_lufs: Optional[float] = None,
    true_peak_dbtp: Optional[float] = None,
    allow_clipping_volume_boost: bool = False,
) -> Dict[str, Any]:
    if not isinstance(allow_clipping_volume_boost, bool):
        raise ValueError("allow_clipping_volume_boost must be a bool")
    if allow_clipping_volume_boost:
        raise ValueError("Single-pass volume=1.4 clipping boost is banned; use master_linear.sh.")
    if not isinstance(key_hex, str) or not _KEY_HEX_RE.fullmatch(key_hex):
        raise ValueError(f"Invalid key_hex (expected 0xRRGGBB): {key_hex!r}")
    sim = _as_finite_float(similarity, "similarity")
    bld = _as_finite_float(blend, "blend")
    dsp = _as_finite_float(despill_mix, "despill_mix")
    if not (0.0 <= sim <= 1.0 and 0.0 <= bld <= 1.0 and 0.0 <= dsp <= 1.0):
        raise ValueError("similarity, blend, and despill_mix must be in [0.0, 1.0]")

    house_lufs = float(house_standards.get("loudness.integrated_lufs"))
    house_tp = float(house_standards.get("loudness.true_peak_max_dbtp"))
    house_tol = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
    house_lim_db = float(house_standards.get("loudness.limiter_dbfs"))
    auto_level = bool(house_standards.get("loudness.alimiter_auto_level"))

    lufs = _as_finite_float(house_lufs if target_lufs is None else target_lufs, "target_lufs")
    tp = _as_finite_float(house_tp if true_peak_dbtp is None else true_peak_dbtp, "true_peak_dbtp")
    if abs(lufs - house_lufs) > house_tol + 1e-9:
        raise ValueError(
            f"target_lufs must be within {house_lufs:.1f} +/- {house_tol:.1f} LUFS, got {lufs}"
        )
    if tp > house_tp + 1e-9:
        raise ValueError(f"true_peak_dbtp must be <= {house_tp:.1f} dBTP, got {tp}")
    if auto_level:
        raise ValueError("loudness.alimiter_auto_level must remain False (level=0 bus lock)")
    return {
        "video_filter": f"colorkey={key_hex}:{sim:.2f}:{bld:.2f},despill=type=green:mix={dsp:.1f}",
        "voice_command": "python3 shared/scripts/podcast_voice_isolator.py --studio-dereverb",
        "bgm_policy": "bgm-vocal-pocket-mix",
        "mastering_command": (
            f"bash skills/loudness-mastering/scripts/master_linear.sh "
            f"--target-i {lufs:.1f} --limit-db {house_lim_db:.1f}"
        ),
        "target_lufs": lufs,
        "true_peak_dbtp": tp,
        "alimiter_auto_level": False,
        "forbid_vendor_watermark": True,
        "forbid_volume_boost_1_4": True,
    }


@dataclass(frozen=True)
class PillSlot:
    index: int
    label: str
    x: int
    y: int
    w: int
    h: int
    active: bool


def compute_bilingual_stepper_hud(
    total_pills: int,
    active_index: int,
    rtl_badge: str,
    ltr_identifier: str,
    canvas_w: Optional[int] = None,
    canvas_h: Optional[int] = None,
    safe_x_min: Optional[int] = None,
    safe_x_max: Optional[int] = None,
    safe_y_min: Optional[int] = None,
    safe_y_max: Optional[int] = None,
    max_pills: Optional[int] = None,
) -> Dict[str, Any]:
    """Compute RTL+LTR stepper pill HUD strictly inside house safe_zones_1080x1920 (x <= 936, y <= 1500)."""
    sz = house_standards.get("safe_zones_1080x1920")
    stepper = house_standards.get("shorts_formula.rapid_catalog.n_pill_stepper")
    deliv = house_standards.get("delivery")

    cw = _as_int(deliv["short_width"] if canvas_w is None else canvas_w, "canvas_w")
    ch = _as_int(deliv["short_height"] if canvas_h is None else canvas_h, "canvas_h")
    if cw <= 0 or ch <= 0:
        raise ValueError("canvas_w and canvas_h must be positive")

    safe_right_margin = _as_int(sz["right"], "safe_zones_1080x1920.right")
    safe_left_margin = _as_int(sz["left"], "safe_zones_1080x1920.left")
    safe_top_margin = _as_int(sz["top"], "safe_zones_1080x1920.top")
    safe_bottom_margin = _as_int(sz["bottom"], "safe_zones_1080x1920.bottom")

    house_x_max = cw - safe_right_margin
    house_y_max = ch - safe_bottom_margin
    house_max_pills = _as_int(stepper["max_pills"], "house.max_pills")

    x_min = _as_int(stepper["safe_x_min_px"] if safe_x_min is None else safe_x_min, "safe_x_min")
    x_max_default = min(_as_int(stepper["safe_x_max_px"], "safe_x_max_px"), house_x_max)
    x_max = x_max_default if safe_x_max is None else _as_int(safe_x_max, "safe_x_max")
    y_min = _as_int(stepper["safe_y_min_px"] if safe_y_min is None else safe_y_min, "safe_y_min")
    y_max_default = min(_as_int(stepper["safe_y_max_px"], "safe_y_max_px"), house_y_max)
    y_max = y_max_default if safe_y_max is None else _as_int(safe_y_max, "safe_y_max")
    cap_pills = _as_int(house_max_pills if max_pills is None else max_pills, "max_pills")
    n_pills = _as_int(total_pills, "total_pills")
    active = _as_int(active_index, "active_index")

    if not (1 <= cap_pills <= house_max_pills):
        raise ValueError(f"max_pills must be in [1, {house_max_pills}], got {cap_pills}")
    if not (1 <= n_pills <= cap_pills) or not (1 <= active <= n_pills):
        raise ValueError("Invalid pill count or active index")
    if x_min < safe_left_margin or x_max > house_x_max or x_min >= x_max:
        raise ValueError(
            f"Horizontal bounds [{x_min}, {x_max}] violate house safe zone [{safe_left_margin}, {house_x_max}]"
        )
    if y_min < safe_top_margin or y_max > house_y_max or y_min >= y_max:
        raise ValueError(
            f"Vertical bounds [{y_min}, {y_max}] violate house safe zone [{safe_top_margin}, {house_y_max}]"
        )

    rtl_clean = _sanitize_hud_text(rtl_badge, "rtl_badge")
    ltr_clean = _sanitize_hud_text(ltr_identifier, "ltr_identifier")

    usable_w = x_max - x_min
    gap, pill_h = 10, 44
    pill_w = (usable_w - gap * (n_pills - 1)) // n_pills
    if pill_w < 36:
        raise ValueError(f"Insufficient horizontal space for {n_pills} pills")
    pills = [
        PillSlot(i, f"{i:02d}", x_min + (i - 1) * (pill_w + gap), y_min, pill_w, pill_h, i == active).__dict__
        for i in range(1, n_pills + 1)
    ]
    badge_y, badge_h, half_gap = y_min + pill_h + 18, 52, 12
    rtl_w = int(round(usable_w * 0.44))
    ltr_w = usable_w - rtl_w - half_gap
    if ltr_w < 36 or rtl_w < 36:
        raise ValueError("Insufficient horizontal space for bilingual badges")
    if badge_y + badge_h > y_max:
        raise ValueError("Bilingual stepper HUD exceeds vertical safe zone")
    return {
        "canvas": {"w": cw, "h": ch},
        "safe_zone": {"x_min": x_min, "x_max": x_max, "y_min": y_min, "y_max": y_max},
        "pills": pills,
        "rtl_badge": {
            "text": f"\u2067{rtl_clean}\u2069",
            "dir": "rtl",
            "x": x_min + ltr_w + half_gap,
            "y": badge_y,
            "w": rtl_w,
            "h": badge_h,
        },
        "ltr_identifier": {
            "text": f"\u2066{ltr_clean}\u2069",
            "dir": "ltr",
            "x": x_min,
            "y": badge_y,
            "w": ltr_w,
            "h": badge_h,
        },
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    p = argparse.ArgumentParser(description="ChaosCut clean-room collage explainer engine")
    p.add_argument("--list-arcs", action="store_true")
    p.add_argument("--list-styles", action="store_true")
    p.add_argument("--stepper-demo", action="store_true")
    args = p.parse_args(argv)
    if args.list_arcs:
        print(json.dumps(sorted(NARRATIVE_ARCS_14.keys()), indent=2))
    elif args.list_styles:
        print(json.dumps(sorted(PAPER_STYLE_WORLDS_10.keys()), indent=2))
    elif args.stepper_demo:
        print(json.dumps(compute_bilingual_stepper_hud(7, 1, "إضافات", "plugins"), ensure_ascii=False, indent=2))
    else:
        print(json.dumps({"arcs": len(NARRATIVE_ARCS_14), "style_worlds": len(PAPER_STYLE_WORLDS_10)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
