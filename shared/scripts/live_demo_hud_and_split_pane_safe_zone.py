#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""DEMO-01 top HUD collision solver & DEMO-02 bottom tmux split-pane caption safe-zone planner (pure stdlib)."""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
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


def _finite_num(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite int or float, got {value!r}")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} must be a finite int or float, got {value!r}") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _nonneg_finite_num(value: object, name: str) -> float:
    out = _finite_num(value, name)
    if out < 0.0:
        raise ValueError(f"{name} must be >= 0, got {value!r}")
    return out


def _strict_int(value: object, name: str) -> int:
    if type(value) is not int:
        raise ValueError(f"{name} must be an int (not bool or float), got {value!r}")
    _finite_num(value, name)
    return value


@dataclass(frozen=True)
class Rect:
    x0: float
    y0: float
    x1: float
    y1: float

    def __post_init__(self) -> None:
        x0 = _finite_num(self.x0, "Rect.x0")
        y0 = _finite_num(self.y0, "Rect.y0")
        x1 = _finite_num(self.x1, "Rect.x1")
        y1 = _finite_num(self.y1, "Rect.y1")
        if self.x1 < self.x0 or self.y1 < self.y0 or x1 < x0 or y1 < y0:
            raise ValueError(f"Inverted Rect is invalid: {(self.x0, self.y0, self.x1, self.y1)!r}")
        object.__setattr__(self, "x0", x0)
        object.__setattr__(self, "y0", y0)
        object.__setattr__(self, "x1", x1)
        object.__setattr__(self, "y1", y1)

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.x0, self.y0, self.x1, self.y1)


def _rect(v: Rect | tuple[float, float, float, float]) -> Rect:
    if type(v) is Rect:
        return v
    if isinstance(v, Rect):
        return Rect(v.x0, v.y0, v.x1, v.y1)
    if not isinstance(v, (tuple, list)) or len(v) != 4:
        raise ValueError(f"Expected Rect or 4-element sequence, got {v!r}")
    return Rect(v[0], v[1], v[2], v[3])


def rect_intersection_area(a: Rect | tuple[float, float, float, float], b: Rect | tuple[float, float, float, float]) -> float:
    ra, rb = _rect(a), _rect(b)
    dx = max(0.0, _finite_num(min(ra.x1, rb.x1) - max(ra.x0, rb.x0), "intersection_dx"))
    dy = max(0.0, _finite_num(min(ra.y1, rb.y1) - max(ra.y0, rb.y0), "intersection_dy"))
    return _finite_num(dx * dy, "rect_intersection_area")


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
    fs_f = _finite_num(font_size, "font_size")
    ratio_f = _nonneg_finite_num(avg_char_ratio, "avg_char_ratio")
    if not text or fs_f <= 0:
        return 0.0
    out = sum(_CHAR_FACTORS.get(ch, max(0.0, ratio_f + (0.08 if ch.isupper() else (0.0 if ch.isdigit() else -0.02)))) for ch in text) * fs_f
    return _finite_num(out, "estimated_text_width_px")


def ellipsize_to_width(text: str, font_size: int, max_width: float, *, measure_fn: MeasureFn | None = None, mode: str = "tail", ellipsis: str = "…") -> str:
    if mode not in ("tail", "middle"):
        raise ValueError(f"Unsupported ellipsis mode: {mode!r}")
    _finite_num(font_size, "font_size")
    max_w_f = _finite_num(max_width, "max_width")
    fn = measure_fn or estimate_text_width_px
    if max_w_f <= 0 or not text:
        return ""
    if _nonneg_finite_num(fn(text, font_size), "measure_fn(text)") <= max_w_f:
        return text
    if _nonneg_finite_num(fn(ellipsis, font_size), "measure_fn(ellipsis)") > max_w_f:
        return ""
    lo, hi, best = 0, len(text), ellipsis
    while lo <= hi:
        mid = (lo + hi) // 2
        if mode == "middle":
            ln, rn = (mid + 1) // 2, mid // 2
            cand = text[:ln] + ellipsis + (text[-rn:] if rn else "")
        else:
            cand = text[:mid].rstrip() + ellipsis
        if _nonneg_finite_num(fn(cand, font_size), "measure_fn(cand)") <= max_w_f:
            best, lo = cand, mid + 1
        else:
            hi = mid - 1
    return best


