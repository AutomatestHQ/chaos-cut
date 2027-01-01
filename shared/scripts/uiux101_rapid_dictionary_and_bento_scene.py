# SPDX-License-Identifier: Apache-2.0
"""CPU-failover (0 MiB VRAM) symmetric (540, 960) 9:16 & 16:9 UI/UX 101 Rapid-Dictionary & 6-Widget Semantic Bento Scene Compiler."""
from __future__ import annotations

import math
from typing import Any

SAFE_9_16_BOX = (72, 339, 1008, 1581)
CENTER_9_16 = (540.0, 960.0)
FORBIDDEN_CHROME_TOKENS = frozenset({"red_7seg_stopwatch", "digital_countdown_5470", "floating_red_timer"})
_FORBIDDEN_CHROME_SUBSTRINGS = ("stopwatch", "7seg", "red_timer")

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
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))


def compile_rapid_dictionary_scene(
    *,
    terms: tuple[str, ...] = DEFAULT_10_TERMS,
    active_index: int = 9,
    word_timestamps_ms: list[int] | None = None,
    aspect: str = "9:16",
    chrome_widgets: tuple[str, ...] = (),
    presenter_gaze_target_x: float = 540.0,
    play_button_diameter_px: float = 48.0,
) -> dict[str, Any]:
    if len(terms) != 10:
        raise ValueError("Rapid-dictionary grid requires exactly 10 terms (2x5 layout)")
    if isinstance(active_index, bool) or not isinstance(active_index, int) or not (0 <= active_index < 10):
        raise ValueError("active_index out of bounds 0..9")
    if not _is_finite_number(play_button_diameter_px) or float(play_button_diameter_px) <= 0.0:
        raise ValueError("play_button_diameter_px must be a positive finite number")
    for tok in chrome_widgets:
        low = tok.strip().lower()
        if low in FORBIDDEN_CHROME_TOKENS or any(sub in low for sub in _FORBIDDEN_CHROME_SUBSTRINGS):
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
    for idx, label in enumerate(terms):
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
