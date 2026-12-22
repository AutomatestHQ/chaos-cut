#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit and boundary tests for skills/selfie-cam-restore."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "skills/selfie-cam-restore/scripts"))
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import house_standards  # noqa: E402
import selfie_cam_restore as scr  # noqa: E402
import selfie_restore_qa as srqa  # noqa: E402


class TestFirewallsAndContracts(unittest.TestCase):
    def test_spdx_firewall_blocks_forbidden_unverified_and_experimental_by_default(self) -> None:
        scr.check_spdx_firewall(["ffmpeg", "opencv", "yunet", "birefnet", "vitmatte-small", "deepfilternet3", "fastdvdnet", "fastdvdnet-masked"])
        for bad in ("GFPGAN", "CodeFormer", "RestoreFormer", "Real-ESRGAN", "InsightFace", "RVM", "MatAnyone", "RMBG-2.0", "YOLO", "rvrt", "rvrt-tiled"):
            with self.assertRaises(scr.RestorationRefusal, msg=bad):
                scr.check_spdx_firewall(["ffmpeg", bad])
        with self.assertRaises(scr.RestorationRefusal):
            scr.check_spdx_firewall(["ffmpeg", "some-unlisted-proprietary-model"])
        for ab in ("fsrcnnx", "span-x2", "libplacebo"):
            with self.assertRaises(scr.RestorationRefusal, msg=f"default blocked {ab}"):
                scr.check_spdx_firewall(["ffmpeg", ab], experimental_ab=False)
            scr.check_spdx_firewall(["ffmpeg", ab], experimental_ab=True)

    def test_raw_input_lock_refuses_rendered_sidecar_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            missing = Path(td) / "missing.mp4"
            with self.assertRaises(scr.RestorationRefusal):
                scr.check_raw_input_lock(missing)

            p = Path(td) / "clip.mp4"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=64x64:d=0.2:r=30",
                 "-metadata", "comment=pipeline_rendered=true", "-c:v", "libx264", str(p)],
                check=True,
            )
            with self.assertRaises(scr.RestorationRefusal):
                scr.check_raw_input_lock(p)
            res = subprocess.run(
                [sys.executable, str(REPO_ROOT / "skills/selfie-cam-restore/scripts/selfie_cam_restore.py"),
                 "run", "--input", str(p), "--work-dir", str(Path(td) / "w"), "--output", str(Path(td) / "out.mp4")],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(res.returncode, 2)

            p2 = Path(td) / "sidecar.mp4"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=64x64:d=0.2:r=30",
                 "-c:v", "libx264", str(p2)],
                check=True,
            )
            p2.with_suffix(".mp4.meta.json").write_text(json.dumps({"pipeline_rendered": True}), encoding="utf-8")
            with self.assertRaises(scr.RestorationRefusal):
                scr.check_raw_input_lock(p2)

    def test_stage5_upscale_cap_refused_unless_input_limited(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            src = d / "src.mkv"
            zones = d / "z.npz"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=64x64:d=0.1:r=30",
                 "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le", str(src)],
                check=True,
            )
            z = np.zeros((3, 32, 32), dtype=np.uint8)
            np.savez_compressed(zones, w_detail=z, w_skin=z, w_torso=z)
            with self.assertRaises(scr.RestorationRefusal):
                scr.stage5_upscale_and_region_cas(src, zones, d / "bad.mkv", target_wh=(128, 128), input_limited=False)
            ok_out = scr.stage5_upscale_and_region_cas(src, zones, d / "ok.mkv", target_wh=(128, 128), input_limited=True)
            self.assertTrue(ok_out.is_file())


