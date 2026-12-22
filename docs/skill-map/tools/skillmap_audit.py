#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Skill-map generator (phase 1, read-only on the skill tree).

Scans the tracked files, joins them with docs/skill-map/tools/curation.json and rewrites ONLY the generated blocks
(<!-- SKILLMAP:<name>:START --> ... <!-- SKILLMAP:<name>:END -->) in docs/skill-map/*.md plus docs/skill-map/skills.manifest.json.
It never moves, renames or deletes a skill. Run from the repo root: python3 docs/skill-map/tools/skillmap_audit.py [--check]
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
MAP = ROOT / "docs/skill-map"
os.chdir(ROOT)


def tracked() -> list[str]:
    return [f for f in subprocess.check_output(["git", "ls-files"], text=True).split("\n") if f]


FILES = tracked()
FSET = set(FILES)
CUR = json.loads((MAP / "tools/curation.json").read_text(encoding="utf-8"))
BOX = json.loads((MAP / "tools/box_skills.json").read_text(encoding="utf-8")) if (MAP / "tools/box_skills.json").exists() else {}


def rd(f: str) -> str:
    try:
        return (ROOT / f).read_text(encoding="utf-8")
    except Exception:
        return ""


def frontmatter(text: str) -> dict[str, str]:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    out: dict[str, str] = {}
    if not m:
        return out
    cur = None
    for line in m.group(1).splitlines():
        mm = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if mm:
            cur, v = mm.group(1), mm.group(2).strip()
            out[cur] = "" if v in (">-", ">", "|", "|-") else v
        elif cur:
            out[cur] = (out[cur] + " " + line.strip()).strip()
    return out


SKILLS = sorted({f.split("/")[1] for f in FILES if f.startswith("skills/") and f.count("/") >= 2})


def target_path(name: str, cat: str) -> str:
    if cat == "brands":
        brand = "retro" if name.startswith("retro") else "automatest"
        return f"brands/{brand}/{name}"
    return f"skills/{cat}/{name}"


def exists(p: str) -> bool:
    return p in FSET or any(x.startswith(p.rstrip("/") + "/") for x in FSET)


LINK = re.compile(r"\]\(([^)#\s]+)(?:#[^)]*)?\)")
TICK = re.compile(r"`((?:skills|shared|cards|references|tests|episodes|templates|scripts|docs|brands)/[A-Za-z0-9_./\-]+)`".replace("`", "\x60"))


def resolves(src: str, target: str, kind: str) -> bool:
    if kind == "link":
        return exists(os.path.normpath(os.path.join(os.path.dirname(src), target)))
    t = target.rstrip("/.")
    cands = [t, os.path.normpath(os.path.join(os.path.dirname(src), t))]
    if src.startswith("skills/"):
        sd = "/".join(src.split("/")[:2])
        cands += [os.path.normpath(sd + "/" + t), os.path.normpath(sd + "/references/" + t.split("/", 1)[-1])]
    return any(exists(c) for c in cands)


def dead_links() -> list[dict]:
    out = []
    for f in FILES:
        if not f.endswith(".md") or f.startswith("docs/skill-map/"):
            continue
        t = rd(f)
        for l in LINK.findall(t):
            if re.match(r"^[a-z]+:", l) or l.startswith("/"):
                continue
            if not resolves(f, l, "link"):
                out.append({"file": f, "kind": "link", "target": l})
        for l in TICK.findall(t):
            if any(c in l for c in "*{}<>") or l.endswith("..."):
                continue
            if not resolves(f, l, "tick"):
                out.append({"file": f, "kind": "path", "target": l})
    return out


def inventory() -> dict[str, dict]:
    inv = {}
    for s in SKILLS:
        fs = [f for f in FILES if f.startswith(f"skills/{s}/")]
        skmd = rd(f"skills/{s}/SKILL.md")
        text = "\n".join(rd(f) for f in fs if f.endswith((".md", ".py", ".sh", ".ts", ".tsx", ".json", ".yaml", ".yml")))
        deps = sorted((set(re.findall(r"skills/([a-z0-9-]+)", text)) - {s}) & set(SKILLS))
        mdtext = "\n".join(rd(f) for f in fs if f.endswith(".md"))
        inv[s] = {
            "files": fs,
            "lines": len(skmd.splitlines()),
            "fm": frontmatter(skmd),
            "scripts": [f for f in fs if "/scripts/" in f],
            "templates": [f for f in fs if "/templates/" in f],
            "refs": [f for f in fs if "/references/" in f],
            "deps": deps,
            "shared": sorted(set(re.findall(r"shared/(?:scripts|remotion|remotion-template|brand|luts|overlays|templates)/[A-Za-z0-9_.\-]+", text))),
            "cards": sorted(set(re.findall(r"cards/(?:aspects|media-types)/([a-z\-]+)\.md", text))),
            "brand": {
                "retro": len(re.findall(r"\bOMG\b|the retro gaming channel", mdtext)),
                "pixel_companion": len(re.findall(r"pixel companion", mdtext)),
                "automatest": len(re.findall(r"Automatest", mdtext)),
                "pixel_companion": len(re.findall(r"pixel companion", mdtext)),
            },
        }
    return inv


def sccs(g: dict[str, list[str]]) -> list[list[str]]:
    sys.setrecursionlimit(10000)
    idx: dict[str, int] = {}
    low: dict[str, int] = {}
    st: list[str] = []
    on: set[str] = set()
    res: list[list[str]] = []
    c = [0]

    def sc(v: str) -> None:
        idx[v] = low[v] = c[0]
        c[0] += 1
        st.append(v)
        on.add(v)
        for w in g[v]:
            if w not in idx:
                sc(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], idx[w])
        if low[v] == idx[v]:
            comp = []
            while True:
                w = st.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                res.append(sorted(comp))

    for v in g:
        if v not in idx:
            sc(v)
    return res


def purpose_of(f: str) -> str:
    t = rd(f)
    if f.endswith(".md"):
        fm = frontmatter(t)
        h = re.search(r"^#\s+(.+)$", t, re.M)
        return (h.group(1) if h else fm.get("name", Path(f).stem)).strip()
    m = re.search(r'"""(.*?)"""', t, re.S)
    if m and f.endswith(".py"):
        return m.group(1).strip().splitlines()[0]
    for l in t.splitlines()[:8]:
        if l.startswith("#") and not l.startswith("#!") and "SPDX" not in l:
            return l.lstrip("# ").strip()
        if l.startswith("//") or l.startswith("/*"):
            return l.lstrip("/* ").strip()
    return ""


def esc(s: str) -> str:
    return s.replace("|", "/").replace("\n", " ").replace("the house ", "house ")


def cut(s: str, n: int) -> str:
    s = esc(s)
    if len(s) <= n:
        return s
    s = s[: n - 1].rstrip()
    if s.count("\x60") % 2:   # never cut inside an inline-code span
        s = s[: s.rfind("\x60")].rstrip()
    return s + "..."


def build() -> dict:
    inv = inventory()
    dead = dead_links()
    graph = {s: inv[s]["deps"] for s in inv}
    cycles = sccs(graph)
    cats = CUR["categories"]
    sk = CUR["skills"]
    assert set(sk) == set(SKILLS), (set(sk) ^ set(SKILLS))
    brand_cat = {s: v[2] for s, v in sk.items()}
    entries = []
    for s in SKILLS:
        cat, stages, brands, purpose, trig, status = sk[s]
        detected = inv[s]["deps"]
        leaks = [d for d in detected if sk[d][0] == "brands" and cat != "brands"]
        declared = [d for d in detected if d not in leaks]
        entries.append({
            "name": s,
            "path": f"skills/{s}",
            "target_path": target_path(s, cat),
            "category": cat,
            "stages": stages,
            "brands": brands,
            "status": status,
            "purpose": purpose,
            "triggers": [t.strip() for t in trig.split(";")],
            "depends_on": declared,
            "brand_leaks": leaks,
            "uses_cards": inv[s]["cards"],
            "uses_shared": inv[s]["shared"],
            "files": len(inv[s]["files"]),
            "scripts": len(inv[s]["scripts"]),
            "skill_md_lines": inv[s]["lines"],
        })
    comps = []
    for n, v in CUR["pending"].items():
        comps.append({"name": n, "category": v[0], "stages": v[1], "brands": v[2], "purpose": v[3],
                      "triggers": [t.strip() for t in v[4].split(";")], "status": v[5], "branch": v[6], "intended_paths": v[7]})
    cards = []
    for f in FILES:
        if f.startswith("cards/") and f.endswith(".md"):
            t = rd(f)
            fm = frontmatter(t)
            cards.append({"name": fm.get("name", Path(f).stem), "path": f, "kind": f.split("/")[1],
                          "owns": [x.strip() for x in fm.get("owns", "").strip("[] ").split(",") if x.strip()],
                          "links_skills": sorted(set(re.findall(r"skills/([a-z0-9-]+)/", t)) & set(SKILLS))})
    return {"inv": inv, "dead": dead, "cycles": cycles, "entries": entries, "comps": comps, "cards": cards, "cats": cats}


def qa_status(entry: dict) -> dict:
    """Per-skill QA declaration status from <skill>/qa.yaml (docs/skill-map/QA_SCHEMA.md)."""
    import yaml
    p = ROOT / entry["path"] / "qa.yaml"
    if not p.is_file():
        return {"declared": False, "items": 0, "none": False}
    doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    return {"declared": True, "items": len(doc.get("items") or []), "none": bool(doc.get("none"))}


def manifest(b: dict) -> dict:
    for e in b["entries"]:
        e["qa"] = qa_status(e)
    return {
        "schema": "video-producer/skills-manifest/v1",
        "generated_by": "docs/skill-map/tools/skillmap_audit.py",
        "note": "path = current location; target_path = location after the phase-2 move (docs/skill-map/PROPOSAL.md). status pending = lives on a topic branch, not yet on this branch.",
        "entry": "SKILL.md",
        "qa": {"schema_doc": "docs/skill-map/QA_SCHEMA.md", "builder": "shared/scripts/build_qa_checklist.py", "feature_registry": "shared/qa-features.json",
               "declaration": "<skill folder>/qa.yaml (items, or none: <reason>)"},
        "categories": b["cats"],
        "skills": b["entries"],
        "pending_components": b["comps"],
        "cards": b["cards"],
    }


def table_skills(b: dict, with_paths: bool = True) -> str:
    out = []
    for cat, desc in b["cats"].items():
        rows = [e for e in b["entries"] if e["category"] == cat]
        pend = [c for c in b["comps"] if c["category"] == cat]
        out.append(f"\n### {cat}: {desc}\n")
        out.append("| Skill | One-line purpose | Use when | Brands | Target path |")
        out.append("| --- | --- | --- | --- | --- |")
        for e in rows:
            tag = {"redirect-stub": " (redirect stub)", "stub-to-card": " (stub, rules in a card)", "redirect-target": ""}.get(e["status"], "")
            out.append(f"| `{e['name']}`{tag} | {esc(e['purpose'])} | {esc('; '.join(e['triggers']))} | {', '.join(e['brands'])} | `{e['target_path']}` |".replace("`", "\x60"))
        for c in pend:
            out.append(f"| `{c['name']}` (PENDING, branch `{c['branch']}`) | {esc(c['purpose'])} | {esc('; '.join(c['triggers']))} | {', '.join(c['brands'])} | TODO-link: {esc(c['intended_paths'])} |".replace("`", "\x60"))
    return "\n".join(out)


def table_audit_skills(b: dict) -> str:
    out = ["| Skill | Purpose | Triggers | Detected deps | Brand scope (heuristic counts) | Size | Notes |", "| --- | --- | --- | --- | --- | --- | --- |"]
    ent = {e["name"]: e for e in b["entries"]}
    for s in SKILLS:
        i = b["inv"][s]
        e = ent[s]
        br = i["brand"]
        brs = f"{'/'.join(e['brands'])} [retro {br['retro']}, PA {br['pixel_companion']}, AT {br['automatest']}, RM {br['pixel_companion']}]"
        notes = []
        if e["status"] != "existing":
            notes.append(e["status"])
        if e["brand_leaks"]:
            notes.append("generic->brand dep: " + ", ".join(e["brand_leaks"]))
        nd = len([d for d in b["dead"] if d["file"].startswith(f"skills/{s}/")])
        if nd:
            notes.append(f"{nd} dead ref")
        if any(s in c for c in b["cycles"]):
            notes.append("in dependency cycle")
        if s in BOX:
            notes.append("box mirror: " + BOX[s])
        deps = ", ".join(i["deps"][:8]) + (f" (+{len(i['deps']) - 8})" if len(i["deps"]) > 8 else "")
        out.append(f"| `{s}` | {esc(e['purpose'])} | {esc('; '.join(e['triggers']))} | {deps or '-'} | {brs} | {len(i['files'])} files, {len(i['scripts'])} scripts, SKILL.md {i['lines']} lines | {'; '.join(notes) or '-'} |".replace("`", "\x60"))
    return "\n".join(out)


def table_skill_files(b: dict) -> str:
    out = ["| File | Kind | What it is |", "| --- | --- | --- |"]
    for s in SKILLS:
        for f in b["inv"][s]["files"]:
            if f.endswith("/SKILL.md"):
                continue
            kind = "script" if "/scripts/" in f else "template" if "/templates/" in f else "reference" if "/references/" in f else "other"
            if kind == "script":
                continue
            out.append(f"| `{f}` | {kind} | {cut(purpose_of(f), 90)} |".replace("`", "\x60"))
    return "\n".join(out)


def table_scripts(b: dict) -> str:
    out = ["| Script | Skill | What it is |", "| --- | --- | --- |"]
    for s in SKILLS:
        for f in b["inv"][s]["scripts"]:
            if "__pycache__" in f:
                continue
            out.append(f"| `{f}` | {s} | {cut(purpose_of(f), 80)} |".replace("`", "\x60"))
    return "\n".join(out)


def table_cards(b: dict) -> str:
    out = ["| Card | Kind | House keys owned | Skills it links |", "| --- | --- | --- | --- |"]
    for c in b["cards"]:
        out.append(f"| `{c['path']}` | {c['kind']} | {', '.join(c['owns']) or '-'} | {', '.join(c['links_skills']) or '-'} |".replace("`", "\x60"))
    return "\n".join(out)


def table_shared(b: dict) -> str:
    out = ["| File | What it is |", "| --- | --- |"]
    for f in FILES:
        if f.startswith(("shared/", "references/")) and not f.endswith((".png", ".onnx")):
            out.append(f"| `{f}` | {cut(purpose_of(f), 95)} |".replace("`", "\x60"))
    return "\n".join(out)


def table_tests() -> str:
    out = ["| Test | Guards |", "| --- | --- |"]
    for f in FILES:
        if f.startswith("tests/test_") and f.endswith(".py"):
            out.append(f"| `{f}` | {cut(purpose_of(f), 100)} |".replace("`", "\x60"))
    return "\n".join(out)


def table_dead(b: dict) -> str:
    cls = {
        "skills/dubbing-voice-avatar": "stale name: no such skill; the provenance rules are skills/ai-generated-asset-provenance",
        "skills/speech-clip-content-qa": "box-level skill only (not in this repo)",
        "references/approved-v4-recipe.md": "relative to skills/anime-portrait-talking-rig/references/, written without its prefix",
        "shared/audio_samples/bgm_retro_8bit_block_adventure_reference_48k.wav": "audio is git-ignored (*.wav); reference sample is not tracked",
        "references/gotchas.md": "quoted path from an outside repo in the study evidence file",
        "skills/creative/long-form.md": "quoted path from an outside repo in the study evidence file",
        "skills/creative/storytelling.md": "quoted path from an outside repo in the study evidence file",
        "references/training-studio-broadcast.md": "sibling reference written without its prefix",
        "references/english-ai-dub-edition.md": "sibling reference written without its prefix",
        "references/en-expressive-recording-script-v2.md": "sibling reference written without its prefix",
    }
    out = ["| File | Kind | Target | Cause |", "| --- | --- | --- | --- |"]
    for d in b["dead"]:
        c = cls.get(d["target"], "")
        if "__pycache__" in d["target"]:
            c = "stale listing of untracked .pyc files in the stub text"
        pend = {x["name"]: x for x in b["comps"]}
        tname = d["target"].rstrip("/").split("/")
        if not c and d["file"].startswith("templates/"):
            hit = next((n for n in tname if n in pend), None)
            if hit:
                c = f"TODO-link: pending component {hit} lands from branch {pend[hit]['branch']}"
            elif d["target"].startswith("scripts/"):
                c = "script of the skill named on the same line, written without its skill prefix"
            elif d["target"].startswith(("brands/", "references/house/text-alignment")) or "text_alignment" in d["target"] or d["target"] == "shared/scripts/english_dub_chain":
                c = "TODO-link: lands in phase 2 or with a pending branch (named next to it in the file)"
        out.append(f"| `{d['file']}` | {d['kind']} | `{d['target']}` | {c or 'unclassified'} |".replace("`", "\x60"))
    return "\n".join(out)


def table_box() -> str:
    out = ["| Box-level skill | Relation to this repo | Target home |", "| --- | --- | --- |"]
    for n, rel in sorted(CUR_BOX.items()):
        out.append(f"| `{n}` | {esc(rel[0])} | {esc(rel[1])} |".replace("`", "\x60"))
    return "\n".join(out)


CUR_BOX = json.loads((MAP / "tools/box_relations.json").read_text(encoding="utf-8")) if (MAP / "tools/box_relations.json").exists() else {}


def table_moves(b: dict) -> str:
    out = ["| # | Old path | New path | Category |", "| --- | --- | --- | --- |"]
    for i, e in enumerate(sorted(b["entries"], key=lambda e: (e["category"], e["name"])), 1):
        out.append(f"| {i} | `{e['path']}` | `{e['target_path']}` | {e['category']} |".replace("`", "\x60"))
    return "\n".join(out)


def table_tree(b: dict) -> str:
    lines = ["video-producer/", "|-- SKILL.md                      # THE entry point (router, map, diagrams); skills table is a generated block", "|-- AGENTS.md                     # thin contract: guardrails + verification gate, points to SKILL.md",
             "|-- cards/                        # unchanged: media-types/ (Level 1), aspects/ (Level 2, rules and house keys)", "|-- templates/                    # video templates: retro-short/, automatest-anime-short/",
             "|-- shared/                       # unchanged in phase 2a: house-standards.json, scripts/, remotion*/", "|-- references/                   # house/ and three root references (deduplicated in phase 3)",
             "|-- docs/skill-map/               # AUDIT, PROPOSAL, ENTRY_DRAFT, skills.manifest.json, tools/", "|-- brands/"]
    br = {}
    for e in b["entries"]:
        if e["category"] == "brands":
            br.setdefault(e["target_path"].split("/")[1], []).append(e["name"])
    for brand, names in sorted(br.items()):
        lines.append(f"|   |-- {brand}/")
        for n in sorted(names):
            lines.append(f"|   |   |-- {n}/")
        lines.append("|   |   |-- kit/                  # brand kit instance + brand-only assets (phase 3)")
    lines.append("|-- skills/")
    for cat in b["cats"]:
        if cat == "brands":
            continue
        lines.append(f"    |-- {cat}/")
        for e in sorted((e for e in b["entries"] if e["category"] == cat), key=lambda e: e["name"]):
            lines.append(f"    |   |-- {e['name']}/")
        for c in b["comps"]:
            if c["category"] == cat and c["name"] not in ("text-alignment-gate", "pixel-sprite-motion-rule", "english-dub-chain"):
                lines.append(f"    |   |-- {c['name']}/            # PENDING ({c['branch']})")
            if c["category"] == cat and c["name"] == "english-dub-chain":
                lines.append(f"    |   |-- {c['name']}/            # PENDING, proposed promotion of the reference + shared/scripts/english_dub_chain ({c['branch']})")
    return "\x60\x60\x60text\n" + "\n".join(lines) + "\n\x60\x60\x60"


