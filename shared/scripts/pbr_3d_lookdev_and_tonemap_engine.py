# SPDX-License-Identifier: Apache-2.0
"""Studio 3D B-roll & Remotion Three.js r188 12-primitive PBR look-dev compiler."""
from __future__ import annotations

import html
import math
import re
import unicodedata
from typing import Any, Mapping

PBR_PRIMITIVES: tuple[str, ...] = (
    "procedural_noise",
    "normal_mapping",
    "roughness_mapping",
    "ambient_occlusion",
    "soft_directional_shadows",
    "subsurface_scattering",
    "planar_reflections",
    "water_caustics",
    "fresnel_effect",
    "volumetric_fog",
    "emissive_bloom",
    "aces_and_agx_tone_mapping",
)

LINEAR_MAPS: frozenset[str] = frozenset({"normalMap", "roughnessMap", "aoMap", "metalnessMap", "ormMap"})
SRGB_MAPS: frozenset[str] = frozenset({"map", "emissiveMap"})
BLOCKED_LICENSES: tuple[str, ...] = (
    "GPL",
    "LGPL",
    "AGPL",
    "CC-BY-SA",
    "CC-BY-NC",
    "BLENDER_DERIVATIVE_PROVENANCE_TAINT",
    "UE_CUSTOM_EULA",
)
TONE_MAPPERS: frozenset[str] = frozenset({"AgX", "ACESFilmic", "KhronosPBRNeutral"})
MOBILE_MIN_ROUGHNESS = 0.045
MAX_WCAG_BLOOM_HZ = 3.0
MAX_MOBILE_PLANAR = 1

_MAP_ALIASES: dict[str, str] = {
    "normalmap": "normalMap",
    "normal": "normalMap",
    "normaltexture": "normalMap",
    "roughnessmap": "roughnessMap",
    "roughness": "roughnessMap",
    "aomap": "aoMap",
    "ao": "aoMap",
    "occlusion": "aoMap",
    "occlusiontexture": "aoMap",
    "metalnessmap": "metalnessMap",
    "metalness": "metalnessMap",
    "metallic": "metalnessMap",
    "orm": "ormMap",
    "ormmap": "ormMap",
    "metallicroughnesstexture": "ormMap",
    "map": "map",
    "albedo": "map",
    "basecolor": "map",
    "basecolortexture": "map",
    "emissivemap": "emissiveMap",
    "emissive": "emissiveMap",
    "emissivetexture": "emissiveMap",
}
_HY = str.maketrans({
    "\u2010": "-",
    "\u2011": "-",
    "\u2012": "-",
    "\u2013": "-",
    "\u2014": "-",
    "\u2015": "-",
    "\u2212": "-",
})
_SEP_RUN_RE = re.compile(r"[-_.\s/]+")
_BAD_SPDX_RE = re.compile(
    r"(?:^|[^A-Z0-9])(?:"
    r"(?:L?GPL|AGPL)(?:V?\d+)?(?:$|[^A-Z0-9])"
    r"|CC-BY-(?:\d+-|ND-)*(?:NC(?:SA|ND)?|SA)(?:$|\d|[^A-Z0-9])"
    r"|BLENDER-(?:DERIVATIVE-|PROVENANCE-)*TAINT(?:$|[^A-Z0-9])"
    r"|UE-CUSTOM-EULA(?:$|[^A-Z0-9])"
    r"|MATERIAL-?MAKER-ORG(?:$|[^A-Z0-9])"
    r")"
)


