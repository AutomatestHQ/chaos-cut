"""Regression tests for QA gate bugfixes (#27 section_loudness, #28 VP_PYTHON, bgm_under_voice, sprite_motion_check crop, Arabic word_baseline)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "skills/video-qa-gate/scripts"
sys.path.insert(0, str(QA))
import bgm_under_voice as bgm  # noqa: E402
import input_limited as il  # noqa: E402
import sprite_motion_check as smc  # noqa: E402
import text_alignment as ta  # noqa: E402


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
class TestQaGateBugfixes(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="vp-qa-fix-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_section_loudness_reads_per_section_not_overall(self) -> None:
        # 6 s video: first 3 s at 0.8 amplitude (~-5 LUFS), last 3 s at 0.08 amplitude (~-25 LUFS) -> ~20 LU spread
        vid = self.d / "spread.mp4"
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=gray:s=1080x1920:r=30:d=6",
                "-f", "lavfi", "-i", "sine=f=440:d=3,volume=0.8",
                "-f", "lavfi", "-i", "sine=f=440:d=3,volume=0.08",
                "-filter_complex", "[1:a][2:a]concat=n=2:v=0:a=1[a]",
                "-map", "0:v", "-map", "[a]",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                "-c:a", "aac", "-ar", "48000", "-shortest", str(vid),
            ],
            check=True,
        )
        r = subprocess.run(
            ["bash", str(QA / "qa_gate.sh"), str(vid)],
            capture_output=True, text=True,
            env={**os.environ, "QA_PROFILE": "generic", "SECTIONS": "cold:0:3 body:3:6"},
        )
        self.assertIn("FAIL section_loudness", r.stdout, r.stdout + r.stderr)
        # Verify the two reported I= values are not clamped identically to overall
        sec_lines = [ln for ln in r.stdout.splitlines() if ln.startswith("section ")]
        self.assertEqual(len(sec_lines), 2, sec_lines)
        i_vals = [ln.split("I=")[1].strip() for ln in sec_lines]
        self.assertNotEqual(i_vals[0], i_vals[1], f"expected distinct section I=, got {sec_lines}")

    def test_vp_python_env_override_respected(self) -> None:
        vid = self.d / "ok.mp4"
        subprocess.run(
            [
                "ffmpeg", "-v", "error", "-y",
                "-f", "lavfi", "-i", "color=c=gray:s=1080x1920:r=30:d=4",
                "-f", "lavfi", "-i", "sine=f=220:d=4,volume=0.15",
                "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast",
                "-c:a", "aac", "-ar", "48000", "-shortest", str(vid),
            ],
            check=True,
        )
        r = subprocess.run(
            ["bash", str(QA / "qa_gate.sh"), str(vid)],
            capture_output=True, text=True,
            env={"PATH": "/usr/bin:/bin:/usr/local/bin", "VP_PYTHON": sys.executable, "QA_PROFILE": "generic"},
        )
        self.assertIn("PASS fps", r.stdout, r.stdout + r.stderr)

    def test_bgm_under_voice_bs1770_channel_sum(self) -> None:
        # 1 s stereo 1 kHz sine at amplitude A: mean-square per channel is A^2 / 2, stereo sum is A^2
        sr = bgm._SR
        t = np.arange(sr, dtype=np.float64) / sr
        a = 0.1
        mono = a * np.sin(2 * np.pi * 1000.0 * t)
        stereo = np.stack([mono, mono], axis=1)
        left_only = np.stack([mono, np.zeros_like(mono)], axis=1)
        l_stereo = bgm.section_lufs(stereo, 0.0, 1.0, sr=sr)
        l_left = bgm.section_lufs(left_only, 0.0, 1.0, sr=sr)
        # Doubling channel count (both equal channels) must be ~+3.01 LU louder than one active channel
        self.assertAlmostEqual(l_stereo - l_left, 3.01, places=1)

    def test_arabic_connected_ligature_word_baseline(self) -> None:
        # Flat horizontal bar at y=28..35 (rows 28..34 inclusive -> baseline 35), with narrow descender tail down to y=48
        m = np.zeros((50, 60), dtype=bool)
        m[10:28, 12:18] = True   # tall ascender
        m[28:35, 8:52] = True    # horizontal Arabic baseline stroke (44 px wide of 60)
        m[35:48, 42:48] = True   # narrow connected descender tail (6 px wide)
        self.assertEqual(ta.word_baseline(m), 35)

    def test_sprite_motion_differs_ignores_clean_matching_dark_pixels(self) -> None:
        # Identical static card (#111626 = (17,22,38)) over dark moving B-roll where different subregions match clean within tol=24.
        a = np.full((40, 40, 3), (17, 22, 38), dtype=np.int16)
        b = np.full((40, 40, 3), (17, 22, 38), dtype=np.int16)
        ma = np.ones((40, 40), dtype=bool)
        mb = np.ones((40, 40), dtype=bool)
        ma[:20, :20] = False   # top-left dark gameplay matches card bg on frame A
        mb[20:, 20:] = False   # bottom-right dark gameplay matches card bg on frame B
        self.assertEqual(smc.differs(a, b, tol=24, shift=2, ma=ma, mb=mb), 0)
        # Real pose swap inside foreground still triggers > 0 changed pixels
        b[10:20, 10:20] = (220, 40, 40)
        mb[10:20, 10:20] = True
        self.assertEqual(smc.differs(a, b, tol=24, shift=2, ma=ma, mb=mb), 100)

    def test_headroom_eye_line_only_is_input_limited_even_with_source_cropped_frames(self) -> None:
        report = {
            "schema": "retro.source_feasibility.v1",
            "source": "aroll.mp4",
            "window_s": 23.2,
            "checks": {"headroom": {"feasible": False, "best_window": {"start_s": 0.0}}},
            "feedback": ["headroom: eye line too high across whole take"],
        }
        plan = {"presenter": [{"t0": 2.933, "t1": 26.133}]}
        eye_only = json.dumps({"source_checked": True, "source_cropped_frames": 609, "failures": [{"frame": 88, "why": "eye line too high"}]})
        ok, _ = il.decide("headroom", report, plan, eye_only)
        self.assertTrue(ok)
        non_cropped_hr = json.dumps({"source_checked": True, "source_cropped_frames": 609, "failures": [{"frame": 88, "why": "headroom below minimum"}]})
        ok2, why2 = il.decide("headroom", report, plan, non_cropped_hr)
        self.assertFalse(ok2)
        self.assertIn("reshoot flag", why2)

    def test_arabic_lam_alef_floating_stroke_word_baseline(self) -> None:
        # Three components >= 0.5*top: tall body ending at y=42, wide baseline component at y=42..52, plus a floating inner stroke y=8..35 (h=27 >= 0.5*44=22, < 0.72*44=31.7).
        m = np.zeros((55, 70), dtype=bool)
        m[6:50, 8:16] = True     # tall vertical stem (h=44)
        m[26:50, 20:56] = True   # wide body down to y=50
        m[38:42, 20:64] = True   # dense baseline ink bar crossing y=38..42
        m[8:35, 30:38] = True    # floating inner stroke ending at y=35
        self.assertGreaterEqual(ta.word_baseline(m), 42)

    def test_split_headroom_exempts_source_cropped_flat_top(self) -> None:
        # 5 frames 320x320: flat-topped blob starting right at row 0 (source-cropped hair).
        fr = np.zeros((5, 320, 320), dtype=np.uint8)
        fr[:, 0:180, 90:230] = 255
        alpha = self.d / "cropped.mkv"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "320x320", "-r", "30", "-i", "-",
             "-c:v", "ffv1", str(alpha)],
            input=fr.tobytes(), check=True,
        )
        res = subprocess.run(
            [sys.executable, str(QA / "split_headroom.py"), str(alpha), "--panel", "0:300", "--size", "320x320", "--source-alpha", str(alpha)],
            capture_output=True, text=True,
        )
        self.assertEqual(res.returncode, 3, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["failed_frames"], 0)
        self.assertEqual(data["source_cropped_frames"], 5)

    def test_headroom_mixed_crop_input_limited_only_when_source_below_floor(self) -> None:
        plan = {"presenter": [{"t0": 2.933, "t1": 26.133}]}
        mixed_hr = json.dumps({
            "source_checked": True,
            "source_cropped_frames": 785,
            "failures": [{"frame": 120, "why": "headroom below minimum", "headroom_px": 18, "min_px": 96.0}],
        })
        # Source feasibility proves unzoomed hair_top_px=[0, 89] < 96 floor -> INPUT-LIMITED allowed
        rep_tight = {
            "schema": "retro.source_feasibility.v1",
            "source": "aroll.mp4",
            "window_s": 25.0,
            "thresholds": {"head_min": 42.4},
            "checks": {"headroom": {"feasible": False, "best_window": {"start_s": 0.0, "hair_top_px": [0.0, 89.0]}}},
            "feedback": ["headroom/eye line: too tight"],
        }
        ok, _ = il.decide("headroom", rep_tight, plan, mixed_hr)
        self.assertTrue(ok)
        # Edit-induced zoom shrinkage where unzoomed source was >= floor -> stays FAIL
        rep_edit_shrink = {
            **rep_tight,
            "checks": {"headroom": {"feasible": False, "best_window": {"start_s": 0.0, "hair_top_px": [110.0, 140.0]}}},
        }
        ok_shrink, why_shrink = il.decide("headroom", rep_edit_shrink, plan, mixed_hr)
        self.assertFalse(ok_shrink)
        self.assertIn("reshoot flag", why_shrink)
        # Headroom above maximum -> never INPUT-LIMITED even with source_cropped_frames
        above_max = json.dumps({
            "source_checked": True,
            "source_cropped_frames": 10,
            "failures": [{"frame": 50, "why": "headroom above maximum (subject looks like it is sinking)"}],
        })
        ok_max, _ = il.decide("headroom", rep_tight, plan, above_max)
        self.assertFalse(ok_max)

    def test_master_linear_rejects_numeric_report_and_creates_no_stray_file(self) -> None:
        src = self.d / "in.wav"
        out = self.d / "out.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=220:d=1", "-ar", "48000", str(src)], check=True)
        res = subprocess.run(
            ["bash", str(ROOT / "skills/loudness-mastering/scripts/master_linear.sh"), str(src), str(out), "-13.6", "-2.6"],
            cwd=self.d, capture_output=True, text=True,
        )
        self.assertEqual(res.returncode, 2, res.stdout + res.stderr)
        self.assertFalse((self.d / "-13.6").exists())

    def test_qa_gate_need_ordering_and_worker_parity(self) -> None:
        vid = self.d / "clip.mp4"
        subprocess.run([
            "ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=gray:s=360x640:r=30:d=2",
            "-f", "lavfi", "-i", "sine=f=330:d=2,volume=0.3",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast", "-c:a", "aac", "-ar", "48000",
            "-shortest", str(vid),
        ], check=True)
        voice = self.d / "v.wav"
        music = self.d / "m.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=300:d=2,volume=0.4", "-ar", "48000", str(voice)], check=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=150:d=2,volume=0.05", "-ar", "48000", str(music)], check=True)
        env_base = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "QA_PROFILE": "generic", "VOICE_STEM": str(voice), "MUSIC_STEM": str(music)}
        r1 = subprocess.run(["bash", str(QA / "qa_gate.sh"), str(vid), "360", "640", "30"], capture_output=True, text=True, env={**env_base, "QA_WORKERS": "1"})
        r3 = subprocess.run(["bash", str(QA / "qa_gate.sh"), str(vid), "360", "640", "30"], capture_output=True, text=True, env={**env_base, "QA_WORKERS": "3"})
        self.assertNotIn("need: command not found", r1.stdout + r1.stderr)
        self.assertEqual(r1.returncode, r3.returncode)
        self.assertEqual(r1.stdout, r3.stdout)

    def test_end_card_readability_gate_and_cta_reconciliation(self) -> None:
        import end_card_check as ecc  # noqa: E402
        end_tsx = (ROOT / "skills/end-card-stinger/templates/EndCard.tsx").read_text(encoding="utf-8")
        self.assertNotIn("قولنا رأيك في الكومنتات؟", end_tsx)
        self.assertIn("{question ?", end_tsx)

        # Missing end_card_text -> rc=2
        rc_miss, _, _ = ecc.check_end_card({"end_card": [{"t0": 10.0, "t1": 12.0}], "last_caption_t1": 10.0})
        self.assertEqual(rc_miss, 2)

        # v1 failure fixture: 1.933 s / 13 words / 56 chars
        v1 = {
            "duration_s": 50.43,
            "last_caption_t1": 48.2,
            "end_card": [{"t0": 48.2, "t1": 50.133}],
            "end_card_text": "w1 w2 w3 w4 w5 w6 w7 w8 w9 w10 w11 w12 w13",
            "end_card_word_count": 13,
            "end_card_char_count": 56,
            "end_card_enter_settle_s": 0.4,
            "end_card_fade_out_s": 0.3,
        }
        rc_v1, fails_v1, _ = ecc.check_end_card(v1, is_short=True)
        self.assertEqual(rc_v1, 1)
        self.assertTrue(any("hold" in f for f in fails_v1), fails_v1)
        self.assertTrue(any("cps" in f for f in fails_v1), fails_v1)

        # Brand-only 2.8 s lockup passes
        rc_brand, fails_brand, _ = ecc.check_end_card({
            "duration_s": 30.0, "last_caption_t1": 27.2, "end_card": [{"t0": 27.2, "t1": 30.0}],
            "end_card_text": "", "end_card_word_count": 0, "end_card_char_count": 0,
            "end_card_enter_settle_s": 0.4, "end_card_fade_out_s": 0.3,
        }, is_short=True)
        self.assertEqual(rc_brand, 0, fails_brand)

        # 4.0 s 7-word CTA+lockup passes
        rc_cta, fails_cta, _ = ecc.check_end_card({
            "duration_s": 40.0, "last_caption_t1": 36.0, "end_card": [{"t0": 36.0, "t1": 40.0}],
            "end_card_text": "Want part two? Comment below now",
            "end_card_word_count": 6, "end_card_char_count": 27,
            "end_card_enter_settle_s": 0.4, "end_card_fade_out_s": 0.3,
        }, is_short=True)
        self.assertEqual(rc_cta, 0, fails_cta)
        rc_cta7, fails_cta7, _ = ecc.check_end_card({
            "duration_s": 40.0, "last_caption_t1": 36.0, "end_card": [{"t0": 36.0, "t1": 40.0}],
            "end_card_text": "a bb cc dd ee ff gg",
            "end_card_word_count": 7, "end_card_char_count": 13,
            "end_card_enter_settle_s": 0.4, "end_card_fade_out_s": 0.3,
        }, is_short=True)
        self.assertEqual(rc_cta7, 0, fails_cta7)

        # Bad shapes -> rc=2; negative settle/fade clamped; zero word/char count cannot bypass non-empty text
        rc_bad, _, _ = ecc.check_end_card({"end_card_text": "", "end_card": "bad", "last_caption_t1": 0})
        self.assertEqual(rc_bad, 2)
        rc_bypass, fails_bypass, _ = ecc.check_end_card({
            "end_card_text": "one two three four five six seven eight",
            "end_card_word_count": 0, "end_card_char_count": 0,
            "end_card_enter_settle_s": -5.0, "end_card_fade_out_s": -5.0,
            "end_card": [{"t0": 10.0, "t1": 12.1}], "last_caption_t1": 10.0,
        })
        self.assertEqual(rc_bypass, 1, fails_bypass)
        self.assertTrue(any("hold" in f for f in fails_bypass), fails_bypass)
        # Non-str text and bool/float declared counts -> rc=2
        for bad_plan in (
            {"end_card_text": 123, "end_card": [{"t0": 10.0, "t1": 12.0}], "last_caption_t1": 10.0},
            {"end_card_text": "", "end_card_word_count": True, "end_card": [{"t0": 10.0, "t1": 12.0}], "last_caption_t1": 10.0},
            {"end_card_text": "", "end_card_char_count": 3.5, "end_card": [{"t0": 10.0, "t1": 12.0}], "last_caption_t1": 10.0},
            {"end_card_text": "", "end_card_word_count": -1, "end_card": [{"t0": 10.0, "t1": 12.0}], "last_caption_t1": 10.0},
        ):
            self.assertEqual(ecc.check_end_card(bad_plan)[0], 2, bad_plan)


if __name__ == "__main__":
    unittest.main()
