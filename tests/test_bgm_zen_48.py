#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for Issue #48 review fixes (PR #55 slice S1b): Cybernetic Zen BGM engine and pack validator."""
from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import check_bgm_stems  # noqa: E402
import generate_cybernetic_zen_bgm as bgm  # noqa: E402
import house_standards  # noqa: E402
import validate_episode_pack_completeness as pack_val  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

HAS_FFMPEG = shutil.which("ffmpeg") is not None
HAS_FFPROBE = shutil.which("ffprobe") is not None


def _make_calibrated_tone(out_wav: Path, target_lufs: float, duration_s: float = 2.0) -> None:
    """Generate a short stereo 440 Hz tone calibrated with ffmpeg lavfi to target_lufs."""
    sr = int(house_standards.get("qa_thresholds.audio_sample_rate_hz"))
    raw = out_wav.with_name(out_wav.stem + "_raw.wav")
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate={sr}:duration={duration_s}",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(raw),
        ],
        check=True,
    )
    measured = check_bgm_stems.measure_ebur128(raw)["integrated_lufs"]
    gain_db = target_lufs - measured
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-v",
            "error",
            "-i",
            str(raw),
            "-af",
            f"volume={gain_db:.3f}dB",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ],
        check=True,
    )
    raw.unlink(missing_ok=True)


