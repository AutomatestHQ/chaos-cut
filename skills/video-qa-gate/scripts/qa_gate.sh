#!/usr/bin/env bash
# Mechanical delivery gate on the FINAL file. Exit 1 if any check fails. Judge the file you will upload, not an intermediate.
# Usage: qa_gate.sh FINAL.mp4 [W=1080] [H=1920] [FPS=30] [LUFS] [LUFS_TOL=1.0] [TP_MAX] [MAX_SEC=60]
# Every default comes from shared/house-standards.json; a missing key stops the gate. QA_PROFILE=short (default, any presenter
# Short) REQUIRES the presenter inputs below and FAILs when one is missing; QA_PROFILE=generic (no presenter) skips them with a NOTE.
#   CAPTIONS_JSON=caps.json   non-empty list of {x,y,w,h} (or {box}) inside the house safe zones (scaled to W x H)
#   PLAN_JSON=plan.json       exported by the composition (export_overlays.ts): cold_open_s, duration_s, broll[], mascot[]
#                              -> cold open >= house min, B-roll density, mascot present (shorts_formula)
#   OVERLAYS_JSON + ALPHA_VIDEO (presenter alpha in final-frame coords) + CLEAN_RENDER (overlay-free render): face keep-out,
#                              tracked per frame, declared boxes AND pixel diff (overlay_face_overlap.py); framing_stability.py
#   SPLIT_PANEL=Y0:Y1 [SPLIT_BEATS=S0:S1,..] [SOURCE_ALPHA=plate_alpha.mkv]: split_headroom.py (exit 3 = SOURCE_CROPPED_HAIR)
#   SECTIONS="intro:0:3.2 body:3.2:40"  per-section loudness (fewer than 2 measurable sections FAILs)
#   VQ_ROIS="face:x:y:w:h wall:x:y:w:h"  picture metrics vs house qa_thresholds (a crash FAILs)
#   ALPHA_VIDEO + SOURCE_VIDEO  alpha shimmer; ALPHA_VIDEO alone: edge halo (edge_halo.py, interim threshold) and alpha_check.py
#   MATTE_ALPHA + MATTE_SOURCE [MATTE_FACE_BOXES]  the take's own matte and plate (REQUIRED in the short profile whenever ALPHA_VIDEO is set, i.e. the render uses a matte):
#                              matte_flicker.py at 540x960 (edge flicker, flash frames, holes, face alpha, room fog; house qa_thresholds.matte_flicker)
#   PLAN_JSON also drives the zoom and end-card checks; CAPTIONS_JSON the caption contrast check (caption_contrast.py)
#   TEXT_REGIONS_JSON [TEXT_LAYOUT_JSON] [TEXT_ALIGN_ANNOTATE=dir]  caption and text-card alignment/symmetry on the final frames (text_alignment.py)
#   SOURCE_PLATE=a_roll.mkv  must be CFR; GEN_REQUIRED=1 enforces the retro_lossy_generations tag
# Always: black / freeze / silence stretches over the house limits fail.
# Always: the FINAL file must be constant frame rate, and its retro_lossy_generations tag (if present) must not exceed the house maximum.
set -uo pipefail
_QA_ORIG_ARGS=("$@")
usage() { echo "Usage: qa_gate.sh FINAL.mp4 [W=1080] [H=1920] [FPS=30] [LUFS] [LUFS_TOL=1.0] [TP_MAX] [MAX_SEC=60]" >&2; }
case "${1:-}" in
  -h|--help) usage; exit 0 ;;
  --) shift ;;
  -*) echo "FAIL file (invalid option or dash-prefixed path: $1)" >&2; usage; exit 2 ;;
esac
[[ $# -ge 1 ]] || { usage; exit 2; }
HERE=$(cd "$(dirname "$0")" && pwd); HS="$HERE/../../../shared/scripts/house_standards.py"
source "$HERE/../../../shared/scripts/cli_path_guard.sh"
vp_guard_path "qa_gate" "video" "$1" || { usage; exit 2; }
source "$HERE/../../../shared/scripts/heavy_build_lock.sh"
ce_heavy_build_reexec "$0" "${_QA_ORIG_ARGS[@]}" || exit 1
if [ -z "${VP_PYTHON:-}" ]; then
  if [ -x "$HERE/../../../.venv/bin/python3" ]; then VP_PYTHON="$HERE/../../../.venv/bin/python3"
  elif [ -x "$HERE/../../../.venv/bin/python" ]; then VP_PYTHON="$HERE/../../../.venv/bin/python"
  elif [ -n "${HOME:-}" ] && [ -x "$HOME/.local/share/uv-envs/video-ai/bin/python3" ]; then VP_PYTHON="$HOME/.local/share/uv-envs/video-ai/bin/python3"
  else VP_PYTHON=$(command -v python3 2>/dev/null || echo python3); fi
fi
export VP_PYTHON
case ":$PATH:" in *":$(dirname "$VP_PYTHON"):"*) ;; *) _vp_dir="$(dirname "$VP_PYTHON")"; [ "$_vp_dir" != "." ] && [ -d "$_vp_dir" ] && PATH="$_vp_dir:$PATH";; esac
# House numbers only; a missing key stops the gate loudly (no silent fallback numbers).
hs(){ local v; if ! v=$("$VP_PYTHON" "$HS" get "$1"); then echo "FAIL house_key ($1 missing from shared/house-standards.json)" >&2; kill -TERM $$; fi; echo "$v"; }
F=$1; W=${2:-$(hs delivery.short_width)}; H=${3:-$(hs delivery.short_height)}; FPS=${4:-$(hs delivery.short_fps)}; LU=${5:-$(hs loudness.integrated_lufs)}; TOL=${6:-$(hs qa_thresholds.loudness_tol_lu)}; TPM=${7:-$(hs loudness.true_peak_max_dbtp)}; MAXS=${8:-$(hs delivery.short_max_s)}
PROFILE=${QA_PROFILE:-short}   # short = every Short/TikTok with a presenter (all presenter gates REQUIRED); generic = no presenter
case "$PROFILE" in short|generic) ;; *) echo "FAIL profile (QA_PROFILE=$PROFILE is not short or generic: a typo must not skip the presenter gates)" >&2; exit 2;; esac   # Orchestrator round 9 P1-2
[[ -f "$F" ]] || { echo "FAIL file (not found: $F)" >&2; exit 2; }
fail=0; chk(){ if [ "$2" = ok ]; then [ -n "${3:-}" ] && echo "PASS $1 ($3)" || echo "PASS $1"; else echo "FAIL $1 ($3)"; fail=1; fi; }
if [[ -f "${F}.preflight_skipped.json" ]]; then
  chk preflight_taint bad "non-deliverable taint marker present: ${F}.preflight_skipped.json"
fi
need(){ # need NAME VAR...: in the short profile a missing input is a FAIL, never a skipped check
  local n=$1; shift; for v in "$@"; do if [ -z "${!v:-}" ]; then
    if [ "$PROFILE" = short ]; then chk "$n" bad "not checked: $v is required for QA_PROFILE=short"; else echo "SKIP $n: missing $v (QA_PROFILE=$PROFILE)"; fi; return 1; fi; done; return 0; }
