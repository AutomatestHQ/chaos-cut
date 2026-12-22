#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for 16:9 launch-video QA gates (#61 not-a-presentation, #62 technical/sync/seam/text/loudness/rights)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "skills/video-qa-gate/scripts/launch_video_qa.py"

spec = importlib.util.spec_from_file_location("launch_video_qa", SCRIPT)
lqa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lqa)

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _write_wav(path: Path, samples: np.ndarray, sr: int = 48000) -> None:
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2 if pcm.ndim == 2 else 1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _encode_rgb_mp4(path: Path, frames: list[np.ndarray], fps: int = 60) -> None:
    h, w = frames[0].shape[:2]
    proc = subprocess.Popen(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(fps),
            str(path),
        ],
        stdin=subprocess.PIPE,
    )
    for fr in frames:
        proc.stdin.write(fr.tobytes())
    proc.stdin.close()
    assert proc.wait() == 0


class TestStoryboardPacing61(unittest.TestCase):
    def _good_plan(self) -> dict:
        # 40 s total: S1=8s (20% <= 35%), S2=10s+8s=18s (hosting S1+S2=65% >= 40%),
        # S3=6s + S5=5s = 11s (27.5% >= 25%), S4=3s (avatar visible = 29s = 72.5% >= 55%).
        return {
            "t0": 0.0,
            "t1": 40.0,
            "states": [
                {"id": "b1", "state": "S1", "start": 0.0, "end": 8.0},
                {"id": "b2", "state": "S2", "start": 8.0, "end": 18.0},
                {"id": "b3", "state": "S3", "start": 18.0, "end": 24.0},
                {
                    "id": "b4", "state": "S4", "start": 24.0, "end": 27.0,
                    "terminal_dock": {"height": 340, "bottom_margin": 110},
                },
                {"id": "b5", "state": "S2", "start": 27.0, "end": 35.0},
                {"id": "b6", "state": "S5", "start": 35.0, "end": 40.0},
            ],
            "layout_events": [4.0, 13.0, 31.0],
        }

    def test_good_plan_passes_all_pacing_gates(self) -> None:
        res = lqa.check_storyboard_pacing(self._good_plan())
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["failed"], [])

    def test_state_over_12s_fails(self) -> None:
        p = self._good_plan()
        p["states"][1]["end"] = 22.0  # 14 s state
        p["states"][2]["start"] = 22.0
        res = lqa.check_storyboard_pacing(p)
        self.assertFalse(res["ok"])
        self.assertIn("max_single_state", res["failed"])

    def test_s1_over_35pct_fails(self) -> None:
        p = self._good_plan()
        p["states"][0]["end"] = 10.0
        p["states"][1] = {"id": "b2", "state": "S1", "start": 10.0, "end": 18.0}  # S1 = 45%
        res = lqa.check_storyboard_pacing(p)
        self.assertFalse(res["ok"])
        self.assertIn("s1_host_cap", res["failed"])

    def test_terminal_dock_too_small_or_too_low_or_missing_fails(self) -> None:
        p = self._good_plan()
        p["states"][3]["terminal_dock"] = {"height": 260, "bottom_margin": 60}
        res = lqa.check_storyboard_pacing(p)
        self.assertFalse(res["ok"])
        self.assertIn("terminal_dock", res["failed"])

        p2 = self._good_plan()
        del p2["states"][3]["terminal_dock"]
        res2 = lqa.check_storyboard_pacing(p2)
        self.assertFalse(res2["ok"])
        self.assertIn("terminal_dock", res2["failed"])

    def test_layout_event_gap_over_10s_fails(self) -> None:
        p = self._good_plan()
        p["states"][1]["end"] = 19.5  # 11.5 s gap if no mid event
        p["states"][2]["start"] = 19.5
        p["layout_events"] = [4.0, 31.0]
        res = lqa.check_storyboard_pacing(p)
        self.assertFalse(res["ok"])
        self.assertIn("layout_event_max_gap", res["failed"])


