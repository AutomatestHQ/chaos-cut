#!/usr/bin/env python3
"""CPU-only self-tests for qa_g2.py gates:
- exit code (0 only when all gates pass, 1 when any gate fails)
- near-static gate (freezedetect on graphics-only pass: n=0.001, d=0.5, span <= 1.5 s, total <= 3%)
- front-pass margins (>= 96 px bottom, >= 48 px left/right/top, no opaque RGB front pass)
- keyword facts gate (content words spoken in shot or 3 s pre-shot context)
- chunk determinism (differing chunk vs full-render hashes, including boundary conflicts)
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
from PIL import Image, ImageDraw, ImageFont

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.dirname(TESTS_DIR)
sys.path.insert(0, TEMPLATE_DIR)
import qa_g2  # noqa: E402
DIRECTOR_PY = os.path.join(TEMPLATE_DIR, 'director.py')
QA_G2_PY = os.path.join(TEMPLATE_DIR, 'qa_g2.py')
SFX_PY = os.path.join(TEMPLATE_DIR, 'sfx.py')
KIT_TSX_PATH = os.path.join(TEMPLATE_DIR, 'mc-launch', 'src', 'scenes', 'kit.tsx')
REVEAL_TSX_PATH = os.path.join(TEMPLATE_DIR, 'mc-launch', 'src', 'scenes', 'reveal.tsx')
with open(os.path.join(TEMPLATE_DIR, 'brand-kit.json')) as _bkf:
    BRAND_KIT = json.load(_bkf)
LOGO_PATH = os.path.join(TEMPLATE_DIR, 'mc-launch', 'src', 'assets', 'chaosengine-lockup-dark.svg')
LICENCES_PATH = os.path.join(TEMPLATE_DIR, 'licences.csv')
SCRATCH_ROOT = os.path.join(TEMPLATE_DIR, 'shot-work')

sys.path.insert(0, os.path.join(TEMPLATE_DIR, '..', '..', 'scripts'))
import house_standards  # noqa: E402

LUFS_TARGET = float(house_standards.get('loudness.integrated_lufs'))
AUDIO_SR = int(house_standards.get('qa_thresholds.audio_sample_rate_hz'))
FPS = 60
DUR = 6.0
N_FRAMES = int(DUR * FPS)  # 360 frames
SPLIT_FRAME = N_FRAMES // 2  # 180 (inclusive boundary)


def _kit_rgb(section, key):
    h = BRAND_KIT[section][key].lstrip('#')
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _find_sans_font():
    p = subprocess.run(['fc-match', '-f', '%{file}', 'sans:bold'], capture_output=True, text=True)
    if p.returncode == 0 and p.stdout.strip() and os.path.isfile(p.stdout.strip()):
        return p.stdout.strip()
    for cand in (
        '/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf',
        '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
        '/usr/share/fonts/truetype/freefont/FreeSansBold.ttf',
    ):
        if os.path.isfile(cand):
            return cand
    raise RuntimeError('No system TrueType sans font found for synthetic keyword pill fixture')


def _render_keyword_pill_rgba(text, font_size, section='automatest', x=200, y=200):
    img = Image.new('RGBA', (1920, 1080), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(_find_sans_font(), font_size)
    tb = draw.textbbox((0, 0), text, font=font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    pad_x, pad_y = 28, 14
    box = [x, y, x + tw + 2 * pad_x, y + th + 2 * pad_y]
    panel = _kit_rgb(section, 'panel') + (255,)
    accent = _kit_rgb(section, 'accent') + (255,)
    ink = _kit_rgb(section, 'ink') + (255,)
    draw.rounded_rectangle(box, radius=14, fill=panel, outline=accent, width=2)
    draw.text((x + pad_x - tb[0], y + pad_y - tb[1]), text, font=font, fill=ink)
    return np.asarray(img).copy()


def _save_png(path, arr_rgb_or_rgba):
    mode = 'RGBA' if arr_rgb_or_rgba.shape[2] == 4 else 'RGB'
    Image.fromarray(arr_rgb_or_rgba, mode=mode).save(path, compress_level=1)


def _load_png(path):
    with Image.open(path) as im:
        return np.asarray(im).copy()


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
    noise = rng.standard_normal(n) * 0.08
    sig = (
        0.35 * np.sin(2.0 * np.pi * 240.0 * t + 0.5 * np.sin(2.0 * np.pi * 3.1 * t))
        + 0.25 * np.sin(2.0 * np.pi * 510.0 * t + 0.4 * np.sin(2.0 * np.pi * 4.7 * t))
        + 0.15 * np.sin(2.0 * np.pi * 920.0 * t)
        + noise
    )
    stereo = np.stack([sig, sig], axis=1)
    _write_wav(path, stereo * 0.25, sr=sr)
    measured = _measure_lufs(path)
    gain = 10.0 ** ((LUFS_TARGET - measured) / 20.0)
    calibrated = stereo * 0.25 * gain
    pk = float(np.max(np.abs(calibrated)))
    if pk > 0.75:
        calibrated *= 0.75 / pk
    _write_wav(path, calibrated, sr=sr)


def _encode_raw_mp4(path, frames_iter, width=1920, height=1080, fps=FPS):
    proc = subprocess.Popen(
        [
            'ffmpeg', '-v', 'error', '-y',
            '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}', '-r', str(fps), '-i', '-',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '18', '-pix_fmt', 'yuv420p', '-r', str(fps),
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


def _make_animated_gfx_mp4(path, dur=DUR, fps=FPS, hold_range=None):
    """Card changes colour/panel every second with continuous motion across frames.
    If hold_range=(start_s, end_s) is set, freeze frames inside that interval."""
    w, h = 640, 360
    n = int(round(dur * fps))
    palette = [
        _kit_rgb('automatest', 'bgTop'),
        _kit_rgb('automatest', 'bgBottom'),
        _kit_rgb('automatest', 'grid'),
        _kit_rgb('quantum', 'bgTop'),
        _kit_rgb('quantum', 'grid'),
        _kit_rgb('quantum', 'danger'),
    ]
    accent = _kit_rgb('automatest', 'accent')
    ink = _kit_rgb('automatest', 'ink')
    held_frame = None

    def gen():
        nonlocal held_frame
        for f in range(n):
            t = f / fps
            if hold_range is not None and hold_range[0] <= t < hold_range[1]:
                if held_frame is None:
                    held_frame = np.full((h, w, 3), palette[0], dtype=np.uint8)
                yield held_frame
                continue
            card_idx = int(t) % len(palette)
            img = np.full((h, w, 3), palette[card_idx], dtype=np.uint8)
            x = int((f * 9) % (w - 140))
            img[40:h - 40, x:x + 140] = accent
            cx = 20 + card_idx * 40
            img[120:240, cx:cx + 120] = ink
            yield img

    _encode_raw_mp4(path, gen(), width=w, height=h, fps=fps)


def _make_static_gfx_mp4(path, dur=DUR, fps=FPS):
    w, h = 640, 360
    n = int(round(dur * fps))
    frame = np.full((h, w, 3), _kit_rgb('automatest', 'bgTop'), dtype=np.uint8)
    frame[90:270, 120:520] = _kit_rgb('automatest', 'accent')
    _encode_raw_mp4(path, (frame for _ in range(n)), width=w, height=h, fps=fps)


class QaG2GatesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.makedirs(SCRATCH_ROOT, exist_ok=True)
        cls.root = os.path.join(SCRATCH_ROOT, f'qa-g2-selftest-{os.getpid()}')
        if os.path.exists(cls.root):
            shutil.rmtree(cls.root)
        os.makedirs(cls.root, exist_ok=True)

        # 1. Words + spec -> director.py produces layout.json, cues.json, director_report.json.
        cls.words_path = os.path.join(cls.root, 'words.json')
        words = [{
            'words': [
                {'w': 'ancient', 's': 5.0, 'e': 5.4},    # > 3 s before t0=10.0
                {'w': 'portable', 's': 8.2, 'e': 8.6},   # within 3 s pre-shot context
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

        # 6.0 s shot (10.0..16.0): S3 2.0 s (33.3% >= 25%), S1 2.0 s + S2 2.0 s (66.7% >= 55%).
        cls.spec_path = os.path.join(cls.root, 'spec.json')
        spec = {
            'id': 'qa_selftest',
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
            layout = json.load(f)

        # 2. Voice + SFX + mix WAV.
        cls.voice_wav = os.path.join(cls.root, 'voice.wav')
        _make_voice_wav(cls.voice_wav, dur=DUR, sr=AUDIO_SR)

        cls.sfx_spec_path = os.path.join(cls.root, 'sfx.json')
        sfx_spec = {
            'events': [
                {'t': 1.0, 'kind': 'tick', 'len': 0.25, 'gain_db': -26},
            ],
            'pad': {'t0': 0.2, 't1': DUR, 'gain_db': -38, 'hz': [110, 164.8, 220]},
        }
        with open(cls.sfx_spec_path, 'w') as f:
            json.dump(sfx_spec, f)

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

        # 3. 1920x1080 60 fps CFR video with unique per-frame avatar pixels and clean lower-left corner.
        video_only = os.path.join(cls.root, 'video_only.mp4')
        bg = _kit_rgb('automatest', 'bgBottom')
        accent = _kit_rgb('quantum', 'accent')
        ink = _kit_rgb('quantum', 'ink')

        def main_frames():
            base = np.full((1080, 1920, 3), bg, dtype=np.uint8)
            for f, fr in enumerate(layout['frames']):
                img = base.copy()
                if fr['visible'] and fr['box']:
                    b = fr['box']
                    h = int(b['h'])
                    w = int(h * 1.25)
                    x0 = max(int(b['cx'] - w / 2), 0)
                    y0 = max(int(b['bottom'] - h), 0)
                    dx = (f * 7) % max(w - 100, 1)
                    dy = (f * 5) % max(h - 100, 1)
                    img[y0 + dy:y0 + dy + 90, x0 + dx:x0 + dx + 90] = accent
                    img[y0 + 20:y0 + 60, x0 + 20:x0 + 60] = ink
                else:
                    x = (f * 13) % 1700
                    img[120:320, x:x + 180] = accent
                yield img

        _encode_raw_mp4(video_only, main_frames(), width=1920, height=1080, fps=FPS)
        cls.video_mp4 = os.path.join(cls.root, 'shot.mp4')
        subprocess.run(
            [
                'ffmpeg', '-v', 'error', '-y', '-i', video_only, '-i', cls.mix_wav,
                '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '320k',
                '-shortest', '-movflags', '+faststart', cls.video_mp4,
            ],
            check=True,
        )

        # 4. Graphics-only pass (animated card changing every second -> PASS) + negative fixtures.
        cls.gfx_pass_mp4 = os.path.join(cls.root, 'gfx_pass.mp4')
        _make_animated_gfx_mp4(cls.gfx_pass_mp4, dur=DUR, fps=FPS)

        cls.gfx_static_5s_mp4 = os.path.join(cls.root, 'gfx_static_5s.mp4')
        _make_animated_gfx_mp4(cls.gfx_static_5s_mp4, dur=DUR, fps=FPS, hold_range=(0.5, 5.6))

        cls.gfx_static_full_mp4 = os.path.join(cls.root, 'gfx_static_full.mp4')
        _make_static_gfx_mp4(cls.gfx_static_full_mp4, dur=DUR, fps=FPS)

        cls.gfx_total_freeze_mp4 = os.path.join(cls.root, 'gfx_total_freeze.mp4')
        # 1.0 s freeze inside 6.0 s clip -> span <= 4 s, total ~16.7% > 3%.
        _make_animated_gfx_mp4(cls.gfx_total_freeze_mp4, dur=DUR, fps=FPS, hold_range=(2.0, 3.0))

        # 5. Deterministic back & front PNG passes + inclusive chunk splits (0..180, 180..359).
        back_tpl = os.path.join(cls.root, 'back_tpl.png')
        back_img = np.full((1080, 1920, 3), _kit_rgb('automatest', 'bgTop'), dtype=np.uint8)
        _save_png(back_tpl, back_img)

        front_tpl = os.path.join(cls.root, 'front_tpl.png')
        front_img = _render_keyword_pill_rgba('Working Contract', 48, section='automatest', x=200, y=200)
        _save_png(front_tpl, front_img)
        cls.back_tpl = back_tpl
        cls.front_tpl = front_tpl

        cls.back_a = os.path.join(cls.root, 'pass_back_a')
        cls.back_b = os.path.join(cls.root, 'pass_back_b')
        cls.back_c0 = os.path.join(cls.root, 'pass_back_c0')
        cls.back_c1 = os.path.join(cls.root, 'pass_back_c1')
        cls.front_a = os.path.join(cls.root, 'pass_front_a')
        cls.front_b = os.path.join(cls.root, 'pass_front_b')
        cls.front_c0 = os.path.join(cls.root, 'pass_front_c0')
        cls.front_c1 = os.path.join(cls.root, 'pass_front_c1')

        for d in (cls.back_a, cls.back_b):
            _populate_linked_pngs(d, back_tpl, 0, N_FRAMES)
        _populate_linked_pngs(cls.back_c0, back_tpl, 0, SPLIT_FRAME + 1)
        _populate_linked_pngs(cls.back_c1, back_tpl, SPLIT_FRAME, N_FRAMES)

        for d in (cls.front_a, cls.front_b):
            _populate_linked_pngs(d, front_tpl, 0, N_FRAMES)
        _populate_linked_pngs(cls.front_c0, front_tpl, 0, SPLIT_FRAME + 1)
        _populate_linked_pngs(cls.front_c1, front_tpl, SPLIT_FRAME, N_FRAMES)

        # 6. Logo checksum + passing provenance report.
        cls.logo_sums = os.path.join(cls.root, 'logo.sha256')
        with open(LOGO_PATH, 'rb') as f:
            logo_hash = hashlib.sha256(f.read()).hexdigest()
        with open(cls.logo_sums, 'w') as f:
            f.write(f'{logo_hash}  chaosengine-lockup-dark.svg\n')

        cls.prov_pass = os.path.join(cls.root, 'provenance_pass.json')
        with open(cls.prov_pass, 'w') as f:
            json.dump({
                'c2pa': {'ok': True},
                'metadata': {'ok': True},
                'watermark': {'ok': True},
                'no_visible_credit': {'ok': True},
                'verdict': 'PASS',
            }, f)

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, 'root') and os.path.exists(cls.root):
            shutil.rmtree(cls.root)

    def _run_qa(self, case_name, overrides=None, extra_args=None):
        report_dir = os.path.join(self.root, f'qa_case_{case_name}')
        if os.path.exists(report_dir):
            shutil.rmtree(report_dir)
        cfg = {
            'video': self.video_mp4,
            'mix': self.mix_wav,
            'voice': self.voice_wav,
            'source_voice': self.voice_wav,
            'layout': self.layout_path,
            'cues': self.cues_path,
            'director_report': self.director_report_path,
            'sfx_spec': self.sfx_spec_path,
            'back_a': self.back_a,
            'back_b': self.back_b,
            'front_a': self.front_a,
            'front_b': self.front_b,
            'back_chunks': [self.back_c0, self.back_c1],
            'front_chunks': [self.front_c0, self.front_c1],
            'gfx': self.gfx_pass_mp4,
            'provenance_report': self.prov_pass,
            'logo': LOGO_PATH,
            'logo_sums': self.logo_sums,
            'licences': LICENCES_PATH,
            't0': '10.0',
        }
        if overrides:
            cfg.update(overrides)
        cmd = [
            sys.executable, QA_G2_PY,
            '--video', cfg['video'],
            '--mix', cfg['mix'],
            '--voice', cfg['voice'],
            '--source-voice', cfg['source_voice'],
            '--layout', cfg['layout'],
            '--cues', cfg['cues'],
            '--director-report', cfg['director_report'],
            '--sfx-spec', cfg['sfx_spec'],
            '--back-a', cfg['back_a'],
            '--back-b', cfg['back_b'],
            '--front-a', cfg['front_a'],
            '--front-b', cfg['front_b'],
            '--gfx', cfg['gfx'],
            '--logo', cfg['logo'],
            '--logo-sums', cfg['logo_sums'],
            '--licences', cfg['licences'],
            '--out', report_dir,
            '--t0', str(cfg['t0']),
        ]
        if cfg['back_chunks']:
            cmd += ['--back-chunks'] + list(cfg['back_chunks'])
        if cfg['front_chunks']:
            cmd += ['--front-chunks'] + list(cfg['front_chunks'])
        if cfg['provenance_report']:
            cmd += ['--provenance-report', cfg['provenance_report']]
        if 'brand_kit' in cfg:
            cmd += ['--brand-kit', cfg['brand_kit']]
        if 'kit_source' in cfg:
            cmd += ['--kit-source', cfg['kit_source']]
        if 'reveal_source' in cfg:
            cmd += ['--reveal-source', cfg['reveal_source']]
        if extra_args:
            cmd += list(extra_args)
        proc = subprocess.run(cmd, capture_output=True, text=True)
        with open(os.path.join(report_dir, 'report.json')) as f:
            report = json.load(f)
        return proc.returncode, report, proc.stdout + proc.stderr

    def _clone_pass_with_bad_frame(self, name, template_png, bad_frame_idx, img_array):
        d = os.path.join(self.root, f'mut_{name}')
        if os.path.exists(d):
            shutil.rmtree(d)
        _populate_linked_pngs(d, template_png, 0, N_FRAMES)
        target = os.path.join(d, f'{bad_frame_idx:06d}.png')
        os.remove(target)
        _save_png(target, img_array)
        return d

    # --- 1. qa_g2 exit code (PASS = 0, any FAIL = 1)
    def test_baseline_all_gates_pass_exit_0(self):
        rc, report, log = self._run_qa('baseline_pass')
        failed = {k: v for k, v in report['gates'].items() if not v['pass']}
        self.assertEqual(failed, {}, f'unexpected failures:\n{log}')
        self.assertEqual(rc, 0)
        self.assertEqual(report['verdict'], 'PASS')

    def test_any_single_gate_fail_exits_1(self):
        rc, report, _ = self._run_qa('any_fail_gfx', {'gfx': self.gfx_static_5s_mp4})
        self.assertEqual(rc, 1)
        self.assertEqual(report['verdict'], 'FAIL')

    def test_missing_provenance_report_is_not_a_gate(self):
        """Owner decision 2026-12-15 09:52: the provenance stamp is never a gate."""
        rc, report, _ = self._run_qa('missing_prov', {'provenance_report': ''})
        self.assertNotIn('hidden_provenance_markers', report['gates'])
        self.assertEqual(rc, 0)

    # --- 2. near-static gate (freezedetect on graphics-only pass)
    def test_near_static_5s_static_span_fails(self):
        rc, report, _ = self._run_qa('gfx_5s_freeze', {'gfx': self.gfx_static_5s_mp4})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['near_static_gfx_no_frozen_span_gt_1_5s']['pass'])
        self.assertFalse(report['gates']['near_static_gfx_frozen_total_le_3pct']['pass'])

    def test_near_static_full_static_card_fails(self):
        rc, report, _ = self._run_qa('gfx_full_static', {'gfx': self.gfx_static_full_mp4})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['near_static_gfx_no_frozen_span_gt_1_5s']['pass'])
        self.assertFalse(report['gates']['near_static_gfx_frozen_total_le_3pct']['pass'])

    def test_near_static_total_gt_3pct_with_short_span_fails(self):
        rc, report, _ = self._run_qa('gfx_total_gt_3pct', {'gfx': self.gfx_total_freeze_mp4})
        self.assertEqual(rc, 1)
        self.assertTrue(report['gates']['near_static_gfx_no_frozen_span_gt_1_5s']['pass'])
        self.assertFalse(report['gates']['near_static_gfx_frozen_total_le_3pct']['pass'])

    def test_near_static_missing_gfx_fails(self):
        missing = os.path.join(self.root, 'does_not_exist.mp4')
        rc, report, _ = self._run_qa('gfx_missing', {'gfx': missing})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['near_static_gfx_no_frozen_span_gt_1_5s']['pass'])
        self.assertFalse(report['gates']['near_static_gfx_frozen_total_le_3pct']['pass'])

    # --- 3. front-pass margins (>= 96 px bottom, >= 48 px left/right/top)
    def test_front_margin_bottom_lt_96px_fails(self):
        bad = np.zeros((1080, 1920, 4), dtype=np.uint8)
        bad[950:990, 400:600, :3] = _kit_rgb('automatest', 'ink')
        bad[950:990, 400:600, 3] = 255  # lowest row 989 -> bottom margin 90 px < 96 px
        fa = self._clone_pass_with_bad_frame('front_bottom', self.front_tpl, 12, bad)
        rc, report, _ = self._run_qa('front_bottom', {'front_a': fa})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['front_bottom_margin_ge_96px']['pass'])
        self.assertTrue(report['gates']['front_side_top_margin_ge_48px']['pass'])

    def test_front_margin_top_lt_48px_fails(self):
        bad = np.zeros((1080, 1920, 4), dtype=np.uint8)
        bad[30:120, 400:600, :3] = _kit_rgb('automatest', 'ink')
        bad[30:120, 400:600, 3] = 255  # top row 30 < 48
        fa = self._clone_pass_with_bad_frame('front_top', self.front_tpl, 12, bad)
        rc, report, _ = self._run_qa('front_top', {'front_a': fa})
        self.assertEqual(rc, 1)
        self.assertTrue(report['gates']['front_bottom_margin_ge_96px']['pass'])
        self.assertFalse(report['gates']['front_side_top_margin_ge_48px']['pass'])

    def test_front_margin_left_lt_48px_fails(self):
        bad = np.zeros((1080, 1920, 4), dtype=np.uint8)
        bad[200:320, 30:150, :3] = _kit_rgb('automatest', 'ink')
        bad[200:320, 30:150, 3] = 255  # left col 30 < 48
        fa = self._clone_pass_with_bad_frame('front_left', self.front_tpl, 12, bad)
        rc, report, _ = self._run_qa('front_left', {'front_a': fa})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['front_side_top_margin_ge_48px']['pass'])

    def test_front_margin_right_lt_48px_fails(self):
        bad = np.zeros((1080, 1920, 4), dtype=np.uint8)
        bad[200:320, 1800:1890, :3] = _kit_rgb('automatest', 'ink')
        bad[200:320, 1800:1890, 3] = 255  # right col 1889 -> margin 30 < 48
        fa = self._clone_pass_with_bad_frame('front_right', self.front_tpl, 12, bad)
        rc, report, _ = self._run_qa('front_right', {'front_a': fa})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['front_side_top_margin_ge_48px']['pass'])

    def test_front_pass_opaque_rgb_no_alpha_fails(self):
        opaque_rgb = np.full((1080, 1920, 3), _kit_rgb('automatest', 'bgTop'), dtype=np.uint8)
        fa = self._clone_pass_with_bad_frame('front_opaque', self.front_tpl, 5, opaque_rgb)
        rc, report, _ = self._run_qa('front_opaque', {'front_a': fa})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['front_bottom_margin_ge_96px']['pass'])
        self.assertFalse(report['gates']['front_side_top_margin_ge_48px']['pass'])

    # --- 4. keyword facts gate
    def test_keyword_not_spoken_in_shot_or_context_fails(self):
        with open(self.cues_path) as f:
            bad_cues = json.load(f)
        bad_cues['keywords'] = [
            {'text': 'working blockchain', 'start': 2.0, 'end': 4.0},
        ]
        cues_file = os.path.join(self.root, 'cues_unspoken.json')
        with open(cues_file, 'w') as f:
            json.dump(bad_cues, f)
        rc, report, _ = self._run_qa('kw_unspoken', {'cues': cues_file})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['keyword_facts_match_spoken_words']['pass'])

    def test_keyword_outside_3s_context_window_fails(self):
        with open(self.cues_path) as f:
            bad_cues = json.load(f)
        bad_cues['context_words'] = [{'w': 'ancient', 's': -5.0, 'e': -4.6}]
        bad_cues['keywords'] = [
            {'text': 'ancient contract', 'start': 2.0, 'end': 4.0},
        ]
        cues_file = os.path.join(self.root, 'cues_old_ctx.json')
        with open(cues_file, 'w') as f:
            json.dump(bad_cues, f)
        rc, report, _ = self._run_qa('kw_old_ctx', {'cues': cues_file})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['keyword_facts_match_spoken_words']['pass'])

    def test_keyword_short_unspoken_prefix_fails(self):
        with open(self.cues_path) as f:
            bad_cues = json.load(f)
        bad_cues['keywords'] = [
            {'text': 'co contract', 'start': 2.0, 'end': 4.0},
        ]
        cues_file = os.path.join(self.root, 'cues_short_prefix.json')
        with open(cues_file, 'w') as f:
            json.dump(bad_cues, f)
        rc, report, _ = self._run_qa('kw_short_prefix', {'cues': cues_file})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['keyword_facts_match_spoken_words']['pass'])

    # --- 5. chunk determinism
    def test_chunk_mismatch_in_back_chunk_fails(self):
        bad_c1 = os.path.join(self.root, 'mut_back_c1')
        if os.path.exists(bad_c1):
            shutil.rmtree(bad_c1)
        _populate_linked_pngs(bad_c1, self.back_tpl, SPLIT_FRAME, N_FRAMES)
        altered = _load_png(self.back_tpl)
        altered[0, 0] = (altered[0, 0].astype(np.int16) + 20) % 256
        target = os.path.join(bad_c1, f'{SPLIT_FRAME + 10:06d}.png')
        os.remove(target)
        _save_png(target, altered)

        rc, report, _ = self._run_qa('chunk_back_diff', {'back_chunks': [self.back_c0, bad_c1]})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['motion_canvas_back_chunk_render_deterministic']['pass'])
        self.assertTrue(report['gates']['motion_canvas_back_deterministic']['pass'])

    def test_chunk_mismatch_in_front_chunk_fails(self):
        bad_fc0 = os.path.join(self.root, 'mut_front_c0')
        if os.path.exists(bad_fc0):
            shutil.rmtree(bad_fc0)
        _populate_linked_pngs(bad_fc0, self.front_tpl, 0, SPLIT_FRAME + 1)
        altered = _load_png(self.front_tpl)
        altered[250, 250, 0] = (int(altered[250, 250, 0]) + 40) % 256
        target = os.path.join(bad_fc0, '000010.png')
        os.remove(target)
        _save_png(target, altered)

        rc, report, _ = self._run_qa('chunk_front_diff', {'front_chunks': [bad_fc0, self.front_c1]})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['motion_canvas_front_chunk_render_deterministic']['pass'])

    def test_chunk_boundary_frame_conflict_fails(self):
        # Corrupt the inclusive boundary frame ONLY in chunk 0; chunk 1 still matches full render.
        bad_c0 = os.path.join(self.root, 'mut_back_boundary_c0')
        if os.path.exists(bad_c0):
            shutil.rmtree(bad_c0)
        _populate_linked_pngs(bad_c0, self.back_tpl, 0, SPLIT_FRAME + 1)
        altered = _load_png(self.back_tpl)
        altered[10, 10] = (altered[10, 10].astype(np.int16) + 33) % 256
        target = os.path.join(bad_c0, f'{SPLIT_FRAME:06d}.png')
        os.remove(target)
        _save_png(target, altered)

        rc, report, _ = self._run_qa('chunk_boundary_conflict', {'back_chunks': [bad_c0, self.back_c1]})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['motion_canvas_back_chunk_render_deterministic']['pass'])

    def test_chunk_missing_chunks_fails(self):
        rc, report, _ = self._run_qa('chunk_missing', {'back_chunks': []})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['motion_canvas_back_chunk_render_deterministic']['pass'])

    # --- 6. New plan gates: hosting >= 40%, S1 <= 35%, pacing override / --full-render
    def _build_layout_for_states(self, name, states, pacing_gates=True, excerpt=False):
        spec_file = os.path.join(self.root, f'spec_{name}.json')
        out_dir = os.path.join(self.root, f'dir_{name}')
        spec = {
            'id': name,
            't0': 10.0,
            't1': 16.0,
            'fps': FPS,
            'pacing_gates': pacing_gates,
            'excerpt': excerpt,
            'states': states,
            'keywords': [
                {'text': 'working contract', 'start': 12.0, 'end': 14.0},
                {'text': 'portable agents', 'start': 14.0, 'end': 16.0},
            ],
        }
        with open(spec_file, 'w') as f:
            json.dump(spec, f)
        subprocess.run(
            [sys.executable, DIRECTOR_PY, '--spec', spec_file, '--words', self.words_path, '--out', out_dir],
            capture_output=True,
            text=True,
        )
        return (
            os.path.join(out_dir, 'layout.json'),
            os.path.join(out_dir, 'cues.json'),
            os.path.join(out_dir, 'director_report.json'),
        )

    def test_hosting_below_40pct_fails_in_qa_g2(self):
        # S3 2.0 s (33.3%), S4 2.5 s (41.7% corner), S2 1.5 s (25.0% hosting < 40%). Presenter = 66.7% >= 55%.
        lay, cues, dr = self._build_layout_for_states(
            'hosting_fail',
            [
                {'id': 'B1', 'state': 'S3', 'world': 'automatest', 'start': 10.0},
                {'id': 'B2', 'state': 'S4', 'world': 'quantum', 'start': 12.0},
                {'id': 'B3', 'state': 'S2', 'world': 'quantum', 'start': 14.5},
            ],
        )
        rc, report, _ = self._run_qa('hosting_fail', {'layout': lay, 'cues': cues, 'director_report': dr})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['hosting_ge_40pct']['pass'])
        self.assertTrue(report['gates']['presenter_on_screen_ge_55pct']['pass'])
        self.assertTrue(report['gates']['s1_le_35pct']['pass'])

    def test_s1_above_35pct_fails_in_qa_g2(self):
        # S3 2.0 s (33.3%), S1 2.5 s (41.7% > 35%), S2 1.5 s (25.0%). Hosting = 66.7% >= 40%.
        lay, cues, dr = self._build_layout_for_states(
            's1_fail',
            [
                {'id': 'B1', 'state': 'S3', 'world': 'automatest', 'start': 10.0},
                {'id': 'B2', 'state': 'S1', 'world': 'quantum', 'start': 12.0},
                {'id': 'B3', 'state': 'S2', 'world': 'quantum', 'start': 14.5},
            ],
        )
        rc, report, _ = self._run_qa('s1_fail', {'layout': lay, 'cues': cues, 'director_report': dr})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['s1_le_35pct']['pass'])
        self.assertTrue(report['gates']['hosting_ge_40pct']['pass'])

    def test_full_render_refuses_excerpt_in_qa_g2(self):
        lay, cues, dr = self._build_layout_for_states(
            'excerpt_full_refuse',
            [
                {'id': 'B1', 'state': 'S3', 'world': 'automatest', 'start': 10.0},
                {'id': 'B2', 'state': 'S1', 'world': 'quantum', 'start': 12.0},
                {'id': 'B3', 'state': 'S2', 'world': 'quantum', 'start': 14.0},
            ],
            pacing_gates=False,
            excerpt=True,
        )
        # Allowed without --full-render:
        rc_ok, rep_ok, log_ok = self._run_qa('excerpt_allowed', {'layout': lay, 'cues': cues, 'director_report': dr})
        self.assertEqual(rc_ok, 0, log_ok)
        self.assertTrue(rep_ok['gates']['pacing_override_only_for_excerpts']['pass'])
        # Refused with --full-render:
        rc_bad, rep_bad, _ = self._run_qa(
            'excerpt_full_render_fail',
            {'layout': lay, 'cues': cues, 'director_report': dr},
            extra_args=['--full-render'],
        )
        self.assertEqual(rc_bad, 1)
        self.assertFalse(rep_bad['gates']['pacing_override_only_for_excerpts']['pass'])

    # --- 7. Measured keyword glyph height (>= 40 px font, >= 0.68 * 40 px glyph)
    def test_keyword_glyph_24px_synthetic_front_png_fails(self):
        # Replace front-pass frame at first keyword mid frame (f=180) with a 24 px keyword pill.
        small_pill = _render_keyword_pill_rgba('Working Contract', 24, section='automatest', x=200, y=200)
        fa = self._clone_pass_with_bad_frame('front_24px', self.front_tpl, 180, small_pill)
        rc, report, _ = self._run_qa('kw_glyph_24px', {'front_a': fa})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['keyword_glyph_ge_40px']['pass'])

    # --- 8. Fixture-driven end-to-end failing tests: SFX density, contrast, logo filter
    def test_sfx_density_4_hits_in_5s_fails_in_qa_g2(self):
        bad_sfx = os.path.join(self.root, 'sfx_4hits.json')
        with open(bad_sfx, 'w') as f:
            json.dump({
                'events': [
                    {'t': 0.5, 'kind': 'tick', 'len': 0.2, 'gain_db': -26},
                    {'t': 1.5, 'kind': 'tick', 'len': 0.2, 'gain_db': -26},
                    {'t': 2.5, 'kind': 'tick', 'len': 0.2, 'gain_db': -26},
                    {'t': 3.5, 'kind': 'tick', 'len': 0.2, 'gain_db': -26},
                ],
                'pad': {'t0': 0.2, 't1': DUR, 'gain_db': -38, 'hz': [110, 164.8, 220]},
            }, f)
        rc, report, _ = self._run_qa('sfx_4hits', {'sfx_spec': bad_sfx})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['sfx_le_3_per_5s']['pass'])

    def test_contrast_below_4_5_fixture_brand_kit_fails_in_qa_g2(self):
        # Build fixture brand kit from real brand-kit.json (no hex colour literals) with a low-contrast pair.
        bad_bk = json.loads(json.dumps(BRAND_KIT))
        bad_bk['contrast_pairs']['low contrast pair'] = ['automatest.bgTop', 'automatest.bgBottom']
        bk_path = os.path.join(self.root, 'brand_kit_low_contrast.json')
        with open(bk_path, 'w') as f:
            json.dump(bad_bk, f)
        rc, report, _ = self._run_qa('low_contrast', {'brand_kit': bk_path})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['contrast_ge_4.5']['pass'])

    def test_logo_svg_with_filter_fails_in_qa_g2(self):
        with open(LOGO_PATH, encoding='utf-8') as f:
            svg = f.read()
        glow_svg = svg.replace('</svg>', '<defs><filter id="glow"><feGaussianBlur stdDeviation="8"/></filter></defs></svg>')
        svg_path = os.path.join(self.root, 'lockup_glow.svg')
        with open(svg_path, 'w', encoding='utf-8') as f:
            f.write(glow_svg)
        h = hashlib.sha256(glow_svg.encode('utf-8')).hexdigest()
        sums_path = os.path.join(self.root, 'logo_glow.sha256')
        with open(sums_path, 'w', encoding='utf-8') as f:
            f.write(f'{h}  lockup_glow.svg\n')
        rc, report, _ = self._run_qa('logo_glow', {'logo': svg_path, 'logo_sums': sums_path})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['logo_flat_no_glow']['pass'])

    # --- 9. Secondary gate negative tests (fps/frames, voice offset, music headroom, logo hash, licences, presenter bounds, no-visible-credit)
    def test_wrong_fps_and_frame_count_fails_in_qa_g2(self):
        bad_mp4 = os.path.join(self.root, 'fps30.mp4')
        subprocess.run(
            ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', self.video_mp4, '-r', '30',
             '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '18', '-pix_fmt', 'yuv420p',
             '-c:a', 'copy', bad_mp4],
            check=True,
        )
        rc, report, _ = self._run_qa('bad_fps30', {'video': bad_mp4})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['fps_60_cfr']['pass'])
        self.assertFalse(report['gates']['frame_count_equals_layout']['pass'])

    def test_voice_offset_over_10ms_fails_in_qa_g2(self):
        with wave.open(self.voice_wav, 'rb') as wf:
            sr = wf.getframerate()
            pcm = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).reshape(-1, 2)
        shift = int(round(0.050 * sr))  # 50 ms > 10 ms gate
        shifted = np.vstack([np.zeros((shift, 2), dtype=np.int16), pcm[:-shift]])
        shifted_wav = os.path.join(self.root, 'voice_shifted_50ms.wav')
        with wave.open(shifted_wav, 'wb') as wf:
            wf.setnchannels(2); wf.setsampwidth(2); wf.setframerate(sr)
            wf.writeframes(shifted.tobytes())
        rc, report, _ = self._run_qa('voice_offset_50ms', {'source_voice': shifted_wav})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['voice_offset_le_10ms']['pass'])

    def test_loud_pad_under_15lu_headroom_fails_in_qa_g2(self):
        loud_sfx = os.path.join(self.root, 'sfx_loud_pad.json')
        with open(loud_sfx, 'w') as f:
            json.dump({
                'events': [{'t': 0.5, 'kind': 'tick', 'len': 0.2, 'gain_db': -26}],
                'pad': {'t0': 0.0, 't1': DUR, 'gain_db': -10, 'hz': [110, 164.8, 220]},
            }, f)
        rc, report, _ = self._run_qa('loud_pad', {'sfx_spec': loud_sfx})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['music_ge_15LU_under_voice']['pass'])

    def test_logo_hash_mismatch_fails_in_qa_g2(self):
        bad_sums = os.path.join(self.root, 'bad_logo.sha256')
        with open(bad_sums, 'w') as f:
            f.write('0' * 64 + '  chaosengine-lockup-dark.svg\n')
        rc, report, _ = self._run_qa('bad_logo_hash', {'logo_sums': bad_sums})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['official_logo_hash']['pass'])

    def test_short_licence_log_fails_in_qa_g2(self):
        short_csv = os.path.join(self.root, 'short_licences.csv')
        with open(short_csv, 'w') as f:
            f.write('asset,licence\n')
        rc, report, _ = self._run_qa('short_licences', {'licences': short_csv})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['licence_log_present']['pass'])

    def test_presenter_outside_frame_fails_in_qa_g2(self):
        with open(self.layout_path) as f:
            lay = json.load(f)
        for fr in lay['frames']:
            if fr.get('visible') and fr.get('box'):
                fr['box']['cx'] = 1900.0
                break
        bad_lay = os.path.join(self.root, 'layout_oob.json')
        with open(bad_lay, 'w') as f:
            json.dump(lay, f)
        rc, report, _ = self._run_qa('presenter_oob', {'layout': bad_lay})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['presenter_inside_frame']['pass'])

    def test_visible_credit_pill_in_video_fails_in_qa_g2(self):
        credit_png = os.path.join(TEMPLATE_DIR, 'qa', 'credit_template.png')
        self.assertTrue(os.path.isfile(credit_png), credit_png)
        bad_mp4 = os.path.join(self.root, 'video_with_credit.mp4')
        subprocess.run(
            ['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', self.video_mp4, '-i', credit_png,
             '-filter_complex', '[0:v][1:v]overlay=20:990',
             '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '14', '-pix_fmt', 'yuv420p',
             '-c:a', 'copy', bad_mp4],
            check=True,
        )
        rc, report, _ = self._run_qa('visible_credit_pill', {'video': bad_mp4})
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['no_visible_credit_pixels']['pass'])


class QaG2GateFunctionsTest(unittest.TestCase):
    """Fast direct tests for refactored qa_g2.py gate functions on synthetic fixtures."""

    def setUp(self):
        os.makedirs(SCRATCH_ROOT, exist_ok=True)
        self.work = os.path.join(SCRATCH_ROOT, f'qa-fn-test-{os.getpid()}-{self._testMethodName}')
        if os.path.exists(self.work):
            shutil.rmtree(self.work)
        os.makedirs(self.work, exist_ok=True)

    def tearDown(self):
        if os.path.exists(self.work):
            shutil.rmtree(self.work)

    def test_sfx_density_4_hits_in_5s_fails_and_3_passes(self):
        ok3, _, mx3 = qa_g2.check_sfx_density({'events': [{'t': 0.5}, {'t': 2.0}, {'t': 4.0}]}, 10.0)
        self.assertTrue(ok3)
        self.assertEqual(mx3, 3)

        ok4, _, mx4 = qa_g2.check_sfx_density({'events': [{'t': 0.5}, {'t': 1.5}, {'t': 2.5}, {'t': 3.5}]}, 10.0)
        self.assertFalse(ok4)
        self.assertEqual(mx4, 4)

    def test_keyword_6_words_and_too_short_fail(self):
        ok_good, _ = qa_g2.check_keywords_words_and_duration([{'text': 'one two three', 'start': 0.0, 'end': 2.0}])
        self.assertTrue(ok_good)

        ok_6w, bad_6w = qa_g2.check_keywords_words_and_duration([
            {'text': 'one two three four five six', 'start': 0.0, 'end': 5.0},
        ])
        self.assertFalse(ok_6w)
        self.assertIn('one two three four five six', bad_6w)

        # 2 words require >= 1.0 + 0.3 * 2 = 1.6 s; 1.2 s must fail.
        ok_short, bad_short = qa_g2.check_keywords_words_and_duration([
            {'text': 'working contract', 'start': 1.0, 'end': 2.2},
        ])
        self.assertFalse(ok_short)
        self.assertIn('working contract', bad_short)

    def test_contrast_below_4_5_fixture_brand_kit_fails(self):
        ok_real, _ = qa_g2.check_brand_contrast(os.path.join(TEMPLATE_DIR, 'brand-kit.json'))
        self.assertTrue(ok_real)

        bad_bk = json.loads(json.dumps(BRAND_KIT))
        bad_bk['contrast_pairs']['dark on dark'] = ['automatest.bgTop', 'automatest.bgBottom']
        bk_path = os.path.join(self.work, 'fixture_brand_kit.json')
        with open(bk_path, 'w') as f:
            json.dump(bad_bk, f)
        ok_bad, crs = qa_g2.check_brand_contrast(bk_path)
        self.assertFalse(ok_bad)
        self.assertLess(crs['dark on dark'], 4.5)

    def test_loudness_minus_20_lufs_and_clipped_true_peak_fail(self):
        dur = 4.0
        n = int(round(dur * AUDIO_SR))
        t = np.arange(n, dtype=np.float64) / AUDIO_SR
        sig = 0.5 * np.sin(2.0 * np.pi * 440.0 * t) + 0.25 * np.sin(2.0 * np.pi * 880.0 * t)
        stereo = np.stack([sig, sig], axis=1)

        # 1. Quiet mix calibrated to -20 LUFS (fails house loudness target +/- 0.5 LU gate).
        quiet_wav = os.path.join(self.work, 'mix_minus20.wav')
        _write_wav(quiet_wav, stereo * 0.2, sr=AUDIO_SR)
        i0, _ = qa_g2.lufs(quiet_wav)
        gain_q = 10.0 ** ((-20.0 - i0) / 20.0)
        _write_wav(quiet_wav, stereo * 0.2 * gain_q, sr=AUDIO_SR)
        res_q = qa_g2.check_loudness_and_peak(quiet_wav)
        self.assertFalse(res_q['loudness_wav_ok'], f'expected -20 LUFS to fail: {res_q}')
        self.assertAlmostEqual(res_q['mix_wav'][0], -20.0, delta=0.5)

        # 2. Clipped mix above house true-peak max (hard-clipped square-ish peak at 0 dBFS).
        clipped_wav = os.path.join(self.work, 'mix_clipped.wav')
        clipped = np.clip(stereo * 3.0, -1.0, 1.0)
        _write_wav(clipped_wav, clipped, sr=AUDIO_SR)
        res_c = qa_g2.check_loudness_and_peak(clipped_wav)
        self.assertFalse(res_c['true_peak_ok'], f'expected clipped mix > house true-peak ceiling to fail: {res_c}')
        self.assertGreater(res_c['mix_wav'][1], qa_g2.TP_MAX)

    def test_keyword_glyph_kit_source_and_24px_png_fail(self):
        p48 = os.path.join(self.work, 'pill_48.png')
        _save_png(p48, _render_keyword_pill_rgba('Working Contract', 48))
        p24 = os.path.join(self.work, 'pill_24.png')
        _save_png(p24, _render_keyword_pill_rgba('Working Contract', 24))
        kw = [{'text': 'Working Contract', 'start': 0.0, 'end': 1.0}]

        ok48, detail48 = qa_g2.check_keyword_glyphs(kw, [p48] * 60, 60, KIT_TSX_PATH)
        self.assertTrue(ok48, detail48)

        ok24, detail24 = qa_g2.check_keyword_glyphs(kw, [p24] * 60, 60, KIT_TSX_PATH)
        self.assertFalse(ok24, detail24)

        # Fixture kit.tsx with fontSize={32} fails even when PNG has 48 px glyphs.
        bad_kit = os.path.join(self.work, 'kit_small.tsx')
        with open(KIT_TSX_PATH, encoding='utf-8') as f:
            kit_src = f.read()
        with open(bad_kit, 'w', encoding='utf-8') as f:
            f.write(kit_src.replace('fontSize={48}', 'fontSize={32}'))
        ok_kit, detail_kit = qa_g2.check_keyword_glyphs(kw, [p48] * 60, 60, bad_kit)
        self.assertFalse(ok_kit, detail_kit)

    def test_logo_flat_no_glow_checks_svg_and_reveal_scene(self):
        ok_real, msg_real = qa_g2.check_logo_flat_no_glow(LOGO_PATH, REVEAL_TSX_PATH)
        self.assertTrue(ok_real, msg_real)

        # Fixture SVG with <filter><feGaussianBlur .../></filter> must fail.
        with open(LOGO_PATH, encoding='utf-8') as f:
            svg_src = f.read()
        bad_svg = os.path.join(self.work, 'filter_logo.svg')
        with open(bad_svg, 'w', encoding='utf-8') as f:
            f.write(svg_src.replace('</svg>', '<defs><filter id="f"><feGaussianBlur stdDeviation="6"/></filter></defs></svg>'))
        ok_svg, msg_svg = qa_g2.check_logo_flat_no_glow(bad_svg, REVEAL_TSX_PATH)
        self.assertFalse(ok_svg, msg_svg)

        # Fixture reveal.tsx with shadowBlur on lockup <Img> must fail.
        with open(REVEAL_TSX_PATH, encoding='utf-8') as f:
            rev_src = f.read()
        bad_rev = os.path.join(self.work, 'reveal_glow.tsx')
        with open(bad_rev, 'w', encoding='utf-8') as f:
            f.write(rev_src.replace('<Img ref={lock} src={lockupDark} width={1500} />', '<Img ref={lock} src={lockupDark} width={1500} shadowBlur={24} />'))
        ok_rev, msg_rev = qa_g2.check_logo_flat_no_glow(LOGO_PATH, bad_rev)
        self.assertFalse(ok_rev, msg_rev)

    def test_layout_event_gap_ignores_spoken_words_in_qa_g2(self):
        # 12 s shot: words every 1 s, state change only at 11.0 s -> 11 s gap > 10 s -> FAIL.
        fps = 60
        frames = [
            {'f': f, 'state': 'S1' if f < 11 * fps else 'S2', 'state_id': 'B1' if f < 11 * fps else 'B2', 'visible': True}
            for f in range(12 * fps)
        ]
        cues = {
            'keywords': [],
            'inserts': [],
            'words': [{'w': f'w{i}', 's': float(i), 'e': i + 0.4} for i in range(12)],
            'pacing_gates': False,
            'excerpt': True,
        }
        gates = qa_g2.check_plan_gates(frames, cues, fps)
        ok_gap, msg_gap = gates['layout_event_gap_le_10s']
        self.assertFalse(ok_gap, msg_gap)
        self.assertNotIn('spoken words', msg_gap.lower())

        # Adding an insert in the middle resolves the gap -> PASS.
        cues['inserts'] = [{'id': 'I1', 'start': 5.0, 'end': 7.0}]
        gates_ins = qa_g2.check_plan_gates(frames, cues, fps)
        self.assertTrue(gates_ins['layout_event_gap_le_10s'][0], gates_ins['layout_event_gap_le_10s'][1])

    def test_pacing_override_refusals_in_check_plan_gates(self):
        fps = 60
        frames = [{'f': f, 'state': 'S1', 'state_id': 'B1', 'visible': True} for f in range(4 * fps)]
        base_cues = {'keywords': [], 'inserts': [], 'words': []}

        # pacing_gates=False without excerpt=True -> FAIL
        g1 = qa_g2.check_plan_gates(frames, {**base_cues, 'pacing_gates': False, 'excerpt': False}, fps)
        self.assertFalse(g1['pacing_override_only_for_excerpts'][0])

        # pacing_gates=False with excerpt=True -> PASS (normal), FAIL (--full-render)
        g2 = qa_g2.check_plan_gates(frames, {**base_cues, 'pacing_gates': False, 'excerpt': True}, fps, full_render=False)
        self.assertTrue(g2['pacing_override_only_for_excerpts'][0])
        g3 = qa_g2.check_plan_gates(frames, {**base_cues, 'pacing_gates': False, 'excerpt': True}, fps, full_render=True)
        self.assertFalse(g3['pacing_override_only_for_excerpts'][0])

        # excerpt=True with pacing_gates=True -> FAIL under --full-render
        g4 = qa_g2.check_plan_gates(frames, {**base_cues, 'pacing_gates': True, 'excerpt': True}, fps, full_render=True)
        self.assertFalse(g4['pacing_override_only_for_excerpts'][0])

    def test_lufs_handles_silence_inf_peak_and_missing_file_errors(self):
        # Pure silence WAV triggers FFmpeg "Peak: -inf dBFS"; must parse cleanly without IndexError.
        silent_wav = os.path.join(self.work, 'pad_only_silent.wav')
        _write_wav(silent_wav, np.zeros((AUDIO_SR, 2), dtype=np.float64), sr=AUDIO_SR)
        i_val, tp_val = qa_g2.lufs(silent_wav)
        self.assertLessEqual(i_val, -69.0)
        self.assertTrue(tp_val == float('-inf') or tp_val < -90.0, f'unexpected silent peak: {tp_val}')
        res_silent = qa_g2.check_loudness_and_peak(silent_wav)
        self.assertFalse(res_silent['loudness_wav_ok'])
        self.assertTrue(res_silent['true_peak_ok'])

        # Missing input must raise RuntimeError (never cryptic IndexError).
        with self.assertRaises(RuntimeError):
            qa_g2.lufs(os.path.join(self.work, 'does_not_exist.wav'))

        # NaN peak in check_loudness_and_peak must never pass true_peak_ok.
        orig_lufs = qa_g2.lufs
        try:
            qa_g2.lufs = lambda p: (LUFS_TARGET, qa_g2.TP_MAX - 0.5) if p == 'a' else (LUFS_TARGET, float('nan'))
            res_nan = qa_g2.check_loudness_and_peak('a', 'b')
            self.assertFalse(res_nan['true_peak_ok'])
        finally:
            qa_g2.lufs = orig_lufs


if __name__ == '__main__':
    unittest.main()
