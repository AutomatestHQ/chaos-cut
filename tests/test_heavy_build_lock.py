#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Unit and cross-process tests for Issue #156 heavy-build mutex routing (`ce-heavy-build.lock`)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
SHARED_SCRIPTS = REPO_ROOT / "shared" / "scripts"
LOCK_SH = SHARED_SCRIPTS / "heavy_build_lock.sh"
LOCK_PY = SHARED_SCRIPTS / "heavy_build_lock.py"

if str(SHARED_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SHARED_SCRIPTS))

import heavy_build_lock  # noqa: E402


class TestHeavyBuildLockIssue156(unittest.TestCase):
    def setUp(self) -> None:
        self._saved_env = {
            k: os.environ.get(k)
            for k in (heavy_build_lock.ENV_LOCK_HELD, heavy_build_lock.ENV_LOCK_PATH)
        }
        os.environ.pop(heavy_build_lock.ENV_LOCK_HELD, None)
        os.environ.pop(heavy_build_lock.ENV_LOCK_PATH, None)

    def tearDown(self) -> None:
        for k, v in self._saved_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def test_1_python_and_shell_lock_acquisition_and_mutual_exclusion(self) -> None:
        if os.name != "posix" or not shutil.which("flock"):
            self.skipTest("POSIX flock(1) required for cross-process exclusion test")
        import fcntl

        with tempfile.TemporaryDirectory() as td:
            lock_file = Path(td) / "ce-heavy-build.lock"
            events_file = Path(td) / "events.jsonl"

            # Subprocess A holds the advisory flock via heavy_build_lock.sh until stdin EOF.
            holder_py = (
                "import json, sys; "
                "print('LOCKED', flush=True); "
                "sys.stdin.read(); "
                f"open({str(events_file)!r}, 'a').write(json.dumps({{'who':'A','phase':'release'}}) + '\\n')"
            )
            env_clean = {
                k: v for k, v in os.environ.items()
                if k not in (heavy_build_lock.ENV_LOCK_HELD, heavy_build_lock.ENV_LOCK_PATH)
            }
            p_a = subprocess.Popen(
                ["bash", str(LOCK_SH), "--lock", str(lock_file), "--", sys.executable, "-c", holder_py],
                env=env_clean,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            p_b = None
            try:
                assert p_a.stdout is not None and p_a.stdin is not None
                ready_line = p_a.stdout.readline().strip()
                self.assertEqual(ready_line, "LOCKED")

                # Verify non-blocking probe sees the lock as exclusively held by A.
                probe_fd = os.open(str(lock_file), os.O_RDWR)
                try:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(probe_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                finally:
                    os.close(probe_fd)

                # Subprocess B signals WAITING before blocking on the SAME lock file via Python heavy_build_lock.
                waiter_py = (
                    "import json, sys\n"
                    f"sys.path.insert(0, {str(SHARED_SCRIPTS)!r})\n"
                    "import heavy_build_lock\n"
                    "print('WAITING', flush=True)\n"
                    f"with heavy_build_lock.heavy_build_lock({str(lock_file)!r}) as st:\n"
                    f"    open({str(events_file)!r}, 'a').write(json.dumps({{'who':'B','acquired':st['acquired']}}) + '\\n')\n"
                )
                p_b = subprocess.Popen(
                    [sys.executable, "-c", waiter_py],
                    env=env_clean,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                )
                assert p_b.stdout is not None
                self.assertEqual(p_b.stdout.readline().strip(), "WAITING")
                # Confirm B is still blocked while A holds the lock.
                self.assertIsNone(p_b.poll())

                # Release A deterministically via stdin EOF, then wait for both A and B.
                out_a, err_a = p_a.communicate(input="", timeout=10)
                out_b, err_b = p_b.communicate(timeout=10)
            finally:
                if p_a.poll() is None:
                    p_a.kill()
                    p_a.wait(timeout=5)
                if p_b is not None and p_b.poll() is None:
                    p_b.kill()
                    p_b.wait(timeout=5)

            self.assertEqual(p_a.returncode, 0, out_a + err_a)
            self.assertEqual(p_b.returncode, 0, out_b + err_b)

            rows = [json.loads(line) for line in events_file.read_text(encoding="utf-8").splitlines() if line.strip()]
            self.assertEqual([r["who"] for r in rows], ["A", "B"])
            self.assertTrue(rows[1]["acquired"])

    def test_2_nested_invocation_never_deadlocks_python_and_shell(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock_file = Path(td) / "nested.lock"
            with heavy_build_lock.heavy_build_lock(lock_file) as outer:
                if os.name == "posix":
                    self.assertTrue(outer["acquired"])
                self.assertTrue(heavy_build_lock.is_lock_held())

                # Nested Python context manager returns immediately without deadlock.
                with heavy_build_lock.heavy_build_lock(lock_file) as inner:
                    self.assertFalse(inner["acquired"])
                    self.assertTrue(inner["nested"])
                    self.assertEqual(inner["reason"], "already_held")

                # Nested wrap_command returns bare command when CE_HEAVY_BUILD_LOCK_HELD=1.
                self.assertEqual(heavy_build_lock.wrap_command(["echo", "ok"], lock_path=lock_file), ["echo", "ok"])

                # Nested shell wrapper sees CE_HEAVY_BUILD_LOCK_HELD=1 and exits immediately without blocking.
                proc = subprocess.run(
                    ["bash", str(LOCK_SH), "--lock", str(lock_file), "--", "echo", "nested-ok"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertEqual(proc.stdout.strip(), "nested-ok")

                # Even with a sanitized environment that strips CE_HEAVY_BUILD_LOCK_HELD, ancestor lock detection prevents self-deadlock.
                if os.name == "posix" and Path("/proc/locks").is_file():
                    stripped_env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
                    proc_stripped = subprocess.run(
                        ["bash", str(LOCK_SH), "--lock", str(lock_file), "--", "echo", "ancestor-ok"],
                        env=stripped_env,
                        capture_output=True,
                        text=True,
                        timeout=5,
                        check=False,
                    )
                    self.assertEqual(proc_stripped.returncode, 0, proc_stripped.stdout + proc_stripped.stderr)
                    self.assertEqual(proc_stripped.stdout.strip(), "ancestor-ok")

            self.assertFalse(heavy_build_lock.is_lock_held())

    def test_3_windows_and_missing_flock_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            lock_file = Path(td) / "fallback.lock"

            # Simulated Windows / missing fcntl fallback in Python helper.
            with mock.patch.object(heavy_build_lock.os, "name", "nt"), mock.patch.object(heavy_build_lock, "fcntl", None):
                self.assertIsNone(heavy_build_lock.resolve_lock_path())
                self.assertEqual(
                    heavy_build_lock.wrap_command(["python3", "-V"], lock_path=lock_file),
                    ["python3", "-V"],
                )
                with heavy_build_lock.heavy_build_lock(lock_file) as st:
                    self.assertFalse(st["acquired"])
                    self.assertTrue(st["fallback"])
                    self.assertEqual(st["reason"], "non_posix_or_no_fcntl")
                    self.assertTrue(heavy_build_lock.is_lock_held())
                self.assertFalse(heavy_build_lock.is_lock_held())

            # Simulated missing `flock` binary in Python wrap_command.
            with mock.patch.object(heavy_build_lock.shutil, "which", return_value=None):
                self.assertEqual(
                    heavy_build_lock.wrap_command(["python3", "-V"], lock_path=lock_file),
                    ["python3", "-V"],
                )

            # Simulated missing `flock` in bash wrapper via minimal PATH containing only coreutils/bash/env/uname/id.
            bin_dir = Path(td) / "noflock-bin"
            bin_dir.mkdir()
            for tool in ("bash", "env", "uname", "id", "dirname", "echo"):
                src = shutil.which(tool)
                if src:
                    (bin_dir / tool).symlink_to(src)
            env_noflock = {
                "PATH": str(bin_dir),
                "HOME": os.environ.get("HOME", td),
            }
            r_nf = subprocess.run(
                [str(bin_dir / "bash"), str(LOCK_SH), "--lock", str(lock_file), "--", "echo", "fallback-ok"],
                env=env_noflock,
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(r_nf.returncode, 0, r_nf.stdout + r_nf.stderr)
            self.assertEqual(r_nf.stdout.strip(), "fallback-ok")

    def test_4_symlink_lock_path_refused_fail_closed(self) -> None:
        if os.name != "posix":
            self.skipTest("POSIX symlink test")
        with tempfile.TemporaryDirectory() as td:
            real_target = Path(td) / "real.txt"
            real_target.write_text("do-not-touch", encoding="utf-8")
            sym = Path(td) / "sym.lock"
            sym.symlink_to(real_target)
            with self.assertRaises(PermissionError):
                with heavy_build_lock.heavy_build_lock(sym):
                    pass

            # Ancestor directory symlink must also fail closed in Python and shell.
            real_dir = Path(td) / "real_dir"
            real_dir.mkdir()
            sym_dir = Path(td) / "sym_dir"
            sym_dir.symlink_to(real_dir)
            with self.assertRaises(PermissionError):
                with heavy_build_lock.heavy_build_lock(sym_dir / "ce.lock"):
                    pass

            # Shell wrapper must refuse explicit symlink lock path fail-closed without executing command.
            env_clean = {
                k: v for k, v in os.environ.items()
                if k not in (heavy_build_lock.ENV_LOCK_HELD, heavy_build_lock.ENV_LOCK_PATH)
            }
            marker = Path(td) / "should_not_exist"
            for bad_lock in (sym, sym_dir / "ce.lock"):
                r_sh = subprocess.run(
                    ["bash", str(LOCK_SH), "--lock", str(bad_lock), "--", "touch", str(marker)],
                    env=env_clean,
                    capture_output=True,
                    text=True,
                    timeout=10,
                    check=False,
                )
                self.assertNotEqual(r_sh.returncode, 0, f"shell wrapper allowed symlink {bad_lock}")
                self.assertFalse(marker.exists(), f"command executed despite symlink {bad_lock}")

            # Runtime entrypoint proof: qa_gate + text_alignment honor CE_HEAVY_BUILD_LOCK_PATH fail-closed on symlink.
            qa_script = REPO_ROOT / "skills" / "video-qa-gate" / "scripts" / ("qa_gate" + ".sh")
            dummy_vid = Path(td) / "dummy.mp4"
            dummy_vid.write_bytes(b"")
            r_qa = subprocess.run(
                ["bash", str(qa_script), str(dummy_vid)],
                env={**env_clean, heavy_build_lock.ENV_LOCK_PATH: str(sym)},
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(r_qa.returncode, 1, r_qa.stdout + r_qa.stderr)
            self.assertEqual(r_qa.stdout.strip(), "", f"qa_gate ran unlocked past symlink refusal: {r_qa.stdout}")
            self.assertIn("refusing symlink lock path", r_qa.stderr)

    def test_5_heavy_entrypoints_route_through_heavy_build_lock(self) -> None:
        shell_entrypoints = [
            REPO_ROOT / "skills" / "video-qa-gate" / "scripts" / ("qa_gate" + ".sh"),
            REPO_ROOT / "skills" / "remotion-vertical-short" / "scripts" / ("render_short" + ".sh"),
            REPO_ROOT / "skills" / "ambient-background-package" / "scripts" / "render_fframes_ambient.sh",
            REPO_ROOT / "skills" / "anime-character-package" / "scripts" / "render_fframes_package.sh",
        ]
        for path in shell_entrypoints:
            txt = path.read_text(encoding="utf-8")
            self.assertIn("heavy_build_lock.sh", txt, str(path))
            self.assertIn("ce_heavy_build_reexec", txt, str(path))

        py_entrypoints = [
            REPO_ROOT / "skills" / "video-qa-gate" / "scripts" / "text_alignment.py",
            REPO_ROOT / "skills" / "speech-trim" / "scripts" / "render_trim.py",
            REPO_ROOT / "skills" / "transcription" / "scripts" / "transcribe.py",
            REPO_ROOT / "skills" / "word-captions-arabic-english" / "scripts" / "transcribe_words.py",
            REPO_ROOT / "shared" / "scripts" / "narration_render" / "render_chunks.py",
            REPO_ROOT / "shared" / "templates" / "automatest-launch-video" / "render_mg.py",
            REPO_ROOT / "shared" / "templates" / "automatest-launch-video" / "render_presenter.py",
            REPO_ROOT / "scripts" / "render_undo_and_swarm_worktree.py",
        ]
        for path in py_entrypoints:
            txt = path.read_text(encoding="utf-8")
            self.assertIn("heavy_build_lock", txt, str(path))


if __name__ == "__main__":
    unittest.main()
