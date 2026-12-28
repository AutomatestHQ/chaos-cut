#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for scripts/setup/export_portable_skills.py (Issue #85 VP-SKILL-01..VP-SKILL-06)."""
from __future__ import annotations

import importlib.util
import sys
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # noqa: E402  private brand overlay fallback

REPO_ROOT = Path(__file__).resolve().parents[1]
MOVED_EXPORTED_SKILLS = ("tts-tontaube-english-recipe",)
MOD_PATH = REPO_ROOT / "scripts/setup/export_portable_skills.py"
_SPEC = importlib.util.spec_from_file_location("export_portable_skills", MOD_PATH)
export_mod = importlib.util.module_from_spec(_SPEC)
assert _SPEC and _SPEC.loader
_SPEC.loader.exec_module(export_mod)


class TestPortableSkillExport(unittest.TestCase):
    def test_full_export_zip_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "export"
            report = export_mod.export_bundles(REPO_ROOT, out, target="portable", make_zip=True)
            errors = export_mod.verify_export(out, target="portable")
            self.assertEqual(errors, [], f"Verification errors: {errors}")
            self.assertLessEqual(report["bundle_count"], 20)
            self.assertGreaterEqual(report["skills_covered"], 74)

            names = {b["name"]: b for b in report["bundles"]}
            for required in ("video-producer", "shorts-producer", "vp-launch-and-rights"):
                self.assertIn(required, names)
                self.assertTrue((out / f"{required}.zip").is_file())

            for b in report["bundles"]:
                self.assertLessEqual(b["file_count"], export_mod.MAX_FILES_PER_BUNDLE, b["name"])
                if b["name"] == "video-producer":
                    self.assertLessEqual(b["file_count"], 90)
                with zipfile.ZipFile(out / f"{b['name']}.zip") as zf:
                    for member in zf.namelist():
                        self.assertNotIn("__pycache__", member)
                        self.assertFalse(member.endswith(".pyc"))
                        self.assertNotIn(Path(member).suffix, export_mod.DISALLOWED_PORTABLE_EXTS)

            # Excluded stubs and relocated pr20 archives must never appear as standalone bundles or in root bundle
            self.assertFalse((out / "ai-video-restore-relight").exists())
            self.assertFalse((out / "video-producer/skills/video-producer").exists())
            self.assertEqual(list((out / "video-producer/references/house").glob("pr20-*")), [])
            self.assertTrue((out / "video-producer/references/engine/digital-twin-cinema-and-presets.md").is_file())

    def test_skills_covered_floor_75_counts_overlay_skills(self) -> None:
        """Floor of 75 before PR #2. The 75th skill (tts-tontaube-english-recipe) moved to the
        private brand overlay, so it is counted through the overlay lookup. Skips only when the
        private overlay is absent."""
        with tempfile.TemporaryDirectory() as td:
            report = export_mod.export_bundles(REPO_ROOT, Path(td) / "export", target="portable", make_zip=True)
        moved = [
            rel for rel in MOVED_EXPORTED_SKILLS
            if overlay_path(f"skills/{rel}/SKILL.md").is_file()
        ]
        self.assertGreaterEqual(report["skills_covered"] + len(moved), 75)

    def test_moved_required_bundles_found_via_overlay(self) -> None:
        """Bundles required before PR #2 (automatest-video-from-drive, mohab-voiceover-from-script)
        moved to the private brand overlay. Assert each is still exported, or else found through the
        overlay lookup. Skips only when the private overlay is absent."""
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "export"
            report = export_mod.export_bundles(REPO_ROOT, out, target="portable", make_zip=True)
        names = {b["name"]: b for b in report["bundles"]}
        for required in ("automatest-video-from-drive", "mohab-voiceover-from-script"):
            if required in names:
                self.assertTrue((out / f"{required}.zip").is_file())
            else:
                self.assertTrue(overlay_path(f"skills/{required}/SKILL.md").is_file(), required)

    def test_unmapped_skill_raises(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake_repo = Path(td) / "repo"
            shutil.copy2(REPO_ROOT / "SKILL.md", fake_repo / "SKILL.md" if (fake_repo).exists() else (fake_repo.mkdir(parents=True) or fake_repo / "SKILL.md"))
            (fake_repo / "shared").mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "shared/house-standards.json", fake_repo / "shared/house-standards.json")
            for spec in export_mod.BUNDLE_SPECS:
                for sk in spec["skills"]:
                    sk_dir = fake_repo / "skills" / sk
                    sk_dir.mkdir(parents=True)
                    (sk_dir / "SKILL.md").write_text(f"---\nname: {sk}\ndescription: Use when testing {sk}.\n---\n# {sk}\n", encoding="utf-8")
            rogue = fake_repo / "skills/rogue-unmapped-skill"
            rogue.mkdir(parents=True)
            (rogue / "SKILL.md").write_text("---\nname: rogue-unmapped-skill\ndescription: Use when testing unmapped.\n---\n", encoding="utf-8")

            with self.assertRaises(ValueError):
                export_mod.export_bundles(fake_repo, Path(td) / "out", target="portable")

    def test_verify_detects_disallowed_ext_and_escaping_link(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            b = out / "bad-bundle"
            b.mkdir(parents=True)
            (b / "SKILL.md").write_text(
                "---\nname: bad-bundle\ndescription: Use when testing.\n---\n\n[escape](../outside.md)\n",
                encoding="utf-8",
            )
            (b / "bad.tsx").write_text("export const x = 1;\n", encoding="utf-8")
            errs = export_mod.verify_export(out, target="portable")
            self.assertTrue(any("disallowed extension" in e for e in errs), errs)
            self.assertTrue(any("escapes bundle" in e for e in errs), errs)

    def test_emit_migration_manifest_cli(self) -> None:
        import json
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "portable-skills"
            cp = subprocess.run(
                [sys.executable, str(MOD_PATH), "--out", str(out), "--emit-migration-manifest"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
            )
            self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
            mig_path = out / "migration-manifest.json"
            self.assertTrue(mig_path.is_file())
            mig = json.loads(mig_path.read_text(encoding="utf-8"))
            self.assertEqual(mig["bundle_count"], 15)
            self.assertGreaterEqual(mig["skills_covered"], 74)
            self.assertIn("vp-remotion-captions-and-qa", mig["legacy_hub_supersession"])
            self.assertIn("vp-workstation-hardware-audio-and-tts", mig["legacy_hub_supersession"])
            self.assertTrue(all(b["within_file_budget"] for b in mig["bundles"]))


if __name__ == "__main__":
    unittest.main()
