"""Round 8 (PR #20 open review items): exported QA inputs, edge-halo wiring, new QA checks, the course producer's re-review items. CPU only."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

ROOT = Path(__file__).resolve().parents[1]
TPL = ROOT / "skills/remotion-vertical-short/templates"
QA = ROOT / "skills/video-qa-gate/scripts"
HOUSE = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
REQ = os.environ.get("REQUIRE_TOOLS") == "1"


def need(tool):
    if shutil.which(tool):
        return
    if REQ:
        raise AssertionError(f"{tool} is required in CI (REQUIRE_TOOLS=1)")
    raise unittest.SkipTest(f"{tool} not installed")


def rd(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


WORDS = {"words": [{"word": "a", "start": 0.2, "end": 0.6, "lang": "ar"}, {"word": "b", "start": 0.7, "end": 1.0, "lang": "ar"},
                   {"word": "C", "start": 1.1, "end": 1.5, "lang": "en"}, {"word": "d", "start": 2.0, "end": 2.6, "lang": "ar"}]}


class ExportedQaInputs(unittest.TestCase):
    def setUp(self):
        need("node")
        self.d = Path(tempfile.mkdtemp(prefix="r8exp-")); self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        (self.d / "public/data").mkdir(parents=True); (self.d / "public/brand").mkdir(parents=True)
        self.sb = json.loads((TPL / "storyboard.example.json").read_text(encoding="utf-8"))
        self.sb["groups"] = [[0, 2], [3, 3]]
        shutil.copy(ROOT / "shared/house-standards.json", self.d / "public/brand/house-standards.json")
        shutil.copy(ROOT / "skills/brand-kit-manifest/templates/brand-kit.example.json", self.d / "public/brand/brand-kit.json")
        (self.d / "public/data/words.json").write_text(json.dumps(WORDS))

    def export(self):
        (self.d / "public/data/storyboard.json").write_text(json.dumps(self.sb))
        return subprocess.run(["node", "--experimental-strip-types", str(TPL / "export_overlays.ts"), str(self.d), str(self.d / "out")], capture_output=True, text=True)

    def load(self, kind):
        return json.loads((self.d / f"out.{kind}.json").read_text())

    def test_export_matches_storyboard_and_final_timeline(self):
        r = self.export(); self.assertEqual(r.returncode, 0, r.stderr)
        ov, plan, caps = self.load("overlays"), self.load("plan"), self.load("captions")
        off = (self.sb["cold_frames"] - self.sb["overlap_frames"]) / 30
        self.assertEqual([o["kind"] for o in ov].count("caption"), 2); self.assertEqual(caps, [o for o in ov if o["kind"] == "caption"])
        self.assertAlmostEqual(caps[0]["t0"], round(off + 0.2, 3)); self.assertAlmostEqual(caps[1]["t0"], round(off + 2.0, 3))
        self.assertIn("sprite", [o["kind"] for o in ov]); self.assertIn("callout", [o["kind"] for o in ov])
        z = HOUSE["safe_zones_1080x1920"]
        for c in caps:
            self.assertGreaterEqual(c["y"], z["top"]); self.assertLessEqual(c["y"] + c["h"], 1920 - z["bottom"]); self.assertLessEqual(c["x"] + c["w"], 1080 - z["right"])
        self.assertEqual(plan["cold_open_s"], self.sb["cold_frames"] / 30); self.assertEqual(len(plan["broll"]), 2); self.assertEqual(plan["mascot"][0]["state"], "curious")
        self.assertRegex(plan["split_panel"], r"^\d+:\d+$"); self.assertEqual(plan["split_beats"].count(":"), 1)
        self.assertTrue(plan["hook_text_frame0"])

    def test_gate_consumes_the_exports(self):
        self.assertEqual(self.export().returncode, 0)
        sys.path.insert(0, str(QA)); import overlay_face_overlap as ofo
        items = ofo.load_items(self.d / "out.overlays.json")
        # a head at the top of the frame (keep-out 300..800) on every frame: the exported boxes stay clear of it
        kos = [(300.0, 100.0, 480.0, 700.0)] * (15 * 30)
        worst, _ = ofo.declared(items, kos, 30.0); self.assertEqual(worst, 0)
        self.sb["shots"][1]["callouts"][0]["placement"] = "above"   # a callout moved into the headroom must be caught
        self.assertEqual(self.export().returncode, 0)
        worst, bad = ofo.declared(ofo.load_items(self.d / "out.overlays.json"), kos, 30.0)
        self.assertGreater(worst, 0); self.assertTrue(any(b["kind"] == "callout" for b in bad))
        out = subprocess.run(["bash", str(QA / "qa_gate.sh"), str(ROOT / "tests/fixtures/bad_black_tone_short.mp4")], capture_output=True, text=True,
                             env=dict(os.environ, PLAN_JSON=str(self.d / "out.plan.json"), CAPTIONS_JSON=str(self.d / "out.captions.json"))).stdout
        self.assertIn("PASS cold_open", out); self.assertIn("PASS mascot", out); self.assertIn("PASS frame0_hook", out)
        self.assertIn("PASS zoom", out); self.assertIn("PASS end_card", out)
        self.sb["shots"][0]["zoom"] = [1.0, HOUSE["qa_thresholds"]["presenter_zoom_max"] + 0.1]
        self.sb["shots"] = [s for s in self.sb["shots"] if s["layout"] != "endcard"]
        self.assertEqual(self.export().returncode, 0)
        out2 = subprocess.run(["bash", str(QA / "qa_gate.sh"), str(ROOT / "tests/fixtures/bad_black_tone_short.mp4")], capture_output=True, text=True,
                              env=dict(os.environ, PLAN_JSON=str(self.d / "out.plan.json"))).stdout
        self.assertIn("FAIL zoom", out2); self.assertIn("FAIL end_card", out2)
        self.assertNotIn("FAIL plan (not checked", out); self.assertNotIn("FAIL captions (not checked", out)

    def test_missing_or_empty_inputs_exit_2(self):
        self.sb["shots"] = []
        self.assertEqual(self.export().returncode, 2)
        self.sb = json.loads((TPL / "storyboard.example.json").read_text(encoding="utf-8")); self.sb["groups"] = []
        for s in self.sb["shots"]:
            s.pop("pixel", None); s.pop("callouts", None)
        self.assertEqual(self.export().returncode, 2)


class CompositionUsesTheSameGeometry(unittest.TestCase):
    def test_components_and_render_script_are_wired(self):
        short = (TPL / "Short.tsx").read_text(encoding="utf-8")
        self.assertIn('pass === "alpha"', short); self.assertIn("storyboard.json", short); self.assertIn('from "./layout.ts"', short)
        for f, fn in (("PhraseCaption.tsx", "captionBox"), ("PixelCharacter.tsx", "spriteBox")):
            self.assertIn(fn, (TPL / f).read_text(encoding="utf-8"))
        self.assertIn("calloutBox", rd("skills/presenter-framing-vertical/templates/CalloutDock.tsx"))
        self.assertIn("maxHeight", (TPL / "PhraseCaption.tsx").read_text(encoding="utf-8"))   # the plate cannot grow past the exported box
        rs = rd("skills/remotion-vertical-short/scripts/render_short.sh")
        self.assertIn('"pass":"alpha"', rs); self.assertIn("export_overlays.ts", rs)
        for v in ("OVERLAYS_JSON", "CAPTIONS_JSON", "PLAN_JSON", "ALPHA_VIDEO", "SPLIT_PANEL", "SPLIT_BEATS"):
            self.assertRegex(rs, r"export [^\n]*" + v)
        self.assertTrue(json.loads((TPL / "tsconfig.json").read_text())["compilerOptions"]["allowImportingTsExtensions"])


class ProducerReReview(unittest.TestCase):
    """the course producer's re-review of b7dd72b: #3 run-twin, #4 Turbo/MuseTalk mentions, #5 (O5) VRAM-aware ASR pick, #7 relight wording, #10, P2."""

    def test_run_twin_pass_names_match_the_real_passes_and_use_house_encode(self):
        sys.path.insert(0, str(ROOT / "shared/scripts")); import rog_digital_twin_runner as tw
        src = rd("shared/scripts/rog_digital_twin_runner.py")
        for stale in ("Real-ESRGAN 38%", "CAS (0.40)", "CRF 13", '"-crf", "18"', '"-ar", "48000"'):
            self.assertNotIn(stale, src)
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); (d / "s.mp4").write_bytes(b"x"); (d / "v.wav").write_bytes(b"x")
            code, rep = tw.build_run_twin_plan("ditto", d / "s.mp4", "hi", d / "v.wav", d / "o.mp4", "chatterbox-nano", "mediapipe", True)
        self.assertEqual(code, 0, rep)
        p = {x["passId"]: x for x in rep["passes"]} if "passes" in rep else {x["passId"]: x for x in rep["plan"]}
        self.assertIn("Lanczos", p[3]["name"]); self.assertIn("lanczos", p[3]["commands"][0])
        self.assertIn(HOUSE["picture"]["sharpen_last_vf"], p[4]["commands"][0]); self.assertIn(HOUSE["encode"]["final"]["ffmpeg_args"].split(" -movflags")[0], p[4]["commands"][0])
        self.assertIn("-ar 48000", p[4]["commands"][0])

    def test_bake_plates_musetalk_latents_need_owner_override_on_the_cli(self):
        with tempfile.TemporaryDirectory() as d:
            base = [sys.executable, str(ROOT / "shared/scripts/rog_digital_twin_runner.py"), "bake-plates", "--raw-dir", d, "--out-dir", d + "/o", "--dry-run", "--include-musetalk-latents"]
            r = subprocess.run(base, capture_output=True, text=True); self.assertEqual(r.returncode, 2, r.stdout + r.stderr); self.assertIn("not live", r.stdout)
            r = subprocess.run(base + ["--owner-override"], capture_output=True, text=True); self.assertNotEqual(r.returncode, 2, r.stdout + r.stderr)

    def test_turbo_and_musetalk_mentions_are_owner_override_only(self):
        import re
        import test_round10_producer as producer_mod
        for p in producer_mod.repo_text_files():   # whole repo (Course Producer re-review 2026-12-12)
            rel = str(p.relative_to(ROOT))
            for line in rd(rel).splitlines():
                if re.search(r"Chatterbox Turbo|Nano/Turbo|/\s*`?Turbo`?\b|MuseTalk", line):
                    self.assertRegex(line, producer_mod.LeftoversGoneRepoWide.OVERRIDE.pattern, f"{rel}: {line[:120]}")

    def test_asr_pick_checks_free_vram_and_falls_back_to_cpu(self):
        sys.path.insert(0, str(ROOT / "skills/word-captions-arabic-english/scripts")); import asr_profile as ap
        need_mib = HOUSE["asr"]["gpu"]["free_vram_mib_min"]
        self.assertGreater(need_mib, HOUSE["asr"]["gpu"]["vram_mib_measured"])
        total = 6144
        low = ap.pick(cuda=True, free_mib=need_mib - 1, total_mib=total)
        self.assertEqual((low["device"], low["model"]), ("cpu", HOUSE["asr"]["cpu_fallback"]["model"])); self.assertIn("MiB", low["reason"])
        need_peak = ap.required_free_mib(total)   # total - guard + model
        self.assertEqual(ap.pick(cuda=True, free_mib=need_peak, total_mib=total)["device"], "cuda")
        self.assertEqual(ap.pick(cuda=True, free_mib=need_peak - 1, total_mib=total)["device"], "cpu")
        self.assertEqual(ap.pick(cuda=True, free_mib=3300, total_mib=total)["device"], "cpu")   # 2844 used + 2743 model > guard
        self.assertEqual(ap.pick(cuda=True, free_mib=need_peak)["device"], "cpu")   # total unknown
        self.assertEqual(ap.pick(device="cuda", cuda=True, free_mib=10)["device"], "cuda")   # an explicit device still wins
        orig = ap.vram_mib
        try:
            ap.vram_mib = lambda: (100, 6144)
            import test_round10_producer as om   # fake clock: the scheduler waits rog.watch.gpu_wait_s before the CPU lane
            self.assertEqual(om.pick_fast(cuda=True)[0]["device"], "cpu")
        finally:
            ap.vram_mib = orig

    def test_relight_wording_is_gone(self):
        import re
        pat = re.compile(r"(?i)\brelit\b|studio-relit|relighting|3-point relight")
        for rel in ("skills/automatest-training/SKILL.md", "README.md", "references/house/router.md"):
            text = overlay_path(rel).read_text(encoding="utf-8") if rel.startswith("skills/automatest-training/") else rd(rel)
            self.assertIsNone(pat.search(text), rel)
        # widened (Course Producer re-review 2026-12-12): repo-wide markdown scan, catches "relit" and "3-point relighting"
        import test_round10_producer as producer_mod
        r = unittest.TestResult(); producer_mod.LeftoversGoneRepoWide("test_relight_wording_gone").run(r)
        self.assertEqual(r.failures + r.errors, [])

    def test_automatest_shorts_points_at_the_shared_formula(self):
        t = overlay_path("skills/automatest-shorts/SKILL.md").read_text(encoding="utf-8")
        for s in ("shorts-formula", "style_pack", "automatest-tech"):
            self.assertIn(s, t)

    def test_p2_motion_flag_doc_and_faster_whisper_pin(self):
        import re
        render = rd("skills/anime-portrait-talking-rig/scripts/render.py"); self.assertIn("choices=('tilt', 'yaw')", render)
        doc = rd("skills/anime-portrait-talking-rig/SKILL.md")
        ref = ROOT / "skills/anime-portrait-talking-rig/references/detailed-spec.md"
        if ref.is_file():
            doc = doc + "\n" + ref.read_text(encoding="utf-8")
        self.assertIn("expressions.json --motion yaw", doc)
        pin = re.search(r'"faster-whisper==([\d.]+)"', rd("pyproject.toml")); self.assertIsNotNone(pin)
        self.assertIn(f"faster-whisper=={pin.group(1)}", rd("requirements-lock.txt"))

    def test_mix_bed_dfn3_path(self):
        need("ffmpeg")
        try:
            import df  # noqa: F401
            import torch  # noqa: F401
        except ImportError:
            raise unittest.SkipTest("DeepFilterNet3 (df, torch) not installed: the DFN3 path needs its own venv")
        import numpy as np, soundfile as sf
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); sr = 48000; t = np.arange(int(1.5 * sr)) / sr
            sf.write(d / "l1.wav", (0.3 * np.sin(2 * np.pi * 220 * t)).astype("float32"), sr)
            (d / "p.json").write_text(json.dumps({"table": [{"wav": str(d / "l1.wav"), "place_start": 0.5, "place_end": 2.0}]}))
            out = d / "o" / "mix.wav"; out.parent.mkdir()
            r = subprocess.run([sys.executable, str(ROOT / "skills/meaning-first-dub-localization/scripts/mix_bed.py"), str(d / "p.json"), str(out), "3"],
                               capture_output=True, text=True, env=dict(os.environ, MIX_BED_DFN="1"))
            self.assertEqual(r.returncode, 0, r.stderr); self.assertEqual(sorted(p.name for p in out.parent.iterdir()), ["mix.wav"])


