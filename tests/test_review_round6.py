"""Round 6 (Orchestrator + Course Producer review of e03ed08): caption bidi order, render wiring, no fallback numbers, hygiene, garble."""
from __future__ import annotations

import json, os, re, shutil, subprocess, sys, tempfile, unittest
from pathlib import Path
import sys as _sys
if str(Path(__file__).resolve().parent) not in _sys.path:
    _sys.path.insert(0, str(Path(__file__).resolve().parent))
from overlay_support import overlay_path  # private brand overlay fallback

ROOT = Path(__file__).resolve().parents[1]
TPL = ROOT / "skills/remotion-vertical-short/templates"
REQ = os.environ.get("REQUIRE_TOOLS") == "1"   # CI sets this: a missing tool FAILs instead of skipping


def need(tool: str):
    if shutil.which(tool):
        return True
    if REQ:
        raise AssertionError(f"{tool} is required in CI (REQUIRE_TOOLS=1)")
    raise unittest.SkipTest(f"{tool} not installed")


class Round6(unittest.TestCase):
    def test_arabic_line_keeps_multiword_latin_term_order(self) -> None:
        need("node")
        with tempfile.TemporaryDirectory() as d:
            js = Path(d) / "t.mjs"
            js.write_text(f'import {{ visualOrderLtr }} from "{(TPL / "bidiRuns.ts").as_posix()}";\n'
                          'const w=(word,lang)=>({word,lang});\n'
                          'console.log(JSON.stringify([visualOrderLtr([w("الـ","ar"),w("Oldest","en"),w("House","en")]),'
                          'visualOrderLtr([w("كل","ar"),w("لعبة","ar"),w("وراها","ar"),w("قصة","ar")])]));\n', encoding="utf-8")
            out = subprocess.run(["node", "--experimental-strip-types", str(js)], capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            mixed, ar = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertEqual(mixed, ["Oldest", "House", "الـ"])            # reads "Oldest House" left to right, الـ on the right
        self.assertEqual(ar, ["قصة", "وراها", "لعبة", "كل"])          # first spoken word rightmost
        self.assertIn("bidiRuns(c.words)", (TPL / "PhraseCaption.tsx").read_text(encoding="utf-8"))

    def test_render_short_runs_the_gate_with_house_recipe_and_no_fallbacks(self) -> None:
        rs = (ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8")
        self.assertIn("qa_gate.sh", rs); self.assertIn("encode.final.ffmpeg_args", rs); self.assertIn('"overlays":false', rs)
        self.assertRegex(rs, r'exit "\$GATE_RC"')
        self.assertNotRegex(rs, r"-crf \d|--crf=\d|RAW_CRF|then verify|19 vs 13")
        self.assertIn("+faststart", json.loads((ROOT / "shared/house-standards.json").read_text())["encode"]["final"]["ffmpeg_args"])
        for f in ("skills/video-qa-gate/scripts/qa_gate.sh", "skills/remotion-vertical-short/scripts/render_short.sh"):
            t = (ROOT / f).read_text(encoding="utf-8")
            self.assertNotRegex(t, r"\$\(hs [\w.]+ [-\d.]+\)", f"{f}: hs() with a fallback number")
            self.assertNotRegex(t, r'\|\| echo "\$2"', f"{f}: silent house fallback")

    def test_no_box_paths_in_tracked_docs(self) -> None:
        files = subprocess.check_output(["git", "ls-files", "*.md"], cwd=ROOT, text=True).split()
        allow = {"references/house/revamp-quality-findings.md", "references/house/repo-study-top10.md"}
        for f in files:
            if f in allow or f.startswith("episodes/"):
                continue
            self.assertNotIn("/workspace/", (ROOT / f).read_text(encoding="utf-8"), f"box path in {f}")

    def test_no_house_key_substitution_garble_or_unbalanced_backticks(self) -> None:
        files = subprocess.check_output(["git", "ls-files", "*.md"], cwd=ROOT, text=True).split()
        garble = re.compile(r"the house [^.\n`]{0,60}?the house|the house [\w-]+ the house|(?<![\w`])the house [^.\n`]{0,40}\(`[^`]*$", re.M)
        for f in files:
            t = (ROOT / f).read_text(encoding="utf-8")
            m = garble.search(t)
            self.assertIsNone(m, f"{f}: garbled house-key substitution: {m.group(0) if m else ''}")
            body = re.sub(r"```.*?```", "", t, flags=re.S)
            for n, line in enumerate(body.splitlines(), 1):
                self.assertEqual(line.count("`") % 2, 0, f"{f}: unbalanced backticks: {line[:120]}")

    def test_podcast_chain_keeps_42_db_and_shorts_chain_24(self) -> None:
        import sys; sys.path.insert(0, str(ROOT / "shared/scripts"))
        src = (ROOT / "shared/scripts/podcast_voice_isolator.py").read_text(encoding="utf-8")
        self.assertIn("podcast_atten_lim_db", src); self.assertNotIn("DFN_ATTEN_LIM_DB = 24", src)
        h = json.loads((ROOT / "shared/house-standards.json").read_text())["denoise"]
        self.assertEqual((h["podcast_atten_lim_db"], h["deepfilternet_atten_lim_db"]), (42, 24))

    def test_mix_bed_masters_last_and_leaves_no_strays(self) -> None:
        need("ffmpeg")
        import numpy as np, soundfile as sf
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); sr = 24000; t = np.arange(int(1.5 * sr)) / sr
            sf.write(d / "l1.wav", (0.3 * np.sin(2 * np.pi * 220 * t)).astype("float32"), sr)
            (d / "p.json").write_text(json.dumps({"table": [{"wav": str(d / "l1.wav"), "place_start": 0.5, "place_end": 2.0}]}))
            out = d / "out" / "mix.wav"; out.parent.mkdir()
            subprocess.run([sys.executable, str(ROOT / "skills/meaning-first-dub-localization/scripts/mix_bed.py"), str(d / "p.json"), str(out), "3"],
                           check=True, capture_output=True, env=dict(os.environ, MIX_BED_DFN="0"))
            self.assertEqual(sorted(p.name for p in out.parent.iterdir()), ["mix.wav"])           # no OUT.master.txt, no scratch
            r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(out), "-af", "ebur128=peak=true", "-f", "null", "-"], capture_output=True, text=True).stderr
            s = r[r.rfind("Summary"):]
            i = float(re.search(r"I:\s+(-?[\d.]+)", s).group(1)); tp = float(re.search(r"Peak:\s+(-?[\d.]+)", s).group(1))
            self.assertLessEqual(abs(i - (-14.0)), 0.5, i); self.assertLessEqual(tp, -1.5)
        src = (ROOT / "skills/meaning-first-dub-localization/scripts/mix_bed.py").read_text(encoding="utf-8")
        self.assertLess(src.index("dfn_denoise.py"), src.index("MASTER = "))

    def test_twin_runner_not_live_modes_need_owner_override_and_dfn_is_not_in_place(self) -> None:
        import sys; sys.path.insert(0, str(ROOT / "shared/scripts")); import digital_twin_runner as tw
        src = (ROOT / "shared/scripts/digital_twin_runner.py").read_text(encoding="utf-8")
        for stale in ("highPassBlendWeight", "residualClamp", "85-15"):
            self.assertNotIn(stale, src)
        with tempfile.TemporaryDirectory() as d:
            d = Path(d); (d / "s.mp4").write_bytes(b"x"); (d / "v.wav").write_bytes(b"x")
            for mode, tts in (("musetalk", "chatterbox-nano"), ("ditto", "chatterbox-turbo")):
                code, rep = tw.build_run_twin_plan(mode, d / "s.mp4", "hi", d / "v.wav", d / "o.mp4", tts, "mediapipe", True)
                self.assertEqual(code, 2, rep); self.assertIn("not live", rep["error"])
            code, rep = tw.build_run_twin_plan("ditto", d / "s.mp4", "hi", d / "v.wav", d / "o.mp4", "chatterbox-nano", "mediapipe", True)
            self.assertEqual(code, 0, rep)
            cmds = json.dumps(rep["passes"][0]["argvCommands"])
            self.assertIn("02_dfn", cmds)

    def test_agy_leftovers_are_gone(self) -> None:
        rd = lambda f: (ROOT / f).read_text(encoding="utf-8")
        self.assertNotIn("LightCraft", rd("skills/shorts-producer/SKILL.md"))
        self.assertNotIn("-16 LUFS", rd("skills/meaning-first-dub-localization/SKILL.md"))
        self.assertNotRegex(overlay_path("skills/omg-shorts/references/remotion-ffmpeg-and-qc-rules.md").read_text(encoding="utf-8"), r"--crf=6|-crf 13")
        self.assertNotIn("temporal grain", rd("shared/scripts/restore_and_relight_presenter.py"))
        self.assertIn("shorts-formula.md", rd("references/house/router.md"))
        self.assertIn("Math.floor(sec * FPS", rd("skills/remotion-vertical-short/templates/theme.ts"))
        self.assertIn("PCM 24-bit WAV", rd("skills/loudness-mastering/scripts/master_linear.sh"))
        th = rd("cards/aspects/thermal-gpu-session.md")
        self.assertNotIn("does NOT restore firmware auto", th); self.assertIn("passwordless sudoers line", th)

    def test_twin_presets_mark_turbo_and_musetalk_not_live_and_no_lipsync_pass(self) -> None:
        t = (ROOT / "references/engine/digital-twin-cinema-and-presets.md").read_text(encoding="utf-8")
        self.assertIn("Turbo rejected by ear 2026-12-11", t); self.assertIn("MuseTalk off until owner decides", t)
        self.assertNotRegex(t, r"Pass 2 - Lip-Sync")

    def test_version_is_4_with_changelog(self) -> None:
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('dynamic = ["version"]', pyproject)
        self.assertNotIn('version = "4.0.0"', pyproject)
        self.assertIn("## 4.0.0", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
        self.assertIn("v4.0.0", (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_one_safe_zone_source(self) -> None:
        kits = subprocess.check_output(["git", "ls-files", "*.json"], cwd=ROOT, text=True).split()
        for f in kits:
            if f.startswith("episodes/") or "node_modules" in f:
                continue
            self.assertNotIn("safeZonesPx", (ROOT / f).read_text(encoding="utf-8"), f"{f}: safe zones come from house safe_zones_1080x1920 only")
        b = (ROOT / "shared/brand/brand.json").read_text(encoding="utf-8")
        for k in ('"crf"', "rightSafeMaxX", "bottomDangerMinY", "loudnessLufs"):
            self.assertNotIn(k, b)
        th = (TPL / "theme.ts").read_text(encoding="utf-8")
        self.assertIn("safe_zones_1080x1920", th); self.assertNotIn("safeZonesPx", th)
        self.assertIn("house-standards.json", (ROOT / "skills/remotion-vertical-short/scripts/render_short.sh").read_text(encoding="utf-8"))

    def test_repo_tests_write_only_to_system_temp(self) -> None:
        t = (ROOT / "tests/test_revamp_quality_tools.py").read_text(encoding="utf-8")
        self.assertNotIn('dir=ROOT / "tests"', t)
        self.assertNotIn('dir=REPO_ROOT / "tests"', (ROOT / "tests/test_audio_scripts_run.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
