#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Unit tests for postmux_echo_gate, .grok/.githooks posture, and qa_gate/publish_gate wiring (SKH-CUT-S1)."""
from __future__ import annotations

import datetime as dt
import importlib.util
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
from postmux_echo_gate import (  # noqa: E402
    evaluate_postmux_echo_telemetry,
    main as postmux_main,
    verify_grok_and_precommit_posture,
)


def _load_publish_gate():
    spec = importlib.util.spec_from_file_location(
        "publish_gate_skh",
        REPO_ROOT / "skills" / "publish-gate" / "scripts" / "publish_gate.py",
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class PostmuxEchoGateTests(unittest.TestCase):
    def test_rejects_unconditional_no_wpe_and_roomy_tails(self) -> None:
        clean = {
            "pause_tail_rms_dbfs": -51.4,
            "early_to_late_drop_db": 24.5,
            "true_peak_dbtp": -1.6,
        }
        self.assertTrue(evaluate_postmux_echo_telemetry(clean)["ok"])
        bad_flag = evaluate_postmux_echo_telemetry(clean, allow_no_wpe_flag=True)
        self.assertFalse(bad_flag["ok"])
        self.assertIn("UNCONDITIONAL_ALLOW_NO_WPE_FORBIDDEN", bad_flag["errors"])

        # Explicit non-echo exemption permits allow_no_wpe_flag when telemetry is clean
        ok_exempt = evaluate_postmux_echo_telemetry(
            clean,
            allow_no_wpe_flag=True,
            explicit_non_echo_reason="Dry vocal booth recording verified",
        )
        self.assertTrue(ok_exempt["ok"])

        # Cf-only whitespace reason cannot bypass unconditional flag guard
        cf_only = evaluate_postmux_echo_telemetry(
            clean,
            allow_no_wpe_flag=True,
            explicit_non_echo_reason="\u200b\u2068 ",
        )
        self.assertFalse(cf_only["ok"])
        self.assertIn("UNCONDITIONAL_ALLOW_NO_WPE_FORBIDDEN", cf_only["errors"])

        roomy = evaluate_postmux_echo_telemetry(
            {"pause_tail_rms_dbfs": -34.0, "early_to_late_drop_db": 9.2, "true_peak_dbtp": -0.8}
        )
        self.assertEqual(len(roomy["errors"]), 3)

    def test_rejects_missing_nan_and_bool_telemetry(self) -> None:
        self.assertIn("MISSING_VOICE_TELEMETRY", evaluate_postmux_echo_telemetry(None)["errors"])
        nan_res = evaluate_postmux_echo_telemetry(
            {"pause_tail_rms_dbfs": math.nan, "early_to_late_drop_db": 22.0, "true_peak_dbtp": -2.0}
        )
        self.assertFalse(nan_res["ok"])
        self.assertIn("INVALID_VOICE_TELEMETRY", nan_res["errors"])

        bool_res = evaluate_postmux_echo_telemetry(
            {"pause_tail_rms_dbfs": False, "early_to_late_drop_db": 22.0, "true_peak_dbtp": -2.0}
        )
        self.assertFalse(bool_res["ok"])
        self.assertIn("INVALID_VOICE_TELEMETRY", bool_res["errors"])

    def test_grok_config_and_precommit_posture(self) -> None:
        toml_path = REPO_ROOT / ".grok" / "config.toml"
        hook_path = REPO_ROOT / ".githooks" / "pre-commit"
        self.assertTrue(toml_path.is_file())
        self.assertTrue(hook_path.is_file())
        verdict = verify_grok_and_precommit_posture(
            toml_path.read_text(encoding="utf-8"),
            has_precommit_hook=hook_path.is_file(),
        )
        self.assertTrue(verdict["ok"], verdict)
        # Commented-out directives must NOT pass strict TOML parsing
        spoofed = "# respect_gitignore = true\n# worktree_inherits_main_approvals = false\n"
        self.assertFalse(verify_grok_and_precommit_posture(spoofed, has_precommit_hook=True)["ok"])
        self.assertEqual(postmux_main(["--check-posture", str(REPO_ROOT)]), 0)

    def test_qa_gate_and_publish_gate_wiring(self) -> None:
        qa_txt = (REPO_ROOT / "skills" / "video-qa-gate" / "scripts" / "qa_gate.sh").read_text(encoding="utf-8")
        self.assertIn("postmux_echo_gate.py", qa_txt)
        self.assertIn("CHAOSCUT_STRICT_WPE", qa_txt)
        self.assertEqual(qa_txt.count("--allow-no-wpe"), 2)

        pg = _load_publish_gate()
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dummy_final = root / "final.mp4"
            dummy_final.write_bytes(b"fake-mp4")
            manifest = {
                "video_id": "test-ep",
                "brand": "retro",
                "format": "short",
                "verify_postmux_echo": True,
                "postmux_echo_telemetry": {
                    "pause_tail_rms_dbfs": -31.0,
                    "early_to_late_drop_db": 8.5,
                    "true_peak_dbtp": -0.7,
                },
            }
            gate = pg.Gate(
                manifest,
                root,
                dummy_final,
                "pre-delivery",
                dt.date(2027, 1, 2),
                root / "out",
                None,
                check_postmux_echo=True,
            )
            gate._probe = {"duration": 30.0, "width": 1080, "height": 1920, "fps": 30.0, "has_audio": True, "has_video": True}
            gate.group = "final.format"
            gate.final_format()
            echo_rows = [r for r in gate.results if r["id"] == "final.format.postmux_echo"]
            self.assertEqual(len(echo_rows), 1)
            self.assertEqual(echo_rows[0]["status"], "FAIL")

            # Clean telemetry passes
            manifest["postmux_echo_telemetry"] = {
                "pause_tail_rms_dbfs": -50.0,
                "early_to_late_drop_db": 23.0,
                "true_peak_dbtp": -1.7,
            }
            gate_ok = pg.Gate(
                manifest,
                root,
                dummy_final,
                "pre-delivery",
                dt.date(2027, 1, 2),
                root / "out2",
                None,
                check_postmux_echo=True,
            )
            gate_ok._probe = dict(gate._probe)
            gate_ok.group = "final.format"
            gate_ok.final_format()
            echo_rows_ok = [r for r in gate_ok.results if r["id"] == "final.format.postmux_echo"]
            self.assertEqual(len(echo_rows_ok), 1)
            self.assertEqual(echo_rows_ok[0]["status"], "PASS")

            # Unsafe postmux_echo_telemetry_file surfaces tf_err diagnostic
            manifest_bad_path = {
                "video_id": "test-ep",
                "brand": "retro",
                "format": "short",
                "postmux_echo_telemetry_file": "../escape.json",
            }
            gate_esc = pg.Gate(
                manifest_bad_path,
                root,
                dummy_final,
                "pre-delivery",
                dt.date(2027, 1, 2),
                root / "out3",
                None,
                check_postmux_echo=True,
            )
            gate_esc._probe = dict(gate._probe)
            gate_esc.group = "final.format"
            gate_esc.final_format()
            esc_rows = [r for r in gate_esc.results if r["id"] == "final.format.postmux_echo"]
            self.assertEqual(len(esc_rows), 1)
            self.assertEqual(esc_rows[0]["status"], "FAIL")
            self.assertIn("unsafe postmux_echo_telemetry_file", esc_rows[0]["msg"])

    def test_precommit_hook_blocks_spaces_nonascii_dash_and_staged_blob(self) -> None:
        hook = REPO_ROOT / ".githooks" / "pre-commit"
        legacy = "#" + bytes((0x00, 0x55, 0x96)).hex()
        synthetic_pat_fixture = "gh" + "p_" + "A" * 24
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True, timeout=15)
            for fname, payload in (
                ("my file.txt", f"color: {legacy}\n"),
                ("مصر.txt", f"color: {legacy}\n"),
                ("-q.txt", f"fixture={synthetic_pat_fixture}\n"),
            ):
                p = repo / fname
                p.write_text(payload, encoding="utf-8")
                subprocess.run(["git", "add", "--", fname], cwd=repo, check=True, timeout=15)
                # Clean working tree after staging to verify index-blob inspection
                p.write_text("clean worktree\n", encoding="utf-8")
                res = subprocess.run([str(hook)], cwd=repo, capture_output=True, text=True, timeout=30)
                self.assertNotEqual(res.returncode, 0, f"pre-commit failed to catch {fname!r}: {res.stdout}{res.stderr}")
                subprocess.run(["git", "reset", "--", fname], cwd=repo, check=True, timeout=15)
                p.unlink()

            # Clean staged file passes
            ok_file = repo / "clean note.txt"
            ok_file.write_text("Caliber v2.1 #0F172A\n", encoding="utf-8")
            subprocess.run(["git", "add", "--", "clean note.txt"], cwd=repo, check=True, timeout=15)
            ok_res = subprocess.run([str(hook)], cwd=repo, capture_output=True, text=True, timeout=30)
            self.assertEqual(ok_res.returncode, 0, ok_res.stdout + ok_res.stderr)


if __name__ == "__main__":
    unittest.main()
