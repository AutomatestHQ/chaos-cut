#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Edge-band temporal + fast guided boundary smoothing for presenter mattes.

Designed to run after a 5 s clip flicker gate (matte_stage_gate.py / matte_flicker.py)
before full-episode matting to cut edge_flicker_mean, edge_flicker_p95, and flash_frames
without loosening any qa_thresholds.matte_flicker.* threshold.

Only pixels inside the dilated alpha transition band (outside the eroded opaque core)
are modified; opaque interior alpha and matte dimensions stay untouched.
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterable, Iterator

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "../../matte-temporal-smoothing/scripts"))


def _box_mean(x: np.ndarray, k: int) -> np.ndarray:
    if k <= 1:
        return np.asarray(x, dtype=np.float32)
    try:
        import cv2

        return cv2.boxFilter(
            np.asarray(x, dtype=np.float32),
            ddepth=-1,
            ksize=(k, k),
            normalize=True,
            borderType=cv2.BORDER_REPLICATE,
        )
    except ImportError:
        r = k // 2
        p = np.pad(np.asarray(x, dtype=np.float64), r, mode="edge")
        c = p.cumsum(0, dtype=np.float64).cumsum(1, dtype=np.float64)
        c = np.pad(c, ((1, 0), (1, 0)))
        s = c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]
        return (s / float(k * k)).astype(np.float32)


def _dilate(mask: np.ndarray, r: int) -> np.ndarray:
    if r <= 0:
        return mask.copy()
    try:
        import cv2

        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        return cv2.dilate(mask.astype(np.uint8), k) > 0
    except ImportError:
        out = mask.copy()
        for _ in range(r):
            nxt = out.copy()
            nxt[1:] |= out[:-1]
            nxt[:-1] |= out[1:]
            nxt[:, 1:] |= out[:, :-1]
            nxt[:, :-1] |= out[:, 1:]
            out = nxt
        return out


def _erode(mask: np.ndarray, r: int) -> np.ndarray:
    if r <= 0:
        return mask.copy()
    return ~_dilate(~mask, r)


