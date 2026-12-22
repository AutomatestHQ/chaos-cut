#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""character_video_denoise.py — Character-Aware 4-Zone Neural (`FastDVDnet` MIT) & Motion-Compensated Video Denoiser.

Upstream ChaosCut (`the upstream repository`) Level-3 engine for
`skills/temporal-denoise/scripts/character_video_denoise.py` (aspect owner: `cards/aspects/denoise.md`).

Solves the uniform-denoise failure mode documented in `references/house/revamp-quality-findings.md` §8.10
(where unmasked global FastDVDnet beat fftdnoiz on face speckle/boil 0.28%/1.10 vs 0.31%/1.40, but lost on beard
and shirt detail 0.74 vs 1.52 and made skin look waxy) by combining:
  1. Dedicated MIT `FastDVDnet` (`m-tassano/fastdvdnet`, locked in `docs/setup/models.lock.json#fastdvdnet`) driven
     by a 4-zone spatially adaptive 2D `noise_map` (`0.25x` in `W_detail`, `1.05x` in `W_skin`, `1.35x` in `W_torso`,
     `1.45x` in `W_bg`), 3-slot `temp1` triplet ring-buffer caching (2.0x neural speedup, `< 950 MiB` fp16 VRAM),
     and conservative `0.35` detail-zone neural blending.
  2. Fail-fast strict-GPU enforcement in production when PyTorch, CUDA, or `model.pth` is absent (`--require-neural`
     or default strict-GPU mode); `dis-wiener` fallback runs only with `--allow-cpu-fallback`, `CHAOSCUT_ALLOW_CPU_TESTS=1`,
     `CHAOSCUT_STRICT_GPU=0`, `--device cpu`, or `--backend dis-wiener`.
  3. Dark-shadow chroma mottle suppression on low-saturation dark clothing/hair (`Y <= dark_chroma_clamp_luma_max`),
     3-frame motion-aligned coherent pore-coring lock (zero waxy skin), strided `YuNet` tracking, and pipeline telemetry.
