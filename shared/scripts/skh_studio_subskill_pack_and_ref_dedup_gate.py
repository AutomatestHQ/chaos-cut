#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""ADR-SKH-001/002/005 ChaosCut root de-nester, 8-pack studio router map, and 4-gram/51.2KB gate."""
from __future__ import annotations

from pathlib import Path
import sys
from typing import Any, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from _cut3_hardening import (  # noqa: E402
    require_bool,
    require_finite_number,
    require_str,
    require_strict_int,
    strip_cf_format_chars,
)

OC_REF_MAX_BYTES = 51_200
MAX_FOURGRAM_JACCARD = 0.18
LEGACY_BLUE_HEX = "#" + bytes((0x00, 0x55, 0x96)).hex().upper()

STUDIO_PACKS_8: dict[str, tuple[str, ...]] = {
    "presenter-plate-cleanup": (
        "presenter-matting",
        "presenter-framing-vertical",
        "aroll-edit-conform",
        "presenter-dereverb-shift-right",
    ),
    "broll-fair-use-sourcing": ("no-source-documentary-broll", "camera-moves"),
    "brand-video-pipeline": (
        "motion-title-openers",
        "pixel-transform-intro",
        "end-card-stinger",
        "ambient-background-package",
    ),
    "avatar-likeness-voice-acceptance": (
        "anime-portrait-talking-rig",
        "avatar-pixel-companion",
        "avatar-realistic-digital-twin",
        "ai-generated-asset-provenance",
        "asset-licences-log",
    ),
    "vp-rog-hardware-audio-and-tts": (
        "bgm-vocal-pocket-mix",
        "loudness-mastering",
        "earshot-sfx",
        "motion-sfx-transitions",
        "automatest-bgm-composer",
    ),
    "mohab-voiceover-from-script": (
        "mohab-voice-narration",
        "expressive-voice-recording-script",
        "meaning-first-dub-localization",
    ),
    "automatest-course-assistant": ("course-studio", "technical-presentations"),
    "owned-channel-comms": ("match-my-writing-style", "mohab-speaking-style"),
}


def compute_fourgram_jaccard(text_a: str, text_b: str) -> float:
    """Compute word 4-gram Jaccard similarity between two skill documents."""
    clean_a = strip_cf_format_chars(require_str(text_a, "text_a", max_len=1_000_000))
    clean_b = strip_cf_format_chars(require_str(text_b, "text_b", max_len=1_000_000))
    toks_a = clean_a.lower().split()
    toks_b = clean_b.lower().split()
    set_a = {tuple(toks_a[i : i + 4]) for i in range(max(0, len(toks_a) - 3))}
    set_b = {tuple(toks_b[i : i + 4]) for i in range(max(0, len(toks_b) - 3))}
    if not set_a and not set_b:
        return 0.0
    union = set_a | set_b
    return round(len(set_a & set_b) / len(union), 4) if union else 0.0


def audit_cut_corpus_hygiene(
    *,
    has_root_skill_md: bool,
    has_video_producer_leaf: bool,
    has_cloud_failover_leaf: bool,
    has_dereverb_leaf: bool,
    oversized_refs_bytes: Sequence[int],
    sprite_jaccard: float,
    brand_sample_text: str,
) -> dict[str, Any]:
    """Audit ChaosCut skill corpus packing, reference byte caps, 4-gram dedup, and brand tokens."""
    root_present = require_bool(has_root_skill_md, "has_root_skill_md")
    vp_leaf = require_bool(has_video_producer_leaf, "has_video_producer_leaf")
    cloud_leaf = require_bool(has_cloud_failover_leaf, "has_cloud_failover_leaf")
    dereverb_leaf = require_bool(has_dereverb_leaf, "has_dereverb_leaf")
    if isinstance(oversized_refs_bytes, (str, bytes)):
        raise ValueError("oversized_refs_bytes must be a sequence of ints, not raw str/bytes")
    ref_sizes = [
        require_strict_int(b, f"oversized_refs_bytes[{i}]", min_value=0)
        for i, b in enumerate(oversized_refs_bytes)
    ]
    jaccard = require_finite_number(sprite_jaccard, "sprite_jaccard", min_value=0.0, max_value=1.0)
    sample = strip_cf_format_chars(require_str(brand_sample_text, "brand_sample_text", max_len=1_000_000))

    failures: list[str] = []
    if root_present:
        failures.append("CUT_ROOT_SKILL_MD_WRAPPER_PRESENT")
    if not vp_leaf:
        failures.append("CUT_MISSING_VIDEO_PRODUCER_LEAF")
    if not (cloud_leaf and dereverb_leaf):
        failures.append("CUT_MISSING_UPSTREAMED_GEMINI_SKILLS")
    if any(b > OC_REF_MAX_BYTES for b in ref_sizes):
        failures.append("CUT_OC_REF_OVER_51200B")
    if jaccard >= MAX_FOURGRAM_JACCARD:
        failures.append("CUT_FOURGRAM_JACCARD_HIGH")
    if LEGACY_BLUE_HEX in "".join(sample.split()).upper():
        failures.append("CUT_LEGACY_BLUE_TOKEN")

    reclaimed = sum(len(v) for v in STUDIO_PACKS_8.values())
    return {"ok": not failures, "failures": failures, "studio_slots_reclaimed": reclaimed}
