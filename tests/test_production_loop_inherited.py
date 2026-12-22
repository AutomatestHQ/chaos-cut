#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for inherited_open_items tracking in shared/scripts/production_loop.py (Issue #200)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LOOP = REPO / "shared" / "scripts" / "production_loop.py"


class TestProductionLoopInheritedOpenItems(unittest.TestCase):
    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, str(LOOP), *args], capture_output=True, text=True, check=False)

    def test_episode_start_and_pre_render_fail_closed_when_inherited_step_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            pf = d / "preflight.json"
            pf.write_text(json.dumps({"ok": True}), encoding="utf-8")
            for stage in ("episode-start", "pre-render"):
                st = d / f"state_{stage}.json"
                r = self._run("triage", "--state", str(st), "--stage", stage, "--preflight", str(pf), "--json")
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                out = json.loads(r.stdout)
                self.assertEqual(out["next_action"], "FIX_AND_RERENDER")
                state = json.loads(st.read_text(encoding="utf-8"))
                checks = [f["check"] for f in state["blocking_fails"]]
                self.assertIn("inherited_open_items", checks)
                chk = self._run("check-inherited", "--state", str(st), "--json")
                self.assertEqual(chk.returncode, 1)

            # Explicit flag enforces the gate at any stage
            st_flag = d / "state_flag.json"
            rf = self._run("triage", "--state", str(st_flag), "--stage", "qa-v1", "--preflight", str(pf), "--require-inherited-open-items", "--json")
            self.assertEqual(rf.returncode, 1)
            self.assertIn("inherited_open_items", [f["check"] for f in json.loads(st_flag.read_text(encoding="utf-8"))["blocking_fails"]])

    def test_inherit_open_items_consumes_retro_checkpoint_licences_and_passes_with_statuses(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            retro = d / "retro.yaml"
            retro.write_text(
                "\n".join([
                    "failed:",
                    "  - F-01 Missing -sws_dither none",
                    "qa_misses:",
                    "  - caught: cheek chroma mottle",
                    "    missed_by: stage_7_vq",
                    "lessons:",
                    "  - lesson: Keep 10-bit plates lossless",
                    "    target: cards/aspects/encoding-delivery.md",
                    "provisional:",
                    "  - key: ingest",
                    "    status: keep",
                    "    evidence: clean",
                    "  - key: camera",
                    "    status: retune",
                    "    evidence: drift check tuned",
                ]) + "\n",
                encoding="utf-8",
            )
            cp = d / "checkpoint-qa-v1.md"
            cp.write_text(
                "\n".join([
                    "# Checkpoint: qa (v1)",
                    "- Blocking fails (1):",
                    "  - [qa_gate] face_color: hue shift",
                    "- INPUT-LIMITED warnings (1):",
                    "  - [qa_gate] headroom: WARN headroom INPUT-LIMITED",
                    "- Run-local deviations:",
                    "  - no scheduler job id recorded",
                    "- Open items:",
                    "  - [carried] calibrate flash screen on next real episode",
                ]) + "\n",
                encoding="utf-8",
            )
            lic = d / "licences.md"
            lic.write_text(
                "\n".join([
                    "# Licences",
                    "- BGM: self-made original",
                    "- Zero pending items for fonts.",
                    "## Open items",
                    "- Verify press-kit attribution URL for game logo",
                    "- [ ] Confirm SFX source link",
                ]) + "\n",
                encoding="utf-8",
            )
            st = d / "new_ep" / "loop_state.json"
            out_json = d / "new_ep" / "inherited_open_items.json"
            cp_dir = d / "new_ep" / "notes"
            r = self._run(
                "inherit-open-items",
                "--state", str(st),
                "--prev-retro", str(retro),
                "--prev-checkpoint", str(cp),
                "--prev-licences", str(lic),
                "--status", "retro:failed:1=resolved",
                "--status", "retro:qa_misses:1=carried",
                "--status", "retro:lessons:1=resolved",
                "--status", "retro:provisional:camera=carried",
                "--status", "checkpoint:blocking:1=resolved",
                "--status", "licences:open:1=carried",
                "--checkpoint-dir", str(cp_dir),
                "--out-json", str(out_json),
                "--json",
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads(r.stdout)
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["item_count"], 10)
            self.assertEqual(rep["status_counts"]["resolved"], 3)
            self.assertEqual(rep["status_counts"]["carried"], 4)
            self.assertEqual(rep["status_counts"]["open"], 3)
            self.assertTrue(out_json.is_file())
            self.assertIn("inherited_open_items", json.loads(out_json.read_text(encoding="utf-8")))

            cp_txt = Path(rep["checkpoint_file"]).read_text(encoding="utf-8")
            self.assertIn("- Inherited open items (10):", cp_txt)
            self.assertIn("[resolved] (retro:failed:1, retrospective)", cp_txt)
            self.assertIn("[carried] (licences:open:1, licences)", cp_txt)

            self.assertEqual(self._run("check-inherited", "--state", str(st)).returncode, 0)
            self.assertEqual(self._run("check-inherited", "--state", str(out_json)).returncode, 0)

            pf = d / "preflight.json"
            pf.write_text(json.dumps({"ok": True}), encoding="utf-8")
            tr = self._run("triage", "--state", str(st), "--stage", "pre-render", "--preflight", str(pf), "--json")
            self.assertEqual(tr.returncode, 0, tr.stdout + tr.stderr)
            self.assertEqual(json.loads(tr.stdout)["next_action"], "PROCEED_TO_RENDER_AND_QA")

    def test_inherit_open_items_rejects_missing_sources_and_invalid_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            st = d / "state.json"
            self.assertEqual(self._run("inherit-open-items", "--state", str(st)).returncode, 2)
            self.assertEqual(
                self._run("inherit-open-items", "--state", str(st), "--prev-retro", str(d / "missing.yaml")).returncode,
                2,
            )
            bad_state = d / "bad.json"
            bad_state.write_text(
                json.dumps({"inherited_open_items": {"recorded": True, "items": [{"id": "x", "summary": "bad", "status": "skipped"}]}}),
                encoding="utf-8",
            )
            self.assertEqual(self._run("check-inherited", "--state", str(bad_state)).returncode, 1)

    def test_licences_mixed_todo_and_open_source_edge_cases(self) -> None:
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared/scripts"))
        import production_loop as pl
        with tempfile.TemporaryDirectory() as td:
            lic = Path(td) / "licences.md"
            lic.write_text(
                "# Open Source Licences\n"
                "- MIT: Foo library\n"
                "- Foo clip (open-source CC0)\n"
                "- No open items for clip A; TODO: fix clip B\n",
                encoding="utf-8",
            )
            items = pl._read_licences_open_items(lic, "open")
            self.assertEqual(len(items), 1, items)
            self.assertIn("TODO: fix clip B", items[0]["summary"])


if __name__ == "__main__":
    unittest.main()
