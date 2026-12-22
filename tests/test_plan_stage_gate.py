#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for Issues #195 (border/ink collision + non-empty FAIL lines + ffmpeg caps) and #194 (plan_gate.py)."""
from __future__ import annotations

import copy
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
OMG_KIT = REPO_ROOT / "skills/brand-kit-manifest/templates/brand-kit.omg.example.json"
BRAND_TYPO_SCRIPT = REPO_ROOT / "skills/brand-kit-manifest/scripts/brand_typography_check.py"
PREFLIGHT_SCRIPT = REPO_ROOT / "skills/video-qa-gate/scripts/preflight_render.py"
PLAN_GATE_SCRIPT = REPO_ROOT / "skills/video-qa-gate/scripts/plan_gate.py"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


brand_typo = _load("brand_typo_psg", BRAND_TYPO_SCRIPT)
preflight_render = _load("preflight_psg", PREFLIGHT_SCRIPT)
plan_gate = _load("plan_gate_psg", PLAN_GATE_SCRIPT)


def _python_with_fonttools() -> str:
    try:
        import fontTools  # noqa: F401
        return sys.executable
    except ImportError:
        cand = Path.home() / ".local/share/uv-envs/video-ai/bin/python3"
        if cand.is_file():
            return str(cand)
        return sys.executable


def _make_passing_bundle(root: Path) -> dict[str, Path]:
    kit = json.loads(OMG_KIT.read_text(encoding="utf-8"))
    kit_p = root / "brand-kit.json"
    kit_p.write_text(json.dumps(kit, ensure_ascii=False), encoding="utf-8")

    # 40s Short, 3.2s animated cold open, speech ends 37.0s, 3.0s animated end card with 4 words (req 2.518s)
    plan_yaml = {
        "episode": {"id": "ep_pass", "title": "Pass Fixture"},
        "brand": {"name": "OMG", "style_pack": "omg-retro-8bit"},
        "sprite": {"required": True, "style_pack": "omg-retro-8bit"},
        "timing": {
            "total_s": 40.0,
            "cold_open": {"start_s": 0.0, "duration_s": 3.2, "animated": True, "motion": "kinetic_title", "expected_mean_abs_diff": 2.4},
            "speech": {"first_s": 3.2, "last_s": 37.0},
            "beats": [
                {"id": "b1", "start_s": 3.2, "end_s": 14.0, "layout": "presenter"},
                {"id": "b2", "start_s": 14.0, "end_s": 26.0, "layout": "split"},
                {"id": "b3", "start_s": 26.0, "end_s": 37.0, "layout": "presenter"},
            ],
            "end_card": {"start_s": 37.0, "duration_s": 3.0, "text": "Drop your next pick", "animated": True, "motion": "pulse_bg"},
        },
        "audio": {
            "sfx": [{"t_s": t, "name": "pop"} for t in (0.5, 6.0, 12.0, 18.0, 24.0, 30.0, 36.0)],
        },
    }
    plan_p = root / "plan.yaml"
    plan_p.write_text(yaml.safe_dump(plan_yaml, sort_keys=False), encoding="utf-8")

    sb = {
        "cold_frames": 96,
        "overlap_frames": 0,
        "speech_frames": 1014,
        "outro_frames": 90,
        "cta_question": "Drop your next pick",
        "cold_open": {"animated": True, "motion": "kinetic_title", "expected_mean_abs_diff": 2.4},
        "shots": [
            {"from": 0.0, "to": 10.8, "layout": "presenter"},
            {"from": 10.8, "to": 22.8, "layout": "split"},
            {"from": 22.8, "to": 33.8, "layout": "presenter"},
            {"from": 33.8, "to": 36.8, "layout": "endcard", "animated": True, "motion": "pulse_bg"},
        ],
        "sfx": [{"t": t, "name": "pop"} for t in (0.5, 6.0, 12.0, 18.0, 24.0, 30.0, 36.0)],
    }
    sb_p = root / "storyboard.json"
    sb_p.write_text(json.dumps(sb), encoding="utf-8")

    words = {
        "words": [
            {"word": "قصة", "start": 3.2, "end": 4.0, "lang": "ar", "group": 0, "baseline_y": 1410.0},
            {"word": "Metal", "start": 4.0, "end": 4.8, "lang": "en", "group": 0, "baseline_y": 1411.0},
            {"word": "النهاية", "start": 36.0, "end": 37.0, "lang": "ar", "group": 1, "baseline_y": 1410.0},
        ]
    }
    words_p = root / "words.json"
    words_p.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")

    overlays = [
        {
            "id": "cap1", "kind": "caption", "x": 144, "y": 1300, "w": 792, "h": 160, "t0": 3.2, "t1": 37.0,
            "runs": [
                {"script": "ar", "box": {"x": 500, "y": 1340, "w": 200, "h": 70}},
                {"script": "latin", "box": {"x": 280, "y": 1348, "w": 180, "h": 63}},
            ],
        },
        {"id": "spr1", "kind": "sprite", "x": 40, "y": 1080, "w": 200, "h": 200, "t0": 3.2, "t1": 10.0},
    ]
    kinds = ["callout", "prop_pop", "stat_badge", "timeline_card"]
    idx = 0
    t = 3.2
    while t < 37.0:
        t1 = min(37.0, t + 2.5)
        overlays.append({"id": f"beat_{idx}", "kind": kinds[idx % len(kinds)], "x": 160, "y": 700, "w": 700, "h": 180, "t0": round(t, 3), "t1": round(t1, 3)})
        idx += 1
        t = t1 + 1.0
    ov_p = root / "overlays.json"
    ov_p.write_text(json.dumps(overlays), encoding="utf-8")

    sfx_p = root / "sfx.json"
    sfx_p.write_text(json.dumps([{"t": t, "name": "pop"} for t in (0.5, 6.0, 12.0, 18.0, 24.0, 30.0, 36.0)]), encoding="utf-8")

    return {
        "plan": plan_p,
        "storyboard": sb_p,
        "brand_kit": kit_p,
        "words": words_p,
        "overlays": ov_p,
        "sfx": sfx_p,
    }