def _static_luma_mask(y: np.ndarray, py: np.ndarray, motion_thr: float, motion_box: int) -> np.ndarray:
    d = np.abs(y - py)
    moving = _dilate(_box_mean(d, 3) > 2.0 * motion_thr, motion_box // 2)
    return (_box_mean(d, motion_box) < motion_thr) & ~moving


def _guided_filter(guide: np.ndarray, src: np.ndarray, r: int, eps: float) -> np.ndarray:
    k = max(3, 2 * int(r) + 1)
    mean_g = _box_mean(guide, k)
    mean_p = _box_mean(src, k)
    cov_gp = _box_mean(guide * src, k) - mean_g * mean_p
    var_g = _box_mean(guide * guide, k) - mean_g * mean_g
    a = cov_gp / np.maximum(var_g + eps, 1e-6)
    b = mean_p - a * mean_g
    return np.clip(_box_mean(a, k) * guide + _box_mean(b, k), 0.0, 1.0)


def _process_triplet(
    a_prev: np.ndarray,
    a_curr: np.ndarray,
    a_next: np.ndarray,
    ema_state: np.ndarray,
    y_prev: np.ndarray | None,
    y_curr: np.ndarray | None,
    *,
    band_px: int,
    core_erode_px: int,
    ema_edge: float,
    guided_r: int,
    guided_eps: float,
    guided_mix: float,
    motion_thr: float,
    motion_box: int,
) -> tuple[np.ndarray, np.ndarray]:
    med3 = np.median(np.stack((a_prev, a_curr, a_next), axis=0), axis=0).astype(np.float32)
    trans = (
        ((a_curr > 0.02) & (a_curr < 0.98))
        | ((a_prev > 0.02) & (a_prev < 0.98))
        | ((a_next > 0.02) & (a_next < 0.98))
        | (np.abs(a_curr - med3) > 0.20)
    )
    band = _dilate(trans, band_px)
    core_protect = _erode(med3 >= 0.98, core_erode_px) & (a_curr >= 0.98)
    if y_prev is not None and y_curr is not None:
        static = _static_luma_mask(y_curr, y_prev, motion_thr, motion_box)
    else:
        static = np.ones_like(band, dtype=bool)
    update_mask = band & (~core_protect) & static

    # 3-frame median suppresses single-frame edge flashes/pops without smearing steady ramps.
    cand = np.where(np.abs(a_curr - med3) > 0.20, med3, a_curr)
    ema = ema_edge * ema_state + (1.0 - ema_edge) * cand
    if guided_r > 0 and guided_mix > 0.0:
        guide = (y_curr / 255.0).astype(np.float32) if y_curr is not None else ema
        gf = _guided_filter(guide, ema, guided_r, guided_eps)
        smoothed = (1.0 - guided_mix) * ema + guided_mix * gf
    else:
        smoothed = ema

    out = np.where(update_mask, np.clip(smoothed, 0.0, 1.0), a_curr).astype(np.float32)
    # Reset EMA memory on moving or un-updated pixels to prevent ghosting.
    next_state = np.where(update_mask, ema, a_curr).astype(np.float32)
    return out, next_state


def smooth_edge_band_stream(
    alphas: Iterable[np.ndarray],
    lumas: Iterable[np.ndarray] | None = None,
    *,
    band_px: int = 4,
    core_erode_px: int = 3,
    ema_edge: float = 0.75,
    guided_r: int = 2,
    guided_eps: float = 0.002,
    guided_mix: float = 0.35,
    motion_thr: float = 6.0,
    motion_box: int = 9,
) -> Iterator[np.ndarray]:
    """Stream uint8 alpha frames (0..255) through edge-band median + motion-gated EMA + guided filter."""
    if not (0.0 <= ema_edge < 1.0):
        raise ValueError(f"ema_edge must be in [0, 1), got {ema_edge}")
    if not (0.0 <= guided_mix <= 1.0):
        raise ValueError(f"guided_mix must be in [0, 1], got {guided_mix}")

    luma_iter = iter(lumas) if lumas is not None else None
    a_buf: collections.deque[np.ndarray] = collections.deque(maxlen=3)
    y_buf: collections.deque[np.ndarray | None] = collections.deque(maxlen=3)
    ema_state: np.ndarray | None = None
    shape_ref: tuple[int, int] | None = None

    def _to_u8(arr: np.ndarray) -> np.ndarray:
        return np.clip(arr * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)

    def _scale_px(base: int, width: int) -> int:
        return max(1, int(round(base * (width / 540.0)))) if base > 0 else 0

    for raw_a in alphas:
        a = np.asarray(raw_a, dtype=np.float32)
        if raw_a.dtype == np.uint8 or a.max(initial=0.0) > 1.0:
            a = a * (1.0 / 255.0)
        if shape_ref is None:
            shape_ref = a.shape
        elif a.shape != shape_ref:
            raise ValueError(f"alpha frame shape mismatch: expected {shape_ref}, got {a.shape}")
        y: np.ndarray | None = None
        if luma_iter is not None:
            raw_y = next(luma_iter, None)
            if raw_y is None:
                raise ValueError("source luma stream ended before alpha stream")
            y = np.asarray(raw_y, dtype=np.float32)
            if y.shape != shape_ref:
                raise ValueError(f"luma frame shape mismatch: expected {shape_ref}, got {y.shape}")
        a_buf.append(a)
        y_buf.append(y)
        if len(a_buf) == 2:
            # Emit frame 0 cleanly while initializing EMA memory.
            ema_state = a_buf[0].copy()
            yield _to_u8(a_buf[0])
        elif len(a_buf) == 3:
            assert ema_state is not None
            _, w = a_buf[1].shape
            out, ema_state = _process_triplet(
                a_buf[0],
                a_buf[1],
                a_buf[2],
                ema_state,
                y_buf[0],
                y_buf[1],
                band_px=_scale_px(band_px, w),
                core_erode_px=_scale_px(core_erode_px, w),
                ema_edge=ema_edge,
                guided_r=_scale_px(guided_r, w) if guided_r > 0 else 0,
                guided_eps=guided_eps,
                guided_mix=guided_mix,
                motion_thr=motion_thr,
                motion_box=max(3, motion_box | 1),
            )
            yield _to_u8(out)

    if len(a_buf) == 1:
        yield _to_u8(a_buf[0])
    elif len(a_buf) == 2:
        yield _to_u8(a_buf[1])
    elif len(a_buf) == 3:
        assert ema_state is not None
        _, w = a_buf[2].shape
        out_last, _ = _process_triplet(
            a_buf[1],
            a_buf[2],
            a_buf[2],
            ema_state,
            y_buf[1],
            y_buf[2],
            band_px=_scale_px(band_px, w),
            core_erode_px=_scale_px(core_erode_px, w),
            ema_edge=ema_edge,
            guided_r=_scale_px(guided_r, w) if guided_r > 0 else 0,
            guided_eps=guided_eps,
            guided_mix=guided_mix,
            motion_thr=motion_thr,
            motion_box=max(3, motion_box | 1),
        )
        yield _to_u8(out_last)


def cleanup_matte_edges(
    alphas: np.ndarray | Iterable[np.ndarray],
    lumas: np.ndarray | Iterable[np.ndarray] | None = None,
    **kwargs,
) -> np.ndarray:
    """Batch convenience wrapper returning a (T, H, W) uint8 array."""
    frames = list(smooth_edge_band_stream(alphas, lumas, **kwargs))
    if not frames:
        raise ValueError("no alpha frames supplied")
    return np.stack(frames, axis=0)


def _count_frames(path: Path) -> int:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(path)],
        capture_output=True, text=True, check=True, timeout=180,
    )
    return int((proc.stdout.strip().split(",")[0]) or 0)


