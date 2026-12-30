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
                timeout=60,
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
            self.assertRegex(mig["export_sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(all(b.get("sha256") for b in mig["bundles"]))
            hv = mig["host_verification"]
            self.assertTrue(hv["ok"], hv["errors"])
            self.assertEqual(hv["host_count"], 10)
            self.assertEqual(hv["hook_integrated_count"], 8)
            self.assertEqual(hv["bot_paste_count"], 2)

    def test_deterministic_zip_and_tree_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            out1 = Path(td1) / "export"
            out2 = Path(td2) / "export"
            r1 = export_mod.export_bundles(REPO_ROOT, out1, target="portable", make_zip=True)
            r2 = export_mod.export_bundles(REPO_ROOT, out2, target="portable", make_zip=True)
            self.assertEqual(r1["export_sha256"], r2["export_sha256"])
            b1 = {b["name"]: b for b in r1["bundles"]}
            b2 = {b["name"]: b for b in r2["bundles"]}
            self.assertEqual(set(b1.keys()), set(b2.keys()))
            for name in sorted(b1):
                self.assertEqual(b1[name]["sha256"], b2[name]["sha256"], name)
                self.assertEqual(b1[name]["zip_sha256"], b2[name]["zip_sha256"], name)
                self.assertEqual(
                    (out1 / f"{name}.zip").read_bytes(),
                    (out2 / f"{name}.zip").read_bytes(),
                    f"ZIP bytes diverged for {name}",
                )

    def test_verify_10_hosts_and_l1_budget_negative_cases(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "export"
            export_mod.export_bundles(REPO_ROOT, out, target="portable", make_zip=True)
            hv_ok = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertTrue(hv_ok["ok"], hv_ok["errors"])
            self.assertEqual(hv_ok["host_count"], 10)
            host_ids = {h["id"] for h in hv_ok["hosts"]}
            self.assertIn("grok-bot", host_ids)
            self.assertIn("openbot", host_ids)

            # Negative 1: missing host (openbot removed) in copied repo config
            fake_repo = Path(td) / "fake_repo"
            (fake_repo / "shared").mkdir(parents=True)
            (fake_repo / "scripts" / "ci").mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "scripts/ci/check_l1_skill_budget.py", fake_repo / "scripts/ci/check_l1_skill_budget.py")
            shutil.copy2(REPO_ROOT / "shared/l1-description-budget.json", fake_repo / "shared/l1-description-budget.json")
            shutil.copy2(REPO_ROOT / "SKILL.md", fake_repo / "SKILL.md")
            cfg = json.loads((REPO_ROOT / "shared/portable-export.json").read_text(encoding="utf-8"))
            cfg["chaosengine_hosts"] = [h for h in cfg["chaosengine_hosts"] if h["id"] != "openbot"]
            (fake_repo / "shared/portable-export.json").write_text(json.dumps(cfg), encoding="utf-8")
            hv_miss = export_mod.verify_10_host_export(out, repo_root=fake_repo, target="portable")
            self.assertFalse(hv_miss["ok"])
            self.assertTrue(any("openbot" in e or "expected exactly 10" in e for e in hv_miss["errors"]), hv_miss["errors"])

            # Negative 2: exported bundle description exceeds max_per_skill_bytes
            budget_cfg = json.loads((REPO_ROOT / "shared/l1-description-budget.json").read_text(encoding="utf-8"))
            max_per = int(budget_cfg["max_per_skill_bytes"])
            sp = out / "shorts-producer" / "SKILL.md"
            orig_text = sp.read_text(encoding="utf-8")
            long_desc = "Use when testing " + ("x" * max_per) + "."
            sp.write_text(
                f"---\nname: shorts-producer\ndescription: {long_desc}\n---\n# body\n",
                encoding="utf-8",
            )
            hv_over = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv_over["ok"])
            self.assertTrue(any(f"> {max_per} B" in e for e in hv_over["errors"]), hv_over["errors"])
            sp.write_text(orig_text, encoding="utf-8")

            # Negative 3: 'an retro' typo in exported bundle description
            sp.write_text(
                "---\nname: shorts-producer\ndescription: Use when building an retro vertical Short.\n---\n# body\n",
                encoding="utf-8",
            )
            hv_typo = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv_typo["ok"])
            self.assertTrue(any("an retro" in e for e in hv_typo["errors"]), hv_typo["errors"])

    def test_verify_10_host_zip_tampering_and_missing_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "export"
            export_mod.export_bundles(REPO_ROOT, out, target="portable", make_zip=True)
            sp_dir = out / "shorts-producer"
            sp_zip = out / "shorts-producer.zip"
            orig_zip_bytes = sp_zip.read_bytes()

            def _rewrite_zip(transform) -> None:
                with zipfile.ZipFile(sp_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    transform(zf)

            base_files = sorted(
                (f for f in sp_dir.rglob("*") if f.is_file()),
                key=lambda p: p.relative_to(sp_dir).as_posix(),
            )

            # 1. Extra member
            def add_extra(zf: zipfile.ZipFile) -> None:
                for f in base_files:
                    zi = zipfile.ZipInfo(f.relative_to(sp_dir).as_posix(), date_time=export_mod.DETERMINISTIC_ZIP_DATE_TIME)
                    zi.external_attr = export_mod.FIXED_ZIP_EXTERNAL_ATTR
                    zf.writestr(zi, f.read_bytes())
                zi = zipfile.ZipInfo("sneaky.txt", date_time=export_mod.DETERMINISTIC_ZIP_DATE_TIME)
                zi.external_attr = export_mod.FIXED_ZIP_EXTERNAL_ATTR
                zf.writestr(zi, b"extra")

            _rewrite_zip(add_extra)
            hv = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv["ok"])
            self.assertTrue(any("extra member" in e for e in hv["errors"]), hv["errors"])

            # 2. Missing member
            def drop_first(zf: zipfile.ZipFile) -> None:
                for f in base_files[1:]:
                    zi = zipfile.ZipInfo(f.relative_to(sp_dir).as_posix(), date_time=export_mod.DETERMINISTIC_ZIP_DATE_TIME)
                    zi.external_attr = export_mod.FIXED_ZIP_EXTERNAL_ATTR
                    zf.writestr(zi, f.read_bytes())

            _rewrite_zip(drop_first)
            hv = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv["ok"])
            self.assertTrue(any("missing member" in e for e in hv["errors"]), hv["errors"])

            # 3. Zip-Slip ../evil.txt
            def add_zip_slip(zf: zipfile.ZipFile) -> None:
                for f in base_files:
                    zi = zipfile.ZipInfo(f.relative_to(sp_dir).as_posix(), date_time=export_mod.DETERMINISTIC_ZIP_DATE_TIME)
                    zi.external_attr = export_mod.FIXED_ZIP_EXTERNAL_ATTR
                    zf.writestr(zi, f.read_bytes())
                zi = zipfile.ZipInfo("../evil.txt", date_time=export_mod.DETERMINISTIC_ZIP_DATE_TIME)
                zi.external_attr = export_mod.FIXED_ZIP_EXTERNAL_ATTR
                zf.writestr(zi, b"pwn")

            _rewrite_zip(add_zip_slip)
            hv = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv["ok"])
            self.assertTrue(any("unsafe member" in e and "../evil.txt" in e for e in hv["errors"]), hv["errors"])

            # 4a. Altered size caught before decompression
            def alter_size(zf: zipfile.ZipFile) -> None:
                for idx, f in enumerate(base_files):
                    zi = zipfile.ZipInfo(f.relative_to(sp_dir).as_posix(), date_time=export_mod.DETERMINISTIC_ZIP_DATE_TIME)
                    zi.external_attr = export_mod.FIXED_ZIP_EXTERNAL_ATTR
                    data = f.read_bytes()
                    if idx == 0:
                        data = data + b"\n# tampered\n"
                    zf.writestr(zi, data)

            _rewrite_zip(alter_size)
            hv = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv["ok"])
            self.assertTrue(any("size mismatch" in e for e in hv["errors"]), hv["errors"])

            # 4b. Same-size altered bytes caught by streaming SHA-256
            def alter_bytes(zf: zipfile.ZipFile) -> None:
                for idx, f in enumerate(base_files):
                    zi = zipfile.ZipInfo(f.relative_to(sp_dir).as_posix(), date_time=export_mod.DETERMINISTIC_ZIP_DATE_TIME)
                    zi.external_attr = export_mod.FIXED_ZIP_EXTERNAL_ATTR
                    data = f.read_bytes()
                    if idx == 0:
                        data = bytes([data[0] ^ 0x01]) + data[1:]
                    zf.writestr(zi, data)

            _rewrite_zip(alter_bytes)
            hv = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv["ok"])
            self.assertTrue(any("SHA-256 mismatch" in e for e in hv["errors"]), hv["errors"])

            # 5. Non-deterministic timestamp
            def bad_ts(zf: zipfile.ZipFile) -> None:
                for idx, f in enumerate(base_files):
                    dt = (2025, 6, 15, 12, 0, 0) if idx == 0 else export_mod.DETERMINISTIC_ZIP_DATE_TIME
                    zi = zipfile.ZipInfo(f.relative_to(sp_dir).as_posix(), date_time=dt)
                    zi.external_attr = export_mod.FIXED_ZIP_EXTERNAL_ATTR
                    zf.writestr(zi, f.read_bytes())

            _rewrite_zip(bad_ts)
            hv = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv["ok"])
            self.assertTrue(any("non-deterministic timestamp" in e for e in hv["errors"]), hv["errors"])

            # Restore clean zip and verify missing bundle directory fails
            sp_zip.write_bytes(orig_zip_bytes)
            hv_clean = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertTrue(hv_clean["ok"], hv_clean["errors"])

            shutil.rmtree(sp_dir)
            hv_miss = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv_miss["ok"])
            self.assertTrue(any("Missing expected exported bundle" in e and "shorts-producer" in e for e in hv_miss["errors"]), hv_miss["errors"])

    def test_symlinks_rejected_everywhere(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            outside = Path(td) / "outside.txt"
            outside.write_text("secret", encoding="utf-8")
            out = Path(td) / "export"
            export_mod.export_bundles(REPO_ROOT, out, target="portable", make_zip=True)
            sp_dir = out / "shorts-producer"
            sym = sp_dir / "escape_link.txt"
            sym.symlink_to(outside)

            with self.assertRaises(ValueError):
                export_mod.compute_bundle_sha256(sp_dir)

            errs = export_mod.verify_export(out, target="portable")
            self.assertTrue(any("symlink" in e.lower() for e in errs), errs)

            hv = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv["ok"])
            self.assertTrue(any("symlink" in e.lower() for e in hv["errors"]), hv["errors"])

    def test_empty_description_and_missing_l1_module_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "export"
            export_mod.export_bundles(REPO_ROOT, out, target="portable", make_zip=True)
            sp = out / "shorts-producer" / "SKILL.md"
            orig_text = sp.read_text(encoding="utf-8")
            sp.write_text("---\nname: shorts-producer\ndescription: \"   \"\n---\n# body\n", encoding="utf-8")
            hv_empty = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv_empty["ok"])
            self.assertTrue(any("description" in e.lower() for e in hv_empty["errors"]), hv_empty["errors"])
            sp.write_text(orig_text, encoding="utf-8")

            # Missing check_l1_skill_budget.py fails closed (no silent fallback)
            fake_repo = Path(td) / "fake_repo"
            (fake_repo / "shared").mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "shared/portable-export.json", fake_repo / "shared/portable-export.json")
            shutil.copy2(REPO_ROOT / "shared/l1-description-budget.json", fake_repo / "shared/l1-description-budget.json")
            hv_nol1 = export_mod.verify_10_host_export(out, repo_root=fake_repo, target="portable")
            self.assertFalse(hv_nol1["ok"])
            self.assertTrue(any("check_l1_skill_budget" in e for e in hv_nol1["errors"]), hv_nol1["errors"])

    def test_root_bundle_90_file_budget_consistency(self) -> None:
        rep = {
            "target": "portable",
            "bundle_count": 2,
            "skills_covered": 1,
            "export_sha256": "0" * 64,
            "excluded_stubs": [],
            "bundles": [
                {"name": "video-producer", "kind": "root", "skills": [], "file_count": 85, "sha256": "a" * 64, "zip_sha256": None},
                {"name": "shorts-producer", "kind": "single", "skills": ["shorts-producer"], "file_count": 85, "sha256": "b" * 64, "zip_sha256": None},
            ],
        }
        mig = export_mod.build_migration_manifest(rep)
        by_name = {b["bundle"]: b for b in mig["bundles"]}
        self.assertTrue(by_name["video-producer"]["within_file_budget"])
        self.assertFalse(by_name["shorts-producer"]["within_file_budget"])
        self.assertEqual(mig["root_max_files"], 90)
        self.assertEqual(mig["max_files_per_bundle"], 80)

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out"
            for bname in ("video-producer", "shorts-producer"):
                bd = out / bname
                bd.mkdir(parents=True)
                (bd / "SKILL.md").write_text(f"---\nname: {bname}\ndescription: Use when testing {bname}.\n---\n", encoding="utf-8")
                for i in range(84):
                    (bd / f"f{i:02d}.txt").write_text("ok", encoding="utf-8")
            errs = export_mod.verify_export(out, target="portable", repo_root=REPO_ROOT)
            self.assertFalse(any("video-producer" in e and "exceeds limit" in e for e in errs), errs)
            self.assertTrue(any("shorts-producer" in e and "exceeds limit 80" in e for e in errs), errs)

    def test_cli_and_export_reject_symlink_out_without_deleting_target(self) -> None:
        import subprocess

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            target_dir = root / "victim_target"
            target_dir.mkdir()
            sentinel = target_dir / "keep_me.txt"
            sentinel.write_text("do not delete", encoding="utf-8")
            sym_out = root / "sym_out"
            sym_out.symlink_to(target_dir)

            # Direct export_bundles() must fail before rmtree
            with self.assertRaises(ValueError):
                export_mod.export_bundles(REPO_ROOT, sym_out, target="portable")
            self.assertTrue(sentinel.is_file(), "symlink target must not be deleted by export_bundles")

            # CLI --out pointing to symlink must exit 1 without deleting target
            cp = subprocess.run(
                [sys.executable, str(MOD_PATH), "--out", str(sym_out), "--target", "portable"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(cp.returncode, 1, cp.stdout + cp.stderr)
            self.assertIn("symlink", cp.stderr.lower())
            self.assertTrue(sentinel.is_file(), "symlink target must not be deleted by CLI")

            # CLI --out with symlink ancestor must also exit 1 without deleting target
            sub_out = sym_out / "nested_child"
            cp2 = subprocess.run(
                [sys.executable, str(MOD_PATH), "--out", str(sub_out), "--target", "portable"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(cp2.returncode, 1, cp2.stdout + cp2.stderr)
            self.assertIn("symlink", cp2.stderr.lower())
            self.assertTrue(sentinel.is_file())

    def test_r2_strict_host_types_config_symlinks_and_bad_utf8(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "export"
            export_mod.export_bundles(REPO_ROOT, out, target="portable", make_zip=True)

            # 1. Invalid types in chaosengine_hosts & invalid top-level max_files
            fake_repo = Path(td) / "fake_repo"
            (fake_repo / "shared").mkdir(parents=True)
            (fake_repo / "scripts" / "ci").mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "scripts/ci/check_l1_skill_budget.py", fake_repo / "scripts/ci/check_l1_skill_budget.py")
            shutil.copy2(REPO_ROOT / "shared/l1-description-budget.json", fake_repo / "shared/l1-description-budget.json")
            shutil.copy2(REPO_ROOT / "SKILL.md", fake_repo / "SKILL.md")
            cfg = json.loads((REPO_ROOT / "shared/portable-export.json").read_text(encoding="utf-8"))
            cfg["max_files"] = True
            cfg["per_bundle_max_files"] = 0
            cfg["chaosengine_hosts"][0]["max_bundles"] = True
            cfg["chaosengine_hosts"][0]["max_files_per_bundle"] = "80"
            cfg["chaosengine_hosts"][0]["portable_mime_required"] = "yes"
            (fake_repo / "shared/portable-export.json").write_text(json.dumps(cfg), encoding="utf-8")
            hv_bad = export_mod.verify_10_host_export(out, repo_root=fake_repo, target="portable")
            self.assertFalse(hv_bad["ok"])
            joined = "\n".join(hv_bad["errors"])
            self.assertIn("'max_files' must be a positive integer", joined)
            self.assertIn("'per_bundle_max_files' must be a positive integer", joined)
            self.assertIn("'max_bundles' must be a positive integer", joined)
            self.assertIn("'max_files_per_bundle' must be a positive integer", joined)
            self.assertIn("'portable_mime_required' must be a boolean", joined)

            # 2. Symlink config files rejected
            real_cfg = Path(td) / "real_cfg.json"
            real_cfg.write_text((REPO_ROOT / "shared/portable-export.json").read_text(encoding="utf-8"), encoding="utf-8")
            real_bgt = Path(td) / "real_bgt.json"
            real_bgt.write_text((REPO_ROOT / "shared/l1-description-budget.json").read_text(encoding="utf-8"), encoding="utf-8")
            sym_repo = Path(td) / "sym_repo"
            (sym_repo / "shared").mkdir(parents=True)
            (sym_repo / "scripts" / "ci").mkdir(parents=True)
            shutil.copy2(REPO_ROOT / "scripts/ci/check_l1_skill_budget.py", sym_repo / "scripts/ci/check_l1_skill_budget.py")
            (sym_repo / "shared/portable-export.json").symlink_to(real_cfg)
            (sym_repo / "shared/l1-description-budget.json").symlink_to(real_bgt)
            hv_sym = export_mod.verify_10_host_export(out, repo_root=sym_repo, target="portable")
            self.assertFalse(hv_sym["ok"])
            self.assertTrue(any("symlink portable export config" in e for e in hv_sym["errors"]), hv_sym["errors"])
            self.assertTrue(any("symlink L1 description budget config" in e for e in hv_sym["errors"]), hv_sym["errors"])

            # 3. Non-UTF-8 markdown file reports error instead of crashing
            bad_md = out / "shorts-producer" / "bad_encoding.md"
            bad_md.write_bytes(b"\xff\xfe\x80invalid utf8")
            errs = export_mod.verify_export(out, target="portable", repo_root=REPO_ROOT)
            self.assertTrue(any("unreadable markdown" in e and "bad_encoding.md" in e for e in errs), errs)
            hv_utf8 = export_mod.verify_10_host_export(out, repo_root=REPO_ROOT, target="portable")
            self.assertFalse(hv_utf8["ok"])
            self.assertTrue(any("unreadable markdown" in e and "bad_encoding.md" in e for e in hv_utf8["errors"]), hv_utf8["errors"])


if __name__ == "__main__":
    unittest.main()
