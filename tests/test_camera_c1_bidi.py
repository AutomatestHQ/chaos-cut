#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""WS-CC-10d (#207): C1 camera math (TypeScript via Node type stripping) and BiDi anchor firewall lint."""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CAM_TS = ROOT / "skills/motion-compositing-and-joins/templates/camera_math.ts"
LINT_PY = ROOT / "skills/motion-compositing-and-joins/scripts/bidi_anchor_lint.py"
NODE = shutil.which("node")
REQUIRE = os.environ.get("REQUIRE_TOOLS") == "1"


def load_lint():
    spec = importlib.util.spec_from_file_location("bidi_anchor_lint", LINT_PY)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


bidi_lint = load_lint()


def run_node_ts(body: str) -> dict:
    if not NODE:
        if REQUIRE:
            raise AssertionError("node is required (REQUIRE_TOOLS=1)")
        raise unittest.SkipTest("node not installed")
    src = f'import * as cm from {json.dumps(CAM_TS.as_uri())};\n{body}\n'
    with tempfile.TemporaryDirectory() as d:
        script = Path(d) / "check.mjs"
        script.write_text(src, encoding="utf-8")
        proc = subprocess.run(
            [NODE, "--experimental-strip-types", "--no-warnings", str(script)],
            capture_output=True,
            text=True,
            check=True,
        )
    return json.loads(proc.stdout)


