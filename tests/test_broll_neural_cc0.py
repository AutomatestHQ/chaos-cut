#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Tests for --upscale-retro neural-cc0 SHA-256 verification & tiled FP16 spandrel runner (#189)."""
from __future__ import annotations

import builtins
import contextlib
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
BROLL_DIR = REPO_ROOT / "shared" / "scripts" / "broll_fetch"
if str(BROLL_DIR) not in sys.path:
    sys.path.insert(0, str(BROLL_DIR))

import broll_conform as bc  # noqa: E402

HAVE_FF = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def _make_clip(path: Path, *, w: int = 128, h: int = 96, fps: int = 10, frames: int = 3) -> Path:
    yy, xx = np.mgrid[0:h, 0:w]
    bufs = []
    for i in range(frames):
        r = ((xx * 2 + i * 20) % 255).astype(np.uint8)
        g = ((yy * 2 + i * 15) % 255).astype(np.uint8)
        b = (((xx + yy) + i * 10) % 255).astype(np.uint8)
        bufs.append(np.stack([r, g, b], axis=-1).tobytes())
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-y",
            "-threads", "2", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
            "-threads", "2", "-c:v", "ffv1", "-level", "3", str(path),
        ],
        input=b"".join(bufs),
        check=True,
        timeout=30,
    )
    return path


class _FakeImageModelDescriptor:
    def __init__(self, scale: int = 4) -> None:
        self.scale = scale
        self.supports_half = True
        self.to_device: str | None = None
        self.half_called = False
        self.eval_called = False
        self.seen_dtypes: list[str] = []

    def to(self, device: str) -> "_FakeImageModelDescriptor":
        self.to_device = device
        return self

    def half(self) -> "_FakeImageModelDescriptor":
        self.half_called = True
        return self

    def eval(self) -> "_FakeImageModelDescriptor":
        self.eval_called = True
        return self

    def __call__(self, inp):
        self.seen_dtypes.append(str(inp.dtype))
        return inp.repeat_interleave(self.scale, dim=2).repeat_interleave(self.scale, dim=3)


class _FakeSpandrelModule(types.ModuleType):
    def __init__(self, descriptor: _FakeImageModelDescriptor) -> None:
        super().__init__("spandrel")
        self.ImageModelDescriptor = _FakeImageModelDescriptor
        self._descriptor = descriptor
        self.loaded_paths: list[str] = []

        outer = self

        class _Loader:
            def load_from_file(self, path: str):
                outer.loaded_paths.append(path)
                return outer._descriptor

        self.ModelLoader = _Loader


@contextlib.contextmanager
def _patch_modules(**overrides):
    """Patch only the named keys in sys.modules without evicting lazily imported C-extensions."""
    sentinel = object()
    saved = {k: sys.modules.get(k, sentinel) for k in overrides}
    sys.modules.update(overrides)
    try:
        yield
    finally:
        for k, prev in saved.items():
            if prev is sentinel:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = prev


