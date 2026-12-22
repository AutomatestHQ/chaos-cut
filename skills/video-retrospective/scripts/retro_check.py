#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Check a per-video learning retrospective (skills/video-retrospective) and, with --append, file it.

Usage: retro_check.py RETRO.yaml [--repo ROOT] [--append]
A retro passes when every lesson is routed to ONE owner (a repo file or a house key owned by one aspect card)
as a concrete diff, every QA miss the owner caught becomes a new check, every A/B shown had exactly the
house number of options, stage times are recorded, provisional limits used twice are promoted or retuned,
and the metrics row is complete. --append adds dated lines to the lessons log and one row to the metrics log.
Exit: 0 pass, 1 fail, 2 usage or unreadable input.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import yaml

DIFF_LINE = re.compile(r"^[+-](?![+-]{2})", re.M)


def house(repo: Path) -> dict:
    return json.loads((repo / "shared" / "house-standards.json").read_text(encoding="utf-8"))


def get_key(h: dict, key: str):
    node = h
    for part in key.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    return node


def card_owners(repo: Path, key: str) -> list[str]:
    out = []
    for c in sorted((repo / "cards" / "aspects").glob("*.md")):
        m = re.search(r"^owns:\s*\[(.*?)\]", c.read_text(encoding="utf-8"), re.M)
        owned = [x.strip() for x in (m.group(1).split(",") if m else []) if x.strip()]
        if any(key == o or key.startswith(o + ".") for o in owned):
            out.append(c.stem)
    return out


def check(retro: dict, repo: Path) -> list[str]:
    h = house(repo)
    r = h["retro"]
    errs: list[str] = []
    need = ["video", "worked", "failed", "owner_feedback", "ab_picks", "qa_misses", "stages", "lessons", "provisional", "metrics"]
    for k in need:
        if k not in retro:
            errs.append(f"missing section {k}")
    if errs:
        return errs
    v = retro["video"] or {}
    for k in ("id", "brand", "delivered"):
        if not str(v.get(k, "")).strip():
            errs.append(f"video.{k} missing")
    if not retro["worked"]:
        errs.append("worked: name at least one thing that worked")
    for i, ab in enumerate(retro["ab_picks"] or []):
        opts = ab.get("options") or []
        if len(opts) != r["ab_options_per_round"]:
            errs.append(f"ab_picks[{i}]: {len(opts)} options shown; the owner sees exactly {r['ab_options_per_round']} per round (more candidates go head to head in rounds)")
        if ab.get("pick") not in opts:
            errs.append(f"ab_picks[{i}]: pick is not one of the options")
    for i, fb in enumerate(retro["owner_feedback"] or []):
        if not str(fb.get("said", "")).strip() or not str(fb.get("action", "")).strip():
            errs.append(f"owner_feedback[{i}]: needs said and action")
    lessons = retro["lessons"] or []
    if not lessons:
        errs.append("lessons: at least one lesson (what will make the next video better)")
    def route(where: str, target, diff) -> None:
        if not target or not isinstance(target, str):
            errs.append(f"{where}: no target; every lesson goes to ONE owner card, skill file or house key, never a loose note")
            return
        if target.startswith("house:"):
            key = target[6:]
            if get_key(h, key) is None and not str(diff or "").startswith("+new-key"):
                errs.append(f"{where}: house key {key} does not exist")
            owners = card_owners(repo, key)
            if len(owners) != 1:
                errs.append(f"{where}: house key {key} has {len(owners)} owner cards {owners}; it needs exactly one")
        elif not (repo / target).is_file():
            errs.append(f"{where}: target file {target} not found")
        if not diff or not DIFF_LINE.search(str(diff)):
            errs.append(f"{where}: needs a concrete diff (lines starting + or -), not a loose note")
    for i, ls in enumerate(lessons):
        route(f"lessons[{i}]", ls.get("target"), ls.get("diff"))
        if ls.get("shared") and not (str(ls.get("upstream_pr", "")).strip() or str(ls.get("bots_brain", "")).strip()):
            errs.append(f"lessons[{i}]: shared lesson needs upstream_pr (the AutomatestHQ/chaos-engine branch/PR, or queued)")
    for i, miss in enumerate(retro["qa_misses"] or []):
        nc = miss.get("new_check") or {}
        if not str(miss.get("caught", "")).strip():
            errs.append(f"qa_misses[{i}]: say what the owner caught")
        route(f"qa_misses[{i}].new_check", nc.get("target"), nc.get("diff"))
    stages = retro["stages"] or []
    if not stages:
        errs.append("stages: record time per stage")
    for i, st in enumerate(stages):
        if not st.get("stage") or not isinstance(st.get("minutes"), (int, float)):
            errs.append(f"stages[{i}]: needs stage and minutes")
    after = r["promote_after_real_uses"]
    known = r["provisional_sources"]
    for i, p in enumerate(retro["provisional"] or []):
        key = str(p.get("key", ""))
        if get_key(h, key) is None:
            errs.append(f"provisional[{i}]: house key {key} does not exist")
        if not any(key == s or key.startswith(s + ".") for s in known):
            errs.append(f"provisional[{i}]: {key} is not under retro.provisional_sources")
        uses, status = p.get("uses"), p.get("status")
        if not isinstance(uses, int) or status not in ("keep", "promote", "retune"):
            errs.append(f"provisional[{i}]: needs integer uses and status keep, promote or retune")
            continue
        if status == "promote" and uses < after:
            errs.append(f"provisional[{i}]: {key} promoted after {uses} real uses; needs {after}")
        if status == "keep" and uses >= after:
            errs.append(f"provisional[{i}]: {key} has {uses} real uses; promote it (owner confirms) or retune it")
        if not str(p.get("evidence", "")).strip():
            errs.append(f"provisional[{i}]: evidence missing")
    m = retro["metrics"] or {}
    for k in r["metrics"]:
        if not isinstance(m.get(k), (int, float)) or isinstance(m.get(k), bool):
            errs.append(f"metrics.{k} must be a number")
    if isinstance(m.get("qa_first_pass_rate"), (int, float)) and not 0 <= m["qa_first_pass_rate"] <= 1:
        errs.append("metrics.qa_first_pass_rate is a share between 0 and 1")
    an = retro.get("analytics")
    if an is not None:
        if not isinstance(an, dict):
            errs.append("analytics must be a mapping")
        else:
            for pct_k in ("hook_3s_pct", "avg_view_pct"):
                if pct_k in an and an[pct_k] is not None:
                    val = an[pct_k]
                    if not isinstance(val, (int, float)) or isinstance(val, bool) or not 0 <= val <= 100:
                        errs.append(f"analytics.{pct_k} must be a percentage between 0 and 100")
            vc = an.get("viewer_complaints")
            if vc is not None:
                if not isinstance(vc, list):
                    errs.append("analytics.viewer_complaints must be a list")
                else:
                    for i, item in enumerate(vc):
                        if not isinstance(item, dict):
                            errs.append(f"analytics.viewer_complaints[{i}] must be a mapping")
                            continue
                        if not str(item.get("complaint", "")).strip():
                            errs.append(f"analytics.viewer_complaints[{i}].complaint missing")
                        if not str(item.get("metric_gate", "")).strip():
                            errs.append(f"analytics.viewer_complaints[{i}].metric_gate missing")
    return errs


