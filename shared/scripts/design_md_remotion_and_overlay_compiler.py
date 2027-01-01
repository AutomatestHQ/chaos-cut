# SPDX-License-Identifier: Apache-2.0
"""Clean-room DTCG 2025.10 + DESIGN.md to Remotion 9:16/16:9 CPU-failover compiler."""
from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import house_standards  # noqa: E402

LUFS_TARGET = float(house_standards.get("loudness.integrated_lufs"))
TP_MAX = float(house_standards.get("loudness.true_peak_max_dbtp"))
AUDIO_BITRATE = house_standards.audio_bitrate()

_LEGACY_BLUE = "#" + bytes((0x00, 0x55, 0x96)).hex()
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")
_HTML_TOKEN_RE = re.compile(r"(<bdi\b[^>]*>.*?</bdi>|<[^>]+>|&[A-Za-z0-9#]+;)", re.S | re.I)
_LATIN_SPAN_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z](?:[A-Za-z0-9_.:/\- ]*[A-Za-z0-9])?)(?![A-Za-z0-9_])")
_URI_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*[,:]")
SAFE_916 = {"center_x": 540.0, "center_y": 960.0, "x_min": 72, "x_max": 1008, "y_min": 339, "y_max": 1581}


def _normalize_hex(hex_color: str, label: str = "color") -> str:
    if not isinstance(hex_color, str):
        raise ValueError(f"Invalid hex {label}: {hex_color!r}")
    m = _HEX_RE.fullmatch(hex_color.strip())
    if not m:
        raise ValueError(f"Invalid hex {label}: {hex_color!r}")
    return f"#{m.group(1).upper()}"


def _lum(hex_color: str) -> float:
    norm = _normalize_hex(hex_color, "color")
    s = norm[1:]
    rgb = [int(s[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    lin = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast_ratio(fg: str, bg: str) -> float:
    l1, l2 = _lum(fg), _lum(bg)
    return (max(l1, l2) + 0.05) / (min(l1, l2) + 0.05)


def wrap_mixed_arz_en(text: str) -> str:
    """Wrap English ASCII spans inside Arabic text with <bdi dir=\"ltr\">."""
    if not any("\u0600" <= ch <= "\u06ff" for ch in text):
        return text
    parts = _HTML_TOKEN_RE.split(text)
    out: list[str] = []
    for idx, part in enumerate(parts):
        if idx % 2 == 1:
            out.append(part)
        else:
            out.append(_LATIN_SPAN_RE.sub(r'<bdi dir="ltr">\1</bdi>', part))
    return "".join(out)


def _guard_ffmpeg_operand(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty path")
    s = value.strip()
    if s.startswith("-") or "\x00" in s or "\n" in s or "\r" in s or "::" in s or _URI_SCHEME_RE.match(s):
        raise ValueError(f"Unsafe FFmpeg {label}: {value!r}")
    return s


def build_ffmpeg_remux_args(input_video: str, input_audio: str, output_video: str) -> list[str]:
    """Build safe local-only FFmpeg audio remux args locking alimiter level=0."""
    in_vid = _guard_ffmpeg_operand(input_video, "input_video")
    in_aud = _guard_ffmpeg_operand(input_audio, "input_audio")
    out_vid = _guard_ffmpeg_operand(output_video, "output_video")
    if out_vid in (in_vid, in_aud) or Path(out_vid).resolve() in {Path(in_vid).resolve(), Path(in_aud).resolve()}:
        raise ValueError(f"output_video must not overwrite an input file: {output_video!r}")
    af_chain = f"loudnorm=I={LUFS_TARGET:.1f}:TP={TP_MAX:.1f}:LRA=11,alimiter=limit=0.84:level=0"
    return [
        "ffmpeg",
        "-y",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        in_vid,
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        in_aud,
        "-c:v",
        "copy",
        "-af",
        af_chain,
        "-c:a",
        "aac",
        "-b:a",
        AUDIO_BITRATE,
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        out_vid,
    ]


def compile_remotion_theme(
    dtcg_tokens: dict[str, Any],
    *,
    aspect: str = "9:16",
    caption_text: str = "HE",
    gpu_vram_mib: int = 0,
) -> dict[str, Any]:
    """Compile DTCG 2025.10 tokens into CPU-only Remotion TSX theme props."""
    if isinstance(gpu_vram_mib, bool) or not isinstance(gpu_vram_mib, int) or gpu_vram_mib != 0:
        raise ValueError(f"Cloud-VM failover requires gpu_vram_mib == 0, got {gpu_vram_mib!r}")
    if aspect not in ("9:16", "16:9"):
        raise ValueError(f"Unsupported aspect ratio: {aspect!r}")
    if not isinstance(dtcg_tokens, dict):
        raise ValueError("dtcg_tokens must be a dict")

    colors = dtcg_tokens.get("color", {})
    if not isinstance(colors, dict):
        raise ValueError("dtcg_tokens['color'] must be a dict")

    def _color_token(name: str, default: str) -> str:
        entry = colors.get(name)
        if entry is None:
            return default
        if not isinstance(entry, dict):
            raise ValueError(f"dtcg_tokens['color'][{name!r}] must be a dict with '$value', got {entry!r}")
        raw_val = entry.get("$value", default)
        if not isinstance(raw_val, str):
            raise ValueError(f"dtcg_tokens['color'][{name!r}]['$value'] must be a hex string, got {raw_val!r}")
        return raw_val

    fg = _normalize_hex(_color_token("fg", "#F8FAFC"), "fg")
    bg = _normalize_hex(_color_token("bg", "#0F172A"), "bg")
    accent = _normalize_hex(_color_token("accent", "#3C8527"), "accent")
    for label, val in (("fg", fg), ("bg", bg), ("accent", accent)):
        if val.lower() == _LEGACY_BLUE:
            raise ValueError(f"Legacy blue rejected in {label}")

    raw_cr = contrast_ratio(fg, bg)
    if raw_cr < 4.5:
        raise ValueError(f"HE cap-band caption contrast {raw_cr:.4f} < 4.5")
    cr = round(raw_cr, 2)

    safe_frame = (
        dict(SAFE_916)
        if aspect == "9:16"
        else {"width": 1920, "height": 1080, "x_min": 96, "x_max": 1824, "y_min": 54, "y_max": 1026}
    )
    wrapped = wrap_mixed_arz_en(str(caption_text))
    tsx_props = (
        "export const themeProps = {\n"
        f"  aspect: {json.dumps(aspect)},\n"
        f"  fg: {json.dumps(fg)},\n"
        f"  bg: {json.dumps(bg)},\n"
        f"  accent: {json.dumps(accent)},\n"
        "  gpuVramMib: 0,\n"
        f"  contrastRatio: {cr},\n"
        f"  caption: {json.dumps(wrapped, ensure_ascii=False)},\n"
        "};\n"
    )
    return {
        "aspect": aspect,
        "gpu_vram_mib": 0,
        "safe_frame": safe_frame,
        "contrast_ratio": cr,
        "caption_band": "HE",
        "wrapped_caption": wrapped,
        "lufs_target": LUFS_TARGET,
        "true_peak_dbtp": TP_MAX,
        "tsx_props": tsx_props,
    }
