#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Unit tests for brief_to_mp4_contract_gate.py."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared" / "scripts"))
import brief_to_mp4_contract_gate as gate


class TestBriefToMp4ContractGate(unittest.TestCase):
    def test_safe_read_regular_json_refuses_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            real = Path(td) / "real.json"
            real.write_text(json.dumps({"ok": True}), encoding="utf-8")
            self.assertEqual(gate.safe_read_regular_json(real), {"ok": True})
            link = Path(td) / "link.json"
            link.symlink_to(real)
            with self.assertRaises(OSError):
                gate.safe_read_regular_json(link)

    def test_evaluate_contract_and_markdown_report(self) -> None:
        code, res = gate.evaluate_brief_contract({"a": True, "b": "SKIPPED"})
        self.assertEqual(code, gate.EXIT_INCOMPLETE)
        self.assertIn("INCOMPLETE", gate.render_evidence_report_md(res))
        self.assertEqual(gate.evaluate_brief_contract({"a": False, "b": None})[0], gate.EXIT_FAIL)
        self.assertEqual(gate.evaluate_brief_contract({"a": True, "b": "PASS"})[0], gate.EXIT_PASS)

    def test_motion_doctrine_and_commercial_firewall(self) -> None:
        res = gate.lint_motion_and_commercial_firewall({
            "root_duration_sec": 5.0, "total_frames": 120, "fps": 30,
            "arrival_duration_sec": 0.4, "exit_duration_sec": 0.4,
            "entrance_end_sec": 1.2, "exit_start_sec": 1.0, "mid_hold_ratio": 0.2,
            "svg_path_length_one": True, "threejs_bloom": True,
            "halffloat": False, "msaa_samples": 2, "uses_blender": True,
            "blender_persistent_data": False, "blender_oidn_albedo_normal": False,
            "blender_sample_clamp_indirect": 12,
            "packages": list(gate.BANNED_PACKAGES),
            "assets": [{
                "license": "gpl-3.0",
                "initial_url": "https://example.org/a",
                "final_url": "http://example.org/a",
            }],
        })
        self.assertFalse(res["ok"])
        for msg in (
            "root_duration_exceeds_frames",
            "exit_duration_must_be_shorter_than_arrival",
            "entrance_overlaps_exit_trap",
            "mid_hold_ratio_below_0_35",
            "svg_path_length_one_trap",
            "threejs_bloom_requires_halffloat_msaa4",
            "blender_persistent_data_required",
            "blender_oidn_albedo_normal_required",
            "blender_sample_clamp_indirect_gt_10",
            "disallowed_license:gpl-3.0",
            "non_https_url:final_url",
        ):
            self.assertIn(msg, res["violations"])
        for pkg in gate.BANNED_PACKAGES:
            self.assertIn(f"banned_package:{pkg}", res["violations"])

    def test_script_provenance_and_retime(self) -> None:
        res = gate.audit_script_provenance_and_retime([
            {"source": "https://docs.example.org/spec", "text": "one two three", "voice_sec": 1.2},
            {"source": "none", "text": "brief bridge", "duration_sec": 0.5},
            {"source": "http://insecure.example.org", "text": "bad url"},
        ], fps=30)
        self.assertFalse(res["ok"])
        self.assertEqual(res["errors"], ["beat_2_invalid_source"])
        self.assertGreaterEqual(res["beats"][1]["start_frame"], res["beats"][0]["end_frame"])

    def test_scene_clutter_union_find_and_stage(self) -> None:
        res = gate.check_scene_clutter([
            {"bbox": (100, 400, 300, 440), "text": "Alpha beta"},
            {"bbox": (100, 445, 300, 485), "text": "gamma delta"},
            {"bbox": (310, 400, 500, 440), "text": "too close"},
            {"bbox": (50, 400, 200, 440), "text": "straddles left edge"},
        ])
        self.assertFalse(res["ok"])
        self.assertIn("group_clearance_below_24px", res["issues"])
        self.assertIn("stage_straddle", res["issues"])

    def test_seams_and_join_audio(self) -> None:
        diffs = [0.1] * 60
        diffs[5], diffs[6] = 14.0, 13.0
        res = gate.check_seams_and_join_audio(diffs, fps=30, join_frames=[10], join_pcm_steps=[0.30])
        self.assertFalse(res["ok"])
        self.assertIn("audio_pop_detected", res["issues"])
        self.assertIn("freeze_detected", res["issues"])
        self.assertTrue(any(x.startswith("flicker_frame:") for x in res["issues"]))

    def test_sweep_rendered_ocr_text(self) -> None:
        self.assertEqual(gate.sweep_rendered_ocr_text(["ok"], tesseract_available=False)["exit_code"], 3)
        self.assertEqual(gate.sweep_rendered_ocr_text(["ok"], frames_capped=True)["exit_code"], 3)
        self.assertEqual(gate.sweep_rendered_ocr_text(["TODO ok"], allowed_code_literals={"TODO"})["exit_code"], 0)
        self.assertEqual(gate.sweep_rendered_ocr_text([f"x {gate.HOME_PREFIX}u/f"])["exit_code"], 1)


if __name__ == "__main__":
    unittest.main()
