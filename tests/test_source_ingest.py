#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for skills/source-ingest (ingest gate). Synthetic clips are made with ffmpeg in a temporary folder."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "skills" / "source-ingest" / "scripts" / "ingest_probe.py"
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], check=True)


def load_report(out: Path) -> dict:
    return json.loads((out / "intake_report.json").read_text(encoding="utf-8"))


def check(rep_file: dict, cid: str) -> dict:
    return next(c for c in rep_file["checks"] if c["id"] == cid)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg/ffprobe required")
class TestIngestProbe(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        base = ROOT / ".chaos-engine-state" / "logs"
        base.mkdir(parents=True, exist_ok=True)
        cls.tmp = Path(tempfile.mkdtemp(prefix="ingest-test-", dir=base))
        d = cls.tmp
        vid = "testsrc2=size=1080x1920:rate=30:duration=3"
        small = "testsrc2=size=720x1280:rate=30:duration=3"
        tone = "sine=frequency=440:sample_rate=48000:duration=3"
        ff("-f", "lavfi", "-i", vid, "-f", "lavfi", "-i", tone, "-c:v", "libx264", "-b:v", "12M", "-pix_fmt", "yuv420p",
           "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-c:a", "aac", "-b:a", "192k", "-shortest", str(d / "good.mp4"))
        ff("-f", "lavfi", "-i", small, "-f", "lavfi", "-i", tone, "-c:v", "libx264", "-b:v", "2500k", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-b:a", "192k", "-shortest", str(d / "VID-20261207-WA0099.mp4"))
        ff("-f", "lavfi", "-i", vid, "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3,volume=20dB", "-c:v", "libx264", "-b:v", "12M",
           "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", "-shortest", str(d / "clipped.mov"))
        ff("-f", "lavfi", "-i", vid, "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-c:v", "libx264", "-b:v", "12M", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-t", "3", str(d / "silent.mp4"))
        ff("-f", "lavfi", "-i", tone, "-c:a", "pcm_s16le", str(d / "voice.wav"))
        ff("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=3", "-c:a", "pcm_s16le", str(d / "PTT-20261207-WA0001.wav"))
        ff("-f", "lavfi", "-i", vid, "-c:v", "libx264", "-b:v", "12M", "-pix_fmt", "yuv420p", str(d / "noaudio.mp4"))
        (d / "broken.mp4").write_bytes(b"not a video" * 100)

    def run_gate(self, *args: str) -> tuple[int, dict]:
        out = Path(tempfile.mkdtemp(prefix="rep-", dir=self.tmp))
        p = subprocess.run([sys.executable, str(SCRIPT), *args, "--out-dir", str(out)], capture_output=True, text=True)
        rep = load_report(out) if (out / "intake_report.json").exists() else {}
        if rep:
            self.assertTrue((out / "intake_report.md").exists())
        return p.returncode, rep

    def test_good_vertical_take_passes(self) -> None:
        rc, rep = self.run_gate(str(self.tmp / "good.mp4"))
        self.assertEqual(rc, 0, rep)
        self.assertIn(rep["verdict"], ("pass", "warn"))
        f = rep["files"][0]
        self.assertEqual(check(f, "resolution")["verdict"], "pass")
        self.assertEqual(check(f, "original_unchanged")["verdict"], "pass")

    def test_small_messenger_copy_fails_with_hint(self) -> None:
        rc, rep = self.run_gate(str(self.tmp / "VID-20261207-WA0099.mp4"))
        self.assertEqual(rc, 1)
        f = rep["files"][0]
        self.assertEqual(f["verdict"], "fail")
        self.assertEqual(check(f, "resolution")["verdict"], "fail")
        self.assertIn("original", check(f, "resolution")["fix_hint"])
        self.assertEqual(check(f, "messenger_signature")["verdict"], "fail")

    def test_clipped_audio_fails(self) -> None:
        rc, rep = self.run_gate(str(self.tmp / "clipped.mov"))
        self.assertEqual(rc, 1)
        self.assertEqual(check(rep["files"][0], "audio_clipping")["verdict"], "fail")

    def test_silent_audio_fails(self) -> None:
        rc, rep = self.run_gate(str(self.tmp / "silent.mp4"))
        self.assertEqual(rc, 1)
        self.assertEqual(check(rep["files"][0], "audio_level")["verdict"], "fail")

    def test_missing_audio_fails_for_presenter(self) -> None:
        rc, rep = self.run_gate(str(self.tmp / "noaudio.mp4"))
        self.assertEqual(rc, 1)
        self.assertEqual(check(rep["files"][0], "audio_stream")["verdict"], "fail")

    def test_audio_only_good_and_voice_note(self) -> None:
        rc, rep = self.run_gate(str(self.tmp / "voice.wav"), "--kind", "audio")
        self.assertEqual(rc, 0, rep)
        self.assertEqual(rep["files"][0]["type"], "audio")
        rc, rep = self.run_gate(str(self.tmp / "PTT-20261207-WA0001.wav"))
        self.assertEqual(rc, 1)
        self.assertEqual(check(rep["files"][0], "audio_sample_rate")["verdict"], "fail")

    def test_unreadable_file_fails(self) -> None:
        rc, rep = self.run_gate(str(self.tmp / "broken.mp4"))
        self.assertEqual(rc, 1)
        self.assertEqual(check(rep["files"][0], "readable")["verdict"], "fail")

    def test_folder_input_and_original_untouched(self) -> None:
        src = self.tmp / "good.mp4"
        before = (src.stat().st_mtime_ns, src.stat().st_size, src.read_bytes())
        rc, rep = self.run_gate(str(self.tmp))
        self.assertEqual(rc, 1)  # folder holds failing files too
        self.assertGreaterEqual(len(rep["files"]), 6)
        self.assertEqual((src.stat().st_mtime_ns, src.stat().st_size, src.read_bytes()), before)
        self.assertTrue(all(check(f, "original_unchanged")["verdict"] == "pass" for f in rep["files"]))

    def test_strict_turns_warn_into_nonzero(self) -> None:
        rc, rep = self.run_gate(str(self.tmp / "good.mp4"))
        if rep["verdict"] == "warn":
            rc2, _ = self.run_gate(str(self.tmp / "good.mp4"), "--strict")
            self.assertEqual(rc2, 1)

    def test_missing_input_exits_2(self) -> None:
        p = subprocess.run([sys.executable, str(SCRIPT), str(self.tmp / "nope.mp4"), "--out-dir", str(self.tmp / "x")], capture_output=True, text=True)
        self.assertEqual(p.returncode, 2)

    def test_brand_kit_drive_folder_id_env_fallback(self) -> None:
        cases = (
            ({}, "env-folder-123", "env-folder-123"),
            ({"sources": {"drive_folder_id": ""}}, " env-folder-456 ", "env-folder-456"),
            ({"sources": {"drive_folder_id": "kit-folder-789"}}, "env-ignored", "kit-folder-789"),
            ({}, None, None),
        )
        for kit_data, env_val, expected in cases:
            with self.subTest(kit=kit_data, env=env_val):
                kit_path = self.tmp / "brand-kit.json"
                kit_path.write_text(json.dumps(kit_data), encoding="utf-8")
                out = Path(tempfile.mkdtemp(prefix="rep-kit-", dir=self.tmp))
                env = {k: v for k, v in os.environ.items() if k != "VP_DRIVE_FOLDER_ID"}
                if env_val is not None:
                    env["VP_DRIVE_FOLDER_ID"] = env_val
                p = subprocess.run(
                    [sys.executable, str(SCRIPT), str(self.tmp / "good.mp4"), "--brand-kit", str(kit_path), "--out-dir", str(out)],
                    capture_output=True, text=True, env=env, timeout=60,
                )
                self.assertEqual(p.returncode, 0, p.stderr)
                self.assertEqual(load_report(out)["drive_folder_id"], expected)


class TestDriveJobs(unittest.TestCase):
    LISTING = "\n".join([
        "(Done) Control/;a1;2026-12-11 07:44:51;-1;a1",
        "(Done)  Title with double space/;a2;2026-12-09 22:58:06;-1;a2",
        "(done)   lower case/;a3;2026-12-09 22:58:06;-1;a3",
        "Hollow Knight: topic/;b1;2026-12-09 09:25:19;-1;b1",
        "Hollow Knight: topic/HollowKnig_024008_1.mp4;b2;2026-12-09 09:26:29;113747587;b2",
        "Hollow Knight: topic/Untitled document.docx;b3;2026-12-09 09:26:16;-1;b3",
        "كيف وُلدت شخصية Pac-Man؟/;c1;2026-12-09 08:59:07;-1;c1",
        "كيف وُلدت شخصية Pac-Man؟/;c2;2026-12-09 08:43:02;-1;c2",
        "كيف وُلدت شخصية Pac-Man؟/take_022053_7.mp4;c3;2026-12-09 09:01:48;83804957;c3",
        "No take yet/;d1;2026-12-09 08:43:02;-1;d1",
        "",
    ])

    def setUp(self) -> None:
        sys.path.insert(0, str(SCRIPT.parent))
        import ingest_probe  # noqa: E402
        self.m = ingest_probe

    def test_done_prefix_is_normalised(self) -> None:
        for n in ["(Done) Control", "(Done)  double", "(done)   lower", "  (DONE) x"]:
            self.assertTrue(self.m.is_done(n), n)
        self.assertFalse(self.m.is_done("Done Control"))
        self.assertEqual(self.m.norm_title("(Done)  Title  with double space "), "title with double space")

    def test_listing_pending_done_and_duplicates(self) -> None:
        dj = self.m.drive_jobs_from_listing(self.LISTING)
        self.assertEqual(len(dj["jobs"]), 7)
        self.assertEqual(len(dj["done"]), 3)
        self.assertEqual(len(dj["pending"]), 4)
        self.assertEqual(len(dj["duplicates"]), 1)
        dup = [j for j in dj["jobs"] if j["title"].endswith("pac-man؟")]
        self.assertEqual(len(dup), 2)
        self.assertTrue(all(any("duplicate" in f for f in j["flags"]) for j in dup))
        self.assertEqual({j["id"] for j in dup}, {"c1", "c2"})
        empty = next(j for j in dj["jobs"] if j["folder"] == "No take yet")
        self.assertIn("no take in folder", empty["flags"])
        hk = next(j for j in dj["jobs"] if j["folder"].startswith("Hollow"))
        self.assertEqual(hk["takes"], ["HollowKnig_024008_1.mp4"])
        self.assertEqual(hk["script_docs"], ["Untitled document.docx"])


class TestDeclarations(unittest.TestCase):
    def test_house_keys_and_qa_exist(self) -> None:
        h = json.loads((ROOT / "shared" / "house-standards.json").read_text(encoding="utf-8"))["ingest"]
        for k in ("min_short_side_px", "min_long_side_px", "bitrate_fail_bps_1080x1920_30", "fps_allowed"):
            self.assertIn(k, h["video"])
        qa = (ROOT / "skills" / "source-ingest" / "qa.yaml").read_text(encoding="utf-8")
        self.assertIn("skill: source-ingest", qa)
        self.assertNotIn("11wV66tpX7u2BvO", (ROOT / "skills" / "source-ingest" / "references" / "drive-folder-source.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