class TestBrollNeuralCC0(unittest.TestCase):
    def setUp(self) -> None:
        base = REPO_ROOT / ".chaos-engine-state" / "logs"
        base.mkdir(parents=True, exist_ok=True)
        self.tmp = Path(tempfile.mkdtemp(prefix="broll-neural-cc0-test-", dir=base))
        self.weights = self.tmp / "pbrify-dat2" / bc.PBRIFY_FILENAME
        self.weights.parent.mkdir(parents=True, exist_ok=True)
        self.payload = b"mock-pbrify-dat2-weights"
        self.weights.write_bytes(self.payload)
        self.payload_sha = hashlib.sha256(self.payload).hexdigest()

    def tearDown(self) -> None:
        if self.tmp.exists():
            shutil.rmtree(self.tmp)

    def test_locks_pin_spandrel_mit_and_record_gpu_verification(self) -> None:
        deps = json.loads((REPO_ROOT / "docs/setup/dependencies.json").read_text(encoding="utf-8"))
        sp = next((it for it in deps["items"] if it["id"] == "spandrel"), None)
        self.assertIsNotNone(sp)
        self.assertEqual(sp["licence"], "MIT")
        self.assertEqual(sp["verification"], "verified")
        self.assertIn("spandrel", sp["import_names"])

        lock = json.loads((REPO_ROOT / "docs/setup/models.lock.json").read_text(encoding="utf-8"))
        pb = next((m for m in lock["models"] if m["id"] == "pbrify-upscaler-dat2-v1"), None)
        self.assertIsNotNone(pb)
        self.assertEqual(pb["verification"], "verified")
        self.assertEqual(pb["files"][0]["sha256"], "ff133c35707986e253a9e84aae16ef0295847de41239f1eda53fbbeb0e2243b7")
        self.assertEqual(bc._expected_pbrify_sha256(), "ff133c35707986e253a9e84aae16ef0295847de41239f1eda53fbbeb0e2243b7")

    def test_missing_weights_and_sha256_mismatch_fail_closed(self) -> None:
        src = self.tmp / "src.mkv"
        src.write_bytes(b"stub")
        missing = self.tmp / "nope.pth"
        with self.assertRaises(FileNotFoundError):
            bc._run_neural_cc0_prepass(src, self.tmp / "out1", duration_s=1.0, weights_path=missing, allow_game_character_faces=True)

        # Wrong digest must fail closed before importing spandrel or torch
        with self.assertRaises(ValueError) as ctx:
            bc._run_neural_cc0_prepass(src, self.tmp / "out2", duration_s=1.0, weights_path=self.weights, allow_game_character_faces=True)
        self.assertIn("SHA-256 mismatch", str(ctx.exception))

    def test_missing_spandrel_fails_loudly_without_silent_cpu_fallback(self) -> None:
        src = self.tmp / "src.mkv"
        src.write_bytes(b"stub")
        real_import = builtins.__import__

        def _deny_spandrel(name, *args, **kwargs):
            if name == "spandrel":
                raise ImportError("No module named 'spandrel'")
            return real_import(name, *args, **kwargs)

        with (
            mock.patch.object(bc, "_expected_pbrify_sha256", return_value=self.payload_sha),
            mock.patch("builtins.__import__", side_effect=_deny_spandrel),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                bc._run_neural_cc0_prepass(
                    src, self.tmp / "out", duration_s=1.0, weights_path=self.weights,
                    allow_cpu_fallback=True, allow_game_character_faces=True,
                )
        self.assertIn("spandrel", str(ctx.exception))

    def test_strict_gpu_refuses_cpu_fallback_when_cuda_unavailable(self) -> None:
        src = self.tmp / "src.mkv"
        src.write_bytes(b"stub")
        fake_desc = _FakeImageModelDescriptor(scale=4)
        fake_spandrel = _FakeSpandrelModule(fake_desc)
        try:
            import torch  # noqa: F401
        except ImportError:
            fake_torch = types.ModuleType("torch")
            fake_torch.cuda = types.SimpleNamespace(is_available=lambda: False)  # type: ignore[attr-defined]
            torch_ctx = _patch_modules(torch=fake_torch)
        else:
            torch_ctx = mock.patch("torch.cuda.is_available", return_value=False)
        with (
            mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "0", "CHAOSCUT_STRICT_GPU": "1"}, clear=False),
            _patch_modules(spandrel=fake_spandrel),
            torch_ctx,
            mock.patch.object(bc, "_expected_pbrify_sha256", return_value=self.payload_sha),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                bc._run_neural_cc0_prepass(
                    src, self.tmp / "out", duration_s=1.0, weights_path=self.weights,
                    allow_cpu_fallback=False, allow_game_character_faces=True,
                )
        self.assertIn("refusing silent CPU fallback", str(ctx.exception))
        self.assertEqual(fake_spandrel.loaded_paths, [])

    def test_presenter_face_firewall_rejects_real_human_face_in_neural_prepass(self) -> None:
        src = self.tmp / "src.mkv"
        src.write_bytes(b"stub")
        fake_frame = np.zeros((240, 320, 3), dtype=np.uint8)
        fake_face = np.array([[80.0, 40.0, 100.0, 120.0] + [0.0] * 10 + [0.96]], dtype=np.float32)
        yunet = self.tmp / "yunet.onnx"
        yunet.write_bytes(b"stub")

        class _FakeDet:
            def setInputSize(self, _sz):
                pass

            def detect(self, _fr):
                return 1, fake_face

        with (
            mock.patch.object(bc, "_expected_pbrify_sha256", return_value=self.payload_sha),
            mock.patch.object(bc, "_sample_frames_bgr", return_value=[fake_frame]),
            mock.patch("cv2.FaceDetectorYN.create", return_value=_FakeDet()),
        ):
            with self.assertRaises(ValueError) as ctx:
                bc._run_neural_cc0_prepass(
                    src, self.tmp / "out", duration_s=1.0, weights_path=self.weights,
                    yunet_model=yunet, allow_cpu_fallback=True, allow_game_character_faces=False,
                )
        self.assertIn("Presenter-face firewall", str(ctx.exception))

    @unittest.skipUnless(HAVE_FF, "ffmpeg and ffprobe required")
    def test_mocked_tiled_inference_and_vram_cap_enforcement(self) -> None:
        try:
            import torch
        except ImportError:
            self.skipTest("torch required for mocked tiled inference test")
        src = _make_clip(self.tmp / "retro.mkv", w=128, h=96, fps=10, frames=3)
        fake_desc = _FakeImageModelDescriptor(scale=4)
        fake_spandrel = _FakeSpandrelModule(fake_desc)

        with (
            mock.patch.dict(os.environ, {"CHAOSCUT_ALLOW_CPU_TESTS": "1"}, clear=False),
            _patch_modules(spandrel=fake_spandrel),
            mock.patch.object(bc, "_expected_pbrify_sha256", return_value=self.payload_sha),
            mock.patch("torch.cuda.is_available", return_value=False),
        ):
            out_mkv = bc._run_neural_cc0_prepass(
                src,
                self.tmp / "work",
                duration_s=0.3,
                weights_path=self.weights,
                allow_game_character_faces=True,
                tile_size=64,
                tile_overlap=8,
            )
        self.assertTrue(out_mkv.is_file() and out_mkv.stat().st_size > 0)
        self.assertEqual(fake_spandrel.loaded_paths, [str(self.weights)])
        self.assertEqual(fake_desc.to_device, "cpu")
        self.assertTrue(fake_desc.eval_called)
        # 128x96 tiled by 64x64 with 3 frames -> 2x2 * 3 = 12 tiles
        self.assertEqual(len(fake_desc.seen_dtypes), 12)
        pr = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=codec_name,width,height,pix_fmt", "-of", "csv=p=0", str(out_mkv)],
            capture_output=True, text=True, check=True, timeout=15,
        )
        self.assertEqual(pr.stdout.strip(), "ffv1,512,384,yuv444p10le")

        # Verify CUDA FP16 path + VRAM cap guard rejection (> 4500 MiB)
        class _FakeTensor:
            def __init__(self, arr: np.ndarray, dtype: str = "float32") -> None:
                self._arr = arr
                self.dtype = dtype

            def unsqueeze(self, dim: int):
                return _FakeTensor(np.expand_dims(self._arr, dim), self.dtype)

            def to(self, device=None, dtype=None):  # noqa: ARG002
                dt_name = "float16" if dtype in ("MOCK_FP16", torch.float16) else "float32"
                return _FakeTensor(self._arr, dt_name)

            def repeat_interleave(self, repeats: int, dim: int):
                return _FakeTensor(np.repeat(self._arr, repeats, axis=dim), self.dtype)

            def squeeze(self, dim: int):
                return _FakeTensor(np.squeeze(self._arr, axis=dim), self.dtype)

            def detach(self):
                return self

            def numpy(self):
                return self._arr

        fake_cuda_torch = types.SimpleNamespace(
            float16="MOCK_FP16",
            float32="MOCK_FP32",
            from_numpy=lambda arr: _FakeTensor(arr),
            no_grad=torch.no_grad,
            cuda=types.SimpleNamespace(max_memory_allocated=lambda: 4600 * 1024 * 1024),
        )
        fp16_desc = _FakeImageModelDescriptor(scale=4)
        frame = np.zeros((64, 64, 3), dtype=np.uint8)
        with self.assertRaises(RuntimeError) as ctx:
            bc._tiled_inference_fp16(
                fp16_desc, frame, device="cuda", use_fp16=True,
                tile_size=64, tile_overlap=8, vram_cap_mib=4500, torch_mod=fake_cuda_torch,
            )
        self.assertIn("exceeded cap 4500 MiB", str(ctx.exception))
        self.assertEqual(fp16_desc.seen_dtypes, ["float16"])

        # Under cap -> returns seam-free 4x output in FP16
        fake_cuda_torch.cuda.max_memory_allocated = lambda: 1800 * 1024 * 1024
        fp16_desc.seen_dtypes.clear()
        src_rgb = np.full((64, 64, 3), 120, dtype=np.uint8)
        up = bc._tiled_inference_fp16(
            fp16_desc, src_rgb, device="cuda", use_fp16=True,
            tile_size=32, tile_overlap=4, vram_cap_mib=4500, torch_mod=fake_cuda_torch,
        )
        self.assertEqual(up.shape, (256, 256, 3))
        self.assertEqual(up.dtype, np.uint8)
        self.assertEqual(set(fp16_desc.seen_dtypes), {"float16"})
        self.assertEqual(len(fp16_desc.seen_dtypes), 4)
        self.assertEqual(int(up.mean()), 120)

    def test_retro_conform_cmd_thread_sum_le_7(self) -> None:
        cmd_single = bc.build_retro_conform_cmd("in.mp4", "out.mp4", mode="3d", src_w=320, src_h=240, allow_cpu_fallback=True)
        cmd_dual = bc.build_retro_conform_cmd(
            "in.mp4", "out.mp4", mode="3d", src_w=320, src_h=240, ffv1_master_out="m.mkv", allow_cpu_fallback=True
        )
        for cmd in (cmd_single, cmd_dual):
            thr_sum = sum(
                int(cmd[i + 1])
                for i, tok in enumerate(cmd[:-1])
                if tok in ("-threads", "-filter_threads", "-filter_complex_threads") and cmd[i + 1].isdigit()
            )
            self.assertLessEqual(thr_sum, 7, f"thread sum {thr_sum} > 7 in {cmd}")

    def test_supports_half_false_disables_fp16_and_bt709_vf_present(self) -> None:
        src = (REPO_ROOT / "shared/scripts/broll_fetch/broll_conform.py").read_text(encoding="utf-8")
        self.assertIn('use_fp16 = use_fp16 and bool(getattr(descriptor, "supports_half", True)) and hasattr(model_obj, "half")', src)
        self.assertIn('scale=out_color_matrix=bt709:out_range=tv:sws_dither=none', src)
        self.assertIn('mem_get_info', src)


if __name__ == "__main__":
    unittest.main()
