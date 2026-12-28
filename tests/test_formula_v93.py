# SPDX-License-Identifier: Apache-2.0
"""Unit tests for Formula v9.3 modules (cloud_vm_omg_producer, build_untainted_subagent_prompt, formula_v93_qa_checks)."""
from __future__ import annotations

from contextlib import redirect_stdout
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel: str):
    path = ROOT / rel
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


hs = _load("house_standards_f93", "shared/scripts/house_standards.py")
producer = _load("cloud_vm_omg_producer_f93", "shared/scripts/cloud_vm_omg_producer.py")
prompt_mod = _load("build_untainted_subagent_prompt_f93", "shared/scripts/build_untainted_subagent_prompt.py")
qa_mod = _load("formula_v93_qa_checks_f93", "skills/video-qa-gate/scripts/formula_v93_qa_checks.py")


class TestFormulaV93HouseStandards(unittest.TestCase):
    def test_house_standards_schema_locks(self) -> None:
        self.assertIs(hs.get("loudness.alimiter_auto_level"), False)
        self.assertAlmostEqual(hs.get("loudness.alimiter_limit_linear_2dbtp"), 0.794328, places=6)
        self.assertEqual(hs.get("loudness.alimiter_attack_ms"), 5)
        self.assertEqual(hs.get("loudness.alimiter_release_ms"), 50)
        self.assertEqual(hs.get("loudness.alimiter_latency"), 1)
        self.assertAlmostEqual(hs.get("loudness.master_lufs_tol_strict"), 0.15, places=4)
        self.assertEqual(hs.get("delivery.drive_rpc_max_bytes"), 7130316)
        self.assertAlmostEqual(hs.get("delivery.drive_rpc_target_mb"), 6.8, places=2)
        self.assertEqual(hs.get("delivery.drive_rpc_audio_mode"), "copy")
        self.assertIs(hs.get("end_card.show_series_subtitle"), False)
        self.assertEqual(hs.get("end_card.banned_subtitles"), ["\u0642\u0635\u0629 \u0644\u0639\u0628\u0629"])
        self.assertEqual(hs.get("cpu_failover_hd.workers"), 2)
        self.assertEqual(hs.get("cpu_failover_hd.chunk_warmup_frames"), 12)
        self.assertEqual(hs.get("cpu_failover_hd.lut_bins"), 4096)
        self.assertEqual(hs.get("cpu_failover_hd.face_y_mean_range"), [78, 92])
        self.assertEqual(hs.get("cpu_failover_hd.rim_yellow_mean_max"), 2.0)


