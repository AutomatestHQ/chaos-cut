#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""skills/transcription: gate, plan, ASR run (mocked model), normaliser, QA, schema converters, models lock, fetch. No model download, no GPU."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SK = ROOT / "skills/transcription"
sys.path.insert(0, str(SK / "scripts"))
sys.path.insert(0, str(ROOT / "shared/scripts"))
sys.path.insert(0, str(ROOT / "skills/word-captions-arabic-english/scripts"))
import asr_qa  # noqa: E402
import fetch_asr_models as fam  # noqa: E402
import ctc_align  # noqa: E402
import gpu_gate  # noqa: E402
import house_standards  # noqa: E402
import normalize_words as nw  # noqa: E402
import transcribe as tr  # noqa: E402
import words_schema as ws  # noqa: E402

def _read_skill_with_refs(p):
    txt = p.read_text(encoding='utf-8')
    ref = p.parent / 'references' / 'detailed-spec.md'
    if p.name == 'SKILL.md' and ref.is_file():
        txt = txt + '\n' + ref.read_text(encoding='utf-8')
    return txt


FIX = ROOT / "tests/fixtures/transcription"
PINS = house_standards.get("asr.pins")
ENGINE_OK = {"faster_whisper": PINS["faster_whisper"], "ctranslate2": PINS["ctranslate2"]}


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def fake_lock(t, content=b"model-bytes"):
    """A one-file locked model under t, like fetch_asr_models.py lays it out. Returns (root, lock)."""
    d = Path(t) / "faster-whisper-large-v3"; d.mkdir(parents=True, exist_ok=True); (d / "model.bin").write_bytes(content)
    return Path(t), {"whisper-large-v3": {"kind": "hf", "repo": "x/y", "revision": "0" * 40, "dest": "faster-whisper-large-v3",
                                         "files": [{"file": "model.bin", "sha256": sha(content), "bytes": len(content)}]}}


def pre_ok():
    return {"location": "loc", "source": "local-locked", "verification": {"files": 1, "method": "marker"}, "unpinned": [], "engine": ENGINE_OK}


def smi(free, total, temp, rc=0):
    return mock.Mock(return_value=SimpleNamespace(returncode=rc, stdout=f"{free}, {total}, {temp}\n" if rc == 0 else "", stderr=""))


def completed(rc, out):
    return mock.Mock(return_value=SimpleNamespace(returncode=rc, stdout=out, stderr=""))


class GpuGate(unittest.TestCase):
    def test_required_free_matches_the_legacy_house_formula(self):
        import asr_profile
        for total in (4096, 6144, 8192):
            self.assertEqual(gpu_gate.required_free_mib(total), asr_profile.required_free_mib(total))

    def test_builtin_run_when_free_and_cool(self):
        d = gpu_gate.builtin_gate(smi(5000, 6144, 60), cpu_temp=lambda: 55.0)
        self.assertEqual(d["decision"], "run", d)

    def test_builtin_hold_when_vram_busy(self):
        d = gpu_gate.builtin_gate(smi(1200, 6144, 50), cpu_temp=lambda: 50.0)
        self.assertEqual((d["decision"], d["source"]), ("hold", "builtin")); self.assertIn("VRAM", d["reason"]); self.assertGreater(d["retry_after_s"], 0)

    def test_builtin_hold_when_hot(self):
        d = gpu_gate.builtin_gate(smi(5500, 6144, 70), cpu_temp=lambda: house_standards.get("workstation.thermal.pause_c") + 1.0)
        self.assertEqual(d["decision"], "hold"); self.assertIn("hot", d["reason"])

    def test_missing_nvidia_smi_is_no_gpu_never_cpu(self):
        d = gpu_gate.builtin_gate(mock.Mock(side_effect=FileNotFoundError("nvidia-smi")), cpu_temp=lambda: None)
        self.assertEqual(d["decision"], "no_gpu"); self.assertEqual(gpu_gate.exit_code(d), gpu_gate.EXIT_NO_GPU)

    def test_nvidia_smi_present_but_query_failing_is_hold_so_wait_retries(self):
        import subprocess
        bad = (smi(0, 0, 0, rc=9), mock.Mock(side_effect=subprocess.TimeoutExpired("nvidia-smi", 10)), mock.Mock(side_effect=PermissionError("x")),
               completed(0, "garbage"), completed(0, ""))
        for run in bad:
            d = gpu_gate.builtin_gate(run, cpu_temp=lambda: 50.0)
            self.assertEqual(d["decision"], "hold", d); self.assertIn("retry", d["reason"]); self.assertEqual(gpu_gate.exit_code(d), gpu_gate.EXIT_HOLD)
            self.assertGreater(d["retry_after_s"], 0)

    def test_unknown_temperature_holds_instead_of_running_blind(self):
        d = gpu_gate.builtin_gate(completed(0, "5000, 6144, N/A\n"), cpu_temp=lambda: 50.0)
        self.assertEqual(d["decision"], "hold"); self.assertIn("GPU", d["reason"]); self.assertIn("unreadable", d["reason"])
        d = gpu_gate.builtin_gate(smi(5000, 6144, 50), cpu_temp=lambda: None)
        self.assertEqual(d["decision"], "hold"); self.assertIn("CPU", d["reason"])
        with mock.patch.object(gpu_gate, "gate_cfg", return_value={**gpu_gate.gate_cfg(), "cpu_temp_required": False}):
            self.assertEqual(gpu_gate.builtin_gate(smi(5000, 6144, 50), cpu_temp=lambda: None)["decision"], "run")
            self.assertEqual(gpu_gate.builtin_gate(completed(0, "5000, 6144, N/A\n"), cpu_temp=lambda: None)["decision"], "hold")   # GPU temperature stays required

    def test_watcher_no_gpu_answer_is_passed_through(self):
        d = gpu_gate.ask_watcher(["w"], 2743, completed(3, json.dumps({"decision": "no_gpu", "reason": "no NVIDIA GPU"})))
        self.assertEqual((d["decision"], d["source"]), ("no_gpu", "watcher")); self.assertEqual(gpu_gate.exit_code(d), 3)
        self.assertEqual(gpu_gate.ask_watcher(["w"], 1, completed(3, json.dumps({"decision": "run"})))["decision"], "hold")   # mismatch stays fail-closed

    def test_gpu_watch_branch_path_and_env_are_found_and_obeyed(self):
        """skills/gpu-watch/scripts/gate.py (the third lookup path, where the watcher branch put it) and VP_GPU_WATCH_CMD both work through a real subprocess."""
        import subprocess
        fake = 'import json,sys\nprint(json.dumps({"decision":"hold","reason":"busy","retry_after_s":7,"source":"gpu-watch","argv":sys.argv[1:]}))\nsys.exit(75)\n'
        with tempfile.TemporaryDirectory() as t:
            g = Path(t) / "skills/gpu-watch/scripts"; g.mkdir(parents=True); (g / "gate.py").write_text(fake)
            self.assertEqual(gpu_gate.find_watcher({}, Path(t)), [sys.executable, str(g / "gate.py")])
            d = gpu_gate.decide(2743, env={}, repo=Path(t))
            self.assertEqual((d["decision"], d["source"], d["retry_after_s"]), ("hold", "watcher", 7))
            self.assertEqual(d["argv"], ["--job", "asr", "--vram-mib", "2743", "--json"])
            d = gpu_gate.decide(1, env={"VP_GPU_WATCH_CMD": f"{sys.executable} {g / 'gate.py'}"}, repo=Path(t) / "none")
            self.assertEqual(d["source"], "watcher")

    def test_watcher_answers_win_and_fail_closed(self):
        cmd = ["watcher"]
        run_ok = completed(0, json.dumps({"decision": "run", "reason": "ok"}))
        self.assertEqual(gpu_gate.ask_watcher(cmd, 2743, run_ok)["decision"], "run")
        self.assertEqual(run_ok.call_args[0][0][-5:], ["--job", "asr", "--vram-mib", "2743", "--json"])
        hold = gpu_gate.ask_watcher(cmd, 2743, completed(75, json.dumps({"decision": "hold", "reason": "busy", "retry_after_s": 30})))
        self.assertEqual((hold["decision"], hold["retry_after_s"]), ("hold", 30))
        for bad in (completed(1, ""), completed(0, "not json"), completed(0, json.dumps({"decision": "maybe"})), completed(75, json.dumps({"decision": "run"})),
                    mock.Mock(side_effect=OSError("boom")), mock.Mock(side_effect=__import__("subprocess").TimeoutExpired("w", 10))):
            d = gpu_gate.ask_watcher(cmd, 2743, bad)
            self.assertEqual(d["decision"], "hold", d); self.assertIn("watcher_error", d["reason"])

    def test_discovery_env_then_repo_paths_then_none(self):
        self.assertEqual(gpu_gate.find_watcher({"VP_GPU_WATCH_CMD": "python3 /x/gate.py"}, ROOT), ["python3", "/x/gate.py"])
        self.assertIsNone(gpu_gate.find_watcher({}, ROOT / "no-such-dir"))
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "skills/gpu-watch/scripts"; p.mkdir(parents=True); (p / "gate.py").write_text("")
            self.assertEqual(gpu_gate.find_watcher({}, Path(t))[1], str(p / "gate.py"))

    def test_decide_uses_watcher_when_present_else_builtin(self):
        with mock.patch.object(gpu_gate, "find_watcher", return_value=["w"]):
            d = gpu_gate.decide(2743, run=completed(0, json.dumps({"decision": "run", "reason": "ok"})))
        self.assertEqual(d["source"], "watcher")
        with mock.patch.object(gpu_gate, "find_watcher", return_value=None), mock.patch.object(gpu_gate, "cpu_temp_c", return_value=50.0):
            d = gpu_gate.decide(None, run=smi(5000, 6144, 50))
        self.assertEqual((d["source"], d["decision"]), ("builtin", "run"))


