---
name: motion-title-openers
description: >-
  Use when a Short or video needs an animated title opener instead of static text (retro, Automatest, SHAFT or ChaosEngine launch and tutorial videos): a Handjet title (Arabic, English, or Arabic with inline Latin terms) that blurs in word by word, settles, breathes and exits, as a Remotion component with source lint, frame checks and a licence gate for any borrowed animation code.
---

# Animated title openers (Handjet, Arabic-safe, seek-safe)

Owner request t122u (2026-12-12): "we may use them to generate the initial title footage rather than simple written static text". Research and verdicts: [`research/motion-gen-2026-12-12/RESEARCH.md`](../../research/motion-gen-2026-12-12/RESEARCH.md).

## Use when
- A video starts with, or changes topic through, a title that should move (retro Short title slam, Automatest course title, a SHAFT or ChaosEngine launch or install tutorial).
- You are about to pull an animation from a third-party library (remocn, cinetic and similar): audit it here first.

## Do not use when
- The opening is the 8-bit pixel dissolve of the Control v4 video: use `pixel-transform-intro`. A presenter cold open before the voice: use `short-cold-open`.
- Captions that follow the voice word by word: use `word-captions-arabic-english`.
- A documentary or archive-photo film with no real source footage: use `no-source-documentary-broll`.
- Anime title art for Automatest or school projects: use the anime skills (fframes never draws text).

## The rules this skill exists for
1. **Arabic is animated per word, never per glyph.** Splitting a cursive word into one span per letter, or adding letter-spacing, breaks the joins. The popular entrance `BlurSweep` of cinetic splits per letter and is Latin-only; many of remocn's text effects do the same (counted in RESEARCH.md). Per-letter reveal here is Latin only (`lang === "en"`), and the lint refuses an unguarded split.
2. **The brand's title font** (owner decision, 2026-12-12): brand-kit field `fonts.title` (`family`, `file`, `weight`); retro = Handjet, Automatest = IBM Plex Sans Arabic. Older kits fall back to `fonts.arabic`. No fallback family: a missing font must show up. The lint checks the same field (`--brand-kit`). Arabic still animates per word, whatever the font.
3. **Seek-safe**: every value is a pure function of the frame. No CSS `animation` or `transition`, no `Math.random`, no `Date`, no timers. That is what keeps a re-render byte-stable and a scrub flicker-free.
4. **Inside the safe box.** The layout reads the safe zones from the house file (the same file `theme.ts` reads); nothing is typed into the platform UI zones.
5. **House motion numbers** come from the house file: stagger between words (house motion.word_stagger_ms), exit shorter than entrance (house motion.exit_to_entrance_ratio), no spring on opacity or colour, floor to the frame.
6. **Always alive.** After the entrance the words breathe slowly; a hold that freezes dead is a QA failure.
7. **Inline Latin terms in an Arabic line** stay one LTR run (`bidiRuns`, the same helper the captions use).

## Files
| File | Purpose |
| --- | --- |
| `templates/HandjetTitleOpener.tsx` | the component: lines of words (`lang` is `"ar"` or `"en"`), blur-in rise, breathe, exit; optional Latin letter reveal |
| `templates/openerMath.ts` | pure maths: easings, stagger frames, safe box, settle frame |
| `templates/brandFont.ts` | reads `fonts.title` from the brand kit and loads it before frame 0 (`delayRender`), no fallback |
| `templates/example/` | `Root.tsx` + `index.ts`: composition `HandjetTitleOpenerExample`, 1080x1920, 90 frames, English, Arabic and Arabic with an inline Latin term |
| `scripts/opener_lint.py` | source lint, runs before any render (per-glyph split, letter-spacing, brand title font, not seek-safe, third-party import); `--brand-kit` |
| `scripts/opener_frames_check.py` | frame proof on the opener render: safe zone, plate flash, entrance monotonic, hold stable and alive |
| `scripts/rog_example_render.sh` | builds the example project on the ROG and renders it through the watcher queue (`gpusched`), one job at a time |
| `THIRD_PARTY.md` | what was read, what was copied (nothing), licences |

Dependency: `skills/remotion-vertical-short/templates/bidiRuns.ts` (copied next to the component), the brand kit at `public/brand/brand-kit.json` and its font files from `shared/fonts/`. SFX on the opener: `motion-sfx-transitions`.

## Steps (shift-left: each gate is cheaper than the next)
1. **Plan (seconds).** Write the title lines as data: words with `lang`, one `emphasis` word at most. Arabic words are whole words from the approved script; never retype Arabic by hand (copy from the script, UTF-8).
2. **Source lint (seconds).** `python3 scripts/opener_lint.py <your opener source> --brand-kit remotion/public/brand/brand-kit.json`. Fix every finding. A third-party effect you want to adopt goes through this lint first: an unguarded per-glyph split or a letter-spacing on Arabic is a reject or a port to per-word.
3. **Licence gate (seconds).** Copying code from a library: MIT, Apache-2.0, BSD, ISC or CC0 only; GPL, AGPL, no licence file or an unverified licence is blocked. Record it in the episode licence log (`asset-licences-log`) with URL, licence, commit and what was copied. This skill itself copies no third-party code.
4. **One still (a few seconds).** `remotion still` of the settle frame at the real strings, zoom 2x on the Arabic line: letters joined, one baseline, the Latin term in reading order.
5. **Opener-only render, on the ROG, through the queue.** `bash scripts/rog_example_render.sh motion-title-openers HandjetTitleOpenerExample` (the same script builds your own composition when you point it at it). Then `python3 scripts/opener_frames_check.py <render.mp4>`. Only a passing opener goes into the full Short.
6. **Full Short** through `remotion-vertical-short` and `video-qa-gate` as usual; the opener adds no audio of its own (a short SFX from `retro-sfx-synth` on the first word is optional).

## Verified on the ROG
The example renders and passes both checks; the report and the exact commands are in `research/motion-gen-2026-12-12/RESEARCH.md` (section "Test render").

## Known limits
- Limits in `opener_frames_check.py` (entrance dip, hold spike, dead-hold frames) are provisional until an A/B on real openers pins them as house keys.
- The ink search needs a flat plate; over live footage check the opener on a flat plate first, then trust the same component over footage.
- Chrome applies variable-font axes of Handjet (ELSH, ELGR) only if set; the example uses weight only.
