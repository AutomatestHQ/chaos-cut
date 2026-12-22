# SPDX-License-Identifier: Apache-2.0
"""Unit tests for CCUT-W3 commercial triple-SPDX denylist, Remotion 5.0 hold, kokoro disable, and doctor VRAM gate."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "scripts" / "setup"))
import check_updates  # noqa: E402
import doctor  # noqa: E402
import house_standards  # noqa: E402
import rog_digital_twin_runner as twin  # noqa: E402
import validate_licences as vl  # noqa: E402


class TestLicenceHoldsAndDoctorVram(unittest.TestCase):
    def test_remotion_5_hold_catches_ranges_and_v5(self) -> None:
        self.assertEqual(vl.check_remotion_spec("remotion", "4.0.550"), [])
        self.assertEqual(vl.check_remotion_spec("@remotion/cli", "4.0.550"), [])
        for bad in (
            "5.0.0", "5.1.2-beta.0", "^4.0.550", ">=4.0.550", "~4.0.550", "*", "latest",
            "4.x", "4.*", "4.0.x", "4.0.0 - 5.0.0", "4.0.550 || 5.0.0", "4", "4.0", "04.0.550",
        ):
            with self.subTest(spec=bad):
                errs = vl.check_remotion_spec("remotion", bad)
                self.assertTrue(errs and vl.HOLD_REMOTION_5_CODE in errs[0], errs)
                self.assertIsNotNone(check_updates.remotion_hold_violation("@remotion/cli", bad))
        self.assertTrue(vl.check_remotion_spec("my-remotion", "npm:remotion@5.0.0"))
        self.assertTrue(vl.check_remotion_spec("x", "npm:@remotion/cli@5.0.0"))

    def test_triple_spdx_denylist_blocks_every_banned_package(self) -> None:
        banned_assets = [
            {"id": "a1", "model": "fish-speech-v1.5"},
            {"id": "a2", "model": "s2-pro"},
            {"id": "a3", "source": "audiocraft"},
            {"id": "a4", "model": "musicgen-medium"},
            {"id": "a5", "package": "@revideo/core"},
            {"id": "a6", "package": "@ffmpeg-installer/ffmpeg"},
            {"id": "a7", "package": "@theatre/studio"},
            {"id": "a8", "package": "theatric"},
            {"id": "a9", "package": "pedalboard"},
            {"id": "a10", "model": "kokoro-82m"},
            {"id": "a11", "package": "espeak-ng"},
            {"id": "a12", "model": "f5-tts"},
            {"id": "a13", "model": "ben3"},
            {"id": "a14", "backbone": "dinov3"},
            {"id": "a15", "model": "trellis"},
            {"id": "a16", "model": "instantmesh"},
            {"id": "a17", "model": "hunyuan3d-2"},
            {"id": "a18", "package": "lygia"},
            {"id": "a19", "model": "wan2.2"},
        ]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for asset in banned_assets:
                with self.subTest(asset=asset):
                    self.assertTrue(vl.check_asset(root, asset), f"should reject {asset}")
            (root / "package.json").write_text(
                json.dumps({
                    "dependencies": {"remotion": "^4.0.550", "x": "npm:@theatre/studio@0.7.0"},
                    "overrides": {"@ffmpeg-installer/ffmpeg": "1.1.0"},
                }),
                encoding="utf-8",
            )
            probs = vl.validate_pack(root, [])
            self.assertTrue(any(vl.HOLD_REMOTION_5_CODE in p for p in probs), probs)
            self.assertTrue(any("@theatre/studio" in p for p in probs), probs)
            self.assertTrue(any("@ffmpeg-installer/*" in p for p in probs), probs)
            self.assertEqual(vl.check_banned_token("garden_trellis.png", "asset"), [])

    def test_kokoro_disabled_and_banned_audio_checkpoints(self) -> None:
        self.assertNotIn("kokoro-82m", twin.APPROVED_MODELS)
        self.assertIn("kokoro-82m", twin.BLOCKED_MODELS)
        self.assertFalse(twin.BLOCKED_MODELS["kokoro-82m"].commercial_safe)
        self.assertIn("espeak-ng", twin.BLOCKED_MODELS["kokoro-82m"].spdx)
        for mid in ("fish-speech", "fish-speech-s2-pro", "s2-pro", "espeak-ng", "audiocraft", "musicgen", "f5-tts"):
            self.assertIn(mid, twin.BLOCKED_MODELS)

    def test_doctor_gpu_vram_budget_uses_derived_house_limits(self) -> None:
        guard = house_standards.vram_limits()["guard_mib"]
        with mock.patch.object(doctor.shutil, "which", return_value="/usr/bin/nvidia-smi"):
            doctor.ROWS.clear()
            with mock.patch.object(doctor, "run", return_value=(0, f"RTX 3060, 550.0, 6144, {guard + 100}, 100, 45")):
                doctor.check_gpu()
            self.assertEqual([r["status"] for r in doctor.ROWS], ["PASS", "PASS"])

            doctor.ROWS.clear()
            with mock.patch.object(doctor, "run", return_value=(0, f"RTX 3060, 550.0, 6144, {guard - 500}, 1900, 50")):
                doctor.check_gpu()
            self.assertEqual(doctor.ROWS[1]["status"], "WARN")

            doctor.ROWS.clear()
            with mock.patch.object(doctor, "run", return_value=(0, f"Tiny GPU, 550.0, {guard - 100}, {guard - 200}, 100, 40")):
                doctor.check_gpu()
            self.assertEqual(doctor.ROWS[1]["status"], "FAIL")

    def test_check_updates_flags_remotion_5_upstream(self) -> None:
        lock = {"models": [], "binaries": [], "fonts": []}
        deps = {"items": [{"id": "remotion", "layer": "node", "verification": "verified", "verified_at": "2026-12-20", "evidence": "test"}]}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            pj = root / "skills/remotion-vertical-short/templates/package.json"
            pj.parent.mkdir(parents=True)
            pj.write_text(json.dumps({"dependencies": {"remotion": "4.0.550"}}), encoding="utf-8")

            def fake_fetch(url, raw=False):
                return {"version": "5.0.0"}

            rows = check_updates.run(lock, deps, fake_fetch, root=root)
            self.assertIn("HOLD_REMOTION_5_LICENSE_REVIEW", rows[0]["status"])

    def test_publish_gate_blocks_remotion_5_package_json(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "package.json").write_text(json.dumps({"dependencies": {"remotion": "5.0.0"}}), encoding="utf-8")
            manifest = root / "m.json"
            manifest.write_text(json.dumps({
                "schema": "video-producer/publish-manifest/v1",
                "video_id": "v1",
                "brand": "retro",
                "format": "short",
                "platform": "youtube",
                "publish": False,
                "visibility": "private",
                "metadata_file": "meta.json",
                "games": [],
                "rights": {"monetised": False, "commentary_present": True},
                "ai": {},
                "declarations": {},
                "dubbing": {},
                "captions": {},
                "delivery": {"target": "drive-job-folder"},
            }), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "skills/publish-gate/scripts/publish_gate.py"), str(manifest), "--phase", "ingest", "--only", "structure", "--json"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(proc.returncode, 1)
            rep = json.loads(proc.stdout)
            self.assertTrue(any(r["id"].endswith("remotion_and_spdx_hold") and vl.HOLD_REMOTION_5_CODE in r["msg"] for r in rep["results"]))


if __name__ == "__main__":
    unittest.main()