def check_hud_row_collision(left_rect: Rect | tuple[float, float, float, float], right_rect: Rect | tuple[float, float, float, float], *, min_center_gap: int = 32) -> dict:
    min_gap_f = _finite_num(min_center_gap, "min_center_gap")
    if min_gap_f < 0:
        raise ValueError(f"min_center_gap must be >= 0, got {min_center_gap!r}")
    lr, rr = _rect(left_rect), _rect(right_rect)
    gap = _finite_num(rr.x0 - lr.x1, "center_gap_px")
    area = _finite_num(rect_intersection_area(lr, rr), "overlap_px2")
    ok = gap >= min_gap_f and area == 0.0
    return {"ok": ok, "verdict": "PASS" if ok else "TOP_HUD_TEXT_COLLISION", "center_gap_px": round(gap, 2), "overlap_px2": round(area, 2)}


def measure_and_fit_hud_row(
    frame_w: int, margin: int, left_text: str, right_text: str, *,
    badge_right_x: int | None = None, gap: int = 22, left_font_size: int = 24, right_font_size: int = 22,
    min_center_gap: int = 32, min_font_size: int = 14, step_px: int = 1,
    measure_fn: MeasureFn | None = None, ellipsis_mode: str = "tail",
    left_measure_fn: MeasureFn | None = None, right_measure_fn: MeasureFn | None = None,
) -> dict:
    frame_w_f = _finite_num(frame_w, "frame_w")
    margin_f = _finite_num(margin, "margin")
    badge_right_x_f = _finite_num(badge_right_x, "badge_right_x") if badge_right_x is not None else None
    gap_f = _finite_num(gap, "gap")
    lsz = _strict_int(left_font_size, "left_font_size")
    rsz = _strict_int(right_font_size, "right_font_size")
    min_center_gap_f = _finite_num(min_center_gap, "min_center_gap")
    min_font_size_i = _strict_int(min_font_size, "min_font_size")
    step_px_i = _strict_int(step_px, "step_px")
    if frame_w_f <= 0:
        raise ValueError(f"frame_w must be positive, got {frame_w!r}")
    if lsz <= 0 or rsz <= 0 or lsz > 10_000 or rsz > 10_000:
        raise ValueError(f"font sizes must be in 1..10000, got left={left_font_size!r}, right={right_font_size!r}")
    if min_center_gap_f < 0:
        raise ValueError(f"min_center_gap must be >= 0, got {min_center_gap!r}")
    if step_px_i <= 0:
        raise ValueError(f"step_px must be positive, got {step_px!r}")
    if min_font_size_i <= 0 or min_font_size_i > 10_000:
        raise ValueError(f"min_font_size must be in 1..10000, got {min_font_size!r}")
    if ellipsis_mode not in ("tail", "middle"):
        raise ValueError(f"Unsupported ellipsis_mode: {ellipsis_mode!r}")

    lfn = left_measure_fn or measure_fn or estimate_text_width_px
    rfn = right_measure_fn or measure_fn or estimate_text_width_px
    lx0 = _finite_num((badge_right_x_f + gap_f) if badge_right_x_f is not None else margin_f, "left_start_x")
    rx1 = _finite_num(frame_w_f - margin_f, "right_end_x")
    usable = max(0.0, _finite_num(rx1 - lx0 - min_center_gap_f, "usable"))
    lw = _nonneg_finite_num(lfn(left_text, lsz), "left_measure_fn")
    rw = _nonneg_finite_num(rfn(right_text, rsz), "right_measure_fn")
    total_w = _finite_num(lw + rw, "combined_width")
    strategy = "none"

    if total_w > usable and (lsz > min_font_size_i or rsz > min_font_size_i):
        strategy = "font_step_down"
        ratio = Fraction(rsz, lsz) if lsz > 0 else Fraction(1, 1)
        while total_w > usable and (lsz > min_font_size_i or rsz > min_font_size_i):
            prev = (lsz, rsz)
            if lsz > min_font_size_i:
                lsz = max(min_font_size_i, lsz - step_px_i)
            tr = max(min_font_size_i, int(round(lsz * ratio)))
            if rsz > tr:
                rsz = tr
            elif rsz > min_font_size_i and lsz <= min_font_size_i:
                rsz = max(min_font_size_i, rsz - step_px_i)
            if (lsz, rsz) == prev:
                break
            lw = _nonneg_finite_num(lfn(left_text, lsz), "left_measure_fn")
            rw = _nonneg_finite_num(rfn(right_text, rsz), "right_measure_fn")
            total_w = _finite_num(lw + rw, "combined_width")

    fl, fr = left_text, right_text
    if total_w > usable:
        strategy = "font_step_down+ellipsize" if strategy == "font_step_down" else "ellipsize"
        if usable <= 0.0:
            fl, fr, lw, rw = "", "", 0.0, 0.0
        else:
            bl = usable * max(0.35, min(0.65, lw / total_w))
            if lw <= bl:
                bl = lw
            elif rw <= usable - bl:
                bl = usable - rw
            fl = ellipsize_to_width(left_text, lsz, bl, measure_fn=lfn, mode=ellipsis_mode)
            lw = _nonneg_finite_num(lfn(fl, lsz), "left_measure_fn")
            fr = ellipsize_to_width(right_text, rsz, max(0.0, _finite_num(usable - lw, "right_budget")), measure_fn=rfn, mode=ellipsis_mode)
            rw = _nonneg_finite_num(rfn(fr, rsz), "right_measure_fn")

    lx1 = _finite_num(lx0 + lw, "left_end_x")
    rx0 = _finite_num(rx1 - rw, "right_start_x")
    cgap = _finite_num(rx0 - lx1, "center_gap_px")
    ok = cgap >= min_center_gap_f - 1e-6
    return {
        "ok": ok, "verdict": "PASS" if ok else "TOP_HUD_TEXT_COLLISION", "collision_free": ok,
        "fit_strategy": strategy, "left_text": fl, "right_text": fr,
        "left_font_size": lsz, "right_font_size": rsz,
        "left_start_x": round(lx0, 2), "left_end_x": round(lx1, 2),
        "right_start_x": round(rx0, 2), "right_end_x": round(rx1, 2),
        "center_gap_px": round(cgap, 2), "min_center_gap_px": min_center_gap_f,
    }


