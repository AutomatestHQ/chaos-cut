#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Generate the fframes crate for one line: character package + acting timeline -> crate directory.

Usage: codegen_fframes_package.py --package PKG --timeline timeline.json --crate CRATE_DIR [--bg plate.png | --bg-color "#rrggbb"]

CRATE_DIR gets Cargo.toml, build.rs, src/main.rs (copied from fframes-template/, never edited), src/lib.rs (GENERATED: per-frame
arrays baked in, so every new line is a codegen plus a cargo release build) and media/ (layers box-filtered to delivery size).
Render with render_fframes_package.sh. fframes draws the character only: the generated markup contains NO text elements
(house key anime.renderer.text_rule); captions are composited on top afterwards by Remotion or cairo.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import anime_acting as aa  # noqa: E402
from package_media import draw_order, load_manifest, write_media  # noqa: E402

TEMPLATE = HERE.parent / "fframes-template"
FORBIDDEN_MARKUP = re.compile(r"<\s*(text|tspan|textPath|foreignObject)\b", re.I)


def field(lid: str) -> str:
    return lid.replace(".", "_") + "_png"


def rust_strs(name: str, vals: list[str]) -> str:
    return f"static {name}: [&str; {len(vals)}] = [" + ",".join(json.dumps(v) for v in vals) + "];\n"


def build_lib(manifest: dict, tl: dict, info: dict, bg: str | None, bg_color: str) -> str:
    c = manifest["canvas"]
    W, H, n = c["delivery_width"], c["delivery_height"], tl["n"]
    order = draw_order(manifest)
    used = {s: sorted({x for x in tl[s] if x}) for s in ("mouth", "eye", "brow", "arm")}
    idx = {s: {lid: k for k, lid in enumerate(ids)} for s, ids in used.items()}
    P = [aa.transform_params(tl, manifest, i) for i in range(n)]
    arrays = ""
    body = [f"translate({p['body']['pivot'][0]:.2f} {p['body']['pivot'][1]:.2f}) scale({p['body']['sx']:.5f} {p['body']['sy']:.5f}) translate({-p['body']['pivot'][0]:.2f} {-p['body']['pivot'][1]:.2f})" for p in P]
    head = [f"translate({p['head']['dx']:.2f} {p['head']['dy']:.2f}) rotate({p['head']['tilt']:.3f} {p['head']['pivot'][0]:.2f} {p['head']['pivot'][1]:.2f})" for p in P]
    arrays += rust_strs("BODY", body) + rust_strs("HEAD", head) + rust_strs("BLUSH", [f"{p['blush']:.3f}" for p in P])
    pieces = sorted(tl["pieces"])
    for k, lid in enumerate(pieces):
        arrays += rust_strs(f"PIECE{k}", [f"rotate({p['pieces'][lid][0]:.3f} {p['pieces'][lid][1][0]:.2f} {p['pieces'][lid][1][1]:.2f})" for p in P])
    for s in ("mouth", "eye", "brow", "arm"):
        if used[s]:
            arrays += f"static {s.upper()}: [u8; {n}] = [" + ",".join(str(idx[s][x]) if x else "0" for x in tl[s]) + "];\n"

    def img(lid: str, href: str | None = None) -> str:
        i = info[lid]
        return f'<image href={{{href or "self.media." + field(lid) + ".href()"}}} x="{i["x"]}" y="{i["y"]}" width="{i["w"]}" height="{i["h"]}"/>'

    selects = ""
    for s in ("mouth", "eye", "brow", "arm"):
        if used[s]:
            arms = "".join(f"{k} => self.media.{field(lid)}.href(), " for k, lid in enumerate(used[s][:-1]))
            arms += f"_ => self.media.{field(used[s][-1])}.href()"
            selects += f"        let h_{s} = match {s.upper()}[i] {{ {arms} }};\n"

    def stage(items, wrap_pieces=True):
        out = []
        for kind, ident in items:
            if kind == "slot":
                if used[ident]:
                    out.append(f'<image href={{h_{ident}}} x="{min(info[l]["x"] for l in used[ident])}" y="{min(info[l]["y"] for l in used[ident])}" width="{info[used[ident][0]]["w"]}" height="{info[used[ident][0]]["h"]}"/>')
                continue
            if ident not in info:
                continue
            if ident in pieces:
                out.append(f"<g transform={{PIECE{pieces.index(ident)}[i]}}>{img(ident)}</g>")
            elif ident == "head.blush":
                out.append(f"<g opacity={{BLUSH[i]}}>{img(ident)}</g>")
            else:
                out.append(img(ident))
        return "\n".join(out)

    # swap slots: each candidate keeps its own x/y/w/h, so emit one image per frame with the chosen drawing's own box
    def slot_box_arrays():
        extra = ""
        for s in ("mouth", "eye", "brow", "arm"):
            if used[s]:
                extra += f"static {s.upper()}_BOX: [[u16; 4]; {len(used[s])}] = [" + ",".join(f"[{info[l]['x']},{info[l]['y']},{info[l]['w']},{info[l]['h']}]" for l in used[s]) + "];\n"
        return extra
    arrays += slot_box_arrays()
    # re-emit slot images with per-drawing boxes
    def stage2(items):
        out = []
        for kind, ident in items:
            if kind == "slot":
                if used[ident]:
                    S = ident.upper()
                    out.append(f'<image href={{h_{ident}}} x={{{S}_BOX[{S}[i] as usize][0]}} y={{{S}_BOX[{S}[i] as usize][1]}} width={{{S}_BOX[{S}[i] as usize][2]}} height={{{S}_BOX[{S}[i] as usize][3]}}/>')
                continue
            if ident not in info:
                continue
            if ident in pieces:
                out.append(f"<g transform={{PIECE{pieces.index(ident)}[i]}}>{img(ident)}</g>")
            elif ident == "head.blush":
                out.append(f"<g opacity={{BLUSH[i]}}>{img(ident)}</g>")
            else:
                out.append(img(ident))
        return "\n".join(out)

    bg_el = f'<image href={{self.media.bg_png.href()}} x="0" y="0" width="{W}" height="{H}"/>' if bg else f'<rect x="0" y="0" width="{W}" height="{H}" fill="{bg_color}"/>'
    markup = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width={{WIDTH}} height={{HEIGHT}}>
{bg_el}
<g transform={{HEAD[i]}}>
{stage2(order["back"])}
</g>
<g transform={{BODY[i]}}>
{stage2(order["body"])}
</g>
<g transform={{HEAD[i]}}>
{stage2(order["front"])}
</g>
</svg>"""
    if FORBIDDEN_MARKUP.search(markup):
        raise SystemExit("generated markup contains a text element: fframes must never render text (house key anime.renderer.text_rule)")
    return f"""//! GENERATED by codegen_fframes_package.py from character.json + timeline.json. Do not edit; regenerate per line.
