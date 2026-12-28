---
name: captions-ar-en
description: >-
  Use when burned-in word-synced captions are needed, especially mixed Arabic and English: ASR word timestamps normalised to the approved script, connected Arabic glyphs, isolated LTR terms, safe zones.
owns: [asr, captions, text_alignment, typography]
owner: Shorts Director
---
# Aspect card: captions-ar-en

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value.

## Inputs
- Approved script
- Word-level ASR (Whisper)
- Brand kit fonts (Arabic face must join)

## Params (house keys)
| Key | What |
| --- | --- |
| `asr.gpu` | default ASR profile (model, compute type, device) when CUDA is usable |
| `asr.cpu_fallback` | fallback profile when no GPU is available |
| `asr.forbidden` | combinations the house file rules out |
| `asr.alignment` | how ASR words are aligned to the approved script |
| `asr.measured` | the WER and speed evidence behind the choice |
| `captions.read_hold_base_s` | read-hold base |
| `captions.read_hold_per_word_s` | read-hold per word |
| `captions.last_line_min_s` | minimum hold of the last caption |
| `captions.lead_frames` | caption appears this many frames before the word |
| `captions.group_words_high_energy` | words per group, high-energy Shorts |
| `captions.group_words_calm` | words per group, calm/long-form |
| `captions.break_on_pause_ms` | break a group on a pause this long |
| `captions.min_px_1080` | smallest caption cap height at 1080 wide |
| `captions.min_contrast_ratio` | minimum text/background contrast |
| `captions.split_seam_clearance_px_max` | maximum distance from caption center to the top/bottom split divider seam during split B-roll beats |
| `captions.arabic_animation_unit` | smallest animated unit for Arabic |
| `captions.text_source` | which text is displayed: what was actually spoken |
| `captions.forced_alignment` | CTC forced-alignment models, script and when to use it |
| `captions.sync` | pause-onset sync gate: pause length, minimum pauses, tolerances, fix lead |
| `text_alignment.rules` | the alignment and symmetry rules every caption and text card follows (the numbers are its sibling keys) |
| `text_alignment.baseline_dev_px_max` | largest gap between the highest and lowest word baseline of a line |
| `text_alignment.center_offset_px_max_1080w` | largest offset of a centred block from its axis, at 1080 px frame width (scaled by width over 1080) |
| `text_alignment.pad_lr_diff_px_max` / `text_alignment.pad_tb_diff_px_max` | largest left/right and top/bottom padding difference against the plate, card or pill |
| `text_alignment.word_gap_cv_max` / `text_alignment.word_gap_spread_px_max` / `text_alignment.min_words_for_gap` | even word spacing: coefficient of variation and spread of the ink gaps, and how many words a line needs before it is judged |
| `text_alignment.highlight_shift_px_max` | largest movement of any word when the highlight moves |
| `text_alignment.pill_coplanar_dev_px_max` | largest vertical-centre offset between a highlight pill and the line's cap-band plane (immune to descenders) |
| `text_alignment.line_pitch_dev_px_max` / `text_alignment.line_balance_min_ratio` / `text_alignment.edge_dev_px_max` | multi-line blocks: one line pitch, balanced widths, one shared edge when left or right aligned |
| `text_alignment.scope` / `text_alignment.measure` | which layouts it covers and which tools measure and lay out |

## Rules
- **ASR default (FINDINGS 8.10, decided by test):** word timings come from faster-whisper using the `asr.gpu` profile on the GPU workstation GPU; without CUDA fall back to `asr.cpu_fallback`. Never use anything in `asr.forbidden`. `asr_profile.py` picks the profile and refuses forbidden combinations; explicit `--model/--compute-type/--device` flags win otherwise.
- The GPU run is a GPU job: follow the `thermal-gpu-session` card (VRAM gate, one model at a time, resident service handling). The chosen profile stays well under the gate; check the numbers in `asr.measured`.
- **Displayed text is what was spoken (`captions.text_source`, owner 2026-12-11: "the subtitles need to match what the characters are actually saying").** Align ASR to the approved script (`asr.alignment`) to repair ASR spelling, then list every place the speaker differed from the script with `spoken_vs_script.py` (word, timestamp, both versions) and decide each with a human listen: ad-lib = the spoken words win, misheard = the script spelling wins. Never force script words onto audio that says something else. Keep raw ASR output untouched in its own file.
- Burned-in captions only; sidecar files are the `subtitles` card.

