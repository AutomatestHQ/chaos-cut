#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Shift-Left Official Brand & Mentioned-Tool Logo Authenticity Validator (video-producer v4.1+).

Enforces:
  1. Official-Logo-Only Authenticity (Zero Stand-Ins / Placeholders):
     Every first-party brand (Automatest, ChaosEngine, SHAFT Engine) and every spoken/mentioned
     tool or platform MUST resolve to its pinned official SVG/PNG mark from
     `shared/brand-logos/registry.json`. Tools marked `no_official_mark_exists` or
     `official_mark_unavailable` cannot render a logo (typography badge allowed only when the
     registry sets `typography_badge_allowed: true`). Synthetic SVG stand-ins fail with rc=2.
  2. Mentioned-Only Firewall (fail closed):
     Zero unspoken third-party or sibling brand logos appear in beats/cuts where not spoken aloud.
     Beats with empty spoken_text/spoken_summary FAIL when showing a mentioned-tool logo unless
     explicitly marked `no_voice: true` with a non-empty `no_voice_reason`.
  3. Automatest White-Plate Integrity:
     Automatest wordmark must not be rendered raw-on-dark without its registry-defined white plate
     and 1h clear space, and must be wrapped inside OfficialAutomatestWhitePlateBug or a plate
     container element setting the plate background colour.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_REGISTRY = REPO_ROOT / "shared" / "brand-logos" / "registry.json"