class TestCloudVmOmgProducer(unittest.TestCase):
    def test_preclean_protocol_traversal_and_alimiter_level0_lock(self) -> None:
        cmd = producer.build_preclean_command("raw.mp4", "preclean.mkv")
        self.assertIn("deblock=filter=weak:block=4,scale=1080:1920:flags=lanczos,hqdn3d=1.4:8.0:2.2:9.5,fps=30,setsar=1", cmd)
        # P0-3: reject option flags, protocols, comma protocols, whitespace, and '..' traversal
        for bad_path in (
            "-evil.mp4",
            " -evil.mp4",
            "leading.mp4 ",
            "http://example.com/a.mp4",
            "file:///etc/passwd",
            "concat:a.mp4|b.mp4",
            "subfile,start,0:a.mp4",
            "../escape.mp4",
            "dir/../escape.mp4",
        ):
            with self.assertRaises(ValueError, msg=bad_path):
                producer.build_preclean_command(bad_path, "preclean.mkv")

        af = producer.compute_alimiter_filter(2.5, auto_level=False)
        self.assertIn("aresample=192000", af)
        self.assertIn("alimiter=limit=0.794328:level=0:attack=5:release=50:latency=1", af)
        with self.assertRaises(ValueError):
            producer.compute_alimiter_filter(2.5, auto_level=True)
        for bad in (math.nan, math.inf, True, 40.0):
            with self.assertRaises(ValueError):
                producer.compute_alimiter_filter(bad)  # type: ignore[arg-type]

    def test_stage3_audio_plan_and_dual_delivery_distinct_paths(self) -> None:
        plan = producer.build_stage3_audio_plan(
            "raw.mp4", "voice.wav", "bgm.wav", "bgm_pocket.wav", "mix.mp4", "master.mp4", gain_db=1.25
        )
        self.assertIn("--studio-dereverb", plan["voice_isolate_cmd"])
        self.assertIn("--check-studio", plan["voice_qa_cmd"])
        self.assertIn("dynamic_vocal_pocket.py", " ".join(plan["bgm_pocket_cmd"]))
        self.assertIn("level=0", plan["master_filter"])
        self.assertIs(plan["targets"]["alimiter_auto_level"], False)

        # P1-5: distinct normalized paths enforced for Stage 3 and Dual Delivery
        with self.assertRaises(ValueError):
            producer.build_stage3_audio_plan(
                "raw.mp4", "./raw.mp4", "bgm.wav", "bgm_pocket.wav", "mix.mp4", "master.mp4"
            )
        with self.assertRaises(ValueError):
            producer.build_stage3_audio_plan(
                "raw.mp4", "voice.wav", "bgm.wav", "bgm_pocket.wav", "mix.mp4", "./mix.mp4"
            )

        deliv = producer.build_dual_delivery_commands("master.mp4", "studio_master.mp4", "drive_rpc.mp4")
        self.assertEqual(deliv["drive_rpc_max_bytes"], 7130316)
        self.assertEqual(deliv["drive_rpc_audio_mode"], "copy")
        self.assertIn("17", deliv["studio_master_cmd"])
        self.assertIn("copy", deliv["drive_rpc_cmd"])
        with self.assertRaises(ValueError):
            producer.build_dual_delivery_commands("master.mp4", "out.mp4", "./out.mp4")

        # P1-2: symlink resolving to same target path rejected by _norm_path_key (realpath)
        with tempfile.TemporaryDirectory() as td:
            real_f = Path(td) / "real.mp4"
            real_f.write_bytes(b"x")
            link_f = Path(td) / "alias.mp4"
            link_f.symlink_to(real_f)
            with self.assertRaises(ValueError):
                producer.build_preclean_command(real_f, link_f)
            with self.assertRaises(ValueError):
                producer.build_dual_delivery_commands(real_f, link_f, Path(td) / "rpc.mp4")

    def test_chunk_workers_luts_and_4zone_frame_math_with_active_cas(self) -> None:
        chunks = producer.plan_chunk_workers(100)
        self.assertEqual(len(chunks), 2)
        self.assertEqual(chunks[0]["read_start"], 0)
        self.assertEqual(chunks[0]["emit_end"], 50)
        self.assertEqual(chunks[1]["read_start"], 38)
        self.assertEqual(chunks[1]["warmup_count"], 12)
        self.assertEqual(chunks[1]["emit_end"], 100)
        with self.assertRaises(ValueError):
            producer.plan_chunk_workers(True)  # type: ignore[arg-type]

        s2l, l2s = producer.build_srgb_luts()
        self.assertEqual(len(s2l), 4096)
        self.assertEqual(len(l2s), 4096)
        mid_lin = s2l[2048]
        roundtrip = l2s[int(round(float(mid_lin) * 4095))]
        self.assertAlmostEqual(float(roundtrip), 0.5, delta=0.003)

        # Synthetic presenter plate with an interior foreground step edge and background pattern
        bgr = np.zeros((64, 64, 3), dtype=np.uint8)
        bgr[:, :] = (65, 72, 78)
        # Background checkerboard (alpha==0) must stay untouched by CAS
        bgr[0:8, 0:8] = (40, 40, 40)
        bgr[0:8, 8:16] = (140, 140, 140)
        # Foreground high-contrast step inside face detail ROI so CAS actually alters pixels
        bgr[22:30, 20:28] = (50, 55, 60)
        bgr[22:30, 28:36] = (130, 135, 140)
        # Yellow wall bleed on edge band
        bgr[8:12, 8:56] = (40, 180, 200)
        # Dark eyeglass temple inside eye-bridge ROI
        bgr[24:28, 16:20] = (20, 22, 24)
        alpha = np.zeros((64, 64), dtype=np.float32)
        alpha[12:56, 12:52] = 1.0
        alpha[8:12, 8:56] = 0.45
        alpha[24:28, 16:20] = 0.25

        res = producer.apply_formula_v93_frame_math(
            bgr, alpha, prev_alpha_f32=alpha * 0.9, face_box=(16, 14, 32, 32)
        )
        # P1-6: Compare against zero-CAS config to prove CAS actively sharpens foreground while 0.0 on bg
        zero_cas_cfg = dict(hs.get("cpu_failover_hd"))
        zero_cas_cfg["cas_strengths"] = {"detail": 0.0, "torso": 0.0, "skin": 0.0}
        res_nocas = producer.apply_formula_v93_frame_math(
            bgr, alpha, prev_alpha_f32=alpha * 0.9, face_box=(16, 14, 32, 32), cfg=zero_cas_cfg
        )
        self.assertTrue(np.array_equal(res["bgr_u8"][0:8, 0:16], res_nocas["bgr_u8"][0:8, 0:16]))
        self.assertFalse(np.array_equal(res["bgr_u8"][22:30, 24:32], res_nocas["bgr_u8"][22:30, 24:32]))

        # Dark eyeglass temple guard boosted alpha inside eye-bridge ROI
        self.assertGreater(float(res["alpha_f32"][26, 18]), 0.65)
        self.assertEqual(res["cas_weights"]["bg"], 0.0)

        # P1-6: invalid array & config parameters rejected
        with self.assertRaises(ValueError):
            producer.apply_formula_v93_frame_math(np.zeros((0, 0, 3), dtype=np.uint8), np.zeros((0, 0), dtype=np.float32))
        bad_cfg = dict(hs.get("cpu_failover_hd"))
        bad_cfg["glare_knee_lin"] = 1.0
        with self.assertRaises(ValueError):
            producer.apply_formula_v93_frame_math(bgr, alpha, cfg=bad_cfg)
        bad_wb = dict(hs.get("cpu_failover_hd"))
        bad_wb["wb_gains_bgr"] = [1.0, -0.5, 1.0]
        with self.assertRaises(ValueError):
            producer.apply_formula_v93_frame_math(bgr, alpha, cfg=bad_wb)
        # P1-2: non-ndarray prev_alpha_f32 raises ValueError (not AttributeError)
        with self.assertRaises(ValueError):
            producer.apply_formula_v93_frame_math(bgr, alpha, prev_alpha_f32=[[0.5]])  # type: ignore[arg-type]

    def test_cleanup_raw_after_preclean_safety_and_hardlinks(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            raw = root / "raw.mp4"
            pre = root / "preclean.mkv"
            raw.write_bytes(b"rawbytes")
            pre.write_bytes(b"precleanbytes")

            # Disabled by default (str paths accepted per P2-2)
            r0 = producer.cleanup_raw_after_preclean(str(raw), str(pre), enabled=False, allowed_root=str(root))
            self.assertFalse(r0["deleted"])
            self.assertTrue(raw.is_file())

            # Symlink raw refused
            sym = root / "raw_link.mp4"
            sym.symlink_to(raw)
            with self.assertRaises(ValueError):
                producer.cleanup_raw_after_preclean(sym, pre, enabled=True, allowed_root=root)

            # P2-2: preclean escaping allowed_root refused
            sub = root / "sub"
            sub.mkdir()
            sub_raw = sub / "raw.mp4"
            sub_raw.write_bytes(b"subraw")
            with self.assertRaises(ValueError):
                producer.cleanup_raw_after_preclean(sub_raw, pre, enabled=True, allowed_root=sub)

            # P2-2: hardlink sharing same inode refused
            hard = root / "raw_hardlink.mkv"
            os.link(raw, hard)
            with self.assertRaises(ValueError):
                producer.cleanup_raw_after_preclean(raw, hard, enabled=True, allowed_root=root)
            hard.unlink()

            # Empty preclean refused
            empty_pre = root / "empty.mkv"
            empty_pre.write_bytes(b"")
            with self.assertRaises(ValueError):
                producer.cleanup_raw_after_preclean(raw, empty_pre, enabled=True, allowed_root=root)

            # Valid verified dir_fd unlink succeeds
            r1 = producer.cleanup_raw_after_preclean(raw, pre, enabled=True, allowed_root=root)
            self.assertTrue(r1["deleted"])
            self.assertFalse(raw.exists())


class TestUntaintedSubagentPrompt(unittest.TestCase):
    def test_compile_prompt_firewall_sanitization_and_multiline_transcript(self) -> None:
        spec = prompt_mod.compile_untainted_subagent_prompt(
            game_title="Hollow Knight",
            episode_topic="How Team Cherry built Hallownest",
            mentioned_logos=["Hollow Knight", "Team Cherry", "hollow knight"],  # deduped (P0-4)
        )
        self.assertEqual(spec["mentioned_logos"], ["Hollow Knight", "Team Cherry"])
        p = spec["prompt"]
        for tok in (
            "ChaosCut-Agent",
            "commons.wikimedia.org/w/api.php",
            "PD-textlogo",
            "logo_dark_preview.png",
            "#090D16",
            "archive.org/advancedsearch.php",
            "2.55-2.85s",
            "-an",
            "1.30x",
            "broll_contact_sheet.jpg",
            "5x3",
            "view_file",
            "Mentioned-Only Logo Firewall",
        ):
            self.assertIn(tok, p)

        # P1-3: multiline transcript with \n, \r, \t allowed
        fw_ok = prompt_mod.audit_mentioned_only_logos(
            "Today we cover\n\tHollow Knight\r\nby Team Cherry.", ["Hollow Knight", "Team Cherry"]
        )
        self.assertTrue(fw_ok["ok"])
        with self.assertRaises(ValueError):
            prompt_mod.audit_mentioned_only_logos("Null\x00byte", ["Hollow Knight"])

        fw_bad = prompt_mod.audit_mentioned_only_logos(
            "Today we cover Hollow Knight.", ["Hollow Knight", "Nintendo Switch"]
        )
        self.assertFalse(fw_bad["ok"])
        self.assertEqual(fw_bad["unmentioned"], ["Nintendo Switch"])

        # P0-4: reject breakout chars, comma in logo, URLs, secrets, and oversize inputs
        for bad_game in (
            "Bad\nTitle",
            "Game `inject`",
            "Game [link](evil)",
            "Game # Heading",
            "https://evil.example/game",
            "ftp://evil.example/game",
            "//evil.example/path",
            "visit www.evil.example now",
            "Game ATLASCLOUD_API_KEY",
            "Game Bearer secret123",
            "Game Basic dXNlcjpwYXNz",
            "Game PRIVATE KEY leak",
            "Game sk-1234567890abcdef",
            "X" * 121,
        ):
            with self.assertRaises(ValueError, msg=bad_game):
                prompt_mod.compile_untainted_subagent_prompt(
                    game_title=bad_game, episode_topic="Topic", mentioned_logos=["Logo"]
                )
        with self.assertRaises(ValueError):
            prompt_mod.compile_untainted_subagent_prompt(
                game_title="Game", episode_topic="Topic", mentioned_logos=["LogoA, LogoB"]
            )
        with self.assertRaises(ValueError):
            prompt_mod.compile_untainted_subagent_prompt(
                game_title="Game", episode_topic="Topic", mentioned_logos=["Logo"], clip_count=True  # type: ignore[arg-type]
            )


class TestFormulaV93QaChecks(unittest.TestCase):
    def _good_metrics(self) -> dict:
        return {
            "integrated_lufs": -14.0,
            "true_peak_dbtp": -1.6,
            "crest_db": 15.28,
            "face_y_mean": 84.6,
            "rim_yellow_mean": -2.8,
            "end_card_qissat_leba_removed": True,
            "mentioned_only_firewall_pass": True,
            "rpc_mp4_bytes": 6_500_000,
            "alimiter_auto_level": False,
            "master_filter": producer.compute_alimiter_filter(1.5, auto_level=False),
        }

    def test_all_gates_pass_and_strict_lufs_uses_house_key(self) -> None:
        rep = qa_mod.evaluate_formula_v93_metrics(self._good_metrics())
        self.assertTrue(rep["ok"], rep)
        self.assertEqual(rep["failures"], [])
        self.assertEqual(rep["thresholds"]["loudness_tol_lu"], hs.get("qa_thresholds.loudness_tol_lu"))
        self.assertEqual(rep["thresholds"]["master_lufs_tol_strict"], hs.get("loudness.master_lufs_tol_strict"))

        # P2-3: -14.3 passes standard +/-1.0 tol, fails strict +/-0.15 tol
        m_drift = self._good_metrics()
        m_drift["integrated_lufs"] = -14.3
        self.assertTrue(qa_mod.evaluate_formula_v93_metrics(m_drift, strict_lufs=False)["ok"])
        rep_strict = qa_mod.evaluate_formula_v93_metrics(m_drift, strict_lufs=True)
        self.assertFalse(rep_strict["ok"])
        self.assertTrue(any("integrated_lufs_out_of_range" in f for f in rep_strict["failures"]))

    def test_each_gate_and_alimiter_filter_fails_independently(self) -> None:
        cases = [
            ("integrated_lufs", -15.2, "integrated_lufs_out_of_range"),
            ("true_peak_dbtp", -1.2, "true_peak_exceeds_ceiling"),
            ("crest_db", 10.4, "crest_db_below_min_possible_alimiter_level1"),
            ("face_y_mean", 71.0, "face_y_mean_out_of_range"),
            ("rim_yellow_mean", 3.1, "rim_yellow_mean_exceeds_max"),
            ("end_card_qissat_leba_removed", False, "end_card_banned_series_subtitle_present"),
            ("mentioned_only_firewall_pass", False, "mentioned_only_logo_firewall_failed"),
            ("rpc_mp4_bytes", 7_500_000, "rpc_mp4_bytes_invalid"),
            ("alimiter_auto_level", True, "alimiter_auto_level_enabled"),
            ("master_filter", "alimiter=limit=0.794328:attack=5:release=50", "alimiter_filter_missing_explicit_level_0"),
            ("master_filter", "alimiter=limit=0.794328:level=1:attack=5", "alimiter_filter_missing_explicit_level_0"),
            ("alimiter_filter", "volume=1.0dB", "alimiter_filter_missing_alimiter"),
        ]
        for key, bad_val, code in cases:
            m = self._good_metrics()
            m[key] = bad_val
            rep = qa_mod.evaluate_formula_v93_metrics(m)
            self.assertFalse(rep["ok"], msg=(key, bad_val))
            self.assertTrue(any(code in f for f in rep["failures"]), msg=(key, rep["failures"]))

    def test_normalized_arabic_banned_text_cli_and_recursion_guard(self) -> None:
        # P1-4 + P2-2: Tashkeel, tatweel, ALM (\u061C), SHY (\u00AD), BiDi & extra spaces still detected!
        m = self._good_metrics()
        m["end_card_texts"] = ["\u061c\u0642\u00ad\u0650\u0635\u0651\u0640\u0629   \u0644\u064f\u0639\u0652\u0628\u064e\u0629"]
        rep = qa_mod.evaluate_formula_v93_metrics(m)
        self.assertFalse(rep["ok"])
        self.assertIn("end_card_banned_series_subtitle_text_detected", rep["failures"])

        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "metrics.json"
            mp4 = Path(td) / "rpc.mp4"
            p.write_text(json.dumps(self._good_metrics()), encoding="utf-8")
            mp4.write_bytes(b"0" * 1024)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = qa_mod.main(["--metrics-json", str(p), "--rpc-mp4", str(mp4)])
            self.assertEqual(rc, 0)

            # Symlink rejected
            sym = Path(td) / "metrics_link.json"
            sym.symlink_to(p)
            buf2 = io.StringIO()
            with redirect_stdout(buf2):
                rc2 = qa_mod.main(["--metrics-json", str(sym)])
            self.assertEqual(rc2, 2)

            # P2-3: deeply nested JSON triggering RecursionError handled with exit code 2
            deep = Path(td) / "deep.json"
            deep.write_text("[" * 5000 + "]" * 5000, encoding="utf-8")
            buf3 = io.StringIO()
            with redirect_stdout(buf3):
                rc3 = qa_mod.main(["--metrics-json", str(deep)])
            self.assertEqual(rc3, 2)

        # Bool & NaN rejected
        m_nan = self._good_metrics()
        m_nan["crest_db"] = math.nan
        with self.assertRaises(ValueError):
            qa_mod.evaluate_formula_v93_metrics(m_nan)
        m_bool = self._good_metrics()
        m_bool["face_y_mean"] = True
        with self.assertRaises(ValueError):
            qa_mod.evaluate_formula_v93_metrics(m_bool)


if __name__ == "__main__":
    unittest.main()
