#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Step R: human review pass of the EDL before render.
  review_edl.py show    --edl data/edl.json [--md data/edl_review.md]   # table of every decision with its reason
  review_edl.py set     --edl data/edl.json --id <id> --status accepted|rejected [--cut0 S --cut1 S]
  review_edl.py apply   --edl data/edl.json --decisions review.json   # {"<id>": "accepted"|"rejected"}
  review_edl.py approve --edl data/edl.json --by "<name>"
'proposed' cuts are active unless rejected; 'suggested' cuts (ambiguous discourse markers, possible emphasis
repeats) stay inactive unless accepted. Any change after approval resets the review to pending; the renderer
refuses a pending EDL unless --allow-unreviewed (recorded in the render log)."""
import argparse, datetime, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import trimlib as T

ap = argparse.ArgumentParser()
ap.add_argument("cmd", choices=["show", "set", "apply", "approve"]); ap.add_argument("--edl", required=True)
ap.add_argument("--md"); ap.add_argument("--id"); ap.add_argument("--status", choices=["accepted", "rejected"])
ap.add_argument("--cut0", type=float); ap.add_argument("--cut1", type=float)
ap.add_argument("--decisions"); ap.add_argument("--by")
a = ap.parse_args()
p = Path(a.edl); edl = json.loads(p.read_text(encoding="utf-8"))

def save():
    edl["segments"] = T.segments_from_decisions(edl); edl["joints"] = T.joint_plan(edl)
    if edl["review"].get("approved_hash") != T.decisions_hash(edl):
        edl["review"].update(status="pending")
    p.write_text(json.dumps(edl, ensure_ascii=False, indent=1), encoding="utf-8")

def change(i, st, c0=None, c1=None):
    for d in edl["decisions"]:
        if d["id"] == i:
            if d["kind"] == "keep" and st == "accepted":
                return
            d["status"] = st; d["review"] = "human"
            if c0 is not None: d["cut0"] = c0
            if c1 is not None: d["cut1"] = c1
            return
    sys.exit(f"unknown decision id {i}")

if a.cmd == "show":
    rows = ["| id | kind | reasons | source s | removed s | status | text | detail |", "|---|---|---|---|---|---|---|---|"]
    for d in edl["decisions"]:
        rng = f"{d.get('cut0', d['t0']):.3f}-{d.get('cut1', d['t1']):.3f}"
        rows.append(f"| {d['id']} | {d['kind']} | {','.join(d['reasons'])} | {rng} | {d.get('removed_s', '')} | {d['status']} | {d['text'][:40]} | {d['detail'][:80]} |")
    txt = "\n".join(rows) + f"\n\nreview: {edl['review']['status']}; output {sum(s['outDur'] for s in edl['segments']):.2f} s of {edl['duration_s']:.2f} s\n"
    if a.md: Path(a.md).write_text(txt, encoding="utf-8")
    print(txt)
elif a.cmd == "set":
    change(a.id, a.status, a.cut0, a.cut1); save()
elif a.cmd == "apply":
    for i, st in json.loads(Path(a.decisions).read_text(encoding="utf-8")).items():
        change(i, st)
    save()
else:
    if not a.by: sys.exit("--by required")
    edl["review"].update(status="approved", reviewed_by=a.by, reviewed_at=datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
                         approved_hash=T.decisions_hash(edl))
    save(); print("approved", edl["review"]["approved_hash"])
