#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Real E2E & contract tests for Issue #127 skill guardrails and WS-03 workstation alignment.

Covers:
1. Live WAV -> PyAV-free FFmpeg 16 kHz mono f32le PCM decode -> ASR/SRT contract E2E smoke
   plus AST verification that every live Whisper caller passes PCM arrays (never raw paths).
2. Best-of-N all-N candidate median duration tie-breaker (`pick_best_take.py`): odd N, even N
   (approved 6-seed set), `contour_corr=None`, non-finite `dur_s` guard, stderr warning, and CLI usage.
3. Live `shared/scripts/generate_cybernetic_zen_bgm.py` CLI contract (`--help`, flag rejection,
   real `--skip-mp4` synthesis + two-pass linear mastering + `check_bgm_stems.py` verification).
4. Live `export_sidecar_srt.py` CLI acronym normalization, proportional sentence/clause chunking
   (banning silent `[:2]` truncation, checking per-line width, `min_gap_s`, `srtlib.cue_problems`,
   and short-span rejection), partial-merge/dotted/override/backslash acronym normalization, and
   live-UI header clearance guardrails (`overlay_face_overlap.py --header-only`, CamelCase kinds,
   temporal intersection rail checks, and schema separation from `overlay_collisions`).
5. Skill doc contracts, zero stale BGM flags / PyAV Whisper path calls / U+2014 em-dashes,
   neutral `Example Studio` brand lock, and Owner Decision #7 Option A (`llama-coder.service`).
