#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""text_alignment.py: alignment and symmetry gate for burned-in captions and text cards (house text_alignment.*).

  text_alignment.py check REGIONS.json [--video FINAL.mp4 | --image FRAME.png] [--layout LAYOUT.json] [--report OUT.json] [--annotate DIR]

Measures the RENDERED frames (ink boxes of the text inside each declared region) and, where the renderer exported it, the
layout data (text_layout/v1, shared/scripts/text_layout.py). Pixels are the judge: layout data only adds an exact cross-check.
Per region it checks (house keys in parentheses, all from shared/house-standards.json, none typed here):
  baseline     every word of a line sits on one baseline (baseline_dev_px_max)
  centre       the line block is centred on the declared axis (center_offset_px_max_1080w, scaled by frame width / 1080)
  edges        left/right aligned blocks share one edge (edge_dev_px_max)
  gaps         word gaps are even: coefficient of variation and spread (word_gap_cv_max, word_gap_spread_px_max; min_words_for_gap)
  pad_lr/pad_tb  ink block inside its container: equal left/right and top/bottom padding (pad_lr_diff_px_max, pad_tb_diff_px_max)
  pill_pad     text inside each highlight pill: equal left/right padding (pad_lr_diff_px_max)
  pitch/balance  multi-line blocks: one line pitch (line_pitch_dev_px_max) and balanced widths (line_balance_min_ratio)
  row          regions sharing "row" (a HUD strip) sit on one baseline (baseline_dev_px_max)
  highlight    the same chunk in several highlight states (regions sharing "group") does not move (highlight_shift_px_max)
  safe         the ink stays inside the house safe zone of the frame's orientation (safe_zones_1080x1920 / safe_zones_1920x1080)
REGIONS.json: {"regions": [{"id", "kind": "caption|card|hud", "box": {x,y,w,h}, "t": s | "t0","t1": s | "image": path, "reserved_above_px": N, "ignore": [{x,y,w,h}] (animated decoration), "row": "name",
  "text_colors": [[r,g,b],..], "highlight_colors": [[r,g,b],..], "color_tol": 40, "auto_thr": 48, "inset": 0,
  "align": "center|left|right", "axis_x": px, "container": {x,y,w,h}, "checks": [..], "group": "name", "safe": true|false}]}
