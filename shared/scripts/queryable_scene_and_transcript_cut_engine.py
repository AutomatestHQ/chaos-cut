#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Queryable per-frame scene graph inspector, transcript paper-edit cutter & review-markup resolver.

Pure Python stdlib, zero network calls. Identical determinism across ROG native-gpu and Cloud-VM cloud-cpu.
"""
from __future__ import annotations

import re
from typing import Any

_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_RUN_RE = re.compile(r"[A-Za-z][A-Za-z0-9._:/-]{1,}")
_BDI_LTR_RE = re.compile(r"<bdi\s+dir=[\"']ltr[\"']\s*>[^<]+</bdi>", re.IGNORECASE)


def _srgb_lin(c: int) -> float:
    x = max(0, min(255, c)) / 255.0
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def wcag_contrast(fg_hex: str, bg_hex: str) -> float:
    def lum(h: str) -> float:
        s = h.lstrip("#")
        if len(s) != 6:
            return 0.0
        return (
            0.2126 * _srgb_lin(int(s[0:2], 16))
            + 0.7152 * _srgb_lin(int(s[2:4], 16))
            + 0.0722 * _srgb_lin(int(s[4:6], 16))
        )

    l1, l2 = sorted((lum(fg_hex), lum(bg_hex)), reverse=True)
    return round((l1 + 0.05) / (l2 + 0.05), 3)


def inspect_frame_scene_graph(
    frame_idx: int,
    entities: list[dict[str, Any]],
    canvas_w: int = 1080,
    canvas_h: int = 1920,
    dark_encode_delta_rmse: float = 0.0,
) -> dict[str, Any]:
    """Inspect per-frame bounding boxes, z-order, contrast, Arabic BiDi, dark blotching & companion clearance."""
    fixes: list[dict[str, Any]] = []
    ordered = sorted(entities, key=lambda e: int(e.get("z", 0)))

    for ent in ordered:
        eid = str(ent.get("id", "unknown"))
        role = str(ent.get("role", "stage"))
        x1, y1, x2, y2 = (float(ent.get(k, 0.0)) for k in ("x1", "y1", "x2", "y2"))
        cx = (x1 + x2) / 2.0

        if canvas_w == 1080 and canvas_h == 1920 and role == "stage":
            dx = 0.0
            if x1 < 72.0:
                dx = 72.0 - x1
            elif x2 > 1008.0:
                dx = 1008.0 - x2
            elif abs(cx - 540.0) > 4.0:
                dx = round(540.0 - cx, 1)
            if dx:
                fixes.append({"id": eid, "severity": "P1", "code": "STAGE_SAFE_CENTER", "delta_x_px": round(dx, 1)})

        if role in ("companion", "lower_card") and x2 > 772.0:
            fixes.append({"id": eid, "severity": "P0", "code": "COMPANION_CLEARANCE", "delta_x_px": round(772.0 - x2, 1)})

        if x1 < 0 or y1 < 0 or x2 > canvas_w or y2 > canvas_h:
            fixes.append({
                "id": eid,
                "severity": "P0",
                "code": "FRAME_CLIP_OVERFLOW",
                "delta_x_px": round(max(0.0, -x1) - max(0.0, x2 - canvas_w), 1),
                "delta_y_px": round(max(0.0, -y1) - max(0.0, y2 - canvas_h), 1),
            })

        if "fg_hex" in ent and "bg_hex" in ent:
            cr = wcag_contrast(str(ent["fg_hex"]), str(ent["bg_hex"]))
            floor = 8.0 if role == "frame0_wordmark" else 4.5
            if cr < floor:
                alt = "#FFFFFF" if wcag_contrast("#FFFFFF", str(ent["bg_hex"])) >= floor else "#0F172A"
                fixes.append({"id": eid, "severity": "P0", "code": "LOW_CONTRAST", "contrast": cr, "contrast_fix_hex": alt})

        text = str(ent.get("text", ""))
        if text:
            font_px = float(ent.get("font_px", 42.0))
            box_w = max(1.0, x2 - x1)
            stripped = re.sub(r"<[^>]+>", "", text)
            if len(stripped) * font_px * 0.55 > box_w:
                max_font = max(14, int(box_w / (max(1, len(stripped)) * 0.55)))
                fixes.append({"id": eid, "severity": "P0", "code": "TEXT_OVERFLOW", "max_font_px": max_font})
            if _ARABIC_RE.search(text):
                unwrapped = _BDI_LTR_RE.sub("", text)
                if _LATIN_RUN_RE.search(unwrapped):
                    fixes.append({"id": eid, "severity": "P1", "code": "MISSING_BDI_LTR"})

    if dark_encode_delta_rmse > 4.5:
        fixes.append({"id": "__encoder__", "severity": "P1", "code": "DARK_BLOTCHING_ENCODE_LOSS", "recommend_crf": 17})

    p0_p1 = [f for f in fixes if f["severity"] in ("P0", "P1")]
    return {"frame": frame_idx, "ok": not p0_p1, "entity_count": len(ordered), "fixes": fixes}


def compile_transcript_paper_edit(
    words: list[dict[str, Any]],
    keep_indices: list[tuple[int, int]],
    fps: int = 30,
    pad_s: float = 0.12,
    short_grace_s: float = 0.10,
    room_tone_dbfs: float = -58.0,
) -> dict[str, Any]:
    """Map spoken word-timestamp ranges to frame-accurate EDL segments with -58 dBFS breath protection."""
    spans: list[dict[str, Any]] = []
    for i0, i1 in keep_indices:
        if i0 < 0 or i1 >= len(words) or i0 > i1:
            raise ValueError(f"invalid word index range ({i0}, {i1})")
        t0 = max(0.0, float(words[i0]["start_s"]) - pad_s)
        t1 = float(words[i1]["end_s"]) + pad_s
        if (t1 - t0) < short_grace_s:
            t1 = t0 + short_grace_s
        spans.append({
            "word_range": [i0, i1],
            "text": " ".join(str(words[i]["word"]) for i in range(i0, i1 + 1)),
            "start_frame": round(t0 * fps),
            "end_frame": round(t1 * fps),
            "room_tone_dbfs": room_tone_dbfs,
        })
    return {"fps": fps, "edl_spans": spans}


def bind_word_cues(words: list[dict[str, Any]], triggers: list[dict[str, Any]], fps: int = 30) -> list[dict[str, Any]]:
    """Bind visual beat cues directly to spoken phrase timestamps so animations follow cuts."""
    norm = [str(w["word"]).strip().lower() for w in words]
    out: list[dict[str, Any]] = []
    for trig in triggers:
        toks = str(trig["cue_on_phrase"]).strip().lower().split()
        hit = (
            next((i for i in range(len(norm) - len(toks) + 1) if norm[i : i + len(toks)] == toks), -1)
            if toks
            else -1
        )
        if hit >= 0:
            ts = float(words[hit]["start_s"])
            out.append({"beat_id": trig["beat_id"], "matched": True, "trigger_frame": round(ts * fps)})
        else:
            out.append({"beat_id": trig["beat_id"], "matched": False, "severity": "P0"})
    return out


def resolve_review_markup_to_overrides(
    markups: list[dict[str, Any]], canvas_w: int = 1080, canvas_h: int = 1920
) -> dict[str, Any]:
    """Convert spatial frame-pinned review annotations into non-destructive JSON episode overrides."""
    overrides = []
    for idx, m in enumerate(sorted(markups, key=lambda x: int(x["frame"]))):
        nx1, ny1, nx2, ny2 = (max(0.0, min(1.0, float(v))) for v in m["norm_bbox"])
        overrides.append({
            "override_id": f"ov_{idx:03d}",
            "frame": int(m["frame"]),
            "target_id": str(m.get("target_id", "")),
            "action": str(m["action"]),
            "pixel_bbox": [round(nx1 * canvas_w), round(ny1 * canvas_h), round(nx2 * canvas_w), round(ny2 * canvas_h)],
            "note": str(m.get("note", "")),
            "mutates_locked_asset": False,
        })
    return {"schema": "episode_pack_overrides_v1", "overrides": overrides}
