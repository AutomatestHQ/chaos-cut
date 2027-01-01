"""Optional private brand overlay resolver for ChaosCut.

Allows ChaosCut to run brand-neutral out of the box (using shared/brand/brand.json)
while seamlessly loading private brand kits, assets, and skills from external brain
repositories when configured via environment variables:

- CHAOSCUT_BRAND_OVERLAY: direct path to a brand overlay directory (or brain root)
- AUTOMATEST_BRAIN_DIR: root of an AutomatestHQ/automatest-brain checkout
- CHAOSCUT_BRAND_OVERLAY_PATH: os.pathsep-separated list of brand overlay directories
  ("<private-brain>/brand/<brand>") or brain checkout roots ("<private-brain>")
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import stat
import unicodedata
from pathlib import Path
from typing import Any, Mapping

from brand_overlay_paths import _safe_contained, expand_overlay_entry, has_symlink_component, overlay_path_entries

REPO_ROOT = Path(__file__).resolve().parents[2]
NEUTRAL_BRAND_JSON = REPO_ROOT / "shared" / "brand" / "brand.json"
BRAND_OVERLAY_SCHEMA_VERSION = "brand-overlay/v1"
BRAND_OVERLAY_V1_SCHEMA_PATH = REPO_ROOT / "shared" / "schemas" / "brand_overlay.v1.schema.json"
MAX_BRAND_JSON_BYTES = 1 * 1024 * 1024
_PLACEHOLDER_SEG_RE = re.compile(r"^<[A-Za-z0-9._-]+>$")
_BRAND_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_HEX6_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_ASPECT_RE = re.compile(r"^[1-9][0-9]*:[1-9][0-9]*$")
_SAFE_REL_PATH_RE = re.compile(r"^(?!/)(?!.*(?:^|/)\.\.?(?:/|$))[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$")

_CALIBER_V21_BANNED_LEGACY_HEX = frozenset(
    {
        "#06080D", "#10141C", "#161C28", "#F2F7FF", "#FF3B4D", "#2F7DFF",
        "#61D4FF", "#1B5FD6", "#0A6FBF", "#0060A8", "#006EC0", "#0162AB",
        "#00E5FF", "#474747", "#484848", "#083344", "#06B6D4", "#0B1220",
        "#07111F", "#102A31", "#00263F", "#AF0505", "#FFB547", "#FFC46B",
        "#7FD8C4", "#4CC2FF", "#8CC8FF", "#7CC4FA", "#F5FDFF", "#DFF5F4",
        "#0EA5E9", "#14B8A6", "#005596",
    }
)
_V1_TOP_KEYS = frozenset(
    {
        "schema", "designSystem", "brandId", "brandName", "shortName", "handle",
        "endorsementScope", "creatorCredit", "seriesBadgeEn", "includeEpisodeNumbers",
        "taglineAr", "end_card", "audioDefaults", "collageLoreTokens",
        "glossaryKvPrefix", "introSourceUrl", "palettes", "colors",
        "fonts", "motion", "videoSpec", "zonesPx", "sources",
        "thumbnail_system_v5", "waveETraceCellContract", "assets",
        "_overlay_source", "_overlay_note",
    }
)
_V1_OPTIONAL_OBJECT_KEYS = (
    "zonesPx",
    "end_card",
    "audioDefaults",
    "collageLoreTokens",
    "glossaryKvPrefix",
    "sources",
    "thumbnail_system_v5",
    "waveETraceCellContract",
)
_V1_PALETTE_REQ = ("canvas", "raised", "ink", "border", "accent")
_V1_PALETTE_KEYS = frozenset(
    {
        "canvas", "raised", "ink", "border", "accent",
        "accentMuted", "semanticSuccess", "semanticWarning", "semanticError",
    }
)
_V1_FONT_KEYS = frozenset({"latinPrimary", "arabicPrimary", "mono", "displayPrimary", "rtl"})
_V1_RTL_KEYS = frozenset({"direction", "fontFamily", "logicalAlignment", "fallbackStack"})
_V1_MOTION_KEYS = frozenset({"curves", "reducedMotionMs", "rtlLogical"})
_V1_CURVE_REQ = ("enter", "exit", "standard")
_V1_SPRING_KEYS = frozenset({"type", "stiffness", "damping", "mass"})
_V1_VIDEO_KEYS = frozenset({"width", "height", "fps", "aspectRatio", "_house"})
_V1_ASSET_KEYS = frozenset({"logosDir", "charactersDir", "skillsDir", "cardsDir"})
_HTTP_URL_RE = re.compile(r"^https?://[^/\s?#@\x00-\x1f\x7f-\x9f]+(?:[/?#][^\s\x00-\x1f\x7f-\x9f]*)?$")


class BrandOverlaySchemaError(ValueError):
    """Raised when an external brand overlay fails brand-overlay/v1 schema validation."""


def _is_finite_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _is_pos_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val > 0


def _validate_motion_curve(name: str, val: Any, errors: list[str]) -> None:
    if isinstance(val, list):
        if len(val) != 4 or not all(_is_finite_num(x) for x in val):
            errors.append(f"motion.curves.{name}: cubic-bezier array must contain 4 finite numbers")
            return
        if not (0.0 <= float(val[0]) <= 1.0 and 0.0 <= float(val[2]) <= 1.0):
            errors.append(f"motion.curves.{name}: cubic-bezier x1/x2 must lie within [0, 1]")
        return
    if isinstance(val, Mapping):
        extra = sorted(set(val) - _V1_SPRING_KEYS)
        if extra:
            errors.append(f"motion.curves.{name}: unknown spring field(s): {extra}")
        if val.get("type") != "spring":
            errors.append(f"motion.curves.{name}.type must be 'spring'")
        for k in ("stiffness", "damping", "mass"):
            if not _is_finite_num(val.get(k)) or float(val[k]) <= 0.0:
                errors.append(f"motion.curves.{name}.{k} must be a positive finite number")
        return
    errors.append(f"motion.curves.{name}: must be a 4-number cubic-bezier array or spring object")


def load_brand_overlay_v1_schema(schema_path: Path = BRAND_OVERLAY_V1_SCHEMA_PATH) -> dict[str, Any]:
    """Load the canonical brand-overlay/v1 JSON Schema document safely."""
    doc = _safe_read_json_file(schema_path)
    if not isinstance(doc, dict):
        raise BrandOverlaySchemaError(f"brand-overlay/v1 schema root must be an object: {schema_path}")
    return doc


def validate_brand_overlay_v1(data: Any, *, require_caliber_v21: bool = False) -> list[str]:
    """Validate a brand overlay payload against shared/schemas/brand_overlay.v1.schema.json (pure stdlib)."""
    if not isinstance(data, Mapping):
        return ["brand overlay root must be a JSON object"]

    errors: list[str] = []
    extra_top = sorted(set(data) - _V1_TOP_KEYS)
    if extra_top:
        errors.append(f"unknown top-level property(ies): {extra_top}")

    if data.get("schema") != BRAND_OVERLAY_SCHEMA_VERSION:
        errors.append(f"schema must equal {BRAND_OVERLAY_SCHEMA_VERSION!r}, got {data.get('schema')!r}")

    design_sys = data.get("designSystem") if "designSystem" in data else None
    if "designSystem" in data and design_sys not in ("caliber-v2.1", "custom"):
        errors.append(f"designSystem must be 'caliber-v2.1' or 'custom', got {design_sys!r}")
    enforce_caliber = require_caliber_v21 or design_sys == "caliber-v2.1"

    bid = data.get("brandId")
    if not isinstance(bid, str) or not _BRAND_ID_RE.fullmatch(bid):
        errors.append(f"brandId must match ^[a-z0-9][a-z0-9_-]{{0,63}}$, got {bid!r}")

    bname = data.get("brandName")
    if not isinstance(bname, str) or not bname.strip() or len(bname) > 120:
        errors.append(f"brandName must be a non-empty string (<= 120 chars), got {bname!r}")

    for opt_str, max_len in (
        ("shortName", 32),
        ("handle", 64),
        ("endorsementScope", 64),
        ("creatorCredit", 120),
        ("seriesBadgeEn", 64),
        ("taglineAr", 240),
    ):
        if opt_str in data:
            v = data[opt_str]
            if not isinstance(v, str) or (opt_str in ("shortName", "handle", "endorsementScope") and not v.strip()) or len(v) > max_len:
                errors.append(f"{opt_str} invalid: {v!r}")
    if "introSourceUrl" in data:
        url_v = data["introSourceUrl"]
        if (
            not isinstance(url_v, str)
            or len(url_v) > 512
            or not _HTTP_URL_RE.fullmatch(url_v)
            or any(unicodedata.category(ch) == "Cf" for ch in url_v)
        ):
            errors.append(f"introSourceUrl must be an http(s) URL (<= 512 chars), got {url_v!r}")
    if "includeEpisodeNumbers" in data and not isinstance(data["includeEpisodeNumbers"], bool):
        errors.append("includeEpisodeNumbers must be a boolean")
    for obj_key in _V1_OPTIONAL_OBJECT_KEYS:
        if obj_key in data and not isinstance(data[obj_key], Mapping):
            errors.append(f"{obj_key} must be an object")
    for meta_key in ("_overlay_source", "_overlay_note"):
        if meta_key in data and not isinstance(data[meta_key], str):
            errors.append(f"{meta_key} must be a string")

    has_palettes = "palettes" in data
    has_colors = "colors" in data
    if enforce_caliber or has_palettes:
        palettes = data.get("palettes")
        if not isinstance(palettes, Mapping):
            errors.append("palettes must be an object with 'light' and 'dark' themes")
        else:
            extra_pal = sorted(set(palettes) - {"light", "dark"})
            if extra_pal:
                errors.append(f"palettes has unknown theme(s): {extra_pal}")
            for theme in ("light", "dark"):
                tp = palettes.get(theme)
                if not isinstance(tp, Mapping):
                    errors.append(f"palettes.{theme} must be an object")
                    continue
                extra_tok = sorted(set(tp) - _V1_PALETTE_KEYS)
                if extra_tok:
                    errors.append(f"palettes.{theme} has unknown token(s): {extra_tok}")
                for req_tok in _V1_PALETTE_REQ:
                    if req_tok not in tp:
                        errors.append(f"palettes.{theme}.{req_tok} is required")
                for tk, tv in tp.items():
                    if not isinstance(tv, str) or not _HEX6_RE.fullmatch(tv):
                        errors.append(f"palettes.{theme}.{tk} must be #RRGGBB hex, got {tv!r}")
                    elif enforce_caliber and tv.upper() in _CALIBER_V21_BANNED_LEGACY_HEX:
                        errors.append(f"palettes.{theme}.{tk} uses banned legacy hex {tv.upper()}")
                if enforce_caliber and theme == "dark":
                    if isinstance(tp.get("canvas"), str) and tp["canvas"].upper() != "#0F172A":
                        errors.append(
                            f"palettes.dark.canvas must be Obsidian-First #0F172A for caliber-v2.1, got {tp.get('canvas')!r}"
                        )
                    if isinstance(tp.get("border"), str) and tp["border"].upper() != "#64748B":
                        errors.append(
                            f"palettes.dark.border must be WCAG 2.2 SC 1.4.11 #64748B for caliber-v2.1, got {tp.get('border')!r}"
                        )
    elif not has_colors:
        errors.append("palettes must be an object with 'light' and 'dark' themes (or provide colors)")

    if has_colors:
        colors = data.get("colors")
        if not isinstance(colors, Mapping) or not colors:
            errors.append("colors must be a non-empty object of #RRGGBB hex tokens")
        else:
            for ck, cv in colors.items():
                if not isinstance(ck, str) or not ck.strip():
                    errors.append(f"colors contains invalid token name: {ck!r}")
                    continue
                if not isinstance(cv, str) or not _HEX6_RE.fullmatch(cv):
                    errors.append(f"colors.{ck} must be #RRGGBB hex, got {cv!r}")
                elif enforce_caliber and cv.upper() in _CALIBER_V21_BANNED_LEGACY_HEX:
                    errors.append(f"colors.{ck} uses banned legacy hex {cv.upper()}")

    fonts = data.get("fonts")
    if not isinstance(fonts, Mapping) or not fonts:
        errors.append("fonts must be a non-empty object")
    else:
        if enforce_caliber:
            extra_f = sorted(set(fonts) - _V1_FONT_KEYS)
            if extra_f:
                errors.append(f"fonts has unknown key(s): {extra_f}")
            for fk in ("latinPrimary", "arabicPrimary", "mono"):
                fv = fonts.get(fk)
                if not isinstance(fv, str) or not fv.strip():
                    errors.append(f"fonts.{fk} must be a non-empty string")
            if "displayPrimary" in fonts and (not isinstance(fonts["displayPrimary"], str) or not fonts["displayPrimary"].strip()):
                errors.append("fonts.displayPrimary must be a non-empty string")
        else:
            for fk, fv in fonts.items():
                if fk == "rtl":
                    continue
                if not isinstance(fk, str) or not fk.strip():
                    errors.append(f"fonts contains invalid key: {fk!r}")
                elif not isinstance(fv, str) or not fv.strip():
                    errors.append(f"fonts.{fk} must be a non-empty string")
        if enforce_caliber or "rtl" in fonts:
            rtl = fonts.get("rtl")
            if not isinstance(rtl, Mapping):
                errors.append("fonts.rtl must be an object")
            else:
                extra_rtl = sorted(set(rtl) - _V1_RTL_KEYS)
                if extra_rtl:
                    errors.append(f"fonts.rtl has unknown key(s): {extra_rtl}")
                if rtl.get("direction") != "rtl":
                    errors.append(f"fonts.rtl.direction must be 'rtl', got {rtl.get('direction')!r}")
                if not isinstance(rtl.get("fontFamily"), str) or not rtl["fontFamily"].strip():
                    errors.append("fonts.rtl.fontFamily must be a non-empty string")
                if rtl.get("logicalAlignment") != "start":
                    errors.append(f"fonts.rtl.logicalAlignment must be 'start', got {rtl.get('logicalAlignment')!r}")
                if "fallbackStack" in rtl:
                    fs = rtl["fallbackStack"]
                    if not isinstance(fs, list) or not all(isinstance(x, str) and x.strip() for x in fs):
                        errors.append("fonts.rtl.fallbackStack must be a list of non-empty strings")

    if enforce_caliber or "motion" in data:
        motion = data.get("motion")
        if not isinstance(motion, Mapping):
            errors.append("motion must be an object")
        else:
            extra_m = sorted(set(motion) - _V1_MOTION_KEYS)
            if extra_m:
                errors.append(f"motion has unknown key(s): {extra_m}")
            if motion.get("reducedMotionMs") != 0 or isinstance(motion.get("reducedMotionMs"), bool):
                errors.append(f"motion.reducedMotionMs must be 0, got {motion.get('reducedMotionMs')!r}")
            if motion.get("rtlLogical") is not True:
                errors.append(f"motion.rtlLogical must be true, got {motion.get('rtlLogical')!r}")
            curves = motion.get("curves")
            if not isinstance(curves, Mapping):
                errors.append("motion.curves must be an object")
            else:
                for req_c in _V1_CURVE_REQ:
                    if req_c not in curves:
                        errors.append(f"motion.curves.{req_c} is required")
                for ck, cv in curves.items():
                    if not isinstance(ck, str) or not ck.strip():
                        errors.append(f"motion.curves contains invalid curve name: {ck!r}")
                        continue
                    _validate_motion_curve(ck, cv, errors)

    if "videoSpec" in data:
        vs = data["videoSpec"]
        if not isinstance(vs, Mapping):
            errors.append("videoSpec must be an object")
        else:
            extra_vs = sorted(set(vs) - _V1_VIDEO_KEYS)
            if extra_vs:
                errors.append(f"videoSpec has unknown key(s): {extra_vs}")
            for dim in ("width", "height"):
                if not _is_pos_int(vs.get(dim)) or int(vs[dim]) < 120:
                    errors.append(f"videoSpec.{dim} must be an integer >= 120")
            if not _is_pos_int(vs.get("fps")) or not (1 <= int(vs["fps"]) <= 120):
                errors.append("videoSpec.fps must be an integer in [1, 120]")
            ar = vs.get("aspectRatio")
            if not isinstance(ar, str) or not _ASPECT_RE.fullmatch(ar):
                errors.append(f"videoSpec.aspectRatio must match N:M, got {ar!r}")
            if "_house" in vs and not isinstance(vs["_house"], str):
                errors.append("videoSpec._house must be a string")

    if "assets" in data:
        assets = data["assets"]
        if not isinstance(assets, Mapping):
            errors.append("assets must be an object")
        else:
            extra_a = sorted(set(assets) - _V1_ASSET_KEYS)
            if extra_a:
                errors.append(f"assets has unknown key(s): {extra_a}")
            for ak, av in assets.items():
                if not isinstance(av, str) or not _SAFE_REL_PATH_RE.fullmatch(av):
                    errors.append(f"assets.{ak} must be a safe relative path, got {av!r}")

    return errors

_AUTOMATEST_BRAIN = ("AUTOMATEST_BRAIN_DIR", Path("brand") / "automatest")

# brand ids that name the same brand
_BRAND_ALIASES = {"omg": "retro", "retro": "retro", "automatest": "automatest"}


def _norm_brand(value: str) -> str:
    v = value.strip().lower()
    return _BRAND_ALIASES.get(v, v)


def _safe_read_json_file(path: Path, max_bytes: int = MAX_BRAND_JSON_BYTES) -> Any:
    """Read a regular UTF-8 JSON file without following symlinks or exceeding max_bytes."""
    if path.is_symlink():
        raise OSError(f"Refusing symlink JSON path: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"Refusing non-regular JSON path: {path}")
        if st.st_size > max_bytes:
            raise ValueError(f"JSON file exceeds {max_bytes} B cap: {path}")
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as fh:
        raw = fh.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"JSON file exceeds {max_bytes} B cap: {path}")
    return json.loads(raw.decode("utf-8"))


def overlay_brand_names(overlay: Path) -> set[str]:
    """Brand names an overlay directory identifies itself with (folder name and kit ids)."""
    names = {_norm_brand(overlay.name)}
    for filename in ("brand-kit.json", "brand.json"):
        f = overlay / filename
        if f.is_symlink() or not f.is_file():
            continue
        try:
            data = _safe_read_json_file(f)
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(data, dict):
            continue
        for key in ("brandId", "brand_id", "id", "shortName"):
            if isinstance(data.get(key), str):
                names.add(_norm_brand(data[key]))
        brand = data.get("brand")
        if isinstance(brand, dict) and isinstance(brand.get("id"), str):
            names.add(_norm_brand(brand["id"]))
        elif isinstance(brand, str):
            names.add(_norm_brand(brand))
    return names


def resolve_overlay_dir(brand_id: str | None = None) -> Path | None:
    """Return the active private brand overlay directory, or None for neutral mode."""
    explicit = os.environ.get("CHAOSCUT_BRAND_OVERLAY", "").strip()
    if explicit:
        expanded = expand_overlay_entry(Path(explicit))
        if expanded:
            if brand_id:
                want = _norm_brand(brand_id)
                for cand in expanded:
                    if want in overlay_brand_names(cand):
                        return cand
                return None
            return expanded[0]

    entries = overlay_path_entries()
    if brand_id:
        key = brand_id.strip().lower()
        if key == "automatest":
            env_var, subpath = _AUTOMATEST_BRAIN
            root = os.environ.get(env_var, "").strip()
            if root:
                raw_p = Path(root).expanduser()
                brand_dir = raw_p / "brand"
                target_p = raw_p / subpath
                if ".." not in raw_p.parts and not has_symlink_component(raw_p) and not brand_dir.is_symlink() and not target_p.is_symlink():
                    candidate = target_p.resolve()
                    if candidate.is_dir():
                        return candidate
        want = _norm_brand(key)
        for entry in entries:
            if want in overlay_brand_names(entry):
                return entry
        return None

    root = os.environ.get(_AUTOMATEST_BRAIN[0], "").strip()
    if root:
        raw_p = Path(root).expanduser()
        brand_dir = raw_p / "brand"
        target_p = raw_p / _AUTOMATEST_BRAIN[1]
        if ".." not in raw_p.parts and not has_symlink_component(raw_p) and not brand_dir.is_symlink() and not target_p.is_symlink():
            candidate = target_p.resolve()
            if candidate.is_dir():
                return candidate
    return entries[0] if entries else None


def is_overlay_active(brand_id: str | None = None) -> bool:
    """Return True when a private brand overlay directory is available."""
    return resolve_overlay_dir(brand_id) is not None


def load_brand_kit(brand_id: str | None = None, *, strict_schema: bool = False) -> dict[str, Any]:
    """Load the brand kit JSON from the active overlay, falling back to neutral defaults.

    When an external overlay declares a `schema` field or when `strict_schema=True`
    (or `CHAOSCUT_BRAND_OVERLAY_STRICT=1`), enforces `shared/schemas/brand_overlay.v1.schema.json`
    fail-closed via `BrandOverlaySchemaError`. When no external overlay is mounted, falls back
    cleanly to neutral `shared/brand/brand.json` (`Example Studio`).
    """
    enforce_strict = strict_schema or os.environ.get("CHAOSCUT_BRAND_OVERLAY_STRICT", "").strip() == "1"
    overlay = resolve_overlay_dir(brand_id)
    if overlay is not None:
        for filename in ("brand-kit.json", "brand.json"):
            candidate = overlay / filename
            if candidate.is_file() and not candidate.is_symlink():
                data = _safe_read_json_file(candidate)
                if not isinstance(data, dict):
                    raise BrandOverlaySchemaError(f"Brand kit root must be an object: {candidate}")
                if enforce_strict or "schema" in data:
                    errs = validate_brand_overlay_v1(data)
                    if errs:
                        raise BrandOverlaySchemaError(
                            f"Invalid brand-overlay/v1 contract ({candidate}): " + "; ".join(errs)
                        )
                data["_overlay_source"] = str(candidate)
                return data
        if enforce_strict:
            raise BrandOverlaySchemaError(f"Active overlay directory missing brand-kit.json/brand.json: {overlay}")
    data = _safe_read_json_file(NEUTRAL_BRAND_JSON)
    if not isinstance(data, dict):
        raise ValueError(f"Neutral brand config must be an object: {NEUTRAL_BRAND_JSON}")
    data["_overlay_source"] = "neutral-default"
    return data


def resolve_asset(rel_path: str, brand_id: str | None = None) -> Path | None:
    """Resolve an asset path from the active overlay first, then the public repo."""
    overlay = resolve_overlay_dir(brand_id)
    if overlay is not None:
        try:
            candidate = _safe_contained(overlay, rel_path)
        except ValueError:
            return None
        if candidate.exists():
            return candidate
    try:
        fallback = _safe_contained(REPO_ROOT, rel_path)
    except ValueError:
        return None
    return fallback if fallback.exists() else None


def discover_sibling_overlays(repo_root: Path | None = None) -> list[Path]:
    """Advisory discovery of local sibling brain checkouts (never auto-activated)."""
    base = (Path(repo_root) if repo_root is not None else REPO_ROOT).resolve()
    parent = base.parent
    if not parent.is_dir():
        return []
    found: list[Path] = []
    for sib in sorted(parent.iterdir()):
        if not sib.is_dir() or sib.is_symlink() or sib.resolve() == base:
            continue
        brand_dir = sib / "brand"
        if not brand_dir.is_dir() or brand_dir.is_symlink():
            continue
        for cand in expand_overlay_entry(sib):
            if ((cand / "brand-kit.json").is_file() or (cand / "brand.json").is_file()) and cand not in found:
                found.append(cand)
    return found


def overlay_status(brand_id: str | None = None, repo_root: Path | None = None) -> dict[str, Any]:
    """Return a diagnostic snapshot of active overlay resolution vs neutral public mode."""
    active_dir = resolve_overlay_dir(brand_id)
    kit = load_brand_kit(brand_id)
    brand_label = (
        kit.get("brandName")
        or (kit.get("brand", {}).get("name") if isinstance(kit.get("brand"), dict) else None)
        or "Example Studio"
    )
    configured = [str(p) for p in overlay_path_entries()]
    ab_root = os.environ.get(_AUTOMATEST_BRAIN[0], "").strip()
    if ab_root:
        raw_ab = Path(ab_root).expanduser()
        if ".." not in raw_ab.parts and not has_symlink_component(raw_ab) and not (raw_ab / "brand").is_symlink() and not (raw_ab / _AUTOMATEST_BRAIN[1]).is_symlink():
            ab_cand = (raw_ab / _AUTOMATEST_BRAIN[1]).resolve()
            if ab_cand.is_dir() and str(ab_cand) not in configured:
                configured.insert(0, str(ab_cand))
    siblings = [str(p) for p in discover_sibling_overlays(repo_root)]
    hint = ""
    if active_dir is None and siblings:
        hint = f"export CHAOSCUT_BRAND_OVERLAY_PATH={os.pathsep.join(siblings)}"
    return {
        "active": active_dir is not None,
        "mode": "private-overlay" if active_dir is not None else "neutral-default",
        "requested_brand": brand_id,
        "overlay_dir": str(active_dir) if active_dir is not None else None,
        "overlay_source": kit.get("_overlay_source", "neutral-default"),
        "brand_name": brand_label,
        "configured_overlays": configured,
        "sibling_candidates": siblings,
        "suggested_export": hint,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Inspect ChaosCut brand overlay resolution")
    ap.add_argument("--status", action="store_true", help="Print JSON overlay status")
    ap.add_argument("--brand", type=str, default=None, help="Optional brand id (e.g. automatest, retro)")
    ap.add_argument("--resolve", type=str, default=None, help="Resolve a relative asset or legacy skill/card path")
    ap.add_argument("--validate", type=Path, default=None, help="Validate a brand-overlay/v1 JSON file fail-closed")
    ap.add_argument("--require-caliber-v21", action="store_true", help="Enforce Caliber v2.1 palette invariants with --validate")
    ap.add_argument("--verify-links", action="store_true", help="Verify local relative links and chaos:// URIs across SKILL.md files")
    args = ap.parse_args(argv)
    if args.validate is not None:
        try:
            payload = _safe_read_json_file(args.validate)
        except (OSError, ValueError) as exc:
            print(json.dumps({"ok": False, "schema": BRAND_OVERLAY_SCHEMA_VERSION, "errors": [str(exc)]}, indent=2))
            return 1
        errs = validate_brand_overlay_v1(payload, require_caliber_v21=args.require_caliber_v21)
        print(
            json.dumps(
                {
                    "ok": len(errs) == 0,
                    "schema": BRAND_OVERLAY_SCHEMA_VERSION,
                    "path": str(args.validate),
                    "errors": errs,
                },
                indent=2,
            )
        )
        return 0 if not errs else 1
    if args.verify_links:
        rep = verify_skill_links()
        print(json.dumps(rep, indent=2))
        return 0 if rep["counts"]["BROKEN"] == 0 else 1
    if args.resolve:
        hit = resolve_asset(args.resolve, args.brand)
        if hit is None:
            import brand_overlay_paths

            try:
                cand = brand_overlay_paths.legacy_path(args.resolve)
            except ValueError:
                return 1
            if cand.exists():
                hit = cand
        if hit is not None:
            print(hit)
            return 0
        return 1
    print(json.dumps(overlay_status(args.brand), indent=2))
    return 0


def resolve_chaos_uri(uri: str, repo_root: Path | str | None = None) -> dict[str, str | None]:
    """Resolve logical chaos://<repo-id>/<path> URIs for ChaosCut and brand overlays."""
    import re as _re

    root = Path(repo_root).resolve() if repo_root is not None else Path(__file__).resolve().parents[2]
    if not isinstance(uri, str) or not uri.startswith("chaos://"):
        return {"uri": str(uri), "status": "BROKEN", "path": None, "reason": "invalid_scheme"}
    rest = uri[len("chaos://") :]
    if "/" not in rest:
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "missing_path"}
    repo_id, rel_path = rest.split("/", 1)
    rel_clean = rel_path.split("#", 1)[0].strip()
    if not repo_id or not rel_clean:
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "empty_segment"}
    if repo_id in (".", "..") or not _re.fullmatch(r"[A-Za-z0-9._-]+", repo_id):
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "invalid_repo_id"}
    if "\\" in rel_clean or rel_clean.startswith("/") or ".." in Path(rel_clean).parts:
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "path_traversal"}

    if repo_id == "chaos-cut":
        target = (root / rel_clean).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            return {"uri": uri, "status": "BROKEN", "path": None, "reason": "escapes_root"}
        if target.exists():
            return {"uri": uri, "status": "RESOLVED", "path": str(target)}
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "missing_target"}

    if repo_id == "brand-overlay":
        ov_root = resolve_overlay_dir()
        if ov_root is None:
            legacy_env = os.environ.get("CHAOS_BRAND_OVERLAY", "").strip()
            if legacy_env:
                raw_ov = Path(legacy_env).expanduser()
                if ".." in raw_ov.parts or has_symlink_component(raw_ov):
                    return {"uri": uri, "status": "BROKEN", "path": None, "reason": "symlink_overlay"}
                cand_ov = raw_ov.resolve()
                if cand_ov.is_dir():
                    ov_root = cand_ov
        if ov_root is not None:
            if has_symlink_component(ov_root):
                return {"uri": uri, "status": "BROKEN", "path": None, "reason": "symlink_overlay"}
            ov_root = ov_root.resolve()
            if "<" in rel_clean or ">" in rel_clean:
                if any(ord(ch) < 32 or ord(ch) == 127 for ch in rel_clean):
                    return {"uri": uri, "status": "BROKEN", "path": None, "reason": "control_char"}
                parts = [seg for seg in rel_clean.split("/") if seg != ""]
                if not parts or any(seg in (".", "..") for seg in parts):
                    return {"uri": uri, "status": "BROKEN", "path": None, "reason": "invalid_placeholder_path"}
                prefix_parts: list[str] = []
                in_placeholders = False
                for seg in parts:
                    if "<" in seg or ">" in seg:
                        if not _PLACEHOLDER_SEG_RE.fullmatch(seg) or seg[1:-1] in (".", ".."):
                            return {"uri": uri, "status": "BROKEN", "path": None, "reason": "invalid_placeholder_segment"}
                        in_placeholders = True
                    elif not in_placeholders:
                        prefix_parts.append(seg)
                cur = ov_root
                for seg in prefix_parts:
                    cur = cur / seg
                    if cur.is_symlink():
                        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "symlink_prefix"}
                try:
                    cur.resolve(strict=False).relative_to(ov_root)
                except ValueError:
                    return {"uri": uri, "status": "BROKEN", "path": None, "reason": "escapes_overlay"}
                if ov_root.exists():
                    return {"uri": uri, "status": "RESOLVED", "path": str(ov_root)}
                return {"uri": uri, "status": "OPTIONAL_ABSENT", "path": None}
            cand = (ov_root / rel_clean).resolve()
            try:
                cand.relative_to(ov_root)
            except ValueError:
                return {"uri": uri, "status": "BROKEN", "path": None, "reason": "escapes_overlay"}
            if cand.exists():
                return {"uri": uri, "status": "RESOLVED", "path": str(cand)}
        return {"uri": uri, "status": "OPTIONAL_ABSENT", "path": None}

    sib_root = (root.parent / repo_id).resolve()
    try:
        sib_root.relative_to(root.parent.resolve())
    except ValueError:
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "escapes_workspace"}
    sib = (sib_root / rel_clean).resolve()
    try:
        sib.relative_to(sib_root)
    except ValueError:
        return {"uri": uri, "status": "BROKEN", "path": None, "reason": "escapes_sibling"}
    if sib.exists():
        return {"uri": uri, "status": "RESOLVED", "path": str(sib)}
    return {"uri": uri, "status": "OPTIONAL_ABSENT", "path": None}


