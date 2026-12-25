#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Formula v9.3 Unified Cloud-CPU Producer & 4-Zone Broadcast-HD Presenter Restoration.

Implements:
- Stage 3 audio plan (`podcast_voice_isolator.py --studio-dereverb` + `voiceqa.py --check-studio`
  + `dynamic_vocal_pocket.py` + two-pass oversampled `alimiter level=0` bus lock).
- Stage 4 presenter 4-zone Broadcast-HD restoration math (4096-bin linear sRGB LUT,
  2-worker chunking with 12-frame warmup, dark-eyeglass-temple guard, adaptive EMA,
  linear-light rim yellow despill, EMA neutral daylight WB, A0 elliptical shadow delight
  with black_anchor, 0.76 tanh eyeglass glare knee, region-weighted CAS strictly LAST,
  and safe `--cleanup-raw-after-preclean` raw unlink).
- Stage 5/6 Dual Studio Master (CRF 17 BT.709) + Drive-RPC companion (`-c:a copy`, <= 6.8 MB).
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any, Mapping, Optional, Sequence

import numpy as np

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)
import house_standards  # noqa: E402

__all__ = [
    "build_preclean_command",
    "compute_alimiter_filter",
    "build_stage3_audio_plan",
    "plan_chunk_workers",
    "build_srgb_luts",
    "apply_formula_v93_frame_math",
    "cleanup_raw_after_preclean",
    "build_dual_delivery_commands",
]

_CTRL_RE = re.compile(r"[\x00-\x1F\x7F]")
_FFMPEG_PROTO_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
_FFMPEG_COMMA_PROTO_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*,")


def _as_finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite real number, got {type(value).__name__}")
    try:
        out = float(value)
    except OverflowError as exc:
        raise ValueError(f"{name} overflows float") from exc
    if not math.isfinite(out):
        raise ValueError(f"{name} must be finite, got {value!r}")
    return out


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} must be an integer, got {type(value).__name__}")
    return value


def _validate_path_arg(path: str | Path, name: str) -> str:
    raw = os.fspath(path)
    if not isinstance(raw, str) or not raw:
        raise ValueError(f"{name} must be a non-empty path")
    if _CTRL_RE.search(raw):
        raise ValueError(f"{name} contains control characters")
    if raw != raw.strip():
        raise ValueError(f"{name} must not have leading or trailing whitespace")
    if raw.lstrip().startswith("-"):
        raise ValueError(f"{name} must not start with '-' (option injection guard)")
    if "://" in raw or _FFMPEG_PROTO_RE.match(raw) or _FFMPEG_COMMA_PROTO_RE.match(raw):
        raise ValueError(f"{name} must be a local filesystem path, not a protocol/URI: {raw!r}")
    parts = raw.replace("\\", "/").split("/")
    if ".." in parts:
        raise ValueError(f"{name} must not contain '..' path traversal components: {raw!r}")
    return raw


def _norm_path_key(raw: str) -> str:
    return os.path.normcase(os.path.normpath(os.path.realpath(raw)))


def _require_distinct_paths(pairs: Sequence[tuple[str, str, str, str]]) -> None:
    for a_name, a_val, b_name, b_val in pairs:
        if _norm_path_key(a_val) == _norm_path_key(b_val):
            raise ValueError(f"{a_name} and {b_name} must resolve to distinct paths ({a_val!r})")


