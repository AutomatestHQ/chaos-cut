---
name: anime-character-package
description: Use when an Automatest or school and course project video needs an anime character.
---
# Anime character package (spec, validate, timeline, render, QA)

Applies to Grok Bot, Claude Code, Cursor, agy, Grok CLI or a human. Everything needed is in this repository. Start with `references/SPEC.md` (self-contained).

## Rules in one breath
- **Scope (owner 2026-12-12, house key anime.scope):** anime characters are for Automatest and for school and course projects (like the WW2 humanities video). They are NOT used in retro (the retro gaming channel) channel videos; retro keeps its pixel companion. If the request is a retro video, stop and tell the owner.
- NO neural/AI lip-sync. Instead they get full 60fps high-quality frame animation whose mouth shapes match the words: mouths are drawings swapped on Rhubarb timing (`animation.mouth_method: drawn_viseme_swap`). Wav2Lip, MuseTalk, SadTalker, warped stills are forbidden as deliverables and preview only.
- Real motion only: real animated frames at 60 fps from drawn layers, swaps and rigid transforms. No warping of stills, liquify, AI frame interpolation or morphing, Ken Burns stretch or upscaled frames.
- Open decisions: `references/OPEN_DECISIONS.md`. QA items: `qa.yaml`. The validator takes `--for-brand automatest|school|retro` and rejects retro.
- fframes (CPU, 1.4.4) renders the character rig at 60 fps and NEVER renders text. Captions and text cards stay on Remotion or cairo and are composited on top (house key anime.renderer).
- Art: AI image tools generate the layered sheet and the owner approves it (primary); a human artist working from the same brief is the secondary route. Every layer has a provenance record. An agent never sets `approved_by_owner` or `status: approved`.
- Style target Persona 4 and 5 acting. Safe zones, loudness and Arabic rules: SPEC section 1. Nothing is published without the owner's explicit yes.
- Open owner decision: Live2D automatic audio-to-mouth (CRI LipSync). Pending. Do not use.

## Use when
- A request says "use an anime character", names a character, or asks for an anime or cartoon presenter, co-host or mascot talking.
## Don't use when
- A real-footage presenter (`skills/avatar-realistic-digital-twin`, owner's choice only), a pixel sprite (`skills/avatar-pixel-companion`), or captions and overlays (Remotion skills).

## Flow
1. **Find or make the package.** Look for `<characters-root>/<id>/character.json` (the project's own characters folder; never inside the repository unless tiny). None? Follow SPEC sections 13 (AI) or 14 (artist), then 2 to 8. `scripts/make_placeholder_package.py` makes a shape-only package to smoke-test the flow; it is never a deliverable.
2. **Validate:** `python3 skills/anime-character-package/scripts/validate_anime_package.py <package>` (add `--strict` before sending to the owner). Fix every error. `scripts/package_contact_sheet.py <package> sheet.png` for the owner's review.
3. **Voice, words, cues:** master the voice (`skills/anime-portrait-talking-rig/scripts/master_audio.sh`), align the spoken words (`skills/word-captions-arabic-english`), get Rhubarb cues (SPEC section 10).
4. **Timeline:** `scripts/build_anime_timeline.py` then `scripts/check_anime_timeline.py --package <package>` (the gate). Optional `--beats beats.json` from `templates/beats.example.json`.
5. **Render:** `scripts/render_fframes_package.sh` (toolchain and rebuild: `references/FFRAMES-BUILD.md`). Stills and strips for QA: `scripts/preview_anime_frames.py`.
6. **Composite captions** with the existing Remotion path, then run `skills/video-qa-gate`. SPEC section 12 lists every acceptance check.
7. Say "for your approval". Never present a render as final.

## Files
- `references/SPEC.md`: the specification, art briefs, QA table. `references/FFRAMES-BUILD.md`: renderer build.
- `schemas/character-manifest.schema.json`, `templates/character.manifest.example.json`, `templates/beats.example.json`.
- `scripts/`: `validate_anime_package.py`, `make_placeholder_package.py`, `package_contact_sheet.py`, `build_anime_timeline.py`, `check_anime_timeline.py`, `anime_acting.py` (library), `package_media.py`, `codegen_fframes_package.py`, `render_fframes_package.sh`, `fframes_env.sh`, `preview_anime_frames.py`. `fframes-template/` is the crate skeleton.
- Tests: `python3 -m unittest tests.test_anime_character_package`.

## Relation to the older anime skills
`skills/anime-portrait-talking-rig` (single still, jaw warp) is the preview/animatic route. Its Rhubarb timing, word gating, mastering and QA steps are reused here. House numbers and the acting rules live in `cards/aspects/character-animation.md` and `shared/house-standards.json` (keys under anime).

## Automatest stylized character roster and animation rules

Owner decision 2027-01-02 (Confirmed-by: Mohab (2027-01-02)). These rules apply to all new productions and supersede any earlier roster or idle-motion guidance that conflicts with them.

- **Retired:** cartoon Mohab (`cartoon-mohab`, `cartoon-mohab-v1` and all later versions) is **RETIRED** as of 2027-01-02 by owner decision. **DO NOT USE.** Do not select, render, regenerate or upload it for new content. Any remaining upstream copies are retained only as historical records and must not be reactivated.
- **Allowed stylized characters:** only pixel Mohab (`pixel-mohab-hd`, including `pixel-mohab-hd-v1`), chibi Mohab (`pixel-mohab-chibi`, including `pixel-mohab-chibi-v1`) and anime Mohab (`anime-mohab`, including `anime-mohab-v4final2`). The Voice P voice clone remains allowed for narration.
- **3D model:** the 3D Mohab model remains banned from content until it is good enough and the owner approves it. Studying and improving it is still allowed.
- **Already-published videos:** previously published videos that feature any likeness character may still be shared and reposted. The retirement applies to new productions.
- **Frame integrity:** every movement between poses must use genuinely drawn intermediate frames. Cross-fades, blends, morphs and hard cuts do not replace drawn in-betweens. In every keyframe and every intermediate frame, the whole body must remain complete and in proportion: no arm, hand or other body part may be cut off, disappear or deform. Inspect every intermediate frame before delivery and redraw any frame that fails.
- **Calm idle motion:** idle animation is limited to a slight, smooth neck sway, natural blinking, gentle breathing and a small back adjustment. Keep eyebrows and other facial features steady while idle. Nothing may move erratically, jump or jitter.

## Standard way of working

Shared invariants for every mode: [references/house/standard-way-of-working.md](../../references/house/standard-way-of-working.md). House numbers: [shared/house-standards.json](../../shared/house-standards.json).
