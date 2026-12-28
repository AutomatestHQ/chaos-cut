#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for Issue #120: 2026-12-18 Production Retrospective & Owner Directives."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
sys.path.insert(0, str(REPO_ROOT / "shared/scripts/broll_fetch"))
sys.path.insert(0, str(REPO_ROOT / "skills/publish-gate/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/remotion-vertical-short/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/video-qa-gate/scripts"))

import alpha_compositor as alpha_comp  # noqa: E402
import broll_conform  # noqa: E402
import broll_frame_check as bfc  # noqa: E402
import embed_provenance  # noqa: E402
import episode_dag_runner as edr  # noqa: E402
import gdrive_episode_lifecycle as lifecycle  # noqa: E402
import house_standards  # noqa: E402
import lint_remotion_templates as lint_tpl  # noqa: E402
import pipeline_telemetry  # noqa: E402
import preflight_render  # noqa: E402
import produce_unified_episode as pue  # noqa: E402
import srtlib  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _make_moving_clip(path: Path, *, width: int, height: int, fps: int = 30, dur_s: float = 1.0) -> None:
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-f", "lavfi", "-i", f"testsrc2=s={width}x{height}:r={fps}:d={dur_s}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            str(path),
        ],
        check=True,
    )


class TestIssue120NvencHeadroomAndAlphaContract(unittest.TestCase):
    def test_nvenc_rate_cap_headroom_and_telemetry_snapshot(self) -> None:
        self.assertEqual(house_standards.encode_rate_cap(30), ["-maxrate", "11.8M", "-bufsize", "20M"])
        self.assertEqual(house_standards.encode_rate_cap(60), ["-maxrate", "15.8M", "-bufsize", "28M"])
        cpu_args = house_standards.resolve_final_encode_args(30, allow_cpu_fallback=True)
        joined = " ".join(cpu_args)
        self.assertIn("-color_range tv", joined)
        self.assertIn("-colorspace bt709", joined)
        self.assertIn("-maxrate 11.8M", joined)
        snap = pipeline_telemetry.snapshot_active_house_settings()["encode"]
        self.assertEqual(snap["final_maxrate_30fps"], "11.8M")
        self.assertEqual(snap["final_bufsize_30fps"], "20M")

    def test_render_short_asserts_yuva_overlay_and_exports_remotion_public(self) -> None:
        src = (REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        self.assertIn("RAW_MOV", src)
        self.assertIn("--pixel-format=yuva444p10le", src)
        self.assertIn('[[ "$OV_PIX" != yuva* ]]', src)
        self.assertIn('export REMOTION_PUBLIC="$REMOTION_DIR/public"', src)

    def test_structural_alpha_templates_accept_custom_presenter_frame_and_reject_freeze(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td) / "remotion"
            (rdir / "src").mkdir(parents=True)
            pf_canon = (REPO_ROOT / "skills/presenter-framing-vertical/templates/PresenterFrame.tsx").read_text(encoding="utf-8")
            sh_canon = (REPO_ROOT / "skills/remotion-vertical-short/templates/Short.tsx").read_text(encoding="utf-8")

            # Custom benign comment in PresenterFrame.tsx must pass structural check
            (rdir / "src/PresenterFrame.tsx").write_text("// Episode customization\n" + pf_canon, encoding="utf-8")
            (rdir / "src/Short.tsx").write_text("// Motion pack\n" + sh_canon, encoding="utf-8")
            ok, reason = alpha_comp.verify_alpha_templates(rdir)
            self.assertTrue(ok, reason)
            self.assertIn("structural", reason)

            # Adding freeze tokens to PresenterFrame.tsx or Short.tsx must fail closed
            (rdir / "src/PresenterFrame.tsx").write_text(pf_canon + "\n// <Freeze frame={10} />\n", encoding="utf-8")
            ok_bad, why_bad = alpha_comp.verify_alpha_templates(rdir)
            self.assertFalse(ok_bad)
            self.assertIn("diverges", why_bad)

            (rdir / "src/PresenterFrame.tsx").write_text(pf_canon, encoding="utf-8")
            (rdir / "src/Short.tsx").write_text(sh_canon + "\n<Freeze frame={5} />\n", encoding="utf-8")
            ok_s_freeze, _ = alpha_comp.verify_alpha_templates(rdir)
            self.assertFalse(ok_s_freeze, "Short.tsx with <Freeze must fail closed")

            # Dropping the runtime freezeStill/freezeAlpha/freezeAtFrame throw guard from Short.tsx must fail closed
            sh_no_guard = sh_canon.replace("if (rawShot.freezeStill != null || rawShot.freezeAlpha != null || rawShot.freezeAtFrame !== undefined)", "if (false)")
            (rdir / "src/Short.tsx").write_text(sh_no_guard, encoding="utf-8")
            ok_s_noguard, _ = alpha_comp.verify_alpha_templates(rdir)
            self.assertFalse(ok_s_noguard, "Short.tsx without runtime freeze guard must fail closed")


@unittest.skipUnless(HAVE_FF, "ffmpeg required")
class TestIssue120BrollUncroppedAnd720pStandard(unittest.TestCase):
    def test_uncropped_contain_contract_in_templates_and_skills(self) -> None:
        self.assertEqual(lint_tpl.lint_templates(REPO_ROOT), [])
        short_tsx = (REPO_ROOT / "skills/remotion-vertical-short/templates/Short.tsx").read_text(encoding="utf-8")
        self.assertIn('objectFit: "contain"', short_tsx)
        self.assertNotIn('objectFit: "cover"', short_tsx)
        auto_short = (REPO_ROOT / "shared/remotion/AutomatestShortComposition.tsx").read_text(encoding="utf-8")
        self.assertIn('objectFit: "contain"', auto_short)
        cut_sh = (REPO_ROOT / "skills/broll-fair-use-sourcing/scripts/cut_broll.sh").read_text(encoding="utf-8")
        self.assertIn("height>=${MIN_H}", cut_sh)
        self.assertNotIn("flags=neighbor", cut_sh)
        trim_py = (REPO_ROOT / "shared/scripts/trim_clean_broll_no_logos.py").read_text(encoding="utf-8")
        self.assertIn("import house_standards", trim_py)
        self.assertNotIn("scale=2150:1210", trim_py)

    def test_broll_quality_gate_enforces_720p_and_rejects_cropped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            hd_720 = d / "hd_720p.mp4"
            hd_43 = d / "hd_960x720.mp4"
            sd_480 = d / "sd_480p.mp4"
            cropped_900 = d / "cropped_1080x900.mp4"
            low_fps = d / "low_fps.mp4"

            _make_moving_clip(hd_720, width=1280, height=720, fps=30, dur_s=1.0)
            _make_moving_clip(hd_43, width=960, height=720, fps=24, dur_s=1.0)
            _make_moving_clip(sd_480, width=854, height=480, fps=30, dur_s=1.0)
            _make_moving_clip(cropped_900, width=1080, height=900, fps=30, dur_s=1.0)
            _make_moving_clip(low_fps, width=1280, height=720, fps=15, dur_s=1.0)

            self.assertTrue(bfc.check_broll_quality(hd_720)["ok"])
            self.assertTrue(bfc.check_broll_quality(hd_43)["ok"])

            r_sd = bfc.check_broll_quality(sd_480)
            self.assertFalse(r_sd["ok"])
            self.assertTrue(any("720p" in x for x in r_sd["reasons"]), r_sd)

            r_crop = bfc.check_broll_quality(cropped_900)
            self.assertFalse(r_crop["ok"])
            self.assertTrue(any("cropped" in x.lower() for x in r_crop["reasons"]), r_crop)

            r_fps = bfc.check_broll_quality(low_fps)
            self.assertFalse(r_fps["ok"])
            self.assertTrue(any("fps" in x.lower() for x in r_fps["reasons"]), r_fps)

            # broll_conform preserves uncropped framing (contain + pad, never crop) and rejects <720p video sources
            cmd = broll_conform.build_conform_cmd(hd_720, d / "out.mp4", duration_s=1.0, allow_cpu_fallback=True)
            cmd_str = " ".join(cmd)
            self.assertIn("force_original_aspect_ratio=decrease", cmd_str)
            self.assertNotIn("crop=", cmd_str)
            with self.assertRaises(ValueError):
                broll_conform.build_conform_cmd(sd_480, d / "out_sd.mp4", duration_s=1.0, allow_cpu_fallback=True)
            with self.assertRaises(ValueError):
                broll_conform.build_conform_cmd(hd_720, d / "out_portrait.mp4", duration_s=1.0, allow_cpu_fallback=True, src_w=640, src_h=720)

            # Custom min_bitrate_bps threshold must be honored directly
            r_bps = bfc.check_broll_quality(hd_720, min_bitrate_bps=50_000_000)
            self.assertFalse(r_bps["ok"])
            self.assertTrue(any("bitrate" in x.lower() for x in r_bps["reasons"]), r_bps)

            # preflight_render must fail on unresolved planned B-roll instead of skipping
            pref = d / "ep_miss"
            pref.with_suffix(".overlays.json").write_text(
                json.dumps([{"id": "o1", "kind": "badge", "box": {"x": 100, "y": 300, "w": 200, "h": 60}}]),
                encoding="utf-8",
            )
            pref.with_suffix(".captions.json").write_text("[]", encoding="utf-8")
            pref.with_suffix(".plan.json").write_text(json.dumps({
                "cold_open_s": 3.2,
                "duration_s": 5.0,
                "broll": [{"src": "broll/missing.mp4", "t0": 3.2, "t1": 4.2}],
                "presenter": [],
            }), encoding="utf-8")
            geom = preflight_render.check_plan_and_geometry(pref, export=False)
            self.assertFalse(geom["ok"], geom)
            self.assertFalse(geom["checks"]["broll_quality"]["ok"])

    def test_qa_gate_resolves_plan_broll_and_fails_sub720p_broll(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            pub = d / "public"
            (pub / "broll").mkdir(parents=True)
            bad_broll = pub / "broll/bad_480.mp4"
            _make_moving_clip(bad_broll, width=854, height=480, fps=30, dur_s=1.0)

            final_mp4 = d / "final.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc2=s=540x960:r=30:d=1.5",
                    "-f", "lavfi", "-i", "sine=f=440:d=1.5,volume=0.2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                    "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-c:a", "aac", "-ar", "48000", "-shortest", str(final_mp4),
                ],
                check=True,
            )
            plan_json = d / "plan.json"
            plan_json.write_text(
                json.dumps({
                    "cold_open_s": 0.0,
                    "duration_s": 1.5,
                    "hook_text_frame0": "hook",
                    "broll": [{"src": "broll/bad_480.mp4", "t0": 0.2, "t1": 1.2}],
                    "presenter": [{"layout": "split", "t0": 0.0, "t1": 1.5, "zoom_max": 1.0}],
                    "end_card": [{"t0": 1.0, "t1": 1.5}],
                    "last_caption_t1": 1.0,
                    "split_panel": "0:1060",
                    "split_beats": "0.0:1.5",
                }),
                encoding="utf-8",
            )
            env = {
                **os.environ,
                "QA_PROFILE": "generic",
                "PLAN_JSON": str(plan_json),
                "REMOTION_PUBLIC": str(pub),
            }
            proc = subprocess.run(
                ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(final_mp4), "540", "960", "30"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("FAIL split_broll_luma_hud", proc.stdout)

            # Unresolved planned B-roll path must also FAIL (never silently skip)
            plan_missing = d / "plan_missing.json"
            plan_missing.write_text(
                json.dumps({
                    "cold_open_s": 0.0,
                    "duration_s": 1.5,
                    "hook_text_frame0": "hook",
                    "broll": [{"src": "broll/does_not_exist.mp4", "t0": 0.2, "t1": 1.2}],
                    "presenter": [{"layout": "split", "t0": 0.0, "t1": 1.5, "zoom_max": 1.0}],
                    "end_card": [{"t0": 1.0, "t1": 1.5}],
                    "last_caption_t1": 1.0,
                }),
                encoding="utf-8",
            )
            proc_miss = subprocess.run(
                ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(final_mp4), "540", "960", "30"],
                env={**env, "PLAN_JSON": str(plan_missing)},
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_miss.returncode, 0, proc_miss.stdout + proc_miss.stderr)
            self.assertIn("FAIL split_broll_luma_hud", proc_miss.stdout)


