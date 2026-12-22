# SPDX-License-Identifier: Apache-2.0
"""Unit tests for #5 fail-closed C2PA CLI/CI tooling and #4 RAW_P10_DB silent-fallback audit."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "scripts" / "setup"))
sys.path.insert(0, str(REPO_ROOT / "skills/publish-gate/scripts"))
import check_owner_gates as cog  # noqa: E402
import hidden_markers as hm  # noqa: E402
import publish_gate as pg  # noqa: E402


class TestOwnerGateToolingAndIssue4Audit(unittest.TestCase):
    def test_check_owner_gates_advisory_vs_strict(self) -> None:
        rep = cog.inspect_owner_gates(REPO_ROOT / "shared" / "house-standards.json")
        self.assertFalse(rep["production_ready"])
        ids = {g["id"] for g in rep["open_gates"]}
        self.assertIn("c2pa.public_trust_cert", ids)
        self.assertIn("launch_video.provisional", ids)
        self.assertIn("publish_gate.provisional", ids)
        self.assertIn("ambient.provisional", ids)
        self.assertEqual(cog.main([]), 0)
        self.assertEqual(cog.main(["--strict-production-ready"]), 1)

        with tempfile.TemporaryDirectory() as td:
            clean = Path(td) / "house.json"
            clean.write_text(json.dumps({
                "publish_gate": {"hidden_markers": {"c2pa": {"accepted_validation_failure": "none (public CA)"}}, "provisional": []},
                "retro": {"open_items": []},
                "qa_thresholds": {"matte_flicker": {"status": "locked"}, "edge_halo": {"status": "locked"}},
                "camera": {"status": "locked"},
                "ingest": {"provisional": False},
                "ambient": {"provisional": "", "qa_motion": {"provisional": ""}},
                "launch_video": {"provisional": []},
            }), encoding="utf-8")
            self.assertEqual(cog.main(["--house-json", str(clean), "--strict-production-ready"]), 0)

    def test_publish_gate_require_trusted_c2pa_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_mp4 = root / "final.mp4"
            fake_mp4.write_bytes(b"ftypmp42")
            manifest = {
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
                "ai": {"ai_presenter": True, "embedded_provenance": {"methods": ["xmp-iptc", "c2pa"]}},
                "declarations": {},
                "dubbing": {},
                "captions": {},
                "delivery": {"target": "drive-job-folder"},
            }
            # Missing c2patool fails closed under --require-trusted-c2pa.
            g = pg.Gate(manifest, root, fake_mp4, "pre-delivery", pg.dt.date(2026, 12, 22), root / "out", None, require_trusted_c2pa=True)
            g.group = "ai.provenance"
            with mock.patch.object(pg.shutil, "which", return_value=None):
                g._check_trusted_c2pa(["xmp-iptc", "c2pa"])
            statuses = {r["id"]: r["status"] for r in g.results}
            self.assertEqual(statuses["ai.provenance.c2pa"], "FAIL")
            self.assertEqual(statuses["ai.provenance.c2pa_accepted_override"], "FAIL")

            # signingCredential.untrusted fails closed even if c2patool exits 0.
            g2 = pg.Gate(manifest, root, fake_mp4, "pre-delivery", pg.dt.date(2026, 12, 22), root / "out", None, require_trusted_c2pa=True)
            g2.group = "ai.provenance"
            proc = subprocess.CompletedProcess(["c2patool"], 0, stdout='{"failure":["signingCredential.untrusted"]}', stderr="")
            with mock.patch.object(pg.shutil, "which", return_value="/usr/bin/c2patool"), mock.patch.object(pg.subprocess, "run", return_value=proc):
                g2._check_trusted_c2pa(["xmp-iptc", "c2pa"])
            self.assertTrue(any(r["id"] == "ai.provenance.c2pa" and r["status"] == "FAIL" for r in g2.results))

            # Empty stdout / non-JSON / missing active_manifest / forged status / ingredientDeltas all fail closed under --require-trusted-c2pa.
            for fake_out in (
                "",
                '{"manifests":{"m1":{}},"validation_results":{"activeManifest":{"failure":[]}}}',
                '{"active_manifest":"m1","manifests":{"m1":{}}}',
                '{"active_manifest":"m1","manifests":{"m1":{}},"validation_results":[1]}',
                '{"active_manifest":"m1","manifests":{"m1":{}},"validation_results":{"activeManifest":{"failure":[]}},"validation_status":[{"code":"assertion.dataHash.invalid"}]}',
                '{"active_manifest":"m1","manifests":{"m1":{}},"validation_results":{"activeManifest":{"failure":[]}},"validation_status":[{"code":"x.untrusted.verified"}]}',
                '{"active_manifest":"m1","manifests":{"m1":{}},"validation_results":{"activeManifest":{"failure":[]},"ingredientDeltas":[{"failure":[{"code":"ingredient.unknown"}]}]}}',
                '{"active_manifest":"m1","manifests":{"m1":{}},"validation_results":{"activeManifest":{"failure":[{"code":"signingCredential.expired"}]}}}',
            ):
                g3 = pg.Gate(manifest, root, fake_mp4, "pre-delivery", pg.dt.date(2026, 12, 22), root / "out", None, require_trusted_c2pa=True)
                g3.group = "ai.provenance"
                with mock.patch.object(pg.shutil, "which", return_value="/usr/bin/c2patool"), mock.patch.object(pg.subprocess, "run", return_value=subprocess.CompletedProcess(["c2patool"], 0, stdout=fake_out, stderr="")):
                    g3._check_trusted_c2pa(["xmp-iptc", "c2pa"])
                self.assertTrue(any(r["id"] == "ai.provenance.c2pa" and r["status"] == "FAIL" for r in g3.results), fake_out)

            # Missing final file fails closed without invoking c2patool.
            g_missing = pg.Gate(manifest, root, None, "pre-delivery", pg.dt.date(2026, 12, 22), root / "out", None, require_trusted_c2pa=True)
            g_missing.group = "ai.provenance"
            with mock.patch.object(pg.subprocess, "run") as run_mock:
                g_missing._check_trusted_c2pa(["xmp-iptc", "c2pa"])
            run_mock.assert_not_called()
            self.assertTrue(any(r["id"] == "ai.provenance.c2pa" and r["status"] == "FAIL" for r in g_missing.results))

            # Trusted JSON manifest (incl. insideValidity / notRevoked) passes c2patool check.
            g4 = pg.Gate(manifest, root, fake_mp4, "pre-delivery", pg.dt.date(2026, 12, 22), root / "out", None, require_trusted_c2pa=True)
            g4.group = "ai.provenance"
            good_out = '{"active_manifest":"m1","manifests":{"m1":{}},"validation_results":{"activeManifest":{"failure":[]}},"validation_status":[{"code":"claimSignature.insideValidity"},{"code":"signingCredential.ocsp.notRevoked"}]}'
            with mock.patch.object(pg.shutil, "which", return_value="/usr/bin/c2patool"), mock.patch.object(pg.subprocess, "run", return_value=subprocess.CompletedProcess(["c2patool"], 0, stdout=good_out, stderr="")):
                g4._check_trusted_c2pa(["xmp-iptc", "c2pa"])
            self.assertTrue(any(r["id"] == "ai.provenance.c2pa" and r["status"] == "PASS" for r in g4.results))

    def test_hidden_markers_require_trusted_c2pa_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "v.mp4"
            fake.write_bytes(b"mp4")
            for bad_rep in (
                {"c2pa_failures": ["signingCredential.untrusted"]},
                {"c2pa_failures": ["signingCredential.revoked"], "c2pa_ingredients": []},
                {"c2pa_ingredients": []},
                {"c2pa": "none found"},
            ):
                with mock.patch.object(sys, "argv", ["hidden_markers.py", "report", "--video", str(fake), "--json", "--require-trusted-c2pa"]), \
                     mock.patch.object(hm, "report", return_value=bad_rep):
                    self.assertEqual(hm.main(), 1, bad_rep)
            with mock.patch.object(sys, "argv", ["hidden_markers.py", "report", "--video", str(fake), "--json", "--require-trusted-c2pa"]), \
                 mock.patch.object(hm, "report", return_value={"c2pa_failures": [], "c2pa_ingredients": ["Grok"]}):
                self.assertEqual(hm.main(), 0)

    def test_issue_4_raw_p10_db_no_silent_fallback_and_early_delay_locked(self) -> None:
        vc_sh = (REPO_ROOT / "skills/voice-cleanup-loudness/scripts/voice_chain.sh").read_text(encoding="utf-8")
        self.assertIn('if ! RAW_P10_DB=$("$VP_PY"', vc_sh)
        self.assertIn("RAW_P10_DB measurement failed", vc_sh)
        self.assertIn("exit 1", vc_sh)
        # Locked DSP hold untouched (#4).
        iso = (REPO_ROOT / "shared/scripts/podcast_voice_isolator.py").read_text(encoding="utf-8")
        self.assertIn("early_delay = 3", iso)


if __name__ == "__main__":
    unittest.main()
