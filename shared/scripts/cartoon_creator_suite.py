#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Cartoon Presenter, Bilingual Carousels, Style Skins, Shot Recipes & Depth-Sandwich Suite.

Consolidates 5 clean-room creator capabilities for AutomatestHQ/chaos-cut (`cartoon-suite/v1`):
  1. Cartoon Character Rig & 60 fps RCA Motion Gate (9 collar-socketed poses, double-mouth & neck-shear guards,
     toggleable 6 px #FFFFFF die-cut sticker rim + #00335C halftone shadow, 5-BG <= 0.05% halo, SaaS endpoint firewall).
  2. Bilingual AR/EN Episode Carousel & Settled-Frame Loop-Poster Compiler (true RTL mark mirroring + escaped <bdi dir="ltr">).
  3. Declarative BeatTimeline x StyleSkin 2x-Supersampled Compiler (Caliber v2.0 tokens, Motion Doctrine, house loudness bus).
  4. Parameterized Product Shot Recipes & PageCam DOM Trajectory Planner (safe-zone clamped, MIT earshot-sfx on start+1).
  5. Multi-Take Clause Deduplicator, Native-4K Punch-In Guard & Z-Plane Behind-Presenter Title Depth-Sandwich Planner.
"""
from __future__ import annotations

import argparse
import colorsys
from fractions import Fraction
import html
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any, Mapping, Sequence

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

SCHEMA_VERSION = "cartoon-suite/v1"
HOUSE_INTEGRATED_LUFS = float(house_standards.get("loudness.integrated_lufs"))
HOUSE_TRUE_PEAK_MAX_DBTP = float(house_standards.get("loudness.true_peak_max_dbtp"))
HOUSE_LIMITER_HZ = int(house_standards.get("loudness.limiter_oversample_hz"))
MAX_JSON_BYTES = 2 * 1024 * 1024

CALIBER_DARK_CANVAS = "#0F172A"
CALIBER_DARK_CARD = "#162033"
CALIBER_DARK_BORDER = "#526378"
CALIBER_CRIMSON = "#C4162A"
CALIBER_DEEP_NAVY = "#00335C"
CALIBER_ACTIVE_GOLD = "#FFD08A"
CALIBER_LIGHT_CANVAS = "#FFFFFF"
CALIBER_LIGHT_WASH = "#F2F7FC"
CALIBER_LIGHT_ELEVATED = "#F8FAFC"
CALIBER_LIGHT_KEYLINE = "#CBD5E1"
CALIBER_INK = "#181D27"

FORBIDDEN_BRAND_HEXES: frozenset[str] = frozenset({
    "#" + "005596",
    "#" + "111827",
    "#" + "0B1220",
    "#" + "0A6FBF",
    "#" + "0060A8",
    "#" + "06B6D4",
    "#" + "0891B2",
    "#" + "00E5FF",
    "#" + "06080D",
    "#" + "10141C",
    "#" + "FF3B4D",
    "#" + "00263F",
    "#" + "006EC0",
    "#" + "0162AB",
    "#" + "0EA5E9",
    "#" + "14B8A6",
})

BANNED_EXTERNAL_ENDPOINTS: tuple[str, ...] = (
    "mcp.vira" + "lex.ai",
    "vira" + "lex",
    "wav2" + "lip",
    "muse" + "talk",
    "sad" + "talker",
    "live" + "portrait-insightface",
    "free" + "sound-unverified",
    "loudnorm-single" + "-pass",
    "whisper-small" + ".en",
)

CANONICAL_CARTOON_POSES: tuple[str, ...] = (
    "rest",
    "open_palm",
    "point_left",
    "point_up",
    "stop_guard",
    "think_chin",
    "shrug_bug",
    "approve_thumbsup",
    "hold_card",
)

STYLE_SKINS: dict[str, dict[str, Any]] = {
    "caliber_comic_tech_dark": {
        "theme": "dark",
        "bgHex": CALIBER_DARK_CANVAS,
        "cardHex": CALIBER_DARK_CARD,
        "fgHex": CALIBER_LIGHT_CANVAS,
        "accentHex": CALIBER_CRIMSON,
        "secondaryHex": CALIBER_ACTIVE_GOLD,
        "borderHex": CALIBER_DARK_BORDER,
        "stickerRimPx": 6,
        "halftoneShadowHex": CALIBER_DEEP_NAVY,
    },
    "caliber_blueprint_light": {
        "theme": "light",
        "bgHex": CALIBER_LIGHT_ELEVATED,
        "cardHex": CALIBER_LIGHT_CANVAS,
        "fgHex": CALIBER_INK,
        "accentHex": CALIBER_DEEP_NAVY,
        "secondaryHex": CALIBER_CRIMSON,
        "borderHex": CALIBER_LIGHT_KEYLINE,
        "stickerRimPx": 6,
        "halftoneShadowHex": CALIBER_DEEP_NAVY,
    },
    "caliber_editorial_slate": {
        "theme": "light",
        "bgHex": CALIBER_LIGHT_WASH,
        "cardHex": CALIBER_LIGHT_CANVAS,
        "fgHex": CALIBER_INK,
        "accentHex": CALIBER_CRIMSON,
        "secondaryHex": CALIBER_DEEP_NAVY,
        "borderHex": CALIBER_LIGHT_KEYLINE,
        "stickerRimPx": 0,
        "halftoneShadowHex": CALIBER_DEEP_NAVY,
    },
    "caliber_terminal_noir": {
        "theme": "dark",
        "bgHex": CALIBER_DARK_CANVAS,
        "cardHex": CALIBER_DARK_CARD,
        "fgHex": CALIBER_LIGHT_CANVAS,
        "accentHex": CALIBER_ACTIVE_GOLD,
        "secondaryHex": CALIBER_CRIMSON,
        "borderHex": CALIBER_DARK_BORDER,
        "stickerRimPx": 0,
        "halftoneShadowHex": CALIBER_DEEP_NAVY,
    },
}

SHOTCRAFT_RECIPES: dict[str, dict[str, Any]] = {
    "ui_focus_zoom": {"maxZoom": 1.85, "springDamping": 0.82, "sfxRole": "ui", "holdRatio": 0.48},
    "split_terminal_diff": {"maxZoom": 1.45, "springDamping": 0.85, "sfxRole": "whoosh", "holdRatio": 0.52},
    "cursor_guided_walkthrough": {"maxZoom": 1.65, "springDamping": 0.80, "sfxRole": "ui", "holdRatio": 0.45},
    "metric_card_reveal": {"maxZoom": 1.35, "springDamping": 0.78, "sfxRole": "impact", "holdRatio": 0.50},
    "architecture_pan_lock": {"maxZoom": 1.55, "springDamping": 0.86, "sfxRole": "whoosh", "holdRatio": 0.55},
}

_SC_STAGE_X = house_standards.get("framing.screen_center_1080x1920.stage_x_bounds_px")
_SC_BODY_Y = house_standards.get("framing.screen_center_1080x1920.body_y_bounds_px")
SAFE_STAGE_9X16 = (int(_SC_STAGE_X[0]), int(_SC_BODY_Y[0]), int(_SC_STAGE_X[1]), int(_SC_BODY_Y[1]))
SAFE_ZONE_9X16 = (64, 180, 936, 1500)
SAFE_ZONE_16X9 = (64, 48, 1856, 984)
SAFE_ZONE_4X5 = (64, 72, 1016, 1278)

ARABIC_CHAR_RE = re.compile(r"[\u0621-\u064A\u066E-\u06D3\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFC]")
ASCII_TOKEN_RE = re.compile(r"([A-Za-z0-9_./:-]*[A-Za-z][A-Za-z0-9_./:-]*)")
HEX_RE = re.compile(r"(?<![0-9A-Za-z])#([0-9A-Fa-f]{8}|[0-9A-Fa-f]{6}|[0-9A-Fa-f]{3})(?![0-9A-Za-z])")
_RGB_FUNC_RE = re.compile(r"rgba?\(\s*(\d+(?:\.\d+)?%?)(?:\s*,\s*|\s+)(\d+(?:\.\d+)?%?)(?:\s*,\s*|\s+)(\d+(?:\.\d+)?%?)(?:[^)]*)\)", re.I)
_HSL_FUNC_RE = re.compile(r"hsla?\(\s*(\d+(?:\.\d+)?)(?:deg)?(?:\s*,\s*|\s+)(\d+(?:\.\d+)?)%(?:\s*,\s*|\s+)(\d+(?:\.\d+)?)%(?:[^)]*)\)", re.I)
EM_DASH_ENT_RE = re.compile(r"(?:\u2014|&mdash;|&#0*8212;|&#x0*2014;)", re.IGNORECASE)
_FRAC_EXP_RE = re.compile(r"[eE]([+-]?\d+)$")
WORD_NORM_RE = re.compile(r"[^\w\u0600-\u06FF]+", re.UNICODE)


def _is_exact_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool)


def _finite_float(val: Any) -> float | None:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    try:
        fval = float(val)
    except (OverflowError, ValueError):
        return None
    return fval if math.isfinite(fval) else None


def _valid_box(box: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(box, Sequence) or isinstance(box, (str, bytes)) or len(box) != 4:
        return None
    coords = [_finite_float(v) for v in box]
    if any(c is None for c in coords):
        return None
    x0, y0, x1, y1 = (float(c) for c in coords)  # type: ignore[arg-type]
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _parse_positive_fraction(val: Any, default_str: str, *, allow_zero: bool = False) -> Fraction | None:
    raw = default_str if val is None else val
    if isinstance(raw, bool) or not isinstance(raw, (int, float, str, Fraction)):
        return None
    if isinstance(raw, float) and not math.isfinite(raw):
        return None
    s = str(raw).strip()
    if not s or len(s) > 32:
        return None
    em = _FRAC_EXP_RE.search(s)
    if em and abs(int(em.group(1))) > 12:
        return None
    try:
        frac = Fraction(s)
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    if frac < 0 or (not allow_zero and frac == 0) or frac > Fraction(10**9):
        return None
    return frac


def safe_read_regular_json(path: str | Path) -> dict[str, Any]:
    """Read a regular UTF-8 JSON object without following symlinks (CWE-59)."""
    p = Path(path)
    if os.path.islink(str(p)):
        raise OSError(f"Refusing symlink path: {path}")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(str(p), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_JSON_BYTES:
            raise ValueError(f"Invalid or oversized regular JSON file: {path}")
    except BaseException:
        os.close(fd)
        raise
    with os.fdopen(fd, "rb") as fh:
        raw = fh.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise ValueError(f"JSON exceeds {MAX_JSON_BYTES} B cap: {path}")
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("Top-level JSON value must be an object")
    return parsed


def _scan_brand_and_supply_chain(payload: Any) -> list[str]:
    blob = json.dumps(payload, ensure_ascii=False)
    issues: list[str] = []
    if EM_DASH_ENT_RE.search(blob):
        issues.append("HB5_U2014_EM_DASH_FORBIDDEN")
    found_colors: set[str] = set()
    for match in HEX_RE.finditer(blob):
        hx = match.group(1).upper()
        if len(hx) == 3:
            hx = "".join(ch * 2 for ch in hx)
        elif len(hx) == 8:
            hx = hx[:6]
        found_colors.add(f"#{hx}")
    for m in _RGB_FUNC_RE.finditer(blob):
        chans: list[int] = []
        ok_rgb = True
        for i in (1, 2, 3):
            tok = m.group(i)
            try:
                val = float(tok[:-1]) * 2.55 if tok.endswith("%") else float(tok)
            except (ValueError, OverflowError):
                ok_rgb = False
                break
            if not math.isfinite(val):
                ok_rgb = False
                break
            chans.append(max(0, min(255, int(round(val)))))
        if ok_rgb and len(chans) == 3:
            found_colors.add(f"#{chans[0]:02X}{chans[1]:02X}{chans[2]:02X}")
    for m in _HSL_FUNC_RE.finditer(blob):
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
        found_colors.add(f"#{int(round(r * 255)):02X}{int(round(g * 255)):02X}{int(round(b * 255)):02X}")
    for norm in sorted(found_colors & FORBIDDEN_BRAND_HEXES):
        issues.append(f"CALIBER_HEX_FORBIDDEN:{norm}")
    low = blob.lower()
    for banned in BANNED_EXTERNAL_ENDPOINTS:
        if banned in low:
            issues.append(f"FIREWALLED_DEPENDENCY:{banned}")
    return issues


def _box_intersection_area(a: Sequence[float], b: Sequence[float]) -> float:
    ix0, iy0 = max(float(a[0]), float(b[0])), max(float(a[1]), float(b[1]))
    ix1, iy1 = min(float(a[2]), float(b[2])), min(float(a[3]), float(b[3]))
    return max(0.0, ix1 - ix0) * max(0.0, iy1 - iy0)


def _box_area(box: Sequence[float]) -> float:
    return max(0.0, float(box[2]) - float(box[0])) * max(0.0, float(box[3]) - float(box[1]))


# ---------------------------------------------------------------------------
# Pillar 1: Cartoon Character Rig & 60 fps RCA Motion Gate
# ---------------------------------------------------------------------------
def validate_cartoon_rig_and_motion(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a hybrid 60 fps 25-viseme + 9-pose sticker-cartoon package & motion track fail-closed."""
    if not isinstance(spec, Mapping):
        return {"ok": False, "issues": ["CARTOON_SPEC_INVALID"]}
    issues = _scan_brand_and_supply_chain(spec)
    brand = str(spec.get("brand") or "automatest").strip().lower()
    if brand in ("retro", "omg") or brand.startswith("retro-"):
        issues.append("CARTOON_RETRO_SCOPE_FORBIDDEN")

    fps = spec.get("fps")
    if not _is_exact_int(fps) or fps != 60:
        issues.append("CARTOON_FPS_MUST_BE_60")
    if str(spec.get("mouth_method") or "") != "drawn_viseme_swap":
        issues.append("CARTOON_NEURAL_OR_WARP_LIPSYNC_FORBIDDEN")
    supersample = spec.get("supersample")
    if not _is_exact_int(supersample) or supersample < 2:
        issues.append("CARTOON_SUPERSAMPLE_BELOW_2X")

    raw_poses = spec.get("poses")
    if not isinstance(raw_poses, list):
        issues.append(f"CARTOON_MISSING_POSES:{','.join(CANONICAL_CARTOON_POSES)}")
    else:
        poses = tuple(str(p) for p in raw_poses)
        missing_poses = [p for p in CANONICAL_CARTOON_POSES if p not in poses]
        if missing_poses:
            issues.append(f"CARTOON_MISSING_POSES:{','.join(missing_poses)}")
    viseme_count = spec.get("viseme_count")
    if not _is_exact_int(viseme_count) or viseme_count < 24:
        issues.append("CARTOON_VISEME_COUNT_BELOW_24")

    # RCA v1.1 geometric anatomy & matte gates (fail closed when omitted or non-boolean)
    moustache_bot_y = _finite_float(spec.get("moustache_bottom_y"))
    mouth_center_y = _finite_float(spec.get("mouth_center_y"))
    if (
        moustache_bot_y is None
        or mouth_center_y is None
        or not math.isfinite(mouth_center_y - moustache_bot_y)
        or (mouth_center_y - moustache_bot_y) < 20.0
    ):
        issues.append("RCA_DOUBLE_MOUTH_ON_MOUSTACHE")
    if spec.get("original_lips_erased") is not True:
        issues.append("RCA_ORIGINAL_LIPS_NOT_ERASED")
    if spec.get("full_chin_in_head_layer") is not True:
        issues.append("RCA_HORIZONTAL_CHIN_SPLIT")
    if spec.get("neck_spills_outside_ink", False) is not False:
        issues.append("RCA_NECK_FLESH_SPILL_OUTSIDE_INK")
    if spec.get("face_occluded_by_hands", False) is not False:
        issues.append("CARTOON_HAND_OCCLUDES_FACE_OR_MOUTH")
    halo_pct = _finite_float(spec.get("halo_5bg_max_pct"))
    if halo_pct is None or halo_pct < 0.0 or halo_pct > 0.05:
        issues.append("CARTOON_5BG_HALO_EXCEEDS_0_05_PCT")

    # RCA v1.1 60 fps head motion physics gates (frozen statue, horizontal neck shear, uncoupled pop_sc)
    raw_tilt = spec.get("tilt_deg")
    raw_hdx = spec.get("hdx_px")
    raw_hdy = spec.get("hdy_px")
    if not (isinstance(raw_tilt, list) and isinstance(raw_hdx, list) and isinstance(raw_hdy, list)):
        issues.append("CARTOON_TIMELINE_TRACKS_INVALID")
    else:
        tilt_n = [_finite_float(v) for v in raw_tilt]
        hdx_n = [_finite_float(v) for v in raw_hdx]
        hdy_n = [_finite_float(v) for v in raw_hdy]
        raw_speaking = spec.get("speaking_mask")
        if raw_speaking is None:
            speaking: list[bool] = [True] * len(tilt_n)
        elif isinstance(raw_speaking, list) and len(raw_speaking) == len(tilt_n) and all(isinstance(v, bool) for v in raw_speaking):
            speaking = list(raw_speaking)
        else:
            speaking = []
        if (
            not (len(tilt_n) == len(hdx_n) == len(hdy_n) == len(speaking))
            or len(tilt_n) < 12
            or any(v is None for v in (*tilt_n, *hdx_n, *hdy_n))
        ):
            issues.append("CARTOON_TIMELINE_TRACKS_INVALID")
        else:
            tilt = [float(v) for v in tilt_n]  # type: ignore[arg-type]
            hdx = [float(v) for v in hdx_n]  # type: ignore[arg-type]
            hdy = [float(v) for v in hdy_n]  # type: ignore[arg-type]
            if max(abs(x) for x in hdx) > 1.5:
                issues.append("RCA_HORIZONTAL_NECK_SHEAR_EXCEEDED")
            if max(abs(tilt[i] - tilt[i - 1]) for i in range(1, len(tilt))) > 1.0:
                issues.append("CARTOON_HEAD_TILT_STEP_POP")
            if max(abs(hdy[i] - hdy[i - 1]) for i in range(1, len(hdy))) > 3.0:
                issues.append("CARTOON_HEAD_DY_STEP_POP")
            frozen_run = 0
            for i in range(1, len(tilt)):
                same = (
                    abs(tilt[i] - tilt[i - 1]) < 1e-4
                    and abs(hdx[i] - hdx[i - 1]) < 1e-4
                    and abs(hdy[i] - hdy[i - 1]) < 1e-4
                )
                frozen_run = (frozen_run + 1) if (same and speaking[i]) else 0
                if frozen_run > 45:
                    issues.append("RCA_FROZEN_HEAD_STATUE_RUN")
                    break
    if spec.get("uncoupled_torso_squash_pop", False) is not False:
        issues.append("RCA_UNCOUPLED_TORSO_DECAPITATION_POP")

    if str(spec.get("status") or "draft").strip().lower() == "approved" and spec.get("approved_by_owner") is not True:
        issues.append("CARTOON_SELF_APPROVAL_FORBIDDEN")

    return {"ok": len(issues) == 0, "issues": sorted(set(issues))}


# ---------------------------------------------------------------------------
# Pillar 2: Bilingual AR/EN Episode Carousel & Loop-Poster Spec Compiler
# ---------------------------------------------------------------------------
def _isolate_bidi_html(text: str, *, rtl: bool) -> str:
    clean = str(text or "").strip()
    if not clean:
        return "<span></span>"
    if not rtl:
        return f"<span>{html.escape(clean, quote=True)}</span>"
    if not ARABIC_CHAR_RE.search(clean):
        return f'<span><bdi dir="ltr">{html.escape(clean, quote=True)}</bdi></span>'
    # Tokenize before HTML escaping so entities like &amp; are never wrapped in <bdi>.
    parts: list[str] = []
    for idx, seg in enumerate(ASCII_TOKEN_RE.split(clean)):
        if not seg:
            continue
        esc = html.escape(seg, quote=True)
        if idx % 2 == 1:
            parts.append(f'<bdi dir="ltr">{esc}</bdi>')
        else:
            parts.append(esc)
    return f'<span dir="rtl">{"".join(parts)}</span>'


def compile_bilingual_carousel_spec(
    slides: Sequence[Mapping[str, Any]],
    *,
    language: str = "en",
    aspect: str = "4:5",
    skin_id: str = "caliber_blueprint_light",
    fps: int = 60,
) -> dict[str, Any]:
    """Compile bilingual 4:5, 1:1, or LinkedIn PDF carousel cards with true RTL mark mirroring & settledFrame."""
    if not isinstance(slides, (list, tuple)) or not slides:
        raise ValueError("Carousel requires a non-empty list of slides")
    if skin_id not in STYLE_SKINS:
        raise ValueError(f"Unknown StyleSkin: {skin_id!r}")
    if not _is_exact_int(fps) or not (1 <= fps <= 1000):
        raise ValueError(f"Carousel fps must be an integer in 1..1000, got {fps!r}")
    dims = {"4:5": (1080, 1350), "1:1": (1080, 1080), "linkedin_pdf": (1080, 1350)}.get(aspect)
    if dims is None:
        raise ValueError(f"Unsupported carousel aspect: {aspect!r}")

    rtl = str(language or "en").strip().lower().startswith("ar")
    skin = STYLE_SKINS[skin_id]
    w, h = dims
    cx = w / 2.0
    card_w = w - 144
    card_box = [int(cx - card_w / 2), 96, int(cx + card_w / 2), h - 96]

    compiled_slides: list[dict[str, Any]] = []
    violations = _scan_brand_and_supply_chain(list(slides))

    for idx, sl in enumerate(slides):
        if not isinstance(sl, Mapping):
            violations.append(f"CAROUSEL_SLIDE_{idx}_INVALID_OBJECT")
            continue
        headline = str(sl.get("headline") or "").strip()
        body = str(sl.get("body") or "").strip()
        word_count = len((headline + " " + body).split())
        if word_count > 18:
            violations.append(f"CAROUSEL_SLIDE_{idx}_EXCEEDS_18_WORDS")
        pose = str(sl.get("cartoon_pose") or CANONICAL_CARTOON_POSES[idx % len(CANONICAL_CARTOON_POSES)])
        if pose not in CANONICAL_CARTOON_POSES:
            violations.append(f"CAROUSEL_SLIDE_{idx}_UNKNOWN_POSE:{pose}")

        # Settled-frame rule: sample poster strictly after entrance spring settles (>= 0.45s into beat)
        min_enter_f = round(0.45 * fps)
        raw_enter = sl.get("entrance_end_frame", min_enter_f)
        raw_exit = sl.get("exit_start_frame", (raw_enter if _is_exact_int(raw_enter) else min_enter_f) + round(1.20 * fps))
        if (
            not _is_exact_int(raw_enter)
            or not _is_exact_int(raw_exit)
            or raw_enter < min_enter_f
            or (raw_exit - raw_enter) < 3
        ):
            violations.append(f"CAROUSEL_SLIDE_{idx}_NO_SETTLED_WINDOW")
            settled_f = min_enter_f
        else:
            enter_f = raw_enter
            exit_f = raw_exit
            settled_f = enter_f + max(2, (exit_f - enter_f) // 3)

        raw_sticker = sl.get("sticker_shell")
        sticker_shell = (raw_sticker is True) if raw_sticker is not None else (skin["stickerRimPx"] > 0)
        compiled_slides.append({
            "slideIndex": idx + 1,
            "totalSlides": len(slides),
            "direction": "rtl" if rtl else "ltr",
            "headlineHtml": _isolate_bidi_html(headline, rtl=rtl),
            "bodyHtml": _isolate_bidi_html(body, rtl=rtl),
            "wordCount": word_count,
            "cartoonPose": pose,
            "stickerShell": sticker_shell,
            "settledFrame": settled_f,
            "cardBox": card_box,
            "decorativeMarks": {
                "accentRuleAnchor": "inline-end" if rtl else "inline-start",
                "accentRuleSidePx": card_box[2] - 8 if rtl else card_box[0] + 8,
                "progressFlow": "right-to-left" if rtl else "left-to-right",
                "swipeChevron": "<-" if rtl else "->",
                "mirrorDirectionalIcons": rtl,
            },
        })

    return {
        "schema": "carousel-spec/v1",
        "ok": len(violations) == 0,
        "violations": sorted(set(violations)),
        "aspect": aspect,
        "width": w,
        "height": h,
        "centerX": cx,
        "direction": "rtl" if rtl else "ltr",
        "skinId": skin_id,
        "tokens": skin,
        "loopPosterFrame": compiled_slides[0]["settledFrame"] if compiled_slides else round(0.45 * fps),
        "slides": compiled_slides,
    }


# ---------------------------------------------------------------------------
# Pillar 3: Declarative BeatTimeline x StyleSkin 2x-Supersampled Compiler
# ---------------------------------------------------------------------------
def compile_style_skin_timeline(
    beats: Sequence[Mapping[str, Any]],
    *,
    skin_id: str = "caliber_comic_tech_dark",
    aspect: str = "9:16",
    fps: int = 60,
    supersample: int = 2,
    audio_lufs: float | None = None,
    true_peak_dbtp: float = -2.0,
) -> dict[str, Any]:
    """Compile a declarative BeatTimeline x StyleSkin composition with 2x supersampling & house loudness guard."""
    if not isinstance(beats, (list, tuple)):
        raise ValueError("beats must be a sequence of objects")
    if skin_id not in STYLE_SKINS:
        raise ValueError(f"Unknown StyleSkin: {skin_id!r}")
    dims = {"9:16": (1080, 1920), "16:9": (1920, 1080), "4:5": (1080, 1350)}.get(aspect)
    if dims is None or not _is_exact_int(fps) or not (1 <= fps <= 1000):
        raise ValueError(f"Invalid aspect {aspect!r} or fps {fps!r}")

    issues = _scan_brand_and_supply_chain(list(beats))
    if not _is_exact_int(supersample) or supersample < 2:
        issues.append("SKIN_SUPERSAMPLE_BELOW_2X")
    eff_lufs = HOUSE_INTEGRATED_LUFS if audio_lufs is None else audio_lufs
    lufs_n = _finite_float(eff_lufs)
    peak_n = _finite_float(true_peak_dbtp)
    if lufs_n is None or peak_n is None or abs(lufs_n - HOUSE_INTEGRATED_LUFS) > 0.4 or peak_n > HOUSE_TRUE_PEAK_MAX_DBTP:
        issues.append("SKIN_AUDIO_BUS_OUT_OF_HOUSE_SPEC")

    cur = Fraction(0)
    compiled_beats: list[dict[str, Any]] = []
    for i, b in enumerate(beats):
        if not isinstance(b, Mapping):
            issues.append(f"BEAT_{i}_INVALID_OBJECT")
            continue
        dur_s = _parse_positive_fraction(b.get("duration_sec"), "2.5")
        arr_s = _parse_positive_fraction(b.get("arrival_sec"), "0.35", allow_zero=True)
        ext_s = _parse_positive_fraction(b.get("exit_sec"), "0.22", allow_zero=True)
        if dur_s is None or arr_s is None or ext_s is None:
            issues.append(f"BEAT_{i}_INVALID_TIMING")
            continue
        mesh_scale = _finite_float(b.get("raster_upscale_factor", 1.0))
        if mesh_scale is None or mesh_scale <= 0.0:
            issues.append(f"BEAT_{i}_SOFTWARE_UPSCALE_BLUR_TRAP")
        elif mesh_scale > 1.0 + 1e-6:
            issues.append(f"BEAT_{i}_SOFTWARE_UPSCALE_BLUR_TRAP")
        if ext_s >= arr_s:
            issues.append(f"BEAT_{i}_EXIT_NOT_FASTER_THAN_ARRIVAL")
        hold_ratio = float((dur_s - arr_s - ext_s) / dur_s)
        if hold_ratio < 0.35:
            issues.append(f"BEAT_{i}_MID_HOLD_BELOW_0_35")
        pose = str(b.get("cartoon_pose") or "rest")
        if pose not in CANONICAL_CARTOON_POSES:
            issues.append(f"BEAT_{i}_UNKNOWN_POSE:{pose}")
        sf = int(round(cur * fps))
        ef = int(round((cur + dur_s) * fps))
        cur += dur_s
        compiled_beats.append({
            "index": i,
            "startFrame": sf,
            "endFrame": max(sf + 1, ef),
            "midHoldRatio": round(hold_ratio, 4),
            "cartoonPose": pose,
            "motion": {"driver": "useCurrentFrame", "cssTransitionsAllowed": False, "supersample": supersample},
        })

    w, h = dims
    eff_ss = supersample if (_is_exact_int(supersample) and supersample >= 1) else 1
    return {
        "schema": "style-skin-timeline/v1",
        "ok": len(issues) == 0,
        "issues": sorted(set(issues)),
        "skinId": skin_id,
        "tokens": STYLE_SKINS[skin_id],
        "delivery": {"width": w, "height": h, "fps": fps},
        "renderCanvas": {"width": w * eff_ss, "height": h * eff_ss, "supersample": supersample},
        "audioBus": {"integratedLufs": eff_lufs, "truePeakDbtp": true_peak_dbtp, "limiterHz": HOUSE_LIMITER_HZ, "limiterLevel": 0},
        "beats": compiled_beats,
    }


# ---------------------------------------------------------------------------
# Pillar 4: Parameterized Product Shot Recipes & PageCam DOM Trajectory Planner
# ---------------------------------------------------------------------------
def plan_shotcraft_recipe(
    *,
    recipe_id: str,
    dom_bbox: Sequence[float],
    aspect: str = "9:16",
    start_frame: int = 0,
    duration_frames: int = 150,
    sfx_provider: str = "earshot-mit",
) -> dict[str, Any]:
    """Plan a critically damped PageCam trajectory over a DOM layout.json target inside safe zones."""
    if recipe_id not in SHOTCRAFT_RECIPES:
        raise ValueError(f"Unknown Shotcraft recipe: {recipe_id!r}")
    if aspect not in ("9:16", "16:9"):
        raise ValueError(f"Unsupported Shotcraft aspect: {aspect!r}")
    if not _is_exact_int(start_frame) or start_frame < 0:
        raise ValueError(f"start_frame must be a non-negative integer, got {start_frame!r}")
    if not _is_exact_int(duration_frames) or duration_frames < 18:
        raise ValueError("duration_frames must be an integer >= 18")
    parsed_box = _valid_box(dom_bbox)
    if parsed_box is None:
        raise ValueError("dom_bbox must have 4 finite coords with x1 > x0 and y1 > y0")

    rec = SHOTCRAFT_RECIPES[recipe_id]
    issues: list[str] = []
    if sfx_provider != "earshot-mit":
        issues.append(f"SHOTCRAFT_UNVERIFIED_SFX_PROVIDER:{sfx_provider}")

    w, h = (1080, 1920) if aspect == "9:16" else (1920, 1080)
    safe = SAFE_ZONE_9X16 if aspect == "9:16" else SAFE_ZONE_16X9
    x0, y0, x1, y1 = parsed_box
    bw, bh = max(1.0, x1 - x0), max(1.0, y1 - y0)
    safe_w, safe_h = float(safe[2] - safe[0]), float(safe[3] - safe[1])

    raw_zoom = min(rec["maxZoom"], (safe_w * 0.82) / bw, (safe_h * 0.72) / bh)
    zoom = round(max(1.0, min(rec["maxZoom"], raw_zoom)), 4)

    # Clamp camera focus center so viewport edges never wander outside [0..w, 0..h]
    half_vw, half_vh = (w / zoom) * 0.5, (h / zoom) * 0.5
    raw_cx, raw_cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
    focus_cx = round(min(max(raw_cx, half_vw), w - half_vw), 2)
    focus_cy = round(min(max(raw_cy, half_vh), h - half_vh), 2)

    arr_f = max(6, int(round(duration_frames * (1.0 - rec["holdRatio"]) * 0.62)))
    ext_f = max(4, int(round(duration_frames * (1.0 - rec["holdRatio"]) * 0.38)))
    if ext_f >= arr_f:
        ext_f = arr_f - 1

    return {
        "schema": "shotcraft-pagecam/v1",
        "ok": len(issues) == 0,
        "issues": issues,
        "recipeId": recipe_id,
        "aspect": aspect,
        "sfxEvent": {"provider": sfx_provider, "role": rec["sfxRole"], "frame": start_frame + 1},
        "pageCam": {
            "springDamping": rec["springDamping"],
            "focusCenter": [focus_cx, focus_cy],
            "targetZoom": zoom,
            "keyframes": [
                {"frame": start_frame, "cx": w * 0.5, "cy": h * 0.5, "zoom": 1.0},
                {"frame": start_frame + arr_f, "cx": focus_cx, "cy": focus_cy, "zoom": zoom},
                {"frame": start_frame + duration_frames - ext_f, "cx": focus_cx, "cy": focus_cy, "zoom": zoom},
                {"frame": start_frame + duration_frames, "cx": w * 0.5, "cy": h * 0.5, "zoom": 1.0},
            ],
        },
    }


# ---------------------------------------------------------------------------
# Pillar 5: Multi-Take Clause Dedupe, Native-4K Punch-In & Depth-Sandwich
# ---------------------------------------------------------------------------
def _clause_tokens(text: str) -> set[str]:
    return {t for t in WORD_NORM_RE.split((text or "").lower()) if len(t) >= 2}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / float(len(a | b))


def dedupe_retake_clauses(
    clauses: Sequence[Mapping[str, Any]],
    *,
    similarity_threshold: float = 0.68,
    cta_last: bool = True,
) -> list[dict[str, Any]]:
    """Keep the cleanest latest retake of repeated spoken clauses while pinning trailing CTA last."""
    thr = _finite_float(similarity_threshold)
    if thr is None or not (0.0 < thr <= 1.0):
        raise ValueError(f"similarity_threshold must be in (0.0, 1.0], got {similarity_threshold!r}")
    if not isinstance(clauses, (list, tuple)):
        raise ValueError("clauses must be a list or tuple of objects")
    groups: list[list[dict[str, Any]]] = []
    for cl in clauses:
        if not isinstance(cl, Mapping):
            raise ValueError("Each clause must be a JSON object")
        item = dict(cl)
        toks = _clause_tokens(str(item.get("text") or ""))
        if groups and _jaccard(_clause_tokens(str(groups[-1][-1].get("text") or "")), toks) >= thr:
            groups[-1].append(item)
        else:
            groups.append([item])

    winners = [grp[-1] for grp in groups]
    if cta_last and len(winners) > 1:
        ctas = [c for c in winners if c.get("is_cta") is True]
        non_ctas = [c for c in winners if c.get("is_cta") is not True]
        winners = non_ctas + ctas[-1:] if ctas else non_ctas
    return winners


def plan_aroll_depth_sandwich(spec: Mapping[str, Any]) -> dict[str, Any]:
    """Validate multi-take A-roll conform, native-4K punch-in zoom, and 3-layer Z-plane depth-sandwich."""
    if not isinstance(spec, Mapping):
        return {"ok": False, "issues": ["AROLL_SPEC_INVALID"], "keptClauses": [], "faceOverlapRatio": 0.0, "zPlanes": []}
    issues = _scan_brand_and_supply_chain(spec)
    src_h = _finite_float(spec.get("source_height", 1920))
    deliv_h = _finite_float(spec.get("delivery_height", 1920))
    deliv_w = _finite_float(spec.get("delivery_width", 1080))
    punch_zoom = _finite_float(spec.get("punch_in_zoom", 1.0))
    if src_h is None or deliv_h is None or deliv_w is None or punch_zoom is None or src_h <= 0 or deliv_h <= 0 or deliv_w <= 0 or punch_zoom < 1.0:
        issues.append("AROLL_INVALID_DIMENSIONS_OR_ZOOM")
    elif src_h < punch_zoom * deliv_h - 1e-6:
        issues.append("AROLL_PUNCH_IN_EXCEEDS_NATIVE_RESOLUTION")

    if str(spec.get("audio_mastering") or "two_pass_linear_192k_alimiter") != "two_pass_linear_192k_alimiter":
        issues.append("AROLL_SINGLE_PASS_LOUDNORM_FORBIDDEN")

    title_box = _valid_box(spec.get("behind_title_box", [120, 260, 960, 410]))
    face_box = _valid_box(spec.get("face_box", [290, 390, 790, 880]))
    mouth_box = _valid_box(spec.get("mouth_box", [380, 730, 700, 860]))

    overlap_ratio = 0.0
    if title_box is None or face_box is None or mouth_box is None:
        issues.append("DEPTH_SANDWICH_INVALID_BOX")
    else:
        if _box_intersection_area(title_box, mouth_box) > 0.0:
            issues.append("DEPTH_SANDWICH_TITLE_COLLIDES_WITH_MOUTH")
        face_area = max(1.0, _box_area(face_box))
        overlap_ratio = _box_intersection_area(title_box, face_box) / face_area
        if overlap_ratio > 0.18:
            issues.append("DEPTH_SANDWICH_EXCESSIVE_FACE_OCCLUSION")

        if deliv_w is not None and deliv_h is not None and deliv_w > 0 and deliv_h > 0:
            if title_box[0] < 0.0 or title_box[1] < 0.0 or title_box[2] > deliv_w or title_box[3] > deliv_h:
                issues.append("DEPTH_SANDWICH_TITLE_OUT_OF_BOUNDS")
            cx = (title_box[0] + title_box[2]) * 0.5
            if abs(cx - deliv_w * 0.5) > 1.5:
                issues.append("DEPTH_SANDWICH_ASYMMETRIC_TITLE_STAGE")

    raw_cta_last = spec.get("cta_last", True)
    cta_last_flag = raw_cta_last if isinstance(raw_cta_last, bool) else True
    if not isinstance(raw_cta_last, bool):
        issues.append("AROLL_INVALID_CTA_LAST_FLAG")
    kept = dedupe_retake_clauses(spec.get("clauses") or [], cta_last=cta_last_flag)
    return {
        "schema": "aroll-depth-sandwich/v1",
        "ok": len(issues) == 0,
        "issues": sorted(set(issues)),
        "keptClauses": kept,
        "faceOverlapRatio": round(overlap_ratio, 4),
        "zPlanes": [
            {"z": 0, "role": "background_plate"},
            {"z": 1, "role": "kinetic_title_behind_subject", "box": list(title_box) if title_box else []},
            {"z": 2, "role": "subject_alpha_matte_foreground"},
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut Cartoon Presenter & 5-Skill Creator Suite Gate.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_rig = sub.add_parser("validate-rig", help="Validate cartoon presenter rig & 60fps RCA motion JSON.")
    p_rig.add_argument("spec_json", type=Path)

    p_car = sub.add_parser("compile-carousel", help="Compile bilingual AR/EN carousel spec from JSON.")
    p_car.add_argument("input_json", type=Path)

    p_depth = sub.add_parser("plan-depth-sandwich", help="Validate A-roll retake dedupe & depth-sandwich JSON.")
    p_depth.add_argument("spec_json", type=Path)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "validate-rig":
            res = validate_cartoon_rig_and_motion(safe_read_regular_json(args.spec_json))
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0 if res["ok"] else 1
        if args.cmd == "compile-carousel":
            cfg = safe_read_regular_json(args.input_json)
            res = compile_bilingual_carousel_spec(
                cfg.get("slides") or [],
                language=str(cfg.get("language") or "en"),
                aspect=str(cfg.get("aspect") or "4:5"),
                skin_id=str(cfg.get("skin_id") or "caliber_blueprint_light"),
                fps=cfg.get("fps", 60),
            )
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0 if res["ok"] else 1
        if args.cmd == "plan-depth-sandwich":
            res = plan_aroll_depth_sandwich(safe_read_regular_json(args.spec_json))
            print(json.dumps(res, indent=2, ensure_ascii=False))
            return 0 if res["ok"] else 1
    except (OSError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
