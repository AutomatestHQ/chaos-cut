---
name: tts-voice-clone-ab-tuning
description: Use when cloning or improving a real person's voice with a local TTS model (reference-clip cloning, LoRA fine-tuning, voice conversion, take selection); train only on their real voice, change one variable per blind A/B with a hidden key, log screening metrics and seeds, and let the owner's ear decide.
---
# TTS voice-clone A/B tuning

## Inputs
The speaker's real recordings, held-out real clips, the current preset and one variable to test.

## Outputs
A new preset or adapter, render logs, a blind pair with hidden key and the owner's recorded pick.

Granular steps: `skills/voice-clone-lora-training`, `skills/tts-best-of-n-take-selection`, `skills/tts-blind-ab-test`.

Related: `avatar-likeness-voice-acceptance` (acceptance gates), `meaning-first-dub-localization` (the text and timing), `expressive-voice-recording-script` (training data), `gpu-job-on-shared-workstation` (running it on a small shared GPU).

## Steps (rules, in order)
1. **Only the speaker's real voice.** Train or condition on their own recordings in the target language, as-is: no accent target, no synthetic audio in training, no other-language audio mixed in (mixing in their other language lowered likeness). Hold out 2-3 real clips that are never trained on; they are the reference for speaker similarity.
2. **One variable per test.** Freeze the current favourite as a preset (`templates/preset.example.json`): model, voice or adapter, seed, sampling, decode, trim, mix, loudness. Change one field. Prove the change reached the output (for example, the same line with 4 references gives 4 different durations).
3. **Blind pairs with a hidden key.** Loudness-match, mux onto the same video, neutral letters, key in a hidden file (`scripts/blind_pair.py`). Reveal the key only after the owner picks, then write down the pick and their words (`templates/ab-notes.md`).
4. **The owner's ear beats metrics.** Metrics screen candidates and explain results. They never pick the winner. Log for each side:
   - ASR WER per line and whole mix (large Whisper, CPU float32 or GPU int8_float16; int8 on a busy CPU silently dropped phrases);
   - ECAPA cosine vs the held-out real clips, with the real-to-real ceiling for scale (short clips score lower and are noisy below about 1.5 s);
   - F0 median, F0 std and p5-p95 range in semitones, F0-contour correlation vs the source line, energy variance;
   - peak, clipped samples, duration, glitches (`scripts/voice_metrics.py`).
5. **Reproducibility.** Seed immediately before every generate call. The same seed with a different text walks a different sampling path, so compare variants on a fixed seed set. Log every render as one JSON line (`scripts/render_log.py`) and prove the preset by re-rendering the approved file (max diff 1 LSB).
6. **Pronunciation lexicon.** Respell only the terms the model gets wrong (for example compound product names split into words, letter names spelled out). Leave terms it already says right: respelling them made ASR and listeners hear a different word. Check each lexicon entry by ASR and by ear. Respellings go into the TTS input only, never into captions or the delivered script. The English narration lexicon (seeded from the ChaosEngine announcement: Grok, SHAFT, ASR aliases) is `shared/scripts/narration_render/pronunciation-lexicon.tsv`; its header says when to add a row.
7. **Light post-processing only.** Highpass about 60 Hz plus linear gain leveling (`cards/aspects/loudness-mastering.md`, `master_linear.sh`). Heavy denoise or compression cost likeness; DeepFilterNet3 (attenuation limit 24 dB, applied to the final mix) is part of the approved default English dub chain; any other or new denoise or cleanup change is tested only as a blind A/B variable. Short inter-sentence gaps (about 0.25 s) read naturally; 0.8 s gaps sounded like full stops in odd places.