def _alpha(path, n, w=320, h=320, top=60, flat=False, present=None):
    import numpy as np
    yy, xx = np.mgrid[0:h, 0:w]
    frames = []
    for i in range(n):
        m = np.zeros((h, w), np.uint8)
        if present is None or present(i):
            cx, cy, a, b = w // 2, top + 70, 50, 70
            head = ((xx - cx) / a) ** 2 + ((yy - cy) / b) ** 2 <= 1.0
            if flat:
                head &= yy >= top + 25          # hair cut: the top of the ellipse is sliced off flat
            m[head] = 255
            m[cy + 60:, cx - 80:cx + 80] = 255   # shoulders
        frames.append(m.tobytes())
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{w}x{h}", "-r", "30", "-i", "-", "-c:v", "ffv1", str(path)],
                   input=b"".join(frames), check=True)


class KarimAddendum(unittest.TestCase):
    def setUp(self):
        need("ffmpeg")
        self.d = Path(tempfile.mkdtemp(prefix="r8karim-")); self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)

    def sh(self, *a):
        return subprocess.run([sys.executable, str(QA / "split_headroom.py"), *map(str, a)], capture_output=True, text=True)

    def test_flat_topped_head_fails_without_source_alpha(self):
        _alpha(self.d / "round.mkv", 10); _alpha(self.d / "flat.mkv", 10, flat=True)
        ok = self.sh(self.d / "round.mkv", "--panel", "0:300", "--size", "320x320"); self.assertEqual(ok.returncode, 0, ok.stdout)
        bad = self.sh(self.d / "flat.mkv", "--panel", "0:300", "--size", "320x320")   # head top about 85 px down, flat: used to pass
        self.assertEqual(bad.returncode, 1, bad.stdout); self.assertIn("flat top edge", bad.stdout)
        self.assertEqual(json.loads(bad.stdout)["flat_top_frames"], 10)

    def test_generic_profile_rejects_presenter_inputs(self):
        _alpha(self.d / "a.mkv", 10)
        fx = str(ROOT / "tests/fixtures/bad_black_tone_short.mp4")
        out = subprocess.run(["bash", str(QA / "qa_gate.sh"), fx], capture_output=True, text=True, env=dict(os.environ, QA_PROFILE="generic", ALPHA_VIDEO=str(self.d / "a.mkv"))).stdout
        self.assertIn("FAIL profile", out)
        out = subprocess.run(["bash", str(QA / "qa_gate.sh"), fx], capture_output=True, text=True, env=dict(os.environ, QA_PROFILE="generic")).stdout
        self.assertNotIn("FAIL profile", out)

    def test_alpha_vs_render_frame_count_and_presence(self):
        _alpha(self.d / "a.mkv", 30)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=s=320x320:r=30:d=1", "-c:v", "libx264", str(self.d / "f.mp4")], check=True)
        run = lambda *x: subprocess.run([sys.executable, str(QA / "alpha_check.py"), *map(str, x)], capture_output=True, text=True)
        r = run(self.d / "a.mkv", self.d / "f.mp4"); self.assertEqual(r.returncode, 0, r.stdout)
        _alpha(self.d / "short.mkv", 20)
        self.assertEqual(run(self.d / "short.mkv", self.d / "f.mp4").returncode, 1)          # frame count differs
        _alpha(self.d / "gaps.mkv", 30, present=lambda i: i % 2 == 0)
        self.assertEqual(run(self.d / "gaps.mkv", self.d / "f.mp4").returncode, 1)           # presenter missing on half the frames
        (self.d / "p.json").write_text(json.dumps({"presenter": [{"t0": 0.0, "t1": 0.03}]}))
        self.assertEqual(run(self.d / "gaps.mkv", self.d / "f.mp4", "--plan", self.d / "p.json").returncode, 0, "only the plan's presenter windows count")
        self.assertEqual(HOUSE["qa_thresholds"]["audio_sample_rate_hz"], 48000)
        g = rd("skills/video-qa-gate/scripts/qa_gate.sh"); self.assertNotIn("172000", g); self.assertNotIn('= "48000"', g); self.assertIn("alpha_check.py", g)


if __name__ == "__main__":
    unittest.main()