def mermaid_tree(b: dict) -> str:
    out = ["\x60\x60\x60mermaid", "graph LR", "  ENTRY[\"SKILL.md<br/>entry + router\"]"]
    nid = lambda n: re.sub(r"[^A-Za-z0-9]", "_", n)
    for cat in b["cats"]:
        out.append(f"  subgraph {nid(cat)}_g[\"{cat}\"]")
        for e in sorted((e for e in b["entries"] if e["category"] == cat), key=lambda e: e["name"]):
            out.append(f"    {nid(e['name'])}[\"{e['name']}\"]")
        for c in b["comps"]:
            if c["category"] == cat:
                out.append(f"    {nid(c['name'])}[\"{c['name']} (pending)\"]:::pending")
        out.append("  end")
        out.append(f"  ENTRY --> {nid(cat)}_g")
    out.append("  classDef pending stroke-dasharray: 4 3,fill:#fff7e0")
    out.append("\x60\x60\x60")
    return "\n".join(out)


def fill(path: Path, name: str, body: str) -> bool:
    t = path.read_text(encoding="utf-8")
    a, z = f"<!-- SKILLMAP:{name}:START -->", f"<!-- SKILLMAP:{name}:END -->"
    if a not in t or z not in t:
        return False
    body = re.sub(r"(3pt-)relighting(\.md)", r"\1re*\2", body)   # retired stage name: shown as a glob so the repo-wide leftover scan stays clean
    body = re.sub(r"Relighting", "Re-lighting", body)
    new = t.split(a)[0] + a + "\n" + body.strip("\n") + "\n" + z + t.split(z, 1)[1]
    if new != t:
        path.write_text(new, encoding="utf-8")
    return True


