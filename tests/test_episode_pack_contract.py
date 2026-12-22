# SPDX-License-Identifier: Apache-2.0
"""Tests for skills/episode-pack-contract (generate-or-fail-closed, rules a/b/c, and S4-S10)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path

import numpy as np
from PIL import Image
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
PACK_CHECK = REPO_ROOT / "skills/episode-pack-contract/scripts/pack_check.py"
PREFLIGHT = REPO_ROOT / "skills/video-qa-gate/scripts/preflight_render.py"
QA_GATE = REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"
RENDER_SHORT = REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh"
PUBLISH_GATE = REPO_ROOT / "skills/publish-gate/scripts/publish_gate.py"
DAG_RUNNER = REPO_ROOT / "shared/scripts/episode_dag_runner.py"
REGISTRY_JSON = REPO_ROOT / "shared/brand-logos/registry.json"
PRODUCTION_LOOP = REPO_ROOT / "shared/scripts/production_loop.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _save_sprite(path: Path, *, two_islands: bool = False) -> None:
    arr = np.zeros((32, 32, 4), dtype=np.uint8)
    arr[8:28, 10:22] = [40, 120, 220, 255]
    if two_islands:
        arr[2:6, 2:6] = [240, 200, 40, 255]
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(arr).save(path)


class TestEpisodePackContract(unittest.TestCase):
    def test_generate_missing_plan_and_brand_kit_or_fail_loudly(self) -> None:
        pc = _load("pc_gen", PACK_CHECK)
        with tempfile.TemporaryDirectory() as td:
            empty = Path(td) / "empty"
            empty.mkdir()
            rep_fail = pc.validate_pack(empty, stage="pre-render", generate=True)
            self.assertFalse(rep_fail["ok"])
            self.assertTrue(any("cannot generate plan/plan.yaml" in f for f in rep_fail["fails"]))
            self.assertTrue(any("cannot generate remotion/public/brand/brand-kit.json" in f for f in rep_fail["fails"]))

            pack = Path(td) / "ep1"
            pack.mkdir()
            (pack / "episode.json").write_text(json.dumps({"id": "ep1", "title": "Test", "brand": "retro"}), encoding="utf-8")
            (pack / "words.json").write_text(json.dumps({"words": [{"word": "hi", "start": 0.0, "end": 18.4}]}), encoding="utf-8")
            (pack / "licences.md").write_text("# Licences\n- BGM: self-made\n", encoding="utf-8")
            rep_ok = pc.validate_pack(pack, stage="pre-render", generate=True)
            self.assertIn("plan/plan.yaml", rep_ok["generated"])
            self.assertIn("remotion/public/brand/brand-kit.json", rep_ok["generated"])
            self.assertTrue((pack / "plan/plan.yaml").is_file())
            self.assertTrue((pack / "remotion/public/brand/brand-kit.json").is_file())
            # review finding 6: a kit copied from the brand template still carries placeholders and must fail closed
            self.assertFalse(rep_ok["ok"])
            self.assertTrue(any("template placeholders" in f for f in rep_ok["fails"]), rep_ok["fails"])
            (pack / "remotion/public/brand/brand-kit.json").write_text(json.dumps({"brand": "retro", "palette": {"bg": "x"}, "fonts": {"c": "y"}}), encoding="utf-8")
            rep_missing_inh = pc.validate_pack(pack, stage="pre-render")
            self.assertFalse(rep_missing_inh["ok"])
            self.assertTrue(any("inherited_open_items" in f for f in rep_missing_inh["fails"]), rep_missing_inh["fails"])

            inh_res = subprocess.run(
                [
                    sys.executable, str(PRODUCTION_LOOP), "inherit-open-items",
                    "--state", str(pack / "work/loop_state.json"),
                    "--no-previous-episode",
                    "--out-json", str(pack / "inherited_open_items.json"),
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(inh_res.returncode, 0, inh_res.stdout + inh_res.stderr)
            rep_filled = pc.validate_pack(pack, stage="pre-render")
            self.assertTrue(rep_filled["ok"], rep_filled["fails"])

    def test_shared_registry_defines_games_map_schema_with_only_verified_entries(self) -> None:
        overlay_path('shared/brand-logos/games/metal-gear-solid')
        reg = json.loads(REGISTRY_JSON.read_text(encoding="utf-8"))
        self.assertIn("games", reg)
        self.assertIsInstance(reg["games"], dict)
        self.assertIn("games_schema", reg)
        fields = reg["games_schema"]["entry_fields"]
        for req_key in ("display_name", "file", "source_url", "author", "licence", "sha256", "verified"):
            self.assertIn(req_key, fields)
        self.assertGreaterEqual(len(reg["games"]), 1)
        import hashlib
        for slug, entry in reg["games"].items():
            self.assertIsInstance(entry, dict, slug)
            self.assertTrue(entry.get("verified"), slug)
            logo = REGISTRY_JSON.parent / entry["file"]
            self.assertTrue(logo.is_file(), f"missing game logo for {slug}")
            digest = hashlib.sha256(logo.read_bytes()).hexdigest()
            self.assertEqual(digest, entry.get("sha256"), slug)
            for key in ("display_name", "source_url", "author", "licence"):
                self.assertTrue(str(entry.get(key) or "").strip(), f"{slug} missing {key}")

    def test_rule_a_flags_template_default_timings_not_matching_measured_media(self) -> None:
        pc = _load("pc_a", PACK_CHECK)
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "ep_tpl"
            (pack / "plan").mkdir(parents=True)
            (pack / "words.json").write_text(json.dumps({"words": [{"word": "end", "start": 42.8, "end": 43.167}]}), encoding="utf-8")
            plan = {
                "episode": {"id": "ep_tpl"},
                "brand": {"name": "omg"},
                "timing": {"total_s": 45.87, "end_card": {"start_s": 43.6, "duration_s": 2.27}},
            }
            fails, _ = pc.check_template_default_timings(
                plan, pack, extra_template_defaults=[{"total_s": 45.87, "end_card_start_s": 43.6, "speech_last_s": 43.5}],
            )
            self.assertTrue(any("template_default_timing" in f for f in fails), fails)

            plan_fixed = {
                "episode": {"id": "ep_tpl"},
                "brand": {"name": "omg"},
                "timing": {"total_s": 45.72, "end_card": {"start_s": 43.32, "duration_s": 2.4}},
            }
            fails_ok, _ = pc.check_template_default_timings(
                plan_fixed, pack, extra_template_defaults=[{"total_s": 45.87, "end_card_start_s": 43.6, "speech_last_s": 43.5}],
            )
            self.assertEqual(fails_ok, [])

    def test_rule_b_requires_game_registry_entry_and_title_logo_provenance(self) -> None:
        pc = _load("pc_b", PACK_CHECK)
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "ep_game"
            (pack / "brand/game-logo").mkdir(parents=True)
            logo = pack / "brand/game-logo/retro-quest.png"
            logo.write_bytes(b"PNGDATA")
            import hashlib
            digest = hashlib.sha256(b"PNGDATA").hexdigest()
            reg = Path(td) / "registry.json"
            reg_logo = Path(td) / "retro-quest.png"
            reg_logo.write_bytes(b"PNGDATA")
            reg.write_text(json.dumps({"games": {}}), encoding="utf-8")
            plan = {
                "games": [{"id": "retro-quest", "logo_file": "brand/game-logo/retro-quest.png", "provenance": {"source_url": "https://example.org/press", "author": "Studio", "sha256": digest, "licence": "fair-use"}}],
            }
            fails, _ = pc.check_game_logo_registry_and_provenance(plan, pack, registry_path=reg)
            self.assertTrue(any("has no entry" in f for f in fails), fails)

            reg.write_text(json.dumps({"games": {"retro-quest": {"display_name": "Retro Quest"}}}), encoding="utf-8")
            fails_stub, _ = pc.check_game_logo_registry_and_provenance(plan, pack, registry_path=reg)
            self.assertTrue(any("missing verified official fields" in f for f in fails_stub), fails_stub)

            reg.write_text(json.dumps({"games": {"retro-quest": {
                "display_name": "Retro Quest",
                "file": "retro-quest.png",
                "source_url": "https://example.org/press",
                "author": "Studio",
                "licence": "fair-use",
                "sha256": digest,
                "verified": True,
            }}}), encoding="utf-8")
            fails_ok, _ = pc.check_game_logo_registry_and_provenance(plan, pack, registry_path=reg)
            self.assertEqual(fails_ok, [])

            plan_pub = {
                "games": [{"id": "retro-quest", "role": "publisher", "logo_file": "brand/game-logo/retro-quest.png", "provenance": {"source_url": "https://example.org/press", "author": "Studio", "sha256": digest, "licence": "fair-use"}}],
            }
            fails_pub, _ = pc.check_game_logo_registry_and_provenance(plan_pub, pack, registry_path=reg)
            self.assertTrue(any("publisher/platform" in f for f in fails_pub), fails_pub)

            plan_none = {
                "games": [{"id": "sonic", "no_official_logo": True, "no_official_logo_reason": "No official isolated title logo file could be verified."}],
            }
            fails_none, _ = pc.check_game_logo_registry_and_provenance(plan_none, pack, registry_path=reg)
            self.assertEqual(fails_none, [])

            plan_standin = {
                "games": [{"id": "sonic", "no_official_logo": True, "no_official_logo_reason": "No official file.", "logo_file": "brand/game-logo/retro-quest.png"}],
            }
            fails_standin, _ = pc.check_game_logo_registry_and_provenance(plan_standin, pack, registry_path=reg)
            self.assertTrue(any("still supplies a logo file" in f for f in fails_standin), fails_standin)

    def test_rule_c_sprite_pack_rejects_detached_props_and_unrelated_poses(self) -> None:
        pc = _load("pc_c", PACK_CHECK)
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "ep_spr"
            _save_sprite(pack / "sprites/idle_01.png", two_islands=True)
            _save_sprite(pack / "sprites/idle_02.png", two_islands=False)
            fails_isl, _ = pc.check_sprite_pack_spec({"sprite": {"required": True, "frames": ["sprites/idle_01.png", "sprites/idle_02.png"]}}, pack)
            self.assertTrue(any("island" in f for f in fails_isl), fails_isl)

            _save_sprite(pack / "sprites/idle_01.png", two_islands=False)
            _save_sprite(pack / "sprites/victory_01.png", two_islands=False)
            fails_pose, _ = pc.check_sprite_pack_spec({"sprite": {"required": True, "frames": ["sprites/idle_01.png", "sprites/victory_01.png"]}}, pack)
            self.assertTrue(any("unrelated pose families" in f for f in fails_pose), fails_pose)

            fails_ok, _ = pc.check_sprite_pack_spec({"sprite": {"required": True, "frames": ["sprites/idle_01.png", "sprites/idle_02.png"]}}, pack)
            self.assertEqual(fails_ok, [])

    def test_s4_to_s10_wiring_and_fail_closed_contracts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            # 1) preflight_render.py: fail closed without --paired-json / --vbv-clip, taint with --allow-partial-prefix
            prefix = d / "ep"
            Path(f"{prefix}.plan.json").write_text(json.dumps({
                "schema": "short.plan.v1",
                "cold_open_s": 0.0,
                "duration_s": 2.0,
                "hook_text_frame0": "hook",
                "broll": [],
                "mascot": [],
                "sfx": [],
                "shots": [],
                "presenter": [],
                "end_card": [],
            }), encoding="utf-8")
            Path(f"{prefix}.overlays.json").write_text("[]", encoding="utf-8")
            Path(f"{prefix}.captions.json").write_text("[]", encoding="utf-8")
            Path(f"{prefix}.text_regions.json").write_text("[]", encoding="utf-8")

            pf_miss = subprocess.run(
                [sys.executable, str(PREFLIGHT), "--prefix", str(prefix), "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(pf_miss.returncode, 1, pf_miss.stdout + pf_miss.stderr)
            pf_miss_rep = json.loads(pf_miss.stdout)
            self.assertIn("paired_stills cannot run: --paired-json omitted", pf_miss_rep["paired_stills"]["error"])
            self.assertIn("vbv_probe cannot run: --vbv-clip omitted", pf_miss_rep["vbv_probe"]["error"])

            pf_part = subprocess.run(
                [sys.executable, str(PREFLIGHT), "--prefix", str(prefix), "--allow-partial-prefix", "--json"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(pf_part.returncode, 1, pf_part.stdout + pf_part.stderr)
            pf_part_rep = json.loads(pf_part.stdout)
            self.assertTrue(pf_part_rep.get("non_deliverable"))
            self.assertTrue(pf_part_rep["paired_stills"].get("skipped"))
            self.assertTrue(pf_part_rep["vbv_probe"].get("skipped"))

            # 2) qa_gate.sh: syntax + behavioral fail-closed checks (bgm_under_voice, jitter_vs_raw, split_broll, presenter_windows, WAIVED lossy_generations, episode_pack_contract)
            self.assertEqual(subprocess.run(["bash", "-n", str(QA_GATE)], capture_output=True, text=True, check=False).returncode, 0)
            self.assertTrue(shutil.which("ffmpeg"), "ffmpeg required for behavioral qa_gate.sh test")
            vid = d / "sample.mp4"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=#112233:s=1080x1920:r=30:d=2",
                 "-f", "lavfi", "-i", "sine=f=330:d=2,volume=0.1", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                 "-preset", "ultrafast", "-c:a", "aac", "-ar", "48000", "-shortest", str(vid)],
                check=True,
            )
            qa_plan = d / "qa_plan.json"
            qa_plan.write_text(json.dumps({
                "schema": "short.plan.v1",
                "cold_open_s": 0.0,
                "duration_s": 2.0,
                "hook_text_frame0": "hook",
                "features": {"has_split_broll": True, "has_presenter": True},
                "broll": [],
                "presenter": [],
                "shots": [],
                "end_card": [],
                "waivers": {"lossy_generations": {"reason": "test fixture has no lossy tag"}},
            }), encoding="utf-8")
            empty_pack = d / "empty_pack"
            empty_pack.mkdir()
            import os
            qa_env = {
                **os.environ,
                "VP_PYTHON": sys.executable,
                "QA_PROFILE": "short",
                "PLAN_JSON": str(qa_plan),
                "PACK_DIR": str(empty_pack),
            }
            for unset_k in ("VOICE_STEM", "MUSIC_STEM", "SELFIE_RESTORE_RAW", "SOURCE_PLATE", "SELFIE_RESTORE_PLATE", "VQ_TARGET", "QA_SHEETS_DIR"):
                qa_env.pop(unset_k, None)
            qa_res = subprocess.run(["bash", str(QA_GATE), str(vid)], capture_output=True, text=True, env=qa_env, check=False)
            self.assertEqual(qa_res.returncode, 1, qa_res.stdout + qa_res.stderr)
            self.assertIn("FAIL bgm_under_voice", qa_res.stdout)
            self.assertIn("FAIL jitter_vs_raw", qa_res.stdout)
            self.assertIn("FAIL split_broll: plan declares split/B-roll", qa_res.stdout)
            self.assertIn("FAIL presenter_windows: plan declares a presenter", qa_res.stdout)
            self.assertIn("WAIVED lossy_generations", qa_res.stdout)
            self.assertIn("FAIL episode_pack_contract", qa_res.stdout)

            # 3) render_short.sh: syntax + fail-closed pack_check execution; SKIP_QA_SHEETS warning kept strict until stubbed-render snippet lands
            self.assertEqual(subprocess.run(["bash", "-n", str(RENDER_SHORT)], capture_output=True, text=True, check=False).returncode, 0)
            ep_root = d / "ep_render"
            rem_dir = ep_root / "remotion"
            rem_dir.mkdir(parents=True)
            rs_res = subprocess.run(
                [
                    "bash", str(RENDER_SHORT), "--allow-swangle",
                    "--remotion-dir", str(rem_dir),
                    "TestComp", str(d / "raw.mp4"), str(d / "final.mp4"), str(d / "rep.txt"),
                ],
                capture_output=True, text=True, env={**os.environ, "VP_PYTHON": sys.executable}, check=False,
            )
            self.assertEqual(rs_res.returncode, 2, rs_res.stdout + rs_res.stderr)
            self.assertIn("episode-pack-contract pack_check FAILED", rs_res.stderr)
            rs_txt = RENDER_SHORT.read_text(encoding="utf-8")
            self.assertIn("WARNING render_short: SKIP_QA_SHEETS=1 active", rs_txt)

            # 4) publish_gate.py: behavioral pack_contract failure when plan/plan.yaml is missing
            manifest = d / "manifest.json"
            manifest.write_text(json.dumps({"video_id": "t_pc", "brand": "OMG", "format": "short"}), encoding="utf-8")
            pg_res = subprocess.run(
                [
                    sys.executable, str(PUBLISH_GATE), str(manifest),
                    "--final", str(vid), "--phase", "pre-delivery", "--only", "structure", "--json",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(pg_res.returncode, 1, pg_res.stdout + pg_res.stderr)
            pg_rep = json.loads(pg_res.stdout)
            statuses = {r["id"]: r["status"] for r in pg_rep["results"]}
            self.assertEqual(statuses.get("structure.pack_contract"), "FAIL", statuses)

        dag_txt = DAG_RUNNER.read_text(encoding="utf-8")
        self.assertIn("non_deliverable_until_retro", dag_txt)


    def test_et_v5_pack_additions_and_s14_input_limited_frame_tolerance(self) -> None:
        pc = _load("pc_et", PACK_CHECK)
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "ep_et"
            pack.mkdir()
            (pack / "licences.md").write_text("# Licences\n- c1: gameplay clip\n", encoding="utf-8")
            plan = {
                "broll_clips": ["c1", "c2_reuse"],
                "games": [{"id": "retro-quest", "publisher": "Atari"}],
            }
            fails, _ = pc.check_broll_licences_and_publisher_policy(plan, pack)
            self.assertTrue(any("c2_reuse" in f for f in fails), fails)
            self.assertTrue(any("publisher_policy" in f for f in fails), fails)
            (pack / "licences.md").write_text("# Licences\n- c1: gameplay\n- c2_reuse: reused clip\n", encoding="utf-8")
            plan["publisher_policy"] = [{"publisher": "Atari", "source_url": "https://atari.com/legal"}]
            fails_ok, _ = pc.check_broll_licences_and_publisher_policy(plan, pack)
            self.assertEqual(fails_ok, [])
            # Corrupt sprite PNG fails cleanly instead of crashing with UnidentifiedImageError
            sdir = pack / "assets/sprites/pixel_hero/frames"
            sdir.mkdir(parents=True)
            (sdir / "01_idle.png").write_bytes(b"not-a-valid-png")
            s_fails, _ = pc.check_sprite_pack_spec({"sprite": {"required": True, "cycles": {"idle": ["assets/sprites/pixel_hero/frames/01_idle.png"]}}}, pack)
            self.assertTrue(any("unreadable" in f for f in s_fails), s_fails)

        # S14: input_limited compares scan window vs presenter run with 1-frame tolerance (40.23 vs 40.233 passes)
        il = _load("il_s14", REPO_ROOT / "skills/video-qa-gate/scripts/input_limited.py")
        rep = {"schema": il.SCHEMA, "window_s": 40.23, "fps": 30, "checks": {"headroom": {"feasible": False, "best_window": {}}}, "feedback": ["step back"]}
        plan_30 = {"fps": 30, "presenter": [{"layout": "presenter", "t0": 0.0, "t1": 40.233}]}
        ok, msg = il.decide("headroom", rep, plan_30, json.dumps({"failures": [{"frame": 0, "why": "eye line 0.30 outside [0.33, 0.45]"}]}))
        self.assertTrue(ok, msg)
        rep_short = dict(rep, window_s=39.0)
        ok_s, _ = il.decide("headroom", rep_short, plan_30, json.dumps({"failures": [{"frame": 0, "why": "eye line 0.30 outside [0.33, 0.45]"}]}))
        self.assertFalse(ok_s)


if __name__ == "__main__":
    unittest.main()
