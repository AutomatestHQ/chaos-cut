# SPDX-License-Identifier: Apache-2.0
"""Clean-room GPU VRAM lease handoff & bilingual caption guard for ChaosCut Formula v9.3.

Wave STR (Slot 02/10: STR-CUT-E1). Zero third-party dependencies.
Reads the workstation VRAM guard cap from shared/house-standards.json via house_standards.
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import sys
from typing import Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import house_standards  # noqa: E402

ROG_SHARED_VRAM_CAP_MIB: int = int(house_standards.vram_limits()["guard_mib"])
VISION_GPU_MIN_GB: float = 22.0
OP13_ENDPOINT: str = "http://127.0.0.1:18083"
ROG_STRATA_ENDPOINT: str = "http://127.0.0.1:18080"
HEAVY_MEDIA_STAGES: frozenset[str] = frozenset({
    "nvenc_export",
    "remotion_render",
    "deepfilternet3_dereverb",
})
VALID_VISION_MODES: frozenset[str] = frozenset({"cpu", "gpu", "auto"})


@dataclass(frozen=True)
class LeaseDecision:
    stage: str
    active_endpoint: str
    strata_action: str
    vision_mode: str
    projected_vram_mib: int
    within_cap: bool
    reasons: tuple[str, ...]


def _is_cjk_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x3000 <= cp <= 0x303F  # CJK Symbols & Punctuation
        or 0x3040 <= cp <= 0x30FF  # Hiragana & Katakana
        or 0x3400 <= cp <= 0x4DBF  # CJK Unified Ideographs Extension A
        or 0x4E00 <= cp <= 0x9FFF  # CJK Unified Ideographs
        or 0xAC00 <= cp <= 0xD7AF  # Hangul Syllables
        or 0xF900 <= cp <= 0xFAFF  # CJK Compatibility Ideographs
        or 0x20000 <= cp <= 0x2CEAF  # CJK Extensions B-E
    )


def _reject_non_finite_json(constant: str) -> None:
    raise ValueError(f"non_finite_json_constant:{constant}")


def plan_studio_vram_lease(
    *,
    stage: str,
    gpu_total_gb: float,
    strata_vram_mib: int,
    stage_gpu_mib: int,
    vram_cap_mib: int = ROG_SHARED_VRAM_CAP_MIB,
    requested_vision_mode: str = "cpu",
) -> LeaseDecision:
    """Plan GPU VRAM residency across ROG Strata and OnePlus 13 offload."""
    if not isinstance(stage, str) or not stage.strip():
        raise ValueError("stage must be a non-empty string")
    if (
        isinstance(gpu_total_gb, bool)
        or not isinstance(gpu_total_gb, (int, float))
        or not math.isfinite(float(gpu_total_gb))
        or float(gpu_total_gb) < 0.0
    ):
        raise ValueError("gpu_total_gb must be a finite non-negative number")
    for name, val in (
        ("strata_vram_mib", strata_vram_mib),
        ("stage_gpu_mib", stage_gpu_mib),
    ):
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    if isinstance(vram_cap_mib, bool) or not isinstance(vram_cap_mib, int) or vram_cap_mib <= 0:
        raise ValueError("vram_cap_mib must be a positive integer")
    if not isinstance(requested_vision_mode, str):
        raise ValueError("requested_vision_mode must be a string")

    effective_vision = requested_vision_mode.strip().lower()
    if effective_vision not in VALID_VISION_MODES:
        raise ValueError(f"invalid_vision_mode:{requested_vision_mode!r}")

    clean_stage = stage.strip()
    reasons: list[str] = []
    heavy_media = clean_stage in HEAVY_MEDIA_STAGES
    if float(gpu_total_gb) < VISION_GPU_MIN_GB and effective_vision != "cpu":
        effective_vision = "cpu"
        reasons.append("forced_vision_mode_cpu_under_22gb")

    if heavy_media and (strata_vram_mib + stage_gpu_mib > vram_cap_mib):
        within = stage_gpu_mib <= vram_cap_mib
        reasons.append("offloaded_to_op13_18083")
        if not within:
            reasons.append("vram_cap_exceeded")
        action = "park_warm_start_and_offload_op13" if strata_vram_mib > 0 else "offload_op13"
        return LeaseDecision(
            stage=clean_stage,
            active_endpoint=OP13_ENDPOINT,
            strata_action=action,
            vision_mode=effective_vision,
            projected_vram_mib=stage_gpu_mib,
            within_cap=within,
            reasons=tuple(reasons),
        )

    total = strata_vram_mib + stage_gpu_mib
    within = total <= vram_cap_mib
    if not within:
        reasons.append("vram_cap_exceeded")
    return LeaseDecision(
        stage=clean_stage,
        active_endpoint=ROG_STRATA_ENDPOINT,
        strata_action="resident_strata_poly",
        vision_mode=effective_vision,
        projected_vram_mib=total,
        within_cap=within,
        reasons=tuple(reasons),
    )


def validate_bilingual_caption_tokens(
    *,
    logits: Sequence[float],
    text: str,
    allow_cjk: bool = False,
) -> tuple[bool, tuple[str, ...]]:
    """Reject #12265 NaN/Inf logits, replacement-char corruption, and #5705/#6013 CJK corruption."""
    reasons: list[str] = []
    if not isinstance(allow_cjk, bool):
        reasons.append("invalid_allow_cjk_type")
    try:
        bad_logits = (
            isinstance(logits, (str, bytes, bytearray))
            or not isinstance(logits, Sequence)
            or not logits
            or any(
                isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(float(x))
                for x in logits
            )
        )
    except OverflowError:
        bad_logits = True
    if bad_logits:
        reasons.append("hazard_12265_non_finite_logits")
    if not isinstance(text, str):
        reasons.append("invalid_caption_text_type")
    else:
        if "\ufffd" in text:
            reasons.append("replacement_char_corruption")
        if allow_cjk is False and any(_is_cjk_char(ch) for ch in text):
            reasons.append("hazard_5705_unexpected_cjk_token")
    return (len(reasons) == 0, tuple(reasons))


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut Wave STR VRAM lease & bilingual caption guard.")
    ap.add_argument("--lease-json", help="JSON object with plan_studio_vram_lease kwargs")
    ap.add_argument("--caption-json", help="JSON object with validate_bilingual_caption_tokens kwargs")
    args = ap.parse_args(argv)
    if not args.lease_json and not args.caption_json:
        ap.error("Provide --lease-json and/or --caption-json")

    out: dict[str, object] = {}
    ok = True
    try:
        if args.lease_json:
            payload = json.loads(args.lease_json, parse_constant=_reject_non_finite_json)
            if not isinstance(payload, dict):
                raise ValueError("lease_json_must_be_object")
            decision = plan_studio_vram_lease(**payload)
            out["lease"] = asdict(decision)
            ok = ok and decision.within_cap
        if args.caption_json:
            payload = json.loads(args.caption_json, parse_constant=_reject_non_finite_json)
            if not isinstance(payload, dict):
                raise ValueError("caption_json_must_be_object")
            cap_ok, reasons = validate_bilingual_caption_tokens(**payload)
            out["caption"] = {"ok": cap_ok, "reasons": list(reasons)}
            ok = ok and cap_ok
    except (ValueError, TypeError, OverflowError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, sort_keys=True, allow_nan=False), file=sys.stderr)
        return 2
    out["ok"] = ok
    print(json.dumps(out, sort_keys=True, allow_nan=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
