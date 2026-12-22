#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Fail delivery when publish metadata, thumbnail, or cover is missing."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REQUIRED = (
    "data/publish_metadata.json",
    "thumbnail.png",
    "cover.png",
)


def check(episode_dir: Path, *, owner_scoped_out: bool = False) -> list[str]:
    if owner_scoped_out:
        return []
    missing = []
    for rel in REQUIRED:
        if not (episode_dir / rel).is_file():
            missing.append(rel)
    return missing


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode-dir", type=Path, required=True)
    ap.add_argument("--owner-scoped-out", action="store_true")
    args = ap.parse_args(argv)
    missing = check(args.episode_dir, owner_scoped_out=args.owner_scoped_out)
    if missing:
        print("delivery_checklist: missing " + ", ".join(missing))
        return 1
    print("delivery_checklist: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
