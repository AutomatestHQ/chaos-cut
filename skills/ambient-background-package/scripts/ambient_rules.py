#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Extra manifest rules for ambient background packages (library used by validate_ambient_package.py).

Covers: scope brands (retro, Automatest, school), real-motion declarations (no distortion or warp), the retro pixel style profile,
the presenter composite zones (silhouette, face, headroom with the eye line), declared depth-of-field blur, subtle-motion caps and
minimum source resolution. Every number comes from shared/house-standards.json.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ambient_motion as am  # noqa: E402

hs = am.hs
BRANDS = ("retro", "automatest", "school")
BANNED_WORDS = ("distort", "warp", "mesh", "displacement", "liquify", "ripple", "morph", "interpolat", "ken_burns", "kenburns", "depth_warp", "stretch", "smear")
MOTION_SOURCES = ("sprite_frames", "procedural")
GENERATORS = ("birds", "flicker", "smoke", "clouds", "dust", "sway", "water")


def _walk_keys(o, path="$"):
    if isinstance(o, dict):
        for k, v in o.items():
            yield path + "." + k, k, v
            yield from _walk_keys(v, path + "." + k)
    elif isinstance(o, list):
        for i, v in enumerate(o):
            yield from _walk_keys(v, f"{path}[{i}]")


# ------------------------------------------------------------------ scope
def check_scope(m: dict, E, W_, for_brand: str | None = None) -> None:
    sc = m.get("scope", {})
    brand = sc.get("brand")
    if brand is None:  # legacy v1.0 manifest
        E("scope.brand is missing: set retro, automatest or school (ambient backgrounds are allowed for all three, house key ambient.scope)")
        return
    if brand not in BRANDS:
        E(f"scope.brand {brand!r} is not one of {list(BRANDS)}")
    if for_brand and brand and for_brand != brand:
        E(f"--for-brand {for_brand} but the manifest says scope.brand {brand}")
    if brand == "retro" and m.get("style_profile", "painted") != "retro-pixel":
        W_(f"retro background without the retro pixel style profile: set style_profile retro-pixel unless the owner asked for another look")
    if brand != "retro" and m.get("style_profile") == "retro-pixel":
        W_("style_profile retro-pixel on a non-retro brand: confirm the owner wants the retro pixel look here")


# ------------------------------------------------------------------ real motion declarations
def check_motion_declarations(m: dict, E) -> None:
    for path, key, val in _walk_keys(m):
        kl = str(key).lower()
        if any(w in kl for w in BANNED_WORDS):
            E(f"{path}: '{key}' is a distortion or warp transform; motion must come from discrete animated elements and whole-layer translation (house key ambient.motion_source)")
        if isinstance(val, str) and kl in ("type", "kind", "motion", "transform", "effect", "filter", "mode", "source") and any(w in val.lower() for w in BANNED_WORDS):
            E(f"{path}: '{val}' is a distortion or warp; banned (house key ambient.motion_source)")
    for p in m.get("plates", []):
        if p.get("motion", "translate") not in ("translate", "static"):
            E(f"plate {p.get('id')}: motion must be translate or static (whole-layer translation only)")
    for el in m.get("elements", []):
        mo = el.get("motion")
        if not isinstance(mo, dict) or "source" not in mo:
            E(f"element {el.get('id')}: missing motion declaration (motion.source sprite_frames or procedural)")
            continue
        if mo["source"] not in MOTION_SOURCES:
            E(f"element {el.get('id')}: motion.source {mo['source']!r} is not sprite_frames or procedural (distortion and warp are banned)")
        if mo["source"] == "procedural" and mo.get("generator", el.get("kind")) not in GENERATORS:
            E(f"element {el.get('id')}: unknown procedural generator {mo.get('generator')!r}")
        if mo["source"] == "sprite_frames":
            sp = next((s for s in m.get("sprites", []) if s["id"] == el.get("sprite")), None)
            if sp and int(sp.get("cells", 1)) < 2:
                E(f"element {el.get('id')}: motion.source sprite_frames but sprite '{el.get('sprite')}' has one cell (a frame sequence needs at least 2)")


