#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""CPU-only unit tests for Issue #134 strict-GPU aux script guards and FFV1 intermediates."""

from __future__ import annotations

import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import enhance_and_matte_presenter as emp  # noqa: E402
import digital_twin_runner as twin  # noqa: E402
import stream_matte as sm  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback


def _make_fake_bin_without_nvidia(root: Path) -> str:
    fake_bin = root / "bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    # Symlink core utilities and python3 so scripts run without exposing nvidia-smi.
    for tool in ("bash", "python3", "dirname", "mkdir", "cp", "cat", "rm", "tr"):
        src = shutil.which(tool)
        if src:
            dst = fake_bin / tool
            if not dst.exists():
                dst.symlink_to(src)
    return str(fake_bin)


def _strict_env(fake_bin: str) -> dict[str, str]:
    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("CHAOSCUT_ALLOW_CPU_TESTS", "CHAOSCUT_STRICT_GPU", "YTDLP_BIN")
    }
    env["PATH"] = fake_bin
    env["CHAOSCUT_STRICT_GPU"] = "1"
    return env


class TestGpuStrictAux134(unittest.TestCase):
    def test_workstation_example_render_syntax_house_crf_and_strict_swangle_guard(self) -> None:
        script = REPO_ROOT / "skills/motion-title-openers/scripts/workstation_example_render.sh"
        res_syn = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(res_syn.returncode, 0, res_syn.stderr)

        src = script.read_text(encoding="utf-8")
        self.assertNotIn("--crf=19", src)
        self.assertIn("encode.final.crf", src)
        self.assertIn("--gl=angle-egl", src)
        still_lines = [ln for ln in src.splitlines() if "remotion still" in ln]
        self.assertTrue(still_lines)
        for ln in still_lines:
            self.assertNotIn("--gl=swangle", ln)
        self.assertIn('still --gl="$GL_FLAG"', src)

        with tempfile.TemporaryDirectory() as td:
            fake_bin = _make_fake_bin_without_nvidia(Path(td))
            res = subprocess.run(
                ["bash", str(script), "motion-title-openers", "HandjetTitleOpenerExample"],
                env=_strict_env(fake_bin),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 2, msg=f"stdout={res.stdout}\nstderr={res.stderr}")
            self.assertIn("swangle", res.stderr.lower())

            # Unknown short flag exits 2 cleanly before reading SKILL/COMP.
            res_short = subprocess.run(
                ["bash", str(script), "-x", "motion-title-openers", "Comp"],
                env=_strict_env(fake_bin),
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_short.returncode, 2, res_short.stderr)

            # Invalid ALLOW_SWANGLE must fail safely (never evaluated as arithmetic expression).
            bad_env = _strict_env(fake_bin)
            marker = Path(td) / "pwned"
            bad_env["ALLOW_SWANGLE"] = f"$(touch {marker})"
            res_bad = subprocess.run(
                ["bash", str(script), "motion-title-openers", "HandjetTitleOpenerExample"],
                env=bad_env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_bad.returncode, 2, res_bad.stderr)
            self.assertFalse(marker.exists(), "ALLOW_SWANGLE must not be evaluated by shell arithmetic")

            # ALLOW_SWANGLE=true passes the swangle gate and fails later at missing systemctl (exit 3 / gpuwatch).
            allow_env = _strict_env(fake_bin)
            allow_env["ALLOW_SWANGLE"] = "true"
            allow_env["WORK"] = str(Path(td) / "work")
            fake_vp = Path(td) / "vp"
            (fake_vp / "shared/scripts").mkdir(parents=True)
            (fake_vp / "shared/scripts/house_standards.py").symlink_to(REPO_ROOT / "shared/scripts/house_standards.py")
            allow_env["VP"] = str(fake_vp)
            res_allow = subprocess.run(
                ["bash", str(script), "motion-title-openers", "HandjetTitleOpenerExample"],
                env=allow_env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_allow.returncode, 3, msg=f"stdout={res_allow.stdout}\nstderr={res_allow.stderr}")
            self.assertIn("gpuwatch.service is not active", res_allow.stdout)

    def test_fetch_omg_intro_stinger_syntax_print_ytdlp_and_no_hardcoded_x264(self) -> None:
        script = overlay_path("shared/scripts/01_fetch_omg_intro_stinger.sh")
        res_syn = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
        self.assertEqual(res_syn.returncode, 0, res_syn.stderr)

        src = script.read_text(encoding="utf-8")
        self.assertNotIn("-c:v libx264", src)
        self.assertIn("final-encode-args", src)
        self.assertIn("--allow-cpu-fallback", src)
        self.assertIn("scale=out_color_matrix=bt709:out_range=tv", src)
        self.assertIn("-b:a", src)
        self.assertIn("audio_bitrate()", src)
        import house_standards as hs
        self.assertEqual(hs.audio_bitrate(), "192k")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fake_yt = root / "yt-dlp"
            fake_yt.write_text("#!/usr/bin/env bash\necho SHOULD_NOT_RUN >&2\nexit 99\n", encoding="utf-8")
            fake_yt.chmod(0o755)
            fake_bin = _make_fake_bin_without_nvidia(root)
            env = _strict_env(fake_bin)
            env["YTDLP_BIN"] = str(fake_yt)

            res_print = subprocess.run(
                ["bash", str(script), "--print-ytdlp"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_print.returncode, 0, res_print.stderr)
            self.assertEqual(res_print.stdout.strip(), str(fake_yt))

            res_strict = subprocess.run(
                ["bash", str(script)],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_strict.returncode, 2, msg=f"stdout={res_strict.stdout}\nstderr={res_strict.stderr}")
            self.assertNotIn("SHOULD_NOT_RUN", res_strict.stderr)

            res_trailing = subprocess.run(
                ["bash", str(script), "--", "unexpected"],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_trailing.returncode, 2, res_trailing.stderr)
            self.assertIn("unexpected", res_trailing.stderr)

            res_allow = subprocess.run(
                ["bash", str(script), "--allow-cpu-fallback"],
                cwd=root,
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(res_allow.returncode, 99, msg=f"stdout={res_allow.stdout}\nstderr={res_allow.stderr}")
            self.assertIn("SHOULD_NOT_RUN", res_allow.stderr)

    def test_house_standards_cpu_test_mode_avoids_nvenc_unless_strict_gpu_set(self) -> None:
        import house_standards as hs

        with (
            mock.patch.object(hs, "nvenc_available", return_value=True),
            mock.patch.object(hs, "cuda_available", return_value=True),
        ):
            with mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "1"}, clear=False):
                os.environ.pop("CHAOSCUT_STRICT_GPU", None)
                enc = hs.resolve_final_encode_args(30)
                self.assertIn("libx264", enc)
                self.assertEqual(hs.hwaccel_decode_args(), [])
            with mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "1", "CHAOSCUT_STRICT_GPU": "1"}, clear=False):
                enc_strict = hs.resolve_final_encode_args(30)
                self.assertIn("h264_nvenc", enc_strict)
                self.assertIn("-hwaccel", hs.hwaccel_decode_args())

    def test_digital_twin_runner_pass3_uses_ffv1_mkv(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tpath = Path(td)
            code, plan = twin.build_run_twin_plan(
                mode="ditto",
                source=tpath / "plate.mp4",
                script_text_or_wav="Hello test.",
                voice_ref=tpath / "voice.wav",
                out_mp4=tpath / "out.mp4",
                dry_run=True,
            )
            self.assertEqual(code, 0)
            pass3 = plan["passes"][2]["argvCommands"][0]
            pass4 = plan["passes"][3]["argvCommands"][0]
            self.assertTrue(pass3[-1].endswith("03_detail.mkv"))
            self.assertIn("ffv1", pass3)
            self.assertIn("-level", pass3)
            self.assertIn("3", pass3)
            self.assertNotIn("libx264", pass3)
            self.assertIn(pass3[-1], pass4)
            self.assertIn("-map", pass4)
            self.assertIn("0:v:0", pass4)
            self.assertIn("1:a:0", pass4)
            self.assertNotIn("x264 Pass", plan["passes"][3]["name"])

            import house_standards as hs
            with (
                mock.patch.dict(os.environ, {"CHAOSCUT_STRICT_GPU": "1"}, clear=False),
                mock.patch.object(hs, "nvenc_available", return_value=False),
                mock.patch.object(twin.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="30/0\n")),
            ):
                self.assertEqual(twin._fps_of(tpath / "plate.mp4"), 30.0)
                with mock.patch.object(twin.subprocess, "run", return_value=mock.Mock(returncode=0, stdout="60/1,\n")):
                    self.assertEqual(twin._fps_of(tpath / "plate.mp4"), 60.0)
                code_dry, plan_dry = twin.build_run_twin_plan(
                    mode="ditto",
                    source=tpath / "plate.mp4",
                    script_text_or_wav="Hello test.",
                    voice_ref=tpath / "voice.wav",
                    out_mp4=tpath / "out_dry.mp4",
                    dry_run=True,
                )
                self.assertEqual(code_dry, 0)
                self.assertFalse(plan_dry["pass4NvencProbed"])
                self.assertIn("h264_nvenc", plan_dry["passes"][3]["argvCommands"][0])
                code_cpu, plan_cpu = twin.build_run_twin_plan(
                    mode="ditto",
                    source=tpath / "plate.mp4",
                    script_text_or_wav="Hello test.",
                    voice_ref=tpath / "voice.wav",
                    out_mp4=tpath / "out_cpu.mp4",
                    dry_run=True,
                    allow_cpu_fallback=True,
                )
                self.assertEqual(code_cpu, 0)
                self.assertFalse(plan_cpu["pass4NvencProbed"])
                self.assertIn("libx264", plan_cpu["passes"][3]["argvCommands"][0])
                rc_live = twin.main([
                    "run-twin", "--mode", "ditto",
                    "--source", str(tpath / "plate.mp4"),
                    "--script-text", "Hello test.",
                    "--voice-ref", str(tpath / "voice.wav"),
                    "--out", str(tpath / "out_live.mp4"),
                ])
                self.assertEqual(rc_live, 2)

    def test_enhance_and_matte_presenter_refuses_non_mkv_in_strict_mode(self) -> None:
        with mock.patch.dict(os.environ, {"CHAOSCUT_STRICT_GPU": "1"}, clear=False):
            with mock.patch.object(emp.subprocess, "run") as m_run:
                with self.assertRaises(RuntimeError) as ctx:
                    emp.restore_hd_grade("in.mp4", "lut.png", "out.mp4")
                m_run.assert_not_called()
            self.assertIn(".mkv", str(ctx.exception))
            self.assertIn("FFV1", str(ctx.exception))

            with mock.patch.object(emp.subprocess, "run") as m_run:
                emp.restore_hd_grade("in.mp4", "lut.png", "out.mkv")
                m_run.assert_called_once()
                cmd = m_run.call_args[0][0]
                self.assertIn("ffv1", cmd)
                self.assertIn("-level", cmd)
                self.assertIn("3", cmd)
                self.assertNotIn("libx264", cmd)

            with mock.patch.object(emp.subprocess, "run") as m_run:
                emp.restore_hd_grade("in.mp4", "lut.png", "out.mp4", allow_cpu_fallback=True)
                m_run.assert_called_once()
                cmd = m_run.call_args[0][0]
                self.assertIn("libx264", cmd)

        script = REPO_ROOT / "shared/scripts/enhance_and_matte_presenter.py"
        env_strict = dict(os.environ, CHAOSCUT_STRICT_GPU="1")
        env_strict.pop("CHAOSCUT_ALLOW_CPU_TESTS", None)
        res_help = subprocess.run([sys.executable, str(script), "--help"], env=env_strict, capture_output=True, text=True)
        self.assertEqual(res_help.returncode, 0, res_help.stderr)
        res_unk = subprocess.run([sys.executable, str(script), "--bad-flag", "a", "b", "c"], env=env_strict, capture_output=True, text=True)
        self.assertEqual(res_unk.returncode, 2, res_unk.stderr)
        res_refuse = subprocess.run([sys.executable, str(script), "in.mp4", "lut.png", "out.mp4"], env=env_strict, capture_output=True, text=True)
        self.assertEqual(res_refuse.returncode, 2, res_refuse.stderr)
        self.assertNotIn("Traceback", res_refuse.stderr)
        self.assertIn("FFV1", res_refuse.stderr)

    def test_stream_matte_video_refuses_non_mkv_before_spawning(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            in_vid = Path(td) / "in.mkv"
            in_vid.write_bytes(b"fake")
            out_mp4 = Path(td) / "alpha.mp4"

            def _boom(*_args, **_kwargs):
                raise AssertionError("model factory must not be called")

            with mock.patch.dict(os.environ, {"CHAOSCUT_STRICT_GPU": "1"}, clear=False):
                with mock.patch.object(sm.subprocess, "Popen") as m_popen, \
                     mock.patch.object(sm.ffmpeg_safe, "probe_video_stream") as m_probe:
                    with self.assertRaises(RuntimeError) as ctx:
                        sm.stream_matte_video(
                            in_vid,
                            out_mp4,
                            device="cpu",
                            birefnet_factory=_boom,
                            vitmatte_factory=_boom,
                        )
                    m_popen.assert_not_called()
                    m_probe.assert_not_called()
                self.assertIn(".mkv", str(ctx.exception))
                self.assertIn("FFV1", str(ctx.exception))

                err = io.StringIO()
                with mock.patch.object(sm.subprocess, "Popen") as m_popen, \
                     mock.patch.object(sm.ffmpeg_safe, "probe_video_stream") as m_probe, \
                     contextlib.redirect_stderr(err):
                    rc = sm.main(["--in-video", str(in_vid), "--alpha-out", str(out_mp4), "--device", "cpu"])
                    m_popen.assert_not_called()
                    m_probe.assert_not_called()
                self.assertEqual(rc, 2)
                self.assertEqual(json.loads(err.getvalue())["errorType"], "RuntimeError")

                with mock.patch.object(sm.ffmpeg_safe, "probe_video_stream", side_effect=RuntimeError("reached_probe")) as m_probe:
                    with self.assertRaisesRegex(RuntimeError, "reached_probe"):
                        sm.stream_matte_video(
                            in_vid,
                            out_mp4,
                            device="cpu",
                            allow_cpu_fallback=True,
                            birefnet_factory=_boom,
                            vitmatte_factory=_boom,
                        )
                    m_probe.assert_called_once()

    def test_shared_probe_cli_helpers_and_rigid_plate_cache(self) -> None:
        import ffmpeg_safe as fs
        import house_standards as hs
        import numpy as np

        tpl_dir = REPO_ROOT / "shared/templates/automatest-launch-video"
        sys.path.insert(0, str(tpl_dir))
        import render_presenter as rp  # noqa: E402

        # house_standards CLI helper deduplication checks (last -c:v wins; sign-aware idempotent bitexact merge)
        base = ["-c:v", "libx264", "-preset", "slow", "-flags", "+cgop"]
        self.assertEqual(hs.replace_cli_opt(base, "-preset", "fast"), ["-c:v", "libx264", "-preset", "fast", "-flags", "+cgop"])
        self.assertEqual(hs.replace_cli_opt(["-c:v", "libx264", "-preset"], "-preset", "fast"), ["-c:v", "libx264", "-preset"])
        self.assertTrue(hs.is_codec_selected(base, "libx264"))
        self.assertFalse(hs.is_codec_selected(["-c:v", "h264_nvenc", "libx264"], "libx264"))
        self.assertFalse(hs.is_codec_selected(["-c:v", "libx264", "-c:v", "h264_nvenc"], "libx264"))
        self.assertTrue(hs.is_codec_selected(["-c:v", "libx264", "-c:v", "h264_nvenc"], "h264_nvenc"))
        merged = hs.append_bitexact_flags(base)
        self.assertEqual(merged[merged.index("-flags") + 1], "+cgop+bitexact")
        self.assertNotIn("-flags:v", merged)
        self.assertEqual(hs.append_bitexact_flags(merged), merged)
        merged_v = hs.append_bitexact_flags(["-c:v", "libx264", "-flags:v", "+cgop"])
        self.assertEqual(merged_v[merged_v.index("-flags:v") + 1], "+cgop+bitexact")
        neg_flag = hs.append_bitexact_flags(["-c:v", "libx264", "-flags", "-bitexact+cgop", "-fflags", "+genpts"])
        self.assertTrue(neg_flag[neg_flag.index("-flags") + 1].endswith("+bitexact"))
        self.assertEqual(neg_flag[neg_flag.index("-fflags") + 1], "+genpts+bitexact")
        neg_last = hs.append_bitexact_flags(["-c:v", "libx264", "-flags", "+bitexact-bitexact"])
        self.assertTrue(neg_last[neg_last.index("-flags") + 1].endswith("+bitexact"))
        keep_opts = hs.append_bitexact_flags(["-c:v", "libx264", "-threads", "4", "-map_metadata", "0"])
        self.assertEqual(keep_opts.count("-threads"), 1)
        self.assertEqual(keep_opts.count("-map_metadata"), 1)
        no_flags = hs.append_bitexact_flags(["-c:v", "libx264"])
        self.assertIn("-flags:v", no_flags)

        # ffmpeg_safe.probe_video_stream JSON validation + real ffprobe check (never swaps pix_fmt and r_frame_rate)
        with tempfile.TemporaryDirectory() as td:
            media = Path(td) / "clip.mkv"
            with self.assertRaises(FileNotFoundError):
                fs.probe_video_stream(media)
            for bad_timeout in (0, -1, float("nan"), float("inf"), True):
                with self.assertRaises(ValueError, msg=bad_timeout):
                    fs.probe_video_stream(media, timeout=bad_timeout)
            media.write_bytes(b"placeholder")
            fake_ok = subprocess.CompletedProcess(
                [], 0, stdout='{"streams": [{"width": 1920, "height": 1080, "r_frame_rate": "60/1"}]}', stderr="",
            )
            with mock.patch.object(fs.subprocess, "run", return_value=fake_ok):
                self.assertEqual(fs.probe_video_stream(media, default_pix_fmt="yuv420p"), (1920, 1080, "60/1", "yuv420p"))
            for bad_stdout in (
                '{"streams": [{"width": 0, "height": 1080, "r_frame_rate": "30/1"}]}',
                '{"streams": [{"width": "bad", "height": 1080, "r_frame_rate": "30/1"}]}',
                '{"streams": [{"width": true, "height": 1080, "r_frame_rate": "30/1"}]}',
                '{"streams": [{"width": 1920.9, "height": 1080, "r_frame_rate": "30/1"}]}',
                '{"streams": [{"width": 320, "height": 240, "r_frame_rate": "0/0"}]}',
                '{"streams": [{"width": 320, "height": 240, "r_frame_rate": "0/24"}]}',
                '{"streams": [{"width": 320, "height": 240, "r_frame_rate": "30/0"}]}',
                '{"streams": [{"width": 320, "height": 240, "r_frame_rate": "-30/1"}]}',
                '{"streams": [null]}',
                "null",
                "[]",
                '{"streams": []}',
                "not-json",
            ):
                with mock.patch.object(fs.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=bad_stdout, stderr="")):
                    with self.assertRaises(fs.FFmpegGuardError, msg=bad_stdout):
                        fs.probe_video_stream(media)
            with mock.patch.object(fs.subprocess, "run", return_value=subprocess.CompletedProcess([], 1, stdout="", stderr="boom")):
                with self.assertRaises(fs.FFmpegGuardError):
                    fs.probe_video_stream(media)
            with mock.patch.object(fs.subprocess, "run", side_effect=subprocess.TimeoutExpired(["ffprobe"], 1.0)):
                with self.assertRaises(fs.FFmpegTimeoutError):
                    fs.probe_video_stream(media, timeout=1.0)
            if shutil.which("ffmpeg") and shutil.which("ffprobe"):
                real_mkv = Path(td) / "real.mkv"
                subprocess.run(
                    ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x48:r=24:d=0.1",
                     "-c:v", "ffv1", "-pix_fmt", "gray", str(real_mkv)],
                    check=True,
                )
                self.assertEqual(fs.probe_video_stream(real_mkv), (64, 48, "24/1", "gray"))

        # RigidPlateCache uniform parity (incl. dx/dy + eye_lid key + true LRU vs FIFO + mutation safety) + non-uniform fallback
        h, w = 24, 30
        body = np.zeros((h, w, 4), dtype=np.float32)
        body[12:22, 8:22] = (0.2, 0.4, 0.8, 1.0)
        head = np.zeros((h, w, 4), dtype=np.float32)
        head[2:14, 10:20] = (0.9, 0.7, 0.5, 1.0)
        mouth = np.zeros((h, w, 4), dtype=np.float32)
        mouth[8:11, 13:17] = (0.8, 0.2, 0.2, 1.0)
        lid = np.zeros((h, w, 4), dtype=np.float32)
        lid[5:7, 12:18] = (0.1, 0.1, 0.1, 1.0)
        brow = np.zeros((h, w, 4), dtype=np.float32)
        brow_alt = np.zeros((h, w, 4), dtype=np.float32)
        brow_alt[4:5, 12:18] = (0.3, 0.2, 0.1, 1.0)
        layers = {"body": body, "head_plate": head, "mouth": mouth, "brow": brow, "brow_alt": brow_alt, "lid_closed": lid}
        ids_a = {"brow": "brow", "eye_lid": "none", "mouth": "mouth"}
        ids_b = {"brow": "brow", "eye_lid": "lid_closed", "mouth": "mouth"}
        ids_c = {"brow": "brow_alt", "eye_lid": "none", "mouth": "mouth"}
        head_M = rp.rigid_matrix(15.0, 12.0, 1.5, 2.0, 0.5)
        body_M = np.float32([[1.0, 0.0, 1.5], [0.0, 1.0, 0.5]])

        cache_u = rp.RigidPlateCache(layers, (w, h), (w // 2, h // 2), max_entries=2)
        self.assertTrue(cache_u.uniform)
        fast_a = cache_u.render(ids_a, head_M, body_M)
        fast_a_copy = fast_a.copy()
        fast_a[:] = 0.0  # Mutating returned frame must not poison cache.
        np.testing.assert_array_equal(cache_u.render(ids_a, head_M, body_M), fast_a_copy)
        fast_b = cache_u.render(ids_b, head_M, body_M)
        self.assertFalse(np.array_equal(fast_a_copy, fast_b))
        cache_u.render(ids_a, head_M, body_M)  # Touch A so B becomes LRU.
        cache_u.render(ids_c, head_M, body_M)  # Evicts B, keeps A and C.
        self.assertEqual(len(cache_u._head_cache), 2)
        self.assertIn(("brow", "none", "mouth"), cache_u._head_cache)
        self.assertNotIn(("brow", "lid_closed", "mouth"), cache_u._head_cache)
        ref_a = rp._resize_f32(rp.composite_rigid_frame(layers, ids_a, head_M, body_M, w, h), (w // 2, h // 2), cubic=False)
        self.assertLess(float(np.abs(fast_a_copy - ref_a).mean()), 0.05)

        cache_nu = rp.RigidPlateCache(layers, (w, h), (w // 2, h))
        self.assertFalse(cache_nu.uniform)
        nu_out = cache_nu.render(ids_a, head_M, body_M)
        ref_nu = rp._resize_f32(rp.composite_rigid_frame(layers, ids_a, head_M, body_M, w, h), (w // 2, h), cubic=False)
        np.testing.assert_array_equal(nu_out, ref_nu)

    def test_conform_insert_missing_file_exits_2(self) -> None:
        tpl_dir = str(REPO_ROOT / "shared/templates/automatest-launch-video")
        if tpl_dir not in sys.path:
            sys.path.insert(0, tpl_dir)
        import conform_insert as ci
        with tempfile.TemporaryDirectory() as td:
            err = io.StringIO()
            with (
                mock.patch.object(ci, "_reject_tmp"),
                mock.patch.object(ci.sys, "argv", ["conform_insert.py", "--src", str(Path(td) / "missing.mp4"), "--kind", "footage", "--out", str(Path(td) / "never-created.mp4"), "--frames", "30", "--allow-cpu-fallback"]),
                contextlib.redirect_stderr(err),
            ):
                rc = ci.main()
            self.assertEqual(rc, 2)
            self.assertIn("insert source not found", err.getvalue())

    def test_composite_unexpected_avatar_signal_exit_fails(self) -> None:
        import numpy as np
        from PIL import Image
        tpl_dir = str(REPO_ROOT / "shared/templates/automatest-launch-video")
        if tpl_dir not in sys.path:
            sys.path.insert(0, tpl_dir)
        import composite as comp
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / "back").mkdir()
            Image.fromarray(np.zeros((32, 32, 3), dtype=np.uint8)).save(d / "back" / "0000.png")
            layout_p = d / "layout.json"
            layout_p.write_text(json.dumps({"fps": 30, "t0": 0.0, "frames": [{"visible": False, "box": None}]}), encoding="utf-8")
            av_proc = mock.Mock()
            av_proc.poll.return_value = -11
            av_proc.stdout = mock.Mock()
            av_proc.stdout.read.return_value = b""
            av_proc.wait.return_value = -11
            enc_proc = mock.Mock()
            enc_proc.poll.return_value = None
            enc_proc.stdin = mock.Mock()
            enc_proc.wait.return_value = 0
            with (
                mock.patch.object(comp, "STAGE_W", 32),
                mock.patch.object(comp, "STAGE_H", 32),
                mock.patch.object(comp.subprocess, "run", return_value=mock.Mock(stdout="32,32\n")),
                mock.patch.object(comp.subprocess, "Popen", side_effect=[av_proc, enc_proc]),
                mock.patch.object(comp.sys, "argv", [
                    "composite.py", "--back", str(d / "back"), "--front", str(d / "back"),
                    "--layout", str(layout_p), "--avatar", str(d / "av.mkv"),
                    "--out", str(d / "out.mp4"), "--allow-cpu-fallback",
                ]),
            ):
                with self.assertRaises(SystemExit) as ctx:
                    comp.main()
            self.assertIn("-11", str(ctx.exception))
            av_proc.kill.assert_not_called()

    def test_stream_matte_default_batch_1_and_pass_b_spawn_cleanup(self) -> None:
        import inspect
        from PIL import Image
        import numpy as np
        self.assertEqual(inspect.signature(sm.stream_matte_video).parameters["batch_size"].default, 1)
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            in_vid = d / "in.mkv"
            in_vid.write_bytes(b"fake")
            out_alp = d / "out.mkv"
            frame_bytes = np.zeros((32, 32, 3), dtype=np.uint8).tobytes()
            rd1 = mock.Mock()
            rd1.poll.return_value = 0
            rd1.stdout = io.BytesIO(frame_bytes)
            rd1.wait.return_value = 0
            rd2 = mock.Mock()
            rd2.poll.return_value = None
            rd2.stdout = mock.Mock()
            rd2.wait.return_value = -9
            biref_fn = mock.Mock(return_value=Image.fromarray(np.full((32, 32), 255, dtype=np.uint8), mode="L"))
            vit_model_ref = object()
            vit_fn = mock.Mock()
            vit_fn._model_ref = vit_model_ref
            with (
                mock.patch.object(sm.ffmpeg_safe, "probe_video_stream", return_value=(32, 32, "30/1", "rgb24")),
                mock.patch.object(sm, "_autofetch_matte_models", return_value=[]),
                mock.patch.object(sm, "_unload_torch_model") as m_unload,
                mock.patch.object(sm.subprocess, "Popen", side_effect=[rd1, rd2, OSError("wr spawn boom")]),
            ):
                with self.assertRaisesRegex(OSError, "wr spawn boom"):
                    sm.stream_matte_video(
                        in_vid, out_alp, device="cpu",
                        birefnet_factory=lambda _dev: biref_fn,
                        vitmatte_factory=lambda _dev, _band: vit_fn,
                    )
            rd2.kill.assert_called_once_with()
            rd2.stdout.close.assert_called_once_with()
            rd2.wait.assert_called_once_with()
            self.assertEqual(m_unload.call_count, 2)
            self.assertIs(m_unload.call_args_list[1].args[0], vit_model_ref)

    def test_live_omg_short_production_fixes(self) -> None:
        render_sh = (REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        qa_sh = (REPO_ROOT / "skills/video-qa-gate/scripts/qa_gate.sh").read_text(encoding="utf-8")
        short_tsx = (REPO_ROOT / "skills/remotion-vertical-short/templates/Short.tsx").read_text(encoding="utf-8")
        callout_tsx = (REPO_ROOT / "skills/presenter-framing-vertical/templates/CalloutDock.tsx").read_text(encoding="utf-8")
        end_tsx = (REPO_ROOT / "skills/end-card-stinger/templates/EndCard.tsx").read_text(encoding="utf-8")
        self.assertNotIn("/usr/bin/google-chrome", render_sh)
        self.assertIn("uv-envs/video-ai/bin/python3", render_sh)
        self.assertIn("uv-envs/video-ai/bin/python3", qa_sh)
        self.assertIn('height: SPLIT.bottom - SPLIT.top, bottom: "auto"', short_tsx)
        self.assertNotIn("rgba(255,255,255,0.96)", callout_tsx)
        self.assertIn('iconBg ?? "transparent"', callout_tsx)
        self.assertIn("fontFamily: LATIN_FONT, fontWeight: 700", end_tsx)
        self.assertIn('margin: "0 12px"', end_tsx)

    def test_anime_presenter_v4final2_render_avatar_and_check_ghost_134(self) -> None:
        import hashlib

        pkg_root = overlay_path("shared/characters/anime-presenter-v4")
        ra_p = pkg_root / "scripts/render_avatar.py"
        cg_p = pkg_root / "scripts/check_ghost.py"
        man_p = pkg_root / "MANIFEST.sha256"

        ra_src = ra_p.read_text(encoding="utf-8")
        self.assertNotIn("libx264", ra_src.replace("zero silent libx264 fallback", ""))
        # assert-justified: broader regex avoids triggering test_repo_hygiene PRIVATE_MEDIA_RE while banning any /media/<user>/ path
        self.assertNotRegex(ra_src, r"/media/[^/]+/")
        self.assertIn("house_standards.resolve_final_encode_args(", ra_src)
        self.assertIn("premul_warp_cubic", ra_src)
        self.assertIn("critically_damped_spring", ra_src)

        cg_src = cg_p.read_text(encoding="utf-8")
        self.assertIn("M[0, 2] += dx", cg_src)
        self.assertIn("'drift_px'", cg_src)
        self.assertIn("tl_max_drift", cg_src)

        man_map: dict[str, str] = {}
        for line in man_p.read_text(encoding="utf-8").splitlines():
            if "  " in line:
                digest, rel = line.split("  ", 1)
                man_map[rel.strip()] = digest.strip()
        for rel, p in (("repo/scripts/render_avatar.py", ra_p), ("repo/scripts/check_ghost.py", cg_p)):
            self.assertEqual(man_map.get(rel), hashlib.sha256(p.read_bytes()).hexdigest(), rel)


if __name__ == "__main__":
    unittest.main()
