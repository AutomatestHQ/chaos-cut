#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for Qwen4 host co-existence and voice-envbing lessons."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
try:
    import scipy.signal as _ss  # noqa: F401
    import soundfile as sf
    _HAS_AUDIO_DEPS = True
except ImportError:
    sf = None
    _HAS_AUDIO_DEPS = False

sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # noqa: E402  private brand overlay fallback

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts"))
sys.path.insert(0, str(REPO_ROOT / "shared" / "scripts" / "english_dub_chain"))
sys.path.insert(0, str(REPO_ROOT / "skills" / "tts-voice-clone-ab-tuning" / "scripts"))

import dub_prep  # noqa: E402
import house_standards  # noqa: E402
if _HAS_AUDIO_DEPS:
    import audio_qa  # noqa: E402


def _pink_bed(n: int, sr: int = 24000, db: float = -58.0, seed: int = 20261206) -> np.ndarray:
    rng = np.random.default_rng(seed)
    sp = np.fft.rfft(rng.standard_normal(n))
    fq = np.fft.rfftfreq(n, 1.0 / sr)
    fq[0] = 1.0
    sp *= 1.0 / np.sqrt(fq)
    sp[fq < 80] = 0
    sp[fq > 7500] *= np.exp(-(fq[fq > 7500] - 7500) / 1500)
    bed = np.fft.irfft(sp, n).astype(np.float32)
    rms = np.sqrt((bed ** 2).mean()) + 1e-9
    return bed * (10.0 ** ((db - 20.0 * np.log10(rms)) / 20.0))


class TestQwen4Coexistence(unittest.TestCase):
    def test_house_keys_and_docs_present(self) -> None:
        lc = house_standards.get("workstation.llama_coder")
        self.assertEqual(lc["port"], 18080)
        self.assertEqual(lc["reserved_demo_port"], 8080)
        self.assertEqual(lc["ctx"], 65536)
        self.assertEqual(lc["n_cpu_moe"], 38)
        self.assertEqual(lc["cache_ram_mib"], 2048)
        self.assertEqual(lc["threads"], 7)
        self.assertEqual(lc["start_limit_burst"], 3)
        self.assertEqual(lc["start_limit_interval_s"], 300)

        coex = REPO_ROOT / "skills/gpu-job-on-shared-workstation/references/qwen4-host-coexistence.md"
        self.assertTrue(coex.is_file())
        txt = coex.read_text(encoding="utf-8")
        for needle in ("LLAMA_ARG_CACHE_RAM=2048", "--no-mmap", "--mlock", "StartLimitBurst", "chaosengine-stores.service"):
            self.assertIn(needle, txt)
        self.assertIn("workstation.llama_coder", (REPO_ROOT / "cards/aspects/thermal-gpu-session.md").read_text(encoding="utf-8"))
        self.assertIn("qwen4-host-coexistence.md", (REPO_ROOT / "skills/workstation-gpu-session/SKILL.md").read_text(encoding="utf-8"))

    def test_workstation_focus_desktop_dry_run_and_protection(self) -> None:
        script = REPO_ROOT / "shared/scripts/workstation_focus_desktop.sh"
        subprocess.run(["bash", "-n", str(script)], check=True)

        bad = subprocess.run(["bash", str(script), "--bogus"], capture_output=True, text=True)
        self.assertEqual(bad.returncode, 2)

        env = os.environ.copy()
        env["WORKSTATION_FOCUS_PIDS"] = "424242"
        env["WORKSTATION_FOCUS_FAKE_CMD"] = "/opt/zoom/zoom"
        ok = subprocess.run(["bash", str(script), "--dry-run"], env=env, capture_output=True, text=True, check=True)
        self.assertIn("dry-run targeted=1 skipped=0", ok.stdout)

        for protected in ("/usr/bin/llama-server --port 18080", "/opt/Grok Bot/grok-bot", "/usr/bin/gpuwatch"):
            env["WORKSTATION_FOCUS_FAKE_CMD"] = protected
            sk = subprocess.run(["bash", str(script), "--dry-run"], env=env, capture_output=True, text=True, check=True)
            self.assertIn("dry-run targeted=0 skipped=1", sk.stdout, protected)


