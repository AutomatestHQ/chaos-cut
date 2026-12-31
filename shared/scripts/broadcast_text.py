#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Aligned building blocks for 16:9 broadcast-style overlays drawn with Pillow (caption plate, name plate, label tags, text cards,
HUD text row). Everything is laid out by shared/scripts/text_layout.py, so the rules of house text_alignment.* hold by construction:
one baseline per line, even word slots, ink-box centring, symmetric padding, a highlight that never moves anything.

Colours and fonts are passed in (the caller owns the brand); the module holds geometry only. Every function draws on a Pillow
ImageDraw in RGBA and returns the ink boxes it placed, so a renderer can export them for the QA gate (text_layout.export_regions).
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parent))
import text_layout as tl  # noqa: E402


def caption_plate(words: list[str], active: int | None, *, fonts: list, size: tuple[int, int] = (1368, 92), base: str = "ltr",
                  fill, outline, outline_w: int = 2, radius: int = 18, text_fill, spoken_fill=None, active_fill, pill_fill,
                  spoken_upto: int | None = None, **layout_kw) -> tuple[np.ndarray, dict]:
    """Caption plate (RGBA array) with one chunk of words; the active word gets a pill over its slot. Returns (array, layout)."""
    w, h = size
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=fill, outline=outline, width=outline_w)
    lay = tl.layout_caption(words, fonts, w, h, base=base, **layout_kw)
    if len(lay["lines"]) > 1 and "pill_pad_v" not in layout_kw:
        lay = tl.layout_caption(words, fonts, w, h, base=base, pill_pad_v=5, **layout_kw)  # two lines: pills must not overlap
    tl.draw_caption(d, lay, active, text_fill=text_fill, spoken_fill=spoken_fill, active_fill=active_fill, pill_fill=pill_fill, spoken_upto=spoken_upto)
    return np.asarray(im), lay


def name_plate(kicker: str, name: str, *, kicker_font, name_font, size: tuple[int, int] = (400, 92), pad_x: int = 24, gap: int = 12,
               fill, outline, outline_w: int = 2, radius: int = 18, kicker_fill, name_fill) -> tuple[np.ndarray, dict]:
    """Two-line name plate, left aligned on ONE ink edge (pad_x), the pair centred vertically (equal top and bottom padding)."""
    w, h = size
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=fill, outline=outline, width=outline_w)
    items = tl.stack_layout([{"text": kicker, "font": kicker_font, "align": "left"}, {"text": name, "font": name_font, "gap": gap, "align": "left"}],
                            0, h, x_left=pad_x)
    ink = []
    for it, col in zip(items, (kicker_fill, name_fill)):
        ink.append(tl.draw_ink_text(d, it["text"], it["font"], it["x"], it["baseline"], col, anchor="left"))
    return np.asarray(im), {"ink": ink, "baselines": [it["baseline"] for it in items]}


def label_tag(draw, x: int, y_mid: int, text: str, font, *, active: bool, active_fill, active_text, idle_fill, idle_outline, idle_text,
              pad_x: int = 14, pad_v: int = 8, dot: bool = False) -> dict:
    """Label tag in a pill (width = ink width + 2 * pad_x, text on the cap-band centre). Returns pill_text()'s record."""
    if active:
        return tl.pill_text(draw, text, font, x_left=x, cy=y_mid, pad_x=pad_x, pad_v=pad_v, fill=active_fill, text_fill=active_text)
    return tl.pill_text(draw, text, font, x_left=x, cy=y_mid, pad_x=pad_x, pad_v=pad_v, fill=idle_fill, outline=idle_outline, text_fill=idle_text)


