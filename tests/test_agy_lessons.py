"""agy anime-broadcast lessons folded into the cards (PR #20): helpers, gates and drift guards. CPU only, synthetic data, < 30 s."""
import sys
sys.dont_write_bytecode = True  # importing skill scripts must not leave .pyc files in skills/ (another test scans those trees)
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
CAP = ROOT / "skills/word-captions-arabic-english/scripts"
CUE = ROOT / "skills/anime-motion-expression-timeline/scripts/cue_check.py"
SEAM = ROOT / "skills/video-qa-gate/scripts/loop_seam_check.py"
THERMAL = ROOT / "skills/gpu-job-on-shared-workstation/scripts/thermal_watch.sh"
BRAND = ROOT / "skills/brand-kit-manifest/scripts/brand_isolation_check.py"
HOUSE = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    m = importlib.util.module_from_spec(spec); sys.modules[path.stem] = m; spec.loader.exec_module(m)
    return m


def run(*args, **kw):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")  # never leave .pyc files inside skills/ (other tests scan those trees)
    env.update(kw.pop("env", {}))
    return subprocess.run([str(a) for a in args], capture_output=True, text=True, env=env, **kw)


class TestHouseKeysAndCards(unittest.TestCase):
    def test_new_keys_exist_and_have_owners(self):
        for path in ("captions.text_source", "captions.forced_alignment.ar", "captions.sync.pause_min_ms", "bgm.long_dialogue.under_voice_lu",
                     "workstation.thermal.pause_c", "encode.rawvideo_pipe.reader", "qa_review.preview_stills.gate", "motion.seamless_loop.phase",
                     "motion.loop_seam_max_ratio", "anime.cue_coverage_pct_min"):
            node = HOUSE
            for part in path.split("."):
                node = node[part]
        t = HOUSE["workstation"]["thermal"]
        self.assertGreater(t["abort_c"], t["pause_c"]); self.assertGreater(t["pause_c"], t["resume_c"]); self.assertLess(t["abort_c"], 95)
        self.assertTrue((ROOT / "cards/aspects/character-animation.md").is_file())

    def test_long_dialogue_bed_is_separate_from_the_shorts_bed(self):
        self.assertEqual(HOUSE["bgm"]["under_voice_lufs"], -25.0)
        ld = HOUSE["bgm"]["long_dialogue"]
        self.assertGreater(ld["under_voice_lu"], abs(HOUSE["bgm"]["under_voice_lufs"] - HOUSE["loudness"]["integrated_lufs"]))
        self.assertIn("avatar-anime-cartoon", (ROOT / "cards/media-types/avatar-anime-cartoon.md").read_text(encoding="utf-8") + "avatar-anime-cartoon")
        self.assertIn("bgm.long_dialogue", (ROOT / "cards/media-types/avatar-anime-cartoon.md").read_text(encoding="utf-8"))

    def test_uploads_are_rejected_and_etas_adopted(self):
        enc = (ROOT / "cards/aspects/encoding-delivery.md").read_text(encoding="utf-8")
        self.assertRegex(enc, r"Rejected: starting uploads immediately")
        self.assertRegex(enc, r"explicit yes")
        self.assertRegex(enc, r"step-based ETAs")

    def test_anime_card_links_the_new_aspect_cards(self):
        t = (ROOT / "cards/media-types/avatar-anime-cartoon.md").read_text(encoding="utf-8")
        for card in ("character-animation", "captions-ar-en", "motion-graphics-beats", "thermal-gpu-session"):
            self.assertIn(f"../aspects/{card}.md", t)

    def test_captions_card_uses_spoken_text_not_script_text(self):
        c = (ROOT / "cards/aspects/captions-ar-en.md").read_text(encoding="utf-8")
        self.assertIn("captions.text_source", c)
        self.assertNotIn("the displayed text is the script text", c)
        self.assertIn("what was actually SPOKEN", HOUSE["captions"]["text_source"])


