#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Issue #50: measured ffmpeg ebur128 tests for explicit stereo layout and constant-power mono pan."""
from __future__ import annotations

import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import build_continuous_audio_bus as audio_bus  # noqa: E402
import house_standards  # noqa: E402

HOUSE_VOICE_LUFS = float(house_standards.get("loudness.integrated_lufs"))
HOUSE_TP_MAX = float(house_standards.get("loudness.true_peak_max_dbtp"))
HOUSE_BGM_UNDER_VOICE_LUFS = float(house_standards.get("bgm.under_voice_lufs"))
HOUSE_SR = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
HAS_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))

# Scratch files go under ~/ai/ when writable on a POSIX mount (never mutating global tempfile.tempdir).
def _scratch_tempdir(prefix: str) -> tempfile.TemporaryDirectory[str]:
    if os.environ.get("TMPDIR"):
        return tempfile.TemporaryDirectory(prefix=prefix)
    _scratch = Path.home() / "ai" / "vp-consolidation" / "tmp"
    try:
        _scratch.mkdir(parents=True, exist_ok=True)
        return tempfile.TemporaryDirectory(prefix=prefix, dir=str(_scratch))
    except OSError:
        return tempfile.TemporaryDirectory(prefix=prefix)


def measure_ebur128(path: Path, *, ss: float | None = None, dur: float | None = None) -> tuple[float, float]:
    """Return (integrated_lufs, true_peak_dbtp) from real ffmpeg ebur128."""
    cmd = ["ffmpeg", "-hide_banner", "-nostats"]
    if ss is not None:
        cmd += ["-ss", f"{ss:.3f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"]
    res = subprocess.run(cmd, capture_output=True, text=True, check=True)
    i_matches = re.findall(r"^\s*I:\s*([-+]?\d+(?:\.\d+)?)\s*LUFS", res.stderr, re.M)
    tp_matches = re.findall(r"^\s*Peak:\s*([-+]?\d+(?:\.\d+)?)\s*dBFS", res.stderr, re.M)
    if not i_matches or not tp_matches:
        raise AssertionError(f"Failed to parse ebur128 output for {path}:\n{res.stderr}")
    return float(i_matches[-1]), float(tp_matches[-1])


def lr_difference_rms(path: Path, *, ss: float = 0.0, dur: float | None = None) -> float:
    """Return RMS of (L - R) on a stereo file to verify stereo width is not collapsed to mono."""
    cmd = ["ffmpeg", "-v", "error"]
    if ss > 0.0:
        cmd += ["-ss", f"{ss:.3f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-i", str(path), "-f", "f32le", "-ac", "2", "-ar", str(HOUSE_SR), "-"]
    res = subprocess.run(cmd, capture_output=True, check=True)
    samples = np.frombuffer(res.stdout, dtype=np.float32).reshape(-1, 2)
    diff = samples[:, 0] - samples[:, 1]
    return float(np.sqrt(np.mean(diff * diff)))


def synthesize_mono_tone(path: Path, dur: float, target_lufs: float, *, codec: str = "pcm_f32le") -> float:
    raw = path.with_name(f"_raw_{path.name}")
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"sine=f=300:r={HOUSE_SR}:d={dur:.3f}",
            "-ac", "1", "-ar", str(HOUSE_SR), "-c:a", "pcm_f32le", str(raw),
        ],
        check=True,
    )
    raw_i, _ = measure_ebur128(raw)
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(raw),
            "-af", f"volume={target_lufs - raw_i:.4f}dB",
            "-ac", "1", "-ar", str(HOUSE_SR), "-c:a", codec, str(path),
        ],
        check=True,
    )
    return measure_ebur128(path)[0]


