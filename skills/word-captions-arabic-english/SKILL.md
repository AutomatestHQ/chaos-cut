---
name: word-captions-arabic-english
description: >-
  Use when building word-synced burned-in captions for a Short, especially mixed
  Arabic and English (RTL line with inline LTR terms): ASR word timestamps,
  normalising to the approved script, onset snapping, edit remapping, styling
  and safe zones.
---

# Word captions: Arabic + English, onset-snapped

> **Rules and numbers live in the aspect card** [`cards/aspects/captions-ar-en.md`](../../cards/aspects/captions-ar-en.md) (REVAMP card restructure, 2026-12-11). This page keeps the scripts, templates and field lessons for that aspect; where it differs from the card, the card and `shared/house-standards.json` win.

## Use when
- You build word-synced burned-in captions, especially mixed Arabic and English.
- Caption timing drifts from the speech or words changed after a cut.

## Do not use when
- You write Arabic copy or social posts rather than burned-in captions: use an Arabic RTL copy skill.
- You caption a dub or translated track: use the dub pages owned by Orchestrator (`skills/meaning-first-dub-localization`).
- You need a first ASR draft of subtitles or a dub source, or an ASR model bake-off for dialect speech: use `skills/subtitle-asr-draft` (Orchestrator). This skill starts from the approved script and syncs burned-in words.


Inputs: clean voice (`voice-cleanup-loudness`), the **approved script**, the EDL (`data/edl.json`). Outputs: `data/words.raw.json` (ASR, never edited), `data/words.source.json` (normalised, source timeline), `data/words.json` (edited timeline - the only file Remotion reads), `data/onset_snap_report.json`.
Related existing skill: `captions-subtitles` (rules: one caption layer, verbatim, zoom-crop mixed script from rendered frames). This skill adds the exact pipeline and the lessons.

## Step 1 - ASR word timestamps (faster-whisper, house profile)
> **Current way: [`skills/transcription`](../transcription/SKILL.md)** (pinned models with checksums, GPU gate that asks the GPU watcher and holds instead of silently using the CPU, generic normaliser, ASR QA). Pass `--script <drive_script.txt>` to `transcribe.py` so the Drive script seeds the dialect + inline-English `initial_prompt`. The `transcribe_words.py` below is the older entry point (auto mode falls back to the CPU when VRAM is low or unreadable); keep it for old episodes only.
```bash
S=$VP/skills/word-captions-arabic-english/scripts
python3 $S/transcribe_words.py audio/voice_clean.wav data/words.raw.json --lang ar   # house profile: GPU if usable, else CPU fallback
```
- **Model, compute type and device come from the house file (key `asr`), see the `captions-ar-en` card.** The CPU fallback exists because on a 6-8 GB CPU box `large-v3` float32 was OOM-killed and `large-v3` int8 produced garbage Arabic; never trust a model you did not read the output of.
- Deterministic settings baked in: temperature 0, beam 5, no VAD, no previous-text conditioning. `--prompt "<brand and term list>"` helps spell brand/game names. Run on the Demucs voice, not the noisy raw.
- Expect colloquial dialect, split/merged words, wrong terms. The raw file is evidence; fix in the next step.
- When a provider emits `word_info` offsets in UTF-8 bytes, convert them with `python3 skills/word-captions-arabic-english/scripts/transcribe_words.py --from-byte-offsets PROVIDER.json OUT.raw.json` or `python3 shared/scripts/utf8_word_offsets.py --ingest-json PROVIDER.json` before slicing mixed Arabic-English text. Do not index a Python string with byte offsets. Custom vocabulary is capped at 1000 terms.

