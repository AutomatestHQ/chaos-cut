# Bilingual & Dialect Code-Switched Voice Cloning: 3-Architecture 6 GB Playbook & 11-Pair Blind Tournament

Empirical engineering reference for training commercial-safe (`MIT` / `Apache-2.0`) colloquial dialect + inline-English code-switched single-speaker TTS models on a shared `6 GB` workstation (within the derived `workstation.vram.peak_ceiling_gb` guard in `shared/house-standards.json`) without classical-register (*tanween*) drift or garbled English technical nouns.

## 1. Root Causes of Zero-Shot & Naive Fine-Tune Failures

Field audits of zero-shot syntheses and legacy YouTube-mined fine-tunes exposed five concrete failure mechanisms:

1. **Single-pass ASR phonetic corruption of inline English:** Unconstrained Arabic ASR transcribes English technical words into nonsense Arabic syllables (for example turning `"best practices"` into unrelated Arabic words) or inconsistent transliterations. Training on those pairs actively teaches the text-to-speech attention heads to mumble whenever technical terms appear.
2. **Silence/noise foreign-language hallucinations:** Unfiltered Whisper segmentation over long talks injects non-target language hallucinations (Spanish, Tagalog, Urdu, Malay) during breaths and room noise.
3. **Unprompted formal-register (Fusha) normalization & base-model *tanween*:** Upstream multilingual bases trained predominantly on Modern Standard Arabic add classical *tanween* endings to names and nouns, while unprompted ASR rewrites colloquial phrasing into stiff formal text.
4. **Sub-2-second scraps (`< 2.0 s`):** Ultra-short cutouts produce noisy reference speaker embeddings and flat, clipped prosody.
5. **Over-length mid-word truncation (`> 12.0 s`):** Trainers with fixed token ceilings (such as `max_speech_len = 800` at `~62.5 Hz`, roughly `12.8 s`) silently chop `13-20 s` clips mid-word while keeping the full transcript, teaching premature `EOS` cutoffs and tail gibberish.

## 2. Hybrid Gold Dataset Standard (`35-40+ Minutes`)

Combine two 100% real-voice sources from `<owner>` (zero synthetic audio, zero cross-speaker audio):

- **Layer A - Expressive Emotion-Block Mic Session (`12-15 min`, `~135-150` lines across `5 x ~3 min` takes):** Authored via `skills/expressive-voice-recording-script` (`-12` to `-6 dBFS` sample peak, `<= -3 dBTP` true peak, `48 kHz` `24-bit` mono dry WAV). Take 1 locks `<owner>`'s name, greeting/sign-off, and core domain nouns across *calm explanation*, *excitement*, *question*, *light sarcasm*, and *encouragement*; Takes 2-5 cover warnings, live-class walkthroughs, contrasts, praise, and numbered lists.
- **Layer B - Curated Existing Dry-Mic & Studio Recordings (`20-28 min`):** Re-sliced from long raw desk/studio recordings (`yt-dlp -f "251-1/251/bestaudio[language=ar][format_id!*=drc]"` when mining multi-track uploads so synthetic auto-dubs on `251-0` and `-drc` pumping are never ingested; car/street shoots excluded).

### Hard Clause & Transcript Gates (`skills/voice-clone-lora-training/scripts/curate_bilingual_corpus.py`)