class TestImageMathAndStreaming(unittest.TestCase):
    def _synthetic_portrait_pair(self, h: int = 192, w: int = 160) -> tuple[np.ndarray, np.ndarray, dict]:
        rng = np.random.default_rng(7)
        bgr = np.full((h, w, 3), 35, dtype=np.float32)
        bgr[125:, 30:130] = (25.0, 25.0, 28.0)
        cv2.ellipse(bgr, (80, 72), (34, 44), 0, 0, 360, (110.0, 130.0, 165.0), -1)
        cv2.circle(bgr, (66, 60), 4, (20.0, 20.0, 20.0), -1)
        cv2.circle(bgr, (94, 60), 4, (20.0, 20.0, 20.0), -1)
        stubble = (rng.integers(0, 2, size=(h, w)) * 55 - 28).astype(np.float32)
        mask_beard = np.zeros((h, w), dtype=bool)
        mask_beard[92:118, 56:104] = True
        bgr[mask_beard] += stubble[mask_beard, None]

        alpha = np.zeros((h, w), dtype=np.float32)
        cv2.ellipse(alpha, (80, 72), (38, 48), 0, 0, 360, 1.0, -1)
        alpha[115:, 30:130] = 1.0
        track = {
            "bbox": (46.0, 28.0, 68.0, 88.0),
            "right_eye": (66.0, 60.0),
            "left_eye": (94.0, 60.0),
            "nose": (80.0, 78.0),
            "right_mouth": (68.0, 94.0),
            "left_mouth": (92.0, 94.0),
        }
        return np.clip(bgr, 0.0, 255.0).astype(np.uint8), alpha, track

    def test_four_zone_partition_of_unity_and_beard_mask(self) -> None:
        bgr, alpha, track = self._synthetic_portrait_pair()
        wd, ws, wt, wb = scr.build_four_zone_masks(bgr, alpha, track, sigma_residual=2.0)
        total = wd + ws + wt + wb
        self.assertLess(float(np.max(np.abs(total - 1.0))), 1e-4)
        self.assertGreater(float(wd[60, 66]), 0.7)
        self.assertGreater(float(np.mean(wd[96:112, 68:92])), 0.5)
        self.assertGreater(float(wb[5, 5]), 0.99)
        self.assertGreater(float(ws[68, 80]), 0.4)

    def test_guided_filter_flat_and_step_edge(self) -> None:
        flat = np.full((32, 32), 42.0, dtype=np.float32)
        out_flat = scr.guided_filter_gray(flat / 255.0, flat, radius=4, eps=1e-4)
        self.assertLess(float(np.max(np.abs(out_flat - 42.0))), 1e-4)

        img = np.zeros((64, 64), dtype=np.float32)
        img[:, 32:] = 100.0
        out = scr.guided_filter_gray(img / 255.0, img, radius=4, eps=(4.0 / 255.0) ** 2)
        self.assertLess(float(np.mean(out[:, :28])), 1.0)
        self.assertGreater(float(np.mean(out[:, 36:])), 99.0)

    def test_temporal_denoise_stream_ring_and_occlusion_gate(self) -> None:
        base_bgr, alpha, track = self._synthetic_portrait_pair()
        rng = np.random.default_rng(12)
        frames = []
        for idx in range(7):
            f = base_bgr.astype(np.float32) + rng.normal(0.0, 7.5, size=base_bgr.shape).astype(np.float32)
            if idx != 2:
                cv2.rectangle(f, (10 + idx * 12, 130), (30 + idx * 12, 155), (240.0, 240.0, 240.0), -1)
            frames.append(cv2.cvtColor(np.clip(f, 0.0, 255.0).astype(np.uint8), cv2.COLOR_BGR2YCrCb).astype(np.float32))

        out_ycc, _ = scr.temporal_denoise_window(frames[:5], 2, alpha, track)
        self.assertLess(float(np.max(out_ycc[135:150, 34:42, 0])), 75.0)
        self.assertLess(scr.immerkaer_sigma(out_ycc[55:85, 70:90, 0]), scr.immerkaer_sigma(frames[2][55:85, 70:90, 0]))

        streamed = list(scr.stream_temporal_denoise(iter(frames), iter([alpha] * len(frames))))
        self.assertEqual(len(streamed), len(frames))

        # Long alpha count (> frames) must raise RuntimeError
        with self.assertRaises(RuntimeError):
            list(scr.stream_temporal_denoise(iter(frames), iter([alpha] * (len(frames) + 2))))

    def test_a0_delight_dark_pixels_empty_mask_and_ycrcb_hue_lock(self) -> None:
        bgr, _, _ = self._synthetic_portrait_pair()
        shadowed = bgr.astype(np.float32)
        shadowed[45:72, 55:105] *= 0.65
        shadowed[60, 66] = (0.0, 0.0, 0.0)  # pure black pupil inside active mask
        face_mask = np.zeros(bgr.shape[:2], dtype=np.float32)
        cv2.ellipse(face_mask, (80, 72), (34, 44), 0, 0, 360, 1.0, -1)
        out, stats = scr.apply_a0_delight(shadowed, face_mask, max_lift=0.06)
        self.assertGreaterEqual(stats["lightmap_min"], 1.0)
        self.assertGreaterEqual(stats["face_min_ratio"], 0.99)
        self.assertLessEqual(stats["lightmap_max"], 1.06 + 1e-4)
        self.assertGreaterEqual(float(np.mean(out[48:68, 60:100])), float(np.mean(shadowed[48:68, 60:100])))

        # Empty mask leaves image unchanged cleanly
        out_empty, st_empty = scr.apply_a0_delight(shadowed, np.zeros_like(face_mask))
        self.assertEqual(st_empty["face_min_ratio"], 1.0)
        self.assertLess(float(np.max(np.abs(out_empty - shadowed))), 1e-4)

        # Native YCrCb delight keeps vectorscope skin hue invariant
        ycc = np.zeros((96, 96, 3), dtype=np.float32)
        ycc[..., 0] = 75.0
        ycc[:48, :, 0] = 60.0
        ycc[..., 1] = 148.0
        ycc[..., 2] = 116.0
        out_ycc, st_ycc = scr.apply_a0_delight_ycrcb(ycc, np.ones((96, 96), dtype=np.float32))
        self.assertGreaterEqual(st_ycc["face_min_ratio"], 0.99)
        hue_in = np.degrees(np.arctan2(ycc[..., 1] - 128.0, ycc[..., 2] - 128.0)) % 360.0
        hue_out = np.degrees(np.arctan2(out_ycc[..., 1] - 128.0, out_ycc[..., 2] - 128.0)) % 360.0
        self.assertLess(float(np.max(np.abs(hue_in - hue_out))), 0.25)

    def test_region_cas_zero_on_bg_sharpens_detail_and_respects_cap(self) -> None:
        xx = np.arange(64, dtype=np.float32)[None, :]
        y = np.broadcast_to(np.where((xx % 4) < 2, 70.0, 170.0), (64, 64)).copy()
        wd = np.zeros_like(y)
        ws = np.zeros_like(y)
        wt = np.zeros_like(y)
        wb = np.ones_like(y)
        out_bg = scr.apply_region_cas(y, wd, ws, wt, wb)
        self.assertLess(float(np.max(np.abs(out_bg - y))), 1e-4)

        wd[:] = 1.0
        wb[:] = 0.0
        out_det = scr.apply_region_cas(y, wd, ws, wt, wb)
        self.assertGreater(float(np.max(np.abs(out_det - y))), 0.5)
        out_cap0 = scr.apply_region_cas(y, wd, ws, wt, wb, max_strength=0.0)
        self.assertLess(float(np.max(np.abs(out_cap0 - y))), 1e-4)


