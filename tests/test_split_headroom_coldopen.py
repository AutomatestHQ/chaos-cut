#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for Issue #201: split_headroom cold-open/presenter-absent exclusion and ingest_probe -> source_feasibility wiring."""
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
SPLIT_HEADROOM = ROOT / "skills" / "video-qa-gate" / "scripts" / "split_headroom.py"
SOURCE_FEASIBILITY = ROOT / "skills" / "video-qa-gate" / "scripts" / "source_feasibility.py"
INGEST_PROBE = ROOT / "skills" / "source-ingest" / "scripts" / "ingest_probe.py"
INGEST_SKILL = ROOT / "skills" / "source-ingest" / "SKILL.md"
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))

try:
    import numpy as np
    HAVE_NUMPY = True
except ModuleNotFoundError:
    HAVE_NUMPY = False


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], check=True)


def _head_frame(w: int, h: int, y_top: int, head_x: int = 160, flat: bool = False) -> bytes:
    yy, xx = np.mgrid[:h, :w]
    fr = np.zeros((h, w), np.uint8)
    cy = y_top + 40
    mask = ((xx - head_x) / 32.0) ** 2 + ((yy - cy) / 40.0) ** 2 <= 1
    if flat:
        mask &= yy >= y_top + 20
    fr[mask] = 255
    fr[cy + 38:cy + 52, head_x - 12:head_x + 12] = 255
    fr[cy + 52:, max(0, head_x - 110):head_x + 110] = 255
    return fr.tobytes()


