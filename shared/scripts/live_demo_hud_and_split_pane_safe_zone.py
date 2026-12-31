#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""DEMO-01 top HUD collision solver & DEMO-02 bottom tmux split-pane caption safe-zone planner (pure stdlib)."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

CALIBER_V21_PALETTE: frozenset[str] = frozenset({"#0F172A", "#162033", "#C4162A", "#00335C", "#F8FAFC"})
LEGACY_FORBIDDEN_HEX: frozenset[str] = frozenset({"#005596"})
MeasureFn = Callable[[str, int], float]

_CHAR_FACTORS = {
    "i": 0.28, "l": 0.28, "I": 0.30, "j": 0.30, "t": 0.36, "f": 0.34, "r": 0.38,
    " ": 0.28, ".": 0.26, ",": 0.26, ":": 0.28, ";": 0.28, "|": 0.28, "·": 0.30,
    "-": 0.34, "+": 0.56, "'": 0.22, '"': 0.36, "(": 0.34, ")": 0.34, "[": 0.34,
    "]": 0.34, "/": 0.34, "W": 0.86, "M": 0.84, "w": 0.72, "m": 0.76, "…": 0.78,
}


@dataclass(frozen=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError(f"Inverted Rect is invalid: {(self.x0, self.y0, self.x1, self.y1)!r}")

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)


def _rect(v: Rect | tuple[float, float, float, float]) -> Rect:
    return v if isinstance(v, Rect) else Rect(float(v[0]), float(v[1]), float(v[2]), float(v[3]))


def rect_intersection_area(a: Rect | tuple[float, float, float, float], b: Rect | tuple[float, float, float, float]) -> float:
    ra, rb = _rect(a), _rect(b)
    return max(0.0, min(ra.x1, rb.x1) - max(ra.x0, rb.x0)) * max(0.0, min(ra.y1, rb.y1) - max(ra.y0, rb.y0))


def _normalize_rgb_hex(token: str) -> str:
    s = str(token).strip().upper()
    if len(s) == 9 and s.startswith("#"):
        return s[:7]
    return s


def validate_caliber_v21_palette(colors: list[str] | tuple[str, ...]) -> dict:
    norm = [str(c).strip().upper() for c in colors if str(c).strip()]
    forbidden = sorted({c for c in norm if _normalize_rgb_hex(c) in LEGACY_FORBIDDEN_HEX})
    if forbidden:
        return {"ok": False, "verdict": "LEGACY_BLUE_TOKEN_FORBIDDEN", "forbidden_hex": forbidden}
    return {"ok": True, "verdict": "PASS", "forbidden_hex": []}


def estimate_text_width_px(text: str, font_size: int, *, avg_char_ratio: float = 0.58) -> float:
    if not text or font_size <= 0:
        return 0.0
    return sum(_CHAR_FACTORS.get(ch, avg_char_ratio + (0.08 if ch.isupper() else (0.0 if ch.isdigit() else -0.02))) for ch in text) * float(font_size)


def ellipsize_to_width(text: str, font_size: int, max_width: float, *, measure_fn: MeasureFn | None = None, mode: str = "tail", ellipsis: str = "…") -> str:
    if mode not in ("tail", "middle"):
        raise ValueError(f"Unsupported ellipsis mode: {mode!r}")
    fn = measure_fn or estimate_text_width_px
    if max_width <= 0 or not text:
        return ""
    if fn(text, font_size) <= max_width:
        return text
    if fn(ellipsis, font_size) > max_width:
        return ""
    lo, hi, best = 0, len(text), ellipsis
    while lo <= hi:
        mid = (lo + hi) // 2
        if mode == "middle":
            ln, rn = (mid + 1) // 2, mid // 2
            cand = text[:ln] + ellipsis + (text[-rn:] if rn else "")
        else:
            cand = text[:mid].rstrip() + ellipsis
        if fn(cand, font_size) <= max_width:
            best, lo = cand, mid + 1
        else:
            hi = mid - 1
    return best


