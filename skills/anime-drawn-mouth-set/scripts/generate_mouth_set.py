#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Spec-driven CPU-only procedural anime mouth set generator (#66).

Samples line ink colour and skin/lower-lip tones directly from an approved head plate PNG, then draws
all 10 whole-layer swap shapes (X, X_smile, A, B, C, D, E, F, G, H) at the exact canvas size and
registration using 4x supersampling (PIL + numpy, CPU only, no hosted generation):
  - Line hierarchy: tapered upper edge with a centre break, thin/broken lower edge, colour-traced lower-lip hint;
  - One off-white teeth band, a low tongue hill (raised for H), two-tone interior;
  - Facial-hair occlusion: moustache stays in front (knockout mask above lip line), soul patch drops as jaw;
  - Strict size order (D biggest, B < C), distinct F/V lip tuck (G) and O/OO pucker (F), asymmetric smile (X_smile).
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

SHAPES = ("X", "X_smile", "A", "B", "C", "D", "E", "F", "G", "H")


def sample_palette_from_plate(plate_rgba: np.ndarray, anchor: tuple[float, float], lip_hw: float) -> dict[str, tuple[int, int, int]]:
    """Sample ink colour, skin tone, lower-lip colour-trace tone, and interior palette from the head plate."""
    h, w = plate_rgba.shape[:2]
    ax, ay = int(round(anchor[0])), int(round(anchor[1]))
    r = max(12, int(round(lip_hw * 1.4)))
    y0, y1 = max(0, ay - r), min(h, ay + r)
    x0, x1 = max(0, ax - r), min(w, ax + r)
    patch = plate_rgba[y0:y1, x0:x1]
    opaque = patch[patch[..., 3] > 200][..., :3]
    if opaque.size == 0:
        skin = (224, 186, 158)
        ink = (28, 22, 20)
    else:
        luma = 0.2126 * opaque[:, 0] + 0.7152 * opaque[:, 1] + 0.0722 * opaque[:, 2]
        # Skin = median of mid-bright pixels (50th-85th percentile)
        hi_mask = (luma >= np.percentile(luma, 45)) & (luma <= np.percentile(luma, 88))
        skin_pts = opaque[hi_mask] if hi_mask.any() else opaque
        skin = tuple(int(round(v)) for v in np.median(skin_pts, axis=0))
        # Ink = median of darkest 10% pixels
        dark_mask = luma <= np.percentile(luma, 12)
        ink_pts = opaque[dark_mask] if dark_mask.any() else opaque
        ink_med = np.median(ink_pts, axis=0)
        # Keep ink dark even on synthetic flat-skin plates
        ink = tuple(int(min(48, round(v))) for v in ink_med)

    lip_trace = (max(0, skin[0] - 42), max(0, skin[1] - 58), max(0, skin[2] - 56))
    interior_dark = (88, 34, 40)
    interior_mid = (138, 56, 62)
    tongue = (188, 102, 108)
    teeth = (236, 230, 220)
    teeth_shadow = (204, 195, 189)
    return {
        "skin": skin,
        "ink": ink,
        "lip_trace": lip_trace,
        "interior_dark": interior_dark,
        "interior_mid": interior_mid,
        "tongue": tongue,
        "teeth": teeth,
        "teeth_shadow": teeth_shadow,
    }


def _draw_tapered_lip_line(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    hw: float,
    ink: tuple[int, int, int],
    lw: float,
    *,
    smile_lift: float = 0.0,
    asymmetry: float = 0.0,
    centre_break: bool = True,
) -> None:
    """Tapered upper/rest anime lip line: heavier at corners, thin with subtle centre break."""
    steps = 36
    pts = []
    for i in range(steps + 1):
        u = -1.0 + 2.0 * (i / steps)
        x = cx + u * hw
        # Gentle smile curve + subtle right-side asymmetry
        lift = -smile_lift * (u ** 2) - asymmetry * max(0.0, u)
        y = cy + lift
        pts.append((x, y, abs(u)))
    for i in range(steps):
        x0, y0, au = pts[i]
        x1, y1, _ = pts[i + 1]
        if centre_break and au < 0.09:
            continue
        w = max(1, int(round(lw * (0.55 + 0.95 * (au ** 1.4)))))
        draw.line([(x0, y0), (x1, y1)], fill=(*ink, 255), width=w)