def append(retro: dict, repo: Path) -> None:
    r = house(repo)["retro"]
    v = retro["video"]
    log = repo / r["lessons_log"]
    lines = [f"- {v['delivered']} | {v['id']} | {ls['target']} | {str(ls.get('lesson', '')).strip()}" for ls in retro["lessons"]]
    lines += [f"- {v['delivered']} | {v['id']} | {q['new_check']['target']} | new check: {str(q['caught']).strip()}" for q in retro["qa_misses"] or []]
    with log.open("a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    row = {"video": v["id"], "brand": v["brand"], "date": str(v["delivered"]), **{k: retro["metrics"][k] for k in r["metrics"]}}
    with (repo / r["metrics_log"]).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("retro")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[3]))
    ap.add_argument("--append", action="store_true")
    ap.add_argument("--rejected-triage", type=Path, default=None, help="Optional rejected-triage.jsonl negative buffer")
    a = ap.parse_args(argv)
    try:
        retro = yaml.safe_load(Path(a.retro).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        print(f"cannot read {a.retro}: {e}", file=sys.stderr)
        return 2
    if not isinstance(retro, dict):
        print("retro must be a mapping", file=sys.stderr)
        return 2
    repo = Path(a.repo)
    errs = check(retro, repo)
    if a.rejected_triage is not None:
        here_dir = str(Path(__file__).resolve().parent)
        if here_dir not in sys.path:
            sys.path.insert(0, here_dir)
        import retro_propose_diff as rpd
        try:
            rej_fps = rpd.load_rejected_fingerprints(a.rejected_triage, required=True)
        except (OSError, ValueError) as exc:
            errs.append(f"rejected_triage: {exc}")
            rej_fps = set()
        for i, ls in enumerate(retro.get("lessons") or []):
            fp = rpd.diff_fingerprint(str(ls.get("target") or ""), str(ls.get("diff") or ""))
            if fp in rej_fps:
                errs.append(f"lessons[{i}]: matches rejected-triage.jsonl fingerprint {fp[:12]}")
        for i, miss in enumerate(retro.get("qa_misses") or []):
            nc = miss.get("new_check") or {}
            fp = rpd.diff_fingerprint(str(nc.get("target") or ""), str(nc.get("diff") or ""))
            if fp in rej_fps:
                errs.append(f"qa_misses[{i}].new_check: matches rejected-triage.jsonl fingerprint {fp[:12]}")
    for e in errs:
        print("FAIL", e)
    if errs:
        return 1
    print(f"PASS retro {retro['video']['id']}: {len(retro['lessons'])} lessons, {len(retro['qa_misses'] or [])} new checks")
    if a.append:
        append(retro, repo)
        print("appended to the lessons log and the metrics log")
    return 0


if __name__ == "__main__":
    sys.exit(main())
