#!/usr/bin/env python3
"""input_limited.py decide CHECK --report REPORT.json [--plan PLAN.json] [--gate-output FILE|-]

Decides whether a FAILED presenter framing gate (CHECK = headroom, framing_stability or alpha_vs_render) is INPUT-LIMITED: the source footage cannot satisfy it, so the gate
reports a non-blocking WARN carrying the measured numbers and shoot feedback instead of a FAIL. Owner rule: the owner, 2026-12-13. Thresholds are never changed.

Exit 0 = input-limited (prints the shoot feedback), 1 = not input-limited (prints why: the FAIL stands), so ANY doubt is a FAIL. It is input-limited only when ALL hold:
  - the report is a source_feasibility.py report (schema retro.source_feasibility.v1) with checks[CHECK].feasible == false (no window of the take, with the allowed reframing, passes);
  - the report's window is at least as long as the longest contiguous presenter window of the plan (the scan asked the question this Short needs answered);
  - the gate's own output shows only the framing failure itself (eye line / headroom frames; vertical jitter; face-box coverage), never a missing frame, a frame-count mismatch,
    a missing presenter or a vertical alpha misalignment: those are our pipeline and always block."""
import argparse, json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402

SCHEMA = "retro.source_feasibility.v1"
CHECKS = ("headroom", "split_headroom", "framing_stability", "alpha_vs_render")