## Step 2 - normalise to the approved script (Drive-script reference)
Generic version now shipped: `skills/transcription/scripts/normalize_words.py` (script alignment, split/merge, deviations with ids, language tags, glossary, `--script-sync` phonetic/dialect near-match adoption of Drive script spellings while keeping genuine spoken additions/substitutions verbatim). The per-episode recipe below stays valid when you need full hand control. Write a small `normalize_words.py` per episode (**not shipped**: it is hand-written for each episode's script; an episode example exists only in the episode folder, not in this repo): list `(word, start, end, lang, emphasis_key)` using raw indices for times, merging ASR splits (two raw tokens -> one script word: start of first, end of second), replacing ASR spellings with the script's. Rules:
- Keep the script's spelling and colloquial forms (e.g. keep "إنه هو" even if ASR heard "إن هو"); record every deviation in `notes/production-notes.md`.
- Hyphen merging (`--merge-hyphens` / `merge_hyphens=True` in `normalize_words.py`) is **off by default** (`merge_hyphens=False`) until evidence on real episodes exists. When opted in, it merges touching ASR-split hyphenated tokens (gap <= house key `captions.hyphen_merge_max_gap_s`, e.g., `"one"` + `"-time"` -> `"one-time"`) before chunking while leaving paused dashes and negative numbers (`"-5"`) untouched.
- `asr_verbatim` vs. `display_card_text`: keep spoken expansions verbatim on captions/visemes (house `captions.text_source`, e.g. `"R M R F"`, `"nine and a half kilobytes"`, `"The link is in the description."`) while passing `--reconciliations` to emit literal syntax (`"rm -rf"`, `"9.5 KiB"`, `[link]`) for `CameraBoard` cards.
- `lang: "en"` on Latin terms (game/brand names); everything else `ar`. Emphasis is a **key** (`hot|bad|good|info`) from the storyboard, resolved to colours by the brand kit.
- Keep raw and normalised files separate; the normaliser reads raw and writes source-timeline JSON.

## Step 3 - CTC forced alignment (default-first) + pause-initial sync gate + fine onset snap
Raw Whisper `large-v3` word starts after pauses (>= house key `captions.sync.pause_min_ms`) drift by **280 ms median / 470 ms max** in Arabic (175 ms / 680 ms in English), which `onset_snap.py`'s +/-80 ms window cannot repair alone. **CTC forced alignment is now default-first** on verbatim source words, cutting post-pause error to **23 ms median / 43 ms max** in Arabic (42 ms / 257 ms in English):
```bash
T=$VP/skills/transcription/scripts
# 3a. Default-first CTC forced alignment on verbatim source words (anchors code-switched Latin/numeric tokens to bounded Whisper spans - no silence smearing)
python3 $S/ctc_align.py audio/voice_clean.wav data/words.source.json data/words.ctc.json --lang ar
python3 $T/words_schema.py merge-times data/words.source.json data/words.source.json --times data/words.ctc.json

# 3b. Pause-initial acoustic sync gate (house limits: captions.sync.* keys in cards/aspects/captions-ar-en.md)
python3 $S/caption_sync.py check audio/voice_clean.wav data/words.source.json || \
  python3 $S/caption_sync.py fix audio/voice_clean.wav data/words.source.json --out data/words.source.json

# 3c. Fine acoustic onset micro-snap (--window 0.06 after CTC; use 0.08 only if CTC was skipped; --trim-silence is on by default)
python3 $S/onset_snap.py --audio audio/voice_clean.wav --words data/words.source.json --out data/words.source.json \
   --report data/onset_snap_report.json --window 0.06 --keep-first
```
- `ctc_align.py` uses pinned commercial-safe CTC models (`jonatasgrosman/wav2vec2-large-xlsr-53-arabic` Apache-2.0 for Arabic; `torchaudio WAV2VEC2_ASR_BASE_960H` for English; never `MMS_FA` CC-BY-NC). Under `--lang ar`, out-of-vocab Latin/numeric tokens anchor to their bounded input Whisper spans instead of smearing across silence gaps.
- `caption_sync.py fix` preserves the original JSON envelope (`{"schemaVersion", "words": [...]}` or legacy list), key style (`word`/`start`/`end` vs `w`/`s`/`e`), and all extra per-word keys (`lang`, `key`, `prob`, `src`, `timing_src`) while enforcing monotonic `start < end` and `prev.end <= next.start`.
- `onset_snap.py` looks +/-60 ms (post-CTC) or +/-80 ms (raw ASR) around each start for the steepest 5 ms-hop dB rise (>= 6 dB in 40 ms after a local dip) on the clean voice and snaps the start to the 25% crossing. Before local snapping, `--trim-silence` (on by default; `--no-trim-silence` disables) advances any phrase-initial word whose ASR start sits inside leading silence to the true acoustic speech onset inside `[start, end]`, and trims trailing silence tails. It also (a) **keeps every extra key** (emphasis key/colour, lang) through the re-timing and fails if one would be lost, (b) **reverts both words** when two neighbours snap onto the same onset (zero-length word), (c) **clamps ends at pauses** (>= 0.25 s of near-silence starting inside a word) so the active highlight does not hang through them, and (d) after every post-fix, **clamps any leftover end that is past the next start, then asserts every end <= the next start**. **Report to the owner:** `caption_sync` stats + `snapped N/total`, `|shift| median/p90/max ms`.
- **Be honest:** words without a clear onset keep CTC (or ASR) timing; spot-check by ear/frames on emphasis words and the last word. Align and snap on the **source** timeline (audio untouched), then remap.

## Step 4 - remap to the edited timeline + post-remap sync gate
```bash
python3 $S/remap_timeline.py --edl data/edl.json --words data/words.source.json --out remotion/public/data/words.json
# Post-remap sync verification on the EDITED voice track to catch EDL cut/atempo drift before Remotion renders:
python3 $S/caption_sync.py check audio/voice_edit.wav remotion/public/data/words.json
```
Sped-up or cut segments shrink/shift timestamps; words in removed gaps snap to the next kept segment. Copy `onset_snap_report.json` next to `words.json`. Render in Remotion with `captions.lead_frames = 2` (~67 ms at 30 fps) and floored frame quantization (`motion.time_quantise`).

## Step 5 - captions in Remotion (template `remotion-vertical-short/templates/PhraseCaption.tsx`)
- **Phrase chunks**, not scrolling karaoke: 3-4 Arabic words per chunk, <= 2 lines; chunk stays until the next starts (<= 0.45 s tail); active word pops (spring) and takes its emphasis colour, spoken words keep it.
- **Connected Arabic needs a font that joins glyphs.** Handjet (variable, SIL OFL) joined correctly in the Chrome render; Handjet is the single Arabic+English pixel font (owner decision 2026-12-12); keep `'Noto Sans Arabic'` as fallback. Proof with a `CaptionTest` still of the real strings before building (render and zoom-crop it).
- **Inline LTR terms:** wrap in `<span dir="ltr" style="unicode-bidi:isolate">` with the Latin display font (smaller size, e.g. 38 vs 78) so terms like a game or product name keep their order and a shared baseline.
- **Word gaps:** spacing collapsed in the first render (words touched). Give each word explicit margins (13 px Arabic, 18 px Latin) and `display:inline-block`; re-check on a crop.
- Legibility: dark translucent plate + hard offset text shadow (5 px); sizes about 78 px Arabic / 38 px Latin on 1080 wide.
- **Safe zones (1080x1920):** captions inside x 64..936 (right margin 144) and bottom edge <= y 1490 (bottom UI starts 1500). Nothing in the top 180 px.
- **No captions over the end card.** Captions are mounted only for `SPEECH_FRAMES`.
- Title/hook text that is not spoken verbatim is a conscious deviation - flag it in the hand-off.


## Clause-boundary chunking & dark-mode logo hygiene (Bloodborne v1 review, 2026-12-16)
- **Clause-boundary chunking & Arabic no-orphan boundary list:** Never split a 2-4 word caption chunk mid-clause across sentence boundaries or leave a dangling Arabic preposition/relative (`اللي`, `على`, `من`, `في`, `إن`, `عن`) at the end of a chunk when the adjacent neighbor sits within `< 0.4 s` / `>= 0.4 s`. Run `python3 skills/word-captions-arabic-english/scripts/chunk_words.py data/words.json --check` to verify `0` dangling boundary orphans before Remotion render.
- **Dark-mode logo inversion:** Never place a dark-ink `PD-textlogo` SVG inside a solid bright white rectangle over dark studio or split-screen backgrounds. Invert dark-ink wordmarks to crisp `#F8FAFC` / `#FFFFFF` on transparent or translucent dark plates via `shared/scripts/sync_official_logos.py invert-svg`.

## Pitfalls
- Losing the emphasis colours in a later re-timing pass (re-attach by index from the source file; `onset_snap.py` now does).
- Editing `words.raw.json` by hand (lose provenance). Snapping after remap (the audio is on the source timeline). Snapping the sped-up greeting (`--keep-first`/hand-set it). Forgetting the monotonic end <= next-start check after a later re-timing pass (the script now asserts; keep the check if you edit times by hand).
- Checking Arabic in HTML/editor instead of the rendered frame.
- A Latin-first line inside an Arabic block flips the layout on live platforms (see `publish-preflight`).

## QA checklist
- [ ] Raw, source and edited word files all present; deviations from script listed.
- [ ] Snap stats printed in the hand-off (N/total, median/p90/max); unsnapped words acknowledged.
- [ ] Rendered crops (2x) of: an inline-LTR phrase, an emphasis-colour phrase, the longest phrase, the last phrase - letters joined, gap at script boundary correct, baseline shared.
- [ ] All captions inside the safe box on the safe-zone contact sheet; none on the end card.
- [ ] Caption words equal spoken words (negations kept).

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).