## Results so far (one speaker, local 1.7B TTS, 6 GB GPU)
| Test (one variable) | Outcome | Evidence |
|--|--|--|
| Reference clip choice vs sampling knobs | The reference matters more than the knobs. Use all clean speech of the take and keep the final word whole. | Early clone evaluation |
| Single-speaker LoRA adapter on about 2 min of the speaker's real speech vs reference-clip cloning | **Adapter won** ("more human"). | ECAPA vs held-out 0.761 vs 0.704 on eval sentences, 0 WER, pace closer to the real speaker |
| Voice conversion (RVC v2, MIT) on top of the adapter | **Rejected.** Timbre moved closer, but intonation was unchanged and two words got less clear. | ECAPA 0.627 to 0.726, segment ASR errors 2 to 4, F0 std unchanged |
| Per-line emotion-matched reference clips | **Rejected** ("100%" for the fixed-voice side). | Slightly higher ECAPA and contour correlation, but intent matching on short lines was noisy and it cost an extra rephrase |
| Best-of-N takes: 6 seeds per line, auto-pick | **Won** ("sounds like me", "the other one sounds artificial"). New baseline. | Per-line ASR errors 2/65 to 0/65; mix ECAPA 0.786 to 0.833 |
| Remaining gap | Delivery is still flat. Fix with more expressive training data, not more tricks. | Owner verdict after best-of-N |
| Chatterbox Nano (reference c09, best-of-6) vs V (LoRA, best-of-6), model is the only variable | **Chatterbox Nano won** ("I like this one better"). New default; V is the fallback. Owner also wants less noise and more polish. | Screening only: ECAPA mix 0.589 (Nano) vs 0.823 (V), whole-mix ASR errors 2 vs 4 of 65. The ear overrode ECAPA. |
| DeepFilterNet3 (24 dB limit) on the Nano mix vs uncleaned Nano | **Cleaned won** ("obviously better"). Now part of the default chain. | Gaps -51.7 to -67.4 dBFS; ECAPA 0.589 to 0.575 |
| Chatterbox Turbo (350M) vs Nano, both cleaned | **Nano won** ("sounds more like me"). Turbo rejected by ear. | ECAPA 0.727 (Turbo) vs 0.575 (Nano): ECAPA favoured the loser |

## Recipes that worked
- **LoRA fine-tune:** rank 16, alpha 32, dropout 0.1 on the attention and MLP projections of the talker and code predictor. lr 3e-5, about 12 epochs, warm-up then cosine, batch 1 with gradient accumulation 2, bf16 base with fp32 LoRA, gradient checkpointing. Pick the epoch by validation loss (within about 1% of the minimum) AND the highest held-out ECAPA AND 0 WER. lr 1e-4 overfit by epoch 2: train loss went to 0.005 while validation rose to 4.35.
- **Sanity-check the loss before training:** run it on the untouched base. A loss above ln(vocab) means a label-shift bug. One trainer shifted the sub-model labels twice (CE 11.2 vs 5.4 after the fix).
- **Data prep:** cut clips at sentence boundaries snapped to real silences, and verify each clip by two independent ASR passes against the script. Keep what the speaker actually said where it differs from the script.
- **Best-of-N pick** (`scripts/pick_best_take.py`): hard filters first (no clipping, no internal silence of 1.0 s or more, no gibberish tail, fits the slot at natural speed, fewer than 3 extra ASR words), then lower WER, higher ECAPA vs held-out real clips, and higher contour correlation. Teaching-style comma pauses under 1.0 s are fine. Keep the original seed's take in the pool.
- **Model fit on a 6 GB card:** the 1.7B model fitted for LoRA training (about 3.9 GB peak) and inference (about 4.6 GB) with the resident LLM stopped. Measure with a dry run first; keep a VRAM guard that kills a job near the limit.

## Licences
Check the WEIGHTS licence, not just the code: several popular TTS models ship non-commercial weights. Record model, adapter base and every tool's licence in the notes.

## Long scripts: announcements and narration in the owner's voice
For a script of a minute or more (chunking, best-of-N takes per chunk, ASR check and re-seeding, assembly, leveling with the long-file true-peak fallback) use `skills/brand-overlay-loader/SKILL.md` and the scripts in `shared/scripts/narration_render/` (README with prerequisites and the exact command sequence). Write the script with `skills/brand-overlay-loader/SKILL.md`. Voice assets are private to the ROG: `skills/brand-overlay-loader/SKILL.md`.

## Helper files
- `scripts/blind_pair.py`, `scripts/pick_best_take.py`, `scripts/voice_metrics.py`, `scripts/render_log.py`, `scripts/dub_prep.py`, `scripts/ref_clip_selector.py` (bounded 5-pass un-transcribed reference-clip clarity selector plus `get_engine_ref_metadata`)
- `shared/scripts/narration_render/` (long-script render recipe, lexicon)
- `templates/preset.example.json`, `templates/baseline-wd2.example.json`, `templates/lexicon.example.tsv`, `templates/ab-notes.md`

