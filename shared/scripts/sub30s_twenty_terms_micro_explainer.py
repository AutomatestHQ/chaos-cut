# SPDX-License-Identifier: Apache-2.0
"""Clean-room sub-30s 20-design-terms micro-explainer compiler (30 fps, CPU 0 MiB)."""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import re
from typing import Any

STAGE_CENTER = (540.0, 960.0)
STAGE_BOUNDS = (72, 339, 1008, 1581)  # [x0, y0, x1, y1]
REELS_RIGHT_RAIL_MAX_X = 948
COMPANION_SAFE_MAX_X = 772
MAX_BANNER_CH = 38
FPS = 30
MAX_FRAMES = 900  # 30.0s @ 30fps
_CODE_IDENT_RE = re.compile(r"\A[A-Za-z0-9_-]+\Z", re.ASCII)

CALIBER_PALETTE = {
    "garnet": "#C4162A",
    "navy": "#00335C",
    "titanium": "#526378",
    "obsidian": "#0F172A",
    "emerald": "#4ADE32",
    "canvas": "#FFFFFF",
}

DT_TERMS: tuple[tuple[str, str, str], ...] = (
    ("DT01", "Kerning", "Adjust space between letter pairs"),
    ("DT02", "Optical centre", "Balance cap-height against x-height"),
    ("DT03", "Tabular numbers", "Lock digit widths to stop jitter"),
    ("DT04", "Layout shift", "Match fallback metrics for 0 CLS"),
    ("DT05", "Tracking", "Scale letter spacing by font size"),
    ("DT06", "Optimistic update", "Preview change with rollback key"),
    ("DT07", "x-height", "Lowercase ratio sets small legibility"),
    ("DT08", "Touch target", "Pad hit area to 48dp minimum"),
    ("DT09", "Leading", "Tune line height for easy scanning"),
    ("DT10", "Origin-aware animation", "Scale popup from its trigger rect"),
    ("DT11", "OKLCH", "Clamp chroma in perceptual colour"),
    ("DT12", "Widow", "Bind tail words to stop orphans"),
    ("DT13", "Safe area", "Clear notches and social UI rails"),
    ("DT14", "Stagger", "Cap list cascades at 180ms total"),
    ("DT15", "Line length", "Keep prose between 45 and 75 chars"),
    ("DT16", "Affordance", "Never style static pills as buttons"),
    ("DT17", "Combobox", "ARIA 1.2 search with IME guard"),
    ("DT18", "Interruptible animation", "Keep velocity when springs retarget"),
    ("DT19", "Progressive disclosure", "Show top 5 items, defer extras"),
    ("DT20", "Shared element transition", "One element grows into the next view"),
)


def _is_finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:
        return False


@dataclass(frozen=True)
class ChecklistItem:
    index: int
    code: str
    title: str
    column: int  # 1 for 1..10, 2 for 11..20
    opacity: float


@dataclass(frozen=True)
class FlipDemoCard:
    view_transition_name: str
    x0: int
    y0: int
    x1: int
    y1: int
    scale: float
    border_radius_px: float
    compensated_radius_px: float


def bind_widow_tail(text: str, measure_ch: int = MAX_BANNER_CH) -> str:
    words = text.split()
    if len(words) < 2:
        return text
    if len(words[-1]) / max(measure_ch, 1) < 0.18:
        return " ".join(words[:-2] + [f"{words[-2]}\u00A0{words[-1]}"])
    return text


def build_fade_checklist(active_index: int) -> list[ChecklistItem]:
    if isinstance(active_index, bool) or not isinstance(active_index, int) or not (1 <= active_index <= 20):
        raise ValueError("active_index must be in 1..20")
    items: list[ChecklistItem] = []
    for idx, (code, title, _) in enumerate(DT_TERMS, start=1):
        items.append(
            ChecklistItem(
                index=idx,
                code=code,
                title=title,
                column=1 if idx <= 10 else 2,
                opacity=1.0 if idx == active_index else 0.40,
            )
        )
    return items


def build_flip_demo_card(code: str, scale: float = 1.6, base_radius_px: float = 24.0) -> FlipDemoCard:
    if not isinstance(code, str) or not _CODE_IDENT_RE.fullmatch(code):
        raise ValueError(f"Invalid CSS custom-ident code: {code!r}")
    if not _is_finite_number(scale) or float(scale) <= 0.0:
        raise ValueError("scale must be a positive finite number")
    if not _is_finite_number(base_radius_px) or float(base_radius_px) < 0.0:
        raise ValueError("base_radius_px must be a non-negative finite number")
    safe_scale = max(float(scale), 0.1)
    rounded_scale = round(safe_scale, 3)
    radius = float(base_radius_px)
    return FlipDemoCard(
        view_transition_name=f"cdt-demo-{code.lower()}",
        x0=72,
        y0=1020,
        x1=min(740, COMPANION_SAFE_MAX_X),
        y1=1460,
        scale=rounded_scale,
        border_radius_px=radius,
        compensated_radius_px=round(radius / rounded_scale, 3),
    )


def compile_micro_explainer_scene(
    active_index: int = 20,
    duration_frames: int = 840,
    include_cut_timer_guide: bool = False,
    master_render: bool = True,
) -> dict[str, Any]:
    if isinstance(active_index, bool) or not isinstance(active_index, int) or not (1 <= active_index <= 20):
        raise ValueError("active_index must be in 1..20")
    if isinstance(duration_frames, bool) or not isinstance(duration_frames, int) or duration_frames <= 0:
        raise ValueError("duration_frames must be a positive integer")
    clamped_frames = min(duration_frames, MAX_FRAMES)
    code, title, raw_banner = DT_TERMS[active_index - 1]
    banner = bind_widow_tail(raw_banner, MAX_BANNER_CH)
    if len(banner.replace("\u00A0", " ")) > MAX_BANNER_CH:
        raise ValueError(f"banner exceeds {MAX_BANNER_CH}ch: {banner}")

    checklist = build_fade_checklist(active_index)
    flip_card = build_flip_demo_card(code)
    progress = round(active_index / 20.0, 4)

    guide_enabled = bool(include_cut_timer_guide and not master_render)
    scene: dict[str, Any] = {
        "schema": "chaos-cut.sub30s-micro-explainer.v1",
        "fps": FPS,
        "duration_frames": clamped_frames,
        "duration_sec": round(clamped_frames / FPS, 3),
        "compute_profile": "cpu-failover-0mib",
        "vram_mib": 0,
        "stage_center": STAGE_CENTER,
        "stage_bounds": STAGE_BOUNDS,
        "right_rail_safe_max_x": REELS_RIGHT_RAIL_MAX_X,
        "companion_safe_max_x": COMPANION_SAFE_MAX_X,
        "palette": dict(CALIBER_PALETTE),
        "red_7seg_timer_banned": True,
        "progress_rail": {
            "font_variant_numeric": "tabular-nums lining-nums",
            "step": f"{active_index:02d}/20",
            "fraction": progress,
            "color": CALIBER_PALETTE["garnet"],
        },
        "cut_timer_guide": {
            "enabled": guide_enabled,
            "stripped_in_master": bool(master_render),
            "label": "creator-only beat guide" if guide_enabled else None,
        },
        "active_term": {"index": active_index, "code": code, "title": title},
        "banner_pill": {
            "text": banner,
            "chars": len(banner),
            "max_ch": MAX_BANNER_CH,
            "bg": CALIBER_PALETTE["obsidian"],
            "fg": CALIBER_PALETTE["canvas"],
        },
        "checklist": [asdict(item) for item in checklist],
        "flip_demo_card": asdict(flip_card),
    }
    return scene
