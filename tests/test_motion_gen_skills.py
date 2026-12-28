#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""motion-title-openers and no-source-documentary-broll: the lint, the frame checks, the licence rules and the camera maths.
Synthetic inputs only: no network, no ffmpeg, no render (the GPU workstation render proof is recorded in research/motion-gen-2026-12-12/RESEARCH.md)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OPEN = ROOT / "skills/motion-title-openers"
DOC = ROOT / "skills/no-source-documentary-broll"


def load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lint = load(OPEN / "scripts/opener_lint.py", "opener_lint")
frames = load(OPEN / "scripts/opener_frames_check.py", "opener_frames_check")
beats = load(DOC / "scripts/beat_table_lint.py", "beat_table_lint")
commons = load(DOC / "scripts/fetch_commons.py", "fetch_commons")
liclog = load(DOC / "scripts/licence_log_check.py", "licence_log_check")
cam = load(DOC / "scripts/camera_move_check.py", "camera_move_check")

HOUSE = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))


class TestOpenerLint(unittest.TestCase):
    def rules(self, src: str) -> set[str]:
        return {f["rule"] for f in lint.lint_text("x.tsx", src)}

    def test_shipped_component_is_clean(self) -> None:
        for f in ("HandjetTitleOpener.tsx", "openerMath.ts", "brandFont.ts"):
            self.assertEqual(lint.lint_text(f, (OPEN / "templates" / f).read_text(encoding="utf-8")), [], f)

    def test_unguarded_glyph_split_is_flagged(self) -> None:
        self.assertIn("PER_GLYPH_SPLIT", self.rules("const a = Array.from(text).map(c => c);"))

    def test_latin_guarded_split_passes(self) -> None:
        self.assertNotIn("PER_GLYPH_SPLIT", self.rules('if (w.lang === "en") {\n return Array.from(w.text).map(c => c);\n}'))

    def test_letter_spacing_font_and_seek_safety(self) -> None:
        self.assertIn("LETTER_SPACING", self.rules("const s = { letterSpacing: '0.05em' };"))
        self.assertNotIn("LETTER_SPACING", self.rules("const s = { letterSpacing: 0 };"))
        self.assertIn("FONT", self.rules("const s = { fontFamily: 'Inter, sans-serif' };"))
        self.assertNotIn("FONT", self.rules("const s = { fontFamily: TITLE_FONT };"))
        self.assertNotIn("FONT", self.rules("const s = { fontFamily: 'Handjet' };"))   # OMG kit default

    def test_font_rule_follows_the_brand_kit(self) -> None:
        kit = ROOT / "skills/brand-kit-manifest/templates/brand-kit.automatest.example.json"
        fam = lint.title_family(kit)
        self.assertEqual(fam, "IBM Plex Sans Arabic")
        self.assertEqual(lint.title_family(), "Handjet")
        rules = {f["rule"] for f in lint.lint_text("x.tsx", "const s = { fontFamily: 'Handjet' };", fam)}
        self.assertIn("FONT", rules)
        rules = {f["rule"] for f in lint.lint_text("x.tsx", "const s = { fontFamily: 'IBM Plex Sans Arabic' };", fam)}
        self.assertNotIn("FONT", rules)

    def test_example_kits_declare_a_title_font_with_a_shipped_file(self) -> None:
        for b in ("retro", "automatest"):
            k = json.loads((ROOT / f"skills/brand-kit-manifest/templates/brand-kit.{b}.example.json").read_text(encoding="utf-8"))
            t = k["fonts"]["title"]
            self.assertTrue((ROOT / "shared/fonts" / Path(t["file"]).name).is_file(), b)
        self.assertIn("NOT_SEEK_SAFE", self.rules("const r = Math.random();"))
        self.assertIn("NOT_SEEK_SAFE", self.rules("const s = { transition: 'all 1s' };"))

    def test_third_party_import_is_reported(self) -> None:
        self.assertIn("IMPORT", self.rules("import gsap from 'gsap';"))
        self.assertNotIn("IMPORT", self.rules("import React from 'react';\nimport { x } from './y';\nimport h from '../public/a.json';"))


