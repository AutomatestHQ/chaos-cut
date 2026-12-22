#!/usr/bin/env python3
"""CPU-only self-tests for render_presenter.py idle motion and qa_g2.py mouth-masked avatar gate.

Scratch files stay strictly under shared/templates/automatest-launch-video/shot-work/ (never /tmp).
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
import wave

import numpy as np
from PIL import Image

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.dirname(TESTS_DIR)
SCRATCH_ROOT = os.path.join(TEMPLATE_DIR, 'shot-work')
DIRECTOR_PY = os.path.join(TEMPLATE_DIR, 'director.py')
QA_G2_PY = os.path.join(TEMPLATE_DIR, 'qa_g2.py')
SFX_PY = os.path.join(TEMPLATE_DIR, 'sfx.py')
RENDER_PRESENTER_PY = os.path.join(TEMPLATE_DIR, 'render_presenter.py')
BUILD_SHOT_SH = os.path.join(TEMPLATE_DIR, 'build_shot.sh')
LOGO_PATH = os.path.join(TEMPLATE_DIR, 'mc-launch', 'src', 'assets', 'chaosengine-lockup-dark.svg')
LICENCES_PATH = os.path.join(TEMPLATE_DIR, 'licences.csv')

with open(os.path.join(TEMPLATE_DIR, 'brand-kit.json')) as _bkf:
    BRAND_KIT = json.load(_bkf)

sys.path.insert(0, TEMPLATE_DIR)
import render_presenter  # noqa: E402

sys.path.insert(0, os.path.join(TEMPLATE_DIR, '..', '..', 'scripts'))
import house_standards  # noqa: E402

LUFS_TARGET = float(house_standards.get('loudness.integrated_lufs'))
AUDIO_SR = int(house_standards.get('qa_thresholds.audio_sample_rate_hz'))
FPS = 60
DUR = 6.0
N_FRAMES = int(DUR * FPS)  # 360 frames
SPLIT_FRAME = N_FRAMES // 2

# Synthetic package canvas (exact 1.25 aspect ratio = 1/3 of locked 1800x1440 package)
PKG_W, PKG_H = 600, 480
PKG_PIVOT = (322.0, 313.0)
PKG_MOUTH_BOX = [278, 248, 366, 299]


def _kit_rgb(section, key):
    h = BRAND_KIT[section][key].lstrip('#')
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _save_png(path, arr):
    mode = 'RGBA' if arr.shape[2] == 4 else 'RGB'
    Image.fromarray(arr, mode=mode).save(path, compress_level=1)


def _write_wav(path, stereo_float, sr=AUDIO_SR):
    pcm = (np.clip(stereo_float, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(path, 'wb') as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _measure_lufs(path):
    p = subprocess.run(
        ['ffmpeg', '-nostats', '-i', path, '-filter_complex', 'ebur128=peak=true', '-f', 'null', '-'],
        capture_output=True,
        text=True,
        check=True,
    )
    return float(re.findall(r'I:\s+(-?[\d.]+) LUFS', p.stderr)[-1])


def _make_voice_wav(path, dur=DUR, sr=AUDIO_SR):
    n = int(round(dur * sr))
    t = np.arange(n, dtype=np.float64) / sr
    rng = np.random.default_rng(42)
    sig = (
        0.35 * np.sin(2.0 * np.pi * 240.0 * t + 0.5 * np.sin(2.0 * np.pi * 3.1 * t))
        + 0.25 * np.sin(2.0 * np.pi * 510.0 * t + 0.4 * np.sin(2.0 * np.pi * 4.7 * t))
        + 0.15 * np.sin(2.0 * np.pi * 920.0 * t)
        + rng.standard_normal(n) * 0.08
    )
    stereo = np.stack([sig, sig], axis=1)
    _write_wav(path, stereo * 0.25, sr=sr)
    measured = _measure_lufs(path)
    gain = 10.0 ** ((LUFS_TARGET - measured) / 20.0)
    cal = stereo * 0.25 * gain
    pk = float(np.max(np.abs(cal)))
    if pk > 0.75:
        cal *= 0.75 / pk
    _write_wav(path, cal, sr=sr)


def _encode_rgb_mp4(path, frames_iter, width=1920, height=1080, fps=FPS, preset='veryfast', crf='12'):
    proc = subprocess.Popen(
        [
            'ffmpeg', '-v', 'error', '-y',
            '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}', '-r', str(fps), '-i', '-',
            '-c:v', 'libx264', '-preset', preset, '-crf', crf, '-pix_fmt', 'yuv420p', '-r', str(fps),
            path,
        ],
        stdin=subprocess.PIPE,
    )
    for fr in frames_iter:
        proc.stdin.write(fr.tobytes())
    proc.stdin.close()
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f'ffmpeg encode failed for {path} (rc={rc})')


def _populate_linked_pngs(target_dir, template_png, start_idx, end_idx_exclusive):
    os.makedirs(target_dir, exist_ok=True)
    for idx in range(start_idx, end_idx_exclusive):
        dst = os.path.join(target_dir, f'{idx:06d}.png')
        if os.path.exists(dst):
            os.remove(dst)
        os.link(template_png, dst)


def _make_animated_gfx_mp4(path, dur=DUR, fps=FPS):
    w, h = 640, 360
    n = int(round(dur * fps))
    palette = [
        _kit_rgb('automatest', 'bgTop'),
        _kit_rgb('automatest', 'bgBottom'),
        _kit_rgb('automatest', 'grid'),
        _kit_rgb('quantum', 'bgTop'),
        _kit_rgb('quantum', 'grid'),
        _kit_rgb('quantum', 'accent'),
    ]
    accent = _kit_rgb('automatest', 'accent')
    ink = _kit_rgb('automatest', 'ink')

    def gen():
        for f in range(n):
            t = f / fps
            idx = int(t) % len(palette)
            img = np.full((h, w, 3), palette[idx], dtype=np.uint8)
            x = int((f * 9) % (w - 140))
            img[40:h - 40, x:x + 140] = accent
            cx = 20 + idx * 40
            img[120:240, cx:cx + 120] = ink
            yield img

    _encode_rgb_mp4(path, gen(), width=w, height=h, fps=fps)


def _build_synthetic_layers(pkg_dir):
    """Create a synthetic layered RGBA presenter package under shot-work/ (read-only fixture)."""
    layers_dir = os.path.join(pkg_dir, 'layers')
    masks_dir = os.path.join(pkg_dir, 'masks')
    os.makedirs(layers_dir, exist_ok=True)
    os.makedirs(masks_dir, exist_ok=True)

    # Body layer (shoulders + shirt with crisp outline)
    body = np.zeros((PKG_H, PKG_W, 4), dtype=np.uint8)
    body[310:478, 120:480] = (170, 178, 190, 255)
    body[310:318, 120:480] = (24, 22, 30, 255)
    body[310:478, 120:128] = (24, 22, 30, 255)
    body[310:478, 472:480] = (24, 22, 30, 255)
    body[350:440, 210:390] = (40, 90, 150, 255)

    # Head plate (face + dark hair + glasses + eyes with crisp edges)
    head = np.zeros((PKG_H, PKG_W, 4), dtype=np.uint8)
    head[80:330, 195:445] = (230, 190, 155, 255)  # face
    head[40:155, 175:465] = (28, 24, 34, 255)     # hair silhouette
    head[155:290, 175:205] = (28, 24, 34, 255)    # left side hair
    head[155:290, 435:465] = (28, 24, 34, 255)    # right side hair
    # Glasses rims + eyes
    head[170:220, 225:305] = (245, 248, 252, 255)
    head[170:220, 335:415] = (245, 248, 252, 255)
    head[185:210, 255:280] = (20, 24, 38, 255)
    head[185:210, 365:390] = (20, 24, 38, 255)
    head[166:174, 220:420] = (24, 22, 30, 255)
    head[218:224, 220:308] = (24, 22, 30, 255)
    head[218:224, 332:420] = (24, 22, 30, 255)
    # Beard outline around chin
    head[295:335, 215:425] = (32, 28, 36, 255)

    brow = np.zeros((PKG_H, PKG_W, 4), dtype=np.uint8)
    brow[152:162, 228:300] = (24, 22, 30, 255)
    brow[152:162, 340:412] = (24, 22, 30, 255)

    eye_half = np.zeros((PKG_H, PKG_W, 4), dtype=np.uint8)
    eye_half[170:196, 225:305] = (224, 184, 148, 255)
    eye_half[194:199, 225:305] = (20, 18, 26, 255)
    eye_half[170:196, 335:415] = (224, 184, 148, 255)
    eye_half[194:199, 335:415] = (20, 18, 26, 255)

    eye_closed = np.zeros((PKG_H, PKG_W, 4), dtype=np.uint8)
    eye_closed[170:220, 225:305] = (224, 184, 148, 255)
    eye_closed[212:218, 225:305] = (20, 18, 26, 255)
    eye_closed[170:220, 335:415] = (224, 184, 148, 255)
    eye_closed[212:218, 335:415] = (20, 18, 26, 255)

    mx0, my0, mx1, my1 = PKG_MOUTH_BOX
    mouth_x = np.zeros((PKG_H, PKG_W, 4), dtype=np.uint8)
    mouth_x[my0 + 20:my0 + 26, mx0 + 10:mx1 - 10] = (24, 22, 30, 255)

    mouth_d = np.zeros((PKG_H, PKG_W, 4), dtype=np.uint8)
    mouth_d[my0 + 6:my1 - 6, mx0 + 8:mx1 - 8] = (45, 22, 60, 255)
    mouth_d[my0 + 8:my0 + 18, mx0 + 14:mx1 - 14] = (242, 244, 248, 255)

    mouth_mask = np.zeros((PKG_H, PKG_W, 4), dtype=np.uint8)
    mouth_mask[my0:my1, mx0:mx1] = (255, 255, 255, 255)
    _save_png(os.path.join(masks_dir, 'mouth.png'), mouth_mask)

    layer_arrays = {
        'body': body,
        'head_plate': head,
        'brow_neutral': brow,
        'eye_half': eye_half,
        'eye_closed': eye_closed,
        'mouth_X': mouth_x,
        'mouth_D': mouth_d,
    }
    layers_meta = {}
    for name, arr in layer_arrays.items():
        rel = f'layers/{name}.png'
        _save_png(os.path.join(pkg_dir, rel), arr)
        layers_meta[name] = {'file': rel}

    manifest = {
        'schema': 'anime-layered-package/v1',
        'character_id': 'synthetic-test-presenter',
        'canvas': {'width': PKG_W, 'height': PKG_H},
        'pivot_head': list(PKG_PIVOT),
        'mouth_box': list(PKG_MOUTH_BOX),
        'rhubarb_map': {'X': 'mouth_X', 'D': 'mouth_D'},
        'layers': layers_meta,
    }
    with open(os.path.join(pkg_dir, 'character.json'), 'w') as f:
        json.dump(manifest, f, indent=1)

    # Convert to BGRA float32 [0, 1] matching render_presenter.composite_rigid_frame
    layers_f32 = {
        k: (arr[..., [2, 1, 0, 3]].astype(np.float32) / 255.0)
        for k, arr in layer_arrays.items()
    }
    return layers_f32


def _composite_rgba_over_rgb(bg_rgb, rgba_u8, x0, y0):
    out = bg_rgb.copy()
    h, w = rgba_u8.shape[:2]
    X0, Y0 = max(x0, 0), max(y0, 0)
    X1, Y1 = min(x0 + w, out.shape[1]), min(y0 + h, out.shape[0])
    if X1 <= X0 or Y1 <= Y0:
        return out
    src = rgba_u8[Y0 - y0:Y1 - y0, X0 - x0:X1 - x0].astype(np.float32)
    al = src[..., 3:4] / 255.0
    dst = out[Y0:Y1, X0:X1].astype(np.float32)
    out[Y0:Y1, X0:X1] = np.clip(src[..., :3] * al + dst * (1.0 - al) + 0.5, 0, 255).astype(np.uint8)
    return out


class RenderPresenterMotionTest(unittest.TestCase):
    def test_defaults_and_guardrails(self):
        ap = render_presenter.build_arg_parser()
        a = ap.parse_args(['--pkg', 'p', '--wav', 'w', '--t0', '0', '--t1', '5', '--text-from', 't', '--out', 'o'])
        self.assertEqual(a.blink_min, 3.0)
        self.assertEqual(a.blink_max, 5.0)
        self.assertAlmostEqual(a.breath_amp, 4.0)
        self.assertTrue(3.6 <= a.breath_period <= 4.2)
        self.assertAlmostEqual(a.tilt_deg, 1.6)
        self.assertTrue(3.0 <= a.nod_px <= 4.0)
        self.assertAlmostEqual(a.drift_px, 4.0)
        self.assertTrue(6.0 <= a.drift_period <= 8.0)

        with open(RENDER_PRESENTER_PY, encoding='utf-8') as f:
            src = f.read()
        self.assertNotIn('/tmp', src)
        self.assertNotIn('/' + 'home/', src)

        with open(BUILD_SHOT_SH, encoding='utf-8') as f:
            sh = f.read()
        self.assertIn('render_presenter.py', sh)
        self.assertNotIn('scripts/render_avatar.py', sh)

    def test_motion_curves_deterministic_and_seeded(self):
        n = 60 * 60  # 60 s at 60 fps
        t = np.arange(n, dtype=np.float64) / 60.0
        env = 0.5 + 0.5 * np.sin(2.0 * np.pi * t * 1.7)
        m1 = render_presenter.compute_idle_motion(n, fps=60, t0=10.0, pivot=(966.0, 940.0), env=env, seed=7)
        m2 = render_presenter.compute_idle_motion(n, fps=60, t0=10.0, pivot=(966.0, 940.0), env=env, seed=7)
        m3 = render_presenter.compute_idle_motion(n, fps=60, t0=10.0, pivot=(966.0, 940.0), env=env, seed=99)

        for key in ('tt', 'breath', 'ang', 'nod', 'drift'):
            np.testing.assert_array_equal(m1[key], m2[key])
        self.assertEqual(m1['lid'], m2['lid'])
        self.assertEqual(m1['blink_starts'], m2['blink_starts'])
        for a, b in zip(m1['head_M'], m2['head_M']):
            np.testing.assert_array_equal(a, b)
        for a, b in zip(m1['body_M'], m2['body_M']):
            np.testing.assert_array_equal(a, b)

        # Different seed changes the seeded blink schedule
        self.assertNotEqual(m1['blink_starts'], m3['blink_starts'])

    def test_blink_intervals_within_3_to_5s_and_lid_sequence(self):
        n = 60 * 60  # 60 s
        for seed in (1, 7, 19, 42, 123):
            m = render_presenter.compute_idle_motion(n, fps=60, t0=0.0, pivot=(966.0, 940.0), seed=seed)
            starts = m['blink_starts']
            self.assertGreaterEqual(len(starts), 10, f'expected >= 10 blinks in 60 s for seed={seed}')
            for f_a, f_b in zip(starts, starts[1:]):
                dt = (f_b - f_a) / 60.0
                self.assertGreaterEqual(dt, 3.0 - 1e-9, f'blink gap {dt}s < 3.0s (seed={seed})')
                self.assertLessEqual(dt, 5.0 + 1e-9, f'blink gap {dt}s > 5.0s (seed={seed})')
            for f0 in starts:
                if f0 + 4 <= n:
                    self.assertEqual(
                        tuple(m['lid'][f0:f0 + 4]),
                        ('eye_half', 'eye_closed', 'eye_closed', 'eye_half'),
                    )

    def test_tilt_within_1_6_deg_and_rigid_matrices_have_no_scale_term(self):
        n = 60 * 20  # 20 s
        t = np.arange(n, dtype=np.float64) / 60.0
        # Include extreme spikes in env to verify tilt remains strictly bounded
        env = np.where((t % 2.0) < 0.5, 4.0, 0.0)
        m = render_presenter.compute_idle_motion(n, fps=60, t0=5.0, pivot=(966.0, 940.0), env=env, seed=7)

        self.assertLessEqual(float(np.max(np.abs(m['ang']))), 1.6 + 1e-12)
        self.assertGreater(float(np.max(np.abs(m['ang']))), 0.8)
        self.assertAlmostEqual(float(np.max(np.abs(m['breath']))), 4.0, delta=0.05)
        self.assertAlmostEqual(float(np.max(np.abs(m['drift']))), 4.0, delta=0.05)
        self.assertTrue(3.0 <= float(np.max(np.abs(m['nod']))) <= 4.0)

        for i, (hm, bm) in enumerate(zip(m['head_M'], m['body_M'])):
            R = hm[:, :2]
            np.testing.assert_allclose(R.T @ R, np.eye(2), atol=1e-10, err_msg=f'frame {i} non-orthogonal')
            self.assertAlmostEqual(float(np.linalg.det(R)), 1.0, places=10, msg=f'frame {i} det != 1')
            sv = np.linalg.svd(R, compute_uv=False)
            np.testing.assert_allclose(sv, [1.0, 1.0], atol=1e-10, err_msg=f'frame {i} scale/shear {sv}')
            # Body transform is strictly vertical translation (identity 2x2, dx=0)
            np.testing.assert_allclose(bm[:, :2], np.eye(2), atol=1e-12)
            self.assertEqual(float(bm[0, 2]), 0.0)


class AvatarIdleGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(SCRATCH_ROOT, exist_ok=True)
        cls.root = os.path.join(SCRATCH_ROOT, f'presenter-idle-selftest-{os.getpid()}')
        if os.path.exists(cls.root):
            shutil.rmtree(cls.root)
        os.makedirs(cls.root, exist_ok=True)

        # Synthetic package under shot-work/
        cls.pkg_dir = os.path.join(cls.root, 'pkg')
        cls.layers_f32 = _build_synthetic_layers(cls.pkg_dir)

        # Second package with only masks/mouth.png (no mouth_box in character.json)
        cls.pkg_mask_only = os.path.join(cls.root, 'pkg_mask_only')
        os.makedirs(os.path.join(cls.pkg_mask_only, 'masks'), exist_ok=True)
        shutil.copy2(
            os.path.join(cls.pkg_dir, 'masks', 'mouth.png'),
            os.path.join(cls.pkg_mask_only, 'masks', 'mouth.png'),
        )

        # Director layout + cues (6 s shot: S3 2 s, S1 2 s, S2 2 s)
        cls.words_path = os.path.join(cls.root, 'words.json')
        words = [{
            'words': [
                {'w': 'portable', 's': 8.2, 'e': 8.6},
                {'w': 'welcome', 's': 10.0, 'e': 10.4},
                {'w': 'coding', 's': 11.0, 'e': 11.4},
                {'w': 'working', 's': 12.0, 'e': 12.4},
                {'w': 'contract', 's': 13.0, 'e': 13.4},
                {'w': 'agents', 's': 14.0, 'e': 14.4},
                {'w': 'loop', 's': 15.0, 'e': 15.4},
            ]
        }]
        with open(cls.words_path, 'w') as f:
            json.dump(words, f)

        cls.spec_path = os.path.join(cls.root, 'spec.json')
        spec = {
            'id': 'idle_gate_test',
            't0': 10.0,
            't1': 16.0,
            'fps': FPS,
            'states': [
                {'id': 'B1', 'state': 'S3', 'world': 'automatest', 'start': 10.0},
                {'id': 'B2', 'state': 'S1', 'world': 'quantum', 'start': 12.0},
                {'id': 'B3', 'state': 'S2', 'world': 'quantum', 'start': 14.0},
            ],
            'keywords': [
                {'text': 'working contract', 'start': 12.0, 'end': 14.0},
                {'text': 'portable agents', 'start': 14.0, 'end': 16.0},
            ],
        }
        with open(cls.spec_path, 'w') as f:
            json.dump(spec, f)

        cls.dir_work = os.path.join(cls.root, 'director_work')
        subprocess.run(
            [sys.executable, DIRECTOR_PY, '--spec', cls.spec_path, '--words', cls.words_path, '--out', cls.dir_work],
            check=True,
            capture_output=True,
            text=True,
        )
        cls.layout_path = os.path.join(cls.dir_work, 'layout.json')
        cls.cues_path = os.path.join(cls.dir_work, 'cues.json')
        cls.director_report_path = os.path.join(cls.dir_work, 'director_report.json')
        with open(cls.layout_path) as f:
            cls.layout = json.load(f)

        # Voice + SFX + mix WAV
        cls.voice_wav = os.path.join(cls.root, 'voice.wav')
        _make_voice_wav(cls.voice_wav, dur=DUR, sr=AUDIO_SR)
        cls.sfx_spec_path = os.path.join(cls.root, 'sfx.json')
        with open(cls.sfx_spec_path, 'w') as f:
            json.dump({
                'events': [{'t': 1.0, 'kind': 'tick', 'len': 0.25, 'gain_db': -26}],
                'pad': {'t0': 0.2, 't1': DUR, 'gain_db': -38, 'hz': [110, 164.8, 220]},
            }, f)
        cls.sfx_wav = os.path.join(cls.root, 'sfx.wav')
        subprocess.run(
            [sys.executable, SFX_PY, '--spec', cls.sfx_spec_path, '--dur', f'{DUR:.6f}', '--out', cls.sfx_wav],
            check=True,
            capture_output=True,
            text=True,
        )
        cls.mix_wav = os.path.join(cls.root, 'mix.wav')
        subprocess.run(
            [
                'ffmpeg', '-v', 'error', '-y', '-i', cls.voice_wav, '-i', cls.sfx_wav,
                '-filter_complex', '[0:a][1:a]amix=inputs=2:normalize=0:duration=first[m]',
                '-map', '[m]', '-c:a', 'pcm_s16le', cls.mix_wav,
            ],
            check=True,
        )

        # Graphics-only pass + deterministic back/front PNG passes + logo + provenance
        cls.gfx_mp4 = os.path.join(cls.root, 'gfx.mp4')
        _make_animated_gfx_mp4(cls.gfx_mp4, dur=DUR, fps=FPS)

        back_tpl = os.path.join(cls.root, 'back_tpl.png')
        _save_png(back_tpl, np.full((1080, 1920, 3), _kit_rgb('automatest', 'bgTop'), dtype=np.uint8))
        front_tpl = os.path.join(cls.root, 'front_tpl.png')
        # a real 48 px keyword pill, so the measured-glyph gate (slice F) sees text like a real front pass
        from test_qa_g2_gates import _render_keyword_pill_rgba
        front_img = _render_keyword_pill_rgba('Working Contract', 48, section='automatest', x=200, y=200)
        _save_png(front_tpl, front_img)

        cls.back_a = os.path.join(cls.root, 'back_a')
        cls.back_b = os.path.join(cls.root, 'back_b')
        cls.back_c0 = os.path.join(cls.root, 'back_c0')
        cls.back_c1 = os.path.join(cls.root, 'back_c1')
        cls.front_a = os.path.join(cls.root, 'front_a')
        cls.front_b = os.path.join(cls.root, 'front_b')
        cls.front_c0 = os.path.join(cls.root, 'front_c0')
        cls.front_c1 = os.path.join(cls.root, 'front_c1')
        for d in (cls.back_a, cls.back_b):
            _populate_linked_pngs(d, back_tpl, 0, N_FRAMES)
        _populate_linked_pngs(cls.back_c0, back_tpl, 0, SPLIT_FRAME + 1)
        _populate_linked_pngs(cls.back_c1, back_tpl, SPLIT_FRAME, N_FRAMES)
        for d in (cls.front_a, cls.front_b):
            _populate_linked_pngs(d, front_tpl, 0, N_FRAMES)
        _populate_linked_pngs(cls.front_c0, front_tpl, 0, SPLIT_FRAME + 1)
        _populate_linked_pngs(cls.front_c1, front_tpl, SPLIT_FRAME, N_FRAMES)

        cls.logo_sums = os.path.join(cls.root, 'logo.sha256')
        with open(LOGO_PATH, 'rb') as f:
            lh = hashlib.sha256(f.read()).hexdigest()
        with open(cls.logo_sums, 'w') as f:
            f.write(f'{lh}  chaosengine-lockup-dark.svg\n')

        cls.prov_pass = os.path.join(cls.root, 'prov_pass.json')
        with open(cls.prov_pass, 'w') as f:
            json.dump({
                'c2pa': {'ok': True},
                'metadata': {'ok': True},
                'watermark': {'ok': True},
                'no_visible_credit': {'ok': True},
                'verdict': 'PASS',
            }, f)

        # Build the two synthetic presenter videos from synthetic RGBA frames written under shot-work/
        cls.video_mouth_only = cls._render_synthetic_shot('mouth_only', mode='mouth_only')
        cls.video_idle_alive = cls._render_synthetic_shot('idle_alive', mode='idle_alive')

    @classmethod
    def _render_synthetic_shot(cls, name, mode):
        rgba_dir = os.path.join(cls.root, f'rgba_{name}')
        os.makedirs(rgba_dir, exist_ok=True)
        bg = _kit_rgb('automatest', 'bgBottom')
        accent = _kit_rgb('quantum', 'accent')
        base = np.full((1080, 1920, 3), bg, dtype=np.uint8)
        mx0, my0, mx1, my1 = PKG_MOUTH_BOX

        # Scale linear pixel amplitudes by 1/3 to match exact 1800x1440 proportions on our 600x480 test canvas
        if mode == 'idle_alive':
            motion = render_presenter.compute_idle_motion(
                n_frames=N_FRAMES,
                fps=FPS,
                t0=10.0,
                pivot=PKG_PIVOT,
                env=np.zeros(N_FRAMES, dtype=np.float64),
                seed=7,
                breath_amp=render_presenter.DEFAULT_BREATH_AMP / 3.0,
                nod_px=render_presenter.DEFAULT_NOD_PX / 3.0,
                drift_px=render_presenter.DEFAULT_DRIFT_PX / 3.0,
                tilt_deg=render_presenter.DEFAULT_TILT_DEG,
            )
        else:
            motion = None

        id_M = render_presenter.rigid_matrix(PKG_PIVOT[0], PKG_PIVOT[1], 0.0)
        id_B = render_presenter.body_matrix(0.0)

        # Precompute static mouth_X / mouth_D RGBA frames for mouth_only mode
        static_mouth_x = None
        static_mouth_d = None
        if mode == 'mouth_only':
            fr_x = render_presenter.composite_rigid_frame(
                cls.layers_f32,
                {'brow': 'brow_neutral', 'eye_lid': 'none', 'mouth': 'mouth_X'},
                id_M,
                id_B,
                PKG_W,
                PKG_H,
            )
            fr_d = render_presenter.composite_rigid_frame(
                cls.layers_f32,
                {'brow': 'brow_neutral', 'eye_lid': 'none', 'mouth': 'mouth_D'},
                id_M,
                id_B,
                PKG_W,
                PKG_H,
            )
            static_mouth_x = np.clip(fr_x[..., [2, 1, 0, 3]] * 255.0 + 0.5, 0, 255).astype(np.uint8)
            static_mouth_d = np.clip(fr_d[..., [2, 1, 0, 3]] * 255.0 + 0.5, 0, 255).astype(np.uint8)

        def frames():
            for f, fr in enumerate(cls.layout['frames']):
                if fr['visible'] and fr['box']:
                    if mode == 'mouth_only':
                        # Frozen body/head; ONLY mouth layer pixels inside mouth_box flap every frame
                        rgba = static_mouth_x if (f % 2 == 0) else static_mouth_d
                    else:
                        # Breathing + blinks + rigid head tilt/nod/drift; mouth stays closed (mouth_X)
                        bgra_f32 = render_presenter.composite_rigid_frame(
                            cls.layers_f32,
                            {'brow': 'brow_neutral', 'eye_lid': motion['lid'][f], 'mouth': 'mouth_X'},
                            motion['head_M'][f],
                            motion['body_M'][f],
                            PKG_W,
                            PKG_H,
                        )
                        rgba = np.clip(bgra_f32[..., [2, 1, 0, 3]] * 255.0 + 0.5, 0, 255).astype(np.uint8)

                    # Write sample synthetic RGBA frames to disk under shot-work/
                    if f % 60 == 0:
                        _save_png(os.path.join(rgba_dir, f'frame_{f:04d}.png'), rgba)

                    b = fr['box']
                    h = int(round(b['h']))
                    w = int(round(h * PKG_W / PKG_H))
                    resized = np.asarray(Image.fromarray(rgba, mode='RGBA').resize((w, h), resample=Image.BILINEAR))
                    img = _composite_rgba_over_rgb(
                        base,
                        resized,
                        int(round(b['cx'] - w / 2.0)),
                        int(round(b['bottom'] - h)),
                    )
                else:
                    img = base.copy()
                    x = (f * 13) % 1700
                    img[120:320, x:x + 180] = accent
                yield img

        video_only = os.path.join(cls.root, f'{name}_video.mp4')
        _encode_rgb_mp4(video_only, frames(), width=1920, height=1080, fps=FPS)
        muxed = os.path.join(cls.root, f'{name}.mp4')
        subprocess.run(
            [
                'ffmpeg', '-v', 'error', '-y', '-i', video_only, '-i', cls.mix_wav,
                '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '320k',
                '-shortest', '-movflags', '+faststart', muxed,
            ],
            check=True,
        )
        return muxed

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, 'root') and os.path.exists(cls.root):
            shutil.rmtree(cls.root)

    def _run_qa(self, case_name, video_path, avatar_pkg):
        out_dir = os.path.join(self.root, f'qa_{case_name}')
        if os.path.exists(out_dir):
            shutil.rmtree(out_dir)
        cmd = [
            sys.executable, QA_G2_PY,
            '--video', video_path,
            '--mix', self.mix_wav,
            '--voice', self.voice_wav,
            '--source-voice', self.voice_wav,
            '--layout', self.layout_path,
            '--cues', self.cues_path,
            '--director-report', self.director_report_path,
            '--sfx-spec', self.sfx_spec_path,
            '--back-a', self.back_a,
            '--back-b', self.back_b,
            '--front-a', self.front_a,
            '--front-b', self.front_b,
            '--back-chunks', self.back_c0, self.back_c1,
            '--front-chunks', self.front_c0, self.front_c1,
            '--gfx', self.gfx_mp4,
            '--provenance-report', self.prov_pass,
            '--logo', LOGO_PATH,
            '--logo-sums', self.logo_sums,
            '--licences', LICENCES_PATH,
            '--out', out_dir,
            '--t0', '10.0',
        ]
        if avatar_pkg is not None:
            cmd += ['--avatar-pkg', avatar_pkg]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        with open(os.path.join(out_dir, 'report.json')) as f:
            report = json.load(f)
        return proc.returncode, report, proc.stdout + proc.stderr

    def test_mouth_only_presenter_fails_new_gate(self):
        rc, report, log = self._run_qa('mouth_only', self.video_mouth_only, self.pkg_dir)
        self.assertEqual(rc, 1, f'mouth-only presenter should fail QA:\n{log}')
        self.assertTrue(report['gates']['avatar_unique_frames']['pass'], f'expected mouth flaps to pass avatar_unique_frames:\n{log}')
        self.assertFalse(report['gates']['avatar_idle_motion_outside_mouth']['pass'], f'mouth-only presenter must FAIL non-mouth idle gate:\n{log}')

    def test_breathing_and_blinks_presenter_passes_new_gate(self):
        rc, report, log = self._run_qa('idle_alive', self.video_idle_alive, self.pkg_dir)
        failed = {k: v for k, v in report['gates'].items() if not v['pass']}
        self.assertEqual(failed, {}, f'breathing+blinks presenter should pass all gates:\n{log}')
        self.assertEqual(rc, 0)
        self.assertTrue(report['gates']['avatar_idle_motion_outside_mouth']['pass'])
        self.assertTrue(report['gates']['avatar_unique_frames']['pass'])

    def test_masks_dir_fallback_and_missing_pkg_fail_closed(self):
        # Package with masks/mouth.png only still masks mouth and catches mouth-only presenter
        rc_mask, rep_mask, _ = self._run_qa('mask_only_fail', self.video_mouth_only, self.pkg_mask_only)
        self.assertEqual(rc_mask, 1)
        self.assertFalse(rep_mask['gates']['avatar_idle_motion_outside_mouth']['pass'])

        # Explicit missing package fails closed
        rc_miss, rep_miss, _ = self._run_qa('missing_pkg', self.video_idle_alive, os.path.join(self.root, 'no_such_pkg'))
        self.assertEqual(rc_miss, 1)
        self.assertFalse(rep_miss['gates']['avatar_idle_motion_outside_mouth']['pass'])


if __name__ == '__main__':
    unittest.main()
