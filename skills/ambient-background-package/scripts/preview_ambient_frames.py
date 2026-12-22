#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Pillow preview of an ambient background timeline: the SAME per-frame transforms the fframes codegen bakes in (slot parallax offset, sprite
translate, rotate, scale, opacity, cell). Used for QA stills, the motion/flash/seam checks in tests and a CPU-only look at a package
before the Rust build. Not the renderer: delivery renders go through fframes (never text).

Usage: preview_ambient_frames.py PACKAGE TIMELINE.json OUT.png [--frames 0,60,120] [--sheet]
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ambient_motion as am  # noqa: E402


def inv_coeffs(M: np.ndarray, ox: float, oy: float):
    """PIL AFFINE coefficients that map an OUTPUT pixel (relative to a crop at ox, oy) back to input pixels, for forward matrix M (3x3)."""
    Mi = np.linalg.inv(M)
    T = np.array([[1, 0, ox], [0, 1, oy], [0, 0, 1.0]])
    A = Mi @ T
    return (A[0, 0], A[0, 1], A[0, 2], A[1, 0], A[1, 1], A[1, 2])


class Preview:
    def __init__(self, pkg: Path, manifest: dict, tl: dict):
        self.m, self.tl, self.pkg = manifest, tl, Path(pkg)
        self.W, self.H = manifest["canvas"]["delivery_width"], manifest["canvas"]["delivery_height"]
        self.plates = [(p, Image.open(self.pkg / p["file"]).convert("RGBA")) for p in manifest["plates"]]
        self.cells: dict[str, list[Image.Image]] = {}
        for s in manifest["sprites"]:
            sh = Image.open(self.pkg / s["file"]).convert("RGBA")
            cw, ch = s["cell_size"]
            self.cells[s["id"]] = [sh.crop((k * cw, 0, (k + 1) * cw, ch)) for k in range(int(s.get("cells", 1)))]
        self.sprite_meta = {s["id"]: s for s in manifest["sprites"]}
        self.pixel = am.style_of(manifest) == "retro-pixel"
        self.by_slot: dict[str, list[dict]] = {k: [] for k in am.SLOTS}
        for sp in tl["sprites"]:
            self.by_slot[sp["slot"]].append(sp)

    def frame(self, i: int) -> Image.Image:
        i = i % self.tl["n"]
        canvas = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 255))
        for slot in am.SLOTS:
            dx, dy = self.tl["slot_offset"][slot][i]
            for p, img in self.plates:
                if p["kind"] != slot:
                    continue
                ox, oy = p["offset"]
                if self.pixel:  # whole-pixel translation, no resampling
                    layer = Image.new("RGBA", (self.W, self.H), (0, 0, 0, 0))
                    layer.paste(img, (int(round(ox + dx)), int(round(oy + dy))))
                else:
                    layer = img.convert("RGBa").transform((self.W, self.H), Image.AFFINE, (1, 0, -(ox + dx), 0, 1, -(oy + dy)), Image.BILINEAR).convert("RGBA")
                canvas = Image.alpha_composite(canvas, layer)
            for sp in self.by_slot[slot]:
                op = sp["op"][i]
                if op < 0.004:
                    continue
                meta = self.sprite_meta[sp["sprite"]]
                cw, ch = meta["cell_size"]
                ax, ay = meta.get("anchor", [0.5, 0.5])
                th = math.radians(sp["rot"][i])
                c, s = math.cos(th), math.sin(th)
                M = np.array([[1, 0, sp["x"][i] + dx], [0, 1, sp["y"][i] + dy], [0, 0, 1.0]]) @ np.array([[c, -s, 0], [s, c, 0], [0, 0, 1.0]]) \
                    @ np.diag([sp["sx"][i], sp["sy"][i], 1.0]) @ np.array([[1, 0, -ax * cw], [0, 1, -ay * ch], [0, 0, 1.0]])
                corners = np.array([[0, 0, 1], [cw, 0, 1], [0, ch, 1], [cw, ch, 1]]).T
                pts = (M @ corners)[:2]
                x0, y0 = max(0, int(math.floor(pts[0].min()))), max(0, int(math.floor(pts[1].min())))
                x1, y1 = min(self.W, int(math.ceil(pts[0].max()))), min(self.H, int(math.ceil(pts[1].max())))
                if x1 <= x0 or y1 <= y0:
                    continue
                cell = self.cells[sp["sprite"]][sp["cell"][i] % len(self.cells[sp["sprite"]])]
                if self.pixel:
                    sx, sy = sp["sx"][i], sp["sy"][i]
                    cw2, ch2 = max(1, int(round(cw * abs(sx)))), max(1, int(round(ch * abs(sy))))
                    c2 = cell.resize((cw2, ch2), Image.NEAREST)
                    if sx < 0:
                        c2 = c2.transpose(Image.FLIP_LEFT_RIGHT)
                    layer = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
                    layer.paste(c2, (int(round(sp["x"][i] + dx - ax * cw2)) - x0, int(round(sp["y"][i] + dy - ay * ch2)) - y0))
                else:
                    layer = cell.convert("RGBa").transform((x1 - x0, y1 - y0), Image.AFFINE, inv_coeffs(M, x0, y0), Image.BILINEAR).convert("RGBA")
                if op < 0.999:
                    a = layer.getchannel("A").point(lambda v, o=op: int(v * o + 0.5))
                    layer.putalpha(a)
                region = canvas.crop((x0, y0, x1, y1))
                canvas.paste(Image.alpha_composite(region, layer), (x0, y0))
        out = canvas.convert("RGB")
        r = float(self.tl.get("blur", [0] * self.tl["n"])[i])
        if r > 0.01:  # declared depth-of-field blur of the background layers only (the foreground is composited later)
            out = out.filter(ImageFilter.GaussianBlur(r))
        return out


def frames_array(pv: Preview, n: int, grid: tuple[int, int] | None = None) -> np.ndarray:
    """n consecutive frames (the timeline loops) as uint8 (n, h, w, 3), optionally resized to the energy grid (w, h)."""
    out = []
    for i in range(n):
        im = pv.frame(i)
        if grid and im.size != tuple(grid):
            im = im.resize(tuple(grid), Image.BOX)
        out.append(np.asarray(im))
    return np.stack(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("package")
    ap.add_argument("timeline")
    ap.add_argument("out")
    ap.add_argument("--frames", default="0,120,240,360")
    ap.add_argument("--sheet", action="store_true", help="one contact sheet of the chosen frames")
    a = ap.parse_args(argv)
    m = am.load_manifest(a.package)
    tl = json.loads(Path(a.timeline).read_text(encoding="utf-8"))
    pv = Preview(Path(a.package), m, tl)
    idx = [int(x) for x in a.frames.split(",")]
    ims = [pv.frame(i) for i in idx]
    if a.sheet or len(ims) > 1:
        w, h = ims[0].size
        sheet = Image.new("RGB", (w * len(ims), h))
        for k, im in enumerate(ims):
            sheet.paste(im, (k * w, 0))
        sheet.save(a.out)
    else:
        ims[0].save(a.out)
    print(f"wrote {a.out} frames {idx}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