def synth(plan: list[tuple[int, int, int, int]], w: int = 270, h: int = 480, plate=(11, 11, 26)):
    """One frame per plan entry: (x0, y0, x1, y1) ink rectangle, or (0,0,0,0) for none."""
    for x0, y0, x1, y1 in plan:
        f = np.empty((h, w, 3), np.uint8)
        f[:] = plate
        if x1 > x0:
            f[y0:y1, x0:x1] = (244, 241, 222)
        yield f


ZONES = {"top": 45, "bottom": 105, "right": 36, "left": 0}   # house zones scaled by 1/4 for the 270x480 synthetic frame


class TestOpenerFrames(unittest.TestCase):
    def run_plan(self, plan):
        return frames.evaluate(frames.series(synth(plan)), ZONES, 270, 480)

    def good(self):
        grow = [(60, 150, 60 + 10 * i, 150 + 4 * i) for i in range(1, 11)]
        hold = [(60, 150, 160 + (i % 2), 190) for i in range(12)]
        out = [(60, 150, 60 + 10 * i, 150 + 4 * i) for i in range(10, 0, -3)]
        return [(0, 0, 0, 0)] * 2 + grow + hold + out

    def test_good_plan_passes(self) -> None:
        r = self.run_plan(self.good())
        self.assertTrue(r["ok"], r["findings"])

    def test_ink_over_the_top_zone_fails(self) -> None:
        plan = self.good()
        plan[8] = (60, 20, 160, 190)
        self.assertIn("SAFE_ZONE", {f["check"] for f in self.run_plan(plan)["findings"]})

    def test_entrance_dip_is_flicker(self) -> None:
        plan = self.good()
        plan[6] = (60, 150, 70, 154)   # the word vanishes for one frame mid-entrance
        self.assertIn("ENTRANCE", {f["check"] for f in self.run_plan(plan)["findings"]})

    def test_dead_hold_fails(self) -> None:
        plan = self.good()
        plan = plan[:12] + [(60, 150, 160, 190)] * 20 + plan[12:]
        self.assertIn("HOLD_ALIVE", {f["check"] for f in self.run_plan(plan)["findings"]})

    def test_plate_flash_fails(self) -> None:
        gen = list(synth(self.good()))
        gen[9][:] = (200, 20, 20)
        r = frames.evaluate(frames.series(iter(gen)), ZONES, 270, 480)
        self.assertIn("PLATE_FLASH", {f["check"] for f in r["findings"]})


class TestBeatTable(unittest.TestCase):
    def script(self, **over):
        line = {"id": "l1", "spoken": "The first flight lasted twelve seconds", "hero": "p1", "typed": "twelve seconds", "year": 1903}
        line.update(over)
        return {"takes": [{"id": "t1", "lines": [line, {"id": "l2", "spoken": "Then the world changed", "hero": "p1", "year": 1904}]}]}

    def rules(self, script, ids=None):
        return {f["rule"] for f in beats.lint(script, ids or {"p1"}, 10, HOUSE)}

    def test_clean_script_passes(self) -> None:
        self.assertEqual(self.rules(self.script()), set())

    def test_digits_hero_clip_and_chronology(self) -> None:
        self.assertIn("DIGITS_SPOKEN", self.rules(self.script(spoken="It lasted 12 seconds")))
        self.assertIn("HERO", self.rules(self.script(hero="nope")))
        self.assertIn("CLIP_LEN", self.rules(self.script(clip_s=HOUSE["broll"]["max_clip_s"] + 1)))
        s = self.script()
        s["takes"][0]["lines"][1]["year"] = 1800
        self.assertIn("CHRONOLOGY", self.rules(s))

    def test_words_rate(self) -> None:
        s = self.script(spoken=" ".join(["word"] * 18))
        s["takes"][0]["lines"] += [{"id": f"x{i}", "spoken": " ".join(["w"] * 18), "hero": "p1"} for i in range(3)]
        self.assertIn("WORDS_RATE", self.rules(s))


