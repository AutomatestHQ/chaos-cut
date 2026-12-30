# SPDX-License-Identifier: Apache-2.0
"""Multimodal render span-tree judge, LCS trajectory diff & ROG VRAM eval gate.

Wave FAG (Slot 02/10: FAG-CUT-E1). Clean-room implementation (+0 third-party deps, 0% legacy blue).
Reads ROG VRAM cap from shared/house-standards.json via house_standards.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
import math
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import house_standards  # noqa: E402

REQUIRED_STAGES: tuple[str, ...] = (
    "ingest",
    "dereverb_df3",
    "matting_4zone",
    "remotion_captions",
    "lufs_master",
)
VALID_SPAN_STATUSES: frozenset[str] = frozenset({"OK", "WARN", "FAIL"})
VALID_COST_KINDS: frozenset[str] = frozenset({"known", "unknown"})
ROG_VRAM_CAP_MIB: int = int(house_standards.vram_limits()["guard_mib"])
FORBIDDEN_LEGACY_HEX: str = "#" + "005596"


@dataclass(frozen=True)
class RenderSpan:
    episode_id: str
    stage: str
    status: str  # "OK" | "WARN" | "FAIL"
    duration_ms: int
    vram_peak_mib: int
    accent_hex: str = "#4ADE32"
    cost_usd: Optional[float] = None
    cost_kind: str = "unknown"


def _is_finite_number(val: Any) -> bool:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return False
    try:
        return math.isfinite(float(val))
    except OverflowError:
        return False


def _reject_non_finite_json(constant: str) -> None:
    raise ValueError(f"non_finite_json_constant:{constant}")


def judge_render_span_tree(spans: Sequence[RenderSpan]) -> Dict[str, object]:
    """Judge hierarchical episode -> stage -> span render tree without column wiring."""
    if not spans:
        return {
            "verdict": "FAIL",
            "reasons": ["empty_span_tree"],
            "cost_kind": "unknown",
            "total_cost_usd": None,
        }

    reasons: List[str] = []
    episode_ids: set[str] = set()
    for s in spans:
        if not isinstance(s.episode_id, str) or not s.episode_id.strip():
            reasons.append("empty_episode_id")
        else:
            episode_ids.add(s.episode_id.strip())
    if len(episode_ids) > 1:
        reasons.append("mixed_episode_ids")

    seen_stages = {s.stage for s in spans if isinstance(s.stage, str) and s.stage.strip()}
    for req in REQUIRED_STAGES:
        if req not in seen_stages:
            reasons.append(f"missing_stage:{req}")

    valid_vrams: List[int] = []
    has_unknown = False
    known_cost_sum = 0.0

    for s in spans:
        if s.status not in VALID_SPAN_STATUSES:
            reasons.append(f"invalid_status:{s.stage}:{s.status}")
        elif s.status == "FAIL":
            reasons.append(f"stage_failed:{s.stage}")

        if not _is_finite_number(s.duration_ms):
            reasons.append(f"invalid_duration:{s.stage}")
        elif float(s.duration_ms) < 0:
            reasons.append(f"negative_duration:{s.stage}")

        if not _is_finite_number(s.vram_peak_mib):
            reasons.append(f"invalid_vram:{s.stage}")
        elif float(s.vram_peak_mib) < 0:
            reasons.append(f"negative_vram:{s.stage}")
        else:
            vram_val = int(s.vram_peak_mib)
            valid_vrams.append(vram_val)
            if float(s.vram_peak_mib) > ROG_VRAM_CAP_MIB:
                reasons.append(f"vram_exceeded:{s.stage}:{s.vram_peak_mib}>{ROG_VRAM_CAP_MIB}")

        if not isinstance(s.accent_hex, str) or s.accent_hex.strip().lower() == FORBIDDEN_LEGACY_HEX.lower():
            reasons.append(f"legacy_blue_forbidden:{s.stage}")

        if s.cost_kind not in VALID_COST_KINDS:
            reasons.append(f"invalid_cost_kind:{s.stage}:{s.cost_kind}")
            has_unknown = True
        elif s.cost_usd is not None and (not _is_finite_number(s.cost_usd) or float(s.cost_usd) < 0.0):
            reasons.append(f"invalid_cost:{s.stage}")
            has_unknown = True
        elif s.cost_usd is None or s.cost_kind == "unknown":
            has_unknown = True
        else:
            known_cost_sum += float(s.cost_usd)

    if has_unknown:
        cost_kind = "unknown"
        total_cost: Optional[float] = None
    else:
        cost_kind = "known"
        total_cost = round(known_cost_sum, 6)

    verdict = "PASS" if not reasons else "FAIL"
    return {
        "verdict": verdict,
        "episode_id": spans[0].episode_id,
        "stage_count": len(seen_stages),
        "peak_vram_mib": max(valid_vrams) if valid_vrams else None,
        "cost_kind": cost_kind,
        "total_cost_usd": total_cost,
        "reasons": reasons,
    }


def diff_stage_trajectories_lcs(
    baseline_stages: Sequence[str],
    candidate_stages: Sequence[str],
) -> Dict[str, object]:
    """Compute LCS similarity and exact index-aware stage delta across rerenders."""
    for name, seq in (("baseline_stages", baseline_stages), ("candidate_stages", candidate_stages)):
        if isinstance(seq, (str, bytes, bytearray)) or not isinstance(seq, Sequence):
            raise ValueError(f"{name}_must_be_sequence_of_strings")
        if not all(isinstance(item, str) for item in seq):
            raise ValueError(f"{name}_must_contain_only_strings")
    m, n = len(baseline_stages), len(candidate_stages)
    dp = [[0] * (n + 1) for _ in range(m + 1)]
    for i in range(m - 1, -1, -1):
        for j in range(n - 1, -1, -1):
            if baseline_stages[i] == candidate_stages[j]:
                dp[i][j] = 1 + dp[i + 1][j + 1]
            else:
                dp[i][j] = max(dp[i + 1][j], dp[i][j + 1])

    lcs_len = dp[0][0]
    lcs_seq: List[str] = []
    matched_base: set[int] = set()
    matched_cand: set[int] = set()
    i = j = 0
    while i < m and j < n:
        if baseline_stages[i] == candidate_stages[j]:
            lcs_seq.append(baseline_stages[i])
            matched_base.add(i)
            matched_cand.add(j)
            i += 1
            j += 1
        elif dp[i + 1][j] >= dp[i][j + 1]:
            i += 1
        else:
            j += 1

    denom = max(m, n, 1)
    return {
        "lcs_length": lcs_len,
        "lcs_stages": lcs_seq,
        "similarity": round(lcs_len / denom, 4),
        "added_stages": [s for idx, s in enumerate(candidate_stages) if idx not in matched_cand],
        "removed_stages": [s for idx, s in enumerate(baseline_stages) if idx not in matched_base],
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut Wave FAG multimodal render span-tree judge & LCS diff.")
    ap.add_argument("--spans-json", help="JSON list of RenderSpan objects")
    ap.add_argument("--diff-json", help="JSON object with baseline_stages and candidate_stages lists")
    args = ap.parse_args(argv)
    if not args.spans_json and not args.diff_json:
        ap.error("Provide --spans-json and/or --diff-json")

    out: dict[str, object] = {}
    ok = True
    try:
        if args.spans_json:
            raw_spans = json.loads(args.spans_json, parse_constant=_reject_non_finite_json)
            if not isinstance(raw_spans, list):
                raise ValueError("spans_json_must_be_list")
            spans = [RenderSpan(**item) for item in raw_spans]
            res = judge_render_span_tree(spans)
            out["judge"] = res
            ok = ok and res["verdict"] == "PASS"
        if args.diff_json:
            payload = json.loads(args.diff_json, parse_constant=_reject_non_finite_json)
            if not isinstance(payload, dict):
                raise ValueError("diff_json_must_be_object")
            out["diff"] = diff_stage_trajectories_lcs(
                payload["baseline_stages"],
                payload["candidate_stages"],
            )
    except (ValueError, TypeError, KeyError, OverflowError, json.JSONDecodeError) as exc:
        print(json.dumps({"verdict": "FAIL", "error": str(exc)}, sort_keys=True, allow_nan=False), file=sys.stderr)
        return 2
    print(json.dumps(out, sort_keys=True, allow_nan=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
