#!/usr/bin/env python3
"""CPU-only self-tests for build_shot.sh syntax and safe python3 -c argument passing."""
import json
import os
import re
import shutil
import subprocess
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATE_DIR = os.path.dirname(TESTS_DIR)
BUILD_SHOT_SH = os.path.join(TEMPLATE_DIR, 'build_shot.sh')
FREEZE_FIXTURE_SH = os.path.join(TEMPLATE_DIR, 'qa', 'freeze_negative_fixture.sh')
SCRATCH_ROOT = os.path.join(TEMPLATE_DIR, 'shot-work')


class BuildShotShellTest(unittest.TestCase):
    def setUp(self):
        os.makedirs(SCRATCH_ROOT, exist_ok=True)
        self.work_dir = os.path.join(SCRATCH_ROOT, f"shell test 'quoted' {os.getpid()}")
        if os.path.exists(self.work_dir):
            shutil.rmtree(self.work_dir)
        os.makedirs(self.work_dir, exist_ok=True)

    def tearDown(self):
        if os.path.exists(self.work_dir):
            shutil.rmtree(self.work_dir)

    def test_bash_syntax_ok(self):
        proc = subprocess.run(['bash', '-n', BUILD_SHOT_SH], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_python_c_calls_have_no_shell_interpolation(self):
        with open(BUILD_SHOT_SH) as f:
            src = f.read()
        # Every python3 -c invocation must use a single-quoted code string (no double-quoted $VAR expansion).
        double_quoted = re.findall(r'python3\s+-c\s+"[^"]*"', src)
        self.assertEqual(double_quoted, [], f'Found shell-interpolated python3 -c: {double_quoted}')
        single_quoted = re.findall(r"python3\s+-c\s+'[^']*'", src)
        self.assertGreaterEqual(len(single_quoted), 3, 'Expected DUR, HALF, and MUX_GUARD python3 -c calls')
        for snippet in single_quoted:
            self.assertNotIn('$', snippet, f'Unexpected shell var inside python3 -c: {snippet}')
            self.assertIn('sys.argv', snippet, f'Expected sys.argv inside python3 -c: {snippet}')

    def test_dur_and_half_handle_spaces_and_quotes_in_work_path(self):
        cues_path = os.path.join(self.work_dir, 'cues.json')
        with open(cues_path, 'w') as f:
            json.dump({'t0': 10.25, 't1': 16.75}, f)

        # Extract the exact DUR and HALF lines from build_shot.sh and run them in bash.
        with open(BUILD_SHOT_SH) as f:
            lines = f.read().splitlines()
        dur_line = [ln for ln in lines if 'read -r T0 T1 DUR' in ln][0]
        half_line = [ln for ln in lines if ln.startswith('HALF=')][0]
        script = f'set -euo pipefail\nWORK="$1"\n{dur_line}\n{half_line}\nprintf "%s %s %s %s\\n" "$T0" "$T1" "$DUR" "$HALF"\n'
        proc = subprocess.run(['bash', '-c', script, '_', self.work_dir], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout.strip(), '10.25 16.75 6.5 3.25')

    def test_local_env_exports_to_child_processes(self):
        with open(BUILD_SHOT_SH) as f:
            lines = f.read().splitlines()
        env_lines = [ln for ln in lines if 'local.env' in ln and not ln.lstrip().startswith('#')]
        self.assertEqual(len(env_lines), 1, f'Expected one local.env sourcing line, got: {env_lines}')
        env_line = env_lines[0]
        self.assertIn('set -a; . ./local.env; set +a', env_line)

        with open(os.path.join(self.work_dir, 'local.env'), 'w') as f:
            f.write(
                'RUN_WRAPPER=fixture-wrapper\n'
                'CHROME_BIN=fixture-chrome-bin\n'
                'RHUBARB=fixture-rhubarb-bin\n'
            )

        script = (
            'set -euo pipefail\n'
            'cd "$1"\n'
            f'{env_line}\n'
            'UNEXPORTED_AFTER=should_not_leak\n'
            'python3 -c \'import json, os; print(json.dumps({'
            '"RUN_WRAPPER": os.environ.get("RUN_WRAPPER"), '
            '"CHROME_BIN": os.environ.get("CHROME_BIN"), '
            '"RHUBARB": os.environ.get("RHUBARB"), '
            '"UNEXPORTED_AFTER": os.environ.get("UNEXPORTED_AFTER")'
            '}))\'\n'
        )
        proc = subprocess.run(['bash', '-c', script, '_', self.work_dir], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        seen = json.loads(proc.stdout.strip())
        self.assertEqual(seen['RUN_WRAPPER'], 'fixture-wrapper')
        self.assertEqual(seen['CHROME_BIN'], 'fixture-chrome-bin')
        self.assertEqual(seen['RHUBARB'], 'fixture-rhubarb-bin')
        self.assertIsNone(seen['UNEXPORTED_AFTER'], 'set +a must stop exporting subsequent shell variables')

    def test_freeze_negative_fixture_syntax_and_no_swallowed_errors(self):
        proc = subprocess.run(['bash', '-n', FREEZE_FIXTURE_SH], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(FREEZE_FIXTURE_SH) as f:
            src = f.read()
        self.assertNotIn('|| true', src, 'freeze_negative_fixture.sh must check ffmpeg exit codes, not swallow them')
        # Missing/corrupt input must cause ffmpeg to fail non-zero rather than silently continuing.
        bad_in = os.path.join(self.work_dir, 'missing.mp4')
        out_dir = os.path.join(self.work_dir, 'freeze_out')
        res = subprocess.run(['bash', FREEZE_FIXTURE_SH, bad_in, out_dir], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)


if __name__ == '__main__':
    unittest.main()
