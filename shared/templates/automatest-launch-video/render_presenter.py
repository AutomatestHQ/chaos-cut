#!/usr/bin/env python3
"""Render the layered no-warp presenter with readable rigid idle motion.

Template-owned drop-in replacement for <brand-overlay>/characters/<anime-presenter>
Reads the locked avatar package read-only; keeps mouth selection, mouth timing and mouth layers
identical (no lip-sync changes). Every frame = body layer (rigid vertical breathing translation) +
ONE rigid transform of the head group (head_plate + brow + eye_lid + mouth), where brow/eye/mouth
are WHOLE drawings swapped from the package. No scale, no shear, no mesh, no warp, no neural mouth.

Usage:
  render_presenter.py --pkg package --wav full.wav --t0 57 --t1 70 --text-from words.json --expr expr.json \
      --out out_dir [--size 1200x960] [--ab-bg bg.png --ab-crop 363,0,560 --ab-size 1080]
Writes: out_dir/avatar_rgba.mkv (FFV1, RGBA, 60 fps, CFR), out_dir/timeline.json, out_dir/mouth_cues.json,
        and with --ab-bg: out_dir/ab_layered.mp4 (no audio; mux later).
"""
import argparse
from collections import Counter, OrderedDict
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys

import numpy as np

_SCRIPTS_DIR = Path(__file__).resolve().parents[2] / 'scripts'
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
import heavy_build_lock  # noqa: E402
import house_standards  # noqa: E402

try:
    import cv2
except ImportError:
    cv2 = None
    from PIL import Image

BLINK_SEQ = ('eye_half', 'eye_closed', 'eye_closed', 'eye_half')

DEFAULT_BLINK_MIN = 3.0
DEFAULT_BLINK_MAX = 5.0
DEFAULT_BREATH_AMP = 4.0
DEFAULT_BREATH_PERIOD = 3.9
DEFAULT_TILT_DEG = 1.6
DEFAULT_NOD_PX = 3.5
DEFAULT_DRIFT_PX = 4.0
DEFAULT_DRIFT_PERIOD = 7.0


def build_arg_parser():
    ap = argparse.ArgumentParser()
    ap.add_argument('--pkg', required=True)
    ap.add_argument('--wav', required=True)
    ap.add_argument('--t0', type=float, required=True)
    ap.add_argument('--t1', type=float, required=True)
    ap.add_argument('--text-from', required=True, help='word timing json (list of segments with words[w,s,e])')
    ap.add_argument('--expr', default=None)
    ap.add_argument('--out', required=True)
    ap.add_argument('--size', default='1200x960')
    ap.add_argument('--fps', type=int, default=60)
    ap.add_argument('--rhubarb', default=os.environ.get('RHUBARB', 'rhubarb'))
    ap.add_argument('--lead-ms', type=float, default=30.0)
    ap.add_argument('--min-hold', type=int, default=4)
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--mouth-timing', default=None, help='mouth_timing.json (+ apply_timing.py beside it); supersedes --lead-ms/--min-hold')
    ap.add_argument('--ab-bg', default=None)
    ap.add_argument('--ab-crop', default='363,0,560')
    ap.add_argument('--ab-size', type=int, default=1080)
    ap.add_argument('--allow-cpu-fallback', action='store_true', help='Explicitly permit CPU libx264 fallback for ab_layered.mp4 when NVENC is unavailable')
    ap.add_argument('--no-rgba', action='store_true')
    # Rigid idle-motion gains (defaults calibrated so motion reads after scaling into 1080p shots)
    ap.add_argument('--blink-min', type=float, default=DEFAULT_BLINK_MIN, help='min seconds between blinks (default 3.0)')
    ap.add_argument('--blink-max', type=float, default=DEFAULT_BLINK_MAX, help='max seconds between blinks (default 5.0)')
    ap.add_argument('--breath-amp', type=float, default=DEFAULT_BREATH_AMP, help='breathing vertical amplitude in package px (default 4.0)')
    ap.add_argument('--breath-period', type=float, default=DEFAULT_BREATH_PERIOD, help='breathing period in seconds (default 3.9)')
    ap.add_argument('--tilt-deg', type=float, default=DEFAULT_TILT_DEG, help='max rigid head tilt in degrees about pivot (default 1.6)')
    ap.add_argument('--nod-px', type=float, default=DEFAULT_NOD_PX, help='head nod amplitude in package px (default 3.5)')
    ap.add_argument('--drift-px', type=float, default=DEFAULT_DRIFT_PX, help='head horizontal drift amplitude in package px (default 4.0)')
    ap.add_argument('--drift-period', type=float, default=DEFAULT_DRIFT_PERIOD, help='head horizontal drift period in seconds (default 7.0)')
    return ap


