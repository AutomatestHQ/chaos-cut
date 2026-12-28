"""Approved English voice chain (Chatterbox Nano -> room tone -> DFN3 -> house loudness): dry-run arg parsing, house values,
configurable paths, dfn_denoise model_base_dir, and routing of Automatest voice / English dub tasks. CPU only, no model loaded."""
from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
CHAIN = ROOT / "shared/scripts/english_dub_chain"
DRIVER = CHAIN / "run_english_dub_chain.sh"
sys.path.insert(0, str(ROOT / "shared/scripts"))
import house_standards  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback


class ChainCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / ".chaos-engine-state" if (ROOT / ".chaos-engine-state").is_dir() else ROOT)
        self.d = Path(self.tmp.name)
        self.ref = self.d / "c09.wav"
        self.ref.write_bytes(b"RIFF")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def run_driver(self, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
        e = dict(os.environ)
        e.pop("ENDUB_ROOT", None)
        for k in ("GPUSCHED_JOB", "GPUSCHED_LANE"):   # a run inside a gpusched job (the GPU workstation) must not turn the session helper into managed mode
            e.pop(k, None)
        e.update(env or {})
        return subprocess.run(["bash", str(DRIVER), *args], capture_output=True, text=True, env=e, cwd=self.d, timeout=600)   # a hang fails the test in 10 minutes, not the CI job in 54   # own temp folder: a stub that writes a relative path must not litter the repo root


class DryRunArgParsing(ChainCase):
    def test_dry_run_prints_plan_with_defaults(self) -> None:
        r = self.run_driver("--text", "hello", "--out", str(self.d / "o.wav"), "--ref", str(self.ref), "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads(r.stdout)
        self.assertTrue(plan["dry_run"])
        self.assertEqual(plan["seed"], 9999)
        self.assertEqual(plan["device_requested"], "auto")
        self.assertIn(plan["device"], ("cpu", "cuda"))
        self.assertEqual(Path(plan["root"]), CHAIN.resolve())
        self.assertFalse((self.d / "o.wav").exists())
        self.assertEqual(list(self.d.glob(".endub-work.*")), [])

    def test_text_file_and_options(self) -> None:
        tf = self.d / "line.txt"; tf.write_text("A line.\n")
        r = self.run_driver("--text-file", str(tf), "--out", str(self.d / "o.wav"), "--ref", str(self.ref), "--seed", "1234",
                            "--device", "cpu", "--atten", "20", "--keep", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads(r.stdout)
        self.assertEqual((plan["seed"], plan["device"], plan["atten_lim_db"]), (1234, "cpu", 20))

    def test_bad_arguments_exit_2(self) -> None:
        base = ["--out", str(self.d / "o.wav"), "--ref", str(self.ref), "--dry-run"]
        cases = [
            base,                                                   # no text
            ["--text", "x", "--ref", str(self.ref), "--dry-run"],   # no out
            ["--text", "x", *base, "--device", "gpu"],
            ["--text", "x", *base, "--seed", "abc"],
            ["--text", "x", *base, "--bogus"],
            ["--text", "x", "--out", str(self.d / "o.wav"), "--ref", str(self.d / "missing.wav"), "--dry-run"],
            ["--text", "x", "--out"],                               # missing value
            ["--text-file", str(self.d / "nope.txt"), *base],
        ]
        for c in cases:
            with self.subTest(args=c):
                self.assertEqual(self.run_driver(*c).returncode, 2)

    def test_install_root_and_pythons_are_configurable(self) -> None:
        root = self.d / "install"; (root / "ref").mkdir(parents=True)
        (root / "ref" / "c09.wav").write_bytes(b"RIFF")
        r = self.run_driver("--text", "x", "--out", str(self.d / "o.wav"), "--dry-run",
                            env={"ENDUB_ROOT": str(root), "ENDUB_NANO_PYTHON": "/opt/nano/bin/python"})
        self.assertEqual(r.returncode, 0, r.stderr)
        plan = json.loads(r.stdout)
        self.assertEqual(Path(plan["root"]), root.resolve())
        self.assertEqual(Path(plan["ref"]), (root / "ref" / "c09.wav").resolve())
        self.assertEqual(plan["nano_python"], "/opt/nano/bin/python")
        self.assertEqual(Path(plan["dfn_python"]), (root / "venv-dfn3/bin/python").resolve())


class HouseValues(ChainCase):
    def test_dry_run_reports_house_values(self) -> None:
        plan = json.loads(self.run_driver("--text", "x", "--out", str(self.d / "o.wav"), "--ref", str(self.ref), "--dry-run").stdout)
        self.assertEqual(float(plan["atten_lim_db"]), float(house_standards.get("denoise.deepfilternet_atten_lim_db")))
        self.assertEqual(float(plan["target_lufs"]), float(house_standards.get("loudness.integrated_lufs")))
        self.assertEqual(float(plan["true_peak_max_dbtp"]), float(house_standards.get("loudness.true_peak_max_dbtp")))
        self.assertEqual(int(plan["vram_gate_mib"]), house_standards.vram_limits()["gate_mib"])

    def test_chain_scripts_carry_no_house_literals(self) -> None:
        import re
        for f in ("run_english_dub_chain.sh", "chain_audio.py", "dfn.py"):
            src = (CHAIN / f).read_text()
            self.assertNotRegex(src, r"(?<![\w.])-14(\.0)?(?![\d])", f)
            self.assertNotRegex(src, r"atten\w*[\"\'\s,:=]+24(\.0)?\b|\b24(\.0)?\b.{0,20}atten", f)
            self.assertIn("house", src, f)
        self.assertNotIn("4768", (CHAIN / "run_english_dub_chain.sh").read_text())

    def test_endub_house_matches_repo_house_standards(self) -> None:
        spec = importlib.util.spec_from_file_location("endub_house", CHAIN / "endub_house.py")
        m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        self.assertEqual(m.house_path().resolve(), (ROOT / "shared/house-standards.json").resolve())
        self.assertEqual(m.gate_mib(), house_standards.vram_limits()["gate_mib"])

    def test_no_private_paths_and_no_out_folder(self) -> None:
        for p in CHAIN.iterdir():
            if p.is_file():
                self.assertNotIn("/" + "home/", p.read_text(errors="ignore"), p.name)
        self.assertNotIn('"$HERE/out"', (CHAIN / "run_english_dub_chain.sh").read_text())
        self.assertFalse((CHAIN / "out").exists())


class DfnDenoiseModelBaseDir(unittest.TestCase):
    SCRIPT = ROOT / "skills/voice-cleanup-loudness/scripts/dfn_denoise.py"

    def load(self):
        fake_df = types.ModuleType("df"); fake_enh = types.ModuleType("df.enhance")
        fake_enh.init_df = mock.Mock(); fake_enh.enhance = mock.Mock()
        fake_df.enhance = fake_enh
        mods = {"df": fake_df, "df.enhance": fake_enh}
        for name in ("torch", "soundfile", "numpy"):
            if importlib.util.find_spec(name) is None:
                mods[name] = types.ModuleType(name)
        for name in ("numpy", "torch", "soundfile"):
            try:
                __import__(name)   # import once BEFORE patch.dict, so its restore never unloads a C extension
            except ImportError:
                pass
        with mock.patch.dict(sys.modules, mods):
            spec = importlib.util.spec_from_file_location("dfn_denoise_under_test", self.SCRIPT)
            m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        return m

    def test_flag_and_env_and_positional_atten(self) -> None:
        m = self.load()
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DFN_MODEL_BASE_DIR", None)
            a = m.parse_args(["in.wav", "out.wav", "30", "--model-base-dir", "/models/dfn3"])
            self.assertEqual((a.src, a.dst, a.atten, a.model_base_dir), ("in.wav", "out.wav", 30.0, "/models/dfn3"))
            a = m.parse_args(["in.wav", "out.wav"])
            self.assertIsNone(a.atten); self.assertIsNone(a.model_base_dir)
        with mock.patch.dict(os.environ, {"DFN_MODEL_BASE_DIR": "/env/dfn3"}):
            self.assertEqual(m.parse_args(["in.wav", "out.wav"]).model_base_dir, "/env/dfn3")

    def test_model_kwargs_passes_pinned_dir_and_refuses_missing(self) -> None:
        m = self.load()
        with tempfile.TemporaryDirectory(dir=ROOT / ".chaos-engine-state" if (ROOT / ".chaos-engine-state").is_dir() else ROOT) as td:
            self.assertEqual(m.model_kwargs(td), {"model_base_dir": td})
            with self.assertRaises(SystemExit):
                m.model_kwargs(str(Path(td) / "missing"))
        self.assertEqual(m.model_kwargs(None), {})

    def test_init_df_receives_model_base_dir(self) -> None:
        src = self.SCRIPT.read_text()
        self.assertIn('init_df(log_level="ERROR", **kw)', src)
        self.assertIn("model_base_dir", src)


class Routing(unittest.TestCase):
    TARGETS = (
        "references/house/router.md",
        "cards/media-types/automatest-course.md",
        "cards/media-types/automatest-short.md",
        "cards/media-types/dub-localization.md",
        "skills/automatest-training/SKILL.md",
        "skills/automatest-training/references/english-ai-dub-edition.md",
    )

    def test_automatest_voice_and_english_dub_route_to_the_chain(self) -> None:
        for f in self.TARGETS:
            src = overlay_path(f) if f.startswith(("cards/media-types/automatest-", "skills/automatest-training/")) else ROOT / f
            t = src.read_text(encoding="utf-8")
            self.assertIn("shared/scripts/english_dub_chain/run_english_dub_chain.sh", t, f)
            self.assertIn("english-dub-chain.md", t, f)

    def test_reference_doc_records_chain_pins_fallback_and_disclosure(self) -> None:
        t = (ROOT / "skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md").read_text(encoding="utf-8")
        for s in ("ab55923c", "71ccd1d0", "c09.wav", "Fallback: V", "rejected by ear", "Perth", "disclosure", "88 C"):
            self.assertIn(s, t, s)

    def test_default_voice_doc_no_longer_forbids_the_workstation(self) -> None:
        t = (ROOT / "skills/tts-voice-clone-ab-tuning/references/chatterbox-nano-default-voice.md").read_text(encoding="utf-8")
        self.assertNotIn("Do not use the shared workstation for it", t)
        self.assertNotIn("Runs on the box CPU", t)
        self.assertIn("workstation GPU path", t)


class WorkstationGpuSession(ChainCase):
    """The chain opens and closes its GPU work through shared/scripts/workstation_gpu_job.sh (workstation-gpu-session, workstation-fan-control, gpu-job-on-shared-workstation)."""
    HELPER = ROOT / "shared/scripts/workstation_gpu_job.sh"

    def stubs(self) -> dict:
        b = self.d / "bin"; b.mkdir()
        self.log = self.d / "calls.log"

        def w(name: str, body: str) -> Path:
            p = b / name; p.write_text("#!/usr/bin/env bash\n" + body); p.chmod(0o755); return p

        w("nvidia-smi", 'echo "nvidia-smi $*" >> "$CALLS"; echo 100')
        w("sensors", 'echo "sensors" >> "$CALLS"; printf "Tctl: +50.0 C\\n"')
        w("systemctl", 'echo "systemctl $*" >> "$CALLS"; echo inactive')
        w("curl", 'echo "curl $*" >> "$CALLS"; exit 7')
        fan = w("fan_session.sh", 'echo "fan_session $* LOGD=$LOGD" >> "$CALLS"; while [ $# -gt 0 ] && [ "$1" != -- ]; do shift; done; shift; exec "$@"')
        tw = w("thermal_watch.sh", 'echo "thermal_watch $*" >> "$CALLS"; exit 0')
        vg = w("vram_guard.sh", 'echo "vram_guard $*" >> "$CALLS"; shift 3; exec "$@"')
        py = ('echo "$(basename "$0") $*" >> "$CALLS"\n'
              'out=""; prev=""\n'
              'for a in "$@"; do case "$prev" in --out) out="$a";; esac; prev="$a"; out_last="$a"; done\n'
              '[ -n "$out" ] || case "$out_last" in /*) out="$out_last";; esac\n'
              '[ -n "$out" ] || exit 0\n'
              'python3 -c "import sys, wave; w = wave.open(sys.argv[1], \'wb\'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(b\'\\0\\0\' * 24000); w.close()" "$out"\n')
        nano = w("nano_python", py)
        dfn = w("dfn_python", py)
        return {"PATH": f"{b}:{os.environ['PATH']}", "CALLS": str(self.log), "WORKSTATION_GPU_JOB_FAN_SESSION": str(fan),
                "WORKSTATION_GPU_JOB_THERMAL_WATCH": str(tw), "WORKSTATION_GPU_JOB_VRAM_GUARD": str(vg),
                "ENDUB_NANO_PYTHON": str(nano), "ENDUB_DFN_PYTHON": str(dfn), "ENDUB_SESSION": "on",
                "WORKSTATION_GPU_JOB_NO_QUEUE": "1"}   # no real queue: the helper would re-enter the stubbed gate forever and never reach the fan session

    def calls(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def _gate_stub(self, grants: bool) -> Path:
        """A stub gate shaped like gpu_gate.sh run: records the call, then runs the command after '--' (as the granted job; GPUSCHED_JOB set only if it grants)."""
        g = self.d / "bin" / ("gate_grants.sh" if grants else "gate_forgets.sh")
        grant = 'GPUSCHED_JOB=stubjob GPUSCHED_LANE=cuda ' if grants else ''
        g.write_text('#!/usr/bin/env bash\necho "gate $*" >> "$CALLS"\n'
                     'n=$(grep -c "^gate " "$CALLS"); [ "$n" -le 3 ] || { echo "gate re-entered $n times" >&2; exit 99; }\n'
                     'while [ $# -gt 0 ] && [ "$1" != -- ]; do shift; done; shift\n' + grant + 'exec "$@"\n')
        g.chmod(0o755); return g

    def _run_helper(self, grants: bool) -> subprocess.CompletedProcess:
        env = self.stubs(); env.pop("WORKSTATION_GPU_JOB_NO_QUEUE"); env["WORKSTATION_GPU_JOB_GATE"] = str(self._gate_stub(grants))
        e = dict(os.environ); [e.pop(k, None) for k in ("GPUSCHED_JOB", "GPUSCHED_LANE")]; e.update(env)
        return subprocess.run(["bash", str(self.HELPER), "run", "--name", "q", "--logd", str(self.d / "logd"), "--device", "cuda", "--vram", "100", "--",
                               "bash", "-c", 'echo "payload ran lane=$GPUSCHED_LANE job=$GPUSCHED_JOB" >> "$CALLS"'], capture_output=True, text=True, env=e, cwd=self.d, timeout=120)

    def test_queue_path_runs_the_command_once_under_the_granted_job(self) -> None:
        r = self._run_helper(True)
        calls = "\n".join(self.calls())
        self.assertEqual(r.returncode, 0, calls + r.stderr)
        self.assertEqual(sum(1 for c in self.calls() if c.startswith("gate ")), 1, calls)          # joined the queue exactly once: no re-entry
        self.assertIn("payload ran lane=cuda job=stubjob", calls)                                  # the stub gate ran the helper, which ran the command
        self.assertTrue(any(c.startswith("thermal_watch ") for c in self.calls()), calls)           # managed path: the watch runs beside the job
        self.assertFalse(any(c.startswith("fan_session") for c in self.calls()), calls)            # the governor owns the fans: no fan session

    def test_a_gate_that_forgets_to_mark_the_job_is_a_visible_loop_not_a_hang(self) -> None:
        r = self._run_helper(False)
        calls = self.calls()
        self.assertEqual(r.returncode, 99, "\n".join(calls) + r.stderr)                            # the stub caps the re-entry at 3 gate calls
        self.assertEqual(sum(1 for c in calls if c.startswith("gate ")), 4, calls)
        self.assertFalse(any(c.startswith("payload") for c in calls))

    def test_chain_opens_runs_and_closes_through_the_session_helper(self) -> None:
        env = self.stubs()
        # workstation_gpu_job.sh asks the gpu-watch gate before a cuda job; the stub nvidia-smi above answers "100", which the gate
        # cannot parse (hold, rc 75). This test is about the session helper, so stub the gate to grant the GPU lane, unmanaged.
        gate = self.d / "bin" / "gate_stub.sh"
        gate.write_text('#!/usr/bin/env bash\ncase "$1" in release) echo \'{"released": "stub"}\';; *) echo \'{"decision": "run", "reason": "stub", "lease_id": "stub", "source": "gpu-watch"}\';; esac\nexit 0\n')
        gate.chmod(0o755)
        env["VP_GPU_WATCH_CMD"] = f"bash {gate}"
        r = self.run_driver("--text", "hello", "--out", str(self.d / "o.wav"), "--ref", str(self.ref), "--device", "cuda", env=env)
        calls = self.calls(); joined = "\n".join(calls)
        self.assertIn("fan_session --fan render --name english-dub", joined, joined + r.stderr)
        self.assertIn("thermal_watch --preflight", joined)
        self.assertIn(f"vram_guard english-dub {house_standards.vram_limits()['guard_mib']} --", joined)
        slog = (self.d / "o.session" / "gpu_session.log").read_text()
        self.assertIn("session-open", slog); self.assertIn("session-close", slog)
        self.assertTrue((self.d / "o.session" / "service_downtime.log").is_file())
        for c in calls:
            if c.startswith("systemctl"):
                self.assertNotRegex(c, r"\b(start|stop|restart)\b", c)
        self.assertEqual(sum(1 for c in calls if c.startswith("nano_python") and "nano_render.py" in c), 1, joined)
        self.assertIn(r.returncode, (0, 3), r.stderr + joined)   # 3 = loudness gate on the stub audio

    def test_session_off_runs_the_body_directly(self) -> None:
        env = self.stubs(); env["ENDUB_SESSION"] = "off"
        self.run_driver("--text", "hello", "--out", str(self.d / "o.wav"), "--ref", str(self.ref), "--device", "cpu", env=env)
        self.assertFalse(any(c.startswith("fan_session") for c in self.calls()))
        self.assertFalse((self.d / "o.session").exists())

    def test_dry_run_reports_session_and_house_thermal_values(self) -> None:
        env = self.stubs()
        plan = json.loads(self.run_driver("--text", "x", "--out", str(self.d / "o.wav"), "--ref", str(self.ref), "--dry-run", env=env).stdout)
        self.assertEqual(plan["session"], "on")
        self.assertEqual(Path(plan["session_helper"]).resolve(), self.HELPER.resolve())
        for k in ("pause_c", "resume_c", "abort_c"):
            self.assertEqual(plan["thermal"][k], house_standards.get(f"workstation.thermal.{k}"))
        self.assertFalse(any(c.startswith("fan_session") for c in self.calls()))

    def test_helper_thresholds_come_from_house(self) -> None:
        th = json.loads(subprocess.check_output(["bash", str(self.HELPER), "thresholds"], text=True))
        for k in ("pause_c", "resume_c", "abort_c"):
            self.assertEqual(th[k], house_standards.get(f"workstation.thermal.{k}"))
        self.assertEqual(th["vram_guard_mib"], house_standards.vram_limits()["guard_mib"])
        self.assertEqual(th["vram_gate_mib"], house_standards.vram_limits()["gate_mib"])

    def test_no_thermal_literals_in_chain_or_helper(self) -> None:
        import re
        pat = re.compile(r"\b(78|80|82|88|89|94)\s*(°|º)?\s*C\b|-(ge|le|gt|lt)\s+(78|80|82|88|89|94)\b")
        for p in [*sorted(CHAIN.glob("*")), self.HELPER]:
            if not p.is_file() or p.suffix == ".txt":
                continue
            for n, line in enumerate(p.read_text(errors="ignore").splitlines(), 1):
                if p.suffix == ".md" and ("paused once" in line or "reached" in line):
                    continue   # measured acceptance temperatures are evidence, not thresholds
                self.assertIsNone(pat.search(line), f"{p.name}:{n}: thermal literal; read workstation.thermal via the session helper: {line.strip()}")

    def test_gpu_skills_cross_link_the_chain(self) -> None:
        for f in ("skills/workstation-gpu-session/SKILL.md", "skills/workstation-fan-control/SKILL.md", "skills/gpu-job-on-shared-workstation/SKILL.md"):
            t = (ROOT / f).read_text(encoding="utf-8")
            self.assertIn("english_dub_chain", t, f)
            self.assertIn("workstation_gpu_job.sh", t, f)
        doc = (ROOT / "skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md").read_text(encoding="utf-8")
        for f in ("skills/workstation-gpu-session", "skills/workstation-fan-control", "skills/gpu-job-on-shared-workstation", "workstation_gpu_job.sh"):
            self.assertIn(f, doc, f)


    def test_driver_has_no_own_vram_or_thermal_logic(self) -> None:
        src = DRIVER.read_text()
        self.assertNotIn("memory.used", src)
        self.assertNotIn("18080", src)
        self.assertNotIn("NEED_MIB", src)
        self.assertIn("workstation_gpu_job.sh", src)

    def test_auto_prefers_gpu_and_cpu_is_explicit(self) -> None:
        env = self.stubs()
        plan = json.loads(self.run_driver("--text", "x", "--out", str(self.d / "o.wav"), "--ref", str(self.ref), "--dry-run", env=env).stdout)
        self.assertEqual(plan["device"], "cuda")   # stub nvidia-smi on PATH
        plan = json.loads(self.run_driver("--text", "x", "--out", str(self.d / "o.wav"), "--ref", str(self.ref), "--device", "cpu", "--dry-run", env=env).stdout)
        self.assertEqual(plan["device"], "cpu")


class LevelTruePeakCase(unittest.TestCase):
    """The final levelling step must land on the house loudness AND keep the MEASURED true peak under the house gate.
    Regression (2026-12-14): alimiter limits sample peaks only, so two of four lines measured -1.4 dBTP against the -1.5 gate. The gate is not touched."""

    @classmethod
    def setUpClass(cls) -> None:
        try:
            import numpy, soundfile  # noqa: F401
        except ImportError as exc:
            raise unittest.SkipTest(f"numpy/soundfile required: {exc}")
        spec = importlib.util.spec_from_file_location("chain_audio_under_test", CHAIN / "chain_audio.py")
        cls.ca = importlib.util.module_from_spec(spec)
        sys.path.insert(0, str(CHAIN))
        spec.loader.exec_module(cls.ca)

    def test_ceiling_is_lowered_by_the_measured_overshoot(self) -> None:
        import re
        ca, state, calls = self.ca, {"g": 0.0, "ceil_db": 0.0}, []

        def fake_ff(*a):   # model: limiter output overshoots its ceiling by 0.9 dB between samples; lower ceiling costs loudness
            af = a[a.index("-af") + 1]
            state["g"] = float(re.search(r"volume=(-?[0-9.]+)dB", af).group(1))
            state["ceil_db"] = 20 * __import__("math").log10(float(re.search(r"limit=([0-9.e-]+)", af).group(1)))
            calls.append(dict(state))

        def fake_meas(p):
            if not calls:
                return (-24.5, -30.0, 1.0)
            loss = 0.5 * max(0.0, (ca.HOUSE_TP - 0.8) - state["ceil_db"])
            return (round(-24.5 + state["g"] - loss, 1), round(state["ceil_db"] + 0.9, 1), 1.0)

        with mock.patch.object(ca, "ff", fake_ff), mock.patch.object(ca, "meas", fake_meas):
            li, pk = ca.level("in.wav", "out.wav")
        self.assertLessEqual(pk, ca.HOUSE_TP - ca.TP_MARGIN_DB + 1e-9)
        self.assertLessEqual(abs(li - ca.HOUSE_I), 0.05 + 1e-9)
        self.assertLess(calls[-1]["ceil_db"], calls[0]["ceil_db"], "limiter ceiling must have been lowered")
        self.assertGreater(len(calls), 1)

    def test_gate_values_are_unchanged(self) -> None:
        self.assertEqual(self.ca.HOUSE_TP, float(house_standards.get("loudness.true_peak_max_dbtp")))
        self.assertEqual(self.ca.HOUSE_I, float(house_standards.get("loudness.integrated_lufs")))
        self.assertGreater(self.ca.TP_MARGIN_DB, 0)

    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "ffmpeg required")
    def test_real_ffmpeg_level_meets_loudness_and_true_peak(self) -> None:
        import numpy as np
        import soundfile as sf
        ca = self.ca
        rng = np.random.default_rng(7)
        sr = 48000
        t = np.arange(int(sr * 5)) / sr
        noise = np.convolve(rng.standard_normal(len(t)), np.ones(6) / 6, mode="same")   # speech-like band-limited noise
        env = 0.15 + np.clip(np.sin(2 * np.pi * 2.3 * t), 0, None) ** 2
        x = (noise * env).astype(np.float32)
        x *= 0.05 / np.sqrt((x ** 2).mean())
        with tempfile.TemporaryDirectory(dir=ROOT / ".chaos-engine-state" if (ROOT / ".chaos-engine-state").is_dir() else ROOT) as d:
            src, out = Path(d) / "in.wav", Path(d) / "out.wav"
            sf.write(str(src), x, sr)
            li, pk = ca.level(str(src), str(out))
            li2, pk2, _ = ca.meas(str(out))
        self.assertLessEqual(abs(li2 - ca.HOUSE_I), 0.5)
        self.assertLessEqual(pk2, ca.HOUSE_TP)
        self.assertEqual((li, pk), (li2, pk2))


if __name__ == "__main__":
    unittest.main()