plan_waiver(){ # plan_waiver CHECK_ID -> prints non-empty reason if waivers.<id>.reason declared in PLAN_JSON or PACK_DIR/plan/plan.yaml
  local cid=$1
  local cands=()
  [ -n "${PLAN_JSON:-}" ] && [ -f "$PLAN_JSON" ] && cands+=("$PLAN_JSON")
  [ -n "${PACK_DIR:-}" ] && [ -f "$PACK_DIR/plan/plan.yaml" ] && cands+=("$PACK_DIR/plan/plan.yaml")
  [ ${#cands[@]} -gt 0 ] || return 1
  "$VP_PYTHON" - "$cid" "${cands[@]}" <<'PYW' 2>/dev/null
import json, sys, yaml
cid = sys.argv[1]
for p in sys.argv[2:]:
    try:
        txt = open(p, encoding="utf-8").read()
        d = json.loads(txt) if p.endswith(".json") else (yaml.safe_load(txt) or {})
    except Exception:
        continue
    w = (d.get("waivers") or {}).get(cid) if isinstance(d, dict) else None
    r = w.get("reason") if isinstance(w, dict) else None
    if isinstance(r, str) and r.strip():
        print(r.strip()); sys.exit(0)
sys.exit(1)
PYW
}
py(){ # py NAME DETAIL -- run a python check; a crash (exit >1) is a FAIL with its error, never a pass
  local n=$1 d=$2; shift 2; local out rc; out=$("$@" 2>&1); rc=$?; [ -n "$out" ] && echo "$out" | sed "s/^/  $n: /" | head -5
  if [ $rc -eq 0 ]; then chk "$n" ok; elif [ $rc -eq 1 ]; then chk "$n" bad "$d"; else chk "$n" bad "check crashed or bad input (exit $rc)"; fi; }
# episode_pack_contract qa check runs after qa_sheets are generated (see below)

PROBE_JSON=$(ffprobe -v error -show_entries format=duration:stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt,color_range,color_transfer,color_primaries,sample_rate -of json "$F" 2>/dev/null || echo "{}")
read -r w h fr pf D audio_codec audio_sr ctrc cpri < <("$VP_PYTHON" - "$PROBE_JSON" <<'PY'
import json, sys
d = json.loads(sys.argv[1] or "{}")
streams = d.get("streams") or []
v = next((s for s in streams if s.get("codec_type") == "video"), {})
a = next((s for s in streams if s.get("codec_type") == "audio"), {})
dur = (d.get("format") or {}).get("duration", "0")
print(
    v.get("width", 0),
    v.get("height", 0),
    v.get("r_frame_rate", "0/1"),
    v.get("pix_fmt", "none"),
    dur,
    a.get("codec_name", "none"),
    a.get("sample_rate", "0"),
    v.get("color_transfer", "unknown") or "unknown",
    v.get("color_primaries", "unknown") or "unknown",
)
PY
)

[ "$w" = "$W" ] && [ "$h" = "$H" ] && chk size ok || chk size bad "$w x $h"
[ "$fr" = "$FPS/1" ] && chk fps ok || chk fps bad "$fr"
[ "$pf" = yuv420p ] && chk pix_fmt ok || chk pix_fmt bad "$pf (yuvj420p = full range: re-encode)"
"$VP_PYTHON" - "$D" "$MAXS" <<'PY' >/dev/null 2>&1 && chk duration ok || chk duration bad "$D s > $MAXS"
import math, sys
dur, maxs = float(sys.argv[1]), float(sys.argv[2])
sys.exit(0 if math.isfinite(dur) and 0.0 < dur <= maxs else 1)
PY

ASR_HZ=$(hs qa_thresholds.audio_sample_rate_hz)
if [ "$audio_codec" = "aac" ] && [ "$audio_sr" = "$ASR_HZ" ]; then
  chk audio ok
else
  chk audio bad "want aac $ASR_HZ (got $audio_codec $audio_sr)"
fi
if [ "$PROFILE" = generic ] && { [ -n "${OVERLAYS_JSON:-}" ] || [ -n "${ALPHA_VIDEO:-}" ] || [ -n "${PLAN_JSON:-}" ] || [ -n "${CAPTIONS_JSON:-}" ] || [ -n "${CLEAN_RENDER:-}" ]; }; then
  chk profile bad "QA_PROFILE=generic skips the presenter gates but OVERLAYS_JSON/ALPHA_VIDEO/PLAN_JSON/CAPTIONS_JSON/CLEAN_RENDER are set: this is a presenter Short, use QA_PROFILE=short"
fi

I="N/A"; P="N/A"
if [ "$audio_codec" != "none" ]; then
  R=$(ffmpeg -hide_banner -nostats -i "$F" -af ebur128=peak=true -f null - 2>&1 | sed -n '/Summary/,$p' || true)
  I=$(awk '/ I:/{print $2; exit}' <<<"$R")
  P=$(awk '/Peak:/{print $2; exit}' <<<"$R")
  I=${I:-N/A}; P=${P:-N/A}
fi

"$VP_PYTHON" - "$I" "$LU" "$TOL" <<'PY' >/dev/null 2>&1 && chk loudness ok "I=$I LUFS" || chk loudness bad "$I LUFS"
import math, sys
val, target, tol = float(sys.argv[1]), float(sys.argv[2]), float(sys.argv[3])
sys.exit(0 if math.isfinite(val) and abs(val - target) <= tol else 1)
PY
"$VP_PYTHON" - "$P" "$TPM" <<'PY' >/dev/null 2>&1 && chk true_peak ok "TP=$P dBTP" || chk true_peak bad "$P dBTP"
import math, sys
val, tp_max = float(sys.argv[1]), float(sys.argv[2])
sys.exit(0 if math.isfinite(val) and val <= tp_max else 1)
PY

case "$ctrc/$cpri" in
  *smpte2084*|*arib-std-b67*|*/bt2020*) chk colour bad "HDR or BT.2020 ($ctrc/$cpri): tone-map to BT.709 first";;
  bt709/bt709) chk colour ok;;
  unknown/unknown) if [ "$PROFILE" = short ]; then chk colour bad "untagged colour: the final must be tagged bt709"; else chk colour ok; fi;;
  *) chk colour bad "colour tags $ctrc/$cpri (e.g. sRGB transfer from a Remotion export): conform with the house recipe (bt709)";;
esac
ABR=$(ffprobe -v error -select_streams a:0 -show_entries stream=bit_rate -of csv=p=0 "$F" 2>/dev/null | head -1 | tr -d ',')
if [ "$PROFILE" = short ]; then
  "$VP_PYTHON" -c "import json,sys; b=float(sys.argv[1] or 0); lo,hi=json.loads(sys.argv[2]); sys.exit(0 if lo <= b <= hi else 1)" "${ABR:-0}" "$(hs qa_thresholds.audio_bitrate_bps_range)" && chk audio_bitrate ok || chk audio_bitrate bad "${ABR:-?} b/s outside house qa_thresholds.audio_bitrate_bps_range (encode.final.audio)"
  GEN_REQUIRED=${GEN_REQUIRED:-1}
fi
VBR=$(ffprobe -v error -select_streams v:0 -show_entries stream=bit_rate -of csv=p=0 "$F" 2>/dev/null | head -1 | tr -d ',')   # ffprobe csv can end the value with a comma
case "$fr" in 60/1|50/1|48/1) VMAX=$(hs qa_thresholds.video_bitrate_bps_max_60fps);; *) VMAX=$(hs qa_thresholds.video_bitrate_bps_max_30fps);; esac
if [ -z "$VBR" ] || [ "$VBR" = "N/A" ]; then VBR=$("$VP_PYTHON" -c "import os,sys; d=float(sys.argv[2] or 0); print(int(os.path.getsize(sys.argv[1])*8/d) if d>0 else 0)" "$F" "$D"); fi
"$VP_PYTHON" -c "import sys; sys.exit(0 if 0 < float(sys.argv[1]) <= float(sys.argv[2]) else 1)" "$VBR" "$VMAX" && chk video_bitrate ok || chk video_bitrate bad "$VBR b/s > house limit $VMAX (qa_thresholds.video_bitrate_bps_max_*)"
# Music under the voice (relative, house bgm.under_voice_*): needs the delivered VOICE_STEM and MUSIC_STEM
TD=$(mktemp -d -t qa_gate_XXXXXX)
trap 'rm -rf "$TD"' EXIT

