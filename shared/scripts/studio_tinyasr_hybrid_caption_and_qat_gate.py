#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Studio TinyASR artifact allowlist, PyAV-free FFmpeg, caption merge, and QAT gate."""

from __future__ import annotations

import math
import pathlib
import re
from typing import Any

PINNED_TINYASR_ARTIFACTS: dict[str, str] = {
    "ar.tzf.gz": "ab77dcb6a17fd2b4b0d0ecf1534f6b1147ab28dbabcd6e5a4c4340bdd5eeb4e3",
    "en-es-it-pt.tzf.gz": "7f2dcfcf16abd076769291aff538afa48ae08697c1ec69b90c7b9896f28b2e20",
    "en-ru-uk.tzf.gz": "5215d4e6c90b9c119f1267862d83833ba5b6ea9c28c5df4ebefe4265e26f2f53",
    "tinylid.bin.gz": "40237963d6012b31ac8a62a3efe887f0a1a1a07ed6dd99bf0b3e48b739029876",
    "tinypar.tpar.gz": "cc84c450dd4e4fd84932e09f1e4154cced22ce2026a2e949d26ceeca072a4d50",
}

_BLOCKED_RAW_EXTENSIONS = (".bin", ".pkl", ".pickle", ".pt", ".pth")
_ALLOWED_WEIGHT_ORIGINS = frozenset({"original", "dequantized"})
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_URI_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_FFMPEG_PROTOCOL_RE = re.compile(
    r"^(?:http|https|pipe|tcp|udp|rtmp|rtmps|rtsp|rtsps|rtp|ftp|ftps|sftp|sctp|"
    r"concat|concatf|subfile|crypto|data|fd|file|gopher|tls|ssl|hls|mmsh|mmst|"
    r"srt|smb|async|cache|ipfs|ipns|tee|unix):",
    re.IGNORECASE,
)
_HEX_COLOR_RE = re.compile(r"^#?([0-9a-fA-F]{6})$")
_LEGACY_BLUE_RGB = (0x00, 0x55, 0x96)

SHORTS_STAGE_CENTER = (540.0, 960.0)
SHORTS_CAPTION_X_MIN = 72.0
SHORTS_CAPTION_X_MAX = 772.0
REQUIRED_QAT_STEPS = 1500
MIN_SOUP_CHECKPOINTS = 3
MAX_SOUP_CHECKPOINTS = 5


def _parse_hex_rgb(hex_color: Any) -> tuple[int, int, int] | None:
    if not isinstance(hex_color, str):
        return None
    match = _HEX_COLOR_RE.fullmatch(hex_color.strip())
    if not match:
        return None
    raw = match.group(1)
    return (int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16))


def _is_finite_number(value: Any) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(float(value))


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _parse_interval(item: dict[str, Any]) -> tuple[float, float]:
    raw_start = item["start"]
    raw_end = item["end"]
    if not (_is_finite_number(raw_start) and _is_finite_number(raw_end)):
        raise ValueError("INVALID_TIMESTAMP")
    start = float(raw_start)
    end = float(raw_end)
    if end < start:
        raise ValueError("INVERTED_TIMESTAMP_INTERVAL")
    return start, end


def verify_tinyasr_artifact_allowlist(
    filename: str,
    runtime_sha256: str,
    weight_origin: str = "original",
    partial_init_enabled: bool = False,
) -> dict[str, Any]:
    """Verify pinned TinyASR artifact hashes and dequantized partial-init rules."""
    if not isinstance(filename, str) or not filename.strip() or _CONTROL_CHAR_RE.search(filename):
        return {
            "allowed": False,
            "reason_code": "UNPINNED_ARTIFACT_BLOCKED",
            "filename": filename if isinstance(filename, str) else "",
        }

    normalized = filename.replace("\\", "/")
    if normalized.endswith("/") or ".." in normalized.split("/"):
        return {
            "allowed": False,
            "reason_code": "UNPINNED_ARTIFACT_BLOCKED",
            "filename": filename,
        }

    basename = pathlib.PurePosixPath(normalized).name
    lower_name = basename.lower()
    if not basename or basename == ".":
        return {
            "allowed": False,
            "reason_code": "UNPINNED_ARTIFACT_BLOCKED",
            "filename": filename,
        }

    if lower_name.endswith(_BLOCKED_RAW_EXTENSIONS):
        return {
            "allowed": False,
            "reason_code": "RAW_PICKLE_EXTENSION_BLOCKED",
            "filename": basename,
        }

    expected_sha = PINNED_TINYASR_ARTIFACTS.get(lower_name)
    if expected_sha is None:
        return {
            "allowed": False,
            "reason_code": "UNPINNED_ARTIFACT_BLOCKED",
            "filename": basename,
        }

    if not isinstance(runtime_sha256, str) or _CONTROL_CHAR_RE.search(runtime_sha256):
        return {
            "allowed": False,
            "reason_code": "SHA256_MISMATCH_BLOCKED",
            "filename": basename,
            "expected_sha256": expected_sha,
            "runtime_sha256": "",
        }

    cleaned_sha = runtime_sha256.strip().lower()
    if cleaned_sha != expected_sha:
        return {
            "allowed": False,
            "reason_code": "SHA256_MISMATCH_BLOCKED",
            "filename": basename,
            "expected_sha256": expected_sha,
            "runtime_sha256": cleaned_sha,
        }

    if not isinstance(weight_origin, str) or weight_origin not in _ALLOWED_WEIGHT_ORIGINS:
        return {
            "allowed": False,
            "reason_code": "INVALID_WEIGHT_ORIGIN",
            "filename": basename,
            "weight_origin": weight_origin,
        }

    if not isinstance(partial_init_enabled, bool):
        return {
            "allowed": False,
            "reason_code": "INVALID_PARTIAL_INIT_FLAG",
            "filename": basename,
            "weight_origin": weight_origin,
        }

    if weight_origin == "dequantized" and not partial_init_enabled:
        return {
            "allowed": False,
            "reason_code": "DEQUANTIZED_PARTIAL_INIT_REQUIRED",
            "filename": basename,
            "weight_origin": weight_origin,
        }

    return {
        "allowed": True,
        "reason_code": "ARTIFACT_VERIFIED",
        "filename": basename,
        "sha256": expected_sha,
        "weight_origin": weight_origin,
        "partial_init_enabled": partial_init_enabled,
    }


