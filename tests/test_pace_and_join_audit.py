#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for skills/motion-compositing-and-joins/scripts/pace_and_join_audit.py (#205, #207)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "motion-compositing-and-joins" / "scripts" / "pace_and_join_audit.py"
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))

try:
    import numpy as np
    HAVE_NUMPY = True
except ModuleNotFoundError:
    HAVE_NUMPY = False

try:
    from PIL import Image
    HAVE_PIL = True
except ModuleNotFoundError:
    HAVE_PIL = False


def _load_mod():
    spec = importlib.util.spec_from_file_location("pace_and_join_audit_mod", SCRIPT)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _write_raw_video(out_path: Path, frames_rgb: "np.ndarray", fps: int) -> None:
    """Encode a uint8 (N, H, W, 3) array into a lossless-ish MP4/MKV for fast synthetic tests."""
    n, h, w, _ = frames_rgb.shape
    cmd = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-v",
        "error",
        "-y",
        "-threads",
        "2",
        "-filter_threads",
        "1",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{w}x{h}",
        "-r",
        str(fps),
        "-i",
        "pipe:0",
        "-c:v",
        "ffv1" if out_path.suffix == ".mkv" else "mpeg4",
        "-q:v",
        "2",
        str(out_path),
    ]
    subprocess.run(cmd, input=frames_rgb.tobytes(), check=True, timeout=60)


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        timeout=90,
    )


