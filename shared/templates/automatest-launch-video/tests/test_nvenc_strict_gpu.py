#!/usr/bin/env python3
"""CPU-only unit tests for strict GPU / NVENC encode routing in template scripts."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.dirname(TESTS_DIR)
SCRATCH_ROOT = os.path.join(TEMPLATE_DIR, 'shot-work')

sys.path.insert(0, TEMPLATE_DIR)
import composite  # noqa: E402
import conform_insert  # noqa: E402
import render_presenter  # noqa: E402


class StrictGpuRoutingTest(unittest.TestCase):
    def setUp(self):
        os.makedirs(SCRATCH_ROOT, exist_ok=True)
        self.work_dir = os.path.join(SCRATCH_ROOT, f'strict-gpu-{os.getpid()}-{self._testMethodName}')
        if os.path.exists(self.work_dir):
            shutil.rmtree(self.work_dir)
        os.makedirs(self.work_dir, exist_ok=True)

    def tearDown(self):
        if os.path.exists(self.work_dir):
            shutil.rmtree(self.work_dir)

    @classmethod
    def tearDownClass(cls):
        if os.path.isdir(SCRATCH_ROOT) and not os.listdir(SCRATCH_ROOT):
            os.rmdir(SCRATCH_ROOT)

    def test_composite_refuses_silent_cpu_fallback_before_ffmpeg(self):
        layout_path = os.path.join(self.work_dir, 'layout.json')
        with open(layout_path, 'w') as fh:
            json.dump({'t0': 0.0, 't1': 0.1, 'fps': 60, 'frames': []}, fh)
        out_mp4 = os.path.join(self.work_dir, 'out.mp4')
        stderr = io.StringIO()
        with (
            mock.patch.object(composite.house_standards, 'is_strict_gpu_mode', return_value=True),
            mock.patch.object(composite.house_standards, 'nvenc_available', return_value=False),
            mock.patch.object(subprocess, 'Popen') as popen_mock,
            mock.patch.object(subprocess, 'run') as run_mock,
            contextlib.redirect_stderr(stderr),
        ):
            rc = composite.main([
                '--graphics-only',
                '--back', self.work_dir,
                '--front', self.work_dir,
                '--layout', layout_path,
                '--out', out_mp4,
            ])
        self.assertEqual(rc, 2)
        self.assertIn('h264_nvenc', stderr.getvalue())
        self.assertIn('refusing silent CPU', stderr.getvalue())
        popen_mock.assert_not_called()
        run_mock.assert_not_called()

    def test_composite_build_encode_args_nvenc_and_cpu_overrides(self):
        with (
            mock.patch.dict(os.environ, {'CHAOSCUT_STRICT_GPU': '1'}, clear=False),
            mock.patch.object(composite.house_standards, 'nvenc_available', return_value=True),
        ):
            nv_args = composite.build_encode_args(60, crf='15', preset='ultrafast')
            self.assertIn('h264_nvenc', nv_args)
            self.assertEqual(nv_args[nv_args.index('-cq') + 1], '15')
            self.assertEqual(nv_args[nv_args.index('-preset') + 1], 'p7')
            self.assertNotIn('-threads', nv_args)
            self.assertNotIn('+bitexact', nv_args)

            nv_p5 = composite.build_encode_args(60, preset='p5')
            self.assertEqual(nv_p5[nv_p5.index('-preset') + 1], 'p5')

        with (
            mock.patch.object(composite.house_standards, 'nvenc_available', return_value=False),
            mock.patch.object(composite.house_standards, 'is_strict_gpu_mode', return_value=True),
        ):
            cpu_args = composite.build_encode_args(60, allow_cpu_fallback=True, crf='14', preset='ultrafast')
            self.assertIn('libx264', cpu_args)
            self.assertEqual(cpu_args[cpu_args.index('-crf') + 1], '14')
            self.assertEqual(cpu_args[cpu_args.index('-preset') + 1], 'ultrafast')
            self.assertIn('-threads', cpu_args)
            self.assertIn('-fflags', cpu_args)
            self.assertIn('-flags', cpu_args)
            self.assertIn('+cgop+bitexact', cpu_args[cpu_args.index('-flags') + 1])
            self.assertNotIn('-flags:v', cpu_args)
            self.assertIn('-map_metadata', cpu_args)

    def test_conform_insert_mp4_strict_gpu_refusal_and_odd_dims(self):
        src = os.path.join(self.work_dir, 'src.mkv')
        with open(src, 'wb') as fh:
            fh.write(b'placeholder')
        out_mp4 = os.path.join(self.work_dir, 'nested', 'ins.mp4')

        with (
            mock.patch.object(conform_insert, '_reject_tmp'),
            mock.patch.object(conform_insert.house_standards, 'is_strict_gpu_mode', return_value=True),
            mock.patch.object(conform_insert.house_standards, 'nvenc_available', return_value=False),
            mock.patch.object(subprocess, 'run') as run_mock,
        ):
            with self.assertRaisesRegex(RuntimeError, 'refusing silent CPU'):
                conform_insert.conform_insert(
                    src=src,
                    out=out_mp4,
                    kind='footage',
                    width=320,
                    height=180,
                    fps=60,
                    frames=30,
                )
            self.assertFalse(os.path.exists(os.path.dirname(out_mp4)))
            run_mock.assert_not_called()

            with self.assertRaisesRegex(ValueError, r'\.mkv.*FFV1|--allow-cpu-fallback'):
                conform_insert.conform_insert(
                    src=src,
                    out=out_mp4,
                    kind='footage',
                    width=321,
                    height=180,
                    fps=60,
                    frames=30,
                )
            run_mock.assert_not_called()

        # Odd dims with explicit CPU fallback uses libx264 yuv444p + high444.
        with (
            mock.patch.dict(os.environ, {'CHAOSCUT_STRICT_GPU': '1'}, clear=False),
            mock.patch.object(conform_insert.house_standards, 'nvenc_available', return_value=True),
        ):
            odd_args = conform_insert._resolve_mp4_encode_args(321, 180, 60, allow_cpu_fallback=True)
            self.assertIn('libx264', odd_args)
            self.assertEqual(odd_args[odd_args.index('-pix_fmt') + 1], 'yuv444p')
            self.assertEqual(odd_args[odd_args.index('-profile:v') + 1], 'high444')
            self.assertEqual(odd_args[odd_args.index('-crf') + 1], '12')
            self.assertIn('+faststart', odd_args)

            even_nv = conform_insert._resolve_mp4_encode_args(320, 180, 60, allow_cpu_fallback=False)
            self.assertIn('h264_nvenc', even_nv)
            self.assertEqual(even_nv[even_nv.index('-cq') + 1], '12')
            self.assertIn('+faststart', even_nv)
            self.assertNotIn('-threads', even_nv)
            self.assertNotIn('-flags:v', even_nv)

    def test_conform_insert_cli_returns_2_on_strict_gpu_refusal(self):
        src = os.path.join(self.work_dir, 'src.mkv')
        with open(src, 'wb') as fh:
            fh.write(b'placeholder')
        out_mp4 = os.path.join(self.work_dir, 'ins.mp4')
        stderr = io.StringIO()
        with (
            mock.patch.object(conform_insert, '_reject_tmp'),
            mock.patch.object(conform_insert.house_standards, 'is_strict_gpu_mode', return_value=True),
            mock.patch.object(conform_insert.house_standards, 'nvenc_available', return_value=False),
            mock.patch.object(subprocess, 'run') as run_mock,
            mock.patch.object(sys, 'argv', [
                'conform_insert.py', '--src', src, '--kind', 'footage', '--out', out_mp4,
                '--width', '320', '--height', '180', '--fps', '60', '--frames', '30',
            ]),
            contextlib.redirect_stderr(stderr),
        ):
            rc = conform_insert.main()
        self.assertEqual(rc, 2)
        self.assertIn('refusing silent CPU', stderr.getvalue())
        run_mock.assert_not_called()

    def test_conform_insert_cli_odd_dims_returns_2(self):
        src = os.path.join(self.work_dir, 'src.mkv')
        with open(src, 'wb') as fh:
            fh.write(b'placeholder')
        out_mp4 = os.path.join(self.work_dir, 'odd.mp4')
        stderr = io.StringIO()
        with (
            mock.patch.object(conform_insert, '_reject_tmp'),
            mock.patch.object(conform_insert.house_standards, 'is_strict_gpu_mode', return_value=True),
            mock.patch.object(conform_insert.house_standards, 'nvenc_available', return_value=False),
            mock.patch.object(subprocess, 'run') as run_mock,
            mock.patch.object(sys, 'argv', [
                'conform_insert.py', '--src', src, '--kind', 'footage', '--out', out_mp4,
                '--width', '321', '--height', '180', '--fps', '60', '--frames', '30',
            ]),
            contextlib.redirect_stderr(stderr),
        ):
            rc = conform_insert.main()
        self.assertEqual(rc, 2)
        self.assertIn('FFV1', stderr.getvalue())
        self.assertNotIn('Traceback', stderr.getvalue())
        run_mock.assert_not_called()

    def test_render_presenter_odd_ab_size_returns_2_and_bt709_vf_wired(self):
        out_dir = os.path.join(self.work_dir, 'pres_odd')
        stderr = io.StringIO()
        with (
            mock.patch.object(subprocess, 'Popen') as popen_mock,
            contextlib.redirect_stderr(stderr),
        ):
            with self.assertRaises(SystemExit) as ctx:
                render_presenter.main([
                    '--pkg', self.work_dir,
                    '--wav', os.path.join(self.work_dir, 'voice.wav'),
                    '--t0', '0',
                    '--t1', '1',
                    '--text-from', os.path.join(self.work_dir, 'words.json'),
                    '--ab-bg', os.path.join(self.work_dir, 'bg.png'),
                    '--ab-size', '1081',
                    '--out', out_dir,
                ])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn('invalid --ab-size', stderr.getvalue())
        popen_mock.assert_not_called()

        with open(os.path.join(TEMPLATE_DIR, 'render_presenter.py'), encoding='utf-8') as fh:
            src = fh.read()
        self.assertIn("'-vf', 'scale=out_color_matrix=bt709:out_range=tv'", src)

    def test_render_presenter_cleans_up_rg_if_ab_bg_fails_after_spawn(self):
        out_dir = os.path.join(self.work_dir, 'pres_cleanup')
        pkg_dir = os.path.join(self.work_dir, 'pkg')
        os.makedirs(pkg_dir, exist_ok=True)
        with open(os.path.join(pkg_dir, 'character.json'), 'w') as fh:
            json.dump({
                'character_id': 'test',
                'canvas': {'width': 10, 'height': 10, 'source_scale': 1, 'source_offset': [0, 0]},
                'pivot_head': [5, 5],
                'layers': {},
                'rhubarb_map': {'X': 'm'},
            }, fh)
        with open(os.path.join(self.work_dir, 'words.json'), 'w') as fh:
            json.dump([], fh)
        rg_proc = mock.Mock()
        rg_proc.poll.return_value = None
        rg_proc.stdin = mock.Mock()
        rg_proc.stdin.close.side_effect = BrokenPipeError('pipe closed')
        rg_proc.wait.return_value = 0

        def _fake_run(cmd, check=True):
            if '-o' in cmd:
                mouth_path = cmd[cmd.index('-o') + 1]
                with open(mouth_path, 'w') as mf:
                    json.dump({'mouthCues': []}, mf)
            else:
                with open(cmd[-1], 'wb') as wf:
                    wf.write(b'\x00' * 44 + b'\x00' * 4410)

        with (
            mock.patch.object(render_presenter.house_standards, 'resolve_final_encode_args', return_value=['-c:v', 'libx264']),
            mock.patch.object(render_presenter, 'compute_idle_motion', return_value={
                'tt': [0.0, 0.016], 'lid': ['none'] * 2, 'breath': [0.0] * 2, 'head_M': [None] * 2, 'body_M': [None] * 2,
            }),
            mock.patch.object(render_presenter, 'subprocess') as sp_mock,
        ):
            sp_mock.PIPE = subprocess.PIPE
            sp_mock.run.side_effect = _fake_run
            sp_mock.Popen.return_value = rg_proc
            with self.assertRaises(ValueError):
                render_presenter.main([
                    '--pkg', pkg_dir,
                    '--wav', os.path.join(self.work_dir, 'voice.wav'),
                    '--t0', '0',
                    '--t1', '0.03',
                    '--text-from', os.path.join(self.work_dir, 'words.json'),
                    '--ab-bg', os.path.join(self.work_dir, 'bg.png'),
                    '--ab-crop', 'bad-crop',
                    '--out', out_dir,
                ])
        rg_proc.kill.assert_called_once_with()
        rg_proc.wait.assert_called_once_with()

    def test_render_presenter_ab_bg_refuses_silent_cpu_fallback_before_pipes(self):
        out_dir = os.path.join(self.work_dir, 'pres_out')
        stderr = io.StringIO()
        with (
            mock.patch.object(render_presenter.house_standards, 'is_strict_gpu_mode', return_value=True),
            mock.patch.object(render_presenter.house_standards, 'nvenc_available', return_value=False),
            mock.patch.object(subprocess, 'Popen') as popen_mock,
            mock.patch.object(subprocess, 'run') as run_mock,
            contextlib.redirect_stderr(stderr),
        ):
            with self.assertRaises(SystemExit) as ctx:
                render_presenter.main([
                    '--pkg', self.work_dir,
                    '--wav', os.path.join(self.work_dir, 'voice.wav'),
                    '--t0', '0',
                    '--t1', '1',
                    '--text-from', os.path.join(self.work_dir, 'words.json'),
                    '--ab-bg', os.path.join(self.work_dir, 'bg.png'),
                    '--out', out_dir,
                ])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn('refusing silent CPU', stderr.getvalue())
        self.assertFalse(os.path.exists(out_dir))
        popen_mock.assert_not_called()
        run_mock.assert_not_called()

    def test_render_presenter_without_ab_bg_skips_final_encode_resolution(self):
        out_dir = os.path.join(self.work_dir, 'pres_no_ab')
        with (
            mock.patch.object(render_presenter.house_standards, 'resolve_final_encode_args') as resolve_mock,
            self.assertRaises(FileNotFoundError),
        ):
            render_presenter.main([
                '--pkg', self.work_dir,
                '--wav', os.path.join(self.work_dir, 'voice.wav'),
                '--t0', '0',
                '--t1', '1',
                '--text-from', os.path.join(self.work_dir, 'words.json'),
                '--out', out_dir,
            ])
        resolve_mock.assert_not_called()


if __name__ == '__main__':
    unittest.main()