def verify_skill_links(repo_root: Path | str | None = None) -> dict[str, object]:
    """Scan all SKILL.md files and verify local relative links and chaos:// URIs."""
    import re as _re

    root = Path(repo_root).resolve() if repo_root is not None else Path(__file__).resolve().parents[2]
    skill_files = [root / "SKILL.md"] + sorted((root / "skills").glob("*/SKILL.md"))
    counts = {"RESOLVED": 0, "OPTIONAL_ABSENT": 0, "BROKEN": 0}
    broken_details: list[str] = []
    link_re = _re.compile(r"\[[^\]]+\]\(([^)\s]+)\)")
    for sf in skill_files:
        if not sf.exists():
            continue
        text = sf.read_text(encoding="utf-8")
        stripped = _re.sub(r"```.*?```", "", text, flags=_re.S)
        for m in link_re.finditer(stripped):
            raw_t = m.group(1).strip()
            t = raw_t.split("#", 1)[0].strip()
            if not t or t.startswith(("http://", "https://", "mailto:")):
                continue
            if t.startswith("chaos://"):
                res = resolve_chaos_uri(t, repo_root=root)
                st = str(res["status"])
                counts[st] = counts.get(st, 0) + 1
                if st == "BROKEN":
                    broken_details.append(f"{sf.relative_to(root)} -> {raw_t}")
            else:
                cand = (sf.parent / t).resolve()
                try:
                    cand.relative_to(root)
                    in_root = True
                except ValueError:
                    in_root = False
                if in_root and cand.exists():
                    counts["RESOLVED"] += 1
                else:
                    counts["BROKEN"] += 1
                    broken_details.append(f"{sf.relative_to(root)} -> {raw_t}")
    return {"counts": counts, "broken": broken_details}


if __name__ == "__main__":
    raise SystemExit(main())