class Plan(unittest.TestCase):
    RUN = {"decision": "run", "reason": "ok", "source": "watcher"}

    def test_auto_run_uses_the_house_gpu_profile(self):
        p = tr.plan("cuda", gate=lambda v: self.RUN)
        self.assertEqual(p["profile"], {"model": "large-v3", "compute_type": "int8_float16", "device": "cuda"})

    def test_hold_and_no_gpu_never_produce_a_cpu_profile(self):
        for dec in ("hold", "no_gpu"):
            p = tr.plan("cuda", gate=lambda v, d=dec: {"decision": d, "reason": "x", "source": "t"})
            self.assertEqual((p["action"], p["profile"]), (dec, None))

    def test_explicit_cpu_is_the_medium_float32_profile_and_skips_the_gate(self):
        gate = mock.Mock()
        p = tr.plan("cpu", gate=gate)
        self.assertEqual(p["profile"], {"model": "medium", "compute_type": "float32", "device": "cpu"}); gate.assert_not_called()
        self.assertIn("explicitly", p["gate"]["reason"])

    def test_forbidden_combinations_are_refused(self):
        with self.assertRaises(tr.Refused):
            tr.plan("cuda", compute_type="float16", gate=lambda v: self.RUN)
        with self.assertRaises(tr.Refused):
            tr.plan("cpu", model="large-v3")

    def test_no_gate_is_recorded(self):
        p = tr.plan("cuda", no_gate=True)
        self.assertEqual((p["action"], p["gate"]["decision"]), ("run", "skipped"))

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as t:
            out = str(Path(t) / "o.json")
            for dec, code in (("hold", 75), ("no_gpu", 3)):
                with mock.patch.object(gpu_gate, "decide", return_value={"decision": dec, "reason": "x", "source": "t", "retry_after_s": 5}), \
                        mock.patch.object(tr, "preflight", return_value=pre_ok()), mock.patch("sys.stderr", new=io.StringIO()) as err:
                    self.assertEqual(tr.main(["a.wav", out]), code)
                    self.assertIn("NOT moved to the CPU" if dec == "hold" else "--device cpu", err.getvalue())
            self.assertEqual(tr.main(["a.wav", out, "--device", "cpu", "--model", "large-v3"]), 2)
            self.assertFalse(Path(out).exists())

    def test_wait_keeps_asking_then_holds(self):
        calls = []

        def decide(v):
            calls.append(1)
            return {"decision": "hold", "reason": "busy", "source": "t", "retry_after_s": 1}
        with mock.patch.object(gpu_gate, "decide", side_effect=decide), mock.patch.object(tr.time, "sleep") as sl, mock.patch.object(tr, "preflight", return_value=pre_ok()), \
                mock.patch.object(tr.time, "time", side_effect=[0, 0, 0, 5, 5, 5, 5, 5]), mock.patch("sys.stderr", new=io.StringIO()):
            self.assertEqual(tr.main(["a.wav", "o.json", "--wait", "2"]), 75)
        self.assertGreaterEqual(len(calls), 2); sl.assert_called()


class FakeModel:
    def __init__(self, *a):
        self.args = a

    def transcribe(self, pcm, **kw):
        self.kw = kw
        w = lambda t, s, e, p: SimpleNamespace(word=t, start=s, end=e, probability=p)  # noqa: E731
        seg = SimpleNamespace(start=0.1, end=1.0, text=" أهلا mario ", avg_logprob=-0.2, no_speech_prob=0.01, words=[w(" أهلا", 0.1, 0.4, 0.93), w("  ", 0.4, 0.45, 0.5), w(" mario", 0.5, 0.9, 0.71)])
        return iter([seg]), SimpleNamespace(language="ar", language_probability=0.99)


