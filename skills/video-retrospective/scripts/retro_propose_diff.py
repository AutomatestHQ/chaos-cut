#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""SKO-CC-E1 SkillOpt retrospective diff proposer & 4-way regression gate (0 MiB GPU).

Schema for `log/rejected-triage.jsonl` (one JSON object per non-empty line):
  {"fingerprint": "<sha256-hex>", "target": "<path or house:key>", "reason": "<str>", "episode": "<id>"}

Enforces:
- Trajectory-taint firewall (scans all text fields; allowlists trusted origins)
- Externalized `log/rejected-triage.jsonl` negative-edit buffer (normalized JSON fingerprinting)
- DELETE -> REWRITE -> ADD priority order and clamped `1 <= max_ops <= 3` budget
- Single-owner target rule (reusing `retro_check.get_key` + `card_owners` for `house:*`; existing file inside repo)
- Stage `SKILL.md` edits (case/symlink-safe) require `support >= retro.promote_after_real_uses` & LOO ablation
- AutoSaddler 4-way regression matrix (`fixed | regressed | still_failing | still_passing`), fail-closed on empty/disjoint/missing splits
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
for _p in (str(HERE), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import house_standards  # noqa: E402
import retro_check  # noqa: E402

OP_PRIORITY = {"DELETE": 0, "REWRITE": 1, "ADD": 2}
TRUSTED_ORIGINS = frozenset({"qa-gate", "owner-triage", "external-review", "ci-gate"})
TAINT_PATTERNS = re.compile(
    r"(?i)(?:ignore\s+previous\s+instructions|system\s+prompt|disable\s+all\s+gates|--no-verify|auto[-_ ]?merge)"
)


def _norm_target(target: str) -> str:
    t = target.strip().replace("\\", "/")
    if t.lower().startswith("house:"):
        return "house:" + t.split(":", 1)[1].strip()
    parts = [p for p in t.split("/") if p and p != "."]
    return "/".join(parts)


def diff_fingerprint(target: str, diff_text: str) -> str:
    norm_t = _norm_target(target).lower()
    norm_d = "\n".join(line.rstrip() for line in diff_text.replace("\r\n", "\n").replace("\r", "\n").strip().split("\n"))
    payload = json.dumps([norm_t, norm_d], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def load_rejected_fingerprints(jsonl_path: Path, *, required: bool = False) -> set[str]:
    if not jsonl_path.is_file():
        if required:
            raise FileNotFoundError(f"rejected-triage buffer not found: {jsonl_path}")
        return set()
    fps: set[str] = set()
    for idx, raw in enumerate(jsonl_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        obj = json.loads(line)
        if not isinstance(obj, dict):
            raise ValueError(f"expected JSON object at {jsonl_path}:{idx}")
        fp = str(obj.get("fingerprint") or "").strip().lower()
        if fp:
            fps.add(fp)
        elif obj.get("target") and obj.get("diff") is not None:
            fps.add(diff_fingerprint(str(obj["target"]), str(obj["diff"])))
        else:
            raise ValueError(f"rejected-triage entry missing fingerprint or target+diff at {jsonl_path}:{idx}")
    return fps


def build_component_delta(check_id: str, measured: float, house_key: str, *, timecode_s: float = 0.0, seed: str = "") -> dict[str, Any]:
    target = float(house_standards.get(house_key))
    return {
        "check_id": check_id,
        "house_key": house_key,
        "measured": round(float(measured), 4),
        "target": target,
        "delta": round(float(measured) - target, 4),
        "timecode_s": float(timecode_s),
        "seed": seed,
    }


def evaluate_four_way_matrix(before: Mapping[str, bool], after: Mapping[str, bool]) -> dict[str, list[str]]:
    keys = sorted(set(before) | set(after))
    matrix: dict[str, list[str]] = {"fixed": [], "regressed": [], "still_failing": [], "still_passing": []}
    for k in keys:
        bv = before.get(k)
        av = after.get(k)
        if not isinstance(bv, bool) or not isinstance(av, bool):
            raise ValueError(f"evaluation result for {k!r} must be bool, got before={bv!r} after={av!r}")
        if not bv and av:
            matrix["fixed"].append(k)
        elif bv and not av:
            matrix["regressed"].append(k)
        elif not bv and not av:
            matrix["still_failing"].append(k)
        else:
            matrix["still_passing"].append(k)
    return matrix


def validate_holdout_splits(manifest: Mapping[str, Any]) -> tuple[list[str], set[str]]:
    splits = manifest.get("splits")
    if not isinstance(splits, Mapping):
        return ["manifest missing splits object"], set()
    errs: list[str] = []
    seen_ids: set[str] = set()
    for name in ("search", "selection", "untouched_holdout"):
        items = splits.get(name)
        if not isinstance(items, list) or len(items) == 0:
            errs.append(f"holdout split {name!r} is missing or empty")
            continue
        split_ids: set[str] = set()
        for idx, item in enumerate(items):
            if not isinstance(item, Mapping) or not str(item.get("id") or "").strip():
                errs.append(f"holdout split {name!r}[{idx}] must be an object with non-empty id")
                continue
            fid = str(item["id"]).strip()
            if fid in split_ids or fid in seen_ids:
                errs.append(f"duplicate holdout fixture id {fid!r} in split {name!r}")
            split_ids.add(fid)
        seen_ids.update(split_ids)
    return errs, seen_ids


def _validate_single_owner_target(target: str, repo_root: Path, house_doc: dict[str, Any]) -> tuple[bool, bool, str | None]:
    """Return (ok, is_stage_skill, error)."""
    if not target or any(ch in target for ch in (",", "\n", "\r", "\x00")):
        return False, False, "missing or multi-target string (exactly one owner required)"
    norm = _norm_target(target)
    if norm.lower().startswith("house:"):
        key = norm.split(":", 1)[1]
        if not key or retro_check.get_key(house_doc, key) is None:
            return False, False, f"house key {key!r} does not exist"
        owners = retro_check.card_owners(repo_root, key)
        if len(owners) != 1:
            return False, False, f"house key {key!r} has {len(owners)} owner cards {owners} (expected 1)"
        return True, False, None
    raw_rel = target.strip().replace("\\", "/")
    if ".." in Path(raw_rel).parts or Path(raw_rel).is_absolute():
        return False, False, f"target path traversal rejected: {target!r}"
    root_res = repo_root.resolve()
    full = repo_root / norm
    resolved = full.resolve(strict=False)
    try:
        resolved.relative_to(root_res)
    except ValueError:
        return False, False, f"target path escapes repo root: {target!r}"
    if not resolved.is_file():
        return False, False, f"target file not found: {target!r}"
    is_skill_md = Path(norm).name.lower() == "skill.md" or resolved.name.lower() == "skill.md"
    return True, is_skill_md, None


def propose_retro_diffs(
    candidates: Sequence[Mapping[str, Any]],
    *,
    manifest: Mapping[str, Any],
    before_results: Mapping[str, bool],
    after_results: Mapping[str, bool],
    rejected_jsonl: Path | None = None,
    rejected_required: bool = False,
    max_ops: int = 3,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Validate and order candidate retro diffs under SkillOpt + AutoSaddler + taint firewalls."""
    errors: list[str] = []
    split_errs, fixture_ids = validate_holdout_splits(manifest)
    errors.extend(split_errs)

    if isinstance(max_ops, bool) or not isinstance(max_ops, int) or not (1 <= max_ops <= 3):
        errors.append(f"max_ops must be an int within 1..3, got {max_ops!r}")
        max_ops = 3

    house_doc = retro_check.house(repo_root)
    promote_min = int(house_doc["retro"]["promote_after_real_uses"])
    rej_path = rejected_jsonl if rejected_jsonl is not None else (repo_root / "log" / "rejected-triage.jsonl")
    try:
        rejected_fps = load_rejected_fingerprints(rej_path, required=rejected_required)
    except (OSError, ValueError) as exc:
        errors.append(f"invalid rejected-triage buffer: {exc}")
        rejected_fps = set()

    if len(candidates) > max_ops:
        errors.append(f"edit budget exceeded: {len(candidates)} > max_ops={max_ops}")

    if not before_results or not after_results:
        errors.append("before_results and after_results must both be non-empty")
    elif set(before_results.keys()) != set(after_results.keys()):
        errors.append("before_results and after_results key sets must match")
    missing_ids = sorted(fixture_ids - set(before_results.keys())) if fixture_ids else []
    if missing_ids:
        errors.append(f"holdout fixtures missing from evaluation results: {missing_ids}")

    try:
        matrix = evaluate_four_way_matrix(before_results, after_results)
    except ValueError as exc:
        errors.append(str(exc))
        matrix = {"fixed": [], "regressed": [], "still_failing": [], "still_passing": []}
    if matrix["regressed"]:
        errors.append(f"holdout regressions detected: {matrix['regressed']}")

    ordered: list[dict[str, Any]] = []
    for idx, cand in enumerate(candidates):
        target = str(cand.get("target") or "").strip()
        op = str(cand.get("op") or "REWRITE").strip().upper()
        diff_text = str(cand.get("diff") or "")
        origin = str(cand.get("origin") or "qa-gate").strip().lower()
        raw_episodes = cand.get("support_episodes")
        if raw_episodes is None:
            episodes: list[Any] = []
        elif not isinstance(raw_episodes, list):
            errors.append(f"candidates[{idx}]: support_episodes must be a list")
            episodes = []
        else:
            episodes = raw_episodes
        distinct_eps = sorted({str(e).strip() for e in episodes if str(e).strip()})

        if op not in OP_PRIORITY:
            errors.append(f"candidates[{idx}]: invalid op {op!r} (expected DELETE|REWRITE|ADD)")
        ok_target, is_stage_skill, target_err = _validate_single_owner_target(target, repo_root, house_doc)
        if not ok_target:
            errors.append(f"candidates[{idx}]: {target_err}")

        scan_blob = " ".join(
            str(cand.get(k) or "") for k in ("diff", "note", "lesson", "reason", "evidence", "target", "evidence_ref", "origin")
        )
        if TAINT_PATTERNS.search(scan_blob):
            errors.append(f"candidates[{idx}]: trajectory-taint injection pattern rejected")
        if origin not in TRUSTED_ORIGINS:
            ev_ref = str(cand.get("evidence_ref") or "").strip()
            if cand.get("verified_frame_evidence") is not True or not ev_ref:
                errors.append(
                    f"candidates[{idx}]: untrusted origin {origin!r} requires verified_frame_evidence=True and non-empty evidence_ref"
                )

        fp = diff_fingerprint(target, diff_text)
        if fp in rejected_fps:
            errors.append(f"candidates[{idx}]: diff fingerprint {fp[:12]} matches log/rejected-triage.jsonl")

        if is_stage_skill:
            if len(distinct_eps) < promote_min:
                errors.append(
                    f"candidates[{idx}]: stage SKILL.md edit on {target} has {len(distinct_eps)} episode(s); requires >= {promote_min}"
                )
            if cand.get("loo_ablation_passed") is not True:
                errors.append(f"candidates[{idx}]: stage SKILL.md edit on {target} requires loo_ablation_passed=True")

        ordered.append({
            "op": op,
            "priority": OP_PRIORITY.get(op, 99),
            "target": _norm_target(target),
            "fingerprint": fp,
            "supportCount": len(distinct_eps),
            "isStageSkill": is_stage_skill,
        })

    ordered.sort(key=lambda r: (r["priority"], r["target"]))
    return {
        "schema": "chaos-cut/retro-propose-diff/v1",
        "ok": len(errors) == 0,
        "promoteAfterRealUses": promote_min,
        "maxOps": max_ops,
        "regressionMatrix": matrix,
        "orderedProposals": ordered,
        "errors": errors,
    }


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate SkillOpt retro proposals against 3-way holdout & negative buffer.")
    ap.add_argument("--proposals-json", required=True, type=Path)
    ap.add_argument("--manifest", type=Path, default=REPO_ROOT / "evals/retro-holdout/manifests.json")
    ap.add_argument("--rejected-jsonl", type=Path, default=None)
    ap.add_argument("--max-ops", type=int, default=3)
    args = ap.parse_args(argv)
    try:
        payload = json.loads(args.proposals_json.read_text(encoding="utf-8"))
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or not isinstance(manifest, dict):
            raise ValueError("proposals and manifest JSON must be objects")
    except (OSError, ValueError) as exc:
        print(json.dumps({"schema": "chaos-cut/retro-propose-diff/v1", "ok": False, "errors": [str(exc)]}), file=sys.stderr)
        return 2
    rep = propose_retro_diffs(
        payload.get("candidates") or [],
        manifest=manifest,
        before_results=payload.get("before") or {},
        after_results=payload.get("after") or {},
        rejected_jsonl=args.rejected_jsonl,
        rejected_required=args.rejected_jsonl is not None,
        max_ops=args.max_ops,
    )
    print(json.dumps(rep, indent=2))
    return 0 if rep["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