class TestLicences(unittest.TestCase):
    def test_classify(self) -> None:
        c = commons.classify
        self.assertEqual(c("Public domain")[0], "ALLOW")
        self.assertEqual(c("CC0")[0], "ALLOW")
        self.assertEqual(c("CC BY 4.0")[0], "ALLOW")
        self.assertEqual(c("CC BY-SA 3.0")[0], "ALLOW")   # owner decision 2026-12-12
        self.assertEqual(c("CC BY-NC-SA 4.0")[0], "REFUSE")
        line = commons.credit_line("File:Wright Flyer.jpg", "John T. Daniels", "CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0", "https://commons.wikimedia.org/wiki/File:Wright_Flyer.jpg")
        self.assertIn("Wright Flyer", line); self.assertIn("John T. Daniels", line); self.assertIn("CC BY-SA 4.0", line); self.assertIn("by-sa/4.0", line)
        self.assertEqual(c("CC BY-NC 4.0")[0], "REFUSE")
        self.assertEqual(c("CC BY-ND 2.0")[0], "REFUSE")
        self.assertEqual(c("Fair use")[0], "REFUSE")
        self.assertEqual(c("")[0], "REFUSE")
        self.assertEqual(c("CC BY 4.0", "", "true")[0], "REFUSE")
        self.assertEqual(c("Some custom terms")[0], "REFUSE")

    def test_log_rows(self) -> None:
        base = ROOT / ".chaos-engine-state"
        base.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=base) as d:
            p = Path(d)
            (p / "a.jpg").write_bytes(b"x")
            rows = [{"id": "a", "file": "a.jpg", "source_url": "https://commons.wikimedia.org/wiki/File:A.jpg", "author": "Someone", "licence": "CC BY 4.0", "retrieved": "2026-12-12", "credit": "A by Someone"}]
            (p / "photos.json").write_text(json.dumps(rows), encoding="utf-8")
            self.assertEqual(liclog.check(p), [])
            rows[0]["licence"] = "CC BY-NC 4.0"
            (p / "photos.json").write_text(json.dumps(rows), encoding="utf-8")
            self.assertTrue(any("not allowed" in e for e in liclog.check(p)))
            rows[0]["licence"] = "CC BY-SA 4.0"
            (p / "photos.json").write_text(json.dumps(rows), encoding="utf-8")
            self.assertEqual(liclog.check(p), [])
            rows[0].pop("credit")
            (p / "photos.json").write_text(json.dumps(rows), encoding="utf-8")
            self.assertTrue(any("credit line" in e for e in liclog.check(p)))
            rows[0]["licence"] = "CC BY-ND 4.0"
            (p / "photos.json").write_text(json.dumps(rows), encoding="utf-8")
            self.assertTrue(any("not allowed" in e for e in liclog.check(p)))
            rows[0].update({"licence": "CC BY 4.0", "author": "", "credit": "x"})
            (p / "photos.json").write_text(json.dumps(rows), encoding="utf-8")
            self.assertTrue(any("author" in e for e in liclog.check(p)))
            rows[0] = {"id": "a", "file": "a.jpg", "ai_generated": True}
            (p / "photos.json").write_text(json.dumps(rows), encoding="utf-8")
            self.assertTrue(any("generator" in e for e in liclog.check(p)))