class RunAsr(unittest.TestCase):
    PROF = {"model": "large-v3", "compute_type": "int8_float16", "device": "cuda"}

    def run_fake(self, wav, prompt="Mario Zelda", **kw):
        import numpy as np
        made = {}

        def factory(name, device, compute_type, threads):
            made["m"] = FakeModel(name, device, compute_type, threads)
            return made["m"]
        env = tr.run_asr(str(wav), self.PROF, "ar", prompt, model_factory=factory, decode=lambda p: np.zeros(32000, dtype=np.float32), **kw)
        return env, made["m"]

    def test_raw_envelope_has_words_segments_and_provenance_for_an_explicit_unpinned_trial(self):
        with tempfile.TemporaryDirectory() as t:
            wav = Path(t) / "v.wav"; wav.write_bytes(b"RIFFfake")
            env, model = self.run_fake(wav, model_dir=t, allow_unpinned=True, engine=ENGINE_OK, lock=fake_lock(t)[1] | {})
        self.assertEqual([w["word"] for w in env["words"]], ["أهلا", "mario"])      # blank token dropped, spaces stripped
        self.assertEqual(env["words"][0], {"word": "أهلا", "start": 0.1, "end": 0.4, "prob": 0.93})
        self.assertEqual(env["model"], "faster-whisper large-v3 int8_float16 (cuda)")
        kw = model.kw
        self.assertEqual((kw["language"], kw["word_timestamps"], kw["temperature"], kw["beam_size"], kw["vad_filter"], kw["condition_on_previous_text"]), ("ar", True, 0.0, 5, False, False))
        r = env["run"]
        self.assertEqual((r["device"], r["audio_seconds"], r["detected_language"]), ("cuda", 2.0, "ar"))
        self.assertEqual(r["audio_sha256"], sha(b"RIFFfake"))
        self.assertEqual(r["decoding"]["initial_prompt_sha256"], sha(b"Mario Zelda"))
        self.assertEqual(env["segments"][0]["text"], "أهلا mario"); self.assertEqual(ws.missing_fields(env["words"]), [])

    def test_no_locked_copy_is_refused_unless_allow_unpinned_and_the_override_is_recorded(self):
        with tempfile.TemporaryDirectory() as t:
            wav = Path(t) / "v.wav"; wav.write_bytes(b"x")
            lock = fake_lock(Path(t) / "other" if (Path(t) / "other").mkdir() is None else t)[1]       # lock exists, no copy under t
            with self.assertRaises(tr.Refused) as cm:
                self.run_fake(wav, model_dir=t, engine=ENGINE_OK, lock=lock)
            self.assertIn("fetch_asr_models.py whisper-large-v3", str(cm.exception)); self.assertIn("--allow-unpinned", str(cm.exception))
            env, _ = self.run_fake(wav, model_dir=t, engine=ENGINE_OK, lock=lock, allow_unpinned=True)
        r = env["run"]
        self.assertEqual((r["model_source"], r["allow_unpinned"], r["model_verification"]), ("hub-unpinned", True, None))
        self.assertEqual(r["unpinned"], ["model: not a verified local copy"])
        rep = asr_qa.check(env)
        self.assertEqual({c["id"]: c["status"] for c in rep["checks"]}["provenance"], "fail")        # the QA gate keeps an unpinned trial from being delivered

    def test_locked_copy_is_verified_and_recorded(self):
        with tempfile.TemporaryDirectory() as t:
            root, lock = fake_lock(t); wav = root / "v.wav"; wav.write_bytes(b"x")
            env, model = self.run_fake(wav, model_dir=t, engine=ENGINE_OK, lock=lock)
        r = env["run"]
        self.assertEqual((r["model_source"], r["unpinned"], r["allow_unpinned"], r["model_verification"]["method"]), ("local-locked", [], False, "sha256"))
        self.assertTrue(model.args[0].endswith("faster-whisper-large-v3"))
        self.assertEqual(r["pins"]["faster_whisper"], PINS["faster_whisper"])
        self.assertEqual({c["id"]: c["status"] for c in asr_qa.check(env)["checks"]}["provenance"], "pass")

    def test_model_not_in_the_lock_is_refused(self):
        with self.assertRaises(tr.Refused):
            tr.model_location("tiny", "/nowhere", lock={})
        self.assertEqual(tr.model_location("tiny", "/nowhere", True, lock={})[:2], ("tiny", "hub-unpinned"))

    def test_size_is_checked_every_run_hash_on_first_use_then_marker_then_deep(self):
        with tempfile.TemporaryDirectory() as t:
            root, lock = fake_lock(t)
            first = tr.model_location("large-v3", t, lock=lock)
            self.assertEqual((first[1], first[2]["method"]), ("local-locked", "sha256"))
            self.assertTrue((root / "faster-whisper-large-v3/model.bin.verified").is_file())
            calls = []
            real = fam.sha256_file
            with mock.patch.object(fam, "sha256_file", side_effect=lambda p: calls.append(p) or real(p)):
                self.assertEqual(tr.model_location("large-v3", t, lock=lock)[2]["method"], "marker"); self.assertEqual(calls, [])
                self.assertEqual(tr.model_location("large-v3", t, deep=True, lock=lock)[2]["method"], "sha256"); self.assertEqual(len(calls), 1)
            mb = root / "faster-whisper-large-v3/model.bin"
            mb.write_bytes(b"model-bytes!")                                        # wrong size: refused without hashing
            with self.assertRaises(tr.Refused) as cm:
                tr.model_location("large-v3", t, lock=lock)
            self.assertIn("size", str(cm.exception))

    def test_same_size_corruption_is_caught_on_deep_check_and_after_the_file_changes(self):
        with tempfile.TemporaryDirectory() as t:
            root, lock = fake_lock(t)
            tr.model_location("large-v3", t, lock=lock)                            # writes the marker
            mb = root / "faster-whisper-large-v3/model.bin"
            import os as _os
            st = mb.stat(); mb.write_bytes(b"MODEL-BYTES")                           # same size, different content
            _os.utime(mb, ns=(st.st_atime_ns, st.st_mtime_ns))                      # same mtime: the marker still matches, only --verify can see it
            self.assertEqual(tr.model_location("large-v3", t, lock=lock)[2]["method"], "marker")
            with self.assertRaises(tr.Refused) as cm:
                tr.model_location("large-v3", t, deep=True, lock=lock)
            self.assertIn("SHA256", str(cm.exception)); self.assertFalse((mb.parent / "model.bin.verified").exists())
            mb.write_bytes(b"MODEL-BYTES"); _os.utime(mb, ns=(st.st_atime_ns, st.st_mtime_ns + 5))   # changed mtime: re-hashed, caught without --verify
            with self.assertRaises(tr.Refused):
                tr.model_location("large-v3", t, lock=lock)

    def test_a_copy_with_a_wrong_hash_is_refused_even_with_allow_unpinned(self):
        with tempfile.TemporaryDirectory() as t:
            root, lock = fake_lock(t)
            lock["whisper-large-v3"]["files"][0]["sha256"] = "0" * 64
            with self.assertRaises(tr.Refused):
                tr.model_location("large-v3", t, allow_unpinned=True, lock=lock)

    def test_engine_versions_must_match_the_pins(self):
        self.assertEqual(tr.check_engine(ENGINE_OK), [])
        bad = {"faster_whisper": PINS["faster_whisper"], "ctranslate2": "4.8.4"}
        self.assertEqual(tr.check_engine(bad), [f"ctranslate2 4.8.4 != pinned {PINS['ctranslate2']}"])
        self.assertEqual(len(tr.check_engine({})), 2)
        with tempfile.TemporaryDirectory() as t:
            root, lock = fake_lock(t)
            with self.assertRaises(tr.Refused) as cm:
                tr.preflight(self.PROF, t, engine=bad, lock=lock)
            self.assertIn("asr.pins", str(cm.exception))
            pre = tr.preflight(self.PROF, t, allow_unpinned=True, engine=bad, lock=lock)
            self.assertEqual(pre["unpinned"], [f"engine: ctranslate2 4.8.4 != pinned {PINS['ctranslate2']}"])
            wav = root / "v.wav"; wav.write_bytes(b"x")
            env, _ = self.run_fake(wav, pre=pre)
            self.assertEqual(env["run"]["unpinned"], pre["unpinned"])
            self.assertEqual({c["id"]: c["status"] for c in asr_qa.check(env)["checks"]}["provenance"], "fail")

    def test_cli_refuses_before_asking_the_gate(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(gpu_gate, "decide") as gate, mock.patch("sys.stderr", new=io.StringIO()) as err:
            out = Path(t) / "o.json"
            self.assertEqual(tr.main(["a.wav", str(out), "--model-dir", t]), 2)
            gate.assert_not_called(); self.assertFalse(out.exists()); self.assertIn("no locked copy", err.getvalue())

    def test_dry_run_exits_with_the_gates_code_and_loads_nothing(self):
        for dec, code in (("run", 0), ("hold", 75), ("no_gpu", 3)):
            with mock.patch.object(gpu_gate, "decide", return_value={"decision": dec, "reason": "x", "source": "t", "retry_after_s": 5}), \
                    mock.patch.object(tr, "run_asr") as run, mock.patch("sys.stdout", new=io.StringIO()) as out:
                self.assertEqual(tr.main(["a.wav", "o.json", "--dry-run"]), code, dec)
                run.assert_not_called(); self.assertEqual(json.loads(out.getvalue())["action"], dec)
        with mock.patch("sys.stdout", new=io.StringIO()) as out:
            self.assertEqual(tr.main(["a.wav", "o.json", "--dry-run", "--device", "cpu"]), 0)       # explicit CPU: nothing to gate
            self.assertEqual(json.loads(out.getvalue())["gate"]["decision"], "skipped")


class CtcPinned(unittest.TestCase):
    def lock(self, t, name, files):
        d = Path(t)
        entry = {"kind": "hf", "repo": "x/y", "revision": "a" * 40, "dest": "wav2vec2-large-xlsr-53-arabic", "files": files}
        return {"ctc-ar": entry, "ctc-en": {"kind": "url", "url": "https://x/ckpt.pth", "dest": "torch-hub/checkpoints/ckpt.pth", "sha256": sha(b"ck"), "bytes": 2}}

    def test_arabic_model_is_refused_unless_locked_or_explicitly_allowed_and_then_still_pinned_to_the_revision(self):
        with tempfile.TemporaryDirectory() as t:
            lock = self.lock(t, "ctc-ar", [{"file": "pytorch_model.bin", "sha256": sha(b"w"), "bytes": 1}])
            env = {"VP_CTC_AR_MODEL_DIR": str(Path(t) / "nothing")}
            with self.assertRaises(SystemExit) as cm:
                ctc_align.resolve_model("ar", False, env, lock, t)
            self.assertIn("fetch_asr_models.py ctc-ar", str(cm.exception))
            self.assertEqual(ctc_align.resolve_model("ar", True, env, lock, t), (ctc_align.AR_MODEL, {"revision": "a" * 40}))   # never the floating default branch

    def test_arabic_local_copy_is_verified(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t) / "ar"; d.mkdir(); (d / "pytorch_model.bin").write_bytes(b"w")
            lock = self.lock(t, "ctc-ar", [{"file": "pytorch_model.bin", "sha256": sha(b"w"), "bytes": 1}])
            env = {"VP_CTC_AR_MODEL_DIR": str(d)}
            self.assertEqual(ctc_align.resolve_model("ar", False, env, lock, t), (str(d), {}))
            self.assertTrue((d / "pytorch_model.bin.verified").is_file())
            (d / "pytorch_model.bin").write_bytes(b"X"); os.utime(d / "pytorch_model.bin", ns=(1, 1))    # same size, new mtime: re-hashed, refused even with the trial flag
            with self.assertRaises(SystemExit) as cm:
                ctc_align.resolve_model("ar", True, env, lock, t)
            self.assertIn("failed verification", str(cm.exception))

    def test_english_checkpoint_follows_the_same_rule(self):
        with tempfile.TemporaryDirectory() as t:
            lock = self.lock(t, "ctc-en", [])
            env = {"TORCH_HOME": t}
            with self.assertRaises(SystemExit):
                ctc_align.resolve_model("en", False, env, lock, t)
            self.assertEqual(ctc_align.resolve_model("en", True, env, lock, t), (None, {}))
            ck = Path(t) / "hub/checkpoints"; ck.mkdir(parents=True); (ck / "ckpt.pth").write_bytes(b"ck")
            self.assertEqual(ctc_align.resolve_model("en", False, env, lock, t), (None, {}))
            (ck / "ckpt.pth").write_bytes(b"xx"); os.utime(ck / "ckpt.pth", ns=(1, 1))
            with self.assertRaises(SystemExit):
                ctc_align.resolve_model("en", True, env, lock, t)

    def test_cli_has_the_flag_and_the_real_lock_names_the_aligners(self):
        self.assertIn("--allow-unpinned", (ROOT / "skills/word-captions-arabic-english/scripts/ctc_align.py").read_text(encoding="utf-8"))
        real = fam.load_lock()
        self.assertRegex(real["ctc-ar"]["revision"], r"^[0-9a-f]{40}$")


class Normalise(unittest.TestCase):
    def setUp(self):
        self.raw = ws.load_words(FIX / "raw_ar_en.json")
        self.script = (FIX / "script_ar_en.txt").read_text(encoding="utf-8").split()

    def test_langs_glossary_and_deviations(self):
        words, devs = nw.normalise(self.raw, self.script)
        by = {w["word"]: w for w in words}
        self.assertEqual(by["Mario"]["lang"], "en"); self.assertEqual(by["Mario"]["src"], "script"); self.assertEqual(by["أهلا"]["lang"], "ar")   # script spelling wins
        self.assertEqual([d["kind"] for d in devs], ["replace"]); self.assertEqual(devs[0]["decision"], "spoken")
        self.assertEqual((devs[0]["script"], devs[0]["spoken"]), ("وقبعته الحمراء", "وقبعه الحمرا"))
        self.assertEqual([w["word"] for w in words][-2:], ["وقبعه", "الحمرا"])         # spoken wins by default (verbatim rule)
        self.assertEqual([w["start"] for w in words], [w["start"] for w in self.raw])  # raw times untouched

    def test_decision_script_uses_script_spelling_with_raw_times(self):
        _, devs = nw.normalise(self.raw, self.script)
        words, devs2 = nw.normalise(self.raw, self.script, decisions={devs[0]["id"]: "script"})
        self.assertEqual([w["word"] for w in words][-2:], ["وقبعته", "الحمراء"])
        self.assertEqual([w.get("src") for w in words][-2:], ["script", "script"])
        self.assertEqual((words[-2]["start"], words[-1]["end"]), (2.85, 3.70))
        self.assertEqual(devs2[0]["decision"], "script")

    def test_split_and_merge_are_resolved_without_a_deviation(self):
        raw = [{"word": "في", "start": 0.0, "end": 0.2}, {"word": "كده", "start": 0.2, "end": 0.5}, {"word": "play", "start": 0.6, "end": 0.8}, {"word": "station", "start": 0.8, "end": 1.2}]
        words, devs = nw.normalise(raw, ["فيكده", "PlayStation"])
        self.assertEqual(devs, [])
        self.assertEqual([(w["word"], w["start"], w["end"], w["src"]) for w in words], [("فيكده", 0.0, 0.5, "merge"), ("PlayStation", 0.6, 1.2, "merge")])
        words, devs = nw.normalise([{"word": "فيكده", "start": 0.0, "end": 0.5}], ["في", "كده"])
        self.assertEqual(devs, []); self.assertEqual([(w["word"], w["src"]) for w in words], [("في", "split"), ("كده", "split")])
        self.assertEqual((words[0]["start"], words[-1]["end"]), (0.0, 0.5)); self.assertEqual(words[0]["end"], words[1]["start"])

    def test_adlib_extra_word_is_kept_missing_word_is_not_invented_and_drop_works(self):
        raw = [{"word": "يلا", "start": 0.0, "end": 0.3}, {"word": "بسرعة", "start": 0.3, "end": 0.8}, {"word": "دلوقتي", "start": 0.8, "end": 1.2}]
        words, devs = nw.normalise(raw, ["يلا", "دلوقتي"])
        self.assertEqual([d["kind"] for d in devs], ["extra_spoken"]); self.assertEqual([w["word"] for w in words], ["يلا", "بسرعة", "دلوقتي"])
        words, _ = nw.normalise(raw, ["يلا", "دلوقتي"], decisions={devs[0]["id"]: "drop"})
        self.assertEqual([w["word"] for w in words], ["يلا", "دلوقتي"])
        words, devs = nw.normalise(raw[:1] + raw[2:], ["يلا", "بسرعة", "دلوقتي"])
        self.assertEqual([d["kind"] for d in devs], ["missing_spoken"]); self.assertEqual([w["word"] for w in words], ["يلا", "دلوقتي"])

    def test_no_script_still_tags_languages_and_emphasis_and_keeps_prob(self):
        words, devs = nw.normalise(self.raw, None, emphasis={"mario": "hot"})
        self.assertEqual(devs, []); self.assertEqual(sum(w["lang"] == "en" for w in words), 1)
        self.assertEqual([w.get("key") for w in words if w["word"] == "mario"], ["hot"]); self.assertEqual(words[0]["prob"], 0.95)

    def test_glossary_fixes_latin_spelling_without_a_script(self):
        words, _ = nw.normalise(self.raw, None, glossary={"mario": "Mario"})
        m = next(w for w in words if w["word"] == "Mario")
        self.assertEqual((m["lang"], m["src"]), ("en", "glossary"))

    def test_regroup_handles_mixed_split_merge_and_rejects_non_matches(self):
        self.assertEqual(nw._regroup(["ab", "c"], ["a", "bc"]), [([0, 1], [0, 1])])   # boundary moved: one shared group
        self.assertEqual(nw._regroup(["abc", "d"], ["ab", "c", "d"]), [([0], [0, 1]), ([1], [2])])
        self.assertEqual(nw._regroup(["a", "b", "cd"], ["ab", "c", "d"]), [([0, 1], [0]), ([2], [1, 2])])
        self.assertIsNone(nw._regroup(["abc"], ["abd"]))

    def test_detect_lang(self):
        self.assertEqual([nw.detect_lang(x) for x in ("أهلا", "Mario", "3D", "2026", "ar-EG", "الـPS5")], ["ar", "en", "en", "num", "en", "ar"])

    def test_cli_round_trip_and_raw_is_not_modified(self):
        raw_bytes = (FIX / "raw_ar_en.json").read_bytes()
        with tempfile.TemporaryDirectory() as t:
            out, dev = Path(t) / "src.json", Path(t) / "dev.json"
            with mock.patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(nw.main([str(FIX / "raw_ar_en.json"), str(out), "--script", str(FIX / "script_ar_en.txt"), "--deviations-out", str(dev)]), 0)
            doc = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual((doc["timeline"], doc["schemaVersion"], doc["script_aligned"]), ("source", "1.1", True))
            self.assertNotIn("run", doc); self.assertEqual(len(json.loads(dev.read_text(encoding="utf-8"))["deviations"]), 1)
            self.assertEqual(asr_qa.check(ws.load_envelope(out), stage="source")["status"], "pass")
        self.assertEqual((FIX / "raw_ar_en.json").read_bytes(), raw_bytes)


class Qa(unittest.TestCase):
    def env(self, words, lang="ar"):
        return {"language": lang, "words": words}

    def w(self, word, s, e, p=0.9):
        return {"word": word, "start": s, "end": e, "prob": p}

    def ids(self, rep, status):
        return {c["id"] for c in rep["checks"] if c["status"] == status}

    def test_fixture_passes_with_a_confidence_warning_list(self):
        env = ws.load_envelope(FIX / "raw_ar_en.json")
        rep = asr_qa.check(env)       # a hand-written fixture has no run block: only the provenance check may warn
        self.assertEqual({c["id"] for c in rep["checks"] if c["status"] != "pass"}, {"provenance"})
        cfg = {**house_standards.get("asr.qa"), "low_prob": 0.65}      # lists the two shaky words with their times
        conf = next(c for c in asr_qa.check(env, cfg=cfg)["checks"] if c["id"] == "confidence")
        self.assertEqual([r["word"] for r in conf["review"]], ["وقبعه", "الحمرا"]); self.assertEqual(conf["review"][0]["start"], 2.85)

    def test_collapsed_zero_length_word_fails(self):
        rep = asr_qa.check(self.env([self.w("أ", 0.0, 0.5), self.w("ب", 0.5, 0.5)]))
        self.assertIn("collapsed", self.ids(rep, "fail")); self.assertEqual(rep["status"], "fail")

    def test_repeat_loop_fails(self):
        rep = asr_qa.check(self.env([self.w("شكرا", i * 0.4, i * 0.4 + 0.3) for i in range(6)]))
        self.assertIn("repeat_loop", self.ids(rep, "fail"))

    def test_translation_suspect_fails_only_for_arabic_decode(self):
        words = [self.w(x, i * 0.5, i * 0.5 + 0.4) for i, x in enumerate("the red cap of mario was hidden".split())]
        self.assertIn("translation_suspect", self.ids(asr_qa.check(self.env(words, "ar")), "fail"))
        self.assertNotIn("translation_suspect", self.ids(asr_qa.check(self.env(words, "en")), "fail"))

    def test_low_confidence_thresholds(self):
        words = [self.w("كلمة", i * 0.5, i * 0.5 + 0.4, 0.2 if i < 5 else 0.9) for i in range(10)]
        words = [{**x, "word": f"ك{i}"} for i, x in enumerate(words)]
        self.assertIn("confidence", self.ids(asr_qa.check(self.env(words)), "warn") | self.ids(asr_qa.check(self.env(words)), "fail"))
        self.assertIn("confidence", self.ids(asr_qa.check(self.env(words)), "fail"))   # 50 % > fail fraction

    def test_contract_and_monotonic(self):
        self.assertIn("contract", self.ids(asr_qa.check({"words": [{"word": "x", "start": 0.0}]}), "fail"))
        rep = asr_qa.check(self.env([self.w("أ", 1.0, 1.5), self.w("ب", 0.5, 0.9)]))
        self.assertIn("monotonic", self.ids(rep, "fail"))

    def test_source_stage_needs_lang_tags(self):
        rep = asr_qa.check(self.env([{"word": "أ", "start": 0.0, "end": 0.4}]), stage="source")
        self.assertIn("lang_tags", self.ids(rep, "fail"))

    def test_audio_checks_flag_words_on_silence_and_past_the_end(self):
        import numpy as np
        import soundfile as sf
        sr = 16000
        y = np.zeros(sr * 3, dtype=np.float32)
        t = np.arange(sr) / sr
        y[: sr] = 0.3 * np.sin(2 * np.pi * 220 * t)          # speech-like energy only in the first second
        y += 1e-5 * np.random.default_rng(0).standard_normal(len(y)).astype(np.float32)
        words = [self.w("ا", 0.1, 0.4), self.w("ب", 0.5, 0.9), self.w("ج", 1.6, 2.0), self.w("د", 2.1, 3.4)]
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "a.wav"; sf.write(p, y, sr)
            rep = asr_qa.check(self.env(words), audio=str(p))
            self.assertIn("on_silence", self.ids(rep, "fail")); self.assertIn("within_audio", self.ids(rep, "fail"))
            ok = asr_qa.check(self.env(words[:2]), audio=str(p))
            self.assertNotIn("on_silence", self.ids(ok, "fail")); self.assertNotIn("within_audio", self.ids(ok, "fail"))

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as t, mock.patch("sys.stdout", new=io.StringIO()):
            bad = Path(t) / "bad.json"; bad.write_text("{not json")
            self.assertEqual(asr_qa.main([str(bad)]), 2)
            self.assertEqual(asr_qa.main([str(FIX / "raw_ar_en.json"), "--report", str(Path(t) / "r.json")]), 0)
            self.assertIn("checks", json.loads((Path(t) / "r.json").read_text()))


class Schema(unittest.TestCase):
    def test_round_trip_keeps_extra_keys(self):
        legacy = {"w": "أ", "s": 1.0, "e": 2.0, "src": "ctc", "lang": "ar"}
        can = ws.to_canonical_word(legacy)
        self.assertEqual(can, {"src": "ctc", "lang": "ar", "word": "أ", "start": 1.0, "end": 2.0})
        self.assertEqual(ws.to_legacy_word(can)["w"], "أ")
        self.assertEqual(ws.to_canonical_word({"word": "a", "start": 1, "end": 2, "s": 9}), {"word": "a", "start": 1, "end": 2})

    def test_load_accepts_list_and_envelope(self):
        for data in ([{"w": "a", "s": 0, "e": 1}], {"words": [{"word": "a", "start": 0, "end": 1}]}):
            self.assertEqual(ws.load_words(data), [{"word": "a", "start": 0, "end": 1}])
        with self.assertRaises(ValueError):
            ws.load_words({"nope": 1})

    def test_apply_times_by_index(self):
        words = [{"word": "a", "start": 0.0, "end": 0.1, "lang": "ar", "key": "hot"}]
        out = ws.apply_times(words, [{"w": "a", "s": 0.3, "e": 0.6, "src": "ctc"}])
        self.assertEqual(out[0], {"word": "a", "start": 0.3, "end": 0.6, "lang": "ar", "key": "hot", "timing_src": "ctc"})
        with self.assertRaises(ValueError):
            ws.apply_times(words, [])

    def test_spoken_vs_script_reads_the_raw_envelope_regression(self):
        import spoken_vs_script as svs
        words = svs.load_words(FIX / "raw_ar_en.json")
        dev = svs.deviations((FIX / "script_ar_en.txt").read_text(encoding="utf-8").split(), words)
        self.assertEqual([d["kind"] for d in dev], ["replace"])
        legacy = [{"w": "hello", "s": 0.0, "e": 0.4}]
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "l.json"; p.write_text(json.dumps(legacy))
            self.assertEqual(svs.load_words(p)[0]["w"], "hello")

    def test_downstream_scripts_accept_the_source_file(self):
        """words.source.json from normalize_words.py has the shape onset_snap.py and remap_timeline.py read."""
        import remap_timeline
        words, _ = nw.normalise(ws.load_words(FIX / "raw_ar_en.json"), None)
        edl = {"segments": [{"srcStart": 0.0, "srcEnd": 5.0, "speed": 1.0, "outDur": 5.0}]}
        out = remap_timeline.remap_words_to_edl(edl, words)
        self.assertEqual(len(out), len(words)); self.assertEqual(out[6]["lang"], "en")


class Lock(unittest.TestCase):
    def setUp(self):
        self.lock = {"models": fam.load_lock()}   # docs/setup/models.lock.json is the one source of truth

    def test_every_entry_is_pinned(self):
        for name, m in self.lock["models"].items():
            self.assertTrue(m["license"] and m["role"], name)
            if m["kind"] == "hf":
                self.assertRegex(m["revision"], r"^[0-9a-f]{40}$", name)
                self.assertTrue(any(f["file"] in ("model.bin", "pytorch_model.bin") for f in m["files"]), name)
                for f in m["files"]:
                    self.assertRegex(f["sha256"], r"^[0-9a-f]{64}$"); self.assertGreater(f["bytes"], 0)
            else:
                self.assertRegex(m["sha256"], r"^[0-9a-f]{64}$"); self.assertTrue(m["url"].startswith("https://"))

    def test_house_profiles_have_a_locked_model_and_engine_pins_agree(self):
        self.assertIn(f"whisper-{house_standards.get('asr.gpu.model')}", self.lock["models"])
        self.assertIn(f"whisper-{house_standards.get('asr.cpu_fallback.model')}", self.lock["models"])
        pins = house_standards.get("asr.pins")
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8"); lock = (ROOT / "requirements-lock.txt").read_text(encoding="utf-8")
        self.assertIn(f'"faster-whisper=={pins["faster_whisper"]}"', text); self.assertIn(f"faster-whisper=={pins['faster_whisper']}", lock)
        self.assertIn(f"ctranslate2=={pins['ctranslate2']}", lock)

    def test_default_set_is_the_two_production_profiles(self):
        self.assertEqual(fam.DEFAULT_SET, ("whisper-large-v3", "whisper-medium"))


class Fetch(unittest.TestCase):
    def fake_opener(self, payload):
        return lambda req, timeout=0: io.BytesIO(payload)

    def test_download_verifies_and_renames(self):
        data = b"model-bytes" * 100
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "a/model.bin"
            fam.download("https://example.invalid/x", dest, hashlib.sha256(data).hexdigest(), self.fake_opener(data))
            self.assertTrue(fam.verify_file(dest, hashlib.sha256(data).hexdigest(), len(data))); self.assertFalse(dest.with_name("model.bin.part").exists())

    def test_wrong_hash_deletes_the_partial_file_and_raises(self):
        with tempfile.TemporaryDirectory() as t:
            dest = Path(t) / "model.bin"
            with self.assertRaises(fam.HashMismatch):
                fam.download("https://example.invalid/x", dest, "0" * 64, self.fake_opener(b"tampered"))
            self.assertFalse(dest.exists()); self.assertFalse(dest.with_name("model.bin.part").exists())

    def test_targets_use_the_pinned_revision(self):
        lock = fam.load_lock()
        t = fam.targets("whisper-large-v3", lock["whisper-large-v3"], Path("/m"), env={})
        self.assertTrue(all("/resolve/edaa852ec7e145841d8ffdb056a99866b5f0a478/" in u for u, *_ in t))
        self.assertIn(Path("/m/faster-whisper-large-v3/model.bin"), [d for _, d, *_ in t])
        ctc = fam.targets("ctc-en", lock["ctc-en"], Path("/m"), env={"TORCH_HOME": "/th"})
        self.assertEqual(ctc[0][1], Path("/th/hub/checkpoints/wav2vec2_fairseq_base_ls960_asr_ls960.pth"))

    def test_verify_mode_reports_missing_without_downloading(self):
        with tempfile.TemporaryDirectory() as t, mock.patch("sys.stdout", new=io.StringIO()), mock.patch.object(fam, "download") as dl:
            self.assertEqual(fam.main(["--verify", "--root", t, "whisper-small"]), 1); dl.assert_not_called()
            self.assertEqual(fam.main(["--root", t, "nope"]), 2)


class OmarP2(unittest.TestCase):
    """Review of 82c3a09, P2 items 4-9 and the house wording."""

    def test_arabic_indic_digits_fold_to_ascii_and_are_tagged_num(self):
        self.assertEqual(nw.fold("٣"), nw.fold("3")); self.assertEqual(nw.fold("۲۰۲۶"), "2026")
        self.assertEqual([nw.detect_lang(x) for x in ("٣", "۲۰", "٣D", "٣ مرات", "3")], ["num", "num", "en", "ar", "num"])
        raw = [{"word": "٣", "start": 0.0, "end": 0.3}, {"word": "مرات", "start": 0.3, "end": 0.7}]
        words, devs = nw.normalise(raw, ["3", "مرات"])
        self.assertEqual(devs, []); self.assertEqual([(w["word"], w["lang"]) for w in words], [("3", "num"), ("مرات", "ar")])   # equal after folding: no deviation
        words, _ = nw.normalise(raw, None)
        self.assertEqual(words[0]["lang"], "num")

    def test_glossary_multi_token_and_arabic_aliases(self):
        raw = [{"word": "استخدمنا", "start": 0.0, "end": 0.5, "prob": 0.9}, {"word": "سيلينيوم", "start": 0.5, "end": 1.0, "prob": 0.6},
               {"word": "ويب", "start": 1.0, "end": 1.3, "prob": 0.8}, {"word": "درايفر", "start": 1.3, "end": 2.0, "prob": 0.7}, {"word": "مرات", "start": 2.0, "end": 2.4}]
        for g in ({"سيلينيوم ويب درايفر": "Selenium WebDriver"}, {"Selenium WebDriver": ["سيلينيوم ويب درايفر", "selenium web driver"]}):
            words, _ = nw.normalise(raw, None, glossary=g)
            self.assertEqual([w["word"] for w in words], ["استخدمنا", "Selenium", "WebDriver", "مرات"], g)
            sel, wd = words[1], words[2]
            self.assertEqual((sel["start"], wd["end"], sel["end"] == wd["start"]), (0.5, 2.0, True))      # the matched span is shared, no gap
            self.assertEqual((sel["lang"], sel["src"], sel["prob"]), ("en", "glossary", 0.6))            # weakest probability of the run
        words, _ = nw.normalise([{"word": "selenium", "start": 0, "end": 1}, {"word": "Web", "start": 1, "end": 2}, {"word": "driver", "start": 2, "end": 3}], None, glossary={"Selenium WebDriver": ["selenium web driver"]})
        self.assertEqual([w["word"] for w in words], ["Selenium", "WebDriver"])
        words, _ = nw.normalise([{"word": "ويب", "start": 0, "end": 1}], None, glossary={"سيلينيوم ويب درايفر": "Selenium WebDriver"})
        self.assertEqual(words[0]["word"], "ويب")          # a partial alias does not match
        long_short = nw.glossary_entries({"a b": "X", "a b c": "Y"})
        self.assertEqual([len(t) for t, _ in long_short], [3, 2])      # longest alias first

    def test_deviation_ids_do_not_depend_on_earlier_decisions(self):
        raw = [{"word": "يلا", "start": 0.0, "end": 0.3}, {"word": "بسرعة", "start": 0.3, "end": 0.8}, {"word": "دلوقتي", "start": 0.8, "end": 1.2},
               {"word": "خلاص", "start": 1.5, "end": 1.9}, {"word": "كده", "start": 2.0, "end": 2.4}]
        script = ["يلا", "دلوقتي", "طيب", "خلاص", "كده"]
        base, devs0 = nw.normalise(raw, script)
        ids = [d["id"] for d in devs0]
        self.assertEqual([d["kind"] for d in devs0], ["extra_spoken", "missing_spoken"]); self.assertRegex(ids[0], r"^d@0\.30-[0-9a-f]{6}$"); self.assertRegex(ids[1], r"^d@1\.20-[0-9a-f]{6}$")
        for dec in ({ids[0]: "drop"}, {ids[0]: "drop", ids[1]: "script"}, {ids[0]: "spoken"}):
            _, devs = nw.normalise(raw, script, decisions=dec)
            self.assertEqual([d["id"] for d in devs], ids, dec)
        _, devs = nw.normalise(raw, script, decisions={ids[0]: "drop"})
        self.assertEqual([d["decided"] for d in devs], [True, False])

    def test_unknown_decision_id_and_bad_values_are_errors(self):
        raw = ws.load_words(FIX / "raw_ar_en.json"); script = (FIX / "script_ar_en.txt").read_text(encoding="utf-8").split()
        with self.assertRaises(ValueError) as cm:
            nw.normalise(raw, script, decisions={"d@9.00-abcdef": "script"})
        self.assertIn("d@9.00-abcdef", str(cm.exception))
        with self.assertRaises(ValueError):
            nw.normalise(raw, script, decisions={nw.normalise(raw, script)[1][0]["id"]: "maybe"})
        with self.assertRaises(ValueError):
            nw.normalise(raw, None, decisions={"d@0.00-abcdef": "drop"})
        with tempfile.TemporaryDirectory() as t, mock.patch("sys.stderr", new=io.StringIO()) as err:
            dec = Path(t) / "d.json"; dec.write_text(json.dumps({"d@1.00-000000": "script"}))
            self.assertEqual(nw.main([str(FIX / "raw_ar_en.json"), str(Path(t) / "o.json"), "--script", str(FIX / "script_ar_en.txt"), "--decisions", str(dec)]), 2)
            self.assertIn("match no deviation", err.getvalue()); self.assertFalse((Path(t) / "o.json").exists())

    def test_script_decision_on_an_adlib_shows_nothing_and_on_a_replace_uses_script_words(self):
        raw = [{"word": "يلا", "start": 0.0, "end": 0.3}, {"word": "بسرعة", "start": 0.3, "end": 0.8}, {"word": "دلوقتي", "start": 0.8, "end": 1.2}]
        did = nw.normalise(raw, ["يلا", "دلوقتي"])[1][0]["id"]
        words, devs = nw.normalise(raw, ["يلا", "دلوقتي"], decisions={did: "script"})
        self.assertEqual([w["word"] for w in words], ["يلا", "دلوقتي"]); self.assertTrue(devs[0]["decided"])

    def _qa(self, words, **kw):
        rep = asr_qa.check({"language": "ar", "words": words}, **kw)
        return {c["id"]: c for c in rep["checks"]}, rep

    def test_wer_cer_gate_with_house_thresholds(self):
        cfg = house_standards.get("asr.qa")
        script = "أهلا بيكم في فيديو جديد عن ماريو وقبعته الحمراء".split()
        mk = lambda ws_: [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.3, "prob": 0.9} for i, w in enumerate(ws_)]   # noqa: E731
        c, rep = self._qa(mk(script), script=script)
        self.assertEqual((c["wer"]["status"], c["cer"]["status"], rep["counts"]["wer"]), ("pass", "pass", 0.0))
        c, _ = self._qa(mk(script[:7] + ["قبعتو", "الحمرا"]), script=script)               # two misspelt words of nine: 0.22 WER, still below warn
        self.assertEqual(c["wer"]["status"], "pass")
        c, _ = self._qa(mk(script[:5] + ["كلام", "تاني", "خالص", "هنا"]), script=script)     # four of nine wrong: 0.44 -> warn
        self.assertEqual(c["wer"]["status"], "warn"); self.assertGreater(c["wer"]["value"], cfg["wer_warn"]); self.assertLessEqual(c["wer"]["value"], cfg["wer_fail"])
        c, rep = self._qa(mk("كلام مختلف تماما عن النص ده خالص يا جماعة".split()), script=script)
        self.assertEqual((c["wer"]["status"], c["cer"]["status"], rep["status"]), ("fail", "fail", "fail"))
        c, _ = self._qa(mk(script), script=script, stage="source")
        self.assertEqual(c["wer"]["status"], "warn"); self.assertIn("raw file", c["wer"]["detail"])
        self.assertEqual(asr_qa.edit_distance("kitten", "sitting"), 3); self.assertEqual(asr_qa.edit_distance([], ["a"]), 1)

    def test_wer_cer_use_house_keys_and_are_applied_through_the_cli(self):
        with tempfile.TemporaryDirectory() as t, mock.patch("sys.stdout", new=io.StringIO()) as out:
            bad = Path(t) / "s.txt"; bad.write_text("شيء تماما مختلف عن الكلام المنطوق هنا يا جماعة", encoding="utf-8")
            self.assertEqual(asr_qa.main([str(FIX / "raw_ar_en.json"), "--script", str(bad)]), 1)
            self.assertIn("WER", out.getvalue())
            self.assertEqual(asr_qa.main([str(FIX / "raw_ar_en.json"), "--script", str(FIX / "script_ar_en.txt")]), 0)

    def test_deviation_rate_gate_and_require_decisions(self):
        cfg = house_standards.get("asr.qa")
        words = [{"word": f"ك{i}", "start": i * 0.5, "end": i * 0.5 + 0.4, "prob": 0.9} for i in range(20)]
        dev = lambda n, decided=True: {"deviations": [{"id": f"d{i:03d}@{i}.00", "kind": "replace", "script": "أ", "spoken": "ب", "decision": "spoken", "decided": decided} for i in range(n)], "script_words": 20}   # noqa: E731
        c, _ = self._qa(words, deviations=dev(2)); self.assertEqual(c["deviation_rate"]["status"], "pass")
        c, _ = self._qa(words, deviations=dev(4)); self.assertEqual(c["deviation_rate"]["status"], "warn"); self.assertGreater(c["deviation_rate"]["value"], cfg["deviation_rate_warn"])
        c, rep = self._qa(words, deviations=dev(8)); self.assertEqual((c["deviation_rate"]["status"], rep["status"]), ("fail", "fail"))
        c, _ = self._qa(words, deviations=dev(2, decided=False), require_decisions=True)
        self.assertEqual(c["decisions"]["status"], "fail"); self.assertEqual(c["decisions"]["undecided"], ["d000@0.00", "d001@1.00"])
        c, _ = self._qa(words, deviations=dev(2), require_decisions=True); self.assertEqual(c["decisions"]["status"], "pass")
        c, _ = self._qa(words, deviations=dev(0), require_decisions=True); self.assertEqual(c["decisions"]["status"], "pass")
        c, _ = self._qa(words, require_decisions=True); self.assertEqual(c["decisions"]["status"], "fail")        # nothing to prove decisions with
        self.assertNotIn("decisions", self._qa(words, deviations=dev(2))[0])                                        # opt-in

    def test_require_decisions_end_to_end_with_the_normaliser_output(self):
        with tempfile.TemporaryDirectory() as t, mock.patch("sys.stdout", new=io.StringIO()):
            src, dev, dec = (Path(t) / n for n in ("src.json", "dev.json", "dec.json"))
            args = [str(FIX / "raw_ar_en.json"), str(src), "--script", str(FIX / "script_ar_en.txt"), "--deviations-out", str(dev)]
            self.assertEqual(nw.main(args), 0)
            qa = [str(src), "--stage", "source", "--deviations", str(dev), "--require-decisions"]
            self.assertEqual(asr_qa.main(qa), 1)                         # the default spoken is not a decision
            dec.write_text(json.dumps({json.loads(dev.read_text(encoding="utf-8"))["deviations"][0]["id"]: "spoken"}))
            self.assertEqual(nw.main(args + ["--decisions", str(dec)]), 0)
            self.assertEqual(asr_qa.main(qa), 0)

    def test_loop_detection_compares_folded_forms_and_finds_phrase_loops(self):
        mk = lambda toks: [{"word": w, "start": i * 0.4, "end": i * 0.4 + 0.3, "prob": 0.9} for i, w in enumerate(toks)]   # noqa: E731
        c, _ = self._qa(mk(["شكراً", "شكرا،", "شكرًا", "شكرا.", "شكراً!"]))
        self.assertEqual(c["repeat_loop"]["status"], "fail")                                 # five spellings of the same word
        c, _ = self._qa(mk(["Thanks", "thanks,", "THANKS", "thanks.", "x"])); self.assertEqual(c["repeat_loop"]["status"], "fail")
        c, _ = self._qa(mk(["شكرا"] * 3 + ["تمام"])); self.assertEqual(c["repeat_loop"]["status"], "pass")      # exactly the limit is fine
        c, _ = self._qa(mk(["شكرا", "لكم", "شكرا", "لكم", "شكرا", "لكم", "شكرا", "لكم", "نهاية"]))
        self.assertEqual(c["repeat_loop"]["status"], "fail"); self.assertIn("x4", c["repeat_loop"]["at"][0][0])
        c, _ = self._qa(mk(["شكرا", "لكم"] * 3 + ["نهاية"])); self.assertEqual(c["repeat_loop"]["status"], "pass")  # three repeats = limit
        c, _ = self._qa(mk(["a", "b", "c"] * 4)); self.assertEqual(c["repeat_loop"]["status"], "fail")           # 3-word phrase
        c, _ = self._qa(mk(["، ", "،", "؟", "،"] + ["كلمة"])); self.assertEqual(c["repeat_loop"]["status"], "pass")  # punctuation-only tokens are ignored
        self.assertEqual(asr_qa.repeat_loops(mk(["a", "b"] * 5), 3, 3, 4)[0][0], "a b x5")

    def test_thresholds_are_house_keys_and_marked_unmeasured(self):
        q = house_standards.get("asr.qa")
        for k in ("wer_warn", "wer_fail", "cer_warn", "cer_fail", "deviation_rate_warn", "deviation_rate_fail", "repeat_ngram_max", "repeat_ngram_n_max"):
            self.assertIn(k, q); self.assertIn(k, q["unmeasured"])
        self.assertLess(q["wer_warn"], q["wer_fail"]); self.assertLess(q["cer_warn"], q["cer_fail"]); self.assertLess(q["deviation_rate_warn"], q["deviation_rate_fail"])
        for k in q["unmeasured"]:
            self.assertIn(k, q, f"unmeasured lists unknown key {k}")
        self.assertIn("unmeasured", asr_qa.check({"words": [{"word": "أ", "start": 0, "end": 0.4}]})["thresholds"])

    def test_free_vram_floor_equals_the_formula_on_the_reference_card_and_alignment_says_spoken_wins(self):
        gpu = house_standards.get("asr.gpu")
        self.assertEqual(gpu["free_vram_mib_min"], 4147)
        self.assertEqual(gpu_gate.required_free_mib(6144), 4147)
        self.assertEqual(gpu["free_vram_mib_min"], 6144 - house_standards.vram_limits()["guard_mib"] + gpu["vram_mib_measured"])
        self.assertIn("floor", gpu["free_vram_note"])
        al = house_standards.get("asr.alignment")
        self.assertIn("SPOKEN words win", al); self.assertIn("captions.text_source", al); self.assertNotIn("always the script text", al)