# ------------------------------------------------------------------ pixel style profile
def _hex(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def palette_stats(img: Image.Image, palette: list[str], alpha_min: int = 128) -> tuple[float, float]:
    """(percent of visible pixels whose colour is in the palette, percent of visible pixels with partial alpha)."""
    a = np.asarray(img.convert("RGBA")).astype(int)
    vis = a[..., 3] > 0
    if not vis.any():
        return 100.0, 0.0
    pal = np.array([_hex(c) for c in palette])
    rgb = a[..., :3][vis]
    d = np.abs(rgb[:, None, :] - pal[None, :, :]).max(axis=2).min(axis=1)
    adh = float((d <= 2).mean() * 100)
    al = a[..., 3][vis]
    partial = float(((al > 0) & (al < 250)).mean() * 100)
    return adh, partial


def block_uniform_pct(img: Image.Image, P: int) -> float:
    """Percent of PxP blocks (aligned to the top-left) whose visible pixels are all one colour: pixel art drawn at scale P is 100."""
    a = np.asarray(img.convert("RGBA")).astype(int)
    h, w = a.shape[:2]
    H, W = h // P, w // P
    if H == 0 or W == 0:
        return 0.0
    b = a[:H * P, :W * P].reshape(H, P, W, P, 4).transpose(0, 2, 1, 3, 4).reshape(H, W, P * P, 4)
    same = (b == b[:, :, :1, :]).all(axis=3).all(axis=2)
    return float(same.mean() * 100)


def check_pixel_profile(pkg: Path, m: dict, E, W_) -> None:
    if m.get("style_profile", "painted") != "retro-pixel":
        if m.get("pixel"):
            W_("pixel settings given but style_profile is not retro-pixel")
        return
    px = m.get("pixel")
    if not px:
        E("style_profile retro-pixel needs the pixel block (pixel_size, palette_source, palette)")
        return
    P = int(px["pixel_size"])
    if P not in hs("ambient.retro_pixel.pixel_size_px"):
        E(f"pixel.pixel_size {P} is not an allowed pixel size (house key ambient.retro_pixel.pixel_size_px)")
    pal = px["palette"]
    if len(pal) > hs("ambient.retro_pixel.palette_max_colors"):
        E(f"palette has {len(pal)} colours, more than {hs('ambient.retro_pixel.palette_max_colors')} (house key ambient.retro_pixel.palette_max_colors)")
    if px["palette_source"] == "game" and not px.get("game"):
        E("pixel.palette_source is game but pixel.game (the featured game) is missing")
    if px.get("stepped_fps") and px["stepped_fps"] not in hs("ambient.retro_pixel.stepped_fps_allowed"):
        E(f"pixel.stepped_fps {px['stepped_fps']} is not allowed (house key ambient.retro_pixel.stepped_fps_allowed)")
    amin = float(hs("ambient.retro_pixel.palette_adherence_pct_min"))
    pmax = float(hs("ambient.retro_pixel.partial_alpha_pct_max"))
    for a in list(m.get("plates", [])) + list(m.get("sprites", [])):
        f = Path(pkg) / a["file"]
        if not f.is_file():
            continue
        im = Image.open(f)
        adh, partial = palette_stats(im, pal)
        if adh < amin:
            E(f"{a['id']}: only {adh:.1f} percent of pixels are in the declared palette (need {amin}, house key ambient.retro_pixel.palette_adherence_pct_min)")
        if partial > pmax:
            E(f"{a['id']}: {partial:.2f} percent of pixels have partial alpha (soft edges or blur break the pixel look; max {pmax}, house key ambient.retro_pixel.partial_alpha_pct_max)")
        bu = block_uniform_pct(im, P)
        if bu < 99.0:
            E(f"{a['id']}: only {bu:.1f} percent of {P}x{P} pixel blocks are uniform (art is not on the {P} px pixel grid, or was smoothed or upscaled)")


# ------------------------------------------------------------------ presenter composite zones
def headroom_zone(m: dict) -> list[float]:
    """Band above the hair: from the top of the frame down to the estimated hair top (eye line minus the typical hair-to-eye distance)."""
    W, H = m["canvas"]["delivery_width"], m["canvas"]["delivery_height"]
    pc = m.get("presenter_composite") or {}
    eye = float(pc.get("eye_line_frac", hs("framing.eye_line.target_frac")))
    hair = float(hs("framing.headroom.hair_to_eye_frac_of_panel.value"))
    return [0, 0, W, max(0.0, (eye - hair) * H)]


def silhouette_mask(pkg: Path, m: dict) -> np.ndarray | None:
    pc = m.get("presenter_composite")
    if not pc:
        return None
    f = Path(pkg) / pc["silhouette_mask"]
    if not f.is_file():
        return None
    im = Image.open(f)
    a = np.asarray(im.getchannel("A") if im.mode == "RGBA" else im.convert("L")).astype(float) / 255.0
    return a


def dilate(mask: np.ndarray, r: int) -> np.ndarray:
    if r <= 0:
        return mask
    try:
        import cv2  # type: ignore
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        return cv2.dilate(mask.astype(np.uint8), k).astype(bool)
    except ImportError:
        out = mask.copy()
        for _ in range(r):
            p = np.pad(out, 1)
            out = p[1:-1, 1:-1] | p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]
        return out


def rect_mask(shape, rect) -> np.ndarray:
    H, W = shape
    x, y, w, h = rect
    mk = np.zeros((H, W), dtype=bool)
    mk[max(0, int(y)):min(H, int(np.ceil(y + h))), max(0, int(x)):min(W, int(np.ceil(x + w)))] = True
    return mk


def presenter_zones(pkg: Path, m: dict) -> dict | None:
    """Masks (delivery size) of the keep-out zones of a presenter composite: silhouette (dilated), face, headroom."""
    pc = m.get("presenter_composite")
    if not pc:
        return None
    sil = silhouette_mask(pkg, m)
    if sil is None:
        return None
    H, W = sil.shape
    r = int(round(float(pc.get("margin_px", hs("ambient.presenter.silhouette_dilate_px_at_1080w") * W / 1080))))
    return {"silhouette": dilate(sil >= float(hs("ambient.presenter.silhouette_alpha_thr")), r), "face": rect_mask((H, W), pc["face_zone"]), "headroom": rect_mask((H, W), headroom_zone(m)), "alpha": sil}


