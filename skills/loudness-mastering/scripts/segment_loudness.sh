#!/usr/bin/env bash
# Integrated loudness (LUFS) and true peak of named time sections of ONE file. Read-only.
# Why: a file can hit the house loudness overall while the no-voice sections (cold open, outro) drift hot or the music under speech is wrong; SFX hits dominate short sections.
# Usage: segment_loudness.sh FILE "cold:0:3.2" "speech:3.2:43.1" "outro:43.1:44.9" [...]    (name:start_sec:end_sec)
# Output: one line per section "name start-end  I=<LUFS> TP=<dBTP>" and an "overall" line. Sections shorter than 3 s are short-term/gated: treat I as indicative (+/-1 LU).
set -euo pipefail
F=${1:?file}; shift
[[ -f "$F" ]] || { echo "ERROR: file not found: $F" >&2; exit 2; }

meas() {
  local out i p
  out="$(ffmpeg -hide_banner -nostats "$@" -af ebur128=peak=true -f null - 2>&1 || true)"
  read -r i p < <(awk '
    /Summary:/ { in_sum=1 }
    in_sum && /I:/ { i=$2 }
    in_sum && /Peak:/ { p=$2 }
    END { print (i=="" ? "N/A" : i), (p=="" ? "N/A" : p) }
  ' <<<"$out")
  printf "I=%s TP=%s" "${i:-N/A}" "${p:-N/A}"
  if [[ -z "${i:-}" || "${i}" == "N/A" || -z "${p:-}" || "${p}" == "N/A" ]]; then
    return 1
  fi
}

status=0
if overall_meas="$(meas -i "$F")"; then
  echo "overall  $overall_meas"
else
  echo "overall  $overall_meas"
  status=1
fi

for s in "$@"; do
  IFS=: read -r n a b extra <<<"$s"
  if [[ -n "${extra:-}" || -z "${n:-}" || -z "${a:-}" || -z "${b:-}" ]]; then
    echo "ERROR: invalid segment spec '$s' (expected name:start:end)" >&2
    exit 2
  fi
  dur="$(python3 - "$a" "$b" <<'PY'
import math, sys
try:
    start = float(sys.argv[1])
    end = float(sys.argv[2])
except ValueError:
    sys.exit(2)
if not (math.isfinite(start) and math.isfinite(end)) or start < 0.0 or end <= start:
    sys.exit(2)
print(round(end - start, 3))
PY
  )" || { echo "ERROR: invalid numeric bounds in segment '$s' (require 0 <= start < end)" >&2; exit 2; }

  if seg_meas="$(meas -ss "$a" -t "$dur" -i "$F")"; then
    echo "$n ${a}-${b}  $seg_meas"
  else
    echo "$n ${a}-${b}  $seg_meas"
    status=1
  fi
done
exit "$status"