def _has_ctrl(value: str) -> bool:
    return any(unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") for ch in value)


def _strip_ctrl(value: str) -> str:
    return "".join(ch for ch in value if unicodedata.category(ch) not in ("Cc", "Cf", "Zl", "Zp"))


def _norm_str(value: Any, err: str) -> str:
    if not isinstance(value, str) or _has_ctrl(value):
        raise ValueError(err)
    clean = unicodedata.normalize("NFKC", value).translate(_HY).strip()
    if not clean:
        raise ValueError(err)
    return clean


def _finite(value: Any, err: str) -> float:
    if type(value) not in (int, float):
        raise ValueError(err)
    try:
        num = float(value)
    except OverflowError as exc:
        raise ValueError(err) from exc
    if not math.isfinite(num):
        raise ValueError(err)
    return 0.0 if num == 0.0 else num


def _check_spdx(raw: Any) -> str:
    clean = _norm_str(raw, "SPDX_LICENSE_REQUIRED")
    sep_norm = _SEP_RUN_RE.sub("-", clean.upper())
    if _BAD_SPDX_RE.search(sep_norm):
        raise ValueError(f"SPDX_FIREWALL_BLOCKED:{clean}")
    if not clean.isascii():
        raise ValueError("SPDX_LICENSE_INVALID")
    return clean


def _bool_field(spec: Mapping[str, Any], key: str, default: bool, err: str) -> bool:
    if key not in spec:
        return default
    val = spec[key]
    if not isinstance(val, bool):
        raise ValueError(err)
    return val


def verify_material_colorspaces(map_colorspaces: Mapping[str, str]) -> dict[str, str]:
    """Enforce linear NoColorSpace on ORM/normal maps and SRGBColorSpace on albedo/emissive."""
    if not isinstance(map_colorspaces, Mapping):
        raise ValueError("INVALID_MAP_COLORSPACES")
    verified: dict[str, str] = {}
    seen_canonical: set[str] = set()
    for map_name, cs in map_colorspaces.items():
        name_clean = _norm_str(map_name, "INVALID_MAP_NAME")
        cs_clean = _norm_str(cs, f"INVALID_MAP_COLORSPACE:{name_clean}")
        canonical = _MAP_ALIASES.get(name_clean.lower().replace("_", "").replace("-", ""), name_clean)
        if canonical in seen_canonical:
            raise ValueError(f"DUPLICATE_MAP_COLORSPACE:{name_clean}")
        seen_canonical.add(canonical)
        if canonical in LINEAR_MAPS and cs_clean != "NoColorSpace":
            raise ValueError(f"INVALID_LINEAR_MAP_COLORSPACE:{name_clean}:{cs_clean}")
        if canonical in SRGB_MAPS and cs_clean != "SRGBColorSpace":
            raise ValueError(f"INVALID_SRGB_MAP_COLORSPACE:{name_clean}:{cs_clean}")
        verified[name_clean] = cs_clean
    return verified


def compile_threejs_lookdev_config(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Compile a validated Three.js r188 12-primitive PBR look-dev configuration."""
    if not isinstance(spec, Mapping):
        raise ValueError("INVALID_SPEC")
    spdx = _check_spdx(spec["spdx_license"] if "spdx_license" in spec else "Apache-2.0")
    tone_mapper = (
        "AgX"
        if "tone_mapper" not in spec
        else _norm_str(spec["tone_mapper"], "UNSUPPORTED_TONE_MAPPER")
    )
    if tone_mapper not in TONE_MAPPERS:
        raise ValueError(f"UNSUPPORTED_TONE_MAPPER:{tone_mapper}")
    bloom_hz = _finite(spec.get("bloom_pulse_hz", 0.0), "INVALID_BLOOM_HZ")
    if bloom_hz < 0.0:
        raise ValueError(f"INVALID_BLOOM_HZ:{bloom_hz}")
    if bloom_hz > MAX_WCAG_BLOOM_HZ:
        raise ValueError(f"WCAG_BLOOM_EXCEEDED:{bloom_hz}")
    is_mobile = _bool_field(spec, "mobile_budget", False, "INVALID_MOBILE_BUDGET")
    planar_raw = spec.get("planar_reflections", 0)
    if type(planar_raw) is not int:
        raise ValueError("INVALID_PLANAR_REFLECTIONS")
    if planar_raw < 0:
        raise ValueError("PLANAR_REFLECTION_NEGATIVE")
    if is_mobile and planar_raw > MAX_MOBILE_PLANAR:
        raise ValueError(f"PLANAR_REFLECTION_BUDGET_EXCEEDED:{planar_raw}")
    roughness = _finite(spec.get("roughness", 0.5), "ROUGHNESS_OUT_OF_RANGE")
    if not (0.0 <= roughness <= 1.0):
        raise ValueError("ROUGHNESS_OUT_OF_RANGE")
    if is_mobile and roughness < MOBILE_MIN_ROUGHNESS:
        roughness = MOBILE_MIN_ROUGHNESS
    raw_maps = spec.get("map_colorspaces")
    verified_maps = {} if raw_maps is None else verify_material_colorspaces(raw_maps)
    caustics = _bool_field(spec, "water_caustics", False, "INVALID_WATER_CAUSTICS")
    return {
        "engine": "three.js-r188",
        "rec709_master": True,
        "spdx_license": spdx,
        "primitives_available": len(PBR_PRIMITIVES),
        "map_colorspaces": verified_maps,
        "tone_mapper": tone_mapper,
        "agx_ev_range": [-12.47393, 4.026069] if tone_mapper == "AgX" else None,
        "roughness": round(roughness, 6) or 0.0,
        "planar_reflections": planar_raw,
        "planar_res_scale": 0.5 if (is_mobile and planar_raw > 0) else 1.0,
        "water_caustics_pass": "dual_scroll_voronoi_gerstner" if caustics else "disabled",
        "bloom_pulse_hz": round(bloom_hz, 3) or 0.0,
        "fog_mode": "analytical_exp_height" if is_mobile else "volumetric_beer_lambert",
    }


def render_lookdev_preview_card_html(config: Mapping[str, Any]) -> str:
    """Render a CSP-hardened Caliber v2.0 preview card (zero inline JS, zero legacy blue)."""
    if not isinstance(config, Mapping):
        raise ValueError("INVALID_CONFIG")
    tm = html.escape(_strip_ctrl(str(config.get("tone_mapper", "AgX"))), quote=True)
    fog = html.escape(_strip_ctrl(str(config.get("fog_mode", "volumetric_beer_lambert"))), quote=True)
    hz = html.escape(_strip_ctrl(str(config.get("bloom_pulse_hz", 0.0))), quote=True)
    return (
        '<section data-brand="caliber-v2" style="background:#0A0F1A;color:#F8FAFC;'
        'border:1px solid #38BDF8;border-radius:12px;padding:12px;font-family:system-ui,sans-serif;">'
        f"<strong>PBR Look-Dev ({tm})</strong>"
        f"<div>Fog: {fog} | Bloom: {hz} Hz</div>"
        "</section>"
    )