### Alignment and symmetry of captions and text cards (owner rule 2026-12-12; evidence `references/house/text-alignment-symmetry.md`)
- **The rule is `text_alignment.rules`** and applies to subtitles AND to every text card (character name plates, chapter and title cards, lower thirds, HUD labels), vertical 1080x1920 and horizontal 1920x1080. Numbers: the `text_alignment.*` keys. Horizontal safe margins: `safe_zones_1920x1080` (framing-safe-zones card).
- **Lay out with the shared code, never by hand:** `shared/scripts/text_layout.py` (Pillow renderers: one baseline per line, ink-box centring, equal word slots, balanced lines, RTL/LTR run order) and `shared/scripts/broadcast_text.py` (caption plate, name plate, label tags, text cards, HUD row). Remotion captions keep one baseline (`alignItems: baseline`), the same padding on every word (the highlight is a colour, never a scale or a padding change) and equal margins on both sides of every word (`PhraseCaption.tsx`, `ActivePillCaption.tsx`, `RetroKaraokeCaption.tsx`).
- **Root causes seen (WW2 horizontal render):** every word centred by its OWN ink box (so the baseline moved from word to word, 3-7 px), glyph left bearing ignored (text off-centre in its pill, 3-4 px), HUD margins 32 px left and 89 px right, name plate padding 18 px top and 27 px bottom, card text blocks off-centre vertically. Do not reintroduce: no per-word vertical centring, no `textbbox` width as the centre, no hand-typed pixel offsets, no scale or padding change on the active word.
- **Gate:** `skills/video-qa-gate/scripts/text_alignment.py` measures the ink of the rendered frames in the regions you declare (`TEXT_REGIONS_JSON` in `qa_gate.sh`) and, when the renderer exports it, the layout data (`text_layout/v1`). Declare one region per caption plate, name plate, card and HUD item; sample a caption at the middle of several different chunks and, for the highlight check, the same chunk at two or more highlight states (shared `group`).

### agy anime-broadcast lessons (verified against the job's source; evidence in `references/house/agy-anime-lessons.md`)
- **Forced alignment fixes pause-initial starts.** `ctc_align.py` aligns verbatim text to the audio on 20 ms CTC frames (`captions.forced_alignment`). Measured on the first word after each long silence, Whisper large-v3 starts were far off the speech onset (Arabic: median 280 ms; English: 175 ms, worst 680 ms) and CTC starts were close (Arabic 23 ms; English 42 ms, worst 257 ms; numbers in `captions.forced_alignment`). The handoff's "198-362 ms drift" reproduces exactly, but it is the distance between the two methods, not an error; the measurement above is the real one. Alignment needs text that matches what was said, so verbatim text comes first.
- **Sync gate:** `caption_sync.py check` measures the first word after every silence against the speech onset (`captions.sync`); `fix` moves those starts onto the onset. Raw Whisper starts of pause-initial words were off by hundreds of milliseconds (early in English, late in Arabic), which `onset_snap.py` (+-80 ms window) cannot repair; use CTC starts, or `fix` as the fallback. With fewer pauses than `captions.sync` allows, the gate prints a NOTE and the owner's ear check decides.
- Active-word highlights track the real spoken onsets (owner 2026-12-11: subtitles "not properly synchronized with the audio"). Re-run the gate after every re-timing pass.

### Top-10 repo lessons (adopted; evidence in `references/house/repo-study-top10.md`)
- Grouping: `captions.group_words_high_energy` for Shorts, `captions.group_words_calm` for long form; also break on punctuation and on pauses of `captions.break_on_pause_ms` (HyperFrames captions.md, Herk playbook, ghost-editor caption-templates).
- Readability: a group stays at least `captions.read_hold_base_s` + `captions.read_hold_per_word_s` per word, the last line `captions.last_line_min_s`; captions land `captions.lead_frames` frames before the word (HyperFrames lint `line_unread`, Herk playbook).
- Before the full render, check the caption plan for last-line hold (`captions.last_line_min_s`) and word-gap spread (`text_alignment.word_gap_spread_px_max`). A full render is not the first time those checks run.
- Arabic is animated per `captions.arabic_animation_unit`, never per letter (letters join only inside one element: HyperFrames motion.md, remotion-dev arabic-text.md, which also says avoid letterSpacing/textTransform and keep ZWJ for any per-letter effect). Never use ffmpeg `drawtext` for Arabic unless the build has libfribidi; libass (ASS) shapes correctly (ffmpeg-skill gotchas.md).
- One keyword highlight per phrase; never two serif/accent chunks in a row; never cover mouth or chin (Herk playbook, ghost-editor). Do not start the first caption at exactly 0 s. On split-screen B-roll beats, straddle the horizontal split divider seam within `captions.split_seam_clearance_px_max` (`captionLayoutForChunk` / `captionBox(g, layout)`) so neither the presenter face nor the gameplay footage below is obscured.
- OCR/contrast check: cap height at least `captions.min_px_1080`, contrast at least `captions.min_contrast_ratio` (ghost-editor broll_qa.py).

