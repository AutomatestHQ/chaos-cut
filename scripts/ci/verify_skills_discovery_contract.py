#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Verify ChaosCut plugin discovery boundary, retired-skill tombstones, and skills-lock.json v2 digest."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
DISCOVERY_SCHEMA_V2 = "https://schemas.agentskills.io/discovery/0.2.0/schema.json"
EXCLUDE_FILES = frozenset({"metadata.json"})
EXCLUDE_DIRS = frozenset({".git", "__pycache__", "__pypackages__", "node_modules"})
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")


def _is_contained(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def compute_router_lock_hash_v2(root: Path = REPO_ROOT) -> str:
    """Compute skills-lock.json v2 computedHash for root SKILL.md router contract."""
    skill_path = root / "SKILL.md"
    if not _is_contained(skill_path, root):
        raise ValueError("SKILL.md resolves outside repository root")
    raw = skill_path.read_bytes()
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
    root = root.resolve()
    plugin_dir = root / ".claude-plugin"
    mp_path = plugin_dir / "marketplace.json"
    skill_path = root / "SKILL.md"
    defects: list[str] = []

    if not skill_path.is_file() or not _is_contained(skill_path, root):
        defects.append("SKILL.md missing or escapes repository root")

    if plugin_dir.is_dir():
        extra_jsons = sorted(p.name for p in plugin_dir.glob("*.json") if p.name != "marketplace.json")
        for name in extra_jsons:
            defects.append(f"unexpected extra JSON in .claude-plugin/: {name}")

    if not mp_path.is_file():
        defects.append("missing .claude-plugin/marketplace.json")
    elif not _is_contained(mp_path, root):
        defects.append(".claude-plugin/marketplace.json escapes repository root")
    else:
        try:
            mp = json.loads(mp_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            defects.append(f"marketplace.json invalid JSON: {exc}")
            mp = {}
        if not isinstance(mp, dict):
            defects.append("marketplace.json root must be a JSON object")
            plugins: list[Any] = []
        else:
            raw_plugins = mp.get("plugins")
            plugins = list(raw_plugins) if isinstance(raw_plugins, list) else []
        if len(plugins) != 1 or not isinstance(plugins[0], dict):
            defects.append("marketplace.json must expose strictly 1 plugin object (+0 B L1 guard)")
        else:
            p0 = plugins[0]
            if p0.get("name") != "video-producer":
                defects.append(f"marketplace.json plugin name must be 'video-producer', got {p0.get('name')!r}")
            if p0.get("source") != ".":
                defects.append(f"marketplace.json plugin source must be '.', got {p0.get('source')!r}")
            if p0.get("skills") != ["."]:
                defects.append("marketplace.json must expose only root '.' video-producer router (+0 B L1 guard)")

    retired_path = root / "retired_skills.json"
    if retired_path.is_file():
        if not _is_contained(retired_path, root):
            defects.append("retired_skills.json escapes repository root")
        else:
            try:
                retired_doc = json.loads(retired_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError as exc:
                defects.append(f"retired_skills.json invalid JSON: {exc}")
                retired_doc = {}
            retired_names = (
                list(retired_doc.get("retired") or [])
                if isinstance(retired_doc, dict)
                else (list(retired_doc) if isinstance(retired_doc, list) else [])
            )
            for item in retired_names:
                slug = item.get("slug") if isinstance(item, dict) else str(item)
                if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug):
                    defects.append(f"invalid retired skill slug: {slug!r}")
                    continue
                if (root / "skills" / slug / "SKILL.md").is_file():
                    defects.append(f"retired skill resurrected on disk: {slug}")

    raw_skill = skill_path.read_bytes() if (skill_path.is_file() and _is_contained(skill_path, root)) else b""
    lock_hash = compute_router_lock_hash_v2(root) if (skill_path.is_file() and _is_contained(skill_path, root)) else ""
    return {
        "ok": len(defects) == 0,
        "defects": defects,
        "router_lock_v2_hash": lock_hash,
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
