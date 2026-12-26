#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Story-Beat -> 30/60fps Remotion compiler, Unicode AR/EN RTL wrapper & pure-stdlib PPTX/Excalidraw exporter."""
from __future__ import annotations

from dataclasses import dataclass
import html
import io
import math
import re
from typing import Any
import unicodedata
import zipfile
from xml.sax.saxutils import escape as xml_escape

SUPPORTED_BEAT_OPS = frozenset({
    "enter", "connect", "fade", "relabel", "focus", "trace", "metrics", "detail",
})
ENGINEERING_PRESETS = frozenset({"classic", "signal-flow", "blueprint", "editorial"})
HANDDRAWN_PRESETS = frozenset({"sketch", "pastel", "playbook", "notebook"})
_SHA40_RE = re.compile(r"[0-9a-fA-F]{40}")
_XML_INVALID_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")
_CLITIC_LATIN_RE = re.compile(r"^([\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF\u0640]+)([A-Za-z0-9].*)$")


def _is_arabic_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x0600 <= cp <= 0x06FF
        or 0x0750 <= cp <= 0x077F
        or 0x08A0 <= cp <= 0x08FF
        or 0xFB50 <= cp <= 0xFDFF
        or 0xFE70 <= cp <= 0xFEFF
    )


def _is_latin_or_digit(ch: str) -> bool:
    return ("A" <= ch <= "Z") or ("a" <= ch <= "z") or ("0" <= ch <= "9")


