# SPDX-License-Identifier: MIT
"""Wave CMG-CUT-E1: CPU-only Cloud-VM failover Remotion TSX & FFmpeg filtergraph compiler."""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import json
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

from _cut3_hardening import (  # noqa: E402
    load_house_loudness_defaults,
    require_finite_number,
    require_hex_color,
    require_str,
    require_strict_int,
    strip_cf_format_chars,
    validate_ffmpeg_protocol_whitelist,
)

_HOUSE_LOUDNESS = load_house_loudness_defaults()

MAX_CARTRIDGE_BYTES = 1_048_576
TARGET_LUFS: float = _HOUSE_LOUDNESS["integrated_lufs"]
MAX_TRUE_PEAK_DBTP: float = _HOUSE_LOUDNESS["true_peak_max_dbtp"]
ALIMITER_LIMIT_LINEAR: float = _HOUSE_LOUDNESS["alimiter_limit_linear_2dbtp"]
ALIMITER_AUTO_LEVEL: int = 1 if _HOUSE_LOUDNESS["alimiter_auto_level"] else 0
AUDIO_SAMPLE_RATE_HZ: int = _HOUSE_LOUDNESS["audio_sample_rate_hz"]
CALIBER_V21_PALETTE: frozenset[str] = frozenset(
    {"#0F172A", "#1E293B", "#C4162A", "#F8FAFC", "#4ADE32", "#FFFFFF"}
)
FORBIDDEN_LEGACY_HEX = "#" + bytes((0x00, 0x55, 0x96)).hex().upper()
_JS_IDENT_RE = re.compile(r"\A[A-Za-z_][A-Za-z0-9_]*\Z")
_URI_SCHEME_RE = re.compile(r"\A[A-Za-z][A-Za-z0-9+.-]*[,:]")
_CTRL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")


