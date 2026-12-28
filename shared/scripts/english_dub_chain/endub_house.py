#!/usr/bin/env python3
"""House numbers and install-root paths for the English dub chain scripts (single source: shared/house-standards.json).

The chain folder may live inside this repo (shared/scripts/english_dub_chain) or be copied to the GPU workstation install folder
(~/ai/voice/english-dub-chain). Lookup order for the house file:
  1. $ENDUB_HOUSE_STANDARDS (a house-standards.json path)
  2. the nearest shared/house-standards.json in a parent folder (repo checkout)
  3. $ENDUB_ROOT/house-standards.json (a copy placed in the install folder)
Usage: endub_house.py get KEY | vram gate_mib | root
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def install_root() -> Path:
    """Where venvs, models and the reference clip live. Default: this script's folder (the GPU workstation install folder layout)."""
    return Path(os.environ.get("ENDUB_ROOT") or HERE).expanduser().resolve()


def house_path() -> Path:
    env = os.environ.get("ENDUB_HOUSE_STANDARDS")
    if env:
        p = Path(env).expanduser()
        if not p.is_file():
            raise SystemExit(f"ENDUB_HOUSE_STANDARDS not found: {p}")
        return p
    for parent in [HERE, *HERE.parents]:
        p = parent / "shared" / "house-standards.json"
        if p.is_file():
            return p
    p = install_root() / "house-standards.json"
    if p.is_file():
        return p
    raise SystemExit("house-standards.json not found: run from the video-producer checkout or set ENDUB_HOUSE_STANDARDS")


def load() -> dict:
    return json.loads(house_path().read_text(encoding="utf-8"))


def get(key: str):
    node = load()
    for part in key.split("."):
        node = node[part]
    return node


def gate_mib() -> int:
    v = get("workstation.vram")
    return int(round(float(v["peak_ceiling_gb"]) * float(v["gate_mib_per_gb"])))


def main(argv: list[str]) -> int:
    if len(argv) == 2 and argv[1] == "root":
        print(install_root()); return 0
    if len(argv) == 3 and argv[1] == "vram" and argv[2] == "gate_mib":
        print(gate_mib()); return 0
    if len(argv) == 3 and argv[1] == "get":
        v = get(argv[2])
        print(json.dumps(v) if isinstance(v, (dict, list)) else v); return 0
    print(__doc__.strip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