_resolve_qa_workers() {
  local req=${QA_WORKERS:-$(hs workstation.thermal.workers_when_shared 2>/dev/null || echo 3)}
  "$VP_PYTHON" - "$req" "$(hs workstation.watch.protect.admission.ram_reserve_mib 2>/dev/null || echo 3072)" "$(hs workstation.thermal.pause_c 2>/dev/null || echo 89)" <<'PY'
import glob, sys
req = max(1, min(3, int(float(sys.argv[1]))))
ram_res_mib = float(sys.argv[2])
pause_c = float(sys.argv[3])
if req <= 1:
    print(1); sys.exit(0)
try:
    with open("/proc/meminfo", encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("MemAvailable:"):
                avail_mib = int(line.split()[1]) / 1024.0
                if avail_mib < ram_res_mib:
                    print(1); sys.exit(0)
                break
except OSError:
    pass
try:
    temps = []
    for p in glob.glob("/sys/class/thermal/thermal_zone*/temp"):
        try:
            v = int(open(p).read().strip()) / 1000.0
            if 0 < v < 150:
                temps.append(v)
        except OSError:
            pass
    if temps and max(temps) >= pause_c:
        print(1); sys.exit(0)
except OSError:
    pass
print(req)
PY
}
QA_WORKERS_EFF=$(_resolve_qa_workers)

ALPHA_TRACK_JSON=""
if [ -n "${ALPHA_VIDEO:-}" ] && [ -f "${ALPHA_VIDEO:-}" ]; then
  if "$VP_PYTHON" "$HERE/presenter_track.py" "$ALPHA_VIDEO" --out "$TD/alpha_track.json" >/dev/null 2>&1; then
    ALPHA_TRACK_JSON="$TD/alpha_track.json"
  fi
fi
if [ -z "${SOURCE_FEASIBILITY_JSON:-}" ]; then
  _sf_plan_dir=""
  [ -n "${PLAN_JSON:-}" ] && _sf_plan_dir=$(dirname "$PLAN_JSON")
  for _sf_cand in \
    "${PACK_DIR:+$PACK_DIR/data/source_feasibility.json}" \
    "${_sf_plan_dir:+$_sf_plan_dir/data/source_feasibility.json}" \
    "${_sf_plan_dir:+$_sf_plan_dir/../data/source_feasibility.json}"; do
    if [ -n "$_sf_cand" ] && [ -f "$_sf_cand" ]; then
      export SOURCE_FEASIBILITY_JSON="$_sf_cand"
      break
    fi
  done
fi

. "$HERE/input_limited.sh"   # inlim / pyl: INPUT-LIMITED handling of the three source-framing gates (owner rule 2026-12-13)

stage_1_bgm() {
  if [ -n "${VOICE_STEM:-}" ] || [ -n "${MUSIC_STEM:-}" ]; then
    if need bgm_under_voice VOICE_STEM MUSIC_STEM; then
      py bgm_under_voice "music-to-voice gap outside house bgm.under_voice_lu_range, or cold-open/outro music outside bgm.no_voice_music_lufs_range" "$VP_PYTHON" "$HERE/bgm_under_voice.py" "$F" "$VOICE_STEM" "$MUSIC_STEM" ${PLAN_JSON:+--plan "$PLAN_JSON"}
    fi
  elif [ "$PROFILE" = short ]; then
    _w=$(plan_waiver bgm_under_voice || true)
    if [ -n "$_w" ]; then echo "WAIVED bgm_under_voice: $_w"
    else chk bgm_under_voice bad "not checked: VOICE_STEM and MUSIC_STEM are required for QA_PROFILE=short (or declare waivers.bgm_under_voice.reason in plan)"; fi
  fi
  _qa_clean_no_wpe_reason=""
  if [ -n "${EXPLICIT_NO_WPE_REASON:-}" ]; then
    _qa_clean_no_wpe_reason=$("$VP_PYTHON" -c 'import sys,unicodedata; s=sys.argv[1]; print("".join(c for c in s if unicodedata.category(c)!="Cf").strip())' "$EXPLICIT_NO_WPE_REASON" 2>/dev/null || true)
  fi
  _qa_allow_no_wpe=1
  if [ "${CHAOSCUT_STRICT_WPE:-0}" = "1" ] && [ -z "$_qa_clean_no_wpe_reason" ]; then
    _qa_allow_no_wpe=""
  fi
  if [ -n "${VOICE_CLEAN_STEM:-}" ]; then
    if need studio_voice_qa VOICE_RAW VOICE_CLEAN_STEM; then
      if [ ! -f "$VOICE_RAW" ] || [ ! -f "$VOICE_CLEAN_STEM" ]; then
        chk studio_voice_qa bad "missing isolated voice file(s): VOICE_RAW=${VOICE_RAW} VOICE_CLEAN_STEM=${VOICE_CLEAN_STEM}"
      else
        py studio_voice_qa "voice dereverb/anti-chop/SNR/lag/telemetry outside studio voice thresholds" "$VP_PYTHON" "$HERE/voiceqa.py" --check-studio ${_qa_allow_no_wpe:+--allow-no-wpe} ${VOICE_BASELINE:+--baseline "$VOICE_BASELINE"} ${VOICE_TELEMETRY_JSON:+--telemetry "$VOICE_TELEMETRY_JSON"} -- "$VOICE_RAW" "$VOICE_CLEAN_STEM"
      fi
    fi
  elif need studio_voice_qa VOICE_RAW VOICE_STEM; then
    if [ ! -f "$VOICE_RAW" ] || [ ! -f "$VOICE_STEM" ]; then
      chk studio_voice_qa bad "missing isolated voice file(s): VOICE_RAW=${VOICE_RAW} VOICE_STEM=${VOICE_STEM}"
    else
      py studio_voice_qa "voice dereverb/anti-chop/SNR/lag/telemetry outside studio voice thresholds" "$VP_PYTHON" "$HERE/voiceqa.py" --check-studio ${_qa_allow_no_wpe:+--allow-no-wpe} ${VOICE_BASELINE:+--baseline "$VOICE_BASELINE"} ${VOICE_TELEMETRY_JSON:+--telemetry "$VOICE_TELEMETRY_JSON"} -- "$VOICE_RAW" "$VOICE_STEM"
    fi
  fi
  if [ -n "${POSTMUX_ECHO_TELEMETRY_JSON:-}" ] || [ "${CHAOSCUT_REQUIRE_POSTMUX_ECHO:-0}" = "1" ]; then
    if [ -z "${POSTMUX_ECHO_TELEMETRY_JSON:-}" ] || [ ! -f "${POSTMUX_ECHO_TELEMETRY_JSON:-}" ]; then
      chk postmux_echo_gate bad "missing post-mux echo telemetry JSON (POSTMUX_ECHO_TELEMETRY_JSON)"
    else
      _pme_args=(--telemetry="$POSTMUX_ECHO_TELEMETRY_JSON")
      if [ "${CHAOSCUT_ALLOW_NO_WPE_ECHO:-0}" = "1" ]; then
        _pme_args+=(--no-wpe-requested)
      fi
      if [ -n "$_qa_clean_no_wpe_reason" ]; then
        _pme_args+=(--explicit-echo-exempt="$_qa_clean_no_wpe_reason")
      fi
      py postmux_echo_gate "post-mux pause reverb tail, decay drop, true peak, or unconditional WPE bypass failed" "$VP_PYTHON" "$HERE/../../../shared/scripts/postmux_echo_gate.py" "${_pme_args[@]}"
    fi
  fi
}

stage_2_captions() {
  if need safe_zones CAPTIONS_JSON; then
    py safe_zones "caption box outside the house safe zones" "$VP_PYTHON" - "$CAPTIONS_JSON" "$HS" "$W" "$H" <<'PY'
import json, subprocess, sys
caps = json.load(open(sys.argv[1], encoding="utf-8"))
W, H = int(sys.argv[3]), int(sys.argv[4])
horiz = W > H   # landscape frames use the 16:9 margins, never the vertical UI zones
z = json.loads(subprocess.check_output([sys.executable, sys.argv[2], "get", "safe_zones_1920x1080" if horiz else "safe_zones_1080x1920"], text=True))
sx, sy = (W / 1920.0, H / 1080.0) if horiz else (W / 1080.0, H / 1920.0)   # zones scale with the frame
items = caps if isinstance(caps, list) else caps.get("captions", [])
if not items: print("empty captions list"); sys.exit(2)
bad = []
for c in items:
    b = c.get("box", c)
    if not all(k in b for k in ("x", "y", "w", "h")) or b["w"] <= 0 or b["h"] <= 0: print("malformed box:", c); sys.exit(2)
    if b["y"] < z["top"] * sy or b["y"] + b["h"] > H - z["bottom"] * sy or b["x"] + b["w"] > W - z["right"] * sx or b["x"] < z.get("left", 0) * sx: bad.append(b)
for b in bad: print("outside:", b)
sys.exit(1 if bad else 0)
PY
    py caption_contrast "a caption is below house captions.min_contrast_ratio on the final frames" "$VP_PYTHON" "$HERE/caption_contrast.py" "$F" "$CAPTIONS_JSON" ${CLEAN_RENDER:+--clean "$CLEAN_RENDER"}
    py caption_last_hold "the last caption is shown shorter than house captions.last_line_min_s" "$VP_PYTHON" -c "
import json,sys; c=json.load(open(sys.argv[1])); c=c if isinstance(c,list) else c.get('captions',[]); t=[x for x in c if 't0' in x and 't1' in x]
if not t: print('captions carry no t0/t1'); sys.exit(2)
l=max(t,key=lambda x:x['t0']); d=l['t1']-l['t0']; print(f'last hold {d:.2f}s'); sys.exit(0 if d>=float(sys.argv[2]) else 1)" "$CAPTIONS_JSON" "$(hs captions.last_line_min_s)"
  fi
}

stage_3_text_align() {
  # Alignment and symmetry of captions and text cards, measured on the FINAL frames (house text_alignment.*): TEXT_REGIONS_JSON lists the
  # regions (box, kind, t, colours, container); TEXT_LAYOUT_JSON (optional, text_layout/v1 from the renderer) adds an exact cross-check.
  if need text_alignment TEXT_REGIONS_JSON; then
    py text_alignment "caption or text card misaligned: baseline, centring, padding, word gaps or highlight shift over house text_alignment.*" "$VP_PYTHON" "$HERE/text_alignment.py" check "$TEXT_REGIONS_JSON" --video "$F" ${TEXT_LAYOUT_JSON:+--layout "$TEXT_LAYOUT_JSON"} ${TEXT_ALIGN_ANNOTATE:+--annotate "$TEXT_ALIGN_ANNOTATE"}
  fi
}

stage_4_plan() {
  if need plan PLAN_JSON; then
    # PLAN_JSON is exported from the composition (export_overlays.ts): measured from the code that renders, not typed by hand
    py cold_open "cold open shorter than house cold_open.min_s" "$VP_PYTHON" -c "import json,sys; p=json.load(open(sys.argv[1])); sys.exit(0 if float(p['cold_open_s']) >= float(sys.argv[2]) else 1)" "$PLAN_JSON" "$(hs cold_open.min_s)"
    py broll_density "fewer B-roll clips than house shorts_formula.broll.min_clips_per_38s" "$VP_PYTHON" -c "
import json,math,sys; p=json.load(open(sys.argv[1])); n=len([b for b in p.get('broll',[]) if b.get('src')]); need=math.ceil(float(sys.argv[2])*float(p['duration_s'])/38.0)
print(f'{n} clips, need {need}'); sys.exit(0 if n>=need else 1)" "$PLAN_JSON" "$(hs shorts_formula.broll.min_clips_per_38s)"
    # presenter sprite: required or optional comes from the brand kit (plan.sprite.required, exported by export_overlays.ts; BRAND_KIT overrides).
    # retro (style_pack in shorts_formula.sprite_motion.required_style_packs) requires pixel companion; other brands: optional add-on.
    py mascot "no presenter sprite although the brand kit requires it (retro: pixel companion)" "$VP_PYTHON" -c "
import json,sys; p=json.load(open(sys.argv[1])); sp=p.get('sprite'); kit=sys.argv[3]
if kit:
  k=json.load(open(kit)); c=(k.get('assets') or {}).get('character') or {}
  req=c['required'] if isinstance(c.get('required'), bool) else k.get('style_pack') in json.loads(sys.argv[4])
elif isinstance(sp, dict) and isinstance(sp.get('required'), bool): req=sp['required']
else: req=sys.argv[2]=='True'
present=bool(sp.get('appearances')) if isinstance(sp, dict) else bool(p.get('mascot'))
print(f'sprite required={req} present={present}'); sys.exit(0 if (not req or present) else 1)" "$PLAN_JSON" "$(hs shorts_formula.mascot.required)" "${BRAND_KIT:-}" "$(hs shorts_formula.sprite_motion.required_style_packs)"
    py sprite_motion "presenter sprite motion breaks house shorts_formula.sprite_motion (only pop or animated; never a 2-frame alternation)" "$VP_PYTHON" "$HERE/sprite_motion_check.py" "$PLAN_JSON" ${OVERLAYS_JSON:+--overlays "$OVERLAYS_JSON" --render "$F"} ${CLEAN_RENDER:+--clean "$CLEAN_RENDER"} ${BRAND_KIT:+--brand-kit "$BRAND_KIT"} ${REMOTION_PUBLIC:+--public-dir "$REMOTION_PUBLIC"}
    py sfx_rate "SFX density over the house sfx_mix limits (overall, 10 s burst, beat types)" "$VP_PYTHON" "$HERE/sfx_density.py" "$PLAN_JSON"
    py zoom "a presenter shot punches in past house qa_thresholds.presenter_zoom_max" "$VP_PYTHON" -c "
import json,sys; p=json.load(open(sys.argv[1])); pr=p.get('presenter') or []
if not pr: print('plan has no presenter shots'); sys.exit(1)
miss=[i for i,s in enumerate(pr) if 'zoom_max' not in s]
if miss: print(f'zoom_max missing on presenter shots {miss[:5]}'); sys.exit(1)
m=max(float(s['zoom_max']) for s in pr); print(f'max zoom {m:g}'); sys.exit(0 if m<=float(sys.argv[2]) else 1)" "$PLAN_JSON" "$(hs qa_thresholds.presenter_zoom_max)"
    local _ec_flag=""
    [ "$PROFILE" = short ] && _ec_flag="--short"
    py end_card "end card missing, shorter than dynamic word/CPS hold, over delivery.short_max_s, or over speech" "$VP_PYTHON" "$HERE/end_card_check.py" "$PLAN_JSON" $_ec_flag
    if [ "$PROFILE" = short ] && [ -n "${OVERLAYS_JSON:-}" ] && [ -f "$OVERLAYS_JSON" ]; then
      py motion_density "sparse motion beats, safe-zone/caption collision, or SFX dead zone over house retention limits" "$VP_PYTHON" "$HERE/motion_density_check.py" "$PLAN_JSON" --overlays "$OVERLAYS_JSON" ${BRAND_KIT:+--brand-kit "$BRAND_KIT"} --profile short
    fi
    py frame0_hook "frame 0 has no hook text (house retention.frame0_flat_allowed is false)" "$VP_PYTHON" -c "
import json,sys; p=json.load(open(sys.argv[1])); sys.exit(0 if str(p.get('hook_text_frame0','')).strip() or sys.argv[2]=='True' else 1)" "$PLAN_JSON" "$(hs retention.frame0_flat_allowed)"
    if [ "$PROFILE" = short ]; then
      py no_static_plate "cold open or end card uses a frozen static plate (< qa_thresholds.background_motion_min_mean_abs_diff)" "$VP_PYTHON" - "$F" "$PLAN_JSON" "$(hs qa_thresholds.background_motion_min_mean_abs_diff)" <<'PY'
import json, subprocess, sys, numpy as np
vid, plan_p, min_diff = sys.argv[1], sys.argv[2], float(sys.argv[3])
plan = json.load(open(plan_p, encoding="utf-8"))
wins = []
co = float(plan.get("cold_open_s") or 0.0)
if co >= 1.2:
    wins.append(("cold_open", 0.35, max(0.5, co - 0.35 - 0.35)))
for ec in plan.get("end_card") or []:
    t0, t1 = float(ec["t0"]), float(ec["t1"])
    if t1 - t0 >= 1.0:
        wins.append(("end_card", t0 + 0.25, max(0.5, t1 - t0 - 0.45)))
bad = []; stats = []
w, h = 270, 480; fsz = w * h
for name, ss, dur in wins:
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-ss", f"{ss:.3f}", "-t", f"{dur:.3f}", "-i", vid,
        "-vf", f"scale={w}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "gray", "-"
    ])
    n = len(raw) // fsz
    if n < 4:
        bad.append(f"{name}:too_few_frames({n})"); continue
    arr = np.frombuffer(raw[:n * fsz], np.uint8).reshape(n, h, w).astype(np.float32)
    md = float(np.abs(arr[1:] - arr[:-1]).mean())
    stats.append(f"{name}={md:.3f}")
    if md < min_diff:
        bad.append(f"{name}:{md:.3f}<{min_diff}")
