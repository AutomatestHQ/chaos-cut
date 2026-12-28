# Default Automatest course English dub voice: Chatterbox Nano + DeepFilterNet3 cleanup (fallback: V)

Decided 2026-12-11 (Africa/Cairo) by the owner's ear in a blind A/B. Metrics only screened.

## The decision
- Test: Chatterbox Nano vs the Qwen3-TTS LoRA "V". One variable: the TTS model. Same 8 lines (spoken text incl. the meaning-first rephrases on rows 3 and 8), same 6 seeds, same trim, same picker, same joint placement, same room tone and mix, same video, atempo 1.0, -14 LUFS (house key loudness.integrated_lufs), true peak under -1.5 dBTP (house key loudness.true_peak_max_dbtp), no RVC, no per-line references.
- Owner pick (blind): the Chatterbox side. Words: "I like this one better. We need some noise cancelling and quality refinement. But it is the better pick."
- Result: **Chatterbox Nano = default English dub voice. V = fallback** (`approved-voice-baseline-v.md`).
- The ear overrode the screening metrics. ECAPA vs held-out real clips was higher for V (0.823 vs 0.589); whole-mix ASR errors were 2/65 (Nano) vs 4/65 (V). Do not use ECAPA to veto the owner's pick.

## Default chain (owner's picks, 2026-12-11, blind)
**Chatterbox Nano** (pins below) -> best-of-6 -> mix (room tone, fades, highpass 60 Hz) -> **DeepFilterNet3 on the final mix, attenuation limit 24 dB** (`skills/voice-cleanup-loudness/scripts/dfn_denoise.py`) -> re-level to **-14 LUFS (house key loudness.integrated_lufs)**, true peak at or below **-1.5 dBTP (house key loudness.true_peak_max_dbtp)** (measured -1.7 dBTP), atempo 1.0.

## Recipe
- Reference: ONE clean clip of the owner's real English voice (about 12 s, 24 kHz), the same clip V used as its reference. Held-out real clips stay out of conditioning. Never any other person's voice, never synthetic audio.
- Model: `ChatterboxTurboTTS.from_pretrained(device="cpu", nano=True)` from the GitHub master of resemble-ai/chatterbox (the PyPI 0.1.7 package has no Nano). Defaults kept: temperature 0.8, top_k 1000, top_p 0.95, repetition 1.2, loudness normalisation on. No exaggeration or cfg (not supported on Nano).
- numpy 2 fix: `norm_loudness` promotes float32 to float64; cast the result back to float32 (same maths) or the model call fails.
- Best-of-6: seeds 1234, 2024, 3141, 4096, 7777, 9999, seeded immediately before each generate; pick with `skills/tts-best-of-n-take-selection` (hard filters, then WER, then ECAPA vs held-out real clips, then F0-contour correlation). ASR for WER at temperature 0.0 (the default temperature fallback hallucinated on a busy CPU).
- Mix: room tone, 6 ms in / 15 ms out fades, highpass 60 Hz, linear gain plus limiter to -14 LUFS (house key loudness.integrated_lufs) (measure the final file), atempo 1.0.
- Runs on the GPU workstation GPU path by the owner's decision (2026-12-12): the approved chain is installed on the GPU workstation and verified there ([english-dub-chain.md](english-dub-chain.md), scripts `shared/scripts/english_dub_chain/`). CPU-only is a last resort and runs under the shared workstation thermal guard (house keys workstation.thermal); a CPU-only run reached 88 C within about 40 s. The earlier box CPU timing was about 3 to 5 s per take.
- Reproducibility: reproduce the approved baseline file bit-for-bit before changing any variable.