def last_json(text):
    for line in reversed((text or "").splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None


def longest_presenter_window(plan):
    """Longest run of back-to-back presenter windows in the plan, seconds (None when the plan has no presenter windows)."""
    wins = sorted((float(w["t0"]), float(w["t1"])) for w in (plan or {}).get("presenter", []))
    if not wins:
        return None
    best, cur = 0.0, 0.0; end = None
    for t0, t1 in wins:
        cur = (cur + t1 - t0) if (end is not None and abs(t0 - end) < 0.05) else (t1 - t0)
        end = t1; best = max(best, cur)
    return best


def _jitter_blocks_input_limited(j, jitter_report=None):
    """Return non-empty reason when processed-vs-raw jitter telemetry shows pipeline-injected shake (#150)."""
    import math

    cfg = house_standards.get("qa_thresholds.presenter_jitter_gate")
    if jitter_report is not None and not isinstance(jitter_report, dict):
        return "jitter_report is not a JSON object (fail-closed; never waived as INPUT-LIMITED)"
    if jitter_report is not None and jitter_report.get("ok") is not True:
        return "jitter_report does not report ok=true (fail-closed; never waived as INPUT-LIMITED)"
    for src_name, rec in (("gate_output", j), ("jitter_report", jitter_report)):
        if not isinstance(rec, dict):
            continue
        if "error" in rec:
            return f"jitter gate reported error in {src_name} (never waived as INPUT-LIMITED)"
        if rec.get("ok") is False:
            return f"jitter gate reported ok=false in {src_name} (never waived as INPUT-LIMITED)"
        if rec.get("pipeline_injected_jitter") is True:
            return f"pipeline-injected jitter detected in {src_name} (never waived as INPUT-LIMITED)"
        if rec.get("tripod_bypass_violated") is True:
            return f"tripod bypass violated in {src_name} (never waived as INPUT-LIMITED)"
        for key, lim_key in (
            ("shake_psd_ratio", "shake_psd_ratio_max"),
            ("acc_rms_ratio", "acc_rms_ratio_max"),
            ("vel_reversals_ratio", "vel_reversals_ratio_max"),
        ):
            val = rec.get(key)
            if val is not None:
                try:
                    fv = float(val)
                except (TypeError, ValueError):
                    return f"invalid {key} value in {src_name}"
                if not math.isfinite(fv) or fv > float(cfg[lim_key]):
                    return f"pipeline-injected jitter ({key}={val} > {cfg[lim_key]}) in {src_name}"
    return ""


def gate_failure_is_framing_only(check, out, report=None, jitter_report=None):
    """True when the gate's own JSON shows nothing but the source-framing failure."""
    j = last_json(out)
    if not isinstance(j, dict) or "error" in j:
        return False, "gate output has no measurement JSON (a crash or bad input blocks)"
    if check in ("headroom", "split_headroom"):
        fails = j.get("failures") or []
        if not fails or j.get("face_undetected_pct", 0) and j.get("face_undetected_pct", 0) > 10:
            return False, "no per-frame headroom/eye-line failures to attribute to the source"
        if any(f.get("frame") is None or not (str(f.get("why", "")).startswith("eye line") or str(f.get("why", "")).startswith("headroom")) for f in fails):
            return False, "a failure other than eye line or headroom"
        if any(str(f.get("why", "")).startswith("headroom above maximum") for f in fails):
            return False, "headroom above maximum is not a source-tightness limit"
        if j.get("source_cropped_frames") and any(str(f.get("why", "")).startswith("headroom") for f in fails):
            # Allow INPUT-LIMITED only when source_feasibility.json proves the unzoomed source hair_top_px already violates the floor
            checks_map = (report or {}).get("checks") or {}
            hr_chk = checks_map.get(check) or checks_map.get("headroom") or {}
            bw = hr_chk.get("best_window") or {}
            ht = bw.get("hair_top_px")
            floors = [float(f["min_px"]) for f in fails if f.get("min_px") is not None]
            if not floors and isinstance((report or {}).get("thresholds"), dict) and "head_min" in report["thresholds"]:
                floors = [float(report["thresholds"]["head_min"])]
            if (
                hr_chk.get("feasible") is False
                and isinstance(ht, (list, tuple))
                and len(ht) >= 1
                and floors
                and float(ht[0]) < min(floors)
            ):
                return True, ""
            return False, "source-cropped hair is a reshoot flag handled separately"
        return True, ""
    if check == "framing_stability":
        if "max_vertical_jitter_px" not in j or "limit_px" not in j:
            return False, "no jitter measurement"
        bad_jit = _jitter_blocks_input_limited(j, jitter_report=jitter_report)
        if bad_jit:
            return False, bad_jit
        return True, ""
    if check == "alpha_vs_render":
        al = j.get("alignment") or {}
        if j.get("alpha_frames") != j.get("final_frames"):
            return False, "alpha and final frame counts differ (pipeline)"
        if float(j.get("presenter_pct", 0)) < float(j.get("need_pct", 100)):
            return False, "presenter missing from the alpha in the plan's windows (pipeline)"
        if al.get("aligned") is not False:
            return False, "alignment not reported as failed"
        reasons = al.get("reasons") or {}
        judged = float(al.get("frames_judged") or 0)
        if not reasons or reasons.get("other", 0) or (set(reasons) - {"coverage", "top_ratio", "translation_drift"}) or judged <= 0:
            return False, "unclassified alignment failure (pipeline)"
        # a vertical alpha misalignment (top_ratio) or spatial translation drift is ours; it blocks when it alone would fail the gate (same frames_fail_pct_max, unchanged),
        # a few such frames next to a face-box coverage failure do not turn the coverage failure (the source's close, tilted face) into a pipeline one
        fail_max = float(house_standards.get("qa_thresholds.alpha_align.frames_fail_pct_max"))
        if 100.0 * float(reasons.get("translation_drift", 0)) / judged > fail_max:
            return False, "spatial translation drift between render and alpha (pipeline) on more than %g %% of the judged frames" % fail_max
        if 100.0 * float(reasons.get("top_ratio", 0)) / judged > fail_max:
            return False, "vertical alpha misalignment (pipeline) on more than %g %% of the judged frames" % fail_max
        if not reasons.get("coverage", 0):
            return False, "alignment failed for no face-box coverage reason"
        return True, ""
    return False, "unknown check"


PIN_SCHEMA = "retro.source_window_pin.v1"


def pin_check(report, pin):
    """None when the report's scope agrees with the recorded pin (or there is no pin and the report is a whole-take scan); otherwise why it does not (the FAIL stands).
    A pin is an owner or editorial record that the source window is fixed for content: {"schema": PIN_SCHEMA, "source", "start_s", "end_s", "pinned_by", "reason"[, "decided"]}."""
    scope = report.get("scope", "whole_take")
    if pin is None:
        return None if scope == "whole_take" else "the report is limited to a pinned window, but no owner or editorial content pin is recorded (pass SOURCE_WINDOW_PIN_JSON)"
    if not isinstance(pin, dict) or pin.get("schema") != PIN_SCHEMA:
        return "the recorded pin is not a %s record" % PIN_SCHEMA
    if not pin.get("pinned_by") or not pin.get("reason"):
        return "the recorded pin names no pinned_by or reason"
    try:
        if float(pin["end_s"]) <= float(pin["start_s"]):
            return "the recorded pin has an empty source range"
    except (KeyError, TypeError, ValueError):
        return "the recorded pin has no numeric start_s and end_s"
    if scope != "pinned_window":
        return "a content pin is recorded, but the report scans the whole take: scan the pinned window (source_feasibility.py --pin)"
    pw = report.get("pinned_window") or {}
    try:
        same = abs(float(pw["start_s"]) - float(pin["start_s"])) < 0.011 and abs(float(pw["end_s"]) - float(pin["end_s"])) < 0.011
    except (KeyError, TypeError, ValueError):
        same = False
    if not same:
        return "the report's pinned window is not the recorded pin"
    if pin.get("source") and pw.get("source") and os.path.basename(str(pin["source"])) != os.path.basename(str(pw["source"])):
        return "the report's pinned window is from another source than the recorded pin"
    return None


def decide(check, report, plan, gate_out, pin=None, jitter_report=None):
    if check not in CHECKS:
        return False, f"{check} is not a source-framing check"
    if not isinstance(report, dict) or report.get("schema") != SCHEMA:
        return False, "no valid source-feasibility report"
    bad = pin_check(report, pin)
    if bad:
        return False, bad
    pinned = pin is not None
    checks_map = report.get("checks") or {}
    c = checks_map.get(check) if check in checks_map else (checks_map.get("headroom") if check == "split_headroom" else None)
    if not isinstance(c, dict) or c.get("feasible") is not False:
        if pinned:
            return False, f"the source-feasibility scan does not prove {check} infeasible in the pinned source window (it can pass there: the fail is ours to fix)"
        return False, f"the source-feasibility scan does not prove {check} infeasible on this take (a window can pass: the fail is ours to fix)"
    need = longest_presenter_window(plan)
    if plan is not None and need is None:
        return False, "the plan has no presenter windows"
    _fps = float((plan or {}).get("fps") or report.get("fps") or 30.0)
    _frame_tol = 1.0 / max(1.0, _fps)
    if need is not None and float(report.get("window_s", 0)) + _frame_tol < need:
        return False, f"the scan asked for {report.get('window_s')} s windows but the Short needs {need:.2f} s of presenter (tolerance {_frame_tol:.3f} s)"
    ok, why = gate_failure_is_framing_only(check, gate_out, report=report, jitter_report=jitter_report)
    if not ok:
        return False, why
    fb = [l for l in report.get("feedback", []) if l.startswith(check.replace("framing_stability", "framing_stability"))] or report.get("feedback", [])
    bw = c.get("best_window", {})
    if pinned:
        return True, "the source window %s-%s s was pinned for content (%s: %s), and no %s s window of %s inside it passes (best window %s); shoot feedback: %s" % (
            pin["start_s"], pin["end_s"], pin["pinned_by"], pin["reason"], report.get("window_s"), check, json.dumps(bw, sort_keys=True), " ".join(fb))
    return True, "source %s, no %s s window of %s passes (best window %s); shoot feedback: %s" % (
        report.get("source", "?"), report.get("window_s"), check, json.dumps(bw, sort_keys=True), " ".join(fb))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0]); sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("decide"); d.add_argument("check"); d.add_argument("--report", required=True); d.add_argument("--plan"); d.add_argument("--gate-output", default="-")
    d.add_argument("--pin", help="owner/editorial content pin JSON (schema retro.source_window_pin.v1); default: SOURCE_WINDOW_PIN_JSON")
    d.add_argument("--jitter-json", help="jitter_gate.py JSON report (refuses INPUT-LIMITED waiver on pipeline-injected shake); default: JITTER_GATE_JSON")
    a = ap.parse_args(argv)
    try:
        report = json.load(open(a.report, encoding="utf-8"))
        plan = json.load(open(a.plan, encoding="utf-8")) if a.plan else None
        pf = a.pin or os.environ.get("SOURCE_WINDOW_PIN_JSON")
        pin = json.load(open(pf, encoding="utf-8")) if pf else None
        jf = a.jitter_json or os.environ.get("JITTER_GATE_JSON")
        jitter_report = json.load(open(jf, encoding="utf-8")) if jf else None
    except (OSError, ValueError) as e:
        print(f"report, plan, pin or jitter json unreadable: {e}"); return 1
    out = sys.stdin.read() if a.gate_output == "-" else open(a.gate_output, encoding="utf-8").read()
    ok, msg = decide(a.check, report, plan, out, pin, jitter_report=jitter_report)
    print(msg); return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