def _is_finite_real(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def _safe_xml_text(raw: Any) -> str:
    cleaned = _XML_INVALID_RE.sub("", str(raw))
    return xml_escape(cleaned, {'"': "&quot;", "'": "&apos;"})


def _has_strictly_outer_pair(core: str, opener: str, closer: str) -> bool:
    if len(core) < 2 or core[0] != opener or core[-1] != closer:
        return False
    if opener == closer:
        return core.count(opener) == 2
    depth = 0
    for idx, ch in enumerate(core):
        if ch == opener:
            depth += 1
        elif ch == closer:
            depth -= 1
            if depth < 0 or (depth == 0 and idx < len(core) - 1):
                return False
    return depth == 0


def _peel_outer_delims(tok: str) -> tuple[str, str, str]:
    lead = ""
    trail = ""
    core = tok
    pairs = {"(": ")", "[": "]", "{": "}", '"': '"', "'": "'"}
    while core and core[0] in ".,;:!?،؛؟()[]{}\"'":
        ch = core[0]
        if ch in pairs:
            if _has_strictly_outer_pair(core, ch, pairs[ch]):
                lead += ch
                trail = pairs[ch] + trail
                core = core[1:-1]
                continue
            if pairs[ch] in core[1:]:
                break
        lead += ch
        core = core[1:]
    while core and core[-1] in ".,;:!?،؛؟)]}\"'":
        ch = core[-1]
        opener = next((k for k, v in pairs.items() if v == ch), None)
        if opener and opener in core[:-1]:
            break
        trail = ch + trail
        core = core[:-1]
    return lead, core, trail


def _format_rtl_bdi_line(ln: str) -> str:
    raw_toks = ln.split(" ")
    out: list[str] = []
    i = 0
    while i < len(raw_toks):
        tok = raw_toks[i]
        t_lead, t_core, t_trail = _peel_outer_delims(tok)
        m_clitic = _CLITIC_LATIN_RE.match(t_core)
        if m_clitic:
            ar_pfx, lat_raw = m_clitic.groups()
            l_lead, l_core, l_trail = _peel_outer_delims(lat_raw)
            out.append(
                f'{html.escape(t_lead + ar_pfx + l_lead, quote=False)}'
                f'<bdi dir="ltr">{html.escape(l_core, quote=False)}</bdi>'
                f'{html.escape(l_trail + t_trail, quote=False)}'
            )
            i += 1
            continue
        if any(_is_latin_or_digit(c) for c in tok) and not any(_is_arabic_char(c) for c in tok):
            run_toks = [tok]
            j = i + 1
            while j < len(raw_toks):
                nxt = raw_toks[j]
                if any(_is_latin_or_digit(c) for c in nxt) and not any(_is_arabic_char(c) for c in nxt):
                    run_toks.append(nxt)
                    j += 1
                else:
                    break
            joined = " ".join(run_toks)
            lead, core, trail = _peel_outer_delims(joined)
            out.append(
                f'{html.escape(lead, quote=False)}<bdi dir="ltr">{html.escape(core, quote=False)}</bdi>{html.escape(trail, quote=False)}'
            )
            i = j
            continue
        out.append(html.escape(tok, quote=False))
        i += 1
    return " ".join(out)


def measure_unicode_visual_units(text: str) -> float:
    """Measure visual width units across Latin, Arabic contextual shaping, and East Asian W/F ranges."""
    units = 0.0
    for ch in text:
        cat = unicodedata.category(ch)
        if cat in ("Mn", "Me", "Cf"):
            continue
        eaw = unicodedata.east_asian_width(ch)
        if eaw in ("W", "F"):
            units += 2.0
        elif _is_arabic_char(ch):
            units += 1.05
        else:
            units += 1.0
    return units


def _split_grapheme_units(text: str) -> list[str]:
    """Group each base code point with trailing combining/zero-width marks so shaping stays intact."""
    clusters: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        if clusters and cat in ("Mn", "Me", "Cf"):
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


def wrap_bilingual_diagram_label(
    text: str,
    max_units_per_line: float,
    *,
    isolate_ltr_runs_in_rtl: bool = True,
) -> dict[str, Any]:
    """Unicode word-boundary wrapper immune to ASCII \\w mid-word Arabic splitting (#2144) and RTL anchor shift (#935)."""
    if not _is_finite_real(max_units_per_line) or float(max_units_per_line) <= 1.0:
        raise ValueError("max_units_per_line must be a finite number > 1.0")
    if not isinstance(text, str):
        raise ValueError("text must be a string")
    limit = float(max_units_per_line)
    words = [w for w in text.strip().split() if w]
    contains_ar = any(_is_arabic_char(ch) for ch in text)
    lines: list[str] = []
    cur_words: list[str] = []
    cur_units = 0.0

    for word in words:
        w_units = measure_unicode_visual_units(word)
        sep_units = 1.0 if cur_words else 0.0
        if cur_words and (cur_units + sep_units + w_units) > limit:
            lines.append(" ".join(cur_words))
            cur_words = [word]
            cur_units = w_units
        else:
            cur_words.append(word)
            cur_units += sep_units + w_units
    if cur_words:
        lines.append(" ".join(cur_words))

    bdi_lines: list[str] = []
    for ln in lines:
        if contains_ar and isolate_ltr_runs_in_rtl:
            bdi_lines.append(_format_rtl_bdi_line(ln))
        else:
            bdi_lines.append(html.escape(ln, quote=False))

    return {
        "is_rtl": contains_ar,
        "html_dir": "rtl" if contains_ar else "ltr",
        "svg_scene_direction": "ltr",
        "text_anchor": "middle",
        "lines": lines,
        "bdi_lines": bdi_lines,
        "grapheme_cluster_count": sum(len(_split_grapheme_units(ln)) for ln in lines),
    }


@dataclass(frozen=True)
class RemotionBeatTrack:
    beat_id: str
    op: str
    anchor: str
    start_frame: int
    duration_frames: int
    end_frame: int
    caption: str


def compile_story_to_remotion_timeline(
    story_spec: dict[str, Any],
    *,
    fps: int = 30,
    width: int = 1080,
    height: int = 1920,
) -> dict[str, Any]:
    """Compile declarative story beats directly into frame-exact 30/60fps Remotion timelines (zero MediaRecorder drift)."""
    if isinstance(fps, bool) or fps not in (30, 60):
        raise ValueError(f"Unsupported studio fps {fps!r}; expected 30 or 60")
    if isinstance(width, bool) or not isinstance(width, int) or isinstance(height, bool) or not isinstance(height, int) or width <= 0 or height <= 0:
        raise ValueError(f"Invalid canvas dimensions {width!r}x{height!r}")
    if not isinstance(story_spec, dict):
        raise ValueError("story_spec must be a dict")
    rejected_branches = {str(b) for b in (story_spec.get("rejected_branches") or [])}
    beats_in = story_spec.get("beats") or []
    if not beats_in:
        raise ValueError("story_spec.beats must be non-empty")

    cursor = 0
    tracks: list[RemotionBeatTrack] = []
    for idx, beat in enumerate(beats_in):
        if not isinstance(beat, dict):
            raise ValueError(f"beat {idx} must be a dict")
        op = str(beat.get("op", "")).strip().lower()
        if op not in SUPPORTED_BEAT_OPS:
            raise ValueError(f"Unsupported story beat op: {op!r}")
        branch_state = str(beat.get("lifecycle_state", "active")).strip().lower()
        anchor = str(beat.get("anchor", "")).strip()
        if branch_state in ("rejected", "inactive") or anchor in rejected_branches:
            continue
        if op == "detail":
            detail_lines = beat.get("lines")
            if detail_lines is None:
                detail_lines = []
            if not isinstance(detail_lines, (list, tuple)):
                raise ValueError(f"detail beat {idx} lines must be a list or tuple")
            if len(detail_lines) > 20:
                raise ValueError(f"detail beat {idx} exceeds 20-line code excerpt cap ({len(detail_lines)})")
            rev = str(beat.get("revision", ""))
            if rev not in ("head", "base") and not _SHA40_RE.fullmatch(rev):
                raise ValueError(f"detail beat {idx} requires pinned 40-hex SHA or head/base revision")

        dur_raw = beat.get("duration_sec", 2.0)
        if not _is_finite_real(dur_raw) or float(dur_raw) <= 0.0:
            raise ValueError(f"duration_sec must be a finite positive number, got {dur_raw!r}")
        dur_frames = max(1, int(round(float(dur_raw) * fps)))
        tracks.append(
            RemotionBeatTrack(
                beat_id=str(beat.get("id", f"beat_{idx + 1:02d}")),
                op=op,
                anchor=anchor,
                start_frame=cursor,
                duration_frames=dur_frames,
                end_frame=cursor + dur_frames,
                caption=str(beat.get("caption", "")),
            )
        )
        cursor += dur_frames

    if not tracks:
        raise ValueError("story_spec produced zero active tracks")

    return {
        "schemaVersion": 1,
        "engine": "chaos-cut-remotion-deterministic",
        "fps": fps,
        "width": width,
        "height": height,
        "vram_cap_mib": 4740,
        "cloud_cpu_parity": True,
        "ambient_time_scale": 1.0,
        "total_frames": cursor,
        "exact_duration_sec": round(cursor / fps, 4),
        "tracks": [t.__dict__ for t in tracks],
    }


def export_diagram_to_excalidraw(spec: dict[str, Any], *, preset: str = "editorial") -> dict[str, Any]:
    """Export Diagram-IR nodes and orthogonal edges into an offline .excalidraw scene."""
    p_low = preset.strip().lower()
    if p_low in ENGINEERING_PRESETS:
        roughness = 0
    elif p_low in HANDDRAWN_PRESETS:
        roughness = 1
    else:
        raise ValueError(f"Unknown preset: {preset!r}")

    elements: list[dict[str, Any]] = []
    node_ids: set[str] = set()
    for node in spec.get("nodes", []):
        x, y = node.get("x", 0.0), node.get("y", 0.0)
        w, h = node.get("width", 160.0), node.get("height", 72.0)
        if not all(_is_finite_real(v) for v in (x, y, w, h)) or float(w) <= 0.0 or float(h) <= 0.0:
            raise ValueError(f"Invalid node geometry: {node!r}")
        nid = str(node["id"])
        node_ids.add(nid)
        elements.append({
            "id": nid,
            "type": "rectangle",
            "x": float(x),
            "y": float(y),
            "width": float(w),
            "height": float(h),
            "roughness": roughness,
            "strokeColor": "#181D27",
            "backgroundColor": "#FFFFFF",
            "customData": {
                "label": str(node.get("label", "")),
                "erdChange": node.get("erd_change"),
            },
        })
    for edge in spec.get("edges", []):
        pts = edge.get("points", [[0, 0], [80, 0]])
        if not isinstance(pts, (list, tuple)) or len(pts) < 2:
            raise ValueError(f"Invalid edge points: {edge!r}")
        for pt in pts:
            if not isinstance(pt, (list, tuple)) or len(pt) != 2 or not all(_is_finite_real(v) for v in pt):
                raise ValueError(f"Invalid edge point: {pt!r}")
        src = str(edge.get("from", ""))
        dst = str(edge.get("to", ""))
        if (src and src not in node_ids) or (dst and dst not in node_ids):
            raise ValueError(f"Edge references unknown node id: {src!r}->{dst!r}")
        elements.append({
            "id": str(edge["id"]),
            "type": "arrow",
            "roughness": roughness,
            "points": [[float(p[0]), float(p[1])] for p in pts],
            "startBinding": {"elementId": src},
            "endBinding": {"elementId": dst},
        })
    return {
        "type": "excalidraw",
        "version": 2,
        "source": "https://docs.automatest.org",
        "elements": elements,
        "appState": {"viewBackgroundColor": "#F8FAFC", "gridSize": 8},
    }


def export_story_to_pptx_bytes(story_spec: dict[str, Any]) -> bytes:
    """Write a pure-stdlib in-memory ZIP32 OOXML .pptx deck from story beats (zero external binaries)."""
    timeline = compile_story_to_remotion_timeline(story_spec, fps=30, width=1920, height=1080)
    tracks = timeline["tracks"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=False) as zf:
        slide_overrides = "".join(
            f'<Override PartName="/ppt/slides/slide{i}.xml" '
            f'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
            for i in range(1, len(tracks) + 1)
        )
        zf.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/ppt/presentation.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
            f"{slide_overrides}</Types>",
        )
        zf.writestr(
            "_rels/.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="ppt/presentation.xml"/></Relationships>',
        )
        sld_ids = "".join(
            f'<p:sldId id="{255 + i}" r:id="rId{i}"/>' for i in range(1, len(tracks) + 1)
        )
        zf.writestr(
            "ppt/presentation.xml",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
            'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
            f"<p:sldIdLst>{sld_ids}</p:sldIdLst>"
            '<p:sldSz cx="12192000" cy="6858000"/></p:presentation>',
        )
        pres_rels = "".join(
            f'<Relationship Id="rId{i}" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
            f'Target="slides/slide{i}.xml"/>'
            for i in range(1, len(tracks) + 1)
        )
        zf.writestr(
            "ppt/_rels/presentation.xml.rels",
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{pres_rels}</Relationships>',
        )
        for i, tr in enumerate(tracks, start=1):
            esc_op = _safe_xml_text(tr["op"])
            esc_anchor = _safe_xml_text(tr["anchor"])
            esc_cap = _safe_xml_text(tr["caption"])
            zf.writestr(
                f"ppt/slides/slide{i}.xml",
                '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
                'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">'
                "<p:cSld><p:spTree>"
                f'<p:sp><p:txBody><a:p><a:r><a:t>[{esc_op}] {esc_anchor}: {esc_cap}</a:t></a:r></a:p></p:txBody></p:sp>'
                "</p:spTree></p:cSld></p:sld>",
            )
    return buf.getvalue()
