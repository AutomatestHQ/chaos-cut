# Dub script review: <clip id> (<date>, times in clip seconds)

Text only, for the owner's review before any audio is rendered.

## What changed since the last version
- <root cause found, e.g. "segmenter cut clauses in half; fragments were translated without context">

## Script

| # | time (s) | source (merged sentence) | uncertain words (ASR variants, context reading) | literal meaning | localized line | fit estimate |
|--|--|--|--|--|--|--|
| 1 | 0.00-1.74 | <source sentence> | <word>: <model A> / <model B>; context says <reading> | <literal gloss> | <natural target-language line> | <n words, est s in slot s = ratio>; shorter alt: "<rephrase>" |

Fit estimate: <words/s> words per second; slot = this sentence's start to the next one's start. Anything above about 1.0x needs a shorter rephrase, never a speed-up.

## Notes per row
- 1: <why this wording; what the speaker meant; jokes and idioms kept as jokes>

## Open questions for the owner
- <uncertain words to confirm by ear>