@unittest.skipUnless(HAVE_NUMPY and HAVE_PIL, "numpy and pillow required")
class TestRehearseEdit(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="pace-rehearse-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def _write_edit(self, payload: dict) -> Path:
        p = self.d / "edit.json"
        p.write_text(json.dumps(payload), encoding="utf-8")
        return p

    def test_valid_english_and_mixed_arabic_beats_pass(self) -> None:
        edit = self._write_edit(
            {
                "fps": 30,
                "total_frames": 180,
                "beats": [
                    {
                        "frame": 10,
                        "kind": "title",
                        "label": "Fast local cuts",
                        "carry": "hero",
                        "motion": "push_in",
                        "readable": True,
                        "read_until": 40,  # 1.0s, 3.0 wps <= 4.5
                    },
                    {
                        "frame": 60,
                        "kind": "callout",
                        "label": "اختبار Playwright سريع",
                        "carry": None,
                        "motion": "slide_left",
                        "readable": True,
                        "read_until": 90,  # 1.0s, 3.0 wps <= 3.4
                    },
                    {
                        "frame": 120,
                        "kind": "transition",
                        "label": "whip_cut",
                        "carry": True,
                        "motion": "whip",
                        "readable": False,
                        "read_until": None,
                    },
                ],
            }
        )
        res = _run_cli("--rehearse", str(edit))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(data["ok"])
        self.assertEqual(data["clear_frames"], [[10, 40], [60, 90]])
        self.assertEqual(data["clear_frame_count"], 60)
        self.assertEqual([g["start"] for g in data["gaps"]], [0, 40, 90])
        self.assertEqual([g["end"] for g in data["gaps"]], [10, 60, 180])
        self.assertAlmostEqual(data["min_clear_hold_s"], 1.0, places=3)

    def test_non_monotonic_and_float_frame_fail(self) -> None:
        edit = self._write_edit(
            {
                "fps": 30,
                "beats": [
                    {"frame": 30, "kind": "title", "label": "One", "carry": None, "motion": "hold", "readable": True, "read_until": 60},
                    {"frame": 30, "kind": "title", "label": "Dup", "carry": None, "motion": "hold", "readable": True, "read_until": 60},
                    {"frame": 45.5, "kind": "title", "label": "Float", "carry": None, "motion": "hold", "readable": False, "read_until": None},
                ],
            }
        )
        res = _run_cli("--rehearse", str(edit))
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertFalse(data["ok"])
        self.assertIn("FAIL", res.stderr)
        self.assertTrue(any("non-monotonic" in f for f in data["failures"]), data["failures"])
        self.assertTrue(any("integer" in f for f in data["failures"]), data["failures"])

    def test_short_clear_hold_fails(self) -> None:
        edit = self._write_edit(
            {
                "fps": 30,
                "beats": [
                    {"frame": 0, "kind": "title", "label": "Hi", "carry": None, "motion": "pop", "readable": True, "read_until": 8},
                ],
            }
        )
        res = _run_cli("--rehearse", str(edit))
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(any("0.35" in f for f in data["failures"]), data["failures"])

    def test_english_over_4_5_wps_fails(self) -> None:
        edit = self._write_edit(
            {
                "fps": 30,
                "beats": [
                    {
                        "frame": 0,
                        "kind": "caption",
                        "label": "one two three four five",
                        "carry": None,
                        "motion": "cut",
                        "readable": True,
                        "read_until": 30,  # 5.0 wps > 4.5
                    }
                ],
            }
        )
        res = _run_cli("--rehearse", str(edit))
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(any("reading density" in f and "en" in f for f in data["failures"]), data["failures"])

    def test_arabic_mixed_over_3_4_wps_fails(self) -> None:
        edit = self._write_edit(
            {
                "fps": 30,
                "beats": [
                    {
                        "frame": 0,
                        "kind": "caption",
                        "label": "هنا تجربة API سريعة جدا",
                        "carry": None,
                        "motion": "cut",
                        "readable": True,
                        "read_until": 30,  # 5.0 wps > 3.4
                    }
                ],
            }
        )
        res = _run_cli("--rehearse", str(edit))
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertTrue(any("reading density" in f and "mixed_ar" in f for f in data["failures"]), data["failures"])

    def test_four_words_per_second_passes_en_but_fails_mixed_ar(self) -> None:
        en = self._write_edit(
            {
                "fps": 30,
                "beats": [
                    {"frame": 0, "kind": "cap", "label": "one two three four", "carry": None, "motion": "hold", "readable": True, "read_until": 30},
                ],
            }
        )
        self.assertEqual(_run_cli("--rehearse", str(en)).returncode, 0)
        ar = self._write_edit(
            {
                "fps": 30,
                "beats": [
                    {"frame": 0, "kind": "cap", "label": "واحد اتنين Selenium أربعة", "carry": None, "motion": "hold", "readable": True, "read_until": 30},
                ],
            }
        )
        self.assertEqual(_run_cli("--rehearse", str(ar)).returncode, 1)


@unittest.skipUnless(HAVE_FFMPEG and HAVE_NUMPY and HAVE_PIL, "ffmpeg, numpy, and pillow required")
class TestPaceFirstLookPairAndJoins(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="pace-media-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def test_pace_static_detects_quiet_run_and_moving_does_not(self) -> None:
        fps, dur_s = 30, 3.6
        n = int(fps * dur_s)
        h, w = 160, 90

        # Static clip (9:16 aspect -> analysis_size [108, 192]).
        static_frames = np.full((n, h, w, 3), 64, dtype=np.uint8)
        static_path = self.d / "static.mp4"
        _write_raw_video(static_path, static_frames, fps)
        pace_static = self.d / "pace_static.json"
        res_s = _run_cli("--pace", str(static_path), "--out", str(pace_static), "--tail", "1.2", "--window", "1.4")
        self.assertEqual(res_s.returncode, 0, res_s.stdout + res_s.stderr)
        js = json.loads(pace_static.read_text(encoding="utf-8"))
        self.assertEqual(js["analysis_size"], [108, 192])
        self.assertGreaterEqual(len(js["quiet_runs"]), 1)
        self.assertLessEqual(len(js["inspect"]), 3)
        self.assertIsNotNone(js["strongest"])

        # Moving clip: high-contrast moving bar sweeping across full frame continuously.
        moving_frames = np.zeros((n, h, w, 3), dtype=np.uint8)
        for i in range(n):
            phase = (i * 7) % w
            moving_frames[i, :, phase : min(w, phase + 28), :] = 235
            if phase + 28 > w:
                moving_frames[i, :, : (phase + 28) - w, :] = 235
            y0 = (i * 11) % h
            moving_frames[i, y0 : min(h, y0 + 40), :, 1] = 200
        moving_path = self.d / "moving.mp4"
        _write_raw_video(moving_path, moving_frames, fps)
        pace_moving = self.d / "pace_moving.json"
        res_m = _run_cli("--pace", str(moving_path), "--out", str(pace_moving), "--tail", "1.2", "--window", "1.4")
        self.assertEqual(res_m.returncode, 0, res_m.stdout + res_m.stderr)
        jm = json.loads(pace_moving.read_text(encoding="utf-8"))
        self.assertEqual(jm["quiet_runs"], [])
        self.assertGreater(jm["strongest"]["score"], js["strongest"]["score"])

        # --fail-on-quiet exits 1 on static clip.
        res_fail = _run_cli("--pace", str(static_path), "--tail", "1.2", "--window", "1.4", "--fail-on-quiet")
        self.assertEqual(res_fail.returncode, 1)
        self.assertIn("FAIL quiet_run", res_fail.stderr)

    def test_pace_bridges_single_sample_bump_below_0_065(self) -> None:
        mod = _load_mod()
        samples = [
            {"t_s": round(i * 0.1, 3), "area": 0.01, "center": 0.02, "outside": 0.01, "score": 0.0128}
            for i in range(10)
        ]
        # Single bump at index 4 with area=0.05 (< 0.065) and score=0.05 (< 0.065).
        samples[4] = {"t_s": 0.4, "area": 0.05, "center": 0.05, "outside": 0.05, "score": 0.05}
        runs = mod._extract_quiet_runs(samples, 1.0)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["samples"], 10)

        # Bump >= 0.065 splits quiet run into two runs shorter than 9 samples.
        samples[4] = {"t_s": 0.4, "area": 0.09, "center": 0.09, "outside": 0.09, "score": 0.09}
        self.assertEqual(mod._extract_quiet_runs(samples, 1.0), [])

    def test_first_look_16_tile_sheet(self) -> None:
        fps, dur_s = 15, 6.5
        n = int(fps * dur_s)
        frames = np.zeros((n, 90, 160, 3), dtype=np.uint8)
        for i in range(n):
            frames[i, :, :, 0] = (i * 2) % 256
            frames[i, 10:40, (i * 3) % 120 : ((i * 3) % 120) + 30, 1] = 220
        clip = self.d / "opener.mp4"
        _write_raw_video(clip, frames, fps)
        sheet = self.d / "first_look.png"
        res = _run_cli("--first-look", str(clip), "--out", str(sheet))
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["tiles"], 16)
        self.assertEqual(data["grid"], [4, 4])
        self.assertAlmostEqual(data["duration_s"], 6.0, places=2)
        self.assertTrue(sheet.is_file())
        with Image.open(sheet) as im:
            self.assertEqual(list(im.size), data["sheet_size"])
            self.assertGreater(im.size[0], 1000)

    def test_pair_aligns_30fps_vs_60fps_on_shared_action_frame(self) -> None:
        # Both clips share a bright white flash at t = 1.0s (frame 30 @ 30fps, frame 60 @ 60fps).
        f30 = np.full((60, 96, 128, 3), 20, dtype=np.uint8)
        f30[30:] = 230
        f60 = np.full((120, 96, 128, 3), 20, dtype=np.uint8)
        f60[60:] = 230
        clip_a = self.d / "clip30.mkv"
        clip_b = self.d / "clip60.mkv"
        _write_raw_video(clip_a, f30, 30)
        _write_raw_video(clip_b, f60, 60)

        out_auto = self.d / "pair_auto.png"
        res_a = _run_cli("--pair", str(clip_a), str(clip_b), "--out", str(out_auto))
        self.assertEqual(res_a.returncode, 0, res_a.stdout + res_a.stderr)
        da = json.loads(res_a.stdout)
        self.assertEqual(da["frame_a"], 30)
        self.assertEqual(da["frame_b"], 60)
        self.assertAlmostEqual(da["delta_t_s"], 0.0, places=3)
        self.assertTrue(out_auto.is_file())

        out_exp = self.d / "pair_exp.png"
        res_e = _run_cli("--pair", str(clip_a), str(clip_b), "--action-frame-a", "15", "--out", str(out_exp))
        self.assertEqual(res_e.returncode, 0, res_e.stdout + res_e.stderr)
        de = json.loads(res_e.stdout)
        self.assertEqual(de["frame_a"], 15)
        self.assertEqual(de["frame_b"], 30)
        self.assertTrue(out_exp.is_file())

    def test_64cell_detects_pop_dead_stop_hard_start_and_stepping(self) -> None:
        mod = _load_mod()

        # 1-frame pop in a single cell.
        pop_seq = np.full((16, 8, 8), 30.0, dtype=np.float32)
        pop_seq[7, 3, 4] = 220.0
        d_pop = mod._detect_64cell_defects(pop_seq)
        self.assertEqual(len(d_pop["pops"]), 1)
        self.assertEqual(d_pop["pops"][0]["start_frame"], 7)
        self.assertEqual(d_pop["pops"][0]["length"], 1)

        # 2-frame pop across whole frame.
        pop2 = np.full((16, 8, 8), 40.0, dtype=np.float32)
        pop2[5:7] = 190.0
        d_pop2 = mod._detect_64cell_defects(pop2)
        self.assertEqual(len(d_pop2["pops"]), 1)
        self.assertEqual(d_pop2["pops"][0]["length"], 2)

        # Smooth motion then abrupt dead stop (and static hold then abrupt hard start).
        ramp = np.zeros((20, 8, 8), dtype=np.float32)
        val = 10.0
        for i in range(1, 20):
            if 4 <= i <= 9:
                val += 6.0  # hard start at frame 4, dead stop at frame 10
            ramp[i] = val
        d_hs = mod._detect_64cell_defects(ramp)
        self.assertTrue(any(x["frame"] == 4 for x in d_hs["hard_starts"]), d_hs)
        self.assertTrue(any(x["frame"] == 10 for x in d_hs["dead_stops"]), d_hs)

        # 10-frame quantized whole-px stepping (alternating hold/jump -> 9 zero-crossings).
        step_seq = np.zeros((16, 8, 8), dtype=np.float32)
        v = 20.0
        for i in range(1, 16):
            if i % 2 == 1:
                v += 5.0
            step_seq[i] = v
        d_step = mod._detect_64cell_defects(step_seq)
        self.assertGreaterEqual(len(d_step["stepping"]), 1, d_step)
        self.assertGreaterEqual(d_step["stepping"][0]["zero_crossings"], 8)

    def test_joins_cli_renders_strip_and_checks_carry_subject(self) -> None:
        # Smooth continuous gradient motion (no defects).
        n, h, w = 24, 120, 160
        frames = np.zeros((n, h, w, 3), dtype=np.uint8)
        for i in range(n):
            frames[i] = np.uint8((30 + i * 4) % 240)
        clip = self.d / "smooth.mkv"
        _write_raw_video(clip, frames, 30)

        joins_ok = self.d / "joins_ok.json"
        joins_ok.write_text(
            json.dumps(
                [
                    {
                        "at": 10,
                        "len": 4,
                        "kind": "match_cut",
                        "carry": {
                            "subject": "hero",
                            "before": {"x": 80, "y": 60, "h": 40, "scale": 1.0},
                            "after": {"x": 88, "y": 64, "h": 42, "scale": 1.05},
                        },
                    }
                ]
            ),
            encoding="utf-8",
        )
        strips_dir = self.d / "strips"
        res_ok = _run_cli("--joins", str(clip), "--joins-json", str(joins_ok), "--strips-dir", str(strips_dir))
        self.assertEqual(res_ok.returncode, 0, res_ok.stdout + res_ok.stderr)
        data_ok = json.loads(res_ok.stdout)
        self.assertTrue(data_ok["ok"])
        strip_path = Path(data_ok["joins"][0]["strip"]["out"])
        self.assertTrue(strip_path.is_file())
        with Image.open(strip_path) as im:
            self.assertEqual(im.size[0], w * 7)  # full-res -2..+4f strip

        # Failing carry: height < 1/6 and position/scale delta > 10%.
        joins_bad = self.d / "joins_bad.json"
        joins_bad.write_text(
            json.dumps(
                {
                    "joins": [
                        {
                            "at": 10,
                            "len": 4,
                            "kind": "match_cut",
                            "carry": {
                                "before": {"x": 20, "y": 20, "h": 12, "scale": 1.0},
                                "after": {"x": 80, "y": 70, "h": 12, "scale": 1.25},
                            },
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        res_bad = _run_cli("--joins", str(clip), "--joins-json", str(joins_bad), "--strips-dir", str(strips_dir))
        self.assertEqual(res_bad.returncode, 1, res_bad.stdout + res_bad.stderr)
        data_bad = json.loads(res_bad.stdout)
        self.assertFalse(data_bad["ok"])
        self.assertTrue(any("< 1/6" in f for f in data_bad["failures"]), data_bad["failures"])
        self.assertTrue(any("position delta" in f for f in data_bad["failures"]), data_bad["failures"])
        self.assertTrue(any("scale delta" in f for f in data_bad["failures"]), data_bad["failures"])


if __name__ == "__main__":
    unittest.main()
