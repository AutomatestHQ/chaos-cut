#!/usr/bin/env python3
"""Regression tests for subtitle synchronization and studio voice chain optimizations."""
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

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec is not None and spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


class TestSubtitlesAndVoiceOpt(unittest.TestCase):
    def test_caption_sync_fix_preserve_canonical_envelope_and_no_zero_dur(self) -> None:
        cs = _load("caption_sync_opt", "skills/word-captions-arabic-english/scripts/caption_sync.py")
        canon = {
            "schemaVersion": "1.1",
            "timeline": "source",
            "language": "ar",
            "words": [
                {"word": "أهلا", "start": 0.10, "end": 0.45, "lang": "ar", "prob": 0.95},
                {"word": "Bloodborne", "start": 1.40, "end": 1.85, "lang": "en", "key": "hot", "src": "glossary", "timing_src": "ctc"},
                {"word": "لعبة", "start": 1.86, "end": 2.20, "lang": "ar", "prob": 0.92},
            ],
        }
        fixed = cs.fix_preserve(canon, [(1, 1.10)], 0.02)
        self.assertIsInstance(fixed, dict)
        self.assertEqual(fixed["schemaVersion"], "1.1")
        self.assertEqual(fixed["timeline"], "source")
        w1 = fixed["words"][1]
        self.assertEqual(w1["word"], "Bloodborne")
        self.assertEqual(w1["start"], 1.08)
        self.assertEqual(w1["end"], 1.85)
        self.assertEqual(w1["lang"], "en")
        self.assertEqual(w1["key"], "hot")
        self.assertEqual(w1["src"], "glossary")
        self.assertEqual(w1["timing_src"], "ctc")
        for key in ("w", "s", "e"):
            self.assertNotIn(key, w1)
        # Collision push-forward and pull-back cases must NEVER collapse any word to zero duration
        colliding = {
            "words": [
                {"word": "أول", "start": 0.90, "end": 1.00},
                {"word": "ثاني", "start": 1.02, "end": 1.05},
                {"word": "ثالث", "start": 1.06, "end": 1.30},
            ]
        }
        pushed = cs.fix_preserve(colliding, [(1, 1.20), (0, 0.80)], 0.02)
        for idx, item in enumerate(pushed["words"]):
            self.assertLess(item["start"], item["end"], f"word {idx} collapsed: {item}")
            if idx > 0:
                self.assertLessEqual(pushed["words"][idx - 1]["end"], item["start"])

    def test_caption_sync_fix_preserve_legacy_list_and_pause_dedup(self) -> None:
        cs = _load("caption_sync_leg", "skills/word-captions-arabic-english/scripts/caption_sync.py")
        legacy = [
            {"w": "hello", "s": 0.10, "e": 0.40, "lang": "en"},
            {"w": "world", "s": 1.30, "e": 1.60, "lang": "en", "key": "good"},
        ]
        fixed = cs.fix_preserve(legacy, [(1, 1.00)], 0.02)
        self.assertIsInstance(fixed, list)
        self.assertEqual(fixed[1]["s"], 0.98)
        self.assertEqual(fixed[1]["key"], "good")
        self.assertNotIn("start", fixed[1])
        # Consecutive silences before same word collapse to latest silence end
        pairs = cs.pause_initial(legacy, [(0.45, 0.70), (0.75, 1.05)])
        self.assertEqual(pairs, [(1, 1.05)])
        self.assertEqual(cs.silences(np.zeros(0, dtype=np.float32), 48000, 0.45), [])

    def test_ctc_align_fill_gaps_anchors_code_switched_and_tight_gaps(self) -> None:
        ctc = _load("ctc_align_opt", "skills/word-captions-arabic-english/scripts/ctc_align.py")
        spans = [(0.10, 0.40), None, (2.20, 2.50)]
        fb = [(0.10, 0.40), (1.60, 2.05), (2.20, 2.50)]
        anchored = ctc.fill_gaps(spans, fallback_spans=fb)
        self.assertEqual(anchored[1], (1.60, 2.05))

        even = ctc.fill_gaps(spans)
        self.assertEqual(even[1], (0.40, 2.20))

        fb_oob = [(0.10, 0.40), (0.20, 2.40), (2.20, 2.50)]
        clamped = ctc.fill_gaps(spans, fallback_spans=fb_oob)
        self.assertGreaterEqual(clamped[1][0], 0.40)
        self.assertLessEqual(clamped[1][1], 2.20)
        self.assertLess(clamped[1][0], clamped[1][1])

        # Tight gap < floor must stay inside [lo, hi] instead of overlapping next neighbor
        tight_sp = [(0.98, 1.00), None, (1.02, 1.20)]
        tight_fb = [(0.98, 1.00), (1.00, 1.02), (1.02, 1.20)]
        tight = ctc.fill_gaps(tight_sp, fallback_spans=tight_fb)
        self.assertGreaterEqual(tight[1][0], 1.00)
        self.assertLessEqual(tight[1][1], 1.02)
        self.assertLess(tight[1][0], tight[1][1])

        # Booleans rejected by _valid_span
        self.assertFalse(ctc._valid_span((False, True)))

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_voice_chain_sh_runs_cleanly_on_non48k_stereo_and_wet_dry_zero(self) -> None:
        vc = REPO_ROOT / "skills/voice-cleanup-loudness/scripts/voice_chain.sh"
        res = subprocess.run(["bash", "-n", str(vc)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        code_lines = [ln for ln in vc.read_text(encoding="utf-8").splitlines() if not ln.strip().startswith("#")]
        active = "\n".join(code_lines)
        self.assertNotIn("afftdn", active)
        self.assertNotIn("loudnorm", active)
        self.assertIn("alimiter", active)

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            raw = d / "raw_44k.wav"
            out = d / "clean.wav"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=220:d=1.2,volume=0.2",
                 "-ar", "44100", "-ac", "2", str(raw)],
                check=True,
            )
            env = {**os.environ, "DFN": "0", "POLISH": "1", "WET_DRY": "0.0"}
            run = subprocess.run(["bash", str(vc), str(raw), str(out), "0"], env=env, capture_output=True, text=True)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertTrue(out.is_file() and out.stat().st_size > 1000)

    def test_onset_snap_cli_window_and_key_preservation(self) -> None:
        onset_py = REPO_ROOT / "skills/word-captions-arabic-english/scripts/onset_snap.py"
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            sr = 48000
            t = np.linspace(0, 1.0, sr, endpoint=False)
            y = np.full(sr, 1e-4, dtype=np.float32)
            # Preceding peak within 60ms lookback (0.20-0.25s) -> local dip (0.25-0.30s) -> steep onset at 0.300s
            y[int(0.20 * sr):int(0.25 * sr)] = (0.15 * np.sin(2 * np.pi * 240 * t[:int(0.05 * sr)])).astype(np.float32)
            y[int(0.30 * sr):int(0.60 * sr)] = (0.4 * np.sin(2 * np.pi * 300 * t[:int(0.30 * sr)])).astype(np.float32)
            wav = d / "v.wav"
            words_in = d / "in.json"
            words_out = d / "out.json"
            rep = d / "rep.json"
            import soundfile as sf
            sf.write(str(wav), y, sr, subtype="PCM_16")
            words_in.write_text(json.dumps({
                "words": [{"word": "اختبار", "start": 0.34, "end": 0.58, "lang": "ar", "key": "hot"}]
            }, ensure_ascii=False), encoding="utf-8")
            run = subprocess.run(
                [sys.executable, str(onset_py), "--audio", str(wav), "--words", str(words_in),
                 "--out", str(words_out), "--report", str(rep), "--window", "0.06"],
                capture_output=True, text=True,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            res = json.loads(words_out.read_text(encoding="utf-8"))["words"][0]
            self.assertEqual(res["key"], "hot")
            self.assertEqual(res["lang"], "ar")
            self.assertLess(abs(res["start"] - 0.30), 0.03)


    def test_ctc_word_scores_and_words_schema_propagation(self) -> None:
        from types import SimpleNamespace

        ctc = _load("ctc_align_sc", "skills/word-captions-arabic-english/scripts/ctc_align.py")
        ws = _load("words_schema_sc", "skills/transcription/scripts/words_schema.py")

        merged = [
            SimpleNamespace(score=0.90),
            SimpleNamespace(score=0.70),
            SimpleNamespace(score=0.50),
            SimpleNamespace(score=0.30),
        ]
        scores = ctc.word_scores_from_merged(merged, [(0, 2), None, (2, 4)])
        self.assertEqual(scores, [0.8, None, 0.4])

        words = [
            {"word": "أهلا", "start": 0.1, "end": 0.4, "prob": 0.95},
            {"word": "Bloodborne", "start": 0.5, "end": 0.9, "prob": 0.91},
        ]
        timed = [
            {"w": "أهلا", "s": 0.12, "e": 0.38, "src": "ctc", "ctc_score": 0.81234},
            {"w": "Bloodborne", "s": 0.50, "e": 0.90, "src": "ctc"},
        ]
        merged_words = ws.apply_times(words, timed)
        self.assertEqual(merged_words[0]["ctc_score"], 0.8123)
        self.assertNotIn("ctc_score", merged_words[1])
        self.assertEqual(ws.missing_fields(merged_words), [])
        bad = [{"word": "x", "start": 0.0, "end": 0.2, "ctc_score": float("nan")}]
        self.assertEqual(ws.missing_fields(bad), [(0, "ctc_score")])

    def test_normalize_words_prioritizes_low_confidence_and_adlibs(self) -> None:
        nw = _load("normalize_words_prio", "skills/transcription/scripts/normalize_words.py")
        raw = [
            {"word": "يا", "start": 0.10, "end": 0.25, "prob": 0.95, "ctc_score": 0.92},
            {"word": "جماعة", "start": 0.26, "end": 0.50, "prob": 0.90, "ctc_score": 0.88},
            {"word": "كلمة", "start": 0.60, "end": 0.90, "prob": 0.85, "ctc_score": 0.42},
            {"word": "تانية", "start": 1.00, "end": 1.30, "prob": 0.92, "ctc_score": 0.89},
        ]
        script = ["يا", "أصحابي", "تانية"]
        _words, devs = nw.normalise(raw, script)
        # Expect chronological list with min_confidence and review_priority metadata
        self.assertGreaterEqual(len(devs), 1)
        for d in devs:
            self.assertIn("min_confidence", d)
            self.assertIn("review_priority", d)
        # Build explicit priority test across high-conf replace, low-conf replace, and extra_spoken ad-lib
        sample = [
            {"id": "d_hi_rep", "kind": "replace", "t0": 0.2, "decided": False, "min_confidence": 0.88, "review_priority": "normal"},
            {"id": "d_adlib", "kind": "extra_spoken", "t0": 0.5, "decided": False, "min_confidence": 0.90, "review_priority": "high"},
            {"id": "d_low_rep", "kind": "replace", "t0": 0.9, "decided": False, "min_confidence": 0.35, "review_priority": "high"},
            {"id": "d_done", "kind": "replace", "t0": 0.1, "decided": True, "min_confidence": 0.20, "review_priority": "resolved"},
        ]
        ordered = [d["id"] for d in nw.prioritize_deviations(sample)]
        self.assertEqual(ordered, ["d_low_rep", "d_adlib", "d_hi_rep"])

    def test_broll_find_clean_vertical_crop_searches_offsets(self) -> None:
        from PIL import Image

        bf = _load("broll_frame_check_opt", "shared/scripts/broll_fetch/broll_frame_check.py")
        with tempfile.TemporaryDirectory() as td:
            img_path = Path(td) / "hud_left.png"
            # 640x360 landscape frame: crisp bright horizontal HUD bar on left half bottom band, clean right half
            arr = np.full((360, 640, 3), 24, dtype=np.uint8)
            arr[300:312, 0:300, :] = 240
            arr[322:334, 0:300, :] = 240
            Image.fromarray(arr).save(img_path)

            left_res = bf.check_vertical_crop_hud(img_path, broll_pos="20% 35%")
            self.assertFalse(left_res["ok"])

            # House default broll.allow_cropping=false fails closed.
            blocked = bf.find_clean_vertical_crop(img_path)
            self.assertFalse(blocked["ok"], blocked)
            self.assertIn("cropped_or_nonstandard_aspect", blocked.get("codes", []))

            # Opt-in house override verifies offset search avoids the left HUD bar.
            orig_defaults = bf._broll_defaults
            bf._broll_defaults = lambda: {**orig_defaults(), "allow_cropping": True}
            try:
                found = bf.find_clean_vertical_crop(img_path)
            finally:
                bf._broll_defaults = orig_defaults
            self.assertTrue(found["ok"], found)
            self.assertEqual(found["axis"], "x")
            self.assertEqual(len(found["candidates"]), 5)
            # Winning offset must avoid the left HUD bar (x >= 65%)
            best_px = int(found["best_broll_pos"].split()[0].rstrip("%"))
            self.assertGreaterEqual(best_px, 65)

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_alpha_compositor_streams_without_full_clip_ram_cache(self) -> None:
        ac = _load("alpha_compositor_stream", "skills/remotion-vertical-short/scripts/alpha_compositor.py")
        with tempfile.TemporaryDirectory() as td:
            pub = Path(td) / "public"
            pub.mkdir()
            src_vid = pub / "matte.mp4"
            out_vid = Path(td) / "out_alpha.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "color=c=white:s=160x284:r=10:d=0.6",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(src_vid),
                ],
                check=True,
            )
            # Fail if legacy full-RAM loader is called during streaming synthesis
            orig_loader = ac._read_video_gray_frames
            ac._read_video_gray_frames = lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("should stream, not preload"))
            try:
                tl = {
                    "W": 160,
                    "H": 284,
                    "fps": 10,
                    "total_frames": 10,
                    "split_panel": {"bottom": 142},
                    "shots": [
                        {
                            "global_from_frame": 0,
                            "global_to_frame": 10,
                            "alpha": "matte.mp4",
                            "trim_before_frame": 2,
                            "layout": "full",
                            "zoom": [1.0, 1.05],
                            "zoom_ramp_frames": 10,
                        }
                    ],
                }
                rep = ac.synthesize_alpha_video(tl, pub, out_vid)
                self.assertTrue(rep["ok"])
                self.assertTrue(out_vid.is_file() and out_vid.stat().st_size > 200)
            finally:
                ac._read_video_gray_frames = orig_loader

if __name__ == "__main__":
    unittest.main()