def verify_cartridge_nofollow(path: str) -> int:
    """Verify cartridge path is a regular file under the 1 MiB cap without following symlinks."""
    checked = require_str(path, "path", non_empty=True, max_len=4096)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    fd = os.open(checked, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("Not a regular file")
        if st.st_size >= MAX_CARTRIDGE_BYTES:
            raise ValueError("Cartridge exceeds 1 MiB cap")
        return st.st_size
    finally:
        os.close(fd)


def validate_caliber_hex(color: str) -> str:
    """Validate a strict #RRGGBB Caliber v2.1 palette hex color."""
    norm = require_hex_color(color, "color").upper()
    if norm == FORBIDDEN_LEGACY_HEX:
        raise ValueError("Legacy blue hex is forbidden")
    if norm not in CALIBER_V21_PALETTE:
        raise ValueError(f"Non-Caliber v2.1 color: {color}")
    return norm


def _guard_ffmpeg_operand(value: Any, name: str) -> str:
    raw = require_str(value, name, non_empty=True, max_len=4096)
    s = raw.strip()
    if s.startswith("-") or "\n" in s or "\r" in s or "::" in s or _URI_SCHEME_RE.match(s):
        raise ValueError(f"Unsafe FFmpeg {name}: {value!r}")
    return s


def emit_remotion_scene_props(
    scene_id: str,
    fps: int,
    duration_frames: int,
    bg_hex: str = "#0F172A",
    accent_hex: str = "#C4162A",
    gpu_vram_mib: int = 0,
) -> str:
    """CPU-only CFG-constrained Remotion TSX scene-prop export emitter."""
    sid = require_str(scene_id, "scene_id", non_empty=True, max_len=128)
    if _JS_IDENT_RE.fullmatch(sid) is None:
        raise ValueError(f"Invalid JS identifier for scene_id: {scene_id!r}")
    fps_val = require_strict_int(fps, "fps")
    dur_val = require_strict_int(duration_frames, "duration_frames", min_value=1, max_value=10_000_000)
    vram_val = require_strict_int(gpu_vram_mib, "gpu_vram_mib", min_value=0)
    if vram_val != 0:
        raise ValueError("Cloud-VM failover requires 0 MiB GPU VRAM")
    if fps_val not in (24, 30, 60):
        raise ValueError("Invalid timeline timing")
    bg = validate_caliber_hex(bg_hex)
    ac = validate_caliber_hex(accent_hex)
    return (
        f"export const {sid}Props = {{\n"
        f'  sceneId: "{sid}",\n'
        f"  fps: {fps_val},\n"
        f"  durationInFrames: {dur_val},\n"
        f'  bgHex: "{bg}",\n'
        f'  accentHex: "{ac}",\n'
        f"  cpuOnlyFailover: true,\n"
        f"}} as const;\n"
    )


def build_ffmpeg_filtergraph_cmd(
    input_path: str,
    output_path: str,
    lufs: float | None = None,
    true_peak: float | None = None,
) -> list[str]:
    """Build safe local-only draft/preview Cloud-VM failover FFmpeg command from house-standards.

    Note: Uses single-pass loudnorm for draft/preview failover only; final production masters
    must run 2-pass linear normalization via skills/loudness-mastering/scripts/master_linear.sh.
    """
    in_path = _guard_ffmpeg_operand(input_path, "input_path")
    out_path = _guard_ffmpeg_operand(output_path, "output_path")
    if in_path == out_path or Path(in_path).resolve() == Path(out_path).resolve():
        raise ValueError("output_path must not overwrite input_path")
    lufs_val = (
        TARGET_LUFS
        if lufs is None
        else require_finite_number(lufs, "lufs", min_value=-70.0, max_value=-5.0)
    )
    tp_val = (
        MAX_TRUE_PEAK_DBTP
        if true_peak is None
        else require_finite_number(true_peak, "true_peak", min_value=-30.0, max_value=0.0)
    )
    if tp_val > MAX_TRUE_PEAK_DBTP:
        raise ValueError(f"True peak {tp_val} exceeds {MAX_TRUE_PEAK_DBTP} dBTP")
    af = (
        f"loudnorm=I={lufs_val:.1f}:TP={tp_val:.1f}:LRA=11,"
        f"alimiter=limit={ALIMITER_LIMIT_LINEAR}:level={ALIMITER_AUTO_LEVEL}"
    )
    cmd = [
        "ffmpeg",
        "-y",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        in_path,
        "-ar",
        str(AUDIO_SAMPLE_RATE_HZ),
        "-af",
        af,
        "-c:v",
        "copy",
        out_path,
    ]
    return validate_ffmpeg_protocol_whitelist(cmd)


def build_sfx_manifest(events: Sequence[dict[str, object]]) -> str:
    """Emit ce-sfx-manifest/v1 JSON with deterministic ordering."""
    if isinstance(events, (str, bytes, bytearray)) or not isinstance(events, Sequence):
        raise ValueError("events must be a sequence, not a raw str/bytes")
    cleaned: list[dict[str, Any]] = []
    for idx, event in enumerate(events):
        if not isinstance(event, Mapping):
            raise ValueError(f"events[{idx}] must be a mapping")
        if "frame" not in event or "cue" not in event:
            raise ValueError(f"events[{idx}] missing required frame or cue")
        frame = require_strict_int(event["frame"], f"events[{idx}].frame", min_value=0)
        raw_cue = require_str(event["cue"], f"events[{idx}].cue", non_empty=True, max_len=128)
        if _CTRL_CHAR_RE.search(raw_cue) or strip_cf_format_chars(raw_cue) != raw_cue:
            raise ValueError(f"events[{idx}].cue contains forbidden control or Cf characters")
        cue = raw_cue.strip()
        if not cue:
            raise ValueError(f"events[{idx}].cue must be non-empty")
        gain_db = require_finite_number(event.get("gainDb", -6.0), f"events[{idx}].gainDb")
        cleaned.append({"frame": frame, "cue": cue, "gainDb": gain_db})
    cleaned.sort(key=lambda item: (item["frame"], item["cue"]))
    return json.dumps({"schema": "ce-sfx-manifest/v1", "events": cleaned}, indent=2)
