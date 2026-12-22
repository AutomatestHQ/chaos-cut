#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""QA gate for an acting timeline (run before every render).

Usage: check_anime_timeline.py --timeline timeline.json [--package PKG] [--json]
Checks (numbers from house keys under anime.*): fps, minimum mouth hold, mouth closes in silence, bilabials close, blink cadence,
no head pops, mouth/audio offset and correlation, layer ids exist, face anchors inside the safe zones. Exit 0 pass, 1 errors.
Structural no-warp rule: mouths are layer SWAPS only (the timeline holds layer ids, never a mouth transform), so a warped mouth
cannot occur; the contact sheet from preview_anime_frames.py is the visual proof.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import anime_acting as aa  # noqa: E402
from package_media import load_manifest  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--timeline", required=True)
    ap.add_argument("--package")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    tl = json.loads(Path(a.timeline).read_text(encoding="utf-8"))
    m = load_manifest(Path(a.package)) if a.package else None
    issues = aa.check_timeline(tl, m)
    lag, corr = aa.sync_offset(tl)
    out = {"ok": not any(l == "error" for l, _ in issues), "issues": issues, "offset_ms": round(lag, 1), "correlation": round(corr, 3), "frames": tl["n"]}
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        for lv, msg in issues:
            print(lv.upper(), msg)
        print(("PASS" if out["ok"] else "FAIL") + f": {tl['n']} frames, mouth offset {lag:.0f} ms (positive = mouth late), correlation {corr:.2f}")
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