Without text_colors the ink is whatever differs from the region's median colour (auto mode; use it for cards and HUD bars).
Exit 0 pass, 1 a check failed, 2 bad input."""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import heavy_build_lock  # noqa: E402
import house_standards  # noqa: E402

DEFAULT_CHECKS = {
    "caption": ["baseline", "centre", "gaps", "pad_lr", "pill_pad", "pill_coplanar", "pitch", "balance", "highlight", "safe"],
    "card": ["baseline", "centre", "edges", "pad_lr", "pad_tb", "pill_coplanar", "highlight", "safe"],
    "hud": ["baseline", "safe"],
}


def tol() -> dict:
    return dict(house_standards.get("text_alignment"))


# ---------------------------------------------------------------- measuring pixels
def _near(arr: np.ndarray, colors, t: int) -> np.ndarray:
    m = np.zeros(arr.shape[:2], bool)
    for c in colors:
        m |= (np.abs(arr.astype(np.int16) - np.array(c, np.int16)).max(axis=2) <= t)
    return m


def ink_mask(crop: np.ndarray, region: dict) -> np.ndarray:
    t = int(region.get("color_tol", 40))
    if region.get("text_colors"):
        mask = _near(crop, region["text_colors"], t)
    elif region.get("highlight_colors"):
        mask = np.zeros(crop.shape[:2], bool)  # only the text inside the highlight pills counts
    else:
        bg = np.median(crop.reshape(-1, 3), axis=0)
        mask = np.abs(crop.astype(np.int16) - bg.astype(np.int16)).max(axis=2) > int(region.get("auto_thr", 48))
    if region.get("highlight_colors"):
        from scipy import ndimage
        hm = _near(crop, region["highlight_colors"], t)
        lab, n = ndimage.label(hm)
        for k in range(1, n + 1):
            ys, xs = np.nonzero(lab == k)
            if len(ys) < 150:
                continue
            y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
            inner = ~hm[y0:y1, x0:x1]
            l2, n2 = ndimage.label(inner)
            keep = np.zeros_like(inner)
            for j in range(1, n2 + 1):
                comp = l2 == j
                cy, cx = np.nonzero(comp)
                if cy.min() == 0 or cx.min() == 0 or cy.max() == inner.shape[0] - 1 or cx.max() == inner.shape[1] - 1:
                    continue  # touches the pill border: the rounded-corner background, not text
                keep |= comp
            mask[y0:y1, x0:x1] |= keep
            pills = region.setdefault("_pills", [])
            pills.append((int(x0), int(y0), int(x1), int(y1)))
    return mask


def _runs(flags: np.ndarray, min_gap: int) -> list[tuple[int, int]]:
    """Runs of True in a 1-D bool array; runs separated by fewer than min_gap False are merged. End exclusive."""
    idx = np.flatnonzero(flags)
    if not len(idx):
        return []
    runs, s, p = [], int(idx[0]), int(idx[0])
    for i in idx[1:]:
        i = int(i)
        if i - p - 1 >= min_gap:
            runs.append((s, p + 1)); s = i
        p = i
    runs.append((s, p + 1))
    return runs


def word_baseline(m: np.ndarray) -> int:
    """Baseline row (exclusive) of one word mask: flat-bottomed glyph baseline, discounting Arabic connected descenders."""
    from scipy import ndimage
    lab, n = ndimage.label(m, structure=np.ones((3, 3)))
    if n == 0:
        return 0
    objs = ndimage.find_objects(lab)
    hs = [o[0].stop - o[0].start for o in objs]
    top = max(hs)
    # Arabic punctuation (؟ ، ؛) is a short component whose ink ends above the letter baseline.
    letter_bottoms = [o[0].stop for o, h in zip(objs, hs) if h >= 0.62 * top]
    punct_floor = (max(letter_bottoms) - max(2, int(round(0.18 * top)))) if letter_bottoms else None
    bottoms = []
    for o, h in zip(objs, hs):
        if h < 0.5 * top:
            continue
        if punct_floor is not None and h < 0.72 * top and o[0].stop < punct_floor:
            continue
        bottoms.append(o[0].stop)
    if not bottoms:
        bottoms = [o[0].stop for o, h in zip(objs, hs) if h >= 0.5 * top]
    comp_base = int(min(bottoms))
    tall_bottoms = [o[0].stop for o, h in zip(objs, hs) if h >= 0.72 * top]
    if len(bottoms) >= 3 and tall_bottoms:
        tall_min = int(min(tall_bottoms))
        if tall_min > comp_base + 2:
            rm_all = m.sum(axis=1)
            # Only lift baseline to tall_min when lower rows remain broad (not narrow g/j/p/q/y descender tails).
            tail_rows = rm_all[max(comp_base, tall_min - 2):tall_min]
            if (
                tall_min <= m.shape[0]
                and int(rm_all[comp_base:tall_min].max()) >= 0.35 * m.shape[1]
                and len(tail_rows) > 0
                and int(tail_rows.max()) >= 0.28 * m.shape[1]
            ):
                comp_base = tall_min
    sub = m[:comp_base]
    H, W = sub.shape
    if H >= 8 and W >= 12 and (len(bottoms) == 1 or 2 <= len(bottoms) <= 3):
        rm = sub.sum(axis=1)
        # Short 2-component Arabic particles (e.g. U+0625 إ + ن in Handjet, W < 0.75 * H):
        # avoid shifting the baseline down into the sub-baseline hamza / descender bowl (#27).
        if len(bottoms) == 2 and W < 0.75 * H:
            if comp_base <= int(0.88 * m.shape[0]):
                return comp_base
            lo_s2 = int(0.40 * H)
            lo_rm2 = rm[lo_s2:]
            if len(lo_rm2):
                max_lo2 = int(lo_rm2.max())
                pk2 = lo_s2 + int(np.argmax(lo_rm2))
                if max_lo2 >= int(0.48 * W) and pk2 >= int(0.84 * H):
                    body_lo, body_hi = int(0.55 * H), int(0.65 * H)
                    for r in range(max(body_hi, 1), pk2):
                        prior_max = int(rm[body_lo:r].max()) if r > body_lo else 0
                        if prior_max > 0 and rm[r] <= 0.75 * prior_max and rm[r] <= 0.50 * max_lo2:
                            return r
        lo_start = int(0.35 * H) if len(bottoms) == 1 else int(0.40 * H)
        # NVENC yuv420p 2x2 chroma subsampling can dip narrow 2-3 component Arabic strokes (e.g. 'رمز') to ~0.50
        min_density = 0.38 if len(bottoms) == 1 else 0.48
        lo_rm = rm[lo_start:]
        if len(lo_rm):
            max_lo = int(lo_rm.max())
            if max_lo >= min_density * W:
                pk = int(np.argmax(lo_rm))
                stop_r = len(lo_rm)
                for r in range(pk + 1, len(lo_rm)):
                    if lo_rm[r] < 0.45 * max_lo:
                        stop_r = r
                        break
                dense = np.flatnonzero(lo_rm[:stop_r] >= 0.62 * max_lo)
                if len(dense):
                    row_base = lo_start + int(dense[-1]) + 1
                    if row_base < comp_base:
                        return min(comp_base, row_base)
    elif H >= 12 and W >= 12 and len(bottoms) >= 4 and (max(bottoms) - min(bottoms)) <= 1:
        # Multi-component all-descender Latin words (e.g. "pgyq"): only discount a genuine deep narrow tail
        # (>= 20% of H and >= 4 rows) where every trailing row stays strictly below 35% of the body peak.
        rm = sub.sum(axis=1)
        lo_start = int(0.35 * H)
        lo_rm = rm[lo_start:]
        if len(lo_rm):
            max_lo = int(lo_rm.max())
            if max_lo >= 0.45 * W:
                dense = np.flatnonzero(lo_rm >= 0.62 * max_lo)
                if len(dense):
                    row_base = lo_start + int(dense[-1]) + 1
                    tail = rm[row_base:comp_base]
                    if len(tail) >= max(4, int(0.20 * H)) and int(tail.max()) < 0.35 * max_lo:
                        return row_base
    return comp_base


def segment(mask: np.ndarray, ox: int, oy: int) -> list[dict]:
    """Lines -> words with ink box and baseline, in frame coordinates (ox, oy = crop origin)."""
    rows = mask.any(axis=1)
    tall = max([b - a for a, b in _runs(rows, 1)] or [0])
    lines = []
    for ra, rb in _runs(rows, max(3, int(round(0.18 * tall)))):
        sub = mask[ra:rb]
        h = rb - ra
        words = []
        for ca, cb in _runs(sub.any(axis=0), max(5, int(round(0.32 * h)))):
            wm = sub[:, ca:cb]
            if int(wm.sum()) < 12:
                continue  # antialias speck (rounded-corner leftovers), not text
            ys = np.flatnonzero(wm.any(axis=1))
            y0, y1 = ra + int(ys[0]), ra + int(ys[-1]) + 1
            words.append({"ink": [ox + ca, oy + y0, ox + cb, oy + y1], "baseline": oy + ra + word_baseline(wm[ys[0]:ys[-1] + 1]) + int(ys[0]) , "area": int(wm.sum())})
        if words:
            hs = sorted(w["ink"][3] - w["ink"][1] for w in words)
            med = hs[len(hs) // 2]
            real = [w for w in words if (w["ink"][3] - w["ink"][1]) >= 0.45 * med] if len(words) > 2 else words  # drop separator dots
            lines.append({"words": real})
    for ln in lines:
        ln["baseline"] = float(np.median([w["baseline"] for w in ln["words"]]))
    return lines


# ---------------------------------------------------------------- metrics on lines (shared by pixels and layout data)
def block_ink(lines) -> list[float]:
    xs0 = [w["ink"][0] for l in lines for w in l["words"]]; xs1 = [w["ink"][2] for l in lines for w in l["words"]]
    ys0 = [w["ink"][1] for l in lines for w in l["words"]]; ys1 = [w["ink"][3] for l in lines for w in l["words"]]
    return [min(xs0), min(ys0), max(xs1), max(ys1)]


def measure(region: dict, lines: list[dict], W: int, H: int, T: dict, checks: list[str], pills=None) -> list[dict]:
    res = []
    def add(name, value, limit, ok=None, note=""):
        res.append({"region": region["id"], "check": name, "value": None if value is None else round(float(value), 2), "limit": limit,
                    "ok": bool(value is None or value <= limit) if ok is None else ok, "note": note})
    if not lines:
        if region.get("optional") is True or region.get("absent_ok") is True:
            return [{"region": region["id"], "check": "found", "value": 0, "limit": 0, "ok": True, "note": "optional region absent"}]
        return [{"region": region["id"], "check": "found", "value": 0, "limit": 1, "ok": False, "note": "no text ink found in the region box"}]
    s = W / 1080.0
    x0, y0, x1, y1 = block_ink(lines)
    box = region["box"]
    y0 -= float(region.get("reserved_above_px", 0))  # animated decoration (bars) above the text counts as part of the block for padding
    axis = region.get("axis_x", box["x"] + box["w"] / 2.0)
    align = region.get("align", "center")
    if "baseline" in checks:
        dev = 0.0
        for l in lines:
            ws = [w for w in l["words"] if (w["ink"][2] - w["ink"][0]) >= 0.5 * (w["ink"][3] - w["ink"][1])]  # narrow marks ("/", "|", "I") have no reliable baseline
            bs = [w["baseline"] for w in ws if len(ws) > 1]
            if bs:
                dev = max(dev, max(bs) - min(bs))
        add("baseline", dev, T["baseline_dev_px_max"], note="max over lines of (lowest - highest word baseline)")
    if "centre" in checks and align == "center":
        add("centre", abs((x0 + x1) / 2.0 - axis), T["center_offset_px_max_1080w"] * s, note=f"block centre {(x0 + x1) / 2.0:.1f} vs axis {axis:.1f}")
    if "edges" in checks and align in ("left", "right") and len(lines) > 1:
        e = [min(w["ink"][0] for w in l["words"]) if align == "left" else max(w["ink"][2] for w in l["words"]) for l in lines]
        add("edges", max(e) - min(e), T["edge_dev_px_max"], note=f"{align} edges")
    if "gaps" in checks:
        gaps_all = []
        for l in lines:
            ws = sorted(l["words"], key=lambda w: w["ink"][0])
            if len(ws) >= int(T["min_words_for_gap"]):
                gaps_all.append([b["ink"][0] - a["ink"][2] for a, b in zip(ws, ws[1:])])
        if gaps_all:
            cv = max((np.std(g) / np.mean(g)) if np.mean(g) > 0 else 9.9 for g in gaps_all)
            spread = max(max(g) - min(g) for g in gaps_all)
            add("gap_cv", cv, T["word_gap_cv_max"], note="gaps " + ";".join(",".join(str(int(v)) for v in g) for g in gaps_all))
            add("gap_spread", spread, T["word_gap_spread_px_max"])
    cont = region.get("container")
    if cont and "pad_lr" in checks:
        add("pad_lr", abs((x0 - cont["x"]) - (cont["x"] + cont["w"] - x1)), T["pad_lr_diff_px_max"], note=f"left {x0 - cont['x']:.0f} right {cont['x'] + cont['w'] - x1:.0f}")
    if cont and "pad_tb" in checks:
        add("pad_tb", abs((y0 - cont["y"]) - (cont["y"] + cont["h"] - y1)), T["pad_tb_diff_px_max"], note=f"top {y0 - cont['y']:.0f} bottom {cont['y'] + cont['h'] - y1:.0f}")
    if pills and "pill_pad" in checks:
        worst, note = 0.0, ""
        for (px0, py0, px1, py1) in pills:
            inside = [w for l in lines for w in l["words"] if w["ink"][0] >= px0 - 1 and w["ink"][2] <= px1 + 1 and py0 - 1 <= (w["ink"][1] + w["ink"][3]) / 2 <= py1 + 1]
            if inside:
                a, b = min(w["ink"][0] for w in inside), max(w["ink"][2] for w in inside)
                d = abs((a - px0) - (px1 - b))
                if d > worst:
                    worst, note = d, f"pill {px0}-{px1} text {a}-{b}"
        add("pill_pad", worst, T["pad_lr_diff_px_max"], note=note)
    if pills and "pill_coplanar" in checks:
        lim_cp = float(T.get("pill_coplanar_dev_px_max", 2))
        worst_cp, note_cp = 0.0, ""
        line_pill_cys: dict[int, list[float]] = {}
        for (px0, py0, px1, py1) in pills:
            pcy = (py0 + py1) / 2.0
            for li, ln in enumerate(lines):
                inside = [w for w in ln["words"] if w["ink"][0] >= px0 - 2 and w["ink"][2] <= px1 + 2 and py0 - 2 <= (w["ink"][1] + w["ink"][3]) / 2.0 <= py1 + 2]
                if not inside:
                    continue
                line_pill_cys.setdefault(li, []).append(pcy)
                line_top = float(min(w["ink"][1] for w in ln["words"]))
                line_base = float(ln["baseline"])
                cap_span = max(1.0, line_base - line_top)
                word_top = float(min(w["ink"][1] for w in inside))
                # If line carries full cap/ascender height, pill midpoint must match [line_top, line_base] midpoint;
                # on pure x-height lines (no caps/ascenders), pill bottom overhang below baseline must never exceed top overhang (no descender sag).
                if (word_top - line_top) <= 0.12 * cap_span and max(w["ink"][3] for w in ln["words"]) > line_base + 1:
                    d_cp = abs(pcy - (line_top + line_base) / 2.0)
                else:
                    top_pad = line_top - py0
                    base_pad = py1 - line_base
                    d_cp = max(0.0, (base_pad - top_pad) / 2.0) if base_pad > top_pad else (abs(pcy - (line_top + line_base) / 2.0) if len(ln["words"]) > 1 and (line_base - line_top) >= 0.85 * (py1 - py0 - 2 * max(0.0, base_pad)) else 0.0)
                if d_cp > worst_cp:
                    worst_cp, note_cp = d_cp, f"pill_cy={pcy:.1f} vs cap_plane={(line_top + line_base) / 2.0:.1f} (top={line_top:.0f}, base={line_base:.0f})"
        for li, cys in line_pill_cys.items():
            if len(cys) > 1 and (max(cys) - min(cys)) > worst_cp:
                worst_cp = max(cys) - min(cys)
                note_cp = f"line {li} pill vertical centres drifted {cys}"
        add("pill_coplanar", worst_cp, lim_cp, note=note_cp)
    if "pitch" in checks and len(lines) > 2:
        b = [l["baseline"] for l in lines]; p = [q - a for a, q in zip(b, b[1:])]
        add("line_pitch", max(p) - min(p), T["line_pitch_dev_px_max"])
    if "balance" in checks and len(lines) > 1 and align == "center":
        wd = [max(w["ink"][2] for w in l["words"]) - min(w["ink"][0] for w in l["words"]) for l in lines]
        add("line_balance", min(wd) / max(wd), T["line_balance_min_ratio"], ok=(min(wd) / max(wd)) >= T["line_balance_min_ratio"], note="shortest / longest line (must be >= limit)")
    if "safe" in checks and region.get("safe", region.get("kind") != "hud"):
        z = house_standards.get("safe_zones_1080x1920" if H > W else "safe_zones_1920x1080")
        sx, sy = (W / 1080.0, H / 1920.0) if H > W else (W / 1920.0, H / 1080.0)
        inside = x0 >= z.get("left", 0) * sx and x1 <= W - z["right"] * sx and y0 >= z["top"] * sy and y1 <= H - z["bottom"] * sy
        add("safe_zone", 0 if inside else 1, 0, ok=inside, note=f"ink {int(x0)},{int(y0)}-{int(x1)},{int(y1)} in {W}x{H}")
    return res



def mixed_font_checks(region: dict, img, lines: list[dict], T: dict) -> list[dict]:
    """Mixed Arabic + Latin caption line (region["runs"] = [{"script": "ar"|"latin", "box": {x,y,w,h}, "text": optional}]):
    the runs of both scripts share one baseline (text_alignment.baseline_dev_px_max), and the Latin x-height matches the Arabic
    body height within typography.pair.latin_to_arabic_xheight_ratio_range (house typography.pair)."""
    P = house_standards.get("typography.pair")
    arr = np.asarray(img)
    per = {"ar": [], "latin": []}
    heights = {"ar": [], "latin": []}
    for run in region["runs"]:
        b = run["box"]
        crop = arr[int(b["y"]):int(b["y"] + b["h"]), int(b["x"]):int(b["x"] + b["w"])]
        mask = ink_mask(crop, region)
        ys = np.flatnonzero(mask.any(axis=1))
        if not len(ys):
            continue
        wm = mask[ys[0]:ys[-1] + 1]
        base = int(b["y"]) + int(ys[0]) + word_baseline(wm)
        sc = "latin" if run.get("script") == "latin" else "ar"
        per[sc].append(base)
        heights[sc].append(base - (int(b["y"]) + int(ys[0])))
    res = []
    allb = per["ar"] + per["latin"]
    if per["ar"] and per["latin"]:
        dev = max(allb) - min(allb)
        res.append({"region": region["id"], "check": "mixed_baseline", "value": float(dev), "limit": T["baseline_dev_px_max"],
                    "ok": dev <= T["baseline_dev_px_max"], "note": f"Arabic baselines {per['ar']} Latin baselines {per['latin']}"})
        # Latin x-height: use the declared text when it has x-height letters; the run ink top above the baseline otherwise
        lat = float(np.median(heights["latin"])); ar = float(np.median(heights["ar"]))
        ratio = lat / ar if ar else 0.0
        lo, hi = P["latin_to_arabic_xheight_ratio_range"]
        res.append({"region": region["id"], "check": "mixed_size", "value": round(ratio, 3), "limit": [lo, hi],
                    "ok": lo <= ratio <= hi, "note": f"Latin ink above baseline {lat:.0f}px / Arabic ink above baseline {ar:.0f}px"})
    else:
        res.append({"region": region["id"], "check": "mixed_runs", "value": 0, "limit": 1, "ok": False, "note": "runs must include both Arabic and Latin ink"})
    return res

def highlight_stability(group: list[tuple[dict, list[dict]]], T: dict) -> list[dict]:
    res = []
    base_reg, base_lines = group[0][0], group[0][1]
    base_id = base_reg["id"]
    bw = [w for l in base_lines for w in l["words"]]
    base_pills = base_reg.get("_frame_pills") or []
    for reg, lines in group[1:]:
        ws = [w for l in lines for w in l["words"]]
        if len(ws) != len(bw):
            res.append({"region": reg["id"], "check": "highlight", "value": None, "limit": T["highlight_shift_px_max"], "ok": False,
                        "note": f"{len(ws)} words vs {len(bw)} in {base_id}: the highlight changed the layout"}); continue
        shift = max(max(abs(a["ink"][0] - b["ink"][0]), abs(a["ink"][2] - b["ink"][2]), abs(a["baseline"] - b["baseline"])) for a, b in zip(ws, bw))
        res.append({"region": reg["id"], "check": "highlight", "value": round(float(shift), 2), "limit": T["highlight_shift_px_max"],
                    "ok": shift <= T["highlight_shift_px_max"], "note": f"max word shift vs {base_id}"})
        cur_pills = reg.get("_frame_pills") or []
        if len(base_lines) == 1 and len(lines) == 1 and len(base_pills) == 1 and len(cur_pills) == 1:
            lim_cp = float(T.get("pill_coplanar_dev_px_max", 2))
            p_drift = abs((cur_pills[0][1] + cur_pills[0][3]) / 2.0 - (base_pills[0][1] + base_pills[0][3]) / 2.0)
            res.append({"region": reg["id"], "check": "highlight_pill_plane", "value": round(float(p_drift), 2), "limit": lim_cp,
                        "ok": p_drift <= lim_cp, "note": f"pill vertical centre shift vs {base_id}"})
    return res


# ---------------------------------------------------------------- frames
def probe_size(video: str) -> tuple[int, int, float]:
    o = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:format=duration", "-of", "json", video], capture_output=True, text=True, timeout=30)
    d = json.loads(o.stdout or "{}")
    st = (d.get("streams") or [{}])[0]
    return int(st.get("width", 0)), int(st.get("height", 0)), float((d.get("format") or {}).get("duration", 0) or 0)


def grab_batch(video: str, timestamps: list[float]) -> dict[float, Image.Image]:
    """Single-pass decode of requested timestamps -> {round(t,3): RGB PIL.Image}."""
    import math
    o = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate,nb_frames:format=duration", "-of", "json", video],
        capture_output=True, text=True, timeout=30,
    )
    d = json.loads(o.stdout or "{}")
    st = (d.get("streams") or [{}])[0]
    w, h = int(st.get("width") or 0), int(st.get("height") or 0)
    if w <= 0 or h <= 0:
        raise ValueError(f"cannot probe {video}")
    num, _, den = str(st.get("r_frame_rate") or "30/1").partition("/")
    fps = float(num) / float(den or 1)
    nb_raw = st.get("nb_frames")
    if nb_raw and str(nb_raw).isdigit():
        nb = int(nb_raw)
    else:
        dur = float((d.get("format") or {}).get("duration") or 0.0)
        nb = max(1, int(round(dur * fps))) if dur > 0 else 1
    t_to_idx = {}
    for t in timestamps:
        rt = round(float(t), 3)
        idx = 0 if nb <= 1 else min(nb - 1, max(0, math.ceil(rt * fps - 1e-6)))
        t_to_idx[rt] = idx
    uniq = sorted(set(t_to_idx.values()))
    if not uniq:
        return {}
    expr = "+".join(f"eq(n\\,{i})" for i in uniq)
    r = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "3", "-threads", "4", "-i", video, "-vf", f"select='{expr}'", "-vsync", "0", "-frames:v", str(len(uniq)), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, timeout=900)
    fsz = w * h * 3
    if r.returncode != 0 or len(r.stdout) < len(uniq) * fsz:
        # Fallback for containers where nb_frames was unavailable
        return {rt: grab(video, rt) for rt in t_to_idx}
    by_idx = {
        idx: Image.frombytes("RGB", (w, h), r.stdout[k * fsz:(k + 1) * fsz])
        for k, idx in enumerate(uniq)
    }
    return {rt: by_idx[idx] for rt, idx in t_to_idx.items()}


def grab(video: str, t: float) -> Image.Image:
    r = subprocess.run([*(["nice", "-n", "10"] if shutil.which("nice") else []), "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1", "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, timeout=180)
    if r.returncode != 0 or not r.stdout:
        raise ValueError(f"cannot grab a frame at {t:.2f}s")
    return Image.open(io.BytesIO(r.stdout)).convert("RGB")


def region_time(r: dict) -> float | None:
    if "t" in r:
        return float(r["t"])
    if "t0" in r and "t1" in r:
        return (float(r["t0"]) + float(r["t1"])) / 2.0
    return None


def annotate(img: Image.Image, region: dict, lines, results, outdir: str) -> str:
    b = region["box"]; pad = 8
    crop = img.crop((b["x"] - pad, b["y"] - pad, b["x"] + b["w"] + pad, b["y"] + b["h"] + pad))
    sc = 2 if crop.width <= 1000 else 1
    crop = crop.resize((crop.width * sc, crop.height * sc), Image.LANCZOS)
    d = ImageDraw.Draw(crop)
    def X(x): return (x - b["x"] + pad) * sc
    def Y(y): return (y - b["y"] + pad) * sc
    for l in lines:
        for w in l["words"]:
            x0, y0, x1, y1 = w["ink"]
            d.rectangle((X(x0), Y(y0), X(x1), Y(y1)), outline=(255, 0, 80), width=1)
            d.line((X(x0), Y(w["baseline"]), X(x1), Y(w["baseline"])), fill=(0, 255, 120), width=2)
    axis = region.get("axis_x", b["x"] + b["w"] / 2.0)
    d.line((X(axis), 0, X(axis), crop.height), fill=(80, 160, 255), width=1)
    bad = [r for r in results if not r["ok"]]
    d.rectangle((0, 0, crop.width, 14), fill=(0, 0, 0))
    d.text((3, 1), ("FAIL " + " ".join(f"{r['check']}={r['value']}" for r in bad)) if bad else "PASS", fill=(255, 80, 80) if bad else (80, 255, 120))
    os.makedirs(outdir, exist_ok=True)
    p = os.path.join(outdir, f"{region['id']}.png"); crop.save(p)
    return p


def run(regions_doc: dict, video: str | None, image: str | None, layout: dict | None, outdir: str | None) -> dict:
    T = tol()
    regs = regions_doc.get("regions", [])
    if not regs:
        raise ValueError("no regions")
    full_cache: dict = {}
    W = H = 0
    if video:
        W, H, _ = probe_size(video)
        need_times = []
        for r in regs:
            if not r.get("image"):
                t = region_time(r)
                if t is None:
                    raise ValueError(f"region {r.get('id')} has no t/t0+t1 for the video")
                need_times.append(round(t, 3))
        if need_times:
            for rt, im in grab_batch(video, need_times).items():
                full_cache[("v", rt)] = im
    elif image:
        im0 = Image.open(image); W, H = im0.size
    elif layout:
        W, H = layout["frame"]["w"], layout["frame"]["h"]
    elif regs[0].get("image"):
        W, H = Image.open(regs[0]["image"]).size
    else:
        raise ValueError("give --video, --image, --layout or a per-region image")
    results, groups, annotated, rows = [], {}, [], {}
    for r in regs:
        if "id" not in r or "box" not in r:
            raise ValueError(f"malformed region: {r}")
        r = dict(r); r.pop("_pills", None)
        checks = r.get("checks") or DEFAULT_CHECKS.get(r.get("kind", "caption"), DEFAULT_CHECKS["caption"])
        lines, pills, img = None, None, None
        if video or image or r.get("image"):
            if r.get("image"):
                img = full_cache.setdefault(("i", r["image"]), Image.open(r["image"]).convert("RGB"))
            elif video:
                t = region_time(r)
                if t is None:
                    raise ValueError(f"region {r['id']} has no t/t0+t1 for the video")
                img = full_cache.setdefault(("v", round(t, 3)), grab(video, t))
            else:
                img = full_cache.setdefault(("i", image), Image.open(image).convert("RGB"))
            b = r["box"]; ins = int(r.get("inset", 0))
            x0, y0, x1, y1 = b["x"] + ins, b["y"] + ins, b["x"] + b["w"] - ins, b["y"] + b["h"] - ins
            crop = np.asarray(img)[y0:y1, x0:x1]
            mask = ink_mask(crop, r)
            for ig in r.get("ignore", []):  # animated decoration (equaliser bars, waveform) is not text
                mask[max(0, ig["y"] - y0):max(0, ig["y"] + ig["h"] - y0), max(0, ig["x"] - x0):max(0, ig["x"] + ig["w"] - x0)] = False
            lines = segment(mask, x0, y0)
            pills = [(px0 + x0, py0 + y0, px1 + x0, py1 + y0) for (px0, py0, px1, py1) in r.get("_pills", [])]
            r["_frame_pills"] = pills
        elif layout:
            lr = next((q for q in layout["regions"] if q["id"] == r["id"]), None)
            if lr is None:
                raise ValueError(f"layout has no region {r['id']}")
            lines = [{"baseline": l["baseline"], "words": [{"ink": w["ink"], "baseline": l["baseline"]} for w in l["words"]]} for l in lr["lines"]]
        res = measure(r, lines, W, H, T, checks, pills)
        if r.get("runs") and img is not None and lines:
            results += mixed_font_checks(r, img, lines, T)
        if r.get("row") and lines:
            rows.setdefault(r["row"], []).append((r["id"], float(np.median([l["baseline"] for l in lines]))))
        if r.get("group") and "highlight" in checks:
            groups.setdefault(r["group"], []).append((r, lines))
        results += res
        if outdir and img is not None:
            annotated.append(annotate(img, r, lines, res, outdir))
        # layout-data cross-check: exact numbers from the renderer's own export, same limits
        if layout and (video or image or r.get("image")):
            lr = next((q for q in layout["regions"] if q["id"] == r["id"]), None)
            if lr:
                ll = [{"baseline": l["baseline"], "words": [{"ink": w["ink"], "baseline": l["baseline"]} for w in l["words"]]} for l in lr["lines"]]
                for q in measure(r, ll, W, H, T, [c for c in checks if c not in ("pill_pad", "pill_coplanar", "safe")]):
                    q["check"] = "layout:" + q["check"]; results.append(q)
                for k, st in enumerate(lr.get("states", [])):
                    sl = [{"baseline": l["baseline"], "words": [{"ink": w["ink"], "baseline": l["baseline"]} for w in l["words"]]} for l in st]
                    for q in highlight_stability([(r, ll), ({"id": f"{r['id']}#state{k}"}, sl)], T):
                        q["check"] = "layout:highlight"; results.append(q)
    for rk, items in rows.items():
        if len(items) > 1:
            bs = [b for _, b in items]
            results.append({"region": rk, "check": "row_baseline", "value": round(max(bs) - min(bs), 2), "limit": T["baseline_dev_px_max"],
                            "ok": max(bs) - min(bs) <= T["baseline_dev_px_max"], "note": "baselines " + ", ".join(f"{i}={b:.0f}" for i, b in items)})
    for g, items in groups.items():
        if len(items) > 1:
            results += highlight_stability(items, T)
    bad = [x for x in results if not x["ok"]]
    return {"frame": {"w": W, "h": H}, "regions": len(regs), "checks": len(results), "failed": len(bad), "results": results, "annotated": annotated}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("regions"); c.add_argument("--video"); c.add_argument("--image"); c.add_argument("--layout")
    c.add_argument("--report"); c.add_argument("--annotate")
    a = ap.parse_args(argv)
    try:
        doc = json.loads(Path(a.regions).read_text(encoding="utf-8"))
        layout = json.loads(Path(a.layout).read_text(encoding="utf-8")) if a.layout else None
        with heavy_build_lock.heavy_build_lock(apply_nice=True):
            rep = run(doc, a.video, a.image, layout, a.annotate)
    except (ValueError, OSError, KeyError, json.JSONDecodeError) as e:
        print(json.dumps({"error": str(e)})); return 2
    if a.report:
        Path(a.report).write_text(json.dumps(rep, indent=1), encoding="utf-8")
    for x in rep["results"]:
        if not x["ok"]:
            print(f"FAIL {x['region']} {x['check']}: {x['value']} (limit {x['limit']}) {x['note']}")
    print(json.dumps({k: rep[k] for k in ("frame", "regions", "checks", "failed")}))
    return 1 if rep["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
