#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build a video's QA checklist from the skills it uses (markdown plus JSON).

Every skill declares its own QA items in <skill dir>/qa.yaml (schema: docs/skill-map/QA_SCHEMA.md). This tool:
  1. takes a plan (templates/*/plan.yaml: "skills_used" plus derived and explicit "features") or --skills/--features,
  2. always includes the base skill's items (video-qa-gate) plus each used skill's items whose "when" conditions hold,
  3. de-duplicates by dedupe_key (strictest severity wins, mechanical beats manual, sources are merged),
  4. resolves every threshold from shared/house-standards.json (no number is written in a qa.yaml),
  5. writes markdown and JSON.

Usage:
  build_qa_checklist.py --plan PLAN.yaml [--out-md FILE] [--out-json FILE]
  build_qa_checklist.py --skills a,b,c [--features x,y] [--out-md FILE] [--out-json FILE]
  build_qa_checklist.py --validate-all        # every qa.yaml in the tree is schema-valid (CI)
  build_qa_checklist.py --list-features
Exit 0 = built (warnings may print), 1 = invalid declaration, unknown skill or missing declaration, 2 = bad usage.
Stdlib plus PyYAML. It never renders, uploads or publishes anything.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_ID = "video-producer/skill-qa/v1"
OUT_SCHEMA_ID = "video-producer/qa-checklist/v1"
BASE_SKILL = "video-qa-gate"
SEVERITIES = ("blocker", "major", "minor")
KINDS = ("mechanical", "manual")
STAGES = ("plan", "script", "voice", "aroll", "broll", "captions", "compose", "render", "qa", "deliver", "rights")
LAYERS = ("input", "static", "unit", "smoke", "metric", "review", "final")
STATUSES = ("active", "pending")
OPS = ("==", "<=", ">=", "<", ">", "between")
ITEM_KEYS = {"id", "title", "description", "kind", "severity", "stage", "layer", "check", "manual", "thresholds", "when_any", "when_all",
             "unless", "dedupe_key", "source", "status"}
DOC_KEYS = {"schema", "skill", "status", "items", "none", "note", "features"}
RULE_KEYS = {"template_prefix", "path", "truthy", "nonempty", "equals", "token"}
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*\.[a-z0-9][a-z0-9_.-]*$")
KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]*$")
HOUSE_PATH = ROOT / "shared/house-standards.json"
FEATURES_PATH = ROOT / "shared/qa-features.json"
MANIFEST_PATH = ROOT / "docs/skill-map/skills.manifest.json"


def load_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def load_yaml(p: Path):
    import yaml  # PyYAML (pinned in requirements-lock.txt)
    return yaml.safe_load(p.read_text(encoding="utf-8"))


def house_get(house: dict, key: str):
    node = house
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            raise KeyError(key)
        node = node[part]
    return node


def plan_get(plan: dict, path: str, default=None):
    node = plan
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return default
        node = node[part]
    return node


def skill_dirs(root: Path = ROOT) -> dict[str, Path]:
    """Skill name -> folder, wherever it lives (skills/<name>, skills/<category>/<name>, brands/<brand>/<name>)."""
    out: dict[str, Path] = {}
    for base in ("skills", "brands"):
        b = root / base
        if b.is_dir():
            for md in sorted(b.rglob("SKILL.md")):
                out.setdefault(md.parent.name, md.parent)
    return out


def resolve_script(ref: str, dirs: dict[str, Path], root: Path = ROOT) -> Path | None:
    """'skill:NAME/rel/path' (survives folder moves) or 'repo:rel/path' from the repo root."""
    if ref.startswith("skill:"):
        name, _, rel = ref[len("skill:"):].partition("/")
        d = dirs.get(name)
        return (d / rel) if d and rel else None
    if ref.startswith("repo:"):
        return root / ref[len("repo:"):]
    return None


def load_registry(root: Path = ROOT) -> dict:
    """Feature tags: shared/qa-features.json plus any tags a skill registers in its own qa.yaml (features: block)."""
    reg = dict(load_json(FEATURES_PATH)["features"])
    for name, p in sorted(find_decls(root).items()):
        for tag, spec in ((load_yaml(p) or {}).get("features") or {}).items():
            if tag in reg:
                raise ValueError(f"feature tag {tag!r} registered twice (second time in {name}/qa.yaml)")
            reg[tag] = spec
    return reg


def validate_features(feats, w: str) -> list[str]:
    errs = []
    if not isinstance(feats, dict):
        return [f"{w}: features must be a mapping of tag -> spec"]
    for tag, spec in feats.items():
        if not (isinstance(tag, str) and KEY_RE.match(tag)):
            errs.append(f"{w}: feature tag {tag!r} must match {KEY_RE.pattern}")
        if not (isinstance(spec, dict) and isinstance(spec.get("description"), str) and spec["description"].strip()):
            errs.append(f"{w}: feature {tag!r} needs a description")
            continue
        for k, v in spec.items():
            if k == "description":
                continue
            if k not in ("derive_any", "derive_all") or not isinstance(v, list):
                errs.append(f"{w}: feature {tag!r}: unknown or non-list key {k!r}")
                continue
            for rule in v:
                if not isinstance(rule, dict) or not set(rule) <= RULE_KEYS or not (("template_prefix" in rule) or ("path" in rule and len(rule) == 2)):
                    errs.append(f"{w}: feature {tag!r}: bad derive rule {rule!r}")
    return errs


# ----- feature derivation (data-driven: shared/qa-features.json) -----

def _tokens(v) -> set[str]:
    return set(re.split(r"[^a-z0-9]+", str(v).lower())) - {""}


def rule_matches(plan: dict, rule: dict) -> bool:
    if "template_prefix" in rule:
        return str(plan.get("template", "")).startswith(rule["template_prefix"])
    v = plan_get(plan, rule["path"])
    if "truthy" in rule:
        return bool(v) is bool(rule["truthy"])
    if "nonempty" in rule:
        return (v not in (None, "", [], {}, False)) is bool(rule["nonempty"])
    if "equals" in rule:
        return v == rule["equals"]
    if "token" in rule:
        return v is not None and rule["token"] in _tokens(v)
    raise ValueError(f"unknown derive rule {rule!r}")


def derive_features(plan: dict, registry: dict) -> set[str]:
    feats: set[str] = set()
    for name, spec in registry.items():
        anys, alls = spec.get("derive_any", []), spec.get("derive_all", [])
        if not anys and not alls:
            continue
        if (not anys or any(rule_matches(plan, r) for r in anys)) and (not alls or all(rule_matches(plan, r) for r in alls)):
            feats.add(name)
    for f in plan.get("features") or []:
        feats.add(f)
    return feats


# ----- declarations -----

def validate_decl(doc, path: Path, house: dict, registry: dict, dirs: dict[str, Path], root: Path = ROOT) -> list[str]:
    errs: list[str] = []
    w = str(path.relative_to(root)) if path.is_absolute() and root in path.parents else str(path)

    def e(msg: str) -> None:
        errs.append(f"{w}: {msg}")

    if not isinstance(doc, dict):
        return [f"{w}: not a mapping"]
    for k in doc:
        if k not in DOC_KEYS:
            e(f"unknown top-level key {k!r}")
    if doc.get("schema") != SCHEMA_ID:
        e(f"schema must be {SCHEMA_ID}")
    if doc.get("skill") != path.parent.name:
        e(f"skill {doc.get('skill')!r} must equal the folder name {path.parent.name!r}")
    if doc.get("status", "active") not in STATUSES:
        e(f"status must be one of {STATUSES}")
    if "features" in doc:
        errs += validate_features(doc["features"], w)
    items, none = doc.get("items"), doc.get("none")
    if none is not None:
        if not (isinstance(none, str) and len(none.strip()) >= 20):
            e("none must be a sentence (at least 20 characters) saying why the skill has no QA items")
        if items:
            e("a skill declares either none or items, not both")
        return errs
    if not isinstance(items, list) or not items:
        e("declare items (a non-empty list) or none: <reason>")
        return errs
    seen: set[str] = set()
    for i, it in enumerate(items):
        iid = it.get("id") if isinstance(it, dict) else None
        tag = f"item {iid or i}"
        if not isinstance(it, dict):
            e(f"{tag}: not a mapping")
            continue
        for k in it:
            if k not in ITEM_KEYS:
                e(f"{tag}: unknown key {k!r}")
        if not (isinstance(iid, str) and ID_RE.match(iid) and iid.startswith(str(doc.get("skill")) + ".")):
            e(f"{tag}: id must look like <skill>.<name> and start with the skill name")
        if iid in seen:
            e(f"{tag}: duplicate id in this file")
        seen.add(iid)
        for k in ("title", "description"):
            if not (isinstance(it.get(k), str) and it[k].strip()):
                e(f"{tag}: {k} is required")
        if it.get("severity") not in SEVERITIES:
            e(f"{tag}: severity must be one of {SEVERITIES}")
        if it.get("stage", "qa") not in STAGES:
            e(f"{tag}: stage must be one of {STAGES}")
        if "layer" in it and it.get("layer") not in LAYERS:
            e(f"{tag}: layer must be one of {LAYERS}")
        if it.get("status", "active") not in STATUSES:
            e(f"{tag}: status must be one of {STATUSES}")
        kind = it.get("kind")
        if kind not in KINDS:
            e(f"{tag}: kind must be one of {KINDS}")
        elif kind == "mechanical":
            ck = it.get("check") or {}
            ref = ck.get("script")
            if not isinstance(ref, str) or not ref:
                e(f"{tag}: mechanical items need check.script ('skill:NAME/rel/path' or 'repo:rel/path')")
            else:
                p = resolve_script(ref, dirs, root)
                if p is None or not p.exists():
                    e(f"{tag}: check.script {ref!r} does not resolve to a file")
            if not (isinstance(ck.get("pass"), str) and ck["pass"].strip()):
                e(f"{tag}: check.pass (what counts as a pass, for example 'exit code 0') is required")
            if "manual" in it:
                e(f"{tag}: a mechanical item must not carry a manual block")
        elif kind == "manual":
            mn = it.get("manual") or {}
            for k in ("how", "evidence"):
                if not (isinstance(mn.get(k), str) and mn[k].strip()):
                    e(f"{tag}: manual.{k} is required")
            if "check" in it:
                e(f"{tag}: a manual item must not carry a check block")
        for th in it.get("thresholds") or []:
            try:
                val = house_get(house, th.get("key", ""))
            except KeyError:
                e(f"{tag}: threshold key {th.get('key')!r} is not in shared/house-standards.json")
                continue
            if th.get("op") not in OPS:
                e(f"{tag}: threshold op must be one of {OPS}")
            elif th["op"] == "between" and not (isinstance(val, list) and len(val) == 2):
                e(f"{tag}: op between needs a house key that holds [low, high]")
            elif th["op"] != "between" and isinstance(val, (dict, list)):
                e(f"{tag}: threshold key {th['key']!r} is not a scalar")
            for k in th:
                if k not in ("key", "op", "label"):
                    e(f"{tag}: unknown threshold key {k!r}")
        for k in ("when_any", "when_all", "unless"):
            for f in it.get(k) or []:
                if f not in registry:
                    e(f"{tag}: feature {f!r} in {k} is not registered in shared/qa-features.json")
        if "dedupe_key" in it and not (isinstance(it["dedupe_key"], str) and KEY_RE.match(it["dedupe_key"])):
            e(f"{tag}: dedupe_key must match {KEY_RE.pattern}")
    return errs


def find_decls(root: Path = ROOT, dirs: dict[str, Path] | None = None) -> dict[str, Path]:
    dirs = dirs if dirs is not None else skill_dirs(root)
    return {n: d / "qa.yaml" for n, d in dirs.items() if (d / "qa.yaml").is_file()}


def applies(item: dict, feats: set[str]) -> bool:
    if item.get("status", "active") != "active":
        return False
    if any(f not in feats for f in item.get("when_all") or []):
        return False
    wa = item.get("when_any") or []
    if wa and not any(f in feats for f in wa):
        return False
    return not any(f in feats for f in item.get("unless") or [])


def resolve_thresholds(item: dict, house: dict) -> list[dict]:
    out = []
    for th in item.get("thresholds") or []:
        out.append({"key": th["key"], "op": th["op"], "label": th.get("label", th["key"]), "value": house_get(house, th["key"])})
    return out


def fmt_threshold(t: dict) -> str:
    if t["op"] == "between":
        lo, hi = t["value"]
        return f"{t['label']} between {lo} and {hi} (house key {t['key']})"
    return f"{t['label']} {t['op']} {t['value']} (house key {t['key']})"


def build(skills: list[str], feats: set[str], house: dict, registry: dict, plan_vars: dict | None = None,
          root: Path = ROOT) -> dict:
    dirs = skill_dirs(root)
    decls = find_decls(root, dirs)
    pending_names: set[str] = set()
    if MANIFEST_PATH.is_file():
        pending_names = {c["name"] for c in load_json(MANIFEST_PATH).get("pending_components", [])}
    order = [BASE_SKILL] + [s for s in skills if s != BASE_SKILL]
    errors: list[str] = []
    unregistered: list[str] = []
    none_skills: dict[str, str] = {}
    raw: list[dict] = []
    for name in order:
        if name not in dirs:
            (unregistered if name in pending_names else errors).append(
                name if name in pending_names else f"skill {name!r} is neither in the tree nor a pending component")
            continue
        p = decls.get(name)
        if p is None:
            errors.append(f"skill {name!r} has no qa.yaml (declare items or none: <reason>)")
            continue
        doc = load_yaml(p)
        errs = validate_decl(doc, p, house, registry, dirs, root)
        if errs:
            errors += errs
            continue
        if doc.get("none"):
            none_skills[name] = doc["none"]
            continue
        for it in doc["items"]:
            if applies(it, feats):
                raw.append({**it, "_skill": name, "_script": resolve_script((it.get("check") or {}).get("script", ""), dirs, root)})
    groups: dict[str, list[dict]] = {}
    for it in raw:
        groups.setdefault(it.get("dedupe_key") or it["id"], []).append(it)
    merged = []
    for key, grp in groups.items():
        rep = sorted(grp, key=lambda g: (-(len(SEVERITIES) - SEVERITIES.index(g["severity"])), g["kind"] != "mechanical"))[0]
        ths: dict[tuple, dict] = {}
        for g in grp:
            for t in resolve_thresholds(g, house):
                ths.setdefault((t["key"], t["op"]), t)
        rel = None
        if rep.get("_script") is not None:
            try:
                rel = str(rep["_script"].relative_to(root))
            except ValueError:
                rel = str(rep["_script"])
        args = (rep.get("check") or {}).get("args", "")
        for k, v in (plan_vars or {}).items():
            args = args.replace("{" + k + "}", str(v))
        merged.append({
            "id": rep["id"], "dedupe_key": key, "title": rep["title"], "description": rep["description"], "kind": rep["kind"],
            "severity": rep["severity"], "stage": rep.get("stage", "qa"),
            "check": ({"script": rel, "args": args, "pass": rep["check"]["pass"]} if rep["kind"] == "mechanical" else None),
            "manual": rep.get("manual") if rep["kind"] == "manual" else None,
            "thresholds": list(ths.values()), "sources": sorted({g["_skill"] for g in grp}),
            "also_declared_as": sorted({g["id"] for g in grp} - {rep["id"]}),
            "base": any(g["_skill"] == BASE_SKILL for g in grp), "source": rep.get("source"),
        })
    merged.sort(key=lambda m: (STAGES.index(m["stage"]), SEVERITIES.index(m["severity"]), m["id"]))
    return {"schema": OUT_SCHEMA_ID, "base_skill": BASE_SKILL, "skills": order, "features": sorted(feats), "items": merged,
            "none_skills": none_skills, "unregistered": sorted(set(unregistered)), "errors": errors,
            "counts": {"items": len(merged), "mechanical": sum(m["kind"] == "mechanical" for m in merged),
                       "manual": sum(m["kind"] == "manual" for m in merged),
                       "blocker": sum(m["severity"] == "blocker" for m in merged)}}


def to_markdown(res: dict, title: str) -> str:
    L = [f"# QA checklist: {title}", "",
         "Generated by shared/scripts/build_qa_checklist.py. Do not edit by hand: change a skill's qa.yaml or the plan's skills_used and rebuild.",
         "", f"Skills: {', '.join(res['skills'])}", f"Features: {', '.join(res['features']) or 'none'}",
         f"Items: {res['counts']['items']} ({res['counts']['mechanical']} mechanical, {res['counts']['manual']} manual, {res['counts']['blocker']} blockers). "
         "A render is shown only after every box is ticked, or its failure is written next to it.", ""]
    cur = None
    for m in res["items"]:
        if m["stage"] != cur:
            cur = m["stage"]
            L += ["", f"## {cur}", ""]
        tag = ", ".join((["base gate"] if m["base"] else []) + [s for s in m["sources"] if s != BASE_SKILL])
        L.append(f"- [ ] **[{m['severity']}] {m['title']}** ({m['kind']}; {tag}; `{m['id']}`)")
        L.append(f"  - {m['description']}")
        if m["check"]:
            L.append(f"  - Run: `{m['check']['script']} {m['check']['args']}`; pass = {m['check']['pass']}")
        if m["manual"]:
            L.append(f"  - How: {m['manual']['how']} Evidence: {m['manual']['evidence']}")
        for t in m["thresholds"]:
            L.append(f"  - Limit: {fmt_threshold(t)}")
    if res["none_skills"]:
        L += ["", "## Skills used with no QA items (declared none)", ""] + [f"- {k}: {v}" for k, v in sorted(res["none_skills"].items())]
    if res["unregistered"]:
        L += ["", "## Pending skills (not merged yet, no QA items registered)", ""] + [f"- {k}" for k in res["unregistered"]]
    return "\n".join(L) + "\n"


def plan_vars(plan: dict, plan_path: str) -> dict:
    return {"final": plan_get(plan, "render.final", "FINAL.mp4"), "report": plan_get(plan, "qa.report", "qa_report.txt"),
            "plan": plan_path, "duration_s": plan_get(plan, "timing.total_s", "DURATION_S"),
            "words_json": plan_get(plan, "captions.words_json", "WORDS.json")}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--plan")
    ap.add_argument("--skills")
    ap.add_argument("--features", default="")
    ap.add_argument("--out-md")
    ap.add_argument("--out-json")
    ap.add_argument("--validate-all", action="store_true")
    ap.add_argument("--list-features", action="store_true")
    a = ap.parse_args(argv)
    house, registry = load_json(HOUSE_PATH), load_registry()
    if a.list_features:
        for k, v in registry.items():
            print(f"{k}: {v['description']}")
        return 0
    if a.validate_all:
        dirs = skill_dirs()
        decls = find_decls(ROOT, dirs)
        errs = [f"{n}: no qa.yaml" for n in dirs if n not in decls]
        for n, p in decls.items():
            errs += validate_decl(load_yaml(p), p, house, registry, dirs)
        ids: dict[str, str] = {}
        for n, p in decls.items():
            for it in (load_yaml(p) or {}).get("items") or []:
                if it.get("id") in ids and ids[it["id"]] != n:
                    errs.append(f"duplicate id {it['id']} in {ids[it['id']]} and {n}")
                ids[it.get("id")] = n
        for e in errs:
            print("ERROR", e)
        print(f"qa declarations: {len(decls)} files, {len(errs)} errors")
        return 1 if errs else 0
    if a.plan:
        plan = load_yaml(Path(a.plan))
        skills = list(plan.get("skills_used") or [])
        if not skills:
            print("ERROR plan has no skills_used")
            return 1
        feats = derive_features(plan, registry)
        pv, title = plan_vars(plan, a.plan), f"{plan_get(plan, 'episode.id', '?')} ({plan.get('template')})"
    elif a.skills:
        skills = [s for s in a.skills.split(",") if s]
        feats = {f for f in a.features.split(",") if f}
        pv, title = {}, "ad hoc"
    else:
        ap.print_usage()
        return 2
    bad = sorted(f for f in feats if f not in registry)
    if bad:
        print(f"ERROR unknown features {bad} (register them in shared/qa-features.json)")
        return 1
    res = build(skills, feats, house, registry, pv)
    for w in res["unregistered"]:
        print(f"WARN  {w}: pending skill, no QA items registered yet", file=sys.stderr)
    for e in res["errors"]:
        print("ERROR", e, file=sys.stderr)
    if res["errors"]:
        return 1
    md = to_markdown(res, title)
    if a.out_md:
        Path(a.out_md).write_text(md, encoding="utf-8")
    if a.out_json:
        Path(a.out_json).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if not a.out_md and not a.out_json:
        sys.stdout.write(md)
    else:
        print(f"checklist: {res['counts']['items']} items -> {a.out_md or ''} {a.out_json or ''}".strip())
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
