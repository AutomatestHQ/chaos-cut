"""the course producer's re-review of e79c51c: ASR VRAM query failure -> CPU (P1), peak-aware free-VRAM requirement (P2-1), leftovers (P2-2, 5, 6)."""
from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
import os, tempfile  # noqa: E401,E402
os.environ.setdefault("GPUWATCH_STATE", tempfile.mkdtemp(prefix="gpuwatch-course-producer-"))   # no real watcher snapshot in tests
sys.path.insert(0, str(ROOT / "skills/word-captions-arabic-english/scripts"))
sys.path.insert(0, str(ROOT / "shared/scripts"))
import asr_profile as ap  # noqa: E402
import house_standards  # noqa: E402


class FakeTime:
    """Fake clock for the scheduler's unknown-telemetry wait (workstation.watch.unknown_wait_s) so tests do not sleep."""
    def __init__(self):
        self.t, self.sleeps = 1000.0, 0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s; self.sleeps += 1


def pick_fast(**kw):
    ft = FakeTime()
    return ap.pick(sleep=ft.sleep, clock=ft, **kw), ft


class AsrFallsBackToCpuWhenVramUnknown(unittest.TestCase):
    """Unknown VRAM never keeps the GPU (Course Producer P1). Since t80u the pick asks the gpu-watch scheduler: transient failures are
    retried for workstation.watch.unknown_wait_s, then the CPU lane is chosen with the reason; a missing nvidia-smi is not retried."""

    def test_query_returning_none_picks_cpu(self) -> None:
        with mock.patch.object(ap, "vram_mib", return_value=None):
            out, ft = pick_fast(cuda=True)
        self.assertEqual((out["device"], out["model"]), ("cpu", "medium"), out)
        self.assertIn("unknown", out["reason"])
        self.assertGreaterEqual(ft.t - 1000.0, house_standards.get("workstation.watch.unknown_wait_s"))   # waited the window first

    def test_transient_failure_then_reading_prefers_gpu(self) -> None:
        total = 6144
        seq = [None, None, (ap.required_free_mib(total), total)]
        with mock.patch.object(ap, "vram_mib", side_effect=lambda: seq.pop(0) if len(seq) > 1 else seq[0]):
            out, ft = pick_fast(cuda=True)
        self.assertEqual(out["device"], "cuda", out)
        self.assertGreaterEqual(ft.sleeps, 2)

    def test_watcher_snapshot_drives_the_pick(self) -> None:
        lim = house_standards.vram_limits(); th = house_standards.get("workstation.thermal")
        def snap(used, hot=50):
            return {"ts": 0, "state": "ok", "gpu": {"state": "ok", "vram_used_mib": used, "vram_total_mib": 6144, "vram_free_mib": 6144 - used, "util_pct": 0, "procs": []},
                    "cpu": {}, "thermal": {"hottest_c": hot}, "limits": {"guard_mib": lim["guard_mib"], "pause_c": th["pause_c"], "resume_c": th["resume_c"], "abort_c": th["abort_c"], "workers_when_shared": 3}}
        out, _ = pick_fast(cuda=True, snap_reader=lambda: snap(300))
        self.assertEqual(out["device"], "cuda")
        out, ft = pick_fast(cuda=True, snap_reader=lambda: snap(lim["guard_mib"] - 100))
        self.assertEqual(out["device"], "cpu"); self.assertIn("VRAM", out["reason"])
        self.assertGreaterEqual(ft.t - 1000.0, house_standards.get("workstation.watch.gpu_wait_s"))   # GPU preferred: waited before the CPU lane

    def test_no_nvidia_smi_picks_cpu(self) -> None:
        with mock.patch.object(ap.subprocess, "run", side_effect=FileNotFoundError("nvidia-smi")):
            self.assertIsNone(ap.vram_mib())
            out, ft = pick_fast(cuda=True)
            self.assertEqual(out["device"], "cpu")
            self.assertEqual(ft.sleeps, 0)   # a missing binary is permanent: no retry

    def test_nonzero_exit_9_picks_cpu(self) -> None:
        bad = subprocess.CompletedProcess(["nvidia-smi"], 9, stdout="6000, 6144\n", stderr="error")
        with mock.patch.object(ap.subprocess, "run", return_value=bad):
            self.assertIsNone(ap.vram_mib())
            self.assertEqual(pick_fast(cuda=True)[0]["device"], "cpu")

    def test_unparsable_output_picks_cpu(self) -> None:
        bad = subprocess.CompletedProcess(["nvidia-smi"], 0, stdout="N/A, N/A\n", stderr="")
        with mock.patch.object(ap.subprocess, "run", return_value=bad):
            self.assertEqual(pick_fast(cuda=True)[0]["device"], "cpu")

    def test_required_free_keeps_used_plus_model_under_guard(self) -> None:
        total = 6144
        guard = house_standards.vram_limits()["guard_mib"]
        model = house_standards.get("asr.gpu.vram_mib_measured")
        need = ap.required_free_mib(total)
        self.assertEqual(need, max(house_standards.get("asr.gpu.free_vram_mib_min"), total - guard + model))
        self.assertLessEqual((total - need) + model, guard)
        ok = subprocess.CompletedProcess(["nvidia-smi"], 0, stdout=f"{need}, {total}\n", stderr="")
        with mock.patch.object(ap.subprocess, "run", return_value=ok):
            self.assertEqual(pick_fast(cuda=True)[0]["device"], "cuda")
        low = subprocess.CompletedProcess(["nvidia-smi"], 0, stdout=f"3300, {total}\n", stderr="")
        with mock.patch.object(ap.subprocess, "run", return_value=low):
            self.assertEqual(pick_fast(cuda=True)[0]["device"], "cpu")

    def test_explicit_cuda_bypasses_the_check(self) -> None:
        with mock.patch.object(ap, "vram_mib", return_value=None):
            self.assertEqual(ap.pick(device="cuda", cuda=True)["device"], "cuda")
        self.assertIn("explicit --device cuda", ap.__doc__)


