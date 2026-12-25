#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for the canonical Automatest brand kit and logo_usage_check.py (issue #63)."""
from __future__ import annotations

import json
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / 'tests'))
from overlay_support import overlay_dir_or_repo, overlay_path  # noqa: E402
KIT_PATH = overlay_dir_or_repo("shared/brand/automatest/brand-kit.json")
REGISTRY_PATH = REPO_ROOT / "shared" / "brand-logos" / "registry.json"
CHECK_SCRIPT = REPO_ROOT / "skills" / "brand-kit-manifest" / "scripts" / "logo_usage_check.py"
ISOLATION_SCRIPT = REPO_ROOT / "skills" / "brand-kit-manifest" / "scripts" / "brand_isolation_check.py"

sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
import house_standards  # noqa: E402


def _scratch_tempdir() -> tempfile.TemporaryDirectory[str]:
    """Create a TemporaryDirectory using standard TMPDIR."""
    return tempfile.TemporaryDirectory()


def _make_minimal_png(width: int = 8, height: int = 8) -> bytes:
    """Build a valid tiny stand-in RGBA PNG in memory."""
    def _chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x10\x20\x30\xff" * width for _ in range(height))
    idat = zlib.compress(raw)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _run_check(*extra_args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(CHECK_SCRIPT), *extra_args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def setUpModule() -> None:
    overlay_path("shared/brand/automatest/brand-kit.json")  # skips when the private overlay is absent


class TestAutomatestBrandKit(unittest.TestCase):
    def test_canonical_kit_validates(self) -> None:
        res = _run_check("--kit", str(KIT_PATH))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("PASS", res.stdout)

        kit = json.loads(KIT_PATH.read_text(encoding="utf-8"))
        self.assertEqual(kit["schema"], "video-producer.brand-kit.v1")
        self.assertEqual(
            set(kit["palette"]),
            {"primary_blue", "deep_blue", "night_navy", "red", "amber", "light_wash", "ink", "slate"},
        )
        self.assertIn(kit["min_size_rules"]["status"], {"provisional", "confirmed"})
        self.assertIsInstance(kit["gaps"], list)
        self.assertEqual(
            set(kit["logos"]["entries"]),
            {"wordmark_clean", "gear_motif_a", "gear_motif_b"},
        )
        self.assertIn("chaosengine", kit["related_marks"])
        self.assertIn("shaft-engine", kit["related_marks"])
        if kit.get("design_system") == "caliber-v2":
            self.assertIs(kit.get("rerender_locked_episodes"), False)
            self.assertEqual(kit.get("geometry_id"), "caliber-v1")
            for sibling in ("chaosterminal", "chaoscontrol", "chaoscut", "chaoshub"):
                self.assertIn(sibling, kit["related_marks"])
        self.assertTrue(kit["related_marks"]["chaosengine"]["usage_rules"]["flat_no_glow"])
        self.assertEqual(kit["related_marks"]["chaosengine"]["usage_rules"]["clear_space"], "red-core width")

        min_ratio = float(house_standards.get("typography.palette.min_contrast_ratio"))
        for pair in kit["contrast_pairs"]:
            self.assertGreaterEqual(pair["wcag_ratio"], min_ratio, pair["name"])

    def test_official_asset_passes(self) -> None:
        wordmark = overlay_path("shared/brand-logos/first-party/automatest/wordmark-clean.png")
        chaos_sym = REPO_ROOT / "shared" / "brand-logos" / "first-party" / "chaosengine" / "symbol-dark.svg"
        res = _run_check("--kit", str(KIT_PATH), "--asset", str(wordmark), "--asset", str(chaos_sym))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        self.assertIn("2 assets,", res.stdout)

    def test_tampered_sha256_fails(self) -> None:
        kit = json.loads(KIT_PATH.read_text(encoding="utf-8"))
        kit["logos"]["entries"]["wordmark_clean"]["sha256"] = "0" * 64
        with _scratch_tempdir() as td:
            tampered = Path(td) / "brand-kit.json"
            tampered.write_text(json.dumps(kit, indent=2), encoding="utf-8")
            res = _run_check("--kit", str(tampered))
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn("sha256", res.stdout.lower())

    def test_standin_png_fails_as_asset(self) -> None:
        with _scratch_tempdir() as td:
            standin = Path(td) / "standin-logo.png"
            standin.write_bytes(_make_minimal_png())
            res = _run_check("--kit", str(KIT_PATH), "--asset", str(standin))
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1, res.stdout)
            self.assertIn("stand-in", lines[0].lower())

    def test_low_contrast_pair_fails(self) -> None:
        kit = json.loads(KIT_PATH.read_text(encoding="utf-8"))
        kit["contrast_pairs"].append(
            {
                "name": "amber_on_light_wash",
                "foreground": "amber",
                "background": "light_wash",
                "usage": "Intentional low-contrast test pair",
            }
        )
        with _scratch_tempdir() as td:
            low_kit = Path(td) / "brand-kit.json"
            low_kit.write_text(json.dumps(kit, indent=2), encoding="utf-8")
            res = _run_check("--kit", str(low_kit))
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
            self.assertEqual(len(lines), 1, res.stdout)
            self.assertIn("amber_on_light_wash", lines[0])

    def test_every_font_file_is_verified_and_tamper_fails(self) -> None:
        res = _run_check("--kit", str(KIT_PATH))
        self.assertIn("6 font files", res.stdout)
        kit = json.loads(KIT_PATH.read_text(encoding="utf-8"))
        self.assertNotIn("lock_id", json.dumps(kit["fonts"]))
        cases = {}
        bad_hash = json.loads(json.dumps(kit))
        bad_hash["fonts"]["mono"]["files"][0]["sha256"] = "0" * 64
        cases["sha256"] = bad_hash
        missing = json.loads(json.dumps(kit))
        missing["fonts"]["latin"]["files"][0]["bundled_path"] = "shared/fonts/DoesNotExist.ttf"
        cases["does not exist"] = missing
        wrong_family = json.loads(json.dumps(kit))
        wrong_family["fonts"]["arabic"]["family"] = "IBM Plex Sans Arabic Fake"
        cases["family"] = wrong_family
        bad_lock = json.loads(json.dumps(kit))
        bad_lock["font_locks"]["mono"] = "font-not-in-the-lock"
        cases["not in the lock"] = bad_lock
        for needle, bad in cases.items():
            with _scratch_tempdir() as td:
                p = Path(td) / "brand-kit.json"
                p.write_text(json.dumps(bad, indent=2), encoding="utf-8")
                res = _run_check("--kit", str(p))
                self.assertEqual(res.returncode, 1, (needle, res.stdout + res.stderr))
                self.assertIn(needle, res.stdout, needle)

    def test_pack_dir_checks_delivered_logo_assets(self) -> None:
        wordmark = overlay_path("shared/brand-logos/first-party/automatest/wordmark-clean.png")
        with _scratch_tempdir() as td:
            pack = Path(td) / "pack"
            (pack / "brand" / "automatest").mkdir(parents=True)
            (pack / "brand" / "automatest" / "wordmark-clean.png").write_bytes(wordmark.read_bytes())
            res = _run_check("--kit", str(KIT_PATH), "--pack-dir", str(pack))
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("1 pack logo assets", res.stdout)
            # A stand-in or redrawn mark in the delivered pack fails the gate.
            (pack / "brand" / "automatest" / "gear.png").write_bytes(_make_minimal_png())
            res = _run_check("--kit", str(KIT_PATH), "--pack-dir", str(pack))
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn("stand-in", res.stdout.lower())
            # An empty pack (no logo assets at all) fails closed.
            empty = Path(td) / "empty"
            (empty / "brand").mkdir(parents=True)
            res = _run_check("--kit", str(KIT_PATH), "--pack-dir", str(empty))
            self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
            self.assertIn("no delivered logo assets", res.stdout)

    def test_qa_item_checks_the_delivered_pack(self) -> None:
        qa = (REPO_ROOT / "skills" / "brand-kit-manifest" / "qa.yaml").read_text(encoding="utf-8")
        self.assertIn("--kit <brand-overlay>/brand-kit.json --pack-dir PROJECT_DIR", qa)

    def test_brand_isolation_strict_positive_passes(self) -> None:
        res = subprocess.run(
            [sys.executable, str(ISOLATION_SCRIPT), "--allow", "automatest", "--strict-positive-manifests", str(KIT_PATH)],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