- **Duration window:** Every training clip is a complete clause between **`4.0 s` and `11.5 s`** (the upstream slicer handles `>= 250 ms` silence snapping and `0.20-0.25 s` breath pads; `curate_bilingual_corpus.py` validates durations, text/ASR hygiene, path containment, and stratified splits).
- **Dual-ASR + bilingual orthography check:** Verify every clip with two ASR passes (`--second-asr-jsonl`, `CPU float32` or `CUDA int8_float16`; never `int8` on a busy CPU). Keep colloquial dialect words as spoken, and write inline English technical nouns consistently in native Latin script (using TTS-input-only lexicon respellings strictly for confirmed multi-seed slips - for example avoiding Arabic `"إيه آي"` for `"AI"`, which Egyptian models parse as `"إيه؟"` + pause; use `"إي آي"` or native Latin `"AI"` depending on the architecture's tokenizer).
- **Isolated hold-out set:** Hold out `6-10` untouched real clips (`6-10 s` each, stratified across pure dialect and heavy technical code-switching via `--require-holdout`) never seen in training or validation.

## 3. Top 3 Commercial-Safe Trainable Architectures (`workstation.vram.peak_ceiling_gb` Guard)

Select diverse model families rather than ranking candidates by zero-shot `ECAPA`:

| Slot | Model / Base Checkpoint | Code & Weights Licence | Architecture & Tokenizer Advantage | 6 GB Workstation Recipe |
| :--- | :--- | :--- | :--- | :--- |
| **Arch 1** | `oddadmix/chatterbox-egyptian-v0` | `MIT` (verify pinned commit + weights SHA-256 before commercial ship) | `500M` autoregressive LLaMA `T3` (`2,454`-row text embedding, `mtl_tokenizer.json` `2,352` tokens) dialect-pretrained on colloquial Egyptian + frozen `S3Gen` flow (`s3gen.safetensors`). Eliminates upstream MSA *tanween*. | Freeze `VoiceEncoder` + `S3Gen`; PEFT LoRA (`r=16`, `alpha=32`, `dropout=0.1`) on `T3` attention/MLP projections; `bf16` base + `fp32` LoRA; `batch=1`, `grad_accum=4`, `lr=3e-5` cosine, `10-12` epochs (`~3.4-3.8 GiB` VRAM). |
| **Arch 2** | `itshamdi404/Egy_Arabic_Qwen3-TTS-12Hz-1.7B-Base` (on `Qwen/Qwen3-TTS-12Hz-1.7B-Base`) | `Apache-2.0` (verify pinned base + adapter cards) | `1.7B` dual-stream `12 Hz` codec LLM (`16` RVQ codebooks) with Qwen3's **`151,936`-token multilingual BPE text tokenizer**, encoding inline Latin technical identifiers natively without grapheme hacks, pre-adapted on ~90h Egyptian speech. | Pre-extract `12 Hz` `audio_codes` offline first (`prepare_data.py` (upstream)), unload tokenizer, then train PEFT LoRA (`r=16`, `alpha=32`, `dropout=0.1`) on `talker` + `code_predictor` with `sdpa`, `gradient_checkpointing`, `batch=1`, `grad_accum=4`, `lr=3e-5` (`~3.9 GiB` train / `~4.6 GiB` infer VRAM). |
| **Arch 3** | `silma-ai/silma-tts` (`SilmaTTS_V1_Small`) | Verify dataset lineage + code/weights/tokenizer SPDX on pinned commit/SHA-256 in `shared/models-manifest.json` before commercial ship (HF card claims `Apache-2.0`) | `150M` non-autoregressive bilingual Arabic+English Flow-Matching `DiT` (`dim=768, depth=18, heads=12` + `Vocos` `24 kHz`; verify non-Emilia dataset lineage before ship). Zero autoregressive repetition/skipping loops. | Fine-tune `DiT` flow backbone (`batch=2`, `grad_accum=4`, `lr=5e-5` warmup+cosine, `checkpoint_activations=True`, `bf16`, `40-60` epochs on `35-40 min` single-speaker corpus, `~2.8-3.4 GiB` VRAM). |

## 4. Gate-0 Mechanical Pre-Flight (Before Training & Before Human Listening)

1. **Untouched base loss check:** Compute initial cross-entropy loss on 1 validation batch before step 1. Loss `>= ln(vocab)` flags a token-offset or double label-shift bug - abort and fix collate alignment before training.
2. **20-step VRAM & thermal dry-run:** Run shortest + longest (`11.5 s`) clips under `skills/gpu-job-on-shared-workstation/scripts/vram_guard_run.sh` (limit derived from `shared/scripts/house_standards.py vram guard_mib`) inside one `workstation-gpu-session` window (`power-saver` profile, `nice -n 10`, `<= 7` CPU threads, `ROLLBACK.md` written first).
3. **Post-train automated Gate-0 screen:** Synthesize a fixed 6-sentence bilingual benchmark pack (`<owner>`'s name, product compounds, inline English code terms, numbers, and conversational questions). Reject any checkpoint that exhibits classical *tanween* on `<owner>`'s name, clipping, `>= 1.0 s` internal stalls, or corrupts inline English technical terms under `faster-whisper-large-v3` (`float32`).

## 5. The 11-Pair Blind King-of-the-Hill Tournament (`skills/tts-blind-ab-test`)

Metrics (`WER`, `ECAPA`, `F0` contour correlation) screen broken checkpoints and pick top epochs per architecture, **never** the winning voice. Every human test is a house `loudness.integrated_lufs` (`true peak <=` house `loudness.true_peak_max_dbtp`) loudness-matched blind A/B pair (`skills/tts-voice-clone-ab-tuning/scripts/blind_pair.py`) with neutral two-letter filenames and `.key-do-not-share.txt` revealed only after `<owner>` decides.

### Stage A - Architecture Elimination Bracket (Pairs 1-3 -> Crowns Champion & Fallback)

All three models render the exact same 6 bilingual benchmark lines using best-of-6 seeds (`1234, 2024, 3141, 4096, 7777, 9999`) and identical room-tone/leveling:

- **Pair 1:** **Arch 1 (`Chatterbox-Egyptian` LoRA)** vs **Arch 2 (`Egy_Qwen3-TTS-1.7B` LoRA)**.
- **Pair 2:** **Winner of Pair 1** vs **Arch 3 (`SILMA-TTS` Bilingual DiT)** -> crowns **Architecture Champion**.
- **Pair 3:** **Loser of Pair 1** vs **Runner-up of Pair 2** (if needed to lock the **Official Fallback** architecture).

### Stage B - Single-Variable King-of-the-Hill Refinement Ladder (Pairs 4-11 -> Winning Formula)

Starting from the **Architecture Champion** preset, freeze all fields and vary **strictly one variable per pair** (updating the hill baseline only when the challenger wins by ear):

- **Pair 4 (Checkpoint Epoch):** Best validation-loss epoch vs highest held-out `ECAPA` / prosody-variance epoch (`e.g. epoch 7 vs epoch 11`).
- **Pair 5 (Adapter Capacity):** LoRA `rank 16 / alpha 32` vs `rank 32 / alpha 64` (same `lr=3e-5`, same data).
- **Pair 6 (Code-Switch Input Orthography):** Pure raw inline Latin technical terms vs targeted bilingual lexicon (`on_slip` respellings only on confirmed multi-seed slips).
- **Pair 7 (Reference Conditioning Anchor):** Calm studio teaching reference (`~10 s`) vs expressive live-announcement reference (`~10 s`), single-language/register clean onset.
- **Pair 8 (Expressiveness / Guidance Scale):** Default CFG / exaggeration (`0.5` / `temp 0.7`) vs expressive setting (`0.68` / `temp 0.8`).
- **Pair 9 (Best-of-N Seed Pool Depth):** Single fixed seed (`1234`) vs `skills/tts-voice-clone-ab-tuning/scripts/pick_best_take.py` **best-of-6** lexicographic auto-pick.
- **Pair 10 (Post-Filter Cleanup):** Uncleaned linear-leveled mix vs **DeepFilterNet3 (`denoise.deepfilternet_atten_lim_db`)** before house `loudness.integrated_lufs` re-leveling.
- **Pair 11 (Fallback Cross-Check & Final Lock):** Tuned **Champion** vs tuned **Runner-Up Architecture** on a full 30-45 s mixed-script narration passage -> locks the production `preset.json` + `pronunciation-lexicon-ar-eg.tsv`.
