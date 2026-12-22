#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for matte_edge_cleanup.py (#198) and fail-fast VRAM guard sizing in gpusched / gpu_gate.sh."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))

import house_standards  # noqa: E402

GPUSCHED = REPO_ROOT / "skills/gpu-watch/bin/gpusched"
GPU_GATE = REPO_ROOT / "skills/gpu-watch/scripts/gpu_gate.sh"


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


MEC = _load("matte_edge_cleanup", "skills/video-matting-flicker-free/scripts/matte_edge_cleanup.py")
MF = _load("matte_flicker", "skills/video-matting-flicker-free/scripts/matte_flicker.py")


def _synth_flickering_matte(n_frames: int = 16, h: int = 160, w: int = 120) -> tuple[np.ndarray, np.ndarray]:
    yy, xx = np.mgrid[0:h, 0:w]
    base_mask = ((yy - h // 2) ** 2 / 48.0 ** 2 + (xx - w // 2) ** 2 / 32.0 ** 2) <= 1.0
    # Soft feather band along boundary
    dist = np.sqrt((yy - h // 2) ** 2 / 48.0 ** 2 + (xx - w // 2) ** 2 / 32.0 ** 2)
    base_alpha = np.clip((1.05 - dist) / 0.14, 0.0, 1.0).astype(np.float32)
    band = (base_alpha > 0.05) & (base_alpha < 0.95)

    rng = np.random.default_rng(42)
    alphas = np.empty((n_frames, h, w), dtype=np.uint8)
    lumas = np.full((n_frames, h, w), 140, dtype=np.uint8)
    # Dark figure luma for edge contrast
    lumas[:, base_mask] = 40

    for t in range(n_frames):
        a = base_alpha.copy()
        jitter = rng.uniform(-0.35, 0.35, size=(h, w)).astype(np.float32)
        if t % 2 == 1:
            jitter = np.abs(jitter)
        else:
            jitter = -np.abs(jitter)
        a[band] = np.clip(a[band] + jitter[band], 0.05, 0.95)
        # Single-frame pop/flash on edge band at frame 7
        if t == 7:
            a[band] = 0.0
        alphas[t] = np.clip(a * 255.0 + 0.5, 0, 255).astype(np.uint8)
    return alphas, lumas


class TestMatteEdgeCleanup(unittest.TestCase):
    def test_reduces_edge_flicker_while_preserving_interior_and_shape(self) -> None:
        alphas, lumas = _synth_flickering_matte()
        cleaned = MEC.cleanup_matte_edges(alphas, lumas, band_px=4, core_erode_px=3, ema_edge=0.75)

        self.assertEqual(cleaned.shape, alphas.shape)
        self.assertEqual(cleaned.dtype, np.uint8)

        raw_m = MF.measure([f.astype(np.float32) / 255.0 for f in alphas], [y.astype(np.float32) for y in lumas])
        clean_m = MF.measure([f.astype(np.float32) / 255.0 for f in cleaned], [y.astype(np.float32) for y in lumas])

        self.assertLess(clean_m["edge_flicker_mean"], raw_m["edge_flicker_mean"])
        self.assertLess(clean_m["edge_flicker_p95"], raw_m["edge_flicker_p95"])
        self.assertLessEqual(clean_m["flash_frames"], raw_m["flash_frames"])

        # Opaque interior pixel and far exterior background remain identical across all frames
        h, w = alphas.shape[1:]
        self.assertTrue(np.array_equal(cleaned[:, h // 2, w // 2], alphas[:, h // 2, w // 2]))
        self.assertTrue(np.array_equal(cleaned[:, 2, 2], alphas[:, 2, 2]))

    def test_moving_source_releases_temporal_blend(self) -> None:
        alphas, lumas = _synth_flickering_matte(n_frames=8)
        # Strong global source motion on frame 4 should keep frame 4 edge alpha unsmoothed
        lumas_mov = lumas.copy()
        lumas_mov[4:] = np.clip(lumas_mov[4:].astype(np.int16) + 60, 0, 255).astype(np.uint8)
        cleaned = MEC.cleanup_matte_edges(alphas, lumas_mov, band_px=4, core_erode_px=3, ema_edge=0.8)
        self.assertTrue(np.array_equal(cleaned[4], alphas[4]))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg/ffprobe required")
    def test_cli_end_to_end_ffv1_roundtrip(self) -> None:
        alphas, lumas = _synth_flickering_matte(n_frames=10, h=96, w=96)
        with tempfile.TemporaryDirectory(prefix="r3-mec-cli-") as td:
            d = Path(td)
            a_in = d / "alpha.mkv"
            s_in = d / "src.mkv"
            a_out = d / "alpha_clean.mkv"
            for arr, dst in ((alphas, a_in), (lumas, s_in)):
                p = subprocess.Popen(
                    ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray",
                     "-s", "96x96", "-r", "30", "-i", "-", "-c:v", "ffv1", "-level", "3", str(dst)],
                    stdin=subprocess.PIPE,
                )
                assert p.stdin is not None
                for frame in arr:
                    p.stdin.write(frame.tobytes())
                p.stdin.close()
                self.assertEqual(p.wait(timeout=30), 0)

            res = subprocess.run(
                [sys.executable, str(REPO_ROOT / "skills/video-matting-flicker-free/scripts/matte_edge_cleanup.py"),
                 str(a_in), str(a_out), "--source", str(s_in), "--json"],
                capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            info = json.loads(res.stdout)
            self.assertTrue(info["ok"])
            self.assertEqual((info["frames"], info["width"], info["height"]), (10, 96, 96))


class TestVramSizingGuard(unittest.TestCase):
    def _write_snap(self, sd: Path, used_mib: int, guard_mib: int) -> None:
        snap = {
            "ts": time.time(),
            "state": "ok",
            "gpu": {"state": "ok", "vram_used_mib": used_mib, "vram_total_mib": 6144, "util_pct": 5, "procs": []},
            "limits": {"guard_mib": guard_mib, "pause_c": 88, "abort_c": 94},
            "thermal": {"hottest_c": 50},
            "mem": {"ram_total_mib": 16000, "ram_avail_mib": 10000},
            "cpu": {"load_pct": 10, "load_avg_window_pct": 10, "window_s": 30, "cores": 8},
            "protect": {"pause_active": False, "hold_reasons": []},
            "leases": {"count": 0, "rss": {}},
        }
        (sd / "now.json").write_text(json.dumps(snap), encoding="utf-8")

    def test_oversized_vram_fails_fast_before_queueing(self) -> None:
        guard = int(house_standards.vram_limits()["guard_mib"])
        with tempfile.TemporaryDirectory(prefix="r3-vram-") as td:
            sd = Path(td)
            self._write_snap(sd, used_mib=300, guard_mib=guard)
            env = {**os.environ, "GPUWATCH_STATE": str(sd)}

            over_guard = guard + 260
            r_sub = subprocess.run(
                [sys.executable, str(GPUSCHED), "submit", "--name", "huge", "--device", "gpu",
                 "--vram", str(over_guard), "--", "true"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(r_sub.returncode, 2, r_sub.stderr)
            self.assertIn(str(over_guard), r_sub.stderr)
            self.assertIn(str(guard), r_sub.stderr)
            self.assertFalse((sd / "queue.json").exists())

            # Exceeds available VRAM (guard - used = guard - 2000) when no GPU lease can free it
            self._write_snap(sd, used_mib=2000, guard_mib=guard)
            req = guard - 1000
            avail = guard - 2000
            r_gate = subprocess.run(
                ["bash", str(GPU_GATE), "run", "--name", "too-big", "--vram", str(req), "--", "true"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(r_gate.returncode, 2, r_gate.stderr)
            self.assertIn(str(req), r_gate.stderr)
            self.assertIn(str(avail), r_gate.stderr)
            self.assertFalse((sd / "queue.json").exists())

            # When an active GPU lease exists, a <= guard request is still allowed to queue (FIFO)
            (sd / "leases.json").write_text(
                json.dumps({"leases": [{"id": "L1", "lane": "gpu", "pid": os.getpid(), "vram_mib": 2000, "since": time.time(), "ttl_s": 600}], "waiting": []}),
                encoding="utf-8",
            )
            r_ok = subprocess.run(
                [sys.executable, str(GPUSCHED), "submit", "--name", "waiter", "--device", "gpu",
                 "--vram", str(req), "--", "true"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr)


if __name__ == "__main__":
    unittest.main()