def check_hud_row_collision(left_rect: Rect | tuple[float, float, float, float], right_rect: Rect | tuple[float, float, float, float], *, min_center_gap: int = 32) -> dict:
    if min_center_gap < 0:
        raise ValueError(f"min_center_gap must be >= 0, got {min_center_gap!r}")
    lr, rr = _rect(left_rect), _rect(right_rect)
    gap, area = rr.x0 - lr.x1, rect_intersection_area(lr, rr)
    ok = gap >= min_center_gap and area == 0.0
    return {"ok": ok, "verdict": "PASS" if ok else "TOP_HUD_TEXT_COLLISION", "center_gap_px": round(gap, 2), "overlap_px2": round(area, 2)}


def measure_and_fit_hud_row(
    frame_w: int, margin: int, left_text: str, right_text: str, *,
    badge_right_x: int | None = None, gap: int = 22, left_font_size: int = 24, right_font_size: int = 22,
    min_center_gap: int = 32, min_font_size: int = 14, step_px: int = 1,
    measure_fn: MeasureFn | None = None, ellipsis_mode: str = "tail",
    left_measure_fn: MeasureFn | None = None, right_measure_fn: MeasureFn | None = None,
) -> dict:
    if frame_w <= 0:
        raise ValueError(f"frame_w must be positive, got {frame_w!r}")
    if left_font_size <= 0 or right_font_size <= 0:
        raise ValueError(f"font sizes must be positive, got left={left_font_size!r}, right={right_font_size!r}")
    if min_center_gap < 0:
        raise ValueError(f"min_center_gap must be >= 0, got {min_center_gap!r}")
    if step_px <= 0:
        raise ValueError(f"step_px must be positive, got {step_px!r}")
    if min_font_size <= 0:
        raise ValueError(f"min_font_size must be positive, got {min_font_size!r}")
    if ellipsis_mode not in ("tail", "middle"):
        raise ValueError(f"Unsupported ellipsis_mode: {ellipsis_mode!r}")

    lfn = left_measure_fn or measure_fn or estimate_text_width_px
    rfn = right_measure_fn or measure_fn or estimate_text_width_px
    lx0 = (badge_right_x + gap) if badge_right_x is not None else margin
    rx1 = frame_w - margin
    usable = max(0.0, float(rx1 - lx0 - min_center_gap))
    lsz, rsz = int(left_font_size), int(right_font_size)
    lw, rw = float(lfn(left_text, lsz)), float(rfn(right_text, rsz))
    strategy = "none"

    if lw + rw > usable and (lsz > min_font_size or rsz > min_font_size):
        strategy = "font_step_down"
        ratio = rsz / lsz if lsz > 0 else 1.0
        while lw + rw > usable and (lsz > min_font_size or rsz > min_font_size):
            prev = (lsz, rsz)
            if lsz > min_font_size:
                lsz = max(min_font_size, lsz - step_px)
            tr = max(min_font_size, int(round(lsz * ratio)))
            if rsz > tr:
                rsz = tr
            elif rsz > min_font_size and lsz <= min_font_size:
                rsz = max(min_font_size, rsz - step_px)
            if (lsz, rsz) == prev:
                break
            lw, rw = float(lfn(left_text, lsz)), float(rfn(right_text, rsz))

    fl, fr = left_text, right_text
    if lw + rw > usable:
        strategy = "font_step_down+ellipsize" if strategy == "font_step_down" else "ellipsize"
        if usable <= 0.0:
            fl, fr, lw, rw = "", "", 0.0, 0.0
        else:
            bl = usable * max(0.35, min(0.65, lw / (lw + rw)))
            if lw <= bl:
                bl = lw
            elif rw <= usable - bl:
                bl = usable - rw
            fl = ellipsize_to_width(left_text, lsz, bl, measure_fn=lfn, mode=ellipsis_mode)
            lw = float(lfn(fl, lsz))
            fr = ellipsize_to_width(right_text, rsz, max(0.0, usable - lw), measure_fn=rfn, mode=ellipsis_mode)
            rw = float(rfn(fr, rsz))

    lx1, rx0 = lx0 + lw, rx1 - rw
    cgap = rx0 - lx1
    ok = cgap >= float(min_center_gap) - 1e-6
    return {
        "ok": ok, "verdict": "PASS" if ok else "TOP_HUD_TEXT_COLLISION", "collision_free": ok,
        "fit_strategy": strategy, "left_text": fl, "right_text": fr,
        "left_font_size": lsz, "right_font_size": rsz,
        "left_start_x": round(float(lx0), 2), "left_end_x": round(lx1, 2),
        "right_start_x": round(rx0, 2), "right_end_x": round(float(rx1), 2),
        "center_gap_px": round(cgap, 2), "min_center_gap_px": min_center_gap,
    }


