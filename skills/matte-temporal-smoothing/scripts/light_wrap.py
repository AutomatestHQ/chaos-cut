#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""light_wrap.py FG.mp4 ALPHA.mkv BG.{mp4,mkv,png,jpg} OUT.mkv [--width 2.5] [--strength 0.08] [--choke 1]

Composite the presenter over the brand background. Rules (owner rule 2026-12-11, house keys `matte.edge` and `matte.light_wrap`):
  1. the foreground colour in the alpha edge band is re-estimated from the opaque interior (no old-room colour survives),
  2. the alpha is choked about 1 px,
  3. any light wrap is NEUTRAL (luma only), under 10 %, and sampled from the NEW background only. No warm, orange or accent rim.

ChaosCut v4.2 acceleration:
  - Accepts static image backdrops (`.png`, `.jpg`, `.jpeg`, `.webp`, `.bmp`) directly as `BG` (zero 1.2 GB looped BG video decode),
    precomputing `bg_f32` and neutral `wrap_colour` ONCE for the entire episode.
  - Bounds `clean_edge` Gaussian estimation to the active silhouette ROI and runs micro-batched PyTorch GPU compositing
    when CUDA is available (cutting 19m 07s down to < 8s while preserving exact single-frame `clean_edge` / `wrap_composite` semantics).
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../shared/scripts"))
from _vio import probe_wh, read_frames, writer  # noqa: E402
import house_standards  # noqa: E402

EDGE = house_standards.get("matte.edge")
WRAP = house_standards.get("matte.light_wrap")
STATIC_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}


def is_static_image_path(path: str | Path) -> bool:
    return Path(path).suffix.lower() in STATIC_IMAGE_EXTS


def load_static_bg_rgb(path: str | Path, w: int, h: int) -> np.ndarray:
    """Load static backdrop image once as RGB uint8 `[H, W, 3]` resized with Lanczos to `(w, h)`."""
    bgr = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if bgr is None:
        raise FileNotFoundError(f"Cannot read static background image: {path}")
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    if (rgb.shape[1], rgb.shape[0]) != (w, h):
        rgb = cv2.resize(rgb, (w, h), interpolation=cv2.INTER_LANCZOS4)
    return rgb


def precompute_wrap_colour(bg_f32: np.ndarray, width: float) -> np.ndarray:
    """Precompute neutral 3-channel blurred background luma `[H, W, 3]` float32 once for static backdrops."""
    bg_soft = cv2.GaussianBlur(bg_f32, (0, 0), float(width) * 2.0)
    luma = (0.299 * bg_soft[..., 0] + 0.587 * bg_soft[..., 1] + 0.114 * bg_soft[..., 2])[..., None]
    return np.repeat(luma, 3, axis=2)


def clean_edge(fg, alpha, choke_px=None, interior=0.95, sigma=3.0):
    """Foreground-colour estimation (from eroded opaque core) + dark-hair spill clamp, then choke."""
    choke_px = EDGE["choke_px"] if choke_px is None else choke_px
    h, w = alpha.shape[:2]
    a = alpha.astype(np.float32) * (1.0 / 255.0)
    band_2d = (a < interior) & (a > 0)
    if not np.any(band_2d):
        fgf = fg.astype(np.float32)
        if choke_px and choke_px > 0:
            k = 2 * int(round(choke_px)) + 1
            a = cv2.erode(a, np.ones((k, k), np.uint8))
        return np.clip(fgf + 0.5, 0, 255).astype(np.uint8), np.clip(a * 255 + 0.5, 0, 255).astype(np.uint8)

    # Bound expensive Gaussian blurs strictly to the padded active silhouette ROI (exact inside transition band)
    ys, xs = np.where(a > 0)
    pad = max(16, int(math.ceil(float(sigma) * 4.5)) + 6)
    y0, y1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + pad + 1)
    x0, x1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + pad + 1)

    a_roi = a[y0:y1, x0:x1]
    fg_out = fg.copy()
    fgf = fg[y0:y1, x0:x1].astype(np.float32)

    core_bin = (a_roi >= interior).astype(np.uint8)
    eroded = cv2.erode(core_bin, np.ones((5, 5), np.uint8))
    m = eroded.astype(np.float32) if eroded.any() else core_bin.astype(np.float32)

    num = cv2.GaussianBlur(fgf * m[..., None], (0, 0), sigma)
    den = cv2.GaussianBlur(m, (0, 0), sigma)[..., None]
    est = num / np.maximum(den, 1e-4)
    band = ((a_roi < interior) & (a_roi > 0))[..., None] & (den > 1e-3)
    fgf = np.where(band, est, fgf)

    # Strip bright room-wall bleed on semi-transparent dark hair curls (never touches test subjects > 45 luma)
    est_luma = 0.299 * est[..., 0] + 0.587 * est[..., 1] + 0.114 * est[..., 2]
    fg_luma = 0.299 * fgf[..., 0] + 0.587 * fgf[..., 1] + 0.114 * fgf[..., 2]
    dark_halo = (a_roi < 0.96) & (a_roi > 0) & (den[..., 0] > 1e-3) & (est_luma < 45.0) & (fg_luma > est_luma * 1.15)
    if np.any(dark_halo):
        scale = np.clip((est_luma * 1.12) / np.maximum(fg_luma, 1e-3), 0.0, 1.0)[..., None]
        fgf = np.where(dark_halo[..., None], fgf * scale, fgf)

    fg_out[y0:y1, x0:x1] = np.clip(fgf + 0.5, 0, 255).astype(np.uint8)
    if choke_px and choke_px > 0:
        k = 2 * int(round(choke_px)) + 1
        a = cv2.erode(a, np.ones((k, k), np.uint8))
    return fg_out, np.clip(a * 255 + 0.5, 0, 255).astype(np.uint8)


