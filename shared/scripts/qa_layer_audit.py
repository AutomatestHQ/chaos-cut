#!/usr/bin/env python3
"""List the shift-left holes in the per-skill qa.yaml files: stages with no mechanical item,
stages with one layer, and skills whose items all sit in late stages (docs/skill-map/SHIFT_LEFT.md).

Layer of an item: its optional `layer` key, else manual -> review, stage render/qa/deliver -> final,
otherwise unit. Usage: python3 shared/scripts/qa_layer_audit.py [skills_dir] [--json]
"""
import json
import sys
from pathlib import Path

import yaml

STAGES = ["plan", "script", "voice", "aroll", "broll", "captions", "compose", "render", "qa", "deliver", "rights"]
LATE = {"render", "qa", "deliver"}


def audit(skills):
    rows = {s: {"items": 0, "mechanical": 0, "layers": set()} for s in STAGES}
    late_only, empty = [], []
    for path in sorted(Path(skills).glob("*/qa.yaml")):
        items = [i for i in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("items") or [] if isinstance(i, dict)]
        if not items:
            empty.append(path.parent.name)
            continue
        if all(str(i.get("stage", "qa")) in LATE for i in items):
            late_only.append(path.parent.name)
        for i in items:
            stage = str(i.get("stage", "qa"))
            row = rows.setdefault(stage, {"items": 0, "mechanical": 0, "layers": set()})
            row["items"] += 1
            row["mechanical"] += i.get("kind") == "mechanical"
            row["layers"].add(i.get("layer") or ("review" if i.get("kind") == "manual" else "final" if stage in LATE else "unit"))
    gaps = {s: ("no items" if not r["items"] else "no mechanical item" if not r["mechanical"] else "one layer")
            for s, r in rows.items() if not r["items"] or not r["mechanical"] or len(r["layers"]) < 2}
    return {"stages": {s: {**r, "layers": sorted(r["layers"])} for s, r in rows.items()}, "gaps": gaps,
            "late_only_skills": late_only, "skills_without_items": empty}


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--json"]
    out = audit(args[0] if args else Path(__file__).resolve().parents[2] / "skills")
    if "--json" in sys.argv:
        print(json.dumps(out, indent=2))
    else:
        for s, r in out["stages"].items():
            print(f"{s:9} items={r['items']:3} mechanical={r['mechanical']:3} layers={','.join(r['layers']) or '-'}")
        print("gaps:", out["gaps"])
        print("skills with only late-stage items:", ", ".join(out["late_only_skills"]) or "none")
        print("skills declaring none:", ", ".join(out["skills_without_items"]) or "none")
