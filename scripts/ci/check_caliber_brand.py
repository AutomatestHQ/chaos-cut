#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""CI validator for Caliber Design System v2.0 (caliber-v1) brand assets in ChaosCut (#43).

Enforces:
- docs/brand/palette.json schemaVersion == 4 with canonical Caliber v2.0 tokens
- docs/brand/*.svg root <svg> has data-geometry="caliber-v1", data-product="chaos-cut",
  valid viewBox, pure M/L/H/V/Z paths, zero forbidden tags/handlers/URIs,
  0% legacy Quantum Mandate hexes (#06080D, #10141C, #FF3B4D), 0% Krypton Sapphire (#005596),
  and @media (prefers-reduced-motion: no-preference) guard on animated SVGs
- Bidirectional docs/brand/brand-manifest.json <-> on-disk SVG coverage, SHA-256, and viewBox parity
- Remotion Studio public/favicon.svg byte parity with docs/brand/favicon.svg and
  public/apple-touch-icon.png 180x180 PNG SHA-256 parity
- shared/brand-logos/first-party/{chaosengine,chaoscontrol,chaosterminal,chaoscut,chaoshub,shaft-engine}/*.svg
  Caliber v2.0 XML/color-partition/MLHVZ/white-tile/dual-region-lockup and 100% SHA-256 parity with registry.json
- shared/brand/brand.json stays strictly OSS-neutral ("Example Studio")
"""
from __future__ import annotations

import argparse
import colorsys
import hashlib
from html.parser import HTMLParser
import json
import math
import re
import struct
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LEGACY_HEX = ("#06080D", "#10141C", "#FF3B4D")
BANNED_LEGACY_HEX = frozenset(
    {
        "#06080D",
        "#10141C",
        "#161C28",
        "#F2F7FF",
        "#FF3B4D",
        "#2F7DFF",
        "#61D4FF",
        "#1B5FD6",
        "#0A6FBF",
        "#0060A8",
        "#006EC0",
        "#0162AB",
        "#00E5FF",
        "#474747",
        "#484848",
        "#083344",
        "#06B6D4",
        "#0B1220",
        "#07111F",
        "#102A31",
        "#00263F",
        "#AF0505",
        "#FFB547",
        "#FFC46B",
        "#7FD8C4",
        "#4CC2FF",
        "#8CC8FF",
        "#7CC4FA",
        "#F5FDFF",
        "#DFF5F4",
        "#0EA5E9",
        "#14B8A6",
    }
)
_TEMPLATE_SCAN_SPECS = (
    ("remotion/src", {".ts", ".tsx", ".css", ".json"}),
    ("shared/remotion", {".ts", ".tsx", ".css", ".json"}),
    ("shared/remotion-template", {".ts", ".tsx", ".css", ".json"}),
    ("shared/brand-logos", {".svg", ".json"}),
    ("shared/templates", {".svg", ".json", ".ts", ".tsx", ".css", ".md"}),
    ("skills/brand-kit-manifest/templates", {".json"}),
)
SAPPHIRE = "#005596"
GARNET = "#C4162A"
TITANIUM = "#526378"
FIRST_PARTY_CALIBER_BRANDS = (
    "chaosengine",
    "chaoscontrol",
    "chaosterminal",
    "chaoscut",
    "chaoshub",
    "shaft-engine",
)
_PATH_CMD_RE = re.compile(r"[A-Za-z]")
_ALLOWED_PATH_CMDS = frozenset("MLHVZ")
_FORBIDDEN_TAGS = frozenset({"script", "foreignobject", "image", "iframe", "object", "embed", "feimage"})
_SMIL_TAGS = frozenset({"animate", "animatetransform", "animatemotion", "set"})
_FORBIDDEN_URI_SCHEMES = ("javascript:", "vbscript:", "data:", "http://", "https://")
_WS_CTRL_RE = re.compile(r"[\s\x00-\x1f]+")
_HEX_RE = re.compile(r"(?<![0-9A-Za-z])#([0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})(?![0-9A-Za-z])")
_RGB_RE = re.compile(r"rgba?\(\s*(\d+(?:\.\d+)?%?)(?:\s*,\s*|\s+)(\d+(?:\.\d+)?%?)(?:\s*,\s*|\s+)(\d+(?:\.\d+)?%?)(?:[^)]*)\)", re.I)
_RGB_KEY_RE = re.compile(
    r"(?:rgb|colou?r|plate|bg|background|surface|line|border|primary|secondary|accent|fill|stroke|ink|text|shadow|gold|hot|bad|good|info|glow|swatch|palette|stop|gradient|canvas|panel|theme|tint|overlay|badge|pill|card|dark|light|tone|shade)",
    re.I,
)
_RGB_CSV_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)(?:\s*,\s*\d+(?:\.\d+)?)?\s*$")
_HSL_RE = re.compile(r"hsla?\(\s*(\d+(?:\.\d+)?)(?:deg)?(?:\s*,\s*|\s+)(\d+(?:\.\d+)?)%(?:\s*,\s*|\s+)(\d+(?:\.\d+)?)%(?:[^)]*)\)", re.I)
_CSS_RULE_RE = re.compile(r"([^{}]+)\{([^}]*)\}")
_CSS_DECL_RE = re.compile(r"(?<![A-Za-z0-9_-])(width|height|fill)\s*:\s*([^;]+)", re.I)
_CSS_IMPORTANT_RE = re.compile(r"\s*!\s*important\s*$", re.I)
_CSS_AT_RULE_RE = re.compile(r"@([a-z-]+)\b[^{]*\{", re.I)
_SIMPLE_SELECTOR_RE = re.compile(r"^(?:[A-Za-z_][A-Za-z0-9_-]*|\.[A-Za-z_][A-Za-z0-9_-]*|#[A-Za-z_][A-Za-z0-9_-]*)$")
_MEDIA_PRM_RE = re.compile(r"@media\s*\(\s*prefers-reduced-motion\s*:\s*no-preference\s*\)\s*\{", re.I)
_CSS_ANIM_RE = re.compile(r"(?:@keyframes\b|\banimation(?:-name)?\s*:)", re.I)
_CALIBER_DUO_LOCKUPS = {
    "chaos-cut-lockup-light.svg": "#CBD5E1",
    "chaos-cut-lockup-dark.svg": "#334155",
}
_CALIBER_DUO_WOFF2_FILES = frozenset({
    "CaliberDisplay-Bold.woff2",
    "CaliberDisplay-SemiBold.woff2",
    "CaliberText-Medium.woff2",
    "CaliberText-Regular.woff2",
})
_CALIBER_DUO_TTF_FILES = frozenset({
    "CaliberDisplay-Bold.ttf",
    "CaliberDisplay-SemiBold.ttf",
    "CaliberText-Medium.ttf",
    "CaliberText-Regular.ttf",
})
_CALIBER_DUO_FONT_FILES = _CALIBER_DUO_WOFF2_FILES | _CALIBER_DUO_TTF_FILES
_CALIBER_DUO_ALLOWED_DIR_FILES = _CALIBER_DUO_FONT_FILES | frozenset({"caliber-duo.css", "caliber-duo-font-manifest.json", "README.md"})
_CALIBER_DUO_URL_RE = re.compile(r"url\(\s*(?:\"([^\"]*)\"|'([^']*)'|([^)\s\"']+))\s*\)", re.I)


def _chan(token: str) -> int | None:
    try:
        val = float(token[:-1]) * 2.55 if token.endswith("%") else float(token)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(val):
        return None
    return max(0, min(255, int(round(val))))


def _extract_colors(text: str) -> set[str]:
    out: set[str] = set()
    for m in _HEX_RE.finditer(text):
        h = m.group(1).upper()
        if len(h) == 3:
            h = "".join(c * 2 for c in h)
        elif len(h) == 8:
            h = h[:6]
        out.add(f"#{h}")
    for m in _RGB_RE.finditer(text):
        chans = [_chan(m.group(i)) for i in (1, 2, 3)]
        if all(c is not None for c in chans):
            out.add(f"#{chans[0]:02X}{chans[1]:02X}{chans[2]:02X}")
    for m in _HSL_RE.finditer(text):
        try:
            h_raw, s_raw, l_raw = (float(m.group(i)) for i in (1, 2, 3))
        except (ValueError, OverflowError):
            continue
        if not (math.isfinite(h_raw) and math.isfinite(s_raw) and math.isfinite(l_raw)):
            continue
        hue = (h_raw % 360.0) / 360.0
        sat = max(0.0, min(1.0, s_raw / 100.0))
        lit = max(0.0, min(1.0, l_raw / 100.0))
        r, g, b = colorsys.hls_to_rgb(hue, lit, sat)
        out.add(f"#{int(round(r * 255)):02X}{int(round(g * 255)):02X}{int(round(b * 255)):02X}")
    return out


def _rgb_byte(val: object) -> int | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    try:
        fval = float(val)
    except OverflowError:
        return None
    if not (math.isfinite(fval) and 0.0 <= fval <= 255.0):
        return None
    return int(round(fval))


def _extract_json_rgb_colors(obj: object, parent_key: str = "", *, in_color_tree: bool = False) -> set[str]:
    """Extract hex colors from JSON numeric RGB/RGBA triples, {r,g,b} maps, and CSV RGB strings."""
    out: set[str] = set()
    if isinstance(obj, dict):
        keys_l = {str(k).lower(): k for k in obj}
        if set(keys_l) in ({"r", "g", "b"}, {"r", "g", "b", "a"}):
            rb, gb, bb = (_rgb_byte(obj[keys_l[c]]) for c in ("r", "g", "b"))
            if rb is not None and gb is not None and bb is not None:
                out.add(f"#{rb:02X}{gb:02X}{bb:02X}")
        for k, v in obj.items():
            ks = str(k)
            child_tree = in_color_tree or ks.lower() in ("colors", "colours", "palette", "theme", "tokens")
            out.update(_extract_json_rgb_colors(v, ks, in_color_tree=child_tree))
    elif isinstance(obj, list):
        if (in_color_tree or _RGB_KEY_RE.search(parent_key)) and len(obj) in (3, 4):
            rgb = [_rgb_byte(x) for x in obj[:3]]
            if all(c is not None for c in rgb):
                out.add(f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}")
        for item in obj:
            out.update(_extract_json_rgb_colors(item, parent_key, in_color_tree=in_color_tree))
    elif isinstance(obj, str) and (in_color_tree or _RGB_KEY_RE.search(parent_key)):
        m = _RGB_CSV_RE.match(obj)
        if m:
            try:
                vals = [float(m.group(i)) for i in (1, 2, 3)]
            except (ValueError, OverflowError):
                return out
            if all(math.isfinite(x) and 0.0 <= x <= 255.0 for x in vals):
                out.add(f"#{int(round(vals[0])):02X}{int(round(vals[1])):02X}{int(round(vals[2])):02X}")
    return out


def _find_forbidden_uri(val: str) -> str | None:
    compact = _WS_CTRL_RE.sub("", val).casefold()
    for scheme in _FORBIDDEN_URI_SCHEMES:
        if scheme in compact:
            return scheme
    return None


def _extract_opaque_colors(text: str) -> set[str]:
    """Extract non-fully-transparent colors (skipping #RRGGBB00 / rgba(...,0) / hsla(...,0))."""
    out: set[str] = set()
    for m in _HEX_RE.finditer(text):
        h = m.group(1).upper()
        if len(h) == 8:
            if int(h[6:8], 16) == 0:
                continue
            h = h[:6]
        elif len(h) == 3:
            h = "".join(c * 2 for c in h)
        out.add(f"#{h}")
    for m in _RGB_RE.finditer(text):
        full = m.group(0)
        if full.lower().startswith("rgba("):
            inner = full[5:-1]
            alpha_tok = inner.split(",")[-1].strip() if "," in inner else (inner.split("/")[-1].strip() if "/" in inner else "")
            if alpha_tok:
                try:
                    av = float(alpha_tok[:-1]) / 100.0 if alpha_tok.endswith("%") else float(alpha_tok)
                    if math.isfinite(av) and av <= 0.0:
                        continue
                except (ValueError, OverflowError):
                    pass
        chans = [_chan(m.group(i)) for i in (1, 2, 3)]
        if all(c is not None for c in chans):
            out.add(f"#{chans[0]:02X}{chans[1]:02X}{chans[2]:02X}")
    for m in _HSL_RE.finditer(text):
        full = m.group(0)
        if full.lower().startswith("hsla("):
            inner = full[5:-1]
            alpha_tok = inner.split(",")[-1].strip() if "," in inner else (inner.split("/")[-1].strip() if "/" in inner else "")
            if alpha_tok:
                try:
                    av = float(alpha_tok[:-1]) / 100.0 if alpha_tok.endswith("%") else float(alpha_tok)
                    if math.isfinite(av) and av <= 0.0:
                        continue
                except (ValueError, OverflowError):
                    pass
        try:
            h_raw, s_raw, l_raw = (float(m.group(i)) for i in (1, 2, 3))
        except (ValueError, OverflowError):
            continue
        if not (math.isfinite(h_raw) and math.isfinite(s_raw) and math.isfinite(l_raw)):
            continue
        hue = (h_raw % 360.0) / 360.0
        sat = max(0.0, min(1.0, s_raw / 100.0))
        lit = max(0.0, min(1.0, l_raw / 100.0))
        r, g, b = colorsys.hls_to_rgb(hue, lit, sat)
        out.add(f"#{int(round(r * 255)):02X}{int(round(g * 255)):02X}{int(round(b * 255)):02X}")
    return out


def _mask_css_strings(css: str) -> tuple[str, bool]:
    """Replace quoted CSS string literals with empty quotes so regexes cannot read inside strings."""
    out: list[str] = []
    i = 0
    n = len(css)
    while i < n:
        ch = css[i]
        if ch in ("'", '"'):
            q = ch
            i += 1
            closed = False
            while i < n:
                c2 = css[i]
                if c2 == "\\" and i + 1 < n:
                    i += 2
                    continue
                if c2 == q:
                    i += 1
                    closed = True
                    break
                i += 1
            if not closed:
                return css, False
            out.append(q + q)
            continue
        out.append(ch)
        i += 1
    return "".join(out), True


def _strip_css_comments(css: str) -> tuple[str, bool]:
    """Strip CSS /* ... */ comments while respecting quoted strings. Returns (cleaned, ok)."""
    out: list[str] = []
    i = 0
    n = len(css)
    in_quote: str | None = None
    while i < n:
        ch = css[i]
        if in_quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(css[i + 1])
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            in_quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and css[i + 1] == "*":
            end = css.find("*/", i + 2)
            if end == -1:
                return css, False
            out.append(" ")
            i = end + 2
            continue
        out.append(ch)
        i += 1
    if in_quote is not None:
        return css, False
    return "".join(out), True


def _strip_media_blocks(css: str, pattern: re.Pattern[str]) -> tuple[str, bool]:
    """Remove balanced `@media ... { ... }` blocks matched by pattern after stripping comments."""
    cleaned, ok = _strip_css_comments(css)
    if not ok:
        return css, False
    out: list[str] = []
    pos = 0
    n = len(cleaned)
    while pos < n:
        m = pattern.search(cleaned, pos)
        if not m:
            out.append(cleaned[pos:])
            break
        out.append(cleaned[pos : m.start()])
        i = m.end()
        depth = 1
        in_quote: str | None = None
        while i < n and depth > 0:
            ch = cleaned[i]
            if in_quote:
                if ch == "\\" and i + 1 < n:
                    i += 2
                    continue
                if ch == in_quote:
                    in_quote = None
                i += 1
                continue
            if ch in ("'", '"'):
                in_quote = ch
                i += 1
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
            i += 1
        if depth != 0 or in_quote is not None:
            return cleaned, False
        pos = i
    return "".join(out), True


def _strip_reduced_motion_media_blocks(css: str) -> tuple[str, bool]:
    """Remove balanced `@media (prefers-reduced-motion: no-preference) { ... }` blocks from CSS.

    Strips CSS comments first, skips quoted string literals while counting braces,
    and fails closed (returns unstripped CSS and ok=False) on unclosed comments,
    unclosed strings, or unclosed `@media` blocks.
    """
    return _strip_media_blocks(css, _MEDIA_PRM_RE)


def _safe_contained(base: Path, rel_raw: str, label: str, findings: list[str]) -> Path | None:
    raw = str(rel_raw or "").strip()
    rel_p = Path(raw)
    if not raw or rel_p.is_absolute() or ".." in rel_p.parts:
        findings.append(f"{label}: unsafe or escaping path {rel_raw!r}")
        return None
    target = base / rel_p
    try:
        target.resolve().relative_to(base.resolve())
    except (OSError, ValueError):
        findings.append(f"{label}: path escapes base directory ({rel_raw!r})")
        return None
    return target


def _png_dimensions(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    w, h = struct.unpack(">II", data[16:24])
    return int(w), int(h)


def _covers_axis(raw: str, vb_span: float | None) -> bool:
    """Return True when an SVG rect axis dimension covers >= 90% of the canvas."""
    s = _CSS_IMPORTANT_RE.sub("", str(raw or "").strip()).strip().lower()
    if not s:
        return False
    if s.endswith("%"):
        try:
            return float(s[:-1]) >= 90.0
        except ValueError:
            return False
    if s.endswith("px"):
        s = s[:-2].strip()
    try:
        val = float(s)
    except ValueError:
        return False
    return bool(vb_span is not None and vb_span > 0 and val >= 0.9 * vb_span)


def _parse_css_decls(body: str) -> dict[str, tuple[str, bool]]:
    """Parse width/height/fill declarations into prop -> (value, is_important)."""
    out: dict[str, tuple[str, bool]] = {}
    for dm in _CSS_DECL_RE.finditer(body):
        prop = dm.group(1).lower()
        raw_val = dm.group(2).strip()
        is_imp = bool(_CSS_IMPORTANT_RE.search(raw_val))
        clean_val = _CSS_IMPORTANT_RE.sub("", raw_val).strip()
        prev = out.get(prop)
        if prev is None or is_imp or not prev[1]:
            out[prop] = (clean_val, is_imp)
    return out


def _build_css_selector_rules(tree: ET.Element) -> tuple[list[tuple[str, dict[str, tuple[str, bool]]]], bool]:
    """Parse unconditional <style> rules in source order; fail closed on conditional/complex paint rules."""
    rules: list[tuple[str, dict[str, tuple[str, bool]]]] = []
    all_ok = True
    for elem in tree.iter():
        if elem.tag.rsplit("}", 1)[-1] == "style" and elem.text:
            no_cmt, cmt_ok = _strip_css_comments(elem.text)
            if not cmt_ok:
                all_ok = False
                continue
            masked, str_ok = _mask_css_strings(no_cmt)
            if not str_ok:
                all_ok = False
                continue
            # Scan at-rules: strip @keyframes/@media PRM only when free of paint/sizing overrides; fail closed otherwise.
            unconditional: list[str] = []
            pos = 0
            n = len(masked)
            while pos < n:
                am = _CSS_AT_RULE_RE.search(masked, pos)
                if not am:
                    unconditional.append(masked[pos:])
                    break
                unconditional.append(masked[pos : am.start()])
                at_name = am.group(1).lower()
                i = am.end()
                depth = 1
                while i < n and depth > 0:
                    if masked[i] == "{":
                        depth += 1
                    elif masked[i] == "}":
                        depth -= 1
                    i += 1
                if depth != 0:
                    all_ok = False
                    pos = n
                    break
                inner = masked[am.end() : i - 1]
                if at_name == "keyframes" or _CSS_DECL_RE.search(inner) is None:
                    pass
                else:
                    all_ok = False
                pos = i
            for m in _CSS_RULE_RE.finditer("".join(unconditional)):
                raw_sels, body = m.group(1), m.group(2)
                parsed_decls = _parse_css_decls(body)
                if not parsed_decls:
                    continue
                for raw_sel in raw_sels.split(","):
                    sel = raw_sel.strip()
                    if not sel:
                        continue
                    if not _SIMPLE_SELECTOR_RE.fullmatch(sel):
                        all_ok = False
                        continue
                    rules.append((sel, parsed_decls))
    return rules, all_ok


def _selector_specificity(sel: str, tag: str, classes: set[str], node_id: str) -> int | None:
    if sel.startswith("#"):
        return 3 if node_id and sel[1:] == node_id else None
    if sel.startswith("."):
        return 2 if sel[1:] in classes else None
    return 1 if sel == tag else None


def _effective_fill_state(
    node: ET.Element,
    css_rules: list[tuple[str, dict[str, tuple[str, bool]]]],
    inherited: set[str],
    *,
    opaque_only: bool = False,
) -> tuple[set[str], dict[str, str], bool]:
    """Resolve fill/width/height via CSS specificity + source order + !important (fail closed on malformed inline CSS)."""
    tag = node.tag.rsplit("}", 1)[-1]
    raw_style = str(node.attrib.get("style") or "")
    no_cmt, cmt_ok = _strip_css_comments(raw_style)
    masked_style, str_ok = _mask_css_strings(no_cmt) if cmt_ok else ("", False)
    css_ok = cmt_ok and str_ok
    style_decls = _parse_css_decls(masked_style) if css_ok else {}
    classes = set((node.attrib.get("class") or "").split())
    node_id = str(node.attrib.get("id") or "")

    # winner[prop] = (priority_tuple, value) where priority = (is_important, specificity, order_idx)
    winners: dict[str, tuple[tuple[int, int, int], str]] = {}
    for prop in ("fill", "width", "height"):
        if prop in node.attrib:
            winners[prop] = ((0, 0, -1), str(node.attrib[prop]))
    for order_idx, (sel, decls) in enumerate(css_rules):
        spec = _selector_specificity(sel, tag, classes, node_id)
        if spec is None:
            continue
        for prop, (val, is_imp) in decls.items():
            prio = (1 if is_imp else 0, spec, order_idx)
            cur = winners.get(prop)
            if cur is None or prio >= cur[0]:
                winners[prop] = (prio, val)
    for prop, (val, is_imp) in style_decls.items():
        prio = (1 if is_imp else 0, 4, len(css_rules))
        cur = winners.get(prop)
        if cur is None or prio >= cur[0]:
            winners[prop] = (prio, val)

    resolved_props = {k: v for k, (_, v) in winners.items()}
    if "fill" in resolved_props:
        extractor = _extract_opaque_colors if opaque_only else _extract_colors
        effective = extractor(resolved_props["fill"])
    else:
        effective = inherited
    return effective, resolved_props, css_ok


def _check_navy_dark_slab(
    tree: ET.Element,
    rel: str,
    findings: list[str],
    css_rules: list[tuple[str, dict[str, tuple[str, bool]]]] | None = None,
) -> None:
    """Flag full-canvas #00335C background slabs inside *-dark.svg assets."""
    vb_parts = (tree.attrib.get("viewBox") or "").replace(",", " ").split()
    vb_w: float | None = None
    vb_h: float | None = None
    if len(vb_parts) == 4:
        try:
            cand_w, cand_h = float(vb_parts[2]), float(vb_parts[3])
            if cand_w > 0 and cand_h > 0:
                vb_w, vb_h = cand_w, cand_h
        except ValueError:
            vb_w, vb_h = None, None
    if css_rules is None:
        css_rules, style_ok = _build_css_selector_rules(tree)
        if not style_ok:
            findings.append(f"{rel}: malformed or unsupported CSS rule/at-rule/@media block in <style>")

    def _walk(node: ET.Element, inherited: set[str]) -> None:
        tag = node.tag.rsplit("}", 1)[-1]
        effective, resolved_props, inline_ok = _effective_fill_state(node, css_rules, inherited)
        if not inline_ok:
            findings.append(f"{rel}: malformed inline CSS style on <{tag}>")
        if tag == "rect" and "#00335C" in effective:
            if _covers_axis(resolved_props.get("width", ""), vb_w) and _covers_axis(resolved_props.get("height", ""), vb_h):
                findings.append(f"{rel}: full dark-mode background slab uses #00335C instead of #0F172A Stealth Obsidian")
        for child in node:
            _walk(child, effective)

    _walk(tree, set())


