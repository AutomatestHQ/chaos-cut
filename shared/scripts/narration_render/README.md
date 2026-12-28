# Narration render: a long script in the owner's approved English voice

> **Smoke-verified on the GPU workstation 2026-12-14 (levels and pipeline); multi-seed and long-file runs not yet exercised.** The scripts in `shared/scripts/narration_render/` are ports of the job scripts that produced the ChaosEngine announcement audio. Two smoke runs on the GPU workstation on 2026-12-14 (PR #47), the second with the review fixes, rendered a 2-chunk, 12.5 s script through gpusched end to end: plan, render, per-take ASR, pick, assemble, finish, whole-file ASR and the driver. The final WAV measured -14.1 LUFS and -2.1 dBTP, after the true-peak fallback (the first pass was -1.4 dBTP). The MP3 copy measured -14.3 LUFS and -2.4 dBTP. Peak VRAM was about 2.2 GB allocated. The whole-file ASR differed from the script in two places, treated as advisory near-matches: "Grok" heard as "Grock", which is the respelling Whisper writes for this name, and "I built" heard as "I'd built". The owner's ear still has to confirm "Grok", so `qa.yaml` stays `pending` until he does. Not yet exercised: a driver run that reaches a second seed, the respell-after-two-rounds rule, and a long file. Evidence: `skills/brand-overlay-loader/SKILL.md`.


Turns an approved script (a one to ten minute announcement, narration or voice-over) into a leveled wav with the same chain, pins and checks that produced the ChaosEngine announcement audio on 2026-12-13/14. It adds chunking, best-of-N takes, an ASR check with re-seeding, assembly and the long-file leveling fallback around the single-line chain in `../english_dub_chain/`.

Skills: `skills/brand-overlay-loader/SKILL.md` (write the script), `skills/brand-overlay-loader/SKILL.md` (the workflow and rules). Chain doc: `skills/tts-voice-clone-ab-tuning/references/english-dub-chain.md`.

## Files
| File | Runs in | What it does |
| --- | --- | --- |
| `run_narration.sh` | bash | the driver: plan, render, ASR, pick, re-render slipped chunks, assemble, finish, whole-file ASR; `--dry-run` loads no model |
| `plan_chunks.py` | any python 3 | script (a markdown section or plain text) to `jobs.json`; proves chunks equal the script; refuses digits and unresolved placeholders |
| `render_chunks.py` | Nano venv | Chatterbox Nano, model loaded once, one take per chunk and seed, lexicon respelling, resumable |
| `asr_check.py` | ASR venv | faster-whisper check of every take against the script; audio decoded by ffmpeg |
| `pick_takes.py` | Nano venv | hard filters, fewest ASR errors, flags chunks that need another seed (exit 4) |
| `assemble.py` | Nano venv | picked takes plus planned gaps to one 24 kHz wav |
| `finish_chain.py` | Nano venv (calls the DFN3 venv) | room-tone mix, DeepFilterNet3, house loudness, automatic long-file true-peak fallback, optional MP3 |
| `final_asr.py` | ASR venv | whole-file ASR diff against the script: the owner's ear-check list |
| `guarded_run.sh` | bash | FALLBACK thermal guard, only with `GUARD_OWNER_OK=1` after the owner said to proceed: stops the job when the CPU is above 90 C or the GPU is above 85 C, sustained for 30 s. gpusched stays the default |
| `narr_common.py` | library | lexicon, text normaliser, edit distance, ffmpeg decoder |
| `pronunciation-lexicon.tsv` | data | respellings (TTS input only) and ASR aliases; the header says when to add rows |

## Prerequisites (all on the GPU workstation; nothing here can run elsewhere)
1. **Install** from `../english_dub_chain/README.md` at `~/ai/voice/english-dub-chain` (set `ENDUB_ROOT` if elsewhere): `venv-nano` (Python 3.13, torch 2.15.0 CUDA 13.2 build since 2026-12-14, numpy, soundfile; on the GPU workstation this path is a symlink to the new venv and the previous torch 2.6.0 venv is `venv-nano-torch2.6.0`, see `../english_dub_chain/ROLLBACK.md`), `venv-dfn3` (Python 3.11, DeepFilterNet 0.5.6), `models/hf` (Nano weights, revision 71ccd1d0081b430592cea481f4307e764e07bc64), `models/DeepFilterNet3`, `src/chatterbox` (commit ab55923c27757c90cfcc407baa57dc25a7d25217) and the reference `ref/c09.wav` (sha256 c7a4d73a55f05b5b2986b0cbfbbf1f5cbc965f3f2d4a66d159eddca666c6ba0c). The reference is **private and never committed**; if it is missing, see `skills/brand-overlay-loader/SKILL.md`.
2. **ffmpeg** and ffprobe on PATH (decoding for ASR, loudness measuring, the MP3).
3. **An ASR python with faster-whisper and a model. Both `NARR_ASR_PYTHON` and `NARR_ASR_MODEL` are REQUIRED for a real run (no default).** The recorded runs used the ASR venv of the voice-env folder on the GPU workstation (`~/voice-env/venvs/asr`, Python 3.12, faster-whisper 1.2.1, ctranslate2 4.9.2) with the faster-whisper **small** model (`~/voice-env/models-whisper/models--Systran--faster-whisper-small/snapshots/`) for the per-take checks, and the **large-v3-turbo** snapshot (`~/voice-env/hf-home/hub/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo/snapshots/`) for the whole-file check. Both models are now in `docs/setup/models.lock.json` (`faster-whisper-small`, `faster-whisper-large-v3-turbo`) and the venv is declared in `docs/setup/dependencies.json` (venv `asr`). These ASR checks are **advisory screening** of takes of the same voice, not a house ASR profile: the house `asr` keys prefer the GPU, and large-v3 float32 on the CPU is listed as forbidden there. Run them on the CPU with float32 and a small or turbo model; do not run large-v3 on the CPU. The Nano venv runs torch 2.15.0 since 2026-12-14 (owner blind listening, ab-record nano-venv-torch-2.15-blind-2026-12-14); the `venv-nano` path is unchanged, and the ASR venv pins are independent of it.
4. **The video-producer checkout** (this repo), for `shared/house-standards.json` and `shared/scripts/workstation_gpu_job.sh`. The scripts find them by walking up from their own folder; set `ENDUB_REPO` or `ENDUB_HOUSE_STANDARDS` if you copy them elsewhere.
5. **llama-coder stopped:** `systemctl --user stop llama-coder.service` (it listens on 127.0.0.1:18080 and holds VRAM). It is off by default; never start it afterwards. Confirm: `systemctl --user is-active llama-coder.service` prints inactive. Port 8080 is the owner's demo app: never touch it.
6. **GPU budget:** peak VRAM under the house ceiling (see house key `workstation.vram`; the recorded render peaked at about 3.1 GB). One model at a time: Nano on the GPU, then DFN3 and ASR on the CPU. `run_narration.sh` runs every model stage inside `workstation_gpu_job.sh` (the gpusched queue, thermal pause and abort at the house `workstation.thermal` keys, VRAM guard) when it is reachable (`ENDUB_SESSION=auto`). The GPU workstation has rebooted at 95 to 96 C: do not disable the guards.
7. No sudo, no reboot, no driver change. Full-speed fans need the owner's own sudo (`sudo -n /usr/local/sbin/fans-during-jobs full --ttl 120`, restore with `... stock`); agents never run it.

## The exact command sequence
Dry run first (validates the script, prints the plan, loads no model, touches no GPU):

    cd <video-producer checkout>
    export ENDUB_ROOT=~/ai/voice/english-dub-chain
    export NARR_ASR_PYTHON=~/voice-env/venvs/asr/bin/python   # required: no default
    export NARR_ASR_MODEL=$(ls -d ~/voice-env/models-whisper/models--Systran--faster-whisper-small/snapshots/* | head -1)
    systemctl --user stop llama-coder.service            # stays off afterwards
    shared/scripts/narration_render/run_narration.sh --script ~/work/announce/script.md --section "Full script" \
        --ref "$ENDUB_ROOT/ref/c09.wav" --workdir ~/work/announce/run1 --name announcement --mp3 --dry-run

Real run (same command without `--dry-run`; add `--set cut --section "30-second cut-down" --prefix C --name announcement_cut --workdir ...run1c` for the short cut):

    shared/scripts/narration_render/run_narration.sh --script ~/work/announce/script.md --section "Full script" \
        --ref "$ENDUB_ROOT/ref/c09.wav" --workdir ~/work/announce/run1 --name announcement --mp3

Result: `run1/final/announcement.wav` (+ `.mp3`, `announcement.report.json`, `announcement.asr.json`), `run1/takes/` (all takes and `render_log.jsonl`), `run1/asr/` (per-round ASR), `run1/picks.json` and `picks.report.json`, `run1/logs/` (GPU session, thermal and VRAM logs). Exit 4 means chunks still fail after all six seeds: rewrite those lines shorter (never speed them up) or ask the owner.

Interpreter note: the driver picks the right python per stage; to run a stage by hand use `$ENDUB_ROOT/venv-nano/bin/python` for `render_chunks.py`, `pick_takes.py`, `assemble.py`, `finish_chain.py`; `$NARR_ASR_PYTHON` for `asr_check.py` and `final_asr.py`; plain `python3` for `plan_chunks.py`.

### The same sequence stage by stage
    W=~/work/announce/run1; HERE=shared/scripts/narration_render; NANO=$ENDUB_ROOT/venv-nano/bin/python
    python3 $HERE/plan_chunks.py --script script.md --section "Full script" --set full --out $W/jobs.json
    $NANO $HERE/render_chunks.py --jobs $W/jobs.json --set full --outdir $W/takes --ref $ENDUB_ROOT/ref/c09.wav --seeds 9999 --device cuda
    $NARR_ASR_PYTHON $HERE/asr_check.py --jobs $W/jobs.json --set full --takes $W/takes --out $W/asr/round1.json --model $NARR_ASR_MODEL
    $NANO $HERE/pick_takes.py --jobs $W/jobs.json --set full --takes $W/takes --asr-dir $W/asr --out $W/picks.json        # exit 4 = flagged chunks
    # for each next seed: render only $(cat $W/picks.flagged.txt) with --only ... --seeds 1234 --respell-on-slip ..., ASR those files, pick again
    $NANO $HERE/assemble.py --jobs $W/jobs.json --set full --picks $W/picks.json --out $W/final/full.24k.wav
    $NANO $HERE/finish_chain.py --in $W/final/full.24k.wav --out $W/final/announcement.wav --mp3 $W/final/announcement.mp3
    $NARR_ASR_PYTHON $HERE/final_asr.py --wav $W/final/announcement.wav --jobs $W/jobs.json --set full --model $NARR_ASR_MODEL
Wrap each model stage in `shared/scripts/workstation_gpu_job.sh run --name N --logd $W/logs --device cuda|cpu -- <command>` exactly as the driver does.

## Settings that matter (and why)
- **Chunks:** one paragraph per chunk, long paragraphs split on sentences (at most 380 characters), gaps after each chunk from the plan (0.8 s after a paragraph, 0.5 s inside one, 0 at the end). Nano is happiest with a short breath group; a long chunk drifts.
- **Seeds:** 9999 first (the chain default), then 1234, 2024, 3141, 4096, 7777 (the approved best-of-6 set). Seed immediately before each generate; the same seed with different text walks a different path, so compare takes by chunk, not across edits.
- **Pick:** fewest ASR errors after the hard filters (no clipping, no internal silence of 1.0 s or more). A take is accepted at most two errors and at most six percent of the words. ASR screens takes of the same voice; it never chooses the voice.
- **Respelling** (`pronunciation-lexicon.tsv`): TTS input only; `apply=on_slip` rows are used only for a chunk that was flagged in two consecutive rounds (the slip is confirmed on at least two seeds); the first re-render of a flagged chunk only changes the seed. Add a row only under the rule in the file header.
- **Leveling:** the house target and true-peak ceiling come from `shared/house-standards.json`. If a long file fails the true-peak gate, `finish_chain.py` levels again with the limiter target lowered by 0.8 dB per retry, up to three retries (0.8, 1.6, 2.4 dB), and writes the fallback into the report (known fallback, 3:16 file: -1.4 dBTP first, -2.1 dBTP after).

## Troubleshooting
| Symptom | Cause and fix |
| --- | --- |
| `PLAN INVALID: ... differs from the script` | a hand edit of `jobs.json` drifted (a duplicated sentence in the first job). Re-run `plan_chunks.py`; edit the script, not the jobs |
| `unresolved placeholder` | a `[link]` or TODO is left in the script: write the words to be spoken |
| faster-whisper import or decode error mentioning av | do not decode with PyAV; these scripts decode with ffmpeg. Use the ASR venv named above |
| `workstation_gpu_job` exit 75 or 95 | not granted in time or thermal preflight failed: wait; do not bypass. A 0 RPM fan reading with a hot sensor aborts the scheduler even if the sensor is flaky: report it to the owner |
| GPU not granted because VRAM is used | stop llama-coder (it holds several GB); check `nvidia-smi` for other jobs |
| LEVEL GATE FAILED after the fallback | do not deliver; shorten the file or report it |

**Driver behaviour after the review fixes (PR #47):** if the level gate fails, `run_narration.sh` prints `GATE FAILED, not deliverable`, skips the MP3 and the final ASR, and exits 3. If the wav passes but the MP3 copy fails the loudness or true-peak gate, it exits 5 and the report records the MP3 loudness, true peak and `gate_pass`; deliver the wav only. The GPU session is closed on every exit path, including failures and signals. A workdir that already holds takes or ASR rows from a different script text is refused (exit 2); `--fresh` moves the old takes and ASR rows into `stale-<time>/` and deletes nothing. `NARR_ASR_PYTHON` and `NARR_ASR_MODEL` are required for a real run.

## Known limits
- **Smoke-verified on the GPU workstation 2026-12-14 (levels and pipeline); multi-seed and long-file runs not yet exercised.** Stages exercised: plan, render, per-take ASR, pick, assemble, finish, whole-file ASR, driver. The two whole-file ASR differences are advisory near-matches, pending the owner's ear check of "Grok". Not yet exercised: a second seed by the driver, and a long file. See the banner at the top.
- Needs the GPU workstation, the private reference clip and the owner's ear; an agent elsewhere can only plan.
- English only. An Egyptian-Arabic edition needs a different voice route and his approval.
- The ASR check can mis-hear correct speech (Claude as "clawed") and miss soft slips; the ear-check list is part of the deliverable.
