#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""Narration render recipe (shared/scripts/narration_render): chunk planning and validation, lexicon respelling and ASR aliases,
take picking, assembly, the dry-run of the driver, and the docs/skills that make the recipe discoverable. No model is loaded."""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
NR = REPO / "shared" / "scripts" / "narration_render"
sys.path.insert(0, str(NR))
import narr_common as nc  # noqa: E402
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

HAVE_AUDIO = importlib.util.find_spec("numpy") is not None and importlib.util.find_spec("soundfile") is not None

SCRIPT = """# Title
Speaker: Someone. Draft.

## Full script
Tell me if this sounds familiar. You give your agent a simple task. It says: "Done." [pause] Except it never ran them.

I never liked hooks, so let me be straight with you. The link is in the description.

## Alternative hooks
Not part of the full script.
"""


def run(*args: str, check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *args], capture_output=True, text=True, check=check)


class TestLexicon(unittest.TestCase):
    def test_seeded_rows_and_modes(self) -> None:
        rows = nc.load_lexicon()
        by = {r["term"]: r for r in rows}
        self.assertEqual(by["Grok"]["tts_spelling"], "Grock")
        self.assertEqual(by["Grok"]["apply"], "always")
        text = "Claude and Grok, and you don't need SHAFT."
        self.assertEqual(nc.apply_lexicon(text, rows, {"always"}), "Claude and Grock, and you don't need SHAFT.", "on_slip rows must not apply by default")
        self.assertEqual(nc.apply_lexicon(text, rows, {"always", "on_slip"}), "Claude and Grock, and you don't need Shaft.")
        self.assertEqual(nc.apply_lexicon("Groking", rows, {"always", "on_slip"}), "Groking", "whole words only")

    def test_aliases_and_numbers_fold(self) -> None:
        rows = nc.load_lexicon()
        ref = nc.norm_tokens("Claude Code and ChaosEngine ran rm -rf in ten minutes.", rows)
        hyp = nc.norm_tokens("Clawed Code and Chaos Engine ran RMRF in 10 minutes", rows)
        self.assertEqual(nc.edit_distance(ref, hyp), 0)
        ref2 = nc.norm_tokens("ChaosTerminal ChaosControl ChaosCut ChaosHub On-Prem", rows)
        hyp2 = nc.norm_tokens("Chaos Terminal Chaos Control Chaos Cut Chaos Hub on prem", rows)
        self.assertEqual(nc.edit_distance(ref2, hyp2), 0)
        hyp3 = nc.norm_tokens("Chaos Terminal Chaos Control Chaos Cut Chaos Hub onprem", rows)
        self.assertEqual(nc.edit_distance(ref2, hyp3), 0)
        self.assertEqual(nc.number_words(46), "forty six")

    def test_bad_apply_value_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "lex.tsv"
            p.write_text("term\ttts_spelling\tapply\tasr_aliases\tevidence\tnote\nX\tY\tsometimes\t\t\t\n", encoding="utf-8")
            with self.assertRaises(SystemExit):
                nc.load_lexicon(p)


class TestPlan(unittest.TestCase):
    def test_plan_section_cues_and_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s, out = Path(td) / "script.md", Path(td) / "jobs.json"
            s.write_text(SCRIPT.replace("The link is in the description.", "Open source."), encoding="utf-8")
            r = run(str(NR / "plan_chunks.py"), "--script", str(s), "--section", "Full script", "--set", "full", "--out", str(out), "--max-chars", "60")
            self.assertEqual(r.returncode, 0, r.stderr)
            jobs = json.loads(out.read_text(encoding="utf-8"))["full"]
            text = " ".join(j["text"] for j in jobs)
            self.assertNotIn("[pause]", text)
            self.assertNotIn("Not part of", text, "only the named section is spoken")
            self.assertTrue(all(len(j["text"]) <= 60 or ". " not in j["text"] for j in jobs))
            self.assertEqual(jobs[-1]["gap_after"], 0.0)
            self.assertEqual([j["id"] for j in jobs][:2], ["F00", "F01"])
            self.assertEqual(run(str(NR / "plan_chunks.py"), "--check-only", "--jobs", str(out), "--set", "full", "--script", str(s), "--section", "Full script").returncode, 0)
            # a hand edit that duplicates text (the F14 bug) must fail the check
            jobs[1]["text"] = jobs[1]["text"] + " " + jobs[1]["text"]
            out.write_text(json.dumps({"full": jobs}), encoding="utf-8")
            r = run(str(NR / "plan_chunks.py"), "--check-only", "--jobs", str(out), "--set", "full", "--script", str(s), "--section", "Full script")
            self.assertEqual(r.returncode, 3)
            self.assertIn("differs from the script", r.stderr)

    def test_unresolved_placeholder_and_digits_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            s, out = Path(td) / "s.md", Path(td) / "jobs.json"
            s.write_text("Get it here: [link].\n", encoding="utf-8")
            self.assertNotEqual(run(str(NR / "plan_chunks.py"), "--script", str(s), "--set", "x", "--out", str(out)).returncode, 0)
            s.write_text("It takes 10 minutes.\n", encoding="utf-8")
            r = run(str(NR / "plan_chunks.py"), "--script", str(s), "--set", "x", "--out", str(out))
            self.assertEqual(r.returncode, 3)
            self.assertIn("digits", r.stderr)


@unittest.skipUnless(HAVE_AUDIO, "numpy and soundfile are needed")
class TestPickAndAssemble(unittest.TestCase):
    def test_pick_flags_and_assemble(self) -> None:
        import numpy as np
        import soundfile as sf
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            (t / "takes").mkdir()
            (t / "asr").mkdir()
            jobs = {"full": [{"id": "F00", "text": "Hello there friend.", "gap_after": 0.5}, {"id": "F01", "text": "Second line here.", "gap_after": 0.0}]}
            (t / "jobs.json").write_text(json.dumps(jobs), encoding="utf-8")
            tone = (0.3 * np.sin(2 * np.pi * 220 * np.arange(24000) / 24000)).astype(np.float32)
            asr = {}
            for name, chunk, errors in (("F00_s9999.wav", "F00", 0), ("F01_s9999.wav", "F01", 3), ("F01_s1234.wav", "F01", 0)):
                if name != "F01_s1234.wav":
                    sf.write(t / "takes" / name, tone, 24000)
                asr[name] = {"chunk": chunk, "wer": round(errors / 3, 3), "errors": errors, "words": 3, "hyp": "x"}
            (t / "asr" / "round1.json").write_text(json.dumps(asr), encoding="utf-8")
            base = ["--jobs", str(t / "jobs.json"), "--set", "full", "--takes", str(t / "takes"), "--asr-dir", str(t / "asr"), "--out", str(t / "picks.json")]
            r = run(str(NR / "pick_takes.py"), *base)
            self.assertEqual(r.returncode, 4, r.stdout + r.stderr)
            self.assertEqual((t / "picks.flagged.txt").read_text(encoding="utf-8"), "F01")
            rep = json.loads((t / "picks.report.json").read_text(encoding="utf-8"))
            self.assertIn(1234, rep["chunks"]["F01"]["unused_seeds"])
            # the re-rendered take (seed 1234) arrives and is clean: now everything passes
            sf.write(t / "takes" / "F01_s1234.wav", tone, 24000)
            self.assertEqual(run(str(NR / "pick_takes.py"), *base).returncode, 0)
            picks = json.loads((t / "picks.json").read_text(encoding="utf-8"))
            self.assertTrue(picks["F01"].endswith("F01_s1234.wav"))
            r = run(str(NR / "assemble.py"), "--jobs", str(t / "jobs.json"), "--set", "full", "--picks", str(t / "picks.json"), "--out", str(t / "full.24k.wav"))
            self.assertEqual(r.returncode, 0, r.stderr)
            w, sr = sf.read(t / "full.24k.wav")
            self.assertEqual(sr, 24000)
            self.assertAlmostEqual(len(w) / sr, 2.5, places=2)


@unittest.skipUnless(HAVE_AUDIO and shutil.which("ffmpeg"), "numpy, soundfile and ffmpeg are needed")
class TestChainAudioMix(unittest.TestCase):
    def test_repo_chain_audio_mix_runs_and_outputs_48k(self) -> None:
        """Regression: the repo copy of chain_audio.mix shadowed the module sample-rate string with the int 24000 and crashed ffmpeg."""
        import numpy as np
        import soundfile as sf
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            w = (0.2 * np.sin(2 * np.pi * 200 * np.arange(48000) / 24000)).astype(np.float32)
            sf.write(t / "in24k.wav", w, 24000)
            env = {**os.environ, "ENDUB_HOUSE_STANDARDS": str(REPO / "shared/house-standards.json"), "PYTHONDONTWRITEBYTECODE": "1"}
            r = subprocess.run([sys.executable, str(REPO / "shared/scripts/english_dub_chain/chain_audio.py"), "mix", str(t / "in24k.wav"), str(t / "mix.wav")],
                               capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr[-400:])
            self.assertEqual(sf.info(str(t / "mix.wav")).samplerate, 48000)


class TestFinishFallback(unittest.TestCase):
    def test_long_file_true_peak_retry_is_automatic_and_recorded(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            chain = t / "chain"
            chain.mkdir()
            (chain / "chain_audio.py").write_text(
                "import shutil\n"
                "CALLS = []\n"
                "def mix(inp, out):\n    shutil.copy(inp, out)\n"
                "def level(inp, out, I, TP):\n    CALLS.append(TP)\n    shutil.copy(inp, out)\n"
                "    return (I, -1.4) if len(CALLS) == 1 else (I, TP + 0.2)\n", encoding="utf-8")
            (chain / "dfn.py").write_text("import shutil, sys\nshutil.copy(sys.argv[1], sys.argv[2])\n", encoding="utf-8")
            (t / "in.wav").write_bytes(b"RIFF")
            env = {**os.environ, "ENDUB_HOUSE_STANDARDS": str(REPO / "shared/house-standards.json")}
            r = subprocess.run([sys.executable, str(NR / "finish_chain.py"), "--in", str(t / "in.wav"), "--out", str(t / "final.wav"), "--work", str(t / "w"),
                                "--chain-dir", str(chain), "--dfn-python", sys.executable], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            rep = json.loads((t / "final.report.json").read_text(encoding="utf-8"))
            self.assertEqual(len(rep["attempts"]), 2)
            self.assertFalse(rep["attempts"][0]["gate_pass"])
            self.assertTrue(rep["attempts"][1]["gate_pass"])
            self.assertAlmostEqual(rep["attempts"][0]["limiter_target_dbtp"] - rep["attempts"][1]["limiter_target_dbtp"], 0.8, places=2)
            self.assertEqual(rep["fallback"], "true-peak limiter target tightened")


class TestDriverAndDocs(unittest.TestCase):
    def test_dry_run_loads_no_model(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            (t / "script.md").write_text(SCRIPT.replace("The link is in the description.", "Open source."), encoding="utf-8")
            (t / "ref.wav").write_bytes(b"RIFF")
            r = subprocess.run(["bash", str(NR / "run_narration.sh"), "--script", str(t / "script.md"), "--section", "Full script", "--ref", str(t / "ref.wav"),
                                "--workdir", str(t / "w"), "--dry-run"], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout.strip().splitlines()[-1])
            self.assertTrue(plan["dry_run"])
            self.assertGreaterEqual(plan["chunks"], 2)
            self.assertEqual(plan["seeds"], "9999 1234 2024 3141 4096 7777")
            self.assertEqual(list((t / "w" / "takes").glob("*.wav")), [])
            r = subprocess.run(["bash", str(NR / "run_narration.sh"), "--script", str(t / "script.md")], capture_output=True, text=True)
            self.assertEqual(r.returncode, 2, "--ref and --workdir are required")

    def test_shell_scripts_parse_and_no_private_paths(self) -> None:
        for sh in NR.glob("*.sh"):
            self.assertEqual(subprocess.run(["bash", "-n", str(sh)]).returncode, 0, sh.name)
        home = "/" + "home/"
        for p in NR.iterdir():
            if p.is_file():
                self.assertNotIn(home, p.read_text(encoding="utf-8"), p.name)

    def test_skills_are_routed_and_documented(self) -> None:
        router = (REPO / "references/house/router.md").read_text(encoding="utf-8")
        for skill in ("owner-speaking-style", "owner-voice-narration"):
            skill_md = overlay_path(f"skills/{skill}/SKILL.md")  # moved to the private overlay; skips when absent
            self.assertIn(f"skills/{skill}", router)
            md = skill_md.read_text(encoding="utf-8")
            self.assertTrue(md.startswith(f"---\nname: {skill}\ndescription: Use when"), skill)
            self.assertTrue(overlay_path(f"skills/{skill}/qa.yaml").is_file(), skill)
        narr = (overlay_path("skills/owner-voice-narration/SKILL.md")).read_text(encoding="utf-8")
        for needle in ("run_narration.sh", "pronunciation-lexicon.tsv", "NARR_ASR_MODEL", "voice-asset-backup", "owner-speaking-style"):
            self.assertIn(needle, narr)
        readme = (NR / "README.md").read_text(encoding="utf-8")
        for needle in ("venv-nano", "venv-dfn3", "llama-coder", "workstation_gpu_job.sh", "ffmpeg", "never commit", "ref/c09.wav"):
            self.assertIn(needle, readme)
        self.assertIn("long file", (REPO / "cards/aspects/loudness-mastering.md").read_text(encoding="utf-8").lower())
        self.assertIn("narration_render", (REPO / "skills/tts-voice-clone-ab-tuning/SKILL.md").read_text(encoding="utf-8"))
        self.assertIn("load16", (REPO / "skills/subtitle-asr-draft/SKILL.md").read_text(encoding="utf-8") + (NR / "narr_common.py").read_text(encoding="utf-8"))


class ReviewFixes(unittest.TestCase):
    """Tests added for the Shorts Director review of PR #47."""

    def test_plan_keeps_spoken_draft_paragraphs_and_subsections(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            text = ("# Title\nSpeaker: the owner. Draft by Course Producer.\n\n## Full script\nOpening line here.\n\nDraft mode is a setting in the app.\n\n"
                    "### Details\nSpeaker volume is on the left.\n\n## Next section\nNot spoken.\n")
            s, out = t / "s.md", t / "jobs.json"
            s.write_text(text, encoding="utf-8")
            r = run(str(NR / "plan_chunks.py"), "--script", str(s), "--set", "full", "--out", str(out), "--section", "Full script")
            self.assertEqual(r.returncode, 0, r.stderr)
            spoken = " ".join(j["text"] for j in json.loads(out.read_text(encoding="utf-8"))["full"])
            self.assertIn("Draft mode is a setting", spoken)
            self.assertIn("Speaker volume is on the left", spoken, "a sub-heading does not end the section")
            self.assertNotIn("Not spoken", spoken)
            r = run(str(NR / "plan_chunks.py"), "--script", str(s), "--set", "full", "--out", str(out))
            self.assertEqual(r.returncode, 0, r.stderr)
            spoken = " ".join(j["text"] for j in json.loads(out.read_text(encoding="utf-8"))["full"])
            self.assertIn("Draft mode is a setting", spoken)
            self.assertNotIn("Draft by Course Producer", spoken, "only the header line before the first heading is dropped")
            self.assertIn("dropped the template header line", r.stderr)

    def test_render_chunks_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            (t / "jobs.json").write_text(json.dumps({"full": [{"id": "F00", "text": "Hello there.", "gap_after": 0.0},
                                                             {"id": "F01", "text": "Try Grok today.", "gap_after": 0.0}]}), encoding="utf-8")
            (t / "ref.wav").write_bytes(b"RIFF")
            r = run(str(NR / "render_chunks.py"), "--jobs", str(t / "jobs.json"), "--set", "full", "--outdir", str(t / "takes"),
                    "--ref", str(t / "ref.wav"), "--seeds", "9999,1234", "--respell-on-slip", "F01", "--dry-run")
            self.assertEqual(r.returncode, 0, r.stderr)
            plan = json.loads(r.stdout)
            self.assertTrue(plan["dry_run"])
            self.assertEqual([c["id"] for c in plan["chunks"]], ["F00", "F01"])
            self.assertFalse(plan["chunks"][0]["respelled"])

    def _stub_asr(self, t: Path, hyps: list) -> Path:
        stub = t / "stub"
        stub.mkdir()
        (stub / "faster_whisper.py").write_text(
            "class _S:\n    def __init__(self, t): self.text = t\n"
            "class WhisperModel:\n"
            f"    hyps = {json.dumps(hyps)}\n"
            "    n = 0\n"
            "    def __init__(self, *a, **k): pass\n"
            "    def transcribe(self, audio, **k):\n"
            "        h = WhisperModel.hyps[min(WhisperModel.n, len(WhisperModel.hyps) - 1)]\n"
            "        WhisperModel.n += 1\n"
            "        return [_S(h)], None\n", encoding="utf-8")
        return stub

    def test_asr_check_and_final_asr_with_stubbed_model(self) -> None:
        import numpy as np
        import soundfile as sf
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            stub = self._stub_asr(t, ["Hello there friend.", "Second line wrong."])
            (t / "takes").mkdir()
            tone = (0.2 * np.sin(2 * np.pi * 220 * np.arange(24000) / 24000)).astype(np.float32)
            for n in ("pre_fix_F00_s9999.wav", "pre_fix_F01_s9999.wav"):
                sf.write(t / "takes" / n, tone, 24000)
            sf.write(t / "final.wav", tone, 24000)
            (t / "jobs.json").write_text(json.dumps({"full": [{"id": "pre_fix_F00", "text": "Hello there friend.", "gap_after": 0.3},
                                                             {"id": "pre_fix_F01", "text": "Second line here.", "gap_after": 0.0}]}), encoding="utf-8")
            env = {**os.environ, "PYTHONPATH": str(stub)}
            r = subprocess.run([sys.executable, str(NR / "asr_check.py"), "--jobs", str(t / "jobs.json"), "--set", "full", "--takes", str(t / "takes"),
                                "--out", str(t / "asr" / "round1.json"), "--model", "stub"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            res = json.loads((t / "asr" / "round1.json").read_text(encoding="utf-8"))
            self.assertEqual(res["pre_fix_F00_s9999.wav"]["chunk"], "pre_fix_F00", "a prefix with underscores keeps its chunk id")
            self.assertEqual(res["pre_fix_F00_s9999.wav"]["errors"], 0)
            self.assertEqual(res["pre_fix_F01_s9999.wav"]["errors"], 1)
            r = subprocess.run([sys.executable, str(NR / "final_asr.py"), "--wav", str(t / "final.wav"), "--jobs", str(t / "jobs.json"),
                                "--set", "full", "--model", "stub"], capture_output=True, text=True, env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            rep = json.loads((t / "final.asr.json").read_text(encoding="utf-8"))
            self.assertTrue(rep["diffs"], "the stub hypothesis differs from the script, and the difference is reported")

    def _fake_env(self, t: Path, finish_rc: int) -> dict:
        b = t / "bin"
        b.mkdir()
        get = 'get() { local k=$1; shift; while [ $# -gt 0 ]; do [ "$1" = "$k" ] && { echo "$2"; return; }; shift; done; }\n'
        fake = b / "fake_py"
        fake.write_text(
            '#!/usr/bin/env bash\nname=$(basename "$1"); path="$1"; shift\n' + get +
            'case $name in\n'
            '  render_chunks.py) out=$(get --outdir "$@"); seed=$(get --seeds "$@"); jobs=$(get --jobs "$@"); setn=$(get --set "$@")\n'
            '    for id in $(python3 -c "import json,sys; print(\' \'.join(j[\'id\'] for j in json.load(open(sys.argv[1]))[sys.argv[2]]))" "$jobs" "$setn"); do\n'
            '      ffmpeg -nostdin -v error -f lavfi -i "sine=frequency=220:duration=0.5" -ar 24000 -ac 1 "$out/${id}_s${seed}.wav"; done;;\n'
            '  pick_takes.py) out=$(get --out "${@}"); takes=$(get --takes "${@}"); jobs=$(get --jobs "${@}"); setn=$(get --set "${@}")\n'
            '    python3 -c "import json,sys,pathlib; jobs=json.load(open(sys.argv[1]))[sys.argv[2]]; t=pathlib.Path(sys.argv[3]); json.dump({j[\'id\']: str(sorted(t.glob(j[\'id\']+\'_s*.wav\'))[0]) for j in jobs}, open(sys.argv[4],\'w\'))" "$jobs" "$setn" "$takes" "$out";;\n'
            '  assemble.py) out=$(get --out "${@}"); mkdir -p "$(dirname "$out")"; ffmpeg -nostdin -v error -y -f lavfi -i "sine=frequency=220:duration=1" -ar 24000 -ac 1 "$out";;\n'
            '  finish_chain.py) echo finish >> "$FAKE_LOG"; out=$(get --out "$@"); echo ok > "$out"; echo \'{}\' > "${out%.wav}.report.json"; exit "${FAKE_FINISH_RC:-0}";;\n'
            '  *) exec python3 "$path" "$@";;\n'
            'esac\n', encoding="utf-8")
        fake.chmod(0o755)
        asr = b / "fake_asr"
        asr.write_text(
            '#!/usr/bin/env bash\nname=$(basename "$1"); shift\n' + get +
            'case $name in\n'
            '  asr_check.py) out=$(get --out "$@"); takes=$(get --takes "$@"); mkdir -p "$(dirname "$out")"\n'
            '    python3 -c "import json,sys,pathlib; t=pathlib.Path(sys.argv[1]); json.dump({p.name: {\'chunk\': p.stem.rsplit(\'_s\',1)[0], \'wer\': 0, \'errors\': 0, \'words\': 3, \'hyp\': \'x\'} for p in t.glob(\'*.wav\')}, open(sys.argv[2],\'w\'))" "$takes" "$out";;\n'
            '  final_asr.py) echo final-asr >> "$FAKE_LOG"; wav=$(get --wav "$@"); echo \'{}\' > "${wav%.wav}.asr.json";;\n'
            'esac\n', encoding="utf-8")
        asr.chmod(0o755)
        repo = t / "repo"
        (repo / "shared" / "scripts").mkdir(parents=True)
        helper = repo / "shared" / "scripts" / "workstation_gpu_job.sh"
        helper.write_text('#!/usr/bin/env bash\necho "$1" >> "$FAKE_LOG"\n'
                          'if [ "$1" = run ]; then shift; while [ "$1" != -- ]; do shift; done; shift; exec "$@"; fi\n', encoding="utf-8")
        helper.chmod(0o755)
        (t / "script.md").write_text("Hello there friend.\n\nSecond line here.\n", encoding="utf-8")
        (t / "ref.wav").write_bytes(b"RIFF")
        return {**os.environ, "ENDUB_SESSION": "on", "ENDUB_REPO": str(repo), "ENDUB_NANO_PYTHON": str(fake), "ENDUB_DFN_PYTHON": str(fake),
                "NARR_ASR_PYTHON": str(asr), "NARR_ASR_MODEL": "stub", "FAKE_LOG": str(t / "calls.log"), "FAKE_FINISH_RC": str(finish_rc)}

    def _drive(self, t: Path, env: dict, *extra: str):
        return subprocess.run(["bash", str(NR / "run_narration.sh"), "--script", str(t / "script.md"), "--ref", str(t / "ref.wav"),
                               "--workdir", str(t / "w"), "--mp3", *extra], capture_output=True, text=True, env=env)

    def _calls(self, t: Path) -> list:
        return (t / "calls.log").read_text().split()

    def test_driver_success_closes_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            r = self._drive(t, self._fake_env(t, 0))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("NARRATION_DONE", r.stdout)
            self.assertIn("final-asr", self._calls(t))
            self.assertEqual(self._calls(t).count("session-open"), 1)
            self.assertEqual(self._calls(t).count("session-close"), 1)

    def test_driver_level_gate_failure_stops_before_final_asr(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            r = self._drive(t, self._fake_env(t, 3))
            self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
            self.assertIn("GATE FAILED, not deliverable", r.stderr)
            self.assertNotIn("NARRATION_DONE", r.stdout)
            self.assertNotIn("final-asr", self._calls(t))
            self.assertEqual(self._calls(t).count("session-close"), 1, "the session is closed on the gate-failure path")

    def test_driver_stage_failure_closes_session(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            r = self._drive(t, self._fake_env(t, 9))
            self.assertEqual(r.returncode, 9, r.stdout + r.stderr)
            self.assertNotIn("NARRATION_DONE", r.stdout)
            self.assertEqual(self._calls(t).count("session-close"), 1)

    def test_driver_refuses_stale_workdir_and_fresh_sets_it_aside(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            env = self._fake_env(t, 0)
            self.assertEqual(self._drive(t, env).returncode, 0)
            (t / "script.md").write_text("Hello there friend.\n\nA different second line.\n", encoding="utf-8")
            r = self._drive(t, env)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("REFUSED", r.stderr)
            r = self._drive(t, env, "--fresh")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue(list((t / "w").glob("stale-*/takes/*.wav")), "old takes are moved aside, not deleted")

    def test_driver_requires_asr_python(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            env = self._fake_env(t, 0)
            env.pop("NARR_ASR_PYTHON")
            r = self._drive(t, env)
            self.assertEqual(r.returncode, 2)
            self.assertIn("set NARR_ASR_PYTHON", r.stderr)

    def _guard_bin(self, t: Path, cpu: int, gpu: int) -> Path:
        b = t / "gbin"
        b.mkdir()
        (b / "sensors").write_text(f"#!/bin/sh\necho 'Tctl:         +{cpu}.0C'\n")
        (b / "nvidia-smi").write_text(f'#!/bin/sh\ncase "$*" in *temperature*) echo {gpu};; *) echo 100;; esac\n')
        for f in b.iterdir():
            f.chmod(0o755)
        return b

    def _guard(self, t: Path, cpu: int, gpu: int, *cmd: str, ok: bool = True):
        b = self._guard_bin(t, cpu, gpu)
        env = {**os.environ, "PATH": f"{b}:{os.environ['PATH']}", "GUARD_LOGDIR": str(t / "logs"), "GUARD_INTERVAL": "0.2", "GUARD_SUSTAIN_S": "1"}
        if ok:
            env["GUARD_OWNER_OK"] = "1"
        else:
            env.pop("GUARD_OWNER_OK", None)
        return subprocess.run(["bash", str(NR / "guarded_run.sh"), "g", "--", *cmd], capture_output=True, text=True, env=env, timeout=30)

    def test_guarded_run_needs_owner_ok_and_stops_on_hot_cpu(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            r = self._guard(t, 95, 40, "sleep", "1", ok=False)
        with tempfile.TemporaryDirectory() as td:
            t = Path(td)
            self.assertEqual(r.returncode, 2, "no GUARD_OWNER_OK: refuse")
            r = self._guard(t, 95, 40, "sleep", "20")
            self.assertEqual(r.returncode, 97, r.stdout + r.stderr)
            self.assertIn("SAFETY STOP", r.stdout + r.stderr)

    def test_guarded_run_watches_gpu_temperature(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            r = self._guard(Path(td), 60, 88, "sleep", "20")
            self.assertEqual(r.returncode, 97, r.stdout + r.stderr)

    def test_guarded_run_passes_a_cool_command_through(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            r = self._guard(Path(td), 60, 50, "bash", "-c", "exit 7")
            self.assertEqual(r.returncode, 7, r.stdout + r.stderr)

    def test_no_private_paths_in_recipe(self) -> None:
        for p in list(NR.iterdir()) + list((REPO / "skills" / "owner-voice-narration").rglob("*")):
            if p.is_file():
                self.assertNotIn("/" + "home/", p.read_text(encoding="utf-8"), p.name)

    def test_smoke_banner_present(self) -> None:
        for p in (NR / "README.md", overlay_path("skills/owner-voice-narration/SKILL.md")):
            self.assertIn("Smoke-verified on the GPU workstation 2026-12-14 (levels and pipeline); multi-seed and long-file runs not yet exercised", p.read_text(encoding="utf-8"), p.name)
        self.assertIn("status: pending", (overlay_path("skills/owner-voice-narration/qa.yaml")).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
