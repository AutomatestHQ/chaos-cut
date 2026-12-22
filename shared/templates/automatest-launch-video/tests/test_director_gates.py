#!/usr/bin/env python3
"""CPU-only self-tests for director.py plan gates, word-onset snapping, and state tiling."""
import json
import os
import shutil
import subprocess
import sys
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.dirname(TESTS_DIR)
DIRECTOR_PY = os.path.join(TEMPLATE_DIR, 'director.py')
SCRATCH_ROOT = os.path.join(TEMPLATE_DIR, 'shot-work')


def _make_words(entries):
    """Build Whisper-style segments list from (word, start, end) tuples."""
    return [{'words': [{'w': w, 's': s, 'e': e} for w, s, e in entries]}]


def _default_words():
    # Words spanning 5.0 s .. 20.0 s (every 1.0 s from 10.0 to 19.0, plus context words).
    entries = [
        ('ancient', 5.0, 5.4),     # > 3 s before t0=10.0 (outside 3 s context)
        ('earlier', 8.2, 8.6),     # within 3 s context before t0=10.0
        ('welcome', 10.0, 10.4),
        ('every', 11.0, 11.4),
        ('working', 12.0, 12.4),
        ('contract', 13.0, 13.4),
        ('keeps', 14.0, 14.4),
        ('agents', 15.0, 15.4),
        ('aligned', 16.0, 16.4),
        ('through', 17.0, 17.4),
        ('one', 18.0, 18.4),
        ('loop', 19.0, 19.4),
    ]
    return _make_words(entries)


def _passing_spec():
    # 10 s shot (10.0 .. 20.0):
    #   B1 S3 (full-bleed): 10.0 .. 13.0  (3.0 s = 30% >= 25%)
    #   B2 S1 (presenter):  13.0 .. 16.0  (3.0 s = 30% <= 35%, hard cut on word onset 13.0)
    #   B3 S2 (presenter):  16.0 .. 20.0  (4.0 s = 40%, spring move; hosting S1+S2 = 70% >= 40%, presenter = 70% >= 55%)
    # All states <= 4.0 s <= 8.0 s; layout events <= 4.0 s <= 10.0 s; default boxes >= 48 px margins.
    return {
        'id': 'selftest_pass',
        't0': 10.0,
        't1': 20.0,
        'fps': 60,
        'states': [
            {'id': 'B1', 'state': 'S3', 'world': 'automatest', 'start': 10.0},
            {'id': 'B2', 'state': 'S1', 'world': 'quantum', 'start': 13.0},
            {'id': 'B3', 'state': 'S2', 'world': 'quantum', 'start': 16.0},
        ],
        'keywords': [
            {'text': 'working contract', 'start': 12.0, 'end': 14.0},
        ],
    }