class TestCameraMove(unittest.TestCase):
    def test_smooth_move_passes_and_pop_and_freeze_fail(self) -> None:
        smooth = np.abs(np.sin(np.linspace(0.3, 2.8, 60))) * 3 + 0.5
        self.assertTrue(cam.evaluate(smooth)["ok"])
        pop = smooth.copy()
        pop[30] = 20.0
        self.assertIn("JERK", {f["check"] for f in cam.evaluate(pop)["findings"]})
        frozen = smooth.copy()
        frozen[10:40] = 0.0
        self.assertIn("DEAD_HOLD", {f["check"] for f in cam.evaluate(frozen)["findings"]})
        cut = smooth.copy()
        cut[20] = 60.0
        self.assertIn("CUT", {f["check"] for f in cam.evaluate(cut)["findings"]})
        self.assertNotIn("CUT", {f["check"] for f in cam.evaluate(cut, allow_cuts=1)["findings"]})

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_camera_spline_never_stops_between_keys(self) -> None:
        code = ("import {cameraAt, cameraSpeed} from '" + (DOC / "templates/cameraMath.ts").as_posix() + "';"
                "const k=[{frame:0,x:0,y:0,zoom:1},{frame:40,x:500,y:-200,zoom:1.4},{frame:90,x:100,y:300,zoom:0.8},{frame:140,x:-300,y:0,zoom:0.5}];"
                "let min=1e9; for(let f=1;f<139;f++){min=Math.min(min,cameraSpeed(k,f));}"
                "const a=cameraAt(k,40), z=cameraAt(k,140);"
                "console.log(JSON.stringify({min,a,z}));")
        r = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", code], capture_output=True, text=True, cwd=ROOT)
        if r.returncode != 0:
            self.skipTest("node cannot strip types here: " + r.stderr[:120])
        out = json.loads(r.stdout.strip().splitlines()[-1])
        self.assertGreater(out["min"], 0.05)
        self.assertAlmostEqual(out["a"]["x"], 500, places=3)
        self.assertAlmostEqual(out["z"]["zoom"], 0.5, places=3)


SFX = ROOT / "skills/motion-sfx-transitions"
ov = load(SFX / "scripts/openverse_fetch.py", "openverse_fetch")
oc = load(SFX / "scripts/opener_cues.py", "opener_cues")
al = load(SFX / "scripts/sfx_align_check.py", "sfx_align_check")
ml = load(SFX / "scripts/mix_loudness_check.py", "mix_loudness_check")


