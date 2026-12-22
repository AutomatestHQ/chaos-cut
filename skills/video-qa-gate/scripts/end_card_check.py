#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
"""end_card_check.py PLAN.json [--short]: pure-JSON EndCard readability & dynamic hold gate (#147).

Checks:
- end_card metadata present (missing end_card_text exits 2: re-export with current export_overlays.ts)
- end_card starts at or after last_caption_t1 and lasts >= qa_thresholds.end_card_min_s
- when end_card_text is non-empty, duration >= max(end_card_min_s, enter_settle_s + words / explainer.words_per_s + fade_out_s)
  and settled-window reading rate <= publish_gate.sidecar.max_chars_per_s
- when --short is given, total duration_s <= delivery.short_max_s

Exit: 0 pass, 1 fail, 2 bad/missing input."""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "../../../shared/scripts"))
import house_standards  # noqa: E402


def _finite_float(val, label: str) -> float:
    import math
    if isinstance(val, bool):
        raise ValueError(f"{label} must be numeric")
    f = float(val)
    if not math.isfinite(f):
        raise ValueError(f"{label} must be finite")
    return f


def check_end_card(plan: dict, *, is_short: bool = False) -> tuple[int, list[str], dict]:
    if not isinstance(plan, dict):
        return 2, ["plan must be a JSON object"], {}
    if "end_card_text" not in plan:
        return 2, ["plan missing 'end_card_text': re-export with current export_overlays.ts"], {}
    cards = plan.get("end_card")
    if cards is None or (isinstance(cards, list) and not cards):
        return 1, ["no end card in the plan"], {}
    if not isinstance(cards, list) or not isinstance(cards[-1], dict):
        return 2, ["end_card must be a list of shot objects"], {}
    if plan.get("last_caption_t1") is None:
        return 2, ["last_caption_t1 missing from the plan"], {}

    try:
        c = cards[-1]
        s0, s1 = _finite_float(c["t0"], "end_card.t0"), _finite_float(c["t1"], "end_card.t1")
        dur = s1 - s0
        last = _finite_float(plan["last_caption_t1"], "last_caption_t1")
        min_s = float(house_standards.get("qa_thresholds.end_card_min_s"))
        target_wps = float(house_standards.get("explainer.words_per_s"))
        max_cps = float(house_standards.get("publish_gate.sidecar.max_chars_per_s"))
        short_max_s = float(house_standards.get("delivery.short_max_s"))

        raw_text = plan.get("end_card_text")
        if not isinstance(raw_text, str):
            raise ValueError("end_card_text must be a string")
        text = raw_text.strip()
        derived_words = len(text.split())
        derived_chars = len("".join(text.split()))
        raw_wc = plan.get("end_card_word_count")
        raw_cc = plan.get("end_card_char_count")
        if raw_wc is not None and (isinstance(raw_wc, bool) or not isinstance(raw_wc, int) or raw_wc < 0):
            raise ValueError("end_card_word_count must be a non-negative integer")
        if raw_cc is not None and (isinstance(raw_cc, bool) or not isinstance(raw_cc, int) or raw_cc < 0):
            raise ValueError("end_card_char_count must be a non-negative integer")
        decl_words = raw_wc if raw_wc is not None else 0
        decl_chars = raw_cc if raw_cc is not None else 0
        words = max(derived_words, decl_words)
        chars = max(derived_chars, decl_chars)
        enter_s = max(0.0, _finite_float(plan["end_card_enter_settle_s"], "end_card_enter_settle_s")) if plan.get("end_card_enter_settle_s") is not None else 0.4
        fade_s = max(0.0, _finite_float(plan["end_card_fade_out_s"], "end_card_fade_out_s")) if plan.get("end_card_fade_out_s") is not None else 0.3
        total_s = _finite_float(plan["duration_s"], "duration_s") if (is_short and plan.get("duration_s") is not None) else None
    except (KeyError, TypeError, ValueError) as exc:
        return 2, [f"bad end_card input: {exc}"], {}

    fails: list[str] = []
    if s0 < last - 1e-6:
        fails.append(f"end card starts at {s0:.3f}s before speech ends at {last:.3f}s")
    if dur < min_s - 1e-6:
        fails.append(f"end card duration {dur:.3f}s < min {min_s:.3f}s")

    req_s = min_s
    settled_s = max(0.0, dur - enter_s - fade_s)
    cps = 0.0
    if words > 0 or chars > 0:
        req_s = max(min_s, enter_s + (words / max(target_wps, 0.1)) + fade_s)
        if dur < req_s - 1e-6:
            fails.append(f"end card hold {dur:.3f}s < required {req_s:.3f}s for {words} words (enter {enter_s:.2f}s + {words}/{target_wps:g} wps + fade {fade_s:.2f}s)")
        if settled_s <= 1e-6:
            fails.append(f"end card settled window {settled_s:.3f}s <= 0 for {chars} chars")
        else:
            cps = chars / settled_s
            if cps > max_cps + 1e-6:
                fails.append(f"end card reading rate {cps:.1f} cps > max {max_cps:g} cps ({chars} chars over {settled_s:.3f}s settled)")

    if is_short and total_s is not None and total_s > short_max_s + 1e-6:
        fails.append(f"short duration {total_s:.3f}s > delivery.short_max_s ({short_max_s:g}s)")

    stats = {
        "duration_s": round(dur, 3),
        "required_hold_s": round(req_s, 3),
        "settled_s": round(settled_s, 3),
        "words": words,
        "chars": chars,
        "cps": round(cps, 2),
        "max_cps": max_cps,
        "start_s": round(s0, 3),
        "last_caption_t1": round(last, 3),
    }
    return (1 if fails else 0), fails, stats


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("plan")
    ap.add_argument("--short", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        with open(a.plan, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError) as exc:
        print(f"end_card_check: bad input: {exc}")
        return 2
    rc, fails, stats = check_end_card(plan, is_short=a.short)
    if a.json:
        print(json.dumps({"ok": rc == 0, "rc": rc, "failures": fails, "stats": stats}))
    else:
        if stats:
            print(f"end card {stats['duration_s']:.2f}s (req {stats['required_hold_s']:.2f}s, {stats['words']} words, {stats['cps']:.1f} cps) from {stats['start_s']}s, speech ends {stats['last_caption_t1']}s")
        for f in fails:
            print("FAIL " + f)
        print("end_card_check: " + ("PASS" if rc == 0 else ("BAD_INPUT" if rc == 2 else "FAIL")))
    return rc


if __name__ == "__main__":
    sys.exit(main())
