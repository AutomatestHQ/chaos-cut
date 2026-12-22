#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for issue #65 repo drift fixes (placeholder package gate and skill/template doc fixes)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / "skills/anime-character-package"
sys.path.insert(0, str(SK / "scripts"))
import make_placeholder_package as mp  # noqa: E402
import validate_anime_package as vp  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

STATE = ROOT / ".chaos-engine-state"
STATE.mkdir(exist_ok=True)
VALIDATOR = SK / "scripts/validate_anime_package.py"


def _tmp() -> tempfile.TemporaryDirectory:
    return tempfile.TemporaryDirectory(dir=STATE, prefix="drift-65-test-")


def _load(pkg: Path) -> dict:
    return json.loads((pkg / "character.json").read_text(encoding="utf-8"))


def _save(pkg: Path, manifest: dict) -> None:
    (pkg / "character.json").write_text(json.dumps(manifest), encoding="utf-8")


def _make_real_pkg(base: Path, name: str = "real") -> Path:
    pkg = mp.build(base / name, 270, 480, 1)
    m = _load(pkg)
    m["character"]["id"] = "real-host"
    m["character"]["name"] = "Real Host"
    m["provenance"]["records"] = [
        {
            "id": "fixture",
            "source": "human_drawn",
            "artist": "Test Artist",
            "date": "2026-12-14",
            "applies_to": ["*"],
            "licence": "Work for hire",
            "approved_by_owner": False,
        }
    ]
    _save(pkg, m)
    return pkg


def _run_cli(pkg: Path, *extra: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(
        [sys.executable, str(VALIDATOR), str(pkg), "--allow-small", *extra],
        capture_output=True,
        text=True,
        env=env,
    )


class TestPlaceholderPackageGate(unittest.TestCase):
    def setUp(self) -> None:
        self._t = _tmp()
        self.base = Path(self._t.name)

    def tearDown(self) -> None:
        self._t.cleanup()

    def test_real_non_placeholder_package_passes(self) -> None:
        pkg = _make_real_pkg(self.base)
        res = vp.validate(pkg, strict=True, allow_small=True)
        self.assertTrue(res["ok"], res)
        cli = _run_cli(pkg, "--strict")
        self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)

        m = _load(pkg)
        m["placeholder"] = False
        _save(pkg, m)
        self.assertTrue(vp.validate(pkg, strict=True, allow_small=True)["ok"])

    def test_placeholder_package_fails_without_exemption(self) -> None:
        pkg = _make_real_pkg(self.base, "ph-pkg")
        m = _load(pkg)
        m["placeholder"] = True
        _save(pkg, m)

        res = vp.validate(pkg, allow_small=True)
        self.assertFalse(res["ok"])
        self.assertTrue(any("placeholder" in e.lower() and "owner_exemption" in e for e in res["errors"]), res["errors"])

        cli = _run_cli(pkg)
        self.assertNotEqual(cli.returncode, 0)
        self.assertIn("placeholder", cli.stdout.lower())

    def test_placeholder_package_with_complete_owner_exemption_passes(self) -> None:
        pkg = _make_real_pkg(self.base, "ph-exempt")
        m = _load(pkg)
        m["placeholder"] = True
        m["owner_exemption"] = {
            "by": "the owner",
            "date": "2026-12-14",
            "note": "Approved temporary shape-only stand-in for layout test.",
        }
        _save(pkg, m)

        res = vp.validate(pkg, strict=True, allow_small=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["info"].get("placeholder_exempted_by"), "the owner")

        cli = _run_cli(pkg, "--strict")
        self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)

    def test_exemption_missing_by_fails(self) -> None:
        pkg = _make_real_pkg(self.base, "ph-missing-by")
        m = _load(pkg)
        m["placeholder"] = True
        m["owner_exemption"] = {
            "date": "2026-12-14",
            "note": "Missing owner name.",
        }
        _save(pkg, m)

        res = vp.validate(pkg, allow_small=True)
        self.assertFalse(res["ok"])
        self.assertTrue(any("by" in e and "owner_exemption" in e for e in res["errors"]), res["errors"])

        cli = _run_cli(pkg)
        self.assertNotEqual(cli.returncode, 0)

        m["owner_exemption"]["by"] = "   "
        _save(pkg, m)
        self.assertFalse(vp.validate(pkg, allow_small=True)["ok"])

    def test_layer_placeholder_and_provenance_kind_or_source_fail_until_exempted(self) -> None:
        # Layer-level placeholder flag
        pkg_layer = _make_real_pkg(self.base, "ph-layer")
        m = _load(pkg_layer)
        m["layers"][0]["placeholder"] = True
        _save(pkg_layer, m)
        self.assertFalse(vp.validate(pkg_layer, allow_small=True)["ok"])
        m["owner_exemption"] = {"by": "the owner", "date": "2026-12-14", "note": "Single layer stand-in."}
        _save(pkg_layer, m)
        self.assertTrue(vp.validate(pkg_layer, strict=True, allow_small=True)["ok"])

        # Provenance kind and source values: placeholder and shape-only
        for field in ("kind", "source"):
            for value in ("placeholder", "shape-only"):
                pkg = _make_real_pkg(self.base, f"ph-{field}-{value}")
                m = _load(pkg)
                m["provenance"]["records"][0][field] = value
                _save(pkg, m)
                res = vp.validate(pkg, allow_small=True)
                self.assertFalse(res["ok"], f"{field}={value} must fail without exemption")
                m["owner_exemption"] = {"by": "the owner", "date": "2026-12-14", "note": "Explicit test exemption."}
                _save(pkg, m)
                res_ok = vp.validate(pkg, strict=True, allow_small=True)
                self.assertTrue(res_ok["ok"], f"{field}={value} should pass with exemption: {res_ok}")


