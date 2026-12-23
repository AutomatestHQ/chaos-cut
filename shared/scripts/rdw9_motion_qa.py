#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Wave-9 3D, Sandboxed Lottie, .ecproj Manifest, Cinetic Tempo/Still-Frame & Huashu Review QA (#25)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image

DISNEY_12_UI_EASING_TABLE: dict[str, dict[str, Any]] = {
    "squash_and_stretch": {"cubic_bezier": [0.34, 1.56, 0.64, 1.0], "duration_ms": 220},
    "anticipation": {"cubic_bezier": [0.68, -0.55, 0.27, 1.55], "duration_ms": 180},
    "staging": {"cubic_bezier": [0.22, 1.0, 0.36, 1.0], "duration_ms": 300},
    "straight_ahead": {"cubic_bezier": [0.0, 0.0, 1.0, 1.0], "duration_ms": 250},
    "follow_through": {"cubic_bezier": [0.16, 1.0, 0.3, 1.0], "duration_ms": 360},
    "slow_in_slow_out": {"cubic_bezier": [0.42, 0.0, 0.58, 1.0], "duration_ms": 320},
    "arc": {"cubic_bezier": [0.33, 1.0, 0.68, 1.0], "duration_ms": 300},
    "secondary_action": {"cubic_bezier": [0.25, 1.0, 0.5, 1.0], "duration_ms": 240},
    "timing": {"cubic_bezier": [0.4, 0.0, 0.2, 1.0], "duration_ms": 200},
    "exaggeration": {"cubic_bezier": [0.34, 1.4, 0.64, 1.0], "duration_ms": 260},
    "solid_drawing": {"cubic_bezier": [0.22, 1.0, 0.36, 1.0], "duration_ms": 280},
    "appeal": {"cubic_bezier": [0.19, 1.0, 0.22, 1.0], "duration_ms": 340},
}

FIREWALLED_MOTION_DEPS = frozenset({
    "gsap", "greensock", "mcp-for-blender", "creator.mcp.lottiefiles.com", "toon.js",
})


def validate_r3f_headless_config(cfg: Mapping[str, Any]) -> dict[str, Any]:
    """Validate OSI-clean Three.js/R3F headless plate config (frameloop=never, 2-4 Chrome workers, zero GSAP/Blender GPL)."""
    errors: list[str] = []
    if str(cfg.get("frameloop") or "") != "never":
        errors.append("R3F Canvas must set frameloop='never' for deterministic frame/fps rendering")
    workers = int(cfg.get("chrome_workers", 0))
    if not (2 <= workers <= 4):
        errors.append(f"chrome_workers={workers} must be bounded in 2..4 to prevent WebGL context loss")
    gl_mode = str(cfg.get("gl_backend") or "").lower()
    if gl_mode not in ("angle", "egl", "swiftshader", "angle-egl"):
        errors.append(f"unsupported headless gl_backend={gl_mode!r}")
    for dep in cfg.get("dependencies") or ():
        if str(dep).strip().lower() in FIREWALLED_MOTION_DEPS:
            errors.append(f"firewalled non-OSI/GPL dependency: {dep!r}")
    return {"ok": not errors, "errors": errors}


def validate_sandboxed_lottie_config(cfg: Mapping[str, Any], *, external_asset: bool = True) -> dict[str, Any]:
    """Validate sandboxed lottie-web config: autoplay=false, ms seek, and reject runExpressions=true on external assets (#25)."""
    errors: list[str] = []
    if cfg.get("autoplay") is not False:
        errors.append("Lottie config must enforce autoplay=False for deterministic seeking")
    rs = cfg.get("rendererSettings") or {}
    if external_asset and rs.get("runExpressions") is not False:
        errors.append("Lottie external asset rejected: rendererSettings.runExpressions must be False")
    if cfg.get("use_cloud_mcp"):
        errors.append("Proprietary LottieFiles cloud MCP is firewalled")
    return {"ok": not errors, "errors": errors}