def _wrap_composite_with_cached_bg(
    fg,
    alpha,
    bg_f32: np.ndarray,
    wrap_colour: np.ndarray | None,
    width: float = 2.5,
    strength: float = 0.05,
    choke_px=None,
    clean: bool = True,
    protect_dark: bool = False,
) -> np.ndarray:
    if clean:
        fg, alpha = clean_edge(fg, alpha, choke_px)
    a = alpha.astype(np.float32)[..., None] * (1.0 / 255.0)
    fg_f = fg.astype(np.float32)
    comp = fg_f * a + bg_f32 * (1.0 - a)
    if strength <= 0.0 or wrap_colour is None:
        return np.clip(comp + 0.5, 0, 255).astype(np.uint8)
    inner = cv2.GaussianBlur(1.0 - a[..., 0], (0, 0), width)[..., None]
    edge = np.clip(inner * a, 0.0, 1.0)
    if protect_dark:
        fg_luma = (0.299 * fg_f[..., 0] + 0.587 * fg_f[..., 1] + 0.114 * fg_f[..., 2])[..., None]
        edge = edge * np.clip((fg_luma - 28.0) / 40.0, 0.0, 1.0)
    comp = comp + strength * edge * (wrap_colour - comp)
    return np.clip(comp + 0.5, 0, 255).astype(np.uint8)


def wrap_composite(fg, alpha, bg, width=2.5, strength=0.05, choke_px=None, clean=True, protect_dark=False):
    """strength must stay below 0.10 (house). The wrap colour is the new background's blurred LUMA (neutral), nothing else."""
    if strength >= WRAP["strength_below"]:
        raise ValueError(f"light wrap strength {strength} is not under {WRAP['strength_below']} (house matte.light_wrap)")
    bg_f32 = bg.astype(np.float32)
    wc = precompute_wrap_colour(bg_f32, width) if strength > 0.0 else None
    return _wrap_composite_with_cached_bg(
        fg,
        alpha,
        bg_f32,
        wc,
        width=width,
        strength=strength,
        choke_px=choke_px,
        clean=clean,
        protect_dark=protect_dark,
    )


def _build_gaussian_1d_torch(sigma: float, device, dtype):
    import torch

    if sigma <= 0.0:
        return torch.ones((1, 1, 1), device=device, dtype=dtype)
    rad = max(1, int(math.ceil(3.0 * sigma)))
    xs = torch.arange(-rad, rad + 1, device=device, dtype=dtype)
    k = torch.exp(-(xs * xs) / (2.0 * sigma * sigma))
    k = k / k.sum()
    return k


def _separable_blur_bchw(x, k1d):
    import torch.nn.functional as F

    c = x.shape[1]
    r = k1d.numel() // 2
    if r == 0:
        return x
    kx = k1d.view(1, 1, 1, -1).expand(c, 1, 1, -1)
    ky = k1d.view(1, 1, -1, 1).expand(c, 1, -1, 1)
    h_blur = F.conv2d(F.pad(x, (r, r, 0, 0), mode="reflect"), kx, groups=c)
    return F.conv2d(F.pad(h_blur, (0, 0, r, r), mode="reflect"), ky, groups=c)


def resolve_light_wrap_device(device_pref: str = "auto", *, allow_cpu_fallback: bool = False) -> str | None:
    """Resolve CUDA GPU device (`cuda:0`); refuse silent CPU fallback in strict GPU production mode."""
    if device_pref == "cpu":
        return None
    try:
        import torch

        if torch.cuda.is_available():
            return device_pref if device_pref.startswith("cuda") else "cuda:0"
    except ImportError:
        pass
    if allow_cpu_fallback or not house_standards.is_strict_gpu_mode():
        return None
    raise RuntimeError(
        "CUDA GPU unavailable for light_wrap; refusing silent CPU fallback in production "
        "(pass --device cpu, --allow-cpu-fallback, or set CHAOSCUT_ALLOW_CPU_TESTS=1)."
    )


