#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""SKO-CC-E1 EvalOpt disagreement miner & exact one-sided binomial sign-test rubric gate.

Mines disagreements between automated `video-qa-gate` verdicts and owner/external review triage
(`confirmed` / `partly` / `rejected`, keeping `partly` out of hard labels and unknown rows in
`unclassified`), blocks mutations to locked flash-screen thresholds (with NFKC/homoglyph folding)
while owner calibration remains open in `retro.open_items`, and accepts candidate rubric hypotheses
only when the exact one-sided binomial sign test improves human agreement with zero regressions on
previously agreed episodes.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import house_standards  # noqa: E402

CONFUSABLES = str.maketrans({
    # Cyrillic
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c",
    "\u0445": "x", "\u0456": "i", "\u0455": "s", "\u04bb": "h", "\u0501": "d",
    # Greek
    "\u03b1": "a", "\u03b2": "b", "\u03b5": "e", "\u03b9": "i", "\u03ba": "k",
    "\u03bf": "o", "\u03c1": "p", "\u03c3": "s", "\u03c2": "s", "\u03c4": "t",
    "\u03c7": "x", "\u03b7": "n", "\u03bd": "v",
})
FLASH_KEY_TOKENS = ("flash", "strobe", "harding", "peat", "wcag")


def _canon_key(key: str) -> str:
    nfkc = unicodedata.normalize("NFKC", str(key or ""))
    nfd = unicodedata.normalize("NFD", nfkc)
    stripped = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"[^a-z0-9]+", "", stripped.casefold().translate(CONFUSABLES))


def _require_int(val: Any, name: str) -> int:
    if isinstance(val, bool) or not isinstance(val, int):
        raise ValueError(f"{name} must be an integer, got {val!r}")
    return val


def one_sided_sign_test_p_raw(wins: int, losses: int) -> float:
    """Exact overflow-safe one-sided binomial sign test P(X >= wins | n = wins + losses, p = 0.5)."""
    wins = _require_int(wins, "wins")
    losses = _require_int(losses, "losses")
    if wins < 0 or losses < 0:
        raise ValueError("wins and losses must be >= 0")
    n = wins + losses
    if n == 0:
        return 1.0
    tail = sum(math.comb(n, k) for k in range(wins, n + 1))
    if tail == 0:
        return 0.0
    shift = max(0, tail.bit_length() - 60)
    return math.ldexp(float(tail >> shift), shift - n)


def one_sided_sign_test_p(wins: int, losses: int) -> float:
    return round(one_sided_sign_test_p_raw(wins, losses), 6)


def mine_disagreements(records: Sequence[Mapping[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Partition triage logs into false_negatives, false_positives, partly_review, agreed, and unclassified."""
    out: dict[str, list[dict[str, Any]]] = {
        "false_negatives": [],
        "false_positives": [],
        "partly_review": [],
        "agreed": [],
        "unclassified": [],
    }
    for rec in records:
        item = dict(rec)
        auto_pass = rec.get("auto_pass")
        triage = str(rec.get("triage") or "").strip().lower()
        if not isinstance(auto_pass, bool) or triage not in ("confirmed", "rejected", "partly"):
            out["unclassified"].append(item)
        elif triage == "partly":
            out["partly_review"].append(item)
        elif auto_pass and triage == "confirmed":
            out["false_negatives"].append(item)
        elif (not auto_pass) and triage == "rejected":
            out["false_positives"].append(item)
        else:
            out["agreed"].append(item)
    return out


def flash_threshold_locked() -> bool:
    open_items = house_standards.get("retro.open_items") or []
    return any("flash" in str(item).lower() and "calibrat" in str(item).lower() for item in open_items)


def evaluate_rubric_candidate(
    candidate_key: str,
    *,
    resolved_disagreements: int,
    total_disagreements: int,
    wins: int,
    losses: int,
    regressions_on_agreed: int,
    alpha: float = 0.05,
) -> dict[str, Any]:
    """Apply EvalOpt dual gate (M: disagreement resolution, G: exact sign test & 0 agreed harm)."""
    errors: list[str] = []
    if isinstance(alpha, bool) or not isinstance(alpha, (int, float)) or not math.isfinite(alpha) or not (0.0 < float(alpha) < 1.0):
        raise ValueError(f"alpha must be finite in (0, 1), got {alpha!r}")
    resolved_disagreements = _require_int(resolved_disagreements, "resolved_disagreements")
    total_disagreements = _require_int(total_disagreements, "total_disagreements")
    regressions_on_agreed = _require_int(regressions_on_agreed, "regressions_on_agreed")

    canon = _canon_key(candidate_key)
    if flash_threshold_locked() and any(tok in canon for tok in FLASH_KEY_TOKENS):
        errors.append(f"flash-screen threshold key {candidate_key!r} is locked pending real-video calibration")

    if total_disagreements <= 0 or resolved_disagreements < 0 or resolved_disagreements != total_disagreements:
        errors.append(
            f"gate M failed: resolved {resolved_disagreements}/{total_disagreements} mined disagreements"
        )
    if regressions_on_agreed != 0:
        errors.append(f"gate G failed: regressions_on_agreed must be 0, got {regressions_on_agreed}")

    p_raw = one_sided_sign_test_p_raw(wins, losses)
    if wins <= losses or p_raw > float(alpha):
        errors.append(f"gate G failed: one-sided sign test wins={wins} losses={losses} p={p_raw:.6g} > alpha={alpha}")

    return {
        "schema": "chaos-cut/evalopt-rubric-gate/v1",
        "ok": len(errors) == 0,
        "candidateKey": candidate_key,
        "pValue": round(p_raw, 6),
        "alpha": float(alpha),
        "wins": wins,
        "losses": losses,
        "regressionsOnAgreed": regressions_on_agreed,
        "flashThresholdLocked": flash_threshold_locked(),
        "errors": errors,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Evaluate candidate qa.yaml rubric changes via EvalOpt exact sign test.")
    ap.add_argument("--input-json", required=True, type=Path)
    ap.add_argument("--alpha", type=float, default=0.05)
    args = ap.parse_args(argv)
    try:
        payload = json.loads(args.input_json.read_text(encoding="utf-8"))
        if not isinstance(payload, Mapping):
            raise ValueError("input JSON must be an object")
        rep = evaluate_rubric_candidate(
            str(payload.get("candidate_key") or ""),
            resolved_disagreements=payload.get("resolved_disagreements", 0),
            total_disagreements=payload.get("total_disagreements", 0),
            wins=payload.get("wins", 0),
            losses=payload.get("losses", 0),
            regressions_on_agreed=payload.get("regressions_on_agreed", 0),
            alpha=args.alpha,
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"schema": "chaos-cut/evalopt-rubric-gate/v1", "ok": False, "errors": [str(exc)]}), file=sys.stderr)
        return 2
    print(json.dumps(rep, indent=2))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
