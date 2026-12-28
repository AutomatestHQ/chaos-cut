#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Dataset-clean 4x anime portrait supersampler (default: libplacebo Vulkan ewa_lanczos4sharpest).

Issue #176: Stock xinntao/Real-ESRGAN weights (RealESRGAN_x4plus_anime_6B.pth) carry
DIV2K/Flickr2K/OST academic-dataset taint despite BSD-3-Clause code. Default execution
uses zero pretrained weights (pure mathematical libplacebo Vulkan ewa_lanczos4sharpest,
A/B record: docs/setup/ab-records/anime-upscale-x4-spdx-2026-12-20.json).

Usage:
  upscale_x4.py in.jpg out.png [--allow-cpu-fallback] [--threads N]
  upscale_x4.py in.jpg out.png legacy_weights.pth --allow-unverified-dataset-weights
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_SHARED_SCRIPTS = Path(__file__).resolve().parents[3] / "shared" / "scripts"
if str(_SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SHARED_SCRIPTS))
import house_standards  # noqa: E402

MAX_CPU_THREADS = 7
SCALE_FACTOR = 4
VULKAN_UNAVAILABLE_TOKENS = (
    "vulkan",
    "libplacebo",
    "hwdevice",
    "hw_device",
    "no such filter",
    "operation not supported",
    "device creation failed",
    "cannot load",
    "failed to initialize",
    "failed to configure output pad",
)
TAINTED_WEIGHT_MSG = (
    "Refusing to load unverified pretrained SR weights ({path}): "
    "stock xinntao/Real-ESRGAN weights were trained on DIV2K (ETH Zurich academic-research-only), "
    "Flickr2K (NC research), and OST (ImageNet-derived NC risk; upstream issues #1015/#1016/#1018). "
    "Use the default dataset-clean libplacebo backend, or pass --allow-unverified-dataset-weights "
    "explicitly for non-commercial archival reproduction."
)


def capped_thread_count(requested: int | None = None) -> int:
    """Cap CPU threads to <= 7 per workstation.job_rules while leaving one core for desktop."""
    auto = max(1, (os.cpu_count() or 2) - 1)
    if requested is not None:
        return min(MAX_CPU_THREADS, max(1, int(requested)))
    return min(MAX_CPU_THREADS, auto)


def _cpu_fallback_allowed(allow_cpu_fallback: bool) -> bool:
    """Match house_standards Owner Directive #3 semantics (CHAOSCUT_STRICT_GPU overrides test mode)."""
    if allow_cpu_fallback:
        return True
    return house_standards.is_cpu_test_mode() and not house_standards.is_strict_gpu_mode()


def _is_vulkan_unavailable_error(detail: str) -> bool:
    low = detail.lower()
    return any(tok in low for tok in VULKAN_UNAVAILABLE_TOKENS)


def _check_paths(in_path: Path, out_path: Path) -> None:
    if not in_path.is_file():
        raise FileNotFoundError(f"Input image not found: {in_path}")
    if out_path.exists() and out_path.is_dir():
        raise ValueError(f"Output path is a directory, expected image file: {out_path}")
    if in_path.resolve() == out_path.resolve():
        raise ValueError(
            f"Refusing in-place overwrite of original portrait ({in_path}); "
            "preserve the original file and its C2PA manifest untouched."
        )


def _make_tmp_output(out_path: Path) -> Path:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(
        dir=str(out_path.parent),
        prefix=f".{out_path.stem}.",
        suffix=out_path.suffix or ".png",
    )
    os.close(fd)
    return Path(name)


