#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Pure-stdlib shift-left gate enforcing the L1 SKILL.md description byte budget."""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUDGET_PATH = REPO_ROOT / "shared" / "l1-description-budget.json"
AN_RETRO_RE = re.compile(r"\ban\s+retro\b", re.IGNORECASE)


BLOCK_SCALAR_RE = re.compile(r"^[|>][0-9+-]*$")


def extract_description(md_path: Path) -> str:
    text = md_path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise ValueError(f"{md_path}: missing YAML frontmatter")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise ValueError(f"{md_path}: unterminated YAML frontmatter")
    lines = text[4:end].splitlines()
    for idx, line in enumerate(lines):
        if line.startswith("description:"):
            if idx + 1 < len(lines) and (lines[idx + 1].startswith(" ") or lines[idx + 1].startswith("\t")):
                raise ValueError(f"{md_path}: multi-line indented YAML description forbidden")
            val = line.split(":", 1)[1].strip()
            if not val or BLOCK_SCALAR_RE.match(val):
                raise ValueError(f"{md_path}: multi-line or empty description forbidden")
            if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                return val[1:-1]
            if ": " in val:
                raise ValueError(f"{md_path}: unquoted description contains ': ' mapping separator")
            return val
    raise ValueError(f"{md_path}: missing description field")


def check_budget(repo_root: Path = REPO_ROOT, budget_path: Path = BUDGET_PATH) -> tuple[dict[str, object], list[str]]:
    cfg = json.loads(budget_path.read_text(encoding="utf-8"))
    max_total = int(cfg["max_description_bytes"])
    max_per_skill = int(cfg.get("max_per_skill_bytes", 160))

    skill_files = [repo_root / "SKILL.md", *sorted((repo_root / "skills").glob("*/SKILL.md"))]
    errors: list[str] = []
    total_bytes = 0
    per_skill: dict[str, int] = {}

    for sf in skill_files:
        rel = sf.relative_to(repo_root).as_posix()
        try:
            desc = extract_description(sf)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        b = len(desc.encode("utf-8"))
        total_bytes += b
        per_skill[rel] = b
        if b > max_per_skill:
            errors.append(f"{rel}: description is {b} B > {max_per_skill} B")
        if AN_RETRO_RE.search(desc):
            errors.append(f"{rel}: description contains 'an retro' typo")

    if total_bytes > max_total:
        errors.append(f"total L1 description bytes {total_bytes} > {max_total}")

    report: dict[str, object] = {
        "skill_count": len(skill_files),
        "total_description_bytes": total_bytes,
        "max_description_bytes": max_total,
        "max_per_skill_bytes": max_per_skill,
        "shrink_ratchet_pct": cfg.get("shrink_ratchet_pct", 10),
        "errors": errors,
    }
    return report, errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    ap.add_argument("--budget", type=Path, default=BUDGET_PATH)
    ap.add_argument("--json", action="store_true", help="Print JSON summary")
    args = ap.parse_args(argv)

    report, errors = check_budget(args.repo_root.resolve(), args.budget.resolve())
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"L1 skill budget: {report['total_description_bytes']}/{report['max_description_bytes']} B "
            f"across {report['skill_count']} skills"
        )
    if errors:
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