class TestPlaceholderGeneratorOutputIsRefused(unittest.TestCase):
    """The unmodified output of make_placeholder_package.py (provenance synthetic_test_fixture) must not pass as a deliverable."""

    def setUp(self) -> None:
        self._t = _tmp()
        self.base = Path(self._t.name)

    def tearDown(self) -> None:
        self._t.cleanup()

    def test_raw_generator_output_fails_without_exemption(self) -> None:
        pkg = mp.build(self.base / "raw", 270, 480, 1)
        self.assertEqual(_load(pkg)["provenance"]["records"][0]["source"], "synthetic_test_fixture")
        res = vp.validate(pkg, allow_small=True)
        self.assertFalse(res["ok"], res)
        self.assertTrue(any("synthetic_test_fixture" in e and "owner_exemption" in e for e in res["errors"]), res["errors"])
        cli = _run_cli(pkg)
        self.assertNotEqual(cli.returncode, 0)
        self.assertIn("synthetic_test_fixture", cli.stdout)

    def test_raw_generator_output_passes_with_complete_exemption_or_fixture_flag(self) -> None:
        pkg = mp.build(self.base / "raw-ok", 270, 480, 1)
        self.assertTrue(vp.validate(pkg, allow_small=True, allow_fixture=True)["ok"])
        self.assertEqual(_run_cli(pkg, "--allow-fixture").returncode, 0)
        m = _load(pkg)
        m["owner_exemption"] = {"by": "the owner", "date": "2026-12-14", "note": "Approved fixture stand-in (test)."}
        _save(pkg, m)
        res = vp.validate(pkg, allow_small=True)
        self.assertTrue(res["ok"], res)
        self.assertEqual(_run_cli(pkg).returncode, 0)

    def test_exemption_date_must_be_a_real_iso_date(self) -> None:
        pkg = mp.build(self.base / "raw-date", 270, 480, 1)
        m = _load(pkg)
        m["owner_exemption"] = {"by": "the owner", "date": "yesterday", "note": "Not a date."}
        _save(pkg, m)
        res = vp.validate(pkg, allow_small=True)
        self.assertFalse(res["ok"], res)
        self.assertTrue(any("YYYY-MM-DD" in e for e in res["errors"]), res["errors"])


class TestDriftDocs(unittest.TestCase):
    def test_anime_short_checklist_points_to_real_render_short(self) -> None:
        checklist = (ROOT / "templates/automatest-anime-short/RUN_CHECKLIST.md").read_text(encoding="utf-8")
        self.assertIn("skills/remotion-vertical-short/scripts/render_short.sh", checklist)
        self.assertNotIn("automatest-anime-short/render_short.sh", checklist)

    def test_documentary_broll_font_comes_from_brand_kit(self) -> None:
        text = (ROOT / "skills/no-source-documentary-broll/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("brand kit", text)
        self.assertIn("IBM Plex", text)
        self.assertIn("Handjet", text)
        self.assertNotIn("inside the safe box, in Handjet.", text)

    def test_training_skill_notes_launch_video_1080p60(self) -> None:
        text = (overlay_path("skills/automatest-training/SKILL.md")).read_text(encoding="utf-8")
        self.assertIn("30 fps", text)
        self.assertIn("1080p60", text)
        self.assertIn("skills/automatest-launch-video", text)
        self.assertIn("2026-12-14", text)
        self._launch_pointer_is_honest(text)

    def test_video_producer_router_row_notes_launch_mode(self) -> None:
        overlay_path("skills/automatest-training/SKILL.md")
        text = (ROOT / "references/house/router.md").read_text(encoding="utf-8")
        row = next(ln for ln in text.splitlines() if "skills/automatest-training" in ln)
        self.assertIn("30 fps", row)
        self.assertIn("1080p60", row)
        self.assertIn("skills/automatest-launch-video", row)
        self._launch_pointer_is_honest(row)

    def _launch_pointer_is_honest(self, text: str) -> None:
        """Until PR #69 puts the skill on main the pointer must say so; once the path exists the note must be gone."""
        if (overlay_path("skills/automatest-launch-video")).exists():
            self.assertNotIn("lands with PR #69", text)
        else:
            self.assertIn("lands with PR #69", text)

    def test_spec_documents_placeholder_and_owner_exemption(self) -> None:
        spec = (SK / "references/SPEC.md").read_text(encoding="utf-8")
        self.assertIn("placeholder", spec)
        self.assertIn("owner_exemption", spec)
        self.assertIn("shape-only", spec)


if __name__ == "__main__":
    unittest.main()
