#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Comprehensive unit & integration tests for ChaosCut v4.2 Unified Wave (Items 1-8)."""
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

import cv2
import numpy as np
import soundfile as sf

REPO_ROOT = Path(__file__).resolve().parents[1]
SHARED_SCRIPTS = REPO_ROOT / "shared/scripts"
if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))


def _load_module(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


gpu_fused_denoise = _load_module("gpu_fused_denoise_t", "skills/temporal-denoise/scripts/gpu_fused_denoise.py")
char_denoise = _load_module("character_video_denoise_t", "skills/temporal-denoise/scripts/character_video_denoise.py")
light_wrap = _load_module("light_wrap_v42_t", "skills/matte-temporal-smoothing/scripts/light_wrap.py")
auto_fit = _load_module("auto_fit_face_layout_t", "skills/presenter-framing-vertical/scripts/auto_fit_face_layout.py")
synth_qa = _load_module("synthesize_qa_passes_t", "skills/remotion-vertical-short/scripts/synthesize_qa_passes.py")
comp_10b = _load_module("direct_10bit_compositor_t", "skills/remotion-vertical-short/scripts/direct_10bit_compositor.py")
fused_matte = _load_module("fused_matte_post_t", "skills/video-matting-flicker-free/scripts/fused_matte_post.py")
cam_polish = _load_module("studio_camera_polish_t", "skills/presenter-matting/scripts/studio_camera_polish.py")
cond_voice = _load_module("condenser_voice_polish_t", "skills/voice-cleanup-loudness/scripts/condenser_voice_polish.py")
dyn_pocket = _load_module("dynamic_vocal_pocket_t", "skills/bgm-vocal-pocket-mix/scripts/dynamic_vocal_pocket.py")

import episode_dag_runner  # noqa: E402
import gdrive_episode_lifecycle as gdl  # noqa: E402
import produce_unified_episode as pue  # noqa: E402
import stream_matte  # noqa: E402
import validate_episode_pack_completeness as vepc  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback


class TestUnifiedWaveV42(unittest.TestCase):
    def test_item1_10bit_yuv_roundtrip_algebraic_median_and_telemetry(self) -> None:
        rng = np.random.default_rng(42)
        ycc = np.empty((24, 32, 3), dtype=np.float32)
        ycc[..., 0] = rng.uniform(16.0, 235.0, size=(24, 32))
        ycc[..., 1] = rng.uniform(16.0, 240.0, size=(24, 32))
        ycc[..., 2] = rng.uniform(16.0, 240.0, size=(24, 32))

        p10 = gpu_fused_denoise.ycrcb_f32_to_yuv444p10le(ycc)
        self.assertEqual(p10.shape, (3, 24, 32))
        self.assertEqual(p10.dtype, np.dtype("<u2"))
        self.assertGreaterEqual(int(p10[0].min()), 64)
        self.assertLessEqual(int(p10[0].max()), 940)

        back = gpu_fused_denoise.yuv444p10le_to_ycrcb_f32(p10)
        self.assertLess(float(np.max(np.abs(back - ycc))), 0.26)

        a = rng.normal(0.0, 5.0, size=(16, 16)).astype(np.float32)
        b = rng.normal(0.0, 5.0, size=(16, 16)).astype(np.float32)
        c = rng.normal(0.0, 5.0, size=(16, 16)).astype(np.float32)
        med_alg = gpu_fused_denoise.algebraic_median3_np(a, b, c)
        med_ref = np.median(np.stack([a, b, c], axis=0), axis=0)
        np.testing.assert_allclose(med_alg, med_ref, atol=1e-5)

        hot_y = np.full((32, 32), 225.0, dtype=np.float32)
        skin_mask = np.zeros((32, 32), dtype=np.float32)
        skin_mask[8:24, 8:24] = 1.0
        delit = gpu_fused_denoise.apply_face_delight_a0_np(hot_y, skin_mask, strength=0.25)
        self.assertLess(float(delit[16, 16]), 225.0)
        self.assertAlmostEqual(float(delit[2, 2]), 225.0, places=4)

        telem = gpu_fused_denoise.DenoiseStageTelemetry(frames_processed=30, tensor_pipeline_device="cuda:0", pipe_pix_fmt="yuv444p10le")
        md = telem.to_metrics_dict(2.0)
        self.assertEqual(md["effective_fps"], 15.0)
        for key in ("decode_io_s", "fastdvdnet_infer_s", "gpu_mask_and_post_s", "face_track_s", "encode_io_s", "pipe_pix_fmt"):
            self.assertIn(key, md)

    @unittest.skipUnless(gpu_fused_denoise.has_torch(), "torch required")
    def test_item1b_gpu_fused_engine_applies_calibrated_zone_floors(self) -> None:
        import torch

        captured_nmaps: list[np.ndarray] = []

        class _DummyModel:
            def temp1(self, a, b, c, nmap):
                captured_nmaps.append(nmap[0, 0].detach().cpu().numpy())
                return b.float()

            def temp2(self, a, b, c, nmap):
                return b.float()

        class _DummySession:
            device = "cpu"
            use_fp16 = False
            model = _DummyModel()
            _cached_shape = None
            _temp1_cache = {}
            temp1_calls = 0
            temp1_cache_hits = 0

        cfg = char_denoise.CharacterDenoiseConfig()
        engine = gpu_fused_denoise.GpuFusedFastDVDnetEngine(_DummySession(), cfg)
        rng = np.random.default_rng(7)
        win = []
        for _ in range(5):
            ycc = np.full((64, 64, 3), 128.0, dtype=np.float32)
            ycc[..., 0] = np.clip(90.0 + rng.normal(0.0, 0.5, (64, 64)), 16.0, 235.0)
            win.append(ycc)
        alpha = np.zeros((64, 64), dtype=np.uint8)
        alpha[12:60, 12:52] = 255
        out_ycc, _, _ = engine.denoise_ycrcb_window(
            win, sigma_y=0.5, alpha_u8=alpha, face_box_xywh=(16, 14, 32, 36), frame_ids=[0, 1, 2, 3, 4],
        )
        self.assertEqual(out_ycc.shape, (64, 64, 3))
        self.assertEqual(len(captured_nmaps), 3)
        nmap_8bit = captured_nmaps[0] * 255.0
        # Skin center (inside face box, away from eyes/mouth anchors) must hit calibrated skin floor (>= 7.0/255)
        self.assertGreaterEqual(float(nmap_8bit[32, 32]), 7.0)
        # Background corner must hit calibrated bg floor (>= 14.0/255)
        self.assertGreaterEqual(float(nmap_8bit[4, 4]), 14.0)
        # Eye anchor pixel must remain protected below skin floor
        self.assertLessEqual(float(nmap_8bit[24, 24]), 4.0)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
    def test_item2_light_wrap_direct_static_png_backdrop(self) -> None:
        self.assertTrue(light_wrap.is_static_image_path("studio_bg.png"))
        self.assertFalse(light_wrap.is_static_image_path("studio_bg.mkv"))

        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            w, h = 64, 64
            fg_mkv = tdir / "fg.mkv"
            al_mkv = tdir / "al.mkv"
            bg_png = tdir / "bg.png"
            out_mkv = tdir / "out.mkv"

            fg_frame = np.full((h, w, 3), (40, 45, 50), dtype=np.uint8)
            al_frame = np.zeros((h, w), dtype=np.uint8)
            cv2.circle(al_frame, (32, 32), 18, 255, -1)
            al_frame = cv2.GaussianBlur(al_frame, (5, 5), 1.2)
            bg_img = np.full((h, w, 3), (20, 90, 180), dtype=np.uint8)
            cv2.imwrite(str(bg_png), cv2.cvtColor(bg_img, cv2.COLOR_RGB2BGR))

            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "30", "-i", "-", "-c:v", "ffv1", str(fg_mkv)],
                input=np.repeat(fg_frame[None, ...], 3, axis=0).tobytes(),
                check=True,
            )
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", "30", "-i", "-", "-c:v", "ffv1", str(al_mkv)],
                input=np.repeat(al_frame[None, ...], 3, axis=0).tobytes(),
                check=True,
            )

            rc_bad = light_wrap.main([str(fg_mkv), str(al_mkv), str(bg_png), str(out_mkv), "--strength", "0.15"])
            self.assertEqual(rc_bad, 2)

            rc_ok = light_wrap.main([
                str(fg_mkv), str(al_mkv), str(bg_png), str(out_mkv),
                "--width", "2.5", "--strength", "0.05", "--device", "cpu", "--protect-dark",
            ])
            self.assertEqual(rc_ok, 0)
            self.assertTrue(out_mkv.is_file() and out_mkv.stat().st_size > 0)

    def test_item3_auto_fit_face_layout_clamps_dock_and_flips_callout_above(self) -> None:
        kit = {
            "video": {"width": 1080, "height": 1920, "fps": 30},
            "layoutPx": {
                "faceZone": {"top": 260, "bottom": 760},
                "calloutDock": {"top": 780, "bottom": 1100},
                "callout": {"height": 200},
            },
        }
        sb = {
            "cold_frames": 90,
            "overlap_frames": 0,
            "speech_frames": 180,
            "outro_frames": 60,
            "shots": [
                {
                    "from": 0.0,
                    "to": 3.0,
                    "layout": "presenter",
                    "zoom": [1.0, 1.08],
                    "pixel": "talking",
                    "callouts": [{"title": "Namco 1980", "t0": 0.5, "t1": 2.5}],
                }
            ],
        }
        # Low-framed close-up face reaching y ~ 0.62 * 1920 -> lower dock collapses below 200px, while top headroom > 200px
        face_boxes = [[0.28, 0.30, 0.44, 0.34] for _ in range(95)]
        res = auto_fit.solve_face_and_callout_layout(sb, kit, face_boxes)
        self.assertTrue(res["ok"])
        self.assertTrue(res["changed"])
        self.assertGreater(res["faceZone"]["bottom"], 1250)
        self.assertGreaterEqual(res["calloutDock"]["top"], res["faceZone"]["bottom"] + 16)
        adj_cal = res["storyboard"]["shots"][0]["callouts"][0]
        self.assertEqual(adj_cal["placement"], "above")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
    def test_item4_cached_face_boxes_reuse_and_direct_10bit_compositor(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            w, h = 64, 64
            base_mkv = tdir / "base_10bit.mkv"
            ov_mov = tdir / "ov.mov"
            aud_wav = tdir / "bus.wav"
            out_mp4 = tdir / "final.mp4"
            cached_fb = tdir / "source_face_boxes.json"
            target_fb = tdir / "out_fb.json"

            raw_rgb = np.full((4, h, w, 3), 80, dtype=np.uint8)
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", "30",
                    "-i", "-", "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le", str(base_mkv),
                ],
                input=raw_rgb.tobytes(),
                check=True,
            )
            raw_rgba = np.zeros((4, h, w, 4), dtype=np.uint8)
            raw_rgba[:, 10:24, 10:54] = (255, 220, 40, 255)
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-r", "30",
                    "-i", "-", "-c:v", "png", str(ov_mov),
                ],
                input=raw_rgba.tobytes(),
                check=True,
            )
            sf.write(str(aud_wav), np.zeros(6400, dtype=np.float32), 48000, subtype="PCM_24")

            cached_fb.write_text(json.dumps([[0.25, 0.2, 0.5, 0.4]] * 4), encoding="utf-8")
            fb_rep = synth_qa.reuse_or_compute_face_boxes(base_mkv, target_fb, cache_candidates=[cached_fb])
            self.assertTrue(fb_rep["reused"])
            self.assertEqual(fb_rep["frames"], 4)
            self.assertTrue(target_fb.is_file())

            comp_rep = comp_10b.composite_10bit_single_pass(
                base_mkv, ov_mov, out_mp4, audio_wav=aud_wav, allow_cpu_fallback=True, force_cpu=True, threads=2,
            )
            self.assertTrue(comp_rep["ok"])
            self.assertEqual(comp_rep["omgLossyGenerations"], 1)
            self.assertTrue(out_mp4.is_file() and out_mp4.stat().st_size > 0)

    def test_item5_fused_matte_post_and_stream_matte_dry_run(self) -> None:
        alpha = np.zeros((80, 80), dtype=np.uint8)
        cv2.circle(alpha, (40, 40), 26, 255, -1)
        # Carve an interior hole inside the opaque face/chest
        alpha[36:44, 36:44] = 0
        filled = fused_matte.fill_interior_matte_holes(alpha, max_hole_area=500)
        self.assertEqual(int(filled[40, 40]), 255)
        self.assertEqual(int(filled[2, 2]), 0)

        rgb = np.full((80, 80, 3), (30, 30, 35), dtype=np.uint8)
        # Contaminate outer rim with bright green/white wall spill
        rim = (filled > 0) & (filled < 240)
        rgb[rim] = (230, 240, 230)
        state = fused_matte.FusedMattePostState(ema_static_keep=0.6, choke_px=1.0, device="cpu")
        a1, c1 = state.step(cv2.GaussianBlur(filled, (5, 5), 1.2), rgb)
        self.assertIsNotNone(c1)
        assert c1 is not None
        self.assertEqual(a1.shape, (80, 80))

        with tempfile.TemporaryDirectory() as td:
            fake_vid = Path(td) / "in.mkv"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:r=30:d=0.1",
                    "-c:v", "ffv1", str(fake_vid),
                ],
                check=True,
            )
            rep = stream_matte.stream_matte_video(
                fake_vid,
                Path(td) / "alpha.mkv",
                device="cpu",
                batch_size=4,
                birefnet_stride=2,
                fused_post=True,
                dry_run=True,
            )
            self.assertTrue(rep["dryRun"])
            self.assertEqual(rep["birefnetBatchSize"], 4)
            self.assertEqual(rep["birefnetStride"], 2)
            self.assertTrue(rep["fusedPost"])

    def test_item6_studio_camera_polish_stabilization_knee_and_zero_chroma_wrap(self) -> None:
        # Tripod-locked take with noisy YuNet face-box bob MUST bypass warp completely (#150: never chase face centroids)
        boxes = [[0.30, 0.25 + (0.007 if i % 2 == 0 else -0.007), 0.40, 0.35] for i in range(30)]
        tripod_shifts, tripod_meta = cam_polish.compute_stabilized_shifts_with_meta(boxes, 1080, 1920)
        self.assertEqual(len(tripod_shifts), 30)
        self.assertTrue(tripod_meta["tripodLocked"])
        self.assertEqual(tripod_meta["maxAppliedShiftPx"], 0.0)
        self.assertEqual(max(abs(dx) + abs(dy) for dx, dy in tripod_shifts), 0.0)

        # Explicit handheld background trajectory MUST smooth via wide low-pass + uniform gain scaling (zero clipping snaps)
        bg_traj = [(0.0, 7.0 if i % 2 == 0 else -7.0) for i in range(60)]
        hand_shifts, hand_meta = cam_polish.compute_stabilized_shifts_with_meta(
            boxes, 1080, 1920, bg_trajectory_px=bg_traj, sigma_frames=14.0, max_shift_px=4.0
        )
        self.assertFalse(hand_meta["tripodLocked"])
        max_dy = max(abs(dy) for _, dy in hand_shifts)
        self.assertGreater(max_dy, 1.0)
        self.assertLessEqual(max_dy, 4.0 + 1e-6)
        self.assertTrue(hand_meta["gainScaled"])
        self.assertEqual(hand_meta["clampSaturatedFrames"], 0)

        rgb = np.full((120, 120, 3), 120, dtype=np.uint8)
        rgb[32:48, 36:84] = 254  # clipped eyeglass specular hotspot in upper face
        rgb[95:110, 36:84] = 254  # bright shirt graphic below face ROI (must remain untouched)
        rolled = cam_polish.rolloff_eyeglass_specular_roi(rgb, (20, 20, 80, 70), knee_start=0.76, knee_ceil=0.96)
        self.assertLess(int(rolled[40, 60, 0]), 250)
        self.assertEqual(int(rolled[100, 60, 0]), 254)

        fg_neutral = np.full((64, 64, 3), 90, dtype=np.uint8)
        alpha = np.zeros((64, 64), dtype=np.uint8)
        alpha[:, 20:44] = 255
        bg_cobalt = np.full((64, 64, 3), (10, 60, 230), dtype=np.uint8)
        wrapped = cam_polish.apply_luma_only_light_wrap(fg_neutral, alpha, bg_cobalt, width_px=2.0, strength=0.05)
        # Strictly inside opaque neutral foreground (x=22), R==G==B must hold (zero blue chroma bleed!)
        px = wrapped[32, 22]
        self.assertEqual(int(px[0]), int(px[1]))
        self.assertEqual(int(px[1]), int(px[2]))

    def test_item7_condenser_voice_polish_and_dynamic_vocal_pocket(self) -> None:
        sr = 48000
        t = np.arange(sr, dtype=np.float64) / float(sr)
        # Synthesize voice with prominent 320 Hz boxy room resonance + gentle harmonics
        voice = (0.35 * np.sin(2.0 * np.pi * 320.0 * t) + 0.08 * np.sin(2.0 * np.pi * 640.0 * t)).astype(np.float32)
        polished, v_metrics = cond_voice.polish_condenser_voice_array(voice, sr, air_gain_db=1.35)
        self.assertEqual(polished.shape, voice.shape)
        self.assertTrue(290.0 <= v_metrics["roomModeHz"] <= 350.0)
        self.assertLess(v_metrics["notchCutDb"], -0.5)
        self.assertLess(float(np.sqrt(np.mean(polished ** 2))), float(np.sqrt(np.mean(voice ** 2))))

        # Dynamic vocal pocket: first 0.5s active 2.2 kHz speech presence, second 0.5s silence
        voice_ref = np.zeros(sr, dtype=np.float32)
        voice_ref[: sr // 2] = (0.25 * np.sin(2.0 * np.pi * 2200.0 * t[: sr // 2])).astype(np.float32)
        bgm = (0.20 * np.sin(2.0 * np.pi * 2400.0 * t)).astype(np.float32)
        bgm_stereo = np.stack([bgm, bgm], axis=1)
        carved, p_metrics = dyn_pocket.apply_dynamic_vocal_pocket_arrays(bgm_stereo, voice_ref, sr, pocket_db=-4.5)
        rms_active = float(np.sqrt(np.mean(carved[int(0.1 * sr) : int(0.4 * sr), 0] ** 2)))
        rms_pause = float(np.sqrt(np.mean(carved[int(0.75 * sr) : int(0.95 * sr), 0] ** 2)))
        self.assertLess(rms_active, rms_pause * 0.78)
        self.assertEqual(p_metrics["lookaheadMs"], 15.0)

    def test_item8_gdrive_agent_doc_guard_sonic_pack_and_run_pack_flock(self) -> None:
        for blocked in ("AGENTS.md", "AGENTS", "PROMPT.md", "WORKSTATION_IMPLEMENTATION_PROMPT.md", "retro - Pac-Man.debug_report.md"):
            self.assertTrue(gdl.is_non_script_agent_or_prompt_doc(blocked), msg=blocked)
        for allowed_script in ("سكريبت حلقة باك مان", "script_ar", "Episode Script"):
            self.assertFalse(gdl.is_non_script_agent_or_prompt_doc(allowed_script), msg=allowed_script)

        sonic_rep = vepc.validate_pack(overlay_path("episodes/sonic-why-blue"))
        self.assertTrue(sonic_rep["ok"], msg=f"sonic-why-blue failed validation: {sonic_rep['errors']}")

        with tempfile.TemporaryDirectory() as td:
            tdir = Path(td)
            lock_file = tdir / "episode_queue.lock"
            with episode_dag_runner.EpisodeQueueLock(lock_path=lock_file, non_blocking=True):
                with self.assertRaises(RuntimeError):
                    with episode_dag_runner.EpisodeQueueLock(lock_path=lock_file, non_blocking=True):
                        pass

            rc = pue.main([
                "run-pack",
                "--pack", str(overlay_path("episodes/sonic-why-blue")),
                "--workdir", str(tdir / "work_sonic"),
                "--lock-file", str(lock_file),
                "--dry-run",
            ])
            self.assertEqual(rc, 0)

    def test_shell_scripts_syntax_clean(self) -> None:
        for sh in (
            "skills/remotion-vertical-short/scripts/render_short.sh",
            "skills/voice-cleanup-loudness/scripts/voice_chain.sh",
            "skills/bgm-vocal-pocket-mix/scripts/bgm_vocal_pocket.sh",
        ):
            proc = subprocess.run(["bash", "-n", str(REPO_ROOT / sh)], capture_output=True, text=True)
            self.assertEqual(proc.returncode, 0, msg=f"{sh}: {proc.stderr}")

    def test_dangling_worktree_shared_symlink_auto_repairs_issue_126(self) -> None:
        import worktree_symlink_guard

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            wd = d / "omg-ep-test"
            (wd / "episode").mkdir(parents=True)
            ep_note = wd / "episode/notes.txt"
            ep_note.write_text("keep-me\n", encoding="utf-8")
            os.symlink("/nonexistent-worktree-999/shared", wd / "shared")
            os.symlink("/nonexistent-worktree-999/shared", wd / "episode/shared")
            self.assertTrue((wd / "shared").is_symlink() and not (wd / "shared").exists())

            repaired = worktree_symlink_guard.repair_shared_symlinks(wd, REPO_ROOT)
            self.assertEqual(len(repaired), 2)
            self.assertTrue((wd / "shared").is_symlink() and (wd / "shared").exists())
            self.assertTrue((wd / "episode/shared").is_symlink() and (wd / "episode/shared").exists())
            self.assertEqual(Path(os.readlink(wd / "shared")), (REPO_ROOT / "shared").resolve())
            self.assertEqual(ep_note.read_text(encoding="utf-8"), "keep-me\n")

            # Missing canonical shared/ must fail fast with fix-next
            bad_root = d / "empty_repo"
            bad_root.mkdir()
            os.symlink("/nonexistent-worktree-999/shared", wd / "bad_shared")
            with self.assertRaises(FileNotFoundError) as ctx:
                worktree_symlink_guard.repair_shared_symlinks(wd, bad_root, targets=("bad_shared",))
            self.assertIn("fix-next", str(ctx.exception))

    def test_episode_dag_runner_releases_gpusched_lease_on_exception(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            pack = d / "pack"
            shutil.copytree(overlay_path("episodes/sonic-why-blue"), pack)
            raw_mp4 = d / "take.mp4"
            raw_mp4.write_bytes(b"fake")

            calls: list[list[str]] = []

            def fake_subproc(cmd, **kw):
                calls.append(list(cmd))
                if cmd[:2] == ["systemctl", "--user"]:
                    return mock.Mock(returncode=0, stdout="active\n", stderr="")
                if len(cmd) >= 2 and cmd[1] == "acquire":
                    return mock.Mock(returncode=0, stdout=json.dumps({"lease_id": "L-dag-1"}) + "\n", stderr="")
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(episode_dag_runner.shutil, "which", return_value="/usr/bin/gpusched"), \
                 mock.patch.object(episode_dag_runner.subprocess, "run", side_effect=fake_subproc), \
                 mock.patch.object(episode_dag_runner, "_run_episode_pack_body", side_effect=RuntimeError("boom-dag")):
                with self.assertRaisesRegex(RuntimeError, "boom-dag"):
                    episode_dag_runner.run_episode_pack(
                        pack, d / "work", episode_slug="ep-lease", raw_take=raw_mp4,
                        lock_path=d / "eq.lock", skip_workstation_preflight=True, allow_cpu_fallback=False,
                    )
            self.assertTrue(any(c == ["/usr/bin/gpusched", "release", "L-dag-1"] for c in calls), calls)


if __name__ == "__main__":
    unittest.main()