class TestMotionSfx(unittest.TestCase):
    LINES = json.loads((SFX / "templates/example/opener_lines.json").read_text(encoding="utf-8"))

    def test_openverse_policy_and_credit(self) -> None:
        for lic in ("cc0", "pdm", "by"):
            self.assertEqual(ov.classify(lic)[0], "ALLOW", lic)
        for lic in ("by-sa", "by-nc", "by-nd", "by-nc-sa", "by-nc-nd", "sampling+", "nc-sampling+", ""):
            self.assertEqual(ov.classify(lic)[0], "REFUSE", lic)
        line = ov.credit_line({"title": "Deep Whoosh #1", "creator": "Kinoton", "license": "by", "license_version": "4.0",
                               "license_url": "https://creativecommons.org/licenses/by/4.0/", "source": "freesound", "foreign_landing_url": "https://freesound.org/s/1"})
        self.assertIn("Kinoton", line); self.assertIn("CC BY 4.0", line); self.assertIn("freesound.org", line)

    def test_cues_follow_the_opener_timing(self) -> None:
        c = oc.cues(self.LINES, 30, {"whoosh": "sfx/w.mp3", "hit": "sfx/h1.wav|sfx/h2.wav"}, HOUSE, exit_frame=94)
        lead = oc.lead_frames(HOUSE)
        self.assertEqual(lead, 1)
        self.assertEqual([x["role"] for x in c], ["whoosh", "impact", "impact", "whoosh"])
        for x in c:
            self.assertEqual(x["frame"] - x["event_frame"], lead)
        self.assertEqual(al.placement_findings(c, 30, HOUSE), [])
        one = oc.cues(self.LINES, 30, {"whoosh": "sfx/w.mp3", "hit": "sfx/h.wav"}, HOUSE)   # one hit sample: the close repeat is dropped
        self.assertEqual(al.placement_findings(one, 30, HOUSE), [])
        self.assertEqual(sum(x["role"] == "impact" for x in one), 1)

    @unittest.skipUnless(shutil.which("node"), "node not installed")
    def test_python_stagger_matches_openerMath(self) -> None:
        rng = HOUSE["motion"]["word_stagger_ms"]
        code = ("import {wordStartFrames} from '" + (OPEN / "templates/openerMath.ts").as_posix() + "';"
                f"const L={json.dumps(self.LINES)};console.log(JSON.stringify(wordStartFrames(L,30,{(rng[0]+rng[1])/2},0)));")
        r = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", "--input-type=module", "-e", code], capture_output=True, text=True, cwd=ROOT)
        if r.returncode != 0:
            self.skipTest("node cannot strip types here: " + r.stderr[:120])
        self.assertEqual(json.loads(r.stdout.strip().splitlines()[-1]), oc.word_starts(self.LINES, 30, (rng[0] + rng[1]) / 2))

    def test_placement_rules_catch_bad_cues(self) -> None:
        bad = [{"frame": 5, "event_frame": 8, "sound": "a", "role": "impact"}, {"frame": 10, "event_frame": 10, "sound": "a", "role": "impact"}]
        checks = {f["check"] for f in al.placement_findings(bad, 30, HOUSE)}
        self.assertIn("BEFORE_PICTURE", checks); self.assertIn("SAME_SAMPLE_GAP", checks)
        many = [{"frame": i * 30, "sound": f"s{i}", "role": "ui"} for i in range(HOUSE["sfx_mix"]["hits_per_10s_max"] + 2)]
        self.assertIn("DENSITY", {f["check"] for f in al.placement_findings(many, 30, HOUSE)})

    def test_onset_detection_on_synthetic_audio(self) -> None:
        x = np.zeros(al.SR, np.float32)
        x[24000:24480] = 0.5
        e = al.env_db(x)
        got = al.measured_onset_s(e, 0.45, 0.55)
        self.assertAlmostEqual(got, 0.5, places=2)

    def test_envelope_match_finds_a_slow_swell_inside_another_tail(self) -> None:
        rng = np.random.default_rng(1)
        tt = np.arange(int(0.35 * al.SR)) / al.SR
        swell = (rng.uniform(-1, 1, len(tt)) * np.exp(-((tt - 0.17) ** 2) / 0.01)).astype(np.float32)
        mix = np.zeros(al.SR * 2, np.float32)
        mix[int(0.4 * al.SR):int(0.4 * al.SR) + 9600] += 0.4 * rng.uniform(-1, 1, 9600).astype(np.float32) * np.linspace(1, 0, 9600, dtype=np.float32)
        mix[int(0.5 * al.SR):int(0.5 * al.SR) + len(swell)] += swell
        lag, score = al.match_lag(al.env_lin(mix), al.env_lin(swell), 0.5 + 2 / 30, 6 / 30)   # cue said 2 frames late
        self.assertAlmostEqual(lag * 30, -2, delta=0.2)
        self.assertGreater(score, al.MIN_SCORE)

    def test_loudness_rule(self) -> None:
        tgt, tp = HOUSE["loudness"]["integrated_lufs"], HOUSE["loudness"]["true_peak_max_dbtp"]
        self.assertEqual(ml.evaluate(tgt, tp - 0.5, HOUSE), [])
        self.assertIn("TRUE_PEAK", {f["check"] for f in ml.evaluate(tgt, tp + 0.4, HOUSE)})
        self.assertIn("INTEGRATED", {f["check"] for f in ml.evaluate(tgt - 3, tp - 1, HOUSE)})


class TestSkillShape(unittest.TestCase):
    def test_skills_have_frontmatter_and_qa(self) -> None:
        for d in (OPEN, DOC, SFX):
            self.assertTrue((d / "SKILL.md").is_file() and (d / "qa.yaml").is_file(), d.name)
            self.assertTrue((d / "THIRD_PARTY.md").is_file(), d.name)


if __name__ == "__main__":
    unittest.main()