_FENCE_OPEN_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})([^\n]*)$")
_HTML_INT_DIM_RE = re.compile(r"^\d+$")


def _positive_svg_dim(raw: str | None) -> bool:
    s = str(raw or "").strip().lower()
    if not s or s.endswith("%"):
        return False
    if s.endswith("px"):
        s = s[:-2].strip()
    try:
        val = float(s)
    except ValueError:
        return False
    return math.isfinite(val) and val > 0.0


def _positive_html_int_dim(raw: str | None) -> bool:
    s = str(raw or "").strip()
    return bool(_HTML_INT_DIM_RE.fullmatch(s) and int(s) > 0)


def _is_svg_url(raw: str) -> bool:
    clean = raw.strip().split("#", 1)[0].split("?", 1)[0].rstrip("/").lower()
    return clean.endswith(".svg")


def _srcset_has_svg(srcset: str) -> str | None:
    for entry in srcset.split(","):
        parts = entry.strip().split()
        if parts and _is_svg_url(parts[0]):
            return parts[0]
    return None


class _ZeroClsSvgHtmlParser(HTMLParser):
    def __init__(self, rel: str) -> None:
        super().__init__(convert_charrefs=True)
        self.rel = rel
        self.findings: list[str] = []
        self._picture_stack: list[dict[str, object]] = []

    @staticmethod
    def _first_wins_attrs(attrs_list: list[tuple[str, str | None]]) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, v in attrs_list:
            kl = k.lower()
            if kl not in out:
                out[kl] = "" if v is None else v
        return out

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        attrs = self._first_wins_attrs(attrs_list)
        if t == "picture":
            self._picture_stack.append({"svg_sources": [], "img_has_dims": False})
        elif t == "source" and self._picture_stack:
            svg_src = _srcset_has_svg(attrs.get("srcset", ""))
            if svg_src:
                has_dims = _positive_html_int_dim(attrs.get("width")) and _positive_html_int_dim(attrs.get("height"))
                self._picture_stack[-1]["svg_sources"].append((svg_src, has_dims))  # type: ignore[union-attr]
        elif t == "img":
            src = attrs.get("src", "")
            has_dims = _positive_html_int_dim(attrs.get("width")) and _positive_html_int_dim(attrs.get("height"))
            if self._picture_stack and has_dims:
                self._picture_stack[-1]["img_has_dims"] = True
            if _is_svg_url(src) and not has_dims:
                self.findings.append(
                    f"{self.rel}: Zero-CLS violation on SVG <img> ({src!r}) missing explicit positive integer width/height"
                )

    def handle_startendtag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs_list)
        if tag.lower() == "picture":
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "picture" and self._picture_stack:
            ctx = self._picture_stack.pop()
            img_has_dims = bool(ctx["img_has_dims"])
            for svg_src, src_has_dims in ctx["svg_sources"]:  # type: ignore[union-attr]
                if not (src_has_dims or img_has_dims):
                    self.findings.append(
                        f"{self.rel}: Zero-CLS violation on <picture> SVG <source> ({svg_src!r}) missing explicit positive integer width/height"
                    )


