---
name: encoding-delivery
description: >-
  Use when rendering and encoding a final: lossless intermediates, one Remotion raw render, then the ONLY lossy NVENC GPU pass with the house recipe; Drive delivery without publishing.
owns: [encode.final, encode.draft, encode.remotion_concurrency, encode.remotion_raw, delivery, encode.rawvideo_pipe, encode.done_marker, encode.background_jobs, encode.inputs]
owner: Shorts Director
---
# Aspect card: encoding-delivery

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Composited timeline (Remotion project)

## Params (house keys)
| Key | What |
| --- | --- |
| `encode.final` | final NVENC GPU recipe (`encode.final.ffmpeg_args`, `-hwaccel cuda` decode `encode.final.hwaccel_decode_args`; explicit CPU fallback `encode.final.cpu_fallback_ffmpeg_args`) |
| `encode.draft` | NVENC draft recipe |
| `encode.remotion_concurrency` | render concurrency |
| `encode.remotion_raw` | raw render codec per container |
| `encode.rawvideo_pipe` | the Python-to-ffmpeg raw-video path for long 60 fps composites: when, reader, ffmpeg input, caches, worker cap, ETA lines |
| `encode.done_marker` | how a stage writes its output: part file, ffprobe check, atomic rename, done marker |
| `encode.background_jobs` | process group and completion wait for background jobs |
| `encode.inputs` | where a stage's input files come from |
| `delivery` | Short canvas/fps/duration caps and Drive-RPC companion size/audio-copy limits (`drive_rpc_*`) |

## Rules
- **Full-GPU / Zero Silent CPU Fallback:** Production runs enforce NVIDIA `encode.final.codec` (`h264_nvenc` via `encode.final.ffmpeg_args`), `encode.final.hwaccel_decode_args`, and Remotion `--gl=angle-egl`. Refuses silent fallback to CPU `libx264` or `--gl=swangle` unless explicit `--allow-cpu-fallback`, `--allow-swangle`, or `CHAOSCUT_ALLOW_CPU_TESTS=1` (CPU-only tests) is set. `REMOTION_GL` overrides.
- **FFmpeg loop & multi-input filter guard:** Never pair `-loop 1` or `-stream_loop -1` with multi-input filters (`maskedmerge`, `overlay`, `alphamerge`, `blend`, `xfade`, `hstack`, `vstack`, `xstack`, `concat`) without filter-level `shortest=1:eof_action=endall`, explicit `-t`/`-frames:v`, and a bounded wall-clock `timeout` (output-level `-shortest` alone can loop infinitely). Use `shared/scripts/ffmpeg_safe.py` (`run_ffmpeg_safe`, `apply_masked_still`) instead of raw ad-hoc `maskedmerge` + `-loop 1` commands.

### agy anime-broadcast lessons (evidence in `references/house/agy-anime-lessons.md`)
- **Fallback path for long 60 fps composites (`encode.rawvideo_pipe`).** Shorts stay on Remotion. For a multi-minute, multi-video 60 fps composite (4.8 min = 17,328 frames in the reference job) where headless Chromium stalls, composite in Python and pipe raw frames to ffmpeg: one sequential reader per source (a rewind to frame 0 for loops is fine, random seeks are not), masks and caption boxes cached once, ffmpeg input as in the key. That pipe's ffmpeg IS the single lossy pass: give it `encode.final.ffmpeg_args` (the reference job used CRF 19 with its own flags; do not copy that), then the linear master. Frame-exact audio sync comes from the constant `-r`.
- **Progress and ETA:** print done/total, current fps and the ETA every few hundred frames, and in chat report step-based ETAs from the steps done and the steps left (adopted; owner 2026-12-11 asked for them).
- **Done marker (`encode.done_marker`).** Every stage that writes a media file writes it as a `.part` file first, checks it with ffprobe, renames it atomically to the final name, and only then writes the `.done` marker. A crash, a kill or a thermal abort therefore leaves a `.part` file and no marker, and the next step (or a rerun) can tell a finished file from a broken one. `shared/scripts/stage_done.sh` does all four steps (`run`, `finalize`, `check`); a rerun drops the old marker first so a stale one never vouches for new work.
- **Background jobs (`encode.background_jobs`).** Start a long job with `setsid` so it leads its own process group, keep the PID, and signal the group (negative PID) to pause, resume or stop the whole tree; `thermal-gpu-session` relies on the same group. Wait for completion on the marker or the process (`wait PID`, `tail --pid=PID -f /dev/null`, then `stage_done.sh check`). Do not poll with `sleep` in a loop: it hides a dead job until the timeout and wastes a turn per poll.
- **Inputs (`encode.inputs`).** A stage reads the files its manifest lists, in the manifest's order. It never globs a folder (`*.mp4`): a glob also picks up a `.part` file, a stale take or a previous run's output, and the order is the filesystem's, not the edit's. If an input is missing, fail with its name; do not fall back to whatever matches.
- **Rejected: starting uploads immediately in parallel (asked for inside the agy job).** Our standing rule stands: nothing is published or uploaded without the owner's explicit yes naming the target. A Drive hand-off the owner asked for is fine, and only after the QA gate passed (`skills/video-delivery-drive-and-publish`); YouTube and social uploads are never automatic. Before a complete upload, list the files the collector will send and keep only the final, its sidecars, the QA sheet, metadata, and debug logs. Earlier drafts and intermediate renders stay out of that upload.

## Commands
```bash
bash skills/remotion-vertical-short/scripts/render_short.sh   # raw render + the one final x264 pass + linear master
bash shared/scripts/stage_done.sh run final.mp4 -- ffmpeg -i in.mkv <house args> {}   # part file, ffprobe check, atomic rename, final.mp4.done
python3 shared/scripts/ffmpeg_safe.py masked-still in.mkv mask.png out.mp4      # bounded masked still composite + ffprobe duration sanity
setsid <job> & pid=$!; wait $pid && bash shared/scripts/stage_done.sh check final.mp4   # no sleep loops
bash skills/video-qa-gate/scripts/enc_test.sh plate_lossless.mkv work/enc   # re-run the encode A/B and YouTube simulation
```

## Do not use when
- Publishing anywhere: needs the owner's explicit yes (`skills/video-delivery-drive-and-publish`).

## QA checks
- [ ] one lossy generation after the lossless intermediates
- [ ] BT.709, yuv420p, closed GOP in ffprobe
- [ ] final encode keeps `encode.final.crf` and adds `-maxrate`/`-bufsize` from `encode.final.maxrate_*fps` / `bufsize_*fps` by output fps (`house_standards.py rate-cap`)
- [ ] QA gate exit 0 on the uploaded file
- [ ] the final has its `.done` marker and no `.part` file is left beside it
- [ ] inputs came from the manifest, not a glob
- [ ] looped still / multi-input FFmpeg commands use `shared/scripts/ffmpeg_safe.py` (or `shortest=1:eof_action=endall` + `-t`/`-frames:v` + `timeout`) and pass `ffprobe` duration sanity

## Level 3 detail (scripts, templates, field lessons)
- `skills/remotion-vertical-short`
- `skills/video-delivery-drive-and-publish`
- `skills/publish-metadata-preflight`
