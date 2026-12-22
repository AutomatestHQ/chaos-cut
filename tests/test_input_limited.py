"""INPUT-LIMITED presenter framing gates (owner rule, the owner, 2026-12-13): a framing gate that fails because the SOURCE footage cannot satisfy it is a non-blocking
WARN carrying the numbers and shoot feedback; a fail our own processing caused, a source that can pass, or a missing proof still blocks. Thresholds unchanged.
numpy + bash only, a few seconds. Runs under unittest (CI) and pytest."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "skills/video-qa-gate/scripts"


def _load(name):
    sys.path.insert(0, str(QA)); sys.path.insert(0, str(ROOT / "shared/scripts"))
    spec = importlib.util.spec_from_file_location(name, QA / f"{name}.py")
    mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod); return mod


SF = _load("source_feasibility")
IL = _load("input_limited")
HS = json.loads((ROOT / "shared/house-standards.json").read_text(encoding="utf-8"))
FPS, WIN, PANEL = 10, 6.0, 1060.0


def series(eye_fn, top_fn, cov_fn, secs=24):
    t = np.arange(int(secs * FPS)) / FPS
    return eye_fn(t), top_fn(t), cov_fn(t)


def report(feasible, window_s=6.0, check="headroom"):
    checks = {k: {"feasible": True, "windows_checked": 5, "best_window": {}} for k in IL.CHECKS}
    checks[check] = {"feasible": feasible, "windows_checked": 5, "best_window": {"eye_px": [353, 479], "frames_outside_band": 60}}
    return {"schema": IL.SCHEMA, "source": "take.mp4", "window_s": window_s, "checks": checks, "feedback": [f"{check}: film further back and keep the head still"]}


PLAN = {"presenter": [{"t0": 2.0, "t1": 4.0}, {"t0": 4.0, "t1": 6.0}, {"t0": 6.0, "t1": 8.0}]}
HEAD_OUT = json.dumps({"frames_checked": 60, "failed_frames": 20, "failures": [{"frame": 93, "layout": "split", "why": "eye line too low", "eye_frac": 0.43, "max_frac": 0.42}]})
JIT_OUT = json.dumps({"max_vertical_jitter_px": 6.5, "limit_px": 6.0})
ALPHA_OUT = json.dumps({"alpha_frames": 330, "final_frames": 330, "presenter_pct": 100.0, "need_pct": 95.0,
                        "alignment": {"aligned": False, "frames_judged": 60, "misaligned_pct": 95.0, "reasons": {"coverage": 57, "top_ratio": 0}, "sample": [{"frame": 90, "why": ["face box coverage 0.942 < 0.95"]}]}})


class Scan(unittest.TestCase):
    def test_restless_head_is_infeasible_for_headroom(self):
        # the eye line moves 127 px (the band is 95 px wide) in every window: a nod-heavy take
        eye, top, cov = series(lambda t: 410 + 63 * np.sin(t * 1.3), lambda t: 80 + 0 * t, lambda t: 0.99 + 0 * t)
        r = SF.scan_series(eye, top, cov, FPS, WIN, PANEL)
        self.assertFalse(r["headroom"]["feasible"])
        self.assertGreater(r["headroom"]["best_window"]["frames_outside_band"], 0)

    def test_steady_head_is_feasible(self):
        eye, top, cov = series(lambda t: 410 + 3 * np.sin(t), lambda t: 60 + 0 * t, lambda t: 0.99 + 0 * t)
        r = SF.scan_series(eye, top, cov, FPS, WIN, PANEL)
        self.assertTrue(all(v["feasible"] for v in r.values()), r)

    def test_a_calm_stretch_inside_a_restless_take_makes_it_feasible(self):
        # only seconds 10-18 are calm: a 6 s window exists, so the gate fail would be ours, not the footage's
        eye, top, cov = series(lambda t: np.where((t > 10) & (t < 18), 410, 410 + 70 * np.sin(t * 2.1)), lambda t: 60 + 0 * t, lambda t: 0.99 + 0 * t, secs=40)
        self.assertTrue(SF.scan_series(eye, top, cov, FPS, WIN, PANEL)["headroom"]["feasible"])

    def test_a_constant_upward_shift_counts_as_allowed_reframing(self):
        # hair top 120 px: the eye line (500 px) is too low, but moving the crop up 80 px puts both in band
        eye, top, cov = series(lambda t: 500 + 0 * t, lambda t: 120 + 0 * t, lambda t: 0.99 + 0 * t)
        r = SF.scan_series(eye, top, cov, FPS, WIN, PANEL)
        self.assertTrue(r["headroom"]["feasible"]); self.assertGreater(r["headroom"]["best_window"]["shift_range_px"][1], 0)

    def test_jitter_and_coverage_are_judged_per_window(self):
        eye, top, cov = series(lambda t: 410 + 0 * t, lambda t: 80 + 12 * (np.arange(len(t)) % 15 < 2), lambda t: 0.90 + 0 * t)
        r = SF.scan_series(eye, top, cov, FPS, WIN, PANEL)
        self.assertFalse(r["framing_stability"]["feasible"]); self.assertFalse(r["alpha_vs_render"]["feasible"])
        self.assertEqual(r["alpha_vs_render"]["best_window"]["misaligned_pct"], 100.0)

    def test_thresholds_come_from_the_house_file_unchanged(self):
        b = SF.bands(PANEL)
        self.assertEqual(b["jitter_max"], 6.0); self.assertEqual(b["cov_min"], 0.95); self.assertEqual(b["fail_pct_max"], 10)
        self.assertAlmostEqual(b["eye_min"] / PANEL, 0.33); self.assertAlmostEqual(b["eye_max"] / PANEL, 0.42); self.assertAlmostEqual(b["head_min"] / PANEL, 0.04)


class Decide(unittest.TestCase):
    def d(self, check, rep, out, plan=PLAN):
        return IL.decide(check, rep, plan, out)

    def test_input_limited_when_proven_and_only_the_framing_failed(self):
        for check, out in (("headroom", HEAD_OUT), ("framing_stability", JIT_OUT), ("alpha_vs_render", ALPHA_OUT)):
            ok, msg = self.d(check, report(False, check=check), out)
            self.assertTrue(ok, (check, msg)); self.assertIn("film further back", msg)

    def test_a_feasible_source_still_fails(self):
        for check, out in (("headroom", HEAD_OUT), ("framing_stability", JIT_OUT), ("alpha_vs_render", ALPHA_OUT)):
            ok, msg = self.d(check, report(True, check=check), out)
            self.assertFalse(ok); self.assertIn("ours to fix", msg)

    def test_no_report_or_a_bad_report_fails(self):
        self.assertFalse(self.d("headroom", None, HEAD_OUT)[0])
        self.assertFalse(self.d("headroom", {"schema": "other"}, HEAD_OUT)[0])
        self.assertFalse(self.d("headroom", {"schema": IL.SCHEMA, "checks": {}}, HEAD_OUT)[0])

    def test_a_scan_shorter_than_the_presenter_run_does_not_prove_it(self):
        ok, msg = self.d("headroom", report(False, window_s=4.0), HEAD_OUT)   # the plan has 6 s of back-to-back presenter
        self.assertFalse(ok); self.assertIn("needs 6.00 s", msg)

    def test_pipeline_failures_always_block(self):
        rep = lambda c: report(False, check=c)
        bad_head = json.dumps({"failures": [{"frame": None, "why": "face not found on 40% of presenter frames"}]})
        self.assertFalse(self.d("headroom", rep("headroom"), bad_head)[0])
        self.assertFalse(self.d("headroom", rep("headroom"), json.dumps({"error": "decode"}))[0])
        self.assertFalse(self.d("headroom", rep("headroom"), "crashed")[0])
        for patch in ({"final_frames": 329}, {"presenter_pct": 60.0}):
            self.assertFalse(self.d("alpha_vs_render", rep("alpha_vs_render"), json.dumps({**json.loads(ALPHA_OUT), **patch}))[0], patch)
        j = json.loads(ALPHA_OUT); j["alignment"]["reasons"] = {"coverage": 40, "top_ratio": 20}      # 20 of 60 judged frames: the pipeline alone fails the gate
        ok, msg = self.d("alpha_vs_render", rep("alpha_vs_render"), json.dumps(j))
        self.assertFalse(ok); self.assertIn("vertical alpha misalignment", msg)
        j["alignment"]["reasons"] = {"coverage": 57, "other": 1}
        self.assertFalse(self.d("alpha_vs_render", rep("alpha_vs_render"), json.dumps(j))[0])
        del j["alignment"]["frames_judged"]; j["alignment"]["reasons"] = {"coverage": 57, "top_ratio": 0}
        self.assertFalse(self.d("alpha_vs_render", rep("alpha_vs_render"), json.dumps(j))[0])
        self.assertFalse(self.d("face_keepout", rep("headroom"), HEAD_OUT)[0])

    def test_a_few_vertical_misalignment_frames_within_the_threshold_do_not_hide_a_coverage_failure_as_ours(self):
        j = json.loads(ALPHA_OUT); j["alignment"]["reasons"] = {"coverage": 57, "top_ratio": 4}     # 4 of 60 = 6.7 % <= frames_fail_pct_max (10): the real v3 take
        ok, msg = self.d("alpha_vs_render", report(False, check="alpha_vs_render"), json.dumps(j))
        self.assertTrue(ok, msg)
        j["alignment"]["reasons"] = {"coverage": 0, "top_ratio": 4}
        self.assertFalse(self.d("alpha_vs_render", report(False, check="alpha_vs_render"), json.dumps(j))[0])

    def test_longest_presenter_run(self):
        self.assertAlmostEqual(IL.longest_presenter_window(PLAN), 6.0)
        self.assertAlmostEqual(IL.longest_presenter_window({"presenter": [{"t0": 1, "t1": 2}, {"t0": 5, "t1": 8}]}), 3.0)
        self.assertIsNone(IL.longest_presenter_window({"presenter": []}))


GLUE = r'''
HERE="%(here)s"; fail=0
chk(){ if [ "$2" = ok ]; then echo "PASS $1"; else echo "FAIL $1 ($3)"; fail=1; fi; }
. "$HERE/input_limited.sh"
export GATE_OUT=%(out)s
pyl %(name)s "framing detail" bash -c 'printf "%%s\n" "$GATE_OUT"; exit %(rc)d'
echo "fail=$fail"
'''


class GateGlue(unittest.TestCase):
    """The shell side qa_gate.sh uses: the exit-code effect of a failed framing gate."""

    def run_glue(self, name, out, rc=1, rep=None, plan=PLAN):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); env = {"PATH": "/usr/bin:/bin:/usr/local/bin"}
            if rep is not None:
                (td / "rep.json").write_text(json.dumps(rep)); env["SOURCE_FEASIBILITY_JSON"] = str(td / "rep.json")
            (td / "plan.json").write_text(json.dumps(plan)); env["PLAN_JSON"] = str(td / "plan.json")
            script = GLUE % {"here": str(QA), "out": json.dumps(out), "name": name, "rc": rc}
            p = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env)
            return p.stdout + p.stderr

    def test_input_limited_warns_and_does_not_fail(self):
        for name, out in (("headroom", HEAD_OUT), ("framing_stability", JIT_OUT), ("alpha_vs_render", ALPHA_OUT)):
            o = self.run_glue(name, out, rep=report(False, check=name))
            self.assertIn(f"WARN INPUT-LIMITED {name}", o, o); self.assertIn("fail=0", o, o); self.assertNotIn("FAIL", o)
            self.assertIn("INPUT-LIMITED " + name + ":", o); self.assertIn("film further back", o)       # shoot feedback
            self.assertIn("max_vertical_jitter_px" if name == "framing_stability" else '"', o)             # the measured numbers stay visible

    def test_feasible_source_pipeline_fail_and_missing_report_still_fail(self):
        for name, out, rep in (("headroom", HEAD_OUT, report(True)), ("headroom", HEAD_OUT, None), ("alpha_vs_render", ALPHA_OUT, report(True, check="alpha_vs_render")),
                               ("framing_stability", JIT_OUT, None), ("headroom", json.dumps({"failures": [{"frame": None, "why": "x"}]}), report(False))):
            o = self.run_glue(name, out, rep=rep)
            self.assertIn(f"FAIL {name}", o, o); self.assertIn("fail=1", o, o); self.assertNotIn("WARN INPUT-LIMITED", o)

    def test_a_pass_and_a_crash_are_untouched(self):
        self.assertIn("PASS headroom", self.run_glue("headroom", JIT_OUT, rc=0, rep=report(False))); 
        o = self.run_glue("headroom", "boom", rc=2, rep=report(False))
        self.assertIn("FAIL headroom (check crashed or bad input (exit 2))", o); self.assertIn("fail=1", o)


class Wiring(unittest.TestCase):
    def test_qa_gate_routes_only_the_three_framing_gates(self):
        s = (QA / "qa_gate.sh").read_text(encoding="utf-8")
        self.assertIn('. "$HERE/input_limited.sh"', s)
        self.assertRegex(s, r"pyl alpha_vs_render ")
        self.assertRegex(s, r"pyl framing_stability ")
        self.assertRegex(s, r'1\) inlim headroom ')
        for other in ("face_keepout", "split_headroom", "caption_contrast", "matte_flicker", "text_alignment"):
            self.assertNotRegex(s, rf"(pyl|inlim) {other}\b")

    def test_house_rule_is_recorded_with_the_decision(self):
        r = HS["input_limited"]
        self.assertEqual(r["applies_to"], ["headroom", "framing_stability", "alpha_vs_render"]); self.assertIn("2026-12-13", r["decided"]); self.assertIn("the owner", r["decided"])
        self.assertIn("2026-12-13", (ROOT / "skills/video-qa-gate/SKILL.md").read_text(encoding="utf-8"))

    def test_alpha_check_classifies_the_reason(self):
        s = (QA / "alpha_check.py").read_text(encoding="utf-8")
        self.assertIn('"reasons": reasons', s); self.assertIn('reasons["top_ratio"] += 1', s)


PIN = {"schema": "retro.source_window_pin.v1", "source": "take.mp4", "start_s": 24.15, "end_s": 30.15, "pinned_by": "owner", "reason": "content"}


def pinned_report(feasible, check="headroom", start=24.15, end=30.15):
    r = report(feasible, check=check)
    r["scope"] = "pinned_window"; r["pinned_window"] = {"source": "take.mp4", "start_s": start, "end_s": end, "pinned_by": "owner", "reason": "content"}
    r["feedback"] = ["%s: film further back and keep the head still" % check]
    return r


class PinnedWindow(unittest.TestCase):
    """Decision 2026-12-13 05:47: when the source window is fixed for content by an owner or editorial pin, feasibility is measured over that window."""

    def test_pinned_window_that_cannot_pass_is_input_limited_and_says_it_was_pinned(self):
        for check, out in (("headroom", HEAD_OUT), ("framing_stability", JIT_OUT), ("alpha_vs_render", ALPHA_OUT)):
            ok, msg = IL.decide(check, pinned_report(False, check), PLAN, out, PIN)
            self.assertTrue(ok, (check, msg))
            self.assertIn("pinned for content", msg); self.assertIn("owner: content", msg); self.assertIn("film further back", msg)

    def test_pinned_window_that_can_pass_still_fails(self):
        ok, msg = IL.decide("headroom", pinned_report(True), PLAN, HEAD_OUT, PIN)
        self.assertFalse(ok); self.assertIn("pinned source window", msg)

    def test_unpinned_keeps_the_whole_take_scan(self):
        self.assertTrue(IL.decide("headroom", report(False), PLAN, HEAD_OUT)[0])            # whole-take report, no pin: as before
        self.assertFalse(IL.decide("headroom", report(True), PLAN, HEAD_OUT)[0])
        ok, msg = IL.decide("headroom", pinned_report(False), PLAN, HEAD_OUT)               # a pinned report without a recorded pin proves nothing
        self.assertFalse(ok); self.assertIn("no owner or editorial content pin", msg)

    def test_a_pin_needs_the_matching_pinned_scan(self):
        self.assertFalse(IL.decide("headroom", report(False), PLAN, HEAD_OUT, PIN)[0])                       # whole-take report while a pin is recorded
        self.assertFalse(IL.decide("headroom", pinned_report(False, start=10.0, end=16.0), PLAN, HEAD_OUT, PIN)[0])   # another window
        self.assertFalse(IL.decide("headroom", pinned_report(False), PLAN, HEAD_OUT, {**PIN, "pinned_by": ""})[0])
        self.assertFalse(IL.decide("headroom", pinned_report(False), PLAN, HEAD_OUT, {**PIN, "schema": "x"})[0])
        self.assertFalse(IL.decide("headroom", pinned_report(False), PLAN, HEAD_OUT, {**PIN, "source": "other.mp4"})[0])

    def test_pipeline_failures_still_block_in_a_pinned_window(self):
        rep = lambda c: pinned_report(False, c)
        self.assertFalse(IL.decide("headroom", rep("headroom"), PLAN, json.dumps({"failures": [{"frame": None, "why": "face not found on 40% of presenter frames"}]}), PIN)[0])
        self.assertFalse(IL.decide("headroom", rep("headroom"), PLAN, "crashed", PIN)[0])
        for patch in ({"final_frames": 329}, {"presenter_pct": 60.0}):
            self.assertFalse(IL.decide("alpha_vs_render", rep("alpha_vs_render"), PLAN, json.dumps({**json.loads(ALPHA_OUT), **patch}), PIN)[0], patch)
        j = json.loads(ALPHA_OUT); j["alignment"]["reasons"] = {"coverage": 40, "top_ratio": 20}
        self.assertFalse(IL.decide("alpha_vs_render", rep("alpha_vs_render"), PLAN, json.dumps(j), PIN)[0])
        r = pinned_report(False); r["window_s"] = 4.0
        self.assertFalse(IL.decide("headroom", r, PLAN, HEAD_OUT, PIN)[0])

    def test_the_scan_is_limited_to_the_pinned_range(self):
        # seconds 0-24 restless, seconds 24-30 calm? build: restless everywhere except a calm stretch 10-18; the pinned range 24.15-30.15 is restless
        eye, top, cov = series(lambda t: np.where((t > 10) & (t < 18), 410, 410 + 70 * np.sin(t * 2.1)), lambda t: 60 + 0 * t, lambda t: 0.99 + 0 * t, secs=40)
        self.assertTrue(SF.scan_series(eye, top, cov, FPS, WIN, PANEL)["headroom"]["feasible"])
        r = SF.scan_series(eye, top, cov, FPS, WIN, PANEL, span=(24.15, 30.15))
        self.assertFalse(r["headroom"]["feasible"]); self.assertLessEqual(r["headroom"]["windows_checked"], 3)
        calm = SF.scan_series(eye, top, cov, FPS, WIN, PANEL, span=(10.5, 17.5))
        self.assertTrue(calm["headroom"]["feasible"])
        with self.assertRaises(ValueError):
            SF.scan_series(eye, top, cov, FPS, WIN, PANEL, span=(30.0, 31.0))     # too short for a 6 s window


class PinnedGlue(unittest.TestCase):
    def run_glue(self, name, out, rep, pin=None):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td); env = {"PATH": "/usr/bin:/bin:/usr/local/bin"}
            (td / "rep.json").write_text(json.dumps(rep)); env["SOURCE_FEASIBILITY_JSON"] = str(td / "rep.json")
            (td / "plan.json").write_text(json.dumps(PLAN)); env["PLAN_JSON"] = str(td / "plan.json")
            if pin is not None:
                (td / "pin.json").write_text(json.dumps(pin)); env["SOURCE_WINDOW_PIN_JSON"] = str(td / "pin.json")
            p = subprocess.run(["bash", "-c", GLUE % {"here": str(QA), "out": json.dumps(out), "name": name, "rc": 1}], capture_output=True, text=True, env=env)
            return p.stdout + p.stderr

    def test_pinned_warns_and_names_the_pin(self):
        o = self.run_glue("headroom", HEAD_OUT, pinned_report(False), PIN)
        self.assertIn("WARN INPUT-LIMITED headroom", o, o); self.assertIn("fail=0", o, o); self.assertIn("pinned for content", o); self.assertIn("film further back", o)

    def test_pinned_pipeline_fail_and_unrecorded_pin_still_fail(self):
        o = self.run_glue("headroom", json.dumps({"failures": [{"frame": None, "why": "x"}]}), pinned_report(False), PIN)
        self.assertIn("FAIL headroom", o, o); self.assertIn("fail=1", o, o)
        o = self.run_glue("headroom", HEAD_OUT, pinned_report(False))
        self.assertIn("FAIL headroom", o, o); self.assertIn("fail=1", o, o)
        o = self.run_glue("headroom", HEAD_OUT, pinned_report(True), PIN)
        self.assertIn("FAIL headroom", o, o)

    def test_spatial_translation_drift_is_never_input_limited(self):
        j = json.loads(ALPHA_OUT)
        j["alignment"]["reasons"] = {"coverage": 57, "top_ratio": 0, "translation_drift": 30}
        ok, msg = IL.decide("alpha_vs_render", report(False, check="alpha_vs_render"), PLAN, json.dumps(j))
        self.assertFalse(ok)
        self.assertIn("spatial translation drift", msg)
        self.assertIn('"translation_drift"', (QA / "alpha_check.py").read_text(encoding="utf-8"))

if __name__ == "__main__":
    unittest.main()