def _strip_markdown_code_and_comments(md: str) -> str:
    """Single-pass scanner stripping CommonMark fenced/inline code and HTML comments without clobbering HTML tags."""
    out: list[str] = []
    i = 0
    n = len(md)
    at_line_start = True
    fence_char = ""
    fence_len = 0
    in_comment = False

    while i < n:
        if in_comment:
            end_idx = md.find("-->", i)
            if end_idx == -1:
                break
            chunk = md[i : end_idx + 3]
            at_line_start = chunk.endswith("\n")
            i = end_idx + 3
            in_comment = False
            continue

        if fence_char:
            line_end = md.find("\n", i)
            if line_end == -1:
                line = md[i:]
                next_i = n
            else:
                line = md[i:line_end]
                next_i = line_end + 1
            stripped = line.rstrip(" \t\r")
            lead_spaces = len(stripped) - len(stripped.lstrip(" "))
            rest = stripped[lead_spaces:]
            if lead_spaces <= 3 and len(rest) >= fence_len and set(rest) == {fence_char}:
                fence_char = ""
                fence_len = 0
            i = next_i
            at_line_start = True
            continue

        if at_line_start:
            line_end = md.find("\n", i)
            line = md[i:] if line_end == -1 else md[i:line_end]
            m = _FENCE_OPEN_RE.match(line)
            if m:
                marker, info = m.group(1), m.group(2)
                if not (marker[0] == "`" and "`" in info):
                    fence_char = marker[0]
                    fence_len = len(marker)
                    i = n if line_end == -1 else line_end + 1
                    at_line_start = True
                    continue

        ch = md[i]
        if ch == "<":
            if md.startswith("<!--", i):
                in_comment = True
                i += 4
                at_line_start = False
                continue
            if i + 1 < n and (md[i + 1].isalpha() or md[i + 1] in "/!"):
                # Copy full HTML tag verbatim (respecting quoted attribute values) so backticks inside attrs never start code spans.
                j = i + 1
                quote: str | None = None
                while j < n:
                    c2 = md[j]
                    if quote:
                        if c2 == quote:
                            quote = None
                    elif c2 in ("'", '"'):
                        quote = c2
                    elif c2 == ">":
                        j += 1
                        break
                    j += 1
                out.append(md[i:j])
                at_line_start = md[i:j].endswith("\n")
                i = j
                continue

        if ch == "`":
            tick_end = i
            while tick_end < n and md[tick_end] == "`":
                tick_end += 1
            tick_len = tick_end - i
            line_end = md.find("\n", tick_end)
            search_limit = n if line_end == -1 else line_end
            close_pos = -1
            k = tick_end
            while k < search_limit:
                if md[k] == "`":
                    run_end = k
                    while run_end < search_limit and md[run_end] == "`":
                        run_end += 1
                    if run_end - k == tick_len:
                        close_pos = run_end
                        break
                    k = run_end
                else:
                    k += 1
            if close_pos != -1:
                i = close_pos
                at_line_start = False
                continue
            out.append(md[i:tick_end])
            i = tick_end
            at_line_start = False
            continue

        out.append(ch)
        at_line_start = ch == "\n"
        i += 1

    return "".join(out)


def _audit_zero_cls_markdown_svgs(root: Path) -> list[str]:
    """Enforce Zero-CLS explicit positive integer width/height on SVG <img> and <picture><source> embeds in README.md and docs/**/*.md."""
    findings: list[str] = []
    md_files: list[Path] = []
    readme = root / "README.md"
    if readme.is_file() and not readme.is_symlink():
        md_files.append(readme)
    docs_dir = root / "docs"
    if docs_dir.is_dir() and not docs_dir.is_symlink():
        for p in sorted(docs_dir.rglob("*.md")):
            if not p.is_symlink() and p.is_file():
                md_files.append(p)
    for md in md_files:
        rel = md.relative_to(root).as_posix()
        try:
            txt = md.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            findings.append(f"{rel}: invalid UTF-8: {exc}")
            continue
        except OSError as exc:
            findings.append(f"{rel}: failed to read file: {exc}")
            continue
        parser = _ZeroClsSvgHtmlParser(rel)
        parser.feed(_strip_markdown_code_and_comments(txt))
        parser.close()
        while parser._picture_stack:
            parser.handle_endtag("picture")
        findings.extend(parser.findings)
    return findings


