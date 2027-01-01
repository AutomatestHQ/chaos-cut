"""Unit tests for dashboard_media_qa_gate_exporter."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))

from dashboard_media_qa_gate_exporter import (  # noqa: E402
    CALIBER_V21_TOKENS,
    LUFS_TARGET,
    PUBLISH_GATE_CHECKS,
    STUDIO_QA_CHECKS,
    TP_MAX,
    MediaQaCheckResult,
    build_contact_sheet_evidence,
    export_media_qa_to_dashboard,
    export_studio_qa_to_dashboard,
)


class TestDashboardMediaQaGateExporter(unittest.TestCase):
    def test_passing_media_gate_exports_ndjson_and_verdict(self) -> None:
        out = export_media_qa_to_dashboard(
            episode_id="ep-042",
            shift_left_passed=STUDIO_QA_CHECKS,
            publish_gate_passed=PUBLISH_GATE_CHECKS,
            integrated_lufs=LUFS_TARGET,
            true_peak_dbtp=TP_MAX,
            dereverb_applied=True,
        )
        qg = out["qualityGateJson"]
        self.assertEqual(qg["verdict"], "PASS")
        self.assertEqual(qg["failures"], [])
        self.assertEqual(len(out["eventsNdjsonLines"]), 3)
        parsed = [json.loads(line) for line in out["eventsNdjsonLines"]]
        self.assertEqual(parsed[2]["artifact"], "qa_contact_sheet.png")

    def test_loudness_violation_fails_gate(self) -> None:
        out = export_media_qa_to_dashboard(
            episode_id="ep-043",
            shift_left_passed=STUDIO_QA_CHECKS,
            publish_gate_passed=PUBLISH_GATE_CHECKS,
            integrated_lufs=LUFS_TARGET + 2.8,
            true_peak_dbtp=TP_MAX + 1.1,
            dereverb_applied=True,
        )
        qg = out["qualityGateJson"]
        self.assertEqual(qg["verdict"], "FAIL")
        self.assertTrue(any("loudness_lufs" in f for f in qg["failures"]))
        self.assertTrue(any("true_peak_dbtp" in f for f in qg["failures"]))

    def test_missing_dereverb_fails_gate(self) -> None:
        out = export_media_qa_to_dashboard(
            episode_id="ep-044",
            shift_left_passed=STUDIO_QA_CHECKS,
            publish_gate_passed=PUBLISH_GATE_CHECKS,
            integrated_lufs=LUFS_TARGET,
            true_peak_dbtp=TP_MAX,
            dereverb_applied=False,
        )
        self.assertEqual(out["qualityGateJson"]["verdict"], "FAIL")
        self.assertIn("voice_dereverb_missing", out["qualityGateJson"]["failures"])

    def test_incomplete_publish_gate_fails(self) -> None:
        out = export_media_qa_to_dashboard(
            episode_id="ep-045",
            shift_left_passed=16,
            publish_gate_passed=140,
            integrated_lufs=LUFS_TARGET,
            true_peak_dbtp=TP_MAX - 0.1,
            dereverb_applied=True,
        )
        qg = out["qualityGateJson"]
        self.assertEqual(qg["verdict"], "FAIL")
        self.assertIn("shift_left_qa:16/17", qg["failures"])
        self.assertIn("publish_gate:140/143", qg["failures"])

    def test_caliber_v21_palette_tokens_present(self) -> None:
        self.assertEqual(CALIBER_V21_TOKENS["canvas_dark"], "#0F172A")
        self.assertEqual(CALIBER_V21_TOKENS["accent_dark"], "#38BDF8")
        self.assertEqual(CALIBER_V21_TOKENS["pass_dark"], "#4ADE32")
        self.assertEqual(CALIBER_V21_TOKENS["fail_light"], "#C4162A")

    def test_legacy_blue_override_rejected(self) -> None:
        with self.assertRaises(ValueError):
            export_media_qa_to_dashboard(
                episode_id="ep-046",
                shift_left_passed=STUDIO_QA_CHECKS,
                publish_gate_passed=PUBLISH_GATE_CHECKS,
                integrated_lufs=LUFS_TARGET,
                true_peak_dbtp=TP_MAX,
                dereverb_applied=True,
                palette_overrides={"accent_light": "#" + bytes((0x00, 0x55, 0x96)).hex().upper()},
            )

    def test_typed_results_wrapper_and_evidence_builder(self) -> None:
        sl = [MediaQaCheckResult(f"sq-{i}", True) for i in range(STUDIO_QA_CHECKS)]
        pg = [MediaQaCheckResult(f"pg-{i}", True) for i in range(PUBLISH_GATE_CHECKS)]
        out = export_studio_qa_to_dashboard(
            episode_id="ep-047",
            shift_left_results=sl,
            publish_gate_results=pg,
            integrated_lufs=LUFS_TARGET,
            true_peak_dbtp=TP_MAX,
            dereverb_applied=True,
        )
        self.assertEqual(out["qualityGateJson"]["verdict"], "PASS")
        ev = build_contact_sheet_evidence(episode_id="ep-047", all_ok=True)
        self.assertEqual(ev["type"], "MEDIA_EVIDENCE_ATTACHED")
        self.assertEqual(ev["statusColor"], CALIBER_V21_TOKENS["pass_dark"])

    def test_rejects_non_finite_bool_and_path_traversal(self) -> None:
        with self.assertRaises(ValueError):
            export_media_qa_to_dashboard(
                episode_id="ep-048",
                shift_left_passed=STUDIO_QA_CHECKS,
                publish_gate_passed=PUBLISH_GATE_CHECKS,
                integrated_lufs=float("nan"),
                true_peak_dbtp=TP_MAX,
                dereverb_applied=True,
            )
        with self.assertRaises(ValueError):
            export_media_qa_to_dashboard(
                episode_id="ep-048",
                shift_left_passed=STUDIO_QA_CHECKS,
                publish_gate_passed=PUBLISH_GATE_CHECKS,
                integrated_lufs=10**400,
                true_peak_dbtp=TP_MAX,
                dereverb_applied=True,
            )
        for bad_name in ("../secret.png", "qa_contact_sheet.png\n", "\rqa_contact_sheet.png", "qa\tcontact.png", "qa\x7f.png"):
            with self.subTest(bad_name=bad_name):
                with self.assertRaises(ValueError):
                    export_media_qa_to_dashboard(
                        episode_id="ep-048",
                        shift_left_passed=STUDIO_QA_CHECKS,
                        publish_gate_passed=PUBLISH_GATE_CHECKS,
                        integrated_lufs=LUFS_TARGET,
                        true_peak_dbtp=TP_MAX,
                        dereverb_applied=True,
                        contact_sheet_filename=bad_name,
                    )
        # Reject duplicate check IDs and superset with failing checks
        dup_sl = [MediaQaCheckResult("sq-0", True) for _ in range(STUDIO_QA_CHECKS)]
        with self.assertRaises(ValueError):
            export_studio_qa_to_dashboard(
                episode_id="ep-049",
                shift_left_results=dup_sl,
                publish_gate_passed=PUBLISH_GATE_CHECKS,
                integrated_lufs=LUFS_TARGET,
                true_peak_dbtp=TP_MAX,
                dereverb_applied=True,
            )
        superset_sl = [MediaQaCheckResult(f"sq-{i}", True) for i in range(STUDIO_QA_CHECKS)] + [
            MediaQaCheckResult("sq-extra", False)
        ]
        with self.assertRaises(ValueError):
            export_studio_qa_to_dashboard(
                episode_id="ep-049",
                shift_left_results=superset_sl,
                publish_gate_passed=PUBLISH_GATE_CHECKS,
                integrated_lufs=LUFS_TARGET,
                true_peak_dbtp=TP_MAX,
                dereverb_applied=True,
            )
        # Reject unknown palette key or non-#RRGGBB override
        for bad_pal in ({"unknown": "#FFFFFF"}, {"accent_light": "#059"}, {"accent_light": "rgb(0,85,150)"}):
            with self.subTest(bad_pal=bad_pal):
                with self.assertRaises(ValueError):
                    export_media_qa_to_dashboard(
                        episode_id="ep-050",
                        shift_left_passed=STUDIO_QA_CHECKS,
                        publish_gate_passed=PUBLISH_GATE_CHECKS,
                        integrated_lufs=LUFS_TARGET,
                        true_peak_dbtp=TP_MAX,
                        dereverb_applied=True,
                        palette_overrides=bad_pal,
                    )


if __name__ == "__main__":
    unittest.main()
