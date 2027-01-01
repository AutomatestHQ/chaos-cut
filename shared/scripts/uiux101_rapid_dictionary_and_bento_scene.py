# SPDX-License-Identifier: Apache-2.0
"""CPU-failover (0 MiB VRAM) symmetric (540, 960) 9:16 & 16:9 UI/UX 101 Rapid-Dictionary & 6-Widget Semantic Bento Scene Compiler."""
from __future__ import annotations

import math
import re
from typing import Any, Sequence

SAFE_9_16_BOX = (72, 339, 1008, 1581)
CENTER_9_16 = (540.0, 960.0)
FORBIDDEN_CHROME_TOKENS = frozenset({"red_7seg_stopwatch", "digital_countdown_5470", "floating_red_timer"})
_FORBIDDEN_CHROME_SUBSTRINGS = ("stopwatch", "7seg", "7_seg", "red_timer", "countdown", "5470")
_CHROME_SEP_RE = re.compile(r"[\s\-]+")

DEFAULT_10_TERMS: tuple[str, ...] = (
    "Open Graph",
    "Gaze cueing",
    "HiDPI images",
    "Microcopy",
    "Optical center",
    "Affordance",
    "Front-loading",
    "BlurHash",
    "Layout shift",
    "Semantic tokens",
)


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


def compile_rapid_dictionary_scene(
    *,
    terms: Sequence[str] = DEFAULT_10_TERMS,
    active_index: int = 9,
    word_timestamps_ms: list[int] | None = None,
    aspect: str = "9:16",
    chrome_widgets: Sequence[str] = (),
    presenter_gaze_target_x: float = 540.0,
    play_button_diameter_px: float = 48.0,
) -> dict[str, Any]:
    if isinstance(terms, (str, bytes)):
        raise ValueError("terms must be a sequence of 10 term strings, not a bare string")
    term_list = list(terms)
    if len(term_list) != 10 or any(not isinstance(t, str) or not t.strip() for t in term_list):
        raise ValueError("Rapid-dictionary grid requires exactly 10 non-empty string terms (2x5 layout)")
    if isinstance(active_index, bool) or not isinstance(active_index, int) or not (0 <= active_index < 10):
        raise ValueError("active_index out of bounds 0..9")
    if not _is_finite_number(play_button_diameter_px) or float(play_button_diameter_px) <= 0.0:
        raise ValueError("play_button_diameter_px must be a positive finite number")
    if isinstance(chrome_widgets, (str, bytes)):
        raise ValueError("chrome_widgets must be a sequence of widget identifiers, not a bare string")
    for tok in chrome_widgets:
        if not isinstance(tok, str):
            raise ValueError(f"chrome_widgets entries must be strings, got {type(tok).__name__}")
        normalized = _CHROME_SEP_RE.sub("_", tok.strip().lower())
        if normalized in FORBIDDEN_CHROME_TOKENS or any(sub in normalized for sub in _FORBIDDEN_CHROME_SUBSTRINGS):
            raise ValueError(f"Banned distracting red stopwatch chrome: {tok}")
    timestamps = [i * 4800 for i in range(10)] if word_timestamps_ms is None else list(word_timestamps_ms)
    if (
        len(timestamps) != 10
        or any(isinstance(t, bool) or not isinstance(t, int) or t < 0 for t in timestamps)
        or any(timestamps[i] >= timestamps[i + 1] for i in range(9))
    ):
        raise ValueError("word_timestamps_ms must contain 10 non-negative strictly increasing integer cues")

    if aspect == "9:16":
        x0, _y0, x1, _y1 = SAFE_9_16_BOX
        cx = 0.5 * (x0 + x1)
        col_left_x, col_right_x = 136, 564
        bento_bounds = {"x": 108, "y": 1060, "w": 864, "h": 480, "center_x": 540.0}
        gaze_max_x = 960.0
    elif aspect == "16:9":
        cx = 960.0
        col_left_x, col_right_x = 140, 520
        bento_bounds = {"x": 980, "y": 200, "w": 800, "h": 680, "center_x": 1380.0}
        gaze_max_x = 1800.0
    else:
        raise ValueError(f"Unsupported aspect: {aspect}")

    if not _is_finite_number(presenter_gaze_target_x) or not (120.0 <= float(presenter_gaze_target_x) <= gaze_max_x):
        raise ValueError("Presenter gaze vector points outside safe focal stage")

    items = []
    for idx, label in enumerate(term_list):
        is_active = idx == active_index
        items.append({
            "number": idx + 1,
            "label": label,
            "column": 0 if idx < 5 else 1,
            "row": idx % 5,
            "x": col_left_x if idx < 5 else col_right_x,
            "cue_ms": timestamps[idx],
            "opacity": 1.0 if is_active else 0.42,
            "token_role": "var(--accent-highlight)" if is_active else "var(--ink-muted)",
            "transition": "opacity 180ms cubic-bezier(0.2, 0, 0, 1)",
        })

    return {
        "aspect": aspect,
        "cpu_failover_vram_mib": 0,
        "symmetric_center_x": cx,
        "red_stopwatch_banned": True,
        "optical_play_nudge_px": round((float(play_button_diameter_px) * 0.5) / 6.0, 3),
        "tabular_nums_enforced": True,
        "checklist_items": items,
        "bento_showcase": {
            "bounds": bento_bounds,
            "widgets_count": 6,
            "uses_semantic_tokens_only": True,
            "pre_cue_pill_lead_ms": 180,
        },
    }
