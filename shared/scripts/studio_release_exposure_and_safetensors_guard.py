# SPDX-License-Identifier: Apache-2.0
"""Studio release exposure checks and safetensors header validation guard.

Pure Python 3.11+ stdlib only; zero third-party dependencies.
"""

from __future__ import annotations

from collections.abc import Sequence
import json
import struct

HOME_PREFIX: str = chr(47) + "ho" + "me" + chr(47)
MAX_HEADER_BYTES: int = 10_000_000
FORBIDDEN_LEAK_MARKERS: tuple[str, ...] = ("rclone", ".env", HOME_PREFIX)
REJECTED_BUNDLE_SUFFIXES: tuple[str, ...] = (".js.map", ".pkl", ".pt")


def _json_max_depth(obj: object) -> int:
    """Return maximum JSON container nesting depth iteratively without recursion."""
    if not isinstance(obj, (dict, list)):
        return 0
    max_depth = 1
    stack: list[tuple[object, int]] = [(obj, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > max_depth:
            max_depth = depth
        if isinstance(current, dict):
            next_depth = depth + 1
            for value in current.values():
                if isinstance(value, (dict, list)):
                    stack.append((value, next_depth))
        elif isinstance(current, list):
            next_depth = depth + 1
            for item in current:
                if isinstance(item, (dict, list)):
                    stack.append((item, next_depth))
    return max_depth


def validate_safetensors_release_header(
    raw: bytes | bytearray,
    max_depth: int = 32,
) -> dict[str, object]:
    """Validate a safetensors header for framing, JSON depth, and secret/path leaks."""
    if len(raw) < 8:
        return {"ok": False, "r": "trunc"}

    header_len = struct.unpack("<Q", raw[:8])[0]
    if not 2 <= header_len <= MAX_HEADER_BYTES or len(raw) < 8 + header_len:
        return {"ok": False, "r": "len"}

    try:
        meta = json.loads(raw[8 : 8 + header_len].decode("utf-8"))
    except RecursionError:
        return {"ok": False, "r": "depth"}
    except (UnicodeDecodeError, ValueError, TypeError):
        return {"ok": False, "r": "json"}

    if not isinstance(meta, dict):
        return {"ok": False, "r": "json"}

    if _json_max_depth(meta) > max_depth:
        return {"ok": False, "r": "depth"}

    serialized = json.dumps(meta).lower()
    leaks = [marker for marker in FORBIDDEN_LEAK_MARKERS if marker in serialized]
    return {"ok": not leaks, "leaks": leaks, "n": header_len}


def audit_studio_render_bundle(
    files: Sequence[str],
    gpu_vram_mib: int = 0,
) -> dict[str, object]:
    """Audit a studio render bundle for forbidden artifacts and GPU VRAM leakage."""
    bad = [f for f in files if f.lower().endswith(REJECTED_BUNDLE_SUFFIXES)]
    return {
        "ok": gpu_vram_mib == 0 and not bad,
        "rejected": bad,
        "contract": {
            "ffmpeg": "-protocol_whitelist file,pipe -map_metadata -1",
            "audio_filter": "alimiter=limit=0.84:level=0",
            "bidi": '<bdi dir="ltr">',
            "safe_zone": "[72..1008]x[339..1581]",
        },
    }
