#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""PREVIEW compositor (Pillow): draws chosen timeline frames with the same transforms as the fframes codegen.

Usage: preview_anime_frames.py --package PKG --timeline timeline.json --frames 0,60,120 --out DIR [--sheet SHEET.png]
Not the production renderer (that is fframes, see references/FFRAMES-BUILD.md). Use it for QA stills, the mouth/blink strip and
CI-friendly pixel proof. It never warps a drawing: layers are swapped and moved as rigid sprites.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import anime_acting as aa  # noqa: E402
from package_media import draw_order, load_manifest, prepare_layer  # noqa: E402


def _mat_mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _translate(x, y):
    return [[1, 0, x], [0, 1, y], [0, 0, 1]]


def _rotate(deg, cx, cy):
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    return _mat_mul(_translate(cx, cy), _mat_mul([[c, -s, 0], [s, c, 0], [0, 0, 1]], _translate(-cx, -cy)))


def _scale(sx, sy, cx, cy):
    return _mat_mul(_translate(cx, cy), _mat_mul([[sx, 0, 0], [0, sy, 0], [0, 0, 1]], _translate(-cx, -cy)))


def _inv(m):
    (a, b, c), (d, e, f), _ = m
    det = a * e - b * d
    return [[e / det, -b / det, (b * f - c * e) / det], [-d / det, a / det, (c * d - a * f) / det], [0, 0, 1]]


def draw_layer(canvas: Image.Image, sprite: Image.Image, pos, matrix, opacity=1.0):
    full = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    full.paste(sprite, pos)
    inv = _inv(matrix)
    moved = full.transform(canvas.size, Image.AFFINE, (*inv[0], *inv[1]), resample=Image.BICUBIC)
    if opacity < 1.0:
        moved.putalpha(moved.getchannel("A").point(lambda v: int(v * opacity)))
    canvas.alpha_composite(moved)


class Preview:
    def __init__(self, package: Path, manifest: dict, tl: dict, bg=(16, 16, 24)):
        self.m, self.tl, self.bg = manifest, tl, bg
        ss = manifest["canvas"]["supersample"]
        self.cache: dict[str, tuple[Image.Image, tuple[int, int]]] = {}
        self.pkg, self.ss = Path(package), ss
        self.size = (manifest["canvas"]["delivery_width"], manifest["canvas"]["delivery_height"])
        self.by_id = {l["id"]: l for l in manifest["layers"]}
        self.order = draw_order(manifest)

    def sprite(self, lid):
        if lid not in self.cache:
            l = self.by_id[lid]
            self.cache[lid] = prepare_layer(Image.open(self.pkg / l["file"]), l["offset"], self.ss)
        return self.cache[lid]

    def frame(self, i: int) -> Image.Image:
        p = aa.transform_params(self.tl, self.m, i)
        cv = Image.new("RGBA", self.size, (*self.bg, 255))
        h, b = p["head"], p["body"]
        head_m = _mat_mul(_translate(h["dx"], h["dy"]), _rotate(h["tilt"], *h["pivot"]))
        body_m = _scale(b["sx"], b["sy"], *b["pivot"])
        ident = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
        for stage, mat in (("back", head_m), ("body", body_m), ("front", head_m)):
            for kind, ident_ in self.order[stage]:
                lid = ident_
                if kind == "slot":
                    lid = self.tl[ident_][i]
                if not lid or lid not in self.by_id:
                    continue
                spr, pos = self.sprite(lid)
                m, op = mat, 1.0
                if lid in p["pieces"]:
                    rot, pv = p["pieces"][lid]
                    m = _mat_mul(mat, _rotate(rot, *pv))
                if lid == "head.blush":
                    op = p["blush"]
                draw_layer(cv, spr, pos, m, op)
        return cv.convert("RGB")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--package", required=True)
    ap.add_argument("--timeline", required=True)
    ap.add_argument("--frames", required=True, help="comma list of frame numbers")
    ap.add_argument("--out", required=True)
    ap.add_argument("--sheet")
    a = ap.parse_args(argv)
    m = load_manifest(Path(a.package))
    tl = json.loads(Path(a.timeline).read_text(encoding="utf-8"))
    pv = Preview(Path(a.package), m, tl)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    frames = [min(int(x), tl["n"] - 1) for x in a.frames.split(",")]
    imgs = []
    for f in frames:
        im = pv.frame(f)
        im.save(out / f"frame_{f:05d}.png")
        imgs.append((f, im))
    if a.sheet:
        w, h = imgs[0][1].size
        tw = 270
        th = int(h * tw / w)
        cols = min(len(imgs), 6)
        rows = -(-len(imgs) // cols)
        sheet = Image.new("RGB", (cols * tw, rows * (th + 18)), (30, 30, 36))
        dr = ImageDraw.Draw(sheet)
        for k, (f, im) in enumerate(imgs):
            x, y = (k % cols) * tw, (k // cols) * (th + 18)
            sheet.paste(im.resize((tw, th), Image.LANCZOS), (x, y + 18))
            dr.text((x + 4, y + 3), f"f{f} {f / tl['fps']:.2f}s {tl['mouth_state'][f]} {tl['eye'][f].split('.')[-1]}", fill=(230, 230, 230))
        sheet.save(a.sheet)
    print(f"wrote {len(imgs)} frames to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
