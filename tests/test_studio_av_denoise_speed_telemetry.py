#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression suite for ChaosCut Studio A/V Denoising, Spectral De-Reverb, 4h->20m Speedups & Drive Debug Telemetry."""
from __future__ import annotations

import importlib.util
import json
import os
import py_compile
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

import cv2
import numpy as np
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/temporal-denoise/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/selfie-cam-restore/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/remotion-vertical-short/scripts"))

import character_video_denoise as cvd  # noqa: E402
import enhance_and_matte_presenter as emp  # noqa: E402
import gdrive_episode_lifecycle as gdl  # noqa: E402
import house_standards  # noqa: E402
import pipeline_telemetry as pt  # noqa: E402
import podcast_voice_isolator as pvi  # noqa: E402
import prepare_presenter_matte_v3 as matte_v3  # noqa: E402
import selfie_cam_restore as scr  # noqa: E402
import stream_matte as sm  # noqa: E402

HAS_TORCH = importlib.util.find_spec("torch") is not None


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


alpha_comp = _load("alpha_compositor_v41", "skills/remotion-vertical-short/scripts/alpha_compositor.py")


class _MockDriveClient:
    def __init__(self, initial: dict[str, list[dict[str, object]]] | None = None) -> None:
        self.folders: dict[str, list[dict[str, object]]] = {k: list(v) for k, v in (initial or {}).items()}
        self.uploaded: list[str] = []

    def list_children(self, folder_id: str) -> list[dict[str, object]]:
        return list(self.folders.get(folder_id, []))

    def upload_resumable(self, folder_id: str, local_path: Path) -> dict[str, str]:
        self.uploaded.append(local_path.name)
        items = [x for x in self.folders.get(folder_id, []) if x.get("name") != local_path.name]
        items.append({"id": f"id-{local_path.name}", "name": local_path.name, "mimeType": "application/octet-stream"})
        self.folders[folder_id] = items
        return {"id": f"id-{local_path.name}", "name": local_path.name}

    def prefix_folder_name(self, folder_id: str, prefix: str = "(Done) ") -> dict[str, object]:
        return {"id": folder_id, "name": f"{prefix}PacMan", "changed": True}

    def download_binary(self, file_id: str, dst: Path) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(b"raw")
        return dst

    def export_doc_text(self, file_id: str, dst: Path) -> Path:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text("script\n", encoding="utf-8")
        return dst


class TestDedicatedFastDVDnetAndShadowNoiseFix(unittest.TestCase):
    def test_fastdvdnet_locked_mit_and_162_key_state_dict_contract(self) -> None:
        lock = json.loads((REPO_ROOT / "docs/setup/models.lock.json").read_text(encoding="utf-8"))
        fdn = next((m for m in lock["models"] if m["id"] == "fastdvdnet"), None)
        self.assertIsNotNone(fdn)
        assert fdn is not None
        self.assertEqual(fdn["licence"], "MIT")
        self.assertEqual(fdn["files"][0]["size"], 9971551)
        self.assertEqual(
            fdn["files"][0]["sha256"],
            "9d9d8413c33e3d9d961d07c530237befa1197610b9d60602ff42fd77975d2a17",
        )
        keys = cvd.get_expected_fastdvdnet_state_dict_keys()
        self.assertEqual(len(keys), 162)
        self.assertIn("temp1.inc.convblock.0.weight", keys)
        self.assertIn("temp2.outc.convblock.3.weight", keys)

    def test_four_zone_noise_map_and_dark_chroma_mottle_suppression(self) -> None:
        h, w = 64, 64
        zones = {
            "detail": np.zeros((h, w), dtype=np.float32),
            "skin": np.zeros((h, w), dtype=np.float32),
            "torso": np.zeros((h, w), dtype=np.float32),
            "bg": np.zeros((h, w), dtype=np.float32),
        }
        zones["detail"][:16, :] = 1.0
        zones["skin"][16:32, :] = 1.0
        zones["torso"][32:48, :] = 1.0
        zones["bg"][48:, :] = 1.0

        nmap = cvd.build_neural_zone_noise_map(12.0, zones)
        self.assertLess(float(nmap[8, 8]), float(nmap[24, 24]) * 0.35)
        self.assertGreater(float(nmap[40, 40]), float(nmap[24, 24]))

        # Dark hoodie (Y=26) with purple/green sensor blotch (Cr=136, Cb=120) vs skin (Y=115, Cr=150, Cb=114)
        y = np.full((h, w), 115.0, dtype=np.float32)
        y[32:48, :] = 26.0
        cr = np.full((h, w), 150.0, dtype=np.float32)
        cb = np.full((h, w), 114.0, dtype=np.float32)
        cr[32:48, :] = 136.0
        cb[32:48, :] = 120.0
        cr_out, cb_out = cvd.suppress_dark_shadow_chroma_mottle(cr, cb, y, zones, dark_luma_max=48.0)
        # Torso dark chroma excursion reduced by > 50%
        self.assertLess(abs(float(cr_out[40, 20]) - 128.0), abs(136.0 - 128.0) * 0.5)
        # Skin chroma completely untouched
        self.assertAlmostEqual(float(cr_out[20, 20]), 150.0, places=4)
        self.assertAlmostEqual(float(cb_out[20, 20]), 114.0, places=4)

    def test_delight_and_relight_frame_does_not_amplify_dark_torso_noise(self) -> None:
        rng = np.random.default_rng(99)
        h, w = 240, 160
        bgr = np.zeros((h, w, 3), dtype=np.uint8)
        alpha = np.zeros((h, w), dtype=np.uint8)
        alpha[20:230, 30:130] = 255
        # Face top band (rows 20..100): shadowed midtone skin
        bgr[20:100, 30:130] = (70, 88, 118)
        # Dark hoodie torso (rows 140..225) with CMOS dark noise
        hoodie = np.clip(24 + rng.normal(0, 6.0, (85, 100, 3)), 10, 50).astype(np.uint8)
        bgr[140:225, 30:130] = hoodie
        out_bgr, _ = emp.delight_and_relight_frame(bgr, alpha)
        # Torso standard deviation must NOT be blown up by +25% shadow delighting
        in_std = float(np.std(bgr[155:215, 45:115].astype(np.float32)))
        out_std = float(np.std(out_bgr[155:215, 45:115].astype(np.float32)))
        self.assertLessEqual(out_std, in_std * 1.02)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_default_fastdvdnet_graceful_fallback_and_require_neural_guard(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            src = d / "in.mkv"
            out = d / "out.mkv"
            rep_json = d / "output/ep.debug_report.json"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x505050:s=64x64:r=30",
                    "-frames:v", "3", "-c:v", "ffv1", "-pix_fmt", "yuv444p10le", str(src),
                ],
                check=True,
            )
            # Without weights at missing path (and auto-fetch opted out): graceful fallback to dis-wiener + recorded in telemetry
            env_missing = {
                **os.environ,
                "FASTDVDNET_WEIGHTS": str(d / "missing.pth"),
                "VP_MODELS_DIR": str(d / "no_models"),
                "CHAOSCUT_NO_AUTO_FETCH": "1",
            }
            ok = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "skills/temporal-denoise/scripts/character_video_denoise.py"),
                    "denoise-video", "--in", str(src), "--out", str(out), "--telemetry-report", str(rep_json),
                ],
                env=env_missing, capture_output=True, text=True,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            payload = json.loads(ok.stdout)
            self.assertEqual(payload["requested_backend"], "fastdvdnet-masked")
            self.assertIn(payload["backend"], ("dis-wiener", "fastdvdnet-masked"))
            self.assertTrue(rep_json.is_file())
            self.assertTrue(rep_json.with_suffix(".md").is_file())

            # With --require-neural when weights/torch are missing: exits 2 cleanly
            strict = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "skills/temporal-denoise/scripts/character_video_denoise.py"),
                    "denoise-video", "--in", str(src), "--out", str(d / "strict.mkv"), "--require-neural",
                ],
                env=env_missing, capture_output=True, text=True,
            )
            self.assertEqual(strict.returncode, 2)