@unittest.skipUnless(_HAS_AUDIO_DEPS or os.environ.get("REQUIRE_TOOLS") == "1", "scipy/soundfile not installed")
class TestCourseDubAudioQA(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.sr = 24000

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _base_mix(self) -> np.ndarray:
        n = int(2.0 * self.sr)
        sig = _pink_bed(n, self.sr, -58.0)
        t = np.arange(n) / self.sr
        mask = (t >= 0.25) & (t <= 1.50)
        sig[mask] += (0.08 * np.sin(2.0 * np.pi * 220.0 * t[mask])).astype(np.float32)
        return sig

    def test_clean_pink_bed_passes_strict(self) -> None:
        wav = self.d / "clean.wav"
        sf.write(wav, self._base_mix(), self.sr)
        rep = audio_qa.check_file(wav, lead_s=0.25, tail_s=0.50)
        self.assertTrue(rep["passed"], rep)
        self.assertEqual(rep["glitches"], [])
        self.assertEqual(rep["gap_bed"]["digital_zero_frames"], 0)
        self.assertEqual(rep["gap_bed"]["burst_frames"], [])

        r = subprocess.run(
            [sys.executable, str(REPO_ROOT / "shared/scripts/english_dub_chain/chain_audio.py"),
             "qa", str(wav), "--lead", "0.25", "--tail", "0.50", "--strict", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(json.loads(r.stdout)["passed"])

    def test_hf_click_fails_strict(self) -> None:
        sig = self._base_mix()
        idx = int(0.80 * self.sr)
        t = np.arange(48) / self.sr
        sig[idx:idx + 48] += (0.35 * np.sin(2.0 * np.pi * 8500.0 * t)).astype(np.float32)
        wav = self.d / "click.wav"
        sf.write(wav, sig, self.sr)
        rep = audio_qa.check_file(wav, lead_s=0.25, tail_s=0.50)
        self.assertFalse(rep["passed"])
        self.assertGreaterEqual(len(rep["glitches"]), 1)
        r_fail = subprocess.run(
            [sys.executable, str(REPO_ROOT / "shared/scripts/english_dub_chain/audio_qa.py"),
             str(wav), "--lead", "0.25", "--tail", "0.50", "--strict", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(r_fail.returncode, 1, r_fail.stderr)

    def test_gap_burst_and_digital_zero_fail(self) -> None:
        sig_burst = self._base_mix()
        t = np.arange(int(0.10 * self.sr)) / self.sr
        sig_burst[int(0.05 * self.sr):int(0.15 * self.sr)] += (0.04 * np.sin(2.0 * np.pi * 400.0 * t)).astype(np.float32)
        wav_burst = self.d / "burst.wav"
        sf.write(wav_burst, sig_burst, self.sr)
        rep_b = audio_qa.check_file(wav_burst, lead_s=0.25, tail_s=0.50)
        self.assertFalse(rep_b["passed"])
        self.assertGreater(len(rep_b["gap_bed"]["burst_frames"]), 0)

        sig_zero = self._base_mix()
        sig_zero[:int(0.20 * self.sr)] = 0.0
        wav_zero = self.d / "zero.wav"
        sf.write(wav_zero, sig_zero, self.sr)
        rep_z = audio_qa.check_file(wav_zero, lead_s=0.25, tail_s=0.50)
        self.assertFalse(rep_z["passed"])
        self.assertGreater(rep_z["gap_bed"]["digital_zero_frames"], 0)

    def test_spans_json_and_tiny_wav_safety(self) -> None:
        wav = self.d / "clean_spans.wav"
        sf.write(wav, self._base_mix(), self.sr)
        for name, payload in (
            ("table.json", {"table": [{"en_onset_s": 0.25, "en_dur_s": 1.25}]}),
            ("spans.json", {"spans": [{"start": 0.25, "end": 1.50}]}),
        ):
            sp = self.d / name
            sp.write_text(json.dumps(payload), encoding="utf-8")
            rep = audio_qa.check_file(wav, spans_json=sp)
            self.assertTrue(rep["passed"], (name, rep))

        tiny = self.d / "tiny.wav"
        sf.write(tiny, np.zeros(10, dtype=np.float32), self.sr)
        self.assertEqual(audio_qa.detect_glitches(np.zeros(10, dtype=np.float32), self.sr), [])
        rep_tiny = audio_qa.check_file(tiny)
        self.assertTrue(rep_tiny["passed"])


class TestCourseDubPrepAndDocs(unittest.TestCase):
    def test_baseline_wd2_template_and_lexicon(self) -> None:
        preset = json.loads((REPO_ROOT / "skills/tts-voice-clone-ab-tuning/templates/baseline-wd2.example.json").read_text(encoding="utf-8"))
        self.assertFalse(preset["model"]["flash_attn"])
        self.assertEqual(preset["model"]["attn_implementation"], "sdpa")
        self.assertFalse(preset["voice"]["x_vector_only_mode"])
        self.assertEqual(preset["decode"]["chunk_size"], 60)
        self.assertEqual(preset["decode"]["left_context_size"], 50)
        self.assertIn("chunked_decode", preset["decode"]["how"])

        entries = dub_prep.load_lexicon(REPO_ROOT / "skills/tts-voice-clone-ab-tuning/templates/lexicon.example.tsv")
        out = dub_prep.apply_lexicon(
            "Use Selenium with ChromeDriver, JUnit, Allure, and pom.xml on localhost.",
            entries,
        )
        self.assertIn("Selenium", out)
        self.assertIn("Allure", out)
        self.assertIn("Chrome Driver", out)
        self.assertIn("Jay Unit", out)
        self.assertIn("pom dot X M L", out)
        self.assertIn("local host", out)
        # Boundary guard: must not rewrite partial identifier matches
        self.assertEqual(dub_prep.apply_lexicon("myChromeDriver2", entries), "myChromeDriver2")
        # Single-pass guard: replacement output of A must not trigger replacement of B
        no_cascade = dub_prep.apply_lexicon("A B", [("A", "B"), ("B", "C")])
        self.assertEqual(no_cascade, "B C")
        cli_out = subprocess.run(
            [sys.executable, str(REPO_ROOT / "skills/tts-voice-clone-ab-tuning/scripts/dub_prep.py"),
             "max-dur", "--start", "2.0", "--slot-end", "5.0"],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(cli_out.stdout.strip(), "3.4")

    def test_slot_max_dur_and_pause_boundary(self) -> None:
        # start=2.0, slot_end=5.0, early=0.50 -> earliest=1.50, latest=4.90 -> 3.40 s
        self.assertEqual(dub_prep.slot_max_dur_s(2.0, 5.0), 3.4)
        # previous line ends at 1.80 + 0.12 gap = 1.92 > 1.50 -> latest 4.90 - 1.92 = 2.98 s
        self.assertEqual(dub_prep.slot_max_dur_s(2.0, 5.0, prev_end_s=1.80), 2.98)
        # impossible slot clamps to 0.0
        self.assertEqual(dub_prep.slot_max_dur_s(2.0, 2.0, prev_end_s=2.5), 0.0)

        # pick_best_take teaching pause boundary: 0.99 s eligible, 1.00 s artifact
        takes = {"takes": [
            {"id": 1, "seed": 10, "wav": "ok.wav", "dur_s": 2.5, "max_dur_s": 2.98, "wer": 0.0, "ecapa": 0.7, "max_internal_silence_s": 0.99},
            {"id": 1, "seed": 20, "wav": "bad.wav", "dur_s": 2.5, "max_dur_s": 2.98, "wer": 0.0, "ecapa": 0.99, "max_internal_silence_s": 1.00},
        ]}
        with tempfile.TemporaryDirectory() as td:
            src, dst = Path(td) / "takes.json", Path(td) / "picks.json"
            src.write_text(json.dumps(takes), encoding="utf-8")
            subprocess.run(
                [sys.executable, str(REPO_ROOT / "skills/tts-voice-clone-ab-tuning/scripts/pick_best_take.py"), str(src), str(dst)],
                check=True, capture_output=True,
            )
            pick = json.loads(dst.read_text(encoding="utf-8"))["picks"][0]
        self.assertEqual(pick["seed"], 10)
        self.assertTrue(pick["eligible"])

    def test_asr_bakeoff_evidence_in_overlay(self) -> None:
        """The bake-off evidence file moved to the private brand overlay; skips only when absent."""
        bakeoff = overlay_path("skills/subtitle-asr-draft/references/course-dub-asr-bakeoff-2026-12-06.md")
        self.assertTrue(bakeoff.is_file())
        self.assertIn("Seif-Eldeen", bakeoff.read_text(encoding="utf-8"))

    def test_asr_bakeoff_and_mix_croak_lessons_linked(self) -> None:
        skill = (REPO_ROOT / "skills/subtitle-asr-draft/SKILL.md").read_text(encoding="utf-8")
        self.assertIn("Whisper", skill)
        # Link check: the public skill must still point readers at the bake-off notes.
        self.assertTrue(
            "course-dub-asr-bakeoff-2026-12-06.md" in skill or "bakeoff notes live in the private brand overlay" in skill,
            "subtitle-asr-draft/SKILL.md no longer links or points to the ASR bake-off notes",
        )
        self.assertIn("0.18 s croak", (REPO_ROOT / "skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