"""

from __future__ import annotations

import argparse
from collections import OrderedDict, deque
from dataclasses import asdict, dataclass
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Iterator

import cv2
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT / "shared/scripts"))
import house_standards  # noqa: E402
import model_autofetch  # noqa: E402
import pipeline_telemetry  # noqa: E402
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import gpu_fused_denoise  # noqa: E402
from cv_bt709 import (  # noqa: E402
    bgr_to_ycrcb_bt709,
    guided_filter_gray as edge_guided_smooth,
    immerkaer_sigma,
    ycrcb_to_bgr_bt709,
    ycrcb_to_yuv444p_u8 as _ycrcb_to_yuv444p_u8,
    yuv444p_to_ycrcb_f32 as _yuv444p_to_ycrcb_f32,
)

YUNET_DEFAULT = REPO_ROOT / "shared/face_models/face_detection_yunet_2023mar.onnx"
MODELS_LOCK = REPO_ROOT / "docs/setup/models.lock.json"

ALLOWED_BACKENDS = ("fastdvdnet-masked", "raft-scunet", "dis-wiener", "fftdnoiz-region")

PERMITTED_SPDX_MODELS = frozenset({
    "ffmpeg",
    "ffprobe",
    "opencv",
    "opencv-python",
    "yunet",
    "mediapipe",
    "birefnet",
    "ben2-base",
    "vitmatte-small",
    "deepfilternet",
    "deepfilternet3",
    "dis-wiener",
    "fftdnoiz",
    "fftdnoiz-region",
    "fastdvdnet",
    "fastdvdnet-masked",
    "scunet",
    "scunet-real-psnr",
})

EXPERIMENTAL_AB_SPDX_MODELS = frozenset({
    "fsrcnnx",
    "span-x2",
    "libplacebo",
    "raft-small",
    "raft-scunet",
})

BLOCKED_NONCOMMERCIAL = frozenset({
    "rvrt",
    "rvrt-tiled",
    "jingyunliang/rvrt",
    "gfpgan",
    "codeformer",
    "restoreformer",
    "realesrgan",
    "real-esrgan",
    "realesr-general-x4v3",
    "realesrgan-x4v3",
    "realesrgan-anime",
    "realesrgan-x4plus-anime-6b",
    "realesrgan_x4plus_anime_6b",
    "anime_6b",
    "insightface",
    "insightface-buffalo_l",
    "buffalo_l",
    "wav2lip",
    "sadtalker",
    "v-express",
    "rvm",
    "robustvideomatting",
    "matanyone",
    "rmbg",
    "rmbg-1.4",
    "rmbg-2.0",
    "lbm",
    "lbm-relighting",
    "relightvid",
    "unirelight",
    "flux.1-dev",
    "ic-light",
    "ic-light-flux-dev",
    "yolo",
    "ultralytics",
    "ultralytics-yolo",
    "facebook-denoiser",
    "uvr-deecho-dereverb",
    "mdx-net",
    "voicefixer",
})


class CharacterDenoiseRefusal(SystemExit):
    """Raised when SPDX firewall, backend guard, or upscale cap refuses execution (exit code 2)."""

    def __init__(self, message: str) -> None:
        super().__init__(2)
        self.message = message


def filter_plausible_yunet_detection(
    faces: Any,
    frame_h: int,
    prev_det: np.ndarray | None = None,
    *,
    max_y_frac: float = 0.55,
    max_jump_frac: float = 0.18,
) -> np.ndarray | None:
    """Reject lower-frame false boxes (`y >= 0.55*H`) and sudden teleport jumps (`> 0.18*H`), keeping bbox+landmarks."""
    if faces is None or len(faces) == 0:
        return None
    arr = np.asarray(faces, dtype=np.float32)
    if arr.ndim == 1:
        arr = arr[None, :]
    valid = [f for f in arr if len(f) >= 4 and float(f[2]) > 0.0 and float(f[3]) > 0.0 and float(f[1]) < float(max_y_frac) * float(frame_h)]
    if not valid:
        return None
    if prev_det is not None and len(prev_det) >= 4:
        pcx = float(prev_det[0]) + 0.5 * float(prev_det[2])
        pcy = float(prev_det[1]) + 0.5 * float(prev_det[3])
        max_jump = float(max_jump_frac) * float(frame_h)
        near = [
            f for f in valid
            if math.hypot((float(f[0]) + 0.5 * float(f[2])) - pcx, (float(f[1]) + 0.5 * float(f[3])) - pcy) <= max_jump
        ]
        if not near:
            return None
        valid = near
    best = max(valid, key=lambda f: float(f[2]) * float(f[3]))
    keep = 14 if len(best) >= 14 else 4
    return np.asarray(best[:keep], dtype=np.float32)


def _house_defaults() -> dict[str, Any]:
    """Read character denoise defaults and VRAM guard from shared/house-standards.json."""
    cfg = house_standards.get("picture.character_video_denoise")
    vram_guard = int(house_standards.vram_limits()["guard_mib"])
    ts = cfg["temporal_strength"]
    cas = cfg["region_cas_last"]
    nz = cfg.get("neural_zone_sigma_mult") or {"detail": 0.25, "skin": 1.05, "torso": 1.35, "bg": 1.45}
    nf = cfg.get("neural_zone_sigma_floor_8bit") or {"detail": 2.0, "skin": 8.0, "torso": 14.0, "bg": 16.0}
    return {
        "default_backend": str(cfg.get("default_backend", "fastdvdnet-masked")),
        "fallback_backend": str(cfg.get("fallback_backend", "dis-wiener")),
        "flow_scale": float(cfg.get("flow_scale", 0.5)),
        "yunet_stride": int(cfg.get("yunet_stride", 3)),
        "chroma_preclean_default": bool(cfg.get("chroma_preclean_default", True)),
        "detail_neural_blend": float(cfg.get("detail_neural_blend", 0.35)),
        "dark_chroma_clamp_luma_max": float(cfg.get("dark_chroma_clamp_luma_max", 48.0)),
        "multiscale_sigma_min": float(cfg.get("multiscale_sigma_min", 0.8)),
        "neural_sigma_detail": float(nz["detail"]),
        "neural_sigma_skin": float(nz["skin"]),
        "neural_sigma_torso": float(nz["torso"]),
        "neural_sigma_bg": float(nz["bg"]),
        "neural_floor_detail": float(nf["detail"]),
        "neural_floor_skin": float(nf["skin"]),
        "neural_floor_torso": float(nf["torso"]),
        "neural_floor_bg": float(nf["bg"]),
        "skin_temporal_strength": float(ts["skin"]),
        "torso_temporal_strength": float(ts["torso"]),
        "detail_temporal_strength": float(ts["detail"]),
        "bg_temporal_strength": float(ts["bg"]),
        "cas_detail": float(cas["detail"]),
        "cas_torso": float(cas["torso"]),
        "cas_skin": float(cas["skin"]),
        "cas_bg": float(cas["bg"]),
        "max_vram_mib": vram_guard,
    }


_DEFAULTS = _house_defaults()


@dataclass(frozen=True)
class CharacterDenoiseConfig:
    fps: int = 30
    target_width: int = 1080
    target_height: int = 1920
    backend: str = _DEFAULTS["default_backend"]
    window_radius: int = 2  # 5-frame sliding window [t-2 .. t+2]
    flow_scale: float = _DEFAULTS["flow_scale"]
    yunet_stride: int = _DEFAULTS["yunet_stride"]
    pre_deblock: bool = True
    chroma_preclean: bool = _DEFAULTS["chroma_preclean_default"]
    chroma_sigma: float = 9.0
    dark_chroma_clamp_luma_max: float = _DEFAULTS["dark_chroma_clamp_luma_max"]
    detail_neural_blend: float = _DEFAULTS["detail_neural_blend"]
    neural_sigma_detail: float = _DEFAULTS["neural_sigma_detail"]
    neural_sigma_skin: float = _DEFAULTS["neural_sigma_skin"]
    neural_sigma_torso: float = _DEFAULTS["neural_sigma_torso"]
    neural_sigma_bg: float = _DEFAULTS["neural_sigma_bg"]
    neural_floor_detail: float = _DEFAULTS["neural_floor_detail"]
    neural_floor_skin: float = _DEFAULTS["neural_floor_skin"]
    neural_floor_torso: float = _DEFAULTS["neural_floor_torso"]
    neural_floor_bg: float = _DEFAULTS["neural_floor_bg"]
    skin_temporal_strength: float = _DEFAULTS["skin_temporal_strength"]
    torso_temporal_strength: float = _DEFAULTS["torso_temporal_strength"]
    detail_temporal_strength: float = _DEFAULTS["detail_temporal_strength"]
    bg_temporal_strength: float = _DEFAULTS["bg_temporal_strength"]
    skin_spatial_eps_mult: float = 1.75
    coherent_pore_gain: float = 0.32
    pore_coring_mult: float = 1.10
    pore_clamp_norm: float = 0.035
    cas_detail: float = _DEFAULTS["cas_detail"]
    cas_torso: float = _DEFAULTS["cas_torso"]
    cas_skin: float = _DEFAULTS["cas_skin"]
    cas_bg: float = _DEFAULTS["cas_bg"]
    bg_dof_sigma: float = 0.0
    max_vram_mib: int = _DEFAULTS["max_vram_mib"]
    cpu_threads: int = 7


def audit_spdx_models(requested: list[str]) -> tuple[int, dict[str, Any]]:
    """Verify requested models against the commercial-safe SPDX allowlist and blocklist."""
    blocked: list[str] = []
    unverified: list[str] = []
    experimental_ab_only: list[str] = []
    for raw in requested:
        key = raw.strip().lower()
        if not key:
            continue
        if key in BLOCKED_NONCOMMERCIAL:
            blocked.append(raw)
        elif key in EXPERIMENTAL_AB_SPDX_MODELS:
            experimental_ab_only.append(raw)
        elif key not in PERMITTED_SPDX_MODELS:
            unverified.append(raw)
    rejected = blocked + unverified
    return (2 if rejected else 0), {
        "commercial_safe": len(rejected) == 0,
        "requested": requested,
        "blocked": blocked,
        "unverified": unverified,
        "experimental_ab_only": experimental_ab_only,
    }


def _check_backend_policy(backend: str, experimental_ab: bool = False) -> None:
    if backend in BLOCKED_NONCOMMERCIAL:
        raise CharacterDenoiseRefusal(
            f"Backend {backend!r} is banned by the commercial SPDX firewall (non-commercial CC-BY-NC-4.0)."
        )
    if backend not in ALLOWED_BACKENDS:
        raise CharacterDenoiseRefusal(f"Unsupported backend {backend!r}; expected one of {ALLOWED_BACKENDS}")
    if backend == "raft-scunet" and not experimental_ab:
        raise CharacterDenoiseRefusal(
            "Backend 'raft-scunet' uses raft-small weights trained on FlyingChairs/FlyingThings3D "
            "(academic-dataset-tainted); pass --experimental-ab explicitly for non-commercial A/B runs."
        )


def get_expected_fastdvdnet_state_dict_keys() -> set[str]:
    """Exact 162 parameter + BN buffer keys of MIT m-tassano/fastdvdnet (stripped of DataParallel `module.`)."""
    bn_parts = ("weight", "bias", "running_mean", "running_var", "num_batches_tracked")
    keys: set[str] = set()
    for stage in ("temp1", "temp2"):
        # inc: InputCvBlock -> conv(0), bn(1), relu(2), conv(3), bn(4), relu(5)
        keys.add(f"{stage}.inc.convblock.0.weight")
        for b in bn_parts:
            keys.add(f"{stage}.inc.convblock.1.{b}")
        keys.add(f"{stage}.inc.convblock.3.weight")
        for b in bn_parts:
            keys.add(f"{stage}.inc.convblock.4.{b}")
        # downc0, downc1: DownBlock -> conv(0), bn(1), relu(2), CvBlock(3)
        for d in ("downc0", "downc1"):
            keys.add(f"{stage}.{d}.convblock.0.weight")
            for b in bn_parts:
                keys.add(f"{stage}.{d}.convblock.1.{b}")
            for c_idx, bn_idx in ((0, 1), (3, 4)):
                keys.add(f"{stage}.{d}.convblock.3.convblock.{c_idx}.weight")
                for b in bn_parts:
                    keys.add(f"{stage}.{d}.convblock.3.convblock.{bn_idx}.{b}")
        # upc2, upc1: UpBlock -> CvBlock(0), conv(1), PixelShuffle(2)
        for u in ("upc2", "upc1"):
            for c_idx, bn_idx in ((0, 1), (3, 4)):
                keys.add(f"{stage}.{u}.convblock.0.convblock.{c_idx}.weight")
                for b in bn_parts:
                    keys.add(f"{stage}.{u}.convblock.0.convblock.{bn_idx}.{b}")
            keys.add(f"{stage}.{u}.convblock.1.weight")
        # outc: OutputCvBlock -> conv(0), bn(1), relu(2), conv(3)
        keys.add(f"{stage}.outc.convblock.0.weight")
        for b in bn_parts:
            keys.add(f"{stage}.outc.convblock.1.{b}")
        keys.add(f"{stage}.outc.convblock.3.weight")
    return keys


def _locked_model_spec(model_id: str, lock_path: Path = MODELS_LOCK) -> dict[str, Any]:
    if not lock_path.is_file():
        return {}
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    for entry in lock.get("models", []):
        if entry.get("id") == model_id:
            files = entry.get("files") or []
            return files[0] if files else {}
    return {}


def _locked_fastdvdnet_spec(lock_path: Path = MODELS_LOCK) -> dict[str, Any]:
    return _locked_model_spec("fastdvdnet", lock_path=lock_path)


def _verify_locked_file(
    candidates: list[Path],
    spec: dict[str, Any],
    label: str,
    verify_sha256: bool = True,
) -> Path | None:
    want_sha = spec.get("sha256")
    want_size = spec.get("size")
    for cand in candidates:
        if not cand.is_file():
            continue
        if verify_sha256 and want_size is not None and cand.stat().st_size != int(want_size):
            raise RuntimeError(f"{label} size mismatch at {cand}: got {cand.stat().st_size}, expected {want_size}")
        if verify_sha256 and want_sha:
            h = hashlib.sha256()
            with cand.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() != want_sha:
                raise RuntimeError(f"{label} SHA-256 mismatch at {cand}: got {h.hexdigest()}, expected {want_sha}")
        return cand
    return None


def resolve_fastdvdnet_weights_path(explicit_path: Path | None = None, verify_sha256: bool = True) -> Path | None:
    """Locate and SHA-256 verify MIT FastDVDnet `model.pth` from env or `${VP_MODELS_DIR}/fastdvdnet/model.pth`."""
    candidates: list[Path] = []
    if explicit_path is not None:
        candidates.append(Path(explicit_path))
    env_p = os.environ.get("FASTDVDNET_WEIGHTS", "").strip()
    if env_p:
        candidates.append(Path(env_p).expanduser())
    models_dir = Path(os.environ.get("VP_MODELS_DIR") or (Path.home() / ".local/share/video-producer/models"))
    candidates.append(models_dir / "fastdvdnet/model.pth")
    return _verify_locked_file(candidates, _locked_fastdvdnet_spec(), "FastDVDnet weights", verify_sha256=verify_sha256)


def resolve_raft_scunet_weights_paths(
    explicit_scunet_path: Path | None = None,
    explicit_raft_path: Path | None = None,
    verify_sha256: bool = True,
) -> tuple[Path | None, Path | None]:
    """Locate and SHA-256 verify BSD-3-Clause RAFT-Small and Apache-2.0 SCUNet-Real-PSNR weights."""
    models_dir = Path(os.environ.get("VP_MODELS_DIR") or (Path.home() / ".local/share/video-producer/models"))

    scu_cands: list[Path] = []
    if explicit_scunet_path is not None:
        scu_cands.append(Path(explicit_scunet_path))
    env_scu = os.environ.get("SCUNET_WEIGHTS", "").strip()
    if env_scu:
        scu_cands.append(Path(env_scu).expanduser())
    scu_cands.append(models_dir / "scunet/scunet_color_real_psnr.pth")

    raft_cands: list[Path] = []
    if explicit_raft_path is not None:
        raft_cands.append(Path(explicit_raft_path))
    env_raft = os.environ.get("RAFT_SMALL_WEIGHTS", "").strip()
    if env_raft:
        raft_cands.append(Path(env_raft).expanduser())
    raft_cands.append(models_dir / "raft-small/raft_small_C_T_V2-01064c6d.pth")

    scu_p = _verify_locked_file(
        scu_cands, _locked_model_spec("scunet-real-psnr"), "SCUNet-Real-PSNR weights", verify_sha256=verify_sha256
    )
    raft_p = _verify_locked_file(
        raft_cands, _locked_model_spec("raft-small"), "RAFT-Small weights", verify_sha256=verify_sha256
    )
    return scu_p, raft_p


def build_scunet_torch_module() -> Any:
    """Construct Apache-2.0 SCUNet (`cszn/KAIR`, config=[4]*7, dim=64) in pure PyTorch without einops/timm."""
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    class _WMSA(nn.Module):
        def __init__(self, input_dim: int, output_dim: int, head_dim: int, window_size: int, shift_type: str) -> None:
            super().__init__()
            self.input_dim = input_dim
            self.output_dim = output_dim
            self.head_dim = head_dim
            self.n_heads = input_dim // head_dim
            self.scale = head_dim ** -0.5
            self.window_size = window_size
            self.type = shift_type
            self.embedding_layer = nn.Linear(input_dim, 3 * input_dim, bias=True)
            self.relative_position_params = nn.Parameter(
                torch.zeros((self.n_heads, 2 * window_size - 1, 2 * window_size - 1))
            )
            self.linear = nn.Linear(input_dim, output_dim, bias=True)

            coords = torch.meshgrid(torch.arange(window_size), torch.arange(window_size), indexing="ij")
            coords_flat = torch.stack(coords).reshape(2, -1)
            rel_coords = coords_flat[:, :, None] - coords_flat[:, None, :]
            rel_coords[0] += window_size - 1
            rel_coords[1] += window_size - 1
            self.register_buffer("rel_idx_0", rel_coords[0].long(), persistent=False)
            self.register_buffer("rel_idx_1", rel_coords[1].long(), persistent=False)

        def _shift_mask(self, h_p: int, w_p: int, device: torch.device, dtype: torch.dtype) -> torch.Tensor:
            ws = self.window_size
            img_mask = torch.zeros((1, h_p, w_p, 1), device=device, dtype=dtype)
            h_slices = (slice(0, -ws), slice(-ws, -ws // 2), slice(-ws // 2, None))
            w_slices = (slice(0, -ws), slice(-ws, -ws // 2), slice(-ws // 2, None))
            cnt = 0
            for hs in h_slices:
                for ws_s in w_slices:
                    img_mask[:, hs, ws_s, :] = cnt
                    cnt += 1
            hw, ww = h_p // ws, w_p // ws
            m = img_mask.view(1, hw, ws, ww, ws, 1).permute(0, 1, 3, 2, 4, 5).reshape(hw * ww, ws * ws)
            attn_m = m.unsqueeze(1) - m.unsqueeze(2)
            return attn_m.masked_fill(attn_m != 0, -100.0).masked_fill(attn_m == 0, 0.0)

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            b, h, w, c = x.shape
            ws = self.window_size
            pad_r = (ws - (w % ws)) % ws
            pad_b = (ws - (h % ws)) % ws
            if pad_r or pad_b:
                x = F.pad(x, (0, 0, 0, pad_r, 0, pad_b))
            _, hp, wp, _ = x.shape
            if self.type != "W":
                x = torch.roll(x, shifts=(-ws // 2, -ws // 2), dims=(1, 2))
            hw, ww = hp // ws, wp // ws
            x_win = x.view(b, hw, ws, ww, ws, c).permute(0, 1, 3, 2, 4, 5).reshape(b * hw * ww, ws * ws, c)
            qkv = (
                self.embedding_layer(x_win)
                .view(b * hw * ww, ws * ws, 3, self.n_heads, self.head_dim)
                .permute(2, 0, 3, 1, 4)
            )
            q, k, v = qkv[0], qkv[1], qkv[2]
            attn = (q * self.scale) @ k.transpose(-2, -1)
            rel_bias = self.relative_position_params[:, self.rel_idx_0, self.rel_idx_1]
            attn = attn + rel_bias.unsqueeze(0)
            if self.type != "W":
                sm = self._shift_mask(hp, wp, x.device, attn.dtype)
                attn = attn.view(b, hw * ww, self.n_heads, ws * ws, ws * ws) + sm.unsqueeze(0).unsqueeze(2)
                attn = attn.view(b * hw * ww, self.n_heads, ws * ws, ws * ws)
            attn = torch.softmax(attn, dim=-1)
            out = (attn @ v).transpose(1, 2).reshape(b * hw * ww, ws * ws, c)
            out = self.linear(out)
            out = (
                out.view(b, hw, ww, ws, ws, self.output_dim)
                .permute(0, 1, 3, 2, 4, 5)
                .reshape(b, hp, wp, self.output_dim)
            )
            if self.type != "W":
                out = torch.roll(out, shifts=(ws // 2, ws // 2), dims=(1, 2))
            if pad_r or pad_b:
                out = out[:, :h, :w, :]
            return out

    class _Block(nn.Module):
        def __init__(self, input_dim: int, output_dim: int, head_dim: int, window_size: int, shift_type: str) -> None:
            super().__init__()
            self.ln1 = nn.LayerNorm(input_dim)
            self.msa = _WMSA(input_dim, output_dim, head_dim, window_size, shift_type)
            self.ln2 = nn.LayerNorm(output_dim)
            self.mlp = nn.Sequential(
                nn.Linear(output_dim, 4 * output_dim),
                nn.GELU(),
                nn.Linear(4 * output_dim, output_dim),
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            x = x + self.msa(self.ln1(x))
            x = x + self.mlp(self.ln2(x))
            return x

    class _ConvTransBlock(nn.Module):
        def __init__(self, conv_dim: int, trans_dim: int, head_dim: int, window_size: int, shift_type: str) -> None:
            super().__init__()
            self.conv_dim = conv_dim
            self.trans_dim = trans_dim
            self.trans_block = _Block(trans_dim, trans_dim, head_dim, window_size, shift_type)
            self.conv1_1 = nn.Conv2d(conv_dim + trans_dim, conv_dim + trans_dim, 1, 1, 0, bias=True)
            self.conv1_2 = nn.Conv2d(conv_dim + trans_dim, conv_dim + trans_dim, 1, 1, 0, bias=True)
            self.conv_block = nn.Sequential(
                nn.Conv2d(conv_dim, conv_dim, 3, 1, 1, bias=False),
                nn.ReLU(inplace=True),
                nn.Conv2d(conv_dim, conv_dim, 3, 1, 1, bias=False),
            )

        def forward(self, x: torch.Tensor) -> torch.Tensor:
            conv_x, trans_x = torch.split(self.conv1_1(x), (self.conv_dim, self.trans_dim), dim=1)
            conv_x = self.conv_block(conv_x) + conv_x
            trans_x = self.trans_block(trans_x.permute(0, 2, 3, 1)).permute(0, 3, 1, 2)
            return x + self.conv1_2(torch.cat((conv_x, trans_x), dim=1))

    class _SCUNet(nn.Module):
        def __init__(
            self,
            in_nc: int = 3,
            config: tuple[int, ...] = (4, 4, 4, 4, 4, 4, 4),
            dim: int = 64,
            head_dim: int = 32,
            window_size: int = 8,
        ) -> None:
            super().__init__()
            self.m_head = nn.Sequential(nn.Conv2d(in_nc, dim, 3, 1, 1, bias=False))
            begin = 0
            m_down1: list[nn.Module] = [
                _ConvTransBlock(dim // 2, dim // 2, head_dim, window_size, "W" if (i + begin) % 2 == 0 else "SW")
                for i in range(config[0])
            ]
            m_down1.append(nn.Conv2d(dim, 2 * dim, 2, 2, 0, bias=False))
            self.m_down1 = nn.Sequential(*m_down1)

            begin += config[0]
            m_down2: list[nn.Module] = [
                _ConvTransBlock(dim, dim, head_dim, window_size, "W" if (i + begin) % 2 == 0 else "SW")
                for i in range(config[1])
            ]
            m_down2.append(nn.Conv2d(2 * dim, 4 * dim, 2, 2, 0, bias=False))
            self.m_down2 = nn.Sequential(*m_down2)

            begin += config[1]
            m_down3: list[nn.Module] = [
                _ConvTransBlock(2 * dim, 2 * dim, head_dim, window_size, "W" if (i + begin) % 2 == 0 else "SW")
                for i in range(config[2])
            ]
            m_down3.append(nn.Conv2d(4 * dim, 8 * dim, 2, 2, 0, bias=False))
            self.m_down3 = nn.Sequential(*m_down3)

            begin += config[2]
            m_body = [
                _ConvTransBlock(4 * dim, 4 * dim, head_dim, window_size, "W" if (i + begin) % 2 == 0 else "SW")
                for i in range(config[3])
            ]
            self.m_body = nn.Sequential(*m_body)

            begin += config[3]
            m_up3: list[nn.Module] = [nn.ConvTranspose2d(8 * dim, 4 * dim, 2, 2, 0, bias=False)]
            m_up3.extend(
                _ConvTransBlock(2 * dim, 2 * dim, head_dim, window_size, "W" if (i + begin) % 2 == 0 else "SW")
                for i in range(config[4])
            )
            self.m_up3 = nn.Sequential(*m_up3)

            begin += config[4]
            m_up2: list[nn.Module] = [nn.ConvTranspose2d(4 * dim, 2 * dim, 2, 2, 0, bias=False)]
            m_up2.extend(
                _ConvTransBlock(dim, dim, head_dim, window_size, "W" if (i + begin) % 2 == 0 else "SW")
                for i in range(config[5])
            )
            self.m_up2 = nn.Sequential(*m_up2)

            begin += config[5]
            m_up1: list[nn.Module] = [nn.ConvTranspose2d(2 * dim, dim, 2, 2, 0, bias=False)]
            m_up1.extend(
                _ConvTransBlock(dim // 2, dim // 2, head_dim, window_size, "W" if (i + begin) % 2 == 0 else "SW")
                for i in range(config[6])
            )
            self.m_up1 = nn.Sequential(*m_up1)

            self.m_tail = nn.Sequential(nn.Conv2d(dim, in_nc, 3, 1, 1, bias=False))

        def forward(self, x0: torch.Tensor) -> torch.Tensor:
            h, w = x0.shape[-2:]
            pad_b = (64 - (h % 64)) % 64
            pad_r = (64 - (w % 64)) % 64
            pad_mode = "reflect" if (pad_b < h and pad_r < w) else "replicate"
            x_in = F.pad(x0, (0, pad_r, 0, pad_b), mode=pad_mode) if (pad_b or pad_r) else x0
            x1 = self.m_head(x_in)
            x2 = self.m_down1(x1)
            x3 = self.m_down2(x2)
            x4 = self.m_down3(x3)
            x = self.m_body(x4)
            x = self.m_up3(x + x4)
            x = self.m_up2(x + x3)
            x = self.m_up1(x + x2)
            out = self.m_tail(x + x1)
            return out[..., :h, :w]

    return _SCUNet()


def build_fastdvdnet_torch_module() -> Any:
    """Construct MIT FastDVDnet (`m-tassano/fastdvdnet` Tassano et al., IEEE TIP 2020) in pure PyTorch."""
    import torch
    import torch.nn as nn

    class _CvBlock(nn.Module):
        def __init__(self, in_ch: int, out_ch: int) -> None:
            super().__init__()
            self.convblock = nn.Sequential(
                nn.Conv2d(in_ch, out_ch, kernel_size=3, padding=1, bias=False),
                nn.BatchNorm2d(out_ch),
                nn.ReLU(inplace=True),
                nn.Conv2d(out_ch, out_ch, kernel_size=3, padding=1, bias=False),
                nn.BatchNorm2d(out_ch),
                nn.ReLU(inplace=True),
            )

        def forward(self, x: Any) -> Any:
            return self.convblock(x)

    class _InputCvBlock(nn.Module):
        def __init__(self, num_in_frames: int, out_ch: int) -> None:
            super().__init__()
            interm_ch = 30
            self.convblock = nn.Sequential(
                nn.Conv2d(num_in_frames * 4, num_in_frames * interm_ch, kernel_size=3, padding=1, groups=num_in_frames, bias=False),
                nn.BatchNorm2d(num_in_frames * interm_ch),
                nn.ReLU(inplace=True),
                nn.Conv2d(num_in_frames * interm_ch, out_ch, kernel_size=3, padding=1, bias=False),
                nn.BatchNorm2d(out_ch),
                nn.ReLU(inplace=True),
            )

        def forward(self, x: Any) -> Any:
            return self.convblock(x)

    class _DownBlock(nn.Module):
        def __init__(self, in_ch: int, out_ch: int) -> None:
            super().__init__()
            self.convblock = nn.Sequential(
                nn.Conv2d(in_ch, out_ch, kernel_size=3, padding=1, stride=2, bias=False),
                nn.BatchNorm2d(out_ch),
                nn.ReLU(inplace=True),
                _CvBlock(out_ch, out_ch),
            )

        def forward(self, x: Any) -> Any:
            return self.convblock(x)

    class _UpBlock(nn.Module):
        def __init__(self, in_ch: int, out_ch: int) -> None:
            super().__init__()
            self.convblock = nn.Sequential(
                _CvBlock(in_ch, in_ch),
                nn.Conv2d(in_ch, out_ch * 4, kernel_size=3, padding=1, bias=False),
                nn.PixelShuffle(2),
            )

        def forward(self, x: Any) -> Any:
            return self.convblock(x)

    class _OutputCvBlock(nn.Module):
        def __init__(self, in_ch: int, out_ch: int) -> None:
            super().__init__()
            self.convblock = nn.Sequential(
                nn.Conv2d(in_ch, in_ch, kernel_size=3, padding=1, bias=False),
                nn.BatchNorm2d(in_ch),
                nn.ReLU(inplace=True),
                nn.Conv2d(in_ch, out_ch, kernel_size=3, padding=1, bias=False),
            )

        def forward(self, x: Any) -> Any:
            return self.convblock(x)

    class _DenBlock(nn.Module):
        def __init__(self, num_input_frames: int = 3) -> None:
            super().__init__()
            self.inc = _InputCvBlock(num_in_frames=num_input_frames, out_ch=32)
            self.downc0 = _DownBlock(in_ch=32, out_ch=64)
            self.downc1 = _DownBlock(in_ch=64, out_ch=128)
            self.upc2 = _UpBlock(in_ch=128, out_ch=64)
            self.upc1 = _UpBlock(in_ch=64, out_ch=32)
            self.outc = _OutputCvBlock(in_ch=32, out_ch=3)

        def forward(self, in0: Any, in1: Any, in2: Any, noise_map: Any) -> Any:
            x0 = self.inc(torch.cat((in0, noise_map, in1, noise_map, in2, noise_map), dim=1))
            x1 = self.downc0(x0)
            x2 = self.downc1(x1)
            x2 = self.upc2(x2)
            x1 = self.upc1(x1 + x2)
            x = self.outc(x0 + x1)
            return in1 - x

    class _FastDVDnet(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.temp1 = _DenBlock(num_input_frames=3)
            self.temp2 = _DenBlock(num_input_frames=3)

        def forward(self, x: Any, noise_map: Any) -> Any:
            x0, x1, x2, x3, x4 = (x[:, 3 * m : 3 * m + 3, :, :] for m in range(5))
            x20 = self.temp1(x0, x1, x2, noise_map)
            x21 = self.temp1(x1, x2, x3, noise_map)
            x22 = self.temp1(x2, x3, x4, noise_map)
            return self.temp2(x20, x21, x22, noise_map)

    return _FastDVDnet()


def estimate_multiscale_noise_metrics(
    ref_y: np.ndarray,
    nbr_y_frames: list[np.ndarray] | None = None,
    min_sigma: float = _DEFAULTS["multiscale_sigma_min"],
) -> dict[str, float]:
    """Estimate luma noise using 1x + 2x spatial Immerkaer and smooth-zone temporal frame-diff MAD."""
    y_f = np.asarray(ref_y, dtype=np.float32)
    h, w = y_f.shape[:2]
    sigma_1x = float(immerkaer_sigma(y_f))
    if w >= 8 and h >= 8:
        y_2x = cv2.resize(y_f, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
        sigma_2x = 2.0 * float(immerkaer_sigma(y_2x))
    else:
        sigma_2x = sigma_1x

    sigma_temporal_mad = 0.0
    if nbr_y_frames:
        gx = cv2.Sobel(y_f, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(y_f, cv2.CV_32F, 0, 1, ksize=3)
        grad = np.hypot(gx, gy)
        smooth_mask = grad <= float(np.percentile(grad, 40.0))
        if not np.any(smooth_mask):
            smooth_mask = np.ones((h, w), dtype=bool)
        mad_vals: list[float] = []
        for nbr in nbr_y_frames:
            n_f = np.asarray(nbr, dtype=np.float32)
            if n_f.shape != y_f.shape:
                continue
            dt = np.abs(y_f - n_f)[smooth_mask]
            if dt.size == 0:
                continue
            mad = 1.4826 * float(np.median(dt)) / math.sqrt(2.0)
            if mad <= 1e-6:
                quiet = dt[dt <= 6.0]
                if quiet.size > 0:
                    mad = float(np.sqrt(np.mean(quiet * quiet) / 2.0))
            mad_vals.append(mad)
        if mad_vals:
            sigma_temporal_mad = min(mad_vals)

    sigma_combined = max(float(min_sigma), sigma_1x, sigma_2x, sigma_temporal_mad)
    return {
        "sigma_1x": round(sigma_1x, 4),
        "sigma_2x": round(sigma_2x, 4),
        "sigma_temporal_mad": round(sigma_temporal_mad, 4),
        "sigma_combined": round(sigma_combined, 4),
    }


def estimate_multiscale_noise_sigma(
    ref_y: np.ndarray,
    nbr_y_frames: list[np.ndarray] | None = None,
    min_sigma: float = _DEFAULTS["multiscale_sigma_min"],
) -> float:
    """Return combined multi-scale + temporal luma sigma estimate (8-bit units)."""
    return estimate_multiscale_noise_metrics(ref_y, nbr_y_frames=nbr_y_frames, min_sigma=min_sigma)["sigma_combined"]


def build_neural_zone_noise_map(
    sigma_y_8bit: float,
    zones: dict[str, np.ndarray],
    cfg: CharacterDenoiseConfig = CharacterDenoiseConfig(),
) -> np.ndarray:
    """Build spatially varying 2D FastDVDnet noise map `[H, W]` in `[0.0, 1.0]` calibrated into `[5..50]/255` while protecting `detail`."""
    base_sigma = float(np.clip(sigma_y_8bit, 1.2, 55.0)) / 255.0
    mult = (
        cfg.neural_sigma_detail * zones["detail"]
        + cfg.neural_sigma_skin * zones["skin"]
        + cfg.neural_sigma_torso * zones["torso"]
        + cfg.neural_sigma_bg * zones["bg"]
    )
    zone_floor = (
        cfg.neural_floor_detail * zones["detail"]
        + cfg.neural_floor_skin * zones["skin"]
        + cfg.neural_floor_torso * zones["torso"]
        + cfg.neural_floor_bg * zones["bg"]
    ) / 255.0
    return np.clip(np.maximum(base_sigma * mult, zone_floor), 1.0 / 255.0, 75.0 / 255.0).astype(np.float32)


def suppress_dark_shadow_chroma_mottle(
    cr_f32: np.ndarray,
    cb_f32: np.ndarray,
    y_f32: np.ndarray,
    zones: dict[str, np.ndarray],
    dark_luma_max: float = 48.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Suppress CMOS purple/green chroma blotches on near-neutral dark fabrics/hair (`Y <= dark_luma_max`) without desaturating skin or colored props."""
    if dark_luma_max <= 16.0:
        return cr_f32, cb_f32
    d_cr = cr_f32 - 128.0
    d_cb = cb_f32 - 128.0
    chroma_mag = np.sqrt(d_cr * d_cr + d_cb * d_cb)
    # Only target dark luma in torso/hair/bg (never skin) where chroma excursion is sensor mottle (< 20 levels from neutral 128)
    dark_w = np.clip((dark_luma_max + 8.0 - y_f32) / max(dark_luma_max - 16.0, 1.0), 0.0, 1.0)
    neutral_w = np.clip((20.0 - chroma_mag) / 8.0, 0.0, 1.0)
    non_skin_w = np.clip(zones["torso"] + 0.5 * zones["detail"] + 0.6 * zones["bg"], 0.0, 1.0)
    damp = 1.0 - 0.78 * dark_w * neutral_w * non_skin_w
    return (128.0 + d_cr * damp).astype(np.float32), (128.0 + d_cb * damp).astype(np.float32)