@unittest.skipUnless(HAVE_FF, "ffmpeg required")
class TestIssue120ZeroPresenterFreezeGate(unittest.TestCase):
    def test_qa_gate_fails_frozen_presenter_frames_and_passes_moving(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            frozen_vid = d / "frozen_pres.mp4"
            moving_vid = d / "moving_pres.mp4"
            # Top presenter panel frozen solid color, bottom moving -> full-frame freeze doesn't trigger, presenter_zero_freeze MUST fail!
            subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=#223344:s=540x530:r=30:d=2.0",
                    "-f", "lavfi", "-i", "testsrc2=s=540x430:r=30:d=2.0",
                    "-f", "lavfi", "-i", "sine=f=440:d=2.0,volume=0.2",
                    "-filter_complex", "[0:v][1:v]vstack=inputs=2[v]",
                    "-map", "[v]", "-map", "2:a",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                    "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-c:a", "aac", "-ar", "48000", "-shortest", str(frozen_vid),
                ],
                check=True,
            )
            subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=s=540x960:r=30:d=2.0,scroll=h=0.02:v=0.01",
                    "-f", "lavfi", "-i", "sine=f=440:d=2.0,volume=0.2",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                    "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-c:a", "aac", "-ar", "48000", "-shortest", str(moving_vid),
                ],
                check=True,
            )
            plan_json = d / "plan.json"
            plan_json.write_text(
                json.dumps({
                    "cold_open_s": 0.0,
                    "duration_s": 2.0,
                    "hook_text_frame0": "hook",
                    "broll": [],
                    "presenter": [{"layout": "split", "t0": 0.0, "t1": 2.0, "zoom_max": 1.0}],
                    "end_card": [{"t0": 1.5, "t1": 2.0}],
                    "last_caption_t1": 1.5,
                    "split_panel": "0:1060",
                    "split_beats": "0.0:2.0",
                }),
                encoding="utf-8",
            )
            env = {**os.environ, "QA_PROFILE": "generic", "PLAN_JSON": str(plan_json)}
            r_bad = subprocess.run(
                ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(frozen_vid), "540", "960", "30"],
                env=env, capture_output=True, text=True,
            )
            self.assertNotEqual(r_bad.returncode, 0, r_bad.stdout)
            self.assertIn("FAIL presenter_zero_freeze", r_bad.stdout)

            r_ok = subprocess.run(
                ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(moving_vid), "540", "960", "30"],
                env=env, capture_output=True, text=True,
            )
            self.assertIn("PASS presenter_zero_freeze", r_ok.stdout, r_ok.stdout + r_ok.stderr)

    def test_qa_gate_alpha_masked_frozen_presenter_fails_over_animated_bg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            comp_vid = d / "frozen_fg_animated_bg.mp4"
            alpha_vid = d / "alpha.mov"
            # Full-frame has an animated scrolling background outside center presenter silhouette,
            # while the presenter foreground box (x=135..405, y=100..500) is frozen solid!
            subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=s=540x960:r=30:d=2.0,scroll=h=0.03:v=0.02",
                    "-f", "lavfi", "-i", "sine=f=440:d=2.0,volume=0.2",
                    "-vf", "drawbox=x=135:y=100:w=270:h=400:color=#335577:t=fill",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                    "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                    "-c:a", "aac", "-ar", "48000", "-shortest", str(comp_vid),
                ],
                check=True,
            )
            subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=black:s=540x960:r=30:d=2.0",
                    "-vf", "format=rgba,drawbox=x=135:y=100:w=270:h=400:color=white@1.0:t=fill,geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='r(X,Y)'",
                    "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", str(alpha_vid),
                ],
                check=True,
            )
            plan_json = d / "plan.json"
            plan_json.write_text(
                json.dumps({
                    "cold_open_s": 0.0,
                    "duration_s": 2.0,
                    "hook_text_frame0": "hook",
                    "broll": [],
                    "presenter": [{"layout": "presenter", "t0": 0.0, "t1": 2.0, "zoom_max": 1.0}],
                    "end_card": [{"t0": 1.5, "t1": 2.0}],
                    "last_caption_t1": 1.5,
                }),
                encoding="utf-8",
            )
            proc = subprocess.run(
                ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(comp_vid), "540", "960", "30"],
                env={**os.environ, "QA_PROFILE": "generic", "PLAN_JSON": str(plan_json), "ALPHA_VIDEO": str(alpha_vid)},
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertIn("FAIL presenter_zero_freeze", proc.stdout, proc.stdout + proc.stderr)

            # Also verify real production luma-matte ALPHA_VIDEO (yuv420p, no alpha plane) masks properly
            luma_alpha = d / "alpha_luma.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=black:s=540x960:r=30:d=2.0",
                    "-vf", "drawbox=x=135:y=100:w=270:h=400:color=white:t=fill",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", str(luma_alpha),
                ],
                check=True,
            )
            proc_luma = subprocess.run(
                ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(comp_vid), "540", "960", "30"],
                env={**os.environ, "QA_PROFILE": "generic", "PLAN_JSON": str(plan_json), "ALPHA_VIDEO": str(luma_alpha)},
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_luma.returncode, 0, proc_luma.stdout + proc_luma.stderr)
            self.assertIn("FAIL presenter_zero_freeze", proc_luma.stdout, proc_luma.stdout + proc_luma.stderr)


