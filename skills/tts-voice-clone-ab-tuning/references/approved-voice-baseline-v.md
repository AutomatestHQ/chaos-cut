# Automatest course English voice: baseline "V" (now the FALLBACK)

> Update 2026-12-11: in a blind A/B the owner preferred Chatterbox Nano over V. Chatterbox Nano is the default English dub voice; V stays as the fallback. See `chatterbox-nano-default-voice.md`. Everything below is still the correct V recipe.

Recorded 2026-12-07 (Africa/Cairo), synced 2026-12-11. The owner's ear decided this in blind A/B tests; metrics only screened.

## Recipe
- Model: Qwen3-TTS 1.7B (Apache-2.0 code and weights), custom-voice path with a fixed mean x-vector.
- Adapter: single-speaker LoRA, rank 16, alpha 32, dropout 0.1, lr 3e-5, warm-up + cosine, epoch 7 picked by validation loss AND held-out ECAPA AND 0 WER. Trained ONLY on the owner's real English recording (about 2 min of clean speech, sentence clips verified by two ASR passes). No synthetic audio, no Arabic mixed in.
- Preset `baseline-wd2` (`templates/baseline-wd2.example.json`): sampling, decode `chunk_size=60` / `left_context_size=50`, `bfloat16` + `attn_implementation="sdpa"` (`flash_attn=False`), `PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True`, `x_vector_only_mode=False` (ICL mode), `torch.manual_seed` immediately before every generate call, and `-ar 24000` if running 24 kHz `loudnorm`.
- Lexicon & slot prep (`scripts/dub_prep.py`, `templates/lexicon.example.tsv`): respell only broken compounds/acronyms (`ChromeDriver`, `localhost`, `GitHub`, `JUnit`, `XPath`, `IntelliJ`, `pom.xml`) and keep identity terms (`Selenium`, `Allure`) untouched.
- Best-of-6 per line: seeds 1234, 2024, 3141, 4096, 7777, 9999 (the seed-1234 take stays in the pool). Auto-pick, lexicographic:
  1. Hard filters: no clipping, no internal silence >= 1.00 s, no gibberish tail, fits its slot at natural speed (start at the source start or up to 0.50 s earlier, end >= 0.10 s before slot end, >= 0.12 s gap after the previous line), fewer than 3 extra ASR words.
  2. Lower WER / exact match.
  3. Higher ECAPA cosine vs 3 held-out real clips.
  4. Tie-break: higher time-normalised F0-contour correlation vs the source line.
- Text: meaning-first localized lines (see `skills/meaning-first-dub-localization`), atempo 1.0, room-tone mix, linear loudnorm.

## Blind A/B evidence (8 lines, 30 s)
| Metric | A: single take | B: best-of-6 (= V) |
| :--- | :--- | :--- |
| ECAPA, whole mix vs held-out real | 0.786 | 0.833 |
| Mean per-line ECAPA | 0.599 | 0.667 |
| ASR errors, per-line windows | 2/65 | 0/65 |
| ASR errors, whole mix | 3/65 | 3/65 |
| F0 std, whole mix (st) | 3.74 | 3.56 |

Owner pick (blind): B. "I like this one more. The other one sounds artificial. Even though this one is still flat but it sounds like me."
Peak VRAM 4457 MiB (`nvidia-smi` total, gate 4768); llama-coder downtime 241 s, logged; `/health` OK after.

## Lost blind tests (do not reintroduce without the owner asking)
- RVC v2 voice conversion on top of the adapter: timbre closer, intonation unchanged, two words less clear.
- Per-line emotion-matched reference clips: the fixed-voice side won ("T is 100% the better option").
- Speeding up lines to fit (atempo 0.88-1.15x): retired. Rephrase or add a pause instead.

## Next lever
Remaining gap is flat delivery. Retrain the adapter on the expressive recording (`skills/automatest-training/references/en-expressive-recording-script-v2.md`), re-run best-of-N, then one blind A/B against V. One variable at a time.