//! Character rig only: no text is drawn here. Captions are composited afterwards by Remotion or cairo.
use fframes::{{AudioMap, Duration, FFramesContext, Frame, Svgr, Video, include_media_dir}};
include_media_dir!(pub struct PkgMedia, "media");
pub const WIDTH: usize = {W};
pub const HEIGHT: usize = {H};
#[derive(Debug)]
pub struct PkgVideo<'a> {{ pub media: &'a PkgMedia }}
impl<'a> PkgVideo<'a> {{ pub fn new(media: &'a PkgMedia, _title: &str) -> Self {{ Self {{ media }} }} }}
{arrays}
impl Video for PkgVideo<'_> {{
    const FPS: usize = {tl["fps"]};
    const WIDTH: usize = WIDTH;
    const HEIGHT: usize = HEIGHT;
    fn duration(&self) -> Duration<'_> {{ Duration::Frames({n}) }}
    fn audio(&self) -> AudioMap<'_> {{ AudioMap::none() }}
    fn render_frame<'a>(&'a self, frame: Frame, _ctx: &FFramesContext<'a, '_>) -> Svgr<'a> {{
        let i = frame.index.min({n - 1});
{selects}        fframes::svgr!(
{markup}
        )
    }}
}}
""", used


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--package", required=True)
    ap.add_argument("--timeline", required=True)
    ap.add_argument("--crate", required=True)
    ap.add_argument("--bg")
    ap.add_argument("--bg-color", default="#101018")
    a = ap.parse_args(argv)
    pkg, crate = Path(a.package), Path(a.crate)
    manifest = load_manifest(pkg)
    tl = json.loads(Path(a.timeline).read_text(encoding="utf-8"))
    (crate / "src").mkdir(parents=True, exist_ok=True)
    media = crate / "media"
    if media.exists():
        for f in media.glob("*.png"):
            f.unlink()
    order = draw_order(manifest)
    static = [i for st in order.values() for k, i in st if k == "layer" and any(l["id"] == i for l in manifest["layers"])]
    swap = [x for s in ("mouth", "eye", "brow", "arm") for x in tl[s] if x]
    info = write_media(pkg, manifest, sorted(set(static) | set(swap)), media)
    if a.bg:
        shutil.copy(a.bg, media / "bg.png")
    lib, used = build_lib(manifest, tl, info, a.bg, a.bg_color)
    (crate / "src/lib.rs").write_text(lib, encoding="utf-8")
    for f in ("Cargo.toml", "build.rs"):
        shutil.copy(TEMPLATE / f, crate / f)
    shutil.copy(TEMPLATE / "src/main.rs", crate / "src/main.rs")
    print(f"crate {crate}: {tl['n']} frames, {len(info)} layers in media/, swap drawings used: " + ", ".join(f"{k}={len(v)}" for k, v in used.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
