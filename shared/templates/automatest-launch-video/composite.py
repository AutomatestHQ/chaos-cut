#!/usr/bin/env python3
"""Composite a shot: Motion Canvas back pass + frame-exact inserts + presenter track + front pass.
Usage: composite.py --back DIR --front DIR --layout layout.json --avatar avatar_rgba.mkv --avatar-t0 SEC --out video.mp4
       [--inserts-dir DIR]  (base dir for relative insert src paths; defaults to $INSERTS_DIR)
       [--work-dir DIR]     (dir for conformed insert clips; defaults to layout.json's folder, never system temp)
       [--keep 0,60,120]    (optionally keep composited PNGs next to --out for QA)
       --graphics-only      (skip the presenter: graphics-only QA pass; inserts still paste and move,
                             while stage drift stays frozen in the gfx pass)
The presenter is only ever placed by layout.json (DirectorLayout); no other code moves it.
"""
import argparse
import contextlib
import glob
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
from PIL import Image

_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / 'scripts'
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import house_standards  # noqa: E402


def _load_conform_insert():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'conform_insert.py')
    spec = importlib.util.spec_from_file_location('_conform_insert', path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.conform_insert


conform_insert = _load_conform_insert()

STAGE_W = 1920
STAGE_H = 1080
PUSH_END_SCALE = 1.04


def _read_exact(stream, nbytes: int) -> bytes:
    chunks = []
    rem = nbytes
    while rem > 0:
        chunk = stream.read(rem)
        if not chunk:
            break
        chunks.append(chunk)
        rem -= len(chunk)
    return b''.join(chunks)


def _rounded_rect_mask(w: int, h: int, radius: float) -> np.ndarray | None:
    """Analytical anti-aliased rounded-rectangle alpha mask in [0, 1] of shape (h, w, 1)."""
    if radius <= 0:
        return None
    r = min(float(radius), w / 2.0, h / 2.0)
    xs = np.arange(w, dtype=np.float32) + 0.5
    ys = np.arange(h, dtype=np.float32) + 0.5
    dx = np.maximum(np.maximum(r - xs, xs - (w - r)), 0.0)
    dy = np.maximum(np.maximum(r - ys, ys - (h - r)), 0.0)
    dist = np.hypot(dy[:, None], dx[None, :])
    alpha = np.clip(0.5 - (dist - r), 0.0, 1.0)
    return alpha[..., None]


def _apply_push(frame_rgb: np.ndarray, k: int, n_frames: int) -> np.ndarray:
    """Scale RGB frame linearly from 1.00 to 1.04 about its rect centre."""
    if n_frames <= 1 or k <= 0:
        return frame_rgb
    progress = min(max(k / (n_frames - 1), 0.0), 1.0)
    scale = 1.0 + (PUSH_END_SCALE - 1.0) * progress
    if scale <= 1.0 + 1e-9:
        return frame_rgb
    h, w = frame_rgb.shape[:2]
    inv = 1.0 / scale
    tx = (w * 0.5) * (1.0 - inv)
    ty = (h * 0.5) * (1.0 - inv)
    im = Image.fromarray(frame_rgb, mode='RGB')
    pushed = im.transform(
        (w, h),
        Image.Transform.AFFINE,
        (inv, 0.0, tx, 0.0, inv, ty),
        resample=Image.Resampling.BILINEAR,
    )
    return np.asarray(pushed, dtype=np.uint8)


def _over_rgba(dst: np.ndarray, rgba: np.ndarray, x0: int, y0: int) -> None:
    """Alpha-composite RGB or RGBA uint8/float32 array onto float32 RGB canvas `dst`."""
    h, w = rgba.shape[:2]
    X0, Y0 = max(x0, 0), max(y0, 0)
    X1, Y1 = min(x0 + w, STAGE_W), min(y0 + h, STAGE_H)
    if X1 <= X0 or Y1 <= Y0:
        return
    sub = rgba[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0]
    if sub.shape[2] == 3:
        dst[Y0:Y1, X0:X1] = sub.astype(np.float32)
        return
    if not np.any(sub[..., 3]):
        return
    src = sub.astype(np.float32)
    al = src[..., 3:4] / 255.0
    dst[Y0:Y1, X0:X1] = src[..., :3] * al + dst[Y0:Y1, X0:X1] * (1.0 - al)


def _paste_insert(dst: np.ndarray, rgb: np.ndarray, x: int, y: int, mask: np.ndarray | None) -> None:
    h, w = rgb.shape[:2]
    src = rgb.astype(np.float32)
    if mask is None:
        dst[y:y + h, x:x + w] = src
    else:
        dst[y:y + h, x:x + w] = src * mask + dst[y:y + h, x:x + w] * (1.0 - mask)


def _resolve_insert_src(raw_src: str, inserts_dir: str, layout_dir: str) -> str:
    if os.path.isabs(raw_src):
        cand = raw_src
    elif inserts_dir:
        cand = os.path.join(inserts_dir, raw_src)
    else:
        cand = os.path.join(layout_dir, raw_src)
    if not os.path.isfile(cand):
        raise SystemExit(
            f'insert source not found: {raw_src!r} (resolved {cand!r}; pass --inserts-dir or set INSERTS_DIR)'
        )
    return cand


def _prepare_inserts(layout: dict, fps: int, n_total: int, inserts_dir: str, work_dir: str, layout_dir: str) -> list[dict]:
    raw_inserts = layout.get('inserts') or []
    if not raw_inserts:
        return []
    out_dir = os.path.join(work_dir, 'inserts')
    os.makedirs(out_dir, exist_ok=True)
    prepared = []
    for idx, ins in enumerate(sorted(raw_inserts, key=lambda d: (int(d['start_frame']), int(d['end_frame'])))):
        iid = str(ins.get('id', f'insert_{idx}'))
        sf = int(ins['start_frame'])
        ef = int(ins['end_frame'])
        if sf < 0 or ef > n_total or ef <= sf:
            raise SystemExit(f'insert {iid!r}: frame window [{sf}, {ef}) invalid for {n_total} frames')
        if prepared and sf < prepared[-1]['end_frame']:
            raise SystemExit(f'insert {iid!r} overlaps {prepared[-1]["id"]!r}')
        rx, ry, rw, rh = [int(round(v)) for v in ins['rect']]
        if rw <= 0 or rh <= 0 or rx < 0 or ry < 0 or rx + rw > STAGE_W or ry + rh > STAGE_H:
            raise SystemExit(f'insert {iid!r}: rect {[rx, ry, rw, rh]} outside {STAGE_W}x{STAGE_H}')

        src_path = _resolve_insert_src(str(ins['src']), inserts_dir, layout_dir)
        safe_id = re.sub(r'[^A-Za-z0-9._-]+', '_', iid)
        conformed_path = os.path.join(out_dir, f'{idx:02d}_{safe_id}.mkv')
        conform_insert(
            src=src_path,
            out=conformed_path,
            kind=str(ins['kind']),
            width=rw,
            height=rh,
            fps=fps,
            frames=ef - sf,
            src_in=float(ins.get('src_in', 0.0)),
            rate=float(ins.get('rate', 1.0)),
        )
        radius = float(ins.get('radius', 0.0))
        prepared.append({
            'id': iid,
            'kind': str(ins['kind']),
            'start_frame': sf,
            'end_frame': ef,
            'n_frames': ef - sf,
            'rect': (rx, ry, rw, rh),
            'radius': radius,
            'push': bool(ins.get('push', False)),
            'conformed': conformed_path,
            'mask': _rounded_rect_mask(rw, rh, radius),
        })
    return prepared


def build_encode_args(
    fps: int,
    *,
    allow_cpu_fallback: bool = False,
    crf: str | None = None,
    preset: str | None = None,
) -> list[str]:
    """Resolve house encode.final args (NVENC default, explicit CPU fallback only)."""
    enc_args = house_standards.resolve_final_encode_args(
        fps,
        allow_cpu_fallback=allow_cpu_fallback,
        crf_override=crf,
        cq_override=crf,
    )
    is_libx264 = house_standards.is_codec_selected(enc_args, house_standards.get('encode.final.cpu_fallback_codec'))
    if preset and (is_libx264 or re.fullmatch(r'p[1-7]', str(preset))):
        enc_args = house_standards.replace_cli_opt(enc_args, '-preset', str(preset))
    if is_libx264:
        enc_args = house_standards.append_bitexact_flags(enc_args)
    return enc_args


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--back', required=True)
    ap.add_argument('--front', required=True)
    ap.add_argument('--layout', required=True)
    ap.add_argument('--avatar', default='')
    ap.add_argument('--avatar-t0', type=float, default=0.0)
    ap.add_argument('--graphics-only', action='store_true')
    ap.add_argument('--inserts-dir', default=os.environ.get('INSERTS_DIR', ''))
    ap.add_argument('--work-dir', default='')
    ap.add_argument('--out', required=True)
    ap.add_argument('--crf', default=None, help='Optional CQ (NVENC) / CRF (libx264) override; defaults to house encode.final')
    ap.add_argument('--preset', default=None, help='Optional preset override (libx264 preset on CPU fallback, or p1-p7 on NVENC)')
    ap.add_argument('--allow-cpu-fallback', action='store_true', help='Explicitly permit CPU libx264 fallback when NVENC is unavailable')
    ap.add_argument('--keep', default='')
    a = ap.parse_args(argv)

    if not a.graphics_only and not a.avatar:
        ap.error('--avatar is required unless --graphics-only')

    with open(a.layout) as fh:
        L = json.load(fh)
    FPS = int(L['fps'])
    N = len(L['frames'])
    try:
        enc_args = build_encode_args(
            FPS,
            allow_cpu_fallback=a.allow_cpu_fallback,
            crf=a.crf,
            preset=a.preset,
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    layout_dir = os.path.dirname(os.path.abspath(a.layout))
    work_dir = os.path.abspath(a.work_dir) if a.work_dir else layout_dir

    backs = sorted(glob.glob(os.path.join(a.back, '*.png')))
    fronts = sorted(glob.glob(os.path.join(a.front, '*.png')))
    if len(backs) < N or len(fronts) < N:
        raise SystemExit(f'missing pass frames: back {len(backs)}, front {len(fronts)}, layout {N}')
    backs, fronts = backs[:N], fronts[:N]

    same_pass = os.path.realpath(a.back) == os.path.realpath(a.front)
    inserts = _prepare_inserts(L, FPS, N, a.inserts_dir, work_dir, layout_dir)

    av = None
    enc = None
    aw = ah = 0
    keep = {int(x) for x in a.keep.split(',') if x}
    ins_idx = 0
    active_ins = None
    ins_proc = None
    failed = False
    enc_rc = 0
    av_rc = 0
    av_killed = False
    close_err = None

    try:
        if not a.graphics_only:
            probe = subprocess.run(
                ['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height', '-of', 'csv=p=0', a.avatar],
                capture_output=True, text=True, check=True,
            ).stdout.strip().split(',')
            aw, ah = int(probe[0]), int(probe[1])
            av = subprocess.Popen(
                ['ffmpeg', '-v', 'error', '-i', a.avatar, '-f', 'rawvideo', '-pix_fmt', 'rgba', '-'],
                stdout=subprocess.PIPE,
            )
            off = int(round((L['t0'] - a.avatar_t0) * FPS))
            for _ in range(max(off, 0)):
                _read_exact(av.stdout, aw * ah * 4)

        os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
        enc = subprocess.Popen(
            [
                'ffmpeg', '-v', 'error', '-y',
                '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{STAGE_W}x{STAGE_H}', '-r', str(FPS), '-i', '-',
                '-vf', 'scale=out_color_matrix=bt709:out_range=tv',
                *enc_args,
                '-r', str(FPS), a.out,
            ],
            stdin=subprocess.PIPE,
        )

        for f in range(N):
            fr = L['frames'][f]
            with Image.open(backs[f]) as bim:
                img = np.asarray(bim.convert('RGB'), dtype=np.float32)

            # Advance to active insert if entering its frame window (one sequential decode per insert).
            while ins_idx < len(inserts) and f >= inserts[ins_idx]['end_frame']:
                ins_idx += 1
            if ins_idx < len(inserts) and inserts[ins_idx]['start_frame'] <= f < inserts[ins_idx]['end_frame']:
                ins = inserts[ins_idx]
                if active_ins is not ins:
                    if ins_proc is not None:
                        if ins_proc.stdout:
                            ins_proc.stdout.close()
                        rc_prev = ins_proc.wait()
                        ins_proc = None
                        if rc_prev != 0:
                            raise RuntimeError(f'insert decoder failed ({rc_prev})')
                    ins_proc = subprocess.Popen(
                        ['ffmpeg', '-v', 'error', '-i', ins['conformed'], '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                        stdout=subprocess.PIPE,
                    )
                    active_ins = ins
                rx, ry, rw, rh = ins['rect']
                buf = _read_exact(ins_proc.stdout, rw * rh * 3)
                if len(buf) != rw * rh * 3:
                    raise RuntimeError(f'short read on conformed insert {ins["id"]!r} at frame {f}')
                ins_rgb = np.frombuffer(buf, dtype=np.uint8).reshape(rh, rw, 3)
                k = f - ins['start_frame']
                if ins['push']:
                    ins_rgb = _apply_push(ins_rgb, k, ins['n_frames'])
                _paste_insert(img, ins_rgb, rx, ry, ins['mask'])
                if f == ins['end_frame'] - 1:
                    ins_proc.stdout.close()
                    rc_ins = ins_proc.wait()
                    ins_proc = None
                    active_ins = None
                    if rc_ins != 0:
                        raise RuntimeError(f'insert decoder failed ({rc_ins}) for {ins["id"]!r}')

            # Presenter pass (skipped in --graphics-only).
            if av is not None:
                buf = _read_exact(av.stdout, aw * ah * 4)
                if fr['visible'] and fr['box'] and len(buf) == aw * ah * 4:
                    A = np.frombuffer(buf, dtype=np.uint8).reshape(ah, aw, 4)
                    b = fr['box']
                    h = int(round(b['h']))
                    w = int(round(h * aw / ah))
                    A2 = np.asarray(
                        Image.fromarray(A, mode='RGBA').resize((w, h), resample=Image.Resampling.BOX),
                        dtype=np.uint8,
                    )
                    _over_rgba(img, A2, int(round(b['cx'] - w / 2)), int(round(b['bottom'] - h)))

            # Front pass sits on top of inserts and presenter (skip duplicate overlay when --back == --front).
            if not same_pass:
                with Image.open(fronts[f]) as fim:
                    mode = 'RGBA' if ('A' in fim.getbands() or fim.mode == 'P' and 'transparency' in fim.info) else 'RGB'
                    fo = np.asarray(fim.convert(mode), dtype=np.uint8)
                _over_rgba(img, fo, 0, 0)

            out = np.clip(img + 0.5, 0, 255).astype(np.uint8)
            if f in keep:
                Image.fromarray(out, mode='RGB').save(os.path.join(os.path.dirname(os.path.abspath(a.out)), f'frame_{f:04d}.png'))
            enc.stdin.write(out.tobytes())
    except BaseException:
        failed = True
        raise
    finally:
        if ins_proc is not None:
            if ins_proc.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    ins_proc.kill()
            if ins_proc.stdout:
                with contextlib.suppress(OSError):
                    ins_proc.stdout.close()
            ins_proc.wait()
        if enc is not None:
            if failed and enc.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    enc.kill()
            if enc.stdin:
                try:
                    enc.stdin.close()
                except OSError as exc:
                    close_err = exc
            enc_rc = enc.wait()
        if av is not None:
            if av.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    av.kill()
                    av_killed = True
            if av.stdout:
                with contextlib.suppress(OSError):
                    av.stdout.close()
            av_rc = av.wait()

    if close_err is not None:
        raise close_err
    if enc_rc != 0:
        raise SystemExit(f'ffmpeg encode failed ({enc_rc})')
    if av is not None and av_rc != 0 and not av_killed:
        raise SystemExit(f'avatar decoder failed ({av_rc})')
    print(
        'composited', N, 'frames ->', a.out,
        f'({len(inserts)} inserts)' if inserts else '',
        '(graphics only)' if a.graphics_only else '',
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