## Alignment and symmetry (owner rule 2026-12-12)
Every caption (and every text card around it) follows the house `text_alignment.*` rules: one shared baseline per line, equal word slots, the block centred by its ink, the highlight changes colour only, symmetric padding, Arabic with connected glyphs and inline LTR terms as one run. Pillow renderers use `shared/scripts/text_layout.py`; Remotion keeps `alignItems: baseline` and equal margins (see the templates). Gate: `skills/video-qa-gate/scripts/text_alignment.py`. The baseline estimate ignores short Arabic punctuation glyphs whose ink ends above the letter baseline, including a trailing question mark. Evidence and root causes: `references/house/text-alignment-symmetry.md`.

## Typography per brand: matched Arabic + Latin font pair (owner the owner, 2026-12-12)

Numbers live in `shared/house-standards.json`, key `typography` (owner card `cards/aspects/captions-ar-en.md`). Validate a kit with `python3 skills/brand-kit-manifest/scripts/brand_typography_check.py BRAND_KIT.json`.

- **Arabic is mandatory.** Every brand declares `fonts.arabic` (a face that shapes and joins Arabic), `fonts.latin` and `fonts.mono`, and records each family's licence, source, file and licence text in `fonts.licences`. Only free-commercial licences are allowed (`typography.allowed_licences`). The bundled fonts, their OFL texts and sha256 values are in `shared/fonts/` (`fonts-manifest.json`); `skills/brand-kit-manifest/scripts/fetch_fonts.sh` verifies them and re-downloads a missing file from its Google Fonts source.
- **Subtitles mix Arabic and English in one line, so each kit declares a matched PAIR.** Arabic runs render in `fonts.arabic`, Latin runs (inline LTR terms, numbers) in `fonts.latin`, on one shared baseline, with matched x-height (Latin px = Arabic px x `typography.pair.latin_size_ratio`) and consistent weight. `PhraseCaption.tsx` picks the script from each word's letters and keeps RTL order with inline LTR runs (`bidiRuns.ts`).
- **retro** (`retro-8bit`): pixel/retro pair **Handjet** (Arabic, pixel) + **Pixelify Sans** (Latin). Press Start 2P stays for Latin-only display text, never for Arabic. Text colours (captions, highlight, cards) come from a **per-video game palette** matching the featured game (`palette.source = per-video-game`, `palette.game` names it), falling back to the retro brand colours (`palette.fallback = brand`). Example: `templates/brand-kit.retro.example.json`.
- **Automatest** (`automatest-tech`): tech pair **IBM Plex Sans Arabic** + **IBM Plex Sans**, with **IBM Plex Mono** for code and technical terms. Example: `templates/brand-kit.automatest.example.json`.
- **Other brands:** declare their own pair and palette in their kit.
- **Contrast:** text, highlight and card colours against their plate reach `typography.palette.min_contrast_ratio`, or an outline carries legibility (`typography.palette.outline_min_contrast_ratio`).
- **Rendered checks:** `skills/video-qa-gate/scripts/caption_typography_check.py` checks font pairing, script mixing, tofu, fallback and direction on the rendered runs; `text_alignment.py` checks mixed-line baseline and size when a region lists `runs`. Discrete QA items: `skills/video-qa-gate/references/qa-items.sprite-typography.json`.

