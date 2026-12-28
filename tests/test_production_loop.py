#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for shared/scripts/production_loop.py and preflight-skip taint enforcement."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOOP = REPO / "shared" / "scripts" / "production_loop.py"
PUB_GATE = REPO / "skills" / "publish-gate" / "scripts" / "publish_gate.py"


class TestProductionLoop(unittest.TestCase):
    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(LOOP), *args], capture_output=True, text=True)

    def test_blocking_fails_exit_nonzero_and_write_v2_plan_and_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            pf = d / "preflight.json"
            pf.write_text(json.dumps({"ok": False, "paired_stills": {"ok": False, "error": "caption contrast fail"}}), encoding="utf-8")
            qa = d / "qa.txt"
            qa.write_text("PASS loudness\nFAIL face_color: hue shift\nWARN headroom INPUT-LIMITED (shoot wider)\n", encoding="utf-8")
            r = self._run("triage", "--state", str(d / "state.json"), "--stage", "qa-v1", "--version", "1",
                          "--preflight", str(pf), "--qa-report", str(qa), "--checkpoint-dir", str(d / "notes"),
                          "--job-id", "job123", "--deviation", "stills timeout raised on loaded host", "--json")
            self.assertEqual(r.returncode, 1)
            out = json.loads(r.stdout)
            self.assertEqual(out["next_action"], "FIX_AND_RERENDER")
            self.assertEqual(out["blocking_count"], 2)
            self.assertEqual(out["input_limited_count"], 1)
            self.assertEqual(out["next_version_plan"]["target_version"], "v2")
            self.assertTrue(Path(out["checkpoint_file"]).is_file())

    def test_input_limited_only_with_preflight_passes_to_publish_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            pf = d / "preflight.json"
            pf.write_text(json.dumps({"ok": True}), encoding="utf-8")
            qa = d / "qa.txt"
            qa.write_text("PASS loudness\nWARN headroom RESHOOT_FLAG SOURCE_CROPPED_HAIR\n", encoding="utf-8")
            r = self._run("triage", "--state", str(d / "state.json"), "--preflight", str(pf), "--qa-report", str(qa), "--json")
            self.assertEqual(r.returncode, 0)
            out = json.loads(r.stdout)
            self.assertEqual(out["next_action"], "RUN_PUBLISH_GATE")
            self.assertEqual(out["input_limited_count"], 1)

    def test_missing_or_corrupt_reports_and_missing_preflight_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.assertEqual(self._run("triage", "--state", str(d / "state.json")).returncode, 2)
            self.assertEqual(self._run("triage", "--state", str(d / "state.json"), "--preflight", str(d / "nope.json")).returncode, 2)
            bad = d / "bad.json"
            bad.write_text("{not-json", encoding="utf-8")
            self.assertEqual(self._run("triage", "--state", str(d / "state.json"), "--preflight", str(bad)).returncode, 2)
            empty_qa = d / "empty.txt"
            empty_qa.write_text("   \n", encoding="utf-8")
            self.assertEqual(self._run("triage", "--state", str(d / "state.json"), "--qa-report", str(empty_qa)).returncode, 2)
            garbage_qa = d / "garbage.txt"
            garbage_qa.write_text("random noise without gate lines\n", encoding="utf-8")
            self.assertEqual(self._run("triage", "--state", str(d / "state.json"), "--qa-report", str(garbage_qa)).returncode, 2)
            qa = d / "qa.txt"
            qa.write_text("PASS loudness\n", encoding="utf-8")
            r = self._run("triage", "--state", str(d / "state.json"), "--qa-report", str(qa), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertEqual(json.loads(r.stdout)["next_action"], "FIX_AND_RERENDER")

    def test_preflight_skip_taint_blocks_loop_and_publish_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            fin = d / "short_v1.mp4"
            fin.write_bytes(b"not-a-real-mp4")
            Path(f"{fin}.preflight_skipped.json").write_text(json.dumps({"non_deliverable": True}), encoding="utf-8")
            r = self._run("triage", "--state", str(d / "state.json"), "--final", str(fin), "--json")
            self.assertEqual(r.returncode, 1)
            out = json.loads(r.stdout)
            self.assertTrue(out["tainted"])
            self.assertEqual(out["next_action"], "FIX_AND_RERENDER")

            manifest = d / "manifest.json"
            manifest.write_text(json.dumps({"video_id": "t1", "brand": "OMG", "format": "short"}), encoding="utf-8")
            pg = subprocess.run([sys.executable, str(PUB_GATE), str(manifest), "--final", str(fin),
                                 "--phase", "pre-delivery", "--only", "final.format", "--json"],
                                capture_output=True, text=True)
            self.assertEqual(pg.returncode, 1)
            rep = json.loads(pg.stdout)
            ids = {x["id"]: x["status"] for x in rep["results"]}
            self.assertEqual(ids.get("final.format.preflight_taint"), "FAIL")
            self.assertEqual(rep.get("next_action"), "FIX_PUBLISH_GATE_FAILS")

    def test_publish_pass_requires_retro_then_advances_and_resumes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            pub = d / "pub.json"
            pub.write_text(json.dumps({"verdict": "PASS", "results": [{"id": "final.format.file", "status": "PASS"}]}), encoding="utf-8")
            r1 = self._run("triage", "--state", str(d / "state.json"), "--publish-report", str(pub), "--json")
            self.assertEqual(r1.returncode, 0)
            self.assertEqual(json.loads(r1.stdout)["next_action"], "RUN_RETROSPECTIVE")

            retro = d / "retro.yaml"
            retro.write_text("video_id: t1\n", encoding="utf-8")
            r2 = self._run("mark-retro", "--state", str(d / "state.json"), "--retro-yaml", str(retro))
            self.assertEqual(r2.returncode, 0)
            self.assertIn("READY_FOR_NEXT_EPISODE", r2.stdout)

            r3 = self._run("resume", "--state", str(d / "state.json"), "--json")
            self.assertEqual(r3.returncode, 0)
            self.assertEqual(json.loads(r3.stdout)["next_action"], "READY_FOR_NEXT_EPISODE")


    def test_render_short_taint_write_and_clear_order(self) -> None:
        rs = (REPO / "skills" / "remotion-vertical-short" / "scripts" / "render_short.sh").read_text(encoding="utf-8")
        guard = 'if [[ ( "$SKIP_PREFLIGHT" -eq 1 || "$AUTO_PREFLIGHT" -eq 0 )'
        g_idx = rs.find(guard)
        w_idx = rs.find("preflight_skipped.json", g_idx)
        pf_idx = rs.find("preflight_render.py", w_idx)
        c_idx = rs.find("unlink(missing_ok=True)", pf_idx)
        self.assertGreater(g_idx, 0)
        self.assertTrue(g_idx < w_idx < pf_idx < c_idx)


class TestProductionLoopStage3(unittest.TestCase):
    """Stage 3: job ids, root cause before retry, can-start-next, owner queue pause (G4), run timing (D1)."""

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(LOOP), *args], capture_output=True, text=True)

    @staticmethod
    def _pub(d: Path, verdict: str = "PASS") -> Path:
        pub = d / f"pub_{verdict}.json"
        status = verdict
        pub.write_text(json.dumps({"verdict": verdict, "results": [{"id": "final.format.file", "status": status}]}), encoding="utf-8")
        return pub

    def _finish_episode(self, d: Path) -> Path:
        st = d / "state.json"
        r = self._run("triage", "--state", str(st), "--publish-report", str(self._pub(d)), "--job-id", "job-a", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        retro = d / "retro.yaml"
        retro.write_text("video_id: t1\n", encoding="utf-8")
        self.assertEqual(self._run("mark-retro", "--state", str(st), "--retro-yaml", str(retro)).returncode, 0)
        return st

    def test_job_ids_recorded_in_state_and_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            r = self._run("triage", "--state", str(d / "state.json"), "--publish-report", str(self._pub(d)),
                          "--job-id", "job-a", "--job-id", "job-b", "--checkpoint-dir", str(d / "cp"), "--stage", "qa")
            self.assertEqual(r.returncode, 0, r.stderr)
            st = json.loads((d / "state.json").read_text(encoding="utf-8"))
            self.assertEqual(st["job_ids"], ["job-a", "job-b"])
            cp = next((d / "cp").glob("checkpoint-*.md")).read_text(encoding="utf-8")
            self.assertIn("Job IDs: job-a, job-b", cp)
            self.assertFalse(any("no scheduler job id" in x for x in st["deviations"]))

    def test_missing_job_id_is_recorded_as_deviation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.assertEqual(self._run("triage", "--state", str(d / "state.json"), "--publish-report", str(self._pub(d))).returncode, 0)
            st = json.loads((d / "state.json").read_text(encoding="utf-8"))
            self.assertTrue(any("no scheduler job id" in x for x in st["deviations"]), st["deviations"])

    def test_retry_after_blocking_fail_requires_root_cause(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            st = d / "state.json"
            qa = d / "qa.txt"
            qa.write_text("FAIL headroom: 42% above band\n", encoding="utf-8")
            pf = d / "pf.json"
            pf.write_text(json.dumps({"ok": True, "checks": []}), encoding="utf-8")
            r1 = self._run("triage", "--state", str(st), "--version", "1", "--preflight", str(pf), "--qa-report", str(qa))
            self.assertEqual(r1.returncode, 1)
            r2 = self._run("triage", "--state", str(st), "--version", "2", "--preflight", str(pf), "--qa-report", str(qa))
            self.assertEqual(r2.returncode, 2)
            self.assertIn("--root-cause", r2.stderr)
            r3 = self._run("triage", "--state", str(st), "--version", "2", "--preflight", str(pf), "--qa-report", str(qa),
                           "--root-cause", "TMPDIR on NTFS crashed headless Chrome")
            self.assertEqual(r3.returncode, 1, r3.stderr)
            state = json.loads(st.read_text(encoding="utf-8"))
            self.assertEqual(state["root_causes"][0]["root_cause"], "TMPDIR on NTFS crashed headless Chrome")

    def test_can_start_next_requires_publish_and_retro(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            st = d / "state.json"
            self._run("triage", "--state", str(st), "--publish-report", str(self._pub(d)))
            r = self._run("can-start-next", "--prev-state", str(st), "--json")
            self.assertEqual(r.returncode, 1)
            self.assertTrue(any("retrospective" in x for x in json.loads(r.stdout)["reasons"]))
            retro = d / "retro.yaml"
            retro.write_text("video_id: t1\n", encoding="utf-8")
            self._run("mark-retro", "--state", str(st), "--retro-yaml", str(retro))
            r = self._run("can-start-next", "--prev-state", str(st))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("START_NEXT_EPISODE", r.stdout)

    def test_can_start_next_refuses_unpublished_previous(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            st = d / "state.json"
            qa = d / "qa.txt"
            qa.write_text("PASS all\n", encoding="utf-8")
            self._run("triage", "--state", str(st), "--qa-report", str(qa))
            self.assertEqual(self._run("can-start-next", "--prev-state", str(st)).returncode, 1)
            self.assertEqual(self._run("can-start-next", "--prev-state", str(d / "missing.json")).returncode, 2)

    def test_owner_pause_refuses_next_episode_until_unpause(self) -> None:
        for flag in ([], ["--after"]):
            with tempfile.TemporaryDirectory() as td:
                d = Path(td)
                st = self._finish_episode(d)
                self.assertEqual(self._run("can-start-next", "--prev-state", str(st)).returncode, 0)
                r = self._run("pause", "--state", str(st), "--reason", "owner reviewing", *flag)
                self.assertEqual(r.returncode, 0, r.stderr)
                state = json.loads(st.read_text(encoding="utf-8"))
                self.assertEqual(state["next_action"], "QUEUE_PAUSED")
                r = self._run("can-start-next", "--prev-state", str(st), "--json")
                self.assertEqual(r.returncode, 1)
                self.assertIn("DO_NOT_START_NEXT_EPISODE", json.loads(r.stdout)["next_action"])
                # re-triage and re-mark-retro must not clear the pause
                self._run("triage", "--state", str(st), "--publish-report", str(self._pub(d)))
                self._run("mark-retro", "--state", str(st), "--retro-yaml", str(d / "retro.yaml"))
                self.assertEqual(json.loads(st.read_text(encoding="utf-8"))["next_action"], "QUEUE_PAUSED")
                self.assertEqual(self._run("can-start-next", "--prev-state", str(st)).returncode, 1)
                self.assertEqual(self._run("unpause", "--state", str(st)).returncode, 0)
                self.assertEqual(self._run("can-start-next", "--prev-state", str(st)).returncode, 0)

    def test_check_timing_uses_house_keys(self) -> None:
        hs = json.loads((REPO / "shared" / "house-standards.json").read_text(encoding="utf-8"))
        t = hs["production_loop"]["run_timing_min"]
        self.assertEqual((t["stage_cap"], t["wrap_up"], t["hard_kill"]), (40, 34, 50))
        cases = [(10, 0, "CONTINUE"), (34, 0, "WRAP_UP"), (40, 1, "STAGE_CAP"), (50, 1, "KILLED")]
        for elapsed, rc, verdict in cases:
            r = self._run("check-timing", "--elapsed-min", str(elapsed), "--json")
            self.assertEqual(r.returncode, rc, r.stdout + r.stderr)
            self.assertTrue(json.loads(r.stdout)["verdict"].startswith(verdict), r.stdout)

    def test_render_short_preflight_skipped_json_escapes_special_chars(self) -> None:
        rs = (REPO / "skills" / "remotion-vertical-short" / "scripts" / "render_short.sh").read_text(encoding="utf-8")
        # Header comment must reflect Directive #3 NVENC default, not stale "finals always use x264"
        self.assertNotIn("finals always use x264", rs)
        # Ensure both preflight_skipped.json writers use Python json.dumps (no raw printf %s JSON interpolation)
        self.assertNotIn('printf \'{"non_deliverable": true', rs)
        self.assertEqual(rs.count("json.dumps({\"non_deliverable\": True"), 2)
        weird_final = '/tmp/ep "quote"\\slash space.mp4'
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                'import json, os, sys; print(json.dumps({"non_deliverable": True, "reason": sys.argv[1], "final": os.path.basename(sys.argv[2])}))',
                "SKIP_PREFLIGHT=1",
                weird_final,
            ],
            capture_output=True, text=True, check=True,
        )
        parsed = json.loads(proc.stdout)
        self.assertTrue(parsed["non_deliverable"])
        self.assertEqual(parsed["reason"], "SKIP_PREFLIGHT=1")
        self.assertEqual(parsed["final"], 'ep "quote"\\slash space.mp4')

    def test_vram_and_thermal_preflight_abort_emits_operator_hint(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            pf_vram = d / "pf_vram.json"
            pf_vram.write_text(json.dumps({"ok": False, "error": "CUDA out of memory: VRAM 4950 MiB > guard"}), encoding="utf-8")
            r = self._run("triage", "--state", str(d / "st_vram.json"), "--preflight", str(pf_vram),
                          "--checkpoint-dir", str(d / "cp"), "--stage", "preflight", "--json")
            self.assertEqual(r.returncode, 1)
            out = json.loads(r.stdout)
            self.assertEqual(out["next_action"], "FIX_AND_RERENDER")
            self.assertEqual(out["abort_category"], "vram_or_thermal")
            self.assertIn("gpusched", out["operator_hint"])
            self.assertIn("workstation_preflight.py", out["operator_hint"])
            cp_txt = Path(out["checkpoint_file"]).read_text(encoding="utf-8")
            self.assertIn("vram_or_thermal", cp_txt)

            pf_norm = d / "pf_norm.json"
            pf_norm.write_text(json.dumps({"ok": False, "error": "caption contrast fail"}), encoding="utf-8")
            r2 = self._run("triage", "--state", str(d / "st_norm.json"), "--preflight", str(pf_norm), "--json")
            self.assertEqual(r2.returncode, 1)
            self.assertIsNone(json.loads(r2.stdout)["abort_category"])

            # Verify workstation_preflight.py errors[] list, operator boundary temp >= 89, overheating, fan failure, and non-matching words
            for msg in ("temp >= 89 C on GPU", "CPU overheating", "fan failure detected", "gpuwatch paused job"):
                pf_e = d / "pf_err.json"
                pf_e.write_text(json.dumps({"ok": False, "errors": [msg]}), encoding="utf-8")
                re_res = self._run("triage", "--state", str(d / "st_e.json"), "--version", "1", "--preflight", str(pf_e), "--root-cause", "probe", "--json")
                self.assertEqual(re_res.returncode, 1)
                self.assertEqual(json.loads(re_res.stdout)["abort_category"], "vram_or_thermal", msg=msg)
            for benign in ("temporary file missing", "retry attempt 2 failed", "zoom out too far", "temp=/tmp/foo"):
                pf_b = d / "pf_b.json"
                pf_b.write_text(json.dumps({"ok": False, "errors": [benign]}), encoding="utf-8")
                rb = self._run("triage", "--state", str(d / "st_b.json"), "--version", "1", "--preflight", str(pf_b), "--root-cause", "probe", "--json")
                self.assertEqual(rb.returncode, 1)
                self.assertIsNone(json.loads(rb.stdout)["abort_category"], msg=benign)
            # Passing preflight clears abort_category / operator_hint
            pf_ok = d / "pf_ok.json"
            pf_ok.write_text(json.dumps({"ok": True}), encoding="utf-8")
            rc_clr = self._run("triage", "--state", str(d / "st_vram.json"), "--version", "2", "--preflight", str(pf_ok), "--root-cause", "GPU cooled", "--json")
            self.assertEqual(rc_clr.returncode, 0)
            self.assertIsNone(json.loads(rc_clr.stdout)["abort_category"])


if __name__ == "__main__":
    unittest.main()