class FastDVDnetStreamingSession:
    """VRAM-bounded (`< 950 MiB` fp16) streaming FastDVDnet session with 3-slot `temp1` triplet ring-buffer reuse (2.0x faster)."""

    def __init__(
        self,
        weights_path: Path,
        device: str = "auto",
        max_vram_mib: int = _DEFAULTS["max_vram_mib"],
    ) -> None:
        import torch

        if device == "auto":
            if not torch.cuda.is_available():
                raise RuntimeError(
                    "--device auto found no CUDA GPU; refusing silent CPU FastDVDnet (pass --device cpu explicitly)"
                )
            self.device = "cuda:0"
        else:
            self.device = device
        self.use_fp16 = self.device.startswith("cuda")
        self.max_vram_mib = max_vram_mib

        if self.use_fp16 and torch.cuda.is_available():
            free_b, total_b = torch.cuda.mem_get_info()
            used_mib = (total_b - free_b) // (1024 * 1024)
            if used_mib + 950 > self.max_vram_mib:
                raise RuntimeError(
                    f"VRAM guard refused FastDVDnet load: {used_mib} MiB in use + 950 MiB > {self.max_vram_mib} MiB guard"
                )

        model = build_fastdvdnet_torch_module()
        try:
            raw_sd = torch.load(str(weights_path), map_location="cpu", weights_only=True)
        except TypeError:
            raw_sd = torch.load(str(weights_path), map_location="cpu")
        if isinstance(raw_sd, dict) and "state_dict" in raw_sd and isinstance(raw_sd["state_dict"], dict):
            raw_sd = raw_sd["state_dict"]
        clean_sd = {(k[7:] if k.startswith("module.") else k): v for k, v in raw_sd.items()}
        model.load_state_dict(clean_sd, strict=True)
        model = model.to(self.device).eval()
        if self.use_fp16:
            model = model.half()
        self.model = model
        self._temp1_cache: OrderedDict[tuple[int, int, int, int, int], Any] = OrderedDict()
        self._cached_shape: tuple[int, int] | None = None
        self.temp1_cache_hits = 0
        self.temp1_calls = 0

    def close(self) -> None:
        import gc

        if hasattr(self, "_gpu_fused_engine"):
            self._gpu_fused_engine.close()
            del self._gpu_fused_engine
        self._temp1_cache.clear()
        if hasattr(self, "model"):
            del self.model
        gc.collect()
        torch_mod = sys.modules.get("torch")
        if torch_mod is not None and getattr(torch_mod, "cuda", None) is not None and torch_mod.cuda.is_available():
            torch_mod.cuda.empty_cache()

    def denoise_rgb_window(
        self,
        rgb_u8_window5: list[np.ndarray],
        noise_map_hw_01: np.ndarray,
        frame_ids5: tuple[int, int, int, int, int] | None = None,
    ) -> np.ndarray:
        """Run 5-frame FastDVDnet with `temp1` triplet reuse; returns denoised center RGB uint8 `[H, W, 3]`."""
        import torch
        import torch.nn.functional as F

        if len(rgb_u8_window5) != 5:
            raise ValueError(f"FastDVDnet requires 5 frames, got {len(rgb_u8_window5)}")
        h, w = rgb_u8_window5[2].shape[:2]
        if self._cached_shape is not None and self._cached_shape != (h, w):
            self._temp1_cache.clear()
        self._cached_shape = (h, w)
        pad_h = (4 - (h % 4)) % 4
        pad_w = (4 - (w % 4)) % 4
        dtype = torch.float16 if self.use_fp16 else torch.float32

        def _to_tensor_chw(arr_hwc_u8: np.ndarray) -> Any:
            t = torch.from_numpy(np.ascontiguousarray(arr_hwc_u8)).to(device=self.device, dtype=dtype) / 255.0
            t = t.permute(2, 0, 1).unsqueeze(0)
            if pad_h or pad_w:
                t = F.pad(t, (0, pad_w, 0, pad_h), mode="reflect")
            return t

        nmap = torch.from_numpy(np.ascontiguousarray(noise_map_hw_01)).to(device=self.device, dtype=dtype).unsqueeze(0).unsqueeze(0)
        if pad_h or pad_w:
            nmap = F.pad(nmap, (0, pad_w, 0, pad_h), mode="reflect")

        with torch.no_grad():
            frames_t: list[Any | None] = [None] * 5

            def _get_ft(i: int) -> Any:
                if frames_t[i] is None:
                    frames_t[i] = _to_tensor_chw(rgb_u8_window5[i])
                return frames_t[i]

            triplets = ((0, 1, 2), (1, 2, 3), (2, 3, 4))
            stage1_outs = []
            for i0, i1, i2 in triplets:
                key = (frame_ids5[i0], frame_ids5[i1], frame_ids5[i2], h, w) if frame_ids5 is not None else None
                if key is not None and key in self._temp1_cache:
                    self._temp1_cache.move_to_end(key)
                    self.temp1_cache_hits += 1
                    stage1_outs.append(self._temp1_cache[key])
                else:
                    out1 = self.model.temp1(_get_ft(i0), _get_ft(i1), _get_ft(i2), nmap)
                    self.temp1_calls += 1
                    if key is not None:
                        self._temp1_cache[key] = out1
                        while len(self._temp1_cache) > 4:
                            self._temp1_cache.popitem(last=False)
                    stage1_outs.append(out1)

            out2 = self.model.temp2(stage1_outs[0], stage1_outs[1], stage1_outs[2], nmap)
            out2 = out2[:, :, :h, :w].clamp(0.0, 1.0)
            rgb_f = (out2.squeeze(0).permute(1, 2, 0).float().cpu().numpy() * 255.0 + 0.5).astype(np.uint8)
        return rgb_f


