#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Queryable per-frame scene graph inspector, transcript paper-edit cutter & review-markup resolver.

Pure Python stdlib, zero network calls. Identical determinism across native-gpu and cloud-cpu hosts.
"""
from __future__ import annotations

from html.parser import HTMLParser
import math
import re
from typing import Any

_ARABIC_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u0870-\u089F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]")
_LATIN_RUN_RE = re.compile(r"[A-Za-z][A-Za-z0-9._:/-]{1,}")
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_BDI_OPEN_RE = re.compile(r"<bdi\b", re.IGNORECASE)
_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_EDGE_PUNCT_RE = re.compile(r"^[^\w]+|[^\w]+$", re.UNICODE)


class _BidiMarkupParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.visible_parts: list[str] = []
        self.outside_ltr_parts: list[str] = []
        self.bdi_stack: list[str] = []
        self.bdi_opens: int = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "bdi":
            self.bdi_opens += 1
            dir_vals = [((v or "").strip().lower()) for k, v in attrs if k.lower() == "dir"]
            self.bdi_stack.append(dir_vals[0] if len(dir_vals) == 1 else "")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() == "bdi":
            self.bdi_opens += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "bdi" and self.bdi_stack:
            self.bdi_stack.pop()

    def handle_data(self, data: str) -> None:
        self.visible_parts.append(data)
        if not self.bdi_stack or self.bdi_stack[-1] != "ltr":
            self.outside_ltr_parts.append(data)


def _parse_bidi_markup(text: str) -> tuple[str, str, bool]:
    parser = _BidiMarkupParser()
    parser.feed(text)
    parser.close()
    no_comments = _HTML_COMMENT_RE.sub("", text)
    malformed = bool(parser.bdi_stack) or parser.bdi_opens < len(_BDI_OPEN_RE.findall(no_comments))
    return "".join(parser.visible_parts), "".join(parser.outside_ltr_parts), malformed


def _is_real_num(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _srgb_lin(c: int) -> float:
    x = max(0, min(255, c)) / 255.0
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def wcag_contrast(fg_hex: str, bg_hex: str) -> float:
    def lum(h: str) -> float:
        if not isinstance(h, str) or not _HEX_RE.fullmatch(h):
            raise ValueError(f"invalid #RRGGBB hex color: {h!r}")
        s = h[1:]
        return (
            0.2126 * _srgb_lin(int(s[0:2], 16))
            + 0.7152 * _srgb_lin(int(s[2:4], 16))
            + 0.0722 * _srgb_lin(int(s[4:6], 16))
        )

    l1, l2 = sorted((lum(fg_hex), lum(bg_hex)), reverse=True)
    return round((l1 + 0.05) / (l2 + 0.05), 3)


def _norm_tok(raw: str) -> str:
    return _EDGE_PUNCT_RE.sub("", str(raw).strip().lower())


def inspect_frame_scene_graph(
    frame_idx: int,
    entities: list[dict[str, Any]],
    canvas_w: int = 1080,
    canvas_h: int = 1920,
    dark_encode_delta_rmse: float = 0.0,
) -> dict[str, Any]:
    """Inspect per-frame bounding boxes, z-order, contrast, Arabic BiDi, dark blotching & companion clearance."""
    if not _is_real_num(canvas_w) or not _is_real_num(canvas_h) or canvas_w <= 0 or canvas_h <= 0:
        raise ValueError("canvas_w and canvas_h must be positive")
    if not _is_real_num(dark_encode_delta_rmse):
        raise ValueError("dark_encode_delta_rmse must be finite")

    fixes: list[dict[str, Any]] = []
    ordered = sorted(entities, key=lambda e: int(e.get("z", 0)))

    for ent in ordered:
        eid = str(ent.get("id", "unknown"))
        role = str(ent.get("role", "stage"))
        x1, y1, x2, y2 = (float(ent.get(k, 0.0)) for k in ("x1", "y1", "x2", "y2"))
        if not all(math.isfinite(v) for v in (x1, y1, x2, y2)) or x1 >= x2 or y1 >= y2:
            fixes.append({"id": eid, "severity": "P0", "code": "INVALID_BBOX"})
            continue

        width = x2 - x1
        cx = (x1 + x2) / 2.0

        if canvas_w == 1080 and canvas_h == 1920 and role == "stage":
            safe_l, safe_r = 72.0, 1008.0
            if width > (safe_r - safe_l):
                fixes.append({"id": eid, "severity": "P1", "code": "STAGE_SAFE_CENTER", "max_width_px": safe_r - safe_l})
            else:
                target_cx = 540.0 if abs(cx - 540.0) > 4.0 else cx
                target_x1 = max(safe_l, min(safe_r - width, target_cx - width / 2.0))
                dx = round(target_x1 - x1, 1)
                if dx:
                    fixes.append({"id": eid, "severity": "P1", "code": "STAGE_SAFE_CENTER", "delta_x_px": dx})

        # 772 px is pixel_companion_left_content_max_x_px (content left of companion alcove [792..984]).
        if canvas_w == 1080 and canvas_h == 1920 and role == "lower_card" and x2 > 772.0:
            fixes.append({"id": eid, "severity": "P0", "code": "COMPANION_CLEARANCE", "delta_x_px": round(772.0 - x2, 1)})

        if x1 < 0 or y1 < 0 or x2 > canvas_w or y2 > canvas_h:
            clip_l, clip_r = max(0.0, -x1), max(0.0, x2 - canvas_w)
            clip_t, clip_b = max(0.0, -y1), max(0.0, y2 - canvas_h)
            fix: dict[str, Any] = {
                "id": eid,
                "severity": "P0",
                "code": "FRAME_CLIP_OVERFLOW",
                "clip_left_px": round(clip_l, 1),
                "clip_right_px": round(clip_r, 1),
                "clip_top_px": round(clip_t, 1),
                "clip_bottom_px": round(clip_b, 1),
            }
            if not (clip_l and clip_r):
                fix["delta_x_px"] = round(clip_l - clip_r, 1)
            if not (clip_t and clip_b):
                fix["delta_y_px"] = round(clip_t - clip_b, 1)
            fixes.append(fix)

        if "fg_hex" in ent and "bg_hex" in ent:
            bg_hex = str(ent["bg_hex"])
            cr = wcag_contrast(str(ent["fg_hex"]), bg_hex)
            floor = 8.0 if role == "frame0_wordmark" else 4.5
            if cr < floor:
                alt = max(("#FFFFFF", "#0F172A"), key=lambda c: wcag_contrast(c, bg_hex))
                fixes.append({"id": eid, "severity": "P0", "code": "LOW_CONTRAST", "contrast": cr, "contrast_fix_hex": alt})

        raw_text = ent.get("text")
        text = "" if raw_text is None else str(raw_text)
        if text:
            font_px = ent.get("font_px", 42.0)
            if not _is_real_num(font_px) or float(font_px) <= 0:
                raise ValueError(f"font_px must be finite and positive for entity {eid!r}")
            font_f = float(font_px)
            visible_text, outside_ltr, unclosed_bdi = _parse_bidi_markup(text)
            if len(visible_text) * font_f * 0.55 > width:
                max_font = max(14, int(width / (max(1, len(visible_text)) * 0.55)))
                fixes.append({"id": eid, "severity": "P0", "code": "TEXT_OVERFLOW", "max_font_px": max_font})
            if _ARABIC_RE.search(visible_text) and (unclosed_bdi or _LATIN_RUN_RE.search(outside_ltr)):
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
    if not _is_real_num(fps) or fps <= 0:
        raise ValueError("fps must be finite and positive")
    if not all(_is_real_num(v) for v in (pad_s, short_grace_s, room_tone_dbfs)) or pad_s < 0 or short_grace_s < 0:
        raise ValueError("pad_s and short_grace_s must be finite and non-negative; room_tone_dbfs must be finite")

    spans: list[dict[str, Any]] = []
    prev_end = -1
    for i0, i1 in keep_indices:
        if i0 < 0 or i1 >= len(words) or i0 > i1:
            raise ValueError(f"invalid word index range ({i0}, {i1})")
        if i0 <= prev_end:
            raise ValueError(f"keep_indices must be strictly ascending and non-overlapping: ({i0}, {i1})")
        prev_end = i1
        raw_t0 = float(words[i0]["start_s"])
        raw_t1 = float(words[i1]["end_s"])
        if not (math.isfinite(raw_t0) and math.isfinite(raw_t1)) or raw_t0 < 0 or raw_t1 < raw_t0:
            raise ValueError(f"invalid word timestamps for range ({i0}, {i1}): [{raw_t0}, {raw_t1}]")
        t0 = max(0.0, raw_t0 - pad_s)
        t1 = raw_t1 + pad_s
        if (t1 - t0) < short_grace_s:
            t1 = t0 + short_grace_s
        start_f = round(t0 * fps)
        end_f = max(start_f + 1 if short_grace_s > 0 else start_f, round(t1 * fps))
        spans.append({
            "word_range": [i0, i1],
            "text": " ".join(str(words[i]["word"]) for i in range(i0, i1 + 1)),
            "start_frame": start_f,
            "end_frame": end_f,
            "room_tone_dbfs": room_tone_dbfs,
        })
    return {"fps": fps, "edl_spans": spans}


def bind_word_cues(words: list[dict[str, Any]], triggers: list[dict[str, Any]], fps: int = 30) -> list[dict[str, Any]]:
    """Bind visual beat cues directly to spoken phrase timestamps so animations follow cuts."""
    if not _is_real_num(fps) or fps <= 0:
        raise ValueError("fps must be finite and positive")
    norm_pairs: list[tuple[str, float]] = []
    for w in words:
        ts = float(w["start_s"])
        if not math.isfinite(ts) or ts < 0:
            raise ValueError(f"invalid word start_s: {ts!r}")
        key = _norm_tok(w["word"])
        if key:
            norm_pairs.append((key, ts))
    norm = [p[0] for p in norm_pairs]
    out: list[dict[str, Any]] = []
    for trig in triggers:
        toks = [k for t in str(trig["cue_on_phrase"]).split() if (k := _norm_tok(t))]
        hit = (
            next((i for i in range(len(norm) - len(toks) + 1) if norm[i : i + len(toks)] == toks), -1)
            if toks
            else -1
        )
        if hit >= 0:
            out.append({"beat_id": trig["beat_id"], "matched": True, "trigger_frame": round(norm_pairs[hit][1] * fps)})
        else:
            out.append({"beat_id": trig["beat_id"], "matched": False, "severity": "P0"})
    return out


def resolve_review_markup_to_overrides(
    markups: list[dict[str, Any]], canvas_w: int = 1080, canvas_h: int = 1920
) -> dict[str, Any]:
    """Convert spatial frame-pinned review annotations into non-destructive JSON episode overrides."""
    if not _is_real_num(canvas_w) or not _is_real_num(canvas_h) or canvas_w <= 0 or canvas_h <= 0:
        raise ValueError("canvas_w and canvas_h must be positive")
    overrides = []
    for idx, m in enumerate(sorted(markups, key=lambda x: int(x["frame"]))):
        frame = m["frame"]
        if not isinstance(frame, int) or isinstance(frame, bool) or frame < 0:
            raise ValueError(f"invalid frame index: {frame!r}")
        bbox = m["norm_bbox"]
        if not isinstance(bbox, (list, tuple)) or len(bbox) != 4 or not all(_is_real_num(v) for v in bbox):
            raise ValueError(f"norm_bbox must be 4 finite numbers, got {bbox!r}")
        nx1, ny1, nx2, ny2 = (float(v) for v in bbox)
        if not (0.0 <= nx1 < nx2 <= 1.0 and 0.0 <= ny1 < ny2 <= 1.0):
            raise ValueError(f"norm_bbox out of [0,1] or inverted: {bbox!r}")
        overrides.append({
            "override_id": f"ov_{idx:03d}",
            "frame": frame,
            "target_id": str(m.get("target_id", "")),
            "action": str(m["action"]),
            "pixel_bbox": [round(nx1 * canvas_w), round(ny1 * canvas_h), round(nx2 * canvas_w), round(ny2 * canvas_h)],
            "note": str(m.get("note", "")),
            "mutates_locked_asset": False,
        })
    return {"schema": "episode_pack_overrides_v1", "overrides": overrides}
