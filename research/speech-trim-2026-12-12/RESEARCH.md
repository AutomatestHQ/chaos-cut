# Speech trim research: pauses, fillers, retakes (2026-12-12)

Scope: how professionals remove pauses, filler words and mistakes from recorded speech so the cuts are not felt, for audio-only and video sources, any output (Shorts, long-form, courses, podcasts). Gathered by Shorts Director with web search and page reads on 2026-12-12. Numbers in **bold** became defaults in `shared/house-standards.json` → `speech_trim`. "Consensus" = several independent sources agree; "opinion" = one source or a house choice.

## 1. Audio cut rules

| Rule | Status | Sources |
|---|---|---|
| Never butt-splice: a cut with no fade clicks, because the waveform jumps. Every joint gets a fade or crossfade. | Consensus | Voquent "How to Edit Voice Over" (https://www.voquent.com/blog/how-to-edit-voice-over/); Pristine Podcasts (https://pristinepodcasts.com/blog/crossfades-podcast-editing-explained); house rule in aroll-edit-conform (10 ms fades) |
| Same speaker, same take: crossfade **5-10 ms**; between different takes or mic sources **20-40 ms** (noise/tone mismatch). Never a music-style 200 ms+ crossfade on speech: two moments of voice overlap and "warble". Default 10 ms on dialogue tracks. | Consensus (Pristine; rend.ai says 1-2 frames ≈ 33-67 ms for video edits) | https://pristinepodcasts.com/blog/crossfades-podcast-editing-explained ; https://rend.ai/blog/how-to-edit-talking-head-videos |
| Frame-based NLEs cannot cut on zero crossings (they rarely fall on frame boundaries) and their shortest crossfade is often 2 frames (60 ms): too long for precise dialogue work. So: sample-accurate cuts on zero crossings for audio-only; for picture-locked edits rely on the crossfade, not the zero crossing. | Consensus (textbook) | Jay Rose, *Audio Postproduction for Film and Video*, ch. 8 "Editing Dialog" (https://www.taylorfrancis.com/chapters/mono/10.4324/9780080927626-8/editing-dialog-jay-rose); PGDB sample-accurate editing (https://new-cinema.com/en/glossary/editing/sample-accurate-editing/) |
| Cut in silence or a low-energy trough, never inside a word. Cutting mid-word sounds worse than leaving the filler in. Pad **~80 ms** around detected speech so soft onsets (s, f, h) and the decay of the last word survive; auto-editor's default margin is **0.2 s**. | Consensus | Siri2Moon "Automatic jump cuts with FFmpeg" (https://siri2moon.com/posts/automatic-jump-cuts-ffmpeg-remotion); auto-editor docs (https://auto-editor.com/ref/options.md, README) |
| Minimum kept segment **~120 ms**; shorter pieces are clicks or breaths caught between silences and flash a frame on video. | Opinion (one source); house uses 0.12 s audio, **0.30 s** video (A/B candidate) | Siri2Moon |
| Plosives (p, b, d): a fade-in on the pop is usually enough; sibilants: reduce, don't delete, and crossfade the gain change. Pops are easiest to cut where a stop consonant's closure gives a natural silence. | Consensus | Voquent; Audio Masterclass "How to edit out pops" (https://www.audiomasterclass.com/blog/how-to-edit-out-pops-in-speech-or-singing) |
| Breaths: reduce rather than remove; removing every breath sounds unnatural and rushed. | Consensus | SoundGirls "How to avoid over-editing podcasts" (https://soundgirls.org/how-to-avoid-over-editing-podcasts/); Voquent; house card retention-editing ("silence cuts keep breath, 0.14-0.24 s") |
| Room tone: cut gaps make the ambience pop in and out; fill them with clean room tone (no rustle, horns, breaths); a loop shorter than ~10 frames is a problem. Never digital silence. | Consensus | Frame.io workflow guide (https://workflow.frame.io/guide/roomtone); Idyll Sounds (https://idyllsounds.com/blog/dialog-editing-how-to-fill-a-scene-with-noise); house `retention.jump_cut_air` and voice-cleanup card (record 10 s room tone) |

## 2. Pause rules

| Finding | Status | Source |
|---|---|---|
| Silent pauses fall into three groups: brief **< 200 ms** (hard to tell from the closure of a stop consonant), medium **200-1000 ms** (peaks ~500-600 ms read, ~430 ms spontaneous), long **> 1000 ms**. Pauses > 2 s never occur in read speech. | Research (5 languages, ~6000 pauses) | Campione & Véronis 2002 (https://sprosig.org/sp2002/pdf/campione-veronis.pdf) |
| Fluency research counts a pause from **200-250 ms** (Goldman-Eisler 250 ms; Butterworth 200 ms). Below that listeners don't hear a pause. | Research | Hilton 2009 summary (https://talkbank.org/slabank/access/0docs/Hilton2009.pdf) |
| Conversational turn gaps cluster at **0-200 ms** in all 10 languages studied; means stay within 500 ms. | Research | Stivers et al. 2009 PNAS (https://pure.mpg.de/rest/items/item_66202/component/file_68328/content) |
| Shorten long pauses to a target, don't delete them: start with pauses longer than **0.5-0.8 s**, retain **0.15-0.25 s**. Solo tutorial keep **0.10-0.15 s**, interview **0.15-0.25 s**, reflective story or lecture **0.20-0.35 s**. Descript's "shorten word gaps" uses a target length (example 200 ms). | Consensus of tools and guides | AcuAudio (https://acuaudio.com/en/guides/remove-silence-from-podcast); Descript help (https://help.descript.com/script-editing/shorten-word-gaps) |
| Cut pauses longer than about a second between answers; keep a beat before a punchline, a thinking pause on a hard question, laughter. Removing every pause sounds rushed: "tight, not breathless". | Consensus | CastCut (https://www.getcastcut.com/how-to-remove-silences-and-filler-words); SoundGirls; KPFA listening guide |
| A deliberate pause that sells a line is kept whole (worked example keeps a **0.8 s** pause after "So the fix is boring. You stop."). | Opinion (worked example) | rend.ai |

How to tell intentional from hesitation (house heuristic, built from the above): a pause after a question mark, exclamation, ellipsis (dramatic/reveal) is kept up to the profile's dramatic maximum; after a full stop it is shortened only to the sentence target; after a comma (list rhythm) to the comma target; any other pause inside a phrase (no punctuation, or next to a filler) is a hesitation and goes to the hesitation target. Punctuation comes from the approved script (normalize_words.py aligns it), not from raw ASR. **This classifier is opinion and an A/B candidate.**

## 3. Fillers and ASR caveats

- Whisper leaves fillers out by design (trained on clean, readable transcripts). Measured on AMI: without a prompt it writes 0-4 % of "um/uh"; with a dense filler prompt 48-59 % (small to large-v3). Even when found, filler timestamps are off by a median **0.10-0.16 s** at the start and **0.13-0.43 s** at the end; 26-42 % start more than 0.2 s away. "Whisper's timestamps are good for finding a filler, not for placing the cut. The edges have to come from the audio." (Sablate 2026, https://sablate.com/blog/whisper-filler-words; also openai/whisper discussions #286 and #1174).
- Verbatim models: CrisperWhisper writes [UM]/[UH] and gives better word timestamps around pauses (https://arxiv.org/html/2408.16589), but its weights are **CC BY-NC 4.0** (https://huggingface.co/nyralabs/CrisperWhisper): not usable on monetised channels. Rejected.
- English hard fillers: um, uh, er, erm, ah, hmm, mm. Soft (also real words): like, so, you know, I mean, basically, actually, well, okay, right. Guides cut soft ones only when they are clearly hesitations (CastCut: ums at the start of a sentence; Descript lists "you know").
- Egyptian Arabic: hesitation sounds آآ / إإ / امم / ممم; discourse markers يعني، بص، طب/طيب، كده، إيه، بقى، آه are also meaningful words, depending on tone (Arabic for Nerds, https://arabic-for-nerds.com/dialects/egyptian-arabic/filler-expressions-egyptian-arabic/; Cleo Lingo; Marmorstein 2021 on يعني as a discourse marker, https://benjamins.com/catalog/fol.18025.mar). House rule: hard ones are cut; soft ones only when isolated by pauses or repeated, otherwise flagged for the review pass. Arabic reduplication (شوية شوية) is grammatical: repeated words are only auto-cut when the first is truncated (a stutter).
- Detection without the word: a voiced, steady sound inside a gap with no ASR word is probably a dropped filler (low spectral flatness, unlike a breath). Implemented as edge refinement on the energy contour; full unlabelled-filler detection is a next step (see §6).

## 4. Mistakes and retakes

- Keep the last good take: cut false starts and words said twice (CastCut); Descript "Remove Retakes" detects repeated takes and keeps one (https://www.descript.com/ai/remove-retakes). rend.ai's worked edit uses the third take of the hook.
- House detection: a phrase followed (after a pause, within 12 s) by a phrase that restarts with its first **2** words is an earlier take; a word ending in "-" is cut off; a word repeated with a truncated first copy is a stutter. Script deviations marked `drop` by the transcription skill's review are cut as "mistake". Joints between takes get the longer **30 ms** crossfade.

## 5. Video cut rules

| Rule | Status | Source |
|---|---|---|
| Cut a frame or two **before** a blink, never on it (looks like something in the eye); the blink is where a thought ends. Override when the rhythm says so. | Expert opinion (Murch), widely taught | Walter Murch, Art of the Cut (https://www.provideocoalition.com/aotc-murch-bcpc/); *In the Blink of an Eye* |
| Soften jump cuts with a punch-in on the cut: **5-15 %** subtle (105-115 %), alternate on every other cut; 120-140 % only for key lines (once or twice a minute); values like 100→103 % look like a shake. In vertical, punch gentler (15 % can crop the head). From 1080p, past ~115 % gets soft. | Consensus | Orbicut (https://orbicut.com/en/guides/auto-zoom-jump-cuts/); ShotFlick (https://shotflick.com/blog/jump-cuts-explained/); rend.ai |
| 3+ cuts within ~10 s: cover at least one with B-roll or text; a topic change may show a plain jump. | Opinion (one source) | rend.ai |
| J/L cuts: let audio lead or trail the picture across a cut (room tone under them). | Consensus (editing craft); house voice-cleanup card | Murch interview; cards/aspects/voice-cleanup.md |
| Cut both streams at the same frame-aligned instant; drifting audio after many ffmpeg trims comes from VFR input and per-clip rounding. Conform VFR phone footage to CFR first. | Consensus | Siri2Moon; FFmpeg Micro "audio out of sync is the frame rate"; StackOverflow 71265774 |
| Captions and anything anchored to word times must be remapped after cuts. | Consensus | Siri2Moon; house remap_timeline.py |

Jump-cut style (Shorts, YouTube talking head) lets cuts show but alternates framing; polished style (course, long-form) shortens pauses less and covers every visible joint (punch-in, B-roll, screen). At 30 fps a frame is 33.3 ms, at 60 fps 16.7 ms: the pause regions we cut in are ≥ 100 ms, so there is always a frame boundary inside the silence.

## 6. Tools (licence, local, 6 GB GPU)

| Tool | Use | Licence | Local / VRAM | Decision |
|---|---|---|---|---|
| ffmpeg (silencedetect, acrossfade, select) | detection, render | LGPL/GPL build | CPU | in use (pinned by the box/CI) |
| auto-editor | loudness-threshold silence cutting, margin 0.2 s, export to NLE | Unlicense (public domain) | CPU | not added: no word awareness; reference only |
| Silero VAD | speech/non-speech timestamps (defaults threshold 0.5, min speech 250 ms, min silence 100 ms, pad 30 ms) | MIT | CPU, tiny | **candidate, unverified** (better than energy in noisy rooms); not in this commit |
| WhisperX / CTC forced alignment | word edges from phoneme alignment | BSD-2 (code); en wav2vec2 base 960h; MMS_FA weights CC BY-NC 4.0 | GPU ~fits 6 GB | house ctc_align.py already covers alignment; MMS_FA rejected for commercial use |
| faster-whisper large-v3 (house transcription skill) | word timestamps, GPU gate | MIT | 2.7 GB VRAM measured | reused, not duplicated |
| CrisperWhisper | verbatim fillers | CC BY-NC 4.0 | GPU | rejected (non-commercial) |
| Descript | text-based editing, filler removal, word-gap target | proprietary SaaS | cloud | reference only |
| pydub | simple splicing | MIT | CPU | not needed (numpy + soundfile already locked) |

## 7. What is still opinion (A/B candidates)
Hesitation target per profile (0.16/0.22/0.28/0.25 s), trigger lengths, dramatic maximum, tail/onset split of a kept pause (40/60), video minimum segment 0.30 s, crossfade 10 ms vs 20 ms on video joints, punch-in 1.12, breath kept vs -6 dB. Run them through tts-blind-ab-test style blind picks on a real take before treating them as verified.
