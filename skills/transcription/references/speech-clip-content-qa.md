# Speech clip content QA (canonical ChaosCut reference)

Canonical reference for speech-clip selection, dual-transcript ASR verification, and recut gates in `the upstream repository`. Use with `skills/video-qa-gate` and `skills/word-captions-arabic-english`. Applies whenever short clips are cut from recorded speech and captioned (podcast, course, interview clips) and to any ASR transcript that decides what is published.

1. **Select publishable speech before rendering.** Exclude names, prices, harmful group comparisons and private session data. If the forbidden beat is the point of the clip, DROP the clip rather than forcing a misleading salvage.
2. **Rescan after every edit.** After any trim or mute, rescan every ready window, not only the edited rows. A redacted caption does not remove spoken private audio.
3. **Cut on word timestamps of the audio that is actually kept** (`words.source.json`, snapped), not on event boundaries. Avoid dangling clauses and pronouns.
4. **Titles keep meaning.** Preserve negation and subject-predicate attachment; token overlap does not prove truth after a splice.
5. **ASR evidence.** Keep RAW and normalised transcripts separately and classify differences (`deviations.json`); never normalise away evidence to reach a pass. Do one planned transcription pass, then only justified slices; cache accepted audio, transcripts and QA proofs next to the episode.
6. **Metadata has its own gate** (title, description, source-time linkage): `skills/publish-metadata-preflight`. Fix metadata-only failures without re-rendering.
7. **Captions.** One visible caption layer, legible at phone width, no debug or production labels, bidi isolates, band-fit. Inspect full frames at least every five seconds and at the first and last content edges. After upload, check the watch page with captions off for double layers or an unwanted dub.
8. **Mute spans:** hard mute no longer than 2 s per span and 10 % of the content; a longer cue becomes a contiguous cut or a recut.
9. **Loudness:** use the right meter for the question (a windowed peak is not a whole-file peak); verify integrated loudness and true peak against the brief (`skills/loudness-mastering`).

Mapping to this skill: 3 and 5 are `normalize_words.py` + `asr_qa.py`; 2 means re-running `transcribe.py` on the trimmed audio only when the trim changed speech, then `asr_qa.py --audio`; 7 and 9 are the QA gate.

## Long-form recut triage, ear-lock, and scheduling
- **Fail-closed currency/name rescan:** Scan Arabic ASR forms, currency nouns, `$`, and digit runs across every ready row in a named rescan table. Soft "scrub if it trips later" is never sign-ready; uncertain spans go to **HOLD**, not ship.
- **Title ear-lock (long-form):** Titles must be a spoken claim covering the **kept** window (not a Shorts hook pulled from a nested ~20 s beat). Description line 1 equals the final title string.
- **HOLD / DROP / contiguous FIX:**
  - **HOLD** any span with uncleared names/prices, mid-thought cuts, weak value, or unlocked titles; un-HOLD only with concrete mute/trim timestamps plus the owner's OK.
  - **DROP** (keep files on disk, do not upload) when the forbidden beat *is* the thesis, when no publishable answer remains, or when the span was already ranked weak; never invent a title to salvage a DROP.
  - Prefer a **contiguous FIX** when a coherent island remains: move start/end to clean word-timestamp sentence boundaries, retitle to the kept claim, and re-run the full gate set plus ear-lock.
- **Pacing & schedule collision:** Schedule clips with a delayed payoff last (after earlier-payoff clips) so they do not crowd channel cadence. Long-form uploads must not share the Shorts hour on the same channel; inspect the live Shorts schedule first, use the platform's native scheduler only, and record the first-upload date and hour in the owner's timezone.
- **Privacy redaction in notes:** Redact person tokens as `[person]` and money as `[hard-price]` / `[price-talk]` in shared triage notes, commit messages, and PR bodies; keep raw ASR hits in private proof files only.
- **Shorts talk-clipping preflight:** reject spans containing tuition/fee figures, client/partner names, or mid-clause pronoun orphans before rendering; enforce `<= 2 s` per mute and `<= 10 %` total muted duration, and verify the live watch page with captions toggled off after upload to confirm zero double burned-in layers or unwanted auto-dub tracks.