## Caption integrity, single-layer, and rendered-frame QA
- **One visible caption layer:** Ship burned-in hardcoded subtitles only unless the owner explicitly asks for a soft sidecar as well. After upload, open the watch page with platform captions **off** to confirm there is no double caption layer and no unwanted auto-dub.
- **Overlay verbatim & negation:** Captions must equal the voice-over or kept speech with zero unexplained differences; do not invent tokens. Title and hook text must also be spoken in the kept window (or follow a brief ~1.5 s meta lead-in if the spoken claim follows immediately, per `cards/aspects/retention-editing.md`). Preserve negation (`مش`, `مافيش`, `not`, `no`, etc.) - token presence is not meaning.
- **Rendered-frame script-boundary zoom-crop:** Zoom-crop every mixed Arabic/English overlay from **rendered frames** (never from caption source or HTML preview) to verify the shared baseline and script-boundary spacing (catches raised Latin words in name pills).
- **Frame review cadence:** Inspect full frames at least every 5 s plus the first and last content edges. Ensure zero debug, file-name, or production labels appear on any shipped frame.
- **ASR orthography:** Preserve spoken colloquial Arabic forms; fix systematic noun errors (for example `ه` written for `ة`) before handoff while keeping raw and normalised word timestamps separately.

## Arabic & mixed-script copy and render QA (consolidated 2026-12-21)
- **Explicit UTF-8 & no synthetic keystrokes:** store and pass Arabic copy explicitly as UTF-8; never inject Arabic through `xdotool`-style synthetic key events, and read back first/last lines plus newline/signature counts after composer paste.
- **Bidi isolation & script-matched punctuation:** keep separate RTL Arabic and LTR English paragraphs where possible; isolate inline LTR runs with Unicode bidi isolates (never force mixed baselines with CSS `inline-flex` hacks). Match punctuation to script (`?` in Latin runs, `؟` in Arabic titles/captions) on the body baseline, with directional arrows/legends mirrored on RTL plates and 1–2 trailing emoji at line end only.
- **2x zoom-crop font-shape check:** inspect every mixed-script overlay and caption at 2x crop for shared baseline, real inter-word gap, zero raised Latin tokens, and unambiguous glyph shapes (confirming bold isolated letters like `و` never read as Latin digits/letters, and keeping code snippets in a zero-ligature monospace face).
