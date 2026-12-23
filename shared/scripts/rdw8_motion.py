#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Clean-room Wave-8 Motion & Transition utilities (#20, 0 copied upstream lines).

Includes:
- Virtual-clock motion comparator (<= 0.08s timing error, <= 2% pixel mismatch,
  two-pass separable box-blur particle mode, hard max-5 round cap).
- floor(frame/fps) rounding helper & 80%/90% safe-box lint.
- Declarative punch/ratchet/kenburns zoom-map evaluator (max-envelope overlap blend,
  <= 1.35x 1080p cap).
- Sub-pixel float-box Pillow LANCZOS slow ramp renderer (banning integer zoompan jitter).
- One-moving-stream-per-band lane collision guard + <= 0.1s max early word-onset rule.
- MIT-only straight-alpha vec4 transition(vec2 uv) GLSL/WGSL transition loader with
  explicit default-uniform population.
"""
from __future__ import annotations

import math
import re
from typing import Any, Mapping, Sequence

import numpy as np
from PIL import Image

MAX_CONVERGENCE_ROUNDS = 5
MAX_TIMING_ERR_S = 0.08
MAX_PIXEL_MISMATCH_FRAC = 0.02
MAX_1080P_ZOOM = 1.35
MAX_EARLY_WORD_ONSET_S = 0.10


def floor_frame_time(frame: int, fps: float = 30.0) -> float:
    """Deterministic floor(frame / fps) millisecond-precision timestamp (#20)."""
    if fps <= 0:
        raise ValueError(f"fps must be positive, got {fps}")
    return math.floor((frame / float(fps)) * 1000.0) / 1000.0


def lint_safe_boxes(
    boxes: Sequence[Mapping[str, Any]],
    width: int,
    height: int,
    *,
    action_safe_frac: float = 0.90,
    title_safe_frac: float = 0.80,
) -> dict[str, Any]:
    """Validate 80% title-safe and 90% action-safe bounding boxes (#20)."""
    violations: list[dict[str, Any]] = []
    for idx, item in enumerate(boxes):
        b = item.get("box") or item.get("bbox")
        if not b or len(b) != 4:
            continue
        x0, y0, x1, y1 = (float(v) for v in b)
        kind = str(item.get("kind") or "title").lower()
        frac = title_safe_frac if kind == "title" else action_safe_frac
        mx = width * (1.0 - frac) / 2.0
        my = height * (1.0 - frac) / 2.0
        if x0 < mx or y0 < my or x1 > width - mx or y1 > height - my:
            violations.append({"index": idx, "kind": kind, "box": [x0, y0, x1, y1], "safe_frac": frac})
    return {"ok": not violations, "violations": violations}


def _two_pass_box_blur(img: np.ndarray, radius: int = 2) -> np.ndarray:
    """Separable 2-pass horizontal+vertical mean filter for particle-tolerant motion diffing."""
    if radius <= 0:
        return img.astype(np.float32)
    arr = img.astype(np.float32)
    k = 2 * radius + 1
    # Horizontal pass via cumulative sum
    pad_x = np.pad(arr, ((0, 0), (radius, radius)), mode="edge")
    cs_x = np.cumsum(np.pad(pad_x, ((0, 0), (1, 0)), mode="constant"), axis=1)
    h_blur = (cs_x[:, k:] - cs_x[:, :-k]) / float(k)
    # Vertical pass via cumulative sum
    pad_y = np.pad(h_blur, ((radius, radius), (0, 0)), mode="edge")
    cs_y = np.cumsum(np.pad(pad_y, ((1, 0), (0, 0)), mode="constant"), axis=0)
    return (cs_y[k:, :] - cs_y[:-k, :]) / float(k)


def compare_virtual_clock_motion(
    rendered: np.ndarray,
    reference: np.ndarray,
    *,
    rendered_t_s: float,
    reference_t_s: float,
    round_index: int = 1,
    particle_mode: bool = False,
    pixel_tol: float = 8.0,
) -> dict[str, Any]:
    """Compare virtual-clock frame against reference (<= 0.08s, <= 2% pixel mismatch, max 5 rounds)."""
    if round_index < 1 or round_index > MAX_CONVERGENCE_ROUNDS:
        return {
            "ok": False,
            "reason": f"round_index {round_index} exceeds max {MAX_CONVERGENCE_ROUNDS} rounds",
            "round_index": round_index,
        }
    r_arr = np.asarray(rendered, dtype=np.float32)
    ref_arr = np.asarray(reference, dtype=np.float32)
    if r_arr.shape != ref_arr.shape:
        return {"ok": False, "reason": f"shape mismatch {r_arr.shape} != {ref_arr.shape}", "round_index": round_index}
    if r_arr.ndim == 3:
        r_gray = 0.2126 * r_arr[..., 0] + 0.7152 * r_arr[..., 1] + 0.0722 * r_arr[..., 2]
        ref_gray = 0.2126 * ref_arr[..., 0] + 0.7152 * ref_arr[..., 1] + 0.0722 * ref_arr[..., 2]
    else:
        r_gray, ref_gray = r_arr, ref_arr
    if particle_mode:
        r_gray = _two_pass_box_blur(r_gray, radius=2)
        ref_gray = _two_pass_box_blur(ref_gray, radius=2)

    timing_err = abs(float(rendered_t_s) - float(reference_t_s))
    mismatch_frac = float(np.mean(np.abs(r_gray - ref_gray) > pixel_tol))
    ok = timing_err <= MAX_TIMING_ERR_S and mismatch_frac <= MAX_PIXEL_MISMATCH_FRAC
    return {
        "ok": ok,
        "round_index": round_index,
        "timing_err_s": round(timing_err, 5),
        "pixel_mismatch_frac": round(mismatch_frac, 6),
        "particle_mode": particle_mode,
    }


def evaluate_zoom_map(
    t_s: float,
    events: Sequence[Mapping[str, Any]],
    *,
    max_zoom: float = MAX_1080P_ZOOM,
) -> float:
    """Evaluate declarative punch/ratchet/kenburns zoom events via max-envelope overlap blend (<= 1.35x cap)."""
    scale = 1.0
    for ev in events:
        t0 = float(ev["start_s"])
        t1 = float(ev["end_s"])
        if t_s < t0 or t_s > t1 or t1 <= t0:
            continue
        kind = str(ev.get("kind") or "kenburns").lower()
        target = min(float(ev.get("zoom", 1.15)), float(max_zoom))
        u = (t_s - t0) / (t1 - t0)
        if kind == "punch":
            # Fast attack, smooth settle
            cur = 1.0 + (target - 1.0) * math.sin(min(1.0, u) * math.pi)
        elif kind == "ratchet":
            # Monotonic stepped hold
            step = math.floor(u * 4.0) / 4.0
            cur = 1.0 + (target - 1.0) * step
        elif kind == "kenburns":
            # Smooth linear ramp
            cur = 1.0 + (target - 1.0) * u
        else:
            raise ValueError(f"Unsupported zoom kind: {kind!r}")
        scale = max(scale, cur)
    return min(scale, float(max_zoom))


def subpixel_lanczos_crop(
    image: Image.Image,
    zoom: float,
    *,
    center_x_frac: float = 0.5,
    center_y_frac: float = 0.5,
) -> Image.Image:
    """Sub-pixel float-box Pillow LANCZOS slow ramp avoiding integer zoompan jitter (#20)."""
    z = max(1.0, min(float(zoom), MAX_1080P_ZOOM))
    w, h = image.size
    crop_w = w / z
    crop_h = h / z
    cx = max(crop_w / 2.0, min(w - crop_w / 2.0, center_x_frac * w))
    cy = max(crop_h / 2.0, min(h - crop_h / 2.0, center_y_frac * h))
    box = (cx - crop_w / 2.0, cy - crop_h / 2.0, cx + crop_w / 2.0, cy + crop_h / 2.0)
    return image.resize((w, h), resample=Image.Resampling.LANCZOS, box=box)


def check_lane_collisions_and_onset(
    streams: Sequence[Mapping[str, Any]],
    *,
    max_early_onset_s: float = MAX_EARLY_WORD_ONSET_S,
) -> dict[str, Any]:
    """Enforce one moving stream per band and <= 0.1s max early word-onset lead (#20)."""
    collisions: list[dict[str, Any]] = []
    onset_violations: list[dict[str, Any]] = []

    by_band: dict[str, list[Mapping[str, Any]]] = {}
    for idx, s in enumerate(streams):
        band = str(s.get("band") or "main")
        if s.get("moving", True):
            by_band.setdefault(band, []).append({**s, "_idx": idx})
        if "word_onset_s" in s and "visual_start_s" in s:
            lead = float(s["word_onset_s"]) - float(s["visual_start_s"])
            if lead > max_early_onset_s + 1e-9:
                onset_violations.append({"index": idx, "lead_s": round(lead, 4), "limit_s": max_early_onset_s})

    for band, items in by_band.items():
        ordered = sorted(items, key=lambda x: (float(x["start_s"]), float(x["end_s"])))
        for a, b in zip(ordered, ordered[1:]):
            if float(b["start_s"]) < float(a["end_s"]) - 1e-6:
                collisions.append({"band": band, "a": a["_idx"], "b": b["_idx"]})

    return {"ok": not collisions and not onset_violations, "collisions": collisions, "onset_violations": onset_violations}


_UNIFORM_RE = re.compile(
    r"^\s*uniform\s+(float|int|bool|vec2|vec3|vec4)\s+([A-Za-z_]\w*)\s*;\s*(?://\s*=\s*([^\n]+))?",
    re.M,
)


def parse_mit_transition_shader(source: str, *, spdx_license: str) -> dict[str, Any]:
    """Validate MIT-only straight-alpha `vec4 transition(vec2 uv)` shader and populate default uniforms (#20)."""
    if spdx_license.strip().upper() != "MIT":
        raise PermissionError(f"Transition shader rejected: only MIT shaders allowed (got {spdx_license!r})")
    if "vec4 transition(vec2" not in source and "vec4 transition (vec2" not in source:
        raise ValueError("Transition shader missing required `vec4 transition(vec2 uv)` entrypoint")
    uniforms: dict[str, Any] = {}
    defaults_by_type = {"float": 0.0, "int": 0, "bool": False, "vec2": [0.0, 0.0], "vec3": [0.0, 0.0, 0.0], "vec4": [0.0, 0.0, 0.0, 1.0]}
    for m in _UNIFORM_RE.finditer(source):
        utype, uname, raw_def = m.group(1), m.group(2), (m.group(3) or "").strip()
        if raw_def:
            if utype == "float":
                val: Any = float(raw_def)
            elif utype == "int":
                val = int(raw_def)
            elif utype == "bool":
                val = raw_def.lower() == "true"
            else:
                val = [float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", raw_def)] or defaults_by_type[utype]
        else:
            val = defaults_by_type[utype]
        uniforms[uname] = {"type": utype, "default": val}
    return {"ok": True, "spdx": "MIT", "alpha_mode": "straight", "uniforms": uniforms}