def try_create_fastdvdnet_session(
    weights_path: Path | None = None,
    device: str = "auto",
    max_vram_mib: int = _DEFAULTS["max_vram_mib"],
) -> tuple[FastDVDnetStreamingSession | None, str]:
    """Attempt to load MIT FastDVDnet session, auto-fetching missing/stale default locked weights unless opted out."""
    try:
        import torch  # noqa: F401
    except ImportError:
        return None, "PyTorch (`torch`) not installed in active Python environment"

    env_weights = os.environ.get("FASTDVDNET_WEIGHTS", "").strip()
    is_default_locked = weights_path is None and not env_weights
    resolve_err = ""
    try:
        resolved = resolve_fastdvdnet_weights_path(weights_path)
    except RuntimeError as exc:
        resolved = None
        resolve_err = str(exc)

    if resolved is None:
        if is_default_locked:
            if device == "auto" and not torch.cuda.is_available():
                return (
                    None,
                    "FastDVDnet session initialization failed: --device auto found no CUDA GPU; refusing silent CPU FastDVDnet (pass --device cpu explicitly)",
                )
            fetch_res = model_autofetch.ensure_locked_weights("fastdvdnet")
            if fetch_res.ok:
                try:
                    resolved = resolve_fastdvdnet_weights_path(None)
                except RuntimeError as exc:
                    return None, str(exc)
            else:
                return None, fetch_res.fallback_reason or resolve_err or (
                    "FastDVDnet weights (`model.pth`) not found on disk (run `scripts/setup/fetch_models.py --only fastdvdnet`)"
                )
        if resolved is None:
            return None, resolve_err or (
                "FastDVDnet weights (`model.pth`) not found on disk (run `scripts/setup/fetch_models.py --only fastdvdnet`)"
            )
    try:
        sess = FastDVDnetStreamingSession(resolved, device=device, max_vram_mib=max_vram_mib)
        return sess, ""
    except Exception as exc:
        return None, f"FastDVDnet session initialization failed: {exc}"