print("motion " + ", ".join(stats))
sys.exit(1 if bad else 0)
PY
    fi
  fi
  if [ -n "${CAPTIONS_JSON:-}" ] && [ -n "${PLAN_JSON:-}" ]; then
    py split_caption_seam "caption covers split B-roll instead of straddling the split seam (captions.split_seam_clearance_px_max)" "$VP_PYTHON" - "$CAPTIONS_JSON" "$PLAN_JSON" "$(hs captions.split_seam_clearance_px_max)" "$H" <<'PY'
import json, sys
caps_raw = json.load(open(sys.argv[1], encoding="utf-8"))
plan = json.load(open(sys.argv[2], encoding="utf-8"))
tol_1920 = float(sys.argv[3]); H = float(sys.argv[4]); sc = H / 1920.0
beats_s = plan.get("split_beats") or ""
panel_s = plan.get("split_panel") or ""
if not beats_s or ":" not in str(panel_s):
    print("0 split beats"); sys.exit(0)
seam_y = float(str(panel_s).split(":")[-1]) * sc
tol = tol_1920 * sc
beats = []
for tok in str(beats_s).split(","):
    if ":" in tok:
        a, b = tok.split(":", 1)
        beats.append((float(a), float(b)))
items = caps_raw if isinstance(caps_raw, list) else caps_raw.get("captions", [])
bad = []
for c in items:
    b = c.get("box", c)
    t0, t1 = float(c.get("t0", 0.0)), float(c.get("t1", 0.0))
    if any(min(t1, s1) - max(t0, s0) > 0.05 for s0, s1 in beats):
        cy = float(b["y"]) + float(b["h"]) / 2.0
        if abs(cy - seam_y) > tol:
            bad.append({"id": c.get("id"), "cy": round(cy, 1), "seam_y": round(seam_y, 1)})
print(f"checked {len(items)} captions against {len(beats)} split beats, bad={bad[:3]}")
sys.exit(1 if bad else 0)
PY
  fi
  if [ -n "${PLAN_JSON:-}" ]; then
    py split_broll_luma_hud "B-roll clip failed >= 720p uncropped quality, HUD bar, freeze, or luma/contrast floor" "$VP_PYTHON" - "$PLAN_JSON" "$HERE/../../../shared/scripts/broll_fetch/broll_frame_check.py" "${REMOTION_PUBLIC:-}" "${BROLL_DIR:-}" "$W" "$H" <<'PY'
import json, os, subprocess, sys
plan_p, checker, rem_pub, broll_dir, W_s, H_s = sys.argv[1:7]
plan = json.load(open(plan_p, encoding="utf-8"))
candidates = list(plan.get("split_broll") or [])
for b in plan.get("broll") or []:
    if isinstance(b, dict) and b.get("src"):
        candidates.append(b["src"])
    elif isinstance(b, str):
        candidates.append(b)
for s in plan.get("shots") or []:
    if isinstance(s, dict) and s.get("broll"):
        candidates.append(s["broll"])
seen = set()
deduped = []
for c in candidates:
    if c and c not in seen:
        seen.add(c)
        deduped.append(c)
_plan_dir = os.path.dirname(os.path.abspath(plan_p))
_pack_dir = os.environ.get("PACK_DIR", "")
base_dirs = [d for d in (
    broll_dir,
    rem_pub,
    os.path.join(_pack_dir, "remotion", "public") if _pack_dir else "",
    os.path.join(_pack_dir, "public") if _pack_dir else "",
    os.path.join(_plan_dir, "remotion", "public"),
    os.path.join(_plan_dir, "..", "remotion", "public"),
    os.path.join(_plan_dir, "public"),
    _plan_dir,
) if d]
paths = []
missing = []
for c in deduped:
    if os.path.isfile(c):
        paths.append(c)
    else:
        found = None
        c_str = str(c)
        c_rels = [c_str]
        if c_str.startswith("broll/"):
            c_rels.append(c_str[len("broll/"):])
        for d in base_dirs:
            d_real = os.path.realpath(d)
            for rel in c_rels:
                if os.path.isabs(rel):
                    continue
                p = os.path.realpath(os.path.join(d_real, rel))
                try:
                    contained = os.path.commonpath([d_real, p]) == d_real
                except ValueError:
                    contained = False
                if contained and os.path.isfile(p):
                    found = p; break
            if found:
                break
        if found:
            paths.append(found)
        else:
            missing.append(c)
if missing:
    print(f"unresolved planned B-roll clip(s): {missing[:4]}")
    sys.exit(1)
if not paths:
    _f = plan.get("features")
    feats = _f if isinstance(_f, dict) else {}
    _ftags = [str(x).lower() for x in _f] if isinstance(_f, list) else []
    _broll = plan.get("broll") if isinstance(plan.get("broll"), dict) else {}
    _planned_split = bool(_broll.get("clips")) or any(isinstance(sh, dict) and str(sh.get("layout", "")).startswith("split") for sh in (plan.get("shots") or []))
    _decl_split = bool(feats.get("has_split_broll")) or any("split" in t or "broll" in t or "b-roll" in t for t in _ftags) or _planned_split
    w = ((plan.get("waivers") or {}).get("split_broll") or {}).get("reason") if isinstance(plan.get("waivers"), dict) else None
    if _decl_split and not (isinstance(w, str) and w.strip()):
        print("FAIL split_broll: plan declares split/B-roll (features or broll.clips) but 0 split broll clips resolved")
        sys.exit(1)
    print("0 resolved split broll clips (not expected or waived)")
    sys.exit(0)