def _run_libplacebo_x4(in_path: Path, out_path: Path, threads: int, allow_cpu_fallback: bool) -> None:
    tmp_out = _make_tmp_output(out_path)
    src_arg = str(in_path.resolve())
    t0 = time.time()
    try:
        vf_gpu = (
            f"libplacebo=w=iw*{SCALE_FACTOR}:h=ih*{SCALE_FACTOR}"
            ":upscaler=ewa_lanczos4sharpest:format=rgb24"
        )
        last_err = ""
        for hw_spec in ("vulkan=vk:0", "vulkan=vk:0,disable_multiplane=1"):
            cmd = [
                "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-threads", str(threads),
                "-filter_threads", str(threads),
                "-init_hw_device", hw_spec, "-filter_hw_device", "vk",
                "-i", src_arg,
                "-vf", vf_gpu,
                "-frames:v", "1", "-update", "1",
                "-threads", str(threads),
                str(tmp_out),
            ]
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
            if proc.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 0:
                os.replace(tmp_out, out_path)
                print(f"done libplacebo ewa_lanczos4sharpest ({hw_spec}) {time.time() - t0:.2f}s", flush=True)
                return
            last_err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
            if proc.returncode == 0 or not _is_vulkan_unavailable_error(last_err):
                raise RuntimeError(f"ffmpeg upscale failed on input/output: {last_err}")

        if not _cpu_fallback_allowed(allow_cpu_fallback):
            raise RuntimeError(
                "libplacebo Vulkan GPU upscale unavailable (Owner Directive #3: no silent CPU fallback). "
                f"Pass --allow-cpu-fallback explicitly to use CPU lanczos4. Detail: {last_err}"
            )
        print("WARN: Vulkan unavailable; using explicit CPU lanczos4 fallback (0 training data)", file=sys.stderr)
        cmd_cpu = [
            "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-threads", str(threads),
            "-filter_threads", str(threads),
            "-i", src_arg,
            "-vf", (
                f"scale=iw*{SCALE_FACTOR}:ih*{SCALE_FACTOR}"
                ":flags=lanczos+accurate_rnd+full_chroma_int:sws_dither=none"
            ),
            "-frames:v", "1", "-update", "1",
            "-threads", str(threads),
            str(tmp_out),
        ]
        proc = subprocess.run(cmd_cpu, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size == 0:
            raise RuntimeError(f"CPU lanczos4 upscale failed: {(proc.stderr or proc.stdout or '').strip()}")
        os.replace(tmp_out, out_path)
        print(f"done cpu-lanczos4-fallback {time.time() - t0:.2f}s", flush=True)
    finally:
        tmp_out.unlink(missing_ok=True)


def _run_legacy_realesrgan_x4(in_path: Path, out_path: Path, weights_path: Path, threads: int) -> None:
    import cv2
    import numpy as np
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    class RDB(nn.Module):
        def __init__(self, nf: int = 64, gc: int = 32) -> None:
            super().__init__()
            self.conv1 = nn.Conv2d(nf, gc, 3, 1, 1)
            self.conv2 = nn.Conv2d(nf + gc, gc, 3, 1, 1)
            self.conv3 = nn.Conv2d(nf + 2 * gc, gc, 3, 1, 1)
            self.conv4 = nn.Conv2d(nf + 3 * gc, gc, 3, 1, 1)
            self.conv5 = nn.Conv2d(nf + 4 * gc, nf, 3, 1, 1)
            self.l = nn.LeakyReLU(0.2, True)

        def forward(self, x):
            x1 = self.l(self.conv1(x))
            x2 = self.l(self.conv2(torch.cat((x, x1), 1)))
            x3 = self.l(self.conv3(torch.cat((x, x1, x2), 1)))
            x4 = self.l(self.conv4(torch.cat((x, x1, x2, x3), 1)))
            x5 = self.conv5(torch.cat((x, x1, x2, x3, x4), 1))
            return x5 * 0.2 + x

    class RRDB(nn.Module):
        def __init__(self, nf: int = 64, gc: int = 32) -> None:
            super().__init__()
            self.rdb1 = RDB(nf, gc)
            self.rdb2 = RDB(nf, gc)
            self.rdb3 = RDB(nf, gc)

        def forward(self, x):
            return self.rdb3(self.rdb2(self.rdb1(x))) * 0.2 + x

    class RRDBNet(nn.Module):
        def __init__(self, nb: int = 6, nf: int = 64, gc: int = 32) -> None:
            super().__init__()
            self.conv_first = nn.Conv2d(3, nf, 3, 1, 1)
            self.body = nn.Sequential(*[RRDB(nf, gc) for _ in range(nb)])
            self.conv_body = nn.Conv2d(nf, nf, 3, 1, 1)
            self.conv_up1 = nn.Conv2d(nf, nf, 3, 1, 1)
            self.conv_up2 = nn.Conv2d(nf, nf, 3, 1, 1)
            self.conv_hr = nn.Conv2d(nf, nf, 3, 1, 1)
            self.conv_last = nn.Conv2d(nf, 3, 3, 1, 1)
            self.l = nn.LeakyReLU(0.2, True)

        def forward(self, x):
            f = self.conv_first(x)
            f = f + self.conv_body(self.body(f))
            f = self.l(self.conv_up1(F.interpolate(f, scale_factor=2, mode="nearest")))
            f = self.l(self.conv_up2(F.interpolate(f, scale_factor=2, mode="nearest")))
            return self.conv_last(self.l(self.conv_hr(f)))

    print(f"WARN: Loading academic-dataset-tainted weights {weights_path} (--allow-unverified-dataset-weights)", file=sys.stderr)
    torch.set_num_threads(threads)
    torch.set_num_interop_threads(1)
    cv2.setNumThreads(threads)
    net = RRDBNet()
    state = torch.load(str(weights_path), map_location="cpu", weights_only=True)["params_ema"]
    net.load_state_dict(state, strict=True)
    net.eval()
    raw = cv2.imread(str(in_path))
    if raw is None:
        raise ValueError(f"Failed to decode input image: {in_path}")
    img = raw[:, :, ::-1].astype(np.float32) / 255.0
    h, w = img.shape[:2]
    out = np.zeros((h * SCALE_FACTOR, w * SCALE_FACTOR, 3), np.float32)
    tile, pad = 192, 12
    t0 = time.time()
    with torch.no_grad():
        for y in range(0, h, tile):
            for x in range(0, w, tile):
                y0, x0 = max(0, y - pad), max(0, x - pad)
                y1, x1 = min(h, y + tile + pad), min(w, x + tile + pad)
                patch = np.ascontiguousarray(img[y0:y1, x0:x1].transpose(2, 0, 1))
                o = net(torch.from_numpy(patch)[None])[0].numpy().transpose(1, 2, 0)
                yy, xx = (y - y0) * SCALE_FACTOR, (x - x0) * SCALE_FACTOR
                hh, ww = min(tile, h - y) * SCALE_FACTOR, min(tile, w - x) * SCALE_FACTOR
                out[y * SCALE_FACTOR:y * SCALE_FACTOR + hh, x * SCALE_FACTOR:x * SCALE_FACTOR + ww] = o[yy:yy + hh, xx:xx + ww]
            print(f"row {y}/{h} {time.time() - t0:.0f}s", flush=True)
    tmp_out = _make_tmp_output(out_path)
    try:
        if not cv2.imwrite(str(tmp_out), (np.clip(out, 0, 1)[:, :, ::-1] * 255.0 + 0.5).astype(np.uint8)):
            raise RuntimeError(f"Failed to write output image: {out_path}")
        if not tmp_out.is_file() or tmp_out.stat().st_size == 0:
            raise RuntimeError(f"Output image write produced empty file: {out_path}")
        os.replace(tmp_out, out_path)
    finally:
        tmp_out.unlink(missing_ok=True)
    print(f"done legacy-realesrgan {time.time() - t0:.2f}s", flush=True)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Dataset-clean 4x anime portrait supersampler (default: libplacebo ewa_lanczos4sharpest).",
        allow_abbrev=False,
    )
    ap.add_argument("input", help="Original portrait image path (never modified).")
    ap.add_argument("output", help="Output 4x PNG path (must differ from input).")
    ap.add_argument("weights", nargs="?", default=None, help="Legacy .pth weights (blocked unless --allow-unverified-dataset-weights).")
    ap.add_argument("--allow-unverified-dataset-weights", action="store_true",
                    help="Explicitly allow academic-dataset-tainted legacy weights (DIV2K/Flickr2K/OST; non-commercial repro only).")
    ap.add_argument("--allow-cpu-fallback", action="store_true",
                    help="Explicitly allow deterministic CPU lanczos4 fallback if Vulkan libplacebo is unavailable.")
    ap.add_argument("--threads", type=int, default=None, help=f"Max CPU threads (hard-capped at <= {MAX_CPU_THREADS}).")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    in_path, out_path = Path(args.input), Path(args.output)
    threads = capped_thread_count(args.threads)
    try:
        _check_paths(in_path, out_path)
    except (FileNotFoundError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.weights is not None:
        if not args.allow_unverified_dataset_weights:
            print("ERROR: " + TAINTED_WEIGHT_MSG.format(path=args.weights), file=sys.stderr)
            return 2
        w_path = Path(args.weights)
        if not w_path.is_file():
            print(f"ERROR: Legacy weights file not found: {w_path}", file=sys.stderr)
            return 2
        try:
            _run_legacy_realesrgan_x4(in_path, out_path, w_path, threads)
        except Exception as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 1
        return 0

    try:
        _run_libplacebo_x4(in_path, out_path, threads, args.allow_cpu_fallback)
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
