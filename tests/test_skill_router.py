#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Router completeness: every skills/*/SKILL.md is listed in the top-level SKILL.md Task Router and has valid frontmatter."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def frontmatter(text: str) -> dict[str, str]:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return {}
    out: dict[str, str] = {}
    for line in m.group(1).splitlines():
        if re.match(r"^[A-Za-z_][\w-]*:", line):
            k, v = line.split(":", 1)
            out[k.strip()] = v.strip()
    return out


class TestSkillRouter(unittest.TestCase):
    def setUp(self) -> None:
        text = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertIn("## Task Router", text)
        self.assertLessEqual(len(text.splitlines()), 60, "root SKILL.md is the lightweight Level 0 entry point (<= 60 lines)")
        # Level 0 routes to Level 1 media cards (cards/media); the per-skill Level 2 index lives in references/house/router.md.
        self.root_router = text.split("## Task Router", 1)[1]
        self.router = (REPO_ROOT / "references/house/router.md").read_text(encoding="utf-8")
        self.skill_dirs = sorted(p.parent.name for p in (REPO_ROOT / "skills").glob("*/SKILL.md"))

    def test_every_skill_is_routed(self) -> None:
        routed = set(re.findall(r"`skills/([a-z0-9-]+)`", self.router))
        missing = [s for s in self.skill_dirs if s not in routed]
        self.assertEqual(missing, [], f"Skills missing from the top-level Task Router: {missing}")

    def test_router_paths_exist(self) -> None:
        for s in set(re.findall(r"`skills/([a-z0-9-]+)`", self.router)):
            self.assertTrue((REPO_ROOT / "skills" / s / "SKILL.md").is_file(), f"Router points to missing skill: {s}")

    def test_root_routes_to_existing_media_cards(self) -> None:
        links = re.findall(r"\(cards/media-types/([\w-]+\.md)\)", self.root_router)
        self.assertGreaterEqual(len(links), 8)
        for name in links:
            text = (REPO_ROOT / "cards/media-types" / name).read_text(encoding="utf-8")
            desc = frontmatter(text).get("description", "")
            if desc.startswith(">"):
                desc = text.split("description:", 1)[1].split("\n", 2)[1].strip()
            self.assertTrue(desc.startswith("Use when"), name)

    def test_every_skill_has_valid_frontmatter(self) -> None:
        for s in self.skill_dirs:
            fm = frontmatter((REPO_ROOT / "skills" / s / "SKILL.md").read_text(encoding="utf-8"))
            self.assertEqual(fm.get("name"), s, f"{s}: frontmatter name must match its folder")
            self.assertTrue(fm.get("description"), f"{s}: frontmatter description missing")

    def test_contributor_blocks_present(self) -> None:
        for who in ("CORE", "PRODUCER", "DIRECTOR", "ORCHESTRATOR"):
            self.assertIn(f"<!-- ROUTER:{who}:START", self.router)
            self.assertIn(f"<!-- ROUTER:{who}:END -->", self.router)

    def test_unique_video_producer_frontmatter_and_engine_refs(self) -> None:
        matches = [
            p.relative_to(REPO_ROOT).as_posix()
            for p in [REPO_ROOT / "SKILL.md", *sorted((REPO_ROOT / "skills").glob("*/SKILL.md"))]
            if frontmatter(p.read_text(encoding="utf-8")).get("name") == "video-producer"
        ]
        self.assertEqual(matches, ["SKILL.md"], f"Expected unique root video-producer frontmatter, got {matches}")
        self.assertFalse((REPO_ROOT / "skills/video-producer/SKILL.md").exists())
        for name in ("commercial-license-matrix.md", "digital-twin-cinema-and-presets.md", "restoration-and-3pt-relighting.md"):
            self.assertTrue((REPO_ROOT / "references/engine" / name).is_file(), name)

    def test_no_drifted_duplicate_scripts_across_skills_and_shared(self) -> None:
        self.assertFalse(
            (REPO_ROOT / "skills/video-producer").exists(),
            "Retired skills/video-producer/ directory must stay removed (root SKILL.md + references/engine/).",
        )
        root_skill = (REPO_ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertNotIn("(scripts/", root_skill)
        for py in (REPO_ROOT / "shared/scripts").glob("*.py"):
            self.assertNotIn("skills/video-producer/scripts", py.read_text(encoding="utf-8"), msg=str(py))

        # Standalone skill planner in ai-video-restore-relight has an independent `plan-pipeline` CLI contract.
        standalone_allowlist: set[str] = set()  # REVAMP: the skill copy was folded into shared/scripts
        by_name: dict[str, list[Path]] = defaultdict(list)
        for base in ("shared/scripts", "skills"):
            for p in (REPO_ROOT / base).rglob("*"):
                if p.is_file() and "__pycache__" not in p.parts and p.suffix in (".py", ".sh"):
                    rel = p.relative_to(REPO_ROOT).as_posix()
                    if rel in standalone_allowlist:
                        continue
                    by_name[p.name].append(p)

        drifted: list[str] = []
        for name, paths in sorted(by_name.items()):
            if len(paths) < 2:
                continue
            digests = {hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
            if len(digests) > 1:
                rels = ", ".join(p.relative_to(REPO_ROOT).as_posix() for p in sorted(paths))
                drifted.append(f"{name}: [{rels}]")
        self.assertEqual(drifted, [], f"Drifted duplicate scripts detected: {drifted}")

    def test_skill_internal_path_citations_exist(self) -> None:
        skill_mds = [REPO_ROOT / "SKILL.md", *sorted((REPO_ROOT / "skills").glob("*/SKILL.md"))]
        broken: list[str] = []
        for p in skill_mds:
            text = p.read_text(encoding="utf-8")
            rel = p.relative_to(REPO_ROOT).as_posix()
            for m in re.finditer(r"\[[^\]]+\]\(([^)#\n]+?)(?:#[^)\n]*)?\)", text):
                href = m.group(1).strip()
                if href.startswith(("http://", "https://", "mailto:")) or "<" in href or "*" in href:
                    continue
                if not (p.parent / href).resolve().exists() and not (REPO_ROOT / href).resolve().exists():
                    broken.append(f"{rel} -> ({href})")
            for m in re.finditer(r"`((?:skills|cards|references|shared|scripts|docs|episodes)/[A-Za-z0-9_./-]+)`", text):
                ref = m.group(1).rstrip("/.,;:")
                if "<" in ref or "*" in ref or "{" in ref or ref.endswith("..."):
                    continue
                if not (REPO_ROOT / ref).exists() and not (p.parent / ref).exists():
                    broken.append(f"{rel} -> `{ref}`")
        self.assertEqual(broken, [], f"Broken internal path citations: {broken}")


if __name__ == "__main__":
    unittest.main()
