#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shared text layout for burned-in captions and text cards (Pillow renderers).

Why this exists (WW2 horizontal render, owner 2026-12-12: "alignment is important and so is symmetry"): the first renderer
placed every word by its OWN ink box (so the baseline moved from word to word), ignored the glyph's left bearing (so text
sat off-centre in its pill) and let the highlight pill change the padding. Every rule below is the fix for one of those:

* one shared baseline per line: words are drawn with anchor "ls" (left, baseline) at the SAME y, never centred one by one;
* ink-box maths: the horizontal position comes from the INK box of the rendered glyphs (left bearing included), not from
  the advance width or from font.getbbox();
* constant word slots: every word owns a slot (ink width + 2 * slot_pad) whether or not it is highlighted, and the gap
  between slots is constant, so the highlight changes colour only and never layout or word spacing;
* the line block is centred on the declared axis by its ink extent; text blocks (cards) are centred by their ink union, so
  the top and bottom padding match;
* multi-line captions are balanced (minimum raggedness) and share one line pitch;
* Arabic is shaped per word with direction="rtl" (needs Pillow built with libraqm) and mixed RTL/LTR runs are ordered
  visually with LTR terms kept as one run (same rule as the Remotion bidiRuns.ts).

Numbers come from shared/house-standards.json (text_alignment.*, via house_standards.py); the module itself holds no
house number except constructor defaults for pure geometry (padding, gap), which a renderer may override.

API (all coordinates are integer pixels, y grows downwards):
    ink_box(font, text, direction=None)            -> (l, t, r, b) of the rendered glyphs relative to the origin at the baseline
    cap_height(font, ref="H")                      -> int
    draw_ink_text(draw, text, font, x_ink, baseline, fill, direction=None, anchor="left"|"center"|"right")
    layout_caption(words, fonts, box_w, box_h, ...) -> dict (slots, baseline, line boxes, font)
    stack_layout(items, box_y0, box_y1, cx=..|x_left=..)  -> list of positioned items (cards, name plates)
    pill_text(draw, text, font, rect|cx+cy, ...)   -> centres a label in a pill by its ink and the cap band
    export_regions(...)                            -> text_layout/v1 dict read by skills/video-qa-gate/scripts/text_alignment.py