class RaftScunetStreamingSession:
    """Commercial-safe F-03 backend: 5-frame occlusion-gated RAFT-Small (BSD-3-Clause) + 4-zone masked SCUNet-Real-PSNR (Apache-2.0, 512x512 fp16 tiled, < 1.3 GiB VRAM)."""

    def __init__(
        self,
        scunet_weights: Path,
        raft_weights: Path,
        device: str = "auto",
        max_vram_mib: int = _DEFAULTS["max_vram_mib"],
        tile_size: int = 512,
        tile_overlap: int = 64,
        cfg: CharacterDenoiseConfig = CharacterDenoiseConfig(),
    ) -> None:
        import torch
        from torchvision.models.optical_flow import raft_small

        if device == "auto":
            if not torch.cuda.is_available():
                raise RuntimeError(
                    "--device auto found no CUDA GPU; refusing silent CPU raft-scunet (pass --device cpu explicitly)"
                )
            self.device = "cuda:0"
        else:
            self.device = device
        self.use_fp16 = self.device.startswith("cuda")
        self.max_vram_mib = max_vram_mib
        self.tile_size = int(tile_size)
        self.tile_overlap = int(tile_overlap)
        self.cfg = cfg

        if self.use_fp16 and torch.cuda.is_available():
            free_b, total_b = torch.cuda.mem_get_info()
            used_mib = (total_b - free_b) // (1024 * 1024)
            if used_mib + 1300 > self.max_vram_mib:
                raise RuntimeError(
                    f"VRAM guard refused raft-scunet load: {used_mib} MiB in use + 1300 MiB > {self.max_vram_mib} MiB guard"
                )

        raft = raft_small(weights=None)
        raft_sd = torch.load(str(raft_weights), map_location="cpu", weights_only=True)
        raft.load_state_dict(raft_sd, strict=True)
        self.raft = raft.to(self.device).eval()

        scunet = build_scunet_torch_module()
        scu_sd = torch.load(str(scunet_weights), map_location="cpu", weights_only=True)
        if isinstance(scu_sd, dict) and "state_dict" in scu_sd and isinstance(scu_sd["state_dict"], dict):
            scu_sd = scu_sd["state_dict"]
        clean_scu = {(k[7:] if k.startswith("module.") else k): v for k, v in scu_sd.items()}
        scunet.load_state_dict(clean_scu, strict=True)
        self.scunet = scunet.to(self.device).eval()
        if self.use_fp16:
            self.raft = self.raft.half()
            self.scunet = self.scunet.half()
        self._tile_win_cache: dict[tuple[int, int], Any] = {}
        self._grid_cache: dict[tuple[int, int], Any] = {}
        self.temp1_calls = 0
        self.temp1_cache_hits = 0

    def close(self) -> None:
        import gc

        self._tile_win_cache.clear()
        self._grid_cache.clear()
        for attr in ("raft", "scunet"):
            if hasattr(self, attr):
                delattr(self, attr)
        gc.collect()
        torch_mod = sys.modules.get("torch")
        if torch_mod is not None and getattr(torch_mod, "cuda", None) is not None and torch_mod.cuda.is_available():
            torch_mod.cuda.empty_cache()

    def _base_grid(self, h: int, w: int) -> Any:
        import torch

        key = (h, w)
        if key not in self._grid_cache:
            ys = torch.arange(h, device=self.device, dtype=torch.float32)
            xs = torch.arange(w, device=self.device, dtype=torch.float32)
            gy, gx = torch.meshgrid(ys, xs, indexing="ij")
            self._grid_cache[key] = torch.stack((gx, gy), dim=0).unsqueeze(0)
        return self._grid_cache[key]

    def _warp(self, img: Any, flow: Any) -> Any:
        import torch
        import torch.nn.functional as F

        _, _, h, w = img.shape
        coords = self._base_grid(h, w) + flow
        norm_x = (2.0 * coords[:, 0] / max(1, w - 1)) - 1.0
        norm_y = (2.0 * coords[:, 1] / max(1, h - 1)) - 1.0
        grid = torch.stack((norm_x, norm_y), dim=-1)
        return F.grid_sample(img, grid, mode="bilinear", padding_mode="border", align_corners=True)

    def _tile_blend_window(
        self,
        th: int,
        tw: int,
        *,
        edge_top: bool = False,
        edge_bot: bool = False,
        edge_left: bool = False,
        edge_right: bool = False,
    ) -> Any:
        import torch

        key = (th, tw, edge_top, edge_bot, edge_left, edge_right)
        if key not in self._tile_win_cache:
            ov = min(self.tile_overlap, th // 4, tw // 4)
            wy = torch.ones(th, device=self.device, dtype=torch.float32)
            wx = torch.ones(tw, device=self.device, dtype=torch.float32)
            if ov > 0:
                ramp = (
                    0.5
                    - 0.5
                    * torch.cos(
                        torch.linspace(0.5 / ov, float(np.pi) - 0.5 / ov, ov, device=self.device, dtype=torch.float32)
                    )
                ).clamp(min=1e-3)
                if not edge_top:
                    wy[:ov] = ramp
                if not edge_bot:
                    wy[-ov:] = ramp.flip(0)
                if not edge_left:
                    wx[:ov] = ramp
                if not edge_right:
                    wx[-ov:] = ramp.flip(0)
            self._tile_win_cache[key] = (wy[:, None] * wx[None, :]).unsqueeze(0).unsqueeze(0)
        return self._tile_win_cache[key]

    def _fuse_5frame_raft(self, rgb_win_t: Any, sigma_y: float) -> Any:
        """Align neighbors 0,1,3,4 onto center 2 via bidirectional RAFT-Small + forward-backward occlusion gate."""
        import torch
        import torch.nn.functional as F

        _, _, h, w = rgb_win_t.shape
        scale = 0.5 if min(h, w) >= 480 else 1.0
        fh = max(64, int(round(h * scale / 8.0)) * 8)
        fw = max(64, int(round(w * scale / 8.0)) * 8)
        sx = float(w) / float(fw)
        sy = float(h) / float(fh)

        raft_in = rgb_win_t * 2.0 - 1.0
        if (fh, fw) != (h, w):
            raft_in = F.interpolate(raft_in, size=(fh, fw), mode="bilinear", align_corners=False)

        ref = rgb_win_t[2:3]
        acc = ref.clone()
        wsum = torch.ones((1, 1, h, w), device=self.device, dtype=torch.float32)
        tau_photo = max(0.035, 3.0 * float(sigma_y) / 255.0)
        tau_fb_sq = 2.0 * (1.8 ** 2)
        tau_ph_sq = 2.0 * (tau_photo ** 2)

        nbr_idxs = [0, 1, 3, 4]
        f_fwd_list = []
        f_bwd_list = []
        with torch.inference_mode():
            ref_r = raft_in[2:3]
            for n_idx in nbr_idxs:
                nbr_r = raft_in[n_idx : n_idx + 1]
                with torch.amp.autocast("cuda", enabled=self.use_fp16, dtype=torch.float16):
                    flows = self.raft(torch.cat([ref_r, nbr_r], dim=0), torch.cat([nbr_r, ref_r], dim=0), num_flow_updates=6)[-1].float()
                f_fwd_list.append(flows[0:1])
                f_bwd_list.append(flows[1:2])
        f_fwd = torch.cat(f_fwd_list, dim=0)
        f_bwd = torch.cat(f_bwd_list, dim=0)
        if (fh, fw) != (h, w):
            f_fwd = F.interpolate(f_fwd, size=(h, w), mode="bilinear", align_corners=False)
            f_bwd = F.interpolate(f_bwd, size=(h, w), mode="bilinear", align_corners=False)
            f_fwd[:, 0] *= sx
            f_fwd[:, 1] *= sy
            f_bwd[:, 0] *= sx
            f_bwd[:, 1] *= sy

        for i, n_idx in enumerate(nbr_idxs):
            fw_i = f_fwd[i : i + 1]
            bw_i = f_bwd[i : i + 1]
            nbr_w = self._warp(rgb_win_t[n_idx : n_idx + 1], fw_i)
            bw_w = self._warp(bw_i, fw_i)
            fb_err_sq = ((fw_i + bw_w) ** 2).sum(dim=1, keepdim=True)
            ph_diff_sq = ((nbr_w - ref) ** 2).mean(dim=1, keepdim=True)
            conf = torch.exp(-fb_err_sq / tau_fb_sq) * torch.exp(-ph_diff_sq / tau_ph_sq)
            if abs(n_idx - 2) == 2:
                conf = conf * 0.70
            acc = acc + conf * nbr_w
            wsum = wsum + conf

        return torch.clamp(acc / torch.clamp(wsum, min=1e-6), 0.0, 1.0)

    def _run_scunet_tiled(self, rgb_01: Any) -> Any:
        import torch

        _, _, h, w = rgb_01.shape
        ts = self.tile_size
        ov = self.tile_overlap
        stride = max(64, ts - ov)

        ys = list(range(0, max(1, h - ts + 1), stride))
        if not ys or ys[-1] + ts < h:
            ys.append(max(0, h - ts))
        xs = list(range(0, max(1, w - ts + 1), stride))
        if not xs or xs[-1] + ts < w:
            xs.append(max(0, w - ts))

        out_acc = torch.zeros_like(rgb_01, dtype=torch.float32)
        w_acc = torch.zeros((1, 1, h, w), device=self.device, dtype=torch.float32)
        with torch.inference_mode():
            for y0 in ys:
                y1 = min(h, y0 + ts)
                for x0 in xs:
                    x1 = min(w, x0 + ts)
                    patch = rgb_01[:, :, y0:y1, x0:x1]
                    win = self._tile_blend_window(
                        y1 - y0,
                        x1 - x0,
                        edge_top=(y0 == 0),
                        edge_bot=(y1 == h),
                        edge_left=(x0 == 0),
                        edge_right=(x1 == w),
                    )
                    with torch.amp.autocast("cuda", enabled=self.use_fp16, dtype=torch.float16):
                        dn_patch = self.scunet(patch).float()
                    out_acc[:, :, y0:y1, x0:x1] += dn_patch * win
                    w_acc[:, :, y0:y1, x0:x1] += win
        return torch.clamp(out_acc / torch.clamp(w_acc, min=1e-6), 0.0, 1.0)

    def denoise_ycrcb_window(
        self,
        ycbcr_list: list[np.ndarray],
        sigma_y: float,
        alpha_u8: np.ndarray | None,
        face_box_xywh: tuple[int, int, int, int] | None,
        landmarks_px: np.ndarray | None = None,
        frame_ids: list[int] | None = None,
    ) -> tuple[np.ndarray, float, float]:
        """Run 5-frame RAFT-Small + tiled SCUNet-Real-PSNR + 4-zone GPU post; returns (ycrcb_f32, infer_s, post_s)."""
        import torch

        if len(ycbcr_list) != 5:
            raise ValueError(f"raft-scunet requires 5 frames, got {len(ycbcr_list)}")
        cfg = self.cfg
        t0 = time.monotonic()
        ycc_t = torch.from_numpy(np.stack(ycbcr_list, axis=0)).to(self.device, dtype=torch.float32)
        rgb_t = gpu_fused_denoise.ycrcb_f32_to_rgb_01_torch(ycc_t).clamp(0.0, 1.0)
        fused_rgb = self._fuse_5frame_raft(rgb_t, sigma_y=sigma_y)
        dn_rgb = self._run_scunet_tiled(fused_rgb)[0]
        if self.use_fp16 and torch.cuda.is_available():
            torch.cuda.synchronize()
        t_inf = time.monotonic() - t0

        t1 = time.monotonic()
        dn_ycc_t = gpu_fused_denoise.rgb_01_to_ycrcb_f32_torch(dn_rgb)
        ref_ycc_t = ycc_t[2]
        zones_np = build_character_zone_weights(
            dn_ycc_t[..., 0].detach().cpu().numpy(),
            alpha_u8,
            face_box_xywh,
            landmarks_px=landmarks_px,
            raw_sigma_hint=sigma_y,
        )
        w_det = torch.from_numpy(zones_np["detail"]).to(self.device, dtype=torch.float32)
        w_skin = torch.from_numpy(zones_np["skin"]).to(self.device, dtype=torch.float32)
        w_tor = torch.from_numpy(zones_np["torso"]).to(self.device, dtype=torch.float32)
        w_bg = torch.from_numpy(zones_np["bg"]).to(self.device, dtype=torch.float32)

        blend_w = cfg.detail_neural_blend * w_det + w_skin + w_tor + w_bg
        y_fused = blend_w * dn_ycc_t[..., 0] + (1.0 - blend_w) * ref_ycc_t[..., 0]
        y_guide_01 = (y_fused * (1.0 / 255.0)).clamp(0.0, 1.0).unsqueeze(0).unsqueeze(0).expand(-1, 2, -1, -1)
        cr_cb_in = torch.stack([dn_ycc_t[..., 1], dn_ycc_t[..., 2]], dim=0).unsqueeze(0)
        eps_c = (float(cfg.chroma_sigma) / 255.0) ** 2
        cr_cb_clean = gpu_fused_denoise._fast_luma_guided_chroma_gpu(y_guide_01, cr_cb_in, radius=5, eps=eps_c)
        cr_clean = cr_cb_clean[0, 0]
        cb_clean = cr_cb_clean[0, 1]
        y_np = y_fused.detach().cpu().numpy()
        cr_np, cb_np = suppress_dark_shadow_chroma_mottle(
            cr_clean.detach().cpu().numpy(),
            cb_clean.detach().cpu().numpy(),
            y_np,
            zones_np,
            dark_luma_max=cfg.dark_chroma_clamp_luma_max,
        )
        out_ycc = np.stack(
            [np.clip(y_np, 0.0, 255.0), np.clip(cr_np, 0.0, 255.0), np.clip(cb_np, 0.0, 255.0)],
            axis=-1,
        ).astype(np.float32)
        t_post = time.monotonic() - t1
        return out_ycc, t_inf, t_post


def try_create_raft_scunet_session(
    scunet_weights: Path | None = None,
    raft_weights: Path | None = None,
    device: str = "auto",
    max_vram_mib: int = _DEFAULTS["max_vram_mib"],
    cfg: CharacterDenoiseConfig = CharacterDenoiseConfig(),
    experimental_ab: bool = False,
) -> tuple[RaftScunetStreamingSession | None, str]:
    """Attempt commercial-safe RAFT-Small + SCUNet-Real-PSNR init; requires experimental_ab=True for raft-small."""
    if not experimental_ab:
        return (
            None,
            "raft-scunet requires experimental_ab=True (--experimental-ab) because raft-small carries FlyingChairs/FlyingThings3D taint",
        )
    try:
        import torch
    except ImportError:
        return None, "PyTorch (`torch`) not installed in active Python environment"

    if device == "auto" and not torch.cuda.is_available():
        return (
            None,
            "raft-scunet session initialization failed: --device auto found no CUDA GPU; refusing silent CPU mode (pass --device cpu explicitly)",
        )
    try:
        scu_p, raft_p = resolve_raft_scunet_weights_paths(scunet_weights, raft_weights)
    except RuntimeError as exc:
        return None, str(exc)

    if scu_p is None and scunet_weights is None and not os.environ.get("SCUNET_WEIGHTS", "").strip():
        res = model_autofetch.ensure_locked_weights("scunet-real-psnr")
        if not res.ok:
            return None, res.fallback_reason or "SCUNet-Real-PSNR weights not found"
    if raft_p is None and raft_weights is None and not os.environ.get("RAFT_SMALL_WEIGHTS", "").strip():
        res = model_autofetch.ensure_locked_weights("raft-small", allow_opt_in=experimental_ab)
        if not res.ok:
            return None, res.fallback_reason or "RAFT-Small weights not found"
    try:
        scu_p, raft_p = resolve_raft_scunet_weights_paths(scunet_weights, raft_weights)
    except RuntimeError as exc:
        return None, str(exc)
    if scu_p is None or raft_p is None:
        return None, (
            "RAFT-Small or SCUNet-Real-PSNR weights not found "
            "(run `scripts/setup/fetch_models.py --only raft-small,scunet-real-psnr`)"
        )

    try:
        sess = RaftScunetStreamingSession(scu_p, raft_p, device=device, max_vram_mib=max_vram_mib, cfg=cfg)
        return sess, ""
    except Exception as exc:
        return None, f"raft-scunet session initialization failed: {exc}"


def build_character_zone_weights(
    y_clean_f32: np.ndarray,
    alpha_u8: np.ndarray | None,
    face_box_xywh: tuple[int, int, int, int] | None,
    landmarks_px: np.ndarray | None = None,
    raw_sigma_hint: float | None = None,
) -> dict[str, np.ndarray]:
    """Build soft partition-of-unity masks: W_detail + W_skin + W_torso + W_bg == 1.0 everywhere."""
    h, w = y_clean_f32.shape
    y_f = y_clean_f32.astype(np.float32)
    alpha_f = (
        np.ones((h, w), dtype=np.float32)
        if alpha_u8 is None
        else np.clip(alpha_u8.astype(np.float32) / 255.0, 0.0, 1.0)
    )

    w_bg = 1.0 - alpha_f
    face_mask = np.zeros((h, w), dtype=np.float32)
    anchor_mask = np.zeros((h, w), dtype=np.float32)

    if face_box_xywh is not None:
        fx, fy, fw, fh = face_box_xywh
        cx, cy = int(fx + 0.5 * fw), int(fy + 0.52 * fh)
        ax, ay = max(4, int(0.46 * fw)), max(4, int(0.54 * fh))
        cv2.ellipse(face_mask, (cx, cy), (ax, ay), 0.0, 0.0, 360.0, 1.0, -1)
        nx0, nx1 = max(0, int(cx - 0.24 * fw)), min(w, int(cx + 0.24 * fw))
        ny0, ny1 = max(0, int(fy + 0.85 * fh)), min(h, int(fy + 1.22 * fh))
        face_mask[ny0:ny1, nx0:nx1] = 1.0

        if landmarks_px is not None and len(landmarks_px) >= 5:
            eye_r = max(4, int(0.13 * fw))
            for pt_idx in (0, 1):
                px, py = int(landmarks_px[pt_idx][0]), int(landmarks_px[pt_idx][1])
                cv2.ellipse(anchor_mask, (px, py), (int(1.35 * eye_r), int(0.95 * eye_r)), 0.0, 0.0, 360.0, 1.0, -1)
                cv2.ellipse(
                    anchor_mask,
                    (px, max(0, py - int(0.85 * eye_r))),
                    (int(1.45 * eye_r), int(0.55 * eye_r)),
                    0.0,
                    0.0,
                    360.0,
                    1.0,
                    -1,
                )
            mx = int(0.5 * (landmarks_px[3][0] + landmarks_px[4][0]))
            my = int(0.5 * (landmarks_px[3][1] + landmarks_px[4][1]))
            mw = max(6, int(0.65 * abs(landmarks_px[4][0] - landmarks_px[3][0]) + 0.12 * fw))
            mh = max(4, int(0.11 * fh))
            cv2.ellipse(anchor_mask, (mx, my), (mw, mh), 0.0, 0.0, 360.0, 1.0, -1)
        else:
            ey0, ey1 = max(0, int(fy + 0.24 * fh)), min(h, int(fy + 0.41 * fh))
            ex0, ex1 = max(0, int(fx + 0.12 * fw)), min(w, int(fx + 0.88 * fw))
            anchor_mask[ey0:ey1, ex0:ex1] = 1.0
            my0, my1 = max(0, int(fy + 0.68 * fh)), min(h, int(fy + 0.86 * fh))
            mx0, mx1 = max(0, int(fx + 0.24 * fw)), min(w, int(fx + 0.76 * fw))
            anchor_mask[my0:my1, mx0:mx1] = 1.0

        gx = cv2.Sobel(y_f, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(y_f, cv2.CV_32F, 0, 1, ksize=3)
        grad_mag = np.sqrt(gx * gx + gy * gy)
        structure_dense = cv2.boxFilter(grad_mag, cv2.CV_32F, (5, 5))
        residual_sigma = max(1.5, immerkaer_sigma(y_f) if raw_sigma_hint is None else min(immerkaer_sigma(y_f), float(raw_sigma_hint)))
        thr = float(np.clip(3.2 * residual_sigma, 12.0, 14.0))

        beard_zone = np.zeros((h, w), dtype=np.float32)
        by0, by1 = max(0, int(fy + 0.64 * fh)), min(h, int(fy + 1.05 * fh))
        bx0, bx1 = max(0, int(fx + 0.08 * fw)), min(w, int(fx + 0.92 * fw))
        beard_zone[by0:by1, bx0:bx1] = 1.0
        hy0, hy1 = max(0, int(fy - 0.12 * fh)), min(h, int(fy + 0.18 * fh))
        beard_zone[hy0:hy1, bx0:bx1] = 1.0

        stubble = np.clip((structure_dense - thr) / max(0.5 * thr, 1.0), 0.0, 1.0) * beard_zone
        anchor_mask = np.maximum(anchor_mask, stubble)

    y_norm = np.clip(y_f / 255.0, 0.0, 1.0)
    face_soft = np.clip(edge_guided_smooth(y_norm, face_mask * alpha_f, radius=5, eps=1e-3), 0.0, 1.0) * alpha_f
    detail_soft = np.maximum(
        anchor_mask * face_soft,
        edge_guided_smooth(y_norm, anchor_mask * alpha_f, radius=2, eps=1e-3) * face_soft,
    )
    w_detail = np.clip(detail_soft, 0.0, 1.0)
    w_skin = np.clip(face_soft - w_detail, 0.0, 1.0)
    w_torso = np.clip(alpha_f - face_soft, 0.0, 1.0)

    total = np.maximum(w_detail + w_skin + w_torso + w_bg, 1e-6)
    return {
        "detail": w_detail / total,
        "skin": w_skin / total,
        "torso": w_torso / total,
        "bg": w_bg / total,
    }


def _create_dis_flow(h: int, w: int) -> Any:
    dis = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
    min_dim = max(16, min(h, w))
    max_scale = max(0, int(math.log2(min_dim)) - 3)
    dis.setFinestScale(min(0, max_scale))
    dis.setPatchSize(min(8, max(4, min_dim // 4)))
    dis.setPatchStride(3)
    return dis


def _calc_scaled_flow_pair(
    ref_y_u8: np.ndarray,
    nbr_y_u8: np.ndarray,
    dis: Any,
    flow_scale: float = 0.5,
    flow_cache: OrderedDict[tuple[int, int], np.ndarray] | None = None,
    pair_ids: tuple[int, int] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute forward and backward dense DIS optical flow (at half-res when min(h,w)>=320, with LRU pair caching)."""
    h, w = ref_y_u8.shape
    use_scale = float(flow_scale) if (0.25 <= float(flow_scale) < 0.99 and min(h, w) >= 320) else 1.0
    sh = max(16, int(round(h * use_scale)))
    sw = max(16, int(round(w * use_scale)))

    def _one_dir(src_u8: np.ndarray, dst_u8: np.ndarray, key: tuple[int, int] | None) -> np.ndarray:
        if flow_cache is not None and key is not None and key in flow_cache:
            flow_cache.move_to_end(key)
            fl_small = flow_cache[key]
        else:
            s_sm = cv2.resize(src_u8, (sw, sh), interpolation=cv2.INTER_AREA) if (sw, sh) != (w, h) else src_u8
            d_sm = cv2.resize(dst_u8, (sw, sh), interpolation=cv2.INTER_AREA) if (sw, sh) != (w, h) else dst_u8
            s_cl = cv2.GaussianBlur(s_sm, (5, 5), 1.1)
            d_cl = cv2.GaussianBlur(d_sm, (5, 5), 1.1)
            fl_small = dis.calc(s_cl, d_cl, None).astype(np.float32)
            if flow_cache is not None and key is not None:
                flow_cache[key] = fl_small
                while len(flow_cache) > 24:
                    flow_cache.popitem(last=False)
        if (sw, sh) == (w, h):
            return fl_small
        fl = cv2.resize(fl_small, (w, h), interpolation=cv2.INTER_LINEAR)
        fl[..., 0] *= float(w) / float(sw)
        fl[..., 1] *= float(h) / float(sh)
        return fl

    fwd_key = (pair_ids[0], pair_ids[1]) if pair_ids is not None else None
    bwd_key = (pair_ids[1], pair_ids[0]) if pair_ids is not None else None
    return _one_dir(ref_y_u8, nbr_y_u8, fwd_key), _one_dir(nbr_y_u8, ref_y_u8, bwd_key)


def warp_with_occlusion_confidence(
    ref_y_u8: np.ndarray,
    nbr_y_u8: np.ndarray,
    nbr_ycbcr_f32: np.ndarray,
    sigma_est: float,
    dis: Any,
    flow_scale: float = 1.0,
    flow_cache: OrderedDict[tuple[int, int], np.ndarray] | None = None,
    pair_ids: tuple[int, int] | None = None,
    xy_grid: tuple[np.ndarray, np.ndarray] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Warp neighbor YCbCr frame onto ref frame with bicubic precision + forward-backward occlusion mask."""
    h, w = ref_y_u8.shape
    flow_f, flow_b = _calc_scaled_flow_pair(
        ref_y_u8, nbr_y_u8, dis, flow_scale=flow_scale, flow_cache=flow_cache, pair_ids=pair_ids
    )
    if xy_grid is not None:
        grid_x, grid_y = xy_grid
    else:
        grid_x, grid_y = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    map_x = grid_x + flow_f[..., 0]
    map_y = grid_y + flow_f[..., 1]

    warped = cv2.remap(nbr_ycbcr_f32, map_x, map_y, interpolation=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REFLECT_101)
    flow_b_warped = cv2.remap(flow_b, map_x, map_y, interpolation=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)

    fb_err_sq = np.sum((flow_f + flow_b_warped) ** 2, axis=-1)
    photo_diff = cv2.boxFilter(np.abs(ref_y_u8.astype(np.float32) - warped[..., 0]), cv2.CV_32F, (5, 5))
    tau_photo = max(5.5, 2.6 * sigma_est)
    tau_fb = 1.75

    conf = np.exp(-(photo_diff * photo_diff) / (2.0 * tau_photo * tau_photo)) * np.exp(-fb_err_sq / (2.0 * tau_fb * tau_fb))
    return warped, np.clip(conf.astype(np.float32), 0.0, 1.0)


def denoise_character_ycrcb_window(
    ycbcr_list: list[np.ndarray],
    center_idx: int,
    alpha_u8: np.ndarray | None = None,
    face_box_xywh: tuple[int, int, int, int] | None = None,
    landmarks_px: np.ndarray | None = None,
    cfg: CharacterDenoiseConfig = CharacterDenoiseConfig(),
    dis: Any = None,
    neural_session: FastDVDnetStreamingSession | None = None,
    frame_ids: list[int] | None = None,
    flow_cache: OrderedDict[tuple[int, int], np.ndarray] | None = None,
    xy_grid: tuple[np.ndarray, np.ndarray] | None = None,
) -> np.ndarray:
    """Denoise center frame of a TV-range BT.709 [Y, Cr, Cb] float32 window (4-zone neural FastDVDnet or DIS-Wiener)."""
    ref_ycbcr = ycbcr_list[center_idx].astype(np.float32)
    h, w = ref_ycbcr.shape[:2]
    ref_y_u8 = np.clip(ref_ycbcr[..., 0] + 0.5, 0, 255).astype(np.uint8)
    ref_fid = frame_ids[center_idx] if (frame_ids and len(frame_ids) > center_idx) else None
    nbr_y_frames = [
        ycbcr_list[i][..., 0].astype(np.float32)
        for i in (center_idx - 1, center_idx + 1)
        if 0 <= i < len(ycbcr_list)
        and i != center_idx
        and (ref_fid is None or len(frame_ids or []) <= i or frame_ids[i] != ref_fid)
    ]
    sigma_y = estimate_multiscale_noise_sigma(ref_ycbcr[..., 0], nbr_y_frames=nbr_y_frames)

    # Path A (ChaosCut v4.2 GPU-Fused): PyTorch tensor 4-zone adaptive noise_map + 3-slot temp1 cache + branchless pore-coring
    # Skips redundant CPU DISOpticalFlow 5-frame warping and 2x CPU full-res guided filters!
    if (
        neural_session is not None
        and len(ycbcr_list) == 5
        and center_idx == 2
        and gpu_fused_denoise.has_torch()
        and hasattr(neural_session, "model")
        and hasattr(neural_session, "device")
    ):
        return gpu_fused_denoise.denoise_fastdvdnet_window_fused(
            ycbcr_list,
            sigma_y=sigma_y,
            alpha_u8=alpha_u8,
            face_box_xywh=face_box_xywh,
            landmarks_px=landmarks_px,
            cfg=cfg,
            neural_session=neural_session,
            frame_ids=frame_ids,
        )

    coarse_zones = build_character_zone_weights(ref_ycbcr[..., 0], alpha_u8, face_box_xywh, landmarks_px, raw_sigma_hint=sigma_y)
    if dis is None:
        fh = max(16, int(round(h * cfg.flow_scale))) if min(h, w) >= 320 else h
        fw = max(16, int(round(w * cfg.flow_scale))) if min(h, w) >= 320 else w
        dis = _create_dis_flow(fh, fw)

    # Path A fallback (mocked/non-fused FastDVDnet session): standard 4-zone noise_map + denoise_rgb_window
    if neural_session is not None and len(ycbcr_list) == 5 and center_idx == 2:
        nmap = build_neural_zone_noise_map(sigma_y, coarse_zones, cfg=cfg)
        rgb_win = [cv2.cvtColor(ycrcb_to_bgr_bt709(f), cv2.COLOR_BGR2RGB) for f in ycbcr_list]
        fids5 = tuple(frame_ids[:5]) if (frame_ids is not None and len(frame_ids) >= 5) else None  # type: ignore[assignment]
        dn_rgb = neural_session.denoise_rgb_window(rgb_win, nmap, frame_ids5=fids5)
        dn_ycc = bgr_to_ycrcb_bt709(cv2.cvtColor(dn_rgb, cv2.COLOR_RGB2BGR))

        zones = build_character_zone_weights(dn_ycc[..., 0], alpha_u8, face_box_xywh, landmarks_px, raw_sigma_hint=sigma_y)
        # Protect fine beard/eye/lip micro-texture via detail_neural_blend
        neural_w = (
            cfg.detail_neural_blend * zones["detail"]
            + 1.0 * zones["skin"]
            + 1.0 * zones["torso"]
            + 1.0 * zones["bg"]
        )
        y_fused = neural_w * dn_ycc[..., 0] + (1.0 - neural_w) * ref_ycbcr[..., 0]
        y_guide = np.clip(y_fused / 255.0, 0.0, 1.0)
        cr_clean = edge_guided_smooth(y_guide, dn_ycc[..., 1], radius=5, eps=(cfg.chroma_sigma / 255.0) ** 2)
        cb_clean = edge_guided_smooth(y_guide, dn_ycc[..., 2], radius=5, eps=(cfg.chroma_sigma / 255.0) ** 2)
        cr_clean, cb_clean = suppress_dark_shadow_chroma_mottle(
            cr_clean, cb_clean, y_fused, zones, dark_luma_max=cfg.dark_chroma_clamp_luma_max
        )

        # 3-frame motion-aligned coherent pore-coring lock (eliminates waxy skin on neural output!)
        if cfg.coherent_pore_gain > 0.0:
            hp0 = ref_ycbcr[..., 0] - cv2.GaussianBlur(ref_ycbcr[..., 0], (0, 0), 1.1)
            aligned_hp: list[np.ndarray] = [hp0]
            for nbr_idx in (1, 3):
                nbr_f = ycbcr_list[nbr_idx].astype(np.float32)
                nbr_y_u8 = np.clip(nbr_f[..., 0] + 0.5, 0, 255).astype(np.uint8)
                pids = (frame_ids[center_idx], frame_ids[nbr_idx]) if (frame_ids and len(frame_ids) >= 4) else None
                warped, conf = warp_with_occlusion_confidence(
                    ref_y_u8, nbr_y_u8, nbr_f, sigma_y, dis,
                    flow_scale=cfg.flow_scale, flow_cache=flow_cache, pair_ids=pids, xy_grid=xy_grid,
                )
                hp_nbr = warped[..., 0] - cv2.GaussianBlur(warped[..., 0], (0, 0), 1.1)
                aligned_hp.append(conf * hp_nbr + (1.0 - conf) * hp0)
            hp_med = np.median(np.stack(aligned_hp, axis=0), axis=0)
            deadzone = cfg.pore_coring_mult * sigma_y
            hp_cored = np.sign(hp_med) * np.maximum(np.abs(hp_med) - deadzone, 0.0)
            clamp_val = cfg.pore_clamp_norm * 255.0
            hp_clamped = np.clip(hp_cored, -clamp_val, clamp_val)
            y_fused = y_fused + cfg.coherent_pore_gain * (zones["skin"] + 0.5 * zones["detail"]) * hp_clamped

        return np.stack(
            [np.clip(y_fused, 0.0, 255.0), np.clip(cr_clean, 0.0, 255.0), np.clip(cb_clean, 0.0, 255.0)],
            axis=-1,
        ).astype(np.float32)

    # Path B: Half-res cached DIS optical-flow + 4-zone motion-compensated Wiener fusion
    reg_t_weight = (
        cfg.detail_temporal_strength * coarse_zones["detail"]
        + cfg.skin_temporal_strength * coarse_zones["skin"]
        + cfg.torso_temporal_strength * coarse_zones["torso"]
        + cfg.bg_temporal_strength * coarse_zones["bg"]
    )

    acc_y = ref_ycbcr[..., 0].copy()
    w_sum_y = np.ones_like(acc_y, dtype=np.float32)
    acc_cr = ref_ycbcr[..., 1].copy()
    acc_cb = ref_ycbcr[..., 2].copy()
    w_sum_c = np.ones_like(acc_y, dtype=np.float32)

    aligned_hp_triplet: list[np.ndarray] = [ref_ycbcr[..., 0] - cv2.GaussianBlur(ref_ycbcr[..., 0], (0, 0), 1.1)]

    for idx, nbr_ycbcr in enumerate(ycbcr_list):
        if idx == center_idx:
            continue
        nbr_f = nbr_ycbcr.astype(np.float32)
        nbr_y_u8 = np.clip(nbr_f[..., 0] + 0.5, 0, 255).astype(np.uint8)
        pids = (frame_ids[center_idx], frame_ids[idx]) if (frame_ids and len(frame_ids) > max(center_idx, idx)) else None
        warped, conf = warp_with_occlusion_confidence(
            ref_y_u8, nbr_y_u8, nbr_f, sigma_y, dis,
            flow_scale=cfg.flow_scale, flow_cache=flow_cache, pair_ids=pids, xy_grid=xy_grid,
        )

        dist_decay = 1.0 / (1.0 + 0.25 * abs(idx - center_idx))
        wy = conf * reg_t_weight * dist_decay
        wc = np.clip(conf * 0.95 * dist_decay, 0.0, 0.95)

        acc_y += wy * warped[..., 0]
        w_sum_y += wy
        acc_cr += wc * warped[..., 1]
        acc_cb += wc * warped[..., 2]
        w_sum_c += wc

        if abs(idx - center_idx) == 1:
            hp_nbr = warped[..., 0] - cv2.GaussianBlur(warped[..., 0], (0, 0), 1.1)
            aligned_hp_triplet.append(conf * hp_nbr + (1.0 - conf) * aligned_hp_triplet[0])

    y_temp = acc_y / w_sum_y
    cr_temp = acc_cr / w_sum_c
    cb_temp = acc_cb / w_sum_c

    zones = build_character_zone_weights(y_temp, alpha_u8, face_box_xywh, landmarks_px, raw_sigma_hint=sigma_y)

    y_guide = np.clip(y_temp / 255.0, 0.0, 1.0)
    cr_clean = edge_guided_smooth(y_guide, cr_temp, radius=6, eps=(cfg.chroma_sigma / 255.0) ** 2)
    cb_clean = edge_guided_smooth(y_guide, cb_temp, radius=6, eps=(cfg.chroma_sigma / 255.0) ** 2)
    cr_clean, cb_clean = suppress_dark_shadow_chroma_mottle(
        cr_clean, cb_clean, y_temp, zones, dark_luma_max=cfg.dark_chroma_clamp_luma_max
    )

    eps_skin = ((cfg.skin_spatial_eps_mult * sigma_y) / 255.0) ** 2
    y_spatial_skin = edge_guided_smooth(y_guide, y_temp, radius=3, eps=max(eps_skin, 1e-5))
    y_spatial_bg = edge_guided_smooth(y_guide, y_temp, radius=5, eps=max(2.5 * eps_skin, 1e-5))

    y_fused = (
        zones["detail"] * y_temp
        + zones["torso"] * (0.85 * y_temp + 0.15 * y_spatial_skin)
        + zones["skin"] * y_spatial_skin
        + zones["bg"] * y_spatial_bg
    )

    if len(aligned_hp_triplet) >= 3 and cfg.coherent_pore_gain > 0.0:
        hp_med = np.median(np.stack(aligned_hp_triplet[:3], axis=0), axis=0)
        deadzone = cfg.pore_coring_mult * sigma_y
        hp_cored = np.sign(hp_med) * np.maximum(np.abs(hp_med) - deadzone, 0.0)
        clamp_val = cfg.pore_clamp_norm * 255.0
        hp_clamped = np.clip(hp_cored, -clamp_val, clamp_val)
        y_fused = y_fused + cfg.coherent_pore_gain * (zones["skin"] + 0.5 * zones["detail"]) * hp_clamped

    return np.stack(
        [
            np.clip(y_fused, 0.0, 255.0),
            np.clip(cr_clean, 0.0, 255.0),
            np.clip(cb_clean, 0.0, 255.0),
        ],
        axis=-1,
    ).astype(np.float32)


def denoise_character_window(
    window_bgr_u8: list[np.ndarray],
    center_idx: int,
    alpha_u8: np.ndarray | None = None,
    face_box_xywh: tuple[int, int, int, int] | None = None,
    landmarks_px: np.ndarray | None = None,
    cfg: CharacterDenoiseConfig = CharacterDenoiseConfig(),
    neural_session: FastDVDnetStreamingSession | None = None,
) -> np.ndarray:
    """Denoise center frame of a BGR sliding window using exact BT.709 conversion."""
    ycbcr_list = [bgr_to_ycrcb_bt709(f) for f in window_bgr_u8]
    out_ycc = denoise_character_ycrcb_window(
        ycbcr_list,
        center_idx,
        alpha_u8=alpha_u8,
        face_box_xywh=face_box_xywh,
        landmarks_px=landmarks_px,
        cfg=cfg,
        neural_session=neural_session,
    )
    return ycrcb_to_bgr_bt709(out_ycc)


def region_weighted_cas_and_upscale_ycrcb(
    ycbcr_f32: np.ndarray,
    zones: dict[str, np.ndarray],
    target_w: int,
    target_h: int,
    cfg: CharacterDenoiseConfig = CharacterDenoiseConfig(),
) -> np.ndarray:
    """Identity-locked Lanczos upscale + region-weighted CAS LAST directly on BT.709 YCrCb."""
    h, w = ycbcr_f32.shape[:2]
    if (w, h) != (target_w, target_h):
        up_ycc = cv2.resize(ycbcr_f32.astype(np.float32), (target_w, target_h), interpolation=cv2.INTER_LANCZOS4)
        up_zones = {
            k: cv2.resize(v, (target_w, target_h), interpolation=cv2.INTER_LINEAR) for k, v in zones.items()
        }
    else:
        up_ycc = ycbcr_f32.astype(np.float32).copy()
        up_zones = zones

    y = np.clip(up_ycc[..., 0] / 255.0, 0.0, 1.0)
    y_n = np.pad(y, 1, mode="edge")
    top = y_n[:-2, 1:-1]
    bot = y_n[2:, 1:-1]
    left = y_n[1:-1, :-2]
    right = y_n[1:-1, 2:]
    center = y

    mn = np.minimum(np.minimum(np.minimum(top, bot), np.minimum(left, right)), center)
    mx = np.maximum(np.maximum(np.maximum(top, bot), np.maximum(left, right)), center)
    amp = np.sqrt(np.clip(np.minimum(mn, 1.0 - mx) / np.maximum(mx, 1e-4), 0.0, 1.0))

    sharpen_cap = float(house_standards.get("picture.sharpen_max"))
    cas_strength = np.clip(
        cfg.cas_detail * up_zones["detail"]
        + cfg.cas_torso * up_zones["torso"]
        + cfg.cas_skin * up_zones["skin"]
        + cfg.cas_bg * up_zones["bg"],
        0.0,
        sharpen_cap,
    )
    w_lobe = amp * (-0.125)
    y_cas_full = (center + w_lobe * (top + bot + left + right)) / np.maximum(1.0 + 4.0 * w_lobe, 1e-4)
    y_cas = np.clip(center + cas_strength * (y_cas_full - center), 0.0, 1.0)

    if cfg.bg_dof_sigma > 0.0:
        y_bg_soft = cv2.GaussianBlur(y, (0, 0), cfg.bg_dof_sigma)
        y_cas = y_cas * (1.0 - up_zones["bg"]) + y_bg_soft * up_zones["bg"]

    up_ycc[..., 0] = np.clip(y_cas * 255.0, 0.0, 255.0)
    return up_ycc


def region_weighted_cas_and_upscale(
    bgr_u8: np.ndarray,
    zones: dict[str, np.ndarray],
    target_w: int,
    target_h: int,
    cfg: CharacterDenoiseConfig = CharacterDenoiseConfig(),
) -> np.ndarray:
    """Identity-locked Lanczos upscale + region-weighted Contrast-Adaptive Sharpening (CAS) LAST."""
    ycc = bgr_to_ycrcb_bt709(bgr_u8)
    out_ycc = region_weighted_cas_and_upscale_ycrcb(ycc, zones, target_w, target_h, cfg=cfg)
    return ycrcb_to_bgr_bt709(out_ycc)


def _probe_video(path: Path) -> tuple[int, int, float]:
    out = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate",
            "-of",
            "csv=p=0",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    ).stdout.strip()
    if not out:
        raise ValueError(f"ffprobe found no video stream in {path}")
    w_s, h_s, fps_s = out.splitlines()[0].split(",")[:3]
    num, _, den = fps_s.partition("/")
    den_val = float(den or 1.0)
    return int(w_s), int(h_s), float(num) / max(1.0, den_val)


def _stream_frames(
    path: Path,
    w: int,
    h: int,
    pix_fmt: str = "yuv444p",
    scale_wh: tuple[int, int] | None = None,
    vf: str | None = None,
    threads: int = 7,
) -> Iterator[np.ndarray]:
    ch = 1 if pix_fmt == "gray" else 3
    bps = 2 if pix_fmt == "yuv444p10le" else 1
    t_s = str(max(1, min(7, int(threads))))
    cmd = ["nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-threads", t_s, "-filter_threads", t_s, "-sws_dither", "none", "-i", str(path)]
    vf_parts: list[str] = []
    if vf:
        vf_parts.append(vf)
    if scale_wh is not None:
        vf_parts.append(f"scale={scale_wh[0]}:{scale_wh[1]}:sws_dither=none")
    if vf_parts:
        cmd += ["-vf", ",".join(vf_parts)]
    cmd += ["-f", "rawvideo", "-pix_fmt", pix_fmt, "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    frame_bytes = w * h * ch * bps
    assert proc.stdout is not None
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            if pix_fmt == "yuv444p10le":
                arr16 = np.frombuffer(buf, dtype="<u2").reshape((3, h, w))
                yield gpu_fused_denoise.yuv444p10le_to_ycrcb_f32(arr16)
            else:
                arr = np.frombuffer(buf, dtype=np.uint8)
                yield arr.reshape((h, w)) if ch == 1 else _yuv444p_to_ycrcb_f32(arr.reshape((3, h, w)))
    finally:
        proc.stdout.close()
        rc = proc.wait()
        err = proc.stderr.read().decode("utf-8", errors="replace").strip() if proc.stderr else ""
        if proc.stderr:
            proc.stderr.close()
        if rc != 0:
            raise RuntimeError(f"FFmpeg decode failed ({rc}) on {path}: {err}")


def process_video_stream(
    in_video: Path,
    out_video: Path,
    alpha_video: Path | None = None,
    face_boxes_json: Path | None = None,
    upscale_wh: tuple[int, int] | None = None,
    apply_cas_last: bool = False,
    input_limited: bool = False,
    experimental_ab: bool = False,
    require_neural: bool = False,
    allow_cpu_fallback: bool = False,
    weights_path: Path | None = None,
    device: str = "auto",
    telemetry_report: Path | None = None,
    cfg: CharacterDenoiseConfig = CharacterDenoiseConfig(),
) -> dict[str, Any]:
    """Stream-process a CFR plate into a lossless FFV1 yuv444p10le BT.709 denoised character plate."""
    t_start = time.monotonic()
    _check_backend_policy(cfg.backend, experimental_ab=experimental_ab)

    cv2.setNumThreads(cfg.cpu_threads)
    w, h, fps = _probe_video(in_video)
    out_w, out_h = upscale_wh if upscale_wh is not None else (w, h)
    if out_w < 16 or out_h < 16:
        raise CharacterDenoiseRefusal(f"Invalid target size {out_w}x{out_h}; dimensions must be >= 16")

    max_up = float(house_standards.get("camera.effective_upscale_max"))
    up_factor = max(out_w / max(1, w), out_h / max(1, h))
    if up_factor > max_up + 1e-6 and not input_limited:
        raise CharacterDenoiseRefusal(
            f"Upscale factor {up_factor:.3f} exceeds house camera.effective_upscale_max ({max_up}); pass --input-limited for sub-HD sources."
        )

    neural_session: FastDVDnetStreamingSession | RaftScunetStreamingSession | None = None
    effective_backend = cfg.backend
    fallback_reason = ""
    if cfg.backend == "fastdvdnet-masked":
        neural_session, fallback_reason = try_create_fastdvdnet_session(
            weights_path=weights_path, device=device, max_vram_mib=cfg.max_vram_mib
        )
        if neural_session is None:
            strict_gpu_reject = require_neural or (device != "cpu" and not allow_cpu_fallback and house_standards.is_strict_gpu_mode())
            if strict_gpu_reject:
                raise CharacterDenoiseRefusal(
                    f"FastDVDnet GPU required in production (refusing silent CPU fallback to {_DEFAULTS['fallback_backend']}): {fallback_reason}"
                )
            effective_backend = _DEFAULTS["fallback_backend"]
            if fallback_reason:
                print(f"WARN character_video_denoise: falling back to {effective_backend}: {fallback_reason}", file=sys.stderr)
    elif cfg.backend == "raft-scunet":
        neural_session, fallback_reason = try_create_raft_scunet_session(
            scunet_weights=weights_path, device=device, max_vram_mib=cfg.max_vram_mib, cfg=cfg,
            experimental_ab=experimental_ab,
        )
        if neural_session is None:
            strict_gpu_reject = require_neural or (device != "cpu" and not allow_cpu_fallback and house_standards.is_strict_gpu_mode())
            if strict_gpu_reject:
                raise CharacterDenoiseRefusal(
                    f"raft-scunet GPU required in production (refusing silent CPU fallback to {_DEFAULTS['fallback_backend']}): {fallback_reason}"
                )
            effective_backend = _DEFAULTS["fallback_backend"]
            if fallback_reason:
                print(f"WARN character_video_denoise: falling back to {effective_backend}: {fallback_reason}", file=sys.stderr)

    out_video.parent.mkdir(parents=True, exist_ok=True)
    if effective_backend == "fftdnoiz-region":
        t_cap = max(1, min(7, int(cfg.cpu_threads)))
        vf_parts: list[str] = []
        if cfg.pre_deblock:
            vf_parts.append("deblock=filter=weak:block=4")
        vf_parts.append(str(house_standards.get("picture.character_video_denoise.chroma_preclean_vf")))
        if (out_w, out_h) != (w, h):
            vf_parts.append(
                f"scale={out_w}:{out_h}:flags=lanczos+accurate_rnd+full_chroma_int:in_color_matrix=bt709:out_color_matrix=bt709:in_range=tv:out_range=tv"
            )
        if apply_cas_last:
            vf_parts.append(str(house_standards.get("picture.sharpen_last_vf")))
        vf_parts.append("setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709")
        subprocess.run(
            [
                "nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", str(t_cap),
                "-filter_threads", str(t_cap),
                "-i", str(in_video), "-threads", str(t_cap), "-vf", ",".join(vf_parts),
                "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
                "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-an", str(out_video),
            ],
            check=True,
            timeout=1800,
        )
        elapsed_s = round(time.monotonic() - t_start, 3)
        rep = {
            "ok": True,
            "requested_backend": cfg.backend,
            "backend": effective_backend,
            "input_size": [w, h],
            "output_size": [out_w, out_h],
            "fps": round(fps, 3),
            "duration_s": elapsed_s,
            "output": str(out_video),
        }
        if telemetry_report is not None:
            rec = pipeline_telemetry.PipelineTelemetryRecorder(telemetry_report, final_output=str(out_video))
            rec.record_stage("character_video_denoise", duration_s=elapsed_s, backend=effective_backend, settings=asdict(cfg))
            rec.save()
        return rep

    face_boxes: list[tuple[int, int, int, int] | None] | None = None
    if face_boxes_json is not None:
        if not face_boxes_json.is_file():
            raise FileNotFoundError(f"face_boxes_json not found: {face_boxes_json}")
        raw_fb = json.loads(face_boxes_json.read_text(encoding="utf-8"))
        face_boxes = [
            (int(b[0] * w), int(b[1] * h), int(b[2] * w), int(b[3] * h)) if b is not None else None for b in raw_fb
        ]

    if alpha_video is not None and not alpha_video.is_file():
        raise FileNotFoundError(f"alpha_video not found: {alpha_video}")

    yunet = None
    if YUNET_DEFAULT.is_file():
        if device != "cpu" and hasattr(cv2, "cuda"):
            try:
                if cv2.cuda.getCudaEnabledDeviceCount() > 0:
                    yunet = cv2.FaceDetectorYN.create(str(YUNET_DEFAULT), "", (w, h), 0.5, backend_id=cv2.dnn.DNN_BACKEND_CUDA, target_id=cv2.dnn.DNN_TARGET_CUDA_FP16)
            except Exception:
                yunet = None
        if yunet is None:
            yunet = cv2.FaceDetectorYN.create(str(YUNET_DEFAULT), "", (w, h), 0.5)
    haar = None if yunet is not None else cv2.CascadeClassifier(os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml"))

    pipe_pix_fmt = "yuv444p10le" if neural_session is not None else "yuv444p"
    stage_telem = gpu_fused_denoise.DenoiseStageTelemetry(
        tensor_pipeline_device=(neural_session.device if neural_session is not None else "cpu-numpy"),
        pipe_pix_fmt=pipe_pix_fmt,
    )
    fused_engine: Any = (
        neural_session
        if isinstance(neural_session, RaftScunetStreamingSession)
        else (gpu_fused_denoise.GpuFusedFastDVDnetEngine(neural_session, cfg) if neural_session is not None else None)
    )
    if neural_session is not None and fused_engine is not None and not isinstance(neural_session, RaftScunetStreamingSession):
        neural_session._gpu_fused_engine = fused_engine

    t_total = max(1, min(7, int(cfg.cpu_threads)))
    if alpha_video is not None and t_total >= 4:
        t_vid, t_alp, t_wr = 2, 1, t_total - 3
    elif alpha_video is not None:
        t_vid, t_alp, t_wr = 1, 1, 1
    elif t_total >= 3:
        t_vid, t_alp, t_wr = max(1, t_total // 3), 1, max(1, t_total - max(1, t_total // 3))
    else:
        t_vid, t_alp, t_wr = 1, 1, 1

    writer = subprocess.Popen(
        [
            "nice", "-n", "10", "ffmpeg", "-nostdin", "-v", "error", "-y", "-filter_threads", "1",
            "-f", "rawvideo", "-pix_fmt", pipe_pix_fmt, "-s", f"{out_w}x{out_h}", "-r", f"{fps:.3f}",
            "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-i", "-", "-threads", str(t_wr),
            "-vf", "setparams=range=tv:colorspace=bt709:color_primaries=bt709:color_trc=bt709",
            "-c:v", "ffv1", "-level", "3", "-pix_fmt", "yuv444p10le",
            "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
            "-an", str(out_video),
        ],
        stdin=subprocess.PIPE,
    )
    assert writer.stdin is not None

    pre_vf_parts: list[str] = []
    if cfg.pre_deblock:
        pre_vf_parts.append("deblock=filter=weak:block=4")
    if cfg.chroma_preclean:
        pre_vf_parts.append(str(house_standards.get("picture.character_video_denoise.chroma_preclean_vf")))
    chroma_vf = ",".join(pre_vf_parts) if pre_vf_parts else None
    vid_iter = _stream_frames(in_video, w, h, pipe_pix_fmt, vf=chroma_vf, threads=t_vid)
    alp_iter = _stream_frames(alpha_video, w, h, "gray", scale_wh=(w, h), threads=t_alp) if alpha_video is not None else None

    rad = cfg.window_radius
    win_len = 2 * rad + 1
    win_ycc: deque[np.ndarray] = deque(maxlen=win_len)
    win_alp: deque[np.ndarray | None] = deque(maxlen=win_len)
    win_det: deque[np.ndarray | None] = deque(maxlen=win_len)
    win_ids: deque[int] = deque(maxlen=win_len)
    frames_pulled = 0
    eof = False
    last_raw_det: np.ndarray | None = None
    jump_streak: int = 0
    det_stride = max(1, int(cfg.yunet_stride))

    def _detect_face_strided(ycc: np.ndarray, frame_idx: int) -> np.ndarray | None:
        nonlocal last_raw_det, jump_streak
        if frame_idx % det_stride != 0 and last_raw_det is not None:
            return last_raw_det
        raw_faces = None
        if yunet is not None:
            _, raw_faces = yunet.detect(ycrcb_to_bgr_bt709(ycc))
        elif haar is not None and not haar.empty():
            y_u8 = np.clip(ycc[..., 0] + 0.5, 0, 255).astype(np.uint8)
            det = haar.detectMultiScale(y_u8, 1.15, 4)
            if len(det) > 0:
                raw_faces = np.asarray(det, dtype=np.float32)
        if raw_faces is None or len(raw_faces) == 0:
            return last_raw_det
        cand = filter_plausible_yunet_detection(raw_faces, h, prev_det=last_raw_det)
        if cand is not None:
            last_raw_det = cand
            jump_streak = 0
            return last_raw_det
        # Re-anchor after 4 consecutive plausible upper-frame detections at a new shot/reframe
        unanchored = filter_plausible_yunet_detection(raw_faces, h, prev_det=None)
        if unanchored is not None:
            jump_streak += 1
            if jump_streak >= 4:
                last_raw_det = unanchored
                jump_streak = 0
        else:
            jump_streak = 0
        return last_raw_det

    def _pull_one() -> bool:
        nonlocal frames_pulled, eof
        if eof:
            return False
        t_dec0 = time.monotonic()
        try:
            f = next(vid_iter)
        except StopIteration:
            stage_telem.decode_io_s += time.monotonic() - t_dec0
            eof = True
            if alp_iter is not None:
                try:
                    next(alp_iter)
                    raise RuntimeError("alpha_video has more frames than input video (frame count mismatch)")
                except StopIteration:
                    pass
            return False
        a: np.ndarray | None = None
        if alp_iter is not None:
            try:
                a = next(alp_iter)
            except StopIteration as exc:
                raise RuntimeError(f"alpha_video ended early at frame {frames_pulled} (frame count mismatch)") from exc
        stage_telem.decode_io_s += time.monotonic() - t_dec0
        t_ft0 = time.monotonic()
        d = _detect_face_strided(f, frames_pulled) if face_boxes is None else None
        stage_telem.face_track_s += time.monotonic() - t_ft0
        win_ycc.append(f)
        win_alp.append(a)
        win_det.append(d)
        win_ids.append(frames_pulled)
        frames_pulled += 1
        return True

    if neural_session is None:
        fh = max(16, int(round(h * cfg.flow_scale))) if min(h, w) >= 320 else h
        fw = max(16, int(round(w * cfg.flow_scale))) if min(h, w) >= 320 else w
        dis = _create_dis_flow(fh, fw)
        flow_cache: OrderedDict[tuple[int, int], np.ndarray] | None = OrderedDict()
        xy_grid: tuple[np.ndarray, np.ndarray] | None = np.meshgrid(np.arange(w, dtype=np.float32), np.arange(h, dtype=np.float32))
    else:
        dis = None
        flow_cache = None
        xy_grid = None
    frames_written = 0
    last_box: tuple[int, int, int, int] | None = None
    sigma_in_samples: list[dict[str, float]] = []
    sigma_out_samples: list[dict[str, float]] = []
    prev_dn_y: np.ndarray | None = None

    try:
        init_ycc: list[np.ndarray] = []
        init_alp: list[np.ndarray | None] = []
        init_det: list[np.ndarray | None] = []
        init_ids: list[int] = []
        for _ in range(rad + 1):
            if not _pull_one():
                break
            init_ycc.append(win_ycc[-1])
            init_alp.append(win_alp[-1])
            init_det.append(win_det[-1])
            init_ids.append(win_ids[-1])

        if not init_ycc:
            raise ValueError(f"Input video {in_video} produced 0 frames")

        win_ycc = deque(([init_ycc[0]] * rad) + init_ycc, maxlen=win_len)
        win_alp = deque(([init_alp[0]] * rad) + init_alp, maxlen=win_len)
        win_det = deque(([init_det[0]] * rad) + init_det, maxlen=win_len)
        win_ids = deque(([init_ids[0]] * rad) + init_ids, maxlen=win_len)
        while len(win_ycc) < win_len:
            win_ycc.append(win_ycc[-1])
            win_alp.append(win_alp[-1])
            win_det.append(win_det[-1])
            win_ids.append(win_ids[-1])

        while frames_written < frames_pulled or not eof:
            c_alp = win_alp[rad]
            box: tuple[int, int, int, int] | None = None
            landmarks_px: np.ndarray | None = None
            if face_boxes is not None:
                if frames_written < len(face_boxes):
                    box = face_boxes[frames_written]
                    if box is not None:
                        last_box = box
                else:
                    box = last_box
            else:
                valid_dets = [d for d in win_det if d is not None]
                if valid_dets:
                    min_dim = min(len(d) for d in valid_dets)
                    med = np.median(np.stack([d[:min_dim] for d in valid_dets], axis=0), axis=0)
                    box = (int(med[0]), int(med[1]), int(med[2]), int(med[3]))
                    if min_dim >= 14:
                        landmarks_px = med[4:14].reshape(5, 2).astype(np.float32)
                    last_box = box
                else:
                    box = last_box

            in_nbrs = [
                win_ycc[idx][..., 0]
                for idx in (rad - 1, rad + 1)
                if 0 <= idx < len(win_ycc) and idx != rad and win_ids[idx] != win_ids[rad]
            ]
            sampled_sigma: float | None = None
            if frames_written % 15 == 0 or frames_written == 1:
                if in_nbrs or frames_written % 15 == 0:
                    m_in = estimate_multiscale_noise_metrics(win_ycc[rad][..., 0], nbr_y_frames=in_nbrs)
                    sigma_in_samples.append(m_in)
                    sampled_sigma = m_in["sigma_combined"]

            if fused_engine is not None and len(win_ycc) == 5 and rad == 2:
                sig_y = sampled_sigma if sampled_sigma is not None else estimate_multiscale_noise_sigma(win_ycc[rad][..., 0], nbr_y_frames=in_nbrs)
                dn_ycc, inf_s, pst_s = fused_engine.denoise_ycrcb_window(
                    list(win_ycc), sigma_y=sig_y, alpha_u8=c_alp, face_box_xywh=box, landmarks_px=landmarks_px, frame_ids=list(win_ids),
                )
                stage_telem.fastdvdnet_infer_s += inf_s
                stage_telem.gpu_mask_and_post_s += pst_s
            else:
                t_dn0 = time.monotonic()
                dn_ycc = denoise_character_ycrcb_window(
                    list(win_ycc),
                    rad,
                    c_alp,
                    box,
                    landmarks_px=landmarks_px,
                    cfg=cfg,
                    dis=dis,
                    neural_session=neural_session,
                    frame_ids=list(win_ids),
                    flow_cache=flow_cache,
                    xy_grid=xy_grid,
                )
                stage_telem.gpu_mask_and_post_s += time.monotonic() - t_dn0
            if apply_cas_last or (out_w, out_h) != (w, h):
                z = build_character_zone_weights(dn_ycc[..., 0], c_alp, box, landmarks_px=landmarks_px)
                active_cfg = cfg if apply_cas_last else CharacterDenoiseConfig(
                    **{**asdict(cfg), "cas_detail": 0.0, "cas_torso": 0.0, "cas_skin": 0.0, "cas_bg": 0.0}
                )
                dn_ycc = region_weighted_cas_and_upscale_ycrcb(dn_ycc, z, out_w, out_h, active_cfg)

            if frames_written % 15 == 0 or frames_written == 1:
                out_nbrs = [prev_dn_y] if (prev_dn_y is not None and prev_dn_y.shape == dn_ycc[..., 0].shape) else None
                if out_nbrs is not None or frames_written % 15 == 0:
                    sigma_out_samples.append(estimate_multiscale_noise_metrics(dn_ycc[..., 0], nbr_y_frames=out_nbrs))
            prev_dn_y = dn_ycc[..., 0].copy()

            t_enc0 = time.monotonic()
            if pipe_pix_fmt == "yuv444p10le":
                writer.stdin.write(gpu_fused_denoise.ycrcb_f32_to_yuv444p10le(dn_ycc).tobytes())
            else:
                writer.stdin.write(_ycrcb_to_yuv444p_u8(dn_ycc).tobytes())
            stage_telem.encode_io_s += time.monotonic() - t_enc0
            frames_written += 1
            stage_telem.frames_processed = frames_written

            if not _pull_one():
                if frames_written >= frames_pulled:
                    break
                win_ycc.append(win_ycc[-1])
                win_alp.append(win_alp[-1])
                win_det.append(win_det[-1])
                win_ids.append(win_ids[-1])
    finally:
        temp1_hits = neural_session.temp1_cache_hits if neural_session is not None else 0
        temp1_calls = neural_session.temp1_calls if neural_session is not None else 0
        if neural_session is not None:
            neural_session.close()
        if hasattr(vid_iter, "close"):
            vid_iter.close()
        if alp_iter is not None and hasattr(alp_iter, "close"):
            alp_iter.close()
        try:
            writer.stdin.close()
        except BrokenPipeError:
            pass
        rc = writer.wait()

    if rc != 0:
        raise RuntimeError(f"FFmpeg FFV1 writer exited with status {rc}")

    elapsed_s = round(time.monotonic() - t_start, 3)
    def _avg_metric(samples: list[dict[str, float]], key: str) -> float:
        return round(float(np.mean([s[key] for s in samples])), 4) if samples else 0.0

    metrics = {
        "raw_luma_sigma_mean": _avg_metric(sigma_in_samples, "sigma_combined"),
        "denoised_luma_sigma_mean": _avg_metric(sigma_out_samples, "sigma_combined"),
        "raw_multiscale_sigma_mean": _avg_metric(sigma_in_samples, "sigma_combined"),
        "denoised_multiscale_sigma_mean": _avg_metric(sigma_out_samples, "sigma_combined"),
        "raw_sigma_1x_mean": _avg_metric(sigma_in_samples, "sigma_1x"),
        "raw_sigma_2x_mean": _avg_metric(sigma_in_samples, "sigma_2x"),
        "raw_sigma_temporal_mad_mean": _avg_metric(sigma_in_samples, "sigma_temporal_mad"),
        "denoised_sigma_1x_mean": _avg_metric(sigma_out_samples, "sigma_1x"),
        "denoised_sigma_2x_mean": _avg_metric(sigma_out_samples, "sigma_2x"),
        "denoised_sigma_temporal_mad_mean": _avg_metric(sigma_out_samples, "sigma_temporal_mad"),
        "chroma_preclean_applied": bool(cfg.chroma_preclean),
        "neural_zone_sigma_floor_8bit": {
            "detail": cfg.neural_floor_detail,
            "skin": cfg.neural_floor_skin,
            "torso": cfg.neural_floor_torso,
            "bg": cfg.neural_floor_bg,
        },
        "fastdvdnet_temp1_calls": temp1_calls,
        "fastdvdnet_temp1_cache_hits": temp1_hits,
        **stage_telem.to_metrics_dict(elapsed_s),
    }
    rep = {
        "ok": True,
        "requested_backend": cfg.backend,
        "backend": effective_backend,
        "fallback_reason": fallback_reason or None,
        "frames": frames_written,
        "input_size": [w, h],
        "output_size": [out_w, out_h],
        "fps": round(fps, 3),
        "duration_s": elapsed_s,
        "metrics": metrics,
        "output": str(out_video),
    }
    if telemetry_report is not None:
        rec = pipeline_telemetry.PipelineTelemetryRecorder(telemetry_report, final_output=str(out_video))
        rec.record_stage(
            "character_video_denoise",
            duration_s=elapsed_s,
            backend=effective_backend,
            frames=frames_written,
            fallback_reason=fallback_reason,
            settings=asdict(cfg),
            metrics=metrics,
        )
        rec.save()
    return rep


def _parse_upscale_wh(raw: str) -> tuple[int, int]:
    if not re.fullmatch(r"\d+x\d+", raw.strip().lower()):
        raise CharacterDenoiseRefusal(f"Invalid --upscale format {raw!r}; expected WxH (e.g. 1080x1920)")
    uw, uh = (int(v) for v in raw.strip().lower().split("x"))
    if uw < 16 or uh < 16:
        raise CharacterDenoiseRefusal(f"Invalid --upscale dimensions {uw}x{uh}; both must be >= 16")
    return uw, uh


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ChaosCut Character-Focused 4-Zone Neural & Temporal Video Denoiser.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_audit = sub.add_parser("audit-spdx")
    p_audit.add_argument("models", nargs="+")

    p_plan = sub.add_parser("emit-config")
    p_plan.add_argument("--backend", choices=ALLOWED_BACKENDS, default=_DEFAULTS["default_backend"])
    p_plan.add_argument("--experimental-ab", action="store_true")
    p_plan.add_argument("--width", type=int, default=1080)
    p_plan.add_argument("--height", type=int, default=1920)

    p_run = sub.add_parser("denoise-video")
    p_run.add_argument("--in", dest="in_video", type=Path, required=True)
    p_run.add_argument("--out", dest="out_video", type=Path, required=True)
    p_run.add_argument("--alpha", dest="alpha_video", type=Path)
    p_run.add_argument("--face-boxes", dest="face_boxes", type=Path)
    p_run.add_argument("--backend", choices=ALLOWED_BACKENDS, default=_DEFAULTS["default_backend"])
    p_run.add_argument("--experimental-ab", action="store_true")
    p_run.add_argument("--require-neural", action="store_true", help="Fail closed (exit 2) if FastDVDnet weights/PyTorch are missing")
    p_run.add_argument("--allow-cpu-fallback", action="store_true", help="Allow CPU dis-wiener fallback when CUDA/FastDVDnet weights are absent (tests only)")
    p_run.add_argument("--weights", type=Path, default=None, help="Explicit FastDVDnet model.pth path")
    p_run.add_argument("--device", default="auto", help="auto | cpu | cuda:0")
    p_run.add_argument("--telemetry-report", type=Path, default=None, help="Optional episode debug_report.json path")
    p_run.add_argument("--upscale", help="Optional WxH target resolution (Lanczos identity-locked)")
    p_run.add_argument("--input-limited", action="store_true", help="Allow sub-HD upscale past house cap with INPUT-LIMITED tag")
    p_run.add_argument("--cas-last", action="store_true", help="Apply region-weighted CAS sharpen after denoise/upscale")
    p_run.add_argument("--no-chroma-preclean", action="store_true", help="Disable default chroma fftdnoiz planes=6 pre-clean")
    p_run.add_argument("--threads", type=int, default=7)

    args = ap.parse_args(argv)
    try:
        if args.cmd == "audit-spdx":
            rc, rep = audit_spdx_models(args.models)
            print(json.dumps(rep, indent=2))
            return rc
        if args.cmd == "emit-config":
            _check_backend_policy(args.backend, experimental_ab=args.experimental_ab)
            cfg = CharacterDenoiseConfig(backend=args.backend, target_width=args.width, target_height=args.height)
            print(json.dumps(asdict(cfg), indent=2))
            return 0
        if args.cmd == "denoise-video":
            _check_backend_policy(args.backend, experimental_ab=args.experimental_ab)
            up_wh = _parse_upscale_wh(args.upscale) if args.upscale else None
            cfg = CharacterDenoiseConfig(
                backend=args.backend,
                cpu_threads=min(7, max(1, args.threads)),
                chroma_preclean=not args.no_chroma_preclean,
            )
            rep = process_video_stream(
                args.in_video,
                args.out_video,
                alpha_video=args.alpha_video,
                face_boxes_json=args.face_boxes,
                upscale_wh=up_wh,
                apply_cas_last=args.cas_last,
                input_limited=args.input_limited,
                experimental_ab=args.experimental_ab,
                require_neural=args.require_neural,
                allow_cpu_fallback=args.allow_cpu_fallback,
                weights_path=args.weights,
                device=args.device,
                telemetry_report=args.telemetry_report,
                cfg=cfg,
            )
            print(json.dumps(rep, indent=2))
            return 0
    except CharacterDenoiseRefusal as exc:
        print(json.dumps({"ok": False, "refused": True, "error": exc.message}), file=sys.stderr)
        return 2
    return 1


if __name__ == "__main__":
    sys.exit(main())