def validate_ecproj_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Validate diffable .ecproj-style versioned JSON timeline manifest & ATTRIBUTION.md ledger (#25)."""
    errors: list[str] = []
    if not manifest.get("schemaVersion"):
        errors.append("missing schemaVersion")
    fps = float(manifest.get("fps") or 0)
    if fps <= 0:
        errors.append("fps must be positive")
    tracks = manifest.get("tracks")
    if not isinstance(tracks, list) or not tracks:
        errors.append("tracks must be a non-empty list")
    assets = manifest.get("assets") or []
    for idx, asset in enumerate(assets):
        if not asset.get("licence") or not asset.get("source"):
            errors.append(f"asset[{idx}] missing attribution licence/source")
    return {"ok": not errors, "errors": errors}


def build_attribution_markdown(assets: Sequence[Mapping[str, Any]]) -> str:
    """Render ATTRIBUTION.md ledger from verified asset metadata (#25)."""
    lines = ["# Attribution", "", "| Asset | Author | Licence | Source |", "| :--- | :--- | :--- | :--- |"]
    for a in assets:
        lines.append(f"| `{a.get('id', 'asset')}` | {a.get('author', 'Unknown')} | {a.get('licence', '')} | {a.get('source', '')} |")
    return "\n".join(lines) + "\n"


def check_still_frame_pacing(
    frames: Sequence[np.ndarray],
    *,
    max_consecutive_still: int = 15,
    max_dead_frac: float = 0.15,
    intentional_freeze_frames: set[int] | None = None,
    diff_eps: float = 0.25,
) -> dict[str, Any]:
    """Cinetic v3 smooth-motion gate: fail if > 15 consecutive identical frames or > 15% dead frames (#25)."""
    if len(frames) < 2:
        return {"ok": True, "max_consecutive_still": 0, "dead_frac": 0.0}
    exempt = intentional_freeze_frames or set()
    cur_run = 0
    max_run = 0
    dead_count = 0
    counted = 0

    prev = np.asarray(frames[0], dtype=np.float32)
    for idx in range(1, len(frames)):
        cur = np.asarray(frames[idx], dtype=np.float32)
        if idx in exempt:
            cur_run = 0
            prev = cur
            continue
        counted += 1
        mad = float(np.mean(np.abs(cur - prev)))
        if mad <= diff_eps:
            cur_run += 1
            dead_count += 1
            if cur_run > max_run:
                max_run = cur_run
        else:
            cur_run = 0
        prev = cur

    dead_frac = (dead_count / float(counted)) if counted > 0 else 0.0
    ok = max_run <= max_consecutive_still and dead_frac <= max_dead_frac + 1e-9
    return {
        "ok": ok,
        "max_consecutive_still": max_run,
        "limit_consecutive": max_consecutive_still,
        "dead_frac": round(dead_frac, 4),
        "limit_dead_frac": max_dead_frac,
    }


def profile_tempo_passages(
    word_events: Sequence[Mapping[str, Any]],
    *,
    duration_s: float,
    window_s: float = 2.0,
) -> dict[str, Any]:
    """tempo.py-style quiet-vs-busy passage JSON profiler (#25)."""
    if duration_s <= 0 or window_s <= 0:
        raise ValueError("duration_s and window_s must be positive")
    passages: list[dict[str, Any]] = []
    t = 0.0
    while t < duration_s:
        t1 = min(duration_s, t + window_s)
        cnt = sum(1 for w in word_events if t <= float(w.get("start_s", -1.0)) < t1)
        wps = cnt / max(0.001, t1 - t)
        label = "quiet" if wps < 1.2 else ("busy" if wps > 3.2 else "balanced")
        passages.append({"start_s": round(t, 2), "end_s": round(t1, 2), "words_per_sec": round(wps, 3), "tempo": label})
        t = t1
    return {"duration_s": duration_s, "window_s": window_s, "passages": passages}


def check_mixed_script_shaping(text: str, font_path: Path) -> dict[str, Any]:
    """Verify Arabic+English mixed-script glyph shaping (uses uharfbuzz if present, fontTools cmap/GSUB fallback) (#25)."""
    fp = Path(font_path)
    if not fp.is_file():
        return {"ok": False, "error": f"missing font: {fp}"}
    try:
        import importlib

        hb = importlib.import_module("uharfbuzz")

        face = hb.Face(fp.read_bytes())
        font = hb.Font(face)
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(font, buf)
        infos = buf.glyph_infos
        tofu = sum(1 for gi in infos if gi.codepoint == 0)
        return {"ok": tofu == 0 and len(infos) > 0, "engine": "uharfbuzz", "glyph_count": len(infos), "tofu_count": tofu}
    except ImportError:
        from fontTools.ttLib import TTFont

        tt = TTFont(str(fp), fontNumber=0)
        cmap = tt.getBestCmap() or {}
        missing = [ch for ch in text if not ch.isspace() and ord(ch) not in cmap]
        has_gsub = "GSUB" in tt
        return {"ok": not missing and has_gsub, "engine": "fontTools", "missing_chars": missing, "has_gsub": has_gsub}


def validate_review_anchor(anchor: Mapping[str, Any]) -> dict[str, Any]:
    """Validate Huashu-style frame-pinned point-to-edit review anchor (timestamp + selector + source_line + comment) (#25)."""
    errors: list[str] = []
    if float(anchor.get("timestamp_s", -1)) < 0:
        errors.append("timestamp_s must be >= 0")
    if not str(anchor.get("selector") or "").strip():
        errors.append("selector must be non-empty")
    if int(anchor.get("source_line") or 0) <= 0:
        errors.append("source_line must be > 0")
    if not str(anchor.get("comment") or "").strip():
        errors.append("comment must be non-empty")
    return {"ok": not errors, "errors": errors}


def build_contact_sheet(
    frame_images: Sequence[Image.Image],
    out_path: Path,
    *,
    cols: int = 3,
    thumb_size: tuple[int, int] = (320, 180),
) -> Path:
    """Build tiled contact-sheet QA PNG (`--sheet`) (#25)."""
    if not frame_images:
        raise ValueError("frame_images must be non-empty")
    cols = max(1, int(cols))
    rows = (len(frame_images) + cols - 1) // cols
    tw, th = thumb_size
    sheet = Image.new("RGB", (cols * tw, rows * th), (12, 16, 24))
    for idx, im in enumerate(frame_images):
        r, c = divmod(idx, cols)
        tile = im.convert("RGB").resize((tw, th), resample=Image.Resampling.LANCZOS)
        sheet.paste(tile, (c * tw, r * th))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out)
    return out
