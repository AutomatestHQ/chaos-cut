#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Sync and SHA-256-verify official first-party & mentioned-tool logos from registry.json."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import sys
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_REGISTRY = REPO_ROOT / "shared" / "brand-logos" / "registry.json"


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hex SHA-256 digest of bytes."""
    return hashlib.sha256(data).hexdigest()


def png_dimensions(data: bytes) -> tuple[int, int] | None:
    """Parse (width, height) from a PNG IHDR header, or return None if invalid."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    w, h = struct.unpack(">II", data[16:24])
    return int(w), int(h)


def extract_pptx_media_by_spec(
    pptx_path: Path,
    out_path: Path,
    *,
    expected_size: tuple[int, int] | None = None,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    """Extract an embedded PNG from a PPTX archive matching dimensions and/or SHA-256 (never a hardcoded imageN index)."""
    pptx = Path(pptx_path)
    if not pptx.is_file():
        raise FileNotFoundError(f"PPTX file not found: {pptx}")
    if expected_size is None and not expected_sha256:
        raise ValueError("Specify at least one of expected_size or expected_sha256.")

    media_seg = "ppt/" + "media/"
    candidates: list[tuple[str, bytes, tuple[int, int] | None, str]] = []
    with zipfile.ZipFile(pptx, "r") as zf:
        for member in sorted(zf.namelist()):
            if not member.startswith(media_seg) or not member.lower().endswith(".png"):
                continue
            raw = zf.read(member)
            dims = png_dimensions(raw)
            digest = sha256_bytes(raw)
            if expected_sha256 and digest != expected_sha256:
                continue
            if expected_size and dims != tuple(expected_size):
                continue
            candidates.append((member, raw, dims, digest))

    if not candidates:
        raise LookupError(
            f"No PPTX media PNG in {pptx} matched size={expected_size} sha256={expected_sha256}"
        )

    if len(candidates) > 1 and not expected_sha256:
        matched_names = [c[0] for c in candidates]
        raise ValueError(
            f"Ambiguous PPTX media match in {pptx} for size={expected_size}: "
            f"{len(candidates)} PNGs matched ({matched_names}); pass expected_sha256 to disambiguate."
        )

    member, raw, dims, digest = candidates[0]
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(raw)
    return {"member": member, "out": str(out), "size": list(dims) if dims else None, "sha256": digest}


def _download_bytes(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "video-producer-sync-official-logos/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _iter_pinned_assets(reg: dict[str, Any]):
    """Yield (label, entry_dict, required_geometry_or_none) for every file-backed entry in registry.json."""
    for brand_id, binfo in (reg.get("first_party_brands") or {}).items():
        if not isinstance(binfo, dict):
            continue
        geom = binfo.get("geometry_id")
        for key, val in binfo.items():
            if isinstance(val, dict) and "file" in val and "sha256" in val:
                req_geom = geom if (brand_id == "chaosengine" or key.startswith("symbol")) else None
                yield f"first_party:{brand_id}.{key}", val, req_geom

    for tool_id, tinfo in (reg.get("mentioned_tools") or {}).items():
        if not isinstance(tinfo, dict):
            continue
        if tinfo.get("no_official_mark_exists") or tinfo.get("official_mark_unavailable"):
            continue
        if "file" in tinfo and "sha256" in tinfo:
            yield f"mentioned_tool:{tool_id}", tinfo, None


def verify_or_sync(registry_path: Path, do_sync: bool = False) -> tuple[list[str], list[str]]:
    """Verify (and optionally sync missing files for) every pinned logo in registry_path."""
    reg_path = Path(registry_path).resolve()
    base_dir = reg_path.parent
    reg: dict[str, Any] = json.loads(reg_path.read_text(encoding="utf-8"))

    errors: list[str] = []
    verified: list[str] = []

    for tool_id, tinfo in (reg.get("mentioned_tools") or {}).items():
        if not isinstance(tinfo, dict):
            continue
        if tinfo.get("no_official_mark_exists") or tinfo.get("official_mark_unavailable"):
            if tinfo.get("file") or tinfo.get("svg"):
                errors.append(
                    f"mentioned_tool:{tool_id}: marked official mark unavailable but still has file/svg reference"
                )
            if not str(tinfo.get("source_note") or "").strip():
                errors.append(
                    f"mentioned_tool:{tool_id}: marked official mark unavailable without a non-empty source_note"
                )
            continue
        up_sha = tinfo.get("upstream_sha256")
        cur_sha = tinfo.get("sha256")
        if up_sha and cur_sha and cur_sha != up_sha:
            prov = str(tinfo.get("nominal_use_provenance") or "").lower()
            if tinfo.get("recoloured_derivative") is not True or ("recolour" not in prov and "recolor" not in prov):
                errors.append(
                    f"mentioned_tool:{tool_id}: sha256 differs from upstream_sha256; must set recoloured_derivative=true "
                    "and record what was recoloured and why in nominal_use_provenance"
                )

    for label, entry, geom in _iter_pinned_assets(reg):
        rel = entry["file"]
        target = base_dir / rel
        if not target.is_file():
            if str(Path(__file__).resolve().parent) not in sys.path:
                sys.path.insert(0, str(Path(__file__).resolve().parent))
            import brand_overlay_paths
            overlay_target = brand_overlay_paths.registry_logo_path(reg_path, rel)
            if overlay_target.is_file():
                target = overlay_target
        expected_sha = entry["sha256"]

        if not target.is_file():
            url = entry.get("source_url")
            if do_sync and url:
                try:
                    data = _download_bytes(url)
                except Exception as exc:
                    errors.append(f"{label}: download failed from {url}: {exc}")
                    continue
                got_upstream = sha256_bytes(data)
                allowed = {expected_sha}
                if entry.get("upstream_sha256"):
                    allowed.add(entry["upstream_sha256"])
                if got_upstream not in allowed:
                    errors.append(f"{label}: downloaded SHA-256 {got_upstream} does not match pinned {expected_sha}")
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            else:
                errors.append(f"{label}: missing file {target}")
                continue

        raw = target.read_bytes()
        got_sha = sha256_bytes(raw)
        if got_sha != expected_sha:
            errors.append(f"{label}: SHA-256 mismatch on {target} (got {got_sha}, expected {expected_sha})")
            continue

        if target.suffix.lower() == ".svg":
            text = raw.decode("utf-8", errors="replace")
            if "<svg" not in text:
                errors.append(f"{label}: {target} is not a valid <svg> document")
                continue
            if geom and f'data-geometry="{geom}"' not in text and f"data-geometry='{geom}'" not in text:
                errors.append(f"{label}: {target} missing data-geometry='{geom}'")
                continue

        verified.append(rel)

    return verified, errors


def invert_dark_svg_to_light(svg_text: str) -> str:
    """Invert dark fills/strokes (#000/#111/#222/rgb(0,0,0)/black or unstyled dark-default shapes) to light (#F8FAFC) for dark studios."""
    dark_hex = re.compile(r"^#(?:0{3}|0{6}|1{3}|1{6}|2{3}|2{6}|0[0-3][0-9a-f][0-3][0-9a-f][0-3][0-9a-f]|181717|24292e)$", re.I)

    def _is_dark(val: str) -> bool:
        v = val.strip().lower()
        return v in ("black", "currentcolor", "rgb(0,0,0)", "rgb(0, 0, 0)") or bool(dark_hex.match(v))

    def _repl_attr(m: re.Match[str]) -> str:
        prop, quote, val = m.group(1), m.group(2), m.group(3)
        return f"{prop}={quote}#F8FAFC{quote}" if _is_dark(val) else m.group(0)

    def _repl_style(m: re.Match[str]) -> str:
        style = m.group(2)
        def _css(cm: re.Match[str]) -> str:
            prop, val = cm.group(1), cm.group(2)
            return f"{prop}:#F8FAFC" if _is_dark(val) else cm.group(0)
        new_style = re.sub(r"\b(fill|stroke)\s*:\s*([^;\"]+)", _css, style, flags=re.I)
        return f'style={m.group(1)}{new_style}{m.group(1)}'

    out = re.sub(r'\b(fill|stroke)=(["\'])([^"\']+)\2', _repl_attr, svg_text, flags=re.I)
    out = re.sub(r'style=(["\'])([^"\']+)\1', _repl_style, out, flags=re.I)

    # SVG primitives default to fill="black" when neither fill= nor style="...fill:..." is present
    def _ensure_light_shape(m: re.Match[str]) -> str:
        tag = m.group(0)
        if re.search(r'\bfill\s*=|\bfill\s*:', tag, re.I):
            return tag
        if tag.endswith("/>"):
            return tag[:-2] + ' fill="#F8FAFC"/>'
        return tag[:-1] + ' fill="#F8FAFC">'

    out = re.sub(
        r"<(?:path|polygon|rect|circle|ellipse|polyline)\b[^>]*>",
        _ensure_light_shape,
        out,
        flags=re.I,
    )
    return out



def rasterize_svg_pure_vector(
    svg_path: Path,
    out_png: Path,
    *,
    width: int,
    height: int | None = None,
    invert_dark: bool = False,
) -> dict[str, Any]:
    """Rasterize an official SVG to RGBA PNG without headless Chromium (safe in systemd/daemon cgroups without userns)."""
    import shutil
    import subprocess

    src = Path(svg_path)
    if not src.is_file():
        raise FileNotFoundError(f"SVG source not found: {src}")
    if width <= 0 or (height is not None and height <= 0):
        raise ValueError(f"Invalid target dimensions: width={width}, height={height}")
    svg_text = src.read_text(encoding="utf-8")
    if invert_dark:
        svg_text = invert_dark_svg_to_light(svg_text)
    out = Path(out_png)
    out.parent.mkdir(parents=True, exist_ok=True)

    engine = None
    try:
        import cairosvg  # type: ignore
        kw: dict[str, Any] = {"bytestring": svg_text.encode("utf-8"), "write_to": str(out), "output_width": int(width)}
        if height is not None:
            kw["output_height"] = int(height)
        cairosvg.svg2png(**kw)
        engine = "cairosvg"
    except ImportError:
        if shutil.which("rsvg-convert"):
            cmd = ["rsvg-convert", "-w", str(int(width))]
            if height is not None:
                cmd += ["-h", str(int(height))]
            cmd += ["-o", str(out)]
            subprocess.run(cmd, input=svg_text.encode("utf-8"), check=True, timeout=30)
            engine = "rsvg-convert"
        elif shutil.which("resvg"):
            tmp_svg = out.with_suffix(".tmp.svg")
            try:
                tmp_svg.write_text(svg_text, encoding="utf-8")
                cmd = ["resvg", "-w", str(int(width))]
                if height is not None:
                    cmd += ["-h", str(int(height))]
                cmd += [str(tmp_svg), str(out)]
                subprocess.run(cmd, check=True, timeout=30)
                engine = "resvg"
            finally:
                tmp_svg.unlink(missing_ok=True)
        else:
            raise RuntimeError("Pure-vector SVG rasterization requires cairosvg, rsvg-convert, or resvg (headless Chromium disabled in daemon cgroups).")

    recall = verify_logo_ink_recall(out)
    if not recall["ok"]:
        raise RuntimeError(f"Rasterized SVG failed ink-recall gate: {recall}")
    return {"ok": True, "engine": engine, "out_png": str(out), **recall}


def verify_logo_ink_recall(
    png_path: Path,
    *,
    min_alpha_fraction: float = 0.01,
    require_dual_regions: bool = False,
) -> dict[str, Any]:
    """Verify a rendered RGBA logo PNG contains non-empty ink (and, for horizontal lockups, both symbol & wordmark halves)."""
    import numpy as np
    from PIL import Image

    p = Path(png_path)
    if not p.is_file():
        raise FileNotFoundError(f"Logo PNG not found: {p}")
    arr = np.asarray(Image.open(p).convert("RGBA"))
    h, w = arr.shape[:2]
    if h <= 0 or w <= 0:
        return {"ok": False, "reason": "empty_dimensions", "width": w, "height": h}
    ink = arr[:, :, 3] > 24
    frac = float(ink.mean())
    if frac < min_alpha_fraction:
        return {"ok": False, "reason": "blank_or_below_min_alpha", "alpha_fraction": round(frac, 5), "width": w, "height": h}
    left_frac = float(ink[:, : max(1, w // 3)].mean())
    right_frac = float(ink[:, max(1, w // 3) :].mean())
    if require_dual_regions and (left_frac < min_alpha_fraction * 0.35 or right_frac < min_alpha_fraction * 0.35):
        return {
            "ok": False,
            "reason": "missing_symbol_or_wordmark_ink",
            "alpha_fraction": round(frac, 5),
            "left_fraction": round(left_frac, 5),
            "right_fraction": round(right_frac, 5),
            "width": w,
            "height": h,
        }
    return {
        "ok": True,
        "alpha_fraction": round(frac, 5),
        "left_fraction": round(left_frac, 5),
        "right_fraction": round(right_frac, 5),
        "width": w,
        "height": h,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify or sync official logos pinned in shared/brand-logos/registry.json.")
    ap.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    ap.add_argument("--verify", action="store_true", help="Verify local files against pinned SHA-256 digests (default)")
    ap.add_argument("--sync", action="store_true", help="Fetch missing SVGs from source_url and verify SHA-256 digests")
    ap.add_argument("--invert-svg", type=Path, help="Invert dark fills/shapes in SVG file to light (#F8FAFC) for dark studios")
    ap.add_argument("--out", type=Path, help="Output path for --invert-svg (defaults to stdout)")
    ap.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = ap.parse_args(argv)

    if args.invert_svg:
        inverted = invert_dark_svg_to_light(args.invert_svg.read_text(encoding="utf-8"))
        if args.out:
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(inverted, encoding="utf-8")
        else:
            sys.stdout.write(inverted)
        return 0

    verified, errors = verify_or_sync(args.registry, do_sync=bool(args.sync))
    payload = {
        "ok": len(errors) == 0,
        "registry": str(args.registry),
        "verified_count": len(verified),
        "error_count": len(errors),
        "errors": errors,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        if errors:
            for err in errors:
                print(f"ERROR {err}", file=sys.stderr)
        print(f"sync_official_logos: {'ok' if not errors else 'FAIL'} ({len(verified)} verified, {len(errors)} errors)")
    return 0 if not errors else 2


if __name__ == "__main__":
    sys.exit(main())
