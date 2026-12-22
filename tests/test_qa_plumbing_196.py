#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Regression tests for Issue #196: alpha_shimmer empty/zero-sample FAIL and _vio CUDA->CPU fallback."""
from __future__ import annotations

import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
ALPHA_SHIMMER = ROOT / "skills" / "video-qa-gate" / "scripts" / "alpha_shimmer.py"
VIO_PATH = ROOT / "skills" / "matte-temporal-smoothing" / "scripts" / "_vio.py"
HAVE_FFMPEG = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
ALLOW_CPU_TESTS = os.environ.get("CHAOSCUT_ALLOW_CPU_TESTS", "").strip().lower() in ("1", "true", "yes")

try:
    import numpy as np  # noqa: F401
    HAVE_NUMPY = True
except ModuleNotFoundError:
    HAVE_NUMPY = False

try:
    import cv2  # noqa: F401
    HAVE_CV2 = True
except ModuleNotFoundError:
    HAVE_CV2 = False


def _load_vio():
    spec = importlib.util.spec_from_file_location("_vio_test_mod", VIO_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-y", *args], check=True)


@unittest.skipUnless(HAVE_FFMPEG and HAVE_NUMPY and HAVE_CV2, "ffmpeg, numpy, and cv2 required")
class TestAlphaShimmerEmptyFail(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="shimmer196-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def _run(self, alpha: Path, src: Path, *extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ALPHA_SHIMMER), str(alpha), str(src), *extra],
            capture_output=True, text=True,
        )

    def test_zero_static_edge_samples_fails_not_nan(self) -> None:
        # Solid opaque alpha has zero edge-band pixels (0.02 < alpha < 0.98) -> zero samples.
        alpha = self.d / "solid.mkv"
        src = self.d / "src.mkv"
        _ff("-f", "lavfi", "-i", "color=c=white:s=64x64:r=30:d=0.2", "-pix_fmt", "gray", "-c:v", "ffv1", str(alpha))
        _ff("-f", "lavfi", "-i", "color=c=gray:s=64x64:r=30:d=0.2", "-pix_fmt", "gray", "-c:v", "ffv1", str(src))
        res = self._run(alpha, src)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("FAIL", combined)
        self.assertIn("zero static edge-band samples", combined)
        self.assertNotEqual(res.stdout.strip().lower(), "nan")
        self.assertNotIn("nan", res.stdout.lower())

    def test_single_frame_input_fails_not_nan(self) -> None:
        alpha = self.d / "one_a.mkv"
        src = self.d / "one_s.mkv"
        _ff("-f", "lavfi", "-i", "color=c=gray:s=64x64:r=30:d=0.04", "-frames:v", "1", "-pix_fmt", "gray", "-c:v", "ffv1", str(alpha))
        _ff("-f", "lavfi", "-i", "color=c=gray:s=64x64:r=30:d=0.04", "-frames:v", "1", "-pix_fmt", "gray", "-c:v", "ffv1", str(src))
        res = self._run(alpha, src)
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("FAIL", combined)
        self.assertIn("only 1 frame", combined)
        self.assertNotIn("nan", res.stdout.lower())

    def test_max_frames_zero_fails_not_nan(self) -> None:
        alpha = self.d / "a.mkv"
        src = self.d / "s.mkv"
        _ff("-f", "lavfi", "-i", "color=c=gray:s=64x64:r=30:d=0.2", "-pix_fmt", "gray", "-c:v", "ffv1", str(alpha))
        _ff("-f", "lavfi", "-i", "color=c=gray:s=64x64:r=30:d=0.2", "-pix_fmt", "gray", "-c:v", "ffv1", str(src))
        res = self._run(alpha, src, "--max-frames", "0")
        self.assertEqual(res.returncode, 1, res.stdout + res.stderr)
        combined = res.stdout + res.stderr
        self.assertIn("FAIL", combined)
        self.assertIn("no frames decoded", combined)
        self.assertNotIn("nan", res.stdout.lower())

    def test_valid_shimmer_still_prints_number_and_exits_0(self) -> None:
        w = h = 64
        yy, xx = np.mgrid[:h, :w]
        r = np.sqrt((xx - 32) ** 2 + (yy - 32) ** 2)
        raw = self.d / "a.gray"
        with open(raw, "wb") as fh:
            for t in range(6):
                rad = 18 + (1.0 if t % 2 else -1.0)
                fh.write((np.clip((rad - r) / 2 + 0.5, 0, 1) * 255).astype(np.uint8).tobytes())
        alpha = self.d / "edge.mkv"
        src = self.d / "src.mkv"
        _ff("-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", "30", "-i", str(raw), "-c:v", "ffv1", str(alpha))
        _ff("-f", "lavfi", "-i", f"color=c=gray:s={w}x{h}:r=30:d=0.2", "-c:v", "ffv1", str(src))
        res = self._run(alpha, src)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
        val = float(res.stdout.strip())
        self.assertGreater(val, 0.0)


@unittest.skipUnless(HAVE_FFMPEG and HAVE_NUMPY, "ffmpeg and numpy required")
class TestVioFallbackAndFlags(unittest.TestCase):
    def setUp(self) -> None:
        self.d = Path(tempfile.mkdtemp(prefix="vio196-"))
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.mp4 = self.d / "clip.mp4"
        self.w, self.h = 32, 32
        raw = self.d / "clip.gray"
        self.expected = [np.full((self.h, self.w), v, dtype=np.uint8) for v in (32, 96, 160, 224)]
        raw.write_bytes(b"".join(f.tobytes() for f in self.expected))
        _ff(
            "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{self.w}x{self.h}", "-r", "30",
            "-i", str(raw), "-c:v", "libx264", "-crf", "0", "-pix_fmt", "yuv444p", str(self.mp4),
        )

    @unittest.skipUnless(ALLOW_CPU_TESTS, "set CHAOSCUT_ALLOW_CPU_TESTS=1 for CPU decode fallback tests")
    def test_cuda_unavailable_falls_back_to_cpu_without_crash(self) -> None:
        vio = _load_vio()
        vio._CUDA_HWACCEL_AVAILABLE = None
        vio._CUDA_PROBE_LOGGED = False
        stderr_buf = io.StringIO()
        real_which = shutil.which
        with mock.patch.dict(os.environ, {"VP_FFMPEG_HWACCEL": "auto"}), \
             mock.patch.object(vio.shutil, "which", side_effect=lambda cmd: None if cmd == "nvidia-smi" else real_which(cmd)), \
             mock.patch.object(sys, "stderr", stderr_buf):
            self.assertEqual(vio._hwaccel_args_for(self.mp4), [])
            frames = list(vio.read_frames(str(self.mp4), self.w, self.h, pix="gray"))
        self.assertEqual(len(frames), 4)
        self.assertIn("software CPU decode", stderr_buf.getvalue())

    @unittest.skipUnless(ALLOW_CPU_TESTS, "set CHAOSCUT_ALLOW_CPU_TESTS=1 for CPU decode fallback tests")
    def test_cuda_decode_failure_at_frame0_and_midstream_falls_back_cleanly(self) -> None:
        vio = _load_vio()
        frame_bytes = [f.tobytes() for f in self.expected]

        class FakeProc:
            def __init__(self, payload: bytes, rc: int, err: str) -> None:
                self.stdout = io.BytesIO(payload)
                self.stderr = io.BytesIO(err.encode("utf-8"))
                self._rc = rc

            def wait(self) -> int:
                return self._rc

        # Case 1: CUDA fails before emitting any frames ("CUDA decoder not available")
        calls_f0: list[list[str]] = []

        def fake_spawn_f0(path, w, h, pix, hwaccel_args, threads):
            calls_f0.append(list(hwaccel_args))
            if hwaccel_args:
                return FakeProc(b"", 1, "CUDA decoder not available")
            return FakeProc(b"".join(frame_bytes), 0, "")

        stderr_f0 = io.StringIO()
        with mock.patch.object(vio, "_hwaccel_args_for", return_value=["-hwaccel", "cuda"]), \
             mock.patch.object(vio, "_spawn_reader", side_effect=fake_spawn_f0), \
             mock.patch.object(sys, "stderr", stderr_f0):
            got = list(vio.read_frames(str(self.mp4), self.w, self.h, pix="gray"))
        self.assertEqual(calls_f0, [["-hwaccel", "cuda"], []])
        self.assertEqual(len(got), 4)
        for a, b in zip(got, self.expected):
            np.testing.assert_array_equal(a, b)
        self.assertIn("CUDA decoder not available", stderr_f0.getvalue())
        self.assertIn("falling back to software CPU decode", stderr_f0.getvalue())

        # Case 2: CUDA yields 2 frames then fails mid-stream; CPU retry must skip first 2 frames (no duplicates)
        calls_mid: list[list[str]] = []

        def fake_spawn_mid(path, w, h, pix, hwaccel_args, threads):
            calls_mid.append(list(hwaccel_args))
            if hwaccel_args:
                return FakeProc(b"".join(frame_bytes[:2]), 1, "CUDA error mid-stream")
            return FakeProc(b"".join(frame_bytes), 0, "")

        stderr_mid = io.StringIO()
        with mock.patch.object(vio, "_hwaccel_args_for", return_value=["-hwaccel", "cuda"]), \
             mock.patch.object(vio, "_spawn_reader", side_effect=fake_spawn_mid), \
             mock.patch.object(sys, "stderr", stderr_mid):
            got_mid = list(vio.read_frames(str(self.mp4), self.w, self.h, pix="gray"))
        self.assertEqual(calls_mid, [["-hwaccel", "cuda"], []])
        self.assertEqual(len(got_mid), 4)
        for a, b in zip(got_mid, self.expected):
            np.testing.assert_array_equal(a, b)

    def test_ffmpeg_commands_include_nostdin_threads_cap_filter_threads_and_nice(self) -> None:
        vio = _load_vio()
        captured: list[list[str]] = []

        def fake_popen(cmd, **kwargs):
            captured.append(list(cmd))
            m = mock.MagicMock()
            m.stdout = io.BytesIO(b"")
            m.stderr = io.BytesIO(b"")
            m.wait.return_value = 0
            return m

        with mock.patch.object(vio.subprocess, "Popen", side_effect=fake_popen):
            list(vio._spawn_reader(str(self.mp4), 32, 32, "gray", [], 99).stdout)
            vio.writer(str(self.d / "out.mkv"), 32, 32, "gray", "30", threads=12)

        self.assertEqual(len(captured), 2)
        for cmd in captured:
            self.assertIn("-nostdin", cmd)
            self.assertIn("-threads", cmd)
            if shutil.which("nice"):
                self.assertEqual(cmd[:3], ["nice", "-n", "10"])
            # assert-justified: writer has no -vf filtergraph; reader enforces -filter_threads and total thread pool sum <= 7
            total_t = 0
            for flag in ("-threads", "-filter_threads", "-filter_complex_threads"):
                if flag in cmd:
                    idx = cmd.index(flag)
                    total_t += int(cmd[idx + 1])
            self.assertLessEqual(total_t, 7, f"sum of thread flags > 7 in {cmd}")
            if "-vf" in cmd:
                self.assertIn("-filter_threads", cmd)
                self.assertLessEqual(int(cmd[cmd.index("-filter_threads") + 1]), 7)
            self.assertLessEqual(int(cmd[cmd.index("-threads") + 1]), 7)


if __name__ == "__main__":
    unittest.main()
