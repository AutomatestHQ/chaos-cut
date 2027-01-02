#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""ChaosCut 4-Frame Sliding-Ring CPU Pre-Render QA Linter, Ns BeatGrid & Plate Adapter."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
import hashlib
import importlib.util
import json
import math
from pathlib import Path

try:
    import house_standards
except ImportError:
    _hs_path = Path(__file__).resolve().with_name("house_standards.py")
    _hs_spec = importlib.util.spec_from_file_location("house_standards", _hs_path)
    if _hs_spec is None or _hs_spec.loader is None:
        raise ImportError(f"Unable to load house_standards from {_hs_path}")
    house_standards = importlib.util.module_from_spec(_hs_spec)
    _hs_spec.loader.exec_module(house_standards)

SAFE_W = 1080.0
SAFE_H = 1920.0
SAFE_LEFT = 72.0
SAFE_RIGHT = 1008.0
SAFE_TOP = 180.0
SAFE_BOTTOM = 1500.0
TELEPORT_PT = 300.0
SNAP_SPEED_PT_S = 2800.0
ALIMITER_LIMIT_LINEAR = 0.794328


@dataclass(frozen=True)
class LayerBox:
    key: str
    x: float
    y: float
    w: float
    h: float
    opacity: float = 1.0
    contrast_ratio: float = 7.0
    font_pt: float = 28.0
    motion_blur_px: float = 0.0
    allow_overlap: bool = False


def boxes_overlap(a: LayerBox, b: LayerBox, pad: float = 0.0) -> bool:
    return not (
        a.x + a.w + pad <= b.x
        or b.x + b.w + pad <= a.x
        or a.y + a.h + pad <= b.y
        or b.y + b.h + pad <= a.y
    )


class FourFramePreRenderLinter:
    """Zero-GPU millisecond CPU pre-render QA ring buffer (4-frame temporal window)."""

    def __init__(self, fps: float = 30.0, max_vram_mib: int | None = None) -> None:
        if not math.isfinite(fps) or fps <= 0.0:
            raise ValueError("fps must be finite and > 0")
        resolved_vram = int(house_standards.vram_limits()["guard_mib"]) if max_vram_mib is None else max_vram_mib
        if resolved_vram < 0:
            raise ValueError("max_vram_mib must be >= 0")
        self.fps = fps
        self.max_vram_mib = resolved_vram
        self.ring: deque[dict[str, LayerBox]] = deque(maxlen=4)

    def inspect_frame(self, frame_idx: int, layers: Sequence[LayerBox], *, vram_mib: int = 0) -> list[str]:
        findings: list[str] = []
        seen: set[str] = set()
        curr: dict[str, LayerBox] = {}
        if vram_mib > self.max_vram_mib:
            findings.append(f"f{frame_idx}:GpuCapExceeded:{vram_mib}>{self.max_vram_mib}")
        for box in layers:
            if not all(
                math.isfinite(v)
                for v in (box.x, box.y, box.w, box.h, box.opacity, box.contrast_ratio, box.font_pt, box.motion_blur_px)
            ):
                findings.append(f"f{frame_idx}:NonFinite:{box.key}")
                continue
            if box.key in seen:
                findings.append(f"f{frame_idx}:Duplicate:{box.key}")
                continue
            seen.add(box.key)
            if box.w <= 0.0 or box.h <= 0.0:
                findings.append(f"f{frame_idx}:ZeroSizeDraw:{box.key}")
            if box.x < 0.0 or box.y < 0.0 or box.x + box.w > SAFE_W or box.y + box.h > SAFE_H:
                findings.append(f"f{frame_idx}:Outside:{box.key}")
            elif box.x < SAFE_LEFT or box.x + box.w > SAFE_RIGHT or box.y < SAFE_TOP or box.y + box.h > SAFE_BOTTOM:
                findings.append(f"f{frame_idx}:Cut:{box.key}")
            min_c = 3.0 if box.font_pt >= 24.0 else 4.5
            if box.contrast_ratio < min_c:
                findings.append(f"f{frame_idx}:ContrastLow:{box.key}")
            curr[box.key] = box

        items = list(curr.values())
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                if not items[i].allow_overlap and not items[j].allow_overlap:
                    if boxes_overlap(items[i], items[j]):
                        findings.append(f"f{frame_idx}:Overlap:{items[i].key}+{items[j].key}")
                    elif boxes_overlap(items[i], items[j], pad=4.0):
                        findings.append(f"f{frame_idx}:Crowded:{items[i].key}+{items[j].key}")

        if self.ring:
            prev = self.ring[-1]
            for k, box in curr.items():
                if k in prev:
                    p = prev[k]
                    dist = math.hypot(
                        (box.x + box.w * 0.5) - (p.x + p.w * 0.5),
                        (box.y + box.h * 0.5) - (p.y + p.h * 0.5),
                    )
                    speed = dist * self.fps
                    if dist >= TELEPORT_PT:
                        findings.append(f"f{frame_idx}:Teleport:{k}")
                    elif speed >= SNAP_SPEED_PT_S:
                        findings.append(f"f{frame_idx}:Snap:{k}")
                    if dist > 48.0 and box.motion_blur_px <= 0.0:
                        findings.append(f"f{frame_idx}:BlurStrobeRisk:{k}")
                elif box.opacity > 0.85:
                    findings.append(f"f{frame_idx}:PopIn:{k}")

        if len(self.ring) >= 2:
            p2 = self.ring[-2]
            p1 = self.ring[-1]
            for k, box in curr.items():
                if k in p1 and k in p2:
                    dx1 = p1[k].x - p2[k].x
                    dx2 = box.x - p1[k].x
                    if dx1 * dx2 < 0.0 and 0.5 <= abs(dx1) <= 3.0 and 0.5 <= abs(dx2) <= 3.0:
                        findings.append(f"f{frame_idx}:Jiggle:{k}")

        self.ring.append(curr)
        return sorted(findings)


