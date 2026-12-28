# agy anime-broadcast job: lessons verified against its source (2026-12-11)

Evidence file for PR #20 (REVAMP epic). An Antigravity (agy) agent used this library to deliver vertical and horizontal anime-style variants with B-roll for a school WWII "BBC Broadcast" lesson video on the GPU workstation, and the owner asked Shorts Director to learn from it. Everything below was checked against the job's source files and conversation log (read-only on the GPU workstation) and, for captions, measured again by Shorts Director. Personal details of the job are left out on purpose.

## 1. What each handoff claim turned out to be

| Claim | Verdict | Where it lives now |
| --- | --- | --- |
| 60 fps real anime frames over mouth-repaint (owner: "the lipsync is really poor") | Confirmed in the log (owner messages). PR #12 and #19 closures not checked | `character-animation`, media card override |
| Captions verbatim to what was said | Confirmed (owner message). Conflicted with our "script text is displayed" rule | `captions.text_source` |
| Strict audio/subtitle sync | Confirmed (owner: "not properly synchronized") | `captions.sync`, `caption_sync.py` |
| More reactions plus listening loops | Confirmed in code (`--mode listen`, 12 s loops) | `character-animation`, `anime.*` |
| Zero unrequested retro branding | Confirmed: the renderer had retro badge defaults that were stripped by hand. We already had `brand_isolation_check.py` for unbranded work, but it skipped `.py`/`.sh`, so renderer defaults slipped through | extended checker, media card override |
| 60 fps living backgrounds | Confirmed in code (`build_animated_broll.py`) | `character-animation`, `motion.seamless_loop` |
| Gentle BGM: -26.5 moved to -32.5 LUFS | Confirmed. The number is the music stem before the final linear gain, so as a gap to the voice it is 18.5 LU (voice stem -14). The script's docstring still says -32.0, the code says -32.5 | `bgm.long_dialogue` |
| Immediate parallel uploads, live ETAs | Owner message confirmed. Uploads REJECTED (our standing rule), ETAs adopted | `encoding-delivery` |
| CTC forced alignment, "198-362 ms median drift, max 2,387 ms" | Numbers are real (`median_shift` lines in the log) but they are the difference between CTC starts and the earlier Whisper-derived starts, not an error against the audio. Shorts Director reproduced them (English beats 198-365 ms median; her worst case was 1,510 ms against the log's 2,387 ms because her baseline Whisper words are not the job's RMS-trimmed ones) and then measured the real error, section 3 | `captions.forced_alignment`, `ctc_align.py` |
| Cue coverage 70-85 %, fail-fast phrases, NOD_PULSE into NOD2 | Wiring and `AssertionError` confirmed. Coverage measured from the shipped cue files: 61 % to 99 % per beat, 75 % overall, so "70-85 %" is a mean, not a floor each beat meets. Pause glances use a 0.30 s pause in code (handoff said 0.35) and at most 6 per beat. Our rig already stops on an unresolved phrase | `anime.cue_coverage_pct_min`, `cue_check.py` |
| "Heartbeat" ambient firelight | Code is a flickering fireplace glow mask (`--hearth`), not a heartbeat pulse | `anime.ambient` |
| Thermal guard process-tree bug | Confirmed: the shipped guard walks `pgrep -P` recursively, pauses at 89 C, resumes below 82 C, aborts at 95 C and kills on VRAM overrun. Our `thermal_watch.sh` already signalled the process group, so the bug was fixed here before; the abort, preflight and one set of numbers were missing | `workstation.thermal`, `thermal_watch.sh` |
| Preview gate (7 stills in about 3 s) | Real, but the log timestamps show about 6 s, and the overlap was spotted by eye, not by a check. The script writes previews to `/tmp` (not allowed here) | `qa_review.preview_stills` |
| Zero-seek Python to ffmpeg pipe | Confirmed (`render_cutC_60fps.py`): sequential `cv2.VideoCapture`, one rewind to frame 0 for loops, previews do seek. Encoded CRF 19 with its own flags, not our `encode.final` | `encode.rawvideo_pipe` |
| Seamless 60 fps loops by periodic phase | Confirmed for the four B-roll loops (`(t + i/N) % 1`, integer-cycle sines, 720 frames). The two listening loops are hand-built to look continuous and were never measured | `motion.seamless_loop`, `loop_seam_check.py` |