def _open_gray_reader(path: Path, w: int, h: int, threads: int) -> subprocess.Popen:
    cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-filter_threads", "1", "-threads", str(threads),
        "-sws_dither", "none", "-i", str(path),
        "-vf", f"scale={w}:{h}:flags=lanczos:sws_dither=none", "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    if shutil.which("nice"):
        cmd = ["nice", "-n", "10", *cmd]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE)


def _iter_raw_gray(proc: subprocess.Popen, w: int, h: int) -> Iterator[np.ndarray]:
    nbytes = w * h
    assert proc.stdout is not None
    while True:
        buf = proc.stdout.read(nbytes)
        if len(buf) < nbytes:
            break
        yield np.frombuffer(buf, dtype=np.uint8).reshape(h, w)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Edge-band temporal + guided flicker cleanup for presenter mattes.")
    ap.add_argument("alpha", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--source", type=Path, default=None, help="Optional source video for motion-gated EMA + guided filter")
    ap.add_argument("--band-px", type=int, default=4)
    ap.add_argument("--core-erode-px", type=int, default=3)
    ap.add_argument("--ema", type=float, default=0.75)
    ap.add_argument("--guided-r", type=int, default=2)
    ap.add_argument("--guided-eps", type=float, default=0.002)
    ap.add_argument("--guided-mix", type=float, default=0.35)
    ap.add_argument("--motion-thr", type=float, default=6.0)
    ap.add_argument("--fps", default="30")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if not a.alpha.is_file():
        print(f"matte_edge_cleanup: alpha not found: {a.alpha}", file=sys.stderr)
        return 2
    if a.source is not None and not a.source.is_file():
        print(f"matte_edge_cleanup: source not found: {a.source}", file=sys.stderr)
        return 2

    from _vio import probe_wh

    w, h = probe_wh(str(a.alpha))
    expected = _count_frames(a.alpha)
    if a.source is not None:
        src_frames = _count_frames(a.source)
        if src_frames != expected:
            print(f"matte_edge_cleanup: frame count mismatch: alpha={expected}, source={src_frames}", file=sys.stderr)
            return 2

    a.out.parent.mkdir(parents=True, exist_ok=True)
    # Concurrent thread budget across readers + writer (incl. filter_threads) stays <= 7.
    rd_a = _open_gray_reader(a.alpha, w, h, threads=1)
    rd_s = _open_gray_reader(a.source, w, h, threads=1) if a.source is not None else None
    wr_cmd = [
        "ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "3",
        "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", a.fps,
        "-i", "-", "-c:v", "ffv1", "-level", "3", str(a.out),
    ]
    if shutil.which("nice"):
        wr_cmd = ["nice", "-n", "10", *wr_cmd]
    wr = subprocess.Popen(wr_cmd, stdin=subprocess.PIPE)
    n = 0
    rd_a_rc = 0
    rd_s_rc = 0
    try:
        assert wr.stdin is not None
        luma_gen = _iter_raw_gray(rd_s, w, h) if rd_s is not None else None
        for out_u8 in smooth_edge_band_stream(
            _iter_raw_gray(rd_a, w, h),
            luma_gen,
            band_px=a.band_px,
            core_erode_px=a.core_erode_px,
            ema_edge=a.ema,
            guided_r=a.guided_r,
            guided_eps=a.guided_eps,
            guided_mix=a.guided_mix,
            motion_thr=a.motion_thr,
        ):
            wr.stdin.write(out_u8.tobytes())
            n += 1
        wr.stdin.close()
    except BrokenPipeError:
        pass
    finally:
        if rd_a.stdout is not None:
            rd_a.stdout.close()
        rd_a_rc = rd_a.wait()
        if rd_s is not None:
            if rd_s.stdout is not None:
                rd_s.stdout.close()
            rd_s_rc = rd_s.wait()
    wr_rc = wr.wait()
    if rd_a_rc != 0 or rd_s_rc != 0 or wr_rc != 0 or n != expected or n == 0:
        print(
            f"matte_edge_cleanup: FAILED (rd_a={rd_a_rc}, rd_s={rd_s_rc}, wr={wr_rc}, wrote={n}/{expected})",
            file=sys.stderr,
        )
        return 2

    payload = {
        "ok": True,
        "frames": n,
        "width": w,
        "height": h,
        "out": str(a.out),
        "ema": a.ema,
        "band_px": a.band_px,
        "core_erode_px": a.core_erode_px,
        "guided_r": a.guided_r,
        "guided_mix": a.guided_mix,
    }
    print(json.dumps(payload) if a.json else f"matte_edge_cleanup: {n} frames -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