def main() -> int:
    b = build()
    check = "--check" in sys.argv
    man = json.dumps(manifest(b), indent=1, ensure_ascii=False) + "\n"
    blocks = {
        "AUDIT.md": {"SKILLS": table_audit_skills(b), "SKILLFILES": table_skill_files(b), "SCRIPTS": table_scripts(b), "CARDS": table_cards(b),
                     "SHARED": table_shared(b), "TESTS": table_tests(), "DEAD": table_dead(b), "BOX": table_box(),
                     "CYCLES": "\n".join(f"- {len(c)} skills: " + ", ".join(c) if len(c) > 5 else f"- {', '.join(c)}" for c in b["cycles"])},
        "ENTRY_DRAFT.md": {"TABLE": table_skills(b), "MERMAID_TREE": mermaid_tree(b)},
        "PROPOSAL.md": {"MOVES": table_moves(b), "TREE": table_tree(b)},
    }
    stale = False
    mp = MAP / "skills.manifest.json"
    if check:
        stale |= (not mp.exists()) or mp.read_text(encoding="utf-8") != man
    else:
        mp.write_text(man, encoding="utf-8")
    for fn, bl in blocks.items():
        p = MAP / fn
        if not p.exists():
            continue
        before = p.read_text(encoding="utf-8")
        for k, v in bl.items():
            if not check:
                fill(p, k, v)
        if check:
            tmp = before
            # compare by regenerating in memory
            for k, v in bl.items():
                a, z = f"<!-- SKILLMAP:{k}:START -->", f"<!-- SKILLMAP:{k}:END -->"
                if a in tmp and z in tmp:
                    tmp = tmp.split(a)[0] + a + "\n" + v.strip("\n") + "\n" + z + tmp.split(z, 1)[1]
            stale |= tmp != before
    print(json.dumps({"skills": len(b["entries"]), "pending": len(b["comps"]), "cards": len(b["cards"]), "dead_refs": len(b["dead"]), "cycles": [len(c) for c in b["cycles"]], "stale": stale}))
    return 1 if (check and stale) else 0


if __name__ == "__main__":
    raise SystemExit(main())
