#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for offline listening_room.py, sfx_align_check.py guards, and resumable atomic chunk swaps (#208)."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "skills/bgm-vocal-pocket-mix/scripts"))
sys.path.insert(0, str(REPO_ROOT / "skills/motion-sfx-transitions/scripts"))
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import listening_room  # noqa: E402
import produce_unified_episode as pue  # noqa: E402
import sfx_align_check  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
SR = 48000


def _write_stereo_wav(path: Path, stereo: np.ndarray, sr: int = SR) -> None:
    clipped = np.clip(stereo, -1.0, 1.0)
    pcm16 = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm16.tobytes())


class TestListeningRoom(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="cc-lr-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_mono_fold_down_flags_phase_inversion_and_passes_in_phase(self) -> None:
        t = np.arange(SR, dtype=np.float64) / SR
        sig = 0.25 * np.sin(2.0 * np.pi * 440.0 * t)
        in_phase = np.stack([sig, sig], axis=1)
        inverted = np.stack([sig, -sig], axis=1)

        ok_res = listening_room.check_mono_fold_down(in_phase, sample_rate_hz=SR)
        self.assertTrue(ok_res["ok"], ok_res)
        self.assertLess(ok_res["drop_db"], 0.1)
        self.assertEqual(ok_res["findings"], [])

        bad_res = listening_room.check_mono_fold_down(inverted, sample_rate_hz=SR)
        self.assertFalse(bad_res["ok"], bad_res)
        self.assertGreater(bad_res["drop_db"], 3.5)
        self.assertEqual(bad_res["findings"][0]["check"], "MONO_COMB_DROP")

    def test_rejects_minus_16_lufs_and_single_pass(self) -> None:
        hs = listening_room.load_house_loudness()
        self.assertEqual(hs["integrated_lufs"], -14.0)
        self.assertLessEqual(hs["true_peak_max_dbtp"], -1.5)

        with self.assertRaises(ValueError) as ctx_16:
            listening_room.validate_audition_target(-16.0, hs["integrated_lufs"])
        self.assertIn("-16", str(ctx_16.exception))

        with self.assertRaises(ValueError) as ctx_sp:
            listening_room.validate_audition_target(-14.0, hs["integrated_lufs"], single_pass=True)
        self.assertIn("single-pass", str(ctx_sp.exception).lower())

        wav_in = self.d / "dummy.wav"
        t = np.arange(SR // 2, dtype=np.float64) / SR
        sig = 0.2 * np.sin(2.0 * np.pi * 330.0 * t)
        _write_stereo_wav(wav_in, np.stack([sig, sig], axis=1))

        script = REPO_ROOT / "skills/bgm-vocal-pocket-mix/scripts/listening_room.py"
        r16 = subprocess.run(
            [sys.executable, str(script), "--track-a", str(wav_in), "--target-lufs", "-16"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(r16.returncode, 2, r16.stdout + r16.stderr)
        self.assertIn("-16", r16.stderr)

        rsp = subprocess.run(
            [sys.executable, str(script), "--track-a", str(wav_in), "--single-pass"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(rsp.returncode, 2, rsp.stdout + rsp.stderr)

    def test_offline_html_zero_network_and_escapes_hostile_labels(self) -> None:
        hostile = '</script><script>alert("xss")</script>'
        hostile_attr = 'mix" onclick="alert(1)'
        spec = listening_room.compute_hann_spectrum_trace(np.zeros((4096, 2)), SR)
        doc = listening_room.build_offline_html_switcher(
            title=hostile,
            tracks=[
                {
                    "label": hostile,
                    "role": hostile_attr,
                    "src": "a.wav",
                    "integrated_lufs": -14.0,
                    "true_peak_dbtp": -1.8,
                    "mono_drop_db": 0.0,
                    "mono_ok": True,
                    "spectrum": spec,
                }
            ],
            markers=[{"time_s": 1.25, "label": hostile}],
        )
        self.assertNotIn("http://", doc.lower())
        self.assertNotIn("https://", doc.lower())
        self.assertNotIn('<script>alert("xss")</script>', doc)
        self.assertNotIn('onclick="alert(1)"', doc)
        self.assertIn("&lt;/script&gt;&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;", doc)
        self.assertIn("\\u003cscript\\u003e", doc)
        # Ensure only the single inline script tag exists
        self.assertEqual(len(re.findall(r"<script\b", doc, re.I)), 1)

        with self.assertRaises(ValueError):
            listening_room.build_offline_html_switcher(
                title="bad",
                tracks=[{"label": "A", "src": "https://cdn.example.com/a.wav"}],
            )

    @unittest.skipUnless(HAVE_FF, "ffmpeg required")
    def test_cli_normalizes_two_pass_fft_sfx_and_fails_on_phase_invert(self) -> None:
        script = REPO_ROOT / "skills/bgm-vocal-pocket-mix/scripts/listening_room.py"
        t = np.arange(SR * 2, dtype=np.float64) / SR
        sig = 0.25 * np.sin(2.0 * np.pi * 440.0 * t)
        good_wav = self.d / "good.wav"
        inv_wav = self.d / "inv.wav"
        sfx_wav = self.d / "sfx.wav"
        _write_stereo_wav(good_wav, np.stack([sig, sig], axis=1))
        _write_stereo_wav(inv_wav, np.stack([sig, -sig], axis=1))
        sfx_sig = 0.1 * np.sin(2.0 * np.pi * 1200.0 * t)
        _write_stereo_wav(sfx_wav, np.stack([sfx_sig, sfx_sig], axis=1))

        html_out = self.d / "ab.html"
        rep_out = self.d / "report.json"
        norm_dir = self.d / "norm"
        p_ok = subprocess.run(
            [
                sys.executable, str(script),
                "--track-a", str(good_wav),
                "--label-a", "<script>A</script>",
                "--sfx-stem", str(sfx_wav),
                "--sfx-label", "SFX Only",
                "--normalize-dir", str(norm_dir),
                "--html-out", str(html_out),
                "--report", str(rep_out),
            ],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(p_ok.returncode, 0, p_ok.stdout + p_ok.stderr)
        rep = json.loads(rep_out.read_text(encoding="utf-8"))
        self.assertTrue(rep["ok"])
        self.assertIsNotNone(rep["sfx_only_stem"])
        self.assertEqual(rep["tracks"][0]["normalization"]["method"], "two-pass-linear")
        self.assertLessEqual(abs(rep["tracks"][0]["integrated_lufs"] - (-14.0)), 1.0)
        self.assertLessEqual(rep["tracks"][0]["true_peak_dbtp"], -1.5)
        self.assertEqual(rep["tracks"][0]["spectrum"]["window"], "hann")
        html_txt = html_out.read_text(encoding="utf-8")
        self.assertNotIn("http://", html_txt.lower())
        self.assertNotIn("https://", html_txt.lower())
        self.assertNotIn("<script>A</script>", html_txt)

        p_bad = subprocess.run(
            [sys.executable, str(script), "--track-a", str(inv_wav)],
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(p_bad.returncode, 1, p_bad.stdout + p_bad.stderr)
        bad_rep = json.loads(p_bad.stdout)
        self.assertFalse(bad_rep["ok"])
        self.assertTrue(any(f["check"] == "MONO_COMB_DROP" for f in bad_rep["findings"]))


class TestSfxAlignGuards(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="cc-sfx-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_payoff_collision_guard_unit(self) -> None:
        h = sfx_align_check.house()
        cues = [{"event": "hit", "frame": 88, "sound": "hit.wav"}]
        f_hit = sfx_align_check.placement_findings(cues, 30, h, payoff_frames=[90])
        self.assertTrue(any(x["check"] == "PAYOFF_COLLISION" and x["delta_frames"] == -2 for x in f_hit), f_hit)

        f_edge = sfx_align_check.placement_findings(cues, 30, h, payoff_frames=[91])
        self.assertTrue(any(x["check"] == "PAYOFF_COLLISION" and x["delta_frames"] == -3 for x in f_edge), f_edge)

        f_clear = sfx_align_check.placement_findings(cues, 30, h, payoff_frames=[92])
        self.assertEqual([x for x in f_clear if x["check"] == "PAYOFF_COLLISION"], [])

    @unittest.skipUnless(HAVE_FF, "ffmpeg required")
    def test_cli_payoff_collision_and_still_span_loud_sfx_warning(self) -> None:
        script = REPO_ROOT / "skills/motion-sfx-transitions/scripts/sfx_align_check.py"
        sfx_dir = self.d / "sfx"
        sfx_dir.mkdir()
        dur_s = 0.12
        t_sfx = np.arange(int(SR * dur_s), dtype=np.float64) / SR
        env = np.linspace(1.0, 0.2, t_sfx.size)
        burst = 0.6 * env * np.sin(2.0 * np.pi * 800.0 * t_sfx)
        _write_stereo_wav(sfx_dir / "hit.wav", np.stack([burst, burst], axis=1))

        # Build 2.0 s render with identical burst at frame 30 (1.0 s)
        render = np.zeros((SR * 2, 2), dtype=np.float64)
        start = SR * 1
        render[start : start + burst.size, 0] = burst
        render[start : start + burst.size, 1] = burst
        render_wav = self.d / "render.wav"
        _write_stereo_wav(render_wav, render)

        cues_path = self.d / "cues.json"
        cues_path.write_text(json.dumps([{"event": "pop", "frame": 30, "sound": "hit.wav"}]), encoding="utf-8")

        # 1) Payoff collision at frame 32 (delta -2f) -> FAIL exit 1
        p_col = subprocess.run(
            [sys.executable, str(script), str(render_wav), str(cues_path), "--sfx-root", str(sfx_dir), "--payoff-frames", "32"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(p_col.returncode, 1, p_col.stdout + p_col.stderr)
        self.assertIn("PAYOFF_COLLISION", p_col.stdout)

        # 2) Loud SFX on dead-still span 20-40 -> WARN (severity WARN, exit 0)
        p_still = subprocess.run(
            [sys.executable, str(script), str(render_wav), str(cues_path), "--sfx-root", str(sfx_dir), "--still-spans", "20-40"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(p_still.returncode, 0, p_still.stdout + p_still.stderr)
        data = json.loads(p_still.stdout.split("sfx_align_check:")[0])
        self.assertTrue(data["ok"])
        self.assertTrue(any(w["check"] == "STILL_FRAME_LOUD_SFX" and w["severity"] == "WARN" for w in data["warnings"]), data)

        # 3) Quiet SFX on dead-still span produces zero warning
        quiet_burst = 0.01 * env * np.sin(2.0 * np.pi * 800.0 * t_sfx)
        _write_stereo_wav(sfx_dir / "quiet.wav", np.stack([quiet_burst, quiet_burst], axis=1))
        render_q = np.zeros((SR * 2, 2), dtype=np.float64)
        render_q[start : start + quiet_burst.size, 0] = quiet_burst
        render_q[start : start + quiet_burst.size, 1] = quiet_burst
        render_q_wav = self.d / "render_q.wav"
        _write_stereo_wav(render_q_wav, render_q)
        cues_q = self.d / "cues_q.json"
        cues_q.write_text(json.dumps([{"event": "tick", "frame": 30, "sound": "quiet.wav"}]), encoding="utf-8")
        p_q = subprocess.run(
            [sys.executable, str(script), str(render_q_wav), str(cues_q), "--sfx-root", str(sfx_dir), "--still-spans", "20-40"],
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(p_q.returncode, 0, p_q.stdout + p_q.stderr)
        data_q = json.loads(p_q.stdout.split("sfx_align_check:")[0])
        self.assertEqual(data_q["warnings"], [])


class TestResumableChunksAndAtomicSwap(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="cc-chunk-"))
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_interrupted_3_chunk_render_reuses_chunks_0_and_1(self) -> None:
        chunks_dir = self.d / "chunks"
        code_h = pue.compute_code_tree_hash(REPO_ROOT / "shared/scripts/produce_unified_episode.py")
        props_h = pue.compute_props_sha256({"episode": "ep01", "fps": 30})
        ranges = pue.plan_chunks(90, 30)
        self.assertEqual(ranges, [(0, 30), (30, 60), (60, 90)])

        k0 = pue.chunk_key(code_h, props_h, ranges[0])
        k1 = pue.chunk_key(code_h, props_h, ranges[1])
        k2 = pue.chunk_key(code_h, props_h, ranges[2])
        self.assertEqual(len({k0, k1, k2}), 3)
        self.assertNotEqual(k0, pue.chunk_key(code_h, pue.compute_props_sha256({"episode": "ep02"}), ranges[0]))

        calls_run1: list[tuple[int, int]] = []

        def render_fail_on_2(fr: tuple[int, int], out_part: Path, key: str) -> None:
            calls_run1.append(fr)
            if fr == (60, 90):
                out_part.write_bytes(b"partial-junk")
                raise RuntimeError("simulated thermal pause interrupt")
            out_part.write_bytes(f"chunk-{fr[0]}-{fr[1]}-{key[:8]}".encode("utf-8"))

        with self.assertRaisesRegex(RuntimeError, "thermal pause"):
            pue.run_resumable_chunk_render(chunks_dir, code_h, props_h, ranges, render_fail_on_2)
        self.assertEqual(calls_run1, [(0, 30), (30, 60), (60, 90)])
        # Partial file for chunk 2 must be cleaned up
        self.assertEqual(list(chunks_dir.glob("*.part.mp4")), [])

        calls_run2: list[tuple[int, int]] = []

        def render_ok(fr: tuple[int, int], out_part: Path, key: str) -> None:
            calls_run2.append(fr)
            out_part.write_bytes(f"chunk-{fr[0]}-{fr[1]}-{key[:8]}".encode("utf-8"))

        res = pue.run_resumable_chunk_render(chunks_dir, code_h, props_h, ranges, render_ok)
        self.assertTrue(res["ok"])
        self.assertEqual(calls_run2, [(60, 90)])
        self.assertEqual(res["reused"], [k0, k1])
        self.assertEqual(res["rendered"], [k2])

        # Corrupting chunk 1 invalidates reuse and forces re-render of chunk 1 only
        c1_path = Path(res["chunks"][1]["path"])
        c1_path.write_bytes(b"corrupted")
        calls_run3: list[tuple[int, int]] = []

        def render_repair(fr: tuple[int, int], out_part: Path, key: str) -> None:
            calls_run3.append(fr)
            out_part.write_bytes(f"repaired-{fr[0]}-{fr[1]}".encode("utf-8"))

        res3 = pue.run_resumable_chunk_render(chunks_dir, code_h, props_h, ranges, render_repair)
        self.assertEqual(calls_run3, [(30, 60)])
        self.assertEqual(res3["reused"], [k0, k2])
        self.assertEqual(res3["rendered"], [k1])

    def test_atomic_swap_preserves_last_good_on_qa_failure_and_cleans_staging(self) -> None:
        final_mp4 = self.d / "export/ep01.mp4"
        final_mp4.parent.mkdir(parents=True, exist_ok=True)
        good_bytes = b"VERIFIED-LAST-GOOD-MP4-BYTES"
        final_mp4.write_bytes(good_bytes)
        good_sha = hashlib.sha256(good_bytes).hexdigest()
        staging = final_mp4.parent / ".staging"

        # 1) Failing QA gate callback leaves prior export untouched and deletes .staging/
        res_fail = pue.atomic_swap_export(
            "ep01",
            final_mp4,
            lambda cand: cand.write_bytes(b"BAD-CANDIDATE"),
            lambda _cand: 1,
        )
        self.assertFalse(res_fail["ok"])
        self.assertFalse(res_fail["swapped"])
        self.assertTrue(res_fail["stagingCleaned"])
        self.assertFalse(staging.exists())
        self.assertEqual(final_mp4.read_bytes(), good_bytes)
        self.assertEqual(pue.sha256_file(final_mp4), good_sha)

        # 2) Failing QA gate command leaves prior export untouched and deletes .staging/
        res_cmd_fail = pue.atomic_swap_export(
            "ep01",
            final_mp4,
            lambda cand: cand.write_bytes(b"BAD-CANDIDATE-2"),
            [sys.executable, "-c", "import sys; sys.exit(1)"],
        )
        self.assertFalse(res_cmd_fail["ok"])
        self.assertFalse(staging.exists())
        self.assertEqual(final_mp4.read_bytes(), good_bytes)

        # 3) Passing QA gate swaps atomically and deletes .staging/
        new_bytes = b"VERIFIED-V2-EXPORT-BYTES"
        res_pass = pue.atomic_swap_export(
            "ep01",
            final_mp4,
            lambda cand: cand.write_bytes(new_bytes),
            [sys.executable, "-c", "import sys; sys.exit(0)"],
        )
        self.assertTrue(res_pass["ok"])
        self.assertTrue(res_pass["swapped"])
        self.assertFalse(staging.exists())
        self.assertEqual(final_mp4.read_bytes(), new_bytes)
        self.assertEqual(res_pass["priorSha256"], good_sha)
        self.assertEqual(res_pass["newSha256"], hashlib.sha256(new_bytes).hexdigest())


if __name__ == "__main__":
    unittest.main()