def _audit_svg_tree(
    svg: Path,
    root: Path,
    *,
    is_shaft: bool,
    expected_product: str | None = None,
    require_white_tile: bool = True,
    require_dual_region_lockup: bool = False,
    require_zero_cls_dims: bool = False,
) -> list[str]:
    rel = svg.relative_to(root).as_posix()
    findings: list[str] = []
    try:
        text = svg.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        return [f"{rel}: invalid UTF-8: {exc}"]
    except OSError as exc:
        return [f"{rel}: failed to read file: {exc}"]
    try:
        tree = ET.fromstring(text)  # nosec B314 - repository brand SVGs only
    except ET.ParseError as exc:
        return [f"{rel}: invalid XML: {exc}"]
    if tree.tag.rsplit("}", 1)[-1] != "svg":
        findings.append(f"{rel}: root element is not <svg>")
    if tree.attrib.get("data-geometry") != "caliber-v1":
        findings.append(f'{rel}: root <svg> missing data-geometry="caliber-v1"')
    if expected_product and tree.attrib.get("data-product") != expected_product:
        findings.append(f'{rel}: root <svg> expected data-product="{expected_product}"')
    if not (tree.attrib.get("viewBox") or "").strip():
        findings.append(f"{rel}: root <svg> missing viewBox")
    if require_zero_cls_dims:
        if not (_positive_svg_dim(tree.attrib.get("width")) and _positive_svg_dim(tree.attrib.get("height"))):
            findings.append(f"{rel}: root <svg> missing explicit positive Zero-CLS width/height attributes")

    color_chunks: list[str] = []
    has_white_tile = False
    has_path = False
    has_text = False
    has_unguarded_animation = False
    is_dark_svg = svg.stem.casefold().endswith("-dark")
    css_rules, style_ok = _build_css_selector_rules(tree)
    if not style_ok:
        findings.append(f"{rel}: malformed or unsupported CSS rule/at-rule/@media block in <style>")
    if is_dark_svg:
        _check_navy_dark_slab(tree, rel, findings, css_rules=css_rules)

    def _walk_white_tile(node: ET.Element, inherited: set[str]) -> bool:
        effective, _resolved, inline_ok = _effective_fill_state(node, css_rules, inherited, opaque_only=True)
        found = False
        if not inline_ok:
            if not is_dark_svg:
                findings.append(f"{rel}: malformed inline CSS style on <{node.tag.rsplit('}', 1)[-1]}>")
        elif node.tag.rsplit("}", 1)[-1] == "rect" and "#FFFFFF" in effective:
            found = True
        for ch in node:
            if _walk_white_tile(ch, effective):
                found = True
        return found

    has_white_tile = _walk_white_tile(tree, set())

    for elem in tree.iter():
        tag = elem.tag.rsplit("}", 1)[-1]
        low_tag = tag.casefold()
        if low_tag in _FORBIDDEN_TAGS:
            findings.append(f"{rel}: forbidden SVG element <{tag}>")
        if low_tag in _SMIL_TAGS:
            findings.append(f"{rel}: forbidden SMIL animation element <{tag}>")
        if tag == "path":
            has_path = True
            bad_cmds = {cmd for cmd in _PATH_CMD_RE.findall(elem.attrib.get("d", "")) if cmd not in _ALLOWED_PATH_CMDS}
            if bad_cmds:
                findings.append(f"{rel}: non-MLHVZ path commands {sorted(bad_cmds)}")
        elif tag == "text" and (elem.text or "").strip():
            has_text = True
        elif tag == "g" and str(elem.attrib.get("id") or "").strip().lower() == "wordmark":
            if any(ch.tag.rsplit("}", 1)[-1] == "path" for ch in elem.iter()):
                has_text = True
        for attr_k, attr_v in elem.attrib.items():
            local_k = attr_k.rsplit("}", 1)[-1].casefold()
            if local_k.startswith("on"):
                findings.append(f"{rel}: forbidden event handler attribute {local_k}")
            bad_uri = _find_forbidden_uri(attr_v)
            if bad_uri:
                findings.append(f"{rel}: forbidden URI scheme {bad_uri} in {local_k}")
            color_chunks.append(attr_v)
        for txt in (elem.text, elem.tail):
            if txt:
                bad_uri = _find_forbidden_uri(txt)
                if bad_uri:
                    findings.append(f"{rel}: forbidden URI scheme {bad_uri} in <{tag}> text")
                if tag == "style":
                    outside_prm, css_ok = _strip_reduced_motion_media_blocks(txt)
                    if not css_ok:
                        findings.append(f"{rel}: malformed or unclosed CSS comment/string/@media block in <style>")
                    if _CSS_ANIM_RE.search(outside_prm):
                        has_unguarded_animation = True
                color_chunks.append(txt)

    if require_white_tile and not has_white_tile:
        findings.append(f"{rel}: missing #FFFFFF Calm Canvas tile plate")
    if require_dual_region_lockup and not (has_path and has_text):
        findings.append(f"{rel}: horizontal lockup failed dual-region ink recall (missing symbol path or wordmark text)")
    if has_unguarded_animation:
        findings.append(f"{rel}: CSS animation must be wrapped in @media (prefers-reduced-motion: no-preference)")

    colors = _extract_colors("\n".join(color_chunks))
    for legacy in LEGACY_HEX:
        if legacy in colors:
            findings.append(f"{rel}: legacy Quantum Mandate hex {legacy} found")
    extra_legacy = sorted((colors & BANNED_LEGACY_HEX) - set(LEGACY_HEX))
    if extra_legacy:
        findings.append(f"{rel}: banned legacy hex(es) {extra_legacy} found")
    if is_shaft:
        if GARNET in colors:
            findings.append(f"{rel}: forbidden Cyber Garnet {GARNET} in SHAFT asset")
        if TITANIUM in colors:
            findings.append(f"{rel}: forbidden Anodized Titanium {TITANIUM} in SHAFT asset")
    elif SAPPHIRE in colors:
        findings.append(f"{rel}: forbidden Krypton Sapphire {SAPPHIRE} in Chaos* asset")
    return findings


def _read_json_dict(path: Path, label: str, findings: list[str]) -> dict | None:
    if path.is_symlink():
        findings.append(f"{label}: symlink forbidden")
        return None
    if not path.is_file():
        findings.append(f"missing {label}")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        findings.append(f"{label}: failed to read file: {exc}")
        return None
    except (ValueError, RecursionError) as exc:
        findings.append(f"{label}: invalid JSON: {exc}")
        return None
    if not isinstance(data, dict):
        findings.append(f"{label}: root must be object")
        return None
    return data


