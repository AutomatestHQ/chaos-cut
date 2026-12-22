#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for SPDX commercial license firewall, 4-pass <=4.8 GB Digital Twin, 6x6 Cinema compiler & 12-stage relight."""

from __future__ import annotations

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import restore_and_relight_presenter as relight  # noqa: E402
import rog_digital_twin_runner as twin  # noqa: E402


class TestRogDigitalTwin(unittest.TestCase):
    def test_spdx_catalog_has_24_approved_and_31_blocked_models(self) -> None:
        self.assertEqual(len(twin.APPROVED_MODELS), 24)
        self.assertEqual(len(twin.BLOCKED_MODELS), 31)
        code, rep = twin.audit_model_list()
        self.assertEqual(code, 0)
        self.assertTrue(rep["commercialSafe"])
        self.assertEqual(rep["approvedCount"], 24)

        code_new, rep_new = twin.audit_model_list(
            ["nara-wpe", "mossformer2-se-48k", "rhubarb-lip-sync", "libplacebo-cas", "libplacebo-ewa-lanczos", "ewa_lanczos4sharpest"]
        )
        self.assertEqual(code_new, 0)
        self.assertTrue(rep_new["commercialSafe"])

        for trap in (
            "wav2lip",
            "v-express",
            "insightface",
            "codeformer",
            "gfpgan",
            "rmbg-2.0",
            "rvm",
            "ultralytics-yolo",
            "sadtalker",
            "voicefixer",
            "facebook-denoiser",
            "uvr-deecho-dereverb",
            "mdx-net",
            "realesrgan-x4v3",
            "realesr-general-x4v3",
            "realesrgan-x4plus-anime-6b",
            "anime_6b",
            "realesrgan_x4plus_anime_6b",
            "real-esrgan",
        ):
            b_code, b_rep = twin.audit_model_list([trap])
            self.assertEqual(b_code, 2, f"Expected {trap} to be blocked")
            self.assertFalse(b_rep["commercialSafe"])

    def test_allow_noncommercial_flag_is_hard_rejected(self) -> None:
        self.assertEqual(twin.main(["--allow-noncommercial", "audit-licenses"]), 2)

    def test_bake_plates_and_4pass_run_twin_stay_within_4_8_gb_vram(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            b_code, b_plan = twin.build_bake_plates_plan(tpath / "raw", tpath / "baked", aspect="16:9", dry_run=True)
            self.assertEqual(b_code, 0)
            self.assertEqual((b_plan["width"], b_plan["height"]), (1920, 1080))
            self.assertLessEqual(b_plan["estimatedPeakStageVramGb"], 4.8)

            for mode in ("musetalk", "ditto"):
                r_code, r_plan = twin.build_run_twin_plan(
                    mode=mode,
                    source=tpath / "plate.mp4",
                    script_text_or_wav="Welcome to Automatest studio.",
                    voice_ref=tpath / "voice.wav",
                    out_mp4=tpath / f"out_{mode}.mp4",
                    tts_engine="qwen3-tts",
                    detector="mediapipe",
                    dry_run=True,
                    owner_override=(mode == "musetalk"),   # MuseTalk is not live without the owner's explicit yes
                )
                self.assertEqual(r_code, 0)
                self.assertEqual(len(r_plan["passes"]), 4)
                self.assertLessEqual(r_plan["estimatedPeakStageVramGb"], 4.8)
                self.assertFalse(r_plan["passes"][2]["faceEnhanceUsed"])

            bad_code, _ = twin.build_run_twin_plan(
                mode="ditto",
                source=tpath / "p.png",
                script_text_or_wav="Hi",
                voice_ref=tpath / "v.wav",
                out_mp4=tpath / "bad.mp4",
                detector="insightface",
                dry_run=True,
            )
            self.assertEqual(bad_code, 2)

    def test_6x6_cinema_studio_compiler_and_active_pill_captions(self) -> None:
        self.assertEqual(len(twin.CINEMA_CAMERAS), 6)
        self.assertEqual(len(twin.CINEMA_LENSES), 6)
        sd_res = twin.compile_cinema_prompt("Clean fiber-optic test lab", engine="sd-cpp", aspect="9:16")
        self.assertEqual(sd_res["matrixDimensions"], "6x6")
        self.assertIn("--vae-on-cpu", sd_res["localCliCommand"])

        wan_res = twin.compile_cinema_prompt("Clean fiber-optic test lab", engine="wan2.1-1.3b", aspect="16:9")
        self.assertIn("--offload_model True", wan_res["localCliCommand"])
        self.assertIn("832*480", wan_res["localCliCommand"])

        ar_words = [
            {"word": "أهلًا", "start": 0.0, "end": 0.35},
            {"word": "بيكم", "start": 0.35, "end": 0.70},
            {"word": "في", "start": 0.70, "end": 0.90},
            {"word": "OMG", "start": 0.90, "end": 1.30},
        ]
        caps = twin.emit_active_pill_captions(ar_words, fps=30, words_per_pill=2, highlight_hex="#FFD54F")
        self.assertEqual(caps["pillCount"], 2)
        self.assertEqual(caps["pills"][0]["direction"], "rtl")
        self.assertIn("WEBVTT", caps["webvtt"])

    def test_12stage_restoration_planner_stays_under_4_8_gb(self) -> None:
        plan = relight.build_12stage_restoration_plan(Path("in.mp4"), Path("out.mp4"), accent_hex="#0060A8", width=1920, height=1080)
        self.assertEqual(plan["stageCount"], 12)
        self.assertEqual(plan["glassesSpecularKneeLuma"], 0.78)
        self.assertLessEqual(plan["estimatedPeakStageVramGb"], 4.8)


    def test_bake_plates_excludes_musetalk_by_default_and_writes_plan_when_not_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            raw_dir = tpath / "raw"
            out_dir = tpath / "baked"
            raw_dir.mkdir()
            _, def_plan = twin.build_bake_plates_plan(raw_dir, out_dir, aspect="16:9", plates=["neutral-front"], dry_run=True)
            self.assertFalse(def_plan["musetalkLatentsIncluded"])
            self.assertEqual(def_plan["musetalkStatus"], "excluded-by-owner-quality-verdict")
            self.assertEqual(def_plan["estimatedPeakStageVramGb"], 4.35)
            cmds = def_plan["plates"][0]["commands"]
            self.assertEqual(len(cmds), 1)
            self.assertNotIn("musetalk", cmds[0])

            rc_no, no_plan = twin.build_bake_plates_plan(
                raw_dir, out_dir, aspect="16:9", plates=["neutral-front"], dry_run=True, include_musetalk_latents=True
            )
            self.assertEqual(rc_no, 2); self.assertIn("not live", no_plan["error"])   # MuseTalk latents need the owner's override
            _, opt_plan = twin.build_bake_plates_plan(
                raw_dir, out_dir, aspect="16:9", plates=["neutral-front"], dry_run=True, include_musetalk_latents=True, owner_override=True
            )
            self.assertTrue(opt_plan["musetalkLatentsIncluded"])
            self.assertEqual(opt_plan["estimatedPeakStageVramGb"], 4.45)
            self.assertEqual(len(opt_plan["plates"][0]["commands"]), 2)
            self.assertIn("musetalk.scripts.realtime_inference", opt_plan["plates"][0]["commands"][1])

            rc, real_plan = twin.build_bake_plates_plan(
                raw_dir, out_dir, aspect="16:9", plates=["neutral-front"], dry_run=False
            )
            self.assertEqual(rc, 0)
            self.assertFalse(real_plan["dryRun"])
            written = Path(real_plan["plates"][0]["plan12StagePath"])
            self.assertTrue(written.is_file())
            parsed = json.loads(written.read_text(encoding="utf-8"))
            self.assertEqual(parsed["stageCount"], 12)

    def test_run_twin_flags_musetalk_with_owner_quality_notice(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            _, mt = twin.build_run_twin_plan(
                mode="musetalk",
                source=tpath / "plate.mp4",
                script_text_or_wav="Hi",
                voice_ref=tpath / "v.wav",
                out_mp4=tpath / "mt.mp4",
                dry_run=True,
                owner_override=True,
            )
            self.assertEqual(mt.get("ownerQualityStatus"), "REJECTED_DEFAULT_USE_ANIME_OR_DITTO")
            _, dt = twin.build_run_twin_plan(
                mode="ditto",
                source=tpath / "plate.mp4",
                script_text_or_wav="Hi",
                voice_ref=tpath / "v.wav",
                out_mp4=tpath / "dt.mp4",
                dry_run=True,
            )
            self.assertNotIn("ownerQualityStatus", dt)

    def test_cinema_prompt_pill_validation_argv_commands_and_cli_errors(self) -> None:
        with self.assertRaises(ValueError):
            twin.compile_cinema_prompt("Studio host", aspect="4:3")
        with self.assertRaises(ValueError):
            twin.compile_cinema_prompt("Studio host", focal_mm=0)

        with self.assertRaises(ValueError):
            twin.emit_active_pill_captions([{"word": "ok", "start": 1.0, "end": 0.5}])
        with self.assertRaises(ValueError):
            twin.emit_active_pill_captions(
                [
                    {"word": "second", "start": 1.0, "end": 1.4},
                    {"word": "first", "start": 0.5, "end": 0.9},
                ]
            )
        mono = twin.emit_active_pill_captions(
            [
                {"word": "one", "start": 0.0, "end": 0.5},
                {"word": "two", "start": 0.4, "end": 0.9},
            ],
            fps=30,
            words_per_pill=1,
        )
        self.assertLessEqual(mono["pills"][0]["endFrame"], mono["pills"][1]["startFrame"])

        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            _, plan = twin.build_bake_plates_plan(tpath / "raw", tpath / "baked", dry_run=True)
            self.assertTrue(plan["plates"][0]["argvCommands"])
            self.assertNotIn("shell=True", (REPO_ROOT / "shared/scripts/rog_digital_twin_runner.py").read_text(encoding="utf-8"))

        out_buf = io.StringIO()
        with contextlib.redirect_stdout(out_buf):
            with self.assertRaises(SystemExit) as cm:
                twin.main(["--version"])
        self.assertEqual(cm.exception.code, 0)

        err_buf = io.StringIO()
        with contextlib.redirect_stderr(err_buf):
            rc = twin.main(["compile-cinema-prompt", "--subject", "Host", "--focal-mm", "0"])
        self.assertEqual(rc, 2)
        parsed = json.loads(err_buf.getvalue())
        self.assertFalse(parsed["ok"])
        self.assertEqual(parsed["errorType"], "ValueError")


if __name__ == "__main__":
    unittest.main()
