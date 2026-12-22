#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Build the looped ambient timeline from ambient.json and run the analytic gate (loop closure, speeds, flicker, birds, camera).

Usage: build_ambient_timeline.py PACKAGE OUT.json   (exit 1 when the gate finds errors)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ambient_motion as am  # noqa: E402


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("package")
    ap.add_argument("out")
    a = ap.parse_args(argv)
    m = am.load_manifest(a.package)
    tl = am.build_timeline(m)
    Path(a.out).write_text(json.dumps(tl), encoding="utf-8")
    res = am.check_timeline(tl, m)
    for lv, msg in res:
        print(f"{lv.upper()}: {msg}")
    print(f"timeline {a.out}: {tl['n']} frames per loop, {len(tl['sprites'])} sprite instances; " + ("FAIL" if any(l == "error" for l, _ in res) else "PASS"))
    return 1 if any(l == "error" for l, _ in res) else 0


if __name__ == "__main__":
    raise SystemExit(main())
