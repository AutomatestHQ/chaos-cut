# SPDX-License-Identifier: Apache-2.0
"""Unit tests for SKO-CC-E1 EvalOpt rubric sign test & flash-threshold hard lock."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = REPO_ROOT / "skills/video-retrospective/scripts"
sys.path.insert(0, str(SCRIPTS))
import evalopt_rubric_gate as eg  # noqa: E402


class TestEvalOptRubricGate(unittest.TestCase):
    def test_exact_one_sided_binomial_sign_test(self) -> None:
        # 6 wins, 0 losses: P(X >= 6) = 1 / 64 = 0.015625
        self.assertAlmostEqual(eg.one_sided_sign_test_p(6, 0), 1 / 64, places=6)
        # 3 wins, 2 losses: (10 + 5 + 1) / 32 = 0.5
        self.assertAlmostEqual(eg.one_sided_sign_test_p(3, 2), 0.5, places=6)
        self.assertEqual(eg.one_sided_sign_test_p(0, 0), 1.0)
        # Overflow-safe for n >= 1024
        self.assertGreater(eg.one_sided_sign_test_p_raw(512, 512), 0.49)
        self.assertEqual(eg.one_sided_sign_test_p_raw(0, 1024), 1.0)

    def test_mine_disagreements_keeps_partly_separate(self) -> None:
        recs = [
            {"id": "1", "auto_pass": True, "triage": "confirmed"},
            {"id": "2", "auto_pass": False, "triage": "rejected"},
            {"id": "3", "auto_pass": True, "triage": "partly"},
            {"id": "4", "auto_pass": True, "triage": "rejected"},
            {"id": "5", "auto_pass": "yes", "triage": "unknown"},
        ]
        mined = eg.mine_disagreements(recs)
        self.assertEqual([x["id"] for x in mined["false_negatives"]], ["1"])
        self.assertEqual([x["id"] for x in mined["false_positives"]], ["2"])
        self.assertEqual([x["id"] for x in mined["partly_review"]], ["3"])
        self.assertEqual([x["id"] for x in mined["agreed"]], ["4"])
        self.assertEqual([x["id"] for x in mined["unclassified"]], ["5"])

    def test_evalopt_dual_gate_and_flash_lock(self) -> None:
        ok = eg.evaluate_rubric_candidate(
            "qa_thresholds.edge_halo",
            resolved_disagreements=3,
            total_disagreements=3,
            wins=6,
            losses=0,
            regressions_on_agreed=0,
        )
        self.assertTrue(ok["ok"], ok)

        reg = eg.evaluate_rubric_candidate(
            "qa_thresholds.edge_halo",
            resolved_disagreements=3,
            total_disagreements=3,
            wins=6,
            losses=0,
            regressions_on_agreed=1,
        )
        self.assertFalse(reg["ok"])
        self.assertTrue(any("regressions_on_agreed" in e for e in reg["errors"]))

        for locked_key in ("publish_gate.flash_screen", "f_l_a_s_h", "harding_limit"):
            flash = eg.evaluate_rubric_candidate(
                locked_key,
                resolved_disagreements=2,
                total_disagreements=2,
                wins=8,
                losses=0,
                regressions_on_agreed=0,
            )
            self.assertFalse(flash["ok"], locked_key)
            self.assertTrue(any("locked" in e for e in flash["errors"]), locked_key)

        for non_ascii in ("fl\u0430sh_screen", "\ufb02ash\u200b", "fl\u00e1sh", "fla\u0301sh", "fl\u03b1sh", "str\u03bfbe", "h\u03b1rding", "\u0397arding", "FL\u0391S\u041d", "S\u0422RO\u0412E", "f\u04cfash"):
            bad = eg.evaluate_rubric_candidate(
                non_ascii,
                resolved_disagreements=2,
                total_disagreements=2,
                wins=8,
                losses=0,
                regressions_on_agreed=0,
            )
            self.assertFalse(bad["ok"], non_ascii)
            self.assertTrue(any("ASCII" in e for e in bad["errors"]), non_ascii)

        with self.assertRaises(ValueError):
            eg.evaluate_rubric_candidate("x", resolved_disagreements=1, total_disagreements=1, wins=5, losses=0, regressions_on_agreed=0, alpha=float("nan"))

        weak_p = eg.evaluate_rubric_candidate(
            "qa_thresholds.matte_flicker",
            resolved_disagreements=2,
            total_disagreements=2,
            wins=3,
            losses=2,
            regressions_on_agreed=0,
        )
        self.assertFalse(weak_p["ok"])

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "cand.json"
            p.write_text(json.dumps({
                "candidate_key": "publish_gate.flash_screen",
                "resolved_disagreements": 1,
                "total_disagreements": 1,
                "wins": 7,
                "losses": 0,
                "regressions_on_agreed": 0,
            }), encoding="utf-8")
            self.assertEqual(eg.main(["--input-json", str(p)]), 1)


if __name__ == "__main__":
    unittest.main()
