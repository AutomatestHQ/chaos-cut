#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Validate a canonical brand kit's official logos, SHA-256 hashes, WCAG contrast pairs, and optional asset files.

Usage:
  logo_usage_check.py --kit <brand-kit.json> [--asset <file>]... [--registry <registry.json>] [--compute-contrast]

Exit codes:
  0  all checks passed
  1  one or more checks failed (one line printed per failure)
"""
from __future__ import annotations

import argparse
import colorsys
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_REGISTRY = REPO_ROOT / "shared" / "brand-logos" / "registry.json"
HEX_COLOR_RE = re.compile(r"^#(?:[0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})$")
_SVG_HEX_RE = re.compile(r"(?<![0-9A-Za-z])#([0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})(?![0-9A-Za-z])")
_SVG_RGB_RE = re.compile(r"rgba?\(\s*([0-9.]+%?)\s*[,\s]\s*([0-9.]+%?)\s*[,\s]\s*([0-9.]+%?)(?:[^)]*)\)", re.I)
_SVG_HSL_RE = re.compile(r"hsla?\(\s*([0-9.]+)(?:deg)?\s*[,\s]\s*([0-9.]+)%\s*[,\s]\s*([0-9.]+)%(?:[^)]*)\)", re.I)
_PATH_CMD_RE = re.compile(r"[A-Za-z]")
_ALLOWED_CALIBER_CMDS = frozenset("MLHVZ")
_CALIBER_LEGACY_HEX = ("#06080D", "#10141C", "#FF3B4D")
_CALIBER_SAPPHIRE = "#005596"
_CALIBER_GARNET = "#C4162A"
_CALIBER_TITANIUM = "#526378"
_FORBIDDEN_SVG_TAGS = frozenset({"script", "foreignobject", "image", "iframe", "object", "embed", "feimage"})
_SMIL_SVG_TAGS = frozenset({"animate", "animatetransform", "animatemotion", "set"})
_FORBIDDEN_URI_SCHEMES = ("javascript:", "vbscript:", "data:", "http://", "https://")
_WS_CTRL_RE = re.compile(r"[\s\x00-\x1f]+")

sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
import brand_overlay_paths  # noqa: E402  (brand logos may live in a private overlay)
import house_standards  # noqa: E402


def sha256_file(path: Path) -> str:
    """Return lowercase hex SHA-256 digest of a file."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def relative_luminance(hex_color: str) -> float:
    """Compute WCAG 2.1 relative luminance for a hex RGB string."""
    raw = hex_color.strip()
    if not HEX_COLOR_RE.match(raw):
        raise ValueError(f"invalid hex colour: {hex_color!r}")
    digits = raw.lstrip("#")
    if len(digits) == 3:
        digits = "".join(ch * 2 for ch in digits)
    channels = [int(digits[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    linear = [
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
        for c in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    """Compute WCAG 2.1 contrast ratio between two hex RGB strings."""
    l1 = relative_luminance(fg_hex)
    l2 = relative_luminance(bg_hex)
    hi, lo = (l1, l2) if l1 >= l2 else (l2, l1)
    return (hi + 0.05) / (lo + 0.05)


def load_registry_index(registry_path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, list[str]]]:
    """Index official logo entries by registry id and by SHA-256 digest."""
    reg = json.loads(registry_path.read_text(encoding="utf-8"))
    reg_dir = registry_path.resolve().parent
    by_id: dict[str, dict[str, Any]] = {}
    by_hash: dict[str, list[str]] = {}

    for brand_id, brand_data in (reg.get("first_party_brands") or {}).items():
        if not isinstance(brand_data, dict):
            continue
        for variant_id, item in brand_data.items():
            if not isinstance(item, dict) or "file" not in item or "sha256" not in item:
                continue
            rid = f"first_party_brands.{brand_id}.{variant_id}"
            entry = {
                "registry_id": rid,
                "file": item["file"],
                "resolved_path": brand_overlay_paths.registry_logo_path(registry_path, item["file"]).resolve(),
                "sha256": str(item["sha256"]).lower(),
            }
            by_id[rid] = entry
            by_hash.setdefault(entry["sha256"], []).append(rid)

    for tool_id, item in (reg.get("mentioned_tools") or {}).items():
        if not isinstance(item, dict) or "file" not in item or "sha256" not in item:
            continue
        rid = f"mentioned_tools.{tool_id}"
        entry = {
            "registry_id": rid,
            "file": item["file"],
            "resolved_path": brand_overlay_paths.registry_logo_path(registry_path, item["file"]).resolve(),
            "sha256": str(item["sha256"]).lower(),
        }
        by_id[rid] = entry
        by_hash.setdefault(entry["sha256"], []).append(rid)

    return by_id, by_hash


def _iter_kit_logo_entries(kit: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Collect (label, entry_dict) for every logo referenced in logos and related_marks."""
    collected: list[tuple[str, dict[str, Any]]] = []
    logos_block = kit.get("logos")
    if isinstance(logos_block, dict):
        entries = logos_block.get("entries")
        if isinstance(entries, dict):
            for name, item in entries.items():
                if isinstance(item, dict):
                    collected.append((f"logos.entries.{name}", item))
        elif isinstance(entries, list):
            for idx, item in enumerate(entries):
                if isinstance(item, dict):
                    collected.append((f"logos.entries[{idx}]", item))
        else:
            for name, item in logos_block.items():
                if isinstance(item, dict) and ("path" in item or "sha256" in item or "registry_id" in item):
                    collected.append((f"logos.{name}", item))
    elif isinstance(logos_block, list):
        for idx, item in enumerate(logos_block):
            if isinstance(item, dict):
                collected.append((f"logos[{idx}]", item))

    related = kit.get("related_marks")
    if isinstance(related, dict):
        for brand_key, brand_block in related.items():
            if not isinstance(brand_block, dict):
                continue
            entries = brand_block.get("entries")
            if isinstance(entries, dict):
                for name, item in entries.items():
                    if isinstance(item, dict):
                        collected.append((f"related_marks.{brand_key}.entries.{name}", item))
            elif isinstance(entries, list):
                for idx, item in enumerate(entries):
                    if isinstance(item, dict):
                        collected.append((f"related_marks.{brand_key}.entries[{idx}]", item))
    return collected


def _palette_hex_map(kit: dict[str, Any]) -> dict[str, str]:
    """Return mapping of palette role name -> hex string."""
    out: dict[str, str] = {}
    pal = kit.get("palette")
    if not isinstance(pal, dict):
        return out
    for role, val in pal.items():
        if isinstance(val, str) and HEX_COLOR_RE.match(val.strip()):
            out[role] = val.strip()
        elif isinstance(val, dict) and isinstance(val.get("hex"), str):
            out[role] = val["hex"].strip()
    return out


def _resolve_pair_color(
    pair: dict[str, Any],
    role_key: str,
    hex_key: str,
    palette: dict[str, str],
    label: str,
    failures: list[str],
) -> str | None:
    role_val = pair.get(role_key)
    explicit_hex = pair.get(hex_key)
    resolved: str | None = None

    if isinstance(role_val, str) and role_val in palette:
        resolved = palette[role_val]
        if isinstance(explicit_hex, str) and explicit_hex.strip().upper() != resolved.upper():
            failures.append(
                f"contrast_pairs.{label}: {hex_key} ({explicit_hex}) does not match palette.{role_val} ({resolved})"
            )
            return None
    elif isinstance(role_val, str) and HEX_COLOR_RE.match(role_val.strip()):
        resolved = role_val.strip()
    elif isinstance(explicit_hex, str) and HEX_COLOR_RE.match(explicit_hex.strip()):
        resolved = explicit_hex.strip()

    if not resolved or not HEX_COLOR_RE.match(resolved):
        failures.append(f"contrast_pairs.{label}: missing or invalid {role_key}/{hex_key}")
        return None
    return resolved


def compute_kit_contrast_pairs(kit: dict[str, Any]) -> list[dict[str, Any]]:
    """Compute WCAG contrast ratios for every entry in kit['contrast_pairs']."""
    palette = _palette_hex_map(kit)
    results: list[dict[str, Any]] = []
    for idx, pair in enumerate(kit.get("contrast_pairs") or []):
        if not isinstance(pair, dict):
            continue
        name = str(pair.get("name") or f"pair_{idx}")
        fg = palette.get(str(pair.get("foreground") or ""), str(pair.get("foreground_hex") or pair.get("foreground") or ""))
        bg = palette.get(str(pair.get("background") or ""), str(pair.get("background_hex") or pair.get("background") or ""))
        ratio = round(contrast_ratio(fg, bg), 2)
        results.append({"name": name, "foreground_hex": fg, "background_hex": bg, "wcag_ratio": ratio})
    return results


def _check_fonts(kit: dict, root: Path, failures: list[str], stats: dict[str, int]) -> None:
    """Verify the kit's font claims: files exist, sha256 matches the file, shared/fonts/fonts-manifest.json and the lock."""
    fonts = kit.get("fonts")
    if not isinstance(fonts, dict):
        failures.append("kit declares no fonts block")
        return

    def _load(rel: object, label: str) -> dict | None:
        if not isinstance(rel, str) or not rel:
            failures.append(f"fonts.{label}: missing path in kit")
            return None
        p = root / rel
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            failures.append(f"fonts.{label}: unreadable {rel}: {exc}")
            return None
        return data if isinstance(data, dict) else None

    manifest = _load(fonts.get("bundled_manifest"), "bundled_manifest")
    lock = _load(fonts.get("source_lock"), "source_lock")
    man_by_file = {str(e.get("file")): e for e in (manifest or {}).get("files", []) if isinstance(e, dict)}
    lock_by_id = {str(e.get("id")): e for e in (lock or {}).get("fonts", []) if isinstance(e, dict)}
    font_locks = kit.get("font_locks") if isinstance(kit.get("font_locks"), dict) else {}

    slots = [(name, val) for name, val in fonts.items() if isinstance(val, dict)]
    if not slots:
        failures.append("fonts: kit declares no font slots")
    for slot, spec in slots:
        family = spec.get("family")
        lock_id = font_locks.get(slot)
        lock_entry = lock_by_id.get(str(lock_id))
        if lock is not None:
            if lock_entry is None:
                failures.append(f"fonts.{slot}: font_locks entry {lock_id!r} is not in the lock")
            elif lock_entry.get("family") != family:
                failures.append(f"fonts.{slot}: family {family!r} does not match lock family {lock_entry.get('family')!r}")
        lock_paths = {str(f.get("path")) for f in (lock_entry or {}).get("files", []) if isinstance(f, dict)}
        files = spec.get("files")
        if not isinstance(files, list) or not files:
            failures.append(f"fonts.{slot}: no files declared")
            continue
        for ent in files:
            stats["fonts"] = stats.get("fonts", 0) + 1
            rel = ent.get("bundled_path") if isinstance(ent, dict) else None
            declared = str((ent or {}).get("sha256") or "").lower() if isinstance(ent, dict) else ""
            label = f"fonts.{slot}.{rel}"
            if not isinstance(rel, str) or not rel:
                failures.append(f"fonts.{slot}: file entry without bundled_path")
                continue
            fpath = root / rel
            if not fpath.is_file():
                failures.append(f"{label}: font file does not exist")
                continue
            actual = sha256_file(fpath)
            if actual != declared:
                failures.append(f"{label}: file sha256 {actual} does not match kit sha256 {declared or 'missing'}")
            man = man_by_file.get(Path(rel).name)
            if manifest is not None:
                if man is None:
                    failures.append(f"{label}: not listed in the bundled fonts manifest")
                elif str(man.get("sha256") or "").lower() != actual:
                    failures.append(f"{label}: file sha256 {actual} does not match fonts manifest sha256 {man.get('sha256')}")
                elif man.get("family") != family:
                    failures.append(f"{label}: manifest family {man.get('family')!r} does not match kit family {family!r}")
            if lock_entry is not None and ent.get("lock_file") not in lock_paths:
                failures.append(f"{label}: lock_file {ent.get('lock_file')!r} is not a file of lock entry {lock_id}")
        lic = spec.get("licence_file")
        if isinstance(lic, str) and not (root / lic).is_file():
            failures.append(f"fonts.{slot}: licence file does not exist ({lic})")


def _extract_svg_colors(text: str) -> set[str]:
    out: set[str] = set()
    for m in _SVG_HEX_RE.finditer(text):
        h = m.group(1).upper()
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        elif len(h) == 8:
            h = h[:6]
        out.add(f"#{h}")
    for m in _SVG_RGB_RE.finditer(text):
        rgb = [
            max(0, min(255, int(round(float(m.group(i)[:-1]) * 2.55 if m.group(i).endswith("%") else float(m.group(i))))))
            for i in (1, 2, 3)
        ]
        out.add(f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}")
    for m in _SVG_HSL_RE.finditer(text):
        hue = (float(m.group(1)) % 360.0) / 360.0
        sat = max(0.0, min(1.0, float(m.group(2)) / 100.0))
        lit = max(0.0, min(1.0, float(m.group(3)) / 100.0))
        r, g, b = colorsys.hls_to_rgb(hue, lit, sat)
        out.add(f"#{int(round(r * 255)):02X}{int(round(g * 255)):02X}{int(round(b * 255)):02X}")
    return out


def _find_forbidden_uri(val: str) -> str | None:
    compact = _WS_CTRL_RE.sub("", val).casefold()
    for scheme in _FORBIDDEN_URI_SCHEMES:
        if scheme in compact:
            return scheme
    return None


def _resolve_contained_logo_path(rel_path: str, root: Path, label: str, failures: list[str]) -> Path | None:
    raw = str(rel_path or "").strip()
    p = Path(raw)
    if not raw or p.is_absolute() or ".." in p.parts:
        failures.append(f"{label}: unsafe or non-relative logo path ({rel_path!r})")
        return None
    try:
        fpath = brand_overlay_paths.legacy_path(raw, root)
    except ValueError as exc:
        failures.append(f"{label}: {exc}")
        return None
    try:
        resolved = fpath.resolve()
        try:
            resolved.relative_to(root.resolve())
            return fpath
        except ValueError:
            if brand_overlay_paths._is_within_any_overlay(fpath):
                return fpath
            failures.append(f"{label}: resolved path escapes root/overlay ({rel_path!r})")
            return None
    except OSError as exc:
        failures.append(f"{label}: invalid logo path ({exc})")
        return None


def _caliber_scope_for(brand_key: str, entry_key: str = "", rel_path: str = "") -> str:
    """Determine Color-Partition Law scope ('automatest', 'shaft', or 'chaos')."""
    combined = f"{brand_key} {entry_key} {rel_path}".lower()
    if "shaft" in combined:
        return "shaft"
    if "automatest" in combined:
        return "automatest"
    return "chaos"


def _check_caliber_svg(svg_path: Path, label: str, *, scope: str = "chaos", is_lockup: bool = False, failures: list[str]) -> None:
    try:
        tree = ET.fromstring(svg_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ET.ParseError) as exc:
        failures.append(f"caliber:{label}: unreadable/invalid SVG ({exc})")
        return
    if tree.tag.rsplit("}", 1)[-1] != "svg":
        failures.append(f"caliber:{label}: root element is not <svg>")
        return
    if tree.attrib.get("data-geometry") != "caliber-v1":
        failures.append(f'caliber:{label}: missing root data-geometry="caliber-v1"')
    vb = (tree.attrib.get("viewBox") or "").strip()
    if not vb:
        failures.append(f"caliber:{label}: missing viewBox")

    has_white_tile = False
    has_symbol_shape = False
    has_wordmark = False
    color_chunks: list[str] = []
    for elem in tree.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        low_tag = tag.casefold()
        if low_tag in _FORBIDDEN_SVG_TAGS:
            failures.append(f"caliber:{label}: forbidden SVG element <{tag}>")
        if low_tag in _SMIL_SVG_TAGS:
            failures.append(f"caliber:{label}: forbidden SMIL animation element <{tag}>")
        if tag == "rect":
            fill = str(elem.attrib.get("fill") or "").strip().upper()
            if fill in ("#FFFFFF", "#FFF"):
                has_white_tile = True
        elif tag == "path":
            has_symbol_shape = True
            bad = {c for c in _PATH_CMD_RE.findall(elem.attrib.get("d", "")) if c not in _ALLOWED_CALIBER_CMDS}
            if bad:
                failures.append(f"caliber:{label}: non-MLHVZ path commands {sorted(bad)}")
        elif tag == "text" and (elem.text or "").strip():
            has_wordmark = True
        elif tag == "g" and str(elem.attrib.get("id") or "").strip().lower() == "wordmark":
            if any(ch.tag.rsplit("}", 1)[-1] == "path" for ch in elem.iter()):
                has_wordmark = True
        for attr_k, attr_v in elem.attrib.items():
            local_k = attr_k.rsplit("}", 1)[-1].casefold()
            if local_k.startswith("on"):
                failures.append(f"caliber:{label}: forbidden event handler attribute {local_k}")
            bad_uri = _find_forbidden_uri(attr_v)
            if bad_uri:
                failures.append(f"caliber:{label}: forbidden URI scheme {bad_uri} in {local_k}")
            color_chunks.append(attr_v)
        if elem.text:
            bad_uri = _find_forbidden_uri(elem.text)
            if bad_uri:
                failures.append(f"caliber:{label}: forbidden URI scheme {bad_uri} in <{tag}> text")
            color_chunks.append(elem.text)
        if elem.tail and elem.tail.strip():
            bad_uri = _find_forbidden_uri(elem.tail)
            if bad_uri:
                failures.append(f"caliber:{label}: forbidden URI scheme {bad_uri} in <{tag}> tail")
            failures.append(f"caliber:{label}: unexpected trailing text after <{tag}>")
            color_chunks.append(elem.tail)

    if not has_white_tile:
        failures.append(f"caliber:{label}: missing #FFFFFF Calm Canvas tile plate")
    if is_lockup and not (has_symbol_shape and has_wordmark):
        failures.append(f"caliber:{label}: horizontal lockup failed dual-region ink recall (missing symbol or wordmark)")

    colors = _extract_svg_colors("\n".join(color_chunks))
    for legacy in _CALIBER_LEGACY_HEX:
        if legacy in colors:
            failures.append(f"caliber:{label}: forbidden legacy Quantum Mandate hex {legacy}")
    if scope == "shaft":
        if _CALIBER_GARNET in colors:
            failures.append(f"caliber:{label}: forbidden Cyber Garnet {_CALIBER_GARNET} in SHAFT mark")
        if _CALIBER_TITANIUM in colors:
            failures.append(f"caliber:{label}: forbidden Anodized Titanium {_CALIBER_TITANIUM} in SHAFT mark")
    elif scope == "automatest":
        if _CALIBER_TITANIUM in colors:
            failures.append(f"caliber:{label}: forbidden Anodized Titanium {_CALIBER_TITANIUM} in Automatest parent mark")
    else:
        if _CALIBER_SAPPHIRE in colors:
            failures.append(f"caliber:{label}: forbidden Krypton Sapphire {_CALIBER_SAPPHIRE} in Chaos* mark")


def _iter_entry_items(entries: object) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    if isinstance(entries, dict):
        for k, v in entries.items():
            if isinstance(v, dict):
                out.append((str(k), v))
    elif isinstance(entries, list):
        for idx, v in enumerate(entries):
            if isinstance(v, dict):
                key = str(v.get("name") or v.get("id") or idx)
                out.append((key, v))
    return out


def _check_caliber_v2(kit: dict[str, Any], root: Path, failures: list[str]) -> None:
    """Enforce Caliber Design System v2.0 invariants when declared on a brand kit."""
    is_caliber = (
        str(kit.get("design_system") or "").strip().lower() == "caliber-v2"
        or str(kit.get("geometry_id") or "").strip().lower() == "caliber-v1"
    )
    if not is_caliber:
        return

    if kit.get("rerender_locked_episodes") is not False:
        failures.append("caliber: rerender_locked_episodes must be false")

    cal_pal = kit.get("caliber_palette")
    if isinstance(cal_pal, dict):
        if str(cal_pal.get("calm_canvas") or "").strip().upper() != "#FFFFFF":
            failures.append("caliber: caliber_palette.calm_canvas must be #FFFFFF")
        if str(cal_pal.get("tile_keyline") or "").strip().upper() != "#CBD5E1":
            failures.append("caliber: caliber_palette.tile_keyline must be #CBD5E1")

    logos_block = kit.get("logos")
    usage = logos_block.get("usage_rules") if isinstance(logos_block, dict) else None
    if isinstance(usage, dict):
        if str(usage.get("plate_background") or "").strip().upper() != "#FFFFFF":
            failures.append("caliber: logos.usage_rules.plate_background must be #FFFFFF")

    brand_id = str((kit.get("brand") or {}).get("id") or "") if isinstance(kit.get("brand"), dict) else ""
    if isinstance(logos_block, dict):
        for sub_name in ("entries", "caliber_v1"):
            for entry_key, entry in _iter_entry_items(logos_block.get(sub_name)):
                rel_p = entry.get("path")
                if not isinstance(rel_p, str) or not rel_p.lower().endswith(".svg"):
                    continue
                label = f"logos.{sub_name}.{entry_key}"
                fpath = _resolve_contained_logo_path(rel_p, root, label, failures)
                if fpath is not None and fpath.is_file():
                    _check_caliber_svg(
                        fpath,
                        label,
                        scope=_caliber_scope_for(brand_id, entry_key, rel_p),
                        is_lockup="lockup" in entry_key.lower() or "lockup" in rel_p.lower(),
                        failures=failures,
                    )

    related = kit.get("related_marks")
    if isinstance(related, dict):
        for brand_key, brand_block in related.items():
            if not isinstance(brand_block, dict):
                continue
            for entry_key, entry in _iter_entry_items(brand_block.get("entries")):
                rel_p = entry.get("path")
                if not isinstance(rel_p, str) or not rel_p.lower().endswith(".svg"):
                    continue
                label = f"related_marks.{brand_key}.{entry_key}"
                fpath = _resolve_contained_logo_path(rel_p, root, label, failures)
                if fpath is not None and fpath.is_file():
                    _check_caliber_svg(
                        fpath,
                        label,
                        scope=_caliber_scope_for(str(brand_key), entry_key, rel_p),
                        is_lockup="lockup" in entry_key.lower() or "lockup" in rel_p.lower(),
                        failures=failures,
                    )


def _check_pack_dir(pack_dir: Path, reg_by_hash: dict, registry_name: str, failures: list[str], stats: dict[str, int]) -> None:
    """Every delivered logo file (png or svg under PACK/brand) must be byte-identical to an official registry entry."""
    brand_dir = pack_dir / "brand"
    found = sorted(p for p in brand_dir.rglob("*") if p.is_file() and p.suffix.lower() in (".png", ".svg")) if brand_dir.is_dir() else []
    if not found:
        failures.append(f"pack {pack_dir}: no delivered logo assets (png or svg) under brand/")
        return
    for f in found:
        stats["pack_assets"] = stats.get("pack_assets", 0) + 1
        digest = sha256_file(f)
        if digest not in reg_by_hash:
            failures.append(f"pack asset {f.relative_to(pack_dir)}: sha256 {digest} does not match any official entry in {registry_name} (stand-in or redrawn mark)")


def validate_kit(
    kit_path: Path,
    *,
    registry_path: Path | None = None,
    assets: list[Path] | None = None,
    root: Path = REPO_ROOT,
    pack_dir: Path | None = None,
) -> tuple[list[str], dict[str, int]]:
    """Validate kit logos, contrast pairs, and optional assets. Returns (failures, stats)."""
    failures: list[str] = []
    stats = {"logos": 0, "contrast_pairs": 0, "assets": 0}

    if not kit_path.is_file():
        return [f"kit not found: {kit_path}"], stats

    try:
        kit = json.loads(kit_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"kit unreadable ({kit_path}): {exc}"], stats

    if not isinstance(kit, dict):
        return [f"kit root must be a JSON object: {kit_path}"], stats

    if registry_path is None:
        reg_rel = kit.get("logo_registry")
        registry_path = (root / reg_rel) if isinstance(reg_rel, str) and reg_rel else DEFAULT_REGISTRY

    if not registry_path.is_file():
        return [f"official logo registry not found: {registry_path}"], stats

    try:
        reg_by_id, reg_by_hash = load_registry_index(registry_path)
    except (OSError, ValueError) as exc:
        return [f"official logo registry unreadable ({registry_path}): {exc}"], stats

    # 1. Verify every logo path in the kit exists and its sha256 matches both kit and registry.
    logo_entries = _iter_kit_logo_entries(kit)
    if not logo_entries:
        failures.append("kit declares no logo entries")

    for label, entry in logo_entries:
        stats["logos"] += 1
        rid = entry.get("registry_id")
        rel_path = entry.get("path")
        kit_sha = str(entry.get("sha256") or "").lower()

        if not isinstance(rid, str) or rid not in reg_by_id:
            failures.append(f"{label}: unknown registry_id {rid!r}")
            continue
        reg_entry = reg_by_id[rid]

        if not kit_sha:
            failures.append(f"{label}: missing sha256 in kit")
            continue
        if kit_sha != reg_entry["sha256"]:
            failures.append(
                f"{label}: kit sha256 {kit_sha} does not match registry {rid} ({reg_entry['sha256']})"
            )

        if not isinstance(rel_path, str) or not rel_path.strip():
            failures.append(f"{label}: missing path in kit")
            continue

        file_path = _resolve_contained_logo_path(rel_path, root, label, failures)
        if file_path is None:
            continue
        if not file_path.is_file():
            failures.append(f"{label}: logo file does not exist ({rel_path})")
            continue

        if file_path.resolve() != reg_entry["resolved_path"]:
            failures.append(
                f"{label}: path {rel_path} does not resolve to registry file {reg_entry['file']}"
            )

        actual_sha = sha256_file(file_path)
        if actual_sha != kit_sha:
            failures.append(
                f"{label}: file sha256 {actual_sha} does not match kit sha256 {kit_sha}"
            )
        if actual_sha != reg_entry["sha256"]:
            failures.append(
                f"{label}: file sha256 {actual_sha} does not match registry sha256 {reg_entry['sha256']}"
            )

    # 2. Verify every contrast pair reaches house typography.palette.min_contrast_ratio.
    min_ratio = float(house_standards.get("typography.palette.min_contrast_ratio"))
    palette = _palette_hex_map(kit)
    pairs = kit.get("contrast_pairs")
    if not isinstance(pairs, list) or not pairs:
        failures.append("kit declares no contrast_pairs")
    else:
        for idx, pair in enumerate(pairs):
            stats["contrast_pairs"] += 1
            if not isinstance(pair, dict):
                failures.append(f"contrast_pairs[{idx}]: entry must be a JSON object")
                continue
            name = str(pair.get("name") or f"pair_{idx}")
            fg_hex = _resolve_pair_color(pair, "foreground", "foreground_hex", palette, name, failures)
            bg_hex = _resolve_pair_color(pair, "background", "background_hex", palette, name, failures)
            if not fg_hex or not bg_hex:
                continue
            computed = contrast_ratio(fg_hex, bg_hex)
            if computed < min_ratio:
                failures.append(
                    f"contrast_pairs.{name}: computed WCAG ratio {computed:.2f}:1 is below house minimum {min_ratio:.1f}:1 ({fg_hex} on {bg_hex})"
                )
            if "wcag_ratio" in pair:
                try:
                    declared = float(pair["wcag_ratio"])
                except (TypeError, ValueError):
                    failures.append(f"contrast_pairs.{name}: invalid wcag_ratio {pair['wcag_ratio']!r}")
                else:
                    if abs(round(computed, 2) - declared) > 0.01:
                        failures.append(
                            f"contrast_pairs.{name}: declared wcag_ratio {declared:.2f} does not match computed {computed:.2f}"
                        )

    # 3. Verify each --asset file matches an official registry entry by SHA-256.
    for asset in assets or []:
        stats["assets"] += 1
        asset_path = asset if asset.is_file() else (root / asset)
        if not asset_path.is_file():
            failures.append(f"asset {asset}: file does not exist")
            continue
        digest = sha256_file(asset_path)
        if digest not in reg_by_hash:
            failures.append(
                f"asset {asset}: sha256 {digest} does not match any official entry in {registry_path.name} (stand-in or redrawn mark)"
            )

    _check_fonts(kit, root, failures, stats)
    _check_caliber_v2(kit, root, failures)
    if pack_dir is not None:
        _check_pack_dir(pack_dir, reg_by_hash, registry_path.name, failures, stats)

    return failures, stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify brand kit logos, SHA-256 hashes, WCAG contrast pairs, and asset authenticity.")
    ap.add_argument("--kit", type=Path, required=True, help="Path to canonical brand-kit.json")
    ap.add_argument("--asset", type=Path, action="append", default=[], help="Asset file whose SHA-256 must match an official registry entry")
    ap.add_argument("--pack-dir", type=Path, default=None, help="Delivered episode pack: every png/svg under PACK/brand must equal an official registry file")
    ap.add_argument("--registry", type=Path, default=None, help="Optional path to official logo registry.json")
    ap.add_argument("--root", type=Path, default=REPO_ROOT, help="Repository root for resolving relative paths")
    ap.add_argument("--compute-contrast", action="store_true", help="Print computed WCAG contrast ratios for kit contrast_pairs as JSON and exit")
    args = ap.parse_args(argv)

    if args.compute_contrast:
        kit = json.loads(args.kit.read_text(encoding="utf-8"))
        print(json.dumps(compute_kit_contrast_pairs(kit), indent=2))
        return 0

    failures, stats = validate_kit(
        args.kit,
        registry_path=args.registry,
        assets=args.asset,
        root=args.root,
        pack_dir=args.pack_dir,
    )
    if failures:
        for line in failures:
            print(f"FAIL {line}")
        return 1
    print(
        f"PASS {args.kit}: {stats['logos']} logos, {stats['contrast_pairs']} contrast pairs, {stats['assets']} assets, {stats.get('fonts', 0)} font files, {stats.get('pack_assets', 0)} pack logo assets verified"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
