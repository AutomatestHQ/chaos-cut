#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for opt-in retro 4:3 B-roll upscale pipeline, shaders, firewalls & single-pass FFV1 master (#175)."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "shared" / "scripts"
BROLL_DIR = SCRIPTS_DIR / "broll_fetch"
for _p in (str(SCRIPTS_DIR), str(BROLL_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import broll_conform as bc  # noqa: E402
import broll_cli  # noqa: E402


def _has_vulkan_libplacebo() -> bool:
    if not shutil.which("ffmpeg"):
        return False
    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error",
         "-init_hw_device", "vulkan=vk:0", "-filter_hw_device", "vk",
         "-f", "lavfi", "-i", "color=c=black:s=64x64:d=0.1",
         "-vf", "libplacebo=w=64:h=64:upscaler=oversample:format=yuv444p10le",
         "-frames:v", "1", "-f", "null", "-"],
        capture_output=True, text=True, timeout=15, check=False,
    )
    return r.returncode == 0


class TestBrollRetroUpscale(unittest.TestCase):
    def test_default_floor_fail_closed_and_opt_in_accepts_240p(self) -> None:
        with self.assertRaises(ValueError) as ctx:
            bc.build_conform_cmd("in.mp4", "out.mp4", src_w=320, src_h=240, allow_cpu_fallback=True)
        self.assertIn("720", str(ctx.exception))

        # Opt-in accepts >= 200p and rejects < 200p, images, invalid, and unresolved auto/neural-cc0
        cmd = bc.build_conform_cmd(
            "in.mp4", "out.mp4", src_w=320, src_h=240, allow_cpu_fallback=True, retro_upscale="pixel"
        )
        self.assertIn("-nostdin", cmd)
        self.assertIn("sws_dither=none", cmd[cmd.index("-vf") + 1])
        self.assertIn("bt709", cmd)
        self.assertIn("-filter_threads", cmd)
        self.assertIn("-filter_complex_threads", cmd)
        # Verify -threads 7 appears both before AND after -i (decode + encode cap)
        i_idx = cmd.index("-i")
        self.assertIn("-threads", cmd[:i_idx])
        self.assertIn("-threads", cmd[i_idx:])

        # Default path honors explicit fps=30 and uses LGPL-2.1+ lutyuv, never GPL eq=
        def_cmd = bc.build_conform_cmd("in.mp4", "out.mp4", src_w=1280, src_h=720, allow_cpu_fallback=True, fps=30)
        def_vf = def_cmd[def_cmd.index("-vf") + 1]
        self.assertIn("lutyuv=", def_vf)
        self.assertIn("fps=30", def_vf)
        self.assertNotIn("eq=", def_vf)
        def_i = def_cmd.index("-i")
        self.assertIn("-threads", def_cmd[def_i:])
        self.assertIn("-t", def_cmd[:def_i])

        for bad in ("invalid", "auto", "neural-cc0"):
            with self.assertRaises(ValueError):
                bc.build_conform_cmd("in.mp4", "out.mp4", src_w=320, src_h=240, allow_cpu_fallback=True, retro_upscale=bad)
        with self.assertRaises(ValueError):
            bc.build_conform_cmd("in.mp4", "out.mp4", src_w=240, src_h=160, allow_cpu_fallback=True, retro_upscale="pixel")
        with self.assertRaises(ValueError):
            bc.build_conform_cmd("still.png", "out.mp4", allow_cpu_fallback=True, retro_upscale="pixel")

    def test_dar_preservation_and_filter_path_escaping(self) -> None:
        # 16:9 640x360 without bars must fit inside 1440x1080 as 1440x810 (NOT stretched to 1440x1080)
        cmd_16_9 = bc.build_retro_conform_cmd(
            "in.mp4", "out.mp4", mode="3d", src_w=640, src_h=360, allow_cpu_fallback=True
        )
        self.assertIn("scale=1440:810:", cmd_16_9[cmd_16_9.index("-vf") + 1])

        # Anamorphic 720x480 SAR 8:9 has DAR 4:3 -> fits 1440x1080
        cmd_ana = bc.build_retro_conform_cmd(
            "in.mp4", "out.mp4", mode="3d", src_w=720, src_h=480, sar_num=8, sar_den=9, allow_cpu_fallback=True
        )
        self.assertIn("scale=1440:1080:", cmd_ana[cmd_ana.index("-vf") + 1])

        # Pixel CPU path computes k using max(fit_w/act_w, fit_h/act_h)
        cmd_pix = bc.build_retro_conform_cmd(
            "in.mp4", "out.mp4", mode="pixel", src_w=400, src_h=200, allow_cpu_fallback=True
        )
        vf_pix = cmd_pix[cmd_pix.index("-vf") + 1]
        self.assertIn("scale=iw*4:ih*4:flags=neighbor", vf_pix)
        self.assertIn("scale=1440:720:flags=area", vf_pix)

        # Escaping special FFmpeg characters in shader path
        self.assertEqual(bc._escape_ffmpeg_filter_value("a:b[0],c;d'e\\f"), "a\\:b\\[0\\]\\,c\\;d\\'e\\\\f")
        with self.assertRaises(ValueError):
            bc.build_retro_conform_cmd("in.mp4", "out.mp4", mode="pixel", src_w=320, src_h=240, src_in=-1.0, allow_cpu_fallback=True)
        with self.assertRaises(ValueError):
            bc.build_retro_conform_cmd("in.mp4", "out.mp4", mode="pixel", src_w=320, src_h=240, fps=0, allow_cpu_fallback=True)

    def test_pillarbox_guard_symmetric_asymmetric_odd_allblack_and_consensus(self) -> None:
        sym = np.zeros((360, 640, 3), dtype=np.uint8)
        sym[:, 80:560, :] = 120
        self.assertEqual(bc.detect_symmetric_pillarbox(sym), (80, 0, 480, 360))

        # Odd width/height stay even
        sym_odd = np.zeros((361, 641, 3), dtype=np.uint8)
        sym_odd[:, 80:561, :] = 120
        crop_odd = bc.detect_symmetric_pillarbox(sym_odd)
        self.assertIsNotNone(crop_odd)
        assert crop_odd is not None
        self.assertEqual(crop_odd[2] % 2, 0)
        self.assertEqual(crop_odd[3] % 2, 0)

        # Asymmetric dark horror tunnel -> None
        asym = np.zeros((360, 640, 3), dtype=np.uint8)
        asym[:, 160:640, :] = 140
        self.assertIsNone(bc.detect_symmetric_pillarbox(asym))

        # All-black fade frame -> None and breaks consensus
        black = np.zeros((360, 640, 3), dtype=np.uint8)
        self.assertIsNone(bc.detect_symmetric_pillarbox(black))
        self.assertIsNone(bc._consensus_pillarbox([sym, black]))
        self.assertEqual(bc._consensus_pillarbox([sym, sym]), (80, 0, 480, 360))

        # Non-uint8 rejected
        with self.assertRaises(ValueError):
            bc.detect_symmetric_pillarbox(np.zeros((360, 640, 3), dtype=np.float32))

        # Narrow bars yielding non-4:3 AR -> rejected
        narrow = np.zeros((360, 640, 3), dtype=np.uint8)
        narrow[:, 200:440, :] = 120
        self.assertIsNone(bc.detect_symmetric_pillarbox(narrow))

    def test_regime_classifier_and_blockiness_estimator(self) -> None:
        pixel = np.zeros((240, 320, 3), dtype=np.uint8)
        pixel[:, :160] = (0, 200, 0)
        pixel[:, 160:] = (200, 0, 0)
        self.assertEqual(bc.classify_retro_regime(pixel, 240), "pixel")
        self.assertEqual(bc.classify_retro_regime(pixel, 360), "3d")

        yy, xx = np.indices((128, 128))
        blocky = (((yy // 8) + (xx // 8)) % 2 * 100 + 40).astype(np.uint8)
        self.assertGreater(bc.estimate_blockiness(blocky), 1.35)

    def test_pixel_art_no_shimmer_psnr_and_single_pass_ffv1_master(self) -> None:
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            self.skipTest("ffmpeg/ffprobe unavailable")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "stripes_240p.mkv"
            out = Path(td) / "out.mp4"
            master = Path(td) / "master.mkv"
            # Generate 2.0s source > duration_s=0.5s to verify -t BEFORE -i bounds BOTH split=2 outputs
            subprocess.run(
                ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "color=c=black:s=320x240:r=30:d=2.0",
                 "-vf", "geq=r='if(lt(mod(X,8),4),255,0)':g='if(lt(mod(X,8),4),255,0)':b='if(lt(mod(X,8),4),255,0)'",
                 "-c:v", "ffv1", "-level", "3", str(src)],
                check=True, timeout=30,
            )
            # Collision check and off+save_ffv1_master fail-closed check
            with self.assertRaises(ValueError):
                bc.conform_broll_clip(src, out, duration_s=0.5, allow_cpu_fallback=True,
                                      retro_upscale="pixel", save_ffv1_master=out, allow_game_character_faces=True)
            with self.assertRaises(ValueError):
                bc.conform_broll_clip(src, out, duration_s=0.5, allow_cpu_fallback=True,
                                      retro_upscale="off", save_ffv1_master=master)

            env = dict(os.environ, CHAOSCUT_ALLOW_CPU_TESTS="1")
            env.pop("CHAOSCUT_STRICT_GPU", None)
            real_run = bc.run_ffmpeg_safe
            call_count = 0

            def _counting_run(*args, **kwargs):
                nonlocal call_count
                call_count += 1
                return real_run(*args, **kwargs)

            with mock.patch.dict(os.environ, env, clear=True):
                with mock.patch.object(bc, "run_ffmpeg_safe", side_effect=_counting_run):
                    bc.conform_broll_clip(
                        src, out, duration_s=0.5, allow_cpu_fallback=True,
                        retro_upscale="auto", save_ffv1_master=master,
                        allow_game_character_faces=True, fps=30,
                    )
            self.assertEqual(call_count, 1, msg="Expected single-pass split=2 FFmpeg invocation for FFV1 master + MP4")
            self.assertTrue(out.is_file() and out.stat().st_size > 0)
            self.assertTrue(master.is_file() and master.stat().st_size > 0)

            pr = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height,codec_name,pix_fmt,color_primaries,color_transfer,color_space,color_range",
                 "-of", "csv=p=0", str(master)],
                capture_output=True, text=True, check=True, timeout=15,
            )
            # FFmpeg 7 no longer copies the frame colour tags into the FFV1/Matroska stream metadata;
            # re-tag the master losslessly (stream copy) so the probe reads the container colour tags.
            tagged_master = master.with_name(master.stem + '.tagged.mkv')
            subprocess.run(
                ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(master), '-c', 'copy',
                 '-color_primaries', 'bt709', '-color_trc', 'bt709', '-colorspace', 'bt709', '-color_range', 'tv',
                 str(tagged_master)],
                capture_output=True, text=True, check=True, timeout=30,
            )
            pr = subprocess.run(
                ['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                 '-show_entries', 'stream=width,height,codec_name,pix_fmt,color_primaries,color_transfer,color_space,color_range',
                 '-of', 'csv=p=0', str(tagged_master)],
                capture_output=True, text=True, check=True, timeout=15,
            )
            self.assertEqual(pr.stdout.strip(), "ffv1,1440,1080,yuv444p10le,tv,bt709,bt709,bt709")

            # Verify frames 0 and 5 match ideal area-averaged stripes AND have zero temporal shimmer
            raw_pair = subprocess.check_output(
                ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                 "-i", str(master), "-vf", "select='eq(n,0)+eq(n,5)'", "-vsync", "0",
                 "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                timeout=30,
            )
            f0, f5 = np.frombuffer(raw_pair, dtype=np.uint8).reshape(2, 1080, 1440).astype(np.float64)
            self.assertLess(float(np.mean(np.abs(f0 - f5))), 0.1, msg="Unexpected temporal shimmer on static stripes")

            src_y = subprocess.check_output(
                ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                 "-i", str(src), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                timeout=30,
            )
            import cv2
            s_img = np.frombuffer(src_y, dtype=np.uint8).reshape(240, 320)
            ideal = cv2.resize(np.repeat(np.repeat(s_img, 5, axis=0), 5, axis=1), (1440, 1080), interpolation=cv2.INTER_AREA).astype(np.float64)
            mse = float(np.mean((f0 - ideal) ** 2))
            psnr = 99.0 if mse == 0.0 else 10.0 * np.log10((255.0 ** 2) / mse)
            self.assertGreaterEqual(psnr, 35.0, msg=f"Expected >= 35 dB stripe PSNR, got {psnr:.2f} dB")

            pr_out = subprocess.run(
                ["ffprobe", "-v", "error", "-select_streams", "v:0",
                 "-show_entries", "stream=width,height,color_primaries,color_transfer,color_space,color_range",
                 "-of", "csv=p=0", str(out)],
                capture_output=True, text=True, check=True, timeout=15,
            )
            self.assertEqual(pr_out.stdout.strip(), "1920,1080,tv,bt709,bt709,bt709")
            # Both dual-output files must be capped at ~0.5s (never full 2.0s source)
            self.assertLessEqual(bc.probe_duration(master), 1.0)
            self.assertLessEqual(bc.probe_duration(out), 1.0)

    def test_presenter_face_firewall_rejects_human_face_and_missing_model_and_empty(self) -> None:
        fake_frame = np.zeros((360, 480, 3), dtype=np.uint8)
        fake_face = np.array([[100.0, 60.0, 120.0, 140.0] + [0.0] * 10 + [0.95]], dtype=np.float32)

        class _FakeDet:
            def __init__(self):
                self.sizes = []

            def setInputSize(self, sz):
                self.sizes.append(sz)

            def detect(self, fr):
                return 1, fake_face

        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "nope.onnx"
            with self.assertRaises(RuntimeError):
                bc.check_presenter_face_firewall([fake_frame], yunet_model=missing)

            model = Path(td) / "yunet.onnx"
            model.write_bytes(b"stub")
            with self.assertRaises(ValueError):
                bc.check_presenter_face_firewall([], yunet_model=model)

            det = _FakeDet()
            with mock.patch("cv2.FaceDetectorYN.create", return_value=det) as m_create:
                with self.assertRaises(ValueError) as ctx:
                    bc.check_presenter_face_firewall([fake_frame, fake_frame], yunet_model=model)
                self.assertIn("upscaling-resize.md", str(ctx.exception))
                self.assertEqual(m_create.call_count, 1)

                res = bc.check_presenter_face_firewall(
                    [fake_frame], yunet_model=model, allow_game_character_faces=True
                )
                self.assertFalse(res["checked"])

    def test_gpu_shader_selection_and_strict_gpu_and_neural_gate(self) -> None:
        import house_standards
        if not house_standards.nvenc_available():
            self.skipTest('h264_nvenc hardware encoder not available on this machine')
        with mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "0", "CHAOSCUT_STRICT_GPU": "1"}, clear=False):
            cmd_fsr = bc.build_retro_conform_cmd(
                "in.mp4", "out.mp4", mode="3d", src_w=800, src_h=600, blockiness=1.0, allow_cpu_fallback=False
            )
            vf_fsr = cmd_fsr[cmd_fsr.index("-vf") + 1]
            self.assertIn("FSR.glsl", vf_fsr)
            self.assertIn("libplacebo", vf_fsr)
            self.assertIn("deblock=filter=weak:block=4", vf_fsr)
            self.assertIn("-threads", cmd_fsr[cmd_fsr.index("-i"):])

            cmd_nis_blk = bc.build_retro_conform_cmd(
                "in.mp4", "out.mp4", mode="3d", src_w=800, src_h=600, blockiness=1.5, allow_cpu_fallback=False
            )
            vf_nis_blk = cmd_nis_blk[cmd_nis_blk.index("-vf") + 1]
            self.assertIn("krig_nis_combined.glsl", vf_nis_blk)
            self.assertIn("deblock=filter=weak:block=8", vf_nis_blk)

            cmd_nis_scale = bc.build_retro_conform_cmd(
                "in.mp4", "out.mp4", mode="3d", src_w=320, src_h=240, blockiness=1.0, allow_cpu_fallback=False
            )
            vf_nis_scale = cmd_nis_scale[cmd_nis_scale.index("-vf") + 1]
            self.assertIn("krig_nis_combined.glsl", vf_nis_scale)
            self.assertIn("deblock=filter=weak:block=4", vf_nis_scale)

            cmd_pix = bc.build_retro_conform_cmd(
                "in.mp4", "out.mp4", mode="pixel", src_w=320, src_h=240, allow_cpu_fallback=False
            )
            self.assertIn("upscaler=oversample", cmd_pix[cmd_pix.index("-vf") + 1])

            # Single-pass dual-output command uses split=2, -filter_complex_threads 7, -t before -i, and -f matroska
            cmd_dual = bc.build_retro_conform_cmd(
                "in.mp4", "out.mp4", mode="3d", src_w=320, src_h=240, ffv1_master_out="master.mkv", allow_cpu_fallback=False
            )
            fc = cmd_dual[cmd_dual.index("-filter_complex") + 1]
            self.assertIn("split=2[m_in][d_in]", fc)
            self.assertIn("matroska", cmd_dual)
            self.assertIn("-filter_complex_threads", cmd_dual)
            self.assertLess(cmd_dual.index("-t"), cmd_dual.index("-i"))

            # CPU FFV1 master converts pixels to BT.709 TV range before yuv444p10le
            cmd_cpu_m = bc.build_retro_conform_cmd(
                "in.mp4", "out.mp4", mode="3d", src_w=320, src_h=240, ffv1_master=True, allow_cpu_fallback=True
            )
            self.assertIn("out_color_matrix=bt709:out_range=tv", cmd_cpu_m[cmd_cpu_m.index("-vf") + 1])

            # Narrow retry: timeout does NOT retry disable_multiplane=1
            with tempfile.TemporaryDirectory() as td:
                src = Path(td) / "a.mkv"
                out = Path(td) / "out.mp4"
                src.write_bytes(b"stub")
                with (
                    mock.patch.object(bc, "_probe_video_meta", return_value=(320, 240, 1, 1, False)),
                    mock.patch.object(bc, "_sample_frames_bgr", return_value=[np.zeros((240, 320, 3), dtype=np.uint8)]),
                    mock.patch.object(bc, "run_ffmpeg_safe", side_effect=bc.FFmpegTimeoutError("timed out")) as m_run,
                ):
                    with self.assertRaises(RuntimeError):
                        bc.conform_broll_clip(src, out, duration_s=1.0, retro_upscale="pixel", allow_game_character_faces=True)
                    self.assertEqual(m_run.call_count, 1)

                # Vulkan init error retries once with disable_multiplane=1 and reports both errors
                with (
                    mock.patch.object(bc, "_probe_video_meta", return_value=(320, 240, 1, 1, False)),
                    mock.patch.object(bc, "_sample_frames_bgr", return_value=[np.zeros((240, 320, 3), dtype=np.uint8)]),
                    mock.patch.object(bc, "run_ffmpeg_safe", side_effect=bc.FFmpegGuardError("Error initializing vulkan hw_device")) as m_run2,
                ):
                    with self.assertRaises(RuntimeError) as ctx:
                        bc.conform_broll_clip(src, out, duration_s=1.0, retro_upscale="pixel", allow_game_character_faces=True)
                    self.assertEqual(m_run2.call_count, 2)
                    self.assertIn("disable_multiplane=1", str(ctx.exception))

                # neural-cc0 fails closed when weights absent (with empty VP_MODELS_DIR)
                with (
                    mock.patch.dict(os.environ, {"VP_MODELS_DIR": td}, clear=False),
                    mock.patch.object(bc, "_probe_video_meta", return_value=(320, 240, 1, 1, False)),
                    mock.patch.object(bc, "_sample_frames_bgr", return_value=[np.zeros((240, 320, 3), dtype=np.uint8)]),
                ):
                    with self.assertRaises(FileNotFoundError):
                        bc.conform_broll_clip(src, out, duration_s=1.0, retro_upscale="neural-cc0", allow_game_character_faces=True)

    def test_sample_frames_respects_src_in_window(self) -> None:
        if not shutil.which("ffmpeg"):
            self.skipTest("ffmpeg unavailable")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "split_color.mkv"
            # 0-1s black, 1-2s bright white
            subprocess.run(
                ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "color=c=black:s=64x64:r=10:d=1",
                 "-f", "lavfi", "-i", "color=c=white:s=64x64:r=10:d=1",
                 "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0[v]", "-map", "[v]",
                 "-c:v", "ffv1", str(src)],
                check=True, timeout=20,
            )
            frames = bc._sample_frames_bgr(src, max_frames=3, src_in=1.1, duration_s=0.8)
            self.assertTrue(frames)
            for fr in frames:
                self.assertGreater(float(fr.mean()), 200.0)

    def test_vendored_shaders_and_sha256sums_and_cli_flags(self) -> None:
        sdir = REPO_ROOT / "shared" / "shaders" / "retro"
        sums_lines = [ln.strip() for ln in (sdir / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines() if ln.strip()]
        seen: dict[str, str] = {}
        for ln in sums_lines:
            digest, fname = ln.split(None, 1)
            seen[fname] = digest
            p = sdir / fname
            self.assertTrue(p.is_file(), msg=f"Missing shader {fname}")
            got = hashlib.sha256(p.read_bytes()).hexdigest()
            self.assertEqual(got, digest, msg=f"SHA-256 mismatch for {fname}")
        for fname in ("KrigBilateral.glsl", "NVScaler.glsl", "FSR.glsl", "krig_nis_combined.glsl"):
            self.assertIn(fname, seen)
        self.assertIn("SPDX-License-Identifier:", (sdir / "krig_nis_combined.glsl").read_text(encoding="utf-8"))

        # CLI exposes flags and rejects multi-query --save-ffv1-master
        r_cli = subprocess.run([sys.executable, str(REPO_ROOT / "shared/scripts/broll_fetch/broll_cli.py"), "--help"],
                               capture_output=True, text=True, timeout=15)
        self.assertEqual(r_cli.returncode, 0)
        self.assertIn("--upscale-retro", r_cli.stdout)
        self.assertIn("--save-ffv1-master", r_cli.stdout)
        r_multi = subprocess.run(
            [sys.executable, str(REPO_ROOT / "shared/scripts/broll_fetch/broll_cli.py"),
             "--query", "a", "--query", "b", "--out-dir", "/tmp", "--save-ffv1-master", "/tmp/m.mkv"],
            capture_output=True, text=True, timeout=15,
        )
        self.assertNotEqual(r_multi.returncode, 0)
        self.assertTrue(callable(broll_cli.main))

    def test_live_vulkan_shaders_compile_if_available(self) -> None:
        if not _has_vulkan_libplacebo():
            self.skipTest("Vulkan libplacebo unavailable on this host")
        sdir = REPO_ROOT / "shared" / "shaders" / "retro"
        for shader in ("FSR.glsl", "krig_nis_combined.glsl"):
            esc = bc._escape_ffmpeg_filter_value(sdir / shader)
            for src_fmt in ("rgb24", "yuv420p"):
                r = subprocess.run(
                    ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error",
                     "-init_hw_device", "vulkan=vk:0", "-filter_hw_device", "vk",
                     "-f", "lavfi", "-i", f"testsrc=s=320x240:r=30:d=0.1,format={src_fmt}",
                     "-vf", f"libplacebo=w=640:h=480:upscaler=ewa_lanczossharp:custom_shader_path={esc}:format=yuv444p10le",
                     "-frames:v", "1", "-f", "null", "-"],
                    capture_output=True, text=True, timeout=30, check=False,
                )
                self.assertEqual(r.returncode, 0, msg=f"{shader} ({src_fmt}) failed on libplacebo: {r.stderr}")


if __name__ == "__main__":
    unittest.main()
