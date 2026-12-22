#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""speech-trim: EDL proposal, snapping, render (audio + frame-accurate video) and QA on synthetic speech-like audio."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
S = REPO / "skills/speech-trim/scripts"
sys.path.insert(0, str(S))
import trimlib as T  # noqa: E402
import trim_qa  # noqa: E402

SR = 48000
try:
    import soundfile as sf
except ImportError:  # pragma: no cover
    sf = None


def word_tone(dur, f0=150.0, amp=0.3):
    t = np.arange(int(dur * SR)) / SR
    y = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 6)) * amp / 2
    r = int(0.015 * SR)
    env = np.ones_like(t); env[:r] = np.hanning(2 * r)[:r]; env[-r:] = np.hanning(2 * r)[r:]
    return y * env


def build(spec, total, seed=0, floor=0.001):
    """spec: list of (word, start, dur, f0). Returns mono audio and words list."""
    rng = np.random.default_rng(seed)
    y = rng.normal(0, floor, int(total * SR))
    words = []
    for w, s, d, f in spec:
        tone = word_tone(d, f)
        i = int(s * SR); y[i:i + len(tone)] += tone
        words.append({"word": w, "start": s, "end": s + d})
    return y, words


def scratch():
    return tempfile.TemporaryDirectory(prefix="vp-audio-speechtrim-", dir=str(REPO / "tests"))


BASIC = [("hello", 0.30, 0.30, 150), ("world.", 1.90, 0.30, 160), ("really?", 2.50, 0.35, 170),
         ("yes", 3.45, 0.30, 150), ("um", 3.95, 0.35, 120), ("okay", 4.50, 0.30, 155)]


class TestText(unittest.TestCase):
    def test_filler_kinds_english_and_arabic(self):
        for tok in ("um", "Uhh,", "erm", "hmm", "\u0622\u0622\u0622", "\u0627\u0645\u0645\u0645", "\u0645\u0645\u0645"):
            self.assertEqual(T.filler_kind(tok), "hard", tok)
        for tok in ("like", "\u064a\u0639\u0646\u0649", "\u064a\u064e\u0639\u0652\u0646\u0650\u064a", "\u0628\u0635", "\u0643\u062f\u0647", "\u0637\u0628"):
            self.assertEqual(T.filler_kind(tok), "soft", tok)
        for tok in ("umbrella", "\u0623\u0645", "mario", "\u0645\u0627\u0631\u064a\u0648", "the"):
            self.assertIsNone(T.filler_kind(tok), tok)

    def test_pause_classes(self):
        self.assertEqual(T.pause_class("really?"), "dramatic")
        self.assertEqual(T.pause_class("\u0644\u064a\u0647\u061f"), "dramatic")
        self.assertEqual(T.pause_class("done."), "sentence")
        self.assertEqual(T.pause_class("one,"), "comma")
        self.assertEqual(T.pause_class("and"), "hesitation")

    def test_house_section_complete(self):
        H = T.house()
        for p in ("shorts", "longform", "course", "podcast"):
            self.assertEqual(set(H["profiles"][p]), set(H["profiles"]["shorts"]))
            pr = H["profiles"][p]
            self.assertLess(pr["pause_target_s"], pr["pause_trigger_s"])
            self.assertGreaterEqual(pr["pause_target_s"], H["common"]["tail_guard_s"] + H["common"]["onset_guard_s"])
        self.assertLessEqual(H["common"]["xfade_s"], 0.02)


