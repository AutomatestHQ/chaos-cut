#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for Issue #216: SHA-256 streaming VAD sidecar, hysteresis, GCC-PHAT, and FCPXML 1.11 export."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import numpy as np

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "skills/speech-trim/scripts"))
sys.path.insert(0, str(REPO / "skills/aroll-edit-conform/scripts"))

import export_fcpxml as F  # noqa: E402
import vad_sidecar as V  # noqa: E402

try:
    import soundfile as sf
except ImportError:  # pragma: no cover
    sf = None

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _write_pcm16_wav(path: Path, samples: np.ndarray, sr: int = 16000) -> None:
    if sf is not None:
        sf.write(str(path), samples.astype(np.float32), sr, subtype="PCM_16")
        return
    import wave

    clipped = np.clip(samples, -1.0, 1.0)
    pcm = (clipped * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


class TestVadSidecar(unittest.TestCase):
    @unittest.skipUnless(HAVE_FF, "ffmpeg missing")
    def test_sha256_sidecar_invalidates_on_same_size_same_mtime_edit(self) -> None:
        sr = 16000
        n = sr  # 1.0 s = 16000 samples (32 frames of 512 with final partial frame)
        t = np.arange(n, dtype=np.float32) / sr
        wav_a = np.zeros(n, dtype=np.float32)
        wav_a[:8000] = 0.5 * np.sin(2.0 * np.pi * 220.0 * t[:8000])
        wav_b = np.zeros(n, dtype=np.float32)
        wav_b[8000:] = 0.5 * np.sin(2.0 * np.pi * 220.0 * t[8000:])

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            media = d / "sample.wav"
            _write_pcm16_wav(media, wav_a, sr)
            orig_stat = media.stat()
            scorer = V.energy_envelope_scorer()

            probs1, meta1, hit1 = V.compute_or_load_vad_probs(media, scorer=scorer)
            self.assertFalse(hit1)
            self.assertEqual(probs1.dtype, np.float32)
            self.assertEqual(meta1["frame_samples"], 512)
            self.assertEqual(meta1["sample_rate"], 16000)
            self.assertEqual(meta1["num_frames"], int(np.ceil(n / 512)))
            self.assertEqual(meta1["total_samples"], n)
            vad_p, meta_p = V.sidecar_paths(media)
            self.assertTrue(vad_p.is_file())
            self.assertTrue(meta_p.is_file())
            self.assertEqual(vad_p.stat().st_size, meta1["num_frames"] * 4)

            probs2, meta2, hit2 = V.compute_or_load_vad_probs(media, scorer=scorer)
            self.assertTrue(hit2)
            self.assertEqual(meta2["content_sha256"], meta1["content_sha256"])
            np.testing.assert_array_equal(probs2, probs1)

            # In-place rewrite with identical byte length and preserved mtime.
            _write_pcm16_wav(media, wav_b, sr)
            os.utime(media, ns=(orig_stat.st_atime_ns, orig_stat.st_mtime_ns))
            new_stat = media.stat()
            self.assertEqual(new_stat.st_size, orig_stat.st_size)
            self.assertEqual(new_stat.st_mtime_ns, orig_stat.st_mtime_ns)

            probs3, meta3, hit3 = V.compute_or_load_vad_probs(media, scorer=scorer)
            self.assertFalse(hit3)
            self.assertNotEqual(meta3["content_sha256"], meta1["content_sha256"])
            self.assertGreater(float(probs1[:10].mean()), 0.8)
            self.assertLess(float(probs3[:10].mean()), 0.1)
            self.assertLess(float(probs1[20:30].mean()), 0.1)
            self.assertGreater(float(probs3[20:30].mean()), 0.8)

            # Changing scorer_id invalidates cache even when bytes match.
            probs4, meta4, hit4 = V.compute_or_load_vad_probs(
                media,
                scorer=V.energy_envelope_scorer(floor_db=-50.0, ceil_db=-10.0),
            )
            self.assertFalse(hit4)
            self.assertNotEqual(meta4["scorer_id"], meta3["scorer_id"])
            self.assertEqual(probs4.shape, probs3.shape)

    def test_no_silent_silero_download_or_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            media = d / "a.wav"
            _write_pcm16_wav(media, np.zeros(1600, dtype=np.float32), 16000)
            with self.assertRaises(ValueError):
                V.compute_or_load_vad_probs(media)
            # Directive #3: implicit CPUExecutionProvider is refused without allow_cpu=True.
            with self.assertRaises(ValueError):
                V.make_silero_onnx_scorer(d / "missing_silero.onnx")
            with self.assertRaises(ValueError):
                V.make_silero_onnx_scorer(d / "missing_silero.onnx", providers=["CPUExecutionProvider"])
            # assert-justified: explicit allow_cpu=True preserves missing-model FileNotFoundError and ImportError checks
            with self.assertRaises(FileNotFoundError):
                V.make_silero_onnx_scorer(d / "missing_silero.onnx", allow_cpu=True)
            fake_model = d / "silero.onnx"
            fake_model.write_bytes(b"placeholder")
            with mock.patch.dict(sys.modules, {"onnxruntime": None}):
                with self.assertRaises(ImportError):
                    V.make_silero_onnx_scorer(fake_model, allow_cpu=True)
            # Silent ORT fallback from CUDAExecutionProvider -> CPUExecutionProvider must fail loudly.
            fake_ort = mock.MagicMock()
            fake_ort.InferenceSession.return_value.get_providers.return_value = ["CPUExecutionProvider"]
            with mock.patch.dict(sys.modules, {"onnxruntime": fake_ort}):
                with self.assertRaises(RuntimeError):
                    V.make_silero_onnx_scorer(fake_model, providers=["CUDAExecutionProvider"])

    def test_hysteresis_merge_drop_and_asymmetric_pads(self) -> None:
        # frame_ms=32, thr=0.5 -> exit_thr = max(0.05, 0.5 - 0.15) = 0.35
        probs = [0.1, 0.5, 0.40, 0.35, 0.34, 0.49, 0.1, 0.6, 0.6, 0.6, 0.1, 0.1, 0.8, 0.8, 0.8, 0.8, 0.1]
        raw = V.hysteresis_segments(probs, frame_ms=32.0, threshold=0.5)
        self.assertEqual(len(raw), 3)
        self.assertAlmostEqual(raw[0][0], 1 * 0.032, places=6)
        self.assertAlmostEqual(raw[0][1], 4 * 0.032, places=6)  # held through 0.40 & 0.35, exited at 0.34
        self.assertAlmostEqual(raw[1][0], 7 * 0.032, places=6)
        self.assertAlmostEqual(raw[1][1], 10 * 0.032, places=6)
        self.assertAlmostEqual(raw[2][0], 12 * 0.032, places=6)
        self.assertAlmostEqual(raw[2][1], 16 * 0.032, places=6)

        # Low enter threshold clamps default exit threshold at 0.05.
        low = V.hysteresis_segments([0.04, 0.10, 0.06, 0.05, 0.049], frame_ms=32.0, threshold=0.10)
        self.assertEqual(len(low), 1)
        self.assertAlmostEqual(low[0][0], 0.032, places=6)
        self.assertAlmostEqual(low[0][1], 0.128, places=6)

        merged = V.merge_close([(0.1, 0.3), (0.38, 0.6), (1.2, 1.25)], max_gap_s=0.10)
        self.assertEqual(merged, [(0.1, 0.6), (1.2, 1.25)])
        dropped = V.drop_short(merged, min_dur_s=0.12)
        self.assertEqual(dropped, [(0.1, 0.6)])

        # Asymmetric padding clamped to [0, duration_s]: AR has wider trail than EN.
        ar_segs = V.segments_from_probs(
            [0.0] * 2 + [0.9] * 6 + [0.0] * 20,
            duration_s=0.50,
            frame_ms=32.0,
            threshold=0.5,
            merge_close_ms=0.0,
            drop_short_ms=100.0,
            lang="ar",
        )
        en_segs = V.segments_from_probs(
            [0.0] * 2 + [0.9] * 6 + [0.0] * 20,
            duration_s=0.50,
            frame_ms=32.0,
            threshold=0.5,
            merge_close_ms=0.0,
            drop_short_ms=100.0,
            lang="en",
        )
        # Raw span is [0.064, 0.256]
        self.assertAlmostEqual(ar_segs[0][0], 0.0, places=6)  # max(0, 0.064 - 0.120)
        self.assertAlmostEqual(ar_segs[0][1], 0.476, places=6)  # 0.256 + 0.220
        self.assertAlmostEqual(en_segs[0][0], 0.0, places=6)  # max(0, 0.064 - 0.080)
        self.assertAlmostEqual(en_segs[0][1], 0.396, places=6)  # 0.256 + 0.140
        # Clamp upper edge to duration_s.
        clamped = V.pad_segments([(0.40, 0.48)], duration_s=0.50, pad_before_ms=120.0, pad_after_ms=220.0)
        self.assertEqual(clamped, [(0.28, 0.50)])

    def test_gcc_phat_recovers_positive_and_negative_delays(self) -> None:
        sr = 16000
        rng = np.random.default_rng(2026)
        n = 8192
        ref = rng.standard_normal(n).astype(np.float64)
        # target lags ref by +240 samples: target[n] = ref[n - 240]
        target_pos = np.zeros(n, dtype=np.float64)
        target_pos[240:] = ref[:-240]
        target_pos += rng.normal(0.0, 0.01, n)
        self.assertEqual(V.gcc_phat_lag_samples(ref, target_pos, sr), 240)

        # target leads ref by 180 samples: lag = -180
        target_neg = np.zeros(n, dtype=np.float64)
        target_neg[:-180] = ref[180:]
        target_neg += rng.normal(0.0, 0.01, n)
        self.assertEqual(V.gcc_phat_lag_samples(ref, target_neg, sr), -180)

        # Silence returns 0; invalid args fail loudly.
        self.assertEqual(V.gcc_phat_lag_samples(np.zeros(512), np.zeros(512), sr), 0)
        with self.assertRaises(ValueError):
            V.gcc_phat_lag_samples(ref, target_pos, 0)
        with self.assertRaises(ValueError):
            V.gcc_phat_lag_samples(np.zeros((10, 2)), np.zeros((10, 2)), sr)


class TestExportFcpxml(unittest.TestCase):
    def test_rational_strings_and_100_ntsc_cuts_zero_drift(self) -> None:
        self.assertEqual(F.format_rational_time(0, 30000, 1001), "0s")
        self.assertEqual(F.format_rational_time(1, 30000, 1001), "1001/30000s")
        self.assertEqual(F.format_rational_time(30, 30, 1), "30/30s")
        self.assertEqual(F.format_rational_time(1, 30, 1), "1/30s")

        # 100 NTSC 30000/1001 cuts with prime frame lengths to stress float64 drift.
        cut_lengths = [(17 + (i * 13) % 41) for i in range(100)]
        segs = []
        src_cursor = 0
        for i, dur_f in enumerate(cut_lengths):
            s_start = src_cursor * 1001 / 30000
            s_end = (src_cursor + dur_f) * 1001 / 30000
            segs.append({"id": f"S{i:03d}", "srcStart": s_start, "srcEnd": s_end, "speed": 1.0})
            src_cursor += dur_f + 7

        media_info = {
            "has_video": True,
            "has_audio": True,
            "width": 1080,
            "height": 1920,
            "audio_channels": 1,
            "audio_sources": 1,
            "sample_rate": 48000,
            "fps": (30000, 1001),
            "duration_s": src_cursor * 1001 / 30000,
        }
        edl = {"fps": "30000/1001", "segments": segs}
        xml_str = F.build_fcpxml(edl, "/tmp/demo.mp4", version="1.11", media_info=media_info)
        root = ET.fromstring(xml_str)
        self.assertEqual(root.tag, "fcpxml")
        self.assertEqual(root.attrib["version"], "1.11")

        fmt = root.find("./resources/format")
        assert fmt is not None
        self.assertEqual(fmt.attrib["frameDuration"], "1001/30000s")
        self.assertEqual(fmt.attrib["width"], "1080")
        self.assertEqual(fmt.attrib["height"], "1920")

        seq = root.find("./library/event/project/sequence")
        assert seq is not None
        clips = list(seq.findall("./spine/asset-clip"))
        self.assertEqual(len(clips), 100)
        expected_cursor = 0
        for clip, dur_f in zip(clips, cut_lengths):
            exp_offset = "0s" if expected_cursor == 0 else f"{expected_cursor * 1001}/30000s"
            self.assertEqual(clip.attrib["offset"], exp_offset)
            self.assertEqual(clip.attrib["duration"], f"{dur_f * 1001}/30000s")
            expected_cursor += dur_f
        self.assertEqual(seq.attrib["duration"], f"{sum(cut_lengths) * 1001}/30000s")

        # Also validate versions 1.9 and 1.10 and rejection of 1.8.
        for ver in ("1.9", "1.10"):
            r = ET.fromstring(F.build_fcpxml(edl, "/tmp/demo.mp4", version=ver, media_info=media_info))
            self.assertEqual(r.attrib["version"], ver)
        with self.assertRaises(ValueError):
            F.build_fcpxml(edl, "/tmp/demo.mp4", version="1.8", media_info=media_info)

    @unittest.skipUnless(HAVE_FF, "ffmpeg/ffprobe missing")
    def test_arabic_uri_xml_escape_and_real_mono_probe(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            arabic_name = "حلقة تجريبية & اختبار #1.wav"
            media = d / arabic_name
            _write_pcm16_wav(media, np.zeros(48000, dtype=np.float32), 48000)
            out_xml = d / "out.fcpxml"
            edl = {
                "fps": 30,
                "segments": [
                    {"id": 'Intro <1> & "Hook"', "srcStart": 0.0, "srcEnd": 0.5, "speed": 1.0},
                    {"id": "Part '2'", "srcStart": 0.5, "srcEnd": 1.0, "speed": 1.0},
                ],
            }
            summary = F.export_fcpxml(
                edl,
                media,
                out_xml,
                version="1.11",
                project_name="Chaos <Cut> & Test",
                event_name='Ev "A"',
            )
            self.assertEqual(summary["audio_channels"], 1)
            self.assertEqual(summary["duration"], "30/30s")

            root = ET.fromstring(out_xml.read_text(encoding="utf-8"))
            asset = root.find("./resources/asset")
            assert asset is not None
            self.assertEqual(asset.attrib["hasVideo"], "0")
            self.assertEqual(asset.attrib["hasAudio"], "1")
            self.assertEqual(asset.attrib["audioChannels"], "1")
            self.assertEqual(asset.attrib["audioSources"], "1")
            self.assertEqual(asset.attrib["name"], arabic_name)

            rep = asset.find("./media-rep")
            assert rep is not None
            src_uri = rep.attrib["src"]
            self.assertTrue(src_uri.startswith("file://"))
            self.assertIn("%D8%AD%D9%84%D9%82%D8%A9", src_uri)  # UTF-8 percent-encoded Arabic
            self.assertIn("%26", src_uri)
            self.assertIn("%23", src_uri)
            self.assertNotIn(" ", src_uri)
            parsed = urllib.parse.urlparse(src_uri)
            self.assertEqual(Path(urllib.parse.unquote(parsed.path)), media.resolve())

            seq = root.find("./library/event/project/sequence")
            assert seq is not None
            self.assertEqual(seq.attrib["audioLayout"], "mono")
            self.assertEqual(seq.attrib["audioRate"], "48k")
            clips = list(seq.findall("./spine/asset-clip"))
            self.assertEqual(clips[0].attrib["name"], 'Intro <1> & "Hook"')
            self.assertEqual(clips[0].attrib["duration"], "15/30s")
            self.assertEqual(clips[1].attrib["offset"], "15/30s")
            self.assertEqual(clips[1].attrib["name"], "Part '2'")

            # Probe real video with mono audio stream.
            mp4 = d / "mono_video.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=c=black:s=640x360:r=30:d=1",
                    "-f",
                    "lavfi",
                    "-i",
                    "anullsrc=r=48000:cl=mono",
                    "-shortest",
                    "-c:v",
                    "libx264",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-threads",
                    "2",
                    str(mp4),
                ],
                check=True,
                timeout=30,
            )
            xml_v = F.build_fcpxml({"segments": [{"id": "V0", "srcStart": 0.0, "srcEnd": 0.5}]}, mp4)
            rv = ET.fromstring(xml_v)
            fv = rv.find("./resources/format")
            av = rv.find("./resources/asset")
            assert fv is not None and av is not None
            self.assertEqual(fv.attrib["width"], "640")
            self.assertEqual(fv.attrib["height"], "360")
            self.assertEqual(fv.attrib["frameDuration"], "1/30s")
            self.assertEqual(av.attrib["audioChannels"], "1")

    def test_wave3_r1_vad_and_fcpxml_edge_guards(self) -> None:
        with self.assertRaises(ValueError):
            V.hysteresis_segments([0.9, float("nan"), 0.0])
        with self.assertRaises(ValueError):
            V.hysteresis_segments([0.9], frame_ms=float("nan"))
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            vad_p = d / "clip.vad.f32"
            meta_p = d / "clip.vad.meta.json"
            np.asarray([0.2, float("nan")], dtype="<f4").tofile(vad_p)
            meta_p.write_text(json.dumps({
                "schema": V.SIDECAR_SCHEMA,
                "content_sha256": "a" * 64,
                "sample_rate": 16000,
                "frame_samples": 512,
                "scorer_id": "s",
                "num_frames": 2,
            }), encoding="utf-8")
            self.assertIsNone(V._load_valid_cache(
                vad_p, meta_p, content_sha256="a" * 64, sr=16000, frame_samples=512, scorer_id="s"
            ))
            meta_p.write_text(json.dumps({
                "schema": V.SIDECAR_SCHEMA,
                "content_sha256": "a" * 64,
                "sample_rate": 16000,
                "frame_samples": 512,
                "scorer_id": "s",
                "num_frames": True,
            }), encoding="utf-8")
            self.assertIsNone(V._load_valid_cache(
                vad_p, meta_p, content_sha256="a" * 64, sr=16000, frame_samples=512, scorer_id="s"
            ))
            media = d / "m.mp4"
            media.write_bytes(b"x")
            info = {"has_video": True, "has_audio": False, "width": 640, "height": 360, "duration_s": 1.0}
            with self.assertRaises(ValueError):
                F.build_fcpxml({"segments": [{"id": "s", "srcStart": 0.0, "srcEnd": 0.5, "speed": float("inf")}]}, media, fps="30", media_info=info)
            with self.assertRaises(ValueError):
                F.build_fcpxml({"segments": [{"id": "s", "srcStart": 0.0, "srcEnd": 0.5}]}, media, fps="24", media_info=info, drop_frame=True)
            with self.assertRaises(ValueError):
                F.build_fcpxml({"segments": [{"id": "s", "srcStartFrame": True, "srcEndFrame": 10}]}, media, fps="30", media_info=info)


if __name__ == "__main__":
    unittest.main()