def check_caption_plan_pane_occlusion(caption_rect: Rect | tuple[float, float, float, float], plan_pane_rect: Rect | tuple[float, float, float, float] | None, *, gutter_gap: int = 0) -> dict:
    gutter_gap_f = _finite_num(gutter_gap, "gutter_gap")
    if gutter_gap_f < 0:
        raise ValueError(f"gutter_gap must be >= 0, got {gutter_gap!r}")
    if plan_pane_rect is None:
        return {"ok": True, "verdict": "PASS", "overlap_px2": 0.0, "vertical_clearance_px": None}
    cr, pr = _rect(caption_rect), _rect(plan_pane_rect)
    if min(cr.x1, pr.x1) <= max(cr.x0, pr.x0):
        return {"ok": True, "verdict": "PASS", "overlap_px2": 0.0, "vertical_clearance_px": None}
    area = _finite_num(rect_intersection_area(cr, pr), "overlap_px2")
    clr_raw = (cr.y0 - pr.y1) if cr.y0 >= pr.y1 else ((pr.y0 - cr.y1) if pr.y0 >= cr.y1 else -min(cr.y1 - pr.y0, pr.y1 - cr.y0))
    clr = _finite_num(clr_raw, "vertical_clearance_px")
    ok = area == 0.0 and clr >= gutter_gap_f
    return {"ok": ok, "verdict": "PASS" if ok else "CAPTION_OCCLUDES_PLAN_PANE", "overlap_px2": round(area, 2), "vertical_clearance_px": round(clr, 2)}


