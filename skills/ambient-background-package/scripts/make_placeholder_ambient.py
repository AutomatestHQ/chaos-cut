#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Make a shape-only ambient background package (synthetic test fixture) to smoke-test the flow, the validator, the QA and the renderer.

Usage: make_placeholder_ambient.py OUT_DIR [--width 1080 --height 1920 --loop 8]
Never a deliverable: every record is source "synthetic_test_fixture". Tiny sizes (for example 108x192) keep tests fast.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ambient_motion as am  # noqa: E402


def noise_tex(rng, w, h, scale, lo, hi):
    a = rng.random((max(2, h // scale), max(2, w // scale)))
    im = Image.fromarray((a * 255).astype("uint8")).resize((w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(max(1, scale // 3)))
    v = np.asarray(im, dtype=float) / 255
    return lo + v * (hi - lo)


def sky(rng, w, h):
    y = np.linspace(0, 1, h)[:, None, None]
    top, bot = np.array([18, 24, 52]), np.array([120, 70, 60])
    base = top * (1 - y) + bot * y
    tex = noise_tex(rng, w, h, max(4, w // 8), -13, 13)[:, :, None]
    return Image.fromarray(np.clip(base + tex, 0, 255).astype("uint8")).convert("RGBA")


def skyline(rng, w, h, base_y, color, hmax, step):
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    x = 0
    while x < w:
        bw = int(rng.integers(step, step * 2))
        bh = int(rng.integers(hmax // 3, hmax))
        d.rectangle([x, base_y - bh, x + bw, h], fill=color)
        for wy in range(base_y - bh + 3, base_y - 2, max(4, step // 2)):
            for wx in range(x + 2, x + bw - 2, max(4, step // 2)):
                if rng.random() < 0.3:
                    d.rectangle([wx, wy, wx + 1, wy + 1], fill=(200, 160, 80, 255))
        x += bw + int(rng.integers(0, step // 2 + 1))
    return im


def radial(size, rgb, peak=255, power=2.0):
    yy, xx = np.mgrid[0:size, 0:size]
    r = np.hypot(xx - size / 2 + 0.5, yy - size / 2 + 0.5) / (size / 2)
    a = np.clip(1 - r, 0, 1) ** power
    arr = np.zeros((size, size, 4), dtype="uint8")
    arr[..., 0], arr[..., 1], arr[..., 2] = rgb
    arr[..., 3] = (a * peak).astype("uint8")
    return Image.fromarray(arr, "RGBA")


def sheet(cells):
    w, h = cells[0].size
    im = Image.new("RGBA", (w * len(cells), h), (0, 0, 0, 0))
    for i, c in enumerate(cells):
        im.paste(c, (i * w, 0))
    return im


def bird_cells(s):
    out = []
    for lift in (-0.35, 0.0, 0.35, 0.0):
        im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        c = s // 2
        tip = int(s * 0.38 * lift)
        d.line([(c, c), (int(s * 0.05), c - tip)], fill=(10, 10, 14, 255), width=max(1, s // 8))
        d.line([(c, c), (int(s * 0.95), c - tip)], fill=(10, 10, 14, 255), width=max(1, s // 8))
        out.append(im)
    return out


def water_tile(rng, w, h):
    x = np.arange(w)[None, :] / w * 2 * math.pi
    y = np.arange(h)[:, None] / h
    v = 0.5 + 0.25 * np.sin(x * 3 + y * 6) + 0.15 * np.sin(x * 7 - y * 11 + 1.0)
    arr = np.zeros((h, w, 4), dtype="uint8")
    arr[..., 0], arr[..., 1], arr[..., 2] = 30, 60, 100
    arr[..., 0] += (v * 40).astype("uint8")
    arr[..., 1] += (v * 50).astype("uint8")
    arr[..., 2] += (v * 70).astype("uint8")
    arr[..., 3] = (110 + v * 60).astype("uint8")
    return Image.fromarray(arr, "RGBA")


def build(out: Path, W: int = 1080, H: int = 1920, loop_s: float = 8.0, brand: str = "school") -> Path:
    out = Path(out)
    for d in ("plates", "sprites", "prompts"):
        (out / d).mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(5)
    ws = W / 1080
    amp = [round(10 * ws, 2), round(6 * ws, 2)]
    B = int(math.ceil(max(amp) * 1.0)) + 2  # bleed: the near layer (depth 1.0) moves the most
    pw, ph = W + 2 * B, H + 2 * B
    sky(rng, pw, ph).convert("RGB").save(out / "plates/sky.png")
    far = skyline(rng, pw, ph, int(ph * 0.62), (40, 40, 66, 255), int(ph * 0.12), max(6, int(W * 0.06)))
    far.save(out / "plates/far.png")
    mid = skyline(rng, pw, ph, int(ph * 0.74), (28, 26, 40, 255), int(ph * 0.16), max(8, int(W * 0.09)))
    mid.save(out / "plates/mid.png")
    near = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    ImageDraw.Draw(near).polygon([(0, ph), (0, int(ph * 0.9)), (pw // 2, int(ph * 0.87)), (pw, int(ph * 0.92)), (pw, ph)], fill=(14, 12, 18, 255))
    near.save(out / "plates/near.png")
    bs = max(8, int(W * 0.08))
    sheet(bird_cells(bs)).save(out / "sprites/bird.png")
    radial(max(16, int(W * 0.2)), (255, 140, 40), 255, 1.6).save(out / "sprites/glow.png")
    radial(max(16, int(W * 0.2)), (150, 150, 155), 200, 1.3).save(out / "sprites/puff.png")
    radial(max(16, int(W * 0.4)), (225, 225, 235), 170, 1.0).save(out / "sprites/cloud.png")
    radial(max(4, int(W * 0.02)), (240, 230, 200), 255, 1.0).save(out / "sprites/mote.png")
    tuft = Image.new("RGBA", (max(16, int(W * 0.1)), max(24, int(W * 0.16))), (0, 0, 0, 0))
    td = ImageDraw.Draw(tuft)
    td.polygon([(tuft.width // 2, 0), (tuft.width, tuft.height), (0, tuft.height)], fill=(20, 60, 30, 255))
    tuft.save(out / "sprites/tuft.png")
    tw = max(16, int(W * 0.25))
    water_tile(rng, tw, max(8, int(H * 0.05))).save(out / "sprites/water.png")
    (out / "prompts/README.txt").write_text("Synthetic fixture: no prompts. Real packages keep one prompt file per AI-generated asset group here.\n", encoding="utf-8")
    sc = lambda v: int(round(v * ws))
    rec = lambda i, pat: {"id": i, "source": "synthetic_test_fixture", "applies_to": pat, "licence": "CC0 generated by the test", "approved_by_owner": False}
    m = {
        "_note": "SYNTHETIC TEST FIXTURE. Not a deliverable.",
        "schema_version": "1.1", "id": "placeholder-ambient", "name": "Placeholder ambient background", "status": "draft",
        "scope": {"brand": "school", "projects": ["synthetic fixture"]},
        "canvas": {"delivery_width": W, "delivery_height": H, "fps": 60, "scene": "dusk skyline"},
        "loop": {"length_s": loop_s, "seamless": True},
        "camera": {"amplitude_px": amp, "seed": 3},
        "plates": [
            {"id": "sky", "kind": "sky", "file": "plates/sky.png", "offset": [-B, -B], "full_bleed": True, "provenance": "fx-plates"},
            {"id": "far", "kind": "far", "file": "plates/far.png", "offset": [-B, -B], "full_bleed": False, "provenance": "fx-plates"},
            {"id": "mid", "kind": "mid", "file": "plates/mid.png", "offset": [-B, -B], "full_bleed": False, "provenance": "fx-plates"},
            {"id": "near", "kind": "near", "file": "plates/near.png", "offset": [-B, -B], "full_bleed": False, "provenance": "fx-plates"},
        ],
        "sprites": [
            {"id": "bird", "file": "sprites/bird.png", "cells": 4, "cell_size": [bs, bs], "anchor": [0.5, 0.5], "provenance": "fx-sprites"},
            {"id": "glow", "file": "sprites/glow.png", "cells": 1, "cell_size": [max(16, int(W * 0.2))] * 2, "anchor": [0.5, 0.5], "provenance": "fx-sprites"},
            {"id": "puff", "file": "sprites/puff.png", "cells": 1, "cell_size": [max(16, int(W * 0.2))] * 2, "anchor": [0.5, 0.5], "provenance": "fx-sprites"},
            {"id": "cloud", "file": "sprites/cloud.png", "cells": 1, "cell_size": [max(16, int(W * 0.4))] * 2, "anchor": [0.5, 0.5], "provenance": "fx-sprites"},
            {"id": "mote", "file": "sprites/mote.png", "cells": 1, "cell_size": [max(4, int(W * 0.02))] * 2, "anchor": [0.5, 0.5], "provenance": "fx-sprites"},
            {"id": "tuft", "file": "sprites/tuft.png", "cells": 1, "cell_size": [tuft.width, tuft.height], "anchor": [0.5, 1.0], "provenance": "fx-sprites"},
            {"id": "water", "file": "sprites/water.png", "cells": 1, "cell_size": [tw, max(8, int(H * 0.05))], "anchor": [0.5, 0.5], "provenance": "fx-sprites"},
        ],
        "elements": [
            {"id": "birds1", "kind": "birds", "layer": "far", "sprite": "bird", "seed": 11, "salience": "high", "region": [0, int(H * 0.12), W, int(H * 0.1)],
             "params": {"count": 3, "speed_px_s": [round(150 * ws, 1), round(230 * ws, 1)], "size_px": [round(40 * ws), round(60 * ws)], "wingbeat_hz": [3.0, 4.5], "wobble_px": round(14 * ws, 1), "direction": "ltr", "spread_s": 1.0}},
            {"id": "fire1", "kind": "flicker", "layer": "mid", "sprite": "glow", "seed": 21, "salience": "high", "region": [int(W * 0.03), int(H * 0.5), int(W * 0.14), int(W * 0.14)],
             "params": {"base_opacity": 0.55, "depth": 0.25, "components": 4, "band_hz": [1.5, 9.0], "jitter_px": round(2 * ws, 2)}},
            {"id": "smoke1", "kind": "smoke", "layer": "mid", "sprite": "puff", "seed": 31, "salience": "low", "region": [int(W * 0.06), int(H * 0.38), int(W * 0.08), int(H * 0.1)],
             "params": {"count": 6, "rise_px_s": [round(30 * ws, 1), round(60 * ws, 1)], "wind_px_s": [round(4 * ws, 1), round(16 * ws, 1)], "life_s": [3.0, 8.0], "size_px": [round(40 * ws), round(80 * ws)], "grow": [1.6, 2.6], "peak_opacity": 0.4, "turbulence_px": round(12 * ws, 1)}},
            {"id": "clouds1", "kind": "clouds", "layer": "sky", "sprite": "cloud", "seed": 41, "salience": "low", "region": [0, int(H * 0.08), W, int(H * 0.2)],
             "params": {"count": 3, "wind_px_s": [round(6 * ws, 1), round(14 * ws, 1)], "life_s": [loop_s, loop_s], "size_px": [round(300 * ws), round(480 * ws)], "grow": [1.0, 1.1], "peak_opacity": 0.45, "turbulence_px": 0}},
            {"id": "dust1", "kind": "dust", "layer": "fx", "sprite": "mote", "seed": 51, "salience": "low", "region": [0, int(H * 0.3), W, int(H * 0.4)],
             "params": {"count": 10, "rise_px_s": [round(2 * ws, 1), round(8 * ws, 1)], "wind_px_s": [round(-6 * ws, 1), round(6 * ws, 1)], "life_s": [4.0, 8.0], "size_px": [round(4 * ws) + 2, round(9 * ws) + 3], "grow": [1.0, 1.0], "peak_opacity": 0.5, "turbulence_px": round(10 * ws, 1)}},
            {"id": "tuft1", "kind": "sway", "layer": "near", "sprite": "tuft", "seed": 61, "salience": "low", "region": [int(W * 0.04), int(H * 0.82), int(W * 0.1), int(W * 0.16)],
             "params": {"angle_deg_max": 3.0, "band_hz": [0.25, 1.5]}},
            {"id": "water1", "kind": "water", "layer": "near", "sprite": "water", "seed": 71, "salience": "low", "region": [0, int(H * 0.8), W, max(8, int(H * 0.05))],
             "params": {"speed_px_s": [round(20 * ws, 1), round(40 * ws, 1)], "opacity": 0.5, "shimmer": 0.1, "bob_px": round(2 * ws, 1), "direction": "rtl"}},
        ],
        "reserved_zones": [
            {"name": "character", "rect": [int(W * 0.2), int(H * 0.25), int(W * 0.6), int(H * 0.5)], "max_energy_ratio": 1.2},
            {"name": "captions", "rect": [0, int(H * 0.78), W, int(H * 0.22)], "max_energy_ratio": 1.2},
        ],
        "provenance": {"records": [rec("fx-plates", ["sky", "far", "mid", "near"]), rec("fx-sprites", ["bird", "glow", "puff", "cloud", "mote", "tuft", "water"])]},
    }
    m["scope"]["brand"] = brand
    for e in m["elements"]:
        e["motion"] = {"source": "procedural", "generator": e["kind"]}
    for p_ in m["plates"]:
        p_["motion"] = "translate"
    (out / "ambient.json").write_text(json.dumps(m, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out")
    ap.add_argument("--width", type=int, default=1080)
    ap.add_argument("--height", type=int, default=1920)
    ap.add_argument("--loop", type=float, default=8.0)
    ap.add_argument("--brand", default="school", choices=["retro", "automatest", "school"])
    a = ap.parse_args(argv)
    build(Path(a.out), a.width, a.height, a.loop, a.brand)
    print(f"placeholder ambient package written to {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
