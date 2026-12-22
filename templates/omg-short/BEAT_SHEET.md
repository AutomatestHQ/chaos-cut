# OMG Short beat sheet (timings and rules)

Fill the same numbers into `plan.yaml` (`timing.*`). All seconds are on the final timeline. The validator checks every rule in the right-hand column.

## Skeleton (a typical 40 s Short; stretch the middle, never the ends)
| # | Beat | Time | Layout | What is on screen and in the audio | Rule checked |
| --- | --- | --- | --- | --- | --- |
| 0 | **Cold open** | 0.0 to 3.2 s | full | pixel title card (series badge OMG // GAME STORY, Arabic story title), Pixel Ahmed pops in or moves, music bed starts, **no voice**; something moves by 0.5 s (house key retention.visual_hook_by_s) | at least 3 s (house key cold_open.min_s), no voice from frame 0 |
| 1 | **Hook** | cold open end to about 8 s | full | first spoken line, a question or a claim; one big text line in the top safe band; first cut by about 1.5 s | speaker-only stretch at most 8 s (house key retention.speaker_only_max_s) |
| 2 | **Setup** | about 8 to 12 s | full | who, where, what game; presenter framed in the headroom band | headroom band, face keep-out |
| 3..n | **Story beats** | alternating | full / **split** | A-roll speaker beats alternate with B-roll beats. Every B-roll beat is a top/bottom split: presenter on top, clip below, brand divider between. A visual change every 2 to 3 s on topic shifts | each clip 3 s or less (house key broll.max_clip_s); at least 5 clips per 38 s (house key shorts_formula.broll.min_clips_per_38s) |
| n+1 | **Payoff and sign-off** | last 2 to 3 s of speech | full | the punchline, then "- Ahmed ZoOoM -" credit as in the kit | last spoken frame recorded in `timing.speech.last_s` |
| n+2 | **Ending freeze** | at the last clean frame | full | freeze or fade on the last frame before the presenter looks down or reaches for the phone (`skills/short-ending-freeze`) | no look-away frame in the final |
| n+3 | **End card** | after the last speech | full | brand outro plate and stinger, music fades out, **no captions, no presenter audio** | at least 1.8 s (house key qa_thresholds.end_card_min_s), starts at or after the last spoken frame |

Total length at most 60 s (house key delivery.short_max_s).

## Per-beat fields (copy into `timing.beats`)
`id`, `kind` (hook, speaker, broll, payoff), `start_s`, `end_s`, `layout` (full or split), `text` (what is actually spoken), `clip` (clip id for B-roll beats, else null). Beats are contiguous and in order; none overlaps the cold open or the end card.

## Pixel Ahmed on the timeline (`sprite.appears`)
- Required in the video; place him on B-roll and comedy beats, in his dock, clear of the face box and the captions.
- Mode `movement`: real animation (at least 3 distinct frames, then breathing and blinks). Mode `pop_in_out`: appears, holds a still pose, disappears. Never a flicker between two frames.

## Captions and text on the timeline
Word-synced captions run from the first spoken word to the last (not over the cold open title or the end card). Callout chips with English terms sit in the top safe band. Every text element follows the alignment and symmetry rule in [README.md](README.md).

## Audio on the timeline
- Voice: Ahmed's real voice, cleaned (`skills/voice-cleanup-loudness`), cut with real room tone in the gaps (never digital silence).
- Music bed from the cold open through the last spoken word, then fades under the end card; 11 LU under the voice (house key bgm.under_voice_lu).
- SFX: each cue is one line in `audio.sfx` (time, role ui, whoosh or impact, name); first transient one frame after the picture event; the density caps are in [README.md](README.md).
