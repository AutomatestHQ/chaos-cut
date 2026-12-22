#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Block episode_pack redistribution of licences that forbid standalone raw-file sharing."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BLOCKED = (
    "mixkit",
    "arphic",
    "clawd",
    "cc-by",
    "cc by",
)


def audit(rows: list[dict]) -> list[str]:
    fails = []
    for row in rows:
        blob = " ".join(str(row.get(k) or "") for k in ("licence", "license", "source", "name", "id")).lower()
        redistribute = bool(row.get("redistribute_raw", True))
        if not redistribute:
            continue
        if any(token in blob for token in BLOCKED) and "cc0" not in blob and "public domain" not in blob:
            if "cc-by" in blob or "cc by" in blob:
                if not row.get("attribution"):
                    fails.append(f"{row.get('id') or row.get('name')}: CC-BY asset lacks attribution")
                continue
            fails.append(f"{row.get('id') or row.get('name')}: licence forbids standalone redistribution ({row.get('licence') or row.get('license')})")
    return fails


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest", type=Path)
    args = ap.parse_args(argv)
    payload = json.loads(args.manifest.read_text(encoding="utf-8"))
    rows = payload["assets"] if isinstance(payload, dict) else payload
    fails = audit(rows)
    for line in fails:
        print("FAIL " + line)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
