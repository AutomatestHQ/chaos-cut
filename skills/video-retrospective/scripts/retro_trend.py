#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Short metrics trend across videos from the retro metrics log (skills/video-retrospective).

Usage: retro_trend.py [--repo ROOT] [--last N] [--json]
Prints the last N videos (house key retro.trend_window by default) and, per metric, the mean of the
older half vs the newer half with the direction (better or worse). Exit 0, 2 when the log is unreadable.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

LOWER_IS_BETTER = {"owner_corrections", "render_time_min"}


def trend(rows: list[dict], metrics: list[str]) -> dict:
    out = {}
    for k in metrics:
        vals = [r[k] for r in rows if isinstance(r.get(k), (int, float))]
        if len(vals) < 2:
            out[k] = {"n": len(vals), "direction": "not enough videos"}
            continue
        half = len(vals) // 2
        old, new = sum(vals[:half]) / half, sum(vals[half:]) / (len(vals) - half)
        better = new < old if k in LOWER_IS_BETTER else new > old
        out[k] = {"n": len(vals), "older_mean": round(old, 3), "newer_mean": round(new, 3),
                  "direction": "flat" if new == old else ("better" if better else "worse")}
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[3]))
    ap.add_argument("--last", type=int)
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    repo = Path(a.repo)
    r = json.loads((repo / "shared" / "house-standards.json").read_text(encoding="utf-8"))["retro"]
    try:
        rows = [json.loads(l) for l in (repo / r["metrics_log"]).read_text(encoding="utf-8").splitlines() if l.strip()]
    except (OSError, json.JSONDecodeError) as e:
        print(f"cannot read the metrics log: {e}", file=sys.stderr)
        return 2
    rows = rows[-(a.last or r["trend_window"]):]
    t = trend(rows, r["metrics"])
    if a.json:
        print(json.dumps({"videos": rows, "trend": t}, indent=2, ensure_ascii=False))
        return 0
    print("video | date | " + " | ".join(r["metrics"]))
    for row in rows:
        print(f"{row['video']} | {row['date']} | " + " | ".join(str(row.get(k, "-")) for k in r["metrics"]))
    for k, v in t.items():
        print(f"{k}: {v['direction']}" + (f" ({v['older_mean']} -> {v['newer_mean']}, {v['n']} videos)" if "older_mean" in v else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
