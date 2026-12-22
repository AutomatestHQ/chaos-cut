#!/usr/bin/env bash
# Negative fixture for the near-static gate: freezes 5 s of a graphics-only pass (frames held from 2.0 s),
# then runs freezedetect with the same settings as qa_g2.py. The fixture must be detected as a frozen span > 4 s.
# Usage: bash qa/freeze_negative_fixture.sh <graphics-only.mp4> <work-dir-outside-repo>
set -euo pipefail
IN=${1:?graphics-only mp4}; W=${2:?work dir}; mkdir -p "$W"
ffmpeg -v info -y -i "$IN" -vf "freezedetect=n=0.003:d=0.5" -f null - 2> "$W/orig.log"
# hold the frame at 2.0 s for 5 s: trim before, loop one frame for 5 s, then the rest shifted
ffmpeg -v error -y -i "$IN" -filter_complex "[0:v]trim=0:2,setpts=PTS-STARTPTS[a];[0:v]trim=2:2.0167,setpts=PTS-STARTPTS,loop=loop=299:size=1:start=0,setpts=N/60/TB[h];[0:v]trim=start=2,setpts=PTS-STARTPTS[b];[a][h][b]concat=n=3:v=1[v]" -map "[v]" -r 60 -c:v libx264 -crf 12 -pix_fmt yuv420p "$W/frozen.mp4"
ffmpeg -v info -y -i "$W/frozen.mp4" -vf "freezedetect=n=0.003:d=0.5" -f null - 2> "$W/frozen.log"
python3 - "$W/frozen.log" <<'PY'
import re, sys
e = open(sys.argv[1]).read()
st = [float(x) for x in re.findall(r'freeze_start: ([\d.]+)', e)]; en = [float(x) for x in re.findall(r'freeze_end: ([\d.]+)', e)]
spans = [b - a for a, b in zip(st, en)]
longest = max(spans or [0])
print('negative fixture: longest frozen span %.2f s' % longest)
print('NEGATIVE_FIXTURE_DETECTED' if longest > 4.0 else 'NEGATIVE_FIXTURE_MISSED')
sys.exit(0 if longest > 4.0 else 1)
PY