## Pins and caveats (record these in every course delivery)
- Licence: code and weights MIT (permits commercial use with the notice kept). Pinned: code commit ab55923c27757c90cfcc407baa57dc25a7d25217; weights ResembleAI/chatterbox-nano revision 71ccd1d0081b430592cea481f4307e764e07bc64 (card says license mit).
- Retired upstream: the repo says retired and unmaintained since Aug 2026. It stays public, but expect no fixes. Pin the commit and the weights revision, keep an archived copy, never depend on "latest".
- Watermark: every output carries Resemble's inaudible Perth watermark. Leave it on (it survives gentle denoise; detector value stayed 1.0). It does not replace the Udemy AI-audio disclosure, which stays the first sentence of the course description.
- Likeness: the cloned voice is the owner's own voice only (reference = his real recording).

## Refinement log (owner asked for noise cancelling and quality refinement; one variable per blind pair)
| # | Variable | Outcome |
|--|--|--|
| 1 | Post-denoise of the finished mix: DeepFilterNet3, attenuation limit 24 dB, re-levelled to -14 LUFS (house key loudness.integrated_lufs) | **Owner picked the cleaned side** (2026-12-11): it is "obviously better" than the uncleaned baseline. Now part of the default chain. Gaps went from -51.7 to -67.4 dBFS; ECAPA 0.589 to 0.575 (unchanged within noise); whole-mix ASR errors 3/65 to 2/65; Perth watermark still detected. |
| 2 | Chatterbox Turbo (350M) vs Nano, both with the same cleanup (DeepFilterNet3, 24 dB limit) | **Owner picked Nano**: it "sounds more like me". **Turbo is tested and rejected by ear.** ECAPA again favoured the loser: Turbo 0.727 vs Nano 0.575 (whole mix vs held-out real clips); vs c09 0.666 vs 0.480; whole-mix ASR errors 3/65 (Turbo) vs 2/65 (Nano); dry-take WER 0 on both. Turbo pins: weights ResembleAI/chatterbox-turbo revision 749d1c1a46eb10492095d68fbcf55691ccf137cd (MIT), same code commit. |
| Optional next, not rendered | 1st: gentle de-esser around 6 to 8 kHz; 2nd: presence EQ or high shelf. One variable per blind pair, only if the owner wants more polish | Optional. |

## Diagnosis of the noise (measured on the winning clip)
- The reference clip is clean: noise floor about -93 dBFS, SNR about 74 dB. Cleaning the reference does nothing.
- The model's own takes carry little steady noise (a speech-trained denoiser changed their quiet frames by about 1 dB). No clipping.
- Most of the audible noise was the mix's own synthetic room tone: -51.7 dBFS in the final mix, only 38 dB below the speech. A gentle DeepFilterNet3 pass on the mix lowers the gaps by about 16 dB with speech level and ECAPA essentially unchanged, and Whisper stops hallucinating on the cleaned windows.
- Lesson: before denoising a TTS clone, measure where the floor comes from (reference, model, or the mix recipe's own bed).

## Tooling for the denoise step
`skills/voice-cleanup-loudness/scripts/dfn_denoise.py` (DeepFilterNet3 0.5.6, Python 3.12, CPU torch 2.2.x). It needs its own venv because the pinned Chatterbox environment uses a different torch.

## Nano torch stack (2026-12-14)
The Nano venv runs torch 2.15.0 (CUDA 13.2 wheels), torchaudio 2.11.1, transformers 5.27.1 (was torch 2.6.0+cu124, transformers 5.2.0). Evidence: blind listening on 4 pairs by the owner ("My human ears are unable to find the differences") plus matching objective metrics (0 ASR word errors on both sides, ECAPA to the reference within 0.003, same loudness and duration, raw waveform correlation >= 0.9988); record `docs/setup/ab-records/nano-venv-torch-2.15-blind-2026-12-14.json`, summary `docs/setup/ab-evidence/nano-torch-2.15-blind-2026-12-14.md`. Install chatterbox with `--no-deps` over `scripts/setup/requirements/nano.txt` (its own pins are 2.6.0 / 2.6.0 / 5.2.0 / gradio 6.8.0 and are overridden). Same seed gives a near-identical, not bit-exact, voice, so re-run the blind check before any further stack bump.
