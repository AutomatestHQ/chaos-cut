#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Load a package manifest and prepare its layers for rendering.

prepare_layer() box-filters a canvas-size layer down to delivery size in PREMULTIPLIED alpha (no dark or light fringes), keeping the
layer offset aligned to the supersample grid. The renderer (fframes) therefore never downsamples art itself.
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image


def load_manifest(package: Path) -> dict:
    return json.loads((Path(package) / "character.json").read_text(encoding="utf-8"))


def prepare_layer(img: Image.Image, offset, ss: int) -> tuple[Image.Image, tuple[int, int]]:
    """Return (image at delivery scale, (x, y) offset at delivery scale)."""
    if ss == 1:
        return img.convert("RGBA"), (int(offset[0]), int(offset[1]))
    ox, oy = int(offset[0]), int(offset[1])
    x0, y0 = (ox // ss) * ss, (oy // ss) * ss
    w = -(-(ox - x0 + img.width) // ss) * ss
    h = -(-(oy - y0 + img.height) // ss) * ss
    pad = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    pad.paste(img.convert("RGBA"), (ox - x0, oy - y0))
    small = pad.convert("RGBa").reduce(ss).convert("RGBA")
    return small, (x0 // ss, y0 // ss)


def write_media(package: Path, manifest: dict, layer_ids, out_dir: Path) -> dict:
    """Write prepared PNGs named <id with dots as underscores>.png into out_dir. Returns id -> {file, x, y, w, h} (delivery px)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    ss = manifest["canvas"]["supersample"]
    by_id = {l["id"]: l for l in manifest["layers"]}
    info = {}
    for lid in layer_ids:
        l = by_id[lid]
        im = Image.open(Path(package) / l["file"])
        small, (x, y) = prepare_layer(im, l["offset"], ss)
        name = lid.replace(".", "_") + ".png"
        small.save(out_dir / name)
        info[lid] = {"file": name, "x": x, "y": y, "w": small.width, "h": small.height}
    return info


def draw_order(manifest: dict) -> dict:
    """Back-to-front plan: {'back': [...], 'body': [...], 'front': [...]}; items are ('layer', id) or ('slot', name).
    back = head-transformed layers behind the body (hair.back, plane:back pieces); body = body-transformed (body.base, arms slot);
    front = head-transformed (head, blush, eyes, brows, mouth slots, front hair, pieces, extras). Layer 'z' sorts inside a stage."""
    L = manifest["layers"]
    ids = {l["id"]: l for l in L}
    z = lambda lid: ids[lid].get("z", 0)  # noqa: E731
    back = ["hair.back"] + sorted([i for i in ids if i.startswith("hair.piece_") and ids[i].get("plane") == "back"], key=z)
    body = ["body.base"]
    front_pre = ["head.base"] + (["head.blush"] if "head.blush" in ids else [])
    pieces = sorted([i for i in ids if i.startswith("hair.piece_") and ids[i].get("plane") != "back"], key=z)
    extras = sorted([i for i, l in ids.items() if l["group"] == "extras"], key=z)
    return {"back": [("layer", i) for i in back],
            "body": [("layer", i) for i in body] + [("slot", "arm")],
            "front": [("layer", i) for i in front_pre] + [("slot", "eye"), ("slot", "brow"), ("slot", "mouth"), ("layer", "hair.front")]
                     + [("layer", i) for i in pieces] + [("layer", i) for i in extras]}
