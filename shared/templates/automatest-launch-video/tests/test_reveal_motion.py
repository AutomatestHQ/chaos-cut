#!/usr/bin/env python3
"""CPU-only tests for G2 reveal shot motion design, word-boundary window, bed level, tightened near-static, pill margins, and report title.

Scratch files stay strictly under shared/templates/automatest-launch-video/shot-work/ (never /tmp).
"""
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import unittest
import wave

import numpy as np
from PIL import Image, ImageDraw, ImageFont

TESTS_DIR = pathlib.Path(__file__).resolve().parent
T = TESTS_DIR.parent
sys.path.insert(0, str(T))
import qa_g2  # noqa: E402

sys.path.insert(0, str(T.parent.parent / 'scripts'))
import house_standards  # noqa: E402

KIT_TSX = T / 'mc-launch' / 'src' / 'scenes' / 'kit.tsx'
REVEAL_TSX = T / 'mc-launch' / 'src' / 'scenes' / 'reveal.tsx'
REVEAL_SHOT = T / 'shots' / 'reveal.json'
REVEAL_SFX = T / 'shots' / 'reveal.sfx.json'
BRAND_KIT_PATH = T / 'brand-kit.json'
DIRECTOR_PY = T / 'director.py'
QA_G2_PY = T / 'qa_g2.py'
SFX_PY = T / 'sfx.py'
LOGO_PATH = T / 'mc-launch' / 'src' / 'assets' / 'chaosengine-lockup-dark.svg'
LICENCES_PATH = T / 'licences.csv'
SCRATCH_ROOT = T / 'shot-work'

BRAND_KIT = json.loads(BRAND_KIT_PATH.read_text(encoding='utf-8'))
LUFS_TARGET = float(house_standards.get('loudness.integrated_lufs'))
AUDIO_SR = int(house_standards.get('qa_thresholds.audio_sample_rate_hz'))
FPS = 60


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
    raise RuntimeError('No system TrueType sans font found')


def _render_pill_rgba(text, font_size=48, section='quantum', x=96, y=860):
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


def _save_png(path, arr):
    mode = 'RGBA' if arr.shape[2] == 4 else 'RGB'
    Image.fromarray(arr, mode=mode).save(path, compress_level=1)


def _write_wav(path, stereo, sr=AUDIO_SR):
    pcm = (np.clip(stereo, -1.0, 1.0) * 32767.0).astype(np.int16)
    with wave.open(str(path), 'wb') as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _make_voice_wav(path, dur, sr=AUDIO_SR):
    n = int(round(dur * sr))
    t = np.arange(n, dtype=np.float64) / sr
    rng = np.random.default_rng(19)
    sig = (
        0.35 * np.sin(2.0 * np.pi * 230.0 * t + 0.4 * np.sin(2.0 * np.pi * 3.0 * t))
        + 0.25 * np.sin(2.0 * np.pi * 520.0 * t)
        + rng.standard_normal(n) * 0.08
    )
    stereo = np.stack([sig, sig], axis=1)
    _write_wav(path, stereo * 0.25, sr=sr)
    measured, _ = qa_g2.lufs(str(path))
    gain = 10.0 ** ((LUFS_TARGET - measured) / 20.0)
    cal = stereo * 0.25 * gain
    pk = float(np.max(np.abs(cal)))
    if pk > 0.75:
        cal *= 0.75 / pk
    _write_wav(path, cal, sr=sr)


def _encode_raw_mp4(path, frames_iter, width=1920, height=1080, fps=FPS):
    proc = subprocess.Popen(
        [
            'ffmpeg', '-v', 'error', '-y',
            '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}', '-r', str(fps), '-i', '-',
            '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '18', '-pix_fmt', 'yuv420p', '-r', str(fps),
            str(path),
        ],
        stdin=subprocess.PIPE,
    )
    for fr in frames_iter:
        proc.stdin.write(fr.tobytes())
    proc.stdin.close()
    rc = proc.wait()
    if rc != 0:
        raise RuntimeError(f'ffmpeg encode failed ({rc})')