def repo_text_files() -> list[Path]:
    out = subprocess.check_output(["git", "ls-files"], cwd=ROOT, text=True).split("\n")
    exts = (".md", ".py", ".sh", ".json", ".ts", ".tsx", ".txt", ".toml", ".yaml", ".yml")
    return [ROOT / f for f in out if f.endswith(exts) and (ROOT / f).is_file() and not f.startswith("tests/")]


class LeftoversGoneRepoWide(unittest.TestCase):
    OVERRIDE = re.compile(r"(?i)owner-override|owner override|reject|lost|off until|banned|not live|not a step|forbidden|do not use|must not|never|poor|verdict|disallow|conflict|until the owner|pending owner|owner decision|hard rule|stop|realistic Digital Twin route|judged")

    def test_turbo_and_musetalk_only_as_owner_override(self) -> None:
        pat = re.compile(r"Chatterbox Turbo|Nano/Turbo|/\s*`?Turbo`?\b|\bMuseTalk\b")
        bad = []
        for p in repo_text_files():
            for n, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if pat.search(line) and not self.OVERRIDE.search(line):
                    bad.append(f"{p.relative_to(ROOT)}:{n}: {line.strip()[:140]}")
        self.assertEqual(bad, [])

    def test_relight_wording_gone(self) -> None:
        # prose that still prescribes relighting; file names (restore_and_relight_presenter.py, presenter_relit_rgba.webm,
        # relightConfig keys, ai-video-restore-relight stub) and "no relight" negations are not prescriptions
        pat = re.compile(r"(?i)\brelit\b|studio-relit|relighting|\brelight\b")
        names = re.compile(r"(?i)[\w./-]*(restore_and_relight|restore-relight|relit_rgba|relightConfig|_relight|relight_)[\w./-]*")
        neg = re.compile(r"(?i)\b(no|never|not|without|removed|delete)\b[^.;|]{0,40}relight|relight[^.;|]{0,30}\b(removed|stays 0|history|app)\b|lighting/shading at capture|low-frequency|licen[cs]e|non-commercial|commercial-license-matrix|NC-SA")
        bad = []
        for p in repo_text_files():
            if p.suffix != ".md" or p.name == "commercial-license-matrix.md":
                continue
            for n, line in enumerate(p.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                s = names.sub("", line)
                if pat.search(s) and not neg.search(s):
                    bad.append(f"{p.relative_to(ROOT)}:{n}: {line.strip()[:140]}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