def synthesize_stereo_bed(path: Path, dur: float, target_under_voice_lufs: float) -> float:
    """Create an uncorrelated stereo bed calibrated so its speech-pocket bus output hits target_under_voice_lufs."""
    raw = path.with_name(f"_raw_{path.name}")
    pocket_probe = path.with_name(f"_pocket_{path.name}")
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"sine=f=350:r={HOUSE_SR}:d={dur:.3f}",
            "-f", "lavfi", "-i", f"sine=f=480:r={HOUSE_SR}:d={dur:.3f}",
            "-filter_complex", "[0:a][1:a]amerge=inputs=2[s]",
            "-map", "[s]", "-ac", "2", "-ar", str(HOUSE_SR), "-c:a", "pcm_f32le", str(raw),
        ],
        check=True,
    )
    # Measure exact pocket gain (EQ + 0.22 speech ducking) so raw bed produces target_under_voice_lufs under voice.
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(raw),
            "-af", f"{audio_bus.BGM_POCKET_FILTER},volume={audio_bus.BGM_SPEECH_DUCK}",
            "-ac", "2", "-ar", str(HOUSE_SR), "-c:a", "pcm_f32le", str(pocket_probe),
        ],
        check=True,
    )
    pocket_i, _ = measure_ebur128(pocket_probe)
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error", "-i", str(raw),
            "-af", f"volume={target_under_voice_lufs - pocket_i:.4f}dB",
            "-ac", "2", "-ar", str(HOUSE_SR), "-c:a", "pcm_f32le", str(path),
        ],
        check=True,
    )
    return measure_ebur128(path)[0]


def synthesize_silence(path: Path, dur: float, channels: int) -> None:
    layout = "mono" if channels == 1 else "stereo"
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"anullsrc=r={HOUSE_SR}:cl={layout}:d={dur:.3f}",
            "-ac", str(channels), "-ar", str(HOUSE_SR), "-c:a", "pcm_f32le", str(path),
        ],
        check=True,
    )


class TestAudioBusFilterAndProbe(unittest.TestCase):
    def test_explicit_stereo_layout_filters(self) -> None:
        fc_mono = audio_bus.build_bus_filter_complex(1.0, 7.0, 8.0, voice_channels=1, bgm_channels=2, chime_channels=1)
        expected_pan = f"pan=stereo|c0={audio_bus.CONSTANT_POWER_MONO_SCALE:.6f}*c0|c1={audio_bus.CONSTANT_POWER_MONO_SCALE:.6f}*c0"
        self.assertIn(f"[0:a]{expected_pan},", fc_mono)
        self.assertIn("[1:a]aformat=channel_layouts=stereo,", fc_mono)
        self.assertIn(f"[2:a]{expected_pan},", fc_mono)
        self.assertNotIn("volume=0.707107", fc_mono)

        fc_stereo = audio_bus.build_bus_filter_complex(1.0, 7.0, 8.0, voice_channels=2, bgm_channels=2, chime_channels=2)
        self.assertIn("[0:a]aformat=channel_layouts=stereo,", fc_stereo)
        self.assertIn("[1:a]aformat=channel_layouts=stereo,", fc_stereo)
        self.assertIn("[2:a]aformat=channel_layouts=stereo,", fc_stereo)
        self.assertNotIn("pan=stereo", fc_stereo)

    @unittest.skipUnless(HAS_FFMPEG or os.environ.get("REQUIRE_TOOLS") == "1", "ffmpeg/ffprobe not available")
    def test_probe_audio_channels_raises_on_unreadable_and_reads_real_files(self) -> None:
        with _scratch_tempdir(prefix="vp_pan50_probe_") as td:
            root = Path(td)
            missing = root / "does_not_exist.wav"
            with self.assertRaises(FileNotFoundError):
                audio_bus.probe_audio_channels(str(missing))

            corrupt_wav = root / "corrupt.wav"
            corrupt_wav.write_bytes(b"not a real wav file at all")
            with self.assertRaises(ValueError):
                audio_bus.probe_audio_channels(str(corrupt_wav))

            empty_wav = root / "empty.wav"
            empty_wav.write_bytes(b"")
            with self.assertRaises(ValueError):
                audio_bus.probe_audio_channels(str(empty_wav))

            # Real WAV files: pcm_s16le (stdlib wave path), pcm_f32le (ffprobe fallback path), and stereo.
            mono_s16 = root / "mono_s16.wav"
            mono_f32 = root / "mono_f32.wav"
            stereo_f32 = root / "stereo_f32.wav"
            synthesize_mono_tone(mono_s16, 1.0, HOUSE_VOICE_LUFS, codec="pcm_s16le")
            synthesize_mono_tone(mono_f32, 1.0, HOUSE_VOICE_LUFS, codec="pcm_f32le")
            synthesize_silence(stereo_f32, 1.0, 2)

            self.assertEqual(audio_bus.probe_audio_channels(str(mono_s16)), 1)
            self.assertEqual(audio_bus.probe_audio_channels(str(mono_f32)), 1)
            self.assertEqual(audio_bus.probe_audio_channels(str(stereo_f32)), 2)

            # build_master_bus must propagate the unreadable-file error instead of silently assuming stereo.
            with self.assertRaises(ValueError):
                audio_bus.build_master_bus(
                    str(corrupt_wav), str(stereo_f32), str(mono_f32), str(root / "out.wav"),
                    cold_open_sec=1.0, speech_end_sec=3.0, total_sec=4.0,
                )


