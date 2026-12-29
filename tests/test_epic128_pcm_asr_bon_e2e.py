#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Epic #128 E2E tests: shared PyAV-free ffmpeg_pcm decoder, fail-closed ASR/picker, and single-load batched render_chunks."""
from __future__ import annotations

import ast
import importlib.util
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SHARED_SCRIPTS = REPO_ROOT / "shared" / "scripts"
NR = SHARED_SCRIPTS / "narration_render"
if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))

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


def _write_stereo_wav(path: Path, duration_s: float = 1.0, sr: int = 24000, freq_hz: float = 330.0) -> None:
    n_frames = int(round(duration_s * sr))
    frames = bytearray()
    for i in range(n_frames):
        sample = int(round(0.25 * 32767.0 * math.sin(2.0 * math.pi * freq_hz * i / sr)))
        frames.extend(struct.pack("<hh", sample, sample))
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(frames))


class TestEpic128PcmDecoderAndSrtE2E(unittest.TestCase):
    @unittest.skipUnless(HAS_FFMPEG and HAS_NUMPY, "ffmpeg and numpy required")
    def test_stereo_24k_wav_to_pcm_to_whisper_stub_to_valid_srt(self) -> None:
        import ffmpeg_pcm
        import numpy as np

        srtlib = _load_module("srtlib_128", "skills/publish-gate/scripts/srtlib.py")
        exporter = REPO_ROOT / "skills" / "publish-gate" / "scripts" / "export_sidecar_srt.py"

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wav_path = root / "take_24k_stereo.wav"
            _write_stereo_wav(wav_path, duration_s=1.8, sr=24000)

            pcm = ffmpeg_pcm.decode_audio_16k_mono_f32(wav_path)
            self.assertIsInstance(pcm, np.ndarray)
            self.assertEqual(pcm.dtype, np.float32)
            self.assertEqual(pcm.ndim, 1)
            self.assertTrue(pcm.flags["C_CONTIGUOUS"])
            self.assertTrue(pcm.flags["WRITEABLE"])
            self.assertAlmostEqual(len(pcm) / 16000.0, 1.8, delta=0.05)
            self.assertTrue(np.all(np.isfinite(pcm)))
            self.assertGreater(float(np.max(np.abs(pcm))), 0.1)

            seen: dict = {}

            class _StubWhisper:
                def __init__(self, *args, **kwargs):
                    pass

                def transcribe(self, audio, **kwargs):
                    seen["audio"] = audio
                    seen["kwargs"] = kwargs
                    words = [
                        SimpleNamespace(word=" Verify", start=0.10, end=0.55, probability=0.98),
                        SimpleNamespace(word=" audio", start=0.58, end=1.05, probability=0.97),
                        SimpleNamespace(word=" pipeline.", start=1.10, end=1.70, probability=0.96),
                    ]
                    seg = SimpleNamespace(start=0.10, end=1.70, text="Verify audio pipeline.", avg_logprob=-0.1, no_speech_prob=0.01, words=words)
                    return iter([seg]), SimpleNamespace(language="en", language_probability=0.99)

            tr_mod = _load_module("transcribe_128", "skills/transcription/scripts/transcribe.py")
            pre = {
                "location": "stub",
                "source": "local-locked",
                "verification": {"files": 1, "method": "marker"},
                "unpinned": [],
                "engine": {"faster_whisper": "1.2.1", "ctranslate2": "4.6.0"},
            }
            env = tr_mod.run_asr(
                str(wav_path),
                {"model": "large-v3", "compute_type": "int8_float16", "device": "cuda"},
                lang="en",
                model_factory=_StubWhisper,
                pre=pre,
            )
            self.assertIsInstance(seen["audio"], np.ndarray)
            self.assertEqual(seen["audio"].dtype, np.float32)
            self.assertEqual(seen["audio"].ndim, 1)
            self.assertTrue(seen["kwargs"]["word_timestamps"])
            self.assertEqual(len(seen["audio"]), len(pcm))

            words_json = root / "words.json"
            words_json.write_text(json.dumps(env), encoding="utf-8")
            out_srt = root / "out.en.srt"
            exp = subprocess.run(
                [sys.executable, str(exporter), "--words", str(words_json), "--lang", "en", "--out", str(out_srt)],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(exp.returncode, 0, exp.stdout + exp.stderr)
            self.assertEqual(srtlib.main(["check", str(out_srt), "--duration", "2.0"]), 0)
            ff = subprocess.run(
                ["ffmpeg", "-nostdin", "-v", "error", "-i", str(out_srt), "-f", "srt", "-"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(ff.returncode, 0, ff.stderr)

            # Positive stubbed subprocess E2E for asr_check.py and final_asr.py using real WAV + numpy PCM
            jobs_json = root / "jobs.json"
            jobs_json.write_text(json.dumps({"full": [{"id": "F00", "text": "Verify audio pipeline.", "gap_after": 0.0}]}), encoding="utf-8")
            good_wav = root / "F00_s9999.wav"
            _write_stereo_wav(good_wav, duration_s=1.0, sr=24000)
            stub = root / "stub_ok"
            stub.mkdir()
            (stub / "faster_whisper.py").write_text(
                "import numpy as np\n"
                "class _S:\n    def __init__(self, t): self.text = t\n"
                "class WhisperModel:\n"
                "    def __init__(self, *a, **k): pass\n"
                "    def transcribe(self, audio, **k):\n"
                "        assert isinstance(audio, np.ndarray) and audio.dtype == np.float32 and audio.ndim == 1\n"
                "        return [_S('Verify audio pipeline.')], None\n",
                encoding="utf-8",
            )
            sub_env = {**os.environ, "PYTHONPATH": str(stub)}
            asr_out = root / "asr_ok.json"
            r_asr = subprocess.run(
                [sys.executable, str(NR / "asr_check.py"), "--jobs", str(jobs_json), "--set", "full", "--takes", str(root), "--files", "F00_s9999.wav", "--out", str(asr_out), "--model", "stub"],
                capture_output=True, text=True, env=sub_env, timeout=30,
            )
            self.assertEqual(r_asr.returncode, 0, r_asr.stdout + r_asr.stderr)
            self.assertEqual(json.loads(asr_out.read_text(encoding="utf-8"))["F00_s9999.wav"]["wer"], 0.0)
            final_out = root / "nested" / "reports" / "final.asr.json"
            r_fin = subprocess.run(
                [sys.executable, str(NR / "final_asr.py"), "--wav", str(good_wav), "--jobs", str(jobs_json), "--set", "full", "--model", "stub", "--out", str(final_out)],
                capture_output=True, text=True, env=sub_env, timeout=30,
            )
            self.assertEqual(r_fin.returncode, 0, r_fin.stdout + r_fin.stderr)
            self.assertEqual(json.loads(final_out.read_text(encoding="utf-8"))["diffs"], [])

    @unittest.skipUnless(HAS_FFMPEG and HAS_NUMPY, "ffmpeg and numpy required")
    def test_corrupt_and_unsafe_audio_fail_closed_across_callers(self) -> None:
        import ffmpeg_pcm
        import stage0_preconform as s0

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            corrupt = root / "F00_s9999.wav"
            corrupt.write_bytes(b"NOT_A_VALID_WAV_GARBAGE_BYTES_1234567890")
            empty_wav = root / "empty.wav"
            empty_wav.write_bytes(b"")
            header_only = root / "header_only.wav"
            with wave.open(str(header_only), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)

            for bad in (corrupt, empty_wav, header_only, root / "missing.wav", root):
                with self.assertRaises(ffmpeg_pcm.AudioDecodeError, msg=f"expected AudioDecodeError for {bad}"):
                    ffmpeg_pcm.decode_audio_16k_mono_f32(bad)

            # Empty WAV permitted only when allow_empty=True
            empty_arr = ffmpeg_pcm.decode_audio_16k_mono_f32(header_only, allow_empty=True)
            self.assertEqual(len(empty_arr), 0)

            # Safety checks reject URLs and playlist inputs
            for unsafe in ("http://127.0.0.1:9/audio.wav", "file:///nonexistent.wav", str(root / "list.m3u8")):
                with self.assertRaises(ffmpeg_pcm.AudioDecodeError, msg=f"expected AudioDecodeError for {unsafe}"):
                    ffmpeg_pcm.decode_audio_16k_mono_f32(unsafe)

            if hasattr(os, "mkfifo"):
                fifo = root / "pipe.wav"
                os.mkfifo(fifo)
                with self.assertRaises(ffmpeg_pcm.AudioDecodeError):
                    ffmpeg_pcm.decode_audio_16k_mono_f32(fifo)

            # Subprocess negative tests for asr_check.py, final_asr.py, transcribe_words.py
            jobs_json = root / "jobs.json"
            jobs_json.write_text(json.dumps({"full": [{"id": "F00", "text": "Hello world.", "gap_after": 0.0}]}), encoding="utf-8")

            stub = root / "stub"
            stub.mkdir()
            (stub / "faster_whisper.py").write_text(
                "class WhisperModel:\n"
                "    def __init__(self, *a, **k): raise AssertionError('WhisperModel must not load on corrupt audio')\n",
                encoding="utf-8",
            )
            env = {**os.environ, "PYTHONPATH": str(stub)}

            asr_out = root / "asr_out.json"
            r_asr = subprocess.run(
                [sys.executable, str(NR / "asr_check.py"), "--jobs", str(jobs_json), "--set", "full", "--takes", str(root), "--out", str(asr_out), "--model", "stub"],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertNotEqual(r_asr.returncode, 0)
            self.assertFalse(asr_out.exists(), "asr_check must not write output JSON on decode failure")
            self.assertNotIn("0.500", r_asr.stdout + r_asr.stderr)

            final_out = root / "F00_s9999.asr.json"
            r_final = subprocess.run(
                [sys.executable, str(NR / "final_asr.py"), "--wav", str(corrupt), "--jobs", str(jobs_json), "--set", "full", "--model", "stub", "--out", str(final_out)],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertNotEqual(r_final.returncode, 0)
            self.assertFalse(final_out.exists(), "final_asr must not write .asr.json on decode failure")
            self.assertNotIn("0.500", r_final.stdout + r_final.stderr)

            tw_out = root / "tw_out.json"
            r_tw = subprocess.run(
                [sys.executable, str(REPO_ROOT / "skills/word-captions-arabic-english/scripts/transcribe_words.py"), str(corrupt), str(tw_out), "--device", "cpu"],
                capture_output=True,
                text=True,
                env=env,
                timeout=30,
            )
            self.assertNotEqual(r_tw.returncode, 0)
            self.assertFalse(tw_out.exists(), "transcribe_words must not write output JSON on decode failure")
            self.assertNotIn("0.500", r_tw.stdout + r_tw.stderr)

            # stage0_preconform.transcribe_words must fail closed with AudioDecodeError before instantiating WhisperModel
            fake_fw = SimpleNamespace(WhisperModel=mock.Mock(side_effect=AssertionError("WhisperModel should not be called")))
            with mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "1"}), mock.patch.dict(sys.modules, {"faster_whisper": fake_fw}):
                with self.assertRaises(ffmpeg_pcm.AudioDecodeError):
                    s0.transcribe_words(corrupt)
            fake_fw.WhisperModel.assert_not_called()


class TestEpic128PickBestTakeFailClosed(unittest.TestCase):
    def test_all_n_median_and_fail_closed_on_asr_errors(self) -> None:
        pick_mod = _load_module("pick_best_take_128", "skills/tts-voice-clone-ab-tuning/scripts/pick_best_take.py")
        script = str(REPO_ROOT / "skills/tts-voice-clone-ab-tuning/scripts/pick_best_take.py")

        # All-N median across 4 takes: [1.0, 2.0, 2.4, 3.8] -> median = 2.2 -> 2.0 & 2.4 tie at 0.2 -> seed 2024 wins over 3141
        takes = [
            {"id": 1, "seed": 1234, "wav": "a.wav", "dur_s": 1.0, "max_dur_s": 4.0, "wer": 0.0, "ecapa": 0.8},
            {"id": 1, "seed": 2024, "wav": "b.wav", "dur_s": 2.0, "max_dur_s": 4.0, "wer": 0.0, "ecapa": 0.8},
            {"id": 1, "seed": 3141, "wav": "c.wav", "dur_s": 2.4, "max_dur_s": 4.0, "wer": 0.0, "ecapa": 0.8},
            {"id": 1, "seed": 4096, "wav": "d.wav", "dur_s": 3.8, "max_dur_s": 4.0, "wer": 0.0, "ecapa": 0.8},
        ]
        picks = pick_mod.pick_best_takes(takes)
        self.assertEqual(picks[0]["seed"], 2024)
        self.assertAlmostEqual(picks[0]["median_dur_s"], 2.2, places=4)

        # Mixed str/int line IDs do not raise TypeError
        mixed_picks = pick_mod.pick_best_takes([
            {"id": 2, "seed": 1, "wav": "n2.wav", "dur_s": 1.0, "max_dur_s": 2.0, "wer": 0.0, "ecapa": 0.8},
            {"id": "S01", "seed": 2, "wav": "s1.wav", "dur_s": 1.0, "max_dur_s": 2.0, "wer": 0.0, "ecapa": 0.8},
        ])
        self.assertEqual({p["id"] for p in mixed_picks}, {2, "S01"})

        # Direct eligibility rejects asr_failed, asr_error, missing/non-finite wer, ecapa, contour_corr
        base = {"id": 1, "seed": 1, "wav": "x.wav", "dur_s": 1.0, "max_dur_s": 2.0, "wer": 0.0, "ecapa": 0.8}
        for bad_patch in (
            {"asr_failed": True},
            {"asr_error": "decode boom"},
            {"wer": float("nan")},
            {"wer": float("inf")},
            {"wer": None},
            {"wer": -0.1},
            {"ecapa": float("nan")},
            {"ecapa": None},
            {"contour_corr": float("nan")},
            {"contour_corr": float("inf")},
            {"skipped": True},
            {"dur_s": -0.1},
            {"max_dur_s": 0.0},
            {"max_dur_s": -1.0},
            {"max_internal_silence_s": None},
            {"max_internal_silence_s": float("nan")},
            {"max_internal_silence_s": -0.1},
            {"max_internal_silence_s": 1.0},
            {"extra_words": True},
            {"extra_words": False},
            {"extra_words": -1},
            {"extra_words": 1.5},
            {"extra_words": "0"},
            {"extra_words": 3},
        ):
            self.assertFalse(pick_mod.eligible({**base, **bad_patch}), bad_patch)
        self.assertTrue(pick_mod.eligible({**base, "contour_corr": None}))

        # CLI fails closed (exit 2, NO picks.json, NO sentinel 0.500) on explicit ASR failures / invalid WER / malformed JSON
        bad_payloads = [
            json.dumps({"takes": [{**base, "asr_failed": True, "wer": 0.0}]}),
            json.dumps({"takes": [{**base, "asr_error": "corrupt wav", "wer": 0.0}]}),
            json.dumps({"takes": [{"id": 1, "seed": 1, "wav": "x.wav", "dur_s": 1.0, "max_dur_s": 2.0, "ecapa": 0.8}]}),
            '{"takes": [{"id": 1, "seed": 1, "wav": "x.wav", "dur_s": 1.0, "max_dur_s": 2.0, "wer": NaN, "ecapa": 0.8}]}',
            json.dumps({"takes": [{**base, "wer": None}]}),
            "{not valid json",
            json.dumps({"wrong_key": []}),
        ]
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            for idx, body in enumerate(bad_payloads):
                src = root / f"bad_{idx}.json"
                dst = root / f"picks_{idx}.json"
                src.write_text(body, encoding="utf-8")
                res = subprocess.run([sys.executable, script, str(src), str(dst)], capture_output=True, text=True, timeout=30)
                self.assertEqual(res.returncode, 2, f"payload {idx}: {res.stdout} {res.stderr}")
                self.assertFalse(dst.exists(), f"picks.json must not be written for bad payload {idx}")
                self.assertNotIn("0.500", res.stdout + res.stderr)


@unittest.skipUnless(HAS_NUMPY, "numpy required for render_batch tests")
class TestEpic128RenderChunksBatched(unittest.TestCase):
    def test_single_load_multi_scene_seed_resume_and_teardown(self) -> None:
        import numpy as np

        rc = _load_module("render_chunks_128", "shared/scripts/narration_render/render_chunks.py")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ref = root / "ref.wav"
            ref.write_bytes(b"RIFF")
            scenes_list = root / "scenes_list.json"
            scenes_list.write_text(
                json.dumps([
                    {"scene": "hook", "chunks": [{"id": "H01", "text": "Opening line."}]},
                    {"scene": "body", "lines": [{"id": "B01", "text": "Middle explanation."}]},
                    {"scene": "cta", "items": [{"id": "C01", "text": "Closing line."}]},
                ]),
                encoding="utf-8",
            )
            scenes_dict = root / "scenes_dict.json"
            scenes_dict.write_text(
                json.dumps({
                    "hook": [{"id": "H01", "text": "Opening line."}],
                    "body": [{"id": "B01", "text": "Middle explanation."}],
                    "cta": [{"id": "C01", "text": "Closing line."}],
                }),
                encoding="utf-8",
            )

            items_a, multi_a = rc.load_items(scenes_path=scenes_list)
            items_b, multi_b = rc.load_items(scenes_path=scenes_dict)
            self.assertTrue(multi_a and multi_b)
            self.assertEqual([x["id"] for x in items_a], ["H01", "B01", "C01"])
            self.assertEqual([x["id"] for x in items_b], ["H01", "B01", "C01"])

            # Duplicate chunk id across scenes is refused
            dup_scenes = root / "dup.json"
            dup_scenes.write_text(json.dumps({"s1": [{"id": "X1", "text": "a"}], "s2": [{"id": "X1", "text": "b"}]}), encoding="utf-8")
            with self.assertRaises(ValueError):
                rc.load_items(scenes_path=dup_scenes)

            # Path-traversal chunk IDs are refused in both load_items() and render_batch()
            for bad_id in ("../escape", "sub/dir", "a..b"):
                bad_scene = root / "bad_id.json"
                bad_scene.write_text(json.dumps({"s1": [{"id": bad_id, "text": "a"}]}), encoding="utf-8")
                with self.assertRaises(ValueError, msg=f"load_items should reject {bad_id!r}"):
                    rc.load_items(scenes_path=bad_scene)
                with self.assertRaises(ValueError, msg=f"render_batch should reject {bad_id!r}"):
                    rc.render_batch([{"id": bad_id, "text": "a"}], [9999], outdir=root / "t_bad", ref=ref, dry_run=True)

            # Unknown --sets in dict --scenes raises ValueError
            with self.assertRaises(ValueError):
                rc.load_items(scenes_path=scenes_dict, sets=["hook", "nonexistent"])

            # 1. Fresh run: 3 scenes x 3 seeds = 9 takes, single load & prepare_conditionals
            events: list[tuple] = []
            seeds = [9999, 1234, 2024]

            class _FakeTTS:
                sr = 16000

                def prepare_conditionals(self, r):
                    events.append(("prepare", r))

                def generate(self, text):
                    events.append(("generate", text))
                    t = np.arange(1600, dtype=np.float32) / self.sr
                    return 0.2 * np.sin(2.0 * math.pi * 220.0 * t)

            load_count = 0
            teardown_calls: list[tuple] = []

            def factory():
                nonlocal load_count
                load_count += 1
                events.append(("load", load_count))
                return _FakeTTS()

            outdir = root / "takes"
            log_path = outdir / "render_log.jsonl"
            res = rc.render_batch(
                items_a,
                seeds,
                outdir=outdir,
                ref=ref,
                device="cpu",
                model_factory=factory,
                seed_fn=lambda s, d: events.append(("seed", s, d)),
                log_path=log_path,
                teardown_fn=lambda m, d: teardown_calls.append((type(m).__name__, d)),
            )
            self.assertEqual(load_count, 1)
            self.assertEqual(sum(1 for e in events if e[0] == "prepare"), 1)
            self.assertEqual(res["rendered"], 9)
            self.assertEqual(res["skipped"], 0)
            self.assertEqual(len(teardown_calls), 1)
            self.assertEqual(len(list(outdir.glob("*.wav"))), 9)

            # Every generate is immediately preceded by deterministic seed call
            gen_indices = [i for i, e in enumerate(events) if e[0] == "generate"]
            self.assertEqual(len(gen_indices), 9)
            expected_seed_seq = seeds * 3
            for gi, exp_seed in zip(gen_indices, expected_seed_seq):
                self.assertEqual(events[gi - 1], ("seed", exp_seed, "cpu"))

            recs = [json.loads(ln) for ln in log_path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(recs), 9)
            self.assertEqual({r["scene"] for r in recs}, {"hook", "body", "cta"})

            # 2. Full resume skips everything without loading the model
            load_count = 0
            teardown_calls.clear()
            res_full_skip = rc.render_batch(
                items_a,
                seeds,
                outdir=outdir,
                ref=ref,
                device="cpu",
                model_factory=factory,
                teardown_fn=lambda m, d: teardown_calls.append((m, d)),
            )
            self.assertEqual(load_count, 0)
            self.assertEqual(res_full_skip["rendered"], 0)
            self.assertEqual(res_full_skip["skipped"], 9)

            # 3. Partial resume skips existing 7, renders only 2 with 1 model load
            (outdir / "H01_s1234.wav").unlink()
            (outdir / "C01_s2024.wav").unlink()
            events.clear()
            res_partial = rc.render_batch(
                items_a,
                seeds,
                outdir=outdir,
                ref=ref,
                device="cpu",
                model_factory=factory,
                seed_fn=lambda s, d: events.append(("seed", s, d)),
                teardown_fn=lambda m, d: teardown_calls.append((type(m).__name__, d)),
            )
            self.assertEqual(load_count, 1)
            self.assertEqual(res_partial["rendered"], 2)
            self.assertEqual(res_partial["skipped"], 7)

            # 4. Teardown runs even when generate raises mid-batch
            (outdir / "B01_s9999.wav").unlink()
            teardown_calls.clear()

            class _BoomTTS(_FakeTTS):
                def generate(self, text):
                    raise RuntimeError("boom during generate")

            with self.assertRaisesRegex(RuntimeError, "boom during generate"):
                rc.render_batch(
                    items_a,
                    seeds,
                    outdir=outdir,
                    ref=ref,
                    device="cpu",
                    model_factory=_BoomTTS,
                    teardown_fn=lambda m, d: teardown_calls.append((type(m).__name__, d)),
                )
            self.assertEqual(teardown_calls, [("_BoomTTS", "cpu")])

            # 5. Corrupt/truncated existing take (H01_s9999.wav) + missing take from step 4 (B01_s9999.wav) are both re-rendered
            corrupt_take = outdir / "H01_s9999.wav"
            corrupt_take.write_bytes(b"TRUNCATED")
            load_count = 0
            res_rerender = rc.render_batch(
                items_a,
                seeds,
                outdir=outdir,
                ref=ref,
                device="cpu",
                model_factory=factory,
                teardown_fn=lambda m, d: teardown_calls.append((type(m).__name__, d)),
            )
            self.assertEqual(res_rerender["rendered"], 2)
            self.assertEqual(res_rerender["skipped"], 7)
            self.assertTrue(rc._is_valid_riff_wav(corrupt_take))
            self.assertTrue(rc._is_valid_riff_wav(outdir / "B01_s9999.wav"))
            self.assertEqual(list(outdir.glob("*.part")), [])

            def _failing_writer(tmp_path, w, sr):
                tmp_path.write_bytes(b"PARTIAL")
                raise OSError("disk full")

            target = outdir / "atomic_target.wav"
            target.write_bytes(b"ORIGINAL_CONTENT")
            with self.assertRaises(OSError):
                rc._write_wav(target, np.zeros(160, dtype=np.float32), 16000, writer_fn=_failing_writer)
            self.assertEqual(target.read_bytes(), b"ORIGINAL_CONTENT")
            self.assertEqual(list(outdir.glob("*.part")), [])

            # Non-finite waveforms (NaN / Inf) are rejected before writing
            for bad_wave in (
                np.array([0.0, float("nan"), 0.1], dtype=np.float32),
                np.array([0.0, float("inf"), 0.1], dtype=np.float32),
            ):
                with self.assertRaises(ValueError):
                    rc._write_wav(outdir / "nonfinite.wav", bad_wave, 16000)
                self.assertFalse((outdir / "nonfinite.wav").exists())

            # 44-byte header-only WAV (0 frames) is NOT considered valid and gets re-rendered on resume
            hdr_only = outdir / "H01_s9999.wav"
            with wave.open(str(hdr_only), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
            self.assertGreaterEqual(hdr_only.stat().st_size, 44)
            self.assertFalse(rc._is_valid_riff_wav(hdr_only))
            res_hdr = rc.render_batch(
                items_a,
                seeds,
                outdir=outdir,
                ref=ref,
                device="cpu",
                model_factory=factory,
                teardown_fn=lambda m, d: teardown_calls.append((type(m).__name__, d)),
            )
            self.assertEqual(res_hdr["rendered"], 1)
            self.assertEqual(res_hdr["skipped"], 8)
            self.assertTrue(rc._is_valid_riff_wav(hdr_only))

            # 6. CLI --scenes + --sets + --dry-run works without loading a model
            cli = subprocess.run(
                [sys.executable, str(NR / "render_chunks.py"), "--scenes", str(scenes_dict), "--sets", "hook,cta", "--outdir", str(outdir), "--ref", str(ref), "--seeds", "9999,1234", "--dry-run"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
            plan = json.loads(cli.stdout)
            self.assertTrue(plan["dry_run"])
            self.assertEqual([c["id"] for c in plan["chunks"]], ["H01", "C01"])
            self.assertEqual([c["scene"] for c in plan["chunks"]], ["hook", "cta"])

            # 7. CLI rejects invalid --seeds and non-list --jobs set with exit code 2
            bad_seed = subprocess.run(
                [sys.executable, str(NR / "render_chunks.py"), "--scenes", str(scenes_dict), "--outdir", str(outdir), "--ref", str(ref), "--seeds", "abc", "--dry-run"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(bad_seed.returncode, 2)
            self.assertIn("invalid --seeds", bad_seed.stderr)

            bad_jobs = root / "bad_jobs.json"
            bad_jobs.write_text(json.dumps({"full": {"not": "a list"}}), encoding="utf-8")
            bad_jobs_cli = subprocess.run(
                [sys.executable, str(NR / "render_chunks.py"), "--jobs", str(bad_jobs), "--set", "full", "--outdir", str(outdir), "--ref", str(ref), "--dry-run"],
                capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(bad_jobs_cli.returncode, 2)
            self.assertIn("must be a list", bad_jobs_cli.stderr)


class TestEpic128AllCallersDelegateAndNoPyAv(unittest.TestCase):
    def test_all_six_whisper_callers_delegate_to_ffmpeg_pcm_without_pyav(self) -> None:
        files = (
            "shared/scripts/ffmpeg_pcm.py",
            "shared/scripts/narration_render/narr_common.py",
            "shared/scripts/narration_render/asr_check.py",
            "shared/scripts/narration_render/final_asr.py",
            "shared/scripts/stage0_preconform.py",
            "skills/transcription/scripts/transcribe.py",
            "skills/word-captions-arabic-english/scripts/transcribe_words.py",
            "skills/anime-portrait-talking-rig/scripts/words.py",
        )
        for rel in files:
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            tree = ast.parse(src, filename=rel)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        self.assertNotEqual(alias.name.split(".")[0], "av", f"PyAV import in {rel}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    self.assertNotEqual(node.module.split(".")[0], "av", f"PyAV import in {rel}")

        # Verify each wrapper delegates directly to ffmpeg_pcm (no duplicate raw ffmpeg decode calls)
        delegators = (
            "shared/scripts/narration_render/narr_common.py",
            "shared/scripts/stage0_preconform.py",
            "skills/transcription/scripts/transcribe.py",
            "skills/word-captions-arabic-english/scripts/transcribe_words.py",
            "skills/anime-portrait-talking-rig/scripts/words.py",
        )
        for rel in delegators:
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("ffmpeg_pcm.decode_audio_16k_mono_f32", src, f"{rel} must delegate to ffmpeg_pcm")
            self.assertNotIn("f32le", src, f"{rel} should not duplicate raw f32le ffmpeg decode")

        # Verify ffmpeg_pcm has no fail-open safety import fallback
        pcm_src = (REPO_ROOT / "shared/scripts/ffmpeg_pcm.py").read_text(encoding="utf-8")
        self.assertNotIn("_check_input_safety = None", pcm_src)
        self.assertIn("from ffmpeg_safe import FFmpegGuardError, check_input_safety", pcm_src)

        # Verify asr_check.py and final_asr.py call nc.load16 into a variable before .transcribe()
        for rel in ("shared/scripts/narration_render/asr_check.py", "shared/scripts/narration_render/final_asr.py"):
            src = (REPO_ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("nc.load16(", src, f"{rel} must call nc.load16")
            self.assertIn(".transcribe(pcm", src, f"{rel} must pass pcm numpy array to .transcribe()")


if __name__ == "__main__":
    unittest.main()