def _make_gfx_mp4(path, dur, fps=FPS, hold_range=None):
    w, h = 640, 360
    n = int(round(dur * fps))
    bg = _kit_rgb('quantum', 'bgBottom')
    accent = _kit_rgb('quantum', 'accent')
    ink = _kit_rgb('quantum', 'ink')
    held = None

    def gen():
        nonlocal held
        for f in range(n):
            t = f / fps
            if hold_range is not None and hold_range[0] <= t < hold_range[1]:
                if held is None:
                    held = np.full((h, w, 3), bg, dtype=np.uint8)
                yield held
                continue
            img = np.full((h, w, 3), bg, dtype=np.uint8)
            x = (f * 9) % (w - 140)
            img[40:h - 40, x:x + 140] = accent
            y = 40 + (f * 5) % (h - 140)
            img[y:y + 60, 40:160] = ink
            yield img

    _encode_raw_mp4(path, gen(), width=w, height=h, fps=fps)


def _reveal_words_segments():
    """Exact spoken-word timings spanning the reveal excerpt (54.86..68.14 s)."""
    return [{
        'words': [
            {'w': 'scratch.', 's': 54.86, 'e': 55.24},
            {'w': 'So', 's': 55.60, 'e': 56.04},
            {'w': 'together', 's': 56.04, 'e': 56.42},
            {'w': 'with', 's': 56.42, 'e': 56.64},
            {'w': 'the', 's': 56.64, 'e': 56.76},
            {'w': 'community,', 's': 56.76, 'e': 57.14},
            {'w': 'we', 's': 57.48, 'e': 57.60},
            {'w': 'built', 's': 57.60, 'e': 57.82},
            {'w': 'something', 's': 57.82, 'e': 58.14},
            {'w': 'for', 's': 58.14, 'e': 58.48},
            {'w': 'it.', 's': 58.48, 'e': 58.70},
            {'w': 'Chaos', 's': 59.52, 'e': 59.76},
            {'w': 'Engine.', 's': 59.76, 'e': 60.22},
            {'w': 'Chaos', 's': 60.52, 'e': 60.94},
            {'w': 'Engine', 's': 60.94, 'e': 61.36},
            {'w': 'is', 's': 61.36, 'e': 61.52},
            {'w': 'a', 's': 61.52, 'e': 61.64},
            {'w': 'portable,', 's': 61.64, 'e': 62.06},
            {'w': 'provider', 's': 62.44, 'e': 62.90},
            {'w': '-neutral', 's': 62.90, 'e': 63.46},
            {'w': 'working', 's': 63.46, 'e': 63.82},
            {'w': 'contract', 's': 63.82, 'e': 64.32},
            {'w': 'for', 's': 64.32, 'e': 64.60},
            {'w': 'your', 's': 64.60, 'e': 64.72},
            {'w': 'coding', 's': 64.72, 'e': 64.96},
            {'w': 'agents.', 's': 64.96, 'e': 65.40},
            {'w': 'One', 's': 65.84, 'e': 66.14},
            {'w': 'loop,', 's': 66.14, 'e': 66.36},
            {'w': 'research,', 's': 66.68, 'e': 67.06},
            {'w': 'plan,', 's': 67.38, 'e': 67.54},
            {'w': 'implement,', 's': 67.90, 'e': 68.14},
        ],
    }]