class TestIssue120CliErgonomicsDriveRenameAndRetroWiring(unittest.TestCase):
    @unittest.skipUnless(HAVE_FF, "ffmpeg required")
    def test_embed_provenance_flags_and_srtlib_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            inp = d / "in.mp4"
            out = d / "out.mp4"
            _make_moving_clip(inp, width=320, height=240, fps=30, dur_s=0.5)
            rc = embed_provenance.main(["embed", "--in", str(inp), "--out", str(out)])
            self.assertEqual(rc, 0)
            self.assertEqual(embed_provenance.main(["verify", "--file", str(out)]), 0)

            srt_p = d / "test.srt"
            srtlib.write_srt([srtlib.Cue(0.0, 1.5, "مرحبا")], srt_p)
            self.assertEqual(srtlib.main(["check", str(srt_p), "--duration", "2.0"]), 0)

    def test_rclone_nested_folder_done_rename_fallback(self) -> None:
        client = lifecycle.RcloneDriveClient(remote="gdrive:")
        calls: list[list[str]] = []

        def fake_rclone(args: list[str], *, timeout: int = 300):
            calls.append(args)
            if args[:2] == ["lsjson", "-R"]:
                return subprocess.CompletedProcess(
                    args, 0,
                    stdout=json.dumps([
                        {"ID": "1AbcNestedFolder123", "Name": "Episode Title", "Path": "2026-12/Episode Title", "IsDir": True},
                    ]),
                    stderr="",
                )
            return subprocess.CompletedProcess(args, 0, stdout="", stderr="")

        with mock.patch.object(client, "_rest_client", side_effect=RuntimeError("OAuth HTTP 400")), \
             mock.patch.object(client, "_run_rclone", side_effect=fake_rclone):
            res = client.prefix_folder_name("1AbcNestedFolder123")
        self.assertTrue(res["changed"])
        self.assertEqual(res["name"], "(Done) Episode Title")
        self.assertEqual(res["path"], "2026-12/(Done) Episode Title")
        self.assertIn(["moveto", "gdrive:2026-12/Episode Title", "gdrive:2026-12/(Done) Episode Title"], calls)

    def test_episode_dag_runner_and_unified_plan_wire_retrospective(self) -> None:
        spec = edr.build_dag_spec("ep-test", Path("/tmp/pack"), Path("/tmp/work"))
        self.assertIn("post_delivery_retro", spec["lanes"])
        scripts = [step["id"] for step in spec["lanes"]["post_delivery_retro"]]
        self.assertEqual(scripts, ["retro_check", "retro_trend"])

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            pack = d / "pack"
            (pack / "remotion/public/data").mkdir(parents=True)
            (pack / "remotion/public/brand").mkdir(parents=True)
            (pack / "audio").mkdir(parents=True)
            (pack / "episode/data").mkdir(parents=True)
            (d / "ep/episode/data").mkdir(parents=True)
            cfg = {"driveSourceFilename": "take.mp4", "gameTitleEn": "Pac-Man"}
            (pack / "episode/data/episode_config.json").write_text(json.dumps(cfg), encoding="utf-8")
            pl = pue.build_unified_v2_execution_plan("nonexistent", pack, stack="native")
            self.assertTrue(pl["retrospectiveGate"]["mandatory"])

            # Explicit nonexistent --retro-yaml must fail closed even when require_retro=False
            (pack / "remotion/src").mkdir(parents=True, exist_ok=True)
            (pack / "work").mkdir(exist_ok=True)
            with self.assertRaises(FileNotFoundError):
                edr.run_episode_pack(
                    pack, d / "work", episode_slug="nonexistent",
                    dry_run=True, skip_workstation_preflight=True, allow_cpu_fallback=True,
                    retro_yaml=d / "does_not_exist.yaml", require_retro=False,
                )
            self.assertTrue(pl["retrospectiveGate"]["checkScript"].endswith("retro_check.py"))

    def test_storyboard_frame_boundary_truncation_guard_issue_125(self) -> None:
        # 1213/30 = 40.433333 -> floor(40.433333 * 30 + 1e-6) = 1212 < 1213 (FAIL); 40.434 -> 1213 (PASS)
        self.assertEqual(lint_tpl.frames_floor(40.433333, 30), 1212)
        self.assertEqual(lint_tpl.frames_floor(40.434, 30), 1213)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            bad_sb = d / "bad_trunc.json"
            bad_sb.write_text(json.dumps({
                "speech_frames": 1213,
                "shots": [
                    {"from": 0, "to": 40.433333, "layout": "presenter", "src": "aroll.mp4"},
                    {"from": 40.433333, "to": 42.5, "layout": "endcard"},
                ],
                "sfx": [],
            }), encoding="utf-8")
            errs_bad = lint_tpl.lint_storyboard(bad_sb, fps=30, aroll_frames=1215)
            self.assertTrue(any("endcard" in e and "1212 < speech_frames 1213" in e for e in errs_bad), errs_bad)

            good_sb = d / "good_round.json"
            good_sb.write_text(json.dumps({
                "speech_frames": 1213,
                "shots": [
                    {"from": 0, "to": 40.434, "layout": "presenter", "src": "aroll.mp4"},
                    {"from": 40.434, "to": 42.5, "layout": "endcard"},
                ],
                "sfx": [],
            }), encoding="utf-8")
            self.assertEqual(lint_tpl.lint_storyboard(good_sb, fps=30, aroll_frames=1215), [])

            # Adjacent gap / overlap and aroll_studio overflow must fail closed
            gap_sb = d / "gap.json"
            gap_sb.write_text(json.dumps({
                "speech_frames": 1213,
                "shots": [
                    {"from": 0, "to": 10.0, "layout": "presenter", "src": "aroll.mp4"},
                    {"from": 10.1, "to": 40.434, "layout": "presenter", "src": "aroll.mp4"},
                    {"from": 40.434, "to": 42.5, "layout": "endcard"},
                ],
                "sfx": [],
            }), encoding="utf-8")
            errs_gap = lint_tpl.lint_storyboard(gap_sb, fps=30, aroll_frames=1210)
            self.assertTrue(any("gap" in e for e in errs_gap), errs_gap)
            self.assertTrue(any("aroll_studio" in e for e in errs_gap), errs_gap)


if __name__ == "__main__":
    unittest.main()