class Verification(unittest.TestCase):
    """Fields required by the self-contained-setup dependency policy, the skill QA declaration, and no box paths in the docs."""

    def test_every_lock_entry_carries_the_verification_fields(self):
        lock = fam.load_lock()   # docs/setup/models.lock.json is the one source of truth (skill-local lock is a pointer)
        for name, m in lock.items():
            for f in ("verification", "verified_at", "verified_by", "verified_on", "evidence"):
                self.assertTrue(m.get(f), f"{name}.{f}")
            self.assertIn(m["verification"], ("verified", "unverified")); self.assertRegex(m["verified_at"], r"^\d{4}-\d\d-\d\d$")
            if m["verification"] == "verified":
                self.assertTrue((ROOT / m["evidence"].split("#")[0]).exists(), f"{name}: evidence path {m['evidence']} does not exist")
            else:
                self.assertTrue(m["evidence"] == "unverified" or m["evidence"].startswith("pinned-from-"), name)
        self.assertEqual(lock["whisper-small"]["verification"], "unverified")     # never measured, only smoke-tested
        self.assertEqual(lock["whisper-large-v3"]["verification"], "verified")

    def test_qa_yaml_names_real_scripts_and_house_keys_and_has_no_numbers(self):
        text = (SK / "qa.yaml").read_text(encoding="utf-8")
        self.assertIn("schema: video-producer/skill-qa/v1", text); self.assertIn("skill: transcription", text)
        for key in re.findall(r"- key: ([\w.]+)", text):
            node = house_standards.load()
            for part in key.split("."):
                self.assertIn(part, node, key); node = node[part]
        for rel in re.findall(r"script: skill:transcription/(\S+)", text):
            self.assertTrue((SK / rel).is_file(), rel)
        for want in ("wer_cer_gate", "deviation_rate_gate", "loop_detection", "decisions_required", "pinned_model_verified", "models_on_disk_verified"):
            self.assertIn(f"id: transcription.{want}", text)
        self.assertEqual(re.findall(r"^\s+(?:threshold|min|max|value):", text, re.M), [])

    def test_no_box_paths_in_the_skill_docs(self):
        for p in SK.rglob("*.md"):
            self.assertNotIn("/workspace/", _read_skill_with_refs(p), str(p.relative_to(ROOT)))
        self.assertNotIn("/workspace/", (SK / "qa.yaml").read_text(encoding="utf-8"))