cmd = [sys.executable, checker, *paths, "--check-quality", "--uncropped-hud", "--check-luma", "--check-freeze", "--json"]
r = subprocess.run(cmd, capture_output=True, text=True)
if r.stdout.strip():
    raw_out = r.stdout.strip()
    printed = False
    try:
        parsed = json.loads(raw_out)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict) and isinstance(parsed.get("results"), list) and not parsed.get("ok"):
        bad = [item for item in parsed["results"] if isinstance(item, dict) and not item.get("ok")]
        if bad:
            parts = [
                f"{os.path.basename(str(item.get('path') or '?'))}: {'; '.join(' '.join(str(x).split()) for x in (item.get('reasons') or ['failed']))}"
                for item in bad
            ]
            print(f"{len(bad)}/{parsed.get('count', len(parsed['results']))} failed: " + " | ".join(parts))
            printed = True
    if not printed:
        print(raw_out)
if r.returncode != 0 and r.stderr.strip():
    print(r.stderr.strip()[:2000], file=sys.stderr)
sys.exit(r.returncode)
PY
    py presenter_zero_freeze "presenter-visible segment contains frozen/static frames or declares presenter freeze hold" "$VP_PYTHON" - "$F" "$PLAN_JSON" "$W" "$H" "$(hs qa_thresholds.presenter_freeze_max_s)" "$(hs qa_thresholds.presenter_freeze_max_frames)" "$(hs qa_thresholds.presenter_freeze_noise_tol)" "${ALPHA_TIMELINE_JSON:-}" "${ALPHA_VIDEO:-}" <<'PY'
import json, os, subprocess, sys, numpy as np
vid, plan_p, W_s, H_s, max_s_s, max_fr_s, tol_s, alpha_tl_p, alpha_vid = sys.argv[1:10]
W, H = int(W_s), int(H_s)
max_s, max_fr, tol = float(max_s_s), int(max_fr_s), float(tol_s)
has_alpha_vid = bool(alpha_vid and os.path.isfile(alpha_vid))
plan = json.load(open(plan_p, encoding="utf-8"))
for sh in plan.get("shots") or []:
    if isinstance(sh, dict) and (sh.get("freezeStill") is not None or sh.get("freezeAlpha") is not None or sh.get("freezeAtFrame") is not None):
        print(f"shot declares presenter freeze hold: {sh}")
        sys.exit(1)
if not alpha_tl_p:
    cand_tl = plan_p.rsplit(".plan.json", 1)[0] + ".alpha_timeline.json" if plan_p.endswith(".plan.json") else ""
    if cand_tl and os.path.isfile(cand_tl):
        alpha_tl_p = cand_tl
if alpha_tl_p and os.path.isfile(alpha_tl_p):
    tl = json.load(open(alpha_tl_p, encoding="utf-8"))
    for sh in tl.get("shots") or []:
        if isinstance(sh, dict) and (sh.get("freeze_at_frame") is not None or sh.get("freeze_alpha") is not None):
            print(f"alpha_timeline declares presenter freeze hold: {sh}")
            sys.exit(1)

pres_wins = [p for p in (plan.get("presenter") or []) if p.get("layout") in ("presenter", "split")]
if not pres_wins:
    _f = plan.get("features")
    feats = _f if isinstance(_f, dict) else {}
    _ftags = [str(x).lower() for x in _f] if isinstance(_f, list) else []
    _decl_pres = bool(feats.get("has_presenter")) or any("presenter" in t or t == "matte" for t in _ftags) or bool((plan.get("sprite") or {}).get("required") if isinstance(plan.get("sprite"), dict) else False) or any(isinstance(v, dict) and bool(v.get("presenter")) for v in plan.values())
    w = ((plan.get("waivers") or {}).get("presenter_windows") or {}).get("reason") if isinstance(plan.get("waivers"), dict) else None
    if _decl_pres and not (isinstance(w, str) and w.strip()):
        print("FAIL presenter_windows: plan declares a presenter (features or episode.presenter) but 0 presenter windows resolved")
        sys.exit(1)
    print("0 presenter windows in plan (not expected or waived)")
    sys.exit(0)
panel_s = plan.get("split_panel") or ""
sc_y = H / 1920.0
split_y = int(round(float(str(panel_s).split(":")[-1]) * sc_y)) if ":" in str(panel_s) else int(round(H * 0.55))
guard = int(round(120 * sc_y))
split_pres_h = max(64, split_y - guard)
full_pres_h = max(64, int(round(H * 0.65)))

alpha_pix = ""
if has_alpha_vid:
    alpha_pix = subprocess.check_output([
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=pix_fmt", "-of", "csv=p=0", alpha_vid
    ], text=True).strip().splitlines()[0].strip()

bad_msgs = []
for pw in pres_wins:
    s0, s1 = float(pw.get("t0", 0.0)), float(pw.get("t1", 0.0))
    dur = s1 - s0
    if dur <= max_s + 0.05:
        continue
    ch = split_pres_h if pw.get("layout") == "split" else full_pres_h
    sw = max(16, min(160, W) & ~1)
    sh = max(16, int(round(ch * (sw / float(max(1, W))))) & ~1)
    raw = subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-ss", f"{s0:.3f}", "-t", f"{dur:.3f}", "-i", vid,
        "-vf", f"crop={W}:{ch}:0:0,scale={sw}:{sh}:flags=area", "-f", "rawvideo", "-pix_fmt", "gray", "-"
    ])
    fsz = sw * sh
    n = len(raw) // fsz
    if n < 3:
        continue
    arr = np.frombuffer(raw[:n * fsz], np.uint8).reshape(n, sh, sw).astype(np.float32)
    alpha_arr = None
    if has_alpha_vid:
        has_alpha_plane = alpha_pix.startswith(("yuva", "rgba", "bgra", "ya", "gbrap", "abgr", "argb"))
        a_vf = f"crop={W}:{ch}:0:0,alphaextract,scale={sw}:{sh}:flags=area" if has_alpha_plane else f"crop={W}:{ch}:0:0,scale={sw}:{sh}:flags=area"
        araw = subprocess.check_output([
            "ffmpeg", "-nostdin", "-v", "error", "-ss", f"{s0:.3f}", "-t", f"{dur:.3f}", "-i", alpha_vid,
            "-vf", a_vf, "-f", "rawvideo", "-pix_fmt", "gray", "-"
        ])
        na = min(n, len(araw) // fsz)
        if na < 3:
            print(f"ALPHA_VIDEO decoded too few frames ({na}) for {s0:.2f}-{s1:.2f}s")
            sys.exit(1)
        alpha_arr = np.frombuffer(araw[:na * fsz], np.uint8).reshape(na, sh, sw)
        arr = arr[:na]
        n = na
    diffs = np.abs(arr[1:] - arr[:-1])
    if alpha_arr is not None:
        mads = []
        fg_masks = (alpha_arr[1:] > 32) | (alpha_arr[:-1] > 32)
        for idx in range(len(diffs)):
            msk = fg_masks[idx]
            if msk.any():
                mads.append(float(diffs[idx][msk].mean()) / 255.0)
            else:
                mads.append(float(diffs[idx].mean()) / 255.0)
        mads = np.asarray(mads, dtype=np.float32)
    else:
        mads = np.mean(diffs, axis=(1, 2)) / 255.0
    dt = dur / float(max(1, n - 1))
    max_run = 0; cur = 0
    for v in mads:
        if float(v) <= tol:
            cur += 1; max_run = max(max_run, cur)
        else:
            cur = 0
    span_s = max_run * dt
    if max_run > max_fr or span_s > max_s + 1e-6:
        bad_msgs.append(f"{pw.get('layout')}@{s0:.2f}-{s1:.2f}s(static_pairs={max_run},span={span_s:.3f}s)")
print(f"checked {len(pres_wins)} presenter windows (max_frames={max_fr}, max_s={max_s}), bad={bad_msgs[:4]}")
sys.exit(1 if bad_msgs else 0)
PY
    py panel_freeze "presenter or split B-roll panel contains frozen/static stretch masked by overlays" "$VP_PYTHON" - "$F" "$PLAN_JSON" "$W" "$H" "$(hs broll.max_freeze_span_s)" "$(hs broll.max_frozen_pct)" "$(hs broll.freeze_noise_tol)" "$(hs qa_thresholds.presenter_freeze_max_s)" "$(hs qa_thresholds.presenter_freeze_noise_tol)" <<'PY'
import json, subprocess, sys, numpy as np
vid, plan_p, W_s, H_s, b_span_s, b_pct_s, n_tol_s, p_span_s, p_tol_s = sys.argv[1:10]
W, H = int(W_s), int(H_s)
b_span_max, b_pct_max, n_tol, p_span_max, p_tol = float(b_span_s), float(b_pct_s), float(n_tol_s), float(p_span_s), float(p_tol_s)
plan = json.load(open(plan_p, encoding="utf-8"))
panel_s = plan.get("split_panel") or ""
beats_s = plan.get("split_beats") or ""
pres_wins = [p for p in (plan.get("presenter") or []) if p.get("layout") != "endcard"]

def scan_region(ss: float, dur: float, cx: int, cy: int, cw: int, ch: int, span_lim: float, pct_lim: float | None, noise_tol: float):
    sw = max(16, min(160, cw) & ~1)
    sh = max(16, int(round(ch * (sw / float(max(1, cw))))) & ~1)
    raw = subprocess.check_output([
        "ffmpeg", "-nostdin", "-v", "error", "-ss", f"{ss:.3f}", "-t", f"{dur:.3f}", "-i", vid,
        "-vf", f"crop={cw}:{ch}:{cx}:{cy},scale={sw}:{sh}:flags=area", "-f", "rawvideo", "-pix_fmt", "gray", "-"
    ])
    fsz = sw * sh
    n = len(raw) // fsz
    if n < 4:
        return None
    arr = np.frombuffer(raw[:n * fsz], np.uint8).reshape(n, sh, sw).astype(np.float32)
    mads = np.mean(np.abs(arr[1:] - arr[:-1]), axis=(1, 2)) / 255.0
    dt = dur / float(max(1, n - 1))
    max_run = 0; cur = 0; frozen_pairs = 0
    for v in mads:
        if float(v) <= noise_tol:
            cur += 1; frozen_pairs += 1; max_run = max(max_run, cur)
        else:
            cur = 0
    max_s = max_run * dt
    pct = 100.0 * frozen_pairs / float(max(1, len(mads)))
    bad = max_s > span_lim + 1e-6 or (pct_lim is not None and pct > pct_lim + 1e-6)
    return {"bad": bad, "max_s": round(max_s, 3), "pct": round(pct, 1)}

bad_msgs = []; checked = 0
sc_y = H / 1920.0
if beats_s and ":" in str(panel_s):
    split_y = int(round(float(str(panel_s).split(":")[-1]) * sc_y))
    guard = int(round(120 * sc_y))
    bot_guard = int(round(80 * sc_y))
    pres_h = max(64, split_y - guard)
    broll_y = min(H - 64, split_y + guard)
    broll_h = max(64, H - broll_y - bot_guard)
    for tok in str(beats_s).split(","):
        if ":" not in tok:
            continue
        s0, s1 = (float(x) for x in tok.split(":", 1))
        dur = s1 - s0
        if dur < 0.45:
            continue
        checked += 1
        r_b = scan_region(s0, dur, 0, broll_y, W, broll_h, b_span_max, b_pct_max, n_tol)
        if r_b and r_b["bad"]:
            bad_msgs.append(f"split_broll@{s0:.2f}-{s1:.2f}s(max={r_b['max_s']}s,pct={r_b['pct']}%)")
        r_p = scan_region(s0, dur, 0, 0, W, pres_h, p_span_max, None, p_tol)
        if r_p and r_p["bad"]:
            bad_msgs.append(f"split_presenter@{s0:.2f}-{s1:.2f}s(max={r_p['max_s']}s)")

for pw in pres_wins:
    if pw.get("layout") != "presenter":
        continue
    s0, s1 = float(pw.get("t0", 0.0)), float(pw.get("t1", 0.0))
    dur = s1 - s0
    if dur <= p_span_max + 0.1:
        continue
    checked += 1
    r_p = scan_region(s0, dur, 0, 0, W, max(64, int(round(H * 0.65))), p_span_max, None, p_tol)
    if r_p and r_p["bad"]:
        bad_msgs.append(f"presenter@{s0:.2f}-{s1:.2f}s(max={r_p['max_s']}s)")

print(f"checked {checked} panel windows, bad={bad_msgs[:4]}")
sys.exit(1 if bad_msgs else 0)
PY
  fi
  if [ -n "${COLD_OPEN_S:-}" ]; then echo "NOTE cold_open COLD_OPEN_S is ignored: the cold open is read from PLAN_JSON (exported by the composition)"; fi
}