## Commands
```bash
python3 skills/word-captions-arabic-english/scripts/transcribe_words.py voice.wav work/words.raw.json   # house ASR profile (GPU if usable)
python3 skills/word-captions-arabic-english/scripts/spoken_vs_script.py script.txt work/words.raw.json   # ad-libs vs script, with times
python3 skills/word-captions-arabic-english/scripts/ctc_align.py voice.wav work/words.verbatim.json work/words.ctc.json --lang en|ar
python3 skills/word-captions-arabic-english/scripts/caption_sync.py check voice_clean.wav work/words.json   # fix: --out
python3 skills/video-qa-gate/scripts/text_alignment.py check regions.json --video final.mp4 --annotate logs/qa/text_alignment   # alignment + symmetry, annotated crops
# normalise/align and the PhraseCaption template: see skills/word-captions-arabic-english
```

## Do not use when
- Motion beats on stressed words: motion-graphics-beats card.
- Subtitle files for a dub: the orchestrator's `subtitle-asr-draft`.

## QA checks
- [ ] ASR ran with the house profile (the raw JSON's `model` field shows it) and was aligned to the approved script
- [ ] displayed text is what was spoken; `spoken_vs_script.py` deviations reviewed
- [ ] `caption_sync.py check` exits 0 (or prints the not-measurable NOTE and the ear check passed)
- [ ] connected Arabic glyphs in a still
- [ ] LTR terms isolated inline
- [ ] 1-2 highlighted words per sentence
- [ ] boxes inside the safe zones and straddling the split seam on split beats (`split_caption_seam`)
- [ ] groups and holds follow `captions.*` (no caption shorter than the read-hold)
- [ ] Arabic animated by word, glyphs connected in a 2x crop
- [ ] alignment and symmetry gate (`text_alignment.py`) passes on captions and every text card; one baseline, even gaps, centred and symmetric
- [ ] caption size and contrast pass `captions.min_px_1080` / `captions.min_contrast_ratio`

## Level 3 detail (scripts, templates, field lessons)
- `skills/transcription` (ASR run: model pins and fetch, GPU gate with the watcher, normaliser, ASR QA, output format; GPU first, CPU only on explicit `--device cpu`)
- `skills/word-captions-arabic-english`
- `skills/transcription/references/speech-clip-content-qa.md` style rescans after trims

## Typography and font pairs (owner 2026-12-12)
- Arabic is mandatory: every brand kit declares `fonts.arabic`, `fonts.latin`, `fonts.mono` and `fonts.licences` (`typography.arabic_required`, `typography.allowed_licences`). Validator: `brand_typography_check.py`.
- Matched pair (`typography.pair`): Arabic runs in `fonts.arabic`, Latin runs in `fonts.latin`, shared baseline (`text_alignment.baseline_dev_px_max`), matched x-height (`typography.pair.latin_to_arabic_xheight_ratio_range`). retro: Handjet + Pixelify Sans (pixel/retro). Automatest: IBM Plex Sans Arabic + IBM Plex Sans, mono IBM Plex Mono. Other brands: their kit.
- Palette (`typography.palette`): retro uses a per-video game palette with brand fallback; contrast or outline keeps captions legible.
- Rendered checks: `caption_typography_check.py` (font pairing, script mixing, tofu, fallback, direction) and `text_alignment.py` mixed-line checks.

## Code extensions & stationary active-word pills (2026-12-21)
- **Stationary constant-slot & co-planar cap-band pills:** line wrapping and `(x, baseline)` glyph coordinates are computed once per phrase independent of active-word state (`text_alignment.highlight_shift_px_max`), and every active background pill centres vertically on the line's `HE` cap-band plane (`text_alignment.pill_coplanar_dev_px_max`) rather than per-word descender boxes.
- **TTS-only file-extension & brand-phonetic firewall:** code extensions (`.py` -> `dot pie`, `.json` -> `dot jay-son`, etc.) and lexicon respellings (`Automatest` -> `Auto-muh-test`) expand strictly in the TTS synthesis input (`shared/scripts/narration_render/narr_common.py`), while burned-in captions and SRT tracks keep canonical spellings (`guard.py`, `Automatest`).