def smoothstep_duck_gain_db(
    speech_rms_dbfs: float,
    *,
    threshold_dbfs: float = -32.0,
    knee_db: float = 9.0,
    max_duck_db: float = -4.5,
) -> float:
    if not all(math.isfinite(v) for v in (speech_rms_dbfs, threshold_dbfs, knee_db, max_duck_db)) or knee_db <= 0.0:
        raise ValueError("smoothstep_duck_gain_db inputs must be finite and knee_db > 0")
    if speech_rms_dbfs <= threshold_dbfs - 0.5 * knee_db:
        return 0.0
    if speech_rms_dbfs >= threshold_dbfs + 0.5 * knee_db:
        return max_duck_db
    t = (speech_rms_dbfs - (threshold_dbfs - 0.5 * knee_db)) / knee_db
    s = t * t * (3.0 - 2.0 * t)
    return max_duck_db * s


def compute_still_preview_digest(scene_id: str, frame_number: int, params: Mapping[str, object]) -> str:
    canonical = json.dumps(
        {"scene": scene_id, "at": f"f{frame_number}", "params": dict(sorted(params.items()))},
        separators=(",", ":"),
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_sandboxed_bloodshot_plate_plan(
    binary_path: str,
    out_png: str,
    *,
    frame_number: int,
    params: Mapping[str, str],
    has_moving_instances: bool = False,
    hybrid_nvidia_laptop: bool = True,
) -> dict[str, object]:
    if frame_number < 0:
        raise ValueError("frame_number must be >= 0")
    trace_backend = "cpu" if has_moving_instances else "vulkan"
    env = {"BLOODSHOT_TRACE": trace_backend, "BLOODSHOT_DENOISE": "off"}
    if trace_backend == "vulkan" and hybrid_nvidia_laptop:
        env["VK_LOADER_DRIVERS_SELECT"] = "*nvidia*"
    argv = [binary_path, "--still", out_png, "--at", f"f{frame_number}"]
    for k, v in sorted(params.items()):
        argv.extend(["--set", f"{k}={v}"])
    ffmpeg_import_argv = [
        "ffmpeg",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        out_png,
        "-af",
        f"alimiter=limit={ALIMITER_LIMIT_LINEAR}:level=0",
    ]
    return {"env": env, "render_argv": argv, "ffmpeg_import_prefix": ffmpeg_import_argv}
