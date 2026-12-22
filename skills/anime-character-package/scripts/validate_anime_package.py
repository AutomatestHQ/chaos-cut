#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Validate an anime character resource package.

Usage: validate_anime_package.py PACKAGE_DIR [--strict] [--json] [--allow-small]

PACKAGE_DIR holds character.json plus layers/*.png (see references/SPEC.md). Exit 0 = pass, 1 = errors, 2 = usage.
Errors: structure, schema, required layers, PNG format, registration, provenance. Warnings (errors under --strict): palette
adherence, line weight, premultiplied-alpha suspicion, identical drawings, stray files, missing sRGB profile.
--allow-small accepts a canvas below the house minimum (test fixtures only). Needs numpy and Pillow; uses jsonschema when installed,
otherwise a built-in checker for the schema subset this repo's schema uses.
"""
from __future__ import annotations

import argparse
import datetime
import fnmatch
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "shared/scripts"))
import house_standards  # noqa: E402

SCHEMA = HERE.parent / "schemas/character-manifest.schema.json"
CORE_MOUTHS = ("rest", "m", "i", "e", "a", "o", "u", "fv")
REQUIRED_MOUTH_SETS = ("neutral", "smile", "shout")
REQUIRED_IDS = ["body.base", "head.base", "hair.back", "hair.front", "brows.neutral", "brows.raised", "brows.furrowed",
                "eyes.neutral.open", "eyes.neutral.half", "eyes.neutral.closed", "eyes.smile.arc", "eyes.shout.open"]
SWAP_ANCHOR = {"mouth": "mouth_center", "eyes": "eyes_center", "brows": "brows_center"}
PLACEHOLDER_PROVENANCE_VALUES = {"placeholder", "shape-only", "synthetic_test_fixture"}
FIXTURE_PROVENANCE_VALUE = "synthetic_test_fixture"  # what make_placeholder_package.py writes; refused unless --allow-fixture or an owner_exemption


# ------------------------------------------------------------------ tiny JSON Schema checker (subset)
def check_schema(inst, schema, root, path="$"):
    errs = []
    if "$ref" in schema:
        node = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part]
        return check_schema(inst, node, root, path)
    t = schema.get("type")
    py = {"string": str, "boolean": bool, "array": list, "object": dict}
    if t == "integer":
        ok = isinstance(inst, int) and not isinstance(inst, bool)
    elif t == "number":
        ok = isinstance(inst, (int, float)) and not isinstance(inst, bool)
    elif t:
        ok = isinstance(inst, py[t])
    else:
        ok = True
    if not ok:
        return [f"{path}: expected {t}, got {type(inst).__name__}"]
    if "enum" in schema and inst not in schema["enum"]:
        errs.append(f"{path}: {inst!r} is not one of {schema['enum']}")
    if isinstance(inst, str):
        if "pattern" in schema and not re.search(schema["pattern"], inst):
            errs.append(f"{path}: {inst!r} does not match {schema['pattern']}")
        if len(inst) < schema.get("minLength", 0):
            errs.append(f"{path}: shorter than {schema['minLength']} characters")
    if isinstance(inst, (int, float)) and not isinstance(inst, bool):
        if "minimum" in schema and inst < schema["minimum"]:
            errs.append(f"{path}: {inst} is below {schema['minimum']}")
        if "maximum" in schema and inst > schema["maximum"]:
            errs.append(f"{path}: {inst} is above {schema['maximum']}")
    if isinstance(inst, list):
        if len(inst) < schema.get("minItems", 0):
            errs.append(f"{path}: needs at least {schema['minItems']} items, has {len(inst)}")
        if len(inst) > schema.get("maxItems", 10 ** 9):
            errs.append(f"{path}: needs at most {schema['maxItems']} items, has {len(inst)}")
        if "items" in schema:
            for i, x in enumerate(inst):
                errs += check_schema(x, schema["items"], root, f"{path}[{i}]")
    if isinstance(inst, dict):
        for r in schema.get("required", []):
            if r not in inst:
                errs.append(f"{path}: missing required key '{r}'")
        props = schema.get("properties", {})
        ap = schema.get("additionalProperties", True)
        for k, v in inst.items():
            if k in props:
                errs += check_schema(v, props[k], root, f"{path}.{k}")
            elif ap is False:
                errs.append(f"{path}: unknown key '{k}'")
            elif isinstance(ap, dict):
                errs += check_schema(v, ap, root, f"{path}.{k}")
    return errs


def _load_schema() -> dict:
    return json.loads(SCHEMA.read_text(encoding="utf-8"))


def schema_errors(manifest: dict) -> list[str]:
    schema = _load_schema()
    try:
        import jsonschema  # type: ignore
        v = jsonschema.Draft202012Validator(schema)
        return [f"$.{'.'.join(map(str, e.absolute_path))}: {e.message}" for e in sorted(v.iter_errors(manifest), key=lambda e: list(map(str, e.absolute_path)))]
    except ImportError:
        return check_schema(manifest, schema, schema)


def _check_owner_exemption(ex) -> tuple[bool, list[str]]:
    if not isinstance(ex, dict):
        return False, ["by", "date", "note"]
    missing = [k for k in ("by", "date", "note") if not isinstance(ex.get(k), str) or not ex.get(k).strip()]
    if "date" not in missing:
        try:
            datetime.date.fromisoformat(ex["date"].strip())
        except ValueError:
            missing.append("date (must be YYYY-MM-DD)")
    return (len(missing) == 0), missing


def _placeholder_reasons(manifest: dict, allow_fixture: bool = False) -> list[str]:
    reasons: list[str] = []
    if manifest.get("placeholder") is True:
        reasons.append("manifest placeholder is true")
    for layer in manifest.get("layers", []):
        if isinstance(layer, dict) and layer.get("placeholder") is True:
            reasons.append(f"layer {layer.get('id', '?')} has placeholder=true")
    for rec in (manifest.get("provenance") or {}).get("records", []):
        if not isinstance(rec, dict):
            continue
        for field in ("kind", "source"):
            val = rec.get(field)
            if isinstance(val, str) and val.strip().lower() in PLACEHOLDER_PROVENANCE_VALUES:
                if allow_fixture and val.strip().lower() == FIXTURE_PROVENANCE_VALUE:
                    continue
                reasons.append(f"provenance {rec.get('id', '?')} has {field}='{val}'")
    return reasons


# ------------------------------------------------------------------ image helpers
def is_srgb(profile: bytes) -> bool:
    """True when the embedded ICC profile describes sRGB (description tag read with Pillow, plus a raw byte fallback)."""
    try:
        import io
        desc = ImageCms.getProfileDescription(ImageCms.ImageCmsProfile(io.BytesIO(profile)))
    except Exception:  # noqa: BLE001
        desc = ""
    return "srgb" in desc.lower() or b"sRGB" in profile or "sRGB".encode("utf-16-be") in profile


def hex_rgb(h: str) -> tuple[int, int, int]:
    return int(h[1:3], 16), int(h[3:5], 16), int(h[5:7], 16)


def _run_lengths(m: np.ndarray) -> np.ndarray:
    """For every True pixel, the length of the horizontal run of True pixels it belongs to (0 elsewhere)."""
    flat = m.astype(np.int8)
    start = np.zeros_like(flat)
    start[:, 0] = flat[:, 0]
    start[:, 1:] = (flat[:, 1:] == 1) & (flat[:, :-1] == 0)
    rid = np.cumsum(start.ravel()) * flat.ravel()
    lens = np.bincount(rid)
    lens[0] = 0
    return lens[rid].reshape(m.shape)


def ink_stroke_width(rgba: np.ndarray, ink: tuple[int, int, int]) -> float | None:
    """Stroke width proxy: for each ink-coloured opaque pixel the smaller of its horizontal and vertical run length, 20th percentile
    (thin outlines set the value; big dark fills such as hair or a mouth interior do not)."""
    rgb, a = rgba[..., :3].astype(int), rgba[..., 3]
    near = (np.abs(rgb - np.array(ink)).sum(axis=2) < 60) & (a > 200)
    if near.sum() < 40:
        return None
    thick = np.minimum(_run_lengths(near), _run_lengths(near.T).T)
    return float(np.percentile(thick[near], 20))


def palette_adherence(rgba: np.ndarray, palette: list[tuple[int, int, int]]) -> float | None:
    a = rgba[..., 3] > 200
    if a.sum() < 50:
        return None
    px = rgba[..., :3][a].astype(int)
    if len(px) > 20000:
        px = px[:: len(px) // 20000]
    d = np.min([np.abs(px - np.array(c)).sum(axis=1) for c in palette], axis=0)
    return float((d < 90).mean() * 100)


# ------------------------------------------------------------------ the validator
def validate(pkg: Path, strict: bool = False, allow_small: bool = False, for_brand: str | None = None, allow_fixture: bool = False) -> dict:
    errors: list[str] = []
    warns: list[str] = []
    info: dict = {}
    E, W = errors.append, warns.append
    mf = pkg / "character.json"
    if not mf.is_file():
        return {"ok": False, "errors": [f"missing {mf.name} in {pkg}"], "warnings": [], "info": info}
    try:
        m = json.loads(mf.read_text(encoding="utf-8"))
    except json.JSONDecodeError as ex:
        return {"ok": False, "errors": [f"character.json is not valid JSON: {ex}"], "warnings": [], "info": info}
    se = schema_errors(m)
    errors.extend("schema " + x for x in se)
    # scope (owner 2026-12-12): anime characters are for Automatest and school or course projects, never retro channel videos
    brand = (m.get("scope") or {}).get("brand")
    if for_brand == "retro" or brand == "retro":
        E("anime characters are never used in retro channel videos (house key anime.scope): use the pixel companion for retro; ambient backgrounds may be retro")
    elif for_brand and brand and for_brand != brand:
        E(f"--for-brand {for_brand} but the manifest says scope.brand {brand}")
    info["brand"] = brand or for_brand
    if se:
        return {"ok": False, "errors": errors, "warnings": warns, "info": info}
    # placeholder refusal for deliverables unless an owner exemption is recorded
    ph_reasons = _placeholder_reasons(m, allow_fixture)
    ex = m.get("owner_exemption")
    if ph_reasons:
        ex_ok, missing = _check_owner_exemption(ex)
        if not ex_ok:
            if ex is None:
                E(f"placeholder character package refused for deliverables ({'; '.join(ph_reasons)}): add owner_exemption with non-empty 'by', 'date', and 'note'")
            else:
                E(f"placeholder character package refused for deliverables ({'; '.join(ph_reasons)}): incomplete owner_exemption (missing or empty: {', '.join(missing)})")
        else:
            info["placeholder_exempted_by"] = ex["by"].strip()
    elif ex is not None:
        ex_ok, missing = _check_owner_exemption(ex)
        if not ex_ok:
            E(f"owner_exemption requires non-empty 'by', 'date', and 'note' (missing or empty: {', '.join(missing)})")
    c = m["canvas"]
    # canvas
    if c["width"] != c["delivery_width"] * c["supersample"] or c["height"] != c["delivery_height"] * c["supersample"]:
        E(f"canvas {c['width']}x{c['height']} is not delivery {c['delivery_width']}x{c['delivery_height']} times supersample {c['supersample']}")
    if c["delivery_width"] * 16 != c["delivery_height"] * 9:
        E("delivery size must be 9:16")
    cmin = house_standards.get("anime.package.canvas_min_px")
    crec = house_standards.get("anime.package.canvas_recommended_px")
    if not allow_small and (c["width"] < cmin[0] or c["height"] < cmin[1]):
        E(f"canvas {c['width']}x{c['height']} is below the minimum {cmin[0]}x{cmin[1]} (anime.package.canvas_min_px)")
    elif c["width"] < crec[0] and not allow_small:
        W(f"canvas below the recommended {crec[0]}x{crec[1]}: layers will be soft after the downscale")
    # layers
    layers = {}
    for l in m["layers"]:
        if l["id"] in layers:
            E(f"duplicate layer id {l['id']}")
        layers[l["id"]] = l
    ids = set(layers)
    need = list(REQUIRED_IDS)
    for s in REQUIRED_MOUTH_SETS:
        need += [f"mouth.{s}.{v}" for v in CORE_MOUTHS]
    for i in need:
        if i not in ids:
            E(f"missing required layer {i}")
    if not m["animation"].get("no_secondary_hair") and not any(i.startswith("hair.piece_") for i in ids):
        E("missing required layer hair.piece_<name> (at least one, or set animation.no_secondary_hair)")
    # emotions and sets
    for en, e in m["emotions"].items():
        for kind, key in (("mouth", "mouths"), ("eyes", "eyes")):
            pre = f"{kind}.{e[key]}."
            if not any(i.startswith(pre) for i in ids):
                E(f"emotion '{en}' uses {kind} set '{e[key]}' but no layer {pre}* exists")
        if f"brows.{e['brows']}" not in ids:
            E(f"emotion '{en}' uses brows '{e['brows']}' but layer brows.{e['brows']} is missing")
        if (e["mouths"] not in REQUIRED_MOUTH_SETS) and not all(f"mouth.{e['mouths']}.{v}" in ids for v in CORE_MOUTHS):
            E(f"mouth set '{e['mouths']}' (emotion '{en}') must contain all 8 core drawings")
    if m["viseme_map"]["H"] == "l" and "mouth.neutral.l" not in ids:
        E("viseme_map.H is 'l' but mouth.neutral.l is missing (use 'e' or draw it)")
    # per-layer file checks
    pal = [hex_rgb(v) for v in m["palette"].values()]
    ink = hex_rgb(m["palette"]["ink"])
    tol = c["width"] * house_standards.get("anime.package.registration_tol_pct_of_width") / 100.0
    min_opq = house_standards.get("anime.package.min_opaque_pct")
    lw_target, lw_tol = m["line_art"]["ink_width_px"], house_standards.get("anime.package.line_weight_tol_pct")
    pal_min = house_standards.get("anime.package.palette_adherence_pct_min")
    hashes: dict[str, list[str]] = {}
    lw_vals, pal_vals, boxes = {}, {}, {}
    for lid, l in layers.items():
        f = (pkg / l["file"]).resolve()
        if pkg.resolve() not in f.parents:
            E(f"{lid}: file path leaves the package: {l['file']}")
            continue
        if not f.is_file():
            E(f"{lid}: file not found: {l['file']}")
            continue
        try:
            im = Image.open(f)
            im.load()
        except Exception as ex:  # noqa: BLE001
            E(f"{lid}: not a readable PNG ({ex})")
            continue
        if im.format != "PNG":
            E(f"{lid}: {l['file']} is {im.format}, not PNG")
            continue
        if im.mode != "RGBA":
            E(f"{lid}: mode {im.mode}, need RGBA (straight alpha, 8 bit per channel)")
            continue
        prof = im.info.get("icc_profile")
        if prof and not is_srgb(prof):
            E(f"{lid}: embedded colour profile is not sRGB")
        elif not prof and "srgb" not in im.info and "gamma" not in im.info:
            info.setdefault("no_profile", []).append(lid)
        w, h = im.size
        ox, oy = l["offset"]
        if ox < 0 or oy < 0 or ox + w > c["width"] or oy + h > c["height"]:
            E(f"{lid}: {w}x{h} at offset {ox},{oy} does not fit the {c['width']}x{c['height']} canvas")
        a = np.asarray(im)
        opq = float((a[..., 3] > 0).mean() * 100)
        if opq < min_opq:
            E(f"{lid}: fully transparent (or under {min_opq}% opaque)")
            continue
        if (a[..., 3] == 255).all() and l["group"] != "body" and (w, h) == (c["width"], c["height"]):
            E(f"{lid}: no transparency at all; a background is baked in")
        ys, xs = np.nonzero(a[..., 3] > 8)
        boxes[lid] = (ox + xs.min(), oy + ys.min(), ox + xs.max(), oy + ys.max())
        semi = (a[..., 3] > 0) & (a[..., 3] < 128)
        if semi.sum() > 200 and (a[..., :3][semi].max(axis=1) <= a[..., 3][semi] * 1.02).mean() > 0.97 and a[..., :3][semi].max() > 30:
            W(f"{lid}: colours look premultiplied by alpha (export straight alpha)")
        hashes.setdefault(hashlib.sha256(a.tobytes()).hexdigest(), []).append(lid)
        if l["group"] in ("body", "head", "hair", "mouth", "eyes", "brows"):
            lw = ink_stroke_width(a, ink)
            if lw is not None:
                lw_vals[lid] = lw
        pa = palette_adherence(a, pal)
        if pa is not None:
            pal_vals[lid] = pa
    # registration: the swap-group anchor must sit inside every drawing's box (plus tolerance)
    for lid, bx in boxes.items():
        g = layers[lid]["group"]
        if g in SWAP_ANCHOR:
            ax, ay = m["anchors"][SWAP_ANCHOR[g]]
            if not (bx[0] - tol <= ax <= bx[2] + tol and bx[1] - tol <= ay <= bx[3] + tol):
                E(f"{lid}: drawing box {bx} does not contain anchor {SWAP_ANCHOR[g]} {ax},{ay} (tolerance {tol:.0f} px): mis-registered")
    # horizontal centre consistency inside one set (all drawings of a set share the face centre line)
    for g in ("eyes", "brows"):
        cx = [(bx[0] + bx[2]) / 2 for lid, bx in boxes.items() if layers[lid]["group"] == g]
        if len(cx) > 1 and max(cx) - min(cx) > 2 * tol:
            E(f"{g} drawings are not registered to one centre line: x centres span {max(cx) - min(cx):.0f} px")
    # provenance
    recs = {r["id"]: r for r in m["provenance"]["records"]}
    if len(recs) != len(m["provenance"]["records"]):
        E("duplicate provenance record id")
    covered: dict[str, set] = {}
    for r in recs.values():
        for pat in r["applies_to"]:
            hits = [i for i in ids if fnmatch.fnmatchcase(i, pat)]
            if not hits:
                W(f"provenance record {r['id']}: pattern '{pat}' matches no layer")
            covered.setdefault(r["id"], set()).update(hits)
        s = r["source"]
        if s == "ai_generated":
            for k in ("tool", "date", "terms_url", "terms_checked", "prompt_file"):
                if not r.get(k):
                    E(f"provenance {r['id']}: ai_generated needs '{k}'")
            if r.get("credit_required"):
                # retired by the owner decision 2026-12-14 18:40: hidden markers (C2PA, container tags, invisible watermark) replace a visible
                # credit, so the field is ignored here and never needs credit_text. The locked v4final2 character.json still carries it until
                # the re-lock in issue #71 renames it.
                W(f"provenance {r['id']}: credit_required is retired and ignored (hidden provenance markers replace it; rename tracked in #71)")
        elif s in ("human_drawn", "hybrid"):
            if not r.get("artist") or not r.get("date"):
                E(f"provenance {r['id']}: {s} needs 'artist' and 'date'")
        elif s == "third_party_licensed" and not (r.get("terms_url") and r.get("terms_checked")):
            E(f"provenance {r['id']}: third_party_licensed needs terms_url and terms_checked")
        if r.get("prompt_file") and not (pkg / r["prompt_file"]).is_file():
            E(f"provenance {r['id']}: prompt_file {r['prompt_file']} not found")
        for of in r.get("original_files", []):
            if not (pkg / of).is_file():
                E(f"provenance {r['id']}: original file {of} not found (keep the untouched originals)")
        if m["status"] == "approved" and not r["approved_by_owner"]:
            E(f"status is approved but provenance {r['id']} has approved_by_owner false")
    for lid, l in layers.items():
        if l["provenance"] not in recs:
            E(f"{lid}: provenance record '{l['provenance']}' does not exist")
        elif lid not in covered.get(l["provenance"], set()):
            E(f"{lid}: record '{l['provenance']}' does not list this layer in applies_to")
    if m["character"]["likeness"]["real_person"] and not m["character"]["likeness"].get("consent_note"):
        E("likeness.real_person is true: add likeness.consent_note")
    if m.get("owner_decisions", {}).get("live2d_crilipsync_allowed", "pending") != "pending":
        W("owner_decisions.live2d_crilipsync_allowed is no longer pending: confirm the owner's written decision is in the spec")
    # soft checks
    if lw_vals:
        for lid, v in lw_vals.items():
            if abs(v - lw_target) > max(lw_target * lw_tol / 100, 1.5):
                W(f"{lid}: ink stroke about {v:.0f} px, manifest says {lw_target} px (tolerance {lw_tol}%)")
        info["ink_width_px_median_by_layer"] = {k: round(v, 1) for k, v in sorted(lw_vals.items())}
    for lid, v in pal_vals.items():
        if v < pal_min:
            W(f"{lid}: only {v:.0f}% of opaque pixels are near the palette (min {pal_min}%)")
    for hh, group in hashes.items():
        if len(group) > 1:
            W("identical drawings: " + ", ".join(group))
    referenced = {str((pkg / l["file"]).resolve()) for l in layers.values()}
    for p in (pkg / "layers").rglob("*.png") if (pkg / "layers").is_dir() else []:
        if str(p.resolve()) not in referenced:
            W(f"stray file not in the manifest: {p.relative_to(pkg)}")
    if info.get("no_profile"):
        W(f"{len(info['no_profile'])} layers carry no sRGB tag; they are assumed sRGB")
        del info["no_profile"]
    info["layers"] = len(layers)
    info["canvas"] = f"{c['width']}x{c['height']}"
    ok = not errors and not (strict and warns)
    return {"ok": ok, "errors": errors, "warnings": warns, "info": info}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("package")
    ap.add_argument("--strict", action="store_true", help="warnings fail the run")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--allow-small", action="store_true", help="accept a canvas below the house minimum (test fixtures only)")
    ap.add_argument("--allow-fixture", action="store_true", help="accept the synthetic_test_fixture provenance that make_placeholder_package.py writes (test fixtures only; never for a deliverable)")
    ap.add_argument("--for-brand", choices=["automatest", "school", "retro"], help="the brand the request is for; 'retro' is always rejected (anime characters are never retro)")
    a = ap.parse_args(argv)
    p = Path(a.package)
    if not p.is_dir():
        print(f"not a directory: {p}", file=sys.stderr)
        return 2
    r = validate(p, a.strict, a.allow_small, a.for_brand, a.allow_fixture)
    if a.json:
        print(json.dumps(r, indent=2, ensure_ascii=False))
    else:
        for e in r["errors"]:
            print("ERROR  ", e)
        for w in r["warnings"]:
            print("WARNING", w)
        print(("PASS" if r["ok"] else "FAIL") + f": {len(r['errors'])} errors, {len(r['warnings'])} warnings, {r['info'].get('layers', 0)} layers")
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