## 2. Gaps and risks in the reference job (not adopted)
- The final Cut C captions use CTC starts that were never reviewed by the owner (his last review preceded them).
- `render_cutC_60fps.py` wrote previews to `/tmp`; its default text badges were hard-coded strings.
- The brand check false-positives on comments such as "zero retro branding" and on the owner's own gold (`#FFD54F`, named in his brief). Read the hits before acting.

## 3. Measured caption sync (Shorts Director, 2026-12-11, workstation GPU, power-saver, 41-71 C GPU)
Method: faster-whisper large-v3 int8_float16 word starts, and CTC forced alignment of the same words (English: torchaudio WAV2VEC2_ASR_BASE_960H; Arabic: jonatasgrosman/wav2vec2-large-xlsr-53-arabic, Apache-2.0; the torchaudio MMS_FA bundle is CC-BY-NC and was not used). Reference: the speech onset after every silence of 450 ms or more in the clean voice (energy VAD); the error is the start of the first word after that silence minus the onset. Only pause-initial words can be judged this way, so the samples are small (Arabic 9 pauses in one clip, English 8-9 pauses in five beats; the other Arabic clip is continuous speech with no pause).

| Set | Whisper large-v3 starts | CTC starts |
| --- | --- | --- |
| Arabic Short (ep02 voice), median / max abs error | 280 ms / 470 ms (late) | 23 ms / 43 ms |
| English beats, median / p90 / max abs error | 175 / 393 / 680 ms | 42 / 148 / 257 ms |
| CTC minus Whisper start, all words (the "drift") | Arabic 129-143 ms median, English 198-365 ms median | same numbers |

Reading: CTC starts land on the speech onset where Whisper starts do not, in both languages. Both the approved script text and Whisper's own text aligned within 43 ms on the one Arabic clip that has pauses, so the feared damage from text that differs from the audio is NOT demonstrated here; it stays a standing caveat (garbage in, garbage out) rather than a measured effect. The proposal numbers in `captions.sync` come from these small samples; the owner's ear check still decides.

An earlier analysis using nearest-word matching and a mean-of-methods word assignment gave contradictory answers (it penalised each method differently); it was discarded for the first-word-after-silence rule above, which does not depend on word matching.

## 4. Adopted, adapted, rejected
Adopted as is: expression cue gate and coverage, listening loops, pause glances, living backgrounds, step-based ETAs, thermal abort and preflight, preview-stills gate (merged into the approval sheet), seamless-loop maths, renderer-scan for brand isolation.
Adapted: verbatim captions (spoken words win only after a human decision per deviation; script spelling repairs ASR misspellings), CTC alignment (a tool plus a sync gate, not a blanket default), BGM -32.5 LUFS (a long-dialogue profile expressed as an 18.5 LU gap; Shorts keep their bed), thermal numbers (89/82 pause/resume from the owner brief, abort at 94 instead of 95), raw-video pipe (fallback for long 60 fps composites only, final encode uses `encode.final`).
Rejected: immediate parallel uploads (nothing is published or uploaded without the owner's explicit yes); previews in `/tmp`; encoding with the job's own CRF flags.

## 5. Retrospective Session rules (agy notes, folded 2026-12-12)
Adopted, owner card `encoding-delivery` (house keys `encode.done_marker`, `encode.background_jobs`, `encode.inputs`): write the output as a `.part` file, verify it with ffprobe, rename it atomically, then write a `.done` marker (`shared/scripts/stage_done.sh`); run background jobs under `setsid` so the whole tree can be signalled; wait on the marker or the process, never with sleep polling; take pipeline inputs from the manifest, never from a glob. Adopted as an optional viewing aid: the 2x2 preview contact sheet (`skills/video-qa-gate/scripts/preview_sheet.sh`).
Rejected again: starting uploads in parallel with the render. Nothing is published or uploaded without the owner's explicit yes naming the target.
