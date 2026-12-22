#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate a valid PLACEHOLDER anime character package from simple shapes (no external art, no AI).

Usage: make_placeholder_package.py OUT_DIR [--delivery 1080x1920] [--supersample 1]

Purpose: smoke-test the whole flow (validate -> timeline -> render -> QA) before real art exists, and give tests a tiny
fixture (e.g. --delivery 108x192). It is NOT a deliverable character: provenance source is synthetic_test_fixture.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from PIL import Image, ImageCms, ImageDraw

SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()

PALETTE = {"ink": "#140b12", "skin": "#f6d7c3", "skin_shadow": "#dba48e", "hair": "#1d2140", "accent": "#e0101f",
           "mouth_in": "#4a0d1c", "teeth": "#fbf7f2", "tongue": "#d9576b", "iris": "#3d6fc4", "white": "#ffffff"}
CORE = ("rest", "m", "i", "e", "a", "o", "u", "fv")


def build(out: Path, dw: int = 1080, dh: int = 1920, ss: int = 1) -> Path:
    W, H = dw * ss, dh * ss
    ink = max(2, round(W * 0.006))
    out = Path(out)
    (out / "layers").mkdir(parents=True, exist_ok=True)
    cx = W // 2
    head_c = (cx, int(H * 0.42))
    hr = int(W * 0.26)
    eyes_c = (cx, int(H * 0.41))
    mouth_c = (cx, int(H * 0.485))
    brows_c = (cx, int(H * 0.37))
    layers: list[dict] = []

    def save(lid, group, box, draw_fn, pivot=None, plane=None, sway=None):
        x0, y0, x1, y1 = [int(v) for v in box]
        im = Image.new("RGBA", (x1 - x0, y1 - y0), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        draw_fn(d, lambda x, y: (x - x0, y - y0))
        fn = f"layers/{lid.replace('.', '_')}.png"
        im.save(out / fn, icc_profile=SRGB)
        e = {"id": lid, "group": group, "file": fn, "offset": [x0, y0], "provenance": "fixture"}
        if pivot:
            e["pivot"] = list(pivot)
        if plane:
            e["plane"] = plane
        if sway:
            e["sway"] = sway
        layers.append(e)

    P = PALETTE
    # body
    save("body.base", "body", (int(W * 0.1), int(H * 0.56), int(W * 0.9), H),
         lambda d, t: d.polygon([t(W * 0.15, H), t(W * 0.2, H * 0.68), t(W * 0.35, H * 0.58), t(W * 0.65, H * 0.58), t(W * 0.8, H * 0.68), t(W * 0.85, H)], fill="#3a3548", outline=P["ink"], width=ink))
    # head and hair
    hb = (head_c[0] - hr, head_c[1] - int(hr * 1.1), head_c[0] + hr, head_c[1] + int(hr * 1.2))
    save("head.base", "head", hb, lambda d, t: d.ellipse([*t(hb[0], hb[1]), *t(hb[2], hb[3])], fill=P["skin"], outline=P["ink"], width=ink), pivot=(cx, int(H * 0.56)))
    hbk = (hb[0] - int(W * 0.03), hb[1] - int(H * 0.02), hb[2] + int(W * 0.03), hb[3] + int(H * 0.04))
    save("hair.back", "hair", hbk, lambda d, t: d.ellipse([*t(hbk[0], hbk[1]), *t(hbk[2], hbk[3])], fill=P["hair"], outline=P["ink"], width=ink), plane="back")
    hf = (hb[0], hb[1] - int(H * 0.01), hb[2], head_c[1] - int(hr * 0.35))
    save("hair.front", "hair", hf, lambda d, t: d.pieslice([*t(hf[0], hf[1]), *t(hf[2], hf[1] + (hf[3] - hf[1]) * 2)], 180, 360, fill=P["hair"], outline=P["ink"], width=ink))
    for name, sx in (("piece_l", -1), ("piece_r", 1)):
        px = cx + sx * int(hr * 0.95)
        box = (px - int(W * (0.04 if sx < 0 else 0.03)), head_c[1] - int(hr * 0.2), px + int(W * 0.04), head_c[1] + int(hr * 0.8))
        save(f"hair.{name}", "hair", box, lambda d, t, b=box: d.rounded_rectangle([*t(b[0], b[1]), *t(b[2], b[3])], radius=ink * 2, fill=P["hair"], outline=P["ink"], width=ink),
             pivot=(px, head_c[1] - int(hr * 0.2)), sway={"gain": 0.5 * sx, "w": 9.0, "z": 0.35})
    # brows
    bw, bh = int(hr * 1.5), int(H * 0.02)
    bbox = (brows_c[0] - bw // 2, brows_c[1] - bh * 2, brows_c[0] + bw // 2, brows_c[1] + bh * 2)
    for name, dy, tilt in (("neutral", 0, 0), ("raised", -bh, 0), ("furrowed", bh // 2, 1)):
        def draw(d, t, dy=dy, tilt=tilt):
            for sx in (-1, 1):
                a = t(brows_c[0] + sx * bw * 0.08, brows_c[1] + dy + tilt * bh * 0.4)
                b = t(brows_c[0] + sx * bw * 0.45, brows_c[1] + dy - tilt * bh * 0.4)
                d.line([a, b], fill=P["hair"], width=ink * 2)
        save(f"brows.{name}", "brows", bbox, draw)
    # eyes (pair in one drawing)
    ew, eh = int(hr * 1.7), int(H * 0.05)
    ebox = (eyes_c[0] - ew // 2, eyes_c[1] - eh, eyes_c[0] + ew // 2, eyes_c[1] + eh)

    def eyes(state, look=0):
        def draw(d, t):
            for sx in (-1, 1):
                c = (eyes_c[0] + sx * ew * 0.25, eyes_c[1])
                r = ew * 0.14
                if state == "open":
                    d.ellipse([*t(c[0] - r, c[1] - r), *t(c[0] + r, c[1] + r)], fill=P["white"], outline=P["ink"], width=ink)
                    ir = r * 0.55
                    ix = c[0] + look * r * 0.4
                    d.ellipse([*t(ix - ir, c[1] - ir), *t(ix + ir, c[1] + ir)], fill=P["iris"])
                elif state == "half":
                    d.pieslice([*t(c[0] - r, c[1] - r), *t(c[0] + r, c[1] + r)], 0, 180, fill=P["white"], outline=P["ink"], width=ink)
                elif state == "closed":
                    d.line([t(c[0] - r, c[1]), t(c[0] + r, c[1])], fill=P["ink"], width=ink)
                elif state == "arc":
                    d.arc([*t(c[0] - r, c[1] - r * 0.6), *t(c[0] + r, c[1] + r * 1.4)], 200, 340, fill=P["ink"], width=ink)
        return draw
    for lid, st, look in (("eyes.neutral.open", "open", 0), ("eyes.neutral.half", "half", 0), ("eyes.neutral.closed", "closed", 0),
                          ("eyes.neutral.look_left", "open", -1), ("eyes.neutral.look_right", "open", 1),
                          ("eyes.smile.arc", "arc", 0), ("eyes.shout.open", "open", 0.5)):
        save(lid, "eyes", ebox, eyes(st, look))
    # mouths: 3 sets x 8 core drawings
    mw, mh = int(hr * 0.9), int(H * 0.06)
    mbox = (mouth_c[0] - mw // 2, mouth_c[1] - mh // 2, mouth_c[0] + mw // 2, mouth_c[1] + mh)
    shape = {"rest": (0.5, 0.0), "m": (0.4, 0.0), "i": (0.55, 0.25), "e": (0.5, 0.45), "a": (0.45, 0.9), "o": (0.25, 0.7), "u": (0.15, 0.4), "fv": (0.45, 0.2)}
    for mset, scale in (("neutral", 1.0), ("smile", 1.15), ("shout", 1.3)):
        for st in CORE:
            wf, hf_ = shape[st]

            def draw(d, t, wf=wf, hf_=hf_, st=st, scale=scale):
                w2, h2 = mw * wf * scale / 2, mh * hf_ * scale
                if h2 < 2:
                    d.line([t(mouth_c[0] - w2, mouth_c[1]), t(mouth_c[0] + w2, mouth_c[1])], fill=P["ink"], width=ink)
                else:
                    d.ellipse([*t(mouth_c[0] - w2, mouth_c[1]), *t(mouth_c[0] + w2, mouth_c[1] + h2)], fill=P["mouth_in"], outline=P["ink"], width=ink)
                    if st == "fv":
                        d.rectangle([*t(mouth_c[0] - w2 * 0.6, mouth_c[1] + ink), *t(mouth_c[0] + w2 * 0.6, mouth_c[1] + max(h2 * 0.4, ink + 1))], fill=P["teeth"])
            save(f"mouth.{mset}.{st}", "mouth", mbox, draw)
    manifest = {
        "schema_version": "1.0", "status": "draft",
        "character": {"id": "placeholder", "name": "Placeholder", "role": "other", "description": "Synthetic shapes for pipeline smoke tests; not a real character.",
                      "style_refs": [{"label": "none", "note": "geometric placeholder"}], "likeness": {"real_person": False}},
        "voice": {"language": "en"},
        "canvas": {"width": W, "height": H, "delivery_width": dw, "delivery_height": dh, "supersample": ss},
        "palette": {k: v for k, v in PALETTE.items()},
        "line_art": {"ink_width_px": ink},
        "anchors": {"head_pivot": [cx, int(H * 0.56)], "body_pivot": [cx, H], "mouth_center": list(mouth_c), "eyes_center": list(eyes_c), "brows_center": list(brows_c)},
        "animation": {"mouth_method": "drawn_viseme_swap", "fps": 60, "renderer": "fframes"},
        "viseme_map": {"X": "rest", "A": "m", "B": "i", "C": "e", "D": "a", "E": "o", "F": "u", "G": "fv", "H": "e"},
        "emotions": {"neutral": {"mouths": "neutral", "eyes": "neutral", "brows": "neutral"},
                     "smile": {"mouths": "smile", "eyes": "smile", "brows": "raised"},
                     "shout": {"mouths": "shout", "eyes": "shout", "brows": "furrowed"}},
        "layers": layers,
        "provenance": {"records": [{"id": "fixture", "source": "synthetic_test_fixture", "applies_to": ["*"], "licence": "CC0-1.0", "approved_by_owner": False}]},
        "owner_decisions": {"live2d_crilipsync_allowed": "pending"},
    }
    (out / "character.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("out")
    ap.add_argument("--delivery", default="1080x1920")
    ap.add_argument("--supersample", type=int, default=1)
    a = ap.parse_args(argv)
    dw, dh = (int(x) for x in a.delivery.lower().split("x"))
    p = build(Path(a.out), dw, dh, a.supersample)
    print(f"placeholder package written to {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