def build_pyav_free_16khz_padded_ffmpeg_argv(
    input_media_path: str, dereverb_stem_verified: bool
) -> list[str]:
    """Build local-only FFmpeg argv decoding 16 kHz mono f32le PCM with 0.85s pad."""
    if not isinstance(input_media_path, str) or _CONTROL_CHAR_RE.search(input_media_path):
        raise ValueError("REMOTE_MEDIA_URL_BLOCKED")

    path_str = input_media_path.strip()
    if (
        not path_str
        or path_str.startswith("-")
        or _URI_SCHEME_RE.match(path_str)
        or _FFMPEG_PROTOCOL_RE.match(path_str)
    ):
        raise ValueError("REMOTE_MEDIA_URL_BLOCKED")

    if dereverb_stem_verified is not True:
        raise ValueError("UPSTREAM_DEREVERB_REQUIRED")

    return [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-i",
        path_str,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-af",
        "apad=pad_dur=0.85",
        "-f",
        "f32le",
        "-",
    ]


def _canonicalize_token_text(text: str, lowered_map: dict[str, str]) -> str:
    return lowered_map.get(text.lower(), text)


def reconcile_code_switched_caption_spans(
    tinyasr_tokens: list[dict[str, Any]],
    whisper_en_spans: list[dict[str, Any]],
    glossary_map: dict[str, str],
) -> list[dict[str, Any]]:
    """Reconcile Stage-0 TinyASR tokens with overlapping Whisper EN spans and glossary."""
    lowered_map = {k.lower(): v for k, v in glossary_map.items()}
    parsed_spans: list[tuple[float, float, dict[str, Any]]] = [
        (*_parse_interval(span), span) for span in whisper_en_spans
    ]

    reconciled: list[dict[str, Any]] = []
    used_spans: set[int] = set()

    for token in tinyasr_tokens:
        t_start, t_end = _parse_interval(token)
        matched_idx: int | None = None

        for idx, (s_start, s_end, _span) in enumerate(parsed_spans):
            if s_start < t_end and s_end > t_start:
                matched_idx = idx
                break

        if matched_idx is not None:
            if matched_idx in used_spans:
                continue
            used_spans.add(matched_idx)
            s_start, s_end, span = parsed_spans[matched_idx]
            reconciled.append(
                {
                    "text": _canonicalize_token_text(str(span["text"]), lowered_map),
                    "start": s_start,
                    "end": s_end,
                    "source": "whisper_en_span",
                }
            )
        else:
            reconciled.append(
                {
                    "text": _canonicalize_token_text(str(token["text"]), lowered_map),
                    "start": t_start,
                    "end": t_end,
                    "source": "tinyasr_stage0",
                }
            )

    reconciled.sort(key=lambda item: (item["start"], item["end"]))
    return reconciled


def validate_shorts_caption_stage_and_qat_recipe(
    x_left: float,
    x_right: float,
    hex_color: str,
    soup_checkpoints: int,
    qat_steps: int,
) -> dict[str, Any]:
    """Validate 9:16 caption safe box, color hygiene, and QAT soup recipe."""
    rgb = _parse_hex_rgb(hex_color)
    if rgb is None:
        return {"valid": False, "reason_code": "INVALID_HEX_COLOR"}

    if rgb == _LEGACY_BLUE_RGB:
        return {"valid": False, "reason_code": "LEGACY_BLUE_BLOCKED"}

    if not (_is_finite_number(x_left) and _is_finite_number(x_right)) or not (
        SHORTS_CAPTION_X_MIN <= float(x_left) < float(x_right) <= SHORTS_CAPTION_X_MAX
    ):
        return {
            "valid": False,
            "reason_code": "CAPTION_SAFE_ZONE_VIOLATION",
            "stage_center": SHORTS_STAGE_CENTER,
            "allowed_x_range": (SHORTS_CAPTION_X_MIN, SHORTS_CAPTION_X_MAX),
        }

    if not _is_strict_int(soup_checkpoints) or not (
        MIN_SOUP_CHECKPOINTS <= soup_checkpoints <= MAX_SOUP_CHECKPOINTS
    ):
        return {
            "valid": False,
            "reason_code": "INVALID_SOUP_CHECKPOINT_COUNT",
            "soup_checkpoints": soup_checkpoints,
        }

    if not _is_strict_int(qat_steps) or qat_steps != REQUIRED_QAT_STEPS:
        return {
            "valid": False,
            "reason_code": "INVALID_QAT_STEPS",
            "qat_steps": qat_steps,
            "required_qat_steps": REQUIRED_QAT_STEPS,
        }

    return {
        "valid": True,
        "reason_code": "STAGE_AND_QAT_VALID",
        "stage_center": SHORTS_STAGE_CENTER,
        "x_left": float(x_left),
        "x_right": float(x_right),
        "hex_color": f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}",
        "soup_checkpoints": soup_checkpoints,
        "qat_steps": qat_steps,
    }