@unittest.skipUnless(HAS_FFMPEG or os.environ.get("REQUIRE_TOOLS") == "1", "ffmpeg/ffprobe not available")
class TestAudioBusMeasuredPanLaw50(unittest.TestCase):
    def test_measured_mono_voice_and_stereo_bed_on_bus(self) -> None:
        cold_open = 1.0
        speech_end = 7.0
        total = 8.0
        speech_len = speech_end - cold_open
        measure_ss = cold_open + 0.5
        measure_dur = speech_len - 1.0

        with _scratch_tempdir(prefix="vp_pan50_bus_") as td:
            root = Path(td)
            voice_mono = root / "voice_mono.wav"
            voice_sil = root / "voice_sil_mono.wav"
            bgm_stereo = root / "bgm_stereo.wav"
            bgm_sil = root / "bgm_sil_stereo.wav"
            chime_sil = root / "chime_sil_mono.wav"

            in_voice_lufs = synthesize_mono_tone(voice_mono, speech_len, HOUSE_VOICE_LUFS)
            synthesize_silence(voice_sil, speech_len, 1)
            synthesize_stereo_bed(bgm_stereo, total, HOUSE_BGM_UNDER_VOICE_LUFS)
            synthesize_silence(bgm_sil, total, 2)
            synthesize_silence(chime_sil, 1.0, 1)

            self.assertEqual(audio_bus.probe_audio_channels(str(voice_mono)), 1)
            self.assertEqual(audio_bus.probe_audio_channels(str(bgm_stereo)), 2)
            self.assertAlmostEqual(in_voice_lufs, HOUSE_VOICE_LUFS, delta=0.15)

            fc = audio_bus.build_bus_filter_complex(
                cold_open, speech_end, total, voice_channels=1, bgm_channels=2, chime_channels=1
            )

            # Render voice-only, bed-only, and combined premix through the exact same filter graph
            # WITHOUT forcing -ac 2, proving the graph natively outputs stereo.
            voice_only = root / "premix_voice_only.wav"
            bed_only = root / "premix_bed_only.wav"
            combined_premix = root / "premix_combined.wav"
            for out_path, v_in, b_in in (
                (voice_only, voice_mono, bgm_sil),
                (bed_only, voice_sil, bgm_stereo),
                (combined_premix, voice_mono, bgm_stereo),
            ):
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-v", "error",
                        "-i", str(v_in), "-i", str(b_in), "-i", str(chime_sil),
                        "-filter_complex", fc, "-map", "[out]", "-t", str(total),
                        "-ar", str(HOUSE_SR), "-acodec", "pcm_f32le", str(out_path),
                    ],
                    check=True,
                )

            self.assertEqual(audio_bus.probe_audio_channels(str(voice_only)), 2)
            self.assertEqual(audio_bus.probe_audio_channels(str(bed_only)), 2)

            voice_lufs, _ = measure_ebur128(voice_only, ss=measure_ss, dur=measure_dur)
            bed_lufs, _ = measure_ebur128(bed_only, ss=measure_ss, dur=measure_dur)
            bed_lr_rms = lr_difference_rms(bed_only, ss=measure_ss, dur=measure_dur)

            # Voice lands at house loudness.integrated_lufs (NOT ~3 dB low from double attenuation).
            self.assertLessEqual(abs(voice_lufs - HOUSE_VOICE_LUFS), 0.5, f"voice={voice_lufs} vs {HOUSE_VOICE_LUFS}")
            self.assertGreater(voice_lufs, HOUSE_VOICE_LUFS - 1.5, f"voice looks double-attenuated: {voice_lufs}")
            # Stereo BGM bed lands at house bgm.under_voice_lufs and retains stereo separation.
            self.assertLessEqual(
                abs(bed_lufs - HOUSE_BGM_UNDER_VOICE_LUFS), 0.5,
                f"bed={bed_lufs} vs {HOUSE_BGM_UNDER_VOICE_LUFS}",
            )
            self.assertGreater(bed_lr_rms, 0.01, f"stereo BGM bed was collapsed to mono (L-R rms={bed_lr_rms})")

            # Full build_master_bus end-to-end check on the same stems.
            master_wav = root / "master_bus.wav"
            rep = audio_bus.build_master_bus(
                str(voice_mono), str(bgm_stereo), str(chime_sil), str(master_wav),
                cold_open_sec=cold_open, speech_end_sec=speech_end, total_sec=total,
            )
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["voiceChannels"], 1)
            self.assertEqual(rep["bgmChannels"], 2)
            self.assertAlmostEqual(rep["voicePanScale"], round(1.0 / math.sqrt(2.0), 6), places=6)

            master_i, master_tp = measure_ebur128(master_wav)
            premix_all_i, _ = measure_ebur128(combined_premix)
            self.assertLessEqual(abs(master_i - HOUSE_VOICE_LUFS), 0.5, f"master_i={master_i} vs {HOUSE_VOICE_LUFS}")
            self.assertLessEqual(master_tp, HOUSE_TP_MAX, f"master_tp={master_tp} > {HOUSE_TP_MAX}")
            # Even after linear mastering gain, both stems stay within 0.5 LU of their house targets.
            master_gain_db = master_i - premix_all_i
            self.assertLessEqual(abs((voice_lufs + master_gain_db) - HOUSE_VOICE_LUFS), 0.5)
            self.assertLessEqual(abs((bed_lufs + master_gain_db) - HOUSE_BGM_UNDER_VOICE_LUFS), 0.5)

            # Contrast with the old PR #55 double-attenuation pattern (volume=0.707107 before amix, no explicit pan):
            # prove this fixture catches both the -3 LU voice drop and the stereo->mono BGM collapse.
            pr55_fc = fc.replace(
                audio_bus.build_stereo_layout_filter(1), f"volume={audio_bus.CONSTANT_POWER_MONO_SCALE:.6f}"
            ).replace("aformat=channel_layouts=stereo,", "")
            pr55_voice = root / "pr55_voice_only.wav"
            pr55_bed = root / "pr55_bed_only.wav"
            for out_path, v_in, b_in in (
                (pr55_voice, voice_mono, bgm_sil),
                (pr55_bed, voice_sil, bgm_stereo),
            ):
                subprocess.run(
                    [
                        "ffmpeg", "-y", "-v", "error",
                        "-i", str(v_in), "-i", str(b_in), "-i", str(chime_sil),
                        "-filter_complex", pr55_fc, "-map", "[out]", "-t", str(total),
                        "-ar", str(HOUSE_SR), "-ac", "2", "-acodec", "pcm_f32le", str(out_path),
                    ],
                    check=True,
                )
            pr55_voice_lufs, _ = measure_ebur128(pr55_voice, ss=measure_ss, dur=measure_dur)
            pr55_bed_lufs, _ = measure_ebur128(pr55_bed, ss=measure_ss, dur=measure_dur)
            pr55_bed_lr_rms = lr_difference_rms(pr55_bed, ss=measure_ss, dur=measure_dur)

            self.assertLess(pr55_voice_lufs, HOUSE_VOICE_LUFS - 2.5, f"expected PR #55 voice ~3 dB low, got {pr55_voice_lufs}")
            self.assertGreater(voice_lufs - pr55_voice_lufs, 2.5)
            self.assertLess(pr55_bed_lufs, HOUSE_BGM_UNDER_VOICE_LUFS - 2.5, f"expected PR #55 bed ~3 dB low, got {pr55_bed_lufs}")
            self.assertLess(pr55_bed_lr_rms, 1e-5, f"expected PR #55 to collapse bed to mono, got L-R rms={pr55_bed_lr_rms}")

    def test_measured_mono_chime_lands_at_its_input_level(self) -> None:
        """The chime pan is checked on a real tone (not only as a filter string): constant power keeps it at its input LUFS."""
        cold_open, speech_end, total = 1.0, 7.0, 8.0
        with _scratch_tempdir(prefix="vp_pan50_chime_") as td:
            root = Path(td)
            chime = root / "chime_mono.wav"
            voice_sil = root / "voice_sil.wav"
            bgm_sil = root / "bgm_sil.wav"
            in_lufs = synthesize_mono_tone(chime, 1.0, HOUSE_VOICE_LUFS)
            synthesize_silence(voice_sil, speech_end - cold_open, 1)
            synthesize_silence(bgm_sil, total, 2)
            fc = audio_bus.build_bus_filter_complex(
                cold_open, speech_end, total, voice_channels=1, bgm_channels=2, chime_channels=1
            )
            out = root / "chime_only.wav"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-i", str(voice_sil), "-i", str(bgm_sil), "-i", str(chime),
                    "-filter_complex", fc, "-map", "[out]", "-t", str(total),
                    "-ar", str(HOUSE_SR), "-acodec", "pcm_f32le", str(out),
                ],
                check=True,
            )
            self.assertEqual(audio_bus.probe_audio_channels(str(out)), 2)
            chime_lufs, _ = measure_ebur128(out, ss=speech_end + 0.1, dur=0.8)
            self.assertLessEqual(abs(chime_lufs - in_lufs), 0.5, f"chime={chime_lufs} vs input {in_lufs}")
            self.assertGreater(chime_lufs, in_lufs - 1.5, f"chime looks double-attenuated: {chime_lufs}")

    def test_stereo_voice_passes_unchanged_at_house_voice_level(self) -> None:
        cold_open = 1.0
        speech_end = 7.0
        total = 8.0
        speech_len = speech_end - cold_open
        measure_ss = cold_open + 0.5
        measure_dur = speech_len - 1.0

        with _scratch_tempdir(prefix="vp_pan50_stereo_") as td:
            root = Path(td)
            voice_raw = root / "voice_st_raw.wav"
            voice_stereo = root / "voice_stereo.wav"
            bgm_sil = root / "bgm_sil.wav"
            chime_sil = root / "chime_sil.wav"

            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-f", "lavfi", "-i", f"sine=f=300:r={HOUSE_SR}:d={speech_len:.3f}",
                    "-ac", "2", "-ar", str(HOUSE_SR), "-c:a", "pcm_f32le", str(voice_raw),
                ],
                check=True,
            )
            raw_i, _ = measure_ebur128(voice_raw)
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error", "-i", str(voice_raw),
                    "-af", f"volume={HOUSE_VOICE_LUFS - raw_i:.4f}dB",
                    "-ac", "2", "-ar", str(HOUSE_SR), "-c:a", "pcm_f32le", str(voice_stereo),
                ],
                check=True,
            )
            synthesize_silence(bgm_sil, total, 2)
            synthesize_silence(chime_sil, 1.0, 2)

            fc = audio_bus.build_bus_filter_complex(
                cold_open, speech_end, total, voice_channels=2, bgm_channels=2, chime_channels=2
            )
            out_wav = root / "stereo_voice_only.wav"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-v", "error",
                    "-i", str(voice_stereo), "-i", str(bgm_sil), "-i", str(chime_sil),
                    "-filter_complex", fc, "-map", "[out]", "-t", str(total),
                    "-ar", str(HOUSE_SR), "-acodec", "pcm_f32le", str(out_wav),
                ],
                check=True,
            )
            stereo_voice_lufs, _ = measure_ebur128(out_wav, ss=measure_ss, dur=measure_dur)
            self.assertLessEqual(
                abs(stereo_voice_lufs - HOUSE_VOICE_LUFS), 0.5,
                f"stereo voice={stereo_voice_lufs} vs {HOUSE_VOICE_LUFS}",
            )


if __name__ == "__main__":
    unittest.main()
