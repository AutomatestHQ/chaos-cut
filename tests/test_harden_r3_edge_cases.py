#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for WS-CC-4 (#219, #199, #144 non-DSP): LGPL lutyuv, thread budget, VRAM boundaries, U+2014, gpusched/gpu_gate validation, voice_chain hygiene."""
from __future__ import annotations

import ast
import inspect
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import ffmpeg_safe  # noqa: E402
import house_standards  # noqa: E402
import pipeline_telemetry as pt  # noqa: E402

GPUSCHED = REPO_ROOT / "skills/gpu-watch/bin/gpusched"
GPU_GATE = REPO_ROOT / "skills/gpu-watch/scripts/gpu_gate.sh"
VOICE_CHAIN = REPO_ROOT / "skills/voice-cleanup-loudness/scripts/voice_chain.sh"


class TestFfmpegSafeLgplAndThreads(unittest.TestCase):
    def test_zero_gpl_eq_defaults_in_ffmpeg_safe(self) -> None:
        src = (REPO_ROOT / "shared/scripts/ffmpeg_safe.py").read_text(encoding="utf-8")
        self.assertNotIn("eq=brightness", src)
        self.assertNotRegex(src, r"""["']eq=""")
        self.assertIn("lutyuv=", ffmpeg_safe.DEFAULT_BOOST_FILTER)
        sig_build = inspect.signature(ffmpeg_safe.build_masked_overlay_cmd)
        sig_apply = inspect.signature(ffmpeg_safe.apply_masked_still)
        self.assertNotIn("eq=", str(sig_build.parameters["boost_filter"].default))
        self.assertNotIn("eq=", str(sig_apply.parameters["boost_filter"].default))
        self.assertEqual(sig_build.parameters["boost_filter"].default, ffmpeg_safe.DEFAULT_BOOST_FILTER)
        self.assertEqual(sig_apply.parameters["boost_filter"].default, ffmpeg_safe.DEFAULT_BOOST_FILTER)

    def test_concurrent_thread_budget_and_t_before_i_loop_safety(self) -> None:
        for mode in ("alphamerge_overlay", "maskedmerge"):
            cmd = ffmpeg_safe.build_masked_overlay_cmd(
                "in.mkv", "mask.png", "out.mp4",
                duration_s=2.0, fps="30/1", size=(320, 180),
                codec_args=("-c:v", "ffv1", "-level", "3"),
                mode=mode,
            )
            self.assertEqual(cmd[:3], ["nice", "-n", "10"])
            self.assertIn("-nostdin", cmd)
            self.assertLess(cmd.index("-nostdin"), cmd.index("-i"))
            thread_total = 0
            for idx, tok in enumerate(cmd):
                if tok in ("-threads", "-filter_complex_threads", "-filter_threads"):
                    val = int(cmd[idx + 1])
                    self.assertGreaterEqual(val, 1)
                    self.assertLessEqual(val, 7)
                    thread_total += val
            self.assertLessEqual(thread_total, 7, f"{mode} concurrent thread sum {thread_total} > 7: {cmd}")
            self.assertIsNone(ffmpeg_safe.check_command_loop_safety(cmd))
            loop_idx = cmd.index("-loop")
            t_indices = [i for i, t in enumerate(cmd) if t == "-t"]
            mask_i_idx = [i for i, t in enumerate(cmd) if t == "-i"][1]
            self.assertTrue(any(loop_idx < ti < mask_i_idx for ti in t_indices), f"-t missing before looped -i: {cmd}")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe required")
    def test_default_lutyuv_boost_filter_renders_valid_pixels(self) -> None:
        with tempfile.TemporaryDirectory(prefix="r3-lutyuv-") as td:
            d = Path(td)
            vid = d / "in.mkv"
            mask = d / "mask.png"
            out = d / "out.mkv"
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
                 "-i", "color=c=0x202020:s=64x64:r=30:d=0.2",
                 "-c:v", "ffv1", "-pix_fmt", "yuv420p", str(vid)],
                check=True, timeout=30,
            )
            subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi",
                 "-i", "color=c=white:s=64x64:d=0.1", "-frames:v", "1", str(mask)],
                check=True, timeout=30,
            )
            cmd = ffmpeg_safe.build_masked_overlay_cmd(
                vid, mask, out, duration_s=0.2, fps="30/1", size=(64, 64),
                codec_args=("-c:v", "ffv1", "-level", "3"), mode="alphamerge_overlay",
            )
            ffmpeg_safe.run_ffmpeg_safe(cmd, output_path=out, expected_duration_s=0.2, timeout=30)
            in_y = subprocess.check_output(
                ["ffmpeg", "-nostdin", "-v", "error", "-i", str(vid), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                timeout=15,
            )[0]
            out_y = subprocess.check_output(
                ["ffmpeg", "-nostdin", "-v", "error", "-i", str(out), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                timeout=15,
            )[0]
            self.assertGreater(out_y, in_y)


class TestPipelineTelemetryVramBoundaries(unittest.TestCase):
    def test_unrounded_boundary_and_no_negative_zero(self) -> None:
        guard = float(house_standards.vram_limits()["guard_mib"])
        cases = (
            (guard - 0.04, False),
            (guard, False),
            (guard + 0.04, True),
        )
        with mock.patch.object(pt.shutil, "which", return_value="/usr/bin/nvidia-smi"):
            for used, want_exceeded in cases:
                proc = subprocess.CompletedProcess(["nvidia-smi"], 0, f"50, {used}, 6144, 60\n", "")
                with mock.patch.object(pt.subprocess, "run", return_value=proc):
                    smp = pt.StageResourceSampler(compute_backend="gpu")
                    smp.sample()
                    s = smp.summary()
                self.assertEqual(s["vram_guard_mib"], guard)
                self.assertEqual(s["vram_guard_exceeded"], want_exceeded, f"used={used}")
                self.assertNotEqual(str(s["vram_headroom_mib"]), "-0.0")
                with tempfile.TemporaryDirectory(prefix="r3-pt-") as td:
                    rep = Path(td) / "ep.debug_report.json"
                    rec = pt.PipelineTelemetryRecorder(rep, episode_slug="ep-boundary")
                    rec.record_stage("matte", duration_s=1.0, backend="birefnet", compute_backend="gpu", resources=s)
                    rec.save()
                    md = rep.with_suffix(".md").read_text(encoding="utf-8")
                    self.assertNotIn("-0.0 MiB", md)
                    if want_exceeded:
                        self.assertIn("[GUARD EXCEEDED]", md)
                    else:
                        self.assertNotIn("[GUARD EXCEEDED]", md)

        # Direct _recompute_total() path with raw peak_vram_mib (no precomputed vram_guard_exceeded)
        with tempfile.TemporaryDirectory(prefix="r3-pt-raw-") as td:
            rep = Path(td) / "raw.debug_report.json"
            rec = pt.PipelineTelemetryRecorder(rep, episode_slug="ep-raw")
            rec.record_stage(
                "matte", duration_s=1.0, backend="birefnet", compute_backend="gpu",
                resources={"peak_vram_mib": guard + 0.04},
            )
            rec.save()
            payload = json.loads(rep.read_text(encoding="utf-8"))
            self.assertTrue(payload["resource_summary"]["vram_guard_exceeded"])
            self.assertNotEqual(str(payload["resource_summary"]["vram_headroom_mib"]), "-0.0")
            self.assertNotIn("-0.0 MiB", rep.with_suffix(".md").read_text(encoding="utf-8"))


class TestActiveDocsNoEmDash(unittest.TestCase):
    def test_no_u2014_or_html_mdash_in_active_docs(self) -> None:
        doc_paths = [REPO_ROOT / "AGENTS.md", REPO_ROOT / "README.md", REPO_ROOT / "SKILL.md"]
        doc_paths.extend(sorted((REPO_ROOT / "cards").rglob("*.md")))
        doc_paths.extend(sorted((REPO_ROOT / "skills").glob("*/SKILL.md")))
        hits: list[str] = []
        for p in doc_paths:
            if not p.is_file():
                continue
            for idx, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if "\u2014" in line or "&mdash;" in line or "&#8212;" in line or "&#x2014;" in line:
                    hits.append(f"{p.relative_to(REPO_ROOT)}:{idx}")
        self.assertEqual(hits, [], f"Found U+2014 / HTML mdash in active docs: {hits}")


class TestSchedulerScriptValidation(unittest.TestCase):
    def _env(self, sd: Path) -> dict[str, str]:
        return {**os.environ, "GPUWATCH_STATE": str(sd)}

    def test_gpusched_and_gpu_gate_reject_missing_empty_unset_scripts(self) -> None:
        with tempfile.TemporaryDirectory(prefix="r3-sched-") as td:
            d = Path(td)
            sd = d / "state"
            sd.mkdir()
            empty_sh = d / "empty.sh"
            empty_sh.write_text("", encoding="utf-8")
            missing_sh = d / "missing.sh"
            ok_sh = d / "ok.sh"
            ok_sh.write_text("#!/usr/bin/env bash\nexit 0\n", encoding="utf-8")
            env = self._env(sd)
            bad_cmds = [
                [""],
                ["   "],
                [str(missing_sh)],
                [str(empty_sh)],
                ["bash", ""],
                ["bash", str(missing_sh)],
                ["bash", str(empty_sh)],
                ["sh", "-c", ""],
                ["python3", ""],
                ["python3", str(d / "missing.py")],
                ["python3", "-c", ""],
            ]
            for bad in bad_cmds:
                r_sub = subprocess.run(
                    [sys.executable, str(GPUSCHED), "submit", "--name", "bad", "--device", "cpu", "--", *bad],
                    env=env, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(r_sub.returncode, 2, f"submit {bad!r}: {r_sub.stdout} {r_sub.stderr}")
                r_run = subprocess.run(
                    [sys.executable, str(GPUSCHED), "run", "--name", "bad", "--device", "cpu", "--", *bad],
                    env=env, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(r_run.returncode, 2, f"run {bad!r}: {r_run.stdout} {r_run.stderr}")
                r_gate = subprocess.run(
                    ["bash", str(GPU_GATE), "run", "--name", "bad", "--device", "cpu", "--", *bad],
                    env=env, capture_output=True, text=True, timeout=15,
                )
                self.assertEqual(r_gate.returncode, 2, f"gpu_gate {bad!r}: {r_gate.stdout} {r_gate.stderr}")

            # Nothing was queued
            q_file = sd / "queue.json"
            self.assertFalse(q_file.exists())

            # Valid script path submits cleanly
            r_ok = subprocess.run(
                [sys.executable, str(GPUSCHED), "submit", "--name", "ok", "--device", "cpu", "--", "bash", str(ok_sh)],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)


class TestVoiceChainAndMatteFfmpegHygiene(unittest.TestCase):
    def test_voice_chain_uses_vp_py_and_bounded_nostdin_ffmpeg(self) -> None:
        lines = VOICE_CHAIN.read_text(encoding="utf-8").splitlines()
        for idx, line in enumerate(lines, 1):
            if 95 <= idx <= 125:
                self.assertNotIn("$(python3 ", line, f"bare python3 at voice_chain.sh:{idx}: {line}")
            if idx >= 95 and re.match(r'^\s*(?:I=\$\()?(?:"\$\{NICE_PFX\[@\]\}"\s+)?(?:nice\s+-n\s+10\s+)?ffmpeg\b', line):
                self.assertIn('"${NICE_PFX[@]}" ffmpeg', line, f"missing cross-platform NICE_PFX at voice_chain.sh:{idx}")
                self.assertIn("-nostdin", line, f"missing -nostdin at voice_chain.sh:{idx}")
                self.assertTrue(
                    "-filter_threads" in line or "-filter_complex_threads" in line,
                    f"missing -filter[_complex]_threads at voice_chain.sh:{idx}",
                )
                self.assertIn("-threads", line, f"missing -threads at voice_chain.sh:{idx}")
                self.assertLess(line.index("-nostdin"), line.index("-i"), f"-nostdin after -i at voice_chain.sh:{idx}")
                t_vals = [int(v) for v in re.findall(r"-(?:filter_complex_|filter_)?threads\s+(\d+)", line)]
                self.assertTrue(t_vals and sum(t_vals) <= 7, f"total threads > 7 at voice_chain.sh:{idx}: {t_vals}")
        txt = "\n".join(lines)
        self.assertIn('agate=mode=downward:detection=rms:threshold=0.007:ratio=1.45:range=0.35:knee=6:attack=12:release=240', txt)
        self.assertIn("alimiter=limit=${LIM_LIN}:attack=1:release=40:asc=1:level=disabled", txt)

    def test_alpha_cleanup_and_fused_matte_post_ffmpeg_hygiene(self) -> None:
        for rel in (
            "skills/video-matting-flicker-free/scripts/alpha_cleanup.py",
            "skills/video-matting-flicker-free/scripts/fused_matte_post.py",
            "skills/video-matting-flicker-free/scripts/matte_edge_cleanup.py",
        ):
            p = REPO_ROOT / rel
            src = p.read_text(encoding="utf-8")
            self.assertIn('shutil.which("nice")', src, f"missing cross-platform nice guard in {rel}")
            tree = ast.parse(src, filename=str(p))
            thread_sum = 0
            found = 0
            for node in ast.walk(tree):
                if isinstance(node, ast.List):
                    lits = [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                    if "ffmpeg" in lits:
                        found += 1
                        self.assertIn("-nostdin", lits, f"{rel}:{node.lineno}")
                        self.assertIn("-threads", lits, f"{rel}:{node.lineno}")
                        if "-vf" in lits:
                            self.assertIn("-filter_threads", lits, f"{rel}:{node.lineno}")
                        if "-i" in lits:
                            self.assertLess(lits.index("-nostdin"), lits.index("-i"), f"{rel}:{node.lineno}")
                        for i_tok, tok in enumerate(lits):
                            if tok in ("-threads", "-filter_threads", "-filter_complex_threads") and i_tok + 1 < len(lits) and lits[i_tok + 1].isdigit():
                                t_val = int(lits[i_tok + 1])
                                self.assertLessEqual(t_val, 7)
                                thread_sum += t_val
            self.assertGreater(found, 0, f"no ffmpeg calls found in {rel}")
            self.assertLessEqual(thread_sum, 7, f"concurrent total thread flags sum {thread_sum} > 7 in {rel}")

    def test_gpuwatch_float_vram_negative_and_bash_init_file(self) -> None:
        cli_dir = str(REPO_ROOT / "skills/gpu-watch/scripts")
        if cli_dir not in sys.path:
            sys.path.insert(0, cli_dir)
        from gpuwatch import cli, sched
        import tempfile, time
        with tempfile.TemporaryDirectory(prefix="gw_float_") as td:
            st = sched.LeaseStore(Path(td))
            (Path(td) / "now.json").write_text(json.dumps({
                "ts": time.time(),
                "limits": {"guard_mib": 4740.0},
                "gpu": {"vram_used_mib": 1000.9},
            }), encoding="utf-8")
            # 1000.9 + 3740 = 4740.9 > 4740.0 MUST be rejected (no int truncation!)
            self.assertIsNotNone(cli.validate_vram_request(3740, st))
            self.assertIsNone(cli.validate_vram_request(3739, st))
            self.assertIsNotNone(cli.validate_vram_request(-100, st))
            self.assertIsNotNone(cli.validate_vram_request(float("nan"), st))
            # bash --init-file /dev/null missing.sh must fail on missing.sh
            err = cli.validate_cmd_scripts(["bash", "--init-file", "/dev/null", str(Path(td) / "missing.sh")])
            self.assertIsNotNone(err)
            self.assertIn("missing.sh", err)
            # env wrapper with value-taking flags (-u, -C) must still validate underlying script
            err_env = cli.validate_cmd_scripts(["env", "FOO=1", "bash", str(Path(td) / "missing.sh")])
            self.assertIsNotNone(err_env)
            self.assertIn("missing.sh", err_env)
            err_env_u = cli.validate_cmd_scripts(["env", "-u", "FOO", "bash", str(Path(td) / "missing.sh")])
            self.assertIsNotNone(err_env_u)
            self.assertIn("missing.sh", err_env_u)
            err_env_c = cli.validate_cmd_scripts(["env", "-C", td, "bash", "missing.sh"])
            self.assertIsNotNone(err_env_c)
            self.assertIn("missing.sh", err_env_c)


if __name__ == "__main__":
    unittest.main()