def audit_caliber_brand(root: Path = ROOT, *, require_caliber_duo: bool | None = None) -> list[str]:
    findings: list[str] = []
    brand_dir = root / "docs" / "brand"

    # 1. docs/brand/palette.json
    pal = _read_json_dict(brand_dir / "palette.json", "docs/brand/palette.json", findings)
    if pal is not None:
        if pal.get("schemaVersion") != 4:
            findings.append(f"docs/brand/palette.json schemaVersion={pal.get('schemaVersion')}, expected 4")
        colors = pal.get("colors") if isinstance(pal.get("colors"), dict) else {}
        expected_hex = {
            "calmCanvas": "#FFFFFF",
            "tileKeyline": "#CBD5E1",
            "deepNavy": "#00335C",
            "kryptonSapphire": "#005596",
            "cyberGarnet": "#C4162A",
            "anodizedTitanium": "#526378",
            "stealthObsidian": "#0F172A",
        }
        for key, wanted in expected_hex.items():
            if str(colors.get(key) or "").upper() != wanted:
                findings.append(f"palette.json missing/mismatched token {key} != {wanted}")

    # 2. docs/brand/**/*.svg audit (recursive)
    if brand_dir.is_symlink():
        findings.append("docs/brand: symlink forbidden")
        brand_svgs: list[Path] = []
    else:
        brand_svgs = sorted(brand_dir.rglob("*.svg")) if brand_dir.is_dir() else []
    if not brand_svgs:
        findings.append("no SVGs found under docs/brand")
    for svg in brand_svgs:
        if svg.is_symlink():
            findings.append(f"{svg.relative_to(root).as_posix()}: symlink forbidden")
            continue
        findings.extend(
            _audit_svg_tree(
                svg,
                root,
                is_shaft=False,
                expected_product="chaos-cut",
                require_white_tile=True,
                require_dual_region_lockup="lockup" in svg.stem,
                require_zero_cls_dims=True,
            )
        )

    # 3. docs/brand/brand-manifest.json bidirectional SVG coverage, SHA-256, viewBox, and Remotion Studio favicon/PNG
    manifest = _read_json_dict(brand_dir / "brand-manifest.json", "docs/brand/brand-manifest.json", findings)
    if manifest is not None:
        if manifest.get("geometry") != "caliber-v1":
            findings.append(f"brand-manifest.json geometry={manifest.get('geometry')!r}, expected 'caliber-v1'")
        if manifest.get("rerender_locked_episodes") is not False:
            findings.append("brand-manifest.json rerender_locked_episodes must be false")
        assets = manifest.get("assets") if isinstance(manifest.get("assets"), dict) else {}
        manifest_svgs: set[str] = set()
        for label, entry in assets.items():
            if not isinstance(entry, dict):
                continue
            raw_rel = str(entry.get("path") or "")
            target = _safe_contained(brand_dir, raw_rel, f"brand-manifest:{label}", findings)
            if target is None:
                continue
            if target.is_symlink():
                findings.append(f"brand-manifest:{label}: symlink forbidden ({raw_rel})")
                continue
            rel_p = target.relative_to(brand_dir).as_posix()
            manifest_svgs.add(rel_p)
            if not target.is_file():
                findings.append(f"brand-manifest:{label}: missing docs/brand/{rel_p}")
                continue
            try:
                raw = target.read_bytes()
            except OSError as exc:
                findings.append(f"brand-manifest:{label}: failed to read file {rel_p}: {exc}")
                continue
            sha = hashlib.sha256(raw).hexdigest()
            if sha != entry.get("sha256"):
                findings.append(f"brand-manifest:{label}: sha256 mismatch for {rel_p}")
            try:
                vb = ET.fromstring(raw.decode("utf-8")).attrib.get("viewBox")  # nosec B314
            except (UnicodeError, ET.ParseError):
                vb = None
            if vb != entry.get("viewBox"):
                findings.append(f"brand-manifest:{label}: viewBox mismatch for {rel_p}")
        disk_svgs = {p.relative_to(brand_dir).as_posix() for p in brand_dir.rglob("*.svg")} if brand_dir.is_dir() and not brand_dir.is_symlink() else set()
        for unlisted in sorted(disk_svgs - manifest_svgs):
            findings.append(f"brand-manifest: unlisted SVG docs/brand/{unlisted}")

        rem = manifest.get("remotion_studio_public") if isinstance(manifest.get("remotion_studio_public"), dict) else {}
        fav_entry = rem.get("favicon_svg") if isinstance(rem.get("favicon_svg"), dict) else {}
        fav_path = _safe_contained(root, str(fav_entry.get("path") or ""), "brand-manifest:remotion_studio_public.favicon_svg", findings)
        docs_fav = brand_dir / "favicon.svg"
        if fav_path is not None:
            if fav_path.is_symlink():
                findings.append(f"Remotion Studio favicon symlink forbidden: {fav_entry.get('path')}")
            elif not fav_path.is_file():
                findings.append(f"missing Remotion Studio favicon: {fav_entry.get('path')}")
            else:
                try:
                    fav_bytes = fav_path.read_bytes()
                except OSError as exc:
                    findings.append(f"Remotion Studio public/favicon.svg: failed to read file: {exc}")
                else:
                    if hashlib.sha256(fav_bytes).hexdigest() != fav_entry.get("sha256"):
                        findings.append("Remotion Studio public/favicon.svg sha256 mismatch")
                    if docs_fav.is_file() and not docs_fav.is_symlink():
                        try:
                            docs_fav_bytes = docs_fav.read_bytes()
                        except OSError as exc:
                            findings.append(f"docs/brand/favicon.svg: failed to read file: {exc}")
                        else:
                            if fav_bytes != docs_fav_bytes:
                                findings.append("Remotion Studio public/favicon.svg does not match docs/brand/favicon.svg")

        apple_entry = rem.get("apple_touch_icon_png") if isinstance(rem.get("apple_touch_icon_png"), dict) else {}
        apple_path = _safe_contained(
            root,
            str(apple_entry.get("path") or ""),
            "brand-manifest:remotion_studio_public.apple_touch_icon_png",
            findings,
        )
        if apple_path is not None:
            if apple_path.is_symlink():
                findings.append(f"Remotion Studio apple-touch-icon.png symlink forbidden: {apple_entry.get('path')}")
            elif not apple_path.is_file():
                findings.append(f"missing Remotion Studio apple-touch-icon.png: {apple_entry.get('path')}")
            else:
                try:
                    apple_bytes = apple_path.read_bytes()
                except OSError as exc:
                    findings.append(f"Remotion Studio public/apple-touch-icon.png: failed to read file: {exc}")
                else:
                    if hashlib.sha256(apple_bytes).hexdigest() != apple_entry.get("sha256"):
                        findings.append("Remotion Studio public/apple-touch-icon.png sha256 mismatch")
                    if _png_dimensions(apple_bytes) != (180, 180):
                        findings.append(f"Remotion Studio apple-touch-icon.png expected 180x180, got {_png_dimensions(apple_bytes)}")

    # 4. shared/brand-logos/registry.json & first-party Caliber v2.0 SVGs
    audited_first_party_svgs: set[Path] = set()
    reg_path = root / "shared" / "brand-logos" / "registry.json"
    reg = _read_json_dict(reg_path, "shared/brand-logos/registry.json", findings)
    if reg is not None:
        pol = reg.get("policy") if isinstance(reg.get("policy"), dict) else {}
        if pol.get("design_system") != "caliber-v2":
            findings.append(f"registry policy.design_system={pol.get('design_system')!r}, expected 'caliber-v2'")
        if pol.get("geometry_id") != "caliber-v1":
            findings.append(f"registry policy.geometry_id={pol.get('geometry_id')!r}, expected 'caliber-v1'")
        if str(pol.get("board_bg") or "").upper() != "#0F172A":
            findings.append(f"registry policy.board_bg={pol.get('board_bg')!r}, expected '#0F172A'")
        if str(pol.get("automatest_plate_bg") or "").upper() != "#FFFFFF":
            findings.append(f"registry policy.automatest_plate_bg={pol.get('automatest_plate_bg')!r}, expected '#FFFFFF'")

        fp = reg.get("first_party_brands") if isinstance(reg.get("first_party_brands"), dict) else {}
        logos_root = reg_path.parent
        for brand_key in FIRST_PARTY_CALIBER_BRANDS:
            binfo = fp.get(brand_key)
            if not isinstance(binfo, dict):
                findings.append(f"registry missing first_party_brands.{brand_key}")
                continue
            if binfo.get("geometry_id") != "caliber-v1":
                findings.append(f"registry first_party_brands.{brand_key}.geometry_id != 'caliber-v1'")
            is_shaft = brand_key == "shaft-engine"
            for vkey, vinfo in binfo.items():
                if not isinstance(vinfo, dict) or "file" not in vinfo or "sha256" not in vinfo:
                    continue
                target = _safe_contained(logos_root, str(vinfo["file"]), f"registry:{brand_key}.{vkey}", findings)
                if target is None:
                    continue
                if target.is_symlink():
                    findings.append(f"registry:{brand_key}.{vkey}: symlink forbidden ({vinfo['file']})")
                    continue
                if not target.is_file():
                    findings.append(f"registry:{brand_key}.{vkey}: missing {vinfo['file']}")
                    continue
                try:
                    target_bytes = target.read_bytes()
                except OSError as exc:
                    findings.append(f"registry:{brand_key}.{vkey}: failed to read file {vinfo['file']}: {exc}")
                    continue
                got_sha = hashlib.sha256(target_bytes).hexdigest()
                if got_sha != vinfo["sha256"]:
                    findings.append(f"registry:{brand_key}.{vkey}: sha256 mismatch for {vinfo['file']}")
                if target.suffix.lower() == ".svg":
                    audited_first_party_svgs.add(target.resolve())
                    findings.extend(
                        _audit_svg_tree(
                            target,
                            root,
                            is_shaft=is_shaft,
                            require_white_tile=True,
                            require_dual_region_lockup="lockup" in vkey,
                        )
                    )

        fp_dir = logos_root / "first-party"
        if fp_dir.is_dir() and not fp_dir.is_symlink():
            for fp_svg in sorted(fp_dir.rglob("*.svg")):
                if fp_svg.is_symlink():
                    continue
                fp_res = fp_svg.resolve()
                if fp_res not in audited_first_party_svgs:
                    rel_fp = fp_svg.relative_to(root).as_posix()
                    findings.append(f"registry: unlisted first-party SVG {rel_fp}")
                    audited_first_party_svgs.add(fp_res)
                    findings.extend(
                        _audit_svg_tree(
                            fp_svg,
                            root,
                            is_shaft="shaft-engine" in fp_svg.relative_to(fp_dir).parts,
                            require_white_tile=True,
                            require_dual_region_lockup="lockup" in fp_svg.stem,
                        )
                    )

    # 5. shared/brand/brand.json stays strictly OSS-neutral
    neutral_path = root / "shared" / "brand" / "brand.json"
    if neutral_path.is_symlink():
        findings.append("shared/brand/brand.json: symlink forbidden")
    elif not neutral_path.is_file():
        findings.append("missing shared/brand/brand.json")
    else:
        try:
            neutral = json.loads(neutral_path.read_text(encoding="utf-8"))
        except OSError as exc:
            findings.append(f"shared/brand/brand.json: failed to read file: {exc}")
            neutral = None
        except (ValueError, RecursionError) as exc:
            findings.append(f"shared/brand/brand.json: invalid JSON: {exc}")
            neutral = None
        if neutral is not None and not isinstance(neutral, dict):
            findings.append("shared/brand/brand.json: root must be object")
        elif isinstance(neutral, dict):
            if neutral.get("brandName") != "Example Studio":
                findings.append(f"shared/brand/brand.json brandName={neutral.get('brandName')!r}, expected 'Example Studio'")
            if neutral.get("shortName") != "DEMO":
                findings.append(f"shared/brand/brand.json shortName={neutral.get('shortName')!r}, expected 'DEMO'")
            raw_neutral = json.dumps(neutral).lower()
            for forbidden in ("drive_folder_id", "mohab", "omg-onemoregame", "one more game"):
                if forbidden in raw_neutral:
                    findings.append(f"shared/brand/brand.json contains non-neutral token {forbidden!r}")
            try:
                neutral_colors = _extract_colors(raw_neutral) | _extract_json_rgb_colors(neutral)
            except (ValueError, OverflowError, RecursionError) as exc:
                findings.append(f"shared/brand/brand.json: color audit error: {exc}")
                neutral_colors = set()
            for bad_hex in sorted(neutral_colors & BANNED_LEGACY_HEX):
                findings.append(f"shared/brand/brand.json: banned legacy hex {bad_hex} found")
            if SAPPHIRE in neutral_colors:
                findings.append(f"shared/brand/brand.json: forbidden Krypton Sapphire {SAPPHIRE} in Chaos* asset")

    # 6. Non-video templates, mentioned-tool SVGs, Remotion compositions & brand-kit examples
    root_resolved = root.resolve()
    for rel_dir, exts in _TEMPLATE_SCAN_SPECS:
        base = root / rel_dir
        if base.is_symlink():
            findings.append(f"{rel_dir}: symlink forbidden for Caliber-scanned directory")
            continue
        if not base.is_dir():
            continue
        for fpath in sorted(base.rglob("*")):
            rel_parts = fpath.relative_to(base).parts
            if any(part in ("node_modules", "tests", "__pycache__") for part in rel_parts):
                continue
            if fpath.is_symlink():
                rel_p = fpath.relative_to(root).as_posix()
                findings.append(f"{rel_p}: symlink forbidden under Caliber-scanned directory")
                continue
            if not fpath.is_file() or fpath.suffix.lower() not in exts:
                continue
            if fpath.name == "package-lock.json":
                continue
            try:
                fpath.resolve().relative_to(root_resolved)
            except (OSError, ValueError):
                rel_p = fpath.relative_to(root).as_posix()
                findings.append(f"{rel_p}: path escapes repository root")
                continue
            rel_p = fpath.relative_to(root).as_posix()
            is_extra_dark_svg = fpath.suffix.lower() == ".svg" and fpath.stem.casefold().endswith("-dark") and (
                fpath.resolve() not in audited_first_party_svgs
            )
            if fpath.suffix.lower() == ".svg":
                try:
                    text = fpath.read_text(encoding="utf-8")
                except UnicodeDecodeError as exc:
                    findings.append(f"{rel_p}: invalid UTF-8 in SVG: {exc}")
                    continue
                except OSError as exc:
                    findings.append(f"{rel_p}: failed to read file: {exc}")
                    continue
            else:
                try:
                    text = fpath.read_text(encoding="utf-8", errors="ignore")
                except OSError as exc:
                    findings.append(f"{rel_p}: failed to read file: {exc}")
                    continue
            extracted_colors = _extract_colors(text)
            if fpath.suffix.lower() == ".json":
                try:
                    parsed_json = json.loads(text)
                    extracted_colors |= _extract_json_rgb_colors(parsed_json)
                except (ValueError, OverflowError, RecursionError) as exc:
                    findings.append(f"{rel_p}: invalid JSON: {exc}")
                    continue
            hits = extracted_colors & BANNED_LEGACY_HEX
            if hits:
                findings.append(f"{rel_p}: banned legacy hex(es) {sorted(hits)} found")
            if rel_dir == "skills/brand-kit-manifest/templates" and SAPPHIRE in extracted_colors:
                findings.append(f"{rel_p}: forbidden Krypton Sapphire {SAPPHIRE} in brand-kit template")
            if is_extra_dark_svg:
                try:
                    tree = ET.fromstring(text)  # nosec B314 - repository brand SVGs only
                except ET.ParseError as exc:
                    findings.append(f"{rel_p}: invalid XML: {exc}")
                    continue
                _check_navy_dark_slab(tree, rel_p, findings)

    # 7. Caliber Duo v1.0.0 wide-header lockups (assets/brand/) and bundled WOFF2 subset (shared/fonts/caliber-duo/)
    if require_caliber_duo is None:
        check_duo = (
            root.resolve() == ROOT.resolve()
            or (root / "assets" / "brand").exists()
            or (root / "assets" / "brand").is_symlink()
            or (root / "shared" / "fonts" / "caliber-duo").exists()
            or (root / "shared" / "fonts" / "caliber-duo").is_symlink()
        )
    else:
        check_duo = require_caliber_duo
    if check_duo:
        findings.extend(_audit_caliber_duo_assets(root))

    # 8. Zero-CLS explicit dimensions on README/docs SVG <img> embeds
    findings.extend(_audit_zero_cls_markdown_svgs(root))

    return findings


def _read_woff2_u128(data: bytes, pos: int, label: str) -> tuple[int, int] | str:
    acc = 0
    for i in range(5):
        if pos >= len(data):
            return f"truncated WOFF2 {label}"
        b = data[pos]
        pos += 1
        if i == 0 and b == 0x80:
            return f"non-minimal UIntBase128 in WOFF2 {label}"
        if i == 4 and (b & 0x80):
            return f"UIntBase128 overflow in WOFF2 {label}"
        if i == 4 and acc > 0x01FFFFFF:
            return f"UIntBase128 exceeds uint32 in WOFF2 {label}"
        acc = (acc << 7) | (b & 0x7F)
        if not (b & 0x80):
            return acc, pos
    return f"unterminated UIntBase128 in WOFF2 {label}"


