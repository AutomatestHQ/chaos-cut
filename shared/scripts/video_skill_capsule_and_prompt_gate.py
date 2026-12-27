#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Cross-model video prompt-skill sanitizer, watermark-row ingest guard,
honest-delivery render provenance stamp, and scheduled publish approval hold.
"""
from __future__ import annotations

import colorsys
import math
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)
import house_standards  # noqa: E402

SUPPORTED_MODELS: frozenset[str] = frozenset({"claude", "muse", "chatgpt", "gemini"})
BANNED_CHAOS_HEX: frozenset[str] = frozenset({"#005596"})
WATERMARK_KEYWORDS: tuple[str, ...] = (
    "tiktok watermark", "capcut watermark", "shutterstock", "getty images", "istockphoto", "unlicensed logo",
)
VALID_RENDER_BACKENDS: frozenset[str] = frozenset({"ROG_NATIVE_GPU", "CLOUD_VM_CPU_FAILOVER"})
TARGET_LUFS = float(house_standards.get("loudness.integrated_lufs"))
TARGET_LUFS_TOL = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
TARGET_DBTP = float(house_standards.get("loudness.true_peak_max_dbtp"))
_RGB_FUNC_RE = re.compile(r"\brgba?\(\s*([^()]*)\)", re.I)
_HSL_FUNC_RE = re.compile(r"\bhsla?\(\s*([^()]*)\)", re.I)
_PLUGIN_ROOT_RE = re.compile(r"\$(?:\{CLAUDE_PLUGIN_ROOT\}|CLAUDE_PLUGIN_ROOT\b)[/\\]?")
_PATH_PREFIX_SRC = r"(?:/" + r"home/|/Users/|/root/|~+/|[A-Za-z]:[/\\])"
_PATH_START_RE = re.compile(
    rf'(?P<dq>"{_PATH_PREFIX_SRC}(?:\\.|[^"\\\r\n])*")'
    rf"|(?P<sq>'{_PATH_PREFIX_SRC}(?:\\.|[^'\\\r\n])*')"
    rf"|(?P<uq>(?<![A-Za-z0-9_]){_PATH_PREFIX_SRC}[^\s\"'<>]*)"
)
_PATH_PREFIX_ONLY_RE = re.compile(rf"^{_PATH_PREFIX_SRC}")
_FILE_EXT_RE = re.compile(r"\.[A-Za-z0-9]{1,8}[.,;!?)\]]*\Z")
_ASPECT_RATIO_RE = re.compile(r"^\d+/\d+\Z")
_TITLE_OR_COPY_RE = re.compile(r"^(?:[A-Z][A-Za-z0-9_.-]*|\(\d+\))\Z")
_PROSE_STOPWORDS: frozenset[str] = frozenset(
    {"and", "or", "to", "from", "with", "for", "into", "at", "on", "in", "then", "please", "now", "done", "ok"}
)


def _parse_rgb_channel(tok: str) -> int | None:
    s = tok.strip()
    if not s:
        return None
    is_pct = s.endswith("%")
    num_s = s[:-1].strip() if is_pct else s
    try:
        val = float(num_s)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    if is_pct:
        val = val * 255.0 / 100.0
    return max(0, min(255, int(round(val))))


def _parse_hue_deg(tok: str) -> float | None:
    s = tok.strip().lower()
    if not s:
        return None
    scale = 1.0
    for suffix, factor in (("deg", 1.0), ("grad", 0.9), ("rad", 180.0 / math.pi), ("turn", 360.0)):
        if s.endswith(suffix):
            s = s[: -len(suffix)].strip()
            scale = factor
            break
    try:
        val = float(s)
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return val * scale


def _split_color_channels(raw: str) -> list[str] | None:
    body = raw.split("/", 1)[0].strip()
    if not body:
        return None
    if "," in body:
        parts = [p.strip() for p in body.split(",")]
        return parts[:3] if len(parts) in (3, 4) else None
    parts = body.split()
    return parts if len(parts) == 3 else None


def _has_banned_chaos_rgb_or_hsl(prompt: str) -> bool:
    for m in _RGB_FUNC_RE.finditer(prompt):
        ch = _split_color_channels(m.group(1))
        if not ch:
            continue
        if tuple(_parse_rgb_channel(c) for c in ch) == (0, 85, 150):
            return True
    for m in _HSL_FUNC_RE.finditer(prompt):
        ch = _split_color_channels(m.group(1))
        if not ch:
            continue
        h = _parse_hue_deg(ch[0])
        if h is None or not (ch[1].endswith("%") and ch[2].endswith("%")):
            continue
        try:
            s_val = float(ch[1][:-1].strip())
            l_val = float(ch[2][:-1].strip())
        except ValueError:
            continue
        if not (math.isfinite(s_val) and math.isfinite(l_val)):
            continue
        s_clamped = max(0.0, min(100.0, s_val)) / 100.0
        l_clamped = max(0.0, min(100.0, l_val)) / 100.0
        r, g, b = colorsys.hls_to_rgb((h % 360.0) / 360.0, l_clamped, s_clamped)
        if (int(round(r * 255.0)), int(round(g * 255.0)), int(round(b * 255.0))) == (0, 85, 150):
            return True
    return False


def _redact_home_paths(text: str) -> str:
    out: list[str] = []
    pos = 0
    n = len(text)
    while pos < n:
        m = _PATH_START_RE.search(text, pos)
        if not m:
            out.append(text[pos:])
            break
        out.append(text[pos : m.start()])
        end = m.end()
        if m.group("uq") is not None:
            tok0 = m.group("uq")
            if not _FILE_EXT_RE.search(tok0):
                line_end = n
                for stop_ch in ("\r", "\n", '"', "'", "<", ">"):
                    idx = text.find(stop_ch, end, line_end)
                    if idx != -1:
                        line_end = idx
                scan = end
                best_end = end
                title_end = end
                title_active = True
                while scan < line_end:
                    if text[scan] != " ":
                        break
                    t_start = scan + 1
                    while t_start < line_end and text[t_start] == " ":
                        t_start += 1
                    if t_start >= line_end:
                        break
                    t_end = t_start
                    while t_end < line_end and text[t_end] not in (" ", "\t"):
                        t_end += 1
                    tok = text[t_start:t_end]
                    if _PATH_PREFIX_ONLY_RE.match(tok):
                        break
                    has_sep = ("/" in tok or "\\" in tok) and not _ASPECT_RATIO_RE.match(tok)
                    has_ext = bool(_FILE_EXT_RE.search(tok))
                    if has_ext:
                        best_end = t_end
                        break
                    if has_sep:
                        best_end = t_end
                        title_end = t_end
                        title_active = True
                    elif tok.lower() in _PROSE_STOPWORDS:
                        break
                    elif title_active and _TITLE_OR_COPY_RE.match(tok):
                        title_end = t_end
                    else:
                        title_active = False
                    scan = t_end
                if best_end > end or title_end > end:
                    end = max(best_end, title_end)
        out.append("<REDACTED_PATH>")
        pos = end
    return "".join(out)


def _is_finite_real(v: object) -> bool:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:
        return False


def sanitize_cross_model_video_prompt(model: str, prompt: str, *, brand: str = "chaos-cut") -> dict[str, Any]:
    norm_model = model.strip().lower()
    if norm_model not in SUPPORTED_MODELS:
        return {"ok": False, "code": "UNSUPPORTED_MODEL", "model": norm_model}
    if "\u2014" in prompt or "\u2014" in brand:
        return {"ok": False, "code": "HB5_EM_DASH_FORBIDDEN", "model": norm_model}
    if brand.strip().lower().startswith("chaos"):
        for hx in BANNED_CHAOS_HEX:
            if hx.lower() in prompt.lower():
                return {"ok": False, "code": "CALIBER_DUO_HEX_FORBIDDEN_ON_CHAOS", "hex": hx}
        if _has_banned_chaos_rgb_or_hsl(prompt):
            return {"ok": False, "code": "CALIBER_DUO_HEX_FORBIDDEN_ON_CHAOS", "hex": "#005596"}
    cleaned = _PLUGIN_ROOT_RE.sub("", prompt)
    cleaned = _redact_home_paths(cleaned)
    return {"ok": True, "model": norm_model, "brand": brand, "sanitized_prompt": cleaned.strip()}


def check_watermark_row_ingest(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    rejected: list[dict[str, str]] = []
    accepted: list[str] = []
    for row in rows:
        clip_id = str(row.get("clip_id") or "")
        notes = " ".join(str(row.get("notes") or "").lower().split())
        has_watermark = bool(row.get("has_third_party_watermark")) or any(k in notes for k in WATERMARK_KEYWORDS)
        static_pan_only = bool(row.get("is_static_pan_filler"))
        if has_watermark:
            rejected.append({"clip_id": clip_id, "reason": "THIRD_PARTY_WATERMARK_REJECTED"})
        elif static_pan_only:
            rejected.append({"clip_id": clip_id, "reason": "STATIC_PAN_FILLER_REJECTED"})
        else:
            accepted.append(clip_id)
    return {"accepted": accepted, "rejected": rejected, "all_clean": len(rejected) == 0}


def build_honest_delivery_stamp(
    *,
    render_backend: str,
    measured_lufs: float,
    measured_dbtp: float,
    dereverb_applied: bool,
) -> dict[str, Any]:
    if render_backend not in VALID_RENDER_BACKENDS:
        return {"ok": False, "code": "UNKNOWN_RENDER_BACKEND"}
    if not (_is_finite_real(measured_lufs) and _is_finite_real(measured_dbtp)):
        return {"ok": False, "code": "INVALID_LOUDNESS_METRICS", "honest_delivery_verified": False}
    lufs_ok = abs(measured_lufs - TARGET_LUFS) <= TARGET_LUFS_TOL
    dbtp_ok = measured_dbtp <= TARGET_DBTP
    return {
        "ok": lufs_ok and dbtp_ok,
        "render_backend": render_backend,
        "measured_lufs": round(measured_lufs, 2),
        "target_lufs": TARGET_LUFS,
        "measured_dbtp": round(measured_dbtp, 2),
        "target_dbtp_max": TARGET_DBTP,
        "dereverb_applied": dereverb_applied is True,
        "honest_delivery_verified": lufs_ok and dbtp_ok,
    }


def hold_scheduled_publish(
    *,
    job_id: str,
    scheduled_iso: str,
    owner_approved: bool,
) -> dict[str, Any]:
    if owner_approved is not True:
        return {
            "job_id": job_id,
            "scheduled_iso": scheduled_iso,
            "status": "AWAITING_OWNER_APPROVAL",
            "publish_allowed": False,
        }
    return {
        "job_id": job_id,
        "scheduled_iso": scheduled_iso,
        "status": "APPROVED_FOR_PUBLISH",
        "publish_allowed": True,
    }
