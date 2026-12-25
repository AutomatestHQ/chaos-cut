#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for SPEC v2 argparse-derived script contracts and structured failure docs (#FFM-CUT-E1)."""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
import house_standards  # noqa: E402
import spec_contract  # noqa: E402


class TestScriptContracts(unittest.TestCase):
    def test_spec_contract_cli_json_check(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "shared/scripts/spec_contract.py"), "--json", "--check"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertEqual(data["contract_version"], "2.0")
        self.assertTrue(data["ok"], data["errors"])
        self.assertGreater(data["tool_count"], 10)
        for tool in data["tools"]:
            self.assertEqual(tool["contract_version"], "2.0")
            self.assertTrue(tool["dry_run"]["supported"], tool["path"])
            self.assertIn(tool["dry_run"]["mode"], ("none", "analysis_only"))
            self.assertIn("input_schema", tool)
            self.assertIn("promises", tool)
            self.assertIn("unverified_properties", tool)

    def test_single_tool_and_json_brief(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "shared/scripts/spec_contract.py"), "--tool", "episode_review_page"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        tool = json.loads(proc.stdout)
        self.assertEqual(tool["tool"], "episode_review_page")
        self.assertIn("safe_zones_1080x1920", tool["house_standards_keys_read"])
        self.assertIn("overwrite", tool["input_schema"]["properties"])

        brief = subprocess.run(
            [sys.executable, str(REPO_ROOT / "shared/scripts/spec_contract.py"), "--json-brief"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(brief.returncode, 0, brief.stderr)
        brief_doc = json.loads(brief.stdout)
        self.assertTrue(brief_doc["ok"])

        sc = spec_contract.introspect_script(REPO_ROOT / "shared/scripts/stage_contract.py", repo_root=REPO_ROOT)
        self.assertEqual(sc["dry_run"]["mode"], "none")
        self.assertIn("run", sc["input_schema"]["subcommand_schemas"])
        self.assertNotIn("cmd", sc["input_schema"]["required"])
        self.assertIn("cmd", sc["input_schema"]["subcommand_schemas"]["run"]["required"])

    def test_parser_tested_try_failure_doc(self) -> None:
        ap = argparse.ArgumentParser(prog="demo")
        ap.add_argument("--input", required=True)
        ap.add_argument("--overwrite", action="store_true")

        doc = spec_contract.build_failure_doc(
            "io",
            "exists",
            "Output file exists",
            try_cmd="python3 demo.py --input a.mp4 --overwrite",
            parser=ap,
        )
        self.assertEqual(doc["status"], "failed")
        self.assertEqual(doc["kind"], "io")
        self.assertIn("--overwrite", doc["try"])

        with self.assertRaises(ValueError):
            spec_contract.build_failure_doc(
                "io",
                "bad_hint",
                "Broken try hint must fail parser validation",
                try_cmd="python3 demo.py --nonexistent-flag",
                parser=ap,
            )

    def test_house_law_firewall_preserved(self) -> None:
        self.assertLessEqual(float(house_standards.get("loudness.true_peak_max_dbtp")), -1.5)
        self.assertEqual(float(house_standards.get("loudness.integrated_lufs")), -14.0)
        self.assertEqual(int(house_standards.get("loudness.limiter_oversample_hz")), 192000)


if __name__ == "__main__":
    unittest.main()