def _draw_open_shape(
    shape: str,
    canvas_wh: tuple[int, int],
    anchor: tuple[float, float],
    lip_hw: float,
    pal: dict[str, tuple[int, int, int]],
    ink_w: float,
    asym: float,
    facial_hair: dict[str, Any] | None = None,
    ss: int = 4,
) -> Image.Image:
    W, H = canvas_wh
    # Draw in a tight ROI at ss*x supersampling and paste into exact full canvas for speed + crispness
    pad = int(round(lip_hw * 2.6))
    ax, ay = float(anchor[0]), float(anchor[1])
    rx0 = max(0, int(round(ax - pad)))
    ry0 = max(0, int(round(ay - pad)))
    rx1 = min(W, int(round(ax + pad)))
    ry1 = min(H, int(round(ay + pad)))
    rw, rh = rx1 - rx0, ry1 - ry0

    hi = Image.new("RGBA", (rw * ss, rh * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(hi)
    cx = (ax - rx0) * ss
    cy = (ay - ry0) * ss
    hw = lip_hw * ss
    lw = ink_w * ss

    # Size order: D biggest, B smaller than C; upper lip fixed on cy, lower jaw drops downward
    params: dict[str, dict[str, Any]] = {
        "X":       {"open": 0.00, "w": 0.96, "teeth": False, "tongue": 0.0, "smile": 0.04, "break": True},
        "X_smile": {"open": 0.00, "w": 1.06, "teeth": False, "tongue": 0.0, "smile": 0.24, "break": True},
        "A":       {"open": 0.00, "w": 0.92, "teeth": False, "tongue": 0.0, "smile": 0.00, "break": False},
        "B":       {"open": 0.22, "w": 0.64, "teeth": True,  "tongue": 0.0, "smile": 0.05, "clench": True},
        "C":       {"open": 0.44, "w": 0.68, "teeth": True,  "tongue": 0.35, "smile": 0.04},
        "D":       {"open": 0.78, "w": 0.72, "teeth": True,  "tongue": 0.42, "smile": 0.02},
        "E":       {"open": 0.56, "w": 0.54, "teeth": True,  "tongue": 0.32, "round": True},
        "F":       {"open": 0.38, "w": 0.34, "teeth": False, "tongue": 0.0, "pucker": True},
        "G":       {"open": 0.24, "w": 0.66, "teeth": True,  "tongue": 0.0, "fv_tuck": True},
        "H":       {"open": 0.46, "w": 0.64, "teeth": True,  "tongue": 0.78, "l_tip": True},
    }
    p = params[shape]
    open_h = p["open"] * hw
    shw = p["w"] * hw

    if open_h <= 1.0:
        _draw_tapered_lip_line(
            d, cx, cy, shw, pal["ink"], lw,
            smile_lift=p["smile"] * hw * 0.45,
            asymmetry=asym * ss if shape == "X_smile" else 0.0,
            centre_break=bool(p.get("break", False)),
        )
        # Subtle colour-traced lower-lip hint below closed line
        hint_w = shw * 0.28
        hint_y = cy + hw * 0.14
        d.line([(cx - hint_w, hint_y), (cx + hint_w, hint_y)], fill=(*pal["lip_trace"], 140), width=max(1, int(lw * 0.55)))
    else:
        top_y = cy
        bot_y = cy + open_h
        # Interior two-tone mouth cavity (hanging from fixed upper lip line)
        box = [cx - shw, top_y, cx + shw, bot_y]
        d.ellipse(box, fill=(*pal["interior_dark"], 255))
        # Lighter lower-mid cavity tone
        inner = [cx - shw * 0.84, top_y + open_h * 0.22, cx + shw * 0.84, bot_y - open_h * 0.06]
        if inner[3] > inner[1]:
            d.ellipse(inner, fill=(*pal["interior_mid"], 255))

        # Tongue hill (raised to teeth for H/L)
        if p["tongue"] > 0:
            th = open_h * p["tongue"]
            tw = shw * (0.55 if p.get("l_tip") else 0.72)
            t_top = bot_y - th
            d.ellipse([cx - tw, t_top, cx + tw, bot_y + th * 0.25], fill=(*pal["tongue"], 255))

        # One clean off-white upper teeth band (not individual tooth ticks)
        if p["teeth"]:
            teeth_h = max(lw * 1.4, open_h * (0.48 if p.get("clench") or p.get("fv_tuck") else 0.26))
            t_box = [cx - shw * 0.88, top_y + lw * 0.3, cx + shw * 0.88, min(bot_y - lw * 0.4, top_y + teeth_h)]
            if t_box[3] > t_box[1]:
                d.rounded_rectangle(t_box, radius=max(1, int(lw)), fill=(*pal["teeth"], 255))
                # Soft tooth shadow along bottom edge of teeth band
                d.line([(t_box[0] + lw, t_box[3]), (t_box[2] - lw, t_box[3])], fill=(*pal["teeth_shadow"], 200), width=max(1, int(lw * 0.45)))

        # Distinct F/V tucked lower lip pressing against upper teeth
        if p.get("fv_tuck"):
            tuck_y = top_y + open_h * 0.56
            d.pieslice([cx - shw * 0.92, tuck_y - open_h * 0.18, cx + shw * 0.92, bot_y + open_h * 0.2], 180, 360, fill=(*pal["skin"], 255))
            d.arc([cx - shw * 0.88, tuck_y - open_h * 0.14, cx + shw * 0.88, bot_y + open_h * 0.15], 195, 345, fill=(*pal["lip_trace"], 230), width=max(1, int(lw * 0.75)))

        # Pucker lip creases for F (OO/W)
        if p.get("pucker"):
            d.arc([cx - shw * 1.35, top_y, cx - shw * 0.9, bot_y], 120, 240, fill=(*pal["lip_trace"], 150), width=max(1, int(lw * 0.5)))
            d.arc([cx + shw * 0.9, top_y, cx + shw * 1.35, bot_y], 300, 60, fill=(*pal["lip_trace"], 150), width=max(1, int(lw * 0.5)))

        # Line hierarchy: strong tapered upper edge, thin/broken lower edge, colour-traced lower-lip hint
        d.arc(box, 185, 355, fill=(*pal["ink"], 255), width=max(2, int(lw * 1.25)))
        d.arc(box, 20, 70, fill=(*pal["ink"], 195), width=max(1, int(lw * 0.6)))
        d.arc(box, 110, 160, fill=(*pal["ink"], 195), width=max(1, int(lw * 0.6)))
        # Lower lip colour-traced hint below bottom edge
        lh_w = shw * 0.36
        lh_y = bot_y + hw * 0.11
        d.line([(cx - lh_w, lh_y), (cx + lh_w, lh_y)], fill=(*pal["lip_trace"], 165), width=max(1, int(lw * 0.65)))

    # Facial-hair jaw drop (soul patch moves downward with open_h) and moustache knockout above lip line
    if facial_hair:
        sp_off = facial_hair.get("soul_patch_y_offset")
        if sp_off is not None:
            sp_rx, sp_ry = facial_hair.get("soul_patch_radius", [lip_hw * 0.22, lip_hw * 0.14])
            sp_y = cy + float(sp_off) * ss + open_h * 0.65
            d.ellipse(
                [cx - sp_rx * ss, sp_y - sp_ry * ss, cx + sp_rx * ss, sp_y + sp_ry * ss],
                fill=(*pal["ink"], 235),
            )
        m_off = facial_hair.get("moustache_y_offset")
        if m_off is not None:
            # Knock out any mouth pixels extending above the moustache bottom line (moustache sits in front)
            arr = np.asarray(hi, dtype=np.uint8).copy()
            cut_y = max(0, int(round(cy + float(m_off) * ss)))
            arr[:cut_y, :, 3] = 0
            hi = Image.fromarray(arr, mode="RGBA")

    lo = hi.resize((rw, rh), resample=Image.Resampling.LANCZOS)
    full = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    full.paste(lo, (rx0, ry0))
    return full


def generate_mouth_set(
    plate_path: str | Path,
    spec: dict[str, Any],
    out_dir: str | Path,
) -> dict[str, Path]:
    """Generate all 10 procedural mouth layers matching plate canvas and registration."""
    plate_im = Image.open(plate_path).convert("RGBA")
    plate_rgba = np.asarray(plate_im, dtype=np.uint8)
    cw, ch = int(spec["canvas"][0]), int(spec["canvas"][1])
    if plate_im.size != (cw, ch):
        raise ValueError(f"plate size {plate_im.size} != spec canvas {(cw, ch)}")

    anchor = (float(spec["mouth_anchor"][0]), float(spec["mouth_anchor"][1]))
    lip_hw = float(spec["lip_half_width"])
    ink_w = float(spec.get("ink_width_px", max(1.8, lip_hw * 0.045)))
    asym = float(spec.get("smile_asymmetry_px", lip_hw * 0.06))
    facial_hair = spec.get("facial_hair")
    pal = sample_palette_from_plate(plate_rgba, anchor, lip_hw)

    out_root = Path(out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    for sh in SHAPES:
        im = _draw_open_shape(sh, (cw, ch), anchor, lip_hw, pal, ink_w, asym, facial_hair=facial_hair)
        p = out_root / f"mouth_{sh}.png"
        im.save(p)
        written[sh] = p
    return written


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--plate", required=True, help="Clean head-plate RGBA PNG")
    ap.add_argument("--spec", required=True, help="mouth-spec/v1 JSON path")
    ap.add_argument("--out", required=True, help="Output folder for mouth_*.png")
    a = ap.parse_args(argv)
    spec = json.loads(Path(a.spec).read_text(encoding="utf-8"))
    written = generate_mouth_set(a.plate, spec, a.out)
    print(json.dumps({k: str(v) for k, v in written.items()}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
