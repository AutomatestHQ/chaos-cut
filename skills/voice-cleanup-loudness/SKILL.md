---
name: voice-cleanup-loudness
description: >-
  Use when a presenter's recorded voice (phone video, café or room noise, music bleed) must be cleaned and levelled before it is cut and mixed into a Short.
---

# Voice cleanup (presenter voice)

> **Rules and numbers live in the aspect card** [`cards/aspects/voice-cleanup.md`](../../cards/aspects/voice-cleanup.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- A raw presenter recording has a noise bed or music bleed, or a supplied 'cleaned' file must be checked before use.
- You need `audio/voice_clean.wav` (48 kHz, about -14 LUFS (house key loudness.integrated_lufs)) for the edit, captions and mix.

## Do not use when
- You need to master the finished render or measure loudness by section: use `loudness-mastering`.
- You are judging a TTS or cloned voice: use `cards/media-types/dub-localization.md` and `skills/tts-voice-clone-ab-tuning`, not this skill.


Inputs: raw presenter audio (wav, or extracted from the phone video), optionally a "pre-cleaned" file someone else supplied. Outputs: `audio/voice_clean.wav` (48 kHz, about -14 LUFS (house key loudness.integrated_lufs), noise bed gone) and, at the end, a mastered final with an ebur128 report.

## Files
`scripts/demucs_vocals.py`, `scripts/voice_chain.sh`, `scripts/demucs_vocals.py` and `scripts/voice_chain.sh` live here; loudness measuring and mastering scripts live in [`../loudness-mastering/scripts/`](../loudness-mastering/scripts/).


## 6-Stage Commercial-Safe Studio Voice Chain
Rules and numbers: [`cards/aspects/voice-cleanup.md`](../../cards/aspects/voice-cleanup.md) (owner card) and `shared/house-standards.json`. Banned everywhere: `afftdn` (dulls HF) and single-pass/dynamic `loudnorm` (use `--studio` / `podcast_voice_isolator.py --studio-dereverb` with 2-channel spatial NARA-WPE + MossFormer2_SE_48K + DeepFilterNet3 for reverberant rooms).

```bash
S=$VP/skills/voice-cleanup-loudness/scripts
# Clean/normal indoor room (skip Demucs, DFN3 house denoise.deepfilternet_atten_lim_db + 88/12 wet/dry + broadcast polish + linear target):
bash $S/voice_chain.sh audio/voice_raw.wav audio/voice_clean.wav 0 -14

# Music bleed or heavy cafe/crowd bed (run Demucs htdemucs first; use WET_DRY=1.0 if raw floor > -35 dBFS):
WET_DRY=1.0 bash $S/voice_chain.sh audio/voice_raw.wav audio/voice_clean.wav 1 -14
```

1. **Stage 0 - Ingest & Sync Check:** Extract 48 kHz mono PCM from camera original; probe floor/clipping/reverb; never trust supplied "cleaned" files without floor + lip-sync cross-correlation.
2. **Stage 1 - Conditional Demucs `htdemucs` (`DEMUCS=1`):** Run **only** on music bleed or heavy café/crowd beds; skip (`DEMUCS=0`) on clean/normal indoor rooms to avoid watery sibilants.
3. **Stage 2 - House Neural Denoise (`DeepFilterNet3`):** `deep-filter --pf` at `denoise.deepfilternet_atten_lim_db` (`denoise.deepfilternet_cmd`) or `dfn_denoise.py`.
4. **Stage 3 - `88% Wet / 12% Dry` Parallel Naturalness Blend (`WET_DRY=0.88`):** Blends `0.88` denoised (`highpass=f=80:poles=2`) + `0.12` `$PRE_DFN` branch (`highpass=f=220:poles=2`, post-Stage-1b spectral dereverb when `DEREVERB=1` and `QUIET_ROOM=0`; quiet rooms cap default `WET_DRY` at `0.65` and `DFN_ATTEN_LIM` at `12.0` per `voice_chain.sh`), preserving natural consonant transients without mud/rumble bleed.
5. **Stage 4 - Card-Aligned Broadcast Polish EQ + Dynamics (`POLISH=1`):** `highpass=f=82:poles=2`, `-2.8 dB @ 280 Hz`, `-1.2 dB @ 480 Hz`, `3:1` `acompressor` (`attack=10ms`, `release=100ms`), `+1.4 dB @ 4.2 kHz` presence `highshelf`, `deesser=i=0.25:m=0.5:f=0.5:s=o`, and gentle downward `agate` (`cards/aspects/voice-cleanup.md`, `voice_chain.sh`).
6. **Stage 5 - Linear Gain + 4x Oversampled Limiter:** Measure `ebur128` -> single linear `volume` gain to `-14 LUFS` (house key `loudness.integrated_lufs`) -> 4x oversampled `alimiter` at `loudness.limiter_dbfs` (`-1.5 dBTP` (house key `loudness.true_peak_max_dbtp`) AAC target) -> house sample-rate `pcm_s24le` (`measure_loudness.sh`).
7. **Stage 6 - Objective Gate + Ear Check:** `measure_loudness.sh` runs in script; follow with `voiceqa.py` + `reverbtail.py` (`cards/aspects/voice-cleanup.md`, `house key loudness.integrated_lufs +/- 0.5 LU`) + headphone listen.

## Lesson 1: never trust a file named "cleaned"
A supplied `*_cleaned_14lufs.wav` measured **-18.3 LUFS** and still carried the café bed (noise floor about -24 dBFS). Always measure before and after:
```bash
S=$VP/skills/voice-cleanup-loudness/scripts
bash $VP/skills/loudness-mastering/scripts/measure_loudness.sh audio/supplied_clean.wav          # I, LRA, true peak, RMS trough
```
Then **listen** on the clean file's quietest passages (between words): a loudness number says nothing about residual bleed. Also cross-correlate any supplied file against the video's own audio: the supplied "cleaned" file was about 25 ms out of sync (lip-sync drift) and noisier than the Demucs result, so it was not used. Prefer your own chain from the video's audio.

## Step 1 - Demucs vocal isolation (CPU is fine for < 60 s)
Use Demucs `htdemucs` vocals stem on the **raw** file, not on an already-denoised one. Dropped the noise floor from about -24 to about -63 dBFS.
```bash
export PYTHONPATH=$TOOLS_PY:$PYTHONPATH   # torch/demucs/julius are vendored there on the shared box; without it `import demucs` fails (or run: PYTHONPATH=... python3 ...)
python3 $S/demucs_vocals.py audio/voice_raw.wav audio/voice_demucs_vocals.wav     # --shifts 1 --overlap 0.25 defaults
```
Notes: script resamples with `julius` (no torchaudio dependency), duplicates mono to stereo, normalises input as Demucs expects, uses cores-1 threads (shared box). First run downloads weights (HF warns about unauthenticated requests: harmless; never paste tokens).
Alternative if Demucs is unavailable: DeepFilterNet (`deepFilter in.wav`), then the same chain. Prefer Demucs; compare by ear.

## Step 2 - full studio voice chain to -14 LUFS (house key loudness.integrated_lufs)
```bash
bash $S/voice_chain.sh audio/voice_raw.wav audio/voice_clean.wav 1 -14    # 3rd arg 1 = run Demucs first, 0 = skip
```
Chain: `voice_chain.sh` (`POLISH=1`: `highpass=f=82:poles=2`, linear leveling to `house key loudness.integrated_lufs` / `house key loudness.true_peak_max_dbtp`, `cards/aspects/voice-cleanup.md`) -> 48 kHz `pcm_s24le`. The voice is **not** the final loudness: BGM/SFX are mixed later and the master is re-measured.

## Lesson 2: a TTS clone's "noise" may be your own room tone (2026-12-11)
Diagnose before denoising a synthetic dub: measure (a) the reference clip's floor, (b) the model takes' quiet frames, (c) the gaps of the final mix. For the Chatterbox Nano voice-env the reference was clean (-93 dBFS floor), the takes had almost no steady noise, and the audible noise was the mix's pink room tone (-51.7 dBFS, 38 dB under the speech). A gentle DeepFilterNet3 pass on the mix (`scripts/dfn_denoise.py in.wav out.wav 24`, attenuation limited to 24 dB) lowered the gaps by about 16 dB, left speech level and ECAPA unchanged, and kept the Perth watermark detectable. Re-level to -14 LUFS (house key loudness.integrated_lufs) afterwards. The owner picked it blind as "obviously better" (2026-12-11), so it is now the post step of the default English dub chain: see `skills/tts-voice-clone-ab-tuning/references/chatterbox-nano-default-voice.md`.

**Separate contexts (do not mix):** the v3.0.0 podcast chain (`podcast_voice_isolator.py`, stage 3: DeepFilterNet3 at 42 dB (house key denoise.podcast_atten_lim_db), unchanged until the owner decides) cleans real podcast recordings; the Shorts/presenter chain uses `deep-filter --pf -a 24` (house key denoise.deepfilternet_cmd) or `podcast_voice_isolator.py --studio-dereverb` / `voice_chain.sh --studio` for reverberant room phone takes (2-channel spatial NARA-WPE + MossFormer2_SE_48K + DeepFilterNet3 + post-compressor downward expander + zero-lag sample alignment vs raw). The course English dub chain uses DeepFilterNet3 with an attenuation limit of 24 dB on the synthetic Chatterbox Nano mix. They have separate approvals and settings; do not copy the 42 dB setting into the voice-env, or the 24 dB limit into the podcast chain, without a new owner decision.

## Zero-echo studio dereverberation (reverberant phone takes)
When `DeepFilterNet3` alone leaves room reverberation/echo or shifts timing (`~29 ms` trim/lookahead), run the commercial-safe studio chain and verify with `voiceqa.py --check-studio`:
```bash
python3 shared/scripts/podcast_voice_isolator.py audio/voice_raw.wav audio/voice_clean.wav --workdir work/studio_voice --studio-dereverb --require-neural
python3 skills/video-qa-gate/scripts/voiceqa.py --check-studio audio/voice_raw.wav audio/voice_clean.wav
```
This runs 2-channel spatial `NARA-WPE` (MIT) + `MossFormer2_SE_48K` (Apache-2.0) + `DeepFilterNet3` (MIT/Apache-2.0) + room-mode EQ + 2-stage compression BEFORE the soft downward expander + 2-pass linear loudnorm + cross-correlation lag alignment (`0` sample drift vs raw).

## Pitfalls
- Measuring a Remotion render before master: its level is arbitrary; always master then measure.
- Judging only the whole-file number (hot cold open / outro), or judging pass 1 instead of the final AAC file. Shipping a loudnorm master whose pass-1 `normalization_type` was `dynamic` without noticing.
- `loudnorm` single pass pumps; always the measured two-pass form.
- Do not normalise the BGM to -14 on its own; mix it about -25 LUFS (house key bgm.under_voice_lufs) under the voice with the vocal-pocket EQ (see `bgm-vocal-pocket-mix`).
- Clipping after the mix: check true peak with `ebur128=peak=true` (not just `volumedetect`).
- Cuts: 10 ms fades at every joint (`build_edit.py` does it) or you get clicks.
- Raw/intermediate wavs are big: list them in the notes for owner-approved cleanup, do not delete without the delete guard.

## Long TTS narrations: lower the limiter target on a gate miss
On a 3 minute 16 second synthetic narration the final level step missed the true-peak ceiling by 0.1 dB; re-leveling from the DeepFilterNet3 output with the limiter target 0.8 dB lower passed (recorded fallback, see `cards/aspects/loudness-mastering.md`). Automated in `shared/scripts/narration_render/finish_chain.py`.

## QA checklist
- [ ] Supplied "clean" audio measured, not assumed; voice raw kept.
- [ ] Demucs output listened to between words: no bed, no musical bleed, no watery artefacts on sibilants.
- [ ] Voice clean at about -14 LUFS (house key loudness.integrated_lufs), true peak within `cards/aspects/loudness-mastering.md` ceiling before mix.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Reference intake, start gate, ASR determinism, and lexicon QC
- **Reference intake checks:** Measure originals without modifying them (record `sha256` before and after). Verify no ADC clipping (note that a peak sitting exactly at -3 dBFS can be post-normalise rather than clipping), report non-negligible DC offset, check for mains hum (50 Hz in 50 Hz regions) and hiss, keep mid-take silences <= 2 s, keep a verbatim `ref_text` matching what was actually spoken (not only the script), and never report a single continuous take as "best of five".
- **Start gate:** The first frame above -40 dBFS is not automatically a clean start. Slice-decode the pre-main region in both languages and reject any garbled lexical prefix - a full-file ASR pass with a single language flag can silently skip a garbled prefix.
- **ASR sample-rate & determinism:** Always decode audio to 16 kHz mono before feeding a 16 kHz ASR model (feeding a 24 kHz array as 16 kHz produces false "wrong name" failures). Do not run CPU Whisper in production (Owner Directive #3: zero silent CPU production fallbacks, and loaded-CPU int8 causes silent phrase drops); run GPU `int8_float16`, `temperature=0`, explicit `--threads N` (or default `cores - 1`) via `gpusched run`. Use explicit `--device cpu` only when deliberately requested (never as a silent fallback), and keep `CHAOSCUT_ALLOW_CPU_TESTS=1` strictly for GPU-less unit test suites. A transcript that changes between two runs of the same file is a pipeline fault, not a voice fault.
- **Name/lexicon gate & dialect listen:** A CER/WER pass is not a name pass; maintain protected terms (brand, presenter, game titles) with forbidden variants where one wrong near-homophone is a FAIL, and fix pronunciation via the lexicon rather than misspelling captions. Dialect delivery is a human listen gate (stiff formal Arabic can pass CER and still fail); in-tool audio listeners propose issues but never replace acceptance by ear.

## Dual-Scale Early+Late Studio Dereverb & Pure-Linear Stem Headroom

- **Eliminating `10-95 ms` Room Slapback Without Dynamic AGC Tail Pumping:** `podcast_voice_isolator.py --studio-dereverb` uses a `5.33 ms` STFT hop (`10.7-42.7 ms` multi-tap early slapback + `26.7-240 ms` frequency-dependent RT60 late decay with SRR-gated vowel/consonant protection), passes `-D` (`--compensate-delay`) to `deep-filter`, avoids `boostbelow` dynamic EQ boosts and dual-compressor makeup on decaying tails, and forces `target_lra=20.0` pure linear Pass-2 gain (`--target-i -16.0` pre-mix headroom) so `loudnorm` never falls back to dynamic AGC that pumps `20-95 ms` room tails.
- **Free-Decay `voiceqa.py` Verification:** Always gate presenter voice stems with `voiceqa.py --check-studio --require-dereverb-improve --telemetry`, evaluating free-decay syllable offsets (`spk[i-3]` with no next-word onset inside `21-96 ms`).