def text_card(draw, card_rect: tuple[int, int, int, int], items: list[dict], *, cx: float | None = None, above=None, above_h: int = 0) -> list[dict]:
    """Stack a text card's items centred in card_rect (equal top and bottom padding, every line centred on cx by its ink).

    items: {"text","font","fill","gap"}                       a centred text line
           {"pill": text, "font","fill","text_fill","pad_x","pad_v","gap","radius"}  a badge pill sized to its text
           {"rule": width_px, "thickness", "fill","gap"}      a centred rule
           {"h": px, "gap", "draw": callable(top)}            a fixed-height graphic drawn by the callable
    above: callable(top_y) draws animated decoration (equaliser bars) ABOVE the stack, above_h px tall including its gap. The decoration
    and the stack are centred TOGETHER (equal visual padding top and bottom); the QA gate measures the stack and takes the decoration
    as the region's reserved_above_px.
    Returns the placed text boxes [{"text", "ink"}]."""
    x0, y0, x1, y1 = card_rect
    cx = (x0 + x1) / 2.0 if cx is None else cx
    spec = []
    for it in items:
        if "text" in it:
            spec.append(dict(it))
        elif "pill" in it:
            spec.append({"h": tl.cap_height(it["font"]) + 2 * it.get("pad_v", 10), "gap": it.get("gap", 0), "_it": it})
        elif "rule" in it:
            spec.append({"h": it.get("thickness", 3), "gap": it.get("gap", 0), "_it": it})
        else:
            spec.append({"h": it["h"], "gap": it.get("gap", 0), "_it": it})
    placed = tl.stack_layout(spec, y0 + above_h, y1, cx=cx)
    if above is not None:
        above(placed[0]["top"])
    out = []
    for p in placed:
        it = p.get("_it")
        if it is None:
            ink = tl.draw_ink_text(draw, p["text"], p["font"], cx, p["baseline"], p["fill"], p.get("dir"), anchor="center")
            out.append({"text": p["text"], "ink": ink})
        elif "pill" in it:
            r = tl.pill_text(draw, it["pill"], it["font"], cx=cx, cy=p["top"] + p["h"] / 2.0, pad_x=it.get("pad_x", 28), pad_v=it.get("pad_v", 10),
                             fill=it["fill"], text_fill=it["text_fill"], radius=it.get("radius", 14))
            out.append({"text": it["pill"], "ink": r["ink"]})
        elif "rule" in it:
            half = it["rule"] // 2
            ym = p["top"] + p["h"] // 2
            draw.line((int(round(cx)) - half, ym, int(round(cx)) + half, ym), fill=it["fill"], width=it.get("thickness", 3))
        elif "draw" in it:
            it["draw"](p["top"])
    return out


def _font_at_size(font, size: int):
    cur = int(getattr(font, "size", size))
    if size == cur:
        return font
    variant = getattr(font, "font_variant", None)
    if callable(variant):
        return variant(size=size)
    return font


def hud_row(draw, W: int, bar_h: int, margin: int, *, badge: str, badge_font, badge_fill, badge_text, chapter: str, chapter_font, chapter_fill,
            clock: str, clock_font, clock_fill, gap: int = 22, pad_x: int = 16, pad_v: int = 9,
            min_center_gap: int = 32, min_font_size: int = 14, ellipsis_mode: str = "tail") -> dict:
    """Top HUD text row: badge pill at the left margin, chapter label after it, clock ending on the right margin (same margin both sides),
    all on one baseline (the bar's centre line, cap band centred). Enforces left_end_x + min_center_gap <= right_start_x."""
    import live_demo_hud_and_split_pane_safe_zone as hsz

    cy = bar_h / 2.0
    b = tl.pill_text(draw, badge, badge_font, x_left=margin, cy=cy, pad_x=pad_x, pad_v=pad_v, fill=badge_fill, text_fill=badge_text)
    ch_sz0 = int(getattr(chapter_font, "size", 22))
    ck_sz0 = int(getattr(clock_font, "size", 22))

    def _measure_left(txt: str, sz: int) -> float:
        if not txt:
            return 0.0
        f = _font_at_size(chapter_font, sz)
        l, _, r, _ = tl.ink_box(f, txt)
        return float(r - l)

    def _measure_right(txt: str, sz: int) -> float:
        if not txt:
            return 0.0
        f = _font_at_size(clock_font, sz)
        l, _, r, _ = tl.ink_box(f, txt)
        return float(r - l)

    fit = hsz.measure_and_fit_hud_row(
        W,
        margin,
        chapter,
        clock,
        badge_right_x=b["rect"][2],
        gap=gap,
        left_font_size=ch_sz0,
        right_font_size=ck_sz0,
        min_center_gap=min_center_gap,
        min_font_size=min_font_size,
        left_measure_fn=_measure_left,
        right_measure_fn=_measure_right,
        ellipsis_mode=ellipsis_mode,
    )
    ch_font_fit = _font_at_size(chapter_font, fit["left_font_size"])
    ck_font_fit = _font_at_size(clock_font, fit["right_font_size"])
    base = int(round(cy + tl.cap_height(ch_font_fit) / 2.0))
    ch = tl.draw_ink_text(draw, fit["left_text"], ch_font_fit, b["rect"][2] + gap, base, chapter_fill, anchor="left")
    ck = tl.draw_ink_text(draw, fit["right_text"], ck_font_fit, W - margin, base, clock_fill, anchor="right")
    return {"badge": b, "chapter_ink": ch, "clock_ink": ck, "baseline": base, "hud_fit": fit}
