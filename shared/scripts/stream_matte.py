#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Streaming presenter matting worker (native stack): BiRefNet (coarse, batched) then half-res ViTMatte-Small + full-HD guided alpha upsample.

Rules and numbers: cards/aspects/matting-cutout.md (keys matte.coarse, matte.refine). Edge clean-up, choke and light wrap come after,
in skills/matte-temporal-smoothing/scripts/light_wrap.py.

Usage:
  Frames dir mode: stream_matte.py --in work/frames_raw --out work/frames_clean_rgba [--trimap-band-px 10] [--batch-size 1] [--device auto|cpu|cuda:0] [--dry-run]
  Direct video mode (eliminates 3,600 temporary PNG disk writes):
                   stream_matte.py --in-video take_cfr.mkv --alpha-out take_alpha.mkv [--batch-size 1] [--device auto|cpu|cuda:0]

Device rule (Course Producer re-review P1-2): "auto" means CUDA and nothing else. With no CUDA GPU it REFUSES (exit 2) instead of falling back to the CPU, which would run for hours
without anyone noticing; pass --device cpu explicitly to accept the CPU. Both models load at the git revision pinned in docs/setup/models.lock.json (never the moving main branch;
BiRefNet runs repo code via trust_remote_code, so the revision also pins that code).
"""
from __future__ import annotations

import argparse
import contextlib
import gc
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import cv_bt709  # noqa: E402
import ffmpeg_safe  # noqa: E402
import house_standards  # noqa: E402
import model_autofetch  # noqa: E402
import pipeline_telemetry  # noqa: E402

LOCK = Path(__file__).resolve().parents[2] / "docs" / "setup" / "models.lock.json"
BIREFNET_ID, BIREFNET_REPO = "birefnet", "ZhengPeng7/BiRefNet"
VITMATTE_ID, VITMATTE_REPO = "vitmatte-small", "hustvl/vitmatte-small-composition-1k"


def pinned_revision(model_id: str, repo: str, lock_path: Path = LOCK) -> str:
    """The 40-hex git revision of a hub model from docs/setup/models.lock.json; a missing, mismatched or unpinned entry is an error (never the moving main branch)."""
    lock = json.loads(Path(lock_path).read_text(encoding="utf-8"))
    for m in lock.get("models", []):
        if m.get("id") == model_id:
            rev = m.get("revision")
            if m.get("repo") != repo:
                raise ValueError(f"{model_id}: lock repo {m.get('repo')!r} is not {repo!r}")
            if not isinstance(rev, str) or not re.fullmatch(r"[0-9a-f]{40}", rev):
                raise ValueError(f"{model_id}: no 40-hex revision pinned in {lock_path}")
            return rev
    raise ValueError(f"{model_id} is not in {lock_path}")


def resolve_device(device: str, cuda_available: bool | None = None) -> str:
    """auto -> cuda:0, or a RuntimeError when no CUDA GPU exists (no silent CPU fallback); cpu and cuda:N are taken as given."""
    if device != "auto":
        return device
    if cuda_available is None:
        try:
            import torch
            cuda_available = bool(torch.cuda.is_available())
        except ImportError:
            cuda_available = False
    if not cuda_available:
        raise RuntimeError(
            "--device auto found no CUDA GPU (or no torch); refusing to fall back to the CPU silently, it would take hours. "
            "Run it through the gpu-watch gate on the GPU, or pass --device cpu to accept the CPU explicitly."
        )
    return "cuda:0"


def _unload_torch_model(model: Any = None) -> None:
    if model is not None:
        del model
    gc.collect()
    torch_mod = sys.modules.get("torch")
    if torch_mod is not None and getattr(torch_mod, "cuda", None) is not None:
        if torch_mod.cuda.is_available():
            torch_mod.cuda.empty_cache()


def guided_upsample_alpha_to_full_res(alpha_small_u8: Any, full_rgb: Any, *, strict_gpu: bool | None = None) -> Any:
    """Edge-guided full-HD alpha upsample: snaps half-res ViTMatte alpha cleanly to full-HD hair/shoulder luma edges."""
    import cv2
    import numpy as np
    from PIL import Image

    rgb_arr = np.asarray(full_rgb, dtype=np.uint8) if not isinstance(full_rgb, np.ndarray) else full_rgb
    orig_h, orig_w = rgb_arr.shape[:2]
    a_sm = np.asarray(alpha_small_u8, dtype=np.uint8) if not isinstance(alpha_small_u8, np.ndarray) else alpha_small_u8
    if a_sm.shape[:2] == (orig_h, orig_w):
        return Image.fromarray(a_sm, mode="L") if not isinstance(full_rgb, np.ndarray) else a_sm

    env_dev = os.environ.get("VP_GUIDED_UPSAMPLE_DEVICE", "auto").strip().lower()
    enforce_gpu = house_standards.is_strict_gpu_mode() if strict_gpu is None else bool(strict_gpu)
    if env_dev == "cpu":
        enforce_gpu = False

    cuda_err: Exception | None = None
    try:
        import torch
        import torch.nn.functional as F
        if torch.cuda.is_available() and env_dev != "cpu":
            with torch.no_grad():
                dev = torch.device("cuda:0")
                rgb_t = torch.from_numpy(np.array(rgb_arr, copy=True)).to(device=dev, dtype=torch.float32) * (1.0 / 255.0)
                g_t = (0.2126 * rgb_t[..., 0] + 0.7152 * rgb_t[..., 1] + 0.0722 * rgb_t[..., 2]).unsqueeze(0).unsqueeze(0)
                a_sm_t = torch.from_numpy(np.ascontiguousarray(a_sm)).to(device=dev, dtype=torch.float32).unsqueeze(0).unsqueeze(0) * (1.0 / 255.0)
                p_t = F.interpolate(a_sm_t, size=(orig_h, orig_w), mode="bilinear", align_corners=False)
                def _box9(x):
                    return F.avg_pool2d(F.pad(x, (4, 4, 4, 4), mode="reflect"), kernel_size=9, stride=1)
                m_I = _box9(g_t)
                m_p = _box9(p_t)
                cov_Ip = _box9(g_t * p_t) - m_I * m_p
                var_I = _box9(g_t * g_t) - m_I * m_I
                ac = cov_Ip / (var_I + 5e-4)
                bc = m_p - ac * m_I
                sn_t = (_box9(ac) * g_t + _box9(bc)).clamp(0.0, 1.0)
                sn_t = torch.where(p_t >= 0.995, torch.ones_like(sn_t), torch.where(p_t <= 0.005, torch.zeros_like(sn_t), sn_t))
                out_u8 = (sn_t.squeeze(0).squeeze(0) * 255.0 + 0.5).to(torch.uint8).cpu().numpy()
                return Image.fromarray(out_u8, mode="L") if not isinstance(full_rgb, np.ndarray) else out_u8
    except Exception as exc:
        cuda_err = exc
    if enforce_gpu:
        detail = f": {cuda_err}" if cuda_err is not None else ": torch.cuda unavailable"
        raise RuntimeError(f"CUDA GPU guided alpha upsample required in production (no silent CPU fallback){detail}")
    a_up = cv2.resize(a_sm, (orig_w, orig_h), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
    guide = (0.2126 * rgb_arr[..., 0] + 0.7152 * rgb_arr[..., 1] + 0.0722 * rgb_arr[..., 2]).astype(np.float32) / 255.0
    snapped = np.clip(cv_bt709.guided_filter_gray(guide, a_up, radius=4, eps=5e-4), 0.0, 1.0)
    # Preserve solid interior (alpha==1) and pure exterior (alpha==0) outside the transition band
    solid_in = a_up >= 0.995
    solid_out = a_up <= 0.005
    snapped = np.where(solid_in, 1.0, np.where(solid_out, 0.0, snapped))
    out_u8 = (snapped * 255.0 + 0.5).astype(np.uint8)
    return Image.fromarray(out_u8, mode="L") if not isinstance(full_rgb, np.ndarray) else out_u8


def _compute_half_res_wh(orig_w: int, orig_h: int, max_long_side: int = 960) -> tuple[int, int]:
    """Per house `matte.refine` ('ViTMatte-small fp16 at half resolution'): cap long side at 960 (540x960 for 1080x1920), multiples of 32."""
    long_side = max(orig_w, orig_h)
    if long_side <= max_long_side:
        return orig_w, orig_h
    scale = float(max_long_side) / float(long_side)
    hw = max(32, int(round((orig_w * scale) / 32.0)) * 32)
    hh = max(32, int(round((orig_h * scale) / 32.0)) * 32)
    return hw, hh


def _autofetch_matte_models(birefnet_factory: Any, vitmatte_factory: Any) -> list[str]:
    """Ensure locked BiRefNet/ViTMatte weights exist on disk when default loaders are active."""
    warnings: list[str] = []
    for enabled, model_id in (
        (birefnet_factory is None, BIREFNET_ID),
        (vitmatte_factory is None, VITMATTE_ID),
    ):
        if not enabled:
            continue
        res = model_autofetch.ensure_locked_weights(model_id)
        if not res.ok and res.fallback_reason:
            print(f"WARN stream_matte: {res.fallback_reason}", file=sys.stderr)
            warnings.append(res.fallback_reason)
    return warnings


def _local_verified_dir(model_id: str) -> Path | None:
    on_disk, paths, _ = model_autofetch.verify_locked_entry_on_disk(model_id)
    return paths[0].parent if (on_disk and paths) else None


def _load_birefnet_predictor(device: str) -> Callable[[Any], Any]:
    import torch
    from torchvision import transforms
    from transformers import AutoModelForImageSegmentation

    rev = pinned_revision(BIREFNET_ID, BIREFNET_REPO)
    local_only = model_autofetch.is_auto_fetch_disabled()
    try:
        model = AutoModelForImageSegmentation.from_pretrained(BIREFNET_REPO, revision=rev, local_files_only=local_only, trust_remote_code=True)
    except OSError:
        local_dir = _local_verified_dir(BIREFNET_ID)
        if local_dir is None:
            raise
        model = AutoModelForImageSegmentation.from_pretrained(str(local_dir), revision=rev, local_files_only=True, trust_remote_code=True)
    model = model.to(device).eval()
    if device.startswith("cuda"):
        model = model.half()
    tfm = transforms.Compose([
        transforms.Resize((1024, 1024)),
        transforms.ToTensor(),
        transforms.Normalize([0.485, 0.456, 0.406], [0.229, 0.224, 0.225]),
    ])

    def _predict_batch(pil_list: list[Any]) -> list[Any]:
        import numpy as np
        from PIL import Image

        if not pil_list:
            return []
        sizes = [im.size for im in pil_list]
        batch = torch.stack([tfm(im) for im in pil_list], dim=0).to(device)
        if device.startswith("cuda"):
            batch = batch.half()
        with torch.no_grad():
            try:
                preds = model(batch)[-1].sigmoid().cpu()
            except RuntimeError as oom_exc:
                if "out of memory" not in str(oom_exc).lower() or len(pil_list) <= 1:
                    raise
                del batch
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                mid = max(1, len(pil_list) // 2)
                return _predict_batch(pil_list[:mid]) + _predict_batch(pil_list[mid:])
        outs = []
        for idx, (ow, oh) in enumerate(sizes):
            mask = preds[idx].squeeze().float().numpy()
            mask_u8 = (np.clip(mask, 0.0, 1.0) * 255.0).astype("uint8")
            outs.append(Image.fromarray(mask_u8, mode="L").resize((ow, oh), Image.BILINEAR))
        return outs

    def _predict(pil_rgb: Any) -> Any:
        return _predict_batch([pil_rgb])[0]

    _predict._model_ref = model  # type: ignore[attr-defined]
    _predict.predict_batch = _predict_batch  # type: ignore[attr-defined]
    return _predict


def _load_vitmatte_refiner(device: str, trimap_band_px: int, half_res: bool = True) -> Callable[[Any, Any], Any]:
    import numpy as np
    import torch
    from PIL import Image, ImageFilter
    from transformers import VitMatteForImageMatting, VitMatteImageProcessor

    rev = pinned_revision(VITMATTE_ID, VITMATTE_REPO)
    local_only = model_autofetch.is_auto_fetch_disabled()
    try:
        processor = VitMatteImageProcessor.from_pretrained(VITMATTE_REPO, revision=rev, local_files_only=local_only)
        model = VitMatteForImageMatting.from_pretrained(VITMATTE_REPO, revision=rev, local_files_only=local_only).to(device).eval()
    except OSError:
        local_dir = _local_verified_dir(VITMATTE_ID)
        if local_dir is None:
            raise
        processor = VitMatteImageProcessor.from_pretrained(str(local_dir), revision=rev, local_files_only=True)
        model = VitMatteForImageMatting.from_pretrained(str(local_dir), revision=rev, local_files_only=True).to(device).eval()
    if device.startswith("cuda"):
        model = model.half()

    def _refine(pil_rgb: Any, coarse_mask: Any) -> Any:
        orig_w, orig_h = pil_rgb.size
        ref_w, ref_h = _compute_half_res_wh(orig_w, orig_h) if half_res else (orig_w, orig_h)
        scale = float(ref_h) / float(max(1, orig_h))
        k = max(3, int(round(trimap_band_px * scale)) | 1)

        work_rgb = pil_rgb.resize((ref_w, ref_h), Image.BILINEAR) if (ref_w, ref_h) != (orig_w, orig_h) else pil_rgb
        work_coarse = coarse_mask.resize((ref_w, ref_h), Image.BILINEAR) if coarse_mask.size != (ref_w, ref_h) else coarse_mask

        fg = work_coarse.point(lambda p: 255 if p > 220 else 0)
        bg = work_coarse.point(lambda p: 255 if p < 35 else 0)
        fg_erode = fg.filter(ImageFilter.MinFilter(k))
        bg_erode = bg.filter(ImageFilter.MinFilter(k))
        fg_arr = np.asarray(fg_erode, dtype=np.uint8)
        bg_arr = np.asarray(bg_erode, dtype=np.uint8)
        trimap = np.full(fg_arr.shape, 128, dtype=np.uint8)
        trimap[bg_arr > 127] = 0
        trimap[fg_arr > 127] = 255
        inputs = processor(images=work_rgb, trimaps=Image.fromarray(trimap, mode="L"), return_tensors="pt")
        inputs = {
            key: (val.to(device).half() if device.startswith("cuda") and val.is_floating_point() else val.to(device))
            for key, val in inputs.items()
        }
        with torch.no_grad():
            alphas = model(**inputs).alphas.squeeze().float().cpu().numpy()
        if alphas.ndim == 2 and alphas.shape[0] >= ref_h and alphas.shape[1] >= ref_w:
            alphas = alphas[:ref_h, :ref_w]
        alpha_small_u8 = (np.clip(alphas, 0.0, 1.0) * 255.0).astype(np.uint8)
        if (ref_w, ref_h) == (orig_w, orig_h):
            out_img = Image.fromarray(alpha_small_u8, mode="L")
            return out_img if out_img.size == (orig_w, orig_h) else out_img.resize((orig_w, orig_h), Image.BILINEAR)
        return guided_upsample_alpha_to_full_res(alpha_small_u8, pil_rgb, strict_gpu=device.startswith("cuda") and house_standards.is_strict_gpu_mode())

    _refine._model_ref = model  # type: ignore[attr-defined]
    return _refine


def stream_matte_frames(
    in_dir: Path,
    out_dir: Path,
    trimap_band_px: int = 10,
    device: str = "auto",
    dry_run: bool = False,
    birefnet_factory: Callable[[str], Callable[[Any], Any]] | None = None,
    vitmatte_factory: Callable[[str, int], Callable[[Any, Any], Any]] | None = None,
    batch_size: int = 1,
    telemetry_report: Path | None = None,
) -> dict[str, Any]:
    """
    Streaming Stage 3 matting worker (<= the house workstation.vram ceiling):
      Pass A: batched BiRefNet (`batch_size=4` on GPU) -> coarse mask PNGs on disk
      Unload: del model + gc.collect() + torch.cuda.empty_cache()
      Pass B: half-resolution ViTMatte-Small fp16 + full-HD edge-guided alpha upsample -> straight RGBA PNGs
    """
    t0 = time.monotonic()
    frames = sorted(
        p for p in in_dir.iterdir()
        if p.is_file() and p.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}
    ) if in_dir.is_dir() else []

    eff_batch = max(1, int(batch_size))
    if dry_run:
        return {
            "ok": True,
            "dryRun": True,
            "frameCount": len(frames),
            "birefnetBatchSize": eff_batch,
            "vitmattePrecision": "fp16",
            "vitmatteResolution": "half-res-guided-upsample",
            "streamingMode": "frame-by-frame-disk",
            "maxBufferedFramesInRam": eff_batch,
            "estimatedPeakRamMb": 180,
            "estimatedPeakVramGb": 2.1,
            "trimapBandPx": trimap_band_px,
        }

    if not frames:
        raise FileNotFoundError(f"No input frames found in {in_dir}")

    resolved_device = resolve_device(device)
    autofetch_warnings = _autofetch_matte_models(birefnet_factory, vitmatte_factory)

    from PIL import Image

    out_dir.mkdir(parents=True, exist_ok=True)
    make_birefnet = birefnet_factory or _load_birefnet_predictor
    make_vitmatte = vitmatte_factory or _load_vitmatte_refiner

    with tempfile.TemporaryDirectory(prefix="matte_coarse_") as coarse_tmp:
        coarse_dir = Path(coarse_tmp)

        birefnet_fn = make_birefnet(resolved_device)
        batch_predict = getattr(birefnet_fn, "predict_batch", None)
        use_b = eff_batch if (batch_predict is not None and resolved_device.startswith("cuda")) else 1
        try:
            for start in range(0, len(frames), use_b):
                chunk_paths = frames[start : start + use_b]
                if batch_predict is not None and len(chunk_paths) > 1:
                    rgbs = []
                    for fp in chunk_paths:
                        with Image.open(fp) as im:
                            rgbs.append(im.convert("RGB"))
                    coarses = batch_predict(rgbs)
                    for fp, c_im in zip(chunk_paths, coarses):
                        c_im.save(coarse_dir / f"{fp.stem}.png")
                else:
                    for fp in chunk_paths:
                        with Image.open(fp) as img:
                            rgb = img.convert("RGB")
                            coarse = birefnet_fn(rgb)
                            coarse.save(coarse_dir / f"{fp.stem}.png")
        finally:
            model_ref = getattr(birefnet_fn, "_model_ref", None)
            del birefnet_fn
            _unload_torch_model(model_ref)

        vitmatte_fn = make_vitmatte(resolved_device, trimap_band_px)
        try:
            for frame_path in frames:
                coarse_path = coarse_dir / f"{frame_path.stem}.png"
                with Image.open(frame_path) as img, Image.open(coarse_path) as c_img:
                    rgb = img.convert("RGB")
                    alpha = vitmatte_fn(rgb, c_img.convert("L"))
                    rgba = rgb.copy()
                    rgba.putalpha(alpha)
                    rgba.save(out_dir / f"{frame_path.stem}.png")
        finally:
            model_ref = getattr(vitmatte_fn, "_model_ref", None)
            del vitmatte_fn
            _unload_torch_model(model_ref)

    elapsed_s = round(time.monotonic() - t0, 3)
    rep = {
        "ok": True,
        "dryRun": False,
        "frameCount": len(frames),
        "birefnetBatchSize": use_b,
        "vitmattePrecision": "fp16",
        "vitmatteResolution": "half-res-guided-upsample",
        "streamingMode": "frame-by-frame-disk",
        "maxBufferedFramesInRam": use_b,
        "device": resolved_device,
        "durationSec": elapsed_s,
        "outDir": str(out_dir),
    }
    if autofetch_warnings:
        rep["autofetchWarnings"] = autofetch_warnings
    if telemetry_report is not None:
        rec = pipeline_telemetry.PipelineTelemetryRecorder(telemetry_report)
        rec.record_stage(
            "presenter_matting_frames",
            duration_s=elapsed_s,
            backend=f"BiRefNet(batch={use_b})+ViTMatte-halfres-guided",
            frames=len(frames),
            note="; ".join(autofetch_warnings),
            settings={"trimap_band_px": trimap_band_px, "device": resolved_device, "batch_size": use_b},
        )
        rec.save()
    return rep


def stream_matte_video(
    in_video: Path,
    alpha_out: Path,
    trimap_band_px: int = 10,
    device: str = "auto",
    batch_size: int = 1,
    birefnet_stride: int = 1,
    stride_motion_thr: float = 6.5,
    fused_post: bool = False,
    birefnet_factory: Callable[[str], Callable[[Any], Any]] | None = None,
    vitmatte_factory: Callable[[str, int], Callable[[Any, Any], Any]] | None = None,
    telemetry_report: Path | None = None,
    dry_run: bool = False,
    allow_cpu_fallback: bool = False,
) -> dict[str, Any]:
    """Direct video-to-alpha-video streaming matting: zero temporary PNG disk I/O (eliminates 3,600 PNG writes!)."""
    import numpy as np
    from PIL import Image

    t0 = time.monotonic()
    if not in_video.is_file():
        raise FileNotFoundError(f"Input video not found: {in_video}")
    if not dry_run and alpha_out.suffix.lower() != ".mkv" and not allow_cpu_fallback and house_standards.is_strict_gpu_mode():
        raise RuntimeError(
            f"Refusing silent CPU libx264 alpha intermediate for {alpha_out} in strict GPU mode; "
            "use a .mkv FFV1 lossless intermediate or pass --allow-cpu-fallback (or set CHAOSCUT_ALLOW_CPU_TESTS=1 for CPU-only tests)."
        )
    resolved_device = resolve_device(device)

    w, h, fps_str, _ = ffmpeg_safe.probe_video_stream(in_video)
    cw, ch = _compute_half_res_wh(w, h)
    eff_batch = max(1, int(batch_size))
    eff_stride = max(1, int(birefnet_stride))
    if dry_run:
        return {
            "ok": True,
            "dryRun": True,
            "streamingMode": "direct-video-pipe-zero-png",
            "width": w,
            "height": h,
            "fps": fps_str,
            "birefnetBatchSize": eff_batch,
            "birefnetStride": eff_stride,
            "fusedPost": bool(fused_post),
            "vitmatteResolution": f"{cw}x{ch}->guided->{w}x{h}",
            "device": resolved_device,
            "trimapBandPx": trimap_band_px,
            "alphaOut": str(alpha_out),
        }

    autofetch_warnings = _autofetch_matte_models(birefnet_factory, vitmatte_factory)

    make_birefnet = birefnet_factory or _load_birefnet_predictor
    make_vitmatte = vitmatte_factory or _load_vitmatte_refiner

    # Pass A: stream RGB frames directly from FFmpeg into batched BiRefNet; store compact half-res grayscale coarse masks in temp raw pipe file
    alpha_out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix="matte_coarse_stream_", suffix=".raw", dir=alpha_out.parent, delete=True
    ) as coarse_raw:
        birefnet_fn = make_birefnet(resolved_device)
        batch_predict = getattr(birefnet_fn, "predict_batch", None)
        use_b = eff_batch if (batch_predict is not None and resolved_device.startswith("cuda")) else 1
        frame_count = 0
        rd1 = None
        pass_a_failed = False
        rd1_rc = 0
        try:
            rd1 = subprocess.Popen(
                ["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-threads", "7", "-i", str(in_video), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                stdout=subprocess.PIPE,
            )
            assert rd1.stdout is not None
            nbytes = w * h * 3
            stride_reused = 0
            pending_slots: list[tuple[bool, Any]] = []
            key_imgs: list[Any] = []
            last_key_sub: np.ndarray | None = None
            last_coarse_bytes: bytes | None = None

            def _flush_pending() -> None:
                nonlocal frame_count, last_coarse_bytes, stride_reused
                outs_iter = iter(
                    batch_predict(key_imgs) if (batch_predict is not None and len(key_imgs) > 1) else [birefnet_fn(im) for im in key_imgs]
                ) if key_imgs else iter(())
                for is_key, _ in pending_slots:
                    if is_key or last_coarse_bytes is None:
                        c_im = next(outs_iter)
                        c_sm = c_im.resize((cw, ch), Image.BILINEAR) if c_im.size != (cw, ch) else c_im
                        last_coarse_bytes = np.asarray(c_sm, dtype=np.uint8).tobytes()
                    else:
                        stride_reused += 1
                    coarse_raw.write(last_coarse_bytes)
                    frame_count += 1
                pending_slots.clear()
                key_imgs.clear()

            seen_idx = 0
            while True:
                buf = rd1.stdout.read(nbytes)
                if len(buf) < nbytes:
                    break
                arr_rgb = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
                sub = arr_rgb[::8, ::8].astype(np.int16)
                need_key = (
                    eff_stride <= 1
                    or seen_idx % eff_stride == 0
                    or last_key_sub is None
                    or float(np.abs(sub - last_key_sub).mean()) >= float(stride_motion_thr)
                )
                seen_idx += 1
                if need_key:
                    last_key_sub = sub
                    im_pil = Image.fromarray(arr_rgb, mode="RGB")
                    pending_slots.append((True, None))
                    key_imgs.append(im_pil)
                else:
                    pending_slots.append((False, None))
                if len(key_imgs) >= use_b or len(pending_slots) >= max(use_b * eff_stride, 8):
                    _flush_pending()
            if pending_slots:
                _flush_pending()
            coarse_raw.flush()
        except BaseException:
            pass_a_failed = True
            raise
        finally:
            if rd1 is not None:
                if pass_a_failed and rd1.poll() is None:
                    with contextlib.suppress(ProcessLookupError):
                        rd1.kill()
                if rd1.stdout:
                    with contextlib.suppress(OSError):
                        rd1.stdout.close()
                rd1_rc = rd1.wait()
            model_ref = getattr(birefnet_fn, "_model_ref", None)
            del birefnet_fn
            _unload_torch_model(model_ref)
        if rd1_rc != 0:
            raise RuntimeError(f"FFmpeg Pass A decode failed ({rd1_rc}) on {in_video}")

        if frame_count == 0:
            raise RuntimeError(f"Decoded 0 video frames from {in_video}")

        # Pass B: stream RGB frames + coarse raw file through half-res ViTMatte + guided full-HD upsample straight into FFV1 alpha MKV
        coarse_raw.seek(0)
        vitmatte_fn = make_vitmatte(resolved_device, trimap_band_px)
        enc_args = (
            ["-c:v", "ffv1", "-level", "3", "-pix_fmt", "gray"]
            if alpha_out.suffix.lower() == ".mkv"
            else [
                "-vf", "scale=in_range=full:out_range=tv",
                "-c:v", "libx264", "-crf", "12", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            ]
        )
        rd2 = None
        wr = None
        rd2_rc = 0
        rc = 0
        wr_close_err = None
        pass_b_failed = False
        try:
            rd2 = subprocess.Popen(
                ["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-threads", "2", "-i", str(in_video), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                stdout=subprocess.PIPE,
            )
            wr = subprocess.Popen(
                [
                    "nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_threads", "1",
                    "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", fps_str,
                    "-i", "-", "-threads", "4", *enc_args, "-an", str(alpha_out),
                ],
                stdin=subprocess.PIPE,
            )
            assert rd2.stdout is not None and wr.stdin is not None
            nbytes_rgb = w * h * 3
            nbytes_c = cw * ch
            post_state = None
            if fused_post:
                fmp_dir = str(Path(__file__).resolve().parents[2] / "skills/video-matting-flicker-free/scripts")
                if fmp_dir not in sys.path:
                    sys.path.insert(0, fmp_dir)
                import fused_matte_post as fmp  # noqa: E402
                post_state = fmp.FusedMattePostState(device=resolved_device, allow_cpu_fallback=(resolved_device == "cpu"))
            for _ in range(frame_count):
                rbuf = rd2.stdout.read(nbytes_rgb)
                cbuf = coarse_raw.read(nbytes_c)
                if len(rbuf) < nbytes_rgb or len(cbuf) < nbytes_c:
                    break
                rgb_np = np.frombuffer(rbuf, np.uint8).reshape(h, w, 3)
                pil_rgb = Image.fromarray(rgb_np, mode="RGB")
                pil_c = Image.fromarray(np.frombuffer(cbuf, np.uint8).reshape(ch, cw), mode="L")
                alpha_u8 = np.asarray(vitmatte_fn(pil_rgb, pil_c), dtype=np.uint8)
                if post_state is not None:
                    alpha_u8, _ = post_state.step(alpha_u8, rgb_np)
                wr.stdin.write(alpha_u8.tobytes())
        except BaseException:
            pass_b_failed = True
            raise
        finally:
            if rd2 is not None:
                if pass_b_failed and rd2.poll() is None:
                    with contextlib.suppress(ProcessLookupError):
                        rd2.kill()
                if rd2.stdout:
                    with contextlib.suppress(OSError):
                        rd2.stdout.close()
                rd2_rc = rd2.wait()
            if wr is not None:
                if pass_b_failed and wr.poll() is None:
                    with contextlib.suppress(ProcessLookupError):
                        wr.kill()
                if wr.stdin:
                    try:
                        wr.stdin.close()
                    except OSError as exc:
                        wr_close_err = exc
                rc = wr.wait()
            model_ref = getattr(vitmatte_fn, "_model_ref", None)
            del vitmatte_fn
            _unload_torch_model(model_ref)
            if not pass_b_failed:
                if rd2_rc != 0:
                    raise RuntimeError(f"FFmpeg Pass B decode failed ({rd2_rc}) on {in_video}")
                if wr_close_err is not None:
                    raise wr_close_err
                if rc != 0:
                    raise RuntimeError(f"FFmpeg alpha writer failed ({rc}) on {alpha_out}")

    elapsed_s = round(time.monotonic() - t0, 3)
    rep = {
        "ok": True,
        "streamingMode": "direct-video-pipe-zero-png",
        "frameCount": frame_count,
        "birefnetBatchSize": use_b,
        "birefnetStride": eff_stride,
        "birefnetStrideReusedFrames": stride_reused,
        "fusedPost": bool(fused_post),
        "vitmatteResolution": f"{cw}x{ch}->guided->{w}x{h}",
        "device": resolved_device,
        "durationSec": elapsed_s,
        "alphaOut": str(alpha_out),
    }
    if autofetch_warnings:
        rep["autofetchWarnings"] = autofetch_warnings
    if telemetry_report is not None:
        rec = pipeline_telemetry.PipelineTelemetryRecorder(telemetry_report)
        rec.record_stage(
            "stream_matte",
            duration_s=elapsed_s,
            backend=f"BiRefNet(batch={use_b})+ViTMatte({cw}x{ch}->guided->{w}x{h})",
            compute_backend="cpu" if resolved_device == "cpu" else "gpu",
            frames=frame_count,
            note="; ".join(autofetch_warnings),
            settings={"trimap_band_px": trimap_band_px, "device": resolved_device, "batch_size": use_b},
        )
        rec.save()
    return rep


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--in", dest="in_dir", type=Path, default=None, help="Input directory of frames (PNG/JPG)")
    ap.add_argument("--out", dest="out_dir", type=Path, default=None, help="Output directory of straight RGBA PNGs")
    ap.add_argument("--in-video", dest="in_video", type=Path, default=None, help="Direct input video (zero-PNG streaming mode)")
    ap.add_argument("--alpha-out", dest="alpha_out", type=Path, default=None, help="Direct output alpha video (.mkv FFV1 or .mp4)")
    ap.add_argument("--trimap-band-px", type=int, default=10)
    ap.add_argument("--batch-size", type=int, default=1, help="BiRefNet GPU batch size (default: 1; stays ~2.65 GB vs ~5.66 GB at 4 on 6 GB GPUs)")
    ap.add_argument("--birefnet-stride", type=int, default=1, help="Motion-gated BiRefNet coarse frame stride (default: 1)")
    ap.add_argument("--fused-post", action="store_true", help="Run single-pass fused hole-fill + EMA + SDF choke on Pass B")
    ap.add_argument("--device", default="auto", help="auto = CUDA only (refuses without a GPU); cpu = explicit CPU; cuda:N")
    ap.add_argument("--telemetry-report", type=Path, default=None, help="Optional episode debug_report.json path")
    ap.add_argument("--allow-cpu-fallback", action="store_true", help="Allow explicit non-.mkv libx264 alpha output in strict GPU mode")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.in_video is not None or a.alpha_out is not None:
            if a.in_video is None or a.alpha_out is None:
                raise ValueError("--in-video and --alpha-out must be provided together")
            rep = stream_matte_video(
                a.in_video, a.alpha_out, trimap_band_px=a.trimap_band_px,
                device=a.device, batch_size=a.batch_size,
                birefnet_stride=a.birefnet_stride, fused_post=a.fused_post,
                telemetry_report=a.telemetry_report,
                dry_run=a.dry_run,
                allow_cpu_fallback=a.allow_cpu_fallback,
            )
        else:
            if a.in_dir is None or a.out_dir is None:
                raise ValueError("Provide either (--in DIR --out DIR) or (--in-video VIDEO --alpha-out VIDEO)")
            rep = stream_matte_frames(
                a.in_dir, a.out_dir, a.trimap_band_px, a.device, a.dry_run,
                batch_size=a.batch_size, telemetry_report=a.telemetry_report,
            )
    except (FileNotFoundError, ImportError, RuntimeError, ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "errorType": type(exc).__name__}), file=sys.stderr)
        return 2
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
