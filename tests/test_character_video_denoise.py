#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Deterministic regression tests for ChaosCut character-focused video denoiser & safe upscaler."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
MOD_PATH = REPO_ROOT / "skills/temporal-denoise/scripts/character_video_denoise.py"


def _load_mod():
    spec = importlib.util.spec_from_file_location("character_video_denoise", MOD_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["character_video_denoise"] = mod
    spec.loader.exec_module(mod)
    return mod


class TestCharacterVideoDenoise(unittest.TestCase):
    def test_spdx_firewall_blocks_nc_gpl_and_unverified_models(self) -> None:
        mod = _load_mod()
        for bad in ("codeformer", "gfpgan", "rvm", "sadtalker", "ic-light-flux-dev", "rvrt", "rvrt-tiled", "unlisted-proprietary"):
            rc_bad, rep_bad = mod.audit_spdx_models(["birefnet", bad])
            self.assertEqual(rc_bad, 2, bad)
            self.assertFalse(rep_bad["commercial_safe"], bad)

        rc_ok, rep_ok = mod.audit_spdx_models(["birefnet", "vitmatte-small", "fastdvdnet", "raft-small", "scunet-real-psnr"])
        self.assertEqual(rc_ok, 0)
        self.assertTrue(rep_ok["commercial_safe"])
        self.assertEqual(rep_ok["experimental_ab_only"], ["raft-small"])

    def test_yunet_temporal_jump_and_vertical_plausibility_filter(self) -> None:
        mod = _load_mod()
        h = 1920
        prev = np.array([340.0, 260.0, 380.0, 480.0], dtype=np.float32)
        # Lower-frame false box (y >= 0.55*H = 1056) must be rejected
        low_false = np.array([[340.0, 1100.0, 400.0, 480.0]], dtype=np.float32)
        self.assertIsNone(mod.filter_plausible_yunet_detection(low_false, h, prev_det=prev))
        # Teleport jump (> 0.18*H = 345.6 px) must be rejected
        jump_false = np.array([[850.0, 260.0, 380.0, 480.0]], dtype=np.float32)
        self.assertIsNone(mod.filter_plausible_yunet_detection(jump_false, h, prev_det=prev))
        # Plausible steady detection with 5-point landmarks preserved
        good = np.array([[355.0, 270.0, 380.0, 480.0, 450, 420, 620, 420, 535, 510, 470, 610, 600, 610, 0.99]], dtype=np.float32)
        kept = mod.filter_plausible_yunet_detection(good, h, prev_det=prev)
        self.assertIsNotNone(kept)
        self.assertEqual(len(kept), 14)

        sys.path.insert(0, str(REPO_ROOT / "skills/video-matting-flicker-free/scripts"))
        import face_boxes as fb  # noqa: E402
        filtered = fb.filter_plausible_raw_boxes([[340, 260, 380, 480], [340, 1200, 380, 480], [850, 260, 380, 480], [350, 265, 380, 480]], 1920)
        self.assertIsNotNone(filtered[0])
        self.assertIsNone(filtered[1])
        self.assertIsNone(filtered[2])
        self.assertIsNotNone(filtered[3])

    def test_character_zones_partition_of_unity_and_detail_preservation(self) -> None:
        mod = _load_mod()
        rng = np.random.default_rng(42)
        h, w = 320, 240
        clean_frames, noisy_frames, alphas, boxes = [], [], [], []

        for t in range(7):
            dy = int(round(2.0 * np.sin(t * 0.7)))
            img = np.full((h, w, 3), (138, 142, 145), dtype=np.uint8)
            alpha = np.zeros((h, w), dtype=np.uint8)
            cv2.ellipse(img, (120, 265 + dy), (78, 70), 0, 0, 360, (38, 40, 44), -1)
            cv2.ellipse(alpha, (120, 265 + dy), (78, 70), 0, 0, 360, 255, -1)

            fx, fy, fw, fh = 72, 68 + dy, 96, 124
            cv2.ellipse(img, (120, 130 + dy), (46, 60), 0, 0, 360, (118, 138, 168), -1)
            cv2.ellipse(alpha, (120, 130 + dy), (46, 60), 0, 0, 360, 255, -1)

            cv2.circle(img, (100, 112 + dy), 6, (25, 25, 28), -1)
            cv2.circle(img, (140, 112 + dy), 6, (25, 25, 28), -1)
            for bx in range(86, 155, 3):
                for by in range(152 + dy, 182 + dy, 4):
                    img[by : min(h, by + 2), bx] = (28, 30, 35)

            clean_frames.append(img.copy())
            ycc = cv2.cvtColor(img, cv2.COLOR_BGR2YCrCb).astype(np.float32)
            ycc[..., 0] += rng.normal(0, 9.5, (h, w))
            ycc[..., 1] += cv2.resize(rng.normal(0, 11.0, (h // 6, w // 6)).astype(np.float32), (w, h))
            ycc[..., 2] += cv2.resize(rng.normal(0, 11.0, (h // 6, w // 6)).astype(np.float32), (w, h))
            noisy_frames.append(cv2.cvtColor(np.clip(ycc + 0.5, 0, 255).astype(np.uint8), cv2.COLOR_YCrCb2BGR))
            alphas.append(alpha)
            boxes.append((fx, fy, fw, fh))

        cfg = mod.CharacterDenoiseConfig(target_width=360, target_height=480)
        dn = mod.denoise_character_window(noisy_frames[1:6], 2, alphas[3], boxes[3], cfg=cfg)
        zones = mod.build_character_zone_weights(cv2.cvtColor(dn, cv2.COLOR_BGR2GRAY).astype(np.float32), alphas[3], boxes[3])
        unity_err = float(np.max(np.abs(zones["detail"] + zones["skin"] + zones["torso"] + zones["bg"] - 1.0)))
        self.assertLess(unity_err, 1e-4)

        fin = mod.region_weighted_cas_and_upscale(dn, zones, w, h, cfg)
        dy3 = int(round(2.0 * np.sin(3 * 0.7)))
        y_clean = cv2.cvtColor(clean_frames[3], cv2.COLOR_BGR2YCrCb)[..., 0]
        y_noisy = cv2.cvtColor(noisy_frames[3], cv2.COLOR_BGR2YCrCb)[..., 0]
        y_fin = cv2.cvtColor(fin, cv2.COLOR_BGR2YCrCb)[..., 0]

        cheek_noisy_spk = float((np.abs(y_noisy[120 + dy3 : 145 + dy3, 86:154].astype(np.float32) - cv2.medianBlur(y_noisy[120 + dy3 : 145 + dy3, 86:154], 5)) > 10.0).mean() * 100.0)
        cheek_fin_spk = float((np.abs(y_fin[120 + dy3 : 145 + dy3, 86:154].astype(np.float32) - cv2.medianBlur(y_fin[120 + dy3 : 145 + dy3, 86:154], 5)) > 10.0).mean() * 100.0)
        self.assertLess(cheek_fin_spk, cheek_noisy_spk * 0.15)

        beard_clean_shp = float(np.abs(cv2.Laplacian(y_clean[152 + dy3 : 182 + dy3, 86:155].astype(np.float32), cv2.CV_32F)).mean())
        beard_fin_shp = float(np.abs(cv2.Laplacian(y_fin[152 + dy3 : 182 + dy3, 86:155].astype(np.float32), cv2.CV_32F)).mean())
        self.assertGreaterEqual(beard_fin_shp, beard_clean_shp * 0.92)

    def test_cli_audit_emit_config_and_house_standards_sync(self) -> None:
        res_ok = subprocess.run(
            [sys.executable, str(MOD_PATH), "audit-spdx", "birefnet", "vitmatte-small", "fastdvdnet", "raft-small", "scunet-real-psnr"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(res_ok.returncode, 0, res_ok.stderr)
        self.assertTrue(json.loads(res_ok.stdout)["commercial_safe"])

        for bad in ("codeformer", "unknown-tool"):
            res_bad = subprocess.run(
                [sys.executable, str(MOD_PATH), "audit-spdx", bad],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(res_bad.returncode, 2, bad)

        res_cfg_blocked = subprocess.run(
            [sys.executable, str(MOD_PATH), "emit-config", "--backend", "rvrt-tiled"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(res_cfg_blocked.returncode, 2)

        res_cfg = subprocess.run(
            [sys.executable, str(MOD_PATH), "emit-config", "--backend", "fastdvdnet-masked"],
            capture_output=True, text=True, check=False,
        )
        self.assertEqual(res_cfg.returncode, 0, res_cfg.stderr)
        cfg = json.loads(res_cfg.stdout)
        self.assertEqual(cfg["max_vram_mib"], 4740)

        hs = json.loads((REPO_ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
        self.assertEqual(hs["qa_thresholds"]["character_detail_retention_min"], 0.92)
        self.assertEqual(
            hs["picture"]["character_video_denoise"]["script"],
            "skills/temporal-denoise/scripts/character_video_denoise.py",
        )

    def test_stream_bt709_upscale_cap_and_alpha_mismatch(self) -> None:
        mod = _load_mod()
        # BT.709 roundtrip check
        sample_bgr = np.array([[[110, 130, 165], [40, 80, 120]]], dtype=np.uint8)
        rt = mod.ycrcb_to_bgr_bt709(mod.bgr_to_ycrcb_bt709(sample_bgr))
        self.assertLessEqual(int(np.max(np.abs(rt.astype(np.int16) - sample_bgr.astype(np.int16)))), 2)

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            in_mkv = d / "in.mkv"
            alp_half = d / "alpha_half.mkv"
            alp_bad = d / "alpha_bad.mkv"
            out_mkv = d / "out.mkv"

            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x808080:s=64x64:r=30",
                "-frames:v", "2",
                "-vf", "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709",
                "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
                "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                str(in_mkv),
            ], check=True)
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=white:s=32x32:r=30",
                "-frames:v", "2",
                "-c:v", "ffv1", "-level", "3", "-pix_fmt", "gray", str(alp_half),
            ], check=True)
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=white:s=64x64:r=30",
                "-frames:v", "6",
                "-c:v", "ffv1", "-level", "3", "-pix_fmt", "gray", str(alp_bad),
            ], check=True)

            # Upscale > 1.15x refused unless --input-limited
            bad_up = subprocess.run([
                sys.executable, str(MOD_PATH), "denoise-video",
                "--in", str(in_mkv), "--out", str(d / "bad_up.mkv"), "--upscale", "128x128",
            ], capture_output=True, text=True, check=False)
            self.assertEqual(bad_up.returncode, 2)

            bad_fmt = subprocess.run([
                sys.executable, str(MOD_PATH), "denoise-video",
                "--in", str(in_mkv), "--out", str(d / "bad_fmt.mkv"), "--upscale", "8x8",
            ], capture_output=True, text=True, check=False)
            self.assertEqual(bad_fmt.returncode, 2)

            # Valid CLI run with half-res alpha + --input-limited + --cas-last (explicit CPU test mode)
            ok_up = subprocess.run([
                sys.executable, str(MOD_PATH), "denoise-video",
                "--in", str(in_mkv), "--alpha", str(alp_half), "--out", str(out_mkv),
                "--upscale", "128x128", "--input-limited", "--cas-last",
                "--backend", "dis-wiener", "--device", "cpu",
            ], capture_output=True, text=True, check=False)
            self.assertEqual(ok_up.returncode, 0, ok_up.stderr)
            rep = json.loads(ok_up.stdout)
            self.assertEqual(rep["frames"], 2)
            self.assertEqual(rep["output_size"], [128, 128])

            probe = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames",
                "-show_entries", "stream=pix_fmt,color_range,color_space,color_transfer,color_primaries,nb_read_frames",
                "-of", "json", str(out_mkv),
            ], text=True))["streams"][0]
            self.assertEqual(probe["pix_fmt"], "yuv444p10le")
            self.assertEqual(probe["color_space"], "bt709")
            self.assertEqual(probe["color_transfer"], "bt709")
            self.assertEqual(probe["color_primaries"], "bt709")
            self.assertEqual(probe["color_range"], "tv")
            self.assertEqual(int(probe["nb_read_frames"]), 2)

            # Alpha frame count mismatch raises RuntimeError
            with self.assertRaises(RuntimeError):
                mod.process_video_stream(in_mkv, d / "mismatch.mkv", alpha_video=alp_bad)

    def test_multiscale_noise_sigma_and_calibrated_zone_floors(self) -> None:
        mod = _load_mod()
        rng = np.random.default_rng(123)
        h, w = 128, 128
        # Simulate 2x2 H.264 macroblock noise: 1x Immerkaer under-reports, while 2x + temporal MAD detect it
        frames = []
        for _ in range(3):
            block = rng.normal(90.0, 4.5, (h // 2, w // 2)).astype(np.float32)
            up2 = np.repeat(np.repeat(block, 2, axis=0), 2, axis=1)
            frames.append(np.clip(up2, 0, 255).astype(np.float32))
        s1 = mod.immerkaer_sigma(frames[1])
        metrics = mod.estimate_multiscale_noise_metrics(frames[1], nbr_y_frames=[frames[0], frames[2]])
        self.assertLess(s1, 1.5, f"Expected 1x Immerkaer to under-report 2x2 block noise, got {s1}")
        self.assertGreater(metrics["sigma_2x"], 3.0, metrics)
        self.assertGreater(metrics["sigma_temporal_mad"], 2.5, metrics)
        self.assertGreater(metrics["sigma_combined"], 3.0, metrics)

        # Even when sigma_y=0.5 (compressed phone footage), build_neural_zone_noise_map keeps skin/torso/bg
        # inside FastDVDnet's [5..50]/255 active manifold while protecting detail micro-texture.
        zones = {
            "detail": np.zeros((h, w), dtype=np.float32),
            "skin": np.zeros((h, w), dtype=np.float32),
            "torso": np.zeros((h, w), dtype=np.float32),
            "bg": np.zeros((h, w), dtype=np.float32),
        }
        zones["detail"][:32, :] = 1.0
        zones["skin"][32:64, :] = 1.0
        zones["torso"][64:96, :] = 1.0
        zones["bg"][96:, :] = 1.0
        nmap_low = mod.build_neural_zone_noise_map(0.5, zones)
        self.assertLessEqual(float(nmap_low[16, 16]) * 255.0, 2.5)
        self.assertGreaterEqual(float(nmap_low[48, 48]) * 255.0, 7.0)
        self.assertGreaterEqual(float(nmap_low[80, 80]) * 255.0, 12.0)
        self.assertGreaterEqual(float(nmap_low[112, 112]) * 255.0, 14.0)

        # Verify default chroma_preclean=True and multiscale telemetry in process_video_stream
        cfg = mod.CharacterDenoiseConfig(backend="dis-wiener")
        self.assertTrue(cfg.chroma_preclean)
        self.assertEqual(cfg.detail_neural_blend, 0.35)
        self.assertEqual(cfg.neural_sigma_detail, 0.25)

        # Verify mocked FastDVDnet path passes calibrated noise_map floors and preserves detail blend
        captured_nmaps: list[np.ndarray] = []

        class _FakeFastDVDnetSess:
            def denoise_rgb_window(self, rgb_win, nmap, frame_ids5=None):
                captured_nmaps.append(nmap.copy())
                return rgb_win[2].copy()

        rng2 = np.random.default_rng(7)
        ycc_win = []
        for _ in range(5):
            arr = np.full((96, 96, 3), 128.0, dtype=np.float32)
            arr[..., 0] = np.clip(90.0 + rng2.normal(0.0, 0.5, (96, 96)), 16.0, 235.0)
            ycc_win.append(arr)
        alpha96 = np.zeros((96, 96), dtype=np.uint8)
        alpha96[16:88, 16:80] = 255
        out_neural = mod.denoise_character_ycrcb_window(
            ycc_win, 2, alpha_u8=alpha96, face_box_xywh=(24, 18, 48, 54),
            cfg=mod.CharacterDenoiseConfig(), neural_session=_FakeFastDVDnetSess(), frame_ids=[0, 1, 2, 3, 4],
        )
        self.assertEqual(len(captured_nmaps), 1)
        self.assertEqual(out_neural.shape, (96, 96, 3))
        self.assertGreaterEqual(float(captured_nmaps[0][48, 48]) * 255.0, 7.0)
        self.assertGreaterEqual(float(captured_nmaps[0][8, 8]) * 255.0, 14.0)

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            in_mkv = d / "in.mkv"
            out_mkv = d / "out.mkv"
            subprocess.run([
                "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=64x64:r=30",
                "-frames:v", "4", "-c:v", "ffv1", "-pix_fmt", "yuv444p10le", str(in_mkv),
            ], check=True)
            rep = mod.process_video_stream(in_mkv, out_mkv, cfg=cfg)
            m = rep["metrics"]
            self.assertTrue(m["chroma_preclean_applied"])
            self.assertGreater(m["raw_sigma_temporal_mad_mean"], 0.0)
            self.assertGreater(m["denoised_sigma_temporal_mad_mean"], 0.0)
            for k in (
                "raw_multiscale_sigma_mean",
                "denoised_multiscale_sigma_mean",
                "raw_sigma_1x_mean",
                "raw_sigma_2x_mean",
                "raw_sigma_temporal_mad_mean",
                "denoised_sigma_1x_mean",
                "denoised_sigma_2x_mean",
                "denoised_sigma_temporal_mad_mean",
                "neural_zone_sigma_floor_8bit",
            ):
                self.assertIn(k, m, m)

    def test_raft_scunet_spdx_lock_and_architecture(self):
        mod = _load_mod()
        rc, rep = mod.audit_spdx_models(["raft-small", "scunet-real-psnr", "raft-scunet"])
        self.assertEqual(rc, 0, rep)
        self.assertIn("raft-scunet", mod.ALLOWED_BACKENDS)

        proc_blocked = subprocess.run(
            [sys.executable, str(MOD_PATH), "emit-config", "--backend", "raft-scunet"],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(proc_blocked.returncode, 0)
        self.assertIn("experimental-ab", proc_blocked.stderr)

        proc = subprocess.run(
            [sys.executable, str(MOD_PATH), "emit-config", "--backend", "raft-scunet", "--experimental-ab"],
            capture_output=True,
            text=True,
            check=True,
        )
        cfg = json.loads(proc.stdout)
        self.assertEqual(cfg["backend"], "raft-scunet")

        scu_spec = mod._locked_model_spec("scunet-real-psnr")
        raft_spec = mod._locked_model_spec("raft-small")
        self.assertTrue(scu_spec.get("sha256"))
        self.assertTrue(raft_spec.get("sha256"))

        with tempfile.TemporaryDirectory() as td:
            bad_scu = Path(td) / "scu.pth"
            bad_raft = Path(td) / "raft.pth"
            bad_scu.write_bytes(b"corrupt")
            bad_raft.write_bytes(b"corrupt")
            with self.assertRaises(RuntimeError):
                mod.resolve_raft_scunet_weights_paths(bad_scu, bad_raft, verify_sha256=True)

        if importlib.util.find_spec("torch") is not None:
            import torch

            net = mod.build_scunet_torch_module().eval()
            self.assertEqual(len(net.state_dict()), 540)
            with torch.inference_mode():
                y = net(torch.rand(1, 3, 64, 64))
                y_small = net(torch.rand(1, 3, 24, 24))
            self.assertEqual(tuple(y.shape), (1, 3, 64, 64))
            self.assertEqual(tuple(y_small.shape), (1, 3, 24, 24))
            self.assertTrue(torch.isfinite(y).all().item())
            self.assertTrue(torch.isfinite(y_small).all().item())

            # P0 #1: verify exterior tile blend window never zeroes out frame border
            dummy_sess = mod.RaftScunetStreamingSession.__new__(mod.RaftScunetStreamingSession)
            dummy_sess.device = "cpu"
            dummy_sess.tile_overlap = 64
            dummy_sess._tile_win_cache = {}
            win = dummy_sess._tile_blend_window(128, 128, edge_top=True, edge_bot=True, edge_left=True, edge_right=True)
            self.assertEqual(float(win.min().item()), 1.0)
            win_in = dummy_sess._tile_blend_window(128, 128)
            self.assertGreater(float(win_in.min().item()), 0.0)


if __name__ == "__main__":
    unittest.main()