@unittest.skipUnless(HAVE_FFMPEG and HAVE_NUMPY, "ffmpeg and numpy required")
class TestSplitHeadroomColdOpen(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="shr201-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def _write_alpha(self, name: str, frame_specs: list[dict | None], w: int = 320, h: int = 320) -> Path:
        raw = self.d / f"{name}.raw"
        blank = bytes(w * h)
        chunks = []
        for spec in frame_specs:
            if spec is None:
                chunks.append(blank)
            else:
                chunks.append(_head_frame(w, h, spec["y"], spec.get("x", 160), spec.get("flat", False)))
        raw.write_bytes(b"".join(chunks))
        out = self.d / f"{name}.mkv"
        _ff("-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", "30", "-i", str(raw), "-c:v", "ffv1", str(out))
        return out

    def _run(self, alpha: Path, plan: dict | None = None, beats: str = "") -> subprocess.CompletedProcess[str]:
        cmd = [sys.executable, str(SPLIT_HEADROOM), str(alpha), "--panel", "0:200", "--size", "320x320"]
        if plan is not None:
            p = self.d / "plan.json"
            p.write_text(json.dumps(plan), encoding="utf-8")
            cmd += ["--plan", str(p)]
        if beats:
            cmd += ["--beats", beats]
        return subprocess.run(cmd, capture_output=True, text=True)

    def test_cold_open_and_presenter_absent_and_voice_false_excluded(self) -> None:
        # 6 blank frames (0.00..0.20s at 30fps) followed by 6 valid presenter frames (0.20..0.40s)
        alpha = self._write_alpha("co", [None] * 6 + [{"y": 14}] * 6)
        # Without plan -> unexcluded missing-presenter frames FAIL
        r_no_plan = self._run(alpha)
        self.assertEqual(r_no_plan.returncode, 1, r_no_plan.stdout)
        self.assertIn("presenter missing", r_no_plan.stdout)

        for label, plan in (
            ("cold_open_s", {"cold_open_s": 0.2}),
            ("presenter_absent", {"presenter_absent": [{"t0": 0.0, "t1": 0.2}]}),
            ("shot_voice_false_intro", {"shots": [{"t0": 0.0, "t1": 0.2, "voice": False, "layout": "intro"}]}),
            ("shot_presenter_absent", {"shots": [{"t0": 0.0, "t1": 0.2, "presenter_absent": True}]}),
            ("leading_voice_false_pair", {"shots": [{"t0": 0.0, "t1": 0.1, "voice": False}, {"t0": 0.1, "t1": 0.2, "voice": False}]}),
        ):
            res = self._run(alpha, plan=plan)
            self.assertEqual(res.returncode, 0, f"{label}: {res.stdout} {res.stderr}")
            data = json.loads(res.stdout)
            self.assertEqual(data["excluded_absent_frames"], 6, label)
            self.assertEqual(data["failed_frames"], 0, label)

    def test_unexcluded_missing_presenter_and_mid_video_voice_false_still_fail(self) -> None:
        # 6 blank cold-open frames + 3 valid + 1 missing (frame 9, t=0.30s) + 2 valid
        alpha = self._write_alpha("gap", [None] * 6 + [{"y": 14}] * 3 + [None] + [{"y": 14}] * 2)
        res = self._run(alpha, plan={"cold_open_s": 0.2})
        self.assertEqual(res.returncode, 1, res.stdout)
        data = json.loads(res.stdout)
        self.assertEqual(data["excluded_absent_frames"], 6)
        self.assertEqual(data["failures"][0]["frame"], 9)
        self.assertIn("presenter missing", data["failures"][0]["why"])

        # Mid-video split shot with voice: false MUST NOT be excluded
        mid = self._run(
            alpha,
            plan={
                "cold_open_s": 0.2,
                "shots": [{"t0": 0.2, "t1": 0.4, "layout": "split", "voice": False}],
            },
        )
        self.assertEqual(mid.returncode, 1, mid.stdout)
        self.assertIn("presenter missing", mid.stdout)

    def test_all_frames_excluded_still_fails_closed(self) -> None:
        alpha = self._write_alpha("allblank", [None] * 6)
        res = self._run(alpha, plan={"cold_open_s": 5.0})
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIsNone(json.loads(res.stdout)["min_headroom_px"])

    def test_existing_headroom_threshold_still_enforced_after_cold_open(self) -> None:
        # 6 blank cold-open frames + 6 tight-headroom frames (y=3 < 4% of 200px = 8px)
        alpha = self._write_alpha("tight_after_co", [None] * 6 + [{"y": 3}] * 6)
        res = self._run(alpha, plan={"cold_open_s": 0.2})
        self.assertEqual(res.returncode, 1, res.stdout)
        self.assertIn("headroom 3px < 4%", res.stdout)


@unittest.skipUnless(HAVE_FFMPEG, "ffmpeg required")
class TestIngestProbeFeasibilityWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="ingest201-"))
        cls.video = cls.tmp / "take.mp4"
        cls.video2 = cls.tmp / "take2.mp4"
        cls.audio = cls.tmp / "voice.wav"
        cls.alpha = cls.tmp / "take.alpha.mkv"
        _ff(
            "-f", "lavfi", "-i", "testsrc2=size=1080x1920:rate=30:duration=1.5",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5",
            "-c:v", "libx264", "-b:v", "12M", "-pix_fmt", "yuv420p",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-c:a", "aac", "-b:a", "192k", "-shortest", str(cls.video),
        )
        shutil.copy2(cls.video, cls.video2)
        _ff("-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5", "-c:a", "pcm_s16le", str(cls.audio))
        _ff("-f", "lavfi", "-i", "color=c=white:s=64x64:rate=30:duration=1.5", "-pix_fmt", "gray", "-c:v", "ffv1", str(cls.alpha))

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _import_probe(self):
        sys.path.insert(0, str(INGEST_PROBE.parent))
        import ingest_probe  # noqa: E402
        return ingest_probe

    def test_source_feasibility_ffmpeg_flags(self) -> None:
        txt = SOURCE_FEASIBILITY.read_text(encoding="utf-8")
        self.assertIn('"-nostdin"', txt)
        self.assertIn('"-threads"', txt)
        self.assertIn('"nice", "-n", "10"', txt)
        # Ensure literal thread cap sum <= 7
        import re
        vals = [int(m.group(1)) for m in re.finditer(r'"-(?:filter_complex_|filter_)?threads",\s*"(\d+)"', txt)]
        self.assertTrue(vals and sum(vals) <= 7, f"expected thread sum <= 7, got {vals}")

    def test_split_voice_false_and_overlap_not_excluded(self) -> None:
        import importlib.util
        spec = importlib.util.spec_from_file_location("split_headroom_mod", SPLIT_HEADROOM)
        sh = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sh)
        # split beat with voice:false and intro-like kind must NOT be excluded
        plan1 = {"shots": [{"t0": 0, "t1": 3, "layout": "split", "kind": "hook", "voice": False}]}
        self.assertEqual(sh.absent_windows_from_plan(plan1), [])
        # mid-video split beat with voice:false must NOT be excluded
        plan2 = {"shots": [
            {"t0": 0, "t1": 3, "layout": "cold_open"},
            {"t0": 3, "t1": 6, "layout": "presenter"},
            {"t0": 6, "t1": 9, "layout": "split", "kind": "title", "voice": False},
        ]}
        self.assertEqual(sh.absent_windows_from_plan(plan2), [(0.0, 3.0)])
        # split_broll layout with voice:false must NOT be excluded
        plan3 = {"shots": [{"t0": 0, "t1": 3, "layout": "split_broll", "voice": False}]}
        self.assertEqual(sh.absent_windows_from_plan(plan3), [])
        # overlapping broll voice:false must NOT mask a real split beat
        plan4 = {"shots": [
            {"t0": 0, "t1": 4, "layout": "broll", "voice": False},
            {"t0": 2, "t1": 6, "layout": "split", "voice": True},
        ]}
        self.assertEqual(sh.absent_windows_from_plan(plan4), [(0.0, 2.0)])

    def test_ingest_deferred_without_alpha_and_explicit_skip(self) -> None:
        out_def = self.tmp / "out_def"
        p = subprocess.run([sys.executable, str(INGEST_PROBE), str(self.video), "--out-dir", str(out_def)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        rep = json.loads((out_def / "intake_report.json").read_text(encoding="utf-8"))
        self.assertEqual(rep["source_feasibility"]["status"], "deferred")
        chk = next(c for c in rep["files"][0]["checks"] if c["id"] == "source_feasibility")
        self.assertEqual(chk["verdict"], "warn")

        out_skip = self.tmp / "out_skip"
        p2 = subprocess.run(
            [sys.executable, str(INGEST_PROBE), str(self.video), "--skip-feasibility", "--out-dir", str(out_skip)],
            capture_output=True, text=True,
        )
        self.assertEqual(p2.returncode, 0, p2.stdout + p2.stderr)
        rep2 = json.loads((out_skip / "intake_report.json").read_text(encoding="utf-8"))
        self.assertEqual(rep2["source_feasibility"]["status"], "skipped")

    def test_ingest_emits_source_feasibility_json_and_fails_loudly_on_error(self) -> None:
        stub = self.tmp / "sf_stub.py"
        stub.write_text(
            "import json, sys\n"
            "from pathlib import Path\n"
            "args = sys.argv[1:]\n"
            "assert args[0] == 'scan', args\n"
            "out = Path(args[args.index('--out') + 1])\n"
            "if 'fail' in args[args.index('--source') + 1]:\n"
            "    print(json.dumps({'error': 'boom'})); sys.exit(2)\n"
            "if 'badjson' in args[args.index('--source') + 1]:\n"
            "    out.write_text('{not json', encoding='utf-8'); sys.exit(0)\n"
            "rep = {\n"
            "  'schema': 'retro.source_feasibility.v1',\n"
            "  'source': args[args.index('--source') + 1],\n"
            "  'window_s': float(args[args.index('--window-s') + 1]),\n"
            "  'checks': {'headroom': {'feasible': True}, 'framing_stability': {'feasible': True}, 'alpha_vs_render': {'feasible': True}},\n"
            "}\n"
            "out.write_text(json.dumps(rep), encoding='utf-8')\n"
            "sys.exit(0)\n",
            encoding="utf-8",
        )
        ip = self._import_probe()
        orig = ip.SOURCE_FEASIBILITY_SCRIPT
        try:
            ip.SOURCE_FEASIBILITY_SCRIPT = stub
            out_ok = self.tmp / "out_ok"
            rc = ip.main([str(self.video), "--alpha", str(self.alpha), "--feasibility-window-s", "1.0", "--out-dir", str(out_ok)])
            self.assertEqual(rc, 0)
            sf_path = out_ok / "data" / "source_feasibility.json"
            self.assertTrue(sf_path.is_file())
            sf_data = json.loads(sf_path.read_text(encoding="utf-8"))
            self.assertEqual(sf_data["schema"], "retro.source_feasibility.v1")
            rep = json.loads((out_ok / "intake_report.json").read_text(encoding="utf-8"))
            self.assertEqual(rep["source_feasibility"]["status"], "ok")

            # Missing alpha -> exit 1
            out_miss = self.tmp / "out_miss"
            self.assertEqual(ip.main([str(self.video), "--alpha", str(self.tmp / "no.mkv"), "--out-dir", str(out_miss)]), 1)

            # Audio only with --alpha -> exit 1
            out_aud = self.tmp / "out_aud"
            self.assertEqual(ip.main([str(self.audio), "--kind", "audio", "--alpha", str(self.alpha), "--out-dir", str(out_aud)]), 1)

            # Two videos with one --alpha -> exit 1
            out_two = self.tmp / "out_two"
            self.assertEqual(ip.main([str(self.video), str(self.video2), "--alpha", str(self.alpha), "--out-dir", str(out_two)]), 1)

            # Subprocess non-zero -> exit 1
            fail_vid = self.tmp / "fail_take.mp4"
            shutil.copy2(self.video, fail_vid)
            out_fail = self.tmp / "out_fail"
            self.assertEqual(ip.main([str(fail_vid), "--alpha", str(self.alpha), "--out-dir", str(out_fail)]), 1)
            rep_fail = json.loads((out_fail / "intake_report.json").read_text(encoding="utf-8"))
            self.assertEqual(rep_fail["source_feasibility"]["status"], "fail")

            # Invalid JSON written -> exit 1
            bad_vid = self.tmp / "badjson_take.mp4"
            shutil.copy2(self.video, bad_vid)
            out_bad = self.tmp / "out_bad"
            self.assertEqual(ip.main([str(bad_vid), "--alpha", str(self.alpha), "--out-dir", str(out_bad)]), 1)
        finally:
            ip.SOURCE_FEASIBILITY_SCRIPT = orig

    def test_source_ingest_skill_md_hygiene(self) -> None:
        txt = INGEST_SKILL.read_text(encoding="utf-8")
        self.assertNotIn("\u2014", txt)
        self.assertTrue(txt.startswith("---\nname: source-ingest\n"))
        self.assertIn("skills/video-qa-gate/scripts/source_feasibility.py", txt)
        self.assertIn("data/source_feasibility.json", txt)


if __name__ == "__main__":
    unittest.main()