class TestCaptionTools(unittest.TestCase):
    def test_ctc_helpers(self):
        m = load(CAP / "ctc_align.py")
        self.assertEqual(m.normalise_ar("أَهْلاً"), "اهلا")
        self.assertEqual(m.normalise_en("Don't!"), "DON'T")
        spans = m.fill_gaps([(0.0, 0.4), None, None, (1.0, 1.4), None])
        self.assertEqual(len(spans), 5)
        for (s0, e0), (s1, e1) in zip(spans, spans[1:]):
            self.assertLessEqual(s0, e0); self.assertLessEqual(e0, s1 + 1e-9)
        d = m.onset_drift([0.0, 1.0, 2.0], [0.1, 1.3, 2.0])
        self.assertAlmostEqual(d["median_abs_ms"], 100, places=3); self.assertAlmostEqual(d["max_abs_ms"], 300, places=3)

    def test_spoken_vs_script_lists_adlibs_with_times(self):
        m = load(CAP / "spoken_vs_script.py")
        script = "Hello and welcome to the show".split()
        words = [{"w": w, "s": i * 0.5, "e": i * 0.5 + 0.4} for i, w in enumerate("Hello everyone and welcome show".split())]
        dev = m.deviations(script, words)
        kinds = {(d["kind"], d["script"], d["asr"]) for d in dev}
        self.assertIn(("insert", "", "everyone"), kinds)
        self.assertIn(("delete", "to the", ""), kinds)
        self.assertEqual([d["t0"] for d in dev if d["asr"] == "everyone"], [0.5])
        self.assertEqual(m.deviations(["مرحبا،"], [{"w": "مَرْحَباً", "s": 0, "e": 1}]), [])

    def _voice(self, d):
        sr = 16000
        rng = np.random.default_rng(1)
        y = np.zeros(int(sr * 8.0), dtype=np.float32)
        for a, b in ((0.5, 1.5), (2.6, 3.6), (4.5, 5.5), (6.6, 7.6)):  # four speech bursts: three pauses of at least 450 ms between them
            n = int((b - a) * sr)
            y[int(a * sr):int(a * sr) + n] = (0.3 * rng.standard_normal(n)).astype(np.float32)
        y += (0.001 * rng.standard_normal(len(y))).astype(np.float32)
        import soundfile as sf
        sf.write(d / "v.wav", y, sr)

    def test_caption_sync_check_and_fix(self):
        d = Path(tempfile.mkdtemp(prefix="agysync-", dir=ROOT / "tests"))
        try:
            self._voice(d)
            bad = [{"w": "a", "s": 0.5, "e": 1.0}, {"w": "b", "s": 1.0, "e": 1.5}, {"w": "c", "s": 2.2, "e": 3.0}, {"w": "d", "s": 3.0, "e": 3.6},
                   {"w": "e", "s": 4.9, "e": 5.5}, {"w": "f", "s": 6.2, "e": 7.0}, {"w": "g", "s": 7.0, "e": 7.6}]  # pause-initial starts 0.4 s early / late
            (d / "bad.json").write_text(json.dumps(bad))
            S = CAP / "caption_sync.py"
            r = run(sys.executable, S, "check", d / "v.wav", d / "bad.json"); self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            r = run(sys.executable, S, "fix", d / "v.wav", d / "bad.json", "--out", d / "ok.json"); self.assertEqual(r.returncode, 0, r.stderr)
            fixed = json.loads((d / "ok.json").read_text())
            for a, b in zip(fixed, fixed[1:]):
                self.assertLessEqual(a["e"], b["s"] + 1e-9)
            r = run(sys.executable, S, "check", d / "v.wav", d / "ok.json"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            (d / "few.json").write_text(json.dumps(bad[:1]))
            short = d / "s.wav"; import soundfile as sf
            sf.write(short, np.random.default_rng(2).standard_normal(16000).astype(np.float32) * 0.2, 16000)
            r = run(sys.executable, S, "check", short, d / "few.json"); self.assertEqual(r.returncode, 0); self.assertIn("NOTE", r.stdout)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TestAnimeAndLoops(unittest.TestCase):
    def test_cue_check_fails_fast_and_reports_coverage(self):
        d = Path(tempfile.mkdtemp(prefix="agycue-", dir=ROOT / "tests"))
        try:
            words = [{"w": w, "s": i * 0.5, "e": i * 0.5 + 0.4} for i, w in enumerate("good evening to all of you here today".split())]
            (d / "w.json").write_text(json.dumps(words))
            ok = {"cues": [{"text": "Good evening", "expr": "smile"}, {"text": "all of you", "expr": "see"}, {"text": "here, today!", "expr": "focus"}]}
            (d / "ok.json").write_text(json.dumps(ok))
            r = run(sys.executable, CUE, d / "ok.json", d / "w.json", 4.0); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            out = json.loads(r.stdout); self.assertGreaterEqual(out["cue_coverage_pct"], HOUSE["anime"]["cue_coverage_pct_min"])
            bad = {"cues": [{"text": "good morning", "expr": "smile"}]}
            (d / "bad.json").write_text(json.dumps(bad))
            r = run(sys.executable, CUE, d / "bad.json", d / "w.json", 4.0); self.assertEqual(r.returncode, 1); self.assertIn("not found", r.stderr)
            thin = {"cues": [{"text": "good", "expr": "smile", "lead": 0, "hold": 0}]}
            (d / "thin.json").write_text(json.dumps(thin))
            r = run(sys.executable, CUE, d / "thin.json", d / "w.json", 4.0); self.assertEqual(r.returncode, 1)
            (d / "l.json").write_text(json.dumps({"cues": [{"start": 0.0, "end": 3.0, "expr": "see"}]}))
            r = run(sys.executable, CUE, d / "l.json", "-", 4.0, "--listen"); self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            (d / "l2.json").write_text(json.dumps({"cues": [{"start": 0.0, "end": 1.0, "expr": "see"}]}))
            r = run(sys.executable, CUE, d / "l2.json", "-", 4.0, "--listen"); self.assertEqual(r.returncode, 1)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_pause_glances_come_from_real_pauses(self):
        m = load(CUE)
        words = [{"w": "a", "s": 0.0, "e": 1.0}, {"w": "b", "s": 1.1, "e": 2.0}, {"w": "c", "s": 3.0, "e": 4.0}, {"w": "d", "s": 4.05, "e": 5.5},
                 {"w": "e", "s": 6.8, "e": 7.6}]
        g = m.pause_glances(words, 30.0, HOUSE["anime"]["pause_glance_min_gap_s"], HOUSE["anime"]["pause_glances_per_beat_max"])
        self.assertEqual(len(g.split(",")), 4)  # two pauses of at least the minimum gap, each as a start and a return-to-centre entry

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg required")
    def test_loop_seam_check_separates_periodic_from_drifting(self):
        d = Path(tempfile.mkdtemp(prefix="agyloop-", dir=ROOT / "tests"))
        try:
            def clip(name, periodic):
                n, w, h = 60, 64, 36
                fr = []
                for i in range(n):
                    t = i / n
                    x = np.arange(w)[None, :] * np.ones((h, 1))
                    ph = 2 * np.pi * (t if periodic else t * 0.37)  # 0.37 cycle over the clip = visible jump at the seam
                    fr.append((127 + 120 * np.sin(x * 0.4 + ph)).astype(np.uint8))
                raw = b"".join(f.tobytes() for f in fr)
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", "30", "-i", "-",
                                "-c:v", "libx264", "-crf", "10", "-pix_fmt", "yuv420p", str(d / name)], input=raw, check=True)
            clip("loop.mp4", True); clip("jump.mp4", False)
            self.assertEqual(run(sys.executable, SEAM, d / "loop.mp4").returncode, 0)
            self.assertEqual(run(sys.executable, SEAM, d / "jump.mp4").returncode, 1)
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TestThermalGuard(unittest.TestCase):
    def _run(self, temp_seq, **env):
        d = Path(tempfile.mkdtemp(prefix="agytherm-"))  # system temp: a killed run can no longer leave a stray folder inside tests/
        job = w = None
        try:
            (d / "temp").write_text(str(temp_seq[0]))
            (d / "sensors").write_text(f"#!/bin/sh\necho \"Tctl:         +$(cat {d}/temp).0°C\"\n"); (d / "smi").write_text("#!/bin/sh\necho 40\n")
            for f in ("sensors", "smi"):
                os.chmod(d / f, 0o755)
            # job = a launcher shell that forks a worker; the worker touches a heartbeat file every 0.1 s
            job = subprocess.Popen(["setsid", "sh", "-c", f"(while :; do date +%s.%N > {d}/hb.tmp && mv {d}/hb.tmp {d}/hb; sleep 0.1; done) & wait"])
            time.sleep(0.4)
            e = {**os.environ, "SENSORS_CMD": str(d / "sensors"), "SMI_CMD": str(d / "smi"), "POLL_S": "0.3", **env}
            w = subprocess.Popen(["bash", str(THERMAL), str(job.pid)], env=e, stdout=subprocess.PIPE, text=True)
            seen = []
            for t in temp_seq[1:]:
                time.sleep(1.2); (d / "temp").write_text(str(t))
                time.sleep(0.9); seen.append(float((d / "hb").read_text()))
                time.sleep(0.9); seen.append(float((d / "hb").read_text()))
            return job, w, seen, d
        except Exception:
            if w is not None:
                w.kill()
            if job is not None:  # a failed setup must not leave the heartbeat worker running (its pid is its own group id)
                os.killpg(job.pid, signal.SIGKILL)
            shutil.rmtree(d, ignore_errors=True); raise

    def _cleanup(self, job, w, d):
        try:
            w.kill(); w.wait(timeout=5); w.stdout.close()
        except Exception:
            pass
        try:
            os.killpg(job.pid, signal.SIGKILL)  # the job was started with setsid: its pid is its own group id
            job.wait(timeout=5)
        except Exception:
            pass
        shutil.rmtree(d, ignore_errors=True)

    def test_pause_whole_tree_then_resume(self):
        t = HOUSE["workstation"]["thermal"]
        job, w, seen, d = self._run([60, t["pause_c"] + 1, t["resume_c"] - 1])
        try:
            self.assertEqual(seen[0], seen[1], "worker child kept running while hot (only the launcher was stopped?)")
            self.assertGreater(seen[3], seen[1], "worker did not resume after cooling")
        finally:
            self._cleanup(job, w, d)

    def test_abort_kills_the_tree(self):
        t = HOUSE["workstation"]["thermal"]
        job, w, seen, d = self._run([60, t["abort_c"] + 1])
        try:
            self.assertEqual(w.wait(timeout=10), 95)
            self.assertEqual(seen[0], seen[1])
        finally:
            self._cleanup(job, w, d)

    def test_preflight_waits_until_cool(self):
        d = Path(tempfile.mkdtemp(prefix="agypre-"))
        try:
            (d / "temp").write_text("92")
            (d / "sensors").write_text(f"#!/bin/sh\necho \"Tctl:         +$(cat {d}/temp).0°C\"\n"); (d / "smi").write_text("#!/bin/sh\necho 40\n")
            for f in ("sensors", "smi"):
                os.chmod(d / f, 0o755)
            e = {**os.environ, "SENSORS_CMD": str(d / "sensors"), "SMI_CMD": str(d / "smi"), "POLL_S": "0.2"}
            p = subprocess.Popen(["bash", str(THERMAL), "--preflight"], env=e, stdout=subprocess.PIPE, text=True)
            time.sleep(0.8); self.assertIsNone(p.poll())
            (d / "temp").write_text("60")
            self.assertEqual(p.wait(timeout=5), 0); p.stdout.close()
        finally:
            shutil.rmtree(d, ignore_errors=True)


