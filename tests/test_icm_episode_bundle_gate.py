#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for ChaosCut ICM episode bundle & bilingual quote gate (#ICM-CUT-E1)."""
from __future__ import annotations

import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "shared" / "scripts" / "icm_episode_bundle_gate.py"
sys.path.insert(0, str(SCRIPT_PATH.parent))
import icm_episode_bundle_gate as gate


def _scaffold_episode(
    root: Path,
    *,
    shared: bool = True,
    check_text: str = "pass\n",
    ctx_text: str = "Read _shared/brand.md\n",
) -> None:
    if shared:
        (root / "_shared").mkdir(parents=True, exist_ok=True)
        (root / "_shared" / "brand.md").write_text("Caliber v2.0\n", encoding="utf-8")
    s1 = root / "stages" / "01_script"
    (s1 / "output").mkdir(parents=True, exist_ok=True)
    (s1 / "CONTEXT.md").write_text(ctx_text, encoding="utf-8")
    (s1 / "output" / "script.md").write_text("Clean draft.\n", encoding="utf-8")
    (s1 / "check.md").write_text(check_text, encoding="utf-8")


class TestIcmEpisodeBundleGate(unittest.TestCase):
    def test_valid_episode_passes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _scaffold_episode(ep)
            res = gate.validate_episode_bundle(ep)
            self.assertTrue(res["ok"], res)

    def test_rejects_write_into_shared_factory(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _scaffold_episode(ep, ctx_text="Write output to _shared/brand.md\n")
            res = gate.validate_episode_bundle(ep)
            self.assertFalse(res["ok"])
            self.assertIn("SHARED_WRITE_VIOLATION", [i["code"] for i in res["issues"]])

        for ctx in (
            "cp draft.md _shared/brand.md\n",
            "echo x > ../_shared/brand.md\n",
            "echo x > _shared\n",
            "Writes new rules into _shared/brand.md\n",
            "Write output to:\n  _shared/brand.md\n",
            'Path("_shared/brand.md").write_text("x")\n',
            "Write directly to _shared/voice.md\n",
        ):
            with tempfile.TemporaryDirectory() as td:
                ep = Path(td)
                _scaffold_episode(ep, ctx_text=ctx)
                res = gate.validate_episode_bundle(ep)
                self.assertIn("SHARED_WRITE_VIOLATION", [i["code"] for i in res["issues"]], msg=ctx)

        for ok_ctx in (
            "Read _shared/brand.md before writing output to stages/01_script/output/\n",
            "See _shared/brand.md -> stages/01_script/\n",
            "Never edit _shared/brand.md\n",
        ):
            with tempfile.TemporaryDirectory() as td:
                ep = Path(td)
                _scaffold_episode(ep, ctx_text=ok_ctx)
                res = gate.validate_episode_bundle(ep)
                self.assertNotIn("SHARED_WRITE_VIOLATION", [i["code"] for i in res["issues"]], msg=ok_ctx)

        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _scaffold_episode(ep)
            s_dup = ep / "stages" / "01_alt"
            (s_dup / "output").mkdir(parents=True, exist_ok=True)
            (s_dup / "CONTEXT.md").write_text("Read _shared/brand.md\n", encoding="utf-8")
            (s_dup / "check.md").write_text("pass\n", encoding="utf-8")
            res = gate.validate_episode_bundle(ep)
            self.assertIn("DUPLICATE_STAGE_NUMBER", [i["code"] for i in res["issues"]])

    def test_rejects_failed_check_md_and_pass_fail_ambiguous(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _scaffold_episode(ep, check_text="fail: missing caption track\n")
            res = gate.validate_episode_bundle(ep)
            self.assertFalse(res["ok"])
            self.assertIn("STAGE_CHECK_FAILED", [i["code"] for i in res["issues"]])

            _scaffold_episode(ep, check_text="pass/fail\n")
            res2 = gate.validate_episode_bundle(ep)
            self.assertFalse(res2["ok"])
            self.assertIn("STAGE_CHECK_FAILED", [i["code"] for i in res2["issues"]])

            for bad in ("pass? no\n", "pass - actually fail\n"):
                _scaffold_episode(ep, check_text=bad)
                res3 = gate.validate_episode_bundle(ep)
                self.assertFalse(res3["ok"], msg=bad)
                self.assertIn("STAGE_CHECK_FAILED", [i["code"] for i in res3["issues"]], msg=bad)

    def test_bilingual_arabic_english_verbatim_quote(self) -> None:
        tx = "We built a fast pipeline. هذا الاختبار لا يفشل أبداً when configured properly."
        quotes = [
            {"id": "q_en", "quote": "We built a fast pipeline.", "start_s": 0.0, "end_s": 2.4},
            {"id": "q_ar", "quote": "هذا الاختبار لا يفشل أبدا", "start_s": 2.5, "end_s": 5.0},
        ]
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _scaffold_episode(ep)
            res = gate.validate_episode_bundle(ep, transcript=tx, quotes=quotes)
            self.assertTrue(res["ok"], res)

    def test_rejects_reversed_and_nonfinite_timestamp_ranges(self) -> None:
        tx = "Deterministic testing matters."
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _scaffold_episode(ep)
            rev = gate.validate_episode_bundle(
                ep,
                transcript=tx,
                quotes=[{"id": "q_rev", "quote": "Deterministic testing matters.", "start_s": 12.0, "end_s": 4.5}],
            )
            self.assertIn("REVERSED_TIMESTAMP", [i["code"] for i in rev["issues"]])

            nan_ts = gate.validate_episode_bundle(
                ep,
                transcript=tx,
                quotes=[{"id": "q_nan", "quote": "Deterministic testing matters.", "start_s": math.nan, "end_s": 4.5}],
            )
            self.assertIn("INVALID_TIMESTAMP", [i["code"] for i in nan_ts["issues"]])

    def test_en_and_ar_ellipsis_negation_drop_detected(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _scaffold_episode(ep)
            en = gate.validate_episode_bundle(
                ep,
                transcript="This approach is not safe for production deploys.",
                quotes=[{"id": "q_neg_en", "quote": "This approach is ... safe for production deploys.", "start_s": 0, "end_s": 3}],
            )
            self.assertIn("NEGATION_DROPPED_IN_ELLIPSIS", [i["code"] for i in en["issues"]])

            ar = gate.validate_episode_bundle(
                ep,
                transcript="النظام مكانش جاهز للإطلاق اليوم.",
                quotes=[{"id": "q_neg_ar", "quote": "النظام ... جاهز للإطلاق اليوم.", "start_s": 0, "end_s": 3}],
            )
            self.assertIn("NEGATION_DROPPED_IN_ELLIPSIS", [i["code"] for i in ar["issues"]])

    def test_keep_out_blocks_quotes_and_stage_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _scaffold_episode(ep)
            meta = ep / "_meta"
            meta.mkdir()
            (meta / "keep-out.txt").write_text("# Embargo\nsecret launch date\nإطلاق سري\n", encoding="utf-8")
            nested = ep / "stages" / "01_script" / "output" / "sub"
            nested.mkdir()
            (nested / "captions.srt").write_text("1\n00:00:00,000 --> 00:00:01,000\nاطلاق سري\n", encoding="utf-8")
            res = gate.validate_episode_bundle(
                ep,
                transcript="Do not reveal the secret\u200blaunch date.",
                quotes=[{"id": "q_ko", "quote": "secret\u200blaunch date", "start_s": 1, "end_s": 2}],
            )
            self.assertFalse(res["ok"])
            ko_hits = [i for i in res["issues"] if i["code"] == "KEEP_OUT_MATCH"]
            self.assertGreaterEqual(len(ko_hits), 2)
            self.assertTrue(gate.check_keep_out("sec\u200bret\u200blaunch date", ["secret launch date"]))
            self.assertTrue(gate.check_keep_out("secret\u2067launch date", ["secret launch date"]))

    def test_rejects_boundary_spoof_and_symlink_escape(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _scaffold_episode(ep)
            bad_bound = gate.validate_episode_bundle(
                ep,
                transcript="This build is unsafe for release.",
                quotes=[{"id": "q_b", "quote": "safe for release.", "start_s": 0, "end_s": 1}],
            )
            self.assertIn("QUOTE_NOT_VERBATIM", [i["code"] for i in bad_bound["issues"]])

            secret = ep / "outside.txt"
            secret.write_text("outside", encoding="utf-8")
            nested = ep / "stages" / "01_script" / "output" / "sub"
            nested.mkdir()
            os.symlink(secret, nested / "leak.txt")
            sym_res = gate.validate_episode_bundle(ep)
            self.assertIn("SYMLINK_PATH_FORBIDDEN", [i["code"] for i in sym_res["issues"]])

            qfile = ep / "quotes.json"
            qfile.write_text('[{"id":"q","quote":"missing"}]', encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(SCRIPT_PATH), "--episode-root", str(ep), "--quotes-json", str(qfile)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 1)
            self.assertIn("MISSING_TRANSCRIPT", proc.stdout)


if __name__ == "__main__":
    unittest.main()
