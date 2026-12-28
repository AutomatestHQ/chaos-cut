#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Deterministic 7-engine shot router (`route-beat/v1`) for ChaosCut.

Routes storyboard beat dicts to one of the 7 locked commercial-safe engines while enforcing:
- banned upstream tool/model rejection (`HB_ROUTER_BANNED_TOOL`, unified with `validate_licences`)
- mentioned-only word-boundary logo firewall (`HB_LOGO_UNMENTIONED`)
- frame-floored integer timing (`math.floor(t * fps + 1e-9)`)
- automatic B-roll split when beats exceed channel max (house `broll.max_clip_s` / `4.0s` retro-shorts)
- Arabic RTL & zero-text `fframes` routing rules
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import house_standards  # noqa: E402
import validate_licences  # noqa: E402

SCHEMA_VERSION = "route-beat/v1"

LOCKED_ENGINES: tuple[str, ...] = (
    "fframes-1.4.4",
    "remotion-4.0.550",
    "motion-canvas-mc-launch",
    "manim-ce-headless",
    "solidcraft-cadquery-manifold",
    "threejs-headless-framelock",
    "gsplat-turntable",
)

BANNED_UPSTREAM_TOOLS: frozenset[str] = frozenset({
    "mcp-for-blender",
    "trellis",
    "instantmesh",
    "hunyuan3d",
    "wan2.2",
    "lygia",
    "audiocraft",
    "musicgen",
    "fish-speech",
    "fish-speech-s2-pro",
    "moviepy",
    "tonejs",
})

SPLAT_EXTS = (".ply", ".splat", ".spz")
MESH_EXTS = (".glb", ".gltf")
MANIM_KINDS = frozenset({"math_proof", "graph_derivation", "tensor_diagram"})
MOTION_CANVAS_KINDS = frozenset({"code_diff_walkthrough", "state_machine_trace", "architecture_flow"})
FFRAMES_KINDS = frozenset({"ambient_bg_plate", "anime_character_rig"})
AR_WORD_CHARS = r"\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFC"
# Match actual Arabic letters (not bare comma/digits) for RTL rerouting.
ARABIC_LETTER_RE = re.compile(r"[\u0621-\u064A\u066E-\u06D3\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFC]")
NON_WORD_SPLIT_RE = re.compile(rf"[^\w{AR_WORD_CHARS}+#]+", re.UNICODE)
AR_CLITIC_PREFIX_RE = re.compile(r"^(?:وال|بال|فال|كال|لل|ال|و|ب|ف|ك|ل)\u0640?(?=[A-Za-z])")


def _floor_frame(t_sec: float, fps: int) -> int:
    return math.floor(float(t_sec) * float(fps) + 1e-9)


def _tokenize_transcript(text: str) -> set[str]:
    low = text.lower().strip()
    tokens: set[str] = set()
    for tok in NON_WORD_SPLIT_RE.split(low):
        if not tok:
            continue
        tokens.add(tok)
        stripped = AR_CLITIC_PREFIX_RE.sub("", tok)
        if stripped != tok and stripped:
            tokens.add(stripped)
    return tokens


def _logo_is_mentioned(logo: str, transcript: str, tokens: set[str]) -> bool:
    norm = re.sub(r"\s+", " ", logo.strip().lower())
    if not norm:
        return False
    parts = [p for p in NON_WORD_SPLIT_RE.split(norm) if p]
    if not parts:
        return False
    if len(parts) == 1:
        return parts[0] in tokens
    sep = rf"[^\w{AR_WORD_CHARS}+#]+"
    clitic = rf"(?:وال|بال|فال|كال|لل|ال|و|ب|ف|ك|ل)\u0640?"
    pat = rf"(?<![\w{AR_WORD_CHARS}+#])(?:{clitic})?" + sep.join(re.escape(p) for p in parts) + rf"(?![\w{AR_WORD_CHARS}+#])"
    return bool(re.search(pat, transcript.lower(), re.UNICODE))


def _max_broll_s(channel: str) -> float:
    ch = channel.strip().lower()
    if ch in ("retro-shorts", "omg-shorts", "retro"):
        return 4.0
    return float(house_standards.get("broll.max_clip_s"))