class TestRestorationQA(unittest.TestCase):
    def test_bt709_yuv444p_qa_roundtrip_and_failure_boundaries(self) -> None:
        h, w = 160, 160
        raw_ycc = np.zeros((h, w, 3), dtype=np.uint8)
        raw_ycc[..., 0] = 86
        raw_ycc[..., 1] = 148
        raw_ycc[..., 2] = 116
        raw_ycc[60:120, 40:120, 0] = np.where((np.indices((60, 80))[1] % 2) == 0, 78, 94).astype(np.uint8)

        with tempfile.TemporaryDirectory() as td:
            mkv = Path(td) / "bt709.mkv"
            planes = scr.ycrcb_to_yuv444p_u8(raw_ycc)
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv444p", "-s", f"{w}x{h}", "-r", "30",
                "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-i", "-",
                "-vf", "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709",
                "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
                "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", str(mkv),
            ], input=planes.tobytes() * 3, check=True)
            decoded = srqa._read_sampled_ycrcb(mkv, 0.0, 0.2, 3)
            self.assertEqual(len(decoded), 3)
            ok_res = srqa.evaluate_restoration_pair(
                decoded, decoded, face_roi=(20, 10, 60, 40), detail_roi=(40, 60, 80, 60),
                has_replacement_bg=True, input_is_ycrcb=True,
            )
            self.assertTrue(ok_res["ok"], ok_res["failures"])
            self.assertAlmostEqual(ok_res["metrics"]["face_mean_y"], 86.0, delta=0.5)
            self.assertAlmostEqual(ok_res["metrics"]["skin_hue_deg"], 120.96, delta=0.5)

        raw_pair = [raw_ycc, raw_ycc.copy()]
        # <2 frames raises ValueError
        with self.assertRaises(ValueError):
            srqa.evaluate_restoration_pair([raw_ycc], [raw_ycc], (30, 30, 40, 40), (40, 60, 40, 40), input_is_ycrcb=True)

        # Out-of-range face_mean_y and skin_hue_deg + high speckle + boil must fail
        rng = np.random.default_rng(3)
        bad = raw_ycc.copy().astype(np.int16)
        bad[..., 0] = 45  # too dark
        bad[..., 1] = 170  # drifted hue
        bad[..., 2] = 150
        bad_pair = []
        for idx in range(3):
            b = np.clip(bad + rng.integers(-25, 26, size=(h, w, 1)), 16, 235).astype(np.uint8)
            bad_pair.append(b)
        bad_res = srqa.evaluate_restoration_pair(
            [raw_ycc] * 3, bad_pair, face_roi=(20, 10, 60, 40), detail_roi=(40, 60, 80, 60),
            bg_roi=(0, 0, 32, 32), has_replacement_bg=False, input_is_ycrcb=True,
        )
        self.assertFalse(bad_res["ok"])
        joined = " | ".join(bad_res["failures"])
        for want in ("face_speckle_pct", "face_mean_y", "skin_hue_deg", "static_boil_tdiff_hp"):
            self.assertIn(want, joined, bad_res["failures"])

        # Heavy blur breaks detail retention (<0.92) & identity SSIM (<0.97) when evaluated on patterned region
        blurred = cv2.GaussianBlur(raw_ycc, (15, 15), 5.0)
        blur_res = srqa.evaluate_restoration_pair(
            raw_pair, [blurred, blurred.copy()], face_roi=(40, 60, 80, 60), detail_roi=(40, 60, 80, 60),
            has_replacement_bg=True, input_is_ycrcb=True,
        )
        self.assertFalse(blur_res["ok"])
        self.assertTrue(any("character_detail_retention" in f for f in blur_res["failures"]), blur_res["failures"])
        self.assertTrue(any("face_identity_ssim_vs_lanczos" in f for f in blur_res["failures"]), blur_res["failures"])

    def test_stage4_bt709_matrix_and_qa_cli_with_matte(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            raw_ycc = np.zeros((96, 96, 3), dtype=np.uint8)
            raw_ycc[..., 0] = 86
            raw_ycc[..., 1] = 148
            raw_ycc[..., 2] = 116
            in_mkv = d / "in_bt709.mkv"
            planes = scr.ycrcb_to_yuv444p_u8(raw_ycc)
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "yuv444p", "-s", "96x96", "-r", "30",
                "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-i", "-",
                "-vf", "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709",
                "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
                "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", str(in_mkv),
            ], input=planes.tobytes() * 5, check=True)
            graded = scr.stage4_grade_and_optional_composite(in_mkv, d / "graded.mkv", apply_vignette=False)
            dec = srqa._read_sampled_ycrcb(graded, 0.0, 0.2, 3)
            # House grade shifts skin slightly, must remain cleanly near target line with no BT.601 skew
            cb = float(np.mean(dec[0][..., 2])) - 128.0
            cr = float(np.mean(dec[0][..., 1])) - 128.0
            hue = (np.degrees(np.arctan2(cr, cb)) % 360.0)
            self.assertGreater(hue, 114.0)
            self.assertLess(hue, 126.0)

            # Binary full-white alpha yields None on static edge shimmer -> _evaluate_matte must not TypeError
            alpha_mkv = d / "alpha.mkv"
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "96x96", "-r", "30", "-i", "-",
                "-c:v", "ffv1", "-level", "3", str(alpha_mkv),
            ], input=(np.full((96, 96), 255, dtype=np.uint8).tobytes() * 5), check=True)
            rep, fails = srqa._evaluate_matte(alpha_mkv, in_mkv, 0.0, 0.2, 5, face_box_frac=(0.2, 0.2, 0.6, 0.6))
            self.assertIn("edge_flicker_mean", rep)
            self.assertIsInstance(fails, list)

            # Malformed --detail-roi exits 2 cleanly
            bad_cli = subprocess.run([
                sys.executable, str(REPO_ROOT / "skills/selfie-cam-restore/scripts/selfie_restore_qa.py"),
                "--raw", str(in_mkv), "--restored", str(in_mkv), "--detail-roi", "10:20",
                "--json", str(d / "q.json"), "--ss", "0", "--t", "0.2",
            ], capture_output=True, text=True, check=False)
            self.assertEqual(bad_cli.returncode, 2)


