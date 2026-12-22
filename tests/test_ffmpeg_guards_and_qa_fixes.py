#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression & unit tests for FFmpeg loop/duration guards, QA gate broll_frame_check alignment,
bandai-namco publisher policy, and channel made_for_kids defaults.
"""
from __future__ import annotations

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

import broll_frame_check  # noqa: E402
import ffmpeg_safe  # noqa: E402
import shift_left_preflight as preflight  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


class TestShiftLeftFfmpegLoopLint(unittest.TestCase):
    def test_rejects_unguarded_loop1_and_stream_loop_with_multi_input_filters(self) -> None:
        bad_py = '''
import subprocess
def render():
    subprocess.run([
        "ffmpeg", "-i", "aroll.mkv", "-loop", "1", "-i", "mask.png",
        "-filter_complex", "[0:v]split=2[b][l];[b][l][1:v]maskedmerge,format=yuv420p[out]",
        "-map", "[out]", "-shortest", "out.mp4",
    ])
'''
        errs_py = ffmpeg_safe.audit_ffmpeg_loop_safety_in_text(bad_py, kind="py", rel_path="bad.py")
        self.assertTrue(errs_py, "expected unguarded maskedmerge + -loop 1 -shortest to be flagged")
        self.assertIn("maskedmerge", errs_py[0])

        bad_py_aug = '''
def build(a, m, out):
    cmd = ["ffmpeg", "-y", "-i", a]
    cmd += ["-stream_loop", "-1", "-i", m]
    cmd.extend(["-filter_complex", "[0:v][1:v]overlay=0:0[v]", "-map", "[v]", "-shortest", out])
    return cmd
'''
        errs_aug = ffmpeg_safe.audit_ffmpeg_loop_safety_in_text(bad_py_aug, kind="py", rel_path="aug.py")
        self.assertTrue(errs_aug, "expected -stream_loop -1 + overlay without shortest=1/-t to be flagged")
        self.assertIn("overlay", errs_aug[0])

        bad_sh = '''#!/usr/bin/env bash
ffmpeg -v error -y -i aroll.mkv \\
  -loop 1 -i mask.png \\
  -filter_complex "[0:v][1:v]alphamerge[v]" \\
  -shortest out.mp4
'''
        errs_sh = ffmpeg_safe.audit_ffmpeg_loop_safety_in_text(bad_sh, kind="sh", rel_path="bad.sh")
        self.assertTrue(errs_sh, "expected bash -loop 1 + alphamerge without bounds to be flagged")
        self.assertIn("alphamerge", errs_sh[0])

    def test_rejects_misplaced_input_t_multifilter_partial_shortest_and_ast_edges(self) -> None:
        # -t before non-looped input 0 must NOT satisfy the loop on input 1
        err_t0 = ffmpeg_safe.check_command_loop_safety([
            "ffmpeg", "-t", "0.5", "-i", "aroll.mkv", "-loop", "1", "-i", "mask.png",
            "-filter_complex", "[0:v]split=2[b][s];[b][s][1:v]maskedmerge[out]", "-map", "[out]", "out.mp4",
        ])
        self.assertIsNotNone(err_t0)

        # Multi-filter chain where second stage (`blend`) lacks shortest=1/eof_action=endall
        err_multi = ffmpeg_safe.check_command_loop_safety([
            "ffmpeg", "-i", "a.mkv", "-loop", "1", "-i", "m.png",
            "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1[a];[a][1:v]blend=all_mode=screen[out]",
            "-map", "[out]", "out.mp4",
        ])
        self.assertIsNotNone(err_multi)
        self.assertIn("blend", err_multi)

        # maskedmerge does not support shortest=1 in FFmpeg 6.1, so without -t/-frames:v it must still be flagged
        err_mm = ffmpeg_safe.check_command_loop_safety([
            "ffmpeg", "-i", "a.mkv", "-loop", "1", "-i", "m.png",
            "-filter_complex", "[0:v][1:v][1:v]maskedmerge=shortest=1[out]", "-map", "[out]", "out.mp4",
        ])
        self.assertIsNotNone(err_mm)

        # Python AST: reassignment in same scope, `cmd = cmd + [...]`, and separate `fc` variable
        ast_edge_py = '''
def f(a, m, out1, out2):
    fc = "[0:v][1:v]overlay=0:0[v]"
    cmd = ["ffmpeg", "-i", a, "-loop", "1", "-i", m]
    cmd = cmd + ["-filter_complex", fc, "-map", "[v]", out1]
    cmd = ["ffmpeg", "-i", a, "-t", "1.0", "-i", m, "-vf", "scale=64:64", out2]
    return cmd
'''
        errs_ast = ffmpeg_safe.audit_ffmpeg_loop_safety_in_text(ast_edge_py, kind="py", rel_path="edge.py")
        self.assertEqual(len(errs_ast), 1, errs_ast)
        self.assertIn("overlay", errs_ast[0])

        # Bash: trailing escaped backslash `\\` is NOT a line continuation into the next statement
        bash_backslash = '''#!/usr/bin/env bash
echo foo\\\\
ffmpeg -i a.mkv -loop 1 -i m.png -filter_complex "[0:v][1:v]overlay=0:0[v]" -shortest out.mp4
'''
        errs_b = ffmpeg_safe.audit_ffmpeg_loop_safety_in_text(bash_backslash, kind="sh", rel_path="bs.sh")
        self.assertEqual(len(errs_b), 1, errs_b)

    def test_accepts_guarded_filter_and_duration_bounds(self) -> None:
        good_py = '''
def render():
    c1 = [
        "ffmpeg", "-i", "aroll.mkv", "-loop", "1", "-t", "10.0", "-i", "mask.png",
        "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1:eof_action=endall[out]",
        "-map", "[out]", "-t", "10.0", "out.mp4",
    ]
    c2 = [
        "ffmpeg", "-i", "aroll.mkv", "-loop", "1", "-i", "mask.png",
        "-filter_complex", "[0:v][1:v]blend=all_mode=screen:shortest=1[out]",
        "-map", "[out]", "out2.mp4",
    ]
    c3 = [
        "ffmpeg", "-loop", "1", "-i", "still.png", "-frames:v", "30",
        "-vf", "scale=1080:1920", "out3.mp4",
    ]
    return c1, c2, c3
'''
        errs = ffmpeg_safe.audit_ffmpeg_loop_safety_in_text(good_py, kind="py", rel_path="good.py")
        self.assertEqual(errs, [], errs)

        good_sh = '''#!/usr/bin/env bash
# comment mentioning ffmpeg -loop 1 maskedmerge should be ignored
ffmpeg -v error -y -i a.mkv -loop 1 -t 5 -i m.png \\
  -filter_complex "[0:v][1:v]overlay=0:0:eof_action=endall[v]" -t 5 out.mp4
'''
        errs_sh = ffmpeg_safe.audit_ffmpeg_loop_safety_in_text(good_sh, kind="sh", rel_path="good.sh")
        self.assertEqual(errs_sh, [], errs_sh)

    def test_repo_shift_left_preflight_passes_zero_false_positives(self) -> None:
        self.assertEqual(preflight.run_preflight(), [])


@unittest.skipUnless(HAVE_FF, "ffmpeg and ffprobe required")
class TestFfmpegSafeRuntime(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="vp-ffsafe-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_run_ffmpeg_safe_refuses_unguarded_command_before_spawn(self) -> None:
        with self.assertRaises(ffmpeg_safe.FFmpegGuardError):
            ffmpeg_safe.run_ffmpeg_safe([
                "ffmpeg", "-i", "in.mkv", "-loop", "1", "-i", "mask.png",
                "-filter_complex", "[0:v][1:v]maskedmerge[out]", "-shortest", "out.mp4",
            ])

    def test_run_ffmpeg_safe_timeout_raises(self) -> None:
        out = self.d / "slow.mp4"
        cmd = [
            "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=30:d=1",
            "-c:v", "libx264", "-preset", "ultrafast", str(out),
        ]
        with mock.patch("ffmpeg_safe.subprocess.run", side_effect=subprocess.TimeoutExpired(cmd, 0.5)) as mocked:
            with self.assertRaises(ffmpeg_safe.FFmpegTimeoutError):
                ffmpeg_safe.run_ffmpeg_safe(cmd, timeout=0.5)
        self.assertEqual(mocked.call_args.kwargs["timeout"], 0.5)

    def test_run_ffmpeg_safe_rejects_output_duration_exceeding_2x(self) -> None:
        out = self.d / "bloated.mp4"
        cmd = [
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=gray:s=64x64:r=30:d=3.0",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out),
        ]
        with self.assertRaises(ffmpeg_safe.FFmpegDurationError) as ctx:
            ffmpeg_safe.run_ffmpeg_safe(
                cmd,
                output_path=out,
                expected_duration_s=1.0,
                max_duration_ratio=2.0,
                timeout=30.0,
            )
        self.assertIn("exceeds 2x expected", str(ctx.exception))

    def test_apply_masked_still_both_modes_pixel_audio_and_resize_fidelity(self) -> None:
        vid = self.d / "aroll_red.mkv"
        mask = self.d / "mask_half.png"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "color=c=0xff0000:s=64x64:r=30:d=0.6",
            "-f", "lavfi", "-i", "sine=f=440:d=0.6",
            "-c:v", "ffv1", "-c:a", "pcm_s16le", str(vid),
        ], check=True)
        # Deliberately pass a 32x32 mask (half black, half white) to verify auto-scale + zero bleed
        m = np.zeros((32, 32), dtype=np.uint8)
        m[:, 16:] = 255
        Image.fromarray(m, mode="L").save(mask)

        for mode in ("alphamerge_overlay", "maskedmerge"):
            out = self.d / f"out_{mode}.mp4"
            res = ffmpeg_safe.apply_masked_still(
                vid, mask, out,
                boost_filter="eq=brightness=0.3:saturation=0.0",
                codec_args=("-c:v", "libx264", "-preset", "ultrafast", "-crf", "18"),
                mode=mode,
                timeout=30.0,
            )
            self.assertTrue(res.is_file())
            info = ffmpeg_safe.probe_video_info(res)
            self.assertLessEqual(abs(info["duration_s"] - 0.6), 0.1, f"{mode}: dur={info['duration_s']}")
            self.assertTrue(info["has_audio"], f"{mode}: expected audio stream to be preserved")

            png = self.d / f"frame0_{mode}.png"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(res), "-frames:v", "1", str(png)], check=True)
            rgb = np.asarray(Image.open(png).convert("RGB"))
            # Masked-out left half must stay pure saturated red with zero chroma/luma bleed
            self.assertGreater(int(rgb[32, 8, 0]), 220, f"{mode}: left R={rgb[32, 8]}")
            self.assertLess(int(rgb[32, 8, 1]), 25, f"{mode}: left G={rgb[32, 8]}")
            self.assertLess(int(rgb[32, 8, 2]), 25, f"{mode}: left B={rgb[32, 8]}")
            # Masked-in right half must be brightened & desaturated gray
            self.assertGreater(int(rgb[32, 56, 1]), 120, f"{mode}: right gray={rgb[32, 56]}")
            self.assertLess(abs(int(rgb[32, 56, 0]) - int(rgb[32, 56, 2])), 20, f"{mode}: right gray={rgb[32, 56]}")


@unittest.skipUnless(HAVE_FF, "ffmpeg and ffprobe required")
class TestBrollFrameCheckAndQaGateAlignment(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="vp-broll-qa-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def _make_clip(self, path: Path, *, dark: bool = False) -> None:
        rng = np.random.default_rng(7)
        frames = []
        yy, xx = np.mgrid[0:360, 0:640]
        for idx in range(3):
            if dark:
                base = (20 + ((xx + idx * 5) % 10)).astype(np.uint8)
                arr = np.stack([base, base, base], axis=-1)
            else:
                base = (80 + ((xx + idx * 35) % 100) + ((yy + idx * 20) % 40)).astype(np.uint8)
                arr = np.stack([base, np.roll(base, 12, axis=1), rng.integers(60, 140, (360, 640), dtype=np.uint8)], axis=-1)
            frames.append(arr)
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
             "-s", "640x360", "-r", "3", "-i", "-", "-c:v", "ffv1", str(path)],
            input=b"".join(f.tobytes() for f in frames),
            check=True,
        )

    def test_broll_frame_check_multi_file_and_json_cli(self) -> None:
        c1 = self.d / "pm_01.mkv"
        c2 = self.d / "pm_02.mkv"
        dark = self.d / "pm_dark.mkv"
        self._make_clip(c1, dark=False)
        self._make_clip(c2, dark=False)
        self._make_clip(dark, dark=True)
        self.assertIsNotNone(broll_frame_check)

        p_ok = subprocess.run(
            [sys.executable, str(REPO_ROOT / "shared/scripts/broll_fetch/broll_frame_check.py"),
             str(c1), str(c2), "--check-luma", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(p_ok.returncode, 0, p_ok.stdout + p_ok.stderr)
        data_ok = json.loads(p_ok.stdout)
        self.assertTrue(data_ok["ok"])
        self.assertEqual(data_ok["count"], 2)
        self.assertEqual(data_ok["failed"], [])

        p_fail = subprocess.run(
            [sys.executable, str(REPO_ROOT / "shared/scripts/broll_fetch/broll_frame_check.py"),
             str(c1), str(dark), "--check-luma", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(p_fail.returncode, 1, p_fail.stdout + p_fail.stderr)
        data_fail = json.loads(p_fail.stdout)
        self.assertFalse(data_fail["ok"])
        self.assertEqual(data_fail["failed"], [str(dark)])

    def test_qa_gate_sh_split_broll_luma_hud_end_to_end_pass_and_fail(self) -> None:
        vid = self.d / "clip.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=360x640:r=30:d=2",
            "-f", "lavfi", "-i", "sine=f=330:d=2,volume=0.3",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-ar", "48000", "-shortest", str(vid),
        ], check=True)
        pm1 = self.d / "pm_01.mkv"
        pm2 = self.d / "pm_02.mkv"
        pm_dark = self.d / "pm_dark.mkv"
        for p_ok_clip in (pm1, pm2):
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi",
                "-i", "testsrc=s=1280x720:r=24:d=1.2,scroll=h=0.04:v=0.02",
                "-c:v", "ffv1", str(p_ok_clip),
            ], check=True)
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-f", "lavfi",
            "-i", "color=c=#141414:s=1280x720:r=24:d=1.2",
            "-c:v", "ffv1", str(pm_dark),
        ], check=True)

        plan_ok = self.d / "plan_ok.json"
        plan_ok.write_text(json.dumps({
            "cold_open_s": 0.0,
            "duration_s": 2.0,
            "broll": [],
            "split_broll": [str(pm1), str(pm2)],
        }), encoding="utf-8")
        r_ok = subprocess.run(
            ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(vid), "360", "640", "30"],
            capture_output=True, text=True,
            env={**os.environ, "QA_PROFILE": "generic", "PLAN_JSON": str(plan_ok)},
        )
        self.assertIn("PASS split_broll_luma_hud", r_ok.stdout, r_ok.stdout + r_ok.stderr)

        plan_bad = self.d / "plan_bad.json"
        plan_bad.write_text(json.dumps({
            "cold_open_s": 0.0,
            "duration_s": 2.0,
            "broll": [],
            "split_broll": [str(pm1), str(pm_dark)],
        }), encoding="utf-8")
        r_bad = subprocess.run(
            ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(vid), "360", "640", "30"],
            capture_output=True, text=True,
            env={**os.environ, "QA_PROFILE": "generic", "PLAN_JSON": str(plan_bad)},
        )
        self.assertEqual(r_bad.returncode, 1, r_bad.stdout + r_bad.stderr)
        self.assertIn("FAIL split_broll_luma_hud", r_bad.stdout, r_bad.stdout + r_bad.stderr)

        many_bad = []
        for idx in range(7):
            p_dark = self.d / f"pm_dark_clip_name_{idx:02d}.mkv"
            shutil.copy2(pm_dark, p_dark)
            many_bad.append(str(p_dark))
        plan_many = self.d / "plan_many_bad.json"
        plan_many.write_text(json.dumps({
            "cold_open_s": 0.0, "duration_s": 2.0, "broll": [], "split_broll": many_bad,
        }), encoding="utf-8")
        r_many = subprocess.run(
            ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(vid), "360", "640", "30"],
            capture_output=True, text=True,
            env={**os.environ, "QA_PROFILE": "generic", "PLAN_JSON": str(plan_many)},
        )
        self.assertEqual(r_many.returncode, 1, r_many.stdout + r_many.stderr)
        for idx in range(7):
            self.assertIn(f"pm_dark_clip_name_{idx:02d}.mkv", r_many.stdout, r_many.stdout)


class TestPublisherPolicyAndChannelDefaults(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="vp-pub-pol-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_bandai_namco_policy_entry_and_publish_gate_subprocess(self) -> None:
        pol_path = REPO_ROOT / "skills/publish-gate/references/publisher-policies.json"
        data = json.loads(pol_path.read_text(encoding="utf-8"))
        by_id = {r["id"]: r for r in data["publishers"]}
        self.assertIn("bandai-namco", by_id)
        bn = by_id["bandai-namco"]
        self.assertEqual(bn["policy_url"], "https://www.bandainamcoent.co.jp/english/videopolicy/")
        self.assertEqual(bn["read_on"], "2026-12-17")
        self.assertEqual(bn["monetisation"], "allowed_via_named_method")
        self.assertIn("YouTube Partner Program", bn["named_methods"])
        self.assertIn("pac-man", bn["games"])
        self.assertTrue(bn["individual_only"])

        m = json.loads((REPO_ROOT / "skills/publish-gate/templates/publish_manifest.example.json").read_text(encoding="utf-8"))
        m["games"] = [{"title": "Pac-Man", "publisher": "bandai-namco", "individual_channel_confirmed": True}]
        mp = self.d / "manifest.json"
        mp.write_text(json.dumps(m), encoding="utf-8")

        gate = REPO_ROOT / "skills/publish-gate/scripts/publish_gate.py"
        r_pol = subprocess.run(
            [sys.executable, str(gate), str(mp), "--phase", "ingest", "--only", "rights.policy", "--today", "2026-12-18", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(r_pol.returncode, 0, r_pol.stdout + r_pol.stderr)
        res_pol = json.loads(r_pol.stdout)
        self.assertEqual([x for x in res_pol["results"] if x["status"] == "FAIL"], [])

        # Confirm publish_gate.py still rejects null made_for_kids when invoked
        r_kids = subprocess.run(
            [sys.executable, str(gate), str(mp), "--phase", "pre-delivery", "--only", "declarations.kids", "--today", "2026-12-18", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(r_kids.returncode, 1, r_kids.stdout + r_kids.stderr)
        res_kids = json.loads(r_kids.stdout)
        self.assertTrue(any(x["id"] == "declarations.kids.value" and x["status"] == "FAIL" for x in res_kids["results"]))

    def test_channel_defaults_documented_and_gate_still_requires_owner_confirmation(self) -> None:
        for rel in (
            "skills/brand-kit-manifest/templates/brand-kit.retro.example.json",
            "skills/brand-kit-manifest/templates/brand-kit.automatest.example.json",
        ):
            kit = json.loads((REPO_ROOT / rel).read_text(encoding="utf-8"))
            self.assertEqual(kit["publish"]["defaultMadeForKids"], "no", rel)

        ex = json.loads((REPO_ROOT / "skills/publish-gate/templates/publish_manifest.example.json").read_text(encoding="utf-8"))
        self.assertIsNone(ex["declarations"]["made_for_kids"]["value"])

    def test_doc_rules_present_within_budgets(self) -> None:
        agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("shared/scripts/ffmpeg_safe.py", agents)
        self.assertLessEqual(len(agents.splitlines()), 110)

        enc_card = (REPO_ROOT / "cards/aspects/encoding-delivery.md").read_text(encoding="utf-8")
        self.assertIn("shortest=1:eof_action=endall", enc_card)
        self.assertIn("shared/scripts/ffmpeg_safe.py", enc_card)

        cg_skill = (REPO_ROOT / "skills/colour-grade-node-chain/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("shared/scripts/ffmpeg_safe.py", cg_skill)
        self.assertIn("shortest=1:eof_action=endall", cg_skill)

        qa_skill = (REPO_ROOT / "skills/video-qa-gate/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("shared/scripts/ffmpeg_safe.py", qa_skill)

    def test_broll_frame_check_rejects_freeze_span_and_frozen_share(self) -> None:
        # 1) Moving clip passes freeze check
        moving = self.d / "broll_moving.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=1.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", str(moving),
        ], check=True)
        r_ok = broll_frame_check.check_broll_freeze(moving)
        self.assertTrue(r_ok["ok"], r_ok)

        # 2) Tail freeze > 0.35s fails check_broll_freeze
        tail_freeze = self.d / "broll_tail_freeze.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=1.0",
            "-f", "lavfi", "-i", "color=c=#204060:s=640x360:r=30:d=0.8",
            "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", str(tail_freeze),
        ], check=True)
        r_tail = broll_frame_check.check_broll_freeze(tail_freeze)
        self.assertFalse(r_tail["ok"], r_tail)
        self.assertGreater(r_tail["max_freeze_span_s"], 0.35)
        self.assertGreater(r_tail["frozen_pct"], 20.0)

        # 3) Multiple brief 0.25s stalls totaling > 20% frozen share fails check_broll_freeze even when each span <= 0.35s
        stutter = self.d / "broll_stutter.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=0.5",
            "-f", "lavfi", "-i", "color=c=#303030:s=640x360:r=30:d=0.27",
            "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=0.5",
            "-f", "lavfi", "-i", "color=c=#303030:s=640x360:r=30:d=0.27",
            "-filter_complex", "[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", str(stutter),
        ], check=True)
        r_stut = broll_frame_check.check_broll_freeze(stutter)
        self.assertFalse(r_stut["ok"], r_stut)
        self.assertGreater(r_stut["frozen_pct"], 20.0)

    def test_broll_split_panel_geometry_and_crop_zoom_cap(self) -> None:
        import broll_conform
        # Build 1920x1080 active pattern (>= 720p uncropped standard)
        src = self.d / "src_1080p.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30:d=1.2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", str(src),
        ], check=True)

        # Valid uncropped 1080p B-roll passes check_split_panel_geometry and check_broll_quality
        good_split = self.d / "good_1080p.mp4"
        broll_conform.conform_split_broll_clip(src, good_split, crop_zoom=1.0, duration_s=1.2)
        r_ok = broll_frame_check.check_split_panel_geometry(
            good_split, split_bottom_px=1060, source_size=(1920, 1080), crop_size=(1920, 1080)
        )
        self.assertTrue(r_ok["ok"], r_ok)
        self.assertEqual(r_ok["effective_zoom"], 1.0)

        # Cropped 1080x900 / 1080x860 panel-cropped B-roll fails uncropped >= 720p quality standard
        bad_900 = self.d / "bad_1080x900.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1080x900:r=30:d=1.0",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", str(bad_900),
        ], check=True)
        r_900 = broll_frame_check.check_split_panel_geometry(bad_900, split_bottom_px=1060)
        self.assertFalse(r_900["ok"], r_900)
        self.assertTrue(any("cropped" in x.lower() for x in r_900["reasons"]), r_900)

        # Any crop_zoom > 1.0 or sub-720p source fails cleanly
        r_zoom = broll_frame_check.check_split_panel_geometry(
            good_split, split_bottom_px=1060, source_size=(1920, 1080), crop_size=(640, 510)
        )
        self.assertFalse(r_zoom["ok"], r_zoom)
        with self.assertRaises(ValueError):
            broll_conform.build_split_conform_cmd(src, self.d / "x.mp4", src_w=1920, src_h=1080, crop_zoom=1.2)
        with self.assertRaises(ValueError):
            broll_conform.build_split_conform_cmd(src, self.d / "x.mp4", src_w=854, src_h=480, crop_zoom=1.0)

    def test_qa_gate_per_panel_freeze_scan_catches_masked_frozen_broll(self) -> None:
        # Composite 540x960 video: top presenter panel animates (testsrc2), bottom split panel is frozen solid navy!
        # Moving top panel + moving seam box would fool a full-frame freeze scan, but panel_freeze must FAIL.
        masked_vid = self.d / "masked_frozen_broll.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc2=s=540x530:r=30:d=2.5",
            "-f", "lavfi", "-i", "color=c=#102040:s=540x430:r=30:d=2.5",
            "-f", "lavfi", "-i", "sine=f=330:d=2.5,volume=0.2",
            "-filter_complex", "[0:v][1:v]vstack=inputs=2[v]",
            "-map", "[v]", "-map", "2:a",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-ar", "48000", "-shortest", str(masked_vid),
        ], check=True)
        plan = {
            "cold_open_s": 0.0,
            "duration_s": 2.5,
            "broll": [],
            "split_panel": "0:1060",
            "split_beats": "0.2:2.3",
        }
        plan_p = self.d / "plan_masked.json"
        plan_p.write_text(json.dumps(plan), encoding="utf-8")
        r_fail = subprocess.run(
            ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(masked_vid), "540", "960", "30"],
            capture_output=True, text=True,
            env={**os.environ, "QA_PROFILE": "generic", "PLAN_JSON": str(plan_p)},
        )
        self.assertEqual(r_fail.returncode, 1, r_fail.stdout + r_fail.stderr)
        self.assertIn("FAIL panel_freeze", r_fail.stdout, r_fail.stdout + r_fail.stderr)

        # When both panels animate, panel_freeze passes
        ok_vid = self.d / "both_moving.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y",
            "-f", "lavfi", "-i", "testsrc=s=540x960:r=30:d=2.5,scroll=h=0.02:v=0.01",
            "-f", "lavfi", "-i", "sine=f=330:d=2.5,volume=0.2",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
            "-c:a", "aac", "-ar", "48000", "-shortest", str(ok_vid),
        ], check=True)
        r_ok = subprocess.run(
            ["bash", str(REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh"), str(ok_vid), "540", "960", "30"],
            capture_output=True, text=True,
            env={**os.environ, "QA_PROFILE": "generic", "PLAN_JSON": str(plan_p)},
        )
        self.assertIn("PASS panel_freeze", r_ok.stdout, r_ok.stdout + r_ok.stderr)


class TestDirective3CodecDefaultsAndNostdin(unittest.TestCase):
    def test_masked_overlay_default_codec_follows_directive_3(self) -> None:
        hs = ffmpeg_safe.house_standards
        with (
            mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "0", "CHAOSCUT_STRICT_GPU": "1"}, clear=False),
            mock.patch.object(hs, "nvenc_available", return_value=False),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                ffmpeg_safe.build_masked_overlay_cmd("a.mkv", "m.png", "out.mp4", duration_s=1.0)
            self.assertIn("refusing silent CPU", str(ctx.exception))

        # Explicit allow_cpu_fallback=True permits CPU fallback cleanly
        with (
            mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "0", "CHAOSCUT_STRICT_GPU": "1"}, clear=False),
            mock.patch.object(hs, "nvenc_available", return_value=False),
        ):
            cmd_cpu = ffmpeg_safe.build_masked_overlay_cmd(
                "a.mkv", "m.png", "out.mp4", duration_s=1.0, allow_cpu_fallback=True
            )
            self.assertIn("libx264", cmd_cpu)

        # Explicit caller codec_args override always wins (and invalid fps still fails unconditionally)
        cmd_ov = ffmpeg_safe.build_masked_overlay_cmd(
            "a.mkv", "m.png", "out.mp4", duration_s=1.0, codec_args=("-c:v", "ffv1", "-level", "3")
        )
        self.assertIn("ffv1", cmd_ov)
        self.assertEqual(cmd_ov.count("-pix_fmt"), 1)
        for bad_fps in ("30/0", "30/-1", "0/0", True, "abc", 0):
            with self.assertRaises(ValueError, msg=f"Expected ValueError for fps={bad_fps!r}"):
                ffmpeg_safe.build_masked_overlay_cmd(
                    "a.mkv", "m.png", "out.mp4", duration_s=1.0, fps=bad_fps, codec_args=("-c:v", "ffv1")
                )
        # Default house encode args emit single -pix_fmt yuv420p and reject conflicting pix_fmt
        with (
            mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "0", "CHAOSCUT_STRICT_GPU": "1"}, clear=False),
            mock.patch.object(hs, "nvenc_available", return_value=False),
        ):
            cmd_def = ffmpeg_safe.build_masked_overlay_cmd("a.mkv", "m.png", "out.mp4", duration_s=1.0, allow_cpu_fallback=True)
            self.assertEqual(cmd_def.count("-pix_fmt"), 1)
            with self.assertRaises(ValueError):
                ffmpeg_safe.build_masked_overlay_cmd(
                    "a.mkv", "m.png", "out.mp4", duration_s=1.0, pix_fmt="yuv444p", allow_cpu_fallback=True
                )

    def test_core_pipeline_ffmpeg_calls_include_nostdin(self) -> None:
        import ast

        scripts = (
            "shared/scripts/prepare_episode_media.py",
            "shared/scripts/prepare_presenter_matte_v3.py",
            "shared/scripts/build_continuous_audio_bus.py",
            "shared/scripts/enhance_and_matte_presenter.py",
            "shared/scripts/episode_dag_runner.py",
            "shared/scripts/generate_cybernetic_zen_bgm.py",
            "shared/scripts/lossy_generation.py",
            "shared/scripts/check_bgm_stems.py",
            "shared/scripts/trim_clean_broll_no_logos.py",
            "shared/scripts/stream_matte.py",
            "shared/scripts/podcast_voice_isolator.py",
            "shared/scripts/rog_digital_twin_runner.py",
            "skills/temporal-denoise/scripts/character_video_denoise.py",
        )
        for rel in scripts:
            p = REPO_ROOT / rel
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            for node in ast.walk(tree):
                if isinstance(node, (ast.List, ast.Tuple)):
                    lits = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                    if "ffmpeg" in lits and "-h" not in lits:
                        self.assertIn("-nostdin", lits, msg=f"Missing -nostdin on ffmpeg cmd in {rel}:{node.lineno}")
                        if "-i" in lits:
                            self.assertLess(lits.index("-nostdin"), lits.index("-i"), msg=f"-nostdin after -i in {rel}:{node.lineno}")

    def test_swept_skill_ffmpeg_calls_include_nostdin_and_thread_caps(self) -> None:
        import ast
        import re

        swept_skills = (
            "skills/ambient-background-package/scripts/ambient_qa.py",
            "skills/ambient-background-package/scripts/check_ambient_render.py",
            "skills/anime-portrait-talking-rig/scripts/render.py",
            "skills/anime-portrait-talking-rig/scripts/words.py",
            "skills/aroll-edit-conform/scripts/build_edit.py",
            "skills/bgm-vocal-pocket-mix/scripts/dynamic_vocal_pocket.py",
            "skills/camera-moves/scripts/camera_qa.py",
            "skills/earshot-sfx/scripts/earshot_sfx.py",
            "skills/motion-sfx-transitions/scripts/mix_loudness_check.py",
            "skills/motion-sfx-transitions/scripts/sfx_align_check.py",
            "skills/motion-title-openers/scripts/opener_frames_check.py",
            "skills/no-source-documentary-broll/scripts/camera_move_check.py",
            "skills/pixel-transform-intro/scripts/pixel_transform.py",
            "skills/presenter-matting/scripts/refine_matte.py",
            "skills/presenter-matting/scripts/studio_camera_polish.py",
            "skills/remotion-vertical-short/scripts/alpha_compositor.py",
            "skills/remotion-vertical-short/scripts/direct_10bit_compositor.py",
            "skills/selfie-cam-restore/scripts/selfie_restore_qa.py",
            "skills/short-ending-freeze/scripts/lookaway_detect.py",
            "skills/speech-trim/scripts/render_trim.py",
            "skills/transcription/scripts/transcribe.py",
            "skills/video-qa-gate/scripts/bgm_under_voice.py",
            "skills/video-qa-gate/scripts/caption_contrast.py",
            "skills/video-qa-gate/scripts/caption_typography_check.py",
            "skills/video-qa-gate/scripts/edge_halo.py",
            "skills/video-qa-gate/scripts/jitter_gate.py",
            "skills/video-qa-gate/scripts/loop_seam_check.py",
            "skills/video-qa-gate/scripts/overlay_face_overlap.py",
            "skills/video-qa-gate/scripts/presenter_track.py",
            "skills/video-qa-gate/scripts/skinhue.py",
            "skills/video-qa-gate/scripts/sprite_motion_check.py",
            "skills/video-qa-gate/scripts/text_alignment.py",
            "skills/video-qa-gate/scripts/voiceqa.py",
            "skills/video-qa-gate/scripts/vqmetrics.py",
            "skills/voice-cleanup-loudness/scripts/dfn_denoise.py",
            "skills/word-captions-arabic-english/scripts/transcribe_words.py",
        )
        ff_re = re.compile(r"(?:^|[/\\])ffmpeg(?:\.exe)?$", re.IGNORECASE)

        def _is_ff_bin(tok: str) -> bool:
            return bool(ff_re.search(tok))

        def _seq_lits(node: ast.AST) -> list[str]:
            if isinstance(node, (ast.List, ast.Tuple)):
                out: list[str] = []
                for e in node.elts:
                    if isinstance(e, ast.Constant) and isinstance(e.value, str):
                        out.append(e.value)
                    elif isinstance(e, ast.Starred):
                        continue
                return out
            return []

        def _collect_parent_map(tree: ast.AST) -> dict[ast.AST, ast.AST]:
            pm: dict[ast.AST, ast.AST] = {}
            for parent in ast.walk(tree):
                for child in ast.iter_child_nodes(parent):
                    pm[child] = parent
            return pm

        def _is_argparse_default(node: ast.AST, pm: dict[ast.AST, ast.AST]) -> bool:
            cur = pm.get(node)
            return isinstance(cur, ast.keyword) and cur.arg == "default"

        def _check_tokens(rel: str, lineno: int, toks: list[str]) -> None:
            if not any(_is_ff_bin(t) for t in toks) or "-h" in toks:
                return
            self.assertIn("-nostdin", toks, msg=f"Missing -nostdin in {rel}:{lineno}: {toks}")
            if "-i" in toks:
                self.assertLess(
                    toks.index("-nostdin"), toks.index("-i"),
                    msg=f"-nostdin after -i in {rel}:{lineno}: {toks}",
                )
                self.assertIn("-threads", toks, msg=f"Missing -threads in {rel}:{lineno}: {toks}")
            for i, tok in enumerate(toks):
                if tok in ("-threads", "-filter_threads", "-filter_complex_threads") and i + 1 < len(toks):
                    val = toks[i + 1]
                    if val.isdigit():
                        self.assertGreaterEqual(int(val), 1, msg=f"{tok}={val} < 1 in {rel}:{lineno}")
                        self.assertLessEqual(int(val), 7, msg=f"{tok}={val} > 7 in {rel}:{lineno}")
            if "-vf" in toks or "-af" in toks:
                self.assertIn("-filter_threads", toks, msg=f"Missing -filter_threads in {rel}:{lineno}: {toks}")
                self.assertLess(toks.index("-filter_threads"), toks.index("-i"), msg=f"-filter_threads after -i in {rel}:{lineno}")
            if "-filter_complex" in toks or "-filter_complex_script" in toks:
                self.assertIn("-filter_complex_threads", toks, msg=f"Missing -filter_complex_threads in {rel}:{lineno}: {toks}")
                self.assertLess(toks.index("-filter_complex_threads"), toks.index("-i"), msg=f"-filter_complex_threads after -i in {rel}:{lineno}")

        for rel in swept_skills:
            p = REPO_ROOT / rel
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            pm = _collect_parent_map(tree)
            for node in ast.walk(tree):
                if isinstance(node, (ast.List, ast.Tuple)) and not _is_argparse_default(node, pm):
                    lits = _seq_lits(node)
                    if any(_is_ff_bin(t) for t in lits):
                        _check_tokens(rel, node.lineno, lits)

            # Check dynamic `cmd = [...]`, `cmd += [...]`, `cmd.extend([...])`, `cmd = cmd + [...]` sequences per scope.
            def _scan_stmts(stmts: list[ast.stmt], cmds: dict[str, tuple[int, list[str]]] | None = None) -> None:
                is_root = cmds is None
                if cmds is None:
                    cmds = {}
                for st in stmts:
                    if isinstance(st, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                        _scan_stmts(st.body, None)
                        continue
                    if isinstance(st, (ast.Assign, ast.AnnAssign)):
                        target = st.targets[0] if isinstance(st, ast.Assign) and len(st.targets) == 1 else (st.target if isinstance(st, ast.AnnAssign) else None)
                        val = st.value
                        if isinstance(target, ast.Name) and val is not None:
                            if isinstance(val, ast.BinOp) and isinstance(val.op, ast.Add) and isinstance(val.left, ast.Name) and val.left.id == target.id and target.id in cmds:
                                cmds[target.id] = (cmds[target.id][0], cmds[target.id][1] + _seq_lits(val.right))
                            else:
                                lits = _seq_lits(val)
                                if any(_is_ff_bin(t) for t in lits):
                                    if target.id in cmds:
                                        _check_tokens(rel, cmds[target.id][0], cmds[target.id][1])
                                    cmds[target.id] = (st.lineno, lits)
                    elif isinstance(st, ast.AugAssign) and isinstance(st.target, ast.Name) and st.target.id in cmds:
                        cmds[st.target.id] = (cmds[st.target.id][0], cmds[st.target.id][1] + _seq_lits(st.value))
                    elif isinstance(st, ast.Expr) and isinstance(st.value, ast.Call) and isinstance(st.value.func, ast.Attribute):
                        call = st.value
                        if call.func.attr == "extend" and isinstance(call.func.value, ast.Name) and call.func.value.id in cmds and call.args:
                            cmds[call.func.value.id] = (cmds[call.func.value.id][0], cmds[call.func.value.id][1] + _seq_lits(call.args[0]))
                    for attr in ("body", "orelse", "finalbody"):
                        sub = getattr(st, attr, None)
                        if isinstance(sub, list):
                            _scan_stmts(sub, cmds)
                    for h in getattr(st, "handlers", ()):
                        if isinstance(h.body, list):
                            _scan_stmts(h.body, cmds)
                if is_root:
                    for _name, (ln, toks) in cmds.items():
                        _check_tokens(rel, ln, toks)

            _scan_stmts(tree.body)


if __name__ == "__main__":
    unittest.main()
