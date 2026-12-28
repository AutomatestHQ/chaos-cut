#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Router completeness, L1 description budget ratchet, L2 splits, chaos:// URIs, and portable hub export tests."""
from __future__ import annotations

from collections import defaultdict
import hashlib
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
import brand_overlay  # noqa: E402

SPLIT_13 = (
    "word-captions-arabic-english",
    "anime-portrait-talking-rig",
    "video-qa-gate",
    "remotion-vertical-short",
    "tts-voice-clone-ab-tuning",
    "voice-cleanup-loudness",
    "gpu-job-on-shared-workstation",
    "speech-trim",
    "brand-video-pipeline",
    "video-matting-flicker-free",
    "publish-gate",
    "transcription",
    "workstation-fan-control",
)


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


def _extract_description(md_path: Path) -> str:
    text = md_path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), f"Missing frontmatter in {md_path}"
    end = text.index("\n---\n", 4)
    lines = text[4:end].splitlines()
    for idx, line in enumerate(lines):
        if line.startswith("description:"):
            assert not (idx + 1 < len(lines) and (lines[idx + 1].startswith(" ") or lines[idx + 1].startswith("\t"))), (
                f"Multi-line indented description forbidden in {md_path}"
            )
            val = line.split(":", 1)[1].strip()
            assert val and not re.match(r"^[|>][0-9+-]*$", val), f"Multi-line description forbidden in {md_path}"
            if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                return val[1:-1]
            assert ": " not in val, f"Unquoted description cannot contain ': ' mapping separator in {md_path}: {val}"
            return val
    raise AssertionError(f"Missing description in {md_path}")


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

        standalone_allowlist: set[str] = set()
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
                if href.startswith(("http://", "https://", "mailto:", "chaos://")) or "<" in href or "*" in href:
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

    def test_l1_description_budget_and_single_line_yaml(self) -> None:
        skill_files = [REPO_ROOT / "SKILL.md"] + sorted((REPO_ROOT / "skills").glob("*/SKILL.md"))
        self.assertGreaterEqual(len(skill_files), 74)
        total_bytes = 0
        for sf in skill_files:
            desc = _extract_description(sf)
            self.assertLessEqual(len(desc), 160, f"{sf} description > 160 chars ({len(desc)})")
            total_bytes += len(desc.encode("utf-8"))
        self.assertLessEqual(total_bytes, 9000, f"Total L1 description bytes {total_bytes} > 9000")
        cp = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/ci/check_l1_skill_budget.py")],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
        )
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)

    def test_zero_an_retro_typos(self) -> None:
        skill_files = [REPO_ROOT / "SKILL.md"] + sorted((REPO_ROOT / "skills").glob("*/SKILL.md"))
        for sf in skill_files:
            self.assertIsNone(
                re.search(r"\ban\s+retro\b", sf.read_text(encoding="utf-8"), re.IGNORECASE),
                f"Found 'an retro' typo in {sf}",
            )

    def test_thirteen_split_skills_within_l2_ceiling(self) -> None:
        for slug in SPLIT_13:
            sf = REPO_ROOT / "skills" / slug / "SKILL.md"
            ref = REPO_ROOT / "skills" / slug / "references" / "detailed-spec.md"
            self.assertTrue(sf.is_file(), f"Missing {sf}")
            self.assertTrue(ref.is_file(), f"Missing {ref}")
            self.assertLessEqual(sf.stat().st_size, 3584, f"{sf} exceeds 3584 B ({sf.stat().st_size})")
            self.assertGreater(ref.stat().st_size, 4000, f"{ref} unexpectedly small")

    def test_zero_broken_links_and_valid_chaos_uris(self) -> None:
        report = brand_overlay.verify_skill_links(REPO_ROOT)
        self.assertEqual(report["counts"]["BROKEN"], 0, f"Broken links: {report['broken']}")
        res_ok = brand_overlay.resolve_chaos_uri("chaos://chaos-cut/SKILL.md", REPO_ROOT)
        self.assertEqual(res_ok["status"], "RESOLVED")
        res_opt = brand_overlay.resolve_chaos_uri(
            "chaos://brand-overlay/characters/<anime-presenter>", REPO_ROOT
        )
        self.assertIn(res_opt["status"], ("OPTIONAL_ABSENT", "RESOLVED"))
        for bad in (
            "chaos://chaos-cut/../../etc/passwd",
            "chaos://../etc/passwd",
            "chaos://chaos-cut/..\\etc\\passwd",
        ):
            self.assertEqual(brand_overlay.resolve_chaos_uri(bad, REPO_ROOT)["status"], "BROKEN", bad)
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "repo"
            fake.mkdir()
            (fake / "SKILL.md").write_text("[escape](../../etc/passwd)\n", encoding="utf-8")
            esc_rep = brand_overlay.verify_skill_links(fake)
            self.assertEqual(esc_rep["counts"]["BROKEN"], 1)

    def test_portable_exporter_15_bundles_under_88_entries(self) -> None:
        exporter = REPO_ROOT / "scripts" / "setup" / "export_portable_skills.py"
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "bundles"
            cp = subprocess.run(
                [sys.executable, str(exporter), "--out", str(out_dir), "--verify"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(cp.returncode, 0, f"Exporter failed: {cp.stderr}\n{cp.stdout}")
            bundles = [d for d in sorted(out_dir.iterdir()) if d.is_dir()]
            self.assertEqual(len(bundles), 15, f"Expected 15 bundles, got {len(bundles)}: {[b.name for b in bundles]}")
            for b in bundles:
                file_entries = [p for p in b.rglob("*") if p.is_file()]
                self.assertLessEqual(
                    len(file_entries), 80, f"Bundle {b.name} has {len(file_entries)} files (> 80)"
                )
                desc = _extract_description(b / "SKILL.md")
                self.assertGreater(len(desc), 10)


if __name__ == "__main__":
    unittest.main()