@unittest.skipUnless(HAVE_FF, "ffmpeg required")
class TestMediaGates61And62(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        base = REPO_ROOT / ".chaos-engine-state" / "logs"
        base.mkdir(parents=True, exist_ok=True)
        cls.tmp = Path(tempfile.mkdtemp(prefix="launch-qa-test-", dir=base))

    @classmethod
    def tearDownClass(cls) -> None:
        if cls.tmp.exists():
            shutil.rmtree(cls.tmp)

    def test_static_gate_fails_static_clip_and_passes_moving_clip(self) -> None:
        static_mp4 = self.tmp / "static.mp4"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x102030:s=320x180:r=30:d=5",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(static_mp4)],
            check=True,
        )
        r_bad = lqa.check_graphics_static(static_mp4)
        self.assertFalse(r_bad["ok"], r_bad)
        self.assertGreater(r_bad["max_frozen_span_s"], 4.0)

        moving_mp4 = self.tmp / "moving.mp4"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=3",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(moving_mp4)],
            check=True,
        )
        r_ok = lqa.check_graphics_static(moving_mp4)
        self.assertTrue(r_ok["ok"], r_ok)

    def test_cfr_60_and_unique_frames_pass_and_fail(self) -> None:
        frames_ok = []
        for i in range(30):
            arr = np.full((180, 320, 3), 20, dtype=np.uint8)
            x = (i * 8) % 240
            arr[20:140, x:x + 40] = (200, 120, 40)
            frames_ok.append(arr)
        v_ok = self.tmp / "cfr60_ok.mp4"
        _encode_rgb_mp4(v_ok, frames_ok, fps=60)
        # Wrong resolution (320x180 != 1920x1080) MUST fail when check_resolution=True (default)
        res_wrong_res = lqa.check_cfr_and_uniqueness(v_ok, avatar_crop=(0, 0, 320, 180), mg_crop=(0, 0, 320, 180))
        self.assertFalse(res_wrong_res["ok"])
        self.assertFalse(res_wrong_res["resolution_ok"])

        res = lqa.check_cfr_and_uniqueness(v_ok, avatar_crop=(0, 0, 320, 180), mg_crop=(0, 0, 320, 180), check_resolution=False)
        self.assertTrue(res["ok"], res)

        # Duplicate hold > 4 frames on avatar crop fails
        frames_dup = [frames_ok[0]] * 10 + frames_ok[10:]
        v_dup = self.tmp / "cfr60_dup.mp4"
        _encode_rgb_mp4(v_dup, frames_dup, fps=60)
        res_dup = lqa.check_cfr_and_uniqueness(v_dup, avatar_crop=(0, 0, 320, 180), mg_crop=(0, 0, 320, 180), check_resolution=False)
        self.assertFalse(res_dup["ok"])
        self.assertFalse(res_dup["avatar_ok"])

        # 30 fps fails 60/1 CFR check
        v_30 = self.tmp / "cfr30.mp4"
        _encode_rgb_mp4(v_30, frames_ok, fps=30)
        res_30 = lqa.check_cfr_and_uniqueness(v_30, check_resolution=False)
        self.assertFalse(res_30["ok"])
        self.assertFalse(res_30["cfr_ok"])

    def test_av_drift_passes_aligned_and_fails_100ms_shift(self) -> None:
        sr = 48000
        dur = 4.0
        n = int(sr * dur)
        t = np.arange(n, dtype=np.float64) / sr
        rng = np.random.default_rng(7)
        sig = (0.3 * np.sin(2 * np.pi * 330 * t) * (np.sin(2 * np.pi * 2.5 * t) > 0) + 0.1 * rng.standard_normal(n))
        voice = self.tmp / "voice.wav"
        _write_wav(voice, sig, sr=sr)

        aligned = self.tmp / "aligned.mp4"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y",
             "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=4", "-i", str(voice),
             "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-b:a", "192k", "-shortest", str(aligned)],
            check=True,
        )
        r_ok = lqa.check_av_drift(aligned, voice)
        self.assertTrue(r_ok["ok"], r_ok)

        # Shift audio by 120 ms (> 40 ms gate)
        shifted = np.concatenate([np.zeros(int(0.12 * sr)), sig[:-int(0.12 * sr)]])
        voice_shift = self.tmp / "voice_shift.wav"
        _write_wav(voice_shift, shifted, sr=sr)
        shifted_mp4 = self.tmp / "shifted.mp4"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y",
             "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=4", "-i", str(voice_shift),
             "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-b:a", "192k", "-shortest", str(shifted_mp4)],
            check=True,
        )
        r_bad = lqa.check_av_drift(shifted_mp4, voice)
        self.assertFalse(r_bad["ok"], r_bad)
        self.assertGreater(r_bad["max_abs_drift_ms"], 80.0)

        # Silent audio MUST fail closed (never pass with 0.0 ms)
        silent_wav = self.tmp / "silent.wav"
        _write_wav(silent_wav, np.zeros(n, dtype=np.float64), sr=sr)
        silent_mp4 = self.tmp / "silent.mp4"
        subprocess.run(
            ["ffmpeg", "-nostdin", "-v", "error", "-y",
             "-f", "lavfi", "-i", "testsrc2=s=160x90:r=30:d=4", "-i", str(silent_wav),
             "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-b:a", "192k", "-shortest", str(silent_mp4)],
            check=True,
        )
        self.assertFalse(lqa.check_av_drift(silent_mp4, voice)["ok"])

    def test_chunk_seam_ssim_passes_smooth_and_fails_flash_cut_and_empty_boundaries(self) -> None:
        smooth = []
        for i in range(20):
            arr = np.full((90, 160, 3), 40 + i * 3, dtype=np.uint8)
            smooth.append(arr)
        v_smooth = self.tmp / "seam_smooth.mp4"
        _encode_rgb_mp4(v_smooth, smooth, fps=60)
        self.assertTrue(lqa.check_chunk_seam_ssim(v_smooth, [10])["ok"])
        self.assertFalse(lqa.check_chunk_seam_ssim(v_smooth, [])["ok"])

        broken = list(smooth)
        for i in range(10, 20):
            broken[i] = np.full((90, 160, 3), 230 - (i - 10) * 3, dtype=np.uint8)
        v_broken = self.tmp / "seam_broken.mp4"
        _encode_rgb_mp4(v_broken, broken, fps=60)
        self.assertFalse(lqa.check_chunk_seam_ssim(v_broken, [10])["ok"])

    def test_text_endscreen_and_brand_delta_e2000(self) -> None:
        self.assertTrue(lqa.check_text_rules([
            {"text": "Portable working contract", "start": 0.0, "end": 2.5, "glyph_px": 48, "fg_rgb": (255, 255, 255), "bg_rgb": (0, 38, 63)},
        ])["ok"])
        bad_txt = lqa.check_text_rules([
            {"text": "One two three four five six", "start": 0.0, "end": 1.0, "glyph_px": 24, "fg_rgb": (100, 100, 100), "bg_rgb": (120, 120, 120)},
        ])
        self.assertFalse(bad_txt["ok"])
        self.assertEqual(len(bad_txt["issues"]), 4)

        # End-screen keep-out last 20 s
        clean_rgba = np.zeros((108, 192, 4), dtype=np.uint8)
        self.assertTrue(lqa.check_endscreen_keepout([(85.0, clean_rgba)], duration_s=100.0)["ok"])
        bad_rgba = clean_rgba.copy()
        bad_rgba[60:80, 15:60, 3] = 255  # inside left end-screen zone
        self.assertFalse(lqa.check_endscreen_keepout([(85.0, bad_rgba)], duration_s=100.0)["ok"])

        # Brand CIEDE2000 + official logo hash & no-glow
        self.assertAlmostEqual(lqa.delta_e_2000((0, 96, 168), (0, 96, 168)), 0.0, places=4)
        self.assertGreater(lqa.delta_e_2000((0, 96, 168), (200, 40, 40)), 20.0)
        svg = self.tmp / "flat.svg"
        svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><rect width="10" height="10"/></svg>', encoding="utf-8")
        sha = hashlib.sha256(svg.read_bytes()).hexdigest()
        img = np.full((64, 64, 3), (0, 96, 168), dtype=np.uint8)
        self.assertTrue(lqa.check_logo_and_brand(
            logo_path=svg, expected_sha256=sha, rendered_logo_rgb=img, official_logo_rgb=img,
            brand_samples=[((0, 96, 168), (0, 97, 168))],
        )["ok"])
        glow_svg = self.tmp / "glow.svg"
        glow_svg.write_text('<svg xmlns="http://www.w3.org/2000/svg"><filter id="g"><feGaussianBlur stdDeviation="4"/></filter></svg>', encoding="utf-8")
        self.assertFalse(lqa.check_logo_and_brand(logo_path=glow_svg, brand_samples=[((0, 96, 168), (220, 10, 10))])["ok"])

        # SFX density (including cross-grid boundary cluster < 5.0 s) + loudness + music-under-voice
        wav = self.tmp / "mix.wav"
        voice_w = self.tmp / "voice_lvl.wav"
        music_quiet = self.tmp / "music_quiet.wav"
        music_loud = self.tmp / "music_loud.wav"
        sr = 48000
        t = np.arange(sr * 3, dtype=np.float64) / sr
        tone = np.sin(2 * np.pi * 440 * t)
        _write_wav(wav, 0.25 * tone, sr=sr)
        _write_wav(voice_w, 0.25 * tone, sr=sr)
        _write_wav(music_quiet, 0.02 * tone, sr=sr)  # ~22 LU under voice -> PASS
        _write_wav(music_loud, 0.15 * tone, sr=sr)   # ~4 LU under voice -> FAIL
        sfx_bad = lqa.check_audio_and_sfx(wav, sfx_events=[0.01, 1.0, 2.0, 5.005], duration_s=6.0)
        self.assertFalse(sfx_bad["sfx_density"]["ok"], sfx_bad)
        self.assertTrue(lqa.check_audio_and_sfx(wav, voice_wav=voice_w, music_wav=music_quiet)["music_under_voice"]["ok"])
        self.assertFalse(lqa.check_audio_and_sfx(wav, voice_wav=voice_w, music_wav=music_loud)["music_under_voice"]["ok"])


if __name__ == "__main__":
    unittest.main()