class DirectorGatesTest(unittest.TestCase):
    def setUp(self):
        os.makedirs(SCRATCH_ROOT, exist_ok=True)
        self.work_dir = os.path.join(SCRATCH_ROOT, f'director-test-{os.getpid()}-{self._testMethodName}')
        if os.path.exists(self.work_dir):
            shutil.rmtree(self.work_dir)
        os.makedirs(self.work_dir, exist_ok=True)

    def tearDown(self):
        if os.path.exists(self.work_dir):
            shutil.rmtree(self.work_dir)

    def _run_director(self, spec, words=None, extra_args=None):
        spec_path = os.path.join(self.work_dir, 'spec.json')
        words_path = os.path.join(self.work_dir, 'words.json')
        result_dir = os.path.join(self.work_dir, 'result')
        with open(spec_path, 'w') as f:
            json.dump(spec, f)
        with open(words_path, 'w') as f:
            json.dump(words if words is not None else _default_words(), f)
        cmd = [sys.executable, DIRECTOR_PY, '--spec', spec_path, '--words', words_path, '--out', result_dir]
        if extra_args:
            cmd.extend(extra_args)
        proc = subprocess.run(cmd, capture_output=True, text=True)
        with open(os.path.join(result_dir, 'director_report.json')) as f:
            report = json.load(f)
        with open(os.path.join(result_dir, 'cues.json')) as f:
            cues = json.load(f)
        return proc.returncode, report, cues, proc.stdout + proc.stderr

    def test_passing_plan_exits_zero(self):
        rc, report, _, _ = self._run_director(_passing_spec())
        self.assertEqual(rc, 0)
        self.assertEqual(report['verdict'], 'PASS')
        for name, gate in report['gates'].items():
            self.assertTrue(gate['pass'], f'expected {name} to pass: {gate}')

    def test_layout_event_gap_gt_10s_fails(self):
        # 12 s shot with words every second, but no layout event for 11 s -> fails layout_event_gap_le_10s.
        spec = {
            'id': 'gap_fail',
            't0': 10.0,
            't1': 22.0,
            'fps': 60,
            'pacing_gates': False,
            'excerpt': True,
            'states': [
                {'id': 'B1', 'state': 'S1', 'world': 'automatest', 'start': 10.0},
                {'id': 'B2', 'state': 'S2', 'world': 'quantum', 'start': 21.0},
            ],
            'keywords': [],
        }
        words = _make_words([(f'w{i}', 10.0 + i, 10.4 + i) for i in range(12)])
        rc, report, _, _ = self._run_director(spec, words=words)
        self.assertEqual(rc, 1)
        self.assertEqual(report['verdict'], 'FAIL')
        self.assertFalse(report['gates']['layout_event_gap_le_10s']['pass'])
        self.assertNotIn('spoken words', str(report['gates']['layout_event_gap_le_10s']['value']).lower())

    def test_layout_event_gap_counts_inserts_in_out(self):
        # Same 12 s excerpt with an insert splitting the 11 s stretch -> max gap 5.0 s <= 10 s -> PASS.
        spec = {
            'id': 'gap_insert_pass',
            't0': 10.0,
            't1': 22.0,
            'fps': 60,
            'pacing_gates': False,
            'excerpt': True,
            'states': [
                {'id': 'B1', 'state': 'S1', 'world': 'automatest', 'start': 10.0},
                {'id': 'B2', 'state': 'S2', 'world': 'quantum', 'start': 21.0},
            ],
            'keywords': [],
            'inserts': [{'id': 'I1', 'kind': 'footage', 'src': 'clip.mp4', 'rect': [160, 120, 640, 360], 'start': 15.0, 'end': 17.0}],
        }
        words = _make_words([(f'w{i}', 10.0 + i, 10.4 + i) for i in range(12)])
        rc, report, cues, _ = self._run_director(spec, words=words)
        self.assertEqual(rc, 0)
        self.assertTrue(report['gates']['layout_event_gap_le_10s']['pass'])
        self.assertEqual(len(cues['inserts']), 1)

    def test_state_change_gt_8s_fails(self):
        # 12 s shot: B1 S3 (3.0 s = 25%), B2 S2 (9.0 s = 75% > 8.0 s).
        spec = {
            'id': 'state_change_fail',
            't0': 10.0,
            't1': 22.0,
            'fps': 60,
            'states': [
                {'id': 'B1', 'state': 'S3', 'world': 'automatest', 'start': 10.0},
                {'id': 'B2', 'state': 'S2', 'world': 'quantum', 'start': 13.0},
            ],
            'keywords': [],
        }
        words = _make_words([(f'w{i}', 10.0 + i, 10.4 + i) for i in range(12)])
        rc, report, _, _ = self._run_director(spec, words=words)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['state_change_at_least_every_8s']['pass'])
        # Confirm other gates stay green so this specifically tests the 8 s threshold.
        for other in ('layout_event_gap_le_10s', 'presenter_on_screen_ge_55pct', 'hosting_ge_40pct', 's1_le_35pct', 'full_bleed_ge_25pct', 'presenter_box_side_margins_ge_48px'):
            self.assertTrue(report['gates'][other]['pass'], other)

    def test_presenter_below_55pct_fails(self):
        # 10 s shot: 6.0 s full-bleed (S3 + S5) and 4.0 s presenter (S2) = 40% < 55% (hosting = 40% >= 40%).
        spec = _passing_spec()
        spec['states'] = [
            {'id': 'B1', 'state': 'S3', 'world': 'automatest', 'start': 10.0},
            {'id': 'B2', 'state': 'S5', 'world': 'quantum', 'start': 13.0},
            {'id': 'B3', 'state': 'S2', 'world': 'quantum', 'start': 16.0},
        ]
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['presenter_on_screen_ge_55pct']['pass'])
        for other in ('state_change_at_least_every_8s', 'hosting_ge_40pct', 's1_le_35pct', 'full_bleed_ge_25pct', 'layout_event_gap_le_10s', 'presenter_box_side_margins_ge_48px'):
            self.assertTrue(report['gates'][other]['pass'], other)

    def test_hosting_below_40pct_fails(self):
        # 10 s shot: S3 3.0 s (30%), S4 4.0 s (40%, corner not hosting), S2 3.0 s (30% hosting < 40%).
        # Presenter share = S4+S2 = 70% >= 55%, so ONLY hosting_ge_40pct fails.
        spec = _passing_spec()
        spec['states'] = [
            {'id': 'B1', 'state': 'S3', 'world': 'automatest', 'start': 10.0},
            {'id': 'B2', 'state': 'S4', 'world': 'quantum', 'start': 13.0},
            {'id': 'B3', 'state': 'S2', 'world': 'quantum', 'start': 17.0},
        ]
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['hosting_ge_40pct']['pass'])
        for other in ('state_change_at_least_every_8s', 'presenter_on_screen_ge_55pct', 's1_le_35pct', 'full_bleed_ge_25pct', 'layout_event_gap_le_10s', 'presenter_box_side_margins_ge_48px'):
            self.assertTrue(report['gates'][other]['pass'], other)

    def test_s1_above_35pct_fails(self):
        # 10 s shot: S3 3.0 s (30%), S1 4.0 s (40% > 35%), S2 3.0 s (30%).
        # Presenter = 70% >= 55%, hosting = 70% >= 40%, so ONLY s1_le_35pct fails.
        spec = _passing_spec()
        spec['states'] = [
            {'id': 'B1', 'state': 'S3', 'world': 'automatest', 'start': 10.0},
            {'id': 'B2', 'state': 'S1', 'world': 'quantum', 'start': 13.0},
            {'id': 'B3', 'state': 'S2', 'world': 'quantum', 'start': 17.0},
        ]
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['s1_le_35pct']['pass'])
        for other in ('state_change_at_least_every_8s', 'presenter_on_screen_ge_55pct', 'hosting_ge_40pct', 'full_bleed_ge_25pct', 'layout_event_gap_le_10s', 'presenter_box_side_margins_ge_48px'):
            self.assertTrue(report['gates'][other]['pass'], other)

    def test_full_bleed_below_25pct_fails(self):
        # 10 s shot: 2.0 s full-bleed (20% < 25%) and 8.0 s presenter (S1 3 s = 30% + S2 5 s = 50%).
        spec = _passing_spec()
        spec['states'] = [
            {'id': 'B1', 'state': 'S3', 'world': 'automatest', 'start': 10.0},
            {'id': 'B2', 'state': 'S1', 'world': 'quantum', 'start': 12.0},
            {'id': 'B3', 'state': 'S2', 'world': 'quantum', 'start': 15.0},
        ]
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['full_bleed_ge_25pct']['pass'])
        for other in ('state_change_at_least_every_8s', 'presenter_on_screen_ge_55pct', 'hosting_ge_40pct', 's1_le_35pct', 'layout_event_gap_le_10s', 'presenter_box_side_margins_ge_48px'):
            self.assertTrue(report['gates'][other]['pass'], other)

    def test_pacing_false_without_excerpt_fails(self):
        # pacing_gates: false without excerpt: true must fail pacing_override_only_for_excerpts.
        spec = {
            'id': 'no_excerpt_flag',
            't0': 10.0,
            't1': 14.0,
            'fps': 60,
            'pacing_gates': False,
            'states': [{'id': 'B1', 'state': 'S1', 'world': 'automatest', 'start': 10.0}],
            'keywords': [],
        }
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['pacing_override_only_for_excerpts']['pass'])

    def test_pacing_false_with_excerpt_passes(self):
        # Style-frame excerpt carrying both pacing_gates: false and excerpt: true is allowed without --full-render.
        spec = {
            'id': 'allowed_excerpt',
            't0': 10.0,
            't1': 14.0,
            'fps': 60,
            'pacing_gates': False,
            'excerpt': True,
            'states': [{'id': 'B1', 'state': 'S1', 'world': 'automatest', 'start': 10.0}],
            'keywords': [],
        }
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 0)
        self.assertEqual(report['verdict'], 'PASS')
        self.assertTrue(report['gates']['pacing_override_only_for_excerpts']['pass'])
        self.assertTrue(report['gates']['hosting_ge_40pct']['pass'])
        self.assertTrue(report['gates']['s1_le_35pct']['pass'])

    def test_full_render_refuses_pacing_false_and_excerpt(self):
        spec = {
            'id': 'excerpt_full_render',
            't0': 10.0,
            't1': 14.0,
            'fps': 60,
            'pacing_gates': False,
            'excerpt': True,
            'states': [{'id': 'B1', 'state': 'S1', 'world': 'automatest', 'start': 10.0}],
            'keywords': [],
        }
        rc, report, _, _ = self._run_director(spec, extra_args=['--full-render'])
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['pacing_override_only_for_excerpts']['pass'])

    def test_full_render_refuses_excerpt_true_even_when_pacing_true(self):
        spec = _passing_spec()
        spec['excerpt'] = True
        rc, report, _, _ = self._run_director(spec, extra_args=['--full-render'])
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['pacing_override_only_for_excerpts']['pass'])

    def test_full_render_allows_normal_passing_plan(self):
        rc, report, _, _ = self._run_director(_passing_spec(), extra_args=['--full-render'])
        self.assertEqual(rc, 0)
        self.assertTrue(report['gates']['pacing_override_only_for_excerpts']['pass'])

    def test_side_margins_below_48px_fails_via_boxes(self):
        # Override S2 box so right edge is 1500 + 650*0.625 = 1906.25 > 1920 - 48 (1872).
        spec = _passing_spec()
        spec['boxes'] = {'S2': {'cx': 1500, 'bottom': 1080, 'h': 650}}
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['presenter_box_side_margins_ge_48px']['pass'])
        for other in ('state_change_at_least_every_8s', 'presenter_on_screen_ge_55pct', 'full_bleed_ge_25pct', 'layout_event_gap_le_10s'):
            self.assertTrue(report['gates'][other]['pass'], other)

    def test_side_margins_below_48px_fails_via_state_box(self):
        # Override per-state S1 box so left edge is 500 - 770*0.625 = 18.75 < 48.
        spec = _passing_spec()
        spec['states'][1]['box'] = {'cx': 500, 'bottom': 1080, 'h': 770}
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['presenter_box_side_margins_ge_48px']['pass'])

    def test_hard_cut_snaps_within_3_frames_and_passes(self):
        # Hard cut S3 -> S1 starts 2 frames (-0.033 s) before word 'contract' at 13.0 -> snaps to 13.0 (rel 3.0).
        spec = _passing_spec()
        spec['states'][1]['start'] = 13.0 - (2.0 / 60.0)
        rc, report, cues, _ = self._run_director(spec)
        self.assertEqual(rc, 0)
        self.assertTrue(report['gates']['hard_cuts_on_word_onset_le_1_frame']['pass'])
        self.assertAlmostEqual(cues['states'][1]['start'], 3.0, places=3)

    def test_hard_cut_gt_1_frame_after_snapping_fails(self):
        # Hard cut S3 -> S1 starts 5 frames (0.0833 s) after 13.0 (outside 3-frame snap window -> > 1 frame error).
        spec = _passing_spec()
        spec['states'][1]['start'] = 13.0 + (5.0 / 60.0)
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['hard_cuts_on_word_onset_le_1_frame']['pass'])

    def test_states_with_explicit_end_tiling_passes(self):
        spec = _passing_spec()
        spec['states'][0]['end'] = 13.0
        spec['states'][1]['end'] = 16.0
        spec['states'][2]['end'] = 20.0
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 0)
        self.assertTrue(report['gates']['states_tile_shot_no_gaps_overlaps']['pass'])

    def test_states_with_gap_at_shot_start_fails(self):
        spec = _passing_spec()
        spec['states'][0]['start'] = 10.5
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['states_tile_shot_no_gaps_overlaps']['pass'])

    def test_states_with_mid_shot_gap_fails(self):
        spec = _passing_spec()
        spec['states'][0]['end'] = 12.5   # 0.5 s gap before B2 start at 13.0
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['states_tile_shot_no_gaps_overlaps']['pass'])

    def test_states_with_end_gap_fails(self):
        spec = _passing_spec()
        spec['states'][2]['end'] = 19.5   # 0.5 s gap before t1=20.0
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['states_tile_shot_no_gaps_overlaps']['pass'])

    def test_states_with_explicit_overlap_fails(self):
        spec = _passing_spec()
        spec['states'][0]['end'] = 13.5   # 0.5 s overlap with B2 start at 13.0
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['states_tile_shot_no_gaps_overlaps']['pass'])

    def test_states_with_unordered_overlap_fails(self):
        spec = _passing_spec()
        spec['states'][2]['start'] = 13.0  # same start as B2 -> overlap/unordered
        rc, report, _, _ = self._run_director(spec)
        self.assertEqual(rc, 1)
        self.assertFalse(report['gates']['states_tile_shot_no_gaps_overlaps']['pass'])


if __name__ == '__main__':
    unittest.main()
