# SPDX-License-Identifier: MIT
"""Clean-room Before/After UI border-elimination split-explainer scene compiler for ChaosCut."""
from __future__ import annotations

import html
import math
from pathlib import Path
import re
import sys
from typing import Any, Mapping, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import _cut3_hardening as _h  # noqa: E402

_HOUSE_LOUDNESS = _h.load_house_loudness_defaults()

FPS_DEFAULT = 30
SHORT_CENTER_9_16 = (540, 960)
RIGHT_RAIL_SAFE_X = 772
LOUDNESS_TARGET_LUFS = _HOUSE_LOUDNESS["integrated_lufs"]
TRUE_PEAK_CEILING_DBTP = _HOUSE_LOUDNESS["true_peak_max_dbtp"]
ALIMITER_LIMIT_LINEAR_2DBTP = _HOUSE_LOUDNESS["alimiter_limit_linear_2dbtp"]
_EXISTING_BDI_RE = re.compile(r'(<bdi dir="ltr">.*?</bdi>)', re.DOTALL)


def wrap_ltr_technical_terms(ar_caption: str, terms: Sequence[str]) -> str:
    """HTML-escape caption text and isolate Latin UI tokens with <bdi dir=\"ltr\">."""
    if isinstance(terms, (str, bytes)):
        raise ValueError("terms must be a sequence of strings, not a raw string")
    raw = _h.strip_cf_format_chars(_h.require_str(ar_caption, "ar_caption", max_len=16384))
    out = html.escape(raw, quote=True)
    cleaned_set: set[str] = set()
    for idx, term in enumerate(terms):
        t_raw = _h.require_str(term, f"terms[{idx}]", max_len=256)
        t_clean = _h.strip_cf_format_chars(t_raw).strip()
        if t_clean:
            cleaned_set.add(t_clean)
    clean_terms = sorted(cleaned_set, key=len, reverse=True)
    for t in clean_terms:
        esc_t = html.escape(t, quote=True)
        parts = _EXISTING_BDI_RE.split(out)
        rebuilt: list[str] = []
        for idx, part in enumerate(parts):
            if idx % 2 == 1:
                rebuilt.append(part)
            else:
                rebuilt.append(part.replace(esc_t, f'<bdi dir="ltr">{esc_t}</bdi>'))
        out = "".join(rebuilt)
    return out


def compile_ux_split_explainer_scene(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Compile and QC a 9:16 or 16:9 Before/After UI clutter-to-clarity split scene."""
    aspect = _h.require_str(spec.get("aspect", "9:16"), "aspect", non_empty=True, max_len=16).strip()
    if aspect not in {"9:16", "16:9"}:
        raise ValueError(f"unsupported aspect ratio: {aspect!r}")
    fps = _h.require_strict_int(spec.get("fps", FPS_DEFAULT), "fps", min_value=1, max_value=240)
    if fps != 30:
        raise ValueError("house standard requires 30 fps")
    before_borders = _h.require_strict_int(
        spec.get("before_border_count", 12), "before_border_count", min_value=1, max_value=1000
    )
    after_borders = _h.require_strict_int(
        spec.get("after_border_count", 1), "after_border_count", min_value=1, max_value=1000
    )
    if before_borders <= after_borders or after_borders < 1:
        raise ValueError("before_border_count must exceed after_border_count >= 1 (input 3:1 border kept)")

    enter_ms = _h.require_strict_int(spec.get("enter_ms", 300), "enter_ms", min_value=1, max_value=60_000)
    exit_ms = _h.require_strict_int(spec.get("exit_ms", 200), "exit_ms", min_value=1, max_value=60_000)
    p1y = _h.require_finite_number(spec.get("bezier_p1y", 0.2), "bezier_p1y")
    p2y = _h.require_finite_number(spec.get("bezier_p2y", 1.0), "bezier_p2y")
    has_stopwatch = _h.require_bool(spec.get("has_red_stopwatch_overlay", False), "has_red_stopwatch_overlay")
    card_right_x = _h.require_strict_int(spec.get("card_right_x", 760), "card_right_x", min_value=0, max_value=3840)
    lufs = _h.require_finite_number(spec.get("integrated_lufs", LOUDNESS_TARGET_LUFS), "integrated_lufs")
    dbtp = _h.require_finite_number(spec.get("true_peak_dbtp", TRUE_PEAK_CEILING_DBTP), "true_peak_dbtp")

    violations: list[str] = []
    if enter_ms not in (100, 300, 500):
        violations.append("ENTER_MS_NOT_IN_100_300_500_TIER")
    if exit_ms > math.ceil(enter_ms * 0.75):
        violations.append("EXIT_MS_EXCEEDS_0_75X_ENTER")
    if p1y > 1.0 or p2y > 1.0 or p1y < 0.0 or p2y < 0.0:
        violations.append("BOUNCE_BEZIER_FORBIDDEN_IN_UI_EXPLAINER")
    if has_stopwatch:
        violations.append("DISTRACTING_STOPWATCH_OVERLAY_FORBIDDEN")
    if aspect == "9:16" and card_right_x > RIGHT_RAIL_SAFE_X:
        violations.append("CARD_COLLIDES_WITH_9_16_SOCIAL_RIGHT_RAIL")
    if abs(lufs - LOUDNESS_TARGET_LUFS) > 0.5 or dbtp > TRUE_PEAK_CEILING_DBTP:
        violations.append("HOUSE_LOUDNESS_OR_TRUE_PEAK_VIOLATION")

    caption = wrap_ltr_technical_terms(
        _h.require_str(
            spec.get("caption_ar", "صفحة Settings تحتاج حدود 3:1 للـ Input فقط"),
            "caption_ar",
            max_len=16384,
        ),
        spec.get("ltr_terms", ("Settings", "3:1", "Input")),
    )
    return {
        "ok": not violations,
        "aspect": aspect,
        "center": SHORT_CENTER_9_16 if aspect == "9:16" else (960, 540),
        "enter_frames": max(1, round(enter_ms * fps / 1000.0)),
        "exit_frames": max(1, round(exit_ms * fps / 1000.0)),
        "border_counter_tabular": f"{before_borders:02d} -> {after_borders:02d}",
        "caption_formatted": caption,
        "alimiter_limit_linear_2dbtp": ALIMITER_LIMIT_LINEAR_2DBTP,
        "violations": violations,
    }