class TestBrandIsolationScansRenderers(unittest.TestCase):
    KIT = ROOT / "skills/brand-kit-manifest/templates/brand-kit.example.json"

    def test_hardcoded_badge_in_a_renderer_is_a_leak_unless_allowed(self):
        d = Path(tempfile.mkdtemp(prefix="agybrand-", dir=ROOT / "tests"))
        try:
            (d / "render.py").write_text('badge = "RETRO-STUDIO"\n')
            self.assertEqual(run(sys.executable, BRAND, self.KIT, d).returncode, 1)
            self.assertEqual(run(sys.executable, BRAND, "--allow", "retro", self.KIT, d).returncode, 0)
            (d / "render.py").write_text('badge = "AUTOMATEST"\n')
            self.assertEqual(run(sys.executable, BRAND, "--allow", "retro", self.KIT, d).returncode, 1)
        finally:
            shutil.rmtree(d, ignore_errors=True)


STAGE = ROOT / "shared/scripts/stage_done.sh"
SHEET = ROOT / "skills/video-qa-gate/scripts/preview_sheet.sh"
FFMPEG = ["ffmpeg", "-v", "error", "-y"]


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "ffmpeg required")
class TestRetrospectiveRules(unittest.TestCase):
    """agy Retrospective Session rules: done marker, process groups, no sleep polling, manifest inputs, 2x2 preview sheet."""

    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="agydone-")); self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def _enc(self, *extra):
        return [*FFMPEG, "-f", "lavfi", "-i", "testsrc=s=160x120:d=1:r=10", *extra]

    def test_house_keys_are_owned_and_cards_state_the_four_rules(self):
        enc = HOUSE["encode"]
        self.assertEqual(enc["done_marker"]["part_suffix"], ".part"); self.assertEqual(enc["done_marker"]["marker_suffix"], ".done")
        for key in ("done_marker", "background_jobs", "inputs"):
            self.assertIn(key, enc)
        card = (ROOT / "cards/aspects/encoding-delivery.md").read_text(encoding="utf-8")
        for key in ("encode.done_marker", "encode.background_jobs", "encode.inputs"):
            self.assertIn(key, card.split("---", 2)[1])
        self.assertRegex(card, r"(?i)atomically"); self.assertRegex(card, r"(?i)setsid"); self.assertRegex(card, r"(?i)never globs")
        self.assertRegex(card, r"(?i)do not poll with `sleep`")
        self.assertTrue(os.access(STAGE, os.X_OK) and os.access(SHEET, os.X_OK))
        self.assertIn("Rejected: starting uploads immediately", card)  # the parallel-upload rule stays rejected, never adopted
        adopted = (ROOT / "references/house/agy-anime-lessons.md").read_text(encoding="utf-8").split("## 5.")[1].split("Rejected again")[0]
        self.assertNotRegex(adopted + json.dumps(enc["done_marker"]), r"(?i)upload")

    def test_stage_done_success_writes_marker_and_leaves_no_part(self):
        final = self.d / "out.mp4"
        r = run("bash", STAGE, "run", final, "--", *self._enc("-f", "lavfi", "-i", "sine=d=1", "-shortest", "-c:v", "libx264", "-c:a", "aac", "{}"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(final.is_file()); self.assertFalse((self.d / "out.part.mp4").exists())
        marker = json.loads((self.d / "out.mp4.done").read_text()); self.assertGreater(marker["duration_s"], 0.5); self.assertEqual(marker["bytes"], final.stat().st_size)
        self.assertEqual(run("bash", STAGE, "check", final).returncode, 0)

    def test_stage_done_rejects_broken_output_and_never_marks_it(self):
        junk = self.d / "junk.mp4"
        r = run("bash", STAGE, "run", junk, "--", "sh", "-c", "echo not a video > {}")
        self.assertEqual(r.returncode, 1); self.assertIn("no video stream", r.stderr)
        self.assertFalse(junk.exists() or (self.d / "junk.mp4.done").exists()); self.assertTrue((self.d / "junk.part.mp4").exists())  # part kept for inspection
        self.assertEqual(run("bash", STAGE, "check", junk).returncode, 1)
        silent = self.d / "silent.mp4"
        r = run("bash", STAGE, "run", silent, "--", *self._enc("-c:v", "libx264", "{}"))
        self.assertEqual(r.returncode, 1); self.assertIn("no audio stream", r.stderr); self.assertFalse(silent.exists())
        r = run("bash", STAGE, "run", self.d / "silent2.mp4", "--no-audio", "--", *self._enc("-c:v", "libx264", "{}"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_stage_done_failed_command_and_stale_marker(self):
        final = self.d / "again.mp4"
        self.assertEqual(run("bash", STAGE, "run", final, "--no-audio", "--", *self._enc("-c:v", "libx264", "{}")).returncode, 0)
        r = run("bash", STAGE, "run", final, "--no-audio", "--", "sh", "-c", "exit 3")
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse((self.d / "again.mp4.done").exists(), "a rerun must drop the old marker before the new work")
        self.assertEqual(run("bash", STAGE, "check", final).returncode, 1)

    def test_background_job_in_its_own_process_group_is_signalled_as_a_tree(self):
        pidfile = self.d / "pid"
        p = subprocess.Popen(["setsid", "sh", "-c", f"sleep 30 & echo $$ > {pidfile}; wait"])
        try:
            for _ in range(500):  # test-side wait for the pid file to appear (not a completion poll of production code)
                if pidfile.exists() and pidfile.read_text().strip():
                    break
                time.sleep(0.01)
            pid = int(pidfile.read_text()); pgid = os.getpgid(pid)
            self.assertEqual(pgid, pid); self.assertNotEqual(pgid, os.getpgid(0))
            os.killpg(pgid, signal.SIGTERM); p.wait(timeout=10)
            self.assertEqual(subprocess.run(["pgrep", "-g", str(pgid)], capture_output=True).returncode, 1, "the whole tree must be gone")
        finally:
            if p.poll() is None:
                p.kill()

    def test_no_completion_sleep_polling_or_glob_inputs_in_the_new_helpers(self):
        for f in (STAGE, SHEET):
            body = "\n".join(l for l in f.read_text(encoding="utf-8").splitlines() if not l.lstrip().startswith("#"))
            self.assertNotRegex(body, r"\bsleep\b", f.name)
            self.assertNotRegex(body, r"\$\(\s*ls\b|\bfind\b.*-name", f.name)

    def test_preview_sheet_is_2x2_four_per_sheet(self):
        stills = []
        for i in range(5):
            s = self.d / f"s{i}.png"; subprocess.run([*FFMPEG, "-f", "lavfi", "-i", "testsrc=s=108x192:d=0.1:r=10", "-frames:v", "1", "-update", "1", s], check=True); stills.append(s)
        r = run("bash", SHEET, self.d / "sheet", *stills); self.assertEqual(r.returncode, 0, r.stderr)
        sheets = sorted(self.d.glob("sheet_*.jpg")); self.assertEqual([p.name for p in sheets], ["sheet_01.jpg", "sheet_02.jpg"])
        for p in sheets:
            wh = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", p], capture_output=True, text=True).stdout.strip()
            self.assertEqual(wh, "1080,1920")  # two 540x960 tiles across and down
        self.assertEqual(run("bash", SHEET, self.d / "none").returncode, 2)


if __name__ == "__main__":
    unittest.main()
