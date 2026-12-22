#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""The OMG Short pipeline declares a gate per stage (docs/skill-map/SHIFT_LEFT.md)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SPEC = REPO_ROOT / "shared" / "stage-gates" / "vertical-short.stage-gates.json"
STATUSES = {"existing", "planned", "pending-merge"}


class TestOmgShortStageGates(unittest.TestCase):
    def setUp(self) -> None:
        self.spec = json.loads(SPEC.read_text(encoding="utf-8"))

    def gates(self):
        for stage in self.spec["stages"]:
            for gate in stage["gates"]:
                yield stage["id"], gate
        for gate in self.spec["final_gate"]["gates"]:
            yield "final", gate

    def test_every_stage_has_a_gate_and_the_final_gate_stays(self) -> None:
        self.assertTrue(self.spec["final_gate"]["gates"])
        for stage in self.spec["stages"]:
            self.assertTrue(stage["gates"], stage["id"])

    def test_each_gate_has_status_hint_and_known_risks(self) -> None:
        risks = {r["id"] for r in self.spec["risks"]}
        for stage, gate in self.gates():
            self.assertIn(gate["status"], STATUSES, gate["id"])
            self.assertGreaterEqual(len(gate["fix_hint"]), 10, gate["id"])
            self.assertTrue(set(gate["covers"]) <= risks, gate["id"])

    def test_existing_gates_point_at_scripts_in_this_tree(self) -> None:
        for _, gate in self.gates():
            command = gate["check"].get("command", "")
            for name, rel in re.findall(r"skill:([a-z0-9-]+)/(\S+)", command):
                if gate["status"] == "existing":
                    self.assertTrue((REPO_ROOT / "skills" / name / rel).is_file(), f"{gate['id']}: {name}/{rel}")

    def test_blocker_risks_have_an_early_gate(self) -> None:
        for risk in self.spec["risks"]:
            if risk["severity"] == "blocker":
                early = [s for s, g in self.gates() if risk["id"] in g["covers"] and s != "final"]
                self.assertTrue(early, risk["id"])

    @unittest.skipUnless(os.environ.get("CE_STAGE_GATES"), "set CE_STAGE_GATES to the harness stage_gates.py to run the full contract check")
    def test_full_contract_with_the_harness_validator(self) -> None:
        done = subprocess.run([sys.executable, os.environ["CE_STAGE_GATES"], "validate", str(SPEC)], capture_output=True, text=True, check=False)
        self.assertEqual(done.returncode, 0, done.stderr)


if __name__ == "__main__":
    unittest.main()