"""
from __future__ import annotations

import re
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw

INK_THR = 64  # 0-255 antialias threshold that counts as ink
_RTL_RE = re.compile("[\u0590-\u08FF\uFB1D-\uFDFF\uFE70-\uFEFF]")
_LATIN_RE = re.compile("[A-Za-z0-9]")


def text_kw(direction: str | None) -> dict:
    """Extra ImageDraw.text arguments: RTL needs libraqm (checked by require_raqm)."""
    return {"direction": "rtl", "language": "ar"} if direction == "rtl" else {}


def require_raqm() -> None:
    from PIL import features
    if not features.check("raqm"):
        raise RuntimeError("Pillow without libraqm cannot shape Arabic (disconnected glyphs): install libraqm or render Arabic in Remotion/libass")


@lru_cache(maxsize=16384)
def ink_box(font, text: str, direction: str | None = None) -> tuple[int, int, int, int]:
    """Ink bounding box (l, t, r, b), right/bottom exclusive, relative to the origin on the baseline (anchor "ls")."""
    if not text:
        return (0, 0, 0, 0)
    size = int(getattr(font, "size", 32))
    pad = size
    w = int(font.getlength(text, **({"direction": "rtl"} if direction == "rtl" else {}))) + 4 * pad
    h = size * 4
    ox, oy = 2 * pad, int(size * 2.6)
    im = Image.new("L", (w, h), 0)
    ImageDraw.Draw(im).text((ox, oy), text, font=font, fill=255, anchor="ls", **text_kw(direction))
    a = np.asarray(im) > INK_THR
    cols = np.flatnonzero(a.any(axis=0))
    rows = np.flatnonzero(a.any(axis=1))
    if not len(cols):
        return (0, 0, 0, 0)
    return (int(cols[0]) - ox, int(rows[0]) - oy, int(cols[-1]) + 1 - ox, int(rows[-1]) + 1 - oy)


def cap_band(font, ref: str = "HE") -> tuple[int, int]:
    """Return (cap_top, cap_bot) relative to the baseline (anchor 'ls') from uppercase reference glyphs."""
    _, t, _, b = ink_box(font, ref)
    if t == 0 and b == 0:
        _, t, _, b = ink_box(font, "H")
    return (int(t), int(b))


def cap_height(font, ref: str = "H") -> int:
    return -ink_box(font, ref)[1]


def word_direction(word: str) -> str | None:
    """'rtl' for a word with Arabic/Hebrew letters, 'ltr' for Latin letters or digits, None for punctuation only."""
    if _RTL_RE.search(word):
        return "rtl"
    return "ltr" if _LATIN_RE.search(word) else None


def visual_order(words: list[str], base: str = "ltr") -> list[int]:
    """Left-to-right visual order of logical word indexes (UAX #9 reduced to word runs).

    Consecutive LTR words form ONE run that keeps its inner order inside an RTL line (so "Half Life 2" never reverses);
    in an LTR line a run of RTL words reads right to left. Punctuation-only words follow the previous word's direction."""
    dirs: list[str] = []
    for w in words:
        d = word_direction(w) or (dirs[-1] if dirs else base)
        dirs.append(d)
    runs: list[list[int]] = []
    for i, d in enumerate(dirs):
        if runs and dirs[runs[-1][0]] == d:
            runs[-1].append(i)
        else:
            runs.append([i])
    out: list[int] = []
    seq = runs if base == "ltr" else list(reversed(runs))
    for run in seq:
        out += list(reversed(run)) if dirs[run[0]] == "rtl" else run
    return out


def draw_ink_text(draw, text, font, x_ink, baseline, fill, direction=None, anchor="left") -> tuple[int, int, int, int]:
    """Draw text with its INK edge (left/right) or INK centre at x_ink and its baseline at y=baseline. Returns the ink rect."""
    l, t, r, b = ink_box(font, text, direction)
    if anchor == "left":
        ox = x_ink - l
    elif anchor == "right":
        ox = x_ink - r
    else:
        ox = int(round(x_ink - (l + r) / 2))
    draw.text((ox, baseline), text, font=font, fill=fill, anchor="ls", **text_kw(direction))
    return (ox + l, baseline + t, ox + r, baseline + b)


def balanced_lines(widths: list[int], max_w: int, gap: int) -> list[list[int]]:
    """Split word indexes into the fewest lines that fit max_w, with the least raggedness (squared slack), never an orphan word if avoidable."""
    n = len(widths)
    def line_w(i, j):  # words i..j-1
        return sum(widths[i:j]) + gap * (j - i - 1)
    for nlines in range(1, n + 1):
        INF = float("inf")
        best = [[INF] * (n + 1) for _ in range(nlines + 1)]
        cut = [[0] * (n + 1) for _ in range(nlines + 1)]
        best[0][0] = 0.0
        for k in range(1, nlines + 1):
            for j in range(1, n + 1):
                for i in range(k - 1, j):
                    w = line_w(i, j)
                    if w > max_w or best[k - 1][i] == INF:
                        continue
                    cost = best[k - 1][i] + (max_w - w) ** 2
                    if cost < best[k][j]:
                        best[k][j], cut[k][j] = cost, i
        if best[nlines][n] < float("inf"):
            lines, j = [], n
            for k in range(nlines, 0, -1):
                i = cut[k][j]
                lines.append(list(range(i, j))); j = i
            return lines[::-1]
    return [[i] for i in range(n)]


def layout_caption(words: list[str], fonts: list, box_w: int, box_h: int, *, base: str = "ltr", axis_x: float | None = None,
                   pad_x: int = 34, slot_pad: int = 9, gap: int = 12, pill_pad_v: int = 13, line_pitch: float = 1.35,
                   ref: str = "H", max_lines: int = 2) -> dict:
    """Lay out one caption chunk inside a plate of box_w x box_h (plate coordinates).

    fonts: candidates, largest first; the first one whose single line fits box_w - 2 * pad_x wins (else the smallest is wrapped
    into balanced lines, at most max_lines). Every word owns a slot of ink width + 2 * slot_pad, so the highlight (a pill drawn
    over the slot) never moves anything. Returns {"font", "baseline" (first line), "lines": [{"baseline", "slots": [...]}]} where a slot
    is {"i": logical index, "text", "dir", "origin_x", "ink": (x0,y0,x1,y1), "slot": (x0,y0,x1,y1)} in visual order."""
    if not words:
        raise ValueError("no words")
    axis = box_w / 2.0 if axis_x is None else float(axis_x)
    order = visual_order(words, base)
    dirs = [word_direction(w) or base for w in words]
    avail = box_w - 2 * pad_x
    chosen, lines = fonts[-1], None
    for f in fonts:
        sw = [ink_box(f, w, dirs[i] if dirs[i] == "rtl" else None) for i, w in enumerate(words)]
        widths = [(b[2] - b[0]) + 2 * slot_pad for b in sw]
        if sum(widths) + gap * (len(words) - 1) <= avail:
            chosen, lines = f, [list(range(len(words)))]
            break
    if lines is None:
        sw = [ink_box(chosen, w, dirs[i] if dirs[i] == "rtl" else None) for i, w in enumerate(words)]
        widths = [(b[2] - b[0]) + 2 * slot_pad for b in sw]
        lines = balanced_lines(widths, avail, gap)
        if len(lines) > max_lines:
            raise ValueError(f"caption needs {len(lines)} lines at the smallest font (max {max_lines}): regroup the words")
    cap_t, cap_b = cap_band(chosen, ref if len(ref) >= 2 else "HE")
    cap = (cap_b - cap_t) if (cap_b - cap_t) > 0 else cap_height(chosen, ref)
    cap_mid = (cap_t + cap_b) / 2.0
    pill_half_h = cap / 2.0 + pill_pad_v
    pitch = int(round(chosen.size * line_pitch))
    n = len(lines)
    first_base = int(round(box_h / 2.0 - (n - 1) * pitch / 2.0 - cap_mid))
    out_lines = []
    for li, idxs in enumerate(lines):
        base_y = first_base + li * pitch
        pill_y0 = int(round(base_y + cap_mid - pill_half_h))
        pill_y1 = int(round(base_y + cap_mid + pill_half_h))
        sub = [words[i] for i in idxs]
        vis = [idxs[k] for k in visual_order(sub, base)]
        ws = [widths[i] for i in vis]
        total = sum(ws) + gap * (len(vis) - 1)
        x = axis - total / 2.0
        slots = []
        for i, w_slot in zip(vis, ws):
            d = "rtl" if dirs[i] == "rtl" else None
            l, t, r, b = ink_box(chosen, words[i], d)
            x0 = int(round(x))
            ink_x0 = x0 + slot_pad
            slots.append({"i": i, "text": words[i], "dir": dirs[i], "origin_x": ink_x0 - l,
                          "ink": (ink_x0, base_y + t, ink_x0 + (r - l), base_y + b),
                          "slot": (x0, pill_y0, x0 + w_slot, pill_y1)})
            x += w_slot + gap
        out_lines.append({"baseline": base_y, "slots": slots})
    return {"font": chosen, "cap": cap, "baseline": first_base, "lines": out_lines, "slot_pad": slot_pad, "gap": gap, "base": base}


def draw_caption(draw, lay: dict, active: int | None, *, text_fill, spoken_fill=None, active_fill, pill_fill, pill_radius: int = 11,
                 spoken_upto: int | None = None) -> None:
    """Paint a layout_caption() result. The active word gets a pill drawn over its SLOT (same box for every word), nothing else moves."""
    font = lay["font"]
    for ln in lay["lines"]:
        for s in ln["slots"]:
            on = active is not None and s["i"] == active
            if on:
                draw.rounded_rectangle(s["slot"], radius=pill_radius, fill=pill_fill)
            col = active_fill if on else (spoken_fill if (spoken_fill and spoken_upto is not None and s["i"] < spoken_upto) else text_fill)
            draw.text((s["origin_x"], ln["baseline"]), s["text"], font=font, fill=col, anchor="ls", **text_kw("rtl" if s["dir"] == "rtl" else None))


def stack_layout(items: list[dict], box_y0: float, box_y1: float, *, cx: float | None = None, x_left: float | None = None,
                 x_right: float | None = None) -> list[dict]:
    """Stack text lines and fixed-height graphics in a box so the ink block is centred vertically (equal top and bottom padding).

    items: {"text", "font", "gap": px of clear space ABOVE this item (ignored for the first), "dir": None|"rtl", "align": "center"|"left"|"right"}
           or {"h": px, "gap": px} for a graphic (bars, rule) that the caller draws at the returned "top".
    Each result adds "top" (ink top), "baseline" and "x" (ink-anchored origin of text: pass to draw_ink_text as x_ink with its anchor)."""
    heights = []
    for it in items:
        if "text" in it:
            l, t, r, b = ink_box(it["font"], it["text"], it.get("dir"))
            heights.append((b - t, t))
        else:
            heights.append((int(it["h"]), 0))
    total = sum(h for h, _ in heights) + sum(int(it.get("gap", 0)) for it in items[1:])
    y = int(round(box_y0 + ((box_y1 - box_y0) - total) / 2.0))
    out = []
    for k, (it, (h, t)) in enumerate(zip(items, heights)):
        if k:
            y += int(it.get("gap", 0))
        o = dict(it)
        o["top"] = y
        o["h"] = h
        if "text" in it:
            o["baseline"] = y - t
            al = it.get("align", "center")
            o["x"] = (cx if al == "center" else x_left if al == "left" else x_right)
            o["anchor"] = al
        y += h
        out.append(o)
    return out


def pill_text(draw, text, font, *, cx=None, x_left=None, cy, pad_x: int = 14, pad_v: int = 8, fill, text_fill, outline=None,
              radius: int = 10, width: int = 1, direction=None, ref: str = "H") -> dict:
    """A label in a pill: pill width = ink width + 2 * pad_x (equal left/right ink padding), text on the cap-band centre of the pill.
    Position by cx (centre) or x_left (pill left edge). Returns {"rect", "ink", "baseline"}."""
    l, t, r, b = ink_box(font, text, direction)
    w = (r - l) + 2 * pad_x
    cap = cap_height(font, ref)
    h = cap + 2 * pad_v
    x0 = int(round(cx - w / 2.0)) if cx is not None else int(x_left)
    y0 = int(round(cy - h / 2.0))
    rect = (x0, y0, x0 + w, y0 + h)
    if fill is not None or outline is not None:
        draw.rounded_rectangle(rect, radius=radius, fill=fill, outline=outline, width=width)
    base = y0 + pad_v + cap
    ink = draw_ink_text(draw, text, font, x0 + pad_x, base, text_fill, direction, "left")
    return {"rect": rect, "ink": ink, "baseline": base}


def export_regions(frame_w: int, frame_h: int, regions: list[dict]) -> dict:
    """text_layout/v1 document (the layout-data input of text_alignment.py). Each region:
    {"id", "kind": caption|card|hud, "box": {x,y,w,h} (frame coords), "align": center|left|right, "axis_x": optional, "container": {x,y,w,h} optional,
     "lines": [{"baseline": y, "words": [{"text", "ink": [x0,y0,x1,y1]}]}], "states": optional list of lines-lists, one per highlight state}"""
    return {"schema": "text_layout/v1", "frame": {"w": int(frame_w), "h": int(frame_h)}, "regions": regions}


def caption_region(rid: str, lay: dict, plate_x: int, plate_y: int, plate_w: int, plate_h: int, *, kind: str = "caption") -> dict:
    """Region record for a layout_caption() plate placed at (plate_x, plate_y) in the frame."""
    lines = []
    for ln in lay["lines"]:
        lines.append({"baseline": plate_y + ln["baseline"],
                      "words": [{"text": s["text"], "ink": [plate_x + s["ink"][0], plate_y + s["ink"][1], plate_x + s["ink"][2], plate_y + s["ink"][3]]}
                                for s in sorted(ln["slots"], key=lambda s: s["ink"][0])]})
    box = {"x": plate_x, "y": plate_y, "w": plate_w, "h": plate_h}
    return {"id": rid, "kind": kind, "box": box, "container": box, "align": "center", "axis_x": plate_x + plate_w / 2.0, "lines": lines}


def _ink_width(font, text: str, direction: str | None = None) -> int:
    if not text:
        return 0
    l, _t, r, _b = ink_box(font, text, direction)
    return max(0, int(r - l))


def wrap_text_to_width(
    text: str,
    font,
    max_w: int,
    *,
    direction: str | None = None,
    max_lines: int | None = None,
) -> list[str]:
    """Wrap text into lines whose real ink widths stay <= max_w px (splits oversized tokens char-by-char)."""
    if not isinstance(max_w, int) or isinstance(max_w, bool) or max_w <= 0:
        raise ValueError(f"max_w must be a positive integer, got {max_w!r}")
    if max_lines is not None and (not isinstance(max_lines, int) or isinstance(max_lines, bool) or max_lines < 1):
        raise ValueError(f"max_lines must be >= 1 when set, got {max_lines!r}")
    if not text.strip():
        return []

    out: list[str] = []
    for para in text.splitlines():
        words = para.split()
        if not words:
            continue
        cur = ""
        for word in words:
            cand = word if not cur else f"{cur} {word}"
            if _ink_width(font, cand, direction) <= max_w:
                cur = cand
                continue
            if cur:
                out.append(cur)
                cur = ""
            if _ink_width(font, word, direction) <= max_w:
                cur = word
                continue
            # Single token wider than max_w: split character by character cleanly.
            piece = ""
            for ch in word:
                nxt = piece + ch
                if piece and _ink_width(font, nxt, direction) > max_w:
                    out.append(piece)
                    piece = ch
                else:
                    piece = nxt
            cur = piece
        if cur:
            out.append(cur)

    if max_lines is not None and len(out) > max_lines:
        raise ValueError(f"wrapped text needs {len(out)} lines, exceeding max_lines={max_lines}")
    return out


def check_text_container_overflow(
    lines: list[str],
    font,
    container_w: int,
    *,
    pad_x: int = 0,
    direction: str | None = None,
) -> dict:
    """Verify rendered ink width of each line fits inside container_w - 2 * pad_x."""
    if not isinstance(container_w, int) or isinstance(container_w, bool) or container_w <= 0:
        raise ValueError(f"container_w must be positive, got {container_w!r}")
    if not isinstance(pad_x, int) or isinstance(pad_x, bool) or pad_x < 0:
        raise ValueError(f"pad_x must be >= 0, got {pad_x!r}")
    avail_w = container_w - 2 * pad_x
    if avail_w <= 0:
        raise ValueError(f"container_w ({container_w}) - 2 * pad_x ({pad_x}) must be > 0")

    overflows: list[dict] = []
    max_line_w = 0
    for idx, line in enumerate(lines):
        w = _ink_width(font, line, direction)
        max_line_w = max(max_line_w, w)
        if w > avail_w:
            overflows.append({"line_index": idx, "text": line, "width": w, "overflow_px": w - avail_w})
    return {"ok": len(overflows) == 0, "avail_w": avail_w, "max_line_w": max_line_w, "overflows": overflows}
