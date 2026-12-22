#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path
from unittest import mock

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
import house_standards  # noqa: E402

import podcast_voice_isolator as podcast_dsp
import prepare_presenter_matte_v3 as matte_v3
import produce_unified_episode as unified


class TestUnifiedV3ZeroGlowFramingPodcastVoice(unittest.TestCase):
    def test_raw_source_lock_rejects_v1_drafts_and_output_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inputs = root / "inputs"
            outputs = root / "output"
            inputs.mkdir()
            outputs.mkdir()

            raw_ok = inputs / "controlbui_021347_2.mp4"
            raw_ok.write_bytes(b"\x00\x00\x00\x18ftypmp42raw_camera_bytes")
            res = unified.verify_raw_camera_source(raw_ok, expected_raw_filename="controlbui_021347_2.mp4", probe_metadata=False)
            self.assertEqual(res["filename"], "controlbui_021347_2.mp4")

            v1_draft = inputs / "retro - Control Short (v1 final).mp4"
            v1_draft.write_bytes(b"draft")
            with self.assertRaises(ValueError):
                unified.verify_raw_camera_source(v1_draft, probe_metadata=False)

            prev_draft = inputs / "prev_v1_final.mp4"
            prev_draft.write_bytes(b"draft")
            with self.assertRaises(ValueError):
                unified.verify_raw_camera_source(prev_draft, probe_metadata=False)

            in_output_dir = outputs / "controlbui_021347_2.mp4"
            in_output_dir.write_bytes(b"draft")
            with self.assertRaises(ValueError):
                unified.verify_raw_camera_source(in_output_dir, probe_metadata=False)

    def test_zero_glow_decontamination_strips_bright_wall_spill_from_dark_hair(self) -> None:
        # Simulate dark hair interior (BGR ~ 18) surrounded by bright beige wall spill (BGR ~ 215) at alpha = 0.35
        bgr = np.full((80, 80, 3), 215, dtype=np.uint8)
        alpha = np.zeros((80, 80), dtype=np.uint8)
        bgr[20:60, 20:60] = 18
        alpha[20:60, 20:60] = 255
        # Semi-transparent 3px outer fringe contaminated with bright room wall (BGR = 155, alpha = 90)
        alpha[17:20, 20:60] = 90
        bgr[17:20, 20:60] = 155

        clean_bgr, clean_a = matte_v3.refine_alpha_and_decontaminate_straight_rgba(bgr, alpha)
        # Interior stays dark studio charcoal, and semi-transparent hair fringe must NOT stay bright 155 gray!
        fringe_mask = (clean_a > 10) & (clean_a < 180)
        if np.any(fringe_mask):
            self.assertLess(float(np.mean(clean_bgr[fringe_mask])), 48.0)

    def test_bottom_anchor_solver_eliminates_floating_chest_gap_across_all_four_modes(self) -> None:
        # Probed landmarks where raw clip terminates at y=1690 (floating mid-torso if un-occluded!)
        full_sol = matte_v3.solve_anchored_pane_transform(1080, 1920, head_top_y=170, anchor_y=1690, headroom_px=130)
        self.assertEqual(full_sol["floatingGapPx"], 0.0)
        self.assertTrue(full_sol["useArchitecturalDeskLedge"])
        self.assertEqual(full_sol["deskLedgeTopYPx"], 1580)

        crt_sol = matte_v3.solve_anchored_pane_transform(985, 1243, head_top_y=170, anchor_y=1690, headroom_px=96)
        self.assertEqual(crt_sol["floatingGapPx"], 0.0)
        self.assertGreaterEqual(crt_sol["mappedBottomAnchorYPx"], 1243.0)

        c1_sol = matte_v3.solve_anchored_pane_transform(1080, 1146, head_top_y=170, anchor_y=1310, headroom_px=100)
        self.assertEqual(c1_sol["floatingGapPx"], 0.0)
        self.assertAlmostEqual(c1_sol["mappedHeadTopYPx"], 102.0, delta=1.0)
        self.assertAlmostEqual(c1_sol["mappedBottomAnchorYPx"], 1148.0, delta=1.0)

        c2_sol = matte_v3.solve_anchored_pane_transform(1080, 1040, head_top_y=170, anchor_y=1310, headroom_px=96)
        self.assertEqual(c2_sol["floatingGapPx"], 0.0)
        self.assertAlmostEqual(c2_sol["mappedBottomAnchorYPx"], 1042.0, delta=1.0)

    def test_matted_presenter_tsx_bans_drop_shadow_and_enforces_bottom_anchor(self) -> None:
        tsx = (REPO_ROOT / "shared/remotion-template/MattedPresenter.tsx").read_text(encoding="utf-8")
        self.assertNotIn("drop-shadow(", tsx)
        self.assertIn('filter: "none"', tsx)
        self.assertIn('transformOrigin: "50% 100%"', tsx)
        self.assertIn("toneMapped={false}", tsx)

    def test_podcast_dsp_chain_has_zero_dry_bleed_and_192k_oversampled_alimiter(self) -> None:
        chain = podcast_dsp.build_podcast_ffmpeg_dsp_chain()
        lim = podcast_dsp.build_oversampled_true_peak_limiter_tail()
        self.assertIn("agate=mode=downward", chain)
        self.assertIn("equalizer=f=155", chain)   # anechoic chest warmth
        self.assertIn("equalizer=f=290", chain)   # room boxiness cut
        self.assertIn("adynamicequalizer=dfrequency=6600", chain)  # Arabic wideband de-esser
        self.assertIn("aresample=192000", lim)
        self.assertIn("level=0", lim)

        sh = (REPO_ROOT / "shared/scripts/02_local_matting_and_audio.sh").read_text(encoding="utf-8")
        self.assertNotIn("--atten-lim 14", sh)
        self.assertNotIn("volume=0.15[dry]", sh)

    def test_unified_v2_plan_is_native_only(self) -> None:
        overlay_path('episodes/control-oldest-house')
        with tempfile.TemporaryDirectory() as td:
            plan = unified.build_unified_v2_execution_plan("control-oldest-house", Path(td), stack="native", version_label="v2")
            self.assertEqual(plan["stacksExecuted"], ["native"])
            self.assertEqual(list(plan["deliverables"]), ["native"])
            self.assertTrue(plan["deliverables"]["native"]["finalMp4"].endswith("retro - Control Short (v2 native).mp4"))
            self.assertEqual(plan["sharedStages"]["zeroGlowAndFramingContract"]["outerColoredRimGlowIntensity"], 0.0)
            self.assertEqual(plan["sharedStages"]["podcastAudioIsolation"]["dryRoomBleedRatio"], 0.0)
            for stack in ("artcraft", "both"):
                with self.assertRaises(ValueError):
                    unified.build_unified_v2_execution_plan("control-oldest-house", Path(td), stack=stack)

    def test_shadow_toe_uses_scalar_rec709_luma_without_plate_channel_drift(self) -> None:
        # Pure neutral foreground plate vs same neutral card + 2% asymmetric dark shadow tint (B=30, G=10, R=30)
        alpha = np.zeros((100, 100), dtype=np.uint8)
        alpha[10:90, 10:90] = 255
        bgr_pure = np.full((100, 100, 3), 120, dtype=np.uint8)
        bgr_tinted = bgr_pure.copy()
        bgr_tinted[15:25, 15:25] = [30, 10, 30]

        out_pure, _ = matte_v3.refine_alpha_and_decontaminate_straight_rgba(bgr_pure, alpha)
        out_tinted, _ = matte_v3.refine_alpha_and_decontaminate_straight_rgba(bgr_tinted, alpha)

        # Measure neutral interior card (far from the tinted corner): G-B and G-R delta across plates must be <= 1
        roi_pure = out_pure[50:70, 50:70].astype(np.float32)
        roi_tinted = out_tinted[50:70, 50:70].astype(np.float32)
        pure_gb = float(np.mean(roi_pure[..., 1] - roi_pure[..., 0]))
        tinted_gb = float(np.mean(roi_tinted[..., 1] - roi_tinted[..., 0]))
        pure_gr = float(np.mean(roi_pure[..., 1] - roi_pure[..., 2]))
        tinted_gr = float(np.mean(roi_tinted[..., 1] - roi_tinted[..., 2]))
        self.assertLessEqual(abs(pure_gb - tinted_gb), 1.0)
        self.assertLessEqual(abs(pure_gr - tinted_gr), 1.0)

    def test_unified_episode_defaults_to_native_stack(self) -> None:
        overlay_path('episodes/control-oldest-house')
        with tempfile.TemporaryDirectory() as td:
            default_plan = unified.build_unified_v2_execution_plan("control-oldest-house", Path(td))
            self.assertEqual(default_plan["requestedStack"], "native")
            self.assertEqual(default_plan["stacksExecuted"], ["native"])

            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = unified.main(["plan", "--episode", "control-oldest-house", "--workdir", td])
            self.assertEqual(rc, 0)
            cli_plan = json.loads(buf.getvalue())
            self.assertEqual(cli_plan["requestedStack"], "native")


    def test_podcast_dsp_adynamicequalizer_and_deep_filter_flags_and_asr_float32(self) -> None:
        chain_v6 = podcast_dsp.build_podcast_ffmpeg_dsp_chain(use_cutabove=False)
        self.assertNotIn("cutabove", chain_v6)
        self.assertNotIn("boostbelow", chain_v6)
        self.assertIn("mode=cut:direction=upward", chain_v6)
        self.assertIn("mode=boost:direction=downward", chain_v6)

        chain_v7 = podcast_dsp.build_podcast_ffmpeg_dsp_chain(use_cutabove=True)
        self.assertIn("mode=cutabove", chain_v7)
        self.assertIn("mode=boostbelow", chain_v7)

        chain = podcast_dsp.build_podcast_ffmpeg_dsp_chain()
        if shutil.which("ffmpeg"):
            probe = subprocess.run(
                ["ffmpeg", "-hide_banner", "-f", "lavfi", "-i", "sine=f=1000:d=0.1", "-af", chain, "-f", "null", "-"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(probe.returncode, 0, msg=probe.stderr)

        pvi_txt = (REPO_ROOT / "shared/scripts/podcast_voice_isolator.py").read_text(encoding="utf-8")
        twin_txt = (REPO_ROOT / "shared/scripts/rog_digital_twin_runner.py").read_text(encoding="utf-8")
        self.assertIn("--atten-lim-db", pvi_txt)
        self.assertNotIn('"--atten-lim"', pvi_txt)
        # REVAMP: house DeepFilterNet3 = --pf -a 24 (measured); no 14 or 42 dB left.
        # Round 9: the twin reads the Shorts/presenter limit from house instead of a literal (still 24 dB, checked at runtime).
        self.assertIn('"--atten-lim-db", str(int(house_standards.get("denoise.deepfilternet_atten_lim_db")))', twin_txt)
        self.assertEqual(int(house_standards.get("denoise.deepfilternet_atten_lim_db")), 24)
        self.assertNotIn("--atten-lim 14", twin_txt)
        self.assertNotIn('"--atten-lim-db", "42"', pvi_txt)

        tw_txt = (REPO_ROOT / "skills/word-captions-arabic-english/scripts/transcribe_words.py").read_text(encoding="utf-8")
        wd_txt = (REPO_ROOT / "skills/anime-portrait-talking-rig/scripts/words.py").read_text(encoding="utf-8")
        for src_txt in (tw_txt, wd_txt):
            self.assertIn("decode_audio_16k_mono_f32", src_txt)
            self.assertIn("np.float32", src_txt)
            self.assertIn("m.transcribe(audio_f32", src_txt)


        import build_continuous_audio_bus as audio_bus

        for bad_kw in (
            {"cold_open_sec": 0.1, "speech_end_sec": 10.0, "total_sec": 12.0},
            {"cold_open_sec": 3.0, "speech_end_sec": 2.5, "total_sec": 5.0},
            {"cold_open_sec": 1.0, "speech_end_sec": 5.0, "total_sec": 5.2},
        ):
            with self.assertRaises(ValueError):
                audio_bus.validate_bus_timings(**bad_kw)

        dry_bus = audio_bus.build_master_bus("v.wav", "b.wav", "c.wav", "out.wav", dry_run=True)
        self.assertTrue(dry_bus["dryRun"])
        self.assertEqual(dry_bus["codec"], "pcm_s24le")

        # 1. Zero-glow shadow-toe background mask keeps >6px exterior at [0,0,0]
        bg_bgr = np.full((64, 64, 3), 180, dtype=np.uint8)
        bg_alpha = np.zeros((64, 64), dtype=np.uint8)
        bg_bgr[20:44, 20:44] = 90
        bg_alpha[20:44, 20:44] = 255
        out_bgr, out_alpha = matte_v3.refine_alpha_and_decontaminate_straight_rgba(bg_bgr, bg_alpha)
        self.assertTrue(np.all(out_alpha[0:5, 0:5] == 0))
        self.assertTrue(np.all(out_bgr[0:5, 0:5] == 0))

        # 2. Mismatched alpha shape triggers resize inside probe_matted_bbox_landmarks without IndexError
        mask_sq = np.zeros((1920, 1920), dtype=np.uint8)
        mask_sq[180:1650, 300:1400] = 255
        landmarks = matte_v3.probe_matted_bbox_landmarks([mask_sq], width=1080, height=1920)
        self.assertEqual(landmarks["headTopY"], 180)
        self.assertGreater(landmarks["torsoBottomSolidY"], 1600)

        # 3. verify_raw_camera_source ancestor out/ allow vs output/ & symlink block + CLI stderr rc=2
        with tempfile.TemporaryDirectory() as td_raw:
            troot = Path(td_raw)
            nested_ok = troot / "out" / "ep" / "inputs" / "cam_raw.mp4"
            nested_ok.parent.mkdir(parents=True, exist_ok=True)
            nested_ok.write_bytes(b"ok")
            ok_res = unified.verify_raw_camera_source(nested_ok, probe_metadata=False)
            self.assertEqual(ok_res["filename"], "cam_raw.mp4")

            bad_sym_target = troot / "out" / "ep" / "output" / "v1_render.mp4"
            bad_sym_target.parent.mkdir(parents=True, exist_ok=True)
            bad_sym_target.write_bytes(b"render")
            bad_sym = nested_ok.parent / "cam_link.mp4"
            bad_sym.symlink_to(bad_sym_target)
            with self.assertRaises(ValueError):
                unified.verify_raw_camera_source(bad_sym, probe_metadata=False)

            err_buf = io.StringIO()
            with contextlib.redirect_stderr(err_buf):
                rc_err = unified.main(["verify-raw", str(bad_sym)])
            self.assertEqual(rc_err, 2)
            self.assertEqual(json.loads(err_buf.getvalue())["errorType"], "ValueError")

        # 4. podcast_voice_isolator dynamic loudnorm fallback + nara_wpe odd-length padding
        fake_utils = types.ModuleType("nara_wpe.utils")
        fake_utils.stft = lambda y, size=2048, shift=512: np.zeros((y.shape[1] // shift + 1, y.shape[0], size // 2 + 1), dtype=np.complex128)  # type: ignore[attr-defined]
        fake_utils.istft = lambda Z, size=2048, shift=512: np.zeros((Z.shape[0], Z.shape[2] * shift), dtype=np.float64)  # type: ignore[attr-defined]
        fake_wpe = types.ModuleType("nara_wpe.wpe")
        fake_wpe.wpe = lambda Y, **_k: Y  # type: ignore[attr-defined]
        fake_pkg = types.ModuleType("nara_wpe")
        with mock.patch.dict(sys.modules, {"nara_wpe": fake_pkg, "nara_wpe.utils": fake_utils, "nara_wpe.wpe": fake_wpe}):
            wpe_out, wpe_ok = podcast_dsp.stage1_nara_wpe_48k(np.ones(48007, dtype=np.float32))
            self.assertTrue(wpe_ok)
            self.assertEqual(len(wpe_out), 48007)

        if shutil.which("ffmpeg"):
            with tempfile.TemporaryDirectory() as td_ln:
                p_in = Path(td_ln) / "pre.wav"
                p_out = Path(td_ln) / "out.wav"
                subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", "sine=f=440:d=1.0", "-ar", "48000", "-ac", "1", str(p_in)], check=True, capture_output=True)
                p1_dyn = subprocess.CompletedProcess(
                    ["ffmpeg"],
                    0,
                    stdout="",
                    stderr=json.dumps({
                        "input_i": "-20.0",
                        "input_tp": "-3.0",
                        "input_lra": "4.0",
                        "input_thresh": "-30.0",
                        "target_offset": "0.0",
                        "normalization_type": "dynamic",
                    }),
                )
                orig_run = subprocess.run
                seen_cmds: list[list[str]] = []

                ver_buf = io.StringIO()
                with contextlib.redirect_stdout(ver_buf):
                    with self.assertRaises(SystemExit) as cm_ver:
                        unified.main(["--version"])
                self.assertEqual(cm_ver.exception.code, 0)

                def _spy_run(cmd: list[str], *a: object, **kw: object) -> subprocess.CompletedProcess[str]:
                    seen_cmds.append(list(cmd))
                    if len(seen_cmds) == 1:
                        return p1_dyn
                    return orig_run(cmd, *a, **kw)  # type: ignore[arg-type]

                with mock.patch("subprocess.run", side_effect=_spy_run):
                    dyn_res = podcast_dsp.two_pass_loudnorm_vocal(p_in, p_out)
                self.assertEqual(dyn_res["normalizationType"], "dynamic")
                self.assertIn("volume=6.00dB", " ".join(seen_cmds[1]))
                self.assertTrue(p_out.is_file())

                # Real end-to-end audio bus mix + loudnorm verification
                bus_dir = Path(td_ln) / "bus"
                bus_dir.mkdir()
                v_wav, b_wav, c_wav, m_wav = bus_dir / "v.wav", bus_dir / "b.wav", bus_dir / "c.wav", bus_dir / "m.wav"
                for src, dur, freq in ((v_wav, "2.5", 330), (b_wav, "4.0", 220), (c_wav, "0.6", 880)):
                    subprocess.run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=f={freq}:d={dur}:r=48000", "-ac", "2", str(src)], check=True, capture_output=True)
                bus_rep = audio_bus.build_master_bus(str(v_wav), str(b_wav), str(c_wav), str(m_wav), cold_open_sec=0.5, speech_end_sec=2.8, total_sec=3.5)
                self.assertEqual(bus_rep["codec"], "pcm_s24le")
                self.assertTrue(m_wav.is_file())
                if shutil.which("ffprobe"):
                    pr = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name", "-of", "default=nw=1:nk=1", str(m_wav)], capture_output=True, text=True, check=True)
                    self.assertEqual(pr.stdout.strip(), "pcm_s24le")
                eb = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(m_wav), "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True, check=True)
                import re as _re
                mi = _re.findall(r"I:\s*([-+]?\d+(?:\.\d+)?)\s*LUFS", eb.stderr)
                mtp = _re.findall(r"Peak:\s*([-+]?\d+(?:\.\d+)?)\s*dBFS", eb.stderr)
                self.assertTrue(mi)
                self.assertGreaterEqual(float(mi[-1]), -15.5)
                self.assertLessEqual(float(mi[-1]), -12.5)
                self.assertTrue(mtp)
                self.assertLessEqual(float(mtp[-1]), -1.4)


if __name__ == "__main__":
    unittest.main()
