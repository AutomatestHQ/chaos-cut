# Automatest anime Short beat sheet (timings and rules)

Fill the same numbers into `plan.yaml` (`timing.*`). All seconds are on the final timeline. The validator checks the rules in the right-hand column.

## Skeleton (a typical 38 s Short: a two-character exchange; stretch the middle, never the ends)
| # | Beat | Time | Layout | What is on screen and in the audio | Rule checked |
| --- | --- | --- | --- | --- | --- |
| 0 | **Cold open** | 0.0 to 3.2 s | full | title card (Automatest series card, episode title in English and Arabic), the living background already moving, music bed starts, **no voice**; something moves by 0.5 s (house key retention.visual_hook_by_s) | at least 3 s (house key cold_open.min_s), no voice from frame 0 |
| 1 | **Hook** | cold open end to about 8 s | full | first spoken line from character A, a question or a claim; name card for A; expression cue on the first words | speaker-only stretch at most 8 s (house key retention.speaker_only_max_s) |
| 2..n | **Exchange beats** | alternating A and B | full | one character speaks per beat; the listener loops a listen pose with a nod on the speaker's stress words; a pause glance between lines; one expression cue per sentence | cue coverage at least 70 % (house key anime.cue_coverage_pct_min), glance gap at least 0.35 s (house key anime.pause_glance_min_gap_s) |
| n+1 | **Payoff and sign-off** | last 3 to 4 s of speech | full | the punchline, then the sign-off line | last spoken frame in `timing.speech.last_s` |
| n+2 | **End card** | after the last speech | full | brand outro plate, music fades, **no captions** | at least 1.8 s (house key qa_thresholds.end_card_min_s), starts at or after the last spoken frame |

Total length at most 60 s (house key delivery.short_max_s). B-roll beats (`kind: broll`, split layout, clip 3 s or less per house key broll.max_clip_s, source and licence logged) are required: anime Shorts follow the full B-roll formula, at least `shorts_formula.broll.min_clips_per_38s` clips per 38 s (owner decision, the owner, 2026-12-12).

## Per-beat fields (copy into `timing.beats`)
`id`, `kind` (hook, speaker, broll, payoff), `start_s`, `end_s`, `layout` (full or split), `character` (id of the speaking character), `text` (what is actually spoken), `expression` (smile, focus, see, shout and so on, from the package's expression set), `clip` (clip id for B-roll beats, else null). Beats are contiguous and in order; none overlaps the cold open or the end card.

## Characters on the timeline
- Each character is a layered package rendered by fframes at 60 fps: drawn mouth shapes swap on the viseme timing, blinks and breathing loop, the listener keeps a 12 s loop (house key anime.listen_loop_s). The character renderer draws **no text**: names, chapters and captions are Remotion layers.
- The living background plays under every beat (birds, fire flicker, smoke); it loops without a visible seam.

## Optional presenter sprite (`sprite.use: true`)
Appears only where the plan says (`sprite.appears`), in a dock clear of the captions and cards. Mode `movement` (at least 3 distinct frames, then breathing and blinks) or `pop_in_out` (appears, holds a still pose, disappears). Never a flicker between two frames.

## Captions and text on the timeline
Word-synced captions run from the first spoken word to the last (not over the cold open title or the end card). Every text element (captions, name cards, chapter cards, title) follows the alignment and symmetry rule in [README.md](README.md).

## Audio on the timeline
- Voice: the generated English voice (room tone between lines, never digital silence), loudness matched across characters; second characters use their own reference voice or a distinct setting recorded in the plan.
- Music bed from the cold open through the last spoken word, fades under the end card; 11 LU under the voice (house key bgm.under_voice_lu).
- SFX: each cue is one line in `audio.sfx` (time, role ui, whoosh or impact, name); density caps in [README.md](README.md).