def check_caption_plan_pane_occlusion(caption_rect: Rect | tuple[float, float, float, float], plan_pane_rect: Rect | tuple[float, float, float, float] | None, *, gutter_gap: int = 0) -> dict:
    if gutter_gap < 0:
        raise ValueError(f"gutter_gap must be >= 0, got {gutter_gap!r}")
    if plan_pane_rect is None:
        return {"ok": True, "verdict": "PASS", "overlap_px2": 0.0, "vertical_clearance_px": None}
    cr, pr = _rect(caption_rect), _rect(plan_pane_rect)
    if min(cr.x1, pr.x1) <= max(cr.x0, pr.x0):
        return {"ok": True, "verdict": "PASS", "overlap_px2": 0.0, "vertical_clearance_px": None}
    area = rect_intersection_area(cr, pr)
    clr = (cr.y0 - pr.y1) if cr.y0 >= pr.y1 else ((pr.y0 - cr.y1) if pr.y0 >= cr.y1 else -min(cr.y1 - pr.y0, pr.y1 - cr.y0))
    ok = area == 0.0 and clr >= float(gutter_gap)
    return {"ok": ok, "verdict": "PASS" if ok else "CAPTION_OCCLUDES_PLAN_PANE", "overlap_px2": round(area, 2), "vertical_clearance_px": round(clr, 2)}