class KarimFixes(unittest.TestCase):
    """Review by Orchestrator of 82c3a09: NaN, decision typos, content ids, surviving mutants, watcher env typo, literals, spoken_vs_script."""
    QA = house_standards.get("asr.qa")

    @staticmethod
    def mk(toks, step=0.4, dur=0.3, prob=0.9):
        return [{"word": w, "start": i * step, "end": i * step + dur, "prob": prob} for i, w in enumerate(toks)]

    def qa(self, words, **kw):
        rep = asr_qa.check({"language": kw.pop("language", "ar"), "words": words}, **kw)
        return {c["id"]: c for c in rep["checks"]}, rep

    # --- 1: non-finite timestamps
    def test_nan_inf_and_non_number_times_fail_qa_and_are_not_written_by_the_normaliser(self):
        nan, inf = float("nan"), float("inf")
        for bad in ({"start": nan}, {"end": nan}, {"start": -inf}, {"end": inf}, {"start": "1.0"}, {"end": None}, {"prob": nan}):
            words = self.mk(["أهلا", "بيكم", "يا", "جماعة"]); words[1] = {**words[1], **bad}
            c, rep = self.qa(words)
            self.assertEqual((c["contract"]["status"], rep["status"]), ("fail", "fail"), bad)
            with self.assertRaises(ValueError):
                nw.normalise(words, None)
        words = self.mk(["أ", "ب"]); words[0]["start"] = nan
        with tempfile.TemporaryDirectory() as t, mock.patch("sys.stdout", new=io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()) as err:
            raw = Path(t) / "r.json"; raw.write_text(json.dumps({"words": words}))      # json.dumps writes the literal NaN, json.load reads it back
            self.assertEqual(asr_qa.main([str(raw)]), 1)
            self.assertEqual(ws.main(["check", str(raw)]), 1)
            self.assertEqual(nw.main([str(raw), str(Path(t) / "o.json")]), 2)
            self.assertFalse((Path(t) / "o.json").exists()); self.assertIn("non-finite", err.getvalue())
        self.assertEqual(ws.missing_fields(self.mk(["ok"])), [])
        self.assertEqual(ws.missing_fields([{"word": "x", "end": 1.0}]), [(0, "start")])         # missing time: an error, not a KeyError

    # --- 2: decisions are validated, ids are content based
    def test_decisions_with_unknown_values_ids_or_shape_exit_nonzero_and_write_nothing(self):
        fx = [str(FIX / "raw_ar_en.json")]
        with tempfile.TemporaryDirectory() as t, mock.patch("sys.stdout", new=io.StringIO()), mock.patch("sys.stderr", new=io.StringIO()) as err:
            real = nw.normalise(ws.load_words(FIX / "raw_ar_en.json"), (FIX / "script_ar_en.txt").read_text(encoding="utf-8").split())[1][0]["id"]
            for i, bad in enumerate(({real: "Script"}, {real: "SPOKEN"}, {real: "nonsense"}, {real: ""}, {real: None}, {"d000": "script"}, {real.split("-")[0]: "script"}, ["script"], "script")):
                out = Path(t) / f"o{i}.json"; dec = Path(t) / f"d{i}.json"; dec.write_text(json.dumps(bad))
                rc = nw.main([*fx, str(out), "--script", str(FIX / "script_ar_en.txt"), "--decisions", str(dec)])
                self.assertEqual(rc, 2, bad); self.assertFalse(out.exists(), bad)
            self.assertIn("allowed: script, spoken, drop", err.getvalue()); self.assertIn("match no deviation", err.getvalue())
            ok = Path(t) / "ok.json"; dec = Path(t) / "ok-d.json"; dec.write_text(json.dumps({real: "script"}))
            self.assertEqual(nw.main([*fx, str(ok), "--script", str(FIX / "script_ar_en.txt"), "--decisions", str(dec)]), 0)

    def test_deviation_ids_are_content_based_and_survive_removing_another_deviation(self):
        raw = [{"word": "يلا", "start": 0.0, "end": 0.3}, {"word": "بسرعة", "start": 0.3, "end": 0.8}, {"word": "دلوقتي", "start": 0.8, "end": 1.2},
               {"word": "خلاص", "start": 1.5, "end": 1.9}, {"word": "كده", "start": 2.0, "end": 2.4}]
        with_adlib = nw.normalise(raw, ["يلا", "دلوقتي", "طيب", "خلاص", "كده"])[1]
        without = nw.normalise(raw, ["يلا", "بسرعة", "دلوقتي", "طيب", "خلاص", "كده"])[1]          # the first deviation is gone
        self.assertEqual([d["kind"] for d in with_adlib], ["extra_spoken", "missing_spoken"]); self.assertEqual([d["kind"] for d in without], ["missing_spoken"])
        self.assertEqual(with_adlib[1]["id"], without[0]["id"])                                  # the remaining one is NOT renumbered
        self.assertNotEqual(with_adlib[0]["id"], with_adlib[1]["id"])
        d_old = {with_adlib[1]["id"]: "drop", with_adlib[0]["id"]: "drop"}
        words, devs = nw.normalise(raw, ["يلا", "دلوقتي", "طيب", "خلاص", "كده"], decisions=d_old)
        self.assertNotIn("بسرعة", [w["word"] for w in words]); self.assertTrue(all(d["decided"] for d in devs))
        with self.assertRaises(ValueError):                                                      # a decision saved for a deviation that changed text is stale, loudly
            nw.normalise(raw, ["يلا", "دلوقتي", "طيبب", "خلاص", "كده"], decisions=d_old)

    # --- 3: tests that kill the 7 surviving mutants (+ speech rate)
    def test_gpu_gate_cli_maps_decisions_to_exit_codes(self):
        for dec, code in (("run", 0), ("hold", 75), ("no_gpu", 3)):
            with mock.patch.object(gpu_gate, "decide", return_value={"decision": dec, "reason": "r", "source": "t"}), mock.patch("sys.stdout", new=io.StringIO()) as out:
                self.assertEqual(gpu_gate.main(["--json"]), code, dec); self.assertEqual(json.loads(out.getvalue())["decision"], dec)
                self.assertEqual(gpu_gate.exit_code({"decision": dec}), code)
        self.assertEqual((gpu_gate.EXIT_RUN, gpu_gate.EXIT_HOLD, gpu_gate.EXIT_NO_GPU), (0, 75, 3))
        self.assertEqual(gpu_gate.exit_code({"decision": "anything-else"}), 3)

    def test_asr_qa_cli_exit_codes_fail_1_pass_0_unreadable_2(self):
        with tempfile.TemporaryDirectory() as t, mock.patch("sys.stdout", new=io.StringIO()) as out, mock.patch("sys.stderr", new=io.StringIO()):
            def run(words):
                p = Path(t) / "w.json"; p.write_text(json.dumps({"language": "ar", "words": words}))
                return asr_qa.main([str(p)])
            self.assertEqual(run(self.mk(["أهلا", "بيكم", "يا", "جماعة"])), 0)
            self.assertEqual(run(self.mk(["شكرا"] * 6)), 1)                          # loop: fail
            self.assertEqual(run([]), 1)                                                 # empty: fail
            self.assertEqual(run(self.mk(["أ"] * 1, dur=2.5)), 0)                       # a warn does not fail the run
            self.assertEqual(asr_qa.main([str(Path(t) / "missing.json")]), 2)
            self.assertIn("ASR QA: fail", out.getvalue())

    def test_empty_input_never_passes(self):
        rep = asr_qa.check({"language": "ar", "words": []})
        self.assertEqual((rep["status"], rep["checks"][0]["id"], rep["checks"][0]["status"]), ("fail", "non_empty", "fail"))

    def test_smear_check_and_its_threshold(self):
        mx = self.QA["max_word_dur_s"]
        c, rep = self.qa([{"word": "طويلة", "start": 0.0, "end": mx + 0.2, "prob": 0.9}, *[{**w, "start": w["start"] + 5, "end": w["end"] + 5} for w in self.mk(["أ", "ب", "ج"])]])
        self.assertEqual(c["smear"]["status"], "warn"); self.assertEqual(c["smear"]["words"][0][0], "طويلة"); self.assertEqual(rep["status"], "warn")
        c, _ = self.qa([{"word": "تمام", "start": 0.0, "end": mx - 0.2, "prob": 0.9}]); self.assertEqual(c["smear"]["status"], "pass")
        c, _ = self.qa([{"word": "تمام", "start": 0.0, "end": mx, "prob": 0.9}]); self.assertEqual(c["smear"]["status"], "pass")    # exactly the limit is fine

    def test_short_word_check_and_threshold(self):
        mn = self.QA["min_word_dur_s"]
        c, _ = self.qa(self.mk(["أ", "ب"], dur=mn / 2)); self.assertEqual(c["collapsed"]["status"], "warn"); self.assertIn("shorter than", c["collapsed"]["detail"])
        c, _ = self.qa(self.mk(["أ", "ب"], dur=mn + 0.01)); self.assertEqual(c["collapsed"]["status"], "pass")
        c, _ = self.qa(self.mk(["أ", "ب"], dur=0.0)); self.assertEqual(c["collapsed"]["status"], "fail")
        c, _ = self.qa(self.mk(["أ", "ب"], dur=self.QA["zero_len_epsilon_s"] / 2)); self.assertEqual(c["collapsed"]["status"], "fail")

    def test_latin_share_threshold_for_a_clip_decoded_as_arabic(self):
        mix = lambda n_latin: ["hello"] * n_latin + ["أهلا"] * (10 - n_latin)    # noqa: E731
        c, rep = self.qa(self.mk(mix(9))); self.assertEqual((c["translation_suspect"]["status"], rep["status"]), ("fail", "fail"))   # 90 %: translated
        c, _ = self.qa(self.mk(mix(8))); self.assertEqual(c["translation_suspect"]["status"], "pass")                                   # exactly 80 %: fine
        c, _ = self.qa(self.mk(mix(5))); self.assertEqual(c["translation_suspect"]["status"], "pass")
        c, _ = self.qa(self.mk(mix(10)), language="en"); self.assertEqual(c["translation_suspect"]["status"], "pass")

    def test_arabic_letter_folding(self):
        for a, b in (("أحمد", "احمد"), ("إسلام", "اسلام"), ("آمن", "امن"), ("مدرسة", "مدرسه"), ("على", "علي"), ("كَتَبَ", "كتب"), ("Mario", "mario"), ("مرحبا،", "مرحبا")):
            self.assertEqual(nw.fold(a), nw.fold(b), (a, b))
        self.assertNotEqual(nw.fold("كتب"), nw.fold("كلب"))
        raw = [{"word": "احمد", "start": 0, "end": 1}, {"word": "مدرسه", "start": 1, "end": 2}]
        words, devs = nw.normalise(raw, ["أحمد", "مدرسة"])
        self.assertEqual((devs, [w["word"] for w in words]), ([], ["أحمد", "مدرسة"]))               # variants align, script spelling wins
        self.assertEqual(asr_qa.wer_cer(["أحمد"], ["احمد"])[:2], (0.0, 0.0))

    def test_speech_rate_warning_fires_both_ways(self):
        lo, hi = self.QA["speech_rate_words_per_s"]
        c, rep = self.qa(self.mk(["ك%d" % i for i in range(30)], step=0.1, dur=0.08)); self.assertEqual(c["speech_rate"]["status"], "warn"); self.assertIn("words/s", c["speech_rate"]["detail"])
        c, _ = self.qa([{"word": "أ", "start": 0.0, "end": 0.3}, {"word": "ب", "start": 9.0, "end": 9.3}]); self.assertEqual(c["speech_rate"]["status"], "warn")
        c, _ = self.qa(self.mk(["ك%d" % i for i in range(10)], step=0.4)); self.assertEqual(c["speech_rate"]["status"], "pass")
        self.assertLess(lo, 2.5); self.assertGreater(hi, 2.5)

    # --- 4: misspelt watcher variable
    def test_misspelt_vp_gpu_variable_is_a_loud_hold_never_a_run_or_cpu(self):
        free = lambda *a, **k: SimpleNamespace(returncode=0, stdout="5500, 6144, 50\n", stderr="")   # noqa: E731  a free, cool GPU: the built-in check WOULD say run
        self.assertEqual(gpu_gate.builtin_gate(free, cpu_temp=lambda: 50.0)["decision"], "run")
        for typo in ("VP_GPU_WATCH_CMDD", "VP_GPU_WATCH_CMD_", "VP_GPU_WACTH_CMD", "VP_GPU_ANYTHING"):
            with mock.patch("sys.stderr", new=io.StringIO()) as err:
                d = gpu_gate.decide(2743, env={typo: "x", "PATH": "/bin"}, run=free)
            self.assertEqual((d["decision"], d["source"], d["unknown_env"]), ("hold", "env_check", [typo]), typo)
            self.assertIn(typo, err.getvalue()); self.assertIn("not using the CPU", err.getvalue()); self.assertGreater(d["retry_after_s"], 0)
        with mock.patch("sys.stderr", new=io.StringIO()) as err:
            d = gpu_gate.decide(1, env={"VP_GPU_WATCH_CMDD": "x"}, run=free)
        self.assertIn("did you mean VP_GPU_WATCH_CMD?", err.getvalue())
        with mock.patch.object(gpu_gate, "cpu_temp_c", return_value=50.0):
            self.assertEqual(gpu_gate.decide(1, env={"HOME": "/x", "VP_OTHER": "1"}, run=free, repo=Path("/nonexistent"))["decision"], "run")   # unrelated variables are fine
        self.assertEqual(gpu_gate.unknown_env({"VP_GPU_WATCH_CMD": "x"}), [])

    def test_misspelt_variable_through_the_clis_gives_75_with_the_name_on_stderr(self):
        with mock.patch.dict(os.environ, {"VP_GPU_WATCH_CMDD": "x"}), mock.patch("sys.stderr", new=io.StringIO()) as err, mock.patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(gpu_gate.main([]), 75)
            with mock.patch.object(tr, "preflight", return_value=pre_ok()), mock.patch.object(tr, "run_asr") as run:
                self.assertEqual(tr.main(["a.wav", "o.json"]), 75); run.assert_not_called()
            self.assertIn("VP_GPU_WATCH_CMDD", err.getvalue()); self.assertIn("NOT moved to the CPU", err.getvalue())
        self.assertIn("VP_GPU_", (SK / "SKILL.md").read_text(encoding="utf-8")); self.assertIn("VP_GPU_", (SK / "references/gpu-gate-contract.md").read_text(encoding="utf-8"))

    def test_watcher_lookup_prefers_the_gate_py_contract_never_the_shell_helper(self):
        self.assertTrue(all(p.endswith("/gate.py") for p in gpu_gate.WATCHER_PATHS), gpu_gate.WATCHER_PATHS)
        self.assertEqual(gpu_gate.WATCHER_PATHS[-1], "skills/gpu-watch/scripts/gate.py")
        for rc in (0, 75, 3):       # the exit codes of the real gate.py (0 run, 75 hold, 3 no_gpu); 76 or anything else is a watcher_error hold
            dec = {0: "run", 75: "hold", 3: "no_gpu"}[rc]
            d = gpu_gate.ask_watcher(["w"], 1, lambda *a, **k: SimpleNamespace(returncode=rc, stdout=json.dumps({"decision": dec, "reason": "x"}), stderr=""))
            self.assertEqual(d["decision"], dec)
        d = gpu_gate.ask_watcher(["w"], 1, lambda *a, **k: SimpleNamespace(returncode=76, stdout=json.dumps({"decision": "hold", "reason": "x"}), stderr=""))
        self.assertEqual((d["decision"], d["reason"].startswith("watcher_error")), ("hold", True))

    # --- 5: audio end uses the max end; missing prob is a warning
    def test_audio_end_uses_the_latest_word_end_not_the_last_list_entry(self):
        import numpy as np
        import soundfile as sf
        sr = 16000
        y = (0.3 * np.sin(2 * np.pi * 220 * np.arange(sr * 2) / sr)).astype(np.float32)
        words = self.mk(["أ", "ب", "ج", "د"], step=0.4, dur=0.3); words[1]["end"] = 5.0; words[1]["start"] = 0.4      # out of order: an earlier word ends at 5 s in 2 s of audio
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "a.wav"; sf.write(p, y, sr)
            c, rep = self.qa(words, audio=str(p))
            self.assertEqual(c["within_audio"]["status"], "fail"); self.assertIn("+3.00", c["within_audio"]["detail"])
            c, _ = self.qa(self.mk(["أ", "ب", "ج", "د"]), audio=str(p)); self.assertEqual(c["within_audio"]["status"], "pass")

    def test_words_without_prob_are_a_warning_not_skipped(self):
        words = self.mk(["أ", "ب", "ج", "د"]); del words[2]["prob"]
        c, rep = self.qa(words)
        self.assertEqual(c["confidence"]["status"], "warn"); self.assertIn("1 word(s) have no probability", c["confidence"]["detail"]); self.assertEqual(c["confidence"]["no_prob"][0][0], "ج")
        self.assertIn("0/3", c["confidence"]["detail"])
        c, _ = self.qa(self.mk(["أ", "ب"])); self.assertEqual(c["confidence"]["status"], "pass")
        c, _ = self.qa([{k: v for k, v in w.items() if k != "prob"} for w in self.mk(["أ", "ب"])]); self.assertEqual(c["confidence"]["status"], "warn")     # none at all, raw stage

    # --- 6: literals are house keys
    def test_former_literals_come_from_the_house_file(self):
        for k in ("zero_len_epsilon_s", "overlap_tolerance_s", "start_order_tolerance_s"):
            self.assertIn(k, self.QA); self.assertIn(k, self.QA["unmeasured"])
        qa_src = (SK / "scripts/asr_qa.py").read_text(encoding="utf-8"); tr_src = (SK / "scripts/transcribe.py").read_text(encoding="utf-8")
        for lit in ("0.0005", "+ 0.01", "1e-6"):
            self.assertNotIn(lit, qa_src, lit)
        self.assertNotIn("beam=5", tr_src); self.assertNotIn("default=5", tr_src); self.assertNotIn("or 60", tr_src); self.assertNotIn("'retry_after_s', 60", tr_src)
        c, _ = self.qa(self.mk(["أ", "ب"], dur=0.0004)); self.assertEqual(c["collapsed"]["status"], "fail")
        with mock.patch.dict(self.QA, {"zero_len_epsilon_s": 0.0}):                              # the house value drives the check
            c, _ = self.qa(self.mk(["أ", "ب"], dur=0.0004), cfg=dict(self.QA)); self.assertEqual(c["collapsed"]["status"], "warn")
        tol = self.QA["overlap_tolerance_s"]
        two = lambda over: [{"word": "أ", "start": 0.0, "end": 0.5 + over, "prob": 0.9}, {"word": "ب", "start": 0.5, "end": 0.9, "prob": 0.9}]   # noqa: E731
        self.assertEqual(self.qa(two(tol / 2))[0]["monotonic"]["status"], "pass"); self.assertEqual(self.qa(two(tol * 3))[0]["monotonic"]["status"], "warn")

    def test_beam_and_retry_defaults_follow_the_house_file(self):
        import numpy as np
        beam = house_standards.get("asr.language_policy.decoding.beam_size")
        with tempfile.TemporaryDirectory() as t:
            wav = Path(t) / "v.wav"; wav.write_bytes(b"x")
            for given, want in ((None, beam), (3, 3)):
                made = {}
                def factory(*a, made=made):
                    made["m"] = FakeModel(*a); return made["m"]
                tr.run_asr(str(wav), RunAsr.PROF, "ar", "", beam=given, model_factory=factory, decode=lambda p: np.zeros(16000, dtype=np.float32), pre=pre_ok() | {"location": "x"})
                self.assertEqual(made["m"].kw["beam_size"], want)
        with mock.patch("sys.stderr", new=io.StringIO()) as err, mock.patch.object(gpu_gate, "decide", return_value={"decision": "hold", "reason": "busy", "source": "t"}), mock.patch.object(tr, "preflight", return_value=pre_ok()):
            self.assertEqual(tr.main(["a.wav", "o.json"]), 75)
        self.assertIn(f"retry in about {house_standards.get('asr.gate.default_retry_after_s')} s", err.getvalue())

    # --- 7: the pass output says the thresholds are interim
    def test_qa_output_and_report_say_which_thresholds_are_interim(self):
        tagged = [{**w, "lang": "ar"} for w in self.mk(["أهلا", "بيكم"])]
        rep = asr_qa.check({"language": "ar", "words": tagged}, stage="source")
        self.assertEqual(rep["status"], "pass"); self.assertEqual(rep["thresholds_interim"], self.QA["unmeasured"]); self.assertIn("unmeasured", rep["thresholds"])
        self.assertEqual(asr_qa.check({"words": []})["thresholds_interim"], self.QA["unmeasured"])
        with tempfile.TemporaryDirectory() as t, mock.patch("sys.stdout", new=io.StringIO()) as out:
            p = Path(t) / "w.json"; p.write_text(json.dumps({"language": "ar", "words": tagged}))
            self.assertEqual(asr_qa.main([str(p), "--stage", "source", "--report", str(Path(t) / "r.json")]), 0)
            self.assertEqual(json.loads((Path(t) / "r.json").read_text(encoding="utf-8"))["thresholds_interim"], self.QA["unmeasured"])
        self.assertIn("ASR QA: pass", out.getvalue()); self.assertIn("interim thresholds", out.getvalue()); self.assertIn("wer_warn", out.getvalue())

    # --- 8: spoken_vs_script input handling
    def test_spoken_vs_script_malformed_input_is_exit_2_not_1(self):
        import spoken_vs_script as svs
        good = [{"word": "hello", "start": 0.0, "end": 0.4}]
        cases = {"dict without words": {"text": "x"}, "text field": [{"text": "hello", "start": 0, "end": 1}], "missing times": [{"word": "a"}],
                 "string time": [{"word": "a", "start": "0", "end": 1}], "list of strings": ["hello"], "empty list": [], "nan": [{"word": "a", "start": float("nan"), "end": 1}],
                 "words not a list": {"words": "abc"}, "blank word": [{"word": " ", "start": 0, "end": 1}]}
        with tempfile.TemporaryDirectory() as t:
            sc = Path(t) / "s.txt"; sc.write_text("hello world", encoding="utf-8")
            for name, data in cases.items():
                p = Path(t) / "w.json"; p.write_text(json.dumps(data))
                with mock.patch("sys.stderr", new=io.StringIO()) as err, mock.patch("sys.stdout", new=io.StringIO()):
                    for extra in ([], ["--fail-on-diff"]):
                        self.assertEqual(svs.main([str(sc), str(p), *extra]), 2, name)
                self.assertIn("error: ", err.getvalue(), name); self.assertNotIn("Traceback", err.getvalue())
            bad = Path(t) / "bad.json"; bad.write_text("{not json")
            with mock.patch("sys.stderr", new=io.StringIO()), mock.patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(svs.main([str(sc), str(bad)]), 2)
                self.assertEqual(svs.main([str(Path(t) / "nope.txt"), str(bad)]), 2)
                p = Path(t) / "g.json"; p.write_text(json.dumps(good))
                self.assertEqual(svs.main([str(sc), str(p)]), 0)                          # differs (world missing) but not asked to fail
                self.assertEqual(svs.main([str(sc), str(p), "--fail-on-diff"]), 1)          # 1 stays "they differ"
                sc.write_text("hello", encoding="utf-8"); self.assertEqual(svs.main([str(sc), str(p), "--fail-on-diff"]), 0)
                sc.write_text("", encoding="utf-8"); self.assertEqual(svs.main([str(sc), str(p)]), 2)

    def test_spoken_vs_script_long_key_wins_like_words_schema(self):
        import spoken_vs_script as svs
        both = {"word": "long", "w": "short", "start": 1.0, "s": 9.0, "end": 2.0, "e": 9.5}
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "w.json"; p.write_text(json.dumps([both]))
            got = svs.load_words(p)[0]; canon = ws.load_words(p)[0]
        self.assertEqual((got["w"], got["s"], got["e"]), (canon["word"], canon["start"], canon["end"])); self.assertEqual(got["w"], "long")
        legacy = [{"w": "hello", "s": 0.5, "e": 0.9}]
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "l.json"; p.write_text(json.dumps(legacy)); self.assertEqual(svs.load_words(p)[0]["s"], 0.5)

    # --- 10: smoke test now has the real-clip mode
    def test_smoke_test_passes_the_override_and_has_a_real_clip_qa_assertion(self):
        src = (ROOT / "tests/test_transcription_smoke.py").read_text(encoding="utf-8")
        self.assertIn('"--allow-unpinned"', src); self.assertIn("VP_ASR_SMOKE_AUDIO", src); self.assertIn("assertEqual(q.returncode, 0", src); self.assertIn("assertGreater(len(env[\"words\"]), 0)", src)