stage_5_sections() {
  if [ -n "${SECTIONS:-}" ]; then
    SEG="$HERE/../../loudness-mastering/scripts/segment_loudness.sh"; vals=""; seg_fail=0
    for s in $SECTIONS; do
      seg_name=${s%%:*}
      if seg_out=$(bash "$SEG" "$F" "$s" 2>/dev/null); then
        v=$(awk -v nm="$seg_name" '$1==nm{for(i=1;i<=NF;i++) if($i~/^I=/){sub(/^I=/,"",$i); print $i; exit}}' <<<"$seg_out")
      else
        v=""; seg_fail=1
      fi
      if [ -z "${v:-}" ] || [ "${v:-N/A}" = "N/A" ]; then seg_fail=1; fi
      echo "section $s I=${v:-N/A}"; vals="$vals ${v:-nan}"
    done
    py section_loudness "voiced sections differ by more than house qa_thresholds.section_spread_lu" "$VP_PYTHON" - "$(hs qa_thresholds.section_spread_lu)" "$seg_fail" $vals <<'PY'
import math, sys
lim = float(sys.argv[1]); seg_fail = int(sys.argv[2]); raw = sys.argv[3:]
if seg_fail:
    print("segment_loudness failed or returned missing I=", raw); sys.exit(1)
v = [float(x) for x in raw if x not in ("nan", "N/A") and math.isfinite(float(x)) and float(x) > -40]
if len(v) < 2: print(f"only {len(v)} measurable sections of {len(raw)}"); sys.exit(2)
sys.exit(0 if max(v) - min(v) <= lim else 1)
PY
  fi
}

stage_6_bfs() {
  # Black, frozen or silent stretches: a black clip with a loud tone must never pass
  BFS=$(ffmpeg -hide_banner -nostats -i "$F" -vf "blackdetect=d=$(hs qa_thresholds.black_max_s):pix_th=0.10,freezedetect=n=0.003:d=$(hs qa_thresholds.freeze_max_s)" -af "silencedetect=n=$(hs qa_thresholds.silence_noise_db)dB:d=$(hs qa_thresholds.silence_max_s)" -f null - 2>&1)
  grep -q "black_start" <<<"$BFS" && chk black bad "$(grep -o 'black_start:[^ ]* black_end:[^ ]*' <<<"$BFS" | head -2 | tr '\n' ' ')" || chk black ok
  grep -q "freeze_start" <<<"$BFS" && chk freeze bad "$(grep -o 'freeze_start: [^ ]*' <<<"$BFS" | head -2 | tr '\n' ' ')" || chk freeze ok
  grep -q "silence_start" <<<"$BFS" && chk silence bad "$(grep -o 'silence_start: [^ ]*' <<<"$BFS" | head -2 | tr '\n' ' ')" || chk silence ok
}

stage_7_vq() {
  local vq_src="${VQ_TARGET:-${SELFIE_RESTORE_PLATE:-$F}}"
  if [ -n "${VQ_ROIS:-}" ]; then
    ROIARGS=(); for r in $VQ_ROIS; do ROIARGS+=(--roi "$r"); done
    if VQ=$("$VP_PYTHON" "$HERE/vqmetrics.py" "$vq_src" --ss "${VQ_SS:-0}" --t "${VQ_T:-8}" "${ROIARGS[@]}" 2>/dev/null) && [ -n "$VQ" ] && [ "$VQ" != "{}" ]; then
      VQOUT=$("$VP_PYTHON" - "$VQ" "$HS" <<'PY'
import json, math, subprocess, sys
m = json.loads(sys.argv[1])
q = json.loads(subprocess.check_output([sys.executable, sys.argv[2], "get", "qa_thresholds"], text=True, timeout=30))
for roi, v in m.items():
    if roi.startswith("face"):
        print(f"{roi}_speckle", "ok" if v["speckle_pct"] <= q["face_speckle_pct_max"] else "bad", f"{v['speckle_pct']}%>{q['face_speckle_pct_max']}%")
        lo, hi = q["face_mean_y"]
        print(f"{roi}_luma", "ok" if lo <= v["yavg"] <= hi else "bad", f"Y={v['yavg']}_want_{lo}-{hi}")
        if "chroma_sigma" in v:
            cs = float(v["chroma_sigma"])
            cmax = q.get("cheek_chroma_sigma_max")
            ok_c = math.isfinite(cs) and (cmax is None or cs <= float(cmax))
            print(f"{roi}_chroma_sigma", "ok" if ok_c else "bad", f"cheek_chroma_sigma={cs}")
    else:
        print(f"{roi}_boil", "ok" if v["tdiff_hp"] <= q["static_boil_tdiff_hp_max"] else "bad", f"tdiff_hp={v['tdiff_hp']}>{q['static_boil_tdiff_hp_max']}")
PY
) || VQOUT="picture_metrics bad metric_parse_crashed"
      [ -n "$VQOUT" ] || VQOUT="picture_metrics bad no_metrics"
      while read -r name verdict detail; do chk "$name" "$verdict" "$detail"; done <<<"$VQOUT"
    else chk picture_metrics bad "vqmetrics crashed or returned nothing"; fi
  fi
  if [ -n "${SELFIE_RESTORE_RAW:-}" ]; then
    local sr_target="${SELFIE_RESTORE_PLATE:-${VQ_TARGET:-$F}}"
    local sr_json="${SELFIE_RESTORE_QA_JSON:-$TD/selfie_restore_qa.json}"
    local sr_bg_args=()
    if [ -n "${ALPHA_VIDEO:-}" ] || [ -n "${VQ_TARGET:-}" ]; then sr_bg_args=(--has-replacement-bg); fi
    if SR_OUT=$("$VP_PYTHON" "$HERE/../../selfie-cam-restore/scripts/selfie_restore_qa.py" --raw "$SELFIE_RESTORE_RAW" --restored "$sr_target" --ss "${VQ_SS:-0}" --t "${VQ_T:-8}" "${sr_bg_args[@]}" --json "$sr_json" 2>&1); then
      chk selfie_restore_qa ok
    else
      chk selfie_restore_qa bad "selfie_restore_qa failed (character_detail_retention < $(hs qa_thresholds.character_detail_retention_min) or SSIM/skin/speckle): $SR_OUT"
    fi
  fi
  if [ -n "${SKINHUE_CROP:-}" ] && [ -f "$HERE/skinhue.py" ]; then
    py skinhue_iline "skin-tone CbCr hue off BT.709 123 deg I-line" \
      "$VP_PYTHON" "$HERE/skinhue.py" "$F" \
      --ss "${SKINHUE_SS:-4}" --crop "$SKINHUE_CROP" \
      --vectorscope-iline --iline-tol "${SKINHUE_ILINE_TOL:-8.0}"
  elif [ "$PROFILE" = short ]; then
    echo "SKIP skinhue_iline: SKINHUE_CROP unset"
  fi
  if [ -n "${HSV_REF:-}" ] && [ -f "$HERE/hsv_compare.py" ]; then
    case "$HSV_REF" in
      -*) chk hsv_compare bad "HSV_REF cannot start with '-': $HSV_REF" ;;
      *)
        if [ ! -f "$HSV_REF" ]; then
          chk hsv_compare bad "HSV_REF not found: $HSV_REF"
        else
          local _hsv_args=(--aspect "${HSV_ASPECT:-auto}" --json)
          [ -n "${HSV_SS:-}" ] && _hsv_args+=(--ss "$HSV_SS")
          [ -n "${HSV_STACK_OUT:-}" ] && _hsv_args+=(--stack-out "$HSV_STACK_OUT")
          py hsv_compare "4x4 HSV S/V delta exceeded threshold vs HSV_REF" \
            "$VP_PYTHON" "$HERE/hsv_compare.py" "${_hsv_args[@]}" -- "$HSV_REF" "$F"
        fi ;;
    esac
  fi
}

