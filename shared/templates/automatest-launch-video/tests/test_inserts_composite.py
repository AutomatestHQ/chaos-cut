#!/usr/bin/env python3
"""CPU-only self-tests for frame-exact footage and capture inserts:
- director.py cue resolution and insert gates (footage <= 3.0 s, rect in 1920x1080, non-overlapping)
- conform_insert.py deterministic 60p cover-crop footage and frame-exact R-x capture time-lapse
- composite.py frame-exact insert window pasting, rounded corners, centre push, front-pass-on-top,
  --graphics-only live insert motion, and byte-identical two-run determinism
- panel-only inserts.tsx / stagetest.tsx hygiene (no Video node, clipTime kept, no hex literals)
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

import numpy as np
from PIL import Image

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.dirname(TESTS_DIR)
DIRECTOR_PY = os.path.join(TEMPLATE_DIR, 'director.py')
CONFORM_PY = os.path.join(TEMPLATE_DIR, 'conform_insert.py')
COMPOSITE_PY = os.path.join(TEMPLATE_DIR, 'composite.py')
SCENES_DIR = os.path.join(TEMPLATE_DIR, 'mc-launch', 'src', 'scenes')
SCRATCH_ROOT = os.path.join(TEMPLATE_DIR, 'shot-work')

sys.path.insert(0, TEMPLATE_DIR)
import conform_insert as conform_mod  # noqa: E402

STAGE_W = 1920
STAGE_H = 1080
FPS = 60

BACK_RGB = (16, 28, 72)
FOOTAGE_RGB = (40, 210, 70)
FRONT_RGB = (245, 220, 20)


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _decode_video_frames(path: str, width: int, height: int) -> np.ndarray:
    proc = subprocess.run(
        ['ffmpeg', '-v', 'error', '-i', path, '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
        capture_output=True,
        check=True,
    )
    n = len(proc.stdout) // (width * height * 3)
    return np.frombuffer(proc.stdout, dtype=np.uint8).reshape(n, height, width, 3)


def _make_words(entries):
    return [{'words': [{'w': w, 's': s, 'e': e} for w, s, e in entries]}]


def _default_words():
    # Words every 0.5 s from 10.0 to 19.5 so cues can hit exact timestamps.
    names = [
        'zero', 'half', 'one', 'onehalf', 'two', 'twohalf', 'three', 'threehalf',
        'four', 'fourhalf', 'five', 'fivehalf', 'six', 'sixhalf', 'seven', 'sevenhalf',
        'eight', 'eighthalf', 'nine', 'ninehalf', 'ten',
    ]
    return _make_words([(w, 10.0 + i * 0.5, 10.25 + i * 0.5) for i, w in enumerate(names)])


def _base_spec(t0=10.0, t1=14.0, inserts=None):
    return {
        'id': 'inserts_test',
        't0': t0,
        't1': t1,
        'fps': FPS,
        'pacing_gates': False,
        'excerpt': True,
        'states': [
            {'id': 'B1', 'state': 'S1', 'world': 'quantum', 'start': t0},
        ],
        'keywords': [],
        'inserts': inserts or [],
    }


def _make_pass_dirs(root: str, n_frames: int, front_marker_rect=None):
    """Create back (solid BACK_RGB) and front (transparent RGBA with optional opaque marker) PNGs."""
    back_dir = os.path.join(root, 'pass-back')
    front_dir = os.path.join(root, 'pass-front')
    os.makedirs(back_dir, exist_ok=True)
    os.makedirs(front_dir, exist_ok=True)

    back_arr = np.empty((STAGE_H, STAGE_W, 3), dtype=np.uint8)
    back_arr[:, :] = BACK_RGB
    back_base = os.path.join(back_dir, '000000.png')
    Image.fromarray(back_arr, mode='RGB').save(back_base, compress_level=1)

    front_arr = np.zeros((STAGE_H, STAGE_W, 4), dtype=np.uint8)
    if front_marker_rect is not None:
        mx, my, mw, mh = front_marker_rect
        front_arr[my:my + mh, mx:mx + mw] = (*FRONT_RGB, 255)
    front_base = os.path.join(front_dir, '000000.png')
    Image.fromarray(front_arr, mode='RGBA').save(front_base, compress_level=1)

    for i in range(1, n_frames):
        os.link(back_base, os.path.join(back_dir, f'{i:06d}.png'))
        os.link(front_base, os.path.join(front_dir, f'{i:06d}.png'))
    return back_dir, front_dir


class InsertsCompositeTest(unittest.TestCase):
    def setUp(self):
        os.makedirs(SCRATCH_ROOT, exist_ok=True)
        self.work_dir = os.path.join(SCRATCH_ROOT, f'inserts-test-{os.getpid()}-{self._testMethodName}')
        if os.path.exists(self.work_dir):
            shutil.rmtree(self.work_dir)
        os.makedirs(self.work_dir, exist_ok=True)

    def tearDown(self):
        if os.path.exists(self.work_dir):
            shutil.rmtree(self.work_dir)

    def _run_director(self, spec, words=None):
        spec_path = os.path.join(self.work_dir, 'spec.json')
        words_path = os.path.join(self.work_dir, 'words.json')
        out_dir = os.path.join(self.work_dir, 'dir-out')
        with open(spec_path, 'w') as fh:
            json.dump(spec, fh)
        with open(words_path, 'w') as fh:
            json.dump(words if words is not None else _default_words(), fh)
        proc = subprocess.run(
            [sys.executable, DIRECTOR_PY, '--spec', spec_path, '--words', words_path, '--out', out_dir],
            capture_output=True,
            text=True,
        )
        with open(os.path.join(out_dir, 'director_report.json')) as fh:
            report = json.load(fh)
        with open(os.path.join(out_dir, 'layout.json')) as fh:
            layout = json.load(fh)
        return proc.returncode, report, layout, out_dir

    # --- Director gates ---
    def test_director_rejects_footage_over_3s(self):
        # 3.5 s footage insert (10.0 -> 13.5 via word cues) must fail director with exit code 1.
        spec = _base_spec(
            t0=10.0,
            t1=15.0,
            inserts=[{
                'id': 'too_long_broll',
                'kind': 'footage',
                'src': 'clip.mp4',
                'start_cue': {'word': 'zero', 'occurrence': 1},
                'end_cue': {'word': 'threehalf', 'occurrence': 1},
                'src_in': 0.0,
                'rect': [320, 180, 1280, 720],
                'radius': 24,
                'push': False,
            }],
        )
        rc, report, layout, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertEqual(report['verdict'], 'FAIL')
        self.assertFalse(report['gates']['inserts_footage_le_3s']['pass'])
        self.assertEqual(layout['inserts'][0]['start_frame'], 0)
        self.assertEqual(layout['inserts'][0]['end_frame'], 210)

    def test_director_allows_capture_over_3s_and_rejects_bad_rect_and_overlap(self):
        # Capture > 3.0 s (4.0 s) is exempt and passes.
        spec_ok = _base_spec(
            t0=10.0,
            t1=15.0,
            inserts=[{
                'id': 'installer_4s',
                'kind': 'capture',
                'src': 'installer.mkv',
                'start_cue': {'word': 'zero', 'occurrence': 1},
                'end_cue': {'word': 'four', 'occurrence': 1},
                'src_in': 0.0,
                'rect': [0, 0, 1920, 1080],
                'radius': 0,
                'rate': 30,
                'push': False,
            }],
        )
        rc, report, layout, _ = self._run_director(spec_ok)
        self.assertEqual(rc, 0)
        self.assertEqual(layout['inserts'][0]['start_frame'], 0)
        self.assertEqual(layout['inserts'][0]['end_frame'], 240)
        self.assertEqual(layout['inserts'][0]['rate'], 30.0)

        # Rect exceeding 1920x1080 must fail.
        spec_rect = _base_spec(
            t0=10.0,
            t1=15.0,
            inserts=[{
                'id': 'oob',
                'kind': 'footage',
                'src': 'clip.mp4',
                'start': 10.5,
                'end': 12.5,
                'src_in': 0.0,
                'rect': [1000, 180, 1000, 720],
                'radius': 24,
            }],
        )
        rc, report, _, _ = self._run_director(spec_rect)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['inserts_rect_in_frame']['pass'])

        # Overlapping inserts must fail.
        spec_ov = _base_spec(
            t0=10.0,
            t1=15.0,
            inserts=[
                {'id': 'a', 'kind': 'footage', 'src': 'a.mp4', 'start': 10.0, 'end': 12.0, 'rect': [0, 0, 640, 360]},
                {'id': 'b', 'kind': 'footage', 'src': 'b.mp4', 'start': 11.5, 'end': 13.0, 'rect': [0, 0, 640, 360]},
            ],
        )
        rc, report, _, _ = self._run_director(spec_ov)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['inserts_no_overlap']['pass'])

    # --- Footage window, rounded corners, front pass on top, --graphics-only, determinism ---
    def test_footage_2s_window_rounded_corners_front_on_top_and_determinism(self):
        inserts_dir = os.path.join(self.work_dir, 'inputs')
        os.makedirs(inserts_dir, exist_ok=True)
        footage_src = os.path.join(inserts_dir, 'footage_src.mkv')

        # Synthetic 3 s 60p clip via ffmpeg testsrc tinted to a distinct green hue (testsrc timer moves every second + push moves every frame).
        subprocess.run(
            [
                'ffmpeg', '-v', 'error', '-y',
                '-f', 'lavfi', '-i', 'testsrc=size=640x360:rate=60:duration=3',
                '-vf',
                f"drawbox=x=0:y=0:w=iw:h=ih:color=0x{FOOTAGE_RGB[0]:02x}{FOOTAGE_RGB[1]:02x}{FOOTAGE_RGB[2]:02x}@0.75:t=fill,"
                "drawtext=text='%{n}':x=240:y=130:fontsize=72:fontcolor=white:box=1:boxcolor=0x208020",
                '-c:v', 'ffv1', '-level', '3', '-g', '1', '-pix_fmt', 'bgr0',
                footage_src,
            ],
            check=True,
        )

        # 4 s shot (240 frames): 2.0 s footage insert on [1.0 s, 3.0 s) -> frames [60, 180).
        rect = [320, 180, 1280, 720]
        spec = _base_spec(
            t0=10.0,
            t1=14.0,
            inserts=[{
                'id': 'broll_panel',
                'kind': 'footage',
                'src': 'footage_src.mkv',
                'start_cue': {'word': 'one', 'occurrence': 1},
                'end_cue': {'word': 'three', 'occurrence': 1},
                'src_in': 0.25,
                'rect': rect,
                'radius': 24,
                'push': True,
            }],
        )
        rc, report, layout, dir_out = self._run_director(spec)
        self.assertEqual(rc, 0, report)
        self.assertEqual(layout['inserts'][0]['start_frame'], 60)
        self.assertEqual(layout['inserts'][0]['end_frame'], 180)

        # Front pass draws a 120x40 marker inside the upper-right of the insert rect (simulating panel tag).
        marker_rect = (1400, 210, 120, 40)
        back_dir, front_dir = _make_pass_dirs(self.work_dir, 240, front_marker_rect=marker_rect)

        run1_dir = os.path.join(self.work_dir, 'run1')
        run2_dir = os.path.join(self.work_dir, 'run2')
        out1 = os.path.join(run1_dir, 'out.mp4')
        out2 = os.path.join(run2_dir, 'out.mp4')
        layout_path = os.path.join(dir_out, 'layout.json')

        env = dict(os.environ, INSERTS_DIR=inserts_dir)
        for out_mp4, wd, keep_arg in (
            (out1, os.path.join(self.work_dir, 'work1'), '59,60,120,179,180'),
            (out2, os.path.join(self.work_dir, 'work2'), ''),
        ):
            cmd = [
                sys.executable, COMPOSITE_PY,
                '--graphics-only',
                '--back', back_dir,
                '--front', front_dir,
                '--layout', layout_path,
                '--work-dir', wd,
                '--preset', 'ultrafast',
                '--out', out_mp4,
            ]
            if keep_arg:
                cmd += ['--keep', keep_arg]
            subprocess.run(cmd, env=env, check=True)

        # Two runs must produce identical MP4 and identical decoded raw frames.
        self.assertEqual(_sha256_file(out1), _sha256_file(out2))
        self.assertEqual(conform_mod.frames_sha256(out1), conform_mod.frames_sha256(out2))

        def load_kept(fidx):
            with Image.open(os.path.join(run1_dir, f'frame_{fidx:04d}.png')) as im:
                return np.asarray(im.convert('RGB'), dtype=np.int16)

        f59 = load_kept(59)
        f60 = load_kept(60)
        f120 = load_kept(120)
        f179 = load_kept(179)
        f180 = load_kept(180)

        rx, ry, rw, rh = rect
        cx, cy = rx + rw // 2, ry + rh // 2

        # Frame 59 (just before window) and frame 180 (just after window): back pass inside rect.
        self.assertTrue(np.array_equal(f59[cy, cx], BACK_RGB), f'f59 center={f59[cy, cx]}')
        self.assertTrue(np.array_equal(f180[cy, cx], BACK_RGB), f'f180 center={f180[cy, cx]}')

        # Frames 60, 120, 179 (inside window): insert pixel inside rect, back pass outside rect.
        for label, fr in (('f60', f60), ('f120', f120), ('f179', f179)):
            # Outside rect remains exact back pass.
            self.assertTrue(np.array_equal(fr[40, 40], BACK_RGB), f'{label} outside={fr[40, 40]}')
            # Inside rect (away from red moving box and front marker) is clearly green footage, not blue back.
            inside_px = fr[ry + 60, rx + 60]
            self.assertGreater(int(inside_px[1]) - int(inside_px[2]), 80, f'{label} inside={inside_px}')
            # Front-pass marker sits ON TOP of the pasted footage.
            self.assertTrue(np.array_equal(fr[225, 1450], FRONT_RGB), f'{label} marker={fr[225, 1450]}')

            # Rounded corners (radius 24): all 4 rect corner pixels stay pure back pass!
            corners = [
                (ry, rx),
                (ry, rx + rw - 1),
                (ry + rh - 1, rx),
                (ry + rh - 1, rx + rw - 1),
            ]
            for py, px in corners:
                self.assertTrue(
                    np.array_equal(fr[py, px], BACK_RGB),
                    f'{label} corner ({px},{py})={fr[py, px]} expected {BACK_RGB}',
                )

        # In --graphics-only mode, footage + push must keep moving (f60 != f179 inside the rect).
        diff = np.abs(f60[ry + 30:ry + rh - 30, rx + 30:rx + rw - 30] - f179[ry + 30:ry + rh - 30, rx + 30:rx + rw - 30])
        self.assertGreater(float(np.mean(diff)), 2.0, 'expected live insert motion in --graphics-only mode')

        # Also verify the build_shot.sh invocation (--graphics-only --back gfx --front gfx) preserves inserts.
        out_same = os.path.join(self.work_dir, 'same_pass', 'gfx.mp4')
        subprocess.run(
            [
                sys.executable, COMPOSITE_PY,
                '--graphics-only',
                '--back', back_dir,
                '--front', back_dir,
                '--layout', layout_path,
                '--work-dir', os.path.join(self.work_dir, 'work_same'),
                '--preset', 'ultrafast',
                '--keep', '60',
                '--out', out_same,
            ],
            env=env,
            check=True,
        )
        with Image.open(os.path.join(os.path.dirname(out_same), 'frame_0060.png')) as im:
            same_f60 = np.asarray(im.convert('RGB'), dtype=np.int16)
        self.assertGreater(int(same_f60[ry + 60, rx + 60, 1]) - int(same_f60[ry + 60, rx + 60, 2]), 80)

    # --- Capture rate 30 maps output frame k to source frame 30k ---
    def test_capture_rate_30_maps_output_frame_k_to_source_frame_30k(self):
        inserts_dir = os.path.join(self.work_dir, 'inputs')
        os.makedirs(inserts_dir, exist_ok=True)
        capture_src = os.path.join(inserts_dir, 'capture_numbered.mkv')

        # Build a 6 s (360-frame) 60p frame-number testsrc clip via ffmpeg drawtext=%{n}.
        cw, ch = 320, 180
        subprocess.run(
            [
                'ffmpeg', '-v', 'error', '-y',
                '-f', 'lavfi', '-i', f'testsrc=size={cw}x{ch}:rate=60:duration=6',
                '-vf', "drawtext=text='%{n}':x=20:y=20:fontsize=64:fontcolor=white:box=1:boxcolor=black",
                '-c:v', 'ffv1', '-level', '3', '-g', '1', '-pix_fmt', 'bgr0',
                capture_src,
            ],
            check=True,
        )

        src_frames = _decode_video_frames(capture_src, cw, ch)
        self.assertEqual(src_frames.shape[0], 360)

        # Conform at rate=30 for 12 output frames (source frames 0, 30, 60, ..., 330).
        conformed_a = os.path.join(self.work_dir, 'conformed_a.mkv')
        conformed_b = os.path.join(self.work_dir, 'conformed_b.mkv')
        for out_p in (conformed_a, conformed_b):
            subprocess.run(
                [
                    sys.executable, CONFORM_PY,
                    '--src', capture_src,
                    '--kind', 'capture',
                    '--width', str(cw),
                    '--height', str(ch),
                    '--fps', '60',
                    '--frames', '12',
                    '--rate', '30',
                    '--out', out_p,
                ],
                check=True,
            )

        # Deterministic conform across two runs.
        self.assertEqual(_sha256_file(conformed_a), _sha256_file(conformed_b))
        self.assertEqual(conform_mod.frames_sha256(conformed_a), conform_mod.frames_sha256(conformed_b))

        out_frames = _decode_video_frames(conformed_a, cw, ch)
        self.assertEqual(out_frames.shape[0], 12)
        for k in range(12):
            expected_n = 30 * k
            self.assertTrue(
                np.array_equal(out_frames[k], src_frames[expected_n]),
                f'output frame {k} did not match source frame {expected_n}',
            )
            # Confirm it is distinct from neighboring source frames (rules out off-by-one / round=near drift).
            self.assertFalse(
                np.array_equal(out_frames[k], src_frames[expected_n + 1]),
                f'output frame {k} unexpectedly matched source frame {expected_n + 1}',
            )
            if expected_n > 0:
                self.assertFalse(
                    np.array_equal(out_frames[k], src_frames[expected_n - 1]),
                    f'output frame {k} unexpectedly matched source frame {expected_n - 1}',
                )

        # Also verify end-to-end through composite.py: frame start_frame + k inside rect equals src_frames[30*k].
        rect = [800, 450, cw, ch]
        layout = {
            't0': 0.0,
            't1': 0.5,
            'fps': 60,
            'frames': [{'f': i, 'state': 'S1', 'state_id': 'B1', 'world': 'quantum', 'visible': False, 'box': None} for i in range(30)],
            'inserts': [{
                'id': 'cap_30x',
                'kind': 'capture',
                'src': 'capture_numbered.mkv',
                'start': 0.1,
                'end': 0.3,
                'start_frame': 6,
                'end_frame': 18,
                'src_in': 0.0,
                'rect': rect,
                'radius': 0,
                'rate': 30,
                'push': False,
            }],
        }
        layout_path = os.path.join(self.work_dir, 'cap_layout.json')
        with open(layout_path, 'w') as fh:
            json.dump(layout, fh)

        back_dir, front_dir = _make_pass_dirs(self.work_dir, 30)
        comp_dir = os.path.join(self.work_dir, 'cap_comp')
        comp_out = os.path.join(comp_dir, 'cap.mp4')
        subprocess.run(
            [
                sys.executable, COMPOSITE_PY,
                '--graphics-only',
                '--back', back_dir,
                '--front', front_dir,
                '--layout', layout_path,
                '--inserts-dir', inserts_dir,
                '--work-dir', os.path.join(self.work_dir, 'cap_work'),
                '--preset', 'ultrafast',
                '--keep', '5,6,7,11,17,18',
                '--out', comp_out,
            ],
            check=True,
        )

        rx, ry, rw, rh = rect
        for f_out_of_window in (5, 18):
            with Image.open(os.path.join(comp_dir, f'frame_{f_out_of_window:04d}.png')) as im:
                arr = np.asarray(im.convert('RGB'))
            self.assertTrue(np.array_equal(arr[ry + rh // 2, rx + rw // 2], BACK_RGB))

        for k in (0, 1, 5, 11):
            with Image.open(os.path.join(comp_dir, f'frame_{6 + k:04d}.png')) as im:
                arr = np.asarray(im.convert('RGB'))
            patch = arr[ry:ry + rh, rx:rx + rw]
            self.assertTrue(
                np.array_equal(patch, src_frames[30 * k]),
                f'composited frame {6 + k} patch != source frame {30 * k}',
            )

    def test_conform_rejects_tmp_output(self):
        with self.assertRaises(ValueError):
            conform_mod.conform_insert(
                src=__file__,
                out='/tmp/should_never_write.mkv',
                kind='footage',
                frames=60,
            )

    def test_panel_only_tsx_has_no_video_node_or_hex_literals(self):
        hex_re = re.compile(r'#[0-9a-fA-F]{3,8}\b')
        rgb_re = re.compile(r'\b(?:rgba?|hsla?)\s*\(', re.IGNORECASE)
        for fname in ('inserts.tsx', 'stagetest.tsx'):
            with open(os.path.join(SCENES_DIR, fname), encoding='utf-8') as fh:
                src = fh.read()
            code = re.sub(r'/\*[\s\S]*?\*/', '', src)
            code = re.sub(r'//[^\n]*', '', code)
            self.assertIsNone(hex_re.search(code), f'{fname} has hex literal')
            self.assertIsNone(rgb_re.search(code), f'{fname} has rgb/hsl literal')
            self.assertNotIn('<Video', code, f'{fname} must not render a Video node')
            self.assertNotIn('SilentVideo', code, f'{fname} must not contain SilentVideo')
            self.assertNotIn('playbackRate', code, f'{fname} must not use playbackRate')
        with open(os.path.join(SCENES_DIR, 'inserts.tsx'), encoding='utf-8') as fh:
            inserts_src = fh.read()
        self.assertIn('export function clipTime(', inserts_src)
        self.assertIn('MAX_FOOTAGE_SECONDS', inserts_src)
        self.assertIn('throw new Error', inserts_src)


if __name__ == '__main__':
    unittest.main()