def plan_terminal_demo_caption_safe_zone(
    *, frame_w: int = 1920, frame_h: int = 1080, margin_x: int = 64, bottom_margin: int = 48,
    caption_height: int = 96, top_hud_height: int = 76,
    plan_pane_rect: Rect | tuple[float, float, float, float] | None = None,
    gutter_gap: int = 16, strategy: str = "auto",
) -> dict:
    if strategy not in ("auto", "reserve_gutter", "relocate_above_pane"):
        raise ValueError(f"Unsupported strategy: {strategy!r}")
    if gutter_gap < 0:
        raise ValueError(f"gutter_gap must be >= 0, got {gutter_gap!r}")
    if frame_w <= 0 or frame_h <= 0 or caption_height <= 0:
        raise ValueError("frame_w, frame_h, and caption_height must be positive")
    if margin_x < 0 or bottom_margin < 0 or top_hud_height < 0:
        raise ValueError("margin_x, bottom_margin, and top_hud_height must be non-negative")
    if frame_w <= 2 * margin_x:
        raise ValueError(f"frame_w ({frame_w}) must exceed 2 * margin_x ({2 * margin_x})")
    naive = Rect(float(margin_x), float(frame_h - bottom_margin - caption_height), float(frame_w - margin_x), float(frame_h - bottom_margin))
    pane = _rect(plan_pane_rect) if plan_pane_rect is not None else None
    naive_chk = check_caption_plan_pane_occlusion(naive, pane, gutter_gap=gutter_gap)
    min_caption_top_y = float(top_hud_height + gutter_gap)
    if pane is None or (strategy == "auto" and naive_chk["ok"]):
        fits_hud = naive.y0 >= min_caption_top_y
        return {
            "ok": fits_hud,
            "verdict": "PASS" if fits_hud else "TOP_HUD_TEXT_COLLISION",
            "strategy_used": "standard_bottom",
            "caption_rect": naive.as_tuple(),
            "mapped_plan_pane_rect": pane.as_tuple() if pane else None,
            "terminal_scale_y": 1.0,
            "caption_top_y": round(naive.y0, 2),
            "min_caption_top_y": round(min_caption_top_y, 2),
            "naive_check": naive_chk,
        }
    chosen = "reserve_gutter" if strategy == "auto" else strategy
    if chosen == "reserve_gutter":
        term_bot = naive.y0 - float(gutter_gap)
        if term_bot <= float(top_hud_height) or pane.y0 < float(top_hud_height):
            return {
                "ok": False,
                "verdict": "TOP_HUD_TEXT_COLLISION",
                "strategy_used": "reserve_gutter",
                "caption_rect": naive.as_tuple(),
                "mapped_plan_pane_rect": None,
                "terminal_bottom_y": round(term_bot, 2),
                "caption_top_y": round(naive.y0, 2),
                "terminal_scale_y": 0.0,
                "naive_check": naive_chk,
            }
        scale_y = (term_bot - float(top_hud_height)) / max(1.0, float(frame_h - top_hud_height))
        my0 = float(top_hud_height) + (pane.y0 - float(top_hud_height)) * scale_y
        my1 = min(term_bot, float(top_hud_height) + (pane.y1 - float(top_hud_height)) * scale_y)
        mapped = Rect(pane.x0, my0, pane.x1, my1)
        chk = check_caption_plan_pane_occlusion(naive, mapped, gutter_gap=gutter_gap)
        ok = chk["ok"] and term_bot + float(gutter_gap) <= naive.y0 + 1e-6
        return {"ok": ok, "verdict": "PASS" if ok else "CAPTION_OCCLUDES_PLAN_PANE", "strategy_used": "reserve_gutter", "caption_rect": naive.as_tuple(), "mapped_plan_pane_rect": mapped.as_tuple(), "terminal_bottom_y": round(term_bot, 2), "caption_top_y": round(naive.y0, 2), "terminal_scale_y": round(scale_y, 4), "check": chk, "naive_check": naive_chk}
    cap = Rect(float(margin_x), pane.y0 - float(gutter_gap) - float(caption_height), float(frame_w - margin_x), pane.y0 - float(gutter_gap))
    fits_hud = cap.y0 >= float(top_hud_height + gutter_gap)
    chk = check_caption_plan_pane_occlusion(cap, pane, gutter_gap=gutter_gap)
    ok = fits_hud and chk["ok"]
    return {"ok": ok, "verdict": "PASS" if ok else ("TOP_HUD_TEXT_COLLISION" if not fits_hud else "CAPTION_OCCLUDES_PLAN_PANE"), "strategy_used": "relocate_above_pane", "caption_rect": cap.as_tuple(), "mapped_plan_pane_rect": pane.as_tuple(), "terminal_scale_y": 1.0, "fits_below_top_hud": fits_hud, "check": chk, "naive_check": naive_chk}


def evaluate_demo_hud_qa(*, frame_w: int = 1920, frame_h: int = 1080, margin: int = 64, left_text: str, right_text: str, plan_pane_rect=None, palette_hex=tuple(sorted(CALIBER_V21_PALETTE)), strategy: str = "auto") -> dict:
    hud = measure_and_fit_hud_row(frame_w, margin, left_text, right_text)
    cap = plan_terminal_demo_caption_safe_zone(frame_w=frame_w, frame_h=frame_h, margin_x=margin, plan_pane_rect=plan_pane_rect, strategy=strategy)
    pal = validate_caliber_v21_palette(palette_hex)
    bad = [v for v in (hud["verdict"], cap["verdict"], pal["verdict"]) if v != "PASS"]
    return {"ok": not bad, "verdicts": bad or ["PASS"], "hud_row": hud, "caption_safe_zone": cap, "palette_check": pal}
