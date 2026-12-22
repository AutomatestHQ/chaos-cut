#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Validate an ambient background package (ambient.json + plates/ + sprites/ + prompts/). Exit 0 ok, 1 errors, 2 usage.

Usage: validate_ambient_package.py PACKAGE [--strict] [--json] [--allow-small] [--qa] [--no-motion]

Errors: schema, scope (never retro), canvas and loop, camera drift, missing or malformed PNGs, plate bleed for the camera drift, sprite sheets,
per-kind motion parameters against the house numbers (ambient.* keys), salient elements inside the safe zones and out of the reserved
zones, provenance for every plate and sprite, approved without the owner. By default it also builds the looped timeline and runs the
analytic motion gate (loop closure, speeds, flicker depth and randomness, bird crossings, camera). --qa adds a CPU preview render of one
loop plus a second and runs the render QA (static seconds, zones, loop seam, photosensitivity). Warnings become errors under --strict.
"""
from __future__ import annotations

import argparse
import fnmatch
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1] / "anime-character-package/scripts"))
import ambient_motion as am  # noqa: E402
import ambient_qa as qa  # noqa: E402
import ambient_rules as ar  # noqa: E402
from validate_anime_package import check_schema  # noqa: E402  (the same small JSON Schema subset checker)

SCHEMA = HERE.parent / "schemas/ambient-manifest.schema.json"
hs = am.hs


def schema_errors(m: dict) -> list[str]:
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    try:
        import jsonschema  # type: ignore
        v = jsonschema.Draft202012Validator(schema)
        return [f"$.{'.'.join(map(str, e.absolute_path))}: {e.message}" for e in sorted(v.iter_errors(m), key=lambda e: list(map(str, e.absolute_path)))]
    except ImportError:
        return check_schema(m, schema, schema)


def safe_box(m: dict) -> tuple[float, float, float, float]:
    """Safe area (x0, y0, x1, y1) in delivery pixels: the 1080x1920 zones scale with the width (portrait only)."""
    W, H = m["canvas"]["delivery_width"], m["canvas"]["delivery_height"]
    if H <= W:
        return 0, 0, W, H
    z, s = hs("safe_zones_1080x1920"), W / 1080
    return z.get("left", 0) * s, z["top"] * s, W - z["right"] * s, H - z["bottom"] * s


def inside(r, box) -> bool:
    return r[0] >= box[0] - 1e-6 and r[1] >= box[1] - 1e-6 and r[0] + r[2] <= box[2] + 1e-6 and r[1] + r[3] <= box[3] + 1e-6


def overlaps(a, b) -> bool:
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def in_range(v, rng, scale=1.0, tol=1e-6) -> bool:
    return rng[0] * scale - tol <= v <= rng[1] * scale + tol


def validate(pkg: Path, strict: bool = False, allow_small: bool = False, motion: bool = True, render_qa: bool = False, for_brand: str | None = None) -> dict:
    pkg = Path(pkg)
    errors: list[str] = []
    warnings: list[str] = []
    E, W_ = errors.append, warnings.append
    mf = pkg / "ambient.json"
    if not mf.is_file():
        return {"ok": False, "errors": [f"{mf} not found"], "warnings": [], "info": {}}
    try:
        m = json.loads(mf.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        return {"ok": False, "errors": [f"ambient.json is not valid JSON: {e}"], "warnings": [], "info": {}}
    se = schema_errors(m)
    errors += [f"schema {x}" for x in se]
    if se and any("missing required" in x or "expected" in x for x in se):
        return {"ok": False, "errors": errors, "warnings": warnings, "info": {}}
    c = m["canvas"]
    CW, CH = c["delivery_width"], c["delivery_height"]
    ws = CW / 1080.0
    info = {"id": m["id"], "plates": len(m["plates"]), "sprites": len(m["sprites"]), "elements": len(m["elements"])}
    # ---- scope: retro, Automatest and school are all allowed for ambient backgrounds (owner 2026-12-12, retro added by pt87u)
    ar.check_scope(m, E, W_, for_brand)
    info["brand"] = m.get("scope", {}).get("brand")
    # ---- real motion only, style profile, presenter zones, declared blur, subtle caps, resolution
    ar.check_motion_declarations(m, E)
    ar.check_pixel_profile(pkg, m, E, W_)
    ar.check_presenter(pkg, m, E, W_)
    ar.check_blur(m, E)
    ar.check_subtle(m, E, W_)
    ar.check_resolution(pkg, m, E)
    # ---- canvas and loop
    ok_ratio = abs(CW / CH - 9 / 16) < 0.01 or abs(CW / CH - 16 / 9) < 0.01
    if not ok_ratio:
        E(f"delivery {CW}x{CH} is neither 9:16 nor 16:9")
    if not allow_small and min(CW, CH) < 1080:
        E(f"delivery {CW}x{CH} is below the 1080 minimum short side (use --allow-small only for fixtures)")
    lo, hi = hs("ambient.loop_length_s_range")
    L = m["loop"]["length_s"]
    if not lo <= L <= hi:
        E(f"loop length {L} s outside {lo}-{hi} s (house key ambient.loop_length_s_range)")
    if abs(L * c["fps"] - round(L * c["fps"])) > 1e-6:
        E(f"loop length {L} s is not a whole number of frames at {c['fps']} fps")
    # ---- camera
    amp = m["camera"]["amplitude_px"]
    amp_cap = hs("ambient.camera_drift_pct_of_width_max") / 100 * CW
    if max(abs(amp[0]), abs(amp[1])) > amp_cap + 1e-6:
        E(f"camera amplitude {amp} px above {amp_cap:.1f} px (house key ambient.camera_drift_pct_of_width_max)")
    if abs(amp[0]) + abs(amp[1]) <= 0:
        E("camera amplitude is zero: ambient backgrounds always carry subtle drift and parallax")
    # ---- plates
    ids: set[str] = set()
    kinds = set()
    for p in m["plates"]:
        pid = p["id"]
        if pid in ids:
            E(f"duplicate id {pid}")
        ids.add(pid)
        kinds.add(p["kind"])
        f = pkg / p["file"]
        if not f.is_file():
            E(f"plate {pid}: {p['file']} not found")
            continue
        try:
            im = Image.open(f)
            im.load()
        except Exception as e:  # noqa: BLE001
            E(f"plate {pid}: not a readable image ({e})")
            continue
        if f.suffix.lower() != ".png":
            E(f"plate {pid}: must be PNG")
        if im.mode not in ("RGB", "RGBA"):
            E(f"plate {pid}: mode {im.mode}, need RGB or RGBA")
            continue
        if im.mode == "RGBA" and p["full_bleed"] and np.asarray(im.getchannel("A")).min() < 250:
            E(f"plate {pid}: full_bleed but has transparent pixels (a full-bleed plate is opaque)")
        if not p["full_bleed"] and im.mode != "RGBA":
            E(f"plate {pid}: a plate that is not full_bleed needs an alpha channel (RGBA)")
        if not p["full_bleed"] and im.mode == "RGBA":
            a = np.asarray(im.getchannel("A"))
            if a.max() == 0:
                E(f"plate {pid}: fully transparent")
            elif a.min() >= 250:
                W_(f"plate {pid}: is opaque everywhere; mark it full_bleed or cut it to its shape")
        d = am.slot_depth(p["kind"])
        need = int(math.ceil(max(abs(amp[0]), abs(amp[1])) * d)) + 1
        if p["full_bleed"]:
            ox, oy = p["offset"]
            if ox > -need or oy > -need or ox + im.width < CW + need or oy + im.height < CH + need:
                E(f"plate {pid}: does not cover the canvas plus {need} px bleed for camera drift at depth {d} (offset {p['offset']}, size {im.size}); extend it by the bleed on every side")
        elif im.width < 2 or im.height < 2:
            E(f"plate {pid}: too small")
    if "sky" not in kinds:
        E("no plate of kind sky")
    if not any(p["kind"] == "sky" and p["full_bleed"] for p in m["plates"]):
        E("the sky plate must be full_bleed (it is the opaque base)")
    if len({p["kind"] for p in m["plates"]}) < 2:
        E("need at least two plate depths (sky plus one of far, mid, near) for parallax")
    # ---- sprites
    sprites = {}
    for s in m["sprites"]:
        sid = s["id"]
        if sid in ids:
            E(f"duplicate id {sid}")
        ids.add(sid)
        sprites[sid] = s
        f = pkg / s["file"]
        if not f.is_file():
            E(f"sprite {sid}: {s['file']} not found")
            continue
        try:
            im = Image.open(f)
            im.load()
        except Exception as e:  # noqa: BLE001
            E(f"sprite {sid}: not a readable image ({e})")
            continue
        if im.mode != "RGBA":
            E(f"sprite {sid}: mode {im.mode}, need RGBA with straight alpha")
            continue
        cw, ch = s["cell_size"]
        if im.size != (cw * s["cells"], ch):
            E(f"sprite {sid}: sheet is {im.size}, expected {cw * s['cells']}x{ch} ({s['cells']} cells of {cw}x{ch} in one row)")
            continue
        a = np.asarray(im.getchannel("A"))
        for k in range(s["cells"]):
            if a[:, k * cw:(k + 1) * cw].max() == 0:
                E(f"sprite {sid}: cell {k} is fully transparent")
    # ---- elements
    box = safe_box(m)
    zones = {z["name"]: z for z in m["reserved_zones"]}
    for need_z in ("character", "captions"):
        if need_z not in zones:
            E(f"reserved_zones needs a '{need_z}' zone so that nothing competes with the character or the captions")
    zcap = float(hs("ambient.zone_energy_ratio_max"))
    for z in m["reserved_zones"]:
        if z["max_energy_ratio"] > zcap + 1e-9:
            E(f"reserved zone {z['name']}: max_energy_ratio {z['max_energy_ratio']} above {zcap} (house key ambient.zone_energy_ratio_max)")
    eids = set()
    for el in m["elements"]:
        eid, k, p = el["id"], el["kind"], el["params"]
        if eid in eids or eid in ids:
            E(f"duplicate id {eid}")
        eids.add(eid)
        sp = sprites.get(el["sprite"])
        if not sp:
            E(f"element {eid}: sprite '{el['sprite']}' is not in sprites")
            continue
        r = el["region"]
        if r[2] <= 0 or r[3] <= 0:
            E(f"element {eid}: empty region")
        need = {"birds": ("count", "speed_px_s", "size_px", "wingbeat_hz"), "flicker": ("base_opacity", "depth"), "smoke": ("count", "life_s", "size_px", "peak_opacity"),
                "clouds": ("count", "life_s", "size_px", "peak_opacity"), "dust": ("count", "life_s", "size_px", "peak_opacity"), "sway": ("angle_deg_max",), "water": ("speed_px_s", "opacity")}[k]
        miss = [x for x in need if x not in p]
        if miss:
            E(f"element {eid} ({k}): missing params {miss}")
            continue
        if el["salience"] == "high":
            # traversing kinds (birds) may cross the right-hand UI strip; their height band must still sit inside the top and bottom zones
            sb = (0, box[1], CW, box[3]) if k == "birds" else box
            if not inside(r, sb) or r[0] < -1e-6 or r[0] + r[2] > CW + 1e-6:
                E(f"element {eid}: salient element outside the safe area (top and bottom zones, and the right zone for fixed elements; house key safe_zones_1080x1920)")
            for zn, z in zones.items():
                if overlaps(r, z["rect"]):
                    E(f"element {eid}: salient element overlaps the reserved zone '{zn}'")
        if k == "birds":
            if p["count"] > hs("ambient.bird_count_max"):
                E(f"element {eid}: {p['count']} birds above {hs('ambient.bird_count_max')} (house key ambient.bird_count_max)")
            if sp["cells"] < 2:
                E(f"element {eid}: the bird sprite needs a wing cycle of at least 2 cells")
            for v in p["speed_px_s"]:
                if not in_range(v, hs("ambient.bird_speed_px_per_s_range"), ws):
                    E(f"element {eid}: bird speed {v} px/s outside the house range scaled to this width (house key ambient.bird_speed_px_per_s_range)")
            for v in p["wingbeat_hz"]:
                if not in_range(v, hs("ambient.bird_wingbeat_hz_range")):
                    E(f"element {eid}: wingbeat {v} Hz outside the house range (house key ambient.bird_wingbeat_hz_range)")
        elif k == "flicker":
            if p["depth"] > hs("ambient.flicker_depth_max"):
                E(f"element {eid}: flicker depth {p['depth']} above {hs('ambient.flicker_depth_max')} (house key ambient.flicker_depth_max)")
            if int(p.get("components", hs("ambient.flicker_components_min"))) < hs("ambient.flicker_components_min"):
                E(f"element {eid}: needs at least {hs('ambient.flicker_components_min')} random components (house key ambient.flicker_components_min)")
            band = p.get("band_hz", hs("ambient.flicker_band_hz"))
            if band[0] < hs("ambient.flicker_band_hz")[0] or band[1] > hs("ambient.flicker_band_hz")[1]:
                E(f"element {eid}: flicker band {band} outside the house band (house key ambient.flicker_band_hz)")
        elif k in ("smoke", "clouds", "dust"):
            if not 0 < p["peak_opacity"] <= 1:
                E(f"element {eid}: peak_opacity must be in (0, 1]")
            if p["life_s"][0] <= 0 or p["life_s"][0] > p["life_s"][1]:
                E(f"element {eid}: life_s must be an increasing pair of positive seconds")
        elif k == "sway":
            if p["angle_deg_max"] > hs("ambient.sway_angle_deg_max"):
                E(f"element {eid}: sway angle {p['angle_deg_max']} above {hs('ambient.sway_angle_deg_max')} degrees (house key ambient.sway_angle_deg_max)")
        elif k == "water":
            if r[0] > 0 or r[0] + r[2] < CW:
                E(f"element {eid}: the water strip must span the full width (tiles scroll without clipping)")
    # ---- provenance
    recs = {r["id"]: r for r in m["provenance"]["records"]}
    if len(recs) != len(m["provenance"]["records"]):
        E("duplicate provenance record id")
    covers: dict[str, set] = {}
    assets = [p["id"] for p in m["plates"]] + [s["id"] for s in m["sprites"]]
    for r in recs.values():
        for pat in r["applies_to"]:
            hits = [i for i in assets if fnmatch.fnmatchcase(i, pat)]
            if not hits:
                W_(f"provenance record {r['id']}: pattern '{pat}' matches no plate or sprite")
            covers.setdefault(r["id"], set()).update(hits)
        s = r["source"]
        if s == "ai_generated":
            for key in ("tool", "date", "terms_url", "terms_checked", "prompt_file"):
                if not r.get(key):
                    E(f"provenance {r['id']}: ai_generated needs '{key}'")
        elif s in ("human_drawn", "hybrid"):
            if not r.get("artist") or not r.get("date"):
                E(f"provenance {r['id']}: {s} needs 'artist' and 'date'")
        elif s == "third_party_licensed" and not (r.get("terms_url") and r.get("terms_checked")):
            E(f"provenance {r['id']}: third_party_licensed needs terms_url and terms_checked")
        elif s == "derived_from_still" and not r.get("derived_from"):
            E(f"provenance {r['id']}: derived_from_still needs 'derived_from' (the source still and where its own licence record lives)")
        if r.get("prompt_file") and not (pkg / r["prompt_file"]).is_file():
            E(f"provenance {r['id']}: prompt_file {r['prompt_file']} not found")
        for of in r.get("original_files", []):
            if not (pkg / of).is_file():
                E(f"provenance {r['id']}: original file {of} not found (keep the untouched originals)")
        if m["status"] == "approved" and not r["approved_by_owner"]:
            E(f"status is approved but provenance {r['id']} has approved_by_owner false")
    for a in m["plates"] + m["sprites"]:
        if a["provenance"] not in recs:
            E(f"{a['id']}: provenance record '{a['provenance']}' does not exist")
        elif a["id"] not in covers.get(a["provenance"], set()):
            E(f"{a['id']}: record '{a['provenance']}' does not list this asset in applies_to")
    # ---- stray files
    ref = {p["file"] for p in m["plates"]} | {s["file"] for s in m["sprites"]}
    for sub in ("plates", "sprites"):
        for f in sorted((pkg / sub).glob("*")) if (pkg / sub).is_dir() else []:
            rel = f.relative_to(pkg).as_posix()
            if f.is_file() and rel not in ref:
                W_(f"stray file {rel} is not referenced by ambient.json")
    # ---- motion gates
    if motion and not errors:
        tl = am.build_timeline(m)
        for lv, msg in am.check_timeline(tl, m):
            (E if lv == "error" else W_)(f"motion: {msg}")
        info["frames_per_loop"] = tl["n"]
        info["sprite_instances"] = len(tl["sprites"])
        if render_qa and not errors:
            import preview_ambient_frames as pv  # noqa: WPS433
            grid = tuple(hs("ambient.energy_grid_px"))
            frames = pv.frames_array(pv.Preview(pkg, m, tl), tl["n"] + c["fps"], grid)
            rep = qa.analyze(frames, m, c["fps"])
            for lv, msg in rep["results"]:
                (E if lv == "error" else W_)(f"render QA: {msg}")
            info["qa"] = {k: rep[k] for k in ("energy_mean", "seam_ratio", "zone_ratio", "flash")}
    ok = not errors and (not strict or not warnings)
    return {"ok": ok, "errors": errors, "warnings": warnings, "info": info}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("package")
    ap.add_argument("--strict", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--allow-small", action="store_true")
    ap.add_argument("--qa", action="store_true", help="also render a CPU preview and run the render QA")
    ap.add_argument("--no-motion", action="store_true")
    ap.add_argument("--for-brand", choices=["retro", "automatest", "school"], help="the brand the request is for; must match scope.brand")
    a = ap.parse_args(argv)
    if not Path(a.package).is_dir():
        print(f"{a.package} is not a directory", file=sys.stderr)
        return 2
    r = validate(Path(a.package), a.strict, a.allow_small, motion=not a.no_motion, render_qa=a.qa, for_brand=a.for_brand)
    if a.json:
        print(json.dumps(r, indent=1))
    else:
        for e in r["errors"]:
            print("ERROR:", e)
        for w in r["warnings"]:
            print("WARNING:", w)
        print(("PASS" if r["ok"] else "FAIL") + f"  {r['info']}")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
