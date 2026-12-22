#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Require PROVENANCE.md and an untouched original C2PA ingredient for cloud media."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

CLOUD_SOURCE_MARKERS = (
    "cloud",
    "lyria-4",
    "nano-banana-3",
    "omni-1.2-flash",
    "gemini",
    "3.8-flash-tts",
)


def _is_cloud_asset(asset: dict) -> bool:
    blob = " ".join(
        str(asset.get(key, "")).lower()
        for key in ("source", "generator", "kind", "provenance", "model")
    )
    return any(marker in blob for marker in CLOUD_SOURCE_MARKERS) or asset.get("cloud_generated") is True


def check_asset(root: Path, asset: dict) -> list[str]:
    problems: list[str] = []
    if not _is_cloud_asset(asset):
        return problems
    provenance = root / str(asset.get("provenance_md") or "PROVENANCE.md")
    original = asset.get("original_file") or asset.get("c2pa_original")
    if not provenance.is_file():
        problems.append(f"missing {provenance.name} for cloud asset {asset.get('file') or asset.get('id')}")
    if not original:
        problems.append("cloud asset must keep the untouched original C2PA ingredient path")
        return problems
    original_path = root / str(original)
    if not original_path.is_file():
        problems.append(f"missing original C2PA ingredient {original}")
        return problems
    blob = original_path.read_bytes()
    if b"c2pa" not in blob and b"jumb" not in blob:
        problems.append(f"original ingredient {original} has no C2PA/JUMBF manifest")
    return problems


def validate_pack(root: Path, assets: list[dict] | None = None) -> list[str]:
    root = Path(root)
    if assets is None:
        manifest = root / "licences.json"
        if manifest.is_file():
            data = json.loads(manifest.read_text(encoding="utf-8"))
            assets = data.get("assets") if isinstance(data, dict) else data
        else:
            assets = []
    problems: list[str] = []
    for asset in assets or []:
        if isinstance(asset, dict):
            problems.extend(check_asset(root, asset))
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("root")
    ap.add_argument("--assets-json")
    args = ap.parse_args(argv)
    assets = None
    if args.assets_json:
        assets = json.loads(Path(args.assets_json).read_text(encoding="utf-8"))
        if isinstance(assets, dict):
            assets = assets.get("assets") or []
    problems = validate_pack(Path(args.root), assets)
    if problems:
        print("\n".join(problems), file=sys.stderr)
        return 1
    print("licence provenance PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
