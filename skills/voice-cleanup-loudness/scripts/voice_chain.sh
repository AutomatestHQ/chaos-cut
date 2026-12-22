#!/usr/bin/env bash
# Commercial-safe studio voice chain:
#   raw -> normalize house-SR mono -> [optional Demucs vocals]
#       -> [transient-preserving spectral late-reverb suppression]
#       -> [DeepFilterNet3 house denoise.deepfilternet_atten_lim_db via VP_BIN_DIR/deep-filter or ENDUB_DFN_PYTHON]
#       -> [88/12 high-passed wet/dry naturalness blend] -> [card-aligned polish EQ + 3:1 compressor + presence + de-esser]
#       -> linear gain to TARGET -> 4x oversampled limiter -> 24-bit PCM -> measure + optional pipeline telemetry.
#   (--studio routes to podcast_voice_isolator.py --studio-dereverb: v1_voice_edit chain — spectral dereverb + MossFormer2_SE_48K + DFN3 (house denoise.deepfilternet_atten_lim_db) + studio remaster + zero-lag sync; NARA-WPE off by default per 02b #162, opt in via podcast_voice_isolator.py --use-wpe.)
#
# Usage: [--studio] [--condenser-polish] [--telemetry-report PATH] [--telemetry-json PATH] [--] voice_chain.sh RAW.wav OUT.wav [DEMUCS=1|0] [TARGET_I=house loudness.integrated_lufs]
# Env toggles (house defaults):
#   DEMUCS:        3rd positional arg (1 = run Demucs htdemucs for music/heavy cafe bleed; 0 = skip for clean/normal rooms)
#   DEREVERB=1     run transient-preserving spectral late-reverb tail suppression before DFN3; 0 = skip
#   DFN=1          run DeepFilterNet3 at house denoise.deepfilternet_atten_lim_db; 0 = skip
#   DFN_ATTEN_LIM  override attenuation limit dB (defaults to house denoise.deepfilternet_atten_lim_db)
#   WET_DRY=0.88   parallel wet/dry mix when DFN=1 (0.88 = 88% denoised + 12% high-passed dry; 1.0 = 100% wet; 0.0 = dry)
#   POLISH=1       card-aligned EQ (-2.8 dB @ 280 Hz) + 3:1 compressor (10/100 ms) + presence + de-esser; 0 = highpass=f=80:poles=2 only
# Banned filters: NEVER use afftdn (dulls HF) or single-pass/dynamic loudnorm.
set -euo pipefail
usage() { echo "Usage: [--studio] [--condenser-polish] [--telemetry-report PATH] [--telemetry-json PATH] [--] voice_chain.sh RAW.wav OUT.wav [DEMUCS=1|0] [TARGET_I]" >&2; }
STUDIO=0
CONDENSER_POLISH="${CONDENSER_POLISH:-0}"
TELEMETRY_REPORT="${TELEMETRY_REPORT:-}"
TELEMETRY_JSON="${TELEMETRY_JSON:-}"
while [[ $# -gt 0 ]]; do
  case "${1:-}" in
    --studio) STUDIO=1; shift ;;
    --condenser-polish) CONDENSER_POLISH=1; shift ;;
    --telemetry-report) TELEMETRY_REPORT="${2:?--telemetry-report value}"; shift 2 ;;
    --telemetry-json) TELEMETRY_JSON="${2:?--telemetry-json value}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    --) shift; break ;;
    -*) echo "voice_chain: unknown option $1" >&2; usage; exit 2 ;;
    *) break ;;
  esac
done
HERE=$(cd "$(dirname "$0")" && pwd)
source "$HERE/../../../shared/scripts/cli_path_guard.sh"
hs() { "${VP_PY:-python3}" "$HERE/../../../shared/scripts/house_standards.py" get "$1"; }   # house numbers: no literal fallback

