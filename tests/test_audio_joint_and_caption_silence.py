#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for Issue #202: conform joint room-tone levelling, opt-in pause-hole refill (#144 hold), and caption silence/duration gate."""
from __future__ import annotations

import ast
import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[1]
AROLL_BUILD = REPO / "skills/aroll-edit-conform/scripts/build_edit.py"
TRIM_SCRIPTS = REPO / "skills/speech-trim/scripts"
CAP_CHECK = REPO / "skills/word-captions-arabic-english/scripts/check_word_timings.py"

sys.path.insert(0, str(TRIM_SCRIPTS))
import trimlib as T  # noqa: E402
import trim_qa  # noqa: E402

SR = 48000
HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
try:
    import soundfile as sf
except ImportError:  # pragma: no cover
    sf = None


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _tone(dur: float, f0: float = 180.0, amp: float = 0.25) -> np.ndarray:
    t = np.arange(int(round(dur * SR))) / SR
    y = sum(np.sin(2.0 * np.pi * f0 * k * t) / k for k in range(1, 5)) * amp * 0.5
    r = min(len(y) // 4, int(0.015 * SR))
    if r > 0:
        env = np.ones_like(t)
        env[:r] = np.hanning(2 * r)[:r]
        env[-r:] = np.hanning(2 * r)[r:]
        y = y * env
    return y


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_joint_fixture(seed: int = 11, jump_db: float = 14.44) -> tuple[np.ndarray, dict]:
    """Two-segment conform source where pause room tone jumps by `jump_db` across the cut joint."""
    rng = np.random.default_rng(seed)
    total_s = 3.0
    n = int(round(total_s * SR))
    quiet_amp = 10.0 ** (-50.0 / 20.0)
    loud_amp = 10.0 ** ((-50.0 + jump_db) / 20.0)
    y = rng.normal(0.0, quiet_amp, n)
    # Segment 0 keeps [0.0, 1.0] (quiet -50 dBFS pause tail at 0.7..1.0); cut [1.0, 1.8];
    # Segment 1 keeps [1.8, 3.0] (louder -35.56 dBFS pause head at 1.8..2.2).
    y[int(1.8 * SR):int(2.2 * SR)] = rng.normal(0.0, loud_amp, int(0.4 * SR))
    t1 = _tone(0.35, 160.0)
    i1 = int(round(0.2 * SR))
    y[i1:i1 + len(t1)] += t1
    t2 = _tone(0.35, 175.0)
    i2 = int(round(2.3 * SR))
    y[i2:i2 + len(t2)] += t2
    edl = {
        "schema": T.SCHEMA,
        "profile": "shorts",
        "fps": 30,
        "sample_rate": SR,
        "duration_s": total_s,
        "noise_floor_db": -50.0,
        "params": {**T.house()["common"], **T.house()["profiles"]["shorts"]},
        "words": [
            {"word": "hello", "start": 0.2, "end": 0.55, "on": 0.2, "off": 0.55},
            {"word": "world", "start": 2.3, "end": 2.65, "on": 2.3, "off": 2.65},
        ],
        "decisions": [
            {
                "id": "cut1",
                "kind": "cut",
                "reasons": ["pause"],
                "class": "hesitation",
                "t0": 0.55,
                "t1": 2.3,
                "cut0": 1.0,
                "cut1": 1.8,
                "removed_s": 0.8,
                "kept_pause_s": 0.95,
                "status": "proposed",
                "detail": "test pause jump",
                "text": "pause",
                "xfade_s": 0.01,
            }
        ],
        "segments": [
            {"id": "S000", "srcStart": 0.0, "srcEnd": 1.0, "speed": 1.0, "outDur": 1.0},
            {"id": "S001", "srcStart": 1.8, "srcEnd": 3.0, "speed": 1.0, "outDur": 1.2},
        ],
    }
    return y.astype(np.float32), edl


def _make_hole_fixture(seed: int = 19) -> tuple[np.ndarray, dict, tuple[float, float]]:
    """Speech fixture with a gated digital-silence hole inside a long pause."""
    rng = np.random.default_rng(seed)
    total_s = 3.2
    floor_amp = 0.002  # ~ -54 dBFS
    y = rng.normal(0.0, floor_amp, int(round(total_s * SR)))
    words = [
        {"word": "alpha", "start": 0.2, "end": 0.55},
        {"word": "beta", "start": 2.0, "end": 2.4},
    ]
    for w in words:
        t = _tone(w["end"] - w["start"], 155.0)
        i = int(round(w["start"] * SR))
        y[i:i + len(t)] += t
    hole_span = (1.0, 1.55)
    y[int(round(hole_span[0] * SR)):int(round(hole_span[1] * SR))] = 0.0
    edl = T.propose(words, y, SR, "shorts")
    # Keep the hole inside an uncut pause so render_trim preserves it unless opted in.
    edl["decisions"] = []
    edl["segments"] = [{"id": "S000", "srcStart": 0.0, "srcEnd": total_s, "speed": 1.0, "outDur": total_s}]
    edl["review"] = {"required": True, "status": "approved", "reviewed_by": "test", "reviewed_at": "2026-12-20T00:00:00Z", "approved_hash": T.decisions_hash(edl)}
    return y.astype(np.float32), edl, hole_span


@unittest.skipIf(sf is None, "soundfile missing")
class TestConformJointLevelling(unittest.TestCase):
    def test_level_conform_joints_reduces_14db_jump_under_3db(self) -> None:
        build_edit = _load_mod("build_edit", AROLL_BUILD)
        y_src, edl = _make_joint_fixture(jump_db=14.44)
        # Concatenate raw without levelling to verify starting jump > 14 dB.
        raw_cat = np.concatenate([y_src[:SR], y_src[int(1.8 * SR):]])
        Q = T.house()["qa"]
        before = trim_qa.run(edl, raw_cat, SR, Q, only={"noise_floor"})["noise_floor"]
        self.assertFalse(before["pass"], before)
        self.assertGreater(before["worst_jump_db"], 13.0)

        leveled, info = build_edit.level_conform_joints(
            raw_cat,
            SR,
            [1.0],
            [(0.0, 1.0), (1.0, 2.2)],
            src_floor_db=edl["noise_floor_db"],
        )
        self.assertEqual(len(leveled), len(raw_cat))
        self.assertEqual(info["leveled"], 1)
        self.assertLessEqual(info["worst_after_db"], Q["floor_jump_db_max"])
        after = trim_qa.run(edl, leveled, SR, Q, only={"noise_floor"})["noise_floor"]
        self.assertTrue(after["pass"], after)
        # Speech samples far from the joint stay completely untouched.
        np.testing.assert_allclose(leveled[int(0.2 * SR):int(0.55 * SR)], raw_cat[int(0.2 * SR):int(0.55 * SR)], atol=1e-7)

    @unittest.skipUnless(HAVE_FF, "ffmpeg and ffprobe required")
    def test_build_edit_cli_levels_by_default_and_no_level_flag_opts_out(self) -> None:
        y_src, edl = _make_joint_fixture(jump_db=14.44)
        Q = T.house()["qa"]
        with tempfile.TemporaryDirectory(prefix="cc-ws9-joint-") as td:
            d = Path(td)
            vid = d / "in.mp4"
            wav = d / "in.wav"
            edl_p = d / "edl.json"
            sf.write(wav, y_src, SR, subtype="PCM_16")
            edl_p.write_text(json.dumps(edl), encoding="utf-8")
            subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "1",
                    "-f", "lavfi", "-i", "color=c=black:s=64x64:r=30:d=3.0",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(vid),
                ],
                check=True,
                timeout=30,
            )
            out_v1, out_a1 = d / "o1.mp4", d / "o1.wav"
            r1 = subprocess.run(
                [sys.executable, str(AROLL_BUILD), "--edl", str(edl_p), "--video", str(vid), "--voice", str(wav),
                 "--size", "64x64", "--out-video", str(out_v1), "--out-voice", str(out_a1)],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
            y1, sr1 = sf.read(out_a1, always_2d=False)
            qa1 = trim_qa.run(edl, y1, sr1, Q, only={"noise_floor", "no_click"})
            self.assertTrue(qa1["noise_floor"]["pass"], qa1)
            self.assertTrue(qa1["no_click"]["pass"], qa1)

            out_v2, out_a2 = d / "o2.mp4", d / "o2.wav"
            r2 = subprocess.run(
                [sys.executable, str(AROLL_BUILD), "--edl", str(edl_p), "--video", str(vid), "--voice", str(wav),
                 "--size", "64x64", "--out-video", str(out_v2), "--out-voice", str(out_a2), "--no-level-joints"],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
            y2, sr2 = sf.read(out_a2, always_2d=False)
            qa2 = trim_qa.run(edl, y2, sr2, Q, only={"noise_floor"})
            self.assertFalse(qa2["noise_floor"]["pass"], qa2)
            self.assertGreater(qa2["noise_floor"]["worst_jump_db"], 13.0)

    def test_build_edit_ffmpeg_guards_and_timeouts(self) -> None:
        src = AROLL_BUILD.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(AROLL_BUILD))
        self.assertNotIn("\u2014", src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "run":
                kw = {k.arg for k in node.keywords}
                self.assertIn("timeout", kw, f"subprocess.run missing timeout at line {node.lineno}")
        with tempfile.TemporaryDirectory(prefix="cc-ws9-dry-") as td:
            p = Path(td) / "edl.json"
            p.write_text(json.dumps({"segments": [{"id": "A", "srcStart": 0, "srcEnd": 1, "speed": 1, "outDur": 1}]}), encoding="utf-8")
            r = subprocess.run(
                [sys.executable, str(AROLL_BUILD), "--edl", str(p), "--video", "v.mp4", "--voice", "v.wav",
                 "--out-video", "o.mp4", "--out-voice", "o.wav", "--dry-run"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            lines = [ln for ln in r.stdout.splitlines() if "ffmpeg" in ln]
            self.assertEqual(len(lines), 2)
            for ln in lines:
                toks = ast.literal_eval("[" + ln.replace("' '", "', '") + "]")
                self.assertIn("nice", toks)
                self.assertIn("-nostdin", toks)
                self.assertLess(toks.index("-nostdin"), toks.index("-i"))
                t_sum = sum(int(toks[i + 1]) for i, t in enumerate(toks) if t in ("-threads", "-filter_threads", "-filter_complex_threads"))
                self.assertLessEqual(t_sum, 7, toks)


@unittest.skipIf(sf is None, "soundfile missing")
class TestPauseHoleDetectionAndOptInRefill(unittest.TestCase):
    def test_detect_reports_exact_hole_spans_and_refill_is_opt_in(self) -> None:
        y, edl, (h0, h1) = _make_hole_fixture()
        Q = T.house()["qa"]
        with tempfile.TemporaryDirectory(prefix="cc-ws9-hole-") as td:
            d = Path(td)
            in_wav = d / "denoised.wav"
            edl_p = d / "edl.json"
            out_default = d / "trim_default.wav"
            out_optin = d / "trim_optin.wav"
            out_direct = d / "direct_refill.wav"
            sf.write(in_wav, y, SR, subtype="PCM_24")
            edl_p.write_text(json.dumps(edl), encoding="utf-8")
            in_hash = _sha256(in_wav)

            # Standalone detector is report-only by default and exits 1 with --fail-on-holes.
            rep_cmd = subprocess.run(
                [sys.executable, str(TRIM_SCRIPTS / "detect_pause_holes.py"), "--audio", str(in_wav),
                 "--edl", str(edl_p), "--fail-on-holes"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(rep_cmd.returncode, 1, rep_cmd.stderr)
            rep = json.loads(rep_cmd.stdout)
            self.assertFalse(rep["refilled"])
            self.assertGreater(rep["holes_s"], 0.45)
            self.assertGreater(rep["worst_jump_db"], 40.0)
            self.assertEqual(len(rep["holes"]), 1)
            self.assertAlmostEqual(rep["holes"][0]["t0"], h0, delta=0.025)
            self.assertAlmostEqual(rep["holes"][0]["t1"], h1, delta=0.025)
            self.assertEqual(_sha256(in_wav), in_hash)

            # Standalone opt-in refill writes new file and clears holes without touching input.
            ref_cmd = subprocess.run(
                [sys.executable, str(TRIM_SCRIPTS / "detect_pause_holes.py"), "--audio", str(in_wav),
                 "--edl", str(edl_p), "--refill-pause-holes", "--out-audio", str(out_direct)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(ref_cmd.returncode, 0, ref_cmd.stderr)
            ref_rep = json.loads(ref_cmd.stdout)
            self.assertTrue(ref_rep["refilled"])
            self.assertEqual(ref_rep["holes_s"], 0.0)
            self.assertGreater(ref_rep["filled_s"], 0.45)
            self.assertEqual(_sha256(in_wav), in_hash)

            # render_trim.py default MUST NOT refill (#144 hold): hole stays untouched and reported.
            r_def = subprocess.run(
                [sys.executable, str(TRIM_SCRIPTS / "render_trim.py"), "--edl", str(edl_p),
                 "--audio", str(in_wav), "--out-audio", str(out_default)],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r_def.returncode, 0, r_def.stderr)
            log_def = json.loads(r_def.stdout)
            self.assertFalse(log_def["refilled"])
            self.assertEqual(log_def["filled_s"], 0.0)
            self.assertGreater(log_def["pause_holes"]["holes_s"], 0.45)
            y_def, sr_def = sf.read(out_default, always_2d=False)
            np.testing.assert_allclose(y_def[int(1.1 * sr_def):int(1.4 * sr_def)], 0.0, atol=1e-6)
            qa_def = trim_qa.run(edl, y_def, sr_def, Q, only={"noise_floor"})["noise_floor"]
            self.assertFalse(qa_def["pass"])
            self.assertEqual(len(qa_def["holes"]), 1)
            self.assertGreater(qa_def["worst_hole_jump_db"], 40.0)

            # render_trim.py --refill-pause-holes opts in and clears the pause hole.
            r_opt = subprocess.run(
                [sys.executable, str(TRIM_SCRIPTS / "render_trim.py"), "--edl", str(edl_p),
                 "--audio", str(in_wav), "--out-audio", str(out_optin), "--refill-pause-holes"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(r_opt.returncode, 0, r_opt.stderr)
            log_opt = json.loads(r_opt.stdout)
            self.assertTrue(log_opt["refilled"])
            self.assertGreater(log_opt["filled_s"], 0.45)
            self.assertEqual(log_opt["pause_holes"]["holes_s"], 0.0)
            y_opt, sr_opt = sf.read(out_optin, always_2d=False)
            qa_opt = trim_qa.run(edl, y_opt, sr_opt, Q, only={"noise_floor"})["noise_floor"]
            self.assertTrue(qa_opt["pass"], qa_opt)


@unittest.skipIf(sf is None, "soundfile missing")
class TestCaptionSilenceAndDurationCheck(unittest.TestCase):
    def test_flags_silent_word_and_40ms_token_while_220ms_voiced_pass(self) -> None:
        mod = _load_mod("check_word_timings", CAP_CHECK)
        rng = np.random.default_rng(5)
        y = rng.normal(0.0, 0.001, int(3.0 * SR))  # -60 dBFS floor
        t1, t2, t3 = _tone(0.22, 160.0), _tone(0.22, 170.0), _tone(0.08, 165.0)
        y[int(round(0.2 * SR)):int(round(0.2 * SR)) + len(t1)] += t1
        y[int(round(1.2 * SR)):int(round(1.2 * SR)) + len(t2)] += t2
        y[int(round(2.1 * SR)):int(round(2.1 * SR)) + len(t3)] += t3
        # Word "ghost" sits in silence [0.60, 0.85]; "tiny" is 40 ms voiced [1.20, 1.24]; "ok_edge" is 80 ms.
        words = {
            "words": [
                {"word": "hello", "start": 0.20, "end": 0.42},
                {"word": "ghost", "start": 0.60, "end": 0.85},
                {"word": "tiny", "start": 1.20, "end": 1.24},
                {"word": "world", "start": 1.24, "end": 1.42},
                {"word": "ok_edge", "start": 2.10, "end": 2.18},
            ]
        }
        rep = mod.check_word_timings(words, y, SR)
        self.assertFalse(rep["ok"])
        self.assertTrue(rep["audio_checked"])
        self.assertEqual([w["word"] for w in rep["silent_words"]], ["ghost"])
        self.assertEqual([w["word"] for w in rep["short_words"]], ["tiny"])

        good_words = {"words": [
            {"word": "hello", "start": 0.20, "end": 0.42},
            {"word": "world", "start": 1.20, "end": 1.42},
        ]}
        good_rep = mod.check_word_timings(good_words, y, SR)
        self.assertTrue(good_rep["ok"], good_rep)

        with tempfile.TemporaryDirectory(prefix="cc-ws9-cap-") as td:
            d = Path(td)
            wp, bp, ap = d / "bad.json", d / "good.json", d / "v.wav"
            wp.write_text(json.dumps(words), encoding="utf-8")
            bp.write_text(json.dumps(good_words), encoding="utf-8")
            sf.write(ap, y, SR)

            r_bad = subprocess.run([sys.executable, str(CAP_CHECK), str(wp), "--audio", str(ap)], capture_output=True, text=True, timeout=30)
            self.assertEqual(r_bad.returncode, 1)
            r_good = subprocess.run([sys.executable, str(CAP_CHECK), str(bp), "--audio", str(ap)], capture_output=True, text=True, timeout=30)
            self.assertEqual(r_good.returncode, 0, r_good.stderr)

            # Pure timing mode (audio omitted) flags 40 ms token and includes explicit note.
            r_no_aud = subprocess.run([sys.executable, str(CAP_CHECK), str(wp)], capture_output=True, text=True, timeout=30)
            self.assertEqual(r_no_aud.returncode, 1)
            no_aud = json.loads(r_no_aud.stdout)
            self.assertFalse(no_aud["audio_checked"])
            self.assertIn("note", no_aud)
            self.assertEqual([w["word"] for w in no_aud["short_words"]], ["tiny"])
            self.assertEqual(no_aud["silent_words"], [])


class TestAudioDspHardHoldUntouched(unittest.TestCase):
    def test_locked_144_files_untouched_and_no_em_dash(self) -> None:
        # assert-justified: compare locked #144 DSP keys structurally so additive non-audio keys in house-standards.json do not false-fail
        r = subprocess.run(
            ["git", "diff", "--name-only", "HEAD", "--",
             "shared/scripts/podcast_voice_isolator.py",
             "skills/voice-cleanup-loudness/scripts/voice_chain.sh"],
            cwd=str(REPO), capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "", f"#144 locked files modified: {r.stdout}")
        head_hs = subprocess.run(
            ["git", "show", "HEAD:shared/house-standards.json"],
            cwd=str(REPO), capture_output=True, text=True, timeout=15, check=True,
        )
        old_hs = json.loads(head_hs.stdout)
        cur_hs = json.loads((REPO / "shared/house-standards.json").read_text(encoding="utf-8"))
        for k in ("loudness", "denoise", "studio_voice", "audio", "bgm"):
            if k in old_hs or k in cur_hs:
                self.assertEqual(cur_hs.get(k), old_hs.get(k), f"#144 locked house-standards key changed: {k}")
        pvi = (REPO / "shared/scripts/podcast_voice_isolator.py").read_text(encoding="utf-8")
        self.assertIn("early_delay = 3", pvi)
        for rel in (
            "skills/aroll-edit-conform/scripts/build_edit.py",
            "skills/speech-trim/scripts/trimlib.py",
            "skills/speech-trim/scripts/render_trim.py",
            "skills/speech-trim/scripts/trim_qa.py",
            "skills/speech-trim/scripts/detect_pause_holes.py",
            "skills/word-captions-arabic-english/scripts/check_word_timings.py",
            "tests/test_audio_joint_and_caption_silence.py",
        ):
            self.assertNotIn("\u2014", (REPO / rel).read_text(encoding="utf-8"), rel)


if __name__ == "__main__":
    unittest.main()