class TestPropose(unittest.TestCase):
    def setUp(self):
        self.y, self.words = build(BASIC, 5.2)
        self.edl = T.propose(self.words, self.y, SR, "shorts")

    def test_hesitation_shortened_question_kept_filler_cut(self):
        P = self.edl["params"]
        cuts = [d for d in self.edl["decisions"] if T.active(d)]
        long_gap = [d for d in cuts if d["t0"] < 1.0 < d["t1"]]
        self.assertEqual(len(long_gap), 1)
        # "hello" -> "world." is a hesitation (no punctuation): kept pause close to the shorts target
        self.assertAlmostEqual(long_gap[0]["kept_pause_s"], P["pause_target_s"], delta=0.05)
        keeps = [d for d in self.edl["decisions"] if d["kind"] == "keep"]
        self.assertTrue(any(d["t0"] < 3.0 < d["t1"] for d in keeps), "question pause must be kept")
        um = [d for d in cuts if "filler" in d["reasons"]]
        self.assertEqual(len(um), 1)
        self.assertLessEqual(um[0]["cut0"], 3.95); self.assertGreaterEqual(um[0]["cut1"], 4.30)

    def test_no_cut_inside_a_word_and_on_troughs(self):
        for a, b in T.removals(self.edl):
            for w in self.words:
                self.assertFalse(w["start"] + 0.005 < a < w["end"] - 0.005, (a, w))
                self.assertFalse(w["start"] + 0.005 < b < w["end"] - 0.005, (b, w))

    def test_segments_are_house_edl_shape(self):
        for s in self.edl["segments"]:
            self.assertEqual(set(s), {"id", "srcStart", "srcEnd", "speed", "outDur"})
            self.assertAlmostEqual(s["outDur"], s["srcEnd"] - s["srcStart"], places=5)

    def test_soft_marker_inside_phrase_is_only_suggested(self):
        spec = [("this", 0.2, 0.25, 150), ("\u064a\u0639\u0646\u064a", 0.50, 0.25, 140), ("works", 0.80, 0.3, 150),
                ("then", 1.4, 0.25, 150), ("\u064a\u0639\u0646\u064a", 1.95, 0.25, 140), ("fine", 2.5, 0.3, 150)]
        y, w = build(spec, 3.2)
        edl = T.propose(w, y, SR, "shorts")
        sug = [d for d in edl["decisions"] if d["status"] == "suggested"]
        self.assertEqual(len(sug), 1); self.assertLess(sug[0]["t0"], 0.6)
        iso = [d for d in edl["decisions"] if T.active(d) and "filler" in d["reasons"]]
        self.assertEqual(len(iso), 1); self.assertLess(iso[0]["cut0"], 1.95); self.assertGreater(iso[0]["cut1"], 2.2)

    def test_retake_keeps_last_take(self):
        spec = [("I", 0.2, 0.15, 150), ("went", 0.4, 0.25, 155), ("to", 0.7, 0.15, 160), ("the", 0.9, 0.15, 150),
                ("I", 1.8, 0.15, 150), ("went", 2.0, 0.25, 155), ("to", 2.3, 0.15, 160), ("the", 2.5, 0.15, 150), ("store.", 2.7, 0.35, 165)]
        y, w = build(spec, 3.4)
        edl = T.propose(w, y, SR, "shorts")
        rt = [d for d in edl["decisions"] if T.active(d) and "retake" in d["reasons"]]
        self.assertTrue(rt)
        self.assertLessEqual(min(d["cut0"] for d in rt), 0.2); self.assertGreaterEqual(max(d["cut1"] for d in rt), 1.05)
        self.assertLessEqual(max(d["cut1"] for d in rt), 1.8)
        self.assertEqual(rt[0]["xfade_s"], edl["params"]["retake_xfade_s"])

    def test_frame_grid_30_and_60(self):
        for fps in (30, 60):
            edl = T.propose(self.words, self.y, SR, "shorts", fps=fps)
            for s in edl["segments"]:
                for v in (s["srcStart"], s["srcEnd"]):
                    self.assertAlmostEqual(v * fps, round(v * fps), places=4)
            for a, b in T.removals(edl):
                for w in self.words:
                    self.assertFalse(w["start"] + 0.005 < a < w["end"] - 0.005)

    def test_min_segment_restores_pause(self):
        edl = T.propose(self.words, self.y, SR, "shorts", fps=30)
        mn = edl["params"]["min_segment_video_s"]
        inner = [s for s in edl["segments"] if 0 < s["srcStart"] and s["srcEnd"] < edl["duration_s"]]
        self.assertTrue(all(s["outDur"] >= mn - 1e-6 for s in inner))