"""
from __future__ import annotations

import ast
import importlib.util
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
HAS_FFMPEG = shutil.which("ffmpeg") is not None
HAS_NUMPY = importlib.util.find_spec("numpy") is not None


def _load_module(name: str, rel_path: str):
    path = REPO_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _write_synthetic_wav(path: Path, duration_s: float = 1.2, sr: int = 24000, freq_hz: float = 330.0) -> None:
    """Write a tiny synthetic stereo 16-bit PCM WAV using pure stdlib (zero downloads/GPU)."""
    n_frames = int(round(duration_s * sr))
    frames = bytearray()
    for i in range(n_frames):
        sample = int(round(0.28 * 32767.0 * math.sin(2.0 * math.pi * freq_hz * i / sr)))
        frames.extend(struct.pack("<hh", sample, sample))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))


class TestPyAvFreePcmAsrSrtE2E(unittest.TestCase):
    def test_all_live_whisper_callers_pass_pcm_arrays_not_raw_paths(self) -> None:
        caller_files = (
            "shared/scripts/narration_render/asr_check.py",
            "shared/scripts/narration_render/final_asr.py",
            "shared/scripts/stage0_preconform.py",
            "skills/transcription/scripts/transcribe.py",
            "skills/word-captions-arabic-english/scripts/transcribe_words.py",
            "skills/anime-portrait-talking-rig/scripts/words.py",
        )
        forbidden_path_names = {"path", "wav", "audio", "audio_path", "wav_path", "in_path", "p"}
        for rel in caller_files:
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            tree = ast.parse(src, filename=rel)
            calls = [
                n
                for n in ast.walk(tree)
                if isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr == "transcribe"
            ]
            self.assertTrue(calls, f"expected .transcribe() call in {rel}")
            for call in calls:
                self.assertTrue(call.args, f".transcribe() missing audio argument in {rel}")
                first = call.args[0]
                if isinstance(first, ast.Name):
                    self.assertNotIn(first.id, forbidden_path_names, f"raw path var {first.id!r} passed to transcribe() in {rel}")
                elif isinstance(first, ast.Call):
                    # e.g. nc.load16(...) is expected, never str(...) or Path(...)
                    fn_name = first.func.attr if isinstance(first.func, ast.Attribute) else getattr(first.func, "id", "")
                    self.assertNotIn(fn_name, {"str", "Path"}, f"path constructor {fn_name}() passed to transcribe() in {rel}")
                else:
                    self.assertNotIsInstance(first, ast.Constant, f"string literal path passed to transcribe() in {rel}")

    @unittest.skipUnless(HAS_FFMPEG and HAS_NUMPY, "ffmpeg and numpy required for live PCM decode E2E")
    def test_wav_to_ffmpeg_pcm_to_whisper_array_and_normalized_srt_e2e(self) -> None:
        import numpy as np

        narr_common = _load_module("narr_common_127", "shared/scripts/narration_render/narr_common.py")
        transcribe_words = _load_module("transcribe_words_127", "skills/word-captions-arabic-english/scripts/transcribe_words.py")
        srtlib = _load_module("srtlib_127", "skills/publish-gate/scripts/srtlib.py")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wav_path = root / "synthetic_take.wav"
            _write_synthetic_wav(wav_path, duration_s=1.2, sr=24000)

            pcm_a = narr_common.load16(str(wav_path))
            pcm_b = transcribe_words.decode_audio_16k_mono_f32(str(wav_path))

            for pcm in (pcm_a, pcm_b):
                self.assertIsInstance(pcm, np.ndarray)
                self.assertEqual(pcm.dtype, np.float32)
                self.assertEqual(pcm.ndim, 1)
                self.assertAlmostEqual(len(pcm) / 16000.0, 1.2, delta=0.05)
                self.assertTrue(np.all(np.isfinite(pcm)))
                self.assertGreater(float(np.max(np.abs(pcm))), 0.1)

            raw_hyp = (
                "Verify C H B 1 beacons with E S 2 5 6 signatures, "
                "then stream live A G dash U I telemetry cleanly across every stage."
            )
            cues = srtlib.chunk_caption_two_lines(raw_hyp, 0.0, 7.2, max_chars_per_line=40, max_lines=2, min_gap_s=0.08)
            self.assertGreaterEqual(len(cues), 2)

            out_srt = root / "walkthrough.en.srt"
            srtlib.write_srt(cues, out_srt)

            self.assertEqual(srtlib.main(["check", str(out_srt), "--duration", "7.5"]), 0)
            ff = subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-i", str(out_srt), "-f", "srt", "-"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(ff.returncode, 0, ff.stderr)

            srt_text = out_srt.read_text(encoding="utf-8")
            for canon in ("CHB1", "ES256", "AG-UI"):
                self.assertIn(canon, srt_text)
            for leaked in ("C H B 1", "E S 2 5 6", "A G dash U I"):
                self.assertNotIn(leaked, srt_text)
            expected_words = srtlib.normalize_display_acronyms(raw_hyp).split()
            rendered_words = " ".join(c.text.replace("\n", " ") for c in cues).split()
            self.assertEqual(rendered_words, expected_words)


class TestBestOfNMedianTieBreaker(unittest.TestCase):
    def test_tie_break_uses_median_across_all_n_candidate_takes(self) -> None:
        pick_mod = _load_module("pick_best_take_127", "skills/tts-voice-clone-ab-tuning/scripts/pick_best_take.py")

        # 1. Odd N=3: median of [1.80, 2.50, 2.65] = 2.50 -> seed 2024 wins.
        takes_odd = [
            {"id": 7, "seed": 1234, "wav": "s1234.wav", "dur_s": 1.80, "max_dur_s": 3.5, "wer": 0.0, "ecapa": 0.82, "contour_corr": 0.50},
            {"id": 7, "seed": 2024, "wav": "s2024.wav", "dur_s": 2.50, "max_dur_s": 3.5, "wer": 0.0, "ecapa": 0.82, "contour_corr": 0.50},
            {"id": 7, "seed": 3141, "wav": "s3141.wav", "dur_s": 2.65, "max_dur_s": 3.5, "wer": 0.0, "ecapa": 0.82, "contour_corr": 0.50},
        ]
        picks_odd = pick_mod.pick_best_takes(takes_odd)
        self.assertEqual(picks_odd[0]["seed"], 2024)
        self.assertAlmostEqual(picks_odd[0]["median_dur_s"], 2.50, places=4)
        self.assertEqual(picks_odd[0]["rank_key"][-1], 0.0)

        # 2. Even N=6 (approved seed pool) with contour_corr=None and NaN take guarded out:
        # finite durs = [1.9, 2.2, 2.4, 2.6, 2.8, 3.3] -> median = 2.50; 2.4 & 2.6 tie at 0.10 -> deterministic seed order picks 2024.
        takes_even = [
            {"id": 8, "seed": 9999, "wav": "s9999.wav", "dur_s": 3.30, "max_dur_s": 3.5, "wer": 0.0, "ecapa": 0.80, "contour_corr": None},
            {"id": 8, "seed": 1234, "wav": "s1234.wav", "dur_s": 1.90, "max_dur_s": 3.5, "wer": 0.0, "ecapa": 0.80, "contour_corr": None},
            {"id": 8, "seed": 3141, "wav": "s3141.wav", "dur_s": 2.60, "max_dur_s": 3.5, "wer": 0.0, "ecapa": 0.80, "contour_corr": None},
            {"id": 8, "seed": 2024, "wav": "s2024.wav", "dur_s": 2.40, "max_dur_s": 3.5, "wer": 0.0, "ecapa": 0.80, "contour_corr": None},
            {"id": 8, "seed": 4096, "wav": "s4096.wav", "dur_s": 2.20, "max_dur_s": 3.5, "wer": 0.0, "ecapa": 0.80, "contour_corr": None},
            {"id": 8, "seed": 7777, "wav": "s7777.wav", "dur_s": 2.80, "max_dur_s": 3.5, "wer": 0.0, "ecapa": 0.80, "contour_corr": None},
            {"id": 8, "seed": 1111, "wav": "bad_nan.wav", "dur_s": float("nan"), "max_dur_s": 3.5, "wer": 0.0, "ecapa": 0.99, "contour_corr": 0.99},
        ]
        picks_even = pick_mod.pick_best_takes(takes_even)
        self.assertEqual(picks_even[0]["seed"], 2024)
        self.assertTrue(picks_even[0]["eligible"])
        self.assertAlmostEqual(picks_even[0]["median_dur_s"], 2.50, places=4)

        # 3. CLI end-to-end: valid run + ineligible stderr warning + missing-arg usage error (rc=2).
        script = str(REPO_ROOT / "skills/tts-voice-clone-ab-tuning/scripts/pick_best_take.py")
        with tempfile.TemporaryDirectory() as td:
            src = Path(td) / "takes.json"
            dst = Path(td) / "picks.json"
            bad_take = {
                "id": 9, "seed": 1234, "wav": "clip.wav", "dur_s": 4.2, "max_dur_s": 3.0,
                "wer": 0.0, "ecapa": 0.85, "clipped": True,
            }
            src.write_text(json.dumps({"takes": [*takes_odd, bad_take]}), encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, script, str(src), str(dst)],
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            self.assertIn("seed 2024", proc.stdout)
            self.assertIn("line 9: no eligible take", proc.stderr)
            out = json.loads(dst.read_text(encoding="utf-8"))["picks"]
            self.assertEqual(out[0]["seed"], 2024)
            self.assertFalse(out[1]["eligible"])

            usage_err = subprocess.run([sys.executable, script], capture_output=True, text=True, timeout=30)
            self.assertEqual(usage_err.returncode, 2)
            self.assertIn("Usage:", usage_err.stderr)


class TestCyberneticZenBgmCliContractE2E(unittest.TestCase):
    @unittest.skipUnless(HAS_NUMPY, "numpy required for generate_cybernetic_zen_bgm CLI")
    def test_cli_help_matches_documented_flags_and_rejects_stale_flags(self) -> None:
        script = REPO_ROOT / "shared/scripts/generate_cybernetic_zen_bgm.py"
        help_res = subprocess.run(
            [sys.executable, str(script), "--help"],
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
        for flag in ("--out-dir", "--archetype", "--short-duration-s", "--full-duration-s", "--skip-mp4"):
            self.assertIn(flag, help_res.stdout)

        for bad_argv in (
            ["--out", "/tmp/stale.wav", "--duration", "4.0"],
            ["--out-dir", "/tmp/bgm", "--duration", "4.0"],
        ):
            bad = subprocess.run(
                [sys.executable, str(script), *bad_argv],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertNotEqual(bad.returncode, 0, f"stale CLI args unexpectedly accepted: {bad_argv}")

    @unittest.skipUnless(HAS_FFMPEG and HAS_NUMPY, "ffmpeg and numpy required for live Cybernetic Zen BGM smoke")
    def test_live_cli_skip_mp4_emits_verified_short_and_full_pocket_stems(self) -> None:
        bgm_script = REPO_ROOT / "shared/scripts/generate_cybernetic_zen_bgm.py"
        check_script = REPO_ROOT / "shared/scripts/check_bgm_stems.py"
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td) / "bgm_out"
            run = subprocess.run(
                [
                    sys.executable,
                    str(bgm_script),
                    "--out-dir",
                    str(out_dir),
                    "--archetype",
                    "crystalline-pipeline",
                    "--short-duration-s",
                    "3.5",
                    "--full-duration-s",
                    "4.0",
                    "--skip-mp4",
                ],
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            short_wav = out_dir / "bgm_short_pocket_48k.wav"
            full_wav = out_dir / "bgm_full_pocket_48k.wav"
            self.assertTrue(short_wav.is_file(), "missing bgm_short_pocket_48k.wav")
            self.assertTrue(full_wav.is_file(), "missing bgm_full_pocket_48k.wav")
            self.assertFalse((out_dir / "glass_and_gravity.mp4").exists(), "--skip-mp4 must skip MP4 output")

            chk_short = subprocess.run(
                [sys.executable, str(check_script), str(short_wav), "--json"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(chk_short.returncode, 0, chk_short.stdout + chk_short.stderr)
            self.assertTrue(json.loads(chk_short.stdout)["ok"])

            chk_full = subprocess.run(
                [sys.executable, str(check_script), "--long-dialogue", str(full_wav), "--json"],
                capture_output=True,
                text=True,
                timeout=60,
            )
            self.assertEqual(chk_full.returncode, 0, chk_full.stdout + chk_full.stderr)
            self.assertTrue(json.loads(chk_full.stdout)["ok"])


class TestCaptionChunkingAcronymsAndHeaderGuardrails(unittest.TestCase):
    def test_proportional_caption_chunking_bans_silent_truncation_and_normalizes_acronyms(self) -> None:
        srtlib = _load_module("srtlib_chunk_127", "skills/publish-gate/scripts/srtlib.py")
        long_spoken = (
            "First, pair the device with a C H B 1 encrypted beacon. "
            "Second, verify every E S 2 5 6 signature on the workstation. "
            "Third, stream A G U I events live without dropping a single spoken word at the end."
        )
        cues = srtlib.chunk_caption_two_lines(long_spoken, 1.0, 14.0, max_chars_per_line=42, max_lines=2, min_gap_s=0.08)
        self.assertGreaterEqual(len(cues), 3)
        prev_end = 0.0
        for idx, cue in enumerate(cues):
            lines = cue.text.split("\n")
            self.assertLessEqual(len(lines), 2, f"cue exceeds 2 lines: {cue.text!r}")
            for ln in lines:
                self.assertLessEqual(len(ln), 42, f"line exceeds 42 chars: {ln!r}")
            self.assertLess(cue.start, cue.end)
            if idx > 0:
                self.assertGreaterEqual(cue.start - prev_end, 0.078)
            prev_end = cue.end
        self.assertEqual(srtlib.cue_problems(cues, duration_s=15.0, fps=30.0), [])
        joined = " ".join(c.text.replace("\n", " ") for c in cues)
        self.assertIn("CHB1", joined)
        self.assertIn("ES256", joined)
        self.assertIn("AG-UI", joined)
        self.assertIn("at the end.", joined)
        self.assertEqual(joined.split(), srtlib.normalize_display_acronyms(long_spoken).split())

        # Partial merges, dotted forms, inline newline preservation, caller override & backslash safety.
        self.assertEqual(
            srtlib.normalize_display_acronyms(
                "CHB 1, CHB one, C.H.B. 1, ES 256, ES two fifty six, E.S.256, AG UI, AG dash UI, A.G.-U.I."
            ),
            "CHB1, CHB1, CHB1, ES256, ES256, ES256, AG-UI, AG-UI, AG-UI.",
        )
        # Never collapse across newlines.
        self.assertEqual(srtlib.normalize_display_acronyms("line ends C H B\n1 starts next"), "line ends C H B\n1 starts next")
        # Caller extra_map takes precedence over built-ins and handles backslashes safely.
        self.assertEqual(
            srtlib.normalize_display_acronyms("C H B 1 and raw", extra_map={"C H B 1": r"CHB\1"}),
            r"CHB\1 and raw",
        )
        # Fail loudly when span cannot hold requested gaps or distinct ms timestamps.
        with self.assertRaises(ValueError):
            srtlib.chunk_caption_two_lines(long_spoken, 0.0, 0.001, max_chars_per_line=20, max_lines=2)
        with self.assertRaises(ValueError):
            srtlib.chunk_caption_two_lines(long_spoken, 0.0, 0.2, max_chars_per_line=20, max_lines=2, min_gap_s=0.5)

    def test_export_sidecar_srt_cli_normalizes_phonetic_acronyms_live(self) -> None:
        exporter = REPO_ROOT / "skills/publish-gate/scripts/export_sidecar_srt.py"
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cues_json = root / "cues.en.json"
            out_srt = root / "out.en.srt"
            cues_json.write_text(
                json.dumps([
                    {"start": 0.0, "end": 4.2, "text": "Pair C H B 1 beacons with E S 2 5 6 and A G dash U I."}
                ]),
                encoding="utf-8",
            )
            res = subprocess.run(
                [sys.executable, str(exporter), "--cues", str(cues_json), "--lang", "en", "--out", str(out_srt)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            srt_text = out_srt.read_text(encoding="utf-8")
            for canon in ("CHB1", "ES256", "AG-UI"):
                self.assertIn(canon, srt_text)
            for leaked in ("C H B 1", "E S 2 5 6", "A G dash U I"):
                self.assertNotIn(leaked, srt_text)

    @unittest.skipUnless(HAS_NUMPY, "numpy required by overlay_face_overlap")
    def test_visual_qa_forbids_camera_notch_and_redundant_corner_badge_header_overlap(self) -> None:
        ofo = _load_module("overlay_face_overlap_127", "skills/video-qa-gate/scripts/overlay_face_overlap.py")

        # 1. Synthetic phone camera-notch dot overlapping Android TopAppBar (CamelCase/PascalCase normalized) -> FAIL.
        notch_items = [
            ("android_topbar", "TopAppBar", (100.0, 80.0, 420.0, 72.0), 0.0, 10.0),
            ("fake_notch", "cameraNotch", (290.0, 88.0, 32.0, 32.0), 0.0, 10.0),
        ]
        notch_hits = ofo.header_chrome_collisions(notch_items)
        self.assertEqual(len(notch_hits), 1)
        self.assertEqual(notch_hits[0]["rule"], "notch_over_app_header")
        # Sprite collision schema stays clean (separate from header_chrome_collisions).
        self.assertEqual(ofo.collisions(notch_items), [])

        # 2. Redundant corner badge overlapping live app header while top chapter rail is visible -> FAIL.
        badge_items = [
            ("rail_top", "chapterRail", (0.0, 0.0, 1920.0, 56.0), 0.0, 10.0),
            ("live_header", "appHeader", (80.0, 72.0, 600.0, 64.0), 0.0, 10.0),
            ("dup_badge", "cornerBadge", (96.0, 80.0, 180.0, 44.0), 0.0, 10.0),
        ]
        badge_hits = ofo.header_chrome_collisions(badge_items)
        self.assertEqual(len(badge_hits), 1)
        self.assertEqual(badge_hits[0]["rule"], "redundant_badge_over_header")
        self.assertTrue(badge_hits[0]["chapter_rail_active"])

        # 3. Rail outside badge-header intersection [5, 10] must NOT report chapter_rail_active=True.
        disjoint_rail_items = [
            ("rail_early", "chapter_rail", (0.0, 0.0, 1920.0, 56.0), 0.0, 2.0),
            ("live_header", "app_header", (80.0, 72.0, 600.0, 64.0), 5.0, 10.0),
            ("badge", "corner_badge", (96.0, 80.0, 180.0, 44.0), 0.0, 10.0),
        ]
        disjoint_hits = ofo.header_chrome_collisions(disjoint_rail_items)
        self.assertEqual(len(disjoint_hits), 1)
        self.assertEqual(disjoint_hits[0]["rule"], "badge_over_app_header")
        self.assertFalse(disjoint_hits[0]["chapter_rail_active"])

        # 4. Live CLI `--header-only` mode works on presenter-free UI walkthroughs (fail on overlap, pass when clean).
        script = str(REPO_ROOT / "skills/video-qa-gate/scripts/overlay_face_overlap.py")
        with tempfile.TemporaryDirectory() as td:
            bad_json = Path(td) / "bad.json"
            bad_json.write_text(
                json.dumps([
                    {"id": "bar", "kind": "TopAppBar", "x": 100, "y": 80, "w": 420, "h": 72, "t0": 0.0, "t1": 10.0},
                    {"id": "dot", "kind": "cameraNotch", "x": 290, "y": 88, "w": 32, "h": 32, "t0": 0.0, "t1": 10.0},
                ]),
                encoding="utf-8",
            )
            fail_run = subprocess.run([sys.executable, script, str(bad_json), "--header-only"], capture_output=True, text=True, timeout=30)
            self.assertEqual(fail_run.returncode, 1)
            fail_rep = json.loads(fail_run.stdout)
            self.assertEqual(len(fail_rep["header_chrome_collisions"]), 1)
            self.assertEqual(fail_rep["overlay_collisions"], [])

            ok_json = Path(td) / "ok.json"
            ok_json.write_text(
                json.dumps([
                    {"id": "rail", "kind": "chapter_rail", "x": 0, "y": 0, "w": 1920, "h": 56, "t0": 0.0, "t1": 10.0},
                    {"id": "bar", "kind": "TopAppBar", "x": 80, "y": 72, "w": 600, "h": 64, "t0": 0.0, "t1": 10.0},
                    {"id": "cap", "kind": "caption", "x": 120, "y": 900, "w": 1680, "h": 96, "t0": 0.0, "t1": 10.0},
                ]),
                encoding="utf-8",
            )
            ok_run = subprocess.run([sys.executable, script, str(ok_json), "--header-only"], capture_output=True, text=True, timeout=30)
            self.assertEqual(ok_run.returncode, 0, ok_run.stdout + ok_run.stderr)


class TestSkillDocContractsAndLocks(unittest.TestCase):
    def test_issue_127_skill_docs_codify_all_rules_without_stale_examples(self) -> None:
        edited_docs = (
            "skills/tts-best-of-n-take-selection/SKILL.md",
            "skills/subtitle-asr-draft/SKILL.md",
            "skills/brand-video-pipeline/SKILL.md",
            "skills/brand-video-pipeline/references/detailed-spec.md",
            "skills/video-qa-gate/SKILL.md",
            "skills/video-qa-gate/references/detailed-spec.md",
            "skills/workstation-gpu-session/SKILL.md",
        )
        for rel in edited_docs:
            self.assertNotIn("\u2014", (REPO_ROOT / rel).read_text(encoding="utf-8"), f"em-dash in {rel}")

        tts_doc = (REPO_ROOT / "skills/tts-best-of-n-take-selection/SKILL.md").read_text(encoding="utf-8")
        for needle in ("16 kHz", "f32le", "WhisperModel.transcribe()", "metadata_errors", "all N candidate takes", "np.median([dur])", "Batched single-GPU-load"):
            self.assertIn(needle, tts_doc, f"missing {needle!r} in tts-best-of-n-take-selection/SKILL.md")

        sub_doc = (REPO_ROOT / "skills/subtitle-asr-draft/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("metadata_errors", sub_doc)
        self.assertIn("f32le", sub_doc)

        for rel in (
            "skills/brand-video-pipeline/references/detailed-spec.md",
            "skills/video-qa-gate/references/detailed-spec.md",
        ):
            txt = (REPO_ROOT / rel).read_text(encoding="utf-8")
            for needle in (
                "[:2]",
                "CHB1",
                "ES256",
                "AG-UI",
                "TopAppBar",
                "generate_cybernetic_zen_bgm.py",
                "--out-dir",
                "--archetype",
                "--short-duration-s",
                "--full-duration-s",
                "--skip-mp4",
                "bgm_short_pocket_48k.wav",
                "bgm_full_pocket_48k.wav",
                "bgm.under_voice_lufs",
                "bgm.long_dialogue.bgm_stem_lufs",
                "loudness.integrated_lufs",
                "loudness.true_peak_max_dbtp",
            ):
                self.assertIn(needle, txt, f"missing {needle!r} in {rel}")
            # Never recommend stale --out / --duration inside actual generate_cybernetic_zen_bgm.py invocations (inline or multiline).
            for m in re.finditer(r"generate_cybernetic_zen_bgm\.py[^\n`]*(?:\\\n[^\n`]*)*", txt):
                inv = m.group(0)
                self.assertIsNone(re.search(r"(?:^|\s)--out(?:\s|=|$)", inv), f"stale --out invocation in {rel}: {inv!r}")
                self.assertIsNone(re.search(r"(?:^|\s)--duration(?:\s|=|$)", inv), f"stale --duration invocation in {rel}: {inv!r}")

    def test_workstation_gpu_session_aligned_with_owner_decision_7_option_a(self) -> None:
        doc = (REPO_ROOT / "skills/workstation-gpu-session/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("disabled by default", doc)
        self.assertIn("is-enabled llama-coder.service == disabled", doc)
        self.assertIn("never assumed resident", doc)
        self.assertIn("systemctl --user stop llama-coder.service", doc)
        self.assertIn("unconditionally restarts", doc)
        self.assertNotIn("next to the resident llama-coder service", doc)

        pipe_doc = (REPO_ROOT / "skills/brand-video-pipeline/references/detailed-spec.md").read_text(encoding="utf-8")
        self.assertIn("disabled by default", pipe_doc)
        self.assertNotIn("stop any resident service first, restore it after", pipe_doc)

    def test_brand_json_remains_neutral_example_studio(self) -> None:
        brand = json.loads((REPO_ROOT / "shared/brand/brand.json").read_text(encoding="utf-8"))
        self.assertEqual(brand["brandName"], "Example Studio")


if __name__ == "__main__":
    unittest.main()