BRAND_MARK_RE = re.compile(
    r"\b(chaosengine|chaos\s*terminal|chaos\s*control|chaos\s*cut|chaos\s*hub|shaft(?:\s*engine)?|automatest)\b",
    re.IGNORECASE,
)
SYNTHETIC_SHAPE_RE = re.compile(r"<(?:polygon|circle|rect|ellipse|path)\b", re.IGNORECASE)
PLATE_TOKEN_RE = re.compile(
    r"\b(?:plate_?bg|plate_?background|white_?plate(?:_?bg)?|automatest_?plate(?:_?bg)?)\b",
    re.IGNORECASE,
)
PLATE_CONTAINER_TAGS = {"div", "span", "section", "header", "figure", "aside"}


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def _normalize_token(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def _is_mark_unavailable(tinfo: dict[str, Any]) -> bool:
    return tinfo.get("no_official_mark_exists") is True or tinfo.get("official_mark_unavailable") is True


def _has_valid_no_voice_exemption(beat: dict[str, Any]) -> bool:
    return beat.get("no_voice") is True and bool(str(beat.get("no_voice_reason") or "").strip())


def _expected_automatest_plate_bg(reg: dict[str, Any], brand_kit: dict[str, Any]) -> str:
    policy = reg.get("policy") or {}
    auto = (reg.get("first_party_brands") or {}).get("automatest") or {}
    val = (
        auto.get("plate_background")
        or policy.get("automatest_plate_bg")
        or (brand_kit.get("automatest_wordmark") or {}).get("plate_background")
        or ""
    )
    return str(val).strip().upper()


def _build_brand_filename_re(reg: dict[str, Any]) -> re.Pattern[str]:
    tokens: set[str] = {
        "automatest",
        "chaosengine",
        "chaosterminal",
        "chaos terminal",
        "chaoscontrol",
        "chaos control",
        "chaoscut",
        "chaos cut",
        "chaoshub",
        "chaos hub",
        "shaft",
        "shaft engine",
    }
    for brand_id in (reg.get("first_party_brands") or {}):
        nt = _normalize_token(str(brand_id))
        if len(nt) >= 3:
            tokens.add(nt)
    for tool_id, tinfo in (reg.get("mentioned_tools") or {}).items():
        nt = _normalize_token(str(tool_id))
        if len(nt) >= 3:
            tokens.add(nt)
        if isinstance(tinfo, dict) and tinfo.get("display_name"):
            nd = _normalize_token(str(tinfo["display_name"]))
            if len(nd) >= 3:
                tokens.add(nd)
    escaped = sorted((re.escape(t) for t in tokens), key=len, reverse=True)
    return re.compile(r"\b(?:" + "|".join(escaped) + r")\b", re.IGNORECASE)


def _strip_ts_comments(src: str) -> str:
    """Strip // and /* ... */ comments while preserving string literals."""
    out: list[str] = []
    i = 0
    n = len(src)
    in_quote: str | None = None
    while i < n:
        ch = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if in_quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(nxt)
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'", "`"):
            in_quote = ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and src[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < n and not (src[i] == "*" and src[i + 1] == "/"):
                if src[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _plate_literal_values(expected_plate_bg: str) -> set[str]:
    vals: set[str] = set()
    if not expected_plate_bg:
        return vals
    upper = expected_plate_bg.strip().upper()
    vals.add(upper)
    hx = upper.lstrip("#")
    if len(hx) == 6 and hx[0] == hx[1] and hx[2] == hx[3] and hx[4] == hx[5]:
        vals.add("#" + hx[0] + hx[2] + hx[4])
    if hx == "F" * 6:
        vals.add("WHITE")
    return vals


def _attrs_define_white_plate(tag_name: str, attrs: str, expected_plate_bg: str) -> bool:
    if tag_name == "OfficialAutomatestWhitePlateBug":
        return True
    low_tag = tag_name.lower()
    if low_tag not in PLATE_CONTAINER_TAGS and "plate" not in low_tag:
        return False
    allowed_literals = _plate_literal_values(expected_plate_bg)
    for m in re.finditer(r"\bbackground(?:Color)?\s*:\s*([^,}\n]+)", attrs):
        val = m.group(1).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'", "`"):
            if val[1:-1].strip().upper() in allowed_literals:
                return True
        if PLATE_TOKEN_RE.search(val):
            return True
    return False


def _scan_jsx_tag_end(src: str, start: int) -> int | None:
    """Starting just after `<TagName`, find the index of the closing `>` balancing braces and quotes."""
    i = start
    n = len(src)
    brace_depth = 0
    in_quote: str | None = None
    while i < n:
        ch = src[i]
        if in_quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_quote:
                in_quote = None
            i += 1
            continue
        if ch in ('"', "'", "`"):
            in_quote = ch
            i += 1
            continue
        if ch == "{":
            brace_depth += 1
            i += 1
            continue
        if ch == "}":
            if brace_depth > 0:
                brace_depth -= 1
            i += 1
            continue
        if ch == ">" and brace_depth == 0:
            return i
        i += 1
    return None


def _check_wordmark_white_plate_in_tsx(
    tsx: Path,
    txt: str,
    expected_plate_bg: str,
    errors: list[str],
) -> None:
    """Verify every wordmark-clean.png usage in TSX is wrapped inside a valid white-plate element."""
    clean = _strip_ts_comments(txt)
    if "wordmark-clean.png" not in clean:
        return

    stack: list[tuple[str, str]] = []
    i = 0
    n = len(clean)
    checked_any = False

    while i < n:
        if clean[i] == "<":
            # Closing tag </TagName>
            cm = re.match(r"</\s*([A-Za-z][A-Za-z0-9_.]*)\s*>", clean[i:])
            if cm:
                closing = cm.group(1)
                for idx in range(len(stack) - 1, -1, -1):
                    if stack[idx][0] == closing:
                        del stack[idx:]
                        break
                i += cm.end()
                continue

            # Opening or self-closing JSX tag <TagName ...> (skip TS generics preceded by ident/./)/])
            prev_ch = clean[i - 1] if i > 0 else " "
            om = re.match(r"<([A-Za-z][A-Za-z0-9_.]*)(?=[\s/>])", clean[i:])
            if om and not re.match(r"[A-Za-z0-9_.)\]]", prev_ch):
                tag_name = om.group(1)
                end_idx = _scan_jsx_tag_end(clean, i + om.end())
                if end_idx is not None:
                    tag_body = clean[i + om.end() : end_idx]
                    self_closing = tag_body.rstrip().endswith("/")
                    attrs = tag_body.rstrip()[:-1] if self_closing else tag_body
                    if "wordmark-clean.png" in attrs:
                        checked_any = True
                        parent = stack[-1] if stack else None
                        if not parent or not _attrs_define_white_plate(parent[0], parent[1], expected_plate_bg):
                            errors.append(
                                f"Automatest raw-on-dark violation in {tsx}: wordmark-clean.png must be rendered "
                                f"inside OfficialAutomatestWhitePlateBug or a wrapping plate element with "
                                f"backgroundColor={expected_plate_bg or 'plate_background'}."
                            )
                    if not self_closing:
                        stack.append((tag_name, attrs))
                    i = end_idx + 1
                    continue
        if clean.startswith("wordmark-clean.png", i):
            checked_any = True
            parent = stack[-1] if stack else None
            if not parent or not _attrs_define_white_plate(parent[0], parent[1], expected_plate_bg):
                errors.append(
                    f"Automatest raw-on-dark violation in {tsx}: wordmark-clean.png referenced outside "
                    f"OfficialAutomatestWhitePlateBug or a wrapping plate element."
                )
            i += len("wordmark-clean.png")
            continue
        i += 1

    if not checked_any:
        errors.append(
            f"Automatest raw-on-dark violation in {tsx}: wordmark-clean.png must be rendered inside "
            f"OfficialAutomatestWhitePlateBug or a wrapping plate element."
        )


def _build_tool_alias_map(reg: dict[str, Any]) -> dict[str, str]:
    """Map normalized tool IDs, display names, and aliases to canonical tool_id."""
    out: dict[str, str] = {}
    for tid, tinfo in (reg.get("mentioned_tools") or {}).items():
        if not isinstance(tinfo, dict):
            continue
        out[_normalize_token(tid)] = tid
        if tinfo.get("display_name"):
            out[_normalize_token(str(tinfo["display_name"]))] = tid
        for alias in tinfo.get("aliases") or []:
            out[_normalize_token(str(alias))] = tid
    return out


def _canonical_first_party_hashes(reg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Collect pinned SVG/PNG sha256 digests and geometry IDs by brand."""
    by_brand: dict[str, dict[str, Any]] = {}
    for brand_id, binfo in (reg.get("first_party_brands") or {}).items():
        if not isinstance(binfo, dict):
            continue
        hashes: set[str] = set()
        variants: dict[str, dict[str, Any]] = {}
        for k, v in binfo.items():
            if isinstance(v, dict) and "sha256" in v:
                hashes.add(v["sha256"])
                variants[k] = v
        by_brand[brand_id] = {
            "geometry_id": binfo.get("geometry_id"),
            "hashes": hashes,
            "variants": variants,
        }
    return by_brand


def _find_asset(pack_dir: Path, candidates: list[Path]) -> Path | None:
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


def _check_svg_file(
    svg_path: Path,
    allowed_hashes: set[str],
    required_geom: str | None,
    errors: list[str],
    label: str,
) -> None:
    raw = svg_path.read_bytes()
    digest = sha256_bytes(raw)
    text = raw.decode("utf-8", errors="replace")
    if required_geom and f'data-geometry="{required_geom}"' not in text and f"data-geometry='{required_geom}'" not in text:
        if digest not in allowed_hashes:
            errors.append(
                f"Stand-in SVG detected in {svg_path}: missing official data-geometry='{required_geom}' and canonical SHA-256 ({label})."
            )
            return
    if allowed_hashes and digest not in allowed_hashes:
        errors.append(f"SHA-256 mismatch for {label} ({svg_path}): got {digest}, expected one of {sorted(allowed_hashes)}.")


def _scan_tsx_and_motion_svgs(
    pack_dir: Path,
    reg: dict[str, Any],
    fp_meta: dict[str, dict[str, Any]],
    expected_plate_bg: str,
    errors: list[str],
) -> None:
    all_pinned_svg_hashes: set[str] = set()
    all_geoms: set[str] = set()
    for bmeta in fp_meta.values():
        all_pinned_svg_hashes.update(bmeta["hashes"])
        if bmeta.get("geometry_id"):
            all_geoms.add(str(bmeta["geometry_id"]))
    for tinfo in (reg.get("mentioned_tools") or {}).values():
        if isinstance(tinfo, dict) and tinfo.get("sha256"):
            all_pinned_svg_hashes.add(tinfo["sha256"])

    brand_file_re = _build_brand_filename_re(reg)
    motion_dir = pack_dir / "assets" / "motion_graphics"
    if motion_dir.is_dir():
        for svg in sorted(motion_dir.rglob("*.svg")):
            raw = svg.read_bytes()
            digest = sha256_bytes(raw)
            text = raw.decode("utf-8", errors="replace")
            stem_norm = _normalize_token(svg.stem)
            is_brand_svg = bool(
                BRAND_MARK_RE.search(stem_norm)
                or BRAND_MARK_RE.search(text)
                or brand_file_re.search(stem_norm)
            )
            if not is_brand_svg:
                continue
            has_geom = any(g in text for g in all_geoms)
            if digest not in all_pinned_svg_hashes and not has_geom and SYNTHETIC_SHAPE_RE.search(text):
                errors.append(f"Stand-in SVG detected in {svg}: lacks canonical geometry_id and pinned SHA-256.")

    remotion_dir = pack_dir / "remotion"
    if remotion_dir.is_dir():
        for tsx in sorted(remotion_dir.rglob("*.tsx")):
            txt = tsx.read_text(encoding="utf-8", errors="replace")
            for m in re.finditer(r"<svg\b[\s\S]*?</svg>", txt, re.IGNORECASE):
                snippet = m.group(0)
                has_geom = any(g in snippet for g in all_geoms)
                if not has_geom and BRAND_MARK_RE.search(snippet) and SYNTHETIC_SHAPE_RE.search(snippet):
                    errors.append(f"Stand-in inline <svg> brand drawing detected in {tsx}.")
            _check_wordmark_white_plate_in_tsx(tsx, txt, expected_plate_bg, errors)


def _beat_mentions_tool(spoken_norm: str, tool_id: str, tinfo: dict[str, Any], beat: dict[str, Any]) -> bool:
    if not spoken_norm:
        return False
    candidates = [tool_id, str(tinfo.get("display_name") or "")]
    candidates.extend(str(a) for a in (tinfo.get("aliases") or []))
    for cand in candidates:
        nc = _normalize_token(cand)
        if nc and nc in spoken_norm:
            return True
    # Allow GitHub / MIT badges on install/CTA beats where "link" or "install" is spoken
    bid = str(beat.get("id") or "").lower()
    if tool_id in ("github", "mit-open-source") and any(
        kw in spoken_norm or kw in bid for kw in ("link", "install", "doctor", "open source", "mit", "github", "end card", "cta")
    ):
        return True
    return False


def validate_registry_and_pack(registry_path: Path, pack_dir: Path, plan_path: Path) -> list[str]:
    """Validate an episode pack and plan against shared/brand-logos/registry.json."""
    errors: list[str] = []
    reg: dict[str, Any] = json.loads(registry_path.read_text(encoding="utf-8"))
    policy = reg.get("policy") or {}

    if policy.get("standins_or_placeholders_allowed", True):
        errors.append("Registry policy must set standins_or_placeholders_allowed=false.")
    if policy.get("typography_only_fallback_when_official_logo_exists", True):
        errors.append("Registry policy must set typography_only_fallback_when_official_logo_exists=false.")
    if policy.get("design_system") == "caliber-v2":
        if str(policy.get("caliber_tile_bg") or "").strip().upper() != "#FFFFFF":
            errors.append("Caliber v2.0 registry policy must set caliber_tile_bg to #FFFFFF.")
        if str(policy.get("automatest_plate_bg") or "").strip().upper() != "#FFFFFF":
            errors.append("Caliber v2.0 registry policy must set automatest_plate_bg to #FFFFFF.")

    fp_meta = _canonical_first_party_hashes(reg)
    alias_map = _build_tool_alias_map(reg)

    # 1. Automatest official wordmark PNG & white-plate check
    brand_kit_path = pack_dir / "brand" / "brand-kit.json"
    brand_kit: dict[str, Any] = {}
    if brand_kit_path.is_file():
        brand_kit = json.loads(brand_kit_path.read_text(encoding="utf-8"))

    expected_plate_bg = _expected_automatest_plate_bg(reg, brand_kit)

    plan_data: dict[str, Any] = yaml.safe_load(plan_path.read_text(encoding="utf-8")) or {}
    ep_brand = str(
        (plan_data.get("episode") or {}).get("brand")
        or (plan_data.get("brand") or {}).get("name")
        or brand_kit.get("brand_id")
        or "unbranded"
    ).strip().lower()

    if ep_brand == "automatest":
        auto_rel = ((brand_kit.get("automatest_wordmark") or {}).get("clean_png_relpath")) or "brand/automatest/wordmark-clean.png"
        auto_png = _find_asset(pack_dir, [pack_dir / auto_rel, pack_dir / "brand" / "automatest" / "wordmark-clean.png"])
        if not auto_png:
            errors.append(f"Missing official Automatest wordmark PNG: {pack_dir / 'brand/automatest/wordmark-clean.png'}")
        else:
            expected_auto_sha = ((fp_meta.get("automatest") or {}).get("variants", {}).get("wordmark_clean") or {}).get("sha256")
            if expected_auto_sha and sha256_bytes(auto_png.read_bytes()) != expected_auto_sha:
                errors.append(f"SHA-256 mismatch on Automatest wordmark PNG ({auto_png}).")

        aw_cfg = brand_kit.get("automatest_wordmark") or {}
        if aw_cfg:
            if not expected_plate_bg:
                errors.append("Registry missing Automatest plate_background policy value.")
            elif str(aw_cfg.get("plate_background", "")).strip().upper() != expected_plate_bg:
                errors.append(
                    f"Automatest white-plate violation in brand-kit.json: plate_background must be {expected_plate_bg}."
                )
            if aw_cfg.get("raw_on_dark_forbidden") is not True:
                errors.append("Automatest white-plate violation in brand-kit.json: raw_on_dark_forbidden must be true.")

    # 2. Verify any first-party Caliber SVGs present in pack_dir (and required ones if referenced in plan)
    beats = plan_data.get("beats") or plan_data.get("chapters") or (plan_data.get("timing") or {}).get("beats") or []
    referenced_brands: set[str] = set()
    for beat in beats:
        for logo in beat.get("first_party_logos") or []:
            if ":" in str(logo):
                referenced_brands.add(str(logo).split(":", 1)[0].lower())
        for logo in beat.get("logos_shown") or []:
            compact = re.sub(r"[\s-]+", "", str(logo).lower())
            if "chaosengine" in compact:
                referenced_brands.add("chaosengine")
            if "shaft" in compact:
                referenced_brands.add("shaft-engine")
            for sibling in ("chaosterminal", "chaoscontrol", "chaoscut", "chaoshub"):
                if sibling in compact:
                    referenced_brands.add(sibling)

    fp_brands = reg.get("first_party_brands") or {}
    for brand_key in ("chaosengine", "shaft-engine", "chaosterminal", "chaoscontrol", "chaoscut", "chaoshub"):
        if brand_key not in fp_brands:
            continue
        binfo = fp_brands[brand_key]
        geom = binfo.get("geometry_id")
        all_brand_hashes = fp_meta[brand_key]["hashes"]
        subdir = "shaft" if brand_key == "shaft-engine" else brand_key

        # Verify any SVG present in brand/<subdir>/ or matching drive_pack_file
        found_any = False
        for variant_key, vinfo in binfo.items():
            if not isinstance(vinfo, dict) or "sha256" not in vinfo:
                continue
            cands = [pack_dir / "brand" / subdir / Path(vinfo["file"]).name]
            if vinfo.get("drive_pack_file"):
                cands.insert(0, pack_dir / vinfo["drive_pack_file"])
                cands.append(pack_dir / "brand" / subdir / vinfo["drive_pack_file"])
            found = _find_asset(pack_dir, cands)
            if found:
                found_any = True
                req_geom = geom if (brand_key != "shaft-engine" or variant_key.startswith("symbol")) else None
                _check_svg_file(found, {vinfo["sha256"]}, req_geom, errors, f"{brand_key}.{variant_key}")

        brand_dir = pack_dir / "brand" / subdir
        if brand_dir.is_dir():
            for extra_svg in sorted(brand_dir.glob("*.svg")):
                found_any = True
                _check_svg_file(extra_svg, all_brand_hashes, None, errors, f"{brand_key}:{extra_svg.name}")

        if brand_key in referenced_brands and not found_any:
            errors.append(f"Plan references '{brand_key}' but no verified official SVG was found in {pack_dir}.")

    # 3. Scan motion_graphics/*.svg and remotion/*.tsx for synthetic stand-ins or raw-on-dark wordmark
    _scan_tsx_and_motion_svgs(pack_dir, reg, fp_meta, expected_plate_bg, errors)

    # 4. Validate plan beats/chapters: ban typography_pills_only, verify mentioned_tool_logos, enforce fail-closed firewall
    is_short = (
        (plan_data.get("episode") or {}).get("aspect") == "9:16"
        or plan_data.get("template") == "automatest-anime-short/v1"
    )
    mentioned_tools = reg.get("mentioned_tools") or {}

    for beat in beats:
        bid = str(beat.get("id", "<unknown>"))
        spoken_raw = str(beat.get("spoken_text") or beat.get("spoken_summary") or "")
        spoken_norm = _normalize_token(spoken_raw)
        no_voice_ok = _has_valid_no_voice_exemption(beat)

        if beat.get("no_voice") is True and not no_voice_ok:
            errors.append(
                f"Beat '{bid}' sets no_voice=true without a non-empty no_voice_reason."
            )

        pills = beat.get("typography_pills_only") or []
        if pills:
            opt_out = beat.get("no_official_mark_exists") is True
            disallowed_pills: list[str] = []
            for p in pills:
                norm_p = _normalize_token(str(p))
                if norm_p in alias_map:
                    tid = alias_map[norm_p]
                    tinfo = mentioned_tools.get(tid) or {}
                    if not (_is_mark_unavailable(tinfo) and tinfo.get("typography_badge_allowed") is True):
                        disallowed_pills.append(str(p))
                elif not opt_out:
                    disallowed_pills.append(str(p))
            if disallowed_pills:
                errors.append(
                    f"Beat '{bid}' uses deprecated placeholder 'typography_pills_only'={disallowed_pills}; "
                    "must use 'mentioned_tool_logos' mapped to verified official SVGs (typography badges are allowed "
                    "only when the registry marks no_official_mark_exists with typography_badge_allowed=true)."
                )

        logos_shown = [str(x) for x in (beat.get("logos_shown") or [])]
        fp_logos = [str(x) for x in (beat.get("first_party_logos") or [])]
        has_shaft_visual = any("shaft" in x.lower() for x in logos_shown + fp_logos)
        if is_short and has_shaft_visual and "shaft" not in spoken_norm:
            errors.append(f"Mentioned-Only Firewall violation: SHAFT Engine shown in 9:16 Short beat '{bid}' where unspoken.")

        for shown in logos_shown:
            tid = alias_map.get(_normalize_token(shown))
            if tid and tid in mentioned_tools:
                tinfo = mentioned_tools[tid]
                if _is_mark_unavailable(tinfo):
                    errors.append(
                        f"Beat '{bid}' cannot render logo '{shown}' ('{tid}'): registry marks official mark unavailable "
                        "(no_official_mark_exists)."
                    )
                if not no_voice_ok:
                    if not spoken_norm:
                        errors.append(
                            f"Mentioned-Only Firewall violation: '{shown}' shown in beat '{bid}' with no "
                            "spoken_text/spoken_summary (requires spoken text or no_voice=true with a non-empty no_voice_reason)."
                        )
                    elif not _beat_mentions_tool(spoken_norm, tid, tinfo, beat):
                        errors.append(f"Mentioned-Only Firewall violation: '{shown}' shown in beat '{bid}' where not spoken.")

        for tool_id in beat.get("mentioned_tool_logos") or []:
            if tool_id not in mentioned_tools:
                errors.append(f"Beat '{bid}' references unregistered mentioned tool '{tool_id}' with no official SVG.")
                continue
            tinfo = mentioned_tools[tool_id]
            if _is_mark_unavailable(tinfo):
                errors.append(
                    f"Beat '{bid}' cannot render logo for mentioned tool '{tool_id}': registry marks "
                    "no_official_mark_exists/official_mark_unavailable (typography badge allowed only if registry permits)."
                )
            elif "<svg" not in str(tinfo.get("svg", "")):
                errors.append(f"Mentioned tool '{tool_id}' lacks verbatim <svg> payload in registry.")
            if not no_voice_ok:
                if not spoken_norm:
                    errors.append(
                        f"Mentioned-Only Firewall violation: '{tool_id}' listed in mentioned_tool_logos for beat '{bid}' "
                        "with no spoken_text/spoken_summary (requires spoken text or no_voice=true with a non-empty no_voice_reason)."
                    )
                elif not _beat_mentions_tool(spoken_norm, tool_id, tinfo, beat):
                    errors.append(
                        f"Mentioned-Only Firewall violation: '{tool_id}' listed in mentioned_tool_logos for beat '{bid}' without being spoken."
                    )

    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate official brand & mentioned-tool logo authenticity.")
    ap.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    ap.add_argument("--pack-dir", type=Path, required=True)
    ap.add_argument("--plan", type=Path, default=None)
    args = ap.parse_args(argv)

    plan_path = args.plan or (args.pack_dir / "plan" / "plan.yaml")
    errs = validate_registry_and_pack(args.registry, args.pack_dir, plan_path)
    if errs:
        print(json.dumps({"ok": False, "error_count": len(errs), "errors": errs}, indent=2))
        return 2
    print(json.dumps({"ok": True, "error_count": 0, "status": "PASS_OFFICIAL_LOGOS_VERIFIED"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