def rigid_matrix(px, py, angle_deg, dx=0.0, dy=0.0):
    """Exact 2x3 rigid transform (rotation about (px, py) with scale=1.0, then translation (dx, dy)).

    Matches cv2.getRotationMatrix2D((px, py), angle_deg, 1.0) with M[0, 2] += dx, M[1, 2] += dy.
    """
    rad = math.radians(float(angle_deg))
    c = math.cos(rad)
    s = math.sin(rad)
    px = float(px)
    py = float(py)
    return np.array(
        [
            [c, s, (1.0 - c) * px - s * py + float(dx)],
            [-s, c, s * px + (1.0 - c) * py + float(dy)],
        ],
        dtype=np.float64,
    )


def body_matrix(breath_px):
    """Pure vertical rigid translation for body breathing (no scale, no rotation)."""
    return np.array(
        [
            [1.0, 0.0, 0.0],
            [0.0, 1.0, float(breath_px)],
        ],
        dtype=np.float64,
    )


def compute_speech_envelope(pcm, n_frames, fps=60, sr=22050):
    """Smooth speech amplitude envelope per frame (same envelope filter as render_avatar.py)."""
    if n_frames <= 0:
        return np.zeros(0, dtype=np.float64)
    pcm = np.asarray(pcm, dtype=np.float32)
    hop = max(int(sr // fps), 1)
    rms = np.zeros(n_frames, dtype=np.float64)
    for i in range(n_frames):
        chunk = pcm[i * hop:(i + 1) * hop]
        rms[i] = math.sqrt(float(np.mean(chunk * chunk)) + 1e-12) if len(chunk) else 0.0
    scale = float(np.percentile(rms, 95)) + 1e-9
    rms = rms / scale
    env = np.zeros(n_frames, dtype=np.float64)
    v = 0.0
    for i in range(n_frames):
        k = 0.25 if rms[i] > v else 0.06
        v += k * (min(float(rms[i]), 1.2) - v)
        env[i] = v
    return env


def generate_blinks(n_frames, fps=60, seed=7, blink_min=DEFAULT_BLINK_MIN, blink_max=DEFAULT_BLINK_MAX):
    """Seeded deterministic blink schedule using half/closed/closed/half lids.

    Every consecutive blink interval (in seconds) lies strictly within [blink_min, blink_max].
    """
    lid = ['none'] * n_frames
    blink_starts = []
    if n_frames <= 0 or blink_min <= 0 or blink_max < blink_min:
        return lid, blink_starts
    rng = np.random.default_rng(int(seed))
    min_step = int(math.ceil(blink_min * fps))
    max_step = max(min_step, int(math.floor(blink_max * fps)))
    first_lo = min(0.8, blink_min)
    first_hi = min(2.0, blink_max)
    f0 = int(round(float(rng.uniform(first_lo, first_hi)) * fps))
    while f0 < n_frames:
        blink_starts.append(f0)
        for i, state in enumerate(BLINK_SEQ):
            if 0 <= f0 + i < n_frames:
                lid[f0 + i] = state
        dt = float(rng.uniform(blink_min, blink_max))
        step = min(max(int(round(dt * fps)), min_step), max_step)
        f0 += step
    return lid, blink_starts


def compute_idle_motion(
    n_frames,
    fps,
    t0,
    pivot,
    env=None,
    seed=7,
    blink_min=DEFAULT_BLINK_MIN,
    blink_max=DEFAULT_BLINK_MAX,
    breath_amp=DEFAULT_BREATH_AMP,
    breath_period=DEFAULT_BREATH_PERIOD,
    tilt_deg=DEFAULT_TILT_DEG,
    nod_px=DEFAULT_NOD_PX,
    drift_px=DEFAULT_DRIFT_PX,
    drift_period=DEFAULT_DRIFT_PERIOD,
):
    """Compute deterministic rigid idle motion curves and per-frame 2x3 rigid transforms."""
    tt = np.arange(n_frames, dtype=np.float64) / float(fps) + float(t0)
    if env is None:
        env_arr = np.zeros(n_frames, dtype=np.float64)
    else:
        env_arr = np.asarray(env, dtype=np.float64)
        if len(env_arr) != n_frames:
            raise ValueError(f'env length {len(env_arr)} != n_frames {n_frames}')

    lid, blink_starts = generate_blinks(n_frames, fps=fps, seed=seed, blink_min=blink_min, blink_max=blink_max)

    if breath_period > 0:
        breath = float(breath_amp) * np.sin(2.0 * np.pi * tt / float(breath_period))
    else:
        breath = np.zeros(n_frames, dtype=np.float64)

    env_centered = np.clip(env_arr - (float(np.mean(env_arr)) if n_frames else 0.0), -1.0, 1.0)
    raw_tilt = (
        0.55 * np.sin(2.0 * np.pi * tt / 5.3 + 0.4)
        + 0.25 * np.sin(2.0 * np.pi * tt / 2.1 + 1.3)
        + 0.20 * env_centered
    )
    tilt_lim = abs(float(tilt_deg))
    ang = np.clip(tilt_lim * raw_tilt, -tilt_lim, tilt_lim)

    nod = float(nod_px) * (0.65 * np.clip(env_arr, 0.0, 1.0) + 0.35 * np.sin(2.0 * np.pi * tt / 3.1))

    if drift_period > 0:
        drift = float(drift_px) * np.sin(2.0 * np.pi * tt / float(drift_period) + 0.9)
    else:
        drift = np.zeros(n_frames, dtype=np.float64)

    px, py = float(pivot[0]), float(pivot[1])
    head_M = [
        rigid_matrix(px, py, float(ang[i]), dx=float(drift[i]), dy=float(nod[i] + breath[i]))
        for i in range(n_frames)
    ]
    body_M = [body_matrix(float(breath[i])) for i in range(n_frames)]

    return {
        'tt': tt,
        'lid': lid,
        'blink_starts': blink_starts,
        'breath': breath,
        'ang': ang,
        'nod': nod,
        'drift': drift,
        'head_M': head_M,
        'body_M': body_M,
    }


def over4(dst, lay):
    a1 = lay[..., 3:4]
    a0 = dst[..., 3:4]
    out_a = a1 + a0 * (1.0 - a1)
    dst[..., :3] = (lay[..., :3] * a1 + dst[..., :3] * a0 * (1.0 - a1)) / np.maximum(out_a, 1e-6)
    dst[..., 3:4] = out_a


def _read_layer_bgra(path):
    if cv2 is not None:
        return cv2.imread(path, cv2.IMREAD_UNCHANGED).astype(np.float32) / 255.0
    with Image.open(path) as im:
        arr = np.asarray(im.convert('RGBA'), dtype=np.float32) / 255.0
    return arr[..., [2, 1, 0, 3]].copy()


def _read_bgr(path):
    if cv2 is not None:
        return cv2.imread(path).astype(np.float32) / 255.0
    with Image.open(path) as im:
        arr = np.asarray(im.convert('RGB'), dtype=np.float32) / 255.0
    return arr[..., ::-1].copy()


def _warp_affine_rgba(img, M, size):
    w, h = size
    if cv2 is not None:
        return cv2.warpAffine(
            img,
            np.asarray(M, dtype=np.float32),
            (w, h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=(0, 0, 0, 0),
        )
    M3 = np.vstack([np.asarray(M, dtype=np.float64), [0.0, 0.0, 1.0]])
    Minv = np.linalg.inv(M3)[:2]
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    sx = Minv[0, 0] * xx + Minv[0, 1] * yy + Minv[0, 2]
    sy = Minv[1, 0] * xx + Minv[1, 1] * yy + Minv[1, 2]
    ih, iw = img.shape[:2]
    x0 = np.floor(sx).astype(np.int32)
    y0 = np.floor(sy).astype(np.int32)
    fx = (sx - x0)[..., None].astype(np.float32)
    fy = (sy - y0)[..., None].astype(np.float32)

    def _sample(yy_, xx_):
        valid = (xx_ >= 0) & (xx_ < iw) & (yy_ >= 0) & (yy_ < ih)
        xc = np.clip(xx_, 0, iw - 1)
        yc = np.clip(yy_, 0, ih - 1)
        return np.where(valid[..., None], img[yc, xc], 0.0)

    top = _sample(y0, x0) * (1.0 - fx) + _sample(y0, x0 + 1) * fx
    bot = _sample(y0 + 1, x0) * (1.0 - fx) + _sample(y0 + 1, x0 + 1) * fx
    return (top * (1.0 - fy) + bot * fy).astype(np.float32)


def _resize_f32(img, size, cubic=False):
    w, h = size
    if cv2 is not None:
        interp = cv2.INTER_CUBIC if cubic else cv2.INTER_AREA
        return cv2.resize(img, (w, h), interpolation=interp)
    mode = 'RGBA' if img.shape[2] == 4 else 'RGB'
    u8 = np.clip(img * 255.0 + 0.5, 0, 255).astype(np.uint8)
    resample = Image.BICUBIC if cubic else Image.BOX
    out = np.asarray(Image.fromarray(u8, mode=mode).resize((w, h), resample=resample), dtype=np.float32) / 255.0
    return out


def composite_rigid_frame(layers, ids, head_M, body_M, W, H):
    """Compose one rigid presenter frame (body + rigid-transformed head group)."""
    head = layers['head_plate'].copy()
    over4(head, layers[ids['brow']])
    if ids['eye_lid'] != 'none':
        over4(head, layers[ids['eye_lid']])
    over4(head, layers[ids['mouth']])
    hw = _warp_affine_rgba(head, head_M, (W, H))
    body = _warp_affine_rgba(layers['body'], body_M, (W, H))
    over4(body, hw)
    return body


class RigidPlateCache:
    """Caches pre-resized body and pre-composited (brow, eye_lid, mouth) head plates at output size.

    Safe strictly for uniform scaling (ow / W == oh / H); avoids shear on non-uniform resize.
    """

    def __init__(self, layers, src_size, out_size, max_entries=16):
        self.layers = layers
        self.src_w, self.src_h = src_size
        self.out_w, self.out_h = out_size
        self.max_entries = max(1, int(max_entries))
        self.scale_x = self.out_w / float(self.src_w)
        self.scale_y = self.out_h / float(self.src_h)
        self.uniform = abs(self.scale_x - self.scale_y) <= 1e-6
        self._body_out = _resize_f32(layers['body'], (self.out_w, self.out_h), cubic=False) if self.uniform else None
        self._head_cache = OrderedDict()

    def _get_head_out(self, ids):
        key = (ids['brow'], ids['eye_lid'], ids['mouth'])
        h_img = self._head_cache.get(key)
        if h_img is not None:
            self._head_cache.move_to_end(key)
            return h_img
        hd = self.layers['head_plate'].copy()
        over4(hd, self.layers[ids['brow']])
        if ids['eye_lid'] != 'none':
            over4(hd, self.layers[ids['eye_lid']])
        over4(hd, self.layers[ids['mouth']])
        h_img = _resize_f32(hd, (self.out_w, self.out_h), cubic=False)
        self._head_cache[key] = h_img
        while len(self._head_cache) > self.max_entries:
            self._head_cache.popitem(last=False)
        return h_img

    def render(self, ids, head_M, body_M):
        if not self.uniform:
            fr = composite_rigid_frame(self.layers, ids, head_M, body_M, self.src_w, self.src_h)
            return _resize_f32(fr, (self.out_w, self.out_h), cubic=False)
        M_out = np.asarray(head_M, dtype=np.float32).copy()
        M_out[0, 2] *= self.scale_x
        M_out[1, 2] *= self.scale_y
        B_out = np.asarray(body_M, dtype=np.float32).copy()
        B_out[0, 2] *= self.scale_x
        B_out[1, 2] *= self.scale_y
        hw = _warp_affine_rgba(self._get_head_out(ids), M_out, (self.out_w, self.out_h))
        bd = _warp_affine_rgba(self._body_out, B_out, (self.out_w, self.out_h))
        over4(bd, hw)
        return bd


def main(argv=None):
    ap = build_arg_parser()
    a = ap.parse_args(argv)
    with heavy_build_lock.heavy_build_lock(apply_nice=True):
        return _run_main(a)


def _run_main(a):
    ab_enc_args = None
    if a.ab_bg:
        if a.ab_size <= 0 or a.ab_size % 2 != 0:
            print(f'invalid --ab-size {a.ab_size}: must be a positive even integer for yuv420p ab_layered.mp4', file=sys.stderr)
            raise SystemExit(2)
        try:
            ab_enc_args = house_standards.resolve_final_encode_args(
                a.fps,
                allow_cpu_fallback=a.allow_cpu_fallback,
                crf_override='14',
                cq_override='14',
            )
        except RuntimeError as exc:
            print(str(exc), file=sys.stderr)
            raise SystemExit(2)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.pkg, 'character.json')) as jf:
        J = json.load(jf)
    W, H = J['canvas']['width'], J['canvas']['height']
    LAY = {k: _read_layer_bgra(os.path.join(a.pkg, J['layers'][k]['file'])) for k in J['layers']}
    FPS = a.fps
    N = int(round((a.t1 - a.t0) * FPS))

    # ---------- dialog text + rhubarb (identical to package render_avatar.py) ----------
    with open(a.text_from) as tf:
        segs = json.load(tf)
    words = [w for s in segs for w in s['words'] if w['s'] >= a.t0 - 0.05 and w['e'] <= a.t1 + 0.05]
    text = ' '.join(w['w'] for w in words)

    scratch = os.path.join(a.out, '.render_scratch')
    if os.path.exists(scratch):
        shutil.rmtree(scratch)
    os.makedirs(scratch, exist_ok=True)
    try:
        seg_wav = os.path.join(scratch, 'seg.wav')
        dialog_txt = os.path.join(scratch, 'dialog.txt')
        mouth_json = os.path.join(scratch, 'mouth.json')
        subprocess.run(
            ['ffmpeg', '-v', 'error', '-y', '-ss', str(a.t0), '-t', str(a.t1 - a.t0), '-i', a.wav, '-ac', '1', '-ar', '22050', '-c:a', 'pcm_s16le', seg_wav],
            check=True,
        )
        with open(dialog_txt, 'w') as df:
            df.write(text + '\n')
        subprocess.run(
            [a.rhubarb, '-q', '-f', 'json', '-d', dialog_txt, '--extendedShapes', 'GHX', '-o', mouth_json, seg_wav],
            check=True,
        )
        with open(mouth_json) as mf:
            cues = json.load(mf)['mouthCues']
        with open(os.path.join(a.out, 'mouth_cues.json'), 'w') as out_mc:
            json.dump({'t0': a.t0, 'text': text, 'cues': cues}, out_mc, indent=1)

        if a.mouth_timing:
            # mouths-v2 timing: lead, 5-frame mouth holds, protected A/G/F, tweens (head/brows/blinks stay on ones)
            sys.path.insert(0, os.path.dirname(os.path.abspath(a.mouth_timing)))
            from apply_timing import map_cues
            with open(a.mouth_timing) as mtf:
                mouth = map_cues(cues, N, json.load(mtf))
        else:
            def cue_at(t):
                for c in cues:
                    if c['start'] <= t < c['end']:
                        return c['value']
                return 'X'
            lead = a.lead_ms / 1000.0
            mouth = [cue_at(f / FPS + lead) for f in range(N)]
            runs = []
            for m in mouth:
                if runs and runs[-1][0] == m:
                    runs[-1][1] += 1
                else:
                    runs.append([m, 1])
            merged = []
            for m, n in runs:
                if merged and n < a.min_hold:
                    merged[-1][1] += n
                else:
                    merged.append([m, n])
            if len(merged) > 1 and merged[0][1] < a.min_hold:
                merged[1][1] += merged[0][1]
                merged.pop(0)
            mouth = [m for m, n in merged for _ in range(n)]

        # ---------- expressions ----------
        expr = json.load(open(a.expr)) if a.expr else []

        def expr_at(t_abs):
            e = {'brow': 'brow_neutral', 'smile': False}
            for x in expr:
                if x['t0'] <= t_abs < x['t1']:
                    e = {'brow': x.get('brow', 'brow_neutral'), 'smile': bool(x.get('smile', False))}
            return e

        # ---------- speech envelope -> rigid idle motion ----------
        sr = 22050
        with open(seg_wav, 'rb') as sf:
            pcm = np.frombuffer(sf.read()[44:], np.int16).astype(np.float32) / 32768.0
        env = compute_speech_envelope(pcm, N, fps=FPS, sr=sr)
        px, py = J['pivot_head']
        motion = compute_idle_motion(
            n_frames=N,
            fps=FPS,
            t0=a.t0,
            pivot=(px, py),
            env=env,
            seed=a.seed,
            blink_min=a.blink_min,
            blink_max=a.blink_max,
            breath_amp=a.breath_amp,
            breath_period=a.breath_period,
            tilt_deg=a.tilt_deg,
            nod_px=a.nod_px,
            drift_px=a.drift_px,
            drift_period=a.drift_period,
        )
        tt = motion['tt']
        lid = motion['lid']
        breath = motion['breath']
        head_Ms = motion['head_M']
        body_Ms = motion['body_M']

        ow, oh = map(int, a.size.split('x'))
        prev_cv_threads = cv2.getNumThreads() if cv2 is not None else None
        if cv2 is not None:
            cv2.setNumThreads(2)
        plate_cache = None
        procs = []
        rg = None
        ab = None
        timeline = []
        ab_failed = False
        try:
            plate_cache = RigidPlateCache(LAY, (W, H), (ow, oh)) if (not a.no_rgba and not a.ab_bg) else None
            if not a.no_rgba:
                rg = subprocess.Popen(
                    [
                        'ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgra', '-s', f'{ow}x{oh}', '-r', str(FPS), '-i', '-',
                        '-c:v', 'ffv1', '-level', '3', '-slices', '4', '-pix_fmt', 'bgra', os.path.join(a.out, 'avatar_rgba.mkv'),
                    ],
                    stdin=subprocess.PIPE,
                )
                procs.append(rg)
            if a.ab_bg:
                cx, cy, cs = map(int, a.ab_crop.split(','))
                S = J['canvas']['source_scale']
                ox, oy = J['canvas']['source_offset']
                bgf = _read_bgr(a.ab_bg)
                bgf = _resize_f32(bgf, (bgf.shape[1] * S, bgf.shape[0] * S), cubic=True)[oy * S:oy * S + H, ox * S:ox * S + W]
                X0, Y0, CS = (cx - ox) * S, (cy - oy) * S, cs * S
                ab = subprocess.Popen(
                    [
                        'ffmpeg', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{a.ab_size}x{a.ab_size}', '-r', str(FPS), '-i', '-',
                        '-vf', 'scale=out_color_matrix=bt709:out_range=tv',
                        *ab_enc_args, '-r', str(FPS), os.path.join(a.out, 'ab_layered.mp4'),
                    ],
                    stdin=subprocess.PIPE,
                )

            for i in range(N):
                e = expr_at(tt[i])
                m = mouth[i]
                mname = 'mouth_X_smile' if (m == 'X' and e['smile']) else J['rhubarb_map'][m]
                ids = {'brow': e['brow'], 'eye_lid': lid[i], 'mouth': mname}
                M = head_Ms[i]
                timeline.append({
                    'f': i,
                    't': round(float(tt[i]), 4),
                    **ids,
                    'M': [[float(v) for v in r] for r in M],
                    'breath': float(breath[i]),
                })
                if plate_cache is not None:
                    o = plate_cache.render(ids, M, body_Ms[i])
                    rg.stdin.write(np.clip(o * 255.0 + 0.5, 0, 255).astype(np.uint8).tobytes())
                else:
                    fr = composite_rigid_frame(LAY, ids, M, body_Ms[i], W, H)
                    if not a.no_rgba:
                        o = _resize_f32(fr, (ow, oh), cubic=False)
                        rg.stdin.write(np.clip(o * 255.0 + 0.5, 0, 255).astype(np.uint8).tobytes())
                    if ab:
                        al = fr[..., 3:4]
                        comp = fr[..., :3] * al + bgf * (1.0 - al)
                        c = _resize_f32(comp[Y0:Y0 + CS, X0:X0 + CS], (a.ab_size, a.ab_size), cubic=False)
                        ab.stdin.write(np.clip(c * 255.0 + 0.5, 0, 255).astype(np.uint8).tobytes())
        except BaseException:
            ab_failed = True
            raise
        finally:
            if prev_cv_threads is not None:
                cv2.setNumThreads(prev_cv_threads)
            enc_failed = False
            for p in procs + ([ab] if ab else []):
                if ab_failed and p.poll() is None:
                    try:
                        p.kill()
                    except OSError:
                        pass
                if p.stdin:
                    try:
                        p.stdin.close()
                    except OSError:
                        if not ab_failed:
                            enc_failed = True
                if p.wait() != 0:
                    enc_failed = True
            if enc_failed and not ab_failed:
                raise RuntimeError('ffmpeg encode failed in render_presenter.py')

        with open(os.path.join(a.out, 'timeline.json'), 'w') as tlf:
            json.dump(
                {
                    'package': J['character_id'],
                    'fps': FPS,
                    't0': a.t0,
                    't1': a.t1,
                    'frames': N,
                    'out_size': [ow, oh],
                    'canvas': [W, H],
                    'pivot': [px, py],
                    'mouth_box': J['mouth_box'],
                    'timeline': timeline,
                },
                tlf,
            )
        print(
            'frames', N,
            'mouth use', dict(Counter(x['mouth'] for x in timeline)),
            'blink frames', sum(x['eye_lid'] != 'none' for x in timeline),
        )
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == '__main__':
    main()
