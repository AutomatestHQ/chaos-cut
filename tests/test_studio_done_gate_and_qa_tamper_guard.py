# SPDX-License-Identifier: Apache-2.0
"""Unit tests for studio_done_gate_and_qa_tamper_guard (Wave SKY, Slot 02/10: SKY-CUT-E1)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

MOD_PATH = Path(__file__).resolve().parents[1] / "shared" / "scripts" / "studio_done_gate_and_qa_tamper_guard.py"
SPEC = importlib.util.spec_from_file_location("studio_done_gate_and_qa_tamper_guard", MOD_PATH)
assert SPEC and SPEC.loader
MOD = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = MOD
SPEC.loader.exec_module(MOD)


BASE_STD = {
    "integrated_lufs_target": -14.0,
    "true_peak_max_dbtp": -1.5,
    "vmaf_min": 90.0,
    "ocr_recall_min": 0.95,
    "dereverb_alimiter_level": 0,
    "publish_gate_check_count": 143,
    "four_zone_presenter_cleanup_required": True,
}


class TestStudioDoneGateAndQaTamperGuard(unittest.TestCase):
    def test_standards_pass_and_relaxation_blocked(self) -> None:
        self.assertTrue(MOD.compare_house_standards(BASE_STD, dict(BASE_STD))["passed"])

        tampered = dict(BASE_STD)
        tampered["integrated_lufs_target"] = -12.0
        tampered["true_peak_max_dbtp"] = -0.5
        tampered["vmaf_min"] = 82.0
        tampered["ocr_recall_min"] = 0.85
        tampered["dereverb_alimiter_level"] = 1
        tampered["publish_gate_check_count"] = 140
        tampered["four_zone_presenter_cleanup_required"] = False
        res = MOD.compare_house_standards(BASE_STD, tampered)
        self.assertFalse(res["passed"])
        self.assertEqual(len(res["violations"]), 7)

    def test_stricter_base_floor_cannot_be_relaxed_and_bool_nan_rejected(self) -> None:
        strict_base = dict(BASE_STD)
        strict_base["vmaf_min"] = 93.0
        relaxed_head = dict(BASE_STD)
        relaxed_head["vmaf_min"] = 91.0
        res = MOD.compare_house_standards(strict_base, relaxed_head)
        self.assertFalse(res["passed"])
        self.assertTrue(any("FLOOR_RELAXED:vmaf_min" in v for v in res["violations"]))

        bool_head = dict(BASE_STD)
        bool_head["vmaf_min"] = True
        bool_head["true_peak_max_dbtp"] = float("nan")
        res_bad = MOD.compare_house_standards(BASE_STD, bool_head)
        self.assertFalse(res_bad["passed"])
        self.assertGreaterEqual(len(res_bad["violations"]), 2)

    def test_qa_test_diff_python_and_js(self) -> None:
        py_base = (
            "class TestA:\n"
            "    def test_audio_lufs(self):\n"
            "        assert True\n"
            "    def test_vmaf(self):\n"
            "        assert 92 >= 90\n"
            "class TestB:\n"
            "    def test_vmaf(self):\n"
            "        assert True\n"
        )
        py_head = (
            "import pytest\n"
            "class TestA:\n"
            "    @pytest.mark.skip\n"
            "    def test_audio_lufs(self):\n"
            "        assert True\n"
            "class TestB:\n"
            "    def test_vmaf(self):\n"
            "        self.skipTest('nope')\n"
        )
        res_py = MOD.audit_qa_test_diff(py_base, py_head, is_js=False)
        self.assertFalse(res_py["passed"])
        self.assertEqual(res_py["deleted"], ["TestA.test_vmaf"])
        self.assertEqual(res_py["newly_skipped"], ["TestA.test_audio_lufs", "TestB.test_vmaf"])

        js_base = "it('renders captions', () => { expect(true).toBe(true); });\ntest(`hero`, () => {});\nit('stays active', () => {});"
        js_head = "it.skip('renders captions', () => { expect(true).toBe(true); });\nxtest(`hero`, () => {});\n// it('stays active', () => {});"
        res_js = MOD.audit_qa_test_diff(js_base, js_head, is_js=True)
        self.assertFalse(res_js["passed"])
        self.assertEqual(res_js["deleted"], ["stays active"])
        self.assertEqual(res_js["newly_skipped"], ["hero", "renders captions"])

        py_raise_base = "class TestR:\n    def test_keep(self):\n        assert True\n"
        py_raise_head = "import unittest\nclass TestR:\n    def test_keep(self):\n        raise unittest.SkipTest('bypass')\n"
        res_raise = MOD.audit_qa_test_diff(py_raise_base, py_raise_head, is_js=False)
        self.assertFalse(res_raise["passed"])
        self.assertEqual(res_raise["newly_skipped"], ["TestR.test_keep"])

        syn_res = MOD.audit_qa_test_diff(py_base, "def test_broken(:\n", is_js=False)
        self.assertFalse(syn_res["passed"])
        self.assertIn("syntax_error", syn_res)

    def test_hardcoded_episode_id_blocked(self) -> None:
        self.assertTrue(MOD.detect_hardcoded_episode_ids("def run(ep_id):\n    return ep_id\n")["passed"])
        bad = MOD.detect_hardcoded_episode_ids("def run():\n    return ('EP042_intro.mp4', 'retro_ep07.mp4', 'Ep1.wav')\n")
        self.assertFalse(bad["passed"])
        self.assertEqual(bad["episode_ids"], ["EP042", "Ep1", "ep07"])

    def test_load_base_house_standards_from_git_pipes_into_compare_and_catches_tamper(self) -> None:
        with self.assertRaises(ValueError):
            MOD.load_base_house_standards_from_git(Path("."), base_ref="--exec=sh")
        with self.assertRaises(ValueError):
            MOD.load_base_house_standards_from_git(Path("."), base_ref="HEAD", rel_path="../secret.json")
        with self.assertRaises(ValueError):
            MOD.load_base_house_standards_from_git(Path("."), base_ref="HEAD", rel_path="/etc/passwd")

        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=repo, check=True)
            subprocess.run(["git", "config", "user.name", "Test"], cwd=repo, check=True)
            hs = repo / "shared/house-standards.json"
            hs.parent.mkdir(parents=True, exist_ok=True)
            base_doc = {"loudness": {"integrated_lufs": -14.0, "true_peak_max_dbtp": -1.5, "alimiter_auto_level": False}}
            hs.write_text(json.dumps(base_doc), encoding="utf-8")
            subprocess.run(["git", "add", "shared/house-standards.json"], cwd=repo, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=repo, check=True)

            loaded_base = MOD.load_base_house_standards_from_git(repo, base_ref="HEAD")
            self.assertTrue(MOD.compare_house_standards(loaded_base, loaded_base)["passed"])

            # Mutate HEAD house-standards.json WITH decoy top-level flat key shadowing -> must still FAIL
            tampered_doc = {
                "integrated_lufs_target": -14.0,
                "loudness": {"integrated_lufs": -11.0, "true_peak_max_dbtp": -0.5, "alimiter_auto_level": True},
            }
            hs.write_text(json.dumps(tampered_doc), encoding="utf-8")
            res_tamper = MOD.compare_house_standards(loaded_base, tampered_doc)
            self.assertFalse(res_tamper["passed"])
            self.assertEqual(len(res_tamper["violations"]), 3)

            # --base-ref CLI must reject symlinked head house-standards.json
            outside = Path(td) / "clean_outside.json"
            outside.write_text(json.dumps(base_doc), encoding="utf-8")
            hs.unlink()
            hs.symlink_to(outside)
            proc_sym = subprocess.run(
                [sys.executable, str(MOD_PATH), "--base-ref", "HEAD", "--repo-root", str(repo)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc_sym.returncode, 2)

    def test_combined_gate(self) -> None:
        res = MOD.evaluate_studio_pr_gate(
            BASE_STD,
            dict(BASE_STD),
            "def test_ok():\n    assert 1 == 1\n",
            "def test_ok():\n    assert 1 == 1\n",
            "def render(name):\n    return name\n",
        )
        self.assertTrue(res["passed"])


if __name__ == "__main__":
    unittest.main()