class TestStudioAudioDereverbAndVoiceChain(unittest.TestCase):
    def test_spectral_dereverb_suppresses_room_tail_and_preserves_onsets(self) -> None:
        sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
        rng = np.random.default_rng(7)
        t = np.arange(int(2.2 * sr), dtype=np.float32) / float(sr)
        # Dry speech bursts: [0.20..0.65s] and [1.15..1.60s]
        burst1 = ((t >= 0.20) & (t < 0.65)).astype(np.float32)
        burst2 = ((t >= 1.15) & (t < 1.60)).astype(np.float32)
        carrier = (
            0.55 * np.sin(2.0 * np.pi * 210.0 * t)
            + 0.30 * np.sin(2.0 * np.pi * 630.0 * t)
            + 0.15 * rng.normal(0.0, 0.25, len(t)).astype(np.float32)
        )
        dry = (burst1 + burst2) * carrier

        # Untreated room impulse response: direct + 28ms slapback + 360ms diffuse decay tail
        ir_len = int(0.40 * sr)
        ir_t = np.arange(ir_len, dtype=np.float32) / float(sr)
        ir = np.zeros(ir_len, dtype=np.float32)
        ir[0] = 1.0
        ir[int(0.028 * sr)] = 0.38
        tail_start = int(0.035 * sr)
        tail_noise = np.exp(-6.9 * ir_t[tail_start:] / 0.38) * rng.normal(0.0, 1.0, ir_len - tail_start).astype(np.float32)
        tail_noise *= 0.55 / (float(np.sqrt(np.sum(tail_noise ** 2))) + 1e-8)
        ir[tail_start:] += tail_noise
        from scipy import signal as sig

        reverberant = sig.fftconvolve(dry, ir, mode="full")[: len(dry)].astype(np.float32)
        cleaned, stats = pvi.stage1b_spectral_dereverb_48k(reverberant, sr=sr)

        # Compare diffuse reverb tail energy 60..220 ms after burst 1 ends (0.71..0.87s)
        t0_tail, t1_tail = int(0.71 * sr), int(0.87 * sr)
        rev_tail_rms = float(np.sqrt(np.mean(reverberant[t0_tail:t1_tail] ** 2) + 1e-12))
        cln_tail_rms = float(np.sqrt(np.mean(cleaned[t0_tail:t1_tail] ** 2) + 1e-12))
        tail_reduction_db = 20.0 * np.log10(rev_tail_rms / max(cln_tail_rms, 1e-9))
        self.assertGreaterEqual(tail_reduction_db, 4.0, stats)

        # Onset attack energy [0.20..0.24s] preserved within 1.5 dB (consonants never chopped!)
        on0, on1 = int(0.20 * sr), int(0.24 * sr)
        rev_on_rms = float(np.sqrt(np.mean(reverberant[on0:on1] ** 2) + 1e-12))
        cln_on_rms = float(np.sqrt(np.mean(cleaned[on0:on1] ** 2) + 1e-12))
        onset_loss_db = abs(20.0 * np.log10(rev_on_rms / max(cln_on_rms, 1e-9)))
        self.assertLessEqual(onset_loss_db, 1.5)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_studio_dereverb_skips_mono_wpe_and_writes_telemetry(self) -> None:
        import soundfile as sf

        sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            t = np.arange(sr * 2, dtype=np.float32) / float(sr)
            env = np.where((t >= 0.2) & (t < 1.5), 0.35, 0.002).astype(np.float32)
            mono = (env * np.sin(2.0 * np.pi * 240.0 * t)).astype(np.float32)
            # Duplicated mono-to-stereo phone audio (L == R): must NOT run 1-ch WPE comb filter!
            stereo_dup = np.stack([mono, mono], axis=1)
            in_wav = d / "phone_dup.wav"
            out_wav = d / "master.wav"
            rep_json = d / "output/audio.debug_report.json"
            sf.write(str(in_wav), stereo_dup, sr, subtype="PCM_16")

            rep = pvi.master_podcast_voice_from_media(
                in_wav, out_wav, d / "work", studio_dereverb=True, telemetry_report=rep_json
            )
            self.assertTrue(rep["ok"])
            self.assertFalse(rep["stagesExecuted"]["naraWpeDereverb"])
            self.assertTrue(rep["stagesExecuted"]["spectralLateReverbSuppressor"])
            self.assertEqual(
                rep["dfnAttenLimDbUsed"],
                float(house_standards.get("denoise.deepfilternet_atten_lim_db")),
            )
            self.assertTrue(rep_json.is_file())