stage_8_matte_and_halo() {
  if [ -n "${ALPHA_VIDEO:-}" ] && [ -n "${SOURCE_VIDEO:-}" ]; then
    local _sh_err="$TD/alpha_shimmer.err"
    if SH=$("$VP_PYTHON" "$HERE/alpha_shimmer.py" "$ALPHA_VIDEO" "$SOURCE_VIDEO" 2>"$_sh_err"); then
      "$VP_PYTHON" -c "import math,sys; v=float(sys.argv[1]); sys.exit(0 if math.isfinite(v) and v <= float(sys.argv[2]) else 1)" "$SH" "$(hs qa_thresholds.alpha_edge_shimmer_max)" && chk alpha_shimmer ok "$SH" || chk alpha_shimmer bad "$SH > $(hs qa_thresholds.alpha_edge_shimmer_max)"
    else
      local _sh_msg
      _sh_msg=$(tr '\n' ' ' <"$_sh_err" 2>/dev/null | cut -c1-300)
      chk alpha_shimmer bad "${_sh_msg:-alpha_shimmer exited non-zero}"
    fi
  fi
  if [ -n "${ALPHA_VIDEO:-}" ]; then
    if need matte_flicker MATTE_ALPHA MATTE_SOURCE; then
      _MF_VIS=()
      if [ -n "${ALPHA_TIMELINE_JSON:-}" ] && [ -f "$ALPHA_TIMELINE_JSON" ]; then
        _MF_VIS=(--visibility-json "$ALPHA_TIMELINE_JSON")
      elif [ -n "${PLAN_JSON:-}" ] && [ -f "${PLAN_JSON%.plan.json}.alpha_timeline.json" ]; then
        _MF_VIS=(--visibility-json "${PLAN_JSON%.plan.json}.alpha_timeline.json")
      fi
      py matte_flicker "the matte flickers, flashes or fogs over house qa_thresholds.matte_flicker (edge shimmer, flash frames, holes, face alpha, room fog)" "$VP_PYTHON" "$HERE/../../video-matting-flicker-free/scripts/matte_flicker.py" "$MATTE_ALPHA" "$MATTE_SOURCE" --size 540x960 ${MATTE_FACE_BOXES:+--face-boxes "$MATTE_FACE_BOXES"} "${_MF_VIS[@]}"
    fi
  fi
  if need edge_halo ALPHA_VIDEO; then
    OUT=$("$VP_PYTHON" "$HERE/edge_halo.py" "$ALPHA_VIDEO" "$F" 2>&1); rc=$?
    case $rc in 0) echo "PASS edge_halo INTERIM (non-blocking until calibrated; coloured-rim metric within house qa_thresholds.edge_halo.max): $OUT";;
      1) echo "WARN edge_halo INTERIM (non-blocking until calibrated): coloured rim above house qa_thresholds.edge_halo.max, review 2x edge crops: $OUT";;
      3) echo "WARN edge_halo INTERIM (non-blocking): fewer presenter-edge frames than house qa_thresholds.edge_halo.min_frames: $OUT";;
      *) chk edge_halo bad "check crashed or bad input: $OUT";; esac
  fi
}

stage_9_alpha_framing() {
  local jit_raw="${SELFIE_RESTORE_RAW:-${SOURCE_PLATE:-}}"
  local jit_proc="${SELFIE_RESTORE_PLATE:-${VQ_TARGET:-}}"
  if [ -n "$jit_raw" ] && [ -n "$jit_proc" ] && [ -f "$jit_raw" ] && [ -f "$jit_proc" ]; then
    local _jit_out="$TD/jitter_vs_raw.json"
    local _jit_boxes="${JITTER_FACE_BOXES:-${MATTE_FACE_BOXES:-}}"
    local jit_man="${POLISH_MANIFEST_JSON:-}"
    if [ -z "$jit_man" ]; then
      local _jit_base="${jit_proc##*/}"
      local _jit_stem="$jit_proc"
      case "$_jit_base" in *.*) _jit_stem="${jit_proc%.*}" ;; esac
      [ -f "${_jit_stem}.polish_manifest.json" ] && jit_man="${_jit_stem}.polish_manifest.json"
    fi
    py jitter_vs_raw "processed presenter plate injects shake vs raw take (5-15 Hz PSD / acc RMS / velocity reversals / tripod bypass)" "$VP_PYTHON" "$HERE/jitter_gate.py" "$jit_raw" "$jit_proc" ${_jit_boxes:+--face-boxes "$_jit_boxes"} ${jit_man:+--polish-manifest "$jit_man"} --out "$_jit_out"
    [ -z "${JITTER_GATE_JSON:-}" ] && [ -f "$_jit_out" ] && export JITTER_GATE_JSON="$_jit_out"
  elif [ "$PROFILE" = short ]; then
    _w=$(plan_waiver jitter_vs_raw || true)
    if [ -n "$_w" ]; then echo "WAIVED jitter_vs_raw: $_w"
    else chk jitter_vs_raw bad "not checked: SELFIE_RESTORE_RAW/SOURCE_PLATE and SELFIE_RESTORE_PLATE/VQ_TARGET required for QA_PROFILE=short (or declare waivers.jitter_vs_raw.reason in plan)"; fi
  else
    echo "SKIP jitter_vs_raw: missing SELFIE_RESTORE_RAW/SOURCE_PLATE or SELFIE_RESTORE_PLATE/VQ_TARGET (QA_PROFILE=$PROFILE)"
  fi
  if [ -n "${ALPHA_VIDEO:-}" ]; then
    pyl alpha_vs_render "ALPHA_VIDEO does not match the final (frame count, presenter missing in the plan's presenter windows, or the alpha is geometrically misaligned with the presenter in the final)" "$VP_PYTHON" "$HERE/alpha_check.py" "$ALPHA_VIDEO" "$F" ${PLAN_JSON:+--plan "$PLAN_JSON"} ${ALPHA_TRACK_JSON:+--track-json "$ALPHA_TRACK_JSON"}
  fi
  if need face_keepout OVERLAYS_JSON ALPHA_VIDEO CLEAN_RENDER; then
    py face_keepout "an overlay covers the tracked face+hair keep-out" "$VP_PYTHON" "$HERE/overlay_face_overlap.py" "$OVERLAYS_JSON" --alpha "$ALPHA_VIDEO" --render "$F" --clean "$CLEAN_RENDER" ${ALPHA_TRACK_JSON:+--track-json "$ALPHA_TRACK_JSON"}
  fi
  if need framing_stability ALPHA_VIDEO; then
    pyl framing_stability "presenter bounces vertically against the background (stabilise the plate)" "$VP_PYTHON" "$HERE/framing_stability.py" "$ALPHA_VIDEO" ${ALPHA_TRACK_JSON:+--track-json "$ALPHA_TRACK_JSON"}
  fi
  if [ -n "${SPLIT_PANEL:-}" ] || [ "$PROFILE" = short ]; then
    if need split_headroom ALPHA_VIDEO SPLIT_PANEL; then
      OUT=$("$VP_PYTHON" "$HERE/split_headroom.py" "$ALPHA_VIDEO" --panel "$SPLIT_PANEL" --size "${W}x${H}" ${SOURCE_ALPHA:+--source-alpha "$SOURCE_ALPHA"} ${SPLIT_BEATS:+--beats "$SPLIT_BEATS"} ${ALPHA_TRACK_JSON:+--track-json "$ALPHA_TRACK_JSON"} ${SOURCE_FEASIBILITY_JSON:+--source-feasibility "$SOURCE_FEASIBILITY_JSON"} ${PLAN_JSON:+--plan "$PLAN_JSON"} 2>&1); rc=$?
      case $rc in 0) chk split_headroom ok;;
        1)
          if [ -z "${SOURCE_FEASIBILITY_JSON:-}" ] || [ ! -f "${SOURCE_FEASIBILITY_JSON:-}" ]; then
            chk split_headroom bad "unclassified: feasibility scan missing; head/hair outside the top panel or under the house headroom: $OUT"
          else
            chk split_headroom bad "head/hair outside the top panel or under the house headroom: $OUT"
          fi;;
        3) echo "WARN split_headroom RESHOOT_FLAG SOURCE_CROPPED_HAIR (reshoot needed, not an edit FAIL): $OUT"; chk split_headroom ok;;
        4) echo "WARN INPUT-LIMITED split_headroom (unzoomed source framing limit; thresholds unchanged): $OUT";;
        *) chk split_headroom bad "check crashed or bad input: $OUT";; esac
      grep -q '"source_checked": false' <<<"$OUT" && echo "WARN split_headroom SOURCE_ALPHA not given: source-cropped hair not checked"
    fi
  fi
  if need headroom ALPHA_VIDEO; then
    OUT=$("$VP_PYTHON" "$HERE/headroom.py" "$ALPHA_VIDEO" --size "${W}x${H}" ${PLAN_JSON:+--plan "$PLAN_JSON"} ${SPLIT_PANEL:+--split-panel "$SPLIT_PANEL"} ${SPLIT_BEATS:+--split-beats "$SPLIT_BEATS"} ${SOURCE_ALPHA:+--source-alpha "$SOURCE_ALPHA"} --video "$F" --require-eye-line 2>&1); rc=$?
    case $rc in 0) chk headroom ok;; 1) inlim headroom "headroom or eye line outside the house band (framing.headroom, framing.eye_line)" "$OUT";;
      3) echo "WARN headroom RESHOOT_FLAG SOURCE_CROPPED_HAIR (reshoot needed, not an edit FAIL): $OUT"; chk headroom ok;;
      *) chk headroom bad "check crashed or bad input: $OUT";; esac
    grep -q '"source_checked": false' <<<"$OUT" && echo "WARN headroom SOURCE_ALPHA not given: source-cropped hair not checked"
  fi
}