def _write_rgba_png(path: Path, size: tuple[int, int]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGBA", size, (10, 20, 30, 255)).save(path)


class TestCheckBgmStemsItem11(unittest.TestCase):
    def test_qa_yaml_uses_real_stem_checker_not_dry_run(self) -> None:
        qa_text = (overlay_path("skills/automatest-bgm-composer/qa.yaml")).read_text(encoding="utf-8")
        self.assertIn("shared/scripts/check_bgm_stems.py", qa_text)
        self.assertNotIn("--dry-run", qa_text)

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg not installed on PATH")
    def test_on_target_stem_passes_and_3lu_hot_stem_fails(self) -> None:
        short_target = float(house_standards.get("bgm.under_voice_lufs"))
        long_target = float(house_standards.get("bgm.long_dialogue.bgm_stem_lufs"))
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ok_short = root / "short_ok.wav"
            hot_short = root / "short_hot.wav"
            ok_long = root / "long_ok.wav"
            hot_long = root / "long_hot.wav"

            _make_calibrated_tone(ok_short, short_target)
            _make_calibrated_tone(hot_short, short_target + 3.0)
            _make_calibrated_tone(ok_long, long_target)
            _make_calibrated_tone(hot_long, long_target + 3.0)

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc_ok = check_bgm_stems.main([str(ok_short), "--json"])
            self.assertEqual(rc_ok, 0, out.getvalue())
            rep_ok = json.loads(out.getvalue())
            self.assertTrue(rep_ok["ok"])

            out_hot = io.StringIO()
            with contextlib.redirect_stdout(out_hot):
                rc_hot = check_bgm_stems.main([str(hot_short), "--json"])
            self.assertEqual(rc_hot, 1, out_hot.getvalue())
            rep_hot = json.loads(out_hot.getvalue())
            self.assertFalse(rep_hot["ok"])
            self.assertTrue(any("integrated loudness" in e for e in rep_hot["results"][0]["errors"]))

            out_long = io.StringIO()
            with contextlib.redirect_stdout(out_long):
                rc_long_ok = check_bgm_stems.main(["--long-dialogue", str(ok_long), "--json"])
            self.assertEqual(rc_long_ok, 0, out_long.getvalue())

            out_long_hot = io.StringIO()
            with contextlib.redirect_stdout(out_long_hot):
                rc_long_hot = check_bgm_stems.main(["--long-dialogue", str(hot_long), "--json"])
            self.assertEqual(rc_long_hot, 1, out_long_hot.getvalue())

    def test_true_peak_violation_fails_check_stem(self) -> None:
        target = float(house_standards.get("bgm.under_voice_lufs"))
        tp_max = float(house_standards.get("loudness.true_peak_max_dbtp"))
        fake_stderr = (
            "[Parsed_ebur128_0] Summary:\n"
            f"  Integrated loudness:\n    I:         {target:.1f} LUFS\n"
            f"  True peak:\n    Peak:      {tp_max + 1.0:.1f} dBFS\n"
        )
        with tempfile.TemporaryDirectory() as td:
            stem = Path(td) / "tp_hot.wav"
            stem.write_bytes(b"RIFF")
            fake_proc = subprocess.CompletedProcess(args=["ffmpeg"], returncode=0, stdout="", stderr=fake_stderr)
            with mock.patch("check_bgm_stems.subprocess.run", return_value=fake_proc):
                rep = check_bgm_stems.check_stem(stem)
            self.assertFalse(rep["ok"])
            self.assertTrue(any("true peak" in e for e in rep["errors"]))


class TestPass1ParseFailureAndPass3VerificationItems12And13(unittest.TestCase):
    def test_pass1_missing_integrated_lufs_raises_no_fallback(self) -> None:
        target = float(house_standards.get("bgm.under_voice_lufs"))
        with tempfile.TemporaryDirectory() as td:
            in_wav = Path(td) / "in.wav"
            out_wav = Path(td) / "out.wav"
            in_wav.write_bytes(b"RIFF")
            bad_p1 = subprocess.CompletedProcess(
                args=["ffmpeg"],
                returncode=0,
                stdout="",
                stderr="[Parsed_ebur128_0] Summary:\n  Integrated loudness:\n    I:         -inf LUFS\n",
            )
            with mock.patch("generate_cybernetic_zen_bgm.subprocess.run", return_value=bad_p1):
                with self.assertRaises(RuntimeError) as ctx:
                    bgm.master_two_pass_linear(in_wav, out_wav, target, "anull")
            self.assertIn("I:", str(ctx.exception))

            # CLI also exits non-zero on pass 1 parse failure
            with (
                mock.patch("generate_cybernetic_zen_bgm.synthesize_cybernetic_zen", return_value=bgm.synthesize_cybernetic_zen(duration_s=0.1, sr=16000)),
                mock.patch("generate_cybernetic_zen_bgm.subprocess.run", return_value=bad_p1),
                contextlib.redirect_stderr(io.StringIO()) as err_buf,
            ):
                rc = bgm.main(["--out-dir", td, "--short-duration-s", "4.0", "--full-duration-s", "6.0", "--skip-mp4"])
            self.assertNotEqual(rc, 0)
            self.assertIn("I:", err_buf.getvalue())

    def test_pass3_miss_raises_on_lufs_or_true_peak(self) -> None:
        target = float(house_standards.get("bgm.under_voice_lufs"))
        tol = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
        tp_max = float(house_standards.get("loudness.true_peak_max_dbtp"))
        p1_ok = subprocess.CompletedProcess(
            args=["ffmpeg"],
            returncode=0,
            stdout="",
            stderr="Summary:\n  I:         -20.0 LUFS\n  Peak:      -8.0 dBFS\n",
        )
        p2_ok = subprocess.CompletedProcess(args=["ffmpeg"], returncode=0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as td:
            in_wav = Path(td) / "in.wav"
            out_wav = Path(td) / "out.wav"
            in_wav.write_bytes(b"RIFF")

            p3_bad_lufs = subprocess.CompletedProcess(
                args=["ffmpeg"],
                returncode=0,
                stdout="",
                stderr=f"Summary:\n  I:         {target + tol + 1.5:.2f} LUFS\n  Peak:      -10.0 dBFS\n",
            )
            with mock.patch("generate_cybernetic_zen_bgm.subprocess.run", side_effect=[p1_ok, p2_ok, p3_bad_lufs]):
                with self.assertRaises(RuntimeError) as ctx:
                    bgm.master_two_pass_linear(in_wav, out_wav, target, "anull")
            self.assertIn("Pass 3 verification failed", str(ctx.exception))

            p3_bad_tp = subprocess.CompletedProcess(
                args=["ffmpeg"],
                returncode=0,
                stdout="",
                stderr=f"Summary:\n  I:         {target:.2f} LUFS\n  Peak:      {tp_max + 0.8:.2f} dBFS\n",
            )
            with mock.patch("generate_cybernetic_zen_bgm.subprocess.run", side_effect=[p1_ok, p2_ok, p3_bad_tp]):
                with self.assertRaises(RuntimeError) as ctx2:
                    bgm.master_two_pass_linear(in_wav, out_wav, target, "anull")
            self.assertIn("true_peak_max_dbtp", str(ctx2.exception))

    @unittest.skipUnless(HAS_FFMPEG, "ffmpeg not installed on PATH")
    def test_pass3_real_ffmpeg_mastering_verifies_and_returns_measurements(self) -> None:
        target = float(house_standards.get("bgm.under_voice_lufs"))
        tol = float(house_standards.get("qa_thresholds.loudness_tol_lu"))
        tp_max = float(house_standards.get("loudness.true_peak_max_dbtp"))
        hpf = int(house_standards.get("bgm.highpass_hz"))
        pocket = str(house_standards.get("bgm.vocal_pocket_eq"))

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            raw_wav = root / "raw.wav"
            out_wav = root / "short.wav"
            stereo = bgm.synthesize_cybernetic_zen(duration_s=3.5, archetype="crystalline-pipeline")
            bgm.write_stereo_wav(raw_wav, stereo)

            pre_af = f"atrim=0:3.00,afade=t=out:st=1.30:d=1.60,highpass=f={hpf},{pocket}"
            res = bgm.master_two_pass_linear(raw_wav, out_wav, target, pre_af)
            self.assertTrue(res["verified"])
            self.assertLessEqual(abs(res["measured_lufs"] - target), tol)
            self.assertLessEqual(res["true_peak_dbtp"], tp_max)
            self.assertEqual(check_bgm_stems.main([str(out_wav)]), 0)


class TestDurationsCodecChordsAndDocsItems14To17And19(unittest.TestCase):
    def test_missing_durations_without_timeline_fails(self) -> None:
        with tempfile.TemporaryDirectory() as td, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                bgm.main(["--out-dir", td, "--dry-run"])
            self.assertNotEqual(ctx.exception.code, 0)

    def test_timeline_json_provides_durations_and_house_fades(self) -> None:
        short_off = float(house_standards.get("bgm.fade_out.short_start_offset_s"))
        short_fd = float(house_standards.get("bgm.fade_out.short_duration_s"))
        full_off = float(house_standards.get("bgm.fade_out.full_start_offset_s"))
        full_fd = float(house_standards.get("bgm.fade_out.full_duration_s"))

        with tempfile.TemporaryDirectory() as td:
            tl = Path(td) / "timeline.json"
            tl.write_text(json.dumps({"short_duration_s": 31.0, "full_duration_s": 62.0}), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                rc = bgm.main(["--out-dir", td, "--timeline", str(tl), "--dry-run"])
            self.assertEqual(rc, 0)
            rep = json.loads(out.getvalue())
            self.assertEqual(rep["lyria"]["duration_s"], 31.0)
            self.assertIn(f"st={31.0 - short_off:.2f}:d={short_fd:.2f}", rep["short_master"]["pre_af"])
            self.assertIn(f"st={62.0 - full_off:.2f}:d={full_fd:.2f}", rep["long_master"]["pre_af"])

            tl_voice = Path(td) / "voice_timeline.json"
            tl_voice.write_text(json.dumps({"voice_duration_s": 28.5}), encoding="utf-8")
            s_dur, f_dur = bgm.load_timeline_durations(tl_voice)
            self.assertEqual((s_dur, f_dur), (28.5, 28.5))

    def test_mp4_export_and_master_both_use_house_encode_final_audio_and_no_205_floor(self) -> None:
        expected_codec = bgm.final_audio_codec_args()
        tail_pad = float(house_standards.get("bgm.fade_out.tail_pad_s"))
        short_target = float(house_standards.get("bgm.under_voice_lufs"))
        long_target = float(house_standards.get("bgm.long_dialogue.bgm_stem_lufs"))

        recorded_cmds: list[list[str]] = []
        synth_durations: list[float] = []
        real_synth = bgm.synthesize_cybernetic_zen

        def fake_synth(duration_s: float, bpm=None, archetype="crystalline-pipeline", sr=None):
            synth_durations.append(duration_s)
            return real_synth(duration_s=0.1, bpm=bpm, archetype=archetype, sr=16000)

        def fake_run(cmd, *args, **kwargs):
            recorded_cmds.append(list(cmd))
            if "-af" in cmd:
                af = cmd[cmd.index("-af") + 1]
                tgt = long_target if "highpass=f=160" in af or "bgm_full" in str(cmd) else short_target
                if "ebur128" in af:
                    return subprocess.CompletedProcess(
                        cmd,
                        0,
                        "",
                        f"Summary:\n  I:         {tgt:.2f} LUFS\n  Peak:      -12.0 dBFS\n",
                    )
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch("generate_cybernetic_zen_bgm.synthesize_cybernetic_zen", side_effect=fake_synth),
                mock.patch("generate_cybernetic_zen_bgm.subprocess.run", side_effect=fake_run),
            ):
                rc = bgm.main(["--out-dir", td, "--short-duration-s", "12.0", "--full-duration-s", "20.0"])
            self.assertEqual(rc, 0)

            # Also check master_two_pass_linear non-WAV (.mp4) codec flags
            mp4_out = Path(td) / "master_check.mp4"
            raw_in = Path(td) / "glass_and_gravity.wav"
            with mock.patch("generate_cybernetic_zen_bgm.subprocess.run", side_effect=fake_run):
                bgm.master_two_pass_linear(raw_in, mp4_out, short_target, "anull")

        self.assertEqual(synth_durations, [20.0 + tail_pad])
        mp4_cmds = [c for c in recorded_cmds if any(tok.endswith("glass_and_gravity.mp4") for tok in c)]
        self.assertEqual(len(mp4_cmds), 1)
        self.assertIn(" ".join(expected_codec), " ".join(mp4_cmds[0]))
        self.assertNotIn("256k", " ".join(mp4_cmds[0]))

        master_mp4_cmds = [c for c in recorded_cmds if str(mp4_out) in c and "-y" in c]
        self.assertEqual(len(master_mp4_cmds), 1)
        self.assertIn(" ".join(expected_codec), " ".join(master_mp4_cmds[0]))

    def test_architects_horizon_uses_cmaj9_am11_everywhere(self) -> None:
        src = (REPO_ROOT / "shared/scripts/generate_cybernetic_zen_bgm.py").read_text(encoding="utf-8")
        skill = (overlay_path("skills/automatest-bgm-composer/SKILL.md")).read_text(encoding="utf-8")
        self.assertEqual(bgm.ARCHETYPE_META["architects-horizon"]["mode"], "Cmaj9 / Am11")
        self.assertIn("architects-horizon` (75 BPM, Cmaj9 / Am11)", src)
        self.assertIn("architects-horizon` (75 BPM, Cmaj9 / Am11)", skill)
        self.assertNotIn("Bbmaj9", src)
        self.assertNotIn("Bbmaj9", skill)
        # First chord C root (MIDI 36 % 12 == 0), second chord A root (MIDI 33 % 12 == 9)
        chords = bgm.ARCHETYPE_CHORDS["architects-horizon"]
        self.assertEqual(chords[0][0] % 12, 0)
        self.assertEqual(chords[1][0] % 12, 9)

    def test_skill_doc_has_workstation_gpusched_note_and_house_has_captions_note(self) -> None:
        skill = (overlay_path("skills/automatest-bgm-composer/SKILL.md")).read_text(encoding="utf-8")
        self.assertIn("gpusched", skill)
        self.assertIn("~/ai/", skill)
        self.assertIn("agent box", skill)
        self.assertIn("-threads 7", skill)

        note = str(house_standards.get("captions.text_source_note"))
        self.assertIn("captions.text_source", note)
        self.assertIn("asr_verbatim", note)
        self.assertIn("display_card_text", note)


class TestPackValidatorCanvasBrollAmbientItem18(unittest.TestCase):
    def test_anime_canvas_from_house_and_package_and_mismatch_fails(self) -> None:
        rec_w, rec_h = pack_val.default_anime_canvas_px()
        self.assertEqual([rec_w, rec_h], house_standards.get("anime.package.canvas_recommended_px"))

        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "ep"
            (pack / "audio").mkdir(parents=True)
            (pack / "audio/bgm.wav").write_bytes(b"RIFFdata")

            # Explicit package canvas in manifest
            _write_rgba_png(pack / "characters/anime-custom/layers/base.png", (64, 64))
            (pack / "characters/anime-custom/manifest.json").write_text(
                json.dumps({"canvas": [64, 64]}), encoding="utf-8"
            )
            rep_ok = pack_val.validate_pack(pack)
            self.assertTrue(rep_ok["ok"], rep_ok["errors"])

            # Wrong size against declared canvas fails
            _write_rgba_png(pack / "characters/anime-custom/layers/wrong.png", (32, 32))
            rep_bad = pack_val.validate_pack(pack)
            self.assertFalse(rep_bad["ok"])
            self.assertTrue(any("32x32, expected 64x64" in e for e in rep_bad["errors"]))

    def test_broll_and_ambient_branches_missing_empty_and_present(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "ep"
            (pack / "audio").mkdir(parents=True)
            (pack / "audio/bgm.wav").write_bytes(b"RIFFdata")
            (pack / "broll").mkdir(parents=True)
            (pack / "broll/ok.mp4").write_bytes(b"nonempty")
            (pack / "broll/empty.mp4").write_bytes(b"")
            (pack / "ambient").mkdir(parents=True)
            (pack / "ambient/loop.json").write_text("{}", encoding="utf-8")

            ok_plan = {
                "broll": ["broll/ok.mp4", {"src": "broll/ok.mp4"}],
                "ambient": {"path": "ambient/loop.json"},
            }
            self.assertEqual(pack_val.check_ambients_and_broll(pack, ok_plan), [])

            ok_plan_str_amb = {
                "broll": ["broll/ok.mp4"],
                "ambient": "ambient",
            }
            self.assertEqual(pack_val.check_ambients_and_broll(pack, ok_plan_str_amb), [])

            bad_plan = {
                "broll": ["broll/missing.mp4", {"src": "broll/empty.mp4"}],
                "ambient": {"path": "ambient/missing_loop.json"},
            }
            errs = pack_val.check_ambients_and_broll(pack, bad_plan)
            joined = "\n".join(errs)
            self.assertIn("broll/missing.mp4", joined)
            self.assertIn("broll/empty.mp4", joined)
            self.assertIn("ambient/missing_loop.json", joined)

    @unittest.skipUnless(HAS_FFMPEG and HAS_FFPROBE, "ffmpeg/ffprobe not installed on PATH")
    def test_broll_probe_media_catches_unmuted_and_non_bt709(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pack = Path(td) / "ep"
            broll = pack / "broll"
            broll.mkdir(parents=True)

            good_mp4 = broll / "good_bt709_muted.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=64x64:d=0.2:r=30",
                    "-an",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-colorspace",
                    "bt709",
                    "-color_primaries",
                    "bt709",
                    "-color_trc",
                    "bt709",
                    "-x264-params",
                    "colormatrix=bt709:colorprim=bt709:transfer=bt709",
                    str(good_mp4),
                ],
                check=True,
            )
            self.assertEqual(pack_val.check_ambients_and_broll(pack, probe_media=True), [])

            unmuted_mp4 = broll / "unmuted.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=64x64:d=0.2:r=30",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:duration=0.2",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-x264-params",
                    "colormatrix=bt709:colorprim=bt709:transfer=bt709",
                    str(unmuted_mp4),
                ],
                check=True,
            )
            errs_unmuted = pack_val.check_ambients_and_broll(pack, probe_media=True)
            self.assertTrue(any("must be muted" in e for e in errs_unmuted), errs_unmuted)
            unmuted_mp4.unlink()

            bad_cs_mp4 = broll / "bad_cs.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=64x64:d=0.2:r=30",
                    "-an",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-x264-params",
                    "colormatrix=smpte170m:colorprim=smpte170m:transfer=smpte170m",
                    str(bad_cs_mp4),
                ],
                check=True,
            )
            errs_cs = pack_val.check_ambients_and_broll(pack, probe_media=True)
            self.assertTrue(any("expected 'bt709'" in e for e in errs_cs), errs_cs)


if __name__ == "__main__":
    unittest.main()