def _split_range_frames(start_frame: int, end_frame: int, max_frames: int, fps: int) -> list[dict[str, Any]]:
    segments: list[dict[str, Any]] = []
    cur = start_frame
    while cur < end_frame:
        nxt = min(end_frame, cur + max_frames)
        segments.append({
            "startFrame": cur,
            "endFrame": nxt,
            "durationFrames": nxt - cur,
            "startSec": round(cur / float(fps), 4),
            "endSec": round(nxt / float(fps), 4),
            "layout": "broll_split",
        })
        cur = nxt
    return segments


def _is_banned_tool(tool: str) -> bool:
    low = tool.strip().lower()
    norm = low.replace("_", "-")
    if low in BANNED_UPSTREAM_TOOLS or norm in BANNED_UPSTREAM_TOOLS:
        return True
    return bool(validate_licences.check_banned_token(low, label="requested_tools"))


def _load_beat_arg(beat_json: str) -> Any:
    raw = beat_json.strip()
    if not raw.startswith("{") and len(raw) < 256:
        try:
            p = Path(beat_json)
            if p.is_file():
                return json.loads(p.read_text(encoding="utf-8"))
        except OSError:
            pass
    return json.loads(beat_json)


def route_beat(beat: Mapping[str, Any]) -> dict[str, Any]:
    """Route one storyboard beat dict to a locked ChaosCut engine with fail-closed gates."""
    errors: list[dict[str, str]] = []
    notes: list[str] = []

    channel = str(beat.get("channel") or "automatest-shorts").strip().lower()
    aspect = str(beat.get("aspect") or ("16:9" if "training" in channel or "launch" in channel else "9:16")).strip()
    raw_fps = beat.get("fps", 30)
    if isinstance(raw_fps, bool):
        return {"schema": SCHEMA_VERSION, "ok": False, "engine": None, "preflightHooks": [], "subBeats": [], "errors": [{"code": "HB_BEAT_TIMING", "detail": f"invalid bool fps: {raw_fps!r}"}]}
    try:
        fps = int(raw_fps)
        t_start = float(beat.get("t_start", 0.0))
        t_end = float(beat.get("t_end", 0.0))
    except (TypeError, ValueError) as exc:
        return {"schema": SCHEMA_VERSION, "ok": False, "engine": None, "preflightHooks": [], "subBeats": [], "errors": [{"code": "HB_BEAT_TIMING", "detail": str(exc)}]}
    if fps <= 0 or not (math.isfinite(t_start) and math.isfinite(t_end)) or t_start < 0.0 or t_end <= t_start:
        return {"schema": SCHEMA_VERSION, "ok": False, "engine": None, "preflightHooks": [], "subBeats": [], "errors": [{"code": "HB_BEAT_TIMING", "detail": f"invalid timing [{t_start}, {t_end}] @ fps={fps}"}]}

    start_frame = _floor_frame(t_start, fps)
    end_frame = _floor_frame(t_end, fps)
    if end_frame <= start_frame:
        return {"schema": SCHEMA_VERSION, "ok": False, "engine": None, "preflightHooks": [], "subBeats": [], "errors": [{"code": "HB_BEAT_TIMING", "detail": f"zero-length floored frame range [{start_frame}, {end_frame}]"}]}

    requested_tools = [str(t).strip().lower() for t in (beat.get("requested_tools") or []) if str(t).strip()]
    banned_hits = sorted({t for t in requested_tools if _is_banned_tool(t)})
    if banned_hits:
        errors.append({"code": "HB_ROUTER_BANNED_TOOL", "detail": f"banned upstream tools requested: {banned_hits}"})

    transcript = str(beat.get("spoken_transcript") or "")
    tokens = _tokenize_transcript(transcript)
    requested_logos = [str(x).strip() for x in (beat.get("requested_logos") or []) if str(x).strip()]
    unmentioned_logos = [logo for logo in requested_logos if not _logo_is_mentioned(logo, transcript, tokens)]
    if unmentioned_logos:
        errors.append({"code": "HB_LOGO_UNMENTIONED", "detail": f"logos absent from spoken_transcript: {unmentioned_logos}"})

    text_fields = " ".join(str(beat.get(k) or "") for k in ("spoken_transcript", "title", "caption_text", "overlay_text"))
    has_arabic_rtl = bool(beat.get("has_arabic_rtl")) or bool(ARABIC_LETTER_RE.search(text_fields))
    has_text_overlay = bool(
        beat.get("has_text_overlay")
        or beat.get("renders_text")
        or beat.get("title")
        or beat.get("caption_text")
        or beat.get("overlay_text")
        or beat.get("captions")
        or beat.get("subtitles")
        or requested_logos
    )
    beat_kind = str(beat.get("beat_kind") or "default").strip().lower()
    assets_3d = [str(a).strip().lower() for a in (beat.get("assets_3d") or []) if str(a).strip()]
    preflight_hooks: list[str] = []

    has_splat = any(a.endswith(SPLAT_EXTS) for a in assets_3d)
    has_mesh = any(a.endswith(MESH_EXTS) for a in assets_3d)

    if has_splat:
        engine = "gsplat-turntable"
        preflight_hooks.append("design_qc.py splat-qc")
        notes.append("requires workstation_gpu_job.sh VRAM lease")
    elif beat_kind == "cad_cutaway":
        engine = "solidcraft-cadquery-manifold"
        preflight_hooks.append("design_qc.py mesh-glb-qc --profile cad_solid")
        notes.append("compile watertight .glb then capture via threejs-headless-framelock")
    elif has_mesh:
        engine = "threejs-headless-framelock"
        preflight_hooks.append("design_qc.py mesh-glb-qc --profile remotion_insert")
    elif beat_kind in MANIM_KINDS:
        engine = "remotion-4.0.550" if has_arabic_rtl else "manim-ce-headless"
        if has_arabic_rtl:
            notes.append("arabic_rtl_rerouted_from_manim_ce")
    elif aspect == "16:9" and beat_kind in MOTION_CANVAS_KINDS:
        engine = "remotion-4.0.550" if has_arabic_rtl else "motion-canvas-mc-launch"
        if has_arabic_rtl:
            notes.append("arabic_rtl_rerouted_from_motion_canvas")
    elif beat_kind in FFRAMES_KINDS:
        engine = "remotion-4.0.550" if has_text_overlay else "fframes-1.4.4"
        notes.append("text_bearing_layer_rerouted_from_fframes" if has_text_overlay else "zero_text_60fps_plate_only")
    else:
        engine = "remotion-4.0.550"

    assert engine in LOCKED_ENGINES

    dur_s = (end_frame - start_frame) / float(fps)
    max_s = _max_broll_s(channel)
    is_short_broll = aspect == "9:16" and beat_kind != "cad_cutaway" and (
        beat_kind.startswith(("broll", "gameplay"))
        or beat_kind in ("technical_broll", "screen_capture", "screen_demo")
        or has_mesh
        or has_splat
    )
    if is_short_broll and dur_s > max_s + 1e-9:
        max_frames = max(1, _floor_frame(max_s, fps))
        sub_beats = _split_range_frames(start_frame, end_frame, max_frames, fps)
        notes.append(f"auto_split_broll_exceeded_{max_s:.1f}s")
    else:
        sub_beats = [{
            "startFrame": start_frame,
            "endFrame": end_frame,
            "durationFrames": end_frame - start_frame,
            "startSec": round(start_frame / float(fps), 4),
            "endSec": round(end_frame / float(fps), 4),
            "layout": beat_kind,
        }]

    ok = not errors
    return {
        "schema": SCHEMA_VERSION,
        "ok": ok,
        "engine": engine if ok else None,
        "channel": channel,
        "aspect": aspect,
        "fps": fps,
        "startFrame": start_frame,
        "endFrame": end_frame,
        "durationFrames": end_frame - start_frame,
        "hasArabicRtl": has_arabic_rtl,
        "approvedLogos": requested_logos if ok else [],
        "preflightHooks": preflight_hooks if ok else [],
        "subBeats": sub_beats if ok else [],
        "notes": notes,
        "errors": errors,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut deterministic 7-engine shot router (route-beat/v1).")
    ap.add_argument("--beat-json", required=True, help="JSON string or path to a beat JSON file")
    args = ap.parse_args(argv)
    try:
        payload = _load_beat_arg(args.beat_json)
    except (OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"schema": SCHEMA_VERSION, "ok": False, "errors": [{"code": "HB_INPUT", "detail": str(exc)}]}), file=sys.stderr)
        return 2
    if not isinstance(payload, Mapping):
        print(json.dumps({"schema": SCHEMA_VERSION, "ok": False, "errors": [{"code": "HB_INPUT", "detail": "beat must be JSON object"}]}), file=sys.stderr)
        return 2
    res = route_beat(payload)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
