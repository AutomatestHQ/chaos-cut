#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""skills/video-retrospective: the retro gate, the trend, the final stage gate and the owner rules."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "video-retrospective"
sys.path.insert(0, str(SKILL / "scripts"))
import retro_check  # noqa: E402
import retro_trend  # noqa: E402

GOOD = {
    "video": {"id": "omg-test-01", "brand": "OMG", "delivered": "2026-12-12"},
    "worked": ["captions synced first time"],
    "failed": ["flash screen flagged camera shake"],
    "owner_feedback": [{"said": "S is much better", "action": "light gain locked to A0"}],
    "ab_picks": [{"question": "relight", "round": 1, "options": ["P", "Q"], "pick": "Q"}],
    "qa_misses": [{"caught": "hair halo on dark wall", "missed_by": "alpha_check",
                   "new_check": {"target": "skills/video-qa-gate/qa.yaml", "diff": "+- id: video-qa-gate.hair_halo\n"}}],
    "stages": [{"stage": "ingest", "minutes": 3, "cost": "none"}],
    "lessons": [{"lesson": "light gain stays A0", "target": "house:post_light.lock", "diff": "-lock: R1\n+lock: A0\n", "shared": False},
                {"lesson": "two options per A/B", "target": "AGENTS.md", "diff": "+two-option A/B only\n", "shared": True, "upstream_pr": "AutomatestHQ/chaos-engine#ChaosEngine/ab-two-options"}],
    "provisional": [{"key": "ingest", "uses": 1, "status": "keep", "evidence": "first real take passed"}],
    "metrics": {"qa_first_pass_rate": 0.8, "owner_corrections": 2, "render_time_min": 14},
    "analytics": {"hook_3s_pct": 72.5, "avg_view_pct": 88.0, "viewer_complaints": [{"complaint": "audio dipped", "metric_gate": "loudness"}]},
}


def errs(mut=None):
    r = copy.deepcopy(GOOD)
    if mut:
        mut(r)
    return retro_check.check(r, ROOT)


class RetroGate(unittest.TestCase):
    def test_good_retro_passes(self):
        self.assertEqual(errs(), [])

    def test_template_has_every_section(self):
        t = yaml.safe_load((SKILL / "templates" / "retro.template.yaml").read_text(encoding="utf-8"))
        self.assertEqual(set(GOOD), set(t))

    def test_three_option_ab_fails(self):
        def m(r): r["ab_picks"][0]["options"] = ["A", "B", "C"]; r["ab_picks"][0]["pick"] = "A"
        self.assertTrue(any("options" in e for e in errs(m)))

    def test_loose_note_lesson_fails(self):
        def m(r): r["lessons"][0]["diff"] = "remember to check the relight"
        self.assertTrue(any("concrete diff" in e for e in errs(m)))
        def n(r): r["lessons"][0].pop("target")
        self.assertTrue(any("no target" in e for e in errs(n)))

    def test_unknown_target_and_unowned_key_fail(self):
        def m(r): r["lessons"][0]["target"] = "cards/aspects/nope.md"
        self.assertTrue(any("not found" in e for e in errs(m)))
        def n(r): r["lessons"][0]["target"] = "house:no_such_key"
        self.assertTrue(any("does not exist" in e for e in errs(n)))

    def test_qa_miss_needs_a_new_check(self):
        def m(r): r["qa_misses"][0]["new_check"] = {}
        self.assertTrue(any("qa_misses[0].new_check" in e for e in errs(m)))

    def test_shared_lesson_needs_upstream_pr_and_accepts_legacy_alias(self):
        def m(r): r["lessons"][1]["upstream_pr"] = ""
        self.assertTrue(any("upstream_pr" in e for e in errs(m)))
        def legacy(r):
            r["lessons"][1].pop("upstream_pr", None)
            r["lessons"][1]["bots_brain"] = "ChaosEngine/legacy-branch"
        self.assertEqual(errs(legacy), [])

    def test_provisional_promotion_after_two_real_uses(self):
        def early(r): r["provisional"][0].update(uses=1, status="promote")
        self.assertTrue(any("needs 2" in e for e in errs(early)))
        def stale(r): r["provisional"][0].update(uses=2, status="keep")
        self.assertTrue(any("promote it" in e for e in errs(stale)))
        def ok(r): r["provisional"][0].update(uses=2, status="promote")
        self.assertEqual(errs(ok), [])
        def bad(r): r["provisional"][0]["key"] = "loudness"
        self.assertTrue(any("provisional_sources" in e for e in errs(bad)))

    def test_missing_stage_times_and_metrics_fail(self):
        def m(r): r["stages"] = []; r["metrics"].pop("render_time_min")
        e = errs(m)
        self.assertTrue(any("stages" in x for x in e) and any("render_time_min" in x for x in e))

    def test_cli_append_writes_dated_lessons_and_metrics_and_trend(self):
        base = ROOT / ".chaos-engine-state"
        base.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as d:
            repo = Path(d)
            for rel in ("shared/house-standards.json", "AGENTS.md", "skills/video-qa-gate/qa.yaml"):
                (repo / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / rel, repo / rel)
            shutil.copytree(ROOT / "cards" / "aspects", repo / "cards" / "aspects")
            (repo / "skills/video-retrospective/log").mkdir(parents=True)
            (repo / "skills/video-retrospective/log/LESSONS_LOG.md").write_text("# log\n", encoding="utf-8")
            (repo / "skills/video-retrospective/log/metrics.jsonl").write_text("", encoding="utf-8")
            f = repo / "retro.yaml"
            for i, (fp, corr) in enumerate([(0.5, 5), (0.9, 1)]):
                r = copy.deepcopy(GOOD); r["video"]["id"] = f"v{i}"; r["metrics"].update(qa_first_pass_rate=fp, owner_corrections=corr)
                f.write_text(yaml.safe_dump(r), encoding="utf-8")
                done = subprocess.run([sys.executable, str(SKILL / "scripts/retro_check.py"), str(f), "--repo", str(repo), "--append"], capture_output=True, text=True)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            log = (repo / "skills/video-retrospective/log/LESSONS_LOG.md").read_text(encoding="utf-8")
            self.assertIn("- 2026-12-12 | v1 | house:post_light.lock |", log)
            out = subprocess.run([sys.executable, str(SKILL / "scripts/retro_trend.py"), "--repo", str(repo), "--json"], capture_output=True, text=True)
            t = json.loads(out.stdout)["trend"]
            self.assertEqual(t["qa_first_pass_rate"]["direction"], "better")
            self.assertEqual(t["owner_corrections"]["direction"], "better")
            r = copy.deepcopy(GOOD); r["lessons"] = []
            f.write_text(yaml.safe_dump(r), encoding="utf-8")
            bad = subprocess.run([sys.executable, str(SKILL / "scripts/retro_check.py"), str(f), "--repo", str(repo)], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 1)

    def test_trend_handles_one_video(self):
        self.assertEqual(retro_trend.trend([{"owner_corrections": 1}], ["owner_corrections"])["owner_corrections"]["direction"], "not enough videos")

    def test_analytics_mapping_optional_and_validated_issue_129(self):
        def omit(r): r.pop("analytics", None)
        self.assertEqual(errs(omit), [])
        def bad_pct(r): r["analytics"]["hook_3s_pct"] = 120
        self.assertTrue(any("hook_3s_pct" in e for e in errs(bad_pct)))
        def bad_gate(r): r["analytics"]["viewer_complaints"][0]["metric_gate"] = ""
        self.assertTrue(any("metric_gate" in e for e in errs(bad_gate)))