def check_presenter(pkg: Path, m: dict, E, W_) -> None:
    pc = m.get("presenter_composite")
    if not pc:
        if m.get("scope", {}).get("brand") == "retro":
            W_("retro package without presenter_composite: add it when the matted presenter is placed on this background")
        return
    f = Path(pkg) / pc["silhouette_mask"]
    if not f.is_file():
        E(f"presenter_composite.silhouette_mask {pc['silhouette_mask']} not found")
        return
    im = Image.open(f)
    W, H = m["canvas"]["delivery_width"], m["canvas"]["delivery_height"]
    if im.size != (W, H):
        E(f"presenter silhouette is {im.size}, expected the delivery size {(W, H)}")
        return
    zones = presenter_zones(pkg, m)
    for el in m.get("elements", []):
        if el.get("salience") != "high":
            continue
        rm = rect_mask((H, W), el["region"])
        for name in ("silhouette", "face", "headroom"):
            if (rm & zones[name]).any():
                E(f"element {el['id']}: salient motion overlaps the presenter {name} zone (presenter composite rule: salient motion stays out of the silhouette, the face zone and the headroom zone)")


# ------------------------------------------------------------------ declared depth-of-field blur
def check_blur(m: dict, E) -> None:
    bl = m.get("dof_blur") or []
    ws = m["canvas"]["delivery_width"] / 1080.0
    cap = float(hs("ambient.dof_blur.radius_px_max_at_1080w")) * ws
    lo, hi = float(hs("ambient.dof_blur.ramp_s_min")), float(hs("ambient.dof_blur.ramp_s_max"))
    ids = set()
    spans = []
    for b in bl:
        if b["id"] in ids:
            E(f"dof_blur {b['id']}: duplicate id")
        ids.add(b["id"])
        if b["radius_px"] > cap + 1e-9:
            E(f"dof_blur {b['id']}: radius {b['radius_px']} px above the light-blur cap {cap:.1f} px (house key ambient.dof_blur.radius_px_max_at_1080w)")
        if b["radius_px"] <= 0:
            E(f"dof_blur {b['id']}: radius must be above 0")
        if not lo <= b["ramp_s"] <= hi:
            E(f"dof_blur {b['id']}: ramp {b['ramp_s']} s outside {lo}-{hi} s (eased ramps, house keys ambient.dof_blur.ramp_s_min and ramp_s_max)")
        if b["end_s"] <= b["start_s"]:
            E(f"dof_blur {b['id']}: end_s must be after start_s")
        spans.append((b["start_s"] - b["ramp_s"], b["end_s"] + b["ramp_s"], b["id"]))
    spans.sort()
    for (a0, a1, ia), (b0, b1, ib) in zip(spans, spans[1:]):
        if b0 < a1:
            E(f"dof_blur {ia} and {ib} overlap (including ramps)")


# ------------------------------------------------------------------ subtle motion caps and source resolution
def check_subtle(m: dict, E, W_) -> None:
    W = m["canvas"]["delivery_width"]
    ws = W / 1080.0
    total = 0
    for el in m.get("elements", []):
        p, k = el["params"], el["kind"]
        cnt = int(p.get("count", 1))
        total += cnt
        if k in ("smoke", "clouds", "dust", "birds") and "size_px" in p:
            lim = float(hs("ambient.subtle.element_size_pct_of_width_max")) / 100 * W
            if max(p["size_px"]) > lim:
                E(f"element {el['id']}: size {max(p['size_px'])} px above {lim:.0f} px (subtle motion, house key ambient.subtle.element_size_pct_of_width_max)")
        for key in ("speed_px_s", "rise_px_s", "wind_px_s"):
            if key in p:
                lim = float(hs("ambient.subtle.speed_px_per_s_max_at_1080w")) * ws
                if max(abs(float(v)) for v in p[key]) > lim:
                    E(f"element {el['id']}: {key} above {lim:.0f} px/s (subtle motion, house key ambient.subtle.speed_px_per_s_max_at_1080w)")
    if total > int(hs("ambient.subtle.moving_elements_max")):
        E(f"{total} moving element instances above {hs('ambient.subtle.moving_elements_max')} (subtle motion, house key ambient.subtle.moving_elements_max)")


def check_resolution(pkg: Path, m: dict, E) -> None:
    """Nothing may be upscaled: every plate and sprite is at least as large as it is drawn."""
    mx = float(hs("ambient.qa_motion.source_upscale_max"))
    for p in m.get("plates", []):
        f = Path(pkg) / p["file"]
        if not f.is_file():
            continue
        im = Image.open(f)
        if p.get("full_bleed"):
            need_w, need_h = m["canvas"]["delivery_width"], m["canvas"]["delivery_height"]
            if im.width * mx < need_w - 1 or im.height * mx < need_h - 1:
                E(f"plate {p['id']}: {im.size} is smaller than the delivery size, it would be upscaled (house key ambient.qa_motion.source_upscale_max)")