class Docs(unittest.TestCase):
    def test_skill_files_and_cross_links(self):
        for rel in ("SKILL.md", "MANIFEST-ENTRY.md", "INSTALL.md", "references/audit-2026-12-12.md", "references/output-format.md", "references/gpu-gate-contract.md",
                    "references/code-switching-and-qa.md", "references/speech-clip-content-qa.md", "templates/glossary.example.json", "templates/prompt.example.txt"):
            self.assertTrue((SK / rel).is_file(), rel)
        fm = re.match(r"---\nname: ([\w-]+)\ndescription: (.+?)\n---", (SK / "SKILL.md").read_text(encoding="utf-8"), re.S)
        self.assertEqual(fm.group(1), "transcription"); self.assertTrue(fm.group(2).strip().startswith(">") or fm.group(2).startswith("Use when"))
        card = (ROOT / "cards/aspects/captions-ar-en.md").read_text(encoding="utf-8")
        self.assertIn("skills/transcription", card)
        self.assertIn("skills/transcription", (ROOT / "skills/word-captions-arabic-english/SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("skills/transcription", (ROOT / "references/house/router.md").read_text(encoding="utf-8"))

    def test_documented_commands_name_real_scripts(self):
        text = "".join(_read_skill_with_refs(p) for p in (SK / "SKILL.md", SK / "INSTALL.md"))
        for s in set(re.findall(r"scripts/([a-z_]+\.py)", text)) - {"gate.py"}:      # gate.py belongs to the GPU watcher, not to this skill
            self.assertTrue((SK / "scripts" / s).is_file() or (ROOT / "skills/word-captions-arabic-english/scripts" / s).is_file(), s)


if __name__ == "__main__":
    unittest.main()