class TestRuntimeSpeedupsAndTelemetryUpload(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_stream_matte_video_zero_png_pipe_and_guided_upsample(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            in_vid = d / "take.mkv"
            out_alp = d / "alpha.mkv"
            rep_json = d / "output/matte.debug_report.json"
            # 4 frames 128x192 synthetic dark background + bright foreground box
            fr = np.full((192, 128, 3), 25, dtype=np.uint8)
            fr[30:170, 32:96] = (200, 180, 160)
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "128x192", "-r", "30", "-i", "-", "-c:v", "ffv1", str(in_vid),
                ],
                input=fr.tobytes() * 4,
                check=True,
            )

            def fake_birefnet(_dev: str):
                def _fn(pil_im):
                    arr = (np.asarray(pil_im)[..., 0] > 90).astype(np.uint8) * 255
                    return Image.fromarray(arr, mode="L")
                return _fn

            def fake_vitmatte(_dev: str, _band: int):
                def _fn(pil_rgb, coarse_l):
                    sm_arr = np.asarray(coarse_l.resize((64, 96), Image.BILINEAR), dtype=np.uint8)
                    return sm.guided_upsample_alpha_to_full_res(sm_arr, pil_rgb)
                return _fn

            rep = sm.stream_matte_video(
                in_vid, out_alp, device="cpu", batch_size=2,
                birefnet_factory=fake_birefnet, vitmatte_factory=fake_vitmatte,
                telemetry_report=rep_json,
            )
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["frameCount"], 4)
            self.assertTrue(out_alp.is_file())
            self.assertTrue(rep_json.is_file())

    def test_fast_cv2_distance_transform_matte_v3_speed_and_accuracy(self) -> None:
        bgr = np.full((480, 270, 3), 195, dtype=np.uint8)
        alpha = np.zeros((480, 270), dtype=np.uint8)
        cv2.ellipse(bgr, (135, 240), (80, 160), 0, 0, 360, (24, 24, 26), -1)
        cv2.ellipse(alpha, (135, 240), (82, 162), 0, 0, 360, 255, -1)
        alpha = cv2.GaussianBlur(alpha, (5, 5), 1.2)
        # Warm up one-time Numba/PyMatting JIT before measuring per-frame steady-state speed
        matte_v3.refine_alpha_and_decontaminate_straight_rgba(bgr, alpha)
        t0 = time.monotonic()
        clean_bgr, clean_a = matte_v3.refine_alpha_and_decontaminate_straight_rgba(bgr, alpha)
        elapsed = time.monotonic() - t0
        self.assertLess(elapsed, 0.5)
        self.assertEqual(clean_bgr.shape, bgr.shape)
        self.assertEqual(clean_a.shape, alpha.shape)
        self.assertTrue(np.all(clean_bgr[:5, :5] == 0))

    def test_alpha_compositor_accepts_motion_pack_short_and_rejects_camera_shake(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            rdir = Path(td) / "remotion"
            (rdir / "src").mkdir(parents=True)
            shutil.copy(REPO_ROOT / "skills/presenter-framing-vertical/templates/PresenterFrame.tsx", rdir / "src/PresenterFrame.tsx")
            canon_short = (REPO_ROOT / "skills/remotion-vertical-short/templates/Short.tsx").read_text(encoding="utf-8")
            # Motion pack adds custom import/banner comment without changing ShotView/PresenterFrame placement
            motion_short = "// Pac-Man motion pack overlay\n" + canon_short
            (rdir / "src/Short.tsx").write_text(motion_short, encoding="utf-8")
            ok, reason = alpha_comp.verify_alpha_templates(rdir)
            self.assertTrue(ok, reason)
            self.assertIn("structural", reason)

            # Adding a root CSS transform on AbsoluteFill must fail closed!
            shaken = canon_short.replace(
                '<AbsoluteFill style={{ backgroundColor:',
                '<AbsoluteFill style={{ transform: "translateX(8px)", backgroundColor:',
            )
            (rdir / "src/Short.tsx").write_text(shaken, encoding="utf-8")
            ok_bad, why_bad = alpha_comp.verify_alpha_templates(rdir)
            self.assertFalse(ok_bad)
            self.assertIn("diverges", why_bad)

    def test_pipeline_telemetry_and_gdrive_output_folder_auto_upload(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            wdir = Path(td) / "ep_work"
            out_dir = wdir / "output"
            out_dir.mkdir(parents=True)
            final_mp4 = out_dir / "retro - Pac-Man Short (v2 final).mp4"
            final_mp4.write_bytes(b"mp4")
            qa_png = out_dir / "qa_contact_sheet.png"
            qa_png.write_bytes(b"png")
            qa_txt = out_dir / "retro - Pac-Man Short (v2 final).qa.txt"
            qa_txt.write_text("PASS container\nPASS loudness\nWARN headroom (INPUT-LIMITED)\n", encoding="utf-8")

            rep_path = pt.default_report_path_for_output(final_mp4, episode_slug="pacman-how-born")
            rec = pt.PipelineTelemetryRecorder(
                rep_path, episode_slug="pacman-how-born", final_output=str(final_mp4), run_config={"mode": "retro-shorts"}
            )
            rec.record_stage("audio_studio_dereverb", duration_s=14.2, backend="spectral+dfn3", settings={"atten_db": 24})
            rec.record_stage("video_fastdvdnet_4zone", duration_s=92.5, backend="fastdvdnet-masked", frames=1200)
            rec.save()
            self.assertEqual(
                pt.main(["attach-qa", "--report", str(rep_path), "--qa-file", str(qa_txt), "--exit-code", "0"]),
                0,
            )

            data = json.loads(rep_path.read_text(encoding="utf-8"))
            self.assertEqual(data["schema"], "chaoscut.episode_debug_report.v1")
            self.assertEqual(len(data["stages"]), 2)
            self.assertTrue(data["quality_metrics"]["qa_gate"]["passed"])
            self.assertEqual(data["quality_metrics"]["qa_gate"]["pass_count"], 2)
            self.assertEqual(data["quality_metrics"]["qa_gate"]["warn_count"], 1)
            md_path = rep_path.with_suffix(".md")
            self.assertTrue(md_path.is_file())
            self.assertIn("video_fastdvdnet_4zone", md_path.read_text(encoding="utf-8"))

            # Verify gdrive_episode_lifecycle uploads MP4 + contact sheet + qa.txt + debug_report.json + debug_report.md!
            mock_drive = _MockDriveClient({"FOLDER1": []})
            comp_res = gdl.complete_episode_workspace(mock_drive, "FOLDER1", wdir, dry_run=False)
            uploaded = set(comp_res["uploaded"])
            self.assertIn(final_mp4.name, uploaded)
            self.assertIn(qa_png.name, uploaded)
            self.assertIn(qa_txt.name, uploaded)
            self.assertIn(rep_path.name, uploaded)
            self.assertIn(md_path.name, uploaded)

            # Verify --overwrite-telemetry refreshes existing debug_report files without re-uploading existing MP4!
            mock_drive.uploaded.clear()
            push_res = gdl.push_draft_episode_workspace(mock_drive, "FOLDER1", wdir, overwrite_telemetry=True, dry_run=False)
            self.assertIn(rep_path.name, push_res["uploaded"])
            self.assertIn(md_path.name, push_res["uploaded"])
            self.assertNotIn(final_mp4.name, push_res["uploaded"])
            self.assertIn(final_mp4.name, push_res["skippedExisting"])

            # Verify pull skips debug_report / qa.txt artifacts on Drive so they never pollute inputs/
            pull_wdir = Path(td) / "repull"
            gdl.pull_raw_episode_from_drive(mock_drive, "FOLDER1", pull_wdir, dry_run=False)
            pulled_names = [p.name for p in (pull_wdir / "inputs").glob("*")] if (pull_wdir / "inputs").is_dir() else []
            self.assertEqual(pulled_names, [])


class TestPR111ReviewFixes(unittest.TestCase):
    def test_shell_scripts_syntax_and_explicit_audio_wav_and_json_serialization(self) -> None:
        scripts = [
            REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh",
            REPO_ROOT / "shared/scripts/03_render_and_qc_sheet.sh",
            REPO_ROOT / "skills/voice-cleanup-loudness/scripts/voice_chain.sh",
        ]
        for sh_path in scripts:
            res = subprocess.run(["bash", "-n", str(sh_path)], capture_output=True, text=True, check=False)
            self.assertEqual(res.returncode, 0, f"bash -n failed for {sh_path}: {res.stderr}")

        render_src = (REPO_ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        self.assertNotIn('--settings-json "{"', render_src)
        qc_src = (REPO_ROOT / "shared/scripts/03_render_and_qc_sheet.sh").read_text(encoding="utf-8")
        self.assertNotIn('--settings-json "{\\"', qc_src)

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            py_files = [
                REPO_ROOT / "skills/temporal-denoise/scripts/character_video_denoise.py",
                REPO_ROOT / "skills/selfie-cam-restore/scripts/selfie_cam_restore.py",
                REPO_ROOT / "skills/remotion-vertical-short/scripts/alpha_compositor.py",
                REPO_ROOT / "shared/scripts/stream_matte.py",
                REPO_ROOT / "shared/scripts/pipeline_telemetry.py",
                REPO_ROOT / "tests/test_studio_av_denoise_speed_telemetry.py",
            ]
            for py_path in py_files:
                py_compile.compile(str(py_path), cfile=str(d / f"{py_path.stem}.pyc"), doraise=True)
            missing_wav = d / "nonexistent_bus.wav"
            bad = subprocess.run(
                [
                    "bash",
                    str(REPO_ROOT / "shared/scripts/03_render_and_qc_sheet.sh"),
                    "--audio-wav",
                    str(missing_wav),
                    "TestTopic",
                ],
                cwd=d,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(bad.returncode, 2, bad.stdout + bad.stderr)
            self.assertIn("not found", bad.stderr.lower())

            # Verify JSON payloads serialized with sys.argv survive quotes/spaces via pipeline_telemetry.py
            rep_json = d / "test.debug_report.json"
            browser_val = '/opt/chrome "quoted"/bin'
            audio_mode_val = 'lossless_pcm_wav:/tmp/my "bus".wav'
            ser = subprocess.check_output(
                [
                    sys.executable,
                    "-c",
                    'import json,sys; print(json.dumps({"browser": sys.argv[1], "audio_source_mode": sys.argv[2]}))',
                    browser_val,
                    audio_mode_val,
                ],
                text=True,
            ).strip()
            rc = pt.main([
                "record-stage",
                "--report", str(rep_json),
                "--stage", "x264_conform_and_linear_master",
                "--duration-s", "1.5",
                "--settings-json", ser,
            ])
            self.assertEqual(rc, 0)
            saved = json.loads(rep_json.read_text(encoding="utf-8"))
            self.assertEqual(saved["stages"][0]["settings"]["browser"], browser_val)
            self.assertEqual(saved["stages"][0]["settings"]["audio_source_mode"], audio_mode_val)

    def test_fastdvdnet_auto_refuses_silent_cpu_without_cuda(self) -> None:
        fake_torch = types.SimpleNamespace(
            cuda=types.SimpleNamespace(is_available=lambda: False),
        )
        with tempfile.TemporaryDirectory() as td:
            dummy_pth = Path(td) / "model.pth"
            dummy_pth.write_bytes(b"weights")
            with mock.patch.dict(sys.modules, {"torch": fake_torch}), mock.patch.object(
                cvd, "resolve_fastdvdnet_weights_path", return_value=dummy_pth
            ):
                sess, reason = cvd.try_create_fastdvdnet_session(weights_path=dummy_pth, device="auto")
                self.assertIsNone(sess)
                self.assertIn("refusing silent CPU", reason)

    @unittest.skipUnless(HAS_TORCH, "torch required")
    def test_fastdvdnet_synthetic_state_dict_cpu_cache_and_shape_guard(self) -> None:
        import torch

        with tempfile.TemporaryDirectory() as td:
            weights_path = Path(td) / "synth_fastdvdnet.pth"
            mod = cvd.build_fastdvdnet_torch_module().eval()
            torch.save(mod.state_dict(), str(weights_path))

            # device="auto" refuses silent CPU when torch.cuda.is_available() is False
            with mock.patch("torch.cuda.is_available", return_value=False), mock.patch.object(
                cvd, "resolve_fastdvdnet_weights_path", return_value=weights_path
            ):
                with self.assertRaises(RuntimeError):
                    cvd.FastDVDnetStreamingSession(weights_path, device="auto")
                sess_auto, reason = cvd.try_create_fastdvdnet_session(weights_path=weights_path, device="auto")
                self.assertIsNone(sess_auto)
                self.assertIn("refusing silent CPU", reason)

            # Explicit device="cpu" works and caches temp1 triplets keyed by (id0, id1, id2, h, w)
            sess = cvd.FastDVDnetStreamingSession(weights_path, device="cpu")
            try:
                rng = np.random.default_rng(11)
                frames16 = [rng.integers(0, 256, size=(16, 16, 3), dtype=np.uint8) for _ in range(6)]
                nmap16 = np.full((16, 16), 10.0 / 255.0, dtype=np.float32)

                out0 = sess.denoise_rgb_window(frames16[0:5], nmap16, frame_ids5=(0, 1, 2, 3, 4))
                self.assertEqual(out0.shape, (16, 16, 3))
                self.assertEqual(out0.dtype, np.uint8)
                self.assertEqual(sess.temp1_calls, 3)
                self.assertEqual(sess.temp1_cache_hits, 0)

                out1 = sess.denoise_rgb_window(frames16[1:6], nmap16, frame_ids5=(1, 2, 3, 4, 5))
                self.assertEqual(out1.shape, (16, 16, 3))
                self.assertEqual(sess.temp1_calls, 4)
                self.assertEqual(sess.temp1_cache_hits, 2)

                # Shape change must clear _temp1_cache and not hit stale (h, w) tensors even with same frame_ids5
                frames20 = [rng.integers(0, 256, size=(20, 20, 3), dtype=np.uint8) for _ in range(5)]
                nmap20 = np.full((20, 20), 10.0 / 255.0, dtype=np.float32)
                out2 = sess.denoise_rgb_window(frames20, nmap20, frame_ids5=(1, 2, 3, 4, 5))
                self.assertEqual(out2.shape, (20, 20, 3))
                self.assertEqual(sess.temp1_calls, 7)
                self.assertEqual(sess.temp1_cache_hits, 2)
            finally:
                sess.close()

    def test_alpha_compositor_rejects_extra_attrs_multiline_and_wrapper_transforms(self) -> None:
        canon_short = (REPO_ROOT / "skills/remotion-vertical-short/templates/Short.tsx").read_text(encoding="utf-8")
        self.assertTrue(alpha_comp._short_preserves_canonical_alpha_geometry(canon_short))

        bad_abs_attr = canon_short.replace(
            '<AbsoluteFill style={{ backgroundColor:',
            '<AbsoluteFill\n  name="x"\n  style={{ transform: "scale(1.05)", backgroundColor:',
        )
        self.assertFalse(alpha_comp._short_preserves_canonical_alpha_geometry(bad_abs_attr))

        bad_abs_after = canon_short.replace(
            '<AbsoluteFill style={{ backgroundColor: alpha ? "#000" : overlayOnly ? "transparent" : COLOR.bg }}>',
            '<AbsoluteFill style={{ transform: "translateY(4px)", backgroundColor: COLOR.bg }} className="root">',
        )
        self.assertFalse(alpha_comp._short_preserves_canonical_alpha_geometry(bad_abs_after))

        bad_shotview = canon_short.replace(
            "<ShotView s={s} alpha={alpha} />",
            '<ShotView s={s} alpha={alpha} style={{ transform: "scale(1.1)" }} />',
        )
        self.assertFalse(alpha_comp._short_preserves_canonical_alpha_geometry(bad_shotview))

        bad_seq = canon_short.replace(
            '<Sequence from={presenterStartFrame(SB)} name="presenter">',
            '<Sequence from={presenterStartFrame(SB)} name="presenter" style={{ transform: "rotate(1deg)" }}>',
        )
        self.assertFalse(alpha_comp._short_preserves_canonical_alpha_geometry(bad_seq))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_stream_matte_video_dry_run_decode_error_and_predict_batch_half_res(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            in_vid = d / "hd.mkv"
            # 1088x1088 triggers half-res ViTMatte (960x960) + guided upsample
            fr = np.full((1088, 1088, 3), 20, dtype=np.uint8)
            fr[200:900, 300:780] = (210, 190, 170)
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                    "-s", "1088x1088", "-r", "30", "-i", "-", "-c:v", "ffv1", str(in_vid),
                ],
                input=fr.tobytes() * 2,
                check=True,
            )

            dry_out = d / "never_created" / "alpha_dry.mkv"
            dry_rep = sm.stream_matte_video(in_vid, dry_out, device="cpu", batch_size=2, dry_run=True)
            self.assertTrue(dry_rep["ok"])
            self.assertTrue(dry_rep["dryRun"])
            self.assertEqual((dry_rep["width"], dry_rep["height"]), (1088, 1088))
            self.assertFalse(dry_out.parent.exists())

            # Test CLI --dry-run wiring
            cli_dry = subprocess.run(
                [
                    sys.executable, str(REPO_ROOT / "shared/scripts/stream_matte.py"),
                    "--in-video", str(in_vid), "--alpha-out", str(dry_out),
                    "--device", "cpu", "--dry-run",
                ],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(cli_dry.returncode, 0, cli_dry.stderr)
            self.assertTrue(json.loads(cli_dry.stdout)["dryRun"])

            # Test .predict_batch + half-res ViTMatte path (via cuda device resolution)
            batch_calls: list[int] = []
            vit_sizes: list[tuple[int, int]] = []

            def fake_birefnet(_dev: str):
                def _single(pil_im):
                    raise AssertionError("single-frame predictor should not run when predict_batch is available on CUDA")

                def _batch(pil_list):
                    batch_calls.append(len(pil_list))
                    outs = []
                    for im in pil_list:
                        arr = (np.asarray(im)[..., 0] > 90).astype(np.uint8) * 255
                        outs.append(Image.fromarray(arr, mode="L"))
                    return outs

                _single.predict_batch = _batch
                return _single

            def fake_vitmatte(_dev: str, _band: int):
                def _fn(pil_rgb, coarse_l):
                    vit_sizes.append(coarse_l.size)
                    sm_arr = np.asarray(coarse_l, dtype=np.uint8)
                    return sm.guided_upsample_alpha_to_full_res(sm_arr, pil_rgb)
                return _fn

            out_alp = d / "out" / "alpha_batch.mkv"
            with mock.patch.object(sm, "resolve_device", return_value="cuda:0"):
                rep = sm.stream_matte_video(
                    in_vid, out_alp, device="auto", batch_size=2,
                    birefnet_factory=fake_birefnet, vitmatte_factory=fake_vitmatte,
                )
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["birefnetBatchSize"], 2)
            self.assertEqual(batch_calls, [2])
            self.assertEqual(vit_sizes, [(960, 960), (960, 960)])
            self.assertTrue(out_alp.is_file())

            # Test decode error check when rd1 exits non-zero
            real_popen = subprocess.Popen

            class _FailDecodePopen:
                def __init__(self, *args, **kwargs):
                    self.stdout = open(os.devnull, "rb")
                    self.returncode = 1

                def wait(self):
                    return 1

            def _selective_popen(*a, **kw):
                cmd = a[0] if a else kw.get("args", [])
                if cmd and "ffmpeg" in cmd:
                    return _FailDecodePopen(*a, **kw)
                return real_popen(*a, **kw)

            with mock.patch("subprocess.Popen", side_effect=_selective_popen):
                with self.assertRaises(RuntimeError) as ctx:
                    sm.stream_matte_video(
                        in_vid, d / "fail_alp.mkv", device="cpu",
                        birefnet_factory=lambda _d: (lambda im: Image.new("L", im.size, 0)),
                        vitmatte_factory=fake_vitmatte,
                    )
            self.assertIn("Pass A decode failed", str(ctx.exception))

    def test_attach_qa_missing_qa_file_marks_passed_false(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rep_path = d / "ep.debug_report.json"
            missing_qa = d / "missing.qa.txt"
            rc = pt.main([
                "attach-qa",
                "--report", str(rep_path),
                "--qa-file", str(missing_qa),
                "--exit-code", "0",
            ])
            self.assertEqual(rc, 0)
            data = json.loads(rep_path.read_text(encoding="utf-8"))
            qa = data["quality_metrics"]["qa_gate"]
            self.assertFalse(qa["qa_file_exists"])
            self.assertFalse(qa["passed"])

    def test_selfie_cam_restore_stage6_coerces_atten_int_and_stage3_records_actual_backend(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            in_vid = d / "raw.mp4"
            in_vid.write_bytes(b"raw")
            out_wav = d / "voice.wav"
            fake_cli = d / "deep-filter"
            fake_cli.write_text("#!/bin/sh\n", encoding="utf-8")
            fake_cli.chmod(0o755)
            seen_cmds: list[list[str]] = []

            def fake_run(cmd, **_kw):
                seen_cmds.append(list(cmd))
                if cmd[0] == str(fake_cli):
                    (d / "work_audio" / "audio_raw.wav").write_bytes(b"RIFF")
                elif cmd[0] == "bash" and str(scr.MASTER_LINEAR) in cmd[1]:
                    Path(cmd[3]).write_bytes(b"RIFF")
                return subprocess.CompletedProcess(cmd, 0)

            with mock.patch.object(scr.house_standards, "get", side_effect=lambda k: 48000 if "sample_rate" in k else 24.0), \
                 mock.patch.object(scr.shutil, "which", side_effect=lambda name: str(fake_cli) if name == "deep-filter" else None), \
                 mock.patch.dict(os.environ, {"ENDUB_DFN_PYTHON": str(d / "no_dfn_py")}), \
                 mock.patch.object(scr.subprocess, "run", side_effect=fake_run):
                scr.stage6_voice_clarity(in_vid, d / "work_audio", out_wav)

            df_cmd = next(c for c in seen_cmds if c[0] == str(fake_cli))
            atten_arg = df_cmd[df_cmd.index("--atten-lim-db") + 1]
            self.assertEqual(atten_arg, "24")
            self.assertNotIn(".", atten_arg)

            # Verify selfie_cam_restore.main() records actual backend & fallback_reason (not just weights existence)
            wdir = d / "restore_work"
            wdir.mkdir()
            (wdir / "00_cfr_bt709.mkv").write_bytes(b"v")
            (wdir / "01_chroma_clean.mkv").write_bytes(b"v")
            (wdir / "03_char_delighted.mkv").write_bytes(b"v")
            (wdir / "03_char_delighted.mkv.done").write_text("{}", encoding="utf-8")
            (wdir / "03_zones.npz").write_bytes(b"npz")
            rep_json = d / "restore.debug_report.json"

            def fake_stage3(_s1, _den, _del, z_npz, **_kw):
                np.savez_compressed(
                    z_npz,
                    delight_summary=json.dumps({"temporal_backend": "dis-wiener", "fallback_reason": "no CUDA GPU", "frames": 5}),
                )
                return {"backend": "dis-wiener", "fallback_reason": "no CUDA GPU", "frames": 5}

            # Force fresh stage3 run by removing .done first
            (wdir / "03_char_delighted.mkv.done").unlink()
            with mock.patch.object(scr, "check_spdx_firewall"), \
                 mock.patch.object(scr, "stage0_conform", return_value=wdir / "00_cfr_bt709.mkv"), \
                 mock.patch.object(scr, "stage1_chroma_denoise", return_value=wdir / "01_chroma_clean.mkv"), \
                 mock.patch.object(scr, "stage3_temporal_and_delight_and_cas", side_effect=fake_stage3), \
                 mock.patch.object(scr, "stage4_grade_and_optional_composite", return_value=wdir / "04_graded.mkv"), \
                 mock.patch.object(scr, "stage5_upscale_and_region_cas", return_value=wdir / "05_upscaled_cas.mkv"), \
                 mock.patch.object(scr, "stage7_encode_master", return_value=d / "out.mp4"), \
                 mock.patch.object(scr.cvd_mod, "resolve_fastdvdnet_weights_path", return_value=Path("/fake/model.pth")):
                rc = scr.main([
                    "run", "--input", str(in_vid), "--work-dir", str(wdir),
                    "--output", str(d / "out.mp4"), "--skip-audio", "--telemetry-report", str(rep_json),
                ])
            self.assertEqual(rc, 0)
            rep_data = json.loads(rep_json.read_text(encoding="utf-8"))
            s3_entry = next(s for s in rep_data["stages"] if s["name"] == "stage3_temporal_denoise_and_delight")
            self.assertEqual(s3_entry["backend"], "dis-wiener")
            self.assertEqual(s3_entry["fallback_reason"], "no CUDA GPU")

            # Also verify cached stage3 reads backend from 03_zones.npz!
            (wdir / "03_char_delighted.mkv.done").write_text("{}", encoding="utf-8")
            rep_cached = d / "restore_cached.debug_report.json"
            with mock.patch.object(scr, "check_spdx_firewall"), \
                 mock.patch.object(scr, "stage0_conform", return_value=wdir / "00_cfr_bt709.mkv"), \
                 mock.patch.object(scr, "stage1_chroma_denoise", return_value=wdir / "01_chroma_clean.mkv"), \
                 mock.patch.object(scr, "stage3_temporal_and_delight_and_cas", side_effect=AssertionError("should reuse cache")), \
                 mock.patch.object(scr, "stage4_grade_and_optional_composite", return_value=wdir / "04_graded.mkv"), \
                 mock.patch.object(scr, "stage5_upscale_and_region_cas", return_value=wdir / "05_upscaled_cas.mkv"), \
                 mock.patch.object(scr, "stage7_encode_master", return_value=d / "out.mp4"):
                rc2 = scr.main([
                    "run", "--input", str(in_vid), "--work-dir", str(wdir),
                    "--output", str(d / "out.mp4"), "--skip-audio", "--telemetry-report", str(rep_cached),
                ])
            self.assertEqual(rc2, 0)
            rep_cached_data = json.loads(rep_cached.read_text(encoding="utf-8"))
            s3_cached = next(s for s in rep_cached_data["stages"] if s["name"] == "stage3_temporal_denoise_and_delight")
            self.assertEqual(s3_cached["backend"], "dis-wiener")
            self.assertEqual(s3_cached["fallback_reason"], "no CUDA GPU")


class TestEnhancedDebugTelemetryAndGateRatings(unittest.TestCase):
    def test_resource_sampler_mocked_gpu_and_cpu_null_degradation(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
        import pipeline_telemetry as pt  # noqa: E402

        # 1. Mocked NVIDIA GPU telemetry
        gpu_seq = iter([
            {"available": True, "gpu_util_pct": 62.0, "vram_used_mib": 1120.0, "gpu_temp_c": 61.0},
            {"available": True, "gpu_util_pct": 88.0, "vram_used_mib": 1290.0, "gpu_temp_c": 67.0},
            {"available": True, "gpu_util_pct": 70.0, "vram_used_mib": 1210.0, "gpu_temp_c": 65.0},
        ])
        with mock.patch.object(pt, "sample_gpu_telemetry", side_effect=lambda: next(gpu_seq, {"available": True, "gpu_util_pct": 70.0, "vram_used_mib": 1210.0, "gpu_temp_c": 65.0})):
            sampler = pt.StageResourceSampler(compute_backend="gpu", interval_s=0.05).start()
            sampler.sample()
            res = sampler.stop()
        self.assertEqual(res["compute_backend"], "gpu")
        self.assertAlmostEqual(res["gpu_util_pct_peak"], 88.0)
        self.assertAlmostEqual(res["peak_vram_mib"], 1290.0)
        self.assertAlmostEqual(res["gpu_temp_peak_c"], 67.0)
        self.assertIsNotNone(res["peak_ram_rss_mib"])

        # 2. CPU-only / CI host without nvidia-smi degrades GPU metrics cleanly to None
        with mock.patch.object(pt.shutil, "which", return_value=None):
            cpu_sampler = pt.StageResourceSampler(compute_backend="cpu", interval_s=0.05).start()
            cpu_res = cpu_sampler.stop()
        self.assertEqual(cpu_res["compute_backend"], "cpu")
        self.assertIsNone(cpu_res["gpu_util_pct_avg"])
        self.assertIsNone(cpu_res["gpu_util_pct_peak"])
        self.assertIsNone(cpu_res["peak_vram_mib"])
        self.assertIsNone(cpu_res["gpu_temp_peak_c"])

    def test_stage_share_left_shifted_gates_scores_and_feedback(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
        import pipeline_telemetry as pt  # noqa: E402

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rep_json = d / "ep.debug_report.json"
            qa_txt = d / "ep.qa.txt"
            qa_txt.write_text(
                "PASS loudness (I=-14.1 LUFS)\n"
                "PASS true_peak (TP=-2.0 dBTP)\n"
                "PASS presenter_zero_freeze\n"
                "PASS broll_quality\n"
                "PASS text_alignment\n"
                "PASS face_chroma_sigma (cheek_chroma_sigma=2.4)\n"
                "PASS selfie_restore_qa\n",
                encoding="utf-8",
            )
            sr_json = d / "selfie_restore.json"
            sr_json.write_text(
                json.dumps({
                    "ok": True,
                    "metrics": {
                        "character_detail_retention": 0.96,
                        "face_identity_ssim_vs_lanczos": 0.985,
                        "face_speckle_pct": 0.12,
                        "cheek_chroma_sigma": 2.4,
                    },
                }),
                encoding="utf-8",
            )
            mf_json = d / "matte_flicker.json"
            mf_json.write_text(json.dumps({"ok": True, "edge_flicker_mean": 1.1, "flash_frames": 0}), encoding="utf-8")
            br_json = d / "broll_quality.json"
            br_json.write_text(json.dumps({"ok": True, "min_height_px": 1080, "clip_count": 4, "cropped_rejected": 0}), encoding="utf-8")

            with mock.patch.object(pt.shutil, "which", return_value=None):
                rec = pt.PipelineTelemetryRecorder(rep_json, episode_slug="ep-telemetry", final_output=str(d / "ep.mp4"))
                with rec.track_stage("character_video_denoise", backend="fastdvdnet-masked", compute_backend="gpu", frames=300) as ctx:
                    ctx["note"] = "unit test"
                rec.record_stage("remotion_render_passes", duration_s=10.0, backend="remotion+alpha_compositor", compute_backend="hybrid", frames=300)
                rec.record_quality_gate("shift_left_preflight", verdict="PASS", stage="preflight", metrics={"error_count": 0})
                rec.save()

                rc = pt.main([
                    "attach-qa",
                    "--report", str(rep_json),
                    "--qa-file", str(qa_txt),
                    "--exit-code", "0",
                    "--selfie-qa-json", str(sr_json),
                    "--matte-flicker-json", str(mf_json),
                    "--broll-json", str(br_json),
                    "--feedback-json", json.dumps({"tags": ["crisp_beard", "steady_alpha"], "retention_pct": 81.5, "ctr_pct": 6.2}),
                ])
            self.assertEqual(rc, 0)
            payload = json.loads(rep_json.read_text(encoding="utf-8"))
            self.assertIn("resource_summary", payload)
            self.assertIn("gpu", payload["resource_summary"]["compute_backends_used"])
            self.assertIn("hybrid", payload["resource_summary"]["compute_backends_used"])
            self.assertTrue(all("share_pct" in s and "resources" in s for s in payload["stages"]))
            gates = {g["gate"]: g for g in payload["quality_gates"]}
            for req in ("shift_left_preflight", "selfie_restore_qa", "matte_flicker", "broll_quality_min_720p", "presenter_zero_freeze", "text_alignment", "loudness_lufs", "qa_gate"):
                self.assertIn(req, gates, gates)
                self.assertEqual(gates[req]["verdict"], "PASS")
                self.assertGreaterEqual(gates[req]["score"], 90.0)
            self.assertGreaterEqual(payload["overall_quality_score"], 90.0)
            self.assertEqual(payload["overall_quality_verdict"], "PASS")
            self.assertEqual(payload["analytics_correlation"]["viewer_feedback_tags"], ["crisp_beard", "steady_alpha"])

            md_text = rep_json.with_suffix(".md").read_text(encoding="utf-8")
            self.assertIn("Per-Stage Execution Timings & Resource Footprint", md_text)
            self.assertIn("Left-Shifted Quality Gate Ratings & Scores", md_text)
            self.assertIn("Overall Quality Score", md_text)

    def test_r1_review_regressions_flock_merge_nvenc_lossless_and_face_boxes_full(self) -> None:
        sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
        import lossy_generation as lg  # noqa: E402
        import pipeline_telemetry as pt  # noqa: E402

        # P1 #10: NVENC lossless command must use -tune lossless without -profile:v high
        cmd = lg.build_pre_remotion_stage_cmd("in.mkv", "out.mp4", lossless=True, use_nvenc=True)
        self.assertIn("lossless", cmd)
        self.assertNotIn("high", cmd)

        # P1 #4: Concurrent/multi-instance PipelineTelemetryRecorder preserves child frames/metrics
        with tempfile.TemporaryDirectory() as td:
            rep = Path(td) / "ep.debug_report.json"
            r1 = pt.PipelineTelemetryRecorder(rep, episode_slug="merge-ep")
            r1.record_stage("character_video_denoise", duration_s=4.0, backend="fastdvdnet-masked", frames=120, metrics={"infer_s": 3.1})
            r1.save()

            r2 = pt.PipelineTelemetryRecorder(rep, episode_slug="merge-ep")
            r2.record_stage("character_video_denoise", duration_s=4.5, backend="fastdvdnet-masked", compute_backend="gpu")
            r2.record_quality_gate("broll_quality_min_720p", verdict="PASS", stage="broll")
            r2.save()
            r1.record_quality_gate("shift_left_preflight", verdict="PASS", stage="preflight")
            r1.save()
            merged = json.loads(rep.read_text(encoding="utf-8"))
            st = next(s for s in merged["stages"] if s["name"] == "character_video_denoise")
            self.assertEqual(st["frames"], 120)
            self.assertEqual(st["metrics"]["infer_s"], 3.1)
            gate_names = {g["gate"] for g in merged["quality_gates"]}
            self.assertEqual(gate_names, {"broll_quality_min_720p", "shift_left_preflight"})

        # P0 #2 & P1 #11: face_boxes.full_boxes + jump streak re-anchoring
        sys.path.insert(0, str(REPO_ROOT / "skills/video-matting-flicker-free/scripts"))
        import face_boxes as fb  # noqa: E402
        seq = [[100, 100, 80, 100]] * 3 + [[300, 120, 80, 100]] * 5
        full = fb.full_boxes(seq, 540, 960)
        inner = fb.inner_boxes(seq, 540, 960)
        self.assertIsNotNone(full)
        self.assertIsNotNone(inner)
        self.assertGreater(full[-1][0], 0.45)  # re-anchored after jump streak >= 4
        self.assertGreater(full[0][2], inner[0][2])  # full bbox wider than inner box

    def test_pipeline_telemetry_render_md_cli_alias_issue_129(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rep = d / "ep.debug_report.json"
            rec = pt.PipelineTelemetryRecorder(rep, episode_slug="ep-rmd", final_output="out/ep.mp4")
            rec.record_stage("ingest", duration_s=1.2, backend="ffprobe", compute_backend="cpu")
            rec.save()
            md_out = d / "custom.md"
            proc = subprocess.run(
                [sys.executable, str(REPO_ROOT / "shared/scripts/pipeline_telemetry.py"), "render-md", "--report", str(rep), "--out", str(md_out)],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertTrue(md_out.is_file())
            self.assertIn("ep-rmd", md_out.read_text(encoding="utf-8"))

    def test_vram_guard_headroom_and_exceeded_badge(self) -> None:
        guard_mib = float(house_standards.vram_limits()["guard_mib"])
        ok_proc = subprocess.CompletedProcess(["nvidia-smi"], 0, "40, 2000, 6144, 52\n", "")
        hi_proc = subprocess.CompletedProcess(["nvidia-smi"], 0, "85, 4820, 6144, 71\n", "")
        with mock.patch.object(pt.shutil, "which", return_value="/usr/bin/nvidia-smi"):
            with mock.patch.object(pt.subprocess, "run", return_value=ok_proc):
                snap = pt.sample_gpu_telemetry()
                self.assertEqual(snap["vram_total_mib"], 6144.0)
                s_ok = pt.StageResourceSampler(compute_backend="gpu")
                s_ok.sample()
                sum_ok = s_ok.summary()
                self.assertEqual(sum_ok["vram_headroom_mib"], round(guard_mib - 2000.0, 1))
                self.assertFalse(sum_ok["vram_guard_exceeded"])

            with mock.patch.object(pt.subprocess, "run", return_value=hi_proc):
                s_hi = pt.StageResourceSampler(compute_backend="gpu")
                s_hi.sample()
                sum_hi = s_hi.summary()
                self.assertLess(sum_hi["vram_headroom_mib"], 0.0)
                self.assertTrue(sum_hi["vram_guard_exceeded"])

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            rep = d / "ep.debug_report.json"
            rec = pt.PipelineTelemetryRecorder(rep, episode_slug="ep-vram-ok")
            rec.record_stage("matte", duration_s=1.0, backend="birefnet", compute_backend="gpu", resources=sum_ok)
            rec.save()
            md_ok = rep.with_suffix(".md").read_text(encoding="utf-8")
            self.assertNotIn("[GUARD EXCEEDED]", md_ok)
            self.assertIn("Headroom", md_ok)

            rep2 = d / "ep2.debug_report.json"
            rec2 = pt.PipelineTelemetryRecorder(rep2, episode_slug="ep-vram-hi")
            rec2.record_stage("matte", duration_s=1.0, backend="birefnet", compute_backend="gpu", resources=sum_hi)
            rec2.save()
            payload2 = json.loads(rep2.read_text(encoding="utf-8"))
            self.assertTrue(payload2["resource_summary"]["vram_guard_exceeded"])
            self.assertLess(payload2["resource_summary"]["vram_headroom_mib"], 0.0)
            md_hi = rep2.with_suffix(".md").read_text(encoding="utf-8")
            self.assertIn("[GUARD EXCEEDED]", md_hi)

        # Rounding boundary (4740.04 > 4740.0), truncated 3-col rejection, NaN/N/A, and falsy guard_mib=0
        with mock.patch.object(pt.shutil, "which", return_value="/usr/bin/nvidia-smi"):
            edge_proc = subprocess.CompletedProcess(["nvidia-smi"], 0, f"50, {guard_mib + 0.04}, 6144, 60\n", "")
            with mock.patch.object(pt.subprocess, "run", return_value=edge_proc):
                se = pt.StageResourceSampler(compute_backend="gpu")
                se.sample()
                se_sum = se.summary()
                self.assertTrue(se_sum["vram_guard_exceeded"])
                self.assertEqual(str(se_sum["vram_headroom_mib"]), "0.0")
                with tempfile.TemporaryDirectory() as td_e:
                    rep_e = Path(td_e) / "edge.debug_report.json"
                    re_rec = pt.PipelineTelemetryRecorder(rep_e, episode_slug="ep-edge")
                    re_rec.record_stage("matte", duration_s=1.0, backend="birefnet", compute_backend="gpu", resources=se_sum)
                    re_rec.save()
                    edge_payload = json.loads(rep_e.read_text(encoding="utf-8"))
                    self.assertTrue(edge_payload["resource_summary"]["vram_guard_exceeded"])
                    edge_md = rep_e.with_suffix(".md").read_text(encoding="utf-8")
                    self.assertIn("**[GUARD EXCEEDED]**", edge_md)
                    self.assertNotIn("-0.0 MiB", edge_md)
            self.assertFalse(pt._is_num(True))
            trunc_proc = subprocess.CompletedProcess(["nvidia-smi"], 0, "50, 2000, 6144\n", "")
            with mock.patch.object(pt.subprocess, "run", return_value=trunc_proc):
                self.assertFalse(pt.sample_gpu_telemetry()["available"])
            nan_proc = subprocess.CompletedProcess(["nvidia-smi"], 0, "NaN, N/A, 6144, inf\n", "")
            with mock.patch.object(pt.subprocess, "run", return_value=nan_proc):
                sn = pt.sample_gpu_telemetry()
                self.assertIsNone(sn["gpu_util_pct"])
                self.assertIsNone(sn["vram_used_mib"])
                self.assertIsNone(sn["gpu_temp_c"])
        md_zero = pt.render_debug_markdown({
            "episode_slug": "zero-guard",
            "resource_summary": {"vram_guard_mib": 0},
            "host": {"house_vram_limits": {"guard_mib": 4740}},
            "stages": [{"name": "s1", "duration_s": 1.0, "resources": {"peak_vram_mib": 100.0}}],
        })
        self.assertIn("Guard `0 MiB`", md_zero)
        self.assertIn("[GUARD EXCEEDED]", md_zero)


if __name__ == "__main__":
    unittest.main()