def _woff2_header_ok(data: bytes) -> str | None:
    """Validate the full 48-byte WOFF2 header, directory, and padding in pure stdlib.

    Brotli stream bytes are cryptographically locked by manifest SHA-256 so this
    CI gate stays zero-dependency (`test_setup_selfcontained.py`).
    """
    if len(data) < 48 or data[:4] != b"wOF2":
        return "invalid WOFF2 signature or truncated header"
    (
        _sig, flavor, length, num_tables, reserved, total_sfnt, total_comp,
        _maj, _min, meta_off, meta_len, meta_orig, priv_off, priv_len,
    ) = struct.unpack(">4sIIHHIIHHIIIII", data[:48])
    if flavor not in (0x00010000, 0x4F54544F):
        return f"invalid WOFF2 flavor 0x{flavor:08X}"
    if length != len(data):
        return f"WOFF2 header length {length} != actual {len(data)}"
    if len(data) % 4 != 0:
        return f"WOFF2 file length {len(data)} is not 4-byte aligned"
    if reserved != 0:
        return f"WOFF2 reserved header field must be 0, got {reserved}"
    if num_tables <= 0:
        return "WOFF2 has zero tables"
    if total_sfnt <= 0 or total_comp <= 0:
        return f"WOFF2 invalid total sizes (sfnt={total_sfnt}, comp={total_comp})"
    pos = 48
    for _ in range(num_tables):
        if pos >= len(data):
            return "truncated WOFF2 table directory"
        flags = data[pos]
        pos += 1
        tag_idx = flags & 0x3F
        if tag_idx == 63:
            if pos + 4 > len(data):
                return "truncated WOFF2 custom table tag"
            pos += 4
        orig_res = _read_woff2_u128(data, pos, "origLength")
        if isinstance(orig_res, str):
            return orig_res
        _orig_len, pos = orig_res
        tr_ver = (flags >> 6) & 0x03
        # glyf (10) & loca (11) include transformLength when tr_ver == 0; other tables when tr_ver != 0.
        if (tag_idx in (10, 11) and tr_ver == 0) or (tag_idx not in (10, 11) and tr_ver != 0):
            tr_res = _read_woff2_u128(data, pos, "transformLength")
            if isinstance(tr_res, str):
                return tr_res
            _tr_len, pos = tr_res
    end_comp = pos + total_comp
    if end_comp > len(data):
        return f"truncated WOFF2 compressed stream ({end_comp} > {len(data)})"
    pad = (-end_comp) % 4
    if end_comp + pad > len(data) or any(data[end_comp : end_comp + pad]):
        return f"invalid WOFF2 stream padding (expected {pad} zero bytes)"
    tail = end_comp + pad
    if meta_len == 0:
        if meta_off != 0 or meta_orig != 0:
            return "WOFF2 non-zero metadata offset/origLength with metaLength=0"
    else:
        meta_pad = (-tail) % 4
        if tail + meta_pad > len(data) or any(data[tail : tail + meta_pad]):
            return f"invalid WOFF2 pre-metadata padding (expected {meta_pad} zero bytes)"
        if meta_off != tail + meta_pad or meta_off + meta_len > len(data) or meta_orig <= 0:
            return "WOFF2 metadata block misaligned or out of bounds"
        tail = meta_off + meta_len
    if priv_len == 0:
        if priv_off != 0:
            return "WOFF2 non-zero privOffset with privLength=0"
    else:
        priv_pad = (-tail) % 4
        if tail + priv_pad > len(data) or any(data[tail : tail + priv_pad]):
            return f"invalid WOFF2 pre-private padding (expected {priv_pad} zero bytes)"
        if priv_off != tail + priv_pad or priv_off + priv_len > len(data):
            return "WOFF2 private block misaligned or out of bounds"
        tail = priv_off + priv_len
    final_pad = (-tail) % 4
    if tail + final_pad != len(data) or any(data[tail:]):
        return f"invalid WOFF2 trailing padding after last block ({tail} + {final_pad} != {len(data)})"
    return None