class TestCameraMathC1(unittest.TestCase):
    def test_settle_zero_overshoot_and_follow_targets(self) -> None:
        out = run_node_ts(
            """
            const h = 8;
            const samples = [];
            for (let df = -5; df <= 120; df++) samples.push(cm.settleCriticallyDamped(df, h));
            const follow = [];
            const targets = [{ at: 10, to: 100, h: 6 }, { at: 25, to: 40, h: 6 }];
            for (let f = 0; f <= 160; f++) follow.push(cm.followTargets(f, targets, 0));
            console.log(JSON.stringify({
              before: cm.settleCriticallyDamped(-1, h),
              atZero: cm.settleCriticallyDamped(0, h),
              atHalfLife: cm.settleCriticallyDamped(h, h),
              maxVal: Math.max(...samples),
              minDiff: Math.min(...samples.slice(1).map((v, i) => v - samples[i])),
              followBefore: follow[9],
              followEnd: follow[160],
              followFinite: follow.every(Number.isFinite),
            }));
            """
        )
        self.assertEqual(out["before"], 0)
        self.assertEqual(out["atZero"], 0)
        self.assertAlmostEqual(out["atHalfLife"], 0.5, places=5)
        self.assertLessEqual(out["maxVal"], 1.0)
        self.assertGreater(out["maxVal"], 0.999999)
        self.assertGreaterEqual(out["minDiff"], 0.0)
        self.assertEqual(out["followBefore"], 0)
        self.assertAlmostEqual(out["followEnd"], 40.0, places=4)
        self.assertTrue(out["followFinite"])

    def test_fritsch_carlson_monotonicity_and_c1_continuity(self) -> None:
        out = run_node_ts(
            """
            const mono = [{ t: 0, v: 0 }, { t: 10, v: 10 }, { t: 20, v: 11 }, { t: 30, v: 100 }, { t: 40, v: 100 }];
            const monoVals = [];
            for (let i = 0; i <= 400; i++) monoVals.push(cm.fritschCarlsonChain(mono, i * 0.1));

            const peak = [{ t: 0, v: 0 }, { t: 10, v: 50 }, { t: 20, v: 10 }, { t: 30, v: 60 }];
            const peakTangents = cm.fritschCarlsonTangents(peak);
            const eps = 1e-4;
            const dLeft = (cm.fritschCarlsonChain(peak, 10) - cm.fritschCarlsonChain(peak, 10 - eps)) / eps;
            const dRight = (cm.fritschCarlsonChain(peak, 10 + eps) - cm.fritschCarlsonChain(peak, 10)) / eps;
            const dLeft2 = (cm.fritschCarlsonChain(peak, 20) - cm.fritschCarlsonChain(peak, 20 - eps)) / eps;
            const dRight2 = (cm.fritschCarlsonChain(peak, 20 + eps) - cm.fritschCarlsonChain(peak, 20)) / eps;

            const seg1Vals = [];
            for (let i = 0; i <= 100; i++) seg1Vals.push(cm.fritschCarlsonChain(peak, i * 0.1));
            const seg2Vals = [];
            for (let i = 100; i <= 200; i++) seg2Vals.push(cm.fritschCarlsonChain(peak, i * 0.1));

            console.log(JSON.stringify({
              monoMinDiff: Math.min(...monoVals.slice(1).map((v, i) => v - monoVals[i])),
              monoMin: Math.min(...monoVals),
              monoMax: Math.max(...monoVals),
              peakTangents,
              c1Gap1: Math.abs(dLeft - dRight),
              c1Gap2: Math.abs(dLeft2 - dRight2),
              seg1Max: Math.max(...seg1Vals),
              seg2Min: Math.min(...seg2Vals),
            }));
            """
        )
        self.assertGreaterEqual(out["monoMinDiff"], -1e-12)
        self.assertGreaterEqual(out["monoMin"], 0.0)
        self.assertLessEqual(out["monoMax"], 100.0)
        self.assertEqual(out["peakTangents"][1], 0)
        self.assertEqual(out["peakTangents"][2], 0)
        self.assertLess(out["c1Gap1"], 1e-2)
        self.assertLess(out["c1Gap2"], 1e-2)
        self.assertLessEqual(out["seg1Max"], 50.0 + 1e-9)
        self.assertGreaterEqual(out["seg2Min"], 10.0 - 1e-9)

    def test_carry_cut_velocity_decay(self) -> None:
        out = run_node_ts(
            """
            const v0 = 24;
            const dur = 20;
            console.log(JSON.stringify({
              atZero: cm.carryCutVelocity(v0, 0, dur),
              atTau: cm.carryCutVelocity(v0, dur / 4, dur),
              atDur: cm.carryCutVelocity(v0, dur, dur),
              expectedTau: v0 * Math.exp(-1),
              expectedDur: v0 * Math.exp(-4),
            }));
            """
        )
        self.assertAlmostEqual(out["atZero"], 24.0, places=9)
        self.assertAlmostEqual(out["atTau"], out["expectedTau"], places=9)
        self.assertAlmostEqual(out["atDur"], out["expectedDur"], places=9)

    def test_live_non_harmonic_idle_30_vs_60_stillness_parity(self) -> None:
        out = run_node_ts(
            """
            function measure(fps, seconds) {
              const total = Math.round(fps * seconds);
              const budget = cm.stillnessBudgetFrames(fps);
              const thresholdPxPerS = 0.25;
              let maxRun = 0;
              let curRun = 0;
              let stillCount = 0;
              const dt = 1 / fps;
              for (let f = 1; f <= total; f++) {
                const a = cm.liveNonHarmonicIdle(f - 1, fps);
                const b = cm.liveNonHarmonicIdle(f, fps);
                const speed = Math.hypot(b.dx - a.dx, b.dy - a.dy) / dt;
                if (speed < thresholdPxPerS) {
                  curRun++;
                  stillCount++;
                  if (curRun > maxRun) maxRun = curRun;
                } else {
                  curRun = 0;
                }
              }
              return {
                budget,
                maxConsecutiveS: maxRun / fps,
                totalFrac: stillCount / total,
                atOneSec: cm.liveNonHarmonicIdle(fps, fps),
                atFiveSec: cm.liveNonHarmonicIdle(5 * fps, fps),
              };
            }
            console.log(JSON.stringify({
              fps30: measure(30, 30),
              fps60: measure(60, 30),
            }));
            """
        )
        f30, f60 = out["fps30"], out["fps60"]
        self.assertEqual(f30["budget"]["maxConsecutiveFrames"], 15)
        self.assertEqual(f60["budget"]["maxConsecutiveFrames"], 30)
        self.assertEqual(f30["budget"]["maxConsecutiveS"], f60["budget"]["maxConsecutiveS"])
        self.assertEqual(f30["budget"]["maxTotalFrac"], f60["budget"]["maxTotalFrac"])
        for k in ("dx", "dy", "scale", "logPush"):
            self.assertAlmostEqual(f30["atOneSec"][k], f60["atOneSec"][k], places=12)
            self.assertAlmostEqual(f30["atFiveSec"][k], f60["atFiveSec"][k], places=12)
        self.assertLessEqual(f30["maxConsecutiveS"], 0.50)
        self.assertLessEqual(f60["maxConsecutiveS"], 0.50)
        self.assertLessEqual(f30["totalFrac"], 0.15)
        self.assertLessEqual(f60["totalFrac"], 0.15)

    def test_power_law_stagger(self) -> None:
        out = run_node_ts(
            """
            const vals = [0, 1, 2, 3, 5, 10].map((i) => cm.powerLawStagger(i, 6));
            console.log(JSON.stringify({ vals }));
            """
        )
        expected = [round(6 * (i ** 0.82)) if i > 0 else 0 for i in (0, 1, 2, 3, 5, 10)]
        self.assertEqual(out["vals"], expected)

    def test_cursor_bow_lean_click_dip_and_phase_scaling(self) -> None:
        out = run_node_ts(
            """
            const spec30 = { from: { x: 0, y: 0 }, to: { x: 1000, y: 0 }, fps: 30, moveStartFrame: 0 };
            const spec60 = { from: { x: 0, y: 0 }, to: { x: 1000, y: 0 }, fps: 60, moveStartFrame: 0 };
            const shortSpec = { from: { x: 0, y: 0 }, to: { x: 100, y: 0 }, fps: 30, moveStartFrame: 0 };
            const mid30 = cm.cursorAt(6, spec30);
            const mid60 = cm.cursorAt(12, spec60);
            const shortMid = cm.cursorAt(6, shortSpec);
            const click30 = cm.cursorAt(12, spec30);
            const click60 = cm.cursorAt(24, spec60);
            const afterEnd30 = cm.cursorAt(44, spec30);
            console.log(JSON.stringify({
              ranges30: cm.cursorPhaseRanges(30),
              ranges60: cm.cursorPhaseRanges(60),
              mid30,
              mid60,
              shortMid,
              click30,
              click60,
              afterEnd30,
              joinsIsArray: Array.isArray(cm.JOINS),
            }));
            """
        )
        self.assertEqual(out["ranges30"]["before"], [8, 15])
        self.assertEqual(out["ranges30"]["during"], [1, 3])
        self.assertEqual(out["ranges30"]["after"], [20, 45])
        self.assertEqual(out["ranges60"]["before"], [16, 30])
        self.assertEqual(out["ranges60"]["during"], [2, 6])
        self.assertEqual(out["ranges60"]["after"], [40, 90])

        self.assertAlmostEqual(out["mid30"]["bowOffset"], 80.0, places=6)
        self.assertAlmostEqual(out["shortMid"]["bowOffset"], 12.0, places=6)
        self.assertAlmostEqual(out["mid30"]["bowOffset"], out["mid60"]["bowOffset"], places=6)
        self.assertAlmostEqual(out["mid30"]["leanDeg"], 8.0, places=6)
        self.assertAlmostEqual(out["mid30"]["leanDeg"], out["mid60"]["leanDeg"], places=6)
        self.assertLess(abs(out["shortMid"]["leanDeg"]), 8.0)

        for clk in (out["click30"], out["click60"]):
            self.assertEqual(clk["phase"], "during")
            self.assertTrue(clk["clickDip"])
            self.assertAlmostEqual(clk["cursorScale"], 0.84, places=9)
            self.assertAlmostEqual(clk["buttonScale"], 0.94, places=9)
            self.assertAlmostEqual(clk["buttonBrightness"], 1.15, places=9)

        self.assertEqual(out["afterEnd30"]["phase"], "idle")
        self.assertAlmostEqual(out["afterEnd30"]["buttonScale"], 1.0, places=9)
        self.assertAlmostEqual(out["afterEnd30"]["buttonBrightness"], 1.0, places=9)
        self.assertTrue(out["joinsIsArray"])

    def test_whitespace_isolated_arabic_token_ts_py_parity(self) -> None:
        cases = [
            ("مرحبا بالعالم", "مرحبا"),
            ("مرحبا بالعالم", "بالعالم"),
            ("مرحبا بالعالم", "العالم"),
            ("الكتابة", "كتاب"),
            ("عالم بالعالم", "عالم"),
            ("hello world", "hello"),
            ("مرحبا بالعالم", "مرحبا بالعالم"),
            ("مرحبا بالعالم", "غيرموجود"),
        ]
        out = run_node_ts(
            f"""
            const cases = {json.dumps(cases, ensure_ascii=False)};
            console.log(JSON.stringify({{
              results: cases.map(([text, tok]) => cm.isWhitespaceIsolatedArabicToken(text, tok)),
            }}));
            """
        )
        py_results = [bidi_lint.is_whitespace_isolated_arabic_token(t, tok) for t, tok in cases]
        self.assertEqual(py_results, [True, True, False, False, False, False, False, False])
        self.assertEqual(out["results"], py_results)