def _verify_regular_file(path: Path, name: str, *, require_nonempty: bool = False) -> os.stat_result:
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    if hasattr(os, "O_NONBLOCK"):
        flags |= os.O_NONBLOCK
    fd = os.open(os.fspath(path), flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(f"{name} must be a regular file, not FIFO/device/directory: {path}")
        if require_nonempty and st.st_size <= 0:
            raise ValueError(f"{name} is empty: {path}")
        return st
    finally:
        os.close(fd)


def build_preclean_command(input_path: str | Path, output_path: str | Path) -> list[str]:
    """Build deterministic FFmpeg preclean command from house `cpu_failover_hd.preclean_vf`."""
    in_s = _validate_path_arg(input_path, "input_path")
    out_s = _validate_path_arg(output_path, "output_path")
    _require_distinct_paths([("input_path", in_s, "output_path", out_s)])
    vf = str(house_standards.get("cpu_failover_hd.preclean_vf"))
    return [
        "ffmpeg",
        "-hide_banner",
        "-v",
        "error",
        "-y",
        "-i",
        in_s,
        "-vf",
        vf,
        "-c:v",
        "ffv1",
        "-level",
        "3",
        "-an",
        out_s,
    ]


def compute_alimiter_filter(gain_db: float, *, auto_level: bool = False) -> str:
    """Build pure-linear oversampled `alimiter level=0` FFmpeg audio filter from house keys."""
    if not isinstance(auto_level, bool):
        raise ValueError("auto_level must be a bool")
    if auto_level or bool(house_standards.get("loudness.alimiter_auto_level")):
        raise ValueError("alimiter auto-makeup (level=1) is banned; Formula v9.3 locks level=0")
    g = _as_finite_float(gain_db, "gain_db")
    if not (-30.0 <= g <= 24.0):
        raise ValueError(f"gain_db out of safe bounds [-30.0, 24.0]: {g}")
    oversample_hz = _as_int(house_standards.get("loudness.limiter_oversample_hz"), "limiter_oversample_hz")
    limit_lin = _as_finite_float(
        house_standards.get("loudness.alimiter_limit_linear_2dbtp"), "alimiter_limit_linear_2dbtp"
    )
    attack_ms = _as_int(house_standards.get("loudness.alimiter_attack_ms"), "alimiter_attack_ms")
    release_ms = _as_int(house_standards.get("loudness.alimiter_release_ms"), "alimiter_release_ms")
    latency = _as_int(house_standards.get("loudness.alimiter_latency"), "alimiter_latency")
    out_sr = _as_int(house_standards.get("qa_thresholds.audio_sample_rate_hz"), "audio_sample_rate_hz")
    return (
        f"volume={g:.2f}dB,"
        f"aresample={oversample_hz},"
        f"alimiter=limit={limit_lin:.6f}:level=0:attack={attack_ms}:release={release_ms}:latency={latency},"
        f"aresample={out_sr}"
    )


def build_stage3_audio_plan(
    raw_media: str | Path,
    voice_wav: str | Path,
    bgm_in: str | Path,
    bgm_pocket_wav: str | Path,
    mix_in: str | Path,
    master_out: str | Path,
    *,
    gain_db: float = 0.0,
    voice_target_lufs: float = -16.0,
    pocket_db: float = -4.5,
) -> dict[str, Any]:
    """Build deterministic Stage 3 Formula v9.3 voice dereverb, QA, vocal-pocket & level=0 master plan."""
    raw_s = _validate_path_arg(raw_media, "raw_media")
    voice_s = _validate_path_arg(voice_wav, "voice_wav")
    bgm_s = _validate_path_arg(bgm_in, "bgm_in")
    bgm_out_s = _validate_path_arg(bgm_pocket_wav, "bgm_pocket_wav")
    mix_s = _validate_path_arg(mix_in, "mix_in")
    master_s = _validate_path_arg(master_out, "master_out")

    _require_distinct_paths(
        [
            ("raw_media", raw_s, "voice_wav", voice_s),
            ("raw_media", raw_s, "bgm_pocket_wav", bgm_out_s),
            ("raw_media", raw_s, "master_out", master_s),
            ("bgm_in", bgm_s, "bgm_pocket_wav", bgm_out_s),
            ("bgm_in", bgm_s, "voice_wav", voice_s),
            ("bgm_in", bgm_s, "master_out", master_s),
            ("voice_wav", voice_s, "bgm_pocket_wav", bgm_out_s),
            ("voice_wav", voice_s, "master_out", master_s),
            ("bgm_pocket_wav", bgm_out_s, "master_out", master_s),
            ("mix_in", mix_s, "master_out", master_s),
        ]
    )

    v_lufs = _as_finite_float(voice_target_lufs, "voice_target_lufs")
    if not (-24.0 <= v_lufs <= -10.0):
        raise ValueError(f"voice_target_lufs out of bounds [-24.0, -10.0]: {v_lufs}")
    p_db = _as_finite_float(pocket_db, "pocket_db")
    if not (-12.0 <= p_db <= 0.0):
        raise ValueError(f"pocket_db out of bounds [-12.0, 0.0]: {p_db}")

    bgm_target = _as_finite_float(house_standards.get("bgm.under_voice_lufs"), "bgm.under_voice_lufs")
    master_target = _as_finite_float(house_standards.get("loudness.integrated_lufs"), "loudness.integrated_lufs")
    true_peak_max = _as_finite_float(house_standards.get("loudness.true_peak_max_dbtp"), "loudness.true_peak_max_dbtp")
    out_sr = _as_int(house_standards.get("qa_thresholds.audio_sample_rate_hz"), "audio_sample_rate_hz")
    aac_br = house_standards.audio_bitrate()
    alimiter_af = compute_alimiter_filter(gain_db, auto_level=False)

    return {
        "voice_isolate_cmd": [
            "python3",
            "shared/scripts/podcast_voice_isolator.py",
            raw_s,
            voice_s,
            "--studio-dereverb",
            "--target-i",
            f"{v_lufs:.1f}",
        ],
        "voice_qa_cmd": [
            "python3",
            "skills/video-qa-gate/scripts/voiceqa.py",
            raw_s,
            voice_s,
            "--check-studio",
        ],
        "bgm_pocket_cmd": [
            "python3",
            "skills/bgm-vocal-pocket-mix/scripts/dynamic_vocal_pocket.py",
            bgm_s,
            bgm_out_s,
            "--voice-ref",
            voice_s,
            "--target-lufs",
            f"{bgm_target:.1f}",
            "--pocket-db",
            f"{p_db:.1f}",
        ],
        "master_filter": alimiter_af,
        "master_cmd": [
            "ffmpeg",
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-i",
            mix_s,
            "-af",
            alimiter_af,
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            aac_br,
            "-ar",
            str(out_sr),
            "-movflags",
            "+faststart",
            master_s,
        ],
        "targets": {
            "master_integrated_lufs": master_target,
            "true_peak_max_dbtp": true_peak_max,
            "alimiter_auto_level": False,
            "crest_db_min": _as_finite_float(house_standards.get("cpu_failover_hd.crest_db_min"), "crest_db_min"),
        },
    }


def plan_chunk_workers(
    total_frames: int,
    *,
    workers: Optional[int] = None,
    warmup_frames: Optional[int] = None,
) -> list[dict[str, int]]:
    """Partition frames across bounded CPU chunk workers with deterministic warmup overlap."""
    n = _as_int(total_frames, "total_frames")
    if n <= 0:
        raise ValueError("total_frames must be positive")
    w = _as_int(house_standards.get("cpu_failover_hd.workers") if workers is None else workers, "workers")
    warm = _as_int(
        house_standards.get("cpu_failover_hd.chunk_warmup_frames") if warmup_frames is None else warmup_frames,
        "warmup_frames",
    )
    if w <= 0 or w > 16:
        raise ValueError("workers must be in [1, 16]")
    if warm < 0:
        raise ValueError("warmup_frames must be >= 0")

    eff_workers = min(w, n)
    base, rem = divmod(n, eff_workers)
    chunks: list[dict[str, int]] = []
    cursor = 0
    for idx in range(eff_workers):
        length = base + (1 if idx < rem else 0)
        emit_start = cursor
        emit_end = cursor + length
        read_start = max(0, emit_start - warm)
        chunks.append(
            {
                "worker_id": idx,
                "read_start": read_start,
                "emit_start": emit_start,
                "emit_end": emit_end,
                "warmup_count": emit_start - read_start,
            }
        )
        cursor = emit_end
    return chunks


def build_srgb_luts(bins: Optional[int] = None) -> tuple[np.ndarray, np.ndarray]:
    """Build deterministic 4096-bin IEC 61966-2-1 sRGB-to-linear and linear-to-sRGB float32 LUTs."""
    n_bins = _as_int(house_standards.get("cpu_failover_hd.lut_bins") if bins is None else bins, "bins")
    if not (256 <= n_bins <= 65536):
        raise ValueError("bins must be in [256, 65536]")
    grid = np.linspace(0.0, 1.0, n_bins, dtype=np.float32)
    srgb_to_lin = np.where(grid <= 0.04045, grid / 12.92, np.power((grid + 0.055) / 1.055, 2.4)).astype(np.float32)
    lin_to_srgb = np.where(
        grid <= 0.0031308, grid * 12.92, 1.055 * np.power(np.maximum(grid, 0.0), 1.0 / 2.4) - 0.055
    ).astype(np.float32)
    return np.clip(srgb_to_lin, 0.0, 1.0), np.clip(lin_to_srgb, 0.0, 1.0)


def _apply_region_weighted_cas(lin: np.ndarray, cas_weight_map: np.ndarray) -> np.ndarray:
    """Apply region-weighted AMD FidelityFX CAS in linear light (0.0 weight leaves pixels exact)."""
    padded = np.pad(lin, ((1, 1), (1, 1), (0, 0)), mode="edge")
    up = padded[:-2, 1:-1, :]
    down = padded[2:, 1:-1, :]
    left = padded[1:-1, :-2, :]
    right = padded[1:-1, 2:, :]
    mn = np.minimum(lin, np.minimum(np.minimum(up, down), np.minimum(left, right)))
    mx = np.maximum(lin, np.maximum(np.maximum(up, down), np.maximum(left, right)))
    amp = np.sqrt(np.clip(np.minimum(mn, 1.0 - mx) / np.maximum(mx, 1e-5), 0.0, 1.0))
    w_map = np.clip(cas_weight_map.astype(np.float32), 0.0, 1.0)[:, :, None]
    w_k = np.where(w_map > 0.0, -amp * (w_map * 0.20), 0.0)
    sharpened = (lin + w_k * (up + down + left + right)) / (1.0 + 4.0 * w_k)
    return np.where(w_map > 0.0, np.clip(sharpened, 0.0, 1.0), lin)


def apply_formula_v93_frame_math(
    bgr_u8: np.ndarray,
    alpha_f32: np.ndarray,
    *,
    prev_alpha_f32: Optional[np.ndarray] = None,
    face_box: Optional[tuple[int, int, int, int]] = None,
    raw_face_lin: Optional[float] = None,
    cfg: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Apply Formula v9.3 4-zone linear-light restoration, eyeglass guard, rim yellow despill & CAS."""
    if not isinstance(bgr_u8, np.ndarray) or bgr_u8.ndim != 3 or bgr_u8.shape[2] != 3:
        raise ValueError("bgr_u8 must be an (H, W, 3) ndarray")
    if bgr_u8.dtype == np.bool_:
        raise ValueError("bgr_u8 must be numeric, not bool")
    h, w = bgr_u8.shape[:2]
    if h <= 0 or w <= 0:
        raise ValueError("bgr_u8 must have positive width and height")
    if not np.all(np.isfinite(bgr_u8)):
        raise ValueError("bgr_u8 must contain only finite values")
    if not isinstance(alpha_f32, np.ndarray) or alpha_f32.shape != (h, w):
        raise ValueError("alpha_f32 must be an (H, W) ndarray matching bgr_u8")
    if alpha_f32.dtype == np.bool_ or not np.all(np.isfinite(alpha_f32)):
        raise ValueError("alpha_f32 must contain only finite numeric values")

    hc = dict(house_standards.get("cpu_failover_hd")) if cfg is None else dict(cfg)
    a_mot = _as_finite_float(hc["ema_alpha_motion"], "ema_alpha_motion")
    a_hold = _as_finite_float(hc["ema_alpha_hold"], "ema_alpha_hold")
    thr = _as_finite_float(hc["ema_diff_threshold"], "ema_diff_threshold")
    if not (0.0 <= a_mot <= 1.0 and 0.0 <= a_hold <= 1.0 and 0.0 <= thr <= 1.0):
        raise ValueError("ema_alpha_motion, ema_alpha_hold, and ema_diff_threshold must be in [0.0, 1.0]")

    wb_raw = hc["wb_gains_bgr"]
    if not isinstance(wb_raw, (list, tuple)) or len(wb_raw) != 3:
        raise ValueError("wb_gains_bgr must be a 3-element BGR gain sequence")
    wb_vals = [_as_finite_float(x, f"wb_gains_bgr[{i}]") for i, x in enumerate(wb_raw)]
    if any(v <= 0.0 for v in wb_vals):
        raise ValueError("wb_gains_bgr gains must be strictly positive")
    wb = np.array(wb_vals, dtype=np.float32)

    knee = _as_finite_float(hc["glare_knee_lin"], "glare_knee_lin")
    if not (0.0 < knee < 1.0):
        raise ValueError("glare_knee_lin must be strictly in (0.0, 1.0)")

    cas = hc["cas_strengths"]
    if not isinstance(cas, Mapping):
        raise ValueError("cas_strengths must be a mapping")
    s_detail = _as_finite_float(cas["detail"], "cas.detail")
    s_torso = _as_finite_float(cas["torso"], "cas.torso")
    s_skin = _as_finite_float(cas["skin"], "cas.skin")
    if not (0.0 <= s_detail <= 1.0 and 0.0 <= s_torso <= 1.0 and 0.0 <= s_skin <= 1.0):
        raise ValueError("cas_strengths values must be in [0.0, 1.0]")

    s2l, l2s = build_srgb_luts(_as_int(hc["lut_bins"], "lut_bins"))
    lut_max = float(len(s2l) - 1)

    alpha = np.clip(alpha_f32.astype(np.float32), 0.0, 1.0)
    bgr_norm = np.clip(bgr_u8.astype(np.float32) / 255.0, 0.0, 1.0)
    guide_luma = 0.0722 * bgr_norm[:, :, 0] + 0.7152 * bgr_norm[:, :, 1] + 0.2126 * bgr_norm[:, :, 2]

    # 1. Dark-eyeglass-temple guard inside eye-bridge ROI
    if face_box is not None:
        fx, fy, fw, fh = (_as_int(v, "face_box") for v in face_box)
        ey0 = max(0, fy + int(round(fh * 0.20)))
        ey1 = min(h, fy + int(round(fh * 0.52)))
        ex0 = max(0, fx - int(round(fw * 0.12)))
        ex1 = min(w, fx + fw + int(round(fw * 0.12)))
        if ey1 > ey0 and ex1 > ex0:
            roi_g = guide_luma[ey0:ey1, ex0:ex1]
            roi_a = alpha[ey0:ey1, ex0:ex1]
            temple = (roi_g < 0.46) & (roi_a > 0.08)
            alpha[ey0:ey1, ex0:ex1] = np.where(temple, np.maximum(roi_a, 0.92), roi_a)

    # 2. Adaptive temporal EMA (motion vs hold)
    if prev_alpha_f32 is not None:
        if not isinstance(prev_alpha_f32, np.ndarray) or prev_alpha_f32.shape != (h, w):
            raise ValueError("prev_alpha_f32 must be an (H, W) ndarray matching bgr_u8")
        if prev_alpha_f32.dtype == np.bool_ or not np.all(np.isfinite(prev_alpha_f32)):
            raise ValueError("prev_alpha_f32 must contain only finite numeric values")
        prev_a = np.clip(prev_alpha_f32.astype(np.float32), 0.0, 1.0)
        diff = np.abs(alpha - prev_a)
        ema_w = np.where(diff > thr, a_mot, a_hold).astype(np.float32)
        alpha = np.clip(ema_w * alpha + (1.0 - ema_w) * prev_a, 0.0, 1.0)

    # 3. Convert to linear light via 4096-bin LUT
    idx = np.clip(np.rint(bgr_norm * lut_max).astype(np.int32), 0, int(lut_max))
    lin = s2l[idx]  # (H, W, 3) BGR linear

    # 4. Linear-light rim yellow despill on semi-transparent edge band (0.02 < alpha < 0.90)
    edge_band = (alpha > 0.02) & (alpha < 0.90)
    b_ch, g_ch, r_ch = lin[:, :, 0], lin[:, :, 1], lin[:, :, 2]
    yellow_excess = np.maximum(0.0, 0.5 * (r_ch + g_ch) - b_ch - 0.008)
    edge_mask = edge_band.astype(np.float32)
    r_ch = np.maximum(0.0, r_ch - 0.44 * yellow_excess * edge_mask)
    g_ch = np.maximum(0.0, g_ch - 0.32 * yellow_excess * edge_mask)
    lin = np.stack([b_ch, g_ch, r_ch], axis=-1)

    # 5. EMA Neutral Daylight WB + exposure lock
    target_face_lin = _as_finite_float(hc["target_face_lin"], "target_face_lin")
    if raw_face_lin is not None:
        face_l = _as_finite_float(raw_face_lin, "raw_face_lin")
    else:
        fg_luma_lin = 0.0722 * lin[:, :, 0] + 0.7152 * lin[:, :, 1] + 0.2126 * lin[:, :, 2]
        fg_pixels = fg_luma_lin[alpha > 0.88]
        face_l = float(np.mean(fg_pixels)) if fg_pixels.size else target_face_lin
    face_l = max(1e-4, face_l)
    exp_gain = float(np.clip(target_face_lin / face_l, 1.15, 1.75))
    lin = lin * (wb[None, None, :] * exp_gain)

    # 6. A0 shadow delight gated by black_anchor + tanh eyeglass glare knee
    luma_lin = 0.0722 * lin[:, :, 0] + 0.7152 * lin[:, :, 1] + 0.2126 * lin[:, :, 2]
    black_anchor = np.clip((luma_lin - 0.012) / 0.042, 0.20, 1.0)
    shadow_lift = 1.0 + 0.08 * black_anchor * np.clip(1.0 - luma_lin / 0.25, 0.0, 1.0)
    lin = lin * shadow_lift[:, :, None]

    over = np.maximum(0.0, lin - knee)
    lin = np.where(lin > knee, knee + (1.0 - knee) * np.tanh(over / max(1e-4, 1.0 - knee)), lin)
    lin = np.clip(lin, 0.0, 1.0)

    # 7. Region-weighted AMD FidelityFX CAS strictly LAST (0.0 background)
    cas_map = np.zeros((h, w), dtype=np.float32)
    fg_mask = alpha > 0.02
    cas_map[fg_mask] = s_torso
    if face_box is not None:
        fx, fy, fw, fh = (_as_int(v, "face_box") for v in face_box)
        fy0, fy1 = max(0, fy), min(h, fy + max(0, fh))
        fx0, fx1 = max(0, fx), min(w, fx + max(0, fw))
        if fy1 > fy0 and fx1 > fx0:
            skin_roi = np.zeros((h, w), dtype=bool)
            skin_roi[fy0:fy1, fx0:fx1] = True
            cas_map[skin_roi & fg_mask] = s_skin
            # Eyes + lower-face detail band inside face_box gets s_detail
            dy0 = max(0, fy + int(round(fh * 0.20)))
            dy1 = min(h, fy + int(round(fh * 0.52)))
            detail_roi = np.zeros((h, w), dtype=bool)
            if dy1 > dy0:
                detail_roi[dy0:dy1, fx0:fx1] = True
            cas_map[detail_roi & fg_mask] = s_detail
    lin = _apply_region_weighted_cas(lin, cas_map)

    lin_idx = np.clip(np.rint(lin * lut_max).astype(np.int32), 0, int(lut_max))
    srgb = l2s[lin_idx]
    out_u8 = np.clip(np.rint(srgb * 255.0), 0.0, 255.0).astype(np.uint8)

    # Diagnostics: BT.709 Y on foreground & rim yellow delta
    y_plane = 0.0722 * out_u8[:, :, 0] + 0.7152 * out_u8[:, :, 1] + 0.2126 * out_u8[:, :, 2]
    fg_y = y_plane[alpha > 0.88]
    face_y_mean = float(np.mean(fg_y)) if fg_y.size else 0.0
    rim_vals = (
        0.5 * (out_u8[:, :, 2].astype(np.float32) + out_u8[:, :, 1].astype(np.float32))
        - out_u8[:, :, 0].astype(np.float32)
    )[edge_band]
    rim_yellow_mean = float(np.mean(rim_vals)) if rim_vals.size else 0.0

    return {
        "bgr_u8": out_u8,
        "alpha_f32": alpha,
        "exp_gain": round(exp_gain, 4),
        "face_y_mean": round(face_y_mean, 3),
        "rim_yellow_mean": round(rim_yellow_mean, 3),
        "cas_weights": {"detail": s_detail, "torso": s_torso, "skin": s_skin, "bg": 0.0},
    }


def cleanup_raw_after_preclean(
    raw_path: str | Path,
    preclean_path: str | Path,
    *,
    enabled: bool = False,
    allowed_root: Optional[str | Path] = None,
) -> dict[str, Any]:
    """Unlink raw take ONLY when enabled, preclean is verified non-empty regular file, and raw is safe."""
    if not isinstance(enabled, bool):
        raise ValueError("enabled must be a bool")
    if not enabled:
        return {"deleted": False, "reason": "disabled"}
    raw_p = Path(raw_path)
    pre_p = Path(preclean_path)
    if raw_p.is_symlink():
        raise ValueError(f"Refusing to unlink symlink raw_path: {raw_p}")
    if pre_p.is_symlink():
        raise ValueError(f"Refusing symlink preclean_path: {pre_p}")
    raw_res = raw_p.resolve()
    pre_res = pre_p.resolve()
    if raw_res == pre_res:
        raise ValueError("raw_path and preclean_path must differ")
    if allowed_root is not None:
        root_res = Path(allowed_root).resolve()
        try:
            raw_res.relative_to(root_res)
        except ValueError as exc:
            raise ValueError(f"raw_path escapes allowed_root: {raw_p}") from exc
        try:
            pre_res.relative_to(root_res)
        except ValueError as exc:
            raise ValueError(f"preclean_path escapes allowed_root: {pre_p}") from exc
    pre_st = _verify_regular_file(pre_p, "preclean_path", require_nonempty=True)
    raw_st = _verify_regular_file(raw_p, "raw_path", require_nonempty=False)
    if (raw_st.st_dev, raw_st.st_ino) == (pre_st.st_dev, pre_st.st_ino):
        raise ValueError("raw_path and preclean_path refer to the same inode/hardlink")

    dir_flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        dir_flags |= os.O_DIRECTORY
    if hasattr(os, "O_NOFOLLOW"):
        dir_flags |= os.O_NOFOLLOW
    dir_fd = os.open(os.fspath(raw_res.parent), dir_flags)
    try:
        cur_st = os.lstat(raw_res.name, dir_fd=dir_fd)
        if not stat.S_ISREG(cur_st.st_mode) or (cur_st.st_dev, cur_st.st_ino) != (raw_st.st_dev, raw_st.st_ino):
            raise ValueError(f"raw_path changed before unlink: {raw_p}")
        os.unlink(raw_res.name, dir_fd=dir_fd)
    finally:
        os.close(dir_fd)
    return {"deleted": True, "reason": "verified_preclean_unlink", "unlinked": str(raw_res)}


def build_dual_delivery_commands(
    master_in: str | Path,
    studio_master_out: str | Path,
    rpc_out: str | Path,
    *,
    studio_crf: int = 17,
    rpc_crf: int = 23,
) -> dict[str, Any]:
    """Build Stage 5/6 Dual Studio Master (CRF 17 BT.709) and Drive-RPC companion (-c:a copy)."""
    in_s = _validate_path_arg(master_in, "master_in")
    st_s = _validate_path_arg(studio_master_out, "studio_master_out")
    rpc_s = _validate_path_arg(rpc_out, "rpc_out")
    _require_distinct_paths(
        [
            ("master_in", in_s, "studio_master_out", st_s),
            ("master_in", in_s, "rpc_out", rpc_s),
            ("studio_master_out", st_s, "rpc_out", rpc_s),
        ]
    )
    s_crf = _as_int(studio_crf, "studio_crf")
    r_crf = _as_int(rpc_crf, "rpc_crf")
    if not (10 <= s_crf <= 28) or not (16 <= r_crf <= 32):
        raise ValueError("CRF values out of safe delivery bounds")
    rpc_max_bytes = _as_int(house_standards.get("delivery.drive_rpc_max_bytes"), "drive_rpc_max_bytes")
    rpc_target_mb = _as_finite_float(house_standards.get("delivery.drive_rpc_target_mb"), "drive_rpc_target_mb")
    rpc_audio = str(house_standards.get("delivery.drive_rpc_audio_mode"))
    if rpc_audio != "copy":
        raise ValueError(f"delivery.drive_rpc_audio_mode must be 'copy', got {rpc_audio!r}")
    bt709_flags = [
        "-profile:v", "high",
        "-pix_fmt", "yuv420p",
        "-color_range", "tv",
        "-colorspace", "bt709",
        "-color_primaries", "bt709",
        "-color_trc", "bt709",
        "-movflags", "+faststart",
    ]
    return {
        "studio_master_cmd": [
            "ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", in_s,
            "-c:v", "libx264", "-preset", "slow", "-crf", str(s_crf),
            *bt709_flags,
            "-c:a", "copy",
            st_s,
        ],
        "drive_rpc_cmd": [
            "ffmpeg", "-hide_banner", "-v", "error", "-y", "-i", in_s,
            "-c:v", "libx264", "-preset", "medium", "-crf", str(r_crf),
            "-maxrate", "1.1M", "-bufsize", "2.2M",
            *bt709_flags,
            "-c:a", rpc_audio,
            rpc_s,
        ],
        "drive_rpc_max_bytes": rpc_max_bytes,
        "drive_rpc_target_mb": rpc_target_mb,
        "drive_rpc_audio_mode": rpc_audio,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Formula v9.3 Unified Cloud-CPU Producer planner")
    ap.add_argument("--alimiter-filter", type=float, default=None, help="Print level=0 alimiter filter for gain_db")
    ap.add_argument("--plan-chunks", type=int, default=None, help="Print 2-worker warmup chunk plan for N frames")
    ap.add_argument("--json", action="store_true", help="Emit JSON output")
    args = ap.parse_args(argv)
    if args.alimiter_filter is not None:
        out = {"alimiter_filter": compute_alimiter_filter(args.alimiter_filter, auto_level=False)}
    elif args.plan_chunks is not None:
        out = {"chunks": plan_chunk_workers(args.plan_chunks)}
    else:
        hc = house_standards.get("cpu_failover_hd")
        out = {
            "formula": "v9.3",
            "alimiter_auto_level": bool(house_standards.get("loudness.alimiter_auto_level")),
            "workers": int(hc["workers"]),
            "lut_bins": int(hc["lut_bins"]),
            "drive_rpc_max_bytes": int(house_standards.get("delivery.drive_rpc_max_bytes")),
        }
    print(json.dumps(out, indent=2) if args.json else json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