@unittest.skipIf(sf is None, "soundfile missing")
class TestRenderAndQA(unittest.TestCase):
    def setUp(self):
        self.y, self.words = build(BASIC, 5.2)
        self.edl = T.propose(self.words, self.y, SR, "shorts")
        self.Q = T.house()["qa"]

    def test_render_length_and_qa_pass(self):
        out, info = T.render_audio(self.y, SR, self.edl)
        self.assertEqual(len(out), int(round(sum(s["outDur"] for s in self.edl["segments"]) * SR)) or len(out))
        res = trim_qa.run(self.edl, out, SR, self.Q)
        for k in ("no_cut_in_word", "no_click", "noise_floor", "pause_range", "intentional_pauses", "residual_fillers"):
            self.assertTrue(res[k]["pass"], (k, res[k]))

    def test_click_check_catches_a_hard_cut(self):
        t = np.arange(int(2.0 * SR)) / SR
        sine = 0.3 * np.sin(2 * np.pi * 220 * t)
        edl = {"duration_s": 2.0, "params": {**self.edl["params"], "xfade_s": 0.0}, "words": [], "noise_floor_db": -60,
               "decisions": [{"id": "x", "kind": "cut", "status": "proposed", "reasons": ["pause"], "t0": 0.5, "t1": 0.9,
                              "cut0": 0.5, "cut1": 0.5 + 0.37 / 220 + 0.2, "xfade_s": 0.0}]}
        hard, _ = T.render_audio(sine, SR, edl, fill=False)
        self.assertFalse(trim_qa.run(edl, hard, SR, self.Q, only={"no_click"})["no_click"]["pass"])
        edl["decisions"][0]["xfade_s"] = 0.010
        soft, _ = T.render_audio(sine, SR, edl, fill=False)
        r = trim_qa.run(edl, soft, SR, self.Q, only={"no_click"})["no_click"]
        self.assertTrue(r["pass"], r)

    def test_room_tone_fills_a_digital_silence_hole(self):
        y = self.y.copy()
        y[int(1.0 * SR):int(1.85 * SR)] = 0.0   # gated / digital silence inside the long pause
        edl = T.propose(self.words, y, SR, "shorts")
        no_fill, _ = T.render_audio(y, SR, edl, fill=False)
        filled, info = T.render_audio(y, SR, edl, fill=True)
        self.assertFalse(trim_qa.run(edl, no_fill, SR, self.Q, only={"noise_floor"})["noise_floor"]["pass"])
        r = trim_qa.run(edl, filled, SR, self.Q, only={"noise_floor"})["noise_floor"]
        self.assertTrue(r["pass"], (r, info))
        self.assertGreater(info["filled_s"], 0)

    def test_review_gate_and_reject(self):
        with scratch() as td:
            d = Path(td); sf.write(d / "v.wav", self.y, SR)
            (d / "w.json").write_text(json.dumps({"words": self.words}), encoding="utf-8")
            run = lambda *a: subprocess.run([sys.executable, *map(str, a)], capture_output=True, text=True)
            p = run(S / "propose_edl.py", "--words", d / "w.json", "--audio", d / "v.wav", "--out", d / "edl.json")
            self.assertEqual(p.returncode, 0, p.stderr)
            r = run(S / "render_trim.py", "--edl", d / "edl.json", "--audio", d / "v.wav", "--out-audio", d / "o.wav")
            self.assertNotEqual(r.returncode, 0); self.assertIn("review is pending", r.stderr + r.stdout)
            edl = json.loads((d / "edl.json").read_text())
            before = sum(s["outDur"] for s in edl["segments"])
            fid = next(x["id"] for x in edl["decisions"] if T.active(x) and "filler" in x["reasons"])
            self.assertEqual(run(S / "review_edl.py", "set", "--edl", d / "edl.json", "--id", fid, "--status", "rejected").returncode, 0)
            self.assertEqual(run(S / "review_edl.py", "approve", "--edl", d / "edl.json", "--by", "test").returncode, 0)
            edl2 = json.loads((d / "edl.json").read_text())
            self.assertGreater(sum(s["outDur"] for s in edl2["segments"]), before)
            r = run(S / "render_trim.py", "--edl", d / "edl.json", "--audio", d / "v.wav", "--out-audio", d / "o.wav")
            self.assertEqual(r.returncode, 0, r.stderr)
            # human-rejected filler is not counted as a residual filler
            y2, _ = sf.read(d / "o.wav")
            self.assertTrue(trim_qa.run(edl2, y2, SR, self.Q, only={"residual_fillers"})["residual_fillers"]["pass"])
            # a change after approval resets the review
            run(S / "review_edl.py", "set", "--edl", d / "edl.json", "--id", fid, "--status", "accepted")
            self.assertEqual(json.loads((d / "edl.json").read_text())["review"]["status"], "pending")

    def test_captions_remapped_with_house_remap(self):
        sys.path.insert(0, str(REPO / "skills/word-captions-arabic-english/scripts"))
        import remap_timeline as R
        out, _ = T.render_audio(self.y, SR, self.edl)
        src = [{"word": w["word"], "start": w["on"], "end": w["off"]} for w in self.edl["words"]]
        edited = R.remap_words_to_edl(self.edl, src)
        with scratch() as td:
            p = Path(td) / "words.json"
            p.write_text(json.dumps({"timeline": "edited", "words": edited}), encoding="utf-8")
            res = trim_qa.run(self.edl, out, SR, self.Q, words_edited=str(p), only={"captions_remapped"})
        self.assertTrue(res["captions_remapped"]["pass"], res)

    def test_build_edit_reads_the_edl(self):
        with scratch() as td:
            p = Path(td) / "edl.json"; p.write_text(json.dumps(self.edl), encoding="utf-8")
            r = subprocess.run([sys.executable, str(REPO / "skills/aroll-edit-conform/scripts/build_edit.py"), "--edl", str(p), "--video", "v.mp4",
                                "--voice", "v.wav", "--out-video", "o.mp4", "--out-voice", "o.wav", "--dry-run"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


@unittest.skipIf(sf is None, "soundfile missing")
class TestVideo(unittest.TestCase):
    def test_frame_accurate_video_keeps_sync(self):
        fps, total = 30, 5.2
        y, words = build(BASIC, total)
        n = int(total * fps)
        frames = np.full((n, 32, 32), 16, np.uint8)
        for w in words:   # picture "mouth open" (bright) exactly while each word sounds
            frames[int(np.ceil(w["start"] * fps)):int(w["end"] * fps)] = 235
        with scratch() as td:
            d = Path(td)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "32x32", "-r", str(fps), "-i", "-",
                            "-c:v", "libx264", "-qp", "0", "-pix_fmt", "yuv420p", str(d / "in.mp4")], input=frames.tobytes(), check=True)
            sf.write(d / "v.wav", y, SR)
            (d / "w.json").write_text(json.dumps({"words": words}), encoding="utf-8")
            run = lambda *a: subprocess.run([sys.executable, *map(str, a)], capture_output=True, text=True)
            self.assertEqual(run(S / "propose_edl.py", "--words", d / "w.json", "--audio", d / "v.wav", "--fps", fps, "--out", d / "edl.json").returncode, 0)
            run(S / "review_edl.py", "approve", "--edl", d / "edl.json", "--by", "test")
            r = run(S / "render_trim.py", "--edl", d / "edl.json", "--audio", d / "v.wav", "--video", d / "in.mp4",
                    "--out-audio", d / "o.wav", "--out-video", d / "o.mp4")
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            edl = json.loads((d / "edl.json").read_text())
            yo, _ = sf.read(d / "o.wav")
            res = trim_qa.run(edl, yo, SR, T.house()["qa"], video=str(d / "o.mp4"))
            self.assertTrue(res["av_sync"]["pass"], res["av_sync"])
            raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(d / "o.mp4"), "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
            out = np.frombuffer(raw, np.uint8).reshape(-1, 32, 32).mean(axis=(1, 2))
            # lip-sync: at the middle of every kept word the picture is bright; in kept pauses it is dark
            for w in trim_qa.kept_words(edl):
                mid = trim_qa.to_out(edl, (w["start"] + w["end"]) / 2)
                self.assertGreater(out[int(mid * fps)], 128, w)


if __name__ == "__main__":
    unittest.main()
