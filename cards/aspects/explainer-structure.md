---
name: explainer-structure
description: >-
  Use when scripting or storyboarding an explainer, course segment, gaming-story video or narrated animation: beat order, words per scene, one concept per scene, graphics ahead of the word, open loops and callbacks.
owns: [explainer]
owner: Shorts Director (shared)
---
# Aspect card: explainer-structure

The ONLY place this aspect's rules and numbers live. Numbers are read from `shared/house-standards.json` (`python3 shared/scripts/house_standards.py get <key>`); cite the key, do not copy the value. Added 2026-12-11 from the top-10 + reel repo study (`references/house/repo-study-top10.md`).

## Inputs
- Topic brief and the approved claim/fact list (sources logged)
- Voice plan (presenter take or TTS) and word timings when recorded

## Params (house keys)
| Key | What |
| --- | --- |
| `explainer.words_per_s` | planning speech rate for a narrated scene |
| `explainer.words_per_scene_max` | most spoken words in one scene |
| `explainer.concepts_per_scene` | concepts introduced per scene |
| `explainer.graphics_lead_s` | a graphic enters this long before the word it shows |
| `explainer.film_words_max_90s` | word budget for a narrated piece up to 90 s |
| `explainer.onscreen_words_max` | most words in one on-screen statement |
| `explainer.collage_explainer` | torn-paper collage explainer cadence, deckle tear, hook cap, C-roll anchor freeze, A-roll integrity & watermark ban (`shared/scripts/collage_explainer_engine.py`) |

## Rules
- Beat order (HyperFrames story.md, Herk playbook, mromidev STYLE_BIBLE, OpenMontage storytelling): hook (the absurd fact or result, shown not said first) -> context in 1-2 lines -> tension / open loop -> 3-4 escalating beats, each one worked example -> payoff once, about two thirds in -> callback to the hook -> end card. Reveal pieces across the back half, not all in the first quarter.
- Plan length from `explainer.words_per_s`; at most `explainer.words_per_scene_max` spoken words and `explainer.concepts_per_scene` concept per scene; a 90 s piece stays under `explainer.film_words_max_90s` words.
- Graphics enter `explainer.graphics_lead_s` ahead of the word (Herk video-storytelling); one focal thing per scene (remotion-dev video-layout.md); one persistent world/camera across scenes instead of slide-to-slide resets (anything2explainer, Herk, ghost-editor explainer-vector: ideas only).
- Never narrate what is already visible; every beat lands on a word (mromidev, ghost-editor).
- Long-form open loop: tease the payoff blurred or cropped in the first section, re-show it briefly before the reveal (Herk EDITING-PLAYBOOK).
- One shot, one statement: an on-screen line holds at most `explainer.onscreen_words_max` words; a longer claim is split or replaced by a visual (bang-motion anti-ppt.md).
- Section split for a narrated explainer: problem about a fifth, solution, the how as the longest part, payoff + CTA about a fifth (iart-ai motion-skills).
- Pacing and cold-open timing stay in the retention-editing card; captions in captions-ar-en.

## Commands
```bash
python3 shared/scripts/house_standards.py get explainer   # budgets for the beat sheet
```

## Do not use when
- A pure talking-head Short with no narrated structure beyond the take: retention-editing card.
- Motion timing of a single beat: motion-graphics-beats card.

## QA checks
- [ ] beat sheet follows the order above, with the payoff after the midpoint
- [ ] no scene over `explainer.words_per_scene_max` words or with two concepts
- [ ] graphics lead their words; nothing narrated that the picture already shows

## Level 3 detail (scripts, templates, field lessons)
- `skills/brand-overlay-loader/SKILL.md` (course explainers), `skills/remotion-vertical-short` (Remotion build)