class TestKitAndRevealMotion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.kit = KIT_TSX.read_text(encoding='utf-8')
        cls.reveal = REVEAL_TSX.read_text(encoding='utf-8')
        cls.shot = json.loads(REVEAL_SHOT.read_text(encoding='utf-8'))
        cls.sfx = json.loads(REVEAL_SFX.read_text(encoding='utf-8'))

    def test_kit_exports_required_motion_helpers(self):
        for sym in (
            'springIn',
            'springOut',
            'MaskClip',
            'maskWipeIn',
            'maskWipeOut',
            'staggerIn',
            'staggerOut',
            'idle',
            'keywordPill',
            'keywordPillLifecycle',
        ):
            self.assertRegex(self.kit, rf'export\s+function\*?\s+{sym}\b', f'kit.tsx missing {sym}')
        # springIn: scale 0.85 -> 1 with overshoot + opacity over 12-18 frames
        self.assertIn('0.85', self.kit)
        self.assertIn('easeOutBack', self.kit)
        self.assertIn('Math.max(12, Math.min(18', self.kit)
        # staggerIn: 3-5 frame stagger
        self.assertIn('Math.max(3, Math.min(5', self.kit)
        # idle: drift 6-12 px, breathing 1.00-1.02, shimmer gradient using THEME
        self.assertIn('driftX', self.kit)
        self.assertIn('breath', self.kit)
        self.assertIn('shimmer', self.kit)
        self.assertIn('new Gradient', self.kit)

    def test_reveal_scene_choreography_and_addendum_loop_removal(self):
        # B9 loop list removed per addendum (now its own S4 shot)
        self.assertNotIn('const LOOP =', self.reveal)
        self.assertNotIn('loopRoot', self.reveal)
        # Opening network collapse kept
        self.assertIn('sequence(0.02, ...links.map', self.reveal)
        self.assertIn('sequence(0.02, ...nodes.map', self.reveal)
        # Flat logo check still passes
        ok_flat, msg_flat = qa_g2.check_logo_flat_no_glow(str(LOGO_PATH), str(REVEAL_TSX))
        self.assertTrue(ok_flat, msg_flat)
        # S5 parallax, shimmer, idle, and animated shrink+slide exit (never hard cut)
        self.assertIn('parallaxFar', self.reveal)
        self.assertIn('parallaxNear', self.reveal)
        self.assertIn('shimmer5', self.reveal)
        self.assertIn('idle(revealMask', self.reveal)
        self.assertIn('revealMask().scale(0.45', self.reveal)
        self.assertIn('revealMask().position(', self.reveal)
        # S2 stack mask wipe entrances, continuous idle + shimmer, animated staggered exit
        self.assertIn('maskWipeIn(wMasks[0]', self.reveal)
        self.assertIn('maskWipeIn(wMasks[1]', self.reveal)
        self.assertIn('maskWipeIn(wMasks[2]', self.reveal)
        self.assertIn('staggerOut(', self.reveal)
        self.assertIn('maskWipeOut(', self.reveal)
        self.assertIn('idle(words2', self.reveal)
        self.assertIn('idle(halo', self.reveal)
        # Keyword pills use springIn/idle/springOut lifecycle (no hard cuts)
        self.assertIn('keywordPillLifecycle(', self.reveal)
        # Lazy pass & gfx drift freeze intact
        self.assertIn("PASS === 'gfx'", self.reveal)
        self.assertRegex(self.reveal, r'const\s+DRIFT\s*=\s*isGfx\(\)\s*\?\s*0\s*:\s*1')

    def test_guardrails_no_hex_tmp_or_home_paths(self):
        hex_re = re.compile(r'#[0-9a-fA-F]{3,8}\b')
        self.assertIsNone(hex_re.search(self.kit), 'kit.tsx must use THEME tokens only')
        self.assertIsNone(hex_re.search(self.reveal), 'reveal.tsx must use THEME tokens only')
        for p in (KIT_TSX, REVEAL_TSX, REVEAL_SHOT, REVEAL_SFX, DIRECTOR_PY, QA_G2_PY, SFX_PY):
            txt = p.read_text(encoding='utf-8')
            self.assertNotIn('/tmp', txt, f'{p.name} must not reference /tmp')
            self.assertNotIn('/' + 'home/', txt, f'{p.name} must not hardcode home paths')


