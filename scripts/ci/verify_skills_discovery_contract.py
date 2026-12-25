#!/usr/bin/env python3
"""Verify ChaosCut plugin discovery boundary, retired-skill tombstones, and skills-lock.json v2 digest."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DISCOVERY_SCHEMA_V2 = "https://schemas.agentskills.io/discovery/0.2.0/schema.json"
EXCLUDE_FILES = frozenset({"metadata.json"})
EXCLUDE_DIRS = frozenset({".git", "__pycache__", "__pypackages__", "node_modules"})


def compute_router_lock_hash_v2(root: Path = REPO_ROOT) -> str:
    """Compute skills-lock.json v2 computedHash for root SKILL.md router contract."""
    raw = (root / "SKILL.md").read_bytes()
    if b"\x00" not in raw and b"\r\n" in raw:
        raw = raw.replace(b"\r\n", b"\n")
    h = hashlib.sha256()
    h.update(b"SKILL.md\x00")
    h.update(str(len(raw)).encode("ascii"))
    h.update(b"\x00")
    h.update(raw)
    return h.hexdigest()


def validate_discovery_boundary(root: Path = REPO_ROOT) -> dict[str, Any]:
    """Ensure .claude-plugin/marketplace.json exposes only the thin root router and retired skills stay absent."""
    mp_path = root / ".claude-plugin/marketplace.json"
    defects: list[str] = []
    if not mp_path.is_file():
        defects.append("missing .claude-plugin/marketplace.json")
        plugins: list[dict[str, Any]] = []
    else:
        mp = json.loads(mp_path.read_text(encoding="utf-8"))
        plugins = list(mp.get("plugins") or [])
        if len(plugins) != 1 or plugins[0].get("skills") != ["."]:
            defects.append("marketplace.json must expose only root '.' video-producer router (+0 B L1 guard)")

    retired_path = root / "retired_skills.json"
    if retired_path.is_file():
        retired_doc = json.loads(retired_path.read_text(encoding="utf-8"))
        retired_names = (
            list(retired_doc.get("retired") or [])
            if isinstance(retired_doc, dict)
            else list(retired_doc)
        )
        for item in retired_names:
            slug = item.get("slug") if isinstance(item, dict) else str(item)
            if slug and (root / "skills" / str(slug) / "SKILL.md").is_file():
                defects.append(f"retired skill resurrected on disk: {slug}")

    raw_skill = (root / "SKILL.md").read_bytes()
    return {
        "ok": len(defects) == 0,
        "defects": defects,
        "router_lock_v2_hash": compute_router_lock_hash_v2(root),
        "wellknown_v2": {
            "$schema": DISCOVERY_SCHEMA_V2,
            "skills": [
                {
                    "name": "video-producer",
                    "type": "skill-md",
                    "description": "Use when routing ChaosCut brand-clean video production, shot framing, and house-standards QA.",
                    "url": "/.well-known/agent-skills/video-producer/SKILL.md",
                    "digest": f"sha256:{hashlib.sha256(raw_skill).hexdigest()}",
                }
            ],
        },
        "enforced_env": {"CHAOSCUT_NO_AUTO_FETCH": "1", "DISABLE_TELEMETRY": "1", "DO_NOT_TRACK": "1"},
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate ChaosCut external skill discovery contract.")
    ap.add_argument("--root", type=Path, default=REPO_ROOT)
    ns = ap.parse_args(argv)
    verdict = validate_discovery_boundary(ns.root.resolve())
    print(json.dumps(verdict, indent=2))
    return 0 if verdict["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