def plan_terminal_demo_caption_safe_zone(
    *, frame_w: int = 1920, frame_h: int = 1080, margin_x: int = 64, bottom_margin: int = 48,
    caption_height: int = 96, top_hud_height: int = 76,
    plan_pane_rect: Rect | tuple[float, float, float, float] | None = None,
    gutter_gap: int = 16, strategy: str = "auto",
) -> dict:
    if strategy not in ("auto", "reserve_gutter", "relocate_above_pane"):
        raise ValueError(f"Unsupported strategy: {strategy!r}")
    frame_w_f = _finite_num(frame_w, "frame_w")
    frame_h_f = _finite_num(frame_h, "frame_h")
    margin_x_f = _finite_num(margin_x, "margin_x")
    bottom_margin_f = _finite_num(bottom_margin, "bottom_margin")
    caption_height_f = _finite_num(caption_height, "caption_height")
    top_hud_height_f = _finite_num(top_hud_height, "top_hud_height")
    gutter_gap_f = _finite_num(gutter_gap, "gutter_gap")
    if gutter_gap_f < 0:
        raise ValueError(f"gutter_gap must be >= 0, got {gutter_gap!r}")
    if frame_w_f <= 0 or frame_h_f <= 0 or caption_height_f <= 0:
        raise ValueError("frame_w, frame_h, and caption_height must be positive")
    if margin_x_f < 0 or bottom_margin_f < 0 or top_hud_height_f < 0:
        raise ValueError("margin_x, bottom_margin, and top_hud_height must be non-negative")
    if frame_w_f <= 2.0 * margin_x_f:
        raise ValueError(f"frame_w ({frame_w}) must exceed 2 * margin_x ({2 * margin_x})")
    naive = Rect(margin_x_f, frame_h_f - bottom_margin_f - caption_height_f, frame_w_f - margin_x_f, frame_h_f - bottom_margin_f)
    pane = _rect(plan_pane_rect) if plan_pane_rect is not None else None
    if strategy == "relocate_above_pane" and pane is not None and not (
        math.isfinite(pane.y0 - gutter_gap_f - caption_height_f) and math.isfinite(pane.y0 - gutter_gap_f)
    ):
        naive_chk = {"ok": False, "verdict": "PLAN_PANE_OUT_OF_FRAME", "overlap_px2": None, "vertical_clearance_px": None}
    else:
        naive_chk = check_caption_plan_pane_occlusion(naive, pane, gutter_gap=gutter_gap)
    min_caption_top_y = top_hud_height_f + gutter_gap_f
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
        term_bot = naive.y0 - gutter_gap_f
        if term_bot <= top_hud_height_f or pane.y0 < top_hud_height_f:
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
        scale_y = (term_bot - top_hud_height_f) / max(1.0, frame_h_f - top_hud_height_f)
        my0 = top_hud_height_f + (pane.y0 - top_hud_height_f) * scale_y
        my1 = min(term_bot, top_hud_height_f + (pane.y1 - top_hud_height_f) * scale_y)
        if pane.y0 >= frame_h_f or not (math.isfinite(scale_y) and math.isfinite(my0) and math.isfinite(my1)) or my0 > term_bot or my0 > my1:
            return {
                "ok": False,
                "verdict": "PLAN_PANE_OUT_OF_FRAME",
                "strategy_used": "reserve_gutter",
                "caption_rect": naive.as_tuple(),
                "mapped_plan_pane_rect": None,
                "terminal_bottom_y": round(term_bot, 2),
                "caption_top_y": round(naive.y0, 2),
                "terminal_scale_y": 0.0,
                "naive_check": naive_chk,
            }
        mapped = Rect(pane.x0, my0, pane.x1, my1)
        chk = check_caption_plan_pane_occlusion(naive, mapped, gutter_gap=gutter_gap)
        ok = chk["ok"] and term_bot + gutter_gap_f <= naive.y0 + 1e-6
        return {"ok": ok, "verdict": "PASS" if ok else "CAPTION_OCCLUDES_PLAN_PANE", "strategy_used": "reserve_gutter", "caption_rect": naive.as_tuple(), "mapped_plan_pane_rect": mapped.as_tuple(), "terminal_bottom_y": round(term_bot, 2), "caption_top_y": round(naive.y0, 2), "terminal_scale_y": round(scale_y, 4), "check": chk, "naive_check": naive_chk}
    cap_y0 = pane.y0 - gutter_gap_f - caption_height_f
    cap_y1 = pane.y0 - gutter_gap_f
    if pane.y0 >= frame_h_f or not (math.isfinite(cap_y0) and math.isfinite(cap_y1)) or cap_y1 > frame_h_f:
        return {
            "ok": False,
            "verdict": "PLAN_PANE_OUT_OF_FRAME",
            "strategy_used": "relocate_above_pane",
            "caption_rect": None,
            "mapped_plan_pane_rect": pane.as_tuple(),
            "terminal_scale_y": 1.0,
            "fits_below_top_hud": False,
            "naive_check": naive_chk,
        }
    cap = Rect(margin_x_f, cap_y0, frame_w_f - margin_x_f, cap_y1)
    fits_hud = cap.y0 >= top_hud_height_f + gutter_gap_f
    chk = check_caption_plan_pane_occlusion(cap, pane, gutter_gap=gutter_gap)
    ok = fits_hud and chk["ok"]
    return {"ok": ok, "verdict": "PASS" if ok else ("TOP_HUD_TEXT_COLLISION" if not fits_hud else "CAPTION_OCCLUDES_PLAN_PANE"), "strategy_used": "relocate_above_pane", "caption_rect": cap.as_tuple(), "mapped_plan_pane_rect": pane.as_tuple(), "terminal_scale_y": 1.0, "fits_below_top_hud": fits_hud, "check": chk, "naive_check": naive_chk}


def evaluate_demo_hud_qa(*, frame_w: int = 1920, frame_h: int = 1080, margin: int = 64, left_text: str, right_text: str, plan_pane_rect=None, palette_hex=tuple(sorted(CALIBER_V21_PALETTE)), strategy: str = "auto") -> dict:
    hud = measure_and_fit_hud_row(frame_w, margin, left_text, right_text)
    cap = plan_terminal_demo_caption_safe_zone(frame_w=frame_w, frame_h=frame_h, margin_x=margin, plan_pane_rect=plan_pane_rect, strategy=strategy)
    pal = validate_caliber_v21_palette(palette_hex)
    bad = [v for v in (hud["verdict"], cap["verdict"], pal["verdict"]) if v != "PASS"]
    return {"ok": not bad, "verdicts": bad or ["PASS"], "hud_row": hud, "caption_safe_zone": cap, "palette_check": pal}