class TestRevealWindowAndAudio(unittest.TestCase):
    def setUp(self):
        SCRATCH_ROOT.mkdir(parents=True, exist_ok=True)
        self.work = SCRATCH_ROOT / f'reveal-motion-{os.getpid()}-{self._testMethodName}'
        if self.work.exists():
            shutil.rmtree(self.work)
        self.work.mkdir(parents=True, exist_ok=True)
        self.words_path = self.work / 'words.json'
        self.words_path.write_text(json.dumps(_reveal_words_segments()), encoding='utf-8')

    def tearDown(self):
        if self.work.exists():
            shutil.rmtree(self.work)

    def _run_director(self, spec_path):
        out = self.work / 'dir_out'
        proc = subprocess.run(
            [sys.executable, str(DIRECTOR_PY), '--spec', str(spec_path), '--words', str(self.words_path), '--out', str(out)],
            capture_output=True,
            text=True,
        )
        rep = json.loads((out / 'director_report.json').read_text(encoding='utf-8'))
        lay = json.loads((out / 'layout.json').read_text(encoding='utf-8'))
        cues = json.loads((out / 'cues.json').read_text(encoding='utf-8'))
        return proc.returncode, rep, lay, cues

    def test_reveal_shot_window_57_82_to_65_84_passes_director(self):
        rc, rep, lay, cues = self._run_director(REVEAL_SHOT)
        self.assertEqual(rc, 0, rep)
        self.assertEqual(rep['verdict'], 'PASS')
        self.assertAlmostEqual(lay['t0'], 57.82, places=3)
        self.assertAlmostEqual(lay['t1'], 65.84, places=3)
        self.assertEqual(len(lay['frames']), 481)
        self.assertEqual([s['id'] for s in cues['states']], ['B7b', 'B8a', 'B8b'])
        self.assertTrue(rep['gates']['shot_starts_on_word_boundary']['pass'])
        self.assertTrue(rep['gates']['shot_ends_on_word_boundary']['pass'])

    def test_director_fails_when_shot_ends_mid_word(self):
        # Old bug: shot ending at 68.00 cuts mid-"implement," (67.90..68.14)
        bad = json.loads(REVEAL_SHOT.read_text(encoding='utf-8'))
        bad['t1_cue'] = {'word': 'implement', 'occurrence': 1, 'offset': 0.10}
        sp = self.work / 'bad_end.json'
        sp.write_text(json.dumps(bad), encoding='utf-8')
        rc, rep, _, _ = self._run_director(sp)
        self.assertEqual(rc, 1)
        self.assertFalse(rep['gates']['shot_ends_on_word_boundary']['pass'])
        self.assertIn('implement', str(rep['gates']['shot_ends_on_word_boundary']['value']))

    def test_director_fails_when_shot_starts_mid_word(self):
        # Old bug: shot starting at 58.00 cuts mid-"something" (57.82..58.14)
        bad = json.loads(REVEAL_SHOT.read_text(encoding='utf-8'))
        bad['t0_cue'] = {'word': 'something', 'occurrence': 1, 'offset': 0.18}
        bad['states'][0]['start_cue'] = {'word': 'something', 'occurrence': 1, 'offset': 0.18}
        sp = self.work / 'bad_start.json'
        sp.write_text(json.dumps(bad), encoding='utf-8')
        rc, rep, _, _ = self._run_director(sp)
        self.assertEqual(rc, 1)
        self.assertFalse(rep['gates']['shot_starts_on_word_boundary']['pass'])
        self.assertIn('something', str(rep['gates']['shot_starts_on_word_boundary']['value']))

    def test_reveal_sfx_bed_level_16_to_20_lu_under_voice_and_density(self):
        sfx_spec = json.loads(REVEAL_SFX.read_text(encoding='utf-8'))
        dur = 8.02
        ok_dens, msg_dens, mx = qa_g2.check_sfx_density(sfx_spec, dur)
        self.assertTrue(ok_dens, msg_dens)
        self.assertLessEqual(mx, 3)

        kinds = [e['kind'] for e in sfx_spec['events']]
        self.assertIn('riser', kinds)
        self.assertIn('impact', kinds)
        self.assertIn('whoosh', kinds)
        self.assertNotIn('tick', kinds)
        self.assertNotIn('arpeggio', kinds)

        # Measure pad-only LUFS via sfx.py: must sit 16-20 LU under the house loudness target (-34.0 .. -30.0 LUFS)
        pad_spec = self.work / 'pad_only.json'
        pad_spec.write_text(json.dumps({'events': [], 'pad': sfx_spec['pad']}), encoding='utf-8')
        pad_wav = self.work / 'pad_only.wav'
        subprocess.run(
            [sys.executable, str(SFX_PY), '--spec', str(pad_spec), '--dur', f'{dur:.6f}', '--out', str(pad_wav)],
            check=True,
            capture_output=True,
            text=True,
        )
        pad_lufs, _ = qa_g2.lufs(str(pad_wav))
        lu_under = LUFS_TARGET - pad_lufs
        self.assertGreaterEqual(lu_under, 16.0, f'pad too loud: {pad_lufs} LUFS ({lu_under:.1f} LU under {LUFS_TARGET})')
        self.assertLessEqual(lu_under, 20.0, f'pad too quiet: {pad_lufs} LUFS ({lu_under:.1f} LU under {LUFS_TARGET})')

        # Full SFX + pad render succeeds cleanly
        full_wav = self.work / 'sfx_full.wav'
        subprocess.run(
            [sys.executable, str(SFX_PY), '--spec', str(REVEAL_SFX), '--dur', f'{dur:.6f}', '--out', str(full_wav)],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertGreater(full_wav.stat().st_size, 1000)


class TestQaG2NewGates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        SCRATCH_ROOT.mkdir(parents=True, exist_ok=True)
        cls.root = SCRATCH_ROOT / f'qa-reveal-g2-{os.getpid()}'
        if cls.root.exists():
            shutil.rmtree(cls.root)
        cls.root.mkdir(parents=True, exist_ok=True)

        cls.words_path = cls.root / 'words.json'
        cls.words_path.write_text(json.dumps(_reveal_words_segments()), encoding='utf-8')
        cls.dir_work = cls.root / 'director_work'
        subprocess.run(
            [sys.executable, str(DIRECTOR_PY), '--spec', str(REVEAL_SHOT), '--words', str(cls.words_path), '--out', str(cls.dir_work)],
            check=True,
            capture_output=True,
            text=True,
        )
        cls.layout_path = cls.dir_work / 'layout.json'
        cls.cues_path = cls.dir_work / 'cues.json'
        cls.director_report_path = cls.dir_work / 'director_report.json'
        layout = json.loads(cls.layout_path.read_text(encoding='utf-8'))
        cls.n_frames = len(layout['frames'])  # 481
        cls.dur = cls.n_frames / FPS          # 8.01667 s
        cls.split = cls.n_frames // 2

        # Voice + reveal SFX + mix WAV
        cls.voice_wav = cls.root / 'voice.wav'
        _make_voice_wav(cls.voice_wav, dur=cls.dur)
        cls.sfx_wav = cls.root / 'sfx.wav'
        subprocess.run(
            [sys.executable, str(SFX_PY), '--spec', str(REVEAL_SFX), '--dur', f'{cls.dur:.6f}', '--out', str(cls.sfx_wav)],
            check=True,
            capture_output=True,
            text=True,
        )
        cls.mix_wav = cls.root / 'mix.wav'
        subprocess.run(
            [
                'ffmpeg', '-v', 'error', '-y', '-i', str(cls.voice_wav), '-i', str(cls.sfx_wav),
                '-filter_complex', '[0:a][1:a]amix=inputs=2:normalize=0:duration=first[m]',
                '-map', '[m]', '-c:a', 'pcm_s16le', str(cls.mix_wav),
            ],
            check=True,
        )

        # Synthetic 1920x1080 60 fps reveal.mp4 matching layout frames (481 frames) + short 476-frame video
        bg = _kit_rgb('quantum', 'bgBottom')
        accent = _kit_rgb('quantum', 'accent')
        ink = _kit_rgb('quantum', 'ink')

        def make_video(out_mp4, frame_count):
            vo = cls.root / f'{out_mp4.stem}_vonly.mp4'

            def gen():
                base = np.full((1080, 1920, 3), bg, dtype=np.uint8)
                for f in range(frame_count):
                    fr = layout['frames'][min(f, cls.n_frames - 1)]
                    img = base.copy()
                    if fr['visible'] and fr['box']:
                        b = fr['box']
                        h = int(b['h'])
                        w = int(h * 1.25)
                        x0 = max(int(b['cx'] - w / 2), 0)
                        y0 = max(int(b['bottom'] - h), 0)
                        dx = (f * 7) % max(w - 100, 1)
                        dy = (f * 5) % max(h - 100, 1)
                        img[y0 + dy:y0 + dy + 80, x0 + dx:x0 + dx + 80] = accent
                        img[y0 + 16:y0 + 52, x0 + 16:x0 + 52] = ink
                    else:
                        x = (f * 13) % 1700
                        img[120:320, x:x + 180] = accent
                    yield img

            _encode_raw_mp4(vo, gen(), width=1920, height=1080, fps=FPS)
            subprocess.run(
                [
                    'ffmpeg', '-v', 'error', '-y', '-i', str(vo), '-i', str(cls.mix_wav),
                    '-map', '0:v', '-map', '1:a', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '320k',
                    '-shortest', '-movflags', '+faststart', str(out_mp4),
                ],
                check=True,
            )

        cls.video_mp4 = cls.root / 'reveal.mp4'
        make_video(cls.video_mp4, cls.n_frames)
        cls.video_short_mp4 = cls.root / 'reveal_short.mp4'
        make_video(cls.video_short_mp4, cls.n_frames - 5)

        # Graphics-only passes: clean animated vs 2.0 s frozen span (fails new 1.5 s cap, would have passed old 4.0 s cap)
        cls.gfx_pass = cls.root / 'gfx_pass.mp4'
        _make_gfx_mp4(cls.gfx_pass, dur=cls.dur)
        cls.gfx_freeze_2s = cls.root / 'gfx_freeze_2s.mp4'
        _make_gfx_mp4(cls.gfx_freeze_2s, dur=cls.dur, hold_range=(2.0, 4.1))

        # Back + front passes (with real pills meeting left >= 48 and bottom >= 96)
        back_tpl = cls.root / 'back_tpl.png'
        _save_png(back_tpl, np.full((1080, 1920, 3), _kit_rgb('quantum', 'bgTop'), dtype=np.uint8))
        cls.front_tpl = cls.root / 'front_tpl.png'
        _save_png(cls.front_tpl, _render_pill_rgba('community-built', 48, section='quantum', x=96, y=860))

        def link_range(dst, tpl, a, b):
            dst.mkdir(parents=True, exist_ok=True)
            for idx in range(a, b):
                p = dst / f'{idx:06d}.png'
                if p.exists():
                    p.unlink()
                os.link(tpl, p)

        cls.back_a = cls.root / 'back_a'
        cls.back_b = cls.root / 'back_b'
        cls.back_c0 = cls.root / 'back_c0'
        cls.back_c1 = cls.root / 'back_c1'
        cls.front_a = cls.root / 'front_a'
        cls.front_b = cls.root / 'front_b'
        cls.front_c0 = cls.root / 'front_c0'
        cls.front_c1 = cls.root / 'front_c1'
        link_range(cls.back_a, back_tpl, 0, cls.n_frames)
        link_range(cls.back_b, back_tpl, 0, cls.n_frames)
        link_range(cls.back_c0, back_tpl, 0, cls.split + 1)
        link_range(cls.back_c1, back_tpl, cls.split, cls.n_frames)
        link_range(cls.front_a, cls.front_tpl, 0, cls.n_frames)
        link_range(cls.front_b, cls.front_tpl, 0, cls.n_frames)
        link_range(cls.front_c0, cls.front_tpl, 0, cls.split + 1)
        link_range(cls.front_c1, cls.front_tpl, cls.split, cls.n_frames)

        cls.logo_sums = cls.root / 'logo.sha256'
        lh = hashlib.sha256(LOGO_PATH.read_bytes()).hexdigest()
        cls.logo_sums.write_text(f'{lh}  chaosengine-lockup-dark.svg\n', encoding='utf-8')
        cls.prov_pass = cls.root / 'prov_pass.json'
        cls.prov_pass.write_text(json.dumps({
            'c2pa': {'ok': True},
            'metadata': {'ok': True},
            'watermark': {'ok': True},
            'no_visible_credit': {'ok': True},
            'verdict': 'PASS',
        }), encoding='utf-8')

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, 'root') and cls.root.exists():
            shutil.rmtree(cls.root)

    def _run_qa(self, name, overrides=None):
        out = self.root / f'qa_{name}'
        if out.exists():
            shutil.rmtree(out)
        cfg = {
            'video': str(self.video_mp4),
            'mix': str(self.mix_wav),
            'voice': str(self.voice_wav),
            'source_voice': str(self.voice_wav),
            'layout': str(self.layout_path),
            'cues': str(self.cues_path),
            'director_report': str(self.director_report_path),
            'sfx_spec': str(REVEAL_SFX),
            'back_a': str(self.back_a),
            'back_b': str(self.back_b),
            'front_a': str(self.front_a),
            'front_b': str(self.front_b),
            'back_chunks': [str(self.back_c0), str(self.back_c1)],
            'front_chunks': [str(self.front_c0), str(self.front_c1)],
            'gfx': str(self.gfx_pass),
            'provenance_report': str(self.prov_pass),
            't0': '57.82',
        }
        if overrides:
            cfg.update(overrides)
        cmd = [
            sys.executable, str(QA_G2_PY),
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
            '--back-chunks', *cfg['back_chunks'],
            '--front-chunks', *cfg['front_chunks'],
            '--gfx', cfg['gfx'],
            '--provenance-report', cfg['provenance_report'],
            '--logo', str(LOGO_PATH),
            '--logo-sums', str(self.logo_sums),
            '--licences', str(LICENCES_PATH),
            '--out', str(out),
            '--t0', str(cfg['t0']),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        rep = json.loads((out / 'report.json').read_text(encoding='utf-8'))
        md = (out / 'REPORT.md').read_text(encoding='utf-8')
        return proc.returncode, rep, md, proc.stdout + proc.stderr

    def test_baseline_reveal_passes_all_gates_and_report_names_shot(self):
        rc, rep, md, log = self._run_qa('baseline')
        failed = {k: v for k, v in rep['gates'].items() if not v['pass']}
        self.assertEqual(failed, {}, f'unexpected failures:\n{log}')
        self.assertEqual(rc, 0)
        self.assertTrue(rep['gates']['duration_matches_plan_le_1_frame']['pass'])
        self.assertTrue(rep['gates']['near_static_gfx_no_frozen_span_gt_1_5s']['pass'])
        self.assertTrue(rep['gates']['keyword_pill_margins_measured']['pass'])
        pill_val = str(rep['gates']['keyword_pill_margins_measured']['value'])
        self.assertIn('community-built', pill_val)
        self.assertIn('for your coding agents', pill_val)
        self.assertIn('left=96px', pill_val)
        self.assertEqual(md.splitlines()[0], '# QA report: reveal shot')

    def test_duration_matches_plan_fails_when_video_off_by_gt_1_frame(self):
        ok_good, _ = qa_g2.check_duration_matches_plan(481 / 60.0, 8.02, 60)
        self.assertTrue(ok_good)
        ok_bad, _ = qa_g2.check_duration_matches_plan(10.00, 10.14, 60)
        self.assertFalse(ok_bad)

        rc, rep, _, _ = self._run_qa('short_video', {'video': str(self.video_short_mp4)})
        self.assertEqual(rc, 1)
        self.assertFalse(rep['gates']['duration_matches_plan_le_1_frame']['pass'])

    def test_near_static_tightened_1_5s_fails_on_2s_freeze(self):
        rc, rep, _, _ = self._run_qa('freeze_2s', {'gfx': str(self.gfx_freeze_2s)})
        self.assertEqual(rc, 1)
        self.assertFalse(rep['gates']['near_static_gfx_no_frozen_span_gt_1_5s']['pass'])
        self.assertIn('n=0.001', str(rep['gates']['near_static_gfx_no_frozen_span_gt_1_5s']['value']))
        self.assertFalse(rep['gates']['near_static_gfx_frozen_total_le_3pct']['pass'])

    def test_keyword_pill_margins_measured_fails_on_bad_left_or_bottom_or_blank(self):
        kw = [{'text': 'community-built', 'start': 0.0, 'end': 1.0}]
        good_p = self.root / 'm_good.png'
        bad_left_p = self.root / 'm_left.png'
        bad_bot_p = self.root / 'm_bot.png'
        blank_p = self.root / 'm_blank.png'
        _save_png(good_p, _render_pill_rgba('community-built', 48, x=96, y=860))
        _save_png(bad_left_p, _render_pill_rgba('community-built', 48, x=24, y=860))
        _save_png(bad_bot_p, _render_pill_rgba('community-built', 48, x=96, y=940))
        _save_png(blank_p, np.zeros((1080, 1920, 4), dtype=np.uint8))

        ok_g, msg_g = qa_g2.check_keyword_pill_margins(kw, [str(good_p)] * 61, 60)
        self.assertTrue(ok_g, msg_g)
        self.assertIn('left=96px', msg_g)

        ok_l, msg_l = qa_g2.check_keyword_pill_margins(kw, [str(bad_left_p)] * 61, 60)
        self.assertFalse(ok_l, msg_l)
        self.assertIn('left=24px', msg_l)

        ok_b, msg_b = qa_g2.check_keyword_pill_margins(kw, [str(bad_bot_p)] * 61, 60)
        self.assertFalse(ok_b, msg_b)

        ok_z, msg_z = qa_g2.check_keyword_pill_margins(kw, [str(blank_p)] * 61, 60)
        self.assertFalse(ok_z, msg_z)
        self.assertIn('no visible pill pixels', msg_z)


if __name__ == '__main__':
    unittest.main()