stage_10_cfr_gen() {
  CFRJ=$(hs qa_thresholds.cfr_max_jitter_frames)
  OUT=$("$VP_PYTHON" "$HERE/cfr_check.py" "$F" --max-jitter "$CFRJ" 2>&1) && chk final_cfr ok || chk final_cfr bad "$OUT"
  if [ -n "${SOURCE_PLATE:-}" ]; then
    OUT=$("$VP_PYTHON" "$HERE/cfr_check.py" "$SOURCE_PLATE" --max-jitter "$CFRJ" 2>&1) && chk source_cfr ok || chk source_cfr bad "source plate is VFR, conform to CFR first: $OUT"
  fi
  if [ "${BITSTREAM_COLOR_CHECK:-0}" = "1" ] && [ -f "$HERE/bitstream_color_and_flash_check.py" ]; then
    local _bc_flag="--color-only"
    [ "${PROFILE}" = "short" ] && _bc_flag=""
    OUT=$("$VP_PYTHON" "$HERE/bitstream_color_and_flash_check.py" "$F" ${_bc_flag:+"$_bc_flag"} 2>&1) && chk bitstream_color_forensics ok || chk bitstream_color_forensics bad "$OUT"
  fi
  local _paja="$HERE/../../motion-compositing-and-joins/scripts/pace_and_join_audit.py"
  if [ -f "$_paja" ]; then
    if [ -n "${EDIT_JSON:-}" ]; then
      if [ -f "$EDIT_JSON" ]; then
        py edit_rehearsal "edit.json rehearsal failed" "$VP_PYTHON" "$_paja" --rehearse "$EDIT_JSON" --out "${TD}/edit_rehearsal.json"
      else
        chk edit_rehearsal bad "EDIT_JSON not found: $EDIT_JSON"
      fi
    fi
    if [ -n "${PACE_OUT_JSON:-}" ]; then
      local _pf_args=()
      [ "${PACE_FAIL_ON_QUIET:-0}" = "1" ] && _pf_args=(--fail-on-quiet)
      py pace_audit "rough-cut pace audit failed" "$VP_PYTHON" "$_paja" --pace "$F" --out "$PACE_OUT_JSON" --tail "${PACE_TAIL_S:-1.2}" --window "${PACE_WINDOW_S:-1.4}" "${_pf_args[@]}"
    fi
    if [ -n "${JOINS_JSON:-}" ]; then
      if [ -f "$JOINS_JSON" ]; then
        py joins_audit "64-cell join/defect audit failed" "$VP_PYTHON" "$_paja" --joins "$F" --joins-json "$JOINS_JSON" --out "${TD}/joins_audit.json" ${JOIN_STRIPS_DIR:+--strips-dir "$JOIN_STRIPS_DIR"}
      else
        chk joins_audit bad "JOINS_JSON not found: $JOINS_JSON"
      fi
    fi
  fi
  GEN=$("$VP_PYTHON" "$HERE/../../../shared/scripts/lossy_generation.py" get "$F" 2>/dev/null || true); GMAX=$(hs qa_thresholds.max_lossy_generations)
  if [ -n "$GEN" ]; then
    [ "$GEN" -le "$GMAX" ] 2>/dev/null && chk lossy_generations ok || chk lossy_generations bad "$GEN lossy generations > $GMAX (one lossless-to-final chain only)"
  elif [ "${GEN_REQUIRED:-}" = 1 ] || { [ -z "${GEN_REQUIRED:-}" ] && [ "$PROFILE" = short ]; }; then
    _w=$(plan_waiver lossy_generations || true)
    if [ -n "$_w" ]; then echo "WAIVED lossy_generations: $_w"
    else chk lossy_generations bad "no retro_lossy_generations tag on the final (tag render or declare waivers.lossy_generations.reason in plan)"; fi
  else echo "NOTE lossy_generations unknown (no retro_lossy_generations tag); set GEN_REQUIRED=1 to enforce"; fi
}

STAGES=(
  stage_1_bgm
  stage_2_captions
  stage_3_text_align
  stage_4_plan
  stage_5_sections
  stage_6_bfs
  stage_7_vq
  stage_8_matte_and_halo
  stage_9_alpha_framing
  stage_10_cfr_gen
)

if [ "$QA_WORKERS_EFF" -le 1 ]; then
  for fn in "${STAGES[@]}"; do
    "$fn"
  done
else
  export OMP_NUM_THREADS=2 OPENBLAS_NUM_THREADS=2
  PIDS=()
  for idx in "${!STAGES[@]}"; do
    fn="${STAGES[$idx]}"
    (
      fail=0
      "$fn" >"$TD/s_${idx}.out" 2>&1
      printf '%s\n' "$fail" >"$TD/s_${idx}.fail"
    ) &
    pid=$!
    PIDS[$idx]=$pid
    if command -v renice >/dev/null 2>&1; then renice -n 10 -p "$pid" >/dev/null 2>&1 || true; fi
    if [ "$idx" -ge "$QA_WORKERS_EFF" ]; then
      wait "${PIDS[$((idx - QA_WORKERS_EFF))]}" || true
    fi
  done
  for idx in "${!STAGES[@]}"; do
    wrc=0
    wait "${PIDS[$idx]}" || wrc=$?
    [ -f "$TD/s_${idx}.out" ] && cat "$TD/s_${idx}.out"
    if [ "$wrc" -ne 0 ] || [ ! -f "$TD/s_${idx}.fail" ] || [ "$(cat "$TD/s_${idx}.fail")" != "0" ]; then
      fail=1
    fi
  done
fi
if [ -n "${QA_SHEETS_DIR:-}" ] && [ -f "$HERE/qa_sheets.sh" ]; then
  if ! bash "$HERE/qa_sheets.sh" "$F" "$QA_SHEETS_DIR" >/dev/null 2>&1; then
    chk qa_sheets bad "failed to generate contact sheets under $QA_SHEETS_DIR"
  fi
fi
# episode-pack-contract (qa stage): after the contact sheets this gate generates, so a first QA pass is not failed for sheets it is about to write
if [ -f "$HERE/../../episode-pack-contract/scripts/pack_check.py" ]; then
  if [ -n "${PACK_DIR:-}" ]; then
    py episode_pack_contract "episode-pack-contract qa checks failed" "$VP_PYTHON" "$HERE/../../episode-pack-contract/scripts/pack_check.py" --pack-dir "$PACK_DIR" --stage qa ${BRAND_REGISTRY:+--registry "$BRAND_REGISTRY"}
  elif [ "$PROFILE" = short ]; then
    chk episode_pack_contract bad "not checked: PACK_DIR is required for QA_PROFILE=short (episode-pack-contract qa stage)"
  else
    echo "SKIP episode_pack_contract: missing PACK_DIR (QA_PROFILE=$PROFILE)"
  fi
fi
if [ -n "${PACK_DIR:-}" ] && [ -f "$HERE/../../../shared/scripts/render_scratch.py" ]; then
  "$VP_PYTHON" "$HERE/../../../shared/scripts/render_scratch.py" report --episode-dir "$PACK_DIR"
fi
if [ "$fail" -ne 0 ]; then echo "NEXT_ACTION: FIX_AND_RERENDER (run shared/scripts/production_loop.py triage)"; else echo "NEXT_ACTION: INSPECT_QA_PACK_AND_RUN_PUBLISH_GATE"; fi
echo "I=$I LUFS TP=$P dBTP dur=$D s"; exit $fail