class Wiring(unittest.TestCase):
    def test_retro_is_the_final_stage_gate(self):
        g = json.loads((ROOT / "shared/stage-gates/vertical-short.stage-gates.json").read_text(encoding="utf-8"))
        last = g["final_gate"]["gates"][-1]
        self.assertEqual(last["id"], "retro-filed")
        self.assertIn("video-retrospective/scripts/retro_check.py", last["check"]["command"])
        self.assertEqual(last["status"], "existing")

    def test_publish_gate_entries_moved_into_the_stage_gates(self):
        g = json.loads((ROOT / "shared/stage-gates/vertical-short.stage-gates.json").read_text(encoding="utf-8"))
        ids = {x["id"]: x for s in g["stages"] for x in s["gates"]} | {x["id"]: x for x in g["final_gate"]["gates"]}
        for gid in ("licence-log", "publish-flag-off", "rights-final"):
            self.assertIn("publish-gate/scripts/publish_gate.py", ids[gid]["check"]["command"], gid)
            self.assertEqual(ids[gid]["status"], "existing", gid)
        self.assertFalse([x for x in ids.values() if x["status"] == "pending-merge"])

    def test_owner_rules_in_agents_and_house(self):
        a = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("The bot runs every check it can itself.", a)
        self.assertIn("two-option A/B picks", a)
        self.assertIn("skills/video-retrospective", a)
        h = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
        self.assertEqual(h["retro"]["ab_options_per_round"], 2)
        self.assertEqual(h["retro"]["promote_after_real_uses"], 2)
        for k in h["retro"]["provisional_sources"]:
            self.assertIn(k, h, k)

    def test_relight_lock_and_ingest_provisional(self):
        h = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
        self.assertEqual(h["post_light"]["lock"], "A0")
        self.assertFalse(h["post_light"]["flood_light"])
        self.assertEqual(h["post_light"]["pinned"], "2026-12-12")
        self.assertIn("motion-immune", h["post_light"]["qa"]["face_jitter_note"])
        self.assertTrue(h["ingest"]["provisional"])


if __name__ == "__main__":
    unittest.main()