def _split_css_respecting_quotes(text: str, sep: str) -> tuple[list[str], bool]:
    parts: list[str] = []
    start = 0
    i = 0
    n = len(text)
    in_quote: str | None = None
    while i < n:
        ch = text[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
        elif ch in ("'", '"'):
            in_quote = ch
        elif ch == sep:
            parts.append(text[start:i])
            start = i + 1
        i += 1
    if in_quote is not None:
        return [], False
    parts.append(text[start:])
    return parts, True


def _extract_font_face_blocks(css_clean: str) -> tuple[list[str], str, bool]:
    """Extract top-level @font-face bodies outside CSS strings; fail closed on imbalance or nesting."""
    bodies: list[str] = []
    outside: list[str] = []
    i = 0
    n = len(css_clean)
    in_quote: str | None = None
    outer_depth = 0
    at_ff_re = re.compile(r"@font-face\s*\{", re.I)
    while i < n:
        ch = css_clean[i]
        if in_quote:
            outside.append(ch)
            if ch == "\\" and i + 1 < n:
                outside.append(css_clean[i + 1])
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            in_quote = ch
            outside.append(ch)
            i += 1
            continue
        m = (
            at_ff_re.match(css_clean, i)
            if i == 0 or not (css_clean[i - 1].isalnum() or css_clean[i - 1] in "_-")
            else None
        )
        if m:
            if outer_depth != 0:
                return [], "", False
            j = m.end()
            depth = 1
            bq: str | None = None
            while j < n and depth > 0:
                c2 = css_clean[j]
                if bq:
                    if c2 == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if c2 == bq:
                        bq = None
                elif c2 in ("'", '"'):
                    bq = c2
                elif c2 == "{":
                    return [], "", False
                elif c2 == "}":
                    depth -= 1
                j += 1
            if depth != 0 or bq is not None:
                return [], "", False
            bodies.append(css_clean[m.end() : j - 1])
            i = j
            continue
        if ch == "{":
            outer_depth += 1
        elif ch == "}":
            outer_depth -= 1
            if outer_depth < 0:
                return [], "", False
        outside.append(ch)
        i += 1
    if in_quote is not None or outer_depth != 0:
        return [], "", False
    return bodies, "".join(outside), True


_MONO_VAL_RE = re.compile(
    r"^(['\"])JetBrains Mono\1(?:\s*,\s*(?:'[^'\s][^'\r\n\f]*'|\"[^\"\s][^\"\r\n\f]*\"|[A-Za-z0-9_-]+(?:\s+[A-Za-z0-9_-]+)*))*\Z"
)
_CSS_IDENT = r"(?:--|-?[A-Za-z_])[A-Za-z0-9_-]*"
_CSS_LAYER_NAME = rf"{_CSS_IDENT}(?:\.{_CSS_IDENT})*"
_CSS_STMT_AT_RE = re.compile(
    rf"^@(?:charset\s+(['\"])[A-Za-z0-9._-]+\1"
    rf"|namespace\s+(?:{_CSS_IDENT}\s+)?(['\"])[^'\"\r\n\f]+\2"
    rf"|layer\s+{_CSS_LAYER_NAME}(?:\s*,\s*{_CSS_LAYER_NAME})*)\Z",
    re.I,
)
_CSS_FONT_FACE_AT_RE = re.compile(r"^@font-face\Z", re.I)
_CSS_PROPERTY_AT_RE = re.compile(r"^@property(?:\s|$)", re.I)
_CSS_CUSTOM_PROP_RE = re.compile(r"^--[A-Za-z0-9_-]+\Z")
_CSS_PROP_SYNTAX_RE = re.compile(r"^(['\"])[^'\"\r\n\f]+\1\Z")


def _scan_css_mono_decls(css: str, *, is_top: bool, root_mono: list[str], all_mono: list[str]) -> bool:
    i = 0
    n = len(css)
    in_quote: str | None = None
    seg_start = 0
    seen_non_charset = False
    seen_rule = False
    while i < n:
        ch = css[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            in_quote = ch
            i += 1
            continue
        if ch == ";":
            seg = css[seg_start:i].strip()
            if not seg or not _CSS_STMT_AT_RE.match(seg):
                return False
            seg_low = seg.lower()
            if seg_low.startswith("@charset"):
                if not is_top or seen_non_charset:
                    return False
                seen_non_charset = True
            elif seg_low.startswith("@namespace"):
                if not is_top or seen_rule:
                    return False
                seen_non_charset = True
            else:
                seen_non_charset = True
                seen_rule = True
            seg_start = i + 1
            i += 1
            continue
        if ch == "}":
            return False
        if ch == "{":
            seen_non_charset = True
            seen_rule = True
            sel = css[seg_start:i].strip()
            if not sel:
                return False
            j = i + 1
            depth = 1
            bq: str | None = None
            nested = False
            while j < n and depth > 0:
                c2 = css[j]
                if bq:
                    if c2 == "\\" and j + 1 < n:
                        j += 2
                        continue
                    if c2 == bq:
                        bq = None
                elif c2 in ("'", '"'):
                    bq = c2
                elif c2 == "{":
                    nested = True
                    depth += 1
                elif c2 == "}":
                    depth -= 1
                j += 1
            if depth != 0 or bq is not None:
                return False
            body = css[i + 1 : j - 1]
            if sel.startswith("@"):
                if _CSS_FONT_FACE_AT_RE.match(sel):
                    if not is_top or nested:
                        return False
                    parts, ok = _split_css_respecting_quotes(body, ";")
                    if not ok:
                        return False
                    for part in parts:
                        s = part.strip()
                        if not s:
                            continue
                        if s.startswith("@") or ":" not in s:
                            return False
                        k, _v = s.split(":", 1)
                        if k.strip() == "--caliber-font-mono":
                            return False
                elif _CSS_PROPERTY_AT_RE.match(sel):
                    if not is_top or nested:
                        return False
                    tokens = sel.split()
                    if len(tokens) != 2 or not _CSS_CUSTOM_PROP_RE.match(tokens[1]):
                        return False
                    parts, ok = _split_css_respecting_quotes(body, ";")
                    if not ok:
                        return False
                    seen_desc: set[str] = set()
                    for part in parts:
                        s = part.strip()
                        if not s:
                            continue
                        if ":" not in s:
                            return False
                        k, v = s.split(":", 1)
                        key = k.strip().lower()
                        val = v.strip()
                        if key not in ("syntax", "inherits", "initial-value") or key in seen_desc:
                            return False
                        seen_desc.add(key)
                        if key == "syntax":
                            if not _CSS_PROP_SYNTAX_RE.match(val):
                                return False
                        elif key == "inherits":
                            if val.lower() not in ("true", "false"):
                                return False
                        elif tokens[1] == "--caliber-font-mono":
                            all_mono.append(val)
                        else:
                            colon_parts, cok = _split_css_respecting_quotes(val, ":")
                            if not val or not cok or len(colon_parts) > 1:
                                return False
                elif not _scan_css_mono_decls(body, is_top=False, root_mono=root_mono, all_mono=all_mono):
                    return False
            else:
                if nested:
                    return False
                sel_parts, sel_ok = _split_css_respecting_quotes(sel, ",")
                if not sel_ok or any(not sp.strip() for sp in sel_parts):
                    return False
                is_root = is_top and any(sp.strip().lower() == ":root" for sp in sel_parts)
                parts, ok = _split_css_respecting_quotes(body, ";")
                if not ok:
                    return False
                for part in parts:
                    s = part.strip()
                    if not s or ":" not in s:
                        continue
                    k, v = s.split(":", 1)
                    if k.strip() == "--caliber-font-mono":
                        val = v.strip()
                        all_mono.append(val)
                        if is_root:
                            root_mono.append(val)
            seg_start = j
            i = j
            continue
        i += 1
    return in_quote is None and not css[seg_start:].strip()


def _has_root_mono_jetbrains(outside_css: str) -> bool:
    """Verify top-level `:root` sets `--caliber-font-mono` and no rule overrides it."""
    root_mono: list[str] = []
    all_mono: list[str] = []
    if not _scan_css_mono_decls(outside_css, is_top=True, root_mono=root_mono, all_mono=all_mono):
        return False
    return bool(root_mono) and all(_MONO_VAL_RE.match(v) for v in all_mono)


def _svg_inline_props(el: ET.Element) -> dict[str, str]:
    props: dict[str, str] = {}
    for k, v in el.attrib.items():
        lk = k.rsplit("}", 1)[-1].lower()
        if lk in ("display", "visibility", "opacity", "fill", "fill-opacity", "stroke", "stroke-width", "stroke-opacity"):
            props[lk] = str(v).strip()
    raw_style = str(el.attrib.get("style") or "")
    if raw_style:
        no_cmt, ok = _strip_css_comments(raw_style)
        if ok:
            parts, qok = _split_css_respecting_quotes(no_cmt, ";")
            if qok:
                for part in parts:
                    if ":" in part:
                        pk, pv = part.split(":", 1)
                        pk_l = pk.strip().lower()
                        if pk_l in ("display", "visibility", "opacity", "fill", "fill-opacity", "stroke", "stroke-width", "stroke-opacity"):
                            props[pk_l] = _CSS_IMPORTANT_RE.sub("", pv.strip()).strip()
    return props


def _positive_alpha(raw: str) -> bool:
    s = str(raw or "").strip()
    if not s:
        return True
    try:
        val = float(s[:-1]) / 100.0 if s.endswith("%") else float(s)
    except ValueError:
        return False
    return math.isfinite(val) and val > 0.0


def _svg_node_hidden(props: dict[str, str]) -> bool:
    return (
        props.get("display", "").lower() == "none"
        or props.get("visibility", "").lower() in ("hidden", "collapse")
        or not _positive_alpha(props.get("opacity", "1"))
    )


def _element_has_visible_path(el: ET.Element, parent_hidden: bool = False) -> bool:
    props = _svg_inline_props(el)
    if parent_hidden or _svg_node_hidden(props):
        return False
    if el.tag.rsplit("}", 1)[-1] == "path":
        if (
            (el.attrib.get("d") or "").strip()
            and props.get("fill", "").lower() != "none"
            and _positive_alpha(props.get("fill-opacity", "1"))
        ):
            return True
    return any(_element_has_visible_path(ch, False) for ch in el)


def _tree_has_visible_keyline(el: ET.Element, expected_keyline: str, parent_hidden: bool = False) -> bool:
    props = _svg_inline_props(el)
    if parent_hidden or _svg_node_hidden(props):
        return False
    if (
        el.tag.rsplit("}", 1)[-1] == "rect"
        and props.get("stroke", "").upper() == expected_keyline
        and _positive_stroke_width(props.get("stroke-width", ""))
        and _positive_alpha(props.get("stroke-opacity", "1"))
    ):
        return True
    return any(_tree_has_visible_keyline(ch, expected_keyline, False) for ch in el)


def _positive_stroke_width(raw: str) -> bool:
    s = str(raw or "").strip().lower()
    if s.endswith("px"):
        s = s[:-2].strip()
    try:
        return math.isfinite(float(s)) and float(s) > 0
    except ValueError:
        return False


def _audit_caliber_duo_assets(root: Path) -> list[str]:
    findings: list[str] = []
    # 7a. assets/brand/ wide-header lockups
    ab_dir = root / "assets" / "brand"
    if ab_dir.is_symlink():
        findings.append("assets/brand: symlink forbidden")
    elif not ab_dir.is_dir():
        findings.append("missing assets/brand directory")
    else:
        for svg_name, expected_keyline in sorted(_CALIBER_DUO_LOCKUPS.items()):
            svg_p = ab_dir / svg_name
            rel_p = f"assets/brand/{svg_name}"
            if svg_p.is_symlink():
                findings.append(f"{rel_p}: symlink forbidden")
                continue
            if not svg_p.is_file():
                findings.append(f"missing {rel_p}")
                continue
            svg_findings = _audit_svg_tree(
                svg_p,
                root,
                is_shaft=False,
                expected_product=None,
                require_white_tile=True,
                require_dual_region_lockup=False,
                require_zero_cls_dims=True,
            )
            findings.extend(svg_findings)
            if any(f.startswith(f"{rel_p}: failed to read file:") for f in svg_findings):
                continue
            try:
                tree = ET.fromstring(svg_p.read_text(encoding="utf-8"))  # nosec B314
            except (UnicodeDecodeError, ET.ParseError):
                continue
            except OSError as exc:
                findings.append(f"{rel_p}: failed to read file: {exc}")
                continue
            if tree.attrib.get("viewBox") != "0 0 876.8 240":
                findings.append(f"{rel_p}: viewBox={tree.attrib.get('viewBox')!r}, expected '0 0 876.8 240'")
            if tree.attrib.get("role") != "img" or tree.attrib.get("aria-label") != "Chaos Cut":
                findings.append(f"{rel_p}: expected role='img' and aria-label='Chaos Cut'")
            groups = [ch for ch in tree if ch.tag.rsplit("}", 1)[-1] == "g"]
            root_hidden = _svg_node_hidden(_svg_inline_props(tree))
            groups_with_path = [g for g in groups if _element_has_visible_path(g, root_hidden)]
            if len(groups_with_path) < 2:
                findings.append(f"{rel_p}: lockup missing tile/wordmark dual-region vector groups")
            if not _tree_has_visible_keyline(tree, expected_keyline):
                findings.append(f"{rel_p}: missing expected visible keyline stroke {expected_keyline}")
        for extra in sorted(ab_dir.rglob("*")):
            rel_extra = extra.relative_to(root).as_posix()
            if extra.is_symlink():
                findings.append(f"{rel_extra}: symlink forbidden")
            elif extra.is_dir():
                findings.append(f"assets/brand: unexpected subdirectory {rel_extra}")
            elif extra.is_file() and extra.relative_to(ab_dir).as_posix() not in _CALIBER_DUO_LOCKUPS:
                findings.append(f"assets/brand: unlisted asset {rel_extra}")

    # 7b. shared/fonts/caliber-duo/ manifest, WOFF2 subset, pendingUpstream, and stylesheet
    fd_dir = root / "shared" / "fonts" / "caliber-duo"
    if fd_dir.is_symlink():
        findings.append("shared/fonts/caliber-duo: symlink forbidden")
        return findings
    if not fd_dir.is_dir():
        findings.append("missing shared/fonts/caliber-duo directory")
        return findings
    for entry in sorted(fd_dir.rglob("*")):
        rel_entry = entry.relative_to(root).as_posix()
        if entry.is_symlink():
            findings.append(f"{rel_entry}: symlink forbidden")
        elif entry.is_dir():
            findings.append(f"shared/fonts/caliber-duo: unexpected subdirectory {rel_entry}")
        elif entry.is_file() and entry.relative_to(fd_dir).as_posix() not in _CALIBER_DUO_ALLOWED_DIR_FILES:
            findings.append(f"shared/fonts/caliber-duo: unlisted file {rel_entry}")

    man = _read_json_dict(fd_dir / "caliber-duo-font-manifest.json", "shared/fonts/caliber-duo/caliber-duo-font-manifest.json", findings)
    expected_faces: set[tuple[str, int, str]] = set()
    if man is not None:
        if man.get("schema") != "caliber-font-manifest/v1":
            findings.append(f"caliber-duo manifest schema={man.get('schema')!r}, expected 'caliber-font-manifest/v1'")
        if man.get("geometry") != "caliber-v1" or man.get("fontSuiteId") != "caliber-duo-v1":
            findings.append("caliber-duo manifest geometry/fontSuiteId mismatch")
        if man.get("license") != "MIT OR OFL-1.1":
            findings.append(f"caliber-duo manifest license={man.get('license')!r}, expected 'MIT OR OFL-1.1'")
        names = (man.get("namingAndCasingRule") or {}).get("canonicalNames") if isinstance(man.get("namingAndCasingRule"), dict) else {}
        if not isinstance(names, dict) or names.get("chaos-cut") != "Chaos Cut":
            findings.append("caliber-duo manifest canonicalNames['chaos-cut'] must be 'Chaos Cut'")
        pending_present = "pendingUpstream" in man
        pending = man.get("pendingUpstream")
        corrupt_files: set[str] = set()
        missing_ttfs: set[str] = set()
        if pending_present:
            if not isinstance(pending, dict):
                findings.append("caliber-duo manifest invalid pendingUpstream object")
            else:
                unknown_pending = sorted(set(pending) - {"sourceFolderId", "corruptWoff2", "missingTtfMasters"})
                if unknown_pending:
                    findings.append(f"caliber-duo manifest pendingUpstream has unknown keys: {unknown_pending}")
                if "sourceFolderId" in pending and (not isinstance(pending["sourceFolderId"], str) or not pending["sourceFolderId"].strip()):
                    findings.append("caliber-duo manifest pendingUpstream.sourceFolderId must be non-empty string")
                if "corruptWoff2" in pending:
                    raw_corrupt = pending.get("corruptWoff2")
                    if not isinstance(raw_corrupt, list):
                        findings.append("caliber-duo manifest pendingUpstream.corruptWoff2 must be a list of objects")
                    else:
                        for item in raw_corrupt:
                            if not isinstance(item, dict) or not isinstance(item.get("file"), str) or not item["file"].strip():
                                findings.append("caliber-duo manifest pendingUpstream.corruptWoff2 entry must be object with non-empty 'file'")
                            else:
                                corrupt_files.add(item["file"].strip())
                if "missingTtfMasters" in pending:
                    raw_missing = pending.get("missingTtfMasters")
                    if not isinstance(raw_missing, list):
                        findings.append("caliber-duo manifest pendingUpstream.missingTtfMasters must be a list of strings")
                    else:
                        for item in raw_missing:
                            if not isinstance(item, str) or not item.strip():
                                findings.append("caliber-duo manifest pendingUpstream.missingTtfMasters entry must be non-empty string")
                            else:
                                missing_ttfs.add(item.strip())
                if not corrupt_files and not missing_ttfs:
                    findings.append("caliber-duo manifest pendingUpstream must not be empty")
        for bad_name in sorted(corrupt_files | missing_ttfs):
            cand = _safe_contained(fd_dir, bad_name, "caliber-duo pendingUpstream", findings)
            if cand is not None and (cand.exists() or cand.is_symlink()):
                findings.append(f"shared/fonts/caliber-duo/{bad_name}: pendingUpstream corrupt/missing file must not be committed")

        fonts_list = man.get("fonts")
        if not isinstance(fonts_list, list):
            findings.append("caliber-duo manifest 'fonts' must be a list")
            fonts_list = []
        declared_woff2: set[str] = set()
        declared_ttf: set[str] = set()
        seen_woff2_cf: set[str] = set()
        seen_ttf_cf: set[str] = set()
        for fentry in fonts_list:
            if not isinstance(fentry, dict):
                findings.append("caliber-duo manifest contains non-object font entry")
                continue
            fam = fentry.get("family")
            if not isinstance(fam, str) or not fam.strip():
                findings.append(f"caliber-duo manifest font entry missing valid family: {fentry!r}")
                continue
            raw_weight = fentry.get("weight")
            if isinstance(raw_weight, bool) or not isinstance(raw_weight, int) or not (100 <= raw_weight <= 900):
                findings.append(f"caliber-duo manifest invalid font weight {raw_weight!r} for {fam!r}")
                continue
            wobj = fentry.get("woff2")
            if not isinstance(wobj, dict):
                findings.append(f"caliber-duo manifest font entry {fam!r} missing woff2 object")
                continue
            raw_fname = wobj.get("file")
            if not isinstance(raw_fname, str) or not raw_fname.strip():
                findings.append(f"caliber-duo manifest font entry {fam!r} missing woff2.file")
                continue
            fname = raw_fname.strip()
            if fname.casefold() in seen_woff2_cf:
                findings.append(f"caliber-duo manifest duplicate woff2.file {fname!r}")
            seen_woff2_cf.add(fname.casefold())
            if fname not in corrupt_files:
                declared_woff2.add(fname)
                wp = _safe_contained(fd_dir, fname, f"caliber-duo:{fname}", findings)
                if wp is not None and not wp.is_symlink():
                    if not wp.is_file():
                        findings.append(f"missing shared/fonts/caliber-duo/{fname}")
                    else:
                        try:
                            raw = wp.read_bytes()
                        except OSError as exc:
                            findings.append(f"shared/fonts/caliber-duo/{fname}: failed to read file: {exc}")
                        else:
                            if type(wobj.get("bytes")) is not int or len(raw) != wobj.get("bytes"):
                                findings.append(f"shared/fonts/caliber-duo/{fname}: bytes={len(raw)}, expected {wobj.get('bytes')}")
                            got_sha = hashlib.sha256(raw).hexdigest()
                            if got_sha != wobj.get("sha256"):
                                findings.append(f"shared/fonts/caliber-duo/{fname}: sha256 mismatch")
                            woff_err = _woff2_header_ok(raw)
                            if woff_err:
                                findings.append(f"shared/fonts/caliber-duo/{fname}: {woff_err}")
                            expected_faces.add((fam.strip(), raw_weight, f"./{fname}"))
            tobj = fentry.get("ttf")
            if tobj is None:
                if not pending_present:
                    findings.append(f"caliber-duo manifest font entry {fam!r} ({raw_weight}) missing ttf object")
            elif not isinstance(tobj, dict):
                findings.append(f"caliber-duo manifest font entry {fam!r} has invalid ttf object")
            else:
                raw_tname = tobj.get("file")
                if not isinstance(raw_tname, str) or not raw_tname.strip():
                    findings.append(f"caliber-duo manifest font entry {fam!r} missing ttf.file")
                else:
                    tname = raw_tname.strip()
                    if tname.casefold() in seen_ttf_cf:
                        findings.append(f"caliber-duo manifest duplicate ttf.file {tname!r}")
                    seen_ttf_cf.add(tname.casefold())
                    if tname not in missing_ttfs:
                        declared_ttf.add(tname)
                        tp = _safe_contained(fd_dir, tname, f"caliber-duo:{tname}", findings)
                        if tp is not None and not tp.is_symlink():
                            if not tp.is_file():
                                findings.append(f"missing shared/fonts/caliber-duo/{tname}")
                            else:
                                try:
                                    traw = tp.read_bytes()
                                except OSError as exc:
                                    findings.append(f"shared/fonts/caliber-duo/{tname}: failed to read file: {exc}")
                                else:
                                    if type(tobj.get("bytes")) is not int or len(traw) != tobj.get("bytes"):
                                        findings.append(f"shared/fonts/caliber-duo/{tname}: bytes={len(traw)}, expected {tobj.get('bytes')}")
                                    if hashlib.sha256(traw).hexdigest() != tobj.get("sha256"):
                                        findings.append(f"shared/fonts/caliber-duo/{tname}: sha256 mismatch")
                                    if len(traw) < 12 or traw[:4] != b"\x00\x01\x00\x00":
                                        findings.append(f"shared/fonts/caliber-duo/{tname}: invalid TrueType magic")
        if not expected_faces:
            findings.append("caliber-duo manifest declares no verified non-pending WOFF2 faces")
        if not pending_present and len(fonts_list) != 4:
            findings.append(f"caliber-duo manifest expected 4 font entries, got {len(fonts_list)}")
        if (declared_woff2 | corrupt_files) != _CALIBER_DUO_WOFF2_FILES:
            findings.append(f"caliber-duo manifest woff2 coverage {sorted(declared_woff2 | corrupt_files)} != {sorted(_CALIBER_DUO_WOFF2_FILES)}")
        if (declared_ttf | missing_ttfs) != _CALIBER_DUO_TTF_FILES:
            findings.append(f"caliber-duo manifest ttf coverage {sorted(declared_ttf | missing_ttfs)} != {sorted(_CALIBER_DUO_TTF_FILES)}")
        for disk_woff in sorted(fd_dir.glob("*.woff2")):
            if not disk_woff.is_symlink() and disk_woff.name not in declared_woff2 and disk_woff.name not in corrupt_files:
                findings.append(f"shared/fonts/caliber-duo/{disk_woff.name}: undeclared orphan WOFF2 file")
        for disk_ttf in sorted(fd_dir.glob("*.ttf")):
            if not disk_ttf.is_symlink() and disk_ttf.name not in declared_ttf and disk_ttf.name not in missing_ttfs:
                findings.append(f"shared/fonts/caliber-duo/{disk_ttf.name}: undeclared orphan TTF file")

    css_p = fd_dir / "caliber-duo.css"
    if css_p.is_symlink():
        findings.append("shared/fonts/caliber-duo/caliber-duo.css: symlink forbidden")
    elif not css_p.is_file():
        findings.append("missing shared/fonts/caliber-duo/caliber-duo.css")
    else:
        try:
            css_raw = css_p.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            findings.append(f"caliber-duo.css: invalid UTF-8: {exc}")
            return findings
        except OSError as exc:
            findings.append(f"caliber-duo.css: failed to read file: {exc}")
            return findings
        if "SPDX-License-Identifier: MIT OR OFL-1.1" not in css_raw:
            findings.append("caliber-duo.css: missing SPDX-License-Identifier: MIT OR OFL-1.1")
        css_clean, css_ok = _strip_css_comments(css_raw)
        if not css_ok:
            findings.append("caliber-duo.css: malformed or unclosed CSS comment/string")
        else:
            if "\\" in css_clean:
                findings.append("caliber-duo.css: forbidden CSS backslash escape")
            bodies, outside_css, ff_ok = _extract_font_face_blocks(css_clean)
            if not ff_ok:
                findings.append("caliber-duo.css: malformed, nested, or unclosed @font-face block")
                return findings
            if re.search(r"@import\b", css_clean, re.I):
                findings.append("caliber-duo.css: forbidden @import rule")
            bad_css_uri = _find_forbidden_uri(css_clean)
            if bad_css_uri or re.search(r"['\"]\s*//", css_clean):
                findings.append(f"caliber-duo.css: forbidden URI scheme {bad_css_uri or '//'}")
            if _CALIBER_DUO_URL_RE.search(outside_css):
                findings.append("caliber-duo.css: unexpected url(...) outside @font-face")
            if not _has_root_mono_jetbrains(css_clean):
                findings.append("caliber-duo.css: --caliber-font-mono must preserve 'JetBrains Mono'")
            seen_faces: set[tuple[str, int, str]] = set()
            src_re = re.compile(r"^url\(\s*(?:'([^']+)'|\"([^\"]+)\"|([^)\s\"']+))\s*\)\s*format\(\s*(?:'woff2'|\"woff2\")\s*\)$", re.I)
            fam_re = re.compile(r"^['\"]([^'\"]+)['\"]$")
            for body in bodies:
                parts, split_ok = _split_css_respecting_quotes(body, ";")
                if not split_ok:
                    findings.append("caliber-duo.css: unclosed quote in @font-face block")
                    continue
                decls: dict[str, str] = {}
                bad_block = False
                for part in parts:
                    s = part.strip()
                    if not s:
                        continue
                    if ":" not in s:
                        findings.append(f"caliber-duo.css: malformed @font-face declaration {s!r}")
                        bad_block = True
                        break
                    k, v = s.split(":", 1)
                    key = k.strip().lower()
                    val = v.strip()
                    if key in decls:
                        findings.append(f"caliber-duo.css: duplicate @font-face property {key!r}")
                        bad_block = True
                        break
                    decls[key] = val
                if bad_block:
                    continue
                req_keys = {"font-family", "font-weight", "font-style", "font-display", "src"}
                if set(decls) != req_keys:
                    findings.append(f"caliber-duo.css: @font-face properties {sorted(decls)} != {sorted(req_keys)}")
                    continue
                fm = fam_re.fullmatch(decls["font-family"])
                if not fm:
                    findings.append(f"caliber-duo.css: invalid font-family {decls['font-family']!r}")
                    continue
                if not re.fullmatch(r"\d{3}", decls["font-weight"]) or not (100 <= int(decls["font-weight"]) <= 900):
                    findings.append(f"caliber-duo.css: invalid font-weight {decls['font-weight']!r}")
                    continue
                if decls["font-style"].lower() != "normal" or decls["font-display"].lower() != "swap":
                    findings.append("caliber-duo.css: expected font-style: normal and font-display: swap")
                    continue
                sm = src_re.fullmatch(decls["src"])
                if not sm:
                    findings.append(f"caliber-duo.css: invalid or multi-source src {decls['src']!r}")
                    continue
                uval = (sm.group(1) or sm.group(2) or sm.group(3) or "").strip()
                bad_uri = _find_forbidden_uri(uval)
                if bad_uri or uval.startswith("//") or not uval.startswith("./") or "/" in uval[2:] or "\\" in uval or not uval.endswith(".woff2"):
                    findings.append(f"caliber-duo.css: non-local or invalid font url({uval!r})")
                    continue
                face = (fm.group(1), int(decls["font-weight"]), uval)
                if face in seen_faces:
                    findings.append(f"caliber-duo.css: duplicate @font-face declaration {face!r}")
                seen_faces.add(face)
            if seen_faces != expected_faces:
                findings.append(f"caliber-duo.css: @font-face set {sorted(seen_faces)} != manifest {sorted(expected_faces)}")
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    findings = audit_caliber_brand(args.root)
    if findings:
        for item in findings:
            print(f"FAIL: {item}", file=sys.stderr)
        return 1
    print("OK: ChaosCut Caliber Design System v2.0 (caliber-v1) brand audit passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