def _assert_non_empty_fail_lines(tc: unittest.TestCase, text: str) -> list[str]:
    fails = [ln for ln in text.splitlines() if ln.startswith("FAIL")]
    tc.assertTrue(fails, f"expected FAIL line(s), got:\n{text}")
    for ln in fails:
        tc.assertNotEqual(ln.strip(), "FAIL", f"empty FAIL line: {ln!r}")
        tc.assertNotEqual(ln.strip(), "FAIL:", f"empty FAIL line: {ln!r}")
        body = ln[4:].strip()
        tc.assertTrue(body and ":" in body and body.split(":", 1)[1].strip(), f"FAIL line missing check/message: {ln!r}")
    return fails


class TestIssue195BrandCollisionAndPreflight(unittest.TestCase):
    def test_shipped_omg_example_kit_passes_brand_typography(self) -> None:
        py = _python_with_fonttools()
        r = subprocess.run([py, str(BRAND_TYPO_SCRIPT), str(OMG_KIT), "--root", str(REPO_ROOT)], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("PASS", r.stdout)

    def test_colliding_0d9488_kit_in_brand_check_and_preflight_has_no_empty_fail_lines(self) -> None:
        py = _python_with_fonttools()
        with tempfile.TemporaryDirectory(prefix="i195-") as td:
            d = Path(td)
            rdir = d / "remotion"
            (rdir / "public/brand").mkdir(parents=True)
            kit = json.loads(OMG_KIT.read_text(encoding="utf-8"))
            kit["colors"]["line"] = "#0d9488"
            kit["colors"]["emphasis"]["info"] = "#0D9488"
            kit_p = rdir / "public/brand/brand-kit.json"
            kit_p.write_text(json.dumps(kit), encoding="utf-8")

            # Direct brand_typography_check CLI
            r = subprocess.run([py, str(BRAND_TYPO_SCRIPT), str(kit_p), "--root", str(REPO_ROOT)], capture_output=True, text=True, timeout=60)
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            fails = _assert_non_empty_fail_lines(self, r.stdout)
            self.assertTrue(any("caption_border_collision" in ln and "#0D9488" in ln for ln in fails), fails)

            # preflight_render.check_plan_and_geometry preserves non-empty FAIL lines without truncating mid-line
            pref = d / "pre"
            Path(f"{pref}.overlays.json").write_text(json.dumps([{"id": "c1", "kind": "caption", "x": 144, "y": 1300, "w": 792, "h": 120, "t0": 3.2, "t1": 5.0}]), encoding="utf-8")
            Path(f"{pref}.captions.json").write_text(json.dumps([{"id": "c1", "kind": "caption", "x": 144, "y": 1300, "w": 792, "h": 120, "t0": 3.2, "t1": 5.0}]), encoding="utf-8")
            Path(f"{pref}.plan.json").write_text(json.dumps({"duration_s": 10.0, "cold_open_s": 3.2}), encoding="utf-8")
            res = preflight_render.check_plan_and_geometry(pref, remotion_dir=rdir, export=False)
            self.assertFalse(res["ok"])
            bt = res["checks"]["brand_typography"]
            self.assertFalse(bt["ok"])
            pf_fails = _assert_non_empty_fail_lines(self, bt["detail"])
            self.assertEqual(bt["errors"], pf_fails)
            self.assertTrue(any("caption_border_collision" in ln and "#0D9488" in ln for ln in pf_fails), pf_fails)

    def test_preflight_summarize_enriches_bare_fail_lines(self) -> None:
        raw = "  note line\nFAIL\nFAIL:\nFAIL brand-kit.json:\n"
        errs, detail = preflight_render._summarize_check_output(raw, "", "brand_typography", False)
        self.assertEqual(len(errs), 3)
        _assert_non_empty_fail_lines(self, detail)
        self.assertTrue(all("brand_typography" in ln or "brand-kit.json" in ln for ln in errs), errs)

    def test_preflight_ffmpeg_calls_use_nostdin_thread_caps_and_nice(self) -> None:
        seen_cmds: list[list[str]] = []

        def _fake_run(cmd, **kw):
            seen_cmds.append(list(cmd))
            self.assertIs(kw.get("stdin"), subprocess.DEVNULL)
            if "ffprobe" in cmd[0]:
                return subprocess.CompletedProcess(cmd, 0, stdout='{"streams":[{"bit_rate":"1000000"}],"format":{"duration":"2.0"}}', stderr="")
            if "-f" in cmd and "rawvideo" in cmd:
                return subprocess.CompletedProcess(cmd, 0, stdout=b"\x00" * (270 * 480 * 2), stderr="")
            # Create fake output file for mux / vbv
            out_path = Path(cmd[-1])
            out_path.write_bytes(b"ok")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory(prefix="i195-ff-") as td:
            d = Path(td)
            src = d / "in.png"
            src.write_bytes(b"fake")
            with mock.patch.object(preflight_render.subprocess, "run", side_effect=_fake_run), \
                 mock.patch.object(preflight_render.house_standards, "resolve_final_encode_args", return_value=["-c:v", "libx264"]), \
                 mock.patch.object(preflight_render.house_standards, "hwaccel_decode_args", return_value=[]):
                preflight_render._mux_one_frame_lossless(src, d / "out.mkv")
                preflight_render.check_motion_micro_clip(src, "cold_open")
                preflight_render.check_vbv_conform_probe(src, fps=30.0, allow_cpu_fallback=True)

        ffmpeg_cmds = [c for c in seen_cmds if "ffmpeg" in c]
        self.assertEqual(len(ffmpeg_cmds), 3, seen_cmds)
        for cmd in ffmpeg_cmds:
            self.assertIn("-nostdin", cmd, cmd)
            self.assertIn("-threads", cmd, cmd)
            self.assertIn("-filter_threads", cmd, cmd)
            ti = cmd.index("-threads")
            fti = cmd.index("-filter_threads")
            self.assertLessEqual(int(cmd[ti + 1]), 7, cmd)
            self.assertLessEqual(int(cmd[fti + 1]), 7, cmd)
            if shutil.which("nice"):
                self.assertEqual(cmd[:3], ["nice", "-n", "10"], cmd)


class TestIssue194PlanGate(unittest.TestCase):
    def _run_gate(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run([_python_with_fonttools(), str(PLAN_GATE_SCRIPT), *args], capture_output=True, text=True, timeout=60)

    def test_full_passing_bundle_exits_0(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pg-pass-") as td:
            f = _make_passing_bundle(Path(td))
            r = self._run_gate([
                "--plan", str(f["plan"]), "--storyboard", str(f["storyboard"]),
                "--brand-kit", str(f["brand_kit"]), "--words", str(f["words"]),
                "--overlays", str(f["overlays"]), "--sfx", str(f["sfx"]), "--json",
            ])
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads(r.stdout)
            self.assertTrue(rep["ok"], rep)
            self.assertEqual(set(rep["checks"].keys()), {
                "end_card", "motion_density", "no_static_plate",
                "brand_typography", "caption_baseline", "sprite_caption_overlap",
            })
            self.assertTrue(all(v["ok"] for v in rep["checks"].values()))

    def test_each_check_pass_and_fail_individually(self) -> None:
        py = _python_with_fonttools()
        with tempfile.TemporaryDirectory(prefix="pg-each-") as td:
            d = Path(td)
            f = _make_passing_bundle(d)

            def _load_inputs():
                return plan_gate.load_plan_inputs(
                    plan_path=f["plan"], storyboard_path=f["storyboard"],
                    brand_kit_path=f["brand_kit"], words_path=f["words"],
                    overlays_path=f["overlays"], sfx_path=f["sfx"],
                )

            base = _load_inputs()
            # 1. end_card
            self.assertTrue(plan_gate.check_end_card_gate(base)["ok"])
            ec_bad = copy.deepcopy(base)
            ec_bad.plan["timing"]["end_card"]["duration_s"] = 1.967
            ec_bad.storyboard["shots"][-1]["to"] = 35.767
            r1 = plan_gate.check_end_card_gate(ec_bad)
            self.assertFalse(r1["ok"])
            self.assertIn("1.967s", r1["failures"][0]["message"])

            # 2. motion_density
            self.assertTrue(plan_gate.check_motion_density_gate(base)["ok"])
            md_bad = copy.deepcopy(base)
            md_bad.overlays = [o for o in base.overlays if o["kind"] in ("caption", "sprite")] + [
                {"id": "only_one", "kind": "callout", "x": 160, "y": 880, "w": 700, "h": 180, "t0": 3.2, "t1": 5.2}
            ]
            md_bad.sfx = [{"t": 0.5, "name": "whoosh"}, {"t": 15.0, "name": "pop"}]
            r2 = plan_gate.check_motion_density_gate(md_bad)
            self.assertFalse(r2["ok"])
            self.assertGreaterEqual(len(r2["failures"]), 3, r2)

            # 3. no_static_plate (descriptor + missing descriptor + micro-clip reuse)
            self.assertTrue(plan_gate.check_no_static_plate_gate(base)["ok"])
            sp_bad = copy.deepcopy(base)
            sp_bad.storyboard["cold_open"] = {"static": True, "mean_abs_diff": 0.0}
            self.assertFalse(plan_gate.check_no_static_plate_gate(sp_bad)["ok"])
            sp_miss = copy.deepcopy(base)
            sp_miss.storyboard["cold_open"] = {}
            sp_miss.plan["timing"]["cold_open"] = {"start_s": 0.0, "duration_s": 3.2}
            self.assertFalse(plan_gate.check_no_static_plate_gate(sp_miss)["ok"])

            # Pre-rendered micro-clip path (static vs animated)
            static_mkv = d / "static.mkv"
            anim_mkv = d / "anim.mkv"
            f0 = np.full((160, 90, 3), 50, dtype=np.uint8)
            raw_static = f0.tobytes() * 6
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "90x160", "-r", "30", "-i", "-", "-c:v", "ffv1", str(static_mkv)], input=raw_static, check=True, timeout=60)
            frames = []
            for i in range(6):
                fr = f0.copy()
                fr[20:80, 10 + i * 8:35 + i * 8] = 220
                frames.append(fr.tobytes())
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "2", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", "90x160", "-r", "30", "-i", "-", "-c:v", "ffv1", str(anim_mkv)], input=b"".join(frames), check=True, timeout=60)
            sp_clip_bad = copy.deepcopy(base)
            sp_clip_bad.storyboard["cold_open"] = {"micro_clip": str(static_mkv)}
            self.assertFalse(plan_gate.check_no_static_plate_gate(sp_clip_bad)["ok"])
            sp_clip_ok = copy.deepcopy(base)
            sp_clip_ok.storyboard["cold_open"] = {"micro_clip": str(anim_mkv)}
            self.assertTrue(plan_gate.check_no_static_plate_gate(sp_clip_ok)["ok"])

            # 4. brand_typography (in-process if fontTools available, else subprocess with video-ai python)
            bt_bad_kit = json.loads(OMG_KIT.read_text(encoding="utf-8"))
            bt_bad_kit["colors"]["line"] = "#0D9488"
            bt_bad_kit["colors"]["emphasis"]["info"] = "#0D9488"
            bt_bad_p = d / "bad_kit.json"
            bt_bad_p.write_text(json.dumps(bt_bad_kit), encoding="utf-8")
            r_bt_ok = subprocess.run([py, str(PLAN_GATE_SCRIPT), "--brand-kit", str(f["brand_kit"]), "--json"], capture_output=True, text=True, timeout=60)
            self.assertTrue(json.loads(r_bt_ok.stdout)["checks"]["brand_typography"]["ok"], r_bt_ok.stdout)
            r_bt_bad = subprocess.run([py, str(PLAN_GATE_SCRIPT), "--brand-kit", str(bt_bad_p), "--json"], capture_output=True, text=True, timeout=60)
            bt_res = json.loads(r_bt_bad.stdout)["checks"]["brand_typography"]
            self.assertFalse(bt_res["ok"])
            self.assertTrue(any("#0D9488" in x["message"] for x in bt_res["failures"]), bt_res)

            # 5. caption_baseline
            self.assertTrue(plan_gate.check_caption_baseline_gate(base)["ok"])
            cb_bad = copy.deepcopy(base)
            cb_bad.overlays[0]["runs"][1]["box"]["y"] = 1357  # bottom 1420 vs Arabic 1410 -> 10px > 2px
            r5 = plan_gate.check_caption_baseline_gate(cb_bad)
            self.assertFalse(r5["ok"])
            self.assertIn("10.00px", r5["failures"][0]["message"])

            # 6. sprite_caption_overlap
            self.assertTrue(plan_gate.check_sprite_caption_overlap_gate(base)["ok"])
            ov_bad = copy.deepcopy(base)
            ov_bad.overlays[1]["y"] = 1220  # overlaps caption y=1300..1460 by 140px vertically
            r6 = plan_gate.check_sprite_caption_overlap_gate(ov_bad)
            self.assertFalse(r6["ok"])
            self.assertIn("spr1", r6["failures"][0]["message"])
            self.assertIn("cap1", r6["failures"][0]["message"])

    def test_missing_critical_inputs_never_silently_pass(self) -> None:
        with tempfile.TemporaryDirectory(prefix="pg-miss-") as td:
            empty_dir = Path(td)
            r = self._run_gate(["--pack-dir", str(empty_dir), "--json"])
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            rep = json.loads(r.stdout)
            self.assertFalse(rep["ok"])
            for cname, res in rep["checks"].items():
                self.assertFalse(res["ok"], f"{cname} silently passed with missing inputs!")
                self.assertTrue(res["failures"], f"{cname} missing failure detail")

    def test_mgs_stage4b_replay_reproduces_all_6_failures(self) -> None:
        """Replay MGS Stage-4b defects with unchanged house thresholds."""
        with tempfile.TemporaryDirectory(prefix="pg-mgs-") as td:
            d = Path(td)
            kit = json.loads(OMG_KIT.read_text(encoding="utf-8"))
            kit["colors"]["line"] = "#0D9488"
            kit["colors"]["emphasis"]["info"] = "#0D9488"
            kit_p = d / "brand-kit.json"
            kit_p.write_text(json.dumps(kit), encoding="utf-8")

            # cold_open 3.2s, speech ends 45.6s (span = 42.4s), 1 motion beat => avg spacing 42.4s
            # end_card hold 1.967s < 2.518s (4 words: enter 0.4 + 4/2.2 + fade 0.3 = 2.518s)
            # presenter bare stretch: 3.2..9.47s = 6.27s (only callout lives at 9.47..11.47s)
            # SFX dead zone: 10.0..23.77s = 13.77s
            plan_yaml = {
                "episode": {"id": "mgs_stage4b", "title": "MGS Replay"},
                "brand": {"name": "OMG", "style_pack": "omg-retro-8bit"},
                "sprite": {"required": True, "style_pack": "omg-retro-8bit"},
                "timing": {
                    "total_s": 47.567,
                    "cold_open": {"start_s": 0.0, "duration_s": 3.2, "animated": False, "static": True, "mean_abs_diff": 0.0},
                    "speech": {"first_s": 3.2, "last_s": 45.6},
                    "beats": [
                        {"id": "b1", "start_s": 3.2, "end_s": 9.47, "layout": "presenter"},
                        {"id": "b2", "start_s": 9.47, "end_s": 45.6, "layout": "split"},
                    ],
                    "end_card": {
                        "start_s": 45.6,
                        "duration_s": 1.967,
                        "text": "Who killed Solid Snake",
                        "animated": False,
                        "static": True,
                        "mean_abs_diff": 0.0,
                    },
                },
                "audio": {
                    "sfx": [{"t_s": t, "name": "hit"} for t in (0.5, 10.0, 23.77, 31.0, 38.0, 45.6)],
                },
            }
            plan_p = d / "plan.yaml"
            plan_p.write_text(yaml.safe_dump(plan_yaml, sort_keys=False), encoding="utf-8")

            sb = {
                "cold_frames": 96,
                "overlap_frames": 0,
                "speech_frames": 1272,
                "outro_frames": 59,
                "cta_question": "Who killed Solid Snake",
                "cold_open": {"animated": False, "static": True, "mean_abs_diff": 0.0},
                "shots": [
                    {"from": 0.0, "to": 6.27, "layout": "presenter"},
                    {"from": 6.27, "to": 42.4, "layout": "split"},
                    {"from": 42.4, "to": 44.367, "layout": "endcard", "static": True, "mean_abs_diff": 0.0},
                ],
                "caption_style": {"latin_baseline_offset_px": 9.0},
            }
            sb_p = d / "storyboard.json"
            sb_p.write_text(json.dumps(sb), encoding="utf-8")

            words = {
                "words": [
                    {"word": "ميتال", "start": 3.2, "end": 4.0, "lang": "ar", "group": 0, "baseline_y": 1410.0},
                    {"word": "Gear", "start": 4.0, "end": 4.8, "lang": "en", "group": 0, "baseline_y": 1419.0},
                    {"word": "النهاية", "start": 45.0, "end": 45.6, "lang": "ar", "group": 1, "baseline_y": 1410.0},
                ]
            }
            words_p = d / "words.json"
            words_p.write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")

            # Only 1 non-caption overlay kind ("sprite"), leaving presenter 3.2..9.47 (6.27s) bare, plus sprite overlapping caption
            overlays = [
                {"id": "cap_mgs", "kind": "caption", "x": 144, "y": 1300, "w": 792, "h": 160, "t0": 3.2, "t1": 45.6},
                {"id": "spr_mgs", "kind": "sprite", "x": 100, "y": 1240, "w": 220, "h": 220, "t0": 4.0, "t1": 10.0},
            ]
            ov_p = d / "overlays.json"
            ov_p.write_text(json.dumps(overlays), encoding="utf-8")

            r_json = self._run_gate([
                "--plan", str(plan_p), "--storyboard", str(sb_p),
                "--brand-kit", str(kit_p), "--words", str(words_p),
                "--overlays", str(ov_p), "--json",
            ])
            self.assertEqual(r_json.returncode, 1, r_json.stdout + r_json.stderr)
            rep = json.loads(r_json.stdout)
            self.assertFalse(rep["ok"])
            self.assertEqual(rep["next_action"], "FIX_PLAN_BEFORE_RENDER")
            for cname in ("end_card", "motion_density", "no_static_plate", "brand_typography", "caption_baseline", "sprite_caption_overlap"):
                self.assertFalse(rep["checks"][cname]["ok"], f"{cname} should have failed in MGS replay")

            ec_msgs = " | ".join(f["message"] for f in rep["checks"]["end_card"]["failures"])
            self.assertIn("1.967s", ec_msgs)
            self.assertIn("2.518s", ec_msgs)

            md_msgs = " | ".join(f["message"] for f in rep["checks"]["motion_density"]["failures"])
            self.assertIn("6.27s", md_msgs)
            self.assertIn("1 distinct non-caption overlay kinds", md_msgs)
            self.assertIn("42.40s", md_msgs)
            self.assertIn("13.77s", md_msgs)

            cb_msgs = " | ".join(f["message"] for f in rep["checks"]["caption_baseline"]["failures"])
            self.assertIn("9.00px", cb_msgs)

            bt_msgs = " | ".join(f["message"] for f in rep["checks"]["brand_typography"]["failures"])
            self.assertIn("#0D9488", bt_msgs)

            ov_msgs = " | ".join(f["message"] for f in rep["checks"]["sprite_caption_overlap"]["failures"])
            self.assertIn("spr_mgs", ov_msgs)
            self.assertIn("cap_mgs", ov_msgs)

            # Human output emits non-empty named FAIL lines for every failure
            r_human = self._run_gate([
                "--plan", str(plan_p), "--storyboard", str(sb_p),
                "--brand-kit", str(kit_p), "--words", str(words_p),
                "--overlays", str(ov_p),
            ])
            self.assertEqual(r_human.returncode, 1)
            fail_lines = _assert_non_empty_fail_lines(self, r_human.stdout)
            self.assertGreaterEqual(len(fail_lines), 6, fail_lines)

    def test_extra_checks_extension_hook_for_wave2_edit_json(self) -> None:
        inputs = plan_gate.PlanInputs()
        rep = plan_gate.evaluate_plan_inputs(
            inputs,
            checks=[],
            extra_checks={
                "edit_json_rehearsal": lambda _inp: plan_gate._check_result(
                    "edit_json_rehearsal",
                    [plan_gate._fail("edit_json_rehearsal", "edit.json:clips[0]", "clip duration exceeds max")],
                )
            },
        )
        self.assertFalse(rep["ok"])
        self.assertEqual(rep["rc"], 1)
        self.assertEqual(rep["failures"][0]["check"], "edit_json_rehearsal")

    def test_render_short_export_flag_defers_only_missing_descriptors(self) -> None:
        # Strict mode MUST fail closed on missing caption baseline / motion descriptors
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            plan_p = d / "plan.json"
            sb_p = d / "storyboard.json"
            kit_p = d / "brand-kit.json"
            words_p = d / "words.json"
            ov_p = d / "overlays.json"
            plan_p.write_text(json.dumps({
                "cold_open_s": 3.0,
                "duration_s": 20.0,
                "end_card": {"start_s": 16.0, "end_s": 20.0, "text": "Follow now"},
                "broll": [{"t0": 3.0, "t1": 6.0}, {"t0": 9.0, "t1": 12.0}],
                "sfx": [{"t": 3.0}, {"t": 8.0}, {"t": 13.0}],
            }), encoding="utf-8")
            sb_p.write_text(json.dumps({
                "fps": 30,
                "shots": [
                    {"t0": 0.0, "t1": 3.0, "layout": "cold_open"},
                    {"t0": 16.0, "t1": 20.0, "layout": "endcard", "text": "Follow now"},
                ],
            }), encoding="utf-8")
            kit_p.write_text(OMG_KIT.read_text(encoding="utf-8"), encoding="utf-8")
            words_p.write_text(json.dumps({"words": [{"text": "hi", "start": 3.1, "end": 3.4}]}), encoding="utf-8")
            ov_p.write_text(json.dumps([
                {"id": "cap1", "kind": "caption", "x": 100, "y": 1300, "w": 880, "h": 120, "t0": 3.0, "t1": 6.0},
                {"id": "card1", "kind": "callout", "x": 100, "y": 400, "w": 400, "h": 200, "t0": 3.0, "t1": 6.0},
                {"id": "b1", "kind": "broll", "x": 0, "y": 960, "w": 1080, "h": 960, "t0": 6.0, "t1": 9.0},
                {"id": "sp1", "kind": "sprite", "x": 80, "y": 900, "w": 200, "h": 200, "t0": 9.0, "t1": 12.0},
                {"id": "card2", "kind": "callout", "x": 100, "y": 400, "w": 400, "h": 200, "t0": 12.0, "t1": 16.0},
            ]), encoding="utf-8")

            r_strict = self._run_gate([
                "--plan", str(plan_p), "--storyboard", str(sb_p),
                "--brand-kit", str(kit_p), "--words", str(words_p),
                "--overlays", str(ov_p), "--json",
            ])
            self.assertEqual(r_strict.returncode, 1)
            strict_checks = json.loads(r_strict.stdout)["checks"]
            self.assertFalse(strict_checks["caption_baseline"]["ok"])
            self.assertFalse(strict_checks["no_static_plate"]["ok"])

            r_exp = self._run_gate([
                "--plan", str(plan_p), "--storyboard", str(sb_p),
                "--brand-kit", str(kit_p), "--words", str(words_p),
                "--overlays", str(ov_p), "--render-short-export", "--json",
            ])
            exp_rep = json.loads(r_exp.stdout)
            self.assertTrue(exp_rep["checks"]["caption_baseline"].get("deferred"))
            self.assertTrue(exp_rep["checks"]["no_static_plate"]["stats"]["plates"]["cold_open"].get("deferred"))


if __name__ == "__main__":
    unittest.main()