class TestBidiAnchorLint(unittest.TestCase):
    def rules(self, src: str) -> set[str]:
        return {f["rule"] for f in bidi_lint.lint_text("sample.tsx", src)}

    def test_rejects_per_glyph_arabic_split(self) -> None:
        for snippet in (
            'const chars = "مرحبا".split("");',
            "const chars = Array.from(arabicWord);",
            'const chars = [..."بالعالم"];',
            "const chars = title.split('');",
        ):
            self.assertIn("PER_GLYPH_ARABIC_SPLIT", self.rules(snippet), snippet)

    def test_rejects_arabic_tracking_split(self) -> None:
        for snippet in (
            'const style = { letterSpacing: "0.08em" }; const txt = "مرحبا";',
            'const style = { tracking: "0.1em" };',
            'const el = <span className="tracking-widest">مرحبا</span>;',
            '// RTL-SAFE\nconst style = { letterSpacing: "0.05em" }; const txt = "مرحبا";',
        ):
            self.assertIn("ARABIC_TRACKING_SPLIT", self.rules(snippet), snippet)

    def test_rejects_connected_form_arabic_shared_word_morph(self) -> None:
        for snippet in (
            '<SharedWord text="مرحبا بالعالم" anchor="العالم" />',
            '<SharedWord text="الكتابة" anchor="كتاب" />',
            'SharedWord({ text: "مرحبا بالعالم", morph: "عالم" });',
            '<SharedWord substring="كتب" />',
            'SharedWord("بالعالم", "العالم");',
        ):
            self.assertIn("ARABIC_SHARED_WORD_MORPH", self.rules(snippet), snippet)

    def test_rejects_arabic_opening_zoom_through(self) -> None:
        for snippet in (
            'const z = opening("م");',
            'const z = opening("مرحبا");',
            'const z = opening({ glyph: "و" });',
            'const z = opening("٠");',
            "const z = opening(arabicGlyph);",
        ):
            self.assertIn("ARABIC_OPENING_ZOOM_THROUGH", self.rules(snippet), snippet)

    def test_passes_whitespace_isolated_arabic_and_latin_opening(self) -> None:
        clean = """
        import { bidiRuns } from "./bidiRuns";
        const runs = bidiRuns(words);
        const arStyle = { letterSpacing: 0 };
        const enAnim = (w) => {
          if (w.lang === "en") {
            return Array.from(w.text);
          }
          return [w.text];
        };
        const a = <SharedWord text="مرحبا بالعالم" anchor="بالعالم" />;
        const b = <SharedWord text="مرحبا ChaosCut بالعالم" anchor="ChaosCut" />;
        const z1 = opening("O");
        const z2 = opening({ glyph: "2026" });
        """
        self.assertEqual(bidi_lint.lint_text("clean.tsx", clean), [])

    def test_cli_exit_codes_and_opener_lint_compatibility(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            bad = Path(d) / "bad.tsx"
            good = Path(d) / "good.tsx"
            bad.write_text('const x = opening("م");\n', encoding="utf-8")
            good.write_text(
                'import React from "react";\n'
                'const s = { fontFamily: TITLE_FONT, letterSpacing: 0 };\n'
                'const a = <SharedWord text="مرحبا بالعالم" anchor="مرحبا" />;\n'
                'const z = opening("O");\n',
                encoding="utf-8",
            )
            bad_buf = io.StringIO()
            with contextlib.redirect_stdout(bad_buf):
                self.assertEqual(bidi_lint.main([str(bad), "--json"]), 1)
            self.assertFalse(json.loads(bad_buf.getvalue())["ok"])

            good_buf = io.StringIO()
            with contextlib.redirect_stdout(good_buf):
                self.assertEqual(bidi_lint.main([str(good), "--json"]), 0)
            self.assertTrue(json.loads(good_buf.getvalue())["ok"])

            self.assertEqual(
                bidi_lint.lint_with_opener("good.tsx", good.read_text(encoding="utf-8")),
                [],
            )

    def test_shared_word_comma_in_quotes_cannot_bypass_arabic_morph_lint(self) -> None:
        self.assertIn("ARABIC_SHARED_WORD_MORPH", self.rules('SharedWord("hello, مرحبا بالعالم", "رحب")'))


if __name__ == "__main__":
    unittest.main()