class TestStage3Lifecycle(unittest.TestCase):
    def test_stage3_strict_gpu_refuses_before_spawning_ffmpeg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with (
                mock.patch.dict(os.environ, {"CHAOSCUT_STRICT_GPU": "1"}),
                mock.patch.object(scr.cvd_mod, "try_create_fastdvdnet_session", return_value=(None, "no CUDA")),
                mock.patch.object(scr.subprocess, "Popen") as mock_popen,
            ):
                with self.assertRaises(scr.RestorationRefusal):
                    scr.stage3_temporal_and_delight_and_cas(
                        d / "in.mkv", d / "den.mkv", d / "del.mkv", d / "zones.npz",
                        allow_cpu_fallback=False,
                    )
                self.assertEqual(mock_popen.call_count, 0)

    def test_stage3_missing_alpha_raises_before_spawning_ffmpeg(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with (
                mock.patch.object(scr.cvd_mod, "try_create_fastdvdnet_session") as mock_sess,
                mock.patch.object(scr.subprocess, "Popen") as mock_popen,
            ):
                with self.assertRaises(FileNotFoundError):
                    scr.stage3_temporal_and_delight_and_cas(
                        d / "in.mkv", d / "den.mkv", d / "del.mkv", d / "zones.npz",
                        alpha_mkv=d / "missing_alpha.mkv",
                    )
                self.assertEqual(mock_popen.call_count, 0)
                self.assertEqual(mock_sess.call_count, 0)

    def test_stage3_second_popen_failure_cleans_up_process_and_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            neural_sess = mock.Mock()
            rd_v_proc = mock.Mock()
            rd_v_proc.poll.return_value = None
            rd_v_proc.stdout = mock.Mock()
            with (
                mock.patch.object(scr.cvd_mod, "try_create_fastdvdnet_session", return_value=(neural_sess, "")),
                mock.patch.object(scr, "_ffprobe_dims_fps", return_value=(64, 64, "30", 3)),
                mock.patch.object(scr.subprocess, "Popen", side_effect=[rd_v_proc, OSError("spawn failed")]) as mock_popen,
            ):
                with self.assertRaises(OSError):
                    scr.stage3_temporal_and_delight_and_cas(
                        d / "in.mkv", d / "den.mkv", d / "del.mkv", d / "zones.npz",
                    )
                self.assertEqual(mock_popen.call_count, 2)
                rd_v_proc.kill.assert_called_once_with()
                rd_v_proc.stdout.close.assert_called_once_with()
                rd_v_proc.wait.assert_called_once_with()
                neural_sess.close.assert_called_once_with()

    def test_stage3_broken_pipe_on_close_still_reaps_other_writer_and_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            neural_sess = mock.Mock()
            rd_v_proc = mock.Mock()
            rd_v_proc.poll.return_value = None
            rd_v_proc.stdout = mock.Mock()
            p_den_proc = mock.Mock()
            p_den_proc.poll.return_value = None
            p_den_proc.stdin = mock.Mock()
            p_den_proc.stdin.close.side_effect = BrokenPipeError("broken pipe")
            p_den_proc.wait.return_value = 1
            p_del_proc = mock.Mock()
            p_del_proc.poll.return_value = None
            p_del_proc.stdin = mock.Mock()
            p_del_proc.wait.return_value = 0
            with (
                mock.patch.object(scr.cvd_mod, "try_create_fastdvdnet_session", return_value=(neural_sess, "")),
                mock.patch.object(scr, "_ffprobe_dims_fps", return_value=(64, 64, "30", 3)),
                mock.patch.object(scr.subprocess, "Popen", side_effect=[rd_v_proc, p_den_proc, p_del_proc]),
                mock.patch.object(scr, "stream_temporal_denoise", side_effect=RuntimeError("boom")),
            ):
                with self.assertRaisesRegex(RuntimeError, "boom"):
                    scr.stage3_temporal_and_delight_and_cas(
                        d / "in.mkv", d / "den.mkv", d / "del.mkv", d / "zones.npz",
                    )
            p_den_proc.kill.assert_called_once_with()
            p_den_proc.wait.assert_called_once_with()
            p_del_proc.kill.assert_called_once_with()
            p_del_proc.stdin.close.assert_called_once_with()
            p_del_proc.wait.assert_called_once_with()
            neural_sess.close.assert_called_once_with()

    def test_stage3_decoder_nonzero_exit_raises_runtime_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            neural_sess = mock.Mock()
            rd_v_proc = mock.Mock()
            rd_v_proc.poll.return_value = 0
            rd_v_proc.stdout = mock.Mock()
            rd_v_proc.stdout.close.side_effect = OSError("broken close")
            rd_v_proc.wait.return_value = 1
            p_den_proc = mock.Mock()
            p_den_proc.stdin = mock.Mock()
            p_den_proc.wait.return_value = 0
            p_del_proc = mock.Mock()
            p_del_proc.stdin = mock.Mock()
            p_del_proc.wait.return_value = 0
            with (
                mock.patch.object(scr.cvd_mod, "try_create_fastdvdnet_session", return_value=(neural_sess, "")),
                mock.patch.object(scr, "_ffprobe_dims_fps", return_value=(64, 64, "30", 3)),
                mock.patch.object(scr.subprocess, "Popen", side_effect=[rd_v_proc, p_den_proc, p_del_proc]),
                mock.patch.object(scr, "stream_temporal_denoise", return_value=iter(())),
            ):
                with self.assertRaisesRegex(RuntimeError, "decoder failed"):
                    scr.stage3_temporal_and_delight_and_cas(
                        d / "in.mkv", d / "den.mkv", d / "del.mkv", d / "zones.npz",
                    )
            rd_v_proc.stdout.close.assert_called_once_with()
            rd_v_proc.wait.assert_called_once_with()
            p_den_proc.stdin.close.assert_called_once_with()
            p_den_proc.wait.assert_called_once_with()
            p_del_proc.stdin.close.assert_called_once_with()
            p_del_proc.wait.assert_called_once_with()
            neural_sess.close.assert_called_once_with()

    def test_a0_delight_and_stage5_spawn_cleanup_and_decoder_error(self) -> None:
        import io
        import numpy as np
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            dec = mock.Mock()
            dec.poll.return_value = None
            dec.stdout = mock.Mock()
            with (
                mock.patch.object(scr, "_ffprobe_dims_fps", return_value=(16, 16, "30/1", 1)),
                mock.patch.object(scr.subprocess, "Popen", side_effect=[dec, OSError("enc spawn failed")]),
            ):
                with self.assertRaisesRegex(OSError, "enc spawn failed"):
                    scr.apply_a0_delight_video(d / "in.mkv", d / "out.mkv")
            dec.kill.assert_called_once_with()
            dec.stdout.close.assert_called_once_with()
            dec.wait.assert_called_once_with()

            zpath = d / "zones.npz"
            np.savez(zpath, w_detail=np.zeros((1, 4, 4), np.uint8), w_skin=np.zeros((1, 4, 4), np.uint8), w_torso=np.zeros((1, 4, 4), np.uint8))
            wr = mock.Mock()
            wr.stdin = mock.Mock()
            wr.wait.return_value = 0
            rd = mock.Mock()
            rd.stdout = io.BytesIO(b"")
            rd.wait.return_value = 1
            with (
                mock.patch.object(scr, "_ffprobe_dims_fps", return_value=(16, 16, "30/1", 1)),
                mock.patch.object(scr.subprocess, "Popen", side_effect=[wr, rd]),
            ):
                with self.assertRaisesRegex(RuntimeError, "decoder failed"):
                    scr.stage5_upscale_and_region_cas(d / "in.mkv", zpath, d / "out.mkv")

            # BrokenPipeError on stdin.close() during abnormal exit still kills/waits both partners
            wr2 = mock.Mock()
            wr2.poll.return_value = None
            wr2.stdin = mock.Mock()
            wr2.stdin.close.side_effect = BrokenPipeError("broken pipe")
            wr2.wait.return_value = 1
            rd2 = mock.Mock()
            rd2.poll.return_value = None
            rd2.stdout = mock.Mock()
            rd2.stdout.read.side_effect = RuntimeError("mid-loop boom")
            rd2.wait.return_value = 0
            with (
                mock.patch.object(scr, "_ffprobe_dims_fps", return_value=(16, 16, "30/1", 1)),
                mock.patch.object(scr.subprocess, "Popen", side_effect=[wr2, rd2]),
            ):
                with self.assertRaisesRegex(RuntimeError, "mid-loop boom"):
                    scr.stage5_upscale_and_region_cas(d / "in.mkv", zpath, d / "out.mkv")
            wr2.kill.assert_called_once_with()
            wr2.wait.assert_called_once_with()
            rd2.kill.assert_called_once_with()
            rd2.wait.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
