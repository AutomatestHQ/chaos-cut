#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""End-to-end verification suite for Epic #132:
Portable 10-Host Skill Export & Fail-Closed Episode-Pack Contract.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPORT_SCRIPT = REPO_ROOT / "scripts" / "export_portable_skills.py"
PACK_CHECK = REPO_ROOT / "skills" / "episode-pack-contract" / "scripts" / "pack_check.py"
PRODUCTION_LOOP = REPO_ROOT / "shared" / "scripts" / "production_loop.py"
HOUSE_STANDARDS = REPO_ROOT / "shared" / "house-standards.json"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_complete_episode_pack(pack: Path) -> None:
    """Create a complete, valid episode pack passing every lifecycle stage."""
    hs = json.loads(HOUSE_STANDARDS.read_text(encoding="utf-8"))
    end_card_dur = float(hs["qa_thresholds"]["end_card_min_s"])
    speech_end = 12.5
    end_card_start = round(speech_end + 0.15, 3)
    total_s = round(end_card_start + end_card_dur, 3)

    (pack / "plan").mkdir(parents=True, exist_ok=True)
    (pack / "remotion" / "public" / "brand").mkdir(parents=True, exist_ok=True)
    (pack / "qa").mkdir(parents=True, exist_ok=True)
    (pack / "data").mkdir(parents=True, exist_ok=True)
    (pack / "output").mkdir(parents=True, exist_ok=True)

    (pack / "words.json").write_text(
        json.dumps({"words": [{"word": "hello", "start": 0.0, "end": speech_end}]}),
        encoding="utf-8",
    )
    (pack / "licences.md").write_text(
        "# Licences\n- BGM: original self-made chiptune loop (CC0-1.0)\n",
        encoding="utf-8",
    )
    plan = {
        "episode": {"id": "ep132", "title": "Epic 132 E2E Episode"},
        "brand": {"name": "retro"},
        "skills_used": ["iterative-production-loop", "episode-pack-contract"],
        "features": {"has_presenter": True, "has_bgm": True},
        "timing": {
            "speech": {"first_s": 0.0, "last_s": speech_end},
            "end_card": {"start_s": end_card_start, "duration_s": end_card_dur},
            "total_s": total_s,
        },
        "publish": False,
    }
    (pack / "plan" / "plan.yaml").write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
    (pack / "remotion" / "public" / "brand" / "brand-kit.json").write_text(
        json.dumps(
            {
                "brand": "retro",
                "palette": {"bg": "#0b1020", "accent": "#4ade80"},
                "fonts": {"caption": "Cairo"},
            }
        ),
        encoding="utf-8",
    )
    inh = subprocess.run(
        [
            sys.executable,
            str(PRODUCTION_LOOP),
            "inherit-open-items",
            "--state",
            str(pack / "work" / "loop_state.json"),
            "--no-previous-episode",
            "--out-json",
            str(pack / "inherited_open_items.json"),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert inh.returncode == 0, inh.stdout + inh.stderr

    (pack / "preflight.json").write_text(json.dumps({"ok": True}), encoding="utf-8")
    (pack / "qa" / "contact_sheet.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 16)
    (pack / "data" / "publish_metadata.json").write_text(
        json.dumps({"title": "Epic 132 Test", "description": "Valid test metadata"}),
        encoding="utf-8",
    )
    (pack / "output" / "ep132.ar.srt").write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nمرحبا\n",
        encoding="utf-8",
    )
    (pack / "output" / "ep132.en.srt").write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nHello\n",
        encoding="utf-8",
    )
    (pack / "data" / "publish_manifest.json").write_text(
        json.dumps(
            {
                "video_id": "ep132",
                "brand": "retro",
                "format": "short",
                "publish": False,
                "publisher_policy": [
                    {"publisher": "Example Studio", "source_url": "https://example.org/policy"}
                ],
            }
        ),
        encoding="utf-8",
    )
    (pack / "publish_gate_report.json").write_text(
        json.dumps({"ok": True, "status": "pass", "results": []}),
        encoding="utf-8",
    )
    (pack / "retro.yaml").write_text(
        yaml.safe_dump({"episode": "ep132", "lessons": []}, sort_keys=False),
        encoding="utf-8",
    )


class TestEpic132E2E(unittest.TestCase):
    def test_portable_export_10_hosts_deterministic_hashes_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            d1 = Path(td1) / "out1"
            d2 = Path(td2) / "out2"
            cmd_base = [
                sys.executable,
                str(EXPORT_SCRIPT),
                "--target",
                "portable",
                "--zip",
                "--verify",
                "--emit-migration-manifest",
            ]
            r1 = subprocess.run(
                [*cmd_base, "--out", str(d1)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            r2 = subprocess.run(
                [*cmd_base, "--out", str(d2)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

            m1 = json.loads((d1 / "migration-manifest.json").read_text(encoding="utf-8"))
            m2 = json.loads((d2 / "migration-manifest.json").read_text(encoding="utf-8"))

            for label, m in (("run1", m1), ("run2", m2)):
                hv = m["host_verification"]
                self.assertTrue(hv["ok"], f"{label}: {hv['errors']}")
                self.assertEqual(hv["host_count"], 10, label)
                self.assertEqual(hv["hook_integrated_count"], 8, label)
                self.assertEqual(hv["bot_paste_count"], 2, label)
                hosts_by_id = {h["id"]: h for h in hv["hosts"]}
                self.assertIn("grok-bot", hosts_by_id)
                self.assertIn("openbot", hosts_by_id)
                self.assertTrue(all(h["ok"] for h in hv["hosts"]), hv["hosts"])
                self.assertEqual(hv["errors"], [], label)
                self.assertEqual(hv["repo_l1_budget"]["errors"], [], label)

            self.assertEqual(m1["export_sha256"], m2["export_sha256"])
            b1 = {b["bundle"]: b for b in m1["bundles"]}
            b2 = {b["bundle"]: b for b in m2["bundles"]}
            self.assertEqual(set(b1.keys()), set(b2.keys()))
            for bname in sorted(b1):
                self.assertEqual(b1[bname]["sha256"], b2[bname]["sha256"], bname)
                self.assertEqual(b1[bname]["zip_sha256"], b2[bname]["zip_sha256"], bname)
                z1 = d1 / f"{bname}.zip"
                z2 = d2 / f"{bname}.zip"
                self.assertTrue(z1.is_file() and z2.is_file(), bname)
                self.assertEqual(_sha256_file(z1), b1[bname]["zip_sha256"], bname)
                self.assertEqual(_sha256_file(z2), b2[bname]["zip_sha256"], bname)
                self.assertEqual(_sha256_file(z1), _sha256_file(z2), bname)

    def test_stage_gates_and_schema_contract_e2e(self) -> None:
        cp = subprocess.run(
            [sys.executable, str(PACK_CHECK), "--verify-stage-gates", "--json"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
        rep = json.loads(cp.stdout)
        self.assertTrue(rep["ok"], rep["errors"])
        self.assertEqual(rep["errors"], [])
        for req_stage in ("ingest", "aroll", "captions", "matte", "compose", "packaging", "render"):
            self.assertIn(req_stage, rep["stages_checked"])

    def test_episode_pack_fail_closed_every_stage_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "incomplete_pack"
            empty.mkdir()
            for stage in ("ingest", "pre-render", "qa", "pre-delivery", "publish", "all"):
                cp = subprocess.run(
                    [sys.executable, str(PACK_CHECK), "--pack-dir", str(empty), "--stage", stage, "--json"],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertNotEqual(cp.returncode, 0, f"expected fail-closed exit for stage={stage}: {cp.stdout}")
                rep = json.loads(cp.stdout)
                self.assertFalse(rep["ok"], stage)
                self.assertTrue(rep["fails"], stage)

            # Premature publish=true without publish_approved_by_owner=true fails closed at ingest
            premature = Path(td) / "premature_pack"
            _create_complete_episode_pack(premature)
            (premature / "data" / "publish_manifest.json").write_text(
                json.dumps({"video_id": "ep132", "publish": True}),
                encoding="utf-8",
            )
            cp_ing = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(premature), "--stage", "ingest", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(cp_ing.returncode, 0, cp_ing.stdout)
            self.assertTrue(any("publish_without_yes" in f for f in json.loads(cp_ing.stdout)["fails"]))

            # Unauthorized publish=true without publish_approved_by_owner=true fails closed at publish
            cp_pub = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(premature), "--stage", "publish", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(cp_pub.returncode, 0, cp_pub.stdout)
            self.assertTrue(any("publish_without_yes" in f for f in json.loads(cp_pub.stdout)["fails"]))

            # Missing retro.yaml fails closed at publish
            no_retro = Path(td) / "no_retro_pack"
            _create_complete_episode_pack(no_retro)
            (no_retro / "retro.yaml").unlink()
            cp_nr = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(no_retro), "--stage", "publish", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(cp_nr.returncode, 0, cp_nr.stdout)
            self.assertTrue(any("retro.yaml" in f for f in json.loads(cp_nr.stdout)["fails"]))

    def test_episode_pack_complete_valid_all_stages_e2e(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "valid_pack"
            _create_complete_episode_pack(pack)
            cp = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(pack), "--stage", "all", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(cp.returncode, 0, cp.stdout + cp.stderr)
            rep = json.loads(cp.stdout)
            self.assertTrue(rep["ok"], rep["fails"])
            self.assertEqual(rep["fails"], [])
            for stage in ("ingest", "pre-render", "qa", "pre-delivery", "publish"):
                self.assertTrue(rep["stage_results"][stage]["ok"], (stage, rep["stage_results"][stage]))
            self.assertTrue(rep["stage_gates_contract"]["ok"], rep["stage_gates_contract"]["errors"])

    def test_episode_pack_r1_adversarial_regressions_e2e(self) -> None:
        import importlib.util
        import math
        import shutil

        spec = importlib.util.spec_from_file_location("pack_check_r1", PACK_CHECK)
        assert spec and spec.loader
        pc_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(pc_mod)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)

            # 1. Contradictory publish_gate_report.json payloads fail closed
            for bad_payload in (
                {"ok": False, "status": "pass"},
                {"ok": True, "status": "fail"},
                {"ok": True, "passed": False},
                {"ok": "true"},
                {"ok": True, "status": "pass", "skipped": True},
                {"ok": True, "status": "pass", "note": "used preflight-skip mode"},
            ):
                p = root / "contra_pack"
                if p.exists():
                    shutil.rmtree(p)
                _create_complete_episode_pack(p)
                (p / "publish_gate_report.json").write_text(json.dumps(bad_payload), encoding="utf-8")
                cp = subprocess.run(
                    [sys.executable, str(PACK_CHECK), "--pack-dir", str(p), "--stage", "publish", "--json"],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertNotEqual(cp.returncode, 0, f"expected fail for {bad_payload}: {cp.stdout}")
                self.assertFalse(json.loads(cp.stdout)["ok"], bad_payload)

            # 2. Clean {"tainted": false} must NOT false-positive
            clean_p = root / "clean_tainted_false"
            _create_complete_episode_pack(clean_p)
            (clean_p / "publish_gate_report.json").write_text(
                json.dumps({"ok": True, "status": "pass", "tainted": False, "skipped": False}),
                encoding="utf-8",
            )
            cp_clean = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(clean_p), "--stage", "publish", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(cp_clean.returncode, 0, cp_clean.stdout + cp_clean.stderr)

            # 3. Hyphenated *.preflight-skip.json marker file fails closed (including run-root layout)
            marker_p = root / "run_root" / "pack"
            _create_complete_episode_pack(marker_p)
            (marker_p / "ep132.preflight-skip.json").write_text("{}", encoding="utf-8")
            cp_m1 = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(marker_p), "--stage", "publish", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(cp_m1.returncode, 0, cp_m1.stdout)
            self.assertTrue(any("preflight-skip" in f for f in json.loads(cp_m1.stdout)["fails"]))
            (marker_p / "ep132.preflight-skip.json").unlink()

            (marker_p.parent / "output").mkdir(parents=True, exist_ok=True)
            (marker_p.parent / "output" / "ep132.tainted.json").write_text("{}", encoding="utf-8")
            cp_m2 = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(marker_p), "--stage", "publish", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(cp_m2.returncode, 0, cp_m2.stdout)
            self.assertTrue(any("tainted" in f for f in json.loads(cp_m2.stdout)["fails"]))

            # 4. Non-bool publish: "true" in plan/plan.yaml fails closed across ALL stages
            nb_p = root / "nonbool_publish"
            _create_complete_episode_pack(nb_p)
            plan = yaml.safe_load((nb_p / "plan" / "plan.yaml").read_text(encoding="utf-8"))
            plan["publish"] = "true"
            (nb_p / "plan" / "plan.yaml").write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
            for stage in ("ingest", "pre-render", "qa", "pre-delivery", "publish", "all"):
                cp_nb = subprocess.run(
                    [sys.executable, str(PACK_CHECK), "--pack-dir", str(nb_p), "--stage", stage, "--json"],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertNotEqual(cp_nb.returncode, 0, f"stage={stage}: {cp_nb.stdout}")
                rep_nb = json.loads(cp_nb.stdout)
                self.assertTrue(any("publish_without_yes" in f for f in rep_nb["fails"]), (stage, rep_nb))

            # 5. Missing plan/plan.yaml sets stage_results["pre-render"]["ok"] == False
            no_plan = root / "no_plan"
            _create_complete_episode_pack(no_plan)
            (no_plan / "plan" / "plan.yaml").unlink()
            for stage in ("pre-render", "all"):
                cp_np = subprocess.run(
                    [sys.executable, str(PACK_CHECK), "--pack-dir", str(no_plan), "--stage", stage, "--json"],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertNotEqual(cp_np.returncode, 0, cp_np.stdout)
                rep_np = json.loads(cp_np.stdout)
                self.assertFalse(rep_np["stage_results"]["pre-render"]["ok"], (stage, rep_np["stage_results"]))

            # 6. _measure_speech_end_s rejects bool, NaN, Inf, and negative values
            bad_words = root / "bad_words"
            bad_words.mkdir()
            self.assertIsNone(pc_mod._measure_speech_end_s(bad_words, explicit_s=float("nan")))
            self.assertIsNone(pc_mod._measure_speech_end_s(bad_words, explicit_s=float("inf")))
            self.assertIsNone(pc_mod._measure_speech_end_s(bad_words, explicit_s=-1.0))
            self.assertIsNone(pc_mod._measure_speech_end_s(bad_words, explicit_s=True))  # type: ignore[arg-type]
            for bad_end in (True, -2.5, "NaN", "Infinity"):
                if isinstance(bad_end, str):
                    (bad_words / "words.json").write_text(
                        f'{{"words": [{{"word": "a", "end": {bad_end}}}]}}',
                        encoding="utf-8",
                    )
                else:
                    (bad_words / "words.json").write_text(
                        json.dumps({"words": [{"word": "a", "end": bad_end}]}),
                        encoding="utf-8",
                    )
                got = pc_mod._measure_speech_end_s(bad_words)
                self.assertIsNone(got, f"expected None for end={bad_end!r}, got {got!r}")
            self.assertTrue(math.isfinite(pc_mod._measure_speech_end_s(bad_words, explicit_s=3.5) or 0.0))

            # 7. validate_stage_gates_contract rejects dup IDs, short fix_hint, bad cost_s, and skill: traversal
            fake_repo = root / "fake_sg_repo"
            (fake_repo / "shared/schemas").mkdir(parents=True)
            (fake_repo / "shared/stage-gates").mkdir(parents=True)
            (fake_repo / "skills/episode-pack-contract").mkdir(parents=True)
            shutil.copy2(
                REPO_ROOT / "shared/schemas/episode_pack_contract.v1.schema.json",
                fake_repo / "shared/schemas/episode_pack_contract.v1.schema.json",
            )
            shutil.copy2(
                REPO_ROOT / "skills/episode-pack-contract/required-inputs.yaml",
                fake_repo / "skills/episode-pack-contract/required-inputs.yaml",
            )
            sg = json.loads((REPO_ROOT / "shared/stage-gates/vertical-short.stage-gates.json").read_text(encoding="utf-8"))
            # Duplicate stage id
            sg["stages"].append(dict(sg["stages"][0]))
            # Mutate first gate: short fix_hint + non-finite cost_s + skill traversal
            g0 = dict(sg["stages"][0]["gates"][0])
            g0["fix_hint"] = "short"
            g0["cost_s"] = "bad"
            g0["check"] = {"command": "python3 skill:source-ingest/../../outside.py"}
            sg["stages"][0]["gates"] = [g0, dict(sg["stages"][0]["gates"][0])]
            (fake_repo / "shared/stage-gates/vertical-short.stage-gates.json").write_text(
                json.dumps(sg), encoding="utf-8"
            )
            sg_rep = pc_mod.validate_stage_gates_contract(fake_repo)
            self.assertFalse(sg_rep["ok"])
            joined = "\n".join(sg_rep["errors"])
            self.assertIn("duplicate stage id", joined)
            self.assertIn("duplicate gate id", joined)
            self.assertIn("at least 10 characters", joined)
            self.assertIn("invalid cost_s", joined)
            self.assertIn("unsafe skill script path", joined)

            # 8. Unhashable gate["covers"] element fails closed without TypeError
            g_cov = dict(sg["stages"][0]["gates"][0])
            g_cov["covers"] = [{"risk": "bad-source"}, "bad-source"]
            sg["stages"][0]["gates"] = [g_cov]
            (fake_repo / "shared/stage-gates/vertical-short.stage-gates.json").write_text(
                json.dumps(sg), encoding="utf-8"
            )
            sg_cov_rep = pc_mod.validate_stage_gates_contract(fake_repo)
            self.assertFalse(sg_cov_rep["ok"])
            self.assertTrue(
                any("covers entry must be a non-empty string" in e for e in sg_cov_rep["errors"]),
                sg_cov_rep["errors"],
            )

            # 9. Case-insensitive taint marker scan catches UPPERCASE & non-deliverable files
            ci_marker_p = root / "case_taint_pack"
            _create_complete_episode_pack(ci_marker_p)
            (ci_marker_p / "EP132.PREFLIGHT-SKIP.JSON").write_text("{}", encoding="utf-8")
            cp_ci1 = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(ci_marker_p), "--stage", "publish", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(cp_ci1.returncode, 0, cp_ci1.stdout)
            self.assertTrue(any("EP132.PREFLIGHT-SKIP.JSON" in f for f in json.loads(cp_ci1.stdout)["fails"]))
            (ci_marker_p / "EP132.PREFLIGHT-SKIP.JSON").unlink()

            (ci_marker_p / "ep132.NON-DELIVERABLE.txt").write_text("draft", encoding="utf-8")
            cp_ci2 = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(ci_marker_p), "--stage", "publish", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(cp_ci2.returncode, 0, cp_ci2.stdout)
            self.assertTrue(any("ep132.NON-DELIVERABLE.txt" in f for f in json.loads(cp_ci2.stdout)["fails"]))

            # 10. plan.yaml publish section dict ({} / draft) allowed; live/enabled without approval fails closed
            sec_p = root / "plan_publish_section_pack"
            _create_complete_episode_pack(sec_p)
            sec_plan = yaml.safe_load((sec_p / "plan/plan.yaml").read_text(encoding="utf-8"))
            sec_plan["publish"] = {"status": "draft", "owner_approval_quote": None}
            (sec_p / "plan/plan.yaml").write_text(yaml.safe_dump(sec_plan, sort_keys=False), encoding="utf-8")
            cp_sec_ok = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(sec_p), "--stage", "all", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(cp_sec_ok.returncode, 0, cp_sec_ok.stdout + cp_sec_ok.stderr)

            sec_plan["publish"] = {"status": "published", "owner_approval_quote": None}
            (sec_p / "plan/plan.yaml").write_text(yaml.safe_dump(sec_plan, sort_keys=False), encoding="utf-8")
            cp_sec_bad = subprocess.run(
                [sys.executable, str(PACK_CHECK), "--pack-dir", str(sec_p), "--stage", "pre-delivery", "--json"],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertNotEqual(cp_sec_bad.returncode, 0, cp_sec_bad.stdout)
            self.assertTrue(
                any("publish_without_yes" in f for f in json.loads(cp_sec_bad.stdout)["fails"]),
                cp_sec_bad.stdout,
            )

            # Scheduled status without approval & explicit publish_approved_by_owner=false veto
            for bad_pub in (
                {"status": "scheduled", "owner_approval_quote": None},
                {"status": True},
                {"status": "published", "publish_approved_by_owner": False, "owner_approval_quote": "old quote"},
            ):
                sec_plan["publish"] = bad_pub
                (sec_p / "plan/plan.yaml").write_text(yaml.safe_dump(sec_plan, sort_keys=False), encoding="utf-8")
                cp_bad = subprocess.run(
                    [sys.executable, str(PACK_CHECK), "--pack-dir", str(sec_p), "--stage", "pre-delivery", "--json"],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    text=True,
                    timeout=60,
                )
                self.assertNotEqual(cp_bad.returncode, 0, f"expected fail for {bad_pub}: {cp_bad.stdout}")
                self.assertTrue(
                    any("publish_without_yes" in f for f in json.loads(cp_bad.stdout)["fails"]),
                    cp_bad.stdout,
                )


if __name__ == "__main__":
    unittest.main()
