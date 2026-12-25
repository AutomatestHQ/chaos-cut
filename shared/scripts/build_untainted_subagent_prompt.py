#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Deterministic Turn-1 Pre-Approved Untainted Network Subagent Prompt Compiler (Formula v9.3)."""
from __future__ import annotations

import argparse
import json
import math
import re
from typing import Any, Optional, Sequence

__all__ = [
    "USER_AGENT_POLICY",
    "WIKIMEDIA_API_ENDPOINT",
    "ARCHIVE_SEARCH_ENDPOINT",
    "DARK_PREVIEW_BG_HEX",
    "audit_mentioned_only_logos",
    "compile_untainted_subagent_prompt",
]

USER_AGENT_POLICY = "Google-Agent"
WIKIMEDIA_API_ENDPOINT = "https://commons.wikimedia.org/w/api.php"
ARCHIVE_SEARCH_ENDPOINT = "https://archive.org/advancedsearch.php"
DARK_PREVIEW_BG_HEX = "#090D16"

_CTRL_RE = re.compile(r"[\x00-\x1F\x7F]")
_BIDI_ZW_RE = re.compile(r"[\u200B\u200C\u200D\u2060\uFEFF\u202A-\u202E\u2066-\u2069]")


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    return value


def _as_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {type(value).__name__}")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} overflows float") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite")
    return out


def _clean_text(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string")
    if _CTRL_RE.search(value):
        raise ValueError(f"{name} contains forbidden control characters")
    cleaned = " ".join(_BIDI_ZW_RE.sub("", value).split())
    if not cleaned:
        raise ValueError(f"{name} must be non-empty")
    return cleaned


def audit_mentioned_only_logos(transcript: str, requested_logos: Sequence[str]) -> dict[str, Any]:
    """Enforce Mentioned-Only Logo Firewall: every requested logo must appear in spoken transcript."""
    clean_tx = _clean_text(transcript, "transcript")
    if isinstance(requested_logos, (str, bytes)):
        raise ValueError("requested_logos must be a sequence of logo strings, not a bare string")
    mentioned: list[str] = []
    unmentioned: list[str] = []
    seen: set[str] = set()
    for idx, raw_logo in enumerate(requested_logos):
        logo = _clean_text(raw_logo, f"requested_logos[{idx}]")
        key = logo.casefold()
        if key in seen:
            continue
        seen.add(key)
        pat = re.compile(r"(?<!\w)" + re.escape(logo) + r"(?!\w)", re.IGNORECASE)
        if pat.search(clean_tx):
            mentioned.append(logo)
        else:
            unmentioned.append(logo)
    return {
        "ok": len(unmentioned) == 0,
        "mentioned": mentioned,
        "unmentioned": unmentioned,
    }


def compile_untainted_subagent_prompt(
    *,
    game_title: str,
    episode_topic: str,
    mentioned_logos: Sequence[str],
    clip_count: int = 5,
    clip_min_s: float = 2.55,
    clip_max_s: float = 2.85,
    hud_crop_min_scale: float = 1.30,
) -> dict[str, Any]:
    """Compile the deterministic Turn-1 Untainted Network Subagent brief for Formula v9.3."""
    game = _clean_text(game_title, "game_title")
    topic = _clean_text(episode_topic, "episode_topic")
    if isinstance(mentioned_logos, (str, bytes)):
        raise ValueError("mentioned_logos must be a sequence of strings")
    logos = [_clean_text(x, f"mentioned_logos[{i}]") for i, x in enumerate(mentioned_logos)]
    if not logos:
        raise ValueError("mentioned_logos must contain at least one spoken logo/title")

    n_clips = _as_int(clip_count, "clip_count")
    if not (1 <= n_clips <= 12):
        raise ValueError("clip_count must be in [1, 12]")
    cmin = _as_finite_float(clip_min_s, "clip_min_s")
    cmax = _as_finite_float(clip_max_s, "clip_max_s")
    if cmin <= 0.0 or cmax < cmin or cmax > 5.0:
        raise ValueError("clip duration window invalid")
    crop_scale = _as_finite_float(hud_crop_min_scale, "hud_crop_min_scale")
    if crop_scale < 1.30 or crop_scale > 2.50:
        raise ValueError("hud_crop_min_scale must be in [1.30, 2.50]")

    logos_csv = ", ".join(logos)
    prompt = "\n".join(
        [
            f"# Turn-1 Pre-Approved Untainted Network Subagent Brief ({game})",
            "",
            f"- **Episode Topic:** {topic}",
            f"- **HTTP User-Agent Lock:** `{USER_AGENT_POLICY}` on every outbound request.",
            f"- **Official Wordmark Acquisition:** Query `{WIKIMEDIA_API_ENDPOINT}` for `PD-textlogo` SVG wordmarks matching ONLY the Mentioned-Only Logo Firewall list: [{logos_csv}]. Convert SVG to transparent PNG and render `logo_dark_preview.png` over `{DARK_PREVIEW_BG_HEX}` to verify dark-background contrast.",
            f"- **Mentioned-Only Logo Firewall (HARD):** Acquire zero unmentioned publisher, console, or third-party logos outside [{logos_csv}].",
            f"- **Moving Gameplay B-Roll ({n_clips} clips):** Query `{ARCHIVE_SEARCH_ENDPOINT}` for 4K/1080p moving gameplay clips for `{game}`. Trim strictly to `{cmin:.2f}-{cmax:.2f}s` muted (`-an`), with `>= {crop_scale:.2f}x` HUD-safe crop removing overlays/subtitles/watermarks.",
            "- **Internal Self-Audit Gate:** Assemble a `5x3` `broll_contact_sheet.jpg` covering all acquired clips and inspect both `logo_dark_preview.png` and `broll_contact_sheet.jpg` via `view_file` before handoff.",
            "- **Zero Lock-In / Zero Watermarks:** No `ATLASCLOUD_API_KEY`, no vendor watermarks, no non-commercial weights or CC-BY-NC assets.",
        ]
    )
    return {
        "schema": "chaoscut.formula_v93.untainted_subagent_brief.v1",
        "game_title": game,
        "episode_topic": topic,
        "user_agent": USER_AGENT_POLICY,
        "wikimedia_api": WIKIMEDIA_API_ENDPOINT,
        "archive_api": ARCHIVE_SEARCH_ENDPOINT,
        "dark_preview_bg_hex": DARK_PREVIEW_BG_HEX,
        "mentioned_logos": logos,
        "clip_count": n_clips,
        "clip_duration_range_s": [round(cmin, 2), round(cmax, 2)],
        "hud_crop_min_scale": round(crop_scale, 2),
        "contact_sheet": {"filename": "broll_contact_sheet.jpg", "grid": "5x3", "audit_tool": "view_file"},
        "forbid_vendor_watermark": True,
        "forbid_cloud_lockin": True,
        "prompt": prompt,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Compile Formula v9.3 Turn-1 Untainted Subagent Brief")
    ap.add_argument("--game", required=True, help="Featured game title")
    ap.add_argument("--topic", required=True, help="Episode topic summary")
    ap.add_argument("--mentioned-logo", action="append", required=True, help="Explicitly spoken logo (repeatable)")
    ap.add_argument("--clip-count", type=int, default=5)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    spec = compile_untainted_subagent_prompt(
        game_title=args.game,
        episode_topic=args.topic,
        mentioned_logos=args.mentioned_logo,
        clip_count=args.clip_count,
    )
    if args.json:
        print(json.dumps(spec, ensure_ascii=False, indent=2))
    else:
        print(spec["prompt"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