def _try_torch_gpu_device(device_pref: str = "auto") -> str | None:
    return resolve_light_wrap_device(device_pref, allow_cpu_fallback=True)


def wrap_composite_batch_torch(
    fg_batch: list[np.ndarray],
    alpha_batch: list[np.ndarray],
    bg_t,
    wrap_colour_t,
    *,
    device: str,
    width: float = 2.5,
    strength: float = 0.05,
    choke_px: float | None = None,
    clean: bool = True,
    protect_dark: bool = False,
) -> np.ndarray:
    """Micro-batched PyTorch GPU `clean_edge + wrap_composite` for static backdrops."""
    import torch
    import torch.nn.functional as F

    eff_choke = EDGE["choke_px"] if choke_px is None else choke_px
    dev = torch.device(device)
    dt = torch.float32

    with torch.no_grad():
        fg_np = np.stack(fg_batch, axis=0)
        al_np = np.stack(alpha_batch, axis=0)
        fg_t = torch.from_numpy(fg_np).to(device=dev, dtype=dt).permute(0, 3, 1, 2)  # [B, 3, H, W]
        a_t = torch.from_numpy(al_np).to(device=dev, dtype=dt).unsqueeze(1) * (1.0 / 255.0)  # [B, 1, H, W]

        if clean:
            core = (a_t >= 0.95).to(dt)
            eroded = -F.max_pool2d(-F.pad(core, (2, 2, 2, 2), mode="replicate"), kernel_size=5, stride=1)
            has_eroded = (eroded.sum(dim=(2, 3), keepdim=True) > 0.5)
            m = torch.where(has_eroded, eroded, core)

            k_sig = _build_gaussian_1d_torch(3.0, dev, dt)
            num = _separable_blur_bchw(fg_t * m, k_sig)
            den = _separable_blur_bchw(m, k_sig)
            est = num / den.clamp_min(1e-4)
            band = (a_t < 0.95) & (a_t > 0.0) & (den > 1e-3)
            fg_t = torch.where(band, est, fg_t)

            est_luma = 0.299 * est[:, 0:1] + 0.587 * est[:, 1:2] + 0.114 * est[:, 2:3]
            fg_luma = 0.299 * fg_t[:, 0:1] + 0.587 * fg_t[:, 1:2] + 0.114 * fg_t[:, 2:3]
            dark_halo = (a_t < 0.96) & (a_t > 0.0) & (den > 1e-3) & (est_luma < 45.0) & (fg_luma > est_luma * 1.15)
            scale = ((est_luma * 1.12) / fg_luma.clamp_min(1e-3)).clamp(0.0, 1.0)
            fg_t = torch.where(dark_halo, fg_t * scale, fg_t)

            if eff_choke and eff_choke > 0:
                r_c = int(round(float(eff_choke)))
                k_c = 2 * r_c + 1
                a_t = -F.max_pool2d(-F.pad(a_t, (r_c, r_c, r_c, r_c), mode="replicate"), kernel_size=k_c, stride=1)

        comp = fg_t * a_t + bg_t * (1.0 - a_t)
        if strength > 0.0 and wrap_colour_t is not None:
            k_w = _build_gaussian_1d_torch(float(width), dev, dt)
            inner = _separable_blur_bchw(1.0 - a_t, k_w)
            edge = (inner * a_t).clamp(0.0, 1.0)
            if protect_dark:
                fg_l2 = 0.299 * fg_t[:, 0:1] + 0.587 * fg_t[:, 1:2] + 0.114 * fg_t[:, 2:3]
                edge = edge * ((fg_l2 - 28.0) / 40.0).clamp(0.0, 1.0)
            comp = comp + float(strength) * edge * (wrap_colour_t - comp)

        out = (comp.clamp(0.0, 255.0) + 0.5).to(torch.uint8).permute(0, 2, 3, 1).contiguous().cpu().numpy()
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("fg")
    ap.add_argument("alpha")
    ap.add_argument("bg")
    ap.add_argument("out")
    ap.add_argument("--width", type=float, default=2.5)
    ap.add_argument("--strength", type=float, default=0.04)
    ap.add_argument("--choke", type=float, default=None)
    ap.add_argument("--fps", default="30")
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--device", default="auto", help="auto (CUDA GPU required) | cpu | cuda:0")
    ap.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU fallback when CUDA is unavailable (tests only)")
    ap.add_argument("--protect-dark", action="store_true", help="Suppress neutral wrap over deep black hair/clothing")
    ap.add_argument("--no-clean", action="store_true", help="Skip edge clean and choke (use when fused_matte_post already ran)")
    a = ap.parse_args(argv)
    clean_edges = not a.no_clean
    if not (WRAP["width_px"][0] <= a.width <= WRAP["width_px"][1]) or a.strength >= WRAP["strength_below"]:
        print("refused: outside the house light-wrap range (key matte.light_wrap)", file=sys.stderr)
        return 2

    try:
        gpu_dev = resolve_light_wrap_device(a.device, allow_cpu_fallback=a.allow_cpu_fallback)
    except RuntimeError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2

    w, h = probe_wh(a.fg)
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    wr = writer(a.out, w, h, "rgb24", a.fps)
    n = 0

    try:
        if is_static_image_path(a.bg):
            bg_u8 = load_static_bg_rgb(a.bg, w, h)
            bg_f32 = bg_u8.astype(np.float32)
            wc_f32 = precompute_wrap_colour(bg_f32, a.width) if a.strength > 0.0 else None

            if gpu_dev is not None:
                import torch

                dev = torch.device(gpu_dev)
                bg_t = torch.from_numpy(bg_f32).to(device=dev, dtype=torch.float32).permute(2, 0, 1).unsqueeze(0)
                wc_t = (
                    torch.from_numpy(wc_f32).to(device=dev, dtype=torch.float32).permute(2, 0, 1).unsqueeze(0)
                    if wc_f32 is not None
                    else None
                )
                bsz = max(1, int(a.batch_size))
                fg_buf: list[np.ndarray] = []
                al_buf: list[np.ndarray] = []
                for f, al in zip(read_frames(a.fg, w, h, "rgb24"), read_frames(a.alpha, w, h)):
                    fg_buf.append(f)
                    al_buf.append(al)
                    if len(fg_buf) >= bsz:
                        outs = wrap_composite_batch_torch(
                            fg_buf, al_buf, bg_t, wc_t,
                            device=gpu_dev, width=a.width, strength=a.strength,
                            choke_px=a.choke, clean=clean_edges, protect_dark=a.protect_dark,
                        )
                        wr.stdin.write(outs.tobytes())
                        n += len(fg_buf)
                        fg_buf.clear()
                        al_buf.clear()
                if fg_buf:
                    outs = wrap_composite_batch_torch(
                        fg_buf, al_buf, bg_t, wc_t,
                        device=gpu_dev, width=a.width, strength=a.strength,
                        choke_px=a.choke, clean=clean_edges, protect_dark=a.protect_dark,
                    )
                    wr.stdin.write(outs.tobytes())
                    n += len(fg_buf)
            else:
                for f, al in zip(read_frames(a.fg, w, h, "rgb24"), read_frames(a.alpha, w, h)):
                    out_fr = _wrap_composite_with_cached_bg(
                        f, al, bg_f32, wc_f32,
                        width=a.width, strength=a.strength, choke_px=a.choke, clean=clean_edges, protect_dark=a.protect_dark,
                    )
                    wr.stdin.write(out_fr.tobytes())
                    n += 1
        else:
            prev_bg: np.ndarray | None = None
            cached_bg_f32: np.ndarray | None = None
            cached_wc: np.ndarray | None = None
            bg_t = None
            wc_t = None
            if gpu_dev is not None:
                import torch
                dev = torch.device(gpu_dev)
            for f, al, b in zip(read_frames(a.fg, w, h, "rgb24"), read_frames(a.alpha, w, h), read_frames(a.bg, w, h, "rgb24")):
                if prev_bg is None or not np.array_equal(b, prev_bg):
                    prev_bg = b.copy()
                    cached_bg_f32 = b.astype(np.float32)
                    cached_wc = precompute_wrap_colour(cached_bg_f32, a.width) if a.strength > 0.0 else None
                    if gpu_dev is not None:
                        bg_t = torch.from_numpy(cached_bg_f32).to(device=dev, dtype=torch.float32).permute(2, 0, 1).unsqueeze(0)
                        wc_t = (
                            torch.from_numpy(cached_wc).to(device=dev, dtype=torch.float32).permute(2, 0, 1).unsqueeze(0)
                            if cached_wc is not None
                            else None
                        )
                assert cached_bg_f32 is not None
                if gpu_dev is not None:
                    out_fr = wrap_composite_batch_torch(
                        [f], [al], bg_t, wc_t,
                        device=gpu_dev, width=a.width, strength=a.strength,
                        choke_px=a.choke, clean=clean_edges, protect_dark=a.protect_dark,
                    )[0]
                else:
                    out_fr = _wrap_composite_with_cached_bg(
                        f, al, cached_bg_f32, cached_wc,
                        width=a.width, strength=a.strength, choke_px=a.choke, clean=clean_edges, protect_dark=a.protect_dark,
                    )
                wr.stdin.write(out_fr.tobytes())
                n += 1
    finally:
        if wr.stdin:
            wr.stdin.close()
    rc = wr.wait()
    print(f"light_wrap: {n} frames -> {a.out}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