## In video-producer (sync 2026-12-11)
- Single source of truth: `the upstream repository` `skills/tts-voice-clone-ab-tuning/SKILL.md`.
- Names in backticks such as `video-qa-gate`, `voice-cleanup-loudness`, `word-captions-arabic-english` and `presenter-matting` refer to the general QA, loudness, caption and matting references maintained in this repo by Shorts Director. Loudness target everywhere: -14 LUFS (house key loudness.integrated_lufs) (see the loudness reference).
- Licences: check every new tool against `references/commercial-license-matrix.md` and `references/avatar-voice-dub-license-addendum.md`.
- **Status (2026-12-11, owner's ear, blind): default Automatest course English dub voice = Chatterbox Nano (MIT) followed by DeepFilterNet3 (attenuation limit 24 dB) on the final mix and -14 LUFS (house key loudness.integrated_lufs) / -1.5 dBTP (house key loudness.true_peak_max_dbtp) house settings. The Qwen3-TTS LoRA "V" baseline is the fallback.** Same 8 lines, same video, same best-of-6 picker, same mix, -14 LUFS (house key loudness.integrated_lufs), atempo 1.0, only the model changed: the owner picked the Chatterbox side ("I like this one better. We need some noise cancelling and quality refinement. But it is the better pick."). Recipe, pins and caveats: `references/chatterbox-nano-default-voice.md`. V recipe and evidence stay in `references/approved-voice-baseline-v.md`.
- Caveats that travel with the default: Chatterbox is retired upstream since Aug 2026 (no fixes; pin the GitHub commit and the weights revision, never `pip install` latest); every output carries Resemble's inaudible Perth watermark (leave it on); keep the course AI-audio disclosure; condition ONLY on the owner's real English voice.
- Follow-up blind picks (2026-12-11): the DeepFilterNet3 cleanup was "obviously better" and is now part of the default chain; Chatterbox Turbo (350M) lost to Nano ("sounds more like me") and is rejected by ear. Optional next variables, one per blind pair: a gentle de-esser, then presence EQ. See `references/chatterbox-nano-default-voice.md`.
- **Never auto-pick a voice on ECAPA.** ECAPA favoured V over Nano and Turbo over Nano; the owner's ear picked Nano both times. ECAPA and WER screen and explain, they never choose.
- `shared/scripts/rog_digital_twin_runner.py run-twin` defaults to `--tts chatterbox-nano`, which now matches the owner's choice. Use `--tts precomputed-wav` with V renders only if the owner asks for the fallback.
- Full evidence: `references/approved-voice-baseline-v.md`.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Consent, dialect fidelity, clause continuity, and disclosure
- **Consent & scope:** Clone only a voice with recorded consent from the speaker/owner. Never use a clone to impersonate someone in a context that requires their live or recorded self.
- **Accent, dialect, and single-language refs:** Preserve the speaker's natural accent as-is (do not "correct" it). Arabic voice-overs follow the speaker's natural dialect (for example Egyptian dialect rather than Modern Standard Arabic) unless requested otherwise. Never mix multiple languages inside a single reference clip.
- **Reference trimming & clause continuity:** Trim long lead-in and tail silences before conditioning while keeping ~0.25 s of natural room tone at each end so onset is clean. Match the reference clip's mood to the target line, render related clauses as one continuous take so intonation carries across, and keep inter-sentence gaps short (~0.25 s sounds natural versus awkward 0.8 s pauses).
- **Disclosure:** Published editions using synthetic narration or voice cloning must carry the disclosure required by the platform and owner (end card and description, or fixed platform wording). Internal draft audio that never ships is not a shipped-AI claim.

## Multi-Architecture Bilingual Bracket & 11-Pair Refinement Ladder
When bootstrapping a dialect or code-switched voice across multiple commercial-safe architectures (autoregressive grapheme/BPE LoRA, `12 Hz` codec-LLM LoRA, and non-autoregressive flow-matching DiT), run Gate-0 + the 3-pair architecture elimination bracket + the 8-pair single-variable King-of-the-Hill ladder in [`skills/voice-clone-lora-training/references/bilingual-3arch-training-and-tournament.md`](../voice-clone-lora-training/references/bilingual-3arch-training-and-tournament.md).