[[ $# -ge 2 ]] || { usage; exit 2; }
RAW=$1; OUT=$2; DEM=${3:-1}; TI=${4:-$(hs loudness.integrated_lufs)}
vp_guard_io "voice_chain" "$RAW" "$OUT" || { usage; exit 2; }

VP_BIN_DIR="${VP_BIN_DIR:-$HOME/.local/bin}"
export PATH="$VP_BIN_DIR:$PATH"

if [[ -n "${VIDEO_AI_PYTHON:-}" ]]; then
  VP_PY="$VIDEO_AI_PYTHON"
elif [[ -x "$HOME/.local/share/uv-envs/video-ai/bin/python3" ]]; then
  VP_PY="$HOME/.local/share/uv-envs/video-ai/bin/python3"
elif [[ -x "$HERE/../../../.venv/bin/python3" ]]; then
  VP_PY="$HERE/../../../.venv/bin/python3"
else
  VP_PY=$(command -v python3 2>/dev/null || echo python3)
fi

if [[ -n "${REQUIRE_NEURAL:-}" ]]; then
  REQ_NEURAL="$REQUIRE_NEURAL"
elif [[ "${CHAOSCUT_ALLOW_CPU_TESTS:-0}" == "1" ]]; then
  REQ_NEURAL=0
else
  REQ_NEURAL=1
fi

if [[ "$STUDIO" -eq 1 ]]; then
  STUDIO_WORK=$(mktemp -d)
  trap 'rm -rf "$STUDIO_WORK"' EXIT
  TELEM_ARGS=()
  [[ -n "$TELEMETRY_REPORT" ]] && TELEM_ARGS+=(--telemetry-report "$TELEMETRY_REPORT")
  [[ -n "$TELEMETRY_JSON" ]] && TELEM_ARGS+=(--telemetry-json "$TELEMETRY_JSON")
  REQ_NEURAL_ARGS=()
  if [[ "$REQ_NEURAL" != "0" ]]; then
    REQ_NEURAL_ARGS+=(--require-neural)
  fi
  "$VP_PY" "$HERE/../../../shared/scripts/podcast_voice_isolator.py" "$RAW" "$OUT" --workdir "$STUDIO_WORK" --studio-dereverb "${REQ_NEURAL_ARGS[@]}" --target-i "$TI" "${TELEM_ARGS[@]}"
  if [[ "$CONDENSER_POLISH" -eq 1 && -f "$HERE/condenser_voice_polish.py" ]]; then
    "$VP_PY" "$HERE/condenser_voice_polish.py" "$OUT" "$STUDIO_WORK/condenser.wav" >/dev/null && mv "$STUDIO_WORK/condenser.wav" "$OUT"
    if [[ -n "$TELEMETRY_JSON" && -f "$TELEMETRY_JSON" ]]; then
      "$VP_PY" - "$TELEMETRY_JSON" "$OUT" <<'PY'
import hashlib, json, sys
from pathlib import Path
tp, out_p = Path(sys.argv[1]), Path(sys.argv[2])
data = json.loads(tp.read_text(encoding="utf-8"))
h = hashlib.sha256()
with out_p.open("rb") as fh:
    for chunk in iter(lambda: fh.read(1 << 20), b""):
        h.update(chunk)
data["prePolishOutputSha256"] = data.get("outputSha256", "")
data["outputSha256"] = h.hexdigest()
data["condenserPolishApplied"] = True
tp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
PY
    fi
  fi
  bash "$HERE/../../loudness-mastering/scripts/measure_loudness.sh" "$OUT"
  exit 0
fi

T_VC_START=$("$VP_PY" -c 'import time; print(time.monotonic())')
# Capture explicit overrides BEFORE applying house defaults (fixes dead quiet-room guard!)
DFN_ATTEN_EXPLICIT=0; [[ -n "${DFN_ATTEN_LIM:-}" ]] && DFN_ATTEN_EXPLICIT=1
WET_DRY_EXPLICIT=0; [[ -n "${WET_DRY:-}" ]] && WET_DRY_EXPLICIT=1

DEREVERB=${DEREVERB:-1}
DFN=${DFN:-1}
DFN_ATTEN_LIM=${DFN_ATTEN_LIM:-$(hs denoise.deepfilternet_atten_lim_db)}
WET_DRY=${WET_DRY:-0.88}
POLISH=${POLISH:-1}
SR=$(hs qa_thresholds.audio_sample_rate_hz)
LIM_DB=$(hs loudness.limiter_dbfs)
LIM_LIN=$("$VP_PY" -c "import sys; print(round(10**(float(sys.argv[1])/20), 4))" "$LIM_DB")
STEM=${OUT%.wav}
TMPDIR_VC=$(mktemp -d)
trap 'rm -rf "$TMPDIR_VC"' EXIT

# Stage 0/1: Optional Demucs vocal isolation, then normalize to mono house sample rate for Stage 2/3 parity.
SRC_RAW=$RAW
if [ "$DEM" = 1 ]; then
  "$VP_PY" "$HERE/demucs_vocals.py" "$RAW" "${STEM}_vocals.wav"
  SRC_RAW=${STEM}_vocals.wav
fi
NICE_PFX=()
command -v nice >/dev/null 2>&1 && NICE_PFX=(nice -n 10)
SRC="$TMPDIR_VC/src_mono.wav"
"${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_threads 2 -threads 4 -i "$SRC_RAW" -ar "$SR" -ac 1 -c:a pcm_s24le "$SRC"

# Quiet-room guard (Issue #108 W2 / #103 §1): if raw p10 <= -65.0 dBFS, avoid over-crushing room tone below -74 dBFS
if ! RAW_P10_DB=$("$VP_PY" - "$SRC" "$SR" 2>"$TMPDIR_VC/p10.err" <<'PY'
import sys, wave, numpy as np
p, sr = sys.argv[1], int(sys.argv[2])
with wave.open(p, "rb") as wf:
    raw = wf.readframes(wf.getnframes())
    sw = wf.getsampwidth()
if sw == 3:
    b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)
    s = (b[:, 0].astype(np.int32) | (b[:, 1].astype(np.int32) << 8) | (b[:, 2].astype(np.int32) << 16))
    s = np.where(s >= 0x800000, s - 0x1000000, s)
    y = s.astype(np.float32) / 8388608.0
elif sw == 2:
    y = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
else:
    y = np.frombuffer(raw, dtype=np.float32)
hop, win = max(1, int(0.02 * sr)), max(1, int(0.04 * sr))
if len(y) < win:
    print("-50.0"); sys.exit(0)
rms = [np.sqrt(np.mean(y[i:i + win] ** 2) + 1e-12) for i in range(0, len(y) - win + 1, hop)]
db = 20.0 * np.log10(np.asarray(rms, dtype=np.float64) + 1e-12)
print(f"{float(np.percentile(db, 10)):.2f}")
PY
); then
  echo "voice_chain.sh: error: RAW_P10_DB measurement failed: $(cat "$TMPDIR_VC/p10.err")" >&2
  exit 1
fi
QUIET_ROOM=$("$VP_PY" -c "import sys; print(1 if float(sys.argv[1]) <= -65.0 else 0)" "$RAW_P10_DB")
if [ "$QUIET_ROOM" = 1 ]; then
  if [ "$DFN_ATTEN_EXPLICIT" = 0 ]; then
    DFN_ATTEN_LIM=$("$VP_PY" -c "import sys; print(min(float(sys.argv[1]), 12.0))" "$DFN_ATTEN_LIM")
  fi
  if [ "$WET_DRY_EXPLICIT" = 0 ]; then
    WET_DRY=$("$VP_PY" -c "import sys; print(min(float(sys.argv[1]), 0.65))" "$WET_DRY")
  fi
fi

# Stage 1b: Transient-preserving spectral late-reverb suppression (tucks 32-220 ms room slapback without comb filtering)
PRE_DFN=$SRC
DEREVERB_RAN=0
if [ "$DEREVERB" = 1 ] && [ "$QUIET_ROOM" = 0 ]; then
  DR_OUT="$TMPDIR_VC/dereverb.wav"
  if "$VP_PY" - "$SRC" "$DR_OUT" "$SR" "$HERE/../../../shared/scripts" <<'PY'; then
import sys
from pathlib import Path
src_p, dst_p, sr, shared_dir = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
sys.path.insert(0, shared_dir)
import soundfile as sf
import podcast_voice_isolator as pvi
y, _ = sf.read(str(src_p), dtype="float32")
y_dr, _ = pvi.stage1b_spectral_dereverb_48k(y, sr=sr)
sf.write(str(dst_p), y_dr, sr, subtype="PCM_24")
PY
    PRE_DFN=$DR_OUT
    DEREVERB_RAN=1
  else
    echo "voice_chain.sh: warning: Stage 1b spectral dereverb failed; continuing without dereverb" >&2
  fi
fi

# Stage 2: House Neural Denoise (DeepFilterNet3 via VP_BIN_DIR/deep-filter or ENDUB_DFN_PYTHON dfn3 venv or system python).
DENOISED=$PRE_DFN
DFN_RAN=0
DFN_BACKEND="none"
DFN_CLI=$(command -v deep-filter 2>/dev/null || true)
if [ -z "$DFN_CLI" ] && [ -x "$VP_BIN_DIR/deep-filter" ]; then
  DFN_CLI="$VP_BIN_DIR/deep-filter"
fi
DFN_PY="${ENDUB_DFN_PYTHON:-$HOME/.local/share/video-producer/venvs/dfn3/bin/python}"
if [ ! -x "$DFN_PY" ]; then
  DFN_PY=$(command -v python3 2>/dev/null || echo python3)
fi
VP_MODELS_DIR="${VP_MODELS_DIR:-$HOME/.local/share/video-producer/models}"
DFN_MODEL_ARGS=()
if [ -f "$VP_MODELS_DIR/DeepFilterNet3/config.ini" ]; then
  DFN_MODEL_ARGS+=(--model-base-dir "$VP_MODELS_DIR/DeepFilterNet3")
elif [ -f "$VP_MODELS_DIR/DeepFilterNet3/DeepFilterNet3/config.ini" ]; then
  DFN_MODEL_ARGS+=(--model-base-dir "$VP_MODELS_DIR/DeepFilterNet3/DeepFilterNet3")
fi

if [ "$DFN" = 1 ]; then
  DFN_OUT="$TMPDIR_VC/dfn.wav"
  if [ -n "$DFN_CLI" ]; then
    mkdir -p "$TMPDIR_VC/dfn_dir"
    DFN_ATTEN_INT=$("$VP_PY" -c "import sys; print(int(round(float(sys.argv[1]))))" "$DFN_ATTEN_LIM")
    if "$DFN_CLI" --pf -a "$DFN_ATTEN_INT" -o "$TMPDIR_VC/dfn_dir" "$PRE_DFN" >/dev/null 2>"$TMPDIR_VC/dfn_cli.err"; then
      DFN_CAND=$(find "$TMPDIR_VC/dfn_dir" -maxdepth 1 -type f -name '*.wav' | head -n 1 || true)
      if [ -n "$DFN_CAND" ]; then
        "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_threads 2 -threads 4 -i "$DFN_CAND" -ar "$SR" -ac 1 -c:a pcm_s24le "$DFN_OUT"
        DENOISED=$DFN_OUT
        DFN_RAN=1
        DFN_BACKEND="deep-filter-cli"
      else
        echo "voice_chain.sh: warning: deep-filter CLI exited 0 but emitted no .wav" >&2
      fi
    else
      echo "voice_chain.sh: warning: deep-filter CLI failed: $(tail -n 3 "$TMPDIR_VC/dfn_cli.err")" >&2
    fi
  fi
  if [ "$DFN_RAN" = 0 ] && [ -f "$HERE/dfn_denoise.py" ]; then
    if "$DFN_PY" "$HERE/dfn_denoise.py" "$PRE_DFN" "$DFN_OUT" "$DFN_ATTEN_LIM" "${DFN_MODEL_ARGS[@]}" >/dev/null 2>"$TMPDIR_VC/dfn_py.err"; then
      "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_threads 2 -threads 4 -i "$DFN_OUT" -ar "$SR" -ac 1 -c:a pcm_s24le "$TMPDIR_VC/dfn_norm.wav"
      mv "$TMPDIR_VC/dfn_norm.wav" "$DFN_OUT"
      DENOISED=$DFN_OUT
      DFN_RAN=1
      DFN_BACKEND="dfn_denoise.py"
    else
      echo "voice_chain.sh: warning: dfn_denoise.py failed: $(tail -n 3 "$TMPDIR_VC/dfn_py.err")" >&2
    fi
  fi
  if [ "$DFN_RAN" = 0 ]; then
    if [[ "$REQ_NEURAL" != "0" ]]; then
      echo "voice_chain.sh: error: REQUIRE_NEURAL=1 with DFN=1 requires deep-filter or dfn_denoise.py; refusing silent passthrough" >&2
      exit 1
    fi
    echo "voice_chain.sh: warning: deep-filter / dfn_denoise.py unavailable; using spectral dereverb + broadcast polish" >&2
  fi
fi

# Stage 2b: Align denoised stem to raw reference (0 ms STFT lag compensation before Stage 3 wet/dry mix).
if [ "$DFN_RAN" = 1 ] || [ "$DEREVERB_RAN" = 1 ]; then
  if ! "$VP_PY" - "$SRC" "$DENOISED" "$SR" "$HERE/../../../shared/scripts" 2>"$TMPDIR_VC/align.err" <<'PY'
import sys
from pathlib import Path
src_p, den_p, sr, shared_dir = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
sys.path.insert(0, shared_dir)
import numpy as np
import soundfile as sf
import podcast_voice_isolator as pvi
ref, _ = sf.read(str(src_p), dtype="float32")
ref_m = ref.mean(axis=1) if ref.ndim > 1 else ref
lag = pvi.align_output_to_reference(ref_m, den_p, sr=sr)
y, y_sr = sf.read(str(den_p), dtype="float32")
if len(y) != len(ref_m):
    if len(y) < len(ref_m):
        pad_shape = (len(ref_m) - len(y),) + y.shape[1:]
        y = np.concatenate([y, np.zeros(pad_shape, dtype=y.dtype)], axis=0)
    else:
        y = y[:len(ref_m)]
    sf.write(str(den_p), y, y_sr, subtype="PCM_24")
PY
  then
    echo "voice_chain.sh: warning: Stage 2b alignment failed: $(tail -n 3 "$TMPDIR_VC/align.err")" >&2
  fi
fi

# Stage 3: Parallel High-Passed Wet/Dry Naturalness Blend (dry branch high-passed at 220 Hz so room rumble/mud never bleeds back).
BLEND_MODE=$("$VP_PY" -c "import math,sys
w=float(sys.argv[1])
if not math.isfinite(w) or w < 0.0 or w > 1.0: sys.exit(2)
print('dry' if w == 0.0 else ('wet' if w == 1.0 else 'mix'))" "$WET_DRY")
BLENDED=$SRC
if [ "$DFN_RAN" = 1 ] || [ "$DEREVERB_RAN" = 1 ]; then
  if [ "$BLEND_MODE" = "wet" ]; then
    BLENDED=$DENOISED
  elif [ "$BLEND_MODE" = "mix" ]; then
    DRY_W=$("$VP_PY" -c "import sys; print(round(1.0 - float(sys.argv[1]), 4))" "$WET_DRY")
    BLENDED="$TMPDIR_VC/blended.wav"
    "${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_complex_threads 2 -threads 2 -i "$DENOISED" -threads 2 -i "$PRE_DFN" \
      -filter_complex "[0:a]highpass=f=80:poles=2,volume=${WET_DRY}[w];[1:a]highpass=f=220:poles=2,volume=${DRY_W}[d];[w][d]amix=inputs=2:duration=shortest:normalize=0[m]" \
      -map "[m]" -ar "$SR" -ac 1 -c:a pcm_s24le "$BLENDED"
  fi
fi

# Stage 4: Broadcast Polish EQ + 3:1 compression + presence + de-esser + ultra-gentle -43 dBFS floor expander.
if [ "$POLISH" = 1 ]; then
  POLISH_AF="highpass=f=82:poles=2,equalizer=f=280:width_type=o:width=1.2:g=-2.8,equalizer=f=480:width_type=o:width=1.4:g=-1.2,acompressor=threshold=-16dB:ratio=3:attack=10:release=100:knee=4:makeup=1,highshelf=f=4200:g=1.4,deesser=i=0.25:m=0.5:f=0.5:s=o,agate=mode=downward:detection=rms:threshold=0.007:ratio=1.45:range=0.35:knee=6:attack=12:release=240"
else
  POLISH_AF="highpass=f=80:poles=2"
fi
POLISHED="$TMPDIR_VC/polished.wav"
"${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_threads 2 -threads 4 -i "$BLENDED" -af "$POLISH_AF" -ar "$SR" -ac 1 -c:a pcm_f32le "$POLISHED"
COND_APPLIED=0
if [[ "$CONDENSER_POLISH" -eq 1 && -f "$HERE/condenser_voice_polish.py" ]]; then
  COND_OUT="$TMPDIR_VC/condenser_polished.wav"
  if "$VP_PY" "$HERE/condenser_voice_polish.py" "$POLISHED" "$COND_OUT" --float32 >/dev/null 2>&1; then
    POLISHED="$COND_OUT"
    COND_APPLIED=1
  fi
fi

# Stage 5: Linear gain only + 4x oversampled limiter at house loudness.limiter_dbfs (never single-pass/dynamic loudnorm).
I=$("${NICE_PFX[@]}" ffmpeg -nostdin -hide_banner -nostats -filter_threads 2 -threads 4 -i "$POLISHED" -af "ebur128" -f null - 2>&1 | sed -n '/Summary/,$p' | awk '/ I:/{print $2; exit}' || true)
GNM=$("$VP_PY" -c "import math,sys
ti=float(sys.argv[1]); raw=(sys.argv[2] if len(sys.argv)>2 else '').strip()
if not raw or raw in ('-inf','inf','nan'): print('0.0 passthrough_silent')
else:
  v=float(raw)
  print(f'{round(max(-40.0, min(40.0, ti - v)), 2)} linear_ebur128' if math.isfinite(v) else '0.0 passthrough_silent')" "$TI" "$I")
read -r G NORM_MODE <<< "$GNM"
OVERSAMPLED=$((SR * 4))
mkdir -p "$(dirname "$OUT")"
"${NICE_PFX[@]}" ffmpeg -nostdin -v error -y -filter_threads 2 -threads 4 -i "$POLISHED" \
  -af "volume=${G}dB,aresample=${OVERSAMPLED},alimiter=limit=${LIM_LIN}:attack=1:release=40:asc=1:level=disabled,aresample=${SR}" \
  -ar "$SR" -ac 1 -c:a pcm_s24le "$OUT"

if [[ -n "$TELEMETRY_JSON" ]]; then
  PODCAST_ATTEN=$(hs denoise.podcast_atten_lim_db)
  "$VP_PY" - "$TELEMETRY_JSON" "$RAW" "$OUT" "$DEREVERB_RAN" "$DFN_RAN" "$DFN_BACKEND" "$DFN_ATTEN_LIM" "$POLISH" "$POLISH_AF" "$WET_DRY" "$NORM_MODE" "$PODCAST_ATTEN" "$COND_APPLIED" <<'PY'
import hashlib, json, math, sys
from pathlib import Path
import numpy as np
import soundfile as sf
dst, raw_w, out_w, dr, dfn, dfn_b, atten, pol, pol_af, wd, norm_mode, pod_atten, cond_applied = sys.argv[1:14]
atten_f = float(atten)
wd_f = float(wd)
pod_atten_f = float(pod_atten)
if not math.isfinite(atten_f):
    raise ValueError(f"non-finite DFN_ATTEN_LIM: {atten!r}")
if not math.isfinite(wd_f):
    raise ValueError(f"non-finite WET_DRY: {wd!r}")
if not math.isfinite(pod_atten_f):
    raise ValueError(f"non-finite podcast_atten_lim_db: {pod_atten!r}")
rw, _ = sf.read(raw_w, dtype="float32")
true_stereo = bool(rw.ndim == 2 and rw.shape[1] >= 2 and not np.allclose(rw[:, 0], rw[:, 1], atol=1e-4))
out_p = Path(out_w)
h = hashlib.sha256()
with out_p.open("rb") as fh:
    for chunk in iter(lambda: fh.read(1 << 20), b""):
        h.update(chunk)
applied_norm = "passthrough_silent" if norm_mode == "passthrough_silent" else "volume_gain"
Path(dst).parent.mkdir(parents=True, exist_ok=True)
Path(dst).write_text(json.dumps({
    "ok": True,
    "zeroEchoStudioChain": False,
    "condenserPolishApplied": bool(int(cond_applied)),
    "dfnAttenLimDbUsed": atten_f,
    "active_atten_db": atten_f,
    "dfnBackend": dfn_b,
    "inputTrueStereo": true_stereo,
    "wpe_ran_true_stereo": False,
    "wpeSkipReason": "voice_chain_non_studio_mono" if true_stereo else "mono_or_dual_mono_skipped",
    "normalizationType": applied_norm,
    "appliedNormalizationMode": applied_norm,
    "measuredNormalizationType": norm_mode,
    "dsp_chain": pol_af,
    "dspChainSha256": hashlib.sha256(pol_af.encode("utf-8")).hexdigest(),
    "outputSha256": h.hexdigest(),
    "wetDry": wd_f,
    "stagesExecuted": {
        "naraWpeDereverb": False,
        "spectralLateReverbSuppressor": bool(int(dr)),
        "mossFormer2Se48k": False,
        "deepFilterNet3Active": bool(int(dfn)),
        "deepFilterNet3PostFilterPodcastAttenLim": bool(int(dfn) and abs(atten_f - pod_atten_f) < 0.5),
        "dynamicEqActive": "adynamicequalizer=" in pol_af,
        "agateClampingDisabled": "agate=" not in pol_af,
        "ffmpegPodcastDsp10Stage": False,
        "ffmpegStudioDereverbChain": False,
        "twoPassLinearLoudnorm192kTruePeak": False,
    },
}, indent=2) + "\n", encoding="utf-8")
PY
fi
if [[ -n "$TELEMETRY_REPORT" ]]; then
  T_VC_DUR=$("$VP_PY" -c "import sys,time; print(round(time.monotonic()-float(sys.argv[1]),3))" "$T_VC_START")
  "$VP_PY" "$HERE/../../../shared/scripts/pipeline_telemetry.py" record-stage \
    --report "$TELEMETRY_REPORT" \
    --stage "voice_chain_cleanup_and_master" \
    --duration-s "$T_VC_DUR" \
    --backend "dereverb=${DEREVERB_RAN}+dfn=${DFN_BACKEND}" \
    --settings-json "{\"dfn_atten_lim_db\": ${DFN_ATTEN_LIM}, \"wet_dry\": ${WET_DRY}, \"quiet_room\": ${QUIET_ROOM}, \"target_lufs\": ${TI}}" \
    --metrics-json "{\"raw_p10_dbfs\": ${RAW_P10_DB}, \"linear_gain_db\": ${G}}" >/dev/null || true
fi

bash "$HERE/../../loudness-mastering/scripts/measure_loudness.sh" "$OUT"
