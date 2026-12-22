# input_limited.sh: sourced by qa_gate.sh (and the tests). Owner rule (Mohab Mohie, 2026-12-13): a presenter FRAMING gate that fails because the source footage cannot satisfy it is
# a non-blocking WARN INPUT-LIMITED, never a FAIL, but only when SOURCE_FEASIBILITY_JSON (source_feasibility.py) proves no window of the take can pass (input_limited.py decide).
# A fail caused by our own processing, or one with no proof, stays a FAIL. Thresholds are unchanged; the measured numbers and the shoot feedback are printed.
# needs: chk(), HERE, PLAN_JSON (optional), SOURCE_FEASIBILITY_JSON (optional)
inlim(){ # inlim NAME DETAIL MEASURED-OUTPUT: handle a framing gate that exited 1
  local n=$1 d=$2 o=$3 v rc
  if [ -n "${SOURCE_FEASIBILITY_JSON:-}" ]; then
    v=$("${VP_PYTHON:-python3}" "$HERE/input_limited.py" decide "$n" --report "$SOURCE_FEASIBILITY_JSON" ${PLAN_JSON:+--plan "$PLAN_JSON"} ${SOURCE_WINDOW_PIN_JSON:+--pin "$SOURCE_WINDOW_PIN_JSON"} ${JITTER_GATE_JSON:+--jitter-json "$JITTER_GATE_JSON"} --gate-output - <<<"$o" 2>&1); rc=$?
  else v="unclassified: feasibility scan missing (no SOURCE_FEASIBILITY_JSON)"; rc=1; fi
  if [ $rc -eq 0 ]; then
    echo "WARN INPUT-LIMITED $n (non-blocking; owner rule 2026-12-13; thresholds unchanged): measured: $(printf %s "$o" | grep -E '^\{' | tail -1 | cut -c1-900)"
    echo "  INPUT-LIMITED $n: $v"
  else chk "$n" bad "$d [not input-limited: $v]: $o"; fi
}
pyl(){ # pyl NAME DETAIL cmd...: like py, but exit 1 of a source-framing gate goes through inlim
  local n=$1 d=$2; shift 2; local out rc; out=$("$@" 2>&1); rc=$?
  if [ $rc -eq 0 ]; then [ -n "$out" ] && echo "$out" | sed "s/^/  $n: /" | head -5; chk "$n" ok
  elif [ $rc -eq 1 ]; then inlim "$n" "$d" "$out"
  else [ -n "$out" ] && echo "$out" | sed "s/^/  $n: /" | head -5; chk "$n" bad "check crashed or bad input (exit $rc)"; fi
}
