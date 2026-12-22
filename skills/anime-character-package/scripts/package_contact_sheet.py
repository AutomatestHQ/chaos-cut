#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Contact sheet of every layer in a package (for the owner's approval of the art sheet).

Usage: package_contact_sheet.py PACKAGE_DIR OUT.png [--cell 300]
Each layer is drawn on a checkerboard at its registered canvas position (cropped to the face box for swap groups), labelled with id,
size and offset. Groups are sorted: body, head, hair, eyes, brows, mouths, arms, extras.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from package_media import load_manifest  # noqa: E402

ORDER = ["body", "head", "hair", "eyes", "brows", "mouth", "arms", "extras"]


def checker(size, sq=12):
    im = Image.new("RGB", size, (200, 200, 205))
    d = ImageDraw.Draw(im)
    for y in range(0, size[1], sq):
        for x in range(0, size[0], sq):
            if (x // sq + y // sq) % 2:
                d.rectangle([x, y, x + sq - 1, y + sq - 1], fill=(160, 160, 168))
    return im


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("package")
    ap.add_argument("out")
    ap.add_argument("--cell", type=int, default=300)
    a = ap.parse_args(argv)
    pkg = Path(a.package)
    m = load_manifest(pkg)
    c = m["canvas"]
    swap_box = {"eyes": "eyes_center", "brows": "brows_center", "mouth": "mouth_center"}
    layers = sorted(m["layers"], key=lambda l: (ORDER.index(l["group"]), l["id"]))
    cols = 6
    cell = a.cell
    rows = -(-len(layers) // cols)
    sheet = Image.new("RGB", (cols * cell, rows * (cell + 34)), (24, 24, 30))
    dr = ImageDraw.Draw(sheet)
    for k, l in enumerate(layers):
        im = Image.open(pkg / l["file"]).convert("RGBA")
        full = Image.new("RGBA", (c["width"], c["height"]), (0, 0, 0, 0))
        full.paste(im, tuple(l["offset"]))
        g = l["group"]
        if g in swap_box:  # crop around the face anchor so small drawings are visible
            ax, ay = m["anchors"][swap_box[g]]
            half = int(c["width"] * (0.2 if g == "mouth" else 0.3))
            box = (int(ax - half), int(ay - half), int(ax + half), int(ay + half))
        else:
            box = (0, 0, c["width"], c["height"])
        crop = full.crop(box)
        crop.thumbnail((cell, cell), Image.LANCZOS)
        bg = checker(crop.size)
        bg.paste(crop, (0, 0), crop)
        x, y = (k % cols) * cell, (k // cols) * (cell + 34)
        sheet.paste(bg, (x + (cell - bg.width) // 2, y + 34))
        dr.text((x + 4, y + 3), l["id"], fill=(240, 240, 240))
        dr.text((x + 4, y + 17), f"{im.width}x{im.height} @ {l['offset'][0]},{l['offset'][1]}", fill=(170, 170, 180))
    sheet.save(a.out)
    print(f"{len(layers)} layers -> {a.out} ({sheet.width}x{sheet.height})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
